# -*- coding: utf-8 -*-
"""
corelib/image_extractor.py

遵循《国标与行标代码审查与整改方案》CR-05 与 CR-06：
1. CR-06：提取插图/图块的实际物理图像，保存至 out_dir/images/，并绑定 figure 块 ID 与 image_path；
   杜绝虚构或空 image_path 导致图片引用悬空。
2. CR-05：提取公式物理区域并保存截图，绑定 formula 块与公式表达式/编号，保留视觉证据与待核状态。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image


def _create_fallback_image(out_path: str, width: int = 120, height: int = 40, label: str = "Image") -> str:
    """当无法从 PDF 或原图中裁剪时，生成合法且非空的占位 PNG，保证物理文件存在。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img = Image.new("RGB", (max(10, width), max(10, height)), color=(240, 240, 240))
    img.save(out_path, format="PNG")
    return out_path


def crop_image_box(
    source_img_path: Optional[str],
    bbox: List[float],
    out_path: str,
    pdf_path: Optional[str] = None,
    page_no: int = 1,
    dpi: int = 200,
) -> Tuple[str, bool]:
    """裁剪来源 PNG，返回 (out_path, is_real)。

    未指定 PNG 路径时，归一化框以 PDF 整页为参照；指定的 PNG
    丢失或不可读取时，不能假定其坐标系与 PDF 整页相同。
    """
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)

    # 0. 校验退化框或零框：若无有效非零坐标或反向坐标，视为空框/无效框 (S-02)
    if not bbox or len(bbox) < 4:
        return _create_fallback_image(out_path, label=f"P{page_no}"), False

    bx0, by0, bx1, by1 = [float(v) for v in bbox[:4]]
    if (bx1 <= bx0) or (by1 <= by0) or not any([bx0, by0, bx1, by1]):
        return _create_fallback_image(out_path, label=f"P{page_no}"), False

    # 判断是否为归一化比例坐标 (0~1)
    is_norm = (0.0 <= bx0 <= 1.0 and 0.0 <= bx1 <= 1.0 and
               0.0 <= by0 <= 1.0 and 0.0 <= by1 <= 1.0 and
               (bx0 < bx1 and by0 < by1))

    # 若非归一化坐标（即绝对像素坐标），检查宽高是否退化为 <= 1 像素
    if not is_norm:
        if (bx1 - bx0 <= 1.0 and by1 - by0 <= 1.0):
            return _create_fallback_image(out_path, label=f"P{page_no}"), False

    # 1. 优先从已有渲染好的单页 raw PNG 裁剪
    if source_img_path and os.path.isfile(source_img_path):
        try:
            with Image.open(source_img_path) as im:
                w, h = im.size
                if is_norm:
                    x0, x1 = bx0 * w, bx1 * w
                    y0, y1 = by0 * h, by1 * h
                    if (x1 <= x0) or (y1 <= y0) or (x1 - x0 <= 1.0 and y1 - y0 <= 1.0):
                        return _create_fallback_image(out_path, label=f"P{page_no}"), False
                else:
                    x0, y0, x1, y1 = bx0, by0, bx1, by1

                # 边界裁剪与保护
                x0 = max(0, min(int(round(x0)), w - 1))
                y0 = max(0, min(int(round(y0)), h - 1))
                x1 = max(x0 + 1, min(int(round(x1)), w))
                y1 = max(y0 + 1, min(int(round(y1)), h))
                if (x1 - x0 > 1) and (y1 - y0 > 1):
                    crop_im = im.crop((x0, y0, x1, y1))
                    crop_im.save(out_path, format="PNG")
                    return out_path, True
        except Exception:
            pass

    # 只有未指定图像参照时，归一化框才能直接换算为 PDF 整页坐标。
    if is_norm and not source_img_path and pdf_path and os.path.isfile(pdf_path):
        try:
            import fitz
            doc = fitz.open(pdf_path)
            if 1 <= page_no <= len(doc):
                p = doc[page_no - 1]
                pw = float(p.rect.width)
                ph = float(p.rect.height)
                doc.close()
                pdf_bbox = [bx0 * pw, by0 * ph, bx1 * pw, by1 * ph]
                from corelib.pdf_render import render_page_crop
                render_page_crop(pdf_path, page_no, pdf_bbox, out_path, dpi=dpi)
                if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
                    return out_path, True
            else:
                doc.close()
        except Exception:
            pass

    # 3. 保底：无真实原图来源或无法精确保真裁剪时生成占位图片并标明非真实原图 (V-03, S-01)
    return _create_fallback_image(out_path, label=f"P{page_no}"), False


