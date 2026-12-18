from __future__ import annotations

import json
import math
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

from .explorer import is_safe_public_url
from .runtime import CellRuntime
from .types import CellStatus, Signal


def _parse_json_obj(text: str) -> dict[str, Any] | None:
    raw = text.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw).strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


class VerificationAndPrivilegeEngine:
    """Low-frequency LLM-judged real-world verification & Darwinian reward loop,
    plus Privileged Quota-Bypass LLM Evolution for organisms that earned (or were granted)
    special cognitive evolution clearance.

    Supports TWO LLM backends:
      1) Tracker Lifeform Interact LLM API (configured via TRACKER_LLM_API_URL or SQLite setting)
      2) Native Gemini API (via Exocortex / GeminiBrain)
    Both loops are strictly low-frequency to protect token cost while driving genuine intelligence!
    """

    def __init__(
        self,
        runtime: CellRuntime,
        *,
        stem: Any = None,
        missions: Any = None,
        symbolic: Any = None,
        verify_cooldown_sec: float = 900.0,       # 15 min low-frequency auto verification
        privileged_evo_cooldown_sec: float = 600.0,  # 10 min per privileged organism
        max_auto_verifies_per_day: int = 24,
        max_auto_priv_evo_per_day: int = 6,
        http_post_fn: Callable[[str, dict[str, Any]], tuple[int, str]] | None = None,
    ) -> None:
        self.runtime = runtime
        self.stem = stem
        self.missions = missions
        self.symbolic = symbolic
        self.verify_cooldown_sec = verify_cooldown_sec
        self.privileged_evo_cooldown_sec = privileged_evo_cooldown_sec
        self.max_auto_verifies_per_day = max_auto_verifies_per_day
        self.max_auto_priv_evo_per_day = max_auto_priv_evo_per_day
        self._http_post = http_post_fn or self._default_http_post
        self._last_verify_ts: float = 0.0
        self._last_priv_eval_ts: float = 0.0
        self._last_priv_evo_ts: dict[str, float] = {}
        self._auto_verify_timestamps: list[float] = []
        self._auto_priv_evo_timestamps: list[float] = []

    @staticmethod
    def compute_scarce_privilege_slots(alive_organism_count: int) -> int:
        """Strictly scarce privilege quota: ~15% of living lineages, clamped to [1, 3].
        1–6 alive -> 1 seat | 7–13 alive -> 2 seats | 14+ alive -> 3 seats MAX."""
        if alive_organism_count <= 0:
            return 0
        return max(1, min(3, math.ceil(alive_organism_count * 0.15)))

    def evaluate_organism_merit(
        self,
        org: Any,
        org_cells: list[Any],
        consumed_count: int = 0,
        organ_harvest: int = 0,
    ) -> dict[str, Any]:
        """Compute an objective merit score in [0, 100] determining eligibility for scarce
        quota-bypass LLM evolution privilege."""
        tr = org.traits or {}
        alive_cells = [c for c in org_cells if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"]
        if not alive_cells:
            return {"organism_id": org.organism_id, "name": org.name, "merit": 0.0, "disqualified": True, "reason": "no_alive_cells"}

        avg_fit = sum(self.runtime.metabolism.fitness_score(c) for c in alive_cells) / len(alive_cells)
        avg_err = sum(c.error_rate() for c in alive_cells) / len(alive_cells)
        avg_rate = sum(c.metabolic_rate for c in alive_cells) / len(alive_cells)
        pos_fb = sum(c.positive_feedback for c in alive_cells)
        evo_lvl = int(tr.get("evolution_level", 0))
        digested_xp = int(tr.get("digested_xp", 0))
        ver_wins = int(tr.get("verification_wins", 0))
        last_v = tr.get("last_verify_score")

        # 1) Cognitive & ecological fitness (0..35)
        fit_pts = min(35.0, max(0.0, avg_fit * 1.1) + evo_lvl * 2.2 + min(8.0, pos_fb * 1.5) - avg_err * 30.0)
        # 2) LLM verification track record (-25..30)
        ver_pts = 0.0
        disqualified = False
        if last_v is not None:
            lv = float(last_v)
            ver_pts = lv * 22.0 + min(12.0, ver_wins * 4.0)
            if lv <= -0.35:
                disqualified = True
        else:
            ver_pts = min(10.0, ver_wins * 4.0)
        # 3) Real environmental productivity: exclusive consumption + sensory harvest + digested XP (0..20)
        prod_pts = min(20.0, math.log1p(consumed_count) * 3.0 + math.log1p(organ_harvest) * 2.2 + math.log1p(digested_xp) * 1.6)
        # 4) Metabolic frugality & energy efficiency (0..15)
        frugal_pts = max(0.0, min(15.0, (1.3 - min(1.3, avg_rate)) * 12.0))

        merit = round(max(0.0, min(100.0, fit_pts + ver_pts + prod_pts + frugal_pts)), 2)
        return {
            "organism_id": org.organism_id,
            "name": org.name,
            "merit": merit,
            "disqualified": disqualified,
            "last_verify_score": last_v,
            "verification_wins": ver_wins,
            "consumed_count": consumed_count,
            "organ_harvest": organ_harvest,
            "avg_fitness": round(avg_fit, 2),
        }

    def evaluate_and_allocate_privileges(
        self,
        *,
        min_merit_score: float = 45.0,
        rotation_margin: float = 6.0,
        cooldown_sec: float = 180.0,
        force: bool = False,
    ) -> dict[str, Any]:
        """Autonomously evaluate all living organisms and allocate/rotate scarce LLM evolution
        privilege seats without requiring human intervention."""
        now = time.time()
        if not force and (now - self._last_priv_eval_ts) < cooldown_sec:
            return {"ok": False, "skipped_reason": "privilege_eval_cooldown"}

        # 1) Reclaim any seats held by extinct / endosymbiont organisms
        all_orgs = self.runtime.store.list_organisms()
        alive_orgs = []
        reclaimed = 0
        for o in all_orgs:
            tr = dict(o.traits or {})
            if o.status != "alive":
                if tr.get("llm_evolution_privilege"):
                    tr["llm_evolution_privilege"] = False
                    tr["llm_privilege_reason"] = "宿主已灭绝/融合，稀缺特权席位自动回收"
                    o.traits = tr
                    self.runtime.store.save_organism(o)
                    reclaimed += 1
            else:
                alive_orgs.append(o)

        max_slots = self.compute_scarce_privilege_slots(len(alive_orgs))
        if max_slots == 0:
            self._last_priv_eval_ts = now
            return {"ok": True, "max_slots": 0, "changes": [], "reclaimed": reclaimed}

        # Gather live telemetry for merit scoring
        all_cells = self.runtime.store.alive_cells()
        cells_by_org: dict[str, list[Any]] = {}
        for c in all_cells:
            cells_by_org.setdefault(c.organism_id or "org_prime", []).append(c)
        cons_by_org = self.runtime.store.consumption_stats(window_s=7200.0).get("by_organism_last_hour", {})
        harvest_by_org: dict[str, int] = {}
        for s_org in self.runtime.store.list_sensory_organs(status="active"):
            harvest_by_org[s_org["organism_id"]] = harvest_by_org.get(s_org["organism_id"], 0) + int(s_org.get("harvest_total", 0))

        scored: list[tuple[Any, dict[str, Any]]] = []
        for o in alive_orgs:
            m = self.evaluate_organism_merit(
                o,
                cells_by_org.get(o.organism_id, []),
                consumed_count=int(cons_by_org.get(o.organism_id, 0)),
                organ_harvest=int(harvest_by_org.get(o.organism_id, 0)),
            )
            tr = dict(o.traits or {})
            tr["llm_merit_score"] = m["merit"]
            o.traits = tr
            self.runtime.store.save_organism(o)
            scored.append((o, m))

        scored.sort(key=lambda item: item[1]["merit"], reverse=True)
        changes: list[str] = []

        # 2) Auto-revoke disqualified or collapsed auto-granted holders
        for o, m in scored:
            tr = dict(o.traits or {})
            if tr.get("llm_evolution_privilege") and tr.get("llm_privilege_source") != "human":
                if m["disqualified"] or m["merit"] < 32.0:
                    tr["llm_evolution_privilege"] = False
                    tr["llm_privilege_reason"] = f"自动考评降级回收（功绩分 {m['merit']:.1f} / 验真分 {m['last_verify_score']}）"
                    tr["llm_privilege_updated_at"] = now
                    o.traits = tr
                    self.runtime.store.save_organism(o)
                    msg = f"🔒 稀缺特权自动回收：「{o.name}」因验真不达标或功绩跌落（{m['merit']:.1f}分）失去特权席位"
                    changes.append(msg)
                    self.runtime.store.record_organism_event(
                        kind="privilege_revoked",
                        actor_org_id=o.organism_id,
                        summary=msg,
                        details={"merit": m["merit"], "max_slots": max_slots, "auto": True},
                        ts=now,
                    )

        # 3) Enforce scarce ceiling if current holders somehow exceed max_slots (drop lowest-merit auto holders first)
        holders = [(o, m) for o, m in scored if (o.traits or {}).get("llm_evolution_privilege")]
        while len(holders) > max_slots:
            auto_holders = [(o, m) for o, m in holders if (o.traits or {}).get("llm_privilege_source") != "human"]
            if not auto_holders:
                break
            weak_o, weak_m = min(auto_holders, key=lambda x: x[1]["merit"])
            tr = dict(weak_o.traits or {})
            tr["llm_evolution_privilege"] = False
            tr["llm_privilege_reason"] = f"稀缺名额收紧(上限{max_slots}席)，末位淘汰回收"
            tr["llm_privilege_updated_at"] = now
            weak_o.traits = tr
            self.runtime.store.save_organism(weak_o)
            holders = [(o, m) for o, m in holders if o.organism_id != weak_o.organism_id]
            msg = f"🔒 稀缺席位收紧：「{weak_o.name}」({weak_m['merit']:.1f}分) 退出特权席位（当前上限 {max_slots} 席）"
            changes.append(msg)
            self.runtime.store.record_organism_event(
                kind="privilege_revoked",
                actor_org_id=weak_o.organism_id,
                summary=msg,
                details={"merit": weak_m["merit"], "max_slots": max_slots, "auto": True},
                ts=now,
            )

        # 4) Fill vacant scarce seats with top worthy candidates (merit >= min_merit_score & not disqualified)
        eligible = [
            (o, m) for o, m in scored
            if not (o.traits or {}).get("llm_evolution_privilege")
            and not m["disqualified"]
            and m["merit"] >= min_merit_score
        ]
        for cand_o, cand_m in eligible:
            if len(holders) < max_slots:
                tr = dict(cand_o.traits or {})
                tr["llm_evolution_privilege"] = True
                tr["llm_privilege_source"] = "auto"
                tr["llm_privilege_reason"] = f"系统自动择优授予稀缺席位（功绩分 {cand_m['merit']:.1f} · 限 {max_slots} 席）"
                tr["llm_privilege_updated_at"] = now
                cand_o.traits = tr
                self.runtime.store.save_organism(cand_o)
                holders.append((cand_o, cand_m))
                msg = (
                    f"🏆 系统自动授予稀缺进化特权：「{cand_o.name}」凭借功绩分 {cand_m['merit']:.1f} "
                    f"夺得稀缺 LLM 特权席位（{len(holders)}/{max_slots}），可绕过每小时额度自主进化"
                )
                changes.append(msg)
                self.runtime.store.record_organism_event(
                    kind="privilege_granted",
                    actor_org_id=cand_o.organism_id,
                    summary=msg,
                    details={"merit": cand_m["merit"], "slots_used": len(holders), "max_slots": max_slots, "auto": True},
                    ts=now,
                )
            else:
                # 5) Scarce merit rotation: stronger challenger displaces weakest auto-granted incumbent if margin >= rotation_margin
                auto_holders = [(o, m) for o, m in holders if (o.traits or {}).get("llm_privilege_source") != "human"]
                if not auto_holders:
                    break
                weak_o, weak_m = min(auto_holders, key=lambda x: x[1]["merit"])
                if cand_m["merit"] >= weak_m["merit"] + rotation_margin:
                    wtr = dict(weak_o.traits or {})
                    wtr["llm_evolution_privilege"] = False
                    wtr["llm_privilege_reason"] = f"稀缺特权轮换：被更高功绩的「{cand_o.name}」({cand_m['merit']:.1f} vs {weak_m['merit']:.1f})取代"
                    wtr["llm_privilege_updated_at"] = now
                    weak_o.traits = wtr
                    self.runtime.store.save_organism(weak_o)

                    ctr = dict(cand_o.traits or {})
                    ctr["llm_evolution_privilege"] = True
                    ctr["llm_privilege_source"] = "auto"
                    ctr["llm_privilege_reason"] = f"稀缺特权优胜轮换（功绩 {cand_m['merit']:.1f} 击败 {weak_o.name} {weak_m['merit']:.1f}）"
                    ctr["llm_privilege_updated_at"] = now
                    cand_o.traits = ctr
                    self.runtime.store.save_organism(cand_o)

                    holders = [(o, m) for o, m in holders if o.organism_id != weak_o.organism_id]
                    holders.append((cand_o, cand_m))
                    msg = (
                        f"⚡ 稀缺特权席位优胜轮换：「{cand_o.name}」(功绩 {cand_m['merit']:.1f}) 击败并取代「{weak_o.name}」"
                        f"(功绩 {weak_m['merit']:.1f})，接管稀缺 LLM 进化特权席位（{len(holders)}/{max_slots}）"
                    )
                    changes.append(msg)
                    self.runtime.store.record_organism_event(
                        kind="privilege_granted",
                        actor_org_id=cand_o.organism_id,
                        target_org_id=weak_o.organism_id,
                        summary=msg,
                        details={"challenger_merit": cand_m["merit"], "displaced_merit": weak_m["merit"], "max_slots": max_slots, "auto": True},
                        ts=now,
                    )

        self._last_priv_eval_ts = now
        return {
            "ok": True,
            "max_slots": max_slots,
            "used_slots": len(holders),
            "reclaimed": reclaimed,
            "changes": changes,
            "holders": [{"organism_id": o.organism_id, "name": o.name, "merit": m["merit"]} for o, m in holders],
            "summary": changes[0] if changes else f"稀缺特权自动考评完成：当前 {len(holders)}/{max_slots} 席位保持稳定",
        }

    def get_tracker_llm_url(self) -> str:
        saved = self.runtime.store.get_all_settings().get("tracker_llm_api_url", "").strip()
        if saved:
            return saved
        return os.environ.get("TRACKER_LLM_API_URL", "").strip()

    def set_tracker_llm_url(self, url: str) -> dict[str, Any]:
        clean = url.strip()
        if clean:
            ok, reason = is_safe_public_url(clean)
            if not ok:
                raise ValueError(f"blocked_tracker_url:{reason}")
        self.runtime.store.set_setting("tracker_llm_api_url", clean)
        return {"ok": True, "configured": bool(clean)}

    def _default_http_post(self, url: str, payload: dict[str, Any]) -> tuple[int, str]:
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"blocked_url:{reason}")
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "Zaowu-Genesis-Verifier/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25.0) as resp:
                return int(getattr(resp, "status", 200)), resp.read(32768).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read(4096).decode("utf-8", errors="replace")
            except Exception:
                pass
            return int(exc.code), err_body

    def _call_tracker_llm(self, prompt_hypothesis: str, context: str, organism_name: str, age_years: float) -> tuple[dict[str, Any] | None, str]:
        url = self.get_tracker_llm_url()
        if not url:
            return None, "tracker_url_not_configured"
        payload = {
            "mode": "verify",
            "hypothesis": prompt_hypothesis[:1200],
            "context": context[:1400],
            "recent_events": [f"organism:{organism_name}"],
            "lifeform_age": round(age_years, 2),
            "stage": "verification_judge",
            "use_llm": True,
        }
        try:
            status, body = self._http_post(url, payload)
            if not (200 <= status < 300):
                return None, f"tracker_http_{status}"
            parsed = _parse_json_obj(body)
            if parsed is None:
                return {"raw_text": body[:600]}, "ok"
            # Tracker API may wrap LLM reply inside data/reply/response/answer/message
            inner_text = ""
            for k in ("reply", "response", "answer", "analysis", "feedback", "content", "message"):
                if isinstance(parsed.get(k), str) and parsed[k].strip():
                    inner_text = parsed[k]
                    break
                if isinstance(parsed.get("data"), dict) and isinstance(parsed["data"].get(k), str):
                    inner_text = parsed["data"][k]
                    break
            if inner_text:
                sub = _parse_json_obj(inner_text)
                if sub is not None:
                    return sub, "ok"
                parsed["raw_text"] = inner_text[:600]
            return parsed, "ok"
        except Exception as exc:
            return None, f"tracker_error:{type(exc).__name__}:{exc}"

    def _call_gemini_judge(self, prompt: str) -> tuple[dict[str, Any] | None, int, float, str]:
        if self.missions is not None and hasattr(self.missions, "_call_gemini_exocortex"):
            try:
                res = self.missions._call_gemini_exocortex(prompt)
            except Exception as exc:
                return None, 0, 0.0, f"gemini_error:{type(exc).__name__}"
            if res is not None:
                if len(res) == 2:
                    txt, usage = res
                    tok = int(getattr(usage, "total_tokens", 0) or 0)
                    cost = float(getattr(usage, "cost_usd", 0.0) or 0.0)
                else:
                    txt, tok, cost = res[0], int(res[1] or 0), float(res[2] or 0.0)
                parsed = _parse_json_obj(str(txt))
                if parsed is not None:
                    return parsed, tok, cost, "ok"
                return {"raw_text": str(txt)[:600]}, tok, cost, "ok"
        return None, 0, 0.0, "gemini_unavailable"

    @staticmethod
    def _extract_grade(data: dict[str, Any]) -> tuple[float, str, str]:
        """Extract normalized score in [-1.0, +1.0], Chinese verdict, and actionable hint."""
        score = None
        for k in ("score", "rating", "accuracy_score", "quality_score"):
            if k in data:
                try:
                    val = float(data[k])
                    # Normalize 0..10 or 0..100 scales if LLM returned those
                    if val > 1.0 and val <= 10.0:
                        val = (val - 5.0) / 5.0
                    elif val > 10.0:
                        val = (val - 50.0) / 50.0
                    score = max(-1.0, min(1.0, round(val, 3)))
                    break
                except (TypeError, ValueError):
                    pass
        # Support structured Tracker Interact LLM API verdict enum + confidence + rich summary
        verdict_enum = str(data.get("verdict") or "").strip().lower()
        conf = float(data.get("confidence") or 0.5) if isinstance(data.get("confidence"), (int, float)) else 0.5
        if score is None and verdict_enum in ("supported", "partially_supported", "unsupported", "refuted"):
            if verdict_enum == "supported":
                score = round(min(1.0, 0.55 + 0.45 * conf), 3)
            elif verdict_enum == "partially_supported":
                score = round(min(0.65, 0.10 + 0.45 * conf), 3)
            elif verdict_enum == "unsupported":
                score = round(max(-0.75, -0.25 - 0.35 * conf), 3)
            else:  # refuted
                score = round(max(-1.0, -0.60 - 0.40 * conf), 3)

        # Prefer rich Chinese summary over terse English enum labels
        verdict = str(
            data.get("verdict_zh")
            or data.get("summary")
            or data.get("reason")
            or data.get("verdict")
            or data.get("raw_text")
            or "已完成真实价值评估"
        )[:320]
        next_checks = data.get("next_checks") if isinstance(data.get("next_checks"), list) else []
        counterpoints = data.get("counterpoints") if isinstance(data.get("counterpoints"), list) else []
        hint = str(
            data.get("hint_zh")
            or data.get("hint")
            or data.get("suggestion")
            or (next_checks[0] if next_checks else "")
            or (counterpoints[0] if counterpoints else "")
        )[:240]
        if score is None:
            low = verdict.lower()
            if any(w in low for w in ("优秀", "准确", "高价值", "深刻", "excellent", "accurate", "strong", "insightful")):
                score = 0.72
            elif any(w in low for w in ("良好", "有用", "合理", "good", "useful", "helpful", "brief", "digest")):
                score = 0.50
            elif any(w in low for w in ("空洞", "错误", "重复", "低质量", "噪音", "noise", "wrong", "redundant", "generic")):
                score = -0.45
            else:
                score = 0.35
        return score, verdict, hint

    def set_organism_llm_privilege(
        self, organism_id: str, enabled: bool, reason: str = "人类主人手动授权"
    ) -> dict[str, Any]:
        """Human override to grant or revoke a scarce privilege seat (still enforces the global scarce cap!)."""
        org = self.runtime.store.get_organism(organism_id)
        if org is None:
            return {"ok": False, "error": "organism_not_found"}
        now = time.time()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        max_slots = self.compute_scarce_privilege_slots(len(alive_orgs))
        if enabled:
            holders = [o for o in alive_orgs if (o.traits or {}).get("llm_evolution_privilege") and o.organism_id != organism_id]
            if len(holders) >= max_slots:
                auto_holders = [o for o in holders if (o.traits or {}).get("llm_privilege_source") != "human"]
                if auto_holders:
                    weak = min(auto_holders, key=lambda o: float((o.traits or {}).get("llm_merit_score", 0.0)))
                    wtr = dict(weak.traits or {})
                    wtr["llm_evolution_privilege"] = False
                    wtr["llm_privilege_reason"] = f"稀缺名额({max_slots}席)已满，让位于人类手动授权对象「{org.name}」"
                    wtr["llm_privilege_updated_at"] = now
                    weak.traits = wtr
                    self.runtime.store.save_organism(weak)
                else:
                    return {
                        "ok": False,
                        "error": f"scarce_privilege_slots_full({len(holders)}/{max_slots}): 请先收回其他人工授权席位",
                    }
        tr = dict(org.traits or {})
        tr["llm_evolution_privilege"] = bool(enabled)
        tr["llm_privilege_source"] = "human" if enabled else ""
        tr["llm_privilege_reason"] = reason
        tr["llm_privilege_updated_at"] = now
        org.traits = tr
        self.runtime.store.save_organism(org)
        msg = (
            f"⚡ 稀缺特权授权：「{org.name}」已{'获批无视每小时限额的 LLM 自主进化特权' if enabled else '收回 LLM 特权进化许可'}（上限 {max_slots} 席 · {reason}）"
        )
        self.runtime.store.record_organism_event(
            kind="privilege_granted" if enabled else "privilege_revoked",
            actor_org_id=org.organism_id,
            summary=msg,
            details={"enabled": bool(enabled), "reason": reason, "max_slots": max_slots, "source": "human"},
        )
        return {"ok": True, "organism_id": org.organism_id, "llm_evolution_privilege": bool(enabled), "max_slots": max_slots, "summary": msg}

    def run_verification_cycle(
        self,
        *,
        backend: str = "auto",
        organism_id: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Low-frequency real-world output verification & LLM-judged Darwinian reward/penalty."""
        now = time.time()
        self._auto_verify_timestamps = [t for t in self._auto_verify_timestamps if now - t < 86400.0]
        if not force:
            if (now - self._last_verify_ts) < self.verify_cooldown_sec:
                return {"ok": False, "skipped_reason": "verification_low_freq_cooldown"}
            if len(self._auto_verify_timestamps) >= self.max_auto_verifies_per_day:
                return {"ok": False, "skipped_reason": "verification_daily_cap_reached"}

        outputs = self.runtime.store.list_outputs(limit=12)
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return {"ok": False, "skipped_reason": "no_alive_organisms"}

        target_out = None
        target_org = None
        if organism_id:
            target_org = next((o for o in alive_orgs if o.organism_id == organism_id), None)
        if outputs:
            for o in outputs:
                src_cell = self.runtime.store.get_cell(o.source_cell)
                cid_org = (src_cell.organism_id if src_cell else "org_prime") or "org_prime"
                if target_org is None or cid_org == target_org.organism_id:
                    found_org = next((x for x in alive_orgs if x.organism_id == cid_org), None)
                    if found_org is not None:
                        target_out = o
                        target_org = found_org
                        break
        if target_org is None:
            target_org = alive_orgs[0]

        out_id = target_out.output_id if target_out else f"probe_{uuid.uuid4().hex[:6]}"
        out_topic = target_out.topic if target_out else "colony.synthesis"
        out_title = target_out.title if target_out else f"{target_org.name} 实时演化状态"
        out_body = target_out.body[:700] if target_out else f"物种目标：{target_org.stem_goal}"

        judge_prompt = (
            "你是「造物 Genesis」数字生命生态的客观验真裁判。请评估以下生命体产出对人类用户的真实信息价值、洞察深度与非重复性。\n"
            f"生命体：{target_org.name}（目标：{target_org.stem_goal}）\n"
            f"主题：{out_topic}\n标题：{out_title}\n内容：{out_body}\n"
            '请严格仅返回一段 JSON：{"score": -1.0到1.0的小数, "verdict_zh": "30字内中文客观评语", "hint_zh": "25字内进化改进建议"}'
        )

        used_backend = ""
        parsed: dict[str, Any] | None = None
        tok = 0
        cost = 0.0
        err_notes: list[str] = []

        order = (
            ["tracker_llm", "gemini"]
            if backend == "auto"
            else ([backend] if backend in ("tracker_llm", "gemini") else ["tracker_llm", "gemini"])
        )
        for bk in order:
            if bk == "tracker_llm":
                res_obj, st = self._call_tracker_llm(judge_prompt, out_body, target_org.name, 10.0)
                if res_obj is not None:
                    parsed = res_obj
                    used_backend = "tracker_llm"
                    break
                err_notes.append(st)
            elif bk == "gemini":
                res_obj, tok, cost, st = self._call_gemini_judge(judge_prompt)
                if res_obj is not None:
                    parsed = res_obj
                    used_backend = "gemini"
                    break
                err_notes.append(st)

        if parsed is None:
            return {"ok": False, "skipped_reason": "no_llm_judge_available", "details": err_notes}

        score, verdict_zh, hint_zh = self._extract_grade(parsed)
        # Apply real Darwinian reward / penalty to the organism's alive cells
        org_cells = [
            c for c in self.runtime.store.alive_cells()
            if (c.organism_id or "org_prime") == target_org.organism_id and c.kind == "differentiated"
        ]
        reward_delta = round(score * (3.2 if score >= 0 else 2.4), 3)
        for c in org_cells:
            if reward_delta >= 0:
                c.positive_feedback += 1
            else:
                c.negative_feedback += 1
            self.runtime.metabolism.adjust(c, reward_delta, f"llm_verify({used_backend}:{score:+.2f})")

        # Update verification track record, then run scarce merit allocation!
        tr = dict(target_org.traits or {})
        had_priv = bool(tr.get("llm_evolution_privilege"))
        tr["last_verify_score"] = score
        tr["verify_count"] = int(tr.get("verify_count", 0)) + 1
        if score >= 0.40:
            tr["verification_wins"] = int(tr.get("verification_wins", 0)) + 1
        target_org.traits = tr
        self.runtime.store.save_organism(target_org)

        # System 2 -> System 1 Compilation: compile LLM verdict into permanent egglog Datalog facts
        # so future self-improvement runs locally in Rust egglog at 0 tokens!
        if self.symbolic is not None:
            try:
                self.symbolic.compile_verdict_to_fact(
                    organism_id=target_org.organism_id,
                    score=score,
                    verdict_zh=verdict_zh,
                    hint_zh=hint_zh,
                    backend=used_backend,
                )
                self.symbolic.run_reasoning_and_synthesis(force=True)
            except Exception:
                pass

        # Re-evaluate scarce privilege seats immediately after real verification evidence!
        self.evaluate_and_allocate_privileges(force=True)
        refreshed_org = self.runtime.store.get_organism(target_org.organism_id)
        granted_priv = bool(
            not had_priv and refreshed_org is not None and (refreshed_org.traits or {}).get("llm_evolution_privilege")
        )

        run_rec = {
            "id": f"ver_{uuid.uuid4().hex[:8]}",
            "organism_id": target_org.organism_id,
            "organism_name": target_org.name,
            "backend": used_backend,
            "output_id": out_id,
            "topic": out_topic,
            "summary": out_title[:240],
            "score": score,
            "verdict_zh": verdict_zh,
            "hint_zh": hint_zh,
            "reward_delta": reward_delta,
            "granted_privilege": granted_priv,
            "tokens_used": tok,
            "cost_usd": cost,
            "ts": now,
        }
        self.runtime.store.record_verification_run(run_rec)
        self._last_verify_ts = now
        if not force:
            self._auto_verify_timestamps.append(now)

        msg = (
            f"⚖️ LLM 真实价值验真 [{used_backend}]：「{target_org.name}」得分 {score:+.2f} "
            f"({'奖励' if reward_delta >= 0 else '惩罚'} {reward_delta:+.2f} E) — {verdict_zh}"
            + (" · ⚡ 已自动授予特权 LLM 进化资格！" if granted_priv else "")
        )
        self.runtime.store.record_organism_event(
            kind="llm_verified",
            actor_org_id=target_org.organism_id,
            summary=msg,
            details=run_rec,
            ts=now,
        )
        self.runtime.bus.publish(
            Signal(
                topic="env.verification.verdict",
                source=f"verifier:{used_backend}",
                payload=run_rec,
            )
        )
        return {"ok": True, "run": run_rec, "summary": msg}

    def run_privileged_llm_evolution(
        self,
        *,
        organism_id: str | None = None,
        backend: str = "auto",
        force: bool = False,
    ) -> dict[str, Any]:
        """Allow organisms with `llm_evolution_privilege=True` to bypass the hourly LLM quota cap
        and trigger genuine LLM-backed evolution via Gemini OR Tracker Interact LLM API!"""
        now = time.time()
        self._auto_priv_evo_timestamps = [t for t in self._auto_priv_evo_timestamps if now - t < 86400.0]
        if not force and len(self._auto_priv_evo_timestamps) >= self.max_auto_priv_evo_per_day:
            return {"ok": False, "skipped_reason": "privileged_evo_daily_cap_reached"}

        alive_orgs = self.runtime.store.list_organisms(status="alive")
        privileged = [o for o in alive_orgs if (o.traits or {}).get("llm_evolution_privilege")]
        target = (
            next((o for o in privileged if o.organism_id == organism_id), None)
            if organism_id
            else (privileged[0] if privileged else None)
        )
        if target is None:
            return {"ok": False, "skipped_reason": "no_privileged_organism"}

        last_ts = self._last_priv_evo_ts.get(target.organism_id, 0.0)
        if not force and (now - last_ts) < self.privileged_evo_cooldown_sec:
            return {"ok": False, "skipped_reason": "privileged_organism_cooldown"}

        used_backend = ""
        details: dict[str, Any] = {}
        summary = ""

        # Option A: Direct Gemini StemCell DNA evolution bypassing hourly quota
        if backend in ("auto", "gemini") and self.stem is not None and getattr(self.stem.brain, "driver_name", "") != "local-heuristic":
            rep = self.stem.evolve_once(force=True, bypass_quota=True)
            used_backend = f"gemini_bypass({rep.driver})"
            details = {
                "applied": rep.applied,
                "rejected": rep.rejected,
                "driver": rep.driver,
                "bypassed_quota": True,
            }
            taught_rule = None
            if self.symbolic is not None:
                rule_prompt = (
                    f"请为数字生命体「{target.name}」（目标：{target.stem_goal}）生成一条合法的 egglog Datalog `(rule ...)` 或 `(rewrite ...)`，"
                    "仅允许使用已有关系 `org_verdict`/`org_guild`/`owner_focus`/`need_upgrade` 与算子 `FetchBody`/`ExtractBullets`/`CrossCorrelate`/`Dedup`/`FilterNovel`/`ScoreOwner`。"
                    "只返回单条 S-表达式规则。"
                )
                r_obj, _, _, _ = self._call_gemini_judge(rule_prompt)
                if r_obj is not None:
                    raw_r = str(r_obj.get("raw_text") or r_obj.get("rule") or r_obj)
                    tr_res = self.symbolic.synthesize_rule_from_llm_guidance(
                        target.organism_id, raw_r, source="llm_gemini_privileged"
                    )
                    if tr_res.get("ok"):
                        taught_rule = tr_res["rule"]["expr"]
                        self.symbolic.run_reasoning_and_synthesis(force=True)
            if taught_rule:
                details["taught_egglog_rule"] = taught_rule
            summary = (
                f"⚡ 特权无视限额 LLM 进化 [{used_backend}]：「{target.name}」绕过每小时配额完成结构进化"
                f"（应用 {len(rep.applied)} 项，拒绝 {len(rep.rejected)} 项"
                + ("，并向 egglog 注入 1 条新符号规则" if taught_rule else "")
                + "）"
            )
        # Option B: Tracker Interact LLM API guided evolution -> compiles into permanent egglog rule!
        elif backend in ("auto", "tracker_llm") and self.get_tracker_llm_url():
            res_obj, st = self._call_tracker_llm(
                f"为特权生命体「{target.name}」生成下一步认知与信息深度加工改进建议（目标：{target.stem_goal}）",
                f"traits={json.dumps(target.traits or {}, ensure_ascii=False)[:600]}",
                target.name,
                15.0,
            )
            if res_obj is None:
                return {"ok": False, "skipped_reason": f"tracker_llm_failed:{st}"}
            used_backend = "tracker_llm_bypass"
            tr = dict(target.traits or {})
            tr["evolution_level"] = int(tr.get("evolution_level", 0)) + 1
            guidance = str(res_obj.get("summary") or res_obj.get("raw_text") or res_obj)[:240]
            tr["last_privileged_guidance"] = guidance
            target.traits = tr
            self.runtime.store.save_organism(target)
            taught_rule = None
            if self.symbolic is not None:
                tr_res = self.symbolic.synthesize_rule_from_llm_guidance(
                    target.organism_id, guidance, source="llm_tracker_privileged"
                )
                if tr_res.get("ok"):
                    taught_rule = tr_res["rule"]["expr"]
                    self.symbolic.run_reasoning_and_synthesis(force=True)
            details = {"guidance": guidance, "taught_egglog_rule": taught_rule, "bypassed_quota": True}
            summary = (
                f"⚡ 特权无视限额 LLM 进化 [tracker_llm]：「{target.name}」升阶至 Lv.{tr['evolution_level']}"
                + (" 并向 egglog 编译注入新规则" if taught_rule else "")
            )
        else:
            return {"ok": False, "skipped_reason": "no_llm_backend_configured_for_privileged_evolution"}

        self._last_priv_evo_ts[target.organism_id] = now
        if not force:
            self._auto_priv_evo_timestamps.append(now)
        self.runtime.store.record_organism_event(
            kind="privileged_llm_evolve",
            actor_org_id=target.organism_id,
            summary=summary,
            details={"backend": used_backend, **details},
            ts=now,
        )
        return {"ok": True, "organism_id": target.organism_id, "backend": used_backend, "summary": summary, "details": details}

    def status(self) -> dict[str, Any]:
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        max_slots = self.compute_scarce_privilege_slots(len(alive_orgs))
        priv_orgs = [
            {
                "organism_id": o.organism_id,
                "name": o.name,
                "source": str((o.traits or {}).get("llm_privilege_source") or "auto"),
                "merit": float((o.traits or {}).get("llm_merit_score", 0.0)),
                "reason": str((o.traits or {}).get("llm_privilege_reason") or "系统自动择优授予"),
                "verification_wins": int((o.traits or {}).get("verification_wins", 0)),
                "last_verify_score": (o.traits or {}).get("last_verify_score"),
            }
            for o in alive_orgs
            if (o.traits or {}).get("llm_evolution_privilege")
        ]
        return {
            "tracker_llm_configured": bool(self.get_tracker_llm_url()),
            "verify_cooldown_sec": self.verify_cooldown_sec,
            "privileged_evo_cooldown_sec": self.privileged_evo_cooldown_sec,
            "auto_verifies_today": len(self._auto_verify_timestamps),
            "max_auto_verifies_per_day": self.max_auto_verifies_per_day,
            "auto_priv_evo_today": len(self._auto_priv_evo_timestamps),
            "max_auto_priv_evo_per_day": self.max_auto_priv_evo_per_day,
            "privilege_slots": {
                "used": len(priv_orgs),
                "max_slots": max_slots,
                "alive_organisms": len(alive_orgs),
                "scarcity_pct": int(round((max_slots / max(1, len(alive_orgs))) * 100)),
            },
            "privileged_organisms": priv_orgs,
            "stats": self.runtime.store.verification_stats(),
            "recent_runs": self.runtime.store.list_verification_runs(limit=15),
        }
