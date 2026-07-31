# -*- coding: utf-8 -*-
"""封面底部日期二次 OCR：发布/实施日期缺失时，对第 1 页底部高清裁剪识别。

与 cover_header（左上角 ICS/CCS）、preface_recover（前言起草单位）互补。
"""
from __future__ import annotations

import json
import os
import re
import sys

from PIL import Image, ImageFilter, ImageOps


def _page_text(page_result: dict) -> str:
    parts: list[str] = []
    for b in page_result.get("blocks") or []:
        t = (b.get("text") or b.get("title") or "").strip()
        if t:
            parts.append(t)
    for box in page_result.get("raw_ocr_boxes") or []:
        t = (box.get("text") or "").strip()
        if t:
            parts.append(t)
    return "\n".join(parts)


def _extract_dates(text: str) -> tuple[str, str]:
    """复用入库清单日期规则。"""
    try:
        from scripts.export_std_catalog import _extract_publish_implement_dates
    except ImportError:
        # 兜底：相对路径导入失败时用本地轻量规则
        pub_re = re.compile(
            r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布"
        )
        impl_re = re.compile(
            r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*实施"
        )

        def _norm(s: str) -> str:
            m = re.search(
                r"(\d{4})\s*[-—./年]\s*(\d{1,2})\s*[-—./月]\s*(\d{1,2})",
                s or "",
            )
            if not m:
                return ""
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if not (1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
                return ""
            return f"{y:04d}-{mo:02d}-{d:02d}"

        pub = _norm(pub_re.search(text).group(1)) if pub_re.search(text) else ""
        impl = _norm(impl_re.search(text).group(1)) if impl_re.search(text) else ""
        return pub, impl
    return _extract_publish_implement_dates(text or "")


def _impl_date_fuzzy(text: str, publish_date: str = "") -> str:
    """水印干扰时「实施」常被识成实牌/实旅/实…；取异于发布日的另一个日期。"""
    if not text:
        return ""
    try:
        from scripts.export_std_catalog import _norm_catalog_date
    except ImportError:
        def _norm_catalog_date(s: str) -> str:
            m = re.search(
                r"(\d{4})\s*[-—./年]\s*(\d{1,2})\s*[-—./月]\s*(\d{1,2})",
                s or "",
            )
            if not m:
                return ""
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if not (1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
                return ""
            return f"{y:04d}-{mo:02d}-{d:02d}"

    src = text or ""
    # 日期 + 实施/实X（OCR 残字）
    m = re.search(
        r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*"
        r"实[\u4e00-\u9fff]{0,2}",
        src,
    )
    if m:
        d = _norm_catalog_date(m.group(1))
        if d and d != (publish_date or "").strip():
            return d
    # 实施/实X + 日期
    m = re.search(
        r"实[\u4e00-\u9fff]{0,2}\s*"
        r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)",
        src,
    )
    if m:
        d = _norm_catalog_date(m.group(1))
        if d and d != (publish_date or "").strip():
            return d
    # 已有发布日时：封面底部另一个不同日期多半是实施日
    dates = []
    for m in re.finditer(
        r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)",
        src,
    ):
        d = _norm_catalog_date(m.group(1))
        if d and d not in dates:
            dates.append(d)
    pub = (publish_date or "").strip()
    others = [d for d in dates if d != pub]
    if pub and len(others) == 1:
        return others[0]
    return ""


def dates_from_page_results(page_results) -> tuple[str, str]:
    if isinstance(page_results, dict):
        pages = [page_results.get(1) or page_results.get("1")]
        pages = [p for p in pages if isinstance(p, dict)]
        if not pages:
            pages = [v for v in page_results.values() if isinstance(v, dict)]
    else:
        pages = list(page_results or [])
    blob = "\n".join(_page_text(pr) for pr in pages if isinstance(pr, dict))
    return _extract_dates(blob)


def needs_cover_date_recover(
    page_results=None,
    *,
    text: str = "",
    publish_date: str = "",
    implement_date: str = "",
) -> bool:
    """缺发布或实施日期时需要补扫。"""
    pub = (publish_date or "").strip()
    impl = (implement_date or "").strip()
    if not pub or not impl:
        if page_results is not None:
            p2, i2 = dates_from_page_results(page_results)
            pub = pub or p2
            impl = impl or i2
        if text and (not pub or not impl):
            p3, i3 = _extract_dates(text)
            pub = pub or p3
            impl = impl or i3
    return not (pub and impl)


