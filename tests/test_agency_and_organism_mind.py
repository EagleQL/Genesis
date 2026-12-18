from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from smart_cell.agency import (
    OrganismAgency,
    build_organism_mind,
    morphology_for_age,
)
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell
from smart_cell.store import StateStore
from smart_cell.types import UserOutput
from smart_cell.web import ColonyController, create_web_server


class TestAgencyAndOrganismMind(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runtime = CellRuntime(self.root)
        self.store = self.runtime.store
        self.posted: list[tuple[str, dict]] = []

        def fake_post(url: str, payload: dict) -> tuple[int, str]:
            self.posted.append((url, payload))
            return 200, '{"ok":true}'

        self.agency = OrganismAgency(
            self.runtime,
            workspace_dir=self.root / "organism_workspace",
            enabled=True,
            auto_act_cooldown_sec=0.0,
            auto_request_cooldown_sec=0.0,
            http_post_fn=fake_post,
        )

    def tearDown(self) -> None:
        self.runtime.close()
        self.tmp.cleanup()

    def test_bounded_default_writes_and_path_traversal_guard(self) -> None:
        # Default low-risk writes succeed inside organism_workspace
        r1 = self.agency.execute_action(action_type="write_note", age_years=15.0, force=True)
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["target"].startswith("notes/"))

        r2 = self.agency.execute_action(action_type="write_artifact", age_years=15.0, force=True)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["target"], "artifacts/intel_index.json")

        r3 = self.agency.execute_action(action_type="write_journal", age_years=15.0, force=True)
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["target"], "journal/organism_journal.md")

        # Written files are listable and readable
        files = self.agency.list_workspace_files()
        paths = {f["path"] for f in files}
        self.assertIn("artifacts/intel_index.json", paths)
        self.assertIn("journal/organism_journal.md", paths)
        doc = self.agency.read_workspace_file("artifacts/intel_index.json")
        self.assertIsNotNone(doc)
        parsed = json.loads(doc["content"])
        self.assertEqual(parsed["morphology"], "segmented_annelid")

        # Active inference feedback signal was emitted
        sigs = self.store.recent_signals(limit=10)
        self.assertTrue(any(s["topic"] == "env.action.outcome" for s in sigs))

        # Path traversal and disallowed dirs/extensions are rejected
        with self.assertRaises(ValueError):
            self.agency.resolve_safe_path("notes", "../escape.md")
        with self.assertRaises(ValueError):
            self.agency.resolve_safe_path("etc", "passwd.txt")
        with self.assertRaises(ValueError):
            self.agency.resolve_safe_path("notes", "evil.sh")
        with self.assertRaises(ValueError):
            self.agency.read_workspace_file("../state.db")

    def test_higher_permission_blocked_then_approved_and_revoked_with_persistence(self) -> None:
        # Attempting ungranted webhook_post is blocked and auto-creates a pending request
        blocked = self.agency.execute_action(
            action_type="webhook_post", age_years=22.0, force=True
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["error"], "permission_required")
        req = blocked["permission_request"]
        self.assertIsNotNone(req)
        self.assertEqual(req["permission_key"], "external_webhook_post")
        self.assertEqual(req["status"], "pending")

        # SSRF guard blocks loopback URL on approval
        with self.assertRaises(ValueError):
            self.agency.decide_request(
                req["id"],
                approve=True,
                scope_override={"webhook_url": "http://127.0.0.1:9999/hook"},
            )
        self.assertFalse(self.agency.has_permission("external_webhook_post"))

        # Approving with a valid public HTTPS URL activates permission and executes POST
        approved = self.agency.decide_request(
            req["id"],
            approve=True,
            note="批准测试",
            scope_override={"webhook_url": "https://example.com/smart-cell-hook"},
        )
        self.assertEqual(approved["status"], "approved")
        self.assertTrue(self.agency.has_permission("external_webhook_post"))

        sent = self.agency.execute_action(
            action_type="webhook_post", age_years=22.0, force=True
        )
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["http_status"], 200)
        self.assertEqual(len(self.posted), 1)
        self.assertEqual(self.posted[0][0], "https://example.com/smart-cell-hook")

        # Persistence across restart: fresh OrganismAgency reads saved grant from SQLite
        restarted = OrganismAgency(
            self.runtime, workspace_dir=self.root / "organism_workspace"
        )
        self.assertTrue(restarted.has_permission("external_webhook_post"))
        self.assertEqual(
            restarted.get_scope("external_webhook_post").get("webhook_url"),
            "https://example.com/smart-cell-hook",
        )

        # Revocation immediately re-locks permission
        restarted.revoke_permission("external_webhook_post", note="撤回测试")
        self.assertFalse(restarted.has_permission("external_webhook_post"))

    def test_morphology_stages_and_live_organism_mind(self) -> None:
        self.assertEqual(morphology_for_age(0.2).code, "proto_cell")
        self.assertEqual(morphology_for_age(2.5).code, "ciliate_amoeba")
        self.assertEqual(morphology_for_age(8.0).code, "medusa_cnidarian")
        self.assertEqual(morphology_for_age(14.0).code, "segmented_annelid")
        self.assertEqual(morphology_for_age(24.0).code, "cephalopod_mind")
        self.assertEqual(morphology_for_age(42.0).code, "neural_chordate")
        # Open-ended unbounded evolution beyond L5 (L6 -> L7 -> L8 -> L9 -> L10 -> ...)
        self.assertEqual(morphology_for_age(75.0).code, "cortical_leviathan")
        self.assertEqual(morphology_for_age(145.0).code, "symbiotic_superorganism")
        self.assertEqual(morphology_for_age(280.0).code, "photonic_noosphere")
        l9 = morphology_for_age(520.0)
        l10 = morphology_for_age(1100.0)
        self.assertEqual(l9.level, 9)
        self.assertEqual(l10.level, 10)
        self.assertIn("超维光纪元体", l9.name_zh)
        # Higher-stage organisms evolve at strictly lower frequency (longer gestation cooldown)
        from smart_cell.agency import evolution_cadence_for_level
        self.assertLess(evolution_cadence_for_level(0)["cooldown_sec"], evolution_cadence_for_level(3)["cooldown_sec"])
        self.assertLess(evolution_cadence_for_level(3)["cooldown_sec"], evolution_cadence_for_level(5)["cooldown_sec"])
        self.assertLess(evolution_cadence_for_level(5)["cooldown_sec"], evolution_cadence_for_level(7)["cooldown_sec"])
        self.assertLess(evolution_cadence_for_level(7)["cooldown_sec"], evolution_cadence_for_level(9)["cooldown_sec"])
        # Non-linear branching clades: at the exact same age (L5), every species follows its OWN morphology & body archetype!
        clades = ("prime_generalist", "ai_scholar", "cyber_sentinel", "code_symbiote", "neural_weaver", "frontier_nomad")
        l5_codes = {morphology_for_age(42.0, species_code=c).code for c in clades}
        l5_archs = {morphology_for_age(42.0, species_code=c).body_archetype for c in clades}
        self.assertEqual(len(l5_codes), 6)
        self.assertEqual(len(l5_archs), 6)
        self.assertEqual(morphology_for_age(42.0, species_code="code_symbiote").name_zh, "翡翠根翼世界树体")
        self.assertEqual(morphology_for_age(42.0, species_code="cyber_sentinel").name_zh, "钛骨棘翼堡垒兽")
        self.assertEqual(morphology_for_age(42.0, species_code="ai_scholar").name_zh, "全息晶翼先知体")

        # Pending permission shifts organism attention to human_portal
        self.agency.evaluate_permission_needs(age_years=35.0, force=True)
        mind_req = build_organism_mind(
            age_years=35.0,
            cells=[{"status": "alive", "tier": "cell", "energy": 9.0}],
            evolving=False,
            turbo_active=True,
            foraging_state={"recent_events": [], "cell_drives": []},
            exploration_state={"recent_explorations": []},
            agency_state=self.agency.snapshot(age_years=35.0),
            recent_signals=[],
            recent_outputs=[],
        )
        self.assertEqual(mind_req["morphology"]["code"], "neural_chordate")
        self.assertEqual(mind_req["action"]["code"], "requesting_human")
        self.assertEqual(mind_req["environment"]["zone_id"], "human_portal")
        self.assertTrue(mind_req["thought"]["zh"])

        # Recent write shifts organism to workspace_reef
        self.agency.execute_action(action_type="write_note", age_years=35.0, force=True)
        mind_write = build_organism_mind(
            age_years=35.0,
            cells=[{"status": "alive", "tier": "organ", "energy": 11.0}],
            evolving=False,
            turbo_active=False,
            foraging_state={"recent_events": [], "cell_drives": []},
            exploration_state={"recent_explorations": []},
            agency_state=self.agency.snapshot(age_years=35.0),
            recent_signals=[],
            recent_outputs=[],
        )
        self.assertEqual(mind_write["action"]["code"], "writing_secrete")
        self.assertEqual(mind_write["environment"]["zone_id"], "workspace_reef")
        self.assertEqual(mind_write["vital_state"]["code"], "affecting_env")
        self.assertEqual(len(mind_write["ethogram_catalog"]), 9)
        self.assertTrue(len(mind_write["interactions"]) >= 1)

        # Paused colony -> sleeping state
        mind_sleep = build_organism_mind(
            age_years=35.0,
            cells=[{"status": "alive", "tier": "cell", "energy": 6.0}],
            evolving=False,
            turbo_active=False,
            foraging_state={"recent_events": [], "cell_drives": []},
            exploration_state={"recent_explorations": []},
            agency_state=self.agency.snapshot(age_years=35.0),
            recent_signals=[],
            recent_outputs=[],
            running=False,
        )
        self.assertEqual(mind_sleep["vital_state"]["code"], "sleeping")
        self.assertIn("sleeping", mind_sleep["active_behaviors"])

        # Recent positive human feedback -> excited state
        mind_excited = build_organism_mind(
            age_years=35.0,
            cells=[{"status": "alive", "tier": "cell", "energy": 12.0}],
            evolving=False,
            turbo_active=False,
            foraging_state={"recent_events": [], "cell_drives": []},
            exploration_state={"recent_explorations": []},
            agency_state=self.agency.snapshot(age_years=35.0),
            recent_signals=[],
            recent_outputs=[],
            running=True,
            recent_feedback=[{"score": 1, "note": "great", "ts": time.time()}],
        )
        self.assertEqual(mind_excited["vital_state"]["code"], "excited")
        self.assertGreaterEqual(mind_excited["vital_state"]["arousal_pct"], 90)

        # Evolving -> thinking state
        mind_think = build_organism_mind(
            age_years=35.0,
            cells=[{"status": "alive", "tier": "cell", "energy": 10.0}],
            evolving=True,
            turbo_active=False,
            foraging_state={"recent_events": [], "cell_drives": []},
            exploration_state={"recent_explorations": []},
            agency_state=self.agency.snapshot(age_years=35.0),
            recent_signals=[],
            recent_outputs=[],
            running=True,
        )
        self.assertEqual(mind_think["vital_state"]["code"], "thinking")

    def test_web_agency_endpoints_end_to_end(self) -> None:
        stem = StemCell(self.runtime, LocalHeuristicBrain(), goal="test")
        ctrl = ColonyController(self.runtime, stem, auto_start=False)
        server = create_web_server(ctrl, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            def _post(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    return json.loads(r.read().decode("utf-8"))

            def _get(path: str) -> dict:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                    return json.loads(r.read().decode("utf-8"))

            # Execute bounded write via HTTP
            act = _post("/api/agency/act", {"action_type": "write_note", "force": True})
            self.assertTrue(act["ok"])
            fdoc = _get(f"/api/agency/file?path={act['target']}")
            self.assertIn("Smart-Cell", fdoc["content"])

            # Propose & approve workspace_script_draft via HTTP
            prop = _post("/api/agency/propose", {"target_key": "workspace_script_draft", "force": True})
            req_id = prop["request"]["id"]
            dec = _post(f"/api/agency/request/{req_id}/decide", {"approve": True, "note": "ok"})
            self.assertEqual(dec["request"]["status"], "approved")

            # Now script_draft succeeds!
            draft = _post("/api/agency/act", {"action_type": "script_draft", "force": True})
            self.assertTrue(draft["ok"])
            self.assertTrue(draft["target"].startswith("scripts/"))

            # /api/state contains both agency and organism mind payload
            st = _get("/api/state")
            self.assertIn("agency", st)
            self.assertIn("organism", st)
            self.assertIn("morphology", st["organism"])
            self.assertIn("environment", st["organism"])
            self.assertIn("thought", st["organism"])
            # Test /configure endpoint with doc_url + custom payload_template
            cfg = _post(
                "/api/agency/permission/external_webhook_post/configure",
                {
                    "scope": {
                        "webhook_url": "https://example.com/hook",
                        "doc_url": "https://example.com/openapi.json",
                        "payload_template": {"event": "{{event_type}}", "msg": "{{summary}}"},
                    }
                },
            )
            self.assertTrue(cfg["ok"])
            self.assertEqual(cfg["grant"]["scope"]["doc_url"], "https://example.com/openapi.json")
            self.assertEqual(cfg["grant"]["scope"]["payload_template"]["event"], "{{event_type}}")
        finally:
            server.shutdown()
            server.server_close()

    def test_api_doc_learning_openapi_and_template_rendering_and_400_body(self) -> None:
        openapi_spec = {
            "openapi": "3.0.0",
            "paths": {
                "/api/tracker/lifeform/webhook": {
                    "post": {
                        "summary": "Receive lifeform telemetry",
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["event_type", "lifeform_name", "message"],
                                        "properties": {
                                            "event_type": {"type": "string"},
                                            "lifeform_name": {"type": "string"},
                                            "message": {"type": "string"},
                                            "age": {"type": "number"},
                                        },
                                    }
                                }
                            }
                        },
                    }
                }
            },
        }
        sent_bodies: list[dict] = []

        def fake_get(url: str) -> tuple[int, str, str]:
            if url.endswith("/openapi.json"):
                return 200, "application/json", json.dumps(openapi_spec)
            return 404, "text/plain", "not found"

        def fake_post(url: str, payload: dict) -> tuple[int, str]:
            sent_bodies.append(payload)
            if "event_type" not in payload:
                return 400, '{"error":"missing required field: event_type"}'
            return 200, '{"accepted":true}'

        ag = OrganismAgency(
            self.runtime,
            workspace_dir=self.root / "ws_doc",
            enabled=True,
            auto_act_cooldown_sec=0.0,
            http_post_fn=fake_post,
            http_get_fn=fake_get,
        )
        ag.set_permission(
            "external_webhook_post",
            granted=True,
            scope={
                "webhook_url": "https://example.com/api/tracker/lifeform/webhook",
                "doc_url": "https://example.com/openapi.json",
            },
        )
        # 1) Organism learns schema directly from OpenAPI doc_url!
        learned = ag.learn_api_schema("external_webhook_post")
        self.assertTrue(learned["ok"], str(learned))
        ls = learned["learned_schema"]
        self.assertEqual(ls["format"], "openapi")
        self.assertIn("event_type", ls["payload_template"])
        self.assertIn("lifeform_name", ls["payload_template"])

        # 2) Subsequent webhook_post automatically uses the learned schema and succeeds (HTTP 200)!
        res = ag.execute_action(action_type="webhook_post", age_years=12.5, force=True)
        self.assertTrue(res["ok"], str(res))
        self.assertEqual(res["http_status"], 200)
        self.assertEqual(len(sent_bodies), 1)
        self.assertEqual(sent_bodies[0]["event_type"], "organism_update")
        self.assertEqual(sent_bodies[0]["age"], 12.5)

        # 3) If server returns 400, exact error response body is captured in outcome & summary
        ag.update_permission_scope("external_webhook_post", {"payload_template": {"wrong": "field"}})
        res_bad = ag.execute_action(action_type="webhook_post", age_years=12.5, force=True)
        self.assertFalse(res_bad["ok"])
        self.assertEqual(res_bad["http_status"], 400)
        self.assertIn("missing required field: event_type", res_bad["response_body"])

        # 4) Autonomous 4xx self-healing: clear custom template, receive 400, reflect with Exocortex & succeed (200)!
        ag.update_permission_scope(
            "external_webhook_post",
            {"payload_template": None, "learned_schema": {"fields": ["bad"], "payload_template": {"bad": "1"}}},
        )
        healed = ag.execute_action(
            action_type="webhook_post",
            age_years=12.5,
            force=True,
            llm_extract_fn=lambda prompt: {"event_type": "{{event_type}}", "message": "{{summary}}"},
        )
        self.assertTrue(healed["ok"], str(healed))
        self.assertTrue(healed["self_healed"])
        self.assertEqual(healed["http_status"], 200)

    def test_webhook_push_mute_toggle_archives_outputs_locally_and_resumes(self) -> None:
        self.agency.set_permission(
            "external_webhook_post",
            granted=True,
            scope={"webhook_url": "https://example.com/webhook"},
        )
        self.store.record_output(
            UserOutput(
                output_id="out_mute_1",
                trace_id="tr_mute_1",
                source_cell="cell_demo",
                topic="user.digest",
                title="AI Kernel Breakthrough",
                body="Detailed summary worth archiving when webhook push is muted.",
                severity="info",
                payload={},
            )
        )
        self.assertTrue(self.agency.snapshot(age_years=10.0)["webhook_push_enabled"])

        # Mute webhook push: must NOT call HTTP POST, must archive outputs locally
        self.store.set_setting("enable_webhook_push", "false")
        self.assertFalse(self.agency.snapshot(age_years=10.0)["webhook_push_enabled"])
        res_muted = self.agency.execute_action(
            action_type="webhook_post",
            age_years=10.0,
            force=True,
            custom_note="静默期产出留存测试",
        )
        self.assertTrue(res_muted["ok"])
        self.assertEqual(res_muted["status"], "blocked_by_setting")
        self.assertEqual(res_muted["target"], "logs/pending_webhooks.log")
        self.assertGreater(res_muted["bytes_written"], 0)
        self.assertEqual(self.posted, [])

        # Archived file is listed in workspace files and readable for review
        ws_paths = [f["path"] for f in self.agency.list_workspace_files(limit=30)]
        self.assertIn("logs/pending_webhooks.log", ws_paths)
        archived = self.agency.read_workspace_file("logs/pending_webhooks.log")
        self.assertIsNotNone(archived)
        assert archived is not None
        self.assertIn("静默期产出留存测试", archived["content"])
        self.assertIn("AI Kernel Breakthrough", archived["content"])

        # Re-enable webhook push: HTTP POST resumes
        self.store.set_setting("enable_webhook_push", "true")
        self.assertTrue(self.agency.snapshot(age_years=10.0)["webhook_push_enabled"])
        res_live = self.agency.execute_action(
            action_type="webhook_post",
            age_years=10.0,
            force=True,
            custom_note="恢复推送",
        )
        self.assertTrue(res_live["ok"])
        self.assertEqual(len(self.posted), 1)

    def test_webhook_test_mode_sends_distinct_test_payload_not_real_outputs(self) -> None:
        self.agency.set_permission(
            "external_webhook_post",
            granted=True,
            scope={
                "webhook_url": "https://example.com/webhook",
                "learned_schema": {
                    "format": "embedded_api_docs_json",
                    "fields": ["event_id", "title", "summary", "tags", "notify"],
                    "payload_template": {
                        "event_id": "lf-{{ts}}",
                        "title": "{{title}}",
                        "summary": "{{summary}}",
                        "tags": ["AI安全", "RCE"],
                        "notify": True,
                    },
                },
            },
        )
        self.store.record_output(
            UserOutput(
                output_id="out_real_99",
                trace_id="tr_real_99",
                source_cell="cell_demo",
                topic="user.digest",
                title="REAL ORGANISM OUTPUT TITLE",
                body="Real organism body that must not appear in manual webhook test.",
                severity="high",
                payload={},
            )
        )
        r1 = self.agency.execute_action(
            action_type="webhook_post", age_years=15.0, force=True, is_test=True
        )
        r2 = self.agency.execute_action(
            action_type="webhook_post", age_years=15.0, force=True, is_test=True
        )
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertEqual(len(self.posted), 2)
        p1 = self.posted[0][1]
        p2 = self.posted[1][1]
        self.assertIn("测试消息", p1["title"])
        self.assertNotIn("REAL ORGANISM OUTPUT TITLE", p1["title"])
        self.assertNotIn("Real organism body", p1["summary"])
        self.assertEqual(p1["tags"], ["Webhook测试", "连通性验证"])
        self.assertTrue(p1["notify"])
        # Distinct event_id & title across consecutive clicks so remote dedup won't drop test #2
        self.assertNotEqual(p1["event_id"], p2["event_id"])
        self.assertNotEqual(p1["title"], p2["title"])

    def test_direct_grant_auto_resolves_pending_requests_for_same_permission(self) -> None:
        req = self.agency.evaluate_permission_needs(
            age_years=60.0, force=True, target_key="external_api_interact"
        )
        self.assertIsNotNone(req)
        assert req is not None
        self.assertEqual(req["status"], "pending")
        self.assertEqual(
            len(self.agency.snapshot(age_years=60.0)["pending_requests"]), 1
        )

        # Direct grant from permission matrix / API must auto-close the pending request
        self.agency.set_permission(
            "external_api_interact",
            granted=True,
            scope={"endpoint_url": "https://example.com/api/interact"},
            source="human_direct",
        )
        snap = self.agency.snapshot(age_years=60.0)
        self.assertEqual(snap["pending_requests"], [])
        closed = self.store.get_permission_request(req["id"])
        self.assertIsNotNone(closed)
        assert closed is not None
        self.assertEqual(closed["status"], "approved")

    def test_per_permission_active_toggle_controls_execution_and_persists(self) -> None:
        # Default-granted local write starts active=True
        snap0 = self.agency.snapshot(age_years=15.0)
        note_perm = next(p for p in snap0["permissions"] if p["key"] == "write_knowledge_note")
        self.assertTrue(note_perm["granted"])
        self.assertTrue(note_perm["active"])
        self.assertEqual(note_perm["action_type"], "write_note")

        # Turn off write_knowledge_note without revoking its grant
        res_off = self.agency.set_permission_active("write_knowledge_note", False)
        self.assertTrue(res_off["ok"])
        self.assertFalse(res_off["active"])
        self.assertTrue(self.agency.has_permission("write_knowledge_note"))

        # Explicit execution is skipped cleanly with paused_by_switch
        act_paused = self.agency.execute_action(
            action_type="write_note", age_years=15.0, force=True
        )
        self.assertTrue(act_paused["ok"])
        self.assertEqual(act_paused["status"], "paused_by_switch")

        # Re-enabling resumes real write execution
        self.agency.set_permission_active("write_knowledge_note", True)
        act_live = self.agency.execute_action(
            action_type="write_note", age_years=15.0, force=True
        )
        self.assertTrue(act_live["ok"])
        self.assertEqual(act_live["status"], "ok")
        self.assertTrue(act_live["target"].startswith("notes/"))

        # Webhook toggle stays in sync with is_webhook_push_enabled()
        self.agency.set_permission_active("external_webhook_post", False)
        self.assertFalse(self.agency.is_webhook_push_enabled())
        self.agency.set_permission_active("external_webhook_post", True)
        self.assertTrue(self.agency.is_webhook_push_enabled())


if __name__ == "__main__":
    unittest.main()
