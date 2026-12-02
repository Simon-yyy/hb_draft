# -*- coding: utf-8 -*-
"""
corelib/standard_metadata.py

遵循《国标与行标七大资产三层核查及规范化修复方案》第 5.1 节：
实现独立、权威的元数据提取、机构角色分离与页首元数据卡片渲染引擎。

核心军规：
1. 机构角色绝对物理隔离：严禁将“组织制订单位”冒充为“提出单位”；原件无明确提出的字段留空。
2. 标准号与题名权威锚定：剔除 _F_、doc_id 杂质；严禁用“中华人民共和国国家...标准”等文件类别冒充标准名称。
3. 未标注规范化：原件未标注分类号的如实标注“原件未标注”，严禁编造或无区分地写“暂无”。
4. 来源与流水线处理信息单独分区，与标准固有法定元数据清晰隔离。
"""

import re
import copy
from pathlib import Path

# 文件类别与出版社黑名单（严禁当成标准题名）
CATEGORY_TITLES = {
    "中华人民共和国国家标准",
    "中华人民共和国国家生态环境标准",
    "中华人民共和国环境保护行业标准",
    "中华人民共和国行业标准",
    "国家标准",
    "行业标准",
    "企业标准",
    "生态环境标准",
    "中国标准出版社",
    "中国标准出版社出版",
    "中国计划出版社",
    "中国质检出版社",
    "中国建筑工业出版社",
    "人民卫生出版社",
    "中华人民共和",
    "中华人民共和国",
    "封面",
    "前言",
    "目次",
    "目录",
}

EMPTY_VALUES = {"", "暂无", "无", "XXXX-XX-XX", "未识别", "null", "None"}


def is_invalid_title(t: str) -> bool:
    if not t:
        return True
    t = t.strip()
    if len(t) <= 2 or t in CATEGORY_TITLES or t.startswith("中华人民共和"):
        return True
    if any(kw in t for kw in ("出版社", "国家标准", "行业标准", "生态环境标准")):
        return True
    return False


def clean_cell(val):
    if val is None:
        return ""
    if isinstance(val, (list, tuple)):
        return "、".join(str(x) for x in val)
    return str(val).strip()


def parse_standard_identity(data: dict, doc_dir=None):
    """从原始元数据、源文件名称与目录名中解析真实标准号与标题，统一调用 standard_naming 规范引擎"""
    from corelib.standard_naming import parse_standard_identity as naming_parse

    meta = data.get("meta") or {}
    raw_sn = str(meta.get("standard_number") or meta.get("std_no") or "").strip()
    raw_title = str(meta.get("title") or "").strip()
    replaced_sn = str(meta.get("replaced_standard_number") or meta.get("replaces") or "").strip()
    source_file = str(data.get("source_file") or meta.get("source_file") or "")
    dir_name = Path(doc_dir).name if doc_dir else ""

    # CR-09 证据优先级：优先正文/封面 OCR 识别，次选文件名与目录名
    candidates = []
    if raw_sn:
        candidates.append(("cover_evidence", f"{raw_sn} {raw_title}".strip() if raw_title else raw_sn))
    if source_file:
        candidates.append(("source_file", Path(source_file).name))
    if dir_name:
        candidates.append(("dir_name", dir_name))

    std_no = ""
    title = ""
    conflicts = []

    # 1. 优先使用统一规范引擎 parse_standard_identity 解析
    for src_type, cand in candidates:
        if not cand:
            continue
        try:
            ident = naming_parse(cand, hint_title=raw_title)
            if ident.std_no and "UNKNOWN" not in ident.prefix and re.search(r"\d", ident.std_no):
                # 排除误把「被代替版本」写成本版
                if replaced_sn and ident.std_no.replace(" ", "") == replaced_sn.replace(" ", ""):
                    conflicts.append(f"candidate_{ident.std_no}_matches_replaced_version")
                    continue
                if not std_no:
                    std_no = ident.std_no
                    if ident.title_zh and not is_invalid_title(ident.title_zh):
                        title = ident.title_zh
                elif ident.std_no != std_no:
                    conflicts.append(f"{src_type}_declared_{ident.std_no}_differs_from_{std_no}")
        except Exception:
            pass

    # 2. 如果标准号仍未抽到，走备用正则
    if not std_no or not re.search(r"\d", std_no):
        for src_type, cand in candidates:
            if not cand:
                continue
            cand_clean = cand.replace(".pdf", "").replace(".PDF", "")
            m = re.match(
                r"^([A-Za-z]{1,5}(?:[_\s/][A-Za-z])?[\s_]*\d+(?:\.\d+)*(?:[-—_]\d{4})?)(?:_F_|\s+)(.*)$",
                cand_clean,
                re.IGNORECASE,
            )
            if m:
                extracted_sn = m.group(1).strip()
                extracted_title = m.group(2).strip().replace("_", " ")
                if not std_no and extracted_sn and re.search(r"\d", extracted_sn):
                    std_no = extracted_sn
                if not title and not is_invalid_title(extracted_title):
                    title = extracted_title
                if std_no and title:
                    break

    # 3. 校验并净化标题：严禁用文件类别或出版社当题名
    if is_invalid_title(title):
        if not is_invalid_title(raw_title):
            title = raw_title
        elif dir_name and " " in dir_name:
            cand_t = dir_name.split(" ", 1)[1].strip()
            if not is_invalid_title(cand_t):
                title = cand_t
        elif source_file and ("_F_" in source_file or " " in Path(source_file).stem):
            stem = Path(source_file).stem
            parts = stem.split("_F_") if "_F_" in stem else stem.split(" ", 1)
            if len(parts) > 1 and not is_invalid_title(parts[1]):
                title = parts[1].replace("_", " ").strip()

    # 4. 规范化空白与连字符
    if std_no:
        std_no = re.sub(r"\s+", " ", std_no).strip()

    if conflicts and isinstance(data.get("meta"), dict):
        data["meta"]["identity_conflicts"] = conflicts
        data["meta"]["identity_conflict"] = True

    return std_no, title


