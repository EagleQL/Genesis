from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import threading
import time
import uuid
from typing import Any, Callable

from .bus import SignalBus
from .metabolism import MetabolicConfig, Metabolism
from .sandbox import run_cell_in_sandbox, verify_smoke_tests
from .sensors import BaseSensor
from .store import StateStore
from .types import (
    Capability,
    CellRecord,
    CellStatus,
    CellTier,
    Signal,
    UserOutput,
)


USER_OUTPUT_TOPICS = ["user.digest", "user.alert", "user.action_draft"]


def validate_tier_contract(
    tier: str, subscribes: list[str], emits: list[str]
) -> tuple[bool, str | None]:
    """Hard biological membrane rules:
    - L1 cell:   atomic functional unit, env.* -> cell.* (CANNOT emit user.* or tissue.*)
    - L2 tissue: composed of cells, cell.* -> tissue.* (CANNOT touch env.* or emit user.*)
    - L3 organ:  composed of tissues, tissue.* -> user.* (ONLY tier allowed to deliver user.*)
    """
    if tier not in (CellTier.CELL.value, CellTier.TISSUE.value, CellTier.ORGAN.value):
        return False, f"invalid_tier:{tier}"
    if not subscribes:
        return False, "empty_subscribes"
    if not emits:
        return False, "empty_emits"

    if tier == CellTier.CELL.value:
        for s in subscribes:
            if not s.startswith("env."):
                return False, f"tier_cell_subscribe_must_start_with_env:{s}"
        for e in emits:
            if not e.startswith("cell.") or e == "cell.error":
                return False, f"tier_cell_cannot_emit:{e} (L1 cells may only emit cell.*)"
        return True, None

    if tier == CellTier.TISSUE.value:
        for s in subscribes:
            if not (s.startswith("cell.") or s.startswith("internal.")):
                return False, f"tier_tissue_subscribe_must_start_with_cell_or_internal:{s}"
        for e in emits:
            if not e.startswith("tissue."):
                return False, f"tier_tissue_cannot_emit:{e} (L2 tissues may only emit tissue.*)"
        return True, None

    # tier == organ (may also participate in cross-tier internal.* feedback/memory loops)
    for s in subscribes:
        if not (s.startswith("tissue.") or s.startswith("internal.") or s.startswith("user.")):
            return False, f"tier_organ_subscribe_must_start_with_tissue_internal_or_user:{s}"
    for e in emits:
        if not (e in USER_OUTPUT_TOPICS or e.startswith("internal.")):
            return False, f"tier_organ_emit_must_be_user_or_internal:{e}"
    return True, None


