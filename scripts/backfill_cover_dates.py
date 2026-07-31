#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对已解析目录中「发布/实施日期为空」的条目，仅做封面底部高清补扫（不整本重 OCR）。

示例：
  # HTTP 常驻 OCR（双卡服务）
  OCR_HTTP_URLS=http://127.0.0.1:9100,http://127.0.0.1:9101 \\
    python scripts/backfill_cover_dates.py --parsed-dir ... --pdf-dir ... --workers 8

  # 本地轻量 OCR（每进程一份模型，按 GPU 均分；需先停掉 HTTP OCR 腾显存）
  python scripts/backfill_cover_dates.py --parsed-dir ... --pdf-dir ... \\
    --local --workers 8 --gpus 0,1

默认只写回 intermediate.json / ocr_text.md，不重导 xlsx。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import threading
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_PRINT_LOCK = threading.Lock()

# ---- 多进程 worker 状态 ----
_W_ENGINE = None
_W_DPI = 300
_W_PDF_DIR = ""
_W_TOTAL = 0


def _load_page1(out_dir: Path) -> dict:
    cache = out_dir / "pages" / "page_0001.json"
    if cache.is_file():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {"page": 1, "blocks": [], "raw_ocr_boxes": []}


def _current_dates(out_dir: Path, *, quick: bool = False) -> tuple[str, str]:
    """读取已有发布/实施日期。quick=True 时只看 intermediate meta（筛候选更快）。"""
    inter = out_dir / "intermediate.json"
    if inter.is_file():
        try:
            meta = (json.loads(inter.read_text(encoding="utf-8")).get("meta") or {})
            pub = (meta.get("publish_date") or "").strip()
            impl = (meta.get("implement_date") or "").strip()
            if quick or (pub and impl):
                return pub, impl
            if quick:
                return pub, impl
        except (OSError, json.JSONDecodeError):
            pass
    if quick:
        return "", ""
    from scripts.export_std_catalog import extract_one

    try:
        row = extract_one(out_dir)
        return (row.get("publish_date") or "").strip(), (row.get("implement_date") or "").strip()
    except Exception:
        pass
    return "", ""


def _find_pdf(pdf_dir: Path, stem_hint: str) -> Path | None:
    """按目录名/文档名模糊匹配源 PDF。"""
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


def _process_one_with_engine(
    engine,
    *,
    out_dir: Path,
    pdf_dir: Path,
    dpi: int,
    idx: int,
    total: int,
) -> dict:
    from skills.parse_standard.cover_date_recover import (
        patch_intermediate_and_ocr_md,
        recover_cover_dates,
    )

    pdf = _find_pdf(pdf_dir, out_dir.name)
    if not pdf:
        print(f"[{idx}/{total}] skip no pdf: {out_dir.name}", flush=True)
        return {
            "doc": out_dir.name,
            "status": "skip_no_pdf",
            "publish_date": "",
            "implement_date": "",
            "pdf": "",
        }

    before_pub, before_impl = _current_dates(out_dir)
    page1 = _load_page1(out_dir)
    res_by_page = {1: page1}
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    print(f"[{idx}/{total}] {out_dir.name}", flush=True)
    try:
        info = recover_cover_dates(
            engine,
            str(pdf),
            str(out_dir),
            str(pages_dir),
            res_by_page,
            dpi=dpi,
        )
        pub = info.get("publish_date") or before_pub
        impl = info.get("implement_date") or before_impl
        if pub or impl:
            patch_intermediate_and_ocr_md(
                str(out_dir), publish_date=pub, implement_date=impl
            )
        if pub and impl and (
            pub != before_pub or impl != before_impl or not before_pub or not before_impl
        ):
            status = "ok"
        elif pub or impl:
            status = "partial"
        else:
            status = "fail"
        return {
            "doc": out_dir.name,
            "status": status,
            "publish_date": pub,
            "implement_date": impl,
            "pdf": str(pdf),
        }
    except Exception as e:
        print(f"  [err] {out_dir.name}: {e}", flush=True)
        return {
            "doc": out_dir.name,
            "status": f"error:{e}",
            "publish_date": "",
            "implement_date": "",
            "pdf": str(pdf),
        }


def _local_worker_init(gpu_id: str, dpi: int, pdf_dir: str, total: int) -> None:
    """子进程：绑定 GPU 并加载轻量本地 OCR。"""
    global _W_ENGINE, _W_DPI, _W_PDF_DIR, _W_TOTAL
    os.environ["CUDA_VISIBLE_DEVICES"] = str(gpu_id)
    # 强制走本地，避免误连 HTTP
    os.environ.pop("OCR_HTTP_URL", None)
    os.environ.pop("OCR_HTTP_URLS", None)
    os.environ.pop("OCR_HTTP_FORCE", None)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from skills.parse_standard.paddle_engine import make_light_local_engine

    print(f"[worker {os.getpid()}] GPU={gpu_id} loading light OCR…", flush=True)
    _W_ENGINE = make_light_local_engine()
    _W_DPI = dpi
    _W_PDF_DIR = pdf_dir
    _W_TOTAL = total
    print(f"[worker {os.getpid()}] ready", flush=True)


