from __future__ import annotations

import ast
from dataclasses import dataclass
import json
import os
import subprocess
import sys
import tempfile
from typing import Any


SAFE_IMPORTS: frozenset[str] = frozenset(
    {
        "re",
        "json",
        "math",
        "statistics",
        "datetime",
        "collections",
        "itertools",
        "functools",
        "hashlib",
        "string",
        "difflib",
        "html",
        "textwrap",
        "urllib.parse",
    }
)

FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "breakpoint",
        "input",
        "memoryview",
        "object",
        "type",
        "super",
    }
)

MAX_CODE_BYTES = 24 * 1024
MAX_OUTPUT_BYTES = 64 * 1024
MAX_STATE_BYTES = 8 * 1024
MAX_EVENTS_PER_CALL = 16


@dataclass(frozen=True)
class SandboxResult:
    ok: bool
    events: list[dict[str, Any]]
    state: dict[str, Any] | None = None
    error: str | None = None


def validate_cell_code(code: str) -> tuple[bool, str | None]:
    """Static AST security and contract validator for synthesized cells."""
    if not code or not code.strip():
        return False, "empty_code"
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return False, f"code_too_large(>{MAX_CODE_BYTES}B)"

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"syntax_error:{exc.msg} (line {exc.lineno})"

    has_handle = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "handle":
            if len(node.args.args) not in (1, 2):
                return False, "handle_signature_must_accept_1_or_2_args(signal[, state])"
            has_handle = True

        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in SAFE_IMPORTS:
                    return False, f"forbidden_import:{alias.name}"

        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                return False, "relative_import_forbidden"
            mod = node.module or ""
            if mod == "urllib":
                for alias in node.names:
                    if alias.name != "parse":
                        return False, f"forbidden_import:urllib.{alias.name}"
            elif mod not in SAFE_IMPORTS:
                return False, f"forbidden_import:{mod}"

        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                return False, f"forbidden_dunder_attr:{node.attr}"

        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                return False, f"forbidden_name:{node.id}"
            if node.id.startswith("__") and node.id.endswith("__"):
                return False, f"forbidden_dunder_name:{node.id}"

        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.Global, ast.Nonlocal)):
            return False, f"forbidden_syntax:{type(node).__name__}"

    if not has_handle:
        return False, "missing_top_level_handle_function"
    return True, None


