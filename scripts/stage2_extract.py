# -*- coding: utf-8 -*-
"""
第②段编排：LLM提取 + 审核Agent② + 入库 + 体检报告。

流程：
  ocr_text.md → LLM提取(indicators.json) → extracted.md → audit_extract → 入库 + 体检报告

用法：
  python scripts/stage2_extract.py output/<doc_id> [--engine llm|regex] [--no-audit]
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.extraction_admission import evaluate_admission, load_admission, write_admission

SKILLS = ROOT / "skills"


def run(cmd):
    print(f"\n$ {' '.join(str(c) for c in cmd)}", flush=True)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}:{existing_pp}" if existing_pp else str(ROOT)
    return subprocess.run([sys.executable] + [str(c) for c in cmd],
                          cwd=str(ROOT), env=env).returncode


def build_extracted_md(out_dir, indicators):
    """把提取结果渲染成 extracted.md（给审核/人看）。"""
    doc_id = os.path.basename(out_dir.rstrip("/\\"))
    lines = [f"# 信息提取结果：{doc_id}", "",
             f"提取方式：{indicators.get('extract_engine','?')} ｜ 指标数：{indicators['count']}", ""]
    inds = indicators.get("indicators", [])
    if inds:
        # 按类别分组
        from collections import defaultdict
        by_cat = defaultdict(list)
        for i in inds:
            by_cat[i.get("category", "其他")].append(i)
        for cat, items in by_cat.items():
            lines.append(f"## {cat}（{len(items)}条）")
            lines.append("")
            lines.append("| 指标名 | 值 | 单位 | 运算符 | 下限 | 上限 | 试验方法 | 章节 |")
            lines.append("|--------|----|------|--------|------|------|----------|------|")
            for i in items:
                lines.append(f"| {i['indicator_name']} | {i['value']} | {i['unit']} | "
                             f"{i['op']} | {i.get('lower','')} | {i.get('upper','')} | "
                             f"{i.get('test_method','')} | {i.get('section','')} |")
            lines.append("")
    path = os.path.join(out_dir, "extracted.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def orchestrate_admission(indicators_path, audit_path, *, doc_id, extract_engine,
                          audit_requested, no_store=False, admission_path=None,
                          request_storage=None, audit_execution_failed=False,
                          extraction_execution_failed=False):
    """Write admission evidence and request storage only for admitted extraction."""
    indicators_path = Path(indicators_path)
    admission_path = Path(admission_path) if admission_path else indicators_path.with_name("extraction_admission.json")
    admission = evaluate_admission(
        indicators_path,
        audit_path,
        doc_id=doc_id,
        extract_engine=extract_engine,
        audit_requested=audit_requested,
        audit_execution_failed=audit_execution_failed,
        extraction_execution_failed=extraction_execution_failed,
    )
    if admission["decision"]["status"] == "accepted" and no_store:
        admission["storage"] = {"state": "skipped_by_user", "count": 0}
    write_admission(admission, admission_path)
    if admission["decision"]["status"] == "accepted" and not no_store and request_storage:
        storage_result = request_storage(indicators_path)
        if storage_result is not False and storage_result == 0:
            return load_admission(admission_path)
    return admission


def load_indicators_for_stage2(indicators_path, *, doc_id, extract_engine,
                               admission_path=None):
    """Return validated indicators or persist a rejection before stage 2 reads them."""
    indicators_path = Path(indicators_path)
    admission_path = Path(admission_path) if admission_path else indicators_path.with_name("extraction_admission.json")
    admission = evaluate_admission(
        indicators_path,
        None,
        doc_id=doc_id,
        extract_engine=extract_engine,
        audit_requested=False,
    )
    if admission["decision"]["status"] == "rejected":
        write_admission(admission, admission_path)
        return None, admission
    try:
        with indicators_path.open(encoding="utf-8") as handle:
            return json.load(handle), None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        admission = evaluate_admission(
            indicators_path,
            None,
            doc_id=doc_id,
            extract_engine=extract_engine,
            audit_requested=False,
        )
        write_admission(admission, admission_path)
        return None, admission


def build_parser():
    ap = argparse.ArgumentParser(description="第②段：LLM提取 + 审核Agent② + 入库")
    ap.add_argument("out_dir", help="output/<doc_id> 目录（需已有 ocr_text.md）")
    ap.add_argument("--doc-id", default="", help="文档ID（默认优先从intermediate.json或目录名推断）")
    ap.add_argument("--engine", choices=["llm", "regex"], default="regex",
                    help="提取引擎：llm=大模型读md / regex=正则读json(默认)")
    ap.add_argument("--no-audit", action="store_true", help="跳过提取审核Agent②")
    ap.add_argument("--no-store", action="store_true", help="跳过入库")
    return ap


def _failed_command_result(result):
    return result is False or result != 0


def _failure_return_code(result):
    return result if isinstance(result, int) and not isinstance(result, bool) and result != 0 else 1


def main(argv=None, *, run_command=run, report_builder=None):
    args = build_parser().parse_args(argv)

    out_dir = args.out_dir
    ocr_md = os.path.join(out_dir, "ocr_text.md")
    inter = os.path.join(out_dir, "intermediate.json")
    doc_id = (args.doc_id or "").strip()
    if not doc_id and os.path.exists(inter):
        try:
            with open(inter, "r", encoding="utf-8") as f_in:
                doc_id = (json.load(f_in).get("doc_id") or "").strip()
        except Exception:
            pass
    if not doc_id:
        doc_id = os.path.basename(out_dir.rstrip("/\\"))
    if not os.path.exists(ocr_md):
        print(f"[error] 缺 {ocr_md}，请先运行 stage1_ocr"); sys.exit(1)

    print(f"========== 第②段 提取：{doc_id} ==========")

    # 1. 提取
    ind_path = os.path.join(out_dir, "indicators.json")
    if args.engine == "llm":
        extraction_returncode = run_command([SKILLS / "extract_indicators" / "llm_extract.py", ocr_md, "--doc-id", doc_id])
    else:
        extraction_returncode = run_command([SKILLS / "extract_indicators" / "extract.py", inter, "--doc-id", doc_id])
    if _failed_command_result(extraction_returncode):
        admission = orchestrate_admission(
            ind_path,
            os.path.join(out_dir, "extract_audit.json"),
            doc_id=doc_id,
            extract_engine=args.engine,
            audit_requested=not args.no_audit,
            extraction_execution_failed=True,
        )
        print(f"[error] extraction failed; admission: {admission['decision']['reasons'][0]}")
        return _failure_return_code(extraction_returncode)
    # 指标文件不可信时先写拒绝证据，避免后续直接读取、审核或入库。
    indicators, rejected_admission = load_indicators_for_stage2(
        ind_path,
        doc_id=doc_id,
        extract_engine=args.engine,
    )
    if rejected_admission:
        print(f"[error] 指标文件未通过准入：{rejected_admission['decision']['reasons'][0]}")
        return 1

    # 标记提取引擎
    indicators["extract_engine"] = args.engine
    with open(ind_path, "w", encoding="utf-8") as handle:
        json.dump(indicators, handle, ensure_ascii=False, indent=2)

    # 2. 生成 extracted.md
    ext_md = build_extracted_md(out_dir, indicators)
    print(f"[ok] 提取结果导出 -> {ext_md}")

    # 3. 审核Agent②（文本）
    audit_returncode = 0
    if not args.no_audit:
        audit_returncode = run_command([SKILLS / "audit_extract" / "audit.py", out_dir])

    # 4. 准入证据 + 入库（仅 regex 审核通过/警告时允许入库）
    storage_returncode = 0

    def request_storage(path):
        nonlocal storage_returncode
        storage_returncode = run_command([SKILLS / "store_indicators" / "store.py", path])
        return storage_returncode

    admission = orchestrate_admission(
        ind_path,
        os.path.join(out_dir, "extract_audit.json"),
        doc_id=doc_id,
        extract_engine=args.engine,
        audit_requested=not args.no_audit,
        no_store=args.no_store,
        audit_execution_failed=_failed_command_result(audit_returncode),
        request_storage=request_storage,
    )
    if admission["decision"]["status"] == "accepted" and not args.no_store and _failed_command_result(storage_returncode):
        print("[error] storage failed; admission evidence remains pending")
        return _failure_return_code(storage_returncode)

    # 5. 规范性体检（读 intermediate.json）
    compliance_returncode = run_command([SKILLS / "check_compliance" / "check.py", inter, "--doc-id", doc_id])
    if _failed_command_result(compliance_returncode):
        print("[error] compliance check failed")
        return _failure_return_code(compliance_returncode)

    # 6. 体检报告（含两段审核结果）
    if report_builder is None:
        from scripts import run_all
        report_builder = run_all.build_report
    report = report_builder(doc_id, out_dir)
    print(f"\n========== 第②段完成 ==========")
    print(f"  提取结果:   {ext_md}")
    print(f"  准入决定:   {admission['decision']['status']}")
    print(f"  存储状态:   {admission['storage']['state']}")
    print(f"  提取审核:   {os.path.join(out_dir, 'extract_audit.json')}")
    print(f"  体检报告:   {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