def compute_resource_uid(signal: Signal) -> str | None:
    """Compute a globally unique canonical identity for an external environmental food resource.

    Physical Conservation Law:
      - Every external resource (web URL, RSS feed entry ID, local memo/file/email ID,
        git commit/event ID, or timestamped system broadcast) can only be consumed ONCE
        by strictly ONE organism. Once consumed, it no longer exists in the environment!
      - Internal organism signals (cell.*, tissue.*, organ.*, user.*) return None so
        digestion proceeds normally inside the winning organism's internal pathways.
    """
    if not signal.topic.startswith("env."):
        return None
    p = signal.payload if isinstance(signal.payload, dict) else {}

    # 1) Web / RSS / News / Search / ArXiv / Wikipedia unique resource identity
    for k in ("resource_uid", "guid", "feed_id", "entry_id", "url", "link"):
        val = p.get(k)
        if val and isinstance(val, str) and val.strip():
            norm = val.strip().rstrip("/").lower()
            return f"web:{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:20]}"

    # 2) Local Host / Sandbox file, memo, email, note, or todo unique identity
    for k in ("email_id", "message_id", "memo_id", "note_id", "todo_id", "file", "filename", "path"):
        val = p.get(k)
        if val and isinstance(val, str) and val.strip():
            # Include content hash or mtime if provided so updated files produce a new food morsel
            ver = p.get("mtime") or p.get("updated_at") or p.get("ts") or p.get("hash") or ""
            raw = f"{signal.topic}:{k}:{val.strip()}:{ver}"
            return f"local:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"

    # 3) Git / GitHub / Earth / Market structured event identity
    for k in ("event_id", "commit_sha", "sha", "usgs_id", "revid", "pageid"):
        val = p.get(k)
        if val is not None and str(val).strip():
            raw = f"{signal.topic}:{k}:{str(val).strip()}"
            return f"evt:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"

    # 4) System broadcasts & telemetry pulses: unique per (topic, timestamp_bucket, event_type/symbol)
    evt_type = p.get("event_type") or p.get("coin") or p.get("symbol") or p.get("city") or p.get("metric")
    if evt_type:
        ts_val = p.get("ts") or p.get("timestamp") or signal.ts
        bucket = int(float(ts_val) // 5) if isinstance(ts_val, (int, float)) else str(ts_val)
        raw = f"{signal.topic}:{evt_type}:{bucket}"
        return f"sys:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]}"

    # 5) Fallback for ephemeral broadcast signals: unique per Signal instance so strictly
    #    ONE organism wins the scramble competition when fanned out across organisms.
    return f"sig:{signal.topic}:{signal.id}"


class CellRuntime:
    """Immutable membrane kernel managing bus, metabolism, sandboxed cells, and outputs."""

    def __init__(
        self,
        state_dir: str | Path,
        metabolic_config: MetabolicConfig | None = None,
        on_output: Callable[[UserOutput], None] | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.cells_dir = self.state_dir / "cells"
        self.cells_dir.mkdir(parents=True, exist_ok=True)
        self.store = StateStore(self.state_dir / "state.db")
        self.bus = SignalBus()
        self.metabolism = Metabolism(self.store, metabolic_config)
        self._state_lock = threading.RLock()
        self.sensors: list[BaseSensor] = []
        self.on_output = on_output
        self._code_cache: dict[str, str] = {}
        self._recent_emit_keys: OrderedDict[str, list[str]] = OrderedDict()
        self._recent_input_keys: dict[str, list[str]] = {}
        self.exclusive_consumed_count: int = 0
        self.exclusive_contested_skips: int = 0
        # Optional closed-loop symbolic enricher (EgglogSymbolicBrain.enrich_output_payload)
        self.symbolic_enricher: Callable[[Signal], dict[str, Any] | None] | None = None

        self._mount_seed_effector()
        self._reload_alive_cells()

    def close(self) -> None:
        self.store.close()

    def register_sensor(self, sensor: BaseSensor) -> None:
        with self._state_lock:
            self.sensors = [s for s in self.sensors if s.sensor_id != sensor.sensor_id]
            self.sensors.append(sensor)

    def unregister_sensor(self, sensor_id: str) -> bool:
        with self._state_lock:
            before = len(self.sensors)
            self.sensors = [s for s in self.sensors if s.sensor_id != sensor_id]
            return len(self.sensors) < before

    def snapshot_sensors(self) -> list[BaseSensor]:
        with self._state_lock:
            return list(self.sensors)

    def _evict_cell_caches(self, cell_id: str) -> None:
        with self._state_lock:
            self._code_cache.pop(cell_id, None)
            self._recent_input_keys.pop(cell_id, None)

    def _mount_seed_effector(self) -> None:
        cell_id = "seed_user_effector"
        existing = self.store.get_cell(cell_id)
        if existing is None:
            existing = CellRecord(
                cell_id=cell_id,
                name="user_effector",
                role="将摘要、告警与行动草案投递给人类用户",
                kind="seed",
                tier=CellTier.SEED.value,
                subscribes=list(USER_OUTPUT_TOPICS),
                emits=[],
                capabilities=[Capability.EMIT_USER_OUTPUT.value],
                energy=self.metabolism.config.initial_energy,
                immortal=True,
                status=CellStatus.ALIVE.value,
            )
            self.store.save_cell(existing)
        elif existing.tier != CellTier.SEED.value:
            existing.tier = CellTier.SEED.value
            self.store.save_cell(existing)
        self.bus.mount(cell_id, existing.subscribes, self._handle_user_output)

    def _compute_input_novelty(self, cell_id: str, signal: Signal) -> float:
        """Measure incoming information novelty/entropy for nutrient absorption."""
        p = signal.payload
        core = str(
            p.get("title")
            or p.get("summary")
            or p.get("message")
            or p.get("id")
            or p.get("filename")
            or p.get("status")
            or p
        )[:120]
        fp = f"{signal.topic}|{core}"
        with self._state_lock:
            ring = self._recent_input_keys.setdefault(cell_id, [])
            if fp in ring[-8:]:
                return 0.0
            if fp in ring:
                ring.append(fp)
                if len(ring) > 48:
                    del ring[:-48]
                return 0.35
            ring.append(fp)
            if len(ring) > 48:
                del ring[:-48]
        # Cross-tier/internal meta-cognitive signals carry richer information density
        if signal.topic.startswith("internal.") or signal.topic.startswith("tissue."):
            return 1.25
        return 1.0

    def _compute_emission_novelty(self, topic: str, payload: dict[str, Any]) -> float:
        """Implicit information-entropy reward: novel payloads get full credit, repetitive heartbeats get near-zero."""
        core = str(
            payload.get("title")
            or payload.get("summary")
            or payload.get("status")
            or payload.get("message")
            or payload
        )[:120]
        fp = f"{topic}|{core}"
        with self._state_lock:
            ring = self._recent_emit_keys.get(topic)
            if ring is None:
                ring = []
                self._recent_emit_keys[topic] = ring
            self._recent_emit_keys.move_to_end(topic)
            while len(self._recent_emit_keys) > 256:
                self._recent_emit_keys.popitem(last=False)
            if fp in ring[-6:]:
                return 0.0
            if fp in ring:
                ring.append(fp)
                if len(ring) > 32:
                    del ring[:-32]
                return 0.25
            ring.append(fp)
            if len(ring) > 32:
                del ring[:-32]
        return 1.2 if topic in USER_OUTPUT_TOPICS else 1.0

    def _handle_user_output(self, signal: Signal) -> list[Signal]:
        cell = self.store.get_cell("seed_user_effector")
        if cell:
            self.metabolism.charge_execution(cell, failed=False)
        payload = signal.payload
        # Closed-loop egglog takeover: run emitting organism's evolved S-expression pipeline
        # locally at 0 tokens (can filter repetitive noise OR fetch body + extract bullets + cross-correlate!)
        if self.symbolic_enricher is not None:
            enriched = self.symbolic_enricher(signal)
            if enriched is None:
                return []
            payload = enriched
        title = str(payload.get("title", signal.topic))[:160]
        severity = str(payload.get("severity", "info")).lower()
        # Suppress duplicate identical user alerts/digests within 5-minute window unless critical
        if severity not in ("critical",) and self.store.has_recent_similar_output(
            signal.topic, title, window_s=300.0
        ):
            return []
        out = UserOutput(
            output_id=uuid.uuid4().hex[:10],
            trace_id=signal.trace_id,
            source_cell=signal.source,
            topic=signal.topic,
            title=title,
            body=str(payload.get("body", payload.get("summary", payload)))[:2000],
            severity=severity,
            payload=payload,
        )
        self.store.record_output(out)
        if self.on_output is not None:
            self.on_output(out)
        return []

    def cleanup_storage(self, keep_dead_files: int = 80) -> dict[str, int]:
        """Prune rolling DB history and old apoptosed .py files to keep long-running footprint bounded."""
        stats = self.store.prune_history()
        dead = [
            c
            for c in self.store.list_cells()
            if c.status != CellStatus.ALIVE.value and c.code_path
        ]
        dead.sort(key=lambda c: c.updated_at, reverse=True)
        removed_files = 0
        for old_cell in dead[keep_dead_files:]:
            if old_cell.code_path:
                p = Path(old_cell.code_path)
                if p.exists():
                    try:
                        p.unlink()
                        removed_files += 1
                    except OSError:
                        pass
        alive_ids = {c.cell_id for c in self.store.alive_cells()}
        with self._state_lock:
            for stale_id in [cid for cid in self._recent_input_keys if cid not in alive_ids]:
                self._recent_input_keys.pop(stale_id, None)
            for stale_id in [cid for cid in self._code_cache if cid not in alive_ids]:
                self._code_cache.pop(stale_id, None)
        stats["dead_files"] = removed_files
        return stats

    def _reload_alive_cells(self) -> None:
        for cell in self.store.alive_cells():
            if cell.kind != "differentiated" or not cell.code_path:
                continue
            code_file = Path(cell.code_path)
            if not code_file.exists():
                continue
            code = code_file.read_text(encoding="utf-8")
            with self._state_lock:
                self._code_cache[cell.cell_id] = code
            self.bus.mount(
                cell.cell_id,
                cell.subscribes,
                self._make_cell_handler(cell.cell_id),
                pool_key=f"{cell.tier}:{cell.name}",
            )

    def _make_cell_handler(self, cell_id: str) -> Callable[[Signal], list[Signal]]:
        def _handler(signal: Signal) -> list[Signal]:
            cell = self.store.get_cell(cell_id)
            if not cell or cell.status != CellStatus.ALIVE.value:
                return []
            # Exclusive One-Shot Environmental Consumption:
            # A real-world resource (URL, RSS guid, memo/email ID, or broadcast event) can ONLY
            # be consumed ONCE by ONE organism. Once eaten, it ceases to exist for all others!
            res_uid = compute_resource_uid(signal)
            if res_uid is not None:
                org_id = cell.organism_id or "org_prime"
                claimed = self.store.try_consume_resource(
                    res_uid, org_id, cell.cell_id, signal.topic, signal_id=signal.id, ts=signal.ts
                )
                if not claimed:
                    with self._state_lock:
                        self.exclusive_contested_skips += 1
                    return []
                with self._state_lock:
                    self.exclusive_consumed_count += 1
            with self._state_lock:
                code = self._code_cache.get(cell_id)
            if not code and cell.code_path:
                code = Path(cell.code_path).read_text(encoding="utf-8")
                with self._state_lock:
                    self._code_cache[cell_id] = code
            if not code:
                return []

            try:
                cur_state = json.loads(cell.state_json) if cell.state_json else {}
                if not isinstance(cur_state, dict):
                    cur_state = {}
            except json.JSONDecodeError:
                cur_state = {}

            t0 = time.monotonic()
            res = run_cell_in_sandbox(code, signal.to_dict(), state=cur_state)
            exec_ms = (time.monotonic() - t0) * 1000.0
            if not res.ok:
                self.metabolism.charge_execution(cell, failed=True, exec_ms=exec_ms)
                return [
                    signal.derive(
                        topic="cell.error",
                        source=cell_id,
                        payload={
                            "cell_id": cell_id,
                            "cell_name": cell.name,
                            "input_topic": signal.topic,
                            "error": res.error,
                        },
                    )
                ]

            if res.state is not None:
                serialized = json.dumps(res.state, ensure_ascii=False)
                cell.state_json = serialized
                cell.state_bytes = len(serialized.encode("utf-8"))
            self.metabolism.charge_execution(cell, failed=False, exec_ms=exec_ms)
            # Information = Nutrients: digesting novel signals directly energizes the cell
            in_novelty = self._compute_input_novelty(cell_id, signal)
            if in_novelty > 0:
                self.metabolism.absorb_information_nutrient(cell, signal.topic, in_novelty)
            emitted_signals: list[Signal] = []
            allowed_emits = set(cell.emits)
            for ev in res.events:
                topic = ev["topic"]
                if allowed_emits and topic not in allowed_emits:
                    # Enforce declared emit membrane contract
                    continue
                child = signal.derive(
                    topic=topic, source=cell_id, payload=ev["payload"]
                )
                emitted_signals.append(child)
                consumers = [
                    c for c in self.bus.subscribers_for(topic) if c != cell_id
                ]
                novelty = self._compute_emission_novelty(topic, ev["payload"])
                self.metabolism.reward_emission(
                    cell, consumed_count=len(consumers), novelty=novelty
                )
            return emitted_signals

        return _handler

    # --- Morphogenesis primitives called by Stem Loop ---
    def mount_differentiated_cell(
        self,
        name: str,
        role: str,
        subscribes: list[str],
        emits: list[str],
        code: str,
        smoke_tests: list[dict[str, Any]],
        rationale: str,
        parent_id: str | None = "stem",
        generation: int = 1,
        tier: str = CellTier.CELL.value,
        members: list[str] | None = None,
        spawn_tokens: int = 0,
        lineage_op: str = "differentiate",
        lineage_extra: dict[str, Any] | None = None,
        organism_id: str = "org_prime",
    ) -> tuple[bool, CellRecord | str]:
        ok_tier, tier_err = validate_tier_contract(tier, subscribes, emits)
        if not ok_tier:
            self.store.record_lineage(
                op="differentiate",
                cell_id=f"rejected_{name}",
                parent_id=parent_id,
                generation=generation,
                rationale=rationale,
                status="rejected",
                details={"error": f"tier_contract_violation:{tier_err}", "tier": tier},
            )
            return False, f"tier_contract_violation:{tier_err}"

        ok, err = verify_smoke_tests(code, smoke_tests)
        if not ok:
            self.store.record_lineage(
                op="differentiate",
                cell_id=f"rejected_{name}",
                parent_id=parent_id,
                generation=generation,
                rationale=rationale,
                status="rejected",
                details={"error": err, "tier": tier},
            )
            return False, str(err)

        prefix = tier if tier in ("cell", "tissue", "organ") else "cell"
        cell_id = f"{prefix}_{name}_{uuid.uuid4().hex[:6]}"
        code_path = self.cells_dir / f"{cell_id}.py"
        code_path.write_text(code, encoding="utf-8")

        from .atoms import compute_atom_identity
        atom_ident = compute_atom_identity(code, tier, list(subscribes), list(emits))
        record = CellRecord(
            cell_id=cell_id,
            name=name,
            role=role,
            kind="differentiated",
            tier=tier,
            members=list(members or []),
            subscribes=list(subscribes),
            emits=list(emits),
            capabilities=[Capability.PURE.value],
            code_path=str(code_path),
            parent_id=parent_id,
            generation=generation,
            energy=self.metabolism.config.initial_energy,
            immortal=False,
            status=CellStatus.ALIVE.value,
            spawn_tokens=max(0, int(spawn_tokens)),
            organism_id=organism_id or "org_prime",
            atom_id=atom_ident["atom_id"],
        )
        record.metabolic_rate = self.metabolism.compute_metabolic_rate(record)
        self.store.save_cell(record)
        with self._state_lock:
            self._code_cache[cell_id] = code
        self.bus.mount(
            cell_id,
            record.subscribes,
            self._make_cell_handler(cell_id),
            pool_key=f"{record.tier}:{record.name}",
        )
        details = {
            "tier": tier,
            "members": record.members,
            "spawn_tokens": record.spawn_tokens,
            "metabolic_rate": record.metabolic_rate,
            "subscribes": subscribes,
            "emits": emits,
        }
        if lineage_extra:
            details.update(lineage_extra)
        self.store.record_lineage(
            op=lineage_op,
            cell_id=cell_id,
            parent_id=parent_id,
            generation=generation,
            rationale=rationale,
            status="applied",
            details=details,
        )
        # Enforce niche carrying capacity so body stays compact via competition
        pruned = self.metabolism.enforce_niche_caps()
        for dead_cell, _reason in pruned:
            self.bus.unmount(dead_cell.cell_id)
            self._evict_cell_caches(dead_cell.cell_id)
        return True, record

    def replicate_cell(
        self, parent_id: str, rationale: str = "低耗能优势细胞零 Token 有丝分裂"
    ) -> tuple[bool, CellRecord | str]:
        """Zero-token asexual mitosis: clones a verified low-cost cell into a concurrent sibling worker."""
        parent = self.store.get_cell(parent_id)
        if not parent or parent.status != CellStatus.ALIVE.value or parent.immortal:
            return False, f"cannot_replicate:{parent_id}"
        with self._state_lock:
            code = self._code_cache.get(parent_id)
        if not code and parent.code_path and Path(parent.code_path).exists():
            code = Path(parent.code_path).read_text(encoding="utf-8")
        if not code:
            return False, f"missing_code:{parent_id}"

        prefix = parent.tier if parent.tier in ("cell", "tissue", "organ") else "cell"
        child_id = f"{prefix}_{parent.name}_{uuid.uuid4().hex[:6]}"
        code_path = self.cells_dir / f"{child_id}.py"
        code_path.write_text(code, encoding="utf-8")

        # Parent pays modest energy to divide; child inherits 0 spawn_tokens (pure zero-token replication)
        self.metabolism.adjust(
            parent, -self.metabolism.config.mitosis_parent_cost, "mitosis_reproduction"
        )
        child = CellRecord(
            cell_id=child_id,
            name=parent.name,
            role=parent.role,
            kind="differentiated",
            tier=parent.tier,
            members=list(parent.members),
            subscribes=list(parent.subscribes),
            emits=list(parent.emits),
            capabilities=list(parent.capabilities),
            code_path=str(code_path),
            parent_id=parent.cell_id,
            generation=parent.generation + 1,
            energy=self.metabolism.config.mitosis_child_energy,
            immortal=False,
            status=CellStatus.ALIVE.value,
            spawn_tokens=0,
            avg_exec_ms=parent.avg_exec_ms,
            organism_id=parent.organism_id or "org_prime",
        )
        child.metabolic_rate = self.metabolism.compute_metabolic_rate(child)
        self.store.save_cell(child)
        with self._state_lock:
            self._code_cache[child_id] = code
        self.bus.mount(
            child_id,
            child.subscribes,
            self._make_cell_handler(child_id),
            pool_key=f"{child.tier}:{child.name}",
        )
        self.store.record_lineage(
            op="replicate",
            cell_id=child_id,
            parent_id=parent.cell_id,
            generation=child.generation,
            rationale=rationale,
            status="applied",
            details={
                "tier": child.tier,
                "metabolic_rate": child.metabolic_rate,
                "spawn_tokens": 0,
                "subscribes": child.subscribes,
                "emits": child.emits,
            },
        )
        return True, child

    def mutate_cell(
        self,
        cell_id: str,
        new_code: str,
        smoke_tests: list[dict[str, Any]],
        rationale: str,
        spawn_tokens: int = 0,
        lineage_extra: dict[str, Any] | None = None,
    ) -> tuple[bool, CellRecord | str]:
        old = self.store.get_cell(cell_id)
        if not old or old.status != CellStatus.ALIVE.value or old.immortal:
            return False, f"cannot_mutate:{cell_id}"

        ok, err = verify_smoke_tests(new_code, smoke_tests)
        if not ok:
            self.store.record_lineage(
                op="mutate",
                cell_id=cell_id,
                parent_id=cell_id,
                generation=old.generation + 1,
                rationale=rationale,
                status="rejected",
                details={"error": err},
            )
            return False, str(err)

        # Spawn next generation child and apoptose old version
        ok_m, child_or_err = self.mount_differentiated_cell(
            name=old.name,
            role=old.role,
            subscribes=old.subscribes,
            emits=old.emits,
            code=new_code,
            smoke_tests=smoke_tests,
            rationale=f"mutated_from:{cell_id} ({rationale})",
            parent_id=cell_id,
            generation=old.generation + 1,
            tier=old.tier,
            members=old.members,
            spawn_tokens=spawn_tokens,
            lineage_op="mutate",
            lineage_extra=lineage_extra,
            organism_id=old.organism_id or "org_prime",
        )
        if not ok_m or not isinstance(child_or_err, CellRecord):
            return False, str(child_or_err)

        self.apoptose_cell(cell_id, f"replaced_by:{child_or_err.cell_id}")
        return True, child_or_err

    def rewire_cell(
        self,
        cell_id: str,
        subscribes: list[str],
        emits: list[str],
        rationale: str,
        lineage_op: str = "rewire",
        lineage_extra: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        cell = self.store.get_cell(cell_id)
        if not cell or cell.status != CellStatus.ALIVE.value or cell.immortal:
            return False, f"cannot_rewire:{cell_id}"
        ok_tier, tier_err = validate_tier_contract(cell.tier, subscribes, emits)
        if not ok_tier:
            return False, f"tier_contract_violation:{tier_err}"
        old_sub, old_emit = list(cell.subscribes), list(cell.emits)
        cell.subscribes = list(subscribes)
        cell.emits = list(emits)
        self.store.save_cell(cell)
        self.bus.rewire(cell_id, cell.subscribes)
        details: dict[str, Any] = {
            "old_subscribes": old_sub,
            "new_subscribes": subscribes,
            "old_emits": old_emit,
            "new_emits": emits,
        }
        if lineage_extra:
            details.update(lineage_extra)
        self.store.record_lineage(
            op=lineage_op,
            cell_id=cell_id,
            parent_id=cell.parent_id,
            generation=cell.generation,
            rationale=rationale,
            status="applied",
            details=details,
        )
        return True, "ok"

    def apoptose_cell(self, cell_id: str, reason: str) -> bool:
        cell = self.store.get_cell(cell_id)
        if not cell or cell.status != CellStatus.ALIVE.value or cell.immortal:
            return False
        self.bus.unmount(cell_id)
        self._evict_cell_caches(cell_id)
        self.metabolism.mark_apoptosed(cell, reason)
        return True

    # --- Runtime tick ---
    def ingest_signal(self, signal: Signal) -> int:
        self.bus.publish(signal)
        return self.bus.drain(on_dispatch=self.store.record_signal)

    def poll_sensor(self, sensor: BaseSensor) -> int:
        for sig in sensor.poll():
            self.bus.publish(sig)
        return self.bus.drain(on_dispatch=self.store.record_signal)

    def collect_sensor_signals(self) -> list[Signal]:
        """Poll all registered sensors concurrently (bounded pool) with per-sensor fault isolation."""
        sensors = self.snapshot_sensors()
        if not sensors:
            return []
        if len(sensors) == 1:
            try:
                return list(sensors[0].poll())
            except Exception:
                return []

        collected: list[Signal] = []

        def _safe_poll(s: BaseSensor) -> list[Signal]:
            try:
                return list(s.poll())
            except Exception:
                return []

        workers = min(6, len(sensors))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_safe_poll, s) for s in sensors]
            for fut in as_completed(futs):
                try:
                    collected.extend(fut.result())
                except Exception:
                    continue
        return collected

    def ingest_batch(self, signals: list[Signal]) -> int:
        for sig in signals:
            self.bus.publish(sig)
        return self.bus.drain(on_dispatch=self.store.record_signal)

    def poll_sensors(self) -> int:
        signals = self.collect_sensor_signals()
        return self.ingest_batch(signals)

    def metabolic_gc(self) -> list[tuple[CellRecord, str]]:
        dead = self.metabolism.basal_tick_and_gc()
        for cell, _reason in dead:
            self.bus.unmount(cell.cell_id)
            self._evict_cell_caches(cell.cell_id)
        return dead

    def submit_feedback(
        self, output_id: str, score: int, note: str = ""
    ) -> tuple[bool, list[str]]:
        out = self.store.get_output(output_id)
        if not out:
            return False, []
        cur = self.store.get_feedback_verdict(output_id)
        # Same verdict = idempotent no-op; flipping re-applies the net energy delta.
        if cur == score:
            return False, []
        if cur != 0:
            self.metabolism.revert_feedback(out.trace_id, cur, note)
        self.store.record_feedback(output_id, score, note)
        affected = self.metabolism.apply_feedback(out.trace_id, score, note)
        self.ingest_signal(
            Signal(
                topic="user.feedback",
                source="user",
                payload={
                    "output_id": output_id,
                    "source_cell": out.source_cell,
                    "score": score,
                    "note": note,
                    "flipped": cur != 0,
                    "affected_cells": affected,
                },
                trace_id=out.trace_id,
            )
        )
        return True, affected
