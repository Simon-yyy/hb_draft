# -*- coding: utf-8 -*-
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def assert_equal(actual, expected, message):
    if actual != expected:
        raise AssertionError(f"{message}: actual={actual!r} expected={expected!r}")


def test_quality_cases_importable():
    from scripts.quality_cases import CASES, case_by_output_id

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


def test_baseline_rejects_missing_image_evidence():
    from tempfile import TemporaryDirectory
    from scripts.run_ocr_baseline import page_artifacts_ok

    with TemporaryDirectory() as folder:
        root = Path(folder)
        document = {"pages": [{key: "page.png" for key in ("raw_image", "clean_image", "ocr_input_image")}]}
        assert_true(not page_artifacts_ok(document, root), "路径字符串不能代替实际图片")
        image = root / "page.png"
        image.write_bytes(b"")
        assert_true(not page_artifacts_ok(document, root), "空图片不得通过证据检查")
        image.write_bytes(b"saved-page-evidence")
        assert_true(page_artifacts_ok(document, root), "现存非空页面证据应通过文件检查")


def test_baseline_uses_selected_output_and_requires_pdf():
    import json
    from tempfile import TemporaryDirectory
    from scripts.run_ocr_baseline import evaluate_case

    with TemporaryDirectory() as folder:
        root = Path(folder)
        document = {"pages": [{key: "page.png" for key in ("raw_image", "clean_image", "ocr_input_image")}],
                    "parse_profile": {"pdf_type": "scanned", "scanned_page_count": 1}, "tables": []}
        (root / "intermediate.json").write_text(json.dumps(document), encoding="utf-8")
        (root / "page.png").write_bytes(b"saved-page-evidence")
        case = {"doc_id": "selected", "source_pdf": str(root / "source.pdf"),
                "out_dir": str(root / "missing"), "expected_pdf_type": "scanned",
                "expected_scanned_pages": 1, "baseline_conclusion": "ocr_ok"}
        result, errors = evaluate_case(case, out_dir=root)
        assert_equal(errors, 1, "缺失源 PDF 应阻断，即使所选结果和页面证据存在")
        assert_equal(result["errors"], ["source PDF missing or empty"], "应准确报告源文件缺失")
        (root / "source.pdf").write_bytes(b"")
        result, errors = evaluate_case(case, out_dir=root)
        assert_equal(errors, 1, "空 PDF 不得通过证据检查")
        (root / "source.pdf").write_bytes(b"source-fixture")
        result, errors = evaluate_case(case, out_dir=root)
        assert_equal(errors, 0, "应检查实际选择的目录，而非注册表中其他输出目录")
        assert_equal(result["out_dir"], str(root), "所选结果路径应可追溯")


def test_conversion_quality_calculation():
    from tempfile import TemporaryDirectory
    from corelib.conversion_quality import compute_conversion_quality, save_conversion_quality_report

    doc = {
        "source_sha256": "fake_sha256",
        "source_page_count": 2,
        "requested_pages": [1, 2],
        "processed_pages": [1, 2],
        "successful_pages": [1, 2],
        "failed_pages": [],
        "blank_pages": [],
        "full_text": "标准正文内容",
        "tables": [
            {"id": "t1", "page": 1, "rows": [["a", "b"]], "quality": {"status": "pass", "flags": []}}
        ],
        "figures": [],
        "formulas": [
            {
                "id": "f1",
                "page": 1,
                "formula_num": "(A.1)",
                "expression": "w = m1 / m2 * 100%",
                "recognition_status": "succeeded",
            }
        ],
    }

    # 1. 干净文档无标注
    q1 = compute_conversion_quality(doc)
    assert_equal(q1["dimensions"]["evidence_retention"]["status"], "passed", "证据留存应为 passed")
    assert_equal(q1["dimensions"]["recognition_quality"]["status"], "passed", "识别质量应为 passed")
    assert_equal(q1["dimensions"]["structure_integrity"]["status"], "passed", "结构完整度应为 passed")
    assert_equal(q1["dimensions"]["verification_audit"]["status"], "not_reviewed", "无标注时核验审计应为 not_reviewed")

    # 2. 缺页注入 -> evidence_retention 失败
    doc_missing = dict(doc, processed_pages=[1])
    q2 = compute_conversion_quality(doc_missing)
    assert_equal(q2["dimensions"]["evidence_retention"]["status"], "failed", "缺页时证据留存必须为 failed")
    assert_equal(q2["summary"]["overall_status"], "failed", "缺页时整体质量必须为 failed")

    # 3. 标注核验注入
    annotations = {
        "scope": "key_elements",
        "formulas": [
            {"formula_num": "(A.1)", "page": 1, "required_tokens": ["m1", "m2", "100%"]}
        ],
        "tables": [
            {"id": "t1", "page": 1, "required_indicator_count": 1}
        ],
    }
    q3 = compute_conversion_quality(doc, annotations=annotations)
    assert_equal(q3["dimensions"]["verification_audit"]["status"], "passed", "标注核验匹配时应为 passed")
    assert_equal(q3["summary"]["overall_status"], "passed", "各维度均通过时整体应为 passed")

    # 4. 关键指标缺失注入 -> 核验失败
    bad_annotations = {
        "scope": "key_elements",
        "formulas": [
            {"formula_num": "(A.1)", "page": 1, "required_tokens": ["m_nonexistent"]}
        ],
    }
    q4 = compute_conversion_quality(doc, annotations=bad_annotations)
    assert_equal(q4["dimensions"]["verification_audit"]["status"], "failed", "缺少关键元素时核验必须为 failed")

    # 5. 落盘测试
    with TemporaryDirectory() as tmp_dir:
        report_file = save_conversion_quality_report(q3, tmp_dir)
        assert_true(Path(report_file).exists(), "quality_report.json 必须成功落盘")


def main():
    test_quality_cases_importable()
    test_row_shift_is_detected_and_skipped()
    test_warn_table_extracts_with_quality_status()
    test_ocr_anomaly_is_detected()
    test_vision_result_normalizes_to_table_shape()
    test_baseline_rejects_missing_image_evidence()
    test_baseline_uses_selected_output_and_requires_pdf()
    test_conversion_quality_calculation()
    print("quality unit tests: PASS")


if __name__ == "__main__":
    main()
