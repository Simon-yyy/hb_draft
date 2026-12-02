# -*- coding: utf-8 -*-
"""
第①段编排：纯OCR + 审核Agent①。

流程：
  PDF → parse_standard(OCR) → intermediate.json + ocr_text.md → audit_ocr(视觉逐页审核) → ocr_audit.json

用法：
  python scripts/stage1_ocr.py <pdf> [--doc-id ID] [--pages 1-30] [--no-audit] [--force-audit]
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
SKILLS = ROOT / "skills"

try:
    from corelib.mem_limit import apply_address_space_limit_gb
    _mem = apply_address_space_limit_gb()
    if _mem:
        print(f"[mem-limit] stage1 RLIMIT_AS≤{_mem:g}GiB", flush=True)
except Exception:
    pass


def run(cmd):
    print(f"\n$ {' '.join(str(c) for c in cmd)}", flush=True)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}:{existing_pp}" if existing_pp else str(ROOT)
    return subprocess.run([sys.executable] + [str(c) for c in cmd],
                          cwd=str(ROOT), env=env).returncode


def parse_pages_range(s):
    if not s:
        return None, None
    if "-" in s:
        a, b = s.split("-", 1); return int(a), int(b)
    v = int(s); return v, v


def main():
    ap = argparse.ArgumentParser(description="第①段：OCR + 审核Agent①")
    ap.add_argument("pdf", help="PDF 文件路径")
    ap.add_argument("--doc-id", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--pages", default="")
    ap.add_argument("--engine", choices=["paddle", "vision"], default="paddle")
    ap.add_argument("--skip-parse", action="store_true", help="跳过OCR(已有intermediate.json)")
    ap.add_argument("--no-audit", action="store_true", help="跳过审核Agent")
    ap.add_argument("--force-audit", action="store_true", help="忽略审核缓存重审")
    ap.add_argument("--strict-audit", action="store_true", help="严格审核模式：审核未通过直接失败退出")
    ap.add_argument("--strict", action="store_true", help="严格模式：保真导出异常或降级时直接失败")
    ap.add_argument("--formula-mode", choices=["off", "auto", "required"], default="auto",
                    help="公式识别模式: off=关闭 / auto=自动(有模型则启用) / required=必须启用")
    ap.add_argument("--formula-model-dir", default=None, help="公式识别模型本地权重目录")
    ap.add_argument("--annotations", default=None, help="人工确认标注文件路径")
    ap.add_argument("--require-verified", action="store_true", help="要求必须达到已核验(verified)状态，否则返回退出码 2")
    args = ap.parse_args()

    from corelib.standard_naming import parse_standard_identity
    ident = parse_standard_identity(args.pdf if not args.doc_id else args.doc_id)
    doc_id = args.doc_id or ident.std_id
    out_dir = args.out or os.path.join("output", ident.folder_name)
    os.makedirs(out_dir, exist_ok=True)
    start, end = parse_pages_range(args.pages)

    print(f"========== 第①段 OCR：{doc_id} ==========")

    # 1. OCR
    inter = os.path.join(out_dir, "intermediate.json")
    if not args.skip_parse:
        cmd = [SKILLS / "parse_standard" / "parse.py", args.pdf, "--doc-id", doc_id,
               "--out", out_dir, "--engine", args.engine]
        if start: cmd += ["--start", str(start)]
        if end: cmd += ["--end", str(end)]
        if getattr(args, "formula_mode", None): cmd += ["--formula-mode", args.formula_mode]
        if getattr(args, "formula_model_dir", None): cmd += ["--formula-model-dir", args.formula_model_dir]
        if getattr(args, "annotations", None): cmd += ["--annotations", args.annotations]
        if getattr(args, "require_verified", False): cmd += ["--require-verified"]
        parse_rc = run(cmd)
        if parse_rc != 0:
            print(f"[fatal] OCR失败 (exit code {parse_rc})")
            sys.exit(parse_rc)
    else:
        print("[skip] 跳过OCR，使用已有 intermediate.json")
        if getattr(args, "require_verified", False):
            q_path = os.path.join(out_dir, "quality_report.json")
            if os.path.isfile(q_path):
                with open(q_path, "r", encoding="utf-8") as qf:
                    qr = json.load(qf)
                if qr.get("summary", {}).get("overall_status") != "passed":
                    print(f"[fatal] --require-verified 启用，但质量结论为 {qr.get('summary', {}).get('overall_status')}", file=sys.stderr)
                    sys.exit(2)
            else:
                print("[fatal] --require-verified 启用但缺少 quality_report.json", file=sys.stderr)
                sys.exit(2)

    # 2. 导出 ocr_text.md
    from corelib import export_text
    md_path = export_text.export(inter, strict=getattr(args, "strict", False))
    print(f"[ok] OCR文本导出 -> {md_path}")

    # 3. 审核Agent①（视觉逐页）
    audit_report_p = os.path.join(out_dir, "ocr_audit.json")
    if not args.no_audit:
        cmd = [SKILLS / "audit_ocr" / "audit.py", out_dir]
        if args.force_audit:
            cmd.append("--force")
        audit_rc = run(cmd)
        if audit_rc != 0:
            print(f"[warn] 审核Agent①未完全通过 (exit code {audit_rc})")
            if args.strict_audit:
                print("[fatal] strict-audit开启，终止流水线")
                sys.exit(audit_rc)
    else:
        print("[skip] 跳过审核Agent①，标记为未核验 (unverified)")
        unverified_audit = {
            "doc_id": doc_id,
            "status": "unverified",
            "summary": {
                "state": "skipped_unverified",
                "pass": False,
                "pass_pages": 0,
                "total_pages": 0,
                "avg_consistency": 0,
                "low_quality_pages": []
            }
        }
        with open(audit_report_p, "w", encoding="utf-8") as f:
            json.dump(unverified_audit, f, ensure_ascii=False, indent=2)

    # 4. S-03 / P1: 交付产物检查与最终质量复核
    if getattr(args, "require_verified", False):
        if not os.path.isfile(md_path):
            print(f"[fatal] --require-verified 启用，但阅读稿 {md_path} 未成功生成", file=sys.stderr)
            sys.exit(2)
        q_path = os.path.join(out_dir, "quality_report.json")
        if os.path.isfile(q_path):
            with open(q_path, "r", encoding="utf-8") as qf:
                qr = json.load(qf)
            if qr.get("summary", {}).get("overall_status") != "passed":
                print(f"[fatal] --require-verified 启用，但质量报告总体状态为 {qr.get('summary', {}).get('overall_status')}", file=sys.stderr)
                sys.exit(2)

    print(f"\n========== 第①段完成 ==========")
    print(f"  OCR结果:    {inter}")
    print(f"  OCR文本:    {md_path}")
    print(f"  审核报告:   {audit_report_p}")


if __name__ == "__main__":
    main()
