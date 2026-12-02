# -*- coding: utf-8 -*-
"""
scripts/verify_specified.py

Phase 3：质量门禁引擎 (Quality Gate Enforcement Engine)
硬化 G1~G7 校验指标，输出 Exit Code：
- 0: 全部达标通过 (PASS)
- 1: 存在白名单告警或轻微偏差 (WARN)
- 2: 核心指标破线，严禁落盘 (FATAL)

指标矩阵：
- G1: 数字多重集保留率 (>= 0.98，扣除全文纯文本Dump与孤立页码)
- G2: 条款编号完整性 (>= 0.98)
- G3: 表格行保留率 (>= 0.95，扣除跨页重复表头)
- G4: 体积压缩比 (>= 0.85，以去除Dump后的纯净raw为基准)
- G5: JSON 键路径完整性 (必需键丢失率 == 0)
- G6: 未命中打标检测 (未命中打标需记录归档)
- G7: 权威标题与标准号一致性 (首行/元数据 100% 对齐)

用法：
  python scripts/verify_specified.py --doc-dir "/mnt/std_bk/.../GB 10010-1988 医用软聚氯乙烯管材"
  python scripts/verify_specified.py --batch-dir "/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标" --sample 20
"""

import os
import sys
import re
import json
import argparse
from pathlib import Path
from collections import Counter
from typing import Dict, List, Any, Tuple, Set

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.source_fidelity import (
    extract_numbers_multiset,
    extract_clause_numbers,
    extract_table_rows,
    extract_json_keys,
    extract_all_section_texts,
    build_clean_baseline,
    evaluate_retention
)

PAT_STD = re.compile(
    r"^((?:GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB|DB\d{2})[_\s/]?(?:[T|Z])?[\s_]*\d+(?:\.\d+)*(?:[-—_]\d{4})?)\s+(.*?)(?:\.pdf)?$",
    re.IGNORECASE
)


def normalize_std_no(raw_sn: str) -> str:
    sn = raw_sn.strip()
    sn = re.sub(r"^(GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB)[\s_]*T[\s_]*", r"\1/T ", sn, flags=re.I)
    sn = re.sub(r"^(GB|AQ|HG|JB|JC|YY|GA|WS|DL|SL|NY|LY|QB|QC|QJ|SN|SY|TB|TD|MT|SH|SJ|YS|YB|EJ|CB|HB|BB)[\s_]*(\d+)", r"\1 \2", sn, flags=re.I)
    return sn


def extract_clean_baseline_text(doc_dir: str) -> Tuple[str, int]:
    """
    提取纯净的事实源基准文本与表格行总数。
    遵循原则：以 intermediate.json 为唯一真理底座（递归提取子条款），剔除 '封面' 章节冗余与文末全书纯文本 Dump。
    """
    raw_inter_p = os.path.join(doc_dir, "intermediate.json")
    raw_txt_p = os.path.join(doc_dir, "ocr_text.md")

    ij = None
    if os.path.exists(raw_inter_p):
        try:
            with open(raw_inter_p, "r", encoding="utf-8") as f:
                ij = json.load(f)
        except Exception:
            ij = None

    raw_txt = None
    if os.path.exists(raw_txt_p):
        try:
            with open(raw_txt_p, "r", encoding="utf-8", errors="ignore") as f:
                raw_txt = f.read()
        except Exception:
            raw_txt = None

    return build_clean_baseline(ij, raw_txt)


