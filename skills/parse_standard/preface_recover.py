# -*- coding: utf-8 -*-
"""前言页二次 OCR：起草单位缺失时，对第 2–5 页高清重识别并替换更优结果。

与封面左上角补扫（cover_header）互补：封面补 ICS/CCS，这里补前言里的起草单位。
"""
from __future__ import annotations

import json
import os
import re

from PIL import Image, ImageFilter, ImageOps

_DRAFTER_LABEL_RE = re.compile(
    r"本(?:文件|部分|标准)(?:主要|负责)?起草(?:的)?单位(?:有)?|"
    r"本(?:文件|部分|标准)参加起草(?:的)?单位(?:有)?"
)
_ORG_HINT_RE = re.compile(
    r"(有限公司|股份公司|集团|研究总院|研究院|研究所|大学|学院|中心|"
    r"总站|分院|工厂|厂|医院|委员会|检验院|检测院|推广站|管理局|总院|"
    r"检验检疫局|出入境检验检疫局|海关)"
)


def _page_text(page_result: dict) -> str:
    """合并 blocks + raw_ocr_boxes 文本，供缺字段判据。"""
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


def corpus_text(page_results) -> str:
    if isinstance(page_results, dict):
        pages = page_results.values()
    else:
        pages = page_results or []
    return "\n".join(_page_text(pr) for pr in pages if isinstance(pr, dict))


def preface_score(text: str) -> int:
    """前言相关信号得分；越高越可能已含起草单位可抽内容。"""
    if not text:
        return 0
    s = 0
    if "前言" in text:
        s += 3
    if _DRAFTER_LABEL_RE.search(text):
        s += 8
    if "起草单位" in text:
        s += 12
    if re.search(r"(?:主要)?起草人", text):
        s += 2
    if "归口" in text or "提出并归口" in text:
        s += 2
    if re.search(r"组织(?:负责)?起草", text):
        s += 2
    if _ORG_HINT_RE.search(text):
        s += 2
    org_n = len(re.findall(
        r"(?:有限公司|股份公司|集团|研究所|研究院|中心|厂)",
        text,
    ))
    s += min(org_n, 8)
    return s


def needs_preface_recover(page_results) -> bool:
    """已有「本标准起草单位」等明确标签且单位列表充分时跳过，避免浪费 GPU。

    「本标准由…负责组织起草」及归口与起草人之间的无标签单位段不算数。
    """
    text = corpus_text(page_results)
    if not text:
        return True
    if not _DRAFTER_LABEL_RE.search(text):
        return True
    m = re.search(
        r"本(?:文件|部分|标准)(?:主要|负责)?起草(?:的)?单位(?:有)?[：:]\s*([\s\S]{0,600})|"
        r"本(?:文件|部分|标准)参加起草(?:的)?单位(?:有)?[：:]\s*([\s\S]{0,600})",
        text,
    )
    if not m:
        return True
    tail = (m.group(1) or m.group(2) or "").split("本标准")[0]
    org_n = len(re.findall(
        r"(?:有限公司|股份公司|集团|研究所|研究院|协会|中心|厂)",
        tail,
    ))
    if org_n >= 1:
        return False
    return True


def _enhance_page(img: Image.Image) -> Image.Image:
    """先抹粉底/黄章水印，再轻度增强，利于扫描前言小字。"""
    from corelib.preprocess import suppress_color_watermarks

    img = suppress_color_watermarks(img)
    gray = img.convert("L")
    gray = gray.filter(ImageFilter.MedianFilter(size=3))
    gray = ImageOps.autocontrast(gray, cutoff=1)
    return gray.convert("RGB")


# 前言正文常见纵向区间（相对页高），用于裁剪补扫以降低 GPU 显存占用
_PREFACE_CROP_BANDS = (
    (0.12, 0.72),
    (0.26, 0.44),
    (0.32, 0.58),
    (0.325, 0.355),
    (0.345, 0.375),
    (0.355, 0.385),
    (0.36, 0.52),
    (0.38, 0.46),
)


