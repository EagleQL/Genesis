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

        def fake_fetch(url: str) -> bytes:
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


if __name__ == "__main__":
    unittest.main()
