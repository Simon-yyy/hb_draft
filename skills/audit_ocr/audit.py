# -*- coding: utf-8 -*-
"""
audit_ocr：OCR 审核Agent（视觉，逐页全审）。

对每页：取 page_XXXX.png（原图）+ page_XXXX.json 的 blocks（OCR结果），
把 blocks 转成 md 片段，连同原图送视觉模型，逐项判断一致性。

输入：output/<doc_id>/ （含 pages/ 子目录）
输出：output/<doc_id>/ocr_audit.json
      output/<doc_id>/pages/page_XXXX.audit.json（逐页缓存，省token）

用法：
  python skills/audit_ocr/audit.py output/<doc_id>
  python skills/audit_ocr/audit.py output/<doc_id> --page-only 5   # 只审第5页
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from corelib.llm_client import vision_json_with_text
from skills.audit_ocr import prompts
from corelib.export_text import blocks_to_md


def audit_one_page(pages_dir, page_no, *, model=None, force=False, out_dir=None):
    """审核单页。返回审核结果dict。带缓存。

    M1+：优先审核 ocr_input 图（OCR 实际看到的图），同时记录 raw 图路径供对照。
    若同时存在 raw 与 ocr_input，会在审核结果里标注二者是否一致（供发现预处理损伤文字）。
    out_dir: output/<doc_id> 目录（用于定位 pages/raw 与 pages/ocr_input 子目录）。
             为空时回退旧行为（只看 pages/page_XXXX.png）。
    """
    cache = os.path.join(pages_dir, f"page_{page_no:04d}.audit.json")
    if os.path.exists(cache) and not force:
        return json.load(open(cache, encoding="utf-8"))

    # 定位图像：优先新版三目录，回退旧版单图
    raw_png = ""
    ocr_input_png = ""
    legacy_png = os.path.join(pages_dir, f"page_{page_no:04d}.png")
    if out_dir:
        raw_png = os.path.join(out_dir, "pages", "raw", f"page_{page_no:04d}.png")
        ocr_input_png = os.path.join(out_dir, "pages", "ocr_input", f"page_{page_no:04d}.png")
    if not os.path.exists(ocr_input_png):
        ocr_input_png = legacy_png if os.path.exists(legacy_png) else ""
    if not os.path.exists(raw_png):
        raw_png = legacy_png if os.path.exists(legacy_png) else ""

    png = ocr_input_png or raw_png
    jf = os.path.join(pages_dir, f"page_{page_no:04d}.json")
    if not png or not os.path.exists(jf):
        return {"page": page_no, "error": "缺图或OCR结果", "items": []}

    pdata = json.load(open(jf, encoding="utf-8"))
    md_fragment = blocks_to_md(pdata.get("blocks", []))

    text_block = f"【第{page_no}页OCR识别结果】\n{md_fragment}" if md_fragment else f"【第{page_no}页OCR识别结果为空】"
    # 若 raw 与 ocr_input 都存在且不同，提示审核员对照原图判断预处理是否损伤文字
    if raw_png and ocr_input_png and os.path.abspath(raw_png) != os.path.abspath(ocr_input_png):
        text_block += ("\n【证据保全提示】raw=原始渲染图，ocr_input=预处理后送OCR的图。"
                       "若 ocr_input 比原图糊/缺字，请在 evidence 注明 preprocess_damage。")
    try:
        result = vision_json_with_text(png, text_block, prompts.PROMPT_AUDIT_PAGE,
                                       model=model, max_tokens=2000)
        result.setdefault("page", page_no)
        result["audited_image"] = os.path.relpath(png, out_dir) if out_dir else png
        if raw_png and os.path.exists(raw_png):
            result["raw_image"] = (os.path.relpath(raw_png, out_dir)
                                   if out_dir and os.path.exists(out_dir) else raw_png)
    except Exception as e:
        result = {"page": page_no, "error": str(e), "items": [], "overall_consistency": 0}

    with open(cache, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result


def audit_all(out_dir, *, model=None, page_only=None, force=False):
    """审核整个文档所有页。返回汇总。"""
    pages_dir = os.path.join(out_dir, "pages")
    page_jsons = sorted(glob.glob(os.path.join(pages_dir, "page_*.json")))
    # 排除 .audit.json
    page_jsons = [p for p in page_jsons if ".audit" not in os.path.basename(p)]
    if not page_jsons:
        print(f"[error] {pages_dir} 下无 page_XXXX.json，请先运行 parse_standard")
        return None

    page_nos = [int(os.path.basename(p).split("_")[1].split(".")[0]) for p in page_jsons]
    if page_only:
        page_nos = [p for p in page_nos if p == page_only]

    results = []
    total = len(page_nos)
    for i, pno in enumerate(page_nos, 1):
        print(f"[audit {i}/{total}] p{pno} ...", flush=True)
        r = audit_one_page(pages_dir, pno, model=model, force=force, out_dir=out_dir)
        results.append(r)
        score = r.get("overall_consistency", "?")
        print(f"    一致性={score}  {'✓' if _page_pass(r) else '✗'}")

    # 汇总
    summary = summarize(results)
    doc_id = os.path.basename(out_dir.rstrip("/\\"))
    out = {
        "doc_id": doc_id, "audited_at": datetime.now().isoformat(timespec="seconds"),
        "model": model or "default",
        "summary": summary, "pages": results,
    }
    out_path = os.path.join(out_dir, "ocr_audit.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return out


def _page_pass(r):
    """该页审核是否通过（无fail项）。"""
    items = r.get("items", [])
    if not items:
        return r.get("overall_consistency", 0) >= 80
    return not any(it.get("status") == "fail" for it in items)


def summarize(results):
    """汇总各状态计数 + 低分页清单。执行错误的页面不拉低内容一致性均值，作为失败页单独呈现 (V-08)。"""
    from collections import Counter
    valid_results = [r for r in results if not r.get("error")]
    failed_audit_pages = [r.get("page") for r in results if r.get("error")]

    all_items = [it for r in valid_results for it in r.get("items", []) if it.get("status") != "na"]
    status_count = Counter(it.get("status") for it in all_items)
    scores = [
        r.get("overall_consistency")
        for r in valid_results
        if isinstance(r.get("overall_consistency"), (int, float))
    ]
    avg = round(sum(scores) / len(scores), 1) if scores else 0
    low_pages = [r["page"] for r in valid_results if not _page_pass(r)]
    summary_data = {
        "avg_consistency": avg,
        "pass_pages": sum(1 for r in valid_results if _page_pass(r)),
        "total_pages": len(results),
        "item_status": dict(status_count),
        "low_quality_pages": low_pages,
    }
    if failed_audit_pages:
        summary_data["failed_audit_pages"] = failed_audit_pages
    return summary_data


def main():
    ap = argparse.ArgumentParser(description="OCR审核Agent（视觉逐页）")
    ap.add_argument("out_dir", help="output/<doc_id> 目录")
    ap.add_argument("--model", default=None)
    ap.add_argument("--page-only", type=int, default=None)
    ap.add_argument("--force", action="store_true", help="忽略缓存重审")
    args = ap.parse_args()

    result = audit_all(args.out_dir, model=args.model, page_only=args.page_only, force=args.force)
    if result:
        s = result["summary"]
        print(f"\n[ok] 审核完成：平均一致性 {s['avg_consistency']}，"
              f"通过 {s['pass_pages']}/{s['total_pages']} 页")
        if s["low_quality_pages"]:
            print(f"     低质量页：{s['low_quality_pages']}")
            sys.exit(2)
        print(f"     -> {os.path.join(args.out_dir, 'ocr_audit.json')}")
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