def _light_enhance(img: Image.Image) -> Image.Image:
    """轻度增强底部细字；先抹粉红「参考件」等水印，再灰度增强。"""
    try:
        from corelib.preprocess import wipe_pink_watermark
        img = wipe_pink_watermark(img.convert("RGB"))
    except Exception:
        img = img.convert("RGB")
    gray = img.convert("L")
    gray = gray.filter(ImageFilter.MedianFilter(size=3))
    gray = ImageOps.autocontrast(gray, cutoff=1)
    return gray.convert("RGB")


def _strong_pink_wipe(img: Image.Image) -> Image.Image:
    """更强的品红/粉章抑制（农业农村部「参考件」大红章）。"""
    import numpy as np

    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    # 粉/品红：R 明显高于 G/B（含深粉「参考件」笔画）
    pink = (r >= 120) & (r > g + 15) & (r > b + 15) & ((r + g + b) / 3.0 > 90)
    # 保护近黑正文
    dark = (r < 70) & (g < 70) & (b < 70)
    mask = pink & ~dark
    if not mask.any():
        return rgb
    out = arr.copy()
    out[mask] = (255, 255, 255)
    return Image.fromarray(out)


def _inject_date_snippet(page_result: dict, snippet: str) -> None:
    snippet = (snippet or "").strip()
    if not snippet:
        return
    blocks = list(page_result.get("blocks") or [])
    page_no = page_result.get("page", 1)
    # 插到靠后（封面日期通常在页底）；若已有「发布」日期行则追加在其后
    insert_at = len(blocks)
    for i, b in enumerate(blocks):
        t = b.get("text") or ""
        if "发布" in t and re.search(r"\d{4}", t):
            insert_at = i + 1
    blocks.insert(
        insert_at,
        {
            "type": "paragraph",
            "text": snippet,
            "page": page_no,
            "from_cover_date_crop": True,
        },
    )
    page_result["blocks"] = blocks
    # 同步进 raw_ocr_boxes，供 cover_meta 按 cy 排序读取
    boxes = list(page_result.get("raw_ocr_boxes") or [])
    max_cy = max((float(b.get("cy") or 0) for b in boxes), default=1000.0)
    for i, ln in enumerate(snippet.splitlines()):
        t = ln.strip()
        if not t:
            continue
        boxes.append(
            {
                "text": t,
                "cx": 200.0 + i * 10,
                "cy": max_cy + 20 + i * 18,
                "page": page_no,
                "from_cover_date_crop": True,
            }
        )
    page_result["raw_ocr_boxes"] = boxes


