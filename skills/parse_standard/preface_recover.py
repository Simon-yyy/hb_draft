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
    r"本(?:文件|部分|标准|规范|规程)(?:方法[一二三四五六七八九十\d]+)?(?:主要|负责)?起草(?:的)?单位(?:有)?|"
    r"本(?:文件|部分|标准|规范|规程)参加起草(?:的)?单位(?:有)?"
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


# 起草单位名单残缺 / 水印干扰的强信号（命中则强制高清补扫）
_DRAFTER_DAMAGE_RE = re.compile(
    r"成都）有限公司|有限合[、。]|股份有限公司保|公司保（|"
    r"字化城市|指挥史心|。究院有限公司|"
    r"邦营凭环|邦普品环|邦中普|器除色请|中金岭有色|天齐理业|"
    r"、[）)]|(?:^|[、，,])[）)]|"
    r"（有限合(?!伙)|"
    # 二值化/折行打烂：宜和   a、公司添
    r"公司添|[\u4e00-\u9fff]{2,}\s{2,}a\b"
)
# 嵌进前言正文的水印字样（住房/工信公开稿常见）
_PREFACE_WATERMARK_RE = re.compile(
    r"信息公开|浏览专用|仅供参考|标准全文公开系统|"
    r"std\.(?:miit|samr|nea)|www\.miit\.gov|"
    r"住房和城乡建设部政务|"
    r"防伪(?:专用|标识)|试(?:用|读)(?:版本|稿)?"
)
_ORG_HINT_IN_TAIL = re.compile(
    r"(?:有限责任公司|有限公司|股份公司|集团|研究所|研究院|协会|中心|厂|大学|学院)"
)


def _labeled_drafter_tail(text: str, *, span: int = 1000) -> str:
    """取出「起草单位：」后一小段，供质量门判断。"""
    if not text:
        return ""
    m = re.search(
        r"本(?:文件|部分|标准|规范|规程)(?:主要|负责)?起草(?:的)?单位(?:有)?[：:]\s*([\s\S]{0,%d})|"
        r"本(?:文件|部分|标准|规范|规程)参加起草(?:的)?单位(?:有)?[：:]\s*([\s\S]{0,%d})"
        % (span, span),
        text,
    )
    if not m:
        return ""
    tail = (m.group(1) or m.group(2) or "")
    # 截到起草人/下一标签，避免吞正文
    tail = re.split(
        r"本(?:文件|部分|标准).{0,12}(?:主要)?起草人|"
        r"本(?:文件|标准)为?首次发布|"
        r"本标准为首次发布",
        tail,
        maxsplit=1,
    )[0]
    return tail


def _drafter_list_looks_truncated(text: str, tail: str) -> str:
    """名单半截/折行打烂时返回原因，否则空串。

    典型：已抽出第一家「…检测院[…中心]」，后面「温州市宜和   a / 公司添」被吃掉，
    旧逻辑因 org_n>=1 误判为足够而跳过补扫。
    """
    t = (tail or "").strip()
    if not t:
        return "有起草单位标签但名单为空"
    if _DRAFTER_DAMAGE_RE.search(t):
        return "名单含截断/粘连/错字残片"
    # 顿号后半截单位名（无公司/院/中心等后缀）就结束
    if re.search(
        r"[、，]\s*[\u4e00-\u9fff]{2,12}\s*$",
        t,
    ) and not _ORG_HINT_IN_TAIL.search(t[-18:]):
        return "顿号后单位名未写完"
    # 有顿号说明多家，但组织词很少，且标签后迟迟不见起草人 → 后半截 OCR 丢了
    org_n = len(_ORG_HINT_IN_TAIL.findall(t))
    m = re.search(r"起草单位[：:]", text or "")
    if m and "、" in t and org_n <= 2:
        after = (text or "")[m.end() : m.end() + 900]
        if not re.search(r"(?:主要)?起草人", after):
            return "名单疑截断且缺起草人"
    return ""


def needs_preface_recover(page_results) -> bool:
    """已有「本标准起草单位」等明确标签且单位列表充分时跳过，避免浪费 GPU。

    「本标准由…负责组织起草」及归口与起草人之间的无标签单位段不算数。
    仅有一家单位词但名单像折行截断时仍补扫。
    """
    text = corpus_text(page_results)
    if not text:
        return True
    if not _DRAFTER_LABEL_RE.search(text):
        return True
    tail = _labeled_drafter_tail(text, span=600)
    if not tail:
        return True
    if _drafter_list_looks_truncated(text, tail):
        return True
    org_n = len(_ORG_HINT_IN_TAIL.findall(tail))
    if org_n >= 1:
        return False
    return True


