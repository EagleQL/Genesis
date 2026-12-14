from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from smart_cell.demo_env import SandboxDemoEnvironment
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.sensors import DevLogSensor, GitSensor, InboxSensor, RSSSensor
from smart_cell.stem import StemCell
from smart_cell.types import CellStatus


class MorphogenesisLifecycleTests(unittest.TestCase):
    def test_full_differentiation_self_organization_and_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = SandboxDemoEnvironment(root / "env")
            demo.setup()
            rt = CellRuntime(root / "state")
            stem = StemCell(rt, LocalHeuristicBrain())
            try:
                rt.register_sensor(InboxSensor(demo.inbox_dir))
                rt.register_sensor(RSSSensor([demo.rss_server.url]))
                rt.register_sensor(DevLogSensor([demo.log_file]))
                rt.register_sensor(GitSensor(demo.repo_dir))

                # Wave 1: unhandled raw signals across all 4 environments
                rt.poll_sensors()
                unhandled_topics = {s["topic"] for s in rt.store.recent_unhandled_signals(20)}
                self.assertEqual(
                    unhandled_topics,
                    {"env.inbox.file", "env.rss.item", "env.dev.log", "env.dev.git"},
                )

                # Stage 1: Differentiate L1 atomic single cells (NO user outputs yet!)
                stem.evolve_once()
                stem.evolve_once()
                stem.evolve_once()
                alive = rt.store.alive_cells()
                l1_names = {c.name for c in alive if c.tier == "cell"}
                self.assertTrue(
                    {"rss_cleaner_cell", "ai_domain_tagger_cell", "dev_log_parser_cell", "inbox_extractor_cell"}.issubset(l1_names)
                )
                # Single cells MUST NOT have emitted any direct user outputs
                self.assertEqual(rt.store.list_outputs(), [])

                # Stage 2: Wave 2 events digested by L1 cells -> emit cell.* -> stem assembles L2 tissues
                demo.inject_wave_2()
                rt.poll_sensors()
                self.assertEqual(rt.store.list_outputs(), [])  # Still no L3 organ yet!
                stem.evolve_once()
                tissues = [c for c in rt.store.alive_cells() if c.tier == "tissue"]
                self.assertTrue({"ai_intel_tissue", "ops_sentinel_tissue"}.issubset({t.name for t in tissues}))
                for t in tissues:
                    self.assertTrue(len(t.members) >= 1)

                # Stage 3: Wave 3 events flow L1 -> L2 tissue -> emit tissue.* -> stem evolves L3 organs
                demo.inject_wave_3()
                with demo.log_file.open("a", encoding="utf-8") as f:
                    f.write("2026-12-13T10:09:00 CRITICAL kernel panic\n")
                rt.poll_sensors()
                stem.evolve_once()
                organs = [c for c in rt.store.alive_cells() if c.tier == "organ"]
                self.assertTrue({"ai_briefing_organ", "ops_response_organ"}.issubset({o.name for o in organs}))

                # Stage 4: Fresh event traverses full L1 -> L2 -> L3 -> user_effector pipeline!
                with demo.log_file.open("a", encoding="utf-8") as f:
                    f.write("2026-12-13T10:10:00 CRITICAL storage full\n")
                demo.rss_server.xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>AI</title>
  <item><title>Open source LLM agent kernel sandbox</title><link>https://ai.test/3</link><description>Python agent security benchmark</description><guid>w4-ai</guid></item>
</channel></rss>"""
                rt.poll_sensors()
                outs = rt.store.list_outputs(limit=30)
                self.assertTrue(any(o.topic == "user.digest" for o in outs))
                self.assertTrue(any(o.topic == "user.alert" for o in outs))
                self.assertTrue(any(o.topic == "user.action_draft" for o in outs))

                # Negative feedback on AI digest backpropagates to L2 ai_intel_tissue -> mutates to gen=2
                ai_out = next(o for o in outs if "ai_briefing_organ" in o.source_cell)
                rt.submit_feedback(ai_out.output_id, -1, "too noisy")
                rep = stem.evolve_once()
                self.assertTrue(any(a.startswith("mutate:") for a in rep.applied))
                ai_tissues = [c for c in rt.store.list_cells() if c.name == "ai_intel_tissue"]
                self.assertEqual(len(ai_tissues), 2)
                self.assertTrue(any(c.generation == 2 and c.tier == "tissue" and c.status == CellStatus.ALIVE.value for c in ai_tissues))
                self.assertTrue(any(c.generation == 1 and c.status == CellStatus.APOPTOSED.value for c in ai_tissues))

                # Rewire API preserves tier contract
                alive_tissue = next(c for c in ai_tissues if c.status == CellStatus.ALIVE.value)
                ok_rw, _ = rt.rewire_cell(alive_tissue.cell_id, ["cell.*"], alive_tissue.emits, "broaden cell inputs")
                self.assertTrue(ok_rw)
                self.assertEqual(rt.store.get_cell(alive_tissue.cell_id).subscribes, ["cell.*"])
            finally:
                rt.close()
                demo.teardown()

    def test_apoptosed_idle_cell_does_not_zombie_respawn_without_new_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox = root / "inbox"
            inbox.mkdir()
            (inbox / "note.md").write_text("TODO: check cache", encoding="utf-8")
            rt = CellRuntime(root / "state")
            rt.register_sensor(InboxSensor(inbox))
            stem = StemCell(rt, LocalHeuristicBrain())
            try:
                rt.poll_sensors()
                rep1 = stem.evolve_once()
                self.assertTrue(any("inbox_extractor_cell" in a for a in rep1.applied))
                for _ in range(6):
                    stem.evolve_once()
                inbox_cells = [c for c in rt.store.list_cells() if c.name == "inbox_extractor_cell"]
                self.assertEqual(len(inbox_cells), 1)
                self.assertEqual(inbox_cells[0].status, CellStatus.APOPTOSED.value)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
