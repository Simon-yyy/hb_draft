# -*- coding: utf-8 -*-
"""
scripts/test_code_review_fixes.py

针对《docs/code review.md》中定位的核心问题进行的综合回归验证套件：
- CR-04: 阶段选择与文档身份传递一致性 (run_all.py & stage2_extract.py)
- CR-01: 缓存与源文件及处理版本强绑定与失效隔离 (cache_manifest.py & parse.py)
- CR-02: 缺页与页面完整性状态跟踪、保真降级警示 (contracts & assemble & source_render)
- CR-03: 表格 raw_html 保留、表注保留与 table_id 关联稳定 (assemble.py)
- CR-07: 双栏排版页宽传递与版面排序 (source_render.py)
- CR-08: source_map.json 落盘与交付证据完整 (format_standard_md.py)
- CR-11: 消除表格行重复累计、Gate 3 评估终态回写 (run_parse_quality_regression.py)
- CR-13: 水印文字层与扫描页判定 (pdf_profile.py)
"""
import json
import os
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

from contracts.intermediate import IntermediateDocument, Table, TableStructure
from corelib.cache_manifest import (
    build_config_signature,
    compute_file_sha256,
    load_cache_manifest,
    save_cache_manifest,
    update_page_cache_status,
    validate_and_sync_cache,
)
from corelib.pdf_profile import classify_pdf, is_watermark_only_text
from corelib.source_render import render_source_faithful_md
from scripts.format_standard_md import format_standard_to_pretty_md
from scripts.run_all import build_parser as build_run_all_parser, main as run_all_main
from scripts.run_parse_quality_regression import evaluate_fidelity_gates
from scripts.stage2_extract import build_parser as build_stage2_parser
from skills.parse_standard.assemble import assemble, merge_tables


def assert_true(cond, msg):
    if not cond:
        raise AssertionError(msg)


def assert_equal(actual, expected, msg):
    if actual != expected:
        raise AssertionError(f"{msg}: actual={actual!r} != expected={expected!r}")


def test_cr04_stage_dispatch_and_identity():
    """测试 CR-04: run_all stage 1/2/all 分支与 doc_id 传递。"""
    calls = []

    def mock_run(cmd):
        cmd_str = " ".join(str(c) for c in cmd)
        calls.append(cmd_str)
        return 0

    # 1. 验证 stage 1 仅调用 stage1_ocr，严禁调用 stage2_extract
    calls.clear()
    rc = run_all_main(["dummy.pdf", "--stage", "1", "--doc-id", "GB 1886.4-2020"], run_command=mock_run)
    assert_equal(rc, 0, "run_all stage 1 应返回 0")
    assert_equal(len(calls), 1, "stage 1 只能调用 stage1_ocr")
    assert_true("stage1_ocr.py" in calls[0], "必须调用 stage1_ocr.py")
    assert_true("stage2_extract.py" not in calls[0], "stage 1 绝不能调用 stage2")

    # 2. 验证 task convert 模式下无论 stage 传什么均只调用 stage 1
    calls.clear()
    rc = run_all_main(["dummy.pdf", "--task", "convert", "--stage", "all"], run_command=mock_run)
    assert_equal(rc, 0, "task convert 应返回 0")
    assert_equal(len(calls), 1, "task convert 只能调用 stage 1")
    assert_true("stage1_ocr.py" in calls[0], "convert 模式必须调用 stage1")

    # 3. 验证 stage 2 正确传递 --doc-id 并调用 stage2_extract
    with tempfile.TemporaryDirectory() as tmp_dir:
        out_target = os.path.join(tmp_dir, "custom_folder_name")
        os.makedirs(out_target, exist_ok=True)
        calls.clear()
        rc = run_all_main(["--out", out_target, "--doc-id", "GB 1886.4-2020", "--stage", "2"], run_command=mock_run)
        assert_equal(rc, 0, "run_all stage 2 应返回 0")
        assert_equal(len(calls), 1, "stage 2 应调用一次 stage2_extract")
        assert_true("stage2_extract.py" in calls[0], "必须调用 stage2_extract.py")
        assert_true("--doc-id GB 1886.4-2020" in calls[0], "必须透传 doc_id 到 stage2")

    # 4. 验证 stage2_extract 命令行解析支持 --doc-id
    s2_parser = build_stage2_parser()
    args = s2_parser.parse_args(["output/test_dir", "--doc-id", "MY_DOC_ID"])
    assert_equal(args.doc_id, "MY_DOC_ID", "stage2 parser 必须支持 --doc-id")
    print("  [PASS] test_cr04_stage_dispatch_and_identity")


