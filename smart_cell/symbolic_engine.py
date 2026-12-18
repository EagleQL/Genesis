from __future__ import annotations

from collections import OrderedDict
import ast as py_ast
import hashlib
import html as html_lib
import json as py_json
import random
import re
import threading
import time
import urllib.request
import uuid
from typing import Any, Callable

import egglog.bindings as egg_b

from .explorer import is_safe_public_url
from .runtime import CellRuntime
from .types import CellStatus, Signal

USER_AGENT = "Zaowu-Genesis-Egglog/1.0"

# Core homoiconic S-expression algebra + algebraic rewrite rules + Datalog symbolic inference
# Executed natively inside Rust egglog (zero GPU, zero LLM tokens, microsecond fixpoint!)
EGGLOG_CORE_PRELUDE = """
; ─── 1. Homoiconic S-Expression Skill Pipeline Algebra ───
(datatype Pipe
  (Raw String)
  (Clean Pipe)
  (Dedup Pipe)
  (FilterNovel Pipe i64)
  (FetchBody Pipe)
  (ExtractBullets Pipe i64)
  (CrossCorrelate Pipe)
  (ScoreOwner Pipe String)
  (EmitDigest Pipe String))

; ─── 2. E-Graph Algebraic Equivalence & Cost-Optimal Rewrites ───
; Idempotence: eliminate duplicate stages automatically
(rewrite (Clean (Clean x)) (Clean x))
(rewrite (Dedup (Dedup x)) (Dedup x))
(rewrite (FetchBody (FetchBody x)) (FetchBody x))
(rewrite (CrossCorrelate (CrossCorrelate x)) (CrossCorrelate x))
(rewrite (ScoreOwner (ScoreOwner x g1) g2) (ScoreOwner x g2))

; Filter & extraction fusion
(rewrite (FilterNovel (FilterNovel x a) b) (FilterNovel x (max a b)))
(rewrite (ExtractBullets (ExtractBullets x a) b) (ExtractBullets x (min a b)))

; Cost-saving hoist (:subsume guarantees Rust E-Graph NEVER extracts wasteful post-fetch filters!):
(rewrite (Dedup (FetchBody x)) (FetchBody (Dedup x)) :subsume)
(rewrite (FilterNovel (FetchBody x) n) (FetchBody (FilterNovel x n)) :subsume)
(rewrite (Clean (Dedup x)) (Dedup (Clean x)) :subsume)

; Canonical ordering of enrichment stages
(rewrite (ExtractBullets (CrossCorrelate x) n) (CrossCorrelate (ExtractBullets x n)) :subsume)

; ─── 3. Datalog Multi-Hop Symbolic Knowledge & Autonomous Upgrade Deduction ───
(relation org_verdict (String String i64))
(relation org_guild (String String))
(relation org_has_op (String String))
(relation owner_focus (String))
(relation need_upgrade (String String String))

; Rule 1: Negative LLM verification citing shallow headline -> auto-compile FetchBody + ExtractBullets!
(rule ((org_verdict o "shallow_headline" s) (< s 0))
      ((need_upgrade o "insert_fetch_and_bullets" "验真指出仅复述标题无正文要点，Datalog规则自动注入FetchBody+ExtractBullets")))

; Rule 2: Negative verification citing redundancy/noise -> auto-compile Dedup + FilterNovel!
(rule ((org_verdict o "redundant_noise" s) (< s 0))
      ((need_upgrade o "insert_dedup_and_novelty" "验真指出同质重复噪音，Datalog规则自动注入Dedup+FilterNovel(60)")))

; Rule 3: Negative verification citing missing context/analysis -> auto-compile CrossCorrelate!
(rule ((org_verdict o "missing_context" s) (< s 0))
      ((need_upgrade o "insert_cross_correlate" "验真指出缺乏跨事件洞察分析，Datalog规则自动注入CrossCorrelate")))

; Rule 4: Organism matches owner's active focus guild -> align ScoreOwner automatically!
(rule ((org_guild o g) (owner_focus g))
      ((need_upgrade o "align_owner_score" "命中主人当前活跃习惯食谱，Datalog规则自动加挂ScoreOwner相关性评分")))
"""


_BOILERPLATE_RE = re.compile(
    r"(?:skip to content|navigation menu|sign in|sign up|toggle navigation|cookie policy|accept cookies|"
    r"all rights reserved|privacy policy|terms of service|@media\b|font-size\s*:|background-color\s*:|"
    r"display\s*:\s*(?:flex|grid|none|block)|border-radius\s*:|margin\s*:|padding\s*:)",
    re.I,
)
_CORR_STOPWORDS: frozenset[str] = frozenset({
    "wiki", "github", "push", "pull", "issue", "create", "delete", "news", "arxiv",
    "http", "https", "www", "com", "org", "env", "the", "and", "for", "with", "from",
    "that", "this", "into", "over", "about", "after", "under", "update", "event",
})


def _strip_brackets_prefix(title: str) -> str:
    s = str(title or "").strip()
    while s.startswith("["):
        end = s.find("]")
        if end == -1:
            break
        s = s[end + 1 :].strip()
    return s


def _semantic_tokens(text: str) -> set[str]:
    low = text.lower()
    toks = {w for w in re.findall(r"[a-z0-9]{4,}", low) if w not in _CORR_STOPWORDS}
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", low):
        if len(chunk) == 2:
            toks.add(chunk)
        else:
            for i in range(len(chunk) - 1):
                toks.add(chunk[i : i + 2])
    return toks


