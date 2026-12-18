from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .store import StateStore
from .types import CellRecord, CellStatus, CellTier


DEFAULT_TIER_BASAL_MULT: dict[str, float] = {
    CellTier.CELL.value: 0.6,    # L1 单细胞：低基础耗能（类似表皮/感受细胞，易于低成本存活和繁殖）
    CellTier.TISSUE.value: 1.0,  # L2 组织：中等基础耗能（协同聚合）
    CellTier.ORGAN.value: 1.8,   # L3 器官：高基础耗能（类似心脏/大脑，必须持续产出价值否则快速淘汰）
    CellTier.SEED.value: 0.0,
}

DEFAULT_NICHE_CAPS: dict[str, int] = {
    CellTier.CELL.value: 3,      # 每种原子功能生态位最多 3 个（兼顾竞争淘汰与并发处理，避免臃肿）
    CellTier.TISSUE.value: 2,    # 每种组织生态位最多 2 个
    CellTier.ORGAN.value: 2,     # 每种高级器官生态位最多 2 个
}

DEFAULT_MITOSIS_ENERGY: dict[str, float] = {
    CellTier.CELL.value: 10.5,   # 低耗能单细胞最容易达到繁殖阈值
    CellTier.TISSUE.value: 12.0,
    CellTier.ORGAN.value: 15.0,  # 高耗能器官只有在获得强正向反馈后才允许繁殖
}


@dataclass(frozen=True)
class MetabolicConfig:
    initial_energy: float = 10.0
    max_energy: float = 24.0
    basal_decay: float = 0.5
    exec_cost: float = 0.05
    error_penalty: float = 2.0
    info_nutrient_reward: float = 0.28
    useful_emit_reward: float = 0.35
    foraging_energy_threshold: float = 7.5
    positive_feedback_reward: float = 4.0
    negative_feedback_penalty: float = 4.0
    max_error_rate: float = 0.5
    min_invocations_for_error_gc: int = 3
    tier_basal_mult: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_TIER_BASAL_MULT)
    )
    niche_caps: dict[str, int] = field(
        default_factory=lambda: dict(DEFAULT_NICHE_CAPS)
    )
    mitosis_energy: dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_MITOSIS_ENERGY)
    )
    max_replicas_per_species: int = 2
    mitosis_parent_cost: float = 3.0
    mitosis_child_energy: float = 8.5
    dormant_energy_threshold: float = 4.0
    dormant_energy_floor: float = 2.0
    dormant_decay_mult: float = 0.1


ASYNC_LOW_FREQ_PREFIXES: tuple[str, ...] = (
    "env.rss.",
    "env.http.",
    "env.webhook.",
    "cell.rss.",
    "cell.ai.",
    "tissue.ai.",
    "tissue.release.",
)


