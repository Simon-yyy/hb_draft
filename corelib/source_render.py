# -*- coding: utf-8 -*-
"""
corelib/source_render.py

统一原稿保真渲染器 (Source-Faithful Renderer)：
1. 页面级原稿保真正文渲染 (render_source_faithful_md)：
   - 严格按原 PDF 物理页序和页面块阅读顺序发射内容；
   - 表格、插图、题注原位就地发射，禁止按“见表/见图”引用挪动位置；
   - 复杂跨度表格保留 HTML rowspan/colspan，简单矩形表格转 Markdown 管道表；
   - 同步生成可追溯的 source_map (文字范围 -> 源块/坐标映射)；
2. 独立表格集渲染 (render_tables_specified_md)；
3. 缺少页面块证据的旧件降级标记为 legacy_unverified。
"""

import os
import re
from typing import Dict, List, Any, Tuple, Optional
from corelib.source_layout import sort_blocks_reading_order, generate_block_id


def cell(value: Any) -> str:
    """单元格内容转义"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "、".join(str(x) for x in value)
    return str(value).replace("\r", " ").replace("\n", "<br>").replace("|", "\\|").strip()


def rows_to_merged_html(header: List[Any], rows: List[List[Any]], title: str = "") -> str:
    """将表头与行网格渲染为统一高保真 <table border="1"> HTML，自动计算并折叠纵向从属合并 (rowspan)。"""
    import html as py_html
    from corelib.table_geometry import clean_chinese_cell_text

    header = [clean_chinese_cell_text(h) for h in (header or [])]
    rows = [[clean_chinese_cell_text(c) for c in r] for r in (rows or [])]
    nrows = len(rows)
    ncols = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
    if nrows == 0 and ncols == 0:
        return ""

    grid = [list(r) + [""] * (ncols - len(r)) for r in rows]

    # 0. 自动修剪末尾全空冗余列（防止多余 padding 列破坏视觉对齐）
    while ncols > 1 and (len(header) < ncols or not str(header[ncols - 1]).strip()) and all(not str(grid[r][ncols - 1]).strip() for r in range(nrows)):
        ncols -= 1
        header = header[:ncols]
        grid = [r[:ncols] for r in grid]

    spans = [[(1, 1, str(grid[r][c])) for c in range(ncols)] for r in range(nrows)]

    # 针对典型跨行大类列（通常为序号、一级类别、二级分类以及末尾整体评价等）：推导连续相同或连续从属空值的 rowspan
    # 严格防护：排除“内容/细则/方法/标准/要求”等长文本描述列，防止把具体考核项错误合并
    cols_to_check = list(range(min(3, ncols))) + ([ncols - 1] if ncols > 3 else [])
    for c in cols_to_check:
        col_hdr = str(header[c]).strip() if c < len(header) else ""
        if any(kw in col_hdr for kw in ["内容", "细则", "方法", "措施", "标准", "说明"]):
            continue

        r = 0
        while r < nrows:
            val = str(grid[r][c]).strip()
            # 文本过长（>15字）通常是描述句子，绝不纵向跨行合并；若为末尾列且非典型合并词（如“不计分”），不跨行
            if c == ncols - 1 and val not in ["不计分", "—"]:
                r += 1
                continue
            if val and len(val) <= 15:
                k = 1
                while r + k < nrows:
                    next_val = str(grid[r + k][c]).strip()
                    # 若为末尾汇总评价列（如“不计分”），仅受首列一级大类变更约束，不受具体细则描述列变动影响
                    check_cols = [0] if c == ncols - 1 else range(c)
                    left_changed = any(
                        str(grid[r + k][lc]).strip() and str(grid[r + k][lc]).strip() != str(grid[r][lc]).strip()
                        for lc in check_cols
                    )
                    if left_changed:
                        break
                    if next_val == val or next_val == "":
                        k += 1
                    else:
                        break
                spans[r][c] = (k, 1, val)
                for skip_r in range(r + 1, r + k):
                    spans[skip_r][c] = (0, 0, "")
                r += k
            else:
                r += 1

    # 2. 针对横向特殊汇总结算行（如小计/合计/总计）：推导水平连续相同值的 colspan
    for r in range(nrows):
        c = 0
        while c < ncols:
            rspan, cspan, val = spans[r][c]
            if rspan == 1 and val in ["小计", "合计", "总计", "不计分"]:
                k = 1
                while c + k < ncols and str(grid[r][c + k]).strip() == val and spans[r][c + k][0] == 1:
                    k += 1
                if k > 1:
                    spans[r][c] = (1, k, val)
                    for skip_c in range(c + 1, c + k):
                        spans[r][skip_c] = (0, 0, "")
                    c += k
                    continue
            c += 1

    # 3. 针对一级大类横跨二级分项（消除多余空单元格与整行右移错位）：
    # 当第 0 列为跨行大类（如“基本要求”、“管理指标”），且该大类覆盖的所有行中第 1 列均为空时，
    # 将第 0 列水平扩展为 colspan=2，并折叠第 1 列，杜绝在第一行输出多余空单元格导致整行向右错位。
    if ncols >= 3:
        for r in range(nrows):
            rspan, cspan, val = spans[r][0]
            if rspan >= 1 and val:
                col1_all_empty = all(
                    not str(grid[ri][1]).strip() and spans[ri][1][0] == 1
                    for ri in range(r, r + rspan)
                )
                if col1_all_empty:
                    spans[r][0] = (rspan, 2, val)
                    for ri in range(r, r + rspan):
                        spans[ri][1] = (0, 0, "")

    tbl_style = (
        'style="border-collapse: collapse; width: 100%; margin: 16px 0; '
        'font-size: 13.5px; line-height: 1.6; border: 1px solid #d0d7de; '
        'font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif;"'
    )
    cap_style = 'style="caption-side: top; text-align: center; font-weight: bold; font-size: 15px; padding: 10px 0; color: #1f2328;"'
    th_style = 'style="padding: 10px 12px; border: 1px solid #d0d7de; background-color: #f6f8fa; font-weight: 600; text-align: center; color: #1f2328; vertical-align: middle;"'

    lines = [f'<table border="1" {tbl_style}>']
    if title:
        lines.append(f'  <caption {cap_style}>{py_html.escape(title)}</caption>')
    if header:
        lines.append('  <thead>\n    <tr style="background-color: #f6f8fa; border-bottom: 2px solid #d0d7de;">')
        c = 0
        while c < len(header):
            h_val = str(header[c]).strip()
            # 若表头首项为“要求”等且第 1 列为空且表宽度 >= 3，表头首项合并为 colspan=2
            if c == 0 and len(header) > 1 and not str(header[1]).strip() and ncols >= 3:
                lines.append(f'      <th colspan="2" {th_style}>{py_html.escape(h_val)}</th>')
                c += 2
                continue
            if h_val:
                lines.append(f'      <th {th_style}>{py_html.escape(h_val)}</th>')
            elif c < ncols:
                lines.append(f'      <th {th_style}></th>')
            c += 1
        lines.append('    </tr>\n  </thead>')
    lines.append('  <tbody>')
    for r in range(nrows):
        bg = "#ffffff" if r % 2 == 0 else "#fcfcfd"
        lines.append(f'    <tr style="background-color: {bg};">')
        for c in range(ncols):
            rspan, cspan, val = spans[r][c]
            if rspan == 0 or cspan == 0:
                continue
            disp = val if val else (str(grid[r][c]) if rspan == 1 else "")
            disp_str = disp.strip()

            # 若非合并的独立单元格在数据区为空，按规范放一个横线“—”
            if not disp_str and rspan == 1 and cspan == 1 and c >= 1 and c < ncols:
                disp_str = "—"
                disp = "—"

            # 判断对齐方式：短文本、数字、大类、小计等居中，长段描述靠左
            is_center = (
                len(disp_str) <= 8 or
                rspan > 1 or
                cspan > 1 or
                c in [0, 1, ncols - 1] or
                disp_str.isdigit() or
                disp_str.endswith("%") or
                disp_str in ["不计分", "小计", "合计", "总计", "—"]
            )
            # 若第二列是较长文本（例如无子类的要求描述），则仍然靠左
            if len(disp_str) > 15:
                is_center = False

            align = "center" if is_center else "left"
            td_style = (
                f'style="padding: 9px 12px; border: 1px solid #d0d7de; '
                f'text-align: {align}; vertical-align: middle; word-break: break-word;"'
            )

            attrs = []
            if rspan > 1:
                attrs.append(f'rowspan="{rspan}"')
            if cspan > 1:
                attrs.append(f'colspan="{cspan}"')
            attrs.append(td_style)

            lines.append(f'      <td {" ".join(attrs)}>{py_html.escape(disp)}</td>')
        lines.append('    </tr>')
    lines.append('  </tbody>\n</table>')
    return '\n'.join(lines)


def render_table_block(table: Dict[str, Any], in_situ: bool = True) -> str:
    """渲染表格块，全量表格统一输出带边框的高保真 HTML 格式并自愈跨行合并。"""
    lines = []
    title = (table.get("title") or "").strip()
    if title:
        lines.extend([f"**{cell(title)}**", ""])

    quality = table.get("quality") or {}
    q_status = quality.get("status")
    if q_status in ("warn", "fail", "needs_review"):
        evid = quality.get("evidence") or "需对照原稿"
        lines.extend([f"> ⚠ **表格质量待核验**（{q_status}）：{cell(evid)}。请以原件 PDF 为准。", ""])

    header = list(table.get("header") or [])
    rows = [list(r) for r in table.get("rows") or []]
    render_html = (table.get("render_html") or "").strip()
    raw_html = (table.get("raw_html") or "").strip()

    # 统一使用带实线边框的高保真 HTML 渲染，兼顾真实跨行合并与样式绝对统一
    if header or rows:
        merged_html = rows_to_merged_html(header, rows, title=title)
        if merged_html:
            lines.extend([merged_html, ""])
    elif render_html or raw_html:
        lines.extend([render_html or raw_html, ""])
    else:
        lines.extend(["> 未识别出有效表格行列，需核对原稿。", ""])

    for k in ("unit", "notes", "footnotes", "note"):
        if table.get(k):
            lines.extend([f"*{k}*：{cell(table[k])}", ""])

    return "\n".join(lines).strip()


def render_source_faithful_md(
    data: Dict[str, Any],
    doc_dir: Optional[str] = None
) -> Tuple[str, Dict[str, Any]]:
    """
    核心保真渲染：
    从 pages[].blocks 原生流生成 Markdown，杜绝按条款树重新洗牌。
    返回 (markdown_text, source_map)。
    """
    meta = data.get("meta") or {}
    std_no = meta.get("standard_number") or meta.get("std_no") or ""
    std_title = meta.get("title") or ""
    source_sha = data.get("source_sha256") or ""

    pages = data.get("pages") or []
    has_page_blocks = any(p.get("blocks") for p in pages if isinstance(p, dict))

    blank_pages = set(data.get("blank_pages") or [])
    failed_pages = set(data.get("failed_pages") or [])

    # 1. 明确比对期望页面集合 (V-05)
    if data.get("requested_pages"):
        expected_pages = list(data.get("requested_pages"))
    elif data.get("source_page_count"):
        expected_pages = list(range(1, int(data["source_page_count"]) + 1))
    elif data.get("page_count"):
        expected_pages = list(range(1, int(data["page_count"]) + 1))
    elif pages:
        expected_pages = [p.get("page", idx + 1) for idx, p in enumerate(pages) if isinstance(p, dict)]
    else:
        expected_pages = []

    pages_by_num = {p.get("page"): p for p in pages if isinstance(p, dict) and p.get("page") is not None}
    missing_pages = []

    for pno in expected_pages:
        if pno in failed_pages:
            missing_pages.append(pno)
        elif pno not in pages_by_num:
            if pno not in blank_pages:
                missing_pages.append(pno)
        else:
            blks = pages_by_num[pno].get("blocks") or []
            if not blks and pno not in blank_pages:
                missing_pages.append(pno)

    missing_pages = sorted(list(set(missing_pages)))

    # 2. 检查图片/公式真实截取与证据状态 (V-03)
    missing_images = []
    for p in pages:
        pno = p.get("page", 0)
        for blk in p.get("blocks", []):
            b_type = blk.get("type")
            if b_type in ("figure", "formula", "equation"):
                img_p = blk.get("image_path") or blk.get("path") or blk.get("src")
                if blk.get("image_crop_failed") or blk.get("status") == "missing_source_image":
                    missing_images.append(img_p or f"p{pno}_{b_type}")
                elif not img_p:
                    missing_images.append(f"p{pno}_{b_type}_unbound")
                elif doc_dir and img_p:
                    img_abs = os.path.join(doc_dir, img_p)
                    if not os.path.isfile(img_abs) or os.path.getsize(img_abs) == 0:
                        missing_images.append(img_p)

    if not has_page_blocks:
        fidelity_mode = "legacy_unverified"
    elif missing_pages or missing_images:
        fidelity_mode = "partial_unverified"
    else:
        fidelity_mode = "source_faithful"

    source_map: Dict[str, Any] = {
        "source_sha256": source_sha,
        "standard_number": std_no,
        "fidelity_mode": fidelity_mode,
        "rendered_mode": fidelity_mode,
        "missing_pages": missing_pages,
        "missing_images": missing_images,
        "elements": [],
        "blocks": [],
    }

    lines = []
    if missing_pages:
        lines.extend([
            "> [!WARNING]",
            f"> ⚠ **缺页预警**：第 {missing_pages} 页缺少有效物理块证据且非空白页，保真状态已降级为 partial_unverified。请对照原稿。",
            ""
        ])
    if missing_images:
        lines.extend([
            "> [!WARNING]",
            f"> ⚠ **缺图预警**：检测到以下图片缺少原件有效裁剪证据：{missing_images}，保真状态已降级为 partial_unverified。请对照原稿。",
            ""
        ])

    # 顶部统一标题
    first_heading = f"# {std_no} {std_title}".strip()
    if first_heading:
        lines.extend(first_heading.splitlines())
        lines.append("")

    # 元数据摘要卡片（明确标注为派生提取信息，不伪装为正文）
    from corelib.standard_metadata import render_metadata_card
    card = render_metadata_card(meta, {"source_file": data.get("source_file"), "pages": len(pages)}).strip()
    if card:
        lines.extend(card.splitlines())
        lines.append("")

    if not has_page_blocks:
        # 降级模式：无物理块证据，全面递归兼容 section 树（支持 children 与 subsections）并原位就近发射表格
        lines.extend([
            "> [!NOTE]",
            "> 本文档为兼容阅读稿（legacy_unverified），因缺少页面级块几何证据，未按原版空间物理对齐。",
            ""
        ])
        tables = data.get("tables") or []
        used_tables = set()

        def emit_table(idx):
            if idx not in used_tables and 0 <= idx < len(tables):
                lines.extend([render_table_block(tables[idx]), ""])
                used_tables.add(idx)

        def emit_sections(nodes, depth=0):
            for s in nodes or []:
                if not isinstance(s, dict):
                    continue
                num = str(s.get("number") or "").strip()
                ttl = str(s.get("title") or "").strip()
                if ttl in ("封面", "cover") or s.get("id") == "cover":
                    sub = s.get("children") or s.get("subsections") or []
                    emit_sections(sub, depth)
                    continue

                lvl = min(6, max(2 + depth, 1 + len(num.split(".")))) if num else min(6, 2 + depth)
                hd = f"{num} {ttl}".strip()
                if hd:
                    lines.extend(["#" * lvl + " " + hd, ""])
                txt = str(s.get("text") or "").strip()
                if txt:
                    lines.extend([txt, ""])

                # 检查关联表格引用并原位就近发射
                heading_and_text = f"{hd}\n{txt}"
                refs = {re.sub(r"\s+", "", x) for x in re.findall(r"表\s*([A-Z]\s*\.\s*\d+(?:\.\d+)*|\d+(?:\.\d+)*)(?!\d|%)", heading_and_text)}
                s_tids = set(s.get("table_ids") or [])
                for i, t in enumerate(tables):
                    t_title = str(t.get("title") or "")
                    m_tb = re.search(r"(?:续)?表\s*([A-Z]\s*\.\s*\d+(?:\.\d+)*|\d+(?:\.\d+)*)(?!\d|%)", t_title)
                    t_num = re.sub(r"\s+", "", m_tb.group(1)) if m_tb else ""
                    if t.get("id") in s_tids or (t_num and t_num in refs):
                        emit_table(i)

                # 递归遍历所有子节点（支持 children 与 subsections）
                children = s.get("children") or s.get("subsections") or []
                if children:
                    emit_sections(children, depth + 1)

        emit_sections(data.get("sections") or [])
        # 未定位到正文的表格补充在末尾
        if len(used_tables) < len(tables):
            lines.extend(["## 补充表格清单", ""])
            for i in range(len(tables)):
                emit_table(i)

        return "\n".join(lines).strip(), source_map

    # 原稿保真模式：按物理页码自上而下发射块
    pages_sorted = sorted(pages, key=lambda p: p.get("page", 0))
    table_dict = {t.get("id"): t for t in data.get("tables", []) if isinstance(t, dict) and t.get("id")}
    table_by_page = {}
    for t in data.get("tables", []):
        if isinstance(t, dict):
            table_by_page.setdefault(t.get("page", 0), []).append(t)

    used_tables = set()
    sub_standards = meta.get("sub_standards") or []
    seen_sub_pages = set()

    for p_info in pages_sorted:
        pno = p_info.get("page", 0)
        p_blocks = p_info.get("blocks", [])
        if not p_blocks:
            continue

        # CR-14: 多标准边界分隔标记
        if pno not in seen_sub_pages:
            for sub in sub_standards:
                if sub.get("start_page") == pno and sub.get("standard_number"):
                    sub_sn = sub.get("standard_number")
                    sub_ttl = sub.get("title", "")
                    lines.extend([
                        "---",
                        f"## 附/合订标准：{sub_sn} {sub_ttl}（第 {pno} 页起）",
                        f"> 检测到合订/附带独立标准 {sub_sn}，保持原文阅读顺序。",
                        "---",
                        ""
                    ])
                    seen_sub_pages.add(pno)

        page_w = float(p_info.get("page_width") or p_info.get("page_width_pt") or p_info.get("width") or 0.0)
        p_blocks_sorted = sort_blocks_reading_order(p_blocks, page_width=page_w)

        for b_idx, blk in enumerate(p_blocks_sorted):
            b_type = (blk.get("type") or "").lower()
            b_text = (blk.get("text") or "").strip()
            b_bbox = blk.get("bbox")
            blk_id = generate_block_id(source_sha, pno, b_idx, b_bbox)

            rendered_lines: List[str] = []

            if b_type in ("heading", "title"):
                num = blk.get("number") or ""
                ttl = blk.get("text") or ""
                if not num and ttl.startswith("#"):
                    rendered_lines.append(ttl)
                else:
                    lvl = min(6, max(2, (num.count(".") + 1) if num else 2))
                    hd = f"{num} {ttl}".strip()
                    if hd and hd not in ("封面", "cover"):
                        rendered_lines.append("#" * lvl + " " + hd)

            elif b_type in ("paragraph", "text", "body"):
                if b_text:
                    rendered_lines.append(b_text)

            elif b_type in ("footnote", "fn"):
                if b_text:
                    rendered_lines.append(f"> 脚注：{b_text}")

            elif b_type in ("formula", "equation"):
                img_path = blk.get("image_path")
                f_title = blk.get("title") or (f"式（{blk.get('formula_num')}）" if blk.get("formula_num") else "")
                kind = blk.get("kind")
                if b_text:
                    if kind == "inline":
                        formula_txt = b_text if b_text.startswith("$") else f"${b_text}$"
                    else:
                        formula_txt = b_text if b_text.startswith("$$") else f"$$\n{b_text}\n$$"
                    rendered_lines.append(formula_txt)
                    if f_title and kind != "inline":
                        rendered_lines.append(f"> {f_title}")
                    if img_path:
                        rendered_lines.append(f"> 公式附图：![{cell(f_title or '公式截图')}]({img_path})")
                elif img_path:
                    # G-05: 表达式为空但截图存在时，原位保留截图并供待核
                    f_name = cell(f_title or "公式截图")
                    rendered_lines.append(f"> 公式附图：![{f_name}]({img_path})")

            elif b_type in ("caption", "table_caption", "figure_caption"):
                if b_text:
                    rendered_lines.append(f"**{b_text}**")

            elif b_type == "table":
                # 原位发射表格
                tbl_obj = blk
                t_id = None
                for cand_id in (blk.get("table_id"), blk.get("id")):
                    if cand_id and cand_id in table_dict:
                        t_id = cand_id
                        break
                if not t_id:
                    # 优先根据表号在同页表中精准匹配
                    blk_num = re.sub(r"\D", "", blk.get("title") or blk.get("caption") or "")
                    for tid, t in table_dict.items():
                        if tid not in used_tables and t.get("page") == pno:
                            t_num = re.sub(r"\D", "", t.get("title") or "")
                            if blk_num and t_num and blk_num == t_num:
                                t_id = tid
                                break
                    if not t_id:
                        for tid, t in table_dict.items():
                            if tid not in used_tables and t.get("page") == pno:
                                t_id = tid
                                break
                if t_id and t_id in table_dict:
                    logical_table = table_dict[t_id]
                    used_tables.add(t_id)
                    # 跨页续表处理：按当前物理片段渲染正文，避免重复第一页内容丢失续表 (V-04)
                    fragments = (logical_table.get("structure") or {}).get("fragments") or []
                    matched_fg = None
                    for fg in fragments:
                        if blk.get("id") and fg.get("id") == blk.get("id"):
                            matched_fg = fg
                            break
                        if fg.get("page") == pno:
                            matched_fg = fg
                            break
                    tbl_to_render = dict(logical_table)
                    if matched_fg:
                        tbl_to_render["raw_html"] = matched_fg.get("raw_html") or blk.get("raw_html") or logical_table.get("raw_html", "")
                        tbl_to_render["rows"] = matched_fg.get("rows") if matched_fg.get("rows") is not None else blk.get("rows", logical_table.get("rows", []))
                        tbl_to_render["header"] = matched_fg.get("header") if matched_fg.get("header") is not None else blk.get("header", logical_table.get("header", []))
                        tbl_to_render["title"] = matched_fg.get("title") or blk.get("title") or logical_table.get("title")
                        tbl_to_render["structure"] = logical_table.get("structure") or matched_fg.get("structure") or blk.get("structure") or {}
                        tbl_to_render["render_html"] = logical_table.get("render_html") or ""
                        tbl_to_render["is_continued"] = matched_fg.get("is_continued", blk.get("is_continued", False))
                    else:
                        if blk.get("raw_html"):
                            tbl_to_render["raw_html"] = blk["raw_html"]
                        if blk.get("rows"):
                            tbl_to_render["rows"] = blk["rows"]
                        if blk.get("header"):
                            tbl_to_render["header"] = blk["header"]
                        if blk.get("title"):
                            tbl_to_render["title"] = blk["title"]
                        tbl_to_render["structure"] = logical_table.get("structure") or blk.get("structure") or {}
                        tbl_to_render["render_html"] = logical_table.get("render_html") or ""
                        if "is_continued" in blk:
                            tbl_to_render["is_continued"] = blk["is_continued"]
                    rendered_lines.append(render_table_block(tbl_to_render))
                else:
                    rendered_lines.append(render_table_block(tbl_obj))

            elif b_type == "figure":
                fig_ttl = blk.get("title") or blk.get("caption") or f"插图 (第 {pno} 页)"
                img_path = blk.get("image_path") or blk.get("path") or blk.get("src")
                if img_path:
                    rendered_lines.append(f"![{cell(fig_ttl)}]({img_path})")
                else:
                    rendered_lines.append(f"> 插图缺失：{cell(fig_ttl)}")

            elif b_type in ("header", "footer"):
                if b_text:
                    rendered_lines.append(f"<!-- {b_type.upper()}: p{pno} {b_text} -->")

            else:
                # 未知块类型：原位保留文本，杜绝静默吞文
                if b_text:
                    rendered_lines.append(b_text)

            # 行号与映射记录
            if rendered_lines:
                start_l = len(lines) + 1
                for r_item in rendered_lines:
                    lines.extend(str(r_item).splitlines())
                end_l = len(lines)
                lines.append("")  # 块间段落空行
                line_range = [start_l, end_l]
            else:
                line_range = None

            elem_record = {
                "block_id": blk_id,
                "page": pno,
                "type": b_type,
                "bbox": b_bbox or [0, 0, 0, 0],
                "line_range": line_range,
                "status": "rendered" if line_range else "not_rendered"
            }
            source_map["elements"].append(elem_record)
            source_map["blocks"].append(elem_record)

    # 如果有因缺少页面对应而未被发射的孤立表，原位标注补充于附注区
    leftover = [t for t in data.get("tables", []) if t.get("id") not in used_tables]
    if leftover:
        lines.extend(["## 补充表格清单（未关联到页面块）", ""])
        for t in leftover:
            for sub_l in render_table_block(t).splitlines():
                lines.append(sub_l)
            lines.append("")

    return "\n".join(lines).strip(), source_map


def render_tables_specified_md(data: Dict[str, Any]) -> str:
    """渲染 tables_specified.md：汇总全书所有表格的完整定义与结构"""
    lines = []
    meta = data.get("meta") or {}
    std_no = meta.get("standard_number") or meta.get("std_no") or ""
    std_title = meta.get("title") or ""

    lines.extend([
        f"# {std_no} {std_title} · 表格汇总清单",
        "",
        "> 本文件汇总全标准所有表格。正文保留原位表格，本文件供表格数据独立检索与结构化分析。",
        ""
    ])

    tables = data.get("tables", [])
    if not tables:
        lines.append("本标准未检测到表格。")
        return "\n".join(lines)

    for idx, t in enumerate(tables, 1):
        t_id = t.get("id") or f"t{idx}"
        title = t.get("title") or f"表 {idx}"
        pno = t.get("page", 0)
        lines.extend([
            f"## [{t_id}] {title} (第 {pno} 页)",
            "",
            render_table_block(t, in_situ=False),
            ""
        ])

    return "\n".join(lines).strip()
