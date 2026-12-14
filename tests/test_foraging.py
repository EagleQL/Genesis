from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from smart_cell.foraging import ForagingEngine
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell
from smart_cell.types import CellTier, Signal
from smart_cell.web import ColonyController, create_web_server


SIMPLE_L1_CODE = """def handle(signal):
    p = signal.get("payload", {})
    title = str(p.get("title", "item"))[:80]
    return [{"topic": "cell.parsed.item", "payload": {"title": title, "severity": "medium"}}]
"""

SIMPLE_L1_SMOKE = [
    {
        "signal": {"topic": "env.dry.topic", "source": "t", "payload": {"title": "hello"}},
        "expect_topics": ["cell.parsed.item"],
    }
]


class TestActiveInformationForaging(unittest.TestCase):
    def test_information_acts_as_nutrient_with_novelty_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            ok, rec = rt.mount_differentiated_cell(
                name="nutrient_feeder",
                role="L1 info consumer",
                subscribes=["env.feed.test"],
                emits=["cell.parsed.item"],
                code=SIMPLE_L1_CODE,
                smoke_tests=SIMPLE_L1_SMOKE,
                rationale="test",
                tier=CellTier.CELL.value,
            )
            self.assertTrue(ok)
            cell_id = rec.cell_id
            start_e = rt.store.get_cell(cell_id).energy

            # Novel signal feeds the cell net-positive energy (+0.28 nutrient - 0.05 exec > 0)
            rt.ingest_signal(
                Signal(topic="env.feed.test", source="s", payload={"title": "Unique Discovery A"})
            )
            after_novel = rt.store.get_cell(cell_id).energy
            self.assertGreater(after_novel, start_e)

            # Identical duplicate signal yields 0 nutrient (so net energy decreases by exec cost)
            rt.ingest_signal(
                Signal(topic="env.feed.test", source="s", payload={"title": "Unique Discovery A"})
            )
            after_dup = rt.store.get_cell(cell_id).energy
            self.assertLess(after_dup, after_novel)

            stats = rt.store.foraging_nutrient_stats()
            self.assertEqual(stats["total_absorptions"], 1)
            self.assertGreater(stats["total_nutrient_energy"], 0.0)
            rt.close()

    def test_hungry_cell_chemotaxes_from_dry_topic_to_nutrient_hotspot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            ok, rec = rt.mount_differentiated_cell(
                name="starving_scout",
                role="L1 cell on dry topic",
                subscribes=["env.dry.topic"],
                emits=["cell.parsed.item"],
                code=SIMPLE_L1_CODE,
                smoke_tests=SIMPLE_L1_SMOKE,
                rationale="test",
                tier=CellTier.CELL.value,
            )
            self.assertTrue(ok)
            # Drain energy so cell is hungry
            rt.metabolism.adjust(rt.store.get_cell(rec.cell_id), -5.0, "test_starvation")

            # Pour novel signals into another L1-compatible topic (hotspot)
            for i in range(6):
                rt.ingest_signal(
                    Signal(
                        topic="env.research.signal",
                        source="env:stim",
                        payload={"title": f"Breakthrough paper #{i}"},
                    )
                )

            engine = ForagingEngine(rt, enabled=True)
            res = engine.step(mode="migrate")
            self.assertEqual(len(res.actions), 1)
            self.assertEqual(res.actions[0]["kind"], "niche_migrate")
            self.assertEqual(res.actions[0]["cell_id"], rec.cell_id)

            updated = rt.store.get_cell(rec.cell_id)
            self.assertIn("env.research.signal", updated.subscribes)
            # Dry topic was abandoned because it had 0 signals
            self.assertNotIn("env.dry.topic", updated.subscribes)

            events = rt.store.list_foraging_events(kind="niche_migrate")
            self.assertEqual(len(events), 1)
            self.assertIn("env.research.signal", events[0]["to_dim"])
            rt.close()

    def test_vertical_cognitive_ascent_cross_domain_and_meta_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            # Seed two distinct L1 cell.* streams so L1->L2 cross-domain tissue ascends
            for i in range(3):
                rt.store.record_signal(
                    Signal(topic="cell.ai.tagged", source="c1", payload={"title": f"AI {i}"}),
                    handled_by=[],
                )
                rt.store.record_signal(
                    Signal(topic="cell.sec.alert", source="c2", payload={"title": f"Sec {i}"}),
                    handled_by=[],
                )

            engine = ForagingEngine(rt, enabled=True)
            res1 = engine.step(mode="ascent", force=True)
            self.assertEqual(len(res1.actions), 1)
            self.assertEqual(res1.actions[0]["kind"], "cognitive_ascent")
            self.assertEqual(res1.actions[0]["tier"], CellTier.TISSUE.value)
            self.assertIn("tissue.cross.insight", res1.actions[0]["to_dim"])

            # Now seed a second tissue.* stream so L2->L3/L4 meta-cognition organ ascends
            rt.store.record_signal(
                Signal(topic="tissue.cross.insight", source="t1", payload={"title": "Cross 1"}),
                handled_by=[],
            )
            rt.store.record_signal(
                Signal(topic="tissue.sys.health", source="t2", payload={"title": "Sys 1"}),
                handled_by=[],
            )
            res2 = engine.step(mode="ascent", force=True)
            self.assertEqual(len(res2.actions), 1)
            self.assertEqual(res2.actions[0]["tier"], CellTier.ORGAN.value)
            self.assertIn("internal.cognition.pulse", res2.actions[0]["to_dim"])
            rt.close()

    def test_autonomous_frontier_discovery_prioritizes_uncharted_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            added_sources: list[tuple[str, str, str]] = []

            def fake_add(kind: str, name: str, target: str) -> dict:
                added_sources.append((kind, name, target))
                return {"source_id": f"src_{len(added_sources)}", "initial_emitted": 3}

            engine = ForagingEngine(
                rt,
                enabled=True,
                discover_cooldown_s=5.0,
                probe_fn=lambda url: True,
            )
            res = engine.step(mode="discover", add_source_fn=fake_add, force=True)
            self.assertEqual(len(res.actions), 1)
            self.assertEqual(res.actions[0]["kind"], "source_discover")
            self.assertEqual(len(added_sources), 1)

            events = rt.store.list_foraging_events(kind="source_discover")
            self.assertEqual(len(events), 1)
            rt.close()

    def test_web_api_forage_endpoint_and_setting_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            rt = CellRuntime(state_dir)
            stem = StemCell(rt, LocalHeuristicBrain())
            ctrl = ColonyController(rt, stem, auto_start=False)
            ctrl.foraging.probe_fn = lambda url: False  # keep offline in unit test
            server = create_web_server(ctrl, host="127.0.0.1", port=0)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # Toggle foraging_enabled=False and verify persistence
                req = urllib.request.Request(
                    f"{base}/api/control",
                    data=json.dumps({"foraging_enabled": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    ctrl_res = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(ctrl_res["foraging"]["enabled"])

                # Manual forage step API works cleanly
                req2 = urllib.request.Request(
                    f"{base}/api/forage/step",
                    data=json.dumps({"mode": "auto", "force": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=5) as resp:
                    step_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(step_res["ok"])
                self.assertIn("colony_drive", step_res)
            finally:
                server.shutdown()
                server.server_close()
                rt.close()

            # Reopen and confirm foraging_enabled=False survived restart
            rt2 = CellRuntime(state_dir)
            ctrl2 = ColonyController(rt2, StemCell(rt2, LocalHeuristicBrain()), auto_start=False)
            self.assertFalse(ctrl2.foraging.enabled)
            rt2.close()


if __name__ == "__main__":
    unittest.main()
