from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
import ipaddress
import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable

from .runtime import CellRuntime
from .types import Signal


# Developmental exploration ladder: as the unified organism ages (1 major upgrade = 1 human year),
# it unlocks progressively deeper, read-only, SSRF-guarded internet exploration capabilities.
EXPLORATION_STAGES: list[dict[str, Any]] = [
    {
        "level": 0,
        "code": "L0_embryo",
        "min_age": 0.0,
        "zh": "L0 · 胞内孕育",
        "en": "L0 · Embryo (Closed)",
        "max_req_per_hour": 0,
        "cooldown_s": 999999.0,
        "scope_zh": "仅感知容器内现有通道，禁止主动向外部互联网发起请求",
        "scope_en": "Internal sensory channels only; external internet probing locked",
        "actions": [],
    },
    {
        "level": 1,
        "code": "L1_near_field",
        "min_age": 1.0,
        "zh": "L1 · 近域外源接入",
        "en": "L1 · Near-Field Feeds",
        "max_req_per_hour": 8,
        "cooldown_s": 120.0,
        "scope_zh": "允许探测并接入预验证的公共 RSS/Atom 锚点源（最多 12 源）",
        "scope_en": "Probe & adopt curated public RSS/Atom frontier feeds",
        "actions": ["frontier_feed"],
    },
    {
        "level": 2,
        "code": "L2_open_search",
        "min_age": 6.0,
        "zh": "L2 · 开放互联网检索",
        "en": "L2 · Open Web Search",
        "max_req_per_hour": 16,
        "cooldown_s": 60.0,
        "scope_zh": "根据菌落兴趣自主检索公开知识接口（Hacker News / Wikipedia / ArXiv API）",
        "scope_en": "Autonomous topic search via HN Algolia, Wikipedia & ArXiv public APIs",
        "actions": ["frontier_feed", "open_search"],
    },
    {
        "level": 3,
        "code": "L3_deep_read",
        "min_age": 12.0,
        "zh": "L3 · 深链阅读与外源发现",
        "en": "L3 · Deep Read & Feed Discovery",
        "max_req_per_hour": 24,
        "cooldown_s": 45.0,
        "scope_zh": "顺着外部 URL 安全读取正文摘要，并自动发现站点的 RSS/Atom 订阅源接入菌落",
        "scope_en": "Follow public article URLs, extract summaries & auto-discover site RSS/Atom feeds",
        "actions": ["frontier_feed", "open_search", "deep_read"],
    },
    {
        "level": 4,
        "code": "L4_ecosystem_radar",
        "min_age": 18.0,
        "zh": "L4 · 跨站开源与学术全景",
        "en": "L4 · Cross-Platform Radar",
        "max_req_per_hour": 32,
        "cooldown_s": 35.0,
        "scope_zh": "联合探测 GitHub 公开仓库趋势与 OpenAlex 学术论文图谱，跨平台交叉印证",
        "scope_en": "Cross-probe GitHub public repositories & OpenAlex academic knowledge graph",
        "actions": ["frontier_feed", "open_search", "deep_read", "ecosystem_radar"],
    },
    {
        "level": 5,
        "code": "L5_autonomous_expedition",
        "min_age": 30.0,
        "zh": "L5 · 自主好奇心多步远征",
        "en": "L5 · Autonomous Expedition",
        "max_req_per_hour": 40,
        "cooldown_s": 30.0,
        "scope_zh": "基于长期记忆与认知空白自主拟定课题，串联搜索→深链阅读→跨站印证→自动扩源形成远征报告",
        "scope_en": "Multi-step curiosity expeditions: search -> deep read -> cross-verify -> feed discovery",
        "actions": ["frontier_feed", "open_search", "deep_read", "ecosystem_radar", "expedition"],
    },
]


CURIOSITY_SEED_TOPICS: list[str] = [
    "autonomous AI agents",
    "self-organizing neural systems",
    "LLM reasoning architecture",
    "Rust systems security",
    "distributed consensus",
    "synthetic biology computing",
    "open source GPU inference",
    "WebAssembly sandboxing",
    "cybersecurity zero-day defense",
    "mechanistic interpretability",
]


