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

# 单页像素护栏：防止异常 MediaBox / 超高 DPI 一次分配出几十～上百 GB 位图
MAX_PAGE_PIXELS = 25_000_000  # ≈25MP，约 5000×5000
# 对齐 Paddle max_side≈4000：渲染超过此边长多半会被模型再缩一次，纯浪费
MAX_PAGE_SIDE = 4_000
# OCR 目标最长边（可用 OCR_TARGET_MAX_SIDE 覆盖）；略低于护栏，给预处理留余量
DEFAULT_OCR_TARGET_MAX_SIDE = 3_600
# MediaBox 单边超过此值（pt）视为「像素当点」的巨型扫描页，启用自适应 DPI
LARGE_PAGE_PT_THRESHOLD = 1_200


def _env_int(name: str, default: int) -> int:
    import os
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def ocr_target_max_side() -> int:
    return max(1024, _env_int("OCR_TARGET_MAX_SIDE", DEFAULT_OCR_TARGET_MAX_SIDE))


def dpi_for_target_side(max_side_pt: float, requested_dpi: int, target_max_side: int | None = None) -> int:
    """把 requested_dpi 下调到「渲染后最长边 ≤ target」所需的 DPI。"""
    target = int(target_max_side or ocr_target_max_side())
    max_pt = max(1.0, float(max_side_pt))
    # 理论 DPI：target_px = max_pt * dpi / 72  →  dpi = target * 72 / max_pt
    capped = int(target * 72.0 / max_pt)
    capped = max(72, capped)
    return max(72, min(int(requested_dpi), capped))


def probe_max_page_side_pt(pdf_path: str, sample_pages: int = 3) -> float:
    """抽样前几页，返回 MediaBox 最长边（pt）。失败返回 0。"""
    import fitz

    try:
        doc = fitz.open(pdf_path)
    except Exception:
        return 0.0
    try:
        n = len(doc)
        if n <= 0:
            return 0.0
        sides = []
        for i in range(min(sample_pages, n)):
            r = doc[i].rect
            sides.append(max(float(r.width), float(r.height)))
        return max(sides) if sides else 0.0
    finally:
        doc.close()


def adapt_dpi_plan(
    pdf_path: str,
    dpi: int,
    fallback_dpi: int,
    preface_dpi: int,
    cover_date_dpi: int,
) -> tuple[int, int, int, int, dict]:
    """巨型扫描页自动降 DPI；普通 A4 原样返回。

    返回 (dpi, fallback_dpi, preface_dpi, cover_date_dpi, info)。
    info 含 max_page_pt / adapted / target_max_side。
    """
    import os

    enabled = (os.environ.get("OCR_ADAPTIVE_DPI") or "1").strip().lower() not in {
        "0", "false", "no", "off",
    }
    max_pt = probe_max_page_side_pt(pdf_path)
    target = ocr_target_max_side()
    hd_target = max(target, _env_int("OCR_TARGET_MAX_SIDE_HD", 4_000))
    info = {
        "max_page_pt": round(max_pt, 1),
        "target_max_side": target,
        "hd_target_max_side": hd_target,
        "adapted": False,
        "enabled": enabled,
    }
    if not enabled or max_pt < LARGE_PAGE_PT_THRESHOLD:
        return dpi, fallback_dpi, preface_dpi, cover_date_dpi, info

    new_dpi = dpi_for_target_side(max_pt, dpi, target)
    new_fb = dpi_for_target_side(max_pt, fallback_dpi, hd_target)
    new_pref = dpi_for_target_side(max_pt, preface_dpi, hd_target)
    new_cov = dpi_for_target_side(max_pt, cover_date_dpi, hd_target)
    info["adapted"] = (
        new_dpi != dpi
        or new_fb != fallback_dpi
        or new_pref != preface_dpi
        or new_cov != cover_date_dpi
    )
    info["dpi"] = {"from": dpi, "to": new_dpi}
    info["fallback_dpi"] = {"from": fallback_dpi, "to": new_fb}
    info["preface_dpi"] = {"from": preface_dpi, "to": new_pref}
    info["cover_date_dpi"] = {"from": cover_date_dpi, "to": new_cov}
    return new_dpi, new_fb, new_pref, new_cov, info


def _dpi_for_clip(clip, base_dpi: int, target_max_side: int | None = None) -> int:
    """缩心裁切后：把 DPI 抬到让内容最长边接近 OCR 目标边长。"""
    target = int(target_max_side or ocr_target_max_side())
    try:
        max_pt = max(float(clip.width), float(clip.height))
    except Exception:
        return int(base_dpi)
    if max_pt <= 1:
        return int(base_dpi)
    ideal = int(target * 72.0 / max_pt)
    # 上限避免单页过大；下限不低于原 DPI
    return max(int(base_dpi), min(ideal, 420))


