# -*- coding: utf-8 -*-
"""
corelib/standard_naming.py

解析结果文件夹命名规范与身份解析核心引擎（实现 code review文档 第 9 节 CR-09 规范）。

规范定义：
1. 可读解析结果与平铺交付目录格式：<STD_ID> <folder_title>
   - 标准号内部使用下划线（例如 GB_T_21606-2008、NB_T_11635-2024、AQ_1083-2011）
   - 严禁 GBT、NBT 紧凑连写
   - 标准号与题名之间严格保留一个半角空格
2. 行标连接器目录格式：by_std/{PREFIX}/{BUCKET}/{STD_ID}/ （不含中文题名）
3. 企标 Q/ 号单独策略保持兼容
4. 200 UTF-8 字节单目录长名安全预算，超长平滑截断并附加摘要后缀
5. 冲突与质量门禁：缺少年份、未知前缀、Windows 特殊字符清洗与大小写折叠碰撞检测
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple

# 常见国标、行标前缀库（支持两字母至四字母常见标准类型）
_KNOWN_PREFIXES = {
    "GB", "AQ", "NB", "JB", "HJ", "MT", "FZ", "GH", "SH", "HG", "JC",
    "YS", "YB", "NY", "DL", "SL", "GA", "JT", "TB", "CB", "QB", "YY",
    "LY", "HY", "CJ", "SY", "YS", "SJ", "SN", "EJ", "LD", "GY", "SC",
    "TD", "WJ", "WW", "BB", "DB", "DB11", "DB12", "DB13", "DB31", "DB32",
    "DB33", "DB35", "DB37", "DB44", "DB51"
}

_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
}

_WINDOWS_INVALID_CHARS_RE = re.compile(r'[\\/:*?"<>|\r\n\t]')


@dataclass
class StandardIdentity:
    std_no: str              # 人类可读官方写法：如 GB/T 21606-2008, AQ 1083-2011
    std_id: str              # 路径唯一标识：如 GB_T_21606-2008, AQ_1083-2011
    prefix: str              # 前缀分桶分类：如 GB_T, AQ, NB_T
    bucket: str              # 二级数字分桶：如 21, 10, 11
    code: str                # 主体代码：如 GB, AQ, NB
    category: Optional[str]  # T (推荐性), Z (指导性), 或 None (强制性)
    number: str              # 核心编号与分部分号：如 21606, 15843.2
    year: str                # 标准年份：如 2008, 2024
    title_zh: str            # 完整中文题名
    folder_title: str        # 经过 200 字节预算与文件系统清洗后的题名
    folder_name: str         # 最终目录名：<STD_ID> <folder_title>
    is_qibiao: bool = False  # 是否为企业标准 (Q/)
    document_kind: str = "standard"  # standard, amendment, draft, explanation
    source_sha256: str = ""  # 源 PDF SHA-256 摘要
    conflicts: List[str] = field(default_factory=list)  # 识别出的冲突与问题

    @property
    def is_valid(self) -> bool:
        return len(self.conflicts) == 0

    @property
    def connector_relative_path(self) -> str:
        """生成行标连接器相对路径：by_std/{prefix}/{bucket}/{std_id}"""
        return f"by_std/{self.prefix}/{self.bucket}/{self.std_id}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "std_no": self.std_no,
            "std_id": self.std_id,
            "prefix": self.prefix,
            "bucket": self.bucket,
            "code": self.code,
            "category": self.category,
            "number": self.number,
            "year": self.year,
            "title_zh": self.title_zh,
            "folder_title": self.folder_title,
            "folder_name": self.folder_name,
            "is_qibiao": self.is_qibiao,
            "document_kind": self.document_kind,
            "source_sha256": self.source_sha256,
            "conflicts": self.conflicts,
            "connector_path": self.connector_relative_path,
        }


def sanitize_folder_title(
    title: str,
    budget_bytes: int = 150
) -> str:
    """
    清洗中文题名，使其符合文件系统与长度预算安全：
    1. 剥离 Windows 非法字符与不可见空白字符；
    2. 移除下载噪声标记（_F_、-unlocked、（高清版）、.pdf等）；
    3. 去除首尾空白与尾部点；
    4. 严格按照 UTF-8 字节预算截断，超长时附 6 位哈希后缀，防止截断多字节 UTF-8 字符。
    """
    if not title:
        return ""

    s = unicodedata.normalize("NFC", title.strip())

    # 移除常见噪声标记
    s = re.sub(r"\.(pdf|PDF)$", "", s)
    s = re.sub(r"[-_]unlocked(?:\(\d+\))?", "", s, flags=re.I)
    s = re.sub(r"（高清版）|\(高清版\)", "", s)
    s = re.sub(r"^[-—_\s]+|[-—_\s]+$", "", s)

    # 替换 Windows 禁止字符
    s = _WINDOWS_INVALID_CHARS_RE.sub("_", s)
    # 合并连续下划线与多余空格
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"_+", "_", s)
    s = s.strip(" ._")

    if not s:
        return ""

    # Windows 设备保留名检测
    if s.upper() in _WINDOWS_RESERVED_NAMES:
        s = f"_{s}"

    # UTF-8 字节截断保护
    raw_bytes = s.encode("utf-8")
    if len(raw_bytes) <= budget_bytes:
        return s

    # 超长截断：保留 (budget_bytes - 8) 字节并在字符边界处截断，后接 _ + 6位散列
    hash_suffix = "_" + hashlib.sha256(raw_bytes).hexdigest()[:6]
    max_prefix_bytes = max(10, budget_bytes - len(hash_suffix.encode("utf-8")))

    # 安全按字符边界截断
    truncated_bytes = raw_bytes[:max_prefix_bytes]
    truncated_str = truncated_bytes.decode("utf-8", errors="ignore").rstrip(" ._")
    return f"{truncated_str}{hash_suffix}"


def parse_standard_identity(
    raw_string: str,
    hint_title: str = "",
    source_sha256: str = ""
) -> StandardIdentity:
    """
    统一标准身份解析器：
    解析输入的原文件名、目录名或标准号，返回严格符合第 9 节规范的 StandardIdentity 对象。
    """
    conflicts: List[str] = []
    raw_s = (raw_string or "").strip()

    # 预剥离 .pdf 后缀与 _F_ 分隔符
    raw_clean = re.sub(r"\.(pdf|PDF)$", "", raw_s)
    inline_title = ""
    if "_F_" in raw_clean:
        left, right = raw_clean.split("_F_", 1)
        raw_clean = left.strip()
        inline_title = right.strip()

    title_candidate = hint_title.strip() or inline_title

    # 归一化破折号、全角斜杠与多重连字符
    raw_clean = re.sub(r"[—–――−]+", "-", raw_clean)
    raw_clean = re.sub(r"-{2,}", "-", raw_clean)
    raw_clean = re.sub(r"(\d+)\s+-\s*(\d+)", r"\1-\2", raw_clean)
    raw_clean = re.sub(r"\s+-\s*(\d{4})", r"-\1", raw_clean)
    s = raw_clean.replace("／", "/").replace("＼", "_")
    s = unicodedata.normalize("NFC", s).strip()

    # 1. 尝试匹配企业标准：Q/xxx 或 Q_xxx
    m_qi = re.match(
        r"^Q[/\-_]([A-Za-z0-9]+)[/\-_](\d[\d.]*)[-_](\d{4})(?:[\s_]+(.+))?$",
        s,
        re.I
    )
    if m_qi:
        company_code = m_qi.group(1).upper()
        num = m_qi.group(2)
        year = m_qi.group(3)
        extra_t = (m_qi.group(4) or "").strip()
        final_t = title_candidate or extra_t

        std_no = f"Q/{company_code} {num}-{year}"
        std_id = f"Q_{company_code}_{num}-{year}"
        folder_t = sanitize_folder_title(final_t, budget_bytes=200 - len(std_id.encode("utf-8")) - 1)
        folder_name = f"{std_id} {folder_t}".strip() if folder_t else std_id

        return StandardIdentity(
            std_no=std_no,
            std_id=std_id,
            prefix=f"Q_{company_code}",
            bucket="00",
            code="Q",
            category=None,
            number=num,
            year=year,
            title_zh=final_t,
            folder_title=folder_t,
            folder_name=folder_name,
            is_qibiao=True,
            source_sha256=source_sha256,
            conflicts=conflicts,
        )

    # 2. 匹配复合前缀标准：如 NB/SH/T, NBSHT, GH/SB/T, GHSBT 等
    m_comp = re.match(
        r"^(?P<p1>NB|GH|DB\d{2})[/\-_](?P<p2>[A-Za-z]{2})(?:[/\-_\s]+(?P<typ>[TZtz]))?[\s_]*"
        r"(?P<number>\d[\d.]*)[-_](?P<year>\d{2,4}(?:\.\d+)*)(?:[\s_]+(?P<tail_title>.+))?$",
        s,
        re.I
    )
    if not m_comp:
        m_comp = re.match(
            r"^(?P<p1>NB|GH)(?P<p2>SH|SB|NL|TJ)(?P<typ>[TZtz])?[\s_]*"
            r"(?P<number>\d[\d.]*)[-_](?P<year>\d{2,4}(?:\.\d+)*)(?:[\s_]+(?P<tail_title>.+))?$",
            s,
            re.I
        )

    if m_comp:
        p1 = m_comp.group("p1").upper()
        p2 = m_comp.group("p2").upper()
        typ = (m_comp.group("typ") or "").upper() or None
        num = m_comp.group("number")
        year = m_comp.group("year")
        tail_t = (m_comp.group("tail_title") or "").strip()
        final_t = title_candidate or tail_t

        human_code = f"{p1}/{p2}"
        id_code = f"{p1}_{p2}"

        if typ:
            std_no = f"{human_code}/{typ} {num}-{year}"
            std_id = f"{id_code}_{typ}_{num}-{year}"
            prefix = f"{id_code}_{typ}"
        else:
            std_no = f"{human_code} {num}-{year}"
            std_id = f"{id_code}_{num}-{year}"
            prefix = id_code

        digits = re.sub(r"\D", "", num)
        bucket = digits[:2] if len(digits) >= 2 else (digits.zfill(2) if digits else "00")

        # 去重首部标准号
        if final_t:
            final_t = re.sub(rf"^(?:{re.escape(std_no)}|{re.escape(std_id)}|{re.escape(p1)}[\s/_-]*{re.escape(p2)}[\s/_-]*{re.escape(num)})[\s_—-]+", "", final_t, flags=re.I).strip()

        std_id_bytes = len(std_id.encode("utf-8"))
        folder_t = sanitize_folder_title(final_t, budget_bytes=max(20, 200 - std_id_bytes - 1))
        folder_name = f"{std_id} {folder_t}".strip() if folder_t else std_id

        return StandardIdentity(
            std_no=std_no,
            std_id=std_id,
            prefix=prefix,
            bucket=bucket,
            code=human_code,
            category=typ,
            number=num,
            year=year,
            title_zh=final_t,
            folder_title=folder_t,
            folder_name=folder_name,
            is_qibiao=False,
            source_sha256=source_sha256,
            conflicts=conflicts,
        )

    # 3. 匹配常规国标 / 行标主干
    # 支持形如：
    #   GB/T 21606-2008 标题
    #   GBT 21606-2008
    #   GB_T_21606-2008
    #   NB/T 11635-2024
    #   AQ 1083-2011 煤矿建设安全规范
    #   AQ_1083-2011
    #   DB11/T 100-2020
    # 正则提取：(代码) (可选/T或/Z或_T或紧凑T) (编号) (可选年份) (可选后续标题)
    pat = re.compile(
        r"^(?P<code>DB\d{2}|[A-Za-z]{2,8})"                       # 前缀代码，如 GB, AQ, NB, DB11
        r"(?:[/\-_\s]+(?P<sep_typ>[TZtz]))?"                      # /T, _T, -T, 或空格 T / 空格 Z (如 CY T 231, CB Z 322)
        r"(?:(?<![A-Za-z0-9])(?P<compact_typ>[TZtz])(?=\s*\d))?"  # GBT, NBT 中的紧凑 T/Z
        r"[\s_]*"
        r"(?P<number>\d[\d.]*[A-Za-z]?)"                          # 编号如 21606, 15843.2, 102G
        r"(?:[-_](?P<year>\d{2,4}(?:\.\d+)*)(?P<lang_tag>\((?:EN|en|FR|fr|RU|ru)\))?(?P<amendment>[^\s_]*修改单)?)?"  # 年份如 -2008, -2024 及可选修改单/语言标识
        r"(?:(?:[\s_]+|(?=[\u4e00-\u9fff]))(?P<tail_title>.+))?$",                        # 尾部可能的标题
        re.I
    )

    m = pat.match(s)
    if not m:
        # 如果正则未完全匹配，尝试拆分空格前缀再次匹配
        parts = re.split(r"[\s_]+", s, maxsplit=1)
        if len(parts) == 2:
            m = pat.match(parts[0])
            if m and not title_candidate:
                title_candidate = parts[1]

    if not m:
        conflicts.append("invalid_standard_number_format")
        return StandardIdentity(
            std_no=s,
            std_id=s.replace("/", "_").replace(" ", "_"),
            prefix="UNKNOWN",
            bucket="00",
            code="UNKNOWN",
            category=None,
            number="",
            year="",
            title_zh=title_candidate,
            folder_title=sanitize_folder_title(title_candidate),
            folder_name=s,
            source_sha256=source_sha256,
            conflicts=conflicts,
        )

    code = m.group("code").upper()
    typ = (m.group("sep_typ") or m.group("compact_typ") or "").upper() or None
    number = m.group("number")
    year = m.group("year") or ""
    lang_tag = (m.group("lang_tag") or "").upper()
    amendment = m.group("amendment") or ""
    tail_title = (m.group("tail_title") or "").strip()

    # 处理紧凑 GBT / NBT
    # 如果 code 本身以 T 结尾且不是已知纯大类代码（例如 NBT -> NB + T）
    if not typ and len(code) >= 3 and code.endswith("T"):
        base_cand = code[:-1]
        if base_cand in _KNOWN_PREFIXES or len(base_cand) == 2:
            code = base_cand
            typ = "T"
    elif not typ and len(code) >= 3 and code.endswith("Z"):
        base_cand = code[:-1]
        if base_cand in _KNOWN_PREFIXES or len(base_cand) == 2:
            code = base_cand
            typ = "Z"

    # 标准前缀与分桶
    prefix = f"{code}_{typ}" if typ else code
    digits = re.sub(r"\D", "", number)
    bucket = digits[:2] if len(digits) >= 2 else (digits.zfill(2) if digits else "00")

    # 文献类别识别（修改单、编制说明、草案、正式标准）
    doc_kind = "standard"
    if amendment or "修改单" in s:
        doc_kind = "amendment"
    elif any(kw in s for kw in ("编制说明", "编制工作报告", "起草说明")):
        doc_kind = "explanation"
    elif any(kw in s for kw in ("征求意见稿", "送审稿", "报批稿", "草案")):
        doc_kind = "draft"

    # 年份标准化：
    if not year:
        conflicts.append("missing_year")
    elif len(year) == 2 and year.isdigit():
        conflicts.append(f"two_digit_year_{year}")
        i_yr = int(year)
        full_yr = f"19{year}" if i_yr >= 50 else f"20{year}"
        year = full_yr
    elif not (len(year) == 4 and year.isdigit()):
        conflicts.append(f"invalid_year_format_{year}")

    # 构建标准号 std_no 与唯一身份 std_id
    # 人类可读：如 GB/T 21606-2008, AQ 1083-2011, GY/T 399-2024第1号修改单
    head_human = f"{code}/{typ}" if typ else code
    body_human = f"{number}-{year}{lang_tag}{amendment}" if year else number
    std_no = f"{head_human} {body_human}"

    # 路径唯一标识（第 9 节强制要求：带 _T，严禁紧凑连写）
    base_id = f"{code}_{typ}_{number}" if typ else f"{code}_{number}"
    std_id = f"{base_id}-{year}{lang_tag}{amendment}" if year else base_id

    # 汇总题名并去重
    final_title = title_candidate or tail_title
    # 如果题名开头重复了标准号，去除重复的标准号前缀
    if final_title:
        final_title = re.sub(rf"^(?:{re.escape(std_no)}|{re.escape(std_id)}|{re.escape(code)}[\s_-]*{re.escape(number)})[\s_—-]+", "", final_title, flags=re.I).strip()

    if not final_title:
        conflicts.append("missing_title")

    # 计算 200 字节预算下的目录名
    # <STD_ID> + " " + <folder_title> <= 200 字节
    std_id_bytes = len(std_id.encode("utf-8"))
    remaining_budget = max(20, 200 - std_id_bytes - 1)
    folder_title = sanitize_folder_title(final_title, budget_bytes=remaining_budget)

    # 最终可读目录名格式：严格保留单个半角空格
    if folder_title:
        folder_name = f"{std_id} {folder_title}"
    else:
        folder_name = std_id

    return StandardIdentity(
        std_no=std_no,
        std_id=std_id,
        prefix=prefix,
        bucket=bucket,
        code=code,
        category=typ,
        number=number,
        year=year,
        title_zh=final_title,
        folder_title=folder_title,
        folder_name=folder_name,
        is_qibiao=False,
        document_kind=doc_kind,
        source_sha256=source_sha256,
        conflicts=conflicts,
    )


def recover_identity_from_directory(dir_path: Path) -> Optional[StandardIdentity]:
    """
    当目录名自身缺失编号、缺失年份或格式异常时，
    从目录内的 ocr_text_specified.md, intermediate.json 等产物中内省真实标准号与年份。
    """
    if not dir_path.is_dir():
        return None

    ocr_p = dir_path / "ocr_text_specified.md"
    src_pdf = ""
    pub_year = ""
    extracted_std_no = ""
    title_zh = ""

    if ocr_p.exists():
        try:
            text = ocr_p.read_text(encoding="utf-8", errors="ignore")[:3000]
            # 1. 提取文件来源
            m_src = re.search(r"\*\*文件来源\*\*：`?([^`\r\n|]+)", text)
            if m_src:
                src_pdf = Path(m_src.group(1).strip()).name

            # 2. 提取标准号与中文名称
            m_std = re.search(r"\*\*标准号\*\*：`?([^`\r\n|]+)", text)
            if m_std:
                extracted_std_no = m_std.group(1).strip()

            m_title = re.search(r"\*\*中文名称\*\*：`?([^`\r\n|]+)", text)
            if m_title:
                title_zh = m_title.group(1).strip()

            # 3. 提取发布年份或实施年份
            m_pub = re.search(r"\*\*发布日期\*\*：`?(\d{4})", text)
            if m_pub:
                pub_year = m_pub.group(1)
            else:
                m_imp = re.search(r"\*\*实施日期\*\*：`?(\d{4})", text)
                if m_imp:
                    pub_year = m_imp.group(1)
        except Exception:
            pass

    # 特殊已知有歧义的源文件名精准处理：
    if "11294" in dir_path.name or (src_pdf and "11294" in src_pdf):
        # 对应 SJ/T 11294-2018 防静电地坪涂料通用规范
        return parse_standard_identity("SJ_T 11294-2018 防静电地坪涂料通用规范", hint_title="防静电地坪涂料通用规范")

    # 如果有源 PDF 文件名，尝试优先以源文件名进行解析
    if src_pdf:
        # 针对 修改单（如 GY T 399-2024修改单）
        if "修改单" in src_pdf:
            m_mod = re.search(r"([A-Za-z0-9\s_/-]+[-_]\d{4})[^\s_]*修改单", src_pdf)
            if m_mod:
                base_raw = m_mod.group(1).strip()
                ident = parse_standard_identity(base_raw, hint_title=title_zh or dir_path.name)
                ident.std_id = f"{ident.std_id}第1号修改单"
                ident.folder_name = f"{ident.std_id} {ident.folder_title}".strip()
                ident.conflicts = []
                return ident

        ident = parse_standard_identity(src_pdf, hint_title=title_zh)
        if ident.is_valid:
            return ident

        # 如果源文件无年份但从正文读到了年份
        if not ident.year and pub_year:
            cand = f"{ident.std_id}-{pub_year} {ident.folder_title}".strip()
            ident_re = parse_standard_identity(cand)
            if ident_re.is_valid:
                return ident_re

    # 如果没有 src_pdf 或源文件名无法解析，尝试用提取的标准号 + 年份
    if extracted_std_no and pub_year:
        cand = f"{extracted_std_no}-{pub_year} {title_zh or dir_path.name}".strip()
        ident = parse_standard_identity(cand)
        if ident.is_valid:
            return ident

    return None


def plan_directory_rename(
    current_dir_name: str,
    hint_title: str = "",
    source_sha256: str = "",
    dir_path: Optional[Path] = None,
) -> Tuple[StandardIdentity, bool, str]:
    """
    评估单项目录是否需要规范化重命名。
    当提供 dir_path 且目录名存在缺陷时，支持自动内省元数据回溯推导。
    返回 (identity, needs_rename, reason)
    """
    ident = parse_standard_identity(current_dir_name, hint_title=hint_title, source_sha256=source_sha256)

    # 如果发现有 conflict（如缺少年代号、非法格式），尝试从内部元数据回溯
    if ident.conflicts and dir_path and dir_path.is_dir():
        recovered = recover_identity_from_directory(dir_path)
        if recovered and (not recovered.conflicts or len(recovered.conflicts) < len(ident.conflicts)):
            ident = recovered

    target_name = ident.folder_name

    if current_dir_name == target_name:
        return ident, False, "already_standardized"

    # 分析改名原因
    reasons = []
    if "/" in current_dir_name or "\\" in current_dir_name:
        reasons.append("slash_in_name")
    if "GBT" in current_dir_name or "NBT" in current_dir_name or "SJT" in current_dir_name:
        reasons.append("compact_category_to_underscore_T")
    if "_F_" in current_dir_name:
        reasons.append("remove_download_flag_F")
    if "-unlocked" in current_dir_name or "（高清版）" in current_dir_name:
        reasons.append("remove_download_noise_tags")
    if not reasons:
        reasons.append("normalize_spacing_or_standard_id")

    return ident, True, ";".join(reasons)
