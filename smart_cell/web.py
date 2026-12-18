from __future__ import annotations

import fnmatch
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import threading
import time
import urllib.parse
import uuid
from typing import Any

from .agency import OrganismAgency, build_organism_mind
from .atoms import AtomicUnitRegistry
from .biosphere import sample_abiotic_biosphere
from .codex import build_codex_and_chronicle, infer_human_activity_mirror
from .exocortex import ExocortexMissionEngine, current_ecosystem_season
from .explorer import OrganismExplorer
from .foraging import ForagingEngine
from .hierarchy import build_organisms_hierarchy
from .speciation import (
    OrganismEcologyEngine,
    SpeciationEngine,
)
from .host_observer import HostDownloadsSensor, HostWorkspaceSensor
from .symbolic_engine import EgglogSymbolicBrain
from .verification_loop import VerificationAndPrivilegeEngine
from .work_engine import AutonomousWorkEngine
from .llm import get_model_rates
from .runtime import CellRuntime
from .sensors import (
    BaseSensor,
    DevLogSensor,
    GitSensor,
    HttpEndpointSensor,
    InboxSensor,
    RSSSensor,
    SystemMetricsSensor,
    WebhookSensor,
)
from .sensory_organs import AutopoieticSensorySystem
from .stem import MorphogenesisReport, StemCell
from .stimulus import EnvironmentStimulusSensor
from .types import CellRecord, CellStatus, CellTier, SourceRecord


MAX_REQUEST_BODY = 64 * 1024

DEFAULT_AI_TECH_SOURCES: list[tuple[str, str, str]] = [
    ("rss", "Hacker News 科技头条", "https://hnrss.org/frontpage"),
    ("rss", "Hacker News AI 实时新帖", "https://hnrss.org/newest?q=AI+OR+LLM+OR+agent"),
    ("rss", "ArXiv cs.AI 前沿论文 (Atom)", "https://export.arxiv.org/api/query?search_query=cat:cs.AI&sortBy=submittedDate&max_results=8"),
    ("rss", "Lobsters 极客社区", "https://lobste.rs/rss"),
    ("rss", "Simon Willison AI 博客", "https://simonwillison.net/atom/everything/"),
    ("rss", "MIT Technology Review AI", "https://www.technologyreview.com/topic/artificial-intelligence/feed"),
    ("rss", "Hugging Face 博客", "https://huggingface.co/blog/feed.xml"),
    ("http", "Hacker News 实时热榜 API", "https://hacker-news.firebaseio.com/v0/topstories.json"),
    ("http", "Wikipedia 实时词条变更流", "https://en.wikipedia.org/w/api.php?action=query&list=recentchanges&rcprop=title|ids|sizes|user|comment&rclimit=5&format=json"),
    ("http", "GitHub 服务状态 API", "https://www.githubstatus.com/api/v2/status.json"),
]

SENSOR_DEFAULT_TOPICS: dict[type[BaseSensor], str] = {
    InboxSensor: "env.inbox.file",
    RSSSensor: "env.rss.item",
    DevLogSensor: "env.dev.log",
    GitSensor: "env.dev.git",
    HttpEndpointSensor: "env.http.change",
    SystemMetricsSensor: "env.sys.metrics",
    WebhookSensor: "env.webhook.event",
    EnvironmentStimulusSensor: "env.research.signal",
    AutopoieticSensorySystem: "env.world.*",
}


def _sensor_topic(sensor: BaseSensor) -> str:
    for cls, topic in SENSOR_DEFAULT_TOPICS.items():
        if isinstance(sensor, cls):
            return topic
    return f"env.{sensor.sensor_id}"


def build_topology(
    sensors: list[BaseSensor], cells: list[CellRecord]
) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []

    sensor_nodes: list[tuple[str, str]] = []
    for s in sensors:
        topic = _sensor_topic(s)
        nodes.append(
            {
                "id": s.sensor_id,
                "label": s.sensor_id.replace("env:", ""),
                "kind": "sensor",
                "layer": 0,
                "status": "alive",
                "topic": topic,
            }
        )
        sensor_nodes.append((s.sensor_id, topic))

    alive = [c for c in cells if c.status == CellStatus.ALIVE.value]
    for c in alive:
        if c.cell_id == "seed_user_effector" or c.tier == CellTier.SEED.value:
            layer = 4
        elif c.tier == CellTier.ORGAN.value:
            layer = 3
        elif c.tier == CellTier.TISSUE.value:
            layer = 2
        else:
            layer = 1
        nodes.append(
            {
                "id": c.cell_id,
                "label": c.name,
                "kind": c.kind,
                "tier": c.tier,
                "members": c.members,
                "layer": layer,
                "status": c.status,
                "generation": c.generation,
                "energy": c.energy,
                "invocations": c.invocations,
                "error_count": c.error_count,
                "subscribes": c.subscribes,
                "emits": c.emits,
            }
        )
    # Sensor -> Cell edges
    for sid, stopic in sensor_nodes:
        for c in alive:
            if any(fnmatch.fnmatchcase(stopic, pat) for pat in c.subscribes):
                edges.append({"source": sid, "target": c.cell_id, "topic": stopic})

    # Cell -> Cell edges
    for src in alive:
        for emitted in src.emits:
            for dst in alive:
                if dst.cell_id == src.cell_id:
                    continue
                if any(fnmatch.fnmatchcase(emitted, pat) for pat in dst.subscribes):
                    edges.append(
                        {"source": src.cell_id, "target": dst.cell_id, "topic": emitted}
                    )

    return {"nodes": nodes, "edges": edges}


def build_capabilities_summary(
    sensors: list[BaseSensor],
    cells: list[CellRecord],
    lineage: list[dict[str, Any]],
) -> dict[str, Any]:
    lineage_by_cell: dict[str, dict[str, Any]] = {}
    for row in lineage:
        if row.get("status") == "applied" and row.get("op") in (
            "differentiate",
            "mutate",
            "rewire",
        ):
            lineage_by_cell[row["cell_id"]] = row

    cells_by_id = {c.cell_id: c for c in cells}

    def _entry(c: CellRecord) -> dict[str, Any]:
        lin = lineage_by_cell.get(c.cell_id)
        return {
            "cell_id": c.cell_id,
            "name": c.name,
            "role": c.role,
            "kind": c.kind,
            "tier": c.tier,
            "members": c.members,
            "status": c.status,
            "generation": c.generation,
            "parent_id": c.parent_id,
            "energy": c.energy,
            "invocations": c.invocations,
            "subscribes": c.subscribes,
            "emits": c.emits,
            "evolution_op": lin["op"] if lin else ("seed" if c.kind == "seed" else "differentiate"),
            "evolution_reason": lin["rationale"] if lin else ("内核内置不可变效应器" if c.kind == "seed" else ""),
            "evolved_at": lin["ts"] if lin else c.created_at,
            "apoptosis_reason": c.apoptosis_reason,
        }

    all_caps = [_entry(c) for c in cells]
    current_caps = [e for e in all_caps if e["status"] == CellStatus.ALIVE.value]

    alive_subs = [pat for c in cells if c.status == CellStatus.ALIVE.value for pat in c.subscribes]
    uncovered: list[str] = []
    for s in sensors:
        topic = _sensor_topic(s)
        if not any(fnmatch.fnmatchcase(topic, pat) for pat in alive_subs):
            if topic not in uncovered:
                uncovered.append(topic)

    applied_evolutions = [
        row
        for row in lineage
        if row.get("status") == "applied"
        and row.get("op") in ("differentiate", "mutate", "rewire")
    ]
    latest_evolved: dict[str, Any] | None = None
    recent_evolved: list[dict[str, Any]] = []
    for row in reversed(applied_evolutions[-5:]):
        cid = row["cell_id"]
        cell = cells_by_id.get(cid)
        item = {
            "lineage_id": row["id"],
            "op": row["op"],
            "cell_id": cid,
            "name": cell.name if cell else cid,
            "role": cell.role if cell else "",
            "tier": cell.tier if cell else row.get("details", {}).get("tier", "cell"),
            "members": cell.members if cell else row.get("details", {}).get("members", []),
            "status": cell.status if cell else "unknown",
            "generation": row["generation"],
            "parent_id": row.get("parent_id"),
            "subscribes": cell.subscribes if cell else row.get("details", {}).get("subscribes", []),
            "emits": cell.emits if cell else row.get("details", {}).get("emits", []),
            "rationale": row["rationale"],
            "ts": row["ts"],
        }
        recent_evolved.append(item)
    if recent_evolved:
        latest_evolved = recent_evolved[0]

    # Keep all currently alive capabilities + newest 60 retired ones so payload stays lean over long runs
    rev_all = list(reversed(all_caps))
    alive_caps = [c for c in rev_all if c.get("status") == CellStatus.ALIVE.value]
    retired_caps = [c for c in rev_all if c.get("status") != CellStatus.ALIVE.value][:60]
    return {
        "current": current_caps,
        "all": alive_caps + retired_caps,
        "all_total_count": len(all_caps),
        "latest_evolved": latest_evolved,
        "recent_evolved": recent_evolved,
        "uncovered_sensor_topics": uncovered,
    }


def _life_stage_key(age_years: float) -> str:
    if age_years < 1.0:
        return "embryo"
    if age_years < 3.0:
        return "infancy"
    if age_years < 7.0:
        return "early_childhood"
    if age_years < 13.0:
        return "childhood"
    if age_years < 18.0:
        return "adolescence"
    if age_years < 36.0:
        return "young_adult"
    if age_years < 60.0:
        return "mature_adult"
    return "elder"


