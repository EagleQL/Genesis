from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from smart_cell.runtime import CellRuntime
from smart_cell.sensory_organs import AutopoieticSensorySystem
from smart_cell.speciation import SpeciationEngine
from smart_cell.types import CellTier


class TestAutopoieticSensoryOrgans(unittest.TestCase):
    def test_no_organ_no_perception_then_evolve_discover_optimize_and_atrophy(self) -> None:
        gnews_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            b'<item><title>Self-Evolved Sensory Organ News 1</title><link>https://ex.org/1</link><guid>g1</guid><source>NewsA</source></item>'
            b'<item><title>Self-Evolved Sensory Organ News 2</title><link>https://ex.org/2</link><guid>g2</guid><source>NewsB</source></item>'
            b'</channel></rss>'
        )
        cg_json = json.dumps({"bitcoin": {"usd": 98500.0, "usd_24h_change": 3.4}}).encode("utf-8")

        hn_json = json.dumps({
            "hits": [
                {"objectID": "901", "title": "Self-Evolved Sensory Organ HN 1", "points": 120, "author": "alice", "url": "https://ex.org/hn1"},
                {"objectID": "902", "title": "Self-Evolved Sensory Organ HN 2", "points": 95, "author": "bob", "url": "https://ex.org/hn2"},
            ]
        }).encode("utf-8")

        def fake_fetch(url: str) -> bytes:
            if "hn.algolia.com" in url:
                return hn_json
            if "news.google.com" in url:
                return gnews_xml
            if "coingecko" in url:
                return cg_json
            raise RuntimeError("unreachable_test_url")

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            rt.mount_differentiated_cell(
                name="seed_sensory_host",
                role="host",
                subscribes=["env.world.*"],
                emits=["cell.host.out"],
                code="def handle(s): return [{'topic':'cell.host.out','payload':{'title':'ok'}}]",
                smoke_tests=[{"signal": {"topic": "env.world.google_news", "payload": {"title": "x"}}, "expect_min_events": 1}],
                rationale="seed",
                tier=CellTier.CELL.value,
            )
            founder = [c for c in rt.store.alive_cells() if c.name == "seed_sensory_host"][0]
            spec = SpeciationEngine(rt, enabled=True, max_alive_organisms=8, cooldown_sec=0.0)
            daughter_id = spec.speciate(founder_cell_id=founder.cell_id, force=True)["organism"]["organism_id"]

            sys = AutopoieticSensorySystem(rt, enabled=True, fetcher=fake_fetch)

            # 1) Before any organism evolves sensory organs, ALL 6 modalities are blind (perceived=0)!
            st0 = sys.status()
            self.assertEqual(st0["perceived_modalities"], 0)
            self.assertEqual(st0["active_organ_count"], 0)

            # 2) Daughter evolves optic_news_eye -> ONLY optic_news_eye is perceived (market still blind!)
            ev1 = sys.evolve_sensory_organ(organism_id=daughter_id, modality="optic_news_eye", force=True)
            self.assertTrue(ev1["ok"])
            organ_id = ev1["organ"]["organ_id"]
            st1 = sys.status()
            self.assertEqual(st1["perceived_modalities"], 1)

            # Poll harvests ONLY through the evolved organ & rewards its host organism directly!
            daughter_cells_before = [c for c in rt.store.alive_cells() if c.organism_id == daughter_id and c.kind == "differentiated"]
            e_before = sum(c.energy for c in daughter_cells_before)
            sigs = sys.poll()
            self.assertEqual(len(sigs), 2)
            self.assertTrue(all(s.topic == "env.world.google_news" for s in sigs))
            self.assertEqual(sigs[0].payload["harvested_by_org"], daughter_id)
            e_after = sum(c.energy for c in rt.store.alive_cells() if c.organism_id == daughter_id and c.kind == "differentiated")
            self.assertGreater(e_after, e_before)

            # 3) Organ autonomously discovers a NEW data source of its own
            disc = sys.discover_sources_for_organ(organ_id=organ_id, allow_network=False)
            self.assertTrue(disc["ok"])
            self.assertEqual(len(disc["organ"]["discovered_sources"]), 2)

            # 4) Organ self-optimizes: prunes broken source (errors>=3), raises sensitivity/selectivity & levels up!
            org_rec = rt.store.list_sensory_organs(organism_id=daughter_id)[0]
            org_rec["discovered_sources"][1]["errors"] = 4
            rt.store.save_sensory_organ(org_rec)
            opt = sys.optimize_sensory_organ(organ_id=organ_id, force=True)
            self.assertTrue(opt["ok"])
            self.assertEqual(opt["organ"]["organ_level"], 2)
            self.assertGreater(opt["organ"]["sensitivity"], 0.45)
            self.assertEqual(len(opt["organ"]["pruned_sources"]), 1)

            # 5) If host organism goes extinct, its sensory organ atrophies & colony loses that sense!
            d_org = rt.store.get_organism(daughter_id)
            d_org.status = "extinct"
            rt.store.save_organism(d_org)
            atrophied = sys.sync_organ_liveness()
            self.assertEqual(atrophied, 1)
            self.assertEqual(sys.status()["perceived_modalities"], 0)
            rt.close()

    def test_wiki_relevance_filter_and_domain_throttle_fallback(self) -> None:
        wiki_payload = json.dumps({
            "query": {
                "recentchanges": [
                    # Irrelevant low-value trivia edit (even massive +37KB election table!) -> MUST be filtered out
                    {"rcid": 101, "title": "1902 United States House of Representatives elections", "user": "EditorA", "comment": "added AI-assisted vote table", "oldlen": 1000, "newlen": 39000},
                    # High-signal AI/science edit -> MUST pass!
                    {"rcid": 102, "title": "Autonomous AI agent architecture", "user": "EditorB", "comment": "expanded neural model benchmarks", "oldlen": 1000, "newlen": 2200},
                ]
            }
        }).encode("utf-8")
        hn_payload = json.dumps({
            "hits": [{"objectID": "777", "title": "Rust E-Graph Engine Release", "points": 210, "author": "dev", "url": "https://ex.org/egraph"}]
        }).encode("utf-8")

        def fake_fetch(url: str) -> bytes:
            if "wikipedia.org" in url:
                return wiki_payload
            if "hn.algolia.com" in url:
                return hn_payload
            raise RuntimeError(f"unexpected:{url}")

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(Path(tmp) / "state")
            try:
                sys = AutopoieticSensorySystem(rt, enabled=True, fetcher=fake_fetch)
                # 1) Wiki relevance filter drops irrelevant 1980 election, keeps AI agent article
                rows = sys._harvest_source(
                    {"organ_id": "o1"},
                    {"kind": "wiki_json", "target": "https://en.wikipedia.org/w/api.php?list=recentchanges"},
                    "env.world.knowledge",
                    max_items=5,
                )
                self.assertEqual(len(rows), 1)
                self.assertIn("Autonomous AI agent", rows[0][1]["title"])

                # 2) Domain-throttle fallback: pre-throttle news.google.com, organ with both Google + HN falls through to HN!
                ev = sys.evolve_sensory_organ(organism_id="org_prime", modality="optic_news_eye", force=True)
                self.assertTrue(ev["ok"])
                organ = ev["organ"]
                organ["discovered_sources"] = [
                    {"name": "GNews", "kind": "rss", "target": "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY", "yield": 0, "errors": 0},
                    {"name": "HN", "kind": "hn_json", "target": "https://hn.algolia.com/api/v1/search_by_date?tags=story", "yield": 0, "errors": 0},
                ]
                rt.store.save_sensory_organ(organ)
                self.assertTrue(sys._check_domain_throttle("https://news.google.com/rss/x"))
                # Now news.google.com is throttled; poll() MUST seamlessly fall through to hn.algolia.com!
                sigs = sys.poll()
                self.assertEqual(len(sigs), 1)
                self.assertIn("Rust E-Graph", sigs[0].payload["title"])

                # 3) Calm CoinGecko (<3.0% 24h) is silenced; volatile (>=3.0%) emits!
                cg_payload = json.dumps({
                    "near": {"usd": 2.48, "usd_24h_change": -0.78},
                    "bittensor": {"usd": 152.0, "usd_24h_change": +4.85},
                }).encode("utf-8")
                sys._fetcher = lambda _u: cg_payload
                cg_rows = sys._harvest_source({"organ_id": "o2"}, {"kind": "coingecko", "target": "https://api.coingecko.com/x"}, "env.world.market", max_items=5)
                self.assertEqual(len(cg_rows), 1)
                self.assertIn("BITTENSOR", cg_rows[0][1]["title"])
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
