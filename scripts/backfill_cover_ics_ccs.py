#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backfill missing cover ICS/CCS via HD re-OCR on page 1 (no full re-parse)."""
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


def _current_ics_ccs(out_dir: Path) -> tuple[str, str]:
    from scripts.export_std_catalog import extract_one

    try:
        row = extract_one(out_dir)
        return (row.get("ics") or "").strip(), (row.get("ccs") or "").strip()
    except Exception:
        return "", ""


def _find_pdf(pdf_dir: Path, stem_hint: str) -> Path | None:
    if not pdf_dir.is_dir():
        return None
    for p in pdf_dir.glob("*.pdf"):
        if p.stem == stem_hint:
            return p
    key = re.sub(r"[\s_]+", "", stem_hint)[:40]
    for p in pdf_dir.glob("*.pdf"):
        if key and key[:24] in re.sub(r"[\s_]+", "", p.stem):
            return p
    m = re.search(r"(\d[\d.]*)-\d{4}", stem_hint)
    if m:
        hits = [p for p in pdf_dir.glob("*.pdf") if m.group(0) in p.name]
        if hits:
            return hits[0]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Cover ICS/CCS HD backfill")
    ap.add_argument("--parsed-dir", required=True)
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--only", default="")
    ap.add_argument("--list-file", default="")
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    parsed = Path(args.parsed_dir)
    pdf_dir = Path(args.pdf_dir)
    if not parsed.is_dir():
        print(f"[err] parsed-dir missing: {parsed}", file=sys.stderr)
        return 2

    from skills.parse_standard.cover_header_recover import (
        needs_cover_ics_recover,
        patch_intermediate_and_ocr_md,
        recover_cover_ics_ccs,
    )
    from skills.parse_standard.paddle_engine import make_engine

    only_names: set[str] = set()
    if args.list_file:
        only_names = {
            ln.strip()
            for ln in Path(args.list_file).read_text(encoding="utf-8").splitlines()
            if ln.strip()
        }

    candidates: list[Path] = []
    for d in sorted(p for p in parsed.iterdir() if p.is_dir()):
        if args.only and args.only not in d.name:
            continue
        if only_names and d.name not in only_names:
            continue
        if not (d / "ocr_text.md").exists() and not (d / "intermediate.json").exists():
            continue
        ics, ccs = _current_ics_ccs(d)
        if needs_cover_ics_recover(ics=ics, ccs=ccs):
            candidates.append(d)
        if args.limit and len(candidates) >= args.limit:
            break

    print(f"[backfill-ics-ccs] candidates={len(candidates)} parsed={parsed}", flush=True)
    if not candidates:
        return 0

    print("[backfill-ics-ccs] loading PaddleOCR...", flush=True)
    engine = make_engine()

    rows = []
    ok = partial = fail = skip = 0
    for i, out_dir in enumerate(candidates, 1):
        pdf = _find_pdf(pdf_dir, out_dir.name)
        if not pdf:
            skip += 1
            rows.append(
                {"doc": out_dir.name, "status": "skip_no_pdf", "ics": "", "ccs": ""}
            )
            print(f"[{i}/{len(candidates)}] skip no pdf: {out_dir.name}", flush=True)
            continue

        before_ics, before_ccs = _current_ics_ccs(out_dir)
        page1 = _load_page1(out_dir)
        res_by_page = {1: page1}
        pages_dir = out_dir / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)

        print(f"[{i}/{len(candidates)}] {out_dir.name}", flush=True)
        try:
            info = recover_cover_ics_ccs(
                engine,
                str(pdf),
                str(out_dir),
                str(pages_dir),
                res_by_page,
                dpi=args.dpi,
            )
            ics = info.get("ics") or before_ics
            ccs = info.get("ccs") or before_ccs
            if info.get("improved"):
                patch_intermediate_and_ocr_md(str(out_dir), ics=ics, ccs=ccs)
            after_ics, after_ccs = _current_ics_ccs(out_dir)
            if not after_ics:
                after_ics = ics
            if not after_ccs:
                after_ccs = ccs

            need_ics = not before_ics
            need_ccs = not before_ccs
            got_ics = bool(after_ics)
            got_ccs = bool(after_ccs)
            ics_ok = (not need_ics) or got_ics
            ccs_ok = (not need_ccs) or got_ccs
            if ics_ok and ccs_ok and (got_ics or got_ccs):
                ok += 1
                status = "ok"
            elif (got_ics and need_ics) or (got_ccs and need_ccs):
                partial += 1
                status = "partial"
            else:
                fail += 1
                status = "fail"
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": status,
                    "ics": after_ics,
                    "ccs": after_ccs,
                    "need_ics": need_ics,
                    "need_ccs": need_ccs,
                    "pdf": str(pdf),
                }
            )
        except Exception as e:
            fail += 1
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": f"error:{e}",
                    "ics": "",
                    "ccs": "",
                    "pdf": str(pdf),
                }
            )
            print(f"  [err] {e}", flush=True)

    report = Path(args.report) if args.report else (
        parsed.parent
        / f"cover_ics_backfill_{parsed.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    with report.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["doc", "status", "ics", "ccs", "need_ics", "need_ccs", "pdf"],
            extrasaction="ignore",
        )
        w.writeheader()
        w.writerows(rows)

    print(
        f"[backfill-ics-ccs] done ok={ok} partial={partial} fail={fail} skip={skip} report={report}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
