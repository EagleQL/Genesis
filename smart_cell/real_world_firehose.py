from __future__ import annotations

import html as html_lib
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .sensors import BaseSensor
from .store import StateStore
from .types import Signal

USER_AGENT = "Zaowu-Genesis/1.0 (+https://github.com/smart-cell)"


class RealWorldFirehoseSensor(BaseSensor):
    """High-volume, multi-modal, 100% real-world public internet firehose sensor.
    Polls 6 genuinely distinct global data streams concurrently (zero API keys, zero synthetic fakes):
      1) env.world.tech      — Hacker News live stories & discussions (Algolia real-time API)
      2) env.world.science   — ArXiv live cs.AI / cs.LG / q-bio.NC papers (Atom API)
      3) env.world.knowledge — Wikipedia EN + ZH live human edit streams (exploded per edit)
      4) env.world.code      — GitHub live public push / PR / release / issue events
      5) env.world.market    — Real-time crypto/market numerical price & 24h volatility ticks
      6) env.world.earth     — USGS live global earthquakes + Open-Meteo planetary weather
    Deduplicated via SQLite seen_entries so organisms ingest continuous fresh real-world entropy."""

    sensor_id = "env:world:firehose"

    def __init__(
        self,
        store: StateStore | None = None,
        enabled: bool = True,
        timeout: float = 10.0,
        per_stream_cap: int = 8,
    ) -> None:
        self.store = store
        self.enabled = enabled
        self.timeout = timeout
        self.per_stream_cap = max(2, min(20, int(per_stream_cap)))
        self._seen: OrderedDict[str, None] = OrderedDict()
        self.emitted_total: int = 0
        self.last_poll_ts: float = 0.0
        self.last_batch_count: int = 0
        self._last_market_ts: float = 0.0
        self._last_earth_ts: float = 0.0
        self._last_arxiv_ts: float = 0.0
        self._last_github_ts: float = 0.0
        self._last_gnews_ts: float = 0.0
        self._last_gsearch_ts: float = 0.0
        self._search_cursor: int = 0
        self._gsearch_seeds: tuple[str, ...] = (
            "AI agent autonomous",
            "artificial life digital evolution",
            "LLM reasoning breakthrough",
            "open source AI robotics",
            "人工智能 大模型 智能体",
            "量子计算 芯片 突破",
            "synthetic biology neuroscience",
            "cybersecurity zero day cloud",
        )
        self.stream_stats: dict[str, dict[str, Any]] = {
            "google_news": {"topic": "env.world.google_news", "name_zh": "Google News 全球实时新闻", "emitted": 0, "ok": True, "last_title": ""},
            "google_search": {"topic": "env.world.google_search", "name_zh": "生物自主 Google 检索流", "emitted": 0, "ok": True, "last_title": ""},
            "tech": {"topic": "env.world.tech", "name_zh": "全球科技实时流 (HN)", "emitted": 0, "ok": True, "last_title": ""},
            "science": {"topic": "env.world.science", "name_zh": "前沿科学论文流 (ArXiv)", "emitted": 0, "ok": True, "last_title": ""},
            "knowledge": {"topic": "env.world.knowledge", "name_zh": "人类百科实时编辑流 (Wiki EN/ZH)", "emitted": 0, "ok": True, "last_title": ""},
            "code": {"topic": "env.world.code", "name_zh": "全球开源代码事件流 (GitHub)", "emitted": 0, "ok": True, "last_title": ""},
            "market": {"topic": "env.world.market", "name_zh": "全球金融数值波动流 (Market)", "emitted": 0, "ok": True, "last_title": ""},
            "earth": {"topic": "env.world.earth", "name_zh": "地球地震与气象遥测 (USGS/Meteo)", "emitted": 0, "ok": True, "last_title": ""},
        }
        self._recent_headlines: list[dict[str, Any]] = []

    def _http_get(self, url: str) -> bytes:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, */*"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read(512 * 1024)

    def _is_new(self, dedup_key: str) -> bool:
        if dedup_key in self._seen:
            return False
        if self.store is not None and self.store.has_seen_entry(self.sensor_id, dedup_key):
            self._seen[dedup_key] = None
            while len(self._seen) > 4000:
                self._seen.popitem(last=False)
            return False
        self._seen[dedup_key] = None
        while len(self._seen) > 4000:
            self._seen.popitem(last=False)
        if self.store is not None:
            self.store.mark_seen_entry(self.sensor_id, dedup_key)
        return True

    @staticmethod
    def _parse_google_news_rss(raw: bytes, topic: str, stream: str, query_tag: str = "") -> list[tuple[str, str, dict[str, Any]]]:
        root = ET.fromstring(raw)
        out: list[tuple[str, str, dict[str, Any]]] = []
        for item in root.findall(".//item")[:10]:
            title = html_lib.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            guid = (item.findtext("guid") or link or title).strip()
            pub = (item.findtext("pubDate") or "").strip()
            src_el = item.find("source")
            pub_name = (src_el.text or "").strip() if src_el is not None and src_el.text else "Google News"
            if not title:
                continue
            prefix = f"[Google搜:{query_tag}] " if query_tag else f"[Google News·{pub_name}] "
            out.append(
                (
                    f"gn:{stream}:{guid[:80]}",
                    topic,
                    {
                        "stream": stream,
                        "real_world": True,
                        "publisher": pub_name,
                        "query": query_tag,
                        "title": f"{prefix}{title}"[:190],
                        "summary": f"{pub_name} · {pub} · {title}"[:320],
                        "url": link,
                        "published": pub,
                        "severity": "info",
                    },
                )
            )
        return out

    def _fetch_google_news(self) -> list[tuple[str, str, dict[str, Any]]]:
        """Fetch real-time Google News headlines (Chinese Tech + World + English AI/Science)."""
        feeds = [
            "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
            "https://news.google.com/rss/headlines/section/topic/SCIENCE?hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
            "https://news.google.com/rss/headlines/section/topic/WORLD?hl=zh-CN&gl=CN&ceid=CN:zh-Hans",
            "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en",
        ]
        # Rotate 1 feed per poll for snappy reliable completion across Tech/Science/World/EN
        idx = self._search_cursor % len(feeds)
        raw = self._http_get(feeds[idx])
        return self._parse_google_news_rss(raw, "env.world.google_news", "google_news")[: self.per_stream_cap]

    def _fetch_autonomous_google_search(self) -> list[tuple[str, str, dict[str, Any]]]:
        """Organisms autonomously derive a curiosity query, expand it via Google Suggest,
        and search Google News Search + DuckDuckGo Lite Web Search for real results."""
        seed = self._gsearch_seeds[self._search_cursor % len(self._gsearch_seeds)]
        self._search_cursor += 1
        query = seed
        # 1) Query expansion via real Google Suggest API!
        try:
            sug_url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={urllib.parse.quote_plus(seed)}"
            sug_raw = self._http_get(sug_url)
            sug_data = json.loads(sug_raw.decode("utf-8", errors="replace"))
            if isinstance(sug_data, list) and len(sug_data) >= 2 and isinstance(sug_data[1], list) and sug_data[1]:
                # Pick a fresh suggested query from Google Autocomplete
                pick = str(sug_data[1][self._search_cursor % min(4, len(sug_data[1]))]).strip()
                if pick:
                    query = pick[:64]
        except Exception:
            pass

        is_zh = any("\u4e00" <= ch <= "\u9fff" for ch in query)
        hl, gl, ceid = ("zh-CN", "CN", "CN:zh-Hans") if is_zh else ("en-US", "US", "US:en")
        out: list[tuple[str, str, dict[str, Any]]] = []

        # 2) Real Google News Search RSS for the organism's dynamic query
        try:
            g_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(query)}&hl={hl}&gl={gl}&ceid={ceid}"
            raw = self._http_get(g_url)
            out.extend(
                self._parse_google_news_rss(raw, "env.world.google_search", "google_search", query_tag=query)[: self.per_stream_cap - 2]
            )
        except Exception:
            pass

        # 3) Complement with real Web Search results (DuckDuckGo Lite HTML, zero JS captcha)
        try:
            w_url = f"https://lite.duckduckgo.com/lite/?q={urllib.parse.quote_plus(query)}"
            w_raw = self._http_get(w_url).decode("utf-8", errors="replace")
            links = re.findall(r'<a[^>]+class="result-link"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', w_raw, re.I | re.S)
            snips = re.findall(r'<td[^>]+class="result-snippet"[^>]*>(.*?)</td>', w_raw, re.I | re.S)
            for i, (href, raw_t) in enumerate(links[:3]):
                title = html_lib.unescape(re.sub(r"<[^>]+>", "", raw_t)).strip()
                snip = html_lib.unescape(re.sub(r"<[^>]+>", "", snips[i])).strip() if i < len(snips) else title
                if not title:
                    continue
                out.append(
                    (
                        f"web:{href[:80]}",
                        "env.world.google_search",
                        {
                            "stream": "google_search",
                            "real_world": True,
                            "engine": "google_suggest+web_search",
                            "query": query,
                            "title": f"[公网检索:{query}] {title}"[:190],
                            "summary": snip[:320],
                            "url": href,
                            "severity": "info",
                        },
                    )
                )
        except Exception:
            pass
        return out[: self.per_stream_cap]

    def _fetch_hn_tech(self) -> list[tuple[str, str, dict[str, Any]]]:
        raw = self._http_get(
            f"https://hn.algolia.com/api/v1/search_by_date?tags=(story,comment)&hitsPerPage={self.per_stream_cap + 4}"
        )
        data = json.loads(raw.decode("utf-8", errors="replace"))
        out: list[tuple[str, str, dict[str, Any]]] = []
        for h in (data.get("hits") or [])[: self.per_stream_cap + 4]:
            oid = str(h.get("objectID") or "")
            title = str(h.get("title") or h.get("story_title") or "").strip()
            comment = str(h.get("comment_text") or "").strip()
            if not oid or (not title and not comment):
                continue
            is_comment = bool(comment and not h.get("title"))
            label = f"[HN讨论] {title}" if is_comment else f"[HN新帖] {title}"
            summary = (comment[:280] if is_comment else f"作者 {h.get('author','?')} · 热度 {h.get('points') or 0} · 评论 {h.get('num_comments') or 0} · {h.get('url') or ''}")
            out.append(
                (
                    f"hn:{oid}",
                    "env.world.tech",
                    {
                        "stream": "tech",
                        "real_world": True,
                        "title": label[:180],
                        "summary": summary[:320],
                        "url": h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                        "author": h.get("author") or "",
                        "points": int(h.get("points") or 0),
                        "severity": "medium" if int(h.get("points") or 0) >= 50 else "info",
                    },
                )
            )
            if len(out) >= self.per_stream_cap:
                break
        return out

    def _fetch_arxiv_science(self) -> list[tuple[str, str, dict[str, Any]]]:
        raw = self._http_get(
            "https://export.arxiv.org/api/query?search_query=cat:cs.AI+OR+cat:cs.LG+OR+cat:q-bio.NC&sortBy=submittedDate&sortOrder=descending&max_results=10"
        )
        root = ET.fromstring(raw)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        out: list[tuple[str, str, dict[str, Any]]] = []
        for entry in root.findall("atom:entry", ns)[: self.per_stream_cap]:
            aid = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
            title = " ".join((entry.findtext("atom:title", default="", namespaces=ns) or "").split())
            abstract = " ".join((entry.findtext("atom:summary", default="", namespaces=ns) or "").split())
            if not aid or not title:
                continue
            out.append(
                (
                    f"arxiv:{aid}",
                    "env.world.science",
                    {
                        "stream": "science",
                        "real_world": True,
                        "title": f"[ArXiv] {title}"[:180],
                        "summary": abstract[:360],
                        "url": aid,
                        "severity": "info",
                    },
                )
            )
        return out

    def _fetch_wikipedia_knowledge(self) -> list[tuple[str, str, dict[str, Any]]]:
        out: list[tuple[str, str, dict[str, Any]]] = []
        endpoints = [
            ("zh", "https://zh.wikipedia.org/w/api.php?action=query&list=recentchanges&rcnamespace=0&rcprop=title|ids|sizes|user|comment|timestamp&rclimit=6&format=json"),
            ("en", "https://en.wikipedia.org/w/api.php?action=query&list=recentchanges&rcnamespace=0&rcprop=title|ids|sizes|user|comment|timestamp&rclimit=6&format=json"),
        ]
        for lang, url in endpoints:
            try:
                raw = self._http_get(url)
                rc = (json.loads(raw.decode("utf-8", errors="replace")).get("query") or {}).get("recentchanges") or []
                for item in rc[: max(2, self.per_stream_cap // 2)]:
                    rcid = str(item.get("rcid") or item.get("revid") or "")
                    title = str(item.get("title") or "").strip()
                    if not rcid or not title:
                        continue
                    delta = int(item.get("newlen") or 0) - int(item.get("oldlen") or 0)
                    comment = str(item.get("comment") or "").strip()[:180]
                    out.append(
                        (
                            f"wiki:{lang}:{rcid}",
                            "env.world.knowledge",
                            {
                                "stream": "knowledge",
                                "real_world": True,
                                "lang": lang,
                                "title": f"[Wiki-{lang.upper()}] {title}"[:180],
                                "summary": f"编辑者 {item.get('user','?')} ({delta:+d}B): {comment or '词条实时修订'}"[:300],
                                "size_delta": delta,
                                "url": f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}",
                                "severity": "medium" if abs(delta) >= 1500 else "info",
                            },
                        )
                    )
            except Exception:
                continue
        return out

    def _fetch_github_code(self) -> list[tuple[str, str, dict[str, Any]]]:
        raw = self._http_get(f"https://api.github.com/events?per_page={self.per_stream_cap + 4}")
        events = json.loads(raw.decode("utf-8", errors="replace"))
        out: list[tuple[str, str, dict[str, Any]]] = []
        if not isinstance(events, list):
            return out
        for ev in events[: self.per_stream_cap]:
            eid = str(ev.get("id") or "")
            etype = str(ev.get("type") or "Event")
            repo = str((ev.get("repo") or {}).get("name") or "")
            actor = str((ev.get("actor") or {}).get("login") or "")
            payload = ev.get("payload") or {}
            if not eid or not repo:
                continue
            detail = ""
            if etype == "PushEvent":
                commits = payload.get("commits") or []
                detail = str(commits[0].get("message") or "")[:160] if commits else f"push ({payload.get('size', 1)} commits)"
            elif etype in ("PullRequestEvent", "IssuesEvent"):
                obj = payload.get("pull_request") or payload.get("issue") or {}
                detail = f"{payload.get('action','')} {obj.get('title','')}"[:160]
            elif etype == "ReleaseEvent":
                rel = payload.get("release") or {}
                detail = f"release {rel.get('tag_name','')} {rel.get('name','')}"[:160]
            else:
                detail = f"{etype} by {actor}"
            out.append(
                (
                    f"gh:{eid}",
                    "env.world.code",
                    {
                        "stream": "code",
                        "real_world": True,
                        "title": f"[GitHub {etype.replace('Event','')}] {repo}"[:180],
                        "summary": f"{actor}: {detail}"[:300],
                        "repo": repo,
                        "event_type": etype,
                        "url": f"https://github.com/{repo}",
                        "severity": "medium" if etype in ("ReleaseEvent", "PullRequestEvent") else "info",
                    },
                )
            )
        return out

    def _fetch_market_ticks(self) -> list[tuple[str, str, dict[str, Any]]]:
        raw = self._http_get(
            "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,solana&vs_currencies=usd&include_24hr_change=true"
        )
        data = json.loads(raw.decode("utf-8", errors="replace"))
        bucket = int(time.time() // 45)
        out: list[tuple[str, str, dict[str, Any]]] = []
        for asset, sym in (("bitcoin", "BTC"), ("ethereum", "ETH"), ("solana", "SOL")):
            info = data.get(asset) or {}
            price = info.get("usd")
            chg = info.get("usd_24h_change")
            if price is None:
                continue
            chg_f = round(float(chg or 0.0), 2)
            sev = "high" if abs(chg_f) >= 5.0 else ("medium" if abs(chg_f) >= 2.0 else "info")
            out.append(
                (
                    f"mkt:{sym}:{bucket}:{round(float(price), 1)}",
                    "env.world.market",
                    {
                        "stream": "market",
                        "real_world": True,
                        "symbol": sym,
                        "price_usd": float(price),
                        "change_24h_pct": chg_f,
                        "title": f"[实时行情] {sym} ${float(price):,.2f} ({chg_f:+.2f}%)",
                        "summary": f"全球真实加密市场数值脉动：{sym}/USD=${float(price):,.2f}，24h 涨跌幅 {chg_f:+.2f}%",
                        "severity": sev,
                    },
                )
            )
        return out

    def _fetch_earth_telemetry(self) -> list[tuple[str, str, dict[str, Any]]]:
        out: list[tuple[str, str, dict[str, Any]]] = []
        # 1) USGS real-time earthquakes (past hour)
        try:
            raw = self._http_get("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson")
            feats = (json.loads(raw.decode("utf-8", errors="replace")).get("features") or [])[:5]
            for f in feats:
                fid = str(f.get("id") or "")
                props = f.get("properties") or {}
                mag = props.get("mag")
                place = str(props.get("place") or "Unknown")
                if not fid or mag is None:
                    continue
                mag_f = round(float(mag), 2)
                sev = "high" if mag_f >= 4.5 else ("medium" if mag_f >= 2.5 else "info")
                out.append(
                    (
                        f"usgs:{fid}",
                        "env.world.earth",
                        {
                            "stream": "earth",
                            "real_world": True,
                            "kind": "earthquake",
                            "magnitude": mag_f,
                            "place": place,
                            "title": f"[地球地震遥测] M{mag_f} · {place}"[:180],
                            "summary": f"USGS 实时物理地震信号：震级 M{mag_f}，位置 {place}，详情 {props.get('url') or ''}"[:300],
                            "url": props.get("url") or "",
                            "severity": sev,
                        },
                    )
                )
        except Exception:
            pass

        # 2) Open-Meteo real-time global cities atmosphere telemetry
        try:
            raw = self._http_get(
                "https://api.open-meteo.com/v1/forecast?latitude=39.9,37.77,51.5&longitude=116.4,-122.4,-0.12&current=temperature_2m,wind_speed_10m,relative_humidity_2m"
            )
            arr = json.loads(raw.decode("utf-8", errors="replace"))
            cities = ("北京", "旧金山", "伦敦")
            bucket = int(time.time() // 180)
            if isinstance(arr, list):
                for idx, item in enumerate(arr[:3]):
                    cur = item.get("current") or {}
                    temp = cur.get("temperature_2m")
                    wind = cur.get("wind_speed_10m")
                    hum = cur.get("relative_humidity_2m")
                    if temp is None:
                        continue
                    city = cities[idx]
                    out.append(
                        (
                            f"meteo:{city}:{bucket}",
                            "env.world.earth",
                            {
                                "stream": "earth",
                                "real_world": True,
                                "kind": "weather",
                                "city": city,
                                "temp_c": temp,
                                "wind_kmh": wind,
                                "humidity_pct": hum,
                                "title": f"[地球气象遥测] {city} {temp}°C · 湿度 {hum}% · 风速 {wind}km/h",
                                "summary": f"Open-Meteo 实时大气传感器：{city} 气温 {temp}°C，相对湿度 {hum}%，风速 {wind} km/h",
                                "severity": "info",
                            },
                        )
                    )
        except Exception:
            pass
        return out

    def poll(self) -> list[Signal]:
        if not self.enabled:
            return []
        now = time.time()
        self.last_poll_ts = now

        # Run fast high-velocity streams every poll; rate-limit slower APIs respectfully
        tasks: dict[str, Any] = {
            "tech": self._fetch_hn_tech,
            "knowledge": self._fetch_wikipedia_knowledge,
        }
        if (now - self._last_gnews_ts) >= 20.0:
            self._last_gnews_ts = now
            tasks["google_news"] = self._fetch_google_news
        if (now - self._last_gsearch_ts) >= 25.0:
            self._last_gsearch_ts = now
            tasks["google_search"] = self._fetch_autonomous_google_search
        if (now - self._last_github_ts) >= 25.0:
            self._last_github_ts = now
            tasks["code"] = self._fetch_github_code
        if (now - self._last_market_ts) >= 45.0:
            self._last_market_ts = now
            tasks["market"] = self._fetch_market_ticks
        if (now - self._last_earth_ts) >= 60.0:
            self._last_earth_ts = now
            tasks["earth"] = self._fetch_earth_telemetry
        if (now - self._last_arxiv_ts) >= 90.0:
            self._last_arxiv_ts = now
            tasks["science"] = self._fetch_arxiv_science

        emitted: list[Signal] = []
        with ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
            fut_map = {pool.submit(fn): name for name, fn in tasks.items()}
            for fut in as_completed(fut_map):
                sname = fut_map[fut]
                try:
                    rows = fut.result()
                    self.stream_stats[sname]["ok"] = True
                    self.stream_stats[sname]["last_error"] = None
                    for dedup_key, topic, payload in rows:
                        if not self._is_new(dedup_key):
                            continue
                        emitted.append(
                            Signal(
                                topic=topic,
                                source=f"env:world:{sname}",
                                payload=payload,
                            )
                        )
                        self.stream_stats[sname]["emitted"] += 1
                        self.stream_stats[sname]["last_title"] = str(payload.get("title") or "")[:90]
                        self._recent_headlines.insert(
                            0,
                            {
                                "stream": sname,
                                "topic": topic,
                                "title": str(payload.get("title") or "")[:120],
                                "ts": now,
                            },
                        )
                except Exception as exc:
                    self.stream_stats[sname]["ok"] = False
                    self.stream_stats[sname]["last_error"] = str(exc)[:100]

        self._recent_headlines = self._recent_headlines[:24]
        self.last_batch_count = len(emitted)
        self.emitted_total += len(emitted)
        return emitted

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "emitted_total": self.emitted_total,
            "last_batch_count": self.last_batch_count,
            "last_poll_ts": self.last_poll_ts,
            "streams": self.stream_stats,
            "recent_headlines": self._recent_headlines[:12],
        }
