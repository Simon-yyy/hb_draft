# -*- coding: utf-8 -*-
"""
corelib/source_layout.py

版面几何、坐标变换与阅读顺序计算模块：
1. 统一坐标转换（图像像素坐标 ↔ PDF 点坐标，支持 DPI、旋转与裁剪变换）；
2. 稳定源身份与 block_id 生成；
3. 基于原生阅读顺序与几何回退的页面块排序；
4. 几何题注（caption）与图/表的空间最近邻关联。
"""

import hashlib
import math
from typing import Dict, List, Any, Tuple, Optional


def generate_block_id(source_sha256: str, page_no: int, index: int, bbox: Optional[List[float]] = None) -> str:
    """
    基于源文件摘要、物理页码、稳定源区域几何生成 block_id。
    只有真实几何有效且非全 0 时才使用坐标；全 0 或缺失时严格使用唯一原生 index，防止碰撞。
    """
    prefix = (source_sha256 or "unknown")[:8]
    if bbox and len(bbox) >= 4 and any(float(x) > 0 for x in bbox[:4]):
        bbox_str = f"{bbox[0]:.1f}_{bbox[1]:.1f}_{bbox[2]:.1f}_{bbox[3]:.1f}"
    else:
        bbox_str = f"idx_{index:04d}"
    return f"blk_{prefix}_p{page_no:04d}_{bbox_str}"


def pixel_to_pdf_coord(
    bbox_px: List[float],
    img_width: int,
    img_height: int,
    pdf_width_pt: float,
    pdf_height_pt: float
) -> List[float]:
    """
    图像像素坐标 [x1, y1, x2, y2] (左上原点) 转换为 PDF 点坐标 (pt, 72 DPI, 左下或左上原点根据需要适配)。
    返回标准 [x1, y1, x2, y2]（以标准点 pt 计量）。
    """
    if not bbox_px or len(bbox_px) < 4 or img_width <= 0 or img_height <= 0:
        return [0.0, 0.0, 0.0, 0.0]

    scale_x = pdf_width_pt / img_width
    scale_y = pdf_height_pt / img_height

    x1 = float(bbox_px[0]) * scale_x
    y1 = float(bbox_px[1]) * scale_y
    x2 = float(bbox_px[2]) * scale_x
    y2 = float(bbox_px[3]) * scale_y

    return [round(min(x1, x2), 2), round(min(y1, y2), 2),
            round(max(x1, x2), 2), round(max(y1, y2), 2)]


def pdf_to_pixel_coord(
    bbox_pt: List[float],
    pdf_width_pt: float,
    pdf_height_pt: float,
    img_width: int,
    img_height: int
) -> List[float]:
    """PDF 点坐标转换为渲染图像素坐标"""
    if not bbox_pt or len(bbox_pt) < 4 or pdf_width_pt <= 0 or pdf_height_pt <= 0:
        return [0.0, 0.0, 0.0, 0.0]

    scale_x = img_width / pdf_width_pt
    scale_y = img_height / pdf_height_pt

    x1 = float(bbox_pt[0]) * scale_x
    y1 = float(bbox_pt[1]) * scale_y
    x2 = float(bbox_pt[2]) * scale_x
    y2 = float(bbox_pt[3]) * scale_y

    return [round(min(x1, x2), 1), round(min(y1, y2), 1),
            round(max(x1, x2), 1), round(max(y1, y2), 1)]


