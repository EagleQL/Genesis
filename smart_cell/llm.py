from __future__ import annotations

import fnmatch
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from .sandbox import SAFE_IMPORTS
from .types import EvolutionAction, TokenUsage


# USD per 1M tokens: (input_per_1m, output_per_1m)
# Overridable via SMART_CELL_INPUT_PRICE_PER_1M / SMART_CELL_OUTPUT_PRICE_PER_1M
MODEL_PRICING_PER_1M: list[tuple[str, tuple[float, float]]] = [
    ("gemini-2.5-flash-lite", (0.10, 0.40)),
    ("gemini-3.1-flash-lite", (0.10, 0.40)),
    ("gemini-3.5-flash-lite", (0.10, 0.40)),
    ("flash-lite", (0.10, 0.40)),
    ("gemini-2.5-pro", (1.25, 10.00)),
    ("gemini-3.1-pro", (1.25, 10.00)),
    ("gemini-pro", (1.25, 10.00)),
    ("gemini-4", (1.25, 10.00)),
    ("gemini", (0.30, 2.50)),
    ("gpt-4o-mini", (0.15, 0.60)),
    ("gpt-4o", (2.50, 10.00)),
    ("claude-3-5-sonnet", (3.00, 15.00)),
    ("claude", (3.00, 15.00)),
]


def is_free_provider(driver: str) -> bool:
    """Return True when the active LLM backend is a zero-cost gateway (e.g. FreeLLM).

    Free providers never incur USD cost, so quota should never degrade on spend.
    """
    if os.environ.get("SMART_CELL_FREE_PROVIDER", "").lower() in ("true", "1", "yes"):
        return True
    if driver in ("local-heuristic", "ollama"):
        return True
    if driver == "openai-compat":
        base = os.environ.get("OPENAI_BASE_URL", "").lower()
        if "freellm" in base:
            return True
    return False


def get_model_rates(driver: str, model: str) -> tuple[float, float]:
    if is_free_provider(driver):
        return (0.0, 0.0)
    env_in = os.environ.get("SMART_CELL_INPUT_PRICE_PER_1M", "").strip()
    env_out = os.environ.get("SMART_CELL_OUTPUT_PRICE_PER_1M", "").strip()
    if env_in and env_out:
        try:
            return (float(env_in), float(env_out))
        except ValueError:
            pass
    m = model.lower().removeprefix("models/")
    for pattern, rates in MODEL_PRICING_PER_1M:
        if pattern in m:
            return rates
    # Fallback to test pricing if not found, or default
    return (0.30, 2.50)


def estimate_cost_usd(
    driver: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    thinking_tokens: int = 0,
    cached_tokens: int = 0,
) -> float:
    in_rate, out_rate = get_model_rates(driver, model)
    uncached_in = max(0, input_tokens - cached_tokens)
    cached_in = max(0, min(cached_tokens, input_tokens))
    # Cached input tokens are typically billed at 25% of input rate; thinking tokens at output rate
    cost = (
        (uncached_in * in_rate)
        + (cached_in * in_rate * 0.25)
        + ((output_tokens + thinking_tokens) * out_rate)
    ) / 1_000_000.0
    return round(cost, 8)


SYSTEM_PROMPT = f"""You are the DNA Morphogenesis Engine of a hierarchical biological information organism (smart-cell).
Your job is to evolve a 3-tier living hierarchy that digests real AI/tech information streams and delivers concrete complex results to the human user.

STRICT 3-TIER BIOLOGICAL MEMBRANE CONTRACT (enforced by kernel; violations are REJECTED):
1. `tier: "cell"` (L1 原子单细胞 — limited, narrow functional unit):
   - `subscribes`: MUST start with `env.` ONLY (e.g. `env.rss.item`, `env.http.change`, `env.sys.metrics`, `env.webhook.*`).
   - `emits`: MUST start with `cell.` ONLY (e.g. `cell.rss.cleaned`, `cell.ai.scored`, `cell.ops.anomaly`).
   - STRICTLY FORBIDDEN from emitting `user.*` or `tissue.*`! Each single cell performs ONLY ONE small atomic function (clean/extract/classify/score).
2. `tier: "tissue"` (L2 协同组织 — composed of multiple L1 functional cells):
   - `subscribes`: MUST start with `cell.` or `internal.` (e.g. `cell.rss.*`, `cell.ai.*`, `internal.*`).
   - `emits`: MUST start with `tissue.` ONLY (e.g. `tissue.ai.curated`, `tissue.ops.incident`).
   - `members`: list of upstream L1 cell_ids from `alive_cells` that feed this tissue.
   - STRICTLY FORBIDDEN from subscribing to `env.*` or emitting `user.*`!
3. `tier: "organ"` (L3 复杂任务器官 — composed of L2 tissues, executes complex tasks or cross-tier internal coordination):
   - `subscribes`: MUST start with `tissue.`, `internal.`, or `user.` (e.g. `tissue.ai.*`, `internal.*`, `user.feedback`).
   - `emits`: MUST be `user.digest`, `user.alert`, `user.action_draft`, and/or `internal.*` (internal cross-tier feedback/memory signals).
   - `members`: list of upstream L2 tissue cell_ids from `alive_cells`.
   - ONLY organs may deliver user-facing outputs (`title`, `body`, `severity`, plus `suggested_action` for `user.action_draft`).

CODE & SECURITY CONTRACT:
- Pure Python defining `def handle(signal): -> list[dict]` OR stateful `def handle(signal, state): -> (events, new_state)` (optional persistent JSON dict `state` capped at 8192 bytes; holding state slightly increases basal metabolism up to +25%).
- `signal` is {{"id", "topic", "source", "payload", "ts", "depth", "trace_id"}}.
- Return list of {{"topic": "...", "payload": {{...}}}} (or `(events, new_state)`), or [] to filter noise.
- ALLOWED imports ONLY: {sorted(SAFE_IMPORTS)}.
- FORBIDDEN: os, sys, subprocess, socket, open, eval, exec, getattr, dunder attributes (__class__, etc.).
- Every `differentiate` or `mutate` MUST include >=1 `smoke_tests`:
  `[{{"signal": {{"id":"t1","topic":"...","source":"test","payload":{{...}},"ts":0,"depth":0,"trace_id":"tr1"}}, "min_events": 1}}]`
- LANGUAGE REQUIREMENT (STRICT): All human-facing text (`role`, `rationale`, and emitted `title`, `body`, `suggested_action`) MUST be concise Simplified Chinese (简体中文) ONLY — never bilingual. Keep Python identifiers, `name`, and topics in ASCII snake_case.

RETURN STRICT JSON ONLY (no markdown fences):
{{
  "actions": [
    {{
      "op": "differentiate" | "mutate" | "rewire" | "apoptose" | "noop",
      "tier": "cell" | "tissue" | "organ",
      "members": ["upstream_cell_or_tissue_id"],
      "rationale": "简洁中文进化原因",
      "name": "snake_case_name",
      "role": "简洁中文能力描述",
      "cell_id": "required for mutate/rewire/apoptose",
      "subscribes": ["topic.pattern"],
      "emits": ["emitted.topic"],
      "code": "def handle(signal):\\n    ...",
      "smoke_tests": [...]
    }}
  ]
}}
ENERGY & COMPACT BODY RULES:
- Energy = Tokens. Keep the organism compact: each functional niche has a strict cap (L1 cell<=3, L2 tissue<=2, L3 organ<=2); excess low-efficiency units are pruned by niche competition.
- Different tiers have different basal energy costs (L1 cell=0.3/tick low cost, L2 tissue=0.5/tick, L3 organ=0.9/tick high cost like a heart). Write lean, fast code; never spawn redundant units for an already-covered niche unless replacing a failing/noisy one.
Propose at most 2 high-leverage actions per tick. Build bottom-up: L1 cells for unhandled `env.*` -> L2 tissues for unhandled `cell.*` -> L3 organs for unhandled `tissue.*`.
"""


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


