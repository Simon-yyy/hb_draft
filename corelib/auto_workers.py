# -*- coding: utf-8 -*-
"""按 GPU/内存实时调节 batch 并发上限。"""
from __future__ import annotations

import threading
import time
from typing import Callable

from corelib.sys_monitor import SystemMetrics, collect_metrics


class ConcurrencyLimiter:
    """动态并发上限：线程池大小固定为 max_workers，实际同时跑的任务数由 limit 控制。"""

    def __init__(self, limit: int):
        self._limit = max(1, int(limit))
        self.in_use = 0
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)

    @property
    def limit(self) -> int:
        with self._lock:
            return self._limit

    def acquire(self) -> None:
        with self._cond:
            while self.in_use >= self._limit:
                self._cond.wait(timeout=2.0)
            self.in_use += 1

    def release(self) -> None:
        with self._cond:
            self.in_use -= 1
            self._cond.notify_all()

    def set_limit(self, new_limit: int) -> int:
        with self._cond:
            old = self._limit
            self._limit = max(1, int(new_limit))
            self._cond.notify_all()
            return old


class AutoWorkerController:
    """后台采样系统指标，调节 ConcurrencyLimiter。"""

    def __init__(
        self,
        limiter: ConcurrencyLimiter,
        *,
        min_workers: int,
        max_workers: int,
        gpu_ids: list[int],
        interval_sec: float = 20.0,
        on_adjust: Callable[[int, int, SystemMetrics, str], None] | None = None,
    ):
        self.limiter = limiter
        self.min_workers = max(1, min_workers)
        self.max_workers = max(self.min_workers, max_workers)
        self.gpu_ids = gpu_ids
        self.interval_sec = max(5.0, float(interval_sec))
        self.on_adjust = on_adjust
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="auto-workers", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.interval_sec + 5)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_sec):
            try:
                m = collect_metrics(self.gpu_ids)
                new_limit, reason = suggest_worker_limit(
                    m,
                    current=self.limiter.limit,
                    in_use=self.limiter.in_use,
                    min_w=self.min_workers,
                    max_w=self.max_workers,
                )
                if new_limit != self.limiter.limit:
                    old = self.limiter.set_limit(new_limit)
                    if self.on_adjust:
                        self.on_adjust(old, new_limit, m, reason)
            except Exception as e:
                if self.on_adjust:
                    self.on_adjust(
                        self.limiter.limit,
                        self.limiter.limit,
                        SystemMetrics(None, None, None, None, None, None),
                        f"monitor_error:{e}",
                    )


def suggest_worker_limit(
    m: SystemMetrics,
    *,
    current: int,
    in_use: int,
    min_w: int,
    max_w: int,
) -> tuple[int, str]:
    """根据指标建议新的并发上限。返回 (new_limit, reason)。"""
    limit = current
    reason = "hold"

    # 内存压力：优先降并发
    if m.ram_used_pct is not None and m.ram_used_pct >= 92:
        limit = max(min_w, current - 2)
        reason = f"ram>{m.ram_used_pct:.0f}%"
    elif m.ram_used_pct is not None and m.ram_used_pct >= 85:
        limit = max(min_w, current - 1)
        reason = f"ram>{m.ram_used_pct:.0f}%"

    if m.gpu_mem_pct is not None and m.gpu_mem_pct >= 90:
        limit = min(limit, max(min_w, current - 2))
        reason = f"vram>{m.gpu_mem_pct:.0f}%"
    elif m.gpu_mem_pct is not None and m.gpu_mem_pct >= 82:
        limit = min(limit, max(min_w, current - 1))
        reason = f"vram>{m.gpu_mem_pct:.0f}%"

    # GPU 偏闲且显存有余：OCR 可能在等 CPU/IO，可加压
    if (
        limit == current
        and m.gpu_util_avg is not None
        and m.gpu_mem_pct is not None
        and m.gpu_util_avg < 35
        and m.gpu_mem_pct < 75
        and in_use >= current
        and current < max_w
    ):
        limit = min(max_w, current + 1)
        reason = f"gpu_idle({m.gpu_util_avg:.0f}%) slots_full"

    # GPU 忙且显存还有空间：可略增（4090 常见单任务占显存少）
    elif (
        limit == current
        and m.gpu_util_avg is not None
        and m.gpu_mem_pct is not None
        and m.gpu_util_avg > 55
        and m.gpu_mem_pct < 70
        and current < max_w
    ):
        limit = min(max_w, current + 1)
        reason = f"gpu_busy({m.gpu_util_avg:.0f}%) vram_ok"

    # GPU 持续高负载且显存紧：降压
    elif (
        limit == current
        and m.gpu_util_avg is not None
        and m.gpu_mem_pct is not None
        and m.gpu_util_avg > 88
        and m.gpu_mem_pct > 78
        and current > min_w
    ):
        limit = max(min_w, current - 1)
        reason = f"gpu_saturated util={m.gpu_util_avg:.0f}%"

    limit = max(min_w, min(max_w, limit))
    if limit == current:
        return current, reason if reason != "hold" else "stable"
    return limit, reason
