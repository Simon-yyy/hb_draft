# -*- coding: utf-8 -*-
"""
assemble：把逐页 OCR 结果合并为统一中间格式 intermediate.json。

从 parse.py 抽出的组装层（候选① 2-module split）。职责：
  - 合并跨页表格、清洗表注/续表表头
  - 表格修复 + 质量评分（table_repair）
  - 失败表格兜底（_run_table_fallback，与 table_repair quality 同居）
  - 章节树构建、引用提取、figures 清单、全文拼接
  - parse_profile / pages[] 元数据组装

接缝：parse.py 的 parse_pages 产出 page_results → 本模块组装 → intermediate dict。
fallback 归属：table_fallback 在此（依赖 table_repair quality）；scan_fallback 留在 parse.py（共享 recog）。
"""
import os
import re
import sys
from datetime import datetime


def _rel(base, path):
    """转成相对 out_dir 的相对路径（intermediate.json 里存相对路径便于移植）。

    注：parse.py 也有一份相同实现（R1——trivial helper 复制，不值得共享模块）。
    """
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return path


def assemble(page_results, pdf_path, out_dir, *, page_profiles=None,
             page_artifacts=None, default_dpi=180, fallback_dpi=260, engine="paddle",
             enable_vision_fallback=False, vision_model=None):
    """把逐页结果合并为统一中间格式。

    M1+：新增 schema_version / parse_profile / pages[]（每页证据），均为可选字段，
    旧下游不读取也能继续运行。
    page_profiles: pdf_profile.profile_page 的逐页画像列表。
    page_artifacts: {page_no: {raw_image/clean_image/ocr_input_image/评分...}}（相对 out_dir 路径）。
    """
    # 1) 扁平收集所有 block，并标注 page
    flat_blocks = []
    for pr in page_results:
        pno = pr.get("page", 0)
        for b in pr.get("blocks", []):
            b = dict(b)
            b["page"] = pno
            flat_blocks.append(b)

    # 2) 合并跨页表格：连续的 is_continued 表格拼到前一个表
    tables = merge_tables(flat_blocks)
    # 2b) 表注行清洗 + 续表重复表头清洗
    for t in tables:
        rows = t["rows"]
        if not rows:
            continue
        cleaned = []
        first_row = rows[0]   # 首行通常是表头行（PP-Structure 把表头也放 rows[0]）
        for r in rows:
            # 表注行（所有列内容相同）
            if _is_note_row(r):
                continue
            # 续表重复的表头行：与首行相同（续表会重复一遍表头）
            if cleaned and _cells_equal(r, first_row):
                continue
            cleaned.append(r)
        t["rows"] = cleaned

    # 2c) 表格修复 + 质量评分（M4）：多级表头扁平化、空行列清理、串行检测、quality 门控
    try:
        from skills.parse_standard import table_repair
        for t in tables:
            try:
                table_repair.process_table(t)   # 原地：写 structure.repair_applied + quality
            except Exception as e:
                from contracts.intermediate import TableQuality, TableQualityStatus, TableQualityFlag
                q = TableQuality(
                    status=TableQualityStatus.NEEDS_REVIEW,
                    flags=[TableQualityFlag.REPAIR_ERROR],
                    score=0, evidence=[f"修复异常: {e}"],
                )
                t["quality"] = q.model_dump(mode="json")
    except Exception as e:
        print(f"[table_repair] 加载失败，跳过表格修复与质量评分: {e}", file=sys.stderr)

    # 2d) M5 失败表格兜底：对 quality.status=fail/needs_review 的表，尝试区域裁剪重跑 + 视觉兜底
    # ⚠️ 时序：_run_table_fallback 依赖 step 2c 的 table_repair 已写入 quality.status。
    #    若调换 2c/2d 顺序，quality 不存在 → fallback 静默无效（_run_table_fallback 早退）。
    if tables:
        _run_table_fallback(tables, pdf_path, out_dir,
                            enable_vision_fallback=enable_vision_fallback,
                            vision_model=vision_model)

    # 3) 章节树：从 heading block 构建，并注入封面
    from skills.parse_standard.cover_meta import extract_cover_from_pages, make_cover_section, merge_meta
    cover_info = extract_cover_from_pages(page_results)
    sections = build_section_tree_from_blocks(
        flat_blocks,
        cover_text=cover_info.get("cover_text", ""),
        cover_page=cover_info.get("cover_page", 0),
    )
    meta = merge_meta(
        {"standard_number": "", "title": "", "issuing_org": "",
         "publish_date": "", "implement_date": "", "ics": "", "ccs": ""},
        cover_info.get("meta") or {},
    )

    # 4) 图清单
    figures = []
    for b in flat_blocks:
        if b.get("type") == "figure":
            figures.append({
                "id": f"f{len(figures)+1}",
                "title": b.get("title", ""),
                "page": b.get("page", 0),
                "section_id": "",
                "image_path": "",   # 视觉版不强抽原图，按页+题注定位即可
                "caption_context": b.get("caption", ""),
            })
    # section_id 回填
    flat_secs = flatten_sections(sections)
    for fig in figures:
        for s in flat_secs:
            if fig["title"] and fig["title"][:6] in s["text"]:
                fig["section_id"] = s["id"]; break
            if fig["caption_context"] and fig["caption_context"][:6] in s["text"]:
                fig["section_id"] = s["id"]; break

    # 5) 引用文件
    references = extract_references(flat_secs)

    # 6) 全文（按阅读顺序，供 LLM 兜底语义判断）
    full_text = blocks_to_text(flat_blocks)

    # 7) 解析质量证据（M1+）：schema_version / parse_profile / pages[]
    page_profiles = page_profiles or []
    page_artifacts = page_artifacts or {}
    try:
        from corelib import pdf_profile
        parse_profile = pdf_profile.build_parse_profile(
            page_profiles, default_dpi=default_dpi, fallback_dpi=fallback_dpi, engine=engine)
    except Exception:
        parse_profile = {"pdf_type": "unknown", "default_dpi": default_dpi,
                         "fallback_dpi": fallback_dpi, "engine": engine,
                         "quality_gate_enabled": True, "page_count": len(page_profiles)}

    pages_meta = _build_pages_meta(page_results, page_profiles, page_artifacts)

    return {
        "schema_version": "2.0",
        "parse_profile": parse_profile,
        "pages": pages_meta,
        "doc_id": "",
        "source_file": pdf_path,
        "parsed_at": datetime.now().isoformat(timespec="seconds"),
        "meta": meta,
        "sections": sections,
        "tables": tables,
        "figures": figures,
        "references": references,
        "full_text": full_text,
        "page_count": max((pr.get("page", 0) for pr in page_results), default=0),
    }


