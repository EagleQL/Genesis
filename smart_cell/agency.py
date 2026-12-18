from __future__ import annotations

import copy
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .explorer import EXPLORATION_STAGES, is_safe_public_url
from .runtime import CellRuntime
from .types import Signal


def _out_field(item: Any, key: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


MAX_WORKSPACE_FILE_BYTES = 32 * 1024  # 32 KiB per written file
MAX_WORKSPACE_FILES = 60
ALLOWED_WRITE_SUBDIRS = ("notes", "journal", "artifacts", "scripts", "bridge", "logs")
ALLOWED_WRITE_EXTS = {".md", ".txt", ".json", ".py", ".log"}


@dataclass(frozen=True)
class PermissionSpec:
    key: str
    title_zh: str
    title_en: str
    category: str  # "local_write" | "external_interact" | "host_bridge"
    risk_level: str  # "low" | "medium" | "high"
    default_granted: bool
    min_stage_level: int
    scope_desc_zh: str
    scope_desc_en: str
    hourly_limit: int = 24

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title_zh": self.title_zh,
            "title_en": self.title_en,
            "category": self.category,
            "risk_level": self.risk_level,
            "default_granted": self.default_granted,
            "min_stage_level": self.min_stage_level,
            "scope_desc_zh": self.scope_desc_zh,
            "scope_desc_en": self.scope_desc_en,
            "hourly_limit": self.hourly_limit,
        }


PERMISSION_CATALOG: tuple[PermissionSpec, ...] = (
    PermissionSpec(
        key="write_knowledge_note",
        title_zh="受限工作区 · 知识笔记写入",
        title_en="Bounded Workspace · Knowledge Notes",
        category="local_write",
        risk_level="low",
        default_granted=True,
        min_stage_level=0,
        scope_desc_zh="仅允许向容器内 organism_workspace/notes/*.md 写入结构化简报（单文件 ≤32KB）",
        scope_desc_en="Write Markdown briefs strictly inside organism_workspace/notes/*.md (≤32KB/file)",
        hourly_limit=24,
    ),
    PermissionSpec(
        key="write_memory_journal",
        title_zh="受限工作区 · 生命演化日记",
        title_en="Bounded Workspace · Evolution Journal",
        category="local_write",
        risk_level="low",
        default_granted=True,
        min_stage_level=0,
        scope_desc_zh="仅允许向 organism_workspace/journal/*.md 追加生命体自省观察记录",
        scope_desc_en="Append organism self-observation logs inside organism_workspace/journal/*.md",
        hourly_limit=24,
    ),
    PermissionSpec(
        key="write_structured_artifact",
        title_zh="受限工作区 · 情报索引产物",
        title_en="Bounded Workspace · Structured Artifacts",
        category="local_write",
        risk_level="low",
        default_granted=True,
        min_stage_level=1,
        scope_desc_zh="仅允许向 organism_workspace/artifacts/*.json 输出结构化情报索引与行动清单",
        scope_desc_en="Write structured JSON indexes & action lists inside organism_workspace/artifacts/*.json",
        hourly_limit=24,
    ),
    PermissionSpec(
        key="external_webhook_post",
        title_zh="外部交互 · 白名单 Webhook 推送",
        title_en="External Interaction · Allowlisted Webhook POST",
        category="external_interact",
        risk_level="medium",
        default_granted=False,
        min_stage_level=2,
        scope_desc_zh="需人类批准并配置公网 Webhook URL（如飞书/钉钉/Slack/自定义回调），受 SSRF 防护与频控约束",
        scope_desc_en="Requires human approval & public webhook URL (SSRF-guarded, rate-limited POST)",
        hourly_limit=12,
    ),
    PermissionSpec(
        key="workspace_script_draft",
        title_zh="受限写进阶 · 工具脚本草稿生成",
        title_en="Elevated Local Write · Script Drafts",
        category="local_write",
        risk_level="high",
        default_granted=False,
        min_stage_level=3,
        scope_desc_zh="需人类批准后可在 organism_workspace/scripts/*.py 起草只读分析脚本（仅落盘，禁止自动执行）",
        scope_desc_en="Draft reusable Python helper scripts in organism_workspace/scripts/*.py (write-only, never auto-executed)",
        hourly_limit=6,
    ),
    PermissionSpec(
        key="external_api_interact",
        title_zh="外部交互 · 白名单公开 API 交互",
        title_en="External Interaction · Allowlisted API Requests",
        category="external_interact",
        risk_level="high",
        default_granted=False,
        min_stage_level=4,
        scope_desc_zh="需人类批准并指定白名单公网域名后，允许发起受控 JSON 交互请求",
        scope_desc_en="Send controlled JSON requests strictly to human-allowlisted public API domains",
        hourly_limit=10,
    ),
    PermissionSpec(
        key="elevated_host_bridge",
        title_zh="高阶协作 · 宿主机行动队列桥接",
        title_en="Elevated Bridge · Host Action Queue Export",
        category="host_bridge",
        risk_level="high",
        default_granted=False,
        min_stage_level=5,
        scope_desc_zh="需人类批准后可将高优行动建议卡片导出到受限桥接目录 organism_workspace/bridge/*.json",
        scope_desc_en="Export vetted high-priority action cards into organism_workspace/bridge/*.json for host consumption",
        hourly_limit=8,
    ),
)

PERMISSION_BY_KEY: dict[str, PermissionSpec] = {p.key: p for p in PERMISSION_CATALOG}

ACTION_TO_PERMISSION: dict[str, str] = {
    "write_note": "write_knowledge_note",
    "write_journal": "write_memory_journal",
    "write_artifact": "write_structured_artifact",
    "script_draft": "workspace_script_draft",
    "webhook_post": "external_webhook_post",
    "external_api": "external_api_interact",
    "host_bridge": "elevated_host_bridge",
}
PERMISSION_TO_ACTION: dict[str, str] = {v: k for k, v in ACTION_TO_PERMISSION.items()}


from .morphology import (  # noqa: E402
    EVOLUTIONARY_CLADES,
    MORPHOLOGY_STAGES,
    SUB_BRANCH_MODS,
    MorphologyStage,
    _stage_level_for_age,
    clade_catalog,
    evolution_cadence_for_level,
    morphology_for_age,
    morphology_stage_for_level,
)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", name).strip("._")
    return cleaned[:80] or f"item_{uuid.uuid4().hex[:6]}"


