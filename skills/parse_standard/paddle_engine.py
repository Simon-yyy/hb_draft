# -*- coding: utf-8 -*-
"""
PaddleOCR PP-StructureV3 引擎封装：把页面图识别结果 → 统一中间格式 JSON。

本地 GPU 引擎（RTX 3050 4GB），无需 API 额度、数据不出域。
针对 4GB 显存精简：关闭公式模型与图表识别（标准里少，省显存），
保留版面检测 + 表格识别 + 文字 OCR（这正是体检所需）。

被 parse_standard(parse.py) 的 --engine paddle 分支调用。
"""
import os
import re
import sys
from html.parser import HTMLParser


class _TableHTMLParser(HTMLParser):
    """把 PP-Structure 输出的 <table> HTML 解析成原始单元格行（含 rowspan/colspan/is_header）。

    每行 = [ {text, colspan, rowspan, is_header}, ... ]，未做合并展开。
    供 html_table_to_structure 做带坐标的合并展开。
    """
    def __init__(self):
        super().__init__()
        self.rows = []          # 每行 = [cell_dict, ...]
        self.cur_row = None
        self.cur_cell = None
        self._colspan = 1
        self._rowspan = 1
        self._is_header = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.cur_row = []
        elif tag in ("td", "th"):
            self.cur_cell = ""
            self._colspan = max(1, _safe_int(a.get("colspan", 1)))
            self._rowspan = max(1, _safe_int(a.get("rowspan", 1)))
            self._is_header = (tag == "th")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cur_cell is not None:
            text = (self.cur_cell or "").strip()
            self.cur_row.append({"text": text, "colspan": self._colspan,
                                 "rowspan": self._rowspan, "is_header": self._is_header})
            self.cur_cell = None
        elif tag == "tr" and self.cur_row is not None:
            self.rows.append(self.cur_row)
            self.cur_row = None

    def handle_data(self, data):
        if self.cur_cell is not None:
            self.cur_cell += data


def _safe_int(v, default=1):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


# 异常表格护栏：避免 Paddle 吐出超大 HTML 时在内存里展开成巨型栅格
MAX_TABLE_ROWS = 500
MAX_TABLE_COLS = 100
MAX_GRID_CELLS = 50_000


def _to_jsonable(obj):
    """把 PPStructure 预测结果转成可 JSON 传输的纯 Python 结构。"""
    try:
        import numpy as _np
    except ImportError:
        _np = None
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if _np is not None and isinstance(obj, _np.ndarray):
        return obj.tolist()
    if _np is not None and isinstance(obj, (_np.floating, _np.integer)):
        return obj.item()
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    # PaddleX Result：优先 .json / 映射接口
    if hasattr(obj, "json") and not callable(getattr(obj, "json", None)):
        try:
            return _to_jsonable(obj.json)
        except Exception:
            pass
    if hasattr(obj, "items") and callable(obj.items):
        try:
            return {str(k): _to_jsonable(v) for k, v in obj.items()}
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        try:
            return _to_jsonable(vars(obj))
        except Exception:
            pass
    return str(obj)


def html_table_to_structure(html: str, page_no: int = 0, table_bbox=None, cell_boxes=None):
    """HTML 表格 → 结构化 structure dict（M3 / 方案阶段 4）。

    返回：
      {
        "cells": [ {row, col, rowspan, colspan, text, bbox, confidence, is_header}, ... ],
        "row_count": int, "col_count": int,
        "source": "paddle_table_recognition",
        "repair_applied": []
      }

    合并单元格展开到规整栅格：每个 cell 的 (row,col) 是其左上角在栅格中的位置；
    rowspan/colspan 描述其跨度。被合并占据的位置不重复生成 cell，但栅格文本可还原。
    旧 header/rows 由 structure_to_grid 从 structure 派生，保证兼容。
    """
    p = _TableHTMLParser()
    p.feed(html or "")
    raw_rows = p.rows
    cells = []
    repair = []
    if not raw_rows:
        return {"cells": [], "row_count": 0, "col_count": 0,
                "source": "paddle_table_recognition", "repair_applied": []}

    if len(raw_rows) > MAX_TABLE_ROWS:
        repair.append(f"truncate_rows:{len(raw_rows)}->{MAX_TABLE_ROWS}")
        raw_rows = raw_rows[:MAX_TABLE_ROWS]

    # 四向满列拓扑自愈：若当前行自身单元格数已满列，则上游任何侵入到当前行的 rowspan 必然越界，截断到当前行之前
    col_count_est = max((len(r) for r in raw_rows), default=0) if raw_rows else 0
    if col_count_est > 0:
        for ri in range(1, len(raw_rows)):
            row_cells_count = sum(c.get("colspan", 1) for c in raw_rows[ri])
            if row_cells_count >= col_count_est:
                for prev_ri in range(ri):
                    for c in raw_rows[prev_ri]:
                        if c.get("rowspan", 1) > ri - prev_ri:
                            repair.append(f"truncate_overflow_rowspan_at_row:{prev_ri}->{ri - prev_ri}")
                            c["rowspan"] = ri - prev_ri

    occupied = {}        # (r,c) -> cell_ref（被某 rowspan 跨行占据）
    max_col = 0
    for ri, row in enumerate(raw_rows):
        ci = 0
        for cell in row:
            # 跳过被上方 rowspan 占据的列；列索引失控则丢弃该行剩余单元格
            guard = 0
            while (ri, ci) in occupied:
                ci += 1
                guard += 1
                if ci >= MAX_TABLE_COLS or guard > MAX_TABLE_COLS * 2:
                    break
            if ci >= MAX_TABLE_COLS:
                repair.append(f"drop_overflow_cols_at_row:{ri}")
                break
            cs = min(max(1, cell["colspan"]), 50)
            rs = min(max(1, cell["rowspan"]), 50)
            if ci + cs > MAX_TABLE_COLS:
                cs = max(1, MAX_TABLE_COLS - ci)
            cells.append({
                "row": ri, "col": ci,
                "rowspan": rs, "colspan": cs,
                "text": cell["text"], "bbox": None,
                "confidence": None,
                "is_header": cell["is_header"],
            })
            # 标记被此 cell 跨行/跨列占据的位置
            for rr in range(rs):
                for cc in range(cs):
                    if rr == 0 and cc == 0:
                        continue
                    occupied[(ri + rr, ci + cc)] = cell["text"]
            ci += cs
            max_col = max(max_col, ci)
    row_count = len(raw_rows)
    col_count = min(max_col, MAX_TABLE_COLS)

    # 填充单元格几何坐标：优先接入真实 cell_box_list，或由 table_bbox 栅格映射
    t_bx = _bbox(table_bbox) if table_bbox else None
    if cell_boxes and len(cell_boxes) == len(cells):
        for i, c in enumerate(cells):
            try:
                c["bbox"] = _bbox(cell_boxes[i])
                c["bbox_source"] = "detected"
            except Exception:
                pass
    elif t_bx and row_count > 0 and col_count > 0:
        bw = max(0.0, t_bx[2] - t_bx[0])
        bh = max(0.0, t_bx[3] - t_bx[1])
        for c in cells:
            if not c.get("bbox"):
                c["bbox"] = [
                    round(t_bx[0] + (c["col"] / col_count) * bw, 2),
                    round(t_bx[1] + (c["row"] / row_count) * bh, 2),
                    round(t_bx[0] + ((c["col"] + c["colspan"]) / col_count) * bw, 2),
                    round(t_bx[1] + ((c["row"] + c["rowspan"]) / row_count) * bh, 2),
                ]
                c["bbox_source"] = "estimated"

    return {"cells": cells, "row_count": row_count, "col_count": col_count,
            "source": "paddle_table_recognition", "repair_applied": repair,
            "page": page_no, "table_bbox": t_bx}


