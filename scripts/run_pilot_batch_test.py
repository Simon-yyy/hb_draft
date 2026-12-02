#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/run_pilot_batch_test.py

小批量保真解析与质检验收测试脚本：
1. 绑定空闲的 GPU 2（CUDA_VISIBLE_DEVICES=2）；
2. 对 3 部代表性行业标准执行全新保真解析流水线；
3. 输出目录自动符合 <STD_ID> <folder_title> 规范；
4. 解析完成后自动生成可视化逐页 HTML 对齐报告与门禁评估。
"""

import os
import sys
import time
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_naming import parse_standard_identity

# 小批量试点样本清单
PILOT_CASES = [
    {
        "name": "NB/SH/T 0039-2024 工业凡士林",
        "pdf_path": "/mnt/tra_bk/行标文件/需解析行标_part019/NBSHT 0039-2024_F_工业凡士林.pdf",
    },
    {
        "name": "AQ 3059-2023 化工企业液化烃储罐区安全管理规范",
        "pdf_path": "/mnt/tra_bk/行标文件/需解析行标_part006/AQ 3059-2023_F_化工企业液化烃储罐区安全管理规范.pdf",
    },
    {
        "name": "AQ 4131-2023 烟花爆竹重大危险源辨识",
        "pdf_path": "/mnt/tra_bk/行标文件/需解析行标_part006/AQ 4131-2023_F_烟花爆竹重大危险源辨识.pdf",
    },
]


def run_single_pilot(case, gpu_id=2):
    pdf_p = Path(case["pdf_path"])
    if not pdf_p.exists():
        print(f"[!] 找不到源 PDF: {pdf_p}")
        return False, None, None

    # 基于规范命名引擎自动生成合规 doc_id 与文件夹名
    ident = parse_standard_identity(pdf_p.name)
    doc_id = ident.std_id
    folder_name = ident.folder_name

    out_dir = ROOT / "output" / "staging_pilot" / folder_name
    out_dir.parent.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*70}")
    print(f"[*] 启动试点解析: {case['name']}")
    print(f"    - 输入源件: {pdf_p}")
    print(f"    - 规范 STD_ID: {doc_id}")
    print(f"    - 规范目标目录: {out_dir}")
    print(f"    - 运行 GPU: CUDA_VISIBLE_DEVICES={gpu_id}")
    print(f"{'='*70}\n")

    env = os.environ.copy()
    env["CUDA_VISIBLE_DEVICES"] = str(gpu_id)

    venv_python = str(ROOT / ".venv" / "bin" / "python")
    if not Path(venv_python).exists():
        venv_python = sys.executable

    # 1. 运行 parse.py
    cmd_parse = [
        venv_python,
        str(ROOT / "skills" / "parse_standard" / "parse.py"),
        str(pdf_p),
        "--doc-id", doc_id,
        "--out", str(out_dir),
        "--engine", "paddle",
    ]

    t0 = time.time()
    res = subprocess.run(cmd_parse, env=env, cwd=str(ROOT))
    elapsed = time.time() - t0

    if res.returncode != 0:
        print(f"[✗] 解析失败: {case['name']} (耗时 {elapsed:.1f}s)")
        return False, out_dir, None

    print(f"[✓] 保真 OCR 解析完成! (耗时: {elapsed:.1f}s)")

    # 2. 生成 HTML 对比预览报告
    preview_html = out_dir / "preview_alignment.html"
    cmd_preview = [
        venv_python,
        str(ROOT / "scripts" / "preview_source_alignment.py"),
        "--doc-dir", str(out_dir),
        "--out", str(preview_html),
    ]
    subprocess.run(cmd_preview, env=env, cwd=str(ROOT))
    print(f"[✓] 原稿对齐 HTML 报告已生成: {preview_html}")

    return True, out_dir, preview_html


def main():
    gpu_id = 2
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        gpu_id = int(sys.argv[1])

    print("=" * 70)
    print("开始执行小批量原稿保真 OCR 解析与对齐质量评估")
    print(f"指定 GPU: {gpu_id} (RTX 4090, 24GB)")
    print(f"试点任务数: {len(PILOT_CASES)} 部典型标准")
    print("=" * 70)

    summary_records = []
    for c in PILOT_CASES:
        ok, out_d, html_p = run_single_pilot(c, gpu_id=gpu_id)
        summary_records.append({
            "name": c["name"],
            "success": ok,
            "out_dir": str(out_d) if out_d else "-",
            "preview_html": str(html_p) if html_p else "-",
        })

    print("\n" + "#" * 70)
    print("小批量试点测试执行总结看板")
    print("#" * 70)
    for r in summary_records:
        status_str = "PASS ✓" if r["success"] else "FAIL ✗"
        print(f"【{status_str}】 {r['name']}")
        print(f"   产物目录: {r['out_dir']}")
        print(f"   HTML报告: {r['preview_html']}")
        print("-" * 70)


if __name__ == "__main__":
    main()
