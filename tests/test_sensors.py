from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import unittest

from smart_cell.demo_env import LocalRSSServer
from smart_cell.sensors import DevLogSensor, GitSensor, InboxSensor, RSSSensor


ATOM_XML = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Test</title>
  <entry>
    <id>atom-1</id>
    <title>Kernel isolation update</title>
    <link href="https://example.test/atom-1"/>
    <summary>Seccomp profile tightened.</summary>
    <updated>2026-12-13T00:00:00Z</updated>
  </entry>
</feed>
"""


class SensorTests(unittest.TestCase):
    def test_inbox_sensor_new_modify_and_ignore_binary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp)
            (inbox / "a.md").write_text("hello", encoding="utf-8")
            (inbox / "ignore.bin").write_bytes(b"\x00\x01\x02")
            sensor = InboxSensor(inbox)

            first = sensor.poll()
            self.assertEqual(len(first), 1)
            self.assertEqual(first[0].payload["filename"], "a.md")

            # Unchanged -> no signal
            self.assertEqual(sensor.poll(), [])

            # Modified -> emits again
            (inbox / "a.md").write_text("hello updated!", encoding="utf-8")
            second = sensor.poll()
            self.assertEqual(len(second), 1)
            self.assertIn("updated", second[0].payload["content"])

    def test_rss_sensor_rss_and_atom_and_scheme_guard(self) -> None:
        srv = LocalRSSServer()
        srv.start()
        try:
            sensor = RSSSensor([srv.url, "file:///etc/passwd"])
            items = sensor.poll()
            self.assertEqual(len(items), 2)
            # Deduplicated on repeat poll
            self.assertEqual(sensor.poll(), [])

            # Switch to Atom feed
            srv.xml = ATOM_XML
            atom_items = sensor.poll()
            self.assertEqual(len(atom_items), 1)
            self.assertEqual(atom_items[0].payload["title"], "Kernel isolation update")
        finally:
            srv.stop()

    def test_dev_log_sensor_tail_and_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "app.log"
            log.write_text("INFO start\n", encoding="utf-8")
            sensor = DevLogSensor([log])

            s1 = sensor.poll()
            self.assertEqual(len(s1), 1)
            self.assertEqual(s1[0].payload["lines"], ["INFO start"])
            self.assertEqual(sensor.poll(), [])

            with log.open("a", encoding="utf-8") as f:
                f.write("ERROR boom\n")
            s2 = sensor.poll()
            self.assertEqual(s2[0].payload["lines"], ["ERROR boom"])

            # Truncation / rotation resets offset
            log.write_text("INFO rotated\n", encoding="utf-8")
            s3 = sensor.poll()
            self.assertEqual(s3[0].payload["lines"], ["INFO rotated"])

    def test_git_sensor_detects_dirty_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.local"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
            (repo / "x.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "x.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

            sensor = GitSensor(repo)
            s1 = sensor.poll()
            self.assertEqual(len(s1), 1)
            self.assertEqual(s1[0].payload["dirty_files"], [])
            self.assertEqual(sensor.poll(), [])

            (repo / "x.py").write_text("x = 2\n", encoding="utf-8")
            s2 = sensor.poll()
            self.assertEqual(len(s2), 1)
            self.assertTrue(any("x.py" in ln for ln in s2[0].payload["dirty_files"]))


if __name__ == "__main__":
    unittest.main()
