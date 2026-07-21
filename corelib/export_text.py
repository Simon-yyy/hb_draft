# -*- coding: utf-8 -*-
"""
export_text：把识别结果（intermediate.json）导出为易读的 .md 文本存档。

输出 output/<doc_id>/识别文本.md，内容按阅读顺序整理：
  - 封面元信息
  - 章节标题（用 # 层级表示）
  - 正文段落
  - 表格（标准 Markdown 表格）
  - 规范性引用文件清单
  - 图清单
  - 水印/页眉页脚标注（标记项集中列出，正文位置加 [水印] 标记）

用法：
  python scripts/export_text.py output/<doc_id>/intermediate.json
  python scripts/export_text.py output/<doc_id>        # 传目录也行
"""
import argparse
import json
import os
import sys


def export(intermediate_path, out_path=None, *, name="ocr_text.md"):
    """导出整篇 OCR 还原文本为 md。
    name: 输出文件名（默认 ocr_text.md）。"""
    data = json.load(open(intermediate_path, encoding="utf-8"))
    out_dir = os.path.dirname(intermediate_path)
    from skills.parse_standard.cover_meta import enrich_intermediate_cover
    data = enrich_intermediate_cover(data, out_dir, persist=True)
    doc_id = data.get("doc_id", "")
    out_path = out_path or os.path.join(out_dir, name)

    lines = []
    # 标题与封面元信息
    meta = data.get("meta", {})
    sn = meta.get("standard_number", "") or doc_id
    title = meta.get("title", "") or doc_id
    lines.append(f"# {sn}")
    if meta.get("title"):
        lines.append(f"**{meta['title']}**")
    meta_bits = []
    if meta.get("ics"): meta_bits.append(meta["ics"])
    if meta.get("ccs"): meta_bits.append(f"CCS {meta['ccs']}" if not str(meta["ccs"]).startswith("CCS") else meta["ccs"])
    if meta.get("issuing_org"): meta_bits.append(f"发布：{meta['issuing_org']}")
    if meta.get("publish_date"): meta_bits.append(f"发布日期：{meta['publish_date']}")
    if meta.get("implement_date"): meta_bits.append(f"实施日期：{meta['implement_date']}")
    if meta_bits:
        lines.append("　".join(meta_bits))
    lines.append(f"> 来源：{os.path.basename(data.get('source_file',''))} ｜ 页数：{data.get('page_count','')} ｜ 解析：{data.get('parsed_at','')}")
    lines.append("")

    # 封面正文（若章节树中已有「封面」节，正文区会再输出一次；此处给顶部摘要）
    cover_secs = [s for s in data.get("sections", []) if s.get("id") == "cover" or s.get("title") == "封面"]
    if cover_secs and cover_secs[0].get("text", "").strip():
        from skills.parse_standard.cover_meta import dedupe_cover_lines
        cover_txt = "\n".join(dedupe_cover_lines(cover_secs[0]["text"].splitlines()))
        cover_secs[0]["text"] = cover_txt
        lines.append("## 封面")
        lines.append("")
        lines.append(cover_txt)
        lines.append("")
        lines.append("---")
        lines.append("")

    # 收集水印标记文本，用于正文中标注
    wm_texts = set()
    def collect_wm(ns):
        for n in ns:
            if n.get("is_watermark"):
                wm_texts.add(n.get("title", ""))
            collect_wm(n.get("children", []))
    collect_wm(data.get("sections", []))

    # 水印标注说明
    wm_path = os.path.join(os.path.dirname(intermediate_path), "watermarks.json")
    has_wm = os.path.exists(wm_path)

    # 正文：章节树
    lines.append("---")
    lines.append("")
    lines.append("## 正文")
    lines.append("")

    def emit_sections(nodes, depth=0):
        for n in nodes:
            if n.get("id") == "cover" or n.get("title") == "封面":
                continue
            num = n.get("number", "")
            ttl = n.get("title", "")
            is_wm = n.get("is_watermark", False)
            wm_tag = "  `[水印嫌疑·{0}]`".format(n.get("watermark_reason", "")) if is_wm else ""
            # 标题层级：一级章用 ##，二级 ###，依此类推（限制最深到 ######）
            level = min(2 + n.get("level", 1) - 1, 6)
            prefix = f"{num} " if num else ""
            lines.append(f"{'#' * level} {prefix}{ttl}{wm_tag}")
            lines.append("")
            text = n.get("text", "").strip()
            if text:
                lines.append(text)
                lines.append("")
            trunc = n.get("title_may_be_truncated")
            if trunc:
                lines.append("> ⚠️ 此标题可能被截断，请对照原文核对完整标题。")
                lines.append("")
            emit_sections(n.get("children", []), depth + 1)

    emit_sections(data.get("sections", []))

    # 表格（集中列出，便于查看）
    tables = data.get("tables", [])
    if tables:
        lines.append("---")
        lines.append("")
        lines.append("## 表格")
        lines.append("")
        for t in tables:
            ttl = t.get("title", "") or f"（无表题，p{t.get('page','')}）"
            lines.append(f"### {ttl}")
            lines.append("")
            header = t.get("header", [])
            rows = t.get("rows", [])
            if header and rows:
                lines.append("| " + " | ".join(_cell(c) for c in header) + " |")
                lines.append("|" + "|".join(["---"] * len(header)) + "|")
                for r in rows:
                    # 补齐列数
                    r2 = list(r) + [""] * (len(header) - len(r))
                    lines.append("| " + " | ".join(_cell(c) for c in r2[:len(header)]) + " |")
            else:
                lines.append("（空表）")
            lines.append("")

    # 图清单
    figures = data.get("figures", [])
    if figures:
        lines.append("---")
        lines.append("")
        lines.append("## 图清单")
        lines.append("")
        for f in figures:
            ttl = f.get("title", "") or "（无图题）"
            lines.append(f"- {ttl} （p{f.get('page','')}）")
        lines.append("")

    # 规范性引用文件
    refs = data.get("references", {}).get("list", [])
    if refs:
        lines.append("---")
        lines.append("")
        lines.append("## 规范性引用文件")
        lines.append("")
        for r in refs:
            lines.append(f"- {r.get('number','')} {r.get('title','')}")
        lines.append("")

    # 水印标注汇总
    if has_wm:
        lines.append("---")
        lines.append("")
        lines.append("## 水印 / 页眉页脚标注")
        lines.append("")
        lines.append("> 以下为跨页重复检测到的水印/页眉页脚，原文已保留，此处集中列出供核对。")
        lines.append("")
        sigs = json.load(open(wm_path, encoding="utf-8"))
        for s in sigs:
            tilt = f"，倾斜{s.get('angle',0)}°" if abs(s.get("angle", 0)) > 5 else ""
            lines.append(f"- `{s.get('text','')}` （{s.get('freq','')}页，y≈{s.get('approx_cy','')}{tilt}）")
        lines.append("")

    # 纯文本全文（兜底，便于检索/复制）
    full = data.get("full_text", "").strip()
    if full:
        lines.append("---")
        lines.append("")
        lines.append("## 全文（纯文本）")
        lines.append("")
        lines.append("```")
        lines.append(full)
        lines.append("```")
        lines.append("")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