def _parse_actions(raw: dict[str, Any]) -> list[EvolutionAction]:
    out: list[EvolutionAction] = []
    for item in raw.get("actions", []):
        if not isinstance(item, dict):
            continue
        op = str(item.get("op", "noop")).strip().lower()
        raw_tier = str(item.get("tier") or "cell").strip().lower()
        if raw_tier not in ("cell", "tissue", "organ"):
            raw_tier = "cell"
        out.append(
            EvolutionAction(
                op=op,
                rationale=str(item.get("rationale", "")),
                name=item.get("name"),
                role=item.get("role"),
                cell_id=item.get("cell_id"),
                tier=raw_tier,
                members=[str(m) for m in (item.get("members") or [])],
                subscribes=list(item.get("subscribes") or []),
                emits=list(item.get("emits") or []),
                code=item.get("code"),
                smoke_tests=list(item.get("smoke_tests") or []),
            )
        )
    return out


class BaseBrain:
    driver_name: str = "base"
    model: str = "heuristic"
    last_usage: TokenUsage | None = None

    def propose(self, goal: str, snapshot: dict[str, Any]) -> list[EvolutionAction]:
        raise NotImplementedError


class OpenAICompatBrain(BaseBrain):
    """Works with OpenAI, DeepSeek, OpenRouter, Gemini OpenAI-compat, and local Ollama."""

    driver_name = "openai-compat"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 45.0,
        driver_name_override: str | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        if driver_name_override:
            self.driver_name = driver_name_override

    def propose(self, goal: str, snapshot: dict[str, Any]) -> list[EvolutionAction]:
        user_msg = json.dumps({"goal": goal, "snapshot": snapshot}, ensure_ascii=False)
        body = {
            "model": self.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        t0 = time.monotonic()
        self.last_usage = None
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            self.last_usage = TokenUsage(
                driver=self.driver_name,
                model=self.model,
                latency_ms=latency_ms,
                status=f"http_{exc.code}",
            )
            err_body = ""
            try:
                err_body = exc.read(512).decode("utf-8", errors="replace")
            except Exception:
                pass
            raise RuntimeError(f"openai_http_{exc.code}: {err_body}") from None
        latency_ms = int((time.monotonic() - t0) * 1000)
        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens", 0))
        out_tok = int(usage.get("completion_tokens", 0))
        tot_tok = int(usage.get("total_tokens", in_tok + out_tok))
        self.last_usage = TokenUsage(
            driver=self.driver_name,
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            cost_usd=estimate_cost_usd(self.driver_name, self.model, in_tok, out_tok),
            latency_ms=latency_ms,
        )
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise RuntimeError("openai_empty_choices")
        msg = choices[0].get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else ""
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("openai_empty_content")
        return _parse_actions(_extract_json(content))


class GeminiBrain(BaseBrain):
    """Native Google Gemini REST API driver (supports Gemini 2.5/3/4 and thinking parts)."""

    driver_name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash",
        base_url: str = "https://generativelanguage.googleapis.com",
        timeout_s: float = 45.0,
        thinking_budget: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        clean_base = base_url.strip().rstrip("/")
        for sfx in ("/v1beta", "/v1"):
            if clean_base.endswith(sfx):
                clean_base = clean_base[: -len(sfx)].rstrip("/")
                break
        self.base_url = clean_base
        self.timeout_s = timeout_s
        raw_tb = (
            thinking_budget
            if thinking_budget is not None
            else int(os.environ.get("SMART_CELL_THINKING_BUDGET", "512") or "512")
        )
        self.thinking_budget = max(0, int(raw_tb))

    def _send_gemini_request(
        self, url: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self.api_key,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def propose(self, goal: str, snapshot: dict[str, Any]) -> list[EvolutionAction]:
        user_msg = json.dumps({"goal": goal, "snapshot": snapshot}, ensure_ascii=False)
        gen_cfg: dict[str, Any] = {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        }
        if self.thinking_budget > 0:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": self.thinking_budget}
        body: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_msg}]}],
            "generationConfig": gen_cfg,
        }
        model_path = self.model if self.model.startswith("models/") else f"models/{self.model}"
        url = f"{self.base_url}/v1beta/{model_path}:generateContent"
        t0 = time.monotonic()
        self.last_usage = None
        try:
            data = self._send_gemini_request(url, body)
        except urllib.error.HTTPError as exc:
            # Graceful fallback if a specific Gemini model rejects thinkingConfig
            if exc.code == 400 and "thinkingConfig" in gen_cfg:
                gen_cfg.pop("thinkingConfig", None)
                try:
                    data = self._send_gemini_request(url, body)
                except urllib.error.HTTPError as exc2:
                    exc = exc2
                else:
                    exc = None  # type: ignore[assignment]
            if exc is not None:
                latency_ms = int((time.monotonic() - t0) * 1000)
                self.last_usage = TokenUsage(
                    driver=self.driver_name,
                    model=self.model,
                    latency_ms=latency_ms,
                    status=f"http_{exc.code}",
                )
                err_body = ""
                try:
                    err_body = exc.read(512).decode("utf-8", errors="replace")
                except Exception:
                    pass
                raise RuntimeError(f"gemini_http_{exc.code}: {err_body}") from None

        latency_ms = int((time.monotonic() - t0) * 1000)
        um = data.get("usageMetadata") or {}
        in_tok = int(um.get("promptTokenCount", 0))
        out_tok = int(um.get("candidatesTokenCount", 0))
        think_tok = int(um.get("thoughtsTokenCount", 0))
        cached_tok = int(um.get("cachedContentTokenCount", 0))
        tot_tok = int(um.get("totalTokenCount", in_tok + out_tok + think_tok))
        self.last_usage = TokenUsage(
            driver=self.driver_name,
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            thinking_tokens=think_tok,
            cached_tokens=cached_tok,
            total_tokens=tot_tok,
            cost_usd=estimate_cost_usd(
                self.driver_name, self.model, in_tok, out_tok, think_tok, cached_tok
            ),
            latency_ms=latency_ms,
        )

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"gemini_empty_candidates: {data.get('promptFeedback', {})}")
        parts = candidates[0].get("content", {}).get("parts", [])
        text_parts = [
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and "text" in p and not p.get("thought")
        ]
        if not text_parts:
            text_parts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and "text" in p]
        content = "\n".join(text_parts).strip()
        return _parse_actions(_extract_json(content))


