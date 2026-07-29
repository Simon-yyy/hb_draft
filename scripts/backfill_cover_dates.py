#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对已解析目录中「发布/实施日期为空」的条目，仅做封面底部高清补扫（不整本重 OCR）。

示例：
  python scripts/backfill_cover_dates.py \\
    --parsed-dir /mnt/tra_bk/已解析行标文件/已解析part_004 \\
    --pdf-dir /mnt/tra_bk/行标文件/需解析行标_part004 \\
    --limit 20

默认只写回 intermediate.json / ocr_text.md，不重导 xlsx。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_page1(out_dir: Path) -> dict:
    cache = out_dir / "pages" / "page_0001.json"
    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {"page": 1, "blocks": [], "raw_ocr_boxes": []}


def _current_dates(out_dir: Path) -> tuple[str, str]:
    from scripts.export_std_catalog import extract_one

    try:
        row = extract_one(out_dir)
        return (row.get("publish_date") or "").strip(), (row.get("implement_date") or "").strip()
    except Exception:
        pass
    inter = out_dir / "intermediate.json"
    if inter.is_file():
        try:
            meta = (json.loads(inter.read_text(encoding="utf-8")).get("meta") or {})
            return (meta.get("publish_date") or "").strip(), (meta.get("implement_date") or "").strip()
        except (OSError, json.JSONDecodeError):
            pass
    return "", ""


def _find_pdf(pdf_dir: Path, stem_hint: str) -> Path | None:
    """按目录名/文档名模糊匹配源 PDF。"""
    if not pdf_dir.is_dir():
        return None
    # exact stem
    for p in pdf_dir.glob("*.pdf"):
        if p.stem == stem_hint:
            return p
    # loose: share significant token
    key = re.sub(r"[\s_]+", "", stem_hint)[:40]
    for p in pdf_dir.glob("*.pdf"):
        if key and key[:24] in re.sub(r"[\s_]+", "", p.stem):
            return p
    # number-year from name
    m = re.search(r"(\d[\d.]*)-\d{4}", stem_hint)
    if m:
        token = m.group(0)
        hits = [p for p in pdf_dir.glob("*.pdf") if token in p.name]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return hits[0]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="封面日期轻量补跑")
    ap.add_argument("--parsed-dir", required=True, help="已解析 part 目录")
    ap.add_argument("--pdf-dir", required=True, help="对应源 PDF 目录")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 条（0=全部缺日期）")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--only", default="", help="只处理名称包含该子串的目录")
    ap.add_argument(
        "--report",
        default="",
        help="CSV 报告路径（默认写到 parsed-dir 同级）",
    )
    args = ap.parse_args()

    parsed = Path(args.parsed_dir)
    pdf_dir = Path(args.pdf_dir)
    if not parsed.is_dir():
        print(f"[err] parsed-dir 不存在: {parsed}", file=sys.stderr)
        return 2

    from skills.parse_standard.cover_date_recover import (
        needs_cover_date_recover,
        patch_intermediate_and_ocr_md,
        recover_cover_dates,
    )
    from skills.parse_standard.paddle_engine import make_engine

    candidates: list[Path] = []
    for d in sorted(p for p in parsed.iterdir() if p.is_dir()):
        if args.only and args.only not in d.name:
            continue
        if not (d / "ocr_text.md").exists() and not (d / "intermediate.json").exists():
            continue
        pub, impl = _current_dates(d)
        if needs_cover_date_recover(publish_date=pub, implement_date=impl):
            candidates.append(d)
        if args.limit and len(candidates) >= args.limit:
            break

    print(f"[backfill] 缺日期候选 {len(candidates)} 条  parsed={parsed}", flush=True)
    if not candidates:
        return 0

    print("[backfill] 加载 PaddleOCR 引擎…", flush=True)
    engine = make_engine()

    rows = []
    ok = fail = skip = 0
    for i, out_dir in enumerate(candidates, 1):
        pdf = _find_pdf(pdf_dir, out_dir.name)
        if not pdf:
            skip += 1
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": "skip_no_pdf",
                    "publish_date": "",
                    "implement_date": "",
                }
            )
            print(f"[{i}/{len(candidates)}] skip no pdf: {out_dir.name}", flush=True)
            continue

        before_pub, before_impl = _current_dates(out_dir)
        page1 = _load_page1(out_dir)
        res_by_page = {1: page1}
        pages_dir = out_dir / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)

        print(f"[{i}/{len(candidates)}] {out_dir.name}", flush=True)
        try:
            info = recover_cover_dates(
                engine,
                str(pdf),
                str(out_dir),
                str(pages_dir),
                res_by_page,
                dpi=args.dpi,
            )
            pub = info.get("publish_date") or before_pub
            impl = info.get("implement_date") or before_impl
            if pub or impl:
                patch_intermediate_and_ocr_md(
                    str(out_dir), publish_date=pub, implement_date=impl
                )
            if pub and impl and (pub != before_pub or impl != before_impl or not before_pub or not before_impl):
                ok += 1
                status = "ok"
            elif pub or impl:
                ok += 1
                status = "partial"
            else:
                fail += 1
                status = "fail"
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": status,
                    "publish_date": pub,
                    "implement_date": impl,
                    "pdf": str(pdf),
                }
            )
        except Exception as e:
            fail += 1
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": f"error:{e}",
                    "publish_date": "",
                    "implement_date": "",
                    "pdf": str(pdf),
                }
            )
            print(f"  [err] {e}", flush=True)

    report = Path(args.report) if args.report else (
        parsed.parent / f"cover_date_backfill_{parsed.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    with report.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["doc", "status", "publish_date", "implement_date", "pdf"],
            extrasaction="ignore",
        )
        w.writeheader()
        w.writerows(rows)

    print(
        f"[backfill] 完成 ok/partial={ok} fail={fail} skip={skip} 报告={report}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
