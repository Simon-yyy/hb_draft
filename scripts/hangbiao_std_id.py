# -*- coding: utf-8 -*-
"""行标标准号 / 前缀规范化（磁盘路径唯一写法）。

约定：
- PREFIX / STD_ID：一律用下划线，推荐性为 AQ_T（禁止路径里写 AQ/T，禁止粘连 AQT）
- 展示用 std_no：官方写法 AQ/T 6110-2012
- 剥离下载文件名分隔符 _F_标题
"""
from __future__ import annotations

import re
from typing import NamedTuple


class HangbiaoId(NamedTuple):
    code: str          # AQ / JB / NBSH
    typ: str | None    # T / Z / None
    number: str        # 6110 / 7006 / 104.4
    year: str          # 2012 / 2012.1
    title: str         # 可选中文标题
    raw: str

    @property
    def prefix(self) -> str:
        if self.typ:
            return f"{self.code}_{self.typ}"
        return self.code

    @property
    def std_id(self) -> str:
        base = f"{self.code}_{self.typ}_{self.number}" if self.typ else f"{self.code}_{self.number}"
        return f"{base}-{self.year}" if self.year else base

    @property
    def std_no(self) -> str:
        """人类可读官方写法。"""
        head = f"{self.code}/{self.typ}" if self.typ else self.code
        body = f"{self.number}-{self.year}" if self.year else self.number
        return f"{head} {body}"

    @property
    def bucket(self) -> str:
        digits = re.sub(r"\D", "", self.number)
        if len(digits) >= 2:
            return digits[:2]
        if digits:
            return digits.zfill(2)
        return "00"


_RE_YEAR_TAIL = re.compile(
    r"^(?P<head>.+?)(?P<year>\d{4}(?:\.\d+)*)(?:\s+|_)(?P<title>.+)$"
)


def _strip_noise(raw: str) -> tuple[str, str]:
    s = (raw or "").strip()
    s = re.sub(r"\.(pdf|PDF)$", "", s)
    title = ""
    if "_F_" in s:
        left, right = s.split("_F_", 1)
        s, title = left.strip(), right.strip()
    # 「标准号 + 空格/下划线 + 标题」且标题不以纯数字年份开头
    m = _RE_YEAR_TAIL.match(s)
    if m:
        maybe_title = m.group("title").strip()
        # 避免把「104.4-2014」类续段误当标题；标题通常含中文或字母词
        if maybe_title and not re.match(r"^\d", maybe_title):
            s = f"{m.group('head')}{m.group('year')}".strip()
            if not title:
                title = maybe_title
    s = s.replace("—", "-").replace("–", "-").replace("/", "_")
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace(" ", "_")
    while "__" in s:
        s = s.replace("__", "_")
    return s, title


def parse_hangbiao(raw: str) -> HangbiaoId | None:
    """从目录名 / 标准号 / PDF stem 解析；失败返回 None。"""
    s, title = _strip_noise(raw)
    if not s:
        return None
    # 去掉 OCR/文件名残留括号等
    s = re.sub(r"[）)$）]+$", "", s)

    def _mk(code: str, typ: str | None, number: str, year: str, title2: str = "") -> HangbiaoId:
        return HangbiaoId(
            code.upper(),
            typ.upper() if typ else None,
            number,
            year,
            title2 or title,
            raw,
        )

    # AQ_T_6110-2012 / AQ_T_6110-18 / 可选 _标题
    m = re.match(
        r"^([A-Za-z]+)_([TZ])_(\d[\d.]*)-(\d{2,4}(?:\.\d+)*)(?:_(.+))?$",
        s,
        re.I,
    )
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5) or "")

    # 缺下划线：HJ_T339-2007
    m = re.match(
        r"^([A-Za-z]+)_([TZ])(\d[\d.]*)-(\d{2,4}(?:\.\d+)*)(?:_(.+))?$",
        s,
        re.I,
    )
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5) or "")

    # 粘连 AQT_7006-2012 / SJT_11294.20-18_标题
    m = re.match(
        r"^([A-Za-z]{2,8})([TZ])_?(\d[\d.]*)-(\d{2,4}(?:\.\d+)*)(?:_(.+))?$",
        s,
        re.I,
    )
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), m.group(4), m.group(5) or "")

    # 强制性 AQ_1017-2005
    m = re.match(
        r"^([A-Za-z]+)_(\d[\d.]*)-(\d{2,4}(?:\.\d+)*)(?:_(.+))?$",
        s,
        re.I,
    )
    if m:
        return _mk(m.group(1), None, m.group(2), m.group(3), m.group(4) or "")

    # 无年代 + 可选标题：HJ_T_173_环境... / GA_38_银行... / GB_T_1.1_国家...
    m = re.match(r"^([A-Za-z]+)_([TZ])_(\d[\d.]*)(?:_(.+))?$", s, re.I)
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), "", m.group(4) or "")
    m = re.match(r"^([A-Za-z]+)_([TZ])(\d[\d.]*)(?:_(.+))?$", s, re.I)
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), "", m.group(4) or "")
    m = re.match(r"^([A-Za-z]{2,8})([TZ])_?(\d[\d.]*)(?:_(.+))?$", s, re.I)
    if m:
        return _mk(m.group(1), m.group(2), m.group(3), "", m.group(4) or "")
    m = re.match(r"^([A-Za-z]+)_(\d[\d.]*)(?:_(.+))?$", s, re.I)
    if m:
        return _mk(m.group(1), None, m.group(2), "", m.group(3) or "")

    return None


def norm_std_id(raw: str) -> str:
    h = parse_hangbiao(raw)
    if h:
        return h.std_id
    # 兜底：旧逻辑，至少去掉 _F_ 段
    s, _ = _strip_noise(raw)
    return s or (raw or "").strip()


def prefix_bucket(raw: str) -> tuple[str, str]:
    h = parse_hangbiao(raw)
    if h:
        return h.prefix, h.bucket
    s = norm_std_id(raw)
    m = re.match(r"^([A-Za-z]+(?:_[TZ])?)", s)
    prefix = (m.group(1) if m else "OTHER").upper()
    nums = re.findall(r"(\d{2,})", s)
    bucket = (nums[0][:2] if nums else "00").zfill(2)[:2]
    return prefix, bucket


def parse_std_title(dirname: str) -> tuple[str, str]:
    """返回 (展示用 std_no, title_zh)。"""
    h = parse_hangbiao(dirname)
    if h:
        return h.std_no, h.title
    # 兼容旧：标准号 + 空格 + 标题
    m = re.match(r"^(.+?\d{4}(?:\.\d+)*)\s+(.*)$", (dirname or "").strip())
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return (dirname or "").strip(), ""
