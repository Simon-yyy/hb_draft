# -*- coding: utf-8 -*-
"""
llm_client._parse_model_json 的纯函数单测。

特点：
  - 零外部依赖（无 pytest / 无网络 / 无 API key）
  - 同目录直接 import（无 sys.path 黑魔法）
  - 命名即契约文档：读测试就读懂 _parse_model_json 的 5 种输入形态

运行：
  python scripts/test_llm_client_parse.py
  exit 0 = 全过；exit 1 = 任一失败
"""
from corelib.llm_client import _parse_model_json


# ---------- 自制 runner（仿 run_quality_unit_tests.py 风格）----------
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


def assert_raises(fn, arg, name, expected_exc=ValueError):
    """断言 fn(arg) 抛出 expected_exc。"""
    global _passed, _failed
    try:
        result = fn(arg)
    except expected_exc:
        _passed += 1
        print(f"  [PASS] {name}")
        return
    except Exception as e:
        _failed += 1
        print(f"  [FAIL] {name}")
        print(f"         期望抛出 {expected_exc.__name__}，实际抛出 {type(e).__name__}: {e}")
        return
    _failed += 1
    print(f"  [FAIL] {name}")
    print(f"         期望抛出 {expected_exc.__name__}，实际返回: {result!r}")


# ---------- 5 个测试用例（命名即契约文档）----------

def test_plain_json():
    """形态1：干净 JSON，直接解析。"""
    assert_equal(_parse_model_json('{"a": 1}'), {"a": 1}, "test_plain_json")


def test_codefenced_json():
    """形态2：```json 代码块包裹，剥离后解析。"""
    raw = "```json\n{\"a\": 1}\n```"
    assert_equal(_parse_model_json(raw), {"a": 1}, "test_codefenced_json")


def test_chatty_with_braces():
    """形态3：对话型寒暄含 {...}，截取 { 到 }。"""
    raw = "好的，分析如下：{\"a\": 1}。报告完毕。"
    assert_equal(_parse_model_json(raw), {"a": 1}, "test_chatty_with_braces")


def test_truncated_raises():
    """形态4：max_tokens 截断的半个 JSON，抛 ValueError。"""
    assert_raises(_parse_model_json, '{"a":', "test_truncated_raises", ValueError)


def test_none_raises():
    """形态5：content=None（空响应），归一化为 ValueError（单一错误出口）。"""
    assert_raises(_parse_model_json, None, "test_none_raises", ValueError)
    # 空字符串同样归一化
    assert_raises(_parse_model_json, "", "test_empty_string_raises", ValueError)


if __name__ == "__main__":
    print("=" * 60)
    print("llm_client._parse_model_json · 纯函数单测")
    print("=" * 60)
    test_plain_json()
    test_codefenced_json()
    test_chatty_with_braces()
    test_truncated_raises()
    test_none_raises()
    print("-" * 60)
    print(f"结果：{_passed} 通过 / {_failed} 失败")
    print("=" * 60)
    import sys
    sys.exit(0 if _failed == 0 else 1)
