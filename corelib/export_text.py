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


def export(intermediate_path, out_path=None, *, name="ocr_text.md", export_tables: bool = True, strict: bool = False):
    """导出整篇 OCR 还原文本为高规格排版 md，并同步生成第 7 个核心交付物 tables.md。
    name: 输出文件名（默认 ocr_text.md）。
    export_tables: 是否同步导出独立表格清单（默认 True，写入 tables.md）。
    strict: 严格模式，排版失败时直接抛出异常，拒绝退化为简化文本。"""
    with open(intermediate_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    out_dir = os.path.dirname(intermediate_path)
    try:
        from skills.parse_standard.cover_meta import enrich_intermediate_cover
        data = enrich_intermediate_cover(data, out_dir, persist=True)
    except Exception:
        pass

    out_path = out_path or os.path.join(out_dir, name)

    # 优先导入顶层或同级高级排版格式化工具（统一有包名导入）
    try:
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
        try:
            from scripts.format_standard_md import format_standard_to_pretty_md, format_tables_to_pretty_md
        except ImportError:
            from format_standard_md import format_standard_to_pretty_md, format_tables_to_pretty_md

        pretty_md = format_standard_to_pretty_md(data, doc_dir=out_dir)
        if export_tables:
            tables_md = format_tables_to_pretty_md(data)
            tables_path = os.path.join(out_dir, "tables.md")
            with open(tables_path, "w", encoding="utf-8") as ft:
                ft.write(tables_md)
    except Exception as e:
        if strict:
            raise RuntimeError(f"export_text failed in strict mode: {e}") from e
        meta_sn = (data.get('meta') or {}).get('standard_number', '') if isinstance(data.get('meta'), dict) else ''
        full_text = data.get('full_text') or ''
        if not full_text:
            raise RuntimeError(f"export_text failed: no full_text for fallback in {intermediate_path}") from e
        # 降级：仅在非 strict 且有全文时临时回退
        pretty_md = f"# {meta_sn}\n\n{full_text}"

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(pretty_md)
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