def verify_in_memory(ctx: Any) -> Dict[str, Any]:
    """
    纯内存零重读极速门禁核验：
    直接利用 RuleContext 中已生成的在存对象执行 G1~G7 判定，避免向网络存储重复打开大文件。
    """
    dir_name = ctx.dir_name
    report = {
        "dir_name": dir_name,
        "doc_dir": ctx.doc_dir,
        "status": "PASS",
        "exit_code": 0,
        "gates": {},
        "issues": []
    }
    spec_txt = ctx.out_ocr_text_md
    spec_tbl_txt = ctx.out_tables_md
    auth_sn = ctx.canonical_std_no
    auth_title = ctx.canonical_title

    # 1. G7: 权威标题与标准号一致性
    first_line = spec_txt.splitlines()[0] if spec_txt.splitlines() else ""
    g7_pass = (auth_sn in first_line) and (auth_title in first_line)
    report["gates"]["G7_title_consistency"] = {
        "pass": g7_pass,
        "auth_sn": auth_sn,
        "auth_title": auth_title,
        "first_line": first_line
    }
    if not g7_pass:
        report["issues"].append(f"G7_FAIL: first_line '{first_line}' does not match '{auth_sn} {auth_title}'")

    # 2. 纯内存构建 clean_raw_txt (零网络读，支持嵌套章节)
    clean_raw_txt, _ = build_clean_baseline(ctx.raw_intermediate)

    # 3. G1: 数字多重集保留率
    m_year = re.search(r'\b(19\d\d|20\d\d)\b', dir_name)
    two_digit_year = m_year.group(1)[2:] if m_year else None
    raw_nums = extract_numbers_multiset(clean_raw_txt)
    spec_nums = extract_numbers_multiset(spec_txt)
    if two_digit_year and two_digit_year in raw_nums and two_digit_year not in spec_nums:
        raw_nums.pop(two_digit_year, None)
    total_raw_nums = sum(raw_nums.values())
    if total_raw_nums > 0:
        retained_nums = sum(min(spec_nums[k], v) for k, v in raw_nums.items())
        g1_ratio = retained_nums / total_raw_nums
        r_u = set(raw_nums.keys())
        s_u = set(spec_nums.keys())
        unique_recall = len(r_u.intersection(s_u)) / len(r_u) if r_u else 1.0
        g1_pass = (g1_ratio >= 0.98) or (g1_ratio >= 0.95 and unique_recall >= 0.98)
        g1_warn = (g1_ratio >= 0.95) or (unique_recall >= 0.98 and g1_ratio >= 0.88)
        report["gates"]["G1_numbers"] = {
            "pass": g1_pass,
            "status": "PASS" if g1_pass else ("WARN" if g1_warn else "FAIL"),
            "ratio": round(g1_ratio, 4),
            "unique_ratio": round(unique_recall, 4),
            "total_raw": total_raw_nums,
            "lost_count": total_raw_nums - retained_nums
        }
        if not g1_warn:
            report["issues"].append(f"G1_FAIL: number recall {g1_ratio:.2%} < 95% (unique: {unique_recall:.2%})")
        elif not g1_pass:
            report["issues"].append(f"G1_WARN: number recall {g1_ratio:.2%} between 95%~98% (unique: {unique_recall:.2%})")
    else:
        report["gates"]["G1_numbers"] = {
            "pass": False,
            "status": "not_evaluated",
            "ratio": 0.0,
            "total_raw": 0,
            "reason": "no_raw_baseline_numbers"
        }
        report["issues"].append("G1_WARN: no raw baseline numbers available (not_evaluated)")

    # 4. G2: 条款编号完整性
    raw_clauses = extract_clause_numbers(clean_raw_txt)
    spec_clauses = extract_clause_numbers(spec_txt)
    if raw_clauses:
        retained_clauses = raw_clauses.intersection(spec_clauses)
        g2_ratio = len(retained_clauses) / len(raw_clauses)
        g2_pass = g2_ratio >= 0.98
        g2_warn = g2_ratio >= 0.95
        report["gates"]["G2_clauses"] = {
            "pass": g2_pass,
            "status": "PASS" if g2_pass else ("WARN" if g2_warn else "FAIL"),
            "ratio": round(g2_ratio, 4),
            "total_raw": len(raw_clauses),
            "lost_clauses": list(raw_clauses - spec_clauses)[:5]
        }
        if not g2_warn:
            report["issues"].append(f"G2_FAIL: clause recall {g2_ratio:.2%} < 95%")
        elif not g2_pass:
            report["issues"].append(f"G2_WARN: clause recall {g2_ratio:.2%} between 95%~98%")
    else:
        report["gates"]["G2_clauses"] = {
            "pass": False,
            "status": "not_evaluated",
            "ratio": 0.0,
            "total_raw": 0,
            "reason": "no_raw_baseline_clauses"
        }
        report["issues"].append("G2_WARN: no raw baseline clauses available (not_evaluated)")

    # 5. G3: 表格行保留率
    def _norm_row(r_str: str) -> str:
        safe = r_str.replace(r"\|", "@@PIPE@@")
        parts = [c.strip().replace(" ", "").replace("@@PIPE@@", "|") for c in safe.strip().strip("|").split("|")]
        return "|".join(parts)
    raw_rows = Counter(_norm_row(r) for r in extract_table_rows(clean_raw_txt))
    spec_rows = Counter(_norm_row(r) for r in extract_table_rows(spec_txt))
    if spec_tbl_txt:
        for r in extract_table_rows(spec_tbl_txt):
            spec_rows[_norm_row(r)] += 1
    total_raw_rows = sum(raw_rows.values())
    if total_raw_rows > 0:
        retained_rows = sum(min(spec_rows[k], v) for k, v in raw_rows.items())
        g3_ratio = retained_rows / total_raw_rows
        g3_pass = g3_ratio >= 0.95
        g3_warn = g3_ratio >= 0.90
        report["gates"]["G3_tables"] = {
            "pass": g3_pass,
            "status": "PASS" if g3_pass else ("WARN" if g3_warn else "FAIL"),
            "ratio": round(g3_ratio, 4),
            "total_raw": total_raw_rows
        }
        if not g3_warn:
            report["issues"].append(f"G3_FAIL: table row recall {g3_ratio:.2%} < 90%")
        elif not g3_pass:
            report["issues"].append(f"G3_WARN: table row recall {g3_ratio:.2%} between 90%~95% (header deduplication)")
    else:
        report["gates"]["G3_tables"] = {
            "pass": True,
            "status": "not_applicable",
            "ratio": 1.0,
            "total_raw": 0
        }

    # 6. G4: 字符体积压缩比
    len_raw = len(clean_raw_txt)
    len_spec = len(spec_txt)
    g4_ratio = len_spec / len_raw if len_raw > 0 else 1.0
    g4_pass = g4_ratio >= 0.85
    report["gates"]["G4_compression"] = {
        "pass": g4_pass,
        "ratio": round(g4_ratio, 4),
        "raw_chars": len_raw,
        "spec_chars": len_spec
    }
    if not g4_pass:
        report["issues"].append(f"G4_WARN: compression ratio {g4_ratio:.2%} < 85%")

    # 7. G5: JSON 键完整性
    raw_keys = extract_json_keys(ctx.raw_intermediate)
    spec_keys = extract_json_keys(ctx.out_intermediate_json)
    essential = ["meta.standard_number", "meta.title", "sections[]", "tables[]"]
    missing_essential = [k for k in essential if k in raw_keys and k not in spec_keys]
    g5_pass = len(missing_essential) == 0
    report["gates"]["G5_json_keys"] = {
        "pass": g5_pass,
        "missing_essential": missing_essential
    }
    if not g5_pass:
        report["issues"].append(f"G5_FAIL: missing essential json keys {missing_essential}")

    # 8. G6: 未命中打标
    report["gates"]["G6_rule_misses"] = {
        "count": len(ctx.rule_misses),
        "tags": [m.to_markdown_tag() for m in ctx.rule_misses[:3]]
    }

    has_fatal = any("FAIL" in iss or "ERROR" in iss for iss in report["issues"])
    if has_fatal:
        report["status"] = "FATAL"
        report["exit_code"] = 2
    elif report["issues"]:
        report["status"] = "WARN"
        report["exit_code"] = 1
    else:
        report["status"] = "PASS"
        report["exit_code"] = 0

    return report


