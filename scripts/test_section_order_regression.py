#!/usr/bin/env python3
"""Regression coverage for lossless section rendering and source order."""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.format_standard_md import format_and_save, format_standard_to_pretty_md

TITLE = "农药乳液稳定性测定方法"
WARNING = "警告：规范化时必须保留本段正文。"
METHOD_TEXT = "方法一的试验步骤必须完整保留。"


def sample_document():
    return {
        "doc_id": "GB_T_1603_2025",
        "meta": {"standard_number": "GB/T 1603-2025", "title": TITLE},
        "pages": [{"page": 1, "blocks": []}],
        "tables": [],
        "sections": [
            {"id": "foreword", "title": "前言", "text": "本文件前言。"},
            {"title": TITLE, "text": WARNING},
            {"number": "1", "title": "范围", "text": "范围正文。"},
            {"number": "2", "title": "引用文件", "text": "引用文件正文。"},
            {"number": "3", "title": "术语和定义", "text": "术语正文。"},
            {
                "title": "A 测定方法",
                "text": "",
                "children": [
                    {
                        "number": "4.1",
                        "title": "方法一",
                        "text": "",
                        "children": [
                            {"number": "4.1.1", "title": "原理", "text": METHOD_TEXT}
                        ],
                    }
                ],
            },
        ],
    }


def test_renderer_preserves_source_order_and_body():
    rendered = format_standard_to_pretty_md(sample_document())
    headings = [line for line in rendered.splitlines() if line.startswith("#")]
    assert headings.index("## 1 范围") < headings.index("## 2 引用文件")
    assert headings.index("## 2 引用文件") < headings.index("## 3 术语和定义")
    assert headings.index("## 3 术语和定义") < headings.index("## A 测定方法")
    assert headings.index("## A 测定方法") < headings.index("### 4.1 方法一")
    assert headings.index("### 4.1 方法一") < headings.index("#### 4.1.1 原理")
    assert headings[0] == f"# GB/T 1603-2025 {TITLE}"
    assert f"## {TITLE}" not in headings
    assert "## 4" not in headings
    assert WARNING in rendered
    assert METHOD_TEXT in rendered


def test_format_and_save_uses_raw_intermediate_when_specified_exists():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        raw = sample_document()
        stale = sample_document()
        stale["sections"] = list(reversed(stale["sections"]))
        (directory / "intermediate.json").write_text(
            json.dumps(raw, ensure_ascii=False), encoding="utf-8"
        )
        (directory / "intermediate_specified.json").write_text(
            json.dumps(stale, ensure_ascii=False), encoding="utf-8"
        )

        result = format_and_save(directory, save_tables=False)
        rendered = result["ocr_text"].read_text(encoding="utf-8")
        headings = [line for line in rendered.splitlines() if line.startswith("#")]
        assert headings.index("## 前言") < headings.index("## 1 范围")
        assert headings.index("## 1 范围") < headings.index("## 3 术语和定义")
        assert headings.index("## 3 术语和定义") < headings.index("## A 测定方法")
        assert WARNING in rendered
        assert METHOD_TEXT in rendered


if __name__ == "__main__":
    test_renderer_preserves_source_order_and_body()
    test_format_and_save_uses_raw_intermediate_when_specified_exists()
    print("section order regression tests passed")
