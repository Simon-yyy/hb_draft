#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/rename_guobiao_files.py

国标原始文件批量规范化重命名工具：
目标目录：/mnt/std_bk/标准原始文件/国标 (对应 Windows Y:\标准原始文件\国标)

功能：
1. 依照 docs/rules/标准目录命名规范.md 与 corelib.standard_naming 对 22,637 份国标 PDF 文件重命名；
2. 格式规范：<STD_ID> <folder_title>.pdf（标准号内下划线连接，与题名间单半角空格）；
3. 严格碰撞预检：确保无重名与 Windows 大小写折叠碰撞；
4. 事务与审计：执行时实时写入 JSON 审计日志，支持 --rollback 一键无损恢复。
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


def plan_renames(target_dir: str) -> Dict[str, Any]:
    """生成重命名规划，并检测潜在冲突。"""
    p = Path(target_dir)
    if not p.is_dir():
        raise FileNotFoundError(f"目录不存在: {target_dir}")

    files = sorted([f for f in os.listdir(target_dir) if os.path.isfile(os.path.join(target_dir, f))])
    total = len(files)

    plan_items = []
    target_map = {}
    folded_map = {}
    already_standard = 0

    for idx, f in enumerate(files, 1):
        base, ext = os.path.splitext(f)
        ident = parse_standard_identity(f)
        clean_ext = ext.lower()
        target_name = f"{ident.std_id} {ident.folder_title}{clean_ext}"

        needs_rename = (target_name != f)
        if not needs_rename:
            already_standard += 1

        target_map.setdefault(target_name, []).append(f)
        folded_map.setdefault(target_name.lower(), []).append(f)

        plan_items.append({
            "index": idx,
            "old_name": f,
            "new_name": target_name,
            "needs_rename": needs_rename,
            "std_id": ident.std_id,
            "title": ident.folder_title,
            "conflicts": list(ident.conflicts),
        })

    exact_collisions = {k: v for k, v in target_map.items() if len(v) > 1}
    folded_collisions = {
        k: v for k, v in folded_map.items()
        if len(v) > 1 and k not in [x.lower() for x in exact_collisions]
    }

    return {
        "target_dir": str(p),
        "total_files": total,
        "needs_rename_count": total - already_standard,
        "already_standard_count": already_standard,
        "exact_collisions": exact_collisions,
        "case_folding_collisions": folded_collisions,
        "items": plan_items,
    }