def _run_table_fallback(tables, pdf_path, out_dir, *, enable_vision_fallback, vision_model):
    """对 quality=fail/needs_review 的表做兜底：记录 fallback 元数据 + 可选视觉识别。

    本阶段不做裁剪重跑（裁剪重跑需引擎实例，且高DPI已在页级兜底覆盖）；
    主要负责：①记录 fallback.attempts 状态；②若启用视觉兜底则对失败表区域调视觉模型。
    无法可靠修复时，确保 quality.status 保持 needs_review，绝不静默进入指标库。
    """
    try:
        from skills.parse_standard import vision_fallback
    except Exception as e:
        vision_fallback = None
        print(f"[table_fallback] vision_fallback 加载失败: {e}", file=sys.stderr)

    # 兜底候选：fail/needs_review 表，以及 warn 且带 ocr_text_anomaly 的表
    # （ocr_text_anomaly 是水印/小字 OCR 错认，视觉模型可修复）
    failed = []
    for t in tables:
        q = t.get("quality") or {}
        st = q.get("status")
        flags = q.get("flags") or []
        if st in ("fail", "needs_review"):
            failed.append(t)
        elif st == "warn" and "ocr_text_anomaly" in flags:
            failed.append(t)
    if not failed:
        return
    print(f"[table_fallback] {len(failed)} 张表质量不合格或 OCR 异常，记录兜底元数据", flush=True)
    for t in failed:
        fb = t.setdefault("fallback", {"attempts": [], "selected": None})
        fb.setdefault("crop_image", "")  # Task 7：保证 crop_image 字段始终存在
        q = t.get("quality") or {}
        # 默认元数据：已尝试过页级高DPI（若有），仍未修复
        if "page_level_hd" not in fb["attempts"]:
            fb["attempts"].append("page_level_hd_or_first_pass")

        # —— Task 7：为每个兜底候选表记录裁剪证据（cropped 区域 PNG 路径）——
        # 无论是否启用视觉兜底，都渲染裁剪图作为人工复核证据（render_page_crop 在
        # bbox=None 或非法时自动退回整页渲染，整页裁剪仍有复核价值）。
        page_no = t.get("page", 0)
        raw_png = os.path.join(out_dir, "pages", "raw", f"page_{page_no:04d}.png")
        crop_png = raw_png  # 默认指向该页 raw 图（兜底输入）
        bbox = (t.get("structure") or {}).get("table_bbox")
        if page_no:
            try:
                from corelib import pdf_render
                # 有 bbox → 裁剪到表区域；无 bbox → render_page_crop 内部退回整页
                crop_png = os.path.join(out_dir, "pages", "table_crops",
                                        f"{t.get('id','t?')}_p{page_no:04d}.png")
                pdf_render.render_page_crop(pdf_path, page_no, bbox, crop_png, dpi=300)
                if bbox:
                    fb["attempts"].append("table_crop_rerun")
                else:
                    fb["attempts"].append("full_page_crop")
                fb["crop_image"] = os.path.relpath(crop_png, out_dir).replace("\\", "/")
            except Exception as e:
                fb["attempts"].append(f"crop_failed:{e}")
                # 裁剪失败时退回 raw 页图作为证据（若存在），否则置空
                fb["crop_image"] = (os.path.relpath(raw_png, out_dir).replace("\\", "/")
                                    if os.path.exists(raw_png) else "")

        # 视觉兜底（仅当显式启用且有 Key）——只处理该失败表所在页的区域
        # 注意：规格要求"只处理失败表格区域，不处理整份文档"——此处每张失败表单独调用一次，
        # 不等于"整文档调视觉"。无 bbox 时退回整页但仅针对该失败表。
        if enable_vision_fallback and vision_fallback is not None:
            ok, res_or_reason = vision_fallback.try_fallback_table(
                crop_png, model=vision_model)
            if ok:
                from skills.parse_standard import table_repair
                fb["attempts"].append("vision_table_only")
                fb["selected"] = "vision_table_only"
                t["header"] = res_or_reason.get("header", t.get("header", []))
                t["rows"] = res_or_reason.get("rows", t.get("rows", []))
                t["structure"] = res_or_reason.get("structure", t.get("structure", {}))
                t = table_repair.process_table(t)
                q = t.get("quality") or {}
                if q.get("status") == "pass":
                    q.setdefault("evidence", []).append("视觉兜底后通过质量门控")
                else:
                    q.setdefault("evidence", []).append("视觉兜底后仍需复核")
                t["quality"] = q
            else:
                fb["attempts"].append(res_or_reason)  # vision_unavailable / vision_error
                # 降级：保持 needs_review，记录原因
                q.setdefault("evidence", []).append(f"视觉兜底不可用: {res_or_reason}")
                t["quality"] = q
        else:
            # 视觉兜底未启用 → 保持 needs_review，记录待人工复核
            q.setdefault("evidence", []).append("未启用视觉兜底，需人工复核")
            t["quality"] = q


