from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import fnmatch
import time
import urllib.error
import urllib.request
from typing import Any, Callable

from .runtime import CellRuntime, validate_tier_contract
from .types import CellRecord, CellStatus, CellTier


# Six cognitive dimensions spanning technical, scientific, systems, and real-time world knowledge.
COGNITIVE_DIMENSIONS: list[dict[str, Any]] = [
    {
        "id": "ai_frontier",
        "zh": "AI 与大模型前沿",
        "en": "AI & Frontier Models",
        "keywords": ["ai", "llm", "arxiv.org/rss/cs.ai", "cs.lg", "cs.cl", "huggingface", "simonwillison", "openai", "deepmind", "technologyreview", "research"],
    },
    {
        "id": "systems_sec",
        "zh": "系统架构与安全",
        "en": "Systems & Security",
        "keywords": ["cs.cr", "security", "cloudflare", "schneier", "dev.log", "sys.metrics", "webhook", "githubstatus"],
    },
    {
        "id": "science_bio",
        "zh": "生命科学与基础研究",
        "en": "Life Science & Research",
        "keywords": ["q-bio", "nature.com", "quantamagazine", "science", "bio"],
    },
    {
        "id": "oss_dev",
        "zh": "开源生态与工程工具",
        "en": "Open Source & DevTools",
        "keywords": ["rust-lang", "github.blog", "kubernetes", "lobste.rs", "dev.git", "inbox"],
    },
    {
        "id": "hardware_infra",
        "zh": "芯片算力与基础设施",
        "en": "Hardware & Infra",
        "keywords": ["phoronix", "lwn.net", "hardware", "kernel", "gpu", "chip"],
    },
    {
        "id": "world_realtime",
        "zh": "全球实时动态与突发",
        "en": "Realtime World & Signals",
        "keywords": ["wikipedia", "hnrss.org/frontpage", "hnrss.org/show", "hnrss.org/ask", "topstories", "bbci.co.uk"],
    },
]


# Uncharted real HTTP(S) frontier sources the organism can autonomously probe and adopt.
FRONTIER_ATLAS: list[dict[str, str]] = [
    {"dim": "science_bio", "kind": "rss", "name": "ArXiv q-bio 定量生物学", "target": "https://rss.arxiv.org/rss/q-bio"},
    {"dim": "science_bio", "kind": "rss", "name": "Nature 科学前沿头条", "target": "https://www.nature.com/nature.rss"},
    {"dim": "science_bio", "kind": "rss", "name": "Quanta Magazine 深度科学", "target": "https://www.quantamagazine.org/feed/"},
    {"dim": "systems_sec", "kind": "rss", "name": "ArXiv cs.CR 密码与安全", "target": "https://rss.arxiv.org/rss/cs.cr"},
    {"dim": "systems_sec", "kind": "rss", "name": "Cloudflare 架构与安全博客", "target": "https://blog.cloudflare.com/rss/"},
    {"dim": "systems_sec", "kind": "rss", "name": "Schneier 安全洞察", "target": "https://www.schneier.com/feed/atom/"},
    {"dim": "oss_dev", "kind": "rss", "name": "Rust 官方工程博客", "target": "https://blog.rust-lang.org/feed.xml"},
    {"dim": "oss_dev", "kind": "rss", "name": "GitHub 官方技术博客", "target": "https://github.blog/feed/"},
    {"dim": "oss_dev", "kind": "rss", "name": "Kubernetes 云原生博客", "target": "https://kubernetes.io/feed.xml"},
    {"dim": "hardware_infra", "kind": "rss", "name": "Phoronix 硬件与内核评测", "target": "https://www.phoronix.com/rss.php"},
    {"dim": "hardware_infra", "kind": "rss", "name": "LWN Linux 内核周报", "target": "https://lwn.net/headlines/rss"},
    {"dim": "ai_frontier", "kind": "rss", "name": "ArXiv cs.LG 机器学习论文", "target": "https://rss.arxiv.org/rss/cs.lg"},
    {"dim": "ai_frontier", "kind": "rss", "name": "ArXiv cs.CL 自然语言处理", "target": "https://rss.arxiv.org/rss/cs.cl"},
    {"dim": "ai_frontier", "kind": "rss", "name": "Google DeepMind 博客", "target": "https://deepmind.google/blog/rss.xml"},
    {"dim": "world_realtime", "kind": "rss", "name": "Hacker News Show 创意项目", "target": "https://hnrss.org/show"},
    {"dim": "world_realtime", "kind": "rss", "name": "BBC 全球科技动态", "target": "https://feeds.bbci.co.uk/news/technology/rss.xml"},
]