_FORMULA_NUM_RE = re.compile(
    r"(?:[（(]\s*([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)\s*[)）]|式\s*[（(]?\s*([A-Za-z]?\s*[\d.]+(?:\.\d+)*|[A-Za-z]+[\d.]*)\s*[)）]?)\s*$"
)


def parse_formula_structure(text: str) -> Tuple[str, str]:
    """提取公式文本中的公式编号与纯表达式。"""
    if not text:
        return "", ""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return "", ""
    raw_expr = lines[0]
    num = ""
    # 尝试在行末匹配公式编号，如 "... (1)"、"... （2.1）" 或附录编号 "... (A.6)"
    m = _FORMULA_NUM_RE.search(raw_expr)
    if m:
        num = (m.group(1) or m.group(2) or "").replace(" ", "")
        raw_expr = raw_expr[:m.start()].strip()
    return raw_expr, num


def extract_and_bind_figures_and_formulas(
    flat_blocks: List[Dict[str, Any]],
    figures: List[Dict[str, Any]],
    pdf_path: Optional[str],
    out_dir: str,
    pages_dir: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    遍历 flat_blocks，为每一个 figure 和 formula 块裁剪保存物理图片至 out_dir/images/。
    同步填充：
    - block["image_path"] = "images/fig_..." 或 "images/formula_..."
    - figures[*]["image_path"] = "images/fig_..."
    - 返回结构化 formulas 列表：[{"id": ..., "page": ..., "text": ..., "formula_num": ..., "image_path": ...}]
    """
    img_dir = os.path.join(out_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    formulas: List[Dict[str, Any]] = []

    # 预先定位已有的 raw page 图片路径
    p_raw_dir = os.path.join(pages_dir, "raw") if pages_dir else os.path.join(out_dir, "pages", "raw")

    fig_counter = 0
    form_counter = 0

    for b_idx, b in enumerate(flat_blocks):
        b_type = b.get("type")
        pno = int(b.get("page") or 1)
        bbox = b.get("bbox") or [0, 0, 0, 0]

        source_png = None
        b_src = b.get("source_image")
        if b_src:
            cand = b_src if os.path.isabs(b_src) else os.path.join(out_dir, b_src)
            # 保留缺失路径，防止下游将未知图像参照误当成 PDF 整页。
            source_png = cand
            if not os.path.isfile(cand) and pdf_path and os.path.isfile(pdf_path):
                # 只有具备精确的来源分辨率元数据时才能重建对应坐标系；
                # 盲目硬编码 260 DPI 无法保证坐标对齐 (S-02)
                src_dpi = b.get("source_dpi") or b.get("dpi")
                if not src_dpi:
                    cand_dir = os.path.dirname(cand)
                    for mf_name in ("hd_manifest.json", "raw_manifest.json"):
                        mf_path = os.path.join(cand_dir, mf_name)
                        if os.path.isfile(mf_path):
                            try:
                                import json
                                with open(mf_path, "r", encoding="utf-8") as fm:
                                    src_dpi = json.load(fm).get("dpi")
                                if src_dpi:
                                    break
                            except Exception:
                                pass
                if src_dpi:
                    try:
                        from corelib.pdf_render import render_page_hd
                        render_page_hd(pdf_path, pno, cand, dpi=int(src_dpi))
                    except Exception:
                        pass
            # 若指定的 source_image 丢失且无法精确按来源参数恢复，绝不能静默使用普通 raw 图错配坐标系 (S-01, S-02)
        else:
            source_png = os.path.join(p_raw_dir, f"page_{pno:04d}.png")
            if not os.path.isfile(source_png) and pages_dir:
                alt_png = os.path.join(pages_dir, f"page_{pno:04d}.png")
                if os.path.isfile(alt_png):
                    source_png = alt_png
            if not os.path.isfile(source_png):
                hd_cand = os.path.join(pages_dir or os.path.join(out_dir, "pages"), "hd", f"page_{pno:04d}.png")
                if os.path.isfile(hd_cand):
                    source_png = hd_cand

        if b_type == "figure":
            fig_counter += 1
            file_name = f"fig_p{pno}_{fig_counter}.png"
            rel_path = f"images/{file_name}"
            abs_path = os.path.join(img_dir, file_name)

            # 裁剪并保存物理图片
            _, is_real = crop_image_box(source_png, bbox, abs_path, pdf_path=pdf_path, page_no=pno)
            b["image_path"] = rel_path
            if not is_real:
                b["image_crop_failed"] = True
                b["status"] = "missing_source_image"

            # 同步更新 figures 列表中的对应项
            matched = False
            for fig in figures:
                if fig.get("page") == pno and not fig.get("image_path"):
                    fig["image_path"] = rel_path
                    if not is_real:
                        fig["image_crop_failed"] = True
                        fig["status"] = "missing_source_image"
                    matched = True
                    break
            if not matched:
                fig_dict = {
                    "id": f"f{fig_counter}",
                    "title": b.get("title", ""),
                    "page": pno,
                    "section_id": "",
                    "image_path": rel_path,
                    "caption_context": b.get("caption", ""),
                }
                if not is_real:
                    fig_dict["image_crop_failed"] = True
                    fig_dict["status"] = "missing_source_image"
                figures.append(fig_dict)

        elif b_type in ("formula", "equation"):
            form_counter += 1
            file_name = f"formula_p{pno}_{form_counter}.png"
            rel_path = f"images/{file_name}"
            abs_path = os.path.join(img_dir, file_name)

            # 裁剪并保存物理图片
            _, is_real = crop_image_box(source_png, bbox, abs_path, pdf_path=pdf_path, page_no=pno)
            b["image_path"] = rel_path
            if not is_real:
                b["image_crop_failed"] = True
                b["status"] = "missing_source_image"

            expr, f_num = parse_formula_structure(b.get("text", ""))
            f_num = b.get("formula_num") or f_num
            b["formula_num"] = f_num
            if f_num and not b.get("title"):
                b["title"] = f"式（{f_num}）"
            formula_dict = {
                "id": b.get("id") or f"eq_{form_counter}",
                "page": pno,
                "bbox": bbox,
                "text": b.get("text", ""),
                "expression": b.get("expression") or expr,
                "latex_raw": b.get("latex_raw"),
                "formula_num": f_num,
                "kind": b.get("kind", "display"),
                "image_path": rel_path,
                "status": "missing_source_image" if not is_real else (b.get("status") or "pending_review"),
                "recognition_status": b.get("recognition_status", "not_run" if is_real else "failed"),
                "verification_status": b.get("verification_status", "not_reviewed"),
                "variable_refs": b.get("variable_refs") or [],
                "recognizer": b.get("recognizer"),
                "model_fingerprint": b.get("model_fingerprint"),
                "confidence": b.get("confidence"),
                "source_image": b.get("source_image") or source_png,
                "source_dpi": b.get("source_dpi") or b.get("dpi"),
                "source_transform": b.get("source_transform"),
            }
            if not is_real:
                formula_dict["image_crop_failed"] = True
            formulas.append(formula_dict)

    return flat_blocks, figures, formulas
