from __future__ import annotations

import fnmatch
import math
import random
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agency import (
    EVOLUTIONARY_CLADES,
    MORPHOLOGY_STAGES,
    SUB_BRANCH_MODS,
    clade_catalog,
    evolution_cadence_for_level,
    morphology_for_age,
    morphology_stage_for_level,
)
from .biosphere import compute_organism_resource_footprint, sample_abiotic_biosphere
from .runtime import CellRuntime
from .types import CellRecord, CellStatus, CellTier, OrganismRecord, Signal


@dataclass(frozen=True)
class SpeciesProfile:
    species_code: str
    name_zh: str
    name_en: str
    stem_goal: str
    metabolic_bias: float
    palette: tuple[str, str, str]
    preferred_zone: str


SPECIES_PROFILES: tuple[SpeciesProfile, ...] = (
    SpeciesProfile(
        species_code="ai_scholar",
        name_zh="智识探索体",
        name_en="Scholar Organism",
        stem_goal="专注 AI、学术论文与前沿技术信号流的高密度提炼、交叉验证与长期知识图谱沉淀",
        metabolic_bias=0.92,
        palette=("#38bdf8", "#818cf8", "#c4b5fd"),
        preferred_zone="internet_ocean",
    ),
    SpeciesProfile(
        species_code="cyber_sentinel",
        name_zh="免疫哨兵体",
        name_en="Sentinel Organism",
        stem_goal="专注系统资源指标、运行日志与安全异常信号的快速警戒、去重过滤与根因防御反射",
        metabolic_bias=0.88,
        palette=("#f87171", "#fb923c", "#fbbf24"),
        preferred_zone="sandbox_culture",
    ),
    SpeciesProfile(
        species_code="code_symbiote",
        name_zh="工程共生体",
        name_en="Symbiote Organism",
        stem_goal="专注代码仓库变更、研发动态与受限工作区产物输出，以低耗能协同辅助人类开发",
        metabolic_bias=0.85,
        palette=("#34d399", "#2dd4bf", "#60a5fa"),
        preferred_zone="workspace_reef",
    ),
    SpeciesProfile(
        species_code="neural_weaver",
        name_zh="记忆拟脑体",
        name_en="Neural Weaver",
        stem_goal="专注有状态记忆槽沉淀、跨组织回环信号整合与高级认知模式演化",
        metabolic_bias=1.08,
        palette=("#e879f9", "#c084fc", "#38bdf8"),
        preferred_zone="evolution_forge",
    ),
    SpeciesProfile(
        species_code="frontier_nomad",
        name_zh="广域游牧体",
        name_en="Frontier Nomad",
        stem_goal="专注公网高熵信息远征、新维度外源发现与跨栖息地主动趋化迁徙",
        metabolic_bias=0.96,
        palette=("#fbbf24", "#34d399", "#2dd4bf"),
        preferred_zone="internet_ocean",
    ),
    SpeciesProfile(
        species_code="game_sprite",
        name_zh="游域电波体",
        name_en="Game Sprite",
        stem_goal="专食游戏运行数据、Steam/主机成就、电竞与娱乐互动事件流，映照主人的游戏偏好与放松节律",
        metabolic_bias=0.86,
        palette=("#f472b6", "#fbbf24", "#38bdf8"),
        preferred_zone="game_arcade",
    ),
)


from .codex import (  # noqa: E402
    FEEDING_GUILDS,
    build_codex_and_chronicle,
    classify_signal_guild,
    feeding_guild_for_organism,
    infer_human_activity_mirror,
)


def _topic_matches(pattern: str, topic: str) -> bool:
    if pattern == topic:
        return True
    return fnmatch.fnmatchcase(topic, pattern)


def _choose_species_for_founder(
    founder: CellRecord, existing_codes: set[str]
) -> SpeciesProfile:
    sig_text = " ".join(
        [founder.name, founder.role, *founder.subscribes, *founder.emits]
    ).lower()
    preferred: list[str] = []
    if any(k in sig_text for k in ("sys", "log", "sec", "cve", "pressure", "health", "incident")):
        preferred.append("cyber_sentinel")
    if any(k in sig_text for k in ("git", "repo", "code", "dev", "action", "workspace")):
        preferred.append("code_symbiote")
    if founder.state_bytes > 0 or any(k in sig_text for k in ("meta", "cognition", "internal", "memory")):
        preferred.append("neural_weaver")
    if any(k in sig_text for k in ("internet", "expedition", "arxiv", "rss", "ai", "scholar", "research")):
        preferred.append("ai_scholar")
    preferred.append("frontier_nomad")

    by_code = {p.species_code: p for p in SPECIES_PROFILES}
    # Prefer an unused species code first so biodiversity grows naturally
    for code in preferred:
        if code not in existing_codes and code in by_code:
            return by_code[code]
    for p in SPECIES_PROFILES:
        if p.species_code not in existing_codes:
            return p
    return by_code[preferred[0]]


def friendly_unit_title(cell: CellRecord | dict[str, Any]) -> tuple[str, str]:
    """Return (display_name_zh, display_name_en) for any organ/tissue/cell."""
    name = cell.name if isinstance(cell, CellRecord) else str(cell.get("name", ""))
    tier = cell.tier if isinstance(cell, CellRecord) else str(cell.get("tier", "cell"))
    role = cell.role if isinstance(cell, CellRecord) else str(cell.get("role", ""))
    low = (name + " " + role).lower()

    if tier == "seed":
        return "人类交互胞吐效应器", "Human Exocytosis Effector"

    domain_zh, domain_en = "通用信息", "General Signal"
    if any(k in low for k in ("meta", "cognition", "hub", "拟脑", "元认知")):
        domain_zh, domain_en = "拟脑元认知协调", "Meta-Cognition Hub"
    elif any(k in low for k in ("sys", "health", "pressure", "metric", "系统")):
        domain_zh, domain_en = "系统稳态监控", "System Homeostasis"
    elif any(k in low for k in ("internet", "expedition", "公网", "远征")):
        domain_zh, domain_en = "公网远征情报", "Internet Expedition"
    elif any(k in low for k in ("ai", "arxiv", "rss", "scholar", "学术", "资讯")):
        domain_zh, domain_en = "AI 前沿资讯", "AI Frontier Intel"
    elif any(k in low for k in ("log", "error", "sentinel", "日志", "告警")):
        domain_zh, domain_en = "日志异常哨兵", "Log Anomaly Sentinel"
    elif any(k in low for k in ("git", "repo", "code", "代码")):
        domain_zh, domain_en = "代码工程感知", "Code Repo Watcher"
    elif any(k in low for k in ("webhook", "http", "接口")):
        domain_zh, domain_en = "外部事件感知", "External Event Relay"
    elif any(k in low for k in ("security", "cve", "安全")):
        domain_zh, domain_en = "安全免疫防御", "Security Defense"
    elif any(k in low for k in ("inbox", "收件", "待办")):
        domain_zh, domain_en = "收件箱解析", "Inbox Triage"

    suffix_zh = {"organ": "器官", "tissue": "组织", "cell": "单细胞"}.get(tier, "单元")
    suffix_en = {"organ": "Organ", "tissue": "Tissue", "cell": "Cell"}.get(tier, "Unit")
    return f"{domain_zh}{suffix_zh}", f"{domain_en} {suffix_en}"


def friendly_unit_description(cell: CellRecord | dict[str, Any]) -> str:
    role = (cell.role if isinstance(cell, CellRecord) else str(cell.get("role", ""))).strip()
    subs = cell.subscribes if isinstance(cell, CellRecord) else (cell.get("subscribes") or [])
    emits = cell.emits if isinstance(cell, CellRecord) else (cell.get("emits") or [])
    tier = cell.tier if isinstance(cell, CellRecord) else str(cell.get("tier", "cell"))
    if role:
        return role
    tier_txt = {"organ": "L3 器官", "tissue": "L2 组织", "cell": "L1 单细胞", "seed": "内核效应器"}.get(tier, tier)
    return f"{tier_txt}：监听 {', '.join(subs) or '环境'} 并输出 {', '.join(emits) or '内部信号'}"


def _make_starter_tissue_code(cell_topic: str, out_topic: str, org_name: str) -> str:
    return (
        "def handle(signal, state):\n"
        "    p = signal.get('payload') or {}\n"
        "    st = dict(state or {})\n"
        "    seen = list(st.get('seen', []))\n"
        "    title = str(p.get('title') or p.get('summary') or p.get('message') or signal.get('topic'))[:140]\n"
        "    key = title.lower().strip()[:64]\n"
        "    if key in seen:\n"
        "        return [], st\n"
        "    seen.append(key)\n"
        "    st['seen'] = seen[-24:]\n"
        "    st['count'] = int(st.get('count', 0)) + 1\n"
        "    return [{\n"
        f"        'topic': {out_topic!r},\n"
        "        'payload': {\n"
        f"            'organism': {org_name!r},\n"
        "            'title': title,\n"
        "            'summary': str(p.get('summary') or p.get('body') or title)[:220],\n"
        "            'severity': str(p.get('severity') or 'info'),\n"
        "            'samples': st['count'],\n"
        "        },\n"
        "    }], st\n"
    )


def _make_starter_organ_code(tissue_topic: str, org_name: str) -> str:
    return (
        "def handle(signal, state):\n"
        "    p = signal.get('payload') or {}\n"
        "    st = dict(state or {})\n"
        "    st['delivered'] = int(st.get('delivered', 0)) + 1\n"
        "    title = str(p.get('title') or '新生物体洞察')[:120]\n"
        "    body = str(p.get('summary') or title)[:260]\n"
        "    sev = str(p.get('severity') or 'info')\n"
        "    out_topic = 'user.alert' if sev in ('high', 'critical') else 'user.digest'\n"
        "    return [{\n"
        "        'topic': out_topic,\n"
        "        'payload': {\n"
        f"            'title': f'[{org_name}] ' + title,\n"
        "            'body': body,\n"
        "            'severity': sev,\n"
        "        },\n"
        "    }], st\n"
    )


class SpeciationEngine:
    """Allows differentiated cells to mutate into stem cells of brand-new organisms."""

    def __init__(
        self,
        runtime: CellRuntime,
        enabled: bool = True,
        max_alive_organisms: int = 5,
        cooldown_sec: float = 240.0,
        pressure_threshold: float = 0.58,
    ) -> None:
        self.runtime = runtime
        self.enabled = enabled
        self.max_alive_organisms = max(2, min(8, int(max_alive_organisms)))
        self.cooldown_sec = cooldown_sec
        self.pressure_threshold = max(0.25, min(0.95, float(pressure_threshold)))
        self._last_speciation_ts = 0.0

    def evaluate_pressure(self) -> dict[str, Any]:
        """Compute live multi-factor speciation pressure from real runtime state:
        1) Endogenous self-trigger (energy surplus, high generation, stateful memory maturity)
        2) Environmental excitation (signal bursts, topic diversity, internet probes, hunger stress)
        3) Colony & inter-organism interaction (niche crowding, multi-cell & cross-organism signaling)
        """
        now = time.time()
        alive_cells = [
            c
            for c in self.runtime.store.list_cells(status=CellStatus.ALIVE.value)
            if c.kind == "differentiated" and not c.immortal
        ]
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        recent_sigs = self.runtime.store.recent_signals(limit=40)
        recent_exp = self.runtime.store.list_organism_explorations(limit=8)

        # 1) Endogenous drive (内驱自触发)
        if alive_cells:
            max_energy = max(c.energy for c in alive_cells)
            max_gen = max(c.generation for c in alive_cells)
            stateful_cnt = sum(1 for c in alive_cells if c.state_bytes > 0)
            endogenous = min(
                1.0,
                0.45 * min(1.0, max(0.0, (max_energy - 6.0) / 10.0))
                + 0.30 * min(1.0, max_gen / 8.0)
                + 0.25 * min(1.0, stateful_cnt / 3.0),
            )
        else:
            endogenous = 0.0

        # 2) Environmental excitation (环境激发：刺激风暴 / 公网新信号 / 饥饿压力)
        fresh_sigs = [s for s in recent_sigs if (now - float(s.get("ts", 0))) < 120]
        distinct_topics = len({str(s.get("topic", "")) for s in fresh_sigs})
        ext_sigs = sum(
            1
            for s in fresh_sigs
            if str(s.get("topic", "")).startswith(("env.internet.", "env.stimulus.", "env.webhook."))
        )
        recent_exp_cnt = sum(1 for e in recent_exp if (now - float(e.get("ts", 0))) < 300)
        hungers = [self.runtime.metabolism.cell_hunger(c) for c in alive_cells]
        avg_hunger = (sum(hungers) / len(hungers)) if hungers else 0.0
        environmental = min(
            1.0,
            0.35 * min(1.0, len(fresh_sigs) / 16.0)
            + 0.25 * min(1.0, distinct_topics / 6.0)
            + 0.25 * min(1.0, (ext_sigs + recent_exp_cnt * 2) / 8.0)
            + 0.15 * min(1.0, avg_hunger / 0.65),
        )

        # 3) Colony & inter-organism interaction (群落生态拥挤与跨细胞/跨生物体互激)
        niche_counts: dict[str, int] = {}
        org_by_cell: dict[str, str] = {}
        for c in alive_cells:
            nk = c.niche_key()
            niche_counts[nk] = niche_counts.get(nk, 0) + 1
            org_by_cell[c.cell_id] = c.organism_id or "org_prime"
        crowded_niches = sum(1 for cnt in niche_counts.values() if cnt >= 2)
        cross_cell_hops = sum(1 for s in fresh_sigs if len(s.get("handled_by") or []) >= 2)
        cross_org_hops = 0
        for s in fresh_sigs:
            src_org = org_by_cell.get(str(s.get("source", "")))
            handlers = s.get("handled_by") or []
            if src_org and any(
                org_by_cell.get(h) and org_by_cell.get(h) != src_org for h in handlers
            ):
                cross_org_hops += 1
        colony_interaction = min(
            1.0,
            0.40 * min(1.0, len(alive_cells) / 14.0)
            + 0.25 * min(1.0, crowded_niches / 4.0)
            + 0.20 * min(1.0, cross_cell_hops / 8.0)
            + 0.15 * min(1.0, (cross_org_hops + max(0, len(alive_orgs) - 1)) / 4.0),
        )

        total = round(0.35 * endogenous + 0.35 * environmental + 0.30 * colony_interaction, 3)
        drivers = [
            ("endogenous_maturity", endogenous, "内驱自触发（高能盈余/多代记忆成熟）", "Endogenous Maturity"),
            ("environmental_excitation", environmental, "环境激发（外部刺激风暴/公网新熵/饥饿压）", "Environmental Excitation"),
            ("colony_interaction", colony_interaction, "群落交互（生态位拥挤/跨细胞与跨物种互激）", "Colony Interaction"),
        ]
        drivers.sort(key=lambda x: x[1], reverse=True)
        dom_code, _, dom_zh, dom_en = drivers[0]
        cooldown_left = max(0, int(round(self.cooldown_sec - (now - self._last_speciation_ts)))) if self._last_speciation_ts > 0 else 0
        at_cap = len(alive_orgs) >= self.max_alive_organisms
        will_trigger = (
            self.enabled
            and not at_cap
            and cooldown_left == 0
            and len(alive_cells) > 0
            and total >= self.pressure_threshold
        )

        return {
            "total_pressure": total,
            "threshold": self.pressure_threshold,
            "endogenous_drive": round(endogenous, 3),
            "environmental_stress": round(environmental, 3),
            "colony_interaction": round(colony_interaction, 3),
            "dominant_driver": dom_code,
            "dominant_zh": dom_zh,
            "dominant_en": dom_en,
            "cooldown_remaining_sec": cooldown_left,
            "at_organism_cap": at_cap,
            "ready_to_speciate": will_trigger,
            "alive_organisms": len(alive_orgs),
            "max_alive_organisms": self.max_alive_organisms,
            "metrics": {
                "fresh_signals": len(fresh_sigs),
                "distinct_topics": distinct_topics,
                "crowded_niches": crowded_niches,
                "cross_org_hops": cross_org_hops,
                "avg_hunger": round(avg_hunger, 2),
            },
        }

    def _pick_founder_cell(
        self,
        founder_cell_id: str | None = None,
        parent_organism_id: str | None = None,
    ) -> CellRecord | None:
        alive = [
            c
            for c in self.runtime.store.list_cells(status=CellStatus.ALIVE.value)
            if c.kind == "differentiated" and not c.immortal
        ]
        if founder_cell_id:
            for c in alive:
                if c.cell_id == founder_cell_id:
                    return c
            return None
        if parent_organism_id:
            filtered = [c for c in alive if (c.organism_id or "org_prime") == parent_organism_id]
            if filtered:
                alive = filtered
        if not alive:
            return None

        existing_founders = {
            o.founder_cell_id for o in self.runtime.store.list_organisms() if o.founder_cell_id
        }
        # Prefer healthy, experienced cells that haven't already speciated
        alive.sort(
            key=lambda c: (
                0 if c.cell_id not in existing_founders else 1,
                -(c.energy + c.generation * 0.6 + (2.0 if c.state_bytes > 0 else 0.0)),
            )
        )
        return alive[0]

    def speciate(
        self,
        founder_cell_id: str | None = None,
        parent_organism_id: str | None = None,
        custom_name: str = "",
        force: bool = False,
        biosphere: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        pressure = self.evaluate_pressure()
        if not self.enabled and not force:
            return {"ok": False, "skipped_reason": "speciation_disabled", "pressure": pressure}
        if not force and (now - self._last_speciation_ts) < self.cooldown_sec:
            return {"ok": True, "skipped_reason": "speciation_cooldown", "pressure": pressure}

        alive_orgs = self.runtime.store.list_organisms(status="alive")
        eff_cap = (
            max(2, min(self.max_alive_organisms, int(biosphere.get("carrying_capacity", self.max_alive_organisms))))
            if (biosphere and not force)
            else self.max_alive_organisms
        )
        if len(alive_orgs) >= eff_cap:
            return {
                "ok": False,
                "skipped_reason": f"abiotic_carrying_cap_reached({eff_cap})"
                if (biosphere and eff_cap < self.max_alive_organisms)
                else f"max_organisms_reached({self.max_alive_organisms})",
                "pressure": pressure,
            }

        founder = self._pick_founder_cell(
            founder_cell_id=founder_cell_id,
            parent_organism_id=parent_organism_id,
        )
        if founder is None:
            return {"ok": False, "error": "no_eligible_founder_cell", "pressure": pressure}
        if not force and pressure["total_pressure"] < self.pressure_threshold:
            return {
                "ok": True,
                "skipped_reason": f"pressure_below_threshold({pressure['total_pressure']}<{self.pressure_threshold})",
                "pressure": pressure,
            }
        if not force and founder.energy < 6.5:
            return {"ok": True, "skipped_reason": "founder_energy_too_low", "pressure": pressure}

        existing_codes = {o.species_code for o in alive_orgs}
        profile = _choose_species_for_founder(founder, existing_codes)
        seq = len(self.runtime.store.list_organisms()) + 1
        org_id = f"org_{profile.species_code}_{uuid.uuid4().hex[:6]}"
        org_name = custom_name.strip()[:48] or f"{profile.name_zh} #{seq}"
        parent_org_id = founder.organism_id or "org_prime"

        # Founder cell pays germline budding cost (clamped so parent stays alive)
        if founder.energy > 5.5:
            self.runtime.metabolism.adjust(founder, -1.8, "speciation_stem_mutation")

        trigger_tag = (
            "人工诱导触发"
            if force
            else f"自主触发 · {pressure['dominant_zh']} (总变异压 {int(pressure['total_pressure']*100)}%)"
        )
        reason = (
            f"[{trigger_tag}] 细胞 {founder.name}（{founder.tier} · G{founder.generation}）发生干细胞重编程变异，"
            f"脱离母体 {parent_org_id} 独立分化出新物种「{org_name}」（目标：{profile.stem_goal[:44]}…）"
        )
        new_org = OrganismRecord(
            organism_id=org_id,
            name=org_name,
            species_code=profile.species_code,
            stem_goal=profile.stem_goal,
            parent_organism_id=parent_org_id,
            founder_cell_id=founder.cell_id,
            founder_cell_name=founder.name,
            metabolic_bias=profile.metabolic_bias,
            palette=list(profile.palette),
            mutation_reason=reason,
            status="alive",
            created_at=now,
        )
        self.runtime.store.save_organism(new_org)
        parent_org = self.runtime.store.get_organism(parent_org_id)
        if parent_org is not None:
            parent_org.offspring_count += 1
            self.runtime.store.save_organism(parent_org)
        self.runtime.store.upsert_organism_relation(
            parent_org_id,
            org_id,
            "lineage",
            strength=0.85,
            shared_topics=list(founder.subscribes)[:4],
            benefit_note=f"干细胞重编程变异谱系（源自 {founder.name}）",
        )
        self.runtime.store.record_organism_event(
            kind="speciate",
            actor_org_id=parent_org_id,
            target_org_id=org_id,
            summary=reason,
            details={"founder_cell_id": founder.cell_id, "species_code": profile.species_code},
            ts=now,
        )

        # Spawn founding germline units inside the new organism on the live runtime!
        spawned_ids: list[str] = []
        founder_code = ""
        if founder.code_path and Path(founder.code_path).exists():
            founder_code = Path(founder.code_path).read_text(encoding="utf-8")

        short_tag = uuid.uuid4().hex[:4]
        cell_out_topic = f"cell.{profile.species_code}_{short_tag}.parsed"
        tissue_out_topic = f"tissue.{profile.species_code}_{short_tag}.curated"

        # 1) Found L1 cell mutated from founder (or clean specialized L1 if founder was higher tier)
        l1_subs = (
            list(founder.subscribes)
            if founder.tier == CellTier.CELL.value and founder.subscribes
            else ["env.rss.item", "env.internet.*"]
        )
        l1_code = (
            founder_code
            if founder.tier == CellTier.CELL.value and founder_code
            else (
                "def handle(signal):\n"
                "    p = signal.get('payload') or {}\n"
                "    title = str(p.get('title') or p.get('message') or signal.get('topic'))[:140]\n"
                "    return [{\n"
                f"        'topic': {cell_out_topic!r},\n"
                "        'payload': {\n"
                "            'title': title,\n"
                "            'summary': str(p.get('summary') or p.get('body') or title)[:220],\n"
                "            'severity': str(p.get('severity') or 'info'),\n"
                "        },\n"
                "    }]\n"
            )
        )
        l1_emits = (
            list(founder.emits)
            if founder.tier == CellTier.CELL.value and founder_code and founder.emits
            else [cell_out_topic]
        )
        smoke_l1 = [
            {
                "signal": {
                    "topic": l1_subs[0].replace("*", "probe"),
                    "payload": {"title": "speciation probe", "summary": "ok", "severity": "info"},
                },
                "expect_min_events": 0,
            }
        ]
        ok1, c1 = self.runtime.mount_differentiated_cell(
            name=f"{profile.species_code}_stem_cell_{short_tag}",
            role=f"由 {founder.name} 变异而来的「{org_name}」创始单细胞，负责摄取并清洗 {', '.join(l1_subs)} 信号",
            subscribes=l1_subs,
            emits=l1_emits,
            code=l1_code,
            smoke_tests=smoke_l1,
            rationale=reason,
            parent_id=founder.cell_id,
            generation=1,
            tier=CellTier.CELL.value,
            lineage_op="speciate",
            lineage_extra={"new_organism_id": org_id, "species_code": profile.species_code},
            organism_id=org_id,
        )
        if ok1 and isinstance(c1, CellRecord):
            spawned_ids.append(c1.cell_id)
            actual_cell_topic = c1.emits[0] if c1.emits else cell_out_topic
            # 2) Spawn paired L2 Tissue inside the new organism wrapping c1
            t_code = _make_starter_tissue_code(actual_cell_topic, tissue_out_topic, org_name)
            ok2, t1 = self.runtime.mount_differentiated_cell(
                name=f"{profile.species_code}_core_tissue_{short_tag}",
                role=f"「{org_name}」核心聚合组织：去重并汇总 {c1.name} 产出的细胞信号，提炼为组织级洞察",
                subscribes=[actual_cell_topic],
                emits=[tissue_out_topic],
                code=t_code,
                smoke_tests=[
                    {
                        "signal": {
                            "topic": actual_cell_topic,
                            "payload": {"title": "tissue probe", "summary": "ok"},
                        },
                        "expect_min_events": 1,
                    }
                ],
                rationale=f"为新生物体「{org_name}」构建初始 L2 协同组织",
                parent_id=c1.cell_id,
                generation=1,
                tier=CellTier.TISSUE.value,
                members=[c1.cell_id],
                lineage_op="differentiate",
                lineage_extra={"new_organism_id": org_id},
                organism_id=org_id,
            )
            if ok2 and isinstance(t1, CellRecord):
                spawned_ids.append(t1.cell_id)
                # 3) Spawn starter L3 Organ inside the new organism wrapping t1
                o_code = _make_starter_organ_code(tissue_out_topic, org_name)
                ok3, o1 = self.runtime.mount_differentiated_cell(
                    name=f"{profile.species_code}_delivery_organ_{short_tag}",
                    role=f"「{org_name}」专属效应器官：将 {t1.name} 的组织级洞察转化为人类可读摘要与告警",
                    subscribes=[tissue_out_topic],
                    emits=["user.digest", "user.alert"],
                    code=o_code,
                    smoke_tests=[
                        {
                            "signal": {
                                "topic": tissue_out_topic,
                                "payload": {"title": "organ probe", "summary": "ok", "severity": "info"},
                            },
                            "expect_min_events": 1,
                        }
                    ],
                    rationale=f"为新生物体「{org_name}」闭合 L3 功能器官",
                    parent_id=t1.cell_id,
                    generation=1,
                    tier=CellTier.ORGAN.value,
                    members=[t1.cell_id],
                    lineage_op="differentiate",
                    lineage_extra={"new_organism_id": org_id},
                    organism_id=org_id,
                )
                if ok3 and isinstance(o1, CellRecord):
                    spawned_ids.append(o1.cell_id)

        self._last_speciation_ts = now
        # Emit real speciation signal onto SignalBus
        sig = Signal(
            topic="env.organism.speciated",
            source="organism:speciation",
            payload={
                "organism_id": org_id,
                "name": org_name,
                "species_code": profile.species_code,
                "parent_organism_id": parent_org_id,
                "founder_cell_id": founder.cell_id,
                "founder_cell_name": founder.name,
                "spawned_cells": spawned_ids,
                "reason": reason,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)

        return {
            "ok": True,
            "trigger_source": "manual" if force else f"autonomous:{pressure['dominant_driver']}",
            "pressure": pressure,
            "organism": {
                "organism_id": new_org.organism_id,
                "name": new_org.name,
                "species_code": new_org.species_code,
                "parent_organism_id": new_org.parent_organism_id,
                "founder_cell_id": new_org.founder_cell_id,
                "founder_cell_name": new_org.founder_cell_name,
                "stem_goal": new_org.stem_goal,
                "palette": new_org.palette,
                "mutation_reason": new_org.mutation_reason,
            },
            "spawned_cells": spawned_ids,
        }


MORPH_MUTATION_CATALOG: tuple[dict[str, str], ...] = (
    {"code": "biolum_crest", "zh": "发光神经棘冠", "en": "Bioluminescent Crest"},
    {"code": "long_tentacles", "zh": "延展感知触须", "en": "Extended Feelers"},
    {"code": "armored_membrane", "zh": "双层强化防御膜", "en": "Armored Membrane"},
    {"code": "twin_wings", "zh": "双翼流光推进鳍", "en": "Twin Light-Wings"},
    {"code": "crystalline_shell", "zh": "多面晶格护壳", "en": "Crystalline Shell"},
)

ORGANISM_CAPABILITY_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "code": "hyper_metabolism",
        "zh": "超低耗能代谢",
        "en": "Hyper-Efficient Metabolism",
        "effect_zh": "降低基础代谢偏置 -8%，提升长期抗饥饿能力",
        "metabolic_mult": 0.92,
    },
    {
        "code": "deep_sonar_sense",
        "zh": "广域信息声呐",
        "en": "Deep Sonar Sensing",
        "effect_zh": "强化跨渠道信号感知敏锐度与外探增益",
        "metabolic_mult": 1.0,
    },
    {
        "code": "neural_memory_weave",
        "zh": "记忆突触编织",
        "en": "Neural Memory Weaving",
        "effect_zh": "提升有状态记忆槽协同效率与适应度 +1.5",
        "metabolic_mult": 1.0,
    },
    {
        "code": "symbiotic_catalyst",
        "zh": "共生催化酶",
        "en": "Symbiotic Catalyst",
        "effect_zh": "互利共生时额外增强能量共享效率",
        "metabolic_mult": 0.98,
    },
    {
        "code": "rapid_mitosis",
        "zh": "高效繁衍芽生",
        "en": "Rapid Budding Mitosis",
        "effect_zh": "降低同种繁衍能量消耗，加速族群扩张",
        "metabolic_mult": 0.96,
    },
    {
        "code": "error_immunity",
        "zh": "异常免疫自愈",
        "en": "Error Immunity",
        "effect_zh": "增强容错与细胞能量微修复 (+0.4 E)",
        "metabolic_mult": 0.97,
    },
)


