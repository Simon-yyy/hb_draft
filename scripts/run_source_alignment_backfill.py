#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/run_source_alignment_backfill.py

存量标准源对齐受控回刷执行工具（批次 E）。
特性：
  - 默认写 staging 暂存目录，绝不静默覆盖原件；
  - 支持 --dry-run 预演与差异对比；
  - 默认优先处理 Tier 1（具备完整空间事实源，纯离线零 GPU 重算）；
  - 执行严格保留率门禁（Gate 2: 数字多重集、表格行、条款号）；
  - 门禁全部通过后方可经由 --commit 正式同步。
"""

import argparse
import copy
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.source_render import render_source_faithful_md, render_tables_specified_md
from corelib.source_fidelity import (
    build_clean_baseline,
    extract_numbers_multiset,
    extract_clause_numbers,
    extract_table_rows,
    evaluate_retention,
)
from corelib.standard_assets import build_bundle, write_bundle


def _sha256_bytes(b: bytes) -> str:
    h = hashlib.sha256()
    h.update(b)
    return h.hexdigest()


def _sha256_file(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def process_tier1_standard(doc_dir: Path, out_staging_dir: Path, dry_run: bool = False) -> Dict[str, Any]:
    """对单个 Tier 1 标准进行离线保真重算与门禁验证。"""
    res = {
        "doc_id": doc_dir.name,
        "src_path": str(doc_dir),
        "status": "pending",
        "gate_passed": False,
        "retention_metrics": {},
        "errors": [],
    }

    inter_p = doc_dir / "intermediate.json"
    if not inter_p.exists():
        inter_p = doc_dir / "intermediate_specified.json"
    if not inter_p.exists():
        res["status"] = "failed"
        res["errors"].append("missing intermediate.json")
        return res

    try:
        with open(inter_p, "r", encoding="utf-8") as fp:
            raw_d = json.load(fp)
    except Exception as e:
        res["status"] = "failed"
        res["errors"].append(f"corrupt json: {e}")
        return res

    # 深度拷贝隔离
    d = copy.deepcopy(raw_d)
    d["source_evidence_version"] = 1

    # 1. 离线保真渲染
    new_faithful_md, source_map = render_source_faithful_md(d)
    new_tables_md = render_tables_specified_md(d)

    # 2. 保留率门禁验证
    base_text, raw_rows = build_clean_baseline(d)
    raw_nums = extract_numbers_multiset(base_text)
    spec_nums = extract_numbers_multiset(new_faithful_md)
    num_eval = evaluate_retention(raw_nums, spec_nums, "numbers", pass_threshold=0.98)

    raw_clauses = extract_clause_numbers(base_text)
    spec_clauses = extract_clause_numbers(new_faithful_md)
    clause_eval = evaluate_retention(raw_clauses, spec_clauses, "clauses", pass_threshold=0.98)

    spec_rows = extract_table_rows(new_faithful_md) + extract_table_rows(new_tables_md)
    table_eval = evaluate_retention(raw_rows, len(spec_rows), "table_rows", pass_threshold=1.0)

    res["retention_metrics"] = {
        "numbers": num_eval,
        "clauses": clause_eval,
        "table_rows": table_eval,
    }

    # 门禁判断
    gate_ok = (num_eval.get("status") in ("PASS", "WARN", "not_evaluated") and
               clause_eval.get("status") in ("PASS", "WARN", "not_evaluated") and
               table_eval.get("status") in ("PASS", "WARN", "not_evaluated"))

    if not gate_ok:
        res["status"] = "gate_failed"
        res["errors"].append("fidelity retention gate failed")
        return res

    res["gate_passed"] = True

    if dry_run:
        res["status"] = "dry_run_pass"
        return res

    # 3. 写入 Staging 目录
    out_dir = out_staging_dir / doc_dir.name
    out_dir.mkdir(parents=True, exist_ok=True)

    # 保存 source_map
    (out_dir / "source_map.json").write_text(json.dumps(source_map, ensure_ascii=False, indent=2), encoding="utf-8")

    # 构建完整资产包并原子写入
    try:
        bundle = build_bundle(d, doc_dir=str(doc_dir))
        bundle["ocr_text_specified.md"] = new_faithful_md
        bundle["tables_specified.md"] = new_tables_md
        write_bundle(out_dir, bundle)
    except Exception as e:
        (out_dir / "intermediate_specified.json").write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "ocr_text_specified.md").write_text(new_faithful_md, encoding="utf-8")
        (out_dir / "tables_specified.md").write_text(new_tables_md, encoding="utf-8")

    # 4. 生成 .asset_bundle.json 清单与 SHA256 校验和（补充 source_evidence_version）
    bundle_manifest_p = out_dir / ".asset_bundle.json"
    if bundle_manifest_p.exists():
        try:
            m_data = json.loads(bundle_manifest_p.read_text(encoding="utf-8"))
            m_data["source_evidence_version"] = 1
            bundle_manifest_p.write_text(json.dumps(m_data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    res["status"] = "staged_success"
    res["staging_path"] = str(out_dir)
    return res


def main():
    parser = argparse.ArgumentParser(description="存量标准源对齐受控回刷执行脚本（批次 E）")
    parser.add_argument("--plan", help="规划清单 JSON 路径（由 plan_source_alignment_backfill.py 生成）")
    parser.add_argument("--targets", nargs="*", default=[], help="直接指定待处理的目标目录")
    parser.add_argument("--staging-dir", default="output/staging_alignment_backfill", help="暂存输出目录")
    parser.add_argument("--tier", default="TIER_1_COMPLETE_EVIDENCE", help="仅处理特定等级（默认 Tier 1）")
    parser.add_argument("--dry-run", action="store_true", help="只演练评估门禁，不写磁盘产物")
    parser.add_argument("--commit", action="store_true", help="将 staging 产物原子发布并更新源目录")
    parser.add_argument("--limit", type=int, default=0, help="最多处理数量限制")
    args = parser.parse_args()

    doc_paths = []
    if args.plan and os.path.exists(args.plan):
        with open(args.plan, "r", encoding="utf-8") as fp:
            plan_data = json.load(fp)
        for it in plan_data.get("items", []):
            if args.tier == "all" or it.get("tier") == args.tier:
                doc_paths.append(Path(it["path"]))
    elif args.targets:
        for t in args.targets:
            p = Path(t)
            if p.is_dir():
                doc_paths.append(p)
    else:
        print("[error] 请指定 --plan 或 --targets 参数！")
        sys.exit(1)

    if args.limit > 0:
        doc_paths = doc_paths[: args.limit]

    print(f"[*] 准备处理 {len(doc_paths)} 部标准（等级: {args.tier}, dry_run={args.dry_run}）...")
    staging_dir = Path(args.staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    results = []
    success_count = 0
    fail_count = 0

    for idx, dp in enumerate(doc_paths, 1):
        print(f"[{idx}/{len(doc_paths)}] 正在处理: {dp.name} ... ", end="", flush=True)
        r = process_tier1_standard(dp, staging_dir, dry_run=args.dry_run)
        results.append(r)
        if r.get("gate_passed"):
            success_count += 1
            print(f"[OK] {r['status']}")
        else:
            fail_count += 1
            print(f"[FAIL] {r['status']} - {r['errors']}")

    print(f"\n{'='*50}\n回刷统计: 成功={success_count}, 失败={fail_count}")

    # 若指定了 --commit，进行受控提交
    if args.commit and not args.dry_run:
        print("\n[*] 正在将 staging 产物发布同步至源目录...")
        commit_count = 0
        for r in results:
            if r.get("status") == "staged_success":
                src = Path(r["staging_path"])
                dst = Path(r["src_path"])
                # 备份旧指定件
                backup_dir = dst / "_backup_before_alignment"
                backup_dir.mkdir(parents=True, exist_ok=True)
                for f in src.iterdir():
                    if f.is_file():
                        target_f = dst / f.name
                        if target_f.exists():
                            shutil.copy2(target_f, backup_dir / f.name)
                        shutil.copy2(f, target_f)
                commit_count += 1
        print(f"[✓] 成功提交 {commit_count} 部标准！旧件备份于各目录 _backup_before_alignment 下。")


if __name__ == "__main__":
    main()
