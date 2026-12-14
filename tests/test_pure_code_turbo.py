from __future__ import annotations

import tempfile
import unittest

from smart_cell.evolution_engine import (
    PureCodeTurboEngine,
    compute_worker_budget,
    generate_mutants,
)
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell
from smart_cell.types import CellRecord, CellTier, Signal
from smart_cell.web import build_lifecycle_stats


class PureCodeTurboTests(unittest.TestCase):
    def test_cpu_budget_strictly_clamped_to_50_percent(self) -> None:
        workers_50, pct_50, detected = compute_worker_budget(50)
        workers_95, pct_95, _ = compute_worker_budget(95)
        workers_low, pct_low, _ = compute_worker_budget(5)

        self.assertEqual(pct_50, 50)
        self.assertEqual(pct_95, 50)
        self.assertEqual(workers_95, workers_50)
        self.assertEqual(pct_low, 10)
        self.assertGreaterEqual(workers_50, 1)
        self.assertLessEqual(workers_50, max(1, detected))
        self.assertGreaterEqual(workers_50, workers_low)

    def test_parallel_tournament_promotes_stateful_dedup_mutant_on_duplicate_signals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # Mount an L2 stateless tissue that naively re-emits duplicate titles
                code = """
def handle(signal):
    p = signal.get("payload", {})
    title = str(p.get("title", "item"))
    if len(title) >= 3:
        return [{"topic": "tissue.ai.curated", "payload": {"title": title, "score": 10}}]
    return []
"""
                ok, cell = rt.mount_differentiated_cell(
                    name="dup_tissue",
                    role="curate ai",
                    subscribes=["cell.rss.cleaned"],
                    emits=["tissue.ai.curated"],
                    code=code,
                    smoke_tests=[
                        {
                            "signal": {"topic": "cell.rss.cleaned", "payload": {"title": "LLM News"}},
                            "expect_topics": ["tissue.ai.curated"],
                        }
                    ],
                    rationale="initial stateless tissue",
                    tier=CellTier.TISSUE.value,
                )
                self.assertTrue(ok and isinstance(cell, CellRecord))

                # Duplicate signal stream where stateful dedup clearly outperforms stateless spam
                replay = [
                    {"topic": "cell.rss.cleaned", "source": "cell_a", "payload": {"title": "Same Breaking News"}},
                    {"topic": "cell.rss.cleaned", "source": "cell_a", "payload": {"title": "Same Breaking News"}},
                    {"topic": "cell.rss.cleaned", "source": "cell_a", "payload": {"title": "Same Breaking News"}},
                    {"topic": "cell.rss.cleaned", "source": "cell_a", "payload": {"title": "Second Distinct Item"}},
                ]
                mutants = generate_mutants(cell, code, max_mutants=6)
                self.assertTrue(any(m.kind == "stateful_upgrade" for m in mutants))
                self.assertTrue(any(m.kind == "param_tune" for m in mutants))

                engine = PureCodeTurboEngine(cpu_budget_pct=50, cooldown_s=1.0)
                winner, w_eval, p_eval = engine.run_tournament(
                    cell=cell,
                    parent_code=code,
                    replay_signals=replay,
                    max_mutants=6,
                    respect_cooldown=False,
                )
                self.assertIsNotNone(winner)
                self.assertIsNotNone(w_eval)
                self.assertIsNotNone(p_eval)
                assert winner is not None and w_eval is not None and p_eval is not None
                self.assertEqual(winner.kind, "stateful_upgrade")
                self.assertTrue(winner.is_major_upgrade)
                self.assertGreater(w_eval.score, p_eval.score)
                self.assertGreater(w_eval.state_bytes, 0)
                self.assertGreaterEqual(engine.candidates_evaluated, 3)
                self.assertEqual(engine.mutants_promoted, 1)
                self.assertGreater(engine.last_evals_per_sec, 0.0)
            finally:
                rt.close()

    def test_stem_pure_code_turbo_preserves_energy_and_age_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                stem = StemCell(rt, LocalHeuristicBrain(), cpu_budget_pct=50, pure_code_turbo=True)
                # Feed multiple distinct env signals so pure-code turbo differentiates >2 in a single tick
                rt.ingest_signal(Signal("env.rss.item", "env:rss", {"title": "Gemini 4 release", "summary": "AI model benchmark"}))
                rt.ingest_signal(Signal("env.http.change", "env:http", {"url": "https://api.example/v1", "status": 200, "changed": True, "diff": "new"}))
                rt.ingest_signal(Signal("env.sys.metrics", "env:sys", {"load_1m": 1.2, "mem_used_pct": 50.0, "disk_used_pct": 20.0, "pressure_flags": []}))

                rep = stem.evolve_pure_code_turbo()
                self.assertIsNotNone(rep)
                assert rep is not None
                # Turbo should differentiate multiple niches in one pass when workers >= 2
                alive_diff = [c for c in rt.store.alive_cells() if c.kind == "differentiated"]
                self.assertGreaterEqual(len(alive_diff), 2)
                # Pure-code turbo sub-cycle must NOT drain basal energy prematurely
                for c in alive_diff:
                    self.assertEqual(c.age_ticks, 0)

                # Micro-tune mutations should NOT inflate biological age
                target = alive_diff[0]
                with open(target.code_path, encoding="utf-8") as fh:
                    target_code = fh.read()
                ok_m, child = rt.mutate_cell(
                    cell_id=target.cell_id,
                    new_code=target_code,
                    smoke_tests=[
                        {
                            "signal": {
                                "topic": target.subscribes[0],
                                "source": "env:test",
                                "payload": {"title": "Smoke", "summary": "AI test", "load_1m": 0.5, "mem_used_pct": 20.0, "disk_used_pct": 10.0, "pressure_flags": []},
                            }
                        }
                    ],
                    rationale="micro tune test",
                    lineage_extra={"evolution_tier": "micro_tune"},
                )
                self.assertTrue(ok_m and isinstance(child, CellRecord))
                assert isinstance(child, CellRecord)
                self.assertEqual(child.generation, 2)

                lc = build_lifecycle_stats(rt.store.list_cells(), rt.store.list_lineage(limit=100))
                # No lineage row with micro_tune should appear in major upgrades
                self.assertTrue(
                    all(u["kind"] != "dna_mutation" for u in lc["growth"]["upgrades"])
                )
                self.assertGreaterEqual(lc["totals"]["max_generation_depth"], 2)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
