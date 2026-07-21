# -*- coding: utf-8 -*-
"""系统/GPU 指标采集，供 batch 自动调节 worker 数。"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass


@dataclass
class SystemMetrics:
    gpu_util_avg: float | None  # 0~100，无 GPU 时为 None
    gpu_mem_used_mb: float | None
    gpu_mem_total_mb: float | None
    gpu_mem_pct: float | None
    cpu_util: float | None  # 0~100
    ram_used_pct: float | None  # 0~100
    gpu_count: int = 0

    def summary(self) -> str:
        parts = []
        if self.gpu_util_avg is not None:
            parts.append(f"gpu={self.gpu_util_avg:.0f}%")
        if self.gpu_mem_pct is not None:
            parts.append(f"vram={self.gpu_mem_pct:.0f}%")
        if self.cpu_util is not None:
            parts.append(f"cpu={self.cpu_util:.0f}%")
        if self.ram_used_pct is not None:
            parts.append(f"ram={self.ram_used_pct:.0f}%")
        return " ".join(parts) if parts else "no-metrics"


def _read_ram_pct() -> float | None:
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                k, v = line.split(":", 1)
                mem[k.strip()] = int(v.split()[0])
        total = mem.get("MemTotal", 0)
        avail = mem.get("MemAvailable", mem.get("MemFree", 0))
        if total <= 0:
            return None
        used_pct = (1.0 - avail / total) * 100.0
        return max(0.0, min(100.0, used_pct))
    except OSError:
        return None


def _read_cpu_pct() -> float | None:
    try:
        with open("/proc/stat", encoding="utf-8") as f:
            line = f.readline()
        if not line.startswith("cpu "):
            return None
        vals = [int(x) for x in line.split()[1:]]
        if len(vals) < 4:
            return None
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        if total <= 0:
            return None
        # 单次采样：用 loadavg 近似（避免 sleep）
        with open("/proc/loadavg", encoding="utf-8") as f:
            load1 = float(f.read().split()[0])
        import os

        ncpu = os.cpu_count() or 1
        return max(0.0, min(100.0, (load1 / ncpu) * 100.0))
    except (OSError, ValueError):
        return None


def _query_nvidia() -> tuple[list[float], list[float], list[float]]:
    """返回 (utils, mem_used_mb, mem_total_mb) 各 GPU 列表。"""
    if not shutil.which("nvidia-smi"):
        return [], [], []
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=8,
            stderr=subprocess.DEVNULL,
        )
    except (subprocess.SubprocessError, OSError):
        return [], [], []
    utils: list[float] = []
    used: list[float] = []
    total: list[float] = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3:
            continue
        try:
            utils.append(float(parts[0]))
            used.append(float(parts[1]))
            total.append(float(parts[2]))
        except ValueError:
            continue
    return utils, used, total


def collect_metrics(gpu_ids: list[int] | None = None) -> SystemMetrics:
    """采集当前系统指标。gpu_ids 指定时只统计这些卡。"""
    utils, mem_used, mem_total = _query_nvidia()
    if gpu_ids and utils:
        picked_u, picked_used, picked_total = [], [], []
        for i in gpu_ids:
            if 0 <= i < len(utils):
                picked_u.append(utils[i])
                picked_used.append(mem_used[i])
                picked_total.append(mem_total[i])
        utils, mem_used, mem_total = picked_u, picked_used, picked_total

    gpu_util = sum(utils) / len(utils) if utils else None
    used_sum = sum(mem_used) if mem_used else None
    total_sum = sum(mem_total) if mem_total else None
    mem_pct = None
    if used_sum is not None and total_sum and total_sum > 0:
        mem_pct = (used_sum / total_sum) * 100.0

    return SystemMetrics(
        gpu_util_avg=gpu_util,
        gpu_mem_used_mb=used_sum,
        gpu_mem_total_mb=total_sum,
        gpu_mem_pct=mem_pct,
        cpu_util=_read_cpu_pct(),
        ram_used_pct=_read_ram_pct(),
        gpu_count=len(utils),
    )
