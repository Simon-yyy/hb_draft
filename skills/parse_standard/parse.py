# -*- coding: utf-8 -*-
"""
parse_standard（视觉大模型驱动版）

流程：
  1. PyMuPDF 把 PDF 每页渲染成 PNG（绕开 CID/Identity-H 字体编码乱码）
  2. 视觉大模型逐页识别 → 每页结构化 JSON（标题/正文/表/图）
  3. 跨页合并：拼接正文、合并跨页表格、构建章节树、提取引用
  4. 输出统一中间格式 intermediate.json（契约见根目录 schema.md）

支持断点续跑：每页结果单独存 pages/page_XXXX.json，已存在则跳过（省 token）。

用法：
  python skills/parse_standard/parse.py <pdf> [--doc-id ID] [--out output/<id>]
       [--start 1] [--end N] [--dpi 180] [--page-only N] [--model glm-4.5v]
"""
import argparse
import json
import os
import sys

from corelib import pdf_render
from corelib.llm_client import vision_json
from skills.parse_standard import prompts
from skills.parse_standard.assemble import assemble

try:
    from corelib.mem_limit import apply_address_space_limit_gb
    _mem = apply_address_space_limit_gb()
    if _mem:
        print(f"[mem-limit] parse RLIMIT_AS≤{_mem:g}GiB", flush=True)
except Exception:
    pass


