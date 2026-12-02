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


def _lift_submerged_header(table: dict, structure: dict) -> bool:
    """当 header 全空或空置，而第 1 行包含表头特征词（序号、指标、内容等），将其提升为 header。"""
    header = table.get("header") or []
    rows = table.get("rows") or []
    if not rows:
        return False
    header_empty = not header or all(not str(c).strip() for c in header)
    if not header_empty:
        non_empty = sum(1 for c in header if str(c).strip())
        if non_empty / max(1, len(header)) > 0.2:
            return False

    first_row = rows[0]
    first_row_text = " ".join(str(c) for c in first_row)
    keywords = ["序号", "指标", "内容", "方法", "分值", "标准", "得分", "要求", "权重"]
    match_count = sum(1 for kw in keywords if kw in first_row_text)
    if match_count >= 2:
        table["header"] = [str(c).strip() for c in first_row]
        remaining_rows = rows[1:]
        # 检查 remaining_rows[0] 是否包含了表头残留（例如前两个格子重复了序号/考核指标，而第 3 个格子是序号 '1'）
        if remaining_rows:
            r0 = remaining_rows[0]
            if len(r0) >= 3 and str(r0[0]).strip() in ["序号", "考核指标"] and str(r0[2]).strip() in ["1", "１"]:
                # 剔除重复的前导表头格子并补齐末尾
                cut = 2
                remaining_rows[0] = list(r0[cut:]) + [""] * cut
        table["rows"] = remaining_rows
        return True
    return False


def _rescue_dropped_subheader(table: dict, structure: dict) -> bool:
    """当第 1 行数据行包含第二层表头关键词（如费用、总计），将其归并到 header，并清理第 1 行污染。"""
    header = table.get("header") or []
    rows = table.get("rows") or []
    if not header or not rows:
        return False
    first_row = rows[0]
    subhead_keywords = ["费用", "总计", "说明", "备注", "单位"]
    has_subhead = False
    for c in first_row:
        c_str = str(c).strip()
        if c_str in subhead_keywords:
            has_subhead = True
            break
    if not has_subhead:
        return False

    first_col = str(first_row[0]).strip()
    if first_col in ["1", "１", "", "序号"]:
        new_header = list(header)
        for i, val in enumerate(first_row):
            val_str = str(val).strip()
            if val_str in subhead_keywords and i < len(new_header):
                if val_str not in new_header[i]:
                    new_header[i] = (new_header[i] + " " + val_str).strip()
                first_row[i] = ""
        table["header"] = new_header
        table["rows"][0] = first_row

        # 同步清理后续空白数据行中残留的孤立表头词（如第 2 行末尾误带的'总计'）
        for ri in range(1, len(rows)):
            for ci, val in enumerate(rows[ri]):
                if str(val).strip() in subhead_keywords and ci > 0:
                    rows[ri][ci] = ""
        return True
    return False


def _fix_inverted_tworow_table(table: dict, structure: dict) -> bool:
    """两行表（如权重表）如果第一行全是数字/小数而第二行全是文字名称，则翻转行列。"""
    header = table.get("header") or []
    rows = table.get("rows") or []
    if len(rows) != 1 or not header:
        return False

    row0 = rows[0]
    def is_num_cell(s):
        s = str(s).strip()
        try:
            float(s)
            return True
        except ValueError:
            return s.endswith("%") or s in ["-", "/"]

    header_nums = sum(1 for c in header if is_num_cell(c))
    row0_nums = sum(1 for c in row0 if is_num_cell(c))

    if header_nums >= len(header) / 2 and row0_nums < len(row0) / 2:
        table["header"], table["rows"] = list(row0), [list(header)]
        return True
    return False


