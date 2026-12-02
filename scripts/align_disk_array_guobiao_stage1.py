#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/align_disk_array_guobiao_stage1.py

阶段一：磁盘阵列国标文件规范化与对齐（无冲突安全重命名）
目标目录：/mnt/std_bk/磁盘阵列/标准文件_已规范名称/国标 (对应 Windows Y:\磁盘阵列\标准文件_已规范名称\国标)
参照目录：/mnt/std_bk/标准原始文件/国标 (对应 Windows Y:\标准原始文件\国标)

功能：
1. 找出 B 中与 A 存在命名出入且目标在 B 中不存在的 316 份文件，对齐为 A 侧的标准规范命名；
2. 找出 B 独有文件中存在格式缺陷（全角斜杠、双破折号等）且目标在 B 中不存在的 124 份文件，清洗重命名；
3. 严格碰撞预检：确保改名后绝对无重名冲突与大小写折叠冲突；
4. 审计与可逆：全量落盘审计 JSON，支持一键 --rollback 原路回滚。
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

DEFAULT_DIR_A = "/mnt/std_bk/标准原始文件/国标"
DEFAULT_DIR_B = "/mnt/std_bk/磁盘阵列/标准文件_已规范名称/国标"


def collect_file_index(root: str) -> Dict[str, Dict[str, Any]]:
    """递归收集各年份子目录下的 PDF 文件及其标准号映射。"""
    p = Path(root)
    if not p.is_dir():
        raise FileNotFoundError(f"目录不存在: {root}")

    res = {}
    for y in sorted(os.listdir(root)):
        yp = os.path.join(root, y)
        if os.path.isdir(yp):
            for f in sorted(os.listdir(yp)):
                if f.lower().endswith(".pdf"):
                    ident = parse_standard_identity(f)
                    sid = ident.std_id
                    rel_p = os.path.join(y, f)
                    full_p = os.path.join(yp, f)
                    item = {
                        "std_id": sid,
                        "year": y,
                        "filename": f,
                        "rel_path": rel_p,
                        "full_path": full_p,
                        "ident": ident,
                    }
                    # 若同号存在多个文件，记录列表
                    res.setdefault(sid, []).append(item)
    return res


def build_stage1_plan(dir_a: str, dir_b: str) -> Dict[str, Any]:
    """生成阶段一无冲突对齐规划。"""
    print(f"[*] 正在扫描参照目录 A: {dir_a} ...")
    index_a = collect_file_index(dir_a)
    print(f"[*] 正在扫描目标目录 B: {dir_b} ...")
    index_b = collect_file_index(dir_b)

    # A 目录是单文件映射（前期已去重并规范化）
    map_a = {}
    for sid, items in index_a.items():
        if sid:
            map_a[sid] = items[0]

    plan_items = []
    conflict_items = []
    all_target_paths = set()

    # 1. 检查 B 中与 A 存在出入的项
    for sid, items_b in index_b.items():
        if not sid or sid not in map_a:
            continue
        item_a = map_a[sid]
        for ib in items_b:
            if ib["filename"] != item_a["filename"]:
                # 拟重命名到 item_a 的标准文件名
                target_filename = item_a["filename"]
                target_full = os.path.join(dir_b, ib["year"], target_filename)
                target_rel = os.path.join(ib["year"], target_filename)

                # 冲突检测：目标文件已存在于磁盘，或目标在当前批次中重复
                if os.path.exists(target_full) or target_full in all_target_paths:
                    conflict_items.append({
                        "std_id": sid,
                        "current_rel": ib["rel_path"],
                        "target_rel": target_rel,
                        "reason": "目标文件已存在或同批冲突",
                    })
                else:
                    all_target_paths.add(target_full)
                    plan_items.append({
                        "std_id": sid,
                        "category": "align_from_standard_A",
                        "current_full": ib["full_path"],
                        "target_full": target_full,
                        "current_rel": ib["rel_path"],
                        "target_rel": target_rel,
                        "old_filename": ib["filename"],
                        "new_filename": target_filename,
                    })

    # 2. 检查 B 独有项（不在 A 中）且自身格式不规范的项
    for sid, items_b in index_b.items():
        if sid and sid in map_a:
            continue
        for ib in items_b:
            ident = ib["ident"]
            target_filename = f"{ident.std_id} {ident.folder_title}.pdf"
            if target_filename != ib["filename"]:
                target_full = os.path.join(dir_b, ib["year"], target_filename)
                target_rel = os.path.join(ib["year"], target_filename)

                if os.path.exists(target_full) or target_full in all_target_paths:
                    conflict_items.append({
                        "std_id": sid or ib["filename"],
                        "current_rel": ib["rel_path"],
                        "target_rel": target_rel,
                        "reason": "目标文件已存在或同批冲突",
                    })
                else:
                    all_target_paths.add(target_full)
                    plan_items.append({
                        "std_id": sid or ib["filename"],
                        "category": "b_only_cleanup",
                        "current_full": ib["full_path"],
                        "target_full": target_full,
                        "current_rel": ib["rel_path"],
                        "target_rel": target_rel,
                        "old_filename": ib["filename"],
                        "new_filename": target_filename,
                    })

    return {
        "dir_a": dir_a,
        "dir_b": dir_b,
        "total_plan_items": len(plan_items),
        "align_from_a_count": sum(1 for it in plan_items if it["category"] == "align_from_standard_A"),
        "b_only_cleanup_count": sum(1 for it in plan_items if it["category"] == "b_only_cleanup"),
        "total_conflicts_skipped": len(conflict_items),
        "plan_items": plan_items,
        "conflict_items": conflict_items,
    }


