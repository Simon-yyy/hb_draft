# OCR Baseline Regression Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a reliable evidence chain that first measures whether local OCR can handle the problem samples, then hardens regression checks, then improves automatic fallback for low-quality tables.

**Architecture:** Add a small quality fixture layer that names the problem samples, expected tables, expected key cells, and output directories. Build one OCR baseline CLI that uses those fixtures to inspect or rerun evidence, one regression CLI that turns the same fixtures into blocking assertions, and then wire crop/vision fallback results back through the existing `table_repair` quality gate.

**Tech Stack:** Python 3.11, PaddleOCR through existing `skills/parse_standard`, PyMuPDF through existing `scripts/pdf_render.py`, JSON/Markdown artifacts, PowerShell validation on Windows.

---

## Repository Note

`ZCodeProject` currently is not a git repository: `git status` from this directory returns `fatal: not a git repository`. Do not invent commit evidence. Each task ends with a verification checkpoint. If a repository is initialized later, commit after each task using the changed file list from the checkpoint.

## File Structure

- Create `scripts/quality_cases.py`: one authoritative registry for problem PDFs, expected output ids, key table expectations, and OCR baseline conclusions.
- Create `scripts/run_quality_unit_tests.py`: lightweight deterministic unit tests for fixture resolution, table quality gates, and indicator extraction gates.
- Create `scripts/run_ocr_baseline.py`: generates `ocr_baseline.json` and `ocr_baseline.md` per output directory using the fixture registry and existing `intermediate.json` evidence.
- Modify `scripts/run_parse_quality_regression.py`: replace fuzzy output matching with fixture-aware matching, add UTF-8-safe output, assertions, exit codes, and synthetic tests.
- Modify `skills/parse_standard/parse.py`: make table fallback select between crop rerun evidence and vision fallback, then re-score through `table_repair.process_table()`.
- Modify `skills/parse_standard/vision_fallback.py`: validate vision JSON shape before use and expose a normalization helper.
- Modify `scripts/run_all.py`: include OCR baseline summary and fallback evidence in the report.

## Validation Commands

Use explicit Python when PaddleOCR is required:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\AppData\Local\Programs\Python\Python311\python.exe' scripts\run_ocr_baseline.py --inspect
```

Use bundled Python for deterministic JSON-only checks:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

---

### Task 1: Add Problem Sample Fixture Registry

**Files:**
- Create: `scripts/quality_cases.py`
- Create: `scripts/run_quality_unit_tests.py`

- [ ] **Step 1: Write the failing fixture import test**

Create `scripts/run_quality_unit_tests.py` with this initial content:

```python
# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def test_quality_cases_importable():
    from quality_cases import CASES, case_by_output_id

    assert_true("验证_GBT20994" in CASES, "缺少 GBT20994 fixture")
    assert_true(case_by_output_id("验证_GBT20994")["doc_id"] == "验证_GBT20994", "doc_id 查询失败")


def main():
    test_quality_cases_importable()
    print("quality unit tests: PASS")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: FAIL with `ModuleNotFoundError: No module named 'quality_cases'`.

- [ ] **Step 3: Create fixture registry**

Create `scripts/quality_cases.py`:

