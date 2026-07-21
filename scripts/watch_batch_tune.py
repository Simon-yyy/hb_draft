#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实时打印 batch 并发与 GPU/内存指标（只读监控，不调节 worker）。

用法：
  python scripts/watch_batch_tune.py
  python scripts/watch_batch_tune.py --interval 10 --gpus 0,1
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.auto_workers import suggest_worker_limit
from corelib.sys_monitor import collect_metrics


def parse_gpu_list(spec: str) -> list[int]:
    if not spec or spec.lower() == "auto":
        from scripts.batch_run import parse_gpu_list as _p

        return _p("auto")
    return [int(x.strip()) for x in spec.split(",") if x.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(description="实时监控系统性能并给出 worker 建议")
    ap.add_argument("--interval", type=float, default=15.0, help="采样间隔秒")
    ap.add_argument("--gpus", default="0,1", help="监控的 GPU，如 0,1")
    ap.add_argument("--current", type=int, default=8, help="假设当前并发上限")
    ap.add_argument("--min", dest="min_w", type=int, default=2)
    ap.add_argument("--max", dest="max_w", type=int, default=12)
    args = ap.parse_args()
    gpu_ids = parse_gpu_list(args.gpus)
    print(f"[watch] gpus={gpu_ids}  assume_workers={args.current}  range=[{args.min_w},{args.max_w}]")
    print("[watch] Ctrl+C 退出\n")
    try:
        while True:
            m = collect_metrics(gpu_ids)
            sug, reason = suggest_worker_limit(
                m,
                current=args.current,
                in_use=args.current,
                min_w=args.min_w,
                max_w=args.max_w,
            )
            ts = time.strftime("%H:%M:%S")
            arrow = ""
            if sug > args.current:
                arrow = " ↑"
            elif sug < args.current:
                arrow = " ↓"
            print(
                f"[{ts}] {m.summary()}  suggest={sug}{arrow}  ({reason})",
                flush=True,
            )
            time.sleep(max(3.0, args.interval))
    except KeyboardInterrupt:
        print("\n[watch] 退出")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
