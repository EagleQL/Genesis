from __future__ import annotations

import json
import socket
import tempfile
import unittest
from unittest.mock import patch

from smart_cell.atoms import AtomicUnitRegistry, compute_atom_identity
from smart_cell.llm import LocalHeuristicBrain
from smart_cell.runtime import CellRuntime, compute_resource_uid
from smart_cell.sensory_organs import AutopoieticSensorySystem
from smart_cell.speciation import SpeciationEngine
from smart_cell.stem import StemCell
from smart_cell.types import CellRecord, Signal, TokenUsage
from smart_cell.verification_loop import VerificationAndPrivilegeEngine


class _CountingFakeLLMBrain(LocalHeuristicBrain):
    driver_name = "gemini"
    model = "gemini-test-bypass"

    def __init__(self) -> None:
        self.calls = 0
        self.last_usage = TokenUsage(driver="gemini", model="gemini-test-bypass", total_tokens=120, cost_usd=0.0001)

    def propose(self, goal, snapshot, max_actions=3):
        self.calls += 1
        return super().propose(goal, snapshot, max_actions=max_actions)


class ExclusiveAtomsVerificationTests(unittest.TestCase):
    def test_exclusive_one_shot_resource_consumption_across_organisms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # Create a second organism so two organisms compete for the EXACT same external food item
                spec = SpeciationEngine(rt, enabled=True, cooldown_sec=0.0)
                code_l1 = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'cell.eaten', 'payload': {'title': signal['payload'].get('title', '')}}]\n"
                )
                smoke = [{"signal": Signal("env.world.google_news", "t", {"url": "https://smoke.test/1", "title": "s"}).to_dict(), "expect_topics": ["cell.eaten"]}]
                ok1, c1 = rt.mount_differentiated_cell(
                    "eater_a", "Org A eater", ["env.world.google_news"], ["cell.eaten"], code_l1, smoke, "test", tier="cell", organism_id="org_prime"
                )
                self.assertTrue(ok1 and isinstance(c1, CellRecord))
                p2 = spec.speciate(founder_cell_id=c1.cell_id, force=True)
                self.assertTrue(p2["ok"])
                org2_id = p2["organism"]["organism_id"]

                ok2, c2 = rt.mount_differentiated_cell(
                    "eater_b", "Org B eater", ["env.world.google_news"], ["cell.eaten"], code_l1, smoke, "test", tier="cell", organism_id=org2_id
                )
                self.assertTrue(ok2 and isinstance(c2, CellRecord))

                # 1) Same URL signal sent once -> strictly ONE organism consumes it, NOT both!
                sig_web = Signal("env.world.google_news", "env:test", {"url": "https://example.com/news/100", "title": "Breaking AI"})
                uid = compute_resource_uid(sig_web)
                self.assertIsNotNone(uid and uid.startswith("web:"))
                rt.ingest_signal(sig_web)

                c1_after = rt.store.get_cell(c1.cell_id)
                c2_after = rt.store.get_cell(c2.cell_id)
                self.assertIsNotNone(c1_after and c2_after)
                self.assertEqual(c1_after.invocations + c2_after.invocations, 1)
                self.assertEqual(rt.exclusive_consumed_count, 1)
                self.assertGreaterEqual(rt.exclusive_contested_skips, 1)

                # 2) Re-emitting the EXACT same URL later -> already consumed (gone from world!), ZERO invocations!
                rt.ingest_signal(Signal("env.world.google_news", "env:test", {"url": "https://example.com/news/100/", "title": "Breaking AI"}))
                c1_again = rt.store.get_cell(c1.cell_id)
                c2_again = rt.store.get_cell(c2.cell_id)
                self.assertEqual(c1_again.invocations + c2_again.invocations, 1)

                # 3) Local memo ID & system broadcast UIDs are distinct and deterministic
                uid_memo = compute_resource_uid(Signal("env.inbox.note", "env:inbox", {"memo_id": "memo_42"}))
                uid_sys = compute_resource_uid(Signal("env.sys.metrics", "env:sys", {"event_type": "cpu_spike", "ts": 1700000000}))
                self.assertTrue(uid_memo and uid_memo.startswith("local:"))
                self.assertTrue(uid_sys and uid_sys.startswith("sys:"))
            finally:
                rt.close()

    def test_bio_energetic_sensory_bounds_and_natural_atrophy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code = "def handle(signal):\n    return [{'topic': 'cell.ok', 'payload': {}}]\n"
                smoke = [{"signal": Signal("env.x", "t", {}).to_dict(), "expect_topics": ["cell.ok"]}]
                cells = []
                for i in range(5):
                    ok, c = rt.mount_differentiated_cell(
                        f"u{i}", "u", [f"env.x{i}"], ["cell.ok"], code, smoke, "test", tier="cell", organism_id="org_prime"
                    )
                    self.assertTrue(ok and isinstance(c, CellRecord))
                    c.energy = 20.0
                    rt.store.save_cell(c)
                    cells.append(c)

                sens = AutopoieticSensorySystem(rt, enabled=True)
                # Abundant energy (100E) + low abiotic pressure -> upper bound dynamically scales > 1
                b_rich = sens.compute_organism_sensory_bounds("org_prime", abiotic_pressure=0.05)
                self.assertGreaterEqual(b_rich["upper_bound"], 3)

                # Evolve 3 sensory organs when energy-rich
                for mod in ("optic_news_eye", "knowledge_chemoreceptor", "code_lateral_line"):
                    ev = sens.evolve_sensory_organ(organism_id="org_prime", modality=mod, force=True)
                    self.assertTrue(ev["ok"])
                self.assertEqual(len(rt.store.list_sensory_organs(status="active")), 3)

                # Starve host energy & raise abiotic pressure -> dynamic ceiling drops to 1 & excess organs naturally atrophy!
                for c in cells:
                    c.energy = 3.0
                    rt.store.save_cell(c)
                atrophied = sens.sync_organ_liveness(abiotic_pressure=0.90)
                self.assertGreaterEqual(atrophied, 2)
                self.assertEqual(len(rt.store.list_sensory_organs(status="active")), 1)
            finally:
                rt.close()

    def test_sqlite_retention_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                for i in range(15):
                    rt.store.record_signal(Signal("env.p", "env:test", {"i": i}), [])
                    rt.store.record_organism_event("test_ev", "org_prime", f"ev {i}")
                    rt.store.try_consume_resource(f"web:res_{i}", "org_prime", "c1", "env.p")
                removed = rt.store.prune_history(
                    max_signals=5, max_events=4, max_consumed=6, vacuum=True
                )
                self.assertGreaterEqual(removed["signals"], 10)
                self.assertGreaterEqual(removed["organism_events"], 11)
                self.assertGreaterEqual(removed["consumed_resources"], 9)
                # Verify biological age / archived_upgrades_offset never regresses when lineage is pruned!
                from smart_cell.web import build_lifecycle_stats
                for i in range(10):
                    rt.store.record_lineage("mutate", f"c_hist_{i}", "stem", i + 2, "major upgrade", "applied", {"tier": "cell"})
                before_age = build_lifecycle_stats(rt.store.list_cells(), rt.store.list_lineage(limit=100))["growth"]["completed_years"]
                rt.store.prune_history(max_lineage=3)
                off = int(rt.store.get_all_settings().get("archived_upgrades_offset", "0"))
                after_age = build_lifecycle_stats(
                    rt.store.list_cells(), rt.store.list_lineage(limit=100), archived_upgrades_offset=off
                )["growth"]["completed_years"]
                self.assertGreaterEqual(after_age, before_age)

                # Verify SQLite WAL mode & composite index usage via EXPLAIN QUERY PLAN!
                jm = rt.store.conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(jm).lower(), "wal")
                plan_sig = " ".join(
                    str(r["detail"])
                    for r in rt.store.conn.execute(
                        "EXPLAIN QUERY PLAN SELECT * FROM signals WHERE topic = 'env.p' ORDER BY ts DESC LIMIT 10"
                    ).fetchall()
                )
                self.assertIn("USING INDEX idx_signals_topic_ts", plan_sig)
                plan_out = " ".join(
                    str(r["detail"])
                    for r in rt.store.conn.execute(
                        "EXPLAIN QUERY PLAN SELECT 1 FROM outputs WHERE topic = 'user.digest' AND title = 'x' AND ts >= 0 LIMIT 1"
                    ).fetchall()
                )
                self.assertIn("USING COVERING INDEX idx_outputs_topic_title_ts", plan_out)

                st = rt.store.db_stats()
                self.assertLessEqual(st["table_counts"]["signals"], 5)
                self.assertLessEqual(st["table_counts"]["consumed_resources"], 6)
            finally:
                rt.close()

    @patch(
        "socket.getaddrinfo",
        return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    def test_llm_verification_grants_privilege_and_bypasses_hourly_quota(self, _mock_dns) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code = "def handle(signal):\n    return [{'topic': 'cell.v', 'payload': {}}]\n"
                smoke = [{"signal": Signal("env.v", "t", {}).to_dict(), "expect_topics": ["cell.v"]}]
                ok, c = rt.mount_differentiated_cell(
                    "ver_unit", "v", ["env.v"], ["cell.v"], code, smoke, "test", tier="cell", organism_id="org_prime"
                )
                self.assertTrue(ok and isinstance(c, CellRecord))
                e_before = c.energy

                fake_llm = _CountingFakeLLMBrain()
                # Set hourly_llm_limit=1 and record 1 usage -> normal quota is EXHAUSTED (degraded=True)!
                stem = StemCell(rt, fake_llm, goal="help human", hourly_llm_limit=1, daily_usd_budget=0.0)
                rt.store.record_llm_usage(
                    tick=1,
                    driver="gemini",
                    model="gemini-test-bypass",
                    input_tokens=300,
                    output_tokens=200,
                    thinking_tokens=0,
                    cached_tokens=0,
                    total_tokens=500,
                    cost_usd=0.01,
                    latency_ms=100,
                    status="ok",
                )
                self.assertTrue(stem.quota_status()["degraded"])

                # Mock Tracker LLM Interact API returning high verification score (+0.86)
                def _fake_tracker_post(url: str, payload: dict):
                    return 200, json.dumps({
                        "reply": json.dumps({
                            "score": 0.86,
                            "verdict_zh": "精准提炼核心前沿趋势，对人类高价值",
                            "hint_zh": "继续强化跨信源对比分析",
                        })
                    })

                ver = VerificationAndPrivilegeEngine(
                    rt, stem=stem, verify_cooldown_sec=900.0, http_post_fn=_fake_tracker_post
                )
                ver.set_tracker_llm_url("https://tracker.example.com/api/interact")

                # 1) Run low-frequency LLM verification -> rewards organism AND auto-grants quota-bypass privilege!
                res = ver.run_verification_cycle(backend="tracker_llm", force=False)
                self.assertTrue(res["ok"], str(res))
                self.assertTrue(res["run"]["granted_privilege"])
                self.assertGreater(rt.store.get_cell(c.cell_id).energy, e_before)
                org = rt.store.get_organism("org_prime")
                self.assertTrue((org.traits or {}).get("llm_evolution_privilege"))

                # 2) Immediate second non-forced auto verification is blocked by low-frequency cooldown!
                res2 = ver.run_verification_cycle(backend="tracker_llm", force=False)
                self.assertFalse(res2["ok"])
                self.assertEqual(res2["skipped_reason"], "verification_low_freq_cooldown")

                # 3) Normal evolve_once is degraded by exhausted hourly quota -> fake_llm NOT called
                rep_normal = stem.evolve_once(force=True)
                self.assertTrue(rep_normal.degraded)
                self.assertEqual(fake_llm.calls, 0)

                # 4) Privileged organism BYPASSES hourly LLM quota and calls real LLM directly!
                priv_res = ver.run_privileged_llm_evolution(organism_id="org_prime", backend="gemini", force=False)
                self.assertTrue(priv_res["ok"], str(priv_res))
                self.assertEqual(fake_llm.calls, 1)
            finally:
                rt.close()

    def test_functional_atom_id_and_autonomous_convergence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # 1) Alpha-renamed identical Python functions produce the EXACT SAME atom_id!
                code_a = (
                    "def handle(signal):\n"
                    "    item = signal['payload'].get('title', '')\n"
                    "    return [{'topic': 'cell.clean', 'payload': {'title': item.strip(), 'sev': 'info'}}]\n"
                )
                code_a_renamed = (
                    "def handle(signal):\n"
                    "    raw_txt = signal['payload'].get('title', '')\n"
                    "    return [{'topic': 'cell.clean', 'payload': {'title': raw_txt.strip(), 'sev': 'info'}}]\n"
                )
                id1 = compute_atom_identity(code_a, "cell", ["env.rss.ai"], ["cell.clean"])
                id2 = compute_atom_identity(code_a_renamed, "cell", ["env.rss.ai"], ["cell.clean"])
                self.assertEqual(id1["atom_id"], id2["atom_id"])

                # 2) Near-duplicate redundant variant (slightly different code, lower fitness) converges to winner!
                code_b_variant = (
                    "def handle(signal):\n"
                    "    item = signal['payload'].get('title', '')\n"
                    "    cleaned = item.strip()\n"
                    "    return [{'topic': 'cell.clean', 'payload': {'title': cleaned, 'sev': 'info'}}]\n"
                )
                smoke = [{"signal": Signal("env.rss.ai", "t", {"title": "  hi  "}).to_dict(), "expect_topics": ["cell.clean"]}]
                ok_win, c_win = rt.mount_differentiated_cell(
                    "cleaner_win", "winner", ["env.rss.ai"], ["cell.clean"], code_a, smoke, "t", tier="cell"
                )
                ok_dup, c_dup = rt.mount_differentiated_cell(
                    "cleaner_dup", "dup", ["env.rss.ai"], ["cell.clean"], code_b_variant, smoke, "t", tier="cell"
                )
                self.assertTrue(ok_win and ok_dup and isinstance(c_win, CellRecord) and isinstance(c_dup, CellRecord))
                self.assertNotEqual(c_win.atom_id, c_dup.atom_id)

                # Give winner higher fitness than redundant duplicate
                c_win.energy = 20.0
                c_win.positive_feedback = 5
                rt.store.save_cell(c_win)
                c_dup.energy = 6.0
                c_dup.error_count = 1
                rt.store.save_cell(c_dup)

                reg = AtomicUnitRegistry(rt, cooldown_sec=0.0)
                conv = reg.converge_redundant_atoms(similarity_threshold=0.70, force=True)
                self.assertTrue(conv["ok"])
                self.assertGreaterEqual(conv["converged"], 1)

                # Redundant duplicate cell has now converged onto the winning canonical atom_id!
                c_dup_after = rt.store.get_cell(c_dup.cell_id)
                self.assertEqual(c_dup_after.atom_id, c_win.atom_id)
                summary = reg.summary()
                self.assertEqual(summary["unique_active_atoms"], 1)
                self.assertGreaterEqual(summary["converged_atom_count"], 1)

                # Round 3 check: stale active atoms from dead cells get retired cleanly without hiding converged_atom_count!
                rt.store.save_functional_atom({"atom_id": "atom_c_stale_dead_1", "tier": "cell", "status": "active"})
                reg.sync_all_atoms()
                self.assertEqual(rt.store.get_functional_atom("atom_c_stale_dead_1")["status"], "retired")
                self.assertGreaterEqual(reg.summary()["converged_atom_count"], 1)
            finally:
                rt.close()

    def test_autonomous_scarce_privilege_allocation_and_merit_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # 1) Verify strict scarcity formula: 1-6 -> 1 seat, 7-13 -> 2 seats, 14+ -> 3 seats MAX
                self.assertEqual(VerificationAndPrivilegeEngine.compute_scarce_privilege_slots(3), 1)
                self.assertEqual(VerificationAndPrivilegeEngine.compute_scarce_privilege_slots(10), 2)
                self.assertEqual(VerificationAndPrivilegeEngine.compute_scarce_privilege_slots(25), 3)

                code = "def handle(signal):\n    return [{'topic': 'cell.m', 'payload': {}}]\n"
                smoke = [{"signal": Signal("env.m", "t", {}).to_dict(), "expect_topics": ["cell.m"]}]
                ok1, c1 = rt.mount_differentiated_cell(
                    "prime_m", "p", ["env.m"], ["cell.m"], code, smoke, "t", tier="cell", organism_id="org_prime"
                )
                self.assertTrue(ok1 and isinstance(c1, CellRecord))
                spec = SpeciationEngine(rt, enabled=True, cooldown_sec=0.0)
                sp2 = spec.speciate(founder_cell_id=c1.cell_id, force=True)
                self.assertTrue(sp2["ok"])
                org2_id = sp2["organism"]["organism_id"]

                # Boost Prime to high merit first; with 2 alive organisms, max_slots == 1 (scarce!)
                c1.energy = 22.0
                c1.positive_feedback = 6
                rt.store.save_cell(c1)
                prime = rt.store.get_organism("org_prime")
                prime.traits = {**(prime.traits or {}), "evolution_level": 4, "verification_wins": 2, "last_verify_score": 0.78}
                rt.store.save_organism(prime)

                ver = VerificationAndPrivilegeEngine(rt)
                ev1 = ver.evaluate_and_allocate_privileges(force=True)
                self.assertTrue(ev1["ok"])
                self.assertEqual(ev1["max_slots"], 1)
                self.assertEqual(ev1["used_slots"], 1)
                self.assertTrue((rt.store.get_organism("org_prime").traits or {}).get("llm_evolution_privilege"))
                self.assertFalse((rt.store.get_organism(org2_id).traits or {}).get("llm_evolution_privilege"))

                # Now Prime gets a negative verification verdict while Org2 surges ahead -> scarce seat ROTATES to Org2!
                prime = rt.store.get_organism("org_prime")
                prime.traits = {**(prime.traits or {}), "last_verify_score": -0.55}
                rt.store.save_organism(prime)
                for c in rt.store.alive_cells():
                    if c.organism_id == org2_id and c.kind == "differentiated":
                        c.energy = 22.0
                        c.positive_feedback = 8
                        rt.store.save_cell(c)
                org2 = rt.store.get_organism(org2_id)
                org2.traits = {**(org2.traits or {}), "evolution_level": 5, "verification_wins": 3, "last_verify_score": 0.85}
                rt.store.save_organism(org2)

                ev2 = ver.evaluate_and_allocate_privileges(force=True)
                self.assertEqual(ev2["used_slots"], 1)  # Still strictly 1 scarce seat!
                self.assertFalse((rt.store.get_organism("org_prime").traits or {}).get("llm_evolution_privilege"))
                self.assertTrue((rt.store.get_organism(org2_id).traits or {}).get("llm_evolution_privilege"))
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