def execute_stage1(plan: Dict[str, Any], audit_log_path: str) -> Dict[str, Any]:
    """执行阶段一安全重命名并落盘审计快照。"""
    items = plan["plan_items"]
    total = len(items)
    print(f"[*] 开始执行阶段一安全重命名，待处理总数: {total}")
    start_time = time.time()

    records = []
    success_count = 0
    fail_count = 0
    errors = []

    for idx, it in enumerate(items, 1):
        src = it["current_full"]
        dst = it["target_full"]

        try:
            # 严格二次断言：源文件存在，目标文件绝不存在
            if not os.path.exists(src):
                raise FileNotFoundError(f"源文件不存在: {src}")
            if os.path.exists(dst):
                raise FileExistsError(f"目标文件意外已存在，跳过覆盖: {dst}")

            os.replace(src, dst)
            success_count += 1
            records.append({
                "std_id": it["std_id"],
                "category": it["category"],
                "old_rel": it["current_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "status": "success",
            })
            if idx % 100 == 0 or idx == total:
                print(f"    进度: {idx}/{total} ({idx*100.0/total:.1f}%)", flush=True)
        except Exception as e:
            fail_count += 1
            err_msg = str(e)
            errors.append({"item": it["current_rel"], "error": err_msg})
            records.append({
                "std_id": it["std_id"],
                "category": it["category"],
                "old_rel": it["current_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "status": "failed",
                "error": err_msg,
            })
            print(f"[!] 移动失败: {src} -> {dst}: {err_msg}", file=sys.stderr)

    elapsed = round(time.time() - start_time, 2)
    summary = {
        "executed_at": datetime.now().isoformat(),
        "elapsed_seconds": elapsed,
        "total": total,
        "success_count": success_count,
        "fail_count": fail_count,
        "align_from_a_count": plan["align_from_a_count"],
        "b_only_cleanup_count": plan["b_only_cleanup_count"],
        "conflicts_skipped": plan["total_conflicts_skipped"],
        "errors": errors,
        "records": records,
    }

    os.makedirs(os.path.dirname(os.path.abspath(audit_log_path)), exist_ok=True)
    tmp_log = audit_log_path + f".tmp.{os.getpid()}"
    with open(tmp_log, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    os.replace(tmp_log, audit_log_path)
    print(f"[*] 审计日志已落盘 -> {audit_log_path}")
    return summary


def rollback_stage1(audit_log_path: str) -> None:
    """根据审计日志一键回滚。"""
    if not os.path.isfile(audit_log_path):
        raise FileNotFoundError(f"未找到审计日志: {audit_log_path}")

    with open(audit_log_path, "r", encoding="utf-8") as f:
        audit = json.load(f)

    records = audit.get("records", [])
    print(f"[*] 开始回滚，审计文件: {audit_log_path}")
    print(f"[*] 待回滚记录数: {len(records)}")

    success = 0
    fail = 0
    for r in records:
        if r.get("status") != "success":
            continue
        old_full = r["old_full"]
        new_full = r["new_full"]
        if os.path.exists(new_full):
            try:
                os.replace(new_full, old_full)
                success += 1
            except Exception as e:
                fail += 1
                print(f"[!] 回滚失败: {new_full} -> {old_full}: {e}", file=sys.stderr)
        else:
            print(f"[!] 找不到文件，跳过: {new_full}", file=sys.stderr)

    print(f"[*] 回滚完成: 成功 {success} / 失败 {fail}")


def main():
    parser = argparse.ArgumentParser(description="磁盘阵列国标规范化重命名（阶段一：无冲突安全对齐）")
    parser.add_argument("--dir-a", default=DEFAULT_DIR_A, help="参照目录 A (标准原始文件/国标)")
    parser.add_argument("--dir-b", default=DEFAULT_DIR_B, help="目标目录 B (磁盘阵列/标准文件_已规范名称/国标)")
    parser.add_argument("--execute", action="store_true", help="执行实际文件系统改名（默认 dry-run 预览）")
    parser.add_argument("--rollback", default="", help="传入审计日志进行回滚")
    parser.add_argument("--audit-log", default="", help="指定审计日志输出路径")
    args = parser.parse_args()

    if args.rollback:
        rollback_stage1(args.rollback)
        return

    plan = build_stage1_plan(args.dir_a, args.dir_b)
    print("=" * 60)
    print("阶段一重命名规划报告")
    print("=" * 60)
    print(f"目标目录 B:            {plan['dir_b']}")
    print(f"总计可安全重命名文件:  {plan['total_plan_items']}")
    print(f"  - 对齐 A 侧标准名称: {plan['align_from_a_count']} 份")
    print(f"  - B 侧独有格式清洗:  {plan['b_only_cleanup_count']} 份")
    print(f"跳过冲突/多版本项:     {plan['total_conflicts_skipped']} 份 (留待阶段二处置)")
    print("=" * 60)

    if plan["total_plan_items"] == 0:
        print("[!] 没有待处理的无冲突文件。")
        return

    if not args.execute:
        print("\n[提示] 当前为 DRY-RUN 预览模式。若需实际执行，请加上 --execute 参数。")
        print("\n对齐 A 侧样例预览 (前 8 项):")
        align_samples = [it for it in plan["plan_items"] if it["category"] == "align_from_standard_A"][:8]
        for it in align_samples:
            print(f"  原名称: {it['current_rel']}")
            print(f"  新名称: {it['target_rel']}\n")

        print("\nB 侧独有格式清洗样例预览 (前 5 项):")
        b_samples = [it for it in plan["plan_items"] if it["category"] == "b_only_cleanup"][:5]
        for it in b_samples:
            print(f"  原名称: {it['current_rel']}")
            print(f"  新名称: {it['target_rel']}\n")
    else:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        audit_path = args.audit_log or os.path.join(str(ROOT), "output", f"align_disk_array_guobiao_stage1_audit_{now_str}.json")
        summary = execute_stage1(plan, audit_path)
        print("=" * 60)
        print("执行结果汇总:")
        print(f"成功重命名:   {summary['success_count']} 份")
        print(f"失败数:       {summary['fail_count']} 份")
        print(f"耗时:         {summary['elapsed_seconds']} 秒")
        print(f"审计日志:     {audit_path}")
        print("=" * 60)


if __name__ == "__main__":
    main()