def parse_pages(pdf_path, out_dir, *, start=1, end=None, dpi=180,
                page_only=None, model=None, engine="paddle", rm_watermark=True,
                fallback_dpi=260, enable_scan_fallback=True,
                enable_vision_fallback=False, enable_preface_recover=True,
                preface_dpi=280, enable_cover_date_recover=True,
                cover_date_dpi=300):
    """渲染并逐页识别。engine: 'paddle'(本地GPU) 或 'vision'(视觉API)。

    证据保全（M1+）：原始渲染图只写一次到 pages/raw/，永不被清洗覆盖；
    pages/clean/ 与 pages/ocr_input/ 由 preprocess 模块按策略生成。
    旧路径 pages/page_XXXX.png 仍写一份 ocr_input 的拷贝（软兼容旧 audit）。

    rm_watermark: 是否做水印预处理（M2 起为策略化，而非固定二值化）。

    M5 扫描兜底：
    fallback_dpi: 扫描页/失败页高 DPI 重跑分辨率（默认260）。
    enable_scan_fallback: 是否对扫描页在首跑质量不佳时自动高 DPI 重跑（默认 True）。
    enable_vision_fallback: 是否对失败表区域启用视觉模型兜底（默认 False；无 Key 时降级为人工复核）。
    enable_preface_recover: 起草单位缺失时对第 2–5 页高清补扫（默认 True）。
    preface_dpi: 前言补扫分辨率（默认 280）。
    enable_cover_date_recover: 发布/实施日期缺失时对第 1 页底部高清裁剪补扫（默认 True）。
    cover_date_dpi: 封面日期补扫 DPI（默认 300）。

    巨型扫描页（MediaBox 单边 ≥1200pt）默认自适应降 DPI（OCR_ADAPTIVE_DPI=0 可关），
    避免 2480×3507pt 一类页面被渲成超大图再被 Paddle 压回 4000 边。

    返回 (results, page_profiles, page_artifacts)：
      results          = [page_result_dict, ...]    每页 OCR 结果（缓存于 pages/page_XXXX.json）
      page_profiles    = [pdf 画像 dict, ...]
      page_artifacts   = {page_no: {raw/clean/ocr_input 路径 + 预处理评分}}
    """
    pages_dir = os.path.join(out_dir, "pages")
    dpi, fallback_dpi, preface_dpi, cover_date_dpi, dpi_info = pdf_render.adapt_dpi_plan(
        pdf_path, dpi, fallback_dpi, preface_dpi, cover_date_dpi)
    if dpi_info.get("adapted"):
        print(
            f"[pdf_render] 大页自适应 DPI：max_pt={dpi_info.get('max_page_pt')} "
            f"dpi {dpi_info['dpi']['from']}→{dpi_info['dpi']['to']} "
            f"fallback {dpi_info['fallback_dpi']['from']}→{dpi_info['fallback_dpi']['to']} "
            f"preface {dpi_info['preface_dpi']['from']}→{dpi_info['preface_dpi']['to']} "
            f"cover {dpi_info['cover_date_dpi']['from']}→{dpi_info['cover_date_dpi']['to']} "
            f"(target_side≤{dpi_info.get('target_max_side')})",
            flush=True,
        )
    # 1) 渲染到 pages/raw/ 并采集 PDF 画像（raw 永不被覆盖）
    raw_pages, page_profiles = pdf_render.render_pdf_to_versions(
        pdf_path, out_dir, dpi=dpi,
        start_page=(start or 1), end_page=end)
    profile_by_page = {p["page"]: p for p in page_profiles}

    # 2) 预处理：生成 pages/clean/ 与 pages/ocr_input/（M2 策略化）
    page_artifacts = {}   # page_no -> {raw/clean/ocr_input 路径 + 评分}
    clean_dir = os.path.join(pages_dir, "clean")
    ocr_input_dir = os.path.join(pages_dir, "ocr_input")
    os.makedirs(clean_dir, exist_ok=True)
    os.makedirs(ocr_input_dir, exist_ok=True)

    # 策略化预处理（M2）；rm_watermark=False 时跳过（ocr_input=raw）
    try:
        from corelib import preprocess
    except Exception as e:
        print(f"[preprocess] 加载失败，退回 none 策略: {e}", file=sys.stderr)
        preprocess = None

    for pno, raw_png in raw_pages:
        if preprocess is not None and rm_watermark:
            art = preprocess.process_page(
                raw_png,
                os.path.join(clean_dir, f"page_{pno:04d}.png"),
                os.path.join(ocr_input_dir, f"page_{pno:04d}.png"),
            )
        else:
            art = preprocess_none(raw_png, clean_dir, ocr_input_dir, pno) if preprocess else None
            if art is None:
                art = _default_artifacts(out_dir, pno, raw_png, clean_dir, ocr_input_dir)
        # 补全 raw 相对路径，并把 clean/ocr_input 也统一转成相对 out_dir
        art["raw_image"] = _rel(out_dir, raw_png)
        for _k in ("clean_image", "ocr_input_image"):
            if _k in art and art[_k]:
                art[_k] = _rel(out_dir, art[_k])
        page_artifacts[pno] = art

    # 3) 选定每页 OCR 输入图（ocr_input，优先新版目录；缺则回退 raw）
    png_pages = []
    for pno, raw_png in raw_pages:
        art = page_artifacts.get(pno, {})
        ocr_in = art.get("ocr_input_image")
        ocr_abs = os.path.join(out_dir, ocr_in) if ocr_in and not os.path.isabs(ocr_in) else raw_png
        if not os.path.exists(ocr_abs):
            ocr_abs = raw_png
        png_pages.append((pno, ocr_abs))

    # 4) 范围/单页过滤
    if page_only:
        png_pages = [(n, p) for n, p in png_pages if n == page_only]
        page_profiles = [p for p in page_profiles if p["page"] == page_only]
    if start or end:
        png_pages = [(n, p) for n, p in png_pages
                     if (start is None or n >= start) and (end is None or n <= end)]

    # 5) 软兼容：把 ocr_input 拷一份到 pages/page_XXXX.png（旧 audit/旧脚本仍可用）
    for pno, ocr_abs in png_pages:
        try:
            import shutil
            shutil.copy(ocr_abs, os.path.join(pages_dir, f"page_{pno:04d}.png"))
        except Exception:
            pass

    # 6) 逐页识别（读 ocr_input 图）
    if engine == "vision":
        recog = _make_vision_recognizer(model)
    else:
        recog = _make_paddle_recognizer()

    results = []
    total = len(png_pages)
    res_by_page = {}
    for i, (pno, png) in enumerate(png_pages, 1):
        cache = os.path.join(pages_dir, f"page_{pno:04d}.json")
        if os.path.exists(cache) and not page_only:
            print(f"[{i}/{total}] p{pno} cached")
            r = json.load(open(cache, encoding="utf-8"))
        else:
            print(f"[{i}/{total}] p{pno} -> {engine} ...", flush=True)
            try:
                r = recog(png, pno)
            except Exception as e:
                print(f"  [warn] p{pno} 识别失败: {e}", file=sys.stderr)
                r = {"page": pno, "blocks": [], "error": str(e)}
            r.setdefault("page", pno)
            if pno == 1 and engine == "paddle" and hasattr(recog, "engine"):
                raw_png = next((p for pn, p in raw_pages if pn == pno), png)
                try:
                    from skills.parse_standard.cover_header import supplement_cover_header
                    r = supplement_cover_header(recog.engine, raw_png, r)
                except Exception as e:
                    print(f"  [warn] p{pno} 封面补扫失败: {e}", file=sys.stderr)
            if not page_only:
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump(r, f, ensure_ascii=False, indent=2)
        res_by_page[pno] = r
        results.append(r)

    # 7) M5 扫描/失败页兜底编排：对扫描页或含失败表的页尝试高 DPI 重跑
    if enable_scan_fallback and not page_only:
        _run_scan_fallback(
            pdf_path, out_dir, pages_dir, res_by_page, page_profiles, page_artifacts,
            recog=recog, fallback_dpi=fallback_dpi, default_dpi=dpi,
            enable_vision_fallback=enable_vision_fallback, vision_model=model)
        # 重排 results 按页号
        results = [res_by_page[pno] for pno in sorted(res_by_page)]

    # 8) 前言补扫：缺起草单位，或质量门判定水印残缺/截断时高清重识别（仅 paddle）
    if (
        enable_preface_recover
        and not page_only
        and engine == "paddle"
        and hasattr(recog, "engine")
    ):
        try:
            from skills.parse_standard.preface_recover import (
                inject_preface_paragraphs,
                recover_preface_pages,
            )
            n = recover_preface_pages(
                recog.engine,
                pdf_path,
                out_dir,
                pages_dir,
                res_by_page,
                fallback_dpi=preface_dpi or fallback_dpi,
            )
            results = [res_by_page[pno] for pno in sorted(res_by_page)]
            n_inj = inject_preface_paragraphs(results)
            if n or n_inj:
                print(f"[preface] 完成：替换 {n} 页，boxes 注入 {n_inj} 页", flush=True)
                # 注入后写回缓存，供续跑一致
                for pr in results:
                    pno = pr.get("page")
                    if not pno:
                        continue
                    cache = os.path.join(pages_dir, f"page_{int(pno):04d}.json")
                    with open(cache, "w", encoding="utf-8") as f:
                        json.dump(pr, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[warn] 前言补扫失败: {e}", file=sys.stderr)
            results = [res_by_page[pno] for pno in sorted(res_by_page)]

    # 9) 封面日期补扫：发布/实施缺失时，对第 1 页底部高清裁剪（仅 paddle）
    if (
        enable_cover_date_recover
        and not page_only
        and engine == "paddle"
        and hasattr(recog, "engine")
        and 1 in res_by_page
    ):
        try:
            from skills.parse_standard.cover_date_recover import recover_cover_dates

            info = recover_cover_dates(
                recog.engine,
                pdf_path,
                out_dir,
                pages_dir,
                res_by_page,
                dpi=cover_date_dpi or 300,
            )
            results = [res_by_page[pno] for pno in sorted(res_by_page)]
            if info.get("improved"):
                print(
                    f"[cover-date] 已写入日期 "
                    f"发布={info.get('publish_date') or '-'} "
                    f"实施={info.get('implement_date') or '-'}",
                    flush=True,
                )
        except Exception as e:
            print(f"[warn] 封面日期补扫失败: {e}", file=sys.stderr)
            results = [res_by_page[pno] for pno in sorted(res_by_page)]

    return results, page_profiles, page_artifacts


def _page_needs_fallback(res, profile):
    """该页是否需要兜底重跑。

    判据：识别报错、blocks 为空（扫描页没识别到任何内容）、或整页图但表格识别疑似失败。
    """
    if res.get("error"):
        return True, "ocr_error"
    blocks = res.get("blocks", [])
    if not blocks:
        return True, "empty_blocks"
    # 扫描页但完全没有表格/文字 block → 可能识别失败
    if profile and profile.get("is_full_page_image") and profile.get("pdf_text_length", 0) == 0:
        has_text = any(b.get("type") in ("paragraph", "heading", "table") and
                       (b.get("text") or b.get("title") or b.get("rows"))
                       for b in blocks)
        if not has_text:
            return True, "scan_page_no_content"
    return False, ""


def _run_scan_fallback(pdf_path, out_dir, pages_dir, res_by_page, page_profiles,
                       page_artifacts, *, recog, fallback_dpi, default_dpi,
                       enable_vision_fallback, vision_model):
    """扫描页/失败页高 DPI 重跑 + 失败表区域裁剪重跑 + 视觉兜底(可选)。

    只处理"首跑质量不佳"的页，不重跑所有页（控制耗时与显存）。
    重跑结果若更优则替换；否则保留首跑结果并记录 fallback_attempts。
    """
    prof_by_page = {p["page"]: p for p in page_profiles}
    raw_dir = os.path.join(pages_dir, "raw")
    hd_dir = os.path.join(pages_dir, "raw_hd")
    crop_dir = os.path.join(pages_dir, "table_crops")
    os.makedirs(hd_dir, exist_ok=True)
    os.makedirs(crop_dir, exist_ok=True)

    fallback_pages = []
    for pno, res in res_by_page.items():
        prof = prof_by_page.get(pno, {})
        need, reason = _page_needs_fallback(res, prof)
        if need:
            fallback_pages.append((pno, reason))

    if not fallback_pages:
        return

    print(f"[fallback] {len(fallback_pages)} 页首跑质量不佳，启动高DPI({fallback_dpi})重跑",
          flush=True)
    for pno, reason in fallback_pages:
        hd_png = os.path.join(hd_dir, f"page_{pno:04d}.png")
        attempts = page_artifacts.get(pno, {}).get("fallback_attempts", [])
        try:
            pdf_render.render_page_hd(pdf_path, pno, hd_png, dpi=fallback_dpi)
            r2 = recog(hd_png, pno)
            r2.setdefault("page", pno)
            # 比较：重跑后 blocks 数更多 → 更优
            old_n = len((res_by_page.get(pno) or {}).get("blocks", []))
            new_n = len(r2.get("blocks", []))
            attempts.append(f"paddle_{fallback_dpi}dpi")
            if new_n > old_n:
                # 重跑更优 → 替换并刷新缓存
                res_by_page[pno] = r2
                cache = os.path.join(pages_dir, f"page_{pno:04d}.json")
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump(r2, f, ensure_ascii=False, indent=2)
                print(f"  [fallback] p{pno} 高DPI更优({old_n}->{new_n} blocks)，已替换", flush=True)
            else:
                print(f"  [fallback] p{pno} 高DPI未更优({old_n}->{new_n})，保留首跑", flush=True)
        except Exception as e:
            attempts.append(f"hd_failed:{e}")
            print(f"  [fallback] p{pno} 高DPI重跑异常: {e}", file=sys.stderr)
        art = page_artifacts.setdefault(pno, {})
        art["fallback_attempts"] = attempts
        art["fallback_reason"] = reason


def preprocess_none(raw_png, clean_dir, ocr_input_dir, pno):
    """rm_watermark=False 时的占位：clean/ocr_input 均拷贝 raw，strategy=none。"""
    import shutil
    clean_png = os.path.join(clean_dir, f"page_{pno:04d}.png")
    ocr_png = os.path.join(ocr_input_dir, f"page_{pno:04d}.png")
    try:
        shutil.copy(raw_png, clean_png)
        shutil.copy(raw_png, ocr_png)
    except Exception:
        return None
    return {"clean_image": clean_png, "ocr_input_image": ocr_png,
            "preprocess_strategy": "none", "strategy_reason": "watermark_filter_off",
            "watermark_score": None, "text_sharpness_score": None,
            "line_integrity_score": None, "noise_score": None}


def _default_artifacts(out_dir, pno, raw_png, clean_dir, ocr_input_dir):
    """预处理不可用时的兜底：clean/ocr_input 均指向 raw。"""
    import shutil
    clean_png = os.path.join(clean_dir, f"page_{pno:04d}.png")
    ocr_png = os.path.join(ocr_input_dir, f"page_{pno:04d}.png")
    try:
        shutil.copy(raw_png, clean_png)
        shutil.copy(raw_png, ocr_png)
    except Exception:
        pass
    return {"clean_image": _rel(out_dir, clean_png),
            "ocr_input_image": _rel(out_dir, ocr_png),
            "preprocess_strategy": "none", "strategy_reason": "preprocess_unavailable",
            "watermark_score": None, "text_sharpness_score": None}


def _rel(base, path):
    """转成相对 out_dir 的相对路径（intermediate.json 里存相对路径便于移植）。"""
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except ValueError:
        return path


def _make_paddle_recognizer():
    """Paddle 引擎（HTTP 常驻优先，否则本进程加载）。返回 recog(png_path, page_no) -> dict。"""
    from skills.parse_standard import paddle_engine
    eng = paddle_engine.make_engine()
    if isinstance(eng, paddle_engine.HttpOcrEngine):
        print(f"[engine] OCR via HTTP {eng.base_url}", flush=True)
    else:
        print("[engine] PP-StructureV3 on GPU loaded", flush=True)

    def recog(png_path, page_no):
        return paddle_engine.parse_page(eng, png_path, page_no)
    recog.engine = eng
    return recog


def _make_vision_recognizer(model):
    """视觉大模型 API 引擎。返回 recog(png_path, page_no) -> dict。"""
    def recog(png_path, page_no):
        res = vision_json(png_path, prompts.PROMPT_PARSE_PAGE, model=model, max_tokens=6000)
        res.setdefault("page", page_no)
        return res
    return recog


def main():
    ap = argparse.ArgumentParser(description="解析企业标准 → intermediate.json")
    ap.add_argument("pdf", help="PDF 文件路径")
    ap.add_argument("--doc-id", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--end", type=int, default=None)
    ap.add_argument("--dpi", type=int, default=180)
    ap.add_argument("--page-only", type=int, default=None, help="只解析指定页(调试用)")
    ap.add_argument("--engine", choices=["paddle", "vision"], default="paddle",
                    help="识别引擎: paddle=本地GPU(默认) / vision=视觉API")
    ap.add_argument("--model", default=None, help="vision引擎的模型名")
    ap.add_argument("--no-watermark-filter", action="store_true",
                    help="关闭水印/页眉页脚过滤（调试用）")
    ap.add_argument("--no-watermark-remove", action="store_true",
                    help="关闭水印图像预处理（策略化增强）")
    ap.add_argument("--fallback-dpi", type=int, default=260,
                    help="扫描页/失败页高 DPI 兜底分辨率（默认260）")
    ap.add_argument("--no-scan-fallback", action="store_true",
                    help="关闭扫描页/失败页高 DPI 重跑兜底")
    ap.add_argument("--no-preface-recover", action="store_true",
                    help="关闭前言页起草单位高清补扫")
    ap.add_argument("--preface-dpi", type=int, default=280,
                    help="前言补扫 DPI（默认280）")
    ap.add_argument("--no-cover-date-recover", action="store_true",
                    help="关闭封面底部发布/实施日期高清补扫")
    ap.add_argument("--cover-date-dpi", type=int, default=300,
                    help="封面日期补扫 DPI（默认300）")
    ap.add_argument("--vision-fallback", action="store_true",
                    help="对失败表格区域启用视觉模型兜底（默认关闭；无API Key时降级为人工复核）")
    ap.add_argument("--no-adaptive-dpi", action="store_true",
                    help="关闭巨型扫描页自适应降 DPI（默认开启；也可用 OCR_ADAPTIVE_DPI=0）")
    args = ap.parse_args()

    if args.no_adaptive_dpi:
        os.environ["OCR_ADAPTIVE_DPI"] = "0"

    doc_id = args.doc_id or os.path.splitext(os.path.basename(args.pdf))[0]
    out_dir = args.out or os.path.join("output", doc_id)
    os.makedirs(out_dir, exist_ok=True)

    page_results, page_profiles, page_artifacts = parse_pages(
        args.pdf, out_dir, start=args.start, end=args.end,
        dpi=args.dpi, page_only=args.page_only,
        model=args.model, engine=args.engine,
        rm_watermark=not args.no_watermark_remove,
        fallback_dpi=args.fallback_dpi,
        enable_scan_fallback=not args.no_scan_fallback,
        enable_vision_fallback=args.vision_fallback,
        enable_preface_recover=not args.no_preface_recover,
        preface_dpi=args.preface_dpi,
        enable_cover_date_recover=not args.no_cover_date_recover,
        cover_date_dpi=args.cover_date_dpi)

    # 水印/页眉页脚 标注（多页聚合检测，page_only 单页时跳过）
    # 策略：打标签不删除，原文保留，避免误伤封面/引用等关键信息
    if not args.page_only and not args.no_watermark_filter:
        from skills.parse_standard import watermark_filter
        sigs = watermark_filter.detect_signatures(page_results)
        if sigs:
            print(f"[watermark] 检测到 {len(sigs)} 个跨页重复签名（水印/页眉页脚）:")
            for s in sigs[:8]:
                print(f"    {repr(s['text'])[:24]:<26} 角度{s['angle']:<6} "
                      f"y≈{s['approx_cy']:<7} {s['freq']}页")
            stats = watermark_filter.apply_filter(page_results, sigs)
            print(f"[watermark] 标记 {stats['tagged_boxes']} 个文字框 / "
                  f"{stats['tagged_blocks']} 个内容块（已打 is_watermark 标签，原文保留）")
            # 保存水印签名清单，便于审计
            with open(os.path.join(out_dir, "watermarks.json"), "w", encoding="utf-8") as f:
                json.dump(sigs, f, ensure_ascii=False, indent=2)

    data = assemble(page_results, args.pdf, out_dir,
                    page_profiles=page_profiles, page_artifacts=page_artifacts,
                    default_dpi=args.dpi, fallback_dpi=args.fallback_dpi, engine=args.engine,
                    enable_vision_fallback=args.vision_fallback, vision_model=args.model)
    data["doc_id"] = doc_id

    # D1 回归网：写盘前用 IntermediateDocument 校验输出结构（13 key 无丢无改）。
    # 校验失败立即报错，防止 assemble 拆分/演进时手滑改了 dict 结构而静默写盘。
    from contracts.intermediate import IntermediateDocument
    IntermediateDocument.model_validate(data)

    out_path = os.path.join(out_dir, "intermediate.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    # 注：ocr_text.md 的导出已移至编排层（stage1_ocr.py），此处不再反向调用 export_text。
    # 这样保持 parse_skill 只产 intermediate.json，职责单一。

    print(f"\n[ok] doc_id={doc_id}  pages={data['page_count']}")
    print(f"     sections={len(data['sections'])}  tables={len(data['tables'])}  "
          f"figures={len(data['figures'])}  references={len(data['references']['list'])}")
    print(f"     -> {out_path}")


if __name__ == "__main__":
    main()
