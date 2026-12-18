from __future__ import annotations

import ast
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request

from smart_cell.agency import (
    ACTION_TO_PERMISSION,
    ALLOWED_WRITE_EXTS,
    ALLOWED_WRITE_SUBDIRS,
    PERMISSION_BY_KEY,
    PERMISSION_CATALOG,
    PERMISSION_TO_ACTION,
)
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell
from smart_cell.web import ColonyController, create_web_server


REPO_ROOT = Path(__file__).resolve().parent.parent
SMART_CELL_DIR = REPO_ROOT / "smart_cell"
DASHBOARD_HTML_PATH = SMART_CELL_DIR / "static" / "dashboard.html"
DOCKER_COMPOSE_PATH = REPO_ROOT / "docker-compose.yml"
GITIGNORE_PATH = REPO_ROOT / ".gitignore"


class GuardrailsInvariantsTests(unittest.TestCase):
    """Executable architecture, security, and UI guardrails to catch regressions early."""

    def test_docker_compose_security_and_readonly_host_mounts(self) -> None:
        if not DOCKER_COMPOSE_PATH.exists():
            self.skipTest("docker-compose.yml not present in minimal container image")
        text = DOCKER_COMPOSE_PATH.read_text(encoding="utf-8")
        # Container hardening invariants
        self.assertIn("read_only: true", text)
        self.assertIn("no-new-privileges:true", text)
        self.assertRegex(text, r"cap_drop:\s*\n\s*-\s*ALL")
        # Dashboard port MUST bind loopback only (never 0.0.0.0)
        self.assertIn("127.0.0.1:${SMART_CELL_PORT:-37429}:37429", text)
        self.assertNotRegex(text, r'["\']?0\.0\.0\.0:[^"\']*37429')
        # Host workspace & downloads MUST remain strictly read-only (:ro)
        self.assertRegex(text, r"/mnt/host_workspace:ro\b")
        self.assertRegex(text, r"/mnt/host_downloads:ro\b")
        self.assertNotRegex(text, r"/mnt/host_workspace:rw\b")
        self.assertNotRegex(text, r"/mnt/host_downloads:rw\b")
        # .env MUST stay gitignored
        gi_lines = {ln.strip() for ln in GITIGNORE_PATH.read_text(encoding="utf-8").splitlines()}
        self.assertIn(".env", gi_lines)

    def test_all_python_sources_parse_and_web_handler_never_hallucinates_store(self) -> None:
        py_files = sorted(SMART_CELL_DIR.glob("*.py"))
        self.assertGreater(len(py_files), 10)
        for pyf in py_files:
            src = pyf.read_text(encoding="utf-8")
            ast.parse(src, filename=str(pyf))

        # Specifically guard smart_cell/web.py Handler against `self.store` / `controller.store`
        web_src = (SMART_CELL_DIR / "web.py").read_text(encoding="utf-8")
        web_tree = ast.parse(web_src, filename="smart_cell/web.py")
        handler_cls = None
        for node in ast.walk(web_tree):
            if isinstance(node, ast.ClassDef) and node.name == "Handler":
                handler_cls = node
                break
        self.assertIsNotNone(handler_cls, "Handler class not found in smart_cell/web.py")
        assert handler_cls is not None
        forbidden_hits: list[str] = []
        for node in ast.walk(handler_cls):
            if isinstance(node, ast.Attribute) and node.attr == "store":
                if isinstance(node.value, ast.Name) and node.value.id in ("self", "controller"):
                    forbidden_hits.append(f"{node.value.id}.store at line {node.lineno}")
        self.assertEqual(
            forbidden_hits,
            [],
            f"web.py Handler must use controller.runtime.store, found: {forbidden_hits}",
        )

    def test_agency_permission_action_bijection_and_safe_write_literals(self) -> None:
        catalog_keys = {p.key for p in PERMISSION_CATALOG}
        self.assertEqual(catalog_keys, set(PERMISSION_BY_KEY.keys()))
        self.assertEqual(catalog_keys, set(PERMISSION_TO_ACTION.keys()))
        self.assertEqual(catalog_keys, set(ACTION_TO_PERMISSION.values()))
        self.assertEqual(set(ACTION_TO_PERMISSION.keys()), set(PERMISSION_TO_ACTION.values()))

        # Every literal self._safe_write_file("subdir", "file.ext", ...) call must satisfy whitelists
        agency_src = (SMART_CELL_DIR / "agency.py").read_text(encoding="utf-8")
        tree = ast.parse(agency_src, filename="smart_cell/agency.py")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_safe_write_file"
                and len(node.args) >= 2
            ):
                sub_arg, file_arg = node.args[0], node.args[1]
                if isinstance(sub_arg, ast.Constant) and isinstance(sub_arg.value, str):
                    self.assertIn(
                        sub_arg.value,
                        ALLOWED_WRITE_SUBDIRS,
                        f"agency.py:{node.lineno} writes to disallowed subdir {sub_arg.value!r}",
                    )
                if isinstance(file_arg, ast.Constant) and isinstance(file_arg.value, str):
                    ext = Path(file_arg.value).suffix.lower()
                    self.assertIn(
                        ext,
                        ALLOWED_WRITE_EXTS,
                        f"agency.py:{node.lineno} writes disallowed extension {ext!r} ({file_arg.value!r})",
                    )

    def test_dashboard_html_js_syntax_handlers_and_agency_ui_contracts(self) -> None:
        html = DASHBOARD_HTML_PATH.read_text(encoding="utf-8")
        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S | re.I)
        self.assertGreaterEqual(len(scripts), 1, "Expected inline <script> in dashboard.html")

        # Validate inline JS syntax via node --check whenever node is installed
        node_bin = shutil.which("node")
        if node_bin:
            for idx, body in enumerate(scripts):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=True, encoding="utf-8") as tmp:
                    tmp.write(body)
                    tmp.flush()
                    proc = subprocess.run([node_bin, "--check", tmp.name], capture_output=True, text=True)
                    self.assertEqual(
                        proc.returncode,
                        0,
                        f"dashboard.html <script>[{idx}] syntax error:\n{proc.stderr}",
                    )

        # Every static HTML inline event handler must call a defined JS function
        all_js = "\n".join(scripts)
        defined_fns = set(re.findall(r"\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", all_js))
        defined_fns |= set(
            re.findall(
                r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
                all_js,
            )
        )
        defined_fns |= set(re.findall(r"\bwindow\.([A-Za-z_$][\w$]*)\s*=", all_js))
        static_html = re.sub(r"<script(?:\s[^>]*)?>.*?</script>", "", html, flags=re.S | re.I)
        ignore = {
            "if", "for", "while", "switch", "return", "event", "document",
            "window", "this", "Boolean", "String", "Number",
        }
        missing: list[str] = []
        for m in re.finditer(r'\bon(?:click|change|input|submit)\s*=\s*"([^"]+)"', static_html, flags=re.I):
            for fm in re.finditer(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(", m.group(1)):
                fn = fm.group(1)
                if fn not in ignore and fn not in defined_fns:
                    missing.append(fn)
        self.assertEqual(missing, [], f"Undefined JS handlers referenced in dashboard.html: {missing}")

        # Structural UI contracts for Agency vs Inbound Webhook Injector
        self.assertIn('id="view-agency"', html)
        self.assertIn('id="agencyRequestsPane"', html)
        self.assertIn('id="agencyMatrixBody"', html)
        self.assertNotIn('id="webhookToggle"', html, "Outbound webhook toggle must not live in #view-outputs")
        self.assertNotIn('id="btnToggleWebhookPush"', html, "Webhook toggle belongs per-row in permission matrix")
        self.assertIn("togglePermissionActive", defined_fns)
        self.assertIn("testPermission", defined_fns)

    def test_web_api_settings_and_permission_toggle_http_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rt = CellRuntime(Path(td))
            stem = StemCell(rt, brain=LocalHeuristicBrain(), goal="guardrail smoke")
            ctrl = ColonyController(rt, stem, poll_interval_s=60.0, evolve_every=99)
            srv = create_web_server(ctrl, host="127.0.0.1", port=0)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                # 1) GET /api/state
                with urllib.request.urlopen(f"{base}/api/state", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    st = json.loads(r.read().decode("utf-8"))
                self.assertIn("agency", st)
                self.assertIn("webhook_push_enabled", st["agency"])
                perms = st["agency"]["permissions"]
                self.assertEqual(len(perms), len(PERMISSION_CATALOG))
                self.assertTrue(all("active" in p and "action_type" in p for p in perms))

                # 2) POST /api/settings/set (regression guard for old self.store crash)
                req_set = urllib.request.Request(
                    f"{base}/api/settings/set",
                    data=json.dumps({"key": "enable_webhook_push", "value": "false"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_set, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertTrue(json.loads(r.read().decode("utf-8"))["ok"])

                # 3) POST /api/agency/permission/<key>/toggle
                req_tog = urllib.request.Request(
                    f"{base}/api/agency/permission/write_knowledge_note/toggle",
                    data=json.dumps({"active": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_tog, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    tog_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(tog_res["ok"])
                self.assertFalse(tog_res["active"])
            finally:
                srv.shutdown()
                srv.server_close()
                rt.close()


if __name__ == "__main__":
    unittest.main()
