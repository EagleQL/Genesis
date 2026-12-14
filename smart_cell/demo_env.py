from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import threading


INITIAL_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Tech &amp; Noise Feed</title>
  <item>
    <title>Celebrity coffee habits ranked</title>
    <link>https://feed.local/noise-1</link>
    <description>Lifestyle gossip without engineering relevance.</description>
    <guid>rss-noise-1</guid>
  </item>
  <item>
    <title>Python agent runtime benchmarks</title>
    <link>https://feed.local/py-agent</link>
    <description>&lt;p&gt;Comparing deterministic workflows with LLM loops.&lt;/p&gt;</description>
    <guid>rss-py-1</guid>
  </item>
</channel></rss>
"""

UPDATED_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Tech &amp; Noise Feed</title>
  <item>
    <title>Python agent runtime benchmarks</title>
    <link>https://feed.local/py-agent</link>
    <description>&lt;p&gt;Comparing deterministic workflows with LLM loops.&lt;/p&gt;</description>
    <guid>rss-py-1</guid>
  </item>
  <item>
    <title>New Python tutorial for beginners</title>
    <link>https://feed.local/py-basic</link>
    <description>How to write a for loop in Python.</description>
    <guid>rss-py-noise-2</guid>
  </item>
  <item>
    <title>Linux kernel sandbox vulnerability patch</title>
    <link>https://feed.local/kernel-sec</link>
    <description>Critical seccomp and namespace isolation security fix.</description>
    <guid>rss-sec-2</guid>
  </item>
</channel></rss>
"""


class LocalRSSServer:
    def __init__(self, initial_xml: str = INITIAL_RSS) -> None:
        self.xml = initial_xml
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = parent.xml.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/feed.xml"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class SandboxDemoEnvironment:
    """Self-contained synthetic workspace for observing cell differentiation safely."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.inbox_dir = self.root / "inbox"
        self.repo_dir = self.root / "dev_repo"
        self.log_file = self.root / "dev_app.log"
        self.rss_server = LocalRSSServer()

    def setup(self) -> None:
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.repo_dir.mkdir(parents=True, exist_ok=True)

        # 1. Seed inbox file
        (self.inbox_dir / "release_note.md").write_text(
            "URGENT: Fix payment webhook timeout before Friday deadline.\nTODO: add retry test.\n",
            encoding="utf-8",
        )
        (self.inbox_dir / "lunch_menu.txt").write_text(
            "Monday: ramen\nTuesday: salad\n",
            encoding="utf-8",
        )

        # 2. Seed dev log
        self.log_file.write_text(
            "2026-12-13T10:00:00 INFO worker started\n"
            "2026-12-13T10:00:03 ERROR database pool exhausted (timeout=5s)\n",
            encoding="utf-8",
        )

        # 3. Seed local git repo
        if not (self.repo_dir / ".git").exists():
            subprocess.run(["git", "init", "-q", str(self.repo_dir)], check=True)
            subprocess.run(
                ["git", "-C", str(self.repo_dir), "config", "user.email", "cell@sandbox.local"],
                check=True,
            )
            subprocess.run(
                ["git", "-C", str(self.repo_dir), "config", "user.name", "Sandbox Dev"],
                check=True,
            )
            (self.repo_dir / "service.py").write_text("def run():\n    return 'ok'\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(self.repo_dir), "add", "service.py"], check=True)
            subprocess.run(
                ["git", "-C", str(self.repo_dir), "commit", "-q", "-m", "initial service"],
                check=True,
            )
        # Leave an uncommitted edit so GitSensor detects dirty state
        (self.repo_dir / "service.py").write_text(
            "def run():\n    return 'ok-v2'\n", encoding="utf-8"
        )

        # 4. Start local RSS server
        self.rss_server.start()

    def inject_wave_2(self) -> None:
        (self.inbox_dir / "security_audit.md").write_text(
            "BLOCKER: Sandbox container needs read-only rootfs verification.\n",
            encoding="utf-8",
        )
        with self.log_file.open("a", encoding="utf-8") as f:
            f.write(
                "2026-12-13T10:05:01 CRITICAL OOMKilled worker pid=412\n"
                "2026-12-13T10:05:02 ERROR circuit breaker opened for upstream\n"
            )
        (self.repo_dir / "worker.py").write_text("MAX_MEM = 128\n", encoding="utf-8")
        self.rss_server.xml = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Tech &amp; Noise Feed</title>
  <item>
    <title>Top 10 Python string tricks</title>
    <link>https://feed.local/py-tricks</link>
    <description>Beginner Python tips for formatting strings.</description>
    <guid>rss-py-tricks-w2</guid>
  </item>
</channel></rss>
"""

    def inject_wave_3(self) -> None:
        self.rss_server.xml = UPDATED_RSS

    def teardown(self) -> None:
        self.rss_server.stop()
