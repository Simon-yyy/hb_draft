# -*- coding: utf-8 -*-
"""
PDF 页面渲染工具：把每页渲染成 PNG（绕开 CID/Identity-H 字体编码问题，
让视觉模型"看图"而非读文字层）。

被 parse_standard 调用，也可单独使用：
  python scripts/pdf_render.py <pdf> --out-dir output/<doc_id>/pages --dpi 200
"""
import argparse
import os
import sys


def render_pdf_to_pages(pdf_path: str, out_dir: str, dpi: int = 200, start_page: int = 1, end_page: int = None):
    """渲染 PDF 每页为 PNG。返回 [(page_no, png_path), ...]。

    兼容旧调用方（旧版本统一写到 pages/page_XXXX.png）。
    新流水线应改用 render_pdf_to_versions，把原始渲染图写到 pages/raw/。
    """
    import fitz

    os.makedirs(out_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    n = len(doc)
    if end_page is None or end_page > n:
        end_page = n
    # dpi → 缩放矩阵。fitz 默认 72dpi。
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    results = []
    for pno in range(start_page - 1, end_page):
        page = doc[pno]
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        fname = f"page_{pno+1:04d}.png"
        fpath = os.path.join(out_dir, fname)
        pix.save(fpath)
        results.append((pno + 1, fpath))
    doc.close()
    return results


def render_pdf_to_versions(pdf_path: str, out_dir: str, dpi: int = 180,
                            start_page: int = 1, end_page: int = None):
    """新版渲染：原始渲染图只写一次到 pages/raw/page_XXXX.png（永不被清洗覆盖）。

    同时采集每页 PDF 画像（文字层/图片/尺寸/整页图判定）。

    返回 (results, page_profiles)：
      results        = [(page_no, raw_png_abs_path), ...]
      page_profiles  = [profile_dict, ...]   （见 pdf_profile.profile_page）

    pages/clean/ 与 pages/ocr_input/ 不在此创建——由 preprocess 模块按策略生成。
    本函数只负责"原始渲染 + 画像"，保证 raw 是真正的原图证据。
    """
    import fitz
    from corelib import pdf_profile

    raw_dir = os.path.join(out_dir, "pages", "raw")
    os.makedirs(raw_dir, exist_ok=True)

    doc = fitz.open(pdf_path)
    n = len(doc)
    if end_page is None or end_page > n:
        end_page = n
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    results = []
    page_profiles = []
    for pno in range(start_page - 1, end_page):
        page = doc[pno]
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        fname = f"page_{pno+1:04d}.png"
        fpath = os.path.join(raw_dir, fname)
        pix.save(fpath)
        results.append((pno + 1, fpath))
        page_profiles.append(pdf_profile.profile_page(page, pno + 1))
    doc.close()
    return results, page_profiles


def render_page_crop(pdf_path: str, page_no: int, bbox, out_path: str, dpi: int = 300):
    """高 DPI 渲染指定页的指定矩形区域为 PNG（供失败表格区域裁剪重跑）。

    bbox: [x0, y0, x1, y1]（PDF 点坐标，左上原点，与 fitz 一致）。
    返回输出路径；区域非法时回退为整页渲染。
    """
    import fitz

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    doc = fitz.open(pdf_path)
    if page_no < 1 or page_no > len(doc):
        doc.close()
        raise ValueError(f"page_no {page_no} 越界（共 {len(doc)} 页）")
    page = doc[page_no - 1]
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)

    try:
        x0, y0, x1, y1 = [float(v) for v in bbox]
        clip = fitz.Rect(x0, y0, x1, y1)
        if clip.is_empty or clip.is_infinite or clip.width <= 0 or clip.height <= 0:
            clip = None
        # bbox 越界保护：与页面相交
        if clip is not None:
            clip = clip & page.rect
            if clip.is_empty or clip.width <= 0:
                clip = None
    except (TypeError, ValueError):
        clip = None

    pix = page.get_pixmap(matrix=matrix, clip=clip, alpha=False)
    pix.save(out_path)
    doc.close()
    return out_path


def render_page_hd(pdf_path: str, page_no: int, out_path: str, dpi: int = 260):
    """以高 DPI 重新整页渲染（扫描页兜底用）。"""
    import fitz

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    doc = fitz.open(pdf_path)
    if page_no < 1 or page_no > len(doc):
        doc.close()
        raise ValueError(f"page_no {page_no} 越界（共 {len(doc)} 页）")
    page = doc[page_no - 1]
    zoom = dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    pix.save(out_path)
    doc.close()
    return out_path


def main():
    ap = argparse.ArgumentParser(description="PDF 渲染为每页 PNG")
    ap.add_argument("pdf")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--start", type=int, default=1, help="起始页(1-based)")
    ap.add_argument("--end", type=int, default=None, help="结束页(含)，默认到末页")
    ap.add_argument("--mode", choices=["legacy", "versions"], default="legacy",
                    help="legacy=写到 out-dir/page_XXXX.png(旧) / versions=写到 out-dir/pages/raw/ 并采集画像")
    args = ap.parse_args()

    if args.mode == "versions":
        pages, profiles = render_pdf_to_versions(args.pdf, args.out_dir, args.dpi, args.start, args.end)
        import json
        with open(os.path.join(args.out_dir, "pages", "page_profiles.json"), "w", encoding="utf-8") as f:
            json.dump(profiles, f, ensure_ascii=False, indent=2)
        print(f"[ok] versions 渲染 {len(pages)} 页 -> {args.out_dir}/pages/raw/")
    else:
        pages = render_pdf_to_pages(args.pdf, args.out_dir, args.dpi, args.start, args.end)
        print(f"[ok] 渲染 {len(pages)} 页 -> {args.out_dir}")
    for pno, p in pages[:3]:
        print(f"  p{pno}: {p}")
    if len(pages) > 3:
        print(f"  ... (共 {len(pages)} 页)")


if __name__ == "__main__":
    main()
