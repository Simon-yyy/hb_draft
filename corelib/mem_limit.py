# -*- coding: utf-8 -*-
"""单进程地址空间上限，防止 OCR worker 把整机内存吃光。"""
from __future__ import annotations

import os
import sys


def apply_address_space_limit_gb(gb: float | None = None, *, env_key: str = "BATCH_WORKER_MEM_GB") -> float | None:
    """对当前进程设置 RLIMIT_AS（虚拟地址空间上限，单位 GiB）。

    - gb 优先；否则读环境变量 env_key；都没有则不设置。
    - 成功返回实际 GiB；失败或不支持返回 None。
    """
    if gb is None:
        raw = (os.environ.get(env_key) or "").strip()
        if not raw:
            return None
        try:
            gb = float(raw)
        except ValueError:
            return None
    if gb is None or gb <= 0:
        return None
    try:
        import resource
    except ImportError:
        return None
    lim = int(float(gb) * 1024 ** 3)
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        # 不可抬高 hard；取与现有 hard 的较小值
        if hard != resource.RLIM_INFINITY and lim > hard:
            lim = hard
        resource.setrlimit(resource.RLIMIT_AS, (lim, hard if hard != resource.RLIM_INFINITY else lim))
    except (ValueError, OSError) as e:
        print(f"[mem-limit] 设置失败: {e}", file=sys.stderr, flush=True)
        return None
    return float(gb)


def preexec_address_space_limit_gb(gb: float):
    """供 subprocess.run(..., preexec_fn=...) 使用：子进程启动瞬间设限。"""
    def _set():
        apply_address_space_limit_gb(gb)
    return _set
