from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

from .types import Signal


class BaseSensor:
    sensor_id: str
    last_poll_ts: float = 0.0
    last_error: str | None = None
    emitted_total: int = 0

    def poll(self) -> list[Signal]:
        raise NotImplementedError


class InboxSensor(BaseSensor):
    """Watches a local read-only inbox directory for new or modified text files."""

    ALLOWED_EXTS = {".txt", ".md", ".json", ".csv", ".log", ".yaml", ".yml"}

    def __init__(
        self,
        inbox_dir: str | Path,
        max_bytes: int = 8192,
        sensor_id: str = "env:inbox",
    ) -> None:
        self.inbox_dir = Path(inbox_dir)
        self.max_bytes = max_bytes
        self.sensor_id = sensor_id
        self._seen: dict[str, str] = {}

    def poll(self) -> list[Signal]:
        if not self.inbox_dir.exists() or not self.inbox_dir.is_dir():
            return []
        emitted: list[Signal] = []
        for path in sorted(self.inbox_dir.rglob("*")):
            if not path.is_file():
                continue
            if path.suffix.lower() not in self.ALLOWED_EXTS:
                continue
            try:
                stat = path.stat()
                sig_key = f"{stat.st_mtime_ns}:{stat.st_size}"
            except OSError:
                continue
            rel = str(path.relative_to(self.inbox_dir))
            if self._seen.get(rel) == sig_key:
                continue
            try:
                raw = path.read_bytes()[: self.max_bytes]
                text = raw.decode("utf-8", errors="replace")
            except OSError:
                continue
            self._seen[rel] = sig_key
            emitted.append(
                Signal(
                    topic="env.inbox.file",
                    source=self.sensor_id,
                    payload={
                        "filename": path.name,
                        "rel_path": rel,
                        "ext": path.suffix.lower(),
                        "size_bytes": stat.st_size,
                        "content": text,
                    },
                )
            )
        return emitted


