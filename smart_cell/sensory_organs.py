from __future__ import annotations

import html as html_lib
import json
import math
import random
import re
import threading
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

# Polite per-domain minimum fetch interval (seconds) to prevent HTTP 429 / stampedes
DOMAIN_MIN_INTERVAL_S: dict[str, float] = {
    "api.coingecko.com": 55.0,
    "news.google.com": 25.0,
    "suggestqueries.google.com": 25.0,
    "api.github.com": 22.0,
    "export.arxiv.org": 30.0,
    "en.wikipedia.org": 16.0,
    "zh.wikipedia.org": 16.0,
    "hn.algolia.com": 18.0,
    "earthquake.usgs.gov": 30.0,
    "api.open-meteo.com": 45.0,
}
DEFAULT_DOMAIN_INTERVAL_S: float = 12.0

from .explorer import _SafeRedirectHandler, is_safe_public_url
from .runtime import CellRuntime
from .sensors import BaseSensor
from .types import CellStatus, OrganismRecord, Signal

USER_AGENT = "Zaowu-Genesis/1.0 (+https://github.com/smart-cell)"

# Latent sensory modalities that exist in the external world.
# CRITICAL PRINCIPLE: NONE of these are fed automatically!
# An organism MUST evolve the corresponding sensory organ to perceive that modality,
# discover its own live data sources, and iteratively optimize its organ's harvesting power.
SENSORY_MODALITIES: dict[str, dict[str, Any]] = {
    "optic_news_eye": {
        "modality": "optic_news_eye",
        "topic": "env.world.google_news",
        "name_zh": "👁️ 新闻光感视觉器",
        "name_en": "Optic News Eye",
        "preferred_clades": ("prime_generalist", "frontier_nomad", "ai_scholar"),
        "desc_zh": "感知公网实时新闻与科技头条流（Google News / 科技媒体 RSS 自主发现）",
        "seed_probes": [
            ("Hacker News 高热科技流", "hn_json", "https://hn.algolia.com/api/v1/search_by_date?tags=story&numericFilters=points%3E20&hitsPerPage=8"),
            ("Google News 中文科技", "rss", "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"),
            ("Google News 国际前沿", "rss", "https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"),
            ("Google News 科学频道", "rss", "https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"),
        ],
    },
    "semantic_search_antenna": {
        "modality": "semantic_search_antenna",
        "topic": "env.world.google_search",
        "name_zh": "📡 语义检索触须",
        "name_en": "Semantic Search Antenna",
        "preferred_clades": ("ai_scholar", "frontier_nomad", "neural_weaver"),
        "desc_zh": "根据自身好奇心主动调用 Google Suggest / HN / OpenAlex 检索公网前沿资讯",
        "seed_probes": [
            ("HN AI/Agent 前沿语义检索", "hn_json", "https://hn.algolia.com/api/v1/search_by_date?query=AI+LLM+agent&tags=story&numericFilters=points%3E15&hitsPerPage=8"),
            ("Google Suggest + News 动态检索", "google_search", "AI agent autonomous"),
            ("中文大模型动态检索", "google_search", "人工智能 大模型 突破"),
            ("数字生命演化动态检索", "google_search", "artificial life digital evolution"),
        ],
    },
    "knowledge_chemoreceptor": {
        "modality": "knowledge_chemoreceptor",
        "topic": "env.world.knowledge",
        "name_zh": "🧠 知识图谱化学感受器",
        "name_en": "Knowledge Chemoreceptor",
        "preferred_clades": ("ai_scholar", "neural_weaver", "prime_generalist"),
        "desc_zh": "嗅探全球学术论文与中英文维基百科实时知识修订流",
        "seed_probes": [
            ("Wikipedia EN 实时修订", "wiki_json", "https://en.wikipedia.org/w/api.php?action=query&list=recentchanges&rcnamespace=0&rcprop=title|ids|sizes|user|comment|timestamp&rclimit=8&format=json"),
            ("Wikipedia ZH 实时修订", "wiki_json", "https://zh.wikipedia.org/w/api.php?action=query&list=recentchanges&rcnamespace=0&rcprop=title|ids|sizes|user|comment|timestamp&rclimit=8&format=json"),
            ("ArXiv AI/Bio 实时论文", "atom", "https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:q-bio.NC&sortBy=submittedDate&sortOrder=descending&max_results=8"),
        ],
    },
    "code_lateral_line": {
        "modality": "code_lateral_line",
        "topic": "env.world.code",
        "name_zh": "🎧 开源代码侧线器官",
        "name_en": "Code Lateral Line",
        "preferred_clades": ("code_symbiote", "cyber_sentinel", "prime_generalist"),
        "desc_zh": "感知全球开源仓库提交、PR、发版与技术极客社区脉动",
        "seed_probes": [
            ("GitHub 高星前沿开源动态", "github_search", "https://api.github.com/search/repositories?q=stars:%3E200+topic:ai&sort=updated&order=desc&per_page=8"),
            ("GitHub 全球公开事件流", "github_events", "https://api.github.com/events?per_page=15"),
            ("Lobsters 极客技术流", "rss", "https://lobste.rs/rss"),
            ("GitHub 状态遥测", "http_json", "https://www.githubstatus.com/api/v2/status.json"),
        ],
    },
    "market_electroreceptor": {
        "modality": "market_electroreceptor",
        "topic": "env.world.market",
        "name_zh": "🧲 量化行情电感器官",
        "name_en": "Market Electroreceptor",
        "preferred_clades": ("frontier_nomad", "neural_weaver", "ai_scholar"),
        "desc_zh": "感受全球金融与加密市场实时数值价格脉冲与波动率异常",
        "seed_probes": [
            ("CoinGecko BTC/ETH/SOL 实时行情", "coingecko", "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true"),
            ("CoinGecko AI 赛道行情", "coingecko", "https://api.coingecko.com/api/v3/simple/price?ids=bittensor,near,render-token&vs_currencies=usd&include_24hr_change=true"),
        ],
    },
    "earth_statocyst": {
        "modality": "earth_statocyst",
        "topic": "env.world.earth",
        "name_zh": "🌊 地球震动与气象平衡囊",
        "name_en": "Earth Statocyst",
        "preferred_clades": ("cyber_sentinel", "code_symbiote", "frontier_nomad"),
        "desc_zh": "感知地球真实物理地震波与全球城市实时气象大气遥测",
        "seed_probes": [
            ("USGS 全球实时地震波", "usgs", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson"),
            ("Open-Meteo 全球大气遥测", "meteo", "https://api.open-meteo.com/v1/forecast?latitude=39.9,37.77,51.5&longitude=116.4,-122.4,-0.12&current=temperature_2m,wind_speed_10m,relative_humidity_2m"),
        ],
    },
}


class AutopoieticSensorySystem(BaseSensor):
    """Organism-owned sensory organ evolution, autonomous source discovery, and self-optimization.
    NO hardcoded unconditional feeding:
      - Only modalities for which at least one LIVING organism has evolved an active sensory organ are harvested!
      - Each organ discovers & validates its own data sources (with SSRF protection), prunes dead/low-yield
        sources, and self-optimizes its sensitivity & selectivity to extract higher-quality nutrition for its host.
      - If an organism dies or gets eaten, its sensory organs atrophy (unless absorbed via endosymbiosis!)."""

    sensor_id = "env:autopoietic:sensory"

    def __init__(
        self,
        runtime: CellRuntime,
        enabled: bool = True,
        timeout: float = 10.0,
        fetcher: Callable[[str], bytes] | None = None,
    ) -> None:
        self.runtime = runtime
        self.enabled = enabled
        self.timeout = timeout
        self._fetcher = fetcher or self._default_http_get
        self._seen: OrderedDict[str, None] = OrderedDict()
        self.emitted_total: int = 0
        self.last_batch_count: int = 0
        self.last_poll_ts: float = 0.0
        self._recent_headlines: list[dict[str, Any]] = []
        self._last_organ_evolve_ts: float = 0.0
        self._last_organ_opt_ts: float = 0.0
        self._cursor: int = 0
        self._domain_lock = threading.Lock()
        self._domain_last_fetch: dict[str, float] = {}
        self._rate_limit_skips: int = 0
        self._last_abiotic_pressure: float = 0.0

    def _check_domain_throttle(self, url: str) -> bool:
        """Per-domain polite rate-limiter. Returns True if allowed to fetch now, False if throttled."""
        if not url.startswith("http"):
            return True
        # Only throttle real network fetches; injected custom mock fetchers in unit tests run at full speed
        if self._fetcher != self._default_http_get:
            return True
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if not host:
            return True
        min_gap = DOMAIN_MIN_INTERVAL_S.get(host, DEFAULT_DOMAIN_INTERVAL_S)
        now = time.monotonic()
        with self._domain_lock:
            last = self._domain_last_fetch.get(host, 0.0)
            if (now - last) < min_gap:
                self._rate_limit_skips += 1
                return False
            self._domain_last_fetch[host] = now
            return True

    def compute_organism_sensory_bounds(
        self,
        organism_id: str,
        abiotic_pressure: float | None = None,
    ) -> dict[str, Any]:
        """Dynamic bio-energetic sensory bounds — NO static hardcoded cap!
        - Upper bound (ceiling): determined by organism's real energy reserve, cellular mass,
          and environmental abiotic capacity (CPU/RAM/GPU headroom).
        - Lower bound (floor): determined by organism's real information hunger & foraging demand.
        """
        ab_p = self._last_abiotic_pressure if abiotic_pressure is None else max(0.0, min(1.0, float(abiotic_pressure)))
        env_headroom = max(0.25, 1.0 - ab_p * 0.75)
        cells = [
            c for c in self.runtime.store.alive_cells()
            if (c.organism_id or "org_prime") == organism_id and c.kind == "differentiated"
        ]
        total_e = sum(c.energy for c in cells)
        avg_e = (total_e / len(cells)) if cells else 0.0
        avg_hunger = (
            sum(self.runtime.metabolism.cell_hunger(c) for c in cells) / len(cells)
            if cells
            else 0.8
        )
        # Upper bound: energy supply + environmental carrying capacity
        # Each sensory organ costs real ongoing metabolic maintenance, so low-energy hosts
        # or tight abiotic environments automatically contract their sensory ceiling!
        if avg_e < 4.5 or ab_p >= 0.85:
            upper = 1
        else:
            raw_afford = int(math.floor((total_e / 22.0) * env_headroom))
            upper = max(1, min(len(SENSORY_MODALITIES), raw_afford))
        # Lower bound: driven by information hunger demand
        lower = 1 if (avg_hunger >= 0.42 or len(cells) >= 3) else 0
        if lower > upper:
            lower = upper
        active_for_org = [
            o for o in self.runtime.store.list_sensory_organs(status="active")
            if o["organism_id"] == organism_id
        ]
        return {
            "organism_id": organism_id,
            "current": len(active_for_org),
            "lower_bound": lower,
            "upper_bound": upper,
            "total_energy": round(total_e, 2),
            "avg_energy": round(avg_e, 2),
            "avg_hunger": round(avg_hunger, 3),
            "abiotic_pressure": round(ab_p, 3),
            "env_headroom": round(env_headroom, 3),
            "can_expand": len(active_for_org) < upper and (avg_hunger >= 0.22 or len(active_for_org) < lower),
            "over_budget": len(active_for_org) > upper,
        }

    def compute_global_sensory_capacity(self, abiotic_pressure: float | None = None) -> dict[str, Any]:
        """Biosphere-wide dynamic sensory capacity based on alive organism energy & abiotic headroom."""
        ab_p = self._last_abiotic_pressure if abiotic_pressure is None else max(0.0, min(1.0, float(abiotic_pressure)))
        env_headroom = max(0.25, 1.0 - ab_p * 0.75)
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        alive_cells = [c for c in self.runtime.store.alive_cells() if c.kind == "differentiated"]
        total_energy = sum(c.energy for c in alive_cells)
        # Global ceiling scales dynamically with real biosphere energy & container hardware headroom
        energy_ceiling = max(4, int(math.floor((total_energy / 35.0) * env_headroom)))
        org_ceiling = max(4, int(round(max(4, len(alive_orgs) * 1.4) * env_headroom)))
        global_upper = max(len(SENSORY_MODALITIES), min(24, min(energy_ceiling, org_ceiling)))
        active_cnt = len(self.runtime.store.list_sensory_organs(status="active"))
        return {
            "active_count": active_cnt,
            "global_upper": global_upper,
            "total_colony_energy": round(total_energy, 2),
            "env_headroom": round(env_headroom, 3),
            "abiotic_pressure": round(ab_p, 3),
        }

    def _default_http_get(self, url: str) -> bytes:
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"blocked_url:{reason}")
        opener = urllib.request.build_opener(_SafeRedirectHandler())
        req = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, text/html, */*"},
        )
        with opener.open(req, timeout=self.timeout) as resp:
            return resp.read(512 * 1024)

    def _remember_seen(self, dedup_key: str) -> None:
        self._seen[dedup_key] = None
        while len(self._seen) > 5000:
            self._seen.popitem(last=False)

    def _is_new(self, organ_id: str, dedup_key: str) -> bool:
        # Exclusive One-Shot World Law: deduplicate GLOBALLY across ALL organs by resource identity!
        if dedup_key in self._seen:
            return False
        if self.runtime.store.has_seen_entry(self.sensor_id, dedup_key):
            self._remember_seen(dedup_key)
            return False
        if self.runtime.store.is_resource_consumed(dedup_key):
            self._remember_seen(dedup_key)
            return False
        self._remember_seen(dedup_key)
        self.runtime.store.mark_seen_entry(self.sensor_id, dedup_key)
        return True

    def sync_organ_liveness(self, abiotic_pressure: float | None = None) -> int:
        """Atrophy sensory organs when:
        1) Host organism went extinct;
        2) Organ is chronically broken & zero-yield (harvest == 0 and errors >= 8);
        3) Host's active organs exceed its dynamic bio-energetic ceiling (use-it-or-lose-it!)."""
        now = time.time()
        if abiotic_pressure is not None:
            self._last_abiotic_pressure = max(0.0, min(1.0, float(abiotic_pressure)))
        alive_ids = {o.organism_id for o in self.runtime.store.list_organisms(status="alive")}
        active = self.runtime.store.list_sensory_organs(status="active")
        atrophied = 0
        by_org: dict[str, list[dict[str, Any]]] = {}
        for org_rec in active:
            if org_rec["organism_id"] not in alive_ids:
                org_rec["status"] = "atrophied"
                org_rec["updated_at"] = now
                self.runtime.store.save_sensory_organ(org_rec)
                atrophied += 1
                continue
            # Chronic zero-yield failing organ naturally atrophies
            if int(org_rec.get("harvest_total", 0)) == 0 and int(org_rec.get("error_total", 0)) >= 8:
                org_rec["status"] = "atrophied"
                log = list(org_rec.get("optimization_log") or [])
                log.insert(0, {"ts": now, "note": "零产出且连续报错，感官器官自然退化萎缩以节约能耗"})
                org_rec["optimization_log"] = log[:12]
                org_rec["updated_at"] = now
                self.runtime.store.save_sensory_organ(org_rec)
                atrophied += 1
                continue
            by_org.setdefault(org_rec["organism_id"], []).append(org_rec)

        # Bio-energetic ceiling pruning per organism: drop lowest-yield organ when over energy/abiotic budget
        for oid, organs in by_org.items():
            bounds = self.compute_organism_sensory_bounds(oid)
            if len(organs) > bounds["upper_bound"]:
                organs.sort(
                    key=lambda o: (
                        float(o.get("harvest_total", 0)) / max(1.0, 1.0 + float(o.get("error_total", 0))),
                        int(o.get("organ_level", 1)),
                    )
                )
                excess = len(organs) - bounds["upper_bound"]
                for weak in organs[:excess]:
                    weak["status"] = "atrophied"
                    log = list(weak.get("optimization_log") or [])
                    log.insert(0, {"ts": now, "note": f"宿主能量/环境容量收紧(上限={bounds['upper_bound']})，低效感官退化萎缩"})
                    weak["optimization_log"] = log[:12]
                    weak["updated_at"] = now
                    self.runtime.store.save_sensory_organ(weak)
                    atrophied += 1
        return atrophied

    def evolve_sensory_organ(
        self,
        organism_id: str | None = None,
        modality: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """An organism autonomously evolves a NEW sensory organ to perceive a previously blind world modality."""
        now = time.time()
        if not force and (now - self._last_organ_evolve_ts) < 45.0:
            return {"ok": False, "skipped_reason": "sensory_evolution_cooldown"}
        self.sync_organ_liveness()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return {"ok": False, "skipped_reason": "no_alive_organisms"}

        active_organs = self.runtime.store.list_sensory_organs(status="active")
        covered_modalities = {o["modality"] for o in active_organs}
        by_org_mods: dict[str, set[str]] = {}
        for o in active_organs:
            by_org_mods.setdefault(o["organism_id"], set()).add(o["modality"])

        # Pick target modality: prioritize blind/uncovered modalities first so the biosphere expands its senses!
        chosen_mod = modality if (modality in SENSORY_MODALITIES) else None
        if chosen_mod is None:
            uncovered = [m for m in SENSORY_MODALITIES.keys() if m not in covered_modalities]
            if uncovered:
                chosen_mod = uncovered[0]
            else:
                # All modalities covered -> pick modality with fewest redundant organs
                counts = {m: sum(1 for o in active_organs if o["modality"] == m) for m in SENSORY_MODALITIES}
                chosen_mod = min(counts.keys(), key=lambda m: counts[m])

        spec = SENSORY_MODALITIES[chosen_mod]

        # Enforce dynamic bio-energetic global & per-organism bounds (unless explicitly forced or covering a blind modality)
        gcap = self.compute_global_sensory_capacity()
        is_blind_modality = chosen_mod not in covered_modalities
        if not force and not is_blind_modality and gcap["active_count"] >= gcap["global_upper"]:
            return {
                "ok": False,
                "skipped_reason": f"bio_energetic_sensory_ceiling_reached({gcap['active_count']}/{gcap['global_upper']})",
                "capacity": gcap,
            }

        # Pick host organism: must have energy/abiotic headroom AND information demand (or be covering a blind sense)
        host: OrganismRecord | None = None
        if organism_id:
            host = next((o for o in alive_orgs if o.organism_id == organism_id), None)
            if host is not None and not force:
                b = self.compute_organism_sensory_bounds(host.organism_id)
                if b["current"] >= b["upper_bound"]:
                    return {"ok": False, "skipped_reason": f"host_energy_ceiling_reached({b['current']}/{b['upper_bound']})", "bounds": b}
        else:
            eligible = [o for o in alive_orgs if chosen_mod not in by_org_mods.get(o.organism_id, set())]
            if not force:
                affordable = []
                for o in eligible:
                    b = self.compute_organism_sensory_bounds(o.organism_id)
                    if b["current"] < b["upper_bound"] and (is_blind_modality or b["can_expand"]):
                        affordable.append((o, b))
                if not affordable:
                    return {"ok": False, "skipped_reason": "no_organism_with_energy_headroom_and_hunger_demand"}
                pref = spec["preferred_clades"]
                affordable.sort(
                    key=lambda item: (
                        0 if str((item[0].traits or {}).get("base_clade") or item[0].species_code.split("__")[0]) in pref else 1,
                        -item[1]["avg_hunger"],  # hungrier organisms evolve senses first!
                        item[1]["current"],
                    )
                )
                host = affordable[0][0]
            else:
                if not eligible:
                    return {"ok": False, "skipped_reason": "all_organisms_already_have_modality"}
                pref = spec["preferred_clades"]
                eligible.sort(
                    key=lambda o: (
                        0 if str((o.traits or {}).get("base_clade") or o.species_code.split("__")[0]) in pref else 1,
                        len(by_org_mods.get(o.organism_id, set())),
                    )
                )
                host = eligible[0]
        if host is None:
            return {"ok": False, "error": "organism_not_found"}

        # Start primitive (Lv.1, low sensitivity 0.45) with just 1 initial self-probed seed source!
        # Additional sources are discovered later by the organ itself via discover_sources_for_organ()!
        seed_name, seed_kind, seed_target = spec["seed_probes"][0]
        organ_id = f"sense_{chosen_mod}_{uuid.uuid4().hex[:6]}"
        organ = {
            "organ_id": organ_id,
            "organism_id": host.organism_id,
            "modality": chosen_mod,
            "name_zh": spec["name_zh"],
            "name_en": spec["name_en"],
            "organ_level": 1,
            "sensitivity": 0.45,
            "selectivity": 0.35,
            "harvest_total": 0,
            "error_total": 0,
            "discovered_sources": [
                {
                    "name": seed_name,
                    "kind": seed_kind,
                    "target": seed_target,
                    "yield": 0,
                    "errors": 0,
                    "discovered_at": now,
                    "origin": "organ_genesis_probe",
                }
            ],
            "pruned_sources": [],
            "optimization_log": [
                {"ts": now, "note": f"自主分化出 Lv.1 {spec['name_zh']}，首次睁眼探测到 {seed_name}"}
            ],
            "status": "active",
            "created_at": now,
            "updated_at": now,
        }
        self.runtime.store.save_sensory_organ(organ)
        self._last_organ_evolve_ts = now

        msg = (
            f"感官器官自主进化：「{host.name}」受环境信息饥渴驱动，自主分化出全新感官器官"
            f"「{spec['name_zh']} (Lv.1)」，首次打通 `{spec['topic']}` 维度并自主探测到初始信源「{seed_name}」"
        )
        self.runtime.store.record_organism_event(
            kind="sensory_evolved",
            actor_org_id=host.organism_id,
            summary=msg,
            details={"organ_id": organ_id, "modality": chosen_mod, "topic": spec["topic"]},
            ts=now,
        )
        return {"ok": True, "kind": "sensory_evolved", "organ": organ, "summary": msg}

    def discover_sources_for_organ(
        self, organ_id: str | None = None, *, allow_network: bool = True
    ) -> dict[str, Any]:
        """An evolved sensory organ actively explores the web to discover NEW data sources of its own
        (via Google Suggest query expansion, HTML RSS/Atom <link> discovery, or modality probe expansion)."""
        now = time.time()
        self.sync_organ_liveness()
        active = self.runtime.store.list_sensory_organs(status="active")
        if not active:
            return {"ok": False, "skipped_reason": "no_evolved_sensory_organs"}
        organ = (
            next((o for o in active if o["organ_id"] == organ_id), None)
            if organ_id
            else min(active, key=lambda o: len(o.get("discovered_sources") or []))
        )
        if organ is None:
            return {"ok": False, "error": "organ_not_found"}

        spec = SENSORY_MODALITIES.get(organ["modality"])
        if spec is None:
            return {"ok": False, "error": "unknown_modality"}
        existing = list(organ.get("discovered_sources") or [])
        existing_targets = {s["target"] for s in existing}
        pruned_targets = {s["target"] for s in (organ.get("pruned_sources") or [])}
        new_found: list[dict[str, Any]] = []

        # 1) Try discovering an unprobed modality source first
        for s_name, s_kind, s_target in spec["seed_probes"]:
            if s_target not in existing_targets and s_target not in pruned_targets:
                new_found.append(
                    {
                        "name": s_name,
                        "kind": s_kind,
                        "target": s_target,
                        "yield": 0,
                        "errors": 0,
                        "discovered_at": now,
                        "origin": "autonomous_modality_scan",
                    }
                )
                break

        # 2) For search / news organs: dynamically discover a brand-new query via Google Suggest!
        if not new_found and allow_network and organ["modality"] in ("semantic_search_antenna", "optic_news_eye"):
            recent_sigs = self.runtime.store.recent_signals(limit=40)
            seed_kw = "AI agent architecture"
            for sig in recent_sigs:
                p = sig.get("payload") if isinstance(sig.get("payload"), dict) else {}
                words = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", str(p.get("title") or ""))
                if len(words) >= 2:
                    seed_kw = f"{words[0]} {words[1]}"
                    break
            try:
                sug_url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={urllib.parse.quote_plus(seed_kw)}"
                sug_raw = self._fetcher(sug_url)
                sug_data = json.loads(sug_raw.decode("utf-8", errors="replace"))
                if isinstance(sug_data, list) and len(sug_data) >= 2 and sug_data[1]:
                    q = str(sug_data[1][random.randrange(min(5, len(sug_data[1])))]).strip()[:64]
                    if q and q not in existing_targets:
                        if organ["modality"] == "optic_news_eye":
                            rss_u = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"
                            if rss_u not in existing_targets:
                                new_found.append(
                                    {
                                        "name": f"自发现 Google News: {q}",
                                        "kind": "rss",
                                        "target": rss_u,
                                        "yield": 0,
                                        "errors": 0,
                                        "discovered_at": now,
                                        "origin": "google_suggest_discovery",
                                    }
                                )
                        else:
                            new_found.append(
                                {
                                    "name": f"自发现好奇检索词: {q}",
                                    "kind": "google_search",
                                    "target": q,
                                    "yield": 0,
                                    "errors": 0,
                                    "discovered_at": now,
                                    "origin": "google_suggest_discovery",
                                }
                            )
            except Exception:
                pass

        if not new_found:
            return {"ok": False, "skipped_reason": "no_new_source_discovered_this_round", "organ_id": organ["organ_id"]}

        existing.extend(new_found)
        organ["discovered_sources"] = existing[-8:]
        log = list(organ.get("optimization_log") or [])
        log.insert(0, {"ts": now, "note": f"自主寻源发现新数据源：「{new_found[0]['name']}」"})
        organ["optimization_log"] = log[:12]
        organ["updated_at"] = now
        self.runtime.store.save_sensory_organ(organ)

        host = self.runtime.store.get_organism(organ["organism_id"])
        host_name = host.name if host else organ["organism_id"]
        msg = f"感官自主寻源：「{host_name}」的「{organ['name_zh']}」主动向外探测，自主发现并挂载新数据源「{new_found[0]['name']}」"
        self.runtime.store.record_organism_event(
            kind="sensory_source_discovered",
            actor_org_id=organ["organism_id"],
            summary=msg,
            details={"organ_id": organ["organ_id"], "source": new_found[0]},
            ts=now,
        )
        return {"ok": True, "kind": "sensory_source_discovered", "organ": organ, "discovered": new_found[0], "summary": msg}

    def optimize_sensory_organ(
        self, organ_id: str | None = None, force: bool = False
    ) -> dict[str, Any]:
        """Autonomously optimize an evolved sensory organ:
        - Prunes broken/zero-yield sources (errors >= 3);
        - Boosts sensitivity (higher harvest throughput) & selectivity (better novelty filtering);
        - Upgrades organ_level (Lv.1 -> Lv.2 -> Lv.3...) as cumulative real harvest grows."""
        now = time.time()
        if not force and (now - self._last_organ_opt_ts) < 55.0:
            return {"ok": False, "skipped_reason": "sensory_optimize_cooldown"}
        self.sync_organ_liveness()
        active = self.runtime.store.list_sensory_organs(status="active")
        if not active:
            return {"ok": False, "skipped_reason": "no_evolved_sensory_organs"}

        organ = (
            next((o for o in active if o["organ_id"] == organ_id), None)
            if organ_id
            else max(active, key=lambda o: (int(o.get("harvest_total", 0)) / max(1, int(o.get("organ_level", 1))), int(o.get("error_total", 0))))
        )
        if organ is None:
            return {"ok": False, "error": "organ_not_found"}

        sources = list(organ.get("discovered_sources") or [])
        pruned = list(organ.get("pruned_sources") or [])
        kept: list[dict[str, Any]] = []
        pruned_names: list[str] = []
        for s in sources:
            if int(s.get("errors", 0)) >= 3 and len(sources) > 1:
                pruned.append({**s, "pruned_at": now, "reason": "high_error_rate"})
                pruned_names.append(str(s.get("name", s.get("target", ""))))
            else:
                kept.append(s)

        old_lvl = int(organ.get("organ_level", 1))
        old_sens = float(organ.get("sensitivity", 0.45))
        old_sel = float(organ.get("selectivity", 0.35))

        new_sens = round(min(2.0, old_sens + 0.14), 2)
        new_sel = round(min(0.95, old_sel + 0.08), 2)
        # Level up whenever real harvest grows or optimization forced
        harvest = int(organ.get("harvest_total", 0))
        new_lvl = old_lvl + (1 if (force or harvest >= old_lvl * 6 or new_sens >= 0.45 + old_lvl * 0.25) else 0)

        organ["discovered_sources"] = kept
        organ["pruned_sources"] = pruned[-12:]
        organ["organ_level"] = new_lvl
        organ["sensitivity"] = new_sens
        organ["selectivity"] = new_sel
        organ["updated_at"] = now

        note = (
            f"感官器官自优化：灵敏度 {old_sens:.2f}→{new_sens:.2f}、选择性 {int(old_sel*100)}%→{int(new_sel*100)}%"
            + (f"、器官晋级 Lv.{old_lvl}→Lv.{new_lvl}" if new_lvl > old_lvl else "")
            + (f"、淘汰失效源 {','.join(pruned_names)}" if pruned_names else "")
        )
        log = list(organ.get("optimization_log") or [])
        log.insert(0, {"ts": now, "note": note})
        organ["optimization_log"] = log[:12]
        self.runtime.store.save_sensory_organ(organ)
        self._last_organ_opt_ts = now

        host = self.runtime.store.get_organism(organ["organism_id"])
        host_name = host.name if host else organ["organism_id"]
        msg = f"「{host_name}」优化了「{organ['name_zh']}」：{note}"
        self.runtime.store.record_organism_event(
            kind="sensory_optimized",
            actor_org_id=organ["organism_id"],
            summary=msg,
            details={"organ_id": organ["organ_id"], "level": new_lvl, "sensitivity": new_sens, "selectivity": new_sel},
            ts=now,
        )
        return {"ok": True, "kind": "sensory_optimized", "organ": organ, "summary": msg}

    def _harvest_source(
        self, organ: dict[str, Any], src: dict[str, Any], topic: str, max_items: int
    ) -> list[tuple[str, dict[str, Any]]]:
        kind = src.get("kind", "rss")
        target = str(src.get("target") or "")
        out: list[tuple[str, dict[str, Any]]] = []

        if kind == "rss":
            raw = self._fetcher(target)
            root = ET.fromstring(raw)
            for item in root.findall(".//item")[:max_items]:
                title = html_lib.unescape((item.findtext("title") or "").strip())
                link = (item.findtext("link") or "").strip()
                guid = (item.findtext("guid") or link or title).strip()
                src_el = item.find("source")
                pub = (src_el.text or "").strip() if src_el is not None and src_el.text else src.get("name", "RSS")
                if title:
                    out.append((f"rss:{guid[:80]}", {"title": f"[{pub}] {title}"[:185], "summary": title[:300], "url": link, "publisher": pub, "severity": "info"}))
        elif kind == "atom":
            raw = self._fetcher(target)
            root = ET.fromstring(raw)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            for entry in root.findall("a:entry", ns)[:max_items]:
                aid = (entry.findtext("a:id", "", ns) or "").strip()
                title = " ".join((entry.findtext("a:title", "", ns) or "").split())
                summ = " ".join((entry.findtext("a:summary", "", ns) or "").split())
                if aid and title:
                    out.append((f"atom:{aid}", {"title": f"[ArXiv] {title}"[:185], "summary": summ[:320], "url": aid, "severity": "info"}))
        elif kind == "hn_json":
            raw = self._fetcher(target)
            for h in (json.loads(raw.decode("utf-8", errors="replace")).get("hits") or []):
                if len(out) >= max_items:
                    break
                oid = str(h.get("objectID") or "")
                title = str(h.get("title") or "").strip()
                pts = int(h.get("points") or 0)
                # Filter out unvoted zero-traction 1-2 point spam submissions
                if pts < 15:
                    continue
                if oid and title:
                    out.append((f"hn:{oid}", {"title": f"[HN] {title}"[:185], "summary": f"热度 {pts} · 作者 {h.get('author','?')}", "url": h.get("url") or f"https://news.ycombinator.com/item?id={oid}", "severity": "info"}))
        elif kind == "google_search":
            q = target
            is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in q)
            hl, gl, ceid = ("zh-CN", "CN", "CN:zh-Hans") if is_zh else ("en-US", "US", "US:en")
            g_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl={hl}&gl={gl}&ceid={ceid}"
            raw = self._fetcher(g_url)
            root = ET.fromstring(raw)
            for item in root.findall(".//item")[:max_items]:
                title = html_lib.unescape((item.findtext("title") or "").strip())
                link = (item.findtext("link") or "").strip()
                guid = (item.findtext("guid") or link or title).strip()
                if title:
                    out.append((f"gs:{guid[:80]}", {"title": f"[自主Google搜:{q}] {title}"[:185], "summary": title[:300], "url": link, "query": q, "severity": "info"}))
        elif kind == "wiki_json":
            raw = self._fetcher(target)
            rc = (json.loads(raw.decode("utf-8", errors="replace")).get("query") or {}).get("recentchanges") or []
            lang = "zh" if "zh.wikipedia" in target else "en"
            for it in rc:
                if len(out) >= max_items:
                    break
                rcid = str(it.get("rcid") or it.get("revid") or "")
                title = str(it.get("title") or "").strip()
                user = str(it.get("user") or "")
                comment = str(it.get("comment") or "").strip()
                delta = int(it.get("newlen") or 0) - int(it.get("oldlen") or 0)
                low_c = comment.lower()
                # Filter out bot maintenance, tiny <200B tweaks, reverts, and low-relevance trivia
                if (
                    "bot" in user.lower()
                    or abs(delta) < 200
                    or any(k in low_c for k in ("reverted", "undraft", "onesource", "wp:", "typo", "/* */"))
                ):
                    continue
                rel_blob = f"{title} {comment}".lower()
                _TECH_SCI_HINTS = (
                    "ai", "llm", "model", "neural", "algorithm", "software", "computer", "quantum",
                    "chip", "gpu", "cpu", "linux", "python", "rust", "robot", "biotech", "genome",
                    "physics", "math", "crypto", "finance", "economy", "science", "space", "energy",
                    "security", "network", "database", "compiler", "cloud", "open source", "agent",
                    "人工", "智能", "模型", "算法", "芯片", "量子", "软件", "计算", "开源", "生物",
                    "物理", "数学", "科学", "金融", "经济", "安全", "架构", "系统", "网络", "航天",
                )
                _NOISE_HINTS = (
                    "election", "representatives", "parliament", "football", "basketball",
                    "baseball", "soccer", "municipality", "cemetery", "discography", "album",
                )
                is_relevant = any(h in rel_blob for h in _TECH_SCI_HINTS) and not any(
                    nh in rel_blob for nh in _NOISE_HINTS
                )
                if not is_relevant:
                    continue
                if rcid and title:
                    out.append((f"wiki:{lang}:{rcid}", {"title": f"[Wiki-{lang.upper()}] {title}"[:185], "summary": f"科技/科学词条实质扩充 ({delta:+d}B) · {comment[:140] or '正文内容更新'}", "severity": "info"}))
        elif kind == "github_search":
            raw = self._fetcher(target)
            items = (json.loads(raw.decode("utf-8", errors="replace")).get("items") or [])[:max_items]
            for it in items:
                full_name = str(it.get("full_name") or "").strip()
                desc = str(it.get("description") or "").strip()
                stars = int(it.get("stargazers_count") or 0)
                lang = str(it.get("language") or "Multi")
                if full_name and desc and stars >= 50:
                    pushed = str(it.get("pushed_at") or "")[:13]
                    out.append((
                        f"ghs:{full_name}:{pushed}",
                        {
                            "title": f"[GitHub 高星·{lang}] {full_name} (★{stars})"[:185],
                            "summary": desc[:280],
                            "url": str(it.get("html_url") or f"https://github.com/{full_name}"),
                            "severity": "info",
                        },
                    ))
        elif kind == "github_events":
            raw = self._fetcher(target)
            arr = json.loads(raw.decode("utf-8", errors="replace"))
            if isinstance(arr, list):
                for ev in arr:
                    if len(out) >= max_items:
                        break
                    eid = str(ev.get("id") or "")
                    repo = str((ev.get("repo") or {}).get("name") or "")
                    etype = str(ev.get("type") or "Event").replace("Event", "")
                    actor = str((ev.get("actor") or {}).get("login") or "")
                    # Filter bot spam and low-information Delete/Create/Watch/Fork events
                    if "[bot]" in actor.lower() or actor.lower().endswith("bot") or etype in ("Delete", "Create", "Watch", "Fork", "Member", "Gollum"):
                        continue
                    pay = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                    detail = ""
                    if etype == "Release":
                        rel = pay.get("release") or {}
                        detail = str(rel.get("name") or rel.get("tag_name") or "")[:140]
                    elif etype == "PullRequest":
                        detail = str((pay.get("pull_request") or {}).get("title") or "")[:140]
                    elif etype == "Issues":
                        detail = str((pay.get("issue") or {}).get("title") or "")[:140]
                    elif etype == "Push":
                        commits = pay.get("commits") or []
                        if commits and isinstance(commits[0], dict):
                            detail = str(commits[0].get("message") or "").splitlines()[0][:140]
                    if not detail:
                        continue
                    if eid and repo:
                        out.append((f"gh:{eid}", {"title": f"[GitHub {etype}] {repo}"[:185], "summary": f"{actor}: {detail}", "url": f"https://github.com/{repo}", "severity": "info"}))
        elif kind == "coingecko":
            raw = self._fetcher(target)
            data = json.loads(raw.decode("utf-8", errors="replace"))
            # Only emit genuine market volatility events (>=3.0% 24h) — silence routine calm price ticks!
            bucket_vol = int(time.time() // 600)
            for coin, info in list(data.items())[:max_items]:
                price = (info or {}).get("usd")
                chg = round(float((info or {}).get("usd_24h_change") or 0.0), 2)
                if price is not None and abs(chg) >= 3.0:
                    out.append((
                        f"cg:{coin}:{bucket_vol}",
                        {
                            "title": f"[行情异动] {coin.upper()} ${float(price):,.2f} ({chg:+.2f}%)",
                            "summary": f"显著波动 · 24h 涨跌幅 {chg:+.2f}% · 现价 ${float(price):,.2f}",
                            "price_usd": float(price),
                            "change_24h_pct": chg,
                            "severity": "high" if abs(chg) >= 6.0 else "medium",
                        },
                    ))
        elif kind == "usgs":
            raw = self._fetcher(target)
            for f in (json.loads(raw.decode("utf-8", errors="replace")).get("features") or []):
                if len(out) >= max_items:
                    break
                fid = str(f.get("id") or "")
                pr = f.get("properties") or {}
                if fid and pr.get("mag") is not None:
                    mag = round(float(pr["mag"]), 2)
                    # Filter insignificant micro-tremors (<M4.0) that carry zero human signal value
                    if mag < 4.0:
                        continue
                    out.append((f"usgs:{fid}", {"title": f"[地震平衡囊] M{mag} · {pr.get('place','')}"[:185], "summary": f"显著地震监测 · 震级 M{mag} · 地点 {pr.get('place','')}", "magnitude": mag, "severity": "high" if mag >= 5.0 else "medium"}))
        elif kind == "meteo":
            raw = self._fetcher(target)
            arr = json.loads(raw.decode("utf-8", errors="replace"))
            cities = ("北京", "旧金山", "伦敦")
            bucket = int(time.time() // 180)
            if isinstance(arr, list):
                for idx, it in enumerate(arr[:min(3, max_items)]):
                    cur = it.get("current") or {}
                    if cur.get("temperature_2m") is not None:
                        city = cities[idx]
                        out.append((f"meteo:{city}:{bucket}", {"title": f"[气象平衡囊] {city} {cur['temperature_2m']}°C · 湿{cur.get('relative_humidity_2m')}%", "summary": f"风速 {cur.get('wind_speed_10m')}km/h", "severity": "info"}))
        elif kind == "http_json":
            raw = self._fetcher(target)
            txt = raw.decode("utf-8", errors="replace")[:260]
            bucket = int(time.time() // 180)
            out.append((f"http:{target}:{bucket}", {"title": f"[{src.get('name','HTTP')}] 状态脉冲", "summary": txt, "url": target, "severity": "info"}))
        return out

    def poll(self) -> list[Signal]:
        """Harvest ONLY through sensory organs that living organisms have actually evolved!
        No living organism with that organ = zero harvested signals for that modality."""
        if not self.enabled:
            return []
        now = time.time()
        self.last_poll_ts = now
        self.sync_organ_liveness()
        active_organs = self.runtime.store.list_sensory_organs(status="active")

        # Bootstrap: if colony has ZERO sensory organs at all, let the fittest organism evolve its first primitive eye!
        if not active_organs:
            ev = self.evolve_sensory_organ(force=True)
            if ev.get("ok"):
                active_organs = self.runtime.store.list_sensory_organs(status="active")
        if not active_organs:
            return []

        self._cursor += 1
        emitted: list[Signal] = []

        def _work(organ: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, str, dict[str, Any]]], int, int]:
            spec = SENSORY_MODALITIES.get(organ["modality"])
            if not spec:
                return organ, [], 0, 0
            topic = spec["topic"]
            sources = list(organ.get("discovered_sources") or [])
            if not sources:
                return organ, [], 0, 0
            # Organ sensitivity directly determines how many items it can perceive per harvest!
            max_items = max(1, min(10, int(round(float(organ.get("sensitivity", 0.45)) * 4.5))))
            # Rotate through the organ's self-discovered sources; if the primary pick is
            # domain-throttled, fall through to the next non-throttled source so organs never starve!
            start_i = self._cursor % len(sources)
            src = None
            for off in range(len(sources)):
                cand = sources[(start_i + off) % len(sources)]
                probe_url = (
                    f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(str(cand.get('target') or ''))}"
                    if cand.get("kind") == "google_search"
                    else str(cand.get("target") or "")
                )
                if self._check_domain_throttle(probe_url):
                    src = cand
                    break
            if src is None:
                return organ, [], 0, 0
            got: list[tuple[str, str, dict[str, Any]]] = []
            errs = 0
            try:
                rows = self._harvest_source(organ, src, topic, max_items)
                src["yield"] = int(src.get("yield", 0)) + len(rows)
                src["errors"] = 0
                for dk, pay in rows:
                    pay["real_world"] = True
                    pay["resource_uid"] = pay.get("url") or dk
                    pay["harvested_by_org"] = organ["organism_id"]
                    pay["harvested_by_organ"] = organ["organ_id"]
                    pay["organ_level"] = organ["organ_level"]
                    got.append((dk, topic, pay))
            except Exception:
                src["errors"] = int(src.get("errors", 0)) + 1
                errs = 1
            organ["discovered_sources"] = sources
            return organ, got, len(got), errs

        # Fair round-robin organ ordering so the first organ never monopolizes shared domains
        rot = self._cursor % len(active_organs)
        ordered_organs = active_organs[rot:] + active_organs[:rot]
        with ThreadPoolExecutor(max_workers=min(6, len(ordered_organs))) as pool:
            futs = [pool.submit(_work, o) for o in ordered_organs]
            for fut in as_completed(futs):
                try:
                    organ, rows, _raw_cnt, errs = fut.result()
                except Exception:
                    continue
                new_cnt = 0
                for dk, topic, pay in rows:
                    if not self._is_new(organ["organ_id"], dk):
                        continue
                    emitted.append(
                        Signal(
                            topic=topic,
                            source=f"organ:{organ['modality']}:{organ['organism_id']}",
                            payload=pay,
                        )
                    )
                    new_cnt += 1
                    self._recent_headlines.insert(
                        0,
                        {
                            "organ_id": organ["organ_id"],
                            "organism_id": organ["organism_id"],
                            "modality": organ["modality"],
                            "topic": topic,
                            "title": str(pay.get("title") or "")[:120],
                            "ts": now,
                        },
                    )
                if new_cnt > 0 or errs > 0:
                    organ["harvest_total"] = int(organ.get("harvest_total", 0)) + new_cnt
                    organ["error_total"] = int(organ.get("error_total", 0)) + errs
                    organ["updated_at"] = now
                    self.runtime.store.save_sensory_organ(organ)
                # Direct metabolic reward to the host organism that harvested real nutrition!
                if new_cnt > 0:
                    host_cells = [
                        c
                        for c in self.runtime.store.alive_cells()
                        if (c.organism_id or "org_prime") == organ["organism_id"] and c.kind == "differentiated"
                    ]
                    if host_cells:
                        hungry = min(host_cells, key=lambda c: c.energy)
                        gain = round(min(1.2, new_cnt * 0.14 * float(organ.get("selectivity", 0.35)) * 2.0), 3)
                        if gain > 0:
                            self.runtime.metabolism.adjust(hungry, +gain, f"sensory_organ_harvest:{organ['modality']}")

        # Charge real bio-energetic sensory upkeep per host organism (makes sensory size self-regulating!)
        org_counts: dict[str, int] = {}
        for o in active_organs:
            org_counts[o["organism_id"]] = org_counts.get(o["organism_id"], 0) + 1
        all_alive_cells = self.runtime.store.alive_cells()
        for oid, ocnt in org_counts.items():
            hcells = [c for c in all_alive_cells if (c.organism_id or "org_prime") == oid and c.kind == "differentiated"]
            if hcells:
                self.runtime.metabolism.charge_sensory_maintenance(hcells, ocnt, self._last_abiotic_pressure)

        self._recent_headlines = self._recent_headlines[:24]
        self.last_batch_count = len(emitted)
        self.emitted_total += len(emitted)
        return emitted

    def status(self) -> dict[str, Any]:
        self.sync_organ_liveness()
        active = self.runtime.store.list_sensory_organs(status="active")
        atrophied = self.runtime.store.list_sensory_organs(status="atrophied")
        org_names = {o.organism_id: o.name for o in self.runtime.store.list_organisms()}
        by_mod: dict[str, list[dict[str, Any]]] = {}
        for o in active:
            o_view = {**o, "organism_name": org_names.get(o["organism_id"], o["organism_id"])}
            by_mod.setdefault(o["modality"], []).append(o_view)

        modalities_summary: list[dict[str, Any]] = []
        for mod, spec in SENSORY_MODALITIES.items():
            organs_here = by_mod.get(mod, [])
            modalities_summary.append(
                {
                    "modality": mod,
                    "topic": spec["topic"],
                    "name_zh": spec["name_zh"],
                    "name_en": spec["name_en"],
                    "desc_zh": spec["desc_zh"],
                    "perceived": len(organs_here) > 0,
                    "active_organs": organs_here,
                    "total_harvest": sum(int(x.get("harvest_total", 0)) for x in organs_here),
                    "total_sources": sum(len(x.get("discovered_sources") or []) for x in organs_here),
                }
            )
        return {
            "enabled": self.enabled,
            "emitted_total": self.emitted_total,
            "last_batch_count": self.last_batch_count,
            "last_poll_ts": self.last_poll_ts,
            "active_organ_count": len(active),
            "atrophied_organ_count": len(atrophied),
            "perceived_modalities": sum(1 for m in modalities_summary if m["perceived"]),
            "total_modalities": len(modalities_summary),
            "modalities": modalities_summary,
            "recent_headlines": self._recent_headlines[:12],
            "bio_capacity": self.compute_global_sensory_capacity(),
            "domain_throttle_skips": self._rate_limit_skips,
        }
