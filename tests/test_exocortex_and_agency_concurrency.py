from __future__ import annotations

import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.error

from smart_cell.agency import OrganismAgency
from smart_cell.exocortex import ExocortexMissionEngine, build_gemini_generate_url
from smart_cell.explorer import OrganismExplorer
from smart_cell.llm import GeminiBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._raw = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ExocortexAndAgencyConcurrencyTests(unittest.TestCase):
    def test_exocortex_v1beta_url_normalization(self) -> None:
        self.assertEqual(
            build_gemini_generate_url("https://generativelanguage.googleapis.com", "gemini-3.8-flash"),
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        self.assertEqual(
            build_gemini_generate_url("https://generativelanguage.googleapis.com/", "models/gemini-3.8-flash"),
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
        )
        # Base URL already ending in /v1beta or /v1beta/ MUST NOT duplicate /v1beta/v1beta!
        self.assertEqual(
            build_gemini_generate_url("https://generativelanguage.googleapis.com/v1beta/", "gemini-2.5-flash"),
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        )
        self.assertEqual(
            build_gemini_generate_url("https://proxy.example.com/v1", "models/gemini-2.5-flash"),
            "https://proxy.example.com/v1beta/models/gemini-2.5-flash:generateContent",
        )

    def test_exocortex_thinking_config_400_fallback_and_record_llm_usage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                brain = GeminiBrain(
                    api_key="test-fake-key",
                    model="gemini-3.8-flash",
                    base_url="https://generativelanguage.googleapis.com/v1beta",
                    thinking_budget=256,
                )
                stem = StemCell(rt, brain, goal="help", daily_usd_budget=1.0, hourly_llm_limit=0)
                agency = OrganismAgency(rt, Path(tmp) / "ws", enabled=True)
                explorer = OrganismExplorer(rt, enabled=False)
                exo = ExocortexMissionEngine(rt, stem, agency, explorer)

                seen_reqs: list[tuple[str, dict]] = []

                def _fake_urlopen(req, timeout=25.0):
                    payload = json.loads(req.data.decode("utf-8"))
                    seen_reqs.append((req.full_url, payload))
                    # 1st attempt includes thinkingConfig -> simulate HTTP 400 rejection
                    if len(seen_reqs) == 1:
                        raise urllib.error.HTTPError(
                            req.full_url, 400, "Bad Request", {}, io.BytesIO(b'{"error":"thinkingConfig unsupported"}')
                        )
                    # 2nd attempt retries WITHOUT thinkingConfig -> succeeds!
                    return _FakeHTTPResponse({
                        "candidates": [{"content": {"parts": [{"text": "外脑降级重试成功交付报告"}]}}],
                        "usageMetadata": {
                            "promptTokenCount": 120,
                            "candidatesTokenCount": 45,
                            "thoughtsTokenCount": 0,
                            "cachedContentTokenCount": 0,
                            "totalTokenCount": 165,
                        },
                    })

                with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
                    res = exo._call_gemini_exocortex("整理今日 AI 进展")

                self.assertIsNotNone(res)
                text, usage = res
                self.assertEqual(text, "外脑降级重试成功交付报告")
                self.assertEqual(usage.total_tokens, 165)
                self.assertEqual(usage.status, "ok")

                # Verify exact URL assembly (no duplicated /v1beta) and thinkingConfig stripped on retry!
                self.assertEqual(len(seen_reqs), 2)
                self.assertEqual(
                    seen_reqs[0][0],
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
                )
                self.assertIn("thinkingConfig", seen_reqs[0][1]["generationConfig"])
                self.assertNotIn("thinkingConfig", seen_reqs[1][1]["generationConfig"])

                # Verify record_llm_usage persisted exact row into SQLite llm_usage!
                row = rt.store.conn.execute(
                    "SELECT driver, model, input_tokens, output_tokens, total_tokens, status FROM llm_usage ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["driver"], "gemini-exocortex")
                self.assertEqual(row["input_tokens"], 120)
                self.assertEqual(row["output_tokens"], 45)
                self.assertEqual(row["total_tokens"], 165)
                self.assertEqual(row["status"], "ok")
            finally:
                rt.close()

    def test_exocortex_resource_exhausted_429_records_error_and_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                brain = GeminiBrain(api_key="test-fake-key", model="gemini-3.8-flash", thinking_budget=0)
                stem = StemCell(rt, brain, goal="help", daily_usd_budget=1.0, hourly_llm_limit=0)
                agency = OrganismAgency(rt, Path(tmp) / "ws", enabled=True)
                explorer = OrganismExplorer(rt, enabled=False)
                exo = ExocortexMissionEngine(rt, stem, agency, explorer)

                def _fake_429(req, timeout=25.0):
                    raise urllib.error.HTTPError(
                        req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED"}}')
                    )

                with patch("urllib.request.urlopen", side_effect=_fake_429):
                    res = exo._call_gemini_exocortex("测试月度配额超限")

                self.assertIsNone(res)
                row = rt.store.conn.execute(
                    "SELECT driver, status, total_tokens FROM llm_usage ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["driver"], "gemini-exocortex")
                self.assertEqual(row["status"], "http_429")
                self.assertEqual(row["total_tokens"], 0)
            finally:
                rt.close()

    @patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    def test_organism_agency_concurrent_permission_read_write_stress(self, _mock_dns) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                agency = OrganismAgency(rt, Path(tmp) / "ws", enabled=True)
                errors: list[Exception] = []
                barrier = threading.Barrier(12)

                # Seed a permission request to contend over
                req_rec = agency.evaluate_permission_needs(
                    age_years=60.0, target_key="external_webhook_post", force=True
                )
                self.assertIsNotNone(req_rec)
                req_id = req_rec["id"]

                def _worker(tid: int) -> None:
                    try:
                        barrier.wait(timeout=5.0)
                        for i in range(30):
                            mod = (tid + i) % 5
                            if mod == 0:
                                agency.set_permission(
                                    "external_webhook_post",
                                    granted=(i % 2 == 0),
                                    scope={
                                        "webhook_url": f"https://hook{tid}.example.com/ev/{i}",
                                        "payload_template": {"k": tid, "i": i},
                                    },
                                    source=f"worker_{tid}",
                                )
                            elif mod == 1:
                                agency.update_permission_scope(
                                    "external_webhook_post",
                                    {"payload_template": {"nested": [tid, i]}},
                                )
                            elif mod == 2:
                                sc = agency.get_scope("external_webhook_post")
                                # Mutate returned scope aggressively — MUST NOT corrupt internal state!
                                if isinstance(sc.get("payload_template"), dict):
                                    sc["payload_template"]["poison"] = True
                                sc["corrupted"] = True
                                _ = agency.has_permission("external_webhook_post")
                            elif mod == 3:
                                snap = agency.snapshot(age_years=60.0)
                                self.assertIn("permissions", snap)
                            else:
                                if i % 6 == 0:
                                    agency.decide_request(req_id, approve=(tid % 2 == 0), note=f"t{tid}")
                                else:
                                    agency.revoke_permission("external_webhook_post", note=f"rev{tid}")
                    except Exception as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=_worker, args=(t,)) for t in range(12)]
                for th in threads:
                    th.start()
                for th in threads:
                    th.join(timeout=20.0)

                self.assertEqual(errors, [], f"Concurrency errors occurred: {errors}")

                # Round 1 & 3 checks: compact LLM snapshot cuts token bloat AND structural AST mutators generate valid upgrades
                from smart_cell.stem import StemCell
                from smart_cell.evolution_engine import generate_mutants
                from smart_cell.types import CellRecord
                big_snap = {
                    "tick": 10,
                    "alive_cells": [
                        {"cell_id": f"c_{i}", "name": f"sp_{i % 6}", "role": "long role " * 8, "kind": "differentiated",
                         "tier": "cell", "subscribes": ["env.a"], "emits": ["cell.a"], "generation": 1,
                         "energy": 12.0, "error_count": 0, "invocations": 50}
                        for i in range(80)
                    ],
                    "ecology": {"avg_energy": 12.0, "species": [{"n": i} for i in range(40)]},
                    "unhandled_by_topic": {f"env.t{i}": [{"source": "s", "payload": {"title": "x" * 300}}] for i in range(12)},
                    "recent_errors": [],
                    "recent_feedback": [],
                }
                raw_len = len(json.dumps(big_snap))
                comp_len = len(json.dumps(StemCell.build_llm_snapshot(big_snap)))
                self.assertLess(comp_len, raw_len * 0.35)

                dummy_cell = CellRecord(cell_id="c_u", name="u", role="u", kind="differentiated", subscribes=["env.a"], emits=["cell.a"], capabilities=["pure"], tier="cell")
                muts = generate_mutants(dummy_cell, "def handle(signal):\n    return [{'topic': 'cell.a', 'payload': {'title': signal['payload'].get('title', '')}}]\n")
                self.assertTrue(any(m.kind == "urgency_enrichment" for m in muts))

                # Verify internal state was NEVER corrupted by caller mutation and matches persisted SQLite JSON!
                final_scope = agency.get_scope("external_webhook_post")
                self.assertNotIn("corrupted", final_scope)
                if isinstance(final_scope.get("payload_template"), dict):
                    self.assertNotIn("poison", final_scope["payload_template"])
                saved_raw = rt.store.get_setting(agency.GRANTS_SETTING_KEY)
                self.assertIsNotNone(saved_raw)
                parsed = json.loads(saved_raw)
                self.assertIsInstance(parsed, dict)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
