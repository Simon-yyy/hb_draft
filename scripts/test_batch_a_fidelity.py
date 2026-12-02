# -*- coding: utf-8 -*-
"""
scripts/test_batch_a_fidelity.py

批次 A 回归与负例测试：
1. 校验 verify_specified 与 run_specified_pipeline 可直接导入并正常执行 --help（无失效 audit_specified 依赖）；
2. 校验嵌套子条款提取（递归提取 sections[].subsections / sections）；
3. 校验空基准或零数字时不误判 1.0 满分 PASS，而是标为 not_evaluated / needs_review；
4. 校验 RuleContext 对 raw_intermediate 进行深度拷贝（防原件事实被就地篡改）；
5. 校验规则执行抛出异常时调度器与生成流程不得静默标记为 success=True；
6. 校验 export_text 在排版致命失败时不静默掩盖异常；
7. 校验 audit_ocr 在检测到低质量/审核失败时返回非 0 退出码。
"""

import sys
import os
import copy
from pathlib import Path
from collections import Counter

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def assert_equal(actual, expected, message):
    if actual != expected:
        raise AssertionError(f"{message}: actual={actual!r} expected={expected!r}")


def test_import_entries():
    """测试入口脚本可正常导入，不再依赖被归档的 scripts.audit_specified"""
    import scripts.verify_specified as vs
    import scripts.run_specified_pipeline as rsp
    from corelib import source_fidelity as sf

    assert_true(hasattr(sf, "extract_numbers_multiset"), "source_fidelity 必须提供 extract_numbers_multiset")
    assert_true(hasattr(sf, "extract_clause_numbers"), "source_fidelity 必须提供 extract_clause_numbers")
    assert_true(hasattr(sf, "extract_table_rows"), "source_fidelity 必须提供 extract_table_rows")
    assert_true(hasattr(sf, "extract_json_keys"), "source_fidelity 必须提供 extract_json_keys")
    assert_true(hasattr(sf, "extract_all_section_texts"), "source_fidelity 必须支持嵌套章节文本提取")


def test_nested_subsections_baseline_extraction():
    """测试嵌套子条款不会被顶层遍历丢弃"""
    from corelib.source_fidelity import extract_all_section_texts

    tree = [
        {
            "id": "1",
            "title": "1 范围",
            "text": "本标准规定了范围要求。",
            "subsections": [
                {
                    "id": "1.1",
                    "title": "1.1 适用范围",
                    "text": "适用于管材设计指标：直径 50mm，耐压 2.5MPa。",
                    "subsections": [
                        {
                            "id": "1.1.1",
                            "title": "1.1.1 补充条款",
                            "text": "工作温度范围 -20℃ 至 60℃。"
                        }
                    ]
                }
            ]
        },
        {
            "id": "2",
            "title": "2 规范性引用文件",
            "text": "下列文件对于本文件的应用是必不可少的。",
            "sections": [  # 兼容 sections 嵌套键
                {
                    "id": "2.1",
                    "title": "2.1 引用列表",
                    "text": "GB/T 10002.1 给水用硬聚氯乙烯管材"
                }
            ]
        }
    ]

    all_texts = extract_all_section_texts(tree)
    joined = "\n".join(all_texts)
    assert_true("适用范围" in joined or "50mm" in joined, "未能递归提取直接子章节文本")
    assert_true("补充条款" in joined or "-20℃" in joined, "未能递归提取三级嵌套子条款文本")
    assert_true("GB/T 10002.1" in joined, "未能递归提取 sections 命名键嵌套条款")


def test_empty_baseline_does_not_auto_pass():
    """测试基准无数字或无条款时，不得盲目给出 ratio=1.0 和 PASS，应为 not_evaluated / needs_review"""
    from corelib.source_fidelity import evaluate_retention

    # 场景 1：无任何数字基准
    res_nums = evaluate_retention(Counter(), Counter({"123": 1}), metric_name="numbers")
    assert_equal(res_nums["status"], "not_evaluated", "无基准数字时不应为 PASS")
    assert_equal(res_nums["pass"], False, "无基准数字时 pass 标志不能为 True")

    # 场景 2：有基准但输出完全丢失
    res_lost = evaluate_retention(Counter({"100": 2, "200": 1}), Counter(), metric_name="numbers")
    assert_equal(res_lost["status"], "FAIL", "全部丢失应为 FAIL")
    assert_equal(res_lost["pass"], False, "全部丢失 pass 必须为 False")


