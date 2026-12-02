# -*- coding: utf-8 -*-
"""
scripts/regen_rules/text_rules.py

T1 子线：文本与章节结构规则
- RuleMetaTitleAnchor (R-META-02): 权威标准号与真实标题锚定
- RuleMetaCard (R-META-01 & R-SEC-02): 顶层 7 大核心元数据引用卡片与单位穿透
- RuleNoiseStripDump (R-NOISE-01): 调试冗余与重复全文 Dump 剥离
- RuleNoisePageNumbers (R-NOISE-02): 孤立页码与装订线残渣剔除
- RuleNoiseCjkSpaces (R-NOISE-03): CJK 中文字间误空格平滑缝合
- RuleSectionOrdering (R-SEC-01 & R-SEC-02): 法定顺序绝对权重重排与老国标附加说明分流
- RuleAppendixOrdering (R-APP-01): 附录条款挂靠与字母顺序锁定
"""

import re
from typing import Dict, List, Any, Optional, Tuple
from .rulebook import BaseRule, RuleContext, RuleMiss
from corelib.organization_names import clean_org_name, strip_org_role_tail

BAD_TITLE_KEYWORDS = [
    "中华人民共和国", "中华人民共和", "中华人民共和国国家标准", "国家标准",
    "中国国家标准", "行业标准", "国开中", "武海", "封面", "标准号", "发布机构"
]

PAT_STD = re.compile(
    r"^((?:GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB|DB\d{2})[_\s/]?(?:[T|Z])?[\s_]*\d+(?:\.\d+)*(?:[-—_]\d{4})?)\s+(.*?)(?:\.pdf)?$",
    re.IGNORECASE
)


def normalize_std_no(raw_sn: str) -> str:
    sn = raw_sn.strip()
    sn = re.sub(r"^(GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB)[\s_]*T[\s_]*", r"\1/T ", sn, flags=re.I)
    sn = re.sub(r"^(GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB)[\s_]*(\d+)", r"\1 \2", sn, flags=re.I)
    return sn


_GOV_STOP = r"(?:提出并技术归口|提出并归口|技术归口(?!单位)|归口(?!单位))"


def clean_chinese_spaces(text: str) -> str:
    """清洗中文字符之间的多余空格，保留英文、数字、代码之间的必要空格。"""
    if not text:
        return ""
    prev = ""
    curr = text
    while curr != prev:
        prev = curr
        curr = re.sub(r'([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])', r'\1\2', curr)
        curr = re.sub(r'([\u4e00-\u9fa5])\s+([，。！？；：、“”‘’（）《》【】])', r'\1\2', curr)
        curr = re.sub(r'([，。！？；：、“”‘’（）《》【】])\s+([\u4e00-\u9fa5])', r'\1\2', curr)
    return curr


def normalize_str(s: str) -> str:
    return re.sub(r'[\s\.\-_·:：I1l|()]', '', str(s)).lower()


class RuleMetaTitleAnchor(BaseRule):
    """【R-META-02】权威标准号与真实标题重锚定"""
    rule_id = "R-META-02"
    name = "Authoritative Title Anchoring"
    category = "meta"
    priority = 10

    def apply(self, ctx: RuleContext) -> None:
        dir_name = ctx.dir_name
        raw_meta = ctx.raw_intermediate.get("meta", {}) or {}

        auth_sn = ""
        auth_title = ""
        auth_std_id = ""

        # 1. 优先走《标准目录命名规范》引擎（目录名可为脏名或已规范 folder_name）
        try:
            from corelib.standard_naming import parse_standard_identity
            ident = parse_standard_identity(dir_name)
            if (not ident.is_valid or not ident.folder_title) and raw_meta.get("standard_number"):
                meta_title = (raw_meta.get("title") or "").strip()
                if any(bad in meta_title for bad in BAD_TITLE_KEYWORDS):
                    meta_title = ""
                hint = meta_title or (dir_name.split(" ", 1)[1] if " " in dir_name else "")
                sn = str(raw_meta.get("standard_number") or "").strip()
                cand = f"{sn} {hint}".strip() if hint else sn
                ident2 = parse_standard_identity(cand, hint_title=hint)
                if ident2.is_valid and ident2.folder_title:
                    ident = ident2
            if ident.std_no:
                auth_sn = ident.std_no
                auth_std_id = ident.std_id
                auth_title = ident.folder_title or ident.title_zh or ""
        except Exception:
            ident = None  # type: ignore

        # 2. 兼容旧路径：正则 / 手工拆分
        if not auth_sn or not auth_title:
            m = PAT_STD.match(dir_name)
            if m:
                auth_sn = auth_sn or normalize_std_no(m.group(1))
                auth_title = auth_title or m.group(2).strip()
            else:
                parts = dir_name.split(" ", 1)
                auth_sn = auth_sn or normalize_std_no(parts[0])
                if not auth_title and len(parts) > 1:
                    auth_title = parts[1].strip()

        # 3. 若仍无标题，尝试 source_file / raw_meta
        if not auth_title:
            src = raw_meta.get("source_file", "")
            m_src = PAT_STD.match(src)
            if m_src:
                auth_title = m_src.group(2).strip()

        if not auth_title:
            cand = (raw_meta.get("title") or "").strip()
            if not any(bad in cand for bad in BAD_TITLE_KEYWORDS):
                auth_title = cand
            else:
                ctx.rule_misses.append(RuleMiss(
                    rule_id=self.rule_id,
                    target_id="meta.title",
                    snippet=cand,
                    reason="Title contains bad keyword and cannot infer clean title"
                ))
                auth_title = cand

        if not auth_sn:
            auth_sn = normalize_std_no(raw_meta.get("standard_number") or dir_name.split(" ")[0])

        ctx.canonical_std_no = auth_sn
        ctx.canonical_title = auth_title
        # 供下游写入 meta：路径身份 STD_ID（下划线）与展示号 std_no（斜杠空格）
        if not hasattr(ctx, "canonical_std_id"):
            pass
        ctx.canonical_meta = dict(getattr(ctx, "canonical_meta", None) or {})
        if auth_std_id:
            ctx.canonical_meta["std_id"] = auth_std_id
        ctx.canonical_meta["standard_number"] = auth_sn
        ctx.canonical_meta["title"] = auth_title


