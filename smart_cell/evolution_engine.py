from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
import os
import random
import time
from typing import Any

from .sandbox import run_cell_batch_in_sandbox
from .types import CellRecord, CellTier


def compute_worker_budget(cpu_budget_pct: int = 50) -> tuple[int, int, int]:
    """Compute safe parallel worker count strictly capped at <= 50% of available CPUs.

    Returns (workers, clamped_pct, detected_cpus).
    """
    detected = max(1, os.cpu_count() or 2)
    pct = max(10, min(50, int(cpu_budget_pct)))
    # Respect Linux cgroup v2 cpu.max inside Docker if present
    effective_cpus = float(detected)
    try:
        with open("/sys/fs/cgroup/cpu.max", "r", encoding="utf-8") as fh:
            parts = fh.read().strip().split()
            if len(parts) == 2 and parts[0] != "max":
                quota, period = int(parts[0]), int(parts[1])
                if quota > 0 and period > 0:
                    # Inside container, cgroup quota already enforces the host ceiling
                    cgroup_cpus = max(1.0, quota / period)
                    effective_cpus = min(effective_cpus, cgroup_cpus)
    except OSError:
        pass

    # If container already caps CPUs via cgroup (< detected), use up to all cgroup-allocated cores
    # scaled by (pct / 50.0); on bare host, cap strictly at detected * (pct / 100.0).
    if effective_cpus < detected:
        raw_workers = effective_cpus * (pct / 50.0)
    else:
        raw_workers = detected * (pct / 100.0)
    workers = max(1, min(16, int(round(raw_workers))))
    return workers, pct, detected


@dataclass
class MutantCandidate:
    kind: str  # "param_tune" | "stateful_upgrade"
    description: str
    code: str
    is_major_upgrade: bool = False


@dataclass
class EvalResult:
    candidate: MutantCandidate | None  # None represents the parent baseline
    score: float
    quality_score: float
    error_count: int
    emitted_count: int
    unique_payloads: int
    avg_exec_ms: float
    state_bytes: int


def _clamp_semantic_numeric(old: int | float, factor: float) -> int | float | None:
    """Apply semantically safe bounds so AST mutations never corrupt percentages (>100%) or structural 0/1."""
    if isinstance(old, bool) or old <= 0:
        return None
    if isinstance(old, int):
        # Never mutate 0 or 1 (boolean flags / indices / step sizes that cause 1->2->1 oscillation)
        if old <= 1:
            return None
        hi = 98 if old <= 100 else max(old * 2, old + 50)
        lo = max(2, int(old * 0.5))
        cand = int(round(old * factor))
        if cand == old:
            cand = old + (1 if factor > 1.0 else -1)
        cand = max(lo, min(hi, cand))
        return cand if cand != old else None
    # float
    if 0.0 < old < 1.0:
        cand_f = round(max(0.05, min(0.95, old * factor)), 3)
    elif 1.0 <= old <= 100.0:
        # Percentage / utilization threshold guardrail: strictly stay within [5.0, 98.0]
        cand_f = round(max(5.0, min(98.0, old * factor)), 2)
    else:
        cand_f = round(max(1.0, min(old * 2.0, old * factor)), 2)
    return cand_f if cand_f != old else None


class _NumericMutator(ast.NodeTransformer):
    """Mutates one targeted threshold/limit constant in AST, skipping subscripts/slices."""

    def __init__(self, target_index: int, factor: float) -> None:
        self.target_index = target_index
        self.factor = factor
        self.seen = 0
        self.changed_desc = ""

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:  # noqa: N802
        # Never mutate indexing/slice bounds (e.g. text[:120], seen[-40:], arr[0])
        node.value = self.visit(node.value)
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:  # noqa: N802
        if isinstance(node.value, bool):
            return node
        if isinstance(node.value, (int, float)):
            preview = _clamp_semantic_numeric(node.value, self.factor)
            if preview is not None:
                idx = self.seen
                self.seen += 1
                if idx == self.target_index:
                    self.changed_desc = f"{node.value}->{preview}"
                    return ast.copy_location(ast.Constant(value=preview), node)
        return node


def _find_mutable_constants(tree: ast.AST) -> int:
    class _Counter(ast.NodeVisitor):
        def __init__(self) -> None:
            self.count = 0

        def visit_Subscript(self, node: ast.Subscript) -> None:  # noqa: N802
            self.visit(node.value)

        def visit_Constant(self, node: ast.Constant) -> None:  # noqa: N802
            if not isinstance(node.value, bool) and isinstance(node.value, (int, float)):
                if _clamp_semantic_numeric(node.value, 1.2) is not None:
                    self.count += 1

    c = _Counter()
    c.visit(tree)
    return c.count


