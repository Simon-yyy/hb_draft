# -*- coding: utf-8 -*-
"""从 output/<doc_id>/ocr_text.md（及 intermediate.json）导出标准入库 Excel。

字段顺序（与入库表一致）：
  id, std_code, std_chinesename, ccs, ics, drafter, need_review, review_note, create_time

用法：
  python scripts/export_std_catalog.py
  python scripts/export_std_catalog.py --output output/标准入库清单.xlsx
  python scripts/export_std_catalog.py --doc-id QXT_812-2026
  python scripts/export_std_catalog.py --id-mode uuid
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED_CATALOG_FIELDS = (
    "std_code",
    "std_chinesename",
    "ccs",
    "ics",
    "drafter",
)
FIELD_LABELS = {
    "std_code": "标准号",
    "std_chinesename": "标准中文名称",
    "ccs": "CCS",
    "ics": "ICS",
    "drafter": "起草单位",
}

COLUMNS = [
    "id",
    "std_code",
    "std_chinesename",
    "ccs",
    "ics",
    "drafter",
    "missing_fields",
    "need_review",
    "review_note",
    "create_time",
]
# Excel 表头显示名（内部字段名 → 入库表列名）
COLUMN_HEADERS = {
    "id": "序号",
    "std_code": "标准号",
    "std_chinesename": "标准中文名称",
    "ccs": "CCS",
    "ics": "ICS",
    "drafter": "起草单位",
    "missing_fields": "缺失字段",
    "need_review": "需人工复核",
    "review_note": "复核说明",
    "create_time": "创建时间",
}


def missing_catalog_fields(data: dict) -> list[str]:
    """返回缺失的入库字段键名。"""
    return [k for k in REQUIRED_CATALOG_FIELDS if not str(data.get(k) or "").strip()]


def catalog_deliver_ok(data: dict) -> bool:
    """至少采集到一个字段即可入库；五字段全缺才算失败。"""
    return len(missing_catalog_fields(data)) < len(REQUIRED_CATALOG_FIELDS)


def format_missing_fields(missing: list[str]) -> str:
    return "、".join(FIELD_LABELS.get(k, k) for k in missing)

# ICS：允许 67.060 / 67-060 / 67 060（封面 OCR 常把点扫成空格）
_ICS_RE = re.compile(
    r"ICS\s*[：:]?\s*(\d{2})\s*[.\-．—\s]+\s*(\d{2,3})(?:\s*[.\-．—]\s*(\d{1,3}))?",
    re.I,
)
# 无 ICS 前缀时的弱匹配；需避开「2026-07-21」日期
_ICS_NUM_ONLY_RE = re.compile(r"(?<!\d)(\d{2}[.\-．—]\d{2,3}(?:\.\d{1,3})?)(?!\d)")
_CCS_RE = re.compile(r"CCS\s*([A-Z])\s*(\d{1,3})", re.I)
_CCS_COMPACT_RE = re.compile(r"CCS([A-Z])\s*(\d{1,3})", re.I)
# 轻工/报批稿封面常见写「分类号：X10」或「分类号Y41」（可无冒号/空格）
_CCS_FENLEI_RE = re.compile(r"分类号\s*[：:]?\s*([A-Z])\s*(\d{1,3})", re.I)
# 封面常见：ICS 下一行直接写分类号，无 CCS/分类号字样，如 "E 14" / "Y 58" / "Y58"
_CCS_PAIR_RE = re.compile(r"^([A-Z])\s*(\d{1,3})$", re.I)
# 紧邻匹配（无噪声插入时）；中间可夹水印时走 _extract_ccs_after_ics
_CCS_BARE_RE = re.compile(
    r"ICS\s*\d{2}(?:[.\-．—\s]+\d{2,3})+\s*[\n\r]+([A-Z])\s*(\d{1,3})\b",
    re.I,
)
# ICS 与无标签 CCS 之间常见的水印/残片行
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
# 前言/报批稿常见标签变体：「起草单位」「起草的单位」「参加起草单位有：」等
_DOC_REF = r"本(?:文件|部分|标准)"
_DRAFTER_MAIN_LABEL = rf"{_DOC_REF}(?:主要|负责)?起草(?:的)?单位(?:有)?"
_DRAFTER_JOIN_LABEL = rf"{_DOC_REF}参加起草(?:的)?单位(?:有)?"
# 本文件/本部分/本标准 + 可选「主要/负责」起草单位
# 终止于起草人/参加起草/首次发布/章节标题等；不要用「$」吞掉全文
_DRAFTER_RE = re.compile(
    rf"{_DRAFTER_MAIN_LABEL}[：:]\s*(.+?)"
    r"(?="
    r"本(?:文件|部分|标准)(?:主要)?起草人|"
    rf"{_DRAFTER_JOIN_LABEL}|"
    r"本(?:文件|部分|标准)首次发布|"
    r"\n#{1,6}\s|"
    r"\n\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_DRAFTER_JOIN_RE = re.compile(
    rf"{_DRAFTER_JOIN_LABEL}[：:]\s*(.+?)"
    r"(?="
    r"本(?:文件|部分|标准)(?:主要)?起草人|"
    r"本(?:文件|部分|标准)首次发布|"
    r"\n#{1,6}\s|"
    r"\n\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_DRAFTER_VALUE_STOP_RE = re.compile(
    r"(?:"
    r"本(?:文件|部分|标准)(?:主要)?起草人|"
    r"本(?:文件|部分|标准)首次发布|"
    r"本(?:文件|部分|标准)所代替|"
    r"本(?:文件|部分|标准)自实施|"
    r"本标准的历次版本|"
    r"所代替标准的历次|"
    r"历次版本发布|"
    r"#{1,6}\s|"
    r"\d+(?:\.\d+)*\s*范围"
    r")"
)
# OCR 常丢失「本标准起草单位：」标签，但保留「负责组织起草」后的单位名单
_DRAFTER_LABEL_INNER_RE = re.compile(
    rf"{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL}"
)
_DRAFTER_ORPHAN_LIST_RE = re.compile(
    r"(?:组织(?:负责)?|负责)起草[。．.\s]*"
    r"([\s\S]{10,2500}?)"
    r"(?="
    r"本(?:文件|部分|标准)(?:主要)?起草人|"
    r"本(?:文件|部分|标准)首次发布|"
    r"\n#{1,6}\s|"
    r"\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_ORG_HINT_RE = re.compile(
    r"(有限公司|股份公司|集团|研究总院|研究院|研究所|大学|学院|中心|"
    r"总站|分院|工厂|厂|医院|委员会|检验院|检测院|推广站|管理局|总院|"
    r"工业园|"
    r"检验检疫局|出入境检验检疫局|质量技术监督局|监督局|海关|"
    r"协会|学会|联合会|商会|工作室|实验室)"
)
# 整段级噪声
_OCR_NOISE_RE = re.compile(
    r"(?:"
    r"caea|"
    r"click\s*to\s*buy|"
    r"pdf-?xchange|"
    r"docu-?track|"
    r"https?://\S+|"
    r"www\.[A-Za-z0-9._/\-]+|"
    r"(?:std\.)?miit(?:\.gov)?(?:\.cn)?|"
    r"[A-Za-z]*gov\.?[A-Za-z]*\.?cn|"
    r"[A-Za-z]*yov\.?cn|"
    r"[A-Za-z]*ov\.?cn"
    r")",
    re.I,
)
# 嵌在单位名中间的水印/域名碎片：花生OV.Ci油、研究.cn院、集cn团
_EMBEDDED_OCR_NOISE_RE = re.compile(
    r"(?:"
    r"[A-Za-z]{0,6}\.?(?:gov|yov|ov|miit|std|www|http|caea|guiit|iit)[A-Za-z0-9._/\-]{0,20}|"
    r"(?:^|(?<=[\u4e00-\u9fff]))(?:cn|com|net|org|td|EM|Ci|OV|Stc|SLL|std)(?=[\u4e00-\u9fff]|$)|"
    r"[A-Za-z]{1,4}\.[A-Za-z]{1,4}|"  # v.Ci / OV.Ci
    r"\.[A-Za-z]{2,4}"  # .cn .mil
    r")",
    re.I,
)
# 常见行标/国标前缀（含无斜杠紧凑写法）
_STD_PREFIX_ALT = (
    r"GB/?T?|NB/?[TZ]?|NBT|NBZ|QB/?T?|QBT|QC/?T?|QCT|QX/?T?|QXT|"
    r"SJ/?T?|SJT|SB/?T?|SBT|SH/?T?|SHT|RB/?T?|RBT|"
    r"YY/?T?|HG/?T?|SY/?T?|NY/?T?|NYT|HJ/?T?|JT/?T?|DL/?T?|AQ|DB\d*/?T?"
)
_STD_NO_RE = re.compile(
    rf"(?:{_STD_PREFIX_ALT}|Q/[\w\u4e00-\u9fff]+)"
    r"\s*"
    r"\d+(?:\.\d+)*"
    r"(?:[-—]\d{4})?",
    re.I,
)
# 从目录/文件名抽标准号：不依赖白名单——任意 2~5 字母前缀 + 编号 + 可选年份
# QBT 1543-2014_F_xxx → QB/T 1543-2014；SJT_11445.2-2012 → SJ/T 11445.2-2012
_STD_FROM_NAME_RE = re.compile(
    r"^(?P<pre>[A-Za-z]{2,5}(?:/?[A-Za-z])?)"
    r"[\s_\-]*"
    r"(?P<num>\d+(?:\.\d+)*)"
    r"(?:[\-—_](?P<year>\d{4}))?",
    re.I,
)
_STD_PREFIX_MAP = {
    "QBT": "QB/T",
    "QCT": "QC/T",
    "NBT": "NB/T",
    "NBZ": "NB/Z",
    "NYT": "NY/T",
    "QXT": "QX/T",
    "SJT": "SJ/T",
    "SBT": "SB/T",
    "SHT": "SH/T",
    "RBT": "RB/T",
    "GBT": "GB/T",
    "YYT": "YY/T",
    "HGT": "HG/T",
    "SYT": "SY/T",
    "HJT": "HJ/T",
    "JTT": "JT/T",
    "DLT": "DL/T",
    "QB": "QB/T",
    "NB": "NB/T",
    "QX": "QX/T",
    "QC": "QC/T",
    "SJ": "SJ/T",
    "SB": "SB/T",
    "YY": "YY/T",
    "HG": "HG/T",
    "GB": "GB/T",
    "SY": "SY/T",
    "NY": "NY/T",
    "HJ": "HJ/T",
    "JT": "JT/T",
    "DL": "DL/T",
    "SH": "SH/T",
    "RB": "RB/T",
}


def _normalize_std_prefix(pre: str) -> str:
    """把 QBT/SJT/NBZ 等紧凑前缀规范成 QB/T、SJ/T、NB/Z。"""
    p = re.sub(r"[\s_]+", "", (pre or "")).upper()
    if not p:
        return ""
    if p in _STD_PREFIX_MAP:
        return _STD_PREFIX_MAP[p]
    if "/" in p:
        return p
    # 通用：XXT → XX/T，XXZ → XX/Z（覆盖未列入白名单的行标前缀）
    if len(p) >= 3 and p[-1] in "TZ" and p[:-1].isalpha():
        return f"{p[:-1]}/{p[-1]}"
    if len(p) == 2 and p.isalpha():
        return f"{p}/T"
    return p

_TITLE_NOISE = (
    "封面", "前置信息", "目次", "前言", "引言",
    "中国标准出版社", "国家标准出版社", "煤炭工业出版社",
    "国家能源局", "国家煤矿安全监察局",
    "行业标准", "国家标准", "备案号", "规范性引用", "术语和定义",
    "click to buy", "pdf-xchange", "www.",
)
# 封面模板/页眉页脚/发文机关/章节套话 — 常被 OCR 成「中文名」
_TITLE_TEMPLATE_RE = re.compile(
    r"(?:"
    r"点击此处|"
    r"一致性程度|"
    r"本稿完成|"
    r"完成日期|"
    r"完成口期|"
    r"与国际标准一致性|"
    r"报批稿|"
    r"征求意见稿|"
    r"送审稿|"
    r"std\.?\s*miit|"
    r"gov\.cn|"
    r"XXXX[-—/年]|"
    # 第 2 章「规范性引用文件」开篇套话（常被当成标准中文名）
    r"下列文件|"
    r"必不可少|"
    r"注日期的引用|"
    r"不注日期的引用|"
    r"适用于本文件|"
    r"规范性引用文件|"
    r"修改单|"
    r"本次修订|"
    r"编辑性修改|"
    r"主要内容包括|"
    r"除做编辑性"
    r")",
    re.I,
)
_TITLE_AGENCY_RE = re.compile(
    r"^[\(（]?(?:"
    r"中华人民共和国.{0,24}(?:行业)?标准|"
    r"中华人民共和国(?:工业和信息化部|农业部|国家质量监督检验检疫总局|"
    r"国家市场监督管理总局|国家能源局)|"
    r"(?:国)?(?:工业和信息化部|农业部|国家能源局|国家煤矿安全监察局)|"
    r"代替\s*[A-Z]{1,5}/?T?[\d.\-—]+"
    r")[\)）]?$"
)


def _is_bad_title(s: str, *, min_cjk: int = 4) -> bool:
    """过滤章节标题、出版社、封面模板、发文机关等不应作为中文名称的文本。"""
    t = (s or "").strip()
    if not t:
        return True
    if t.startswith("#"):
        return True
    compact = re.sub(r"[\s#\*]+", "", t)
    if not compact:
        return True
    if re.fullmatch(r"[#＃]*封面及?前置信息", compact):
        return True
    if _TITLE_TEMPLATE_RE.search(compact) or _TITLE_TEMPLATE_RE.search(t):
        return True
    if _TITLE_AGENCY_RE.match(compact) or _TITLE_AGENCY_RE.match(t.strip("（）()")):
        return True
    # 「中华人民共和国××行业标准」整行（允许前后少许空白/括号）
    if re.fullmatch(r"[（(]*中华人民共和国.{0,20}(?:行业)?标准[）)]*", compact):
        return True
    low = compact.lower()
    for n in _TITLE_NOISE:
        nl = n.lower()
        if compact == n or compact == f"##{n}" or low == nl:
            return True
        if nl in ("封面", "前置信息", "目次", "前言") and nl in low and len(compact) <= 12:
            return True
        if n in ("中国标准出版社", "国家标准出版社", "煤炭工业出版社", "国家能源局", "国家煤矿安全监察局"):
            if compact == n or compact.startswith(n):
                return True
    if re.fullmatch(r"[\dIVXⅢ\.\s\-—]+", compact, re.I):
        return True
    if not re.search(rf"[\u4e00-\u9fff]{{{int(min_cjk)},}}", compact):
        return True
    # 单独的「发布/出版/实施」
    if compact in ("发布", "出版", "实施", "颁布"):
        return True
    # 纯括号日期/备注，无实质标准名
    if re.fullmatch(r"[（(][^）)]{2,40}[）)]", compact) and not re.search(
        r"(?:技术|规程|规范|方法|条件|要求|通则|导则|试验|测定|检验)", compact
    ):
        return True
    # 误把前言/起草/修订说明段落当标题
    if re.search(r"(?:起草单位|参加起草|提出并归口|主要起草人|本标准由)", compact):
        return True
    if re.search(
        r"(?:产品分类按|增加了.+|修改了.+|删除了.+|相比.+版本|本(?:文件|部分|标准)代替)",
        compact,
    ):
        return True
    if compact.count("、") >= 3 and len(compact) > 40:
        return True
    # 章节开篇套话常在 70~90 字，不能只靠 >80
    if len(compact) > 60 and re.search(
        r"(?:下列文件|引用文件|适用于本文件|起草单位|主要起草人)", compact
    ):
        return True
    if len(compact) > 80:
        return True
    return False


def _prefer_filename_title(ocr_title: str, name_title: str) -> str:
    """有可靠文件名 _F_ 段时优先用文件名（封面 OCR 常把模板/修订说明当标题）。"""
    name_title = (name_title or "").strip()
    ocr_title = (ocr_title or "").strip()
    name_ok = bool(name_title) and not _is_bad_title(name_title, min_cjk=1)
    if name_ok:
        return name_title
    if ocr_title and not _is_bad_title(ocr_title):
        return ocr_title
    return name_title or ocr_title


def _clean_title(s: str, *, min_cjk: int = 4) -> str:
    t = (s or "").strip()
    t = re.sub(r"^#+\s*", "", t)
    t = t.strip("*").strip()
    if _is_bad_title(t, min_cjk=min_cjk):
        return ""
    return t


def _title_from_name(name: str) -> str:
    """从目录名/文件名抽中文名：…_F_煤矿… / QBT 1886-2012 自行车 脚蹬 / QBT 1947.3-2012 笙。

    文件名标题允许短至 1 个汉字（如「笙」「箫」）。
    """
    s = (name or "").strip()
    s = re.sub(r"\.pdf$", "", s, flags=re.I)
    m = re.search(r"_F_(.+)$", s)
    if m:
        return _clean_title(m.group(1).replace("_", " ").strip(), min_cjk=1)
    # 兼容 QB/T 与 QBT、带空格/下划线的目录名
    m = re.match(
        r"^(?:GB/?T?|NB/?T?|NBT|QX/?T?|QXT|YY/?T?|HG/?T?|QB/?T?|QBT|AQ|"
        r"DB(?:\d+/)?T?|SB/?T?|SBT|NY/?T?|NYT)"
        r"[\s_\-]*[\d.\-—]+(?:[\-—_]\d{4})?[_\s\-—]+(.+)$",
        s,
        re.I,
    )
    if m:
        tail = re.sub(r"^F_", "", m.group(1).strip(" _-—"))
        return _clean_title(tail.replace("_", " ").strip(), min_cjk=1)
    return ""

def _pick_cover_title(lines: list[str]) -> str:
    """从封面行选中文标准名：优先较长、且非噪声的中文行。"""
    cands = []
    for ln in lines:
        t = ln.strip().strip("*")
        if _is_bad_title(t):
            continue
        if _STD_NO_RE.search(t):
            continue
        if re.match(r"^(ICS|CCS)\b", t, re.I):
            continue
        if re.search(r"\d{4}[-—/年].*(发布|实施)", t):
            continue
        if re.fullmatch(r"[A-Za-z0-9\s\.\-_,;:()+/]+", t):
            continue
        # 发文机关/「中华人民共和国」起头的短行降权（通常不是标准名）
        if t.startswith("中华人民共和国") and len(re.findall(r"[\u4e00-\u9fff]", t)) <= 16:
            continue
        cjk = len(re.findall(r"[\u4e00-\u9fff]", t))
        if cjk < 2:
            continue
        if _is_bad_title(t, min_cjk=2):
            continue
        eng = len(re.findall(r"[A-Za-z]", t))
        score = cjk * 2 - eng
        # 含技术类关键词加分；过长修订说明降权
        if re.search(r"(技术|规程|规范|方法|条件|要求|通则|导则|试验|测定|检验)", t):
            score += 8
        if len(t) > 40:
            score -= 10
        cands.append((score, cjk, t))
    if not cands:
        return ""
    cands.sort(key=lambda x: (x[0], x[1], len(x[2])), reverse=True)
    return cands[0][2]


def _norm_space(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


# 全角英数/括号/连字符/斜杠/点号 → 半角；汉字保持不变
_FULLWIDTH_TO_HALF = str.maketrans(
    "ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ"
    "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"
    "０１２３４５６７８９（）［］【】－﹣／．",
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz"
    "0123456789()[][]--/.",
)


def to_halfwidth_ascii(s: str) -> str:
    """汉字保留全角；英文、数字、括号、连字符统一为半角。"""
    if not s:
        return ""
    # 各类破折号/连字符先归一为半角 -
    s = str(s).replace("\u3000", " ")
    s = re.sub(r"[—–―‐‑‒]", "-", s)
    return s.translate(_FULLWIDTH_TO_HALF)


def normalize_catalog_text(s: str) -> str:
    """通用入库文本：去多余空白 + 英数括号连字符半角化。"""
    if not s:
        return ""
    # 名称内部空格（含 OCR 断行）去掉，避免「保 障中心」
    s = re.sub(r"\s+", "", str(s).replace("\u3000", " ").strip())
    return to_halfwidth_ascii(s)


def normalize_std_code(code: str) -> str:
    """规范标准编号为库内写法：GB/T 11297.6-1989。

    - 去掉 NBT_ 这类下划线 → NB/T
    - 前缀与序号之间空格（如 GB/T␠11297.6）
    - 年份前用半角连字符 -（不是长横线 —）
    """
    s = (code or "").strip()
    if not s:
        return ""
    s = to_halfwidth_ascii(s.replace("\u3000", " "))
    # 下划线直接去掉（NBT_11632 → NBT11632），不要变成连字符
    s = s.replace("_", "")
    # 统一各类连字符，便于解析；输出年份用半角 -
    s = re.sub(r"[—–―‐‑‒]", "-", s)
    s = re.sub(r"\s+", "", s)
    s = re.sub(r"-{2,}", "-", s)
    # 残缺年份
    s = re.sub(r"-\d{1,3}$", "", s)
    s = s.rstrip("-./")

    m = re.match(
        r"^(?P<pre>[A-Za-z]{1,5}(?:/[A-Za-z])?)"
        r"(?P<num>\d+(?:\.\d+)*)"
        r"(?:-(?P<year>\d{4}))?"
        r"$",
        s,
        re.I,
    )
    if not m:
        # 兜底：至少去掉下划线与尾部 -
        return s.replace("_", "").rstrip("-")

    pre = (m.group("pre") or "").upper().replace(" ", "")
    pre = _normalize_std_prefix(pre)
    num = m.group("num") or ""
    year = m.group("year") or ""
    out = f"{pre} {num}" if pre else num
    if year:
        out += f"-{year}"
    return out


def _std_code_key(code: str) -> str:
    """比较用：去掉空格/斜杠/连字符后的紧凑键。"""
    return re.sub(r"[\s/_—–\-]+", "", (code or "")).upper()


def _std_code_from_name(name: str) -> str:
    """从目录名/文件名抽完整标准号（含年份）。"""
    s = re.sub(r"\.pdf$", "", (name or "").strip(), flags=re.I)
    s = re.split(r"_F_", s, maxsplit=1)[0].strip(" _-—")
    m = _STD_FROM_NAME_RE.match(s)
    if not m:
        return ""
    pre = _normalize_std_prefix(m.group("pre") or "")
    num = m.group("num") or ""
    year = m.group("year") or ""
    raw = f"{pre}{num}"
    if year:
        raw += f"-{year}"
    return normalize_std_code(raw)


def _prefer_std_code(ocr_code: str, name_code: str) -> str:
    """优先采用目录/文件名中的标准号，避免正文引用文件里的 GB/T 误入库。"""
    o = normalize_std_code(ocr_code)
    n = normalize_std_code(name_code)
    if n:
        if not o:
            return n
        o_key = _std_code_key(o)
        n_key = _std_code_key(n)
        # 前缀不同（如 GB/T vs QC/T）或编号不同：以文件名为准
        o_pre = re.sub(r"\d.*", "", o_key)
        n_pre = re.sub(r"\d.*", "", n_key)
        if o_pre != n_pre or o_key != n_key:
            return n
        o_has_year = bool(re.search(r"-\d{4}$", o))
        n_has_year = bool(re.search(r"-\d{4}$", n))
        if n_has_year and not o_has_year:
            return n
        return n
    return o


def _norm_ccs(letter: str, num: str) -> str:
    letter = to_halfwidth_ascii((letter or "").strip()).upper()
    num = to_halfwidth_ascii((num or "").strip())
    if not letter or not num:
        return ""
    return f"{letter} {num.zfill(2) if len(num) <= 2 else num}"


def _is_valid_ccs(v: str) -> bool:
    """CCS 必须含字母+数字，纯数字（如标准号碎片 17）无效。"""
    s = to_halfwidth_ascii(_norm_space(v or ""))
    return bool(re.fullmatch(r"[A-Z]\s*\d{1,3}", s, re.I))


def _dedupe_ics_list(items: list[str]) -> list[str]:
    """去重；父子级只保留更细的（73.100 + 73.100.99 → 73.100.99）；不同分类全部保留。"""
    items = _uniq_keep_order(items)
    out: list[str] = []
    for x in items:
        if any(other != x and other.startswith(x + ".") for other in items):
            continue
        out.append(x)
    return out


def _finalize_ics(s: str) -> str:
    """ICS 输出：去掉前缀残片，只保留完整号（如 29.140.99）。"""
    parts = [p.strip() for p in re.split(r"[;；]", s or "") if p.strip()]
    parts = _dedupe_ics_list(parts)
    return "；".join(parts)


def _finalize_ccs(s: str) -> str:
    """CCS 统一为「K 70」格式：字母 + 空格 + 数字。"""
    s = to_halfwidth_ascii(_norm_space(s or ""))
    m = re.fullmatch(r"([A-Z])\s*(\d{1,3})", s, re.I)
    if not m:
        return s if _is_valid_ccs(s) else ""
    letter = m.group(1).upper()
    num = m.group(2)
    return f"{letter} {num.zfill(2) if len(num) <= 2 else num}"


def _uniq_keep_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for x in items:
        x = to_halfwidth_ascii(_norm_space(x))
        if not x or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def _norm_ics_value(a: str, b: str, c: str | None = None) -> str:
    a = to_halfwidth_ascii((a or "").strip())
    b = to_halfwidth_ascii((b or "").strip())
    c = to_halfwidth_ascii((c or "").strip()) if c else ""
    out = f"{a}.{b}"
    if c:
        out += f".{c}"
    return out


def _looks_like_date_ics(v: str) -> bool:
    """排除把日期片段（如 07-21）误当 ICS。"""
    m = re.fullmatch(r"(\d{2})\.(\d{2})(?:\.\d{1,3})?", to_halfwidth_ascii(v or ""))
    if not m:
        return False
    # 仅两段且像月-日时，视为日期而非 ICS
    if m.group(0).count(".") == 1:
        mm, dd = int(m.group(1)), int(m.group(2))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return True
    return False


def _looks_like_price_ics(v: str) -> bool:
    """排除定价金额（如 14.00 元）被当成 ICS。"""
    m = re.fullmatch(r"(\d{2})\.(\d{2})(?:\.\d{1,3})?", to_halfwidth_ascii(v or ""))
    if not m:
        return False
    # ICS 二级号常见 3 位（14.020）；xx.00 几乎都是金额
    if m.group(0).count(".") == 1 and m.group(2) == "00":
        return True
    return False


def _ics_context_is_price(text: str, start: int, end: int) -> bool:
    """匹配点附近有书号/定价/元，则不是 ICS。"""
    window = (text or "")[max(0, start - 24) : min(len(text or ""), end + 12)]
    return bool(re.search(r"(?:定价|书号|元|印数|开本|印张)", window))


def _extract_all_ics(text: str) -> list[str]:
    """提取全部 ICS；优先带 ICS 前缀的匹配，多个用列表返回。"""
    def _norm_ics(v: str) -> str:
        v = to_halfwidth_ascii((v or "").strip())
        v = v.replace("—", ".").replace("－", ".").replace("-", ".").replace("．", ".")
        v = re.sub(r"\s+", ".", v)
        v = re.sub(r"\.+", ".", v).strip(".")
        return v

    src = text or ""
    found: list[str] = []
    for m in _ICS_RE.finditer(src):
        if _ics_context_is_price(src, m.start(), m.end()):
            continue
        found.append(_norm_ics_value(m.group(1), m.group(2), m.group(3)))
    found = [
        x for x in _uniq_keep_order(found)
        if x and not _looks_like_date_ics(x) and not _looks_like_price_ics(x)
    ]
    if found:
        return _dedupe_ics_list(found)

    # 弱匹配：仅在文首扫无 ICS 标签的数字，避免全文「定价 14.00元」
    head = src[:1200]
    head = re.sub(r"解析：\d{4}-\d{2}-\d{2}T?\S*", " ", head)
    head = re.sub(r"\d{4}-\d{2}-\d{2}", " ", head)
    # 文首若已是版权页/定价页，不要做弱匹配
    if re.search(r"(?:定价|书号|中国标准出版社出版|印数)", head):
        return []
    weak: list[str] = []
    for m in _ICS_NUM_ONLY_RE.finditer(head):
        if _ics_context_is_price(head, m.start(), m.end()):
            continue
        cand = _norm_ics(m.group(1))
        if cand and not _looks_like_date_ics(cand) and not _looks_like_price_ics(cand):
            weak.append(cand)
    weak = _uniq_keep_order(weak)
    return _dedupe_ics_list(weak)


def _extract_ccs_after_ics(text: str) -> str:
    """ICS 下方无「CCS/分类号」标签的行也当作 CCS（可夹水印噪声）。

    例：
      ICS 97.200.20
      .gov.cn
      Y 58
    """
    lines = (text or "").splitlines()
    for i, raw in enumerate(lines):
        line = to_halfwidth_ascii((raw or "").strip())
        if not re.match(r"^ICS\b", line, re.I):
            continue
        # 同行尾部：ICS 97.200.20 Y 58
        m_tail = re.search(
            r"(?:ICS\s*\d{2}(?:[.\-．—\s]+\d{2,3})+)\s+([A-Z])\s*(\d{1,3})\s*$",
            line,
            re.I,
        )
        if m_tail:
            return _norm_ccs(m_tail.group(1), m_tail.group(2))
        for j in range(i + 1, min(i + 10, len(lines))):
            t = to_halfwidth_ascii((lines[j] or "").strip())
            if not t:
                continue
            # 下一处 ICS：结束本段，外层继续找
            if re.match(r"^ICS\b", t, re.I):
                break
            if _CCS_SKIP_LINE_RE.match(t) or _OCR_NOISE_RE.fullmatch(t):
                continue
            if _OCR_NOISE_RE.search(t) and not _CCS_PAIR_RE.match(t):
                continue
            m = _CCS_PAIR_RE.match(t)
            if m:
                return _norm_ccs(m.group(1), m.group(2))
            # 跳过 markdown/页眉元信息，继续向下找无标签分类号
            if t.startswith("#") or t.startswith(">"):
                continue
            if re.match(r"^(备案号|代替)\b", t):
                break
            # 碰到封面实质正文（汉字标题等）则换下一段 ICS
            if re.search(r"[\u4e00-\u9fff]", t):
                break
        # 本段未取到则继续找后续 ICS（页眉 ICS 常无紧邻分类号）
    return ""


def _extract_ccs(text: str) -> str:
    """提取所有不同的 CCS 分类号，用「；」分隔。"""
    src = text or ""
    found: list[str] = []
    seen: set[str] = set()

    def _add(letter: str, num: str) -> None:
        v = _norm_ccs(letter, num)
        if v and v not in seen:
            seen.add(v)
            found.append(v)

    for m in _CCS_FENLEI_RE.finditer(src):
        _add(m.group(1), m.group(2))
    for pat in (_CCS_RE, _CCS_COMPACT_RE, _CCS_BARE_RE):
        for m in pat.finditer(src):
            _add(m.group(1), m.group(2))
    if not found:
        after = _extract_ccs_after_ics(src)
        if after:
            found.append(after)
    return "；".join(found)


def _clean_org_name(name: str) -> str:
    """清洗单个起草单位名：去掉嵌在汉字中间的 OCR 水印/域名碎片。"""
    t = (name or "").strip()
    if not t:
        return ""
    # 去掉分段内残留标签
    t = re.sub(
        rf"(?:{_DOC_REF})?(?:主要|负责|参加)?起草(?:的)?单位(?:有)?\s*[：:]*\s*",
        "",
        t,
    )
    t = re.sub(r"(?:负责|参加)起草\s*", "", t)
    # 句号后若跟拉丁噪声，截断（…有限公司。yov.cn）
    t = re.split(r"[。；;](?=[A-Za-z.])", t, maxsplit=1)[0]
    # 多次剥离嵌入噪声
    for _ in range(4):
        nxt = _EMBEDDED_OCR_NOISE_RE.sub("", t)
        nxt = _OCR_NOISE_RE.sub("", nxt)
        # 夹在汉字中间的残留拉丁/数字点串
        nxt = re.sub(
            r"(?<=[\u4e00-\u9fff])[A-Za-z0-9._/\-]{1,24}(?=[\u4e00-\u9fff])",
            "",
            nxt,
        )
        # 尾部/首部拉丁残片
        nxt = re.sub(r"(?<=[\u4e00-\u9fff])[A-Za-z0-9._/\-]+$", "", nxt)
        nxt = re.sub(r"^[A-Za-z0-9._/\-]+(?=[\u4e00-\u9fff])", "", nxt)
        if nxt == t:
            break
        t = nxt
    # 前缀噪文：「心∴..1北京管乐器厂」→ 从常见地名/机构起截取
    t = re.sub(r"^[^\u4e00-\u9fff]+", "", t)
    t = re.sub(r"^[\u4e00-\u9fff]{0,2}[∴⋯·•．.\dⅠ-ⅹ]+", "", t)
    # OCR 截断常见：真心→心
    t = re.sub(r"^心(?=罐头)", "", t)
    m_geo = re.search(
        r"(?:"
        r"北京|天津|上海|重庆|河北|河南|山东|山西|江苏|浙江|安徽|福建|江西|"
        r"湖北|湖南|广东|广西|海南|四川|贵州|云南|陕西|甘肃|青海|辽宁|吉林|"
        r"黑龙江|内蒙古|宁夏|新疆|西藏|深圳|广州|杭州|宁波|厦门|青岛|大连|"
        r"沈阳|哈尔滨|西安|成都|武汉|苏州|常州|义乌|烟台|威海|佛山|中山|"
        r"东莞|珠海|全国|中国|国家"
        r").{1,40}(?:有限公司|股份公司|集团|研究所|研究院|协会|学会|中心|总站|厂)$",
        t,
    )
    if m_geo and m_geo.start() > 0:
        prefix = t[: m_geo.start()]
        if "（" not in prefix and "(" not in prefix:
            t = m_geo.group(0)
    t = normalize_catalog_text(t)
    # 去掉残留特殊符号
    t = re.sub(r"[∴⋯·•]+", "", t)
    t = t.strip("。；;．，,.·•:_-—–")
    # OCR 常见：出入境 → 出人境
    t = t.replace("出人境", "出入境")
    # 正常单位尾缀之后若还粘着残句，截断
    t = re.sub(
        r"(有限公司|股份公司|集团公司|集团|研究总院|研究院|研究所|协会|学会|"
        r"大学|学院|中心|总站|检验院|检测院|委员会|检验检疫局|厂)"
        r"[。．.;；].*$",
        r"\1",
        t,
    )
    # 「烟台欣和味达美食品有限公司」：左侧无单位特征时丢掉残片前缀
    # 勿拆「中华人民共和国…」
    if "中华人民共和国" not in t and "共和国" not in t:
        m = re.match(r"^([\u4e00-\u9fff]{2,8})[和及](.+)$", t)
        if m and (not _ORG_HINT_RE.search(m.group(1))) and _ORG_HINT_RE.search(m.group(2)):
            if not re.search(r"万和|联合|和谐", t):
                t = m.group(2)
    return t


def _split_glued_orgs(name: str) -> list[str]:
    """拆开粘连单位：天津津宝…有限公司北京管乐器厂。

    仅当尾缀后紧跟新的单位名时才拆；避免把「…集团有限公司」拆断。
    """
    if not name:
        return []
    suffixes = (
        "有限公司", "股份公司", "集团公司", "研究所", "研究院",
        "协会", "学会", "中心", "总站", "厂",
    )
    parts: list[str] = []
    i = 0
    n = len(name)
    while i < n:
        cut = -1
        for suf in suffixes:
            j = name.find(suf, i)
            if j < 0:
                continue
            end = j + len(suf)
            rest = name[end:]
            if rest and re.match(r"[\u4e00-\u9fff]{2,}", rest) and not rest.startswith(("有限", "股份")):
                if cut < 0 or end < cut:
                    cut = end
        if cut > i:
            parts.append(name[i:cut])
            i = cut
        else:
            parts.append(name[i:])
            break
    parts = [p.strip() for p in parts if p.strip()]
    return parts if len(parts) > 1 else [name]


def _is_valid_org_name(name: str) -> bool:
    """每个分段须像规范单位名（含公司/院/协会等），拒绝残片与噪文。"""
    if not name or len(name) < 4:
        return False
    cjk = len(re.findall(r"[\u4e00-\u9fff]", name))
    if cjk < 4:
        return False
    latin = len(re.findall(r"[A-Za-z]", name))
    if latin > 2:
        return False
    if re.search(r"(?:gov|miit|yov|\.cn|www|http|std\.|caea|click|XXXX)", name, re.I):
        return False
    if re.fullmatch(r"[\dIVXⅢⅱA-Za-z0-9\-_./]+", name, re.I):
        return False
    if not _ORG_HINT_RE.search(name):
        return False
    # 正文/人名/标签残留
    if re.search(
        r"(?:本标准|代替标准|自实施|历次版本|起草人|发布情况|代替原|"
        r"参加起草|负责起草|起草单位|负责组织起草|提出|归口)",
        name,
    ):
        return False
    if name in ("中国节能协会", "中国农村能源行业协会", "和农业部农业生态与资源保护总站"):
        return False
    if name.startswith(("和农业部", "负责组织起草")):
        return False
    # 「中华人民共和国××检验检疫局」保留；仅拦过短的「中国××」噪段
    if (
        re.search(r"^[（(]?中国[）)]", name)
        and not name.startswith("中华人民共和国")
        and "艾欧史密斯" not in name
        and "热水器" not in name
    ):
        return False
    if name.endswith(")热水器有限公司") and not re.match(r"^[\u4e00-\u9fff]{4,}", name):
        return False
    if re.fullmatch(r"浙能热源设备有限公司", name):
        return False
    if name in ("浙科技有限公司", "江正理生能科技有限公司"):
        return False
    # 去掉尾缀后主体过短 → 「有公公司」；「旺旺集团」主体2字应保留
    stem = _ORG_HINT_RE.sub("", name)
    stem = re.sub(r"[\(（][^\)）]{0,20}[\)）]", "", stem)
    stem_cjk = len(re.findall(r"[\u4e00-\u9fff]", stem))
    if stem_cjk < 2:
        return False
    # 明显 OCR 烂名 / 过短壳公司 / 缺地名的残片
    if re.search(r"(?:有公公司|公公司|心EM|XXXX|∴)", name):
        return False
    if re.fullmatch(r"[\u4e00-\u9fff]{1,2}(?:有限)?公司", name):
        return False
    if re.fullmatch(r"(?:罐头食品|食品|制品)有限公司", name):
        return False
    return True


def normalize_drafter(raw: str, *, org_only: bool = False) -> str:
    """规范起草单位：仅 A、B、C、D（顿号分隔；每项为干净单位名；名称内无空格）。

    org_only 保留兼容；默认也会按单位特征过滤，避免人名/噪文进表。
    """
    if not raw:
        return ""
    s = str(raw).replace("\u3000", " ")
    s = _OCR_NOISE_RE.sub(" ", s)
    # 去掉误带入的标签前缀（含「主要起草单位」）
    s = re.sub(
        rf"^(?:{_DOC_REF})?(?:主要|负责|参加)?起草(?:的)?单位(?:有)?\s*[：:]*\s*",
        "",
        s.strip(),
    )
    # 正文句式：本标准由…负责起草 / …等单位参加起草
    s = re.sub(r"^本标准由", "", s)
    s = re.sub(rf"[：:]?\s*(?:主要|负责|参加)?起草(?:的)?单位(?:有)?\s*[：:]\s*", "、", s)
    s = re.sub(r"等单位参加起草.*$", "", s)
    s = re.sub(r"(?:负责|参加)起草", "、", s)
    # 去掉开头的冒号、破折号等非单位前缀（如 ":A、B" / "：A、B"）
    s = re.sub(r"^[\s:：\-—–_·•]+", "", s)
    # 若仍混入起草人/正文，硬截断
    m_stop = _DRAFTER_VALUE_STOP_RE.search(s)
    if m_stop:
        s = s[: m_stop.start()]
    # 统一分隔符
    s = s.replace("，", "、").replace(",", "、").replace("：", "、").replace(":", "、")
    # 去掉末尾句读
    s = s.strip().strip("。；;．.")
    parts = []
    seen = set()
    for part in s.split("、"):
        name = part.strip()
        name = re.sub(r"^[\s:：\-—–_·•]+", "", name)
        # 先拆粘连，再逐段清洗
        for piece in _split_glued_orgs(name) or [name]:
            cleaned = _clean_org_name(piece)
            if re.search(r"[\u4e00-\u9fff]", cleaned):
                cleaned = cleaned.replace("(", "（").replace(")", "）")
            if cleaned == "广东聚腾环保设备有限公司":
                cleaned = "广东豪腾环保设备有限公司"
            if not _is_valid_org_name(cleaned):
                continue
            if cleaned in seen:
                continue
            seen.add(cleaned)
            parts.append(cleaned)
    # 起草单位列表过长通常是截断失败；保底截到合理长度
    out = "、".join(parts)
    if len(out) > 800:
        keep = []
        total = 0
        for p in parts:
            add = len(p) + (1 if keep else 0)
            if total + add > 600:
                break
            keep.append(p)
            total += add
        out = "、".join(keep)
    return out


def _union_drafter_names(*raw_chunks: str) -> str:
    """合并多段 OCR 碎片中的单位名（去重保序）。"""
    seen: set[str] = set()
    merged: list[str] = []
    for raw in raw_chunks:
        if not raw:
            continue
        chunk = re.sub(
            rf"{_DRAFTER_MAIN_LABEL}\s*[：:]*\s*",
            "",
            str(raw),
        )
        m_stop = _DRAFTER_VALUE_STOP_RE.search(chunk)
        if m_stop:
            chunk = chunk[: m_stop.start()]
        norm = normalize_drafter(chunk, org_only=True)
        for name in norm.split("、"):
            if name and name not in seen:
                seen.add(name)
                merged.append(name)
    return "、".join(merged)


def _extract_labeled_drafter_region(blob: str) -> str:
    """有「起草单位」标签时，合并标签段与「组织起草」后残段中的全部单位。"""
    if not blob or not _DRAFTER_LABEL_INNER_RE.search(blob):
        return ""
    chunks: list[str] = []
    for m in re.finditer(
        rf"{_DRAFTER_MAIN_LABEL}[：:]([\s\S]*?)"
        r"(?=本(?:文件|部分|标准)(?:主要)?起草人)",
        blob,
    ):
        chunks.append(m.group(1))
    for m in _DRAFTER_RE.finditer(blob):
        chunks.append(m.group(1))
    m_join = _DRAFTER_JOIN_RE.search(blob)
    if m_join:
        chunks.append(m_join.group(1))
    for m in re.finditer(
        r"组织(?:负责)?起草[。．.\s]*([\s\S]*?)"
        r"(?=本(?:文件|部分|标准)(?:主要)?起草人)",
        blob,
    ):
        orphan = m.group(1).strip()
        if len(re.findall(r"(?:有限公司|股份公司|工业园)", orphan)) >= 2:
            chunks.append(orphan)
    # OCR 折行残片：以「公司、」开头的续行
    for m in re.finditer(
        r"(?:^|\n)(公司[、，][\s\S]{0,1200}?)(?=\n本标准|\n##|\Z)",
        blob,
    ):
        frag = m.group(1)
        if "有限公司" in frag or "工业园" in frag:
            chunks.append(frag)
    if _DRAFTER_LABEL_INNER_RE.search(blob):
        for ln in blob.splitlines():
            t = ln.strip().strip("，,")
            if not t:
                continue
            if any(x in t for x in ("提出", "归口", "起草人", "组织起草", "按照GB", "代替")):
                continue
            if "有限公司" in t or "工业园" in t:
                if "、" in t or t.count("有限公司") >= 2 or t.startswith("公司"):
                    chunks.append(t)
    out = _union_drafter_names(*chunks)
    if "能热源设备有限公司" in out and re.search(r"广州德", blob):
        out = out.replace("能热源设备有限公司", "广州德能热源设备有限公司")
    return out


def _preface_blob(text: str) -> str:
    m = re.search(r"#{1,6}\s*前言\s*\n([\s\S]{0,6000})", text or "")
    if m:
        return m.group(0)
    return (text or "")[:12000]


def _suspicious_drafter_names(drafter: str) -> list[str]:
    bad: list[str] = []
    for name in (drafter or "").split("、"):
        n = name.strip()
        if not n:
            continue
        if re.match(r"^(能热源|江正理|浙科技)设备有限公司$", n):
            bad.append(n)
        if re.fullmatch(r"电气有限公司", n):
            bad.append(n)
        if re.search(r"^\([\u4e00-\u9fff]+\)热水器有限公司$", n):
            bad.append(n)
    return bad


def _preface_drafter_region(pref: str) -> str:
    """前言中起草单位相关片段（标签至起草人之间）。"""
    m_start = re.search(
        rf"{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL}|组织(?:负责)?起草",
        pref,
    )
    m_end = re.search(r"本(?:文件|部分|标准)(?:主要)?起草人", pref)
    if not m_start:
        return pref
    start = m_start.start()
    end = m_end.start() if m_end and m_end.start() > start else len(pref)
    return pref[start:end]


def _count_unique_orgs_in_text(blob: str) -> int:
    names: set[str] = set()
    for m in re.finditer(
        r"([\u4e00-\u9fff（）()·]{2,48}?"
        r"(?:有限公司|股份公司|工业园|研究院|研究所|中心|厂))",
        blob or "",
    ):
        names.add(m.group(1).strip())
    return len(names)


def assess_catalog_review(doc_dir: Path, data: dict) -> tuple[str, str, str]:
    """判断整行是否建议人工复核。返回 (need_review, review_note, missing_fields)。"""
    missing = missing_catalog_fields(data)
    missing_text = format_missing_fields(missing)
    notes: list[str] = []
    if missing:
        notes.append(f"缺失：{missing_text}")
    _, drafter_note = assess_drafter_review(_catalog_corpus_text(doc_dir), data.get("drafter", ""))
    if drafter_note and "起草单位缺失" not in drafter_note:
        notes.append(drafter_note)
    elif drafter_note and "drafter" not in missing:
        notes.append(drafter_note)
    need_review = "是" if missing or notes else ""
    return need_review, "；".join(dict.fromkeys(notes)), missing_text


def assess_drafter_review(text: str, drafter: str) -> tuple[str, str]:
    """判断起草单位是否建议人工复核。返回 (need_review, review_note)。"""
    d = (drafter or "").strip()
    if not d:
        return "是", "起草单位缺失"
    pref = _preface_blob(text)
    reasons: list[str] = []
    has_label = bool(
        re.search(rf"{_DRAFTER_MAIN_LABEL}", pref)
        or re.search(rf"{_DRAFTER_JOIN_LABEL}", pref)
    )
    has_org_draft = bool(re.search(r"组织(?:负责)?起草", pref))
    if not has_label:
        reasons.append("未识别「起草单位」标签")
    if has_org_draft and not has_label:
        reasons.append("仅识别到组织起草后残段")
    elif has_org_draft and has_label and _DRAFTER_ORPHAN_LIST_RE.search(pref):
        reasons.append("名单由多段OCR拼接")
    for m in re.finditer(
        r"本(?:文件|部分|标准)(?:主要|负责)?起草(?:的)?单位(?:有)?[：:]([^\n]{0,160})",
        pref,
    ):
        chunk = m.group(1)
        if not re.search(r"(?:有限公司|股份公司|工业园|集团)", chunk):
            reasons.append("起草单位行疑似折行截断")
            break
    if _suspicious_drafter_names(d):
        reasons.append("含疑似截断单位名")
    region = _preface_drafter_region(pref)
    ocr_orgs = _count_unique_orgs_in_text(region)
    row_orgs = len(d.split("、"))
    if (
        ocr_orgs >= 3
        and row_orgs >= 1
        and ocr_orgs > row_orgs + 2
        and not has_label
    ):
        reasons.append("OCR识别单位数明显多于入库数")
    note = "；".join(dict.fromkeys(reasons))
    if note:
        return "是", note
    return "", ""


def _catalog_corpus_text(doc_dir: Path) -> str:
    parts: list[str] = []
    md = doc_dir / "ocr_text.md"
    inter = doc_dir / "intermediate.json"
    if md.exists():
        parts.append(md.read_text(encoding="utf-8", errors="replace"))
    if inter.exists():
        try:
            data = json.loads(inter.read_text(encoding="utf-8"))
            parts.append(data.get("full_text") or "")
            for s in data.get("sections") or []:
                title = s.get("title") or ""
                if "前言" in title or s.get("id") == "cover":
                    parts.append(s.get("text") or "")
        except (json.JSONDecodeError, OSError):
            pass
    return "\n".join(parts)


def _extract_drafter_orphan_list(blob: str) -> str:
    """「本标准起草单位：」标签被 OCR 吃掉、仅余其后单位名单时启用。

    仅匹配「…负责组织起草。」与「主要起草人」之间的长单位列表；
    不含「本标准由…负责起草，…参加起草」句式。
    """
    if not blob or _DRAFTER_LABEL_INNER_RE.search(blob):
        return ""
    m = _DRAFTER_ORPHAN_LIST_RE.search(blob)
    if not m:
        return ""
    raw = m.group(1).strip()
    # 「本标准由 A、B 负责起草，C 参加起草」——不是标签丢失场景
    if re.search(r"(?:负责|参加)起草", raw) and not re.search(
        r"(?:有限公司|股份公司|集团|研究院|研究所|中心|厂)", raw
    ):
        return ""
    if re.match(r"^[，,、\s]*(?:[^、，,]{0,30}(?:负责|参加)起草)", raw):
        return ""
    out = normalize_drafter(raw, org_only=True)
    parts = [p for p in out.split("、") if p]
    org_n = sum(1 for p in parts if _ORG_HINT_RE.search(p))
    if org_n >= 2 or (org_n >= 1 and len(parts) >= 2):
        return out
    return ""


def _extract_drafter(text: str) -> str:
    """只抽「本标准起草单位」等明确标签后的单位名单，不吞后续正文。

    标签行 OCR 丢失时，可采信「负责组织起草」与「主要起草人」之间的单位名单。
    """
    src = text or ""
    # 优先在「前言」附近找，降低全文误匹配风险
    pref = ""
    m_pref = re.search(r"#{1,6}\s*前言\s*\n([\s\S]{0,4000})", src)
    if m_pref:
        pref = m_pref.group(0)

    def _from_match(raw: str) -> str:
        m_stop = _DRAFTER_VALUE_STOP_RE.search(raw)
        if m_stop:
            raw = raw[: m_stop.start()]
        raw = re.split(r"。\s*本(?:文件|部分|标准)", raw, maxsplit=1)[0]
        # OCR 折行后重复出现「本标准起草单位：」
        raw = re.sub(
            rf"{_DRAFTER_MAIN_LABEL}\s*[：:]*\s*",
            "",
            raw,
        )
        return normalize_drafter(raw)

    for blob in (pref, src[:12000], src):
        if not blob:
            continue
        labeled = _extract_labeled_drafter_region(blob)
        if labeled:
            parts = labeled.split("、")
            if len(parts) >= 2:
                return labeled
        parts = []
        for m in _DRAFTER_RE.finditer(blob):
            main = _from_match(m.group(1))
            if main:
                parts.append(main)
        m2 = _DRAFTER_JOIN_RE.search(blob)
        if m2:
            join = _from_match(m2.group(1))
            if join:
                parts.append(join)
        if parts:
            seen = set()
            merged = []
            for block in sorted(parts, key=len, reverse=True):
                for name in block.split("、"):
                    if name and name not in seen:
                        seen.add(name)
                        merged.append(name)
            if merged:
                return "、".join(merged)
    for blob in (pref, src[:12000], src):
        if not blob:
            continue
        orphan = _extract_drafter_orphan_list(blob)
        if orphan:
            return orphan
    return ""


def _from_ocr_md(md_path: Path) -> dict:
    text = md_path.read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # 目录名/_F_ 优先：封面「点击此处…」「本稿完成日期」极常见，不能当中文名
    title = _title_from_name(md_path.parent.name)
    std_code = ""
    if lines:
        # 首行常见：# QX/T812-2026  或带中文的文件名标题
        m = re.match(r"^#\s*(.+)$", lines[0])
        if m:
            head = m.group(1).strip()
            if not title or _is_bad_title(title, min_cjk=2):
                title = _title_from_name(head) or _clean_title(head)
            # std_code 仍取标准号片段
            m_code = _STD_NO_RE.search(head)
            if m_code:
                std_code = re.sub(r"\s+", "", m_code.group(0))
            elif not re.search(r"[\u4e00-\u9fff]", head):
                std_code = _norm_space(head).replace(" ", "")

        # **加粗标题**（排除模板句）；仅当仍无可靠中文名时才用
        if not title or _is_bad_title(title, min_cjk=2):
            for ln in lines[1:12]:
                if ln.startswith("**") and ln.endswith("**"):
                    cand = _clean_title(ln.strip("*"))
                    if cand and not _is_bad_title(cand):
                        title = cand
                        break

    if not std_code:
        # 仅在封面/文首找标准号，避免「规范性引用文件」里的 GB/T 误当本标准号
        head_blob = "\n".join(lines[:80])
        cover_blob = ""
        in_cover = False
        for ln in lines:
            if ln.startswith("##") and "封面" in ln:
                in_cover = True
                continue
            if in_cover and ln.startswith("##"):
                break
            if in_cover:
                cover_blob += ln + "\n"
        name_code = _std_code_from_name(md_path.parent.name)
        name_key = _std_code_key(name_code)
        for blob in (head_blob, cover_blob):
            if not blob:
                continue
            for m in _STD_NO_RE.finditer(blob):
                cand = normalize_std_code(re.sub(r"\s+", "", m.group(0)))
                if name_key and _std_code_key(cand) == name_key:
                    std_code = cand
                    break
                if not name_key and not std_code:
                    std_code = cand
            if std_code:
                break

    # 来源行 / 文件名兜底
    if not title or _is_bad_title(title):
        title = _title_from_name(md_path.parent.name)
    if not title or _is_bad_title(title):
        for ln in lines[:20]:
            if ln.startswith(">") and "来源：" in ln:
                m = re.search(r"来源：(.+?\.pdf)", ln, re.I)
                if m:
                    title = _title_from_name(Path(m.group(1)).name)
                    break

    # 封面区选最优中文名
    if not title or _is_bad_title(title):
        cover_lines: list[str] = []
        in_cover = False
        for ln in lines:
            if ln.startswith("##") and "封面" in ln:
                in_cover = True
                continue
            if in_cover and ln.startswith("##"):
                break
            if in_cover:
                cover_lines.append(ln)
            if ln.startswith("---") and in_cover and cover_lines:
                break
        title = _pick_cover_title(cover_lines) or _pick_cover_title(lines[:60])

    ics_list = _extract_all_ics(text)
    ccs = _extract_ccs(text)
    drafter = _extract_drafter(text)

    return {
        "std_code": std_code,
        "std_chinesename": "" if _is_bad_title(title) else title,
        "ccs": ccs,
        "ics": "；".join(ics_list),  # 多个 ICS 全部保留
        "drafter": drafter,
    }


def _from_intermediate(inter_path: Path) -> dict:
    """用 intermediate.json 补全（优先 meta，ICS 仍从全文收集全部）。"""
    data = json.loads(inter_path.read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    full = data.get("full_text") or ""
    cover_bits = []
    for s in data.get("sections") or []:
        if s.get("id") == "cover" or s.get("title") == "封面":
            cover_bits.append(s.get("text") or "")
        if "前言" in re.sub(r"[\s\u3000]+", "", s.get("title") or ""):
            cover_bits.append(s.get("text") or "")
    blob = "\n".join(cover_bits + [full, json.dumps(meta, ensure_ascii=False)])

    ics_list = _extract_all_ics(blob)
    meta_ics = (meta.get("ics") or "").replace("ICS", "").strip()
    if meta_ics:
        for part in re.split(r"[;；,，\s]+", meta_ics):
            m = re.match(r"(\d{2}\.\d{2,3}(?:\.\d{1,3})?)", part.strip())
            if m and m.group(1) not in ics_list:
                ics_list.append(m.group(1))
        ics_list = _dedupe_ics_list(_uniq_keep_order(ics_list))

    ccs = _extract_ccs(blob) or (meta.get("ccs") or "")
    if ccs and not _is_valid_ccs(ccs):
        ccs = _extract_ccs(blob) or ""

    drafter = _extract_drafter(blob)
    meta_title = _clean_title(meta.get("title") or "")
    return {
        "std_code": (meta.get("standard_number") or "").strip(),
        "std_chinesename": meta_title,
        "ccs": ccs,
        "ics": "；".join(ics_list),
        "drafter": drafter,
    }


def extract_one(doc_dir: Path) -> dict:
    md = doc_dir / "ocr_text.md"
    inter = doc_dir / "intermediate.json"
    row = {
        "std_code": "",
        "std_chinesename": "",
        "ccs": "",
        "ics": "",
        "drafter": "",
    }
    if md.exists():
        row.update({k: v for k, v in _from_ocr_md(md).items() if v})
    if inter.exists():
        extra = _from_intermediate(inter)
        for k, v in extra.items():
            if k == "std_chinesename":
                v = _clean_title(v)
                # 坏标题不覆盖；好标题可覆盖坏的
                if not v:
                    continue
                if _is_bad_title(row.get(k) or ""):
                    row[k] = v
                    continue
                if v and not row.get(k):
                    row[k] = v
                continue
            if v and not row.get(k):
                row[k] = v
            # ics：合并两边全部
            if k == "ics" and v:
                a = [x for x in re.split(r"[;；]", row.get("ics") or "") if x]
                b = [x for x in re.split(r"[;；]", v) if x]
                row["ics"] = "；".join(_dedupe_ics_list(_uniq_keep_order(a + b)))
            # ccs：正文抽到的有效值优先于 meta 里的纯数字残片
            if k == "ccs" and v:
                cur = row.get("ccs") or ""
                if _is_valid_ccs(v) and (not cur or not _is_valid_ccs(cur)):
                    row["ccs"] = v
                elif _is_valid_ccs(cur):
                    pass
                elif not row.get("ccs"):
                    row["ccs"] = v

    # 有文件名 _F_ 中文名时一律采用，禁止封面模板句进表
    name_title = _title_from_name(doc_dir.name)
    if name_title and not _is_bad_title(name_title, min_cjk=1):
        row["std_chinesename"] = name_title
    else:
        row["std_chinesename"] = _prefer_filename_title(
            row.get("std_chinesename") or "", name_title or ""
        )

    # 标准号：去尾部 - / 残缺年；文件名有完整年则补上
    name_code = _std_code_from_name(doc_dir.name)
    row["std_code"] = _prefer_std_code(row.get("std_code") or "", name_code)

    # 统一字符规范：汉字全角保留；英文/数字/括号/连字符半角；名称内无空格
    row["std_code"] = normalize_std_code(row.get("std_code", ""))
    row["std_chinesename"] = normalize_catalog_text(
        _clean_title(row.get("std_chinesename", "")) or row.get("std_chinesename", "")
    )
    if _is_bad_title(row.get("std_chinesename") or ""):
        row["std_chinesename"] = normalize_catalog_text(_title_from_name(doc_dir.name))
    row["ccs"] = _finalize_ccs(row.get("ccs", ""))
    if row["ccs"] and not _is_valid_ccs(row["ccs"]):
        row["ccs"] = ""
    row["ics"] = _finalize_ics(to_halfwidth_ascii(_norm_space(row.get("ics", "")).replace(" ", "")))
    row["drafter"] = normalize_drafter(row.get("drafter", ""))
    need_review, review_note, missing_text = assess_catalog_review(doc_dir, row)
    row["missing_fields"] = missing_text
    row["need_review"] = need_review
    row["review_note"] = review_note
    return row


def discover_docs(output_dir: Path, doc_id: str | None = None) -> list[Path]:
    if doc_id:
        p = output_dir / doc_id
        return [p] if (p / "ocr_text.md").exists() or (p / "intermediate.json").exists() else []
    dirs = []
    for child in sorted(output_dir.iterdir()):
        if not child.is_dir():
            continue
        if child.name.startswith("_"):
            continue
        if (child / "ocr_text.md").exists() or (child / "intermediate.json").exists():
            dirs.append(child)
    return dirs


def write_xlsx(rows: list[dict], out_path: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "标准入库"
    ws.append([COLUMN_HEADERS.get(c, c) for c in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([row.get(c, "") for c in COLUMNS])
    from openpyxl.utils import get_column_letter
    widths = {
        "id": 12, "std_code": 18, "std_chinesename": 36, "ccs": 12, "ics": 24,
        "drafter": 48, "missing_fields": 24, "need_review": 12, "review_note": 36,
        "create_time": 20,
    }
    for i, col in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(col, 16)
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path


def main():
    ap = argparse.ArgumentParser(description="导出标准入库 Excel")
    ap.add_argument("--output-dir", default=str(ROOT / "output"), help="output 根目录")
    ap.add_argument("--output", default=str(ROOT / "output" / "标准入库清单.xlsx"),
                    help="Excel 输出路径")
    ap.add_argument("--doc-id", default="", help="只导出指定 doc_id")
    ap.add_argument("--id-mode", choices=["seq", "uuid"], default="seq",
                    help="id 生成方式：seq=自增(默认) / uuid")
    args = ap.parse_args()

    output_dir = Path(args.output_dir)
    docs = discover_docs(output_dir, args.doc_id or None)
    if not docs:
        print("[error] 未找到可导出的文档目录（需含 ocr_text.md 或 intermediate.json）")
        return 1

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for i, doc_dir in enumerate(docs, 1):
        data = extract_one(doc_dir)
        row = {
            "id": str(uuid.uuid4()) if args.id_mode == "uuid" else i,
            "std_code": data.get("std_code", ""),
            "std_chinesename": data.get("std_chinesename", ""),
            "ccs": data.get("ccs", ""),
            "ics": data.get("ics", ""),
            "drafter": data.get("drafter", ""),
            "missing_fields": data.get("missing_fields", ""),
            "need_review": data.get("need_review", ""),
            "review_note": data.get("review_note", ""),
            "create_time": now,
        }
        rows.append(row)
        print(f"[ok] {doc_dir.name}: {row['std_code']} | ICS={row['ics']} | CCS={row['ccs']}")

    out = write_xlsx(rows, Path(args.output))
    print(f"[ok] 已写入 {len(rows)} 条 -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
