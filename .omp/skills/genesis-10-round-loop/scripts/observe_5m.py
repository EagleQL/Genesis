#!/usr/bin/env python3
"""Live 5-minute Docker soak observer for Zaowu (smart-cell) iterative optimization loops.

Captures a t=0 baseline, samples every 60s during the soak window (default 300s),
inspects container logs & SQLite stats, computes exact before->after deltas, and flags
concrete anomalies to guide the next optimization round.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import subprocess
import sys
import time
import urllib.request
from typing import Any


def fetch_state(url: str) -> tuple[dict[str, Any] | None, float, str | None]:
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/api/state", timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data, round((time.perf_counter() - t0) * 1000.0, 2), None
    except Exception as exc:
        return None, round((time.perf_counter() - t0) * 1000.0, 2), f"{type(exc).__name__}:{exc}"


def docker_container_stats(service: str = "smart-cell-ui") -> dict[str, Any]:
    out: dict[str, Any] = {"restarts": None, "cpu_pct": None, "mem": None, "tracebacks": 0, "log_tail_errors": []}
    try:
        cid = subprocess.check_output(
            ["docker", "compose", "ps", "-q", service], text=True, timeout=5
        ).strip()
        if not cid:
            return out
        insp = subprocess.check_output(
            ["docker", "inspect", "--format", "{{.RestartCount}}", cid], text=True, timeout=5
        ).strip()
        out["restarts"] = int(insp) if insp.isdigit() else None
        st = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}|{{.MemUsage}}", cid],
            text=True,
            timeout=8,
        ).strip()
        if "|" in st:
            cpu, mem = st.split("|", 1)
            out["cpu_pct"] = cpu.strip()
            out["mem"] = mem.strip()
    except Exception:
        pass
    return out


def recent_container_errors(service: str = "smart-cell-ui", since_sec: int = 310) -> list[str]:
    try:
        logs = subprocess.check_output(
            ["docker", "compose", "logs", f"--since={since_sec}s", service],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
        )
    except Exception:
        return []
    hits: list[str] = []
    for line in logs.splitlines():
        low = line.lower()
        if any(k in low for k in ("traceback", "error:", "exception", "http 429", "http 500", "http 502")):
            hits.append(line.strip()[:180])
    return hits[-12:]


def extract_metrics(state: dict[str, Any]) -> dict[str, Any]:
    cells = state.get("cells") or []
    alive_cells = [c for c in cells if c.get("status") == "alive"]
    total_inv = sum(int(c.get("invocations", 0)) for c in alive_cells)
    total_err = sum(int(c.get("error_count", 0)) for c in alive_cells)
    avg_e = round(sum(float(c.get("energy", 0.0)) for c in alive_cells) / max(1, len(alive_cells)), 2)

    sensory = state.get("sensory") or {}
    sens_harvest = sum(int(m.get("total_harvest", 0)) for m in (sensory.get("modalities") or []))
    sens_errors = sum(
        int(o.get("error_total", 0))
        for m in (sensory.get("modalities") or [])
        for o in (m.get("active_organs") or [])
    )

    sym = state.get("symbolic") or {}
    atoms = state.get("atoms") or {}
    excl = state.get("exclusive_consumption") or {}
    usage = (state.get("usage") or {}).get("total") or {}
    pyr = (state.get("codex") or {}).get("pyramid") or {}
    db = state.get("db_stats") or {}
    ver = (state.get("verification") or {}).get("stats") or {}
    we = state.get("work_engine") or {}

    return {
        "poll_count": int(state.get("poll_count", 0)),
        "tick": int(state.get("tick", 0)),
        "alive_cells": len(alive_cells),
        "cell_invocations": total_inv,
        "cell_errors": total_err,
        "avg_cell_energy": avg_e,
        "alive_organisms": len([o for o in (state.get("organisms") or []) if o.get("status") == "alive"]),
        "pyramid_strict": bool(pyr.get("strict_monotonic")),
        "pyramid_healthy": bool(pyr.get("healthy")),
        "pyramid_by_level": pyr.get("by_level_pop") or {},
        "sensory_active": int(sensory.get("active_organ_count", 0)),
        "sensory_cap": int((sensory.get("bio_capacity") or {}).get("global_upper", 0)),
        "sensory_harvest": sens_harvest,
        "sensory_errors": sens_errors,
        "domain_throttle_skips": int(sensory.get("domain_throttle_skips", 0)),
        "exclusive_consumed": int(excl.get("total_exclusive_consumed", 0)),
        "contested_skips": int(excl.get("contested_skips", 0)),
        "unique_atoms": int(atoms.get("unique_active_atoms", 0)),
        "converged_atoms": int(atoms.get("converged_atom_count", 0)),
        "egglog_enriched": int(sym.get("total_outputs_enriched", 0)),
        "egglog_filtered": int(sym.get("total_outputs_filtered", 0)),
        "egglog_rewrites": int(sym.get("total_rewrites", 0)),
        "egglog_crossovers": int(sym.get("total_crossovers", 0)),
        "egglog_domain_backoffs": int(sym.get("domain_backoffs", 0)),
        "llm_calls": int(usage.get("calls", 0)),
        "llm_tokens": int(usage.get("total_tokens", 0)),
        "llm_usd": round(float(usage.get("cost_usd", 0.0)), 6),
        "verify_runs": int(ver.get("total_runs", 0)),
        "verify_avg_score": float(ver.get("avg_score", 0.0)),
        "db_size_mb": float(db.get("db_size_mb", 0.0)),
        "work_opps": len(we.get("opportunities") or []),
        "work_deliverables": len(we.get("recent_deliverables") or []),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="5-minute live Docker soak observer for genesis-10-round-loop")
    ap.add_argument("--round", type=int, default=1, help="Optimization round number")
    ap.add_argument("--seconds", type=int, default=300, help="Soak duration in seconds (default 300 = 5m)")
    ap.add_argument("--sample-every", type=int, default=60, help="Intermediate sample interval in seconds")
    ap.add_argument("--url", default="http://127.0.0.1:37429", help="Dashboard base URL")
    ap.add_argument("--service", default="smart-cell-ui", help="Docker Compose service name")
    args = ap.parse_args()

    started_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    st0, ms0, err0 = fetch_state(args.url)
    if st0 is None:
        print(f"[ROUND {args.round}] FATAL: baseline /api/state failed: {err0}", file=sys.stderr)
        return 2
    m0 = extract_metrics(st0)
    d0 = docker_container_stats(args.service)

    latencies: list[float] = [ms0]
    api_errors: list[str] = []
    pyramid_breaks = 0

    end_ts = time.monotonic() + max(0, args.seconds)
    step = max(5, min(args.sample_every, max(5, args.seconds)))
    while time.monotonic() < end_ts:
        rem = end_ts - time.monotonic()
        time.sleep(min(step, max(0.1, rem)))
        st_i, ms_i, err_i = fetch_state(args.url)
        latencies.append(ms_i)
        if st_i is None:
            api_errors.append(err_i or "unknown_error")
        else:
            mi = extract_metrics(st_i)
            if not mi["pyramid_strict"]:
                pyramid_breaks += 1

    st1, ms1, err1 = fetch_state(args.url)
    if st1 is None:
        print(f"[ROUND {args.round}] FATAL: final /api/state failed: {err1}", file=sys.stderr)
        return 2
    latencies.append(ms1)
    m1 = extract_metrics(st1)
    d1 = docker_container_stats(args.service)
    log_errs = recent_container_errors(args.service, since_sec=args.seconds + 15)

    # Compute exact deltas over the soak window
    deltas = {
        "polls": m1["poll_count"] - m0["poll_count"],
        "ticks": m1["tick"] - m0["tick"],
        "cell_invocations": m1["cell_invocations"] - m0["cell_invocations"],
        "cell_errors": m1["cell_errors"] - m0["cell_errors"],
        "sensory_harvest": m1["sensory_harvest"] - m0["sensory_harvest"],
        "sensory_errors": m1["sensory_errors"] - m0["sensory_errors"],
        "exclusive_consumed": m1["exclusive_consumed"] - m0["exclusive_consumed"],
        "contested_skips": m1["contested_skips"] - m0["contested_skips"],
        "egglog_enriched": m1["egglog_enriched"] - m0["egglog_enriched"],
        "egglog_filtered": m1["egglog_filtered"] - m0["egglog_filtered"],
        "egglog_crossovers": m1["egglog_crossovers"] - m0["egglog_crossovers"],
        "llm_calls": m1["llm_calls"] - m0["llm_calls"],
        "llm_tokens": m1["llm_tokens"] - m0["llm_tokens"],
        "llm_usd": round(m1["llm_usd"] - m0["llm_usd"], 6),
        "db_mb_delta": round(m1["db_size_mb"] - m0["db_size_mb"], 3),
    }

    # Automated anomaly detection to propose concrete next-round optimization targets
    anomalies: list[str] = []
    if d0["restarts"] is not None and d1["restarts"] is not None and d1["restarts"] > d0["restarts"]:
        anomalies.append(f"CONTAINER_RESTARTED: {d0['restarts']} -> {d1['restarts']}")
    if api_errors:
        anomalies.append(f"API_ERRORS: {len(api_errors)} failed probes ({api_errors[0]})")
    if max(latencies) > 400.0:
        anomalies.append(f"HIGH_API_LATENCY: max={max(latencies)}ms avg={round(sum(latencies)/len(latencies), 1)}ms")
    if deltas["cell_errors"] > 0:
        anomalies.append(f"CELL_RUNTIME_ERRORS: +{deltas['cell_errors']} errors during soak")
    if deltas["polls"] == 0 and args.seconds >= 60:
        anomalies.append("POLL_STALLED: poll_count did not advance during soak")
    if deltas["sensory_errors"] >= 5:
        anomalies.append(f"SENSORY_ERRORS_SPIKE: +{deltas['sensory_errors']} sensory fetch errors")
    if not m1["pyramid_strict"] or pyramid_breaks > 0:
        anomalies.append(f"PYRAMID_INVERSION: breaks={pyramid_breaks} latest={m1['pyramid_by_level']}")
    if m1["avg_cell_energy"] > 22.0 or m1["avg_cell_energy"] < 4.0:
        anomalies.append(f"ENERGY_IMBALANCE: avg_cell_energy={m1['avg_cell_energy']}")
    if deltas["db_mb_delta"] > 3.0:
        anomalies.append(f"DB_FAST_GROWTH: +{deltas['db_mb_delta']} MB in {args.seconds}s")
    if log_errs:
        anomalies.append(f"LOG_ERRORS: {len(log_errs)} error/traceback lines in container logs")

    report = {
        "round": args.round,
        "started_at": started_iso,
        "soak_seconds": args.seconds,
        "api_latency_ms": {
            "min": min(latencies),
            "avg": round(sum(latencies) / len(latencies), 2),
            "max": max(latencies),
        },
        "container": {"before": d0, "after": d1},
        "snapshot_after": m1,
        "deltas": deltas,
        "anomalies": anomalies,
        "log_error_samples": log_errs[:5],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
