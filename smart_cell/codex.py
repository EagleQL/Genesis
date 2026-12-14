from __future__ import annotations

from typing import Any

from .morphology import (
    EVOLUTIONARY_CLADES,
    MORPHOLOGY_STAGES,
    clade_catalog,
    evolution_cadence_for_level,
    morphology_stage_for_level,
)
from .types import OrganismRecord

# ─── Primary Ecological Feeding Guilds (主食谱分类 -> 反照人类主人习惯与活动!) ───
FEEDING_GUILDS: dict[str, dict[str, Any]] = {
    "system_feeder": {
        "code": "system_feeder",
        "emoji": "⚙️",
        "name_zh": "系统信号食谱",
        "name_en": "System Signal Feeder",
        "habitat_zone": "sandbox_culture",
        "color": "#f87171",
        "desc_zh": "主食：系统负载、内存/CPU、错误日志、安全与地球硬件遥测",
        "habit_zh": "设备高负载运行 / 排查日志与系统调优",
        "clades": ("cyber_sentinel",),
    },
    "web_feeder": {
        "code": "web_feeder",
        "emoji": "🌐",
        "name_zh": "网络情报食谱",
        "name_en": "Web Intel Feeder",
        "habitat_zone": "internet_ocean",
        "color": "#38bdf8",
        "desc_zh": "主食：Google News、Google 检索、学术论文、维基、行情与公网新闻",
        "habit_zh": "高频追踪公网资讯、前沿科技与资料检索",
        "clades": ("ai_scholar", "frontier_nomad"),
    },
    "human_work_feeder": {
        "code": "human_work_feeder",
        "emoji": "💼",
        "name_zh": "人类工作与产出食谱",
        "name_en": "Human Work & Output Feeder",
        "habitat_zone": "workspace_reef",
        "color": "#34d399",
        "desc_zh": "主食：人类委托任务、本地待办/文档、GitHub 代码变更、工作区产物与外部协作接口",
        "habit_zh": "专注编码研发、处理待办任务与项目产出",
        "clades": ("code_symbiote",),
    },
    "game_feeder": {
        "code": "game_feeder",
        "emoji": "🎮",
        "name_zh": "游戏与娱乐数据食谱",
        "name_en": "Game & Entertainment Feeder",
        "habitat_zone": "game_arcade",
        "color": "#f472b6",
        "desc_zh": "主食：游戏对局、Steam/主机事件、电竞资讯与高频娱乐互动流",
        "habit_zh": "正在游玩游戏或关注游戏娱乐动态",
        "clades": ("game_sprite",),
    },
    "omnivore_feeder": {
        "code": "omnivore_feeder",
        "emoji": "🌈",
        "name_zh": "全谱杂食性",
        "name_en": "Omnivore Integrator",
        "habitat_zone": "evolution_forge",
        "color": "#bc8cff",
        "desc_zh": "主食：跨系统、网络、工作与捕食他体的全域混合营养",
        "habit_zh": "多线并行、跨领域综合协作",
        "clades": ("prime_generalist", "neural_weaver"),
    },
}


def classify_signal_guild(topic: str, payload: dict[str, Any] | None = None) -> str:
    """Classify any real signal into one of the 5 human-habit feeding guilds."""
    tp = str(topic or "").lower()
    p = payload or {}
    txt = (tp + " " + str(p.get("title") or "") + " " + str(p.get("summary") or "")).lower()
    if (
        tp.startswith(("env.game", "env.webhook.game"))
        or any(k in txt for k in ("steam", "esport", "gaming", "xbox", "playstation", "nintendo", "游戏", "电竞", "通关", "副本", "对局", "黑神话"))
    ):
        return "game_feeder"
    if tp.startswith(("env.human", "env.host", "env.inbox", "env.dev.git", "env.world.code", "env.agency", "user.")):
        return "human_work_feeder"
    if tp.startswith(("env.sys", "env.dev.log", "env.biosphere", "env.world.earth", "env.security")):
        return "system_feeder"
    if tp.startswith(("env.world.", "env.rss", "env.internet", "env.http")):
        return "web_feeder"
    return "omnivore_feeder"