def _merge_preface_snippets(texts: list[str]) -> str:
    """合并多段裁剪 OCR，保留信息更全的前言片段。"""
    lines: list[str] = []
    seen: set[str] = set()
    for blob in texts:
        for ln in (blob or "").splitlines():
            t = ln.strip()
            if not t or t in seen:
                continue
            seen.add(t)
            lines.append(t)
    if not lines:
        return ""
    # 按常见前言顺序粗排：前言 → 提出/归口 → 组织起草 → 起草单位 → 起草人
    order = ("前言", "提出", "归口", "组织", "起草单位", "起草人")
    def _key(line: str) -> tuple[int, str]:
        for i, kw in enumerate(order):
            if kw in line:
                return (i, line)
        return (len(order), line)
    lines.sort(key=_key)
    return "\n".join(lines)


def _inject_preface_snippet(page_result: dict, snippet: str) -> None:
    """把补扫得到的前言段落注入 page blocks，供 assemble 合并。"""
    snippet = (snippet or "").strip()
    if not snippet:
        return
    blocks = list(page_result.get("blocks") or [])
    page_no = page_result.get("page", 1)
    insert_at = 0
    for i, b in enumerate(blocks):
        if b.get("type") == "heading" and "前言" in (b.get("text") or ""):
            insert_at = i + 1
            break
    blocks.insert(
        insert_at,
        {
            "type": "paragraph",
            "text": snippet,
            "page": page_no,
            "from_preface_crop": True,
        },
    )
    page_result["blocks"] = blocks


def _recover_page_crops(
    engine,
    pdf_path: str,
    pno: int,
    pages_dir: str,
    *,
    crop_dpi: int = 240,
) -> tuple[str, int]:
    """对单页前言区域裁剪 OCR。返回 (合并文本, 得分)。"""
    from corelib import pdf_render
    from skills.parse_standard.paddle_engine import parse_page

    hd_dir = os.path.join(pages_dir, "raw_preface_hd")
    os.makedirs(hd_dir, exist_ok=True)
    base_png = os.path.join(hd_dir, f"page_{pno:04d}_cropbase.png")
    pdf_render.render_page_hd(pdf_path, pno, base_png, dpi=crop_dpi)
    img = _enhance_page(Image.open(base_png).convert("RGB"))
    w, h = img.size
    snippets: list[str] = []
    for i, (y0, y1) in enumerate(_PREFACE_CROP_BANDS):
        crop = img.crop((int(w * 0.06), int(h * y0), int(w * 0.94), int(h * y1)))
        cpng = os.path.join(hd_dir, f"page_{pno:04d}_crop{i}.png")
        crop.save(cpng)
        r = parse_page(engine, cpng, pno)
        snippets.append(_page_text(r))
    merged = _merge_preface_snippets(snippets)
    return merged, preface_score(merged)


def _candidate_pages(res_by_page: dict, *, max_page: int = 5) -> list[int]:
    """候选前言页：通常第 2–5 页（封面是 1）。"""
    if not res_by_page:
        return []
    last = max(int(p) for p in res_by_page)
    hi = min(max_page, last)
    return [p for p in range(2, hi + 1) if p in res_by_page]


