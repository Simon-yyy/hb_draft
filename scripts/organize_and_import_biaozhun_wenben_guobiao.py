#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/organize_and_import_biaozhun_wenben_guobiao.py

标准文本/国家标准 分类治理与增量入库工具：
源目录：/mnt/std_bk/标准原始文件/标准文本/国家标准 (对应 Windows F:\标准原始文件\标准文本\国家标准)
目标库：/mnt/std_bk/标准原始文件/国标 (对应 Windows F:\标准原始文件\国标)

执行规则：
1. 增量全新标准 (8,113 份)：补齐规范中文题名，规范重命名为 <STD_ID> <规范题名>.pdf，移入目标库对应年份；
2. 目标库已有重复件 (4,215 份)：严格保留原始现状，在源目录完全不处理、不移动；
3. 暂缺题名孤本 (1,569 份)：按年份建立子目录，暂留在源目录下：待补齐题名/<年份>/；
4. 特殊修改单与杂项 (16 份)：按年份建立子目录，暂留在源目录下：待核查_修改单与特殊格式/<年份>/；
5. 全程带详细审计快照 JSON，支持 --rollback 一键无损恢复。
"""

import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_naming import parse_standard_identity

SOURCE_DIR = "/mnt/std_bk/标准原始文件/标准文本/国家标准"
TARGET_GB_DIR = "/mnt/std_bk/标准原始文件/国标"
BIG_LIB_DIR = "/mnt/std_bk/磁盘阵列/标准文件_已规范名称/国标"


def build_title_database() -> tuple[Dict[str, str], Dict[tuple, List[Dict[str, Any]]]]:
    """从 7.3 万大底座库与成品库构建权威题名主键索引。"""
    title_by_std_id = {}
    title_by_num_year = defaultdict(list)

    for root_lib in [BIG_LIB_DIR, TARGET_GB_DIR]:
        if not os.path.exists(root_lib):
            continue
        for y in os.listdir(root_lib):
            yp = os.path.join(root_lib, y)
            if os.path.isdir(yp) and y != "_duplicate_archive":
                for f in os.listdir(yp):
                    if f.lower().endswith(".pdf"):
                        ident = parse_standard_identity(f)
                        if ident.std_id and ident.folder_title:
                            title_by_std_id[ident.std_id] = ident.folder_title
                            title_by_num_year[(ident.number, ident.year)].append({
                                "std_id": ident.std_id,
                                "title": ident.folder_title,
                            })
    return title_by_std_id, title_by_num_year


def plan_all(source_dir: str, target_gb_dir: str) -> Dict[str, Any]:
    print("[*] 正在构建标准知识库索引与目标库现存索引...")
    title_by_std_id, title_by_num_year = build_title_database()

    existing_target_std_ids = set()
    existing_target_files = set()
    if os.path.exists(target_gb_dir):
        for y in os.listdir(target_gb_dir):
            yp = os.path.join(target_gb_dir, y)
            if os.path.isdir(yp):
                for f in os.listdir(yp):
                    if f.lower().endswith(".pdf"):
                        existing_target_files.add(f)
                        ident = parse_standard_identity(f)
                        if ident.std_id:
                            existing_target_std_ids.add(ident.std_id)

    files = [f for f in sorted(os.listdir(source_dir)) if f.lower().endswith(".pdf")]

    plan_import = []
    plan_stay_duplicates = []
    plan_missing_title = []
    plan_cat3 = []

    for f in files:
        full_src = os.path.join(source_dir, f)

        # 检查分类 3：修改单/勘误单/特殊格式
        m3_amd = re.search(r'\b(AMD|XG|COR)\b', f, re.I)
        m3_num = re.match(r'^\d{4,6}\.pdf$', f, re.I)
        if m3_amd or m3_num:
            # 提取年份
            myr = re.search(r'\b(19\d\d|20\d\d)\b', f)
            yr = myr.group(1) if myr else "UNKNOWN"
            target_rel = os.path.join("待核查_修改单与特殊格式", yr, f)
            plan_cat3.append({
                "source_full": full_src,
                "source_rel": f,
                "target_full": os.path.join(source_dir, target_rel),
                "target_rel": target_rel,
                "year": yr,
                "action": "isolate_cat3",
            })
            continue

        # 检查分类 2：下载编码格式 (10030-2006-gb-e-...)
        m2 = re.match(r'^(\d+(?:_\d+)?)-(\d{4})-gb-[a-z]-', f, re.I)
        if m2:
            num = m2.group(1).replace("_", ".")
            yr = m2.group(2)
            resolved_sid = None
            title = None
            if (num, yr) in title_by_num_year:
                entries = title_by_num_year[(num, yr)]
                resolved_sid = entries[0]["std_id"]
                title = entries[0]["title"]

            if resolved_sid and resolved_sid in existing_target_std_ids:
                plan_stay_duplicates.append({"file": f, "std_id": resolved_sid, "year": yr})
            elif resolved_sid and title:
                target_filename = f"{resolved_sid} {title}.pdf"
                target_full = os.path.join(target_gb_dir, yr, target_filename)
                target_rel = os.path.join(yr, target_filename)
                plan_import.append({
                    "source_full": full_src,
                    "source_rel": f,
                    "target_full": target_full,
                    "target_rel": target_rel,
                    "category": "cat2",
                    "year": yr,
                    "target_filename": target_filename,
                    "action": "import_to_target",
                })
            else:
                target_rel = os.path.join("待补齐题名", yr, f)
                plan_missing_title.append({
                    "source_full": full_src,
                    "source_rel": f,
                    "target_full": os.path.join(source_dir, target_rel),
                    "target_rel": target_rel,
                    "year": yr,
                    "action": "isolate_missing_title",
                })
            continue

        # 检查分类 1：纯标准号格式 (GB 10035-2006.pdf, GB/T ..., GBT ...)
        m1 = re.match(r'^(GB[/_\-! ]?T?)[ _/]?(\d+(?:\.\d+)?)[ -](\d{4})\b', f, re.I)
        prefix_raw, num, yr = "", "", ""
        if m1:
            prefix_raw, num, yr = m1.group(1), m1.group(2), m1.group(3)
        else:
            ident = parse_standard_identity(f)
            if ident.std_id and ident.number and ident.year:
                prefix_raw, num, yr = ident.prefix, ident.number, ident.year

        if num and yr:
            is_t = ("T" in prefix_raw.upper())
            cand_sid = f"GB_T_{num}-{yr}" if is_t else f"GB_{num}-{yr}"
            title = title_by_std_id.get(cand_sid)
            resolved_sid = cand_sid

            if not title and (num, yr) in title_by_num_year:
                entries = title_by_num_year[(num, yr)]
                title = entries[0]["title"]
                resolved_sid = entries[0]["std_id"]

            if resolved_sid in existing_target_std_ids:
                plan_stay_duplicates.append({"file": f, "std_id": resolved_sid, "year": yr})
            elif title:
                target_filename = f"{resolved_sid} {title}.pdf"
                target_full = os.path.join(target_gb_dir, yr, target_filename)
                target_rel = os.path.join(yr, target_filename)
                plan_import.append({
                    "source_full": full_src,
                    "source_rel": f,
                    "target_full": target_full,
                    "target_rel": target_rel,
                    "category": "cat1",
                    "year": yr,
                    "target_filename": target_filename,
                    "action": "import_to_target",
                })
            else:
                target_rel = os.path.join("待补齐题名", yr, f)
                plan_missing_title.append({
                    "source_full": full_src,
                    "source_rel": f,
                    "target_full": os.path.join(source_dir, target_rel),
                    "target_rel": target_rel,
                    "year": yr,
                    "action": "isolate_missing_title",
                })
        else:
            # 任何无法识别标准号的归入 Cat3
            target_rel = os.path.join("待核查_修改单与特殊格式", "UNKNOWN", f)
            plan_cat3.append({
                "source_full": full_src,
                "source_rel": f,
                "target_full": os.path.join(source_dir, target_rel),
                "target_rel": target_rel,
                "year": "UNKNOWN",
                "action": "isolate_cat3",
            })

    return {
        "source_dir": source_dir,
        "target_gb_dir": target_gb_dir,
        "total_source_files": len(files),
        "plan_import": plan_import,
        "plan_stay_duplicates": plan_stay_duplicates,
        "plan_missing_title": plan_missing_title,
        "plan_cat3": plan_cat3,
    }


def execute_plan(plan: Dict[str, Any], audit_log_path: str) -> Dict[str, Any]:
    print("=" * 60)
    print("[*] 开始执行标准文本/国家标准 分类治理与增量入库...")
    print(f"  - 增量入库文件数:   {len(plan['plan_import'])} 份")
    print(f"  - 暂留缺题名文件数: {len(plan['plan_missing_title'])} 份")
    print(f"  - 隔离特殊修改单数: {len(plan['plan_cat3'])} 份")
    print(f"  - 保持原状重复件数: {len(plan['plan_stay_duplicates'])} 份 (不移动)")
    print("=" * 60)

    start_time = time.time()
    records = []
    errors = []
    success_count = 0
    fail_count = 0

    # 1. 隔离特殊修改单与杂项 (16 份)
    print("\n[1/3] 正在归置特殊修改单与特殊格式文件至 待核查_修改单与特殊格式/ ...")
    for it in plan["plan_cat3"]:
        src = it["source_full"]
        dst = it["target_full"]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.replace(src, dst)
            success_count += 1
            records.append({"step": "cat3", "old": src, "new": dst, "status": "success"})
        except Exception as e:
            fail_count += 1
            errors.append({"item": it["source_rel"], "error": str(e)})
            records.append({"step": "cat3", "old": src, "new": dst, "status": "failed", "error": str(e)})

    # 2. 归置暂缺题名孤本 (1,569 份)
    print("[2/3] 正在按年份归置暂缺题名文件至 待补齐题名/<年份>/ ...")
    for idx, it in enumerate(plan["plan_missing_title"], 1):
        src = it["source_full"]
        dst = it["target_full"]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.replace(src, dst)
            success_count += 1
            records.append({"step": "missing_title", "old": src, "new": dst, "status": "success"})
            if idx % 500 == 0 or idx == len(plan["plan_missing_title"]):
                print(f"    进度: {idx}/{len(plan['plan_missing_title'])}", flush=True)
        except Exception as e:
            fail_count += 1
            errors.append({"item": it["source_rel"], "error": str(e)})
            records.append({"step": "missing_title", "old": src, "new": dst, "status": "failed", "error": str(e)})

    # 3. 增量规范化移入目标库 (8,113 份)
    print("[3/3] 正在将增量全新标准规范化重命名并移动入库至 F:\\标准原始文件\\国标\\<年份>\\ ...")
    for idx, it in enumerate(plan["plan_import"], 1):
        src = it["source_full"]
        dst = it["target_full"]
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            if os.path.exists(dst):
                raise FileExistsError(f"目标文件意外已存在: {dst}")
            os.replace(src, dst)
            success_count += 1
            records.append({"step": "import", "old": src, "new": dst, "status": "success"})
            if idx % 1000 == 0 or idx == len(plan["plan_import"]):
                print(f"    入库进度: {idx}/{len(plan['plan_import'])} ({idx*100.0/len(plan['plan_import']):.1f}%)", flush=True)
        except Exception as e:
            fail_count += 1
            errors.append({"item": it["source_rel"], "error": str(e)})
            records.append({"step": "import", "old": src, "new": dst, "status": "failed", "error": str(e)})

    elapsed = round(time.time() - start_time, 2)
    summary = {
        "executed_at": datetime.now().isoformat(),
        "elapsed_seconds": elapsed,
        "import_count": len(plan["plan_import"]),
        "missing_title_count": len(plan["plan_missing_title"]),
        "cat3_count": len(plan["plan_cat3"]),
        "stay_duplicates_count": len(plan["plan_stay_duplicates"]),
        "success_count": success_count,
        "fail_count": fail_count,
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


def rollback_plan(audit_log_path: str) -> None:
    if not os.path.isfile(audit_log_path):
        raise FileNotFoundError(f"未找到审计日志: {audit_log_path}")

    with open(audit_log_path, "r", encoding="utf-8") as f:
        audit = json.load(f)

    records = audit.get("records", [])
    print(f"[*] 开始执行一键反向回滚，审计文件: {audit_log_path}")
    print(f"[*] 待回滚记录数: {len(records)}")

    success = 0
    fail = 0
    for r in reversed(records):
        if r.get("status") != "success":
            continue
        old_p = r["old"]
        new_p = r["new"]
        if os.path.exists(new_p):
            try:
                os.makedirs(os.path.dirname(old_p), exist_ok=True)
                os.replace(new_p, old_p)
                success += 1
            except Exception as e:
                fail += 1
                print(f"[!] 回滚失败: {new_p} -> {old_p}: {e}", file=sys.stderr)
        else:
            print(f"[!] 找不到文件，跳过: {new_p}", file=sys.stderr)

    print(f"[*] 回滚完成: 成功 {success} / 失败 {fail}")


def main():
    parser = argparse.ArgumentParser(description="标准文本/国家标准 分类治理与增量入库")
    parser.add_argument("--source", default=SOURCE_DIR, help="源目录")
    parser.add_argument("--target", default=TARGET_GB_DIR, help="目标成品国标库")
    parser.add_argument("--execute", action="store_true", help="执行实际文件系统变更（默认 dry-run 预览）")
    parser.add_argument("--rollback", default="", help="传入审计日志进行回滚")
    parser.add_argument("--audit-log", default="", help="指定审计快照输出路径")
    args = parser.parse_args()

    if args.rollback:
        rollback_plan(args.rollback)
        return

    plan = plan_all(args.source, args.target)
    print("=" * 60)
    print("分类治理与增量入库规划报告")
    print("=" * 60)
    print(f"源目录:               {plan['source_dir']}")
    print(f"目标库:               {plan['target_gb_dir']}")
    print(f"待处理 PDF 文件总数:  {plan['total_source_files']} 份")
    print(f"  1. 增量全新标准入库: {len(plan['plan_import'])} 份 (补齐题名并移动)")
    print(f"  2. 暂缺题名文件暂留: {len(plan['plan_missing_title'])} 份 (源目录按年份归类)")
    print(f"  3. 特殊修改单隔离:   {len(plan['plan_cat3'])} 份 (源目录单独文件夹隔离)")
    print(f"  4. 目标库已有重复件: {len(plan['plan_stay_duplicates'])} 份 (保持原状不动作)")
    print("=" * 60)

    if not args.execute:
        print("\n[提示] 当前为 DRY-RUN 预览模式。若需实际执行，请加上 --execute 参数。")
    else:
        now_str = datetime.now().strftime("%Y%m%d_%H%M%S")
        audit_path = args.audit_log or os.path.join(str(ROOT), "output", f"import_biaozhun_wenben_guobiao_audit_{now_str}.json")
        summary = execute_plan(plan, audit_path)
        print("=" * 60)
        print("执行结果汇总:")
        print(f"成功操作文件数: {summary['success_count']} 份")
        print(f"失败数:         {summary['fail_count']} 份")
        print(f"耗时:           {summary['elapsed_seconds']} 秒")
        print(f"审计日志:       {audit_path}")
        print("=" * 60)


if __name__ == "__main__":
    main()