_WORKER_SCRIPT = r'''
import inspect
import json
import platform
import resource
import sys
import time

SAFE_IMPORTS = {
    "re", "json", "math", "statistics", "datetime", "collections",
    "itertools", "functools", "hashlib", "string", "difflib",
    "html", "textwrap", "urllib.parse",
}

def _apply_limits():
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    except Exception:
        pass
    if platform.system() == "Linux":
        try:
            mem = 128 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        except Exception:
            pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    except Exception:
        pass

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("relative import blocked")
    if name == "urllib" and fromlist == ("parse",):
        return __import__("urllib.parse", globals, locals, fromlist, 0)
    if name not in SAFE_IMPORTS:
        raise ImportError(f"import blocked: {name}")
    return __import__(name, globals, locals, fromlist, 0)

SAFE_BUILTINS = {
    "__import__": _safe_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "chr": chr,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "ord": ord,
    "range": range,
    "repr": repr,
    "reversed": reversed,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "KeyError": KeyError,
    "TypeError": TypeError,
    "IndexError": IndexError,
    "ZeroDivisionError": ZeroDivisionError,
}

def _invoke_once(fn, nargs, signal, state):
    t0 = time.perf_counter()
    if nargs == 2:
        result = fn(signal, state)
    else:
        result = fn(signal)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    new_state = state if nargs == 2 else None
    if result is None:
        events_raw = []
    elif isinstance(result, tuple) and len(result) == 2:
        events_raw, st_candidate = result
        if not isinstance(st_candidate, dict):
            raise TypeError("state returned by handle(signal, state) must be a dict")
        new_state = st_candidate
    elif isinstance(result, dict) and "events" in result:
        events_raw = result.get("events") or []
        if "state" in result:
            st_candidate = result["state"]
            if not isinstance(st_candidate, dict):
                raise TypeError("state field must be a dict")
            new_state = st_candidate
    else:
        events_raw = result

    if not isinstance(events_raw, list):
        raise TypeError("handle must return a list of event dicts or (events, state)")
    if len(events_raw) > 16:
        raise ValueError(f"too many emitted events: {len(events_raw)}")
    cleaned = []
    for item in events_raw:
        if not isinstance(item, dict):
            raise TypeError("each emitted event must be a dict")
        topic = item.get("topic")
        payload = item.get("payload")
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("event missing valid string topic")
        if not isinstance(payload, dict):
            raise TypeError("event payload must be a dict")
        cleaned.append({"topic": topic.strip(), "payload": payload})

    if new_state is not None:
        state_serialized = json.dumps(new_state, ensure_ascii=False)
        if len(state_serialized.encode("utf-8")) > 8192:
            raise ValueError("state_exceeded_8kb_limit")
    return cleaned, new_state, elapsed_ms

def main():
    raw = sys.stdin.read()
    req = json.loads(raw)
    code = req["code"]
    state = req.get("state")
    if not isinstance(state, dict):
        state = {}
    _apply_limits()
    ns = {"__builtins__": SAFE_BUILTINS}
    exec(compile(code, "<cell>", "exec"), ns, ns)
    fn = ns.get("handle")
    if not callable(fn):
        raise ValueError("handle is not callable")
    nargs = len(inspect.signature(fn).parameters)

    if "signals" in req and isinstance(req["signals"], list):
        runs = []
        total_ms = 0.0
        cur_state = state
        for sig in req["signals"]:
            try:
                ev, nxt, ms = _invoke_once(fn, nargs, sig, cur_state)
                total_ms += ms
                if nxt is not None:
                    cur_state = nxt
                runs.append({"ok": True, "events": ev, "handle_ms": round(ms, 4)})
            except Exception as exc:
                runs.append({"ok": False, "events": [], "error": f"{type(exc).__name__}: {exc}", "handle_ms": 0.0})
        sys.stdout.write(
            json.dumps(
                {
                    "ok": True,
                    "batch": True,
                    "runs": runs,
                    "state": cur_state if nargs == 2 else None,
                    "total_handle_ms": round(total_ms, 4),
                },
                ensure_ascii=False,
            )
        )
        return

    signal = req["signal"]
    cleaned, new_state, _ms = _invoke_once(fn, nargs, signal, state)
    sys.stdout.write(
        json.dumps({"ok": True, "events": cleaned, "state": new_state}, ensure_ascii=False)
    )

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        sys.exit(1)
'''


def run_cell_in_sandbox(
    code: str,
    signal: dict[str, Any],
    state: dict[str, Any] | None = None,
    timeout_s: float = 2.0,
) -> SandboxResult:
    """Execute cell code in an isolated subprocess with AST gate and resource limits."""
    ok, err = validate_cell_code(code)
    if not ok:
        return SandboxResult(ok=False, events=[], error=f"ast_rejected:{err}")

    payload = json.dumps(
        {"code": code, "signal": signal, "state": state if isinstance(state, dict) else {}},
        ensure_ascii=False,
    )
    with tempfile.TemporaryDirectory(prefix="cell_run_") as scratch:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _WORKER_SCRIPT],
                input=payload,
                text=True,
                capture_output=True,
                cwd=scratch,
                env={"PYTHONHASHSEED": "0"},
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(ok=False, events=[], error=f"timeout:{timeout_s}s")
        except Exception as exc:
            return SandboxResult(ok=False, events=[], error=f"spawn_error:{exc}")

    stdout = proc.stdout or ""
    if len(stdout.encode("utf-8")) > MAX_OUTPUT_BYTES:
        return SandboxResult(ok=False, events=[], error="output_exceeded_limit")

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        stderr_snippet = (proc.stderr or "").strip()[:300]
        return SandboxResult(
            ok=False,
            events=[],
            error=f"invalid_worker_output(rc={proc.returncode}):{stderr_snippet}",
        )

    if not data.get("ok"):
        return SandboxResult(
            ok=False, events=[], error=str(data.get("error", "unknown_worker_error"))
        )

    events = data.get("events", [])
    if len(events) > MAX_EVENTS_PER_CALL:
        return SandboxResult(ok=False, events=[], error="too_many_events")
    out_state = data.get("state")
    if out_state is not None:
        if not isinstance(out_state, dict):
            return SandboxResult(ok=False, events=[], error="invalid_state_type")
        if len(json.dumps(out_state, ensure_ascii=False).encode("utf-8")) > MAX_STATE_BYTES:
            return SandboxResult(ok=False, events=[], error="state_exceeded_8kb_limit")
    return SandboxResult(ok=True, events=events, state=out_state)