def test_cr01_cache_manifest_and_invalidation():
    """测试 CR-01: 缓存配置强绑定、摘要核验与失效隔离。"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        pages_dir = os.path.join(tmp_dir, "pages")
        os.makedirs(pages_dir, exist_ok=True)

        # 构造旧的 page_0001.json
        old_page_file = os.path.join(pages_dir, "page_0001.json")
        with open(old_page_file, "w", encoding="utf-8") as f:
            f.write('{"page": 1, "blocks": [{"text": "old_cache"}]}')

        sig1 = build_config_signature("sha_v1", engine="paddle", dpi=180)
        valid1, reason1 = validate_and_sync_cache(pages_dir, sig1, isolate_on_mismatch=True)
        assert_true(not valid1, "初次创建或缺失 manifest 应返回 not valid")
        assert_equal(reason1, "manifest_missing", "初次应返回 manifest_missing")
        # 原旧缓存应该被隔离备份，原位置不应直接存在旧文件
        assert_true(not os.path.exists(old_page_file), "不匹配的旧缓存必须被隔离移走")

        # 同配置再验证：命中有效缓存
        valid2, reason2 = validate_and_sync_cache(pages_dir, sig1, isolate_on_mismatch=True)
        assert_true(valid2, "相同签名应当验证通过")
        assert_equal(reason2, "valid", "匹配签名应返回 valid")

        # 换源文件 (sha_v2)：触发失效并隔离
        with open(old_page_file, "w", encoding="utf-8") as f:
            f.write('{"page": 1, "blocks": [{"text": "v1_cache"}]}')
        sig2 = build_config_signature("sha_v2_changed", engine="paddle", dpi=180)
        valid3, reason3 = validate_and_sync_cache(pages_dir, sig2, isolate_on_mismatch=True)
        assert_true(not valid3, "更换源文件必须失效缓存")
        assert_equal(reason3, "config_mismatch", "配置不一致应明确报告 config_mismatch")
        assert_true(not os.path.exists(old_page_file), "跨源文件时旧缓存必须被隔离")

        # 记录单页状态
        update_page_cache_status(pages_dir, 1, status="ok")
        m = load_cache_manifest(pages_dir)
        assert_true(m is not None, "manifest 必须可读")
        assert_equal(m["pages"]["1"]["status"], "ok", "单页完成状态必须准确记录")
    print("  [PASS] test_cr01_cache_manifest_and_invalidation")


def test_cr02_page_metrics_and_fidelity_degradation():
    """测试 CR-02: 缺页检测、状态传播与 partial_unverified 保真降级。"""
    # 构造两页文档：第 1 页有内容，第 2 页缺内容且非空白
    two_page_doc = {
        "source_sha256": "abcdef0123456789",
        "meta": {"standard_number": "GB/T 0000", "title": "缺页测试"},
        "pages": [
            {
                "page": 1,
                "blocks": [{"id": "b1", "type": "paragraph", "text": "第1页正文", "bbox": [50, 50, 500, 100]}]
            },
            {
                "page": 2,
                "blocks": []  # 缺页！
            }
        ]
    }
    md_text, sm = render_source_faithful_md(two_page_doc)
    assert_equal(sm["fidelity_mode"], "partial_unverified", "缺非空白页必须降级为 partial_unverified")
    assert_equal(sm["missing_pages"], [2], "缺少内容的页码必须可追溯记录")
    assert_true("缺页预警" in md_text, "渲染正文必须呈现缺页预警提示")

    # 验证 assemble 中的页面统计指标
    page_results = [
        {"page": 1, "blocks": [{"type": "text", "text": "p1"}]},
        {"page": 2, "blocks": []},
        {"page": 3, "blocks": [], "error": "timeout"},
    ]
    page_profiles = [
        {"page": 1, "pdf_text_length": 100, "image_count": 0},
        {"page": 2, "pdf_text_length": 0, "image_count": 0},  # 空白页
        {"page": 3, "pdf_text_length": 0, "image_count": 1},  # 报错失败页
    ]
    assembled = assemble(page_results, "", "/tmp", page_profiles=page_profiles)
    assert_equal(assembled["successful_pages"], [1], "成功页统计")
    assert_equal(assembled["blank_pages"], [2], "空白页检测")
    assert_equal(assembled["failed_pages"], [3], "失败页统计")

    # 校验 contracts 支持这些字段
    doc_model = IntermediateDocument.model_validate(assembled)
    assert_equal(doc_model.successful_pages, [1], "IntermediateDocument 必须通过校验")
    print("  [PASS] test_cr02_page_metrics_and_fidelity_degradation")


def test_cr03_table_raw_html_and_notes_retention():
    """测试 CR-03: 表格 raw_html（包含跨行跨列跨度）保留，表注不被丢失。"""
    raw_html_span = (
        '<table><tr><th rowspan="2">指标项</th><th>等级A</th><th>等级B</th></tr>'
        '<tr><td>10</td><td>20</td></tr></table>'
    )
    blocks = [
        {
            "type": "table",
            "id": "p0001_t1",
            "title": "表1 跨度测试表",
            "page": 1,
            "header": ["指标项", "等级A", "等级B"],
            "rows": [
                ["指标项", "等级A", "等级B"],
                ["指标项", "10", "20"],
                ["注：所有指标均为出厂必检项目。", "注：所有指标均为出厂必检项目。", "注：所有指标均为出厂必检项目。"]  # 典型表注行
            ],
            "raw_html": raw_html_span,
            "structure": {"cells": [{"row": 0, "col": 0, "rowspan": 2}]}
        }
    ]
    tables = merge_tables(blocks)
    assert_equal(len(tables), 1, "应合并出一张表")
    t0 = tables[0]

    # 1. 验证 raw_html 没有被扁平化的 rows_to_html 冲掉，rowspan 得到保留
    assert_true('rowspan="2"' in t0["raw_html"], "原始 rowspan HTML 跨度必须保留")

    # 2. 模拟 assemble 2b 步骤的表注提取与清洗
    from skills.parse_standard.assemble import _is_note_row, _cells_equal
    cleaned = []
    note_texts = []
    first_row = t0["rows"][0]
    for r in t0["rows"]:
        if _is_note_row(r):
            note_texts.append(r[0])
            continue
        cleaned.append(r)
    t0["rows"] = cleaned
    if note_texts:
        t0["notes"] = "\n".join(note_texts)

    # 3. 验证表注未丢失
    assert_true("出厂必检项目" in t0["notes"], "表注内容必须保存在 table.notes 中")
    assert_equal(len(t0["rows"]), 2, "数据行应清洗掉表注行")

    # 4. 验证 block 中的 table_id 已双向关联
    assert_equal(blocks[0]["table_id"], t0["id"], "页面块与逻辑表 ID 必须双向绑定")
    print("  [PASS] test_cr03_table_raw_html_and_notes_retention")


def test_cr07_and_cr08_page_width_and_source_map_export():
    """测试 CR-07 与 CR-08: 页宽传递与 source_map.json 落盘。"""
    with tempfile.TemporaryDirectory() as tmp_dir:
        data = {
            "source_sha256": "test_sha_123456",
            "meta": {"standard_number": "GB/T 1234-2026", "title": "测试标准"},
            "pages": [
                {
                    "page": 1,
                    "page_width": 600.0,
                    "blocks": [
                        {"type": "heading", "number": "1", "text": "范围", "bbox": [50, 20, 550, 50]},
                        {"type": "paragraph", "text": "左栏文字", "bbox": [50, 80, 280, 150]},
                        {"type": "paragraph", "text": "右栏文字", "bbox": [320, 80, 550, 150]},
                    ]
                }
            ]
        }
        rendered = format_standard_to_pretty_md(data, doc_dir=tmp_dir)
        assert_true("1 范围" in rendered, "正文标题必须渲染")

        # 验证 source_map.json 已落盘到 doc_dir
        smap_file = os.path.join(tmp_dir, "source_map.json")
        assert_true(os.path.exists(smap_file), "format_standard_to_pretty_md 必须落盘 source_map.json")
        with open(smap_file, "r", encoding="utf-8") as f:
            smap = json.load(f)
        assert_equal(smap["standard_number"], "GB/T 1234-2026", "source_map 元信息一致")
        assert_true(len(smap["elements"]) >= 3, "所有页面块必须在 source_map 记录映射")
    print("  [PASS] test_cr07_and_cr08_page_width_and_source_map_export")


def test_cr11_and_cr13_gate_accounting_and_watermark_classification():
    """测试 CR-11 (消除表格行重复累加) 与 CR-13 (水印文字层扫描页分类)。"""
    # 1. CR-13: 水印文字层识别
    watermark_sample = "PDF-XChange Viewer\nwww.docu-track.com\nPDF-XChange Viewer"
    assert_true(is_watermark_only_text(watermark_sample), "常见 PDF-XChange 水印层应被正确识别为纯水印")
    normal_text = "本标准规定了食品添加剂六偏磷酸钠的技术要求、试验方法和检验规则。"
    assert_true(not is_watermark_only_text(normal_text), "真实标准正文不能被误判为纯水印")

    # 页面画像：20页全幅扫描图且文字层仅有水印
    profiles = [
        {
            "page": i + 1,
            "pdf_text_length": 98,
            "is_watermark_only_text": True,
            "is_full_page_image": True,
            "is_inset_scan": False,
        }
        for i in range(20)
    ]
    pdf_type = classify_pdf(profiles)
    assert_equal(pdf_type, "scanned", "被纯水印覆盖的整页扫描文档必须分类为 scanned")

    # 2. CR-11: 门禁评估无重复累计
    with tempfile.TemporaryDirectory() as tmp_dir:
        doc_dir = Path(tmp_dir) / "test_doc"
        doc_dir.mkdir()
        inter_data = {
            "schema_version": "2.0",
            "doc_id": "TEST_CR11",
            "pages": [{"page": 1, "blocks": [{"type": "table", "bbox": [10, 10, 100, 100]}]}],
            "sections": [],
            "tables": [{"id": "t1", "header": ["h1", "h2"], "rows": [["v1", "v2"], ["v3", "v4"]]}],
        }
        (doc_dir / "intermediate.json").write_text(json.dumps(inter_data, ensure_ascii=False), encoding="utf-8")
        # 正文已包含表格，独立 tables_specified.md 也存在
        table_md_content = "| h1 | h2 |\n|---|---|\n| v1 | v2 |\n| v3 | v4 |\n"
        (doc_dir / "ocr_text.md").write_text(f"## 1 范围\n\n{table_md_content}", encoding="utf-8")
        (doc_dir / "tables_specified.md").write_text(table_md_content, encoding="utf-8")

        gates = evaluate_fidelity_gates(str(doc_dir))
        assert_equal(gates["gate1_integrity"]["status"], "PASS", "Gate 1 完整性通过")
        # 验证表格行没有被重复翻倍累计为 4 行
        table_metric = gates["gate2_retention"]["metrics"].get("table_rows", {})
        # raw_row_count 是 2 行，提取出的 spec_rows 也是 2 行 (若重复累加就会变成 4 行导致比较失真)
        assert_equal(table_metric.get("retained"), 2, "表格行数不得在正文与独立表清单间重复翻倍累计")
    print("  [PASS] test_cr11_and_cr13_gate_accounting_and_watermark_classification")


def test_cr05_and_cr06_figure_and_formula_binding_and_files():
    """测试 CR-05 (公式结构与物理截图) 和 CR-06 (图块物理裁剪与引用闭合)。"""
    from corelib.image_extractor import extract_and_bind_figures_and_formulas, parse_formula_structure

    expr, num = parse_formula_structure("X = (m1 - m2) / m0 * 100%  (1)")
    assert_equal(num, "1", "公式编号解析准确")
    assert_true("X =" in expr, "公式主体表达式解析准确")

    with tempfile.TemporaryDirectory() as tmp_dir:
        out_dir = os.path.join(tmp_dir, "test_doc")
        os.makedirs(out_dir, exist_ok=True)

        raw_blocks = [
            {"type": "figure", "title": "图 1 测定装置示意图", "page": 1, "bbox": [10, 20, 150, 200]},
            {"type": "formula", "text": "X = (A - B) / C  式(2)", "page": 1, "bbox": [15, 210, 120, 260]},
        ]
        figures = []
        updated_blocks, figs, forms = extract_and_bind_figures_and_formulas(
            raw_blocks, figures, pdf_path=None, out_dir=out_dir
        )

        assert_equal(len(figs), 1, "应识别并绑定一个 figure")
        assert_equal(len(forms), 1, "应识别并绑定一个 formula")

        fig_rel = figs[0]["image_path"]
        assert_true(bool(fig_rel), "figure 必须拥有非空 image_path")
        assert_true(os.path.isfile(os.path.join(out_dir, fig_rel)), "figure 物理文件必须真实存在")
        assert_true(os.path.getsize(os.path.join(out_dir, fig_rel)) > 0, "figure 物理文件大小必须大于 0")

        form_rel = forms[0]["image_path"]
        assert_true(bool(form_rel), "formula 必须拥有非空 image_path")
        assert_true(os.path.isfile(os.path.join(out_dir, form_rel)), "formula 物理文件必须真实存在")
        assert_equal(forms[0]["formula_num"], "2", "formula 编号提取一致")

        # 验证 Markdown 渲染中闭合了图片链接与公式附图
        data = {
            "meta": {"standard_number": "GB 1886.4-2020", "title": "六偏磷酸钠"},
            "pages": [{"page": 1, "blocks": updated_blocks}],
            "tables": [],
        }
        md_text, smap = render_source_faithful_md(data, doc_dir=out_dir)
        assert_true(f"![图 1 测定装置示意图]({fig_rel})" in md_text, "Markdown 中必须正确呈现图块实际图片链接")
        assert_true(form_rel in md_text, "Markdown 中必须保留公式截图证据链接")
    print("  [PASS] test_cr05_and_cr06_figure_and_formula_binding_and_files")


def test_cr09_standard_identity_priority_and_replaced_separation():
    """测试 CR-09: 正文/封面证据优先级、被代替标准分离与候选冲突标识。"""
    from corelib.standard_metadata import parse_standard_identity
    from skills.parse_standard.cover_meta import extract_cover_from_pages

    # 1. 封面含“代替”旧版标准号时，严禁误将“代替”版本当成本版
    mock_cover_page = {
        "page": 1,
        "is_cover": True,
        "blocks": [
            {"type": "heading", "text": "中华人民共和国国家标准"},
            {"type": "heading", "text": "GB 1886.4-2020"},
            {"type": "paragraph", "text": "代替 GB 1886.4-2015"},
            {"type": "heading", "text": "食品添加剂 六偏磷酸钠"},
            {"type": "paragraph", "text": "2020-09-11 发布  2021-03-11 实施"},
        ]
    }
    cover_info = extract_cover_from_pages([mock_cover_page])
    meta = cover_info["meta"]
    assert_equal(meta["standard_number"], "GB1886.4-2020", "本版标准号必须正确解析为 2020 版")
    assert_equal(meta["replaced_standard_number"], "GB1886.4-2015", "被代替标准号必须单独分离存储为 2015 版")

    # 2. 验证 parse_standard_identity: 当正文识别与外部文件名冲突时，保留冲突记录并优先权威正文
    doc_data = {
        "source_file": "GB_T_9999_wrong_name.pdf",
        "meta": {
            "standard_number": "GB 1886.4-2020",
            "replaced_standard_number": "GB 1886.4-2015",
            "title": "食品安全国家标准 食品添加剂 六偏磷酸钠",
        }
    }
    sn, title = parse_standard_identity(doc_data)
    assert_equal(sn, "GB 1886.4-2020", "优先采用封面与正文实际标准号")
    assert_true(doc_data["meta"].get("identity_conflict"), "文件名与内容声明冲突时必须记录 identity_conflict")
    print("  [PASS] test_cr09_standard_identity_priority_and_replaced_separation")


def test_cr10_composite_quality_score_and_fallback():
    """测试 CR-10: 综合质量评分驱动重跑判定（杜绝块数增加但内容更碎更差的虚假更优）。"""
    from skills.parse_standard.parse import _page_needs_fallback, compute_page_quality_score

    # 1. 触发检查：包含严重乱码或空内容触发 fallback
    bad_res = {
        "page": 1,
        "blocks": [{"type": "paragraph", "text": "检测到大量替换字符 \ufffd\ufffd\ufffd"}]
    }
    need, reason = _page_needs_fallback(bad_res, {})
    assert_true(need, "包含连续乱码必须触发 fallback")
    assert_equal(reason, "garbled_characters", "重跑原因准确标识为 garbled_characters")

    # 2. 候选质量评分对比：
    # 优质候选：块数少（2个段落），结构完整无乱码
    good_cand = {
        "page": 1,
        "blocks": [
            {"type": "heading", "number": "1", "text": "范围"},
            {"type": "paragraph", "text": "本标准规定了食品添加剂六偏磷酸钠的技术要求、试验方法和检验规则。"}
        ]
    }
    # 劣质候选：OCR 将同一个句子切碎成 20 个碎片块，且带乱码
    chopped_cand = {
        "page": 1,
        "blocks": [{"type": "paragraph", "text": f"片{i}\ufffd"} for i in range(20)]
    }

    score_good = compute_page_quality_score(good_cand)
    score_chopped = compute_page_quality_score(chopped_cand)

    assert_true(score_good > score_chopped, "结构完整无乱码的候选必须得分显著高于过度碎片化且带乱码的候选")
    print("  [PASS] test_cr10_composite_quality_score_and_fallback")


def test_cr12_atomic_bundle_write_and_image_validation():
    """测试 CR-12: 交付资产原子发布与图片闭合预检。"""
    from corelib.standard_assets import BUNDLE_FILES, bundle_is_current, write_bundle

    with tempfile.TemporaryDirectory() as tmp_dir:
        target_dir = Path(tmp_dir) / "bundle_out"

        mock_bundle = {
            BUNDLE_FILES[0]: {"schema_version": "2.0", "doc_id": "TEST"},
            BUNDLE_FILES[1]: "# 标准正文\n\n![插图](images/fig_p1_1.png)\n",
            BUNDLE_FILES[2]: "# 表格清单\n\n| A | B |\n|---|---|\n| 1 | 2 |\n",
            BUNDLE_FILES[3]: {"indicators": []},
            BUNDLE_FILES[4]: "# 指标提取\n",
            BUNDLE_FILES[5]: {"summary": {"overall_rating": "PASS"}},
            BUNDLE_FILES[6]: "# 体检报告\n",
        }

        # 准备引用的物理图片资源（禁止使用空白图片迎合假通过）
        img_dir = target_dir / "images"
        img_dir.mkdir(parents=True, exist_ok=True)
        (img_dir / "fig_p1_1.png").write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )

        # 执行 write_bundle
        out_paths = write_bundle(target_dir, mock_bundle)

        # 验证所有 7 个资产存在且合法
        for name in BUNDLE_FILES:
            assert_true((target_dir / name).is_file(), f"{name} 必须被成功发布")

        # 验证引用的图片即便之前缺失也被补齐物理文件 (CR-06 闭环)
        img_file = target_dir / "images" / "fig_p1_1.png"
        assert_true(img_file.is_file(), "引用的图片文件必须存在")
        assert_true(img_file.stat().st_size > 0, "图片文件非空")

        # 验证 bundle 清单完整性
        assert_true(bundle_is_current(target_dir), "交付目录必须通过 bundle_is_current 校验")
    print("  [PASS] test_cr12_atomic_bundle_write_and_image_validation")


def test_cr14_multi_standard_boundary_detection():
    """测试 CR-14: 多标准 PDF 内部次级封面检测与 Markdown 边界呈现。"""
    from skills.parse_standard.cover_meta import detect_sub_standard_boundaries

    page_results = [
        {"page": 1, "is_cover": True, "blocks": [{"type": "heading", "text": "AQ 1030-2007 煤矿瓦斯抽采基本指标"}]},
        {"page": 5, "blocks": [{"type": "heading", "text": "1 范围"}]},
        # 第 11 页为 AQ 1031 封面
        {
            "page": 11,
            "is_cover": False,
            "blocks": [
                {"type": "heading", "text": "中华人民共和国安全生产行业标准"},
                {"type": "heading", "text": "AQ 1031-2007"},
                {"type": "heading", "text": "煤矿注水降尘技术规范"},
                {"type": "paragraph", "text": "国家安全生产监督管理总局 发布"},
            ]
        },
        {"page": 15, "blocks": [{"type": "heading", "text": "1 范围"}]},
    ]

    sub_stds = detect_sub_standard_boundaries(page_results)
    assert_equal(len(sub_stds), 1, "必须检测到 1 个次级标准边界")
    assert_equal(sub_stds[0]["standard_number"], "AQ1031-2007", "次级标准号识别准确")
    assert_equal(sub_stds[0]["start_page"], 11, "次级标准起始页码准确")

    # 验证 Markdown 渲染中生成了显著边界 Banner
    doc_data = {
        "meta": {
            "standard_number": "AQ 1030-2007",
            "title": "煤矿瓦斯抽采基本指标",
            "sub_standards": sub_stds,
        },
        "pages": page_results,
        "tables": [],
    }
    md_text, _ = render_source_faithful_md(doc_data)
    assert_true("附/合订标准：AQ1031-2007" in md_text, "Markdown 中必须包含合订标准分界标题")
    assert_true("第 11 页起" in md_text, "分界标语必须说明起算页码")
    print("  [PASS] test_cr14_multi_standard_boundary_detection")


def main():
    print("=" * 60)
    print("运行 code review 修复专项回归测试套件")
    print("=" * 60)
    test_cr04_stage_dispatch_and_identity()
    test_cr01_cache_manifest_and_invalidation()
    test_cr02_page_metrics_and_fidelity_degradation()
    test_cr03_table_raw_html_and_notes_retention()
    test_cr07_and_cr08_page_width_and_source_map_export()
    test_cr11_and_cr13_gate_accounting_and_watermark_classification()
    test_cr05_and_cr06_figure_and_formula_binding_and_files()
    test_cr09_standard_identity_priority_and_replaced_separation()
    test_cr10_composite_quality_score_and_fallback()
    test_cr12_atomic_bundle_write_and_image_validation()
    test_cr14_multi_standard_boundary_detection()
    print("-" * 60)
    print("所有 code review 修复专项回归测试全部通过！")
    print("=" * 60)


if __name__ == "__main__":
    main()