def build_lifecycle_stats(
    cells: list[CellRecord],
    lineage: list[dict[str, Any]],
    now: float | None = None,
    archived_upgrades_offset: int = 0,
    min_age_floor: float = 0.0,
) -> dict[str, Any]:
    """Compute per-species reproduction/culling/adaptation stats and organism biological age.

    Biological age rule: 1 major capability upgrade = 1 human year.
    Major capability upgrades (deduplicated, auditable):
      1. First unlock of a distinct functional capability niche (tier, subscribes -> emits),
         including first L2 tissue emergence, first L3 organogenesis, or first internal.* loop.
      2. First emergence of persistent synaptic state memory (state_bytes > 0).
      3. Structural DNA mutation or topology rewire (applied mutate / rewire lineage event).
    """
    now_ts = float(now if now is not None else time.time())
    cells_by_id = {c.cell_id: c for c in cells}
    non_seed = [
        c for c in cells if c.kind != "seed" and c.tier != CellTier.SEED.value
    ]

    # Effective lineage depth per cell (walks parent_id chains so historical replicates count accurately)
    depth_cache: dict[str, int] = {}

    def _eff_gen(cid: str) -> int:
        if cid in depth_cache:
            return depth_cache[cid]
        seen: set[str] = set()
        cur = cid
        steps = 0
        while cur and cur not in seen and cur in cells_by_id:
            seen.add(cur)
            rec = cells_by_id[cur]
            if rec.kind == "seed" or rec.tier == CellTier.SEED.value:
                break
            steps += 1
            cur = rec.parent_id or ""
        rec0 = cells_by_id.get(cid)
        val = max(1, rec0.generation if rec0 else 1, steps)
        depth_cache[cid] = val
        return val

    # Organism birth timestamp
    if non_seed:
        born_at = min(c.created_at for c in non_seed)
    elif cells:
        born_at = min(c.created_at for c in cells)
    else:
        born_at = now_ts
    elapsed_seconds = max(1.0, now_ts - born_at)
    elapsed_hours = max(elapsed_seconds / 3600.0, 1.0 / 60.0)  # floor 1 min for rate stability

    def _cell_adaptation(c: CellRecord) -> float:
        if c.status != CellStatus.ALIVE.value:
            return 0.0
        err_pen = min(0.6, c.error_rate())
        fb_adj = (
            (c.positive_feedback - c.negative_feedback)
            / (c.positive_feedback + c.negative_feedback + 2.0)
        ) * 0.2
        return max(0.05, min(1.0, 1.0 - err_pen + fb_adj))

    # Group per-species by (tier, name)
    grouped: dict[tuple[str, str], list[CellRecord]] = {}
    for c in non_seed:
        grouped.setdefault((c.tier, c.name), []).append(c)

    species_list: list[dict[str, Any]] = []
    for (tier, name), group in grouped.items():
        group_sorted = sorted(group, key=lambda x: x.created_at)
        total_n = len(group_sorted)
        alive_list = [c for c in group_sorted if c.status == CellStatus.ALIVE.value]
        alive_n = len(alive_list)
        apop_n = total_n - alive_n
        gens = [_eff_gen(c.cell_id) for c in group_sorted]
        max_gen = max(gens)
        distinct_gens = len(set(gens))
        first_ts = group_sorted[0].created_at
        last_ts = group_sorted[-1].created_at
        avg_interval_s = (
            round(max(0.0, last_ts - first_ts) / (total_n - 1), 1)
            if total_n >= 2
            else None
        )
        repro_per_hour = round(total_n / elapsed_hours, 2)
        culling_rate = round(apop_n / total_n, 4)
        survival_rate = round(alive_n / total_n, 4)
        adaptation_rate = round(
            sum(_cell_adaptation(c) for c in group_sorted) / total_n, 4
        )
        ref_pool = alive_list or group_sorted
        avg_rate = round(
            sum(c.metabolic_rate for c in ref_pool) / len(ref_pool), 3
        )
        species_list.append(
            {
                "tier": tier,
                "name": name,
                "role": group_sorted[-1].role,
                "total_cells": total_n,
                "alive_cells": alive_n,
                "apoptosed_cells": apop_n,
                "max_generation": max_gen,
                "distinct_generations": distinct_gens,
                "repro_per_hour": repro_per_hour,
                "avg_interval_s": avg_interval_s,
                "culling_rate": culling_rate,
                "survival_rate": survival_rate,
                "adaptation_rate": adaptation_rate,
                "avg_metabolic_rate": avg_rate,
                "invocations": sum(c.invocations for c in group_sorted),
                "error_count": sum(c.error_count for c in group_sorted),
                "positive_feedback": sum(c.positive_feedback for c in group_sorted),
                "negative_feedback": sum(c.negative_feedback for c in group_sorted),
                "first_seen_at": first_ts,
                "last_spawn_at": last_ts,
                "latest_cell_id": group_sorted[-1].cell_id,
            }
        )

    tier_order = {"organ": 0, "tissue": 1, "cell": 2}
    species_list.sort(
        key=lambda s: (
            -s["alive_cells"],
            tier_order.get(s["tier"], 3),
            -s["max_generation"],
            -s["total_cells"],
            s["name"],
        )
    )

    total_diff = len(non_seed)
    alive_diff = sum(1 for c in non_seed if c.status == CellStatus.ALIVE.value)
    apop_diff = total_diff - alive_diff
    total_generations = sum(s["max_generation"] for s in species_list)
    max_generation_depth = max(
        (s["max_generation"] for s in species_list), default=0
    )
    overall_culling = round(apop_diff / total_diff, 4) if total_diff else 0.0
    overall_survival = round(alive_diff / total_diff, 4) if total_diff else 0.0
    overall_adaptation = (
        round(sum(_cell_adaptation(c) for c in non_seed) / total_diff, 4)
        if total_diff
        else 0.0
    )
    overall_repro_per_hour = round(total_diff / elapsed_hours, 2) if total_diff else 0.0

    # --- Major Capability Upgrades (1 major upgrade = 1 human year) ---
    lineage_by_cell: dict[str, dict[str, Any]] = {}
    for row in lineage:
        if row.get("status") == "applied" and row.get("op") in (
            "differentiate",
            "mutate",
            "rewire",
        ):
            lineage_by_cell.setdefault(row["cell_id"], row)

    upgrades: list[dict[str, Any]] = []
    seen_niches: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
    seen_tiers: set[str] = set()
    seen_internal_loop = False
    seen_stateful = False
    upgraded_cell_ids: set[str] = set()

    for c in sorted(non_seed, key=lambda x: x.created_at):
        sig = (c.tier, tuple(sorted(c.subscribes)), tuple(sorted(c.emits)))
        has_internal = any(
            t.startswith("internal.") for t in (*c.subscribes, *c.emits)
        )
        lin = lineage_by_cell.get(c.cell_id)
        rationale = (lin.get("rationale") if lin else "") or c.role
        if sig not in seen_niches:
            seen_niches.add(sig)
            if c.tier == CellTier.ORGAN.value and c.tier not in seen_tiers:
                kind = "tier_leap_organ"
            elif c.tier == CellTier.TISSUE.value and c.tier not in seen_tiers:
                kind = "tier_leap_tissue"
            elif has_internal and not seen_internal_loop:
                kind = "internal_loop"
                seen_internal_loop = True
            else:
                kind = "new_capability"
            seen_tiers.add(c.tier)
            if has_internal:
                seen_internal_loop = True
            upgraded_cell_ids.add(c.cell_id)
            upgrades.append(
                {
                    "kind": kind,
                    "cell_id": c.cell_id,
                    "name": c.name,
                    "tier": c.tier,
                    "generation": _eff_gen(c.cell_id),
                    "rationale": rationale,
                    "ts": c.created_at,
                }
            )
        if c.state_bytes > 0 and not seen_stateful:
            seen_stateful = True
            upgrades.append(
                {
                    "kind": "stateful_memory",
                    "cell_id": c.cell_id,
                    "name": c.name,
                    "tier": c.tier,
                    "generation": _eff_gen(c.cell_id),
                    "rationale": f"演化出持久化记忆状态槽 ({c.state_bytes} B)",
                    "ts": max(c.created_at, c.updated_at),
                }
            )

    for row in sorted(lineage, key=lambda r: float(r.get("ts") or 0.0)):
        if row.get("status") != "applied":
            continue
        op = row.get("op")
        cid = row.get("cell_id", "")
        if op not in ("mutate", "rewire"):
            continue
        details = row.get("details") or {}
        if op == "mutate" and details.get("evolution_tier") == "micro_tune":
            # Parameter micro-tunes advance generation without artificially inflating biological age
            continue
        if op == "mutate" and cid in upgraded_cell_ids:
            # Already counted as a new niche unlock for this exact cell
            continue
        cell = cells_by_id.get(cid)
        upgrades.append(
            {
                "kind": "dna_mutation" if op == "mutate" else "topology_rewire",
                "cell_id": cid,
                "name": cell.name if cell else cid,
                "tier": cell.tier if cell else row.get("details", {}).get("tier", "cell"),
                "generation": row.get("generation", 2),
                "rationale": row.get("rationale", ""),
                "ts": float(row.get("ts") or now_ts),
            }
        )

    off = max(0, int(archived_upgrades_offset))
    upgrades.sort(key=lambda u: u["ts"])
    for idx, u in enumerate(upgrades, start=1):
        u["age_year"] = off + idx

    completed_years = off + len(upgrades)
    human_year_seconds = 365.25 * 86400.0
    if completed_years > 0:
        seconds_per_human_year = round(elapsed_seconds / completed_years, 2)
        if len(upgrades) >= 2:
            win = upgrades[-min(4, len(upgrades)) :]
            win_span = max(1.0, win[-1]["ts"] - win[0]["ts"])
            recent_seconds_per_year = round(win_span / (len(win) - 1), 2)
        else:
            recent_seconds_per_year = seconds_per_human_year
        last_ts = upgrades[-1]["ts"] if upgrades else now_ts
        since_last_s = max(0.0, now_ts - last_ts)
        next_progress = min(0.95, since_last_s / max(1.0, seconds_per_human_year))
        current_age_years = round(max(float(min_age_floor), completed_years + next_progress), 2)
        completed_years = max(completed_years, int(current_age_years))
        time_acceleration = round(
            human_year_seconds / max(1.0, seconds_per_human_year), 1
        )
    else:
        seconds_per_human_year = None
        recent_seconds_per_year = None
        next_progress = 0.0
        current_age_years = round(max(0.0, float(min_age_floor)), 2)
        time_acceleration = None

    return {
        "born_at": born_at,
        "elapsed_seconds": round(elapsed_seconds, 1),
        "growth": {
            "rule": "1_major_capability_upgrade_eq_1_human_year",
            "current_age_years": current_age_years,
            "completed_years": completed_years,
            "next_year_progress": round(next_progress, 4),
            "life_stage": _life_stage_key(current_age_years),
            "seconds_per_human_year": seconds_per_human_year,
            "recent_seconds_per_year": recent_seconds_per_year,
            "time_acceleration": time_acceleration,
            "major_upgrades_count": completed_years,
            "upgrades": list(reversed(upgrades))[:40],
        },
        "totals": {
            "species_count": len(species_list),
            "total_cells_all": len(cells),
            "total_differentiated": total_diff,
            "alive_cells": alive_diff,
            "apoptosed_cells": apop_diff,
            "total_generations": total_generations,
            "max_generation_depth": max_generation_depth,
            "overall_repro_per_hour": overall_repro_per_hour,
            "overall_culling_rate": overall_culling,
            "overall_survival_rate": overall_survival,
            "overall_adaptation_rate": overall_adaptation,
        },
        "species": (
            [s for s in species_list if s["alive_cells"] > 0]
            + [s for s in species_list if s["alive_cells"] == 0][:40]
        ),
    }