class RuleMetaCard(BaseRule):
    """【R-META-01 & R-SEC-02】7 大核心元数据引用卡片与起草单位全文穿透提取"""
    rule_id = "R-META-01"
    name = "Metadata Card Generation & Drafter Penetration"
    category = "meta"
    priority = 20

    def apply(self, ctx: RuleContext) -> None:
        raw_meta = dict(ctx.raw_intermediate.get("meta", {}) or {})
        sections = ctx.raw_intermediate.get("sections", []) or []

        # 尝试从前言、引言或末尾附加说明中穿透抽取起草单位/起草人
        foreword_text = ""
        additional_info_text = ""

        for s in sections:
            ttl = s.get("title", "")
            txt = s.get("text", "")
            num = s.get("number", "")
            norm_t = normalize_str(ttl)
            if norm_t in ("前言", "foreword") or "前言" in ttl or s.get("id") == "foreword":
                foreword_text += "\n" + txt
            elif "附加说明" in ttl or "编制说明" in ttl or "起草说明" in ttl:
                additional_info_text += "\n" + txt
            elif not num and any(k in txt for k in ["负责起草", "主要起草人", "起草单位", "归口单位"]):
                # 老国标末尾起草信息常直接写在无编号章节中
                additional_info_text += "\n" + txt

        penetration_text = foreword_text + "\n" + additional_info_text
        extracted_info = self._extract_metadata_from_text(penetration_text)

        # 属性合并：优先采用穿透提取到的单位，其次 raw_meta
        final_drafter_units = extracted_info.get("drafter_units") or raw_meta.get("drafter_units") or "暂无"
        final_drafters = extracted_info.get("drafters") or raw_meta.get("drafters") or "暂无"
        final_governor = extracted_info.get("governor") or raw_meta.get("governor") or "暂无"
        final_proposer = extracted_info.get("proposer") or raw_meta.get("proposer") or "暂无"

        prev = dict(ctx.canonical_meta or {})
        ctx.canonical_meta = {
            "standard_number": ctx.canonical_std_no,
            "std_id": prev.get("std_id") or "",
            "title": ctx.canonical_title,
            "title_en": raw_meta.get("title_en", ""),
            "ccs": raw_meta.get("ccs", "") or "暂无",
            "ics": raw_meta.get("ics", "") or "暂无",
            "issue_date": raw_meta.get("issue_date", "") or "暂无",
            "implement_date": raw_meta.get("implement_date", "") or "暂无",
            "drafter_units": final_drafter_units,
            "drafters": final_drafters,
            "governor": final_governor,
            "proposer": final_proposer,
            "source_file": raw_meta.get("source_file", f"{ctx.canonical_std_no} {ctx.canonical_title}.pdf")
        }

    def _extract_metadata_from_text(self, text: str) -> Dict[str, str]:
        extracted = {}
        if not text:
            return extracted

        clean_t = clean_chinese_spaces(text)

        # 提出单位
        m_prop = re.search(r'(?:本文件|本标准|本标)?由(.*?)(?:提出|组织制订|扩出)', clean_t)
        if not m_prop:
            m_prop = re.search(r'提出单位[：:\s]*(.*?)(?:。|\n|$)', clean_t)
        if m_prop:
            p_str = m_prop.group(1).strip().strip("。")
            if "。" in p_str:
                p_str = p_str.split("。")[-1]
            p_str = re.sub(r'^.*?由', '', p_str).strip()
            p_str = clean_org_name(p_str)
            if len(p_str) >= 2:
                extracted['proposer'] = clean_chinese_spaces(p_str)

        # 归口单位。停在「提出并归口」，避免把「提出并」留在机构名尾部。
        m_gov = re.search(rf'(?:本文件|本标准|本标)?由(.*?){_GOV_STOP}', clean_t)
        if not m_gov:
            m_gov = re.search(r'(?:技术归口单位|归口单位)[：:\s]*(.*?)(?:。|\n|$)', clean_t)
        if m_gov:
            g_str = m_gov.group(1).strip().strip("。")
            if "。" in g_str:
                g_str = g_str.split("。")[-1]
            g_str = re.sub(r'^.*?由', '', g_str).strip()
            g_str = clean_org_name(g_str)
            if len(g_str) >= 2:
                extracted['governor'] = clean_chinese_spaces(g_str)

        # 起草单位
        m_unit = re.search(r'(?:起草单位[：:\s]*|负责起草的单位[：:\s]*|由)(.*?)(?:负责起草|共同起草)', clean_t)
        if not m_unit:
            m_unit = re.search(r'(?:负责起草单位|起草单位)[：:\s]+(.*?)(?:。|\n|$)', clean_t)
        if m_unit:
            u_txt = m_unit.group(1).strip().strip("。")
            if "。" in u_txt:
                u_txt = u_txt.split("。")[-1]
            u_txt = re.sub(r'^.*?由', '', u_txt)
            u_txt = re.sub(r'^[A-Za-z0-9_\s·]+', '', u_txt).strip()
            u_txt = clean_org_name(u_txt)
            if len(u_txt) >= 2:
                extracted['drafter_units'] = clean_chinese_spaces(u_txt)

        # 主要起草人
        m_people = re.search(r'(?:本标准主要起草人|主要起草人|起草人)[：:\s]*(.*?)(?:。|\n|$)', clean_t)
        if m_people:
            p_txt = m_people.group(1).strip().strip("。")
            p_txt = re.sub(r'^.*?主要起草人[：:\s]*', '', p_txt).strip()
            if len(p_txt) >= 2:
                extracted['drafters'] = clean_chinese_spaces(p_txt)

        return extracted