def _local_worker_run(item: tuple[int, str]) -> dict:
    idx, out_dir_s = item
    return _process_one_with_engine(
        _W_ENGINE,
        out_dir=Path(out_dir_s),
        pdf_dir=Path(_W_PDF_DIR),
        dpi=_W_DPI,
        idx=idx,
        total=_W_TOTAL,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="封面日期轻量补跑")
    ap.add_argument("--parsed-dir", required=True, help="已解析 part 目录")
    ap.add_argument("--pdf-dir", required=True, help="对应源 PDF 目录")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 条（0=全部缺日期）")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--only", default="", help="只处理名称包含该子串的目录")
    ap.add_argument(
        "--workers",
        type=int,
        default=1,
        help="并发数（--local 时为进程数；HTTP 模式为线程数）",
    )
    ap.add_argument(
        "--local",
        action="store_true",
        help="使用本机轻量 PaddleOCR（多进程）；请先停掉 HTTP OCR 服务以腾显存",
    )
    ap.add_argument(
        "--gpus",
        default="0,1",
        help="--local 时使用的 GPU 列表，如 0,1",
    )
    ap.add_argument(
        "--report",
        default="",
        help="CSV 报告路径（默认写到 parsed-dir 同级）",
    )
    args = ap.parse_args()

    parsed = Path(args.parsed_dir)
    pdf_dir = Path(args.pdf_dir)
    if not parsed.is_dir():
        print(f"[err] parsed-dir 不存在: {parsed}", file=sys.stderr)
        return 2

    from skills.parse_standard.cover_date_recover import needs_cover_date_recover

    candidates: list[Path] = []
    for d in sorted(p for p in parsed.iterdir() if p.is_dir()):
        if args.only and args.only not in d.name:
            continue
        if not (d / "ocr_text.md").exists() and not (d / "intermediate.json").exists():
            continue
        pub, impl = _current_dates(d, quick=True)
        if needs_cover_date_recover(publish_date=pub, implement_date=impl):
            candidates.append(d)
        if args.limit and len(candidates) >= args.limit:
            break

    workers = max(1, int(args.workers or 1))
    mode = "local-light" if args.local else "http-or-local-structure"
    print(
        f"[backfill] 缺日期候选 {len(candidates)} 条  workers={workers}  mode={mode}  parsed={parsed}",
        flush=True,
    )
    if not candidates:
        return 0

    total = len(candidates)
    indexed = [(i, str(d)) for i, d in enumerate(candidates, 1)]
    results: list[dict] = []

    if args.local:
        gpu_ids = [g.strip() for g in str(args.gpus).split(",") if g.strip()]
        if not gpu_ids:
            gpu_ids = ["0"]
        # 每个进程绑一张卡（轮询）
        # ProcessPool 的 initializer 只能传固定参数，这里按 worker 槽位预分配 GPU：
        # 用多个小池不划算；改为 initializer 读环境变量 WORKER_GPU_LIST + 槽位。
        # 简化：每个子进程启动时用 pid 轮询不可靠；用 max_tasks + 自定义。
        # 采用：创建 N 个进程，initializer 根据全局计数取 GPU（线程不安全）；
        # 更稳：按 GPU 分组提交到多个 ProcessPool（每卡一个池）。
        from collections import defaultdict

        buckets: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for i, item in enumerate(indexed):
            buckets[gpu_ids[i % len(gpu_ids)]].append(item)

        base = max(1, workers // len(gpu_ids))
        extra = workers % len(gpu_ids)
        print(
            f"[backfill] local GPUs={gpu_ids}  workers={workers} "
            f"(≈{base}+余{extra}/卡)",
            flush=True,
        )

        futs = []
        executors = []
        try:
            for gi, (gid, items) in enumerate(buckets.items()):
                n_slot = base + (1 if gi < extra else 0)
                n = min(n_slot, max(1, len(items)))
                ex = ProcessPoolExecutor(
                    max_workers=n,
                    initializer=_local_worker_init,
                    initargs=(gid, args.dpi, str(pdf_dir), total),
                )
                executors.append(ex)
                for it in items:
                    futs.append(ex.submit(_local_worker_run, it))
            for fut in as_completed(futs):
                results.append(fut.result())
        finally:
            for ex in executors:
                ex.shutdown(wait=True, cancel_futures=False)
    else:
        from skills.parse_standard.paddle_engine import make_engine

        print("[backfill] 加载 OCR 引擎…", flush=True)
        engine = make_engine()

        def _run(item: tuple[int, str]) -> dict:
            i, out_s = item
            return _process_one_with_engine(
                engine,
                out_dir=Path(out_s),
                pdf_dir=pdf_dir,
                dpi=args.dpi,
                idx=i,
                total=total,
            )

        if workers <= 1:
            results = [_run(it) for it in indexed]
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(_run, it): it[0] for it in indexed}
                for fut in as_completed(futs):
                    results.append(fut.result())

    order = {c.name: i for i, c in enumerate(candidates)}
    results.sort(key=lambda r: order.get(r.get("doc") or "", 10**9))

    ok = fail = skip = 0
    for row in results:
        st = row.get("status") or ""
        if st == "skip_no_pdf":
            skip += 1
        elif st.startswith("error") or st == "fail":
            fail += 1
        else:
            ok += 1

    report = Path(args.report) if args.report else (
        parsed.parent
        / f"cover_date_backfill_{parsed.name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    )
    with report.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=["doc", "status", "publish_date", "implement_date", "pdf"],
            extrasaction="ignore",
        )
        w.writeheader()
        w.writerows(results)

    print(
        f"[backfill] 完成 ok/partial={ok} fail={fail} skip={skip} 报告={report}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    # Linux 多进程需要
    try:
        import multiprocessing as mp

        mp.set_start_method("spawn", force=True)
    except RuntimeError:
        pass
    raise SystemExit(main())
