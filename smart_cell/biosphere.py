from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

from .types import CellRecord, CellStatus, OrganismRecord

# Module-level state for delta-based cgroup CPU utilization measurement
_LAST_CPU_SAMPLE: tuple[float, int] | None = None


def _read_cgroup_cpu_limit_cores(cpu_budget_pct: int = 50) -> tuple[float, str]:
    """Read real container CPU core limit from cgroup v2/v1, falling back to host cpu_count."""
    host_cores = max(1, int(os.cpu_count() or 2))
    cg2 = Path("/sys/fs/cgroup/cpu.max")
    if cg2.exists():
        try:
            parts = cg2.read_text(encoding="utf-8", errors="replace").strip().split()
            if len(parts) >= 2 and parts[0] != "max":
                quota = int(parts[0])
                period = max(1, int(parts[1]))
                cores = round(max(0.25, quota / period), 2)
                return cores, "cgroup_v2"
        except Exception:
            pass
    cg1_q = Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
    cg1_p = Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    if cg1_q.exists() and cg1_p.exists():
        try:
            q = int(cg1_q.read_text().strip())
            p = max(1, int(cg1_p.read_text().strip()))
            if q > 0:
                return round(max(0.25, q / p), 2), "cgroup_v1"
        except Exception:
            pass
    eff = round(max(0.5, host_cores * max(10, min(100, cpu_budget_pct)) / 100.0), 2)
    return eff, "host_budget"


def _read_cgroup_cpu_used_pct(limit_cores: float) -> float:
    """Measure real container CPU utilization (%) from cgroup cpu.stat delta, fallback loadavg."""
    global _LAST_CPU_SAMPLE
    stat_path = Path("/sys/fs/cgroup/cpu.stat")
    now = time.monotonic()
    if stat_path.exists():
        try:
            usage_usec = None
            for line in stat_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("usage_usec"):
                    usage_usec = int(line.split()[1])
                    break
            if usage_usec is not None:
                prev = _LAST_CPU_SAMPLE
                _LAST_CPU_SAMPLE = (now, usage_usec)
                if prev is not None and (now - prev[0]) >= 0.2:
                    dt = now - prev[0]
                    dusec = max(0, usage_usec - prev[1])
                    used_cores = (dusec / 1_000_000.0) / dt
                    return round(min(100.0, max(0.0, (used_cores / max(0.25, limit_cores)) * 100.0)), 1)
        except Exception:
            pass
    try:
        load1 = os.getloadavg()[0]
        return round(min(100.0, max(0.0, (load1 / max(0.25, limit_cores)) * 100.0)), 1)
    except Exception:
        return 12.0


def _read_memory_usage_mb() -> tuple[float, float, str]:
    """Read real container memory usage & hard cap (MiB) from cgroup v2 or /proc/meminfo."""
    c_cur = Path("/sys/fs/cgroup/memory.current")
    c_max = Path("/sys/fs/cgroup/memory.max")
    if c_cur.exists() and c_max.exists():
        try:
            cur_b = int(c_cur.read_text().strip())
            max_txt = c_max.read_text().strip()
            if max_txt != "max":
                max_b = max(1, int(max_txt))
                return round(cur_b / (1024 * 1024), 1), round(max_b / (1024 * 1024), 1), "cgroup_v2"
        except Exception:
            pass
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            vals: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split(":")
                if len(parts) == 2:
                    vals[parts[0].strip()] = int(parts[1].strip().split()[0])
            tot_kb = vals.get("MemTotal", 0)
            avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
            if tot_kb > 0:
                used_mb = round((tot_kb - avail_kb) / 1024.0, 1)
                tot_mb = round(tot_kb / 1024.0, 1)
                return used_mb, tot_mb, "proc_meminfo"
        except Exception:
            pass
    return 128.0, 2048.0, "fallback"


def _read_pids_and_gpu(workspace_path: str = "/workspace") -> dict[str, Any]:
    """Probe real GPU availability and container PIDs/disk breathing headroom ('Air')."""
    gpu_available = False
    gpu_label_zh = "无物理GPU（纯CPU大气层）"
    gpu_label_en = "No GPU (CPU-only atmosphere)"
    if Path("/dev/nvidia0").exists() or Path("/dev/nvidiactl").exists():
        gpu_available = True
        gpu_label_zh = "NVIDIA GPU 可用"
        gpu_label_en = "NVIDIA GPU Ready"
    elif Path("/dev/dri/renderD128").exists():
        gpu_available = True
        gpu_label_zh = "DRI/GPU 加速可用"
        gpu_label_en = "DRI GPU Ready"

    pids_cur, pids_max = 8, 256
    p_cur = Path("/sys/fs/cgroup/pids.current")
    p_max = Path("/sys/fs/cgroup/pids.max")
    if p_cur.exists() and p_max.exists():
        try:
            pids_cur = int(p_cur.read_text().strip())
            txt = p_max.read_text().strip()
            if txt != "max":
                pids_max = max(16, int(txt))
        except Exception:
            pass

    disk_used_pct = 0.0
    try:
        du = shutil.disk_usage(workspace_path if Path(workspace_path).exists() else ".")
        if du.total > 0:
            disk_used_pct = round((du.used / du.total) * 100.0, 1)
    except Exception:
        pass

    pids_pct = round(min(100.0, (pids_cur / max(1, pids_max)) * 100.0), 1)
    return {
        "gpu_available": gpu_available,
        "gpu_label_zh": gpu_label_zh,
        "gpu_label_en": gpu_label_en,
        "pids_current": pids_cur,
        "pids_max": pids_max,
        "pids_used_pct": pids_pct,
        "disk_used_pct": disk_used_pct,
    }


