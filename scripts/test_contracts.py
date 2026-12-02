# -*- coding: utf-8 -*-
"""
contracts.intermediate 的纯函数/模型单测。

特点：
  - 零外部服务依赖（无网络 / 无 GPU / 无 API key）
  - 验证 Enum 校验 + should_skip_for_extraction 行为等价 + 旧样本兼容
  - 命名即契约文档

运行：
  python scripts/test_contracts.py
  exit 0 = 全过；exit 1 = 任一失败
"""
from contracts.intermediate import (
    TableQuality, TableQualityStatus, TableQualityFlag,
    TableStructure, TableFallback, StructureSource, RepairAction,
    Table, IntermediateDocument,
    Formula, FormulaKind, FormulaRecognitionStatus, FormulaVerificationStatus,
)

_passed = 0
_failed = 0


def assert_equal(actual, expected, name):
    global _passed, _failed
    if actual == expected:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}")
        print(f"         期望: {expected!r}")
        print(f"         实际: {actual!r}")


def assert_true(value, name):
    assert_equal(value, True, name)


def assert_false(value, name):
    assert_equal(value, False, name)


def assert_raises(fn, name, expected_exc=Exception):
    global _passed, _failed
    try:
        fn()
    except expected_exc:
        _passed += 1
        print(f"  [PASS] {name}")
        return
    except Exception as e:
        _failed += 1
        print(f"  [FAIL] {name}")
        print(f"         期望 {expected_exc.__name__}，实际 {type(e).__name__}: {e}")
        return
    _failed += 1
    print(f"  [FAIL] {name} —— 期望抛 {expected_exc.__name__}，未抛异常")


# ---------- case 1：合法 quality 正常构造 ----------
def test_quality_valid():
    q = TableQuality(status="pass", flags=["missing_header"], score=90, evidence=["ok"])
    assert_equal(q.status, TableQualityStatus.PASS, "test_quality_valid.status")
    assert_equal(q.flags[0], TableQualityFlag.MISSING_HEADER, "test_quality_valid.flag")


# ---------- case 2：非法 status → ValidationError ----------
def test_quality_invalid_status():
    from pydantic import ValidationError
    assert_raises(
        lambda: TableQuality(status="paass", flags=[], score=50),  # 拼错
        "test_quality_invalid_status",
        ValidationError,
    )


# ---------- case 3：非法 flag → ValidationError ----------
def test_quality_invalid_flag():
    from pydantic import ValidationError
    assert_raises(
        lambda: TableQuality(status="pass", flags=["row_shift_typo"], score=90),  # 拼错
        "test_quality_invalid_flag",
        ValidationError,
    )


# ---------- case 4：should_skip_for_extraction 行为矩阵（与 extract.py:274-281 严格等价）----------
def test_should_skip_matrix():
    # quality=None（旧样本）→ 不跳过
    t_none = Table(quality=None)
    assert_false(t_none.should_skip_for_extraction(), "skip.quality_none")

    # FAIL → 跳过
    t_fail = Table(quality=TableQuality(status="fail", flags=[], score=50))
    assert_true(t_fail.should_skip_for_extraction(), "skip.fail")

    # NEEDS_REVIEW → 跳过
    t_review = Table(quality=TableQuality(status="needs_review", flags=[], score=50))
    assert_true(t_review.should_skip_for_extraction(), "skip.needs_review")

    # PASS 无 row_shift → 不跳过
    t_pass = Table(quality=TableQuality(status="pass", flags=[], score=90))
    assert_false(t_pass.should_skip_for_extraction(), "skip.pass")

    # WARN 无 row_shift → 不跳过
    t_warn = Table(quality=TableQuality(status="warn", flags=["ocr_text_anomaly"], score=80))
    assert_false(t_warn.should_skip_for_extraction(), "skip.warn")

    # PASS 但有 possible_row_shift → 跳过（独立于 status 的第二闸门）
    t_shift = Table(quality=TableQuality(status="pass", flags=["possible_row_shift"], score=90))
    assert_true(t_shift.should_skip_for_extraction(), "skip.pass_with_row_shift")


