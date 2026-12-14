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
                self.assertIn("首份基线报告", txt)

                # Second forced run after a brand-new download lands -> Incremental Delta detects it!
                (dl / "fresh_breakthrough_paper.pdf").write_bytes(b"%PDF-1.4")
                res_delta = engine.produce_hourly_deliverable(
                    allow_llm_polish=False, push_webhook=False, write_host_file=True, force=True
                )
                self.assertTrue(res_delta["ok"])
                txt2 = latest.read_text(encoding="utf-8")
                self.assertIn("fresh_breakthrough_paper.pdf", txt2)
                self.assertIn("本小时新落入下载目录", txt2)

                # Hourly cadence prevents spam on immediate non-forced repeat
                res2 = engine.produce_hourly_deliverable(allow_llm_polish=False, push_webhook=False, force=False)
                self.assertFalse(res2["ok"])
                self.assertEqual(res2["skipped_reason"], "hourly_work_cadence_not_due")
            finally:
                rt.close()

    def test_edge_cases_symlinks_oversized_binary_and_abnormal_webhook_or_io(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "workspace"
            dl = Path(tmp) / "downloads"
            outside = Path(tmp) / "outside_secret_dir"
            proj = ws / 'weird"proj\\name'
            proj.mkdir(parents=True)
            dl.mkdir(parents=True)
            outside.mkdir(parents=True)
            (outside / "private.txt").write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")

            # 1) Broken symlink, outside-escaping symlink, and self-referencing directory loop symlink!
            (proj / "broken_link.py").symlink_to(Path(tmp) / "does_not_exist.py")
            (proj / "escape_link.md").symlink_to(outside / "private.txt")
            (proj / "loop_dir").symlink_to(proj)
            (dl / "escape_dl.pdf").symlink_to(outside / "private.txt")
            (dl / "broken_dl.zip").symlink_to(Path(tmp) / "missing.zip")

            # 2) Oversized file (>64KB) + binary NUL-byte file disguised as .py + weird filename with quotes/parens
            (proj / "README.md").write_text("A" * (90 * 1024), encoding="utf-8")
            (proj / "fake_binary.py").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00# TODO: should never be read\n")
            (proj / "real.py").write_text("# TODO: verify edge case resilience\n", encoding="utf-8")
            (dl / 'doc"with(parens)\\and.pdf').write_bytes(b"%PDF-1.4")

            # 3) Empty git repo with 0 commits (HEAD does not exist yet!)
            empty_git = ws / "empty-git-repo"
            empty_git.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=empty_git, check=True)

            ws_sensor = HostWorkspaceSensor(ws, min_poll_interval_s=0.0)
            dl_sensor = HostDownloadsSensor(dl, min_poll_interval_s=0.0)
            ws_snap = ws_sensor.scan_snapshot()
            dl_snap = dl_sensor.scan_snapshot()

            # Symlinks & binary files skipped safely, real TODO captured, no crash on empty git repo!
            ws_files = [f["rel_path"] for f in ws_snap["recent_files"]]
            self.assertNotIn("broken_link.py", ws_files)
            self.assertNotIn("escape_link.md", ws_files)
            self.assertIn("real.py", ws_files)
            todo_texts = [t["text"] for t in ws_snap["todos"]]
            self.assertTrue(any("edge case resilience" in t for t in todo_texts))
            self.assertFalse(any("should never be read" in t for t in todo_texts))
            dl_names = [it["name"] for it in dl_snap["recent_items"]]
            self.assertNotIn("escape_dl.pdf", dl_names)
            self.assertNotIn("broken_dl.zip", dl_names)
            self.assertIn('doc"with(parens)\\and.pdf', dl_names)

            # 4) Abnormal webhook responses (exception / HTTP 502 / malformed non-dict) + unwritable host output path!
            class _FailingAgency:
                def __init__(self, mode: str, ws_dir: Path) -> None:
                    self.mode = mode
                    self.workspace_dir = ws_dir

                def has_permission(self, key: str) -> bool:
                    return key == "external_webhook_post"

                def execute_action(self, **kwargs):
                    if self.mode == "timeout":
                        raise TimeoutError("webhook gateway timed out")
                    if self.mode == "http502":
                        return {"ok": False, "http_status": 502, "summary": "Bad Gateway"}
                    return "unexpected_non_dict"

            state_dir = Path(tmp) / "state"
            rt = CellRuntime(state_dir)
            try:
                # Point host_output_dir at a REGULAR FILE so mkdir/write fails with OSError!
                bad_out_path = Path(tmp) / "not_a_dir"
                bad_out_path.write_text("blocker", encoding="utf-8")

                for mode in ("timeout", "http502", "malformed"):
                    eng = AutonomousWorkEngine(
                        rt,
                        workspace_sensor=ws_sensor,
                        downloads_sensor=dl_sensor,
                        agency=_FailingAgency(mode, state_dir / "org_ws"),
                        host_output_dir=bad_out_path,
                    )
                    res = eng.produce_hourly_deliverable(
                        allow_llm_polish=False, push_webhook=True, write_host_file=True, force=True
                    )
                    self.assertTrue(res["ok"], f"mode={mode}: {res}")
                    d = res["deliverable"]
                    self.assertFalse(d["webhook"]["sent"])
                    self.assertTrue(d["host_file"].startswith("write_error:"))
                    self.assertTrue(d["sandbox_file"].startswith("notes/hourly_work_"))
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
