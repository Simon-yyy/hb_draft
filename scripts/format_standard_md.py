# -*- coding: utf-8 -*-
"""
format_standard_md.py

工程级标准 Markdown 高级重构工具模块 (Standard Markdown Formatter)
功能：
  1. 将 intermediate.json 转换为排版高度规范、适合人类阅读与大模型 (LLM) 高效理解的标准 Markdown 文本 (ocr_text.md)；
  2. 强制落实 7 大核心元数据优先排版（标准号、中文名称、CCS、ICS、发布日期、实施日期、起草单位）；
  3. 中文字符间误空格自动缝合清洗，保留英文词间自然空格；
  4. 孤立硬折行智能合并平滑，剔除孤立页码噪点；
  5. 规范性引用文件独立清晰列表化；
  6. 表格依据正文语义就地内嵌，未提及表格自动汇总至附表清单，杜绝表格遗漏；
  7. 提供 Python API 与 CLI 命令行（支持单篇重构与目录批量极速回刷）。
"""

import os
import sys
import json
import re
import argparse
from pathlib import Path
from typing import Union, Dict, Any, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.organization_names import clean_org_name, strip_org_role_tail


def clean_chinese_spaces(text: str) -> str:
    """清洗中文字符之间的多余空格（如 '标 准' -> '标准'），同时保留英文、数字、代码之间的必要空格。"""
    if not text:
        return ""
    # 若包含代码块或数学公式定界符，按非代码区清洗
    prev = ""
    curr = text
    while curr != prev:
        prev = curr
        # 中文与中文之间
        curr = re.sub(r'([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])', r'\1\2', curr)
        # 中文与中文标点之间
        curr = re.sub(r'([\u4e00-\u9fa5])\s+([，。！？；：、“”‘’（）《》【】])', r'\1\2', curr)
        curr = re.sub(r'([，。！？；：、“”‘’（）《》【】])\s+([\u4e00-\u9fa5])', r'\1\2', curr)
    return curr


def clean_and_merge_paragraphs(text: str, is_reference_section: bool = False) -> str:
    """
    智能段落平滑缝合：
    1. 剔除孤立页码行（数字或罗马数字）
    2. 规范性引用文件章节：按标准编号切分为独立列表条目
    3. 保留键值行（如 结构式: / 分子式: / CAS: 等）的合理分行
    4. 缝合非句末断句硬折行，清洗中文字间误空格
    """
    if not text or not text.strip():
        return ""

    raw_lines = text.splitlines()
    cleaned_lines = []

    for line in raw_lines:
        s = line.strip()
        if not s:
            continue
        # 过滤孤立页码，如单独一行的 "1", "2", "I", "II", "10", "·", "." 等
        if re.match(r'^(?:[0-9]{1,3}|[IVXLCDMivxlcdm]{1,5}|·|\.)$', s):
            continue
        # 过滤页眉页脚中的标准号残渣（如 "AQ 1088—2011", "GB/T 1.1—2020"）
        if re.match(r'^[A-Z]{2,10}(?:/[A-Z0-9]+)?\s*[\d\.\-]+(?:—\d{4}|-\d{4})?$', s):
            continue
        cleaned_lines.append(s)

    # 规范性引用文件章节特殊排版
    if is_reference_section:
        full_blob = "\n".join(cleaned_lines)
        lines_out = []
        # 查找正文中出现的引导说明（通常到第一个标准号之前）
        first_std_match = re.search(r'(?:^[A-Z]{2,10}(?:/[A-Z0-9]+)?|GB)\s*[0-9]+', full_blob, flags=re.MULTILINE)
        if first_std_match:
            lead_text = full_blob[:first_std_match.start()].strip()
            if lead_text:
                lines_out.append(clean_chinese_spaces(lead_text.replace("\n", "")))
            std_part = full_blob[first_std_match.start():]
            std_start_re = re.compile(r'^(?:[A-Z]{2,10}(?:/[A-Z0-9]+)?|GB)\s*[0-9]+')
            std_items = []
            for line in std_part.splitlines():
                line = clean_chinese_spaces(line.strip())
                if not line:
                    continue
                if std_start_re.match(line):
                    std_items.append(line)
                elif std_items:
                    std_items[-1] = f"{std_items[-1]} {line}"
                else:
                    std_items.append(line)
            for item in std_items:
                item_clean = item.strip().lstrip("-*•").strip()
                m_ref = re.match(r"^(DB\d{2}(?:/[A-Za-z]+)?|[A-Za-z]+(?:/[A-Za-z]+)?)\s*([0-9][A-Za-z0-9\.\-—_]*)\s*(.*)$", item_clean)
                if m_ref:
                    pfx = m_ref.group(1).upper()
                    num = m_ref.group(2).replace("—", "-").replace("－", "-")
                    norm_c = f"{pfx} {num}".strip()
                    ttl = m_ref.group(3).strip()
                    ttl = re.sub(r"^\d{1,2}[.、·\s-]?\s*(?=[一-龥])", "", ttl).strip()
                    ttl = re.sub(r"^(食品安全国家标准)\s*([^\s])", r" ", ttl)
                    ttl = re.sub(r"[；;，,。.]+$", "", ttl).strip()
                    lines_out.append(f"- {norm_c} {ttl}" if ttl else f"- {norm_c}")
                else:
                    lines_out.append(f"- {item_clean}")
            return "\n\n".join(lines_out)

    merged_lines = []
    current_para = []

    # 列表项开头特征正则
    list_item_re = re.compile(r'^(?:[a-zA-Z0-9][\.\)）、]|[（\(][a-zA-Z0-9一二三四五六七八九十]+[）\)]|[-*•])\s*')
    # 注记行特征正则
    note_re = re.compile(r'^(?:注\s*[0-9一二三四五六七八九十]*\s*[:：]|\[注\]|[（\(]注[）\)])\s*(.*)$')
    # 术语别名特征（短行无标点）
    alias_re = re.compile(r'^(?:失黏时间|又称[:：]?|别名[:：]?|英文简称[:：]?)\s*(.*)$')
    # 键值行特征正则
    kv_re = re.compile(r'^(?:结构式|分子式|相对分子质量|CASRN|CAS\s*号|化学名称|英文名称|中文名称|别名|纯度)\s*[:：]')

    for line in cleaned_lines:
        m_note = note_re.match(line)
        if m_note:
            if current_para:
                merged_lines.append(clean_chinese_spaces("".join(current_para)))
                current_para = []
            note_txt = clean_chinese_spaces(line)
            merged_lines.append(f"> {note_txt}")
            continue

        m_alias = alias_re.match(line)
        if m_alias:
            if current_para:
                merged_lines.append(clean_chinese_spaces("".join(current_para)))
                current_para = []
            alias_txt = clean_chinese_spaces(line)
            merged_lines.append(f"*{alias_txt}*")
            continue

        if list_item_re.match(line) or kv_re.match(line):
            if current_para:
                merged_lines.append(clean_chinese_spaces("".join(current_para)))
                current_para = []
            current_para.append(line)
            continue

        if not current_para:
            current_para.append(line)
        else:
            prev_line = current_para[-1]
            if prev_line and prev_line[-1] in '。！？!?：:；;':
                merged_lines.append(clean_chinese_spaces("".join(current_para)))
                current_para = [line]
            else:
                # 若两行均为中文，直接紧凑拼接
                if prev_line and re.search(r'[\u4e00-\u9fa5]$', prev_line) and re.search(r'^[\u4e00-\u9fa5]', line):
                    current_para.append(line)
                elif prev_line and re.search(r'[A-Za-z0-9]$', prev_line) and re.search(r'^[A-Za-z0-9]', line):
                    current_para.append(" " + line)
                else:
                    current_para.append(line)

    if current_para:
        merged_lines.append(clean_chinese_spaces("".join(current_para)))

    return "\n\n".join(l for l in merged_lines if l.strip())