def structure_to_grid(structure):
    """把 structure.cells 还原成规整二维网格 [[text,...],...]（合并单元格已展开）。

    返回 (header_list, rows_list)。被合并占据的位置填入源单元格文本。
    """
    cells = structure.get("cells", []) if structure else []
    if not cells:
        return [], []
    row_count = int(structure.get("row_count") or (max(c["row"] for c in cells) + 1))
    col_count = int(structure.get("col_count") or (max(c["col"] for c in cells) + 1))
    row_count = max(0, min(row_count, MAX_TABLE_ROWS))
    col_count = max(0, min(col_count, MAX_TABLE_COLS))
    if row_count * col_count > MAX_GRID_CELLS or row_count == 0 or col_count == 0:
        # 异常巨大栅格直接放弃展开，避免内存爆炸
        return [], []
    grid = [[""] * col_count for _ in range(row_count)]
    for c in cells:
        r, col = int(c["row"]), int(c["col"])
        rs = min(max(1, int(c.get("rowspan") or 1)), 50)
        cs = min(max(1, int(c.get("colspan") or 1)), 50)
        text = c["text"]
        for rr in range(rs):
            for cc in range(cs):
                rr2, cc2 = r + rr, col + cc
                if 0 <= rr2 < row_count and 0 <= cc2 < col_count:
                    grid[rr2][cc2] = text
    header = grid[0] if grid else []
    body = grid[1:] if len(grid) > 1 else []
    return header, body


def html_table_to_grid(html: str):
    """HTML 表格 → (header_list, rows_list)。展开合并单元格。

    兼容旧调用：内部走 html_table_to_structure 再 structure_to_grid。
    （修复：旧实现的 while-True 展开存在死循环与错位 bug，已弃用。）
    """
    structure = html_table_to_structure(html or "")
    return structure_to_grid(structure)


