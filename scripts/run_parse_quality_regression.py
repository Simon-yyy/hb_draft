# -*- coding: utf-8 -*-
"""
解析质量回归脚本（M6）。

批量对一份或多份 PDF 运行 parse_standard（全量 OCR），逐份检查：
  - intermediate.json 是否含新字段（schema_version/parse_profile/pages/tables[].quality/structure）
  - 文档类型识别
  - 表格质量分布（pass/warn/fail/needs_review）
  - 表3 类串行（possible_row_shift）是否被检出/消除
  - 是否触发高DPI/预处理回退/视觉兜底/人工复核

用法：
  python -m scripts.run_parse_quality_regression .archive/ocr_baseline/source
  python scripts/run_parse_quality_regression.py "xxx.pdf"                 # 单份
  python -m scripts.run_parse_quality_regression .archive/ocr_baseline/source --inspect
"""
import argparse
import glob
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.quality_cases import CASES  # noqa: E402  (fixture registry for case-aware assertions)
from scripts.run_ocr_baseline import evaluate_case, write_artifacts  # noqa: E402  (refresh OCR baseline artifacts)


def find_pdfs(target):
    if os.path.isfile(target) and target.lower().endswith(".pdf"):
        return [target]
    if os.path.isdir(target):
        return sorted(glob.glob(os.path.join(target, "*.pdf")))
    return []


def _case_for_pdf(pdf_path):
    """通过 PDF 文件名（basename）在 fixture registry 中查找对应 case。"""
    pdf_name = os.path.basename(pdf_path)
    for case in CASES.values():
        if os.path.basename(case["source_pdf"]) == pdf_name:
            return case
    return None


def _resolve_out_dir(out_root, name, pdf_path=None):
    """定位某 PDF 的输出目录。

    优先级：
      1. 若 pdf_path 有对应 fixture case，使用 case 中配置的 out_dir（精确）。
         —— 关键修复：GBT 等 PDF 文件名含空格/CJK/特殊字符，PDF stem 与配置的
         doc_id（如 验证_GBT20994）无关，旧逻辑按 stem 匹配必然失败。
      2. out_root 下的精确 name 目录。
      3. 去掉 -unlocked / _unlocked 后缀，模糊匹配（兼容 验证_xxx 前缀等）。
    """
    case = _case_for_pdf(pdf_path) if pdf_path else None
    if case:
        configured = os.path.join(str(ROOT), case["out_dir"])
        if os.path.isdir(configured):
            return configured
    direct = os.path.join(out_root, name)
    if os.path.isdir(direct):
        return direct
    # 去掉常见后缀（-unlocked 等）再做匹配
    stem = name
    for suf in ("-unlocked", "_unlocked"):
        if stem.endswith(suf):
            stem = stem[: -len(suf)]
    # 模糊匹配：目录名以 name 或 stem 结尾（如 验证_丝绸围巾 匹配 丝绸围巾）
    if os.path.isdir(out_root):
        for d in os.listdir(out_root):
            full = os.path.join(out_root, d)
            if os.path.isdir(full) and (d == name or d.endswith(name)
                                        or d.endswith(stem) or d == stem):
                return full
    return direct   # 返回默认（即使不存在，inspect 会报无产物）


def run_parse(pdf, doc_id, out_dir):
    """全量 OCR 跑 parse_standard。"""
    cmd = [sys.executable, str(ROOT / "skills" / "parse_standard" / "parse.py"),
           pdf, "--doc-id", doc_id, "--out", out_dir, "--engine", "paddle"]
    print(f"\n$ {' '.join(cmd)}", flush=True)
    r = subprocess.run(cmd, cwd=str(ROOT))
    return r.returncode == 0


