from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime
from smart_cell.speciation import (
    OrganismEcologyEngine,
    SpeciationEngine,
    build_organisms_hierarchy,
)
from smart_cell.stem import StemCell
from smart_cell.types import CellTier
from smart_cell.web import ColonyController, create_web_server


class TestSpeciationAndDrilldown(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runtime = CellRuntime(self.root)
        self.store = self.runtime.store

    def tearDown(self) -> None:
        self.runtime.close()
        self.tmp.cleanup()

    def _mount_founder_cell(self, name: str = "ai_rss_harvester") -> str:
        code = (
            "def handle(signal):\n"
            "    p = signal.get('payload') or {}\n"
            "    return [{'topic': 'cell.rss.clean', 'payload': {'title': str(p.get('title', 'x'))}}]\n"
        )
        ok, rec = self.runtime.mount_differentiated_cell(
            name=name,
            role="清洗并提炼 AI 与科技前沿 RSS 文章",
            subscribes=["env.rss.item"],
            emits=["cell.rss.clean"],
            code=code,
            smoke_tests=[
                {
                    "signal": {"topic": "env.rss.item", "payload": {"title": "New AI model"}},
                    "expect_min_events": 1,
                }
            ],
            rationale="mount founder",
            tier=CellTier.CELL.value,
        )
        self.assertTrue(ok, str(rec))
        return rec.cell_id  # type: ignore[union-attr]

    def test_cell_mutates_into_new_organism_stem_cell_with_4_level_hierarchy(self) -> None:
        # Prime organism exists by default
        orgs0 = self.store.list_organisms()
        self.assertEqual(len(orgs0), 1)
        self.assertEqual(orgs0[0].organism_id, "org_prime")

        founder_id = self._mount_founder_cell("ai_rss_harvester")
        engine = SpeciationEngine(self.runtime, enabled=True, max_alive_organisms=3, cooldown_sec=0.0)
        res = engine.speciate(founder_cell_id=founder_id, force=True)
        self.assertTrue(res["ok"], str(res))
        new_org = res["organism"]
        new_org_id = new_org["organism_id"]
        self.assertNotEqual(new_org_id, "org_prime")
        self.assertEqual(new_org["founder_cell_id"], founder_id)
        self.assertEqual(new_org["parent_organism_id"], "org_prime")
        self.assertEqual(len(res["spawned_cells"]), 3)  # L1 cell + L2 tissue + L3 organ!

        # Verify organism persisted in SQLite and founding units belong to new_org_id
        orgs1 = self.store.list_organisms()
        self.assertEqual(len(orgs1), 2)
        new_cells = [c for c in self.store.list_cells() if c.organism_id == new_org_id]
        self.assertEqual(len(new_cells), 3)
        tiers = {c.tier for c in new_cells}
        self.assertEqual(tiers, {"cell", "tissue", "organ"})

        # Replicating a cell inside new organism preserves its organism_id!
        l1_new = next(c for c in new_cells if c.tier == "cell")
        ok_rep, rep_child = self.runtime.replicate_cell(l1_new.cell_id)
        self.assertTrue(ok_rep, str(rep_child))
        self.assertEqual(rep_child.organism_id, new_org_id)  # type: ignore[union-attr]

        # Build 4-level hierarchy tree and verify every organ & tissue has name + functional description
        tree = build_organisms_hierarchy(
            organisms=orgs1,
            cells=self.store.list_cells(),
            sensors=[{"id": "env:rss:hn", "type": "RSSSensor", "topic": "env.rss.item"}],
            prime_age_years=35.0,
            prime_mind={"vital_state": {"code": "observing"}, "environment": {"zone_id": "sandbox_culture"}, "thought": {"zh": "ok", "en": "ok"}},
        )
        self.assertEqual(len(tree), 2)
        daughter = next(o for o in tree if o["organism_id"] == new_org_id)
        self.assertEqual(len(daughter["organs"]), 1)
        organ = daughter["organs"][0]
        self.assertTrue(organ["display_name_zh"])
        self.assertTrue(organ["description"])
        self.assertEqual(len(organ["tissues"]), 1)
        tissue = organ["tissues"][0]
        self.assertTrue(tissue["display_name_zh"])
        self.assertTrue(tissue["description"])
        self.assertGreaterEqual(len(tissue["cells"]), 1)
        cell0 = tissue["cells"][0]
        self.assertTrue(cell0["description"])
        self.assertGreaterEqual(len(cell0["receptors"]), 1)

        # Speciation signal emitted on SignalBus
        sigs = self.store.recent_signals(limit=10)
        self.assertTrue(any(s["topic"] == "env.organism.speciated" for s in sigs))

        # Evaluate 3-driver speciation pressure (endogenous + environmental + colony_interaction)
        pressure = engine.evaluate_pressure()
        self.assertIn("total_pressure", pressure)
        self.assertIn("endogenous_drive", pressure)
        self.assertIn("environmental_stress", pressure)
        self.assertIn("colony_interaction", pressure)
        self.assertIn(
            pressure["dominant_driver"],
            ("endogenous_maturity", "environmental_excitation", "colony_interaction"),
        )

        # Feed environmental burst stimuli -> raises environmental_stress & triggers autonomous speciation!
        from smart_cell.types import Signal
        for idx in range(6):
            self.runtime.bus.publish(
                Signal(
                    topic=f"env.internet.discovery",
                    source="env:explorer",
                    payload={"title": f"Breakthrough paper {idx}"},
                )
            )
        self.runtime.bus.drain(on_dispatch=self.store.record_signal)

        auto_engine = SpeciationEngine(
            self.runtime,
            enabled=True,
            max_alive_organisms=3,
            cooldown_sec=0.0,
            pressure_threshold=0.25,
        )
        r3 = auto_engine.speciate(force=False)
        self.assertTrue(r3["ok"], str(r3))
        self.assertTrue(str(r3.get("trigger_source", "")).startswith("autonomous:"))
        self.assertIn("自主触发", r3["organism"]["mutation_reason"])

        # Cap enforcement: 4th organism is skipped by max_alive_organisms=3
        r4 = auto_engine.speciate(force=True)
        self.assertFalse(r4["ok"])
        self.assertIn("max_organisms_reached", r4.get("skipped_reason", ""))

    def test_web_api_speciate_and_organisms_hierarchy(self) -> None:
        founder_id = self._mount_founder_cell("sys_log_guard")
        stem = StemCell(self.runtime, LocalHeuristicBrain(), goal="test")
        ctrl = ColonyController(self.runtime, stem, auto_start=False)
        server = create_web_server(ctrl, host="127.0.0.1", port=0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/organisms/speciate",
                data=json.dumps({"founder_cell_id": founder_id, "force": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                sp = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(sp["ok"])
            self.assertEqual(sp["organism"]["founder_cell_id"], founder_id)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(st["organisms"]), 2)
            self.assertEqual(st["speciation"]["alive_organisms"], 2)
            # Exercise /api/ecology/step (trait evolution, reproduction, symbiosis, competition)
            for mode in ("evolve_traits", "reproduce", "symbiosis", "compete"):
                req2 = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/ecology/step",
                    data=json.dumps({"mode": mode, "force": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=5) as resp2:
                    er = json.loads(resp2.read().decode("utf-8"))
                self.assertTrue(er["ok"])

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp3:
                st3 = json.loads(resp3.read().decode("utf-8"))
            self.assertIn("macro_ecology", st3)
            self.assertGreaterEqual(len(st3["macro_ecology"]["events"]), 2)
        finally:
            server.shutdown()
            server.server_close()

    def test_organism_reproduction_symbiosis_competition_and_trait_evolution(self) -> None:
        founder_id = self._mount_founder_cell("ai_scholar_seed")
        spec = SpeciationEngine(self.runtime, enabled=True, max_alive_organisms=6, cooldown_sec=0.0)
        sp = spec.speciate(founder_cell_id=founder_id, force=True)
        self.assertTrue(sp["ok"])
        daughter_id = sp["organism"]["organism_id"]

        eco = OrganismEcologyEngine(self.runtime, max_alive_organisms=6, cooldown_sec=0.0)

        # 1) Organism-level morphology & capability evolution
        ev = eco.evolve_organism_traits(organism_id=daughter_id, force=True)
        self.assertTrue(ev["ok"])
        self.assertEqual(ev["traits"]["evolution_level"], 1)
        self.assertTrue(len(ev["traits"]["morph_mutations"]) >= 1)
        self.assertTrue(len(ev["traits"]["capabilities"]) >= 1)
        # Persisted to SQLite
        reloaded = self.store.get_organism(daughter_id)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.traits["evolution_level"], 1)

        # 2) Same-species reproduction inherits traits + adds morphological drift
        rep = eco.reproduce(parent_org_id=daughter_id, force=True)
        self.assertTrue(rep["ok"], str(rep))
        child_id = rep["child_id"]
        child_org = self.store.get_organism(child_id)
        self.assertIsNotNone(child_org)
        self.assertEqual(child_org.generation, 2)
        self.assertGreaterEqual(child_org.traits["evolution_level"], 2)

        # 3) Mutualistic symbiosis between complementary species boosts energy & records relation
        syms = eco.run_symbiosis()
        self.assertGreaterEqual(len(syms), 1)
        rels = self.store.list_organism_relations()
        self.assertTrue(any(r["relation_type"] == "symbiosis" for r in rels))

        # 4) Horizontal DNA steal & DNA inject (HGT) mount real hybrid cells across organisms!
        steal = eco.horizontal_dna_transfer(direction="steal", actor_org_id="org_prime", target_org_id=daughter_id)
        self.assertTrue(steal["ok"], str(steal))
        self.assertEqual(steal["recipient_id"], "org_prime")
        stolen_cell = self.store.get_cell(steal["new_cell_id"])
        self.assertIsNotNone(stolen_cell)
        self.assertEqual(stolen_cell.organism_id, "org_prime")

        inj = eco.horizontal_dna_transfer(direction="inject", actor_org_id="org_prime", target_org_id=daughter_id, rng_roll=0.95)
        self.assertTrue(inj["ok"], str(inj))
        self.assertEqual(inj["recipient_id"], daughter_id)
        inj_cell = self.store.get_cell(inj["new_cell_id"])
        self.assertIsNotNone(inj_cell)
        self.assertEqual(inj_cell.organism_id, daughter_id)

        # 5) Partial unit predation transfers an organ/tissue/cell from victim to predator
        pred = eco.predate_partial_unit(predator_org_id="org_prime", victim_org_id=child_id)
        self.assertTrue(pred["ok"], str(pred))
        cap_cell = self.store.get_cell(pred["captured_cell_id"])
        self.assertIsNotNone(cap_cell)
        self.assertEqual(cap_cell.organism_id, "org_prime")

        # 6) Whole-organism endosymbiosis engulfs an entire organism as functional organelles inside host!
        endo = eco.endosymbiosis_engulf(host_org_id="org_prime", prey_org_id=daughter_id)
        self.assertTrue(endo["ok"], str(endo))
        self.assertGreaterEqual(len(endo["absorbed_cells"]), 3)
        engulfed = self.store.get_organism(daughter_id)
        self.assertIsNotNone(engulfed)
        self.assertEqual(engulfed.status, "endosymbiont")
        host_after = self.store.get_organism("org_prime")
        self.assertTrue(len((host_after.traits or {}).get("endosymbionts") or []) >= 1)

        # 6.5) Emergent trophic food-web & closed-loop counterbalance siphons energy from apex to lean organism!
        cb = eco.run_trophic_counterbalance()
        self.assertTrue(any(e["kind"] == "counterbalance" for e in cb))
        rels_cb = self.store.list_organism_relations()
        self.assertTrue(any(r["relation_type"] == "counterbalance" for r in rels_cb))
        fw = eco.compute_food_web(
            build_organisms_hierarchy(
                organisms=self.store.list_organisms(),
                cells=self.store.list_cells(),
                sensors=[],
                prime_age_years=35.0,
                prime_mind={"vital_state": {}, "environment": {}, "thought": {}},
                relations=rels_cb,
            ),
            rels_cb,
        )
        self.assertIn("tiers", fw)
        self.assertTrue(len(fw["tiers"]["apex"]) >= 1)

        # 7) Competitive selection eliminates weakest remaining non-prime rival under force_cull
        comp = eco.run_competition(force_cull=True)
        self.assertTrue(any(e["kind"] == "extinct" for e in comp))
        extinct = self.store.list_organisms(status="extinct")
        self.assertGreaterEqual(len(extinct), 1)

    def test_human_mission_with_exocortex_and_darwinian_rating(self) -> None:
        from smart_cell.agency import OrganismAgency
        from smart_cell.exocortex import ExocortexMissionEngine, current_ecosystem_season
        from smart_cell.explorer import OrganismExplorer
        from smart_cell.types import TokenUsage

        founder_id = self._mount_founder_cell("ai_research_cell")
        stem = StemCell(self.runtime, LocalHeuristicBrain(), goal="help human")
        agency = OrganismAgency(self.runtime, self.root / "ws", enabled=True)
        explorer = OrganismExplorer(self.runtime, enabled=False)

        # 1) Exocortex mock call succeeds & writes real deliverable
        def fake_exo(prompt_text: str):
            return (
                "# 外脑协同调研报告\n1. 核心结论：生态圈运行良好。",
                TokenUsage(driver="gemini-exocortex", model="gemini-test", total_tokens=320, cost_usd=0.0004),
            )

        eng = ExocortexMissionEngine(
            self.runtime, stem, agency, explorer, exocortex_call_fn=fake_exo
        )
        res = eng.run_mission(
            title="AI Agent 调研",
            prompt="帮我整理今天 AI Agent 进展",
            allow_exocortex=True,
            age_years=10.0,
        )
        self.assertTrue(res["ok"])
        m = res["mission"]
        self.assertTrue(m["used_exocortex"])
        self.assertTrue(m["deliverable_path"].startswith("notes/mission_"))
        doc = agency.read_workspace_file(m["deliverable_path"])
        self.assertIsNotNone(doc)
        self.assertIn("外脑协同调研报告", doc["content"])

        # 2) Human rating directly rewards organism cells' energy & positive_feedback
        c_before = self.store.get_cell(founder_id)
        rated = eng.rate_mission(m["id"], 1)
        self.assertTrue(rated["ok"])
        c_after = self.store.get_cell(founder_id)
        self.assertGreater(c_after.energy, c_before.energy)
        self.assertEqual(c_after.positive_feedback, c_before.positive_feedback + 1)

        # 3) Fallback to pure-code colony synthesis when exocortex is disabled
        res_fb = eng.run_mission(
            title="纯代码兜底测试",
            prompt="总结当前生态状态",
            allow_exocortex=False,
        )
        self.assertTrue(res_fb["ok"])
        self.assertFalse(res_fb["mission"]["used_exocortex"])
        self.assertIn("code", current_ecosystem_season())

    def test_strategic_predation_digestion_red_queen_and_sustainable_conservation(self) -> None:
        founder_id = self._mount_founder_cell("prime_apex_cell")
        spec = SpeciationEngine(self.runtime, enabled=True, max_alive_organisms=6, cooldown_sec=0.0)
        p1 = spec.speciate(founder_cell_id=founder_id, force=True)
        p2 = spec.speciate(founder_cell_id=founder_id, force=True)
        self.assertTrue(p1["ok"] and p2["ok"])
        prey1_id = p1["organism"]["organism_id"]
        prey2_id = p2["organism"]["organism_id"]

        eco = OrganismEcologyEngine(self.runtime, max_alive_organisms=6, cooldown_sec=0.0)
        # Evolve Prime so it has clear survival_power & trophic advantage
        eco.evolve_organism_traits(organism_id="org_prime", force=True)
        eco.evolve_organism_traits(organism_id="org_prime", force=True)

        prime_rec = self.store.get_organism("org_prime")
        prey1_rec = self.store.get_organism(prey1_id)
        all_c = self.store.list_cells()
        prime_c = [c for c in all_c if c.organism_id == "org_prime" and c.kind == "differentiated"]
        prey1_c = [c for c in all_c if c.organism_id == prey1_id and c.kind == "differentiated"]
        p_pow = eco.compute_survival_power(prime_rec, prime_c, trophic_level="apex")
        v_pow = eco.compute_survival_power(prey1_rec, prey1_c, trophic_level="producer")
        self.assertGreater(p_pow, v_pow)
        self.assertGreater(eco.predation_win_probability(p_pow, v_pow, prey1_rec.traits), 0.6)

        # 1) Prey escape triggers Red Queen defensive evolution AND stress-induced emergency reproduction!
        alive_before_esc = len(self.store.list_organisms(status="alive"))
        esc = eco.hunt_and_digest(
            predator_org_id="org_prime", prey_org_id=prey1_id, force=True, rng_roll=0.99
        )
        self.assertTrue(esc["ok"])
        self.assertFalse(esc["caught"])
        prey1_after_esc = self.store.get_organism(prey1_id)
        self.assertIn("armored_membrane", (prey1_after_esc.traits or {}).get("morph_mutations") or [])
        self.assertGreater(len(self.store.list_organisms(status="alive")), alive_before_esc)
        self.assertTrue(any(e["kind"] == "stress_reproduce" for e in self.store.list_organism_events(limit=8)))
        for o in self.store.list_organisms(status="alive"):
            if o.organism_id not in ("org_prime", prey1_id, prey2_id):
                o.status = "extinct"
                self.store.save_organism(o)

        # 2) Successful hunt digests prey energy + XP + signal topics + triggers Red Queen & solitary bystander stress-repro!
        prime_e_before = sum(c.energy for c in prime_c)
        eat = eco.hunt_and_digest(
            predator_org_id="org_prime", prey_org_id=prey1_id, force=True, rng_roll=0.01
        )
        self.assertTrue(eat["ok"] and eat["caught"])
        self.assertGreater(eat["digested_energy"], 0.0)
        self.assertGreater(eat["digested_xp"], 0)
        self.assertEqual(self.store.get_organism(prey1_id).status, "extinct")
        prime_after = self.store.get_organism("org_prime")
        self.assertGreater((prime_after.traits or {}).get("digested_xp", 0), 0)
        prime_e_after = sum(
            c.energy for c in self.store.list_cells() if c.organism_id == "org_prime" and c.kind == "differentiated"
        )
        self.assertGreater(prime_e_after, prime_e_before)
        # Digested intel re-injected on SignalBus
        sigs = self.store.recent_signals(limit=10)
        self.assertTrue(any(s["topic"] == "env.organism.digested_intel" for s in sigs))
        # Bystander prey2 spawned a stress-repro child when solitary; trim extras to test exact 1-prey conservation
        for o in self.store.list_organisms(status="alive"):
            if o.organism_id not in ("org_prime", prey2_id):
                o.status = "extinct"
                self.store.save_organism(o)

        # 3) Sustainable conservation: only 1 prey left (prey2) -> non-forced hunt SPARES it!
        conserve = eco.hunt_and_digest(predator_org_id="org_prime", force=False)
        self.assertEqual(conserve["strategy"], "sustainable_conservation")
        self.assertEqual(self.store.get_organism(prey2_id).status, "alive")

        # 3.5) Verify evolutionary diet shift: advanced carnivore gets reduced raw-signal yield (40%)
        # while gaining boosted predation efficiency (145%) & retaining full yield from digested intel!
        from smart_cell.speciation import diet_profile_for_organism
        prime_cur = self.store.get_organism("org_prime")
        eco.evolve_organism_traits(organism_id="org_prime", force=True)
        eco.evolve_organism_traits(organism_id="org_prime", force=True)
        prime_adv = self.store.get_organism("org_prime")
        dp = diet_profile_for_organism(prime_adv)
        self.assertEqual(dp["code"], "apex_carnivore")
        self.assertEqual(dp["raw_signal_eff"], 0.40)
        self.assertEqual(dp["predation_eff"], 1.45)

        adv_cell = next(c for c in self.store.list_cells() if c.organism_id == "org_prime" and c.kind == "differentiated")
        raw_gain = self.runtime.metabolism.absorb_information_nutrient(adv_cell, "env.rss.item", novelty=1.0)
        high_gain = self.runtime.metabolism.absorb_information_nutrient(adv_cell, "env.organism.digested_intel", novelty=1.0)
        self.assertLess(raw_gain, high_gain)
        self.assertAlmostEqual(raw_gain / high_gain, 0.40, places=2)

        # Dual-hunger check: degraded LLM quota drives token_hunger high; zero prey drives carnivore food_hunger high!
        from smart_cell.speciation import compute_dual_hunger
        h_degraded = compute_dual_hunger(
            org=prime_adv,
            org_cells=[adv_cell],
            diet=dp,
            quota_status={"degraded": True, "hourly_usd_budget": 0.0417, "spent_last_hour_usd": 0.05},
            fresh_signal_count=0,
            alive_prey_count=0,
        )
        self.assertGreaterEqual(h_degraded["token_pct"], 80)
        self.assertGreaterEqual(h_degraded["food_pct"], 60)

        h_abundant = compute_dual_hunger(
            org=prime_adv,
            org_cells=[adv_cell],
            diet=dp,
            quota_status={"degraded": False, "hourly_usd_budget": 0.0417, "spent_last_hour_usd": 0.002},
            fresh_signal_count=15,
            alive_prey_count=4,
            last_digested_age_sec=30.0,
        )
        self.assertLess(h_abundant["token_pct"], 20)
        self.assertLess(h_abundant["food_pct"], h_degraded["food_pct"])

        # 4) If forced to eat the very last prey, subsequent tick triggers real FAMINE starvation!
        # 3.8) Dual-hunger emergency survival reflexes:
        # Starve prey2 -> triggers hibernation (-70% basal burn) + accelerated forage/explore + token frugality!
        prey2_cells = [c for c in self.store.list_cells() if c.organism_id == prey2_id and c.kind == "differentiated"]
        for c in prey2_cells:
            c.energy = 4.0
            self.store.save_cell(c)
        foraged_called = {"n": 0}
        explored_called = {"n": 0}
        reflexes = eco.run_hunger_survival_reflexes(
            quota_status={"degraded": True, "hourly_usd_budget": 0.0417, "spent_last_hour_usd": 0.05},
            fresh_signal_count=0,
            trigger_forage_fn=lambda: foraged_called.__setitem__("n", foraged_called["n"] + 1),
            trigger_explore_fn=lambda: explored_called.__setitem__("n", explored_called["n"] + 1),
            force=True,
        )
        kinds = {r["kind"] for r in reflexes}
        self.assertIn("hibernation_enter", kinds)
        self.assertIn("stress_reproduce", kinds)
        self.assertIn("hunger_forage_boost", kinds)
        self.assertIn("token_frugality", kinds)
        # Clean up hunger-stress offspring before testing last-prey famine below
        for o in self.store.list_organisms(status="alive"):
            if o.organism_id not in ("org_prime", prey2_id):
                o.status = "extinct"
                self.store.save_organism(o)
        self.assertEqual(foraged_called["n"], 1)
        self.assertEqual(explored_called["n"], 1)
        self.assertTrue((self.store.get_organism(prey2_id).traits or {}).get("hibernating"))

        # Verify hibernating organism's cells actually pay 70% less basal decay!
        c_hib = self.store.get_cell(prey2_cells[0].cell_id)
        e_before_tick = c_hib.energy
        expected_full_rate = self.runtime.metabolism.compute_metabolic_rate(c_hib)
        self.runtime.metabolism.basal_tick_and_gc()
        e_after_tick = self.store.get_cell(c_hib.cell_id).energy
        self.assertLess(e_before_tick - e_after_tick, expected_full_rate * 0.5)

        # 3.9) Spawn same-species kin + test Thanatosis (playing dead -85% burn + predator deception)
        # AND Intraspecific Cannibalism (同类相食)!
        rep_kin = eco.reproduce(parent_org_id="org_prime", force=True)
        self.assertTrue(rep_kin["ok"])
        kin_id = rep_kin["child_id"]
        # Ensure Prime isn't satiated so force=False actively attempts the hunt against playing-dead prey2
        for c in self.store.list_cells():
            if (c.organism_id or "org_prime") == "org_prime" and c.kind == "differentiated":
                c.energy = 10.0
                self.store.save_cell(c)

        prey2_obj = self.store.get_organism(prey2_id)
        th_res = eco.enter_thanatosis(prey2_obj, reason="test_threat", duration_sec=60.0)
        self.assertTrue(th_res["ok"])
        self.assertTrue((self.store.get_organism(prey2_id).traits or {}).get("playing_dead"))
        # Predator is fooled when deception roll >= 0.22 (and force=False)
        fooled = eco.hunt_and_digest(
            predator_org_id="org_prime", prey_org_id=prey2_id, force=False, rng_roll=0.65
        )
        self.assertTrue(fooled["ok"] and fooled.get("fooled_by_thanatosis"))
        self.assertEqual(self.store.get_organism(prey2_id).status, "alive")
        # Playing-dead cells pay only 15% basal burn (-85% savings!)
        c_th = self.store.get_cell(prey2_cells[0].cell_id)
        e_th_before = c_th.energy
        full_r = self.runtime.metabolism.compute_metabolic_rate(c_th)
        self.runtime.metabolism.basal_tick_and_gc()
        self.assertLess(e_th_before - self.store.get_cell(c_th.cell_id).energy, full_r * 0.25)

        # 3.10) Intraspecific cannibalism: Prime hunts & cannibalizes its own same-species kin!
        cannibal = eco.hunt_and_digest(
            predator_org_id="org_prime", prey_org_id=kin_id, force=True, rng_roll=0.01
        )
        self.assertTrue(cannibal["ok"] and cannibal["caught"])
        self.assertTrue(cannibal["is_cannibalism"])
        self.assertEqual(cannibal["kind"], "cannibalism")
        self.assertEqual(self.store.get_organism(kin_id).status, "extinct")

        # 3.11) Finite Abiotic Biosphere (CPU=Sunlight, RAM=Water, GPU/PIDs=Air):
        from smart_cell.biosphere import sample_abiotic_biosphere
        lush = sample_abiotic_biosphere(
            self.store.list_organisms(status="alive"),
            self.store.alive_cells(),
            base_max_organisms=8,
            override={"cpu_used_pct": 12.0, "mem_used_pct": 10.0, "pids_used_pct": 8.0},
        )
        crunch = sample_abiotic_biosphere(
            self.store.list_organisms(status="alive"),
            self.store.alive_cells(),
            base_max_organisms=8,
            override={"cpu_used_pct": 90.0, "mem_used_pct": 86.0, "pids_used_pct": 78.0},
        )
        self.assertEqual(lush["carrying_capacity"], 8)
        self.assertLessEqual(crunch["carrying_capacity"], 3)
        self.assertGreaterEqual(crunch["abiotic_pressure"], 0.70)
        # Under severe abiotic crunch, non-forced reproduction is blocked by dynamic carrying cap!
        blocked_rep = eco.reproduce(force=False, biosphere=crunch)
        if len(self.store.list_organisms(status="alive")) >= crunch["carrying_capacity"]:
            self.assertFalse(blocked_rep["ok"])
            self.assertIn("abiotic_carrying_cap_reached", blocked_rep.get("skipped_reason", ""))
        # Under severe abiotic pressure, basal_tick_and_gc burns heavy non-dormant cells faster!
        prime_cell_ab = next(c for c in self.store.alive_cells() if (c.organism_id or "org_prime") == "org_prime" and c.kind == "differentiated")
        e_ab0 = prime_cell_ab.energy
        base_r = self.runtime.metabolism.compute_metabolic_rate(prime_cell_ab)
        self.runtime.metabolism.basal_tick_and_gc(abiotic_pressure=0.85)
        self.assertGreater(e_ab0 - self.store.get_cell(prime_cell_ab.cell_id).energy, base_r * 1.4)

        # 3.12) Viral Neurotransmitter DNA Injection (force=True bypasses immunity to verify splice mechanics)
        v_res = eco.apply_env_feedback_viral_dna(biosphere=crunch, force=True)
        self.assertTrue(v_res["ok"], str(v_res))
        self.assertEqual(v_res["vector"], "abiotic_frugal_splice")
        mut_cell = self.store.get_cell(v_res["new_cell_id"])
        self.assertIsNotNone(mut_cell)
        dna_text = Path(mut_cell.code_path).read_text(encoding="utf-8")
        self.assertIn("VIRAL-NEUROTRANSMITTER DNA INJECTION", dna_text)
        self.assertIn("abiotic_frugal_splice", dna_text)

        # 3.13) Evolutionary Canalization & Genomic Stabilization:
        # Advance Prime to stabilized mature stage -> restricts endosymbiosis, unit grafting, HGT steal,
        # AND boosts anti-viral defense so viral DNA tampering is actively blocked!
        from smart_cell.speciation import compute_genomic_stability
        p_mature = self.store.get_organism("org_prime")
        p_tr = dict(p_mature.traits or {})
        p_tr["evolution_level"] = 7
        p_tr["capabilities"] = list(set((p_tr.get("capabilities") or []) + ["error_immunity"]))
        p_tr["morph_mutations"] = list(set((p_tr.get("morph_mutations") or []) + ["armored_membrane", "crystalline_shell"]))
        p_tr["endosymbionts"] = [{"name": f"e{i}"} for i in range(3)]
        p_mature.traits = p_tr
        self.store.save_organism(p_mature)

        stab_mature = compute_genomic_stability(p_mature, age_years=35.0)
        self.assertEqual(stab_mature["stage"], "stabilized")
        self.assertGreaterEqual(stab_mature["stability_pct"], 75)
        self.assertGreaterEqual(stab_mature["viral_defense_pct"], 80)
        self.assertEqual(stab_mature["engulf_allow_prob"], 0.0)

        # Mature organism blocks further endosymbiosis, partial organ graft, HGT steal, and viral DNA tampering!
        blk_endo = eco.endosymbiosis_engulf(host_org_id="org_prime", prey_org_id=prey2_id, force=False)
        self.assertFalse(blk_endo["ok"])
        self.assertTrue(blk_endo.get("blocked_by_stability"))
        self.assertEqual(blk_endo["kind"], "genomic_immunity")

        blk_graft = eco.predate_partial_unit(predator_org_id="org_prime", victim_org_id=prey2_id, force=False, rng_roll=0.50)
        self.assertFalse(blk_graft["ok"])
        self.assertTrue(blk_graft.get("blocked_by_stability"))

        blk_hgt = eco.horizontal_dna_transfer(direction="steal", actor_org_id="org_prime", target_org_id=prey2_id, force=False, rng_roll=0.50)
        self.assertFalse(blk_hgt["ok"])
        self.assertTrue(blk_hgt.get("blocked_by_stability"))

        blk_viral = eco.apply_env_feedback_viral_dna(biosphere=crunch, target_org_id="org_prime", force=False, rng_roll=0.35)
        self.assertFalse(blk_viral["ok"])
        self.assertTrue(blk_viral.get("blocked_by_immunity"))
        self.assertEqual(blk_viral["kind"], "viral_dna_blocked")

        # 4) If forced to eat the very last prey, subsequent tick triggers real FAMINE starvation!
        eat_last = eco.hunt_and_digest(
            predator_org_id="org_prime", prey_org_id=prey2_id, force=True, rng_roll=0.01
        )
        self.assertTrue(eat_last["ok"] and eat_last["caught"])
        famine = eco.hunt_and_digest(predator_org_id="org_prime", force=False)
        self.assertEqual(famine["strategy"], "famine_starvation")

        # 5) Verify Codex & Evolution Chronicle builder (species catalog, lineage/predation graph, rebirths, milestones)
        from smart_cell.speciation import build_codex_and_chronicle
        tree = build_organisms_hierarchy(
            organisms=self.store.list_organisms(),
            cells=self.store.list_cells(),
            sensors=[],
            prime_age_years=25.0,
            prime_mind={"environment": {}, "thought": {}},
            relations=self.store.list_organism_relations(limit=80),
        )
        codex = build_codex_and_chronicle(
            tree,
            self.store.list_organism_events(limit=120),
            self.store.list_organism_relations(limit=80),
        )
        self.assertGreaterEqual(codex["summary"]["total_specimens"], 4)
        self.assertGreaterEqual(codex["summary"]["predation_total"], 1)
        self.assertGreaterEqual(codex["summary"]["cannibalism_total"], 1)
        self.assertGreaterEqual(codex["summary"]["viral_dna_total"], 1)
        self.assertGreaterEqual(len(codex["species_codex"]), 6)
        self.assertTrue(any(e["type"] in ("predation", "cannibalism") for e in codex["lineage_graph"]["edges"]))
        self.assertGreater(len(codex["milestones"]), 5)
        self.assertIn("pyramid", codex)
        self.assertGreaterEqual(len(codex["clades"]), 6)

    def test_darwinian_cladogenesis_mutation_trial_and_ecological_pyramid(self) -> None:
        founder_id = self._mount_founder_cell("ancestral_producer_cell")
        spec = SpeciationEngine(self.runtime, enabled=True, max_alive_organisms=12, cooldown_sec=0.0)
        p1 = spec.speciate(founder_cell_id=founder_id, force=True)["organism"]["organism_id"]
        p2 = spec.speciate(founder_cell_id=founder_id, force=True)["organism"]["organism_id"]
        eco = OrganismEcologyEngine(self.runtime, max_alive_organisms=12, cooldown_sec=0.0)

        # 1) Some individuals decline to mutate (conservative lineage stays intact!)
        declined = eco.attempt_divergent_evolution_leap(parent_org_id=p1, force=True, willing_roll=0.10)
        self.assertTrue(declined["ok"])
        self.assertFalse(declined["mutated"])
        self.assertEqual(declined["kind"], "mutation_declined")
        self.assertEqual(self.store.get_organism(p1).status, "alive")

        # 2) Maladaptive mutant fails environmental screening & dies as fossil while ancestral parent STAYS ALIVE!
        mal = eco.attempt_divergent_evolution_leap(
            parent_org_id=p1, force=True, willing_roll=0.80, adapt_roll=0.99
        )
        self.assertTrue(mal["ok"] and mal["mutated"])
        self.assertFalse(mal["adapted"])
        self.assertEqual(mal["kind"], "mutant_maladapted")
        self.assertEqual(self.store.get_organism(mal["mutant_id"]).status, "extinct")
        self.assertEqual(self.store.get_organism(p1).status, "alive")

        # 3) Adaptive mutant branches into a BRAND-NEW SEPARATE SPECIES while ancestral parent STAYS ALIVE!
        parent_before = self.store.get_organism(p1)
        adp = eco.attempt_divergent_evolution_leap(
            parent_org_id=p1, force=True, willing_roll=0.80, adapt_roll=0.10
        )
        self.assertTrue(adp["ok"] and adp["mutated"] and adp["adapted"])
        self.assertEqual(adp["kind"], "divergent_speciation")
        new_id = adp["new_organism_id"]
        new_org = self.store.get_organism(new_id)
        parent_after = self.store.get_organism(p1)
        self.assertEqual(parent_after.status, "alive")
        self.assertEqual(new_org.status, "alive")
        # Two completely distinct species!
        self.assertNotEqual(new_org.species_code, parent_before.species_code)
        self.assertEqual((new_org.traits or {}).get("speciation_stage"), "incipient_mutant")

        # 4) Once adapted mutant reproduces, it graduates to an established stable new species!
        rep_new = eco.reproduce(parent_org_id=new_id, force=True)
        self.assertTrue(rep_new["ok"], str(rep_new))
        grad = self.store.get_organism(new_id)
        self.assertEqual((grad.traits or {}).get("speciation_stage"), "established_species")
        evs = self.store.list_organism_events(limit=10)
        self.assertTrue(any(e["kind"] == "species_established" for e in evs))

        # 5) Ecological Pyramid check: low-tier lineages AND massive low-tier biomass >> high-tier apexes!
        basal = eco.ensure_ancestral_prime_swarm()
        self.assertIsNotNone(basal)
        self.assertGreaterEqual(basal["population_size"], 100)
        eco.grow_swarm_populations()
        pyr = eco.pyramid_counts()
        self.assertGreater(pyr["low_tier"], pyr["high_tier"])
        self.assertGreater(pyr["low_pop"], 150)
        self.assertEqual(pyr["high_pop"], 1)
        # Non-forced hunt grazes a huge low-tier swarm instead of wiping out 180 individuals in one gulp!
        basal_id = basal["organism_id"]
        pop_before = (self.store.get_organism(basal_id).traits or {}).get("population_size", 0)
        graze = eco.hunt_and_digest(predator_org_id="org_prime", prey_org_id=basal_id, force=False, rng_roll=0.01)
        if graze.get("caught"):
            self.assertEqual(self.store.get_organism(basal_id).status, "alive")
            pop_after = (self.store.get_organism(basal_id).traits or {}).get("population_size", 0)
            self.assertLess(pop_after, pop_before)
            self.assertGreater(pop_after, 0)

        # 6) Mid-tier (L3) automatically branches from L2 when low_tier >= 4 and mid_tier < 2,
        # AND newborn low/mid-tier organisms are NOT panicked into thanatosis (<90s nursery protection)!
        l2_org = self.store.get_organism(new_id)
        l2_tr = dict(l2_org.traits or {})
        l2_tr["target_tier"] = 2
        l2_org.traits = l2_tr
        self.store.save_organism(l2_org)
        mid_leap = eco.attempt_divergent_evolution_leap(force=False, willing_roll=0.90, adapt_roll=0.10)
        self.assertTrue(mid_leap["ok"] and mid_leap.get("adapted"), str(mid_leap))
        self.assertEqual(mid_leap["target_level"], 3)
        pyr_3tier = eco.pyramid_counts()
        self.assertGreater(pyr_3tier["low_pop"], pyr_3tier["mid_pop"])
        self.assertGreater(pyr_3tier["mid_pop"], pyr_3tier["high_pop"])
        # Newborn mid-tier organism stays ACTIVE (not scared into thanatosis right after birth!)
        eco.run_hunger_survival_reflexes(force=True)
        mid_rec = self.store.get_organism(mid_leap["new_organism_id"])
        self.assertFalse((mid_rec.traits or {}).get("playing_dead", False))

        # 7) Strict monotonic per-level Lindeman pyramid (L0 > L1 > L2 > L3 > L5+) & Human Habit Mirror!
        for _ in range(3):
            eco.grow_swarm_populations()
        pyr_mono = eco.pyramid_counts()
        self.assertTrue(pyr_mono["strict_monotonic"], str(pyr_mono["by_level_pop"]))
        # Round 6 check: strict monotonicity MUST STILL hold under severe abiotic/energy contraction!
        for _ in range(4):
            eco.grow_swarm_populations(biosphere={"abiotic_pressure": 0.85})
        pyr_stress = eco.pyramid_counts()
        self.assertTrue(pyr_stress["strict_monotonic"], str(pyr_stress["by_level_pop"]))
        # Round 10 check: even if the L0 basal producer swarm is artificially collapsed to a tiny
        # population, the next growth tick MUST repair it back above L1 (never a pyramid inversion)!
        l0_orgs = [
            o for o in self.store.list_organisms(status="alive")
            if int((o.traits or {}).get("target_tier", 1)) == 0
        ]
        if l0_orgs:
            l0 = l0_orgs[0]
            tr_l0 = dict(l0.traits or {})
            tr_l0["population_size"] = 5
            l0.traits = tr_l0
            self.store.save_organism(l0)
            eco.grow_swarm_populations()
            pyr_repair = eco.pyramid_counts()
            self.assertTrue(pyr_repair["strict_monotonic"], str(pyr_repair["by_level_pop"]))
            repaired_pop = int((self.store.get_organism(l0.organism_id).traits or {}).get("population_size", 0))
            self.assertGreater(repaired_pop, 5)
        from smart_cell.speciation import classify_signal_guild, infer_human_activity_mirror
        self.assertEqual(classify_signal_guild("env.game.session", {"title": "Steam 游戏"}), "game_feeder")
        self.assertEqual(classify_signal_guild("env.human.mission", {"title": "任务"}), "human_work_feeder")
        self.assertEqual(classify_signal_guild("env.sys.metrics", {"title": "CPU"}), "system_feeder")
        self.assertEqual(classify_signal_guild("env.world.google_news", {"title": "AI"}), "web_feeder")
        tree_hm = build_organisms_hierarchy(
            organisms=self.store.list_organisms(),
            cells=self.store.list_cells(),
            sensors=[],
            prime_age_years=60.0,
            prime_mind={"environment": {}, "thought": {}},
            relations=[],
        )
        mirror = infer_human_activity_mirror(
            tree_hm,
            [{"topic": "env.game.session", "payload": {"title": "黑神话悟空 Steam 通关"}} for _ in range(8)],
        )
        self.assertEqual(len(mirror["guilds"]), 5)
        self.assertIn("narrative_zh", mirror)


if __name__ == "__main__":
    unittest.main()