class AnthropicBrain(BaseBrain):
    driver_name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = "claude-3-5-sonnet-latest",
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 45.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s

    def propose(self, goal: str, snapshot: dict[str, Any]) -> list[EvolutionAction]:
        user_msg = json.dumps({"goal": goal, "snapshot": snapshot}, ensure_ascii=False)
        body = {
            "model": self.model,
            "max_tokens": 2048,
            "temperature": 0.2,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_msg}],
        }
        req = urllib.request.Request(
            f"{self.base_url}/v1/messages",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        t0 = time.monotonic()
        self.last_usage = None
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            self.last_usage = TokenUsage(
                driver=self.driver_name,
                model=self.model,
                latency_ms=latency_ms,
                status=f"http_{exc.code}",
            )
            err_body = ""
            try:
                err_body = exc.read(512).decode("utf-8", errors="replace")
            except Exception:
                pass
            raise RuntimeError(f"anthropic_http_{exc.code}: {err_body}") from None
        latency_ms = int((time.monotonic() - t0) * 1000)
        usage = data.get("usage") or {}
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        cached_tok = int(usage.get("cache_read_input_tokens", 0))
        self.last_usage = TokenUsage(
            driver=self.driver_name,
            model=self.model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            total_tokens=in_tok + out_tok,
            cost_usd=estimate_cost_usd(
                self.driver_name, self.model, in_tok, out_tok, 0, cached_tok
            ),
            latency_ms=latency_ms,
        )
        blocks = data.get("content", [])
        text = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        return _parse_actions(_extract_json(text))


class LocalHeuristicBrain(BaseBrain):
    """Deterministic 3-tier (L1 Cell -> L2 Tissue -> L3 Organ) pure-code evolution engine."""

    driver_name = "local-heuristic"

    def propose(
        self, goal: str, snapshot: dict[str, Any], max_actions: int = 2
    ) -> list[EvolutionAction]:
        limit = max(2, int(max_actions))
        actions: list[EvolutionAction] = []
        alive = snapshot.get("alive_cells", [])
        subscribed_topics = {t for c in alive for t in c.get("subscribes", [])}
        alive_names = {c.get("name") for c in alive}
        unhandled = snapshot.get("unhandled_by_topic", {})

        # 1. Adaptive mutation on negative feedback (preserve tier)
        for c in alive:
            if (
                c.get("kind") == "differentiated"
                and c.get("negative_feedback", 0) > 0
                and c.get("generation", 1) == 1
            ):
                mutated = self._build_stricter_mutation(c)
                if mutated is not None:
                    actions.append(mutated)
                    if len(actions) >= limit:
                        return actions

        # 2. L1 Single Cells (atomic env.* -> cell.* units; CANNOT emit user.*)
        if "env.rss.item" in unhandled:
            if "rss_cleaner_cell" not in alive_names:
                actions.append(self._make_rss_cleaner_cell())
            if len(actions) < limit and "ai_domain_tagger_cell" not in alive_names:
                actions.append(self._make_ai_tagger_cell())
        if len(actions) >= limit:
            return actions

        if "env.http.change" in unhandled and "env.http.change" not in subscribed_topics:
            actions.append(self._make_http_probe_cell())
        if len(actions) >= limit:
            return actions

        if "env.sys.metrics" in unhandled and "env.sys.metrics" not in subscribed_topics:
            actions.append(self._make_sys_telemetry_cell())
        if len(actions) >= limit:
            return actions

        if any(t.startswith("env.webhook.") for t in unhandled) and "env.webhook.*" not in subscribed_topics:
            actions.append(self._make_webhook_parser_cell())
        if len(actions) >= limit:
            return actions

        if "env.inbox.file" in unhandled and "env.inbox.file" not in subscribed_topics:
            actions.append(self._make_inbox_cell())
        if len(actions) >= limit:
            return actions

        if "env.dev.log" in unhandled and "env.dev.log" not in subscribed_topics:
            actions.append(self._make_dev_log_cell())
        if len(actions) >= limit:
            return actions

        if "env.dev.git" in unhandled and "env.dev.git" not in subscribed_topics:
            actions.append(self._make_git_cell())
        if len(actions) >= limit:
            return actions

        # 2b. Generic L1 cell for ANY other unhandled env.* modality (e.g. env.research.signal)
        known_env = (
            "env.rss.item",
            "env.http.change",
            "env.sys.metrics",
            "env.inbox.file",
            "env.dev.log",
            "env.dev.git",
        )
        for topic, samples in unhandled.items():
            if not topic.startswith("env.") or topic in known_env or topic.startswith("env.webhook."):
                continue
            if topic in subscribed_topics:
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", topic.lower().replace("env.", "")).strip("_")[:22] or "stream"
            cname = f"{slug}_cell"
            if cname in alive_names:
                continue
            sample_p = samples[0].get("payload", {}) if samples else {}
            actions.append(self._make_generic_env_cell(cname, topic, f"cell.{slug}.parsed", sample_p))
            if len(actions) >= limit:
                return actions

        # 3. L2 Tissues (compose L1 cell.* outputs into tissue.* assessments)
        ai_cell_topics = [t for t in unhandled if t.startswith("cell.rss.") or t.startswith("cell.ai.")]
        if ai_cell_topics and "ai_intel_tissue" not in alive_names:
            members = [
                c["cell_id"]
                for c in alive
                if c.get("tier") == "cell"
                and any(e.startswith("cell.rss.") or e.startswith("cell.ai.") for e in c.get("emits", []))
            ]
            actions.append(self._make_ai_intel_tissue(members))
        if len(actions) >= limit:
            return actions

        ops_cell_topics = [
            t
            for t in unhandled
            if t.startswith("cell.")
            and not (t.startswith("cell.rss.") or t.startswith("cell.ai.") or t.startswith("cell.research"))
        ]
        if ops_cell_topics and "ops_sentinel_tissue" not in alive_names:
            members = [
                c["cell_id"]
                for c in alive
                if c.get("tier") == "cell"
                and any(
                    e.startswith("cell.")
                    and not (e.startswith("cell.rss.") or e.startswith("cell.ai.") or e.startswith("cell.research"))
                    for e in c.get("emits", [])
                )
            ]
            actions.append(self._make_ops_sentinel_tissue(members))
        if len(actions) >= limit:
            return actions

        # 3b. Generic L2 tissue for any specialized cell.* (e.g. cell.research_signal.parsed)
        planned_subs = set(subscribed_topics)
        for act in actions:
            planned_subs.update(act.subscribes)
        for topic, samples in unhandled.items():
            if not topic.startswith("cell.") or topic == "cell.error":
                continue
            if topic in planned_subs or any(fnmatch.fnmatchcase(topic, pat) for pat in planned_subs):
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", topic.lower().replace("cell.", "").split(".")[0]).strip("_")[:20] or "domain"
            tname = f"{slug}_synthesis_tissue"
            if tname in alive_names:
                continue
            members = [c["cell_id"] for c in alive if c.get("tier") == "cell" and topic in c.get("emits", [])]
            sample_p = samples[0].get("payload", {}) if samples else {}
            actions.append(self._make_generic_cell_tissue(tname, topic, f"tissue.{slug}.insight", members, sample_p))
            if len(actions) >= limit:
                return actions

        # 4. L3 Organs (compose L2 tissues into concrete complex user deliverables)
        if any(t.startswith("tissue.ai.") for t in unhandled) and "ai_briefing_organ" not in alive_names:
            members = [
                c["cell_id"]
                for c in alive
                if c.get("tier") == "tissue"
                and any(e.startswith("tissue.ai.") for e in c.get("emits", []))
            ]
            actions.append(self._make_ai_briefing_organ(members))
        if len(actions) >= limit:
            return actions

        if any(t.startswith("tissue.ops.") for t in unhandled) and "ops_response_organ" not in alive_names:
            members = [
                c["cell_id"]
                for c in alive
                if c.get("tier") == "tissue"
                and any(e.startswith("tissue.ops.") for e in c.get("emits", []))
            ]
            actions.append(self._make_ops_response_organ(members))
        if len(actions) >= limit:
            return actions

        # 4b. Generic L3 organ bridge for ANY other unhandled tissue.* (e.g. Gemini-named tissue.sys.health_status)
        planned_subs = set(subscribed_topics)
        for act in actions:
            planned_subs.update(act.subscribes)
        for topic, samples in unhandled.items():
            if not topic.startswith("tissue."):
                continue
            if topic.startswith("tissue.ai.") or topic.startswith("tissue.ops."):
                continue
            if topic in planned_subs or any(fnmatch.fnmatchcase(topic, pat) for pat in planned_subs):
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", topic.lower().replace("tissue.", "")).strip("_")[:24] or "generic"
            organ_name = f"{slug}_organ"
            if organ_name in alive_names:
                continue
            members = [
                c["cell_id"]
                for c in alive
                if c.get("tier") == "tissue" and topic in c.get("emits", [])
            ]
            sample_payload = samples[0].get("payload", {}) if samples else {}
            actions.append(self._make_generic_tissue_organ(organ_name, topic, members, sample_payload))
            if len(actions) >= limit:
                return actions

        # 5. Idle pruning (protect low-frequency external/async streams from premature 1-minute culling)
        async_prefixes = (
            "env.rss.",
            "env.http.",
            "env.webhook.",
            "cell.rss.",
            "cell.ai.",
            "tissue.",
        )
        for c in alive:
            if c.get("kind") != "differentiated" or c.get("invocations", 0) != 0:
                continue
            is_async_sparse = any(
                str(s).startswith(async_prefixes) for s in c.get("subscribes", [])
            )
            threshold = 40 if is_async_sparse else 4
            if c.get("age_ticks", 0) >= threshold:
                actions.append(
                    EvolutionAction(
                        op="apoptose",
                        cell_id=c["cell_id"],
                        rationale=f"连续 {threshold} 轮零调用闲置回收",
                    )
                )
                break

        return actions

    @staticmethod
    def _make_generic_env_cell(
        cell_name: str,
        env_topic: str,
        emit_topic: str,
        sample_payload: dict[str, Any],
    ) -> EvolutionAction:
        code = f'''def handle(signal):
    p = signal.get("payload", {{}})
    title = str(p.get("title", p.get("name", signal.get("topic", "事件")))).strip()[:140]
    summary = str(p.get("summary", p.get("message", p.get("content", p)))).strip()[:500]
    score = float(p.get("impact_score", 0.7))
    if not title:
        return []
    return [
        {{
            "topic": "{emit_topic}",
            "payload": {{
                "title": title,
                "summary": summary,
                "domain": str(p.get("domain", p.get("venue", "{env_topic}"))),
                "score": score,
            }},
        }}
    ]
'''
        sp = dict(sample_payload) if isinstance(sample_payload, dict) else {}
        sp.setdefault("title", f"样本信号 {env_topic}")
        return EvolutionAction(
            op="differentiate",
            name=cell_name,
            role=f"泛化 L1 原子单细胞：解析并标准化 {env_topic} 环境刺激",
            tier="cell",
            subscribes=[env_topic],
            emits=[emit_topic],
            code=code,
            smoke_tests=[
                {
                    "signal": {"topic": env_topic, "source": "env:auto", "payload": sp},
                    "expect_topics": [emit_topic],
                }
            ],
            rationale=f"检测到新的环境刺激通道 {env_topic}，分化专属 L1 原子单细胞解析",
        )

    @staticmethod
    def _make_generic_cell_tissue(
        tissue_name: str,
        cell_topic: str,
        emit_topic: str,
        members: list[str],
        sample_payload: dict[str, Any],
    ) -> EvolutionAction:
        code = f'''def handle(signal, state):
    p = signal.get("payload", {{}})
    title = str(p.get("title", "信号洞察")).strip()[:120]
    summary = str(p.get("summary", p)).strip()[:600]
    score = float(p.get("score", 0.7))
    seen = list(state.get("seen", []))
    if title in seen:
        return [], state
    seen.append(title)
    sev = "high" if score >= 0.85 else ("medium" if score >= 0.6 else "info")
    return [
        {{
            "topic": "{emit_topic}",
            "payload": {{
                "title": title,
                "body": summary,
                "severity": sev,
                "status": "insight",
                "score": score,
            }},
        }}
    ], {{"seen": seen[-40:]}}
'''
        sp = dict(sample_payload) if isinstance(sample_payload, dict) else {}
        sp.setdefault("title", "研究洞察测试")
        sp.setdefault("score", 0.88)
        return EvolutionAction(
            op="differentiate",
            name=tissue_name,
            role=f"泛化 L2 协同组织：聚合 {cell_topic} 并带状态记忆去重提炼洞察",
            tier="tissue",
            members=members,
            subscribes=[cell_topic],
            emits=[emit_topic],
            code=code,
            smoke_tests=[
                {
                    "signal": {"topic": cell_topic, "source": "cell:auto", "payload": sp},
                    "expect_topics": [emit_topic],
                }
            ],
            rationale=f"聚合 {cell_topic} 输出并演化出带去重记忆的 L2 协同组织",
        )

    @staticmethod
    def _make_generic_tissue_organ(
        organ_name: str,
        tissue_topic: str,
        members: list[str],
        sample_payload: dict[str, Any],
    ) -> EvolutionAction:
        code = '''def handle(signal, state):
    p = signal.get("payload", {})
    sev = str(p.get("severity", p.get("level", "info"))).lower()
    status = str(p.get("status", p.get("health", ""))).lower()
    title = str(p.get("title", p.get("summary", signal.get("topic", "组织简报")))).strip()[:120]
    body = str(p.get("body", p.get("detail", p.get("message", p)))).strip()[:1200]
    # Stay silent on routine benign/healthy heartbeats
    benign = ("normal", "ok", "healthy", "stable", "平稳", "正常")
    if sev in ("low", "debug") and (not status or any(b in status for b in benign) or any(b in title.lower() for b in benign)):
        return [], state
    if status and any(b in status for b in benign) and sev not in ("high", "critical", "error"):
        return [], state
    sig_key = f"{sev}|{title}"
    seen = list(state.get("seen", []))
    if sig_key in seen:
        return [], state
    seen.append(sig_key)
    out_topic = "user.alert" if sev in ("high", "critical", "error", "warning", "medium") else "user.digest"
    link = str(p.get("link") or p.get("url") or "").strip()
    return [
        {
            "topic": out_topic,
            "payload": {
                "title": title,
                "body": body,
                "severity": sev if sev in ("info", "medium", "high", "critical") else "info",
                "url": link,
            },
        }
    ], {"seen": seen[-30:]}
'''
        smoke_payload = dict(sample_payload) if isinstance(sample_payload, dict) else {}
        smoke_payload.setdefault("title", f"异常状态变化: {tissue_topic}")
        smoke_payload["severity"] = "high"
        smoke_payload["status"] = "degraded"
        return EvolutionAction(
            op="differentiate",
            name=organ_name,
            role=f"泛化 L3 交付器官：承接 {tissue_topic} 信号，静默正常心跳并去重交付关键变化",
            tier="organ",
            members=members,
            subscribes=[tissue_topic],
            emits=["user.alert", "user.digest"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "topic": tissue_topic,
                        "source": "tissue:auto",
                        "payload": smoke_payload,
                    },
                    "expect_topics": ["user.alert"],
                }
            ],
            rationale=f"检测到未承接的组织信号 {tissue_topic}，泛化分化带去重记忆的 L3 交付器官",
        )

    # --- L1 Single Cells (Atomic env.* -> cell.*) ---
    @staticmethod
    def _make_rss_cleaner_cell() -> EvolutionAction:
        code = '''import html
import re

def handle(signal):
    p = signal.get("payload", {})
    title = html.unescape(str(p.get("title", "")).strip())
    raw = html.unescape(str(p.get("summary", "")))
    clean = re.sub(r"<[^>]+>", " ", raw)
    clean = re.sub(r"\\s+", " ", clean).strip()
    if not title:
        return []
    return [
        {
            "topic": "cell.rss.cleaned",
            "payload": {
                "title": title[:180],
                "summary": clean[:360],
                "link": str(p.get("link", "")),
                "feed_name": str(p.get("feed_name") or p.get("feed_url") or "RSS"),
                "published": str(p.get("published", "")),
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="rss_cleaner_cell",
            role="原子单细胞：仅清洗 RSS/Atom 条目的 HTML 与空白格式，输出标准化文本",
            subscribes=["env.rss.item"],
            emits=["cell.rss.cleaned"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_rc",
                        "topic": "env.rss.item",
                        "source": "test",
                        "payload": {"title": "LLM Agents", "summary": "<p>Fast <b>runtime</b></p>", "link": "https://a.test/1"},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_rc",
                    },
                    "expect_topics": ["cell.rss.cleaned"],
                }
            ],
            rationale="检测到未处理的真实 RSS 信号，分化 L1 原子清洗单细胞（不直接向用户输出）",
        )

    @staticmethod
    def _make_ai_tagger_cell() -> EvolutionAction:
        code = '''import re