def inspect(out_dir):
    """检查一份产物的解析质量。返回结果 dict。"""
    inter_path = os.path.join(out_dir, "intermediate.json")
    res = {"out_dir": out_dir,
           "has_intermediate": os.path.exists(inter_path),
           "has_ocr_text": os.path.exists(os.path.join(out_dir, "ocr_text.md")),
           "has_report": os.path.exists(os.path.join(out_dir, "体检报告.md")),
           "schema_version": None, "pdf_type": None, "page_count": 0,
           "scanned_pages": 0, "table_count": 0,
           "tables_pass": 0, "tables_warn": 0, "tables_fail": 0,
           "row_shift_tables": [], "low_quality_tables": [],
           "fallback_pages": [], "repair_actions": {},
           "preprocess_strategies": {}, "new_fields_ok": False}
    if not os.path.exists(inter_path):
        return res
    d = json.load(open(inter_path, encoding="utf-8"))
    res["schema_version"] = d.get("schema_version")
    prof = d.get("parse_profile") or {}
    res["pdf_type"] = prof.get("pdf_type")
    res["page_count"] = prof.get("page_count") or len(d.get("pages", []))
    res["scanned_pages"] = prof.get("scanned_page_count", 0)
    res["new_fields_ok"] = bool(d.get("schema_version") and d.get("parse_profile")
                                and isinstance(d.get("pages"), list))
    # 预处理策略
    from collections import Counter
    strat = Counter()
    for p in d.get("pages", []):
        if p.get("preprocess_strategy"):
            strat[p["preprocess_strategy"]] += 1
        if p.get("fallback_attempts"):
            res["fallback_pages"].append(p["page"])
    res["preprocess_strategies"] = dict(strat)
    # 表格
    tables = d.get("tables", [])
    res["table_count"] = len(tables)
    repairs = Counter()
    for t in tables:
        q = t.get("quality") or {}
        st = q.get("status")
        if st == "pass":
            res["tables_pass"] += 1
        elif st == "warn":
            res["tables_warn"] += 1
        else:
            res["tables_fail"] += 1
            res["low_quality_tables"].append({"id": t.get("id"), "title": t.get("title", "")[:30],
                                              "page": t.get("page"), "score": q.get("score"),
                                              "flags": q.get("flags")})
        if "possible_row_shift" in (q.get("flags") or []):
            res["row_shift_tables"].append({"id": t.get("id"), "title": t.get("title", "")[:30],
                                            "evidence": q.get("evidence")})
        from contracts.intermediate import Table
        tbl = Table.model_validate(t)
        for a in tbl.structure.repair_applied:
            repairs[a.value] += 1
    res["repair_actions"] = dict(repairs)
    return res


def print_summary(name, r):
    print(f"\n{'='*60}\n{name}\n{'='*60}")
    print(f"  输出目录: {r['out_dir']}")
    print(f"  intermediate.json: {'✓' if r['has_intermediate'] else '✗'}  "
          f"ocr_text.md: {'✓' if r['has_ocr_text'] else '✗(需stage1)'}  "
          f"体检报告.md: {'✓' if r['has_report'] else '✗(需stage2)'}")
    print(f"  schema_version: {r['schema_version']}  新字段完整: {'✓' if r['new_fields_ok'] else '✗'}")
    print(f"  pdf_type: {r['pdf_type']}  页数: {r['page_count']}  扫描页: {r['scanned_pages']}")
    print(f"  预处理策略: {r['preprocess_strategies']}")
    print(f"  触发页级兜底的页: {r['fallback_pages'][:20]}")
    print(f"  表格: 共{r['table_count']} pass={r['tables_pass']} warn={r['tables_warn']} "
          f"fail/待核={r['tables_fail']}")
    print(f"  修复动作: {r['repair_actions']}")
    if r["row_shift_tables"]:
        print(f"  ⚠ 串行检出表（possible_row_shift）: ")
        for t in r["row_shift_tables"]:
            print(f"     {t['id']} {t['title']} -> {t['evidence']}")
    if r["low_quality_tables"]:
        print(f"  低质量表清单:")
        for t in r["low_quality_tables"]:
            print(f"     {t['id']} p{t['page']} 分{t['score']} {t['flags']} {t['title']}")


def _rows_contain(rows, expected):
    """检查表格 rows 中是否存在与 expected 前缀逐项相等的行（按字符串归一化比较）。"""
    target = [str(x).strip() for x in expected]
    for row in rows:
        if [str(x).strip() for x in row[: len(target)]] == target:
            return True
    return False