```python
# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


CASES = {
    "验证_GBT20994": {
        "doc_id": "验证_GBT20994",
        "source_pdf": "问题总结/测试/GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf",
        "out_dir": "output/验证_GBT20994",
        "expected_pdf_type": "scanned",
        "expected_scanned_pages": 25,
        "key_tables": [
            {
                "case_id": "GBT20994_table2",
                "title_contains": "表2",
                "expected_status": "pass",
                "expected_rows": [["A", "40"], ["B", "45"], ["C", "50"], ["D", "55"]],
            },
            {
                "case_id": "GBT20994_table3",
                "title_contains": "表3",
                "expected_status": "pass",
                "forbidden_flags": ["possible_row_shift"],
                "expected_rows": [["M16", "30", "15"], ["M20", "52", "26"]],
            },
            {
                "case_id": "GBT20994_table4",
                "title_contains": "表4",
                "expected_status": "pass",
                "min_rows": 5,
            },
        ],
        "baseline_conclusion": "ocr_ok",
    },
    "验证_GBT15843": {
        "doc_id": "验证_GBT15843",
        "source_pdf": "问题总结/测试/（高清版）GB∕T 15843.2-2024 网络安全技术\u3000实体鉴别\u3000第2部分：采用鉴别式加密的机制.pdf",
        "out_dir": "output/验证_GBT15843",
        "expected_pdf_type": "scanned",
        "expected_scanned_pages": 20,
        "expected_fallback_pages": [2, 6, 18, 19],
        "key_tables": [
            {
                "case_id": "GBT15843_tableD1",
                "title_contains": "表",
                "expected_status": "pass",
                "min_rows": 1,
            }
        ],
        "baseline_conclusion": "ocr_borderline",
    },
    "验证_丝绸内裤": {
        "doc_id": "验证_丝绸内裤",
        "source_pdf": "问题总结/测试/丝绸内裤-unlocked.pdf",
        "out_dir": "output/验证_丝绸内裤",
        "expected_pdf_type": "born_digital",
        "expected_scanned_pages": 0,
        "key_tables": [
            {
                "case_id": "silk_underwear_table1",
                "title_contains": "",
                "expected_status": "warn",
                "required_flags": ["ocr_text_anomaly"],
            }
        ],
        "baseline_conclusion": "ocr_not_enough",
    },
    "验证_连衣裙": {
        "doc_id": "验证_连衣裙",
        "source_pdf": "问题总结/测试/连衣裙-unlocked.pdf",
        "out_dir": "output/验证_连衣裙",
        "expected_pdf_type": "born_digital",
        "expected_scanned_pages": 0,
        "key_tables": [
            {
                "case_id": "dress_table1",
                "title_contains": "表1",
                "expected_status": "pass",
                "min_rows": 1,
            }
        ],
        "baseline_conclusion": "ocr_ok",
    },
}


def case_by_output_id(doc_id: str) -> dict:
    return CASES[doc_id]


def iter_cases():
    return CASES.values()


def resolve_case_path(case: dict, key: str) -> Path:
    return ROOT / case[key]
```

- [ ] **Step 4: Run fixture test to verify it passes**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: `quality unit tests: PASS`.

- [ ] **Step 5: Verification checkpoint**

Run:

```powershell
Get-Item scripts\quality_cases.py, scripts\run_quality_unit_tests.py | Select-Object FullName,Length
```

Expected: both files exist and have non-zero length.

---

### Task 2: Add Deterministic Quality Gate Unit Tests

**Files:**
- Modify: `scripts/run_quality_unit_tests.py`

- [ ] **Step 1: Add failing tests for table and extraction gates**

Replace `scripts/run_quality_unit_tests.py` with:

