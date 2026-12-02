# -*- coding: utf-8 -*-
"""从封面页 OCR 结果提取 meta 与封面正文。"""
import json
import os
import re

_STD_NO_RE = re.compile(
    r"(?:GB/T|GB|QX/T|YY/T|HG/T|QB/T|AQ|Q/[\w\u4e00-\u9fff]+)\s*[\d．.\-—]+(?:[-—]\d{4})?",
    re.I,
)
_DATE_PUB_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布"
)
_DATE_IMPL_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*实施"
)
_SIMPLE_DATE_RE = re.compile(
    r"(\d{4})\s*[-—./年]\s*(\d{1,2})\s*[-—./月]\s*(\d{1,2})\s*日?"
)
_DATE_BOTH_LINE_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布"
    r".{0,40}?"
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*实施"
)
_ICS_RE = re.compile(
    r"ICS\s*[：:]?\s*(\d{2})\s*[.\-．—\s]+\s*(\d{2,3})(?:\s*[.\-．—]\s*(\d{1,3}))?",
    re.I,
)
_ICS_NUM_RE = re.compile(r"^(\d{2}\.\d{2,3}(?:\.\d{1,3})?)$")
_CCS_RE = re.compile(r"CCS\s*([A-Z])\s*(\d{1,3})", re.I)
_CCS_COMPACT_RE = re.compile(r"CCS([A-Z])\s*(\d{1,3})", re.I)
_CCS_FENLEI_RE = re.compile(r"分类号\s*[：:]?\s*([A-Z])\s*(\d{1,3})", re.I)
_CCS_PAIR_RE = re.compile(r"^([A-Z])\s*(\d{1,3})$")
_TRIAL_NOISE_RE = re.compile(
    r"(click\s*to\s*buy|pdf-?xchange|docu-?track|www\.)", re.I
)
# ICS 与无标签 CCS 之间常见水印/残片
_CCS_SKIP_LINE_RE = re.compile(
    r"^(?:"
    r"\.?|"
    r"[A-Za-z0-9._/\-]{0,6}(?:gov|miit|std|yov|ov|www|http|caea)[A-Za-z0-9._/\-]*|"
    r"[A-Za-z]{1,4}\.[A-Za-z]{1,4}|"
    r"\.[A-Za-z]{2,4}|"
    r"QB|NB|GB|YY|HG|AQ|DB|QX"
    r")$",
    re.I,
)
_ORG_HINTS = ("发布", "总局", "委员会", "部", "局", "院", "中心", "公司")


def _empty_meta() -> dict:
    return {
        "standard_number": "",
        "replaced_standard_number": "",
        "title": "",
        "issuing_org": "",
        "publish_date": "",
        "implement_date": "",
        "ics": "",
        "ccs": "",
        "sub_standards": [],
    }


def _norm_date(s: str) -> str:
    m = re.search(
        r"(\d{4})\s*[-—./年]\s*(\d{1,2})\s*[-—./月]\s*(\d{1,2})",
        s or "",
    )
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return (s or "").strip()


