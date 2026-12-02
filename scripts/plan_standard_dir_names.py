#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/plan_standard_dir_names.py

标准结果目录命名规范化只读规划脚本（第 9 节 CR-09 落地）。
功能：
1. 扫描指定分卷或目录下的各标准产物文件夹；
2. 基于 corelib.standard_naming 执行身份解析与命名规范映射；
3. 检测 Windows 大小写折叠碰撞、重复同名冲突与缺失字段；
4. 输出包含旧名、新名、动作、冲突原因的 JSON 计划与 Markdown 报告。
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import List, Dict, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_naming import plan_directory_rename, StandardIdentity


def scan_and_plan(target_dirs: List[Path]) -> Dict[str, Any]:
    records = []

    for parent in target_dirs:
        if not parent.is_dir():
            continue
        try:
            # 使用 os.scandir 避免反复 stat 网络盘
            entries = [e for e in os.scandir(parent) if e.is_dir() and not e.name.startswith(".")]
            sub_names = sorted([e.name for e in entries])
        except Exception as e:
            print(f"[!] 读取目录失败: {parent}: {e}")
            continue

        parent_target_map: Dict[str, List[str]] = {}
        parent_folded_map: Dict[str, List[str]] = {}
        parent_records = []

        for old_name in sub_names:
            dir_full_path = parent / old_name
            ident, needs_rename, reason = plan_directory_rename(old_name, dir_path=dir_full_path)

            # 检查同目录下的命名碰撞
            target_name = ident.folder_name
            target_lower = target_name.lower()

            parent_target_map.setdefault(target_name, []).append(old_name)
            parent_folded_map.setdefault(target_lower, []).append(old_name)

            conflicts = list(ident.conflicts)
            if not ident.year:
                conflicts.append("missing_year")
            if not ident.title_zh:
                conflicts.append("missing_title")

            parent_records.append({
                "source_parent": str(parent),
                "old_name": old_name,
                "new_name": target_name,
                "needs_rename": needs_rename,
                "reason": reason,
                "std_id": ident.std_id,
                "std_no": ident.std_no,
                "title_zh": ident.title_zh,
                "conflicts": conflicts,
                "is_qibiao": ident.is_qibiao,
                "connector_path": ident.connector_relative_path,
            })

        # 针对当前 parent 检测同卷内部碰撞
        for r in parent_records:
            t_name = r["new_name"]
            t_lower = t_name.lower()
            if len(parent_target_map.get(t_name, [])) > 1:
                r["conflicts"].append("exact_target_collision")
            elif len(parent_folded_map.get(t_lower, [])) > 1:
                r["conflicts"].append("windows_case_folding_collision")

        records.extend(parent_records)

    rename_count = sum(1 for r in records if r["needs_rename"])
    conflict_count = sum(1 for r in records if r["conflicts"])

    summary = {
        "total_scanned": len(records),
        "needs_rename_count": rename_count,
        "already_standard_count": len(records) - rename_count,
        "conflict_count": conflict_count,
        "items": records,
    }
    return summary


def main():
    parser = argparse.ArgumentParser(description="标准结果目录规范化只读规划工具（第 9 节）")
    parser.add_argument("targets", nargs="+", help="待扫描的父目录（如某 part 路径）")
    parser.add_argument("--output-json", default="naming_plan.json", help="输出规划 JSON 路径")
    parser.add_argument("--output-md", default="naming_plan.md", help="输出 Markdown 报告路径")
    parser.add_argument("--limit", type=int, default=0, help="限制处理条数（0为不限制）")
    args = parser.parse_args()

    target_paths = [Path(t) for t in args.targets]
    print(f"[*] 正在扫描目标目录并制定命名规划...")
    plan = scan_and_plan(target_paths)

    if args.limit > 0:
        plan["items"] = plan["items"][: args.limit]

    with open(args.output_json, "w", encoding="utf-8") as fp:
        json.dump(plan, fp, ensure_ascii=False, indent=2)
    print(f"[✓] 规划清单写入: {args.output_json}")

    # 生成 Markdown 报告
    md_lines = [
        "# 标准结果目录命名规范化分析报告",
        "",
        f"- **扫描总目录数**: {plan['total_scanned']}",
        f"- **需要规范化改名数**: {plan['needs_rename_count']}",
        f"- **已符合规范数**: {plan['already_standard_count']}",
        f"- **存在冲突/待核查数**: {plan['conflict_count']}",
        "",
        "## 抽样前 50 例改名对照",
        "",
        "| 原目录名 | 规划新目录名 | 是否需改名 | 动作说明 | 冲突说明 |",
        "|---|---|---|---|---|",
    ]

    for it in plan["items"][:50]:
        c_str = ",".join(it["conflicts"]) if it["conflicts"] else "无"
        md_lines.append(
            f"| `{it['old_name']}` | `{it['new_name']}` | {'是' if it['needs_rename'] else '否'} | {it['reason']} | {c_str} |"
        )

    with open(args.output_md, "w", encoding="utf-8") as fp:
        fp.write("\n".join(md_lines) + "\n")
    print(f"[✓] Markdown 报告写入: {args.output_md}")


if __name__ == "__main__":
    main()
