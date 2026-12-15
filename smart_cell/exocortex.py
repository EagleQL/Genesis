from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

from .agency import OrganismAgency
from .explorer import OrganismExplorer
from .llm import GeminiBrain, OpenAICompatBrain, estimate_cost_usd, is_free_provider
from .runtime import CellRuntime
from .stem import StemCell
from .types import CellRecord, CellStatus, Signal, TokenUsage


ECOSYSTEM_SEASONS: tuple[dict[str, Any], ...] = (
    {
        "code": "bloom",
        "emoji": "🌸",
        "name_zh": "丰饶绽放季 (Bloom)",
        "name_en": "Bloom Season",
        "desc_zh": "信息营养充沛，鼓励生物体繁衍扩张、形态多样性变异与外部探索",
        "desc_en": "Abundant signal nutrients favoring reproduction and morphological diversification",
        "color": "#3fb950",
    },
    {
        "code": "equilibrium",
        "emoji": "🌿",
        "name_zh": "共生稳态季 (Equilibrium)",
        "name_en": "Symbiotic Equilibrium",
        "desc_zh": "物种间互利共生与水平基因交流活跃，适合多生物体协同执行人类委托任务",
        "desc_en": "Deep mutualistic symbiosis and cooperative multi-organism mission delivery",
        "color": "#2dd4bf",
    },
    {
        "code": "storm",
        "emoji": "⛈",
        "name_zh": "高熵风暴季 (Information Storm)",
        "name_en": "Information Storm",
        "desc_zh": "环境信号高频涌动，触发细胞趋化迁移、DNA 掠夺与新物种分化",
        "desc_en": "High-entropy signal surges driving chemotaxis, HGT, and rapid speciation",
        "color": "#f0883e",
    },
    {
        "code": "winter",
        "emoji": "❄️",
        "name_zh": "严冬筛选季 (Selection Winter)",
        "name_en": "Selection Winter",
        "desc_zh": "代谢选择压收紧，优先保留低耗能细胞、内共生复合体与人类高评分物种",
        "desc_en": "Tightened metabolic pressure favoring frugal cells, endosymbionts, and human-valued species",
        "color": "#79c0ff",
    },
)