def _cell(c):
    """表格单元格转 Markdown：换行→空格，| 转义。"""
    return str(c).replace("\n", " ").replace("\r", " ").replace("|", "\\|").strip()


def blocks_to_md(blocks):
    """把单页的 blocks（pages/page_XXXX.json 的 blocks 字段）转成 md 片段。
    供审核Agent用：把该页 OCR 结果渲染成文本，和原图一起送视觉模型比对。"""
    parts = []
    for b in blocks:
        t = b.get("type")
        if t == "heading":
            num = b.get("number", "")
            parts.append(f"## {num} {b.get('text','')}".strip())
        elif t == "paragraph":
            txt = b.get("text", "").strip()
            if txt:
                parts.append(txt)
        elif t == "table":
            ttl = b.get("title", "")
            if ttl:
                parts.append(f"**{ttl}**")
            header = b.get("header", [])
            rows = b.get("rows", [])
            if header and rows:
                parts.append("| " + " | ".join(_cell(c) for c in header) + " |")
                parts.append("|" + "|".join(["---"] * len(header)) + "|")
                for r in rows:
                    r2 = list(r) + [""] * (len(header) - len(r))
                    parts.append("| " + " | ".join(_cell(c) for c in r2[:len(header)]) + " |")
        elif t == "figure":
            ttl = b.get("title", "") or b.get("caption", "")
            if ttl:
                parts.append(f"*[{ttl}]*")
    return "\n".join(parts)


def page_md_fragment(out_dir, page_no):
    """读取 pages/page_XXXX.json，返回该页 OCR 结果的 md 片段。"""
    import os
    p = os.path.join(out_dir, "pages", f"page_{page_no:04d}.json")
    if not os.path.exists(p):
        return ""
    pdata = json.load(open(p, encoding="utf-8"))
    return blocks_to_md(pdata.get("blocks", []))


def main():
    ap = argparse.ArgumentParser(description="OCR识别文本导出为 .md")
    ap.add_argument("input", help="intermediate.json 或其所在目录")
    ap.add_argument("--out", default="", help="输出路径（默认 output/<doc_id>/ocr_text.md）")
    ap.add_argument("--name", default="ocr_text.md", help="输出文件名（默认 ocr_text.md）")
    args = ap.parse_args()

    target = args.input
    if os.path.isdir(target):
        target = os.path.join(target, "intermediate.json")
    if not os.path.exists(target):
        print(f"[error] 找不到 {target}"); sys.exit(1)
    out = export(target, args.out or None, name=args.name)
    print(f"[ok] OCR文本已导出 -> {out}")


if __name__ == "__main__":
    main()