def feeding_guild_for_organism(org: OrganismRecord) -> dict[str, Any]:
    tr = org.traits or {}
    explicit = str(tr.get("feeding_guild") or "")
    if explicit in FEEDING_GUILDS:
        return dict(FEEDING_GUILDS[explicit])
    base_clade = str(tr.get("base_clade") or org.species_code.split("__")[0])
    for g in FEEDING_GUILDS.values():
        if base_clade in g["clades"]:
            return dict(g)
    return dict(FEEDING_GUILDS["omnivore_feeder"])


def infer_human_activity_mirror(
    organisms_tree: list[dict[str, Any]],
    recent_signals: list[dict[str, Any]],
) -> dict[str, Any]:
    """Read the living species distribution across feeding guilds + real signal stream to
    mirror the human owner's recent habits and activities right onto the Theater HUD."""
    sig_counts = {k: 0 for k in FEEDING_GUILDS}
    for s in recent_signals:
        g = classify_signal_guild(str(s.get("topic") or ""), s.get("payload") if isinstance(s.get("payload"), dict) else None)
        sig_counts[g] = sig_counts.get(g, 0) + 1

    guild_pop = {k: 0 for k in FEEDING_GUILDS}
    guild_lineages = {k: 0 for k in FEEDING_GUILDS}
    for o in organisms_tree:
        if o.get("status") != "alive":
            continue
        gc = str((o.get("feeding_guild") or {}).get("code") or "omnivore_feeder")
        if gc not in guild_pop:
            gc = "omnivore_feeder"
        guild_pop[gc] += max(1, int(o.get("population_size") or 1))
        guild_lineages[gc] += 1

    total_pop = max(1, sum(guild_pop.values()))
    total_sigs = max(1, sum(sig_counts.values()))
    guilds_out: list[dict[str, Any]] = []
    for k, meta in FEEDING_GUILDS.items():
        pop_pct = int(round((guild_pop[k] / total_pop) * 100))
        sig_pct = int(round((sig_counts[k] / total_sigs) * 100))
        guilds_out.append(
            {
                "code": k,
                "emoji": meta["emoji"],
                "name_zh": meta["name_zh"],
                "habitat_zone": meta["habitat_zone"],
                "color": meta["color"],
                "habit_zh": meta["habit_zh"],
                "population": guild_pop[k],
                "lineages": guild_lineages[k],
                "pop_pct": pop_pct,
                "recent_signals": sig_counts[k],
                "sig_pct": sig_pct,
            }
        )

    # Identify dominant non-omnivore habit & quietest domain
    specialized = [g for g in guilds_out if g["code"] != "omnivore_feeder"]
    specialized.sort(key=lambda x: (x["recent_signals"] * 3 + x["pop_pct"]), reverse=True)
    top1 = specialized[0]
    top2 = specialized[1] if len(specialized) > 1 else top1
    quiet = min(specialized, key=lambda x: (x["recent_signals"], x["population"]))

    if sum(sig_counts.values()) == 0:
        narrative_zh = "当前环境信号平稳，各食谱群落保持基础生态巡航；接入更多真实活动后群落分布将自动映射主人习惯"
    else:
        narrative_zh = (
            f"群落镜像推测：当前「{top1['emoji']} {top1['name_zh']}」(占 {top1['pop_pct']}% · 近信号 {top1['recent_signals']}) "
            f"与「{top2['emoji']} {top2['name_zh']}」最活跃 → 主人近期主要在「{top1['habit_zh']}」；"
            f"「{quiet['emoji']} {quiet['name_zh']}」相对安静（{quiet['recent_signals']} 信号）"
        )
    return {
        "dominant_guild": top1["code"],
        "dominant_habit_zh": top1["habit_zh"],
        "narrative_zh": narrative_zh,
        "guilds": guilds_out,
    }