def _build_stateful_dedup_upgrade(code: str) -> MutantCandidate | None:
    """Upgrade a stateless L2/L3 `def handle(signal):` into a compact stateful `def handle(signal, state):`
    that remembers recent emitted signatures to eliminate repetitive noise while staying << 8 KB."""
    if "def handle(signal, state)" in code or "def handle(signal,state)" in code:
        return None
    if "def handle(signal):" not in code:
        return None
    renamed = code.replace("def handle(signal):", "def _base_handle(signal):", 1)
    wrapper = (
        renamed.rstrip()
        + """

def handle(signal, state):
    seen = list(state.get("seen_keys", []))
    out = _base_handle(signal) or []
    kept = []
    for ev in out:
        p = ev.get("payload", {}) if isinstance(ev, dict) else {}
        sig_key = str(ev.get("topic", "")) + "|" + str(p.get("title", p.get("summary", "")))[:80]
        if sig_key in seen:
            continue
        seen.append(sig_key)
        kept.append(ev)
    new_state = {
        "seen_keys": seen[-40:],
        "seen_total": int(state.get("seen_total", 0)) + len(kept),
    }
    return kept, new_state
"""
    )
    try:
        ast.parse(wrapper)
    except SyntaxError:
        return None
    return MutantCandidate(
        kind="stateful_upgrade",
        description="演化出持久化去重记忆状态槽 handle(signal, state)，过滤重复噪音",
        code=wrapper,
        is_major_upgrade=True,
    )


def _build_urgency_enrichment_upgrade(code: str) -> MutantCandidate | None:
    """Structural AST upgrade: wrap a stateless cell to elevate real urgency/severity
    and attach deterministic domain priority tags on high-signal keywords."""
    if "_urgency_base_handle" in code or "def handle(signal):" not in code:
        return None
    renamed = code.replace("def handle(signal):", "def _urgency_base_handle(signal):", 1)
    wrapper = (
        renamed.rstrip()
        + """

def handle(signal):
    out = _urgency_base_handle(signal) or []
    hi_kw = ("critical", "cve", "outage", "exploit", "breaking", "漏洞", "故障", "告警", "突破", "宕机")
    for ev in out:
        if not isinstance(ev, dict):
            continue
        p = ev.get("payload")
        if not isinstance(p, dict):
            continue
        txt = (str(p.get("title", "")) + " " + str(p.get("summary", ""))).lower()
        hits = sum(1 for k in hi_kw if k in txt)
        if hits >= 1:
            p["priority_score"] = min(100, 70 + hits * 15)
            if str(p.get("severity", "info")).lower() in ("info", "low", ""):
                p["severity"] = "high"
    return out
"""
    )
    try:
        ast.parse(wrapper)
    except SyntaxError:
        return None
    return MutantCandidate(
        kind="urgency_enrichment",
        description="结构演化：注入关键词紧急度分级与优先级评分增强算子",
        code=wrapper,
        is_major_upgrade=True,
    )


def _build_burst_window_upgrade(code: str) -> MutantCandidate | None:
    """Structural AST upgrade for already-stateful L2/L3 cells: add rolling burst detection
    and novelty ratio telemetry inside the existing 8KB state slot."""
    if "_burst_base_handle" in code or "def handle(signal, state):" not in code:
        return None
    renamed = code.replace("def handle(signal, state):", "def _burst_base_handle(signal, state):", 1)
    wrapper = (
        renamed.rstrip()
        + """

def handle(signal, state):
    res = _burst_base_handle(signal, state)
    if isinstance(res, tuple) and len(res) == 2:
        out, st = res
    else:
        out, st = (res or []), dict(state or {})
    st = dict(st or {})
    burst = int(st.get("burst_window", 0))
    if out:
        burst = min(50, burst + len(out))
        for ev in out:
            if isinstance(ev, dict) and isinstance(ev.get("payload"), dict):
                ev["payload"]["burst_count"] = burst
    else:
        burst = max(0, burst - 1)
    st["burst_window"] = burst
    return out, st
"""
    )
    try:
        ast.parse(wrapper)
    except SyntaxError:
        return None
    return MutantCandidate(
        kind="burst_window",
        description="结构演化：在记忆状态槽中新增脉冲突发计数与节流抑制逻辑",
        code=wrapper,
        is_major_upgrade=True,
    )


