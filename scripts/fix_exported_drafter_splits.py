#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""就地修复已导出入库清单中的误拆起草单位（母院、下属所）。

用法：
  .venv/bin/python scripts/fix_exported_drafter_splits.py
  .venv/bin/python scripts/fix_exported_drafter_splits.py --path /mnt/tra_bk/已解析行标文件
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from export_std_catalog import repair_false_split_drafter  # noqa: E402


def fix_xlsx(path: Path, *, backup: bool = True) -> tuple[int, int]:
    from openpyxl import load_workbook

    wb = load_workbook(path)
    ws = wb.active
    headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    try:
        di = headers.index("起草单位")
    except ValueError:
        # try English
        try:
            di = headers.index("drafter")
        except ValueError:
            wb.close()
            return 0, 0

    changed = 0
    scanned = 0
    col = di + 1
    for r in range(2, ws.max_row + 1):
        cell = ws.cell(r, col)
        old = cell.value
        if old is None or not str(old).strip():
            continue
        scanned += 1
        new = repair_false_split_drafter(str(old).strip())
        if new != str(old).strip():
            cell.value = new
            changed += 1

    if changed:
        if backup:
            # 备份进同级「标准入库清单_备份」，勿污染交付根目录
            bak_dir = path.parent / "标准入库清单_备份"
            try:
                bak_dir.mkdir(parents=True, exist_ok=True)
                bak = bak_dir / (
                    f"{path.name}.bak_drafter_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )
                shutil.copy2(path, bak)
            except OSError:
                # CIFS 等可能不便写 bak，跳过
                pass
        tmp = path.with_suffix(path.suffix + ".tmp_fix.xlsx")
        wb.save(tmp)
        wb.close()
        tmp.replace(path)
    else:
        wb.close()
    return scanned, changed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--path",
        action="append",
        default=[],
        help="扫描目录（可多次）；默认本地交付+阵列交付+工作区",
    )
    ap.add_argument("--no-backup", action="store_true")
    args = ap.parse_args()
    roots = [Path(p) for p in args.path] if args.path else [
        Path("/home/zkbz01/std_datadraft/已解析行标文件"),
        Path("/mnt/tra_bk/已解析行标文件"),
        Path("/mnt/tra_bk/行标解析工作区"),
        Path("/home/zkbz01/std_datadraft/行标解析工作区"),
    ]

    files: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.glob("标准入库清单_已解析part_*.xlsx")):
            key = str(p.resolve()) if p.exists() else str(p)
            # CIFS resolve may fail / same file
            key = f"{root.name}:{p.name}" if "tra_bk" in str(p) else str(p)
            # dedupe by absolute path string
            abs_key = str(p)
            if abs_key in seen:
                continue
            seen.add(abs_key)
            files.append(p)

    print(f"files={len(files)}")
    total_ch = 0
    for p in files:
        try:
            scanned, changed = fix_xlsx(p, backup=not args.no_backup)
        except Exception as e:
            print(f"[err] {p}: {e}")
            continue
        flag = "FIXED" if changed else "ok"
        print(f"[{flag}] {p}  rows_with_drafter={scanned}  changed={changed}")
        total_ch += changed
    print(f"DONE total_changed_rows={total_ch}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