def evaluate_fidelity_gates(out_dir: str, case: dict = None) -> dict:
    """
    评估三类独立门禁：
    1. 文件完整性门禁（Gate 1）：产物存在、JSON 满足 contracts
    2. 内容保留率门禁（Gate 2）：源块到最终正文的保留率（文本/数字/表格行/条款）
    3. PDF 核验门禁（Gate 3）：有 baseline/ground truth 时评估准确率，无基准时标记 not_evaluated
    """
    from contracts.intermediate import IntermediateDocument
    from corelib.source_fidelity import (
        build_clean_baseline,
        extract_numbers_multiset,
        extract_clause_numbers,
        extract_table_rows,
        evaluate_retention,
    )

    gates = {
        "gate1_integrity": {"pass": False, "status": "FAIL", "errors": []},
        "gate2_retention": {"pass": False, "status": "FAIL", "metrics": {}},
        "gate3_pdf_verification": {"pass": False, "status": "not_evaluated", "reason": "no_ground_truth"},
    }

    inter_path = os.path.join(out_dir, "intermediate.json")
    if not os.path.exists(inter_path):
        gates["gate1_integrity"]["errors"].append("missing intermediate.json")
        return gates

    try:
        with open(inter_path, "r", encoding="utf-8") as fp:
            d = json.load(fp)
        # 验证 contracts Schema
        IntermediateDocument.model_validate(d)
        gates["gate1_integrity"]["pass"] = True
        gates["gate1_integrity"]["status"] = "PASS"
    except Exception as e:
        gates["gate1_integrity"]["errors"].append(f"schema validation error: {e}")
        return gates

    # 检查文本资产（优先 ocr_text_specified.md，其次 ocr_text.md）
    txt_candidates = [
        os.path.join(out_dir, "ocr_text_specified.md"),
        os.path.join(out_dir, "ocr_text.md"),
    ]
    rendered_text = ""
    for cand in txt_candidates:
        if os.path.exists(cand):
            with open(cand, "r", encoding="utf-8") as fp:
                rendered_text = fp.read()
            break

    if not rendered_text.strip():
        gates["gate2_retention"]["status"] = "FAIL"
        gates["gate2_retention"]["errors"] = ["missing rendered markdown text"]
        return gates

    # Gate 2: 源块 -> 最终正文内容保留率
    base_text, raw_row_count = build_clean_baseline(d)
    if not base_text.strip():
        # 如果 raw 结构内暂无 sections 文本，尝试从 pages.blocks 收集
        blk_texts = []
        for p in d.get("pages", []):
            for b in p.get("blocks", []):
                t = (b.get("text") or "").strip()
                if t:
                    blk_texts.append(t)
        base_text = "\n\n".join(blk_texts)

    if base_text.strip():
        raw_nums = extract_numbers_multiset(base_text)
        spec_nums = extract_numbers_multiset(rendered_text)
        num_eval = evaluate_retention(raw_nums, spec_nums, "numbers", pass_threshold=0.98)

        raw_clauses = extract_clause_numbers(base_text)
        spec_clauses = extract_clause_numbers(rendered_text)
        clause_eval = evaluate_retention(raw_clauses, spec_clauses, "clauses", pass_threshold=0.98)

        # 表格行比对：仅当正文无表格提取结果时，才从 tables_specified.md 补充，消除重复累加计数 (CR-11)
        spec_rows = extract_table_rows(rendered_text)
        if not spec_rows:
            tbl_path = os.path.join(out_dir, "tables_specified.md")
            if os.path.exists(tbl_path):
                with open(tbl_path, "r", encoding="utf-8") as fp:
                    spec_rows.extend(extract_table_rows(fp.read()))

        table_eval = evaluate_retention(raw_row_count, len(spec_rows), "table_rows", pass_threshold=1.0)

        gates["gate2_retention"]["metrics"] = {
            "numbers": num_eval,
            "clauses": clause_eval,
            "table_rows": table_eval,
        }
        statuses = [num_eval.get("status"), clause_eval.get("status"), table_eval.get("status")]
        if any(s == "FAIL" for s in statuses):
            g2_pass = False
            gates["gate2_retention"]["status"] = "FAIL"
        elif any(s in ("PASS", "WARN") for s in statuses):
            # 至少有一项指标经过真实评估且无 FAIL (V-08)
            g2_pass = all(s in ("PASS", "WARN", "not_evaluated") for s in statuses)
            gates["gate2_retention"]["status"] = "PASS" if g2_pass else "FAIL"
        else:
            g2_pass = False
            gates["gate2_retention"]["status"] = "not_evaluated"
            gates["gate2_retention"]["reason"] = "no_applicable_metrics"
        gates["gate2_retention"]["pass"] = g2_pass
    else:
        gates["gate2_retention"]["status"] = "not_evaluated"
        gates["gate2_retention"]["reason"] = "no_raw_blocks_for_retention"

    # Gate 3: PDF 核验门禁（当有 baseline/ground truth 时评估终态并回写）
    if case:
        try:
            b_res, b_err = evaluate_case(case, out_dir=out_dir)
            if b_err == 0 and b_res.get("conclusion") in ("ocr_ok", "ocr_borderline", "pass"):
                gates["gate3_pdf_verification"]["pass"] = True
                gates["gate3_pdf_verification"]["status"] = "PASS"
                gates["gate3_pdf_verification"]["conclusion"] = b_res.get("conclusion")
                gates["gate3_pdf_verification"]["scope"] = "historical_assertions"
                gates["gate3_pdf_verification"].pop("reason", None)
            else:
                gates["gate3_pdf_verification"]["pass"] = False
                gates["gate3_pdf_verification"]["status"] = "WARN" if b_res.get("conclusion") == "ocr_not_enough" else "FAIL"
                gates["gate3_pdf_verification"]["errors"] = b_res.get("errors", [])
                gates["gate3_pdf_verification"].pop("reason", None)
        except Exception as e:
            gates["gate3_pdf_verification"]["status"] = "not_evaluated"
            gates["gate3_pdf_verification"]["reason"] = str(e)
    else:
        gates["gate3_pdf_verification"]["status"] = "not_evaluated"
        gates["gate3_pdf_verification"]["reason"] = "no_ground_truth"

    return gates


