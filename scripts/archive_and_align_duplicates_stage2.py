#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/archive_and_align_duplicates_stage2.py

阶段二：磁盘阵列国标多版本/重名冲突治理（方案 A：去重归档 + 主版本规范化）
目标目录：/mnt/std_bk/磁盘阵列/标准文件_已规范名称/国标 (对应 Windows Y:\磁盘阵列\标准文件_已规范名称\国标)
参照目录：/mnt/std_bk/标准原始文件/国标 (对应 Windows Y:\标准原始文件\国标)

执行逻辑：
1. 区分「标准正本 + 独立修改单」（25 组）：正本与修改单属于不同法定资产，双方均完整保留在现役目录下；
2. 真实重复版本（608 组，涉及 1,217 份文件）：
   - 引入深度多维仲裁规则选定 Primary 主版本：
     【第 1 优先级】真实总页数最大（确保不漏页、缺页、缺附录，优先完整正本）；
     【第 2 优先级】同页数下体积最大（优先高分辨率、高清完整扫描版）；
     【第 3 优先级】同页数同体积下优先规范标题与无下载噪声；
   - 将 609 份副版本/冗余文件安全移入同卷下的 `_duplicate_archive/<年份>/<原文件名>` 归档备份；
   - 将主版本无冲突重命名为严格规范的 `<STD_ID> <规范题名>.pdf`；