_CHRONICLE_CATEGORY_MAP: dict[str, str] = {
    "speciate": "evolution",
    "trait_evolve": "evolution",
    "defense_evolve": "evolution",
    "token_frugality": "evolution",
    "predate_digest": "predation",
    "cannibalism": "predation",
    "conspecific_kill": "predation",
    "hunt_escaped": "predation",
    "endosymbiosis": "fusion_dna",
    "predate_unit": "fusion_dna",
    "dna_steal": "fusion_dna",
    "dna_inject": "fusion_dna",
    "viral_dna_feedback": "fusion_dna",
    "symbiosis": "fusion_dna",
    "extinct": "extinction",
    "famine": "extinction",
    "reproduce": "reproduction",
    "stress_reproduce": "reproduction",
    "thanatosis_enter": "survival",
    "thanatosis_fooled": "survival",
    "thanatosis_wake": "survival",
    "hibernation_enter": "survival",
    "hibernation_wake": "survival",
    "abiotic_hibernation": "survival",
    "counterbalance": "survival",
    "genomic_immunity": "survival",
    "viral_dna_blocked": "survival",
    "divergent_speciation": "evolution",
    "species_established": "evolution",
    "sensory_evolved": "evolution",
    "sensory_source_discovered": "evolution",
    "sensory_optimized": "evolution",
    "mutant_maladapted": "extinction",
    "mutation_declined": "survival",
    "hunger_forage_boost": "survival",
    "hunger_distress": "survival",
    "mission_done": "evolution",
    "mission_reward": "evolution",
    "mission_penalty": "extinction",
    "compete": "predation",
    "atom_converged": "evolution",
    "llm_verified": "evolution",
    "privileged_llm_evolve": "evolution",
    "privilege_granted": "evolution",
    "privilege_revoked": "survival",
    "symbolic_evolved": "evolution",
    "work_delivered": "evolution",
}


