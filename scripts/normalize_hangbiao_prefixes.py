# -*- coding: utf-8 -*-
"""将 by_std / 未解析分类目录统一为 AQ_T 写法，并剥离 _F_标题 脏名。"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from hangbiao_std_id import parse_hangbiao  # noqa: E402

ROOT = Path("/mnt/tra_bk")
BY_STD = ROOT / "已解析行标_交付" / "by_std"
MANIFEST = ROOT / "已解析行标_交付" / "_manifest"
SRC_ROOT = ROOT / "行标文件"

SPEC_FILES = [
    "intermediate_specified.json",
    "ocr_text_specified.md",
    "tables_specified.md",
    "indicators_specified.json",
    "extracted_specified.md",
    "compliance_report_specified.json",
    "体检报告_specified.md",
    "meta.json",
]


def _is_complete(d: Path) -> bool:
    for f in SPEC_FILES:
        if f == "meta.json":
            continue
        p = d / f
        if not p.exists() or p.stat().st_size == 0:
            return False
    return (d / "meta.json").exists()


def _merge_files(src: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in SPEC_FILES:
        sp, dp = src / f, dest / f
        if not sp.exists() or sp.stat().st_size == 0:
            continue
        if dp.exists() and dp.stat().st_size > 0:
            continue
        shutil.copy2(sp, dp)
        n += 1
    return n


def _write_meta(dest: Path, hb, source_dir: str, extra: dict | None = None) -> None:
    meta_path = dest / "meta.json"
    meta = {}
    if meta_path.exists():
        try:
            text = meta_path.read_text(encoding="utf-8")
            meta = json.loads(text)
        except Exception:
            # 损坏的 meta：备份后重建
            try:
                meta_path.rename(meta_path.with_suffix(".json.bad"))
            except Exception:
                pass
            meta = {}
    meta.update(
        {
            "std_no": hb.std_no,
            "std_id": hb.std_id,
            "title_zh": hb.title or meta.get("title_zh") or "",
            "prefix": hb.prefix,
            "bucket": hb.bucket,
            "normalized_at": datetime.now().isoformat(timespec="seconds"),
            "normalized_from": source_dir,
        }
    )
    if extra:
        meta.update(extra)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def migrate_one_std(src_s: str) -> dict:
    src = Path(src_s)
    res = {"src": src_s, "status": "", "dest": "", "error": None}
    try:
        hb = parse_hangbiao(src.name)
        if not hb:
            # try meta
            meta_f = src / "meta.json"
            if meta_f.exists():
                meta = json.loads(meta_f.read_text(encoding="utf-8"))
                hb = parse_hangbiao(meta.get("std_no") or meta.get("std_id") or "")
            if not hb:
                res["status"] = "unparsed"
                return res

        dest = BY_STD / hb.prefix / hb.bucket / hb.std_id
        res["dest"] = str(dest)

        if src.resolve() == dest.resolve():
            # same path: only refresh meta fields if needed
            need = False
            meta_f = src / "meta.json"
            if meta_f.exists():
                try:
                    meta = json.loads(meta_f.read_text(encoding="utf-8"))
                except Exception:
                    need = True
                    meta = {}
                if (
                    need
                    or meta.get("prefix") != hb.prefix
                    or meta.get("std_id") != hb.std_id
                    or meta.get("std_no") != hb.std_no
                    or ("_F_" in (meta.get("std_id") or ""))
                ):
                    need = True
            else:
                need = True
            if need:
                _write_meta(src, hb, src_s)
                res["status"] = "meta_fixed"
            else:
                res["status"] = "ok_same"
            return res

        if dest.exists() and _is_complete(dest):
            # target already good — drop dirty source after ensuring meta
            _write_meta(dest, hb, src_s)
            shutil.rmtree(src, ignore_errors=True)
            res["status"] = "dedup_removed_src"
            return res

        _merge_files(src, dest)
        _write_meta(dest, hb, src_s)
        # remove emptied / dirty source
        shutil.rmtree(src, ignore_errors=True)
        res["status"] = "moved"
        return res
    except Exception as e:
        res["status"] = "error"
        res["error"] = f"{type(e).__name__}:{e}"
        return res


def collect_by_std_dirs() -> list[str]:
    out = []
    if not BY_STD.exists():
        return out
    with os.scandir(BY_STD) as prefs:
        for pref in prefs:
            if not pref.is_dir(follow_symlinks=False):
                continue
            with os.scandir(pref.path) as bucks:
                for buck in bucks:
                    if not buck.is_dir(follow_symlinks=False):
                        continue
                    with os.scandir(buck.path) as stds:
                        for s in stds:
                            if s.is_dir(follow_symlinks=False):
                                out.append(s.path)
    return out


def prune_empty(root: Path) -> int:
    n = 0
    if not root.exists():
        return 0
    # bottom-up
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        p = Path(dirpath)
        if p == root:
            continue
        try:
            if not any(p.iterdir()):
                p.rmdir()
                n += 1
        except OSError:
            pass
    return n


def migrate_category_pdfs() -> dict:
    """行标文件/{类别}/{PREFIX}/{BUCKET}/file.pdf → 规范 PREFIX/BUCKET。"""
    stats = {"moved": 0, "same": 0, "skip": 0, "error": 0}
    if not SRC_ROOT.exists():
        return stats
    for cat in SRC_ROOT.iterdir():
        if not cat.is_dir() or "源PDF" not in cat.name:
            continue
        # walk files two levels deep or deeper
        for pdf in cat.rglob("*.pdf"):
            try:
                hb = parse_hangbiao(pdf.name)
                if not hb:
                    stats["skip"] += 1
                    continue
                dest_dir = cat / hb.prefix / hb.bucket
                dest = dest_dir / pdf.name  # keep original pdf filename
                # Prefer shorter canonical name without changing bytes; keep name as-is for audit
                if pdf.resolve() == dest.resolve():
                    stats["same"] += 1
                    continue
                dest_dir.mkdir(parents=True, exist_ok=True)
                if dest.exists() and dest.stat().st_size > 0:
                    pdf.unlink(missing_ok=True)
                    stats["moved"] += 1
                    continue
                shutil.move(str(pdf), str(dest))
                stats["moved"] += 1
            except Exception:
                stats["error"] += 1
    prune_empty(SRC_ROOT)
    return stats


def main() -> int:
    workers = int(os.environ.get("NORM_WORKERS", "16"))
    MANIFEST.mkdir(parents=True, exist_ok=True)
    log_path = MANIFEST / "normalize_prefixes.log"
    tasks = collect_by_std_dirs()
    total = len(tasks)
    print(f"=== normalize by_std start tasks={total} workers={workers} ===", flush=True)
    t0 = time.time()
    counts: dict[str, int] = {}
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"\n=== START {datetime.now().isoformat()} tasks={total} ===\n")
        with ProcessPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(migrate_one_std, t): t for t in tasks}
            done = 0
            for fut in as_completed(futs):
                done += 1
                r = fut.result()
                counts[r["status"]] = counts.get(r["status"], 0) + 1
                if r["status"] in ("error", "unparsed") or r.get("error"):
                    log.write(f"{r['status']}\t{r['src']}\t{r.get('dest')}\t{r.get('error')}\n")
                if done % 1000 == 0 or done == total:
                    elapsed = max(time.time() - t0, 1e-6)
                    msg = (
                        f"[{done}/{total}] {counts} rate={done/elapsed:.1f}/s "
                        f"eta={(total-done)/max(done/elapsed,1e-6)/60:.1f}min"
                    )
                    print(msg, flush=True)
                    log.write(msg + "\n")
                    log.flush()

    pruned = prune_empty(BY_STD)
    print(f"pruned_empty_by_std={pruned}", flush=True)
    print("=== migrate category PDFs ===", flush=True)
    cat_stats = migrate_category_pdfs()
    print(f"category_pdfs={cat_stats}", flush=True)

    summary = {
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "total": total,
        "counts": counts,
        "pruned_empty_dirs": pruned,
        "category_pdfs": cat_stats,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    (MANIFEST / "normalize_prefixes_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0 if counts.get("error", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
