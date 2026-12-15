from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import fnmatch
import os
from pathlib import Path
import time
from typing import Any

from .evolution_engine import PureCodeTurboEngine
from .llm import BaseBrain, LocalHeuristicBrain, is_free_provider
from .runtime import CellRuntime
from .types import CellRecord, CellStatus, EvolutionAction, TokenUsage


DEFAULT_GOAL = (
    "以生物层级自组织消化真实 AI 与科技信息流（RSS/Atom、HTTP 接口、系统指标、Webhook）："
    "先分化职责单一的原子单细胞(L1: env.* -> cell.*)，再由多个单细胞聚合成组织(L2: cell.* -> tissue.*)，"
    "最终由多组织协同演化出器官(L3: tissue.* -> user.digest/user.alert/user.action_draft)完成具体复杂的简报、洞察与行动草案任务。"
)


@dataclass
class MorphogenesisReport:
    tick: int
    driver: str
    applied: list[str]
    rejected: list[str]
    apoptosed: list[str]
    usage: TokenUsage | None = None
    degraded: bool = False
    quota: dict[str, Any] | None = None


class StemCell:
    """Slow-clock morphogenesis controller (the DNA loop)."""

    def __init__(
        self,
        runtime: CellRuntime,
        brain: BaseBrain,
        goal: str = DEFAULT_GOAL,
        max_alive_cells: int = 28,
        hourly_llm_limit: int = 0,
        daily_usd_budget: float = 1.0,
        fallback_brain: BaseBrain | None = None,
        cpu_budget_pct: int | None = None,
        pure_code_turbo: bool = True,
    ) -> None:
        self.runtime = runtime
        self.brain = brain
        self.goal = goal
        self.max_alive_cells = max_alive_cells
        self.hourly_llm_limit = max(0, int(hourly_llm_limit))
        self.daily_usd_budget = max(0.0, float(daily_usd_budget))
        self.fallback_brain = fallback_brain or LocalHeuristicBrain()
        pct = (
            cpu_budget_pct
            if cpu_budget_pct is not None
            else int(os.environ.get("SMART_CELL_CPU_BUDGET_PCT", "50") or "50")
        )
        self.turbo = PureCodeTurboEngine(cpu_budget_pct=pct)
        self.pure_code_turbo = bool(pure_code_turbo)
        self.tick_count = 0
        self._last_basal_gc_ts: float = 0.0
        self.basal_gc_min_interval_s: float = 0.0

    def is_pure_code_mode(self) -> bool:
        quota = self.quota_status()
        return bool(quota["degraded"] or self.brain.driver_name == "local-heuristic")

    def turbo_status(self) -> dict[str, Any]:
        st = self.turbo.stats()
        st["enabled"] = self.pure_code_turbo
        st["active"] = bool(self.pure_code_turbo and self.is_pure_code_mode())
        return st

    def quota_status(self) -> dict[str, Any]:
        free = is_free_provider(self.brain.driver_name)
        st = self.runtime.store.llm_quota_status(
            hourly_limit=self.hourly_llm_limit,
            daily_usd_budget=self.daily_usd_budget,
        )
        is_llm = self.brain.driver_name != "local-heuristic"
        # Free providers (FreeLLM, local-heuristic, ollama) never degrade based on spend,
        # but still report configured budget (daily_usd_budget / 24h) for dashboard display.
        degraded = False if free else bool(is_llm and st["degraded"])
        st["degraded"] = degraded
        st["degrade_reasons"] = [] if free else st.get("degrade_reasons", [])
        st["free_provider"] = free
        st["primary_driver"] = self.brain.driver_name
        st["active_driver"] = (
            self.fallback_brain.driver_name if degraded else self.brain.driver_name
        )
        return st

    @staticmethod
    def extract_unhandled_by_topic(
        all_cells: list[CellRecord], unhandled: list[dict[str, Any]]
    ) -> dict[str, list[dict[str, Any]]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for sig in unhandled:
            topic = sig["topic"]
            sig_ts = float(sig.get("ts", 0.0))
            # Ignore historical unhandled signals that predate a cell already created for this topic
            already_addressed = any(
                c.created_at >= sig_ts
                and any(fnmatch.fnmatchcase(topic, pat) for pat in c.subscribes)
                for c in all_cells
            )
            if already_addressed:
                continue
            if len(grouped[topic]) < 2:
                raw_p = sig["payload"]
                compact_p = (
                    {
                        k: (v[:220] + "…" if isinstance(v, str) and len(v) > 220 else v)
                        for k, v in raw_p.items()
                    }
                    if isinstance(raw_p, dict)
                    else raw_p
                )
                grouped[topic].append(
                    {"source": sig["source"], "payload": compact_p}
                )
        return dict(grouped)

    def build_snapshot(self) -> dict[str, Any]:
        all_cells = self.runtime.store.list_cells()
        unhandled = self.runtime.store.recent_unhandled_signals(limit=25)
        grouped = self.extract_unhandled_by_topic(all_cells, unhandled)

        alive_cells = [
            {
                "cell_id": c.cell_id,
                "name": c.name,
                "role": c.role,
                "kind": c.kind,
                "tier": c.tier,
                "members": c.members,
                "subscribes": c.subscribes,
                "emits": c.emits,
                "generation": c.generation,
                "energy": c.energy,
                "metabolic_rate": c.metabolic_rate,
                "spawn_tokens": c.spawn_tokens,
                "avg_exec_ms": c.avg_exec_ms,
                "invocations": c.invocations,
                "emit_count": c.emit_count,
                "error_count": c.error_count,
                "positive_feedback": c.positive_feedback,
                "negative_feedback": c.negative_feedback,
                "age_ticks": c.age_ticks,
            }
            for c in all_cells
            if c.status == CellStatus.ALIVE.value
        ]
        recent_errors = self.runtime.store.recent_signals(limit=10, topic="cell.error")
        recent_feedback = self.runtime.store.recent_feedback(limit=10)
        hungry_cells = [
            {
                "cell_id": c["cell_id"],
                "name": c["name"],
                "tier": c["tier"],
                "energy": c["energy"],
                "subscribes": c["subscribes"],
            }
            for c in alive_cells
            if c.get("kind") == "differentiated" and c.get("energy", 10.0) <= 7.5
        ]
        return {
            "tick": self.tick_count,
            "alive_cells": alive_cells,
            "ecology": self.runtime.metabolism.ecology_summary(),
            "hungry_cells": hungry_cells,
            "unhandled_by_topic": dict(grouped),
            "recent_errors": [e["payload"] for e in recent_errors],
            "recent_feedback": recent_feedback,
        }

    @staticmethod
    def build_llm_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
        """Build a token-compact LLM snapshot (~80% fewer input tokens than raw colony dump)
        while preserving every signal needed for high-quality morphogenesis decisions."""
        alive = snapshot.get("alive_cells") or []
        # Prioritize cells with errors, low energy, or distinct (tier, name) niches (cap 24)
        ranked = sorted(
            alive,
            key=lambda c: (
                0 if c.get("error_count", 0) > 0 else 1,
                0 if c.get("energy", 10.0) <= 7.5 else 1,
                float(c.get("energy", 10.0)),
            ),
        )
        seen_names: set[tuple[str, str]] = set()
        compact_cells: list[dict[str, Any]] = []
        for c in ranked:
            nk = (str(c.get("tier", "cell")), str(c.get("name", "")))
            if nk in seen_names and c.get("error_count", 0) == 0:
                continue
            seen_names.add(nk)
            compact_cells.append({
                "id": c.get("cell_id"),
                "name": c.get("name"),
                "tier": c.get("tier"),
                "sub": (c.get("subscribes") or [])[:4],
                "emit": (c.get("emits") or [])[:3],
                "gen": c.get("generation", 1),
                "e": round(float(c.get("energy", 0.0)), 1),
                "err": c.get("error_count", 0),
                "inv": c.get("invocations", 0),
            })
            if len(compact_cells) >= 24:
                break

        raw_unhandled = snapshot.get("unhandled_by_topic") or {}
        compact_unhandled: dict[str, list[dict[str, Any]]] = {}
        for tp, samples in list(raw_unhandled.items())[:6]:
            if not samples:
                continue
            s0 = samples[0]
            pay = s0.get("payload") if isinstance(s0, dict) else {}
            if isinstance(pay, dict):
                mini_p = {
                    k: (str(v)[:140] if isinstance(v, str) else v)
                    for k, v in list(pay.items())[:5]
                }
            else:
                mini_p = {"raw": str(pay)[:140]}
            compact_unhandled[tp] = [{"source": s0.get("source", ""), "payload": mini_p}]

        compact_errors = [
            {
                "cell": str(e.get("cell_name") or e.get("cell_id") or "")[:40],
                "topic": str(e.get("input_topic") or "")[:40],
                "err": str(e.get("error") or "")[:120],
            }
            for e in (snapshot.get("recent_errors") or [])[:4]
            if isinstance(e, dict)
        ]
        compact_fb = [
            {"score": f.get("score"), "note": str(f.get("note") or "")[:80]}
            for f in (snapshot.get("recent_feedback") or [])[:4]
            if isinstance(f, dict)
        ]
        eco = snapshot.get("ecology") or {}
        return {
            "tick": snapshot.get("tick", 0),
            "alive_total": len(alive),
            "avg_energy": eco.get("avg_energy"),
            "cells": compact_cells,
            "unhandled_by_topic": compact_unhandled,
            "recent_errors": compact_errors,
            "recent_feedback": compact_fb,
        }

    @staticmethod
    def _has_evolution_pressure(snapshot: dict[str, Any]) -> bool:
        if snapshot.get("unhandled_by_topic"):
            return True
        if snapshot.get("recent_errors"):
            return True
        for c in snapshot.get("alive_cells", []):
            if c.get("kind") != "differentiated":
                continue
            if c.get("negative_feedback", 0) > 0:
                return True
            if c.get("age_ticks", 0) >= 4 and c.get("invocations", 0) == 0:
                return True
        return False

    def evolve_once(self, force: bool = False, bypass_quota: bool = False) -> MorphogenesisReport:
        self.tick_count += 1
        applied: list[str] = []
        rejected: list[str] = []

        # Periodic rolling DB & dead-file cleanup so long-running footprint stays bounded
        if self.tick_count % 25 == 0:
            self.runtime.cleanup_storage()

        # 1. Wall-clock decoupled basal metabolism: fast parallel polling must NOT multiply basal starvation!
        now_m = time.monotonic()
        if force or self.basal_gc_min_interval_s <= 0.0 or self._last_basal_gc_ts == 0.0 or (now_m - self._last_basal_gc_ts) >= self.basal_gc_min_interval_s:
            dead = self.runtime.metabolic_gc()
            self._last_basal_gc_ts = now_m
        else:
            dead = []
        apoptosed = [f"{cell.cell_id} ({reason})" for cell, reason in dead]

        quota = self.quota_status()
        # Privileged organisms authorized by LLM verification or human can bypass hourly LLM quota!
        degraded = False if (bypass_quota and self.brain.driver_name != "local-heuristic") else quota["degraded"]
        is_pure_code = degraded or self.brain.driver_name == "local-heuristic"
        mitosis_max = 2 if (is_pure_code and self.pure_code_turbo) else 1

        # 1b. Zero-token low-cost mitosis: lowest-energy, high-fitness cells replicate first for concurrent load
        alive_diff = [
            c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"
        ]
        if len(alive_diff) < self.max_alive_cells:
            for cand in self.runtime.metabolism.select_mitosis_candidates(
                max_count=mitosis_max
            ):
                ok_rep, child_or_err = self.runtime.replicate_cell(
                    cand.cell_id,
                    rationale=(
                        f"低耗能优势单位零 Token 繁殖（代谢={cand.metabolic_rate}/轮，"
                        f"能耗排名优先，增强并发信号处理能力）"
                    ),
                )
                if ok_rep and isinstance(child_or_err, CellRecord):
                    applied.append(
                        f"replicate:{cand.cell_id} -> {child_or_err.cell_id} (rate={child_or_err.metabolic_rate})"
                    )

        # 2. Build snapshot & skip evolution when colony is in quiet homeostasis
        snapshot = self.build_snapshot()
        if not force and not self._has_evolution_pressure(snapshot):
            if is_pure_code and self.pure_code_turbo:
                self._run_pure_code_tournament_step(applied, rejected, max_cells=2)
            return MorphogenesisReport(
                tick=self.tick_count,
                driver=quota["active_driver"],
                applied=applied,
                rejected=rejected,
                apoptosed=apoptosed,
                degraded=degraded,
                quota=quota,
            )

        active_brain = self.fallback_brain if degraded else self.brain
        usage: TokenUsage | None = None
        try:
            if isinstance(active_brain, LocalHeuristicBrain) and self.pure_code_turbo:
                actions = active_brain.propose(
                    self.goal, snapshot, max_actions=max(2, self.turbo.workers)
                )
            elif isinstance(active_brain, LocalHeuristicBrain):
                actions = active_brain.propose(self.goal, snapshot)
            else:
                # Send compact LLM snapshot (~80% fewer input tokens -> 5x-8x more LLM calls per $1 budget!)
                actions = active_brain.propose(self.goal, self.build_llm_snapshot(snapshot))
            if not degraded:
                usage = getattr(active_brain, "last_usage", None)
                if usage is not None:
                    self._record_usage(usage)
        except Exception as exc:
            if not degraded:
                usage = getattr(active_brain, "last_usage", None)
                if usage is not None:
                    self._record_usage(usage)
            rejected.append(f"brain_error:{type(exc).__name__}:{exc}")
            return MorphogenesisReport(
                tick=self.tick_count,
                driver=active_brain.driver_name,
                applied=applied,
                rejected=rejected,
                apoptosed=apoptosed,
                usage=usage,
                degraded=degraded,
                quota=self.quota_status(),
            )

        spawn_action_count = sum(
            1 for a in actions if a.op in ("differentiate", "mutate")
        )
        per_action_tokens = (
            int(usage.total_tokens / max(1, spawn_action_count))
            if (usage is not None and not degraded and spawn_action_count > 0)
            else 0
        )
        for action in actions:
            if degraded and action.rationale:
                action.rationale = f"[纯代码降级进化] {action.rationale}"
            self._apply_action(
                action, applied, rejected, apoptosed, spawn_tokens=per_action_tokens
            )

        if is_pure_code and self.pure_code_turbo:
            self._run_pure_code_tournament_step(applied, rejected, max_cells=2)

        return MorphogenesisReport(
            tick=self.tick_count,
            driver=active_brain.driver_name,
            applied=applied,
            rejected=rejected,
            apoptosed=apoptosed,
            usage=usage,
            degraded=degraded,
            quota=self.quota_status(),
        )

    def evolve_pure_code_turbo(self) -> MorphogenesisReport | None:
        """High-frequency pure-code evolution step without accelerating basal metabolic starvation.

        Runs only when in pure-code mode (quota-degraded or local-heuristic) and turbo is enabled.
        Executes parallel differentiation + <=50%-CPU AST mutation tournaments against real signals.
        """
        quota = self.quota_status()
        is_pure_code = quota["degraded"] or self.brain.driver_name == "local-heuristic"
        if not (is_pure_code and self.pure_code_turbo):
            return None

        applied: list[str] = []
        rejected: list[str] = []
        apoptosed: list[str] = []

        # 1. Fast low-cost mitosis when eligible
        alive_diff = [
            c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"
        ]
        if len(alive_diff) < self.max_alive_cells:
            for cand in self.runtime.metabolism.select_mitosis_candidates(max_count=2):
                ok_rep, child_or_err = self.runtime.replicate_cell(
                    cand.cell_id,
                    rationale=f"[纯代码加速] 低耗能优势单位零 Token 繁殖 (代谢={cand.metabolic_rate}/轮)",
                )
                if ok_rep and isinstance(child_or_err, CellRecord):
                    applied.append(
                        f"replicate:{cand.cell_id} -> {child_or_err.cell_id} (rate={child_or_err.metabolic_rate})"
                    )

        # 2. Fast parallel differentiation for any unhandled signals
        snapshot = self.build_snapshot()
        if self._has_evolution_pressure(snapshot):
            actions = self.fallback_brain.propose(
                self.goal, snapshot, max_actions=max(2, self.turbo.workers)
            )
            for action in actions:
                if action.rationale:
                    action.rationale = f"[纯代码加速进化] {action.rationale}"
                self._apply_action(action, applied, rejected, apoptosed, spawn_tokens=0)

        # 3. Parallel <=50% CPU genetic tournament on real recent signals
        self._run_pure_code_tournament_step(applied, rejected, max_cells=2)

        if not applied and not rejected and not apoptosed:
            return None
        self.tick_count += 1
        return MorphogenesisReport(
            tick=self.tick_count,
            driver=self.fallback_brain.driver_name,
            applied=applied,
            rejected=rejected,
            apoptosed=apoptosed,
            degraded=quota["degraded"],
            quota=quota,
        )

    def _run_pure_code_tournament_step(
        self,
        applied: list[str],
        rejected: list[str],
        max_cells: int = 2,
    ) -> int:
        """Select up to max_cells alive cells with real signal history and run parallel mutant tournaments."""
        alive = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal
        ]
        # Prioritize cells with errors, negative feedback, or stateless L2/L3 candidates
        alive.sort(
            key=lambda c: (
                -c.error_count,
                -c.negative_feedback,
                0 if (c.tier in ("tissue", "organ") and c.state_bytes == 0) else 1,
                c.generation,
            )
        )
        promoted_total = 0
        tested = 0
        recent_all = self.runtime.store.recent_signals(limit=40)
        for cell in alive:
            if tested >= max_cells:
                break
            if not cell.code_path or not Path(cell.code_path).exists():
                continue
            replay = [
                {
                    "id": s["id"],
                    "trace_id": s["trace_id"],
                    "topic": s["topic"],
                    "source": s["source"],
                    "payload": s["payload"],
                    "depth": s["depth"],
                }
                for s in recent_all
                if any(fnmatch.fnmatchcase(s["topic"], pat) for pat in cell.subscribes)
            ][:8]
            if len(replay) < 2:
                continue
            tested += 1
            parent_code = Path(cell.code_path).read_text(encoding="utf-8")
            winner, w_eval, p_eval = self.turbo.run_tournament(
                cell=cell,
                parent_code=parent_code,
                replay_signals=replay,
            )
            if winner is None or w_eval is None or p_eval is None:
                continue
            smoke = [
                {
                    "signal": {
                        "topic": replay[0]["topic"],
                        "source": replay[0]["source"],
                        "payload": replay[0]["payload"],
                    },
                }
            ]
            tier_tag = "major_upgrade" if winner.is_major_upgrade else "micro_tune"
            rationale = (
                f"[纯代码并行锦标赛 {self.turbo.workers}核] {winner.description} "
                f"(适应度 {p_eval.score:.2f}->{w_eval.score:.2f}, 耗时 {p_eval.avg_exec_ms:.1f}->{w_eval.avg_exec_ms:.1f}ms)"
            )
            ok, res = self.runtime.mutate_cell(
                cell_id=cell.cell_id,
                new_code=winner.code,
                smoke_tests=smoke,
                rationale=rationale,
                spawn_tokens=0,
                lineage_extra={
                    "evolution_tier": tier_tag,
                    "tournament_parent_score": p_eval.score,
                    "tournament_winner_score": w_eval.score,
                },
            )
            if ok and isinstance(res, CellRecord):
                promoted_total += 1
                applied.append(
                    f"turbo_mutate:{cell.cell_id} -> {res.cell_id} (G{res.generation}, {tier_tag})"
                )
            else:
                rejected.append(f"turbo_mutate:{cell.cell_id}:{res}")
        return promoted_total

    def _record_usage(self, usage: TokenUsage) -> None:
        self.runtime.store.record_llm_usage(
            tick=self.tick_count,
            driver=usage.driver,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            thinking_tokens=usage.thinking_tokens,
            cached_tokens=usage.cached_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=usage.cost_usd,
            latency_ms=usage.latency_ms,
            status=usage.status,
        )

    def _apply_action(
        self,
        action: EvolutionAction,
        applied: list[str],
        rejected: list[str],
        apoptosed: list[str],
        spawn_tokens: int = 0,
    ) -> None:
        op = action.op
        if op == "noop":
            return

        if op == "differentiate":
            alive_diff = [
                c
                for c in self.runtime.store.alive_cells()
                if c.kind == "differentiated"
            ]
            if len(alive_diff) >= self.max_alive_cells:
                rejected.append(
                    f"differentiate:{action.name}:colony_cap_reached({self.max_alive_cells})"
                )
                return
            if not action.name or not action.code or not action.subscribes:
                rejected.append(f"differentiate:{action.name}:missing_required_fields")
                return
            ok, res = self.runtime.mount_differentiated_cell(
                name=action.name,
                role=action.role or action.name,
                subscribes=action.subscribes,
                emits=action.emits,
                code=action.code,
                smoke_tests=action.smoke_tests,
                rationale=action.rationale,
                tier=action.tier,
                members=action.members,
                spawn_tokens=spawn_tokens,
            )
            if ok and isinstance(res, CellRecord):
                applied.append(
                    f"differentiate:{res.cell_id} ({res.subscribes} -> {res.emits})"
                )
            else:
                rejected.append(f"differentiate:{action.name}:{res}")
            return

        if op == "mutate":
            if not action.cell_id or not action.code:
                rejected.append("mutate:missing_cell_id_or_code")
                return
            ok, res = self.runtime.mutate_cell(
                cell_id=action.cell_id,
                new_code=action.code,
                smoke_tests=action.smoke_tests,
                rationale=action.rationale,
                spawn_tokens=spawn_tokens,
            )
            if ok and isinstance(res, CellRecord):
                applied.append(
                    f"mutate:{action.cell_id} -> {res.cell_id} (gen {res.generation})"
                )
            else:
                rejected.append(f"mutate:{action.cell_id}:{res}")
            return

        if op == "rewire":
            if not action.cell_id or not action.subscribes:
                rejected.append("rewire:missing_cell_id_or_subscribes")
                return
            ok, msg = self.runtime.rewire_cell(
                cell_id=action.cell_id,
                subscribes=action.subscribes,
                emits=action.emits,
                rationale=action.rationale,
            )
            if ok:
                applied.append(
                    f"rewire:{action.cell_id} ({action.subscribes} -> {action.emits})"
                )
            else:
                rejected.append(f"rewire:{action.cell_id}:{msg}")
            return

        if op == "apoptose":
            if not action.cell_id:
                rejected.append("apoptose:missing_cell_id")
                return
            if self.runtime.apoptose_cell(action.cell_id, action.rationale or "stem_pruned"):
                apoptosed.append(f"{action.cell_id} ({action.rationale})")
                applied.append(f"apoptose:{action.cell_id}")
            else:
                rejected.append(f"apoptose:{action.cell_id}:not_alive_or_immortal")
            return

        rejected.append(f"unknown_op:{op}")