def classify_dimension(text: str) -> str:
    low = (text or "").lower()
    for dim in COGNITIVE_DIMENSIONS:
        if any(k in low for k in dim["keywords"]):
            return str(dim["id"])
    return "world_realtime"


def topic_cognitive_layer(topic: str) -> str:
    if topic.startswith("internal."):
        return "L4_meta"
    if topic.startswith("user."):
        return "L3_effector"
    if topic.startswith("tissue."):
        return "L2_tissue"
    if topic.startswith("cell."):
        return "L1_cell"
    return "L0_env"


def _topic_tier_compatible(tier: str, topic: str) -> bool:
    if topic == "cell.error":
        return False
    if tier == CellTier.CELL.value:
        return topic.startswith("env.")
    if tier == CellTier.TISSUE.value:
        return topic.startswith("cell.") or topic.startswith("internal.")
    if tier == CellTier.ORGAN.value:
        return topic.startswith("tissue.") or topic.startswith("internal.")
    return False


def _default_probe_url(url: str, timeout_s: float = 4.0) -> bool:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "smart-cell-forager/0.2 (+https://local.smart-cell)"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = getattr(resp, "status", 200)
            chunk = resp.read(512)
            return 200 <= status < 400 and len(chunk) > 20
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _cross_dim_tissue_code(topics: list[str]) -> tuple[str, list[dict[str, Any]]]:
    code = """def handle(signal, state=None):
    st = dict(state) if isinstance(state, dict) else {}
    p = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
    topic = str(signal.get("topic", "cell.unknown"))
    title = str(p.get("title") or p.get("summary") or p.get("message") or topic)[:140]
    sev = str(p.get("severity") or p.get("priority") or "medium").lower()
    seen_dims = dict(st.get("dims", {}))
    seen_dims[topic] = {"title": title, "severity": sev}
    if len(seen_dims) > 8:
        for k in list(seen_dims.keys())[:-8]:
            seen_dims.pop(k, None)
    st["dims"] = seen_dims
    st["count"] = int(st.get("count", 0)) + 1
    active_dims = sorted(seen_dims.keys())
    cross = len(active_dims) >= 2
    summary = (
        f"[跨维关联 {len(active_dims)} 通道] {title} | 共振维度: {', '.join(active_dims[:3])}"
        if cross
        else f"[多维感知积累] {title}"
    )
    return {
        "events": [
            {
                "topic": "tissue.cross.insight",
                "payload": {
                    "title": f"跨维认知洞察: {title[:64]}",
                    "summary": summary,
                    "severity": "high" if (cross and sev in ("high", "critical")) else sev,
                    "dimensions": active_dims,
                    "cross_correlated": cross,
                },
            }
        ],
        "state": st,
    }
"""
    t0 = topics[0] if topics else "cell.signal.a"
    t1 = topics[1] if len(topics) > 1 else t0
    smoke = [
        {
            "signal": {
                "topic": t0,
                "source": "forager_test",
                "payload": {"title": "Alpha signal", "severity": "medium"},
            },
            "expect_topics": ["tissue.cross.insight"],
        },
        {
            "signal": {
                "topic": t1,
                "source": "forager_test",
                "payload": {"title": "Beta signal", "severity": "high"},
            },
            "expect_topics": ["tissue.cross.insight"],
        },
    ]
    return code, smoke


