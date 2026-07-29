# -*- coding: utf-8 -*-
"""Cover top-left ICS/CCS HD re-OCR when missing from first pass."""
from __future__ import annotations

import json
import os
import re
import sys

from PIL import Image, ImageFilter, ImageOps

_COVER_TITLE = "\u5c01\u9762"  # ??
_FENLEI = "\u5206\u7c7b\u53f7"  # ???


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


def _extract_ics_ccs(text: str) -> tuple[str, str]:
    try:
        from scripts.export_std_catalog import _extract_all_ics, _extract_ccs
    except ImportError:
        return "", ""
    ics_list = _extract_all_ics(text or "")
    ccs = _extract_ccs(text or "")
    return ("\u3001".join(ics_list) if ics_list else ""), (ccs or "")


def ics_ccs_from_page_results(page_results) -> tuple[str, str]:
    if isinstance(page_results, dict):
        pages = [page_results.get(1) or page_results.get("1")]
        pages = [p for p in pages if isinstance(p, dict)]
        if not pages:
            pages = [v for v in page_results.values() if isinstance(v, dict)]
    else:
        pages = list(page_results or [])
    blob = "\n".join(_page_text(pr) for pr in pages if isinstance(pr, dict))
    return _extract_ics_ccs(blob)


def needs_cover_ics_recover(
    page_results=None,
    *,
    text: str = "",
    ics: str = "",
    ccs: str = "",
) -> bool:
    ic = (ics or "").strip()
    cc = (ccs or "").strip()
    if not ic or not cc:
        if page_results is not None:
            i2, c2 = ics_ccs_from_page_results(page_results)
            ic = ic or i2
            cc = cc or c2
        if text and (not ic or not cc):
            i3, c3 = _extract_ics_ccs(text)
            ic = ic or i3
            cc = cc or c3
    return not (ic and cc)


def _light_enhance(img: Image.Image) -> Image.Image:
    gray = img.convert("L")
    gray = gray.filter(ImageFilter.MedianFilter(size=3))
    gray = ImageOps.autocontrast(gray, cutoff=1)
    return gray.convert("RGB")


def _inject_header_snippet(page_result: dict, snippet: str) -> None:
    snippet = (snippet or "").strip()
    if not snippet:
        return
    blocks = list(page_result.get("blocks") or [])
    page_no = page_result.get("page", 1)
    blocks.insert(
        0,
        {
            "type": "paragraph",
            "text": snippet,
            "page": page_no,
            "from_cover_header_recover": True,
        },
    )
    page_result["blocks"] = blocks
    boxes = list(page_result.get("raw_ocr_boxes") or [])
    for i, ln in enumerate(snippet.splitlines()):
        t = ln.strip()
        if not t:
            continue
        boxes.append(
            {
                "text": t,
                "cx": 80.0,
                "cy": 40.0 + i * 22,
                "page": page_no,
                "from_cover_header_recover": True,
            }
        )
    page_result["raw_ocr_boxes"] = boxes


def _extra_ccs_recover(
    engine,
    pdf_path: str,
    recover_dir: str,
    page1: dict,
    *,
    dpi: int,
) -> tuple[str, str]:
    """CCS-focused HD crop when ICS is present but ???/CCS still missing."""
    from corelib import pdf_render
    from skills.parse_standard.cover_header import supplement_cover_header
    from skills.parse_standard.paddle_engine import parse_page

    blobs: list[str] = []
    import fitz

    doc = fitz.open(pdf_path)
    page = doc[0]
    rect = page.rect
    doc.close()

    regions = [
        (0.00, 0.07, 0.38, 0.30),  # left column under ICS
        (0.00, 0.05, 0.55, 0.22),  # wider shallow strip
    ]
    for idx, (x0f, y0f, x1f, y1f) in enumerate(regions, 1):
        ccs_png = os.path.join(recover_dir, f"cover_ccs_crop_{idx}.png")
        bbox = [
            rect.x0 + rect.width * x0f,
            rect.y0 + rect.height * y0f,
            rect.x0 + rect.width * x1f,
            rect.y0 + rect.height * y1f,
        ]
        try:
            pdf_render.render_page_crop(
                pdf_path, 1, bbox, ccs_png, dpi=min(420, dpi + 80)
            )
            cimg = Image.open(ccs_png).convert("RGB")
            _light_enhance(cimg).save(ccs_png)
            r = parse_page(engine, ccs_png, 1)
            r = supplement_cover_header(engine, ccs_png, r)
            blobs.append(_page_text(r))
            for box in r.get("raw_ocr_boxes") or []:
                t = (box.get("text") or "").strip()
                if t:
                    page1.setdefault("raw_ocr_boxes", []).append(box)
        except Exception:
            continue

    blob = "\n".join(blobs)
    if not blob:
        return "", ""
    return _extract_ics_ccs(blob)


