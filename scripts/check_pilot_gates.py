# -*- coding: utf-8 -*-
"""
scripts/check_pilot_gates.py

检查 output/staging_pilot 下所有目录的质量门禁 (Gate 1 / Gate 2 / Gate 3) 和体检指标。
"""
import os
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.run_parse_quality_regression import inspect, evaluate_fidelity_gates


def main():
    pilot_root = ROOT / "output" / "staging_pilot"
    subdirs = sorted([d for d in pilot_root.iterdir() if d.is_dir()])
    print(f"\n{'='*75}")
    print(f"小批量试点质量门禁审查报告 (目录: {pilot_root})")
    print(f"{'='*75}\n")

    all_passed = True
    reports = []

    for d in subdirs:
        inter_file = d / "intermediate.json"
        if not inter_file.exists():
            continue

        r = inspect(str(d))
        gates = evaluate_fidelity_gates(str(d))
        r["gates"] = gates
        reports.append((d.name, r, gates))

    # 打印每个标准的详细门禁
    for name, r, gates in reports:
        g1 = gates["gate1_integrity"]
        g2 = gates["gate2_retention"]
        g3 = gates["gate3_pdf_verification"]

        g1_ok = g1["status"] == "PASS"
        g2_ok = g2["status"] == "PASS"

        if not (g1_ok and g2_ok):
            all_passed = False

        print(f"▶ 标准: {name}")
        print(f"   路径: {r['out_dir']}")
        print(f"   页数: {r['page_count']} | 表格数: {r['table_count']} (pass: {r['tables_pass']}, warn: {r['tables_warn']}, fail: {r['tables_fail']})")
        print(f"   串行检出: {len(r['row_shift_tables'])} | 低质量表: {len(r['low_quality_tables'])}")
        print(f"   Gate 1 (文件与模式完整性): {g1['status']} {'✓' if g1_ok else '✗'}")
        if not g1_ok:
            print(f"      错误: {g1.get('errors')}")

        print(f"   Gate 2 (内容与表格保留率): {g2['status']} {'✓' if g2_ok else '✗'}")
        if g2.get("metrics"):
            m = g2["metrics"]
            print(f"      字符保留率: {m.get('char_retention_rate', 0)*100:.2f}% | "
                  f"数字集合命中率: {m.get('number_retention_rate', 0)*100:.2f}% | "
                  f"表格行覆盖率: {m.get('table_row_retention_rate', 0)*100:.2f}% | "
                  f"条款号覆盖率: {m.get('clause_retention_rate', 0)*100:.2f}%")
        if not g2_ok and g2.get("errors"):
            print(f"      Gate 2 失败原因: {g2['errors']}")

        print(f"   Gate 3 (PDF真值对比核验): {g3['status']} (理由: {g3.get('reason')})")
        print("-" * 75)

    print("\n" + "#" * 75)
    print(f"{'标准名称':<36} {'页数':<6} {'表格':<6} {'Gate 1':<10} {'Gate 2':<10} {'Gate 3'}")
    print("#" * 75)
    for name, r, gates in reports:
        g1_s = gates["gate1_integrity"]["status"]
        g2_s = gates["gate2_retention"]["status"]
        g3_s = gates["gate3_pdf_verification"]["status"]
        print(f"{name[:34]:<36} {r['page_count']:<6} {r['table_count']:<6} {g1_s:<10} {g2_s:<10} {g3_s}")
    print("#" * 75)

    if all_passed:
        print("\n[SUCCESS] 所有小批量试点标准全部通过 Gate 1 与 Gate 2 生产门禁！\n")
    else:
        print("\n[WARNING] 部分标准未通过门禁，请检查上方日志！\n")


if __name__ == "__main__":
    main()