def _meta_cognition_organ_code(topics: list[str]) -> tuple[str, list[dict[str, Any]]]:
    code = """def handle(signal, state=None):
    st = dict(state) if isinstance(state, dict) else {}
    p = signal.get("payload") if isinstance(signal.get("payload"), dict) else {}
    topic = str(signal.get("topic", "tissue.unknown"))
    title = str(p.get("title") or p.get("summary") or topic)[:120]
    summary = str(p.get("summary") or p.get("body") or title)[:400]
    sev = str(p.get("severity") or "info").lower()
    link = str(p.get("link") or p.get("url") or "").strip()
    hist = list(st.get("recent", []))
    hist.append({"topic": topic, "title": title[:80], "sev": sev})
    if len(hist) > 12:
        hist = hist[-12:]
    st["recent"] = hist
    st["pulses"] = int(st.get("pulses", 0)) + 1
    uniq_topics = sorted({h["topic"] for h in hist})
    events = [
        {
            "topic": "internal.cognition.pulse",
            "payload": {
                "title": f"跨域内观脉动 #{st['pulses']}",
                "summary": f"已整合 {len(uniq_topics)} 个组织维度: {', '.join(uniq_topics[:4])} | 最新: {title}",
                "active_tissues": uniq_topics,
                "pulse": st["pulses"],
            },
        }
    ]
    if len(uniq_topics) >= 2 or sev in ("high", "critical"):
        events.append(
            {
                "topic": "user.digest",
                "payload": {
                    "title": f"跨域认知简报 ({len(uniq_topics)}维): {title[:60]}",
                    "body": f"{summary}\\n\\n[内观记忆已追踪 {len(uniq_topics)} 个组织通道: {', '.join(uniq_topics[:5])}]",
                    "severity": sev if sev in ("info", "low", "medium", "high", "critical") else "info",
                    "url": link,
                },
            }
        )
    return {"events": events, "state": st}
"""
    t0 = topics[0] if topics else "tissue.cross.insight"
    smoke = [
        {
            "signal": {
                "topic": t0,
                "source": "forager_test",
                "payload": {"title": "Cross-domain spike", "summary": "Anomaly correlated across streams", "severity": "high"},
            },
            "expect_topics": ["internal.cognition.pulse", "user.digest"],
        }
    ]
    return code, smoke


@dataclass
class ForagingStepResult:
    actions: list[dict[str, Any]]
    colony_drive: float
    hungry_cells: int
    skipped_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "actions": self.actions,
            "colony_drive": self.colony_drive,
            "hungry_cells": self.hungry_cells,
            "skipped_reason": self.skipped_reason,
        }