def should_force_preface_recover(page_results) -> tuple[bool, str]:
    """质量门：名单已有但不干净/疑水印截断时，强制高清补扫。

    返回 (是否强制, 原因)。缺标签/无单位仍由 needs_preface_recover 处理。
    """
    text = corpus_text(page_results)
    if not text or not _DRAFTER_LABEL_RE.search(text):
        return False, ""
    tail = _labeled_drafter_tail(text, span=1200)
    reason = _drafter_list_looks_truncated(text, tail)
    if reason:
        return True, reason
    if _PREFACE_WATERMARK_RE.search(tail):
        return True, "起草单位段含水印字样"
    # 折行截断：括号未闭合或「有限合」未成「有限合伙」
    if re.search(r"（[^）]{0,12}$", (tail or "").strip()):
        return True, "单位名括号未闭合"
    org_n = len(_ORG_HINT_IN_TAIL.findall(tail))
    # 名单首句单位很少，但标签后窗口里公司词明显更多 → 典型水印扫残后半截掉出名单
    first_sent = re.split(r"[。．]", tail, maxsplit=1)[0]
    org_head = len(_ORG_HINT_IN_TAIL.findall(first_sent))
    m = re.search(r"起草单位[：:]", text)
    if m and org_head <= 4:
        window = text[m.end() : m.end() + 1500]
        window = re.split(
            r"本(?:文件|部分|标准).{0,12}(?:主要)?起草人",
            window,
            maxsplit=1,
        )[0]
        rich = len(_ORG_HINT_IN_TAIL.findall(window))
        if rich >= org_head + 4 and rich >= 6:
            return True, f"名单偏少({org_head})但页内单位词多({rich})"
    # 前言页出现水印，且名单偏短或含明显折行粘连空格碎片
    pref_zone = text
    m_pref = re.search(r"前言([\s\S]{0,3500})", text)
    if m_pref:
        pref_zone = m_pref.group(0)
    if _PREFACE_WATERMARK_RE.search(pref_zone) and org_n <= 6:
        # 同时有「境科技股」「东环境」类水印切断痕迹
        if re.search(
            r"境科技股|东环境科技|科\s*技股份|保（中国）|信息公开",
            pref_zone,
        ):
            return True, "前言水印+名单偏短"
    return False, ""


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


def _org_count_hint(text: str) -> int:
    return len(
        re.findall(
            r"(?:有限责任公司|有限公司|股份公司|研究院|研究所|大学|学院|总院|中心|厂)",
            text or "",
        )
    )


def recover_preface_pages(
    engine,
    pdf_path: str,
    out_dir: str,
    pages_dir: str,
    res_by_page: dict,
    *,
    fallback_dpi: int = 280,
    max_page: int = 5,
    force: bool = False,
) -> int:
    """对缺起草单位的文档，高清重跑早期页。返回替换页数。

    force=True：即使已有标签也重扫（用于水印残缺/粘连名单）。
    未显式 force 时，质量门命中也会自动升为强制补扫。
    """
    from corelib import pdf_render
    from skills.parse_standard.paddle_engine import parse_page

    auto_force, force_reason = should_force_preface_recover(res_by_page)
    if auto_force:
        force = True

    if not force and not needs_preface_recover(res_by_page):
        return 0

    candidates = _candidate_pages(res_by_page, max_page=max_page)
    if not candidates:
        return 0

    hd_dir = os.path.join(pages_dir, "raw_preface_hd")
    os.makedirs(hd_dir, exist_ok=True)

    if force and force_reason:
        reason = f"质量门强制补扫({force_reason})"
    elif force:
        reason = "强制补扫水印残缺"
    else:
        reason = "起草单位缺失"
    print(
        f"[preface] {reason}，对 p{candidates[0]}-p{candidates[-1]} "
        f"高清补扫(dpi={fallback_dpi})",
        flush=True,
    )
    improved = 0
    for pno in candidates:
        old = res_by_page.get(pno) or {}
        old_text = _page_text(old)
        old_score = preface_score(old_text)
        old_orgs = _org_count_hint(old_text)
        # 非强制：本页已有明确起草单位标签则跳过
        if (
            not force
            and old_score >= 8
            and _DRAFTER_LABEL_RE.search(old_text)
        ):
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

        # 强制或全页未出标签时，再试裁剪补扫
        if force or not _DRAFTER_LABEL_RE.search(new_text):
            try:
                crop_text, crop_score = _recover_page_crops(
                    engine, pdf_path, pno, pages_dir, crop_dpi=min(240, fallback_dpi),
                )
                use_crop = crop_text and (
                    crop_score > new_score
                    or (
                        force
                        and _org_count_hint(crop_text) > _org_count_hint(new_text)
                    )
                )
                if use_crop:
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

        new_orgs = _org_count_hint(new_text)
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
        # 强制：单位数明显更多也算更优（水印残缺常见）
        if force and new_orgs >= old_orgs + 2 and _DRAFTER_LABEL_RE.search(new_text):
            better = True
        if force and new_orgs > old_orgs and new_score >= max(8, old_score - 2):
            better = True

        if better:
            res_by_page[pno] = r2
            cache = os.path.join(pages_dir, f"page_{pno:04d}.json")
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(r2, f, ensure_ascii=False, indent=2)
            improved += 1
            print(
                f"  [preface] p{pno} 更优(score {old_score}->{new_score}, "
                f"orgs {old_orgs}->{new_orgs})，已替换",
                flush=True,
            )
            # 已找回起草单位标签则可提前结束（强制时也要求单位够多）
            if _DRAFTER_LABEL_RE.search(new_text) and (not force or new_orgs >= 3):
                break
        else:
            print(
                f"  [preface] p{pno} 未更优(score {old_score}->{new_score}, "
                f"orgs {old_orgs}->{new_orgs})，保留首跑",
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