def generate_mutants(
    cell: CellRecord,
    code: str,
    max_mutants: int = 6,
    rng: random.Random | None = None,
) -> list[MutantCandidate]:
    """Generate diverse, AST-valid pure-code mutants for tournament selection."""
    r = rng or random.Random()
    mutants: list[MutantCandidate] = []
    seen_codes: set[str] = {code.strip()}

    # 1. Structural upgrade candidates (genuine AST logic evolution beyond numeric tuning!)
    if cell.tier in (CellTier.TISSUE.value, CellTier.ORGAN.value) and cell.state_bytes == 0:
        st_cand = _build_stateful_dedup_upgrade(code)
        if st_cand is not None and st_cand.code.strip() not in seen_codes:
            seen_codes.add(st_cand.code.strip())
            mutants.append(st_cand)
    elif cell.tier in (CellTier.TISSUE.value, CellTier.ORGAN.value) and cell.state_bytes > 0:
        bw_cand = _build_burst_window_upgrade(code)
        if bw_cand is not None and bw_cand.code.strip() not in seen_codes:
            seen_codes.add(bw_cand.code.strip())
            mutants.append(bw_cand)

    urg_cand = _build_urgency_enrichment_upgrade(code)
    if urg_cand is not None and urg_cand.code.strip() not in seen_codes and len(mutants) < max_mutants:
        seen_codes.add(urg_cand.code.strip())
        mutants.append(urg_cand)

    # 2. AST numeric threshold / scoring parameter mutations
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return mutants

    const_count = _find_mutable_constants(tree)
    if const_count > 0:
        factors = [0.75, 0.85, 1.15, 1.30, 0.65, 1.45]
        indices = list(range(const_count))
        r.shuffle(indices)
        for idx in indices:
            if len(mutants) >= max_mutants:
                break
            factor = r.choice(factors)
            tree_copy = ast.parse(code)
            mutator = _NumericMutator(target_index=idx, factor=factor)
            new_tree = mutator.visit(tree_copy)
            ast.fix_missing_locations(new_tree)
            try:
                new_code = ast.unparse(new_tree)
            except Exception:
                continue
            if not mutator.changed_desc or new_code.strip() in seen_codes:
                continue
            seen_codes.add(new_code.strip())
            mutants.append(
                MutantCandidate(
                    kind="param_tune",
                    description=f"纯代码参数变异 ({mutator.changed_desc})",
                    code=new_code,
                    is_major_upgrade=False,
                )
            )
    return mutants[:max_mutants]


def _evaluate_one_code(
    code: str,
    allowed_emits: list[str],
    replay_signals: list[dict[str, Any]],
    candidate: MutantCandidate | None,
) -> EvalResult:
    """Replay all signals inside ONE isolated sandbox worker; measures pure handle() latency with zero cold-start jitter."""
    batch = run_cell_batch_in_sandbox(
        code=code,
        signals=replay_signals,
        state={},
        timeout_s=3.0,
    )
    if not batch.get("ok"):
        return EvalResult(
            candidate=candidate,
            score=-999.0,
            quality_score=-999.0,
            error_count=len(replay_signals),
            emitted_count=0,
            unique_payloads=0,
            avg_exec_ms=0.0,
            state_bytes=0,
        )

    errors = 0
    emitted = 0
    unique_sigs: set[str] = set()
    allowed_set = set(allowed_emits)
    for run in batch.get("runs", []):
        if not run.get("ok"):
            errors += 1
            continue
        for ev in run.get("events", []):
            if allowed_set and ev.get("topic") not in allowed_set:
                errors += 1
                continue
            emitted += 1
            p = ev.get("payload", {})
            key = f"{ev.get('topic')}|{str(p.get('title', p.get('summary', p)))[:80]}"
            unique_sigs.add(key)

    final_state = batch.get("state")
    final_state_bytes = (
        len(json.dumps(final_state, ensure_ascii=False).encode("utf-8"))
        if isinstance(final_state, dict)
        else 0
    )
    n = max(1, len(replay_signals))
    avg_ms = round(float(batch.get("total_handle_ms", 0.0)) / n, 3)
    unique_count = len(unique_sigs)
    duplicate_count = max(0, emitted - unique_count)

    # Purely deterministic functional quality score (ZERO OS timing jitter!):
    quality_score = round(
        (unique_count * 3.0) - (duplicate_count * 1.5) - (errors * 12.0), 4
    )
    score = round(quality_score - (avg_ms * 0.01) - (len(code) * 0.0001), 4)
    return EvalResult(
        candidate=candidate,
        score=score,
        quality_score=quality_score,
        error_count=errors,
        emitted_count=emitted,
        unique_payloads=unique_count,
        avg_exec_ms=avg_ms,
        state_bytes=final_state_bytes,
    )