class ForagingEngine:
    """Intrinsic information-foraging & cognitive-dimensional chemotaxis engine.

    Cells treat novel signals/data as metabolic nutrients. When a cell's niche runs dry
    or its hunger/curiosity drive rises, it actively:
      1. Migrates horizontally across compatible data dimensions (niche_migrate),
      2. Ascends vertically into higher cross-domain / meta-cognitive dimensions (cognitive_ascent),
      3. Autonomously probes uncharted external cognitive dimensions and adopts live feeds (source_discover).
    """

    def __init__(
        self,
        runtime: CellRuntime,
        enabled: bool = True,
        discover_cooldown_s: float = 120.0,
        max_total_sources: int = 20,
        probe_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self.runtime = runtime
        self.enabled = bool(enabled)
        self.discover_cooldown_s = max(5.0, float(discover_cooldown_s))
        self.max_total_sources = max(4, int(max_total_sources))
        self.probe_fn = probe_fn or _default_probe_url
        self._last_discover_ts = 0.0
        self._last_migrate_by_cell: dict[str, float] = {}
        self._failed_targets: dict[str, float] = {}

    def compute_nutrient_field(self, window_s: float = 1200.0) -> list[dict[str, Any]]:
        now = time.time()
        signals = self.runtime.store.recent_signals_since(now - window_s, limit=600)
        alive = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal
        ]

        by_topic: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for sig in signals:
            topic = str(sig.get("topic") or "")
            if not topic or topic == "cell.error":
                continue
            by_topic[topic].append(sig)

        # Ensure every currently subscribed topic is visible in the field (even if 0 signals = depleted)
        for c in alive:
            for pat in c.subscribes:
                if "*" not in pat and pat not in by_topic:
                    by_topic.setdefault(pat, [])

        field: list[dict[str, Any]] = []
        for topic, rows in by_topic.items():
            cnt = len(rows)
            unhandled = sum(1 for r in rows if not r.get("handled_by"))
            fps = set()
            for r in rows:
                p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
                core = str(
                    p.get("title")
                    or p.get("summary")
                    or p.get("message")
                    or p.get("filename")
                    or p.get("status")
                    or p
                )[:80]
                fps.add(core)
            unique_ratio = round(len(fps) / cnt, 3) if cnt > 0 else 0.0
            residents = [
                c
                for c in alive
                if any(fnmatch.fnmatchcase(topic, pat) for pat in c.subscribes)
            ]
            res_n = len(residents)
            # Nutrient density reflects both signal richness and novelty/entropy
            raw_density = min(100.0, cnt * (0.4 + 0.6 * unique_ratio) * 6.5)
            density = round(raw_density, 1)
            gradient = round(density / max(1, res_n) + (unhandled * 4.5), 1)
            if density >= 22.0 and (res_n == 0 or gradient >= 25.0):
                zone = "hotspot"
            elif cnt == 0 or density < 8.0:
                zone = "depleted"
            else:
                zone = "balanced"
            field.append(
                {
                    "topic": topic,
                    "layer": topic_cognitive_layer(topic),
                    "dimension": classify_dimension(topic),
                    "signal_count": cnt,
                    "unique_ratio": unique_ratio,
                    "unhandled_count": unhandled,
                    "resident_cells": res_n,
                    "resident_names": [c.name for c in residents[:4]],
                    "nutrient_density": density,
                    "nutrient_gradient": gradient,
                    "zone": zone,
                }
            )

        field.sort(
            key=lambda x: (
                {"hotspot": 0, "balanced": 1, "depleted": 2}.get(x["zone"], 3),
                -x["nutrient_gradient"],
                -x["signal_count"],
                x["topic"],
            )
        )
        return field

    def compute_dimension_coverage(self) -> list[dict[str, Any]]:
        sources = self.runtime.store.list_sources()
        enabled_targets = {s.target for s in sources if s.enabled}
        all_targets = {s.target for s in sources}
        recent = self.runtime.store.recent_signals_since(time.time() - 1800.0, limit=500)

        dim_sources: dict[str, list[str]] = defaultdict(list)
        for s in sources:
            if not s.enabled:
                continue
            dim_id = classify_dimension(f"{s.name} {s.target}")
            dim_sources[dim_id].append(s.name)

        dim_signals: dict[str, int] = defaultdict(int)
        for sig in recent:
            p = sig.get("payload") if isinstance(sig.get("payload"), dict) else {}
            text = f"{sig.get('topic','')} {sig.get('source','')} {p.get('feed','')} {p.get('title','')}"
            dim_signals[classify_dimension(text)] += 1

        out: list[dict[str, Any]] = []
        for dim in COGNITIVE_DIMENSIONS:
            did = dim["id"]
            frontier_candidates = [
                f for f in FRONTIER_ATLAS if f["dim"] == did and f["target"] not in all_targets
            ]
            active_names = dim_sources.get(did, [])
            sig_cnt = dim_signals.get(did, 0)
            if active_names and sig_cnt > 0:
                status = "thriving"
            elif active_names or sig_cnt > 0:
                status = "charted"
            else:
                status = "uncharted"
            out.append(
                {
                    "id": did,
                    "zh": dim["zh"],
                    "en": dim["en"],
                    "active_sources": len(active_names),
                    "source_names": active_names[:4],
                    "recent_signals": sig_cnt,
                    "frontier_remaining": len(frontier_candidates),
                    "status": status,
                }
            )
        return out

    def colony_drive(
        self,
        field: list[dict[str, Any]] | None = None,
        coverage: list[dict[str, Any]] | None = None,
    ) -> tuple[float, list[dict[str, Any]]]:
        alive = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal
        ]
        hungry_list: list[dict[str, Any]] = []
        hunters_scores: list[float] = []
        for c in alive:
            h = self.runtime.metabolism.cell_hunger(c)
            hunters_scores.append(h)
            if h >= 0.28 or c.energy <= self.runtime.metabolism.config.foraging_energy_threshold:
                hungry_list.append(
                    {
                        "cell_id": c.cell_id,
                        "name": c.name,
                        "tier": c.tier,
                        "energy": c.energy,
                        "hunger": h,
                        "subscribes": c.subscribes,
                    }
                )
        hungry_list.sort(key=lambda x: (-x["hunger"], x["energy"]))
        avg_hunger = (
            sum(hunters_scores) / len(hunters_scores) if hunters_scores else 0.5
        )
        cov = coverage if coverage is not None else self.compute_dimension_coverage()
        uncharted_ratio = (
            sum(1 for d in cov if d["status"] == "uncharted") / max(1, len(cov))
        )
        fld = field if field is not None else self.compute_nutrient_field()
        hotspot_boost = 0.25 if any(f["zone"] == "hotspot" for f in fld) else 0.0
        drive = round(min(1.0, avg_hunger * 0.5 + uncharted_ratio * 0.4 + hotspot_boost), 3)
        return drive, hungry_list

    def summary(self) -> dict[str, Any]:
        field = self.compute_nutrient_field()
        coverage = self.compute_dimension_coverage()
        drive, hungry_list = self.colony_drive(field=field, coverage=coverage)
        stats = self.runtime.store.foraging_nutrient_stats(window_s=300.0)
        events = self.runtime.store.list_foraging_events(limit=60)
        charted_dims = sum(1 for d in coverage if d["status"] != "uncharted")
        return {
            "enabled": self.enabled,
            "colony_drive": drive,
            "hungry_count": len(hungry_list),
            "hungry_cells": hungry_list[:10],
            "charted_dimensions": charted_dims,
            "total_dimensions": len(coverage),
            "dimensions": coverage,
            "nutrient_field": field[:24],
            "stats": stats,
            "events": events,
            "max_total_sources": self.max_total_sources,
            "discover_cooldown_s": self.discover_cooldown_s,
            "next_discover_in_s": round(
                max(0.0, self.discover_cooldown_s - (time.time() - self._last_discover_ts)),
                1,
            )
            if self._last_discover_ts > 0
            else 0.0,
        }

    # --- Active Foraging Primitives ---
    def _attempt_niche_migration(
        self,
        field: list[dict[str, Any]],
        drive: float,
        force: bool = False,
    ) -> dict[str, Any] | None:
        now = time.time()
        alive = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal
        ]
        if not alive or not field:
            return None

        field_by_topic = {f["topic"]: f for f in field}
        # Rank candidates by hunger + current topic poverty
        scored_candidates: list[tuple[float, CellRecord]] = []
        for c in alive:
            last_m = self._last_migrate_by_cell.get(c.cell_id, 0.0)
            if not force and (now - last_m) < 45.0:
                continue
            hunger = self.runtime.metabolism.cell_hunger(c)
            cur_densities = [
                field_by_topic[t]["nutrient_density"]
                for t in c.subscribes
                if t in field_by_topic
            ]
            cur_best = max(cur_densities, default=0.0)
            if not force and hunger < 0.25 and cur_best >= 18.0:
                continue
            urgency = hunger + (0.35 if cur_best < 8.0 else 0.0)
            scored_candidates.append((urgency, c))

        scored_candidates.sort(key=lambda item: (-item[0], item[1].energy))

        for urgency, cell in scored_candidates:
            # Find richest compatible topic not already subscribed by this cell
            compatible = [
                f
                for f in field
                if _topic_tier_compatible(cell.tier, f["topic"])
                and not any(fnmatch.fnmatchcase(f["topic"], pat) for pat in cell.subscribes)
                and f["signal_count"] > 0
            ]
            if not compatible:
                continue
            compatible.sort(
                key=lambda f: (-f["nutrient_gradient"], -f["nutrient_density"], f["resident_cells"])
            )
            target = compatible[0]
            cur_densities = [
                (t, field_by_topic.get(t, {}).get("nutrient_density", 0.0))
                for t in cell.subscribes
            ]
            cur_max = max((d for _, d in cur_densities), default=0.0)
            if not force and target["nutrient_density"] <= cur_max * 1.15 and target["unhandled_count"] == 0:
                continue

            # Build migrated receptor set: drop completely dry topic if at max breadth (3), else expand
            new_subs = list(cell.subscribes)
            dropped: list[str] = []
            if len(new_subs) >= 3:
                cur_densities.sort(key=lambda x: x[1])
                drop_topic = cur_densities[0][0]
                new_subs = [t for t in new_subs if t != drop_topic]
                dropped.append(drop_topic)
            elif len(new_subs) >= 1 and all(d == 0.0 for _, d in cur_densities):
                # Current niche is completely dry: shift cleanly to the nutrient hotspot
                dropped = list(new_subs)
                new_subs = []
            new_subs.append(target["topic"])

            ok_tier, _ = validate_tier_contract(cell.tier, new_subs, cell.emits)
            if not ok_tier:
                continue

            mode_zh = "迁离贫瘠域" if dropped else "扩展认知触角"
            rationale = (
                f"[信息趋化·{mode_zh}] 细胞饥饿度 {urgency:.2f}，感知到 {target['topic']} "
                f"存在高信息营养梯度 (密度={target['nutrient_density']}, 梯度={target['nutrient_gradient']})，"
                f"主动将受体从 {','.join(cell.subscribes)} 迁移至 {','.join(new_subs)}"
            )
            ok, _err = self.runtime.rewire_cell(
                cell.cell_id,
                new_subs,
                cell.emits,
                rationale=rationale,
                lineage_op="forage_migrate",
                lineage_extra={
                    "from_topics": list(cell.subscribes),
                    "to_topics": new_subs,
                    "target_topic": target["topic"],
                    "nutrient_gradient": target["nutrient_gradient"],
                },
            )
            if not ok:
                continue
            self._last_migrate_by_cell[cell.cell_id] = now
            from_dim = ",".join(cell.subscribes)
            to_dim = ",".join(new_subs)
            self.runtime.store.record_foraging_event(
                kind="niche_migrate",
                cell_id=cell.cell_id,
                cell_name=cell.name,
                tier=cell.tier,
                from_dim=from_dim,
                to_dim=to_dim,
                nutrient_gain=round(target["nutrient_gradient"] / 100.0, 3),
                drive_score=round(max(drive, urgency), 3),
                rationale=rationale,
                details={
                    "target_topic": target["topic"],
                    "dropped": dropped,
                    "target_density": target["nutrient_density"],
                },
            )
            return {
                "kind": "niche_migrate",
                "cell_id": cell.cell_id,
                "cell_name": cell.name,
                "tier": cell.tier,
                "from_dim": from_dim,
                "to_dim": to_dim,
                "rationale": rationale,
            }
        return None

    def _attempt_cognitive_ascent(
        self,
        field: list[dict[str, Any]],
        drive: float,
        max_alive_cells: int = 28,
        force: bool = False,
    ) -> dict[str, Any] | None:
        alive = [
            c
            for c in self.runtime.store.alive_cells()
            if c.kind == "differentiated" and not c.immortal
        ]
        if len(alive) >= max_alive_cells:
            return None

        # Path A: Multi-dimensional L1 -> L2 cross-domain tissue ascent
        cell_topics = [
            f["topic"]
            for f in field
            if f["topic"].startswith("cell.") and f["signal_count"] > 0
        ]
        has_cross_tissue = any(
            c.tier == CellTier.TISSUE.value and len(c.subscribes) >= 2 for c in alive
        )
        if len(cell_topics) >= 2 and not has_cross_tissue:
            pair = cell_topics[:2]
            code, smoke = _cross_dim_tissue_code(pair)
            rationale = (
                f"[跨维认知跃迁 L1→L2] 菌落感知到 {pair[0]} 与 {pair[1]} 两条独立原子信息流，"
                f"由探索内驱力自主合成带持久化记忆的跨域协同组织"
            )
            ok, rec = self.runtime.mount_differentiated_cell(
                name="cross_dim_correlator_tissue",
                role="跨维度聚合多条单细胞特征流，在持久化记忆中发现跨域关联模式",
                subscribes=pair,
                emits=["tissue.cross.insight"],
                code=code,
                smoke_tests=smoke,
                rationale=rationale,
                parent_id="forager",
                generation=1,
                tier=CellTier.TISSUE.value,
                members=[c.name for c in alive if c.tier == CellTier.CELL.value][:3],
                lineage_op="differentiate",
                lineage_extra={"foraging_ascent": "L1->L2"},
            )
            if ok and isinstance(rec, CellRecord):
                from_dim = "+".join(pair)
                to_dim = "L2:tissue.cross.insight"
                self.runtime.store.record_foraging_event(
                    kind="cognitive_ascent",
                    cell_id=rec.cell_id,
                    cell_name=rec.name,
                    tier=rec.tier,
                    from_dim=from_dim,
                    to_dim=to_dim,
                    nutrient_gain=1.0,
                    drive_score=drive,
                    rationale=rationale,
                    details={"pair": pair},
                )
                return {
                    "kind": "cognitive_ascent",
                    "cell_id": rec.cell_id,
                    "cell_name": rec.name,
                    "tier": rec.tier,
                    "from_dim": from_dim,
                    "to_dim": to_dim,
                    "rationale": rationale,
                }

        # Path B: Meta-cognitive L2 -> L3/L4 internal.* self-observation ascent
        tissue_topics = [
            f["topic"]
            for f in field
            if f["topic"].startswith("tissue.") and f["signal_count"] > 0
        ]
        if not tissue_topics:
            tissue_topics = sorted(
                {
                    e
                    for c in alive
                    if c.tier == CellTier.TISSUE.value
                    for e in c.emits
                    if e.startswith("tissue.")
                }
            )
        has_meta_organ = any(
            c.tier == CellTier.ORGAN.value
            and any(t.startswith("internal.") for t in (*c.subscribes, *c.emits))
            for c in alive
        )
        if len(tissue_topics) >= 2 and not has_meta_organ:
            chosen = tissue_topics[:3]
            code, smoke = _meta_cognition_organ_code(chosen)
            rationale = (
                f"[高维内观跃迁 L2→L3/L4] 整合 {','.join(chosen)} 多组织信号，"
                f"自主演化出带内部回环 (internal.cognition.pulse) 的跨域内观中枢器官"
            )
            ok, rec = self.runtime.mount_differentiated_cell(
                name="meta_cognition_hub_organ",
                role="跨域整合多组织输出，沉淀内观记忆脉动并向人类输出高维综合简报",
                subscribes=chosen,
                emits=["internal.cognition.pulse", "user.digest"],
                code=code,
                smoke_tests=smoke,
                rationale=rationale,
                parent_id="forager",
                generation=1,
                tier=CellTier.ORGAN.value,
                members=[c.name for c in alive if c.tier == CellTier.TISSUE.value][:3],
                lineage_op="differentiate",
                lineage_extra={"foraging_ascent": "L2->L4_meta"},
            )
            if ok and isinstance(rec, CellRecord):
                from_dim = "+".join(chosen)
                to_dim = "L4:internal.cognition.pulse"
                self.runtime.store.record_foraging_event(
                    kind="cognitive_ascent",
                    cell_id=rec.cell_id,
                    cell_name=rec.name,
                    tier=rec.tier,
                    from_dim=from_dim,
                    to_dim=to_dim,
                    nutrient_gain=1.25,
                    drive_score=drive,
                    rationale=rationale,
                    details={"tissues": chosen},
                )
                return {
                    "kind": "cognitive_ascent",
                    "cell_id": rec.cell_id,
                    "cell_name": rec.name,
                    "tier": rec.tier,
                    "from_dim": from_dim,
                    "to_dim": to_dim,
                    "rationale": rationale,
                }

        # Path C: Connect an existing L2 tissue to internal.cognition.pulse so feedback closes into a true cognitive loop
        has_internal_pulse = any(
            "internal.cognition.pulse" in c.emits for c in alive
        )
        if has_internal_pulse:
            unwired_tissues = [
                c
                for c in alive
                if c.tier == CellTier.TISSUE.value
                and "internal.cognition.pulse" not in c.subscribes
                and len(c.subscribes) < 3
            ]
            if unwired_tissues and (force or drive >= 0.25):
                tcell = unwired_tissues[0]
                new_subs = list(tcell.subscribes) + ["internal.cognition.pulse"]
                rationale = (
                    f"[内观闭环跃迁] 组织 {tcell.name} 主动接入 internal.cognition.pulse，"
                    f"开始感知全局内观脉动以调节跨维认知"
                )
                ok, _ = self.runtime.rewire_cell(
                    tcell.cell_id,
                    new_subs,
                    tcell.emits,
                    rationale=rationale,
                    lineage_op="forage_migrate",
                    lineage_extra={"foraging_ascent": "L2+internal_loop"},
                )
                if ok:
                    self.runtime.store.record_foraging_event(
                        kind="cognitive_ascent",
                        cell_id=tcell.cell_id,
                        cell_name=tcell.name,
                        tier=tcell.tier,
                        from_dim=",".join(tcell.subscribes),
                        to_dim=",".join(new_subs),
                        nutrient_gain=1.1,
                        drive_score=drive,
                        rationale=rationale,
                    )
                    return {
                        "kind": "cognitive_ascent",
                        "cell_id": tcell.cell_id,
                        "cell_name": tcell.name,
                        "tier": tcell.tier,
                        "from_dim": ",".join(tcell.subscribes),
                        "to_dim": ",".join(new_subs),
                        "rationale": rationale,
                    }
        return None

    def _attempt_source_discovery(
        self,
        coverage: list[dict[str, Any]],
        drive: float,
        add_source_fn: Callable[[str, str, str], dict[str, Any]] | None,
        force: bool = False,
    ) -> dict[str, Any] | None:
        if add_source_fn is None:
            return None
        now = time.time()
        existing = self.runtime.store.list_sources()
        if len(existing) >= self.max_total_sources:
            return None
        if not force and self._last_discover_ts > 0 and (now - self._last_discover_ts) < self.discover_cooldown_s:
            return None
        if not force and drive < 0.28:
            return None

        existing_targets = {s.target for s in existing}
        # Prioritize completely uncharted cognitive dimensions first, then lowest source count
        ranked_dims = sorted(
            coverage,
            key=lambda d: (
                0 if d["status"] == "uncharted" else 1,
                d["active_sources"],
                d["recent_signals"],
            ),
        )
        dim_labels = {d["id"]: d["zh"] for d in COGNITIVE_DIMENSIONS}

        for dim in ranked_dims:
            did = dim["id"]
            candidates = [
                f
                for f in FRONTIER_ATLAS
                if f["dim"] == did
                and f["target"] not in existing_targets
                and (now - self._failed_targets.get(f["target"], 0.0)) > 600.0
            ]
            for cand in candidates:
                if not self.probe_fn(cand["target"]):
                    self._failed_targets[cand["target"]] = now
                    continue
                try:
                    added = add_source_fn(cand["kind"], cand["name"], cand["target"])
                except ValueError:
                    existing_targets.add(cand["target"])
                    continue
                self._last_discover_ts = now
                dim_zh = dim_labels.get(did, did)
                rationale = (
                    f"[外源主动觅食] 检测到「{dim_zh}」认知维度处于"
                    f"{'未探索空白' if dim['status'] == 'uncharted' else '低密度区'} (内驱力={drive:.2f})，"
                    f"自主探测并接入真实外部源「{cand['name']}」摄取新信息营养"
                )
                self.runtime.store.record_foraging_event(
                    kind="source_discover",
                    cell_id="colony_forager",
                    cell_name=cand["name"],
                    tier="env",
                    from_dim=f"frontier:{did}",
                    to_dim=f"{cand['kind']}:{cand['name']}",
                    nutrient_gain=float(added.get("initial_emitted", 0)) * 0.28,
                    drive_score=drive,
                    rationale=rationale,
                    details={
                        "dimension": did,
                        "dimension_zh": dim_zh,
                        "source_id": added.get("source_id"),
                        "target": cand["target"],
                        "initial_emitted": added.get("initial_emitted", 0),
                    },
                )
                return {
                    "kind": "source_discover",
                    "dimension": did,
                    "name": cand["name"],
                    "target": cand["target"],
                    "initial_emitted": added.get("initial_emitted", 0),
                    "rationale": rationale,
                }
        return None

    def step(
        self,
        mode: str = "auto",
        add_source_fn: Callable[[str, str, str], dict[str, Any]] | None = None,
        max_alive_cells: int = 28,
        force: bool = False,
    ) -> ForagingStepResult:
        field = self.compute_nutrient_field()
        coverage = self.compute_dimension_coverage()
        drive, hungry_list = self.colony_drive(field=field, coverage=coverage)

        if not self.enabled and not force:
            return ForagingStepResult(
                actions=[],
                colony_drive=drive,
                hungry_cells=len(hungry_list),
                skipped_reason="foraging_disabled",
            )

        actions: list[dict[str, Any]] = []
        norm_mode = (mode or "auto").strip().lower()

        if norm_mode in ("auto", "migrate"):
            m = self._attempt_niche_migration(field, drive, force=(force or norm_mode == "migrate"))
            if m:
                actions.append(m)

        if norm_mode in ("auto", "ascent"):
            a = self._attempt_cognitive_ascent(
                field, drive, max_alive_cells=max_alive_cells, force=(force or norm_mode == "ascent")
            )
            if a:
                actions.append(a)

        if norm_mode in ("auto", "discover"):
            # In auto mode, discover a new external frontier source when drive is elevated or uncharted dims remain
            if force or norm_mode == "discover" or not actions:
                d = self._attempt_source_discovery(
                    coverage, drive, add_source_fn=add_source_fn, force=(force or norm_mode == "discover")
                )
                if d:
                    actions.append(d)

        return ForagingStepResult(
            actions=actions,
            colony_drive=drive,
            hungry_cells=len(hungry_list),
        )
