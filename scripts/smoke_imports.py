# -*- coding: utf-8 -*-
"""
包结构冒烟测试：遍历 import 所有公开模块，验证 pyproject + __init__.py 包结构完整。

特点：
  - 零外部依赖（无 pytest / 无网络 / 无 GPU / 无 API key）
  - 验证候选③"消灭 sys.path"后所有 import 确定性解析
  - 作为长期回归资产：候选②①改动后都能跑

运行：
  python scripts/smoke_imports.py
  exit 0 = 全部模块可 import；exit 1 = 任一失败
"""
# 注意：本文件本身位于 scripts/ 包内，靠 pip install -e . 让 `from scripts.X` 成立。
# 这正是候选③要验证的——不再需要 sys.path 黑魔法。

_passed = 0
_failed = 0


def check(module_path):
    """尝试 import 一个模块，记录结果。"""
    global _passed, _failed
    try:
        __import__(module_path)
        _passed += 1
        print(f"  [PASS] {module_path}")
    except Exception as e:
        _failed += 1
        print(f"  [FAIL] {module_path}")
        print(f"         {type(e).__name__}: {e}")


# ---------- 待验证的公开模块清单 ----------
# 设计原则：覆盖所有 8 个包的代表性模块。
# 注意：含重型依赖（paddle/openai）的模块用函数内 import，顶层 import 它们会触发副作用。
#       这里只验证"包结构"——能 import 成功说明 __init__.py + 包路径正确。
MODULES = [
    # 顶层包
    "skills",
    "scripts",
    "contracts",
    "contracts.intermediate",
    # skills 子包（仅验包可发现，不触发重型模块的顶层 import）
    "skills.parse_standard",
    "skills.parse_standard.prompts",        # 纯数据模块，无重型依赖
    "skills.parse_standard.watermark_filter",  # 纯逻辑模块
    "skills.parse_standard.table_repair",   # 纯逻辑模块
    "skills.parse_standard.assemble",       # 候选①：从 parse.py 抽出的组装层
    "skills.extract_indicators",
    "skills.extract_indicators.llm_prompts",  # 纯数据模块
    "skills.check_compliance",
    "skills.store_indicators",
    "skills.audit_ocr",
    "skills.audit_ocr.prompts",             # 纯数据模块
    "skills.audit_extract",
    # corelib 底层库（后续项 B：从 scripts 提取，依赖方向归正）
    "corelib",
    "corelib.llm_client",                   # 顶层不触发 openai（try/except 包裹）
    "corelib.pdf_profile",                  # 纯逻辑模块
    "corelib.export_text",                  # 纯逻辑模块
    # scripts 编排 + QA（库已搬到 corelib）
    "scripts.quality_cases",                # 纯 fixture
]


if __name__ == "__main__":
    print("=" * 60)
    print("包结构冒烟测试 · 候选③ 验证（所有 import 不依赖 sys.path）")
    print("=" * 60)
    for m in MODULES:
        check(m)
    print("-" * 60)
    print(f"结果：{_passed} 通过 / {_failed} 失败")
    print("=" * 60)
    import sys
    sys.exit(0 if _failed == 0 else 1)
