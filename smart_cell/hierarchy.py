from __future__ import annotations

from typing import Any

from .biosphere import compute_organism_resource_footprint
from .codex import feeding_guild_for_organism
from .morphology import (
    SUB_BRANCH_MODS,
    evolution_cadence_for_level,
    morphology_for_age,
    morphology_stage_for_level,
)
from .trophic import (
    compute_dual_hunger,
    compute_genomic_stability,
    default_population_bounds_for_level,
    diet_profile_for_organism,
)
from .types import CellRecord, CellStatus, CellTier, OrganismRecord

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
    from .speciation import (
        SPECIES_PROFILES,
        OrganismEcologyEngine,
        _topic_matches,
        friendly_unit_description,
        friendly_unit_title,
    )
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

        # Keep serialized traits lean (bound long evolution history lists in API payload)
        lean_traits = dict(org.traits or {})
        if isinstance(lean_traits.get("history"), list) and len(lean_traits["history"]) > 10:
            lean_traits["history"] = lean_traits["history"][-10:]
        is_alive = org.status == "alive"
        diet_prof = diet_profile_for_organism(org, age_years=age_yrs)
        alive_total_others = (
            max(0, sum(1 for o2 in organisms if o2.status == "alive" and o2.organism_id != org.organism_id))
            if is_alive
            else 0
        )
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
                    if is_alive
                    else 0
                ),
                "traits": lean_traits,
                "footprint": compute_organism_resource_footprint(org, org_cells) if is_alive else None,
                "stability": compute_genomic_stability(org, age_years=age_yrs) if is_alive else None,
                "evolution_cadence": evolution_cadence_for_level(int(morph.get("level", 0))),
                "feeding_guild": feeding_guild_for_organism(org),
                "diet": diet_prof,
                "hunger": (
                    compute_dual_hunger(
                        org=org,
                        org_cells=org_cells,
                        diet=diet_prof,
                        quota_status=quota_status,
                        fresh_signal_count=fresh_signal_count,
                        alive_prey_count=alive_total_others,
                    )
                    if is_alive
                    else None
                ),
                "extinct_reason": org.extinct_reason,
                "extinct_at": org.extinct_at,
                "fitness": fitness,
                "relations": rel_list if is_alive else [],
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
                "organs": organs_tree if is_alive else [],
                "standalone_tissues": standalone_tissues if is_alive else [],
                "free_cells": free_cells if is_alive else [],
                "seed_effectors": [_serialize_unit(s) for s in seeds] if is_alive else [],
            }
        )
    return results


# Codex & Evolution Chronicle moved to smart_cell/codex.py (imported above).
