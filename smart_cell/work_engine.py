from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
import uuid
from typing import Any

import egglog.bindings as egg_b

from .host_observer import HostDownloadsSensor, HostWorkspaceSensor
from .runtime import CellRuntime
from .types import Signal

# egglog Datalog Opportunity-Discovery Rules:
# Organisms observe real facts from the user's workspace, Downloads, web intel, and feeding guilds,
# and AUTONOMOUSLY DEDUCE what valuable work they can proactively do for the human owner!
WORK_DISCOVERY_EGGLOG = """
(relation obs_workspace_active (String i64 i64))     ; (project_name, recent_24h_files, dirty_count)
(relation obs_workspace_todos (String i64))          ; (project_name, todo_count)
(relation obs_downloads_recent (String i64))         ; (category, count_7d)
(relation obs_signal_guild (String i64))             ; (guild_code, count)
(relation obs_enriched_intel (i64))                  ; (enriched_count)
(relation obs_system_alert (i64))                    ; (alert_count)
(relation propose_work (String String String String)) ; (work_kind, owner_clade, title, rationale)

; 1) Active coding repos with dirty changes or recent edits -> proactively synthesize project progress & risk brief!
(rule ((obs_workspace_active proj files dirty) (> dirty 0))
      ((propose_work "repo_progress_audit" "code_symbiote"
        "活跃项目进展、未提交改动与研发风险巡检"
        "观测到宿主机工作区存在活跃代码变更与未提交改动，主动提议生成项目进展与风险简报")))

; 2) Pending TODO/FIXME markers found in active code -> proactively extract actionable todo list!
(rule ((obs_workspace_todos proj cnt) (> cnt 0))
      ((propose_work "todo_and_notes_digest" "code_symbiote"
        "代码待办 (TODO/FIXME) 与文档行动项梳理"
        "在近期编辑的本地文件中发现未关闭 TODO/FIXME，主动整理优先级与清理建议")))

; 3) Recent papers/docs/archives in Downloads -> proactively generate Downloads reading & organization brief!
(rule ((obs_downloads_recent "paper_doc" cnt) (> cnt 0))
      ((propose_work "downloads_knowledge_triage" "ai_scholar"
        "下载目录新文档/论文速览与归档建议"
        "观测到下载目录近期新增 PDF/文档资料，主动整理分类、提炼待读清单与归档路径")))

(rule ((obs_downloads_recent "code_archive" cnt) (> cnt 0))
      ((propose_work "downloads_cleanup_triage" "cyber_sentinel"
        "下载目录安装包与压缩包清理建议"
        "下载目录累积了代码包/压缩包，主动识别大文件与可清理项")))

; 4) High web intel or enriched digests -> proactively curate high-density hourly intelligence brief!
(rule ((obs_signal_guild "web_feeder" cnt) (> cnt 2))
      ((propose_work "hourly_intel_brief" "ai_scholar"
        "全网高价值前沿情报（去噪与要点提炼）"
        "公网情报流活跃，主动通过 egglog 过滤重复标题并输出精炼要点")))

; 5) Gaming/entertainment signals or game downloads -> proactively synthesize work/play rhythm report!
(rule ((obs_signal_guild "game_feeder" cnt) (> cnt 0))
      ((propose_work "game_and_rhythm_report" "game_sprite"
        "游戏娱乐动态与专注/放松节律观察"
        "观测到游戏娱乐活动信号，主动整理娱乐热点与精力节律简报")))

(rule ((obs_downloads_recent "game_asset" cnt) (> cnt 0))
      ((propose_work "game_and_rhythm_report" "game_sprite"
        "游戏娱乐动态与专注/放松节律观察"
        "下载目录出现游戏相关资源，主动追踪游戏动态与休闲报告")))

; 6) Cross-domain activity -> synthesize holistic work/screen/habit mirror report!
(rule ((obs_signal_guild "human_work_feeder" w) (obs_signal_guild "web_feeder" n))
      ((propose_work "work_screen_habit_report" "prime_generalist"
        "小时级工作专注度、活动镜像与下一小时行动建议"
        "跨工作区、公网情报与系统状态综合观测，自主生成主人状态镜像与下阶段建议")))
"""