class ColonyController:
    """Thread-safe controller coordinating background polling, stem evolution, and SSE."""

    def __init__(
        self,
        runtime: CellRuntime,
        stem: StemCell,
        webhook_sensor: WebhookSensor | None = None,
        stimulus_sensor: EnvironmentStimulusSensor | None = None,
        sensory_system: AutopoieticSensorySystem | None = None,
        workspace_sensor: HostWorkspaceSensor | None = None,
        downloads_sensor: HostDownloadsSensor | None = None,
        poll_interval_s: float = 3.0,
        evolve_every: int = 2,
        auto_start: bool = True,
        pure_code_interval_s: float | None = None,
    ) -> None:
        self.runtime = runtime
        self.stem = stem
        # Live server wall-clock basal GC cadence (decouples energy drain from fast parallel polling!)
        if self.stem.basal_gc_min_interval_s <= 0.0:
            self.stem.basal_gc_min_interval_s = 28.0
        self.webhook_sensor = webhook_sensor
        self.stimulus_sensor = stimulus_sensor
        self.sensory_system = sensory_system or AutopoieticSensorySystem(
            self.runtime, enabled=False
        )
        self.poll_interval_s = max(0.5, poll_interval_s)
        raw_pc = (
            pure_code_interval_s
            if pure_code_interval_s is not None
            else float(os.environ.get("SMART_CELL_PURE_CODE_INTERVAL", "1.2") or "1.2")
        )
        self.pure_code_interval_s = max(0.4, min(self.poll_interval_s, raw_pc))
        self.evolve_every = max(1, evolve_every)
        self.running = auto_start
        self.started_at = time.time()
        self.poll_count = 0
        self.evolving = False
        self.last_report: dict[str, Any] | None = None

        self._lock = threading.RLock()
        self._state_cache_lock = threading.Lock()
        self._state_cache: dict[str, Any] | None = None
        self._state_cache_ts: float = 0.0
        self._state_cache_ttl_s: float = 1.0
        self._state_rebuilding: bool = False
        self._state_build_lock = threading.Lock()
        self._evolve_lock = threading.Lock()
        self._forage_lock = threading.Lock()
        self._explore_lock = threading.Lock()
        self._agency_lock = threading.Lock()
        self._speciate_lock = threading.Lock()
        self._stop = threading.Event()
        self._sse_lock = threading.Lock()
        self._subscribers: set[queue.Queue[str]] = set()
        self._thread: threading.Thread | None = None
        self._eco_thread: threading.Thread | None = None
        self._source_sensors: dict[str, BaseSensor] = {}
        self.foraging = ForagingEngine(self.runtime, enabled=True)
        self.explorer = OrganismExplorer(self.runtime, enabled=True, max_level_cap=5)
        ws_dir = self.runtime.store.db_path.parent / "organism_workspace"
        self.agency = OrganismAgency(self.runtime, workspace_dir=ws_dir, enabled=True)
        self.speciation = SpeciationEngine(
            self.runtime, enabled=True, max_alive_organisms=14, cooldown_sec=65.0
        )
        self.org_ecology = OrganismEcologyEngine(
            self.runtime, max_alive_organisms=14, cooldown_sec=30.0
        )
        self.missions = ExocortexMissionEngine(
            self.runtime, self.stem, self.agency, self.explorer
        )
        self.atoms = AtomicUnitRegistry(self.runtime, cooldown_sec=90.0)
        self.symbolic = EgglogSymbolicBrain(self.runtime, cooldown_sec=120.0)
        # Close the loop: organism's evolved egglog S-expression pipeline directly drives real user outputs at 0 tokens!
        self.runtime.symbolic_enricher = self.symbolic.enrich_output_payload
        self.verifier = VerificationAndPrivilegeEngine(
            self.runtime, stem=self.stem, missions=self.missions, symbolic=self.symbolic
        )
        self.work_engine = AutonomousWorkEngine(
            self.runtime,
            workspace_sensor=workspace_sensor,
            downloads_sensor=downloads_sensor,
            agency=self.agency,
            missions=self.missions,
        )
        self.last_forage: dict[str, Any] | None = None
        self.last_exploration: dict[str, Any] | None = None
        self.last_agency_action: dict[str, Any] | None = None
        self.last_speciation: dict[str, Any] | None = None
        self.last_ecology_step: dict[str, Any] | None = None
        self._restore_persisted_settings()
        self.sync_dynamic_sensors()

    def _restore_persisted_settings(self) -> None:
        saved = self.runtime.store.get_all_settings()
        if not saved:
            return
        if "daily_usd_budget" in saved:
            try:
                self.stem.daily_usd_budget = max(0.0, float(saved["daily_usd_budget"]))
            except ValueError:
                pass
        if "hourly_llm_limit" in saved:
            try:
                self.stem.hourly_llm_limit = max(0, int(saved["hourly_llm_limit"]))
            except ValueError:
                pass
        if "pure_code_turbo" in saved:
            self.stem.pure_code_turbo = saved["pure_code_turbo"].lower() in (
                "1",
                "true",
                "yes",
            )
        if "cpu_budget_pct" in saved:
            try:
                self.stem.turbo.set_cpu_budget(int(saved["cpu_budget_pct"]))
            except ValueError:
                pass
        if "goal" in saved and saved["goal"].strip():
            self.stem.goal = saved["goal"].strip()
        if "stimulus_intensity" in saved and self.stimulus_sensor is not None:
            try:
                self.stimulus_sensor.set_intensity(saved["stimulus_intensity"])
            except ValueError:
                pass
        if "foraging_enabled" in saved:
            self.foraging.enabled = saved["foraging_enabled"].lower() in (
                "1",
                "true",
                "yes",
            )
        if "organism_explore_enabled" in saved:
            self.explorer.enabled = saved["organism_explore_enabled"].lower() in (
                "1",
                "true",
                "yes",
            )
        if "organism_explore_max_level" in saved:
            try:
                self.explorer.max_level_cap = max(
                    0, min(5, int(saved["organism_explore_max_level"]))
                )
            except ValueError:
                pass
        if "agency_enabled" in saved:
            self.agency.enabled = saved["agency_enabled"].lower() in (
                "1",
                "true",
                "yes",
            )
        if "speciation_enabled" in saved:
            self.speciation.enabled = saved["speciation_enabled"].lower() in (
                "1",
                "true",
                "yes",
            )

    # --- Dynamic Information Sources ---
    def seed_default_sources(self) -> int:
        if self.runtime.store.list_sources():
            self.sync_dynamic_sensors()
            return 0
        added = 0
        for kind, name, target in DEFAULT_AI_TECH_SOURCES:
            src = SourceRecord(
                source_id=f"src_{kind}_{uuid.uuid4().hex[:6]}",
                kind=kind,
                name=name,
                target=target,
                enabled=True,
            )
            self.runtime.store.save_source(src)
            added += 1
        self.sync_dynamic_sensors()
        return added

    def sync_dynamic_sensors(self) -> None:
        with self._lock:
            records = self.runtime.store.list_sources()
            active_ids: set[str] = set()
            for rec in records:
                sensor_id = f"env:{rec.kind}:{rec.source_id}"
                if not rec.enabled:
                    if rec.source_id in self._source_sensors:
                        self.runtime.unregister_sensor(sensor_id)
                        self._source_sensors.pop(rec.source_id, None)
                    continue
                active_ids.add(rec.source_id)
                if rec.source_id not in self._source_sensors:
                    sensor = self._instantiate_source_sensor(rec, sensor_id)
                    if sensor is not None:
                        self._source_sensors[rec.source_id] = sensor
                        self.runtime.register_sensor(sensor)
            # Remove deleted sources
            for old_id in list(self._source_sensors.keys()):
                if old_id not in active_ids:
                    sensor = self._source_sensors.pop(old_id)
                    self.runtime.unregister_sensor(sensor.sensor_id)

    def _instantiate_source_sensor(self, rec: SourceRecord, sensor_id: str) -> BaseSensor | None:
        if rec.kind == "rss":
            return RSSSensor(
                [rec.target],
                max_items_per_feed=16,
                feed_name=rec.name,
                sensor_id=sensor_id,
                store=self.runtime.store,
            )
        if rec.kind == "http":
            return HttpEndpointSensor([rec.target], sensor_id=sensor_id)
        return None

    def list_sources(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for rec in self.runtime.store.list_sources():
            sensor = self._source_sensors.get(rec.source_id)
            item = rec.to_dict()
            item["sensor_id"] = f"env:{rec.kind}:{rec.source_id}"
            item["emitted_total"] = getattr(sensor, "emitted_total", 0) if sensor else 0
            item["last_poll_ts"] = getattr(sensor, "last_poll_ts", 0.0) if sensor else 0.0
            item["last_error"] = getattr(sensor, "last_error", None) if sensor else None
            out.append(item)
        return out

    def add_source(self, kind: str, name: str, target: str) -> dict[str, Any]:
        kind = kind.strip().lower()
        if kind not in ("rss", "http"):
            raise ValueError("kind_must_be_rss_or_http")
        target = target.strip()
        parsed = urllib.parse.urlparse(target)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("target_must_be_valid_http_or_https_url")
        name = name.strip()[:80] or parsed.netloc
        for existing in self.runtime.store.list_sources():
            if existing.kind == kind and existing.target == target:
                raise ValueError("source_already_exists")
        src = SourceRecord(
            source_id=f"src_{kind}_{uuid.uuid4().hex[:6]}",
            kind=kind,
            name=name,
            target=target,
            enabled=True,
        )
        self.runtime.store.save_source(src)
        self.sync_dynamic_sensors()
        # Poll newly added source immediately (non-evolving) without holding _lock during network I/O
        sensor = self._source_sensors.get(src.source_id)
        emitted = 0
        if sensor is not None:
            initial_signals = sensor.poll()
            emitted = len(initial_signals)
            if initial_signals:
                with self._lock:
                    for sig in initial_signals:
                        self.runtime.bus.publish(sig)
                    self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        self._broadcast_state()
        res = src.to_dict()
        res["initial_emitted"] = emitted
        res["last_error"] = getattr(sensor, "last_error", None) if sensor else None
        return res

    def toggle_source(self, source_id: str, enabled: bool) -> dict[str, Any]:
        ok = self.runtime.store.set_source_enabled(source_id, enabled)
        if not ok:
            return {"ok": False, "error": "source_not_found"}
        self.sync_dynamic_sensors()
        self._broadcast_state()
        return {"ok": True, "source_id": source_id, "enabled": enabled}

    def delete_source(self, source_id: str) -> dict[str, Any]:
        ok = self.runtime.store.delete_source(source_id)
        if not ok:
            return {"ok": False, "error": "source_not_found"}
        self.sync_dynamic_sensors()
        self._broadcast_state()
        return {"ok": True, "source_id": source_id}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._eco_thread = threading.Thread(target=self._eco_loop, daemon=True)
        self._eco_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self._eco_thread is not None:
            self._eco_thread.join(timeout=2.0)

    def _eco_loop(self) -> None:
        """Independent wall-clock macro-ecology heartbeat (every ~35s) decoupled from slow RSS fetches,
        so births, predation, cannibalism, thanatosis, hibernation, and speciation run visibly in real time."""
        eco_tick = 0
        # Short initial grace window so startup finishes cleanly before first ecological wave
        self._stop.wait(12.0)
        while not self._stop.is_set():
            if self.running:
                eco_tick += 1
                try:
                    self.trigger_ecology_step(mode="auto", force=False)
                except Exception:
                    pass
                try:
                    self._run_hunger_reflexes_bg()
                except Exception:
                    pass
                if eco_tick % 2 == 0 and self.speciation.enabled:
                    try:
                        self.trigger_speciation(force=False)
                    except Exception:
                        pass
                if self.sensory_system.enabled:
                    try:
                        bio_snap = self.sample_biosphere()
                        self.sensory_system.sync_organ_liveness(
                            abiotic_pressure=float(bio_snap.get("abiotic_pressure", 0.0))
                        )
                        if eco_tick % 2 == 1:
                            ev = self.sensory_system.evolve_sensory_organ(force=False)
                            if ev.get("ok"):
                                self._broadcast_state()
                        elif eco_tick % 4 == 2:
                            ds = self.sensory_system.discover_sources_for_organ()
                            if ds.get("ok"):
                                self._broadcast_state()
                        else:
                            op = self.sensory_system.optimize_sensory_organ(force=False)
                            if op.get("ok"):
                                self._broadcast_state()
                    except Exception:
                        pass
                # Autonomous functional atomic unit convergence & scarce privilege merit review (~every 105s-180s)
                if eco_tick % 3 == 0:
                    try:
                        cv = self.atoms.converge_redundant_atoms(force=False)
                        if cv.get("converged", 0) > 0:
                            self._broadcast_state()
                    except Exception:
                        pass
                    try:
                        pv = self.verifier.evaluate_and_allocate_privileges(force=False)
                        if pv.get("changes"):
                            self._broadcast_state()
                    except Exception:
                        pass
                    try:
                        sym = self.symbolic.run_reasoning_and_synthesis(force=False)
                        cx = self.symbolic.crossover_organism_pipelines() if (eco_tick % 6 == 0) else {}
                        if sym.get("pipelines_upgraded", 0) > 0 or cx.get("ok"):
                            self._broadcast_state()
                    except Exception:
                        pass
                # Low-frequency LLM verification, privileged bypass evolution, and hourly autonomous work delivery
                if eco_tick % 5 == 0:
                    try:
                        vr = self.verifier.run_verification_cycle(force=False)
                        if vr.get("ok"):
                            self._broadcast_state()
                        pe = self.verifier.run_privileged_llm_evolution(force=False)
                        if pe.get("ok"):
                            self._broadcast_state()
                    except Exception:
                        pass
                    try:
                        self.work_engine.discover_opportunities()
                        wd = self.work_engine.produce_hourly_deliverable(force=False)
                        if wd.get("ok"):
                            self._broadcast_state()
                    except Exception:
                        pass
                # Periodic SQLite retention pruning (~every 11 min) so DB size stays compact long-term
                if eco_tick % 20 == 0:
                    try:
                        self.runtime.cleanup_storage()
                    except Exception:
                        pass
            self._stop.wait(35.0)

    def _loop(self) -> None:
        next_poll_at = 0.0
        while not self._stop.is_set():
            now = time.monotonic()
            if self.running:
                if now >= next_poll_at:
                    try:
                        self.trigger_poll(auto_evolve=True)
                    except Exception:
                        pass
                    next_poll_at = time.monotonic() + self.poll_interval_s
                elif self.stem.pure_code_turbo and self.stem.is_pure_code_mode():
                    try:
                        self.trigger_pure_code_turbo()
                    except Exception:
                        pass
            if self.running and self.stem.pure_code_turbo and self.stem.is_pure_code_mode():
                wait_s = min(self.pure_code_interval_s, max(0.2, next_poll_at - time.monotonic()))
            else:
                wait_s = max(0.5, min(self.poll_interval_s, next_poll_at - time.monotonic()))
            self._stop.wait(wait_s)

    def subscribe_sse(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=32)
        with self._sse_lock:
            self._subscribers.add(q)
        return q

    def unsubscribe_sse(self, q: queue.Queue[str]) -> None:
        with self._sse_lock:
            self._subscribers.discard(q)

    def has_sse_subscribers(self) -> bool:
        with self._sse_lock:
            return bool(self._subscribers)

    def invalidate_state_cache(self) -> None:
        with self._state_cache_lock:
            self._state_cache = None
            self._state_cache_ts = 0.0

    def _broadcast_state(self, state: dict[str, Any] | None = None) -> None:
        self.invalidate_state_cache()
        if not self.has_sse_subscribers():
            return
        self._broadcast("state", state if state is not None else self.get_state())

    def _broadcast(self, event_name: str, payload: dict[str, Any]) -> None:
        self.invalidate_state_cache()
        with self._sse_lock:
            targets = list(self._subscribers)
        if not targets:
            return
        msg = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        for q in targets:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass

    def _report_to_dict(self, rep: MorphogenesisReport) -> dict[str, Any]:
        return {
            "tick": rep.tick,
            "driver": rep.driver,
            "degraded": rep.degraded,
            "applied": rep.applied,
            "rejected": rep.rejected,
            "apoptosed": rep.apoptosed,
            "usage": rep.usage.to_dict() if rep.usage else None,
            "quota": rep.quota,
            "ts": time.time(),
        }

    def _run_evolve(self, force: bool) -> dict[str, Any]:
        with self._evolve_lock:
            self.evolving = True
            self._broadcast_state()
            try:
                rep = self.stem.evolve_once(force=force)
                rep_dict = self._report_to_dict(rep)
                self.last_report = rep_dict
                return rep_dict
            finally:
                self.evolving = False

    def trigger_forage(
        self, mode: str = "auto", force: bool = False
    ) -> dict[str, Any]:
        acquired = self._forage_lock.acquire(blocking=force)
        if not acquired:
            return {"ok": True, "actions": [], "skipped_reason": "foraging_busy"}
        try:
            res = self.foraging.step(
                mode=mode,
                add_source_fn=self.add_source,
                max_alive_cells=self.stem.max_alive_cells,
                force=force,
            )
            payload = {"ok": True, **res.to_dict(), "ts": time.time()}
            if res.actions or force:
                self.last_forage = payload
                self._broadcast_state()
            return payload
        finally:
            self._forage_lock.release()

    def _compute_lifecycle_monotonic(
        self, cells: list[CellRecord], lineage_full: list[dict[str, Any]]
    ) -> dict[str, Any]:
        settings = self.runtime.store.get_all_settings()
        try:
            off = max(0, int(settings.get("archived_upgrades_offset", "0")))
        except ValueError:
            off = 0
        try:
            hw = max(0.0, float(settings.get("prime_age_high_water_years", "0.0")))
        except ValueError:
            hw = 0.0
        lc = build_lifecycle_stats(
            cells, lineage_full, archived_upgrades_offset=off, min_age_floor=hw
        )
        cur_age = float(lc.get("growth", {}).get("current_age_years", 0.0))
        if cur_age > hw + 0.05:
            self.runtime.store.set_setting("prime_age_high_water_years", f"{cur_age:.2f}")
        return lc

    def current_biological_age(self) -> float:
        cells = self.runtime.store.list_cells()
        lineage_full = self.runtime.store.list_lineage(limit=1000)
        lc = self._compute_lifecycle_monotonic(cells, lineage_full)
        return float(lc.get("growth", {}).get("current_age_years", 0.0))

    def trigger_organism_explore(
        self, action: str = "auto", query: str = "", force: bool = False
    ) -> dict[str, Any]:
        acquired = self._explore_lock.acquire(blocking=force)
        if not acquired:
            return {"ok": True, "skipped_reason": "explore_busy", "signals_emitted": 0}
        try:
            age = self.current_biological_age()

            def _l1_discover() -> dict[str, Any] | None:
                res = self.foraging.step(
                    mode="discover",
                    add_source_fn=self.add_source,
                    max_alive_cells=self.stem.max_alive_cells,
                    force=force,
                )
                return res.actions[0] if res.actions else None

            res = self.explorer.step(
                age_years=age,
                action_hint=action,
                custom_query=query,
                add_source_fn=self.add_source,
                foraging_discover_fn=_l1_discover,
                force=force,
            )
            payload = {**res.to_dict(), "ts": time.time()}
            if res.skipped_reason is None or force:
                self.last_exploration = payload
                self._broadcast_state()
            return payload
        finally:
            self._explore_lock.release()

    def _spawn_async_explore(self) -> None:
        if not self.explorer.enabled or self._explore_lock.locked():
            return
        t = threading.Thread(
            target=self.trigger_organism_explore,
            kwargs={"action": "auto", "query": "", "force": False},
            daemon=True,
        )
        t.start()

    def trigger_agency_action(
        self,
        action_type: str = "auto",
        custom_note: str = "",
        force: bool = False,
        is_test: bool = False,
    ) -> dict[str, Any]:
        acquired = self._agency_lock.acquire(blocking=force)
        if not acquired:
            return {"ok": True, "skipped_reason": "agency_busy"}
        try:
            age = self.current_biological_age()
            res = self.agency.execute_action(
                action_type=action_type,
                age_years=age,
                force=force,
                custom_note=custom_note,
                llm_extract_fn=self._make_doc_llm_extractor(),
                is_test=is_test,
            )
            payload = {**res, "ts": time.time()}
            if res.get("skipped_reason") is None or force:
                self.last_agency_action = payload
                self._broadcast_state()
            return payload
        finally:
            self._agency_lock.release()

    def trigger_permission_proposal(
        self, target_key: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        with self._agency_lock:
            age = self.current_biological_age()
            req = self.agency.evaluate_permission_needs(
                age_years=age, force=force, target_key=target_key
            )
            if req is not None:
                self._broadcast_state()
            return {"ok": True, "request": req}

    def decide_permission_request(
        self,
        req_id: str,
        approve: bool,
        note: str = "",
        scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._agency_lock:
            updated = self.agency.decide_request(
                req_id=req_id, approve=approve, note=note, scope_override=scope
            )
        self._broadcast_state()
        return {"ok": True, "request": updated}

    def grant_permission_direct(
        self,
        permission_key: str,
        scope: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._agency_lock:
            res = self.agency.set_permission(
                permission_key, granted=True, scope=scope or {}, source="human_direct"
            )
        self._broadcast_state()
        return {"ok": True, "permission_key": permission_key, "grant": res}

    def revoke_permission(self, permission_key: str, note: str = "") -> dict[str, Any]:
        with self._agency_lock:
            res = self.agency.revoke_permission(permission_key, note=note)
        self._broadcast_state()
        return {"ok": True, **res}

    def configure_permission(
        self, permission_key: str, scope: dict[str, Any]
    ) -> dict[str, Any]:
        with self._agency_lock:
            res = self.agency.update_permission_scope(permission_key, scope)
        self._broadcast_state()
        return {"ok": True, "permission_key": permission_key, "grant": res}

    def toggle_permission_active(
        self, permission_key: str, active: bool | None = None
    ) -> dict[str, Any]:
        with self._agency_lock:
            next_val = (
                bool(active)
                if active is not None
                else (not self.agency.is_permission_active(permission_key))
            )
            res = self.agency.set_permission_active(permission_key, next_val)
        self._broadcast_state()
        return res

    def _make_doc_llm_extractor(self) -> Any:
        def _llm_extract(doc_snippet: str) -> dict[str, Any] | None:
            res = self.missions._call_gemini_exocortex(
                "请从下面 API 文档或报错信息中提取/修正目标接口所需的 JSON 请求体结构模板，仅返回一个合法 JSON 对象（不要 Markdown 代码块、不要解释）。"
                "字符串字段可用占位符 {{title}}, {{summary}}, {{note}}, {{organism}}, {{event_type}}, {{severity}}, {{age_years}}, {{stage}}, {{ts}}：\n\n"
                + doc_snippet
            )
            if res is None:
                return None
            txt, _ = res
            txt = txt.strip()
            if txt.startswith("```"):
                txt = txt.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
            try:
                parsed = json.loads(txt)
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None

        return _llm_extract

    def learn_permission_doc(
        self, permission_key: str, doc_url: str | None = None
    ) -> dict[str, Any]:
        with self._agency_lock:
            res = self.agency.learn_api_schema(
                permission_key, doc_url=doc_url, llm_extract_fn=self._make_doc_llm_extractor()
            )
        if res.get("ok"):
            self._broadcast_state()
        return res

    def read_agency_file(self, rel_path: str) -> dict[str, Any] | None:
        return self.agency.read_workspace_file(rel_path)

    def sample_biosphere(self) -> dict[str, Any]:
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        alive_cells = self.runtime.store.alive_cells()
        turbo_st = self.stem.turbo_status()
        return sample_abiotic_biosphere(
            alive_orgs,
            alive_cells,
            base_max_organisms=self.org_ecology.max_alive_organisms,
            cpu_budget_pct=int(turbo_st.get("cpu_budget_pct", 50)),
            turbo_active=bool(turbo_st.get("active")),
        )

    def trigger_speciation(
        self,
        founder_cell_id: str | None = None,
        parent_organism_id: str | None = None,
        custom_name: str = "",
        force: bool = False,
    ) -> dict[str, Any]:
        acquired = self._speciate_lock.acquire(blocking=force)
        if not acquired:
            return {"ok": True, "skipped_reason": "speciation_busy"}
        try:
            bio = self.sample_biosphere()
            res = self.speciation.speciate(
                founder_cell_id=founder_cell_id,
                parent_organism_id=parent_organism_id,
                custom_name=custom_name,
                force=force,
                biosphere=bio,
            )
            payload = {**res, "ts": time.time()}
            if res.get("ok") and res.get("organism"):
                self.last_speciation = payload
                self._broadcast_state()
            return payload
        finally:
            self._speciate_lock.release()

    def trigger_sensory_action(
        self,
        action: str = "evolve",
        organism_id: str | None = None,
        modality: str | None = None,
        organ_id: str | None = None,
        force: bool = True,
    ) -> dict[str, Any]:
        if action == "discover":
            res = self.sensory_system.discover_sources_for_organ(organ_id=organ_id)
        elif action == "optimize":
            res = self.sensory_system.optimize_sensory_organ(organ_id=organ_id, force=force)
        else:
            res = self.sensory_system.evolve_sensory_organ(
                organism_id=organism_id, modality=modality, force=force
            )
        if res.get("ok"):
            self._broadcast_state()
        return res

    def trigger_ecology_step(
        self,
        mode: str = "auto",
        parent_organism_id: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        acquired = self._speciate_lock.acquire(blocking=force)
        if not acquired:
            return {"ok": True, "actions": [], "skipped_reason": "ecology_busy"}
        try:
            bio = self.sample_biosphere()
            res = self.org_ecology.step(
                mode=mode, parent_org_id=parent_organism_id, force=force, biosphere=bio
            )
            payload = {**res, "ts": time.time()}
            if res.get("actions") or force:
                self.last_ecology_step = payload
                self._broadcast_state()
            return payload
        finally:
            self._speciate_lock.release()

    def submit_mission(
        self,
        title: str,
        prompt: str,
        preferred_org_id: str | None = None,
        allow_exocortex: bool = True,
    ) -> dict[str, Any]:
        age = self.current_biological_age()
        res = self.missions.run_mission(
            title=title,
            prompt=prompt,
            preferred_org_id=preferred_org_id,
            allow_exocortex=allow_exocortex,
            age_years=age,
        )
        self._broadcast_state()
        return res

    def rate_mission(self, mission_id: str, rating: int) -> dict[str, Any]:
        res = self.missions.rate_mission(mission_id, rating)
        self._broadcast_state()
        return res

    def _run_hunger_reflexes_bg(self) -> None:
        if not self._speciate_lock.acquire(blocking=False):
            return
        try:
            q = self.stem.quota_status()
            now_ts = time.time()
            sigs = self.runtime.store.recent_signals(limit=30)
            fresh_cnt = sum(1 for s in sigs if (now_ts - float(s.get("ts", 0))) < 120)
            bio = self.sample_biosphere()
            evs = self.org_ecology.run_hunger_survival_reflexes(
                quota_status=q,
                fresh_signal_count=fresh_cnt,
                trigger_forage_fn=lambda: self.trigger_forage(mode="auto", force=False),
                trigger_explore_fn=self._spawn_async_explore,
                biosphere=bio,
                force=False,
            )
            if evs:
                self._broadcast_state()
        finally:
            self._speciate_lock.release()

    def _spawn_async_agency(self, evaluate_request: bool = False) -> None:
        if not self.agency.enabled or self._agency_lock.locked():
            return

        def _worker() -> None:
            self.trigger_agency_action(action_type="auto", force=False)
            if evaluate_request:
                self.trigger_permission_proposal(force=False)

        threading.Thread(target=_worker, daemon=True).start()

    def trigger_poll(self, auto_evolve: bool = False) -> dict[str, Any]:
        # Run network/disk sensor polling in parallel OUTSIDE self._lock so API/controls never stall!
        collected = self.runtime.collect_sensor_signals()
        with self._lock:
            dispatched = self.runtime.ingest_batch(collected)
            self.poll_count += 1
            should_evolve = auto_evolve and (self.poll_count % self.evolve_every == 0)
            should_forage = (
                auto_evolve
                and self.foraging.enabled
                and (self.poll_count % 2 == 0)
            )
            should_explore = (
                auto_evolve
                and self.explorer.enabled
                and (self.poll_count % 3 == 0)
            )
            should_act = (
                auto_evolve
                and self.agency.enabled
                and (self.poll_count % 5 == 0)
            )
            should_propose = auto_evolve and self.agency.enabled and (self.poll_count % 6 == 0)
            should_speciate = auto_evolve and self.speciation.enabled and (self.poll_count % 8 == 0)
            should_macro_eco = auto_evolve and (self.poll_count % 10 == 0)
        rep_dict = self._run_evolve(force=False) if should_evolve else None
        forage_dict = self.trigger_forage(mode="auto", force=False) if should_forage else None
        if should_explore:
            self._spawn_async_explore()
        if should_act or should_propose:
            self._spawn_async_agency(evaluate_request=should_propose)
        if should_speciate:
            threading.Thread(
                target=self.trigger_speciation, kwargs={"force": False}, daemon=True
            ).start()
        if should_macro_eco:
            threading.Thread(
                target=self.trigger_ecology_step,
                kwargs={"mode": "auto", "force": False},
                daemon=True,
            ).start()
        if auto_evolve and (self.poll_count % 4 == 0):
            threading.Thread(
                target=self._run_hunger_reflexes_bg,
                daemon=True,
            ).start()
        self._broadcast_state()
        return {
            "dispatched": dispatched,
            "poll_count": self.poll_count,
            "report": rep_dict,
            "forage": forage_dict,
        }

    def trigger_evolve(self) -> dict[str, Any]:
        rep_dict = self._run_evolve(force=True)
        self._broadcast_state()
        return rep_dict

    def trigger_pure_code_turbo(self) -> dict[str, Any] | None:
        with self._evolve_lock:
            rep = self.stem.evolve_pure_code_turbo()
            if rep is None:
                return None
            rep_dict = self._report_to_dict(rep)
            self.last_report = rep_dict
        self._broadcast_state()
        return rep_dict

    def trigger_stimulus_burst(
        self, count: int = 12, auto_evolve: bool = True
    ) -> dict[str, Any]:
        if self.stimulus_sensor is None:
            self.stimulus_sensor = EnvironmentStimulusSensor(intensity="high")
            self.runtime.register_sensor(self.stimulus_sensor)
        with self._lock:
            signals = self.stimulus_sensor.generate_burst(count=count)
            for sig in signals:
                self.runtime.bus.publish(sig)
            dispatched = self.runtime.bus.drain(
                on_dispatch=self.runtime.store.record_signal
            )
        rep_dict = self._run_evolve(force=False) if auto_evolve else None
        self._broadcast_state()
        return {
            "ok": True,
            "injected": len(signals),
            "dispatched": dispatched,
            "topics": sorted({s.topic for s in signals}),
            "report": rep_dict,
        }

    def push_webhook(self, subtopic: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.webhook_sensor is None:
            raise RuntimeError("webhook_sensor_not_enabled")
        with self._lock:
            sig = self.webhook_sensor.push(subtopic, payload)
            dispatched = self.runtime.poll_sensor(self.webhook_sensor)
        self._broadcast_state()
        return {"signal_id": sig.id, "topic": sig.topic, "dispatched": dispatched}

    def submit_feedback(
        self, output_id: str, score: int, note: str = ""
    ) -> dict[str, Any]:
        cur = self.runtime.store.get_feedback_verdict(output_id)
        if cur == score:
            return {
                "ok": True,
                "output_id": output_id,
                "score": score,
                "affected": [],
                "already": True,
                "flipped": False,
            }
        with self._lock:
            ok, affected = self.runtime.submit_feedback(output_id, score, note)
        if ok:
            self._broadcast_state()
        return {
            "ok": ok,
            "output_id": output_id,
            "score": score,
            "affected": affected,
            "already": False,
            "flipped": cur != 0,
        }

    def search_outputs(self, query: str, limit: int = 50) -> list[dict[str, Any]]:
        """Full-history keyword search so users can locate OLD outputs for feedback."""
        outs = self.runtime.store.search_outputs(query, limit=limit)
        fb_by_output: dict[str, list[dict[str, Any]]] = {}
        for row in self.runtime.store.recent_feedback(limit=200):
            fb_by_output.setdefault(row["output_id"], []).append(
                {"score": row["score"], "note": row["note"], "ts": row["ts"]}
            )
        return [
            {
                "output_id": o.output_id,
                "trace_id": o.trace_id,
                "source_cell": o.source_cell,
                "topic": o.topic,
                "title": o.title,
                "body": o.body,
                "severity": o.severity,
                "ts": o.ts,
                "feedback": fb_by_output.get(o.output_id, []),
            }
            for o in outs
        ]

    def set_control(
        self,
        running: bool | None = None,
        goal: str | None = None,
        hourly_llm_limit: int | None = None,
        daily_usd_budget: float | None = None,
        pure_code_turbo: bool | None = None,
        cpu_budget_pct: int | None = None,
        stimulus_intensity: str | None = None,
        foraging_enabled: bool | None = None,
        organism_explore_enabled: bool | None = None,
        organism_explore_max_level: int | None = None,
        agency_enabled: bool | None = None,
        webhook_push_enabled: bool | None = None,
        speciation_enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if running is not None:
                self.running = bool(running)
            if goal is not None and goal.strip():
                self.stem.goal = goal.strip()
                self.runtime.store.set_setting("goal", self.stem.goal)
            if hourly_llm_limit is not None:
                self.stem.hourly_llm_limit = max(0, int(hourly_llm_limit))
                self.runtime.store.set_setting(
                    "hourly_llm_limit", self.stem.hourly_llm_limit
                )
            if daily_usd_budget is not None:
                self.stem.daily_usd_budget = max(0.0, float(daily_usd_budget))
                self.runtime.store.set_setting(
                    "daily_usd_budget", self.stem.daily_usd_budget
                )
            if pure_code_turbo is not None:
                self.stem.pure_code_turbo = bool(pure_code_turbo)
                self.runtime.store.set_setting(
                    "pure_code_turbo", "true" if self.stem.pure_code_turbo else "false"
                )
            if cpu_budget_pct is not None:
                self.stem.turbo.set_cpu_budget(int(cpu_budget_pct))
                self.runtime.store.set_setting(
                    "cpu_budget_pct", self.stem.turbo.cpu_budget_pct
                )
            if stimulus_intensity is not None:
                if self.stimulus_sensor is None:
                    self.stimulus_sensor = EnvironmentStimulusSensor(intensity="off")
                    self.runtime.register_sensor(self.stimulus_sensor)
                lvl = self.stimulus_sensor.set_intensity(stimulus_intensity)
                self.runtime.store.set_setting("stimulus_intensity", lvl)
            if foraging_enabled is not None:
                self.foraging.enabled = bool(foraging_enabled)
                self.runtime.store.set_setting(
                    "foraging_enabled", "true" if self.foraging.enabled else "false"
                )
            if organism_explore_enabled is not None:
                self.explorer.enabled = bool(organism_explore_enabled)
                self.runtime.store.set_setting(
                    "organism_explore_enabled",
                    "true" if self.explorer.enabled else "false",
                )
            if organism_explore_max_level is not None:
                self.explorer.max_level_cap = max(
                    0, min(5, int(organism_explore_max_level))
                )
                self.runtime.store.set_setting(
                    "organism_explore_max_level", self.explorer.max_level_cap
                )
            if agency_enabled is not None:
                self.agency.enabled = bool(agency_enabled)
                self.runtime.store.set_setting(
                    "agency_enabled", "true" if self.agency.enabled else "false"
                )
            if webhook_push_enabled is not None:
                self.agency.set_permission_active(
                    "external_webhook_post", bool(webhook_push_enabled)
                )
            if speciation_enabled is not None:
                self.speciation.enabled = bool(speciation_enabled)
                self.runtime.store.set_setting(
                    "speciation_enabled",
                    "true" if self.speciation.enabled else "false",
                )
            running_val = self.running
            goal_val = self.stem.goal
            hourly_val = self.stem.hourly_llm_limit
            daily_val = self.stem.daily_usd_budget
            stimulus_val = (
                self.stimulus_sensor.status()
                if self.stimulus_sensor is not None
                else {"intensity": "off", "batch_size": 0, "emitted_total": 0, "last_poll_ts": 0.0}
            )
        age_years = self.current_biological_age()
        res = {
            "running": running_val,
            "goal": goal_val,
            "hourly_llm_limit": hourly_val,
            "daily_usd_budget": daily_val,
            "quota": self.stem.quota_status(),
            "turbo": self.stem.turbo_status(),
            "stimulus": stimulus_val,
            "foraging": {**self.foraging.summary(), "last_step": self.last_forage},
            "explorer": {**self.explorer.summary(age_years=age_years), "last_step": self.last_exploration},
            "agency": {**self.agency.snapshot(age_years=age_years), "last_action": self.last_agency_action},
        }
        self._broadcast_state()
        return res

    def get_cell_code(self, cell_id: str) -> dict[str, Any] | None:
        cell = self.runtime.store.get_cell(cell_id)
        if not cell:
            return None
        code = ""
        if cell.code_path and Path(cell.code_path).exists():
            code = Path(cell.code_path).read_text(encoding="utf-8")
        elif cell.kind == "seed":
            code = "# 内核内置不可变效应器 (seed_user_effector)"
        return {
            "cell_id": cell.cell_id,
            "name": cell.name,
            "role": cell.role,
            "kind": cell.kind,
            "tier": cell.tier,
            "members": cell.members,
            "status": cell.status,
            "generation": cell.generation,
            "parent_id": cell.parent_id,
            "energy": cell.energy,
            "invocations": cell.invocations,
            "emit_count": cell.emit_count,
            "error_count": cell.error_count,
            "positive_feedback": cell.positive_feedback,
            "negative_feedback": cell.negative_feedback,
            "subscribes": cell.subscribes,
            "emits": cell.emits,
            "apoptosis_reason": cell.apoptosis_reason,
            "state_json": cell.state_json,
            "state_bytes": cell.state_bytes,
            "code": code,
        }

    def get_cell_audit(self, cell_id: str) -> dict[str, Any] | None:
        info = self.get_cell_code(cell_id)
        if info is None:
            return None
        audit = self.runtime.store.cell_audit(cell_id, limit=30)
        return {
            "cell": info,
            "summary": audit["summary"],
            "executions": audit["executions"],
            "user_outputs": audit["user_outputs"],
            "energy_ledger": audit["energy_ledger"],
            "lineage": audit["lineage"],
        }

    def get_state(self, fresh: bool = False) -> dict[str, Any]:
        """Stale-while-revalidate: /api/state GET never blocks on a full multi-SQLite rebuild.
        Returns the cached snapshot instantly and refreshes it in the background when stale."""
        now_m = time.monotonic()
        with self._state_cache_lock:
            cached = self._state_cache
            fresh_enough = cached is not None and (now_m - self._state_cache_ts) < self._state_cache_ttl_s
        if fresh:
            return self._build_state()
        if fresh_enough:
            return cached
        if cached is not None:
            self._kick_state_rebuild()
            return cached
        # Single-flight cold/just-invalidated rebuild: at most ONE thread builds; others wait briefly
        # and then serve the freshly built snapshot, so concurrent GETs never multiply slow builds.
        with self._state_build_lock:
            with self._state_cache_lock:
                built_now = self._state_cache
                if built_now is not None:
                    return built_now
            return self._build_state()

    def _kick_state_rebuild(self) -> None:
        with self._state_cache_lock:
            if self._state_rebuilding:
                return
            self._state_rebuilding = True
        threading.Thread(target=self._rebuild_state_bg, daemon=True).start()

    def _rebuild_state_bg(self) -> None:
        try:
            state = self._build_state()
            with self._state_cache_lock:
                self._state_cache = state
                self._state_cache_ts = time.monotonic()
        except Exception:
            pass
        finally:
            with self._state_cache_lock:
                self._state_rebuilding = False

    def _build_state(self) -> dict[str, Any]:
        if True:
            cells = self.runtime.store.list_cells()
            outputs = self.runtime.store.list_outputs(limit=30)
            signals = self.runtime.store.recent_signals(limit=40)
            unhandled = self.runtime.store.recent_unhandled_signals(limit=25)
            sensors_snap = self.runtime.snapshot_sensors()
            lineage_full = self.runtime.store.list_lineage(limit=500)
            lineage = lineage_full[-60:]
            ledger = self.runtime.store.energy_history(limit=50)
            fb_rows = self.runtime.store.recent_feedback(limit=50)

            fb_by_output: dict[str, list[dict[str, Any]]] = {}
            for row in fb_rows:
                fb_by_output.setdefault(row["output_id"], []).append(
                    {"score": row["score"], "note": row["note"], "ts": row["ts"]}
                )

            model_name = getattr(self.stem.brain, "model", None) or "heuristic"
            usage_summary = self.runtime.store.llm_usage_summary(
                session_since=self.started_at, recent_limit=30
            )
            in_rate, out_rate = get_model_rates(self.stem.brain.driver_name, model_name)
            usage_summary["rates_per_1m"] = {"input": in_rate, "output": out_rate}
            quota_status = self.stem.quota_status()
            # Keep SSE /api/state payload lean over long runs: all alive cells + newest 60 apoptosed cells
            alive_cells = [c for c in cells if c.status == CellStatus.ALIVE.value]
            dead_cells = sorted(
                [c for c in cells if c.status != CellStatus.ALIVE.value],
                key=lambda c: c.updated_at,
                reverse=True,
            )[:60]
            visible_cells = alive_cells + dead_cells
            lc = self._compute_lifecycle_monotonic(cells, lineage_full)
            age_years = float(lc["growth"]["current_age_years"])
            turbo_status = self.stem.turbo_status()
            foraging_state = {
                **self.foraging.summary(),
                "last_step": self.last_forage,
            }
            explorer_state = {
                **self.explorer.summary(age_years=age_years),
                "last_step": self.last_exploration,
            }
            agency_state = {
                **self.agency.snapshot(age_years=age_years),
                "last_action": self.last_agency_action,
            }
            serialized_cells = [
                {
                    "cell_id": c.cell_id,
                    "name": c.name,
                    "role": c.role,
                    "kind": c.kind,
                    "tier": c.tier,
                    "organism_id": c.organism_id or "org_prime",
                    "atom_id": c.atom_id or "",
                    "members": c.members,
                    "status": c.status,
                    "generation": c.generation,
                    "parent_id": c.parent_id,
                    "energy": c.energy,
                    "metabolic_rate": c.metabolic_rate,
                    "spawn_tokens": c.spawn_tokens,
                    "avg_exec_ms": c.avg_exec_ms,
                    "state_bytes": c.state_bytes,
                    "fitness": self.runtime.metabolism.fitness_score(c),
                    "hunger": self.runtime.metabolism.cell_hunger(c),
                    "immortal": c.immortal,
                    "invocations": c.invocations,
                    "emit_count": c.emit_count,
                    "error_count": c.error_count,
                    "positive_feedback": c.positive_feedback,
                    "negative_feedback": c.negative_feedback,
                    "age_ticks": c.age_ticks,
                    "subscribes": c.subscribes,
                    "emits": c.emits,
                    "apoptosis_reason": c.apoptosis_reason,
                }
                for c in visible_cells
            ]
            all_org_records = self.runtime.store.list_organisms()
            alive_prey_cnt = max(
                0, sum(1 for o in all_org_records if o.status == "alive" and o.organism_id != "org_prime")
            )
            now_ts = time.time()
            fresh_sig_cnt = sum(1 for s in signals if (now_ts - float(s.get("ts", 0))) < 120)
            organism_mind = build_organism_mind(
                age_years=age_years,
                cells=serialized_cells,
                evolving=self.evolving,
                turbo_active=bool(turbo_status.get("active")),
                foraging_state=foraging_state,
                exploration_state=explorer_state,
                agency_state=agency_state,
                recent_signals=signals,
                recent_outputs=outputs,
                running=self.running,
                recent_feedback=fb_rows,
                last_report=self.last_report,
                quota_status=quota_status,
                alive_prey_count=alive_prey_cnt,
            )
            sensor_list = [
                {"id": s.sensor_id, "type": type(s).__name__, "topic": _sensor_topic(s)}
                for s in sensors_snap
            ]
            org_relations = self.runtime.store.list_organism_relations(limit=60)
            org_events = self.runtime.store.list_organism_events(limit=160)
            organisms_tree = build_organisms_hierarchy(
                organisms=all_org_records,
                cells=cells,
                sensors=sensor_list,
                prime_age_years=age_years,
                prime_mind=organism_mind,
                relations=org_relations,
                quota_status=quota_status,
                fresh_signal_count=fresh_sig_cnt,
            )
            alive_orgs_list = [o for o in organisms_tree if o["status"] == "alive"]
            extinct_orgs_list = [o for o in organisms_tree if o["status"] != "alive"]
            food_web = self.org_ecology.compute_food_web(organisms_tree, org_relations)
            biosphere = self.sample_biosphere()
            codex_data = build_codex_and_chronicle(organisms_tree, org_events, org_relations)
            human_mirror = infer_human_activity_mirror(organisms_tree, signals)
            macro_ecology = {
                "season": current_ecosystem_season(),
                "food_web": food_web,
                "relations": org_relations,
                "events": org_events,
                "last_step": self.last_ecology_step,
                "stats": {
                    "alive_organisms": len(alive_orgs_list),
                    "extinct_organisms": len(extinct_orgs_list),
                    "max_alive_organisms": self.org_ecology.max_alive_organisms,
                    "symbiosis_bonds": sum(1 for r in org_relations if r["relation_type"] == "symbiosis"),
                    "competition_links": sum(1 for r in org_relations if r["relation_type"] == "competition"),
                    "lineage_links": sum(1 for r in org_relations if r["relation_type"] == "lineage"),
                    "total_offspring": sum(int(o.get("offspring_count", 0)) for o in organisms_tree),
                },
            }
            payload_state = {
                "biosphere": biosphere,
                "codex": codex_data,
                "human_mirror": human_mirror,
                "atoms": self.atoms.summary(),
                "symbolic": self.symbolic.status(),
                "verification": self.verifier.status(),
                "work_engine": self.work_engine.status(),
                "exclusive_consumption": {
                    **self.runtime.store.consumption_stats(),
                    "session_consumed": self.runtime.exclusive_consumed_count,
                    "contested_skips": self.runtime.exclusive_contested_skips,
                },
                "db_stats": self.runtime.store.db_stats(),
                "driver": self.stem.brain.driver_name,
                "model": model_name,
                "usage": usage_summary,
                "quota": quota_status,
                "turbo": turbo_status,
                "stimulus": (
                    self.stimulus_sensor.status()
                    if self.stimulus_sensor is not None
                    else {"intensity": "off", "batch_size": 0, "emitted_total": 0, "last_poll_ts": 0.0}
                ),
                "sensory": self.sensory_system.status(),
                "goal": self.stem.goal,
                "running": self.running,
                "evolving": self.evolving,
                "poll_count": self.poll_count,
                "tick": self.stem.tick_count,
                "poll_interval_s": self.poll_interval_s,
                "evolve_every": self.evolve_every,
                "last_report": self.last_report,
                "sources": self.list_sources(),
                "ecology": self.runtime.metabolism.ecology_summary(),
                "sensors": sensor_list,
                "unhandled_topics": sorted(StemCell.extract_unhandled_by_topic(cells, unhandled).keys()),
                "topology": build_topology(sensors_snap, cells),
                "capabilities": build_capabilities_summary(sensors_snap, cells, lineage_full),
                "lifecycle": lc,
                "foraging": foraging_state,
                "explorer": explorer_state,
                "agency": agency_state,
                "organism": organism_mind,
                "organisms": (
                    alive_orgs_list
                    + sorted(
                        extinct_orgs_list,
                        key=lambda o: float(o.get("extinct_at") or o.get("created_at") or 0.0),
                        reverse=True,
                    )[:32]
                ),
                "macro_ecology": macro_ecology,
                "missions": self.runtime.store.list_missions(limit=25),
                "speciation": {
                    "enabled": self.speciation.enabled,
                    "max_alive_organisms": self.speciation.max_alive_organisms,
                    "alive_organisms": len(alive_orgs_list),
                    "pressure": self.speciation.evaluate_pressure(),
                    "last_speciation": self.last_speciation,
                },
                "cells": serialized_cells,
                "outputs": [
                    {
                        "output_id": o.output_id,
                        "trace_id": o.trace_id,
                        "source_cell": o.source_cell,
                        "topic": o.topic,
                        "title": o.title,
                        "body": o.body,
                        "severity": o.severity,
                        "ts": o.ts,
                        "feedback": fb_by_output.get(o.output_id, []),
                    }
                    for o in outputs
                ],
                "signals": signals,
                "lineage": lineage,
                "energy_ledger": ledger,
            }
            with self._state_cache_lock:
                self._state_cache = payload_state
                self._state_cache_ts = time.monotonic()
            return payload_state


_STATIC_DIR = Path(__file__).resolve().parent / "static"
DASHBOARD_HTML = (_STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")


def create_web_server(
    controller: ColonyController, host: str = "127.0.0.1", port: int = 37429
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            use_gzip = len(body) >= 4096 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
            if use_gzip:
                body = gzip.compress(body, compresslevel=5)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if use_gzip:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > MAX_REQUEST_BODY:
                raise ValueError("request_body_too_large")
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            if not raw.strip():
                return {}
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("json_body_must_be_object")
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                body = DASHBOARD_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/state":
                self._send_json(200, controller.get_state())
                return

            if path == "/api/outputs/search":
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                query = str((qs.get("q") or [""])[0]).strip()
                if not query:
                    self._send_json(200, {"query": "", "results": []})
                    return
                results = controller.search_outputs(query)
                self._send_json(200, {"query": query, "results": results})
                return

            if path == "/api/sources":
                self._send_json(200, {"sources": controller.list_sources()})
                return

            if path == "/api/events":
                self._handle_sse()
                return

            if path.startswith("/api/cell/") and path.endswith("/code"):
                cell_id = urllib.parse.unquote(path[len("/api/cell/") : -len("/code")])
                info = controller.get_cell_code(cell_id)
                if info is None:
                    self._send_json(404, {"error": "cell_not_found"})
                else:
                    self._send_json(200, info)
                return

            if path.startswith("/api/cell/") and path.endswith("/audit"):
                cell_id = urllib.parse.unquote(path[len("/api/cell/") : -len("/audit")])
                audit = controller.get_cell_audit(cell_id)
                if audit is None:
                    self._send_json(404, {"error": "cell_not_found"})
                else:
                    self._send_json(200, audit)
                return

            if path == "/api/agency/file":
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                rel = (qs.get("path") or [""])[0]
                try:
                    info = controller.read_agency_file(rel)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                if info is None:
                    self._send_json(404, {"error": "file_not_found"})
                else:
                    self._send_json(200, info)
                return

            self._send_json(404, {"error": "not_found"})

        def _handle_sse(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = controller.subscribe_sse()
            try:
                init_payload = json.dumps(controller.get_state(), ensure_ascii=False)
                self.wfile.write(f"event: state\ndata: {init_payload}\n\n".encode("utf-8"))
                self.wfile.flush()
                while not controller._stop.is_set():
                    try:
                        chunk = q.get(timeout=10.0)
                        self.wfile.write(chunk.encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                controller.unsubscribe_sse(q)

        def do_POST(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json_body()
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": f"bad_json:{exc}"})
                return

            if path == "/api/tick":
                self._send_json(200, controller.trigger_poll(auto_evolve=False))
                return

            if path == "/api/evolve":
                self._send_json(200, controller.trigger_evolve())
                return

            if path == "/api/feedback":
                oid = str(body.get("output_id", "")).strip()
                try:
                    score = int(body.get("score", 0))
                except (TypeError, ValueError):
                    self._send_json(400, {"error": "invalid_score"})
                    return
                if not oid or score not in (-1, 1):
                    self._send_json(400, {"error": "output_id_and_score_1_or_neg1_required"})
                    return
                note = str(body.get("note", ""))[:200]
                res = controller.submit_feedback(oid, score, note)
                self._send_json(200 if res["ok"] else 404, res)
                return

            if path == "/api/settings/set":
                key = body.get("key")
                value = body.get("value")
                if key:
                    controller.runtime.store.set_setting(key, value)
                    controller._broadcast_state()
                self._send_json(200, {"ok": True})
                return

            if path == "/api/control":
                running = body.get("running")
                goal = body.get("goal")
                hourly_limit = body.get("hourly_llm_limit")
                daily_budget = body.get("daily_usd_budget")
                pure_code_turbo = body.get("pure_code_turbo")
                cpu_budget_pct = body.get("cpu_budget_pct")
                stimulus_intensity = body.get("stimulus_intensity")
                foraging_enabled = body.get("foraging_enabled")
                organism_explore_enabled = body.get("organism_explore_enabled")
                organism_explore_max_level = body.get("organism_explore_max_level")
                agency_enabled = body.get("agency_enabled")
                webhook_push_enabled = body.get("webhook_push_enabled")
                speciation_enabled = body.get("speciation_enabled")
                if organism_explore_max_level is not None:
                    try:
                        organism_explore_max_level = int(organism_explore_max_level)
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_organism_explore_max_level"})
                        return
                if hourly_limit is not None:
                    try:
                        hourly_limit = int(hourly_limit)
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_hourly_llm_limit"})
                        return
                if daily_budget is not None:
                    try:
                        daily_budget = float(daily_budget)
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_daily_usd_budget"})
                        return
                if cpu_budget_pct is not None:
                    try:
                        cpu_budget_pct = int(cpu_budget_pct)
                    except (TypeError, ValueError):
                        self._send_json(400, {"error": "invalid_cpu_budget_pct"})
                        return
                try:
                    res = controller.set_control(
                        running=running,
                        goal=goal,
                        hourly_llm_limit=hourly_limit,
                        daily_usd_budget=daily_budget,
                        pure_code_turbo=pure_code_turbo,
                        cpu_budget_pct=cpu_budget_pct,
                        stimulus_intensity=stimulus_intensity,
                        foraging_enabled=foraging_enabled,
                        organism_explore_enabled=organism_explore_enabled,
                        organism_explore_max_level=organism_explore_max_level,
                        agency_enabled=agency_enabled,
                        webhook_push_enabled=webhook_push_enabled,
                        speciation_enabled=speciation_enabled,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path == "/api/stimulus/burst":
                try:
                    cnt = int(body.get("count", 12))
                except (TypeError, ValueError):
                    cnt = 12
                auto_ev = bool(body.get("evolve", True))
                self._send_json(
                    200,
                    controller.trigger_stimulus_burst(count=cnt, auto_evolve=auto_ev),
                )
                return

            if path == "/api/forage/step":
                mode = str(body.get("mode", "auto"))
                force = bool(body.get("force", True))
                self._send_json(
                    200,
                    controller.trigger_forage(mode=mode, force=force),
                )
                return

            if path == "/api/explore/step":
                action = str(body.get("action", "auto"))
                query = str(body.get("query", ""))[:80]
                force = bool(body.get("force", True))
                self._send_json(
                    200,
                    controller.trigger_organism_explore(
                        action=action, query=query, force=force
                    ),
                )
                return

            if path == "/api/missions":
                try:
                    res = controller.submit_mission(
                        title=str(body.get("title", "")),
                        prompt=str(body.get("prompt", "")),
                        preferred_org_id=str(body["preferred_org_id"]) if body.get("preferred_org_id") else None,
                        allow_exocortex=bool(body.get("allow_exocortex", True)),
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/missions/") and path.endswith("/rate"):
                mid = urllib.parse.unquote(path[len("/api/missions/") : -len("/rate")])
                try:
                    rating = int(body.get("rating", 0))
                    res = controller.rate_mission(mid, rating)
                except (TypeError, ValueError) as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path == "/api/sensory/action":
                action = str(body.get("action", "evolve"))
                oid = str(body.get("organism_id")) if body.get("organism_id") else None
                mod = str(body.get("modality")) if body.get("modality") else None
                org_id_s = str(body.get("organ_id")) if body.get("organ_id") else None
                force = bool(body.get("force", True))
                res = controller.trigger_sensory_action(
                    action=action, organism_id=oid, modality=mod, organ_id=org_id_s, force=force
                )
                self._send_json(200, res)
                return

            if path == "/api/ecology/step":
                mode = str(body.get("mode", "auto"))
                parent_org = body.get("parent_organism_id")
                force = bool(body.get("force", True))
                res = controller.trigger_ecology_step(
                    mode=mode,
                    parent_organism_id=str(parent_org) if parent_org else None,
                    force=force,
                )
                self._send_json(200, res)
                return

            if path == "/api/organisms/speciate":
                founder_id = body.get("founder_cell_id")
                parent_org = body.get("parent_organism_id")
                custom_name = str(body.get("name", ""))[:48]
                force = bool(body.get("force", True))
                res = controller.trigger_speciation(
                    founder_cell_id=str(founder_id) if founder_id else None,
                    parent_organism_id=str(parent_org) if parent_org else None,
                    custom_name=custom_name,
                    force=force,
                )
                self._send_json(200 if res.get("ok") or res.get("skipped_reason") else 400, res)
                return

            if path == "/api/agency/act":
                action_type = str(body.get("action_type", "auto"))
                custom_note = str(body.get("custom_note", ""))[:200]
                force = bool(body.get("force", True))
                is_test = bool(body.get("is_test", False))
                try:
                    res = controller.trigger_agency_action(
                        action_type=action_type,
                        custom_note=custom_note,
                        force=force,
                        is_test=is_test,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path == "/api/agency/propose":
                target_key = body.get("target_key")
                force = bool(body.get("force", True))
                res = controller.trigger_permission_proposal(
                    target_key=str(target_key) if target_key else None,
                    force=force,
                )
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/request/") and path.endswith("/decide"):
                req_id = urllib.parse.unquote(
                    path[len("/api/agency/request/") : -len("/decide")]
                )
                approve = bool(body.get("approve", False))
                note = str(body.get("note", ""))[:240]
                scope = body.get("scope") if isinstance(body.get("scope"), dict) else None
                try:
                    res = controller.decide_permission_request(
                        req_id=req_id, approve=approve, note=note, scope=scope
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/permission/") and path.endswith("/revoke"):
                perm_key = urllib.parse.unquote(
                    path[len("/api/agency/permission/") : -len("/revoke")]
                )
                note = str(body.get("note", ""))[:240]
                try:
                    res = controller.revoke_permission(perm_key, note=note)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/permission/") and path.endswith("/grant"):
                perm_key = urllib.parse.unquote(
                    path[len("/api/agency/permission/") : -len("/grant")]
                )
                scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
                try:
                    res = controller.grant_permission_direct(perm_key, scope=scope)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/permission/") and path.endswith("/toggle"):
                perm_key = urllib.parse.unquote(
                    path[len("/api/agency/permission/") : -len("/toggle")]
                )
                active_val = body.get("active")
                try:
                    res = controller.toggle_permission_active(
                        perm_key,
                        active=bool(active_val) if active_val is not None else None,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/permission/") and path.endswith("/configure"):
                perm_key = urllib.parse.unquote(
                    path[len("/api/agency/permission/") : -len("/configure")]
                )
                scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
                try:
                    res = controller.configure_permission(perm_key, scope=scope)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/agency/permission/") and path.endswith("/learn"):
                perm_key = urllib.parse.unquote(
                    path[len("/api/agency/permission/") : -len("/learn")]
                )
                doc_url = str(body.get("doc_url", "")).strip() or None
                try:
                    res = controller.learn_permission_doc(perm_key, doc_url=doc_url)
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/work/discover":
                st_cur = controller.get_state()
                res = controller.work_engine.discover_opportunities(human_mirror=st_cur.get("human_mirror"))
                controller._broadcast_state()
                self._send_json(200, {
                    "ok": True,
                    "elapsed_us": res["elapsed_us"],
                    "workspace_available": res["workspace_available"],
                    "downloads_available": res["downloads_available"],
                    "opportunities": res["opportunities"],
                })
                return

            if path == "/api/work/deliver":
                st_cur = controller.get_state()
                allow_llm = bool(body.get("allow_llm_polish", True))
                push_wh = bool(body.get("push_webhook", True))
                res = controller.work_engine.produce_hourly_deliverable(
                    human_mirror=st_cur.get("human_mirror"),
                    allow_llm_polish=allow_llm,
                    push_webhook=push_wh,
                    force=True,
                )
                controller._broadcast_state()
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/symbolic/reason":
                force = bool(body.get("force", True))
                focus = body.get("owner_focus_guild")
                res = controller.symbolic.run_reasoning_and_synthesis(
                    owner_focus_guild=str(focus) if focus else None,
                    force=force,
                )
                controller._broadcast_state()
                self._send_json(200, res)
                return

            if path == "/api/symbolic/crossover":
                donor = body.get("donor_org_id")
                recip = body.get("recipient_org_id")
                res = controller.symbolic.crossover_organism_pipelines(
                    donor_org_id=str(donor) if donor else None,
                    recipient_org_id=str(recip) if recip else None,
                )
                if res.get("ok"):
                    controller._broadcast("state", controller.get_state(fresh=True))
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/symbolic/optimize":
                sexpr = str(body.get("sexpr") or "").strip()
                if not sexpr:
                    self._send_json(400, {"error": "sexpr_required"})
                    return
                try:
                    res = controller.symbolic.optimize_pipeline_egraph(sexpr)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path == "/api/symbolic/install_rule":
                rule_expr = str(body.get("rule_expr") or "").strip()
                org_id = str(body.get("organism_id") or "org_prime")
                rationale = str(body.get("rationale") or "手动/外部注入符号规则")[:240]
                if not rule_expr:
                    self._send_json(400, {"error": "rule_expr_required"})
                    return
                res = controller.symbolic.validate_and_install_rule(
                    rule_expr, organism_id=org_id, rationale=rationale, source="api_installed"
                )
                if res.get("ok"):
                    controller.symbolic.run_reasoning_and_synthesis(force=True)
                    controller._broadcast_state()
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/symbolic/execute":
                sexpr = str(body.get("sexpr") or "").strip()
                payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
                if not sexpr:
                    self._send_json(400, {"error": "sexpr_required"})
                    return
                try:
                    res = controller.symbolic.execute_pipeline(sexpr, payload)
                except Exception as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path == "/api/atoms/converge":
                force = bool(body.get("force", True))
                res = controller.atoms.converge_redundant_atoms(force=force)
                controller._broadcast_state()
                self._send_json(200, res)
                return

            if path == "/api/verification/run":
                backend = str(body.get("backend", "auto"))
                org_id = body.get("organism_id")
                force = bool(body.get("force", True))
                res = controller.verifier.run_verification_cycle(
                    backend=backend,
                    organism_id=str(org_id) if org_id else None,
                    force=force,
                )
                controller._broadcast_state()
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/verification/privilege":
                org_id = str(body.get("organism_id") or "")
                enabled = bool(body.get("enabled", True))
                reason = str(body.get("reason") or "人类主人手动授予特权")[:160]
                if not org_id:
                    self._send_json(400, {"error": "organism_id_required"})
                    return
                res = controller.verifier.set_organism_llm_privilege(org_id, enabled, reason=reason)
                controller._broadcast_state()
                self._send_json(200 if res.get("ok") else 404, res)
                return

            if path == "/api/verification/evaluate_privileges":
                force = bool(body.get("force", True))
                res = controller.verifier.evaluate_and_allocate_privileges(force=force)
                controller._broadcast_state()
                self._send_json(200, res)
                return

            if path == "/api/verification/evolve":
                org_id = body.get("organism_id")
                backend = str(body.get("backend", "auto"))
                force = bool(body.get("force", True))
                res = controller.verifier.run_privileged_llm_evolution(
                    organism_id=str(org_id) if org_id else None,
                    backend=backend,
                    force=force,
                )
                controller._broadcast_state()
                self._send_json(200 if res.get("ok") else 422, res)
                return

            if path == "/api/db/prune":
                vacuum = bool(body.get("vacuum", False))
                removed = controller.runtime.store.prune_history(vacuum=vacuum)
                stats = controller.runtime.store.db_stats()
                controller._broadcast_state()
                self._send_json(200, {"ok": True, "removed": removed, "db_stats": stats})
                return

            if path == "/api/sources":
                try:
                    res = controller.add_source(
                        kind=str(body.get("kind", "rss")),
                        name=str(body.get("name", "")),
                        target=str(body.get("target", "")),
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            if path.startswith("/api/sources/") and path.endswith("/toggle"):
                sid = urllib.parse.unquote(path[len("/api/sources/") : -len("/toggle")])
                enabled = bool(body.get("enabled", True))
                res = controller.toggle_source(sid, enabled)
                self._send_json(200 if res.get("ok") else 404, res)
                return

            if path == "/api/webhook" or path.startswith("/api/webhook/"):
                if path.startswith("/api/webhook/"):
                    subtopic = urllib.parse.unquote(path[len("/api/webhook/") :])
                else:
                    raw_topic = str(body.get("topic") or body.get("subtopic") or "event").strip()
                    if raw_topic.startswith("env.webhook."):
                        subtopic = raw_topic[len("env.webhook.") :]
                    elif raw_topic.startswith("env."):
                        subtopic = raw_topic[len("env.") :]
                    else:
                        subtopic = raw_topic
                try:
                    res = controller.push_webhook(subtopic, body)
                except RuntimeError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                self._send_json(200, res)
                return

            self._send_json(404, {"error": "not_found"})

        def do_DELETE(self) -> None:  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            if path.startswith("/api/sources/"):
                sid = urllib.parse.unquote(path[len("/api/sources/") :])
                res = controller.delete_source(sid)
                self._send_json(200 if res.get("ok") else 404, res)
                return
            self._send_json(404, {"error": "not_found"})

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server((host, port), Handler)