```python
# -*- coding: utf-8 -*-
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def assert_equal(actual, expected, message):
    if actual != expected:
        raise AssertionError(f"{message}: actual={actual!r} expected={expected!r}")


def test_quality_cases_importable():
    from quality_cases import CASES, case_by_output_id

    assert_true("验证_GBT20994" in CASES, "缺少 GBT20994 fixture")
    assert_equal(case_by_output_id("验证_GBT20994")["doc_id"], "验证_GBT20994", "doc_id 查询失败")


def test_row_shift_is_detected_and_skipped():
    from skills.parse_standard.table_repair import process_table
    from skills.extract_indicators.extract import extract_from_tables

    table = {
        "id": "synthetic_shift",
        "header": ["接线头螺纹", "最大值", "最小值"],
        "rows": [["M16 M20", "30 52", "15 26"]],
        "structure": {"cells": [], "repair_applied": []},
    }
    processed = process_table(table)
    quality = processed["quality"]
    assert_true("possible_row_shift" in quality["flags"], "串行表未标记 possible_row_shift")
    extracted = extract_from_tables({"tables": [processed], "sections": []})
    assert_equal(extracted, [], "串行表不得进入指标抽取")


def test_warn_table_extracts_with_quality_status():
    from skills.extract_indicators.extract import extract_from_tables

    table = {
        "id": "synthetic_warn",
        "header": ["项目", "指标"],
        "rows": [["抗拉强度", "≥15 MPa"]],
        "quality": {"status": "warn", "score": 80, "flags": []},
    }
    extracted = extract_from_tables({"tables": [table], "sections": []})
    assert_equal(len(extracted), 1, "warn 表应允许抽取")
    assert_equal(extracted[0].get("source_quality_status"), "warn", "warn 来源状态丢失")


def test_ocr_anomaly_is_detected():
    from skills.parse_standard.table_repair import detect_ocr_anomalies

    rows = [["1", "项目A", "3-4"], ["2", "项目B", "ω"], ["3", "长理", "2"], ["5", "项目D", "4"]]
    flag, evidence = detect_ocr_anomalies(rows, ["序号", "项目", "指标"])
    assert_true(flag, f"OCR 异常未检出 evidence={evidence!r}")


def main():
    test_quality_cases_importable()
    test_row_shift_is_detected_and_skipped()
    test_warn_table_extracts_with_quality_status()
    test_ocr_anomaly_is_detected()
    print("quality unit tests: PASS")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run deterministic gate tests**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: `quality unit tests: PASS`.

- [ ] **Step 3: Verification checkpoint**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: exit code `0`; output includes `quality unit tests: PASS`.

---

### Task 3: Add OCR Baseline Inspector

**Files:**
- Create: `scripts/run_ocr_baseline.py`

- [ ] **Step 1: Write failing command expectation**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_ocr_baseline.py --inspect
```

Expected: FAIL because `scripts/run_ocr_baseline.py` does not exist.

- [ ] **Step 2: Create baseline inspector**

Create `scripts/run_ocr_baseline.py`:

```python
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from quality_cases import iter_cases, resolve_case_path


def load_intermediate(out_dir: Path) -> dict:
    path = out_dir / "intermediate.json"
    if not path.exists():
        raise FileNotFoundError(f"missing intermediate.json: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def find_table(tables: list[dict], expectation: dict) -> dict | None:
    needle = expectation.get("title_contains", "")
    if needle:
        for table in tables:
            if needle in (table.get("title") or ""):
                return table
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
```

- [ ] **Step 3: Run baseline inspector**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_ocr_baseline.py --inspect
```

Expected: exit code `0` if existing artifacts match fixtures. If exit code is `1`, inspect printed case names and update fixtures only when the artifact evidence proves the fixture expectation is wrong.

- [ ] **Step 4: Verify baseline artifacts**

Run:

```powershell
Get-ChildItem output\验证_GBT20994\ocr_baseline.* , output\验证_丝绸内裤\ocr_baseline.* | Select-Object FullName,Length
```

Expected: four files exist with non-zero length.

---

### Task 4: Harden Regression Script Around Fixtures and Exit Codes

**Files:**
- Modify: `scripts/run_parse_quality_regression.py`

- [ ] **Step 1: Run current regression to capture failure mode**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_parse_quality_regression.py '问题总结\测试' --inspect
```

Expected before this task: the command may report missing GBT outputs because it resolves by PDF stem instead of configured doc_id.

- [ ] **Step 2: Add fixture-aware output resolution**

Modify `scripts/run_parse_quality_regression.py`:

