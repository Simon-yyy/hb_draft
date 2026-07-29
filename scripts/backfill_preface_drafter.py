#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对已解析目录中「起草单位为空」的条目，仅做前言页高清补扫（不整本重 OCR）。

示例：
  python scripts/backfill_preface_drafter.py \\
    --parsed-dir /mnt/tra_bk/已解析行标文件/已解析part_013 \\
    --pdf-dir /mnt/tra_bk/行标文件/需解析行标_part013

写回 pages/page_*.json，并把补到的前言片段注入 ocr_text.md。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _find_pdf(pdf_dir: Path, stem_hint: str) -> Path | None:
    if not pdf_dir.is_dir():
        return None
    for p in pdf_dir.glob("*.pdf"):
        if p.stem == stem_hint:
            return p
    key = re.sub(r"[\s_]+", "", stem_hint)[:40]
    for p in pdf_dir.glob("*.pdf"):
        if key and key[:24] in re.sub(r"[\s_]+", "", p.stem):
            return p
    m = re.search(r"(\d[\d.]*)-\d{4}", stem_hint)
    if m:
        token = m.group(0)
        hits = [p for p in pdf_dir.glob("*.pdf") if token in p.name]
        if hits:
            return hits[0]
    return None


def _current_drafter(out_dir: Path) -> str:
    from scripts.export_std_catalog import extract_one

    try:
        return (extract_one(out_dir).get("drafter") or "").strip()
    except Exception:
        return ""


def _load_res_by_page(out_dir: Path, pdf_path: Path, *, max_page: int = 5) -> dict:
    """加载已有 page json；缺失则按 PDF 页数造空壳，供补扫写入。"""
    import fitz

    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    res: dict[int, dict] = {}
    for cache in pages_dir.glob("page_*.json"):
        m = re.match(r"page_(\d+)\.json$", cache.name)
        if not m:
            continue
        pno = int(m.group(1))
        try:
            res[pno] = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue

    doc = fitz.open(str(pdf_path))
    n_pages = doc.page_count
    doc.close()
    hi = min(max_page, n_pages)
    for pno in range(1, hi + 1):
        if pno not in res:
            res[pno] = {"page": pno, "blocks": [], "raw_ocr_boxes": []}
    return res


def _preface_snippet_from_pages(res_by_page: dict) -> str:
    from skills.parse_standard.preface_recover import _DRAFTER_LABEL_RE, _page_text

    chunks: list[str] = []
    for pno in sorted(k for k in res_by_page if isinstance(k, int) and 1 <= k <= 8):
        text = _page_text(res_by_page[pno])
        if not text or not (_DRAFTER_LABEL_RE.search(text) or "起草单位" in text):
            continue
        m = re.search(
            r"((?:本(?:文件|部分|标准|规范|规程).{0,30}起草单位)[\s\S]{0,1200}"
            r"(?:起草人|首次发布|范围|\n#{1,6}))",
            text,
        )
        if m:
            chunks.append(m.group(1).strip())
        else:
            i = text.find("起草单位")
            if i >= 0:
                chunks.append(text[max(0, i - 40) : i + 900].strip())
    # 最长片段通常更完整
    chunks.sort(key=len, reverse=True)
    return chunks[0] if chunks else ""


_LABEL_LINE_RE = re.compile(
    r"(本(?:文件|部分|标准|规范|规程)"
    r"(?:方法[一二三四五六七八九十\d]+)?"
    r"(?:主要|负责)?起草(?:的)?单位(?:有)?|"
    r"本(?:文件|部分|标准|规范|规程)"
    r"(?:参加|参与)起草(?:的)?单位(?:有)?|"
    r"本(?:文件|部分|标准|规范|规程)(?:主编|参编|编制)单位(?:有)?)"
    r"\s*[：:]\s*[^\n]*"
)