def _safe_zoom_for_rect(width_pt: float, height_pt: float, dpi: int) -> float:
    """按目标 DPI 计算 zoom，必要时自动下调以免超过像素护栏。"""
    zoom = float(dpi) / 72.0
    w = max(0.0, float(width_pt)) * zoom
    h = max(0.0, float(height_pt)) * zoom
    if w <= 0 or h <= 0:
        return zoom
    scale = 1.0
    pixels = w * h
    max_pixels = _env_int("OCR_MAX_PAGE_PIXELS", MAX_PAGE_PIXELS)
    max_side = _env_int("OCR_MAX_PAGE_SIDE", MAX_PAGE_SIDE)
    if pixels > max_pixels:
        scale = min(scale, (max_pixels / pixels) ** 0.5)
    side = max(w, h) * scale
    if side > max_side:
        scale = min(scale, max_side / max(w, h))
    return zoom * scale


def _pixmap_for_page(page, dpi: int, clip=None):
    import fitz

    rect = clip if clip is not None else page.rect
    zoom = _safe_zoom_for_rect(rect.width, rect.height, dpi)
    matrix = fitz.Matrix(zoom, zoom)
    if zoom < (dpi / 72.0) * 0.999:
        print(
            f"[pdf_render] 页尺寸过大，DPI {dpi}→有效缩放 {zoom * 72:.0f} "
            f"(rect={rect.width:.1f}x{rect.height:.1f}pt)",
            flush=True,
        )
    return page.get_pixmap(matrix=matrix, clip=clip, alpha=False)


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

    results = []
    for pno in range(start_page - 1, end_page):
        page = doc[pno]
        from corelib import pdf_profile
        clip = pdf_profile.detect_inset_content_clip(page)
        use_dpi = _dpi_for_clip(clip, dpi) if clip is not None else dpi
        pix = _pixmap_for_page(page, use_dpi, clip=clip)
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
    对「缩心扫描」（内容缩在页心）自动按内容框裁切后再渲染，避免 OCR 有效 DPI 过低。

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
    raw_manifest_path = os.path.join(raw_dir, "raw_manifest.json")

    from corelib.cache_manifest import compute_file_sha256
    source_sha256 = compute_file_sha256(pdf_path)
    inset_enabled = (os.environ.get("OCR_INSET_CROP") or "1").strip().lower() not in {"0", "false", "no", "off"}

    manifest_match = False
    if os.path.exists(raw_manifest_path):
        try:
            import json
            with open(raw_manifest_path, "r", encoding="utf-8") as f_rm:
                rm_data = json.load(f_rm)
            if (
                rm_data.get("source_sha256") == source_sha256
                and rm_data.get("dpi") == dpi
                and rm_data.get("ocr_inset_crop") == inset_enabled
            ):
                manifest_match = True
        except Exception:
            manifest_match = False

    doc = fitz.open(pdf_path)
    n = len(doc)
    if end_page is None or end_page > n:
        end_page = n

    results = []
    page_profiles = []
    inset_n = 0
    for pno in range(start_page - 1, end_page):
        page = doc[pno]
        profile = pdf_profile.profile_page(page, pno + 1)
        clip = None
        use_dpi = dpi
        if profile.get("is_inset_scan") and profile.get("content_clip"):
            try:
                clip = fitz.Rect(profile["content_clip"])
                use_dpi = _dpi_for_clip(clip, dpi)
                inset_n += 1
            except Exception:
                clip = None
                use_dpi = dpi
        fname = f"page_{pno+1:04d}.png"
        fpath = os.path.join(raw_dir, fname)
        if not manifest_match or not os.path.exists(fpath) or os.path.getsize(fpath) == 0:
            pix = _pixmap_for_page(page, use_dpi, clip=clip)
            pix.save(fpath)
        results.append((pno + 1, fpath))
        page_profiles.append(profile)
    doc.close()

    try:
        import json
        with open(raw_manifest_path, "w", encoding="utf-8") as f_rm:
            json.dump({
                "source_sha256": source_sha256,
                "dpi": dpi,
                "pages": len(results),
                "ocr_inset_crop": inset_enabled,
            }, f_rm, ensure_ascii=False, indent=2)
    except Exception:
        pass

    if inset_n:
        print(
            f"[pdf_render] 缩心扫描裁切：{inset_n}/{len(results)} 页按内容框放大渲染",
            flush=True,
        )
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

    pix = _pixmap_for_page(page, dpi, clip=clip)
    pix.save(out_path)
    doc.close()
    return out_path


def render_page_hd(pdf_path: str, page_no: int, out_path: str, dpi: int = 260):
    """以高 DPI 重新渲染（扫描页兜底用）；缩心页自动裁内容框。"""
    import fitz
    from corelib import pdf_profile

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    doc = fitz.open(pdf_path)
    if page_no < 1 or page_no > len(doc):
        doc.close()
        raise ValueError(f"page_no {page_no} 越界（共 {len(doc)} 页）")
    page = doc[page_no - 1]
    clip = pdf_profile.detect_inset_content_clip(page)
    use_dpi = _dpi_for_clip(clip, dpi) if clip is not None else dpi
    pix = _pixmap_for_page(page, use_dpi, clip=clip)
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
