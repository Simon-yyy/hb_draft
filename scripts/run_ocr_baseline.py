# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent

from scripts.quality_cases import iter_cases, resolve_case_path


def load_intermediate(out_dir: Path) -> dict:
    path = out_dir / "intermediate.json"
    if not path.exists():
        raise FileNotFoundError(f"missing intermediate.json: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def find_table(tables: list[dict], expectation: dict) -> dict | None:
    needle = expectation.get("title_contains", "")
    if needle:
        # 非空 needle：必须精确匹配标题，不回退到第一张表（与回归脚本一致）
        for table in tables:
            if needle in (table.get("title") or ""):
                return table
        return None
    # 空 needle：宽松匹配，取第一张表（丝绸内裤等用例的设计）
    if tables:
        return tables[0]
    return None


def rows_contain(rows: list[list[str]], expected_row: list[str]) -> bool:
    expected = [str(cell).strip() for cell in expected_row]
    for row in rows:
        current = [str(cell).strip() for cell in row[: len(expected)]]
        if current == expected:
            return True
    return False


def evaluate_table(table: dict | None, expectation: dict) -> dict:
    if table is None:
        return {"case_id": expectation["case_id"], "status": "missing", "key_cells_ok": False, "messages": ["table not found"]}
    quality = table.get("quality") or {}
    from contracts.intermediate import Table
    tbl = Table.model_validate(table)
    rows = table.get("rows") or []
    messages = []
    key_cells_ok = True
    expected_status = expectation.get("expected_status")
    if expected_status and quality.get("status") != expected_status:
        key_cells_ok = False
        messages.append(f"status {quality.get('status')} != {expected_status}")
    for flag in expectation.get("required_flags", []):
        if flag not in (quality.get("flags") or []):
            key_cells_ok = False
            messages.append(f"missing required flag {flag}")
    for flag in expectation.get("forbidden_flags", []):
        if flag in (quality.get("flags") or []):
            key_cells_ok = False
            messages.append(f"forbidden flag present {flag}")
    for expected_row in expectation.get("expected_rows", []):
        if not rows_contain(rows, expected_row):
            key_cells_ok = False
            messages.append(f"missing row {expected_row}")
    min_rows = expectation.get("min_rows")
    if min_rows is not None and len(rows) < min_rows:
        key_cells_ok = False
        messages.append(f"row count {len(rows)} < {min_rows}")
    return {
        "case_id": expectation["case_id"],
        "table_id": table.get("id"),
        "page": table.get("page"),
        "title": table.get("title", ""),
        "status": quality.get("status"),
        "score": quality.get("score"),
        "flags": quality.get("flags", []),
        "key_cells_ok": key_cells_ok,
        "messages": messages,
        "fallback_attempts": (tbl.fallback.attempts if tbl.fallback else []),
        "fallback_selected": (tbl.fallback.selected if tbl.fallback else None),
        "crop_image": (tbl.fallback.crop_image if tbl.fallback else ""),
    }


def page_artifacts_ok(intermediate: dict) -> bool:
    pages = intermediate.get("pages") or []
    if not pages:
        return False
    for page in pages:
        for key in ("raw_image", "clean_image", "ocr_input_image"):
            if not page.get(key):
                return False
    return True


def evaluate_case(case: dict) -> tuple[dict, int]:
    out_dir = resolve_case_path(case, "out_dir")
    errors = 0
    try:
        inter = load_intermediate(out_dir)
    except Exception as exc:
        return {
            "doc_id": case["doc_id"],
            "source_file": case["source_pdf"],
            "out_dir": case["out_dir"],
            "conclusion": "missing_artifact",
            "errors": [str(exc)],
            "cases": [],
        }, 1

    profile = inter.get("parse_profile") or {}
    case_results = []
    for expectation in case.get("key_tables", []):
        table = find_table(inter.get("tables") or [], expectation)
        result = evaluate_table(table, expectation)
        if not result["key_cells_ok"]:
            errors += 1
        case_results.append(result)

    fallback_pages = [p.get("page") for p in inter.get("pages", []) if p.get("fallback_attempts")]
    expected_fallback_pages = case.get("expected_fallback_pages")
    if expected_fallback_pages is not None and fallback_pages != expected_fallback_pages:
        errors += 1

    if profile.get("pdf_type") != case.get("expected_pdf_type"):
        errors += 1
    if profile.get("scanned_page_count", 0) != case.get("expected_scanned_pages"):
        errors += 1
    if not page_artifacts_ok(inter):
        errors += 1

    return {
        "doc_id": case["doc_id"],
        "source_file": case["source_pdf"],
        "out_dir": case["out_dir"],
        "profile": profile,
        "fallback_pages": fallback_pages,
        "page_artifacts_ok": page_artifacts_ok(inter),
        "expected_conclusion": case["baseline_conclusion"],
        "conclusion": case["baseline_conclusion"] if errors == 0 else "baseline_assertion_failed",
        "cases": case_results,
    }, errors


def write_artifacts(out_dir: Path, baseline: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ocr_baseline.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        f"# OCR Baseline: {baseline['doc_id']}",
        "",
        f"- conclusion: `{baseline['conclusion']}`",
        f"- expected_conclusion: `{baseline.get('expected_conclusion', '')}`",
        f"- page_artifacts_ok: `{baseline.get('page_artifacts_ok')}`",
        f"- fallback_pages: `{baseline.get('fallback_pages', [])}`",
        "",
        "| case | status | score | key_cells_ok | flags | messages |",
        "|------|--------|-------|--------------|-------|----------|",
    ]
    for item in baseline.get("cases", []):
        lines.append(
            f"| {item['case_id']} | {item.get('status')} | {item.get('score')} | "
            f"{item.get('key_cells_ok')} | {','.join(item.get('flags') or [])} | {'; '.join(item.get('messages') or [])} |"
        )
    (out_dir / "ocr_baseline.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect OCR capability baseline for problem samples")
    parser.add_argument("--inspect", action="store_true", help="Inspect existing output artifacts")
    parser.add_argument("--doc-id", default="", help="Run only one configured doc_id")
    args = parser.parse_args()
    if not args.inspect:
        print("[error] first implementation supports --inspect only")
        return 2
    total_errors = 0
    for case in iter_cases():
        if args.doc_id and case["doc_id"] != args.doc_id:
            continue
        baseline, errors = evaluate_case(case)
        total_errors += errors
        out_dir = resolve_case_path(case, "out_dir")
        write_artifacts(out_dir, baseline)
        print(f"{case['doc_id']}: {baseline['conclusion']} errors={errors}")
    return 1 if total_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