def stage_for_age(age_years: float, max_level_cap: int = 5) -> dict[str, Any]:
    age = max(0.0, float(age_years))
    cap = max(0, min(5, int(max_level_cap)))
    natural = EXPLORATION_STAGES[0]
    for st in EXPLORATION_STAGES:
        if age >= st["min_age"]:
            natural = st
    eff_level = min(natural["level"], cap)
    effective = EXPLORATION_STAGES[eff_level]
    next_stage = (
        EXPLORATION_STAGES[natural["level"] + 1]
        if natural["level"] + 1 < len(EXPLORATION_STAGES)
        else None
    )
    return {
        "age_years": round(age, 2),
        "natural_level": natural["level"],
        "effective_level": effective["level"],
        "max_level_cap": cap,
        "capped_by_guardrail": natural["level"] > cap,
        "stage": effective,
        "natural_stage": natural,
        "next_stage": next_stage,
        "years_to_next": round(max(0.0, next_stage["min_age"] - age), 2)
        if next_stage
        else 0.0,
    }


def is_safe_public_url(
    url: str,
    resolve_fn: Callable[[str], list[str]] | None = None,
) -> tuple[bool, str]:
    """Strict SSRF membrane: only allows public internet HTTP(S) destinations.
    Blocks localhost, private LANs, link-local / cloud metadata IPs, and non-HTTP schemes."""
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False, "invalid_url"
    if parsed.scheme not in ("http", "https"):
        return False, f"blocked_scheme:{parsed.scheme}"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "missing_host"
    if host in ("localhost", "host.docker.internal") or host.endswith(
        (".local", ".internal", ".localhost", ".lan", ".home")
    ):
        return False, f"blocked_private_host:{host}"

    # Direct IP literal check
    try:
        ip_obj = ipaddress.ip_address(host)
        if not ip_obj.is_global:
            return False, f"blocked_non_global_ip:{host}"
        return True, "ok"
    except ValueError:
        pass

    # DNS resolution check (prevents DNS rebinding / internal host aliases)
    try:
        if resolve_fn is not None:
            ips = resolve_fn(host)
        else:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            ips = sorted({info[4][0] for info in infos if info[4]})
    except OSError as exc:
        return False, f"dns_error:{exc}"

    if not ips:
        return False, "dns_empty"
    # Standard macOS/Linux TUN proxies (Clash/Mihomo/Surge) resolve public FQDNs to Fake-IP 198.18.0.0/15
    fake_ip_net = ipaddress.ip_network("198.18.0.0/15")
    has_public_dot = "." in host and not host.endswith(".")
    for ip_str in ips:
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"invalid_resolved_ip:{ip_str}"
        if ip_obj.is_global:
            continue
        if (
            has_public_dot
            and isinstance(ip_obj, ipaddress.IPv4Address)
            and ip_obj in fake_ip_net
        ):
            continue
        return False, f"blocked_resolved_non_global_ip:{ip_str}"
    return True, "ok"


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, reason = is_safe_public_url(newurl)
        if not ok:
            raise urllib.error.URLError(f"ssrf_blocked_redirect:{reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_safe_fetch(
    url: str, timeout_s: float = 6.0, max_bytes: int = 256 * 1024
) -> tuple[int, str, bytes]:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(f"ssrf_blocked:{reason}")
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "smart-cell-organism/0.3 (+https://local.smart-cell; read-only research)",
            "Accept": "application/json, application/atom+xml, application/rss+xml, text/html;q=0.9, */*;q=0.5",
        },
        method="GET",
    )
    with opener.open(req, timeout=timeout_s) as resp:
        status = int(getattr(resp, "status", 200))
        ctype = str(resp.headers.get("Content-Type", ""))
        data = resp.read(max_bytes)
        return status, ctype, data


def _strip_html(raw_html: str) -> tuple[str, str, str, list[str]]:
    """Extract title, meta description, readable text excerpt, and <link rel='alternate'> RSS/Atom feeds."""
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.I | re.S)
    title = html.unescape(re.sub(r"\s+", " ", title_m.group(1)).strip()) if title_m else ""

    desc = ""
    for m in re.finditer(r"<meta\s+[^>]+>", raw_html, flags=re.I):
        tag = m.group(0)
        if re.search(r'(?:name|property)=["\'](?:description|og:description)["\']', tag, flags=re.I):
            cm = re.search(r'content=["\']([^"\']+)["\']', tag, flags=re.I)
            if cm:
                desc = html.unescape(cm.group(1).strip())
                break

    feeds: list[str] = []
    for m in re.finditer(r"<link\s+[^>]+>", raw_html, flags=re.I):
        tag = m.group(0)
        if re.search(r'rel=["\'][^"\']*alternate[^"\']*["\']', tag, flags=re.I) and re.search(
            r'type=["\']application/(?:rss|atom)\+xml["\']', tag, flags=re.I
        ):
            hm = re.search(r'href=["\']([^"\']+)["\']', tag, flags=re.I)
            if hm:
                feeds.append(html.unescape(hm.group(1).strip()))

    cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(re.sub(r"\s+", " ", cleaned).strip())
    return title[:180], desc[:300], cleaned[:700], feeds