def compute_organism_resource_footprint(
    org: OrganismRecord, org_cells: list[CellRecord]
) -> dict[str, Any]:
    """Compute an individual organism's tangible CPU/Memory abiotic consumption."""
    alive = [c for c in org_cells if c.status == CellStatus.ALIVE.value]
    cell_cnt = len(alive)
    # Biological CPU demand: cumulative execution latency & metabolic bias
    cpu_ms_load = sum(max(2.0, float(c.avg_exec_ms or 5.0)) for c in alive) * float(org.metabolic_bias or 1.0)
    # Biological Memory demand: live stateful synaptic memory + per-cell interpreter/AST overhead
    state_bytes = sum(max(0, int(c.state_bytes or 0)) for c in alive)
    mem_est_mb = round((state_bytes / (1024 * 1024)) + cell_cnt * 1.4 + 2.5, 2)
    # Resource efficiency: lower footprint per cell = greener/leaner organism
    eff_score = round(max(0.1, min(1.0, 1.0 - (cpu_ms_load / 600.0) * 0.4 - (mem_est_mb / 60.0) * 0.4)), 2)
    return {
        "cells": cell_cnt,
        "cpu_load_ms": round(cpu_ms_load, 1),
        "state_bytes": state_bytes,
        "mem_est_mb": mem_est_mb,
        "efficiency": eff_score,
        "grade_zh": "🌱 极致节能" if eff_score >= 0.8 else ("⚡ 均衡能耗" if eff_score >= 0.55 else "🔥 高耗能重型"),
        "grade_en": "🌱 Ultra-Lean" if eff_score >= 0.8 else ("⚡ Balanced" if eff_score >= 0.55 else "🔥 Heavy Consumer"),
    }