def _build_pages_meta(page_results, page_profiles, page_artifacts):
    """组装 pages[]：合并 PDF 画像 + 页面图工件路径 + OCR 质量(占位, M4 填)。"""
    prof_by_page = {p.get("page"): p for p in (page_profiles or [])}
    res_by_page = {pr.get("page"): pr for pr in (page_results or [])}
    out = []
    all_pages = sorted(set(list(prof_by_page) + list(res_by_page) + list(page_artifacts)))
    for pno in all_pages:
        prof = prof_by_page.get(pno, {})
        art = page_artifacts.get(pno, {})
        res = res_by_page.get(pno, {})
        # OCR 质量占位（M4 由表格质量反算 overall/table_structure）
        ocr_quality = res.get("ocr_quality") or {}
        out.append({
            "page": pno,
            "raw_image": art.get("raw_image", ""),
            "clean_image": art.get("clean_image", ""),
            "ocr_input_image": art.get("ocr_input_image", ""),
            "pdf_text_length": prof.get("pdf_text_length"),
            "image_count": prof.get("image_count"),
            "is_full_page_image": prof.get("is_full_page_image"),
            "watermark_score": art.get("watermark_score"),
            "text_sharpness_score": art.get("text_sharpness_score"),
            "line_integrity_score": art.get("line_integrity_score"),
            "noise_score": art.get("noise_score"),
            "preprocess_strategy": art.get("preprocess_strategy", "none"),
            "strategy_reason": art.get("strategy_reason", ""),
            "ocr_quality": ocr_quality,
            "fallback_attempts": art.get("fallback_attempts", []),
        })
    return out