# ---------- case 5：旧样本兼容（无 quality 字段的 table dict）----------
def test_old_sample_compatibility():
    # 旧样本 Q_* 的 table 没有 quality 字段
    old_table_dict = {
        "id": "t1", "title": "表1", "page": 5, "section_id": "s5",
        "header": ["项目", "指标"], "rows": [["a", "1"]],
    }
    t = Table(**old_table_dict)
    assert_equal(t.quality, None, "test_old_sample.quality_is_none")
    assert_false(t.should_skip_for_extraction(), "test_old_sample.not_skipped")


# ---------- case 6：IntermediateDocument 顶层薄壳 ----------
def test_intermediate_document_load():
    doc = IntermediateDocument.model_validate({
        "schema_version": "2.0",
        "doc_id": "TEST-001",
        "tables": [
            {"id": "t1", "quality": {"status": "pass", "flags": [], "score": 95, "evidence": []}},
            {"id": "t2"},  # 旧式无 quality
        ],
        "parse_profile": {"pdf_type": "scanned"},  # 无文档字段但能 load（dict）
        "pages": [{"page": 1, "preprocess_strategy": "binarize"}],
        "page_count": 10,
    })
    assert_equal(len(doc.tables), 2, "test_doc.table_count")
    assert_equal(doc.tables[0].quality.status, TableQualityStatus.PASS, "test_doc.t1_quality")
    assert_equal(doc.tables[1].quality, None, "test_doc.t2_no_quality")
    assert_equal(doc.parse_profile["pdf_type"], "scanned", "test_doc.parse_profile_dict")


# ---------- case 7：TableStructure 合法构造（repair_applied Enum）----------
def test_structure_valid():
    s = TableStructure(repair_applied=["multi_header_flatten", "empty_row_drop"],
                       row_count=5, col_count=3, source="paddle_table_recognition")
    assert_equal(s.repair_applied[0], RepairAction.MULTI_HEADER_FLATTEN, "test_structure.repair0")
    assert_equal(s.source, StructureSource.PADDLE_TABLE_RECOGNITION, "test_structure.source")


# ---------- case 8：非法 repair_applied → ValidationError ----------
def test_structure_invalid_repair():
    from pydantic import ValidationError
    assert_raises(
        lambda: TableStructure(repair_applied=["multi_header_flattn"]),  # 拼错
        "test_structure_invalid_repair",
        ValidationError,
    )


# ---------- case 9：Table 含 structure/fallback 正常 load ----------
def test_table_with_structure_fallback():
    t = Table.model_validate({
        "id": "t1",
        "structure": {"repair_applied": ["empty_row_drop"], "row_count": 3, "col_count": 2,
                      "source": "vision_table_only", "cells": [{"row": 0, "col": 0, "text": "x"}]},
        "fallback": {"attempts": ["page_level_hd_or_first_pass", "full_page_crop"],
                     "selected": None, "crop_image": "pages/table_crops/t1_p0005.png"},
    })
    assert_equal(t.structure.row_count, 3, "test_table.structure_row_count")
    assert_equal(t.structure.repair_applied[0], RepairAction.EMPTY_ROW_DROP, "test_table.structure_repair_enum")
    assert_equal(t.structure.source, StructureSource.VISION_TABLE_ONLY, "test_table.structure_source")
    assert_equal(len(t.fallback.attempts), 2, "test_table.fallback_attempts")
    assert_equal(t.fallback.crop_image, "pages/table_crops/t1_p0005.png", "test_table.fallback_crop")


# ---------- case 10：旧样本兼容（无 structure/fallback）----------
def test_table_old_sample_no_structure():
    # 旧样本 Q_* 的 table 没有 structure/fallback 字段
    t = Table.model_validate({"id": "t1", "header": ["a"], "rows": [["1"]]})
    assert_equal(t.structure.row_count, 0, "test_old_sample.structure_default_empty")
    assert_equal(t.structure.repair_applied, [], "test_old_sample.structure_no_repairs")
    assert_equal(t.fallback, None, "test_old_sample.fallback_none")