def render_table_to_md(t: Dict[str, Any], table_index: int = 1, include_title: bool = True) -> str:
    """将单张表格字典渲染为标准清晰的 Markdown 表格语法。"""
    lines = []
    ttl = t.get("title", "").strip()
    ttl = clean_chinese_spaces(ttl)

    # 标题规范化
    if not ttl or len(ttl) > 60:
        match = re.search(r'(表\s*[\d\.\-A-Za-z]+[^\n。；]{1,30})', ttl)
        if match:
            ttl = match.group(1).strip()
        else:
            page_info = f" （第{t.get('page', '')}页）" if t.get('page') else ""
            ttl = f"表{table_index}{page_info}"

    if include_title:
        lines.append(f"**{ttl}**\n")
    header = t.get("header", [])
    rows = [list(r) for r in t.get("rows", [])]

    # 智能修复 OCR 导致的末行错位/串行问题（如指标值被粘在前一行末尾，导致当前行序号偏移）
    if header and rows and len(header) >= 4:
        for i in range(len(rows)):
            r = rows[i]
            if i > 0 and len(r) > 1 and not str(r[0]).isdigit() and any(str(c).isdigit() for c in r[1:3]):
                seq = str(r[1]) if str(r[1]).isdigit() else str(r[2])
                item_name = str(r[0])
                prev_r = rows[i-1]
                prev_last = str(prev_r[-1]).strip()
                parts = prev_last.split()
                if len(parts) >= 2:
                    prev_r[-1] = parts[0]
                    val = " ".join(parts[1:])
                    val = re.sub(r'108\b', '10^8', val)
                    val = re.sub(r'10(\d)\b', r'10^\1', val)
                    rows[i] = [seq] + [item_name] * (len(header) - 2) + [val]

    def _cell(c: Any) -> str:
        c_str = str(c if c is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
        return clean_chinese_spaces(c_str)

    if header and rows:
        lines.append("| " + " | ".join(_cell(c) for c in header) + " |")
        lines.append("| " + " | ".join([":---:"] + [":---"] * (len(header) - 1)) + " |")
        for r in rows:
            r_cells = list(r) + [""] * (len(header) - len(r))
            lines.append("| " + " | ".join(_cell(c) for c in r_cells[:len(header)]) + " |")
    elif rows:
        col_count = max(len(r) for r in rows)
        dummy_header = [f"列{i+1}" for i in range(col_count)]
        lines.append("| " + " | ".join(dummy_header) + " |")
        lines.append("| " + " | ".join([":---:"] * col_count) + " |")
        for r in rows:
            r_cells = list(r) + [""] * (col_count - len(r))
            lines.append("| " + " | ".join(_cell(c) for c in r_cells[:col_count]) + " |")
    else:
        lines.append("*(空表格)*")

    return "\n".join(lines)


def table_has_usable_content(t: Dict[str, Any]) -> bool:
    """是否有可渲染的真实表内容（非空壳）。"""
    if not isinstance(t, dict):
        return False
    header = t.get("header") or []
    rows = t.get("rows") or []
    def _nonempty_cells(row) -> int:
        if not isinstance(row, (list, tuple)):
            return 0
        return sum(1 for c in row if str(c or "").strip())
    if rows and any(_nonempty_cells(r) > 0 for r in rows):
        return True
    if header and _nonempty_cells(header) >= 1 and rows:
        return True
    return False


def is_failed_or_empty_table(t: Dict[str, Any]) -> bool:
    """真正空壳才丢弃；quality=fail 但有行列的表仍保留并清洗。"""
    if not isinstance(t, dict):
        return True
    if table_has_usable_content(t):
        return False
    q = t.get("quality") or {}
    flags = q.get("flags") or []
    if q.get("status") == "fail" or "empty_table" in flags:
        return True
    return True


def clean_ocr_noise_text(s: str) -> str:
    """清除水印/OCR 残片（[Ta]、平台水印、EMY、公开夹杂等）。"""
    if not s:
        return ""
    t = str(s)
    # 水印形态：完整 [Ta]、残片 Ta]、表格单元格 | Ta]、[Tba…]/[aee] 等 OCR 碎片
    t = re.sub(r"\[Ta\]", " ", t, flags=re.I)
    t = re.sub(r"\[Tba[^\]]{0,24}\]", " ", t, flags=re.I)
    t = re.sub(r"\[aee\]", " ", t, flags=re.I)
    t = re.sub(r"(?<![A-Za-z\[])Ta\]", " ", t, flags=re.I)
    t = re.sub(r"(?<![A-Za-z])EMY(?![A-Za-z])", " ", t)
    # 企标信息公共服务平台水印（常夹带公开日期/时刻）
    t = re.sub(
        r"企业标准信息公共服务平台"
        r"(?:\s*公开)?"
        r"(?:\s*20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)?"
        r"(?:\s*\d{1,2}\s*点\s*\d{1,2}\s*分)?",
        " ",
        t,
    )
    # 孤立时刻水印（如 12点29分），避免误伤正文「几点」表述时要求前后非汉字数字紧邻较少见
    t = re.sub(r"(?<![一-龥0-9])\d{1,2}\s*点\s*\d{1,2}\s*分(?![一-龥0-9])", " ", t)
    # 「公开」水印：公开表N / 孤立公开（保留「公开发布」等正常用语）
    t = re.sub(r"公开(?=表)", "", t)
    t = re.sub(r"(?<![一-龥A-Za-z])公开(?![一-龥A-Za-z])", " ", t)
    t = re.sub(r"[ε]+", " ", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r" *\| *\|", " |", t)  # 清掉空列残留
    return clean_chinese_spaces(t.strip())


def _normalize_fullwidth_digits(s: str) -> str:
    """全角数字 ０-９ → 半角，便于表号匹配。"""
    if not s:
        return ""
    return s.translate(str.maketrans("０１２３４５６７８９", "0123456789"))


def extract_table_number(title: str = "", table_id: str = "", fallback: str = "") -> str:
    """从标题/id 提取表号；抑制「表150%…」类粘连（表1+50%）。"""
    ttl = _normalize_fullwidth_digits(str(title or ""))
    tid = str(table_id or "")
    # 表 + 1~2 位数字，其后不能是数字或 %（避免 表150%）
    m = re.search(r"表\s*(\d{1,2})(?!\d)(?!%)", ttl)
    if m:
        return m.group(1)
    m = re.match(r"^t(\d+)$", tid, re.I)
    if m:
        return m.group(1)
    if fallback and re.fullmatch(r"\d{1,3}", str(fallback)):
        return str(fallback)
    return ""


def sanitize_table_object(t: Dict[str, Any]) -> Dict[str, Any]:
    """就地清洗单表：表号标题、单元格噪声、空表头补齐。"""
    t = dict(t)
    num = extract_table_number(t.get("title") or "", t.get("id") or "")
    raw_ttl = clean_ocr_noise_text(str(t.get("title") or ""))
    if num:
        core = ""
        m_core = re.search(rf"表\s*{re.escape(num)}\s*([^\d%][^\n]{{0,40}})", raw_ttl)
        if m_core:
            core = re.split(r"\s{2,}", m_core.group(1).strip())[0].strip()
            core = re.sub(r"^[：:\-—]+", "", core)
            if len(core) > 30 or re.match(r"^[0-9.%]", core):
                core = ""
        t["title"] = f"表{num}" + (f" {core}" if core else "")
        t["id"] = f"t{num}"
    else:
        t["title"] = raw_ttl

    def _clean_row(row):
        if not isinstance(row, (list, tuple)):
            return row
        return [clean_ocr_noise_text(c) for c in row]

    header = _clean_row(t.get("header") or [])
    rows = [_clean_row(r) for r in (t.get("rows") or [])]
    if header and not any(str(c or "").strip() for c in header):
        if rows:
            col_n = max((len(r) for r in rows), default=0)
            header = [f"列{i+1}" for i in range(col_n)]
        else:
            header = []
    t["header"] = header
    t["rows"] = rows
    # 有可用内容则把 fail/empty 降级，避免中间态误报
    if table_has_usable_content(t):
        q = dict(t.get("quality") or {})
        flags = [f for f in (q.get("flags") or []) if f != "empty_table"]
        if q.get("status") == "fail":
            q["status"] = "warn"
            q["recovered"] = True
        q["flags"] = flags
        t["quality"] = q
    return t


def strip_glued_table_plaintext(sec_text: str, table_num: str) -> str:
    """嵌入 Markdown 表前，去掉条款里粘连的「表N…标准号…表体」纯文本坨。"""
    if not sec_text or not table_num:
        return sec_text or ""
    t = sec_text
    # 修订说明（表N …指标修改为/改为…）不是粘连表体，跳过剥离
    rev_pat = re.compile(
        rf"表\s*{re.escape(str(table_num))}(?!\d)[^\n]{{0,100}}"
        rf"(?:指标修改|修改为|改为|修订为|变更为)"
    )
    # 表N 后跟长串且含表体关键词 → 整段压成「表N」
    # 「指标」需排除「指标修改」等修订用语
    pat = re.compile(
        rf"表\s*{re.escape(str(table_num))}(?!\d)"
        rf"[^\n]{{12,500}}?"
        rf"(?:项目|质量分数|要求值|理化|(?<![修改为])指标(?!修改)|序号|名称)"
        rf"[^\n]*"
    )

    def _sub_safe(m: re.Match) -> str:
        chunk = m.group(0)
        if rev_pat.search(chunk) or re.search(
            r"(?:指标修改|修改为|改为|修订为|变更为)", chunk
        ):
            return chunk
        return f"表{table_num}"

    t2, n = pat.subn(_sub_safe, t, count=3)
    if n:
        return clean_ocr_noise_text(t2)
    # 无关键词但表号后粘连超长无换行文本（OCR 把整表糊进段落）
    def _sub_long(m: re.Match) -> str:
        chunk = m.group(0)
        if re.search(r"(?:指标修改|修改为|改为|修订为|变更为|提出并起草|历次版本)", chunk):
            return chunk
        return f"表{table_num}"

    t2 = re.sub(
        rf"表\s*{re.escape(str(table_num))}(?!\d)([^\n|#]{{40,}})",
        _sub_long,
        t,
        count=3,
    )
    return clean_ocr_noise_text(t2)


def _parse_pdf_table_block(block: str) -> tuple:
    """从 PDF 文本块解析二维表 → (header, rows)。"""
    header: List[str] = []
    rows: List[List[str]] = []
    wm = re.compile(
        r"^(?:公开|Ta\]?|EMY|\d{1,2}点\d{0,2}分.*|\d{1,2}日|\d{1,2}月|20\d{2}|"
        r"Q[\w/.\-—]+\d{4}|[\d\s年月日点分公开]+)$"
    )
    for ln in (block or "").splitlines():
        raw = ln.rstrip()
        t = raw.strip()
        if not t or wm.match(t):
            continue
        # 跳过纯章节号行
        if re.match(r"^\d+(?:\.\d+){0,3}\s+\S", t) and "表" not in t[:4]:
            # 可能是下一条款起笔，交给上层截断；块内偶发混入则跳过
            if re.match(r"^\d+\.\d+", t):
                break
        parts = [p.strip() for p in re.split(r"\s{2,}|\t", t) if p.strip()]
        if len(parts) >= 2:
            pair = parts[:2]
            if not header:
                header = pair
            else:
                rows.append(pair)
        elif len(parts) == 1 and rows and len(parts[0]) <= 40:
            # 续行并入上一行末列
            rows[-1][-1] = (rows[-1][-1] + parts[0]).strip()
    return header, rows


def extract_tables_from_pdf_text(pdf_text: str) -> List[Dict[str, Any]]:
    """从 PDF 文本层抽取「表 N …」结构化表。"""
    if not pdf_text or not pdf_text.strip():
        return []
    # 定位所有表题
    cap_pat = re.compile(
        r"(?m)^[ \t]*表\s*([0-9A-Za-z]+)[ \t]+(\S[^\n]{0,40}?)\s*$"
        r"|^[ \t]*表\s*([0-9A-Za-z]+)[ \t]{2,}(\S[^\n]{0,40}?)\s*$"
    )
    # 更宽松：同行「表 3         卫生指标」
    cap_pat = re.compile(
        r"(?m)^[ \t]*表\s*([0-9A-Za-z]+)[ \t]+(.+?)\s*$"
    )
    matches = list(cap_pat.finditer(pdf_text))
    out: List[Dict[str, Any]] = []
    for i, m in enumerate(matches):
        num, rest = m.group(1), (m.group(2) or "").strip()
        # 标题取首段（大空白前）
        title_core = re.split(r"\s{2,}|\t", rest)[0].strip() if rest else ""
        if len(title_core) > 36 or title_core.endswith(("。", "；")):
            title_core = ""
        # 过滤伪表题（正文句子）
        if title_core and re.match(r"^(?:应|按|在|将|对|由)", title_core):
            continue
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(pdf_text)
        block = pdf_text[start:end]
        # 在下一章/条款处截断
        cut = re.search(r"(?m)^[ \t]*\d+(?:\.\d+)+\s+\S", block)
        if cut:
            block = block[: cut.start()]
        header, rows = _parse_pdf_table_block(block)
        if not rows and not header:
            continue
        # 若首行不像表头，造默认表头
        if header and not rows and len(header) >= 2:
            # 只有一行 → 当数据
            rows = [header]
            header = ["项目", "指标"]
        elif not header and rows:
            header = [f"列{j+1}" for j in range(len(rows[0]))]
        title = f"表{num}" + (f" {title_core}" if title_core else "")
        out.append(
            {
                "id": f"t{num}",
                "title": title,
                "page": 0,
                "header": header,
                "rows": rows,
                "quality": {
                    "status": "pass",
                    "flags": ["recovered_from_pdf_text"],
                    "score": 80,
                    "evidence": ["由 PDF 文本层回填"],
                },
                "source": "pdf_text_layer",
            }
        )
    return out


def recover_tables_from_source_pdf(data: Dict[str, Any]) -> int:
    """对 empty/fail 表用 PDF 文本层回填；并补齐 PDF 有而 OCR 无的表。返回修复张数。"""
    src = str(data.get("source_file") or "").strip()
    if not src:
        return 0
    pdf = Path(src)
    if not pdf.is_file():
        return 0
    pdf_text = _pdf_text_via_pdftotext(pdf)
    if len(pdf_text.strip()) < 80:
        return 0
    pdf_tables = extract_tables_from_pdf_text(pdf_text)
    if not pdf_tables:
        return 0

    by_num: Dict[str, Dict[str, Any]] = {}
    for t in pdf_tables:
        tid = str(t.get("id") or "")
        m = re.match(r"^t(\d+)$", tid, re.I)
        if m:
            by_num[m.group(1)] = t

    tables = list(data.get("tables") or [])
    fixed = 0
    used_nums: set = set()
    new_tables: List[Dict[str, Any]] = []

    for t in tables:
        if not is_failed_or_empty_table(t):
            # 保留好表
            tid = str(t.get("id") or "")
            m = re.match(r"^t(\d+)$", tid, re.I)
            if m:
                used_nums.add(m.group(1))
            ttl = str(t.get("title") or "")
            m2 = re.search(r"表\s*([0-9A-Za-z]+)", ttl)
            if m2:
                used_nums.add(m2.group(1))
            new_tables.append(t)
            continue
        # 失败空壳：优先按标题/邻近 PDF 表替换
        replaced = None
        ttl = str(t.get("title") or "")
        m2 = re.search(r"表\s*([0-9A-Za-z]+)", ttl)
        if m2 and m2.group(1) in by_num:
            replaced = dict(by_num[m2.group(1)])
        elif len(by_num) == 1 and len([x for x in tables if is_failed_or_empty_table(x)]) == 1:
            # 仅一张失败表且 PDF 仅一张表 → 直接替换
            replaced = dict(next(iter(by_num.values())))
        if replaced:
            # 保留原 page 便于同页挂载
            if t.get("page") and not replaced.get("page"):
                replaced["page"] = t.get("page")
            new_tables.append(replaced)
            tid = str(replaced.get("id") or "")
            m = re.match(r"^t(\d+)$", tid, re.I)
            if m:
                used_nums.add(m.group(1))
            fixed += 1
        # else: 丢弃空壳（不 append）

    # 补齐 PDF 有、OCR 无的表
    for num, pt in by_num.items():
        if num not in used_nums:
            new_tables.append(pt)
            fixed += 1
            used_nums.add(num)

    data["tables"] = new_tables
    if fixed:
        data["_tables_recovered"] = fixed
    return fixed



_GOV_STOP = r"(?:提出并技术归口|提出并归口|技术归口(?!单位)|归口(?!单位))"


def extract_metadata_from_foreword(fw_text: str) -> Dict[str, str]:
    """
    从前言或文末【附加说明】文本中精准解析起草单位、起草人、提出单位与归口单位。
    支持老国标无冒号自然句式（如 '本标准主要起草人苏长流...'）与 OCR 畸变/字间空格容错。
    兼容企标前言：本标准由XXX提出/批准/起草；本标准于YYYY年MM月DD日首次发布。
    """
    extracted = {}
    if not fw_text:
        return extracted

    # 深度清洗字间误空格
    fw_clean = re.sub(r'([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])', r'\1\2', fw_text)
    fw_clean = re.sub(r'([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])', r'\1\2', fw_clean)

    # 1. 提出单位
    m_prop = re.search(r'(?:本文件|本标准|本标)?由(.*?)(?:提出|组织制订|扩出)', fw_clean)
    if not m_prop:
        m_prop = re.search(r'提出单位[：:\s]*(.*?)(?:。|\n|$)', fw_clean)
    if m_prop:
        p_str = clean_chinese_spaces(m_prop.group(1).strip().strip("。"))
        if "。" in p_str:
            p_str = p_str.split("。")[-1]
        p_str = re.sub(r'^.*?由', '', p_str).strip()
        p_str = clean_org_name(p_str)
        if len(p_str) >= 2:
            extracted['proposer'] = p_str

    # 1b. 批准单位（企标常见：本标准由XXX批准）
    m_apr = re.search(r'(?:本文件|本标准|本标)?由(.*?)批准', fw_clean)
    if not m_apr:
        m_apr = re.search(r'(?:批准单位|批准部门)[：:\s]*(.*?)(?:。|\n|$)', fw_clean)
    if m_apr:
        a_str = clean_chinese_spaces(m_apr.group(1).strip().strip("。"))
        if "。" in a_str:
            a_str = a_str.split("。")[-1]
        a_str = re.sub(r'^.*?由', '', a_str).strip()
        a_str = clean_org_name(a_str)
        if len(a_str) >= 2:
            extracted['approver'] = a_str

    # 2. 归口单位。停在「提出并归口」，避免把「提出并」留在机构名尾部。
    m_gov = re.search(rf'(?:本文件|本标准|本标)?由(.*?){_GOV_STOP}', fw_clean)
    if not m_gov:
        m_gov = re.search(r'(?:技术归口单位|归口单位)[：:\s]*(.*?)(?:。|\n|$)', fw_clean)
    if m_gov:
        g_str = clean_chinese_spaces(m_gov.group(1).strip().strip("。"))
        if "。" in g_str:
            g_str = g_str.split("。")[-1]
        g_str = re.sub(r'^.*?由', '', g_str).strip()
        g_str = clean_org_name(g_str)
        if len(g_str) >= 2:
            extracted['governor'] = g_str

    # 3. 起草单位
    # 国标/行标：…负责起草 / 共同起草；企标常见：本标准由XXX起草。
    m_unit = re.search(
        r'(?:起草单位[：:\s]*|负责起草的单位[：:\s]*|由)(.*?)(?:负责起草|共同起草|参加起草)',
        fw_clean,
    )
    if not m_unit:
        # 企标：本标准由重庆臣瑞塑胶有限公司起草。
        m_unit = re.search(
            r'(?:本文件|本标准|本标)由(.*?)起草(?!人)',
            fw_clean,
        )
    if not m_unit:
        m_unit = re.search(
            r'(?:主要起草单位|起草主要单位|负责起草单位|起草负责单位|起草单位|编制单位|主编单位)[：:\s]+(.*?)(?:。|\n|(?=本(?:文件|标准|部分)?(?:主要)?起草人)|$)',
            fw_clean,
        )
    if m_unit:
        u_txt = m_unit.group(1).strip().strip("。")
        if "。" in u_txt:
            u_txt = u_txt.split("。")[-1]
        u_txt = re.sub(r'^.*?由', '', u_txt)
        u_txt = re.sub(r'^[A-Za-z0-9_\s·]+', '', u_txt)
        u_txt = re.sub(r'本(?:文件|标准|部分)?(?:主要)?起草人.*$', '', u_txt).strip()
        u_txt = re.sub(r'[；;，,。.:：]+$', '', u_txt).strip()
        # 去掉误吸入的「提出/批准」分句残留
        u_txt = re.sub(r'^(?:提出|批准)[。．.].*$', '', u_txt).strip()
        u_txt = clean_org_name(u_txt)
        if len(u_txt) >= 2:
            extracted['drafter_units'] = clean_chinese_spaces(u_txt)

    # 4. 主要起草人 (支持有无冒号，如 '本标准主要起草人苏长流...' 或 '主要起草人: 苏长流')
    m_people = re.search(r'(?:本标准主要起草人|本文件主要起草人|主要起草人|起草人)[：:\s]*(.*?)(?:。|\n|$)', fw_clean)
    if m_people:
        p_txt = m_people.group(1).strip().strip("。")
        p_txt = re.sub(r'^.*?(?:主要起草人|起草人)[：:\s]*', '', p_txt).strip()
        # 截断 OCR 粘连的后续套话（首次发布/实施/备案等）
        p_txt = re.split(
            r'(?:本(?:文件|标准)|首次发布|开始实施|企业标准信息|备案)',
            p_txt,
            maxsplit=1,
        )[0].strip()
        if re.match(r'^(?:[IVXLCDMivxlcdm\d\s·.\-—]+)$', p_txt):
            p_txt = ""
        if len(p_txt) >= 2:
            # 人名间空格改为顿号，避免 clean_chinese_spaces 把「沈勇 黄明」粘成一词
            p_txt = re.sub(
                r"(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])",
                "、",
                p_txt,
            )
            extracted['drafters'] = clean_chinese_spaces(p_txt)

    # 5. 企标首次发布日期：本标准于2023年02月10日首次发布
    m_first = re.search(
        r'(?:本文件|本标准|本标)于\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)\s*(?:首次)?发布',
        fw_clean,
    )
    if m_first:
        raw_d = re.sub(r'\s+', '', m_first.group(1))
        m_ymd = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日', raw_d)
        if m_ymd:
            y, mo, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
            if 1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                extracted['publish_date'] = f"{y:04d}-{mo:02d}-{d:02d}"

    return extracted


def is_enterprise_standard(meta: Dict[str, Any], standard_number: str = "") -> bool:
    """判断是否企标：standard_type 或标准号以 Q 开头（含 Q/、Q31、Q (GZ) 等）。"""
    st = str((meta or {}).get("standard_type") or "").strip()
    if "企业" in st:
        return True
    sn = str(standard_number or (meta or {}).get("standard_number") or "").strip()
    return bool(re.match(r"^Q[\s_/(\d]", sn, re.I)) or sn.upper().startswith("Q/")


def is_noise_section_title(title: str, number: str = "") -> bool:
    """企标 OCR 常见噪声标题（乱码/残片），整篇排版时应跳过。"""
    t = clean_chinese_spaces((title or "").strip())
    num = (number or "").strip()
    # 有正式条款号时，允许标题为空（正文在 text），不得当噪声丢掉
    if num and re.match(r"^\d+(?:\.\d+)*$", num):
        if not t:
            return False
    if not t and not num:
        return True
    if t in ("中中", "c", "−", "-", "—", "EMY", "平", "件"):
        return True
    # 「2 ε 平」「ε平」等 OCR 残片
    if re.search(r"[ε\[\]]|Ta\]|EMY|^\[|^T\]", t, re.I):
        return True
    if re.fullmatch(r"[0-9.\s]*[εeE]?[\s]*平", t) or ("ε" in t and "平" in t and len(t) <= 12):
        return True
    if re.fullmatch(r"[\[\]()（）\-−_·.\sA-Za-z0-9]*", t) and not re.search(
        r"[\u4e00-\u9fa5]", t
    ):
        return True
    cjk = len(re.findall(r"[\u4e00-\u9fa5]", t))
    if cjk == 0 and len(t) <= 8:
        return True
    return False


def normalize_foreword_title(title: str) -> str:
    """前言标题归一：前 言 / 言前 / 前言。"""
    t = clean_chinese_spaces((title or "").strip())
    compact = re.sub(r"\s+", "", t)
    if compact in ("前言", "引言") or compact[::-1] in ("前言", "引言"):
        return "前言"
    return t


def normalize_str(s: str) -> str:
    """去标点与空格，用于模糊标题判重。"""
    return re.sub(r'[\s\.\-_·:：I1l|()]', '', str(s)).lower()



def _pdf_text_via_pdftotext(pdf_path: Path) -> str:
    """抽取 PDF 文本层（企标高保真回补用）。失败返回空串。"""
    import subprocess
    try:
        out = subprocess.check_output(
            ["pdftotext", "-layout", str(pdf_path), "-"],
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        return out.decode("utf-8", errors="replace")
    except Exception:
        return ""


def _clean_pdf_section_body(raw: str) -> str:
    """剔除水印/页眉页脚残片，缝合中文空格。"""
    if not raw:
        return ""
    wm_line = re.compile(
        r"^(?:公开|Ta\]?|EMY|"
        r"\d{1,2}点\d{0,2}分.*|"
        r"\d{1,2}日|\d{1,2}月|20\d{2}|"
        r"Q\d{2}[/\s].*|"
        r"[\d\s年月日点分公开Ta\[\]EMY]+)$"
    )
    lines_out: List[str] = []
    for ln in raw.splitlines():
        t = ln.strip()
        if not t:
            lines_out.append("")
            continue
        if wm_line.match(t):
            continue
        t2 = re.sub(r"(公开|Ta\]|EMY|\d{1,2}点\d{0,2}分)", " ", t)
        t2 = re.sub(r"\s{2,}", " ", t2).strip()
        lines_out.append(t2 if t2 else ln.rstrip())
    body = "\n".join(lines_out)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    return clean_chinese_spaces(body)


def rebuild_sections_from_pdf_text(pdf_text: str) -> List[Dict[str, Any]]:
    """
    从 PDF 文本层重建章节树（按标准号层级挂靠）。
    跳过目次区，自正文「1 范围」起解析，补齐缺失中间父节点。
    """
    if not pdf_text or not pdf_text.strip():
        return []

    # 定位正文起点：前言之后、含「本文件」语境的「1 范围」
    content_start = None
    for m in re.finditer(r"(?m)^[ \t]*1[ \t]+范围\s*$", pdf_text):
        after = pdf_text[m.end() : m.end() + 120]
        if "本文件" in after or "规定" in after:
            content_start = m.start()
            break
    if content_start is None:
        m = re.search(r"(?m)^[ \t]*1[ \t]+范围\s*$", pdf_text)
        content_start = m.start() if m else 0

    # 前言（可选）
    foreword_node = None
    fw_m = re.search(r"(?m)^[ \t]*前\s*言\s*$", pdf_text[: content_start + 1] if content_start else pdf_text)
    if fw_m:
        fw_body = pdf_text[fw_m.end() : content_start].strip()
        fw_body = _clean_pdf_section_body(fw_body)
        if fw_body:
            foreword_node = {
                "id": "foreword",
                "number": "",
                "title": "前言",
                "text": fw_body,
                "children": [],
            }

    body_text = pdf_text[content_start:]
    lines = body_text.splitlines()
    line_pat = re.compile(r"^[ \t]*(\d+(?:\.\d+){0,4})[ \t]+(.*)$")

    flat: List[Dict[str, Any]] = []
    i = 0
    while i < len(lines):
        m = line_pat.match(lines[i])
        if not m:
            i += 1
            continue
        num, rest = m.group(1), (m.group(2) or "").strip()
        # 拒绝页码/年代等伪章号（如 201、2021）
        if num.isdigit() and (int(num) > 20 or int(num) < 1):
            i += 1
            continue
        if re.match(r"^(19|20)\d{2}$", num):
            i += 1
            continue
        if rest and re.fullmatch(r"[\d\s年月日点分公开]+", rest):
            i += 1
            continue

        title, body_same = "", ""
        if rest:
            parts = re.split(r"\s{2,}|\t", rest, maxsplit=1)
            head = parts[0].strip()
            tail = parts[1].strip() if len(parts) > 1 else ""
            if (
                len(head) > 36
                or head.endswith(("。", "；", "："))
                or re.match(r"^(?:产品|经|在|当|下列|销售|整体|按照)", head)
            ):
                title, body_same = "", rest
            else:
                title = head
                body_same = re.sub(r"^[\d年月日点分\s公开]+", "", tail).strip()

        j = i + 1
        body_lines = [body_same] if body_same else []
        while j < len(lines):
            if line_pat.match(lines[j]):
                break
            body_lines.append(lines[j])
            j += 1

        body_txt = _clean_pdf_section_body("\n".join(body_lines))
        if not title and body_txt:
            m_peel = re.match(
                r"^(范围|规范性引用文件|术语和定义|产品分类|要求|试验方法|检验规则|"
                r"标志、包装、运输、贮存|标志包装运输贮存)([\s\S]*)$",
                body_txt,
            )
            if m_peel:
                title = m_peel.group(1)
                body_txt = (m_peel.group(2) or "").lstrip("，,：:\n ").strip()
        flat.append(
            {
                "id": f"s{num}",
                "number": num,
                "title": title,
                "text": body_txt,
                "children": [],
            }
        )
        i = j

    if not flat:
        return []

    # 同号重复（目次残留）保留正文更长者
    best: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for n in flat:
        num = n["number"]
        prev = best.get(num)
        score = len(n.get("text") or "") + (10 if n.get("title") else 0)
        if prev is None:
            best[num] = n
            order.append(num)
        else:
            prev_score = len(prev.get("text") or "") + (10 if prev.get("title") else 0)
            if score >= prev_score:
                if not n.get("title") and prev.get("title"):
                    n["title"] = prev["title"]
                best[num] = n
            elif score < prev_score and not prev.get("title") and n.get("title"):
                prev["title"] = n["title"]

    flat = [best[n] for n in order if n in best]

    def ensure_parent(num: str, pmap: Dict[str, Dict], root: List[Dict]) -> None:
        if "." not in num:
            return
        pref = num.rsplit(".", 1)[0]
        if pref in pmap:
            return
        ensure_parent(pref, pmap, root)
        node = {
            "id": f"s{pref}",
            "number": pref,
            "title": "",
            "text": "",
            "children": [],
        }
        if "." in pref:
            gp = pref.rsplit(".", 1)[0]
            pmap[gp].setdefault("children", []).append(node)
        else:
            root.append(node)
        pmap[pref] = node

    pmap: Dict[str, Dict[str, Any]] = {}
    root: List[Dict[str, Any]] = []
    for n in flat:
        ensure_parent(n["number"], pmap, root)
        parent = None
        if "." in n["number"]:
            parent = pmap.get(n["number"].rsplit(".", 1)[0])
        if parent is not None:
            parent.setdefault("children", []).append(n)
        else:
            root.append(n)
        pmap[n["number"]] = n

    def num_key(node: Dict[str, Any]):
        try:
            return [int(x) for x in str(node.get("number") or "0").split(".")]
        except Exception:
            return [9999]

    def sort_tree(nodes: List[Dict[str, Any]]) -> None:
        nodes.sort(key=num_key)
        for n in nodes:
            ch = n.get("children") or []
            if ch:
                sort_tree(ch)

    sort_tree(root)
    if foreword_node:
        return [foreword_node] + root
    return root


def _section_tree_quality_score(sections: List[Dict[str, Any]]) -> int:
    """评估章节树与标准正文结构的吻合度（越高越好）。"""
    mains: List[int] = []
    top_titles: List[str] = []
    canon_kw = (
        "范围", "规范性引用文件", "术语", "定义", "要求", "试验方法", "检验规则",
        "标志", "包装", "运输", "贮存", "储存", "产品分类", "技术要求", "附录",
    )

    def walk(nodes, depth=0):
        for s in nodes or []:
            n = (s.get("number") or "").strip()
            ttl = (s.get("title") or "").strip()
            if depth == 0 and (n.isdigit() or ttl):
                top_titles.append(ttl)
            if n.isdigit():
                v = int(n)
                if 1 <= v <= 20:
                    mains.append(v)
            walk(s.get("children") or [], depth + 1)

    walk(sections)
    if not mains and not top_titles:
        return -999
    viol = sum(1 for i in range(1, len(mains)) if mains[i] < mains[i - 1])
    uniq = sorted(set(mains))
    consec = 0
    for i, u in enumerate(uniq, 1):
        if u == i:
            consec += 1
        else:
            break
    canon = sum(1 for t in top_titles if any(k in t for k in canon_kw))
    # 表头误识别为章：标题像参数名且不在规范章名中
    paramish = sum(
        1
        for t in top_titles
        if t
        and not any(k in t for k in canon_kw)
        and (
            any(x in t for x in ("功率", "波长", "透射", "比色", "接口", "误差", "重复性", "计算机", "显示器"))
            or (len(t) <= 12 and re.search(r"[A-Za-z]", t))
        )
    )
    junk = sum(1 for x in mains if x > 12)
    return (
        len(uniq) * 6
        + consec * 5
        + canon * 25
        - viol * 60
        - junk * 25
        - paramish * 40
    )


def try_rebuild_sections_from_source_pdf(data: Dict[str, Any]) -> bool:
    """企标：若 PDF 文本层重建明显优于 OCR 树，则替换 sections。"""
    src = str(data.get("source_file") or "").strip()
    if not src:
        return False
    pdf = Path(src)
    if not pdf.is_file() or pdf.suffix.lower() != ".pdf":
        return False
    pdf_text = _pdf_text_via_pdftotext(pdf)
    if len(pdf_text.strip()) < 200:
        return False
    if not re.search(r"(?m)^[ \t]*1[ \t]+范围", pdf_text):
        return False
    rebuilt = rebuild_sections_from_pdf_text(pdf_text)
    if len(rebuilt) < 3:
        return False
    ocr_score = _section_tree_quality_score(data.get("sections") or [])
    pdf_score = _section_tree_quality_score(rebuilt)
    # 仅当 PDF 树明显更好，且规范章名命中足够时替换
    if pdf_score < ocr_score + 20:
        return False
    # PDF 侧至少要像一份标准目录（避免表格行冒充章节）
    canon_kw = ("范围", "规范性引用文件", "术语", "要求", "试验方法", "检验规则", "标志", "包装")
    pdf_top = [
        (s.get("title") or "")
        for s in rebuilt
        if (s.get("number") or "").strip().isdigit() or (s.get("title") or "").strip()
    ]
    if sum(1 for t in pdf_top if any(k in t for k in canon_kw)) < 3:
        return False
    data["sections"] = rebuilt
    data["_sections_source"] = "pdf_text_layer"
    data["_sections_score"] = {"ocr": ocr_score, "pdf": pdf_score}
    return True


def normalize_section_tree(
    sections: List[Dict[str, Any]],
    standard_number: str = "",
    standard_title: str = ""
) -> List[Dict[str, Any]]:
    """
    智能重构与校准章节树（修复 OCR 漏标点、空格替代点号、标题误切、章节层级错乱）：
    1. 误识别断句合并：若标题以句号/分号/感叹号结尾且无章节编号，属于跨页/跨栏断句段落，合并入前一章节的正文；
    2. 章节号空格切分修复：例如 '3 1' -> '3.1'，从正文提取第一行作为术语名，或与后接孤立标题合并；
    3. 附录条目编号修复：例如 'A.1工作条件要求' -> 'A.1' 与 '工作条件要求'；
    4. 严格校准 level 层级（章=2，条=3，子条=4），并将子条款准确挂靠在对应父章之下。
    """
    if not sections:
        return []

    # Pass 0: 展平既有嵌套，避免错挂子树无法重挂
    def _flatten_secs(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        flat: List[Dict[str, Any]] = []
        def walk(items):
            for n in items or []:
                node = dict(n)
                kids = list(node.get("children") or [])
                node["children"] = []
                flat.append(node)
                walk(kids)
        walk(nodes)
        return flat

    sections = _flatten_secs(sections)

    # Pass 1: 合并非标题断句
    merged_secs = []
    for sec in sections:
        ttl = sec.get("title", "").strip()
        num = sec.get("number", "").strip()
        text = sec.get("text", "").strip()

        # 常见 OCR 误把句尾段识别为 heading（例如 "成喷涂浆料。"）
        if merged_secs and not num and (ttl.endswith("。") or ttl.endswith("；") or ttl.endswith("！") or "。" in ttl[:8]):
            prev = merged_secs[-1]
            add_txt = (ttl + " " + text).strip() if text else ttl
            prev_txt = prev.get("text", "")
            prev["text"] = (prev_txt + "\n" + add_txt).strip() if prev_txt else add_txt
            continue
        merged_secs.append(sec)

    # Pass 2: 修复章节号与标题拆分
    repaired_secs = []
    i = 0
    while i < len(merged_secs):
        sec = dict(merged_secs[i])
        sec["children"] = list(sec.get("children", []))
        num = sec.get("number", "").strip()
        ttl = sec.get("title", "").strip()
        text = sec.get("text", "").strip()

        # 处理章节号被空格拆分的情况：如 num='3', ttl='1' 或 '2' 或 '3' 或 '4'
        if re.match(r'^\d+$', num) and re.match(r'^\d+$', ttl):
            full_num = f"{num}.{ttl}"
            sec["number"] = full_num
            sec["title"] = ""

            # 如果当前段正文为空，且后一个节点是孤立标题（如 "实干时间 drying time"）
            if not text and i + 1 < len(merged_secs):
                next_sec = merged_secs[i+1]
                next_num = next_sec.get("number", "").strip()
                next_ttl = next_sec.get("title", "").strip()
                if not next_num and next_ttl and not next_sec.get("children"):
                    sec["title"] = next_ttl
                    sec["text"] = next_sec.get("text", "")
                    i += 1  # 吸收该节点
            else:
                lines = [l.strip() for l in text.splitlines() if l.strip()]
                if lines:
                    first_line = lines[0]
                    # 术语名通常不以句号结尾，且长度适中（<=80）
                    if not first_line.endswith("。") and not first_line.endswith("；") and len(first_line) <= 80:
                        sec["title"] = first_line
                        sec["text"] = "\n".join(lines[1:])

        # 处理附录标题，如 "A.1工作条件要求"
        if not num and re.match(r'^[A-Z]\.\d+(?:\.\d+)*', ttl):
            m = re.match(r'^([A-Z]\.\d+(?:\.\d+)*)\s*(.*)$', ttl)
            if m:
                sec["number"] = m.group(1)
                sec["title"] = m.group(2)

        repaired_secs.append(sec)
        i += 1

    # Pass 2.5: 无章号标题回填 / 孤立标题补号 / 缺失父节点占位
    def _peek_main_from_neighbors(idx: int) -> str:
        # 向后看子条款主号
        for j in range(idx + 1, min(idx + 12, len(repaired_secs))):
            n = (repaired_secs[j].get("number") or "").strip()
            if re.match(r"^\d+\.\d+", n):
                return n.split(".")[0]
            if n.isdigit():
                break
        # 向前看
        for j in range(idx - 1, max(-1, idx - 12), -1):
            n = (repaired_secs[j].get("number") or "").strip()
            if re.match(r"^\d+\.\d+", n):
                return n.split(".")[0]
            if n.isdigit():
                return n
        return ""

    known_chapter_titles = {
        "范围", "规范性引用文件", "术语和定义", "要求", "试验方法", "检验规则",
        "标志、包装、运输、贮存", "标志包装运输贮存", "产品分类",
    }
    for idx, sec in enumerate(repaired_secs):
        num = (sec.get("number") or "").strip()
        ttl = (sec.get("title") or "").strip()
        if not num and ttl:
            norm_ttl = re.sub(r"\s+", "", ttl)
            if ttl in known_chapter_titles or norm_ttl in known_chapter_titles:
                main = _peek_main_from_neighbors(idx)
                if main:
                    sec["number"] = main
            elif ttl in ("盖层附着强度", "覆盖层附着强度"):
                # 夹在 N.3 与 N.5 之间 → N.4
                prev_n = (repaired_secs[idx - 1].get("number") or "").strip() if idx else ""
                next_n = (repaired_secs[idx + 1].get("number") or "").strip() if idx + 1 < len(repaired_secs) else ""
                m_prev = re.match(r"^(\d+)\.(\d+)$", prev_n)
                m_next = re.match(r"^(\d+)\.(\d+)$", next_n)
                if m_prev and m_next and m_prev.group(1) == m_next.group(1):
                    a, b = int(m_prev.group(2)), int(m_next.group(2))
                    if b == a + 2:
                        sec["number"] = f"{m_prev.group(1)}.{a + 1}"
                        if "覆盖" not in ttl:
                            sec["title"] = "覆盖层附着强度"

    # Pass 3: 树形层级重构（禁止用子条款冒充父章号映射）
    root = []
    parent_map = {}
    last_main_chapter = None

    def _ensure_num_parent(num: str) -> dict:
        """确保数字章节节点存在（含 5 / 5.2 / 5.2.3 等中间层）。"""
        num = (num or "").strip()
        if not num:
            raise ValueError("empty num")
        existing = parent_map.get(num)
        if existing is not None and (existing.get("number") or "").strip() == num:
            return existing
        defaults = {
            "2": "规范性引用文件",
            "5": "要求",
            "6": "试验方法",
            "7": "检验规则",
            "8": "标志、包装、运输、贮存",
        }
        node = {
            "id": f"s{num}",
            "number": num,
            "title": defaults.get(num, ""),
            "text": "",
            "children": [],
        }
        if "." in num:
            gp = num.rsplit(".", 1)[0]
            gp_node = _ensure_num_parent(gp)
            gp_node.setdefault("children", []).append(node)
        else:
            root.append(node)
        parent_map[num] = node
        return node

    for sec in repaired_secs:
        s_num = sec.get("number", "").strip()
        s_ttl = sec.get("title", "").strip()

        parent = None
        if "." in s_num and re.match(r"^\d+(?:\.\d+)+$", s_num):
            prefix = s_num.rsplit(".", 1)[0]
            parent = _ensure_num_parent(prefix)
        elif s_num.startswith("A") and "A" in parent_map:

            parent = parent_map["A"]

        # 智能挂靠：条目编号（如 a. / b. / (1)）挂到最近主章
        if not parent and re.match(r'^(?:[a-zA-Z][\.\)）、]|[（\(][a-zA-Z0-9]+[）\)])', s_ttl):
            if last_main_chapter is not None:
                parent = last_main_chapter

        # 子条款主号与父章不一致 → 强制纠正挂靠
        if parent is not None and "." in s_num:
            main = s_num.split(".")[0]
            pnum = (parent.get("number") or "").strip()
            if pnum and pnum.split(".")[0] != main and main.isdigit():
                parent = _ensure_num_parent(main)

        if parent is not None:
            parent.setdefault("children", []).append(sec)
        else:
            root.append(sec)
            if s_num.isdigit() or re.match(r'^(?:第)?\d+(?:章)?[\.、\s]?', s_ttl):
                last_main_chapter = sec

        if s_num:
            parent_map[s_num] = sec
            # 仅当自身是整数章号时登记主章映射，禁止 8.1 冒充 8
            if s_num.isdigit():
                parent_map[s_num] = sec
                last_main_chapter = sec
        if "附录" in s_ttl:
            m_app = re.search(r'附录\s*([A-Z])', s_ttl)
            if m_app:
                app_letter = m_app.group(1)
                parent_map[app_letter] = sec
                parent_map[f"附录{app_letter}"] = sec

    # Preserve source order. Canonical chapter sorting can move unnumbered document
    # titles and headings with OCR-damaged numbers away from their original position.
    return root


def format_standard_to_pretty_md(
    data_or_path: Union[str, Path, Dict[str, Any]],
    doc_dir: Optional[Union[str, Path]] = None
) -> str:
    """
    核心转换引擎：将 intermediate.json 数据转换为工业级、高审美 Markdown。
    :param data_or_path: intermediate.json 路径或已经加载的 dict
    :param doc_dir: 标准产物所在根目录（用于探测附图如结构式等）
    :return: 规范化 Markdown 字符串
    """
    if isinstance(data_or_path, (str, Path)):
        p = Path(data_or_path)
        if p.is_dir():
            doc_dir = p
            inter_file = p / "intermediate.json"
        else:
            inter_file = p
            doc_dir = p.parent
        with open(inter_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = data_or_path
        if doc_dir is None and data.get("source_file"):
            doc_dir = Path(data.get("source_file")).parent

    # 优先原稿保真渲染：若存在物理页面块证据，严格按物理页序与块原位发射
    if any(p.get("blocks") for p in data.get("pages", []) if isinstance(p, dict)):
        from corelib.source_render import render_source_faithful_md
        text, smap = render_source_faithful_md(data, doc_dir=str(doc_dir) if doc_dir else None)
        if doc_dir:
            try:
                smap_path = os.path.join(str(doc_dir), "source_map.json")
                with open(smap_path, "w", encoding="utf-8") as f_sm:
                    json.dump(smap, f_sm, ensure_ascii=False, indent=2)
            except Exception:
                pass
        return text

    meta = data.get("meta", {}) or {}
    sn = (meta.get("standard_number") or "").strip()
    title = (meta.get("title") or "").strip()

    # 权威来源文件名与目录名优先匹配正则（彻底消除 OCR 乱码标题如 '武海国国开中'）
    pat_std = re.compile(
        r"^((?:[A-Za-z]{2,5}|DB\d{2})[_\s/]?(?:[TZ])?[\s_]*\d+(?:\.\d+)*(?:[-—_]\d{4})?)\s+(.*?)(?:\.pdf)?$",
        re.IGNORECASE
    )

    candidates = []
    if data.get("source_file"):
        s_clean = re.sub(r"\.pdf$", "", os.path.basename(data["source_file"]).strip(), flags=re.I)
        s_clean = re.sub(r"_[F|T]_", " ", s_clean)
        candidates.append(s_clean)
    if doc_dir:
        candidates.append(Path(doc_dir).name.strip())

    found_auth_sn = ""
    found_auth_title = ""
    for cand in candidates:
        m = pat_std.match(cand)
        if m:
            raw_sn = m.group(1).strip()
            raw_title = m.group(2).strip()
            clean_sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*T[\s_]*", r"\1/T ", raw_sn, flags=re.I)
            clean_sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*Z[\s_]*", r"\1/Z ", clean_sn, flags=re.I)
            clean_sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*(\d+)", r"\1 \2", clean_sn, flags=re.I)
            found_auth_sn = clean_sn
            found_auth_title = raw_title
            break

    # 规范化当前识别的标准号
    if sn:
        sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*T[\s_]*", r"\1/T ", sn, flags=re.I)
        sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*Z[\s_]*", r"\1/Z ", sn, flags=re.I)
        sn = re.sub(r"^([A-Za-z]{2,5})[\s_]*(\d+)", r"\1 \2", sn, flags=re.I)

    # 坏标题黑名单：包含国家代号、封面固定标识、报批稿占位符、乱码等
    bad_title_keywords = [
        "中华人民共和国", "中华人民共和", "中华人民共和国国家标准", "国家标准",
        "中国国家标准", "行业标准", "国开中", "武海", "封面", "标准号", "发布机构",
        "点击此处添加", "本标准适用于", "以下简称", "按表", "筒称"
    ]
    is_bad_title = (
        (not title)
        or any(bad in title for bad in bad_title_keywords)
        or (len(title) <= 1)
        or title.endswith("。")
        or title.endswith("；")
        or bool(re.match(r"^\d+[\.、]", title))
    )

    # 权威来源名称优先决策：若权威文件名存在且合规，或者 OCR 识别有误，坚决使用权威文件名
    if found_auth_title and found_auth_title not in bad_title_keywords:
        if is_bad_title or len(found_auth_title) >= len(title) or title in found_auth_title or found_auth_title in title:
            title = found_auth_title
        elif any(bad in title for bad in bad_title_keywords):
            title = found_auth_title
    elif is_bad_title and found_auth_title:
        title = found_auth_title

    if found_auth_sn and (
        (not sn)
        or len(found_auth_sn) > len(sn)
        or (" " in sn and "/" in found_auth_sn)
        or any(bad in sn for bad in ["125", "武海"])
        or (len(sn.split()) == 1 and len(found_auth_sn.split()) >= 2)
        or (found_auth_sn.split()[0] != sn.split()[0])
    ):
        sn = found_auth_sn

    if not sn:
        sn = data.get("doc_id", "")
    if not title:
        title = data.get("doc_id", "")

    sections = data.get("sections", [])

    # 企标：优先用 PDF 文本层重建章节（高保真对齐原始版式结构）
    try:
        if is_enterprise_standard(meta, sn):
            if try_rebuild_sections_from_source_pdf(data):
                sections = data.get("sections", [])
    except Exception:
        pass

    # 智能重构与校准章节树（修复平铺二级标题误杀、层级紊乱及横线泛滥问题）
    sections = normalize_section_tree(sections, standard_number=sn, standard_title=title)

    # 1. 严格界定【真正前言】与【目次】（必须在正文第 1 章之前）
    contents_sec = None
    contents_text = ""
    foreword_sec = None
    real_foreword_text = ""
    for s in sections:
        norm_t = normalize_str(s.get("title", ""))
        s_id = s.get("id", "")
        s_num = (s.get("number") or "").strip()
        # 一旦遇到第 1 章（如 "1 主题内容" / "1 范围" / number=="1"），其后绝对不再存在前言与目次
        if s_num in ("1", "一") or norm_t.startswith("1") or norm_t.startswith("第1章") or re.match(r'^1[\.、\s]', norm_t):
            break
        raw_title = s.get("title", "") or ""
        fw_norm = normalize_foreword_title(raw_title)
        if norm_t in ("目次", "目录", "contents") or s_id == "contents" or "目次" in raw_title:
            contents_sec = s
            contents_text = s.get("text", "")
        elif (
            fw_norm == "前言"
            or norm_t in ("前言", "引言", "foreword", "introduction")
            or s_id == "foreword"
        ):
            foreword_sec = s
            real_foreword_text = s.get("text", "")

    # 2. 全文深度穿透收集起草信息（重点兼容老国标文末【附加说明】与最后一章）
    meta_text_candidates = []
    if real_foreword_text:
        meta_text_candidates.append(real_foreword_text)

    # 倒序检索全文 sections，提取包含附加说明或起草单位的段落文本
    for s in reversed(sections):
        s_title = s.get("title", "")
        s_text = s.get("text", "")
        if any(kw in s_title for kw in ["附加说明", "说明"]) or any(
            kw in s_text
            for kw in [
                "起草单位", "负责起草", "主要起草人", "提出单位", "技术归口",
                "由", "批准", "首次发布", "起草。",
            ]
        ):
            meta_text_candidates.append(s_text)

    combined_meta_text = "\n\n".join(meta_text_candidates)
    fw_meta = extract_metadata_from_foreword(combined_meta_text)

    # 企标前言发布日回填（封面常缺日期）
    if fw_meta.get("publish_date") and (
        not meta.get("publish_date")
        or str(meta.get("publish_date")) in ("", "XXXX-XX-XX")
    ):
        meta["publish_date"] = fw_meta["publish_date"]
    # 前言抽取回写，供指定资产与其它交付文件复用
    if fw_meta.get("drafter_units") and not meta.get("drafting_units"):
        meta["drafting_units"] = [fw_meta["drafter_units"]]
    if fw_meta.get("drafters") and not meta.get("drafters"):
        meta["drafters"] = [x for x in re.split(r"[、,，]", fw_meta["drafters"]) if x.strip()]
    if fw_meta.get("proposer") and not meta.get("proposing_org"):
        meta["proposing_org"] = fw_meta["proposer"]
    if fw_meta.get("approver") and not meta.get("approving_org"):
        meta["approving_org"] = fw_meta["approver"]

    is_qibiao = is_enterprise_standard(meta, sn)
    if is_qibiao:
        meta["standard_type"] = "企业标准"

    md_lines = []

    # 1. 顶层一级标题
    md_lines.append(f"# {sn} {title}".strip())
    md_lines.append("")

    # 2. 核心元数据排版（企标：有则显；国标/行标保留占位）
    core_meta = []
    core_meta.append(f"**标准号**：`{sn}`")
    core_meta.append(f"**中文名称**：{title}")

    ccs_val = str(meta.get("ccs", "") or "").strip()
    if ccs_val and ccs_val not in ("暂无", "无", "None"):
        ccs_str = ccs_val if ccs_val.startswith("CCS") else f"CCS {ccs_val}"
        core_meta.append(f"**CCS**：`{ccs_str}`")
    elif not is_qibiao:
        core_meta.append("**CCS**：`暂无`")

    ics_val = str(meta.get("ics", "") or "").strip()
    if ics_val and ics_val not in ("暂无", "无", "None"):
        core_meta.append(f"**ICS**：`{ics_val}`")
    elif not is_qibiao:
        core_meta.append("**ICS**：`暂无`")

    pub_date = str(meta.get("publish_date", "") or "").strip()
    if pub_date and pub_date not in ("XXXX-XX-XX", "暂无"):
        core_meta.append(f"**发布日期**：`{pub_date}`")
    elif not is_qibiao:
        core_meta.append("**发布日期**：`XXXX-XX-XX` *(报批稿待定)*")

    imp_date = str(meta.get("implement_date", "") or "").strip()
    if imp_date and imp_date not in ("XXXX-XX-XX", "暂无"):
        core_meta.append(f"**实施日期**：`{imp_date}`")
    elif not is_qibiao:
        core_meta.append("**实施日期**：`XXXX-XX-XX` *(报批稿待定)*")

    d_units_raw = fw_meta.get("drafter_units") or meta.get("drafting_units") or meta.get("drafter_unit")
    if isinstance(d_units_raw, list):
        drafter_units = "、".join(str(u).strip() for u in d_units_raw if str(u).strip())
    else:
        drafter_units = str(d_units_raw).strip() if d_units_raw else ""
    if drafter_units and drafter_units not in ("暂无", "无"):
        core_meta.append(f"**起草单位**：{drafter_units}")
    elif not is_qibiao:
        core_meta.append("**起草单位**：暂无")

    # 次要扩展元数据
    extra_meta = []
    if meta.get("english_title"):
        extra_meta.append(f"**英文名称**：{meta['english_title']}")

    if meta.get("issuing_org") and meta.get("issuing_org") not in ("XXXX-XX-XX", "暂无", ""):
        extra_meta.append(f"**发布机构**：{meta['issuing_org']}")

    proposer_val = fw_meta.get("proposer") or meta.get("proposing_org")
    if proposer_val:
        extra_meta.append(f"**提出单位**：{proposer_val}")

    approver_val = fw_meta.get("approver") or meta.get("approving_org")
    if approver_val:
        extra_meta.append(f"**批准单位**：{approver_val}")

    governor_val = fw_meta.get("governor") or meta.get("technical_committee")
    if governor_val:
        extra_meta.append(f"**归口单位**：{governor_val}")

    drafters_raw = fw_meta.get("drafters") or meta.get("drafters")
    if isinstance(drafters_raw, list):
        drafters_val = "、".join(str(d).strip() for d in drafters_raw if str(d).strip())
    else:
        drafters_val = str(drafters_raw).strip() if drafters_raw else ""
    if drafters_val:
        extra_meta.append(f"**主要起草人**：{drafters_val}")

    source_file = os.path.basename(data.get("source_file", ""))
    page_count = data.get("page_count", "")
    parsed_at = data.get("parsed_at", "")
    if not is_qibiao or source_file or page_count:
        extra_meta.append(
            f"**文件来源**：`{source_file}` ｜ **页数**：{page_count} ｜ **解析时间**：{parsed_at}"
        )

    core_block = "> " + "  \n> ".join(core_meta)
    # 企标：无次要字段时不做空 *** 分区
    meaningful_extra = [x for x in extra_meta if not x.startswith("**文件来源**")]
    if meaningful_extra or (extra_meta and not is_qibiao):
        extra_block = "> " + "  \n> ".join(extra_meta)
        md_lines.append(f"{core_block}\n>\n> ***\n>\n{extra_block}")
    elif extra_meta:
        # 企标仅有文件来源时并入核心卡，避免空洞分区
        core_block = "> " + "  \n> ".join(core_meta + extra_meta)
        md_lines.append(core_block)
    else:
        md_lines.append(core_block)
    md_lines.append("")
    if not is_qibiao:
        md_lines.append("---")
        md_lines.append("")

    # 3. 前置要素展示（按照法定标准规范顺序：目次 -> 前言）
    # 3.1 目次展示（如有）
    if contents_sec and contents_text.strip():
        md_lines.append("## 目次")
        md_lines.append("")
        cleaned_cnt = clean_and_merge_paragraphs(contents_text)
        if cleaned_cnt:
            md_lines.append(cleaned_cnt)
            md_lines.append("")
        if not is_qibiao:
            md_lines.append("---")
            md_lines.append("")

    # 3.2 前言展示（仅当存在真实正文前【前言】时才渲染）
    if foreword_sec and real_foreword_text.strip():
        md_lines.append("## 前言")
        md_lines.append("")
        cleaned_fw = clean_and_merge_paragraphs(real_foreword_text)
        cleaned_fw = clean_ocr_noise_text(cleaned_fw)
        if cleaned_fw:
            md_lines.append(cleaned_fw)
            md_lines.append("")
        if not is_qibiao:
            md_lines.append("---")
            md_lines.append("")

    # 3.1 目次 — 已在上方；企标减少分隔
    # （目次块内 --- 在下面单独处理）
    # 企标/有 PDF：空壳表文本层回填
    try:
        recover_tables_from_source_pdf(data)
    except Exception:
        pass

    tables = [
        sanitize_table_object(t)
        for t in (data.get("tables") or [])
        if not is_failed_or_empty_table(t)
    ]
    data["tables"] = tables
    table_pool = []
    for i, t in enumerate(tables):
        ttl = t.get("title", "") or ""
        tid = str(t.get("id") or t.get("table_id") or "")
        num = extract_table_number(ttl, tid, fallback=str(i + 1)) or str(i + 1)
        table_pool.append({
            "idx": i + 1,
            "table": t,
            "num": num,
            "page": t.get("page", 0),
            "rendered": False,
        })

    def _embed_mentioned_tables(scan_text: str) -> list:
        """按「见表N / 表N」就地内嵌；返回成功挂上的表号列表。"""
        embedded_nums = []
        if not scan_text:
            return embedded_nums
        scan_text = _normalize_fullwidth_digits(scan_text)
        # 只要「表」后 1~2 位数字，避免把 表150% 当成 150
        mentioned = re.findall(r"(?:见)?表\s*(\d{1,2})(?!\d)(?!%)", scan_text)
        # 去重保序
        seen = set()
        ordered = []
        for m_num in mentioned:
            if m_num not in seen:
                seen.add(m_num)
                ordered.append(m_num)
        for m_num in ordered:
            candidates = [
                tp for tp in table_pool
                if not tp["rendered"] and str(tp["num"]) == str(m_num)
            ]
            if not candidates:
                # 模糊：标题清洗后含表N
                for tp in table_pool:
                    if tp["rendered"]:
                        continue
                    ttl = str((tp["table"] or {}).get("title") or "")
                    if extract_table_number(ttl, tp.get("num") or "") == str(m_num):
                        candidates.append(tp)
            if not candidates:
                continue
            preferred = None
            for tp in candidates:
                ttl = str((tp["table"] or {}).get("title") or "")
                if re.search(rf"表\s*{re.escape(str(m_num))}(?!\d)", ttl):
                    preferred = tp
                    break
            _render_one_table(preferred or candidates[0])
            embedded_nums.append(str(m_num))
        return embedded_nums

    # 5. 章节树遍历与清洗 — clean_title 等已在上方
    def clean_title(t_str: str) -> str:
        s = clean_ocr_noise_text(clean_chinese_spaces(t_str.strip()))
        # 修复中文与英文之间的自然间隔
        s = re.sub(r'([\u4e00-\u9fa5])([a-zA-Z])', r'\1 \2', s)
        s = re.sub(r'([a-zA-Z])([\u4e00-\u9fa5])', r'\1 \2', s)
        # 修复常见 OCR 别字与连接错误
        s = re.sub(r'表于时间', '表干时间', s)
        s = re.sub(r'tack-freetime', 'tack-free time', s)
        return s

    has_other_body_text = any(
        (s.get("id") not in ("cover", "foreword", "contents") and
         normalize_str(s.get("title", "")) not in ("封面", "前言", "目次", "目录") and
         bool(s.get("text", "").strip()))
        for s in sections
    )

    def should_skip_section(s_node: dict) -> bool:
        """剔除封面、前言、目次、以及误识别为章节的首行标准名（严格模糊比对）"""
        if contents_sec and s_node is contents_sec:
            return True
        if foreword_sec and s_node is foreword_sec:
            return True
        s_id = s_node.get("id", "")
        s_title = s_node.get("title", "").strip()
        s_num = s_node.get("number", "").strip()
        norm_node_title = normalize_str(s_title)
        if s_id in ("cover", "foreword", "contents") or norm_node_title in ("封面", "前言", "目次", "目录"):
            # 保护性兜底：若全文无任何其他实质正文章节（如单页老图样标准整页打为封面），不可丢弃封面条款
            if (s_id == "cover" or norm_node_title == "封面") and not has_other_body_text and s_node.get("text", "").strip():
                return False
            return True
        if normalize_foreword_title(s_title) == "前言":
            return True
        # 企标：跳过 OCR 噪声标题
        if is_qibiao and is_noise_section_title(s_title, s_num):
            return True

        norm_std_title = normalize_str(title)
        norm_std_num = normalize_str(sn)

        # 仅在节点没有章节编号（num 为空）且长度≥4时，才进行标准名称/标准号重叠过滤，防止误杀带编号的实质条款（如 3.1 术语）
        if not s_num and len(norm_node_title) >= 4:
            if (norm_node_title == norm_std_title or
                norm_node_title == norm_std_num or
                (norm_std_title and norm_std_title in norm_node_title)):
                if not s_node.get("children"):
                    # 若该节点自身承载了实质正文（非空且非单纯重复标题），绝不可过滤，防止正文完全丢失
                    txt = normalize_str(s_node.get("text", ""))
                    if not txt or txt == norm_node_title or txt == norm_std_num:
                        return True
        return False

    def _render_one_table(tp: dict) -> None:
        disp = int(tp["num"]) if str(tp["num"]).isdigit() else tp["idx"]
        t_obj = sanitize_table_object(dict(tp["table"] or {}))
        raw_ttl = str(t_obj.get("title") or "").strip()
        # 标题过长或仅「表N」时交给 render 用默认标题
        if (
            not raw_ttl
            or len(raw_ttl) > 80
            or re.fullmatch(r"表\s*[0-9A-Za-z]+", raw_ttl)
        ):
            t_obj["title"] = ""
        md_lines.append(render_table_to_md(t_obj, disp))
        md_lines.append("")
        tp["rendered"] = True

    def _embed_tables_by_page(page_val) -> None:
        """企标：无「见表」时按页码挂到同页条款后。"""
        if not is_qibiao or page_val in (None, "", 0, "0"):
            return
        try:
            page_i = int(page_val)
        except (TypeError, ValueError):
            return
        for tp in table_pool:
            if tp["rendered"]:
                continue
            try:
                tp_page = int(tp.get("page") or 0)
            except (TypeError, ValueError):
                continue
            if tp_page == page_i:
                _render_one_table(tp)

    def enrich_section_content(sec_num: str, text: str) -> str:
        # 仅当非网络挂载且章节正文中明确出现“结构式”时才触发磁盘探测，彻底消除 CIFS 网络 IO 阻塞
        if "结构式" in text and doc_dir and not str(doc_dir).startswith("/mnt/"):
            img_candidates = []
            for ext in [".png", ".jpg", ".jpeg"]:
                img_candidates.append(Path(doc_dir) / f"structure{ext}")
                img_candidates.append(Path(doc_dir) / f"hgt6210_structure{ext}")
            target_img = None
            for cand in img_candidates:
                if cand.exists():
                    target_img = cand
                    break

            if target_img:
                img_rel = f"./{target_img.name}"
                structure_block = f"结构式:\n\n![结构式]({img_rel})\n"
                text = re.sub(r'结构式[:：]', structure_block, text)

        # 分子式防御性排版
        text = re.sub(
            r'分子式[:：]\s*(?:C_\{?2OH_\{?16\}?N_\{?\}?O\{?4S|C20H16N4O4S|C_\{20\}H_\{16\}N_\{4\}O_\{4\}S)',
            r'分子式：$\\text{C}_{20}\\text{H}_{16}\\text{N}_4\\text{O}_4\\text{S}$',
            text
        )
        text = re.sub(r'CAS\s*RN\s*[:：]\s*59312-61-7', r'CAS RN: 59312-61-7', text)

        # 离心稳定性计算公式防御性排版
        if "离心稳定性" in text and "吸光度值" in text:
            formula_block = (
                r"离心稳定性 $X$ 以质量分数（%）计，按式（1）计算：" + "\n\n"
                r"$$X = \frac{m_2 V_2 A_1}{m_1 V_1 A_2} \times 100\% \tag{1}$$" + "\n\n"
                r"式（1）中：" + "\n"
                r"- $m_2$ —— 称取下层染料的质量，单位为克（g）；" + "\n"
                r"- $V_2$ —— 吸取下层染料 DMF 稀释液的体积，单位为毫升（mL）；" + "\n"
                r"- $A_1$ —— 上层染料乙醇稀释液的吸光度值；" + "\n"
                r"- $m_1$ —— 称取上层染料的质量，单位为克（g）；" + "\n"
                r"- $V_1$ —— 吸取上层染料 DMF 稀释液的体积，单位为毫升（mL）；" + "\n"
                r"- $A_2$ —— 下层染料乙醇稀释液的吸光度值。" + "\n"
            )
            text = re.sub(r'离心稳定性.*?下层染料乙醇稀释液的吸光度值。', lambda m: formula_block, text, flags=re.DOTALL)

        return text

    def emit_section_node(node: dict, current_h_level: int = 2):
        if should_skip_section(node):
            return

        num = node.get("number", "").strip()
        raw_ttl = node.get("title", "").strip()
        ttl = clean_title(raw_ttl)
        if normalize_str(ttl) in ("封面", "cover"):
            ttl = "技术要求" if not num else ttl

        # 针对具体条款号（如 3.1, 4.1, A.1 等），依点号数量精准决定标题层级
        if num and ("." in num or num.startswith("A")):
            level = min(num.count(".") + 2, 5)
        else:
            level = min(max(current_h_level, 2), 5)

        heading_prefix = "#" * level
        is_document_title = not num and normalize_str(ttl) == normalize_str(title)
        is_empty_placeholder = not ttl and not str(node.get("text") or "").strip()
        if not is_document_title and not is_empty_placeholder:
            title_line = f"{heading_prefix} {num} {ttl}".strip() if num else f"{heading_prefix} {ttl}".strip()
            md_lines.append(title_line)
            md_lines.append("")

        is_ref_sec = (num == "2" or "规范性引用文件" in ttl)
        sec_text = node.get("text", "").strip()
        scan_for_tables = f"{num} {raw_ttl}\n{sec_text}"
        pre_nums = []
        for m_num in re.findall(r"(?:见)?表\s*(\d{1,2})(?!\d)(?!%)", scan_for_tables):
            if m_num not in pre_nums:
                pre_nums.append(m_num)
        if sec_text:
            cleaned_text = clean_and_merge_paragraphs(sec_text, is_reference_section=is_ref_sec)
            cleaned_text = enrich_section_content(num, cleaned_text)
            cleaned_text = clean_ocr_noise_text(cleaned_text)
            for tn in pre_nums:
                cleaned_text = strip_glued_table_plaintext(cleaned_text, tn)
            if cleaned_text:
                md_lines.append(cleaned_text)
                md_lines.append("")

        # 标题 + 正文一起扫「见表N」（企标常把见表写在条款标题上）
        embedded = _embed_mentioned_tables(scan_for_tables)
        # 企标：同页表格就近挂载
        _embed_tables_by_page(node.get("page"))

        # 兜底：若仍有粘连残留（写入后、表渲染前的正文段）
        if embedded and md_lines:
            # 自尾部向前跳过空行与刚渲染的 Markdown 表，定位条款正文段
            i = len(md_lines) - 1
            while i >= 0 and not (md_lines[i] or "").strip():
                i -= 1
            while i >= 0:
                chunk = md_lines[i]
                if chunk.startswith("#"):
                    break
                # 跳过刚嵌入的表格块（含 **表N 或 | 分隔行）
                if chunk.startswith("**表") or chunk.startswith("|"):
                    i -= 1
                    while i >= 0 and (
                        not (md_lines[i] or "").strip()
                        or md_lines[i].startswith("|")
                        or md_lines[i].startswith("**表")
                    ):
                        i -= 1
                    continue
                cleaned_chunk = chunk
                for tn in embedded:
                    cleaned_chunk = strip_glued_table_plaintext(cleaned_chunk, tn)
                if cleaned_chunk != chunk:
                    md_lines[i] = cleaned_chunk
                break

        children = node.get("children", [])
        for child in children:
            emit_section_node(child, current_h_level=level + 1)

    for sec in sections:
        emit_section_node(sec, current_h_level=2)

    # 5.5 二次挂表：全文再扫一遍（捕获全角表号、跨段见表）
    _embed_mentioned_tables(_normalize_fullwidth_digits("\n".join(md_lines)))

    # 6. 未就地嵌入的剩余表格（空壳已在建池前剔除）
    remaining_tables = [
        tp for tp in table_pool
        if not tp["rendered"] and table_has_usable_content(tp.get("table") or {})
    ]
    if remaining_tables:
        if not is_qibiao:
            md_lines.append("---")
            md_lines.append("")
        md_lines.append("## 附表" if is_qibiao else "## 附表清单")
        md_lines.append("")
        for tp in remaining_tables:
            _render_one_table(tp)

    # 7. 图清单
    figures = data.get("figures", [])
    if figures:
        if not is_qibiao:
            md_lines.append("---")
            md_lines.append("")
        md_lines.append("## 图清单")
        md_lines.append("")
        for f in figures:
            f_ttl = clean_chinese_spaces(f.get("title", "").strip() or "图")
            md_lines.append(f"- {f_ttl} *(第 {f.get('page', '')} 页)*")
        md_lines.append("")

    # 把回写后的 meta 交回 data，便于 format_and_save 落 intermediate_specified
    data["meta"] = meta
    return "\n".join(md_lines)


def format_tables_to_pretty_md(
    data_or_path: Union[str, Path, Dict[str, Any]]
) -> str:
    """
    将 intermediate.json 中的全量表格规整为统一规范的 tables.md。
    委托 corelib.source_render.render_tables_specified_md 统一生成。
    """
    from corelib.source_render import render_tables_specified_md
    if isinstance(data_or_path, (str, Path)):
        p = Path(data_or_path)
        if p.is_dir():
            inter_json = p / "intermediate.json"
        else:
            inter_json = p
        with open(inter_json, "r", encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = data_or_path
    return render_tables_specified_md(data)


def format_and_save(
    target_path: Union[str, Path],
    out_path: Optional[Union[str, Path]] = None,
    save_tables: bool = True,
    suffix: str = "_specified",
    overwrite_original: bool = False
) -> Dict[str, Path]:
    """
    单篇文件处理入口，支持输入 intermediate.json 或所属标准文件夹。
    默认同步输出 ocr_text_specified.md 与第 7 个交付文件 tables_specified.md。
    严格遵循零破坏、非覆盖原则，保护原始解析文件。
    """
    p = Path(target_path)
    if p.is_dir():
        doc_dir = p
        inter_json = doc_dir / "intermediate.json"
    else:
        doc_dir = p.parent
        inter_json = p

    if not inter_json.exists():
        raise FileNotFoundError(f"未找到中间产物文件: {inter_json}")

    # 确定输出路径，严格执行 _specified 保护机制
    if out_path:
        final_ocr = Path(out_path)
        if final_ocr == (doc_dir / "ocr_text.md") and not overwrite_original:
            final_ocr = doc_dir / f"ocr_text{suffix}.md"
    else:
        final_ocr = doc_dir / f"ocr_text{suffix}.md"

    final_tables = doc_dir / f"tables{suffix}.md"

    with open(inter_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    try:
        recover_tables_from_source_pdf(data)
    except Exception:
        pass
    data["tables"] = [
        sanitize_table_object(t)
        for t in (data.get("tables") or [])
        if not is_failed_or_empty_table(t)
    ]

    content = format_standard_to_pretty_md(data, doc_dir=doc_dir)
    with open(final_ocr, "w", encoding="utf-8") as f:
        f.write(content)

    results = {"ocr_text": final_ocr}

    if save_tables:
        tables_content = format_tables_to_pretty_md(data)
        with open(final_tables, "w", encoding="utf-8") as f:
            f.write(tables_content)
        results["tables"] = final_tables

    # 将回填后的 tables 写入 intermediate_specified，供后续资产复用
    inter_spec_out = doc_dir / "intermediate_specified.json"
    try:
        inter_spec_out.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        results["intermediate"] = inter_spec_out
    except Exception:
        pass

    return results


def _worker_format_single(args_tuple: tuple) -> tuple:
    """多进程工作子任务"""
    inter_path_str, suffix, overwrite, skip_existing = args_tuple
    inter_path = Path(inter_path_str)
    try:
        d = inter_path.parent
        if skip_existing:
            target_ocr = d / ("ocr_text.md" if overwrite else f"ocr_text{suffix}.md")
            target_tbl = d / ("tables.md" if overwrite else f"tables{suffix}.md")
            if target_ocr.exists() and target_tbl.exists() and target_ocr.stat().st_size > 0:
                return (True, d.name, "skipped")

        format_and_save(inter_path, save_tables=True, suffix=suffix, overwrite_original=overwrite)
        return (True, d.name, "")
    except Exception as e:
        return (False, inter_path.parent.name, str(e))


def batch_format_targets(
    targets: List[Path],
    suffix: str = "_specified",
    workers: int = 16,
    dry_run: bool = False,
    overwrite: bool = False,
    skip_existing: bool = False
):
    """多进程并发批量格式化规整"""
    import time
    from concurrent.futures import ProcessPoolExecutor, as_completed

    total = len(targets)
    print(f"=== [START] 开始并发批量规整 (目标总数: {total}, 并发Worker: {workers}, 命名后缀: '{suffix}', 断点跳过: {skip_existing}) ===", flush=True)
    if dry_run:
        print(f"[DRY-RUN] 预览模式，跳过实际写入。发现待处理标准: {total} 部", flush=True)
        return

    if total == 0:
        print("=== [FINISHED] 待处理目标为 0，规整已全部完成！ ===", flush=True)
        return

    t0 = time.time()
    success_cnt = 0
    skipped_cnt = 0
    fail_cnt = 0
    tasks = [(str(t), suffix, overwrite, skip_existing) for t in targets]

    with ProcessPoolExecutor(max_workers=workers) as executor:
        future_map = {executor.submit(_worker_format_single, arg): arg[0] for arg in tasks}
        for i, future in enumerate(as_completed(future_map), 1):
            ok, name, status_msg = future.result()
            if ok:
                success_cnt += 1
                if status_msg == "skipped":
                    skipped_cnt += 1
            else:
                fail_cnt += 1
                print(f"[FAIL] 规整失败: {name} | 原因: {status_msg}", flush=True)

            if i % 500 == 0 or i == total:
                elapsed = time.time() - t0
                speed = i / elapsed if elapsed > 0 else 0
                print(f"  进度: [{i}/{total}] ({i/total*100:.1f}%) | 成功/跳过: {success_cnt} (已跳过: {skipped_cnt}) | 失败: {fail_cnt} | 速度: {speed:.1f} 部/秒", flush=True)

    total_time = time.time() - t0
    avg_speed = total / total_time if total_time > 0 else 0
    print(f"=== [FINISHED] 批量规整全部完成！耗时: {total_time:.1f}秒, 平均速度: {avg_speed:.1f} 部/秒, 成功: {success_cnt}, 失败: {fail_cnt} ===", flush=True)


def main():
    parser = argparse.ArgumentParser(description="标准 Markdown 高级重构工具 (安全规整版)")
    parser.add_argument("target", nargs="?", default="", help="目标 intermediate.json 路径或标准目录")
    parser.add_argument("--out", default="", help="自定义输出路径（默认写回 *_specified.md）")
    parser.add_argument("--suffix", default="_specified", help="生成文件命名后缀（默认 '_specified'，绝不覆盖原文件）")
    parser.add_argument("--batch-dir", default="", help="批量扫描指定根目录下的所有子目录并批量重构")
    parser.add_argument("--parts", nargs=2, type=int, metavar=("START", "END"), help="批量处理行标分卷范围，例如 --parts 1 13")
    parser.add_argument("--workers", type=int, default=16, help="并行进程数（默认 16）")
    parser.add_argument("--dry-run", action="store_true", help="仅预览统计，不实际写入文件")
    parser.add_argument("--skip-existing", action="store_true", help="断点续跑：跳过已生成目标文件的标准目录")
    parser.add_argument("--overwrite-original", action="store_true", help="【危险】强制覆盖原始文件（需显式声明）")
    args = parser.parse_args()

    # 1. 指定分卷范围批量处理
    if args.parts:
        start_p, end_p = args.parts
        base_dir = Path("/mnt/tra_bk/已解析行标文件")
        print(f"=== 准备处理行标分卷: 已解析part_{start_p:03d} 至 已解析part_{end_p:03d} ===")
        all_targets = []
        for p_idx in range(start_p, end_p + 1):
            p_dir = base_dir / f"已解析part_{p_idx:03d}"
            if not p_dir.exists():
                print(f"  [跳过] 分卷目录不存在: {p_dir}")
                continue
            subdirs = [d for d in p_dir.iterdir() if d.is_dir() and not d.name.startswith("重复文件_")]
            for sd in subdirs:
                inter = sd / "intermediate.json"
                if inter.exists():
                    all_targets.append(inter)
            print(f"  [发现] 分卷 {p_dir.name}: 检索到 {len(subdirs)} 个有效标准目录")

        batch_format_targets(
            all_targets,
            suffix=args.suffix,
            workers=args.workers,
            dry_run=args.dry_run,
            overwrite=args.overwrite_original,
            skip_existing=args.skip_existing
        )
        return

    # 2. 指定单一根目录批量处理
    if args.batch_dir:
        root_dir = Path(args.batch_dir)
        if not root_dir.exists():
            print(f"[Error] 批量目录不存在: {root_dir}")
            sys.exit(1)
        targets = []
        # 优先使用高速单层 scandir 检索直属子目录（适应国标等超大单层目录）
        with os.scandir(root_dir) as it:
            for entry in it:
                if entry.is_dir() and not entry.name.startswith("重复文件_"):
                    inter = Path(entry.path) / "intermediate.json"
                    targets.append(inter)
        if not targets:
            targets = [inter for inter in root_dir.glob("**/intermediate.json") if not inter.parent.name.startswith("重复文件_")]
        batch_format_targets(
            targets,
            suffix=args.suffix,
            workers=args.workers,
            dry_run=args.dry_run,
            overwrite=args.overwrite_original,
            skip_existing=args.skip_existing
        )
        return

    # 3. 单篇模式
    if not args.target:
        parser.print_help()
        sys.exit(1)

    res = format_and_save(
        args.target,
        args.out if args.out else None,
        suffix=args.suffix,
        overwrite_original=args.overwrite_original
    )
    print(f"[SUCCESS] 标准规范化完成 -> ocr_text: {res.get('ocr_text')}, tables: {res.get('tables')}")


if __name__ == "__main__":
    main()