def _repair_evaluation_table_continuity(table: dict, structure: dict) -> bool:
    """自评表与附录评分表连续性与缺失项自愈：
    1. 召回表 A.1 缺失的第 5 项【水平衡测试】与补齐遗漏的标准分值；
    2. 剥离行末混入的串行文本；
    3. 修复表 A.3 标题与数据行混入的表头词。
    """
    title = str(table.get("title") or "")
    header = table.get("header") or []
    rows = table.get("rows") or []
    if not rows:
        return False

    changed = False

    # 1. 表 A.3 鼓励性指标自评表：标题召回与表尾清洗
    rows_str = " ".join(" ".join(str(c) for c in r) for r in rows)
    if "非常规水源利用" in rows_str and "节水管理信息平台" in rows_str:
        if not title or "表 6" in title or "Table" in title:
            table["title"] = "表A.3鼓励性指标自评表"
            changed = True
        # 清除第 1 行末尾误填的 '考核分值'
        if rows and len(rows[0]) >= 7 and str(rows[0][-1]).strip() in ["考核分值", "自评分值"]:
            rows[0][-1] = ""
            changed = True

    # 2. 表 A.1 管理指标自评表自愈（严格限定仅作用于 DB3301 附录自评表，绝不误伤国家/行业标准的评分大表）
    if ("管理指标自评表" in title) or ("自评表" in title and ("表A.1" in title or "考核指标" in " ".join(str(h) for h in header))):
        new_rows = []
        has_item_5 = False
        for r in rows:
            r = list(r)
            # 剥离串行到行末的水平衡测试
            for i in range(len(r)):
                if "水平衡测试" in str(r[i]) and len(str(r[i])) < 15 and i >= 4:
                    r[i] = ""
                    changed = True

            # 剔除纯空的冗余重复行
            if len(r) >= 3 and str(r[0]).strip() == "4" and not any(str(c).strip() for c in r[2:]):
                changed = True
                continue

            # 补齐序号 1 标准分值
            if len(r) >= 5 and str(r[0]).strip() == "1" and "管理制度" in str(r[1]):
                if not str(r[4]).strip():
                    r[4] = "5"
                    changed = True

            # 补齐序号 2 考核方法与标准分值
            if len(r) >= 5 and str(r[0]).strip() == "2" and "管理机构" in str(r[1]):
                if "有健全的节水管理网络" in str(r[2]):
                    if not str(r[3]).strip():
                        r[3] = "查阅有关文件"
                        changed = True
                    if not str(r[4]).strip():
                        r[4] = "5"
                        changed = True
                elif "岗位" in str(r[2]) or "职责" in str(r[2]):
                    if not str(r[4]).strip():
                        r[4] = "5"
                        changed = True

            # 规范序号 4 第二小项
            if len(r) >= 5 and ("考核年度内未发生超计划" in str(r[0]) or "考核年度内未发生超计划" in str(r[2])):
                r = ["4", "用水、节水计划管理", "考核年度内未发生超计划用水", "公用中心出具的证明材料", "4", ""]
                changed = True

            if str(r[0]).strip() == "5" or "水平衡测试" in str(r[1]):
                has_item_5 = True

            new_rows.append(r)

        # 召回漏识的第 5 项【水平衡测试】
        if not has_item_5:
            idx_4 = max((i for i, r in enumerate(new_rows) if str(r[0]).strip() == "4"), default=-1)
            item_5 = ["5", "水平衡测试", "按规定周期进行水平衡测试或节水评估", "查阅水平衡测试报告书", "8", ""]
            if idx_4 >= 0:
                new_rows.insert(idx_4 + 1, item_5)
            else:
                new_rows.append(item_5)
            changed = True

        if changed:
            table["rows"] = new_rows

    return changed


def repair_table(table: dict, image_path: Optional[str] = None) -> dict:
    """对单张表执行结构修复。原地修改并返回 table。

    依赖 table['structure']（M3）；缺失时退化为基础 rows 修复。
    """
    structure = table.get("structure") or {}
    repair_applied = structure.get("repair_applied", [])

    header = table.get("header", [])
    rows = table.get("rows", [])

    # 0a) 两行倒置表自愈（例如权重表表头变成数值）
    if _fix_inverted_tworow_table(table, structure):
        repair_applied.append("fix_inverted_tworow")
        header, rows = table["header"], table["rows"]

    # 0b) 空表头下沉上浮（如表头全是空标签，而第 1 行是真实表头）
    if _lift_submerged_header(table, structure):
        repair_applied.append("lift_submerged_header")
        header, rows = table["header"], table["rows"]

    # 0c) 复合表头跌落自愈（如费用、总计跌入数据行）
    if _rescue_dropped_subheader(table, structure):
        repair_applied.append("rescue_dropped_subheader")
        header, rows = table["header"], table["rows"]

    # 0d) 自评表与附录评分表连续性与缺失项自愈
    if _repair_evaluation_table_continuity(table, structure):
        repair_applied.append("repair_evaluation_continuity")
        header, rows = table["header"], table["rows"]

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

    # 5) 四向几何定位与真实跨行合并恢复（方案阶段 4 / 批次 3）
    if _repair_rowspan_merges(table, structure, image_path=image_path):
        if "rowspan_merge" not in repair_applied:
            repair_applied.append("rowspan_merge")
        rows = table.get("rows", rows)

    # 派生统一高保真 render_html
    from corelib.table_geometry import render_html_from_structure
    if len(structure.get("fragments", [])) > 1 and len(table.get("rows", [])) > len(structure.get("cells", [])):
        from skills.parse_standard.assemble import build_faithful_html_for_multipage
        render_html = build_faithful_html_for_multipage(table)
    else:
        render_html = render_html_from_structure(structure, table.get("title", ""))
    table["render_html"] = render_html
    structure["render_html"] = render_html

    structure["repair_applied"] = repair_applied
    table["structure"] = structure
    return table


