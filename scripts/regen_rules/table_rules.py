# -*- coding: utf-8 -*-
"""
scripts/regen_rules/table_rules.py

T2 子线：表格治理规则
- RuleTableEmbed (R-TBL-01): 正文表格就地内嵌与文末附表兜底，输出高保真 ocr_text_specified.md
- RuleTableStandalone (R-TBL-02): 独立表格资产 tables_specified.md 生成与表头规范对齐
"""

import re
from typing import Dict, List, Any, Optional
from .rulebook import BaseRule, RuleContext, RuleMiss
from .text_rules import clean_chinese_spaces


def render_table_to_md(t: Dict[str, Any], table_index: int = 1, include_title: bool = True) -> str:
    """将单张表格字典渲染为标准 Markdown 表格语法"""
    lines = []
    raw_ttl = t.get("title", "").strip()
    ttl = clean_chinese_spaces(raw_ttl)

    # 规范化表名
    if not ttl or len(ttl) > 60:
        match = re.search(r'(表\s*[\d\.\-A-Za-z]+[^\n。；]{1,30})', ttl)
        if match:
            ttl = match.group(1).strip()
        else:
            page_info = f" （第{t.get('page', '')}页）" if t.get('page') else ""
            ttl = f"表{table_index}{page_info}"

    if include_title:
        lines.append(f"**{ttl}**\n")

    header = t.get("header", []) or []
    rows = [list(r) for r in t.get("rows", []) or []]



    def _cell(c: Any) -> str:
        c_str = str(c if c is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
        return clean_chinese_spaces(c_str)

    if header and rows:
        lines.append("| " + " | ".join(_cell(c) for c in header) + " |")
        lines.append("| " + " | ".join([":---:"] + [":---"] * (len(header) - 1)) + " |")
        for r in rows:
            r_cells = list(r) + [""] * (len(header) - len(r))
            lines.append("| " + " | ".join(_cell(c) for c in r_cells[:len(header)]) + " |")
    elif header and not rows:
        # 单行表格（OCR 将唯一数据行识别为表头，严禁遗漏技术参数）
        lines.append("| " + " | ".join(_cell(c) for c in header) + " |")
        lines.append("| " + " | ".join([":---:"] * len(header)) + " |")
    elif rows:

        col_count = max(len(r) for r in rows)
        dummy_header = [f"列{i+1}" for i in range(col_count)]
        lines.append("| " + " | ".join(dummy_header) + " |")
        lines.append("| " + " | ".join([":---:"] * col_count) + " |")
        for r in rows:
            r_cells = list(r) + [""] * (col_count - len(r))
            lines.append("| " + " | ".join(_cell(c) for c in r_cells[:col_count]) + " |")
    else:
        if raw_ttl:
            lines.append(f"{clean_chinese_spaces(raw_ttl)}\n")
        else:
            lines.append("*(空表格)*")


    return "\n".join(lines)


class RuleTableEmbed(BaseRule):
    """【R-TBL-01】正文表格就地内嵌与附表兜底，生成完整 ocr_text_specified.md"""
    rule_id = "R-TBL-01"
    name = "In-Text Table Embedding & Fallback"
    category = "table"
    priority = 80

    def apply(self, ctx: RuleContext) -> None:
        raw_tables = ctx.raw_intermediate.get("tables", []) or []
        ctx.processed_tables = raw_tables

        # 原稿保真模式：无论有无 pages[].blocks，一律走统一正文渲染入口
        # （有块→物理页序；无块→递归章节树 legacy_unverified，避免扁平 sections 丢子节点正文）
        if getattr(ctx, "source_faithful", True):
            from corelib.source_render import render_source_faithful_md
            text, _ = render_source_faithful_md(ctx.raw_intermediate, doc_dir=ctx.doc_dir)
            # 用规则引擎权威标准号/题名覆盖首行 H1，避免脏 meta 标题导致 G7 FATAL
            lines = text.splitlines()
            canon_h1 = f"# {ctx.canonical_std_no} {ctx.canonical_title}".strip()
            while lines and not lines[0].strip():
                lines.pop(0)
            if lines and lines[0].lstrip().startswith("#") and not lines[0].lstrip().startswith("##"):
                lines[0] = canon_h1
                j = 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                # 去掉紧随其后的重复 H1（封面/元数据回声）
                if j < len(lines):
                    nxt = lines[j].lstrip()
                    if nxt.startswith("#") and not nxt.startswith("##"):
                        del lines[j]
            else:
                lines.insert(0, canon_h1)
            text = "\n".join(lines)
            if ctx.rule_misses:
                text += "\n\n<!-- 规则未命中异常打标清单 -->\n" + "\n".join(m.to_markdown_tag() for m in ctx.rule_misses)
            ctx.out_ocr_text_md = text
            return

        sections = ctx.processed_sections

        # 建立表格编号与标题索引
        tables_by_id = {str(t.get("id", "")): t for t in raw_tables if t.get("id")}
        tables_by_num = {}
        for t in raw_tables:
            ttl = t.get("title", "")
            m = re.search(r'表\s*([0-9A-Za-z\.\-]+)', ttl)
            if m:
                tables_by_num[m.group(1)] = t

        used_table_ids = set()

        # 1. 组装元数据顶层引用卡片
        meta = ctx.canonical_meta
        doc_lines = [
            f"# {ctx.canonical_std_no} {ctx.canonical_title}\n",
            "> [!NOTE] 标准核心元数据",
            f"> - **标准号**：{meta.get('standard_number', '')}",
            f"> - **中文名称**：{meta.get('title', '')}",
            f"> - **ICS 分类号**：{meta.get('ics', '')}",
            f"> - **CCS 分类号**：{meta.get('ccs', '')}",
            f"> - **发布日期**：{meta.get('issue_date', '')}",
            f"> - **实施日期**：{meta.get('implement_date', '')}",
            f"> - **主要起草单位**：{meta.get('drafter_units', '')}\n",
            f"**英文名称**：{meta.get('title_en', '') or '暂无'}\n",
            f"**提出单位**：{meta.get('proposer', '') or '暂无'}\n",
            f"**归口单位**：{meta.get('governor', '') or '暂无'}\n",
            f"**主要起草人**：{meta.get('drafters', '') or '暂无'}\n",
            f"**文件来源**：`{meta.get('source_file', '')}`\n",
            "---\n"
        ]

        # 2. 逐章节渲染与表格就地内嵌
        for sec in sections:
            num = sec.get("number", "").strip()
            ttl = sec.get("title", "").strip()
            txt = sec.get("text", "").strip()

            # 跳过封面
            if ttl in ("封面", "cover") or sec.get("id") == "cover":
                continue

            # 渲染标题
            if num and ttl:
                doc_lines.append(f"## {num} {ttl}\n")
            elif ttl:
                doc_lines.append(f"## {ttl}\n")
            elif num:
                doc_lines.append(f"## {num}\n")

            # 渲染正文
            if txt:
                doc_lines.append(f"{txt}\n")

            # 检查就地内嵌表格
            sec_tids = sec.get("table_ids", [])
            for tid in sec_tids:
                if str(tid) in tables_by_id and str(tid) not in used_table_ids:
                    t_obj = tables_by_id[str(tid)]
                    t_md = render_table_to_md(t_obj, len(used_table_ids) + 1)
                    doc_lines.append(f"{t_md}\n")
                    used_table_ids.add(str(tid))

            found_nums = re.findall(r'(?:见|如|按)?表\s*([0-9A-Za-z\.\-]+)', txt)
            for fnum in found_nums:
                if fnum in tables_by_num:
                    t_obj = tables_by_num[fnum]
                    tid = str(t_obj.get("id", id(t_obj)))
                    if tid not in used_table_ids:
                        t_md = render_table_to_md(t_obj, len(used_table_ids) + 1)
                        doc_lines.append(f"{t_md}\n")
                        used_table_ids.add(tid)

        # 3. 未被引用的表格在文末 ## 附表清单 统一兜底
        unused_tables = [t for t in raw_tables if str(t.get("id", id(t))) not in used_table_ids]
        if unused_tables:
            doc_lines.append("## 附表清单\n")
            for idx, t_obj in enumerate(unused_tables, 1):
                t_md = render_table_to_md(t_obj, len(used_table_ids) + idx)
                doc_lines.append(f"{t_md}\n")

        # 4. 附加未命中打标信息（若有）
        if ctx.rule_misses:
            doc_lines.append("\n<!-- 规则未命中异常打标清单 -->")
            for m in ctx.rule_misses:
                doc_lines.append(m.to_markdown_tag())

        ctx.out_ocr_text_md = "\n".join(doc_lines)


class RuleTableStandalone(BaseRule):
    """【R-TBL-02】独立表格资产 tables_specified.md 生成与表头规范对齐"""
    rule_id = "R-TBL-02"
    name = "Standalone Tables Generation"
    category = "table"
    priority = 90

    def apply(self, ctx: RuleContext) -> None:
        from corelib.source_render import render_tables_specified_md
        ctx.out_tables_md = render_tables_specified_md(ctx.raw_intermediate)