def recover_preface_pages(
    engine,
    pdf_path: str,
    out_dir: str,
    pages_dir: str,
    res_by_page: dict,
    *,
    fallback_dpi: int = 280,
    max_page: int = 5,
) -> int:
    """对缺起草单位的文档，高清重跑早期页。返回替换页数。"""
    from corelib import pdf_render
    from skills.parse_standard.paddle_engine import parse_page

    if not needs_preface_recover(res_by_page):
        return 0

    candidates = _candidate_pages(res_by_page, max_page=max_page)
    if not candidates:
        return 0

    hd_dir = os.path.join(pages_dir, "raw_preface_hd")
    os.makedirs(hd_dir, exist_ok=True)

    print(
        f"[preface] 起草单位缺失，对 p{candidates[0]}-p{candidates[-1]} "
        f"高清补扫(dpi={fallback_dpi})",
        flush=True,
    )
    improved = 0
    for pno in candidates:
        old = res_by_page.get(pno) or {}
        old_text = _page_text(old)
        old_score = preface_score(old_text)
        # 本页已有明确起草单位标签则跳过
        if old_score >= 8 and _DRAFTER_LABEL_RE.search(old_text):
            continue

        hd_png = os.path.join(hd_dir, f"page_{pno:04d}.png")
        try:
            pdf_render.render_page_hd(pdf_path, pno, hd_png, dpi=fallback_dpi)
            try:
                img = Image.open(hd_png).convert("RGB")
                _enhance_page(img).save(hd_png)
            except OSError:
                pass
            r2 = parse_page(engine, hd_png, pno)
            r2.setdefault("page", pno)
            r2["preface_recover"] = True
            new_text = _page_text(r2)
            new_score = preface_score(new_text)
        except Exception as e:
            print(f"  [preface] p{pno} 全页补扫失败: {e}", flush=True)
            r2 = None
            new_text = ""
            new_score = 0
        else:
            pass

        if not _DRAFTER_LABEL_RE.search(new_text):
            try:
                crop_text, crop_score = _recover_page_crops(
                    engine, pdf_path, pno, pages_dir, crop_dpi=min(240, fallback_dpi),
                )
                if crop_score > new_score and crop_text:
                    print(
                        f"  [preface] p{pno} 裁剪补扫更优(score {new_score}->{crop_score})",
                        flush=True,
                    )
                    if r2 is None:
                        r2 = dict(old)
                        r2["page"] = pno
                    r2["preface_recover"] = True
                    r2["preface_crop"] = True
                    _inject_preface_snippet(r2, crop_text)
                    new_text = _page_text(r2)
                    new_score = preface_score(new_text)
            except Exception as e:
                print(f"  [preface] p{pno} 裁剪补扫失败: {e}", flush=True)

        if r2 is None:
            continue

        # 更优：前言信号更高；或旧页几乎无前言信号且新页有内容显著更多
        better = new_score > old_score
        if not better and old_score == 0 and new_score > 0:
            better = True
        if (
            not better
            and new_score >= old_score
            and new_score > 0
            and len(new_text) > max(80, int(len(old_text) * 1.15))
        ):
            better = True

        if better:
            res_by_page[pno] = r2
            cache = os.path.join(pages_dir, f"page_{pno:04d}.json")
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(r2, f, ensure_ascii=False, indent=2)
            improved += 1
            print(
                f"  [preface] p{pno} 更优(score {old_score}->{new_score})，已替换",
                flush=True,
            )
            # 已找回起草单位标签则可提前结束
            if _DRAFTER_LABEL_RE.search(new_text):
                break
        else:
            print(
                f"  [preface] p{pno} 未更优(score {old_score}->{new_score})，保留首跑",
                flush=True,
            )

    return improved


def inject_preface_paragraphs(page_results: list) -> int:
    """若 boxes 里已有起草单位而 blocks 丢失，补一段 paragraph 供 assemble 入文。

    不重跑 OCR，仅结构修补。返回注入页数。
    """
    injected = 0
    for pr in page_results or []:
        blocks = pr.get("blocks") or []
        block_text = "\n".join(
            (b.get("text") or b.get("title") or "") for b in blocks
        )
        if _DRAFTER_LABEL_RE.search(block_text):
            continue
        boxes = pr.get("raw_ocr_boxes") or []
        if not boxes:
            continue
        # 按阅读顺序拼 boxes
        ordered = sorted(
            boxes,
            key=lambda b: (float(b.get("cy") or 0), float(b.get("cx") or 0)),
        )
        box_text = "\n".join(
            (b.get("text") or "").strip()
            for b in ordered
            if (b.get("text") or "").strip()
        )
        if not _DRAFTER_LABEL_RE.search(box_text):
            continue
        # 截取前言相关片段，避免整页塞进一段
        snippet = box_text
        m = re.search(
            r"((?:本(?:文件|部分|标准).{0,24}起草单位)[\s\S]{0,900}"
            r"(?:起草人|首次发布|范围))",
            box_text,
        )
        if m:
            snippet = m.group(1)
        elif len(snippet) > 1200:
            # 取含「起草」附近窗口
            i = snippet.find("起草")
            if i < 0:
                i = snippet.find("归口")
            if i >= 0:
                snippet = snippet[max(0, i - 80) : i + 900]
            else:
                snippet = snippet[:1200]

        page_no = pr.get("page", 1)
        blocks = list(blocks)
        # 插到靠前位置（封面后）
        insert_at = 0
        for i, b in enumerate(blocks):
            if b.get("type") == "heading" and "前言" in (b.get("text") or ""):
                insert_at = i + 1
                break
            if b.get("type") == "heading" and re.match(
                r"^\d+", (b.get("number") or b.get("text") or "").strip()
            ):
                insert_at = i
                break
        blocks.insert(
            insert_at,
            {
                "type": "paragraph",
                "text": snippet.strip(),
                "page": page_no,
                "from_preface_boxes": True,
            },
        )
        pr["blocks"] = blocks
        injected += 1
    return injected