def merge_tables(flat_blocks):
    """合并 is_continued 的跨页表格。"""
    tables = []
    cur = None
    for b in flat_blocks:
        if b.get("type") != "table":
            continue
        if b.get("is_continued") and cur is not None:
            # 续表：把本页行追加到上一张表
            rows = b.get("rows", [])
            # 若续表首行与主表表头相同（PP-Structure 重复识别了表头），跳过首行
            if rows and cur["header"] and _cells_equal(rows[0], cur["header"]):
                rows = rows[1:]
            cur["rows"].extend(rows)
            cur["raw_html"] = rows_to_html([cur["header"]] + cur["rows"])
        else:
            cur = {
                "id": f"t{len(tables)+1}",
                "title": b.get("title", ""),
                "page": b.get("page", 0),
                "section_id": "",
                "header": b.get("header", []),
                "rows": b.get("rows", []),
                "raw_html": rows_to_html([b.get("header", [])] + b.get("rows", [])),
                "structure": b.get("structure", {}),
            }
            tables.append(cur)
    return tables


def _cells_equal(a, b):
    """两组单元格文本是否相同（去空白）。"""
    if not a or not b or len(a) != len(b):
        return False
    return all(str(x).strip() == str(y).strip() for x, y in zip(a, b))


def _is_note_row(row):
    """是否为表注/说明行：所有非空单元格内容相同（表下说明文字横跨多列）。
    如 ['章编号和标题的设置是必备的...','章编号和标题...','章编号...'] """
    cells = [str(c).strip() for c in row if str(c).strip()]
    if len(cells) < 2:
        return False
    # 所有非空单元格内容一致（长度>4 避免误杀单字数据行）
    first = cells[0]
    if len(first) <= 4:
        return False
    return all(c == first for c in cells[1:])