def recover_cover_ics_ccs(
    engine,
    pdf_path: str,
    out_dir: str,
    pages_dir: str,
    res_by_page: dict,
    *,
    dpi: int = 300,
) -> dict:
    from corelib import pdf_render
    from skills.parse_standard.cover_header import supplement_cover_header
    from skills.parse_standard.paddle_engine import parse_page

    out = {"ics": "", "ccs": "", "improved": False, "text": ""}
    page1 = res_by_page.get(1) or res_by_page.get("1")
    if not isinstance(page1, dict):
        page1 = {"page": 1, "blocks": [], "raw_ocr_boxes": []}

    old_ics, old_ccs = ics_ccs_from_page_results({1: page1})
    if not needs_cover_ics_recover({1: page1}, ics=old_ics, ccs=old_ccs):
        out["ics"], out["ccs"] = old_ics, old_ccs
        return out

    recover_dir = os.path.join(pages_dir, "recover")
    os.makedirs(recover_dir, exist_ok=True)
    hd_png = os.path.join(recover_dir, "cover_hd.png")
    crop_png = os.path.join(recover_dir, "cover_header_crop.png")

    need_ics = not (old_ics or "").strip()
    need_ccs = not (old_ccs or "").strip()
    print(
        f"[cover-hdr] need_ics={need_ics} need_ccs={need_ccs} "
        f"have ics={old_ics or '-'} ccs={old_ccs or '-'} hd dpi={dpi}",
        flush=True,
    )

    blobs: list[str] = []
    try:
        pdf_render.render_page_hd(pdf_path, 1, hd_png, dpi=dpi)
        try:
            img = Image.open(hd_png).convert("RGB")
            _light_enhance(img).save(hd_png)
        except OSError:
            pass
        r_full = parse_page(engine, hd_png, 1)
        r_full = supplement_cover_header(engine, hd_png, r_full)
        blobs.append(_page_text(r_full))

        import fitz

        doc = fitz.open(pdf_path)
        page = doc[0]
        rect = page.rect
        bbox = [rect.x0, rect.y0, rect.x0 + rect.width * 0.58, rect.y0 + rect.height * 0.26]
        doc.close()
        pdf_render.render_page_crop(pdf_path, 1, bbox, crop_png, dpi=min(360, dpi + 40))
        try:
            cimg = Image.open(crop_png).convert("RGB")
            _light_enhance(cimg).save(crop_png)
        except OSError:
            pass
        r_crop = parse_page(engine, crop_png, 1)
        blobs.append(_page_text(r_crop))
    except Exception as e:
        print(f"[cover-ics] recover failed: {e}", file=sys.stderr)
        return out

    blob = "\n".join(blobs)
    out["text"] = blob
    ics, ccs = _extract_ics_ccs(blob)
    out["ics"] = ics or old_ics
    out["ccs"] = ccs or old_ccs

    if not out["ccs"]:
        extra_ics, extra_ccs = _extra_ccs_recover(
            engine, pdf_path, recover_dir, page1, dpi=dpi
        )
        if extra_ccs:
            out["ccs"] = extra_ccs
        if extra_ics and not out["ics"]:
            out["ics"] = extra_ics
        if extra_ccs or extra_ics:
            blob = blob + "\n" + _page_text(page1)
            ics2, ccs2 = _extract_ics_ccs(blob)
            out["ics"] = ics2 or out["ics"]
            out["ccs"] = ccs2 or out["ccs"]

    if not (out["ics"] or out["ccs"]):
        print("[cover-hdr] no valid ICS/CCS after HD scan", flush=True)
        return out

    ics_val = (out["ics"] or "").replace("\u3001", " ")
    ccs_val = out["ccs"] or ""
    snippet_lines = []
    if ics_val:
        snippet_lines.append(f"ICS {ics_val}")
    if ccs_val:
        snippet_lines.append(f"{_FENLEI}\uff1a{ccs_val}")
    snippet = "\n".join(snippet_lines)

    merged = dict(page1)
    merged["cover_header_recover"] = True
    _inject_header_snippet(merged, snippet)

    res_by_page[1] = merged
    os.makedirs(pages_dir, exist_ok=True)
    cache = os.path.join(pages_dir, "page_0001.json")
    try:
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"[cover-ics] cache write failed: {e}", file=sys.stderr)

    out["improved"] = bool(
        (need_ics and out["ics"] and out["ics"] != old_ics)
        or (need_ccs and out["ccs"] and out["ccs"] != old_ccs)
        or ((out["ics"] or out["ccs"]) and (need_ics or need_ccs))
    )
    print(
        f"[cover-hdr] done ics={out['ics'] or '-'} ccs={out['ccs'] or '-'} "
        f"improved={out['improved']}",
        flush=True,
    )
    return out


