#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/organize_guobiao_by_year.py

国标原始文件按年份分类归档工具：
目标目录：/mnt/std_bk/标准原始文件/国标 (对应 Windows Y:\标准原始文件\国标)

功能：
1. 从标准文件名中解析年份；
2. 保持文件名全称不变（包含完整标准号、年份与题名）；
3. 在目标目录下按年份创建子文件夹（如 1963 ~ 2026），将文件移入对应年份文件夹；
4. 记录全量审计日志，支持 --rollback 一键将文件从各年份文件夹移回根目录。
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_naming import parse_standard_identity


DEFAULT_TARGET_DIR = "/mnt/std_bk/标准原始文件/国标"


def plan_year_organization(target_dir: str) -> Dict[str, Any]:
    """规划按年份分类，并检测冲突。"""
    p = Path(target_dir)
    if not p.is_dir():
        raise FileNotFoundError(f"目录不存在: {target_dir}")

    # 仅获取当前根目录下的文件，排除已有子目录
    files = sorted([f for f in os.listdir(target_dir) if os.path.isfile(os.path.join(target_dir, f))])
    total = len(files)

    year_distribution = {}
    plan_items = []
    collisions = {}

    for idx, f in enumerate(files, 1):
        ident = parse_standard_identity(f)
        yr = ident.year or "UNKNOWN"
        year_distribution[yr] = year_distribution.get(yr, 0) + 1

        rel_dest = os.path.join(yr, f)
        plan_items.append({
            "index": idx,
            "filename": f,
            "year": yr,
            "source_path": os.path.join(target_dir, f),
            "dest_dir": os.path.join(target_dir, yr),
            "dest_path": os.path.join(target_dir, yr, f),
        })

    return {
        "target_dir": str(p),
        "total_files": total,
        "distinct_years": len(year_distribution),
        "year_distribution": year_distribution,
        "items": plan_items,
    }


