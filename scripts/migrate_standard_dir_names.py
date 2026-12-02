#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/migrate_standard_dir_names.py

标准结果目录受控重命名迁移工具（第 9 节 CR-09 落地）。
特性：
1. 默认 --dry-run 预演模式，仅记录日志，不改动文件系统；
2. 事务日志记录，支持安全审核与追溯；
3. 大小写敏感重命名安全策略：针对 Windows/CIFS 文件系统，大小写变更经由临时名中转；
4. 仅处理 conflicts 为空的项，冲突项严格跳过并标记待核；
5. 更新内部 meta.json 中的旧目录别名记录（original_source_dir）。
"""

import argparse
import json
import os
import shutil
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def migrate_single_dir(
    item: Dict[str, Any],
    dry_run: bool = True
) -> Dict[str, Any]:
    parent = Path(item["source_parent"])
    old_p = parent / item["old_name"]
    new_p = parent / item["new_name"]

    res = {
        "old_path": str(old_p),
        "new_path": str(new_p),
        "status": "pending",
        "error": None,
    }

    if not old_p.exists():
        res["status"] = "skipped_not_found"
        return res

    if item.get("conflicts"):
        res["status"] = "skipped_has_conflicts"
        res["error"] = ",".join(item["conflicts"])
        return res

    if old_p == new_p:
        res["status"] = "skipped_identical"
        return res

    if dry_run:
        res["status"] = "dry_run_rename"
        return res

    # 实际执行重命名
    try:
        # 大小写变更冲突安全处理：如果两路径仅大小写不同，采用同目录唯一临时中转名
        is_case_only = (old_p.name.lower() == new_p.name.lower())
        if is_case_only:
            tmp_name = f".tmp_rename_{uuid.uuid4().hex[:8]}"
            tmp_p = parent / tmp_name
            old_p.rename(tmp_p)
            tmp_p.rename(new_p)
        else:
            if new_p.exists():
                res["status"] = "error_target_exists"
                res["error"] = "target directory already exists"
                return res
            old_p.rename(new_p)

        # 更新内部 meta.json 记录原始路径
        meta_p = new_p / "meta.json"
        if meta_p.exists():
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                meta.setdefault("original_folder_name", item["old_name"])
                meta["normalized_folder_name"] = item["new_name"]
                meta["renamed_at"] = datetime.now().isoformat()
                meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

        res["status"] = "success"
    except Exception as e:
        res["status"] = "error"
        res["error"] = str(e)

    return res


def main():
    parser = argparse.ArgumentParser(description="标准结果目录受控重命名迁移工具（第 9 节）")
    parser.add_argument("--plan", required=True, help="由 plan_standard_dir_names.py 生成的规划 JSON")
    parser.add_argument("--commit", action="store_true", help="确认提交重命名（默认未开启时仅 dry-run）")
    parser.add_argument("--log", default="naming_migration_log.json", help="输出迁移事务日志")
    parser.add_argument("--limit", type=int, default=0, help="最多处理条数（0为不限制）")
    parser.add_argument("--workers", type=int, default=32, help="并发线程数 (默认32)")
    args = parser.parse_args()

    if not os.path.exists(args.plan):
        print(f"[error] 未找到计划文件: {args.plan}")
        sys.exit(1)

    with open(args.plan, "r", encoding="utf-8") as fp:
        plan_data = json.load(fp)

    items = plan_data.get("items", [])
    needs_action = [it for it in items if it.get("needs_rename") and not it.get("conflicts")]

    if args.limit > 0:
        needs_action = needs_action[: args.limit]

    dry_run = not args.commit
    print(f"[*] 规划迁移总数: {len(needs_action)} 部标准目录（模式: {'DRY-RUN 演练' if dry_run else 'COMMIT 真实提交'}，线程数: {args.workers}）...")

    from concurrent.futures import ThreadPoolExecutor, as_completed
    results = []
    success_cnt = 0
    fail_cnt = 0

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(migrate_single_dir, it, dry_run=dry_run): it for it in needs_action}
        for idx, fut in enumerate(as_completed(futures), 1):
            r = fut.result()
            results.append(r)
            if r["status"] in ("success", "dry_run_rename"):
                success_cnt += 1
            else:
                fail_cnt += 1

            if idx % 2000 == 0 or idx == len(needs_action):
                elapsed = max(time.time() - t0, 0.001)
                speed = idx / elapsed
                print(f"[*] 处理进度: [{idx}/{len(needs_action)}] (成功/演练: {success_cnt}, 失败/跳过: {fail_cnt}) | 速度: {speed:.1f} 部/秒")

    log_data = {
        "executed_at": datetime.now().isoformat(),
        "mode": "dry_run" if dry_run else "commit",
        "total": len(needs_action),
        "success": success_cnt,
        "failed": fail_cnt,
        "details": results,
    }

    with open(args.log, "w", encoding="utf-8") as fp:
        json.dump(log_data, fp, ensure_ascii=False, indent=2)
    print(f"[✓] 事务日志已写入: {args.log}")


if __name__ == "__main__":
    main()