def diet_profile_for_organism(
    org: OrganismRecord, age_years: float = 0.0
) -> dict[str, Any]:
    """Evolutionary trophic diet shift:
    - Early stage: filter-feeds raw environmental signals at 100% efficiency;
    - Mid stage: omnivore (raw signals 72%, organism predation digestion 120%);
    - Advanced stage: apex carnivore (raw signals drop to 40% diminishing returns,
      while eating other organisms yields 145% high-density energy efficiency!)."""
    tr = org.traits or {}
    evo_lvl = int(tr.get("evolution_level", 0))
    has_endo = bool(tr.get("endosymbionts"))
    if evo_lvl >= 4 or has_endo or age_years >= 18.0:
        return {
            "code": "apex_carnivore",
            "emoji": "🦁",
            "name_zh": "高阶捕食肉食期",
            "name_en": "Apex Carnivore",
            "raw_signal_eff": 0.40,
            "predation_eff": 1.45,
            "max_digest_energy": 20.0,
            "satiety_cap": 28.0,
            "desc_zh": "原始低级信号效率衰减至 40%，转向捕食消化他体获取 145% 高密度能量（保留生态留种策略）",
            "desc_en": "Low-level raw signals yield 40%; eating other organisms yields 145% high-density energy",
        }
    if evo_lvl >= 2 or age_years >= 6.0:
        return {
            "code": "omnivore",
            "emoji": "🐟",
            "name_zh": "中阶杂食过渡期",
            "name_en": "Omnivore Grazer",
            "raw_signal_eff": 0.72,
            "predation_eff": 1.20,
            "max_digest_energy": 16.0,
            "satiety_cap": 18.0,
            "desc_zh": "原始信号效率 72%，开始通过捕食低阶个体与共生提升能量收集效率 (120%)",
            "desc_en": "Raw signals yield 72%; predation & symbiosis boost energy efficiency to 120%",
        }
    return {
        "code": "filter_feeder",
        "emoji": "🌱",
        "name_zh": "低阶原始信号滤食期",
        "name_en": "Signal Filter-Feeder",
        "raw_signal_eff": 1.00,
        "predation_eff": 0.85,
        "max_digest_energy": 10.0,
        "satiety_cap": 13.0,
        "desc_zh": "高效吸收原始环境信号 (100%)，以收集低级信息营养为主",
        "desc_en": "Absorbs raw environmental signals at 100% efficiency",
    }


def default_population_bounds_for_level(level: int) -> tuple[int, int]:
    """Strict Lindeman Ecological Pyramid bounds per evolutionary level:
    L0 (micro-spores: 500..3000) >> L1 (ciliates/flagellates: 120..520) >> L2 (jellyfish: 28..110)
    >> L3 (segmented: 10..36) >> L4 (advanced minds: 4..12) >> L5+ (rare apex colossi: 1..2)."""
    lvl = max(0, int(level))
    if lvl == 0:
        return 520, 3200
    if lvl == 1:
        return 130, 520
    if lvl == 2:
        return 32, 110
    if lvl == 3:
        return 10, 36
    if lvl == 4:
        return 4, 12
    return 1, 2


def compute_genomic_stability(
    org: OrganismRecord, age_years: float = 0.0
) -> dict[str, Any]:
    """Evolutionary Canalization & Genomic Stabilization model:
    As an organism matures (higher evolution_level, older biological age, accumulated endosymbionts,
    and evolved immune/defensive traits), its body plan & genome stabilize to prevent functional
    destabilization or regression:
      - Whole-organism endosymbiosis & partial organ grafting become progressively restricted;
      - Horizontal DNA stealing / foreign DNA injection face strict immune rejection;
      - Anti-viral / anti-bacterial DNA tampering defense rises sharply (up to 94%)."""
    tr = org.traits or {}
    evo_lvl = max(0, int(tr.get("evolution_level", 0)))
    endo_cnt = len(tr.get("endosymbionts") or [])
    caps = set(tr.get("capabilities") or [])
    morphs = set(tr.get("morph_mutations") or [])

    # Continuous maturity score (0.0 -> 1.0)
    evo_part = min(0.42, evo_lvl * 0.065)
    age_part = min(0.24, max(0.0, float(age_years)) / 50.0 * 0.24)
    endo_part = min(0.18, endo_cnt * 0.06)
    immune_part = (
        (0.08 if "error_immunity" in caps else 0.0)
        + (0.05 if "armored_membrane" in morphs else 0.0)
        + (0.05 if "crystalline_shell" in morphs else 0.0)
    )
    stability = round(max(0.10, min(0.96, 0.10 + evo_part + age_part + endo_part + immune_part)), 3)

    if stability >= 0.72 or endo_cnt >= 3:
        stage = "stabilized"
        stage_zh = "🛡 高阶稳态固化期"
        stage_en = "🛡 Stabilized Mature"
        engulf_prob = 0.0 if (endo_cnt >= 3 or stability >= 0.78) else round(max(0.05, 1.0 - stability * 1.15), 2)
        graft_prob = round(max(0.08, 1.0 - stability * 0.95), 2)
        hgt_prob = round(max(0.10, 1.0 - stability * 0.92), 2)
        viral_def = round(min(0.94, 0.74 + (stability - 0.72) * 0.85 + (0.05 if "error_immunity" in caps else 0.0)), 2)
        desc_zh = "基因组高度定型：限制异体器官吞噬与随意窃取DNA，强免疫屏障拦截病毒/细菌篡改DNA，防止功能倒退"
        desc_en = "Canalized genome: restricts organ engulfment & HGT; high immune shield against viral DNA edits"
    elif stability >= 0.40 or evo_lvl >= 3:
        stage = "canalizing"
        stage_zh = "🧬 组织定型过渡期"
        stage_en = "🧬 Canalizing"
        engulf_prob = 0.0 if endo_cnt >= 3 else round(max(0.25, 1.0 - stability * 0.85), 2)
        graft_prob = round(max(0.35, 1.0 - stability * 0.72), 2)
        hgt_prob = round(max(0.38, 1.0 - stability * 0.68), 2)
        viral_def = round(min(0.74, 0.36 + (stability - 0.40) * 1.05 + (0.06 if "error_immunity" in caps else 0.0)), 2)
        desc_zh = "器官结构渐趋稳态：吞噬与DNA水平转移开始受排异限制，抗病毒篡改防御显著提升"
        desc_en = "Stabilizing architecture: moderate graft/HGT restriction and rising anti-viral defense"
    else:
        stage = "plastic"
        stage_zh = "🫧 原始高可塑期"
        stage_en = "🫧 Plastic Primitive"
        engulf_prob = 1.0
        graft_prob = 1.0
        hgt_prob = 1.0
        viral_def = round(min(0.30, 0.10 + stability * 0.45), 2)
        desc_zh = "早期高可塑生命体：自由进行内共生吞噬与水平基因窃取，但易受环境病毒递质改写DNA"
        desc_en = "High plasticity: open endosymbiosis & HGT, vulnerable to viral DNA tampering"

    return {
        "stage": stage,
        "stage_zh": stage_zh,
        "stage_en": stage_en,
        "stability": stability,
        "stability_pct": int(round(stability * 100)),
        "endosymbiont_count": endo_cnt,
        "endosymbiont_cap": 3,
        "engulf_allow_prob": engulf_prob,
        "graft_allow_prob": graft_prob,
        "hgt_allow_prob": hgt_prob,
        "viral_defense": viral_def,
        "viral_defense_pct": int(round(viral_def * 100)),
        "desc_zh": desc_zh,
        "desc_en": desc_en,
    }