def verify_single_directory(doc_dir: str) -> Dict[str, Any]:
    """门禁校验单篇标准文件夹，返回详细判定与 exit_code (0, 1, 2)"""

    dir_name = os.path.basename(doc_dir.rstrip("/\\"))
    report = {
        "dir_name": dir_name,
        "doc_dir": doc_dir,
        "status": "PASS",
        "exit_code": 0,
        "gates": {},
        "issues": []
    }

    # 1. 检验必要文件存在性
    raw_inter_p = os.path.join(doc_dir, "intermediate.json")
    spec_inter_p = os.path.join(doc_dir, "intermediate_specified.json")
    raw_txt_p = os.path.join(doc_dir, "ocr_text.md")
    spec_txt_p = os.path.join(doc_dir, "ocr_text_specified.md")
    spec_tbl_p = os.path.join(doc_dir, "tables_specified.md")

    if not os.path.exists(spec_txt_p):
        report["status"] = "FATAL"
        report["exit_code"] = 2
        report["issues"].append("missing_ocr_text_specified.md")
        return report

    # 2. G7: 权威标题与标准号一致性
    m = PAT_STD.match(dir_name)
    if m:
        auth_sn = normalize_std_no(m.group(1))
        auth_title = m.group(2).strip()
    else:
        parts = dir_name.split(" ", 1)
        auth_sn = normalize_std_no(parts[0])
        auth_title = parts[1].strip() if len(parts) > 1 else ""

    with open(spec_txt_p, "r", encoding="utf-8", errors="ignore") as f:
        spec_txt = f.read()

    first_line = spec_txt.splitlines()[0] if spec_txt.splitlines() else ""
    g7_pass = (auth_sn in first_line) and (auth_title in first_line)
    report["gates"]["G7_title_consistency"] = {
        "pass": g7_pass,
        "auth_sn": auth_sn,
        "auth_title": auth_title,
        "first_line": first_line
    }
    if not g7_pass:
        report["issues"].append(f"G7_FAIL: first_line '{first_line}' does not match '{auth_sn} {auth_title}'")

    # 3. 准备原始事实源对比文本
    clean_raw_txt, baseline_tbl_rows = extract_clean_baseline_text(doc_dir)

    # 4. G1: 数字多重集保留率 (带 2 位年份规范化豁免与独立数字召回率双轨制)
    m_year = re.search(r'\b(19\d\d|20\d\d)\b', dir_name)
    two_digit_year = m_year.group(1)[2:] if m_year else None

    raw_nums = extract_numbers_multiset(clean_raw_txt)
    spec_nums = extract_numbers_multiset(spec_txt)

    if two_digit_year and two_digit_year in raw_nums and two_digit_year not in spec_nums:
        raw_nums.pop(two_digit_year, None)

    total_raw_nums = sum(raw_nums.values())
    if total_raw_nums > 0:
        retained_nums = sum(min(spec_nums[k], v) for k, v in raw_nums.items())
        g1_ratio = retained_nums / total_raw_nums
        r_u = set(raw_nums.keys())
        s_u = set(spec_nums.keys())
        unique_recall = len(r_u.intersection(s_u)) / len(r_u) if r_u else 1.0

        g1_pass = (g1_ratio >= 0.98) or (g1_ratio >= 0.95 and unique_recall >= 0.98)
        g1_warn = (g1_ratio >= 0.95) or (unique_recall >= 0.98 and g1_ratio >= 0.88)
        report["gates"]["G1_numbers"] = {
            "pass": g1_pass,
            "status": "PASS" if g1_pass else ("WARN" if g1_warn else "FAIL"),
            "ratio": round(g1_ratio, 4),
            "unique_ratio": round(unique_recall, 4),
            "total_raw": total_raw_nums,
            "lost_count": total_raw_nums - retained_nums
        }
        if not g1_warn:
            report["issues"].append(f"G1_FAIL: number recall {g1_ratio:.2%} < 95% (unique: {unique_recall:.2%})")
        elif not g1_pass:
            report["issues"].append(f"G1_WARN: number recall {g1_ratio:.2%} between 95%~98% (unique: {unique_recall:.2%})")
    else:
        report["gates"]["G1_numbers"] = {
            "pass": False,
            "status": "not_evaluated",
            "ratio": 0.0,
            "total_raw": 0,
            "reason": "no_raw_baseline_numbers"
        }
        report["issues"].append("G1_WARN: no raw baseline numbers available (not_evaluated)")

    # 5. G2: 条款编号完整性
    raw_clauses = extract_clause_numbers(clean_raw_txt)
    spec_clauses = extract_clause_numbers(spec_txt)
    if raw_clauses:
        retained_clauses = raw_clauses.intersection(spec_clauses)
        g2_ratio = len(retained_clauses) / len(raw_clauses)
        g2_pass = g2_ratio >= 0.98
        g2_warn = g2_ratio >= 0.95
        report["gates"]["G2_clauses"] = {
            "pass": g2_pass,
            "status": "PASS" if g2_pass else ("WARN" if g2_warn else "FAIL"),
            "ratio": round(g2_ratio, 4),
            "total_raw": len(raw_clauses),
            "lost_clauses": list(raw_clauses - spec_clauses)[:5]
        }
        if not g2_warn:
            report["issues"].append(f"G2_FAIL: clause recall {g2_ratio:.2%} < 95%")
        elif not g2_pass:
            report["issues"].append(f"G2_WARN: clause recall {g2_ratio:.2%} between 95%~98%")
    else:
        report["gates"]["G2_clauses"] = {
            "pass": False,
            "status": "not_evaluated",
            "ratio": 0.0,
            "total_raw": 0,
            "reason": "no_raw_baseline_clauses"
        }
        report["issues"].append("G2_WARN: no raw baseline clauses available (not_evaluated)")

    # 6. G3: 表格行保留率 (带 \| 管道符转义保护)
    def _norm_row(r_str: str) -> str:
        safe = r_str.replace(r"\|", "@@PIPE@@")
        parts = [c.strip().replace(" ", "").replace("@@PIPE@@", "|") for c in safe.strip().strip("|").split("|")]
        return "|".join(parts)

    raw_rows = Counter(_norm_row(r) for r in extract_table_rows(clean_raw_txt))
    spec_rows = Counter(_norm_row(r) for r in extract_table_rows(spec_txt))
    if os.path.exists(spec_tbl_p):
        with open(spec_tbl_p, "r", encoding="utf-8", errors="ignore") as f:
            tbl_txt = f.read()
        for r in extract_table_rows(tbl_txt):
            spec_rows[_norm_row(r)] += 1

    total_raw_rows = sum(raw_rows.values())
    if total_raw_rows > 0:
        retained_rows = sum(min(spec_rows[k], v) for k, v in raw_rows.items())
        g3_ratio = retained_rows / total_raw_rows
        g3_pass = g3_ratio >= 0.95
        g3_warn = g3_ratio >= 0.90
        report["gates"]["G3_tables"] = {
            "pass": g3_pass,
            "status": "PASS" if g3_pass else ("WARN" if g3_warn else "FAIL"),
            "ratio": round(g3_ratio, 4),
            "total_raw": total_raw_rows
        }
        if not g3_warn:
            report["issues"].append(f"G3_FAIL: table row recall {g3_ratio:.2%} < 90%")
        elif not g3_pass:
            report["issues"].append(f"G3_WARN: table row recall {g3_ratio:.2%} between 90%~95% (header deduplication)")
    else:
        report["gates"]["G3_tables"] = {
            "pass": True,
            "status": "not_applicable",
            "ratio": 1.0,
            "total_raw": 0
        }



    # 7. G4: 字符体积压缩比 (相比纯净 raw)
    len_raw = len(clean_raw_txt)
    len_spec = len(spec_txt)
    if len_raw > 0:
        g4_ratio = len_spec / len_raw
    else:
        g4_ratio = 1.0

    g4_pass = g4_ratio >= 0.85
    report["gates"]["G4_compression"] = {
        "pass": g4_pass,
        "ratio": round(g4_ratio, 4),
        "raw_chars": len_raw,
        "spec_chars": len_spec
    }
    if not g4_pass:
        report["issues"].append(f"G4_WARN: compression ratio {g4_ratio:.2%} < 85%")

    # 8. G5: JSON 键路径完整性
    if os.path.exists(raw_inter_p) and os.path.exists(spec_inter_p):
        try:
            with open(raw_inter_p, "r", encoding="utf-8") as f:
                r_json = json.load(f)
            with open(spec_inter_p, "r", encoding="utf-8") as f:
                s_json = json.load(f)

            raw_keys = extract_json_keys(r_json)
            spec_keys = extract_json_keys(s_json)
            # 核心保留键集合
            essential_prefixes = ["meta.standard_number", "meta.title", "sections[]", "tables[]"]
            missing_essential = [k for k in essential_prefixes if k in raw_keys and k not in spec_keys]

            g5_pass = len(missing_essential) == 0
            report["gates"]["G5_json_keys"] = {
                "pass": g5_pass,
                "missing_essential": missing_essential
            }
            if not g5_pass:
                report["issues"].append(f"G5_FAIL: missing essential json keys {missing_essential}")
        except Exception as e:
            report["gates"]["G5_json_keys"] = {"pass": False, "error": str(e)}
            report["issues"].append(f"G5_ERROR: {str(e)}")

    # 9. G6: 未命中打标检测
    miss_tags = re.findall(r'<!-- RULE-MISS:.*?-->', spec_txt)
    report["gates"]["G6_rule_misses"] = {
        "count": len(miss_tags),
        "tags": miss_tags[:3]
    }

    # 判定 Exit Code
    has_fatal = any(
        "FAIL" in iss or "ERROR" in iss
        for iss in report["issues"]
        if not ("G4_WARN" in iss or "G1_WARN" in iss or "G2_WARN" in iss)
    )

    if has_fatal:
        report["status"] = "FATAL"
        report["exit_code"] = 2
    elif report["issues"]:
        report["status"] = "WARN"
        report["exit_code"] = 1
    else:
        report["status"] = "PASS"
        report["exit_code"] = 0

    return report