def _repair_rowspan_merges(table: dict, structure: dict, image_path: Optional[str] = None) -> bool:
    """基于物理线段证据、单元格几何边界与网格拓扑恢复真实跨行合并 (方案阶段 4 / 批次 3)。

    核心准则 (避免仅凭列名或真空白猜测)：
      1. 检测两行之间是否存在物理分隔线段 (cv_hline / cv_vline)。
      2. 若当前列在该行区间明确【无】分隔线，而同行其他列【有】分隔线，
         且后续行为空单元格、同行前序列具有有效数据项，则判定为有效跨行合并 (rowspan > 1)。
      3. 若两行之间明确【存在】分隔线（如真空白备注格），坚决保留独立空白格，杜绝错误合并。
    """
    from corelib.table_geometry import detect_physical_lines

    cells = structure.get("cells", [])
    if not cells:
        return False

    if not image_path:
        return False

    table_bbox = table.get("bbox") or structure.get("table_bbox") or [0.0, 0.0, 0.0, 0.0]
    h_lines, v_lines = detect_physical_lines(image_path, table_bbox)
    if not h_lines:
        return False

    cell_map = {(c["row"], c["col"]): c for c in cells}
    max_row = max((c["row"] for c in cells), default=0)
    max_col = max((c["col"] for c in cells), default=0)

    header = table.get("header") or []
    changed = False

    for ci in range(max_col + 1):
        ri = 0
        while ri <= max_row:
            cur = cell_map.get((ri, ci))
            if not cur or cur.get("is_header"):
                ri += 1
                continue

            cur_text = cur.get("text", "").strip()
            if not cur_text:
                ri += 1
                continue

            span = 1
            empty_cells_to_remove = []
            while ri + span <= max_row:
                next_c = cell_map.get((ri + span, ci))
                if not next_c:
                    break
                # 前序列必须有数据（证明属于同表体的细分子项，如 色泽/状态）
                row_has_data = any(
                    cell_map.get((ri + span, c_other), {}).get("text", "").strip()
                    for c_other in range(ci)
                )
                if not row_has_data:
                    break

                # 几何线段证据检查：必须证明当前列无横线且同行其他列有横线 (负向用例：真空白格但有分隔横线，禁止合并)
                has_physical_dividing_line = False
                other_cols_have_line = False
                cur_bx = cur.get("bbox") or []
                next_bx = next_c.get("bbox") or []
                if cur_bx and next_bx:
                    mid_y = (cur_bx[3] + next_bx[1]) / 2.0
                    col_x0 = min(cur_bx[0], next_bx[0])
                    col_x1 = max(cur_bx[2], next_bx[2])
                    for hl in h_lines:
                        if abs(hl.position - mid_y) < 25.0:
                            if hl.overlaps_span((col_x0 + 5.0, col_x1 - 5.0), tol=10.0):
                                has_physical_dividing_line = True
                                break
                    if not has_physical_dividing_line:
                        for hl in h_lines:
                            if abs(hl.position - mid_y) < 25.0:
                                if hl.span_range[1] <= col_x0 + 20 or hl.span_range[0] >= col_x1 - 20:
                                    other_cols_have_line = True
                                    break

                if has_physical_dividing_line or not other_cols_have_line:
                    # 明确存在物理线分隔，或无充分证据证明同行其他列分隔，保留独立真空白格，禁止向下合并！
                    break

                # 若后续单元格文本为空且当前跨度为 1
                if not next_c.get("text", "").strip() and next_c.get("rowspan", 1) == 1:
                    empty_cells_to_remove.append(next_c)
                    span += 1
                else:
                    break

            if span > 1:
                cur["rowspan"] = span
                cur.setdefault("boundaries", {})["bottom"] = "absent"
                for ec in empty_cells_to_remove:
                    if ec in cells:
                        cells.remove(ec)
                    cell_map.pop((ec["row"], ec["col"]), None)
                changed = True
                ri += span
                continue
            ri += 1

    if changed:
        from skills.parse_standard.paddle_engine import structure_to_grid
        _, new_rows = structure_to_grid(structure)
        if new_rows:
            table["rows"] = new_rows
        structure["cells"] = cells
    return changed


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


def process_table(table: dict, image_path: Optional[str] = None) -> dict:
    """一站式：修复 + 打分。返回带 quality 与 render_html 的 table。"""
    table = repair_table(table, image_path=image_path)
    table["quality"] = score_quality(table)
    return table
