from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from smart_cell.demo_env import LocalRSSServer
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.sensors import BaseSensor, SystemMetricsSensor, WebhookSensor
from smart_cell.stem import StemCell
from smart_cell.types import CellRecord, CellStatus, CellTier, Signal
from smart_cell.web import ColonyController, build_lifecycle_stats, create_web_server


class WebDashboardTests(unittest.TestCase):
    def _req(self, base: str, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict | str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode("utf-8")
            ct = resp.headers.get("Content-Type", "")
            if "application/json" in ct:
                return resp.status, json.loads(raw)
            return resp.status, raw

    def test_dashboard_api_webhook_evolve_code_feedback_and_sse(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            wh = WebhookSensor()
            rt.register_sensor(wh)
            rt.register_sensor(SystemMetricsSensor())
            stem = StemCell(rt, LocalHeuristicBrain())
            ctrl = ColonyController(rt, stem, webhook_sensor=wh, auto_start=False)
            server = create_web_server(ctrl, host="127.0.0.1", port=0)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                # 1. HTML dashboard serves cleanly
                st, html = self._req(base, "/")
                self.assertEqual(st, 200)
                self.assertIn("smart-cell", html)
                self.assertIn("topoSvg", html)
                self.assertIn("实时细胞菌落观测台", html)
                self.assertIn("toggleLang()", html)

                # 2. Full 3-tier emergence via webhooks: L1 cell -> L2 tissue -> L3 organ
                self._req(base, "/api/webhook/deploy", method="POST", body={"title": "Canary 5xx", "severity": "critical", "message": "rollback"})
                st, ev1 = self._req(base, "/api/evolve", method="POST", body={})
                self.assertEqual(st, 200)
                self.assertTrue(any("webhook_parser_cell" in a for a in ev1["applied"]))

                # Wave 2 -> L1 cell emits cell.webhook.parsed -> L2 ops_sentinel_tissue differentiates
                self._req(base, "/api/webhook/deploy", method="POST", body={"title": "Checkout down", "severity": "critical", "message": "timeout"})
                st, ev2 = self._req(base, "/api/evolve", method="POST", body={})
                self.assertTrue(any("ops_sentinel_tissue" in a for a in ev2["applied"]))

                # Wave 3 -> L2 tissue emits tissue.ops.incident -> L3 ops_response_organ differentiates
                self._req(base, "/api/webhook/deploy", method="POST", body={"title": "Checkout down 2", "severity": "critical", "message": "timeout"})
                st, ev3 = self._req(base, "/api/evolve", method="POST", body={})
                self.assertTrue(any("ops_response_organ" in a for a in ev3["applied"]))

                # Wave 4 -> full L1 -> L2 -> L3 -> user_effector pipeline produces user outputs
                self._req(base, "/api/webhook/deploy", method="POST", body={"title": "Prod outage", "severity": "critical", "message": "p0"})
                st, state = self._req(base, "/api/state")
                self.assertEqual(st, 200)
                self.assertTrue(len(state["outputs"]) >= 1)
                self.assertTrue(len(state["topology"]["edges"]) >= 3)
                self.assertIn("usage", state)
                self.assertIn("capabilities", state)
                caps = state["capabilities"]
                self.assertEqual(caps["latest_evolved"]["name"], "ops_response_organ")
                self.assertEqual(caps["latest_evolved"]["tier"], "organ")

                # 4. Inspect generated Python code & L1->L2->L3 causal audit
                l1_cell = next(c for c in state["cells"] if c["name"] == "webhook_parser_cell")
                organ_cell = next(c for c in state["cells"] if c["name"] == "ops_response_organ")
                st, code_info = self._req(base, f"/api/cell/{organ_cell['cell_id']}/code")
                self.assertEqual(st, 200)
                self.assertIn("def handle(signal):", code_info["code"])
                self.assertEqual(code_info["tier"], "organ")

                # 5. Submit feedback via API -> backpropagates across organ + tissue + L1 cell
                out_id = state["outputs"][0]["output_id"]
                st, fb_res = self._req(
                    base,
                    "/api/feedback",
                    method="POST",
                    body={"output_id": out_id, "score": 1, "note": "good alert"},
                )
                self.assertEqual(st, 200)
                self.assertTrue(fb_res["ok"])
                self.assertIn(l1_cell["cell_id"], fb_res["affected"])
                self.assertIn(organ_cell["cell_id"], fb_res["affected"])

                # 5b. Inspect per-cell audit on L3 organ
                st, audit = self._req(base, f"/api/cell/{organ_cell['cell_id']}/audit")
                self.assertEqual(st, 200)
                self.assertEqual(audit["summary"]["input_count"], 1)
                self.assertIn("seed_user_effector", audit["summary"]["downstream_cells"])
                self.assertEqual(audit["executions"][0]["action_kind"], "emit_user")
                self.assertEqual(audit["executions"][0]["input"]["topic"], "tissue.ops.incident")

                # 5c. Dynamic Information Sources CRUD API + scheme guard
                rss_srv = LocalRSSServer()
                rss_srv.start()
                try:
                    st, added = self._req(
                        base,
                        "/api/sources",
                        method="POST",
                        body={"kind": "rss", "name": "Test AI Feed", "target": rss_srv.url},
                    )
                    self.assertEqual(st, 200)
                    self.assertEqual(added["initial_emitted"], 2)
                    sid = added["source_id"]

                    st, src_list = self._req(base, "/api/sources")
                    self.assertEqual(len(src_list["sources"]), 1)

                    # Block unsafe file:// scheme
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        self._req(base, "/api/sources", method="POST", body={"kind": "rss", "name": "bad", "target": "file:///etc/passwd"})
                    self.assertEqual(ctx.exception.code, 400)

                    st, tog = self._req(base, f"/api/sources/{sid}/toggle", method="POST", body={"enabled": False})
                    self.assertTrue(tog["ok"])
                    self.assertFalse(tog["enabled"])

                    st, deleted = self._req(base, f"/api/sources/{sid}", method="DELETE")
                    self.assertTrue(deleted["ok"])
                finally:
                    rss_srv.stop()

                # 6. Control pause/resume & live $1/24h budget update
                st, ctrl_res = self._req(
                    base,
                    "/api/control",
                    method="POST",
                    body={"running": True, "hourly_llm_limit": 5, "daily_usd_budget": 1.0},
                )
                self.assertEqual(st, 200)
                self.assertTrue(ctrl_res["running"])
                self.assertEqual(ctrl_res["hourly_llm_limit"], 5)
                self.assertAlmostEqual(ctrl_res["daily_usd_budget"], 1.0)
                self.assertAlmostEqual(ctrl_res["quota"]["hourly_usd_budget"], round(1.0 / 24.0, 6))

                # 7. SSE stream delivers initial state frame
                with urllib.request.urlopen(f"{base}/api/events", timeout=5.0) as resp:
                    line1 = resp.readline().decode("utf-8").strip()
                    line2 = resp.readline().decode("utf-8").strip()
                    self.assertEqual(line1, "event: state")
                    self.assertTrue(line2.startswith("data: {"))

                # 8. Lifecycle & biological age payload present in /api/state
                st, state_lc = self._req(base, "/api/state")
                self.assertEqual(st, 200)
                lc = state_lc["lifecycle"]
                self.assertIn("growth", lc)
                self.assertIn("totals", lc)
                self.assertIn("species", lc)
                self.assertGreaterEqual(lc["growth"]["completed_years"], 1)
                self.assertGreater(lc["growth"]["seconds_per_human_year"], 0)
                self.assertGreaterEqual(lc["totals"]["total_generations"], 1)
            finally:
                ctrl.stop()
                server.shutdown()
                server.server_close()
                rt.close()

    def test_lifecycle_demographics_and_biological_age_equivalence(self) -> None:
        base_ts = 1_700_000_000.0
        seed = CellRecord(
            cell_id="seed_user_effector",
            name="user_effector",
            role="seed",
            kind="seed",
            tier=CellTier.SEED.value,
            subscribes=["user.digest"],
            emits=[],
            capabilities=[],
            generation=0,
            immortal=True,
            created_at=base_ts,
            updated_at=base_ts,
        )

        # Embryo state (no differentiated cells yet)
        empty = build_lifecycle_stats([seed], [], now=base_ts + 120.0)
        self.assertEqual(empty["growth"]["current_age_years"], 0.0)
        self.assertEqual(empty["growth"]["life_stage"], "embryo")
        self.assertIsNone(empty["growth"]["seconds_per_human_year"])
        self.assertEqual(empty["totals"]["total_differentiated"], 0)

        # Multi-generation colony:
        # 1) L1 rss_cleaner (G1 -> apoptosed, G2 clone -> alive) => 1 major upgrade (clone deduplicated!)
        # 2) L2 rss_tissue (G1 -> alive) => +1 major upgrade (tier_leap_tissue)
        # 3) L3 rss_organ (G1 -> alive, with persistent state_bytes=512) => +1 (tier_leap_organ) +1 (stateful_memory)
        # Total major upgrades = 4 => 4 completed years over 3600s => 900s (15m) per human year!
        c1 = CellRecord(
            cell_id="cell_rss_1",
            name="rss_cleaner",
            role="clean rss",
            kind="differentiated",
            tier=CellTier.CELL.value,
            subscribes=["env.rss.item"],
            emits=["cell.rss.clean"],
            capabilities=[],
            parent_id="stem",
            generation=1,
            status=CellStatus.APOPTOSED.value,
            created_at=base_ts,
            updated_at=base_ts + 300.0,
        )
        c2 = CellRecord(
            cell_id="cell_rss_2",
            name="rss_cleaner",
            role="clean rss",
            kind="differentiated",
            tier=CellTier.CELL.value,
            subscribes=["env.rss.item"],
            emits=["cell.rss.clean"],
            capabilities=[],
            parent_id="cell_rss_1",
            generation=2,
            status=CellStatus.ALIVE.value,
            invocations=10,
            error_count=0,
            created_at=base_ts + 600.0,
            updated_at=base_ts + 600.0,
        )
        t1 = CellRecord(
            cell_id="tissue_rss_1",
            name="rss_synth",
            role="synth",
            kind="differentiated",
            tier=CellTier.TISSUE.value,
            subscribes=["cell.rss.clean"],
            emits=["tissue.rss.brief"],
            capabilities=[],
            parent_id="stem",
            generation=1,
            status=CellStatus.ALIVE.value,
            created_at=base_ts + 1200.0,
            updated_at=base_ts + 1200.0,
        )
        o1 = CellRecord(
            cell_id="organ_rss_1",
            name="rss_publisher",
            role="publish",
            kind="differentiated",
            tier=CellTier.ORGAN.value,
            subscribes=["tissue.rss.brief"],
            emits=["user.digest"],
            capabilities=[],
            parent_id="stem",
            generation=1,
            status=CellStatus.ALIVE.value,
            state_bytes=512,
            created_at=base_ts + 2400.0,
            updated_at=base_ts + 2500.0,
        )
        res = build_lifecycle_stats(
            [seed, c1, c2, t1, o1], [], now=base_ts + 3600.0
        )

        # Age & human-year equivalence
        g = res["growth"]
        self.assertEqual(g["completed_years"], 4)
        self.assertAlmostEqual(g["seconds_per_human_year"], 900.0)
        self.assertGreater(g["current_age_years"], 4.0)
        self.assertEqual(g["life_stage"], "early_childhood")
        self.assertGreater(g["time_acceleration"], 30000.0)

        # Colony totals
        tot = res["totals"]
        self.assertEqual(tot["species_count"], 3)
        self.assertEqual(tot["total_differentiated"], 4)
        self.assertEqual(tot["total_cells_all"], 5)
        self.assertEqual(tot["alive_cells"], 3)
        self.assertEqual(tot["apoptosed_cells"], 1)
        self.assertEqual(tot["total_generations"], 4)  # G2 + G1 + G1
        self.assertEqual(tot["max_generation_depth"], 2)
        self.assertAlmostEqual(tot["overall_culling_rate"], 0.25)
        self.assertAlmostEqual(tot["overall_adaptation_rate"], 0.75)
        self.assertAlmostEqual(tot["overall_repro_per_hour"], 4.0)

        # Per-species metrics for rss_cleaner
        sp_map = {s["name"]: s for s in res["species"]}
        rss = sp_map["rss_cleaner"]
        self.assertEqual(rss["max_generation"], 2)
        self.assertEqual(rss["total_cells"], 2)
        self.assertAlmostEqual(rss["culling_rate"], 0.5)
        self.assertAlmostEqual(rss["adaptation_rate"], 0.5)
        self.assertAlmostEqual(rss["avg_interval_s"], 600.0)
        self.assertAlmostEqual(rss["repro_per_hour"], 2.0)

    def test_control_budget_and_turbo_settings_persist_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # First lifecycle: change budget/quota/turbo settings via controller
            rt1 = CellRuntime(tmp)
            stem1 = StemCell(rt1, LocalHeuristicBrain(), daily_usd_budget=1.0)
            ctrl1 = ColonyController(rt1, stem1, auto_start=False)
            ctrl1.set_control(
                daily_usd_budget=3.6,
                hourly_llm_limit=24,
                pure_code_turbo=False,
                cpu_budget_pct=30,
            )
            rt1.close()

            # Second lifecycle (simulated container restart with default env values)
            rt2 = CellRuntime(tmp)
            try:
                stem2 = StemCell(
                    rt2,
                    LocalHeuristicBrain(),
                    daily_usd_budget=1.0,
                    hourly_llm_limit=0,
                    pure_code_turbo=True,
                    cpu_budget_pct=50,
                )
                ctrl2 = ColonyController(rt2, stem2, auto_start=False)
                st = ctrl2.get_state()
                self.assertAlmostEqual(stem2.daily_usd_budget, 3.6)
                self.assertAlmostEqual(st["quota"]["hourly_usd_budget"], round(3.6 / 24.0, 6))
                self.assertEqual(stem2.hourly_llm_limit, 24)
                self.assertFalse(stem2.pure_code_turbo)
                self.assertEqual(stem2.turbo.cpu_budget_pct, 30)
            finally:
                rt2.close()

    def test_push_webhook_isolates_unrelated_sensors(self) -> None:
        class NoisySensor(BaseSensor):
            def __init__(self) -> None:
                self.sensor_id = "env:noisy_metrics"
                self.poll_calls = 0

            def poll(self) -> list[Signal]:
                self.poll_calls += 1
                return [
                    Signal(
                        topic="env.sys.metrics",
                        source=self.sensor_id,
                        payload={"pressure_flags": ["high_load"], "load_1m": 9.5},
                    )
                ]

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            wh = WebhookSensor()
            noisy = NoisySensor()
            rt.register_sensor(wh)
            rt.register_sensor(noisy)
            stem = StemCell(rt, LocalHeuristicBrain())
            ctrl = ColonyController(rt, stem, webhook_sensor=wh, auto_start=False)
            try:
                res = ctrl.push_webhook("deploy", {"title": "Canary", "severity": "critical"})
                self.assertEqual(res["topic"], "env.webhook.deploy")
                self.assertEqual(noisy.poll_calls, 0)
                recent_topics = [s["topic"] for s in rt.store.recent_signals(limit=10)]
                self.assertIn("env.webhook.deploy", recent_topics)
                self.assertNotIn("env.sys.metrics", recent_topics)
            finally:
                ctrl.stop()
                rt.close()

    def test_lazy_sse_broadcast_skips_state_build_without_subscribers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            wh = WebhookSensor()
            rt.register_sensor(wh)
            stem = StemCell(rt, LocalHeuristicBrain())
            ctrl = ColonyController(rt, stem, webhook_sensor=wh, auto_start=False)
            try:
                calls = 0
                orig_get_state = ctrl.get_state

                def counted_get_state() -> dict:
                    nonlocal calls
                    calls += 1
                    return orig_get_state()

                ctrl.get_state = counted_get_state  # type: ignore[method-assign]

                # Without SSE subscribers, mutating endpoints must not compute full get_state()
                ctrl.push_webhook("ping", {"title": "hi"})
                ctrl.trigger_poll(auto_evolve=False)
                ctrl.set_control(hourly_llm_limit=7)
                self.assertEqual(calls, 0)

                # Once an SSE subscriber attaches, mutations compute and broadcast state
                q = ctrl.subscribe_sse()
                try:
                    ctrl.push_webhook("ping2", {"title": "hello"})
                    self.assertEqual(calls, 1)
                    frame = q.get_nowait()
                    self.assertTrue(frame.startswith("event: state\ndata: {"))
                finally:
                    ctrl.unsubscribe_sse(q)
            finally:
                ctrl.stop()
                rt.close()

    def test_state_endpoint_supports_gzip_compression(self) -> None:
        import gzip as _gzip

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            stem = StemCell(rt, LocalHeuristicBrain(), goal="test gzip")
            ctrl = ColonyController(rt, stem, auto_start=False)
            srv = create_web_server(ctrl, host="127.0.0.1", port=0)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                port = srv.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/state",
                    headers={"Accept-Encoding": "gzip"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
                    raw = _gzip.decompress(resp.read())
                    data = json.loads(raw.decode("utf-8"))
                    self.assertIn("organisms", data)
                    self.assertIn("codex", data)
            finally:
                srv.shutdown()
                srv.server_close()
                ctrl.stop()
                rt.close()


if __name__ == "__main__":
    unittest.main()
