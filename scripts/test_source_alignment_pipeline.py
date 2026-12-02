#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/test_source_alignment_pipeline.py

针对批次 B、C、D、E 实施方案的全量集成与负例回归测试：
1. 验证 intermediate 契约扩展（source_evidence_version, TableStructure.table_bbox/page/fragments）；
2. 验证保真渲染器（原位表格发射、严禁按章权重重排、双栏排序、源映射生成）；
3. 验证无物理块降级打标（legacy_unverified）；
4. 验证三类独立门禁评估函数（文件完整性、保留率、PDF真值核验）；
5. 验证存量分级规划逻辑（Tier 1 ~ Tier 4）。
"""

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from contracts.intermediate import IntermediateDocument, Table, TableStructure
from corelib.source_render import render_source_faithful_md, render_tables_specified_md
from corelib.source_fidelity import evaluate_retention, extract_numbers_multiset, extract_clause_numbers
from scripts.run_parse_quality_regression import evaluate_fidelity_gates
from scripts.plan_source_alignment_backfill import classify_standard


def test_contracts_extension():
    """测试 Contracts 中 source_evidence_version 与表格几何字段扩展。"""
    t_struct = TableStructure(
        table_bbox=[100.0, 200.0, 500.0, 600.0],
        page=3,
        fragments=[{"page": 3, "bbox": [100.0, 200.0, 500.0, 600.0]}],
    )
    assert t_struct.table_bbox == [100.0, 200.0, 500.0, 600.0]
    assert t_struct.page == 3
    assert len(t_struct.fragments) == 1

    doc_data = {
        "schema_version": "v1.2",
        "doc_id": "TEST_001",
        "source_evidence_version": 1,
        "source_sha256": "abcdef123456",
        "pages": [{"page": 1, "blocks": []}],
        "sections": [],
        "tables": [],
    }
    doc = IntermediateDocument.model_validate(doc_data)
    assert doc.source_evidence_version == 1
    assert doc.source_sha256 == "abcdef123456"
    print("  [PASS] test_contracts_extension")


def test_source_faithful_rendering_order():
    """测试保真渲染器：表格原位发射，严禁将未引用表格后置到文末。"""
    sample_doc = {
        "schema_version": "v1.2",
        "doc_id": "TEST_ALIGN",
        "source_evidence_version": 1,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {"id": "p1_b1", "type": "header", "bbox": [50, 20, 500, 40], "text": "第1页页眉"},
                    {"id": "p1_b2", "type": "title", "bbox": [50, 100, 500, 140], "text": "# 1 范围"},
                    {"id": "p1_b3", "type": "text", "bbox": [50, 150, 500, 200], "text": "本标准规定了相关技术要求。"},
                    {"id": "p1_b4", "type": "table", "bbox": [50, 250, 500, 400], "table_id": "table_1"},
                    {"id": "p1_b5", "type": "text", "bbox": [50, 420, 500, 460], "text": "表后正文段落。"},
                ]
            }
        ],
        "tables": [
            {
                "id": "table_1",
                "title": "表1 关键技术指标",
                "page": 1,
                "header": ["参数", "数值"],
                "rows": [["电压", "220V"], ["功率", "100W"]],
                "structure": {"table_bbox": [50, 250, 500, 400], "page": 1}
            }
        ]
    }

    md, source_map = render_source_faithful_md(sample_doc)
    # 验证原位发射：表格必须出现在 "表后正文段落。" 之前
    assert "本标准规定了相关技术要求。" in md
    assert "表1 关键技术指标" in md
    pos_table = md.find("表1 关键技术指标")
    pos_after = md.find("表后正文段落。")
    assert pos_table != -1 and pos_after != -1
    assert pos_table < pos_after, "表格必须原位发射在后置段落之前，严禁搬移至文末！"

    # 验证 source_map 完整包含映射
    assert len(source_map["blocks"]) >= 4
    assert source_map["rendered_mode"] == "source_faithful"
    print("  [PASS] test_source_faithful_rendering_order")


def test_legacy_unverified_fallback():
    """测试当缺少物理块时，降级打标为 legacy_unverified，不虚构已对齐。"""
    legacy_doc = {
        "schema_version": "v1.0",
        "doc_id": "LEGACY_001",
        "pages": [{"page": 1, "blocks": []}],  # 无物理块
        "sections": [
            {"id": "sec_1", "title": "1 范围", "text": "这是旧版抽取的正文。"}
        ],
        "tables": []
    }
    md, source_map = render_source_faithful_md(legacy_doc)
    assert source_map["rendered_mode"] == "legacy_unverified"
    assert "这是旧版抽取的正文。" in md
    print("  [PASS] test_legacy_unverified_fallback")


def test_quality_gates_evaluation(tmp_path: Path):
    """测试三类独立门禁在质量回归中的行为。"""
    doc_dir = tmp_path / "test_doc"
    doc_dir.mkdir(parents=True, exist_ok=True)

    # 1. 缺少 intermediate.json 时 Gate 1 必须 FAIL
    g = evaluate_fidelity_gates(str(doc_dir))
    assert g["gate1_integrity"]["status"] == "FAIL"

    # 2. 写入完整数据
    ij = {
        "schema_version": "v1.2",
        "doc_id": "TEST_GATE",
        "source_evidence_version": 1,
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {"id": "b1", "type": "title", "bbox": [50, 100, 500, 140], "text": "## 1 范围"},
                    {"id": "b2", "type": "text", "bbox": [50, 150, 500, 200], "text": "额定电压 380V，频率 50Hz。"},
                ]
            }
        ],
        "sections": [
            {"id": "1", "title": "1 范围", "text": "额定电压 380V，频率 50Hz。"}
        ],
        "tables": []
    }
    (doc_dir / "intermediate.json").write_text(json.dumps(ij, ensure_ascii=False), encoding="utf-8")
    (doc_dir / "ocr_text_specified.md").write_text("## 1 范围\n\n额定电压 380V，频率 50Hz。", encoding="utf-8")

    g_pass = evaluate_fidelity_gates(str(doc_dir))
    assert g_pass["gate1_integrity"]["status"] == "PASS"
    assert g_pass["gate2_retention"]["status"] == "PASS"
    assert g_pass["gate3_pdf_verification"]["status"] == "not_evaluated"  # 无基准时不得伪造 PASS
    print("  [PASS] test_quality_gates_evaluation")


def test_backfill_classification(tmp_path: Path):
    """测试存量分级规划器的层级诊断。"""
    # 模拟 Tier 1
    t1_dir = tmp_path / "t1_doc"
    t1_dir.mkdir()
    t1_ij = {
        "schema_version": "v1.2",
        "doc_id": "T1",
        "source_evidence_version": 1,
        "pages": [{"page": 1, "blocks": [{"id": "b1", "type": "text", "bbox": [10, 10, 100, 100], "text": "T1"}]}],
        "tables": [{"id": "t1", "page": 1, "table_bbox": [10, 100, 100, 200]}],
    }
    (t1_dir / "intermediate.json").write_text(json.dumps(t1_ij, ensure_ascii=False), encoding="utf-8")
    info_t1 = classify_standard(t1_dir)
    assert info_t1["tier"] == "TIER_1_COMPLETE_EVIDENCE"
    assert info_t1["action"] == "offline_faithful_rerender"

    # 模拟 Tier 2 (仅有文本无物理块)
    t2_dir = tmp_path / "t2_doc"
    t2_dir.mkdir()
    t2_ij = {
        "schema_version": "v1.0",
        "doc_id": "T2",
        "pages": [{"page": 1, "blocks": []}],
        "sections": [{"title": "1 范围", "text": "仅文本"}],
    }
    (t2_dir / "intermediate.json").write_text(json.dumps(t2_ij, ensure_ascii=False), encoding="utf-8")
    info_t2 = classify_standard(t2_dir)
    assert info_t2["tier"] == "TIER_2_TEXT_WITHOUT_GEOMETRY"
    assert info_t2["action"] == "layout_replay_needed"
    print("  [PASS] test_backfill_classification")


def main():
    import tempfile
    print("=" * 60)
    print("运行源对齐全流程与集成测试套件")
    print("=" * 60)
    test_contracts_extension()
    test_source_faithful_rendering_order()
    test_legacy_unverified_fallback()
    with tempfile.TemporaryDirectory() as tmpdir:
        test_quality_gates_evaluation(Path(tmpdir))
        test_backfill_classification(Path(tmpdir))
    print("-" * 60)
    print("全套源对齐集成测试全部通过！")
    print("=" * 60)


if __name__ == "__main__":
    main()