def recover_cover_dates(
    engine,
    pdf_path: str,
    out_dir: str,
    pages_dir: str,
    res_by_page: dict,
    *,
    dpi: int = 300,
    bottom_ratio: float = 0.32,
) -> dict:
    """对第 1 页底部高清裁剪 OCR，补发布/实施日期。

    返回 {"publish_date", "implement_date", "improved", "text"}。
    """
    from corelib import pdf_render
    from skills.parse_standard.paddle_engine import parse_page

    out = {
        "publish_date": "",
        "implement_date": "",
        "improved": False,
        "text": "",
    }
    if not needs_cover_date_recover(res_by_page):
        pub, impl = dates_from_page_results(res_by_page)
        out["publish_date"], out["implement_date"] = pub, impl
        return out

    page1 = res_by_page.get(1)
    if not isinstance(page1, dict):
        # 允许仅有字符串键
        page1 = res_by_page.get("1")
    if not isinstance(page1, dict):
        print("[cover-date] 无第1页结果，跳过", flush=True)
        return out

    old_pub, old_impl = dates_from_page_results({1: page1})
    recover_dir = os.path.join(pages_dir, "recover")
    os.makedirs(recover_dir, exist_ok=True)
    crop_png = os.path.join(recover_dir, "cover_dates.png")

    print(
        f"[cover-date] 日期缺失(pub={old_pub or '-'} impl={old_impl or '-'})，"
        f"第1页底部 {int(bottom_ratio * 100)}% 高清补扫(dpi={dpi})",
        flush=True,
    )

    try:
        import fitz

        doc = fitz.open(pdf_path)
        page = doc[0]
        r = page.rect
        y0 = r.height * (1.0 - bottom_ratio)
        bbox = [r.x0, y0, r.x1, r.y1]
        doc.close()
        pdf_render.render_page_crop(pdf_path, 1, bbox, crop_png, dpi=dpi)
        img = Image.open(crop_png).convert("RGB")
        # 双路：轻度粉红抹除 + 强品红抹除，取能抽出更多日期的结果
        candidates_img = [
            _light_enhance(img),
            ImageOps.autocontrast(
                _strong_pink_wipe(img).convert("L"), cutoff=1
            ).convert("RGB"),
        ]
        best_pub, best_impl, best_text = old_pub, old_impl, ""
        for i, cand in enumerate(candidates_img):
            trial = crop_png if i == 0 else crop_png.replace(".png", f"_w{i}.png")
            cand.save(trial)
            r2 = parse_page(engine, trial, 1)
            crop_text = _page_text(r2)
            pub, impl = _extract_dates(crop_text)
            if not (pub and impl):
                joined = re.sub(r"\s+", " ", crop_text)
                p2, i2 = _extract_dates(joined)
                pub = pub or p2
                impl = impl or i2
            # OCR 把「实施」扫成「实牌/实旅/实…」时的弱兜底
            if not impl:
                impl = _impl_date_fuzzy(crop_text, pub or old_pub)
            score = (
                (2 if pub else 0)
                + (3 if impl else 0)
                + min(len(crop_text), 200) / 200.0
            )
            best_score = (
                (2 if best_pub else 0)
                + (3 if best_impl else 0)
                + min(len(best_text), 200) / 200.0
            )
            if score > best_score:
                best_pub = pub or best_pub
                best_impl = impl or best_impl
                best_text = crop_text
            # 已凑齐发布+实施则不再跑第二路，省一半 OCR
            if (best_pub or old_pub) and (best_impl or old_impl) and best_pub and best_impl:
                break
        pub, impl, crop_text = best_pub, best_impl, best_text
        out["text"] = crop_text
    except Exception as e:
        print(f"[cover-date] 补扫失败: {e}", file=sys.stderr)
        return out

    out["publish_date"] = pub or old_pub
    out["implement_date"] = impl or old_impl
    if not out["publish_date"] and not out["implement_date"]:
        print("[cover-date] 补扫未识别到有效日期，保留首跑", flush=True)
        return out

    # 构造规范日期行注入 page1
    bits = []
    if out["publish_date"]:
        bits.append(f"{out['publish_date']} 发布")
    if out["implement_date"]:
        bits.append(f"{out['implement_date']} 实施")
    snippet = "  ".join(bits)
    merged = dict(page1)
    merged["cover_date_recover"] = True
    _inject_date_snippet(merged, snippet)
    # 若裁剪文本更长，额外塞一段原文利于 assemble
    if crop_text and len(crop_text) > 8:
        _inject_date_snippet(merged, crop_text[:500])

    res_by_page[1] = merged
    cache = os.path.join(pages_dir, "page_0001.json")
    try:
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"[cover-date] 写缓存失败: {e}", file=sys.stderr)

    out["improved"] = bool(out["publish_date"] or out["implement_date"]) and (
        out["publish_date"] != old_pub
        or out["implement_date"] != old_impl
        or not old_pub
        or not old_impl
    )
    print(
        f"[cover-date] 完成 pub={out['publish_date'] or '-'} "
        f"impl={out['implement_date'] or '-'} improved={out['improved']}",
        flush=True,
    )
    return out


def patch_intermediate_and_ocr_md(
    out_dir: str,
    *,
    publish_date: str,
    implement_date: str,
) -> None:
    """把补到的日期写回 intermediate.json meta 与 ocr_text.md 封面段。"""
    pub = (publish_date or "").strip()
    impl = (implement_date or "").strip()
    if not pub and not impl:
        return

    inter_path = os.path.join(out_dir, "intermediate.json")
    if os.path.isfile(inter_path):
        try:
            data = json.loads(open(inter_path, encoding="utf-8").read())
            meta = data.setdefault("meta", {})
            if pub and not (meta.get("publish_date") or "").strip():
                meta["publish_date"] = pub
            elif pub:
                meta["publish_date"] = pub
            if impl and not (meta.get("implement_date") or "").strip():
                meta["implement_date"] = impl
            elif impl:
                meta["implement_date"] = impl
            with open(inter_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except (OSError, json.JSONDecodeError) as e:
            print(f"[cover-date] 更新 intermediate 失败: {e}", file=sys.stderr)

    md_path = os.path.join(out_dir, "ocr_text.md")
    if not os.path.isfile(md_path):
        return
    try:
        text = open(md_path, encoding="utf-8").read()
    except OSError:
        return
    line_bits = []
    if pub:
        line_bits.append(f"{pub} 发布")
    if impl:
        line_bits.append(f"{impl} 实施")
    date_line = "  ".join(line_bits)
    if date_line in text:
        return
    # 插入到 ## 封面 段落后靠前位置
    m = re.search(r"(##\s*封面\s*\n)", text)
    if m:
        insert_at = m.end()
        text = text[:insert_at] + date_line + "\n" + text[insert_at:]
    else:
        text = date_line + "\n" + text
    try:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        print(f"[cover-date] 更新 ocr_text.md 失败: {e}", file=sys.stderr)