class RSSSensor(BaseSensor):
    """Fetches configured RSS 2.0 / Atom feeds over HTTP(S) and emits unseen items."""

    def __init__(
        self,
        feed_urls: list[str],
        timeout_s: float = 8.0,
        max_items_per_feed: int = 8,
        max_bytes: int = 1024 * 1024,
        feed_name: str = "",
        sensor_id: str = "env:rss",
        store: Any | None = None,
        max_retries: int = 2,
    ) -> None:
        self.feed_urls = list(feed_urls)
        self.timeout_s = timeout_s
        self.max_items_per_feed = max_items_per_feed
        self.max_bytes = max_bytes
        self.feed_name = feed_name
        self.sensor_id = sensor_id
        self.store = store
        self.max_retries = max(1, int(max_retries))
        self._max_seen_ids = 4096
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        self._consecutive_failures = 0
        self._next_allowed_ts = 0.0
        self.last_poll_ts = 0.0
        self.last_error = None
        self.emitted_total = 0

    def _fetch_with_retry(self, url: str) -> bytes:
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "smart-cell/0.2 (+https://local.smart-cell)"}
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    return resp.read(self.max_bytes)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt + 1 < self.max_retries:
                    time.sleep(0.35 * (attempt + 1))
        assert last_exc is not None
        raise last_exc

    def poll(self) -> list[Signal]:
        now = time.time()
        if self._next_allowed_ts > now:
            return []
        self.last_poll_ts = now
        self.last_error = None
        emitted: list[Signal] = []
        any_error = False
        for url in self.feed_urls:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https"):
                self.last_error = f"blocked_scheme:{parsed.scheme}"
                continue
            try:
                raw = self._fetch_with_retry(url)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                any_error = True
                self.last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
                continue
            parsed_items = self._parse_feed(raw, url)
            if not parsed_items and raw:
                self.last_error = "xml_parse_empty_or_invalid"
            for item in parsed_items[: self.max_items_per_feed]:
                if self.feed_name:
                    item["feed_name"] = self.feed_name
                dedup = hashlib.sha256(
                    f"{url}|{item['guid']}|{item['title']}".encode("utf-8")
                ).hexdigest()[:16]
                if dedup in self._seen_ids:
                    continue
                if self.store is not None and self.store.has_seen_entry(
                    self.sensor_id, dedup
                ):
                    self._remember_seen(dedup)
                    continue
                self._remember_seen(dedup)
                if self.store is not None:
                    self.store.mark_seen_entry(self.sensor_id, dedup)
                emitted.append(
                    Signal(
                        topic="env.rss.item",
                        source=self.sensor_id,
                        payload=item,
                    )
                )
        if any_error and not emitted:
            self._consecutive_failures += 1
            backoff = min(300.0, 15.0 * (2 ** min(4, self._consecutive_failures - 1)))
            self._next_allowed_ts = time.time() + backoff
        else:
            self._consecutive_failures = 0
            self._next_allowed_ts = 0.0
        self.emitted_total += len(emitted)
        return emitted

    def _remember_seen(self, dedup: str) -> None:
        self._seen_ids[dedup] = None
        while len(self._seen_ids) > self._max_seen_ids:
            self._seen_ids.popitem(last=False)

    @staticmethod
    def _parse_feed(raw: bytes, feed_url: str) -> list[dict[str, Any]]:
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            return []
        items: list[dict[str, Any]] = []
        # RSS 2.0
        for node in root.findall(".//item"):
            title = (node.findtext("title") or "").strip()
            link = (node.findtext("link") or "").strip()
            desc = (node.findtext("description") or "").strip()
            guid = (node.findtext("guid") or link or title).strip()
            pub_date = (node.findtext("pubDate") or "").strip()
            if title or desc:
                items.append(
                    {
                        "feed_url": feed_url,
                        "guid": guid,
                        "title": title,
                        "link": link,
                        "summary": desc[:2000],
                        "published": pub_date,
                    }
                )
        if items:
            return items
        # Atom
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns) + root.findall(".//entry"):
            title = (
                entry.findtext("atom:title", default="", namespaces=ns)
                or entry.findtext("title")
                or ""
            ).strip()
            summary = (
                entry.findtext("atom:summary", default="", namespaces=ns)
                or entry.findtext("summary")
                or entry.findtext("atom:content", default="", namespaces=ns)
                or entry.findtext("content")
                or ""
            ).strip()
            guid = (
                entry.findtext("atom:id", default="", namespaces=ns)
                or entry.findtext("id")
                or title
            ).strip()
            link_el = entry.find("atom:link", ns)
            if link_el is None:
                link_el = entry.find("link")
            link = link_el.attrib.get("href", "") if link_el is not None else ""
            updated = (
                entry.findtext("atom:updated", default="", namespaces=ns)
                or entry.findtext("updated")
                or ""
            ).strip()
            if title or summary:
                items.append(
                    {
                        "feed_url": feed_url,
                        "guid": guid,
                        "title": title,
                        "link": link,
                        "summary": summary[:2000],
                        "published": updated,
                    }
                )
        return items


class DevLogSensor(BaseSensor):
    """Tails local dev log files incrementally by byte offset."""

    def __init__(
        self,
        log_paths: list[str | Path],
        max_chunk_bytes: int = 8192,
        sensor_id: str = "env:dev_log",
    ) -> None:
        self.log_paths = [Path(p) for p in log_paths]
        self.max_chunk_bytes = max_chunk_bytes
        self.sensor_id = sensor_id
        self._offsets: dict[str, int] = {}

    def poll(self) -> list[Signal]:
        emitted: list[Signal] = []
        for path in self.log_paths:
            if not path.exists() or not path.is_file():
                continue
            key = str(path)
            try:
                size = path.stat().st_size
                offset = self._offsets.get(key, 0)
                if size < offset:
                    offset = 0  # rotated/truncated
                if size == offset:
                    continue
                with path.open("rb") as f:
                    f.seek(offset)
                    chunk = f.read(self.max_chunk_bytes)
                    self._offsets[key] = f.tell()
            except OSError:
                continue
            lines = [
                ln for ln in chunk.decode("utf-8", errors="replace").splitlines() if ln.strip()
            ]
            if not lines:
                continue
            emitted.append(
                Signal(
                    topic="env.dev.log",
                    source=self.sensor_id,
                    payload={
                        "log_file": path.name,
                        "line_count": len(lines),
                        "lines": lines[-100:],
                    },
                )
            )
        return emitted