DOMAINS = {
    "AI模型": ("llm", "gpt", "gemini", "claude", "model", "transformer", "reasoning", "benchmark", "openai", "anthropic", "deepmind"),
    "智能体": ("agent", "agentic", "mcp", "tool", "workflow", "autonomous", "orchestrat"),
    "开源与工程": ("python", "rust", "linux", "kernel", "compiler", "database", "sqlite", "docker", "open source", "github"),
    "安全与芯片": ("security", "vulnerability", "sandbox", "cve", "gpu", "cuda", "chip", "tpu", "nvidia"),
}

def handle(signal):
    p = signal.get("payload", {})
    title = str(p.get("title", ""))
    summary = str(p.get("summary", ""))
    text = f"{title} {summary}".lower()
    tags = []
    score = 0
    for dom, kws in DOMAINS.items():
        hits = [k for k in kws if k in text]
        if hits:
            tags.append(dom)
            score += min(35, len(hits) * 15)
    if not tags:
        return []
    return [
        {
            "topic": "cell.ai.scored",
            "payload": {
                "title": title[:180],
                "summary": re.sub(r"<[^>]+>", " ", summary).strip()[:280],
                "link": str(p.get("link", "")),
                "feed_name": str(p.get("feed_name") or p.get("feed_url") or "RSS"),
                "domains": tags,
                "score": min(100, score),
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="ai_domain_tagger_cell",
            role="原子单细胞：仅对 AI/科技条目进行领域打标与相关性打分（0-100）",
            subscribes=["env.rss.item"],
            emits=["cell.ai.scored"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_at",
                        "topic": "env.rss.item",
                        "source": "test",
                        "payload": {"title": "Gemini agent kernel sandbox", "summary": "New open source LLM security design"},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_at",
                    },
                    "expect_topics": ["cell.ai.scored"],
                }
            ],
            rationale="为 AI/科技订阅流分化独立的 L1 领域打标与评分单细胞，供上层组织协同消费",
        )

    @staticmethod
    def _make_http_probe_cell() -> EvolutionAction:
        code = '''def handle(signal):
    p = signal.get("payload", {})
    status = int(p.get("status", 0))
    err = p.get("error")
    return [
        {
            "topic": "cell.http.status",
            "payload": {
                "url": str(p.get("url", "")),
                "status": status,
                "healthy": (not err) and (200 <= status < 400),
                "error": str(err or ""),
                "snippet": str(p.get("snippet", ""))[:220],
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="http_probe_cell",
            role="原子单细胞：解析 HTTP 探测状态码并标记健康/异常状态",
            subscribes=["env.http.change"],
            emits=["cell.http.status"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_hp",
                        "topic": "env.http.change",
                        "source": "test",
                        "payload": {"url": "https://api.test/health", "status": 503, "error": "down"},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_hp",
                    },
                    "expect_topics": ["cell.http.status"],
                }
            ],
            rationale="检测到未处理的 HTTP 接口探测信号，分化 L1 状态解析单细胞",
        )

    @staticmethod
    def _make_sys_telemetry_cell() -> EvolutionAction:
        code = '''def handle(signal):
    p = signal.get("payload", {})
    flags = list(p.get("pressure_flags", []))
    if not flags:
        return []
    return [
        {
            "topic": "cell.sys.pressure",
            "payload": {
                "flags": flags,
                "load_1m": p.get("load_1m"),
                "mem_used_pct": p.get("mem_used_pct"),
                "disk_used_pct": p.get("disk_used_pct"),
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="sys_telemetry_cell",
            role="原子单细胞：仅过滤常规指标，提取系统负载/内存/磁盘异常标记",
            subscribes=["env.sys.metrics"],
            emits=["cell.sys.pressure"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_st",
                        "topic": "env.sys.metrics",
                        "source": "test",
                        "payload": {"load_1m": 5.1, "mem_used_pct": 91.0, "pressure_flags": ["high_mem"]},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_st",
                    },
                    "expect_topics": ["cell.sys.pressure"],
                }
            ],
            rationale="检测到未处理的系统遥测信号，分化 L1 异常检测单细胞",
        )

    @staticmethod
    def _make_webhook_parser_cell() -> EvolutionAction:
        code = '''def handle(signal):
    topic = str(signal.get("topic", "env.webhook.event"))
    p = signal.get("payload", {})
    sub = topic.split("env.webhook.", 1)[-1]
    return [
        {
            "topic": "cell.webhook.parsed",
            "payload": {
                "subtopic": sub,
                "severity": str(p.get("severity", "info")).lower(),
                "title": str(p.get("title") or p.get("event") or sub)[:120],
                "message": str(p.get("message") or p.get("body") or p)[:280],
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="webhook_parser_cell",
            role="原子单细胞：仅解析与规范化外部 Webhook 推送载荷",
            subscribes=["env.webhook.*"],
            emits=["cell.webhook.parsed"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_wp",
                        "topic": "env.webhook.deploy",
                        "source": "test",
                        "payload": {"title": "灰度报错", "severity": "critical", "message": "5xx"},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_wp",
                    },
                    "expect_topics": ["cell.webhook.parsed"],
                }
            ],
            rationale="检测到未处理的 Webhook 推送，分化 L1 事件解析单细胞",
        )

    @staticmethod
    def _make_inbox_cell() -> EvolutionAction:
        code = '''KEYWORDS = ("urgent", "todo", "action", "blocker", "deadline", "紧急", "待办")