def build_section_tree_from_blocks(flat_blocks, *, cover_text="", cover_page=0):
    """从 heading blocks 构建章节树，并把首个 heading 前的段落归入「封面」。"""
    nodes = []
    last = None
    para_buf = []
    pre_heading_lines = []
    seen_heading = False
    for b in flat_blocks:
        if b.get("type") == "heading":
            seen_heading = True
            if last:
                last["text"] = "\n".join(para_buf)
            para_buf = []
            num = b.get("number", "").strip()
            level = b.get("level", 1)
            if not level or not isinstance(level, int):
                level = (num.count(".") + 1) if num else 1
            node = {
                "id": f"s{num}" if num else f"h{len(nodes)+1}",
                "number": num, "title": b.get("text", "").strip(),
                "level": level, "text": "", "page": b.get("page", 0),
                "children": [],
                "is_watermark": b.get("is_watermark", False),
                "watermark_reason": b.get("watermark_reason", ""),
            }
            nodes.append(node); last = node
        elif b.get("type") == "paragraph":
            txt = b.get("text", "").strip()
            if not txt:
                continue
            if not seen_heading:
                pre_heading_lines.append(txt)
                continue
            if last is None:
                continue
            # 智能去重（处理 PP-Structure 整页OCR合并段 vs 版面框拆分段）：
            #   - 若 txt 已被某旧段包含 → txt 是拆分版，旧段是合并版 → 删旧段，加 txt
            #   - 若 txt 包含某旧段 → txt 是合并版 → 跳过 txt（保留更原子的旧段）
            #   - 若 txt 与旧段相同 → 跳过
            keep = True
            new_buf = []
            for prev in para_buf:
                p = prev.strip()
                if not p or len(p) < 6:
                    new_buf.append(prev); continue
                if p == txt:
                    keep = False; new_buf.append(prev); continue
                shorter = min(len(txt), len(p))
                if shorter >= 12:
                    if p in txt:
                        # 旧段是 txt 的子串 → txt 是合并版，保留旧段，跳过 txt
                        keep = False; new_buf.append(prev); continue
                    if txt in p:
                        # txt 是旧段的子串 → 旧段是合并版，删旧段（不加到 new_buf）
                        continue
                new_buf.append(prev)
            para_buf = new_buf
            if keep:
                para_buf.append(txt)
    if last:
        last["text"] = "\n".join(para_buf)

    # 扁平 → 树（按 number 前缀）
    root = []; stack = []
    for node in nodes:
        while stack and stack[-1]["level"] >= node["level"]:
            stack.pop()
        (stack[-1]["children"] if stack else root).append(node)
        stack.append(node)

    cover_body = (cover_text or "").strip()
    if not cover_body and pre_heading_lines:
        cover_body = "\n".join(pre_heading_lines)
    if cover_body:
        from skills.parse_standard.cover_meta import dedupe_cover_lines, make_cover_section
        cover_body = "\n".join(dedupe_cover_lines(cover_body.splitlines()))
    if cover_body and not any(n.get("id") == "cover" for n in nodes):
        page_no = cover_page or 1
        if pre_heading_lines:
            page_no = next((b.get("page", 1) for b in flat_blocks
                            if b.get("type") == "paragraph" and (b.get("text") or "").strip()), page_no)
        root.insert(0, make_cover_section(cover_body, page_no))
    return root


def flatten_sections(sections):
    out = []
    def walk(ns):
        for n in ns:
            out.append(n); walk(n["children"])
    walk(sections)
    return out


def extract_references(flat_secs):
    ref_node = None
    for s in flat_secs:
        if "规范性引用文件" in s["title"]:
            ref_node = s; break
    if not ref_node:
        for s in flat_secs:
            if s["number"] == "2" and s["level"] == 1:
                ref_node = s; break
    if not ref_node:
        return {"list": [], "section_id": ""}
    refs = []
    num_re = re.compile(r"((?:GB/T|GB|HG/T|QB/T|YY/T|DB|ISO|IEC|ASTM|JIS)\s*[\d．.\-—]+(?:[-—]\d{4})?)\s*([^\n]+)")
    for line in (ref_node["text"] or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = num_re.search(line)
        if m:
            refs.append({"raw": line, "number": m.group(1).strip(), "title": m.group(2).strip()})
    return {"list": refs, "section_id": ref_node["id"]}


def blocks_to_text(flat_blocks):
    parts = []
    for b in flat_blocks:
        t = b.get("type")
        if t == "heading":
            num = b.get("number", "")
            parts.append(f"\n{num} {b.get('text','')}".strip())
        elif t == "paragraph":
            parts.append(b.get("text", ""))
        elif t == "table":
            parts.append(b.get("title", ""))
            for row in [b.get("header", [])] + b.get("rows", []):
                parts.append(" | ".join(str(c) for c in row))
        elif t == "figure":
            parts.append(b.get("title", "") or b.get("caption", ""))
    return "\n".join(p for p in parts if p)


def rows_to_html(rows):
    if not rows:
        return ""
    h = ["<table>"]
    for i, row in enumerate(rows):
        tag = "th" if i == 0 else "td"
        h.append("<tr>" + "".join(f"<{tag}>{c if c else ''}</{tag}>" for c in row) + "</tr>")
    h.append("</table>")
    return "".join(h)