class GitSensor(BaseSensor):
    """Monitors a local git repository in strictly read-only mode."""

    def __init__(
        self, repo_dir: str | Path, sensor_id: str = "env:dev_git"
    ) -> None:
        self.repo_dir = Path(repo_dir)
        self.sensor_id = sensor_id
        self._last_fingerprint: str | None = None

    def poll(self) -> list[Signal]:
        if not (self.repo_dir / ".git").exists():
            return []
        try:
            status_out = subprocess.run(
                ["git", "-C", str(self.repo_dir), "status", "--porcelain"],
                text=True,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            log_out = subprocess.run(
                ["git", "-C", str(self.repo_dir), "log", "-n", "3", "--oneline"],
                text=True,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            diff_stat = subprocess.run(
                ["git", "-C", str(self.repo_dir), "diff", "--stat"],
                text=True,
                capture_output=True,
                timeout=3.0,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []

        status_lines = [ln for ln in status_out.stdout.splitlines() if ln.strip()]
        commits = [ln for ln in log_out.stdout.splitlines() if ln.strip()]
        stat_text = diff_stat.stdout.strip()
        fp = hashlib.sha256(
            f"{status_lines}|{commits}|{stat_text}".encode("utf-8")
        ).hexdigest()
        if fp == self._last_fingerprint:
            return []
        self._last_fingerprint = fp
        return [
            Signal(
                topic="env.dev.git",
                source=self.sensor_id,
                payload={
                    "repo": self.repo_dir.name,
                    "dirty_files": status_lines,
                    "recent_commits": commits,
                    "diff_stat": stat_text[:2000],
                },
            )
        ]


class HttpEndpointSensor(BaseSensor):
    """Monitors HTTP(S) endpoints/APIs and emits signals when status or body changes."""

    def __init__(
        self,
        urls: list[str],
        timeout_s: float = 5.0,
        max_bytes: int = 64 * 1024,
        sensor_id: str = "env:http",
    ) -> None:
        self.urls = list(urls)
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes
        self.sensor_id = sensor_id
        self._last_fp: dict[str, str] = {}
        self.last_poll_ts = 0.0
        self.last_error = None
        self.emitted_total = 0

    def poll(self) -> list[Signal]:
        self.last_poll_ts = time.time()
        self.last_error = None
        emitted: list[Signal] = []
        for url in self.urls:
            parsed = urllib.parse.urlparse(url)
            if parsed.scheme not in ("http", "https"):
                continue
            status = 0
            content_type = ""
            snippet = ""
            json_keys: list[str] = []
            error: str | None = None
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "smart-cell/0.1"}
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    status = int(getattr(resp, "status", 200))
                    content_type = resp.headers.get("Content-Type", "")
                    raw = resp.read(self.max_bytes)
                    text = raw.decode("utf-8", errors="replace")
                    snippet = text[:1500]
                    if "json" in content_type.lower() or text.lstrip().startswith("{"):
                        try:
                            obj = json.loads(text)
                            if isinstance(obj, dict):
                                json_keys = sorted(str(k) for k in obj.keys())[:20]
                        except json.JSONDecodeError:
                            pass
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                error = f"HTTPError {exc.code}: {exc.reason}"
                try:
                    snippet = exc.read(512).decode("utf-8", errors="replace")
                except Exception:
                    pass
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                error = f"{type(exc).__name__}: {exc}"

            fp = hashlib.sha256(
                f"{status}|{error}|{snippet}".encode("utf-8")
            ).hexdigest()
            if self._last_fp.get(url) == fp:
                continue
            self._last_fp[url] = fp
            if error:
                self.last_error = error[:120]
            emitted.append(
                Signal(
                    topic="env.http.change",
                    source=self.sensor_id,
                    payload={
                        "url": url,
                        "status": status,
                        "content_type": content_type,
                        "json_keys": json_keys,
                        "snippet": snippet,
                        "error": error,
                    },
                )
            )
        self.emitted_total += len(emitted)
        return emitted


class SystemMetricsSensor(BaseSensor):
    """Samples local/container CPU load, memory, and disk pressure via stdlib only."""

    def __init__(
        self,
        disk_path: str | Path = "/",
        mem_warn_pct: float = 85.0,
        disk_warn_pct: float = 85.0,
        load_warn: float = 4.0,
        sensor_id: str = "env:sys_metrics",
    ) -> None:
        self.disk_path = str(disk_path)
        self.mem_warn_pct = mem_warn_pct
        self.disk_warn_pct = disk_warn_pct
        self.load_warn = load_warn
        self.sensor_id = sensor_id
        self._last_sig: tuple[Any, ...] | None = None

    @staticmethod
    def _read_linux_mem_pct() -> float | None:
        meminfo = Path("/proc/meminfo")
        if not meminfo.exists():
            return None
        vals: dict[str, int] = {}
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    vals[parts[0][:-1]] = int(parts[1])
        except (OSError, ValueError):
            return None
        total = vals.get("MemTotal", 0)
        avail = vals.get("MemAvailable", vals.get("MemFree", 0))
        if total <= 0:
            return None
        return round((1.0 - avail / total) * 100.0, 1)

    def poll(self) -> list[Signal]:
        try:
            load_1m, load_5m, _ = os.getloadavg()
            load_1m = round(load_1m, 2)
            load_5m = round(load_5m, 2)
        except OSError:
            load_1m, load_5m = None, None

        mem_pct = self._read_linux_mem_pct()

        try:
            du = shutil.disk_usage(self.disk_path)
            disk_pct = round((du.used / du.total) * 100.0, 1) if du.total > 0 else 0.0
            disk_free_mb = round(du.free / (1024 * 1024), 1)
        except OSError:
            disk_pct, disk_free_mb = None, None

        flags: list[str] = []
        if load_1m is not None and load_1m >= self.load_warn:
            flags.append("high_load")
        if mem_pct is not None and mem_pct >= self.mem_warn_pct:
            flags.append("critical_mem" if mem_pct >= 95.0 else "high_mem")
        if disk_pct is not None and disk_pct >= self.disk_warn_pct:
            flags.append("low_disk")

        # Emit on first sample, on pressure flags, or when quantized metrics change noticeably
        quant = (
            tuple(flags),
            round(load_1m, 1) if load_1m is not None else None,
            int(mem_pct // 5) if mem_pct is not None else None,
            int(disk_pct // 5) if disk_pct is not None else None,
        )
        if not flags and quant == self._last_sig:
            return []
        self._last_sig = quant

        return [
            Signal(
                topic="env.sys.metrics",
                source=self.sensor_id,
                payload={
                    "disk_path": self.disk_path,
                    "load_1m": load_1m,
                    "load_5m": load_5m,
                    "mem_used_pct": mem_pct,
                    "disk_used_pct": disk_pct,
                    "disk_free_mb": disk_free_mb,
                    "pressure_flags": flags,
                },
            )
        ]


class WebhookSensor(BaseSensor):
    """Passive push receptor receiving external broadcasts/events via HTTP or API."""

    _SAFE_SUBTOPIC = re.compile(r"[^a-zA-Z0-9._-]+")

    def __init__(self, sensor_id: str = "env:webhook") -> None:
        self.sensor_id = sensor_id
        self._queue: queue.Queue[Signal] = queue.Queue(maxsize=256)

    def push(
        self, subtopic: str, payload: dict[str, Any], source: str | None = None
    ) -> Signal:
        cleaned = self._SAFE_SUBTOPIC.sub("_", subtopic.strip()).strip(".") or "event"
        topic = cleaned if cleaned.startswith("env.webhook.") else f"env.webhook.{cleaned}"
        sig = Signal(
            topic=topic,
            source=source or self.sensor_id,
            payload=dict(payload),
        )
        try:
            self._queue.put_nowait(sig)
        except queue.Full:
            # Drop oldest to stay bounded under burst
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self._queue.put_nowait(sig)
        return sig

    def poll(self) -> list[Signal]:
        drained: list[Signal] = []
        while True:
            try:
                drained.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return drained
