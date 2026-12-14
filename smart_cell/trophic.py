from __future__ import annotations

from typing import Any

from .types import CellRecord, CellStatus, OrganismRecord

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