def current_ecosystem_season(ts: float | None = None) -> dict[str, Any]:
    now = ts if ts is not None else time.time()
    # Natural 15-minute season cycle so user observes real ecological tides over an hour
    idx = int(now // 900) % len(ECOSYSTEM_SEASONS)
    rem_sec = int(900 - (now % 900))
    return {
        **ECOSYSTEM_SEASONS[idx],
        "next_change_sec": rem_sec,
    }


def _extract_search_keywords(text: str) -> str:
    ascii_words = re.findall(r"[A-Za-z][A-Za-z0-9._-]{1,24}", text)
    if ascii_words:
        return " ".join(ascii_words[:4])
    low = text.lower()
    if any(k in low for k in ("安全", "漏洞", "攻击")):
        return "AI security vulnerability"
    if any(k in low for k in ("智能体", "agent", "模型", "开源")):
        return "AI agent open source"
    if any(k in low for k in ("芯片", "算力", "硬件")):
        return "AI hardware GPU"
    return "artificial intelligence breakthrough"


def build_gemini_generate_url(base_url: str, model: str) -> str:
    """Assemble a canonical Gemini `/v1beta/models/<model>:generateContent` URL without duplicating `/v1beta`."""
    clean_base = base_url.strip().rstrip("/")
    for suffix in ("/v1beta", "/v1"):
        if clean_base.endswith(suffix):
            clean_base = clean_base[: -len(suffix)].rstrip("/")
            break
    clean_model = model.strip().lstrip("/")
    model_path = clean_model if clean_model.startswith("models/") else f"models/{clean_model}"
    return f"{clean_base}/v1beta/{model_path}:generateContent"


class ExocortexMissionEngine:
    """Human-delegated task marketplace & LLM Exocortex fallback.
    Aligns Darwinian survival directly with usefulness to the human user:
    - Organisms bid/collaborate (including symbiotic partners) on real human tasks;
    - Uses real gathered colony signals + optional live internet search;
    - Escalates to Gemini LLM as a high-wisdom Exocortex when within hourly USD budget,
      gracefully falling back to multi-organism deterministic synthesis when budget-degraded;
    - Persists real Markdown deliverables into organism_workspace and rewards/penalizes
      participating organisms based on human rating!
    """

    def __init__(
        self,
        runtime: CellRuntime,
        stem: StemCell,
        agency: OrganismAgency,
        explorer: OrganismExplorer,
        exocortex_call_fn: Any | None = None,
    ) -> None:
        self.runtime = runtime
        self.stem = stem
        self.agency = agency
        self.explorer = explorer
        self._exocortex_call_fn = exocortex_call_fn

    def handle_organism_query(self, signal: Signal) -> list[dict[str, Any]]:
        """Answers strategic doubts/questions from organisms to optimize their behavior.
        Strictly rate-limited to prevent abuse (max 1 call per organism per 20 minutes).
        """
        payload = signal.payload or {}
        query = payload.get("query")
        cell_id = signal.source
        if not query or not isinstance(query, str) or not cell_id:
            return []

        # 1. Check rate limit in store (low-frequency exocortex queries)
        now = time.time()
        last_ts = self.runtime.store.get_kv(f"last_query_ts:{cell_id}", 0.0)
        if (now - float(last_ts)) < 1200.0:  # 20 minutes cooldown
            return []

        # 2. Construct specific reasoning prompt
        cell = self.runtime.store.get_cell(cell_id)
        if not cell:
            return []

        prompt = (
            f"你正在为「造物 · Genesis」生态圈中的一个细胞实体（ID: {cell_id}, 名称: {cell.name}, 角色: {cell.role}）提供智力咨询。\n"
            f"该细胞遇到了以下疑问或需要行为优化建议：\n"
            f"--- 疑问内容 ---\n{query}\n----------------\n\n"
            "请基于该细胞的职责、上下游订阅关系以及当前的生存现状，给出一份简练、深刻且具有启发性的中文建议（≤300字）。\n"
            "帮助它优化其处理逻辑、提高信号产出质量或降低不必要的能耗。禁止废话，直击痛点。"
        )

        # 3. Call exocortex (bypass evolution quota check if it's a strategic query, but still recorded)
        # Note: We use a dedicated internal method that doesn't check quota if it's high-merit,
        # but here we'll just use the standard call as it's already recorded.
        res = self._call_gemini_exocortex(prompt)
        if not res:
            return []

        text, usage = res
        self.runtime.store.set_kv(f"last_query_ts:{cell_id}", now)

        return [{
            "topic": "internal.organism.insight",
            "payload": {
                "target_cell": cell_id,
                "query": query,
                "insight": text,
                "usage": {
                    "total_tokens": usage.total_tokens,
                    "latency_ms": usage.latency_ms
                }
            }
        }]

    def handle(self, signal: Signal) -> list[dict[str, Any]]:
        if signal.topic == "cell.query.reasoning":
            return self.handle_organism_query(signal)
        return []

    def _call_gemini_exocortex(
        self, prompt_text: str
    ) -> tuple[str, TokenUsage] | None:
        if self._exocortex_call_fn is not None:
            return self._exocortex_call_fn(prompt_text)

        brain = self.stem.brain
        if not isinstance(brain, (GeminiBrain, OpenAICompatBrain)):
            return None
        quota = self.stem.quota_status()
        if quota.get("degraded"):
            return None

        sys_prompt = (
            "你是「造物 · Genesis」多生命体生态圈的高级外脑（Exocortex）。"
            "当底层细胞群与器官收集完信息后，你负责整合推理并产出高质量、结构化、可直接执行的中文交付报告。"
            "禁止编造未提供的来源；紧扣人类委托目标，给出清晰结论与可执行下一步。"
        )

        if isinstance(brain, OpenAICompatBrain):
            body = {
                "model": brain.model,
                "temperature": 0.3,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": prompt_text},
                ],
            }
            headers = {"Content-Type": "application/json"}
            if brain.api_key:
                headers["Authorization"] = f"Bearer {brain.api_key}"
            req = urllib.request.Request(
                f"{brain.base_url}/chat/completions",
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=25.0) as resp:
                    raw = json.loads(resp.read().decode("utf-8"))
            except Exception:
                return None
            latency_ms = int((time.monotonic() - t0) * 1000)
            choices = raw.get("choices") if isinstance(raw, dict) else []
            if not isinstance(choices, list) or not choices:
                return None
            msg = choices[0].get("message") if isinstance(choices[0], dict) else {}
            text = msg.get("content", "").strip() if isinstance(msg, dict) else ""
            if not text:
                return None
            usage_dict = raw.get("usage") or {}
            in_tok = int(usage_dict.get("prompt_tokens") or 0)
            out_tok = int(usage_dict.get("completion_tokens") or 0)
            tot_tok = int(usage_dict.get("total_tokens") or (in_tok + out_tok))
            cost = estimate_cost_usd(brain.driver_name, brain.model, in_tok, out_tok)
            usage = TokenUsage(
                driver="openai-exocortex",
                model=brain.model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                thinking_tokens=0,
                cached_tokens=0,
                total_tokens=tot_tok,
                cost_usd=cost,
                latency_ms=latency_ms,
                status="ok",
            )
            self.runtime.store.record_llm_usage(
                tick=self.stem.tick_count,
                driver=usage.driver,
                model=brain.model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                thinking_tokens=0,
                cached_tokens=0,
                total_tokens=tot_tok,
                cost_usd=cost,
                latency_ms=latency_ms,
                status="ok",
            )
            return (text, usage)

        url = build_gemini_generate_url(brain.base_url, brain.model)
        gen_cfg: dict[str, Any] = {
            "temperature": 0.3,
            "maxOutputTokens": 1200,
        }
        if getattr(brain, "thinking_budget", 256) > 0:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": min(256, int(brain.thinking_budget))}
        body = {
            "systemInstruction": {
                "parts": [
                    {
                        "text": (
                            "你是「造物 · Genesis」多生命体生态圈的高级外脑（Exocortex）。"
                            "当底层细胞群与器官收集完信息后，你负责整合推理并产出高质量、结构化、可直接执行的中文交付报告。"
                            "禁止编造未提供的来源；紧扣人类委托目标，给出清晰结论与可执行下一步。"
                        )
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "generationConfig": gen_cfg,
        }

        def _send(payload_obj: dict[str, Any]) -> dict[str, Any]:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload_obj, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": brain.api_key,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25.0) as resp:
                return json.loads(resp.read().decode("utf-8"))

        t0 = time.monotonic()
        try:
            raw = _send(body)
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and "thinkingConfig" in gen_cfg:
                gen_cfg.pop("thinkingConfig", None)
                try:
                    raw = _send(body)
                except urllib.error.HTTPError as exc2:
                    exc = exc2
                except Exception:
                    return None
                else:
                    exc = None  # type: ignore[assignment]
            if exc is not None:
                latency_ms = int((time.monotonic() - t0) * 1000)
                self.runtime.store.record_llm_usage(
                    tick=self.stem.tick_count,
                    driver="gemini-exocortex",
                    model=brain.model,
                    input_tokens=0,
                    output_tokens=0,
                    thinking_tokens=0,
                    cached_tokens=0,
                    total_tokens=0,
                    cost_usd=0.0,
                    latency_ms=latency_ms,
                    status=f"http_{exc.code}",
                )
                return None
        except Exception:
            return None

        latency_ms = int((time.monotonic() - t0) * 1000)
        candidates = raw.get("candidates") if isinstance(raw, dict) else None
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            return None
        content = candidates[0].get("content")
        parts = content.get("parts") if isinstance(content, dict) else []
        if not isinstance(parts, list):
            parts = []
        text = "\n".join(
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and p.get("text") and not p.get("thought")
        ).strip()
        if not text:
            return None

        um = raw.get("usageMetadata") or {}
        in_tok = int(um.get("promptTokenCount") or 0)
        out_tok = int(um.get("candidatesTokenCount") or 0)
        think_tok = int(um.get("thoughtsTokenCount") or 0)
        cached_tok = int(um.get("cachedContentTokenCount") or 0)
        tot_tok = int(um.get("totalTokenCount") or (in_tok + out_tok + think_tok))
        cost = estimate_cost_usd(
            "gemini", brain.model, in_tok, out_tok, think_tok, cached_tok
        )
        usage = TokenUsage(
            driver="gemini-exocortex",
            model=brain.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            thinking_tokens=think_tok,
            cached_tokens=cached_tok,
            total_tokens=tot_tok,
            cost_usd=cost,
            latency_ms=latency_ms,
            status="ok",
        )
        self.runtime.store.record_llm_usage(
            tick=self.stem.tick_count,
            driver=usage.driver,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            thinking_tokens=usage.thinking_tokens,
            cached_tokens=usage.cached_tokens,
            total_tokens=usage.total_tokens,
            cost_usd=usage.cost_usd,
            latency_ms=usage.latency_ms,
            status=usage.status,
        )
        return text, usage

    def _select_team(
        self, prompt: str, preferred_org_id: str | None = None
    ) -> list[dict[str, Any]]:
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return []
        rels = self.runtime.store.list_organism_relations(limit=60)
        low = prompt.lower()

        def _score(o: Any) -> float:
            s = 1.0
            if preferred_org_id and o.organism_id == preferred_org_id:
                s += 100.0
            if any(k in low for k in ("ai", "论文", "调研", "前沿", "技术")) and o.species_code in ("ai_scholar", "prime_generalist"):
                s += 5.0
            if any(k in low for k in ("安全", "日志", "系统", "告警")) and o.species_code == "cyber_sentinel":
                s += 6.0
            if any(k in low for k in ("代码", "工程", "架构", "优化")) and o.species_code == "code_symbiote":
                s += 6.0
            if o.organism_id == "org_prime":
                s += 1.5
            return s

        ranked = sorted(alive_orgs, key=_score, reverse=True)
        lead = ranked[0]
        team = [{"organism_id": lead.organism_id, "name": lead.name, "role": "lead"}]

        # Recruit symbiotic partner automatically if bonded!
        for r in rels:
            if r["relation_type"] != "symbiosis":
                continue
            partner_id = None
            if r["org_a"] == lead.organism_id:
                partner_id = r["org_b"]
            elif r["org_b"] == lead.organism_id:
                partner_id = r["org_a"]
            if partner_id:
                p_org = next((o for o in alive_orgs if o.organism_id == partner_id), None)
                if p_org is not None:
                    team.append(
                        {"organism_id": p_org.organism_id, "name": p_org.name, "role": "symbiont_partner"}
                    )
                    break
        return team

    def run_mission(
        self,
        title: str,
        prompt: str,
        preferred_org_id: str | None = None,
        allow_exocortex: bool = True,
        age_years: float = 0.0,
    ) -> dict[str, Any]:
        now = time.time()
        clean_title = title.strip()[:120] or prompt.strip()[:48] or "人类委托任务"
        clean_prompt = prompt.strip()[:1000]
        if not clean_prompt:
            raise ValueError("mission_prompt_required")

        mission_id = f"msn_{uuid.uuid4().hex[:8]}"
        team = self._select_team(clean_prompt, preferred_org_id=preferred_org_id)
        team_ids = [t["organism_id"] for t in team]
        team_names = " + ".join(t["name"] for t in team) or "元祖智胞体"

        # 1) Gather live cellular intelligence & recent outputs + optional live internet probe
        outputs = self.runtime.store.list_outputs(limit=10)
        signals = self.runtime.store.recent_signals(limit=24)
        explorations = self.runtime.store.list_organism_explorations(limit=8)
        fresh_probe_summary = ""
        if self.explorer.enabled and age_years >= 6.0 and any(
            k in clean_prompt.lower()
            for k in ("调研", "搜索", "最新", "趋势", "论文", "开源", "ai", "agent", "research", "news")
        ):
            kw = _extract_search_keywords(clean_prompt)
            try:
                exp_res = self.explorer.step(
                    age_years=age_years,
                    action_hint="open_search",
                    custom_query=kw,
                    force=True,
                )
                if exp_res.ok and exp_res.signals_emitted > 0:
                    fresh_probe_summary = exp_res.summary
                    signals = self.runtime.store.recent_signals(limit=24)
            except Exception:
                pass

        # Build concise evidence packet from the colony's real observations
        evidence_lines: list[str] = []
        if fresh_probe_summary:
            evidence_lines.append(f"- [实时公网检索] {fresh_probe_summary}")
        for o in outputs[:6]:
            evidence_lines.append(
                f"- [菌落产出:{o.topic}] {o.title}：{str(o.body)[:150]}"
            )
        for s in signals[:10]:
            p = s.get("payload") or {}
            t_txt = str(p.get("title") or p.get("summary") or p.get("message") or "").strip()
            if t_txt:
                evidence_lines.append(f"- [实时信号:{s.get('topic')}] {t_txt[:150]}")
        if not evidence_lines:
            evidence_lines.append("- 当前工作区暂无外部历史信号，基于生态圈当前运行状态作答。")

        # 2) Attempt LLM Exocortex synthesis when enabled & within hourly USD budget; fallback cleanly otherwise
        used_exocortex = False
        exocortex_driver = "colony-synthesis"
        tokens_used = 0
        cost_usd = 0.0
        report_md = ""

        if allow_exocortex:
            exo_prompt = (
                f"【人类委托任务】\n标题：{clean_title}\n要求：{clean_prompt}\n\n"
                f"【承接生物体协作团队】\n{team_names}\n\n"
                f"【底层细胞与公网探针采集到的实时证据】\n" + "\n".join(evidence_lines[:14]) + "\n\n"
                "请基于上述真实证据，输出一份结构清晰的中文报告（包含：1. 核心结论；2. 证据要点整理；3. 给人类用户的 3 条可执行建议）。"
            )
            exo_res = self._call_gemini_exocortex(exo_prompt)
            if exo_res is not None:
                report_md, usage = exo_res
                used_exocortex = True
                exocortex_driver = usage.driver
                tokens_used = usage.total_tokens
                cost_usd = usage.cost_usd

        if not report_md:
            # Deterministic pure-code multi-organism synthesis fallback (zero LLM cost)
            report_md = (
                f"# 任务交付：{clean_title}\n\n"
                f"- **承接生命体**：{team_names}\n"
                f"- **推理模式**：纯代码群智合成（外脑未启用或小时预算已满，零额外 Token 消耗）\n"
                f"- **委托需求**：{clean_prompt}\n\n"
                "## 细胞与器官采集的真实证据\n"
                + "\n".join(evidence_lines[:10])
                + "\n\n## 行动建议\n"
                "1. 重点核查上述最新采集的高优先级信号与外部探索结果。\n"
                "2. 若需更深层语义综合分析，可在预算窗口恢复后勾选「允许 LLM 外脑兜底」重新执行。\n"
                "3. 对本任务结果点击「👍 满意」或「👎 需改进」，将直接驱动承接生物体的达尔文进化选择。\n"
            )

        # 3) Write real deliverable file into bounded organism_workspace/notes/
        stamp = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        rel_path = ""
        if self.agency.has_permission("write_knowledge_note"):
            rel_path, _ = self.agency._safe_write_file(
                "notes",
                f"mission_{mission_id}_{stamp}.md",
                report_md + "\n",
            )

        summary = (
            f"由「{team_names}」完成"
            + ("（借助 LLM 外脑协同推理）" if used_exocortex else "（纯代码群智合成）")
            + (f"，交付文件：{rel_path}" if rel_path else "")
        )
        mission_doc = {
            "id": mission_id,
            "title": clean_title,
            "prompt": clean_prompt,
            "status": "completed",
            "assigned_org_ids": team_ids,
            "used_exocortex": used_exocortex,
            "exocortex_driver": exocortex_driver,
            "result_summary": summary + "\n\n" + report_md[:700],
            "deliverable_path": rel_path,
            "human_rating": 0,
            "tokens_used": tokens_used,
            "cost_usd": round(cost_usd, 6),
            "created_at": now,
            "completed_at": time.time(),
        }
        self.runtime.store.save_mission(mission_doc)

        # 4) Darwinian Mission Bounty: reward participating organisms' living cells!
        alive_cells = self.runtime.store.list_cells(status=CellStatus.ALIVE.value)
        for member in team:
            oid = member["organism_id"]
            bounty = 2.0 if member["role"] == "lead" else 1.1
            oc = [
                c
                for c in alive_cells
                if (c.organism_id or "org_prime") == oid and c.kind == "differentiated"
            ]
            if oc:
                target_cell = min(oc, key=lambda c: c.energy)
                self.runtime.metabolism.adjust(
                    target_cell, bounty, f"human_mission_bounty:{mission_id}"
                )

        self.runtime.store.record_organism_event(
            kind="mission_done",
            actor_org_id=team_ids[0] if team_ids else "org_prime",
            target_org_id=team_ids[1] if len(team_ids) > 1 else None,
            summary=f"🎯 完成人类委托任务「{clean_title}」：{summary}",
            details={"mission_id": mission_id, "used_exocortex": used_exocortex, "deliverable": rel_path},
            ts=time.time(),
        )
        sig = Signal(
            topic="env.human.mission_completed",
            source="organism:exocortex",
            payload={
                "mission_id": mission_id,
                "title": clean_title,
                "team": team_ids,
                "used_exocortex": used_exocortex,
                "deliverable_path": rel_path,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "mission": mission_doc,
            "report_md": report_md,
            "team": team,
        }

    def rate_mission(self, mission_id: str, rating: int) -> dict[str, Any]:
        if rating not in (-1, 1):
            raise ValueError("rating_must_be_1_or_neg1")
        m = self.runtime.store.get_mission(mission_id)
        if m is None:
            raise ValueError("mission_not_found")
        m["human_rating"] = int(rating)
        self.runtime.store.save_mission(m)

        # Direct Darwinian evolutionary pressure on the organisms that executed this mission!
        delta = 3.5 if rating > 0 else -2.2
        alive_cells = self.runtime.store.list_cells(status=CellStatus.ALIVE.value)
        affected: list[str] = []
        for oid in (m.get("assigned_org_ids") or []):
            oc = [
                c
                for c in alive_cells
                if (c.organism_id or "org_prime") == oid and c.kind == "differentiated"
            ]
            for c in oc[:3]:
                if rating > 0:
                    c.positive_feedback += 1
                else:
                    c.negative_feedback += 1
                self.runtime.metabolism.adjust(
                    c, delta, f"human_mission_rating:{mission_id}:{rating:+d}"
                )
                affected.append(c.cell_id)
        self.runtime.store.record_organism_event(
            kind="mission_reward" if rating > 0 else "mission_penalty",
            actor_org_id=(m.get("assigned_org_ids") or ["org_prime"])[0],
            summary=(
                f"人类对任务「{m['title']}」给出 {'👍 满意奖励 (+3.5 E)' if rating > 0 else '👎 负向淘汰压 (-2.2 E)'}，"
                f"直接影响 {len(affected)} 个核心单元进化适应度"
            ),
            details={"mission_id": mission_id, "rating": rating, "affected_cells": affected},
        )
        return {"ok": True, "mission": m, "affected_cells": affected}