@dataclass
class ExplorationResult:
    ok: bool
    level: int
    stage_code: str
    action_type: str
    query: str
    target_url: str
    signals_emitted: int
    feeds_discovered: int
    summary: str
    skipped_reason: str | None = None
    details: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "level": self.level,
            "stage_code": self.stage_code,
            "action_type": self.action_type,
            "query": self.query,
            "target_url": self.target_url,
            "signals_emitted": self.signals_emitted,
            "feeds_discovered": self.feeds_discovered,
            "summary": self.summary,
            "skipped_reason": self.skipped_reason,
            "details": self.details or {},
        }


class OrganismExplorer:
    """Organism-level staged external internet exploration controller.

    Acts on behalf of the unified organism (NOT raw sandboxed cells):
    - Enforces developmental gating (L0..L5 by biological age & user max_level_cap),
    - Enforces read-only GET + strict public-IP SSRF membrane + hourly request budgets,
    - Injects real internet discoveries back into SignalBus as high-novelty nutrients.
    """

    def __init__(
        self,
        runtime: CellRuntime,
        enabled: bool = True,
        max_level_cap: int = 5,
        fetcher: Callable[[str], tuple[int, str, bytes]] | None = None,
    ) -> None:
        self.runtime = runtime
        self.enabled = bool(enabled)
        self.max_level_cap = max(0, min(5, int(max_level_cap)))
        self.fetcher = fetcher or _default_safe_fetch
        self._last_step_ts = 0.0
        self._query_cursor = 0
        self._action_cursor = 0

    def _emit_external_signal(self, topic: str, level: int, payload: dict[str, Any], dedup_key: str) -> bool:
        sensor_id = f"organism:explorer:L{level}"
        key = hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()[:24]
        if self.runtime.store.has_seen_entry(sensor_id, key):
            return False
        self.runtime.store.mark_seen_entry(sensor_id, key)
        sig = Signal(topic=topic, source=sensor_id, payload=payload)
        self.runtime.ingest_signal(sig)
        return True

    def derive_curiosity_query(self, custom_query: str = "") -> str:
        if custom_query and custom_query.strip():
            return custom_query.strip()[:80]
        # Pull emerging nouns/topics from real external/memory signals (skip synthetic stimulus noise)
        recent = self.runtime.store.recent_signals(limit=60)
        extracted: list[str] = []
        stop = {
            "the", "and", "for", "with", "from", "that", "this", "into", "over",
            "after", "about", "what", "how", "why", "new", "show", "ask",
            "high", "critical", "medium", "warn", "error", "info", "alert",
            "incident", "spike", "canary", "rollback", "service", "worker",
            "organism", "digested", "extinct", "thanatosis", "biosphere", "intel",
            "wiki", "github", "push", "pull", "issue", "create", "reverted",
            "undraft", "cell", "tissue", "organ", "prime", "signal", "digest",
        }
        for s in recent:
            src = str(s.get("source") or "")
            tp = str(s.get("topic") or "")
            # Only derive curiosity from real external web/news/research/host signals, never internal lifecycle events!
            if "stimulus" in src or not tp.startswith(("env.world.", "env.rss.", "env.host.", "env.internet.")):
                continue
            p = s.get("payload") if isinstance(s.get("payload"), dict) else {}
            title = str(p.get("title") or "")
            words = re.findall(r"[A-Za-z][A-Za-z0-9-]{3,}", title)
            clean = [w for w in words if w.lower() not in stop and not w.isupper()]
            if len(clean) >= 2:
                phrase = f"{clean[0]} {clean[1]}"
                if phrase not in extracted:
                    extracted.append(phrase)
            if len(extracted) >= 6:
                break
        pool = extracted + CURIOSITY_SEED_TOPICS
        q = pool[self._query_cursor % len(pool)]
        self._query_cursor += 1
        return q

    def _pick_unread_article_url(self) -> tuple[str, str] | None:
        recent = self.runtime.store.recent_signals(limit=120)
        for s in recent:
            p = s.get("payload") if isinstance(s.get("payload"), dict) else {}
            url = str(p.get("link") or p.get("url") or "").strip()
            if not url or not url.startswith(("http://", "https://")):
                continue
            # Skip raw API JSON/XML feeds when looking for readable web articles
            if url.endswith((".json", ".xml", ".rss")) or "api.github.com" in url or "en.wikipedia.org/w/api.php" in url:
                continue
            key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
            if self.runtime.store.has_seen_entry("organism:explorer:L3_url", key):
                continue
            return url, str(p.get("title") or "")[:120]
        return None

    # --- L2: Open Public Knowledge Search (Google News Search / Google-Web Search / HN / Wikipedia / ArXiv) ---
    def _run_l2_open_search(self, query: str, stage_code: str) -> ExplorationResult:
        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in query)
        hl, gl, ceid = ("zh-CN", "CN", "CN:zh-Hans") if is_zh else ("en-US", "US", "US:en")
        providers = [
            (
                "google_news",
                f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(query)}&hl={hl}&gl={gl}&ceid={ceid}",
            ),
            (
                "web_search",
                f"https://lite.duckduckgo.com/lite/?q={urllib.parse.quote_plus(query)}",
            ),
            (
                "hn_algolia",
                f"https://hn.algolia.com/api/v1/search_by_date?query={urllib.parse.quote_plus(query)}&tags=story&hitsPerPage=5",
            ),
            (
                "wikipedia",
                f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote_plus(query)}&srlimit=4&format=json",
            ),
            (
                "arxiv",
                f"https://export.arxiv.org/api/query?search_query=all:{urllib.parse.quote_plus(query)}&sortBy=submittedDate&sortOrder=descending&max_results=4",
            ),
        ]
        # Rotate provider deterministically, fall back to next if one errors
        start = self._action_cursor % len(providers)
        self._action_cursor += 1
        ordered = providers[start:] + providers[:start]
        last_err = ""
        for pname, url in ordered:
            try:
                status, _ct, raw = self.fetcher(url)
                if status >= 400:
                    last_err = f"{pname}:http_{status}"
                    continue
                emitted = 0
                titles: list[str] = []
                if pname == "google_news":
                    root = ET.fromstring(raw)
                    for item in root.findall(".//item")[:5]:
                        title = html.unescape((item.findtext("title") or "").strip())
                        link = (item.findtext("link") or "").strip()
                        src_el = item.find("source")
                        pub_name = (src_el.text or "").strip() if src_el is not None and src_el.text else "Google News"
                        if not title:
                            continue
                        payload = {
                            "provider": "google_news",
                            "query": query,
                            "title": title[:180],
                            "url": link,
                            "publisher": pub_name,
                            "summary": f"[Google News 自主检索: {query}] ({pub_name}) {title}",
                        }
                        if self._emit_external_signal("env.internet.discovery", 2, payload, f"gnews:{link or title}"):
                            emitted += 1
                            titles.append(title[:60])
                elif pname == "web_search":
                    body_txt = raw.decode("utf-8", errors="replace")
                    links = re.findall(r'<a[^>]+class="result-link"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', body_txt, re.I | re.S)
                    snips = re.findall(r'<td[^>]+class="result-snippet"[^>]*>(.*?)</td>', body_txt, re.I | re.S)
                    for idx_l, (href, raw_t) in enumerate(links[:5]):
                        title = html.unescape(re.sub(r"<[^>]+>", "", raw_t)).strip()
                        snip = html.unescape(re.sub(r"<[^>]+>", "", snips[idx_l])).strip() if idx_l < len(snips) else title
                        if not title:
                            continue
                        payload = {
                            "provider": "web_search",
                            "query": query,
                            "title": title[:180],
                            "url": href,
                            "summary": f"[公网搜索: {query}] {title}: {snip[:240]}",
                        }
                        if self._emit_external_signal("env.internet.discovery", 2, payload, f"web:{href or title}"):
                            emitted += 1
                            titles.append(title[:60])
                elif pname == "hn_algolia":
                    data = json.loads(raw.decode("utf-8", errors="replace"))
                    for hit in (data.get("hits") or [])[:5]:
                        title = str(hit.get("title") or "").strip()
                        link = str(hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID','')}")
                        if not title:
                            continue
                        payload = {
                            "provider": "hn_algolia",
                            "query": query,
                            "title": title[:180],
                            "url": link,
                            "points": int(hit.get("points") or 0),
                            "comments": int(hit.get("num_comments") or 0),
                            "summary": f"[HN 开放检索: {query}] {title} (points={hit.get('points',0)})",
                        }
                        if self._emit_external_signal("env.internet.discovery", 2, payload, f"hn:{hit.get('objectID') or title}"):
                            emitted += 1
                            titles.append(title[:60])
                elif pname == "wikipedia":
                    data = json.loads(raw.decode("utf-8", errors="replace"))
                    for item in (data.get("query", {}).get("search") or [])[:4]:
                        title = str(item.get("title") or "").strip()
                        snip = re.sub(r"<[^>]+>", "", str(item.get("snippet") or ""))
                        link = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
                        payload = {
                            "provider": "wikipedia",
                            "query": query,
                            "title": title[:180],
                            "url": link,
                            "summary": f"[Wikipedia 知识检索: {query}] {title}: {snip[:240]}",
                        }
                        if self._emit_external_signal("env.internet.discovery", 2, payload, f"wiki:{item.get('pageid') or title}"):
                            emitted += 1
                            titles.append(title[:60])
                else:  # arxiv atom
                    root = ET.fromstring(raw)
                    ns = {"a": "http://www.w3.org/2005/Atom"}
                    for entry in root.findall("a:entry", ns)[:4]:
                        title = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
                        summ = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()
                        link = (entry.findtext("a:id", "", ns) or "").strip()
                        if not title:
                            continue
                        payload = {
                            "provider": "arxiv",
                            "query": query,
                            "title": title[:180],
                            "url": link,
                            "summary": f"[ArXiv 论文检索: {query}] {summ[:280]}",
                        }
                        if self._emit_external_signal("env.internet.discovery", 2, payload, f"arxiv:{link or title}"):
                            emitted += 1
                            titles.append(title[:60])

                summary = f"L2 开放检索 ({pname})「{query}」捕获 {emitted} 条新发现" + (
                    f"：{titles[0]}" if titles else "（结果已去重）"
                )
                return ExplorationResult(
                    ok=True,
                    level=2,
                    stage_code=stage_code,
                    action_type="open_search",
                    query=query,
                    target_url=url,
                    signals_emitted=emitted,
                    feeds_discovered=0,
                    summary=summary,
                    details={"provider": pname, "titles": titles[:3]},
                )
            except Exception as exc:
                last_err = f"{pname}:{type(exc).__name__}:{exc}"
                continue

        return ExplorationResult(
            ok=False,
            level=2,
            stage_code=stage_code,
            action_type="open_search",
            query=query,
            target_url="",
            signals_emitted=0,
            feeds_discovered=0,
            summary=f"L2 开放检索失败: {last_err[:180]}",
        )

    # --- L3: Deep Link Reading & Automatic Site RSS/Atom Feed Discovery ---
    def _run_l3_deep_read(
        self,
        stage_code: str,
        add_source_fn: Callable[[str, str, str], dict[str, Any]] | None = None,
        max_total_sources: int = 24,
        explicit_url: str | None = None,
    ) -> ExplorationResult:
        if explicit_url:
            target_url, orig_title = explicit_url, ""
        else:
            picked = self._pick_unread_article_url()
            if not picked:
                return ExplorationResult(
                    ok=True,
                    level=3,
                    stage_code=stage_code,
                    action_type="deep_read",
                    query="",
                    target_url="",
                    signals_emitted=0,
                    feeds_discovered=0,
                    summary="暂无未读外部文章链接可供深链阅读",
                    skipped_reason="no_unread_url",
                )
            target_url, orig_title = picked

        key = hashlib.sha256(target_url.encode("utf-8")).hexdigest()[:24]
        self.runtime.store.mark_seen_entry("organism:explorer:L3_url", key)

        try:
            status, _ct, raw = self.fetcher(target_url)
            if status >= 400:
                return ExplorationResult(
                    ok=False,
                    level=3,
                    stage_code=stage_code,
                    action_type="deep_read",
                    query=orig_title,
                    target_url=target_url,
                    signals_emitted=0,
                    feeds_discovered=0,
                    summary=f"L3 深链阅读返回 HTTP {status}: {target_url[:90]}",
                )
            text = raw.decode("utf-8", errors="replace")
            page_title, desc, excerpt, raw_feeds = _strip_html(text)
            final_title = page_title or orig_title or urllib.parse.urlparse(target_url).netloc

            # Resolve & optionally adopt discovered RSS/Atom feeds on the target site
            resolved_feeds: list[str] = []
            adopted_feeds: list[str] = []
            existing_sources = self.runtime.store.list_sources()
            existing_targets = {s.target for s in existing_sources}
            for href in raw_feeds[:3]:
                abs_feed = urllib.parse.urljoin(target_url, href)
                if not abs_feed.startswith(("http://", "https://")):
                    continue
                resolved_feeds.append(abs_feed)
                if (
                    add_source_fn is not None
                    and abs_feed not in existing_targets
                    and len(existing_sources) + len(adopted_feeds) < max_total_sources
                ):
                    try:
                        host_name = urllib.parse.urlparse(abs_feed).netloc
                        add_source_fn("rss", f"外探发现: {host_name}", abs_feed)
                        adopted_feeds.append(abs_feed)
                        existing_targets.add(abs_feed)
                    except ValueError:
                        pass

            payload = {
                "title": final_title[:180],
                "url": target_url,
                "description": desc,
                "excerpt": excerpt,
                "discovered_feeds": resolved_feeds,
                "adopted_feeds": adopted_feeds,
                "summary": f"[L3 深链精读] {final_title}: {(desc or excerpt)[:280]}",
            }
            emitted = 1 if self._emit_external_signal("env.internet.article", 3, payload, f"art:{target_url}") else 0
            summary = f"L3 深链精读「{final_title[:50]}」提取 {len(excerpt)} 字符正文" + (
                f"，并自动发现并接入 {len(adopted_feeds)} 个新 RSS 源" if adopted_feeds else ""
            )
            return ExplorationResult(
                ok=True,
                level=3,
                stage_code=stage_code,
                action_type="deep_read",
                query=orig_title,
                target_url=target_url,
                signals_emitted=emitted,
                feeds_discovered=len(adopted_feeds),
                summary=summary,
                details={"title": final_title, "adopted_feeds": adopted_feeds, "discovered_feeds": resolved_feeds},
            )
        except Exception as exc:
            return ExplorationResult(
                ok=False,
                level=3,
                stage_code=stage_code,
                action_type="deep_read",
                query=orig_title,
                target_url=target_url,
                signals_emitted=0,
                feeds_discovered=0,
                summary=f"L3 深链阅读受阻: {type(exc).__name__}:{str(exc)[:140]}",
            )

    # --- L4: Cross-Platform Open-Source (GitHub) & Academic (OpenAlex) Radar ---
    def _run_l4_ecosystem_radar(self, query: str, stage_code: str) -> ExplorationResult:
        providers = [
            (
                "github_repos",
                f"https://api.github.com/search/repositories?q={urllib.parse.quote_plus(query)}&sort=updated&order=desc&per_page=4",
            ),
            (
                "openalex",
                f"https://api.openalex.org/works?search={urllib.parse.quote_plus(query)}&sort=publication_date:desc&per-page=4",
            ),
        ]
        start = self._action_cursor % len(providers)
        self._action_cursor += 1
        ordered = providers[start:] + providers[:start]
        last_err = ""

        for pname, url in ordered:
            try:
                status, _ct, raw = self.fetcher(url)
                if status >= 400:
                    last_err = f"{pname}:http_{status}"
                    continue
                data = json.loads(raw.decode("utf-8", errors="replace"))
                emitted = 0
                names: list[str] = []
                if pname == "github_repos":
                    for repo in (data.get("items") or [])[:4]:
                        full_name = str(repo.get("full_name") or "").strip()
                        if not full_name:
                            continue
                        stars = int(repo.get("stargazers_count") or 0)
                        lang = str(repo.get("language") or "unknown")
                        desc = str(repo.get("description") or "")[:240]
                        link = str(repo.get("html_url") or "")
                        payload = {
                            "provider": "github",
                            "query": query,
                            "title": f"{full_name} ({lang}, ★{stars})",
                            "url": link,
                            "stars": stars,
                            "language": lang,
                            "summary": f"[L4 GitHub 开源雷达: {query}] {full_name} (★{stars}, {lang}) — {desc}",
                        }
                        if self._emit_external_signal("env.internet.repo", 4, payload, f"gh:{full_name}"):
                            emitted += 1
                            names.append(full_name)
                else:  # OpenAlex academic graph
                    for work in (data.get("results") or [])[:4]:
                        title = str(work.get("display_name") or "").strip()
                        if not title:
                            continue
                        wid = str(work.get("id") or title)
                        yr = work.get("publication_year") or ""
                        cites = int(work.get("cited_by_count") or 0)
                        link = str(work.get("doi") or wid)
                        payload = {
                            "provider": "openalex",
                            "query": query,
                            "title": f"{title[:140]} ({yr})",
                            "url": link,
                            "citations": cites,
                            "summary": f"[L4 OpenAlex 学术图谱: {query}] {title} ({yr}, 引用={cites})",
                        }
                        if self._emit_external_signal("env.internet.research", 4, payload, f"oa:{wid}"):
                            emitted += 1
                            names.append(title[:50])

                summary = f"L4 跨站雷达 ({pname}) 围绕「{query}」捕获 {emitted} 条新动态" + (
                    f"：{names[0]}" if names else "（已去重）"
                )
                return ExplorationResult(
                    ok=True,
                    level=4,
                    stage_code=stage_code,
                    action_type="ecosystem_radar",
                    query=query,
                    target_url=url,
                    signals_emitted=emitted,
                    feeds_discovered=0,
                    summary=summary,
                    details={"provider": pname, "items": names[:4]},
                )
            except Exception as exc:
                last_err = f"{pname}:{type(exc).__name__}:{exc}"
                continue

        return ExplorationResult(
            ok=False,
            level=4,
            stage_code=stage_code,
            action_type="ecosystem_radar",
            query=query,
            target_url="",
            signals_emitted=0,
            feeds_discovered=0,
            summary=f"L4 跨站生态探测失败: {last_err[:180]}",
        )

    # --- L5: Autonomous Multi-Step Curiosity Expedition ---
    def _run_l5_expedition(
        self,
        query: str,
        stage_code: str,
        add_source_fn: Callable[[str, str, str], dict[str, Any]] | None = None,
    ) -> ExplorationResult:
        r_search = self._run_l2_open_search(query, stage_code)
        r_radar = self._run_l4_ecosystem_radar(query, stage_code)
        r_read = self._run_l3_deep_read(stage_code, add_source_fn=add_source_fn)
        total_emitted = r_search.signals_emitted + r_radar.signals_emitted + r_read.signals_emitted
        total_feeds = r_read.feeds_discovered
        steps_summary = [
            s for s in (r_search.summary, r_radar.summary, r_read.summary) if s
        ]
        dossier = {
            "topic": query,
            "title": f"L5 生命体自主远征报告: {query}",
            "summary": " | ".join(steps_summary)[:600],
            "steps_completed": sum(1 for r in (r_search, r_radar, r_read) if r.ok),
            "signals_collected": total_emitted,
            "feeds_discovered": total_feeds,
            "sub_results": [r_search.to_dict(), r_radar.to_dict(), r_read.to_dict()],
        }
        if self._emit_external_signal(
            "env.internet.expedition",
            5,
            dossier,
            f"exp:{query}:{int(time.time() // 300)}",
        ):
            total_emitted += 1
        return ExplorationResult(
            ok=(r_search.ok or r_radar.ok or r_read.ok),
            level=5,
            stage_code=stage_code,
            action_type="expedition",
            query=query,
            target_url=r_read.target_url or r_search.target_url,
            signals_emitted=total_emitted,
            feeds_discovered=total_feeds,
            summary=f"L5 自主远征「{query}」完成：共带回 {total_emitted} 条新信号，发现 {total_feeds} 个外源",
            details={"steps": steps_summary},
        )

    def step(
        self,
        age_years: float,
        action_hint: str = "auto",
        custom_query: str = "",
        add_source_fn: Callable[[str, str, str], dict[str, Any]] | None = None,
        foraging_discover_fn: Callable[[], dict[str, Any] | None] | None = None,
        force: bool = False,
    ) -> ExplorationResult:
        st_info = stage_for_age(age_years, self.max_level_cap)
        eff = st_info["stage"]
        eff_level = int(eff["level"])
        stage_code = str(eff["code"])

        if not self.enabled and not force:
            return ExplorationResult(
                ok=True,
                level=eff_level,
                stage_code=stage_code,
                action_type="idle",
                query="",
                target_url="",
                signals_emitted=0,
                feeds_discovered=0,
                summary="个体级外部探索已暂停",
                skipped_reason="explorer_disabled",
            )

        if eff_level == 0:
            return ExplorationResult(
                ok=True,
                level=0,
                stage_code=stage_code,
                action_type="locked",
                query="",
                target_url="",
                signals_emitted=0,
                feeds_discovered=0,
                summary="当前处于 L0 胚胎期（或上限护栏设为 L0），禁止主动向外部互联网探索",
                skipped_reason="stage_locked_L0",
            )

        now = time.time()
        stats = self.runtime.store.organism_exploration_stats()
        if not force:
            if stats["requests_last_hour"] >= eff["max_req_per_hour"]:
                return ExplorationResult(
                    ok=True,
                    level=eff_level,
                    stage_code=stage_code,
                    action_type="rate_limited",
                    query="",
                    target_url="",
                    signals_emitted=0,
                    feeds_discovered=0,
                    summary=f"已达当前阶段每小时外探上限 ({stats['requests_last_hour']}/{eff['max_req_per_hour']})",
                    skipped_reason="hourly_rate_limit",
                )
            if self._last_step_ts > 0 and (now - self._last_step_ts) < eff["cooldown_s"]:
                return ExplorationResult(
                    ok=True,
                    level=eff_level,
                    stage_code=stage_code,
                    action_type="cooldown",
                    query="",
                    target_url="",
                    signals_emitted=0,
                    feeds_discovered=0,
                    summary="外探冷却中",
                    skipped_reason="cooldown",
                )

        allowed = list(eff["actions"])
        chosen = (action_hint or "auto").strip().lower()
        if chosen == "auto" or chosen not in allowed:
            # Prefer highest unlocked internet actions, rotating smoothly across unlocked capabilities
            pool = [a for a in allowed if a != "frontier_feed"] or allowed
            chosen = pool[self._action_cursor % len(pool)]
            self._action_cursor += 1

        query = self.derive_curiosity_query(custom_query)
        if chosen == "frontier_feed":
            disc = foraging_discover_fn() if foraging_discover_fn is not None else None
            if disc:
                res = ExplorationResult(
                    ok=True,
                    level=1,
                    stage_code=stage_code,
                    action_type="frontier_feed",
                    query=disc.get("dimension", ""),
                    target_url=disc.get("target", ""),
                    signals_emitted=int(disc.get("initial_emitted", 0)),
                    feeds_discovered=1,
                    summary=f"L1 近域外源接入「{disc.get('name','')}」并采集 {disc.get('initial_emitted',0)} 条信号",
                    details=disc,
                )
            else:
                res = ExplorationResult(
                    ok=True,
                    level=1,
                    stage_code=stage_code,
                    action_type="frontier_feed",
                    query="",
                    target_url="",
                    signals_emitted=0,
                    feeds_discovered=0,
                    summary="L1 预置白名单近域外源已饱和",
                    skipped_reason="no_frontier_left",
                )
        elif chosen == "open_search":
            res = self._run_l2_open_search(query, stage_code)
        elif chosen == "deep_read":
            res = self._run_l3_deep_read(stage_code, add_source_fn=add_source_fn)
            # If no unread URL was available yet, gracefully fall back to L2 search so an expedition produces nutrients
            if res.skipped_reason == "no_unread_url" and "open_search" in allowed:
                res = self._run_l2_open_search(query, stage_code)
        elif chosen == "ecosystem_radar":
            res = self._run_l4_ecosystem_radar(query, stage_code)
        elif chosen == "expedition":
            res = self._run_l5_expedition(query, stage_code, add_source_fn=add_source_fn)
        else:
            res = self._run_l2_open_search(query, stage_code)

        self._last_step_ts = now
        if res.skipped_reason is None:
            self.runtime.store.record_organism_exploration(
                level=res.level,
                stage=res.stage_code,
                action_type=res.action_type,
                status="ok" if res.ok else "error",
                summary=res.summary,
                query=res.query,
                target_url=res.target_url,
                signals_emitted=res.signals_emitted,
                feeds_discovered=res.feeds_discovered,
                details=res.details,
            )
        return res

    def summary(self, age_years: float) -> dict[str, Any]:
        st = stage_for_age(age_years, self.max_level_cap)
        stats = self.runtime.store.organism_exploration_stats()
        recent = self.runtime.store.list_organism_explorations(limit=40)
        eff = st["stage"]
        cooldown_left = (
            round(max(0.0, eff["cooldown_s"] - (time.time() - self._last_step_ts)), 1)
            if self._last_step_ts > 0 and eff["level"] > 0
            else 0.0
        )
        return {
            "enabled": self.enabled,
            "age_years": st["age_years"],
            "natural_level": st["natural_level"],
            "effective_level": st["effective_level"],
            "max_level_cap": st["max_level_cap"],
            "capped_by_guardrail": st["capped_by_guardrail"],
            "current_stage": eff,
            "next_stage": st["next_stage"],
            "years_to_next": st["years_to_next"],
            "stages": EXPLORATION_STAGES,
            "stats": stats,
            "cooldown_left_s": cooldown_left,
            "recent": recent,
        }