def extract_foreword_roles(foreword_text: str) -> dict:
    """
    深度穿透前言与说明段落，严格分离四大机构角色：
    - organizing_org: 组织制订单位 (严禁冒充为提出单位)
    - proposing_org: 提出单位 (原件明确提出才填)
    - approving_org: 批准单位
    - interpreting_org: 解释单位
    - technical_committee: 归口单位
    - drafting_units: 起草单位
    - drafters: 起草人
    """
    roles = {
        "organizing_org": "",
        "proposing_org": "",
        "approving_org": "",
        "interpreting_org": "",
        "technical_committee": "",
        "drafting_units": [],
        "drafters": [],
        "publish_date": "",
        "implement_date": "",
    }
    if not foreword_text:
        return roles

    text = foreword_text

    # 1. 组织制订单位 (如：本标准由生态环境部生态环境监测司、法规与标准司组织制订。)
    m_org = re.search(r"(?:由|经)(.+?)(?:组织制订|组织编制|负责组织制订|组织起草)", text)
    if m_org:
        roles["organizing_org"] = m_org.group(1).strip("本标准由本文件由由 ").strip()

    # 2. 提出单位 (只有明确“由...提出”，且没有与“组织制订”混在同一句时)
    m_prop = re.search(r"(?:本文件|本标准)?由(.+?)提出(?![^。]*?组织制订)", text)
    if m_prop:
        cand_prop = m_prop.group(1).strip()
        # 排除包含“组织制订”的情况
        if "组织制订" not in cand_prop:
            roles["proposing_org"] = cand_prop

    # 3. 归口单位
    m_gov = re.search(r"(?:本文件|本标准)?由(.+?)归口", text)
    if m_gov:
        roles["technical_committee"] = m_gov.group(1).strip()

    # 4. 批准单位与批准日期
    m_app = re.search(r"(.+?)(?:于)?(\d{4}年\d{1,2}月\d{1,2}日)?批准", text)
    if m_app:
        roles["approving_org"] = m_app.group(1).strip("本标准本文件由 ").strip()
        if m_app.group(2) and not roles["publish_date"]:
            d_str = m_app.group(2)
            roles["publish_date"] = re.sub(r"[年月]", "-", d_str).replace("日", "")

    # 5. 解释单位
    m_interp = re.search(r"(?:本文件|本标准)?由(.+?)解释", text)
    if m_interp:
        roles["interpreting_org"] = m_interp.group(1).strip()

    # 6. 起草单位
    m_units = re.search(r"(?:主要起草单位|起草单位|负责起草单位)[：:](.+?)(?:。|\n\n|$)", text, re.DOTALL)
    if m_units:
        raw_u = m_units.group(1).strip()
        units = [u.strip() for u in re.split(r"[、，,\n]", raw_u) if u.strip() and u.strip() not in ("本标准", "本文件")]
        roles["drafting_units"] = units

    # 7. 起草人
    m_people = re.search(r"(?:主要起草人|起草人)[：:](.+?)(?:。|\n\n|$)", text, re.DOTALL)
    if m_people:
        raw_p = m_people.group(1).strip()
        people = [p.strip() for p in re.split(r"[、，,\n]", raw_p) if p.strip()]
        roles["drafters"] = people

    # 8. 实施日期
    m_impl = re.search(r"自(\d{4}年\d{1,2}月\d{1,2}日)起实施", text)
    if m_impl:
        roles["implement_date"] = re.sub(r"[年月]", "-", m_impl.group(1)).replace("日", "")

    return roles