def sort_blocks_reading_order(blocks: List[Dict[str, Any]], page_width: Optional[float] = None) -> List[Dict[str, Any]]:
    """
    页面块阅读顺序排序：
    1. 优先使用引擎原生提供的 reading_order 字段（如果存在且有效）；
    2. 若无 reading_order，检测是否为双栏排版：
       - 若页面存在明显双栏中线分割，按左栏自上而下 -> 右栏自上而下；
       - 否则单栏按 y 坐标主序（容差行高带）加 x 坐标次序排序。
    """
    if not blocks:
        return []

    # 1. 检查是否存在可靠的原生 reading_order
    has_native_order = all(
        isinstance(b.get("reading_order"), int) and b.get("reading_order", -1) >= 0
        for b in blocks
    )
    if has_native_order:
        return sorted(blocks, key=lambda b: b["reading_order"])

    # 2. 几何回退排序
    def _get_bbox(b):
        bx = b.get("bbox") or [0, 0, 0, 0]
        if len(bx) < 4:
            bx = [0, 0, 0, 0]
        return bx

    # 简单双栏探测（若指定 page_width 且块主要分布在中线两侧）
    if page_width and page_width > 0:
        mid_x = page_width / 2.0
        left_blocks = []
        right_blocks = []
        span_blocks = []
        for b in blocks:
            bx = _get_bbox(b)
            # 跨栏块（如通栏大标题、通栏大表格）
            if bx[0] < mid_x * 0.7 and bx[2] > mid_x * 1.3:
                span_blocks.append(b)
            elif bx[2] <= mid_x:
                left_blocks.append(b)
            elif bx[0] >= mid_x:
                right_blocks.append(b)
            else:
                span_blocks.append(b)

        # 如果左右栏均有多个段落，说明是双栏版面
        if len(left_blocks) >= 2 and len(right_blocks) >= 2 and len(span_blocks) <= len(blocks) * 0.4:
            left_min_y = min(_get_bbox(b)[1] for b in left_blocks)
            right_min_y = min(_get_bbox(b)[1] for b in right_blocks)
            col_start_y = min(left_min_y, right_min_y)

            left_max_y = max(_get_bbox(b)[3] for b in left_blocks)
            right_max_y = max(_get_bbox(b)[3] for b in right_blocks)
            col_end_y = max(left_max_y, right_max_y)

            top_spans = [b for b in span_blocks if _get_bbox(b)[3] <= col_start_y + 10 or _get_bbox(b)[1] < col_start_y]
            bottom_spans = [b for b in span_blocks if _get_bbox(b)[1] >= col_end_y - 10 and b not in top_spans]
            mid_spans = [b for b in span_blocks if b not in top_spans and b not in bottom_spans]

            top_sorted = sorted(top_spans, key=lambda b: _get_bbox(b)[1])
            left_sorted = sorted(left_blocks, key=lambda b: _get_bbox(b)[1])
            right_sorted = sorted(right_blocks, key=lambda b: _get_bbox(b)[1])
            bottom_sorted = sorted(bottom_spans, key=lambda b: _get_bbox(b)[1])
            mid_sorted = sorted(mid_spans, key=lambda b: _get_bbox(b)[1])

            # 结构流：顶部通栏 -> (左栏 + 中间通栏 + 右栏) -> 底部通栏
            return top_sorted + left_sorted + mid_sorted + right_sorted + bottom_sorted

    # 单栏回退：带微小行高容差的 y 轴排序
    def _sort_key(b):
        bx = _get_bbox(b)
        y_band = round(bx[1] / 15.0) * 15.0
        return (y_band, bx[0])

    return sorted(blocks, key=_sort_key)


def associate_captions_with_elements(blocks: List[Dict[str, Any]]) -> None:
    """
    空间最近距离匹配题注与对应图/表。
    更新 elements (table/figure) 的 title/caption 字段。
    """
    captions = [b for b in blocks if b.get("type") in ("_caption", "caption")]
    elements = [b for b in blocks if b.get("type") in ("table", "_table_placeholder", "figure")]

    if not captions or not elements:
        return

    for cap in captions:
        ctype = cap.get("caption_type", "")
        cap_bbox = cap.get("bbox") or [0, 0, 0, 0]
        if len(cap_bbox) < 4:
            continue

        cx_cap = (cap_bbox[0] + cap_bbox[2]) / 2.0
        cy_cap = (cap_bbox[1] + cap_bbox[3]) / 2.0

        # 根据题注类型筛选候选
        candidates = []
        for el in elements:
            el_type = el.get("type")
            if "table" in ctype and el_type in ("table", "_table_placeholder"):
                candidates.append(el)
            elif "figure" in ctype and el_type == "figure":
                candidates.append(el)
            elif not ctype:
                candidates.append(el)

        if not candidates:
            continue

        def _dist(el):
            eb = el.get("bbox") or [0, 0, 0, 0]
            if len(eb) < 4:
                return 999999.0
            cx_el = (eb[0] + eb[2]) / 2.0
            cy_el = (eb[1] + eb[3]) / 2.0
            # 题注一般在上方（cy_cap <= cy_el），下方少量惩罚
            dy = cy_el - cy_cap
            penalty = 0.0 if dy >= -20 else 500.0
            return abs(dy) * 1.0 + abs(cx_cap - cx_el) * 0.5 + penalty

        best = min(candidates, key=_dist)
        # 仅在最佳候选尚未确定标题时填入
        if not best.get("title"):
            best["title"] = cap.get("text", "")
            best["caption_bbox"] = cap_bbox
