# -*- coding: utf-8 -*-
"""从 output/<doc_id>/ocr_text.md（及 intermediate.json）导出标准入库 Excel。

字段顺序（与入库表一致）：
  id, std_code, std_chinesename, ccs, ics, publish_date, implement_date,
  drafter, need_review, review_note, create_time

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

# 企标常无 CCS/ICS/起草单位：入库仅强卡标准号 + 中文名称
REQUIRED_CATALOG_FIELDS_QIBIAO = (
    "std_code",
    "std_chinesename",
)


def _is_qibiao_catalog_row(data: dict) -> bool:
    code = str(data.get("std_code") or "").strip()
    if re.match(r"^Q[\s_/(\d]", code, re.I) or code.upper().startswith("Q/"):
        return True
    name = str(data.get("std_chinesename") or "")
    return "企业标准" in name


def missing_catalog_fields(data: dict) -> list[str]:
    """返回缺失的入库字段键名。"""
    fields = (
        REQUIRED_CATALOG_FIELDS_QIBIAO
        if _is_qibiao_catalog_row(data)
        else REQUIRED_CATALOG_FIELDS
    )
    return [k for k in fields if not str(data.get(k) or "").strip()]


def catalog_deliver_ok(data: dict) -> bool:
    """国标/行标：五字段未全缺即可；企标：标准号+中文名称均需具备。"""
    missing = missing_catalog_fields(data)
    if _is_qibiao_catalog_row(data):
        return len(missing) == 0
    return len(missing) < len(REQUIRED_CATALOG_FIELDS)


FIELD_LABELS = {
    "std_code": "标准号",
    "std_chinesename": "标准中文名称",
    "ccs": "CCS",
    "ics": "ICS",
    "publish_date": "发布日期",
    "implement_date": "实施日期",
    "drafter": "起草单位",
}

COLUMNS = [
    "id",
    "std_code",
    "std_chinesename",
    "ccs",
    "ics",
    "publish_date",
    "implement_date",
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
    "publish_date": "发布日期",
    "implement_date": "实施日期",
    "drafter": "起草单位",
    "missing_fields": "缺失字段",
    "need_review": "需人工复核",
    "review_note": "复核说明",
    "create_time": "创建时间",
}


def format_missing_fields(missing: list[str]) -> str:
    return "、".join(FIELD_LABELS.get(k, k) for k in missing)


_DATE_PUB_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布"
)
_DATE_IMPL_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*实施"
)
# 元信息行常见：发布日期：2005-12-12　实施日期：2006-05-01
_DATE_PUB_LABEL_RE = re.compile(
    r"发布日期\s*[：:]\s*(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)"
)
_DATE_IMPL_LABEL_RE = re.compile(
    r"实施日期\s*[：:]\s*(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)"
)
_DATE_SIMPLE_RE = re.compile(
    r"(\d{4})\s*[-—./年]\s*(\d{1,2})\s*[-—./月]\s*(\d{1,2})\s*日?"
)
# 同行左右两列：2023-11-01 发布 …… 2024-05-01 实施
_DATE_BOTH_LINE_RE = re.compile(
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布"
    r".{0,40}?"
    r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*实施"
)
# 同行标签式：发布日期：…　实施日期：…
_DATE_BOTH_LABEL_LINE_RE = re.compile(
    r"发布日期\s*[：:]\s*(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)"
    r".{0,40}?"
    r"实施日期\s*[：:]\s*(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)"
)


def _norm_catalog_date(s: str) -> str:
    """统一为 YYYY-MM-DD（如 2019-09-29）；非法则返回空。"""
    s = to_halfwidth_ascii((s or "").strip())
    # 全角数字 → 半角（to_halfwidth 已处理常见情况；再清空白）
    s = re.sub(r"\s+", "", s)
    if not s:
        return ""
    m = _DATE_SIMPLE_RE.search(s)
    if not m:
        digits = re.sub(r"\D", "", s)
        if len(digits) == 8 and digits.isdigit():
            y, mo, d = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
        else:
            return ""
    else:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1900 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}-{mo:02d}-{d:02d}"


def _extract_publish_implement_dates(text: str) -> tuple[str, str]:
    """从封面/正文抽取发布日期、实施日期。"""
    pub = impl = ""
    if not text:
        return pub, impl
    src = to_halfwidth_ascii(text)
    # 同行两列优先（日期在前 / 标签在前）
    m_both = _DATE_BOTH_LINE_RE.search(src) or _DATE_BOTH_LABEL_LINE_RE.search(src)
    if m_both:
        pub = _norm_catalog_date(m_both.group(1))
        impl = _norm_catalog_date(m_both.group(2))
    if not pub:
        m = _DATE_PUB_LABEL_RE.search(src) or _DATE_PUB_RE.search(src)
        if m:
            pub = _norm_catalog_date(m.group(1))
    if not impl:
        m = _DATE_IMPL_LABEL_RE.search(src) or _DATE_IMPL_RE.search(src)
        if m:
            impl = _norm_catalog_date(m.group(1))
    # 水印导致「实施」→「实牌/实旅/实…」时：日期+实X
    if not impl:
        m = re.search(
            r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*"
            r"实[\u4e00-\u9fff]{0,2}",
            src,
        )
        if m:
            cand = _norm_catalog_date(m.group(1))
            if cand and cand != pub:
                impl = cand
    # 同行「YYYY-MM-DD 发布 / YYYY-MM-DD 实施」类弱匹配兜底
    if not pub or not impl:
        for line in src.splitlines():
            if len(line) > 160:
                continue
            if (not pub) and "发布" in line:
                dm = (
                    _DATE_PUB_LABEL_RE.search(line)
                    or re.search(
                        r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*发布",
                        line,
                    )
                    or _DATE_SIMPLE_RE.search(line)
                )
                if dm:
                    pub = _norm_catalog_date(dm.group(1) if dm.lastindex else dm.group(0))
            if (not impl) and ("实施" in line or re.search(r"实[\u4e00-\u9fff]", line)):
                dm = (
                    _DATE_IMPL_LABEL_RE.search(line)
                    or re.search(
                        r"(\d{4}\s*[-—./年]\s*\d{1,2}\s*[-—./月]\s*\d{1,2}\s*日?)\s*"
                        r"(?:实施|实[\u4e00-\u9fff]{0,2})",
                        line,
                    )
                )
                if dm:
                    cand = _norm_catalog_date(dm.group(1))
                    if cand and cand != pub:
                        impl = cand
            if pub and impl:
                break
    return pub, impl

# ICS：允许 67.060 / 67-060 / 67_060 / 67 060（封面 OCR 常把点扫成空格/下划线）
_ICS_RE = re.compile(
    r"ICS\s*[：:]?\s*(\d{2})\s*[.\-_．—\s]+\s*(\d{2,3})(?:\s*[.\-_．—]\s*(\d{1,3}))?",
    re.I,
)
# 无 ICS 前缀时的弱匹配；需避开「2026-07-21」日期
_ICS_NUM_ONLY_RE = re.compile(r"(?<!\d)(\d{2}[.\-_．—]\d{2,3}(?:[.\-_．—]\d{1,3})?)(?!\d)")
_CCS_RE = re.compile(r"CCS\s*[：:]?\s*([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)", re.I)
_CCS_COMPACT_RE = re.compile(r"CCS([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)", re.I)
# 轻工/报批稿封面常见写「分类号：X10」或「分类号Y41」（可无冒号/空格）；亦见 L95/99 范围号
_CCS_FENLEI_RE = re.compile(
    r"分类号\s*[：:]?\s*([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)",
    re.I,
)
# 封面常见：ICS 下一行直接写分类号，无 CCS/分类号字样，如 "E 14" / "Y58" / "L95/99"
_CCS_PAIR_RE = re.compile(
    r"^([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)$",
    re.I,
)
# 紧邻匹配（无噪声插入时）；中间可夹水印时走 _extract_ccs_after_ics
_CCS_BARE_RE = re.compile(
    r"ICS\s*\d{2}(?:[.\-_．—\s]+\d{2,3})+\s*[\n\r]+"
    r"([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)(?!\d)",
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
# 工程规范常见：「本规范主编单位」「本规范参编单位」——分别视作主/参加，合并进起草单位
# 亦见裸标签「主编单位：」「参 编 单 位 ：」多行名单（无「本规范」前缀、标签内空格）
# OCR 常丢「本」：标准起草单位；或「第一法起草单位」「起草负责单位」；
# 分隔符 ：:，,；; 可选——兼容「本文件起草单位中华人民共和国乌鲁木齐海关、…」粘连写法
_DOC_REF = r"(?:本)?(?:文件|部分|标准|规范|规程)"
# 起草单位标签专用：勿匹配「原标准起草单位 / 代替标准起草单位」历史叙述
_DOC_REF_DRAFT = (
    r"(?:本(?:文件|部分|标准|规范|规程)|"
    r"(?<!原)(?<!代替)(?:文件|部分|标准|规范|规程))"
)
_DRAFTER_METHOD = r"(?:第[一二三四五六七八九十百\d]+法|方法[一二三四五六七八九十百\d]+)?"
_DRAFTER_SEP = r"[：:，,；;]"
# 有分隔符（允许标签与冒号间空格）；或无分隔符但标签后紧跟汉字/书名号/括号
_DRAFTER_AFTER_LABEL = rf"(?:\s*{_DRAFTER_SEP}\s*|\s*(?=[\u4e00-\u9fff《（(]))"
# 带「本规范」前缀，或工程规范裸「主编单位/参编单位/起草单位」
# 裸「主编单位」勿匹配「以…为主编单位制订」「为主编单位」叙事句
_BARE_MAIN_UNIT = r"(?<![为以及])(?:主编|编制)(?:单位|部门)(?:有)?(?!\s*的)"
_BARE_JOIN_UNIT = (
    r"(?:参编|参加编制|参与编制)单位(?:有)?|"
    r"参加单位(?:有)?"
)
# 裸「起草单位」不得吃进「参加/参与起草单位」：否则参加名单会进主段，
_BARE_DRAFT_UNIT = r"(?<!参加)(?<!参与)起草(?:负责)?(?:的)?单位(?:有)?"
_EXPLICIT_MAIN_DRAFT_UNIT = r"(?:(?:主要|负责|负贵)?起草(?:主要|负责)?|(?:主要|负责|负贵)起草)(?:负责)?(?:的)?单位(?:有)?"
_DRAFTER_MAIN_LABEL = (
    rf"(?:"
    rf"{_DOC_REF_DRAFT}(?:的)?{_DRAFTER_METHOD}(?:的)?"
    rf"(?:"
    rf"{_EXPLICIT_MAIN_DRAFT_UNIT}|{_BARE_DRAFT_UNIT}|"
    rf"(?:主编|编制)(?:单位|部门)(?:有)?"
    rf")"
    rf"|"
    rf"{_EXPLICIT_MAIN_DRAFT_UNIT}|"
    # 独立裸「起草单位」：勿吃「原标准起草单位 / 本标准起草单位」中的尾缀
    # （带前缀的由上一分支 DOC_REF_DRAFT+BARE 匹配）
    rf"(?<![本原]标准)(?<!代替标准){_BARE_DRAFT_UNIT}|"
    rf"{_BARE_MAIN_UNIT}"
    rf")"
)
_DRAFTER_JOIN_LABEL = (
    rf"(?:"
    rf"{_DOC_REF}(?:的)?{_DRAFTER_METHOD}(?:的)?"
    rf"(?:"
    rf"(?:参加|参与)起草(?:的)?单位(?:有)?|"
    rf"(?:参编|参加编制|参与编制)单位(?:有)?|"
    rf"参加单位(?:有)?"
    rf")"
    rf"|"
    rf"(?:参加|参与)起草(?:的)?单位(?:有)?|"
    rf"{_BARE_JOIN_UNIT}"
    rf")"
)
_DRAFTER_ANY_LABEL = rf"(?:{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL})"
_DRAFTER_PERSON_LABEL = (
    rf"(?:(?:{_DOC_REF}{_DRAFTER_METHOD})?(?:主要)?起草人|"
    r"主要编写人员|编写人员)"
)
# 本文件/本部分/本标准/本规范 + 起草单位或主编单位
# 终止于起草人/参编/参加起草/首次发布/章节标题等；不要用「$」吞掉全文
_DRAFTER_RE = re.compile(
    rf"{_DRAFTER_MAIN_LABEL}{_DRAFTER_AFTER_LABEL}(.+?)"
    r"(?="
    rf"{_DRAFTER_PERSON_LABEL}|"
    rf"{_DRAFTER_JOIN_LABEL}|"
    rf"{_DOC_REF}首次发布|"
    r"\n#{1,6}\s|"
    r"\n\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_DRAFTER_JOIN_RE = re.compile(
    rf"{_DRAFTER_JOIN_LABEL}{_DRAFTER_AFTER_LABEL}(.+?)"
    r"(?="
    rf"{_DRAFTER_PERSON_LABEL}|"
    rf"{_DRAFTER_MAIN_LABEL}|"
    rf"{_DRAFTER_JOIN_LABEL}|"
    rf"{_DOC_REF}由|"
    rf"{_DOC_REF}首次发布|"
    r"\n#{1,6}\s|"
    r"\n\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_DRAFTER_VALUE_STOP_RE = re.compile(
    r"(?:"
    rf"{_DRAFTER_PERSON_LABEL}|"
    rf"{_DOC_REF}首次发布|"
    rf"{_DOC_REF}所代替|"
    rf"{_DOC_REF}自实施|"
    r"本标准的历次版本|"
    r"所代替标准的历次|"
    r"历次版本发布|"
    r"请注意本(?:文件|标准|规范)的?[某基]些内容可能涉及专利|"
    r"本(?:文件|标准|规范)的发布机构不承担(?:识别)?专利|"
    r"涉及专利|"
    # 封面/扉页叙事，勿吞进主编名单
    r"批准部门|批准单位|施行日期|附加说明|"
    r"解释单位|解释机构|主持机构|出版[、，]?发行|"
    r"本(?:标准|规范|文件|规程)(?:解释|主持|出版|批准|审查)|"
    # 修订说明/组织制订句，勿当起草单位名单
    r"本次为(?:第)?[一二三四五六七八九十\d]+次修订|"
    r"修订后标准由下列|"
    r"针对原标准|"
    r"组织(?:制订|修订|制定)|"
    # 技术要求正文/引用文献，勿吞进起草单位
    r"暂采用|应经制造|均应经制造|每台净化装置|排放浓度的测定|"
    r"空气和废气监测分析方法|"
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
    rf"{_DOC_REF}{_DRAFTER_METHOD}(?:主要)?起草人|"
    rf"{_DOC_REF}首次发布|"
    r"\n#{1,6}\s|"
    r"\d+(?:\.\d+)*\s*范围|"
    r"$"
    r")",
    re.S,
)
_ORG_HINT_RE = re.compile(
    r"(有限责任公司|有限公司|股份公司|集团|研究总院|研究院|研究所|设计院|大学|学院|中心|"
    r"总站|监测站|检测站|中心站|分院|工厂|厂|医院|委员会|检验院|检测院|监察所|检定所|检验所|推广站|管理局|总院|"
    r"工业园|总队|支队|大队|院士工作站|工作站|"
    # 分支机构：…有限公司通号分公司 / …股份有限公司北京分行
    r"分公司|分行|办事处|营业部|代表处|分社|"
    # 金融行标常见：××银行 / 中国银联（无「公司」尾时也要认作单位）
    r"银行|银联|联盟|"
    # 含 OCR 残字：检验检验局 / 检物检疫局；厅/局 覆盖建设厅、消防局等
    r"检验检疫局|检验检验局|检物检疫局|检疫局|"
    r"出入境检验检疫局|出人境检验检疫局|质量技术监督局|监督局|消防局|海关|"
    # 水利/防汛等：管理司、总指挥部办公室、出版社、物资处/供应站
    r"办公室|指挥部|出版社|物资处|供应站|计量办|"
    # 「实验室」仅作单位尾缀（国家重点实验室）；勿匹配「实验室分析」正文
    r"协会|学会|联合会|商会|工作室|(?:国家)?重点实验室|实验室$|厅|局|司)"
)
# 「…有限公司」后的分支后缀，不可拆成独立单位（可带名单末「等/等单位」）
_BRANCH_TAIL_RE = re.compile(
    r"^[\u4e00-\u9fff（(）)\d]{0,20}(?:分公司|分行|分院|办事处|营业部|代表处|分社)"
    r"(?:等单位|等{1,2})?$"
)
# 「本标准/本方法/本技术规范由 A、B 起草。」及多句式：
# 「本规范由A提出，由B负责起草，由C归口。」— 只取含「起草」的分句。
# 「本标准的液相色谱法由黑龙江…负责起草」— 方法名夹在「标准的…法」与「由」之间。
# 名单段不跨逗号/句号，避免把提出/归口单位吞进起草名单。
# 5536 式：本标准由 A、B 负责起草，C、D 参加/参与起草 — 负责段在前、参加段在后按序合并
_DRAFTER_JOIN_VERB = r"(?:参加|参与)"
_DRAFTER_RESP_JOIN_RE = re.compile(
    rf"本(?:文件|部分|标准|规范|规程)由\s*"
    r"(.+?)"
    r"(?:负责|组织)\s*起草"
    r"\s*[，,；;]\s*"
    r"(.+?)"
    rf"{_DRAFTER_JOIN_VERB}\s*起草",
    re.S,
)
_DRAFTER_BY_CLAUSE_RE = re.compile(
    r"(?:"
    r"本(?:文件|部分|标准|规范|规程|方法|技术规范)"
    r"(?:的[^由\n。．]{0,60}?)?由\s*"
    r"|"
    r"(?:^|[，,；;])由\s*"
    r")"
    r"([^，。．\n]{2,400}?)"
    r"\s*(?:共同\s*)?(?:(负责|参加|参与|组织)\s*起?\s*草|起草)"
    r"(?=[，,。．.\s;；]|$)",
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
# 仅映射「紧凑带 T/Z」前缀（如 QBT→QB/T）。不要把裸两字母前缀（HB/HG/NY…）
# 强行加成 /T——源文件名无 /T 时须保持强制标准写法。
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
}


def _normalize_std_prefix(pre: str) -> str:
    """把 QBT/SJT/NBZ 等紧凑前缀规范成 QB/T、SJ/T、NB/Z。

    规则：
    - 已含 / 的前缀原样保留（HB/T、NB/Z）
    - 紧凑 XXT/XXZ → XX/T、XX/Z
    - 裸两字母前缀（HB、NY、WS…）保持原样，不加 /T
    """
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
    r"除做编辑性|"
    # 出版信息/水印常被 OCR 成 **标题**（如「标准文本由中国水利水电出版社出版发行。」）
    r"标准文本由|"
    r"出版社出版发行|"
    r"出版发行|"
    r"防伪标|"
    r"刮开涂|"
    r"科学、公正|"
    r"凡购买我社|"
    r"缺页、倒页|"
    r"新华书店|"
    r"为您提供最及时|"
    r"电力标准信息|"
    r"麦田学社|"
    r"巴巴客免费|"
    r"中国标网|"
    r"pdfFactory"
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


def _looks_like_std_title(compact: str) -> bool:
    """像标准中文名（含测定/方法等），允许较长、多顿号元素列表。"""
    return bool(
        re.search(
            r"(?:技术|规程|规范|方法|条件|要求|通则|导则|试验|测定|检验|检测|分析|取样|光谱)",
            compact or "",
        )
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

    # 彻底过滤发文/发布机关全称与简称
    AGENCY_KEYWORDS = (
        "国家市场监督管理总局", "国家标准化管理委员会", "中国国家标准化管理委员会",
        "国家质量监督检验检疫总局", "工业和信息化部", "农业农村部", "国家能源局",
        "国家煤矿安全监察局", "住房和城乡建设部", "生态环境部", "卫生健康委员会"
    )
    for agency in AGENCY_KEYWORDS:
        if agency in compact:
            return True

    # 彻底过滤国家/标准封面顶头前缀与套话
    PREFIX_NOISE = (
        "中华人民共和", "中华人民共和国", "中国国家标准", "国家标准", "中华人民共和国国家标准",
        "中华人民共和国行业标准", "行业标准", "中华人民共和国国家职业卫生标准"
    )
    for pfx in PREFIX_NOISE:
        if compact == pfx or compact.startswith(pfx + "标准") or compact.startswith(pfx + "行业"):
            return True
        if compact.startswith(pfx) and len(compact) <= len(pfx) + 4:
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
    # 目录名残片未剥前缀：SL_106-1996_… / 纯编号串
    if re.match(
        r"^[A-Za-z]{1,6}_?\d",
        compact,
    ) and re.search(r"\d{4}_", compact):
        return True
    if re.search(
        r"(?:产品分类按|增加了.+|修改了.+|删除了.+|相比.+版本|本(?:文件|部分|标准)代替|技术性差异|编入正文|垂直单线|条款的页边|单线标识)",
        compact,
    ):
        return True
    looks_title = _looks_like_std_title(compact)
    # 多条仪器校验方法名被粘成一串的目录残片
    if compact.count("检验方法") >= 3 and compact.count("、") >= 3:
        return True
    if compact.count("校验方法") >= 3 and compact.count("、") >= 3:
        return True
    # 元素列表类长名：生铁中硅、铬、锰…的测定… — 不是噪声
    if compact.count("、") >= 3 and len(compact) > 40 and not looks_title:
        return True
    # 章节开篇套话常在 70~90 字，不能只靠长度
    if len(compact) > 60 and re.search(
        r"(?:下列文件|引用文件|适用于本文件|起草单位|主要起草人)", compact
    ):
        return True
    # 普通噪声限制 80 字；真实标准名放宽，避免长测定方法名被截断/丢弃
    if looks_title:
        if len(compact) > 240:
            return True
    elif len(compact) > 80:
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
    """从目录名/文件名抽完整纯正中文标准名。

    自动剥离 (正式版)/(高清版)/(正版)/2022征求意见稿_ 等修饰前缀；
    剥离各类标准号 (GB/T 18690.4-2023, G-B∕T, GBT 1438.2 等) 后提取完整标准中文名。
    保留多段名称（如「地理信息 运动要素模式」）。
    """
    s = (name or "").strip()
    s = re.sub(r"\.pdf$", "", s, flags=re.I)
    # 剥离 (正式版) / (高清版) / 2022征求意见稿_ 等修饰前缀
    s = re.sub(r"^[（(][^）)]+[）)]\s*", "", s)
    s = re.sub(r"^\d{4}\s*征求意见稿[_\s]*", "", s)
    s = re.sub(r"^征求意见稿[_\s]*", "", s)

    # 优先使用统一规范命名引擎解析题名
    try:
        from corelib.standard_naming import parse_standard_identity
        ident = parse_standard_identity(s)
        if ident and ident.title_zh and not _is_bad_title(ident.title_zh, min_cjk=1):
            return _clean_title(_norm_space(ident.title_zh.replace("_", " ")), min_cjk=1)
    except Exception:
        pass

    m = re.search(r"_F_(.+)$", s)
    if m:
        return _clean_title(_norm_space(m.group(1).replace("_", " ")), min_cjk=1)

    # 切除标准号（如 GB/T 18690.4-2023、G-B∕T 18690.4-2023、GBT1438.2-2008、DLT860.71-2014 等）
    cleaned_std = re.sub(
        r"^(?:[A-Za-z]{2,5}[-_∕/]?T?)"
        r"[A-Za-z∕/_—–\-\s]*"
        r"\d+(?:\.\d+)*"
        r"(?:[\-—_]\d{4})?"
        r"[_F\s\-—]+",
        "",
        s,
        flags=re.I
    ).strip(" _-—")

    if cleaned_std and cleaned_std != s:
        return _clean_title(_norm_space(cleaned_std.replace("_", " ")), min_cjk=1)

    # 保留完整名称，不做盲目空格切割
    return _clean_title(_norm_space(s.replace("_", " ")), min_cjk=1)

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
    """起草单位等紧凑文本：去掉内部空白 + 英数括号连字符半角化。

    注意：标准中文名称请用 normalize_catalog_title，需保留源文件名中的空格。
    """
    if not s:
        return ""
    # 单位名内部空格（含 OCR 断行）去掉，避免「保 障中心」
    s = re.sub(r"\s+", "", str(s).replace("\u3000", " ").strip())
    return to_halfwidth_ascii(s)


def normalize_catalog_title(s: str) -> str:
    """标准中文名称：保留词间空格；去掉误写入的目录号前缀。

    如 ``SL_106-1996_水库工程管理设计规范`` → ``水库工程管理设计规范``；
    ``SNT 1738-2014_F_出口食品…`` → ``出口食品…``。
    """
    if not s:
        return ""
    s = _norm_space(str(s).replace("\u3000", " "))
    s = to_halfwidth_ascii(s)
    # SNT 1738-2014_F_标题 / SNT_1738-2014_F_标题
    s = re.sub(
        r"^[A-Za-z]{2,5}(?:/?[A-Za-z])?[\s_\-]*\d+(?:\.\d+)*[\-—_]\d{4}_F_",
        "",
        s,
        count=1,
        flags=re.I,
    )
    # SL_106-1996_标题 / QC/T 14-2009 标题 / NBZ_20250-2013_标题
    s = re.sub(
        r"^[A-Za-z]{1,6}(?:/?[A-Za-z])?"
        r"[\s_\-]*"
        r"\d+(?:\.\d+)*"
        r"(?:[\-—_]\d{4})?"
        r"[_\s\-—]+",
        "",
        s,
        count=1,
        flags=re.I,
    )
    s = re.sub(r"^F_", "", s)
    return _norm_space(s)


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


def _enterprise_std_code_from_name(name: str) -> str:
    """从企标异构文件名抽标准号。

    覆盖常见落盘形态（剥离 -unlocked / _F_标题 后）：
    - Q31_0116000996C001-2021_饰品
    - Q_(GZ)ZTQ_41-2017_饲料原料_…
    - Q_000000_84BY_001-2019_氨基酸粉
    - Q/XXX 001-2019_…
    """
    s = re.sub(r"\.pdf$", "", (name or "").strip(), flags=re.I)
    s = re.sub(r"-unlocked$", "", s, flags=re.I)
    s = re.split(r"_F_", s, maxsplit=1)[0].strip(" _-—")
    if not s.upper().startswith("Q"):
        return ""
    # 标准号段：从 Q 起至第一个「-YYYY / _YYYY」，其后为中文名
    m = re.match(
        r"^(?P<code>Q.+?(?:[\-—_]\d{4}))"
        r"(?:_(?P<title>.+))?$",
        s,
        re.I,
    )
    if not m:
        return ""
    code = (m.group("code") or "").strip(" _-—")
    code = re.sub(r"_+", " ", code)
    code = re.sub(r"\s+", " ", code).strip()
    return code


def _std_code_from_name(name: str) -> str:
    """从目录名/文件名抽完整标准号（含年份）。"""
    s = re.sub(r"\.pdf$", "", (name or "").strip(), flags=re.I)
    s = re.sub(r"-unlocked$", "", s, flags=re.I)

    # 优先使用统一规范命名引擎解析标准号（支持 GB_T_21606-2008, GB 10010-1988, NB_T, Q/等）
    try:
        from corelib.standard_naming import parse_standard_identity
        ident = parse_standard_identity(s)
        if ident and ident.std_no and "UNKNOWN" not in ident.prefix and re.search(r"\d", ident.std_no):
            return ident.std_no
    except Exception:
        pass

    s = re.split(r"_F_", s, maxsplit=1)[0].strip(" _-—")
    # 源目录偶发「HJ T341-2007」写法，等价于 HJT341 / HJ/T 341
    s = re.sub(r"^([A-Za-z]{2,5})\s+T[\s_\-]*(\d)", r"\1T\2", s, count=1)
    m = _STD_FROM_NAME_RE.match(s)
    if m:
        pre = _normalize_std_prefix(m.group("pre") or "")
        num = m.group("num") or ""
        year = m.group("year") or ""
        raw = f"{pre}{num}"
        if year:
            raw += f"-{year}"
        return normalize_std_code(raw)
    # 企标：Q31_… / Q_(GZ)… / Q/… 等异构名（行标正则匹配不到）
    ent = _enterprise_std_code_from_name(name)
    if ent:
        return ent
    return ""


def _prefer_std_code(ocr_code: str, name_code: str) -> str:
    """优先采用目录/文件名中的标准号，避免正文引用文件里的 GB/T 误入库。"""
    o = normalize_std_code(ocr_code)
    n_raw = (name_code or "").strip()
    n = normalize_std_code(n_raw) if n_raw else ""

    # 企标异构文件名（Q31_… / Q_(GZ)…）：正文易误抽 GB/T 1.1 或引用方法标准
    if n_raw.upper().startswith("Q"):
        if not o:
            return n_raw
        if re.match(r"^GB/?T?\s*1\.1\b", o, re.I):
            return n_raw
        if _std_code_key(o) != _std_code_key(n_raw):
            return n_raw
        return n_raw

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
    # L95/99、L 95-99 → L 95/99
    num = num.replace("—", "/").replace("–", "/").replace("-", "/")
    num = re.sub(r"\s*/\s*", "/", num)
    if "/" in num:
        parts = [p for p in num.split("/") if p.isdigit()]
        if len(parts) >= 2:
            norm_parts = [
                p.zfill(2) if len(p) <= 2 else p for p in parts[:2]
            ]
            return f"{letter} {'/'.join(norm_parts)}"
    if not num.isdigit():
        return ""
    return f"{letter} {num.zfill(2) if len(num) <= 2 else num}"


def _is_valid_ccs(v: str) -> bool:
    """CCS 必须含字母+数字，纯数字（如标准号碎片 17）无效。支持 L 95/99 范围号。"""
    s = to_halfwidth_ascii(_norm_space(v or ""))
    return bool(
        re.fullmatch(r"[A-Z]\s*\d{1,3}(?:\s*/\s*\d{1,3})?", s, re.I)
    )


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
    """ICS 输出：去掉前缀残片，只保留点分号（如 77.010；OCR 的 77_010 也规范成点分）。"""
    s = to_halfwidth_ascii(s or "").replace("_", ".").replace("-", ".")
    s = re.sub(r"\.+", ".", s)
    parts = [p.strip(" .") for p in re.split(r"[;；]", s) if p.strip(" .")]
    parts = _dedupe_ics_list(parts)
    return "；".join(parts)


def _finalize_ccs(s: str) -> str:
    """CCS 统一为「K 70」或范围「L 95/99」格式。多值「；」分隔时逐段规范化，避免整串被判无效清空。"""
    s = to_halfwidth_ascii(_norm_space(s or ""))
    if not s:
        return ""
    if "；" in s or ";" in s:
        parts = [p.strip() for p in re.split(r"[;；]", s) if p.strip()]
        out: list[str] = []
        seen: set[str] = set()
        for p in parts:
            v = _finalize_ccs(p)
            if v and v not in seen:
                seen.add(v)
                out.append(v)
        return "；".join(out)
    m = re.fullmatch(
        r"([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)",
        s,
        re.I,
    )
    if not m:
        return s if _is_valid_ccs(s) else ""
    return _norm_ccs(m.group(1), m.group(2))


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


def _ics_context_is_cas(text: str, start: int, end: int) -> bool:
    """CAS 登记号（如 CAS编号79-06-1）不是 ICS。"""
    window = (text or "")[max(0, start - 24) : min(len(text or ""), end + 16)]
    if re.search(r"(?i)\bCAS\b|登记号|编号", window):
        return True
    # 79-06-1 / 79—06—1 三段式
    tail = (text or "")[start : min(len(text or ""), end + 8)]
    if re.match(r"\d{2}[-—－]\d{2,3}[-—－]\d{1,3}\b", tail):
        return True
    return False


def _ics_context_is_quantity(text: str, start: int, end: int) -> bool:
    """纯度/含量/浓度/范围数值不是 ICS（如 99.98%、0.03~12.50）。"""
    window = (text or "")[max(0, start - 20) : min(len(text or ""), end + 12)]
    if re.search(
        r"(?:%|％|含量|纯度|浓度|质量分数|体积分数|检出限|定量限|"
        r"g/mL|mg/L|μg|ug/|ppm|mol)",
        window,
        re.I,
    ):
        return True
    # 紧邻比较符/范围符
    left = (text or "")[max(0, start - 3) : start]
    right = (text or "")[end : min(len(text or ""), end + 3)]
    if re.search(r"[~～\-—–<>≤≥]", left) or re.search(r"[%~～%％]", right):
        return True
    return False


def _looks_like_purity_ics(v: str) -> bool:
    """高百分数/异常二级号，更像纯度或量程而非 ICS。"""
    m = re.fullmatch(r"(\d{2})\.(\d{2})(?:\.(\d{1,3}))?", to_halfwidth_ascii(v or ""))
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    # 真实 ICS 一级多为 01–99 的分类域，但 99.xx 极少见；99.98 基本是纯度
    if a >= 90 and b >= 50:
        return True
    if b >= 90:
        return True
    return False


def _cover_head_for_weak_ics(text: str) -> str:
    """弱匹配仅看封面附近，避免正文试剂 CAS/浓度被当成 ICS。"""
    src = text or ""
    # 优先截到前言/正文之前
    m = re.search(r"(?:\n#{1,6}\s*前\s*言|\n前\s*言\b|\n#{1,6}\s*正文|\n1\s*范围\b)", src)
    head = src[: m.start()] if m else src[:800]
    # 再限长度
    return head[:900]


def _extract_all_ics(text: str) -> list[str]:
    """提取全部 ICS；优先带 ICS 前缀的匹配，多个用列表返回。"""
    def _norm_ics(v: str) -> str:
        v = to_halfwidth_ascii((v or "").strip())
        v = (
            v.replace("—", ".")
            .replace("－", ".")
            .replace("-", ".")
            .replace("_", ".")
            .replace("．", ".")
        )
        v = re.sub(r"\s+", ".", v)
        v = re.sub(r"\.+", ".", v).strip(".")
        return v

    def _reject_ctx(src: str, start: int, end: int) -> bool:
        return (
            _ics_context_is_price(src, start, end)
            or _ics_context_is_cas(src, start, end)
            or _ics_context_is_quantity(src, start, end)
        )

    def _reject_val(v: str) -> bool:
        return (
            not v
            or _looks_like_date_ics(v)
            or _looks_like_price_ics(v)
            or _looks_like_purity_ics(v)
        )

    src = text or ""
    found: list[str] = []
    for m in _ICS_RE.finditer(src):
        if _reject_ctx(src, m.start(), m.end()):
            continue
        found.append(_norm_ics_value(m.group(1), m.group(2), m.group(3)))
    found = [x for x in _uniq_keep_order(found) if not _reject_val(x)]
    if found:
        return _dedupe_ics_list(found)

    # 弱匹配：仅封面附近；封面完全没有 ICS 字样则不做（避免 CAS/纯度/量程误入）
    head = _cover_head_for_weak_ics(src)
    if not re.search(r"\bICS\b", head, re.I):
        return []
    head = re.sub(r"解析：\d{4}-\d{2}-\d{2}T?\S*", " ", head)
    head = re.sub(r"\d{4}-\d{2}-\d{2}", " ", head)
    if re.search(r"(?:定价|书号|中国标准出版社出版|印数)", head):
        return []
    weak: list[str] = []
    for m in _ICS_NUM_ONLY_RE.finditer(head):
        if _reject_ctx(head, m.start(), m.end()):
            continue
        cand = _norm_ics(m.group(1))
        if not _reject_val(cand):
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
            r"(?:ICS\s*\d{2}(?:[.\-．—\s]+\d{2,3})+)\s+([A-Z])\s*(\d{1,3}(?:\s*[/\-–—]\s*\d{1,3})?)\s*$",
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
    # 出入境检验检疫局常见 OCR 残字
    t = t.replace("出人境", "出入境")
    t = t.replace("检验检验局", "检验检疫局")
    t = t.replace("检物检疫局", "检验检疫局")
    # 「有限责任公司」OCR 成「有限费任/责住/责仟公司」
    t = re.sub(r"有限[费责][任住仟]公司", "有限责任公司", t)
    t = t.replace("有限费任公司", "有限责任公司")
    # 折行：「通号分 公司」「嘉兴分 公司」→「…分公司」
    t = re.sub(r"(分)\s+(公司|行|院|处)", r"\1\2", t)
    t = re.sub(r"(有限公司|股份公司|有限责任公司)([\u4e00-\u9fff]{1,12}分)\s*(公司)", r"\1\2\3", t)
    t = re.sub(r"(有限)\s+(责任\s*)?公司", r"有限\2公司", t)
    t = re.sub(r"(股份有限)\s*公司", r"\1公司", t)
    # 已去空白后仍残缺的尾缀：…广州分 / …研究院有限 / …有限公
    if re.search(
        r"(?:有限责任公司|有限公司|股份公司)[\u4e00-\u9fff]{1,12}分$", t
    ):
        t += "公司"
    elif re.search(r"(?:有限责任|股份有限|有限公)$", t):
        t = re.sub(r"有限公$", "有限公司", t)
        t = re.sub(r"(?:有限责任|股份有限)$", lambda m: m.group(0) + "公司", t)
    elif t.endswith("股份有"):
        t += "限公司"
    elif re.search(r"(?:研究院|研究所|中心|学院|大学|厂|集团)有限$", t):
        t += "公司"
    elif re.search(r"有限$", t) and "公司" not in t[-6:]:
        # 「…化工研究院有限」/「…集团有限」类
        if re.search(r"(?:院|所|中心|厂|社|店|部|集团)$", t[:-2]) or "（" in t or "(" in t:
            t += "公司"
    # 去掉分段内残留标签（起草单位 / 主编单位 / 参编单位）
    t = re.sub(
        rf"(?:{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL})\s*{_DRAFTER_SEP}?\s*",
        "",
        t,
    )
    t = re.sub(r"(?:负责|参加)起草\s*", "", t)
    # 嵌进单位名的公开稿水印字样
    t = re.sub(
        r"(?:信息公开|浏览专用|仅供参考|标准全文公开系统|防伪(?:专用|标识))",
        "",
        t,
    )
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
        r").{1,40}(?:有限责任公司|有限公司|股份公司|集团|研究所|研究院|协会|学会|中心|总站|厂)$",
        t,
    )
    if m_geo and m_geo.start() > 0:
        prefix = t[: m_geo.start()]
        # 「中华人民共和国常州…中心」是完整机关名，不能裁掉前缀
        if (
            "（" not in prefix
            and "(" not in prefix
            and not prefix.startswith("中华人民共和国")
        ):
            t = m_geo.group(0)
    t = normalize_catalog_text(t)
    # 去掉残留特殊符号
    t = re.sub(r"[∴⋯·•]+", "", t)
    t = t.strip("。；;．，,.·•:_-—–")
    # 名单末尾「…中心等 / …公司等等 / …分公司等单位」
    t = re.sub(r"等单位$", "", t)
    t = re.sub(r"等{1,2}$", "", t)
    # OCR 常见：出入境 → 出人境
    t = t.replace("出人境", "出入境")
    # 正常单位尾缀之后若还粘着残句，截断
    t = re.sub(
        r"(有限责任公司|有限公司|股份公司|集团公司|集团|研究总院|研究院|研究所|协会|学会|"
        r"大学|学院|中心|总站|检验院|检测院|委员会|检验检疫局|厂)"
        r"[。．.;；].*$",
        r"\1",
        t,
    )
    # 「…和…有限公司」：左侧无单位特征时丢掉残片前缀
    # 只处理连词「和」，不处理「及」（工业及消费品… 等是单位名一部分）
    # 勿拆「中华人民共和国…」「北京星和众工…」「住房和城乡建设厅」等
    if "中华人民共和国" not in t and "共和国" not in t:
        m = re.match(r"^([\u4e00-\u9fff]{2,8})和(.+)$", t)
        if m and (not _ORG_HINT_RE.search(m.group(1))) and _ORG_HINT_RE.search(m.group(2)):
            if re.search(
                r"万和|联合|和谐|兴盛天和|天和|住房和|星和|欣和|"
                r"^(?:北京|天津|上海|重庆|河北|河南|山东|山西|江苏|浙江|安徽|福建|江西|"
                r"湖北|湖南|广东|广西|海南|四川|贵州|云南|陕西|甘肃|青海|辽宁|吉林|"
                r"黑龙江|内蒙古|宁夏|新疆|西藏|深圳|广州|杭州|成都|武汉)",
                t,
            ):
                pass
            elif re.search(r"(?:厅|局|总队|支队|大队|部|海关|委员会)$", t):
                pass
            else:
                t = m.group(2)
    return t


# 「…银行」后紧贴下一家（另一银行/银联/检测中心/公司）→ 顿号丢失粘连
# 注意：排除「银行间…」（银行间市场清算所等），避免把「银行」从词中切开
_BANK_GLUE_NEXT_RE = re.compile(
    r"银行(?!间)(?="
    r"中国(?:工商银行|农业银行|银行|建设银行|邮政|人民银行|银联|金融|民生银行|光大银行)|"
    r"华夏银行|交通银行|中信银行|民生银行|招商银行|兴业银行|"
    r"光大银行|平安银行|广发银行|浦发银行|上海浦东发展银行|上海银行|"
    r"北京银行|南京银行|宁波银行|江苏银行|浙商银行|渤海银行|恒丰银行|"
    r"银行卡|中金|中钞|支付宝|财付通|中移|华为|"
    r"[\u4e00-\u9fff]{2,20}(?:有限责任公司|股份有限公司|有限公司|股份公司)"
    r")"
)
# 「…分行/中心支行/营业管理部」后紧贴另一人民银行分支
_BANK_BRANCH_GLUE_NEXT_RE = re.compile(
    r"(?:中心支行|分行|支行|营业管理部)(?=中国(?:人民银行|银行|工商|农业|建设|邮政|银联))"
)
_UNIONPAY_GLUE_NEXT_RE = re.compile(
    r"(中国银联(?:股份有限公司)?)"
    r"(?="
    r"中国|华夏|交通|中信|民生|招商|银行卡|中金|中钞|支付宝|财付通"
    r")"
)


def _split_bank_glued(name: str) -> list[str]:
    """拆「中国工商银行中国农业银行…」「…分行中国人民银行…」类粘连。"""
    if not name or ("银行" not in name and "银联" not in name):
        return [name]
    # 先拆「中国银联…中国工商…」
    chunks: list[str] = []
    start = 0
    for m in _UNIONPAY_GLUE_NEXT_RE.finditer(name):
        if m.start() > start:
            chunks.append(name[start : m.start()])
        chunks.append(m.group(1))
        start = m.end(1)
    if start < len(name):
        chunks.append(name[start:])
    if not chunks:
        chunks = [name]

    out: list[str] = []
    for chunk in chunks:
        if "银行" not in chunk:
            if chunk:
                out.append(chunk)
            continue
        # 合并两类切点：…银行|下一家 与 …分行|中国人民银行…
        cuts = {0, len(chunk)}
        for m in _BANK_GLUE_NEXT_RE.finditer(chunk):
            cuts.add(m.end())
        for m in _BANK_BRANCH_GLUE_NEXT_RE.finditer(chunk):
            cuts.add(m.end())
        ordered = sorted(cuts)
        for a, b in zip(ordered, ordered[1:]):
            piece = chunk[a:b].strip()
            if piece:
                out.append(piece)
    out = [p.strip() for p in out if p and p.strip()]
    return out if len(out) > 1 else [name]


def _split_glued_orgs(name: str) -> list[str]:
    """仅拆 OCR 把两家企业粘在一起、中间丢了顿号的情况。

    起草单位名单以顿号「、」分隔为准，不得在「研究院/研究所/协会/中心」等处
    切开同一单位全称，例如：
      中国水产科学研究院黄海水产研究所  → 保持一个
      中国石油…有限公司西南油气田分公司工程技术研究院 → 保持一个

    仅当「有限公司/股份公司」后紧跟另一家独立企业（亦以公司/厂结尾）时才拆：
      天津津宝…有限公司北京管乐器厂 → 两家

    另拆金融行标常见的「…银行中国…银行」粘连。
    """
    if not name:
        return []
    # 折行空格先合并，再判断是否分支后缀
    name = re.sub(r"(分)\s+(公司|行|院|处)", r"\1\2", name)

    bank_parts = _split_bank_glued(name)
    if len(bank_parts) > 1:
        # 各段再跑公司粘连拆分
        out: list[str] = []
        for bp in bank_parts:
            out.extend(_split_glued_orgs_companies(bp))
        return out or [name]
    return _split_glued_orgs_companies(name)


def _split_glued_orgs_companies(name: str) -> list[str]:
    """公司类尾缀后的粘连拆分（不含银行链）。"""
    if not name:
        return []
    # 只在公司类尾缀后考虑粘连拆分；研究院/研究所/协会等一律不切
    suffixes = (
        "有限责任公司",
        "股份有限公司",
        "有限公司",
        "股份公司",
        "集团公司",
    )
    _second_co_re = re.compile(
        r"(?:有限责任公司|股份有限公司|有限公司|股份公司|(?<![公分])厂)$"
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
            if not rest:
                continue
            # 分支机构是同一单位名的一部分，不拆
            if _BRANCH_TAIL_RE.match(rest):
                continue
            # 「…集团公司第十三研究所」是同一单位，不拆
            if suf in ("集团公司", "集团") and re.match(
                r"第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院)",
                rest,
            ):
                continue
            # 「…股份有限公司保（中国）有限公司」
            if re.match(
                r"[\u4e00-\u9fff]{1,8}[（(][\u4e00-\u9fffA-Za-z0-9]+[）)].{0,20}"
                r"(?:有限公司|股份公司|有限责任公司)",
                rest,
            ):
                if cut < 0 or end < cut:
                    cut = end
                continue
            # 下一段必须也是独立企业，否则视为同一单位后缀部门/院所
            if not (
                re.match(r"[\u4e00-\u9fff]{2,}", rest)
                and not rest.startswith(("有限", "股份"))
                and _second_co_re.search(rest)
            ):
                continue
            if cut < 0 or end < cut:
                cut = end
        if cut > i:
            parts.append(name[i:cut])
            i = cut
        else:
            parts.append(name[i:])
            break
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) > 1:
        return parts
    # OCR 折行粘连：「江西汉尧富锂科」+「国合通用…股份公司」
    m = re.match(
        r"^(.+?(?:锂科|理科|料技|研充|技股))"
        r"((?:国合|国标|中国|北京|上海|广东|江西|浙江|深圳|湖南|天津|"
        r"北矿|邦普|天齐|格林|当升|杉杉|华友|万通|中铝)"
        r"[\u4e00-\u9fff（(].+)$",
        name,
    )
    if m and len(m.group(2)) >= 10:
        return [m.group(1), m.group(2)]
    return [name]


def _merge_group_institute_parts(parts: list[str]) -> list[str]:
    """合并被顿号拆开的「集团公司、第N研究所」→「集团公司第N研究所」。

    亦支持同一母公司下连续编号所：
    「中国电子科技集团公司、第十三研究所、第五十五研究所」
    →「…第十三研究所、…第五十五研究所」。
    """
    bare_re = re.compile(
        r"^第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院)$"
    )
    full_re = re.compile(
        r"^(.+?(?:集团公司|集团))"
        r"(第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院))$"
    )
    out: list[str] = []
    parent = ""
    for raw in parts:
        p = (raw or "").strip()
        if not p:
            continue
        if bare_re.fullmatch(p):
            if out and re.search(r"(?:集团公司|集团)$", out[-1]):
                out[-1] = out[-1] + p
                m = full_re.fullmatch(out[-1])
                if m:
                    parent = m.group(1)
            elif parent:
                out.append(parent + p)
            else:
                out.append(p)
            continue
        m = full_re.fullmatch(p)
        if m:
            parent = m.group(1)
            out.append(p)
            continue
        # 仅在新的「…集团公司」出现时更新母公司；中间夹其他单位仍可供后续「第N所」补全
        if re.search(r"(?:集团公司|集团)$", p):
            parent = p
        out.append(p)
    return out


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
        r"(?:本标准|本文件|代替标准|自实施|历次版本|起草人|发布情况|代替原|"
        r"参加起草|负责起草|起草单位|负责组织起草|提出|归口|"
        r"专利|发布机构不承担|请注意|"
        r"批准部门|批准单位|施行日期|附加说明|"
        r"以及经过|田间排水|规格布局|缓冲液|核酸释放|电站厂房|"
        r"减顺序|调查点|暴雨量|出厂|编写人员|主要编写|"
        # 生态环境标准前言常见：组织制订句 / 修订说明碎片误入起草单位
        r"组织制订|组织修订|组织制定|方法和程序|主要修订|以下几方面|"
        r"实验室分析|现场和实验室|质量控制|"
        # 正文技术要求/引用文献碎片误入起草单位
        r"暂采用|应经制造|均应经|每台净化|排放浓度|的测定|分析方法|"
        r"第四版|应符合|应当|本标准规定|监测分析方法)",
        name,
    ):
        return False
    # 书名号 / 引用文献不是单位
    if "《" in name or "》" in name:
        return False
    # 「…出版社」仅作出版项时常见于引用，不含院/所/公司等主体则剔除
    if re.search(r"出版社$", name) and not re.search(
        r"(?:大学|学院|研究院|研究所|有限公司|协会|学会)", name
    ):
        return False
    # 「每台…制造厂」「应经制造厂」等条款残片
    if re.search(r"(?:每台|应经|均应).{0,20}(?:制造厂|厂家)$", name) or re.fullmatch(
        r"[\u4e00-\u9fff]{0,20}(?:应经)?制造厂", name
    ):
        return False
    # 「法规与标准司组织制订」整段；司后粘组织动词
    if re.search(r"司(?:组织)?(?:制订|修订|制定)", name):
        return False
    # 「实验室」仅允许作单位尾缀（…重点实验室）
    if "实验室" in name and not re.search(r"实验室$", name):
        return False
    # 粘进人名/正文：单位后缀后仍拖很长汉字且无第二单位特征
    if re.search(
        r"(?:大学|研究所|科研所|管理局)[\u4e00-\u9fff]{4,}(?:罗|叶|张|杨|沈|顾|黄|石)",
        name,
    ):
        return False
    # 过短残片：「新材料有限公司」「1.技有限公司」
    if re.match(r"^[\d.．\s]+", name):
        return False
    if re.fullmatch(
        r"(?:新材料|材料|科技|技术|化工|环保|能源|检测|检验)(?:股份)?有限公司",
        name,
    ):
        return False
    # 裸分支残片：「通号分公司」「上海分公司」（无上级公司主体）
    # 但「中国人民银行广州分行」等有银行主体，保留
    if re.fullmatch(
        r"[\u4e00-\u9fff]{1,10}(?:分公司|分行|分院|办事处|营业部|代表处|分社)",
        name,
    ) and not re.search(r"(?:有限|股份|集团|大学|研究院|研究所|银行)", name):
        return False
    # 两段单位粘连：「…富锂科国合通用…股份公司」
    if len(name) >= 18 and len(
        re.findall(
            r"(?:国合|国标|江西|广东|北京|上海|浙江|深圳|湖南|天津|瑞士|"
            r"中铝|天齐|邦普|格林|当升|杉杉|北矿|华友|万通)",
            name,
        )
    ) >= 2:
        # 「上海地铁…有限公司通号分公司」含上海但只有一家，放行
        if not re.search(r"(?:有限责任公司|有限公司|股份公司).{0,20}(?:分公司|分行|分院|办事处)", name):
            return False
    # 半截折行残片
    if re.search(r"(?:富锂科|富理科|汉尧富理)$", name):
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


def _split_drafter_connectors(s: str) -> str:
    """把「和 / 以及」拆成顿号，丢掉连词本身。

    例：A、B和C → A、B、C；A以及B → A、B。
    不拆单独的「及」：单位名常含「工业及消费品…」等，拆开会误伤。
    仅在单位尾缀后、或下一单位以「中华人民共和国/中国…」起头时拆，
    避免误伤「万和」「联合」等嵌入词。
    """
    if not s:
        return ""
    # …局/院/所… 和|以及 下一单位（不含单独「及」）
    s = re.sub(
        r"(?<=[局院所会心厂站司园馆部委署办校])\s*(?:以及|和)\s*"
        r"(?=[\u4e00-\u9fff（(])",
        "、",
        s,
    )
    # …所 和中华人民共和国… / …院以及中国检验…
    s = re.sub(
        r"\s*(?:以及|和)\s*(?="
        r"中华人民共和国|"
        r"中国(?:检验|兽医|农业|疾病|食品|海关|质量|标准化|科学院)"
        r")",
        "、",
        s,
    )
    return s


def _company_name_core(name: str) -> str:
    """去掉地域/公司后缀，留主体字号便于判断是否为不同公司。"""
    s = name or ""
    s = re.sub(r"^(?:中国|中华人民共和国)", "", s)
    s = re.sub(
        r"^(?:[^省市区县]+?(?:省|自治区|直辖市|市|区|县))",
        "",
        s,
    )
    s = re.sub(
        r"(?:有限责任公司|股份有限公司|有限公司|股份公司|集团有限公司|集团)$",
        "",
        s,
    )
    return s.strip()


def _distinct_company_siblings(a: str, b: str) -> bool:
    """两家完整公司名主体不同（如华鹏玻璃 vs 药用玻璃）→ 不是 OCR 重复。"""
    if not a or not b or a == b:
        return False
    if not (
        re.search(r"(?:有限|股份)公司$", a)
        and re.search(r"(?:有限|股份)公司$", b)
    ):
        return False
    ca, cb = _company_name_core(a), _company_name_core(b)
    if len(ca) < 3 or len(cb) < 3 or ca == cb:
        return False
    if ca in cb or cb in ca:
        return False
    from difflib import SequenceMatcher

    # 主体差得远（华鹏玻璃 vs 药用玻璃）→ 不同公司；仅 1 字 OCR 错仍走常规去重
    return SequenceMatcher(None, ca, cb).ratio() < 0.75


def _distinct_institute_siblings(a: str, b: str) -> bool:
    """同一母院下不同下属所，不可当 OCR 重复合并。

    例：中国水产科学研究院黄海水产研究所 vs 中国水产科学研究院南海水产研究所。
    """
    if not a or not b or a == b:
        return False
    parents = (
        "中国水产科学研究院",
        "中国农业科学院",
        "中国林业科学研究院",
        "中国医学科学院",
        "中国地质科学院",
        "中国科学院",
    )
    for p in parents:
        if a.startswith(p) and b.startswith(p):
            ta, tb = a[len(p) :], b[len(p) :]
            if not ta or not tb or ta == tb:
                return False
            if re.search(r"(?:研究所|研究院|研究中心|中心)$", ta) and re.search(
                r"(?:研究所|研究院|研究中心|中心)$", tb
            ):
                return True
    return False


def _org_similarity(a: str, b: str) -> float:
    """单位名近似度（用于 OCR 重复行去重）。"""
    from difflib import SequenceMatcher

    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # 同后缀不同主体：黑龙江/吉林出入境检验检疫局、各地海关等，不可当 OCR 重复
    if _distinct_agency_siblings(a, b):
        return 0.0
    # 不同银行（中国银行 vs 中国工商银行）
    if _distinct_bank_siblings(a, b):
        return 0.0
    # 不同分行/中心支行
    if _distinct_bank_branch_siblings(a, b):
        return 0.0
    # 同母院不同下属所（黄海所/南海所）
    if _distinct_institute_siblings(a, b):
        return 0.0
    # 同行业不同公司（山东华鹏玻璃 vs 山东省药用玻璃）保留两家
    if _distinct_company_siblings(a, b):
        return 0.0
    if a in b or b in a:
        return 0.92
    return SequenceMatcher(None, a, b).ratio()


_AGENCY_TAIL_RE = re.compile(
    r"(?:"
    r"出入境检验检疫局|出人境检验检疫局|检验检疫局|海关|"
    r"防汛抗旱?(?:总)?指挥部办公室|指挥部办公室|"
    r"水环境监测中心|环境监测中心|监测中心|研究中心|"
    r"水利电力厅|水利厅|水利局|质量技术监督局|"
    r"出入境检验检疫局|供应站|物资处|物资总站|"
    r"第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院)"
    r")$"
)


def _distinct_agency_siblings(a: str, b: str) -> bool:
    """两名同以局/海关/办公室/第N研究所等结尾、但主体前缀不同 → 视为不同单位。"""
    if not a or not b or a == b:
        return False
    ma, mb = _AGENCY_TAIL_RE.search(a), _AGENCY_TAIL_RE.search(b)
    if not ma or not mb:
        return False
    # 第十三研究所 vs 第五十五研究所：尾缀字面不同即不同所
    if ma.group(0) != mb.group(0):
        if re.match(
            r"第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院)$",
            ma.group(0),
        ) and re.match(
            r"第[一二三四五六七八九十百千零〇\d]+(?:研究所|研究院|设计院)$",
            mb.group(0),
        ):
            return True
        return False
    ha, hb = a[: ma.start()], b[: mb.start()]
    if not ha or not hb:
        return False
    # 前缀有明显不同汉字
    if ha == hb:
        return False
    return True


def _distinct_bank_siblings(a: str, b: str) -> bool:
    """中国银行 / 中国工商银行 / 华夏银行 等不同银行，不可当 OCR 重复合并。"""
    if not a or not b or a == b:
        return False
    # 仅处理以「银行」结尾（含「…银行股份有限公司」先剥公司尾）
    def _bank_core(s: str) -> str | None:
        t = re.sub(
            r"(?:股份有限公司|有限责任公司|有限公司|股份公司)$",
            "",
            s or "",
        )
        if not t.endswith("银行"):
            return None
        return t

    ca, cb = _bank_core(a), _bank_core(b)
    if not ca or not cb:
        return False
    if ca == cb:
        return False
    # 前缀不同即不同银行（中国 vs 中国工商 vs 华夏）
    return ca[:-2] != cb[:-2] or ca != cb


_BANK_BRANCH_TAIL_RE = re.compile(r"(?:中心支行|分行|支行)$")


def _distinct_bank_branch_siblings(a: str, b: str) -> bool:
    """中国人民银行广州分行 vs 成都分行 / 杭州中心支行 — 不同分支保留。

    另：总行「中国人民银行」与「中国人民银行广州分行」并存时也保留两个。
    """
    if not a or not b or a == b:
        return False
    # 总行 vs 其分行/中心支行
    for short, long in ((a, b), (b, a)):
        if short.endswith("银行") and long.startswith(short) and _BANK_BRANCH_TAIL_RE.search(
            long
        ):
            return True
    ma, mb = _BANK_BRANCH_TAIL_RE.search(a), _BANK_BRANCH_TAIL_RE.search(b)
    if not ma or not mb:
        return False
    ha, hb = a[: ma.start()], b[: mb.start()]
    if not ha or not hb or ha == hb:
        return False
    # 同属人民银行/某银行体系下的不同城市分支
    if "银行" in ha and "银行" in hb:
        return True
    # 「杭州中心支行」vs「宁波市中心支行」残片也视为不同
    if ma.group(0) == mb.group(0) and ha != hb:
        return True
    return False


def _dedupe_near_orgs(parts: list[str]) -> list[str]:
    """去掉 OCR 近重复单位（如 汉尧富锂/汉尧富理、研充院/研究院）。保留更完整者。"""
    def _strip_campus(s: str) -> str:
        return re.sub(r"[（(][^）)]{1,20}[）)]$", "", s or "")

    def _campus_variants(a: str, b: str) -> bool:
        # 「中国矿业大学」与「中国矿业大学（北京）」常同文并存，不算 OCR 重复
        if not a or not b or a == b:
            return False
        return _strip_campus(a) == b or _strip_campus(b) == a

    kept: list[str] = []
    for name in parts:
        if not name:
            continue
        hit = -1
        for i, old in enumerate(kept):
            if _campus_variants(name, old):
                continue
            if _distinct_agency_siblings(name, old):
                continue
            if _distinct_bank_siblings(name, old):
                continue
            if _distinct_bank_branch_siblings(name, old):
                continue
            if _distinct_institute_siblings(name, old):
                continue
            if _org_similarity(name, old) >= 0.78:
                hit = i
                break
        if hit < 0:
            kept.append(name)
            continue
        old = kept[hit]

        def _pick(a: str, b: str) -> str:
            # 「中天齐锂业…」vs「天齐锂业…」：多出来的 1～2 字前缀多半是 OCR 粘连，留短的
            if a.endswith(b) and 1 <= len(a) - len(b) <= 2:
                return b
            if b.endswith(a) and 1 <= len(b) - len(a) <= 2:
                return a
            # 「上海地铁…有限公司」vs「…有限公司通号分公司」：保留带分支的更全名
            if a.startswith(b) and re.search(r"(?:分公司|分行|分院|办事处)$", a):
                return a
            if b.startswith(a) and re.search(r"(?:分公司|分行|分院|办事处)$", b):
                return b
            if a in b and len(b) - len(a) <= 4:
                return b if len(b) > len(a) + 2 else a
            if b in a and len(a) - len(b) <= 4:
                return a if len(a) > len(b) + 2 else b
            # 更长、或含「责任/股份/研究院」更完整者优先
            def _rank(n: str) -> tuple:
                return (
                    len(n),
                    1 if "责任" in n else 0,
                    1 if "股份" in n else 0,
                    1 if "研究院" in n else 0,
                    1 if re.search(r"(?:分公司|分行)$", n) else 0,
                )

            return a if _rank(a) >= _rank(b) else b

        kept[hit] = _pick(name, old)
    return kept


def repair_false_split_drafter(drafter: str) -> str:
    """把误拆的「母院、下属所」合并回同一单位（就地修已导出表也用此函数）。

    例：中国水产科学研究院、黄海水产研究所
      → 中国水产科学研究院黄海水产研究所

    不合并：中国气象科学研究院、国家气象中心（后者以「国家」起头，是另一单位）
    """
    if not drafter or "、" not in drafter:
        return drafter or ""
    parts = [p.strip() for p in str(drafter).split("、") if p.strip()]
    if len(parts) < 2:
        return "、".join(parts)

    parent_tail = re.compile(r"(?:科学研究院|科学院|研究院|科研院)$")
    sub_inst = re.compile(
        r"^[\u4e00-\u9fff（(）)\d]{2,24}"
        r"(?:研究所|研究院|研究中心|检测中心|工程中心|技术中心|中心)$"
    )
    # 下属段若以另一独立机构起头，不合并（国家/中国/…省…/××工业…）
    # 「机械工业农用运输车发展研究中心」等是并列单位，不能并进「…科学研究院」
    sub_block = re.compile(
        r"^(?:中国|中华人民共和国|国家|全国|"
        r"(?:机械|石油|煤炭|化学|电子|航空|航天|船舶|核|兵器|轻工|纺织|建材|冶金)工业|"
        r"北京|上海|天津|重庆|"
        r"[\u4e00-\u9fff]{2,10}(?:省|市|自治区|特别行政区))"
    )

    out: list[str] = []
    i = 0
    while i < len(parts):
        cur = parts[i]
        while i + 1 < len(parts):
            nxt = parts[i + 1]
            if (
                parent_tail.search(cur)
                and sub_inst.match(nxt)
                and not sub_block.match(nxt)
            ):
                cur = cur + nxt
                i += 1
                continue
            break
        out.append(cur)
        i += 1
    return "、".join(out)


def _score_drafter_chunk(raw: str) -> int:
    """评估一段起草单位原文质量；用于多段 OCR 重复时选最优，避免脏合并。"""
    if not raw:
        return -999
    s = raw.strip()
    if re.search(r"发布机构不承担|涉及专利|请注意本(?:文件|标准)", s):
        return -100
    # 串进提出/归口/重复标签的脏段：名单再长也不能压过干净段
    if re.search(
        r"(?:本标准由|提出[。．.]|归口[。．.]|"
        r"(?:负责|参加|参与|主要)?起草单位[：:]|"
        r"(?:主编|参编)单位[：:])",
        s,
    ):
        return -50
    # 明显截断在半个词 / 水印残片 / OCR 错字
    if re.search(r"(?:富锂科|富理科|汉尧富理|公司国标)$", s):
        return -20
    if re.search(
        r"成都）有限公司|有限合[、。]|股份有限公司保|公司保（|"
        r"字化城市|指挥史心|。究院有限公司|"
        r"邦营凭环|邦普品环|邦中普|器除色请|中金岭有色|天齐理业",
        s,
    ):
        return -40
    if re.search(r"（有限合(?:[、。]|$)", s) and "有限合伙" not in s:
        return -25
    org_n = len(
        re.findall(
            r"有限责任公司|有限公司|股份公司|研究院|研究所|大学|学院|中心|总站|厂",
            s,
        )
    )
    score = org_n * 4 + min(s.count("、"), 12)
    if re.search(r"(?:公司|院|所|中心|大学|厂|局|合伙）)[。．.]?\s*$", s):
        score += 5
    if "（有限合伙）" in s:
        score += 4
    # 同等干净时偏完整名单，避免选中仅前两家的残行
    if org_n >= 8:
        score += 6
    elif org_n >= 5:
        score += 3
    if len(s) > 40:
        score += 2
    return score


def _heal_drafter_linebreak_gaps(s: str) -> str:
    """合并 OCR 折行造成的单位名断裂空白。

    例：广州分 公司 → 广州分公司；研究院有限 公司 → 研究院有限公司
    必须在按空格拆多单位之前做，否则会把「公司」拆成独立段并丢弃。
    """
    if not s or not re.search(r"\s", s):
        return s
    t = s
    t = re.sub(r"(分)\s+(公司|行|院|处|社)", r"\1\2", t)
    # 「…研究总院环境保护 分院」折行
    t = re.sub(
        r"(总院|研究院|研究所|学院)([\u4e00-\u9fff]{0,16})\s+(分院)",
        r"\1\2\3",
        t,
    )
    t = re.sub(r"(?<![、，,;；])\s+(分院)(?=[、，,。．.\s;；]|$)", r"\1", t)
    t = re.sub(r"(有限)\s+(责任\s*)?公司", r"有限\2公司", t)
    t = re.sub(r"有限责任\s+公司", "有限责任公司", t)
    t = re.sub(r"(股份)\s+有限(\s*)公司", r"股份有限公司", t)
    t = re.sub(r"(股份有限)\s+公司", r"\1公司", t)
    t = re.sub(r"(有限公司|股份公司|有限责任公司)([\u4e00-\u9fff]{1,12}分)\s+(公司)", r"\1\2\3", t)
    t = re.sub(r"(研究)\s+(院|所|中心)", r"\1\2", t)
    t = re.sub(r"(集团)\s+(公司)", r"\1\2", t)
    t = re.sub(r"(委员)\s+(会)", r"\1\2", t)
    # 「中国人民银行杭 州中心支行」城市名折行
    t = re.sub(
        r"(银行)([\u4e00-\u9fff])\s+([\u4e00-\u9fff]{0,8}(?:中心支行|分行|支行))",
        r"\1\2\3",
        t,
    )
    # 「中国人民银行 杭州中心支行」折行空格
    t = re.sub(
        r"(银行)\s+([\u4e00-\u9fff]{2,12}(?:中心支行|分行|支行))",
        r"\1\2",
        t,
    )
    # 「中国农业银 行」
    t = re.sub(r"(银)\s+(行)", r"\1\2", t)
    # 「中国银联股份有 限公司」「…金卡科 技有限公司」「研究院有 限责任公司」
    t = re.sub(r"股份有\s*限\s*公司", "股份有限公司", t)
    t = re.sub(r"有\s+限责任公司", "有限责任公司", t)
    t = re.sub(r"有\s+限公司", "有限公司", t)
    t = re.sub(r"(股)\s+(份(?:有限)?公司)", r"\1\2", t)
    t = re.sub(r"(科)\s+(技)", r"\1\2", t)
    # 「北京银联 金卡科技…」
    t = re.sub(r"(银联)\s+(金卡)", r"\1\2", t)
    return t


def _split_space_separated_orgs(s: str) -> str:
    """把空格分隔的多个完整单位名改成顿号：`A办公室 B总站 C物资处`。"""
    if not s or not re.search(r"\s", s):
        return s
    s = _heal_drafter_linebreak_gaps(s)
    suffix_only = re.compile(
        r"^(?:有限)?(?:责任)?公司|研究院?|研究所|中心|厂|集团|协会|学会$"
    )
    incomplete_tail = re.compile(r"(?:分|有限|股份|责任|研究|集团|委员)$")
    out: list[str] = []
    for seg in s.split("、"):
        seg = seg.strip()
        if not seg:
            continue
        if not re.search(r"\s", seg) or len(_ORG_HINT_RE.findall(seg)) < 2:
            out.append(seg)
            continue
        tokens = [t for t in re.split(r"\s+", seg) if t]
        buf = tokens[0]
        for tok in tokens[1:]:
            # 折行残片：…分 + 公司 / …有限 + 公司 → 必须粘回
            if incomplete_tail.search(buf) and re.match(
                r"^(?:公司|责任公司|有限公司|院|所|中心|会)", tok
            ):
                buf = buf + tok
                continue
            # 「…银行」+「杭州中心支行」折行，不可拆成两家
            if buf.endswith("银行") and re.match(
                r"^[\u4e00-\u9fff]{2,12}(?:中心支行|分行|支行)$", tok
            ):
                buf = buf + tok
                continue
            # 「北京银联」+「金卡科技有限公司」折行
            if buf.endswith("银联") and tok.startswith("金卡"):
                buf = buf + tok
                continue
            # 裸「公司」等不能单独起一个新单位
            if suffix_only.match(tok):
                buf = buf + tok
                continue
            if _ORG_HINT_RE.search(buf) and _ORG_HINT_RE.search(tok):
                out.append(buf)
                buf = tok
            else:
                buf = buf + tok
        if buf:
            out.append(buf)
    return "、".join(out)


# 句号后若以残缺尾缀起头，视为粘连噪声（非下一单位）
_DRAFTER_PERIOD_RESIDUE_RE = re.compile(
    r"^(?:究院|限公司|院有限|司有限|有限公司|公司有限|任公司|份公司)"
)
# 下一单位常见起首（含 OCR 后仍可辨的机构前缀）
_DRAFTER_NEXT_ORG_START_RE = re.compile(
    r"^(?:"
    r"中国|中华人民共和国|中海油|中海石油|国家|江苏|浙江|山东|广东|北京|上海|"
    r"天津|重庆|河南|河北|四川|湖北|湖南|安徽|福建|江西|辽宁|吉林|黑龙江|"
    r"陕西|山西|云南|贵州|甘肃|青海|海南|内蒙古|广西|宁夏|新疆|西藏|"
    r"石油|石化|海油|管网|海关|检验|疾控|农业|水利|电力|烟草|邮政|"
    r"[\u4e00-\u9fff]{0,6}(?:石油|石化|天然气|海洋|管网)"
    r")"
)


def _looks_like_drafter_org_segment(seg: str) -> bool:
    """判断一段文字是否像完整/半完整单位名（用于句号→顿号）。"""
    t = re.sub(r"\s+", "", seg or "")
    if len(t) < 4:
        return False
    if _ORG_TAIL_RE.search(t):
        return True
    if _ORG_HINT_RE.search(t) and len(t) >= 6:
        return True
    return False


def _fix_drafter_list_periods(s: str) -> str:
    """处理名单中的句号：规范句末截断；OCR 把顿号认成 。 时改为 、。

    规范：本文件起草单位：A、B、C。 → 取到句末 。
    OCR 脏：A。B。中国…C → 中间 。 当顿号
    残渣：…（有限合伙）。究院有限公司 → 在 。 处截断，丢掉后半残片
    """
    if not s or not re.search(r"[。．]", s):
        return s
    parts = re.split(r"([。．])", s)
    out: list[str] = []
    i = 0
    while i < len(parts):
        chunk = parts[i]
        if i + 1 >= len(parts):
            out.append(chunk)
            break
        # punct = parts[i + 1]  # 。 or ．
        nxt = parts[i + 2] if i + 2 < len(parts) else ""
        left = chunk.rstrip()
        right = nxt.lstrip()

        # 句末：后面为空
        if not right:
            out.append(chunk)
            break
        # 句末：后面进入起草人/历次版本/章节等
        if _DRAFTER_VALUE_STOP_RE.match(right) or re.match(
            rf"{_DRAFTER_PERSON_LABEL}", right
        ):
            out.append(chunk)
            break
        # 残渣粘连：。（有限合伙）。究院… / 。限公司…
        if _DRAFTER_PERIOD_RESIDUE_RE.match(right):
            out.append(chunk)
            break
        # 名单中间：左段已是单位尾，或右段像下一单位 → 。 当顿号
        if _looks_like_drafter_org_segment(left) or _DRAFTER_NEXT_ORG_START_RE.match(
            right
        ) or _looks_like_drafter_org_segment(right):
            out.append(chunk)
            out.append("、")
            i += 2
            continue
        # 其余保守截断（避免把正文吞进名单）
        out.append(chunk)
        break
    return "".join(out)


def normalize_drafter(raw: str, *, org_only: bool = False) -> str:
    """规范起草单位：仅 A、B、C、D（顿号分隔；每项为干净单位名；名称内无空格）。

    org_only 保留兼容；默认也会按单位特征过滤，避免人名/噪文进表。
    支持旧式「本标准由 A、B 和 C 起草」：取中间名单并拆掉和/以及（不拆单独的「及」）。
    """
    if not raw:
        return ""
    s = str(raw).replace("\u3000", " ")
    s = _OCR_NOISE_RE.sub(" ", s)
    s = _merge_drafter_body_lines(s)
    # 整句「本标准由…起草」先抽出中间段
    m_by = _DRAFTER_BY_CLAUSE_RE.search(s)
    if m_by:
        s = m_by.group(1)
    # 去掉误带入的标签前缀（含「主要起草单位」「主编单位」「参编单位」）
    s = re.sub(
        rf"^(?:{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL})\s*{_DRAFTER_SEP}?\s*",
        "",
        s.strip(),
    )
    # 正文句式：本标准由…负责起草 / …等单位参加起草
    s = re.sub(rf"^本(?:文件|部分|标准|规范|规程|方法|技术规范)由", "", s)
    s = re.sub(
        rf"(?:{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL}){_DRAFTER_AFTER_LABEL}",
        "、",
        s,
    )
    s = re.sub(r"等单位参加起草.*$", "", s)
    s = re.sub(r"等单位(?=[。．.\s;；]|$)", "", s)
    s = re.sub(r"(?:负责|参加|组织)起草", "、", s)
    # 组织制订/修订句不是起草单位
    s = re.sub(r"[、，,]?[^、，,]{0,30}组织(?:制订|修订|制定)", "", s)
    # 裸尾「起草」（「…吉林出入境检验检疫局起草」）
    s = re.sub(r"(?:负责|参加|组织)?起草\s*$", "", s)
    # 去掉开头的冒号、破折号等非单位前缀（如 ":A、B" / "：A、B"）
    s = re.sub(r"^[\s:：\-—–_·•]+", "", s)
    # 若仍混入起草人/正文/专利声明，硬截断
    m_stop = _DRAFTER_VALUE_STOP_RE.search(s)
    if m_stop:
        s = s[: m_stop.start()]
    # 名单末「A、B、C等」——去掉顿号后的裸「等」
    s = re.sub(r"(?<=[公司院所心厂局站部会校])\s*等{1,2}(?=[、，,。．.\s]|$)", "", s)
    s = re.sub(r"[、，,]\s*等{1,2}(?=[、，,。．.\s]|$)", "", s)
    # 统一分隔符；再拆「和/及/以及」
    s = s.replace("，", "、").replace(",", "、").replace("：", "、").replace(":", "、")
    s = _split_drafter_connectors(s)
    # 先愈合折行空白，再按空格拆多单位
    s = _heal_drafter_linebreak_gaps(s)
    # 空格分隔的多单位：「…办公室 江苏省…总站 黄河…物资处」
    s = _split_space_separated_orgs(s)
    # 句号：名单中间 OCR 顿号 → 、；真正句末 / 残渣 → 截断
    s = _fix_drafter_list_periods(s)
    # 折行截断的「（有限合」补全
    s = s.replace("（有限合、", "（有限合伙）、")
    s = re.sub(r"（有限合(?=、|$)", "（有限合伙）", s)
    # 常见 OCR 错字（富锂系列）
    s = s.replace("邦营凭环", "邦普循环").replace("邦普品环", "邦普循环")
    s = s.replace("邦中普循环", "邦普循环").replace("邦 普循环", "邦普循环")
    s = s.replace("邦中普", "邦普").replace("器除色请", "盛瀚色谱")
    s = s.replace("中金岭有色", "中金岭南有色").replace("天齐理业", "天齐锂业")
    s = s.replace("国安[固利", "国安盟固利").replace("国安［固利", "国安盟固利")
    s = s.replace("壮放自治", "壮族自治")
    s = s.replace("抗早总指挥", "抗旱总指挥").replace("抗早指挥", "抗旱指挥")
    s = s.replace("古林出入境", "吉林出入境").replace("江宁省", "辽宁省")
    s = re.sub(r"(?<!冻土工)程国家重点实验室", "冻土工程国家重点实验室", s)
    s = s.replace("冻土工冻土工程国家重点实验室", "冻土工程国家重点实验室")
    s = s.replace("**", "")
    # 去掉末尾句读与尾「等」
    s = s.strip().strip("。；;．.")
    s = re.sub(r"等{1,2}$", "", s)
    # 折行残片：「烟台」与「长 裕玻璃…」被顿号误切开时合并
    raw_parts = [p.strip() for p in s.split("、") if p.strip()]
    merged_parts: list[str] = []
    i = 0
    while i < len(raw_parts):
        cur = raw_parts[i]
        while i + 1 < len(raw_parts):
            nxt = raw_parts[i + 1]
            cur_tail = cur
            nxt_head = nxt
            if (
                not _ORG_TAIL_RE.search(cur_tail)
                and not _is_valid_org_name(re.sub(r"\s+", "", cur_tail))
                and re.search(r"^[\u4e00-\u9fff]{1,12}", nxt_head)
            ):
                cur = cur + re.sub(r"\s+", "", nxt)
                i += 1
                continue
            break
        merged_parts.append(cur)
        i += 1

    parts = []
    seen = set()
    for part in merged_parts:
        name = part.strip()
        name = re.sub(r"^[\s:：\-—–_·•]+", "", name)
        name = re.sub(r"\s+", "", name)
        name = re.sub(r"等{1,2}$", "", name)
        # 丢掉残余连词碎片
        if name in ("和", "以及", "等"):
            continue
        # 先拆粘连，再逐段清洗
        for piece in _split_glued_orgs(name) or [name]:
            cleaned = _clean_org_name(piece)
            if re.search(r"[\u4e00-\u9fff]", cleaned):
                cleaned = cleaned.replace("(", "（").replace(")", "）")
            cleaned = cleaned.replace("出人境", "出入境")
            if cleaned == "广东聚腾环保设备有限公司":
                cleaned = "广东豪腾环保设备有限公司"
            if not _is_valid_org_name(cleaned):
                continue
            if cleaned in seen:
                continue
            seen.add(cleaned)
            parts.append(cleaned)
    parts = _merge_group_institute_parts(parts)
    parts = _dedupe_near_orgs(parts)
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
    return repair_false_split_drafter(out)


def _union_drafter_names(*raw_chunks: str) -> str:
    """合并多段 OCR 碎片中的单位名（去重保序）。

    多段均为「起草单位」主名单的 OCR 重复时，改选质量最高的一段，
    避免把残片/错字行并进最终名单。
    """
    scored: list[tuple[int, str]] = []
    for raw in raw_chunks:
        if not raw:
            continue
        chunk = re.sub(
            rf"{_DRAFTER_MAIN_LABEL}\s*[：:]*\s*",
            "、",
            str(raw),
        )
        m_stop = _DRAFTER_VALUE_STOP_RE.search(chunk)
        if m_stop:
            chunk = chunk[: m_stop.start()]
        scored.append((_score_drafter_chunk(chunk), chunk))
    if not scored:
        return ""
    # 若最高分明显高于其他，只取最优段
    scored.sort(key=lambda x: x[0], reverse=True)
    best_score, best_chunk = scored[0]
    if best_score >= 8:
        near = [c for sc, c in scored if sc >= best_score - 3 and sc >= 6]
        if len(near) <= 1 or best_score >= (scored[1][0] + 6 if len(scored) > 1 else 0):
            return normalize_drafter(best_chunk, org_only=True)
    # 分数接近时再合并，但做近重复去重；负分脏段一律丢弃
    seen: set[str] = set()
    merged: list[str] = []
    for sc, chunk in sorted(scored, key=lambda x: -x[0]):
        if sc < 0:
            continue
        if sc < best_score - 3:
            break
        norm = normalize_drafter(chunk, org_only=True)
        for name in norm.split("、"):
            if name and name not in seen:
                seen.add(name)
                merged.append(name)
    return "、".join(_dedupe_near_orgs(merged))


def _extract_labeled_drafter_region(blob: str) -> str:
    """有「起草单位」标签时，合并标签段与「组织起草」后残段中的全部单位。"""
    if not blob or not _DRAFTER_LABEL_INNER_RE.search(blob):
        return ""
    main_chunks: list[str] = []
    join_chunks: list[str] = []
    for m in re.finditer(
        rf"{_DRAFTER_MAIN_LABEL}{_DRAFTER_AFTER_LABEL}([\s\S]*?)"
        rf"(?={_DRAFTER_PERSON_LABEL}|{_DRAFTER_JOIN_LABEL})",
        blob,
    ):
        main_chunks.append(m.group(1))
    for m in _DRAFTER_RE.finditer(blob):
        main_chunks.append(m.group(1))
    m_join = _DRAFTER_JOIN_RE.search(blob)
    if m_join:
        join_chunks.append(m_join.group(1))
    for m in re.finditer(
        rf"{_DRAFTER_JOIN_LABEL}{_DRAFTER_AFTER_LABEL}([\s\S]*?)"
        rf"(?={_DRAFTER_PERSON_LABEL}|"
        rf"{_DRAFTER_MAIN_LABEL}|"
        rf"{_DRAFTER_JOIN_LABEL}|"
        rf"{_DOC_REF}由|"
        rf"{_DOC_REF}首次发布|"
        r"\n#{1,6}\s|"
        r"$)",
        blob,
        re.S,
    ):
        join_chunks.append(m.group(1))
    for m in re.finditer(
        r"组织(?:负责)?起草[。．.\s]*([\s\S]*?)"
        rf"(?={_DRAFTER_PERSON_LABEL})",
        blob,
    ):
        orphan = m.group(1).strip()
        if len(re.findall(r"(?:有限公司|股份公司|工业园)", orphan)) >= 2:
            main_chunks.append(orphan)
    # OCR 折行残片：以「公司、」开头的续行
    for m in re.finditer(
        r"(?:^|\n)(公司[、，][\s\S]{0,1200}?)(?=\n本标准|\n##|\Z)",
        blob,
    ):
        frag = m.group(1)
        if "有限公司" in frag or "工业园" in frag:
            main_chunks.append(frag)
    if _DRAFTER_LABEL_INNER_RE.search(blob):
        for ln in blob.splitlines():
            t = ln.strip().strip("，,")
            if not t:
                continue
            # 残行：「1 . 技有限公司、…」不采信
            if re.match(r"^[\d.．\s]+", t) or t.startswith(("技有限", "公司、", "公司，")):
                continue
            if any(
                x in t
                for x in (
                    "提出",
                    "归口",
                    "起草人",
                    "组织起草",
                    "按照GB",
                    "代替",
                    "专利",
                    "发布机构",
                )
            ):
                continue
            # 仅采信带起草单位标签的行，避免把正文/残页名单并进来
            if not _DRAFTER_LABEL_INNER_RE.search(t):
                continue
            # 参编/参加行归 join 侧处理，勿并进 main 导致高分覆盖主编
            if re.search(rf"{_DRAFTER_JOIN_LABEL}", t) and not re.search(
                rf"{_DRAFTER_MAIN_LABEL}", t
            ):
                continue
            if (
                "有限公司" in t
                or "工业园" in t
                or "研究院" in t
                or "研究所" in t
                or "监测中心" in t
                or "监测站" in t
                or "总站" in t
                or "中心" in t
            ):
                if "、" in t or t.count("有限公司") >= 2 or t.count("中心") >= 2 or "总站" in t:
                    main_chunks.append(t)
    main = _union_drafter_names(*main_chunks) if main_chunks else ""
    join = _union_drafter_names(*join_chunks) if join_chunks else ""
    if main and join:
        out = "、".join(_dedupe_near_orgs(main.split("、") + join.split("、")))
    else:
        out = main or join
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
    m_end = re.search(rf"{_DOC_REF}{_DRAFTER_METHOD}(?:主要)?起草人", pref)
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
        or _DRAFTER_BY_CLAUSE_RE.search(pref)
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


def _clean_resp_join_raw(raw: str) -> str:
    """5536 式负责/参加起草段：去掉误吞的提出/归口分句，保留单位名单。"""
    s = (raw or "").strip()
    if not s:
        return ""
    chunks = re.split(rf"本(?:文件|部分|标准|规范|规程)由", s)
    if len(chunks) > 1:
        s = chunks[-1]
    s = re.split(r"(?:提出|归口)", s, maxsplit=1)[0]
    return s.strip(" ，,、\n")


def _extract_drafter_by_clause(blob: str) -> str:
    """旧式「本标准由 A、B 起草」及「本标准的XX法由A负责起草」→ 合并各起草分句单位。

    含「本标准由 A、B 负责起草，C、D 参加起草」：负责段与参加段按出现顺序合并为一份名单。
    """
    if not blob:
        return ""

    def _merge_resp_join(m: re.Match) -> str:
        seen: set[str] = set()
        ordered: list[str] = []
        for raw in (m.group(1), m.group(2)):
            out = normalize_drafter(_clean_resp_join_raw(raw))
            for name in out.split("、"):
                if name and name not in seen:
                    seen.add(name)
                    ordered.append(name)
        return "、".join(ordered)

    best_resp = ""
    best_n = 0
    for m in _DRAFTER_RESP_JOIN_RE.finditer(blob):
        head = _clean_resp_join_raw(m.group(1) or "")[:60]
        if re.search(r"提出|归口", head) and not _ORG_HINT_RE.search(
            re.sub(r"\s+", "", head[:24])
        ):
            continue
        merged = _merge_resp_join(m)
        n = len([p for p in merged.split("、") if p])
        if n > best_n:
            best_n = n
            best_resp = merged
    if best_resp:
        return best_resp

    seen: set[str] = set()
    resp_ordered: list[str] = []
    join_ordered: list[str] = []
    for m in _DRAFTER_BY_CLAUSE_RE.finditer(blob):
        raw = m.group(1).strip()
        role = (m.group(2) or "").strip()
        if not role:
            frag = m.group(0)
            if re.search(rf"{_DRAFTER_JOIN_VERB}\s*起?\s*草", frag):
                role = "参加"
            elif re.search(r"(?:负责|组织)\s*起?\s*草", frag):
                role = "负责"
        # 排除误吞的提出/归口分句；方法名残片（「的液相色谱法」整段被当成单位）
        if re.search(r"(?:提出|归口|代替|按照|规则)", raw):
            continue
        if re.search(r"(?:色谱|质谱|滴定|分光|荧光|PCR|免疫)法$", raw):
            continue
        # 至少像单位名单（含局/院/所/公司或顿号/和）
        if not (
            _ORG_HINT_RE.search(raw)
            or "、" in raw
            or re.search(r"(?:以及|和|、)", raw)
        ):
            continue
        out = normalize_drafter(f"本标准由{raw}起草")
        bucket = join_ordered if role in ("参加", "参与") else resp_ordered
        for name in out.split("、"):
            if name and name not in seen:
                seen.add(name)
                bucket.append(name)
    merged = resp_ordered + join_ordered
    return "、".join(merged)


def _fold_spaced_drafter_labels(text: str) -> str:
    """折叠工程规范标签内空格：「主 编 单 位」→「主编单位」。"""
    if not text:
        return text
    t = text
    # OCR 常见错字：工章/起章单位、起草羊位/学位/单堂、主虽起草人
    for _bad, _good in (
        ("工章单位", "起草单位"),
        ("起章单位", "起草单位"),
        ("起草羊位", "起草单位"),
        ("起草学位", "起草单位"),
        ("起草单堂", "起草单位"),
        ("主要起草羊位", "主要起草单位"),
    ):
        t = t.replace(_bad, _good)
    t = re.sub(r"主虽起草人", "主要起草人", t)
    t = re.sub(r"(?<=[文件部分标准规范])起草单[：:]", "起草单位：", t)
    t = re.sub(r"主\s*编\s*单\s*位", "主编单位", t)
    t = re.sub(r"主\s*编\s*部\s*门", "主编部门", t)
    t = re.sub(r"参\s*编\s*单\s*位", "参编单位", t)
    t = re.sub(r"参\s*加\s*单\s*位", "参加单位", t)
    t = re.sub(r"编\s*制\s*单\s*位", "编制单位", t)
    t = re.sub(r"起\s*草\s*单\s*位", "起草单位", t)
    t = re.sub(r"起\s*草\s*主\s*要\s*单\s*位", "主要起草单位", t)
    t = re.sub(r"起\s*草\s*负\s*责\s*单\s*位", "负责起草单位", t)
    t = re.sub(r"起\s*草\s*人", "起草人", t)
    # OCR 折行：「负责起 草」「参加起 草」
    t = re.sub(r"负责\s*起\s*草", "负责起草", t)
    t = re.sub(r"参加\s*起\s*草", "参加起草", t)
    t = re.sub(r"参与\s*起\s*草", "参与起草", t)
    t = re.sub(r"组织\s*起\s*草", "组织起草", t)
    return t


_DRAFTER_LINE_CONT_RE = re.compile(
    r"^(?:有限责任公司|有限公司|股份有限公司|股份公司|"
    r"研究院|研究所|设计院|研究总院|大学|学院|中心|总院|集团有限公司)"
)
_ORG_TAIL_RE = re.compile(
    r"(?:有限责任公司|股份有限公司|有限公司|股份公司|集团有限公司|集团|"
    r"研究院|研究所|设计院|研究总院|大学|学院|中心|总院|"
    r"协会|学会|联盟|局|厂|公司|司|队|站|所|院|心|银行|银联|"
    r"中心支行|分行|支行)$"
)


def _merge_drafter_body_lines(body: str) -> str:
    """把折行 OCR 粘回一行：保留顿号，去掉换行与行内多余空格。"""
    if not body:
        return ""
    s = str(body).replace("\u3000", " ")
    s = re.sub(
        r"(?<![、，,。．;；])\n\s*(?="
        r"有限责任公司|有限公司|股份有限公司|股份公司|"
        r"研究院|研究所|设计院|研究总院|大学|学院|中心|总院|集团有限公司)",
        "",
        s,
    )
    s = re.sub(r"(?<=[\u4e00-\u9fff])\n\s*(?=[\u4e00-\u9fff])", "", s)
    return s


def _lines_to_drafter_list(body: str) -> str:
    """多行单位名单折成单行；遇下一标签/起草人停止。

    含顿号的折行名单（如「…烟台\\n长 裕玻璃…」）按换行续写合并，不能把每行当成新单位。
    无顿号的多行（主编/参编每行一家）仍用顿号连接。
    """
    lines: list[str] = []
    for ln in (body or "").splitlines():
        x = ln.strip().strip("，,、；;：:")
        if not x:
            continue
        if re.search(
            r"(?:主编|参编|编制|起草)单位|(?:主要)?起草人|提出并归口|归口单位",
            x,
        ) and not (
            _ORG_HINT_RE.search(x)
            and not re.match(r"(?:主编|参编|编制|起草)单位", x)
        ):
            if re.match(r"(?:主编|参编|编制|起草)单位", x):
                break
            if re.search(r"(?:主要)?起草人", x) and not _ORG_HINT_RE.search(x):
                break
        x = re.sub(
            rf"^(?:{_DRAFTER_ANY_LABEL})\s*{_DRAFTER_SEP}?\s*",
            "",
            x,
        ).strip()
        if not x:
            continue
        lines.append(x)
    if not lines:
        return ""
    if any("、" in ln for ln in lines):
        return _merge_drafter_body_lines("".join(lines))
    return "、".join(lines)


def _fold_multiline_drafter_layout(text: str) -> str:
    """主编/参编多行名单 → 单行顿号列表，便于标签正则截取。"""
    t = _fold_spaced_drafter_labels(text)
    if not t:
        return t
    stop = (
        rf"(?={_DRAFTER_ANY_LABEL}|{_DRAFTER_PERSON_LABEL}|"
        rf"{_DOC_REF}首次发布|\n#{{1,6}}\s|\Z)"
    )

    def _repl(m: re.Match) -> str:
        return m.group(1) + _lines_to_drafter_list(m.group(2))

    t = re.sub(
        rf"({_DRAFTER_MAIN_LABEL}{_DRAFTER_AFTER_LABEL})([\s\S]*?){stop}",
        _repl,
        t,
        count=1,
    )
    t = re.sub(
        rf"({_DRAFTER_JOIN_LABEL}{_DRAFTER_AFTER_LABEL})([\s\S]*?){stop}",
        _repl,
        t,
        count=1,
    )
    return t


def _recover_branch_suffixes(drafter: str, text: str) -> str:
    """若名单里只有「…有限公司」，但原文有「…有限公司通号分 公司」等，补回分支后缀。"""
    if not drafter or not text:
        return drafter
    flat = re.sub(r"\s+", "", text)
    parts = [p for p in drafter.split("、") if p]
    out: list[str] = []
    for p in parts:
        if re.search(r"(?:分公司|分行|分院|办事处|中心支行|支行)$", p):
            out.append(p)
            continue
        # 「中国人民银行」等总行不要粘成「…广州分行」——分行通常已在名单中单列
        if p.endswith(("银行", "银联")):
            out.append(p)
            continue
        # 完整前缀匹配
        m = re.search(re.escape(p) + r"([\u4e00-\u9fff]{1,12}分(?:公司|行|院|处))", flat)
        if m:
            longer = p + m.group(1)
            # 更长名已是独立条目时，保留短名（总公司）与分行并存
            if longer in parts:
                out.append(p)
            else:
                out.append(longer)
            continue
        # OCR 丢首字：「上海地铁…」原文成「海地铁…通号分公司」
        if len(p) >= 6:
            m2 = re.search(
                re.escape(p[1:]) + r"([\u4e00-\u9fff]{1,12}分(?:公司|行|院|处))",
                flat,
            )
            if m2:
                longer = p + m2.group(1)
                if longer in parts:
                    out.append(p)
                else:
                    out.append(longer)
                continue
        out.append(p)
    return "、".join(_dedupe_near_orgs(out))


def _extract_drafter(text: str) -> str:
    """只抽「本标准起草单位」等明确标签后的单位名单，不吞后续正文。

    标签行 OCR 丢失时，可采信「负责组织起草」与「主要起草人」之间的单位名单；
    再回退「本标准由…起草」旧式句。
    """
    src = _fold_multiline_drafter_layout(text or "")
    # 优先在「前言」附近找，降低全文误匹配风险
    pref = ""
    m_pref = re.search(r"#{1,6}\s*前言\s*\n([\s\S]{0,4000})", src)
    if m_pref:
        pref = m_pref.group(0)

    def _from_match(raw: str) -> str:
        m_stop = _DRAFTER_VALUE_STOP_RE.search(raw)
        if m_stop:
            raw = raw[: m_stop.start()]
        raw = re.split(rf"。\s*{_DOC_REF}", raw, maxsplit=1)[0]
        # OCR 折行后重复出现「本标准起草单位：」「本规范主编单位：」——用顿号隔开，避免「…富锂科」+「国合…」粘连
        raw = re.sub(
            rf"(?:{_DRAFTER_MAIN_LABEL}|{_DRAFTER_JOIN_LABEL})\s*[：:]*\s*",
            "、",
            raw,
        )
        return normalize_drafter(raw)

    def _finish(drafter: str) -> str:
        return _recover_branch_suffixes(drafter, src)

    for blob in (pref, src[:12000], src):
        if not blob:
            continue
        labeled = _extract_labeled_drafter_region(blob)
        if labeled:
            parts = [p for p in labeled.split("、") if p.strip()]
            if parts:
                return _finish(labeled)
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
            for block in parts:
                for name in block.split("、"):
                    if name and name not in seen:
                        seen.add(name)
                        merged.append(name)
            if merged:
                return _finish("、".join(merged))
    for blob in (pref, src[:12000], src):
        if not blob:
            continue
        by_clause = _extract_drafter_by_clause(blob)
        if by_clause:
            return _finish(by_clause)
    for blob in (pref, src[:12000], src):
        if not blob:
            continue
        orphan = _extract_drafter_orphan_list(blob)
        if orphan:
            return _finish(orphan)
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
    publish_date, implement_date = _extract_publish_implement_dates(text)

    return {
        "std_code": std_code,
        "std_chinesename": "" if _is_bad_title(title) else title,
        "ccs": ccs,
        "ics": "；".join(ics_list),  # 多个 ICS 全部保留
        "publish_date": publish_date,
        "implement_date": implement_date,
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
    pub = _norm_catalog_date(meta.get("publish_date") or "")
    impl = _norm_catalog_date(meta.get("implement_date") or "")
    if not pub or not impl:
        p2, i2 = _extract_publish_implement_dates(blob)
        pub = pub or p2
        impl = impl or i2
    return {
        "std_code": (meta.get("standard_number") or "").strip(),
        "std_chinesename": meta_title,
        "ccs": ccs,
        "ics": "；".join(ics_list),
        "publish_date": pub,
        "implement_date": impl,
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
        "publish_date": "",
        "implement_date": "",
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
            # 日期：meta 优先（OCR 易把「发布/实施」同行日期搞混）
            if k in ("publish_date", "implement_date"):
                if v:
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

    # 统一字符规范：汉字全角保留；英文/数字/括号/连字符半角；
    # 中文名称保留源文件名中的空格（如「介电滤波器 第1部分：总规范」）
    _sc = (row.get("std_code") or "").strip()
    # 企标异构号（含信用代码段/括号企业代号）勿走国标式 normalize 压扁
    if _sc.upper().startswith("Q") and (
        re.search(r"[A-Za-z]\d|\d[A-Za-z]|[()（）]", _sc)
        or _enterprise_std_code_from_name(doc_dir.name)
    ):
        row["std_code"] = re.sub(r"\s+", " ", to_halfwidth_ascii(_sc.replace("\u3000", " "))).strip()
    else:
        row["std_code"] = normalize_std_code(_sc)
    row["std_chinesename"] = normalize_catalog_title(
        _clean_title(row.get("std_chinesename", ""), min_cjk=1) or row.get("std_chinesename", "")
    )
    if _is_bad_title(row.get("std_chinesename") or "", min_cjk=1):
        row["std_chinesename"] = normalize_catalog_title(_title_from_name(doc_dir.name))
    row["ccs"] = _finalize_ccs(row.get("ccs", ""))
    if row["ccs"] and not _is_valid_ccs(row["ccs"]):
        row["ccs"] = ""
    row["ics"] = _finalize_ics(to_halfwidth_ascii(_norm_space(row.get("ics", "")).replace(" ", "")))
    row["publish_date"] = _norm_catalog_date(row.get("publish_date", ""))
    row["implement_date"] = _norm_catalog_date(row.get("implement_date", ""))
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
    from openpyxl.styles import Alignment, Font, numbers
    from openpyxl.utils import get_column_letter

    # 发布/实施日期：直接写入 YYYY-MM-DD 文本（不用公式，预览才能看见）
    TEXT_DATE_COLS = {"publish_date", "implement_date"}

    wb = Workbook()
    ws = wb.active
    ws.title = "标准入库"
    ws.append([COLUMN_HEADERS.get(c, c) for c in COLUMNS])
    for cell in ws[1]:
        cell.font = Font(bold=True)

    date_col_idx = {i for i, c in enumerate(COLUMNS, 1) if c in TEXT_DATE_COLS}
    for col_i in date_col_idx:
        ws.column_dimensions[get_column_letter(col_i)].number_format = numbers.FORMAT_TEXT

    for row in rows:
        r = ws.max_row + 1
        for i, c in enumerate(COLUMNS, 1):
            cell = ws.cell(row=r, column=i)
            v = row.get(c, "")
            if v is None:
                v = ""
            if i in date_col_idx:
                s = str(v).strip()
                cell.number_format = numbers.FORMAT_TEXT
                cell.quotePrefix = True
                cell.value = s
                cell.data_type = "s"
            else:
                cell.value = v

    widths = {
        "id": 12, "std_code": 18, "std_chinesename": 36, "ccs": 12, "ics": 24,
        "publish_date": 14, "implement_date": 14,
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
            "publish_date": data.get("publish_date", ""),
            "implement_date": data.get("implement_date", ""),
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