def page_result_to_blocks(r0: dict, page_no: int):
    """把单页 PPStructureV3 结果转成 blocks（完整保留 bbox、原始标签与阅读顺序）。"""
    blocks = []

    # 版面框：按 y 坐标排序（从上到下阅读顺序）
    ld = r0.get("layout_det_res") or {}
    boxes = ld.get("boxes", [])
    ocr_texts = (r0.get("overall_ocr_res") or {}).get("rec_texts", [])
    ocr_polys = (r0.get("overall_ocr_res") or {}).get("rec_polys", [])

    # 给每个版面框匹配其内部文字（按框坐标包含关系）
    def texts_in_box(bbox, polys, texts):
        x1, y1, x2, y2 = _bbox(bbox)
        out = []
        for poly, t in zip(polys, texts):
            # poly 可能是 numpy 数组 [[x,y],...] 或 [x1,y1,x2,y2]
            try:
                import numpy as _np
                pa = _np.asarray(poly)
                if pa.ndim == 2 and pa.shape[1] >= 2:  # 多边形点
                    px = float(pa[:, 0].mean()); py = float(pa[:, 1].mean())
                elif pa.ndim == 1 and pa.shape[0] >= 4:  # [x1,y1,x2,y2]
                    px = float((pa[0] + pa[2]) / 2); py = float((pa[1] + pa[3]) / 2)
                else:
                    continue
            except Exception:
                continue
            if x1 - 5 <= px <= x2 + 5 and y1 - 5 <= py <= y2 + 5:
                out.append(t)
        return out

    for b in sorted(boxes, key=lambda x: _bbox(x.get("coordinate", []))[1]):
        label = b.get("label", "")
        bbox = b.get("coordinate", [])
        bx = _bbox(bbox)
        inside = texts_in_box(bbox, ocr_polys, ocr_texts)
        text = " ".join(inside).strip()
        if label in ("paragraph_title", "title"):
            num, title_text = _split_heading_number(text)
            may_trunc = len(title_text) <= 4 and not re.search(r"[，。：；,\.]", title_text)
            blocks.append({"type": "heading", "number": num, "text": title_text,
                           "level": (num.count(".") + 1) if num else 1, "page": page_no,
                           "bbox": bx, "raw_label": label,
                           "title_may_be_truncated": may_trunc})
        elif label == "table":
            blocks.append({"type": "_table_placeholder", "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("figure", "image", "chart"):
            blocks.append({"type": "figure", "title": "", "caption": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("figure_title", "table_title", "chart_title"):
            ttype = "table_title" if text.startswith("表") else ("figure_title" if text.startswith("图") else label)
            blocks.append({"type": "_caption", "caption_type": ttype, "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("text", "number"):
            if text:
                blocks.append({"type": "paragraph", "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("header", "footer"):
            blocks.append({"type": label, "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("footnote", "reference", "doc_reference"):
            blocks.append({"type": "footnote", "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        elif label in ("formula", "equation"):
            kind = "inline" if (bx[2] - bx[0] < 120 and bx[3] - bx[1] < 40) else "display"
            blocks.append({"type": "formula", "text": text, "page": page_no, "bbox": bx, "raw_label": label, "kind": kind})
        elif label in ("formula_number", "equation_number"):
            blocks.append({"type": "_formula_number", "text": text, "page": page_no, "bbox": bx, "raw_label": label})
        else:
            if text:
                blocks.append({"type": "unrecognized", "text": text, "page": page_no, "bbox": bx, "raw_label": label})

    # 公式编号与同水平行公式主体关联 (G-04, SP-01)
    formula_num_blocks = [b for b in blocks if b.get("type") == "_formula_number"]
    formula_blocks = [b for b in blocks if b.get("type") == "formula"]

    # 构建所有候选配对 (dy, dx, fi, fni)
    cand_pairs = []
    for fi, f_blk in enumerate(formula_blocks):
        fb = f_blk.get("bbox") or [0, 0, 0, 0]
        # 跳过过小的行内变量/化学式块，避免误占式号
        if f_blk.get("kind") == "inline" and (fb[2] - fb[0] < 120 and fb[3] - fb[1] < 40):
            continue
        cy_f = (fb[1] + fb[3]) / 2.0
        h_f = max(20.0, fb[3] - fb[1])
        for fni, fn_blk in enumerate(formula_num_blocks):
            fnb = fn_blk.get("bbox") or [0, 0, 0, 0]
            cy_fn = (fnb[1] + fnb[3]) / 2.0
            dy = abs(cy_f - cy_fn)
            if dy <= max(h_f * 1.5, 45.0):
                # 排除位于公式左侧的编号（按排版规范，公式编号均位于公式右端）(SP-01)
                if fnb[0] < fb[0] - 10.0:
                    continue
                dx = fnb[0] - fb[2]
                if dx < 0:
                    dx = abs(dx) * 1.5
                cand_pairs.append((dy, dx, fi, fni))

    # 优先垂直距离最小者，其次水平间距合理者
    cand_pairs.sort(key=lambda item: (item[0], item[1]))

    COMMON_UNITS = {"g", "mg", "kg", "ml", "l", "mol", "mmol", "cm", "mm", "m", "nm", "kpa", "pa", "mpa", "%"}

    def is_valid_formula_number(num_str: str) -> bool:
        if not num_str:
            return False
        clean = num_str.strip().lower()
        if clean in COMMON_UNITS:
            return False
        # 必须含有至少一个数字（如 1, A.1, 1.1），单个字母或无数字单位禁止当作式号 (SP-04)
        if not re.search(r"\d", clean):
            return False
        return True

    used_formulas = set()
    used_fnums = set()
    used_clean_nums = set()
    for dy, dx, fi, fni in cand_pairs:
        if fi in used_formulas or fni in used_fnums:
            continue
        fn_blk = formula_num_blocks[fni]
        raw_fn_text = fn_blk.get("text", "")
        m_num = re.search(r"([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)", raw_fn_text)
        clean_num = m_num.group(1).replace(" ", "") if m_num else raw_fn_text.strip("（）()")
        if clean_num.startswith("."):
            clean_num = f"A{clean_num}"
        if not is_valid_formula_number(clean_num):
            continue
        if clean_num in used_clean_nums:
            # SP-03: 一个编号不能无依据地绑定多个独立主体
            continue

        used_formulas.add(fi)
        used_fnums.add(fni)
        used_clean_nums.add(clean_num)
        f_blk = formula_blocks[fi]
        f_blk["formula_num"] = clean_num
        f_blk["kind"] = "display"
        if not f_blk.get("title"):
            f_blk["title"] = f"式（{clean_num}）"

    # 未匹配到公式主体的孤立编号块：保留为待核公式块，杜绝静默删除 (SP-01, SP-04)
    for fni, fn_blk in enumerate(formula_num_blocks):
        if fni not in used_fnums:
            raw_fn_text = fn_blk.get("text", "")
            m_num = re.search(r"([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)", raw_fn_text)
            clean_num = m_num.group(1).replace(" ", "") if m_num else raw_fn_text.strip("（）()")
            if clean_num.startswith("."):
                clean_num = f"A{clean_num}"
            if not is_valid_formula_number(clean_num):
                # 单位 (g) 等不按编号格式处理，转为普通文本段落或丢弃
                fn_blk["type"] = "paragraph"
                continue
            fn_blk["type"] = "formula"
            fn_blk["formula_num"] = clean_num
            fn_blk["kind"] = "display"
            if not fn_blk.get("title"):
                fn_blk["title"] = f"式（{clean_num}）"
            fn_blk["status"] = "pending_review"

    def _extract_tr_info(tr_item):
        tr = tr_item.get("res", tr_item) if isinstance(tr_item, dict) else {}
        tr_box = tr.get("bbox") or tr_item.get("bbox")
        if not (tr_box and len(tr_box) >= 4 and any(tr_box)):
            cboxes = tr.get("cell_box_list")
            if cboxes is not None and len(cboxes) > 0:
                try:
                    import numpy as _np
                    carr = _np.asarray(cboxes)
                    if carr.ndim == 2 and carr.shape[1] >= 4:
                        tr_box = [float(carr[:, 0].min()), float(carr[:, 1].min()),
                                  float(carr[:, 2].max()), float(carr[:, 3].max())]
                except Exception:
                    pass
        if not (tr_box and len(tr_box) >= 4 and any(tr_box)):
            rec_boxes = (tr.get("table_ocr_pred") or {}).get("rec_boxes") or []
            if rec_boxes:
                try:
                    import numpy as _np
                    r_pts = []
                    for rb in rec_boxes:
                        pa = _np.asarray(rb)
                        if pa.ndim == 2 and pa.shape[1] >= 2:
                            r_pts.append([pa[:, 0].min(), pa[:, 1].min(), pa[:, 0].max(), pa[:, 1].max()])
                        elif pa.ndim == 1 and pa.shape[0] >= 4:
                            r_pts.append([pa[0], pa[1], pa[2], pa[3]])
                    if r_pts:
                        rarr = _np.asarray(r_pts)
                        tr_box = [float(rarr[:, 0].min()), float(rarr[:, 1].min()),
                                  float(rarr[:, 2].max()), float(rarr[:, 3].max())]
                except Exception:
                    pass

        texts = []
        rec_texts = (tr.get("table_ocr_pred") or {}).get("rec_texts") or []
        if rec_texts:
            texts.extend([str(t) for t in rec_texts if t])
        html = tr.get("pred_html") or ""
        if html:
            clean_html = re.sub(r"<[^>]+>", " ", html)
            texts.append(clean_html)
        full_text = " ".join(texts)
        return tr_box, full_text, tr

    def _char_overlap(s1: str, s2: str) -> float:
        if not s1 or not s2:
            return 0.0
        chars1 = set(c for c in s1 if '\u4e00' <= c <= '\u9fff' or c.isalnum())
        chars2 = set(c for c in s2 if '\u4e00' <= c <= '\u9fff' or c.isalnum())
        if not chars1 or not chars2:
            return 0.0
        inter = len(chars1 & chars2)
        union = len(chars1 | chars2)
        return inter / union if union > 0 else 0.0

    def _calc_box_iou(b1, b2) -> float:
        if not (b1 and b2 and len(b1) >= 4 and len(b2) >= 4):
            return 0.0
        x0 = max(float(b1[0]), float(b2[0]))
        y0 = max(float(b1[1]), float(b2[1]))
        x1 = min(float(b1[2]), float(b2[2]))
        y1 = min(float(b1[3]), float(b2[3]))
        inter_w = max(0.0, x1 - x0)
        inter_h = max(0.0, y1 - y0)
        inter = inter_w * inter_h
        if inter <= 0:
            return 0.0
        area1 = max(0.0, float(b1[2]) - float(b1[0])) * max(0.0, float(b1[3]) - float(b1[1]))
        area2 = max(0.0, float(b2[2]) - float(b2[0])) * max(0.0, float(b2[3]) - float(b2[1]))
        union = area1 + area2 - inter
        return inter / union if union > 0 else 0.0

    # 表格内容：优先按空间几何与文本语义重合匹配 table_results 与 placeholder（杜绝倒置与乱序错配）
    table_results = r0.get("table_res_list") or []
    used_tr_indices = set()
    table_placeholders = [blk for blk in blocks if blk.get("type") == "_table_placeholder"]

    for blk_i, blk in enumerate(table_placeholders):
        b_box = blk.get("bbox") or [0, 0, 0, 0]
        b_text = blk.get("text", "")
        cy_b = (b_box[1] + b_box[3]) / 2.0
        cx_b = (b_box[0] + b_box[2]) / 2.0

        best_tr_idx = None
        best_score = -1e9

        for tr_i, tr_item in enumerate(table_results):
            if tr_i in used_tr_indices:
                continue
            tr_box, tr_text, tr = _extract_tr_info(tr_item)

            geom_score = 0.0
            if tr_box and len(tr_box) >= 4 and any(tr_box):
                cy_tr = (tr_box[1] + tr_box[3]) / 2.0
                cx_tr = (tr_box[0] + tr_box[2]) / 2.0
                dist = abs(cy_tr - cy_b) + abs(cx_tr - cx_b) * 0.5
                iou = _calc_box_iou(b_box, tr_box)
                # 强几何空间约束：以 IoU 为首要判定准则，无重合时施加距离惩罚 (SP-02)
                geom_score = (iou * 50000.0) + (2000.0 - dist * 10.0)

            # 文本重合相似度（字符级 Jaccard）：权重 500.0，杜绝单行噪点覆盖明确物理空间 (SP-02)
            lex_score = _char_overlap(b_text, tr_text) * 500.0
            score = geom_score + lex_score
            if score > best_score:
                best_score = score
                best_tr_idx = tr_i

        # 若无有效坐标匹配，回退至下一个未使用的 tr
        if best_tr_idx is None:
            for tr_i in range(len(table_results)):
                if tr_i not in used_tr_indices:
                    best_tr_idx = tr_i
                    break

        if best_tr_idx is not None:
            used_tr_indices.add(best_tr_idx)
            tr = table_results[best_tr_idx].get("res", table_results[best_tr_idx]) if isinstance(table_results[best_tr_idx], dict) else {}
            html = tr.get("pred_html", "")
            cell_boxes = _to_jsonable(tr.get("cell_box_list"))
            structure = html_table_to_structure(html, page_no, blk.get("bbox"), cell_boxes=cell_boxes)
            header, rows = structure_to_grid(structure)
            tbl_id = f"p{page_no:04d}_t{blk_i + 1}"
            blk.update({
                "type": "table", "id": tbl_id, "title": "", "header": header, "rows": rows,
                "structure": structure, "bbox": blk.get("bbox"), "raw_html": html,
                "cell_box_list": cell_boxes,
                "is_continued": False
            })

    # 兜底：未被 placeholder 占住的表格结果也补上
    for tr_i, tr_item in enumerate(table_results):
        if tr_i not in used_tr_indices:
            tr = tr_item.get("res", tr_item) if isinstance(tr_item, dict) else {}
            html = tr.get("pred_html", "")
            cell_boxes = _to_jsonable(tr.get("cell_box_list"))
            structure = html_table_to_structure(html, page_no, None, cell_boxes=cell_boxes)
            header, rows = structure_to_grid(structure)
            tbl_id = f"p{page_no:04d}_t{len(table_placeholders) + tr_i + 1}"
            blocks.append({
                "type": "table", "id": tbl_id, "title": "", "header": header, "rows": rows,
                "structure": structure, "raw_html": html, "cell_box_list": cell_boxes,
                "is_continued": False, "page": page_no, "bbox": [0.0, 0.0, 0.0, 0.0]
            })

    # 题注回填（M3 改进）：按 bbox 空间距离及垂直方位匹配最近的表/图
    captions = [b for b in blocks if b.get("type") == "_caption"]
    tables = [b for b in blocks if b.get("type") == "table"]
    figures = [b for b in blocks if b.get("type") == "figure"]

    for cap in captions:
        ctype = cap.get("caption_type")
        cap_text = cap.get("text", "").strip()
        cap_bbox = cap.get("bbox") or [0, 0, 0, 0]
        candidates = tables if ctype == "table_title" else (figures if ctype == "figure_title" else [])
        if not candidates:
            continue

        def _dist(tblk):
            tb = tblk.get("bbox") or [0, 0, 0, 0]
            cx_cap = (cap_bbox[0] + cap_bbox[2]) / 2.0
            cx_t = (tb[0] + tb[2]) / 2.0

            if ctype == "table_title":
                # 表格题注位于表格正上方：cap 底部到 table 顶部的净垂直距离
                cap_bottom = cap_bbox[3]
                table_top = tb[1]
                if cap_bottom > table_top + 20.0:
                    v_dist = 5000.0 + (cap_bottom - table_top) * 2.0
                else:
                    v_dist = abs(table_top - cap_bottom)
            else:
                cy_cap = (cap_bbox[1] + cap_bbox[3]) / 2.0
                cy_t = (tb[1] + tb[3]) / 2.0
                v_dist = abs(cy_cap - cy_t)

            total = v_dist + abs(cx_cap - cx_t) * 0.5
            m_tnum = re.search(r"表\s*(\d+)", cap_text)
            if m_tnum and ctype == "table_title":
                t_expected_idx = int(m_tnum.group(1)) - 1
                if 0 <= t_expected_idx < len(candidates) and candidates[t_expected_idx] is tblk:
                    total -= 3000.0
            return total

        best = min(candidates, key=_dist)
        if not best.get("title") or _dist(best) < 2000.0:
            best["title"] = cap_text

    # 兜底：若有表格仍无标题，扫描表格上方 150pt 范围内的 OCR 文本行恢复表题 (如 表1感官要求)
    for tblk in tables:
        if not tblk.get("title"):
            tb = tblk.get("bbox") or [0, 0, 0, 0]
            table_top = tb[1]
            best_cand_text = ""
            min_dy = 999999.0
            for poly, t in zip(ocr_polys, ocr_texts):
                t_str = str(t).strip()
                if not re.match(r"^表\s*\d+", t_str):
                    continue
                try:
                    import numpy as _np
                    pa = _np.asarray(poly)
                    if pa.ndim == 2 and pa.shape[1] >= 2:
                        cy = float(pa[:, 1].mean())
                    elif pa.ndim == 1 and pa.shape[0] >= 4:
                        cy = float((pa[1] + pa[3]) / 2.0)
                    else:
                        continue
                except Exception:
                    continue
                if table_top - 150.0 <= cy <= table_top + 10.0:
                    dy = abs(table_top - cy)
                    if dy < min_dy:
                        min_dy = dy
                        best_cand_text = t_str
            if best_cand_text:
                tblk["title"] = best_cand_text

    # 续表判定：根据最终表题重新判断（题注回填后才准确）
    for b in blocks:
        if b.get("type") == "table":
            title = b.get("title", "")
            b["is_continued"] = bool(re.match(r".*[（(]\s*续\s*[)）]", title) or
                                     "续表" in title or
                                     re.match(r".*[（(]\s*续\s*表", title))

    # 清理 placeholder / caption / formula_number（已回填）
    blocks = [b for b in blocks if b.get("type") not in ("_table_placeholder", "_caption", "_formula_number")]
    return blocks


def _bbox(coordinate):
    """coordinate 可能是 [x1,y1,x2,y2] 或 numpy 数组，统一返回 [x1,y1,x2,y2]。"""
    try:
        import numpy as _np
        c = [float(x) for x in list(_np.asarray(coordinate).ravel())]
    except (TypeError, ValueError):
        return [0, 0, 0, 0]
    if len(c) >= 4:
        return [c[0], c[1], c[2], c[3]]
    return [0, 0, 0, 0]


def _split_heading_number(text):
    """从标题文本切出 (章节号, 标题)。
    支持全角数字（OCR 常见）。例 '6.2.2.3要素的选择' -> ('6.2.2.3','要素的选择')。"""
    import re
    # 全角→半角数字
    fullwidth = "０１２３４５６７８９．"
    halfwidth = "0123456789."
    trans = str.maketrans(fullwidth, halfwidth)
    t = text.translate(trans).strip()
    m = re.match(r"^(\d+(?:\.\d+)*)\s*[.．、]?\s*(.+)$", t)
    if m:
        return m.group(1), m.group(2).strip()
    return "", text.strip()


_LOCAL_ENGINE = None


def _to_jsonable(obj):
    """把 PPStructure 预测结果转成可 JSON 传输的纯 Python 结构。"""
    try:
        import numpy as _np
    except ImportError:
        _np = None
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if _np is not None and isinstance(obj, _np.ndarray):
        return obj.tolist()
    if _np is not None and isinstance(obj, (_np.floating, _np.integer)):
        return obj.item()
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    # PaddleX Result：优先 .json / 映射接口
    if hasattr(obj, "json") and not callable(getattr(obj, "json", None)):
        try:
            return _to_jsonable(obj.json)
        except Exception:
            pass
    if hasattr(obj, "items") and callable(obj.items):
        try:
            return {str(k): _to_jsonable(v) for k, v in obj.items()}
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        try:
            return _to_jsonable(vars(obj))
        except Exception:
            pass
    return str(obj)


class HttpOcrEngine:
    """调用常驻 OCR 服务的轻量客户端，接口兼容 engine.predict(path)->[r0]。

    支持多个 URL（逗号分隔或 list）：每页按 inflight/busy 选更空闲的服务，
    避免整本文档绑死在一张卡上。
    """

    def __init__(self, base_url, timeout: float = 600.0):
        if isinstance(base_url, (list, tuple)):
            urls = [str(u).strip().rstrip("/") for u in base_url if str(u).strip()]
        else:
            urls = [u.strip().rstrip("/") for u in str(base_url).split(",") if u.strip()]
        if not urls:
            raise ValueError("HttpOcrEngine: empty URL list")
        self.urls = urls
        self.base_url = urls[0]  # 兼容旧日志/封面补扫等读 base_url 的代码
        self.timeout = timeout
        self._rr = 0
        self._pick_lock = __import__("threading").Lock()

    def _health(self, url: str) -> dict:
        import json
        import urllib.request

        try:
            with urllib.request.urlopen(url + "/health", timeout=0.35) as resp:
                if resp.status != 200:
                    return {"ready": False, "busy": True, "inflight": 10**6}
                data = json.loads(resp.read().decode("utf-8"))
                return {
                    "ready": bool(data.get("ready") or data.get("ok")),
                    "busy": bool(data.get("busy", False)),
                    "inflight": int(data.get("inflight") or 0),
                }
        except Exception:
            # 超时多半是该卡正在推理（GIL/忙），当作很忙而不是宕机
            return {"ready": True, "busy": True, "inflight": 10**5}

    def _pick_url(self) -> str:
        if len(self.urls) == 1:
            return self.urls[0]
        scored = []
        for i, u in enumerate(self.urls):
            st = self._health(u)
            scored.append((
                int(st.get("inflight") or 0),
                1 if st.get("busy") else 0,
                i,  # 稳定次序，再配合 rr 打散
                u,
            ))
        scored.sort()
        # 若前两名同样闲，用轮询打散，避免永远选 urls[0]
        if len(scored) >= 2 and scored[0][0] == scored[1][0] and scored[0][1] == scored[1][1]:
            with self._pick_lock:
                self._rr += 1
                return self.urls[self._rr % len(self.urls)]
        return scored[0][3]

    def predict(self, image_path: str):
        import json
        import urllib.error
        import urllib.request

        url = self._pick_url()
        payload = json.dumps({"image_path": os.path.abspath(image_path)}).encode("utf-8")
        req = urllib.request.Request(
            url + "/v1/predict",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            raise RuntimeError(f"OCR service HTTP {e.code}: {body[:500]}") from e
        except Exception as e:
            # 单卡失败时尝试另一张（若有）
            others = [u for u in self.urls if u != url]
            if not others:
                raise RuntimeError(f"OCR service call failed ({url}): {e}") from e
            alt = others[0]
            try:
                req2 = urllib.request.Request(
                    alt + "/v1/predict",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                url = alt
            except Exception as e2:
                raise RuntimeError(
                    f"OCR service call failed ({url} then {alt}): {e}; {e2}"
                ) from e2
        if not data.get("ok"):
            raise RuntimeError(f"OCR service error ({url}): {data.get('error') or data}")
        return [data["result"]]


def make_local_engine():
    """本进程内加载 PPStructureV3（真正单例）。供 OCR 常驻服务使用。"""
    global _LOCAL_ENGINE
    if _LOCAL_ENGINE is not None:
        return _LOCAL_ENGINE
    import paddle
    proj_models = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "models",
        "official_models",
    )
    if os.path.isdir(proj_models):
        os.environ["PADDLE_PDX_OFFICIAL_HOME"] = os.path.dirname(proj_models)
    paddle.set_device("gpu")
    from paddleocr import PPStructureV3
    _LOCAL_ENGINE = PPStructureV3(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_formula_recognition=False,
        use_chart_recognition=False,
        use_table_recognition=True,
        lang="ch",
    )
    return _LOCAL_ENGINE


_LIGHT_ENGINE = None


class LightOcrEngine:
    """轻量 PaddleOCR（仅检测+识别），供封面日期等高频小图补扫。

    默认 PP-OCRv4_mobile：本环境默认 PP-OCRv5/v6 加载会触发 strides 属性错误。
    """

    def __init__(self):
        import paddle
        from paddleocr import PaddleOCR

        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        paddle.set_device("gpu")
        self._ocr = PaddleOCR(
            lang="ch",
            ocr_version="PP-OCRv4",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

    @staticmethod
    def _unwrap_result(item) -> dict:
        if item is None:
            return {}
        if hasattr(item, "json"):
            try:
                j = item.json
                item = j() if callable(j) else j
            except Exception:
                pass
        if hasattr(item, "keys") and not isinstance(item, dict):
            try:
                item = dict(item)
            except Exception:
                return {}
        if not isinstance(item, dict):
            return {}
        # paddlex OCRResult.json → {"res": {...}}
        inner = item.get("res")
        if isinstance(inner, dict) and (
            "rec_texts" in inner or "dt_polys" in inner or "overall_ocr_res" in inner
        ):
            return inner
        return item

    def predict(self, image_path: str):
        raw = self._ocr.predict(image_path)
        # paddleocr 3.x: list[OCRResult] 或 list[dict]
        item = raw[0] if isinstance(raw, list) and raw else raw
        item = self._unwrap_result(item)
        texts = list(item.get("rec_texts") or [])
        polys = list(item.get("rec_polys") or item.get("dt_polys") or [])
        # 兼容旧 ocr() 返回格式
        if not texts and isinstance(raw, list) and raw and isinstance(raw[0], list):
            texts, polys = [], []
            for line in raw[0]:
                if not line or len(line) < 2:
                    continue
                poly, tr = line[0], line[1]
                t = tr[0] if isinstance(tr, (list, tuple)) else str(tr)
                if t:
                    texts.append(t)
                    polys.append(poly)
        angles = item.get("textline_orientation_angles")
        if not isinstance(angles, list) or len(angles) != len(texts):
            angles = [0.0] * len(texts)
        return [
            {
                "overall_ocr_res": {
                    "rec_texts": texts,
                    "rec_polys": polys,
                    "textline_orientation_angles": angles,
                }
            }
        ]


def make_light_local_engine():
    """本进程轻量 OCR 单例（封面日期补跑等）。"""
    global _LIGHT_ENGINE
    if _LIGHT_ENGINE is not None:
        return _LIGHT_ENGINE
    proj_models = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "models",
        "official_models",
    )
    if os.path.isdir(proj_models):
        os.environ["PADDLE_PDX_OFFICIAL_HOME"] = os.path.dirname(proj_models)
    print("[paddle] load light PaddleOCR (local GPU)", flush=True)
    _LIGHT_ENGINE = LightOcrEngine()
    return _LIGHT_ENGINE


def make_engine():
    """构造 OCR 引擎。

    - OCR_HTTP_URLS / OCR_HTTP_URL：常驻服务（可多地址逗号分隔，按页负载均衡）
    - 若 OCR_HTTP_FORCE=1 且未设 URL：直接报错，避免误加载本进程模型打爆显存
    - 否则本进程加载 PPStructureV3（真正单例）
    """
    urls = (os.environ.get("OCR_HTTP_URLS") or os.environ.get("OCR_HTTP_URL") or "").strip()
    if urls:
        print(f"[paddle] use OCR service(s): {urls}", flush=True)
        return HttpOcrEngine(urls)
    force = (os.environ.get("OCR_HTTP_FORCE") or "").strip().lower() in {"1", "true", "yes"}
    if force:
        raise RuntimeError(
            "OCR_HTTP_FORCE=1 但未设置 OCR_HTTP_URL/OCR_HTTP_URLS，拒绝本进程加载 PP-StructureV3"
        )
    return make_local_engine()


def _enhance_formulas_with_model(blocks, r0: dict, image_path: str, page_no: int, formula_recognizer):
    """使用专用离线模型对公式区域进行高精度重识别，并补充公式编号与变量 (方案阶段 2、3)。"""
    if not formula_recognizer or not formula_recognizer.is_available():
        return
    if not image_path or not os.path.isfile(image_path):
        return

    import time
    from PIL import Image

    oo = r0.get("overall_ocr_res") or {}
    ocr_texts = oo.get("rec_texts", [])
    ocr_polys = oo.get("rec_polys", [])

    # 优先使用 raw 原始页面图像进行公式裁剪，避免二值化或形态学腐蚀破坏细小下标（如 m_6）(方案 4.3 动作 5)
    source_crop_img = image_path
    raw_cand = image_path.replace("/ocr_input/", "/raw/")
    if os.path.isfile(raw_cand):
        source_crop_img = raw_cand

    try:
        with Image.open(source_crop_img) as im:
            im_w, im_h = im.size

            # 记录已使用的公式编号，确保编号唯一性 (SP-03)
            used_formula_nums = set()
            for b in blocks:
                if b.get("type") == "formula" and b.get("formula_num"):
                    used_formula_nums.add(b.get("formula_num"))

            COMMON_UNITS = {"g", "mg", "kg", "ml", "l", "mol", "mmol", "cm", "mm", "m", "nm", "kpa", "pa", "mpa", "%"}

            def is_valid_fn(num_str: str) -> bool:
                if not num_str:
                    return False
                cl = num_str.strip().lower()
                if cl in COMMON_UNITS or not re.search(r"\d", cl):
                    return False
                return True

            # 先清理小尺寸行内块上的 formula_num 和 title（避免行内化学式/变量误占式号）
            for blk in blocks:
                if blk.get("type") == "formula":
                    bx = blk.get("bbox") or [0, 0, 0, 0]
                    txt = blk.get("text") or ""
                    if (bx[2] - bx[0] < 120 and bx[3] - bx[1] < 40) and "=" not in txt and r"\frac" not in txt:
                        # SP-04: 孤立待核式号块 (如 (A.6)) 保留对象身份，不清除 formula_num
                        if blk.get("formula_num") and (
                            blk.get("status") == "pending_review"
                            or blk.get("raw_label") in ("formula_number", "equation_number")
                        ):
                            continue
                        fn = blk.pop("formula_num", None)
                        if fn in used_formula_nums:
                            used_formula_nums.remove(fn)
                        blk["kind"] = "inline"
                        blk.pop("title", None)

            for idx, blk in enumerate(blocks):
                if blk.get("type") != "formula":
                    continue
                bbox = blk.get("bbox") or [0, 0, 0, 0]
                x0, y0, x1, y1 = bbox
                if x1 <= x0 or y1 <= y0:
                    continue
                is_inline = (x1 - x0 < 120 and y1 - y0 < 40) and "=" not in (blk.get("text") or "") and r"\frac" not in (blk.get("text") or "")

                # 若缺少编号且不是行内小符号，尝试在右侧横向区域寻找式号
                if not blk.get("formula_num") and not is_inline:
                    cy = (y0 + y1) / 2.0
                    for poly, t in zip(ocr_polys, ocr_texts):
                        try:
                            import numpy as _np
                            pa = _np.asarray(poly)
                            px = float(pa[:, 0].mean()) if pa.ndim == 2 else float((pa[0] + pa[2]) / 2)
                            py = float(pa[:, 1].mean()) if pa.ndim == 2 else float((pa[1] + pa[3]) / 2)
                            if px > x1 - 10 and abs(py - cy) < 40:
                                m_fn = re.search(r"[（(]\s*([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)\s*[)）]", t)
                                if m_fn:
                                    clean_fn = m_fn.group(1).replace(" ", "")
                                    if clean_fn.startswith("."):
                                        clean_fn = f"A{clean_fn}"
                                    if is_valid_fn(clean_fn) and clean_fn not in used_formula_nums:
                                        blk["formula_num"] = clean_fn
                                        blk["kind"] = "display"
                                        used_formula_nums.add(clean_fn)
                                        if not blk.get("title"):
                                            blk["title"] = f"式（{clean_fn}）"
                                        break
                        except Exception:
                            continue

                # 若仍无编号且不是行内小符号，查找前驱文本中的 "按式 (X) 计算"
                if not blk.get("formula_num") and not is_inline:
                    for back_i in range(1, min(6, idx + 1)):
                        prev_blk = blocks[idx - back_i]
                        prev_txt = prev_blk.get("text", "")
                        m_guide = re.search(r"按式\s*[（(]?\s*([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)\s*[)）]?\s*计算", prev_txt)
                        if m_guide:
                            clean_fn = m_guide.group(1).replace(" ", "")
                            if clean_fn.startswith("."):
                                clean_fn = f"A{clean_fn}"
                            if is_valid_fn(clean_fn) and clean_fn not in used_formula_nums:
                                blk["formula_num"] = clean_fn
                                blk["kind"] = "display"
                                used_formula_nums.add(clean_fn)
                                if not blk.get("title"):
                                    blk["title"] = f"式（{clean_fn}）"
                                break

                pad = 6
                cx0 = max(0, int(round(x0)) - pad)
                cy0 = max(0, int(round(y0)) - pad)
                cx1 = min(im_w, int(round(x1)) + pad)
                cy1 = min(im_h, int(round(y1)) + pad)
                if cx1 - cx0 < 5 or cy1 - cy0 < 5:
                    continue

                crop_im = im.crop((cx0, cy0, cx1, cy1))
                crop_tmp = f"/tmp/formula_crop_p{page_no}_{idx}_{int(time.time()*1000)%1000000}.png"
                crop_im.save(crop_tmp)
                try:
                    rec = formula_recognizer.predict(crop_tmp)
                    if rec.get("recognition_status") == "succeeded":
                        blk["expression"] = rec.get("expression") or blk.get("text", "")
                        blk["latex_raw"] = rec.get("latex_raw")
                        blk["recognition_status"] = "succeeded"
                        blk["confidence"] = rec.get("confidence")
                        blk["recognizer"] = rec.get("recognizer")
                        blk["source_transform"] = {
                            "crop_box": [cx0, cy0, cx1, cy1],
                            "source_image": source_crop_img,
                            "image_size": [im_w, im_h],
                        }
                        if rec.get("expression"):
                            blk["text"] = rec["expression"]
                    else:
                        blk["recognition_status"] = rec.get("recognition_status", "failed")
                        if rec.get("error"):
                            blk["status"] = "needs_review"
                finally:
                    if os.path.isfile(crop_tmp):
                        try:
                            os.remove(crop_tmp)
                        except OSError:
                            pass
    except Exception as e:
        print(f"[paddle][warn] 公式增强异常 (P{page_no}): {e}", file=sys.stderr)


def parse_page(engine, image_path: str, page_no: int, formula_recognizer=None) -> dict:
    """识别单页 → {page, blocks, raw_ocr_boxes, is_cover, is_toc}。
    raw_ocr_boxes 保留每个文字框的 {text, cx, cy, angle}，供水印检测使用。"""
    try:
        res = engine.predict(image_path)
        r0 = res[0]
        blocks = page_result_to_blocks(r0, page_no)
        if formula_recognizer and formula_recognizer.is_available():
            _enhance_formulas_with_model(blocks, r0, image_path, page_no, formula_recognizer)
        raw_ocr_boxes = _extract_raw_ocr_boxes(r0, page_no)
        return {"page": page_no, "blocks": blocks, "raw_ocr_boxes": raw_ocr_boxes,
                "is_cover": page_no == 1, "is_toc": False}
    except MemoryError:
        print(f"[paddle][oom] page={page_no} 触发 MemoryError，跳过本页: {image_path}",
              flush=True)
        return {"page": page_no, "blocks": [], "raw_ocr_boxes": [],
                "is_cover": page_no == 1, "is_toc": False, "oom_skipped": True}

def _extract_raw_ocr_boxes(r0: dict, page_no: int):
    """提取每页所有 OCR 文字框的中心坐标 + 文字方向角。
    方向角非0/180° 是倾斜水印的强信号。"""
    import numpy as _np
    oo = r0.get("overall_ocr_res") or {}
    texts = oo.get("rec_texts", [])
    polys = oo.get("rec_polys", [])
    angles = oo.get("textline_orientation_angles", [])
    boxes = []
    for i, (poly, t) in enumerate(zip(polys, texts)):
        if not t or not t.strip():
            continue
        try:
            pa = _np.asarray(poly)
            if pa.ndim == 2 and pa.shape[1] >= 2:
                cx = float(pa[:, 0].mean()); cy = float(pa[:, 1].mean())
            elif pa.ndim == 1 and pa.shape[0] >= 4:
                cx = float((pa[0] + pa[2]) / 2); cy = float((pa[1] + pa[3]) / 2)
            else:
                continue
        except Exception:
            continue
        ang = float(angles[i]) if i < len(angles) else 0.0
        boxes.append({"text": t.strip(), "cx": round(cx, 1), "cy": round(cy, 1),
                      "angle": round(ang, 1)})
    return boxes