def assert_case_requirements(case, result):
    """基于 fixture case 对单份产物做阻断式校验，返回失败信息列表（空列表=全部通过）。"""
    failures = []
    inter_path = os.path.join(result["out_dir"], "intermediate.json")
    if not os.path.exists(inter_path):
        return [f"{case['doc_id']}: missing intermediate.json"]
    data = json.load(open(inter_path, encoding="utf-8"))
    profile = data.get("parse_profile") or {}
    if profile.get("pdf_type") != case.get("expected_pdf_type"):
        failures.append(
            f"{case['doc_id']}: pdf_type {profile.get('pdf_type')} != {case.get('expected_pdf_type')}"
        )
    if profile.get("scanned_page_count", 0) != case.get("expected_scanned_pages"):
        failures.append(f"{case['doc_id']}: scanned_page_count mismatch")
    tables = data.get("tables") or []
    for expected_table in case.get("key_tables", []):
        needle = expected_table.get("title_contains", "")
        table = next(
            (t for t in tables if not needle or needle in (t.get("title") or "")), None
        )
        if table is None:
            failures.append(f"{case['doc_id']} {expected_table['case_id']}: table not found")
            continue
        quality = table.get("quality") or {}
        if expected_table.get("expected_status") and quality.get("status") != expected_table["expected_status"]:
            failures.append(
                f"{case['doc_id']} {expected_table['case_id']}: status {quality.get('status')}"
            )
        for flag in expected_table.get("forbidden_flags", []):
            if flag in (quality.get("flags") or []):
                failures.append(
                    f"{case['doc_id']} {expected_table['case_id']}: forbidden flag {flag}"
                )
        for flag in expected_table.get("required_flags", []):
            if flag not in (quality.get("flags") or []):
                failures.append(
                    f"{case['doc_id']} {expected_table['case_id']}: missing flag {flag}"
                )
        for row in expected_table.get("expected_rows", []):
            if not _rows_contain(table.get("rows") or [], row):
                failures.append(
                    f"{case['doc_id']} {expected_table['case_id']}: missing row {row}"
                )
    expected_fallback = case.get("expected_fallback_pages")
    if expected_fallback is not None:
        actual = [p.get("page") for p in data.get("pages", []) if p.get("fallback_attempts")]
        if actual != expected_fallback:
            failures.append(
                f"{case['doc_id']}: fallback pages {actual} != {expected_fallback}"
            )
    return failures


