# -*- coding: utf-8 -*-
"""
PDF 画像：逐页采集 PDF 文字层 / 图片 / 尺寸等基础画像，并据此分类整份文档。

被 parse_standard 调用，用于：
  - 区分 born_digital / scanned / hybrid，决定是否启用扫描专项兜底（高 DPI 等）。
  - 在 intermediate.json 的 parse_profile / pages[] 中保留每页证据。

设计为纯函数 + 无副作用，便于单测：profile_page 只读 PyMuPDF page 对象。
"""
from __future__ import annotations


def profile_page(page, page_no: int) -> dict:
    """采集单页画像。page 为 fitz.Page 对象。

    返回：
      {
        "page": 3,
        "pdf_text_length": 1234,    # 文字层字符数（去空白）
        "image_count": 1,            # 该页内嵌图片数
        "page_width": 595.0,         # PDF 点宽度
        "page_height": 842.0,        # PDF 点高度
        "is_full_page_image": True,  # 唯一大图≈整页 → 典型扫描页
        "is_inset_scan": False,      # 内容缩在页心（四周大空白）→ 需裁切放大
        "content_clip": null|[x0,y0,x1,y1],
      }
    """
    # 文字层（born_digital 有真实文字层；扫描件通常为空或为乱码 CID）
    txt = ""
    try:
        txt = page.get_text("text") or ""
    except Exception:
        txt = ""
    pdf_text_length = len("".join(txt.split()))
    is_wm_only = is_watermark_only_text(txt)

    # 图片
    try:
        images = page.get_images(full=True) or []
    except Exception:
        images = []
    image_count = len(images)

    # 页面尺寸（PDF 点，1pt=1/72 inch）
    try:
        rect = page.rect
        page_width = float(rect.width)
        page_height = float(rect.height)
    except Exception:
        page_width = page_height = 0.0

    is_full_page_image = _is_full_page_image(page, image_count, page_width, page_height)
    inset = detect_inset_content_clip(page, pdf_text_length=pdf_text_length)
    content_clip = None
    is_inset_scan = False
    if inset is not None:
        is_inset_scan = True
        content_clip = [round(inset.x0, 1), round(inset.y0, 1),
                        round(inset.x1, 1), round(inset.y1, 1)]

    return {
        "page": page_no,
        "pdf_text_length": pdf_text_length,
        "image_count": image_count,
        "page_width": round(page_width, 1),
        "page_height": round(page_height, 1),
        "is_full_page_image": is_full_page_image,
        "is_inset_scan": is_inset_scan,
        "is_watermark_only_text": is_wm_only,
        "content_clip": content_clip,
    }


def detect_inset_content_clip(
    page,
    *,
    pdf_text_length: int | None = None,
    area_frac_max: float = 0.45,
    side_frac_max: float = 0.75,
    pad_pt: float = 12.0,
):
    """检测「缩心扫描」：高清图缩在 A4 页心、四周大空白。

    命中则返回应裁切的 fitz.Rect（已加边距并与页相交）；否则 None。
    可用环境变量 OCR_INSET_CROP=0 关闭。
    """
    import os

    enabled = (os.environ.get("OCR_INSET_CROP") or "1").strip().lower() not in {
        "0", "false", "no", "off",
    }
    if not enabled:
        return None

    try:
        import fitz
    except Exception:
        return None

    try:
        page_rect = page.rect
        page_w = float(page_rect.width)
        page_h = float(page_rect.height)
    except Exception:
        return None
    if page_w <= 1 or page_h <= 1:
        return None

    if pdf_text_length is None:
        try:
            txt = page.get_text("text") or ""
            pdf_text_length = len("".join(txt.split()))
        except Exception:
            pdf_text_length = 0
    # 有较丰富文字层的 born-digital 不裁
    if pdf_text_length > 80:
        return None

    rects = []
    try:
        for info in page.get_images(full=True) or []:
            xref = info[0]
            try:
                brs = page.get_image_rects(xref) or []
            except Exception:
                brs = []
            for r in brs:
                try:
                    if r.get_area() > 0:
                        rects.append(fitz.Rect(r))
                except Exception:
                    continue
    except Exception:
        rects = []

    # 无图时尝试文字块包围盒（少数伪扫描）
    if not rects:
        try:
            blocks = page.get_text("dict").get("blocks") or []
            for b in blocks:
                if b.get("type") != 0:
                    continue
                bb = b.get("bbox")
                if not bb:
                    continue
                r = fitz.Rect(bb)
                if r.get_area() > 0:
                    rects.append(r)
        except Exception:
            pass
    if not rects:
        return None

    union = fitz.Rect(rects[0])
    for r in rects[1:]:
        union |= r
    union = union & page_rect
    if union.is_empty or union.width <= 1 or union.height <= 1:
        return None

    page_area = page_w * page_h
    area_frac = float(union.get_area()) / page_area
    w_frac = float(union.width) / page_w
    h_frac = float(union.height) / page_h
    if area_frac > area_frac_max:
        return None
    if w_frac > side_frac_max or h_frac > side_frac_max:
        return None

    # 要求明显内缩（至少两边有空白），避免误伤正常窄栏排版
    left = float(union.x0 - page_rect.x0)
    right = float(page_rect.x1 - union.x1)
    top = float(union.y0 - page_rect.y0)
    bottom = float(page_rect.y1 - union.y1)
    margin_ok = (left > 30 and right > 30) or (top > 40 and bottom > 40)
    if not margin_ok:
        return None

    pad = float(pad_pt)
    clip = fitz.Rect(
        union.x0 - pad, union.y0 - pad,
        union.x1 + pad, union.y1 + pad,
    ) & page_rect
    if clip.is_empty or clip.width < 20 or clip.height < 20:
        return None
    return clip


