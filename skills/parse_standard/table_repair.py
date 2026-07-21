# -*- coding: utf-8 -*-
"""
表格结构修复与质量门控（M4）。

输入：parse 阶段产出的 table dict（含 header/rows/structure/可选 raw_html）。
输出：修复后的 table，附带：
  - structure.repair_applied：实际执行的修复动作清单
  - quality：{score, status, flags, evidence}

修复动作：
  - multi_header_flatten：多级表头（多行 th）扁平化为单行 header
  - rowspan_expand / colspan_normalize：合并单元格展开（structure 已做，这里校验 rows 一致）
  - empty_row_drop / empty_col_drop：空行空列清理
  - continued_header_drop：续表重复表头清理（与 parse 协同）
  - row_width_normalize：行宽一致性补齐

质量评分（0~100）：
  - 行列一致性、空格率、表头完整度、疑似串行扣分。
  - status: ≥85 pass / 70~84 warn / <70 fail；fail 且串行未消 → needs_review。
  - possible_row_shift 检测：单元格含"多个本应分列的值"（如 'M16 M20' 与同行 '30 52'）。

被 parse.assemble 调用（逐表），也被 extract_indicators 通过 quality.status 门控。
"""
from __future__ import annotations

import re

# 疑似串行：单元格内挤了多个螺纹规格 + 同行相邻单元格挤了多个数字
# 例：['M16 M20', '30 52', '15 26'] —— 应是 M16/30/15 一列、M20/52/26 一列
_THREAD_RE = re.compile(r"M\d+\s+M\d+")
_MULTI_NUM_RE = re.compile(r"\d+(?:\.\d+)?\s+\d+(?:\.\d+)?")
# 单元格内多值（空格/换行分隔的多个 token）
_MULTI_TOKEN_RE = re.compile(r"^\S+(\s+\S+){2,}$")


def repair_table(table: dict) -> dict:
    """对单张表执行结构修复。原地修改并返回 table。

    依赖 table['structure']（M3）；缺失时退化为基础 rows 修复。
    """
    structure = table.get("structure") or {}
    repair_applied = structure.get("repair_applied", [])

    header = table.get("header", [])
    rows = table.get("rows", [])

    # 1) 多级表头扁平化：structure 中存在多行 is_header=True 的单元格
    header_cells = [c for c in structure.get("cells", []) if c.get("is_header")]
    header_rows = sorted({c["row"] for c in header_cells}) if header_cells else []
    if len(header_rows) > 1 and structure.get("cells"):
        flat = _flatten_multi_header(structure, header_rows)
        if flat:
            table["header"] = flat["header"]
            table["rows"] = flat["rows"]
            structure["row_count"] = flat["row_count"]
            # 同步 structure.cells：移除多余表头行的格子，把合并表头写回第 0 行
            structure["cells"] = flat["cells"]
            repair_applied.append("multi_header_flatten")
            header, rows = table["header"], table["rows"]

    # 2) 空行清理：整行全空
    if rows:
        kept = [r for r in rows if any(str(c).strip() for c in r)]
        if len(kept) < len(rows):
            repair_applied.append("empty_row_drop")
            table["rows"] = kept
            rows = kept

    # 3) 空列清理：某列在所有行(含表头)全空
    if header and rows:
        ncols = max([len(header)] + [len(r) for r in rows])
        col_nonempty = [False] * ncols
        for r in [header] + rows:
            for i, c in enumerate(r):
                if str(c).strip():
                    if i < ncols:
                        col_nonempty[i] = True
        empty_cols = [i for i, ne in enumerate(col_nonempty) if not ne]
        if empty_cols:
            table["header"] = [_drop_cols(header, empty_cols, ncols)]
            # header 应是 list，不是嵌套
            table["header"] = _drop_cols(header, empty_cols, ncols)
            table["rows"] = [_drop_cols(r, empty_cols, ncols) for r in rows]
            repair_applied.append("empty_col_drop")
            header, rows = table["header"], table["rows"]

    # 4) 行宽一致性补齐（按 header 列数）
    if header:
        ncol = len(header)
        normalized = []
        for r in rows:
            r2 = list(r) + [""] * (ncol - len(r)) if len(r) < ncol else list(r[:ncol])
            normalized.append(r2)
        if normalized != rows:
            repair_applied.append("row_width_normalize")
            table["rows"] = normalized
            rows = normalized

    structure["repair_applied"] = repair_applied
    table["structure"] = structure
    return table


