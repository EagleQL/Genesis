from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

from smart_cell.host_observer import HostDownloadsSensor, HostWorkspaceSensor, is_secret_path
from smart_cell.runtime import CellRuntime
from smart_cell.work_engine import AutonomousWorkEngine


class WorkEngineAndHostObserverTests(unittest.TestCase):
    def test_secret_files_never_read_and_readonly_sensors_emit_host_signals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            dl = Path(tmp) / "downloads"
            proj = ws / "demo-project"
            proj.mkdir(parents=True)
            dl.mkdir(parents=True)

            # Create secret files that MUST be ignored
            (proj / ".env").write_text("SECRET_KEY=super_secret_123\n", encoding="utf-8")
            (proj / "id_rsa").write_text("PRIVATE KEY\n", encoding="utf-8")
            (dl / "prod_credentials.json").write_text('{"pw":"123"}', encoding="utf-8")

            # Create legitimate project code with TODO + git repo
            (proj / "app.py").write_text("# TODO: optimize latency in worker loop\nprint('hi')\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "t"], cwd=proj, check=True)
            subprocess.run(["git", "add", "app.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=proj, check=True)
            # Leave a dirty unstaged change
            (proj / "notes.md").write_text("work in progress\n", encoding="utf-8")

            # Create Downloads files (paper PDF + game asset)
            (dl / "agent_research_2026.pdf").write_bytes(b"%PDF-1.4 fake")
            (dl / "black_myth_steam_mod.zip").write_bytes(b"PK\x03\x04")

            self.assertTrue(is_secret_path(proj / ".env"))
            self.assertTrue(is_secret_path(proj / "id_rsa"))
            self.assertTrue(is_secret_path(dl / "prod_credentials.json"))

            ws_sensor = HostWorkspaceSensor(ws, min_poll_interval_s=0.0)
            dl_sensor = HostDownloadsSensor(dl, min_poll_interval_s=0.0)

            ws_sigs = ws_sensor.poll()
            dl_sigs = dl_sensor.poll()
            self.assertEqual(len(ws_sigs), 1)
            self.assertEqual(ws_sigs[0].topic, "env.host.workspace")
            self.assertGreaterEqual(ws_sensor.last_snapshot["todos"][0]["text"].find("optimize"), 0)
            # Secret files MUST NOT appear in scanned files!
            scanned_names = [f["rel_path"] for f in ws_sensor.last_snapshot["recent_files"]]
            self.assertNotIn(".env", scanned_names)
            self.assertNotIn("id_rsa", scanned_names)

            dl_names = [it["name"] for it in dl_sensor.last_snapshot["recent_items"]]
            self.assertNotIn("prod_credentials.json", dl_names)
            self.assertIn("agent_research_2026.pdf", dl_names)
            self.assertTrue(any(s.topic == "env.game.download" for s in dl_sigs))

            # Autonomous egglog opportunity discovery & hourly deliverable generation!
            state_dir = Path(tmp) / "state"
            out_dir = Path(tmp) / "zaowu_outputs"
            rt = CellRuntime(state_dir)
            try:
                engine = AutonomousWorkEngine(
                    rt,
                    workspace_sensor=ws_sensor,
                    downloads_sensor=dl_sensor,
                    cadence_sec=3600.0,
                    host_output_dir=out_dir,
                )
                res = engine.produce_hourly_deliverable(
                    allow_llm_polish=False,
                    push_webhook=False,
                    write_host_file=True,
                    force=True,
                )
                self.assertTrue(res["ok"], str(res))
                opps = {op["work_kind"] for op in res["deliverable"]["opportunities"]}
                # egglog autonomously discovered repo audit, TODO digest, Downloads paper triage, and game report!
                self.assertIn("repo_progress_audit", opps)
                self.assertIn("todo_and_notes_digest", opps)
                self.assertIn("downloads_knowledge_triage", opps)
                self.assertIn("game_and_rhythm_report", opps)

                # Deliverable written cleanly to isolated host output folder!
                latest = out_dir / "LATEST_BRIEF.md"
                self.assertTrue(latest.exists())
                txt = latest.read_text(encoding="utf-8")
                self.assertIn("demo-project", txt)
                self.assertIn("agent_research_2026.pdf", txt)
                self.assertNotIn("super_secret_123", txt)

                # Hourly cadence prevents spam on immediate non-forced repeat
                res2 = engine.produce_hourly_deliverable(allow_llm_polish=False, push_webhook=False, force=False)
                self.assertFalse(res2["ok"])
                self.assertEqual(res2["skipped_reason"], "hourly_work_cadence_not_due")
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