def patch_intermediate_and_ocr_md(
    out_dir: str,
    *,
    ics: str,
    ccs: str,
) -> None:
    ic = (ics or "").strip()
    cc = (ccs or "").strip()
    if not ic and not cc:
        return

    inter_path = os.path.join(out_dir, "intermediate.json")
    if os.path.isfile(inter_path):
        try:
            data = json.loads(open(inter_path, encoding="utf-8").read())
            meta = data.setdefault("meta", {})
            if ic:
                meta["ics"] = ic
            if cc:
                meta["ccs"] = cc
            for s in data.get("sections") or []:
                if s.get("id") == "cover" or s.get("title") == _COVER_TITLE:
                    t = s.get("text") or ""
                    bits = []
                    if ic and "ICS" not in t.upper():
                        bits.append(f"ICS {ic.replace('?', ' ')}")
                    if cc and _FENLEI not in t and "CCS" not in t.upper():
                        bits.append(f"{_FENLEI}\uff1a{cc}")
                    if bits:
                        s["text"] = "\n".join(bits) + ("\n" + t if t else "")
            with open(inter_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except (OSError, json.JSONDecodeError) as e:
            print(f"[cover-ics] intermediate patch failed: {e}", file=sys.stderr)

    md_path = os.path.join(out_dir, "ocr_text.md")
    if not os.path.isfile(md_path):
        return
    try:
        text = open(md_path, encoding="utf-8").read()
    except OSError:
        return

    insert_lines = []
    if ic and not re.search(r"\bICS\b", text, re.I):
        insert_lines.append(f"ICS {ic.replace('?', ' ')}")
    fenlei_pat = re.escape(_FENLEI)
    if cc and not re.search(rf"(?:{fenlei_pat}|CCS)\b", text, re.I):
        insert_lines.append(f"{_FENLEI}\uff1a{cc}")
    if not insert_lines:
        return

    block = "\n".join(insert_lines) + "\n"
    cover_pat = rf"(##\s*{re.escape(_COVER_TITLE)}\s*\n)"
    m = re.search(cover_pat, text)
    if m:
        text = text[: m.end()] + block + text[m.end() :]
    else:
        text = f"## {_COVER_TITLE}\n\n" + block + text
    try:
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError as e:
        print(f"[cover-ics] ocr_text.md patch failed: {e}", file=sys.stderr)