def _flatten_multi_header(structure, header_rows):
    """把多行表头扁平化为单行。

    策略：对每一列，把跨表头行的单元格文本用 ' / ' 或空格拼接（去掉空串与重复）。
    返回 {header, rows, row_count, cells}，cells 为剔除多余表头行后的 cells（表头压缩到 row 0）。
    """
    cells = structure.get("cells", [])
    row_count = structure.get("row_count", 0)
    col_count = structure.get("col_count", 0)
    if not cells or col_count == 0:
        return None
    first_hr = header_rows[0]
    last_hr = header_rows[-1]
    # 收集每列在表头行区间内的文本（按 row 顺序）
    col_header_texts = [[] for _ in range(col_count)]
    # 构建栅格视图便于取列文本
    grid = {}
    for c in cells:
        for rr in range(c["rowspan"]):
            for cc in range(c["colspan"]):
                grid[(c["row"] + rr, c["col"] + cc)] = c["text"]
    for ci in range(col_count):
        for hr in header_rows:
            t = grid.get((hr, ci), "")
            if t and t not in col_header_texts[ci]:
                col_header_texts[ci].append(t)
    flat_header = []
    for parts in col_header_texts:
        flat_header.append(" / ".join(parts) if parts else "")
    # body：表头行之后的行
    body_first = last_hr + 1
    body_rows = []
    for ri in range(body_first, row_count):
        row = [grid.get((ri, ci), "") for ci in range(col_count)]
        body_rows.append(row)
    # 新 cells：表头压缩为 row 0（每个列一个 cell，无合并），body 行号下移
    new_cells = []
    for ci in range(col_count):
        if flat_header[ci] or True:  # 保留空表头列以维持列对齐
            new_cells.append({"row": 0, "col": ci, "rowspan": 1, "colspan": 1,
                              "text": flat_header[ci], "bbox": None,
                              "confidence": None, "is_header": True})
    for ri, row in enumerate(body_rows, start=1):
        for ci, t in enumerate(row):
            new_cells.append({"row": ri, "col": ci, "rowspan": 1, "colspan": 1,
                              "text": t, "bbox": None, "confidence": None,
                              "is_header": False})
    return {"header": flat_header, "rows": body_rows,
            "row_count": 1 + len(body_rows), "cells": new_cells}


def _drop_cols(row, empty_cols, ncols):
    row = list(row) + [""] * (ncols - len(row))
    return [c for i, c in enumerate(row) if i not in empty_cols]


def detect_row_shift(rows, header=None):
    """检测疑似串行：单元格内挤了多个应分列的值。

    返回 (flag: bool, evidence: [str])。
    强信号：某行首列匹配 M16 M20（多螺纹规格）且同行有单元格匹配 '30 52'（多数字）。
    弱信号：某单元格含 ≥3 个空格分隔 token 且同行其它单元格也多 token。
    """
    evidence = []
    for ri, r in enumerate(rows):
        cells_text = [str(c) for c in r]
        joined = " | ".join(cells_text)
        # 强信号：多螺纹规格
        if _THREAD_RE.search(joined):
            evidence.append(f"第{ri+1}行疑似多螺纹规格挤一格：{joined[:40]}")
        # 强信号：多数字挤一格（如 '30 52'）且该行≥2 个这样的单元格
        multi_num_cells = sum(1 for c in cells_text if _MULTI_NUM_RE.match(c.strip()))
        if multi_num_cells >= 2:
            evidence.append(f"第{ri+1}行疑似多个数值挤一格（{multi_num_cells}个单元格）：{joined[:40]}")
    return (len(evidence) > 0), evidence


