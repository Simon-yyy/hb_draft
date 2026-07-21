# -*- coding: utf-8 -*-
"""将失败/需复核项加入 batch checkpoint 重跑队列，并清理工作区 OCR 缓存。"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.batch_run import (  # noqa: E402
    load_checkpoint,
    make_doc_id,
    save_checkpoint,
    list_pdfs,
)
from scripts.export_std_catalog import _std_code_key  # noqa: E402


def _clear_work_cache(out_dir: Path) -> None:
    if not out_dir.is_dir():
        return
    pages = out_dir / "pages"
    if pages.is_dir():
        shutil.rmtree(pages, ignore_errors=True)
    for name in (
        "intermediate.json",
        "ocr_text.md",
        "compliance_report.json",
        "体检报告.md",
        "indicators.json",
        "extracted.md",
    ):
        p = out_dir / name
        if p.is_file():
            p.unlink(missing_ok=True)


def _pdf_by_std_code(pdfs: list[Path], std_code: str) -> Path | None:
    key = _std_code_key(std_code or "")
    if not key:
        return None
    for pdf in pdfs:
        stem_key = _std_code_key(pdf.stem.replace(" ", "_"))
        if stem_key == key or key in stem_key:
            return pdf
    return None


def collect_retry_doc_ids(
    *,
    input_dir: Path,
    ck_path: Path,
    fail_dir: Path | None,
    xlsx_path: Path | None,
    include_review: bool,
) -> tuple[set[str], dict[str, str]]:
    """返回 (doc_ids, doc_id -> reason)。"""
    pdfs = list_pdfs(input_dir, recursive=False)
    pdf_by_id = {make_doc_id(p): p for p in pdfs}
    reasons: dict[str, str] = {}

    state = load_checkpoint(ck_path)
    items = state.get("items") or {}
    for doc_id, item in items.items():
        st = item.get("status") or ""
        if st in ("fail", "field_fail", "error"):
            reasons[doc_id] = f"checkpoint:{st}"

    if fail_dir and fail_dir.is_dir():
        for d in fail_dir.iterdir():
            if not d.is_dir():
                continue
            for pdf in pdfs:
                if pdf.stem == d.name:
                    did = make_doc_id(pdf)
                    reasons.setdefault(did, "fail_dir")
                    break

    if include_review and xlsx_path and xlsx_path.is_file():
        try:
            import pandas as pd

            df = pd.read_excel(xlsx_path)
            flag_col = next(
                (c for c in ("需人工复核", "起草单位需复核", "need_review") if c in df.columns),
                None,
            )
            code_col = "标准号" if "标准号" in df.columns else "std_code"
            if flag_col and code_col in df.columns:
                flagged = df[df[flag_col].astype(str).str.strip() == "是"]
                for _, row in flagged.iterrows():
                    pdf = _pdf_by_std_code(pdfs, str(row.get(code_col) or ""))
                    if pdf is None:
                        continue
                    did = make_doc_id(pdf)
                    reasons.setdefault(did, "drafter_review")
        except Exception as e:
            print(f"[warn] 读取 xlsx 复核标记失败: {e}", flush=True)

    # 仅保留 input 中存在的 pdf
    out: dict[str, str] = {}
    for did, why in reasons.items():
        if did in pdf_by_id:
            out[did] = why
    return set(out), out


def main() -> int:
    ap = argparse.ArgumentParser(description="将失败/需复核项加入 checkpoint 重跑队列")
    ap.add_argument("input_dir", help="PDF 输入目录")
    ap.add_argument("--checkpoint", required=True, help="checkpoint json 路径")
    ap.add_argument("--fail-dir", default="", help="失败交付目录")
    ap.add_argument("--xlsx", default="", help="入库清单 xlsx（读取起草单位需复核）")
    ap.add_argument("--work-root", default="", help="工作区根目录，默认 行标解析工作区/_work/...")
    ap.add_argument("--no-review", action="store_true", help="不纳入 xlsx 需复核项")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    input_dir = Path(args.input_dir)
    ck_path = Path(args.checkpoint)
    fail_dir = Path(args.fail_dir) if args.fail_dir else None
    xlsx_path = Path(args.xlsx) if args.xlsx else ROOT / "output" / "标准入库清单.xlsx"

    part_name = "已解析part_003"
    m = re.search(r"part(\d+)", input_dir.name, re.I)
    if m:
        part_name = f"已解析part_{m.group(1)}"
    work_root = (
        Path(args.work_root)
        if args.work_root
        else input_dir.parent.parent / "行标解析工作区" / "_work" / part_name
    )

    doc_ids, reasons = collect_retry_doc_ids(
        input_dir=input_dir,
        ck_path=ck_path,
        fail_dir=fail_dir,
        xlsx_path=xlsx_path,
        include_review=not args.no_review,
    )
    if not doc_ids:
        print("[queue] 无待重跑项")
        return 0

    state = load_checkpoint(ck_path)
    items = state.setdefault("items", {})
    pdfs = {make_doc_id(p): p for p in list_pdfs(input_dir, recursive=False)}
    now = datetime.now().isoformat(timespec="seconds")
    cleared = 0

    for doc_id in sorted(doc_ids):
        pdf = pdfs[doc_id]
        out_dir = work_root / doc_id
        why = reasons.get(doc_id, "retry")
        prev = items.get(doc_id) or {}
        items[doc_id] = {
            **prev,
            "pdf": str(pdf),
            "status": "field_fail",
            "updated_at": now,
            "returncode": 1,
            "message": f"queued_retry:{why}",
            "out_dir": str(out_dir),
            "missing_fields": prev.get("missing_fields") or [],
        }
        if not args.dry_run:
            _clear_work_cache(out_dir)
            cleared += 1

    if not args.dry_run:
        save_checkpoint(ck_path, state)

    print(f"[queue] 已加入重跑队列: {len(doc_ids)} 条（清理工作缓存 {cleared} 条）")
    by_why: dict[str, int] = {}
    for w in reasons.values():
        by_why[w] = by_why.get(w, 0) + 1
    for w, n in sorted(by_why.items(), key=lambda x: -x[1]):
        print(f"  - {w}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