```python
from quality_cases import CASES


def _case_for_pdf(pdf_path):
    pdf_name = os.path.basename(pdf_path)
    for case in CASES.values():
        if os.path.basename(case["source_pdf"]) == pdf_name:
            return case
    return None


def _resolve_out_dir(out_root, name, pdf_path=None):
    case = _case_for_pdf(pdf_path) if pdf_path else None
    if case:
        configured = os.path.join(ROOT, case["out_dir"])
        if os.path.isdir(configured):
            return configured
    direct = os.path.join(out_root, name)
    if os.path.isdir(direct):
        return direct
    stem = name
    for suf in ("-unlocked", "_unlocked"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    if os.path.isdir(out_root):
        for d in os.listdir(out_root):
            full = os.path.join(out_root, d)
            if os.path.isdir(full) and (d == name or d.endswith(name) or d.endswith(stem) or d == stem):
                return full
    return direct
```

Update the call site:

```python
out_dir = _resolve_out_dir(args.out_root, name, pdf)
```

- [ ] **Step 3: Add blocking assertions**

Add these helpers:

```python
def _rows_contain(rows, expected):
    target = [str(x).strip() for x in expected]
    for row in rows:
        if [str(x).strip() for x in row[: len(target)]] == target:
            return True
    return False


def assert_case_requirements(case, result):
    failures = []
    inter_path = os.path.join(result["out_dir"], "intermediate.json")
    if not os.path.exists(inter_path):
        return [f"{case['doc_id']}: missing intermediate.json"]
    data = json.load(open(inter_path, encoding="utf-8"))
    profile = data.get("parse_profile") or {}
    if profile.get("pdf_type") != case.get("expected_pdf_type"):
        failures.append(f"{case['doc_id']}: pdf_type {profile.get('pdf_type')} != {case.get('expected_pdf_type')}")
    if profile.get("scanned_page_count", 0) != case.get("expected_scanned_pages"):
        failures.append(f"{case['doc_id']}: scanned_page_count mismatch")
    tables = data.get("tables") or []
    for expected_table in case.get("key_tables", []):
        needle = expected_table.get("title_contains", "")
        table = next((t for t in tables if not needle or needle in (t.get("title") or "")), None)
        if table is None:
            failures.append(f"{case['doc_id']} {expected_table['case_id']}: table not found")
            continue
        quality = table.get("quality") or {}
        if expected_table.get("expected_status") and quality.get("status") != expected_table["expected_status"]:
            failures.append(f"{case['doc_id']} {expected_table['case_id']}: status {quality.get('status')}")
        for flag in expected_table.get("forbidden_flags", []):
            if flag in (quality.get("flags") or []):
                failures.append(f"{case['doc_id']} {expected_table['case_id']}: forbidden flag {flag}")
        for flag in expected_table.get("required_flags", []):
            if flag not in (quality.get("flags") or []):
                failures.append(f"{case['doc_id']} {expected_table['case_id']}: missing flag {flag}")
        for row in expected_table.get("expected_rows", []):
            if not _rows_contain(table.get("rows") or [], row):
                failures.append(f"{case['doc_id']} {expected_table['case_id']}: missing row {row}")
    expected_fallback = case.get("expected_fallback_pages")
    if expected_fallback is not None:
        actual = [p.get("page") for p in data.get("pages", []) if p.get("fallback_attempts")]
        if actual != expected_fallback:
            failures.append(f"{case['doc_id']}: fallback pages {actual} != {expected_fallback}")
    return failures
```

In `main()`, collect `blocking_failures` and return `sys.exit(1)` when non-empty.

