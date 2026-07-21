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


def main():
    test_quality_cases_importable()
    test_row_shift_is_detected_and_skipped()
    test_warn_table_extracts_with_quality_status()
    test_ocr_anomaly_is_detected()
    test_vision_result_normalizes_to_table_shape()
    print("quality unit tests: PASS")


if __name__ == "__main__":
    main()
