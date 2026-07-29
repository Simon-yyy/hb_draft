# -*- coding: utf-8 -*-
"""
第①段编排：纯OCR + 审核Agent①。

流程：
  PDF → parse_standard(OCR) → intermediate.json + ocr_text.md → audit_ocr(视觉逐页审核) → ocr_audit.json

用法：
  python scripts/stage1_ocr.py <pdf> [--doc-id ID] [--pages 1-30] [--no-audit] [--force-audit]
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
    return subprocess.run([sys.executable] + [str(c) for c in cmd],
                          cwd=str(ROOT)).returncode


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
    args = ap.parse_args()

    doc_id = args.doc_id or os.path.splitext(os.path.basename(args.pdf))[0]
    out_dir = args.out or os.path.join("output", doc_id)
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
        if run(cmd) != 0:
            print("[fatal] OCR失败"); sys.exit(1)
    else:
        print("[skip] 跳过OCR，使用已有 intermediate.json")

    # 2. 导出 ocr_text.md
    from corelib import export_text
    md_path = export_text.export(inter)
    print(f"[ok] OCR文本导出 -> {md_path}")

    # 3. 审核Agent①（视觉逐页）
    if not args.no_audit:
        cmd = [SKILLS / "audit_ocr" / "audit.py", out_dir]
        if args.force_audit:
            cmd.append("--force")
        run(cmd)

    print(f"\n========== 第①段完成 ==========")
    print(f"  OCR结果:    {inter}")
    print(f"  OCR文本:    {md_path}")
    print(f"  审核报告:   {os.path.join(out_dir, 'ocr_audit.json')}")


if __name__ == "__main__":
    main()