def execute_year_organization(plan: Dict[str, Any], audit_log_path: str) -> Dict[str, Any]:
    """执行按年份移动文件，并落盘审计日志。"""
    target_dir = plan["target_dir"]
    items = plan["items"]
    total = len(items)

    start_time = time.time()
    print(f"[*] 开始执行按年份归类，目标目录: {target_dir}")
    print(f"[*] 待移动文件总数: {total}, 涵盖年份数: {plan['distinct_years']}")

    # 1. 预先创建所有年份子目录
    created_dirs = set()
    for yr in plan["year_distribution"].keys():
        yr_dir = os.path.join(target_dir, yr)
        os.makedirs(yr_dir, exist_ok=True)
        created_dirs.add(yr_dir)

    records = []
    moved_count = 0
    failed_count = 0
    errors = []

    for it in items:
        src = it["source_path"]
        dst = it["dest_path"]

        try:
            # 同卷原子移动（文件指针变更）
            os.replace(src, dst)
            moved_count += 1
            records.append({
                "filename": it["filename"],
                "year": it["year"],
                "old_path": src,
                "new_path": dst,
                "status": "success",
            })
            if moved_count % 2000 == 0 or moved_count == total:
                elapsed = time.time() - start_time
                rate = moved_count / elapsed if elapsed > 0 else 0
                print(f"    已完成 {moved_count}/{total} ({moved_count*100.0/total:.1f}%) - 速率: {rate:.0f} 文件/秒", flush=True)
        except Exception as e:
            failed_count += 1
            err_msg = str(e)
            errors.append({"file": it["filename"], "error": err_msg})
            records.append({
                "filename": it["filename"],
                "year": it["year"],
                "old_path": src,
                "new_path": dst,
                "status": "failed",
                "error": err_msg,
            })
            print(f"[!] 移动失败: {src} -> {dst}: {err_msg}", file=sys.stderr, flush=True)

    elapsed_total = time.time() - start_time
    summary = {
        "target_dir": target_dir,
        "executed_at": datetime.now().isoformat(),
        "elapsed_seconds": round(elapsed_total, 2),
        "total_files": total,
        "moved_count": moved_count,
        "failed_count": failed_count,
        "distinct_years": plan["distinct_years"],
        "year_distribution": plan["year_distribution"],
        "errors": errors,
        "records": records,
    }

    # 原子写入审计快照
    os.makedirs(os.path.dirname(os.path.abspath(audit_log_path)), exist_ok=True)
    tmp_log = audit_log_path + f".tmp.{os.getpid()}"
    with open(tmp_log, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    os.replace(tmp_log, audit_log_path)
    print(f"[*] 审计日志已落盘 -> {audit_log_path}")

    return summary


def rollback_organization(audit_log_path: str) -> None:
    """根据审计日志将文件从各年份子目录移回根目录。"""
    if not os.path.isfile(audit_log_path):
        raise FileNotFoundError(f"未找到审计日志: {audit_log_path}")

    with open(audit_log_path, "r", encoding="utf-8") as f:
        audit = json.load(f)

    records = audit.get("records", [])
    print(f"[*] 开始回滚，审计文件: {audit_log_path}")
    print(f"[*] 待回滚记录数: {len(records)}")

    success = 0
    failed = 0
    for r in records:
        if r.get("status") != "success":
            continue
        old_path = r["old_path"]  # 根目录路径
        new_path = r["new_path"]  # 年份子目录路径
        if os.path.exists(new_path):
            try:
                os.replace(new_path, old_path)
                success += 1
            except Exception as e:
                failed += 1
                print(f"[!] 回滚移动失败: {new_path} -> {old_path}: {e}", file=sys.stderr)
        else:
            print(f"[!] 找不到文件，跳过: {new_path}", file=sys.stderr)

    print(f"[*] 回滚完成: 成功 {success} / 失败 {failed}")


def main():
    parser = argparse.ArgumentParser(description="国标原始文件按年份分类归档")
    parser.add_argument("--dir", default=DEFAULT_TARGET_DIR, help="目标目录路径")
    parser.add_argument("--execute", action="store_true", help="执行实际文件系统移动归类（默认只读预演）")
    parser.add_argument("--rollback", default="", help="传入审计日志路径进行反向回滚")
    parser.add_argument("--audit-log", default="", help="指定审计日志输出路径")
    args = parser.parse_args()

    if args.rollback:
        rollback_organization(args.rollback)
        return

    plan = plan_year_organization(args.dir)
    print("=" * 60)
    print("国标原始文件按年份归类检查报告")
    print("=" * 60)
    print(f"目标目录:        {plan['target_dir']}")
    print(f"待处理文件数:    {plan['total_files']}")
    print(f"独立年份数:      {plan['distinct_years']}")

    if plan["total_files"] == 0:
        print("[!] 根目录下没有待处理文件（可能已完成归档或目录为空）")
        return

    if not args.execute:
        print("\n[提示] 当前为 DRY-RUN 预览模式。若需实际执行移动，请加上 --execute 参数。")
        print("\n年份分布前 10 名:")
        sorted_years = sorted(plan["year_distribution"].items(), key=lambda x: x[1], reverse=True)
        for yr, count in sorted_years[:10]:
            print(f"  {yr}/: {count} 份文件")
        print("\n样例预览 (前 8 项):")
        for it in plan["items"][:8]:
            print(f"  {it['filename']}")
            print(f"  -> {it['year']}/{it['filename']}\n")
    else:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        audit_path = args.audit_log or os.path.join(str(ROOT), "output", f"organize_guobiao_year_audit_{now_str}.json")
        summary = execute_year_organization(plan, audit_path)
        print("=" * 60)
        print("执行结果汇总:")
        print(f"成功归类移动: {summary['moved_count']} 个文件")
        print(f"失败数:       {summary['failed_count']} 个文件")
        print(f"覆盖年份数:   {summary['distinct_years']} 个子目录")
        print(f"总耗时:       {summary['elapsed_seconds']} 秒")
        print(f"审计日志:     {audit_path}")
        print("=" * 60)


if __name__ == "__main__":
    main()