def detect_ocr_anomalies(rows, header=None):
    """检测 OCR 文字识别异常（结构对但文字错认）。

    捕捉三类信号（水印/小字 OCR 错认的典型表现）：
      1) 序号列不连续：1,2,3,4,5,9 缺 6/7/8 → OCR 把数字认错
      2) 孤立乱码字符：单元格就是 ω/母/W 等单字，或含希腊字母/孤立字母混在中文表里
      3) 可疑短词：如"长理""本 ≤"这类无意义碎片（水印遮挡后的残骸）

    返回 (flag: bool, evidence: [str])。
    """
    evidence = []
    # 收集所有单元格文本
    all_cells = []
    for r in rows:
        all_cells.extend(str(c) for c in r)
    if header:
        all_cells.extend(str(h) for h in header)

    # 1) 序号列不连续检测
    # 找疑似序号列（首列含多个纯数字）
    if rows and len(rows) >= 3:
        first_col = [str(r[0]).strip() for r in rows if r]
        nums = []
        for v in first_col:
            try:
                nums.append(int(v))
            except (ValueError, IndexError):
                continue
        if len(nums) >= 4:
            nums_sorted = sorted(set(nums))
            # 期望连续 1..N；检测缺号
            if nums_sorted[0] == 1:
                expected = set(range(1, max(nums_sorted) + 1))
                missing = sorted(expected - set(nums_sorted))
                # 缺号且后面又出现更大号 → 典型 OCR 错认（如 6→9）
                if missing and max(nums_sorted) > max(missing):
                    evidence.append(f"序号列疑似 OCR 错认：缺 {missing[:5]}，但有 {max(nums_sorted)}（可能 {missing[-1]} 被认错）")

    # 2) 孤立乱码字符：单字且为非中文/非数字符号
    # 希腊字母、孤立拉丁字母在中文标准表格里几乎不会单独成格
    greek = set("ωμσλΩαβγδεζηθικνξοπρτυφχψΩ")
    garbage_cells = 0
    for c in all_cells:
        c = c.strip()
        if not c or len(c) > 2:
            continue
        # 单个希腊字母
        if c in greek:
            garbage_cells += 1
            continue
        # 单个孤立拉丁字母（中文表里"长理""母""本"这类 1-2 字无意义碎片）
        # 排除合法单位/代号（M10, A, B, pH 等）
        if len(c) <= 2 and re.match(r"^[a-zA-Z]{1,2}$", c):
            if c not in ("A", "B", "C", "D", "E", "pH"):
                garbage_cells += 1
    if garbage_cells >= 2:
        evidence.append(f"检出 {garbage_cells} 个孤立乱码/符号字符（疑水印遮挡 OCR 残骸）")

    # 3) 可疑短词：2-3 字且不含常见标准词汇成分
    # 如"长理""本 ≤""母"等
    suspicious_words = []
    for c in all_cells:
        c = c.strip()
        if 1 <= len(c) <= 3 and re.search(r"[\u4e00-\u9fff]", c):
            # 排除合法短词（项目名/单位/数字+单位）
            legit = ("变色", "沾色", "干摩", "湿摩", "异味", "pH值", "序号", "项目",
                     "考核", "一等品", "合格品", "等级", "备注", "单位", "名称",
                     "指标", "要求", "方法", "试验", "检测", "max", "min")
            if c not in legit and not re.search(r"\d", c) and not re.search(r"[≥≤±%]", c):
                suspicious_words.append(c)
    # 只在有多个可疑短词且同时有乱码字符时才报（避免误报）
    if len(suspicious_words) >= 2 and garbage_cells >= 1:
        evidence.append(f"检出可疑短词 {suspicious_words[:5]}（疑水印遮挡后碎片）")

    return (len(evidence) > 0), evidence