- [ ] **Step 4: Run hardened regression**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_parse_quality_regression.py '问题总结\测试' --inspect
```

Expected: existing `output\验证_GBT20994` and `output\验证_GBT15843` are found. Exit code is `0` when fixture assertions pass.

- [ ] **Step 5: Verification checkpoint**

Run:

```powershell
$LASTEXITCODE
```

Expected after the regression command: `0`.

---

### Task 5: Add OCR Baseline to Regression

**Files:**
- Modify: `scripts/run_parse_quality_regression.py`
- Modify: `scripts/run_ocr_baseline.py`

- [ ] **Step 1: Add baseline import to regression**

In `scripts/run_parse_quality_regression.py`, add:

```python
from run_ocr_baseline import evaluate_case, write_artifacts
```

In `main()`, after `inspect(out_dir)`:

```python
case = _case_for_pdf(pdf)
if case:
    baseline, baseline_errors = evaluate_case(case)
    write_artifacts(Path(baseline["out_dir"]), baseline)
    if baseline_errors:
        blocking_failures.append(f"{case['doc_id']}: OCR baseline failed")
```

- [ ] **Step 2: Run regression and confirm baseline artifacts refresh**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_parse_quality_regression.py '问题总结\测试' --inspect
```

Expected: exit code `0`; each configured case output directory has `ocr_baseline.json`.

- [ ] **Step 3: Verify known OCR boundary is preserved**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import json; p='output/验证_丝绸内裤/ocr_baseline.json'; d=json.load(open(p,encoding='utf-8')); print(d['conclusion'])"
```

Expected: `ocr_not_enough`.

---

### Task 6: Re-score Vision Fallback Output Through Table Repair

**Files:**
- Modify: `skills/parse_standard/vision_fallback.py`
- Modify: `skills/parse_standard/parse.py`
- Test: `scripts/run_quality_unit_tests.py`

- [ ] **Step 1: Add unit test for vision result normalization**

Append to `scripts/run_quality_unit_tests.py`:

```python
def test_vision_result_normalizes_to_table_shape():
    from skills.parse_standard.vision_fallback import normalize_vision_table

    result = normalize_vision_table({
        "header": ["项目", "指标"],
        "rows": [["抗拉强度", "≥15 MPa"]],
        "cells": [{"row": 0, "col": 0, "text": "项目"}],
    })
    assert_equal(result["header"], ["项目", "指标"], "vision header 归一化失败")
    assert_equal(result["rows"], [["抗拉强度", "≥15 MPa"]], "vision rows 归一化失败")
    assert_true(result["structure"]["cells"], "vision cells 丢失")
```

Add the call in `main()`:

```python
test_vision_result_normalizes_to_table_shape()
```

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: FAIL with `ImportError` for `normalize_vision_table`.

- [ ] **Step 2: Add normalizer**

In `skills/parse_standard/vision_fallback.py`, add:

```python
def normalize_vision_table(result: dict) -> dict:
    header = result.get("header") or []
    rows = result.get("rows") or []
    cells = result.get("cells") or []
    if not isinstance(header, list):
        header = []
    if not isinstance(rows, list):
        rows = []
    normalized_rows = []
    for row in rows:
        if isinstance(row, list):
            normalized_rows.append([str(cell).strip() for cell in row])
    normalized_cells = []
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        normalized_cells.append({
            "row": int(cell.get("row", 0)),
            "col": int(cell.get("col", 0)),
            "rowspan": int(cell.get("rowspan", 1)),
            "colspan": int(cell.get("colspan", 1)),
            "text": str(cell.get("text", "")).strip(),
            "bbox": cell.get("bbox"),
            "confidence": cell.get("confidence"),
            "is_header": bool(cell.get("is_header", cell.get("row", 0) == 0)),
        })
    return {
        "header": [str(item).strip() for item in header],
        "rows": normalized_rows,
        "structure": {
            "cells": normalized_cells,
            "row_count": 1 + len(normalized_rows) if header else len(normalized_rows),
            "col_count": max([len(header)] + [len(row) for row in normalized_rows]) if (header or normalized_rows) else 0,
            "source": "vision_table_only",
            "repair_applied": [],
        },
    }