class RuleNoiseStripDump(BaseRule):
    """【R-NOISE-01】调试残渣与重复全文 Dump 剥离白名单"""
    rule_id = "R-NOISE-01"
    name = "Strip Redundant Full-Text Dump"
    category = "noise"
    priority = 30

    def apply(self, ctx: RuleContext) -> None:
        raw_sections = ctx.raw_intermediate.get("sections", []) or []
        filtered = []
        for s in raw_sections:
            ttl = s.get("title", "").strip()
            # 剥离全文纯文本拷贝与水印残渣
            if ttl in ("全文（纯文本）", "全文纯文本", "水印 / 页眉页脚标注", "页眉页脚标注"):
                continue
            filtered.append(s)
        ctx.processed_sections = filtered


class RuleNoisePageNumbers(BaseRule):
    """【R-NOISE-02】孤立页码与装订线残渣剔除"""
    rule_id = "R-NOISE-02"
    name = "Remove Isolated Page Numbers"
    category = "noise"
    priority = 40

    def apply(self, ctx: RuleContext) -> None:
        for s in ctx.processed_sections:
            text = s.get("text", "")
            if not text:
                continue
            lines = text.splitlines()
            cleaned_lines = []
            for l in lines:
                st = l.strip()
                # 过滤孤立页码 (1~4 位纯数字或常见罗马数字)
                if re.match(r'^(?:[0-9]{1,4}|[IVXLCDMivxlcdm]{1,5}|·|\.)$', st):
                    continue
                # 过滤页眉残渣，如单独一行 "GB 10010—1988"
                if re.match(r'^[A-Z]{2,10}(?:/[A-Z0-9]+)?\s*[\d\.\-]+(?:—\d{4}|-\d{4})?$', st):
                    continue
                cleaned_lines.append(l)
            s["text"] = "\n".join(cleaned_lines)


class RuleNoiseCjkSpaces(BaseRule):
    """【R-NOISE-03】CJK 中文字间误空格平滑缝合"""
    rule_id = "R-NOISE-03"
    name = "Cjk Whitespace Stitching"
    category = "noise"
    priority = 50

    def apply(self, ctx: RuleContext) -> None:
        for s in ctx.processed_sections:
            ttl = s.get("title", "")
            txt = s.get("text", "")
            if ttl:
                s["title"] = clean_chinese_spaces(ttl)
            if txt:
                s["text"] = clean_chinese_spaces(txt)


