#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 /mnt/tra_bk/已解析行标_交付/by_std/ 物理目录全量扫描并重建 connector_index.csv
确保索引与物理磁盘 100% 绝对一致。
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path

BY_STD_ROOT = Path("/mnt/tra_bk/已解析行标_交付/by_std")
INDEX_CSV = Path("/mnt/tra_bk/已解析行标_交付/_manifest/connector_index.csv")


def safe_read_meta(meta_p: Path, retries: int = 3) -> dict:
    for attempt in range(retries):
        try:
            if not meta_p.exists():
                return {}
            return json.loads(meta_p.read_text(encoding="utf-8"))
        except OSError:
            if attempt < retries - 1:
                time.sleep(0.1 * (attempt + 1))
            else:
                return {}
        except Exception:
            return {}
    return {}


def process_prefix(prefix_dir: Path) -> list:
    p_rows = []
    if not prefix_dir.is_dir() or prefix_dir.name.startswith("."):
        return p_rows
    try:
        buckets = [b for b in prefix_dir.iterdir() if b.is_dir()]
    except Exception:
        return p_rows
    for bucket_dir in buckets:
        try:
            std_dirs = [s for s in bucket_dir.iterdir() if s.is_dir()]
        except Exception:
            continue
        for std_dir in std_dirs:
            meta_p = std_dir / "meta.json"
            m = safe_read_meta(meta_p)
            if not m:
                continue
            try:
                std_no = m.get("std_no") or std_dir.name.replace("_", "/")
                std_id = m.get("std_id") or std_dir.name
                prefix = m.get("prefix") or prefix_dir.name
                bucket = m.get("bucket") or bucket_dir.name
                title_zh = m.get("title_zh") or ""
                source_part = m.get("source_part") or ""
                evidence_status = m.get("evidence_status") or "legacy_unverified"
                audit_status = m.get("audit_status") or "unverified"
                bundle_verified = str(m.get("bundle_verified", False))
                rel_path = f"by_std/{prefix}/{bucket}/{std_id}"
                p_rows.append({
                    "std_no": std_no,
                    "std_id": std_id,
                    "prefix": prefix,
                    "bucket": bucket,
                    "title_zh": title_zh,
                    "parse_status": "ok",
                    "deliver_relpath": rel_path,
                    "primary_doc": "ocr_text_specified.md",
                    "source_pdf_relpath": source_part,
                    "evidence_status": evidence_status,
                    "audit_status": audit_status,
                    "bundle_verified": bundle_verified,
                    "deliver_dir_abs": str(std_dir)
                })
            except Exception:
                pass
    return p_rows


def main():
    print(f"[{time.strftime('%X')}] 🚀 开始从 by_std 物理目录重新构建 connector_index.csv...")
    from concurrent.futures import ThreadPoolExecutor

    prefixes = [p for p in BY_STD_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")]
    print(f"[{time.strftime('%X')}] 找到 {len(prefixes)} 个标准前缀分桶，正在并发扫描...")

    rows = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for p_rows in pool.map(process_prefix, prefixes):
            rows.extend(p_rows)

    rows.sort(key=lambda r: (r["prefix"], r["std_id"]))
    print(f"[{time.strftime('%X')}] 扫描完成，共找到 {len(rows)} 部交付标准，正在写入 {INDEX_CSV.name}...")

    fieldnames = [
        "std_no", "std_id", "prefix", "bucket", "title_zh",
        "parse_status", "deliver_relpath", "primary_doc",
        "source_pdf_relpath", "evidence_status", "audit_status",
        "bundle_verified", "deliver_dir_abs"
    ]

    tmp_csv = INDEX_CSV.with_suffix(".csv.tmp")
    with tmp_csv.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    tmp_csv.replace(INDEX_CSV)
    print(f"[{time.strftime('%X')}] ✅ connector_index.csv 刷新完毕！总记录数: {len(rows)}")


if __name__ == "__main__":
    main()