```

Update `fallback_table()`:

```python
result = vision_json(image_path, prompt or PROMPT_VISION_TABLE, model=model, max_tokens=3000)
normalized = normalize_vision_table(result)
normalized["source"] = "vision_table_only"
return normalized
```

- [ ] **Step 3: Re-score fallback result in parse**

In `skills/parse_standard/parse.py`, inside `_run_table_fallback` after `if ok:`, replace the direct `q["status"] = "warn"` logic with:

```python
import table_repair

t["header"] = res_or_reason.get("header", t.get("header", []))
t["rows"] = res_or_reason.get("rows", t.get("rows", []))
t["structure"] = res_or_reason.get("structure", t.get("structure", {}))
t = table_repair.process_table(t)
q = t.get("quality") or {}
if q.get("status") == "pass":
    q.setdefault("evidence", []).append("视觉兜底后通过质量门控")
else:
    q.setdefault("evidence", []).append("视觉兜底后仍需复核")
t["quality"] = q
```

- [ ] **Step 4: Run deterministic tests**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: `quality unit tests: PASS`.

---

### Task 7: Record Crop Evidence for OCR-Anomaly Tables

**Files:**
- Modify: `skills/parse_standard/parse.py`
- Modify: `scripts/run_ocr_baseline.py`

- [ ] **Step 1: Confirm current crop evidence path**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import json; d=json.load(open('output/验证_丝绸内裤/intermediate.json',encoding='utf-8')); print((d['tables'][0].get('fallback') or {}).get('attempts'))"
```

Expected before enabling fallback on a fresh run: output may be empty or may contain prior attempts depending on existing artifacts.

- [ ] **Step 2: Ensure crop path is stored**

In `_run_table_fallback`, after successful `render_page_crop`, set:

```python
fb["crop_image"] = os.path.relpath(crop_png, out_dir).replace("\\", "/")
```

If crop rendering fails, set:

```python
fb["crop_image"] = ""
```

- [ ] **Step 3: Include crop path in baseline output**

In `scripts/run_ocr_baseline.py`, inside `evaluate_table()`, add:

```python
fallback = table.get("fallback") or {}
```

Add fields to the returned dict:

```python
"fallback_attempts": fallback.get("attempts", []),
"fallback_selected": fallback.get("selected"),
"crop_image": fallback.get("crop_image", ""),
```

- [ ] **Step 4: Run a focused fallback smoke**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\AppData\Local\Programs\Python\Python311\python.exe' skills\parse_standard\parse.py '问题总结\测试\丝绸内裤-unlocked.pdf' --doc-id verify_crop_underwear --out 'tmp\verify_current\crop_underwear' --vision-fallback
```

Expected without `VISION_LLM_API_KEY`: command completes; `intermediate.json` exists; OCR-anomaly table records crop or vision-unavailable evidence.

- [ ] **Step 5: Inspect crop evidence**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import json; d=json.load(open('tmp/verify_current/crop_underwear/intermediate.json',encoding='utf-8')); print([(t.get('id'), t.get('quality'), t.get('fallback')) for t in d.get('tables', [])])"
```

Expected: low-quality table remains `warn` or `needs_review`; fallback evidence includes `vision_unavailable` when no key is configured.

---

### Task 8: Add Baseline Summary to Report

**Files:**
- Modify: `scripts/run_all.py`

- [ ] **Step 1: Add helper to read OCR baseline**

In `scripts/run_all.py`, add:

```python
def _build_ocr_baseline_section(out_dir):
    path = os.path.join(out_dir, "ocr_baseline.json")
    if not os.path.exists(path):
        return []
    data = json.load(open(path, encoding="utf-8"))
    lines = ["## 三、OCR 能力基线", ""]
    lines.append(f"- 结论：`{data.get('conclusion')}`")
    lines.append(f"- 期望结论：`{data.get('expected_conclusion', '')}`")
    lines.append(f"- 页面证据完整：`{data.get('page_artifacts_ok')}`")
    if data.get("fallback_pages"):
        lines.append(f"- 页级兜底页：{data.get('fallback_pages')}")
    cases = data.get("cases") or []
    if cases:
        lines += ["", "| case | 状态 | 分数 | 关键单元格 | flags |", "|------|------|------|------------|-------|"]
        for item in cases:
            lines.append(
                f"| {item.get('case_id')} | {item.get('status')} | {item.get('score')} | "
                f"{item.get('key_cells_ok')} | {','.join(item.get('flags') or [])} |"
            )
    lines.append("")
    return lines
```