def _patch_ocr_md(out_dir: Path, snippet: str, *, drafter: str = "") -> bool:
    """把前言起草单位片段注入/替换进 ocr_text.md。"""
    if not snippet or len(snippet) < 8:
        return False
    md_path = out_dir / "ocr_text.md"
    if not md_path.is_file():
        return False
    text = md_path.read_text(encoding="utf-8")
    changed = False
    # 若已抽出干净名单，优先替换各标签行
    if drafter and len(drafter) >= 8:
        def _repl(m: re.Match) -> str:
            return f"{m.group(1)}：{drafter}。"

        new_text, n = _LABEL_LINE_RE.subn(_repl, text)
        if n:
            text = new_text
            changed = True
    marker = "## 前言"
    block = snippet.strip()
    if block and block not in text:
        if marker in text:
            idx = text.find(marker)
            insert_at = text.find("\n", idx)
            if insert_at < 0:
                insert_at = idx + len(marker)
            else:
                insert_at += 1
            text = text[:insert_at] + block + "\n\n" + text[insert_at:]
            changed = True
        else:
            text = "## 前言\n" + block + "\n\n" + text
            changed = True
    if changed:
        md_path.write_text(text, encoding="utf-8")
    return changed


def _patch_intermediate_drafter(out_dir: Path, drafter: str) -> None:
    if not drafter:
        return
    inter = out_dir / "intermediate.json"
    if not inter.is_file():
        return
    try:
        data = json.loads(inter.read_text(encoding="utf-8"))
        meta = data.setdefault("meta", {})
        meta["drafter"] = drafter
        inter.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, json.JSONDecodeError):
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="前言起草单位轻量补跑")
    ap.add_argument("--parsed-dir", required=True)
    ap.add_argument("--pdf-dir", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dpi", type=int, default=280)
    ap.add_argument("--max-page", type=int, default=5)
    ap.add_argument("--only", default="", help="目录名子串过滤，逗号分隔多个")
    ap.add_argument(
        "--force",
        action="store_true",
        help="即使已有起草单位也强制高清补扫（水印残缺）",
    )
    ap.add_argument(
        "--select-gate",
        action="store_true",
        help="按 preface 质量门选候选（缺标签/名单残缺/强制补扫），含已有半截起草单位",
    )
    ap.add_argument(
        "--list-file",
        default="",
        help="从文件读取目录名列表（每行一个，可与 --select-gate 合用缩小范围）",
    )
    ap.add_argument("--report", default="")
    args = ap.parse_args()

    parsed = Path(args.parsed_dir)
    pdf_dir = Path(args.pdf_dir)
    if not parsed.is_dir():
        print(f"[err] parsed-dir 不存在: {parsed}", file=sys.stderr)
        return 2

    from scripts.export_std_catalog import extract_one, _extract_drafter
    from skills.parse_standard.preface_recover import (
        inject_preface_paragraphs,
        needs_preface_recover,
        recover_preface_pages,
        should_force_preface_recover,
        _page_text,
        _DRAFTER_LABEL_RE,
    )

    only_keys = [k.strip() for k in args.only.split(",") if k.strip()]
    list_names: set[str] | None = None
    if args.list_file:
        list_names = {
            ln.strip()
            for ln in Path(args.list_file).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        }

    def _md_as_pages(md_text: str) -> list[dict]:
        # 只用前言相关前缀做质量门，避免整本 md 逐行建 blocks
        head = md_text[:8000]
        return [{"blocks": [{"text": head}]}]

    def _gate_hit(out_dir: Path) -> tuple[bool, str]:
        md = out_dir / "ocr_text.md"
        if not md.is_file():
            return True, "无ocr_text"
        text = md.read_text(encoding="utf-8", errors="ignore")
        pr = _md_as_pages(text)
        force, reason = should_force_preface_recover(pr)
        if force:
            return True, reason or "force"
        if needs_preface_recover(pr):
            return True, reason or "needs"
        if not (_extract_drafter(text[:12000]) or "").strip():
            return True, "md_empty_drafter"
        return False, ""

    print("[backfill-preface] 扫描候选…", flush=True)
    candidates: list[Path] = []
    gate_reasons: dict[str, str] = {}
    scanned = 0
    for d in sorted(p for p in parsed.iterdir() if p.is_dir()):
        scanned += 1
        if scanned % 500 == 0:
            print(f"  …已扫 {scanned} 目录，候选 {len(candidates)}", flush=True)
        if list_names is not None and d.name not in list_names:
            continue
        if only_keys and not any(k in d.name for k in only_keys):
            continue
        if not (d / "ocr_text.md").exists() and not (d / "intermediate.json").exists():
            continue
        if args.select_gate:
            hit, reason = _gate_hit(d)
            if not hit:
                continue
            gate_reasons[d.name] = reason
            candidates.append(d)
        elif args.force or only_keys or not _current_drafter(d):
            candidates.append(d)
        if args.limit and len(candidates) >= args.limit:
            break

    if args.select_gate:
        mode = "质量门选中"
    elif args.force:
        mode = "强制补扫"
    elif only_keys:
        mode = "指定"
    else:
        mode = "缺起草单位"
    print(
        f"[backfill-preface] {mode}候选 {len(candidates)} 条  parsed={parsed}",
        flush=True,
    )
    if not candidates:
        return 0

    print("[backfill-preface] 加载 PaddleOCR 引擎…", flush=True)
    from skills.parse_standard.paddle_engine import make_engine

    engine = make_engine()

    rows = []
    ok = fail = skip = 0
    for i, out_dir in enumerate(candidates, 1):
        pdf = _find_pdf(pdf_dir, out_dir.name)
        if not pdf:
            skip += 1
            rows.append({"doc": out_dir.name, "status": "skip_no_pdf", "drafter": ""})
            print(f"[{i}/{len(candidates)}] skip no pdf: {out_dir.name}", flush=True)
            continue

        before = _current_drafter(out_dir)
        gate_r = gate_reasons.get(out_dir.name, "")
        print(
            f"[{i}/{len(candidates)}] {out_dir.name}"
            + (f"  gate={gate_r}" if gate_r else ""),
            flush=True,
        )
        try:
            res_by_page = _load_res_by_page(out_dir, pdf, max_page=args.max_page)
            pages_dir = str(out_dir / "pages")
            # 质量门/指定/强制：一律 force，避免半截名单因 score>=8 跳过页
            use_force = bool(args.force or only_keys or args.select_gate)
            n = recover_preface_pages(
                engine,
                str(pdf),
                str(out_dir),
                pages_dir,
                res_by_page,
                fallback_dpi=args.dpi,
                max_page=args.max_page,
                force=use_force,
            )
            results = [res_by_page[p] for p in sorted(res_by_page) if isinstance(p, int)]
            n_inj = inject_preface_paragraphs(results)
            for pr in results:
                pno = pr.get("page")
                if not pno:
                    continue
                cache = Path(pages_dir) / f"page_{int(pno):04d}.json"
                cache.write_text(
                    json.dumps(pr, ensure_ascii=False, indent=2), encoding="utf-8"
                )

            snippet = _preface_snippet_from_pages(res_by_page)
            # 优先从补扫页抽干净名单
            drafter = ""
            if snippet:
                drafter = (_extract_drafter(snippet) or "").strip()
            if not drafter:
                for pno in sorted(k for k in res_by_page if isinstance(k, int)):
                    pt = _page_text(res_by_page[pno])
                    if not _DRAFTER_LABEL_RE.search(pt):
                        continue
                    d2 = (_extract_drafter(pt) or "").strip()
                    if len(d2) > len(drafter):
                        drafter = d2
            if snippet:
                _patch_ocr_md(out_dir, snippet, drafter=drafter)
            # 再抽一次以反映 md 写回
            drafter2 = _current_drafter(out_dir)
            if drafter2 and (not drafter or len(drafter2.split("、")) >= len(drafter.split("、"))):
                drafter = drafter2
            if drafter:
                _patch_ocr_md(out_dir, snippet or f"本文件起草单位：{drafter}。", drafter=drafter)
                _patch_intermediate_drafter(out_dir, drafter)
                ok += 1
                status = "ok" if drafter != before else "ok_same"
            else:
                fail += 1
                status = "fail"
            print(
                f"  -> {status} pages_replaced={n} inject={n_inj} "
                f"before={len(before.split('、')) if before else 0} "
                f"after={len(drafter.split('、')) if drafter else 0} "
                f"drafter={(drafter[:60] + '…') if len(drafter) > 60 else (drafter or '-')}",
                flush=True,
            )
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": status,
                    "drafter": drafter,
                    "pages_replaced": n,
                    "pdf": str(pdf),
                }
            )
        except Exception as e:
            fail += 1
            rows.append(
                {
                    "doc": out_dir.name,
                    "status": f"error:{e}",
                    "drafter": "",
                    "pdf": str(pdf),
                }
            )
            print(f"  [err] {e}", flush=True)

    report = Path(args.report) if args.report else (
        parsed.parent
        / f"preface_drafter_backfill_{parsed.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    with report.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["doc", "status", "drafter", "pages_replaced", "pdf"],
            extrasaction="ignore",
        )
        w.writeheader()
        w.writerows(rows)

    print(
        f"[backfill-preface] 完成 ok={ok} fail={fail} skip={skip} 报告={report}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