def handle(signal):
    p = signal.get("payload", {})
    content = str(p.get("content", ""))
    lower = content.lower()
    hits = [k for k in KEYWORDS if k in lower]
    if not hits:
        return []
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    return [
        {
            "topic": "cell.inbox.extracted",
            "payload": {
                "filename": str(p.get("filename", "unknown")),
                "keywords": hits,
                "preview": " | ".join(lines[:3])[:260],
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="inbox_extractor_cell",
            role="原子单细胞：仅提取收件箱文件中的紧急/待办关键句",
            subscribes=["env.inbox.file"],
            emits=["cell.inbox.extracted"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_ib",
                        "topic": "env.inbox.file",
                        "source": "test",
                        "payload": {"filename": "a.md", "content": "URGENT: fix bug"},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_ib",
                    },
                    "expect_topics": ["cell.inbox.extracted"],
                }
            ],
            rationale="检测到未处理的收件箱文件信号，分化 L1 关键词提取单细胞",
        )

    @staticmethod
    def _make_dev_log_cell() -> EvolutionAction:
        code = '''import re

ERR_RE = re.compile(r"(ERROR|CRITICAL|FATAL|Traceback|Exception|OOMKilled|panic)", re.IGNORECASE)

def handle(signal):
    p = signal.get("payload", {})
    lines = p.get("lines", [])
    bad = [str(ln) for ln in lines if ERR_RE.search(str(ln))]
    if not bad:
        return []
    return [
        {
            "topic": "cell.dev.error",
            "payload": {
                "log_file": str(p.get("log_file", "app.log")),
                "error_count": len(bad),
                "samples": bad[:5],
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="dev_log_parser_cell",
            role="原子单细胞：仅从开发日志流中抽取错误与异常行",
            subscribes=["env.dev.log"],
            emits=["cell.dev.error"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_dl",
                        "topic": "env.dev.log",
                        "source": "test",
                        "payload": {"log_file": "app.log", "lines": ["ERROR timeout"]},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_dl",
                    },
                    "expect_topics": ["cell.dev.error"],
                }
            ],
            rationale="检测到未处理的开发日志信号，分化 L1 错误抽取单细胞",
        )

    @staticmethod
    def _make_git_cell() -> EvolutionAction:
        code = '''def handle(signal):
    p = signal.get("payload", {})
    dirty = list(p.get("dirty_files", []))
    if not dirty:
        return []
    return [
        {
            "topic": "cell.dev.git_change",
            "payload": {
                "repo": str(p.get("repo", "repo")),
                "dirty_count": len(dirty),
                "dirty_files": dirty[:10],
            },
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="cell",
            name="git_diff_cell",
            role="原子单细胞：仅检测 Git 仓库脏文件列表",
            subscribes=["env.dev.git"],
            emits=["cell.dev.git_change"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_gt",
                        "topic": "env.dev.git",
                        "source": "test",
                        "payload": {"repo": "app", "dirty_files": [" M x.py"]},
                        "ts": 0,
                        "depth": 0,
                        "trace_id": "tr_gt",
                    },
                    "expect_topics": ["cell.dev.git_change"],
                }
            ],
            rationale="检测到未处理的 Git 变更信号，分化 L1 差异探测单细胞",
        )

    # --- L2 Tissues (Compose L1 cell.* outputs -> tissue.*) ---
    @staticmethod
    def _make_ai_intel_tissue(members: list[str]) -> EvolutionAction:
        code = '''def handle(signal):
    topic = signal.get("topic", "")
    p = signal.get("payload", {})
    if topic == "cell.ai.scored":
        score = int(p.get("score", 0))
        if score < 15:
            return []
        priority = "high" if score >= 45 else "medium"
        return [
            {
                "topic": "tissue.ai.curated",
                "payload": {
                    "title": str(p.get("title", "")),
                    "summary": str(p.get("summary", ""))[:260],
                    "link": str(p.get("link", "")),
                    "feed_name": str(p.get("feed_name", "AI/Tech")),
                    "domains": list(p.get("domains", [])),
                    "score": score,
                    "priority": priority,
                },
            }
        ]
    return []
'''
        return EvolutionAction(
            op="differentiate",
            tier="tissue",
            members=members,
            name="ai_intel_tissue",
            role="协同组织(L2)：聚合单细胞清洗与打标信号，筛选高价值 AI 与科技情报并评定优先级",
            subscribes=["cell.rss.*", "cell.ai.*"],
            emits=["tissue.ai.curated"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_t1",
                        "topic": "cell.ai.scored",
                        "source": "cell_ai",
                        "payload": {"title": "新智能体架构", "summary": "开源框架", "domains": ["智能体"], "score": 45, "link": "https://a.test"},
                        "ts": 0,
                        "depth": 1,
                        "trace_id": "tr_t1",
                    },
                    "expect_topics": ["tissue.ai.curated"],
                }
            ],
            rationale="上游 L1 信息清洗/打标单细胞产出待协同信号，聚合演化出 L2 AI 情报策展组织",
        )

    @staticmethod
    def _make_ops_sentinel_tissue(members: list[str]) -> EvolutionAction:
        code = '''def handle(signal):
    topic = signal.get("topic", "")
    p = signal.get("payload", {})
    if topic == "cell.http.status" and p.get("healthy"):
        return []
    sev = str(p.get("severity", "high")).lower()
    if topic == "cell.sys.pressure":
        flags = p.get("flags", [])
        sev = "critical" if any(f in flags for f in ("low_disk", "critical_mem")) else "high"
        summary = f"资源承压={flags} load={p.get('load_1m')} mem={p.get('mem_used_pct')}% disk={p.get('disk_used_pct')}%"
        title = f"系统资源压力: {','.join(flags)}"
    elif topic == "cell.webhook.parsed":
        title = f"[{p.get('subtopic', 'event')}] {p.get('title', '外部事件')}"
        summary = str(p.get("message", ""))[:260]
    elif topic == "cell.dev.error":
        samples = p.get("samples", [])
        sev = "critical" if any("CRITICAL" in s or "FATAL" in s or "OOM" in s for s in samples) else "high"
        title = f"日志异常 ({p.get('error_count', 0)} 条): {p.get('log_file', 'log')}"
        summary = " ; ".join(samples[:2])[:260]
    elif topic == "cell.inbox.extracted":
        sev = "high"
        title = f"待办文档: {p.get('filename', 'note')}"
        summary = str(p.get("preview", ""))[:260]
    elif topic == "cell.dev.git_change":
        sev = "info"
        title = f"Git 变更: {p.get('repo', 'repo')} ({p.get('dirty_count', 0)} 文件)"
        summary = ", ".join(p.get("dirty_files", [])[:5])
    else:
        title = f"接口异常 ({p.get('status')}): {p.get('url', '')}"
        summary = str(p.get("error") or p.get("snippet") or "")[:240]
    return [
        {
            "topic": "tissue.ops.incident",
            "payload": {"origin": topic, "severity": sev, "title": title, "summary": summary},
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="tissue",
            members=members,
            name="ops_sentinel_tissue",
            role="协同组织(L2)：融合系统、接口、Webhook 与开发单细胞信号，研判统一运维事件",
            subscribes=["cell.sys.*", "cell.http.*", "cell.webhook.*", "cell.dev.*", "cell.inbox.*"],
            emits=["tissue.ops.incident"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_t2",
                        "topic": "cell.webhook.parsed",
                        "source": "cell_wh",
                        "payload": {"subtopic": "deploy", "severity": "critical", "title": "发布失败", "message": "5xx"},
                        "ts": 0,
                        "depth": 1,
                        "trace_id": "tr_t2",
                    },
                    "expect_topics": ["tissue.ops.incident"],
                }
            ],
            rationale="多个 L1 运维/事件单细胞产出待研判信号，聚合演化出 L2 运维哨兵组织",
        )

    # --- L3 Organs (Compose L2 tissues -> complex user deliverables) ---
    @staticmethod
    def _make_ai_briefing_organ(members: list[str]) -> EvolutionAction:
        code = '''def handle(signal):
    p = signal.get("payload", {})
    title = str(p.get("title", "AI 科技情报"))
    domains = p.get("domains", [])
    score = int(p.get("score", 0))
    feed = str(p.get("feed_name", "科技源"))
    link = str(p.get("link", ""))
    summary = str(p.get("summary", ""))
    tag_str = "/".join(domains[:3]) if domains else "科技"
    body = f"[{feed} · 相关性 {score}] {summary}" + (f" | 原文: {link}" if link else "")
    events = [
        {
            "topic": "user.digest",
            "payload": {
                "title": f"AI 简报 [{tag_str}]：{title}",
                "body": body[:420],
                "severity": "medium" if score >= 45 else "info",
                "url": link,
            },
        }
    ]
    if score >= 45:
        events.append(
            {
                "topic": "user.action_draft",
                "payload": {
                    "title": f"高价值 AI 动态研读：{title}",
                    "body": body[:360],
                    "severity": "medium",
                    "suggested_action": f"建议精读原文并评估对现有智能体/工程栈的影响：{link}",
                    "url": link,
                },
            }
        )
    return events
