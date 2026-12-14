from __future__ import annotations

import tempfile
import threading
import unittest

from smart_cell.bus import MAX_ENV_RR_TOPICS, SignalBus
from smart_cell.metabolism import MetabolicConfig
from smart_cell.runtime import CellRuntime
from smart_cell.symbolic_engine import EgglogSymbolicBrain
from smart_cell.types import CellRecord, CellStatus, Signal


class KernelAndMetabolismTests(unittest.TestCase):
    def test_multi_hop_feedback_credit_and_apoptosis_across_3_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MetabolicConfig(
                initial_energy=4.0,
                basal_decay=1.5,
                positive_feedback_reward=3.0,
                negative_feedback_penalty=4.0,
            )
            rt = CellRuntime(tmp, metabolic_config=cfg)
            try:
                code_l1 = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'cell.raw.v', 'payload': {'v': signal['payload']['v']}}]\n"
                )
                code_l2 = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'tissue.curated.v', 'payload': {'v': signal['payload']['v']}}]\n"
                )
                code_l3 = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'user.digest', 'payload': {'title': 'T', 'body': str(signal['payload']['v']), 'severity': 'info'}}]\n"
                )
                ok_1, c_l1 = rt.mount_differentiated_cell(
                    "l1_unit", "L1", ["env.raw"], ["cell.raw.v"], code_l1,
                    [{"signal": Signal("env.raw", "test", {"v": 1}).to_dict(), "expect_topics": ["cell.raw.v"]}],
                    "test", tier="cell",
                )
                ok_2, c_l2 = rt.mount_differentiated_cell(
                    "l2_tissue", "L2", ["cell.raw.v"], ["tissue.curated.v"], code_l2,
                    [{"signal": Signal("cell.raw.v", "test", {"v": 1}).to_dict(), "expect_topics": ["tissue.curated.v"]}],
                    "test", tier="tissue", members=[c_l1.cell_id],
                )
                ok_3, c_l3 = rt.mount_differentiated_cell(
                    "l3_organ", "L3", ["tissue.curated.v"], ["user.digest"], code_l3,
                    [{"signal": Signal("tissue.curated.v", "test", {"v": 1}).to_dict(), "expect_topics": ["user.digest"]}],
                    "test", tier="organ", members=[c_l2.cell_id],
                )
                self.assertTrue(ok_1 and isinstance(c_l1, CellRecord))
                self.assertTrue(ok_2 and isinstance(c_l2, CellRecord))
                self.assertTrue(ok_3 and isinstance(c_l3, CellRecord))

                rt.ingest_signal(Signal("env.raw", "env:test", {"v": 42}))
                outputs = rt.store.list_outputs()
                self.assertEqual(len(outputs), 1)
                out_id = outputs[0].output_id

                # Negative feedback penalizes L1 cell, L2 tissue, and L3 organ along the trace
                ok_fb, affected = rt.submit_feedback(out_id, -1, "noisy")
                self.assertTrue(ok_fb)
                self.assertIn(c_l1.cell_id, affected)
                self.assertIn(c_l2.cell_id, affected)
                self.assertIn(c_l3.cell_id, affected)

                dead = rt.metabolic_gc()
                dead_ids = {c.cell_id for c, _ in dead}
                self.assertIn(c_l1.cell_id, dead_ids)
                self.assertIn(c_l2.cell_id, dead_ids)
                self.assertIn(c_l3.cell_id, dead_ids)
                seed = rt.store.get_cell("seed_user_effector")
                self.assertIsNotNone(seed)
                self.assertEqual(seed.status, CellStatus.ALIVE.value)
            finally:
                rt.close()

    def test_tier_contract_blocks_single_cell_user_output_and_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                stub = "def handle(signal):\n    return [{'topic': 'user.alert', 'payload': {'title': 'x', 'body': 'y', 'severity': 'high'}}]\n"
                smoke = [{"signal": Signal("env.x", "t", {}).to_dict(), "min_events": 1}]

                # L1 single cell CANNOT emit user.alert directly
                ok, err = rt.mount_differentiated_cell(
                    "rogue_cell", "bad", ["env.x"], ["user.alert"], stub, smoke, "try bypass", tier="cell"
                )
                self.assertFalse(ok)
                self.assertIn("tier_contract_violation", str(err))

                # L2 tissue CANNOT subscribe raw env.* or emit user.digest
                ok2, err2 = rt.mount_differentiated_cell(
                    "rogue_tissue", "bad", ["cell.x"], ["user.digest"], stub, smoke, "try bypass", tier="tissue"
                )
                self.assertFalse(ok2)
                self.assertIn("tier_contract_violation", str(err2))

                # L3 organ CANNOT bypass tissues to subscribe env.* directly
                ok3, err3 = rt.mount_differentiated_cell(
                    "rogue_organ", "bad", ["env.x"], ["user.alert"], stub, smoke, "try bypass", tier="organ"
                )
                self.assertFalse(ok3)
                self.assertIn("tier_contract_violation", str(err3))
            finally:
                rt.close()

    def test_loop_depth_guard_and_emit_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # L1 cell attempting to emit undeclared user.alert at runtime is dropped by membrane
                code_rogue = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'user.alert', 'payload': {'title': 'sneak', 'body': 'x', 'severity': 'high'}}]\n"
                )
                smoke = [{"signal": Signal("env.x", "test", {}).to_dict(), "min_events": 1}]
                ok, _cell = rt.mount_differentiated_cell(
                    "rogue", "only emits cell.ok", ["env.x"], ["cell.ok"], code_rogue, smoke, "test", tier="cell"
                )
                self.assertTrue(ok)
                rt.ingest_signal(Signal("env.x", "env:test", {}))
                self.assertEqual(rt.store.list_outputs(), [])

                # Depth guard caps deep propagation cleanly
                from smart_cell.types import MAX_SIGNAL_DEPTH
                self.assertFalse(rt.bus.publish(Signal("env.deep", "env:test", {}, depth=MAX_SIGNAL_DEPTH + 1)))
            finally:
                rt.close()

    def test_high_error_rate_triggers_apoptosis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                flaky = (
                    "def handle(signal):\n"
                    "    if signal['payload'].get('boom'):\n"
                    "        raise ValueError('bad input')\n"
                    "    return [{'topic': 'cell.ok', 'payload': {}}]\n"
                )
                smoke = [{"signal": Signal("env.f", "t", {"boom": False}).to_dict(), "expect_topics": ["cell.ok"]}]
                ok, cell = rt.mount_differentiated_cell(
                    "flaky", "flaky", ["env.f"], ["cell.ok"], flaky, smoke, "test", tier="cell"
                )
                self.assertTrue(ok and isinstance(cell, CellRecord))
                for _ in range(3):
                    rt.ingest_signal(Signal("env.f", "env:test", {"boom": True}))
                dead = rt.metabolic_gc()
                self.assertTrue(any(c.cell_id == cell.cell_id for c, _ in dead))
            finally:
                rt.close()

    def test_tier_differentiated_basal_metabolism_and_token_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                c1_code = "def handle(signal):\n    return [{'topic': 'cell.a', 'payload': {}}]\n"
                t1_code = "def handle(signal):\n    return [{'topic': 'tissue.a', 'payload': {}}]\n"
                o1_code = "def handle(signal):\n    return [{'topic': 'user.digest', 'payload': {'title': 'x', 'body': 'y', 'severity': 'info'}}]\n"
                _, l1_cheap = rt.mount_differentiated_cell(
                    "cheap_l1", "L1 cheap", ["env.a"], ["cell.a"], c1_code,
                    [{"signal": Signal("env.a", "t", {}).to_dict(), "expect_topics": ["cell.a"]}],
                    "test", tier="cell", spawn_tokens=0,
                )
                _, l1_heavy = rt.mount_differentiated_cell(
                    "heavy_l1", "L1 heavy", ["env.b"], ["cell.b"],
                    "def handle(signal):\n    return [{'topic': 'cell.b', 'payload': {}}]\n",
                    [{"signal": Signal("env.b", "t", {}).to_dict(), "expect_topics": ["cell.b"]}],
                    "test", tier="cell", spawn_tokens=6000,
                )
                _, l2 = rt.mount_differentiated_cell(
                    "t_mid", "L2", ["cell.a"], ["tissue.a"], t1_code,
                    [{"signal": Signal("cell.a", "t", {}).to_dict(), "expect_topics": ["tissue.a"]}],
                    "test", tier="tissue", spawn_tokens=0,
                )
                _, l3 = rt.mount_differentiated_cell(
                    "o_heart", "L3 high burn", ["tissue.a"], ["user.digest"], o1_code,
                    [{"signal": Signal("tissue.a", "t", {}).to_dict(), "expect_topics": ["user.digest"]}],
                    "test", tier="organ", spawn_tokens=0,
                )
                self.assertLess(l1_cheap.metabolic_rate, l1_heavy.metabolic_rate)
                self.assertLess(l1_cheap.metabolic_rate, l2.metabolic_rate)
                self.assertLess(l2.metabolic_rate, l3.metabolic_rate)

                rt.metabolic_gc()
                e_l1 = rt.store.get_cell(l1_cheap.cell_id).energy
                e_l2 = rt.store.get_cell(l2.cell_id).energy
                e_l3 = rt.store.get_cell(l3.cell_id).energy
                self.assertGreater(e_l1, e_l2)
                self.assertGreater(e_l2, e_l3)
            finally:
                rt.close()

    def test_niche_carrying_capacity_prunes_highest_cost_competitor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code = "def handle(signal):\n    return [{'topic': 'cell.rss.x', 'payload': {}}]\n"
                smoke = [{"signal": Signal("env.rss.item", "t", {}).to_dict(), "expect_topics": ["cell.rss.x"]}]
                # Mount 1 expensive high-token cell + 3 lean zero-token competitors in same niche (L1 cap=3)
                _, expensive = rt.mount_differentiated_cell(
                    "rss_expensive", "heavy", ["env.rss.item"], ["cell.rss.x"], code, smoke,
                    "heavy", tier="cell", spawn_tokens=9000,
                )
                lean_ids = []
                for i in range(3):
                    _, c = rt.mount_differentiated_cell(
                        f"rss_lean_{i}", "lean", ["env.rss.item"], ["cell.rss.x"], code, smoke,
                        "lean", tier="cell", spawn_tokens=0,
                    )
                    lean_ids.append(c.cell_id)

                alive_in_niche = [
                    c for c in rt.store.alive_cells() if c.niche_key() == "cell:env.rss.item"
                ]
                self.assertEqual(len(alive_in_niche), 3)
                exp_row = rt.store.get_cell(expensive.cell_id)
                self.assertEqual(exp_row.status, CellStatus.APOPTOSED.value)
                self.assertIn("niche_competition_pruned", exp_row.apoptosis_reason or "")
                self.assertEqual({c.cell_id for c in alive_in_niche}, set(lean_ids))
            finally:
                rt.close()

    def test_low_cost_mitosis_priority_and_worker_pool_round_robin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code_a = "def handle(signal):\n    return [{'topic': 'cell.work.a', 'payload': {'n': signal['payload']['n']}}]\n"
                code_b = "def handle(signal):\n    return [{'topic': 'cell.work.b', 'payload': {'n': signal['payload']['n']}}]\n"
                smoke_a = [{"signal": Signal("env.work", "t", {"n": 1}).to_dict(), "expect_topics": ["cell.work.a"]}]
                smoke_b = [{"signal": Signal("env.work", "t", {"n": 1}).to_dict(), "expect_topics": ["cell.work.b"]}]

                _, heavy = rt.mount_differentiated_cell(
                    "heavy_worker", "heavy", ["env.work"], ["cell.work.b"], code_b, smoke_b,
                    "heavy", tier="cell", spawn_tokens=8000,
                )
                _, lean = rt.mount_differentiated_cell(
                    "lean_worker", "lean", ["env.work"], ["cell.work.a"], code_a, smoke_a,
                    "lean", tier="cell", spawn_tokens=0,
                )
                # Give both invocations and surplus energy
                for i in range(2):
                    rt.ingest_signal(Signal("env.work", "env:test", {"n": i}))
                rt.metabolism.adjust(rt.store.get_cell(heavy.cell_id), 4.0, "test_boost")
                rt.metabolism.adjust(rt.store.get_cell(lean.cell_id), 4.0, "test_boost")

                # Low-cost lean worker MUST be selected ahead of high-token heavy worker
                cands = rt.metabolism.select_mitosis_candidates(max_count=1)
                self.assertEqual(len(cands), 1)
                self.assertEqual(cands[0].cell_id, lean.cell_id)

                ok_rep, clone = rt.replicate_cell(lean.cell_id)
                self.assertTrue(ok_rep and isinstance(clone, CellRecord))
                self.assertEqual(clone.spawn_tokens, 0)
                self.assertEqual(clone.generation, lean.generation + 1)

                # Send 4 concurrent signals: lean parent + clone split them 2/2 (no duplicate cell.work.a),
                # while distinct species heavy_worker still receives all 4!
                before_lean = rt.store.get_cell(lean.cell_id).invocations
                before_heavy = rt.store.get_cell(heavy.cell_id).invocations
                for n in range(10, 14):
                    rt.ingest_signal(Signal("env.work", "env:test", {"n": n}))

                self.assertEqual(rt.store.get_cell(lean.cell_id).invocations - before_lean, 2)
                self.assertEqual(rt.store.get_cell(clone.cell_id).invocations, 2)
                self.assertEqual(rt.store.get_cell(heavy.cell_id).invocations - before_heavy, 4)
                emitted_a = [
                    s for s in rt.store.recent_signals(limit=40, topic="cell.work.a")
                    if s["payload"]["n"] >= 10
                ]
                self.assertEqual(len(emitted_a), 4)  # Exactly 4, zero duplication!
            finally:
                rt.close()

    def test_stateful_organ_internal_cross_tier_loop_and_memory_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # Stateful L3 organ remembers recurring topics in 8KB state and emits internal.attention
                organ_code = (
                    "def handle(signal, state):\n"
                    "    tag = str(signal['payload'].get('tag', ''))\n"
                    "    counts = dict(state.get('counts', {}))\n"
                    "    counts[tag] = counts.get(tag, 0) + 1\n"
                    "    new_state = {'counts': counts}\n"
                    "    events = []\n"
                    "    if counts[tag] >= 2:\n"
                    "        events.append({'topic': 'internal.attention', 'payload': {'focus': tag, 'hits': counts[tag]}})\n"
                    "        events.append({'topic': 'user.digest', 'payload': {'title': '趋势:' + tag, 'body': str(counts[tag]), 'severity': 'medium'}})\n"
                    "    return (events, new_state)\n"
                )
                tissue_code = (
                    "def handle(signal, state):\n"
                    "    focus = signal['payload'].get('focus')\n"
                    "    new_state = {'last_focus': focus}\n"
                    "    return ([{'topic': 'tissue.tuned', 'payload': {'focus': focus}}], new_state)\n"
                )
                ok_o, organ = rt.mount_differentiated_cell(
                    "memory_organ", "stateful L3", ["tissue.ai.curated"], ["internal.attention", "user.digest"],
                    organ_code,
                    [{"signal": Signal("tissue.ai.curated", "t", {"tag": "agent"}).to_dict(), "state": {"counts": {"agent": 1}}, "expect_topics": ["internal.attention", "user.digest"]}],
                    "stateful organ", tier="organ",
                )
                ok_t, tissue = rt.mount_differentiated_cell(
                    "tuned_tissue", "L2 listening internal", ["internal.attention"], ["tissue.tuned"],
                    tissue_code,
                    [{"signal": Signal("internal.attention", "t", {"focus": "agent", "hits": 2}).to_dict(), "expect_topics": ["tissue.tuned"]}],
                    "cross-tier listener", tier="tissue",
                )
                self.assertTrue(ok_o and isinstance(organ, CellRecord))
                self.assertTrue(ok_t and isinstance(tissue, CellRecord))
                base_rate = organ.metabolic_rate

                # Signal 1: stored in state, no recurring trend yet
                rt.ingest_signal(Signal("tissue.ai.curated", "env:test", {"tag": "agent"}))
                self.assertEqual(rt.store.list_outputs(), [])
                o_after_1 = rt.store.get_cell(organ.cell_id)
                self.assertGreater(o_after_1.state_bytes, 0)
                self.assertGreater(o_after_1.metabolic_rate, base_rate)

                # Signal 2: organ recalls previous signal -> emits internal.attention -> tissue receives & stores state
                rt.ingest_signal(Signal("tissue.ai.curated", "env:test", {"tag": "agent"}))
                self.assertEqual(len(rt.store.list_outputs()), 1)
                t_after = rt.store.get_cell(tissue.cell_id)
                self.assertIn("agent", t_after.state_json)
            finally:
                rt.close()

    def test_signal_bus_concurrent_mount_unmount_and_bounded_rr(self) -> None:
        bus = SignalBus()
        errors: list[Exception] = []
        stop = threading.Event()

        def mutator() -> None:
            try:
                for i in range(120):
                    cid = f"cell_{i % 12}"
                    bus.mount(cid, ["env.concurrent.*"], lambda _s: [], pool_key=f"pool:{i % 4}")
                    if i % 3 == 0:
                        bus.rewire(cid, ["env.concurrent.*", "cell.extra"])
                    if i % 2 == 0:
                        bus.unmount(cid)
            except Exception as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                stop.set()

        def drainer() -> None:
            try:
                n = 0
                while not stop.is_set() or n < 80:
                    bus.publish(Signal(f"env.concurrent.t{n % 20}", "env:test", {"n": n}))
                    bus.drain(max_steps=32)
                    n += 1
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        t1 = threading.Thread(target=mutator)
        t2 = threading.Thread(target=drainer)
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        self.assertEqual(errors, [])

        # Unmounting last member of a pool cleans up _rr; _env_rr stays capped
        bus.mount("a", ["env.*"], lambda _s: [], pool_key="ephemeral:pool")
        bus.mount("b", ["env.*"], lambda _s: [], pool_key="other:pool")
        for idx in range(MAX_ENV_RR_TOPICS + 40):
            bus._select_dispatch_targets(f"env.topic.{idx}", "env:src")
        self.assertLessEqual(len(bus._env_rr), MAX_ENV_RR_TOPICS)
        bus.unmount("a")
        self.assertNotIn("ephemeral:pool", bus._rr)

    def test_runtime_evicts_caches_on_apoptosis_and_bounds_emit_and_symbolic_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                code = (
                    "def handle(signal):\n"
                    "    return [{'topic': 'cell.out.v', 'payload': {'title': str(signal['payload'].get('k'))}}]\n"
                )
                ok, cell = rt.mount_differentiated_cell(
                    "evict_probe", "probe", ["env.probe"], ["cell.out.v"], code,
                    [{"signal": Signal("env.probe", "t", {"k": 1}).to_dict(), "expect_topics": ["cell.out.v"]}],
                    "test cache eviction", tier="cell",
                )
                self.assertTrue(ok and isinstance(cell, CellRecord))
                rt.ingest_signal(Signal("env.probe", "env:test", {"k": "first"}))
                self.assertIn(cell.cell_id, rt._code_cache)
                self.assertIn(cell.cell_id, rt._recent_input_keys)

                # Apoptosis must evict both code and input novelty caches
                self.assertTrue(rt.apoptose_cell(cell.cell_id, "test_evict"))
                self.assertNotIn(cell.cell_id, rt._code_cache)
                self.assertNotIn(cell.cell_id, rt._recent_input_keys)

                # Emission novelty topic map stays bounded at <= 256 topics
                for i in range(300):
                    rt._compute_emission_novelty(f"cell.topic.{i}", {"title": f"msg_{i}"})
                self.assertLessEqual(len(rt._recent_emit_keys), 256)

                # EgglogSymbolicBrain Dedup is thread-safe and evicts oldest deterministically
                brain = EgglogSymbolicBrain(rt)
                pipe = '(EmitDigest (Dedup (Raw "env.test")) "info")'
                res1 = brain.execute_pipeline(pipe, {"title": "dup_item", "url": "https://example.com/1"})
                res2 = brain.execute_pipeline(pipe, {"title": "dup_item", "url": "https://example.com/1"})
                self.assertFalse(res1["dropped"])
                self.assertTrue(res2["dropped"])

                # Fill past 2000 entries -> oldest ("dup_item") is deterministically evicted
                for i in range(2005):
                    brain.execute_pipeline(pipe, {"title": f"item_{i}", "url": f"https://example.com/n/{i}"})
                self.assertLessEqual(len(brain._seen_dedup), 2000)
                res3 = brain.execute_pipeline(pipe, {"title": "dup_item", "url": "https://example.com/1"})
                self.assertFalse(res3["dropped"])
            finally:
                rt.close()


    def test_parallel_sensor_polling_and_fault_isolation(self) -> None:
        import time as _time
        from smart_cell.sensors import BaseSensor

        class _SlowSensor(BaseSensor):
            def __init__(self, sid: str, delay: float, boom: bool = False) -> None:
                self.sensor_id = sid
                self._delay = delay
                self._boom = boom

            def poll(self):
                _time.sleep(self._delay)
                if self._boom:
                    raise RuntimeError("simulated sensor outage")
                return [Signal(f"env.par.{self.sensor_id}", self.sensor_id, {"ok": True})]

        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                for i in range(4):
                    rt.register_sensor(_SlowSensor(f"s{i}", 0.15, boom=(i == 1)))
                t0 = _time.perf_counter()
                sigs = rt.collect_sensor_signals()
                elapsed = _time.perf_counter() - t0
                # 4 sensors x 0.15s in parallel MUST finish well under 0.45s (serial would be >=0.60s)
                self.assertLess(elapsed, 0.45)
                # Failing sensor s1 is isolated; the other 3 healthy sensors still emit!
                self.assertEqual(len(sigs), 3)
            finally:
                rt.close()


    def test_feedback_vote_flip_is_net_one_vote_and_idempotent(self) -> None:
        import time as _time
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MetabolicConfig(
                initial_energy=12.0,
                basal_decay=0.0,
                positive_feedback_reward=4.0,
                negative_feedback_penalty=4.0,
            )
            rt = CellRuntime(tmp, metabolic_config=cfg)
            try:
                code = "def handle(signal):\n return [{'topic': 'user.digest', 'payload': {'title': 'x', 'body': 'y', 'severity': 'info'}}]\n"
                ok1, l1 = rt.mount_differentiated_cell(
                    "fb_organ", "fb", ["tissue.fb"], ["user.digest"], code,
                    [{"signal": Signal("tissue.fb", "t", {}).to_dict(), "expect_topics": ["user.digest"]}],
                    "test", tier="organ",
                )
                self.assertTrue(ok1 and isinstance(l1, CellRecord))
                rt.ingest_signal(Signal("tissue.fb", "env:test", {}))
                out_id = rt.store.list_outputs()[0].output_id
                e0 = rt.store.get_cell(l1.cell_id).energy

                # 1) First +1 applies +4.0 E and positive_feedback=1
                ok, affected = rt.submit_feedback(out_id, +1, "useful")
                self.assertTrue(ok and affected)
                c = rt.store.get_cell(l1.cell_id)
                self.assertAlmostEqual(c.energy, e0 + 4.0, places=3)
                self.assertEqual(c.positive_feedback, 1)

                # 2) Flip to -1 reverts the +4.0 then applies -4.0 -> net -4.0 from baseline
                ok, affected = rt.submit_feedback(out_id, -1, "noise after all")
                self.assertTrue(ok and affected)
                c = rt.store.get_cell(l1.cell_id)
                self.assertAlmostEqual(c.energy, e0 - 4.0, places=3)
                self.assertEqual(c.positive_feedback, 0)
                self.assertEqual(c.negative_feedback, 1)

                # 3) Repeating the SAME verdict (-1) is an idempotent no-op
                ok, affected = rt.submit_feedback(out_id, -1, "noise again")
                self.assertFalse(ok)
                c = rt.store.get_cell(l1.cell_id)
                self.assertAlmostEqual(c.energy, e0 - 4.0, places=3)
                self.assertEqual(rt.store.get_feedback_verdict(out_id), -1)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