class Metabolism:
    """Energy accounting and programmed cell death (apoptosis)."""

    def __init__(self, store: StateStore, config: MetabolicConfig | None = None) -> None:
        self.store = store
        self.config = config or MetabolicConfig()

    def adjust(self, cell: CellRecord, delta: float, reason: str) -> CellRecord:
        if cell.status != CellStatus.ALIVE.value:
            return cell
        if cell.immortal and delta < 0:
            self.store.save_cell(cell)
            return cell
        new_energy = min(self.config.max_energy, cell.energy + delta)
        cell.energy = round(new_energy, 4)
        self.store.save_cell(cell)
        self.store.record_energy(cell.cell_id, round(delta, 4), cell.energy, reason)
        return cell

    def compute_metabolic_rate(self, cell: CellRecord) -> float:
        """Per-tick basal energy cost scaled by biological tier, LLM spawn tokens, and latency."""
        if cell.immortal:
            return 0.0
        mult = self.config.tier_basal_mult.get(cell.tier, 1.0)
        token_factor = 1.0 + min(0.6, max(0, cell.spawn_tokens) / 8000.0)
        latency_factor = 1.0 + min(0.5, max(0.0, cell.avg_exec_ms) / 800.0)
        # Holding synaptic state costs modest maintenance energy (up to +25% at 8KB)
        state_factor = 1.0 + min(0.25, max(0, cell.state_bytes) / 8192.0 * 0.25)
        # Diversity discount: rare/unique cells enjoy lower maintenance cost to prevent monomorphic stagnation
        diversity_factor = 0.85 if len(cell.subscribes or []) > 1 else 1.0
        return round(
            self.config.basal_decay * mult * token_factor * latency_factor * state_factor * diversity_factor, 4
        )

    def fitness_score(self, cell: CellRecord) -> float:
        """Higher score = fitter; strongly rewards low metabolic_rate & low spawn_tokens."""
        rate = max(0.15, cell.metabolic_rate or self.compute_metabolic_rate(cell))
        efficiency = cell.energy / rate
        fb_score = (cell.positive_feedback * 6.0) - (cell.negative_feedback * 8.0)
        err_pen = cell.error_rate() * 15.0
        tok_pen = cell.spawn_tokens / 2000.0
        return round(efficiency + fb_score - err_pen - tok_pen, 4)

    def niche_cap_for(self, tier: str) -> int:
        return self.config.niche_caps.get(tier, 2)

    def charge_execution(
        self, cell: CellRecord, failed: bool = False, exec_ms: float = 0.0
    ) -> CellRecord:
        cell.invocations += 1
        if exec_ms > 0:
            if cell.avg_exec_ms <= 0:
                cell.avg_exec_ms = round(exec_ms, 2)
            else:
                cell.avg_exec_ms = round(cell.avg_exec_ms * 0.7 + exec_ms * 0.3, 2)
        cell.metabolic_rate = self.compute_metabolic_rate(cell)
        if failed:
            cell.error_count += 1
            return self.adjust(cell, -self.config.error_penalty, "execution_error")
        cost = round(self.config.exec_cost * (1.0 + min(1.0, exec_ms / 500.0)), 4)
        return self.adjust(cell, -cost, "execution")

    def absorb_information_nutrient(
        self, cell: CellRecord, topic: str, novelty: float = 1.0
    ) -> float:
        """Information/signals serve directly as metabolic nutrients & energy.
        Novel, high-entropy inputs feed the cell; repetitive inputs yield 0 nutrient."""
        if cell.status != CellStatus.ALIVE.value or cell.immortal:
            return 0.0
        nov = max(0.0, min(1.5, float(novelty)))
        if nov <= 0.0:
            return 0.0
        # Evolutionary diet shift: advanced organisms get diminishing returns from raw low-level
        # environmental signals, driving them toward higher-density predation/digestion & missions.
        diet_mult = 1.0
        is_high_density_nutrient = topic.startswith(
            ("env.organism.digested", "env.human.mission", "env.internet.expedition")
        )
        if not is_high_density_nutrient:
            org = self.store.get_organism(cell.organism_id or "org_prime")
            if org is not None:
                tr = org.traits or {}
                evo_lvl = int(tr.get("evolution_level", 0))
                has_endo = bool(tr.get("endosymbionts"))
                if evo_lvl >= 4 or has_endo:
                    diet_mult = 0.40
                elif evo_lvl >= 2:
                    diet_mult = 0.72
        # Diminishing metabolic returns when cell is already near saturation (>16.0 E)
        # Prevents E=44 runaway energy inflation and restores real Darwinian selection pressure.
        sat_mult = 1.0 if cell.energy < 14.0 else (0.45 if cell.energy < 19.0 else 0.15)
        gain = round(self.config.info_nutrient_reward * nov * diet_mult * sat_mult, 4)
        if gain > 0:
            reason = (
                f"info_nutrient:{topic}"
                if diet_mult >= 0.99
                else f"info_nutrient_diet({int(diet_mult*100)}%):{topic}"
            )
            self.adjust(cell, gain, reason)
        return gain

    def charge_sensory_maintenance(
        self,
        org_cells: list[CellRecord],
        active_organ_count: int,
        abiotic_pressure: float = 0.0,
    ) -> float:
        """Charge real bio-energetic maintenance cost for an organism's active sensory organs.
        Higher organ count + tighter abiotic capacity directly increases metabolic burden!"""
        if active_organ_count <= 0 or not org_cells:
            return 0.0
        alive = [c for c in org_cells if c.status == CellStatus.ALIVE.value and not c.immortal]
        if not alive:
            return 0.0
        # Super-linear sensory neural upkeep: 1st organ cheap (0.18), extra organs increasingly expensive
        total_burn = round((0.18 * active_organ_count + 0.09 * max(0, active_organ_count - 1) ** 1.5) * (1.0 + max(0.0, abiotic_pressure) * 1.4), 4)
        per_cell = round(total_burn / max(1, len(alive)), 4)
        if per_cell > 0:
            for c in alive:
                self.adjust(c, -per_cell, f"sensory_upkeep(n={active_organ_count})")
        return total_burn

    def cell_hunger(self, cell: CellRecord) -> float:
        """Intrinsic foraging hunger drive in [0.0, 1.0].
        Rises when energy drops below initial baseline or cell sits starved without signals."""
        if cell.immortal or cell.status != CellStatus.ALIVE.value:
            return 0.0
        energy_deficit = max(
            0.0, (self.config.initial_energy - cell.energy) / max(1.0, self.config.initial_energy)
        )
        starvation_ratio = 0.0
        if cell.age_ticks >= 2 and cell.invocations == 0:
            starvation_ratio = min(0.55, 0.2 + cell.age_ticks * 0.07)
        elif cell.age_ticks >= 4 and (cell.invocations / max(1, cell.age_ticks)) < 0.25:
            starvation_ratio = 0.25
        return round(min(1.0, energy_deficit * 0.8 + starvation_ratio), 3)

    def reward_emission(
        self, cell: CellRecord, consumed_count: int, novelty: float = 1.0
    ) -> CellRecord:
        cell.emit_count += 1
        if consumed_count > 0:
            nov = max(0.0, min(1.5, float(novelty)))
            reward = round(self.config.useful_emit_reward * nov, 4)
            if reward > 0:
                reason = (
                    "downstream_consumed"
                    if nov >= 0.8
                    else f"downstream_low_novelty({nov:.2f})"
                )
                return self.adjust(cell, reward, reason)
        self.store.save_cell(cell)
        return cell

    def apply_feedback(self, trace_id: str, score: int, note: str = "") -> list[str]:
        affected = self.store.trace_cells(trace_id)
        for cid in affected:
            cell = self.store.get_cell(cid)
            if not cell or cell.status != CellStatus.ALIVE.value:
                continue
            if score > 0:
                cell.positive_feedback += 1
                self.adjust(
                    cell,
                    self.config.positive_feedback_reward,
                    f"user_positive:{note[:40]}",
                )
            elif score < 0:
                cell.negative_feedback += 1
                self.adjust(
                    cell,
                    -self.config.negative_feedback_penalty,
                    f"user_negative:{note[:40]}",
                )
        return affected

    def revert_feedback(self, trace_id: str, score: int, note: str = "") -> list[str]:
        """Undo a previously applied feedback verdict (used when a human flips their vote)."""
        affected = self.store.trace_cells(trace_id)
        for cid in affected:
            cell = self.store.get_cell(cid)
            if not cell or cell.status != CellStatus.ALIVE.value:
                continue
            if score > 0:
                cell.positive_feedback = max(0, cell.positive_feedback - 1)
                self.adjust(
                    cell,
                    -self.config.positive_feedback_reward,
                    f"user_unpositive:{note[:40]}",
                )
            elif score < 0:
                cell.negative_feedback = max(0, cell.negative_feedback - 1)
                self.adjust(
                    cell,
                    +self.config.negative_feedback_penalty,
                    f"user_unnegative:{note[:40]}",
                )
        return affected

    @staticmethod
    def _is_dormant_eligible(cell: CellRecord) -> bool:
        """Healthy cells that have either proven themselves or guard low-frequency async streams
        enter low-power dormancy instead of starving between sparse external events."""
        if cell.error_count > 0 or cell.negative_feedback > 0:
            return False
        if cell.invocations >= 1:
            return True
        return any(
            s.startswith(ASYNC_LOW_FREQ_PREFIXES) for s in cell.subscribes
        )

    def basal_tick_and_gc(self, abiotic_pressure: float = 0.0) -> list[tuple[CellRecord, str]]:
        """Apply tier-weighted basal decay (with 85% discount for thanatosis, 70% for hibernation,
        low-power dormancy, and abiotic CPU/RAM/Air scarcity stress multiplier), then enforce niche caps."""
        apoptosed: list[tuple[CellRecord, str]] = []
        ab_p = max(0.0, min(1.0, float(abiotic_pressure)))
        alive_orgs_meta = self.store.list_organisms(status="alive")
        hibernating_orgs = {
            o.organism_id for o in alive_orgs_meta if (o.traits or {}).get("hibernating")
        }
        thanatosis_orgs = {
            o.organism_id for o in alive_orgs_meta if (o.traits or {}).get("playing_dead")
        }
        for cell in self.store.alive_cells():
            cell.age_ticks += 1
            if cell.immortal:
                self.store.save_cell(cell)
                continue
            rate = self.compute_metabolic_rate(cell)
            cell.metabolic_rate = rate
            oid = cell.organism_id or "org_prime"
            if oid in thanatosis_orgs:
                th_drain = round(rate * 0.15, 4)
                if th_drain > 0:
                    self.adjust(cell, -th_drain, f"basal_thanatosis:{cell.tier}")
                else:
                    self.store.save_cell(cell)
            elif oid in hibernating_orgs:
                hib_drain = round(rate * 0.30, 4)
                if hib_drain > 0:
                    self.adjust(cell, -hib_drain, f"basal_hibernation:{cell.tier}")
                else:
                    self.store.save_cell(cell)
            elif (
                cell.energy <= self.config.dormant_energy_threshold
                and self._is_dormant_eligible(cell)
            ):
                dormant_decay = round(rate * self.config.dormant_decay_mult, 4)
                max_drain = max(0.0, cell.energy - self.config.dormant_energy_floor)
                actual_drain = min(dormant_decay, max_drain)
                if actual_drain > 0:
                    self.adjust(cell, -actual_drain, f"basal_dormant:{cell.tier}")
                else:
                    self.store.save_cell(cell)
            else:
                if ab_p >= 0.35:
                    # Finite CPU/RAM/Air stress: heavy/slow/high-memory cells pay proportionally more
                    heavy_tax = 1.0 + min(0.5, (cell.avg_exec_ms / 400.0) * 0.25 + (cell.state_bytes / 8192.0) * 0.25)
                    stress_rate = round(rate * (1.0 + (ab_p - 0.25) * 1.1) * heavy_tax, 4)
                    self.adjust(cell, -stress_rate, f"basal_abiotic_stress:{cell.tier}")
                else:
                    self.adjust(cell, -rate, f"basal_metabolism:{cell.tier}")
            reason = self._check_apoptosis(cell)
            if reason is not None:
                self.mark_apoptosed(cell, reason)
                apoptosed.append((cell, reason))
        apoptosed.extend(self.enforce_niche_caps())
        return apoptosed

    def enforce_niche_caps(self) -> list[tuple[CellRecord, str]]:
        """Keep each organism's body lean: prune excess competitors per (organism_id, niche)
        so one organism's reproduction/speciation never amputates another organism's cells."""
        by_niche: dict[str, list[CellRecord]] = defaultdict(list)
        for cell in self.store.alive_cells():
            if cell.immortal or cell.kind != "differentiated":
                continue
            oid = cell.organism_id or "org_prime"
            by_niche[f"{oid}:{cell.niche_key()}"].append(cell)

        pruned: list[tuple[CellRecord, str]] = []
        for niche, members in by_niche.items():
            cap = self.niche_cap_for(members[0].tier)
            if len(members) <= cap:
                continue
            # Keep top `cap` fittest (preferring low metabolic rate & high efficiency)
            ranked = sorted(
                members,
                key=lambda c: (self.fitness_score(c), c.created_at),
                reverse=True,
            )
            for loser in ranked[cap:]:
                score = self.fitness_score(loser)
                reason = f"niche_competition_pruned(niche={niche},cap={cap},fitness={score})"
                self.mark_apoptosed(loser, reason)
                pruned.append((loser, reason))
        return pruned

    def select_mitosis_candidates(self, max_count: int = 1) -> list[CellRecord]:
        """Select lowest-energy, high-fitness cells eligible for zero-token mitotic reproduction."""
        alive = [
            c
            for c in self.store.alive_cells()
            if not c.immortal and c.kind == "differentiated"
        ]
        niche_counts: dict[str, int] = defaultdict(int)
        species_counts: dict[str, int] = defaultdict(int)
        for c in alive:
            oid = c.organism_id or "org_prime"
            niche_counts[f"{oid}:{c.niche_key()}"] += 1
            species_counts[f"{oid}:{c.tier}:{c.name}"] += 1

        eligible: list[CellRecord] = []
        for c in alive:
            oid = c.organism_id or "org_prime"
            cap = self.niche_cap_for(c.tier)
            if niche_counts[f"{oid}:{c.niche_key()}"] >= cap:
                continue
            if species_counts[f"{oid}:{c.tier}:{c.name}"] >= self.config.max_replicas_per_species:
                continue
            min_energy = self.config.mitosis_energy.get(c.tier, 11.0)
            if (
                c.invocations >= 2
                and c.error_count == 0
                and c.negative_feedback == 0
                and c.energy >= min_energy
            ):
                eligible.append(c)

        # Strictly prioritize lowest metabolic_rate & lowest spawn_tokens first!
        eligible.sort(
            key=lambda c: (
                c.metabolic_rate or self.compute_metabolic_rate(c),
                c.spawn_tokens,
                c.avg_exec_ms,
                -c.energy,
            )
        )
        return eligible[:max_count]

    def ecology_summary(self) -> dict[str, object]:
        alive = [
            c
            for c in self.store.alive_cells()
            if not c.immortal and c.kind == "differentiated"
        ]
        niches: dict[str, dict[str, object]] = {}
        for c in alive:
            nk = c.niche_key()
            entry = niches.setdefault(
                nk,
                {
                    "niche": nk,
                    "tier": c.tier,
                    "count": 0,
                    "cap": self.niche_cap_for(c.tier),
                    "avg_metabolic_rate": 0.0,
                    "members": [],
                },
            )
            entry["count"] = int(entry["count"]) + 1
            entry["members"].append(
                {
                    "cell_id": c.cell_id,
                    "name": c.name,
                    "energy": c.energy,
                    "metabolic_rate": c.metabolic_rate,
                    "spawn_tokens": c.spawn_tokens,
                    "fitness": self.fitness_score(c),
                }
            )
        for entry in niches.values():
            ms = entry["members"]
            entry["avg_metabolic_rate"] = round(
                sum(m["metabolic_rate"] for m in ms) / max(1, len(ms)), 4
            )
        return {
            "niche_caps": dict(self.config.niche_caps),
            "tier_basal_rates": {
                t: round(self.config.basal_decay * m, 4)
                for t, m in self.config.tier_basal_mult.items()
                if t != CellTier.SEED.value
            },
            "niches": sorted(niches.values(), key=lambda x: (str(x["tier"]), str(x["niche"]))),
        }

    def _check_apoptosis(self, cell: CellRecord) -> str | None:
        if cell.energy <= 0:
            return f"energy_depleted({cell.energy})"
        if (
            cell.invocations >= self.config.min_invocations_for_error_gc
            and cell.error_rate() > self.config.max_error_rate
        ):
            return f"high_error_rate({cell.error_count}/{cell.invocations})"
        return None

    def mark_apoptosed(self, cell: CellRecord, reason: str) -> CellRecord:
        cell.status = CellStatus.APOPTOSED.value
        cell.apoptosis_reason = reason
        self.store.save_cell(cell)
        self.store.record_lineage(
            op="apoptose",
            cell_id=cell.cell_id,
            parent_id=cell.parent_id,
            generation=cell.generation,
            rationale=reason,
            status="applied",
            details={"energy": cell.energy, "invocations": cell.invocations},
        )
        return cell
