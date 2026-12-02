# -*- coding: utf-8 -*-
"""
scripts/preview_source_alignment.py

页面级原稿对齐预览工具 (Source Alignment Visualizer)：
1. 逐页对照显示：原始渲染图、OCR 输入图、版面块 bbox 与阅读顺序、保真正文输出；
2. 呈现空间映射与差异标记；
3. 输出交互式 HTML 预览报告供质检核验。

用法：
  python scripts/preview_source_alignment.py --doc-dir /path/to/doc --out preview.html
"""

import os
import sys
import json
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.source_render import render_source_faithful_md


def generate_alignment_preview_html(doc_dir: str, out_html_path: str) -> str:
    """生成逐页对齐检查 HTML 报告"""
    d_path = Path(doc_dir)
    inter_path = d_path / "intermediate.json"
    if not inter_path.exists():
        inter_path = d_path / "intermediate_specified.json"
    if not inter_path.exists():
        raise FileNotFoundError(f"未找到 intermediate.json 在 {doc_dir}")

    with open(inter_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    meta = data.get("meta") or {}
    std_no = meta.get("standard_number") or d_path.name
    title = meta.get("title") or ""
    pages = data.get("pages") or []

    faithful_md, source_map = render_source_faithful_md(data, doc_dir=str(d_path))

    html = [
        "<!DOCTYPE html>",
        "<html lang='zh-CN'>",
        "<head>",
        "<meta charset='utf-8'>",
        f"<title>原稿对齐预览 - {std_no} {title}</title>",
        "<style>",
        "  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 20px; background: #f8fafc; color: #1e293b; }",
        "  h1, h2 { color: #0f172a; }",
        "  .card { background: #fff; border-radius: 8px; padding: 20px; margin-bottom: 24px; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }",
        "  .page-row { display: flex; gap: 20px; margin-top: 15px; flex-wrap: wrap; }",
        "  .col { flex: 1; min-width: 320px; background: #f1f5f9; padding: 12px; border-radius: 6px; }",
        "  .col img { max-width: 100%; border: 1px solid #cbd5e1; border-radius: 4px; }",
        "  .block-item { background: #fff; border: 1px solid #e2e8f0; padding: 8px; margin-bottom: 8px; border-radius: 4px; font-size: 13px; }",
        "  .tag { display: inline-block; padding: 2px 6px; border-radius: 4px; font-size: 11px; font-weight: bold; }",
        "  .tag-heading { background: #dbeafe; color: #1e40af; }",
        "  .tag-table { background: #fef3c7; color: #92400e; }",
        "  .tag-paragraph { background: #e2e8f0; color: #334155; }",
        "  .tag-figure { background: #fce7f3; color: #9d174d; }",
        "  pre { background: #1e293b; color: #f8fafc; padding: 12px; border-radius: 6px; overflow-x: auto; font-size: 12px; }",
        "</style>",
        "</head>",
        "<body>",
        f"<h1>原稿保真对齐视觉预览：{std_no} {title}</h1>",
        f"<div class='card'><p><strong>源文件</strong>: <code>{data.get('source_file', '—')}</code> | <strong>SHA-256</strong>: <code>{data.get('source_sha256', '—')[:16]}...</code> | <strong>证据模式</strong>: <code>{source_map.get('fidelity_mode')}</code> | <strong>总页数</strong>: {len(pages)}</p></div>"
    ]

    for p in pages:
        pno = p.get("page", 0)
        blocks = p.get("blocks", [])
        raw_img = p.get("raw_image") or f"pages/raw/page_{pno:04d}.png"
        ocr_img = p.get("ocr_input_image") or f"pages/ocr_input/page_{pno:04d}.png"

        html.append(f"<div class='card'><h2>第 {pno} 页 (Blocks: {len(blocks)})</h2>")
        html.append("<div class='page-row'>")

        # 列 1: 图像
        html.append("<div class='col'><h3>原始图 vs OCR输入图</h3>")
        html.append(f"<p><small>Raw: {raw_img}</small></p>")
        html.append(f"<img src='{raw_img}' alt='第{pno}页原图' onerror=\"this.style.display='none'\">")
        if ocr_img and ocr_img != raw_img:
            html.append(f"<p><small>OCR Input: {ocr_img}</small></p>")
            html.append(f"<img src='{ocr_img}' alt='第{pno}页预处理图' onerror=\"this.style.display='none'\">")
        html.append("</div>")

        # 列 2: 识别块与坐标
        html.append("<div class='col'><h3>物理版面块与阅读顺序</h3>")
        for b_idx, b in enumerate(blocks):
            b_type = b.get("type", "unknown")
            bbox = b.get("bbox", [0, 0, 0, 0])
            txt = (b.get("text") or b.get("title") or "")[:100]
            tag_cls = f"tag tag-{b_type}" if b_type in ("heading", "table", "paragraph", "figure") else "tag tag-paragraph"
            html.append(f"<div class='block-item'><span class='{tag_cls}'>{b_type}</span> <strong>#{b_idx}</strong> bbox: <code>{bbox}</code><br>{txt}</div>")
        html.append("</div>")

        html.append("</div></div>")

    # 末尾展示生成的保真正文预览
    html.append("<div class='card'><h2>保真正文生成快照预览 (ocr_text_specified.md)</h2>")
    html.append(f"<pre>{faithful_md[:3000]}\n\n... (略去后续 {max(0, len(faithful_md)-3000)} 字) ...</pre></div>")

    html.append("</body></html>")
    full_html = "\n".join(html)

    out_p = Path(out_html_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with open(out_p, "w", encoding="utf-8") as f:
        f.write(full_html)

    return str(out_p)


def main():
    ap = argparse.ArgumentParser(description="生成原稿保真对齐视觉预览报告")
    ap.add_argument("--doc-dir", required=True, help="标准目录路径")
    ap.add_argument("--out", default="preview_alignment.html", help="输出 HTML 路径")
    args = ap.parse_args()

    out_file = generate_alignment_preview_html(args.doc_dir, args.out)
    print(f"[ok] 原稿对齐预览报告已生成 -> {out_file}")


if __name__ == "__main__":
    main()
