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


def _normalize_cell(s: str) -> str:
    s = str(s).strip()
    s = s.replace("（", "(").replace("）", ")").replace(" ", "")
    s = s.replace("₂", "2").replace("₅", "5")
    return s


def rows_contain(rows: list[list[str]], expected_row: list[str]) -> bool:
    expected = [_normalize_cell(cell) for cell in expected_row]
    for row in rows:
        current = [_normalize_cell(cell) for cell in row[: len(expected)]]
        if current == expected:
            return True
        if len(current) == len(expected) and all(e in c or c in e for e, c in zip(expected, current)):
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


def evaluate_formula(formulas: list[dict], expectation: dict) -> dict:
    f_num = expectation.get("formula_num")
    expected_page = expectation.get("page")
    matching = [f for f in formulas if (f.get("formula_num") or "").strip() == f_num]
    messages = []
    ok = True
    if not matching:
        ok = False
        messages.append(f"missing formula ({f_num})")
        return {"formula_num": f_num, "ok": False, "messages": messages, "page": None, "expression": ""}
    elif len(matching) > 1:
        ok = False
        messages.append(f"multiple outputs ({len(matching)}) claiming formula ({f_num})")

    f_obj = matching[0]
    if expected_page and f_obj.get("page") != expected_page:
        ok = False
        messages.append(f"page mismatch: actual p{f_obj.get('page')} != expected p{expected_page}")

    expr = f_obj.get("expression") or f_obj.get("text") or ""
    ascii_expr = f_obj.get("expression_ascii") or ""
    combined_expr = f"{expr} {ascii_expr} {f_obj.get('latex_raw') or ''}"
    clean_expr = combined_expr.replace("{", "").replace("}", "")

    for token in expectation.get("must_contain", []):
        clean_tok = token.replace("{", "").replace("}", "")
        if token not in expr and token not in combined_expr and clean_tok not in clean_expr:
            ok = False
            messages.append(f"expression missing token '{token}'")

    return {
        "formula_num": f_num,
        "page": f_obj.get("page"),
        "expression": expr,
        "ok": ok,
        "messages": messages,
    }


def page_artifacts_ok(intermediate: dict, out_dir: Path) -> bool:
    pages = intermediate.get("pages") or []
    if not pages:
        return False
    for page in pages:
        for key in ("raw_image", "clean_image", "ocr_input_image"):
            path = page.get(key)
            if not isinstance(path, str) or not path:
                return False
            artifact = out_dir / path
            if not artifact.is_file() or artifact.stat().st_size == 0:
                return False
    return True


def evaluate_case(case: dict, *, out_dir: Path | None = None) -> tuple[dict, int]:
    out_dir = Path(out_dir) if out_dir is not None else resolve_case_path(case, "out_dir")
    errors = 0
    try:
        inter = load_intermediate(out_dir)
    except Exception as exc:
        return {
            "doc_id": case["doc_id"],
            "source_file": case["source_pdf"],
            "out_dir": str(out_dir),
            "conclusion": "missing_artifact",
            "errors": [str(exc)],
            "cases": [],
            "formulas": [],
        }, 1

    profile = inter.get("parse_profile") or {}
    case_results = []
    for expectation in case.get("key_tables", []):
        table = find_table(inter.get("tables") or [], expectation)
        result = evaluate_table(table, expectation)
        if not result["key_cells_ok"]:
            errors += 1
        case_results.append(result)

    formula_results = []
    for f_exp in case.get("key_formulas", []):
        f_res = evaluate_formula(inter.get("formulas") or [], f_exp)
        if not f_res["ok"]:
            errors += 1
        formula_results.append(f_res)

    document_errors = []
    source_pdf = resolve_case_path(case, "source_pdf")
    if not source_pdf.is_file() or source_pdf.stat().st_size == 0:
        document_errors.append("source PDF missing or empty")
    fallback_pages = [p.get("page") for p in inter.get("pages", []) if p.get("fallback_attempts")]
    expected_fallback_pages = case.get("expected_fallback_pages")
    if expected_fallback_pages is not None and fallback_pages != expected_fallback_pages:
        document_errors.append(f"fallback pages {fallback_pages} != {expected_fallback_pages}")

    if profile.get("pdf_type") != case.get("expected_pdf_type"):
        document_errors.append(f"PDF type {profile.get('pdf_type')} != {case.get('expected_pdf_type')}")
    if profile.get("scanned_page_count", 0) != case.get("expected_scanned_pages"):
        document_errors.append("scanned page count does not match expectation")
    artifacts_ok = page_artifacts_ok(inter, out_dir)
    if not artifacts_ok:
        document_errors.append("page image evidence missing or empty")
    errors += len(document_errors)

    # Acceptance scope & manifest check
    acceptance_scope = {}
    if case.get("acceptance_dir"):
        acc_dir = resolve_case_path(case, "acceptance_dir")
        mf_path = acc_dir / "manifest.json"
        if mf_path.is_file():
            try:
                acc_manifest = json.loads(mf_path.read_text(encoding="utf-8"))
                acceptance_scope = acc_manifest.get("scopes", {})
            except Exception:
                pass

    return {
        "doc_id": case["doc_id"],
        "source_file": case["source_pdf"],
        "out_dir": str(out_dir),
        "profile": profile,
        "fallback_pages": fallback_pages,
        "page_artifacts_ok": artifacts_ok,
        "errors": document_errors,
        "expected_conclusion": case["baseline_conclusion"],
        "conclusion": case["baseline_conclusion"] if errors == 0 else "baseline_assertion_failed",
        "cases": case_results,
        "formulas": formula_results,
        "acceptance_scope": acceptance_scope,
    }, errors


