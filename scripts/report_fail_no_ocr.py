# -*- coding: utf-8 -*-
"""列出失败目录中无 ocr_text.md 的条目及可能原因。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.batch_run import list_pdfs, make_doc_id, load_checkpoint  # noqa: E402


def _pdf_size_ok(pdf: Path) -> tuple[bool, int]:
    if not pdf.is_file():
        return False, 0
    return True, pdf.stat().st_size


def report_fail_no_ocr(
    fail_dir: Path,
    pdf_dir: Path,
    ck_path: Path | None,
) -> list[dict]:
    pdfs_by_stem = {p.stem: p for p in list_pdfs(pdf_dir, recursive=False)}
    items = {}
    if ck_path and ck_path.is_file():
        items = (load_checkpoint(ck_path).get("items") or {})

    rows: list[dict] = []
    for d in sorted(fail_dir.iterdir()):
        if not d.is_dir():
            continue
        ocr = d / "ocr_text.md"
        if ocr.is_file():
            continue

        pdf = pdfs_by_stem.get(d.name)
        pdf_exists, pdf_size = _pdf_size_ok(pdf) if pdf else (False, 0)
        doc_id = make_doc_id(pdf) if pdf else ""
        ck = items.get(doc_id, {}) if doc_id else {}
        msg = ck.get("message") or ""
        status = ck.get("status") or ""

        files = sorted(f.name for f in d.iterdir() if f.is_file()) if d.is_dir() else []
        if not pdf_exists:
            reason = "pdf_missing"
        elif pdf_size < 1024:
            reason = "pdf_too_small"
        elif "pipeline_error" in msg:
            reason = "pipeline_error"
        elif status == "running":
            reason = "batch_still_running"
        elif not files:
            reason = "empty_deliver_dir"
        elif any(f.endswith(".json") for f in files):
            reason = "partial_output_no_ocr"
        else:
            reason = "unknown"

        rows.append({
            "folder": d.name,
            "doc_id": doc_id,
            "pdf_path": str(pdf) if pdf else "",
            "pdf_exists": pdf_exists,
            "pdf_size_kb": round(pdf_size / 1024, 1),
            "checkpoint_status": status,
            "checkpoint_message": msg[:200],
            "deliver_files": ", ".join(files[:8]),
            "likely_reason": reason,
        })
    return rows


def main() -> int:
    p = argparse.ArgumentParser(description="失败目录无 OCR 条目清单")
    p.add_argument(
        "--fail-dir",
        type=Path,
        default=Path("/mnt/tra_bk/已解析行标文件/失败数据_part_003"),
    )
    p.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("/mnt/tra_bk/行标文件/需解析行标_part003"),
    )
    p.add_argument(
        "--checkpoint",
        type=Path,
        default=Path("output/_batch_state/part003_full_w4.json"),
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path("output/失败无OCR清单.json"),
    )
    args = p.parse_args()
    ck = args.checkpoint if args.checkpoint.is_absolute() else ROOT / args.checkpoint
    out = args.out if args.out.is_absolute() else ROOT / args.out

    rows = report_fail_no_ocr(args.fail_dir, args.pdf_dir, ck)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "count": len(rows),
        "items": rows,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    from collections import Counter
    reasons = Counter(r["likely_reason"] for r in rows)
    print(f"no_ocr count: {len(rows)}")
    print("by reason:")
    for k, v in reasons.most_common():
        print(f"  {k}: {v}")
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
