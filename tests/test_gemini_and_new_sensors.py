from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from smart_cell.llm import GeminiBrain, LocalHeuristicBrain, build_brain
from smart_cell.runtime import CellRuntime
from smart_cell.sensors import HttpEndpointSensor, SystemMetricsSensor, WebhookSensor
from smart_cell.stem import StemCell


class _MockGeminiServer:
    def __init__(self, status: int = 200, response_obj: dict | None = None) -> None:
        self.status = status
        self.response_obj = response_obj or {}
        self.call_count = 0
        self.last_path = ""
        self.last_headers: dict[str, str] = {}
        self.last_body: dict = {}
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                parent.call_count += 1
                parent.last_path = self.path
                parent.last_headers = {k.lower(): v for k, v in self.headers.items()}
                length = int(self.headers.get("Content-Length", "0") or "0")
                parent.last_body = json.loads(self.rfile.read(length).decode("utf-8"))
                raw = json.dumps(parent.response_obj).encode("utf-8")
                self.send_response(parent.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _MockHttpTarget:
    def __init__(self) -> None:
        self.status = 200
        self.body = json.dumps({"ok": True, "version": "1.0"})
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                raw = parent.body.encode("utf-8")
                self.send_response(parent.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/health"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class GeminiAndNewSensorsTests(unittest.TestCase):
    def test_gemini_brain_request_thinking_filter_and_stem_mount(self) -> None:
        cell_action = {
            "actions": [
                {
                    "op": "differentiate",
                    "tier": "cell",
                    "rationale": "分化原子部署事件解析单细胞",
                    "name": "gemini_deploy_cell",
                    "role": "原子单细胞：解析部署推送事件",
                    "subscribes": ["env.webhook.deploy"],
                    "emits": ["cell.deploy.parsed"],
                    "code": (
                        "def handle(signal):\n"
                        "    p = signal.get('payload', {})\n"
                        "    return [{'topic': 'cell.deploy.parsed', 'payload': {'title': p.get('title', 'deploy')}}]\n"
                    ),
                    "smoke_tests": [
                        {
                            "signal": {
                                "id": "t1",
                                "topic": "env.webhook.deploy",
                                "source": "env:webhook",
                                "payload": {"title": "fail"},
                                "ts": 0,
                                "depth": 0,
                                "trace_id": "tr1",
                            },
                            "expect_topics": ["cell.deploy.parsed"],
                        }
                    ],
                }
            ]
        }
        mock = _MockGeminiServer(
            status=200,
            response_obj={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"thought": True, "text": "Internal reasoning {not json"},
                                {"text": json.dumps(cell_action)},
                            ]
                        }
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 1200,
                    "candidatesTokenCount": 400,
                    "thoughtsTokenCount": 300,
                    "cachedContentTokenCount": 200,
                    "totalTokenCount": 1900,
                },
            },
        )
        mock.start()
        # Ensure we don't treat this test's mock endpoint as a free provider
        os.environ["SMART_CELL_FREE_PROVIDER"] = "0"
        try:
            brain = GeminiBrain(
                api_key="test-secret-key",
                model="gemini-2.5-flash",
                base_url=mock.base_url,
            )
            with tempfile.TemporaryDirectory() as tmp:
                rt = CellRuntime(tmp)
                wh = WebhookSensor()
                rt.register_sensor(wh)
                try:
                    wh.push("deploy", {"title": "canary failed"})
                    rt.poll_sensors()
                    stem = StemCell(rt, brain)
                    rep = stem.evolve_once()

                    self.assertEqual(mock.last_path, "/v1beta/models/gemini-2.5-flash:generateContent")
                    self.assertEqual(mock.last_headers.get("x-goog-api-key"), "test-secret-key")
                    self.assertEqual(
                        mock.last_body["generationConfig"]["responseMimeType"],
                        "application/json",
                    )
                    self.assertTrue(any("gemini_deploy_cell" in a for a in rep.applied))
                    self.assertEqual(rep.rejected, [])
                    self.assertIsNotNone(rep.usage)
                    self.assertEqual(rep.usage.input_tokens, 1200)
                    self.assertEqual(rep.usage.output_tokens, 400)
                    self.assertEqual(rep.usage.thinking_tokens, 300)
                    self.assertEqual(rep.usage.total_tokens, 1900)
                    self.assertGreater(rep.usage.cost_usd, 0.0)
                    summary = rt.store.llm_usage_summary()
                    self.assertEqual(summary["total"]["calls"], 1)
                    self.assertEqual(summary["total"]["total_tokens"], 1900)
                    self.assertGreater(summary["total"]["cost_usd"], 0.0)

                    # Mounted Gemini-generated L1 cell emits atomic cell.deploy.parsed signal
                    wh.push("deploy", {"title": "prod rollback"})
                    rt.poll_sensors()
                    sigs = rt.store.recent_signals(limit=10, topic="cell.deploy.parsed")
                    self.assertEqual(len(sigs), 1)
                    self.assertEqual(sigs[0]["payload"]["title"], "prod rollback")
                finally:
                    rt.close()
        finally:
            mock.stop()

    def test_gemini_http_error_does_not_leak_key(self) -> None:
        mock = _MockGeminiServer(status=429, response_obj={"error": {"message": "quota exceeded"}})
        mock.start()
        try:
            brain = GeminiBrain(api_key="SUPER_SECRET_KEY", base_url=mock.base_url)
            with self.assertRaises(RuntimeError) as ctx:
                brain.propose("goal", {})
            self.assertIn("gemini_http_429", str(ctx.exception))
            self.assertNotIn("SUPER_SECRET_KEY", str(ctx.exception))
        finally:
            mock.stop()

    def test_build_brain_auto_selects_gemini(self) -> None:
        with patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "gk-123",
                "GEMINI_MODEL": "gemini-2.5-pro",
                "OPENAI_API_KEY": "ok-456",
            },
            clear=True,
        ):
            b = build_brain("auto")
            self.assertIsInstance(b, GeminiBrain)
            self.assertEqual(b.model, "gemini-2.5-pro")

    def test_http_endpoint_sensor_diff_and_error(self) -> None:
        target = _MockHttpTarget()
        target.start()
        try:
            sensor = HttpEndpointSensor([target.url, "file:///etc/passwd"])
            s1 = sensor.poll()
            self.assertEqual(len(s1), 1)
            self.assertEqual(s1[0].payload["status"], 200)
            self.assertEqual(s1[0].payload["json_keys"], ["ok", "version"])
            self.assertEqual(sensor.poll(), [])

            target.status = 503
            target.body = "overloaded"
            s2 = sensor.poll()
            self.assertEqual(len(s2), 1)
            self.assertEqual(s2[0].payload["status"], 503)
            self.assertIsNotNone(s2[0].payload["error"])
        finally:
            target.stop()

    def test_system_metrics_and_webhook_differentiation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            sys_s = SystemMetricsSensor(disk_path="/", mem_warn_pct=0.0, disk_warn_pct=0.0, load_warn=0.0)
            wh_s = WebhookSensor()
            rt.register_sensor(sys_s)
            rt.register_sensor(wh_s)
            try:
                wh_s.push("security/cve", {"title": "CVE alert", "severity": "critical", "message": "patch now"})
                rt.poll_sensors()
                stem = StemCell(rt, LocalHeuristicBrain())
                # Tick 1 -> L1 cells
                rep = stem.evolve_once()
                self.assertEqual(len(rep.applied), 2)
                alive_names = {c.name for c in rt.store.alive_cells()}
                self.assertIn("sys_telemetry_cell", alive_names)
                self.assertIn("webhook_parser_cell", alive_names)

                # Tick 2 -> L2 ops_sentinel_tissue; Tick 3 -> L3 ops_response_organ
                wh_s.push("deploy", {"title": "Failed rollout", "severity": "critical", "message": "5xx"})
                rt.poll_sensors()
                stem.evolve_once()
                wh_s.push("deploy", {"title": "Failed rollout 2", "severity": "critical", "message": "5xx"})
                rt.poll_sensors()
                stem.evolve_once()
                wh_s.push("deploy", {"title": "Failed rollout 3", "severity": "critical", "message": "5xx"})
                rt.poll_sensors()
                self.assertTrue(any(o.topic == "user.alert" for o in rt.store.list_outputs()))
            finally:
                rt.close()

    def test_hourly_llm_limit_degrades_to_pure_code_evolution(self) -> None:
        cell_action = {
            "actions": [
                {
                    "op": "differentiate",
                    "tier": "cell",
                    "rationale": "处理部署推送解析",
                    "name": "gemini_deploy_guard",
                    "role": "解析部署事件",
                    "subscribes": ["env.webhook.deploy"],
                    "emits": ["cell.deploy.err"],
                    "code": (
                        "def handle(signal):\n"
                        "    return [{'topic': 'cell.deploy.err', 'payload': {'msg': str(signal['payload'])}}]\n"
                    ),
                    "smoke_tests": [
                        {
                            "signal": {
                                "id": "q1",
                                "topic": "env.webhook.deploy",
                                "source": "env:webhook",
                                "payload": {"msg": "err"},
                                "ts": 0,
                                "depth": 0,
                                "trace_id": "trq1",
                            },
                            "expect_topics": ["cell.deploy.err"],
                        }
                    ],
                }
            ]
        }
        mock = _MockGeminiServer(
            status=200,
            response_obj={
                "candidates": [{"content": {"parts": [{"text": json.dumps(cell_action)}]}}],
                "usageMetadata": {
                    "promptTokenCount": 500,
                    "candidatesTokenCount": 200,
                    "totalTokenCount": 700,
                },
            },
        )
        mock.start()
        try:
            brain = GeminiBrain(api_key="test-key", base_url=mock.base_url)
            with tempfile.TemporaryDirectory() as tmp:
                rt = CellRuntime(tmp)
                wh = WebhookSensor()
                sys_s = SystemMetricsSensor(disk_path="/", mem_warn_pct=0.0, disk_warn_pct=0.0, load_warn=0.0)
                rt.register_sensor(wh)
                rt.register_sensor(sys_s)
                stem = StemCell(rt, brain, hourly_llm_limit=1)
                try:
                    # Tick 1 uses the single allowed hourly LLM call
                    wh.push("deploy", {"msg": "v1 fail"})
                    rt.poll_sensors()
                    rep1 = stem.evolve_once()
                    self.assertFalse(rep1.degraded)
                    self.assertEqual(rep1.driver, "gemini")
                    self.assertEqual(mock.call_count, 1)

                    # Quota is now exhausted -> Tick 2 MUST NOT call Gemini and MUST degrade to pure-code evolution
                    q = stem.quota_status()
                    self.assertTrue(q["degraded"])
                    self.assertEqual(q["used_last_hour"], 1)
                    self.assertEqual(q["remaining"], 0)
                    self.assertGreater(q["reset_in_sec"], 0)

                    rep2 = stem.evolve_once()
                    self.assertTrue(rep2.degraded)
                    self.assertEqual(rep2.driver, "local-heuristic")
                    self.assertIsNone(rep2.usage)
                    self.assertEqual(mock.call_count, 1)  # Zero additional LLM calls
                    self.assertTrue(any("sys_telemetry_cell" in a for a in rep2.applied))
                    lineage = rt.store.list_lineage()
                    self.assertTrue(any("[纯代码降级进化]" in r["rationale"] for r in lineage))
                finally:
                    rt.close()
        finally:
            mock.stop()

    def test_daily_usd_budget_prorates_hourly_cap_and_degrades(self) -> None:
        cell_action = {
            "actions": [
                {
                    "op": "differentiate",
                    "tier": "cell",
                    "rationale": "处理部署事件解析",
                    "name": "gemini_budget_cell",
                    "role": "解析部署事件",
                    "subscribes": ["env.webhook.deploy"],
                    "emits": ["cell.deploy.evt"],
                    "code": "def handle(signal):\n    return [{'topic': 'cell.deploy.evt', 'payload': {'ok': True}}]\n",
                    "smoke_tests": [
                        {
                            "signal": {
                                "id": "b1",
                                "topic": "env.webhook.deploy",
                                "source": "env:webhook",
                                "payload": {},
                                "ts": 0,
                                "depth": 0,
                                "trace_id": "trb1",
                            },
                            "expect_topics": ["cell.deploy.evt"],
                        }
                    ],
                }
            ]
        }
        # 20,000 output tokens at $2.50/1M = $0.05 > $1.00 / 24 ($0.041667)
        mock = _MockGeminiServer(
            status=200,
            response_obj={
                "candidates": [{"content": {"parts": [{"text": json.dumps(cell_action)}]}}],
                "usageMetadata": {
                    "promptTokenCount": 1000,
                    "candidatesTokenCount": 20000,
                    "totalTokenCount": 21000,
                },
            },
        )
        mock.start()
        try:
            brain = GeminiBrain(api_key="test-key", base_url=mock.base_url)
            with tempfile.TemporaryDirectory() as tmp:
                rt = CellRuntime(tmp)
                wh = WebhookSensor()
                sys_s = SystemMetricsSensor(disk_path="/", mem_warn_pct=0.0, disk_warn_pct=0.0, load_warn=0.0)
                rt.register_sensor(wh)
                rt.register_sensor(sys_s)
                stem = StemCell(rt, brain, hourly_llm_limit=0, daily_usd_budget=1.0)
                try:
                    wh.push("deploy", {"msg": "boom"})
                    rt.poll_sensors()
                    rep1 = stem.evolve_once()
                    self.assertFalse(rep1.degraded)
                    self.assertEqual(mock.call_count, 1)

                    q = stem.quota_status()
                    self.assertAlmostEqual(q["hourly_usd_budget"], round(1.0 / 24.0, 6))
                    self.assertTrue(q["degraded"])
                    self.assertIn("hourly_budget", q["degrade_reasons"])
                    self.assertGreater(q["spent_last_hour_usd"], q["hourly_usd_budget"])

                    # Next evolution degrades to pure-code with zero additional LLM call
                    rep2 = stem.evolve_once()
                    self.assertTrue(rep2.degraded)
                    self.assertEqual(rep2.driver, "local-heuristic")
                    self.assertEqual(mock.call_count, 1)
                finally:
                    rt.close()
        finally:
            mock.stop()

    def test_gemini_free_provider_quota_status(self) -> None:
        # Test FreeLLM (openai-compat with freellm URL) - should never degrade
        mock = _MockGeminiServer(status=200, response_obj={
            "choices": [{"message": {"content": json.dumps({"actions": []})}}]
        })
        mock.start()
        try:
            import os
            os.environ["OPENAI_BASE_URL"] = f"{mock.base_url}/v1"
            os.environ["OPENAI_API_KEY"] = "test-key"
            os.environ["SMART_CELL_FREE_PROVIDER"] = "true"

            brain = build_brain("openai-compat", "gemini-2.5-flash")
            stem = StemCell(
                CellRuntime(tempfile.mkdtemp()),
                brain,
                hourly_llm_limit=0,  # No LLM limit
                daily_usd_budget=0.0,  # No budget
            )

            # Check quota status - should not be degraded
            q = stem.quota_status()
            self.assertFalse(q["degraded"], "FreeLLM should never degrade quota")
            self.assertTrue(q["free_provider"], "Should detect FreeLLM as free provider")
            self.assertEqual(q["primary_driver"], "openai-compat")
            self.assertEqual(q["active_driver"], "openai-compat")

            # Should allow LLM calls
            stem.evolve_once(force=True)
            self.assertEqual(mock.call_count, 1)

        finally:
            mock.stop()
            if "OPENAI_BASE_URL" in os.environ:
                del os.environ["OPENAI_BASE_URL"]
            if "OPENAI_API_KEY" in os.environ:
                del os.environ["OPENAI_API_KEY"]
            if "SMART_CELL_FREE_PROVIDER" in os.environ:
                del os.environ["SMART_CELL_FREE_PROVIDER"]

if __name__ == "__main__":
    unittest.main()