def resolve_standard_metadata(data: dict, doc_dir=None) -> dict:
    """统一解析并构建标准元数据实体对象，支持逐字段证据追溯"""
    meta = copy.deepcopy(data.get("meta") or {})
    raw_sn = str(meta.get("standard_number") or meta.get("std_no") or "").strip()
    raw_title = str(meta.get("title") or "").strip()
    std_no, title = parse_standard_identity(data, doc_dir)

    # 收集前言和说明段落文本
    sections = data.get("sections") or []
    foreword_texts = []
    for s in sections:
        s_title = str(s.get("title") or "")
        s_id = str(s.get("id") or "")
        if s_id == "foreword" or any(kw in s_title for kw in ("前言", "引言", "说明")):
            if s.get("text"):
                foreword_texts.append(str(s["text"]))
    
    fw_roles = extract_foreword_roles("\n\n".join(foreword_texts))

    # 整合元数据
    meta["standard_number"] = std_no
    meta["title"] = title
    meta["english_title"] = meta.get("english_title") or meta.get("title_en") or ""
    
    # 机构角色
    meta["issuing_org"] = meta.get("issuing_org") or meta.get("publish_unit") or ""
    # 特别保护：如果是生态环境标准且无明确发布机构，生态环境部发布
    if std_no.startswith("HJ") and not meta["issuing_org"]:
        meta["issuing_org"] = "生态环境部"

    meta["organizing_org"] = fw_roles.get("organizing_org") or meta.get("organizing_org") or ""
    meta["proposing_org"] = fw_roles.get("proposing_org") or meta.get("proposing_org") or ""
    meta["approving_org"] = fw_roles.get("approving_org") or meta.get("approving_org") or ""
    meta["interpreting_org"] = fw_roles.get("interpreting_org") or meta.get("interpreting_org") or ""
    meta["technical_committee"] = fw_roles.get("technical_committee") or meta.get("technical_committee") or ""

    # 起草单位与起草人
    if fw_roles.get("drafting_units") and not meta.get("drafting_units"):
        meta["drafting_units"] = fw_roles["drafting_units"]
    if fw_roles.get("drafters") and not meta.get("drafters"):
        meta["drafters"] = fw_roles["drafters"]

    # 日期
    if fw_roles.get("publish_date") and (not meta.get("publish_date") or meta.get("publish_date") in EMPTY_VALUES):
        meta["publish_date"] = fw_roles["publish_date"]
    if fw_roles.get("implement_date") and (not meta.get("implement_date") or meta.get("implement_date") in EMPTY_VALUES):
        meta["implement_date"] = fw_roles["implement_date"]

    # 分类号规范
    meta["ics"] = meta.get("ics") or ""
    meta["ccs"] = meta.get("ccs") or ""

    # 逐字段来源、提取方式与校核状态追溯
    meta["_field_provenance"] = {
        "standard_number": {
            "raw": raw_sn,
            "normalized": std_no,
            "source": "filename_or_meta_anchor",
            "status": "resolved" if std_no else "source_missing"
        },
        "title": {
            "raw": raw_title,
            "normalized": title,
            "source": "filename_or_meta_anchor",
            "status": "resolved" if title else "source_missing"
        },
        "issuing_org": {
            "normalized": meta.get("issuing_org", ""),
            "status": "resolved" if meta.get("issuing_org") else "source_unspecified"
        },
        "proposing_org": {
            "normalized": meta.get("proposing_org", ""),
            "status": "resolved" if meta.get("proposing_org") else "source_unspecified"
        },
        "technical_committee": {
            "normalized": meta.get("technical_committee", ""),
            "status": "resolved" if meta.get("technical_committee") else "source_unspecified"
        },
        "drafting_units": {
            "count": len(meta.get("drafting_units", [])),
            "status": "resolved" if meta.get("drafting_units") else "source_unspecified"
        },
        "drafters": {
            "count": len(meta.get("drafters", [])),
            "status": "resolved" if meta.get("drafters") else "source_unspecified"
        }
    }

    return meta