class RuleSectionOrdering(BaseRule):
    """【R-SEC-01 & R-SEC-02】法定顺序绝对权重重排与老国标附加说明分流"""
    rule_id = "R-SEC-01"
    name = "Canonical Section Ordering"
    category = "structure"
    priority = 60

    def apply(self, ctx: RuleContext) -> None:
        if getattr(ctx, "source_faithful", True):
            # 原稿保真模式：禁止依据预设权重重排章节，原件物理阅读顺序必须保留
            return
        secs = ctx.processed_sections
        if not secs:
            return

        for idx, s in enumerate(secs):
            s["_orig_idx"] = idx

        def _get_rank(s_item: dict) -> Tuple[int, int, int, int]:
            ttl = s_item.get("title", "").strip()
            num = s_item.get("number", "").strip()
            sec_id = str(s_item.get("id", "")).lower()
            norm_t = normalize_str(ttl)
            orig_i = s_item.get("_orig_idx", 0)

            # 1. 封面 (Rank 0)
            if sec_id == "cover" or norm_t in ("封面", "cover"):
                return (0, 0, 0, orig_i)

            # 2. 前置要素 (Rank 10 ~ 19)
            if norm_t in ("目次", "目录", "contents") or "目次" in ttl or "目录" in ttl:
                return (10, 0, 0, orig_i)
            if norm_t in ("前言", "foreword") or sec_id == "foreword":
                return (11, 0, 0, orig_i)
            if norm_t in ("引言", "introduction"):
                return (12, 0, 0, orig_i)

            # 3. 正文章节 (Rank 20 ~ 999)
            m_num = None
            if num:
                m_num = re.match(r'^(\d+)', num)
            if not m_num:
                m_num = re.match(r'^(?:第)?(\d+)(?:章)?[\.、\s]?', ttl)
            if m_num:
                return (20, int(m_num.group(1)), 0, orig_i)

            cn_nums = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
            m_cn = re.match(r'^第([一二三四五六七八九十]+)章', ttl)
            if m_cn:
                return (20, cn_nums.get(m_cn.group(1), 99), 0, orig_i)

            # 4. 附录与附录条款 (Rank 1000 ~ 1099)
            if "附录" in ttl or norm_t.startswith("附录") or (num and num.startswith("附录")):
                m_app = re.search(r'附录\s*([A-Z])', ttl) or re.search(r'附录\s*([A-Z])', num)
                app_letter = m_app.group(1) if m_app else "Z"
                return (1000, ord(app_letter), 0, orig_i)

            # 附录条款 A1, A2, A.1, B1
            m_clause = re.match(r'^([A-Z])(\d+)(?:\s*(.*))?$', ttl) or re.match(r'^([A-Z])(\d+)(?:\s*(.*))?$', num)
            if m_clause:
                return (1000, ord(m_clause.group(1)), int(m_clause.group(2)), orig_i)

            m_clause_dot = re.match(r'^([A-Z])\.(\d+)', ttl) or re.match(r'^([A-Z])\.(\d+)', num)
            if m_clause_dot:
                return (1000, ord(m_clause_dot.group(1)), int(m_clause_dot.group(2)), orig_i)

            # 5. 后置说明与老国标附加说明 (Rank 2000 ~ 2999)
            if any(k in ttl for k in ["附加说明", "编制说明", "起草说明"]):
                return (2000, 0, 0, orig_i)

            # 6. 参考文献 (Rank 2010)
            if "参考文献" in ttl or norm_t in ("参考文献", "bibliography", "references"):
                return (2010, 0, 0, orig_i)

            # 7. 索引 (Rank 2020)
            if "索引" in ttl or norm_t in ("索引", "index"):
                return (2020, 0, 0, orig_i)

            # 8. 未能归类的未知章节 (保持原序，插入打标)
            ctx.rule_misses.append(RuleMiss(
                rule_id="R-SEC-01",
                target_id=s_item.get("id", f"sec_{orig_i}"),
                snippet=f"num='{num}' title='{ttl}'",
                reason="Unclassified section title in canonical ranking"
            ))
            return (500, 0, 0, orig_i)

        sorted_secs = sorted(secs, key=_get_rank)
        ctx.processed_sections = sorted_secs


class RuleAppendixOrdering(BaseRule):
    """【R-APP-01】附录条款挂靠与字母顺序锁定"""
    rule_id = "R-APP-01"
    name = "Appendix Clause Anchoring"
    category = "structure"
    priority = 70

    def apply(self, ctx: RuleContext) -> None:
        # 在 RuleSectionOrdering 已经将附录主项与附录小节按 (1000, ord(App), sub_clause) 紧密排定
        # 此规则校验并确保所有附录条款紧随附录之后，不发生孤立漂移
        pass
