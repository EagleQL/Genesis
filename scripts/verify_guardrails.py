#!/usr/bin/env python3
"""Automated regression & safety guardrail gate for smart-cell.

Usage:
  python3 scripts/verify_guardrails.py           # fast guardrails + compile + JS check + invariants
  python3 scripts/verify_guardrails.py --staged  # also checks staged files for secrets & runs targeted tests
  python3 scripts/verify_guardrails.py --full    # runs full test suite after guardrails
"""
from __future__ import annotations

import argparse
from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile


REPO_ROOT = Path(__file__).resolve().parent.parent

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Google/Gemini API key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("OpenAI/Anthropic secret key", re.compile(r"\bsk-(?:proj-|ant-)?[0-9A-Za-z\-_]{24,}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

MODULE_TEST_MAP: dict[str, list[str]] = {
    "agency.py": ["tests/test_agency_and_organism_mind.py", "tests/test_exocortex_and_agency_concurrency.py"],
    "web.py": ["tests/test_web_dashboard.py", "tests/test_agency_and_organism_mind.py"],
    "dashboard.html": ["tests/test_web_dashboard.py"],
    "work_engine.py": ["tests/test_work_engine.py"],
    "host_observer.py": ["tests/test_work_engine.py"],
    "symbolic_engine.py": ["tests/test_symbolic_egglog.py"],
    "verification_loop.py": ["tests/test_exclusive_atoms_verification.py"],
    "atoms.py": ["tests/test_exclusive_atoms_verification.py"],
    "speciation.py": ["tests/test_speciation_and_drilldown.py"],
    "foraging.py": ["tests/test_foraging.py"],
    "sensory_organs.py": ["tests/test_sensory_organs.py"],
    "sensors.py": ["tests/test_sensors.py", "tests/test_gemini_and_new_sensors.py"],
    "sandbox.py": ["tests/test_sandbox_security.py"],
    "metabolism.py": ["tests/test_kernel_and_metabolism.py"],
    "runtime.py": ["tests/test_kernel_and_metabolism.py"],
    "store.py": ["tests/test_kernel_and_metabolism.py", "tests/test_agency_and_organism_mind.py"],
    "stem.py": ["tests/test_morphogenesis.py", "tests/test_pure_code_turbo.py"],
    "explorer.py": ["tests/test_organism_explorer.py"],
    "exocortex.py": ["tests/test_exocortex_and_agency_concurrency.py"],
}


def git_staged_files() -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
            cwd=REPO_ROOT,
            text=True,
        )
        return [ln.strip() for ln in out.splitlines() if ln.strip()]
    except Exception:
        return []


def check_staged_secrets(staged: list[str]) -> list[str]:
    errs: list[str] = []
    for rel in staged:
        p = REPO_ROOT / rel
        if rel == ".env" or rel.endswith("/.env") or rel.endswith(".sqlite") or rel.endswith(".db"):
            errs.append(f"Forbidden runtime/secret file staged: {rel}")
            continue
        if not p.is_file() or rel == "scripts/verify_guardrails.py":
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, pat in SECRET_PATTERNS:
            if pat.search(text):
                errs.append(f"Potential {label} detected in staged file: {rel}")
    return errs


def check_python_compile() -> list[str]:
    errs: list[str] = []
    for folder in ("smart_cell", "tests", "scripts"):
        d = REPO_ROOT / folder
        if not d.exists():
            continue
        for pyf in sorted(d.glob("*.py")):
            try:
                py_compile.compile(str(pyf), doraise=True)
            except py_compile.PyCompileError as exc:
                errs.append(f"Python syntax error in {pyf.relative_to(REPO_ROOT)}: {exc.msg}")
    return errs


def check_dashboard_js() -> list[str]:
    node_bin = shutil.which("node")
    if not node_bin:
        return []
    html_path = REPO_ROOT / "smart_cell" / "static" / "dashboard.html"
    html = html_path.read_text(encoding="utf-8")
    scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", html, flags=re.S | re.I)
    errs: list[str] = []
    for idx, body in enumerate(scripts):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=True, encoding="utf-8") as tmp:
            tmp.write(body)
            tmp.flush()
            r = subprocess.run([node_bin, "--check", tmp.name], capture_output=True, text=True)
            if r.returncode != 0:
                errs.append(f"dashboard.html <script>[{idx}] JS syntax error:\n{r.stderr.strip()}")
    return errs


def run_unittest(targets: list[str]) -> int:
    cmd = [sys.executable, "-m", "unittest", *targets, "-v"]
    return subprocess.call(cmd, cwd=REPO_ROOT)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify smart-cell architecture, security, and regression guardrails")
    ap.add_argument("--staged", action="store_true", help="Inspect git staged files for secrets and run targeted tests")
    ap.add_argument("--full", action="store_true", help="Run full test suite after guardrail invariants")
    args = ap.parse_args()

    errors: list[str] = []
    staged: list[str] = []
    if args.staged:
        staged = git_staged_files()
        errors.extend(check_staged_secrets(staged))

    errors.extend(check_python_compile())
    errors.extend(check_dashboard_js())
    if errors:
        print("[GUARDRAILS FAILED]", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    # Always run core invariant tests
    rc = run_unittest(["tests/test_guardrails_invariants.py"])
    if rc != 0:
        return rc

    if args.full:
        return subprocess.call(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=REPO_ROOT,
        )

    if args.staged and staged:
        extra_tests: list[str] = []
        for rel in staged:
            name = Path(rel).name
            for t in MODULE_TEST_MAP.get(name, []):
                if t not in extra_tests and (REPO_ROOT / t).exists():
                    extra_tests.append(t)
        if extra_tests:
            print(f"[GUARDRAILS] Running targeted tests for staged modules: {', '.join(extra_tests)}")
            rc = run_unittest(extra_tests)
            if rc != 0:
                return rc

    print("[GUARDRAILS OK] All checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