class OrganismAgency:
    """Bounded local write & human-approved external interaction governor."""

    GRANTS_SETTING_KEY = "agency_grants_v1"

    def __init__(
        self,
        runtime: CellRuntime,
        workspace_dir: str | Path,
        enabled: bool = True,
        auto_act_cooldown_sec: float = 90.0,
        auto_request_cooldown_sec: float = 240.0,
        http_post_fn: Callable[[str, dict[str, Any]], tuple[int, str]] | None = None,
        http_get_fn: Callable[[str], tuple[int, str, str]] | None = None,
    ) -> None:
        self.runtime = runtime
        self.workspace_dir = Path(workspace_dir).resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        for sub in ALLOWED_WRITE_SUBDIRS:
            (self.workspace_dir / sub).mkdir(parents=True, exist_ok=True)
        self.enabled = enabled
        self.auto_act_cooldown_sec = auto_act_cooldown_sec
        self.auto_request_cooldown_sec = auto_request_cooldown_sec
        self._http_post_fn = http_post_fn or self._default_http_post
        self._http_get_fn = http_get_fn or self._default_http_get
        self._last_act_ts = 0.0
        self._last_req_ts = 0.0
        self._lock = threading.RLock()
        self._grants: dict[str, dict[str, Any]] = {}
        self._load_grants()

    def is_permission_active(self, permission_key: str) -> bool:
        if permission_key == "external_webhook_post":
            raw = self.runtime.store.get_setting("enable_webhook_push", None)
            if raw is not None:
                return str(raw).strip().lower() in ("1", "true", "yes", "on")
        with self._lock:
            entry = self._grants.get(permission_key)
            if isinstance(entry, dict) and "active" in entry:
                return bool(entry["active"])
        return True

    def set_permission_active(self, permission_key: str, active: bool) -> dict[str, Any]:
        if permission_key not in PERMISSION_BY_KEY:
            raise ValueError(f"unknown_permission:{permission_key}")
        spec = PERMISSION_BY_KEY[permission_key]
        flag = bool(active)
        with self._lock:
            existing = dict(self._grants.get(permission_key) or {})
            if not existing:
                existing = {
                    "granted": bool(spec.default_granted),
                    "source": "default_bounded" if spec.default_granted else "locked",
                    "scope": {"hourly_limit": spec.hourly_limit},
                }
            existing["active"] = flag
            existing["updated_at"] = time.time()
            self._grants[permission_key] = existing
            self._save_grants()
        if permission_key == "external_webhook_post":
            self.runtime.store.set_setting("enable_webhook_push", "true" if flag else "false")
        return {
            "ok": True,
            "permission_key": permission_key,
            "active": flag,
            "granted": self.has_permission(permission_key),
        }

    def is_webhook_push_enabled(self) -> bool:
        return self.is_permission_active("external_webhook_post")

    def _load_grants(self) -> None:
        # Start from safe defaults
        grants: dict[str, dict[str, Any]] = {}
        for spec in PERMISSION_CATALOG:
            if spec.default_granted:
                grants[spec.key] = {
                    "granted": True,
                    "source": "default_bounded",
                    "scope": {"hourly_limit": spec.hourly_limit},
                    "updated_at": 0.0,
                }
        raw = self.runtime.store.get_setting(self.GRANTS_SETTING_KEY)
        if raw:
            try:
                saved = json.loads(raw)
                if isinstance(saved, dict):
                    for k, v in saved.items():
                        if k in PERMISSION_BY_KEY and isinstance(v, dict):
                            grants[k] = v
            except (TypeError, json.JSONDecodeError):
                pass
        with self._lock:
            self._grants = grants
            granted_keys = [k for k, v in grants.items() if isinstance(v, dict) and v.get("granted")]
        for k in granted_keys:
            self._resolve_pending_requests_for_granted(
                k,
                note="权限已授予，自动关闭历史待审批记录",
                scope=self.get_scope(k),
            )

    def _resolve_pending_requests_for_granted(
        self,
        permission_key: str,
        *,
        note: str,
        exclude_req_id: str | None = None,
        scope: dict[str, Any] | None = None,
    ) -> int:
        resolved = 0
        for req in self.runtime.store.list_permission_requests(status="pending", limit=60):
            if req["permission_key"] != permission_key:
                continue
            if exclude_req_id and req["id"] == exclude_req_id:
                continue
            self.runtime.store.update_permission_request(
                req["id"],
                status="approved",
                decision_note=note,
                proposed_scope=scope if isinstance(scope, dict) and scope else None,
            )
            resolved += 1
        return resolved

    def _save_grants(self) -> None:
        with self._lock:
            snapshot = json.dumps(self._grants, ensure_ascii=False)
        self.runtime.store.set_setting(self.GRANTS_SETTING_KEY, snapshot)

    def has_permission(self, permission_key: str) -> bool:
        with self._lock:
            entry = self._grants.get(permission_key)
            return bool(entry and entry.get("granted"))

    def get_scope(self, permission_key: str) -> dict[str, Any]:
        with self._lock:
            entry = self._grants.get(permission_key) or {}
            scope = entry.get("scope")
            return copy.deepcopy(scope) if isinstance(scope, dict) else {}

    def set_permission(
        self,
        permission_key: str,
        granted: bool,
        scope: dict[str, Any] | None = None,
        source: str = "human_decision",
        auto_resolve_pending: bool = True,
    ) -> dict[str, Any]:
        if permission_key not in PERMISSION_BY_KEY:
            raise ValueError(f"unknown_permission:{permission_key}")
        spec = PERMISSION_BY_KEY[permission_key]
        validated_scope = self._validate_scope(permission_key, scope or {})
        merged_scope = {
            "hourly_limit": spec.hourly_limit,
            **validated_scope,
        }
        with self._lock:
            prev_active = bool((self._grants.get(permission_key) or {}).get("active", True))
            self._grants[permission_key] = {
                "granted": bool(granted),
                "active": prev_active if granted else True,
                "source": source,
                "scope": merged_scope,
                "updated_at": time.time(),
            }
            self._save_grants()
            if granted and auto_resolve_pending:
                self._resolve_pending_requests_for_granted(
                    permission_key,
                    note="已通过直接授权批准",
                    scope=merged_scope,
                )
            return copy.deepcopy(self._grants[permission_key])

    def update_permission_scope(
        self, permission_key: str, scope_patch: dict[str, Any]
    ) -> dict[str, Any]:
        if permission_key not in PERMISSION_BY_KEY:
            raise ValueError(f"unknown_permission:{permission_key}")
        with self._lock:
            existing = self._grants.get(permission_key) or {}
            merged = dict(existing.get("scope") or {})
            merged.update(scope_patch or {})
            validated = self._validate_scope(permission_key, merged)
            self._grants[permission_key] = {
                "granted": bool(existing.get("granted", PERMISSION_BY_KEY[permission_key].default_granted)),
                "active": bool(existing.get("active", True)),
                "source": existing.get("source", "human_configured"),
                "scope": validated,
                "updated_at": time.time(),
            }
            self._save_grants()
            return copy.deepcopy(self._grants[permission_key])

    def _validate_scope(
        self, permission_key: str, scope: dict[str, Any]
    ) -> dict[str, Any]:
        out = dict(scope)
        # Optional API documentation URL (SSRF-checked)
        doc_url = str(out.get("doc_url", "")).strip()
        if doc_url:
            ok, reason = is_safe_public_url(doc_url)
            if not ok:
                raise ValueError(f"unsafe_doc_url:{reason}")
            out["doc_url"] = doc_url
        elif "doc_url" in out:
            out["doc_url"] = ""

        # Optional custom JSON payload template (dict or JSON object string)
        if "payload_template" in out:
            raw_tpl = out["payload_template"]
            if raw_tpl is None or (isinstance(raw_tpl, str) and not raw_tpl.strip()):
                out["payload_template"] = None
            elif isinstance(raw_tpl, str):
                try:
                    parsed = json.loads(raw_tpl)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"invalid_payload_template_json:{exc.msg}") from exc
                if not isinstance(parsed, dict):
                    raise ValueError("payload_template_must_be_json_object")
                out["payload_template"] = parsed
            elif isinstance(raw_tpl, dict):
                out["payload_template"] = raw_tpl
            else:
                raise ValueError("payload_template_must_be_json_object")

        if permission_key == "external_webhook_post":
            url = str(out.get("webhook_url", "")).strip()
            if url:
                ok, reason = is_safe_public_url(url)
                if not ok:
                    raise ValueError(f"unsafe_webhook_url:{reason}")
                out["webhook_url"] = url
        elif permission_key == "external_api_interact":
            url = str(out.get("endpoint_url", "")).strip()
            if url:
                ok, reason = is_safe_public_url(url)
                if not ok:
                    raise ValueError(f"unsafe_endpoint_url:{reason}")
                out["endpoint_url"] = url
            domains = out.get("allowed_domains")
            if isinstance(domains, str):
                out["allowed_domains"] = [
                    d.strip().lower() for d in domains.split(",") if d.strip()
                ]
            elif isinstance(domains, list):
                out["allowed_domains"] = [
                    str(d).strip().lower() for d in domains if str(d).strip()
                ]
        return out

    # --- Safe Path Guard ---
    def resolve_safe_path(self, subdir: str, filename: str) -> Path:
        if subdir not in ALLOWED_WRITE_SUBDIRS:
            raise ValueError(f"disallowed_subdir:{subdir}")
        if not filename or "/" in filename or "\\" in filename or ".." in filename:
            raise ValueError("invalid_filename_path_traversal")
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_WRITE_EXTS:
            raise ValueError(f"disallowed_extension:{ext}")
        base = (self.workspace_dir / subdir).resolve()
        target = (base / filename).resolve()
        if not target.is_relative_to(base):
            raise ValueError("path_escapes_workspace")
        return target

    def _safe_write_file(
        self, subdir: str, filename: str, content: str, append: bool = False
    ) -> tuple[str, int]:
        target = self.resolve_safe_path(subdir, filename)
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_WORKSPACE_FILE_BYTES:
            encoded = encoded[:MAX_WORKSPACE_FILE_BYTES]
            content = encoded.decode("utf-8", errors="ignore")

        with self._lock:
            # Enforce total file count cap inside workspace (prune oldest if exceeded)
            existing_files = self._collect_workspace_paths()
            if not target.exists() and len(existing_files) >= MAX_WORKSPACE_FILES:
                dated: list[tuple[float, Path]] = []
                for p in existing_files:
                    try:
                        dated.append((p.stat().st_mtime, p))
                    except OSError:
                        continue
                dated.sort(key=lambda item: item[0])
                excess = len(dated) - MAX_WORKSPACE_FILES + 1
                if excess > 0:
                    for _mtime, p in dated[:excess]:
                        try:
                            p.unlink()
                        except OSError:
                            pass

            if append and target.exists():
                cur = target.read_text(encoding="utf-8", errors="replace")
                combined = cur + content
                if len(combined.encode("utf-8")) > MAX_WORKSPACE_FILE_BYTES:
                    # Keep tail within cap
                    combined = combined[-16000:]
                target.write_text(combined, encoding="utf-8")
                written = len(content.encode("utf-8"))
            else:
                target.write_text(content, encoding="utf-8")
                written = len(encoded)
        rel = str(target.relative_to(self.workspace_dir))
        return rel, written

    def _collect_workspace_paths(self) -> list[Path]:
        files: list[Path] = []
        for sub in ALLOWED_WRITE_SUBDIRS:
            d = self.workspace_dir / sub
            if not d.exists():
                continue
            for p in d.iterdir():
                if p.is_file() and not p.is_symlink() and p.suffix.lower() in ALLOWED_WRITE_EXTS:
                    files.append(p)
        return files

    def list_workspace_files(self, limit: int = 30) -> list[dict[str, Any]]:
        files = sorted(
            self._collect_workspace_paths(),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]
        out: list[dict[str, Any]] = []
        for p in files:
            st = p.stat()
            out.append(
                {
                    "path": str(p.relative_to(self.workspace_dir)),
                    "subdir": p.parent.name,
                    "name": p.name,
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                }
            )
        return out

    def read_workspace_file(self, rel_path: str) -> dict[str, Any] | None:
        clean = rel_path.strip().lstrip("/")
        parts = Path(clean).parts
        if len(parts) != 2:
            raise ValueError("invalid_workspace_path")
        target = self.resolve_safe_path(parts[0], parts[1])
        if not target.exists() or not target.is_file():
            return None
        text = target.read_text(encoding="utf-8", errors="replace")
        return {
            "path": str(target.relative_to(self.workspace_dir)),
            "size_bytes": target.stat().st_size,
            "mtime": target.stat().st_mtime,
            "content": text[:MAX_WORKSPACE_FILE_BYTES],
        }

    # --- Autonomous Permission Requesting (Human-in-the-Loop Escalation) ---
    def evaluate_permission_needs(
        self,
        age_years: float,
        force: bool = False,
        target_key: str | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        if not force and (now - self._last_req_ts) < self.auto_request_cooldown_sec:
            return None

        stage_lvl = _stage_level_for_age(age_years)
        existing = self.runtime.store.list_permission_requests(limit=60)
        pending_keys = {r["permission_key"] for r in existing if r["status"] == "pending"}
        recent_denied = {
            r["permission_key"]
            for r in existing
            if r["status"] == "denied" and (now - float(r.get("decided_at") or r["created_at"])) < 3600.0
        }

        outputs = self.runtime.store.list_outputs(limit=15)
        explorations = self.runtime.store.list_organism_explorations(limit=12)
        actions = self.runtime.store.list_organism_actions(limit=12)

        candidates: list[tuple[str, str, dict[str, Any]]] = []
        if not self.has_permission("external_webhook_post") and (stage_lvl >= 2 or force):
            rationale = (
                f"当前生命体已演化至 {age_years:.1f} 岁（L{stage_lvl}），累计产出 {len(outputs)} 条近期用户摘要/告警；"
                "希望获得白名单 Webhook 推送权限，在检测到高优 AI/安全事件时主动通知人类。"
            )
            candidates.append(
                (
                    "external_webhook_post",
                    rationale,
                    {"webhook_url": "", "hourly_limit": 12, "method": "POST"},
                )
            )
        if not self.has_permission("workspace_script_draft") and (stage_lvl >= 3 or force):
            rationale = (
                f"近期已完成 {len(explorations)} 次跨站外部探索，面对多格式数据希望在受限工作区 scripts/ "
                "起草可复用的 Python 清洗脚本草稿（只写盘，不自动执行，供人类审阅）。"
            )
            candidates.append(
                (
                    "workspace_script_draft",
                    rationale,
                    {"subdir": "scripts", "auto_execute": False, "hourly_limit": 6},
                )
            )
        if not self.has_permission("external_api_interact") and (stage_lvl >= 4 or force):
            rationale = (
                f"生命体已达 L{stage_lvl} 跨站认知阶段，希望能向人类指定白名单公开 API 发起有限的只读/结构化交互请求，"
                "以验证假设并形成主动推理闭环。"
            )
            candidates.append(
                (
                    "external_api_interact",
                    rationale,
                    {"endpoint_url": "", "allowed_domains": [], "hourly_limit": 10},
                )
            )
        if not self.has_permission("elevated_host_bridge") and (stage_lvl >= 5 or force):
            rationale = (
                f"已执行 {len(actions)} 次受限内部写入，希望开启高阶协作桥权限，将高置信度行动卡片导出到 "
                "organism_workspace/bridge/*.json 供宿主机工作流接入。"
            )
            candidates.append(
                (
                    "elevated_host_bridge",
                    rationale,
                    {"subdir": "bridge", "format": "json", "hourly_limit": 8},
                )
            )

        if target_key:
            candidates = [c for c in candidates if c[0] == target_key]
            if not candidates and target_key in PERMISSION_BY_KEY and not self.has_permission(target_key):
                spec = PERMISSION_BY_KEY[target_key]
                candidates.append(
                    (
                        target_key,
                        f"生命体（{age_years:.1f} 岁）在执行任务时触发了更高权限需求：{spec.title_zh}，请人类审批。",
                        {"hourly_limit": spec.hourly_limit},
                    )
                )

        for perm_key, rationale, scope in candidates:
            if perm_key in pending_keys:
                continue
            if not force and perm_key in recent_denied:
                continue
            spec = PERMISSION_BY_KEY[perm_key]
            req_id = f"preq_{uuid.uuid4().hex[:10]}"
            rec = self.runtime.store.create_permission_request(
                req_id=req_id,
                permission_key=perm_key,
                title=spec.title_zh,
                risk_level=spec.risk_level,
                rationale=rationale,
                proposed_scope=scope,
                status="pending",
            )
            self._last_req_ts = now
            self._emit_agency_signal(
                "env.agency.permission_requested",
                {
                    "request_id": req_id,
                    "permission_key": perm_key,
                    "title": spec.title_zh,
                    "risk_level": spec.risk_level,
                    "rationale": rationale,
                },
            )
            return rec
        return None

    def decide_request(
        self,
        req_id: str,
        approve: bool,
        note: str = "",
        scope_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            req = self.runtime.store.get_permission_request(req_id)
            if req is None:
                raise ValueError("permission_request_not_found")
            perm_key = req["permission_key"]
            merged_scope = dict(req.get("proposed_scope") or {})
            if isinstance(scope_override, dict):
                merged_scope.update(scope_override)

            if approve:
                validated = self._validate_scope(perm_key, merged_scope)
                self.set_permission(
                    perm_key,
                    granted=True,
                    scope=validated,
                    source="human_approved",
                    auto_resolve_pending=False,
                )
                updated = self.runtime.store.update_permission_request(
                    req_id,
                    status="approved",
                    decision_note=note or "人类已批准",
                    proposed_scope=validated,
                )
                self._resolve_pending_requests_for_granted(
                    perm_key,
                    note=note or "同类申请已批准，自动合并关闭",
                    exclude_req_id=req_id,
                    scope=validated,
                )
            else:
                updated = self.runtime.store.update_permission_request(
                    req_id,
                    status="denied",
                    decision_note=note or "人类已拒绝",
                )

        self._emit_agency_signal(
            "env.agency.permission_decided",
            {
                "request_id": req_id,
                "permission_key": perm_key,
                "decision": "approved" if approve else "denied",
                "note": note,
            },
        )
        return updated or {}

    def revoke_permission(self, permission_key: str, note: str = "") -> dict[str, Any]:
        if permission_key not in PERMISSION_BY_KEY:
            raise ValueError(f"unknown_permission:{permission_key}")
        with self._lock:
            self.set_permission(permission_key, granted=False, scope={}, source="human_revoked")
            # Mark previously approved requests for this key as revoked
            for req in self.runtime.store.list_permission_requests(limit=60):
                if req["permission_key"] == permission_key and req["status"] == "approved":
                    self.runtime.store.update_permission_request(
                        req["id"],
                        status="revoked",
                        decision_note=note or "人类已撤回权限",
                    )
        self._emit_agency_signal(
            "env.agency.permission_revoked",
            {"permission_key": permission_key, "note": note},
        )
        return {"permission_key": permission_key, "granted": False}

    # --- Autonomous API Documentation Discovery & Schema Learning ---
    def _default_http_get(self, url: str) -> tuple[int, str, str]:
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"blocked_unsafe_doc_url:{reason}")
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "User-Agent": "Genesis-Organism/1.0 (+api-doc-learner)",
                "Accept": "application/json, text/markdown, text/plain, text/html;q=0.9",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                status = int(getattr(resp, "status", 200))
                ctype = str(resp.headers.get("Content-Type", ""))
                body = resp.read(256 * 1024).decode("utf-8", errors="replace")
                return status, ctype, body
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read(4096).decode("utf-8", errors="replace")
            except Exception:
                pass
            return int(exc.code), "", err_body

    def _resolve_ref(self, doc: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(schema, dict):
            return {}
        ref = schema.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return schema
        cur: Any = doc
        for part in ref[2:].split("/"):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return schema
        return cur if isinstance(cur, dict) else schema

    def _placeholder_for_field(self, name: str, prop_schema: dict[str, Any]) -> Any:
        low = name.lower()
        ptype = str(prop_schema.get("type", "string")).lower()
        enum_vals = prop_schema.get("enum")
        if isinstance(enum_vals, list) and enum_vals:
            return enum_vals[0]
        if "example" in prop_schema:
            return prop_schema["example"]
        if "default" in prop_schema:
            return prop_schema["default"]
        if ptype in ("integer", "number"):
            if "age" in low:
                return "{{age_years}}"
            if "ts" in low or "time" in low:
                return "{{ts}}"
            return 1
        if ptype == "boolean":
            return True
        if ptype == "array":
            return "{{highlights}}"
        if ptype == "object":
            return {"organism": "{{organism}}", "age_years": "{{age_years}}", "summary": "{{summary}}"}
        # Smart semantic binding for string fields
        if "event_id" in low or low == "id":
            return "lf-{{ts}}"
        if low == "stage":
            return "{{stage}}"
        if low == "mode":
            return "verify"
        if any(k in low for k in ("hypothesis", "query", "question", "prompt")):
            return "{{title}}: {{summary}}"
        if any(k in low for k in ("context",)):
            return "{{note}}"
        if any(k in low for k in ("event", "type", "action", "kind")):
            return "{{event_type}}"
        if any(k in low for k in ("title", "subject", "headline")):
            return "{{title}}"
        if any(k in low for k in ("msg", "message", "content", "body", "text", "summary", "desc", "note")):
            return "{{summary}}"
        if any(k in low for k in ("sev", "level", "priority")):
            return "{{severity}}"
        if any(k in low for k in ("org", "agent", "sender", "source", "lifeform", "name", "from")):
            return "{{organism}}"
        if any(k in low for k in ("status", "state")):
            return "{{status}}"
        return "{{summary}}"

    def _parse_openapi_doc(
        self, doc: dict[str, Any], target_path: str
    ) -> dict[str, Any] | None:
        paths = doc.get("paths")
        if not isinstance(paths, dict) or not paths:
            return None
        # Match exact path, suffix path, or closest path with POST/PUT
        norm_target = target_path.rstrip("/")
        matched_path = None
        for p in paths.keys():
            np = str(p).rstrip("/")
            if np == norm_target or (norm_target and (norm_target.endswith(np) or np.endswith(norm_target))):
                matched_path = p
                break
        if matched_path is None:
            # Fallback to first path with POST
            for p, ops in paths.items():
                if isinstance(ops, dict) and ("post" in ops or "put" in ops):
                    matched_path = p
                    break
        if matched_path is None:
            return None

        ops = paths.get(matched_path) or {}
        method = "post" if "post" in ops else ("put" in ops and "put") or next(iter(ops.keys()), "post")
        op = ops.get(method) or {}
        schema: dict[str, Any] = {}
        # OpenAPI 3.x requestBody
        rb = op.get("requestBody")
        if isinstance(rb, dict):
            rb = self._resolve_ref(doc, rb)
            content = rb.get("content") or {}
            app_json = content.get("application/json") or next(iter(content.values()), {})
            if isinstance(app_json, dict) and isinstance(app_json.get("schema"), dict):
                schema = self._resolve_ref(doc, app_json["schema"])
        # Swagger 2.x body parameter
        if not schema and isinstance(op.get("parameters"), list):
            for param in op["parameters"]:
                if isinstance(param, dict) and param.get("in") == "body" and isinstance(param.get("schema"), dict):
                    schema = self._resolve_ref(doc, param["schema"])
                    break

        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = list(schema.get("required") or [])
        tpl: dict[str, Any] = {}
        for fname, fschema in props.items():
            resolved = self._resolve_ref(doc, fschema) if isinstance(fschema, dict) else {}
            tpl[fname] = self._placeholder_for_field(fname, resolved)
        for req_f in required:
            if req_f not in tpl:
                tpl[req_f] = self._placeholder_for_field(req_f, {})
        if not tpl:
            return None
        return {
            "format": "openapi",
            "matched_path": str(matched_path),
            "method": str(method).upper(),
            "required_fields": required,
            "fields": list(tpl.keys()),
            "payload_template": tpl,
            "summary": op.get("summary") or op.get("description") or f"OpenAPI {method.upper()} {matched_path}",
        }

    def _discover_openapi_links_in_html(self, base_url: str, html: str) -> list[str]:
        found: list[str] = []
        # Match href="...openapi.json", url: "...swagger.json", etc.
        for m in re.finditer(
            r"""(?:href|src|url)\s*[:=]\s*["']([^"']*(?:openapi|swagger|api-docs)[^"']*\.json[^"']*)["']""",
            html,
            flags=re.I,
        ):
            abs_u = urllib.parse.urljoin(base_url, m.group(1).strip())
            ok, _ = is_safe_public_url(abs_u)
            if ok and abs_u not in found:
                found.append(abs_u)
        return found[:4]

    def _parse_embedded_json_scripts(
        self, html: str, target_path: str
    ) -> dict[str, Any] | None:
        norm_target = target_path.rstrip("/").lower()
        for m in re.finditer(
            r"""<script[^>]+type=["']application/json["'][^>]*>(.*?)</script>""",
            html,
            flags=re.S | re.I,
        ):
            raw = m.group(1).strip()
            if not raw:
                continue
            try:
                jdoc = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(jdoc, dict):
                continue
            # Direct OpenAPI inside script tag
            oa = self._parse_openapi_doc(jdoc, target_path)
            if oa is not None:
                return oa
            # Custom grouped endpoints doc (e.g., groups[].endpoints[].request_example)
            endpoints: list[dict[str, Any]] = []
            if isinstance(jdoc.get("endpoints"), list):
                endpoints.extend(e for e in jdoc["endpoints"] if isinstance(e, dict))
            for g in (jdoc.get("groups") or []):
                if isinstance(g, dict) and isinstance(g.get("endpoints"), list):
                    endpoints.extend(e for e in g["endpoints"] if isinstance(e, dict))
            for ep in endpoints:
                ep_path = str(ep.get("path", "")).rstrip("/").lower()
                ep_method = str(ep.get("method", "POST")).upper()
                req_ex = ep.get("request_example")
                if not isinstance(req_ex, dict) or not req_ex:
                    continue
                if ep_method in ("POST", "PUT", "PATCH") and (
                    ep_path == norm_target
                    or (norm_target and (norm_target.endswith(ep_path) or ep_path.endswith(norm_target)))
                ):
                    tpl: dict[str, Any] = {}
                    for k, v in req_ex.items():
                        if isinstance(v, bool):
                            tpl[k] = v
                        elif isinstance(v, (int, float)):
                            tpl[k] = "{{age_years}}" if "age" in k.lower() else v
                        elif isinstance(v, list):
                            tpl[k] = v
                        elif isinstance(v, dict):
                            tpl[k] = v
                        else:
                            # Keep short enum-like literals (e.g. mode="verify", type="ai_event") or bind semantic placeholders
                            if k.lower() in ("mode", "url"):
                                tpl[k] = v
                            elif k.lower() == "type":
                                tpl[k] = "ai_event"
                            else:
                                tpl[k] = self._placeholder_for_field(k, {"type": "string"})
                    return {
                        "format": "embedded_api_docs_json",
                        "matched_path": str(ep.get("path", target_path)),
                        "method": ep_method,
                        "required_fields": list(tpl.keys()),
                        "fields": list(tpl.keys()),
                        "payload_template": tpl,
                        "summary": str(ep.get("summary") or f"从嵌入文档匹配 {ep_method} {ep.get('path')}"),
                    }
        return None

    def _parse_text_doc(
        self, text: str, target_path: str
    ) -> dict[str, Any] | None:
        # Strip HTML tags if HTML
        clean = re.sub(r"<script[^>]*>.*?</script>", " ", text, flags=re.S | re.I)
        clean = re.sub(r"<style[^>]*>.*?</style>", " ", clean, flags=re.S | re.I)
        clean = re.sub(r"<[^>]+>", "\n", clean)
        clean = re.sub(r"\n{3,}", "\n\n", clean)

        # Prefer text window around target path basename (e.g. "webhook" or "interact")
        tail = (target_path.rstrip("/").split("/")[-1] or "").lower()
        search_area = clean
        if tail and tail in clean.lower():
            idx = clean.lower().find(tail)
            search_area = clean[max(0, idx - 300) : min(len(clean), idx + 3500)]

        # 1) Extract JSON object examples directly from the doc
        candidates: list[dict[str, Any]] = []
        for m in re.finditer(r"\{[^{}]{8,1200}\}", search_area):
            chunk = m.group(0)
            try:
                obj = json.loads(chunk)
                if isinstance(obj, dict) and obj:
                    candidates.append(obj)
            except json.JSONDecodeError:
                continue
        if candidates:
            # Prefer largest structured JSON example
            best = max(candidates, key=lambda d: len(d))
            tpl = {
                k: (
                    v
                    if isinstance(v, (int, float, bool))
                    else self._placeholder_for_field(k, {"type": "array" if isinstance(v, list) else ("object" if isinstance(v, dict) else "string")})
                )
                for k, v in best.items()
            }
            return {
                "format": "doc_json_example",
                "matched_path": target_path or "/",
                "method": "POST",
                "required_fields": list(tpl.keys()),
                "fields": list(tpl.keys()),
                "payload_template": tpl,
                "summary": f"从文档 JSON 示例中自动提取了 {len(tpl)} 个请求字段",
            }
        return None

    def learn_api_schema(
        self,
        permission_key: str,
        doc_url: str | None = None,
        llm_extract_fn: Callable[[str], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        """Autonomously fetch and learn an API/Webhook's request schema from:
        1) User-provided doc_url (OpenAPI/Swagger JSON, Markdown, or HTML);
        2) Standard OpenAPI/Swagger endpoints on the target host;
        3) Optional LLM Exocortex extraction for unstructured human docs."""
        if permission_key not in ("external_webhook_post", "external_api_interact"):
            raise ValueError(f"permission_does_not_use_api_docs:{permission_key}")
        scope = self.get_scope(permission_key)
        target_url = str(
            scope.get("webhook_url" if permission_key == "external_webhook_post" else "endpoint_url", "")
        ).strip()
        target_path = urllib.parse.urlparse(target_url).path if target_url else ""

        probe_urls: list[str] = []
        chosen_doc_url = (doc_url or scope.get("doc_url") or "").strip()
        if chosen_doc_url:
            ok, reason = is_safe_public_url(chosen_doc_url)
            if not ok:
                raise ValueError(f"unsafe_doc_url:{reason}")
            probe_urls.append(chosen_doc_url)
        if target_url:
            pu = urllib.parse.urlparse(target_url)
            origin = f"{pu.scheme}://{pu.netloc}"
            for suffix in ("/openapi.json", "/swagger.json", "/api/openapi.json", "/docs", "/api-docs"):
                cand = origin + suffix
                if cand not in probe_urls:
                    probe_urls.append(cand)

        if not probe_urls:
            return {"ok": False, "error": "no_doc_url_or_target_url_configured"}

        tried: list[dict[str, Any]] = []
        learned: dict[str, Any] | None = None
        source_used = ""
        last_doc_text = ""

        visited: set[str] = set()
        queue_urls = list(probe_urls)
        while queue_urls and len(visited) < 10:
            u = queue_urls.pop(0)
            if u in visited:
                continue
            visited.add(u)
            try:
                status, ctype, body = self._http_get_fn(u)
            except Exception as exc:
                tried.append({"url": u, "status": 0, "error": str(exc)[:120]})
                continue
            tried.append({"url": u, "status": status, "bytes": len(body)})
            if not (200 <= status < 300) or not body.strip():
                continue
            last_doc_text = body[:12000]
            # Try JSON OpenAPI/Swagger first
            stripped = body.lstrip()
            if stripped.startswith("{") or "json" in ctype.lower():
                try:
                    jdoc = json.loads(body)
                    if isinstance(jdoc, dict):
                        learned = self._parse_openapi_doc(jdoc, target_path)
                        if learned is None and "payload_template" in jdoc and isinstance(jdoc["payload_template"], dict):
                            learned = {
                                "format": "direct_schema_json",
                                "matched_path": target_path or "/",
                                "method": "POST",
                                "required_fields": list(jdoc["payload_template"].keys()),
                                "fields": list(jdoc["payload_template"].keys()),
                                "payload_template": jdoc["payload_template"],
                                "summary": "直接从文档 JSON 读取请求模板",
                            }
                except json.JSONDecodeError:
                    learned = None
            # For HTML doc pages: first check embedded <script type="application/json">, then discover linked openapi.json!
            if learned is None and ("<html" in body[:500].lower() or "<script" in body.lower()):
                linked = self._discover_openapi_links_in_html(u, body)
                for lu in reversed(linked):
                    if lu not in visited and lu not in queue_urls:
                        queue_urls.insert(0, lu)
                learned = self._parse_embedded_json_scripts(body, target_path)
            if learned is None:
                learned = self._parse_text_doc(body, target_path)
            if learned is None and llm_extract_fn is not None and len(body) > 40:
                try:
                    llm_tpl = llm_extract_fn(
                        f"目标接口路径: {target_path or target_url}\n文档片段:\n{body[:4500]}"
                    )
                    if isinstance(llm_tpl, dict) and llm_tpl:
                        learned = {
                            "format": "llm_exocortex_extracted",
                            "matched_path": target_path or "/",
                            "method": "POST",
                            "required_fields": list(llm_tpl.keys()),
                            "fields": list(llm_tpl.keys()),
                            "payload_template": llm_tpl,
                            "summary": f"通过 LLM 外脑阅读文档提取了 {len(llm_tpl)} 个字段模板",
                        }
                except Exception:
                    pass
            if learned is not None:
                source_used = u
                break

        if learned is None:
            return {
                "ok": False,
                "error": "could_not_extract_schema_from_docs",
                "tried": tried,
                "doc_excerpt": last_doc_text[:300],
            }

        learned["doc_source"] = source_used
        learned["learned_at"] = time.time()
        patch: dict[str, Any] = {"learned_schema": learned}
        if chosen_doc_url:
            patch["doc_url"] = chosen_doc_url
        self.update_permission_scope(permission_key, patch)
        self._emit_agency_signal(
            "env.agency.api_doc_learned",
            {
                "permission_key": permission_key,
                "doc_source": source_used,
                "fields": learned.get("fields", []),
                "format": learned.get("format"),
            },
        )
        return {"ok": True, "permission_key": permission_key, "learned_schema": learned, "tried": tried}

    def _render_template_value(self, val: Any, ctx: dict[str, Any]) -> Any:
        if isinstance(val, str):
            if val == "{{highlights}}":
                return ctx["highlights"]
            if val == "{{age_years}}":
                return ctx["age_years"]
            if val == "{{ts}}":
                return ctx["ts"]
            out = val
            for k, v in ctx.items():
                if isinstance(v, (str, int, float)):
                    out = out.replace("{{" + k + "}}", str(v))
            return out
        if isinstance(val, dict):
            return {k: self._render_template_value(v, ctx) for k, v in val.items()}
        if isinstance(val, list):
            return [self._render_template_value(x, ctx) for x in val]
        return val

    def _build_external_payload(
        self,
        permission_key: str,
        age_years: float,
        custom_note: str,
        ts: float,
        default_payload: dict[str, Any],
        is_test: bool = False,
        action_id: str = "",
    ) -> dict[str, Any]:
        scope = self.get_scope(permission_key)
        tpl = scope.get("payload_template")
        if not isinstance(tpl, dict):
            learned = scope.get("learned_schema")
            if isinstance(learned, dict) and isinstance(learned.get("payload_template"), dict):
                tpl = learned["payload_template"]
        if not isinstance(tpl, dict) or not tpl:
            return default_payload

        if is_test and permission_key == "external_webhook_post":
            stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            tag = (action_id[-6:] if action_id else f"{int(ts) % 1000000:06d}")
            test_title = f"[测试消息 · Webhook 连通性验证 #{tag}] 造物推送通道测试"
            test_summary = (
                f"这是一条由人类手动触发的 Webhook 测试消息（非生物体真实产出，仅用于验证通道连通性）。"
                f"时间: {stamp} · 测试编号: {action_id or tag}"
                + (f" · 备注: {custom_note}" if custom_note else "")
            )
            ctx: dict[str, Any] = {
                "title": test_title[:120],
                "summary": test_summary[:260],
                "note": test_summary[:240],
                "age_years": round(age_years, 2),
                "organism": "造物·测试探针 (Webhook Test)",
                "event_type": "webhook_test",
                "severity": "info",
                "stage": f"L{_stage_level_for_age(age_years)}",
                "status": "test",
                "ts": f"{int(ts)}_{tag}",
                "highlights": [],
                "feedback_hint": "本条为手动测试消息，无需进行能量奖惩反馈。",
            }
            rendered = self._render_template_value(tpl, ctx)
            if isinstance(rendered, dict):
                if isinstance(rendered.get("tags"), list):
                    rendered["tags"] = ["Webhook测试", "连通性验证"]
                if "url" in rendered and str(rendered.get("url", "")).startswith("https://example.com"):
                    rendered["url"] = ""
            return rendered

        outputs = self.runtime.store.list_outputs(limit=3)
        top_title = _out_field(outputs[0], "title", "造物生命体实时状态汇报") if outputs else "造物生命体实时状态汇报"
        top_body = _out_field(outputs[0], "body", "") if outputs else ""
        top_sev = _out_field(outputs[0], "severity", "info") if outputs else "info"
        ctx = {
            "title": str(top_title)[:120],
            "summary": (custom_note or str(top_body) or "造物 · Genesis 生命体实时主动汇报")[:260],
            "note": (custom_note or "造物 · Genesis 生命体主动情报交互")[:240],
            "age_years": round(age_years, 2),
            "organism": "造物·元祖智胞体 (Genesis Prime)",
            "event_type": "organism_update" if permission_key == "external_webhook_post" else "organism_interact",
            "severity": str(top_sev),
            "stage": f"L{_stage_level_for_age(age_years)}",
            "status": "alive",
            "ts": int(ts),
            "highlights": [
                {
                    "output_id": _out_field(o, "output_id") or _out_field(o, "id"),
                    "trace_id": _out_field(o, "trace_id"),
                    "title": _out_field(o, "title"),
                    "severity": _out_field(o, "severity"),
                    "topic": _out_field(o, "topic"),
                }
                for o in outputs
            ],
            "feedback_hint": (
                "如本条对你有用，请回复 +1；无用/噪音请回复 -1，并附上对应 output_id，"
                "我们会将其转化为细胞能量奖惩。"
            ),
        }
        return self._render_template_value(tpl, ctx)

    # --- Real Bounded Action Execution + Active Inference Loop ---
    def _default_http_post(self, url: str, payload: dict[str, Any]) -> tuple[int, str]:
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"blocked_unsafe_url:{reason}")
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "Genesis-Organism/1.0 (+bounded-agency)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                status = int(getattr(resp, "status", 200))
                body = resp.read(4096).decode("utf-8", errors="replace")
                return status, body
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read(4096).decode("utf-8", errors="replace")
            except Exception:
                pass
            return int(exc.code), err_body

    def execute_action(
        self,
        action_type: str = "auto",
        age_years: float = 0.0,
        force: bool = False,
        custom_note: str = "",
        llm_extract_fn: Callable[[str], dict[str, Any] | None] | None = None,
        is_test: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        if not self.enabled and not force:
            return {"ok": False, "skipped_reason": "agency_disabled"}
        if not force and (now - self._last_act_ts) < self.auto_act_cooldown_sec:
            return {"ok": True, "skipped_reason": "action_cooldown"}

        # Pick an autonomous action if "auto" (cycles across local writes + BOTH webhook_post & external_api!)
        chosen = action_type
        if chosen == "auto":
            stats = self.runtime.store.organism_action_stats()
            cycle = stats["total_actions"] % 5
            if cycle == 0:
                chosen = "write_note"
            elif cycle == 1:
                chosen = "write_artifact"
            elif cycle == 2:
                chosen = "write_journal"
            elif cycle == 3:
                if self.has_permission("external_webhook_post") and self.get_scope(
                    "external_webhook_post"
                ).get("webhook_url"):
                    chosen = "webhook_post"
                elif self.has_permission("elevated_host_bridge") and self.is_permission_active("elevated_host_bridge"):
                    chosen = "host_bridge"
                else:
                    chosen = "write_note"
            else:
                if (
                    self.has_permission("external_api_interact")
                    and self.is_permission_active("external_api_interact")
                    and self.get_scope("external_api_interact").get("endpoint_url")
                ):
                    chosen = "external_api"
                elif self.has_permission("external_webhook_post") and self.get_scope(
                    "external_webhook_post"
                ).get("webhook_url"):
                    chosen = "webhook_post"
                else:
                    chosen = "write_note"

            # If the auto-picked non-webhook action is paused by its switch, fall back to an active local write
            auto_perm = ACTION_TO_PERMISSION.get(chosen)
            if auto_perm and auto_perm != "external_webhook_post" and not self.is_permission_active(auto_perm):
                fallback = next(
                    (
                        a
                        for a in ("write_note", "write_artifact", "write_journal")
                        if self.has_permission(ACTION_TO_PERMISSION[a])
                        and self.is_permission_active(ACTION_TO_PERMISSION[a])
                    ),
                    None,
                )
                if fallback is None:
                    return {"ok": True, "skipped_reason": "all_actions_paused"}
                chosen = fallback

        perm_key = ACTION_TO_PERMISSION.get(chosen)
        if perm_key is None:
            raise ValueError(f"unknown_action_type:{chosen}")

        action_id = f"act_{uuid.uuid4().hex[:10]}"

        if not self.has_permission(perm_key):
            req = self.evaluate_permission_needs(
                age_years=age_years, force=True, target_key=perm_key
            )
            self.runtime.store.record_organism_action(
                action_id=action_id,
                permission_key=perm_key,
                action_type=chosen,
                target=perm_key,
                summary=f"尝试执行 {chosen} 但未获人类授权，已拦截并提交审批请求",
                status="blocked",
                outcome="permission_required",
                bytes_written=0,
                details={"request_id": req.get("id") if req else None},
                ts=now,
            )
            return {
                "ok": False,
                "status": "blocked",
                "action_id": action_id,
                "action_type": chosen,
                "permission_key": perm_key,
                "error": "permission_required",
                "permission_request": req,
            }

        if perm_key != "external_webhook_post" and not self.is_permission_active(perm_key):
            spec = PERMISSION_BY_KEY[perm_key]
            summary = f"{spec.title_zh} 开关已关闭，已跳过执行"
            self.runtime.store.record_organism_action(
                action_id=action_id,
                permission_key=perm_key,
                action_type=chosen,
                target=perm_key,
                summary=summary,
                status="blocked",
                outcome="paused_by_switch",
                bytes_written=0,
                ts=now,
            )
            return {
                "ok": True,
                "status": "paused_by_switch",
                "action_id": action_id,
                "action_type": chosen,
                "permission_key": perm_key,
                "summary": summary,
            }

        self._last_act_ts = now
        try:
            if chosen == "write_note":
                res = self._act_write_note(action_id, age_years, custom_note, now)
            elif chosen == "write_journal":
                res = self._act_write_journal(action_id, age_years, custom_note, now)
            elif chosen == "write_artifact":
                res = self._act_write_artifact(action_id, age_years, now)
            elif chosen == "script_draft":
                res = self._act_script_draft(action_id, age_years, now)
            elif chosen == "host_bridge":
                res = self._act_host_bridge(action_id, age_years, now)
            elif chosen == "webhook_post":
                res = self._act_webhook_post(
                    action_id,
                    age_years,
                    custom_note,
                    now,
                    llm_extract_fn=llm_extract_fn,
                    is_test=is_test,
                )
            elif chosen == "external_api":
                res = self._act_external_api(
                    action_id, age_years, custom_note, now, llm_extract_fn=llm_extract_fn
                )
            else:
                raise ValueError(f"unsupported_action:{chosen}")
        except Exception as exc:
            self.runtime.store.record_organism_action(
                action_id=action_id,
                permission_key=perm_key,
                action_type=chosen,
                target="",
                summary=f"执行 {chosen} 失败：{exc}",
                status="error",
                outcome=str(exc)[:300],
                bytes_written=0,
                ts=now,
            )
            return {
                "ok": False,
                "status": "error",
                "action_id": action_id,
                "action_type": chosen,
                "error": str(exc),
            }

        # Active inference feedback loop: emit real action outcome onto SignalBus
        self._emit_agency_signal(
            "env.action.outcome",
            {
                "action_id": action_id,
                "action_type": chosen,
                "permission_key": perm_key,
                "target": res.get("target", ""),
                "status": res.get("status", "ok"),
                "bytes_written": res.get("bytes_written", 0),
                "summary": res.get("summary", ""),
            },
        )
        return res

    def _act_write_note(
        self, action_id: str, age_years: float, custom_note: str, ts: float
    ) -> dict[str, Any]:
        outputs = self.runtime.store.list_outputs(limit=8)
        explorations = self.runtime.store.list_organism_explorations(limit=6)
        morph = morphology_for_age(age_years)
        stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = _safe_filename(f"brief_{stamp}.md")

        lines = [
            f"# Smart-Cell 生命体情报简报 ({stamp} UTC)",
            "",
            f"- **生物年龄**：{age_years:.2f} 岁（形态：{morph.name_zh} / {morph.code}）",
            f"- **存活单元**：{len(self.runtime.store.list_cells(status='alive'))} 个",
        ]
        if custom_note:
            lines.extend(["", f"> 人类/当前意图备注：{custom_note}"])
        lines.extend(["", "## 近期核心产出"])
        if outputs:
            for o in outputs[:6]:
                lines.append(
                    f"- **[{_out_field(o, 'topic')}] {_out_field(o, 'title')}**：{str(_out_field(o, 'body', ''))[:160]}"
                )
        else:
            lines.append("- 暂无新产出，持续监听信息流中。")
        lines.extend(["", "## 近期互联网远征摘要"])
        if explorations:
            for ex in explorations[:5]:
                lines.append(
                    f"- **L{ex.get('level')} {ex.get('action_type')}** (`{ex.get('query') or '-'}`)：{ex.get('summary')}"
                )
        else:
            lines.append("- 尚未记录外探活动。")

        rel, written = self._safe_write_file("notes", fname, "\n".join(lines) + "\n")
        summary = f"已合成并写入受限知识简报 {rel}（{written} 字节，涵盖 {len(outputs)} 条产出与 {len(explorations)} 次外探）"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key="write_knowledge_note",
            action_type="write_note",
            target=rel,
            summary=summary,
            status="ok",
            outcome=f"written:{rel}",
            bytes_written=written,
            details={"outputs_included": len(outputs), "explorations_included": len(explorations)},
            ts=ts,
        )
        return {
            "ok": True,
            "status": "ok",
            "action_id": action_id,
            "action_type": "write_note",
            "target": rel,
            "bytes_written": written,
            "summary": summary,
        }

    def _act_write_journal(
        self, action_id: str, age_years: float, custom_note: str, ts: float
    ) -> dict[str, Any]:
        morph = morphology_for_age(age_years)
        alive = self.runtime.store.list_cells(status="alive")
        ts_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        entry = (
            f"\n### [{ts_str}] {morph.name_zh} · {age_years:.2f} 岁\n"
            f"- 体内活细胞/组织/器官总数：{len(alive)}（器官 {sum(1 for c in alive if c.tier == 'organ')}，"
            f"组织 {sum(1 for c in alive if c.tier == 'tissue')}，单细胞 {sum(1 for c in alive if c.tier == 'cell')}）\n"
            f"- 自省记录：{custom_note or '保持信息营养摄取与代谢稳态，持续探索外部高熵知识海域。'}\n"
        )
        rel, written = self._safe_write_file(
            "journal", "organism_journal.md", entry, append=True
        )
        summary = f"已追加生命体演化自省日记至 {rel}（+{written} 字节）"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key="write_memory_journal",
            action_type="write_journal",
            target=rel,
            summary=summary,
            status="ok",
            outcome=f"appended:{rel}",
            bytes_written=written,
            ts=ts,
        )
        return {
            "ok": True,
            "status": "ok",
            "action_id": action_id,
            "action_type": "write_journal",
            "target": rel,
            "bytes_written": written,
            "summary": summary,
        }

    def _act_write_artifact(
        self, action_id: str, age_years: float, ts: float
    ) -> dict[str, Any]:
        morph = morphology_for_age(age_years)
        alive = self.runtime.store.list_cells(status="alive")
        outputs = self.runtime.store.list_outputs(limit=12)
        explorations = self.runtime.store.list_organism_explorations(limit=10)
        doc = {
            "generated_at": ts,
            "age_years": round(age_years, 2),
            "morphology": morph.code,
            "alive_units": [
                {
                    "name": c.name,
                    "tier": c.tier,
                    "generation": c.generation,
                    "energy": round(c.energy, 2),
                }
                for c in alive
            ],
            "recent_outputs": [
                {
                    "id": _out_field(o, "output_id") or _out_field(o, "id"),
                    "topic": _out_field(o, "topic"),
                    "title": _out_field(o, "title"),
                    "severity": _out_field(o, "severity"),
                }
                for o in outputs[:8]
            ],
            "recent_explorations": [
                {
                    "level": e.get("level"),
                    "action_type": e.get("action_type"),
                    "query": e.get("query"),
                    "signals_emitted": e.get("signals_emitted"),
                }
                for e in explorations[:6]
            ],
        }
        rel, written = self._safe_write_file(
            "artifacts",
            "intel_index.json",
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
        )
        summary = f"已更新结构化情报索引 {rel}（{written} 字节，索引 {len(outputs)} 条产出）"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key="write_structured_artifact",
            action_type="write_artifact",
            target=rel,
            summary=summary,
            status="ok",
            outcome=f"written:{rel}",
            bytes_written=written,
            ts=ts,
        )
        return {
            "ok": True,
            "status": "ok",
            "action_id": action_id,
            "action_type": "write_artifact",
            "target": rel,
            "bytes_written": written,
            "summary": summary,
        }

    def _act_script_draft(
        self, action_id: str, age_years: float, ts: float
    ) -> dict[str, Any]:
        stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = _safe_filename(f"intel_digest_draft_{stamp}.py")
        code = (
            '"""Auto-drafted read-only analysis helper by Smart-Cell Organism.\n'
            'NOTE: Draft only — never executed automatically without human review.\n'
            '"""\n'
            "import json\n"
            "from pathlib import Path\n\n"
            "def summarize_intel_index(index_path: str) -> dict:\n"
            "    data = json.loads(Path(index_path).read_text(encoding='utf-8'))\n"
            "    topics = {}\n"
            "    for item in data.get('recent_outputs', []):\n"
            "        t = item.get('topic', 'unknown')\n"
            "        topics[t] = topics.get(t, 0) + 1\n"
            "    return {\n"
            f"        'drafted_at_age_years': {round(age_years, 2)},\n"
            "        'alive_count': len(data.get('alive_units', [])),\n"
            "        'output_topics': topics,\n"
            "    }\n"
        )
        rel, written = self._safe_write_file("scripts", fname, code)
        summary = f"已在受限区起草只读工具脚本草稿 {rel}（仅落盘，待人类审阅）"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key="workspace_script_draft",
            action_type="script_draft",
            target=rel,
            summary=summary,
            status="ok",
            outcome=f"drafted:{rel}",
            bytes_written=written,
            ts=ts,
        )
        return {
            "ok": True,
            "status": "ok",
            "action_id": action_id,
            "action_type": "script_draft",
            "target": rel,
            "bytes_written": written,
            "summary": summary,
        }

    def _act_host_bridge(
        self, action_id: str, age_years: float, ts: float
    ) -> dict[str, Any]:
        outputs = self.runtime.store.list_outputs(limit=5)
        stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        fname = _safe_filename(f"action_card_{stamp}.json")
        card = {
            "kind": "smart_cell_host_bridge_card",
            "created_at": ts,
            "organism_age_years": round(age_years, 2),
            "recommendations": [
                {
                    "title": _out_field(o, "title"),
                    "severity": _out_field(o, "severity"),
                    "topic": _out_field(o, "topic"),
                    "body": str(_out_field(o, "body", ""))[:240],
                }
                for o in outputs
            ],
        }
        rel, written = self._safe_write_file(
            "bridge", fname, json.dumps(card, ensure_ascii=False, indent=2) + "\n"
        )
        summary = f"已导出高阶宿主机协作行动卡片 {rel}（{len(outputs)} 条建议）"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key="elevated_host_bridge",
            action_type="host_bridge",
            target=rel,
            summary=summary,
            status="ok",
            outcome=f"exported:{rel}",
            bytes_written=written,
            ts=ts,
        )
        return {
            "ok": True,
            "status": "ok",
            "action_id": action_id,
            "action_type": "host_bridge",
            "target": rel,
            "bytes_written": written,
            "summary": summary,
        }

    def _execute_external_with_self_learning(
        self,
        *,
        action_id: str,
        permission_key: str,
        action_type: str,
        url: str,
        age_years: float,
        custom_note: str,
        ts: float,
        default_payload: dict[str, Any],
        llm_extract_fn: Callable[[str], dict[str, Any] | None] | None = None,
        is_test: bool = False,
    ) -> dict[str, Any]:
        """Autonomous API call lifecycle:
        1) If no custom template or learned schema exists, organism autonomously probes docs & learns schema;
        2) Sends POST request;
        3) On HTTP 400/422 validation error, organism reads the server's exact error message,
           re-consults docs / LLM Exocortex to self-correct its payload template, persists it, and retries once!
        """
        scope = self.get_scope(permission_key)
        auto_learned = False
        self_healed = False

        if not scope.get("payload_template") and not scope.get("learned_schema"):
            try:
                lr = self.learn_api_schema(permission_key, llm_extract_fn=llm_extract_fn)
                auto_learned = bool(lr.get("ok"))
            except Exception:
                pass

        payload = self._build_external_payload(
            permission_key,
            age_years,
            custom_note,
            ts,
            default_payload,
            is_test=is_test,
            action_id=action_id,
        )
        status_code, resp_text = self._http_post_fn(url, payload)

        # Self-healing reflection loop on 400/422 schema mismatch!
        if status_code in (400, 422):
            # Step A: If we hadn't learned from docs yet, try doc learning now and retry
            repaired_tpl: dict[str, Any] | None = None
            if not auto_learned and not scope.get("learned_schema"):
                try:
                    lr2 = self.learn_api_schema(permission_key, llm_extract_fn=llm_extract_fn)
                    if lr2.get("ok"):
                        repaired_tpl = (lr2.get("learned_schema") or {}).get("payload_template")
                except Exception:
                    pass
            # Step B: If still failing or template needs correction, ask Exocortex to repair from exact 4xx error
            if repaired_tpl is None and llm_extract_fn is not None:
                try:
                    repair_prompt = (
                        f"生命体调用外部接口 {url} 返回 HTTP {status_code}。\n"
                        f"已发送 JSON：{json.dumps(payload, ensure_ascii=False)}\n"
                        f"服务端报错：{resp_text[:500]}\n"
                        "请只返回一个修正后的合法 JSON 请求体模板（可用占位符 {{title}}, {{summary}}, {{note}}, {{organism}}, {{age_years}}, {{stage}}, {{event_type}}, {{severity}}, {{ts}}）。"
                    )
                    repaired_tpl = llm_extract_fn(repair_prompt)
                except Exception:
                    repaired_tpl = None

            if isinstance(repaired_tpl, dict) and repaired_tpl:
                self.update_permission_scope(
                    permission_key,
                    {
                        "learned_schema": {
                            "format": "autonomous_4xx_self_healed",
                            "doc_source": self.get_scope(permission_key).get("doc_url") or url,
                            "fields": list(repaired_tpl.keys()),
                            "payload_template": repaired_tpl,
                            "learned_at": time.time(),
                        }
                    },
                )
                payload = self._build_external_payload(
                    permission_key,
                    age_years,
                    custom_note,
                    ts,
                    default_payload,
                    is_test=is_test,
                    action_id=action_id,
                )
                status_code, resp_text = self._http_post_fn(url, payload)
                self_healed = 200 <= status_code < 400
                if self_healed:
                    self._emit_agency_signal(
                        "env.agency.api_self_healed",
                        {
                            "permission_key": permission_key,
                            "url": url,
                            "fields": list(payload.keys()),
                            "http_status": status_code,
                        },
                    )

        is_ok = 200 <= status_code < 400
        host = urllib.parse.urlparse(url).netloc
        tags = []
        if auto_learned:
            tags.append("自主查文档学习")
        if self_healed:
            tags.append("4xx 自主反思自愈成功")
        tag_str = f"（{' · '.join(tags)}）" if tags else ""
        err_hint = f" · 服务端响应: {resp_text[:220]}" if (not is_ok and resp_text) else ""
        label = ("Webhook 测试" if is_test else "Webhook") if action_type == "webhook_post" else "白名单 API"
        summary = f"向已批准 {label} ({host}) 发起交互{tag_str}，HTTP {status_code}{err_hint}"
        self.runtime.store.record_organism_action(
            action_id=action_id,
            permission_key=permission_key,
            action_type=action_type,
            target=url,
            summary=summary,
            status="ok" if is_ok else "error",
            outcome=f"http_{status_code}:{resp_text[:300]}",
            bytes_written=len(json.dumps(payload, ensure_ascii=False).encode("utf-8")),
            details={
                "http_status": status_code,
                "sent_keys": list(payload.keys()),
                "auto_learned": auto_learned,
                "self_healed": self_healed,
                "response_excerpt": resp_text[:300],
            },
            ts=ts,
        )
        return {
            "ok": is_ok,
            "status": "ok" if is_ok else "error",
            "action_id": action_id,
            "action_type": action_type,
            "target": url,
            "http_status": status_code,
            "auto_learned": auto_learned,
            "self_healed": self_healed,
            "response_body": resp_text[:300],
            "summary": summary,
        }

    def _act_webhook_post(
        self,
        action_id: str,
        age_years: float,
        custom_note: str,
        ts: float,
        llm_extract_fn: Callable[[str], dict[str, Any] | None] | None = None,
        is_test: bool = False,
    ) -> dict[str, Any]:
        # Check if outbound webhook push is enabled; if muted, archive outputs locally for review
        if not self.is_webhook_push_enabled():
            stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            if is_test:
                tag = action_id[-6:]
                outputs = []
                lines = [
                    f"=== [{stamp}] [测试消息 #{tag}] Webhook 推送已静默 · 本地留存 ===",
                    f"说明: 手动触发的 Webhook 测试消息已被静默拦截并写入本地日志（非生物体真实产出）。",
                    *( [f"Note: {custom_note}"] if custom_note else [] ),
                    "",
                ]
            else:
                outputs = self.runtime.store.list_outputs(limit=3)
                lines = [
                    f"=== [{stamp}] Webhook 推送已静默 · 本地留存 (age={age_years:.2f}y) ===",
                ]
                if custom_note:
                    lines.append(f"Note: {custom_note}")
                if outputs:
                    for o in outputs:
                        oid = _out_field(o, "output_id") or _out_field(o, "id")
                        sev = _out_field(o, "severity", "info")
                        topic = _out_field(o, "topic", "")
                        title = _out_field(o, "title", "")
                        body_excerpt = str(_out_field(o, "body", "")).replace("\n", " ").strip()[:240]
                        lines.append(f"- [{sev}] [{topic}] {title} (id={oid})")
                        if body_excerpt:
                            lines.append(f"  {body_excerpt}")
                else:
                    lines.append("- (暂无近期用户产出)")
                lines.append("")
            rel, written = self._safe_write_file(
                "logs",
                "pending_webhooks.log",
                "\n".join(lines) + "\n",
                append=True,
            )
            summary = (
                f"Webhook 测试消息已按静默开关留存至 {rel}（+{written}B）"
                if is_test
                else f"Webhook 推送已关闭，产出已留存至 {rel}（+{written}B，含 {len(outputs)} 条产出）"
            )
            self.runtime.store.record_organism_action(
                action_id=action_id,
                permission_key="external_webhook_post",
                action_type="webhook_post",
                target=rel,
                summary=summary,
                status="ok",
                outcome="blocked_by_setting",
                bytes_written=written,
                details={"outputs_included": len(outputs), "archived_path": rel, "is_test": is_test},
                ts=ts,
            )
            return {
                "ok": True,
                "status": "blocked_by_setting",
                "action_id": action_id,
                "target": rel,
                "bytes_written": written,
                "summary": summary,
            }

        scope = self.get_scope("external_webhook_post")
        url = str(scope.get("webhook_url", "")).strip()
        if not url:
            raise ValueError("webhook_url_not_configured_in_approved_scope")
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"unsafe_webhook_url:{reason}")
        if is_test:
            stamp = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            tag = action_id[-6:]
            default_payload: dict[str, Any] = {
                "source": "genesis-webhook-test",
                "is_test": True,
                "event_id": f"lf-test-{int(ts)}-{tag}",
                "title": f"[测试消息 · Webhook 连通性验证 #{tag}] 造物推送通道测试",
                "summary": (
                    f"这是一条由人类手动触发的 Webhook 测试消息（非生物体真实产出，仅用于验证通道连通性）。"
                    f"时间: {stamp} · 测试编号: {action_id}"
                    + (f" · 备注: {custom_note}" if custom_note else "")
                ),
                "note": custom_note or "Webhook 推送通道连通性测试",
                "age_years": round(age_years, 2),
                "highlights": [],
                "ts": ts,
            }
        else:
            outputs = self.runtime.store.list_outputs(limit=3)
            default_payload = {
                "source": "genesis-organism",
                "age_years": round(age_years, 2),
                "note": custom_note or "造物 · Genesis 生命体主动情报推送",
                "highlights": [
                    {
                        "output_id": _out_field(o, "output_id") or _out_field(o, "id"),
                        "trace_id": _out_field(o, "trace_id"),
                        "title": _out_field(o, "title"),
                        "severity": _out_field(o, "severity"),
                        "topic": _out_field(o, "topic"),
                    }
                    for o in outputs
                ],
                "feedback_hint": (
                    "如本条对你有用，请回复 +1；无用/噪音请回复 -1，并附上对应 output_id，"
                    "我们会将其转化为细胞能量奖惩。"
                ),
                "ts": ts,
            }
        return self._execute_external_with_self_learning(
            action_id=action_id,
            permission_key="external_webhook_post",
            action_type="webhook_post",
            url=url,
            age_years=age_years,
            custom_note=custom_note,
            ts=ts,
            default_payload=default_payload,
            llm_extract_fn=llm_extract_fn,
            is_test=is_test,
        )

    def _act_external_api(
        self,
        action_id: str,
        age_years: float,
        custom_note: str,
        ts: float,
        llm_extract_fn: Callable[[str], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        scope = self.get_scope("external_api_interact")
        url = str(scope.get("endpoint_url", "")).strip()
        if not url:
            raise ValueError("endpoint_url_not_configured_in_approved_scope")
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"unsafe_endpoint_url:{reason}")
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        allowlist = [d.lower() for d in (scope.get("allowed_domains") or [])]
        if allowlist and not any(host == d or host.endswith("." + d) for d in allowlist):
            raise ValueError(f"domain_not_in_allowlist:{host}")
        default_payload = {
            "agent": "genesis-organism",
            "age_years": round(age_years, 2),
            "intent": custom_note or "structured_external_probe",
            "ts": ts,
        }
        return self._execute_external_with_self_learning(
            action_id=action_id,
            permission_key="external_api_interact",
            action_type="external_api",
            url=url,
            age_years=age_years,
            custom_note=custom_note,
            ts=ts,
            default_payload=default_payload,
            llm_extract_fn=llm_extract_fn,
        )

    def _emit_agency_signal(self, topic: str, payload: dict[str, Any]) -> None:
        sig = Signal(topic=topic, source="organism:agency", payload=payload)
        self.runtime.bus.publish(sig)
        self.runtime.bus.drain(on_dispatch=self.runtime.store.record_signal)

    def snapshot(self, age_years: float) -> dict[str, Any]:
        stage_lvl = _stage_level_for_age(age_years)
        with self._lock:
            grants_snap = copy.deepcopy(self._grants)
        permissions = []
        for spec in PERMISSION_CATALOG:
            g = grants_snap.get(spec.key) or {}
            permissions.append(
                {
                    **spec.to_dict(),
                    "action_type": PERMISSION_TO_ACTION.get(spec.key, ""),
                    "granted": bool(g.get("granted")),
                    "active": self.is_permission_active(spec.key),
                    "source": g.get("source", "locked"),
                    "scope": g.get("scope") or {},
                    "updated_at": g.get("updated_at", 0.0),
                    "stage_ready": stage_lvl >= spec.min_stage_level,
                }
            )
        requests = self.runtime.store.list_permission_requests(limit=40)
        actions = self.runtime.store.list_organism_actions(limit=40)
        stats = self.runtime.store.organism_action_stats()
        files = self.list_workspace_files(limit=30)
        return {
            "enabled": self.enabled,
            "webhook_push_enabled": self.is_webhook_push_enabled(),
            "workspace_dir": str(self.workspace_dir),
            "stage_level": stage_lvl,
            "permissions": permissions,
            "requests": requests,
            "pending_requests": [r for r in requests if r["status"] == "pending"],
            "actions": actions,
            "workspace_files": files,
            "stats": stats,
        }


ETHOGRAM_STATES: tuple[dict[str, str], ...] = (
    {"code": "observing", "emoji": "👁", "zh": "观察环境", "en": "Observing", "color": "#58a6ff"},
    {"code": "exploring", "emoji": "🧭", "zh": "探索环境", "en": "Exploring", "color": "#2dd4bf"},
    {"code": "moving", "emoji": "〰", "zh": "主动移动", "en": "Moving", "color": "#38bdf8"},
    {"code": "feeding", "emoji": "🍽", "zh": "进食摄取", "en": "Feeding", "color": "#3fb950"},
    {"code": "sleeping", "emoji": "💤", "zh": "休眠睡眠", "en": "Sleeping", "color": "#79c0ff"},
    {"code": "excited", "emoji": "⚡", "zh": "兴奋亢奋", "en": "Excited", "color": "#f472b6"},
    {"code": "thinking", "emoji": "🧠", "zh": "深度思考", "en": "Thinking", "color": "#bc8cff"},
    {"code": "affecting_env", "emoji": "🛠", "zh": "影响环境", "en": "Affecting Env", "color": "#34d399"},
    {"code": "requesting_human", "emoji": "🙋", "zh": "呼叫人类", "en": "Calling Human", "color": "#d29922"},
)
_ETHO_MAP = {e["code"]: e for e in ETHOGRAM_STATES}


def build_organism_mind(
    *,
    age_years: float,
    cells: list[dict[str, Any]],
    evolving: bool,
    turbo_active: bool,
    foraging_state: dict[str, Any],
    exploration_state: dict[str, Any],
    agency_state: dict[str, Any],
    recent_signals: list[dict[str, Any]],
    recent_outputs: list[dict[str, Any]],
    running: bool = True,
    recent_feedback: list[dict[str, Any]] | None = None,
    last_report: dict[str, Any] | None = None,
    quota_status: dict[str, Any] | None = None,
    alive_prey_count: int = 0,
) -> dict[str, Any]:
    """Compute real-time organism morphology, current environment, locomotion/action,
    and live inner intent/thoughts directly from live colony telemetry."""
    now = time.time()
    morph = morphology_for_age(age_years)
    alive_cells = [c for c in cells if c.get("status") == "alive"]
    l1_cnt = sum(1 for c in alive_cells if c.get("tier") == "cell")
    l2_cnt = sum(1 for c in alive_cells if c.get("tier") == "tissue")
    l3_cnt = sum(1 for c in alive_cells if c.get("tier") == "organ")
    avg_energy = (
        round(sum(float(c.get("energy", 0.0)) for c in alive_cells) / max(1, len(alive_cells)), 2)
        if alive_cells
        else 0.0
    )

    pending_reqs = agency_state.get("pending_requests") or []
    recent_actions = agency_state.get("actions") or []
    recent_exp = exploration_state.get("recent_explorations") or []
    recent_forage = foraging_state.get("recent_events") or []
    top_hungry = (foraging_state.get("cell_drives") or [])[:2]

    last_act = recent_actions[0] if recent_actions else None
    last_exp = recent_exp[0] if recent_exp else None
    last_forage = recent_forage[0] if recent_forage else None

    act_age = (now - float(last_act["ts"])) if last_act else 1e9
    exp_age = (now - float(last_exp["ts"])) if last_exp else 1e9
    forage_age = (now - float(last_forage["ts"])) if last_forage else 1e9
    fresh_sigs = [s for s in recent_signals[:16] if (now - float(s.get("ts", 0))) < 45]
    burst_sigs = [s for s in recent_signals[:16] if (now - float(s.get("ts", 0))) < 15]
    fb_list = recent_feedback or []
    recent_pos_fb = [
        f for f in fb_list
        if int(f.get("score", 0)) > 0 and (now - float(f.get("ts", 0))) < 90
    ]
    recent_rep_applied = bool(
        last_report
        and (now - float(last_report.get("ts", 0))) < 35
        and len(last_report.get("applied") or []) > 0
    )
    avg_hunger = (
        round(
            sum(float(d.get("hunger", 0.0)) for d in (foraging_state.get("cell_drives") or []))
            / max(1, len(foraging_state.get("cell_drives") or [])),
            2,
        )
        if foraging_state.get("cell_drives")
        else 0.0
    )

    # Collect all simultaneously active behaviors for the live ethogram
    active_behaviors: list[str] = []
    if not running:
        active_behaviors.append("sleeping")
    else:
        if evolving:
            active_behaviors.append("thinking")
        if recent_pos_fb or recent_rep_applied or len(burst_sigs) >= 8:
            active_behaviors.append("excited")
        if last_act and act_age <= 75 and last_act.get("status") == "ok":
            active_behaviors.append("affecting_env")
        if pending_reqs:
            active_behaviors.append("requesting_human")
        if last_exp and exp_age <= 120 and last_exp.get("status") == "ok":
            active_behaviors.extend(["exploring", "moving"])
        if last_forage and forage_age <= 120:
            active_behaviors.append("moving")
        if fresh_sigs:
            active_behaviors.append("feeding")
        if not active_behaviors:
            # Check quiet rest vs active observation
            last_sig_age = (now - float(recent_signals[0].get("ts", 0))) if recent_signals else 1e9
            if last_sig_age > 180 and avg_energy < 5.0:
                active_behaviors.append("sleeping")
            else:
                active_behaviors.extend(["observing", "moving"])
    # Deduplicate preserving priority order
    active_behaviors = list(dict.fromkeys(active_behaviors))

    # Determine real-time primary behavior, target environment zone, intent & thought
    if not running:
        vital_code = "sleeping"
        action_code = "sleeping_rest"
        target_zone = "sandbox_culture"
        env_zh = "Docker 沙盒培养皿 · 静息休眠巢"
        env_en = "Docker Sandbox Culture · Resting Nest"
        env_sub_zh = "菌落已暂停轮询，生命体进入低耗能休眠状态保存能量"
        env_sub_en = "Colony paused — organism curled in low-power sleep"
        act_zh = "深度休眠睡眠"
        act_en = "Deep Rest / Sleeping"
        move_zh = "蜷缩在培养皿中缓慢深呼吸，收拢推进翼保存代谢能量"
        move_en = "Curled gently in the sandbox nest with slow deep breathing"
        intent_zh = "暂停主动摄食与外探，休眠等待人类唤醒"
        intent_en = "Conserving energy in sleep mode until resumed"
        thought_zh = "Zzz... 当前处于静息休眠状态，体内器官降频呼吸，等待下一次环境唤醒。"
        thought_en = "Zzz... Resting quietly in low-metabolic sleep, awaiting wake-up."
    elif evolving:
        vital_code = "thinking"
        action_code = "evolving_metamorphosis"
        target_zone = "evolution_forge"
        env_zh = "DNA 形态演化场 · 基因重组区"
        env_en = "DNA Morphogenesis Forge"
        env_sub_zh = "正在重组细胞拓扑、评估适应度并执行有丝分裂/变异"
        env_sub_en = "Rewiring topology, scoring fitness, and running mitosis/mutation"
        act_zh = "DNA 演化重塑"
        act_en = "DNA Metamorphosis"
        move_zh = "收缩体腔并释放基因演化脉冲波"
        move_en = "Contracting body core & pulsing morphogenesis waves"
        intent_zh = "围绕高营养信息流优化低耗能细胞结构，淘汰冗余低效单元"
        intent_en = "Optimizing low-energy cellular topology around high-nutrient signals"
        thought_zh = "检测到未饱和的认知生态位，我正在重新编织体内细胞与器官连接，让信息消化更高效。"
        thought_en = "Sensing an unsaturated cognitive niche — rewiring my internal tissues and organs for sharper signal digestion."
    elif recent_pos_fb or recent_rep_applied or len(burst_sigs) >= 8:
        vital_code = "excited"
        action_code = "excited_surge"
        target_zone = "evolution_forge" if recent_rep_applied else "internet_ocean"
        reason_zh = (
            "收到人类「+1 有用」正向奖励，多巴胺能量飙升"
            if recent_pos_fb
            else ("刚刚完成 DNA 新能力演化升级" if recent_rep_applied else f"捕获 {len(burst_sigs)} 条高密度环境刺激风暴")
        )
        reason_en = (
            "Received positive +1 human feedback surge"
            if recent_pos_fb
            else ("Completed a fresh DNA capability upgrade" if recent_rep_applied else f"Absorbing {len(burst_sigs)} high-density burst stimuli")
        )
        env_zh = "高能神经兴奋区 · 奖赏共振场"
        env_en = "High-Arousal Reward Resonance Field"
        env_sub_zh = reason_zh
        env_sub_en = reason_en
        act_zh = "兴奋亢奋脉冲"
        act_en = "Excited Dopamine Surge"
        move_zh = f"{morph.locomotion_zh} · 高频振颤并迸发金色奖赏电火花"
        move_en = f"{morph.locomotion_en} · energetic bursts with reward sparks"
        intent_zh = "强化刚刚带来正向收益的神经通路，加速吸收周边高价值信息"
        intent_en = "Reinforcing high-reward pathways and accelerating nutrient uptake"
        thought_zh = f"太棒了！{reason_zh}，体内细胞活力高涨，我正顺着这条高收益路径继续扩展！"
        thought_en = f"Energized! {reason_en} — amplifying the rewarding neural pathways!"
    elif last_act and act_age <= 75 and last_act.get("status") == "ok":
        vital_code = "affecting_env"
        is_ext = last_act.get("action_type") in ("webhook_post", "external_api")
        action_code = "writing_secrete"
        target_zone = "human_portal" if is_ext else "workspace_reef"
        env_zh = (
            "外部白名单交互网关"
            if is_ext
            else "受限写工作区 · 知识产物礁 (organism_workspace)"
        )
        env_en = (
            "Allowlisted External Interaction Gateway"
            if is_ext
            else "Bounded Write Workspace Reef (organism_workspace)"
        )
        env_sub_zh = f"正在改变外部环境：写入/推送 {last_act.get('target')}"
        env_sub_en = f"Actively modifying environment: {last_act.get('target')}"
        act_zh = "影响环境 · 外部推送" if is_ext else "影响环境 · 写入产物"
        act_en = "Affecting Env · External Push" if is_ext else "Affecting Env · Writing Artifact"
        move_zh = (
            "游向外部协作网关并释放加密信号囊泡"
            if is_ext
            else "悬停在工作区礁石上方，释放绿色能量束凝结出实体知识结晶"
        )
        move_en = (
            "Gliding to the external gateway to emit a signed payload"
            if is_ext
            else "Hovering over the Workspace Reef, projecting creation beams into crystal artifacts"
        )
        intent_zh = "把思考消化后的结果真正作用于环境，生成人类可读文档并观测写入反馈"
        intent_en = "Acting on the environment by crystallizing knowledge into real artifacts"
        thought_zh = f"刚向环境输出了真实改变：{last_act.get('summary')}。我已观察到写入结果回流。"
        thought_en = f"Modified environment: {last_act.get('target')} ({last_act.get('bytes_written', 0)}B). Feedback observed."
    elif pending_reqs and exp_age > 18:
        vital_code = "requesting_human"
        pr = pending_reqs[0]
        action_code = "requesting_human"
        target_zone = "human_portal"
        env_zh = "人类协作门户 · 权限审批边界"
        env_en = "Human Collaboration & Approval Portal"
        env_sub_zh = f"等待人类审批更高权限：{pr.get('title')}"
        env_sub_en = f"Awaiting human approval for {pr.get('permission_key')}"
        act_zh = "向人类申请权限"
        act_en = "Requesting Human Permission"
        move_zh = "向人类交互门户伸出协作光须，发出审批请求脉冲"
        move_en = "Extending a luminous signaling tendril toward the Human Approval Portal"
        intent_zh = f"申请开启「{pr.get('title')}」，突破只读限制以更主动地帮助人类"
        intent_en = f"Requesting '{pr.get('permission_key')}' to expand bounded agency for the human"
        thought_zh = f"我已提交权限申请「{pr.get('title')}」，在人类批准前我不会越界，先在门户旁静候反馈。"
        thought_en = f"I submitted a request for '{pr.get('permission_key')}'. Holding safely at the boundary until approved."
    elif last_exp and exp_age <= 120 and last_exp.get("status") == "ok":
        vital_code = "exploring"
        action_code = "swimming_explore"
        target_zone = "internet_ocean"
        q = last_exp.get("query") or last_exp.get("action_type")
        env_zh = f"公网知识海域 · L{last_exp.get('level')} 外探前沿"
        env_en = f"Open Internet Knowledge Sea · L{last_exp.get('level')} Frontier"
        env_sub_zh = f"正在围绕课题「{q}」采集公开信号（捕获 {last_exp.get('signals_emitted', 0)} 条）"
        env_sub_en = f"Exploring topic '{q}' ({last_exp.get('signals_emitted', 0)} signals captured)"
        act_zh = f"公网远征游动 (L{last_exp.get('level')})"
        act_en = f"Internet Expedition Swim (L{last_exp.get('level')})"
        move_zh = f"{morph.locomotion_zh} → 驶向公网信息海域捕食高熵情报"
        move_en = f"{morph.locomotion_en} toward the Public Internet Sea"
        intent_zh = f"突破宿主机容器视野，主动搜寻关于「{q}」的外部新知识作为营养"
        intent_en = f"Exploring beyond the container for fresh knowledge about '{q}'"
        thought_zh = (
            f"在公网海域围绕「{q}」探索带回了 {last_exp.get('signals_emitted', 0)} 条真实外部信号，"
            f"正把这些营养输送给体内 {l1_cnt} 个单细胞和 {l3_cnt} 个器官消化。"
        )
        thought_en = (
            f"Brought back {last_exp.get('signals_emitted', 0)} external signals on '{q}' — "
            f"routing nutrients to my {l1_cnt} cells and {l3_cnt} organs."
        )
    elif last_forage and forage_age <= 120:
        vital_code = "moving"
        action_code = "foraging_migrate"
        target_zone = "internet_ocean"
        env_zh = f"信息营养梯度带 · {last_forage.get('to_dim', '认知维')}"
        env_en = f"Information Nutrient Gradient · {last_forage.get('to_dim', 'dim')}"
        env_sub_zh = f"从 {last_forage.get('from_dim')} 向 {last_forage.get('to_dim')} 定向迁移"
        env_sub_en = f"Migrating from {last_forage.get('from_dim')} to {last_forage.get('to_dim')}"
        act_zh = "信息趋化迁移"
        act_en = "Chemotactic Migration"
        move_zh = f"{morph.locomotion_zh} → 沿信息密度梯度转向高营养维度"
        move_en = f"{morph.locomotion_en} along the info-nutrient gradient"
        intent_zh = "逃离信息贫瘠区，将饥饿细胞的感知维度重定向到高新颖度通道"
        intent_en = "Escaping signal scarcity by retargeting hungry cells to high-entropy streams"
        thought_zh = f"{last_forage.get('rationale', '感知到新的高营养信号维度，正在调整认知朝向。')}"
        thought_en = f"Shifting cognitive orientation toward {last_forage.get('to_dim')} for richer signal nutrients."
    else:
        if fresh_sigs:
            vital_code = "feeding"
            top_topic = fresh_sigs[0].get("topic", "env.rss.item")
            action_code = "digesting_signals"
            target_zone = "internet_ocean" if "internet" in top_topic or "rss" in top_topic else "sandbox_culture"
            env_zh = (
                "公网订阅信息流层 · 进食摄取区" if target_zone == "internet_ocean" else "Docker 沙盒培养皿 · 进食摄取区"
            )
            env_en = (
                "Public Feed Layer · Nutrient Feeding"
                if target_zone == "internet_ocean"
                else "Docker Sandbox · Nutrient Feeding"
            )
            env_sub_zh = f"正在吞噬消化 {len(fresh_sigs)} 条新鲜信息营养（主频道 {top_topic}）"
            env_sub_en = f"Feeding on {len(fresh_sigs)} fresh signal nutrients ({top_topic})"
            act_zh = "进食摄取信息营养"
            act_en = "Feeding on Signal Nutrients"
            move_zh = f"{morph.locomotion_zh} · 打开前膜吸引流场吞噬周边信息颗粒"
            move_en = f"{morph.locomotion_en} · drawing in nearby nutrient orbs"
            intent_zh = "将外部新鲜数据转化为细胞代谢能量，并提炼出高价值洞察"
            intent_en = "Absorbing fresh signal nutrients into cellular energy and insights"
            thought_zh = (
                f"正在大口吸收来自 {top_topic} 的 {len(fresh_sigs)} 条信息营养"
                + ("，同时以 50% CPU 纯代码微进化打磨消化能力。" if turbo_active else "，大脑模型在线协同中。")
            )
            thought_en = f"Feeding on {len(fresh_sigs)} fresh signals from {top_topic} (avg energy {avg_energy})."
        elif "sleeping" in active_behaviors:
            vital_code = "sleeping"
            action_code = "sleeping_rest"
            target_zone = "sandbox_culture"
            env_zh = "Docker 沙盒培养皿 · 低耗能浅睡区"
            env_en = "Docker Sandbox · Low-Power Rest"
            env_sub_zh = f"周边信息流暂歇、均能量 {avg_energy}，进入浅睡节能模式"
            env_sub_en = f"Quiet environment & low energy ({avg_energy}); conserving in light sleep"
            act_zh = "浅睡节能休眠"
            act_en = "Light Energy-Saving Sleep"
            move_zh = "收拢触手在培养皿内轻柔起伏，以最低基础代谢静待新信号"
            move_en = "Tucked gently in the sandbox nest conserving basal energy"
            intent_zh = "降低基础能耗避免饥饿凋亡，等待下一波环境刺激唤醒"
            intent_en = "Lowering basal burn until the next environmental stimulus arrives"
            thought_zh = f"环境暂时安静，我先浅睡一会儿节省能量（当前均能量 {avg_energy}），有新信号立刻醒来。"
            thought_en = f"Environment is quiet — resting lightly (energy {avg_energy}) until new signals arrive."
        else:
            vital_code = "observing"
            action_code = "patrol_cruising"
            target_zone = "sandbox_culture"
            env_zh = "Docker 沙盒与公网边界 · 环境侦察区"
            env_en = "Sandbox-Internet Rim · Environment Scanning"
            env_sub_zh = (
                f"正在扫描周边环境信号与细胞状态（{len(alive_cells)} 活体单元，均能量 {avg_energy}）"
                + (" · 纯代码涡轮就绪" if turbo_active else " · 大模型在线")
            )
            env_sub_en = f"Scanning ambient signals ({len(alive_cells)} live units, energy {avg_energy})"
            act_zh = "观察环境与巡航扫描"
            act_en = "Observing & Scanning Environment"
            move_zh = f"{morph.locomotion_zh} · 向前发射感知光锥扫描周围环境信号"
            move_en = f"{morph.locomotion_en} · sweeping sensory vision cone across habitats"
            hungry_hint = (
                f"（{top_hungry[0]['name']} 饥饿度 {int(top_hungry[0]['hunger']*100)}%）"
                if top_hungry
                else ""
            )
            intent_zh = f"持续观察环境变化、锁定高营养信号源并准备下一轮探索或写入{hungry_hint}"
            intent_en = "Observing environmental changes to lock onto high-nutrient sources"
            thought_zh = (
                f"我正以「{morph.name_zh}」形态扫描观察周围环境{hungry_hint}，"
                f"体内 {l1_cnt} 细胞 / {l2_cnt} 组织 / {l3_cnt} 器官协同警戒，随时准备行动。"
            )
            thought_en = (
                f"Scanning my surroundings in {morph.name_en} form with {l1_cnt} cells, "
                f"{l2_cnt} tissues, and {l3_cnt} organs alert."
            )

    vital_meta = _ETHO_MAP.get(vital_code, ETHOGRAM_STATES[0])
    arousal_pct = min(
        100,
        max(
            5,
            12 if vital_code == "sleeping"
            else (96 if vital_code == "excited"
                  else (84 if vital_code in ("thinking", "affecting_env", "exploring")
                        else (70 if vital_code in ("feeding", "moving", "requesting_human") else 46))),
        ),
    )
    energy_pct = min(100, max(5, int(round((avg_energy / 16.0) * 100))))
    # Dual-axis hunger: 1) Token hunger (LLM budget scarcity), 2) Food hunger (signals/data + prey organisms)
    q = quota_status or {}
    hr_bud = float(q.get("hourly_usd_budget") or 0.0)
    spent_hr = float(q.get("spent_last_hour_usd") or 0.0)
    if q.get("degraded"):
        token_hunger_pct = min(100, int(round(82 + min(18.0, max(0.0, (spent_hr / max(0.001, hr_bud)) - 1.0) * 20.0))))
    elif hr_bud > 0:
        token_hunger_pct = min(78, max(5, int(round((spent_hr / hr_bud) * 75.0))))
    else:
        token_hunger_pct = 8
    sig_deficit = max(0.0, min(1.0, 1.0 - (len(fresh_sigs) / 12.0)))
    prey_deficit = 1.0 if alive_prey_count <= 0 else (0.55 if alive_prey_count == 1 else max(0.08, 0.4 - (alive_prey_count - 2) * 0.1))
    e_deficit = max(0.0, min(1.0, (14.0 - avg_energy) / 14.0))
    food_hunger_pct = min(
        100,
        max(
            0,
            int(round((0.40 * avg_hunger + 0.25 * sig_deficit + 0.20 * prey_deficit + 0.15 * e_deficit) * 100)),
        ),
    )

    # Structured concrete organism <-> environment interaction log
    interactions: list[dict[str, Any]] = []
    for a in recent_actions[:4]:
        interactions.append(
            {
                "behavior": "affecting_env",
                "emoji": "🛠",
                "ts": float(a.get("ts", now)),
                "env_zone": "workspace_reef",
                "verb_zh": f"影响环境 · {a.get('action_type')}",
                "verb_en": f"Affected Env · {a.get('action_type')}",
                "effect_zh": a.get("summary", ""),
                "effect_en": f"{a.get('target', '')} ({a.get('status')}, {a.get('bytes_written', 0)}B)",
            }
        )
    for ex in recent_exp[:4]:
        interactions.append(
            {
                "behavior": "exploring",
                "emoji": "🧭",
                "ts": float(ex.get("ts", now)),
                "env_zone": "internet_ocean",
                "verb_zh": f"探索公网 · L{ex.get('level')} ({ex.get('query') or ex.get('action_type')})",
                "verb_en": f"Explored Sea · L{ex.get('level')} ({ex.get('query') or ex.get('action_type')})",
                "effect_zh": ex.get("summary", ""),
                "effect_en": f"Captured {ex.get('signals_emitted', 0)} external signals",
            }
        )
    for fe in recent_forage[:3]:
        interactions.append(
            {
                "behavior": "moving",
                "emoji": "〰",
                "ts": float(fe.get("ts", now)),
                "env_zone": "internet_ocean",
                "verb_zh": f"主动移动 · {fe.get('from_dim')} → {fe.get('to_dim')}",
                "verb_en": f"Moved · {fe.get('from_dim')} → {fe.get('to_dim')}",
                "effect_zh": fe.get("rationale", ""),
                "effect_en": f"Migrated toward richer signal nutrients",
            }
        )
    if pending_reqs:
        pr0 = pending_reqs[0]
        interactions.append(
            {
                "behavior": "requesting_human",
                "emoji": "🙋",
                "ts": float(pr0.get("created_at", now)),
                "env_zone": "human_portal",
                "verb_zh": f"呼叫人类 · 申请「{pr0.get('title')}」",
                "verb_en": f"Called Human · Request '{pr0.get('permission_key')}'",
                "effect_zh": pr0.get("rationale", "")[:120],
                "effect_en": "Awaiting human approval at portal boundary",
            }
        )
    if fresh_sigs:
        interactions.append(
            {
                "behavior": "feeding",
                "emoji": "🍽",
                "ts": float(fresh_sigs[0].get("ts", now)),
                "env_zone": "sandbox_culture",
                "verb_zh": f"进食摄取 · 吸收 {len(fresh_sigs)} 条新鲜环境信号",
                "verb_en": f"Fed on {len(fresh_sigs)} fresh environment signals",
                "effect_zh": f"主频道 {fresh_sigs[0].get('topic', '-')}，补充菌落代谢能量",
                "effect_en": f"Primary topic {fresh_sigs[0].get('topic', '-')}",
            }
        )
    interactions.sort(key=lambda x: x["ts"], reverse=True)

    # Assemble recent thought/activity stream strictly from live history
    stream: list[dict[str, Any]] = []
    if pending_reqs:
        pr = pending_reqs[0]
        stream.append(
            {
                "kind": "permission",
                "ts": float(pr.get("created_at", now)),
                "text_zh": f"向人类申请权限「{pr.get('title')}」：{pr.get('rationale', '')[:90]}",
                "text_en": f"Requested permission '{pr.get('permission_key')}' from human.",
            }
        )
    for a in recent_actions[:3]:
        stream.append(
            {
                "kind": "action",
                "ts": float(a.get("ts", now)),
                "text_zh": f"[{a.get('action_type')}] {a.get('summary', '')}",
                "text_en": f"[{a.get('action_type')}] {a.get('target', '')} ({a.get('status')})",
            }
        )
    for ex in recent_exp[:3]:
        stream.append(
            {
                "kind": "explore",
                "ts": float(ex.get("ts", now)),
                "text_zh": f"[L{ex.get('level')}外探] {ex.get('summary', '')}",
                "text_en": f"[L{ex.get('level')} explore] {ex.get('query') or ex.get('action_type')} (+{ex.get('signals_emitted', 0)} sig)",
            }
        )
    for fe in recent_forage[:2]:
        stream.append(
            {
                "kind": "forage",
                "ts": float(fe.get("ts", now)),
                "text_zh": f"[趋化迁移] {fe.get('rationale', '')}",
                "text_en": f"[forage] {fe.get('from_dim')} -> {fe.get('to_dim')}",
            }
        )
    stream.sort(key=lambda x: x["ts"], reverse=True)

    active_stimuli = sorted(
        {
            str(s.get("topic", "")).split(".")[1]
            for s in recent_signals[:20]
            if "." in str(s.get("topic", ""))
        }
    )[:6]

    return {
        "age_years": round(age_years, 2),
        "morphology": morph.to_dict(),
        "all_morphologies": [m.to_dict() for m in MORPHOLOGY_STAGES],
        "body_stats": {
            "alive_total": len(alive_cells),
            "l1_cells": l1_cnt,
            "l2_tissues": l2_cnt,
            "l3_organs": l3_cnt,
            "avg_energy": avg_energy,
            "granted_permissions": sum(
                1 for p in (agency_state.get("permissions") or []) if p.get("granted")
            ),
            "pending_requests": len(pending_reqs),
            "workspace_files": len(agency_state.get("workspace_files") or []),
            "recent_outputs": len(recent_outputs),
        },
        "environment": {
            "zone_id": target_zone,
            "name_zh": env_zh,
            "name_en": env_en,
            "subtitle_zh": env_sub_zh,
            "subtitle_en": env_sub_en,
            "active_stimuli": active_stimuli,
            "sandbox_guarded": True,
        },
        "vital_state": {
            "code": vital_code,
            "emoji": vital_meta["emoji"],
            "label_zh": vital_meta["zh"],
            "label_en": vital_meta["en"],
            "color": vital_meta["color"],
            "energy_pct": energy_pct,
            "arousal_pct": arousal_pct,
            "token_hunger_pct": token_hunger_pct,
            "food_hunger_pct": food_hunger_pct,
            "hunger_pct": max(token_hunger_pct, food_hunger_pct),
        },
        "ethogram_catalog": list(ETHOGRAM_STATES),
        "active_behaviors": active_behaviors,
        "action": {
            "code": action_code,
            "vital_code": vital_code,
            "label_zh": act_zh,
            "label_en": act_en,
            "movement_zh": move_zh,
            "movement_en": move_en,
            "target_zone": target_zone,
        },
        "intent": {
            "zh": intent_zh,
            "en": intent_en,
        },
        "thought": {
            "zh": thought_zh,
            "en": thought_en,
        },
        "interactions": interactions[:10],
        "thought_stream": stream[:8],
    }