def _norm_std_no(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _norm_ccs(letter: str, num: str) -> str:
    num = (num or "").strip()
    letter = (letter or "").strip().upper()
    if not letter or not num:
        return ""
    return f"{letter} {num.zfill(2) if len(num) <= 2 else num}"


def _page_text_lines(page_result: dict) -> list[str]:
    """按阅读顺序收集单页文本行（优先 raw_ocr_boxes 的纵向位置）。"""
    boxes = page_result.get("raw_ocr_boxes") or []
    if boxes:
        items = sorted(boxes, key=lambda b: (b.get("cy", 0), b.get("cx", 0)))
        return [b.get("text", "").strip() for b in items if b.get("text", "").strip()]
    lines = []
    for blk in page_result.get("blocks") or []:
        t = (blk.get("text") or "").strip()
        if t:
            lines.append(t)
    return lines


def _meta_line_key(line: str) -> str | None:
    """封面元信息行的去重键；非元信息返回 None。

    同一类字段（ICS/CCS/备案号）在封面只保留首次出现，
    即使 OCR 把分隔符识别成 ; / : 或漏了空格。
    """
    s = (line or "").strip()
    if not s:
        return None
    if re.match(r"^ICS\b", s, re.I) or _ICS_NUM_RE.match(s):
        return "ics"
    if (
        re.match(r"^CCS\b", s, re.I)
        or re.match(r"^CCS[A-Z]\s*\d{1,3}$", s, re.I)
        or _CCS_PAIR_RE.match(s)
        or re.fullmatch(r"[A-Z]\s*\d{1,3}", s)
    ):
        return "ccs"
    if s.startswith("备案号"):
        return "filing"
    return None


def dedupe_cover_lines(lines: list[str]) -> list[str]:
    """封面正文去重：ICS/CCS/备案号只保留首次；相邻完全重复行去掉。"""
    out: list[str] = []
    seen_meta: set[str] = set()
    for line in lines:
        s = (line or "").strip()
        if not s:
            continue
        key = _meta_line_key(s)
        if key:
            if key in seen_meta:
                continue
            seen_meta.add(key)
        if out and out[-1] == s:
            continue
        out.append(s)
    return out


def _header_boxes(boxes: list, page_height: float = 0) -> list:
    if not boxes:
        return []
    if page_height > 0:
        header = [b for b in boxes if b.get("cy", 0) <= page_height * 0.22]
        if header:
            return header
    max_cy = max((b.get("cy", 0) for b in boxes), default=0)
    if max_cy > 400:
        header = [b for b in boxes if b.get("cy", 0) <= max_cy * 0.22]
        if header:
            return header
    return sorted(boxes, key=lambda b: b.get("cy", 0))[:12]


def _group_rows(boxes: list, tolerance: float = 35) -> list[list[dict]]:
    if not boxes:
        return []
    items = sorted(boxes, key=lambda b: (b.get("cy", 0), b.get("cx", 0)))
    rows: list[list[dict]] = []
    for box in items:
        cy = box.get("cy", 0)
        placed = False
        for row in rows:
            if abs(row[0].get("cy", 0) - cy) <= tolerance:
                row.append(box)
                placed = True
                break
        if not placed:
            rows.append([box])
    for row in rows:
        row.sort(key=lambda b: b.get("cx", 0))
    return rows


def _format_ics(m: re.Match) -> str:
    """从 ICS 正则匹配组拼完整编号（含第三段 71.100.60）。"""
    a, b, c = m.group(1), m.group(2), m.group(3)
    out = f"{a}.{b}"
    if c:
        out += f".{c}"
    return f"ICS {out}"


def _infer_ccs_letter(ics: str, ccs: str) -> str:
    """数字-only 的 CCS 按 ICS 大类做保守推断（仅覆盖常见、确定性高的映射）。"""
    if not ccs:
        return ccs
    m = re.fullmatch(r"(\d{1,3})", ccs.strip())
    if not m:
        return ccs
    num = m.group(1)
    ics_u = (ics or "").upper()
    if ics_u.startswith("ICS 73."):
        return _norm_ccs("D", num)  # 73 采矿/煤炭 → CCS D
    return ""  # 无法推断时不保留纯数字（常为标准号碎片如 17）


def _extract_ics_ccs(lines: list[str], boxes: list | None = None) -> dict:
    """从封面行文本与页眉 OCR 框提取 ICS / CCS。"""
    out = {"ics": "", "ccs": ""}
    joined = "\n".join(lines)

    m = _ICS_RE.search(joined)
    if m:
        out["ics"] = _format_ics(m)

    if not out["ics"]:
        for line in lines[:12]:
            if _TRIAL_NOISE_RE.search(line):
                continue
            m = _ICS_NUM_RE.match(line.strip())
            if m:
                out["ics"] = f"ICS {m.group(1)}"
                break

    # 优先「分类号：X10」（轻工封面常见，不写 CCS 字样）
    m = _CCS_FENLEI_RE.search(joined)
    if m:
        out["ccs"] = _norm_ccs(m.group(1), m.group(2))

    if not out["ccs"]:
        for pat in (_CCS_RE, _CCS_COMPACT_RE):
            m = pat.search(joined)
            if m:
                out["ccs"] = _norm_ccs(m.group(1), m.group(2))
                break

    if not out["ccs"]:
        # 优先：ICS 下方紧邻（可夹水印）的无标签「Y 58」行
        for i, line in enumerate(lines[:24]):
            s = (line or "").strip()
            if not re.match(r"^ICS\b", s, re.I):
                continue
            m_tail = re.search(
                r"(?:ICS\s*\d{2}(?:[.\-．—\s]+\d{2,3})+)\s+([A-Z])\s*(\d{1,3})\s*$",
                s,
                re.I,
            )
            if m_tail:
                out["ccs"] = _norm_ccs(m_tail.group(1), m_tail.group(2))
                break
            for j in range(i + 1, min(i + 10, len(lines))):
                t = (lines[j] or "").strip()
                if not t or _CCS_SKIP_LINE_RE.match(t) or _TRIAL_NOISE_RE.search(t):
                    continue
                m = _CCS_PAIR_RE.match(t)
                if m:
                    out["ccs"] = _norm_ccs(m.group(1), m.group(2))
                    break
                if re.search(r"[\u4e00-\u9fff]", t) or re.match(
                    r"^(备案号|代替|发布|实施)\b", t
                ):
                    break
            break
    if not out["ccs"]:
        for line in lines[:12]:
            if _TRIAL_NOISE_RE.search(line):
                continue
            m = _CCS_PAIR_RE.match(line.strip())
            if m:
                out["ccs"] = _norm_ccs(m.group(1), m.group(2))
                break

    header = _header_boxes(boxes or [])
    if header:
        page_h = max((b.get("cy", 0) for b in boxes or []), default=0)
        for row in _group_rows(header):
            texts = [b.get("text", "").strip() for b in row if b.get("text", "").strip()]
            row_text = " ".join(texts)
            if not out["ics"]:
                m = _ICS_RE.search(row_text)
                if m:
                    out["ics"] = _format_ics(m)
                else:
                    for t in texts:
                        if _TRIAL_NOISE_RE.search(t):
                            continue
                        m = _ICS_NUM_RE.match(t)
                        if m:
                            out["ics"] = f"ICS {m.group(1)}"
                            break
            if not out["ccs"]:
                m = _CCS_RE.search(row_text) or _CCS_COMPACT_RE.search(row_text)
                if m:
                    out["ccs"] = _norm_ccs(m.group(1), m.group(2))
                else:
                    letters = [t for t in texts if re.fullmatch(r"[A-Z]", t)]
                    nums = [t for t in texts if re.fullmatch(r"\d{1,3}", t)]
                    if letters and nums:
                        out["ccs"] = _norm_ccs(letters[0], nums[0])
                    else:
                        for t in texts:
                            m = _CCS_PAIR_RE.match(t)
                            if m:
                                out["ccs"] = _norm_ccs(m.group(1), m.group(2))
                                break
            if out["ics"] and out["ccs"]:
                break

        if not out["ccs"] and page_h:
            nums = []
            letters = []
            for b in header:
                t = b.get("text", "").strip()
                if _TRIAL_NOISE_RE.search(t):
                    continue
                if re.fullmatch(r"[A-Z]", t):
                    letters.append((b.get("cy", 0), t))
                elif re.fullmatch(r"\d{2}", t):
                    nums.append((b.get("cy", 0), t))
            for num_cy, num in sorted(nums):
                best_letter = ""
                best_dy = 9999.0
                for cy, letter in letters:
                    dy = abs(cy - num_cy)
                    if dy < best_dy:
                        best_dy = dy
                        best_letter = letter
                if best_letter and best_dy <= 80:
                    out["ccs"] = _norm_ccs(best_letter, num)
                    break
                if not out["ccs"]:
                    out["ccs"] = num

    out["ccs"] = _infer_ccs_letter(out["ics"], out["ccs"])
    return out


def detect_sub_standard_boundaries(page_results: list) -> list[dict]:
    """CR-14: 识别 PDF 内部多个合订/连续标准的次级封面与起始页边界。"""
    sub_standards = []
    if not page_results or len(page_results) < 2:
        return sub_standards

    for pr in page_results:
        pno = pr.get("page", 0)
        if pno <= 1:
            continue
        lines = dedupe_cover_lines(_page_text_lines(pr))
        joined = "\n".join(lines)
        # 判定是否为次级封面：明确有独立标准号，且含有国家/行业标准抬头或发布/实施
        if pr.get("is_cover") or ("中华人民共和国" in joined and any(k in joined for k in ("国家标准", "行业标准", "发布", "实施"))):
            if "规范性引用文件" in joined or (lines and ("附录" in lines[0] or "前言" in lines[0])):
                continue
            sub_sn = ""
            for l in lines:
                if "代替" in l:
                    continue
                m = _STD_NO_RE.search(l)
                if m:
                    sub_sn = _norm_std_no(m.group(0))
                    break
            if sub_sn:
                sub_title = ""
                for l in lines:
                    if _STD_NO_RE.search(l) or any(k in l for k in ("ICS", "CCS", "发布", "实施", "中华人民共和国")):
                        continue
                    cjk = len(re.findall(r"[\u4e00-\u9fff]", l))
                    if cjk >= 4 and len(l) <= 40:
                        sub_title = l.strip()
                        break
                sub_standards.append({
                    "standard_number": sub_sn,
                    "title": sub_title,
                    "start_page": pno,
                    "reason": "secondary_cover_detected",
                })
    return sub_standards


def extract_cover_from_pages(page_results: list) -> dict:
    """从逐页结果提取封面信息。

    返回 {meta, cover_text, cover_page}。
    """
    if not page_results:
        return {"meta": _empty_meta(), "cover_text": "", "cover_page": 0}

    cover_pr = None
    for pr in page_results:
        if pr.get("is_cover"):
            cover_pr = pr
            break
    if cover_pr is None:
        for pr in page_results:
            if pr.get("page") == 1:
                cover_pr = pr
                break
    if cover_pr is None:
        cover_pr = page_results[0]

    pno = cover_pr.get("page", 1)
    lines = dedupe_cover_lines(_page_text_lines(cover_pr))
    cover_text = "\n".join(lines)
    meta = _empty_meta()
    boxes = cover_pr.get("raw_ocr_boxes") or []

    codes = _extract_ics_ccs(lines, boxes)
    meta["ics"] = codes["ics"]
    meta["ccs"] = codes["ccs"]

    for line in lines:
        if _TRIAL_NOISE_RE.search(line):
            continue
        if "代替" in line:
            m_rep = _STD_NO_RE.search(line)
            if m_rep and not meta.get("replaced_standard_number"):
                meta["replaced_standard_number"] = _norm_std_no(m_rep.group(0))
            continue
        m = _STD_NO_RE.search(line)
        if m and not meta["standard_number"]:
            meta["standard_number"] = _norm_std_no(m.group(0))
        m_both = _DATE_BOTH_LINE_RE.search(line)
        if m_both:
            meta["publish_date"] = _norm_date(m_both.group(1))
            meta["implement_date"] = _norm_date(m_both.group(2))
            continue
        m = _DATE_PUB_RE.search(line)
        if m:
            meta["publish_date"] = _norm_date(m.group(1))
        elif "发布" in line and not meta["publish_date"]:
            dm = _SIMPLE_DATE_RE.search(line)
            if dm:
                meta["publish_date"] = _norm_date(dm.group(0))
        m = _DATE_IMPL_RE.search(line)
        if m:
            meta["implement_date"] = _norm_date(m.group(1))
        elif "实施" in line and not meta["implement_date"]:
            dm = _SIMPLE_DATE_RE.search(line)
            if dm:
                meta["implement_date"] = _norm_date(dm.group(0))

    title_candidates = []
    for line in lines:
        if re.match(r"^(ICS|CCS)", line, re.I):
            continue
        if _STD_NO_RE.search(line):
            continue
        if _ICS_NUM_RE.match(line.strip()):
            continue
        if _CCS_PAIR_RE.match(line.strip()):
            continue
        if _SIMPLE_DATE_RE.search(line) and ("发布" in line or "实施" in line):
            continue
        if _TRIAL_NOISE_RE.search(line):
            continue
        if re.fullmatch(r"[\d\s\-—/年月日]+", line):
            continue
        if re.fullmatch(r"[A-Za-z0-9\s\.\-_,;:()+\d]+", line):
            continue
        if any(h in line for h in _ORG_HINTS):
            continue
        cjk = len(re.findall(r"[\u4e00-\u9fff]", line))
        if "行业标准" in line or "国家标准" in line or "团体标准" in line or "企业标准" in line:
            continue
        if line.startswith("中华人民共和国") and "标准" not in line:
            continue
        if cjk >= 4:
            title_candidates.append((cjk, line))
    if title_candidates:
        # 去掉被更长候选包含的短片段（如「中华人民共和国安全」vs 完整标准名）
        filtered = []
        texts = [t for _, t in title_candidates]
        for cjk, line in title_candidates:
            if any(line != other and line in other for other in texts):
                continue
            filtered.append((cjk, line))
        pool = filtered or title_candidates
        meta["title"] = max(pool, key=lambda x: (x[0], len(x[1])))[1]

    for line in lines:
        if _SIMPLE_DATE_RE.fullmatch(line.strip()):
            continue
        if "发布" in line and len(line) <= 40:
            org = re.sub(r"\d{4}[-—/年].*", "", line)
            org = re.sub(r"(发布|颁布).*$", "", org).strip()
            if org and len(org) >= 3 and not re.search(r"\d", org):
                meta["issuing_org"] = org
                break
    for line in lines:
        if line.endswith("发布") or line.endswith("颁布"):
            org = re.sub(r"(发布|颁布)$", "", line).strip()
            if org and len(org) >= 4 and not re.fullmatch(r"\d{4}[-—/]\d{1,2}[-—/]\d{1,2}", org):
                meta["issuing_org"] = org
                break
    if not meta["issuing_org"]:
        for line in lines:
            if any(k in line for k in ("总局", "监督管理局", "标准化委员会")):
                org = line.replace("发布", "").strip()
                if org and len(org) >= 4:
                    meta["issuing_org"] = org
                    break

    meta["sub_standards"] = detect_sub_standard_boundaries(page_results)
    return {"meta": meta, "cover_text": cover_text, "cover_page": pno}


def make_cover_section(cover_text: str, cover_page: int) -> dict:
    """构造章节树中的「封面」节点。"""
    return {
        "id": "cover",
        "number": "",
        "title": "封面",
        "level": 1,
        "text": cover_text or "",
        "page": cover_page or 1,
        "children": [],
        "is_watermark": False,
        "watermark_reason": "",
    }


def _has_cover_section(sections: list) -> bool:
    for s in sections:
        if s.get("id") == "cover" or s.get("title") == "封面":
            return True
    return False


def merge_meta(existing: dict, extracted: dict) -> dict:
    """用提取结果补全 meta，不覆盖已有非空字段。"""
    out = dict(existing or {})
    for k, v in (extracted or {}).items():
        if not v:
            continue
        old = out.get(k)
        if not old:
            out[k] = v
            continue
        if k == "ccs":
            old_s = str(old).strip()
            new_s = str(v).strip()
            if re.fullmatch(r"\d{1,3}", old_s) and re.fullmatch(r"[A-Z]\s+\d{1,3}", new_s):
                out[k] = new_s
                continue
        if k == "issuing_org" and re.search(r"\d", str(old)) and not re.search(r"\d", str(v)):
            out[k] = v
    return out


def enrich_intermediate_cover(data: dict, out_dir: str, *, persist: bool = False) -> dict:
    """对已有 intermediate 补封面（无需重跑 OCR，读 pages/page_0001.json）。

    persist=True 时写回 intermediate.json（供 stage1 之后或单独补全用）。
    """
    data = dict(data)
    meta = dict(data.get("meta") or {})
    sections = list(data.get("sections") or [])

    need_section = not _has_cover_section(sections)
    need_fields = not all(meta.get(k) for k in ("standard_number", "title", "ics", "ccs"))

    if not need_fields and not need_section:
        return data

    page_path = os.path.join(out_dir, "pages", "page_0001.json")
    if not os.path.exists(page_path):
        return data

    try:
        pr = json.load(open(page_path, encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return data

    info = extract_cover_from_pages([pr])
    changed = False
    new_meta = merge_meta(meta, info["meta"])
    if new_meta != meta:
        data["meta"] = new_meta
        changed = True
    if need_section and info.get("cover_text"):
        sections.insert(0, make_cover_section(info["cover_text"], info.get("cover_page", 1)))
        data["sections"] = sections
        changed = True
    if changed and persist:
        inter_path = os.path.join(out_dir, "intermediate.json")
        try:
            with open(inter_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass
    return data