def main():
    ap = argparse.ArgumentParser(description="解析质量回归脚本")
    ap.add_argument("target", help="PDF 文件或目录")
    ap.add_argument("--inspect", action="store_true", help="只检查已有产物，不重跑 OCR")
    ap.add_argument("--out-root", default="output", help="产物根目录")
    args = ap.parse_args()

    pdfs = find_pdfs(args.target)
    if not pdfs:
        print(f"[error] 未找到 PDF: {args.target}"); sys.exit(1)
    print(f"共 {len(pdfs)} 份 PDF")

    all_results = []
    blocking_failures = []
    for pdf in pdfs:
        name = os.path.splitext(os.path.basename(pdf))[0]
        out_dir = _resolve_out_dir(args.out_root, name, pdf)
        if not args.inspect:
            ok = run_parse(pdf, name, out_dir)
            if not ok:
                print(f"  [fail] parse 失败: {name}")
        case = _case_for_pdf(pdf)
        r = inspect(out_dir)
        gates = evaluate_fidelity_gates(out_dir, case)
        r["gates"] = gates
        print_summary(name, r)
        print(f"  [门禁评估] Gate 1(文件完整性): {gates['gate1_integrity']['status']} | "
              f"Gate 2(内容保留率): {gates['gate2_retention']['status']} | "
              f"Gate 3(PDF真值核验): {gates['gate3_pdf_verification']['status']}")
        if gates["gate1_integrity"]["status"] == "FAIL":
            blocking_failures.append(f"{name}: Gate 1 文件完整性门禁未通过: {gates['gate1_integrity']['errors']}")
        if gates["gate2_retention"]["status"] == "FAIL":
            blocking_failures.append(f"{name}: Gate 2 内容保留率门禁未通过: {gates['gate2_retention'].get('metrics')}")

        all_results.append((name, r))
        if case:
            blocking_failures.extend(assert_case_requirements(case, r))
            # 刷新 OCR baseline 产物，并把 baseline 自身的校验纳入阻断式结果
            baseline, baseline_errors = evaluate_case(case, out_dir=Path(out_dir))
            write_artifacts(ROOT / baseline["out_dir"], baseline)
            if baseline_errors:
                blocking_failures.append(f"{case['doc_id']}: OCR baseline failed")

    # 总览
    print(f"\n{'#'*60}\n回归总览\n{'#'*60}")
    print(f"{'PDF':<32} {'类型':<10} {'页':<4} {'表':<4} {'Gate1':<6} {'Gate2':<6} {'Gate3':<14} {'串行':<4}")
    for name, r in all_results:
        g = r.get("gates", {})
        g1 = g.get("gate1_integrity", {}).get("status", "-")
        g2 = g.get("gate2_retention", {}).get("status", "-")
        g3 = g.get("gate3_pdf_verification", {}).get("status", "-")
        print(f"{name[:30]:<32} {str(r['pdf_type']):<10} {r['page_count']:<4} "
              f"{r['table_count']:<4} {g1:<6} {g2:<6} {g3:<14} {len(r['row_shift_tables']):<4}")

    # 阻断式校验结果
    if blocking_failures:
        print(f"\n{'!'*60}\n阻断式断言失败（{len(blocking_failures)} 项）\n{'!'*60}")
        for msg in blocking_failures:
            print(f"  - {msg}")
        sys.exit(1)


if __name__ == "__main__":
    main()