def sample_abiotic_biosphere(
    alive_orgs: list[OrganismRecord],
    alive_cells: list[CellRecord],
    *,
    base_max_organisms: int = 8,
    cpu_budget_pct: int = 50,
    turbo_active: bool = False,
    override: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Sample real finite abiotic resources of the container biosphere:
    - Sunlight = CPU cores / compute quota & live utilization
    - Water    = RAM quota & live memory usage (+ cellular synaptic memory)
    - Air      = GPU availability + container PIDs & I/O breathing headroom
    Applies Liebig's Law of the Minimum to compute dynamic carrying capacity K & metabolic stress."""
    cpu_limit_cores, cpu_src = _read_cgroup_cpu_limit_cores(cpu_budget_pct=cpu_budget_pct)
    os_cpu_pct = _read_cgroup_cpu_used_pct(cpu_limit_cores)
    mem_used_mb, mem_max_mb, mem_src = _read_memory_usage_mb()
    air = _read_pids_and_gpu()

    if override:
        if "cpu_used_pct" in override:
            os_cpu_pct = max(0.0, min(100.0, float(override["cpu_used_pct"])))
        if "mem_used_pct" in override:
            mem_used_mb = round(mem_max_mb * max(0.0, min(100.0, float(override["mem_used_pct"]))) / 100.0, 1)
        if "pids_used_pct" in override:
            air["pids_used_pct"] = max(0.0, min(100.0, float(override["pids_used_pct"])))

    # Biological biomass load on finite resources (scales tangibly with live organisms & cells!)
    org_cnt = len(alive_orgs)
    cell_cnt = len([c for c in alive_cells if c.status == CellStatus.ALIVE.value and c.kind == "differentiated"])
    total_state_kb = round(sum(max(0, int(c.state_bytes or 0)) for c in alive_cells) / 1024.0, 2)
    bio_cpu_demand_pct = min(
        65.0,
        round((cell_cnt * 0.9 + org_cnt * 2.4 + (12.0 if turbo_active else 0.0)) / max(1.0, cpu_limit_cores / 2.0), 1),
    )
    eff_cpu_pct = round(min(100.0, max(os_cpu_pct, os_cpu_pct * 0.65 + bio_cpu_demand_pct * 0.55)), 1)

    os_mem_pct = round(min(100.0, (mem_used_mb / max(1.0, mem_max_mb)) * 100.0), 1)
    bio_mem_mb = round(cell_cnt * 1.4 + org_cnt * 2.5 + total_state_kb / 1024.0, 1)
    eff_mem_pct = round(min(100.0, max(os_mem_pct, ((mem_used_mb + bio_mem_mb) / max(1.0, mem_max_mb)) * 100.0)), 1)

    # Air combines PIDs saturation, disk pressure, and GPU absence (slight compute-atmosphere ceiling)
    air_used_pct = round(
        min(
            100.0,
            max(
                float(air["pids_used_pct"]),
                float(air["pids_used_pct"]) * 0.65
                + float(air["disk_used_pct"]) * 0.20
                + (8.0 if not air["gpu_available"] else 0.0)
                + org_cnt * 1.5,
            ),
        ),
        1,
    )

    sunlight_avail = round(max(0.0, min(1.0, 1.0 - eff_cpu_pct / 100.0)), 3)
    water_avail = round(max(0.0, min(1.0, 1.0 - eff_mem_pct / 100.0)), 3)
    air_avail = round(max(0.0, min(1.0, 1.0 - air_used_pct / 100.0)), 3)

    # Liebig's Law of the Minimum: scarcest abiotic resource bottlenecks the biosphere!
    factors = [
        ("cpu", sunlight_avail, "☀️ 阳光 (CPU 算力)", "☀️ Sunlight (CPU)"),
        ("memory", water_avail, "💧 水源 (内存容量)", "💧 Water (Memory)"),
        ("gpu_air", air_avail, "💨 空气 (GPU / 进程空间)", "💨 Air (GPU / PIDs)"),
    ]
    limiting = min(factors, key=lambda x: x[1])
    min_avail = limiting[1]
    avg_avail = (sunlight_avail + water_avail + air_avail) / 3.0
    # Pressure blends worst bottleneck (65%) + overall load (35%)
    abiotic_pressure = round(max(0.0, min(1.0, 1.0 - (0.65 * min_avail + 0.35 * avg_avail))), 3)

    # Dynamic Carrying Capacity K: contracts when sunlight/water/air tighten!
    if abiotic_pressure < 0.35:
        eff_k = int(base_max_organisms)
    elif abiotic_pressure < 0.65:
        eff_k = max(3, int(round(base_max_organisms * (1.0 - (abiotic_pressure - 0.25) * 0.75))))
    else:
        eff_k = max(2, int(round(base_max_organisms * max(0.28, 1.0 - abiotic_pressure * 0.85))))

    metabolic_stress_mult = (
        0.92
        if abiotic_pressure < 0.20
        else round(1.0 + max(0.0, abiotic_pressure - 0.25) * 1.35, 3)
    )

    if abiotic_pressure >= 0.70:
        st_zh = f"⚠️ 资源枯竭危机（受限于 {limiting[2]}）：生态承载力骤降至 K={eff_k}，触发节流休眠与高耗能淘汰"
        st_en = f"Abiotic Crunch (limited by {limiting[3]}): carrying cap K={eff_k}"
    elif abiotic_pressure >= 0.40:
        st_zh = f"⚡ 资源趋紧（瓶颈：{limiting[2]}）：承载力 K={eff_k}，优先繁衍低 CPU / 低内存轻量化物种"
        st_en = f"Abiotic Tension (limited by {limiting[3]}): K={eff_k}, favoring lean species"
    else:
        st_zh = f"🌿 阳光水源空气充沛：容器资源宽裕，动态承载力满载 K={eff_k}，支持高多样性共生演化"
        st_en = f"Lush Biosphere: abundant CPU/RAM/Air, carrying cap K={eff_k}"

    return {
        "sunlight": {
            "label_zh": "☀️ 阳光 (CPU)",
            "label_en": "☀️ Sunlight (CPU)",
            "limit_cores": cpu_limit_cores,
            "source": cpu_src,
            "os_used_pct": os_cpu_pct,
            "bio_demand_pct": bio_cpu_demand_pct,
            "used_pct": eff_cpu_pct,
            "avail_pct": int(round(sunlight_avail * 100)),
        },
        "water": {
            "label_zh": "💧 水源 (内存)",
            "label_en": "💧 Water (RAM)",
            "used_mb": mem_used_mb,
            "bio_est_mb": bio_mem_mb,
            "limit_mb": mem_max_mb,
            "state_kb": total_state_kb,
            "source": mem_src,
            "used_pct": eff_mem_pct,
            "avail_pct": int(round(water_avail * 100)),
        },
        "air": {
            "label_zh": "💨 空气 (GPU/进程)",
            "label_en": "💨 Air (GPU/PIDs)",
            **air,
            "used_pct": air_used_pct,
            "avail_pct": int(round(air_avail * 100)),
        },
        "limiting_factor": limiting[0],
        "limiting_zh": limiting[2],
        "limiting_en": limiting[3],
        "abiotic_pressure": abiotic_pressure,
        "pressure_pct": int(round(abiotic_pressure * 100)),
        "base_carrying_capacity": int(base_max_organisms),
        "carrying_capacity": int(eff_k),
        "metabolic_stress_mult": metabolic_stress_mult,
        "status_zh": st_zh,
        "status_en": st_en,
        "sampled_at": time.time(),
    }
