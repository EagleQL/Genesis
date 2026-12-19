from __future__ import annotations

import ast
import io
import json
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from smart_cell.demo_env import LocalRSSServer
from smart_cell.evolution_engine import PureCodeTurboEngine, generate_mutants
from smart_cell.llm import GeminiBrain, LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.sandbox import run_cell_batch_in_sandbox
from smart_cell.sensors import RSSSensor
from smart_cell.stem import StemCell
from smart_cell.stimulus import EnvironmentStimulusSensor
from smart_cell.types import CellRecord, CellStatus, CellTier, Signal


class ColonyOptimizationsTests(unittest.TestCase):
    def test_item1_dormant_low_power_protects_healthy_sparse_rss_cell(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code = "def handle(signal):\n    return [{'topic': 'cell.rss.clean', 'payload': {'title': 'ok'}}]\n"
                smoke = [{"signal": Signal("env.rss.item", "t", {}).to_dict(), "expect_topics": ["cell.rss.clean"]}]
                ok, rss_cell = rt.mount_differentiated_cell(
                    "rss_guardian", "clean rss", ["env.rss.item"], ["cell.rss.clean"], code, smoke, "test", tier="cell"
                )
                self.assertTrue(ok and isinstance(rss_cell, CellRecord))
                assert isinstance(rss_cell, CellRecord)

                # Simulate 35 quiet ticks with no new RSS posts: healthy RSS cell enters dormant sleep and survives!
                for _ in range(35):
                    rt.metabolic_gc()
                cur = rt.store.get_cell(rss_cell.cell_id)
                self.assertIsNotNone(cur)
                assert cur is not None
                self.assertEqual(cur.status, CellStatus.ALIVE.value)
                self.assertGreaterEqual(cur.energy, 2.0)
            finally:
                rt.close()

    def test_item1_persistent_rss_dedup_across_restarts(self) -> None:
        rss_srv = LocalRSSServer()
        rss_srv.start()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                rt1 = CellRuntime(tmp)
                s1 = RSSSensor([rss_srv.url], sensor_id="env:rss:feed1", store=rt1.store)
                first = s1.poll()
                self.assertEqual(len(first), 2)
                rt1.close()

                # Simulated restart: fresh RSSSensor instance backed by same SQLite store emits 0 duplicates!
                rt2 = CellRuntime(tmp)
                s2 = RSSSensor([rss_srv.url], sensor_id="env:rss:feed1", store=rt2.store)
                second = s2.poll()
                self.assertEqual(len(second), 0)
                rt2.close()
            finally:
                rss_srv.stop()

    def test_item2_batch_sandbox_and_ast_semantic_bounds_and_anti_jitter(self) -> None:
        code = """
def handle(signal):
    p = signal.get("payload", {})
    mem = float(p.get("mem_used_pct", 0.0))
    txt = str(p.get("msg", ""))[:40]
    if mem > 85.0 and len(txt) >= 1:
        return [{"topic": "cell.sys.alert", "payload": {"title": txt}}]
    return []
"""
        batch = run_cell_batch_in_sandbox(
            code,
            [
                {"topic": "env.sys.metrics", "payload": {"mem_used_pct": 90.0, "msg": "high mem"}},
                {"topic": "env.sys.metrics", "payload": {"mem_used_pct": 50.0, "msg": "normal"}},
            ],
        )
        self.assertTrue(batch["ok"])
        self.assertEqual(len(batch["runs"]), 2)
        self.assertEqual(len(batch["runs"][0]["events"]), 1)
        self.assertEqual(len(batch["runs"][1]["events"]), 0)
        self.assertGreater(batch["total_handle_ms"], 0.0)

        # AST semantic bounds: percentage 85.0 stays <= 98.0, slice [:40] and int 1 are untouched!
        dummy = CellRecord(
            cell_id="cell_x", name="sys_norm", role="r", kind="differentiated",
            tier=CellTier.CELL.value, subscribes=["env.sys.metrics"], emits=["cell.sys.alert"],
            capabilities=[], generation=1,
        )
        mutants = generate_mutants(dummy, code, max_mutants=6)
        self.assertGreaterEqual(len(mutants), 1)
        for m in mutants:
            self.assertIn("[:40]", m.code)
            tree = ast.parse(m.code)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, float) and node.value > 0:
                    self.assertLessEqual(node.value, 98.0)

        # Anti-jitter: identical deterministic outputs should NOT promote a random param mutant
        engine = PureCodeTurboEngine(cpu_budget_pct=50, cooldown_s=0.1)
        replay = [
            {"topic": "env.sys.metrics", "source": "s", "payload": {"mem_used_pct": 20.0, "msg": "a"}},
            {"topic": "env.sys.metrics", "source": "s", "payload": {"mem_used_pct": 25.0, "msg": "b"}},
        ]
        winner, _we, _pe = engine.run_tournament(dummy, code, replay, respect_cooldown=False)
        self.assertIsNone(winner)

    def test_item3_generic_tissue_organ_bridge_and_output_dedup_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                stem = StemCell(rt, LocalHeuristicBrain())
                # Publish a Gemini-style custom tissue topic not hardcoded as tissue.ai.* / tissue.ops.*
                rt.ingest_signal(
                    Signal(
                        "tissue.sys.health_status",
                        "tissue_sys_health",
                        {"status": "degraded", "severity": "high", "title": "磁盘压力告警", "body": "92%"},
                    )
                )
                rep = stem.evolve_once(force=True)
                self.assertTrue(any("sys_health_status_organ" in a for a in rep.applied))

                # Routine benign/low heartbeat MUST stay silent
                rt.ingest_signal(
                    Signal(
                        "tissue.sys.health_status",
                        "tissue_sys_health",
                        {"status": "healthy", "severity": "low", "title": "系统运行平稳通报"},
                    )
                )
                self.assertEqual(len(rt.store.list_outputs(limit=10)), 0)

                # Real high alert delivered once, duplicate within 300s suppressed!
                rt.ingest_signal(
                    Signal("user.alert", "organ_test", {"title": "重复告警测试", "body": "a", "severity": "high"})
                )
                rt.ingest_signal(
                    Signal("user.alert", "organ_test", {"title": "重复告警测试", "body": "a", "severity": "high"})
                )
                outs = rt.store.list_outputs(limit=10)
                self.assertEqual(len(outs), 1)
            finally:
                rt.close()

    def test_item4_gemini_thinking_budget_and_400_fallback(self) -> None:
        brain = GeminiBrain(api_key="test-key", model="gemini-3.8-flash", thinking_budget=512)
        seen_bodies: list[dict] = []

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({
                    "candidates": [{"content": {"parts": [{"text": '{"actions": []}'}]}}],
                    "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20, "thoughtsTokenCount": 40, "totalTokenCount": 160},
                }).encode("utf-8")

        def _fake_urlopen(req, timeout=45.0):
            body = json.loads(req.data.decode("utf-8"))
            seen_bodies.append(body)
            if len(seen_bodies) == 1:
                raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b"unsupported thinkingConfig"))
            return _FakeResp()

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            actions = brain.propose("goal", {"alive_cells": []})
        self.assertEqual(actions, [])
        self.assertEqual(len(seen_bodies), 2)
        self.assertEqual(seen_bodies[0]["generationConfig"]["thinkingConfig"]["thinkingBudget"], 512)
        self.assertNotIn("thinkingConfig", seen_bodies[1]["generationConfig"])

    def test_item5_storage_pruning_and_novelty_energy_reward(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # Repetitive identical payload should get 0 novelty reward, novel payload gets full reward
                n1 = rt._compute_emission_novelty("cell.sys", {"title": "平稳"})
                n2 = rt._compute_emission_novelty("cell.sys", {"title": "平稳"})
                n3 = rt._compute_emission_novelty("user.digest", {"title": "新 AI 论文突破"})
                self.assertEqual(n1, 1.0)
                self.assertEqual(n2, 0.0)
                self.assertEqual(n3, 1.2)

                # Rolling DB pruning trims excess signals
                for i in range(15):
                    rt.store.record_signal(Signal("env.test", "env:t", {"i": i}), [])
                pruned = rt.store.prune_history(max_signals=5)
                self.assertGreaterEqual(pruned["signals"], 10)
                self.assertEqual(len(rt.store.recent_signals(limit=50)), 5)
            finally:
                rt.close()

    def test_stimulus_engine_drives_full_3_tier_multi_organ_emergence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                stim = EnvironmentStimulusSensor(intensity="high", seed=42)
                rt.register_sensor(stim)
                stem = StemCell(rt, LocalHeuristicBrain(), max_alive_cells=28)

                # Poll high-intensity stimuli & run pure-code evolution cycles so L1 -> L2 -> L3 all emerge!
                # 6 cycles guarantee emergence even on 2-core runners (turbo limits actions/cycle to CPUs/2).
                for _ in range(6):
                    rt.poll_sensors()
                    stem.evolve_once(force=True)

                alive = [c for c in rt.store.alive_cells() if c.kind == "differentiated"]
                tiers = {c.tier for c in alive}
                self.assertIn("cell", tiers)
                self.assertIn("tissue", tiers)
                self.assertIn("organ", tiers)
                self.assertGreaterEqual(len(alive), 6)
                # Generic research modality must have emerged L1 -> L2 -> L3 cleanly
                names = {c.name for c in alive}
                self.assertIn("research_signal_cell", names)
                self.assertGreaterEqual(len(rt.store.list_outputs(limit=30)), 1)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