def score_quality(table: dict) -> dict:
    """为表格打质量分。返回 {score, status, flags, evidence}。

    内部用 contracts.intermediate 的 Enum 构造 TableQuality（构造即校验），
    返回 model_dump(mode="json") 保持 dict 输出格式不变（与下游 dict 访问兼容）。
    """
    from contracts.intermediate import (
        TableQuality, TableQualityStatus, TableQualityFlag,
    )

    header = table.get("header", [])
    rows = table.get("rows", [])
    structure = table.get("structure") or {}
    flags = []  # 收集 TableQualityFlag Enum
    evidence = []

    score = 100.0

    # 1) 表头完整度
    if not header:
        score -= 30
        flags.append(TableQualityFlag.MISSING_HEADER)
        evidence.append("无表头")
    else:
        empty_header = sum(1 for h in header if not str(h).strip())
        if empty_header > 0:
            score -= min(15, empty_header * 5)
            flags.append(TableQualityFlag.INCOMPLETE_HEADER)
            evidence.append(f"表头有 {empty_header} 个空列")

    # 2) 数据行数
    if not rows:
        score -= 35
        flags.append(TableQualityFlag.EMPTY_TABLE)
        evidence.append("无数据行")
    else:
        # 3) 空格率（单元格为空的比例）
        total_cells = sum(len(r) for r in rows)
        empty_cells = sum(1 for r in rows for c in r if not str(c).strip())
        if total_cells > 0:
            empty_ratio = empty_cells / total_cells
            if empty_ratio > 0.3:
                score -= min(20, int(empty_ratio * 30))
                flags.append(TableQualityFlag.HIGH_EMPTY_RATIO)
                evidence.append(f"空单元格占比 {empty_ratio:.0%}")

        # 4) 行宽一致性
        if header:
            ncol = len(header)
            uneven = sum(1 for r in rows if len(r) != ncol)
            if uneven:
                score -= min(10, uneven * 2)
                flags.append(TableQualityFlag.RAGGED_ROWS)
                evidence.append(f"{uneven} 行列数与表头不一致")

    # 5) 多级表头 / 合并单元格标记
    if structure.get("repair_applied"):
        if "multi_header_flatten" in structure["repair_applied"]:
            flags.append(TableQualityFlag.MULTI_LEVEL_HEADER)
        if any(c.get("rowspan", 1) > 1 or c.get("colspan", 1) > 1
               for c in structure.get("cells", [])):
            flags.append(TableQualityFlag.MERGED_CELLS)

    # 6) 疑似串行
    shifted, shift_ev = detect_row_shift(rows, header)
    if shifted:
        score -= 25
        flags.append(TableQualityFlag.POSSIBLE_ROW_SHIFT)
        evidence.extend(shift_ev)

    # 7) OCR 文字识别异常（结构对但文字错认，典型水印/小字场景）
    ocr_bad, ocr_ev = detect_ocr_anomalies(rows, header)
    if ocr_bad:
        score -= 20
        flags.append(TableQualityFlag.OCR_TEXT_ANOMALY)
        evidence.extend(ocr_ev)

    score = max(0, min(100, int(round(score))))

    # status
    if score >= 85:
        status = TableQualityStatus.PASS
    elif score >= 70:
        status = TableQualityStatus.WARN
    else:
        # fail 且串行未消 → needs_review（强制人工复核）
        status = (TableQualityStatus.NEEDS_REVIEW
                  if TableQualityFlag.POSSIBLE_ROW_SHIFT in flags
                  else TableQualityStatus.FAIL)

    # OCR 文字异常的表即使分数≥70 也强制降为 warn（不直接 pass，提示需复核/视觉兜底）
    if TableQualityFlag.OCR_TEXT_ANOMALY in flags and status == TableQualityStatus.PASS:
        status = TableQualityStatus.WARN

    # 构造 TableQuality（构造即校验：非法 status/flags 会在此抛 ValidationError）
    q = TableQuality(status=status, flags=flags, score=score, evidence=evidence)
    return q.model_dump(mode="json")


def process_table(table: dict) -> dict:
    """一站式：修复 + 打分。返回带 quality 的 table。"""
    table = repair_table(table)
    table["quality"] = score_quality(table)
    return table