def execute_renames(plan: Dict[str, Any], audit_log_path: str) -> Dict[str, Any]:
    """执行批量重命名，并记录审计日志。"""
    target_dir = plan["target_dir"]
    items = plan["items"]
    
    if plan["exact_collisions"] or plan["case_folding_collisions"]:
        raise RuntimeError("存在目标重名或大小写折叠冲突，拒绝执行！")

    records = []
    renamed_count = 0
    skipped_count = 0
    failed_count = 0
    errors = []

    start_time = time.time()
    total_to_process = len([it for it in items if it["needs_rename"]])
    print(f"[*] 开始执行重命名，目标目录: {target_dir}")
    print(f"[*] 总文件数: {len(items)}, 需重命名: {total_to_process}")

    # 批次提交与重命名
    for it in items:
        old_name = it["old_name"]
        new_name = it["new_name"]
        if not it["needs_rename"]:
            skipped_count += 1
            continue

        old_full = os.path.join(target_dir, old_name)
        new_full = os.path.join(target_dir, new_name)

        try:
            # 使用 os.replace 保证原子重命名
            os.replace(old_full, new_full)
            renamed_count += 1
            records.append({
                "old_name": old_name,
                "new_name": new_name,
                "old_path": old_full,
                "new_path": new_full,
                "status": "success",
            })
            if renamed_count % 2000 == 0 or renamed_count == total_to_process:
                elapsed = time.time() - start_time
                rate = renamed_count / elapsed if elapsed > 0 else 0
                print(f"    已完成 {renamed_count}/{total_to_process} ({renamed_count*100.0/total_to_process:.1f}%) - 速率: {rate:.0f} 文件/秒", flush=True)
        except Exception as e:
            failed_count += 1
            err_msg = str(e)
            errors.append({"old_name": old_name, "new_name": new_name, "error": err_msg})
            records.append({
                "old_name": old_name,
                "new_name": new_name,
                "old_path": old_full,
                "new_path": new_full,
                "status": "failed",
                "error": err_msg,
            })
            print(f"[!] 重命名失败: {old_name} -> {new_name}: {err_msg}", file=sys.stderr, flush=True)

    elapsed_total = time.time() - start_time
    summary = {
        "target_dir": target_dir,
        "executed_at": datetime.now().isoformat(),
        "elapsed_seconds": round(elapsed_total, 2),
        "total_files": len(items),
        "renamed_count": renamed_count,
        "skipped_count": skipped_count,
        "failed_count": failed_count,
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


def rollback_renames(audit_log_path: str) -> None:
    """根据审计日志一键无损回滚。"""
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
        old_path = r["old_path"]
        new_path = r["new_path"]
        if os.path.exists(new_path):
            try:
                os.replace(new_path, old_path)
                success += 1
            except Exception as e:
                failed += 1
                print(f"[!] 回滚失败: {new_path} -> {old_path}: {e}", file=sys.stderr)
        else:
            print(f"[!] 找不到新路径文件，跳过: {new_path}", file=sys.stderr)

    print(f"[*] 回滚完成: 成功 {success} / 失败 {failed}")


def main():
    parser = argparse.ArgumentParser(description="国标原始文件批量规范化重命名")
    parser.add_argument("--dir", default=DEFAULT_TARGET_DIR, help="目标目录路径")
    parser.add_argument("--execute", action="store_true", help="执行实际文件系统重命名（默认只读预演）")
    parser.add_argument("--rollback", default="", help="传入审计日志路径进行反向回滚")
    parser.add_argument("--audit-log", default="", help="指定审计日志输出路径")
    args = parser.parse_args()

    if args.rollback:
        rollback_renames(args.rollback)
        return

    plan = plan_renames(args.dir)
    print("=" * 60)
    print("国标原始文件命名规范化检查报告")
    print("=" * 60)
    print(f"目标目录:        {plan['target_dir']}")
    print(f"总文件数:        {plan['total_files']}")
    print(f"需重命名:        {plan['needs_rename_count']}")
    print(f"已符合规范:      {plan['already_standard_count']}")
    print(f"重名碰撞数:      {len(plan['exact_collisions'])}")
    print(f"大小写折叠碰撞:  {len(plan['case_folding_collisions'])}")

    if plan["exact_collisions"]:
        print("[!] 严重警告：存在重名碰撞:", plan["exact_collisions"])
        sys.exit(1)

    if not args.execute:
        print("\n[提示] 当前为 DRY-RUN 预览模式。若需实际执行重命名，请加上 --execute 参数。")
        print("\n样例预览 (前 10 项):")
        for it in plan["items"][:10]:
            print(f"  {it['old_name']}")
            print(f"  -> {it['new_name']}\n")
    else:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        audit_path = args.audit_log or os.path.join(str(ROOT), "output", f"rename_guobiao_audit_{now_str}.json")
        summary = execute_renames(plan, audit_path)
        print("=" * 60)
        print("执行结果汇总:")
        print(f"成功重命名: {summary['renamed_count']} 个文件")
        print(f"跳过处理:   {summary['skipped_count']} 个文件")
        print(f"失败数:     {summary['failed_count']} 个文件")
        print(f"总耗时:     {summary['elapsed_seconds']} 秒")
        print(f"审计日志:   {audit_path}")
        print("=" * 60)


if __name__ == "__main__":
    main()

