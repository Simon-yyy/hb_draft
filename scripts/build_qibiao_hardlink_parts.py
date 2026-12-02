#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""企标全量：按 CSV 为 part002+ 建硬链分卷（part001 已就绪）。"""
from __future__ import annotations

import csv
import os
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CSV = Path(os.environ.get("QIBIAO_QUEUE_CSV", str(PROJECT_ROOT / "output" / "queues" / "企标全量待解析_去交付.csv"))).expanduser()
PART_ROOT = Path(os.environ.get("QIBIAO_PART_ROOT", "/mnt/std_bk/标准文件解析/企标解析工作区/需解析企标_分卷")).expanduser()
if not CSV.is_file():
    raise SystemExit(f"队列 CSV 不存在：{CSV}；请通过 QIBIAO_QUEUE_CSV 指定输入清单")
PART_ROOT.mkdir(parents=True, exist_ok=True)

ok = fail = 0
cur_part = None
t0 = time.time()
with CSV.open(encoding="utf-8") as f:
    for row in csv.DictReader(f):
        part = row["part"]
        if part == "part001":
            continue
        if part != cur_part:
            cur_part = part
            d = PART_ROOT / f"需解析企标_{part}"
            d.mkdir(parents=True, exist_ok=True)
            print(f"[{time.strftime('%F %T')}] start {part}", flush=True)
        dest = PART_ROOT / f"需解析企标_{part}" / row["name"]
        try:
            if dest.exists():
                ok += 1
                continue
            os.link(row["source"], dest)
            ok += 1
        except OSError as e:
            # CIFS/路径过长：跳过该文件，不中断整卷建队
            fail += 1
            if fail <= 50 or getattr(e, "errno", None) == 36:
                print(f"FAIL {part} {row['name'][:80]}: {e}", flush=True)
            continue
        if (ok + fail) % 5000 == 0:
            print(
                f"  progress ok={ok} fail={fail} elapsed={time.time() - t0:.0f}s",
                flush=True,
            )

idx = PART_ROOT / "parts_index.tsv"
parts = sorted(PART_ROOT.glob("需解析企标_part*"))
with idx.open("w", encoding="utf-8") as f:
    f.write("part\tcount\tdir\n")
    for d in parts:
        cnt = sum(1 for _ in d.iterdir())
        f.write(f"{d.name.replace('需解析企标_', '')}\t{cnt}\t{d}\n")
print(
    f"DONE ok={ok} fail={fail} parts={len(parts)} elapsed={time.time() - t0:.0f}s",
    flush=True,
)