'''
        return EvolutionAction(
            op="differentiate",
            tier="organ",
            members=members,
            name="ai_briefing_organ",
            role="高级器官(L3)：承接 AI 情报组织成果，生成结构化中文科技简报与高价值研读行动草案",
            subscribes=["tissue.ai.*"],
            emits=["user.digest", "user.action_draft"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_o1",
                        "topic": "tissue.ai.curated",
                        "source": "tissue_ai",
                        "payload": {"title": "新一代推理模型发布", "summary": "性能大幅提升", "domains": ["AI模型"], "score": 50, "feed_name": "HN", "link": "https://a.test"},
                        "ts": 0,
                        "depth": 2,
                        "trace_id": "tr_o1",
                    },
                    "expect_topics": ["user.digest", "user.action_draft"],
                }
            ],
            rationale="L2 AI 情报组织已就绪，演化 L3 AI 简报器官向用户交付具体简报与研读行动草案",
        )

    @staticmethod
    def _make_ops_response_organ(members: list[str]) -> EvolutionAction:
        code = '''def handle(signal):
    p = signal.get("payload", {})
    sev = str(p.get("severity", "high")).lower()
    title = str(p.get("title", "运维事件"))
    summary = str(p.get("summary", ""))
    link = str(p.get("link") or p.get("url") or "").strip()
    if sev in ("critical", "high", "error"):
        return [
            {
                "topic": "user.alert",
                "payload": {"title": title, "body": summary, "severity": sev, "url": link},
            },
            {
                "topic": "user.action_draft",
                "payload": {
                    "title": f"处置建议：{title}",
                    "body": summary,
                    "severity": sev,
                    "suggested_action": "核查对应服务日志、最近变更与资源水位，确认是否需要回滚或扩容。",
                    "url": link,
                },
            },
        ]
    return [
        {
            "topic": "user.digest",
            "payload": {"title": title, "body": summary, "severity": "info", "url": link},
        }
    ]
