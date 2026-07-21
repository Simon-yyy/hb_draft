# -*- coding: utf-8 -*-
"""监听成功交付目录，条数变化时刷新入库清单（供批量跑中途查看）。"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.batch_run import collect_catalog_ok_dirs, export_catalog_xlsx  # noqa: E402


def batch_alive() -> bool:
    r = subprocess.run(
        ["pgrep", "-f", "scripts/batch_run.py"],
        capture_output=True,
    )
    return r.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--deliver-dir",
        default="/mnt/tra_bk/已解析行标文件/已解析part_003",
        help="成功交付目录",
    )
    ap.add_argument("--interval", type=int, default=60, help="轮询秒数")
    ap.add_argument(
        "--until-batch-ends",
        action="store_true",
        help="batch_run 结束后再刷一次并退出",
    )
    args = ap.parse_args()

    deliver = Path(args.deliver_dir)
    paths = [ROOT / "output" / "标准入库清单.xlsx"]
    aux = Path("/mnt/tra_bk/行标解析工作区")
    aux.mkdir(parents=True, exist_ok=True)
    paths.append(aux / f"标准入库清单_{deliver.name}.xlsx")

    last = -1
    print(f"[watch] deliver={deliver} interval={args.interval}s", flush=True)
    while True:
        dirs = collect_catalog_ok_dirs(deliver, None)
        n = len(dirs)
        if n != last:
            export_catalog_xlsx(dirs, paths, label=f"watch n={n}")
            last = n
        if args.until_batch_ends and not batch_alive():
            dirs = collect_catalog_ok_dirs(deliver, None)
            export_catalog_xlsx(dirs, paths, label=f"watch-final n={len(dirs)}")
            print("[watch] batch_run ended, exit", flush=True)
            break
        time.sleep(max(5, int(args.interval)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
