# -*- coding: utf-8 -*-
"""
将已解析行标 part001-023 合并到：
  /mnt/tra_bk/已解析行标_交付/by_std/{PREFIX}/{BUCKET}/{STD_ID}/

CIFS 不支持符号链接，故复制 7 大 *_specified 文件 + 写 meta.json。
支持断点续跑（目标已齐则跳过）。
"""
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

from hangbiao_std_id import norm_std_id, parse_hangbiao, parse_std_title, prefix_bucket  # noqa: E402

ROOT = Path("/mnt/tra_bk")
DELIVER_OLD = ROOT / "已解析行标文件"
DELIVER_NEW = ROOT / "已解析行标_交付"
BY_STD = DELIVER_NEW / "by_std"
MANIFEST = DELIVER_NEW / "_manifest"

SPEC_FILES = [
    "intermediate_specified.json",
    "ocr_text_specified.md",
    "tables_specified.md",
    "indicators_specified.json",
    "extracted_specified.md",
    "compliance_report_specified.json",
    "体检报告_specified.md",
]


def _sha256_file(filepath: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def merge_one(args: tuple) -> dict:
    src_dir, part = args
    src = Path(src_dir)
    name = src.name
    hb = parse_hangbiao(name)
    if hb:
        std_no, title = hb.std_no, hb.title
        std_id, prefix, bucket = hb.std_id, hb.prefix, hb.bucket
    else:
        std_no, title = parse_std_title(name)
        std_id = norm_std_id(std_no)
        prefix, bucket = prefix_bucket(std_id)
    dest = BY_STD / prefix / bucket / std_id
    res = {
        "src": str(src),
        "dest": str(dest),
        "std_id": std_id,
        "part": part,
        "status": "",
        "copied": 0,
        "error": None,
    }
    try:
        # 1. 审核门禁检查：若 ocr_audit.json 明确标记 failed 且无 override，阻断发布
        audit_p = src / "ocr_audit.json"
        audit_status = "unverified"
        if audit_p.exists() and audit_p.stat().st_size > 0:
            try:
                audit_data = json.loads(audit_p.read_text(encoding="utf-8"))
                audit_status = audit_data.get("status", "unverified")
                if audit_status == "failed" and not audit_data.get("override"):
                    res["status"] = "blocked_audit_failed"
                    res["error"] = f"audit failed with score {audit_data.get('overall_score')}"
                    return res
            except Exception:
                pass

        # 2. 读取证据版本
        evidence_ver = None
        for cand_json in ("intermediate_specified.json", "intermediate.json"):
            ij_p = src / cand_json
            if ij_p.exists() and ij_p.stat().st_size > 0:
                try:
                    ij_d = json.loads(ij_p.read_text(encoding="utf-8"))
                    evidence_ver = ij_d.get("source_evidence_version")
                    if evidence_ver is not None:
                        break
                except Exception:
                    pass
        evidence_status = "aligned" if (evidence_ver and evidence_ver >= 1) else "legacy_unverified"

        # 3. 检查 .asset_bundle.json 清单
        bundle_p = src / ".asset_bundle.json"
        bundle_manifest = None
        bundle_verified = False
        if bundle_p.exists() and bundle_p.stat().st_size > 0:
            try:
                bundle_manifest = json.loads(bundle_p.read_text(encoding="utf-8"))
                hashes = bundle_manifest.get("sha256", {})
                all_match = True
                for fn, expected_h in hashes.items():
                    fp = src / fn
                    if not fp.exists() or _sha256_file(fp) != expected_h:
                        all_match = False
                        break
                bundle_verified = all_match
                if not all_match:
                    res["status"] = "bundle_checksum_mismatch"
                    res["error"] = "one or more files failed sha256 checksum in .asset_bundle.json"
                    return res
            except Exception as e:
                res["status"] = "bundle_corrupt"
                res["error"] = f"invalid .asset_bundle.json: {e}"
                return res

        # skip if complete
        if dest.exists():
            ok = True
            for f in SPEC_FILES:
                p = dest / f
                if not p.exists() or p.stat().st_size == 0:
                    ok = False
                    break
            meta = dest / "meta.json"
            if ok and meta.exists():
                res["status"] = "skipped"
                return res

        dest.mkdir(parents=True, exist_ok=True)
        copied = 0
        missing = []
        files_to_sync = list(SPEC_FILES)
        if bundle_p.exists():
            files_to_sync.append(".asset_bundle.json")

        for f in files_to_sync:
            sp = src / f
            dp = dest / f
            if not sp.exists() or sp.stat().st_size == 0:
                if f in SPEC_FILES:
                    missing.append(f)
                continue
            if dp.exists() and dp.stat().st_size > 0:
                continue
            shutil.copy2(sp, dp)
            copied += 1

        meta = {
            "std_no": std_no,
            "std_id": std_id,
            "title_zh": title,
            "prefix": prefix,
            "bucket": bucket,
            "source_part": part,
            "source_dir": str(src),
            "source_evidence_version": evidence_ver,
            "evidence_status": evidence_status,
            "audit_status": audit_status,
            "bundle_verified": bundle_verified,
            "merged_at": datetime.now().isoformat(timespec="seconds"),
            "missing_assets": missing,
        }
        with open(dest / "meta.json", "w", encoding="utf-8") as fp:
            json.dump(meta, fp, ensure_ascii=False, indent=2)

        res["copied"] = copied
        res["status"] = "ok" if not missing else "partial"
        if missing:
            res["error"] = f"missing:{','.join(missing)}"
        return res
    except Exception as e:
        res["status"] = "error"
        res["error"] = f"{type(e).__name__}:{e}"
        return res


def collect_tasks() -> list[tuple[str, str]]:
    tasks = []
    for part in range(1, 24):
        p = DELIVER_OLD / f"已解析part_{part:03d}"
        if not p.exists():
            continue
        part_s = f"{part:03d}"
        with os.scandir(p) as it:
            for e in it:
                if e.is_dir(follow_symlinks=False) and not e.name.startswith("重复"):
                    tasks.append((e.path, part_s))
    return tasks


def main() -> int:
    workers = int(os.environ.get("MERGE_WORKERS", "16"))
    BY_STD.mkdir(parents=True, exist_ok=True)
    MANIFEST.mkdir(parents=True, exist_ok=True)
    log_path = MANIFEST / "merge_by_std.log"
    tasks = collect_tasks()
    total = len(tasks)
    print(f"=== merge start tasks={total} workers={workers} ===", flush=True)
    t0 = time.time()
    ok = skip = partial = err = 0
    with log_path.open("a", encoding="utf-8") as log, ProcessPoolExecutor(max_workers=workers) as ex:
        log.write(f"\n=== START {datetime.now().isoformat()} tasks={total} ===\n")
        futs = {ex.submit(merge_one, t): t for t in tasks}
        done = 0
        for fut in as_completed(futs):
            done += 1
            r = fut.result()
            st = r["status"]
            if st == "ok":
                ok += 1
            elif st == "skipped":
                skip += 1
            elif st == "partial":
                partial += 1
            else:
                err += 1
            if r.get("error"):
                log.write(f"{r['status']}\t{r['std_id']}\t{r['error']}\n")
            if done % 500 == 0 or done == total:
                elapsed = max(time.time() - t0, 1e-6)
                rate = done / elapsed
                eta = (total - done) / rate if rate else 0
                msg = (
                    f"[{done}/{total}] ok={ok} skip={skip} partial={partial} err={err} "
                    f"rate={rate:.1f}/s eta={eta/60:.1f}min"
                )
                print(msg, flush=True)
                log.write(msg + "\n")
                log.flush()

    summary = {
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "total": total,
        "ok": ok,
        "skipped": skip,
        "partial": partial,
        "error": err,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    (MANIFEST / "merge_by_std_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return 0 if err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
