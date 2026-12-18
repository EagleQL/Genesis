from __future__ import annotations

import tempfile
import unittest

from smart_cell.runtime import CellRuntime
from smart_cell.symbolic_engine import EgglogSymbolicBrain
from smart_cell.types import CellRecord, Signal


class SymbolicEgglogBrainTests(unittest.TestCase):
    def test_egraph_algebraic_optimization_and_cost_hoisting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                brain = EgglogSymbolicBrain(rt)
                # Redundant nested Dedup/Clean + expensive FetchBody placed BEFORE Dedup/FilterNovel
                messy = '(EmitDigest (Dedup (Dedup (FilterNovel (FetchBody (Clean (Clean (Raw "env.world")))) 60))) "info")'
                opt = brain.optimize_pipeline_egraph(messy)
                self.assertTrue(opt["ok"])
                self.assertTrue(opt["changed"])
                # Rust egglog eliminates duplicate Dedup/Clean AND hoists Dedup & FilterNovel BEFORE FetchBody!
                self.assertNotIn("(Dedup (Dedup", opt["optimized"])
                self.assertNotIn("(Clean (Clean", opt["optimized"])
                self.assertLess(opt["optimized"].index("FetchBody"), opt["optimized"].index("Dedup"))
                self.assertGreater(opt["egraph_cost"], 0)
            finally:
                rt.close()

    def test_egraph_proves_algebraic_equivalence_and_converges_pipelines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                brain = EgglogSymbolicBrain(rt)
                pipe_a = '(EmitDigest (Dedup (FetchBody (Clean (Raw "news")))) "info")'
                pipe_b = '(EmitDigest (FetchBody (Dedup (Dedup (Clean (Clean (Raw "news")))))) "info")'
                eq = brain.check_pipelines_equivalent(pipe_a, pipe_b)
                self.assertTrue(eq["equivalent"], str(eq))
                self.assertIsNotNone(eq["shared_canonical"])
            finally:
                rt.close()

    def test_system2_verdict_compiles_to_datalog_and_synthesizes_0token_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # Fake SSRF-safe article fetcher returning rich HTML body
                def _fake_fetch(url: str) -> bytes:
                    return (
                        "<html><body><h1>BBC深度报道</h1>"
                        "<p>看点一：自主符号引擎通过等式饱和消除了80%的重复计算。</p>"
                        "<p>看点二：本地Datalog规则将单次大模型反馈永久编译为毫秒级本地逻辑。</p>"
                        "<p>看点三：无需GPU即可在纯CPU容器内完成多跳推理与程序合成。</p>"
                        "<p>看点四：仅在遇到全新未知领域时才按需唤醒外脑大模型。</p>"
                        "</body></html>"
                    ).encode("utf-8")

                brain = EgglogSymbolicBrain(rt, fetcher=_fake_fetch, cooldown_sec=0.0)

                # 1) Compile a real negative LLM verification critique into permanent egglog Datalog facts!
                facts = brain.compile_verdict_to_fact(
                    organism_id="org_prime",
                    score=-0.54,
                    verdict_zh="该产出仅为BBC新闻标题的复述，无摘要、无分析、无四大看点的实质展开，同质重复",
                    hint_zh="抓取并摘要BBC原文四大看点要点",
                    backend="tracker_llm",
                )
                self.assertGreaterEqual(len(facts), 2)

                # 2) Run pure Rust egglog Datalog deduction + homoiconic S-expr synthesis + E-Graph simplification!
                res = brain.run_reasoning_and_synthesis(owner_focus_guild="omnivore_feeder", force=True)
                self.assertTrue(res["ok"], str(res))
                self.assertGreaterEqual(res["directives_deduced"], 2)
                self.assertGreaterEqual(res["pipelines_upgraded"], 1)

                prime = rt.store.get_organism("org_prime")
                pipe = (prime.traits or {}).get("egglog_pipeline", "")
                self.assertIn("FetchBody", pipe)
                self.assertIn("ExtractBullets", pipe)
                self.assertIn("FilterNovel", pipe)
                self.assertIn("CrossCorrelate", pipe)
                self.assertIn("ScoreOwner", pipe)

                # 3) Execute the synthesized S-expression pipeline locally at 0 tokens / 0 GPU!
                exec_res = brain.execute_pipeline(
                    pipe,
                    {"title": "BBC四大看点：自主符号AI新突破", "url": "https://bbc.example.com/news/1"},
                    recent_signals=[{"payload": {"title": "自主符号AI引擎在边缘容器落地"}}],
                )
                self.assertTrue(exec_res["ok"])
                self.assertFalse(exec_res["dropped"])
                self.assertEqual(exec_res["tokens_used"], 0)
                out = exec_res["output"]
                self.assertEqual(len(out["bullets"]), 4)
                self.assertIn("看点一", out["digest_body"])
                self.assertIn("跨事件关联", out["digest_body"])
            finally:
                rt.close()

    def test_closed_loop_runtime_output_takeover_and_llm_rule_teaching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                def _fake_fetch(url: str) -> bytes:
                    return (
                        "<html><body>"
                        "<p>要点A：Rust egglog 符号引擎零 Token 接管了真实摘要产出链路。</p>"
                        "<p>要点B：原文正文抓取与四要点提炼直接替代了空洞的标题复述。</p>"
                        "<p>要点C：所有特权 LLM 教导的新规则都会先通过隔离 E-Graph 沙盒校验。</p>"
                        "</body></html>"
                    ).encode("utf-8")

                brain = EgglogSymbolicBrain(rt, fetcher=_fake_fetch, cooldown_sec=0.0)
                rt.symbolic_enricher = brain.enrich_output_payload

                # 1) Mount an L1->L2->L3 chain that ONLY emits a shallow headline (no body!)
                code_l1 = "def handle(s):\n    return [{'topic': 'cell.raw.news', 'payload': {'title': s['payload'].get('title', '')}}]\n"
                code_l2 = "def handle(s):\n    return [{'topic': 'tissue.cur.news', 'payload': {'title': s['payload'].get('title', '')}}]\n"
                code_l3 = "def handle(s):\n    return [{'topic': 'user.digest', 'payload': {'title': s['payload'].get('title', ''), 'body': s['payload'].get('title', ''), 'severity': 'info'}}]\n"
                rt.mount_differentiated_cell("c1", "c1", ["env.world.google_news"], ["cell.raw.news"], code_l1, [{"signal": Signal("env.world.google_news", "t", {"title": "s"}).to_dict(), "expect_topics": ["cell.raw.news"]}], "t", tier="cell", organism_id="org_prime")
                rt.mount_differentiated_cell("t1", "t1", ["cell.raw.news"], ["tissue.cur.news"], code_l2, [{"signal": Signal("cell.raw.news", "t", {"title": "s"}).to_dict(), "expect_topics": ["tissue.cur.news"]}], "t", tier="tissue", organism_id="org_prime")
                rt.mount_differentiated_cell("o1", "o1", ["tissue.cur.news"], ["user.digest"], code_l3, [{"signal": Signal("tissue.cur.news", "t", {"title": "s"}).to_dict(), "expect_topics": ["user.digest"]}], "t", tier="organ", organism_id="org_prime")

                # 2) Teach egglog a brand-new rule via LLM guidance (with sandbox safety check!)
                bad = brain.validate_and_install_rule('(delete (org_verdict "a" "b" 0))')
                self.assertFalse(bad["ok"])
                taught = brain.synthesize_rule_from_llm_guidance(
                    "org_prime",
                    "需要抓取原文正文并提炼结构化深度要点，不能只复述标题",
                    source="llm_tracker_privileged",
                )
                self.assertTrue(taught["ok"], str(taught))
                self.assertEqual(brain.total_llm_rules_taught, 1)

                # Run 0-token symbolic reasoning -> newly taught rule upgrades Prime's egglog_pipeline!
                syn = brain.run_reasoning_and_synthesis(force=True)
                self.assertTrue(syn["ok"])
                prime_pipe = (rt.store.get_organism("org_prime").traits or {}).get("egglog_pipeline", "")
                self.assertIn("FetchBody", prime_pipe)
                self.assertIn("ExtractBullets", prime_pipe)

                # 3) Ingest a real env.world.google_news signal with URL -> L3 emits shallow headline,
                #    but closed-loop egglog_enricher recovers URL from trace, fetches body, extracts bullets at 0 tokens!
                rt.ingest_signal(Signal(
                    "env.world.google_news",
                    "env:test",
                    {"title": "BBC重磅报道", "url": "https://bbc.example.com/article/42"},
                ))
                outs = rt.store.list_outputs(limit=5)
                self.assertEqual(len(outs), 1)
                self.assertIn("要点A", outs[0].body)
                self.assertIn("要点B", outs[0].body)
                self.assertEqual(outs[0].payload.get("egglog_tokens"), 0)
                self.assertEqual(brain.total_outputs_enriched, 1)
            finally:
                rt.close()

    def test_cross_organism_gene_crossover_and_domain_failure_backoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                from smart_cell.speciation import SpeciationEngine
                code = "def handle(s):\n    return [{'topic': 'cell.x', 'payload': {}}]\n"
                smoke = [{"signal": Signal("env.x", "t", {}).to_dict(), "expect_topics": ["cell.x"]}]
                _, c1 = rt.mount_differentiated_cell("c1", "c1", ["env.x"], ["cell.x"], code, smoke, "t", tier="cell", organism_id="org_prime")
                spec = SpeciationEngine(rt, enabled=True, cooldown_sec=0.0)
                sp2 = spec.speciate(founder_cell_id=c1.cell_id, force=True)
                org2_id = sp2["organism"]["organism_id"]

                # Give Prime a rich pipeline and Org2 a primitive one
                prime = rt.store.get_organism("org_prime")
                prime.traits = {**(prime.traits or {}), "egglog_pipeline": '(EmitDigest (ExtractBullets (FetchBody (Dedup (Clean (Raw "env.all")))) 4) "info")'}
                rt.store.save_organism(prime)
                org2 = rt.store.get_organism(org2_id)
                org2.traits = {**(org2.traits or {}), "egglog_pipeline": '(EmitDigest (Dedup (Raw "env.world")) "info")'}
                rt.store.save_organism(org2)

                fetch_calls = {"n": 0}
                def _failing_fetch(url: str) -> bytes:
                    fetch_calls["n"] += 1
                    raise TimeoutError("paywalled host timeout")

                brain = EgglogSymbolicBrain(rt, fetcher=_failing_fetch)
                cx = brain.crossover_organism_pipelines(donor_org_id="org_prime", recipient_org_id=org2_id)
                self.assertTrue(cx["ok"], str(cx))
                self.assertEqual(cx["op_grafted"], "FetchBody")
                self.assertIn("FetchBody", cx["pipeline"])
                self.assertEqual(brain.total_crossovers, 1)

                # After 3 consecutive failures on the same host, 4th FetchBody skips via domain_backoff without calling network!
                for i in range(4):
                    res = brain.execute_pipeline(
                        '(EmitDigest (FetchBody (Raw "env.world")) "info")',
                        {"title": f"art {i}", "url": "https://flaky.example.com/p/" + str(i)},
                    )
                self.assertEqual(fetch_calls["n"], 3)
                self.assertTrue(any("domain_backoff:flaky.example.com" in t for t in res["trace"]))
            finally:
                rt.close()

    def test_fetch_body_strips_css_nav_boilerplate_and_correlate_dedups_self(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                noisy_html = (
                    "<html><head><style>.hero { font-size: 16px; display: flex; }</style></head>"
                    "<body><header><nav>Skip to content Navigation Menu Sign in Sign up</nav></header>"
                    "<article><p>.btn { color: red; padding: 8px; }</p>"
                    "<p>核心进展：量子纠错芯片实现千比特逻辑稳定性突破，错误率下降一个数量级。</p>"
                    "<p>工程影响：新架构可在室温边缘服务器部署轻量级符号推理验证器。</p></article>"
                    "<footer>All rights reserved Privacy Policy</footer></body></html>"
                ).encode("utf-8")
                brain = EgglogSymbolicBrain(rt, fetcher=lambda u: noisy_html)
                res = brain.execute_pipeline(
                    '(EmitDigest (CrossCorrelate (ExtractBullets (FetchBody (Raw "env.world")) 4)) "info")',
                    {
                        "title": "[BBC] 量子纠错芯片实现突破",
                        "summary": "{'organism': 'Prime', 'title': '量子纠错芯片实现突破', 'summary': '原始摘要'}",
                        "url": "https://news.example.com/quantum-1",
                    },
                    recent_signals=[
                        {"payload": {"title": "[广域游牧体 G11#289] [BBC] 量子纠错芯片实现突破"}},  # self-duplicate MUST be ignored!
                        {"payload": {"title": "[ArXiv] 量子纠错芯片与符号验证器联合基准发布"}},       # distinct real correlation!
                    ],
                )
                out = res["output"]
                body = out["digest_body"]
                self.assertIn("量子纠错芯片实现千比特逻辑稳定性突破", body)
                self.assertNotIn("Skip to content", body)
                self.assertNotIn("font-size", body)
                self.assertNotIn("{'organism'", body)
                # Self-duplicate with species prefix MUST NOT appear in related, while true ArXiv correlation DOES!
                self.assertEqual(len(out["related"]), 1)
                self.assertIn("联合基准发布", out["related"][0])

                # Round 2 check: internal organism lifecycle & bot self-echoes are filtered cleanly from user.digest
                prime = rt.store.get_organism("org_prime")
                prime.traits = {**(prime.traits or {}), "egglog_pipeline": '(EmitDigest (Dedup (Raw "env.all")) "info")'}
                rt.store.save_organism(prime)
                self.assertIsNone(brain.enrich_output_payload(Signal("user.digest", "o1", {"title": "env.organism.extinct", "body": "env.organism.extinct"})))
                self.assertIsNone(brain.enrich_output_payload(Signal("user.digest", "o1", {"title": "[GitHub Create] foo/bar", "body": "dependabot[bot] -> foo/bar"})))
                self.assertIsNone(brain.enrich_output_payload(Signal("user.digest", "o1", {"title": "已合成并写入受限知识简报 notes/brief_1.md", "body": "ok"})))
                # Round 9 check: calm price/weather routine snapshots are filtered even for newborn organisms without own pipeline,
                # AND newborn organisms inherit Prime's canonical egglog pipeline automatically!
                from smart_cell.types import CellTier, OrganismRecord
                rt.store.save_organism(OrganismRecord(organism_id="org_newborn", name="新生幼体", species_code="frontier_nomad", stem_goal="test", parent_organism_id="org_prime", traits={}))
                rt.mount_differentiated_cell(
                    name="nb_out", role="nb", subscribes=["tissue.x"], emits=["user.digest"],
                    code="def handle(s): return [{'topic':'user.digest','payload':{'title':'x'}}]",
                    smoke_tests=[{"signal": {"topic": "tissue.x", "payload": {}}, "expect_min_events": 1}],
                    rationale="nb", tier=CellTier.ORGAN.value, organism_id="org_newborn",
                )
                nb_cid = [c.cell_id for c in rt.store.alive_cells() if c.name == "nb_out"][0]
                self.assertIsNone(brain.enrich_output_payload(Signal("user.digest", nb_cid, {"title": "[行情电感] NEAR $2.50", "body": "平稳巡检 · 24h 涨跌幅 -0.78%"})))
                nb_res = brain.enrich_output_payload(Signal("user.digest", nb_cid, {"title": "AI Agent Runtime", "body": "热度 95", "url": "https://example.com/news/1"}))
                self.assertIsNotNone(nb_res)
                self.assertEqual(nb_res.get("egglog_tokens"), 0)
            finally:
                rt.close()


    def test_default_pipeline_includes_fetch_and_bullets_for_zero_token_enrichment(self) -> None:
        """Newborn organisms with NO stored pipeline must still get 0-token enrichment via the
        canonical default pipeline (FetchBody + ExtractBullets), not a bare Clean+Dedup passthrough."""
        from smart_cell.symbolic_engine import default_pipeline_for_organism
        with tempfile.TemporaryDirectory() as tmp:
            rt = CellRuntime(tmp)
            try:
                # 1) Default pipeline must include FetchBody + ExtractBullets
                for guild in ("omnivore_feeder", "web_feeder", "system_feeder", "human_work_feeder", "game_feeder"):
                    pipe = default_pipeline_for_organism("org_test", guild)
                    self.assertIn("FetchBody", pipe, f"guild={guild} missing FetchBody")
                    self.assertIn("ExtractBullets", pipe, f"guild={guild} missing ExtractBullets")
                    self.assertIn("Dedup", pipe, f"guild={guild} missing Dedup")

                # 2) enrich_output_payload on an organism with NO stored pipeline still enriches
                def _fake_fetch(url: str) -> bytes:
                    return (
                        "<html><body>"
                        "<p>核心要点甲：零Token符号管道为新生生命体即时赋能正文抓取与要点提炼。</p>"
                        "<p>核心要点乙：无需等待LLM验证反馈，默认管道已内建结构化增强能力。</p>"
                        "</body></html>"
                    ).encode("utf-8")

                brain = EgglogSymbolicBrain(rt, fetcher=_fake_fetch, cooldown_sec=0.0)
                rt.symbolic_enricher = brain.enrich_output_payload

                # Mount a newborn organism with empty traits (no egglog_pipeline stored)
                from smart_cell.types import CellTier, OrganismRecord
                rt.store.save_organism(OrganismRecord(
                    organism_id="org_newborn2", name="新生幼体2", species_code="frontier_nomad",
                    stem_goal="test", parent_organism_id=None, traits={},
                ))
                rt.mount_differentiated_cell(
                    name="nb2_out", role="nb2", subscribes=["tissue.y"], emits=["user.digest"],
                    code="def handle(s): return [{'topic':'user.digest','payload':{'title':'t','body':'t','url':'https://news.example.com/article/99'}}]",
                    smoke_tests=[{"signal": {"topic": "tissue.y", "payload": {}}, "expect_min_events": 1}],
                    rationale="nb2", tier=CellTier.ORGAN.value, organism_id="org_newborn2",
                )
                nb2_cid = [c.cell_id for c in rt.store.alive_cells() if c.name == "nb2_out"][0]

                res = brain.enrich_output_payload(Signal(
                    "user.digest", nb2_cid,
                    {"title": "测试文章标题", "body": "测试文章标题", "url": "https://news.example.com/article/99"},
                ))
                self.assertIsNotNone(res, "newborn organism with no stored pipeline must still enrich")
                self.assertEqual(res.get("egglog_tokens"), 0)
                self.assertIn("核心要点甲", res["body"])
                self.assertIn("核心要点乙", res["body"])
                self.assertEqual(brain.total_outputs_enriched, 1)
            finally:
                rt.close()


if __name__ == "__main__":
    unittest.main()