def _is_clean_prose_line(s: str) -> bool:
    txt = s.strip()
    if len(txt) < 16:
        return False
    if _BOILERPLATE_RE.search(txt):
        return False
    # Reject CSS/code blocks or raw dict dumps with high punctuation ratio
    if ("{" in txt and "}" in txt and ":" in txt) or txt.startswith((".", "#", "@", "/*", "{")):
        return False
    punct = sum(1 for ch in txt if ch in "{}[];=<>\\|")
    if punct >= max(4, len(txt) // 10):
        return False
    return True


def _unwrap_summary_text(raw: str) -> str:
    txt = str(raw or "").strip()
    if txt.startswith("{") and txt.endswith("}"):
        try:
            obj = py_ast.literal_eval(txt)
            if isinstance(obj, dict):
                parts = [str(obj.get(k) or "").strip() for k in ("summary", "body", "title") if obj.get(k)]
                deduped = list(dict.fromkeys(p for p in parts if p and not p.startswith("env •")))
                if deduped:
                    return " — ".join(deduped)
        except Exception:
            pass
    return txt


def _extract_clean_article_text(raw_html: str) -> str:
    """Extract clean semantic prose paragraphs from HTML, stripping CSS, navbars, headers, footers, and forms."""
    # Remove non-content structural blocks first
    stripped = re.sub(r"(?is)<!--.*?-->", " ", raw_html)
    stripped = re.sub(
        r"(?is)<(script|style|noscript|svg|nav|header|footer|aside|form|button|select|iframe)[^>]*>.*?</\1>",
        " ",
        stripped,
    )
    # Prefer <article> or <main> container when present
    m_art = re.search(r"(?is)<article\b[^>]*>(.*?)</article>", stripped) or re.search(
        r"(?is)<main\b[^>]*>(.*?)</main>", stripped
    )
    scope = m_art.group(1) if m_art else stripped

    # Extract clean <p> and <li> paragraphs first
    paras: list[str] = []
    for pm in re.finditer(r"(?is)<(?:p|li|h2|h3)\b[^>]*>(.*?)</(?:p|li|h2|h3)>", scope):
        plain = re.sub(r"(?s)<[^>]+>", " ", pm.group(1))
        plain = re.sub(r"\s+", " ", html_lib.unescape(plain)).strip()
        if _is_clean_prose_line(plain):
            paras.append(plain)
        if sum(len(x) for x in paras) >= 2200:
            break
    if paras:
        return "\n".join(paras)[:2400]

    # Fallback: stripped scope filtered line-by-line
    plain_all = re.sub(r"(?s)<[^>]+>", "\n", scope)
    lines = [
        re.sub(r"\s+", " ", html_lib.unescape(ln)).strip()
        for ln in plain_all.splitlines()
    ]
    good = [ln for ln in lines if _is_clean_prose_line(ln)]
    return "\n".join(good)[:2400]


def _esc_str(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", " ")[:180]


def parse_sexpr(text: str) -> Any:
    """Minimal safe S-expression parser for homoiconic egglog Pipe terms."""
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|\(|\)|[^\s()]+', text.strip())
    if not tokens:
        raise ValueError("empty_sexpr")
    pos = 0

    def _read() -> Any:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("unexpected_eof")
        tok = tokens[pos]
        pos += 1
        if tok == "(":
            lst = []
            while pos < len(tokens) and tokens[pos] != ")":
                lst.append(_read())
            if pos >= len(tokens) or tokens[pos] != ")":
                raise ValueError("unclosed_paren")
            pos += 1
            return lst
        if tok == ")":
            raise ValueError("unexpected_rparen")
        if tok.startswith('"') and tok.endswith('"'):
            return tok[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        if re.fullmatch(r"-?\d+", tok):
            return int(tok)
        return tok

    ast_node = _read()
    return ast_node


def format_sexpr(node: Any) -> str:
    if isinstance(node, list):
        return "(" + " ".join(format_sexpr(x) for x in node) + ")"
    if isinstance(node, int):
        return str(node)
    if isinstance(node, str):
        # Operators are PascalCase symbols; string args are quoted
        return node
    return str(node)


def extract_ops(sexpr: str) -> set[str]:
    """Return the set of operator symbols used in an egglog S-expression pipeline."""
    ops: set[str] = set()
    for m in re.finditer(r"\(([A-Z][A-Za-z0-9_]*)", sexpr):
        ops.add(m.group(1))
    return ops


def default_pipeline_for_organism(org_id: str, guild_code: str = "omnivore_feeder") -> str:
    topic_map = {
        "system_feeder": "env.sys",
        "web_feeder": "env.world",
        "human_work_feeder": "env.work",
        "game_feeder": "env.game",
        "omnivore_feeder": "env.all",
    }
    raw_t = topic_map.get(guild_code, "env.all")
    # Default pipeline includes FetchBody + ExtractBullets so every newborn organism
    # immediately produces enriched digests at 0 tokens. The E-Graph optimizer hoists
    # Dedup/FilterNovel before FetchBody (cost-saving :subsume rewrites), so execution
    # order remains optimal: Dedup → FetchBody → ExtractBullets → EmitDigest.
    return f'(EmitDigest (ExtractBullets (FetchBody (Dedup (Clean (Raw "{raw_t}")))) 4) "info")'


def _inject_before_emit(sexpr: str, wrapper_fn: Callable[[str], str]) -> str:
    """Safely wrap the inner pipeline expression right inside (EmitDigest <inner> "<sev>")."""
    s = sexpr.strip()
    m = re.match(r'^\(EmitDigest\s+(.+)\s+("[^"]*")\)$', s)
    if m:
        inner, sev = m.group(1).strip(), m.group(2)
        return f"(EmitDigest {wrapper_fn(inner)} {sev})"
    return wrapper_fn(s)


def classify_verdict_weaknesses(verdict_zh: str, hint_zh: str, score: float) -> list[str]:
    """Compile natural-language LLM verification verdict into structured symbolic weakness tags
    for permanent egglog Datalog reasoning."""
    txt = f"{verdict_zh} {hint_zh}".lower()
    tags: list[str] = []
    if score < 0.2:
        if any(k in txt for k in ("复述", "标题", "原文", "要点", "展开", "浅", "无摘要", "headline", "shallow", "bullet", "body")):
            tags.append("shallow_headline")
        if any(k in txt for k in ("重复", "同质", "噪音", "冗余", "redundant", "duplicate", "noise")):
            tags.append("redundant_noise")
        if any(k in txt for k in ("分析", "洞察", "深度", "关联", "背景", "context", "analysis", "insight")):
            tags.append("missing_context")
        if not tags:
            tags.append("shallow_headline")
    elif score >= 0.55:
        tags.append("high_value_verified")
    return tags


class EgglogSymbolicBrain:
    """Rust `egglog` E-Graph + Datalog Symbolic Reasoning & Homoiconic Program Synthesis Engine.

    Replaces brittle Python string edits with genuine non-neural symbolic intelligence:
      1) Homoiconic S-expression skill pipelines optimized via Rust E-Graph equality saturation;
      2) Multi-hop Datalog rule deduction compiling LLM verification verdicts into permanent rules;
      3) Provable algebraic convergence of equivalent pipelines to minimum-cost canonical forms;
      4) Real 0-token local execution of synthesized pipelines using Python atomic primitives.
    """

    def __init__(
        self,
        runtime: CellRuntime,
        *,
        fetcher: Callable[[str], bytes] | None = None,
        cooldown_sec: float = 15.0,
    ) -> None:
        self.runtime = runtime
        self._fetcher = fetcher or self._default_http_get
        self.cooldown_sec = cooldown_sec
        self._last_run_ts: float = 0.0
        self.total_rewrites: int = 0
        self.total_deductions: int = 0
        self.total_local_executions: int = 0
        self.total_outputs_enriched: int = 0
        self.total_outputs_filtered: int = 0
        self.total_llm_rules_taught: int = 0
        self.total_crossovers: int = 0
        self._dedup_lock = threading.Lock()
        self._seen_dedup: OrderedDict[str, None] = OrderedDict()
        self._domain_fail_counts: dict[str, int] = {}
        self._domain_cooldown_until: dict[str, float] = {}

    @staticmethod
    def _default_http_get(url: str) -> bytes:
        ok, reason = is_safe_public_url(url)
        if not ok:
            raise ValueError(f"blocked_url:{reason}")
        from .explorer import _SafeRedirectHandler
        opener = urllib.request.build_opener(_SafeRedirectHandler())
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with opener.open(req, timeout=4.5) as resp:
            return resp.read(192 * 1024)

    def crossover_organism_pipelines(
        self,
        donor_org_id: str | None = None,
        recipient_org_id: str | None = None,
    ) -> dict[str, Any]:
        """0-Token Homoiconic S-Expression Gene Crossover:
        Graft an advantageous operator sub-gene from a higher-merit/richer organism's egglog
        pipeline into a simpler organism, then run Rust E-Graph equality saturation to optimize."""
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if len(alive_orgs) < 2:
            return {"ok": False, "skipped_reason": "need_at_least_2_alive_organisms"}

        def _op_score(o: Any) -> float:
            tr = o.traits or {}
            # Heavily weight merit over pipeline complexity
            return float(tr.get("llm_merit_score", 0.0)) * 1.5 - (len(extract_ops(str(tr.get("egglog_pipeline") or ""))) * 0.1)

        donor = (
            next((o for o in alive_orgs if o.organism_id == donor_org_id), None)
            if donor_org_id
            else max(alive_orgs, key=_op_score)
        )
        # Allow broader dissemination by picking a recipient randomly from the lower half merit pool
        candidates = [o for o in alive_orgs if donor and o.organism_id != donor.organism_id]
        if not candidates:
            return {"ok": False, "skipped_reason": "no_eligible_crossover_pair"}
        
        recipient = (
            next((o for o in candidates if o.organism_id == recipient_org_id), None)
            if recipient_org_id
            else max(candidates, key=lambda o: float((o.traits or {}).get("llm_merit_score", 0.0)) + random.random() * 0.5)
        )
        if donor is None or recipient is None or donor.organism_id == recipient.organism_id:
            return {"ok": False, "skipped_reason": "no_eligible_crossover_pair"}

        d_pipe = str((donor.traits or {}).get("egglog_pipeline") or default_pipeline_for_organism(donor.organism_id))
        r_tr = dict(recipient.traits or {})
        r_pipe = str(r_tr.get("egglog_pipeline") or default_pipeline_for_organism(recipient.organism_id))
        d_ops = extract_ops(d_pipe)
        r_ops = extract_ops(r_pipe)

        graftable = ("FetchBody", "ExtractBullets", "CrossCorrelate", "FilterNovel", "ScoreOwner")
        new_op = next((op for op in graftable if op in d_ops and op not in r_ops), None)
        if new_op is None:
            return {"ok": False, "skipped_reason": "recipient_already_has_donor_genes"}

        if new_op == "FetchBody":
            hybrid = _inject_before_emit(r_pipe, lambda inner: f"(FetchBody {inner})")
        elif new_op == "ExtractBullets":
            hybrid = _inject_before_emit(r_pipe, lambda inner: f"(ExtractBullets {inner} 4)")
        elif new_op == "CrossCorrelate":
            hybrid = _inject_before_emit(r_pipe, lambda inner: f"(CrossCorrelate {inner})")
        elif new_op == "FilterNovel":
            hybrid = _inject_before_emit(r_pipe, lambda inner: f"(FilterNovel {inner} 60)")
        else:
            guild = str(r_tr.get("feeding_guild") or "omnivore_feeder")
            hybrid = _inject_before_emit(r_pipe, lambda inner: f'(ScoreOwner {inner} "{_esc_str(guild)}")')

        opt = self.optimize_pipeline_egraph(hybrid)
        final_pipe = opt["optimized"]
        now = time.time()
        r_tr["egglog_pipeline"] = final_pipe
        r_tr["egglog_canonical_id"] = opt["canonical_id"]
        r_tr["egglog_cost"] = opt["egraph_cost"]
        r_tr["egglog_ops"] = opt["ops"]
        r_tr["egglog_updated_at"] = now
        recipient.traits = r_tr
        self.runtime.store.save_organism(recipient)
        self.total_crossovers += 1

        msg = (
            f"🦀 egglog 跨体基因交叉：将「{donor.name}」的 `{new_op}` 算子嫁接至「{recipient.name}」"
            f"并经 E-Graph 化简为 `{final_pipe}` (代价 {opt['egraph_cost']})"
        )
        self.runtime.store.record_organism_event(
            kind="symbolic_evolved",
            actor_org_id=recipient.organism_id,
            target_org_id=donor.organism_id,
            summary=msg,
            details={"op_grafted": new_op, "pipeline": final_pipe, "cost": opt["egraph_cost"]},
            ts=now,
        )
        return {"ok": True, "op_grafted": new_op, "recipient_id": recipient.organism_id, "donor_id": donor.organism_id, "pipeline": final_pipe, "summary": msg}

    def _recover_trace_context(self, trace_id: str) -> dict[str, Any]:
        """Recover original URL/summary from the root env.* signal of the same trace_id
        in case intermediate L1/L2/L3 cells only forwarded a terse headline."""
        if not trace_id:
            return {}
        try:
            with self.runtime.store._lock:
                row = self.runtime.store.conn.execute(
                    "SELECT payload FROM signals WHERE trace_id = ? ORDER BY depth ASC, ts ASC LIMIT 1",
                    (trace_id,),
                ).fetchone()
            if row and row["payload"]:
                import json as _json
                p = _json.loads(row["payload"])
                if isinstance(p, dict):
                    return p
        except Exception:
            pass
        return {}

    def enrich_output_payload(self, signal: Signal) -> dict[str, Any] | None:
        """Closed-loop runtime takeover: execute the emitting organism's evolved `egglog_pipeline`
        directly on outgoing `user.digest` / `user.alert` signals at 0 tokens / 0 GPU!
        Returns enriched payload dict, or None if the organism's symbolic Dedup/FilterNovel drops noise."""
        payload = dict(signal.payload) if isinstance(signal.payload, dict) else {}
        severity = str(payload.get("severity", "info")).lower()
        src_cell = self.runtime.store.get_cell(signal.source)
        org_id = (src_cell.organism_id if src_cell else "org_prime") or "org_prime"
        org = self.runtime.store.get_organism(org_id)
        if org is None:
            return payload
        # Always filter internal echoes, bot spam, and routine calm telemetry BEFORE pipeline lookup
        # so newborn organisms without their own evolved pipeline yet can never leak low-value noise!
        raw_title_chk = str(payload.get("title") or "")
        raw_body_chk = str(payload.get("body") or payload.get("summary") or "")
        low_chk = (raw_title_chk + " " + raw_body_chk).lower()
        if severity != "critical" and (
            "env.organism." in low_chk
            or "已合成并写入受限知识简报" in raw_title_chk
            or "已更新结构化情报索引" in raw_title_chk
            or "已追加生命体演化自省日记" in raw_title_chk
            or "已导出宿主机协作行动卡片" in raw_title_chk
            or "平稳巡检" in raw_body_chk
            or "[气象平衡囊]" in raw_title_chk
            or "house of representatives election" in low_chk
            or "[bot] ->" in low_chk
            or "dependabot[bot]" in low_chk
            or "zackbot" in low_chk
        ):
            self.total_outputs_filtered += 1
            return None

        tr = org.traits or {}
        pipe = str(tr.get("egglog_pipeline") or "").strip()
        if not pipe:
            # Inherit parent's or Prime's evolved canonical pipeline so newborn organisms immediately
            # enrich digests (article fetch + bullets + cross-correlation) at 0 tokens!
            fallback_ids = ([org.parent_organism_id] if org.parent_organism_id else []) + ["org_prime"]
            for fid in fallback_ids:
                forg = self.runtime.store.get_organism(fid)
                if forg and isinstance(forg.traits, dict) and str(forg.traits.get("egglog_pipeline") or "").strip():
                    pipe = str(forg.traits["egglog_pipeline"]).strip()
                    break
        if not pipe:
            # Final fallback: use the canonical default pipeline with FetchBody + ExtractBullets
            # so even organisms with no stored pipeline still get 0-token enrichment!
            guild = str(org.traits.get("feeding_guild") or "omnivore_feeder")
            pipe = default_pipeline_for_organism(org.organism_id, guild)

        # Recover root URL/summary if intermediate cells stripped it
        root_ctx = self._recover_trace_context(signal.trace_id)
        exec_in = {
            "title": str(payload.get("title") or root_ctx.get("title") or signal.topic),
            "summary": str(payload.get("body") or payload.get("summary") or root_ctx.get("summary") or ""),
            "body": str(payload.get("body_text") or ""),
            "url": str(payload.get("url") or payload.get("link") or root_ctx.get("url") or root_ctx.get("link") or ""),
            "novelty_pct": int(payload.get("novelty_pct", 80)),
        }
        try:
            res = self.execute_pipeline(pipe, exec_in, topic=signal.topic)
        except Exception:
            return payload

        if res.get("dropped"):
            # Never silence critical alerts; drop repetitive non-critical digest noise
            if severity == "critical":
                return payload
            self.total_outputs_filtered += 1
            return None

        out = res.get("output") or {}
        enriched_body = str(out.get("digest_body") or "").strip()
        orig_body = str(payload.get("body") or payload.get("summary") or "").strip()
        # Upgrade body whenever egglog extracted richer bullets, body text, or cross-event correlation
        if enriched_body and (
            out.get("bullets")
            or out.get("related")
            or len(enriched_body) > len(orig_body)
        ):
            payload["body"] = enriched_body[:1950]
            self.total_outputs_enriched += 1
        if out.get("url") and not payload.get("url"):
            payload["url"] = out["url"]
        payload["egglog_pipeline"] = pipe
        payload["egglog_trace"] = res.get("trace", [])
        payload["egglog_tokens"] = 0
        return payload

    def validate_and_install_rule(
        self,
        rule_expr: str,
        *,
        organism_id: str = "org_prime",
        rationale: str = "",
        source: str = "llm_taught",
    ) -> dict[str, Any]:
        """Sandbox-validate a candidate egglog `(rule ...)` or `(rewrite ...)` inside a fresh
        isolated Rust EGraph before persisting it to `symbolic_knowledge`."""
        expr = rule_expr.strip()
        if not (expr.startswith("(rule ") or expr.startswith("(rewrite ")):
            return {"ok": False, "error": "only_rule_or_rewrite_allowed"}
        lower = expr.lower()
        for forbidden in ("(include", "(output", "(clear", "(delete", "(run-schedule", "(push", "(pop", "(input"):
            if forbidden in lower:
                return {"ok": False, "error": f"forbidden_egglog_directive:{forbidden}"}

        # Validate inside a fresh isolated Rust EGraph alongside core prelude
        try:
            eg = egg_b.EGraph()
            test_prog = "\n".join([
                EGGLOG_CORE_PRELUDE,
                expr,
                '(let $probe (EmitDigest (FetchBody (Dedup (Clean (Raw "env.world")))) "info"))',
                "(run 4)",
                "(extract $probe)",
            ])
            eg.parse_and_run_program(test_prog)
        except Exception as exc:
            return {"ok": False, "error": f"egglog_validation_failed:{type(exc).__name__}:{str(exc)[:180]}"}

        now = time.time()
        rid = f"rule_{hashlib.sha256(expr.encode('utf-8')).hexdigest()[:12]}"
        rec = {
            "id": rid,
            "kind": "rule",
            "organism_id": organism_id,
            "expr": expr,
            "rationale": rationale[:300] or "通过 Rust egglog 沙盒校验的新符号规则",
            "source": source,
            "hits": 0,
            "ts": now,
        }
        self.runtime.store.save_symbolic_fact(rec)
        if source.startswith("llm"):
            self.total_llm_rules_taught += 1
        msg = f"🦀 egglog 符号规则习得 [{source}]：通过沙盒校验并永久载入规则 `{expr[:140]}`"
        self.runtime.store.record_organism_event(
            kind="symbolic_evolved",
            actor_org_id=organism_id,
            summary=msg,
            details={"rule_id": rid, "expr": expr, "source": source},
            ts=now,
        )
        return {"ok": True, "rule": rec, "summary": msg}

    def synthesize_rule_from_llm_guidance(
        self,
        organism_id: str,
        guidance_text: str,
        *,
        source: str = "llm_privileged",
    ) -> dict[str, Any]:
        """Extract an explicit `(rule ...)` / `(rewrite ...)` from LLM output if present,
        otherwise compile the LLM's natural-language evolution guidance into a valid egglog rule!"""
        m = re.search(r"\((?:rule|rewrite)\s+[\s\S]*\)", guidance_text.strip())
        if m:
            candidate = m.group(0).strip()
            # Balance parentheses cleanly
            depth = 0
            end_idx = 0
            for idx, ch in enumerate(candidate):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        end_idx = idx + 1
                        break
            if end_idx > 0:
                res = self.validate_and_install_rule(
                    candidate[:end_idx],
                    organism_id=organism_id,
                    rationale=f"由特权外脑 LLM 直接教授的 egglog 规则",
                    source=source,
                )
                if res.get("ok"):
                    return res

        # Structured compilation from natural-language guidance into a validated Datalog rule
        low = guidance_text.lower()
        if any(k in low for k in ("关联", "上下文", "趋势", "对比", "context", "correlate", "cross")):
            rule_expr = (
                f'(rule ((org_guild "{_esc_str(organism_id)}" g)) '
                f'((need_upgrade "{_esc_str(organism_id)}" "insert_cross_correlate" "特权LLM编译规则：持续执行跨事件关联分析")))'
            )
        elif any(k in low for k in ("原文", "深度", "要点", "摘要", "body", "bullet", "deep")):
            rule_expr = (
                f'(rule ((org_guild "{_esc_str(organism_id)}" g)) '
                f'((need_upgrade "{_esc_str(organism_id)}" "insert_fetch_and_bullets" "特权LLM编译规则：强制抓取原文并提炼结构化要点")))'
            )
        else:
            rule_expr = (
                f'(rule ((org_guild "{_esc_str(organism_id)}" g)) '
                f'((need_upgrade "{_esc_str(organism_id)}" "insert_dedup_and_novelty" "特权LLM编译规则：强化去重与高新颖度筛选")))'
            )
        return self.validate_and_install_rule(
            rule_expr,
            organism_id=organism_id,
            rationale=f"特权LLM指导编译：{guidance_text[:140]}",
            source=source,
        )

    def optimize_pipeline_egraph(self, sexpr: str, extra_rules: list[str] | None = None) -> dict[str, Any]:
        """Run native Rust egglog equality saturation + cost-optimal extraction on an S-expression pipeline."""
        t0 = time.perf_counter()
        eg = egg_b.EGraph()
        prog_parts = [EGGLOG_CORE_PRELUDE]
        for rule in (extra_rules or []):
            if rule.strip().startswith("("):
                prog_parts.append(rule.strip())
        prog_parts.append(f"(let $pipe {sexpr.strip()})")
        prog_parts.append("(run 8)")
        prog_parts.append("(extract $pipe)")
        program = "\n".join(prog_parts)

        outputs = eg.parse_and_run_program(program)
        elapsed_us = round((time.perf_counter() - t0) * 1_000_000.0, 1)

        extracted = sexpr.strip()
        cost = 0
        for item in outputs:
            if isinstance(item, egg_b.ExtractBest):
                extracted = str(item).strip()
                cost = int(item.cost)
                break

        changed = extracted != sexpr.strip()
        if changed:
            self.total_rewrites += 1
        canon_id = f"eg_{hashlib.sha256(extracted.encode('utf-8')).hexdigest()[:12]}"
        return {
            "ok": True,
            "input": sexpr.strip(),
            "optimized": extracted,
            "changed": changed,
            "egraph_cost": cost,
            "canonical_id": canon_id,
            "ops": sorted(extract_ops(extracted)),
            "elapsed_us": elapsed_us,
        }

    def check_pipelines_equivalent(self, sexpr_a: str, sexpr_b: str) -> dict[str, Any]:
        """Use Rust egglog E-Graph equality saturation to prove whether two differently written
        pipelines are algebraically equivalent and extract their shared optimal canonical form."""
        eg = egg_b.EGraph()
        prog = "\n".join([
            EGGLOG_CORE_PRELUDE,
            f"(let $pa {sexpr_a.strip()})",
            f"(let $pb {sexpr_b.strip()})",
            "(run 8)",
            "(extract $pa)",
            "(extract $pb)",
        ])
        outputs = eg.parse_and_run_program(prog)
        extracted = [str(item).strip() for item in outputs if isinstance(item, egg_b.ExtractBest)]
        opt_a = extracted[0] if len(extracted) > 0 else sexpr_a.strip()
        opt_b = extracted[1] if len(extracted) > 1 else sexpr_b.strip()
        equiv = opt_a == opt_b
        return {
            "equivalent": equiv,
            "canonical_a": opt_a,
            "canonical_b": opt_b,
            "shared_canonical": opt_a if equiv else None,
        }

    def compile_verdict_to_fact(
        self,
        organism_id: str,
        score: float,
        verdict_zh: str,
        hint_zh: str = "",
        backend: str = "tracker_llm",
    ) -> list[dict[str, Any]]:
        """System 2 -> System 1 Compilation: convert a one-time LLM verification critique
        into permanent egglog Datalog facts so future self-improvement runs locally at 0 tokens!"""
        now = time.time()
        tags = classify_verdict_weaknesses(verdict_zh, hint_zh, score)
        score_i64 = int(round(score * 100))
        saved: list[dict[str, Any]] = []
        for tag in tags:
            expr = f'(org_verdict "{_esc_str(organism_id)}" "{tag}" {score_i64})'
            rec = {
                "id": f"fact_{hashlib.sha256(f'{organism_id}:{tag}'.encode()).hexdigest()[:12]}",
                "kind": "fact",
                "organism_id": organism_id,
                "expr": expr,
                "rationale": f"由 {backend} 验真(分={score:+.2f})编译沉淀：{verdict_zh[:120]}",
                "source": f"compiled:{backend}",
                "hits": 1,
                "ts": now,
            }
            self.runtime.store.save_symbolic_fact(rec)
            saved.append(rec)
        return saved

    def bootstrap_from_verification_history(self) -> int:
        """Seed egglog Datalog knowledge from any existing verification_runs not yet compiled."""
        existing = self.runtime.store.list_symbolic_facts(kind="fact", limit=120)
        if existing:
            return 0
        runs = self.runtime.store.list_verification_runs(limit=20)
        count = 0
        for r in runs:
            facts = self.compile_verdict_to_fact(
                organism_id=str(r["organism_id"]),
                score=float(r["score"]),
                verdict_zh=str(r["verdict_zh"]),
                hint_zh=str(r.get("hint_zh", "")),
                backend=str(r.get("backend", "tracker_llm")),
            )
            count += len(facts)
        return count

    def run_reasoning_and_synthesis(
        self,
        *,
        owner_focus_guild: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Run full Rust egglog Datalog multi-hop deduction + homoiconic S-expression synthesis
        + E-Graph cost-optimal extraction across all living organisms (0 tokens, 0 GPU!)."""
        now = time.time()
        if not force and (now - self._last_run_ts) < self.cooldown_sec:
            return {"ok": False, "skipped_reason": "symbolic_reasoning_cooldown"}

        self.bootstrap_from_verification_history()
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        if not alive_orgs:
            return {"ok": False, "skipped_reason": "no_alive_organisms"}

        t0 = time.perf_counter()
        facts = self.runtime.store.list_symbolic_facts(kind="fact", limit=120)
        custom_rules = self.runtime.store.list_symbolic_facts(kind="rule", limit=40)

        prog_lines = [EGGLOG_CORE_PRELUDE]
        for r in custom_rules:
            if r["expr"].strip().startswith("("):
                prog_lines.append(r["expr"].strip())

        if owner_focus_guild:
            prog_lines.append(f'(owner_focus "{_esc_str(owner_focus_guild)}")')

        # Assert persisted Datalog facts (e.g. compiled from LLM verifications)
        for f in facts:
            if f["expr"].strip().startswith("("):
                prog_lines.append(f["expr"].strip())

        # Assert current organism guilds & current pipeline ops
        for o in alive_orgs:
            tr = dict(o.traits or {})
            guild = str(tr.get("feeding_guild") or "omnivore_feeder")
            pipe = str(tr.get("egglog_pipeline") or default_pipeline_for_organism(o.organism_id, guild))
            prog_lines.append(f'(org_guild "{_esc_str(o.organism_id)}" "{_esc_str(guild)}")')
            for op in extract_ops(pipe):
                prog_lines.append(f'(org_has_op "{_esc_str(o.organism_id)}" "{op}")')

        prog_lines.append("(run 8)")
        prog_lines.append("(print-function need_upgrade 100)")

        eg = egg_b.EGraph()
        outputs = eg.parse_and_run_program("\n".join(prog_lines))
        elapsed_us = round((time.perf_counter() - t0) * 1_000_000.0, 1)

        # Parse derived Datalog (need_upgrade org_id action_code rationale) tuples
        directives: list[tuple[str, str, str]] = []
        for item in outputs:
            if isinstance(item, egg_b.PrintFunctionOutput):
                txt = str(item)
                for m in re.finditer(r'\(need_upgrade\s+"([^"]+)"\s+"([^"]+)"\s+"([^"]+)"\)', txt):
                    directives.append((m.group(1), m.group(2), m.group(3)))

        # Deduplicate directives
        unique_dirs = list(dict.fromkeys(directives))
        self.total_deductions += len(unique_dirs)

        org_by_id = {o.organism_id: o for o in alive_orgs}
        dir_by_org: dict[str, list[tuple[str, str]]] = {}
        for oid, act, rat in unique_dirs:
            dir_by_org.setdefault(oid, []).append((act, rat))

        upgrades: list[dict[str, Any]] = []
        for o in alive_orgs:
            tr = dict(o.traits or {})
            guild = str(tr.get("feeding_guild") or "omnivore_feeder")
            cur_pipe = str(tr.get("egglog_pipeline") or default_pipeline_for_organism(o.organism_id, guild))
            new_pipe = cur_pipe
            applied_notes: list[str] = []
            ops = extract_ops(new_pipe)

            for act, rat in dir_by_org.get(o.organism_id, []):
                if act == "insert_fetch_and_bullets" and ("FetchBody" not in ops or "ExtractBullets" not in ops):
                    if "FetchBody" not in ops:
                        new_pipe = _inject_before_emit(new_pipe, lambda inner: f"(FetchBody {inner})")
                    if "ExtractBullets" not in ops:
                        new_pipe = _inject_before_emit(new_pipe, lambda inner: f"(ExtractBullets {inner} 4)")
                    applied_notes.append(rat)
                    ops = extract_ops(new_pipe)
                elif act == "insert_dedup_and_novelty" and ("Dedup" not in ops or "FilterNovel" not in ops):
                    if "Dedup" not in ops:
                        new_pipe = _inject_before_emit(new_pipe, lambda inner: f"(Dedup {inner})")
                    if "FilterNovel" not in ops:
                        new_pipe = _inject_before_emit(new_pipe, lambda inner: f"(FilterNovel {inner} 60)")
                    applied_notes.append(rat)
                    ops = extract_ops(new_pipe)
                elif act == "insert_cross_correlate" and "CrossCorrelate" not in ops:
                    new_pipe = _inject_before_emit(new_pipe, lambda inner: f"(CrossCorrelate {inner})")
                    applied_notes.append(rat)
                    ops = extract_ops(new_pipe)
                elif act == "align_owner_score" and "ScoreOwner" not in ops:
                    new_pipe = _inject_before_emit(new_pipe, lambda inner: f'(ScoreOwner {inner} "{_esc_str(guild)}")')
                    applied_notes.append(rat)
                    ops = extract_ops(new_pipe)

            # Always pass through Rust egglog E-Graph equality saturation to simplify & hoist cheap filters!
            opt = self.optimize_pipeline_egraph(new_pipe)
            final_pipe = opt["optimized"]
            changed = (final_pipe != cur_pipe) or (not tr.get("egglog_pipeline"))
            if changed:
                tr["egglog_pipeline"] = final_pipe
                tr["egglog_canonical_id"] = opt["canonical_id"]
                tr["egglog_cost"] = opt["egraph_cost"]
                tr["egglog_ops"] = opt["ops"]
                tr["egglog_updated_at"] = now
                o.traits = tr
                self.runtime.store.save_organism(o)

                if applied_notes or opt["changed"]:
                    note_txt = "；".join(applied_notes) if applied_notes else "E-Graph 等式饱和代数化简（前置低耗过滤算子）"
                    msg = (
                        f"🦀 egglog 符号自省升级：「{o.name}」零 Token 合成并化简基因管道 → `{final_pipe}` "
                        f"(代价 {opt['egraph_cost']} · {note_txt})"
                    )
                    self.runtime.store.record_organism_event(
                        kind="symbolic_evolved",
                        actor_org_id=o.organism_id,
                        summary=msg,
                        details={
                            "before": cur_pipe,
                            "after": final_pipe,
                            "canonical_id": opt["canonical_id"],
                            "cost": opt["egraph_cost"],
                            "notes": applied_notes,
                        },
                        ts=now,
                    )
                    upgrades.append({"organism_id": o.organism_id, "name": o.name, "pipeline": final_pipe, "cost": opt["egraph_cost"], "summary": msg})

        self._last_run_ts = now
        return {
            "ok": True,
            "engine": "egglog (Rust E-Graph + Datalog)",
            "elapsed_us": elapsed_us,
            "facts_loaded": len(facts),
            "directives_deduced": len(unique_dirs),
            "pipelines_upgraded": len(upgrades),
            "upgrades": upgrades[:8],
            "summary": (
                upgrades[0]["summary"]
                if upgrades
                else f"🦀 egglog 符号推理完成（{elapsed_us:.0f}µs · {len(facts)}条事实 · {len(unique_dirs)}条推导），全部生命体管道已达当前最优"
            ),
        }

    def execute_pipeline(
        self,
        sexpr: str,
        signal_payload: dict[str, Any],
        *,
        topic: str = "env.world.google_news",
        recent_signals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Execute a homoiconic egglog S-expression skill pipeline locally at 0 tokens / 0 GPU
        using real Python atomic primitives (including SSRF-safe body fetching & bullet extraction)."""
        ast_node = parse_sexpr(sexpr)
        trace: list[str] = []

        def _eval(node: Any) -> dict[str, Any] | None:
            if not isinstance(node, list) or not node:
                return None
            op = node[0]
            if op == "Raw":
                trace.append(f"Raw({node[1] if len(node) > 1 else topic})")
                raw_sum = _unwrap_summary_text(str(signal_payload.get("summary") or signal_payload.get("body") or ""))
                raw_body = _unwrap_summary_text(str(signal_payload.get("body") or ""))
                return {
                    "topic": topic,
                    "title": str(signal_payload.get("title") or ""),
                    "summary": raw_sum,
                    "url": str(signal_payload.get("url") or signal_payload.get("link") or ""),
                    "body_text": raw_body if raw_body != raw_sum else "",
                    "bullets": [],
                    "related": [],
                    "relevance": 0.5,
                    "novelty_pct": int(signal_payload.get("novelty_pct", 80)),
                }

            ctx = _eval(node[1]) if len(node) > 1 else None
            if ctx is None:
                return None

            if op == "Clean":
                ctx["title"] = re.sub(r"\s+", " ", html_lib.unescape(ctx["title"])).strip()
                ctx["summary"] = re.sub(r"\s+", " ", html_lib.unescape(ctx["summary"])).strip()
                trace.append("Clean")
                return ctx

            if op == "Dedup":
                fp = hashlib.sha256(f"{ctx['url']}|{ctx['title']}".lower().encode("utf-8")).hexdigest()[:16]
                with self._dedup_lock:
                    if fp in self._seen_dedup:
                        self._seen_dedup.move_to_end(fp)
                        trace.append("Dedup(dropped)")
                        return None
                    self._seen_dedup[fp] = None
                    while len(self._seen_dedup) > 2000:
                        self._seen_dedup.popitem(last=False)
                trace.append("Dedup(pass)")
                return ctx

            if op == "FilterNovel":
                thresh = int(node[2]) if len(node) > 2 else 50
                if ctx["novelty_pct"] < thresh:
                    trace.append(f"FilterNovel(<{thresh},dropped)")
                    return None
                trace.append(f"FilterNovel(>={thresh},pass)")
                return ctx

            if op == "FetchBody":
                url = ctx.get("url", "")
                if url and url.startswith("http") and not ctx.get("body_text"):
                    import urllib.parse as _up
                    host = (_up.urlparse(url).hostname or "").lower()
                    now_f = time.monotonic()
                    if host and self._domain_cooldown_until.get(host, 0.0) > now_f:
                        trace.append(f"FetchBody(domain_backoff:{host})")
                        return ctx
                    try:
                        # For GitHub repo URLs, query structured GitHub REST API instead of scraping HTML navbars!
                        gh_m = re.match(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?$", url.strip())
                        if gh_m and self._fetcher == self._default_http_get:
                            api_u = f"https://api.github.com/repos/{gh_m.group(1)}/{gh_m.group(2)}"
                            gh_raw = self._fetcher(api_u).decode("utf-8", errors="replace")
                            gh_obj = py_json.loads(gh_raw)
                            if isinstance(gh_obj, dict) and gh_obj.get("full_name"):
                                desc = str(gh_obj.get("description") or "").strip()
                                lang = str(gh_obj.get("language") or "未知语言")
                                stars = int(gh_obj.get("stargazers_count") or 0)
                                forks = int(gh_obj.get("forks_count") or 0)
                                topics = ", ".join((gh_obj.get("topics") or [])[:5])
                                # Drop 0-star personal staging/throwaway repos from polluting human digests!
                                if stars < 3 and forks == 0:
                                    ctx["low_signal_noise"] = True
                                    trace.append(f"FetchBody(low_star_gh_dropped:★{stars})")
                                    return None
                                ctx["body_text"] = (
                                    f"开源项目 {gh_obj['full_name']}（主要语言：{lang}，Stars：{stars}，Forks：{forks}）。\n"
                                    f"项目简介：{desc or '活跃开源代码库'}。"
                                    + (f"\n技术标签：{topics}。" if topics else "")
                                )
                            else:
                                ctx["body_text"] = ""
                        else:
                            raw = self._fetcher(url).decode("utf-8", errors="replace")
                            ctx["body_text"] = _extract_clean_article_text(raw)
                        if host:
                            self._domain_fail_counts.pop(host, None)
                            self._domain_cooldown_until.pop(host, None)
                        trace.append(f"FetchBody({len(ctx['body_text'])}ch)")
                    except Exception as exc:
                        if host:
                            fails = self._domain_fail_counts.get(host, 0) + 1
                            self._domain_fail_counts[host] = fails
                            if fails >= 3:
                                self._domain_cooldown_until[host] = now_f + min(900.0, 60.0 * (2 ** min(4, fails - 3)))
                        trace.append(f"FetchBody(fallback:{type(exc).__name__})")
                else:
                    trace.append("FetchBody(cached)")
                return ctx

            if op == "ExtractBullets":
                n = max(1, min(6, int(node[2]) if len(node) > 2 else 4))
                source_txt = _unwrap_summary_text(ctx.get("body_text") or ctx.get("summary") or ctx.get("title"))
                # Balanced splitting
                raw_sents = re.split(r"(?:[。！？\n]+|(?<=[^\dA-Za-z])[.!?](?:\s+|$)|(?<=[A-Za-z]{2})[.!?]\s+|[,;](?=\s))", source_txt)
                seen_s: set[str] = set()
                bullets: list[str] = []
                for s in raw_sents:
                    cand = s.strip()
                    if not _is_clean_prose_line(cand):
                        continue
                    key = cand[:32].lower()
                    if key in seen_s:
                        continue
                    seen_s.add(key)
                    bullets.append(cand[:160])
                    if len(bullets) >= n:
                        break
                if not bullets:
                    fallback = _unwrap_summary_text(ctx.get("summary") or ctx.get("title") or "")
                    if fallback:
                        bullets = [fallback[:160]]
                ctx["bullets"] = bullets
                trace.append(f"ExtractBullets({len(bullets)})")
                return ctx

            if op == "CrossCorrelate":
                sigs = recent_signals if recent_signals is not None else self.runtime.store.recent_signals(limit=40)
                norm_cur = _strip_brackets_prefix(ctx["title"]).lower()
                words = _semantic_tokens(norm_cur)
                matches: list[str] = []
                seen_norms: set[str] = {norm_cur}
                for s in sigs:
                    p = s.get("payload") if isinstance(s.get("payload"), dict) else {}
                    t2 = str(p.get("title") or "").strip()
                    if not t2:
                        continue
                    norm_t2 = _strip_brackets_prefix(t2).lower()
                    if not norm_t2 or norm_t2 in seen_norms or norm_t2 in norm_cur or norm_cur in norm_t2:
                        continue
                    w2 = _semantic_tokens(norm_t2)
                    overlap = words & w2
                    # Require meaningful semantic overlap (2+ substantive tokens or 1 rare 7+ char ASCII domain term)
                    if len(overlap) >= 2 or any(len(tok) >= 7 and tok.isascii() for tok in overlap):
                        seen_norms.add(norm_t2)
                        matches.append(_strip_brackets_prefix(t2)[:90])
                        if len(matches) >= 3:
                            break
                ctx["related"] = matches
                trace.append(f"CrossCorrelate({len(matches)})")
                return ctx

            if op == "ScoreOwner":
                guild = str(node[2]) if len(node) > 2 else "omnivore_feeder"
                ctx["relevance"] = round(min(1.0, ctx["relevance"] + 0.35), 2)
                ctx["aligned_guild"] = guild
                trace.append(f"ScoreOwner({guild})")
                return ctx

            if op == "EmitDigest":
                sev = str(node[2]) if len(node) > 2 else "info"
                ctx["severity"] = sev
                parts = []
                if ctx["bullets"]:
                    parts.append("核心要点：\n" + "\n".join(f"• {b}" for b in ctx["bullets"]))
                elif ctx["summary"]:
                    parts.append(ctx["summary"])
                if ctx["related"]:
                    parts.append("跨事件关联：\n" + "\n".join(f"↳ {r}" for r in ctx["related"]))
                ctx["digest_body"] = "\n\n".join(parts) or ctx["title"]
                trace.append(f"EmitDigest({sev})")
                return ctx

            return ctx

        result = _eval(ast_node)
        self.total_local_executions += 1
        return {
            "ok": True,
            "dropped": result is None,
            "trace": trace,
            "output": result,
            "tokens_used": 0,
        }

    def status(self) -> dict[str, Any]:
        alive_orgs = self.runtime.store.list_organisms(status="alive")
        facts = self.runtime.store.list_symbolic_facts(kind="fact", limit=60)
        rules = self.runtime.store.list_symbolic_facts(kind="rule", limit=30)
        pipelines = []
        canon_ids: set[str] = set()
        for o in alive_orgs:
            tr = o.traits or {}
            pipe = tr.get("egglog_pipeline")
            cid = tr.get("egglog_canonical_id")
            if pipe:
                if cid:
                    canon_ids.add(str(cid))
                pipelines.append(
                    {
                        "organism_id": o.organism_id,
                        "name": o.name,
                        "pipeline": pipe,
                        "canonical_id": cid or "",
                        "cost": tr.get("egglog_cost", 0),
                        "ops": tr.get("egglog_ops") or sorted(extract_ops(str(pipe))),
                    }
                )
        return {
            "engine": "egglog 14.0 (Rust E-Graph + Datalog)",
            "facts_count": len(facts),
            "custom_rules_count": len(rules),
            "total_rewrites": self.total_rewrites,
            "total_deductions": self.total_deductions,
            "total_local_executions": self.total_local_executions,
            "total_outputs_enriched": self.total_outputs_enriched,
            "total_outputs_filtered": self.total_outputs_filtered,
            "total_llm_rules_taught": self.total_llm_rules_taught,
            "total_crossovers": self.total_crossovers,
            "domain_backoffs": len(self._domain_cooldown_until),
            "active_pipelines": len(pipelines),
            "unique_canonical_pipelines": len(canon_ids),
            "recent_facts": facts[:8],
            "pipelines": pipelines[:12],
        }