def run_cell_batch_in_sandbox(
    code: str,
    signals: list[dict[str, Any]],
    state: dict[str, Any] | None = None,
    timeout_s: float = 3.0,
) -> dict[str, Any]:
    """Replay a batch of signals inside ONE isolated sandbox worker, measuring pure handle() latency."""
    ok, err = validate_cell_code(code)
    if not ok:
        return {"ok": False, "error": f"ast_rejected:{err}", "runs": [], "state": None, "total_handle_ms": 0.0}

    payload = json.dumps(
        {
            "code": code,
            "signals": signals,
            "state": state if isinstance(state, dict) else {},
        },
        ensure_ascii=False,
    )
    with tempfile.TemporaryDirectory(prefix="cell_batch_") as scratch:
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _WORKER_SCRIPT],
                input=payload,
                text=True,
                capture_output=True,
                cwd=scratch,
                env={"PYTHONHASHSEED": "0"},
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": f"timeout:{timeout_s}s", "runs": [], "state": None, "total_handle_ms": 0.0}
        except Exception as exc:
            return {"ok": False, "error": f"spawn_error:{exc}", "runs": [], "state": None, "total_handle_ms": 0.0}

    stdout = proc.stdout or ""
    if len(stdout.encode("utf-8")) > MAX_OUTPUT_BYTES * 4:
        return {"ok": False, "error": "output_exceeded_limit", "runs": [], "state": None, "total_handle_ms": 0.0}
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": f"invalid_worker_output(rc={proc.returncode})", "runs": [], "state": None, "total_handle_ms": 0.0}
    if not data.get("ok"):
        return {"ok": False, "error": str(data.get("error", "batch_error")), "runs": [], "state": None, "total_handle_ms": 0.0}
    return data


def verify_smoke_tests(
    code: str, smoke_tests: list[dict[str, Any]], timeout_s: float = 2.0
) -> tuple[bool, str | None]:
    """Run AST validation + all smoke tests in the sandbox before mounting a cell."""
    ok, err = validate_cell_code(code)
    if not ok:
        return False, f"ast_rejected:{err}"

    if not smoke_tests:
        return False, "smoke_tests_required"

    for idx, case in enumerate(smoke_tests):
        sample_signal = case.get("signal")
        if not isinstance(sample_signal, dict):
            return False, f"smoke_test_{idx}_missing_signal"
        sample_state = case.get("state") if isinstance(case.get("state"), dict) else {}
        res = run_cell_in_sandbox(code, sample_signal, state=sample_state, timeout_s=timeout_s)
        if not res.ok:
            return False, f"smoke_test_{idx}_failed:{res.error}"
        expected_topics = case.get("expect_topics")
        if expected_topics is not None:
            actual_topics = [ev["topic"] for ev in res.events]
            if actual_topics != expected_topics:
                return (
                    False,
                    f"smoke_test_{idx}_topic_mismatch:expected={expected_topics},actual={actual_topics}",
                )
        min_events = case.get("min_events")
        if min_events is not None and len(res.events) < int(min_events):
            return (
                False,
                f"smoke_test_{idx}_too_few_events:min={min_events},actual={len(res.events)}",
            )
    return True, None