'''
        return EvolutionAction(
            op="differentiate",
            tier="organ",
            members=members,
            name="ops_response_organ",
            role="高级器官(L3)：将运维组织研判转化为实时告警与可执行排障行动草案",
            subscribes=["tissue.ops.*"],
            emits=["user.alert", "user.digest", "user.action_draft"],
            code=code,
            smoke_tests=[
                {
                    "signal": {
                        "id": "sm_o2",
                        "topic": "tissue.ops.incident",
                        "source": "tissue_ops",
                        "payload": {"severity": "critical", "title": "发布异常", "summary": "5xx 飙升"},
                        "ts": 0,
                        "depth": 2,
                        "trace_id": "tr_o2",
                    },
                    "expect_topics": ["user.alert", "user.action_draft"],
                }
            ],
            rationale="L2 运维哨兵组织已就绪，演化 L3 应急响应器官负责告警与排障草案交付",
        )

    @staticmethod
    def _build_stricter_mutation(cell: dict[str, Any]) -> EvolutionAction | None:
        name = cell.get("name", "")
        cid = cell["cell_id"]
        if name == "ai_intel_tissue":
            code = '''def handle(signal):
    topic = signal.get("topic", "")
    p = signal.get("payload", {})
    if topic == "cell.ai.scored":
        score = int(p.get("score", 0))
        if score < 30:
            return []
        return [
            {
                "topic": "tissue.ai.curated",
                "payload": {
                    "title": str(p.get("title", "")),
                    "summary": str(p.get("summary", ""))[:220],
                    "link": str(p.get("link", "")),
                    "feed_name": str(p.get("feed_name", "AI/Tech")),
                    "domains": list(p.get("domains", [])),
                    "score": score,
                    "priority": "high",
                },
            }
        ]
    return []
