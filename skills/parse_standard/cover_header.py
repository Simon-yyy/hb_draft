# -*- coding: utf-8 -*-
"""封面左上角二次 OCR：补全被试用水印遮挡的 ICS / CCS 等字段。"""
from __future__ import annotations

import os
import re
import tempfile

from PIL import Image, ImageFilter, ImageOps


def _inpaint_trial_stamp(img: Image.Image) -> Image.Image:
    """去除粉底网纹与黄色试用章，便于露出被干扰的 ICS/CCS 前缀。"""
    from corelib.preprocess import suppress_color_watermarks

    return suppress_color_watermarks(img)


def _enhance_crop(img: Image.Image) -> Image.Image:
    """轻度增强裁剪区，利于识别浅色/被遮挡前缀。"""
    img = _inpaint_trial_stamp(img)
    gray = img.convert("L")
    gray = gray.filter(ImageFilter.MedianFilter(size=3))
    gray = ImageOps.autocontrast(gray, cutoff=2)
    return gray.convert("RGB")


def _ocr_crop(engine, crop: Image.Image, page_no: int) -> list:
    import tempfile
    from skills.parse_standard.paddle_engine import _extract_raw_ocr_boxes

    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        crop.save(tmp_path)
        res = engine.predict(tmp_path)
        if not res:
            return []
        return _extract_raw_ocr_boxes(res[0], page_no)
    except Exception:
        return []
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _recover_ccs_letter(engine, raw_img: Image.Image, boxes: list, page_no: int) -> str:
    """在 CCS 数字框左侧微裁剪，尝试补识别被遮挡的分类字母。"""
    nums = [b for b in boxes if re.fullmatch(r"\d{2}", (b.get("text") or "").strip())]
    if not nums:
        return ""
    num_box = sorted(nums, key=lambda b: b.get("cy", 0))[0]
    cy = num_box.get("cy", 0)
    cx = num_box.get("cx", 0)
    w, h = raw_img.size
    # 字母通常在数字左侧同一行
    x2 = max(0, int(cx - 10))
    x1 = max(0, x2 - int(w * 0.06))
    # CCS 分类字母在页面最左缘；太靠右通常是试用水印残字
    if cx > w * 0.22:
        return ""
    y1 = max(0, int(cy - h * 0.02))
    y2 = min(h, int(cy + h * 0.02))
    if x2 <= x1 or y2 <= y1:
        return ""
    crop = raw_img.crop((x1, y1, x2, y2))
    crop = _enhance_crop(crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS))
    for box in _ocr_crop(engine, crop, page_no):
        t = (box.get("text") or "").strip().upper()
        if t in ("CLICK", "BUY", "NOW", "PDF", "VIEWER", "WWW", "COM"):
            continue
        if re.fullmatch(r"[A-Z]", t):
            return t
        m = re.match(r"^([A-Z])\s*\d{2}$", t)
        if m:
            return m.group(1)
    return ""


def supplement_cover_header(engine, raw_png_path: str, page_result: dict) -> dict:
    """对封面页左上角裁剪后二次 OCR，合并 raw_ocr_boxes（不覆盖已有框）。"""
    if not os.path.exists(raw_png_path):
        return page_result

    try:
        img = Image.open(raw_png_path).convert("RGB")
    except OSError:
        return page_result

    w, h = img.size
    crop = img.crop((0, 0, max(1, int(w * 0.58)), max(1, int(h * 0.24))))
    crop = _enhance_crop(crop)
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)

    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        crop.save(tmp_path)
        extra = _ocr_crop(engine, crop, page_result.get("page", 1))
    except Exception:
        return page_result
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    existing = list(page_result.get("raw_ocr_boxes") or [])
    # 二次补扫坐标基于裁剪图，cy 与全页不一致；按文本去重，避免 ICS/CCS/备案号再写一遍
    seen_text = {(b.get("text") or "").strip() for b in existing if (b.get("text") or "").strip()}
    seen_pos = {(b.get("text", ""), round(b.get("cy", 0))) for b in existing}
    for box in extra:
        text = (box.get("text") or "").strip()
        if not text:
            continue
        key = (box.get("text", ""), round(box.get("cy", 0)))
        if text in seen_text or key in seen_pos:
            continue
        existing.append(box)
        seen_text.add(text)
        seen_pos.add(key)

    # 若仅有 CCS 数字，尝试在数字左侧微裁剪补字母
    try:
        raw_img = Image.open(raw_png_path).convert("RGB")
        letter = _recover_ccs_letter(engine, raw_img, existing, page_result.get("page", 1))
        if letter:
            nums = [b for b in existing if re.fullmatch(r"\d{2}", (b.get("text") or "").strip())]
            if nums:
                nb = sorted(nums, key=lambda b: b.get("cy", 0))[0]
                existing.append({
                    "text": letter,
                    "cx": max(0.0, nb.get("cx", 0) - 40),
                    "cy": nb.get("cy", 0),
                    "angle": 0.0,
                })
    except Exception:
        pass

    page_result["raw_ocr_boxes"] = existing
    return page_result