def _is_full_page_image(page, image_count: int, page_width: float, page_height: float) -> bool:
    """是否为整页图片（扫描页强信号）。

    判据：恰好有少量图片，且其中至少一张的显示区域覆盖整页 ≥85%。
    born_digital 页通常文字层丰富、图片小且局部；扫描页通常文字层为空、一张大图铺满。
    """
    if image_count == 0 or page_width <= 0 or page_height <= 0:
        return False
    page_area = page_width * page_height
    try:
        # get_image_rects / get_image_bbox 给出图片在页面上的实际显示矩形
        rects = []
        for info in page.get_images(full=True):
            xref = info[0]
            try:
                brs = page.get_image_rects(xref) or []
            except Exception:
                brs = []
            for r in brs:
                try:
                    rects.append((float(r.width), float(r.height)))
                except Exception:
                    continue
        if not rects:
            return False
        max_area = max(w * h for w, h in rects)
        return (max_area / page_area) >= 0.85
    except Exception:
        return False


def is_watermark_only_text(text: str) -> bool:
    """检测文字层是否仅包含促销/软件水印（如 PDF-XChange Viewer、豆丁等），而非真实正文 (CR-13)。"""
    if not text:
        return False
    s = "".join(text.split())
    if not s:
        return False
    lower_s = s.lower()
    wm_keywords = ["pdf-xchange", "docin", "book118", "taodocs", "max.book118", "原创力文档", "豆丁", "道客巴巴"]
    if any(kw in lower_s for kw in wm_keywords):
        if len(s) < 200:
            return True
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) >= 2 and len(set(lines)) == 1 and len(lines[0]) < 80:
        return True
    return False


def classify_pdf(page_profiles: list) -> str:
    """根据逐页画像判定文档类型。

    born_digital：多数页面有有效文字层且非整页图。
    scanned：多数页面文字层为空（或仅为促销水印）且整页图（或缩心扫描）。
    hybrid：两类混合。
    """
    if not page_profiles:
        return "born_digital"
    n = len(page_profiles)

    def _is_scanned_page(p):
        has_no_real_text = (p.get("pdf_text_length", 0) == 0) or p.get("is_watermark_only_text", False)
        return has_no_real_text and (p.get("is_full_page_image") or p.get("is_inset_scan"))

    scanned_pages = sum(1 for p in page_profiles if _is_scanned_page(p))
    digital_pages = sum(1 for p in page_profiles
                        if p.get("pdf_text_length", 0) > 50
                        and not p.get("is_watermark_only_text", False)
                        and not p.get("is_full_page_image")
                        and not p.get("is_inset_scan"))
    scan_ratio = scanned_pages / n
    digital_ratio = digital_pages / n
    if scan_ratio >= 0.6:
        return "scanned"
    if digital_ratio >= 0.6:
        return "born_digital"
    return "hybrid"


def build_parse_profile(page_profiles: list, *, default_dpi: int = 180,
                        fallback_dpi: int = 260, engine: str = "paddle",
                        quality_gate_enabled: bool = True) -> dict:
    """组装 intermediate.json 的 parse_profile 字段。"""
    return {
        "pdf_type": classify_pdf(page_profiles),
        "default_dpi": default_dpi,
        "fallback_dpi": fallback_dpi,
        "engine": engine,
        "quality_gate_enabled": quality_gate_enabled,
        "page_count": len(page_profiles),
        "scanned_page_count": sum(1 for p in page_profiles
                                  if ((p.get("pdf_text_length", 0) == 0 or p.get("is_watermark_only_text", False))
                                      and p.get("is_full_page_image"))),
    }