# ---------- case 11：非法 status 在 IntermediateDocument load 时被拦 ----------
def test_doc_load_rejects_invalid_status():
    from pydantic import ValidationError
    assert_raises(
        lambda: IntermediateDocument.model_validate({
            "tables": [{"id": "t1", "quality": {"status": "paass", "flags": [], "score": 50}}],
        }),
        "test_doc_load_rejects_invalid_status",
        ValidationError,
    )


# ---------- case 12：Formula 默认值与全量字段测试 ----------
def test_formula_defaults_and_full():
    f = Formula(id="f1", expression="w = m1 / m2", latex_raw=r"w = \frac{m_1}{m_2}")
    assert_equal(f.kind, FormulaKind.DISPLAY, "test_formula.kind_default_display")
    assert_equal(f.recognition_status, FormulaRecognitionStatus.NOT_RUN, "test_formula.recog_default_not_run")
    assert_equal(f.verification_status, FormulaVerificationStatus.NOT_REVIEWED, "test_formula.verif_default_not_reviewed")
    assert_equal(f.latex_raw, r"w = \frac{m_1}{m_2}", "test_formula.latex_raw")
    assert_equal(f.variable_refs, [], "test_formula.variable_refs_default_empty")


# ---------- case 13：Formula 非法枚举拒绝 ----------
def test_formula_invalid_enum():
    from pydantic import ValidationError
    assert_raises(
        lambda: Formula(recognition_status="invalid_status"),
        "test_formula.reject_invalid_recog_status",
        ValidationError,
    )
    assert_raises(
        lambda: Formula(kind="unknown_kind"),
        "test_formula.reject_invalid_kind",
        ValidationError,
    )


# ---------- case 14：Formula 旧样本字典兼容 ----------
def test_formula_old_sample_compatibility():
    old_data = {
        "id": "formula_p5_1",
        "page": 5,
        "bbox": [100.0, 200.0, 400.0, 250.0],
        "text": "w1 = m1 * 100",
        "expression": "w1 = m1 * 100",
        "formula_num": "(A.1)",
        "image_path": "images/formulas/formula_p5_1.png",
        "status": "pending_review",
    }
    f = Formula.model_validate(old_data)
    assert_equal(f.id, "formula_p5_1", "test_formula_old.id")
    assert_equal(f.formula_num, "(A.1)", "test_formula_old.num")
    assert_equal(f.recognition_status, FormulaRecognitionStatus.NOT_RUN, "test_formula_old.status_default")
    assert_equal(f.latex_raw, None, "test_formula_old.latex_none")


# ---------- case 15：IntermediateDocument 包含 formulas ----------
def test_doc_with_formulas():
    doc = IntermediateDocument.model_validate({
        "doc_id": "test_doc",
        "formulas": [
            {
                "id": "f_1",
                "page": 1,
                "expression": "E = mc^2",
                "latex_raw": "E = mc^2",
                "recognition_status": "succeeded",
                "verification_status": "verified",
            }
        ]
    })
    assert_equal(len(doc.formulas), 1, "test_doc.formulas_count")
    assert_equal(doc.formulas[0].recognition_status, FormulaRecognitionStatus.SUCCEEDED, "test_doc.formula_recog")
    assert_equal(doc.formulas[0].verification_status, FormulaVerificationStatus.VERIFIED, "test_doc.formula_verif")


if __name__ == "__main__":
    print("=" * 60)
    print("contracts.intermediate · 模型单测（候选② + 后续项D）")
    print("=" * 60)
    test_quality_valid()
    test_quality_invalid_status()
    test_quality_invalid_flag()
    test_should_skip_matrix()
    test_old_sample_compatibility()
    test_intermediate_document_load()
    test_structure_valid()
    test_structure_invalid_repair()
    test_table_with_structure_fallback()
    test_table_old_sample_no_structure()
    test_doc_load_rejects_invalid_status()
    test_formula_defaults_and_full()
    test_formula_invalid_enum()
    test_formula_old_sample_compatibility()
    test_doc_with_formulas()
    print("-" * 60)
    print(f"结果：{_passed} 通过 / {_failed} 失败")
    print("=" * 60)
    import sys
    sys.exit(0 if _failed == 0 else 1)