- [ ] **Step 2: Insert section after parse quality**

After parse quality lines are appended in `build_report()`, add:

```python
baseline_lines = _build_ocr_baseline_section(out_dir)
if baseline_lines:
    lines += baseline_lines
```

- [ ] **Step 3: Build a report from existing artifacts**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_ocr_baseline.py --inspect --doc-id 验证_GBT20994
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import sys;sys.path.insert(0,'scripts');import run_all;run_all.build_report('验证_GBT20994','output/验证_GBT20994')"
```

Expected: `output\验证_GBT20994\体检报告.md` contains `OCR 能力基线`.

---

### Task 9: Full Verification Pass

**Files:**
- No new files

- [ ] **Step 1: Run deterministic unit tests**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_quality_unit_tests.py
```

Expected: `quality unit tests: PASS`.

- [ ] **Step 2: Run OCR baseline inspect**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_ocr_baseline.py --inspect
```

Expected: exit code `0`; configured outputs contain `ocr_baseline.json` and `ocr_baseline.md`.

- [ ] **Step 3: Run regression inspect**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts\run_parse_quality_regression.py '问题总结\测试' --inspect
```

Expected: exit code `0`; GBT outputs are not reported missing.

- [ ] **Step 4: Run focused fresh OCR check for GBT20994 table 3**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\AppData\Local\Programs\Python\Python311\python.exe' skills\parse_standard\parse.py '问题总结\测试\GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf' --doc-id verify_GBT20994_p14 --out 'tmp\verify_current\GBT20994_p14_plan' --page-only 14 --engine paddle
```

Expected: command completes and writes `tmp\verify_current\GBT20994_p14_plan\intermediate.json`.

- [ ] **Step 5: Assert fresh OCR key cells**

Run:

```powershell
$env:PYTHONIOENCODING='utf-8'
& 'C:\Users\linzh\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import json; d=json.load(open('tmp/verify_current/GBT20994_p14_plan/intermediate.json',encoding='utf-8')); rows=d['tables'][0]['rows']; assert ['M16','30','15'] in rows; assert ['M20','52','26'] in rows; print('fresh table3 assertion: PASS')"
```

Expected: `fresh table3 assertion: PASS`.

- [ ] **Step 6: Verification checkpoint**

Run:

```powershell
Get-ChildItem scripts\quality_cases.py, scripts\run_quality_unit_tests.py, scripts\run_ocr_baseline.py, scripts\run_parse_quality_regression.py, skills\parse_standard\parse.py, skills\parse_standard\vision_fallback.py, scripts\run_all.py | Select-Object FullName,Length,LastWriteTime
```

Expected: all changed files are listed with non-zero length.

---

## Self-Review Checklist

- Spec coverage:
  - OCR capability baseline is covered by Tasks 1, 3, 5, and 9.
  - Regression hardening is covered by Tasks 2, 4, 5, and 9.
  - Automatic fallback improvement is covered by Tasks 6 and 7.
  - Report integration is covered by Task 8.
- Placeholder scan:
  - Plan must not contain reserved placeholder markers or unfinished code blocks.
- Type consistency:
  - Fixture field names are `doc_id`, `source_pdf`, `out_dir`, `key_tables`, and `baseline_conclusion`.
  - Baseline conclusion values are `ocr_ok`, `ocr_borderline`, `ocr_not_enough`, and `baseline_assertion_failed`.
  - Fallback fields are `attempts`, `selected`, and `crop_image`.