def render_metadata_card(meta: dict, doc_info: dict = None) -> str:
    """
    按照规范指南第 5.1 节要求渲染规范的页首 Markdown 引用卡片
    - 呈现标准核心元数据
    - 机构角色严格独立呈现
    - 来源与流水线处理信息单独分区
    """
    std_no = meta.get("standard_number", "")
    title = meta.get("title", "")
    eng_title = meta.get("english_title", "")

    lines = [
        f"# {std_no} {title}".strip(),
        "",
        "> **标准核心元数据**",
        f"> **标准号**：`{std_no}`  ",
        f"> **中文名称**：{title}  ",
    ]
    if eng_title:
        lines.append(f"> **英文名称**：{eng_title}  ")

    # 分类号 (原件未标注如实提示)
    ics_val = meta.get("ics")
    ccs_val = meta.get("ccs")
    if ics_val or ccs_val:
        cat_str = f"{ics_val or '原件未标注'} ｜ **CCS**：{ccs_val or '原件未标注'}"
        lines.append(f"> **ICS**：{cat_str}  ")
    else:
        lines.append("> **ICS / CCS**：原件未标注  ")

    # 日期
    pub_d = meta.get("publish_date") or "原件未标注"
    imp_d = meta.get("implement_date") or "原件未标注"
    lines.append(f"> **发布日期**：`{pub_d}` ｜ **实施日期**：`{imp_d}`  ")

    # 起草单位 (完整保留，不粗暴截断)
    units = meta.get("drafting_units") or []
    if units:
        u_str = "、".join(str(u) for u in units) if isinstance(units, (list, tuple)) else str(units)
        lines.append(f"> **主要起草单位**：{u_str}  ")

    # 机构角色分立 (绝对不混淆)
    role_lines = []
    if meta.get("issuing_org"):
        role_lines.append(f"> **发布机构**：{meta['issuing_org']}  ")
    if meta.get("organizing_org"):
        role_lines.append(f"> **组织制订单位**：{meta['organizing_org']}  ")
    if meta.get("proposing_org"):
        role_lines.append(f"> **提出单位**：{meta['proposing_org']}  ")
    if meta.get("technical_committee"):
        role_lines.append(f"> **归口单位**：{meta['technical_committee']}  ")
    if meta.get("approving_org"):
        role_lines.append(f"> **批准单位**：{meta['approving_org']}  ")
    if meta.get("interpreting_org"):
        role_lines.append(f"> **解释单位**：{meta['interpreting_org']}  ")

    drafters = meta.get("drafters") or []
    if drafters:
        d_str = "、".join(drafters[:15]) if isinstance(drafters, list) else str(drafters)
        role_lines.append(f"> **主要起草人**：{d_str}  ")

    if role_lines:
        lines.append(">")
        lines.append("> ---")
        lines.append(">")
        lines.extend(role_lines)

    # 来源与处理信息分区
    if doc_info:
        lines.append(">")
        lines.append("> ---")
        lines.append(">")
        src_file = doc_info.get("source_file") or doc_info.get("pdf_name") or ""
        pages = doc_info.get("pages") or ""
        p_time = doc_info.get("parsed_at") or ""
        src_parts = []
        if src_file:
            src_parts.append(f"**文件来源**：`{src_file}`")
        if pages:
            src_parts.append(f"**页数**：{pages}")
        if p_time:
            src_parts.append(f"**解析时间**：{p_time}")
        if src_parts:
            lines.append(f"> {' ｜ '.join(src_parts)}")

    lines.append("")
    return "\n".join(lines)