def _esc(s: str) -> str:
    # Strip ASCII control characters, quotes, and backslashes safely for egglog S-expression literals
    cleaned = "".join(ch if (ord(ch) >= 32 and ch not in ('"', "\\", "(", ")")) else " " for ch in str(s or ""))
    return " ".join(cleaned.split())[:120]


class AutonomousWorkEngine:
    """Self-Discovering Autonomous Work & Hourly Deliverable Engine.

    Instead of only running rigid user-hardcoded scripts, living organisms:
      1) Observe the user's real read-only workspace & Downloads + live internet + system telemetry;
      2) Use Rust `egglog` Datalog rules to AUTONOMOUSLY DISCOVER concrete useful work opportunities;
      3) Dispatch the discovered opportunities to the fittest specialist organisms (Code Symbiote,
         AI Scholar, Cyber Sentinel, Game Sprite, Prime Generalist) to synthesize a high-density
         hourly deliverable (using low-frequency LLM polish when within budget, or 0-token structured
         egglog synthesis);
      4) Deliver directly to BOTH:
           - Host output directory (`/mnt/zaowu_outputs` -> `/Users/phoenix/Documents/zaowu-outputs`)
           - Approved Tracker / Telegram Webhook (compact high-signal executive summary!)
      5) Reward participating organisms via Darwinian energy & verification feedback!
    """

    def __init__(
        self,
        runtime: CellRuntime,
        *,
        workspace_sensor: HostWorkspaceSensor | None = None,
        downloads_sensor: HostDownloadsSensor | None = None,
        agency: Any = None,
        missions: Any = None,
        cadence_sec: float | None = None,
        host_output_dir: str | Path | None = None,
    ) -> None:
        self.runtime = runtime
        self.workspace_sensor = workspace_sensor
        self.downloads_sensor = downloads_sensor
        self.agency = agency
        self.missions = missions
        self.cadence_sec = (
            float(cadence_sec)
            if cadence_sec is not None
            else float(os.environ.get("SMART_CELL_WORK_CADENCE_SEC", "3600") or "3600")
        )
        out_env = os.environ.get("SMART_CELL_HOST_OUTPUTS", "").strip()
        self.host_output_dir = Path(host_output_dir) if host_output_dir else (Path(out_env) if out_env else None)
        self._last_delivery_ts: float = 0.0
        self.last_opportunities: list[dict[str, Any]] = []
        self.last_deliverable: dict[str, Any] | None = None
        self.deliverables_history: list[dict[str, Any]] = []

    def discover_opportunities(
        self,
        *,
        human_mirror: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run Rust egglog Datalog deduction over real host workspace, Downloads, and colony signals
        so organisms autonomously discover what concrete work will help the user RIGHT NOW."""
        t0 = time.perf_counter()
        ws_snap = self.workspace_sensor.scan_snapshot() if self.workspace_sensor else {"available": False, "projects": [], "todos": []}
        dl_snap = self.downloads_sensor.scan_snapshot() if self.downloads_sensor else {"available": False, "recent_items": [], "by_category": {}}

        prog = [WORK_DISCOVERY_EGGLOG]

        # Assert workspace facts
        for p in (ws_snap.get("projects") or [])[:12]:
            if p.get("recent_file_count_24h", 0) > 0 or p.get("dirty_count", 0) > 0:
                prog.append(
                    f'(obs_workspace_active "{_esc(p["name"])}" {int(p.get("recent_file_count_24h", 0))} {int(p.get("dirty_count", 0))})'
                )
            if p.get("todo_count", 0) > 0:
                prog.append(f'(obs_workspace_todos "{_esc(p["name"])}" {int(p.get("todo_count", 0))})')

        # Assert Downloads facts (7-day window)
        dl_7d_cats: dict[str, int] = {}
        for it in (dl_snap.get("recent_items") or []):
            if float(it.get("age_hours", 999)) <= 168.0:
                c = str(it.get("category") or "other")
                dl_7d_cats[c] = dl_7d_cats.get(c, 0) + 1
        for cat, cnt in dl_7d_cats.items():
            prog.append(f'(obs_downloads_recent "{_esc(cat)}" {cnt})')

        # Assert guild signal density from human_mirror or recent signals
        guild_counts: dict[str, int] = {}
        if human_mirror and isinstance(human_mirror.get("guilds"), list):
            for g in human_mirror["guilds"]:
                guild_counts[str(g["code"])] = int(g.get("recent_signals", 0))
        else:
            from .codex import classify_signal_guild
            for s in self.runtime.store.recent_signals(limit=80):
                gc = classify_signal_guild(str(s.get("topic") or ""), s.get("payload") if isinstance(s.get("payload"), dict) else None)
                guild_counts[gc] = guild_counts.get(gc, 0) + 1
        for gc, cnt in guild_counts.items():
            prog.append(f'(obs_signal_guild "{_esc(gc)}" {cnt})')

        prog.append("(run 6)")
        prog.append("(print-function propose_work 50)")

        eg = egg_b.EGraph()
        outputs = eg.parse_and_run_program("\n".join(prog))
        elapsed_us = round((time.perf_counter() - t0) * 1_000_000.0, 1)

        import re as _re
        seen_kinds: set[str] = set()
        opportunities: list[dict[str, Any]] = []
        alive_orgs = self.runtime.store.list_organisms(status="alive")

        for item in outputs:
            if isinstance(item, egg_b.PrintFunctionOutput):
                txt = str(item)
                for m in _re.finditer(r'\(propose_work\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]+)"\)', txt):
                    kind, clade, title, rationale = m.group(1), m.group(2), m.group(3), m.group(4)
                    if kind in seen_kinds:
                        continue
                    seen_kinds.add(kind)
                    # Match best alive specialist organism for this discovered work
                    specialist = next(
                        (o for o in alive_orgs if str((o.traits or {}).get("base_clade") or o.species_code.split("__")[0]) == clade),
                        alive_orgs[0] if alive_orgs else None,
                    )
                    opportunities.append({
                        "work_kind": kind,
                        "clade": clade,
                        "proposer_org_id": specialist.organism_id if specialist else "org_prime",
                        "proposer_org_name": specialist.name if specialist else "元祖智胞体 (Prime)",
                        "title": title,
                        "rationale": rationale,
                    })

        self.last_opportunities = opportunities
        return {
            "ok": True,
            "elapsed_us": elapsed_us,
            "workspace_available": bool(ws_snap.get("available")),
            "downloads_available": bool(dl_snap.get("available")),
            "opportunities": opportunities,
            "workspace_snapshot": ws_snap,
            "downloads_snapshot": dl_snap,
            "guild_counts": guild_counts,
        }

    def produce_hourly_deliverable(
        self,
        *,
        human_mirror: dict[str, Any] | None = None,
        allow_llm_polish: bool = True,
        push_webhook: bool = True,
        write_host_file: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Autonomously discover valuable work opportunities, synthesize a real high-signal
        hourly Markdown deliverable, write it to the host output directory, and push an
        executive digest to the user's Tracker / Telegram Webhook."""
        now = time.time()
        if not force and self._last_delivery_ts > 0 and (now - self._last_delivery_ts) < self.cadence_sec:
            return {"ok": False, "skipped_reason": "hourly_work_cadence_not_due"}

        disc = self.discover_opportunities(human_mirror=human_mirror)
        opps = disc["opportunities"]
        ws = disc["workspace_snapshot"]
        dl = disc["downloads_snapshot"]

        # Gather real recent high-value outputs & signals
        recent_outputs = self.runtime.store.list_outputs(limit=12)
        recent_sigs = self.runtime.store.recent_signals(limit=50)
        ts_str = datetime.fromtimestamp(now, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")
        file_stamp = datetime.fromtimestamp(now, tz=timezone.utc).astimezone().strftime("%Y%m%d_%H%M")

        # Compute real incremental delta since previous hourly deliverable!
        prev_raw = self.runtime.store.get_setting("work_engine_prev_snapshot")
        prev_state: dict[str, Any] = {}
        if prev_raw:
            try:
                parsed_prev = json.loads(prev_raw)
                if isinstance(parsed_prev, dict):
                    prev_state = parsed_prev
            except json.JSONDecodeError:
                prev_state = {}
        cur_dirty_map = {
            p["name"]: int(p.get("dirty_count", 0))
            for p in (ws.get("projects") or [])
            if int(p.get("dirty_count", 0)) > 0
        }
        cur_dl_names = [it["name"] for it in (dl.get("recent_items") or [])[:25]]
        prev_dirty_map = prev_state.get("dirty_map") if isinstance(prev_state.get("dirty_map"), dict) else {}
        prev_dl_set = set(prev_state.get("dl_names") or []) if isinstance(prev_state.get("dl_names"), list) else set()

        delta_lines: list[str] = []
        if prev_state:
            newly_dirty = [k for k, v in cur_dirty_map.items() if v > int(prev_dirty_map.get(k, 0))]
            cleaned_repos = [k for k in prev_dirty_map.keys() if k not in cur_dirty_map]
            new_dls = [n for n in cur_dl_names if n not in prev_dl_set]
            if newly_dirty:
                delta_lines.append(f"- 🔧 新增/扩大未提交改动项目：`{', '.join(newly_dirty[:5])}`")
            if cleaned_repos:
                delta_lines.append(f"- ✅ 已清理或提交完成的项目：`{', '.join(cleaned_repos[:5])}`")
            if new_dls:
                delta_lines.append(f"- 📥 本小时新落入下载目录（{len(new_dls)} 项）：`{', '.join(new_dls[:5])}`")
            if not delta_lines:
                delta_lines.append("- 本小时宿主机工作区与下载目录较上一份报告无新增变更，生态持续平稳监控。")
        else:
            delta_lines.append("- 首份基线报告：已记录当前工作区脏文件与下载目录快照，下一小时起将自动输出精准增量对比。")

        # Persist current snapshot for next hour's delta comparison
        self.runtime.store.set_setting(
            "work_engine_prev_snapshot",
            json.dumps({"dirty_map": cur_dirty_map, "dl_names": cur_dl_names[:25], "ts": now}, ensure_ascii=False),
        )

        # Build concrete, evidence-backed Markdown report (zero fluff, real host & web data!)
        sections: list[str] = [
            f"# 🧬 造物 · 自主发现与小时工作产出报告 ({ts_str})",
            "",
            f"> 由「造物」生命体群落通过 Rust `egglog` 自主观测宿主机只读工作区、下载目录与实时信号流发现并协同产出（本次自主发现 **{len(opps)}** 项可为主人效劳的任务）。",
            "",
            "## 零、较上一小时的真实增量变化（Incremental Delta）",
            *delta_lines,
            "",
            "## 一、生物体自主发现的可效劳事项（非硬编码自发提案）",
        ]
        if opps:
            for idx, op in enumerate(opps, start=1):
                sections.append(f"{idx}. **[{op['proposer_org_name']}] {op['title']}** — {op['rationale']}")
        else:
            sections.append("- 当前宿主机与外部信号平稳，持续静默巡航中。")

        # Section 2: Real Host Workspace Inspection (strictly read-only!)
        sections.extend(["", "## 二、本机工作区进展与待办巡检（只读观测）"])
        if ws.get("available"):
            active_projs = ws.get("active_24h_projects") or ws.get("projects", [])[:6]
            sections.append(f"- 扫描项目总数：**{ws.get('project_count', 0)}** 个（24h 活跃 / 有未提交改动：**{len(ws.get('active_24h_projects') or [])}** 个）")
            for p in active_projs[:8]:
                dirty_tag = f" · ⚠️ 未提交改动 `{p['dirty_count']}` 项" if p.get("dirty_count") else " · 工作树干净"
                commit_tag = f" · 最近提交 `{p['last_commit']}`" if p.get("last_commit") else ""
                sections.append(
                    f"- **`{p['name']}`**（分支 `{p.get('branch') or '-'}` · 24h改动 `{p.get('recent_file_count_24h', 0)}` 文件{dirty_tag}{commit_tag}）"
                )
            todos = ws.get("todos") or []
            if todos:
                sections.append("")
                sections.append("### 近期代码待办 (TODO / FIXME)")
                for td in todos[:8]:
                    sections.append(f"- `{td['project']}/{td['file']}`: {td['text']}")
        else:
            sections.append("- 工作区只读目录尚未挂载。")

        # Section 3: Real Downloads Triage (strictly read-only!)
        sections.extend(["", "## 三、下载目录新增资料与归档建议（只读观测）"])
        if dl.get("available"):
            cats = dl.get("by_category") or {}
            cat_str = " / ".join(f"{k}:{v}" for k, v in sorted(cats.items(), key=lambda x: -x[1])[:6])
            sections.append(
                f"- 总条目 **{dl.get('total_items', 0)}** 项（24h 新增 `{dl.get('recent_24h_count', 0)}` · 7天新增 `{dl.get('recent_7d_count', 0)}` · 分布：{cat_str or '-'}）"
            )
            for it in (dl.get("recent_items") or [])[:10]:
                sections.append(
                    f"- `{it['name']}` — `{it['category']}` · `{it['size_mb']} MB` · `{it['age_hours']}h 前`"
                )
        else:
            sections.append("- 下载目录只读挂载不可用。")

        # Section 4: High-Density Web Intel & egglog 0-Token Enriched Digests
        sections.extend(["", "## 四、公网前沿情报与 egglog 要点提炼"])
        enriched_outs = [o for o in recent_outputs if (o.payload or {}).get("egglog_pipeline") or o.severity in ("high", "critical", "medium")]
        pick_outs = (enriched_outs or recent_outputs)[:6]
        if pick_outs:
            for o in pick_outs:
                body_preview = o.body.replace("\n", " ")[:240]
                sections.append(f"- **[{o.severity.upper()}] {o.title}**：{body_preview}")
        else:
            web_sigs = [s for s in recent_sigs if str(s.get("topic") or "").startswith("env.world.")][:6]
            for s in web_sigs:
                p = s.get("payload") if isinstance(s.get("payload"), dict) else {}
                sections.append(f"- `{s.get('topic')}`: {str(p.get('title') or '')[:140]}")

        # Section 5: Work / Screen / Game Activity Mirror
        sections.extend(["", "## 五、主人工作/屏幕/娱乐生态镜像"])
        if human_mirror and human_mirror.get("narrative_zh"):
            sections.append(f"- {human_mirror['narrative_zh']}")
            for g in (human_mirror.get("guilds") or []):
                sections.append(f"  - {g['emoji']} **{g['name_zh']}**：族群占比 `{g['pop_pct']}%`（近信号 `{g['recent_signals']}`）")
        else:
            sections.append(f"- 近 1 小时生态信号分布：`{json.dumps(disc['guild_counts'], ensure_ascii=False)}`")

        raw_report = "\n".join(sections)

        # Optional low-frequency LLM executive synthesis (adds 3 concrete next-hour recommendations!)
        llm_exec_note = ""
        used_llm = False
        if allow_llm_polish and self.missions is not None and hasattr(self.missions, "_call_gemini_exocortex"):
            prompt = (
                "你是「造物」生命体群落的总编审。基于以下刚刚从宿主机只读工作区、下载目录和公网情报采集的真实事实，"
                "用简洁中文输出 3 条【下一小时最值得主人立刻做的具体行动建议】（每条不超过45字，直接给干货，不要客套）：\n\n"
                + raw_report[:2400]
            )
            try:
                res = self.missions._call_gemini_exocortex(prompt)
            except Exception:
                res = None
            if res is not None:
                llm_exec_note = str(res[0])
                used_llm = bool(llm_exec_note.strip())

        if llm_exec_note:
            raw_report += "\n\n## 六、下一小时可执行行动建议（外脑精炼）\n" + llm_exec_note.strip() + "\n"
        else:
            # Deterministic 0-token actionable checklist derived from real facts
            auto_tips = []
            dirty_projs = [p["name"] for p in (ws.get("projects") or []) if p.get("dirty_count", 0) > 0][:3]
            if dirty_projs:
                auto_tips.append(f"1. 检查并提交/清理工作区未提交改动项目：`{', '.join(dirty_projs)}`。")
            recent_pdfs = [it["name"] for it in (dl.get("recent_items") or []) if it.get("category") == "paper_doc" and it.get("age_hours", 99) <= 72][:3]
            if recent_pdfs:
                auto_tips.append(f"2. 审阅或归档近期下载文档：`{', '.join(recent_pdfs)}`。")
            if ws.get("todos"):
                td0 = ws["todos"][0]
                auto_tips.append(f"3. 处理近期代码待办 `{td0['project']}/{td0['file']}`：{td0['text'][:70]}。")
            if not auto_tips:
                auto_tips.append("1. 当前工作区与外部监控均平稳，可按计划专注核心研发。")
            raw_report += "\n\n## 六、下一小时可执行行动建议（0-Token 符号推导）\n" + "\n".join(auto_tips) + "\n"

        # 1) Write directly to dedicated host output folder (/mnt/zaowu_outputs -> ~/Documents/zaowu-outputs)
        written_host_path = ""
        latest_link_path = ""
        if write_host_file and self.host_output_dir is not None:
            try:
                self.host_output_dir.mkdir(parents=True, exist_ok=True)
                fname = f"zaowu_hourly_{file_stamp}.md"
                fpath = self.host_output_dir / fname
                fpath.write_text(raw_report, encoding="utf-8")
                (self.host_output_dir / "LATEST_BRIEF.md").write_text(raw_report, encoding="utf-8")
                written_host_path = str(fpath)
                latest_link_path = str(self.host_output_dir / "LATEST_BRIEF.md")
            except OSError as exc:
                written_host_path = f"write_error:{exc}"

        # 2) Also save a copy inside sandbox workspace notes for web UI preview
        sandbox_path = ""
        if self.agency is not None:
            try:
                notes_dir = Path(self.agency.workspace_dir) / "notes"
                notes_dir.mkdir(parents=True, exist_ok=True)
                sp = notes_dir / f"hourly_work_{file_stamp}.md"
                sp.write_text(raw_report, encoding="utf-8")
                sandbox_path = f"notes/hourly_work_{file_stamp}.md"
            except OSError:
                pass

        # 3) Push concise executive digest to approved Tracker / Telegram Webhook
        webhook_result: dict[str, Any] = {"sent": False, "reason": "disabled"}
        if push_webhook and self.agency is not None and self.agency.has_permission("external_webhook_post"):
            compact_lines = [
                f"🧬 造物小时产出 ({ts_str}) · 自主发现 {len(opps)} 项工作",
                f"工作区活跃: {len(ws.get('active_24h_projects') or [])}/{ws.get('project_count', 0)} 项目 · 下载7天新增: {dl.get('recent_7d_count', 0)} 项",
            ]
            for op in opps[:3]:
                compact_lines.append(f"• [{op['proposer_org_name']}] {op['title']}")
            if llm_exec_note:
                compact_lines.append(llm_exec_note.strip()[:280])
            compact_lines.append("完整报告已落盘: ~/Documents/zaowu-outputs/LATEST_BRIEF.md")
            try:
                wh = self.agency.execute_action(
                    action_type="webhook_post",
                    age_years=600.0,
                    force=True,
                    custom_note="\n".join(compact_lines)[:900],
                )
                if isinstance(wh, dict):
                    muted = wh.get("status") == "blocked_by_setting"
                    webhook_result = {
                        "sent": bool(wh.get("ok")) and not muted,
                        "archived_locally": muted,
                        "status": "muted_archived" if muted else wh.get("http_status"),
                        "target": wh.get("target") if muted else None,
                        "summary": str(wh.get("summary") or wh.get("error") or "")[:240],
                    }
                else:
                    webhook_result = {"sent": False, "error": f"malformed_webhook_response:{type(wh).__name__}"}
            except Exception as exc:
                webhook_result = {"sent": False, "error": f"{type(exc).__name__}:{str(exc)[:180]}"}

        # 4) Darwinian reward to the organisms that discovered & contributed to this real deliverable!
        proposer_ids = list({op["proposer_org_id"] for op in opps}) or ["org_prime"]
        for oid in proposer_ids:
            cells = [c for c in self.runtime.store.alive_cells() if (c.organism_id or "org_prime") == oid and c.kind == "differentiated"]
            for c in cells[:4]:
                self.runtime.metabolism.adjust(c, +1.5, "real_work_deliverable")

        self._last_delivery_ts = now
        rec = {
            "id": f"work_{uuid.uuid4().hex[:8]}",
            "ts": now,
            "ts_str": ts_str,
            "opportunities_count": len(opps),
            "opportunities": opps,
            "proposer_org_ids": proposer_ids,
            "used_llm_polish": used_llm,
            "host_file": written_host_path,
            "latest_file": latest_link_path,
            "sandbox_file": sandbox_path,
            "webhook": webhook_result,
            "bytes": len(raw_report.encode("utf-8")),
            "preview": raw_report[:500],
        }
        self.last_deliverable = rec
        self.deliverables_history.insert(0, rec)
        self.deliverables_history = self.deliverables_history[:24]

        msg = (
            f"📦 造物真实工作产出已交付：自主发现 {len(opps)} 项工作，"
            f"已落盘 `{Path(written_host_path).name if written_host_path and not written_host_path.startswith('write_error') else 'sandbox'}`"
            + (" 并推送至 Tracker/Telegram Webhook" if webhook_result.get("sent") else "")
        )
        self.runtime.store.record_organism_event(
            kind="work_delivered",
            actor_org_id=proposer_ids[0],
            summary=msg,
            details={"id": rec["id"], "opportunities": len(opps), "host_file": written_host_path, "webhook_sent": webhook_result.get("sent")},
            ts=now,
        )
        self.runtime.bus.publish(
            Signal(
                topic="env.human.work_delivered",
                source="work_engine",
                payload={"title": msg, "opportunities": len(opps), "host_file": written_host_path},
            )
        )
        return {"ok": True, "deliverable": rec, "summary": msg}

    def status(self) -> dict[str, Any]:
        return {
            "cadence_sec": self.cadence_sec,
            "host_output_dir": str(self.host_output_dir) if self.host_output_dir else "",
            "workspace_mounted": bool(self.workspace_sensor and self.workspace_sensor.root_dir.exists()),
            "downloads_mounted": bool(self.downloads_sensor and self.downloads_sensor.root_dir.exists()),
            "last_delivery_ts": self._last_delivery_ts,
            "next_delivery_in_sec": max(0, int(self.cadence_sec - (time.time() - self._last_delivery_ts))) if self._last_delivery_ts else 0,
            "opportunities": self.last_opportunities,
            "last_deliverable": self.last_deliverable,
            "recent_deliverables": self.deliverables_history[:10],
            "workspace_projects_count": int((self.workspace_sensor.last_snapshot or {}).get("project_count", 0)) if self.workspace_sensor else 0,
            "downloads_7d_count": int((self.downloads_sensor.last_snapshot or {}).get("recent_7d_count", 0)) if self.downloads_sensor else 0,
        }
