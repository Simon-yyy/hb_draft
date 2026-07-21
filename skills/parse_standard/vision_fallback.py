# -*- coding: utf-8 -*-
"""
视觉模型兜底（M5）—— 仅对"失败表格区域"调用视觉 API，绝不整文档调用。

设计约束（来自规格 §6.5 与用户决策）：
  - 默认关闭。需 parse CLI 传 --vision-fallback 显式开启。
  - 无可用 API Key 时抛 FallbackDisabled，由 parse 捕获并降级为 quality.status=needs_review。
  - 只处理失败表格区域裁剪图，不处理整页/整文档。

兜底顺序（规格）：
  原图 paddle 180dpi → 温和增强 → 高 DPI 260 → 表格区域裁剪 → 视觉模型(可选) → 人工复核

本模块只负责"视觉模型"这一档；前几档在 parse.py 编排。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


class FallbackDisabled(Exception):
    """视觉兜底未启用或无 API Key。调用方应降级为人工复核标记。"""


# 视觉表格识别 prompt：要求模型只返回结构化 cells（JSON），不写散文。
PROMPT_VISION_TABLE = (
    "你是表格结构识别专家。下面是某标准文档里一张表格的裁剪图。"
    "请识别表格并输出 JSON：{\"title\":\"\", \"header\":[...], \"rows\":[[...]], "
    "\"cells\":[{\"row\":0,\"col\":0,\"rowspan\":1,\"colspan\":1,\"text\":\"\"}]}。"
    "要求：1) 严格按行列对齐，不要把多个本应分列的值挤到一个单元格；"
    "2) 合并单元格用 rowspan/colspan 表示；3) 只返回 JSON，不要解释。"
)


def is_available() -> bool:
    """是否配置了视觉 API Key。"""
    key = os.environ.get("VISION_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    return bool(key)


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


def fallback_table(image_path: str, *, model: str = None, prompt: str = None) -> dict:
    """对一张表格裁剪图调用视觉模型识别，返回结构化 dict。

    无 Key 或未启用时抛 FallbackDisabled（由调用方捕获降级）。
    """
    if not is_available():
        raise FallbackDisabled("未配置 VISION_LLM_API_KEY，视觉兜底不可用")
    from corelib.llm_client import vision_json
    result = vision_json(image_path, prompt or PROMPT_VISION_TABLE,
                         model=model, max_tokens=3000)
    normalized = normalize_vision_table(result)
    normalized["source"] = "vision_table_only"
    return normalized


def try_fallback_table(image_path: str, *, model: str = None, prompt: str = None):
    """安全包装：成功返回 (True, dict)；不可用/失败返回 (False, reason)。

    便于 parse 编排在 except 分支里直接降级标记，不中断流程。
    """
    try:
        result = fallback_table(image_path, model=model, prompt=prompt)
        return True, result
    except FallbackDisabled as e:
        return False, f"vision_unavailable: {e}"
    except Exception as e:
        return False, f"vision_error: {e}"