class PureCodeTurboEngine:
    """Parallel pure-code genetic tournament engine bounded to <= 50% CPU budget."""

    def __init__(self, cpu_budget_pct: int = 50, cooldown_s: float = 12.0) -> None:
        self.workers, self.cpu_budget_pct, self.detected_cpus = compute_worker_budget(
            cpu_budget_pct
        )
        self.cooldown_s = max(1.0, float(cooldown_s))
        self._last_species_ts: dict[str, float] = {}
        self.rounds_run = 0
        self.candidates_evaluated = 0
        self.mutants_promoted = 0
        self.last_evals_per_sec = 0.0
        self.last_round_ms = 0.0

    def set_cpu_budget(self, pct: int) -> dict[str, Any]:
        self.workers, self.cpu_budget_pct, self.detected_cpus = compute_worker_budget(pct)
        return self.stats()

    def stats(self) -> dict[str, Any]:
        return {
            "cpu_budget_pct": self.cpu_budget_pct,
            "workers": self.workers,
            "detected_cpus": self.detected_cpus,
            "rounds_run": self.rounds_run,
            "candidates_evaluated": self.candidates_evaluated,
            "mutants_promoted": self.mutants_promoted,
            "last_evals_per_sec": round(self.last_evals_per_sec, 1),
            "last_round_ms": round(self.last_round_ms, 1),
        }

    def run_tournament(
        self,
        cell: CellRecord,
        parent_code: str,
        replay_signals: list[dict[str, Any]],
        max_mutants: int | None = None,
        min_improvement: float = 0.25,
        respect_cooldown: bool = True,
    ) -> tuple[MutantCandidate | None, EvalResult | None, EvalResult | None]:
        """Evaluate parent + N pure-code mutants in parallel across up to 50% CPU workers.

        Returns (winning_mutant_or_None, winner_eval, parent_eval).
        """
        if not replay_signals:
            return None, None, None
        species_key = f"{cell.tier}:{cell.name}"
        now = time.monotonic()
        if respect_cooldown and (
            now - self._last_species_ts.get(species_key, 0.0) < self.cooldown_s
        ):
            return None, None, None
        self._last_species_ts[species_key] = now

        n_mutants = max_mutants if max_mutants is not None else max(3, self.workers * 2)
        mutants = generate_mutants(cell, parent_code, max_mutants=n_mutants)
        if not mutants:
            return None, None, None

        t0 = time.monotonic()
        tasks: list[tuple[str, MutantCandidate | None]] = [(parent_code, None)]
        for m in mutants:
            tasks.append((m.code, m))

        results: list[EvalResult] = []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futs = [
                pool.submit(
                    _evaluate_one_code,
                    code_str,
                    cell.emits,
                    replay_signals,
                    cand,
                )
                for code_str, cand in tasks
            ]
            for fut in as_completed(futs):
                try:
                    results.append(fut.result())
                except Exception:
                    continue

        elapsed = max(0.001, time.monotonic() - t0)
        self.rounds_run += 1
        self.candidates_evaluated += len(results)
        self.last_round_ms = elapsed * 1000.0
        self.last_evals_per_sec = len(results) / elapsed

        parent_eval = next((r for r in results if r.candidate is None), None)
        if parent_eval is None:
            return None, None, None

        mutant_evals = [
            r for r in results if r.candidate is not None and r.error_count == 0
        ]
        if not mutant_evals:
            return None, None, parent_eval

        best = max(mutant_evals, key=lambda r: (r.quality_score, r.score))
        # Strict anti-jitter promotion gate:
        # 1) Mutant fixes parent runtime errors, OR
        # 2) Mutant strictly improves deterministic functional quality (unique yield / dedup), OR
        # 3) Tied functional quality AND genuine pure-handle() speedup (>=35% faster and >=2ms saved)
        fixed_errors = parent_eval.error_count > 0 and best.error_count == 0
        functional_win = best.quality_score >= parent_eval.quality_score + min_improvement
        genuine_speedup = (
            best.quality_score >= parent_eval.quality_score
            and parent_eval.avg_exec_ms >= 5.0
            and best.avg_exec_ms <= parent_eval.avg_exec_ms * 0.65
            and (parent_eval.avg_exec_ms - best.avg_exec_ms) >= 2.0
        )
        if fixed_errors or functional_win or genuine_speedup:
            self.mutants_promoted += 1
            return best.candidate, best, parent_eval
        return None, best, parent_eval