def build_codex_and_chronicle(
    organisms_tree: list[dict[str, Any]],
    events: list[dict[str, Any]],
    relations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the complete visual Encyclopedia (Codex), Lineage/Predation/Fusion/Rebirth Graph,
    and Categorized Evolution Chronicle from live organisms and organism_events."""
    org_by_id = {o["organism_id"]: o for o in organisms_tree}
    chronological_orgs = sorted(organisms_tree, key=lambda o: float(o.get("created_at") or 0.0))

    # 1) Detect per-species convergent rebirths (a new individual born AFTER a predecessor ended)
    species_meta: dict[str, dict[str, Any]] = {
        "prime_generalist": {
            "species_code": "prime_generalist",
            "name_zh": "元祖智胞体",
            "name_en": "Prime Generalist",
            "stem_goal": "通用多层级信息流消化与自主演化母体",
            "palette": ["#bc8cff", "#58a6ff", "#3fb950"],
        }
    }
    from .speciation import SPECIES_PROFILES
    for prof in SPECIES_PROFILES:
        species_meta[prof.species_code] = {
            "species_code": prof.species_code,
            "name_zh": prof.name_zh,
            "name_en": prof.name_en,
            "stem_goal": prof.stem_goal,
            "palette": list(prof.palette),
        }

    reborn_ids: set[str] = set()
    rebirth_edges: list[dict[str, Any]] = []
    by_species_orgs: dict[str, list[dict[str, Any]]] = {}
    for o in chronological_orgs:
        sc = str(o.get("species_code") or "prime_generalist")
        prev_list = by_species_orgs.get(sc, [])
        # Check if all predecessors had already died/merged OR any predecessor was already extinct before this one was born!
        created_ts = float(o.get("created_at") or 0.0)
        ended_preds = [
            p
            for p in prev_list
            if p.get("status") != "alive"
            and float(p.get("extinct_at") or 0.0) > 0.0
            and float(p.get("extinct_at") or 0.0) <= created_ts + 2.0
        ]
        # True species rebirth = no member of this species was alive when this specimen appeared (convergent re-evolution!)
        alive_at_birth = [
            p
            for p in prev_list
            if p.get("status") == "alive"
            or (float(p.get("extinct_at") or 0.0) > created_ts)
        ]
        if ended_preds and not alive_at_birth:
            reborn_ids.add(o["organism_id"])
            rebirth_edges.append(
                {
                    "type": "rebirth",
                    "from": ended_preds[-1]["organism_id"],
                    "to": o["organism_id"],
                    "label": "♻️ 灭绝后趋同再生",
                }
            )
        by_species_orgs.setdefault(sc, []).append(o)

    # 2) Build Species Codex cards
    species_codex: list[dict[str, Any]] = []
    seen_codes = list(species_meta.keys()) + [
        sc for sc in by_species_orgs.keys() if sc not in species_meta
    ]
    for sc in seen_codes:
        meta = species_meta.get(
            sc,
            {
                "species_code": sc,
                "name_zh": sc,
                "name_en": sc,
                "stem_goal": "",
                "palette": ["#58a6ff", "#bc8cff", "#3fb950"],
            },
        )
        members = by_species_orgs.get(sc, [])
        alive_m = [m for m in members if m.get("status") == "alive"]
        endo_m = [m for m in members if m.get("status") == "endosymbiont"]
        ext_m = [m for m in members if m.get("status") == "extinct"]
        rebirth_cnt = sum(1 for m in members if m["organism_id"] in reborn_ids)

        all_morphs: list[str] = []
        all_caps: list[str] = []
        peak_fit = 0.0
        peak_pow = 0.0
        max_gen = 0
        max_lvl = 0
        tot_xp = 0
        tot_viral = 0
        for m in members:
            tr = m.get("traits") or {}
            for mp in tr.get("morph_mutations") or []:
                if mp not in all_morphs:
                    all_morphs.append(mp)
            for cp in tr.get("capabilities") or []:
                if cp not in all_caps:
                    all_caps.append(cp)
            peak_fit = max(peak_fit, float(m.get("fitness") or 0.0))
            peak_pow = max(peak_pow, float(m.get("survival_power") or m.get("fitness") or 0.0))
            max_gen = max(max_gen, int(m.get("generation") or 1))
            max_lvl = max(max_lvl, int((m.get("morphology") or {}).get("level") or 0))
            tot_xp += int(tr.get("digested_xp") or 0)
            tot_viral += int(tr.get("viral_edits_count") or 0)

        if not members:
            sp_status = "undiscovered"
        elif alive_m and rebirth_cnt > 0:
            sp_status = "reborn"
        elif len(alive_m) >= 2:
            sp_status = "thriving"
        elif len(alive_m) == 1:
            sp_status = "endangered"
        elif endo_m:
            sp_status = "endosymbiont"
        else:
            sp_status = "extinct"

        max_stage_obj = morphology_stage_for_level(max_lvl, species_code=sc)
        species_codex.append(
            {
                "species_code": sc,
                "name_zh": meta["name_zh"],
                "name_en": meta["name_en"],
                "stem_goal": meta["stem_goal"],
                "palette": meta["palette"],
                "status": sp_status,
                "total_born": len(members),
                "alive_count": len(alive_m),
                "endosymbiont_count": len(endo_m),
                "extinct_count": len(ext_m),
                "rebirth_count": rebirth_cnt,
                "max_generation": max_gen,
                "max_morph_level": max_lvl,
                "max_morph_code": max_stage_obj.code,
                "max_morph_name_zh": max_stage_obj.name_zh,
                "max_morph_name_en": max_stage_obj.name_en,
                "peak_fitness": round(peak_fit, 1),
                "peak_power": round(peak_pow, 1),
                "total_digested_xp": tot_xp,
                "total_viral_edits": tot_viral,
                "morph_mutations": all_morphs,
                "capabilities": all_caps,
                "latest_specimen_id": members[-1]["organism_id"] if members else None,
                "specimen_ids": [m["organism_id"] for m in members],
            }
        )

    # 3) Build Lineage, Predation, Cannibalism, Endosymbiosis & Rebirth Graph
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = list(rebirth_edges)
    seen_edges: set[tuple[str, str, str]] = {
        (e["type"], e["from"], e["to"]) for e in edges
    }
    for o in chronological_orgs:
        oid = o["organism_id"]
        pid = o.get("parent_organism_id")
        if pid and pid in org_by_id:
            etype = "speciate" if org_by_id[pid].get("species_code") != o.get("species_code") else "reproduce"
            key = (etype, pid, oid)
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append(
                    {
                        "type": etype,
                        "from": pid,
                        "to": oid,
                        "label": "🧬 变异新种" if etype == "speciate" else "🌱 繁衍子代",
                    }
                )
        tr = o.get("traits") or {}
        nodes.append(
            {
                "id": oid,
                "name": o["name"],
                "species_code": o["species_code"],
                "generation": int(o.get("generation") or 1),
                "status": o.get("status") or "alive",
                "is_reborn": oid in reborn_ids,
                "playing_dead": bool(tr.get("playing_dead")),
                "hibernating": bool(tr.get("hibernating")),
                "palette": o.get("palette") or ["#58a6ff", "#bc8cff", "#3fb950"],
                "morph_level": int((o.get("morphology") or {}).get("level") or 0),
                "morph_name_zh": (o.get("morphology") or {}).get("name_zh", ""),
                "morph_mutations": list(tr.get("morph_mutations") or []),
                "capabilities": list(tr.get("capabilities") or []),
                "endosymbionts": list(tr.get("endosymbionts") or []),
                "viral_edits_count": int(tr.get("viral_edits_count") or 0),
                "digested_xp": int(tr.get("digested_xp") or 0),
                "prey_eaten_count": int(tr.get("prey_eaten_count") or 0),
                "stress_repro_count": int(tr.get("stress_repro_count") or 0),
                "fitness": float(o.get("fitness") or 0.0),
                "survival_power": float(o.get("survival_power") or o.get("fitness") or 0.0),
                "age_years": float(o.get("age_years") or 0.0),
                "diet": o.get("diet"),
                "footprint": o.get("footprint"),
                "stability": o.get("stability"),
                "offspring_count": int(o.get("offspring_count") or 0),
                "mutation_reason": o.get("mutation_reason") or "",
                "extinct_reason": o.get("extinct_reason") or "",
                "created_at": o.get("created_at"),
                "extinct_at": o.get("extinct_at"),
            }
        )

    # Extract predation / cannibalism / endosymbiosis / DNA transfer edges from events!
    cat_counts: dict[str, int] = {
        "evolution": 0,
        "predation": 0,
        "fusion_dna": 0,
        "extinction": 0,
        "reproduction": 0,
        "survival": 0,
    }
    kind_counts: dict[str, int] = {}
    milestones: list[dict[str, Any]] = []

    for ev in events:
        k = str(ev.get("kind") or "")
        cat = _CHRONICLE_CATEGORY_MAP.get(k, "evolution")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
        kind_counts[k] = kind_counts.get(k, 0) + 1

        a_id = ev.get("actor_org_id")
        t_id = ev.get("target_org_id")
        a_name = org_by_id[a_id]["name"] if (a_id and a_id in org_by_id) else (a_id or "")
        t_name = org_by_id[t_id]["name"] if (t_id and t_id in org_by_id) else (t_id or "")

        if a_id and t_id and a_id in org_by_id and t_id in org_by_id:
            if k in ("predate_digest", "cannibalism", "conspecific_kill"):
                ek = ("cannibalism" if k in ("cannibalism", "conspecific_kill") else "predation", a_id, t_id)
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    edges.append(
                        {
                            "type": ek[0],
                            "from": a_id,
                            "to": t_id,
                            "label": "🩸 同类相食" if ek[0] == "cannibalism" else "🦁 捕食消化",
                        }
                    )
            elif k == "endosymbiosis":
                ek = ("fusion", a_id, t_id)
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    edges.append({"type": "fusion", "from": a_id, "to": t_id, "label": "🦠 内共生融合"})
            elif k in ("dna_steal", "dna_inject", "predate_unit"):
                ek = ("dna_transfer", a_id, t_id)
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    edges.append({"type": "dna_transfer", "from": a_id, "to": t_id, "label": "🧬 DNA/单元转移"})

        milestones.append(
            {
                "id": ev.get("id"),
                "kind": k,
                "category": cat,
                "actor_id": a_id,
                "actor_name": a_name,
                "target_id": t_id,
                "target_name": t_name,
                "summary": ev.get("summary") or "",
                "ts": ev.get("ts"),
            }
        )

    summary = {
        "total_species_discovered": sum(1 for s in species_codex if s["total_born"] > 0),
        "total_species_catalog": len(species_codex),
        "total_specimens": len(organisms_tree),
        "alive_specimens": sum(1 for o in organisms_tree if o.get("status") == "alive"),
        "endosymbiont_specimens": sum(1 for o in organisms_tree if o.get("status") == "endosymbiont"),
        "extinct_specimens": sum(1 for o in organisms_tree if o.get("status") == "extinct"),
        "total_rebirths": len(reborn_ids),
        "predation_total": kind_counts.get("predate_digest", 0),
        "cannibalism_total": kind_counts.get("cannibalism", 0) + kind_counts.get("conspecific_kill", 0),
        "fusion_total": kind_counts.get("endosymbiosis", 0),
        "viral_dna_total": kind_counts.get("viral_dna_feedback", 0) + kind_counts.get("dna_steal", 0) + kind_counts.get("dna_inject", 0),
        "stress_repro_total": kind_counts.get("stress_reproduce", 0),
        "repro_total": kind_counts.get("reproduce", 0),
        "thanatosis_total": kind_counts.get("thanatosis_enter", 0),
        "hibernation_total": kind_counts.get("hibernation_enter", 0) + kind_counts.get("abiotic_hibernation", 0),
        "category_counts": cat_counts,
    }

    # 4) Build Multi-Clade Branching Morphology Codex:
    # Each species clade has its OWN independent L0 -> L∞ morphology progression tree!
    clade_trees: dict[str, list[dict[str, Any]]] = {}
    for clade_code in EVOLUTIONARY_CLADES.keys():
        clade_orgs = [
            o
            for o in organisms_tree
            if ((o.get("traits") or {}).get("base_clade") or str(o.get("species_code") or "prime_generalist").split("__")[0]) == clade_code
        ]
        clade_max = max(
            (int((o.get("morphology") or {}).get("level") or 0) for o in clade_orgs),
            default=-1,
        )
        clade_horizon = max(5, min(len(MORPHOLOGY_STAGES) - 1, clade_max + 2), clade_max + 1)
        stages_list: list[dict[str, Any]] = []
        for lvl in range(0, clade_horizon + 1):
            st = morphology_stage_for_level(lvl, species_code=clade_code)
            at_stage_alive = [
                {
                    "id": o["organism_id"],
                    "name": o["name"],
                    "age_years": o.get("age_years", 0),
                    "evo_branch_zh": (o.get("morphology") or {}).get("evo_branch_zh", ""),
                }
                for o in clade_orgs
                if o.get("status") == "alive" and int((o.get("morphology") or {}).get("level") or 0) == lvl
            ]
            at_stage_all = [
                o for o in clade_orgs if int((o.get("morphology") or {}).get("level") or 0) >= lvl
            ]
            stages_list.append(
                {
                    **st.to_dict(),
                    "cadence": evolution_cadence_for_level(lvl),
                    "unlocked": clade_max >= 0 and lvl <= clade_max,
                    "is_horizon": lvl > clade_max and lvl == clade_horizon,
                    "current_alive": at_stage_alive,
                    "reached_total": len(at_stage_all),
                }
            )
        clade_trees[clade_code] = stages_list

    alive_for_pyr = [o for o in organisms_tree if o.get("status") == "alive"]
    low_n = sum(1 for o in alive_for_pyr if int((o.get("morphology") or {}).get("level") or 0) <= 2)
    mid_n = sum(1 for o in alive_for_pyr if 3 <= int((o.get("morphology") or {}).get("level") or 0) <= 4)
    high_n = sum(1 for o in alive_for_pyr if int((o.get("morphology") or {}).get("level") or 0) >= 5)
    low_pop = sum(int(o.get("population_size") or 1) for o in alive_for_pyr if int((o.get("morphology") or {}).get("level") or 0) <= 2)
    mid_pop = sum(int(o.get("population_size") or 1) for o in alive_for_pyr if 3 <= int((o.get("morphology") or {}).get("level") or 0) <= 4)
    high_pop = sum(int(o.get("population_size") or 1) for o in alive_for_pyr if int((o.get("morphology") or {}).get("level") or 0) >= 5)
    active_low = sum(
        1
        for o in alive_for_pyr
        if int((o.get("morphology") or {}).get("level") or 0) <= 2
        and not (o.get("traits") or {}).get("playing_dead")
        and not (o.get("traits") or {}).get("hibernating")
    )
    active_mid = sum(
        1
        for o in alive_for_pyr
        if 3 <= int((o.get("morphology") or {}).get("level") or 0) <= 4
        and not (o.get("traits") or {}).get("playing_dead")
        and not (o.get("traits") or {}).get("hibernating")
    )
    by_lvl_pop: dict[int, int] = {}
    by_lvl_lin: dict[int, int] = {}
    for o in alive_for_pyr:
        lv = int((o.get("morphology") or {}).get("level") or 0)
        by_lvl_pop[lv] = by_lvl_pop.get(lv, 0) + int(o.get("population_size") or 1)
        by_lvl_lin[lv] = by_lvl_lin.get(lv, 0) + 1
    s_lvls = sorted(by_lvl_pop.keys())
    strict_mono = all(by_lvl_pop[s_lvls[i]] > by_lvl_pop[s_lvls[i + 1]] for i in range(len(s_lvls) - 1))
    pyramid = {
        "low_tier": low_n,
        "mid_tier": mid_n,
        "high_tier": high_n,
        "active_low": active_low,
        "active_mid": active_mid,
        "low_pop": low_pop,
        "mid_pop": mid_pop,
        "high_pop": high_pop,
        "by_level_pop": {f"L{k}": by_lvl_pop[k] for k in s_lvls},
        "by_level_lineages": {f"L{k}": by_lvl_lin[k] for k in s_lvls},
        "strict_monotonic": strict_mono,
        "total_individuals": low_pop + mid_pop + high_pop,
        "healthy": strict_mono and low_n > high_n and low_pop > high_pop and active_low >= max(1, low_n // 2),
        "incipient_mutants": sum(1 for o in alive_for_pyr if (o.get("traits") or {}).get("speciation_stage") == "incipient_mutant"),
        "established_new_species": sum(1 for o in alive_for_pyr if (o.get("traits") or {}).get("speciation_stage") == "established_species"),
        "maladapted_fossils": sum(1 for o in organisms_tree if (o.get("traits") or {}).get("speciation_stage") == "maladapted_fossil"),
    }

    # Bound serialized lineage_graph & milestones so long-running colonies never bloat /api/state to multi-MB
    if len(nodes) > 72:
        priority_nodes = [n for n in nodes if n.get("status") in ("alive", "endosymbiont") or n.get("id") == "org_prime"]
        p_ids = {n["id"] for n in priority_nodes}
        other_nodes = [n for n in nodes if n["id"] not in p_ids]
        other_nodes.sort(key=lambda n: (float(n.get("extinct_at") or n.get("created_at") or 0.0)), reverse=True)
        keep_n = max(0, 72 - len(priority_nodes))
        visible_nodes = priority_nodes + other_nodes[:keep_n]
        visible_ids = {n["id"] for n in visible_nodes}
        visible_edges = [e for e in edges if e.get("from") in visible_ids and e.get("to") in visible_ids][:140]
    else:
        visible_nodes = nodes
        visible_edges = edges[:140]

    return {
        "summary": summary,
        "pyramid": pyramid,
        "clades": clade_catalog(),
        "clade_trees": clade_trees,
        "morphology_codex": clade_trees.get("prime_generalist", []),
        "species_codex": species_codex,
        "lineage_graph": {"nodes": visible_nodes, "edges": visible_edges},
        "milestones": milestones[:80],
    }