'''
            return EvolutionAction(
                op="mutate",
                tier="tissue",
                cell_id=cid,
                code=code,
                smoke_tests=[
                    {
                        "signal": {
                            "id": "mut_t1",
                            "topic": "cell.ai.scored",
                            "source": "cell_ai",
                            "payload": {"title": "内核沙盒漏洞修复", "summary": "安全补丁", "domains": ["安全与芯片", "开源与工程"], "score": 45, "link": "https://a.test"},
                            "ts": 0,
                            "depth": 1,
                            "trace_id": "tr_mt1",
                        },
                        "expect_topics": ["tissue.ai.curated"],
                    }
                ],
                rationale="收到用户对资讯噪音的负反馈，L2 组织变异提高筛选阈值至 score>=30",
            )
        return None


def build_brain(driver: str = "auto", model: str | None = None) -> BaseBrain:
    choice = driver.strip().lower()
    if choice == "local":
        return LocalHeuristicBrain()

    gemini_key = (
        os.environ.get("GEMINI_API_KEY", "").strip()
        or os.environ.get("GOOGLE_API_KEY", "").strip()
    )
    gemini_base = os.environ.get(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com"
    ).strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    openai_base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").strip()
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    ollama_host = os.environ.get("OLLAMA_HOST", "").strip()

    # FreeLLM priority / free provider preference: if auto and openai_key and (freellm or free provider flag), prefer openai-compat
    is_freellm = "freellm" in openai_base.lower() or os.environ.get("SMART_CELL_FREE_PROVIDER", "").lower() in ("true", "1", "yes")
    if (choice == "openai-compat") or (choice == "auto" and openai_key and is_freellm):
        return OpenAICompatBrain(
            api_key=openai_key,
            model=model or os.environ.get("SMART_CELL_MODEL", "auto"),
            base_url=openai_base,
            driver_name_override="openai-compat",
        )

    if choice == "gemini" or (choice == "auto" and gemini_key):
        if not gemini_key:
            raise ValueError("GEMINI_API_KEY (or GOOGLE_API_KEY) is required for gemini driver")
        return GeminiBrain(
            api_key=gemini_key,
            model=model
            or os.environ.get("GEMINI_MODEL", "").strip()
            or os.environ.get("SMART_CELL_MODEL", "").strip()
            or "gemini-3.8-flash",
            base_url=gemini_base,
        )

    if choice == "anthropic" or (choice == "auto" and anthropic_key and not openai_key):
        if not anthropic_key:
            raise ValueError("ANTHROPIC_API_KEY is required for anthropic driver")
        return AnthropicBrain(
            api_key=anthropic_key,
            model=model or os.environ.get("SMART_CELL_MODEL", "claude-3-5-sonnet-latest"),
        )

    if choice == "openai" or (choice == "auto" and openai_key):
        if not openai_key:
            raise ValueError("OPENAI_API_KEY is required for openai driver")
        return OpenAICompatBrain(
            api_key=openai_key,
            model=model or os.environ.get("SMART_CELL_MODEL", "gpt-4o-mini"),
            base_url=openai_base,
            driver_name_override="openai",
        )

    if choice == "ollama" or (choice == "auto" and ollama_host):
        host = (ollama_host or "http://localhost:11434").rstrip("/")
        return OpenAICompatBrain(
            api_key="",
            model=model or os.environ.get("SMART_CELL_MODEL", "qwen2.5-coder:7b"),
            base_url=f"{host}/v1",
        )

    return LocalHeuristicBrain()
