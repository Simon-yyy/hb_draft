#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按水印清单导出「中央彩色章/字母水印」源 PDF（遮挡正文、妨碍 OCR）。

默认只导出彩色章；不含粉网纹 / 禁止翻制 / 信息公开 / 商业角标等文字网纹类。
"""
from __future__ import annotations

import argparse
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

LIST_DIR = Path("/mnt/tra_bk/已解析行标文件/水印清单")
SRC_ROOT = Path("/mnt/tra_bk/行标文件")
OUT = SRC_ROOT / "水印文件_源PDF"
STAMP = datetime.now().strftime("%Y%m%d_%H%M%S")


def safe_type_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]', "_", s.strip())
    return s[:80] or "未知"


def copy_one(src: Path, dest_dir: Path) -> str:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if dest.is_file() and dest.stat().st_size == src.stat().st_size:
        return "skip"
    shutil.copy2(src, dest)
    return "ok"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--include-text-watermarks",
        action="store_true",
        help="额外导出文字网纹类（默认关闭；一般不要开）",
    )
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    print("indexing source PDFs...", flush=True)
    index: dict[str, dict[str, Path]] = {}
    for part_dir in sorted(SRC_ROOT.glob("需解析行标_part*")):
        m = re.search(r"part0*(\d+)", part_dir.name)
        if not m:
            continue
        part = f"{int(m.group(1)):03d}"
        mp: dict[str, Path] = {}
        for p in part_dir.glob("*.pdf"):
            mp[p.stem] = p
            mp[p.name] = p
        index[part] = mp
        print(f"  part{part}: {len(list(part_dir.glob('*.pdf')))} pdfs", flush=True)

    stats: Counter[str] = Counter()
    miss: list[tuple] = []
    manifest_rows: list[tuple] = []

    print("=== copy colored seals ===", flush=True)
    for f in sorted(LIST_DIR.glob("水印清单_已解析part_*.xlsx")):
        part = f.stem.split("_")[-1]
        wb = load_workbook(f, read_only=True, data_only=True)
        if "彩色章" not in wb.sheetnames:
            wb.close()
            continue
        ws = wb["彩色章"]
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            typ, _score, pdf_name, src_path = row[0], row[1], row[2], row[3]
            src = Path(str(src_path)) if src_path else None
            if not src or not src.is_file():
                src = index.get(part, {}).get(str(pdf_name).replace(".pdf", "")) or index.get(
                    part, {}
                ).get(str(pdf_name))
            if not src or not Path(src).is_file():
                stats["color_miss"] += 1
                miss.append(("彩色", part, typ, pdf_name))
                continue
            src = Path(src)
            dest_dir = OUT / f"part_{part}" / "彩色章" / safe_type_name(str(typ))
            st = copy_one(src, dest_dir)
            stats[f"color_{st}"] += 1
            manifest_rows.append(
                (part, "彩色章", typ, str(src), str(dest_dir / src.name), st)
            )
        wb.close()
        print(f"color part_{part} done {dict(stats)}", flush=True)

    if args.include_text_watermarks:
        print("=== copy text watermark PDFs (opt-in) ===", flush=True)
        for f in sorted(LIST_DIR.glob("水印清单_已解析part_*.xlsx")):
            part = f.stem.split("_")[-1]
            wb = load_workbook(f, read_only=True, data_only=True)
            if "文字网纹水印" not in wb.sheetnames:
                wb.close()
                continue
            ws = wb["文字网纹水印"]
            mp = index.get(part, {})
            n = 0
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                types_s, deliver_name = str(row[0]), str(row[1])
                src = mp.get(deliver_name) or mp.get(deliver_name + ".pdf")
                if not src:
                    for k, p in mp.items():
                        if not isinstance(k, str):
                            continue
                        if k.startswith(deliver_name) or deliver_name.startswith(k[:30]):
                            if Path(p).suffix.lower() == ".pdf":
                                src = p
                                break
                if not src or not Path(src).is_file():
                    stats["text_miss"] += 1
                    miss.append(("文字", part, types_s, deliver_name))
                    continue
                src = Path(src)
                for typ in [t.strip() for t in types_s.split("；") if t.strip()]:
                    dest_dir = OUT / f"part_{part}" / "文字网纹" / safe_type_name(typ)
                    st = copy_one(src, dest_dir)
                    stats[f"text_{st}"] += 1
                    manifest_rows.append(
                        (part, "文字网纹", typ, str(src), str(dest_dir / src.name), st)
                    )
                n += 1
                if n % 200 == 0:
                    print(f"  text part_{part} {n} ...", flush=True)
            wb.close()
            print(f"text part_{part} done rows~{n} {dict(stats)}", flush=True)
    else:
        print("skip 文字网纹（默认只导出中央彩色章/字母水印）", flush=True)

    miss_path = OUT / f"_导出失败_{STAMP}.txt"
    with miss_path.open("w", encoding="utf-8") as fo:
        fo.write(f"miss={len(miss)}\n")
        for m in miss:
            fo.write("\t".join(map(str, m)) + "\n")

    man_xlsx = OUT / f"_导出清单_{STAMP}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "导出明细"
    ws.append(["part", "大类", "水印类型", "源路径", "目标路径", "状态"])
    for r in manifest_rows:
        ws.append(list(r))
    for c in ws[1]:
        c.font = Font(bold=True)
    ws2 = wb.create_sheet("统计")
    ws2.append(["项", "值"])
    for k, v in sorted(stats.items()):
        ws2.append([k, v])
    ws2.append(["失败条数", len(miss)])
    wb.save(man_xlsx)

    readme = f"""水印文件_源PDF（从清单导出的源 PDF，按 part / 类型分目录）
生成: {STAMP}
位置: {OUT}

结构:
  part_XXX/
    彩色章/<类型>/*.pdf
    文字网纹/<类型>/*.pdf

清单 Excel 仍在: /mnt/tra_bk/已解析行标文件/水印清单/
本目录另有: _导出清单_*.xlsx 、 _导出失败_*.txt

统计: {dict(stats)}
失败: {len(miss)}
"""
    (OUT / "README.txt").write_text(readme, encoding="utf-8")
    LIST_DIR.mkdir(parents=True, exist_ok=True)
    (LIST_DIR / "源PDF在行标文件_水印文件_源PDF.txt").write_text(
        f"源 PDF 已导出到:\n{OUT}\n时间: {STAMP}\n", encoding="utf-8"
    )

    print("ALL_DONE", dict(stats), "miss", len(miss), flush=True)
    print("OUT", OUT, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