def write_artifacts(out_dir: Path, baseline: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ocr_baseline.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        f"# OCR Baseline: {baseline['doc_id']}",
        "",
        f"- evidence_kind: `{baseline.get('evidence_kind', 'current_run')}`",
        f"- input_dir: `{baseline['out_dir']}`",
        f"- source_file: `{baseline['source_file']}`",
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
    if baseline.get("formulas"):
        lines.extend([
            "",
            "## 关键公式核对",
            "",
            "| formula_num | page | ok | messages | expression |",
            "|-------------|------|----|----------|------------|",
        ])
        for f in baseline["formulas"]:
            lines.append(
                f"| {f['formula_num']} | {f.get('page')} | {f['ok']} | {'; '.join(f.get('messages') or [])} | `{f.get('expression', '')}` |"
            )
    if baseline.get("acceptance_scope"):
        lines.extend([
            "",
            "## 验收范围与核对任务状态",
            "",
            f"- 关键项范围: `{json.dumps(baseline['acceptance_scope'].get('key_elements', {}), ensure_ascii=False)}`",
            f"- 全文核对状态: `{json.dumps(baseline['acceptance_scope'].get('full_text_inventory', {}), ensure_ascii=False)}`",
        ])
    if baseline.get("errors"):
        lines.extend(["", "## 证据检查问题", ""])
        lines.extend(f"- {error}" for error in baseline["errors"])
    (out_dir / "ocr_baseline.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Inspect OCR capability baseline for problem samples")
    parser.add_argument("--inspect", action="store_true", help="Inspect existing output artifacts")
    parser.add_argument("--doc-id", default="", help="Run only one configured doc_id")
    parser.add_argument("--historical", action="store_true", help="检查导入的历史结果；报告写入 .archive/ocr_baseline/reports，不修改样本")
    args = parser.parse_args(argv)
    if not args.inspect:
        print("[error] first implementation supports --inspect only")
        return 2
    cases = [case for case in iter_cases() if not args.doc_id or case["doc_id"] == args.doc_id]
    if args.historical:
        cases = [c for c in cases if c.get("baseline_dir")]
    if not cases:
        print(f"[error] unknown doc_id: {args.doc_id}")
        return 2
    total_errors = 0
    for case in cases:
        input_dir = resolve_case_path(case, "baseline_dir" if args.historical else "out_dir")
        baseline, errors = evaluate_case(case, out_dir=input_dir)
        baseline["evidence_kind"] = "historical" if args.historical else "current_run"
        total_errors += errors
        report_dir = input_dir
        if args.historical:
            report_dir = ROOT / ".archive" / "ocr_baseline" / "reports" / case["doc_id"]
        write_artifacts(report_dir, baseline)
        print(f"{case['doc_id']}: {baseline['conclusion']} errors={errors}")
    return 1 if total_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
