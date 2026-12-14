from __future__ import annotations

from collections import OrderedDict
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from .sensors import BaseSensor
from .types import Signal

# Directories and filename patterns strictly NEVER read for privacy & safety
SKIP_DIRS: frozenset[str] = frozenset({
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache",
    ".pytest_cache", "dist", "build", "target", ".next", ".nuxt", ".cache",
    "Pods", ".gradle", "vendor", ".idea", ".vscode",
})

SECRET_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|\.)env($|\.)", re.I),
    re.compile(r"(secret|credential|password|passwd|token|apikey|api_key|private|id_rsa|id_ed25519)", re.I),
    re.compile(r"\.(pem|key|p12|pfx|jks|keystore|kdbx|sqlite3?|db)$", re.I),
)

DOWNLOAD_CATEGORIES: dict[str, tuple[str, ...]] = {
    "paper_doc": (".pdf", ".epub", ".docx", ".doc", ".pptx", ".md", ".txt", ".rtf", ".pages"),
    "data_sheet": (".csv", ".tsv", ".xlsx", ".xls", ".json", ".jsonl", ".parquet", ".yaml", ".yml"),
    "code_archive": (".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".whl", ".py", ".ts", ".js", ".rs", ".go"),
    "installer_app": (".dmg", ".pkg", ".app", ".ipa", ".apk", ".exe"),
    "media_image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".mp3", ".wav", ".svg"),
    "game_asset": (".pak", ".vpk", ".rom", ".iso", ".nsp", ".xci", ".sav", ".mod"),
}


def is_secret_path(path: Path) -> bool:
    name = path.name
    for pat in SECRET_NAME_PATTERNS:
        if pat.search(name):
            return True
    return False


def _read_small_text_safe(path: Path, max_bytes: int = 48 * 1024) -> str:
    """Safely read small UTF-8 text files; skips symlinks, oversized files, and binary NUL-byte files."""
    try:
        if path.is_symlink():
            return ""
        st = path.stat()
        if st.st_size <= 0 or st.st_size > max_bytes:
            return ""
        with path.open("rb") as fh:
            raw = fh.read(max_bytes)
        if b"\x00" in raw[:4096]:
            return ""
        return raw.decode("utf-8", errors="ignore")
    except OSError:
        return ""


def categorize_download_file(path: Path) -> str:
    ext = path.suffix.lower()
    low_name = path.name.lower()
    if any(k in low_name for k in ("steam", "game", "mod", "switch", "ps5", "xbox", "黑神话", "游戏")):
        return "game_asset"
    for cat, exts in DOWNLOAD_CATEGORIES.items():
        if ext in exts:
            return cat
    return "other"


class HostWorkspaceSensor(BaseSensor):
    """Strictly READ-ONLY observer of the user's real workspace directory (/mnt/host_workspace:ro).
    Discovers active projects, recent file edits, git commits/dirty status, and TODO/FIXME notes
    while strictly skipping secret/credential files and heavy dependency trees."""

    sensor_id = "env:host:workspace"

    def __init__(self, root_dir: str | Path, min_poll_interval_s: float = 90.0) -> None:
        self.root_dir = Path(root_dir)
        self.min_poll_interval_s = min_poll_interval_s
        self._last_poll_ts: float = 0.0
        self._seen_fingerprints: OrderedDict[str, None] = OrderedDict()
        self.last_snapshot: dict[str, Any] = {}

    def scan_snapshot(self) -> dict[str, Any]:
        """Return a structured, secret-safe read-only snapshot of projects in workspace."""
        now = time.time()
        if not self.root_dir.exists() or not self.root_dir.is_dir():
            return {"available": False, "root": str(self.root_dir), "projects": [], "recent_files": [], "todos": []}

        projects: list[dict[str, Any]] = []
        recent_files: list[dict[str, Any]] = []
        todos: list[dict[str, Any]] = []

        try:
            entries = sorted(self.root_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            entries = []

        for entry in entries[:40]:
            # Strictly never follow symlinks (prevents escape outside :ro mount and infinite cycles)
            if entry.is_symlink() or entry.name.startswith(".") or entry.name in SKIP_DIRS or is_secret_path(entry):
                continue
            if not entry.is_dir():
                try:
                    st = entry.stat()
                    if now - st.st_mtime <= 7 * 86400:
                        recent_files.append({
                            "project": "(root)",
                            "rel_path": entry.name,
                            "size_kb": round(st.st_size / 1024, 1),
                            "mtime": st.st_mtime,
                            "age_hours": round((now - st.st_mtime) / 3600.0, 1),
                        })
                except OSError:
                    pass
                continue

            proj_info: dict[str, Any] = {
                "name": entry.name,
                "is_git": (entry / ".git").exists(),
                "branch": "",
                "last_commit": "",
                "last_commit_ts": 0.0,
                "dirty_count": 0,
                "recent_file_count_24h": 0,
                "recent_file_count_7d": 0,
                "latest_mtime": 0.0,
                "readme_excerpt": "",
                "todo_count": 0,
            }

            # Safe read-only git inspection (subprocess with -c safe.directory=*)
            if proj_info["is_git"]:
                try:
                    br = subprocess.run(
                        ["git", "-c", "safe.directory=*", "-C", str(entry), "rev-parse", "--abbrev-ref", "HEAD"],
                        capture_output=True, text=True, timeout=2.5,
                    )
                    if br.returncode == 0:
                        proj_info["branch"] = br.stdout.strip()[:60]
                    lg = subprocess.run(
                        ["git", "-c", "safe.directory=*", "-C", str(entry), "log", "-1", "--format=%ct|%h|%s"],
                        capture_output=True, text=True, timeout=2.5,
                    )
                    if lg.returncode == 0 and "|" in lg.stdout:
                        parts = lg.stdout.strip().split("|", 2)
                        try:
                            proj_info["last_commit_ts"] = float(parts[0])
                        except ValueError:
                            proj_info["last_commit_ts"] = 0.0
                        proj_info["last_commit"] = f"{parts[1]} {parts[2]}"[:140]
                    st_out = subprocess.run(
                        ["git", "-c", "safe.directory=*", "-C", str(entry), "status", "--porcelain"],
                        capture_output=True, text=True, timeout=2.5,
                    )
                    if st_out.returncode == 0:
                        dirty_lines = [ln for ln in st_out.stdout.splitlines() if ln.strip()]
                        proj_info["dirty_count"] = len(dirty_lines)
                except Exception:
                    pass

            # Bounded shallow walk (max depth 3, max 160 files per project)
            scanned = 0
            base_depth = len(entry.parts)
            for root, dirs, files in os.walk(entry, followlinks=False):
                rpath = Path(root)
                depth = len(rpath.parts) - base_depth
                dirs[:] = [
                    d for d in dirs
                    if d not in SKIP_DIRS and not d.startswith(".") and not (rpath / d).is_symlink()
                ]
                if depth >= 3:
                    dirs[:] = []
                for fname in files:
                    scanned += 1
                    if scanned > 160:
                        break
                    fpath = rpath / fname
                    if fpath.is_symlink() or is_secret_path(fpath):
                        continue
                    try:
                        st = fpath.stat()
                    except OSError:
                        continue
                    if st.st_mtime > proj_info["latest_mtime"]:
                        proj_info["latest_mtime"] = st.st_mtime
                    age_h = (now - st.st_mtime) / 3600.0
                    if age_h <= 24.0:
                        proj_info["recent_file_count_24h"] += 1
                    if age_h <= 168.0:
                        proj_info["recent_file_count_7d"] += 1
                        rel = str(fpath.relative_to(entry))
                        recent_files.append({
                            "project": entry.name,
                            "rel_path": rel,
                            "size_kb": round(st.st_size / 1024, 1),
                            "mtime": st.st_mtime,
                            "age_hours": round(age_h, 1),
                        })
                    # Grab small README excerpt or recent TODO/FIXME items in text/code files (skips binary & oversized)
                    ext = fpath.suffix.lower()
                    if fname.lower() in ("readme.md", "todo.md") and not proj_info["readme_excerpt"]:
                        txt = _read_small_text_safe(fpath, max_bytes=64 * 1024)
                        if txt:
                            clean = re.sub(r"\s+", " ", txt).strip()
                            proj_info["readme_excerpt"] = clean[:220]
                    if age_h <= 72.0 and ext in (".py", ".ts", ".js", ".md", ".txt", ".go", ".rs") and len(todos) < 20:
                        txt = _read_small_text_safe(fpath, max_bytes=48 * 1024)
                        if txt:
                            for m in re.finditer(r"(?:TODO|FIXME|HACK)[:：\s]+([^\n]{6,110})", txt):
                                proj_info["todo_count"] += 1
                                todos.append({
                                    "project": entry.name,
                                    "file": str(fpath.relative_to(entry)),
                                    "text": m.group(1).strip()[:110],
                                })
                                if len(todos) >= 20:
                                    break
                if scanned > 160:
                    break

            projects.append(proj_info)

        projects.sort(key=lambda p: max(p["latest_mtime"], p["last_commit_ts"]), reverse=True)
        recent_files.sort(key=lambda f: f["mtime"], reverse=True)
        snap = {
            "available": True,
            "root": str(self.root_dir),
            "scanned_at": now,
            "project_count": len(projects),
            "active_24h_projects": [p for p in projects if p["recent_file_count_24h"] > 0 or p["dirty_count"] > 0],
            "projects": projects[:20],
            "recent_files": recent_files[:25],
            "todos": todos[:15],
        }
        self.last_snapshot = snap
        return snap

    def poll(self) -> list[Signal]:
        now = time.time()
        if (now - self._last_poll_ts) < self.min_poll_interval_s:
            return []
        self._last_poll_ts = now
        snap = self.scan_snapshot()
        if not snap.get("available"):
            return []

        signals: list[Signal] = []
        for p in snap["projects"][:6]:
            if p["recent_file_count_24h"] == 0 and p["dirty_count"] == 0:
                continue
            fp = hashlib.sha256(
                f"{p['name']}:{p['last_commit']}:{p['dirty_count']}:{int(p['latest_mtime'] // 300)}".encode()
            ).hexdigest()[:16]
            if fp in self._seen_fingerprints:
                continue
            self._seen_fingerprints[fp] = None
            while len(self._seen_fingerprints) > 400:
                self._seen_fingerprints.popitem(last=False)
            signals.append(
                Signal(
                    topic="env.host.workspace",
                    source=self.sensor_id,
                    payload={
                        "resource_uid": f"ws:{p['name']}:{fp}",
                        "project": p["name"],
                        "branch": p["branch"],
                        "dirty_count": p["dirty_count"],
                        "recent_24h": p["recent_file_count_24h"],
                        "last_commit": p["last_commit"],
                        "todo_count": p["todo_count"],
                        "title": f"[本机工作区] {p['name']} ({p['branch'] or 'dir'}) · 24h改{p['recent_file_count_24h']}文件 · 未提交{p['dirty_count']}",
                        "summary": p["last_commit"] or p["readme_excerpt"] or f"活跃项目 {p['name']}",
                        "severity": "info",
                    },
                )
            )
        return signals


class HostDownloadsSensor(BaseSensor):
    """Strictly READ-ONLY observer of the user's real Downloads directory (/mnt/host_downloads:ro).
    Categorizes recent papers, PDFs, datasets, archives, installers, and media/game assets without
    ever touching secret files or writing a single byte."""

    sensor_id = "env:host:downloads"

    def __init__(self, root_dir: str | Path, min_poll_interval_s: float = 120.0) -> None:
        self.root_dir = Path(root_dir)
        self.min_poll_interval_s = min_poll_interval_s
        self._last_poll_ts: float = 0.0
        self._seen_fingerprints: OrderedDict[str, None] = OrderedDict()
        self.last_snapshot: dict[str, Any] = {}

    def scan_snapshot(self) -> dict[str, Any]:
        now = time.time()
        if not self.root_dir.exists() or not self.root_dir.is_dir():
            return {"available": False, "root": str(self.root_dir), "recent_items": [], "by_category": {}}

        items: list[dict[str, Any]] = []
        by_cat: dict[str, int] = {}
        try:
            entries = list(self.root_dir.iterdir())
        except OSError:
            entries = []

        for entry in entries:
            if entry.is_symlink() or entry.name.startswith(".") or is_secret_path(entry):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            cat = "folder" if entry.is_dir() else categorize_download_file(entry)
            by_cat[cat] = by_cat.get(cat, 0) + 1
            age_h = (now - st.st_mtime) / 3600.0
            items.append({
                "name": entry.name,
                "category": cat,
                "ext": entry.suffix.lower(),
                "is_dir": entry.is_dir(),
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "mtime": st.st_mtime,
                "age_hours": round(age_h, 1),
            })

        items.sort(key=lambda x: x["mtime"], reverse=True)
        recent_7d = [it for it in items if it["age_hours"] <= 168.0]
        recent_24h = [it for it in items if it["age_hours"] <= 24.0]
        snap = {
            "available": True,
            "root": str(self.root_dir),
            "scanned_at": now,
            "total_items": len(items),
            "recent_24h_count": len(recent_24h),
            "recent_7d_count": len(recent_7d),
            "by_category": by_cat,
            "recent_items": items[:25],
        }
        self.last_snapshot = snap
        return snap

    def poll(self) -> list[Signal]:
        now = time.time()
        if (now - self._last_poll_ts) < self.min_poll_interval_s:
            return []
        self._last_poll_ts = now
        snap = self.scan_snapshot()
        if not snap.get("available"):
            return []

        signals: list[Signal] = []
        for it in snap["recent_items"][:6]:
            if it["age_hours"] > 72.0:
                continue
            fp = hashlib.sha256(f"{it['name']}:{int(it['mtime'])}".encode()).hexdigest()[:16]
            if fp in self._seen_fingerprints:
                continue
            self._seen_fingerprints[fp] = None
            while len(self._seen_fingerprints) > 400:
                self._seen_fingerprints.popitem(last=False)
            topic = "env.game.download" if it["category"] == "game_asset" else "env.host.downloads"
            signals.append(
                Signal(
                    topic=topic,
                    source=self.sensor_id,
                    payload={
                        "resource_uid": f"dl:{fp}",
                        "filename": it["name"],
                        "category": it["category"],
                        "size_mb": it["size_mb"],
                        "age_hours": it["age_hours"],
                        "title": f"[下载目录·{it['category']}] {it['name']} ({it['size_mb']} MB)",
                        "summary": f"{it['age_hours']}小时前落入下载目录 · 类型 {it['category']}",
                        "severity": "info",
                    },
                )
            )
        return signals
