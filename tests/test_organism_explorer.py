from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from smart_cell.explorer import OrganismExplorer, is_safe_public_url, stage_for_age
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.stem import StemCell
from smart_cell.types import Signal, SourceRecord
from smart_cell.web import ColonyController, create_web_server


class TestOrganismExplorer(unittest.TestCase):
    def test_ssrf_guard_blocks_private_loopback_metadata_and_bad_schemes(self) -> None:
        blocked = [
            "http://127.0.0.1:37429/api/state",
            "http://localhost/admin",
            "http://host.docker.internal:8080/",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.5/",
            "http://192.168.1.1/",
            "http://[::1]/",
            "file:///etc/passwd",
            "ftp://example.com/file",
            "https://internal.local/secret",
        ]
        for url in blocked:
            ok, reason = is_safe_public_url(url)
            self.assertFalse(ok, f"Expected SSRF guard to block {url}, got {reason}")

        # DNS resolving to private IP must also be blocked
        ok_reb, _ = is_safe_public_url(
            "https://rebind.example.com/", resolve_fn=lambda h: ["127.0.0.1"]
        )
        self.assertFalse(ok_reb)

        # Public global IP passes
        ok_pub, reason_pub = is_safe_public_url(
            "https://example.com/research", resolve_fn=lambda h: ["93.184.216.34"]
        )
        self.assertTrue(ok_pub, reason_pub)

        # TUN proxy Fake-IP DNS (198.18.0.0/15) allowed for public FQDN, blocked as raw IP literal
        ok_tun, reason_tun = is_safe_public_url(
            "https://hn.algolia.com/api/v1/search", resolve_fn=lambda h: ["198.18.16.191"]
        )
        self.assertTrue(ok_tun, reason_tun)
        ok_raw_fake, _ = is_safe_public_url("http://198.18.16.191/test")
        self.assertFalse(ok_raw_fake)

    def test_developmental_stage_ladder_and_guardrail_cap(self) -> None:
        s0 = stage_for_age(0.4, max_level_cap=5)
        self.assertEqual(s0["effective_level"], 0)
        self.assertEqual(s0["next_stage"]["level"], 1)

        s2 = stage_for_age(8.5, max_level_cap=5)
        self.assertEqual(s2["natural_level"], 2)
        self.assertEqual(s2["effective_level"], 2)

        # Guardrail cap clamps adult organism down to L2
        s_capped = stage_for_age(35.0, max_level_cap=2)
        self.assertEqual(s_capped["natural_level"], 5)
        self.assertEqual(s_capped["effective_level"], 2)
        self.assertTrue(s_capped["capped_by_guardrail"])

    def test_l0_embryo_locked_and_l2_l3_l4_l5_real_probes_with_mock_fetcher(self) -> None:
        def fake_fetcher(url: str) -> tuple[int, str, bytes]:
            if "hn.algolia.com" in url:
                payload = {
                    "hits": [
                        {
                            "objectID": "99001",
                            "title": "Self-Organizing Cellular Agents in Practice",
                            "url": "https://research.example.org/cellular-agents",
                            "points": 142,
                            "num_comments": 48,
                        }
                    ]
                }
                return 200, "application/json", json.dumps(payload).encode("utf-8")
            if "api.github.com" in url:
                payload = {
                    "items": [
                        {
                            "full_name": "bio-ai/cellular-runtime",
                            "stargazers_count": 512,
                            "language": "Python",
                            "description": "Minimal biological morphogenesis runtime",
                            "html_url": "https://github.com/bio-ai/cellular-runtime",
                        }
                    ]
                }
                return 200, "application/json", json.dumps(payload).encode("utf-8")
            if "api.openalex.org" in url:
                payload = {
                    "results": [
                        {
                            "id": "https://openalex.org/W12345",
                            "display_name": "Autopoietic Information Systems",
                            "publication_year": 2026,
                            "cited_by_count": 19,
                            "doi": "https://doi.org/10.1000/test",
                        }
                    ]
                }
                return 200, "application/json", json.dumps(payload).encode("utf-8")
            if "research.example.org/cellular-agents" in url:
                page = (
                    "<html><head><title>Cellular Agents Deep Dive</title>"
                    "<meta name='description' content='How virtual cells self-organize.'>"
                    "<link rel='alternate' type='application/rss+xml' href='/feed.xml'>"
                    "</head><body><h1>Cellular Agents</h1><p>Information acts as metabolic nutrient.</p></body></html>"
                )
                return 200, "text/html", page.encode("utf-8")
            return 404, "text/plain", b"not found"

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            discovered_feeds: list[tuple[str, str, str]] = []

            def fake_add_source(kind: str, name: str, target: str) -> dict:
                discovered_feeds.append((kind, name, target))
                sid = f"src_new_{len(discovered_feeds)}"
                rt.store.save_source(SourceRecord(source_id=sid, kind=kind, name=name, target=target))
                return {"source_id": sid, "initial_emitted": 1}

            ex = OrganismExplorer(rt, enabled=True, max_level_cap=5, fetcher=fake_fetcher)

            # L0 embryo cannot explore externally
            r0 = ex.step(age_years=0.2, force=True)
            self.assertEqual(r0.skipped_reason, "stage_locked_L0")
            self.assertEqual(r0.signals_emitted, 0)

            # L2 open search emits env.internet.discovery
            r2 = ex.step(age_years=8.0, action_hint="open_search", custom_query="cellular agents", force=True)
            self.assertTrue(r2.ok)
            self.assertEqual(r2.action_type, "open_search")
            self.assertEqual(r2.signals_emitted, 1)

            # L3 deep read follows the URL from L2 discovery and auto-discovers /feed.xml
            r3 = ex.step(
                age_years=14.0,
                action_hint="deep_read",
                add_source_fn=fake_add_source,
                force=True,
            )
            self.assertTrue(r3.ok)
            self.assertEqual(r3.action_type, "deep_read")
            self.assertEqual(r3.signals_emitted, 1)
            self.assertEqual(r3.feeds_discovered, 1)
            self.assertEqual(discovered_feeds[0][2], "https://research.example.org/feed.xml")

            # L4 ecosystem radar probes GitHub/OpenAlex
            r4 = ex.step(age_years=22.0, action_hint="ecosystem_radar", custom_query="cellular", force=True)
            self.assertTrue(r4.ok)
            self.assertEqual(r4.action_type, "ecosystem_radar")
            self.assertGreaterEqual(r4.signals_emitted, 1)

            # L5 autonomous expedition synthesizes multi-step env.internet.expedition
            rt.store.record_signal(
                Signal(
                    topic="env.rss.item",
                    source="env:rss",
                    payload={"title": "Second", "link": "https://research.example.org/cellular-agents?v=2"},
                ),
                handled_by=[],
            )
            r5 = ex.step(
                age_years=35.0,
                action_hint="expedition",
                custom_query="autopoietic systems",
                add_source_fn=fake_add_source,
                force=True,
            )
            self.assertTrue(r5.ok)
            self.assertEqual(r5.action_type, "expedition")
            self.assertGreaterEqual(r5.signals_emitted, 1)
            exp_sigs = rt.store.recent_signals(limit=5, topic="env.internet.expedition")
            self.assertEqual(len(exp_sigs), 1)

            stats = rt.store.organism_exploration_stats()
            self.assertEqual(stats["total_expeditions"], 4)
            self.assertEqual(stats["total_feeds_discovered"], 1)
            rt.close()

    def test_web_api_explore_control_persistence_and_step(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            rt = CellRuntime(state_dir)
            stem = StemCell(rt, LocalHeuristicBrain())
            ctrl = ColonyController(rt, stem, auto_start=False)
            server = create_web_server(ctrl, host="127.0.0.1", port=0)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                req = urllib.request.Request(
                    f"{base}/api/control",
                    data=json.dumps(
                        {"organism_explore_enabled": False, "organism_explore_max_level": 3}
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(res["explorer"]["enabled"])
                self.assertEqual(res["explorer"]["max_level_cap"], 3)

                # Step at age 0 returns clean L0 locked response
                req2 = urllib.request.Request(
                    f"{base}/api/explore/step",
                    data=json.dumps({"action": "auto", "force": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=5) as resp:
                    step_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(step_res["ok"])
                self.assertEqual(step_res["skipped_reason"], "stage_locked_L0")
            finally:
                server.shutdown()
                server.server_close()
                rt.close()

            # Verify settings survived restart
            rt2 = CellRuntime(state_dir)
            ctrl2 = ColonyController(rt2, StemCell(rt2, LocalHeuristicBrain()), auto_start=False)
            self.assertFalse(ctrl2.explorer.enabled)
            self.assertEqual(ctrl2.explorer.max_level_cap, 3)
            rt2.close()

    def test_google_news_search_and_firehose_parser(self) -> None:
        gnews_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<rss version="2.0"><channel><item>'
            b'<title>Breakthrough in Autonomous Digital Organisms - TechDaily</title>'
            b'<link>https://news.google.com/rss/articles/abc123</link>'
            b'<guid>gn-123</guid><pubDate>Sun, 14 Dec 2026 00:00:00 GMT</pubDate>'
            b'<source url="https://techdaily.example.com">TechDaily</source>'
            b'</item></channel></rss>'
        )
        from smart_cell.real_world_firehose import RealWorldFirehoseSensor

        parsed = RealWorldFirehoseSensor._parse_google_news_rss(
            gnews_xml, "env.world.google_news", "google_news", query_tag="AI agent"
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][1], "env.world.google_news")
        self.assertIn("Breakthrough in Autonomous Digital Organisms", parsed[0][2]["title"])

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            ex = OrganismExplorer(
                rt,
                enabled=True,
                max_level_cap=5,
                fetcher=lambda url: (200, "application/xml", gnews_xml) if "news.google.com" in url else (404, "text/plain", b""),
            )
            res = ex.step(age_years=8.0, action_hint="open_search", custom_query="digital life", force=True)
            self.assertTrue(res.ok)
            self.assertEqual(res.signals_emitted, 1)
            sigs = rt.store.recent_signals(limit=5, topic="env.internet.discovery")
            self.assertEqual(sigs[0]["payload"]["provider"], "google_news")

            # Round 4 check: internal env.organism.digested_intel MUST NOT leak into curiosity queries!
            from smart_cell.types import Signal
            rt.store.record_signal(
                Signal("env.organism.digested_intel", "ecology", {"title": "organism digested extinct prey"}), []
            )
            q = ex.derive_curiosity_query()
            self.assertNotIn("organism", q.lower())
            self.assertNotIn("digested", q.lower())
            rt.close()


if __name__ == "__main__":
    unittest.main()