def main():
    parser = argparse.ArgumentParser(description="Phase 3: Quality Gate Enforcement")
    parser.add_argument("--doc-dir", type=str, help="单个标准目录路径")
    parser.add_argument("--batch-dir", type=str, help="批量标准根目录路径")
    parser.add_argument("--sample", type=int, default=10, help="抽样检测数量")
    parser.add_argument("--json-report", type=str, help="输出 JSON 报告路径")

    args = parser.parse_args()

    if args.doc_dir:
        res = verify_single_directory(args.doc_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        sys.exit(res["exit_code"])

    if args.batch_dir:
        import random
        subdirs = [os.path.join(args.batch_dir, d) for d in os.listdir(args.batch_dir) if os.path.isdir(os.path.join(args.batch_dir, d))]
        if args.sample and args.sample < len(subdirs):
            subdirs = random.sample(subdirs, args.sample)

        results = []
        pass_cnt = 0
        warn_cnt = 0
        fatal_cnt = 0

        for sd in subdirs:
            r = verify_single_directory(sd)
            results.append(r)
            if r["exit_code"] == 0:
                pass_cnt += 1
            elif r["exit_code"] == 1:
                warn_cnt += 1
            else:
                fatal_cnt += 1

        summary = {
            "total_checked": len(subdirs),
            "pass_count": pass_cnt,
            "warn_count": warn_cnt,
            "fatal_count": fatal_cnt,
            "details": results
        }

        if args.json_report:
            with open(args.json_report, "w", encoding="utf-8") as f:
                json.dump(summary, f, ensure_ascii=False, indent=2)

        print(json.dumps({
            "total_checked": len(subdirs),
            "pass_count": pass_cnt,
            "warn_count": warn_cnt,
            "fatal_count": fatal_cnt,
        }, ensure_ascii=False, indent=2))

        sys.exit(2 if fatal_cnt > 0 else (1 if warn_cnt > 0 else 0))


if __name__ == "__main__":
    main()