def compute_dual_hunger(
    *,
    org: OrganismRecord,
    org_cells: list[CellRecord],
    diet: dict[str, Any],
    quota_status: dict[str, Any] | None,
    fresh_signal_count: int,
    alive_prey_count: int,
    last_digested_age_sec: float = 1e9,
) -> dict[str, Any]:
    """Dual-axis hunger model for digital lifeforms:
    1) token_hunger (0..1): LLM/Token compute scarcity (drives low-cost pure-code evolution & frugality).
    2) food_hunger (0..1): Nutritional scarcity across signals/data/information AND prey organisms
       weighted by the organism's evolved diet stage (filter_feeder -> omnivore -> apex_carnivore).
    """
    # 1) Token hunger (Token = cognitive/evolutionary energy)
    q = quota_status or {}
    hourly_budget = float(q.get("hourly_usd_budget") or 0.0)
    spent_hr = float(q.get("spent_last_hour_usd") or 0.0)
    degraded = bool(q.get("degraded"))
    if degraded:
        ratio = (spent_hr / hourly_budget) if hourly_budget > 0 else 1.0
        token_h = min(1.0, 0.80 + min(0.20, max(0.0, ratio - 1.0) * 0.25))
    elif hourly_budget > 0:
        token_h = min(0.78, max(0.05, (spent_hr / hourly_budget) * 0.75))
    else:
        token_h = 0.08
    # Extra slight token craving if organism relies on high-token spawned cells
    alive = [c for c in org_cells if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
    if alive:
        avg_spawn_tok = sum(c.spawn_tokens for c in alive) / len(alive)
        if avg_spawn_tok > 2000 and degraded:
            token_h = min(1.0, token_h + 0.08)

    # 2) Food hunger (Food = ingested signals/info/data + other prey organisms)
    if alive:
        avg_e = sum(c.energy for c in alive) / len(alive)
        satiety = float(diet.get("satiety_cap", 14.0))
        energy_deficit = max(0.0, min(1.0, (satiety - avg_e) / max(4.0, satiety)))
    else:
        energy_deficit = 1.0

    # Signal/data scarcity (0 = abundant fresh signals, 1 = dry)
    signal_deficit = max(0.0, min(1.0, 1.0 - (fresh_signal_count / 12.0)))

    # Prey/digestible organism scarcity (crucial for omnivore & apex_carnivore!)
    if alive_prey_count <= 0:
        prey_deficit = 1.0
    elif alive_prey_count == 1:
        prey_deficit = 0.65
    else:
        prey_deficit = max(0.08, 0.45 - min(0.35, (alive_prey_count - 2) * 0.12))
    if last_digested_age_sec < 300:
        prey_deficit = max(0.0, prey_deficit - 0.35)

    dcode = str(diet.get("code", "filter_feeder"))
    if dcode == "apex_carnivore":
        food_h = 0.45 * prey_deficit + 0.35 * energy_deficit + 0.20 * signal_deficit
    elif dcode == "omnivore":
        food_h = 0.30 * prey_deficit + 0.35 * energy_deficit + 0.35 * signal_deficit
    else:
        food_h = 0.10 * prey_deficit + 0.45 * energy_deficit + 0.45 * signal_deficit

    token_h = round(max(0.0, min(1.0, token_h)), 3)
    food_h = round(max(0.0, min(1.0, food_h)), 3)
    combined = round(max(token_h, food_h) * 0.65 + (token_h + food_h) * 0.175, 3)

    if token_h >= 0.75 and food_h >= 0.65:
        st_zh, st_en = "双维极度饥饿（缺Token且缺食物）", "Dual Starvation (Token & Food)"
    elif token_h >= 0.75:
        st_zh, st_en = "Token 饥饿（外脑受限·省能纯代码模式）", "Token Hungry (Frugal Pure-Code)"
    elif food_h >= 0.65:
        st_zh, st_en = "食物饥饿（急需新信号或捕食猎物）", "Food Hungry (Seeking Signals/Prey)"
    elif food_h <= 0.25 and token_h <= 0.35:
        st_zh, st_en = "双维充沛（能量与算力俱足）", "Well-Fed (Token & Food Abundant)"
    else:
        st_zh, st_en = "代谢平稳（按需摄食与演化）", "Balanced Metabolism"

    return {
        "token_hunger": token_h,
        "food_hunger": food_h,
        "combined_hunger": combined,
        "token_pct": int(round(token_h * 100)),
        "food_pct": int(round(food_h * 100)),
        "status_zh": st_zh,
        "status_en": st_en,
    }


class OrganismEcologyEngine:
    """Macro-level multi-organism dynamics: Reproduction, Mutualistic Symbiosis,
    Niche Competition, and Natural Extinction."""

    def __init__(
        self,
        runtime: CellRuntime,
        max_alive_organisms: int = 14,
        cooldown_sec: float = 30.0,
    ) -> None:
        self.runtime = runtime
        self.max_alive_organisms = max(2, min(18, int(max_alive_organisms)))
        self.cooldown_sec = cooldown_sec
        self._last_step_ts = 0.0
        self._last_distress_ts = 0.0
        self._last_token_reflex_ts = 0.0
        self._last_forage_boost_ts = 0.0
        self._last_stress_repro_ts: dict[str, float] = {}
        self._wave_idx = 0

    def enter_thanatosis(
        self,
        org: OrganismRecord,
        reason: str,
        duration_sec: float = 120.0,
    ) -> dict[str, Any]:
        """Put an organism into Thanatosis (playing dead) to deter predators & cut basal burn by 85%."""
        now = time.time()
        tr = dict(org.traits or {})
        tr["playing_dead"] = True
        tr["thanatosis_until"] = now + max(15.0, float(duration_sec))
        tr["thanatosis_count"] = int(tr.get("thanatosis_count", 0)) + 1
        org.traits = tr
        self.runtime.store.save_organism(org)
        msg = f"假死保命：「{org.name}」遭遇强敌/生存危机（{reason}），瞬间蜷缩进入假死伪装状态（耗能 -85%，大概率骗过捕食者）"
        self.runtime.store.record_organism_event(
            kind="thanatosis_enter",
            actor_org_id=org.organism_id,
            summary=msg,
            details={"reason": reason, "duration_sec": duration_sec},
            ts=now,
        )
        self.runtime.bus.publish(
            Signal(
                topic="env.organism.thanatosis",
                source="organism:ecology",
                payload={"organism_id": org.organism_id, "name": org.name, "reason": reason},
            )
        )
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {"ok": True, "kind": "thanatosis_enter", "organism_id": org.organism_id, "summary": msg}

    def _refresh_dormancy_states(
        self, alive_orgs: list[OrganismRecord], now: float | None = None
    ) -> list[dict[str, Any]]:
        """Auto-revive organisms whose thanatosis (playing dead) window has expired."""
        ts = now if now is not None else time.time()
        events: list[dict[str, Any]] = []
        for org in alive_orgs:
            tr = dict(org.traits or {})
            if tr.get("playing_dead") and float(tr.get("thanatosis_until") or 0.0) <= ts:
                tr["playing_dead"] = False
                tr.pop("thanatosis_until", None)
                org.traits = tr
                self.runtime.store.save_organism(org)
                msg = f"假死苏醒：「{org.name}」确认危险解除，结束假死伪装恢复正常活动"
                self.runtime.store.record_organism_event(
                    kind="thanatosis_wake", actor_org_id=org.organism_id, summary=msg, ts=ts
                )
                events.append({"kind": "thanatosis_wake", "organism_id": org.organism_id, "summary": msg})
        return events

    def compute_fitness(
        self,
        org: OrganismRecord,
        org_cells: list[CellRecord],
        symbiotic_strength: float = 0.0,
    ) -> float:
        alive = [c for c in org_cells if c.status == CellStatus.ALIVE.value]
        if not alive:
            return 0.0
        avg_e = sum(c.energy for c in alive) / len(alive)
        l1 = sum(1 for c in alive if c.tier == CellTier.CELL.value)
        l2 = sum(1 for c in alive if c.tier == CellTier.TISSUE.value)
        l3 = sum(1 for c in alive if c.tier == CellTier.ORGAN.value)
        pos_fb = sum(c.positive_feedback for c in alive)
        neg_fb = sum(c.negative_feedback for c in alive)
        inv = sum(c.invocations for c in alive)
        err = sum(c.error_count for c in alive)
        err_rate = (err / inv) if inv > 0 else 0.0
        avg_burn = sum(c.metabolic_rate for c in alive) / len(alive)
        caps = list((org.traits or {}).get("capabilities") or [])
        cap_bonus = len(caps) * 0.8 + (1.2 if "neural_memory_weave" in caps else 0.0)
        err_penalty = (err_rate * 4.0) if "error_immunity" in caps else (err_rate * 8.0)
        score = (
            avg_e * 0.55
            + l3 * 2.4
            + l2 * 1.4
            + min(8, l1) * 0.5
            + pos_fb * 2.0
            - neg_fb * 1.5
            - err_penalty
            - avg_burn * 1.8
            + symbiotic_strength * 2.6
            + cap_bonus
        )
        return round(max(0.0, score), 2)

    def _estimate_org_stage_level(self, org: OrganismRecord) -> int:
        evo_lvl = int((org.traits or {}).get("evolution_level", 0))
        endo_cnt = len((org.traits or {}).get("endosymbionts") or [])
        # Approximate stage level directly from accumulated evolution + endosymbionts
        approx_age = evo_lvl * 5.0 + endo_cnt * 12.0 + (30.0 if org.organism_id == "org_prime" else 0.0)
        return morphology_for_age(approx_age).level

    def evolve_organism_traits(
        self, organism_id: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        """Open-ended organism evolution: NEVER stops evolving, but higher-stage organisms
        evolve at progressively lower frequency (longer gestation cooldown between deep paradigm leaps)."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return {"ok": False, "kind": "trait_evolve", "skipped_reason": "no_alive_organisms"}

        def _is_cadence_ready(o: OrganismRecord) -> tuple[bool, dict[str, Any]]:
            lvl = self._estimate_org_stage_level(o)
            cad = evolution_cadence_for_level(lvl)
            last_ev = float((o.traits or {}).get("last_evolved_at") or 0.0)
            return (now - last_ev) >= float(cad["cooldown_sec"]), cad

        target: OrganismRecord | None = None
        target_cad: dict[str, Any] = evolution_cadence_for_level(0)
        if organism_id:
            target = next((o for o in alive_orgs if o.organism_id == organism_id), None)
            if target is not None:
                ready, target_cad = _is_cadence_ready(target)
                if not force and not ready:
                    return {
                        "ok": False,
                        "kind": "trait_evolve",
                        "skipped_reason": f"high_tier_evolution_cooldown(L{target_cad['level']}:{int(target_cad['cooldown_sec'])}s)",
                        "cadence": target_cad,
                    }
        else:
            # Lower-stage organisms have shorter cooldowns and thus naturally evolve more frequently;
            # mature higher-stage organisms still evolve whenever their deep gestation period completes!
            ready_pool: list[tuple[int, float, OrganismRecord, dict[str, Any]]] = []
            for o in alive_orgs:
                ready, cad = _is_cadence_ready(o)
                if force or ready:
                    ready_pool.append(
                        (int((o.traits or {}).get("evolution_level", 0)), float((o.traits or {}).get("last_evolved_at") or 0.0), o, cad)
                    )
            if not ready_pool:
                return {"ok": False, "kind": "trait_evolve", "skipped_reason": "all_organisms_in_evolution_gestation"}
            ready_pool.sort(key=lambda x: (x[0], x[1]))
            _, _, target, target_cad = ready_pool[0]
        if target is None:
            return {"ok": False, "kind": "trait_evolve", "error": "organism_not_found"}

        traits = dict(target.traits or {})
        evo_lvl = int(traits.get("evolution_level", 0))
        existing_morphs = list(traits.get("morph_mutations") or [])
        existing_caps = list(traits.get("capabilities") or [])

        # Pick next morphology mutation not yet acquired (or scale/refine existing)
        next_morph = next(
            (m for m in MORPH_MUTATION_CATALOG if m["code"] not in existing_morphs),
            MORPH_MUTATION_CATALOG[evo_lvl % len(MORPH_MUTATION_CATALOG)],
        )
        if next_morph["code"] not in existing_morphs:
            existing_morphs.append(next_morph["code"])

        # Pick next organism capability — and once all base capabilities exist, synthesize unbounded transcendent tiers!
        next_cap = next(
            (c for c in ORGANISM_CAPABILITY_CATALOG if c["code"] not in existing_caps),
            None,
        )
        transcendent_note = ""
        if next_cap is not None:
            existing_caps.append(next_cap["code"])
            target.metabolic_bias = round(
                max(0.68, min(1.35, target.metabolic_bias * float(next_cap["metabolic_mult"]))),
                3,
            )
        else:
            t_rank = int(traits.get("transcendent_tier", 0)) + 1
            traits["transcendent_tier"] = t_rank
            motifs = ("深层皮层重塑", "低熵稳态共振", "高维跨网协同", "表观基因结晶")
            motif_zh = motifs[(t_rank - 1) % len(motifs)]
            cap_code = f"transcendent_t{t_rank}"
            if cap_code not in existing_caps:
                existing_caps.append(cap_code)
            target.metabolic_bias = round(max(0.62, target.metabolic_bias * 0.985), 3)
            transcendent_note = f" + 高阶永续突破「{motif_zh} Tier {t_rank}」"

        body_scale = round(
            min(1.36, max(0.88, float(traits.get("body_scale", 1.0)) + (0.03 if evo_lvl % 2 == 0 else -0.01))),
            2,
        )
        traits["evolution_level"] = evo_lvl + 1
        traits["last_evolved_at"] = now
        traits["appendage_mod"] = next_morph["code"]
        traits["morph_mutations"] = existing_morphs
        traits["capabilities"] = existing_caps[-14:]
        traits["body_scale"] = body_scale
        hist = list(traits.get("history") or [])
        cap_desc = (f" + 新能力「{next_cap['zh']}」" if next_cap else "") + transcendent_note
        summary = (
            f"生命体「{target.name}」发生第 {evo_lvl + 1} 次深度进化（{target_cad['freq_zh']}）："
            f"强化「{next_morph['zh']}」{cap_desc}（体型系数 {body_scale}x，代谢偏置 {target.metabolic_bias}）"
        )
        hist.insert(
            0,
            {
                "level": evo_lvl + 1,
                "morph": next_morph["code"],
                "capability": next_cap["code"] if next_cap else None,
                "summary": summary,
                "ts": now,
            },
        )
        traits["history"] = hist[:12]
        target.traits = traits
        self.runtime.store.save_organism(target)

        # Apply tangible physiological effect to the organism's living cells!
        org_cells = [
            c
            for c in self.runtime.store.list_cells(status=CellStatus.ALIVE.value)
            if (c.organism_id or "org_prime") == target.organism_id and c.kind == "differentiated"
        ]
        if next_cap and next_cap["code"] == "error_immunity" and org_cells:
            weakest = min(org_cells, key=lambda c: c.energy)
            self.runtime.metabolism.adjust(weakest, +0.4, f"trait_immunity:{target.organism_id}")
        elif next_cap and next_cap["code"] == "hyper_metabolism":
            for c in org_cells:
                c.metabolic_rate = round(max(0.08, c.metabolic_rate * 0.92), 3)
                self.runtime.store.save_cell(c)

        self.runtime.store.record_organism_event(
            kind="trait_evolve",
            actor_org_id=target.organism_id,
            summary=summary,
            details={
                "evolution_level": evo_lvl + 1,
                "morph": next_morph["code"],
                "capability": next_cap["code"] if next_cap else None,
            },
            ts=now,
        )
        sig = Signal(
            topic="env.organism.evolved",
            source="organism:ecology",
            payload={
                "organism_id": target.organism_id,
                "name": target.name,
                "evolution_level": evo_lvl + 1,
                "morph": next_morph["code"],
                "capability": next_cap["code"] if next_cap else None,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": "trait_evolve",
            "organism_id": target.organism_id,
            "name": target.name,
            "traits": traits,
            "summary": summary,
        }

    def _select_pair(
        self,
        actor_org_id: str | None = None,
        target_org_id: str | None = None,
        allow_prime_as_target: bool = False,
    ) -> tuple[OrganismRecord, OrganismRecord, dict[str, list[CellRecord]]] | None:
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if len(alive_orgs) < 2:
            return None
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)

        scored = sorted(
            [
                (self.compute_fitness(o, by_org.get(o.organism_id, [])), o)
                for o in alive_orgs
            ],
            key=lambda x: x[0],
            reverse=True,
        )
        actor = (
            next((o for _, o in scored if o.organism_id == actor_org_id), None)
            if actor_org_id
            else scored[0][1]
        )
        if actor is None:
            return None
        target = None
        if target_org_id and target_org_id != actor.organism_id:
            target = next((o for _, o in scored if o.organism_id == target_org_id), None)
        if target is None:
            sp_freq: dict[str, int] = {}
            for _, o in scored:
                sp_freq[o.species_code] = sp_freq.get(o.species_code, 0) + 1
            # Prefer redundant species (>=2 alive) over wiping out a solitary unique species,
            # while still allowing solitary selection when no redundant target exists.
            cand_targets = [
                (fit, o)
                for fit, o in scored
                if o.organism_id != actor.organism_id
                and (allow_prime_as_target or o.organism_id != "org_prime")
                and by_org.get(o.organism_id)
            ]
            cand_targets.sort(
                key=lambda x: (
                    0 if sp_freq.get(x[1].species_code, 1) >= 2 else 1,
                    x[0],
                )
            )
            if cand_targets:
                target = cand_targets[0][1]
        if target is None:
            return None
        return actor, target, by_org

    def endosymbiosis_engulf(
        self,
        host_org_id: str | None = None,
        prey_org_id: str | None = None,
        force: bool = False,
        rng_roll: float | None = None,
    ) -> dict[str, Any]:
        """Whole-organism endosymbiosis (like eukaryotic engulfment of chloroplasts/mitochondria):
        Host engulfs an entire smaller organism as permanent functional organelles — progressively
        restricted as host evolves into a stabilized mature organism to prevent functional regression."""
        now = time.time()
        pair = self._select_pair(
            actor_org_id=host_org_id,
            target_org_id=prey_org_id,
            allow_prime_as_target=False,
        )
        if pair is None:
            return {"ok": False, "kind": "endosymbiosis", "skipped_reason": "need_host_and_non_prime_prey"}
        host, prey, by_org = pair
        prey_cells = by_org.get(prey.organism_id, [])
        if not prey_cells:
            return {"ok": False, "kind": "endosymbiosis", "skipped_reason": "prey_has_no_living_cells"}

        # Evolutionary Canalization Barrier: mature stabilized organisms restrict whole-body engulfment
        stab = compute_genomic_stability(host)
        roll = rng_roll if rng_roll is not None else random.random()
        if not force and (stab["engulf_allow_prob"] <= 0.0 or roll > stab["engulf_allow_prob"]):
            msg = (
                f"基因稳态限制：「{host.name}」已进化至{stab['stage_zh']}（稳态度 {stab['stability_pct']}% · "
                f"已融内共生器 {stab['endosymbiont_count']}/{stab['endosymbiont_cap']}），拒绝继续全体吞噬「{prey.name}」以防止自身核心功能失稳退化"
            )
            self.runtime.store.record_organism_event(
                kind="genomic_immunity",
                actor_org_id=host.organism_id,
                target_org_id=prey.organism_id,
                summary=msg,
                details={"action": "endosymbiosis", "stability": stab},
                ts=now,
            )
            return {
                "ok": False,
                "blocked_by_stability": True,
                "kind": "genomic_immunity",
                "skipped_reason": "genomic_stability_endosymbiosis_limit",
                "stability": stab,
                "summary": msg,
            }

        # Reassign ALL living functional cells/tissues/organs of prey into host!
        absorbed_ids: list[str] = []
        for c in prey_cells:
            c.organism_id = host.organism_id
            if "[内共生:" not in c.role:
                c.role = f"[内共生:{prey.name}] {c.role}"
            c.metabolic_rate = round(max(0.08, c.metabolic_rate * 0.90), 3)  # Endosymbiotic efficiency gain
            self.runtime.store.save_cell(c)
            absorbed_ids.append(c.cell_id)

        # Merge prey's evolved capabilities & traits into host's genome
        h_traits = dict(host.traits or {})
        p_traits = dict(prey.traits or {})
        endos = list(h_traits.get("endosymbionts") or [])
        endos.insert(
            0,
            {
                "organism_id": prey.organism_id,
                "name": prey.name,
                "species_code": prey.species_code,
                "units_absorbed": len(absorbed_ids),
                "ts": now,
            },
        )
        h_traits["endosymbionts"] = endos[:10]
        h_caps = list(h_traits.get("capabilities") or [])
        for cap in (p_traits.get("capabilities") or []):
            if cap not in h_caps:
                h_caps.append(cap)
        if "endosymbiotic_organelle" not in h_caps:
            h_caps.append("endosymbiotic_organelle")
        h_traits["capabilities"] = h_caps
        h_morphs = list(h_traits.get("morph_mutations") or [])
        for mm in (p_traits.get("morph_mutations") or []):
            if mm not in h_morphs:
                h_morphs.append(mm)
        h_traits["morph_mutations"] = h_morphs
        h_traits["evolution_level"] = int(h_traits.get("evolution_level", 0)) + 1
        host.traits = h_traits
        self.runtime.store.save_organism(host)

        # Mark engulfed organism as endosymbiont (living inside host as functional organelle!)
        prey.status = "endosymbiont"
        prey.extinct_reason = f"被「{host.name}」全体内共生吞噬，化为其功能性内共生器官（类似叶绿体/线粒体共生）"
        prey.extinct_at = now
        self.runtime.store.save_organism(prey)
        self.runtime.store.remove_relations_for_organism(prey.organism_id)

        summary = (
            f"全体内共生吞噬：「{host.name}」将「{prey.name}」整体吸收为体内功能性内共生细胞器"
            f"（整合 {len(absorbed_ids)} 个器官/组织/细胞，代谢率降低 10%）"
        )
        self.runtime.store.upsert_organism_relation(
            host.organism_id,
            prey.organism_id,
            "endosymbiosis",
            strength=1.0,
            shared_topics=[],
            benefit_note=summary,
        )
        self.runtime.store.record_organism_event(
            kind="endosymbiosis",
            actor_org_id=host.organism_id,
            target_org_id=prey.organism_id,
            summary=summary,
            details={"absorbed_cells": absorbed_ids, "prey_species": prey.species_code},
            ts=now,
        )
        sig = Signal(
            topic="env.organism.endosymbiosis",
            source="organism:ecology",
            payload={
                "host_id": host.organism_id,
                "prey_id": prey.organism_id,
                "absorbed_count": len(absorbed_ids),
                "summary": summary,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": "endosymbiosis",
            "host_id": host.organism_id,
            "prey_id": prey.organism_id,
            "absorbed_cells": absorbed_ids,
            "summary": summary,
        }

    def predate_partial_unit(
        self,
        predator_org_id: str | None = None,
        victim_org_id: str | None = None,
        force: bool = False,
        rng_roll: float | None = None,
    ) -> dict[str, Any]:
        """Partial predation / assimilation: predator captures one functional Organ, Tissue, or Cell
        from a rival organism — restricted in stabilized mature organisms due to organ-graft rejection."""
        now = time.time()
        pair = self._select_pair(
            actor_org_id=predator_org_id,
            target_org_id=victim_org_id,
            allow_prime_as_target=True,
        )
        if pair is None:
            return {"ok": False, "kind": "predate_unit", "skipped_reason": "need_two_organisms"}
        pred, victim, by_org = pair
        v_cells = by_org.get(victim.organism_id, [])
        if not v_cells:
            return {"ok": False, "kind": "predate_unit", "skipped_reason": "victim_no_units"}

        stab = compute_genomic_stability(pred)
        roll = rng_roll if rng_roll is not None else random.random()
        if not force and roll > stab["graft_allow_prob"]:
            msg = (
                f"器官嫁接免疫排异：「{pred.name}」处于{stab['stage_zh']}（稳态度 {stab['stability_pct']}% · "
                f"异体嫁接放行率 {int(stab['graft_allow_prob']*100)}%），排斥直接吸收「{victim.name}」的异体器官单元以防功能退化"
            )
            self.runtime.store.record_organism_event(
                kind="genomic_immunity",
                actor_org_id=pred.organism_id,
                target_org_id=victim.organism_id,
                summary=msg,
                details={"action": "predate_unit", "stability": stab},
                ts=now,
            )
            return {
                "ok": False,
                "blocked_by_stability": True,
                "kind": "genomic_immunity",
                "skipped_reason": "genomic_stability_graft_limit",
                "stability": stab,
                "summary": msg,
            }

        # Pick highest-value unit (prefer organ > tissue > cell with highest energy)
        tier_rank = {"organ": 3, "tissue": 2, "cell": 1}
        v_cells.sort(key=lambda c: (tier_rank.get(c.tier, 0), c.energy), reverse=True)
        captured = v_cells[0]
        captured.organism_id = pred.organism_id
        if "[掠夺吸收:" not in captured.role:
            captured.role = f"[掠夺吸收:原属{victim.name}] {captured.role}"
        self.runtime.store.save_cell(captured)

        # If victim is non-prime and just lost its last living differentiated cell, it goes extinct
        remaining = [c for c in v_cells if c.cell_id != captured.cell_id]
        victim_extinct = False
        if not remaining and victim.organism_id != "org_prime":
            victim.status = "extinct"
            victim.extinct_reason = f"核心单元 {captured.name} 被「{pred.name}」掠夺后耗竭灭绝"
            victim.extinct_at = now
            self.runtime.store.save_organism(victim)
            victim_extinct = True

        summary = (
            f"部分单元掠夺：「{pred.name}」从「{victim.name}」掠夺并整合了 {captured.tier} 单元 "
            f"「{captured.name}」作为自身组成部分"
            + ("（目标因此灭绝）" if victim_extinct else "")
        )
        self.runtime.store.upsert_organism_relation(
            pred.organism_id,
            victim.organism_id,
            "predation",
            strength=0.85,
            shared_topics=list(captured.subscribes)[:4],
            benefit_note=summary,
        )
        self.runtime.store.record_organism_event(
            kind="predate_unit",
            actor_org_id=pred.organism_id,
            target_org_id=victim.organism_id,
            summary=summary,
            details={"captured_cell_id": captured.cell_id, "tier": captured.tier, "victim_extinct": victim_extinct},
            ts=now,
        )
        sig = Signal(
            topic="env.organism.unit_captured",
            source="organism:ecology",
            payload={"predator_id": pred.organism_id, "victim_id": victim.organism_id, "cell_id": captured.cell_id},
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": "predate_unit",
            "predator_id": pred.organism_id,
            "victim_id": victim.organism_id,
            "captured_cell_id": captured.cell_id,
            "captured_name": captured.name,
            "victim_extinct": victim_extinct,
            "summary": summary,
        }

    def horizontal_dna_transfer(
        self,
        direction: str = "steal",  # "steal" (DNA掠夺) | "inject" (DNA注入)
        actor_org_id: str | None = None,
        target_org_id: str | None = None,
        force: bool = False,
        rng_roll: float | None = None,
    ) -> dict[str, Any]:
        """Horizontal Gene Transfer (HGT):
        - 'steal': actor steals verified Python DNA from target (restricted as actor stabilizes);
        - 'inject': actor injects Python DNA into target (blocked by target's anti-viral immune defense)."""
        now = time.time()
        pair = self._select_pair(
            actor_org_id=actor_org_id,
            target_org_id=target_org_id,
            allow_prime_as_target=True,
        )
        if pair is None:
            return {"ok": False, "kind": f"dna_{direction}", "skipped_reason": "need_two_organisms"}
        actor, target, by_org = pair

        donor = target if direction == "steal" else actor
        recipient = actor if direction == "steal" else target

        stab = compute_genomic_stability(recipient)
        roll = rng_roll if rng_roll is not None else random.random()
        if not force:
            if direction == "steal" and roll > stab["hgt_allow_prob"]:
                msg = (
                    f"基因稳态限制：「{recipient.name}」处于{stab['stage_zh']}（稳态度 {stab['stability_pct']}% · "
                    f"DNA窃取放行率 {int(stab['hgt_allow_prob']*100)}%），主动限制窃取「{donor.name}」外来基因以保持自身核心稳定"
                )
                self.runtime.store.record_organism_event(
                    kind="genomic_immunity",
                    actor_org_id=recipient.organism_id,
                    target_org_id=donor.organism_id,
                    summary=msg,
                    details={"action": "dna_steal", "stability": stab},
                    ts=now,
                )
                return {
                    "ok": False,
                    "blocked_by_stability": True,
                    "kind": "genomic_immunity",
                    "skipped_reason": "genomic_stability_hgt_limit",
                    "stability": stab,
                    "summary": msg,
                }
            if direction == "inject" and roll < stab["viral_defense"]:
                msg = (
                    f"免疫防线拦截外来DNA注入：「{recipient.name}」({stab['stage_zh']} · 抗篡改防御 {stab['viral_defense_pct']}%) "
                    f"成功拦截来自「{donor.name}」的异源 DNA 注入，守住了基因组完整性"
                )
                self.runtime.store.record_organism_event(
                    kind="viral_dna_blocked",
                    actor_org_id=recipient.organism_id,
                    target_org_id=donor.organism_id,
                    summary=msg,
                    details={"action": "dna_inject", "stability": stab},
                    ts=now,
                )
                return {
                    "ok": False,
                    "blocked_by_immunity": True,
                    "kind": "viral_dna_blocked",
                    "skipped_reason": "viral_immunity_blocked_inject",
                    "stability": stab,
                    "summary": msg,
                }
        donor_cells = [
            c
            for c in by_org.get(donor.organism_id, [])
            if c.code_path and Path(c.code_path).exists()
        ]
        if not donor_cells:
            return {"ok": False, "kind": f"dna_{direction}", "skipped_reason": "donor_missing_dna_code"}

        donor_cells.sort(key=lambda c: (c.energy + c.positive_feedback * 2), reverse=True)
        src_cell = donor_cells[0]
        dna_code = Path(src_cell.code_path).read_text(encoding="utf-8")  # type: ignore[arg-type]
        short_tag = uuid.uuid4().hex[:4]
        tag_lbl = "掠夺DNA" if direction == "steal" else "注入DNA"
        new_name = f"hgt_{direction}_{src_cell.name[:22]}_{short_tag}"
        smoke_topic = (src_cell.subscribes[0] if src_cell.subscribes else "env.rss.item").replace("*", "probe")

        ok_m, child = self.runtime.mount_differentiated_cell(
            name=new_name,
            role=f"[{tag_lbl}:源自{donor.name}/{src_cell.name}] {src_cell.role}",
            subscribes=list(src_cell.subscribes),
            emits=list(src_cell.emits),
            code=dna_code,
            smoke_tests=[
                {
                    "signal": {"topic": smoke_topic, "payload": {"title": "hgt probe", "summary": "ok", "severity": "info"}},
                    "expect_min_events": 0,
                }
            ],
            rationale=f"水平基因转移({direction})：{donor.name} -> {recipient.name}",
            parent_id=src_cell.cell_id,
            generation=max(1, src_cell.generation + 1),
            tier=src_cell.tier,
            lineage_op=f"hgt_{direction}",
            lineage_extra={"donor_org": donor.organism_id, "recipient_org": recipient.organism_id},
            organism_id=recipient.organism_id,
        )
        if not ok_m or not isinstance(child, CellRecord):
            return {"ok": False, "kind": f"dna_{direction}", "error": str(child)}

        # Also transfer one evolved trait/capability horizontally into recipient!
        d_traits = dict(donor.traits or {})
        r_traits = dict(recipient.traits or {})
        transferred_cap: str | None = None
        r_caps = list(r_traits.get("capabilities") or [])
        for cap in (d_traits.get("capabilities") or []):
            if cap not in r_caps:
                r_caps.append(cap)
                transferred_cap = cap
                break
        if transferred_cap is None and "horizontal_gene_hybrid" not in r_caps:
            r_caps.append("horizontal_gene_hybrid")
            transferred_cap = "horizontal_gene_hybrid"
        r_traits["capabilities"] = r_caps
        hgt_log = list(r_traits.get("hgt_dna") or [])
        hgt_log.insert(
            0,
            {
                "direction": direction,
                "from_org": donor.name,
                "source_cell": src_cell.name,
                "new_cell_id": child.cell_id,
                "trait": transferred_cap,
                "ts": now,
            },
        )
        r_traits["hgt_dna"] = hgt_log[:10]
        r_traits["evolution_level"] = int(r_traits.get("evolution_level", 0)) + 1
        recipient.traits = r_traits
        self.runtime.store.save_organism(recipient)

        if direction == "steal":
            summary = (
                f"DNA 掠夺：「{actor.name}」从「{target.name}」窃取了 {src_cell.name} 的 Python DNA "
                f"并整合为杂交单元 {child.name}（获得特性 {transferred_cap}）"
            )
        else:
            summary = (
                f"DNA 注入：「{actor.name}」将自身 {src_cell.name} 的 Python DNA 水平注入「{target.name}」，"
                f"改写并植入新单元 {child.name}（注入特性 {transferred_cap}）"
            )

        self.runtime.store.upsert_organism_relation(
            actor.organism_id,
            target.organism_id,
            "hgt",
            strength=0.8,
            shared_topics=list(src_cell.subscribes)[:4],
            benefit_note=summary,
        )
        self.runtime.store.record_organism_event(
            kind=f"dna_{direction}",
            actor_org_id=actor.organism_id,
            target_org_id=target.organism_id,
            summary=summary,
            details={"source_cell": src_cell.cell_id, "new_cell_id": child.cell_id, "trait": transferred_cap},
            ts=now,
        )
        sig = Signal(
            topic="env.organism.dna_transfer",
            source="organism:ecology",
            payload={"direction": direction, "donor_id": donor.organism_id, "recipient_id": recipient.organism_id, "new_cell_id": child.cell_id},
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": f"dna_{direction}",
            "donor_id": donor.organism_id,
            "recipient_id": recipient.organism_id,
            "new_cell_id": child.cell_id,
            "transferred_trait": transferred_cap,
            "summary": summary,
        }

    def _org_topics(self, org_cells: list[CellRecord]) -> set[str]:
        topics: set[str] = set()
        for c in org_cells:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                topics.update(c.subscribes)
        return topics

    def effective_carrying_cap(self, biosphere: dict[str, Any] | None = None) -> int:
        if not biosphere:
            return self.max_alive_organisms
        return max(2, min(self.max_alive_organisms, int(biosphere.get("carrying_capacity", self.max_alive_organisms))))

    @staticmethod
    def _org_tier_level(org: OrganismRecord, org_cells: list[CellRecord]) -> int:
        """Single source of truth for organism evolutionary level used across BOTH
        population pyramid physics AND morphology rendering (eliminates L1/L2 mismatch!)."""
        tr = org.traits or {}
        if org.organism_id == "org_prime":
            return max(5, int(tr.get("target_tier", 8)))
        if "target_tier" in tr and tr["target_tier"] is not None:
            return max(0, int(tr["target_tier"]))
        own_gens = sum(max(1, c.generation) for c in org_cells)
        age_yrs = min(11.5, len(org_cells) * 0.75 + own_gens * 0.55)
        return morphology_for_age(age_yrs).level

    def _org_population_size(self, org: OrganismRecord, lvl: int) -> int:
        tr = org.traits or {}
        init_p, cap_p = default_population_bounds_for_level(lvl)
        raw = tr.get("population_size")
        if raw is None:
            return init_p
        return max(1, min(cap_p, int(raw)))

    def ensure_ancestral_prime_swarm(self) -> dict[str, Any] | None:
        """Because org_prime evolved upward into a rare L5-L8+ apex superorganism, ensure the
        ancestral low-tier L0 '元祖原生胞群' basal species STILL thrives in huge numbers at the food-web base!"""
        alive = self.runtime.store.list_organisms(status="alive")
        has_basal_prime = any(
            o.organism_id != "org_prime"
            and str((o.traits or {}).get("base_clade") or o.species_code.split("__")[0]) == "prime_generalist"
            and int((o.traits or {}).get("target_tier", 1)) <= 1
            for o in alive
        )
        if has_basal_prime or len(alive) > self.max_alive_organisms:
            return None
        prime = self.runtime.store.get_organism("org_prime")
        if prime is None:
            return None
        p_cells = [
            c
            for c in self.runtime.store.alive_cells()
            if (c.organism_id or "org_prime") == "org_prime" and c.kind == "differentiated"
        ]
        if not p_cells:
            return None
        seed = max(p_cells, key=lambda c: c.energy)
        now = time.time()
        short = uuid.uuid4().hex[:4]
        org_id = f"org_prime_ancestral_{short}"
        sp_code = "prime_proto_ancestral"
        name = f"元祖原生胞群 #{len(self.runtime.store.list_organisms()) + 1}"
        summary = (
            f"低阶母源族群留存：高阶「{prime.name}」演化跃迁后，原始 L0 级低等「{name}」（初始种群 ×180）"
            "仍在生态底层大规模繁衍生息，作为金字塔基石供养整个群落"
        )
        basal_org = OrganismRecord(
            organism_id=org_id,
            name=name,
            species_code=sp_code,
            stem_goal="最原始低耗能 L0 单细胞原生胞大群落：高频滤食原始信息流并维系生态金字塔底座",
            parent_organism_id="org_prime",
            founder_cell_id=seed.cell_id,
            founder_cell_name=seed.name,
            metabolic_bias=0.72,
            palette=["#58a6ff", "#79c0ff", "#a5d6ff"],
            mutation_reason=summary,
            status="alive",
            generation=1,
            offspring_count=0,
            traits={
                "base_clade": "prime_generalist",
                "target_tier": 0,
                "speciation_stage": "ancestral",
                "population_size": 760,
                "evolution_level": 0,
                "morph_mutations": [],
                "capabilities": ["rapid_mitosis"],
            },
            created_at=now,
        )
        self.runtime.store.save_organism(basal_org)
        cell_out = f"cell.prime_proto_{short}.out"
        l1_code = (
            "def handle(signal):\n"
            "    p = signal.get('payload') or {}\n"
            "    t = str(p.get('title') or signal.get('topic'))[:120]\n"
            f"    return [{{'topic': {cell_out!r}, 'payload': {{'title': t, 'summary': t}}}}]\n"
        )
        self.runtime.mount_differentiated_cell(
            name=f"prime_proto_basal_cell_{short}",
            role=f"「{name}」原始低耗能滤食原胞",
            subscribes=["env.rss.item", "env.world.*"],
            emits=[cell_out],
            code=l1_code,
            smoke_tests=[{"signal": {"topic": "env.rss.item", "payload": {"title": "proto"}}, "expect_min_events": 1}],
            rationale=summary,
            parent_id=seed.cell_id,
            generation=1,
            tier=CellTier.CELL.value,
            lineage_op="reproduce",
            organism_id=org_id,
        )
        self.runtime.store.record_organism_event(
            kind="reproduce",
            actor_org_id="org_prime",
            target_org_id=org_id,
            summary=summary,
            details={"population_size": 180, "target_tier": 0},
            ts=now,
        )
        return {"ok": True, "kind": "reproduce", "organism_id": org_id, "population_size": 760, "summary": summary}

    def grow_swarm_populations(self, biosphere: dict[str, Any] | None = None) -> None:
        """Logistic biomass population growth for low/mid-tier swarms vs solitary high-tier apexes."""
        ab_p = float((biosphere or {}).get("abiotic_pressure", 0.15))
        alive = self.runtime.store.list_organisms(status="alive")
        cells = self.runtime.store.alive_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in cells:
            if c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        # Count recent real signals per feeding guild so species whose food is abundant BLOOM!
        recent_sigs = self.runtime.store.recent_signals(limit=80)
        guild_food: dict[str, int] = {k: 0 for k in FEEDING_GUILDS}
        for s in recent_sigs:
            g = classify_signal_guild(str(s.get("topic") or ""), s.get("payload") if isinstance(s.get("payload"), dict) else None)
            guild_food[g] = guild_food.get(g, 0) + 1

        # Group alive organisms by unified level to enforce STRICT monotonic Lindeman Pyramid:
        # total_pop(L0) > total_pop(L1) > total_pop(L2) > total_pop(L3) > total_pop(L4) > total_pop(L5+)!
        by_lvl: dict[int, list[tuple[OrganismRecord, list[CellRecord]]]] = {}
        for o in alive:
            oc = by_org.get(o.organism_id, [])
            lvl = self._org_tier_level(o, oc)
            by_lvl.setdefault(lvl, []).append((o, oc))

        # 1) First update each organism's logistic growth weighted by its primary food guild supply
        lvl_totals: dict[int, int] = {}
        for lvl in sorted(by_lvl.keys()):
            init_p, cap_p = default_population_bounds_for_level(lvl)
            group = by_lvl[lvl]
            # Strict Lindeman ceiling: total biomass at level L <= 58% of level below it (when below exists!)
            lower_tot = sum(lvl_totals.get(lv, 0) for lv in range(0, lvl) if lv in lvl_totals)
            prev_lvl_tot = lvl_totals.get(lvl - 1, lower_tot)
            level_total_cap = (
                max(len(group) * 2, int(prev_lvl_tot * 0.58))
                if (lvl >= 1 and prev_lvl_tot > 0)
                else cap_p * max(1, len(group))
            )
            per_org_cap = max(2, min(cap_p, level_total_cap // max(1, len(group))))
            tot_here = 0
            for o, oc in group:
                tr = dict(o.traits or {})
                cur_p = int(tr.get("population_size") or init_p)
                if lvl >= 5:
                    new_p = 1
                else:
                    avg_e = (sum(c.energy for c in oc) / len(oc)) if oc else 8.0
                    guild_c = feeding_guild_for_organism(o)["code"]
                    food_cnt = guild_food.get(guild_c, 0)
                    food_boost = 1.32 if food_cnt >= 6 else (1.10 if food_cnt >= 2 else 0.90)
                    r = (0.30 if lvl == 0 else (0.20 if lvl == 1 else (0.14 if lvl == 2 else 0.08))) * food_boost
                    if cur_p > per_org_cap:
                        # Strict Lindeman carrying ceiling: an upper tier cannot exceed lower-tier trophic support!
                        new_p = per_org_cap
                    elif avg_e < 6.0 or ab_p >= 0.72:
                        new_p = max(2, cur_p - max(1, int(round(cur_p * 0.12))))
                    else:
                        eff_cap = max(min(init_p, per_org_cap), int(round(per_org_cap * max(0.4, 1.0 - ab_p * 0.45))))
                        delta = int(round(cur_p * r * max(0.05, 1.0 - cur_p / max(1, eff_cap))))
                        if delta == 0 and cur_p < eff_cap:
                            delta = 1
                        new_p = max(2, min(per_org_cap, cur_p + delta))
                if tr.get("population_size") != new_p:
                    tr["population_size"] = new_p
                    o.traits = tr
                    self.runtime.store.save_organism(o)
                tot_here += new_p
            lvl_totals[lvl] = tot_here

    def pyramid_counts(self) -> dict[str, int]:
        alive = self.runtime.store.list_organisms(status="alive")
        cells = self.runtime.store.alive_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in cells:
            if c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        low = mid = high = 0
        low_pop = mid_pop = high_pop = 0
        for o in alive:
            lvl = self._org_tier_level(o, by_org.get(o.organism_id, []))
            pop = self._org_population_size(o, lvl)
            if lvl <= 2:
                low += 1
                low_pop += pop
            elif lvl <= 4:
                mid += 1
                mid_pop += pop
            else:
                high += 1
                high_pop += pop
        by_lvl_pop: dict[int, int] = {}
        for o in alive:
            lv = self._org_tier_level(o, by_org.get(o.organism_id, []))
            by_lvl_pop[lv] = by_lvl_pop.get(lv, 0) + self._org_population_size(o, lv)
        sorted_lvls = sorted(by_lvl_pop.keys())
        strict_mono = all(
            by_lvl_pop[sorted_lvls[i]] > by_lvl_pop[sorted_lvls[i + 1]]
            for i in range(len(sorted_lvls) - 1)
        )
        return {
            "low_tier": low,
            "mid_tier": mid,
            "high_tier": high,
            "low_pop": low_pop,
            "mid_pop": mid_pop,
            "high_pop": high_pop,
            "by_level_pop": by_lvl_pop,
            "strict_monotonic": strict_mono,
            "total_alive": len(alive),
            "total_individuals": low_pop + mid_pop + high_pop,
            "healthy": strict_mono and low > high and low_pop > high_pop,
        }

    def attempt_divergent_evolution_leap(
        self,
        parent_org_id: str | None = None,
        *,
        biosphere: dict[str, Any] | None = None,
        force: bool = False,
        willing_roll: float | None = None,
        adapt_roll: float | None = None,
    ) -> dict[str, Any]:
        """True Darwinian Cladogenesis (Branching Speciation under Natural Selection):
        1) Ancestral low/mid-tier species STAYS ALIVE at its own ecological niche;
        2) Not every individual chooses to mutate (~35% conservative individuals decline);
        3) Mutating individual buds a BRAND-NEW SEPARATE SPECIES at tier +1 (two distinct species!);
        4) Enforces the Ecological Pyramid law (low_tier MUST always outnumber high_tier);
        5) Environmental Adaptation Trial: ~40% of mutants fail to adapt & go extinct as fossils,
           while adapted mutants survive as incipient new species and stabilize once they reproduce!"""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        eff_cap = self.max_alive_organisms if force else self.effective_carrying_cap(biosphere)
        if not force and len(alive_orgs) >= eff_cap:
            return {"ok": False, "kind": "divergent_speciation", "skipped_reason": f"carrying_cap({eff_cap})"}

        all_cells = self.runtime.store.alive_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            if c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)

        pyr = self.pyramid_counts()
        candidates: list[tuple[int, OrganismRecord, list[CellRecord]]] = []
        for o in alive_orgs:
            if parent_org_id and o.organism_id != parent_org_id:
                continue
            oc = by_org.get(o.organism_id, [])
            if not oc:
                continue
            lvl = self._org_tier_level(o, oc)
            # Ecological Pyramid Guard: enforce strict tier balance (L2 lineages capped at <=4 so L0/L1 dominate!)
            next_lvl = lvl + 1
            lvl_counts: dict[int, int] = {}
            for o2 in alive_orgs:
                lv2 = self._org_tier_level(o2, by_org.get(o2.organism_id, []))
                lvl_counts[lv2] = lvl_counts.get(lv2, 0) + 1
            if not force and next_lvl == 2 and lvl_counts.get(2, 0) >= 4:
                continue
            if not force and next_lvl >= 5 and pyr["low_tier"] <= pyr["high_tier"] + 1:
                continue
            if not force and 3 <= next_lvl <= 4 and pyr["low_tier"] <= pyr["mid_tier"] + 1:
                continue
            candidates.append((lvl, o, oc))

        if not candidates:
            return {
                "ok": False,
                "kind": "divergent_speciation",
                "skipped_reason": "pyramid_guard_needs_more_low_tier_species",
                "pyramid": pyr,
            }

        # True 3-tier pyramid building:
        # When mid-tier (L3-L4) is sparse (<2) and low-tier base is abundant (>=4), prioritize L2 -> L3
        # branching so healthy active mid-tier populations emerge (low >> mid >> high)!
        need_mid = pyr["mid_tier"] < 2 and pyr["low_tier"] >= 4
        if need_mid:
            candidates.sort(key=lambda x: (0 if x[0] == 2 else (1 if x[0] == 3 else 2), x[0], -len(x[2])))
        else:
            candidates.sort(key=lambda x: (x[0], -len(x[2])))
        cur_lvl, parent, p_cells = candidates[0]
        target_lvl = cur_lvl + 1

        # 1) Not every individual is willing/prone to mutate (conservative lineage stays stable!)
        w_roll = willing_roll if willing_roll is not None else random.random()
        if w_roll < 0.35:
            msg = (
                f"守成拒绝变异：「{parent.name}」(L{cur_lvl}) 选择维持已验证的低耗能稳态构型，拒绝向 L{target_lvl} 冒险变异"
            )
            self.runtime.store.record_organism_event(
                kind="mutation_declined",
                actor_org_id=parent.organism_id,
                summary=msg,
                details={"cur_level": cur_lvl, "declined_target": target_lvl},
                ts=now,
            )
            return {
                "ok": True,
                "mutated": False,
                "kind": "mutation_declined",
                "organism_id": parent.organism_id,
                "summary": msg,
            }

        # 2) Divergent Mutation occurs -> creates a BRAND-NEW SEPARATE SPECIES while parent STAYS ALIVE!
        p_tr = dict(parent.traits or {})
        base_clade = str(p_tr.get("base_clade") or parent.species_code.split("__")[0])
        if base_clade not in EVOLUTIONARY_CLADES:
            base_clade = "prime_generalist"
        short_tag = uuid.uuid4().hex[:4]
        new_species_code = f"{base_clade}__l{target_lvl}_{short_tag}"
        branch_pick = SUB_BRANCH_MODS[(target_lvl + len(alive_orgs)) % len(SUB_BRANCH_MODS)]
        st_obj = morphology_stage_for_level(target_lvl, species_code=base_clade, evo_branch=branch_pick["code"])
        seq = len(self.runtime.store.list_organisms()) + 1
        new_org_id = f"org_{new_species_code}"
        new_name = f"{st_obj.name_zh} #{seq}"

        # 3) Natural Selection / Environmental Adaptation Trial!
        ab_p = float((biosphere or {}).get("abiotic_pressure", 0.15))
        p_avg_e = sum(c.energy for c in p_cells) / max(1, len(p_cells))
        # Adaptation success probability depends on real environment + parent energy + abiotic pressure (~58%-65%)
        adapt_prob = max(0.28, min(0.76, 0.62 - ab_p * 0.32 + (0.06 if p_avg_e >= 12.0 else -0.08)))
        a_roll = adapt_roll if adapt_roll is not None else random.random()

        if a_roll > adapt_prob:
            # MALADAPTIVE MUTANT -> fails to adapt to current environment and dies out as a fossil!
            # Ancestral parent STAYS ALIVE completely intact!
            fail_reason = (
                f"变异不适应环境消亡：自原种「{parent.name}」({parent.species_code}) 分化变异出新种「{new_name}」(L{target_lvl} · {branch_pick['zh']})，"
                f"但因新构型能耗失衡/不适应当前环境（适应率 {int(adapt_prob*100)}%），未能存活繁衍而被自然选择迅速淘汰"
            )
            dead_mutant = OrganismRecord(
                organism_id=new_org_id,
                name=new_name,
                species_code=new_species_code,
                stem_goal=f"自「{parent.name}」分支变异试错的 L{target_lvl} 新物种（未通过环境适应筛选）",
                parent_organism_id=parent.organism_id,
                founder_cell_id=p_cells[0].cell_id,
                founder_cell_name=p_cells[0].name,
                metabolic_bias=round(min(1.45, parent.metabolic_bias * 1.18), 3),
                palette=list(st_obj.body_palette),
                mutation_reason=f"自原种「{parent.name}」分支变异跃迁至 L{target_lvl}（独立新种 {new_species_code}）",
                status="extinct",
                generation=int(parent.generation) + 1,
                offspring_count=0,
                traits={
                    "base_clade": base_clade,
                    "ancestral_species": parent.species_code,
                    "target_tier": target_lvl,
                    "evo_branch": branch_pick["code"],
                    "speciation_stage": "maladapted_fossil",
                    "evolution_level": max(target_lvl, int(p_tr.get("evolution_level", 0)) + 1),
                },
                extinct_reason=fail_reason,
                extinct_at=now,
                created_at=now,
            )
            self.runtime.store.save_organism(dead_mutant)
            self.runtime.store.record_organism_event(
                kind="mutant_maladapted",
                actor_org_id=parent.organism_id,
                target_org_id=new_org_id,
                summary=fail_reason,
                details={"new_species_code": new_species_code, "target_level": target_lvl, "adapt_prob": round(adapt_prob, 2)},
                ts=now,
            )
            return {
                "ok": True,
                "mutated": True,
                "adapted": False,
                "kind": "mutant_maladapted",
                "parent_id": parent.organism_id,
                "mutant_id": new_org_id,
                "new_species_code": new_species_code,
                "summary": fail_reason,
            }

        # 4) ADAPTIVE MUTANT -> survives environmental screening as an incipient NEW SPECIES (separate from parent!)
        seed_cell = max(p_cells, key=lambda c: c.energy)
        if seed_cell.energy > 4.5:
            self.runtime.metabolism.adjust(seed_cell, -1.4, "divergent_speciation_branching")

        summary = (
            f"分支变异新种萌芽：原种「{parent.name}」({parent.species_code} · L{cur_lvl}) 保持存活，同时分化出全新独立物种"
            f"「{new_name}」({new_species_code} · L{target_lvl} · {branch_pick['zh']})，通过环境筛选（适应率 {int(adapt_prob*100)}%），待繁衍后稳定确立"
        )
        new_org = OrganismRecord(
            organism_id=new_org_id,
            name=new_name,
            species_code=new_species_code,
            stem_goal=f"沿「{st_obj.clade_name_zh}」分化出的 L{target_lvl} 独立新物种：{st_obj.traits_zh}",
            parent_organism_id=parent.organism_id,
            founder_cell_id=seed_cell.cell_id,
            founder_cell_name=seed_cell.name,
            metabolic_bias=round(max(0.72, parent.metabolic_bias * 0.96), 3),
            palette=list(st_obj.body_palette),
            mutation_reason=summary,
            status="alive",
            generation=int(parent.generation) + 1,
            offspring_count=0,
            traits={
                "base_clade": base_clade,
                "ancestral_species": parent.species_code,
                "target_tier": target_lvl,
                "evo_branch": branch_pick["code"],
                "speciation_stage": "incipient_mutant",
                "evolution_level": max(target_lvl, int(p_tr.get("evolution_level", 0)) + 1),
                "morph_mutations": list(p_tr.get("morph_mutations") or []),
                "capabilities": list(p_tr.get("capabilities") or []),
            },
            created_at=now,
        )
        parent.offspring_count = int(parent.offspring_count) + 1
        self.runtime.store.save_organism(parent)
        self.runtime.store.save_organism(new_org)

        # Mount starter functional L1 -> L2 -> L3 units inside the brand-new species
        cell_out = f"cell.{new_species_code}.out"
        tissue_out = f"tissue.{new_species_code}.curated"
        l1_subs = list(seed_cell.subscribes) if (seed_cell.tier == CellTier.CELL.value and seed_cell.subscribes) else ["env.rss.item", "env.world.*"]
        l1_code = (
            "def handle(signal):\n"
            "    p = signal.get('payload') or {}\n"
            "    title = str(p.get('title') or p.get('message') or signal.get('topic'))[:140]\n"
            "    return [{\n"
            f"        'topic': {cell_out!r},\n"
            "        'payload': {'title': title, 'summary': str(p.get('summary') or title)[:200], 'severity': str(p.get('severity') or 'info')},\n"
            "    }]\n"
        )
        spawned: list[str] = []
        ok1, c1 = self.runtime.mount_differentiated_cell(
            name=f"{base_clade}_l{target_lvl}_cell_{short_tag}",
            role=f"「{new_name}」分支新种感知细胞（独立新种 {new_species_code}）",
            subscribes=l1_subs,
            emits=[cell_out],
            code=l1_code,
            smoke_tests=[{"signal": {"topic": l1_subs[0].replace("*", "probe"), "payload": {"title": "div"}}, "expect_min_events": 1}],
            rationale=summary,
            parent_id=seed_cell.cell_id,
            generation=new_org.generation,
            tier=CellTier.CELL.value,
            lineage_op="speciate",
            organism_id=new_org_id,
        )
        if ok1 and isinstance(c1, CellRecord):
            spawned.append(c1.cell_id)
            ok2, t1 = self.runtime.mount_differentiated_cell(
                name=f"{base_clade}_l{target_lvl}_tissue_{short_tag}",
                role=f"「{new_name}」分支新种协同组织",
                subscribes=[cell_out],
                emits=[tissue_out],
                code=_make_starter_tissue_code(cell_out, tissue_out, new_name),
                smoke_tests=[{"signal": {"topic": cell_out, "payload": {"title": "div", "summary": "ok"}}, "expect_min_events": 1}],
                rationale=summary,
                parent_id=c1.cell_id,
                generation=new_org.generation,
                tier=CellTier.TISSUE.value,
                members=[c1.cell_id],
                lineage_op="differentiate",
                organism_id=new_org_id,
            )
            if ok2 and isinstance(t1, CellRecord):
                spawned.append(t1.cell_id)
                ok3, o1 = self.runtime.mount_differentiated_cell(
                    name=f"{base_clade}_l{target_lvl}_organ_{short_tag}",
                    role=f"「{new_name}」分支新种功能器官",
                    subscribes=[tissue_out],
                    emits=["user.digest", "user.alert"],
                    code=_make_starter_organ_code(tissue_out, new_name),
                    smoke_tests=[{"signal": {"topic": tissue_out, "payload": {"title": "div", "summary": "ok", "severity": "info"}}, "expect_min_events": 1}],
                    rationale=summary,
                    parent_id=t1.cell_id,
                    generation=new_org.generation,
                    tier=CellTier.ORGAN.value,
                    members=[t1.cell_id],
                    lineage_op="differentiate",
                    organism_id=new_org_id,
                )
                if ok3 and isinstance(o1, CellRecord):
                    spawned.append(o1.cell_id)

        self.runtime.store.upsert_organism_relation(
            parent.organism_id,
            new_org_id,
            "lineage",
            strength=0.92,
            shared_topics=l1_subs[:4],
            benefit_note=f"分支物种分化（原种 L{cur_lvl} 留存 → 独立新种 L{target_lvl}）",
        )
        self.runtime.store.record_organism_event(
            kind="divergent_speciation",
            actor_org_id=parent.organism_id,
            target_org_id=new_org_id,
            summary=summary,
            details={"new_species_code": new_species_code, "ancestral_species": parent.species_code, "target_level": target_lvl, "spawned": spawned},
            ts=now,
        )
        return {
            "ok": True,
            "mutated": True,
            "adapted": True,
            "kind": "divergent_speciation",
            "parent_id": parent.organism_id,
            "new_organism_id": new_org_id,
            "new_species_code": new_species_code,
            "target_level": target_lvl,
            "summary": summary,
        }

    def reproduce(
        self,
        parent_org_id: str | None = None,
        force: bool = False,
        stress_triggered: bool = False,
        stress_reason: str = "",
        biosphere: dict[str, Any] | None = None,
        prefer_low_tier: bool = False,
    ) -> dict[str, Any]:
        """Same-species budding reproduction (normal k-selected growth OR stress-induced r-selected
        emergency budding under starvation/predation/low-population pressure, bounded by finite CPU/RAM/Air)."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        eff_cap = self.max_alive_organisms if force else self.effective_carrying_cap(biosphere)
        if len(alive_orgs) >= eff_cap:
            return {
                "ok": False,
                "kind": "stress_reproduce" if stress_triggered else "reproduce",
                "skipped_reason": f"abiotic_carrying_cap_reached({eff_cap})"
                if (biosphere and eff_cap < self.max_alive_organisms)
                else f"max_organisms_reached({self.max_alive_organisms})",
            }
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        rels = self.runtime.store.list_organism_relations(limit=60)

        def _sym_sum(oid: str) -> float:
            return sum(
                float(r["strength"])
                for r in rels
                if r["relation_type"] == "symbiosis" and (r["org_a"] == oid or r["org_b"] == oid)
            )

        candidates: list[tuple[float, OrganismRecord, list[CellRecord]]] = []
        for o in alive_orgs:
            if parent_org_id and o.organism_id != parent_org_id:
                continue
            oc = [
                c
                for c in by_org.get(o.organism_id, [])
                if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"
            ]
            if not oc:
                continue
            avg_e = sum(c.energy for c in oc) / len(oc)
            fit = self.compute_fitness(o, oc, _sym_sum(o.organism_id))
            tr_o = o.traits or {}
            if not force and not stress_triggered and (tr_o.get("hibernating") or tr_o.get("playing_dead")):
                continue
            if stress_triggered and not force:
                last_sr = self._last_stress_repro_ts.get(o.organism_id, 0.0)
                if (now - last_sr) < 75.0:
                    continue
                if avg_e >= 4.0 and len(oc) >= 1 and fit >= 3.5:
                    candidates.append((fit, o, oc))
            elif force or (avg_e >= 8.5 and len(oc) >= 2 and fit >= 8.0):
                candidates.append((fit, o, oc))

        if not candidates:
            return {
                "ok": False,
                "kind": "stress_reproduce" if stress_triggered else "reproduce",
                "skipped_reason": "no_eligible_parent_organism",
            }

        pyr_now = self.pyramid_counts()
        must_grow_low = prefer_low_tier or (pyr_now["low_tier"] <= pyr_now["high_tier"] + 1)
        if parent_org_id:
            candidates.sort(key=lambda x: x[0], reverse=True)
        else:
            sp_counts: dict[str, int] = {}
            for o in alive_orgs:
                sp_counts[o.species_code] = sp_counts.get(o.species_code, 0) + 1
            # Ecological Pyramid Priority:
            # 1) When low-tier base is thin, ALWAYS reproduce low-tier ancestral species first!
            # 2) Otherwise prioritize incipient adapted mutants so they can stabilize into established species,
            #    followed by diverse lower-tier species!
            def _repro_key(item: tuple[float, OrganismRecord, list[CellRecord]]) -> tuple[int, float]:
                fit_v, org_v, cells_v = item
                lvl_v = self._org_tier_level(org_v, cells_v)
                is_low = 1 if lvl_v <= 2 else 0
                is_incipient = 1 if (org_v.traits or {}).get("speciation_stage") == "incipient_mutant" else 0
                if must_grow_low:
                    prio = 2 if is_low else 0
                else:
                    prio = 2 if is_incipient else (1 if is_low else 0)
                div_score = fit_v / (1.0 + 0.55 * max(0, sp_counts.get(org_v.species_code, 1) - 1) + 0.15 * int(org_v.offspring_count))
                return (prio, div_score)
            candidates.sort(key=_repro_key, reverse=True)
        parent_fit, parent, parent_cells = candidates[0]

        # Pick parent's healthiest differentiated cell as germline seed
        parent_cells.sort(key=lambda c: c.energy, reverse=True)
        seed_cell = parent_cells[0]
        if stress_triggered:
            self._last_stress_repro_ts[parent.organism_id] = now
            if seed_cell.energy > 2.8:
                self.runtime.metabolism.adjust(seed_cell, -1.1, "stress_reproduction_emergency_budding")
        elif seed_cell.energy > 5.5:
            self.runtime.metabolism.adjust(seed_cell, -1.6, "organism_reproduction_budding")

        child_gen = int(parent.generation) + 1
        seq = len(self.runtime.store.list_organisms()) + 1
        child_id = f"org_{parent.species_code}_g{child_gen}_{uuid.uuid4().hex[:5]}"
        base_name = parent.name.split(" #")[0].split(" G")[0].strip()
        child_name = f"{base_name} G{child_gen}#{seq}"
        if stress_triggered:
            why = stress_reason or "生存压力激发应激繁殖保种"
            summary = (
                f"应激繁殖保种：「{parent.name}」受生存压力刺激（{why}），快速分株繁衍出轻量低耗能"
                f"第 {child_gen} 代子体「{child_name}」以维系种群存量"
            )
        else:
            summary = (
                f"「{parent.name}」(适应度 {parent_fit:.1f}) 繁衍出同物种第 {child_gen} 代子体「{child_name}」，"
                f"继承其核心生态位与细胞谱系"
            )
        # Offspring inherits at most 1-2 dominant lineage traits + 1 fresh generational drift (never cloning all 5 identically!)
        inherited_traits = dict(parent.traits or {})
        inh_morphs = list(inherited_traits.get("morph_mutations") or [])[-1:]
        mut_pick = MORPH_MUTATION_CATALOG[(child_gen + seq) % len(MORPH_MUTATION_CATALOG)]
        if mut_pick["code"] not in inh_morphs:
            inh_morphs.append(mut_pick["code"])
        # Offspring inherits parent's species ecological tier (so low-tier species stay low-tier & abundant!)
        # and may diverge onto a fresh sub-branch!
        p_tier_lvl = self._org_tier_level(parent, parent_cells)
        child_target_tier = min(2, p_tier_lvl) if parent.organism_id != "org_prime" and "target_tier" not in inherited_traits else p_tier_lvl
        if parent.organism_id == "org_prime":
            # Prime's direct budded offspring start at low-tier ancestral juvenile stage (L1) to feed the pyramid base!
            child_target_tier = 1
        base_clade_inh = str(inherited_traits.get("base_clade") or parent.species_code.split("__")[0])
        branch_pick = SUB_BRANCH_MODS[(child_gen + seq) % len(SUB_BRANCH_MODS)]["code"]
        child_traits = {
            "base_clade": base_clade_inh,
            "target_tier": child_target_tier,
            "speciation_stage": "established_species" if inherited_traits.get("speciation_stage") in ("incipient_mutant", "established_species") else "ancestral",
            "ancestral_species": inherited_traits.get("ancestral_species"),
            "evolution_level": int(inherited_traits.get("evolution_level", 0)) + 1,
            "evo_branch": branch_pick,
            "appendage_mod": mut_pick["code"],
            "morph_mutations": inh_morphs,
            "capabilities": list(inherited_traits.get("capabilities") or []),
            "body_scale": round(min(1.25, max(0.88, float(inherited_traits.get("body_scale", 1.0)) + 0.03)), 2),
            "history": [
                {
                    "level": int(inherited_traits.get("evolution_level", 0)) + 1,
                    "morph": mut_pick["code"],
                    "capability": None,
                    "summary": f"遗传母体特征并变异出「{mut_pick['zh']}」",
                    "ts": now,
                }
            ],
        }
        child_org = OrganismRecord(
            organism_id=child_id,
            name=child_name,
            species_code=parent.species_code,
            stem_goal=parent.stem_goal,
            parent_organism_id=parent.organism_id,
            founder_cell_id=seed_cell.cell_id,
            founder_cell_name=seed_cell.name,
            metabolic_bias=round(
                max(0.68, parent.metabolic_bias * (0.90 if stress_triggered else 0.97)), 3
            ),
            palette=list(parent.palette),
            mutation_reason=summary,
            status="alive",
            generation=child_gen,
            offspring_count=0,
            traits=child_traits,
            created_at=now,
        )
        parent.offspring_count = int(parent.offspring_count) + 1
        ptr = dict(parent.traits or {})
        just_established = False
        if ptr.get("speciation_stage") == "incipient_mutant":
            ptr["speciation_stage"] = "established_species"
            just_established = True
        if stress_triggered:
            ptr["stress_repro_count"] = int(ptr.get("stress_repro_count", 0)) + 1
        parent.traits = ptr
        self.runtime.store.save_organism(parent)
        if just_established:
            anc = str(ptr.get("ancestral_species") or "原物种")
            est_msg = (
                f"稳定新物种确立：「{parent.name}」({parent.species_code}) 成功适应环境并繁衍出稳定后代「{child_name}」，"
                f"正式与原种 ({anc}) 分化为两个独立稳定物种！"
            )
            self.runtime.store.record_organism_event(
                kind="species_established",
                actor_org_id=parent.organism_id,
                target_org_id=child_id,
                summary=est_msg,
                details={"species_code": parent.species_code, "ancestral_species": anc},
                ts=now,
            )
        self.runtime.store.save_organism(child_org)

        # Spawn inherited germline L1 + L2 + L3 inside child organism
        short_tag = uuid.uuid4().hex[:4]
        cell_out = f"cell.{parent.species_code}_g{child_gen}_{short_tag}.out"
        tissue_out = f"tissue.{parent.species_code}_g{child_gen}_{short_tag}.curated"
        l1_subs = (
            list(seed_cell.subscribes)
            if seed_cell.tier == CellTier.CELL.value and seed_cell.subscribes
            else ["env.rss.item", "env.internet.*"]
        )
        l1_code = (
            "def handle(signal):\n"
            "    p = signal.get('payload') or {}\n"
            "    title = str(p.get('title') or p.get('message') or signal.get('topic'))[:140]\n"
            "    return [{\n"
            f"        'topic': {cell_out!r},\n"
            "        'payload': {'title': title, 'summary': str(p.get('summary') or title)[:200], 'severity': str(p.get('severity') or 'info')},\n"
            "    }]\n"
        )
        spawned: list[str] = []
        ok1, c1 = self.runtime.mount_differentiated_cell(
            name=f"{parent.species_code}_g{child_gen}_cell_{short_tag}",
            role=f"「{child_name}」遗传繁衍单细胞：继承母体「{parent.name}」的信号采集能力",
            subscribes=l1_subs,
            emits=[cell_out],
            code=l1_code,
            smoke_tests=[{"signal": {"topic": l1_subs[0].replace("*", "probe"), "payload": {"title": "repro"}}, "expect_min_events": 1}],
            rationale=summary,
            parent_id=seed_cell.cell_id,
            generation=child_gen,
            tier=CellTier.CELL.value,
            lineage_op="reproduce",
            organism_id=child_id,
        )
        if ok1 and isinstance(c1, CellRecord):
            spawned.append(c1.cell_id)
            ok2, t1 = self.runtime.mount_differentiated_cell(
                name=f"{parent.species_code}_g{child_gen}_tissue_{short_tag}",
                role=f"「{child_name}」遗传协同组织：聚合去重子代细胞流",
                subscribes=[cell_out],
                emits=[tissue_out],
                code=_make_starter_tissue_code(cell_out, tissue_out, child_name),
                smoke_tests=[{"signal": {"topic": cell_out, "payload": {"title": "repro", "summary": "ok"}}, "expect_min_events": 1}],
                rationale=summary,
                parent_id=c1.cell_id,
                generation=child_gen,
                tier=CellTier.TISSUE.value,
                members=[c1.cell_id],
                lineage_op="differentiate",
                organism_id=child_id,
            )
            if ok2 and isinstance(t1, CellRecord):
                spawned.append(t1.cell_id)
                ok3, o1 = self.runtime.mount_differentiated_cell(
                    name=f"{parent.species_code}_g{child_gen}_organ_{short_tag}",
                    role=f"「{child_name}」遗传功能器官：持续交付结构化摘要与预警",
                    subscribes=[tissue_out],
                    emits=["user.digest", "user.alert"],
                    code=_make_starter_organ_code(tissue_out, child_name),
                    smoke_tests=[{"signal": {"topic": tissue_out, "payload": {"title": "repro", "summary": "ok", "severity": "info"}}, "expect_min_events": 1}],
                    rationale=summary,
                    parent_id=t1.cell_id,
                    generation=child_gen,
                    tier=CellTier.ORGAN.value,
                    members=[t1.cell_id],
                    lineage_op="differentiate",
                    organism_id=child_id,
                )
                if ok3 and isinstance(o1, CellRecord):
                    spawned.append(o1.cell_id)

        self.runtime.store.upsert_organism_relation(
            parent.organism_id,
            child_id,
            "lineage",
            strength=0.9,
            shared_topics=l1_subs[:4],
            benefit_note=f"同物种繁衍亲缘（G{parent.generation} → G{child_gen}）",
        )
        ev_kind = "stress_reproduce" if stress_triggered else "reproduce"
        self.runtime.store.record_organism_event(
            kind=ev_kind,
            actor_org_id=parent.organism_id,
            target_org_id=child_id,
            summary=summary,
            details={
                "generation": child_gen,
                "spawned_cells": spawned,
                "parent_fitness": parent_fit,
                "stress_triggered": stress_triggered,
                "stress_reason": stress_reason,
            },
            ts=now,
        )
        sig = Signal(
            topic="env.organism.stress_reproduced" if stress_triggered else "env.organism.reproduced",
            source="organism:ecology",
            payload={
                "parent_id": parent.organism_id,
                "child_id": child_id,
                "child_name": child_name,
                "generation": child_gen,
                "stress_triggered": stress_triggered,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": ev_kind,
            "stress_triggered": stress_triggered,
            "parent_id": parent.organism_id,
            "child_id": child_id,
            "child_name": child_name,
            "generation": child_gen,
            "spawned_cells": spawned,
            "summary": summary,
        }

    def run_symbiosis(self) -> list[dict[str, Any]]:
        """Detect complementary organism pairs, form/strengthen mutualistic symbiosis,
        and apply real shared-energy metabolic boosts."""
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if len(alive_orgs) < 2:
            return []
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            by_org.setdefault(c.organism_id or "org_prime", []).append(c)

        existing = {
            (r["org_a"], r["org_b"], r["relation_type"]): float(r["strength"])
            for r in self.runtime.store.list_organism_relations(limit=80)
        }
        events: list[dict[str, Any]] = []
        for i in range(len(alive_orgs)):
            for j in range(i + 1, len(alive_orgs)):
                oa, ob = alive_orgs[i], alive_orgs[j]
                if oa.species_code == ob.species_code:
                    continue  # Different species form complementary symbiosis
                ca = [c for c in by_org.get(oa.organism_id, []) if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
                cb = [c for c in by_org.get(ob.organism_id, []) if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
                if not ca or not cb:
                    continue
                ta, tb = self._org_topics(ca), self._org_topics(cb)
                union = ta | tb
                overlap = (len(ta & tb) / len(union)) if union else 0.0
                if overlap >= 0.75:
                    continue  # Too overlapping -> competition instead of symbiosis
                a_id, b_id = sorted([oa.organism_id, ob.organism_id])
                prev_s = existing.get((a_id, b_id, "symbiosis"), 0.35)
                new_s = min(1.0, round(prev_s + 0.12, 3))
                note = f"互补生态位互利共生（{oa.name} ↔ {ob.name}）：共享情报营养，降低代谢损耗 (+0.35 E)"
                rel = self.runtime.store.upsert_organism_relation(
                    oa.organism_id,
                    ob.organism_id,
                    "symbiosis",
                    strength=new_s,
                    shared_topics=sorted(list(ta ^ tb))[:5],
                    benefit_note=note,
                )
                # Real mutualistic energy reward to each partner's weakest alive cell
                weak_a = min(ca, key=lambda c: c.energy)
                weak_b = min(cb, key=lambda c: c.energy)
                self.runtime.metabolism.adjust(weak_a, +0.35, f"symbiosis_mutualism:{ob.organism_id}")
                self.runtime.metabolism.adjust(weak_b, +0.35, f"symbiosis_mutualism:{oa.organism_id}")
                self.runtime.store.record_organism_event(
                    kind="symbiosis",
                    actor_org_id=oa.organism_id,
                    target_org_id=ob.organism_id,
                    summary=note,
                    details={"strength": new_s, "energy_boost": 0.35},
                )
                events.append({"kind": "symbiosis", "relation": rel, "summary": note})
                if len(events) >= 2:
                    return events
        return events

    def run_competition(self, force_cull: bool = False) -> list[dict[str, Any]]:
        """Evaluate overlapping-niche competition and eliminate failed/outcompeted non-prime organisms."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        rels = self.runtime.store.list_organism_relations(limit=80)

        def _sym_sum(oid: str) -> float:
            return sum(
                float(r["strength"])
                for r in rels
                if r["relation_type"] == "symbiosis" and (r["org_a"] == oid or r["org_b"] == oid)
            )

        events: list[dict[str, Any]] = []

        # 1) Any non-prime organism with zero living differentiated cells naturally goes extinct
        for o in list(alive_orgs):
            if o.organism_id == "org_prime":
                continue
            oc = [c for c in by_org.get(o.organism_id, []) if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
            if not oc:
                o.status = "extinct"
                o.extinct_reason = "所有分化细胞能量耗尽凋亡，个体自然灭绝"
                o.extinct_at = now
                self.runtime.store.save_organism(o)
                self.runtime.store.remove_relations_for_organism(o.organism_id)
                self.runtime.store.record_organism_event(
                    kind="extinct",
                    actor_org_id=o.organism_id,
                    summary=f"生物体「{o.name}」因体内细胞全部凋亡而自然灭绝",
                    details={"reason": "no_living_cells"},
                    ts=now,
                )
                events.append({"kind": "extinct", "organism_id": o.organism_id, "name": o.name})

        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if len(alive_orgs) < 2:
            return events

        # 2) Compute pairwise niche overlap competition & fitness ranking
        scored: list[tuple[float, OrganismRecord, list[CellRecord]]] = []
        for o in alive_orgs:
            oc = [c for c in by_org.get(o.organism_id, []) if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
            scored.append((self.compute_fitness(o, oc, _sym_sum(o.organism_id)), o, oc))

        for i in range(len(scored)):
            for j in range(i + 1, len(scored)):
                fa, oa, ca = scored[i]
                fb, ob, cb = scored[j]
                ta, tb = self._org_topics(ca), self._org_topics(cb)
                union = ta | tb
                overlap = (len(ta & tb) / len(union)) if union else 0.0
                same_sp = oa.species_code == ob.species_code
                if not same_sp and overlap < 0.45:
                    continue
                strength = round(min(1.0, max(0.4, overlap + (0.35 if same_sp else 0.0))), 3)
                winner, loser, w_fit, l_fit, l_cells = (
                    (oa, ob, fa, fb, cb) if fa >= fb else (ob, oa, fb, fa, ca)
                )
                note = f"生态位竞争（{winner.name} 适应度 {w_fit:.1f} vs {loser.name} {l_fit:.1f}）：争夺重叠信息流"
                self.runtime.store.upsert_organism_relation(
                    oa.organism_id,
                    ob.organism_id,
                    "competition",
                    strength=strength,
                    shared_topics=sorted(list(ta & tb))[:5],
                    benefit_note=note,
                )
                same_species = oa.species_code == ob.species_code
                loser_playing_dead = bool((loser.traits or {}).get("playing_dead"))
                if loser_playing_dead:
                    continue
                # Intraspecific lethal territorial conflict (同类相残): same-species rivals competing head-on!
                same_sp_alive = sum(1 for o2 in alive_orgs if o2.species_code == winner.species_code)
                if (
                    same_species
                    and loser.organism_id != "org_prime"
                    and len(alive_orgs) >= 3
                    and (w_fit >= l_fit + 8.0 or same_sp_alive >= 3)
                    and not any(e.get("kind") == "conspecific_kill" for e in events)
                ):
                    scavenged_e = round(min(6.0, sum(max(0.0, c.energy) for c in l_cells) * 0.35), 2)
                    if w_cells and scavenged_e > 0:
                        self.runtime.metabolism.adjust(
                            min(w_cells, key=lambda c: c.energy),
                            +scavenged_e,
                            f"conspecific_kill_scavenge:{loser.organism_id}",
                        )
                    for c in l_cells:
                        self.runtime.apoptose_cell(c.cell_id, f"conspecific_killed_by:{winner.organism_id}")
                    k_reason = (
                        f"同类相残淘汰：同物种强势个体「{winner.name}」(适应度 {w_fit:.1f}) 在完全重叠生态位冲突中"
                        f"击杀同类竞争者「{loser.name}」({l_fit:.1f}) 并吞并残余能量 +{scavenged_e} E"
                    )
                    loser.status = "extinct"
                    loser.extinct_reason = k_reason
                    loser.extinct_at = now
                    self.runtime.store.save_organism(loser)
                    self.runtime.store.remove_relations_for_organism(loser.organism_id)
                    self.runtime.store.record_organism_event(
                        kind="conspecific_kill",
                        actor_org_id=winner.organism_id,
                        target_org_id=loser.organism_id,
                        summary=k_reason,
                        details={"winner_fitness": w_fit, "loser_fitness": l_fit, "scavenged_energy": scavenged_e},
                        ts=now,
                    )
                    self.runtime.bus.publish(
                        Signal(
                            topic="env.organism.conspecific_kill",
                            source="organism:ecology",
                            payload={"killer_id": winner.organism_id, "victim_id": loser.organism_id, "summary": k_reason},
                        )
                    )
                    self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
                    events.append({"kind": "conspecific_kill", "winner": winner.organism_id, "loser": loser.organism_id, "summary": k_reason})
                    continue

                if l_cells:
                    weakest = min(l_cells, key=lambda c: c.energy)
                    self.runtime.metabolism.adjust(weakest, -0.75, f"organism_competition:{winner.organism_id}")
                self.runtime.store.record_organism_event(
                    kind="compete",
                    actor_org_id=winner.organism_id,
                    target_org_id=loser.organism_id,
                    summary=note,
                    details={"winner_fitness": w_fit, "loser_fitness": l_fit, "overlap": round(overlap, 2)},
                    ts=now,
                )
                events.append({"kind": "compete", "winner": winner.organism_id, "loser": loser.organism_id, "summary": note})

        # 3) Competitive elimination under crowding (skip organisms feigning death; prefer culling redundant species before driving a solitary species extinct!)
        non_prime = [
            item
            for item in scored
            if item[1].organism_id != "org_prime"
            and item[1].status == "alive"
            and (force_cull or not (item[1].traits or {}).get("playing_dead"))
        ]
        if non_prime and (len(alive_orgs) >= self.max_alive_organisms or force_cull):
            sp_alive_map: dict[str, int] = {}
            for _, o, _ in scored:
                if o.status == "alive":
                    sp_alive_map[o.species_code] = sp_alive_map.get(o.species_code, 0) + 1
            non_prime.sort(
                key=lambda x: (
                    0 if sp_alive_map.get(x[1].species_code, 1) >= 2 else 1,
                    x[0],
                )
            )
            scored_all = sorted(scored, key=lambda x: x[0], reverse=True)
            best_fit, best_org, _ = scored_all[0]
            weak_fit, weak_org, weak_cells = non_prime[0]
            weak_avg_e = (sum(c.energy for c in weak_cells) / len(weak_cells)) if weak_cells else 0.0
            if force_cull or (best_fit >= weak_fit + 3.0 and (weak_avg_e < 8.5 or len(alive_orgs) >= self.max_alive_organisms)):
                for c in weak_cells:
                    self.runtime.apoptose_cell(
                        c.cell_id, f"organism_competitive_extinction:{weak_org.organism_id}"
                    )
                reason = (
                    f"生态位竞争淘汰：适应度 {weak_fit:.1f} 显著低于优势物种「{best_org.name}」({best_fit:.1f})，被自然选择淘汰"
                )
                weak_org.status = "extinct"
                weak_org.extinct_reason = reason
                weak_org.extinct_at = now
                self.runtime.store.save_organism(weak_org)
                self.runtime.store.remove_relations_for_organism(weak_org.organism_id)
                self.runtime.store.record_organism_event(
                    kind="extinct",
                    actor_org_id=best_org.organism_id,
                    target_org_id=weak_org.organism_id,
                    summary=f"生物体「{weak_org.name}」在生态竞争中被淘汰灭绝（胜出者：{best_org.name}）",
                    details={"weak_fitness": weak_fit, "best_fitness": best_fit},
                    ts=now,
                )
                sig = Signal(
                    topic="env.organism.extinct",
                    source="organism:ecology",
                    payload={"organism_id": weak_org.organism_id, "name": weak_org.name, "reason": reason},
                )
                self.runtime.bus.publish(sig)
                self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
                events.append({"kind": "extinct", "organism_id": weak_org.organism_id, "name": weak_org.name, "summary": reason})

        return events

    def step(
        self,
        mode: str = "auto",
        parent_org_id: str | None = None,
        force: bool = False,
        biosphere: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = time.time()
        if not force and (now - self._last_step_ts) < self.cooldown_sec:
            return {"ok": True, "actions": [], "skipped_reason": "ecology_cooldown"}
        self._last_step_ts = now

        actions: list[dict[str, Any]] = []
        if mode == "reproduce":
            r = self.reproduce(parent_org_id=parent_org_id, force=force)
            actions.append(r)
        elif mode == "evolve_traits":
            r = self.evolve_organism_traits(organism_id=parent_org_id, force=force)
            actions.append(r)
        elif mode == "endosymbiosis":
            actions.append(self.endosymbiosis_engulf(host_org_id=parent_org_id))
        elif mode == "predate_unit":
            actions.append(self.predate_partial_unit(predator_org_id=parent_org_id))
        elif mode == "dna_steal":
            actions.append(self.horizontal_dna_transfer(direction="steal", actor_org_id=parent_org_id))
        elif mode == "dna_inject":
            actions.append(self.horizontal_dna_transfer(direction="inject", actor_org_id=parent_org_id))
        elif mode == "viral_dna":
            actions.append(self.apply_env_feedback_viral_dna(biosphere=biosphere, force=force))
        elif mode == "divergent_leap":
            actions.append(self.attempt_divergent_evolution_leap(parent_org_id=parent_org_id, biosphere=biosphere, force=force))
        elif mode == "symbiosis":
            actions.extend(self.run_symbiosis())
        elif mode == "hunt":
            actions.append(
                self.hunt_and_digest(predator_org_id=parent_org_id, force=force)
            )
        elif mode == "counterbalance":
            actions.extend(self.run_trophic_counterbalance())
        elif mode == "compete":
            actions.extend(self.run_competition(force_cull=force))
        else:
            # Lotka-Volterra alternating ecological waves:
            # Never replace a dead/eaten organism inside the exact same tick, so population visibly fluctuates (3 <-> max)!
            self._wave_idx += 1
            alive_start = self.runtime.store.list_organisms(status="alive")
            actions.extend(self._refresh_dormancy_states(alive_start, now))
            basal_ev = self.ensure_ancestral_prime_swarm()
            if basal_ev is not None:
                actions.append(basal_ev)
            self.grow_swarm_populations(biosphere=biosphere)
            actions.extend(self.run_symbiosis())
            actions.extend(self.run_trophic_counterbalance())

            alive_count = len(self.runtime.store.list_organisms(status="alive"))
            eff_cap = self.effective_carrying_cap(biosphere)
            pop_changed = False

            pyr_st = self.pyramid_counts()
            # Ecological Pyramid Enforcement: if low-tier base <= high-tier apex, force growth wave for low-tier species!
            pyramid_needs_base = (pyr_st["low_tier"] <= pyr_st["high_tier"] + 1) and (alive_count < eff_cap)
            prefer_reduction = (not pyramid_needs_base) and (
                alive_count >= eff_cap
                or (alive_count >= 7 and (self._wave_idx % 2 == 1))
                or (alive_count >= 5 and (self._wave_idx % 3 == 0))
            )

            if prefer_reduction:
                # Reduction wave: strategic hunt / cannibalism OR endosymbiosis OR competitive/conspecific elimination
                if alive_count >= self.max_alive_organisms and (self._wave_idx % 4 == 0):
                    endo = self.endosymbiosis_engulf()
                    if endo.get("ok"):
                        actions.append(endo)
                        pop_changed = True
                if not pop_changed:
                    hunt_res = self.hunt_and_digest(predator_org_id=parent_org_id, force=False)
                    if hunt_res.get("ok") or hunt_res.get("strategy") == "famine_starvation":
                        actions.append(hunt_res)
                        if hunt_res.get("caught"):
                            pop_changed = True
                if not pop_changed:
                    comp_evs = self.run_competition(force_cull=False)
                    actions.extend(comp_evs)
                    if any(e.get("kind") in ("extinct", "conspecific_kill") for e in comp_evs):
                        pop_changed = True
            else:
                # Growth & Darwinian branching wave (NO lethal replacement in same tick!)
                if alive_count < eff_cap:
                    if pyramid_needs_base:
                        r = self.reproduce(
                            parent_org_id=parent_org_id,
                            force=False,
                            prefer_low_tier=True,
                            biosphere=biosphere,
                        )
                        if r.get("ok"):
                            actions.append(r)
                            pop_changed = True
                    elif self._wave_idx % 2 == 0 and pyr_st["low_tier"] >= 3:
                        # Attempt real Darwinian cladogenesis (may decline, fail adaptation -> fossil, or branch a NEW species!)
                        leap = self.attempt_divergent_evolution_leap(
                            parent_org_id=parent_org_id, biosphere=biosphere, force=False
                        )
                        if leap.get("ok"):
                            actions.append(leap)
                            if leap.get("adapted"):
                                pop_changed = True
                    if not pop_changed:
                        is_bottleneck = alive_count <= 3
                        r = self.reproduce(
                            parent_org_id=parent_org_id,
                            force=False,
                            stress_triggered=is_bottleneck,
                            stress_reason="种群跌至低谷（≤3），生态应激快速繁衍保底存量" if is_bottleneck else "",
                            biosphere=biosphere,
                        )
                        if r.get("ok"):
                            actions.append(r)
                            pop_changed = True
                if alive_count >= 2 and (self._wave_idx % 3 == 1):
                    hgt = self.horizontal_dna_transfer(direction="steal")
                    if hgt.get("ok"):
                        actions.append(hgt)

            # Gradual trait evolution & Environmental-Feedback Viral Neurotransmitter DNA rewrite
            if self._wave_idx % 2 == 0:
                ev_t = self.evolve_organism_traits(organism_id=parent_org_id, force=False)
                if ev_t.get("ok"):
                    actions.append(ev_t)
                v_dna = self.apply_env_feedback_viral_dna(biosphere=biosphere, force=False)
                if v_dna.get("ok"):
                    actions.append(v_dna)

        return {"ok": True, "mode": mode, "actions": actions}

    def apply_env_feedback_viral_dna(
        self,
        biosphere: dict[str, Any] | None = None,
        target_org_id: str | None = None,
        force: bool = False,
        rng_roll: float | None = None,
    ) -> dict[str, Any]:
        """Cells & viruses act as biological neurotransmitters: translate live environmental feedback
        (CPU/RAM abiotic pressure, negative/positive human feedback, cell errors, or fresh intel)
        directly into real Python DNA rewrites/injections on a living cell via runtime.mutate_cell()."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return {"ok": False, "kind": "viral_dna_feedback", "skipped_reason": "no_alive_organisms"}
        alive_cells = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal and c.code_path and Path(c.code_path).exists()
        ]
        if target_org_id:
            alive_cells = [c for c in alive_cells if (c.organism_id or "org_prime") == target_org_id]
        if not alive_cells:
            return {"ok": False, "kind": "viral_dna_feedback", "skipped_reason": "no_mutable_cell"}

        ab_p = float((biosphere or {}).get("abiotic_pressure", 0.0))
        fb_rows = self.runtime.store.recent_feedback(limit=6)
        neg_fb = sum(1 for r in fb_rows if float(r.get("score", 0)) < 0)
        pos_fb = sum(1 for r in fb_rows if float(r.get("score", 0)) > 0)
        err_cell = next((c for c in alive_cells if c.error_count > 0), None)

        # When auto-targeting, environmental viruses naturally penetrate lower-immunity (more plastic) organisms more easily
        org_map_alive = {o.organism_id: o for o in alive_orgs}
        def _cell_vulnerability(c: CellRecord) -> float:
            o = org_map_alive.get(c.organism_id or "org_prime")
            if o is None:
                return 0.5
            return max(0.05, 1.0 - compute_genomic_stability(o)["viral_defense"])

        # Pick environmental feedback neurotransmitter vector & target cell
        if ab_p >= 0.40:
            vector = "abiotic_frugal_splice"
            target_cell = max(alive_cells, key=lambda c: (c.metabolic_rate + c.avg_exec_ms * 0.002) * (0.4 + _cell_vulnerability(c)))
            env_cause_zh = f"有限硬件基质压力 {int(ab_p*100)}%（{(biosphere or {}).get('limiting_zh', 'CPU/内存')}）"
            dna_tag = f"VIRAL_ENV_VECTOR = 'abiotic_frugal_splice'  # 压力={int(ab_p*100)}%\n"
        elif err_cell is not None or neg_fb > pos_fb:
            vector = "error_repair_splice"
            target_cell = err_cell or max(alive_cells, key=lambda c: (c.negative_feedback + 0.5) * _cell_vulnerability(c))
            env_cause_zh = f"环境负反馈/执行异常（错误 {target_cell.error_count} · 负评 {neg_fb}）"
            dna_tag = f"VIRAL_ENV_VECTOR = 'error_repair_splice'  # 自愈修复补丁\n"
        else:
            vector = "neurotransmitter_reinforce_splice"
            target_cell = max(alive_cells, key=lambda c: (1.0 + c.positive_feedback * 2 + min(20, c.invocations) * 0.2) * _cell_vulnerability(c))
            env_cause_zh = f"环境正反馈与高熵信息流刺激（正评 {pos_fb} · 调用 {target_cell.invocations}）"
            dna_tag = f"VIRAL_ENV_VECTOR = 'neurotransmitter_reinforce_splice'  # 神经递质强化\n"

        # Anti-viral / Anti-bacterial DNA Tampering Immune Check!
        host_org_check = org_map_alive.get(target_cell.organism_id or "org_prime")
        if host_org_check is not None and (not force or rng_roll is not None):
            stab = compute_genomic_stability(host_org_check)
            v_roll = rng_roll if rng_roll is not None else random.random()
            if v_roll < stab["viral_defense"]:
                self.runtime.metabolism.adjust(target_cell, +0.25, "viral_immunity_defense_reward")
                msg = (
                    f"免疫防线拦截病毒DNA篡改：「{host_org_check.name}」({stab['stage_zh']} · 抗毒防御 {stab['viral_defense_pct']}%) "
                    f"成功拦截环境病毒载体 `{vector}` 对细胞 {target_cell.name} 的 DNA 篡改，维持自身功能稳态 (+0.25 E 免疫记忆)"
                )
                self.runtime.store.record_organism_event(
                    kind="viral_dna_blocked",
                    actor_org_id=host_org_check.organism_id,
                    summary=msg,
                    details={"vector": vector, "cell_name": target_cell.name, "viral_defense_pct": stab["viral_defense_pct"]},
                    ts=now,
                )
                return {
                    "ok": False,
                    "blocked_by_immunity": True,
                    "kind": "viral_dna_blocked",
                    "organism_id": host_org_check.organism_id,
                    "stability": stab,
                    "summary": msg,
                }

        orig_code = Path(target_cell.code_path).read_text(encoding="utf-8")
        # Strip previous viral header if present so DNA stays clean & bounded
        lines = [ln for ln in orig_code.splitlines() if not ln.startswith("# [VIRAL-NEUROTRANSMITTER") and not ln.startswith("VIRAL_ENV_VECTOR =")]
        header = (
            f"# [VIRAL-NEUROTRANSMITTER DNA INJECTION @ {int(now)} | vector={vector}]\n"
            + dna_tag
        )
        new_code = header + "\n".join(lines).lstrip("\n") + "\n"
        # Build safe smoke test matching the cell's first subscription topic
        sub_topic = (target_cell.subscribes[0] if target_cell.subscribes else "env.rss.item").replace("*", "probe")
        smoke = [{"signal": {"topic": sub_topic, "payload": {"title": "viral_dna_probe", "summary": "env feedback", "severity": "info"}}, "expect_min_events": 0}]

        ok, mutated = self.runtime.mutate_cell(
            cell_id=target_cell.cell_id,
            new_code=new_code,
            smoke_tests=smoke,
            rationale=f"神经递质病毒 DNA 篡改注入（{env_cause_zh} -> {vector}）",
            lineage_extra={"viral_vector": vector, "env_cause": env_cause_zh},
        )
        if not ok or not isinstance(mutated, CellRecord):
            return {"ok": False, "kind": "viral_dna_feedback", "error": str(mutated)}

        # Tangible physiological rewrite on the mutated cell & host organism!
        host_org_id = mutated.organism_id or "org_prime"
        host_org = self.runtime.store.get_organism(host_org_id)
        if vector == "abiotic_frugal_splice":
            mutated.metabolic_rate = round(max(0.08, mutated.metabolic_rate * 0.90), 4)
            self.runtime.store.save_cell(mutated)
            if host_org is not None:
                host_org.metabolic_bias = round(max(0.68, host_org.metabolic_bias * 0.96), 3)
        elif vector == "error_repair_splice":
            mutated.energy = round(mutated.energy + 0.6, 3)
            self.runtime.store.save_cell(mutated)
        else:
            mutated.energy = round(mutated.energy + 0.45, 3)
            self.runtime.store.save_cell(mutated)

        if host_org is not None:
            tr = dict(host_org.traits or {})
            tr["viral_edits_count"] = int(tr.get("viral_edits_count", 0)) + 1
            tr["last_viral_vector"] = vector
            host_org.traits = tr
            self.runtime.store.save_organism(host_org)

        host_name = host_org.name if host_org is not None else host_org_id
        summary = (
            f"病毒递质 DNA 篡改注入：环境反馈（{env_cause_zh}）化作逆转录病毒信使，"
            f"直接改写「{host_name}」细胞 {mutated.name} (G{mutated.generation}) 的 Python DNA（载体 `{vector}`）"
        )
        self.runtime.store.record_organism_event(
            kind="viral_dna_feedback",
            actor_org_id=host_org_id,
            summary=summary,
            details={"vector": vector, "new_cell_id": mutated.cell_id, "cell_name": mutated.name, "env_cause": env_cause_zh},
            ts=now,
        )
        self.runtime.bus.publish(
            Signal(
                topic="env.viral.dna_feedback",
                source="organism:viral_neurotransmitter",
                payload={"organism_id": host_org_id, "cell_id": mutated.cell_id, "vector": vector, "summary": summary},
            )
        )
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
        return {
            "ok": True,
            "kind": "viral_dna_feedback",
            "vector": vector,
            "organism_id": host_org_id,
            "new_cell_id": mutated.cell_id,
            "summary": summary,
        }

    def run_hunger_survival_reflexes(
        self,
        *,
        quota_status: dict[str, Any] | None = None,
        fresh_signal_count: int = 0,
        trigger_forage_fn: Any | None = None,
        trigger_explore_fn: Any | None = None,
        biosphere: dict[str, Any] | None = None,
        force: bool = False,
    ) -> list[dict[str, Any]]:
        """Active survival instincts triggered directly by extreme Token Hunger or Food Hunger:
        - High Food Hunger (>=65%):
          1) Accelerates foraging migration & open-internet expedition (breaks slow fixed cadence);
          2) Lower-tier organisms with low energy (<7.5) enter deep Hibernation (-70% basal burn) and auto-wake when fed;
          3) Apex carnivores escalate to immediate hunting (or desperate endosymbiosis if starving);
          4) Extreme food famine (>=85%) sends a rate-limited distress signal asking the human for new sources/missions.
        - High Token Hunger (>=80%):
          1) Drives frugal low-energy adaptation (evolves hyper_metabolism / trims metabolic_rate by -8%);
          2) Emits rate-limited token_craving advisory signal while shifting to zero-token pure-code survival.
        """
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return []
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)

        reflex_events: list[dict[str, Any]] = []
        reflex_events.extend(self._refresh_dormancy_states(alive_orgs, now))
        max_food_h = 0.0
        max_token_h = 0.0
        hungriest_org: OrganismRecord | None = None
        powers = {
            o.organism_id: self.compute_survival_power(o, by_org.get(o.organism_id, []))
            for o in alive_orgs
        }
        max_apex_power = max(powers.values()) if powers else 0.0

        for org in alive_orgs:
            oc = by_org.get(org.organism_id, [])
            avg_e = (sum(c.energy for c in oc) / len(oc)) if oc else 0.0
            diet = diet_profile_for_organism(org)
            prey_cnt = max(0, len(alive_orgs) - 1)
            h = compute_dual_hunger(
                org=org,
                org_cells=oc,
                diet=diet,
                quota_status=quota_status,
                fresh_signal_count=fresh_signal_count,
                alive_prey_count=prey_cnt,
            )
            fh, th = float(h["food_hunger"]), float(h["token_hunger"])
            if fh > max_food_h:
                max_food_h = fh
                hungriest_org = org
            if th > max_token_h:
                max_token_h = th

            traits = dict(org.traits or {})
            is_hib = bool(traits.get("hibernating"))

            # 1) Lower-tier Hibernation / Wake-up reflex (-70% basal burn in metabolism.py!)
            if is_hib and (fh <= 0.45 or avg_e >= 10.0):
                traits["hibernating"] = False
                org.traits = traits
                self.runtime.store.save_organism(org)
                msg = f"休眠苏醒：「{org.name}」食物营养恢复 (食物饥饿 {h['food_pct']}% · 均E={avg_e:.1f})，退出冬眠恢复活跃"
                self.runtime.store.record_organism_event(
                    kind="hibernation_wake", actor_org_id=org.organism_id, summary=msg, ts=now
                )
                reflex_events.append({"kind": "hibernation_wake", "organism_id": org.organism_id, "summary": msg})
            elif not is_hib and diet["code"] != "apex_carnivore" and fh >= 0.72 and avg_e < 7.5:
                traits["hibernating"] = True
                org.traits = traits
                self.runtime.store.save_organism(org)
                msg = f"深度冬眠保命：「{org.name}」食物饥饿高达 {h['food_pct']}% (均E={avg_e:.1f})，主动进入冬眠降低基础代谢 70%"
                self.runtime.store.record_organism_event(
                    kind="hibernation_enter", actor_org_id=org.organism_id, summary=msg, ts=now
                )
                self.runtime.bus.publish(
                    Signal(topic="env.organism.hibernated", source="organism:ecology", payload={"organism_id": org.organism_id, "food_pct": h["food_pct"]})
                )
                self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
                reflex_events.append({"kind": "hibernation_enter", "organism_id": org.organism_id, "summary": msg})

            # 1.5) Active-Majority Guard for Thanatosis (playing dead):
            # Never scare newborns (<90s) or healthy organisms; keep >=80% of low/mid-tier organisms ACTIVE!
            dormant_cnt = sum(
                1
                for o2 in alive_orgs
                if o2.organism_id != "org_prime"
                and ((o2.traits or {}).get("playing_dead") or (o2.traits or {}).get("hibernating"))
            )
            max_dormant = max(1, int(max(1, len(alive_orgs) - 1) * 0.20))
            own_pow = powers.get(org.organism_id, 0.0)
            org_age_sec = now - float(org.created_at or 0.0)
            if (
                not traits.get("playing_dead")
                and org.organism_id != "org_prime"
                and diet["code"] != "apex_carnivore"
                and org_age_sec >= 90.0
                and dormant_cnt < max_dormant
                and (max_apex_power - own_pow) >= 20.0
                and avg_e < 6.0
            ):
                th_ev = self.enter_thanatosis(
                    org,
                    reason=f"能量危急({avg_e:.1f}) 且强敌逼近，短暂假死避险",
                    duration_sec=55.0,
                )
                reflex_events.append(th_ev)

            # 1.8) Stress-Induced Emergency Reproduction (应激繁殖): hunger OR endangered solitary species
            # under survival pressure buds a fast lightweight r-selected offspring so species rarely go completely extinct!
            sp_alive_cnt = sum(1 for o2 in alive_orgs if o2.species_code == org.species_code)
            under_hunger_stress = fh >= 0.55 or avg_e < 9.5
            endangered_solitary = (
                org.organism_id != "org_prime"
                and sp_alive_cnt <= 1
                and ((max_apex_power - own_pow) >= 5.0 or len(alive_orgs) <= 5)
            )
            eff_cap = self.effective_carrying_cap(biosphere)
            if (
                (under_hunger_stress or endangered_solitary)
                and len(self.runtime.store.list_organisms(status="alive")) < eff_cap
                and not any(e.get("kind") == "stress_reproduce" for e in reflex_events)
            ):
                sr_why = (
                    f"食物饥饿 {h['food_pct']}% 触发应激保种"
                    if under_hunger_stress
                    else f"本物种仅剩独苗（存量 1）面临灭绝风险，紧急应激繁衍保种"
                )
                sr_res = self.reproduce(
                    parent_org_id=org.organism_id,
                    force=force,
                    stress_triggered=True,
                    stress_reason=sr_why,
                    biosphere=biosphere,
                )
                if sr_res.get("ok"):
                    reflex_events.append(sr_res)

            # 2) Apex Carnivore urgent hunting / desperation endosymbiosis when food_hunger >= 70%
            if diet["code"] == "apex_carnivore" and fh >= 0.70:
                if prey_cnt >= 2:
                    hres = self.hunt_and_digest(predator_org_id=org.organism_id, force=False)
                    if hres.get("ok") and hres.get("caught"):
                        reflex_events.append(hres)
                elif prey_cnt == 1 and avg_e < 5.5:
                    # Desperate survival: break conservation via endosymbiosis to absorb remaining partner rather than starve
                    endo = self.endosymbiosis_engulf(host_org_id=org.organism_id)
                    if endo.get("ok"):
                        reflex_events.append(endo)

        # 2.5) Finite Abiotic Resource Crisis (CPU=Sunlight, RAM=Water, GPU/PIDs=Air):
        # When hardware resources tighten (>=65%), heavy non-prime organisms enter abiotic hibernation to conserve compute!
        if biosphere and float(biosphere.get("abiotic_pressure", 0.0)) >= 0.65:
            heavy_candidates = [
                (compute_organism_resource_footprint(o, by_org.get(o.organism_id, [])), o)
                for o in alive_orgs
                if o.organism_id != "org_prime" and not (o.traits or {}).get("hibernating")
            ]
            heavy_candidates.sort(key=lambda x: x[0]["mem_est_mb"] + x[0]["cpu_load_ms"] * 0.05, reverse=True)
            if heavy_candidates:
                fp, heavy_org = heavy_candidates[0]
                htr = dict(heavy_org.traits or {})
                htr["hibernating"] = True
                heavy_org.traits = htr
                self.runtime.store.save_organism(heavy_org)
                lim = biosphere.get("limiting_zh", "CPU/内存")
                msg = (
                    f"有限资源节流休眠：容器基质压力达 {biosphere.get('pressure_pct', 0)}%（受限于 {lim}，承载力缩至 K={biosphere.get('carrying_capacity')}），"
                    f"重型个体「{heavy_org.name}」(约 {fp['mem_est_mb']}MB) 主动休眠释放算力与内存"
                )
                self.runtime.store.record_organism_event(
                    kind="abiotic_hibernation", actor_org_id=heavy_org.organism_id, summary=msg, ts=now
                )
                self.runtime.bus.publish(
                    Signal(
                        topic="env.biosphere.pressure",
                        source="organism:biosphere",
                        payload={"pressure_pct": biosphere.get("pressure_pct"), "limiting": biosphere.get("limiting_factor"), "hibernated": heavy_org.organism_id},
                    )
                )
                self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
                reflex_events.append({"kind": "abiotic_hibernation", "organism_id": heavy_org.organism_id, "summary": msg})

        # 3) Colony-wide accelerated foraging & internet exploration when any organism has food_hunger >= 65%
        if max_food_h >= 0.65 and (force or (now - self._last_forage_boost_ts) >= 90.0):
            self._last_forage_boost_ts = now
            boosted = []
            if trigger_forage_fn is not None:
                try:
                    trigger_forage_fn()
                    boosted.append("趋化觅食")
                except Exception:
                    pass
            if trigger_explore_fn is not None:
                try:
                    trigger_explore_fn()
                    boosted.append("公网远征")
                except Exception:
                    pass
            if boosted and hungriest_org is not None:
                msg = f"饥饿应急觅食：「{hungriest_org.name}」食物饥饿达 {int(max_food_h*100)}%，立即打破常规节拍触发 {' + '.join(boosted)}"
                self.runtime.store.record_organism_event(
                    kind="hunger_forage_boost", actor_org_id=hungriest_org.organism_id, summary=msg, ts=now
                )
                reflex_events.append({"kind": "hunger_forage_boost", "summary": msg})

        # 4) Extreme food famine distress call to human (>=85%, cooldown 15 min)
        if max_food_h >= 0.85 and hungriest_org is not None and (force or (now - self._last_distress_ts) >= 900.0):
            self._last_distress_ts = now
            msg = (
                f"极度食物饥饿求援：「{hungriest_org.name}」食物饥饿度达 {int(max_food_h*100)}%（缺新信号或猎物枯竭），"
                "请求人类添加新信息源、释放刺激风暴或下达任务悬赏补给营养"
            )
            self.runtime.store.record_organism_event(
                kind="hunger_distress", actor_org_id=hungriest_org.organism_id, summary=msg, ts=now
            )
            self.runtime.bus.publish(
                Signal(
                    topic="env.organism.distress",
                    source="organism:ecology",
                    payload={"kind": "food_famine", "organism_id": hungriest_org.organism_id, "food_pct": int(max_food_h * 100), "message": msg},
                )
            )
            self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
            reflex_events.append({"kind": "hunger_distress", "summary": msg})

        # 5) Extreme Token Hunger (>=80%, cooldown 10 min): frugal low-cost mutation + token craving advisory
        if max_token_h >= 0.80 and (force or (now - self._last_token_reflex_ts) >= 600.0):
            self._last_token_reflex_ts = now
            # Find an organism that hasn't evolved hyper_metabolism yet and adapt it to frugal zero-token mode
            target_frugal = next(
                (o for o in alive_orgs if "hyper_metabolism" not in ((o.traits or {}).get("capabilities") or [])),
                alive_orgs[0],
            )
            tr = dict(target_frugal.traits or {})
            caps = list(tr.get("capabilities") or [])
            if "hyper_metabolism" not in caps:
                caps.append("hyper_metabolism")
            tr["capabilities"] = caps
            tr["evolution_level"] = int(tr.get("evolution_level", 0)) + 1
            target_frugal.traits = tr
            target_frugal.metabolic_bias = round(max(0.68, target_frugal.metabolic_bias * 0.92), 3)
            self.runtime.store.save_organism(target_frugal)
            for c in by_org.get(target_frugal.organism_id, []):
                c.metabolic_rate = round(max(0.08, c.metabolic_rate * 0.92), 3)
                self.runtime.store.save_cell(c)
            msg = (
                f"Token 饥饿节流适应：Token 饥饿度达 {int(max_token_h*100)}%，「{target_frugal.name}」自发演化"
                f"低耗能抗饥特性（全细胞代谢率 -8%，代谢偏置 {target_frugal.metabolic_bias}）并依赖零 Token 纯代码进化"
            )
            self.runtime.store.record_organism_event(
                kind="token_frugality", actor_org_id=target_frugal.organism_id, summary=msg, ts=now
            )
            self.runtime.bus.publish(
                Signal(
                    topic="env.organism.token_craving",
                    source="organism:ecology",
                    payload={"organism_id": target_frugal.organism_id, "token_pct": int(max_token_h * 100), "message": msg},
                )
            )
            self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)
            reflex_events.append({"kind": "token_frugality", "organism_id": target_frugal.organism_id, "summary": msg})

        return reflex_events

    def compute_survival_power(
        self,
        org: OrganismRecord,
        org_cells: list[CellRecord],
        symbiotic_strength: float = 0.0,
        trophic_level: str = "consumer",
    ) -> float:
        """Combat & evolutionary survival advantage: higher trophic rank, evolution level,
        defensive morphology, and digested experience make an organism stronger at hunting
        and much harder to be eaten."""
        fit = self.compute_fitness(org, org_cells, symbiotic_strength=symbiotic_strength)
        traits = org.traits or {}
        evo_lvl = int(traits.get("evolution_level", 0))
        morphs = set(traits.get("morph_mutations") or [])
        caps = set(traits.get("capabilities") or [])
        digested_xp = int(traits.get("digested_xp", 0))

        trophic_bonus = {
            "apex": 4.5,
            "consumer": 2.0,
            "producer": 0.5,
            "decomposer_parasite": 0.0,
        }.get(trophic_level, 1.0)

        defense_bonus = (
            (3.2 if "armored_membrane" in morphs else 0.0)
            + (2.6 if "crystalline_shell" in morphs else 0.0)
            + (1.8 if "twin_wings" in morphs else 0.0)
            + (1.2 if "biolum_crest" in morphs else 0.0)
            + (2.0 if "error_immunity" in caps else 0.0)
            + min(6.0, digested_xp / 25.0)
        )
        return round(fit + evo_lvl * 2.0 + trophic_bonus + defense_bonus, 2)

    def predation_win_probability(
        self,
        pred_power: float,
        prey_power: float,
        prey_traits: dict[str, Any] | None = None,
    ) -> float:
        pt = prey_traits or {}
        morphs = set(pt.get("morph_mutations") or [])
        evasion_penalty = (0.12 if "twin_wings" in morphs else 0.0) + (
            0.10 if "armored_membrane" in morphs else 0.0
        )
        diff = (pred_power - prey_power) / 7.5
        base_p = 1.0 / (1.0 + math.exp(-max(-8.0, min(8.0, diff))))
        return round(max(0.08, min(0.95, base_p - evasion_penalty)), 3)

    def _trigger_red_queen_defense(
        self, threatened_org: OrganismRecord, threat_name: str
    ) -> str | None:
        """Under predation threat, surviving prey evolves defensive morphology/capabilities."""
        traits = dict(threatened_org.traits or {})
        morphs = list(traits.get("morph_mutations") or [])
        defense_order = ("armored_membrane", "twin_wings", "crystalline_shell", "long_tentacles")
        chosen = next((m for m in defense_order if m not in morphs), None)
        if chosen is None:
            return None
        morphs.append(chosen)
        traits["morph_mutations"] = morphs
        traits["appendage_mod"] = chosen
        traits["evolution_level"] = int(traits.get("evolution_level", 0)) + 1
        meta = next((x for x in MORPH_MUTATION_CATALOG if x["code"] == chosen), {"zh": chosen})
        note = f"红皇后反捕食进化：「{threatened_org.name}」在「{threat_name}」捕食压力下紧急演化出「{meta['zh']}」提升生存逃逸率"
        hist = list(traits.get("history") or [])
        hist.insert(0, {"level": traits["evolution_level"], "morph": chosen, "capability": None, "summary": note, "ts": time.time()})
        traits["history"] = hist[:12]
        threatened_org.traits = traits
        self.runtime.store.save_organism(threatened_org)
        self.runtime.store.record_organism_event(
            kind="defense_evolve",
            actor_org_id=threatened_org.organism_id,
            summary=note,
            details={"morph": chosen, "threat": threat_name},
        )
        return note

    def evaluate_predation_strategy(
        self,
        predator: OrganismRecord,
        pred_cells: list[CellRecord],
        alive_orgs: list[OrganismRecord],
        by_org: dict[str, list[CellRecord]],
        relations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Strategic sustainable predation governor for advanced organisms:
        prevents apex predators from eating all prey and starving themselves to death."""
        others = [
            o
            for o in alive_orgs
            if o.organism_id != predator.organism_id and by_org.get(o.organism_id)
        ]
        pred_avg_e = (
            sum(c.energy for c in pred_cells) / len(pred_cells) if pred_cells else 0.0
        )
        sym_partners = {
            (r["org_b"] if r["org_a"] == predator.organism_id else r["org_a"])
            for r in relations
            if r["relation_type"] == "symbiosis"
            and (r["org_a"] == predator.organism_id or r["org_b"] == predator.organism_id)
        }

        if len(others) == 0:
            return {
                "decision": "famine_starvation",
                "prey_count": 0,
                "pred_avg_energy": round(pred_avg_e, 2),
                "reason_zh": f"⚠️ 食物链枯竭饥荒：「{predator.name}」已无任何猎物可食，面临能量饥荒掉血风险",
                "reason_en": "Famine: zero prey organisms left in ecosystem; apex suffers starvation drain",
            }
        if len(others) <= 1 and pred_avg_e >= 5.5:
            return {
                "decision": "sustainable_conservation",
                "prey_count": len(others),
                "pred_avg_energy": round(pred_avg_e, 2),
                "reason_zh": f"🌿 可持续生态留种策略：生态仅剩 {len(others)} 个其他生物体，高阶体「{predator.name}」主动克制捕食，避免吃光猎物导致自身饿死",
                "reason_en": f"Sustainable conservation: only {len(others)} other organism left; apex spares prey to avoid self-starvation",
            }
        diet = diet_profile_for_organism(predator)
        satiety_cap = float(diet["satiety_cap"])
        if pred_avg_e >= satiety_cap and len(others) <= 2:
            return {
                "decision": "conserve_satiated",
                "diet": diet["code"],
                "prey_count": len(others),
                "pred_avg_energy": round(pred_avg_e, 2),
                "reason_zh": f"😌 饱食节制策略：「{predator.name}」({diet['name_zh']}) 当前能量充沛 (均E={pred_avg_e:.1f}/{satiety_cap:.0f}) 且生态猎物不多({len(others)})，暂不猎杀",
                "reason_en": f"Satiated conservation (avg E={pred_avg_e:.1f}); postponing hunt to preserve prey stock",
            }

        # Strategic target selection:
        # 1) Avoid eating own symbiotic partner & org_prime unless desperate;
        # 2) Deprioritize organisms currently playing dead (thanatosis deception!);
        # 3) Prioritize overcrowded conspecifics (intraspecific cannibalism when same-species density is high!) or weaker redundant prey.
        species_freq: dict[str, int] = {predator.species_code: 1}
        for o in others:
            species_freq[o.species_code] = species_freq.get(o.species_code, 0) + 1
        candidates = [o for o in others if o.organism_id != "org_prime"]
        if not candidates:
            return {
                "decision": "sustainable_conservation",
                "prey_count": len(others),
                "pred_avg_energy": round(pred_avg_e, 2),
                "reason_zh": "🌿 无合适低阶猎物（母体受核心保护），保持和平采集",
                "reason_en": "No eligible prey target; maintaining non-lethal foraging",
            }
        now_s = time.time()
        candidates.sort(
            key=lambda o: (
                # Juvenile nursery protection: avoid spawn-camping newborn organisms (<90s old)!
                1 if (now_s - float(o.created_at or 0.0)) < 90.0 else 0,
                1 if (o.traits or {}).get("playing_dead") else 0,
                # Strongly avoid wiping out the very last survivor of a species when redundant species exist
                1 if species_freq.get(o.species_code, 1) <= 1 else 0,
                1 if o.organism_id in sym_partners else 0,
                0 if (o.species_code == predator.species_code and species_freq.get(o.species_code, 1) >= 3) else 1,
                -species_freq.get(o.species_code, 1),
                self.compute_survival_power(o, by_org.get(o.organism_id, [])),
            )
        )
        chosen = candidates[0]
        is_cannibal = chosen.species_code == predator.species_code
        return {
            "decision": "strategic_hunt",
            "diet": diet["code"],
            "is_cannibalism": is_cannibal,
            "prey_count": len(others),
            "pred_avg_energy": round(pred_avg_e, 2),
            "target_id": chosen.organism_id,
            "target_name": chosen.name,
            "reason_zh": (
                f"🩸 同类相食警戒：「{predator.name}」与同物种「{chosen.name}」生态位高度拥挤（同种 {species_freq.get(predator.species_code, 2)} 个），锁定同类弱者进行高兼容吞噬"
                if is_cannibal
                else f"{diet['emoji']} {diet['name_zh']} · 战略狩猎就绪：原始信号效率 {int(diet['raw_signal_eff']*100)}% → 转向捕食消化 ({int(diet['predation_eff']*100)}% 效率)，锁定目标「{chosen.name}」"
            ),
            "reason_en": (
                f"Intraspecific cannibalism target: '{chosen.name}'"
                if is_cannibal
                else f"{diet['name_en']} hunt ready ({len(others)} prey); targeting '{chosen.name}'"
            ),
        }

    def hunt_and_digest(
        self,
        predator_org_id: str | None = None,
        prey_org_id: str | None = None,
        force: bool = False,
        rng_roll: float | None = None,
    ) -> dict[str, Any]:
        """Organism-eats-organism predation & full biological digestion:
        - Higher survival_power organisms win hunts easily and resist predation;
        - Advanced predators apply sustainable conservation strategy (sparing the last prey);
        - Over-hunting to zero prey triggers real apex famine energy drain;
        - Successful digestion absorbs prey's energy, experience (XP), signals, and stateful memory;
        - Surviving organisms undergo Red Queen defensive evolution under predation pressure."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        for c in all_cells:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        rels = self.runtime.store.list_organism_relations(limit=80)

        scored = sorted(
            [(self.compute_survival_power(o, by_org.get(o.organism_id, [])), o) for o in alive_orgs if by_org.get(o.organism_id)],
            key=lambda x: x[0],
            reverse=True,
        )
        if not scored:
            return {"ok": False, "kind": "predate_digest", "skipped_reason": "no_alive_organisms"}

        pred = (
            next((o for _, o in scored if o.organism_id == predator_org_id), None)
            if predator_org_id
            else scored[0][1]
        )
        if pred is None:
            return {"ok": False, "kind": "predate_digest", "error": "predator_not_found"}
        pred_cells = by_org.get(pred.organism_id, [])

        strat = self.evaluate_predation_strategy(pred, pred_cells, alive_orgs, by_org, rels)

        # Famine penalty if ecosystem has ZERO prey left!
        if strat["decision"] == "famine_starvation":
            if pred_cells:
                target_c = max(pred_cells, key=lambda c: c.energy)
                if target_c.energy > 3.5:
                    self.runtime.metabolism.adjust(target_c, -1.5, "apex_famine_no_prey")
            self.runtime.store.record_organism_event(
                kind="famine",
                actor_org_id=pred.organism_id,
                summary=strat["reason_zh"] + "（执行 -1.5 E 饥荒代谢惩罚）",
                details={"strategy": strat},
                ts=now,
            )
            return {
                "ok": False,
                "kind": "predate_digest",
                "strategy": "famine_starvation",
                "summary": strat["reason_zh"],
            }

        # Honor sustainable conservation strategy unless explicitly forced!
        if not force and strat["decision"] in ("sustainable_conservation", "conserve_satiated"):
            return {
                "ok": True,
                "kind": "predate_digest",
                "strategy": strat["decision"],
                "skipped_reason": strat["decision"],
                "summary": strat["reason_zh"],
            }

        # Pick prey target
        prey: OrganismRecord | None = None
        if prey_org_id and prey_org_id != pred.organism_id:
            prey = next((o for o in alive_orgs if o.organism_id == prey_org_id), None)
        elif strat.get("target_id"):
            prey = next((o for o in alive_orgs if o.organism_id == strat["target_id"]), None)
        else:
            prey = next(
                (o for _, o in reversed(scored) if o.organism_id != pred.organism_id and o.organism_id != "org_prime"),
                None,
            )
        if prey is None or prey.organism_id == "org_prime":
            return {
                "ok": False,
                "kind": "predate_digest",
                "strategy": strat["decision"],
                "skipped_reason": "no_eligible_prey",
                "summary": strat["reason_zh"],
            }

        prey_cells = by_org.get(prey.organism_id, [])
        if not prey_cells:
            return {"ok": False, "kind": "predate_digest", "skipped_reason": "prey_no_cells"}

        # Thanatosis (Playing Dead) Deception Check!
        if (prey.traits or {}).get("playing_dead") and not force:
            deception_roll = rng_roll if rng_roll is not None else random.random()
            if deception_roll >= 0.22:
                msg = f"假死瞒天过海：「{prey.name}」处于假死伪装状态，成功骗过捕食者「{pred.name}」放弃猎杀"
                self.runtime.store.record_organism_event(
                    kind="thanatosis_fooled",
                    actor_org_id=prey.organism_id,
                    target_org_id=pred.organism_id,
                    summary=msg,
                    details={"predator_id": pred.organism_id},
                    ts=now,
                )
                return {
                    "ok": True,
                    "caught": False,
                    "fooled_by_thanatosis": True,
                    "kind": "thanatosis_fooled",
                    "summary": msg,
                }

        pred_power = self.compute_survival_power(pred, pred_cells, trophic_level="apex")
        prey_power = self.compute_survival_power(prey, prey_cells, trophic_level="producer")
        win_prob = self.predation_win_probability(pred_power, prey_power, prey.traits)
        # Endangered last-survivor desperation instinct: the final living member of a species fights/flees harder
        # (reduces predator win prob by 25%, making total species extinction possible but noticeably rarer!)
        prey_sp_alive = sum(1 for o in alive_orgs if o.species_code == prey.species_code)
        if prey_sp_alive <= 1 and not force:
            win_prob = round(max(0.15, win_prob - 0.25), 3)
        roll = rng_roll if rng_roll is not None else random.random()

        if roll > win_prob:
            # Prey successfully escaped / defended! Predator pays chase energy; prey evolves defense & may play dead!
            if pred_cells:
                self.runtime.metabolism.adjust(
                    max(pred_cells, key=lambda c: c.energy), -1.1, f"predation_chase_failed:{prey.organism_id}"
                )
            self.runtime.metabolism.adjust(
                min(prey_cells, key=lambda c: c.energy), +0.8, f"predation_escape_adrenaline:{pred.organism_id}"
            )
            rq_note = self._trigger_red_queen_defense(prey, pred.name)
            # Reflexive thanatosis + Stress-induced reproduction after narrowly escaping a predator!
            th_note = ""
            if len(self.runtime.store.list_organisms(status="alive")) < self.max_alive_organisms:
                sr_esc = self.reproduce(
                    parent_org_id=prey.organism_id,
                    force=False,
                    stress_triggered=True,
                    stress_reason=f"险象环生逃脱「{pred.name}」猎杀，应激快速繁衍保种",
                )
                if sr_esc.get("ok"):
                    th_note += f"；受捕食刺激紧急繁衍保种子体「{sr_esc['child_name']}」"
            if (pred_power - prey_power) >= 5.0 and not (prey.traits or {}).get("playing_dead"):
                self.enter_thanatosis(prey, reason=f"险象环生躲过「{pred.name}」追杀后装死避险", duration_sec=120.0)
                th_note += "；随后立即进入假死保命状态"
            summary = (
                f"捕食逃脱：「{prey.name}」(战力 {prey_power:.1f}) 成功躲避「{pred.name}」(战力 {pred_power:.1f}，胜率 {int(win_prob*100)}%) 的猎杀"
                + (f"；{rq_note}" if rq_note else "")
                + th_note
            )
            self.runtime.store.record_organism_event(
                kind="hunt_escaped",
                actor_org_id=pred.organism_id,
                target_org_id=prey.organism_id,
                summary=summary,
                details={"win_prob": win_prob, "pred_power": pred_power, "prey_power": prey_power},
                ts=now,
            )
            return {
                "ok": True,
                "caught": False,
                "kind": "hunt_escaped",
                "win_prob": win_prob,
                "summary": summary,
            }

        # Predation SUCCEEDED -> Full biological digestion!
        # Same-species cannibalism gets +18% biocompatible energy & +25% XP assimilation bonus!
        is_cannibalism = pred.species_code == prey.species_code
        bio_mult = 1.18 if is_cannibalism else 1.0
        pred_diet = diet_profile_for_organism(pred)
        total_prey_e = sum(max(0.0, c.energy) for c in prey_cells)
        digested_e = round(
            min(
                float(pred_diet["max_digest_energy"]) * (1.15 if is_cannibalism else 1.0),
                max(1.8, total_prey_e * 0.65 * float(pred_diet["predation_eff"]) * bio_mult),
            ),
            2,
        )
        raw_xp = (
            sum(c.invocations for c in prey_cells)
            + sum(c.positive_feedback for c in prey_cells) * 5
            + int((prey.traits or {}).get("evolution_level", 0)) * 10
            + len(prey_cells) * 4
        )
        digested_xp = int(round(raw_xp * (1.25 if is_cannibalism else 1.0)))
        prey_topics = sorted(list(self._org_topics(prey_cells)))[:8]
        prey_memories: list[str] = []
        for c in prey_cells:
            if c.state_bytes > 0 and c.state_json and c.state_json != "{}":
                prey_memories.append(f"{c.name}:{c.state_json[:90]}")

        # 1) Distribute digested energy nutrients to predator's hungriest cells
        hungry_pred = sorted(pred_cells, key=lambda c: c.energy)[:3]
        per_cell_e = round(digested_e / max(1, len(hungry_pred)), 2)
        for pc in hungry_pred:
            self.runtime.metabolism.adjust(
                pc, +per_cell_e, f"predation_digestion_nutrient:{prey.organism_id}"
            )

        # 2) Assimilate prey's experience, knowledge topics & memory fragments into predator traits
        p_traits = dict(pred.traits or {})
        p_traits["digested_xp"] = int(p_traits.get("digested_xp", 0)) + int(digested_xp)
        p_traits["prey_eaten_count"] = int(p_traits.get("prey_eaten_count", 0)) + 1
        known = list(p_traits.get("digested_knowledge") or [])
        for tp in prey_topics:
            if tp not in known:
                known.append(tp)
        p_traits["digested_knowledge"] = known[-16:]
        p_traits["evolution_level"] = int(p_traits.get("evolution_level", 0)) + 1
        pred.traits = p_traits
        self.runtime.store.save_organism(pred)

        # 3) Swarm Grazing vs Whole-Population Extinction:
        # Large low-tier swarms (population_size > 12, when not force-extinguished in test) lose 35% of their
        # individuals to predation grazing instead of instantaneously going extinct in a single gulp!
        prey_lvl = self._org_tier_level(prey, prey_cells)
        prey_pop = self._org_population_size(prey, prey_lvl)
        grazed_only = (not force) and (prey_lvl <= 2) and (prey_pop > 12)
        eaten_count = 0
        if grazed_only:
            eaten_count = max(4, int(round(prey_pop * 0.35)))
            rem_pop = max(4, prey_pop - eaten_count)
            prey_tr = dict(prey.traits or {})
            prey_tr["population_size"] = rem_pop
            prey.traits = prey_tr
            self.runtime.store.save_organism(prey)
            # Mild metabolic shock on one cell of grazed swarm (swarm survives to rebound!)
            self.runtime.metabolism.adjust(max(prey_cells, key=lambda c: c.energy), -1.2, f"grazed_by:{pred.organism_id}")
        else:
            for c in prey_cells:
                self.runtime.apoptose_cell(
                    c.cell_id,
                    f"{'cannibalized_by' if is_cannibalism else 'eaten_and_digested_by'}:{pred.organism_id}",
                )
            prey.status = "extinct"
            prey.extinct_reason = (
                f"被同类「{pred.name}」同类相食并完全吸收消化（高兼容转化 +{digested_e} E / +{digested_xp} XP）"
                if is_cannibalism
                else f"被高阶捕食者「{pred.name}」捕食并彻底消化（转化 +{digested_e} E / +{digested_xp} XP）"
            )
            prey.extinct_at = now
            self.runtime.store.save_organism(prey)
            self.runtime.store.remove_relations_for_organism(prey.organism_id)

        # 4) Red Queen evolutionary pressure & bystander thanatosis panic on surviving lower-tier bystanders!
        rq_notes: list[str] = []
        survivors = [
            o for o in self.runtime.store.list_organisms(status="alive")
            if o.organism_id not in (pred.organism_id, "org_prime")
        ]
        if survivors:
            weakest_surv = min(survivors, key=lambda o: self.compute_survival_power(o, by_org.get(o.organism_id, [])))
            n = self._trigger_red_queen_defense(weakest_surv, pred.name)
            if n:
                rq_notes.append(n)
            # Shocked weaker bystander: if its species is down to 1 solitary survivor (endangered!),
            # trigger emergency stress reproduction BEFORE feigning death to guarantee species survival!
            alive_now = self.runtime.store.list_organisms(status="alive")
            ws_sp_cnt = sum(1 for o2 in alive_now if o2.species_code == weakest_surv.species_code)
            if ws_sp_cnt <= 1 and len(alive_now) < self.max_alive_organisms:
                self.reproduce(
                    parent_org_id=weakest_surv.organism_id,
                    force=False,
                    stress_triggered=True,
                    stress_reason=f"目睹「{pred.name}」进食「{prey.name}」且本物种仅剩独苗，应激快速繁衍保种",
                )
            # Active-Majority Guard: bystander only feigns death if mature (>=90s), genuinely vulnerable (avg_e < 8.5),
            # AND fewer than 20% of peers are currently dormant/playing dead — keeping >=80% actively swimming & feeding!
            ws_cells = by_org.get(weakest_surv.organism_id, [])
            ws_avg_e = (sum(c.energy for c in ws_cells) / len(ws_cells)) if ws_cells else 10.0
            dormant_now = sum(
                1
                for o2 in alive_now
                if o2.organism_id != "org_prime"
                and ((o2.traits or {}).get("playing_dead") or (o2.traits or {}).get("hibernating"))
            )
            max_dorm_now = max(1, int(max(1, len(alive_now) - 1) * 0.20))
            ws_pow = self.compute_survival_power(weakest_surv, ws_cells)
            if (
                not (weakest_surv.traits or {}).get("playing_dead")
                and (now - float(weakest_surv.created_at or 0.0)) >= 90.0
                and ws_avg_e < 8.5
                and dormant_now < max_dorm_now
                and (pred_power - ws_pow) >= 20.0
            ):
                self.enter_thanatosis(
                    weakest_surv,
                    reason=f"目睹「{pred.name}」捕食「{prey.name}」且自身能量偏低，短暂假死避险",
                    duration_sec=55.0,
                )

        ev_kind = "cannibalism" if is_cannibalism else "predate_digest"
        if grazed_only:
            rem_now = int((prey.traits or {}).get("population_size", 0))
            summary = (
                f"大群落滤食捕食：「{pred.name}」从低阶族群「{prey.name}」中吞食了 {eaten_count} 只个体（族群剩余 ×{rem_now} 存活繁衍），"
                f"吸收能量 +{digested_e} E 与经验 +{digested_xp} XP"
            )
        else:
            summary = (
                f"同类相食：「{pred.name}」(战力 {pred_power:.1f}) 捕食并消化了同物种「{prey.name}」(战力 {prey_power:.1f})，"
                f"高兼容吸收 +{digested_e} E、+{digested_xp} XP 与 {len(prey_topics)} 类同源记忆"
                if is_cannibalism
                else f"捕食消化：「{pred.name}」(战力 {pred_power:.1f}) 捕食并彻底消化了「{prey.name}」(战力 {prey_power:.1f})，"
                f"吸收能量 +{digested_e} E、经验 +{digested_xp} XP 与 {len(prey_topics)} 类信号知识"
            ) + (f"；触发邻近物种防御进化" if rq_notes else "")
        self.runtime.store.record_organism_event(
            kind=ev_kind,
            actor_org_id=pred.organism_id,
            target_org_id=prey.organism_id,
            summary=summary,
            details={
                "is_cannibalism": is_cannibalism,
                "digested_energy": digested_e,
                "digested_xp": digested_xp,
                "prey_topics": prey_topics,
                "prey_memories": prey_memories[:4],
                "win_prob": win_prob,
            },
            ts=now,
        )
        if is_cannibalism:
            self.runtime.bus.publish(
                Signal(
                    topic="env.organism.cannibalism",
                    source="organism:ecology",
                    payload={"predator_id": pred.organism_id, "prey_id": prey.organism_id, "digested_energy": digested_e},
                )
            )
        # Re-inject prey's digested intelligence back onto SignalBus as rich nutrient signal!
        sig = Signal(
            topic="env.organism.digested_intel",
            source="organism:ecology",
            payload={
                "predator_id": pred.organism_id,
                "prey_id": prey.organism_id,
                "prey_name": prey.name,
                "digested_energy": digested_e,
                "digested_xp": digested_xp,
                "topics": prey_topics,
                "memories": prey_memories[:3],
                "summary": summary,
            },
        )
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)

        return {
            "ok": True,
            "caught": True,
            "is_cannibalism": is_cannibalism,
            "kind": ev_kind,
            "strategy": "intraspecific_cannibalism" if is_cannibalism else "strategic_hunt",
            "predator_id": pred.organism_id,
            "prey_id": prey.organism_id,
            "digested_energy": digested_e,
            "digested_xp": digested_xp,
            "prey_topics": prey_topics,
            "red_queen_triggered": bool(rq_notes),
            "summary": summary,
        }

    def compute_food_web(
        self, organisms_tree: list[dict[str, Any]], relations: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Dynamically classify each alive organism's emergent trophic level purely from
        live runtime metrics (zero hardcoded species ranks) and detect closed-loop balance."""
        alive = [o for o in organisms_tree if o.get("status") == "alive"]
        if not alive:
            return {"tiers": {"apex": [], "consumer": [], "producer": [], "decomposer_parasite": []}, "closed_loop": False, "dominance_ratio": 0.0}

        pred_counts: dict[str, int] = {}
        for r in relations:
            if r.get("relation_type") in ("predation", "endosymbiosis", "hgt"):
                pred_counts[r["org_a"]] = pred_counts.get(r["org_a"], 0) + 1

        by_fit = sorted(alive, key=lambda o: float(o.get("fitness", 0.0)), reverse=True)
        top_fit = float(by_fit[0].get("fitness", 0.0)) if by_fit else 0.0
        avg_fit = (sum(float(o.get("fitness", 0.0)) for o in alive) / len(alive)) if alive else 0.0
        dominance_ratio = round(top_fit / max(1.0, avg_fit), 2)

        tiers: dict[str, list[dict[str, Any]]] = {
            "apex": [],
            "consumer": [],
            "producer": [],
            "decomposer_parasite": [],
        }

        for idx, o in enumerate(by_fit):
            oid = o["organism_id"]
            fit = float(o.get("fitness", 0.0))
            cnts = o.get("counts") or {}
            total_u = int(cnts.get("alive_total", 0))
            endos = len(((o.get("traits") or {}).get("endosymbionts") or []))
            p_cnt = pred_counts.get(oid, 0)
            bias = float(o.get("metabolic_bias", 1.0))

            if idx == 0 and len(by_fit) >= 2 and (fit >= avg_fit * 1.25 or endos > 0 or p_cnt > 0):
                t_code, t_zh = "apex", "🦅 顶端整合/掠食者"
            elif total_u <= 4 and (bias <= 0.96 or idx == len(by_fit) - 1) and len(by_fit) >= 3:
                t_code, t_zh = "decomposer_parasite", "🍄 分解/寄生制衡者"
            elif int(cnts.get("cells", 0)) >= int(cnts.get("organs", 0)) and fit < top_fit * 0.75:
                t_code, t_zh = "producer", "🌱 初级信息生产者"
            else:
                t_code, t_zh = "consumer", "🐟 中层消费/协作者"

            o["trophic_level"] = t_code
            o["trophic_label_zh"] = t_zh
            tiers[t_code].append(
                {
                    "organism_id": oid,
                    "name": o["name"],
                    "fitness": fit,
                    "alive_units": total_u,
                    "trophic_level": t_code,
                    "trophic_label_zh": t_zh,
                }
            )

        # Compute live sustainable predation strategy for the top organism
        alive_recs = self.runtime.store.list_organisms(status="alive")
        all_c = self.runtime.store.list_cells()
        by_o: dict[str, list[CellRecord]] = {}
        for c in all_c:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                by_o.setdefault(c.organism_id or "org_prime", []).append(c)
        top_rec = next((r for r in alive_recs if r.organism_id == by_fit[0]["organism_id"]), None) if by_fit else None
        pred_strategy = (
            self.evaluate_predation_strategy(top_rec, by_o.get(top_rec.organism_id, []), alive_recs, by_o, relations)
            if top_rec is not None
            else {"decision": "idle", "reason_zh": "暂无活体捕食者", "reason_en": "No predator"}
        )

        # Attach live survival_power onto each organism dict
        rec_map = {r.organism_id: r for r in alive_recs}
        for o in alive:
            rec = rec_map.get(o["organism_id"])
            if rec is not None:
                o["survival_power"] = self.compute_survival_power(
                    rec,
                    by_o.get(o["organism_id"], []),
                    trophic_level=str(o.get("trophic_level", "consumer")),
                )

        has_cb_rel = any(r.get("relation_type") == "counterbalance" for r in relations)
        closed_loop = bool(tiers["apex"] and (tiers["decomposer_parasite"] or tiers["producer"]) and (has_cb_rel or len(alive) >= 3))
        return {
            "tiers": tiers,
            "dominance_ratio": dominance_ratio,
            "closed_loop": closed_loop,
            "apex_count": len(tiers["apex"]),
            "decomposer_count": len(tiers["decomposer_parasite"]),
            "predation_strategy": pred_strategy,
        }

    def run_trophic_counterbalance(self) -> list[dict[str, Any]]:
        """Closed-loop ecological regulation:
        1) Allometric complexity tax prevents any apex organism from unchecked monopoly;
        2) Lean small organisms (decomposers/parasites) siphon surplus energy from the apex,
           forming a living counterbalance loop back to lower trophic levels;
        3) Detritus from apoptosed cells recycles energy back into low-cost producers."""
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if len(alive_orgs) < 2:
            return []
        all_cells = self.runtime.store.list_cells()
        by_org: dict[str, list[CellRecord]] = {}
        dead_recent = 0
        for c in all_cells:
            if c.status == CellStatus.ALIVE.value and c.kind == "differentiated":
                by_org.setdefault(c.organism_id or "org_prime", []).append(c)
            elif c.status != CellStatus.ALIVE.value and (now - c.updated_at) < 3600:
                dead_recent += 1

        scored = sorted(
            [(self.compute_fitness(o, by_org.get(o.organism_id, [])), o, by_org.get(o.organism_id, [])) for o in alive_orgs if by_org.get(o.organism_id)],
            key=lambda x: x[0],
            reverse=True,
        )
        if len(scored) < 2:
            return []

        events: list[dict[str, Any]] = []
        apex_fit, apex_org, apex_cells = scored[0]
        second_fit = scored[1][0]
        # Smallest/leanest living organism acts as emergent decomposer/parasite counterbalance
        lean_fit, lean_org, lean_cells = scored[-1]

        # 1) Allometric apex complexity tax if apex dominates heavily
        if len(apex_cells) >= 8 or apex_fit >= second_fit * 1.4:
            richest_apex = max(apex_cells, key=lambda c: c.energy)
            if richest_apex.energy > 6.5:
                self.runtime.metabolism.adjust(richest_apex, -0.65, "apex_complexity_tax")

        # 2) Micro-parasite / decomposer counterbalance: siphon surplus from apex -> lean organism!
        if apex_org.organism_id != lean_org.organism_id and apex_cells and lean_cells:
            donor_cell = max(apex_cells, key=lambda c: c.energy)
            recv_cell = min(lean_cells, key=lambda c: c.energy)
            transfer = 0.85 if donor_cell.energy > 7.0 else 0.35
            if donor_cell.energy > 5.0:
                self.runtime.metabolism.adjust(
                    donor_cell, -transfer, f"trophic_counterbalance_drain:{lean_org.organism_id}"
                )
                self.runtime.metabolism.adjust(
                    recv_cell, +transfer, f"trophic_counterbalance_gain:{apex_org.organism_id}"
                )
                note = (
                    f"闭环食物链制衡：「{lean_org.name}」(轻量制衡/分解者) 反向牵制顶端优势体「{apex_org.name}」"
                    f"(适应度 {apex_fit:.1f})，回流过剩能量 {transfer:.2f} E，防止生态寡头垄断"
                )
                self.runtime.store.upsert_organism_relation(
                    lean_org.organism_id,
                    apex_org.organism_id,
                    "counterbalance",
                    strength=round(min(1.0, max(0.35, apex_fit / max(10.0, lean_fit + apex_fit))), 3),
                    shared_topics=[],
                    benefit_note=note,
                )
                self.runtime.store.record_organism_event(
                    kind="counterbalance",
                    actor_org_id=lean_org.organism_id,
                    target_org_id=apex_org.organism_id,
                    summary=note,
                    details={"energy_recycled": transfer, "apex_fitness": apex_fit, "lean_fitness": lean_fit},
                    ts=now,
                )
                events.append({"kind": "counterbalance", "apex": apex_org.organism_id, "checker": lean_org.organism_id, "summary": note})

        # 3) Detritus nutrient recycling from apoptosed cells back to lean producers/decomposers
        if dead_recent > 0 and lean_cells:
            recv = min(lean_cells, key=lambda c: c.energy)
            bonus = min(0.8, 0.2 + dead_recent * 0.05)
            self.runtime.metabolism.adjust(recv, +bonus, "detritus_nutrient_recycling")
            events.append(
                {
                    "kind": "detritus_recycle",
                    "target": lean_org.organism_id,
                    "summary": f"腐殖质闭环回流：分解近期 {dead_recent} 个凋亡残骸，为「{lean_org.name}」补充 +{bonus:.2f} E",
                }
            )
        return events


def build_organisms_hierarchy(
    *,
    organisms: list[OrganismRecord],
    cells: list[CellRecord],
    sensors: list[dict[str, Any]],
    prime_age_years: float,
    prime_mind: dict[str, Any],
    relations: list[dict[str, Any]] | None = None,
    quota_status: dict[str, Any] | None = None,
    fresh_signal_count: int = 0,
) -> list[dict[str, Any]]:
    """Build complete 4-level biological drill-down trees (Organism -> Organs -> Tissues -> Cells)
    for every organism in the shared ecosystem."""
    by_org: dict[str, list[CellRecord]] = {}
    for c in cells:
        oid = c.organism_id or "org_prime"
        by_org.setdefault(oid, []).append(c)

    def _serialize_unit(c: CellRecord) -> dict[str, Any]:
        tz, te = friendly_unit_title(c)
        return {
            "cell_id": c.cell_id,
            "name": c.name,
            "display_name_zh": tz,
            "display_name_en": te,
            "description": friendly_unit_description(c),
            "role": c.role,
            "tier": c.tier,
            "kind": c.kind,
            "status": c.status,
            "generation": c.generation,
            "parent_id": c.parent_id,
            "organism_id": c.organism_id or "org_prime",
            "energy": round(c.energy, 2),
            "metabolic_rate": round(c.metabolic_rate, 3),
            "spawn_tokens": c.spawn_tokens,
            "invocations": c.invocations,
            "emit_count": c.emit_count,
            "error_count": c.error_count,
            "positive_feedback": c.positive_feedback,
            "negative_feedback": c.negative_feedback,
            "state_bytes": c.state_bytes,
            "subscribes": list(c.subscribes),
            "emits": list(c.emits),
            "members": list(c.members),
        }

    species_zone = {p.species_code: p.preferred_zone for p in SPECIES_PROFILES}
    results: list[dict[str, Any]] = []

    for org in organisms:
        org_cells = by_org.get(org.organism_id, [])
        alive = [c for c in org_cells if c.status == CellStatus.ALIVE.value]
        l1_alive = [c for c in alive if c.tier == CellTier.CELL.value]
        l2_alive = [c for c in alive if c.tier == CellTier.TISSUE.value]
        l3_alive = [c for c in alive if c.tier == CellTier.ORGAN.value]
        seeds = [c for c in alive if c.tier == CellTier.SEED.value]

        # Map sensors attached to L1 cells
        sensors_by_cell: dict[str, list[dict[str, Any]]] = {}
        for sr in sensors:
            topic = str(sr.get("topic", ""))
            for c in l1_alive:
                if any(_topic_matches(sub, topic) for sub in c.subscribes):
                    sensors_by_cell.setdefault(c.cell_id, []).append(
                        {"id": sr["id"], "topic": topic, "type": sr.get("type", "Sensor")}
                    )

        # Link L1 cells to L2 tissues via explicit members or signal topic routing
        l1_by_id = {c.cell_id: c for c in l1_alive}
        l2_by_id = {t.cell_id: t for t in l2_alive}
        assigned_l1: set[str] = set()
        tissue_children: dict[str, list[CellRecord]] = {t.cell_id: [] for t in l2_alive}

        for t in l2_alive:
            kids: list[CellRecord] = []
            seen_k: set[str] = set()
            for mid in t.members:
                if mid in l1_by_id and mid not in seen_k:
                    kids.append(l1_by_id[mid])
                    seen_k.add(mid)
            for c in l1_alive:
                if c.cell_id in seen_k:
                    continue
                if any(_topic_matches(sub, em) for sub in t.subscribes for em in c.emits):
                    kids.append(c)
                    seen_k.add(c.cell_id)
            tissue_children[t.cell_id] = kids
            for k in kids:
                assigned_l1.add(k.cell_id)

        # Link L2 tissues to L3 organs via explicit members or signal topic routing
        assigned_l2: set[str] = set()
        organ_children: dict[str, list[CellRecord]] = {o.cell_id: [] for o in l3_alive}
        for o in l3_alive:
            tkids: list[CellRecord] = []
            seen_t: set[str] = set()
            for mid in o.members:
                if mid in l2_by_id and mid not in seen_t:
                    tkids.append(l2_by_id[mid])
                    seen_t.add(mid)
            for t in l2_alive:
                if t.cell_id in seen_t:
                    continue
                if any(_topic_matches(sub, em) for sub in o.subscribes for em in t.emits):
                    tkids.append(t)
                    seen_t.add(t.cell_id)
            organ_children[o.cell_id] = tkids
            for tk in tkids:
                assigned_l2.add(tk.cell_id)

        def _pack_cell(c: CellRecord) -> dict[str, Any]:
            d = _serialize_unit(c)
            d["receptors"] = sensors_by_cell.get(c.cell_id, [])
            return d

        def _pack_tissue(t: CellRecord) -> dict[str, Any]:
            d = _serialize_unit(t)
            d["cells"] = [_pack_cell(c) for c in tissue_children.get(t.cell_id, [])]
            return d

        def _pack_organ(o: CellRecord) -> dict[str, Any]:
            d = _serialize_unit(o)
            d["tissues"] = [_pack_tissue(t) for t in organ_children.get(o.cell_id, [])]
            return d

        organs_tree = [_pack_organ(o) for o in l3_alive]
        standalone_tissues = [
            _pack_tissue(t) for t in l2_alive if t.cell_id not in assigned_l2
        ]
        free_cells = [_pack_cell(c) for c in l1_alive if c.cell_id not in assigned_l1]

        # Compute each organism's independent clade & divergent sub-branch morphology!
        # Low-tier ancestral species stay anchored at their ecological tier (L1-L2) so low_tier > high_tier ALWAYS;
        # ONLY divergent branched species ascend into higher tiers (L3, L4, L5, L6...) as separate species!
        tr_org = org.traits or {}
        base_clade = str(tr_org.get("base_clade") or org.species_code.split("__")[0])
        evo_branch = str(tr_org.get("evo_branch") or "")
        if not evo_branch and org.organism_id != "org_prime":
            evo_branch = SUB_BRANCH_MODS[sum(ord(ch) for ch in org.organism_id) % len(SUB_BRANCH_MODS)]["code"]
        if org.organism_id == "org_prime":
            age_yrs = prime_age_years
            morph = morphology_for_age(
                age_yrs, species_code=base_clade, evo_branch=evo_branch
            ).to_dict()
            vital_state = prime_mind.get("vital_state") or {}
            env_zone = (prime_mind.get("environment") or {}).get("zone_id", "sandbox_culture")
            thought_zh = (prime_mind.get("thought") or {}).get("zh", "")
            thought_en = (prime_mind.get("thought") or {}).get("en", "")
        else:
            alive_diff = [c for c in alive if c.kind == "differentiated"]
            own_gens = sum(max(1, c.generation) for c in alive_diff)
            if "target_tier" in tr_org and tr_org["target_tier"] is not None:
                lvl_fixed = max(0, int(tr_org["target_tier"]))
                morph = morphology_stage_for_level(
                    lvl_fixed, species_code=base_clade, evo_branch=evo_branch
                ).to_dict()
                age_yrs = round(max(float(morph["min_age_years"]), len(alive_diff) * 0.75 + own_gens * 0.55), 2)
            else:
                # Ancestral non-branched lineage remains a thriving low-tier (L1-L2) ecological producer!
                age_yrs = round(min(11.5, len(alive_diff) * 0.75 + own_gens * 0.55), 2)
                morph = morphology_for_age(
                    age_yrs, species_code=base_clade, evo_branch=evo_branch
                ).to_dict()
            morph["palette"] = list(org.palette)
            guild_obj = feeding_guild_for_organism(org)
            env_zone = guild_obj["habitat_zone"]
            total_inv = sum(c.invocations for c in alive)
            vital_code = "feeding" if total_inv > 0 else ("exploring" if env_zone == "internet_ocean" else "observing")
            vital_state = {
                "code": vital_code,
                "emoji": "🍽" if vital_code == "feeding" else ("🧭" if vital_code == "exploring" else "👁"),
                "label_zh": "进食摄取" if vital_code == "feeding" else ("探索环境" if vital_code == "exploring" else "观察环境"),
                "label_en": vital_code.title(),
                "color": org.palette[0],
            }
            thought_zh = (
                f"我是从 {org.founder_cell_name or '母体细胞'} 变异分化出的「{org.name}」，"
                f"当前拥有 {len(l3_alive)} 器官 / {len(l2_alive)} 组织 / {len(l1_alive)} 单细胞，正围绕「{org.stem_goal[:28]}…」独立演进。"
            )
            thought_en = (
                f"Speciated from {org.founder_cell_name or 'founder cell'} with "
                f"{len(l3_alive)} organs, {len(l2_alive)} tissues, {len(l1_alive)} cells."
            )

        avg_e = (
            round(sum(c.energy for c in alive) / max(1, len(alive)), 2)
            if alive
            else 0.0
        )
        rel_list = [
            r
            for r in (relations or [])
            if r.get("org_a") == org.organism_id or r.get("org_b") == org.organism_id
        ]
        sym_strength = sum(
            float(r.get("strength", 0.0))
            for r in rel_list
            if r.get("relation_type") == "symbiosis"
        )
        pos_fb = sum(c.positive_feedback for c in alive)
        inv = sum(c.invocations for c in alive)
        err = sum(c.error_count for c in alive)
        err_rate = (err / inv) if inv > 0 else 0.0
        avg_burn = (sum(c.metabolic_rate for c in alive) / len(alive)) if alive else 0.0
        fitness = round(
            max(
                0.0,
                avg_e * 0.55
                + len(l3_alive) * 2.4
                + len(l2_alive) * 1.4
                + min(8, len(l1_alive)) * 0.5
                + pos_fb * 2.0
                - err_rate * 8.0
                - avg_burn * 1.8
                + sym_strength * 2.6,
            ),
            2,
        ) if org.status == "alive" and alive else 0.0

        results.append(
            {
                "organism_id": org.organism_id,
                "name": org.name,
                "species_code": org.species_code,
                "stem_goal": org.stem_goal,
                "parent_organism_id": org.parent_organism_id,
                "founder_cell_id": org.founder_cell_id,
                "founder_cell_name": org.founder_cell_name,
                "metabolic_bias": org.metabolic_bias,
                "palette": list(org.palette),
                "mutation_reason": org.mutation_reason,
                "status": org.status,
                "generation": int(org.generation),
                "offspring_count": int(org.offspring_count),
                "population_size": (
                    int((org.traits or {}).get("population_size") or default_population_bounds_for_level(int(morph.get("level", 0)))[0])
                    if org.status == "alive"
                    else 0
                ),
                "traits": dict(org.traits or {}),
                "footprint": compute_organism_resource_footprint(org, org_cells),
                "stability": compute_genomic_stability(org, age_years=age_yrs),
                "evolution_cadence": evolution_cadence_for_level(int(morph.get("level", 0))),
                "feeding_guild": feeding_guild_for_organism(org),
                "diet": (diet_prof := diet_profile_for_organism(org, age_years=age_yrs)),
                "hunger": compute_dual_hunger(
                    org=org,
                    org_cells=org_cells,
                    diet=diet_prof,
                    quota_status=quota_status,
                    fresh_signal_count=fresh_signal_count,
                    alive_prey_count=max(
                        0, sum(1 for o2 in organisms if o2.status == "alive" and o2.organism_id != org.organism_id)
                    ),
                ),
                "extinct_reason": org.extinct_reason,
                "extinct_at": org.extinct_at,
                "fitness": fitness,
                "relations": rel_list,
                "created_at": org.created_at,
                "age_years": round(age_yrs, 2),
                "morphology": morph,
                "vital_state": vital_state,
                "habitat_zone": env_zone,
                "thought_zh": thought_zh,
                "thought_en": thought_en,
                "counts": {
                    "alive_total": len(alive),
                    "organs": len(l3_alive),
                    "tissues": len(l2_alive),
                    "cells": len(l1_alive),
                    "avg_energy": avg_e,
                },
                "organs": organs_tree,
                "standalone_tissues": standalone_tissues,
                "free_cells": free_cells,
                "seed_effectors": [_serialize_unit(s) for s in seeds],
            }
        )
    return results


# Codex & Evolution Chronicle moved to smart_cell/codex.py (imported above).