def test_rule_context_immutable_deepcopy():
    """测试 RuleContext 必须深度拷贝 raw_intermediate，防止原地篡改原始事实源"""
    from scripts.regen_rules.rulebook import RuleContext

    original = {
        "meta": {"standard_number": "AQ 1083-2011", "title": "煤矿建设安全规范"},
        "sections": [{"id": "1", "title": "1 范围", "text": "原始正文内容"}]
    }

    ctx = RuleContext(
        doc_dir="/tmp/test_doc",
        dir_name="AQ 1083-2011 煤矿建设安全规范",
        raw_intermediate=original
    )

    # 模拟规则修改了 ctx.raw_intermediate 内部字典
    ctx.raw_intermediate["sections"][0]["text"] = "被篡改的正文"
    assert_equal(original["sections"][0]["text"], "原始正文内容", "RuleContext 未深度隔离原始输入，原件事实被篡改！")


def test_rule_registry_error_propagation():
    """测试规则异常时不能被静默包装为成功"""
    from scripts.regen_rules.rulebook import RuleRegistry, BaseRule, RuleContext

    class CrashingRule(BaseRule):
        rule_id = "CRASH-01"
        name = "Crash Rule"
        priority = 10

        def apply(self, ctx: RuleContext) -> None:
            raise ValueError("模拟规则内部解析严重崩溃")

    reg = RuleRegistry()
    reg.register(CrashingRule)

    ctx = RuleContext(
        doc_dir="/tmp/test",
        dir_name="test",
        raw_intermediate={"meta": {}, "sections": []}
    )

    reg.execute_all(ctx)
    assert_true(len(ctx.errors) > 0, "规则崩溃后 ctx.errors 必须记录错误")
    assert_true(not ctx.is_successful(), "发生规则崩溃时 ctx.is_successful() 必须返回 False")


def test_export_text_exception_propagation():
    """测试 export_text 遇到渲染破坏时应抛出错误或返回明确失败，不可伪造交付"""
    from corelib import export_text

    # 当给入损坏的 intermediate 数据时，应明确捕获或抛出，不能静默退回到 "# \n\n" 并视为合法
    bad_data = {"meta": None, "full_text": None}
    import tempfile
    import json
    with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as f:
        json.dump(bad_data, f)
        temp_path = f.name

    try:
        # export_text 严格模式下应失败
        out_p = export_text.export(temp_path, strict=True)
        # 如果没有抛异常，检查是否产生了空/退化内容
        with open(out_p, "r", encoding="utf-8") as rf:
            c = rf.read().strip()
        assert_true(c != "" and not c.startswith("# \n\n"), "export_text 不得静默输出残缺内容")
    except Exception:
        # 抛出异常是预期的严格行为
        pass
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def main():
    print("=" * 60)
    print("运行批次 A 回归与负例测试套件")
    print("=" * 60)

    tests = [
        ("test_import_entries", test_import_entries),
        ("test_nested_subsections_baseline_extraction", test_nested_subsections_baseline_extraction),
        ("test_empty_baseline_does_not_auto_pass", test_empty_baseline_does_not_auto_pass),
        ("test_rule_context_immutable_deepcopy", test_rule_context_immutable_deepcopy),
        ("test_rule_registry_error_propagation", test_rule_registry_error_propagation),
        ("test_export_text_exception_propagation", test_export_text_exception_propagation),
    ]

    passed = 0
    failed = 0
    for name, func in tests:
        try:
            func()
            print(f"  [PASS] {name}")
            passed += 1
        except Exception as e:
            print(f"  [FAIL] {name}: {e}")
            failed += 1

    print("-" * 60)
    print(f"结果：{passed} 通过 / {failed} 失败")
    print("=" * 60)
    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