3. 全量落盘审计 JSON，支持一键 --rollback 原路回滚恢复。
"""

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pypdf
from corelib.standard_naming import parse_standard_identity

DEFAULT_DIR_A = "/mnt/std_bk/标准原始文件/国标"
DEFAULT_DIR_B = "/mnt/std_bk/磁盘阵列/标准文件_已规范名称/国标"
CACHE_PATH = os.path.join(str(ROOT), "output", "pdf_duplicate_page_counts_cache.json")


def get_pdf_page_count(path: str) -> int:
    try:
        reader = pypdf.PdfReader(path)
        return len(reader.pages)
    except Exception:
        return -1


def build_stage2_plan(dir_a: str, dir_b: str, max_workers: int = 8) -> Dict[str, Any]:
    print(f"[*] 正在读取参照目录 A: {dir_a} ...")
    canon_a = {}
    for y in os.listdir(dir_a):
        yp = os.path.join(dir_a, y)
        if os.path.isdir(yp):
            for f in os.listdir(yp):
                if f.lower().endswith(".pdf"):
                    ident = parse_standard_identity(f)
                    if ident.std_id:
                        canon_a[ident.std_id] = f

    print(f"[*] 正在分析目标目录 B 中的多版本与重复文件: {dir_b} ...")
    std_to_b = defaultdict(list)
    for y in sorted(os.listdir(dir_b)):
        yp = os.path.join(dir_b, y)
        if os.path.isdir(yp) and y != "_duplicate_archive":
            for f in sorted(os.listdir(yp)):
                if f.lower().endswith(".pdf"):
                    ident = parse_standard_identity(f)
                    sid = ident.std_id or f
                    full_p = os.path.join(yp, f)
                    size = os.path.getsize(full_p)
                    std_to_b[sid].append({
                        "year": y,
                        "filename": f,
                        "full_path": full_p,
                        "rel_path": os.path.join(y, f),
                        "size": size,
                        "ident": ident,
                    })

    # 切分：正本与修改单不混排
    true_dup_groups = []
    preserved_amendment_groups = []

    for sid, flist in std_to_b.items():
        if len(flist) > 1:
            amendments = [x for x in flist if "修改单" in x["filename"]]
            base_standards = [x for x in flist if "修改单" not in x["filename"]]
            if amendments and base_standards:
                preserved_amendment_groups.append((sid, [x["filename"] for x in flist]))
                if len(base_standards) > 1:
                    true_dup_groups.append((sid, base_standards))
                if len(amendments) > 1:
                    true_dup_groups.append((sid, amendments))
            else:
                true_dup_groups.append((sid, flist))

    # 收集需要检查页数的文件列表
    files_to_check = []
    for sid, flist in true_dup_groups:
        for it in flist:
            files_to_check.append(it["full_path"])

    # 尝试读取或更新页数缓存
    page_cache = {}
    if os.path.isfile(CACHE_PATH):
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as f:
                page_cache = json.load(f)
        except Exception:
            page_cache = {}

    missing_files = [p for p in files_to_check if p not in page_cache]
    if missing_files:
        print(f"[*] 正在并发读取 {len(missing_files)} 份重复文件的真实总页数 (线程数: {max_workers}) ...")
        start_scan = time.time()
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_file = {executor.submit(get_pdf_page_count, p): p for p in missing_files}
            done_cnt = 0
            for future in as_completed(future_to_file):
                p = future_to_file[future]
                page_cache[p] = future.result()
                done_cnt += 1
                if done_cnt % 200 == 0 or done_cnt == len(missing_files):
                    print(f"    页数核验进度: {done_cnt}/{len(missing_files)} ({done_cnt*100.0/len(missing_files):.1f}%)")
        print(f"[*] 页数扫描完成，耗时: {time.time()-start_scan:.2f} 秒")
        os.makedirs(os.path.dirname(os.path.abspath(CACHE_PATH)), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(page_cache, f, ensure_ascii=False, indent=2)

    plan_archive = []
    plan_rename_primaries = []

    for sid, flist in sorted(true_dup_groups, key=lambda x: x[0]):
        is_amendment_group = all("修改单" in x["filename"] for x in flist)

        if not is_amendment_group and sid in canon_a and "修改单" not in canon_a[sid]:
            target_canon = canon_a[sid]
        else:
            best_title = ""
            for it in flist:
                t = it["ident"].folder_title
                if not t.startswith(") 1") and not t.startswith("附录A") and "_F_" not in t and len(t) > len(best_title):
                    best_title = t
            if not best_title:
                best_title = flist[0]["ident"].folder_title
            target_canon = f"{sid} {best_title}.pdf"

        # 排序选定主版本：页数最大 > 体积最大 > 标题规范
        def sort_key(it):
            pg = page_cache.get(it["full_path"], -1)
            is_exact_name = (it["filename"] == target_canon)
            no_noise = ("_F_" not in it["filename"] and "_v2" not in it["filename"] and not it["filename"].startswith(") 1"))
            return (pg, it["size"], is_exact_name, no_noise)

        sorted_flist = sorted(flist, key=sort_key, reverse=True)
        primary = sorted_flist[0]
        secondaries = sorted_flist[1:]

        for sec in secondaries:
            archive_full = os.path.join(dir_b, "_duplicate_archive", sec["year"], sec["filename"])
            archive_rel = os.path.join("_duplicate_archive", sec["year"], sec["filename"])
            plan_archive.append({
                "std_id": sid,
                "year": sec["year"],
                "filename": sec["filename"],
                "source_full": sec["full_path"],
                "target_full": archive_full,
                "source_rel": sec["rel_path"],
                "target_rel": archive_rel,
                "pages": page_cache.get(sec["full_path"], -1),
                "size": sec["size"],
                "action": "move_to_archive",
            })

        target_primary_full = os.path.join(dir_b, primary["year"], target_canon)
        target_primary_rel = os.path.join(primary["year"], target_canon)
        needs_rename = (primary["filename"] != target_canon)

        plan_rename_primaries.append({
            "std_id": sid,
            "year": primary["year"],
            "current_filename": primary["filename"],
            "target_filename": target_canon,
            "source_full": primary["full_path"],
            "target_full": target_primary_full,
            "source_rel": primary["rel_path"],
            "target_rel": target_primary_rel,
            "pages": page_cache.get(primary["full_path"], -1),
            "size": primary["size"],
            "needs_rename": needs_rename,
            "action": "rename_primary" if needs_rename else "keep_as_is",
        })

    return {
        "dir_a": dir_a,
        "dir_b": dir_b,
        "total_true_dup_groups": len(true_dup_groups),
        "preserved_amendment_groups_count": len(preserved_amendment_groups),
        "total_archive_items": len(plan_archive),
        "total_primaries": len(plan_rename_primaries),
        "primaries_needing_rename": sum(1 for it in plan_rename_primaries if it["needs_rename"]),
        "plan_archive": plan_archive,
        "plan_primaries": plan_rename_primaries,
        "preserved_amendment_groups": preserved_amendment_groups,
    }


def execute_stage2(plan: Dict[str, Any], audit_log_path: str) -> Dict[str, Any]:
    dir_b = plan["dir_b"]
    archive_items = plan["plan_archive"]
    primary_items = plan["plan_primaries"]

    start_time = time.time()
    print("=" * 60)
    print(f"[*] 开始执行阶段二（去重归档 + 主版本规范化）...")
    print(f"[*] 待归档副版本文件数: {len(archive_items)}")
    print(f"[*] 待规范化主版本数:   {plan['primaries_needing_rename']}")
    print("=" * 60)

    records = []
    archive_success = 0
    archive_failed = 0
    rename_success = 0
    rename_failed = 0
    errors = []

    print("[1/2] 正在移送副版本文件至 _duplicate_archive/ ...")
    for it in archive_items:
        src = it["source_full"]
        dst = it["target_full"]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            if not os.path.exists(src):
                raise FileNotFoundError(f"源文件不存在: {src}")
            os.replace(src, dst)
            archive_success += 1
            records.append({
                "std_id": it["std_id"],
                "step": "archive_secondary",
                "old_rel": it["source_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "pages": it["pages"],
                "size": it["size"],
                "status": "success",
            })
        except Exception as e:
            archive_failed += 1
            err_msg = str(e)
            errors.append({"action": "archive", "item": it["source_rel"], "error": err_msg})
            records.append({
                "std_id": it["std_id"],
                "step": "archive_secondary",
                "old_rel": it["source_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "pages": it["pages"],
                "size": it["size"],
                "status": "failed",
                "error": err_msg,
            })
            print(f"[!] 归档失败: {src} -> {dst}: {err_msg}", file=sys.stderr)

    print("[2/2] 正在规范化主版本文件名 ...")
    for it in primary_items:
        if not it["needs_rename"]:
            continue
        src = it["source_full"]
        dst = it["target_full"]
        try:
            if not os.path.exists(src):
                raise FileNotFoundError(f"主版本源文件不存在: {src}")
            if os.path.exists(dst):
                raise FileExistsError(f"目标文件意外存在: {dst}")
            os.replace(src, dst)
            rename_success += 1
            records.append({
                "std_id": it["std_id"],
                "step": "rename_primary",
                "old_rel": it["source_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "pages": it["pages"],
                "size": it["size"],
                "status": "success",
            })
        except Exception as e:
            rename_failed += 1
            err_msg = str(e)
            errors.append({"action": "rename_primary", "item": it["source_rel"], "error": err_msg})
            records.append({
                "std_id": it["std_id"],
                "step": "rename_primary",
                "old_rel": it["source_rel"],
                "new_rel": it["target_rel"],
                "old_full": src,
                "new_full": dst,
                "pages": it["pages"],
                "size": it["size"],
                "status": "failed",
                "error": err_msg,
            })
            print(f"[!] 主版本改名失败: {src} -> {dst}: {err_msg}", file=sys.stderr)

    elapsed = round(time.time() - start_time, 2)
    summary = {
        "executed_at": datetime.now().isoformat(),
        "elapsed_seconds": elapsed,
        "total_true_dup_groups": plan["total_true_dup_groups"],
        "archive_success": archive_success,
        "archive_failed": archive_failed,
        "rename_success": rename_success,
        "rename_failed": rename_failed,
        "errors": errors,
        "records": records,
    }

    os.makedirs(os.path.dirname(os.path.abspath(audit_log_path)), exist_ok=True)
    tmp_log = audit_log_path + f".tmp.{os.getpid()}"
    with open(tmp_log, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    os.replace(tmp_log, audit_log_path)
    print(f"[*] 审计快照已落盘 -> {audit_log_path}")
    return summary


def rollback_stage2(audit_log_path: str) -> None:
    if not os.path.isfile(audit_log_path):
        raise FileNotFoundError(f"未找到审计日志: {audit_log_path}")

    with open(audit_log_path, "r", encoding="utf-8") as f:
        audit = json.load(f)

    records = audit.get("records", [])
    print(f"[*] 开始回滚阶段二，审计文件: {audit_log_path}")
    print(f"[*] 待回滚记录数: {len(records)}")

    success = 0
    fail = 0
    for r in reversed(records):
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
    parser = argparse.ArgumentParser(description="阶段二：磁盘阵列国标多版本去重归档与规范化")
    parser.add_argument("--dir-a", default=DEFAULT_DIR_A, help="参照目录 A")
    parser.add_argument("--dir-b", default=DEFAULT_DIR_B, help="目标目录 B")
    parser.add_argument("--execute", action="store_true", help="执行实际文件系统变更（默认 dry-run 预览）")
    parser.add_argument("--rollback", default="", help="传入审计日志进行回滚")
    parser.add_argument("--audit-log", default="", help="指定审计快照输出路径")
    parser.add_argument("--workers", type=int, default=8, help="并发扫描线程数")
    args = parser.parse_args()

    if args.rollback:
        rollback_stage2(args.rollback)
        return

    plan = build_stage2_plan(args.dir_a, args.dir_b, max_workers=args.workers)
    print("=" * 60)
    print("阶段二多版本去重归档规划报告 (方案 A：页数>体积>规范名)")
    print("=" * 60)
    print(f"目标目录 B:                 {plan['dir_b']}")
    print(f"真实重复版本组数:           {plan['total_true_dup_groups']} 组")
    print(f"  - 待归档副版本文件数:     {plan['total_archive_items']} 份 (移入 _duplicate_archive/)")
    print(f"  - 保留主版本总数:         {plan['total_primaries']} 份")
    print(f"  - 其中需规范化改名主版本: {plan['primaries_needing_rename']} 份")
    print(f"正本与修改单共存保护组数:   {plan['preserved_amendment_groups_count']} 组 (双方均安全保留在现役目录)")
    print("=" * 60)

    if not args.execute:
        print("\n[提示] 当前为 DRY-RUN 预览模式。若需实际执行，请加上 --execute 参数。")
        print("\n治理动作样例预览 (前 8 组):")
        for prim in plan["plan_primaries"][:8]:
            sid = prim["std_id"]
            sec_items = [s for s in plan["plan_archive"] if s["std_id"] == sid]
            print(f"[{sid}]")
            print(f"  ★ 主版本保留 (页数: {prim['pages']} 页, 大小: {prim['size']/1024/1024:.2f} MB):")
            print(f"     原位置: {prim['source_rel']}")
            if prim["needs_rename"]:
                print(f"     重命名: -> {prim['target_rel']}")
            else:
                print(f"     名称已规范，保持原位")
            for sec in sec_items:
                print(f"  ▲ 副版本归档 (页数: {sec['pages']} 页, 大小: {sec['size']/1024/1024:.2f} MB):")
                print(f"     移送至: -> {sec['target_rel']}")
            print()
    else:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        audit_path = args.audit_log or os.path.join(str(ROOT), "output", f"align_disk_array_guobiao_stage2_audit_{now_str}.json")
        summary = execute_stage2(plan, audit_path)
        print("=" * 60)
        print("执行结果汇总:")
        print(f"副版本安全归档:   {summary['archive_success']} 份 (失败: {summary['archive_failed']})")
        print(f"主版本规范化改名: {summary['rename_success']} 份 (失败: {summary['rename_failed']})")
        print(f"耗时:             {summary['elapsed_seconds']} 秒")
        print(f"审计日志:         {audit_path}")
        print("=" * 60)


if __name__ == "__main__":
    main()
