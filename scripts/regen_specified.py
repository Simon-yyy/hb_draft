# -*- coding: utf-8 -*-
"""
scripts/regen_specified.py

Phase 2：格式重生成转换调度引擎 (Canonical Regeneration Engine)
【纯内存流式转换 ｜ 事实源不可变 ｜ 降噪白名单 ｜ 规则未命中打标 ｜ 弹性重试落盘】

用法：
  # 单篇试运行（不落盘）
  python scripts/regen_specified.py --doc-dir "/mnt/std_bk/.../GB 10010-1988 医用软聚氯乙烯管材" --dry-run

  # 单篇强制落盘
  python scripts/regen_specified.py --doc-dir "/mnt/std_bk/.../GB 10010-1988 医用软聚氯乙烯管材" --force

  # 批量运行
  python scripts/regen_specified.py --batch-dir "/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标" --workers 48
"""

import os
import sys
import re
import json
import time
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.regen_rules import default_registry, RuleContext


def _safe_write_file(file_path: str, content: str, is_json: bool = False, max_retries: int = 4) -> bool:
    """带指数退避的网络存储防抖落盘函数"""
    tmp_path = file_path + ".tmp"
    for attempt in range(max_retries):
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                if is_json:
                    json.dump(content, f, ensure_ascii=False, indent=2)
                else:
                    f.write(content)
                f.flush()

            os.replace(tmp_path, file_path)
            return True
        except (OSError, IOError) as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            if attempt == max_retries - 1:
                return False
            time.sleep(0.05 * (2 ** attempt))
    return False


def regen_single_directory(
    doc_dir: str,
    dry_run: bool = False,
    force: bool = True,
    source_mode: str = "allow_specified_fallback",
    out_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """对单个标准文件夹执行重生成转换。

    source_mode:
      - raw_only: 仅允许原始 intermediate.json，缺则失败（生产全量重建）
      - allow_specified_fallback: 兼容历史，缺原始件时可回退 intermediate_specified.json
    """
    sub_dir_name = os.path.basename(doc_dir.rstrip("/\\"))
    write_dir = out_dir if out_dir else doc_dir
    result = {
        "dir_name": sub_dir_name,
        "doc_dir": doc_dir,
        "out_dir": write_dir,
        "success": False,
        "dry_run": dry_run,
        "source_mode": source_mode,
        "source_path": None,
        "applied_rules": [],
        "rule_misses": [],
        "warnings": [],
        "error": None
    }

    raw_inter_path = os.path.join(doc_dir, "intermediate.json")
    spec_inter_path = os.path.join(doc_dir, "intermediate_specified.json")

    # 1. 确定事实源
    use_path = None
    if os.path.exists(raw_inter_path) and os.path.getsize(raw_inter_path) > 0:
        use_path = raw_inter_path
    elif source_mode != "raw_only" and os.path.exists(spec_inter_path) and os.path.getsize(spec_inter_path) > 0:
        use_path = spec_inter_path

    if not use_path:
        result["error"] = "missing_raw_intermediate" if source_mode == "raw_only" else "missing_intermediate_json"
        return result

    result["source_path"] = use_path

    try:
        with open(use_path, "r", encoding="utf-8") as f:
            raw_inter_data = json.load(f)
    except Exception as e:
        result["error"] = f"read_intermediate_failed: {str(e)}"
        return result

    # 2. 构建 RuleContext 并执行全部规则
    ctx = RuleContext(
        doc_dir=doc_dir,
        dir_name=sub_dir_name,
        raw_intermediate=raw_inter_data
    )

    default_registry.execute_all(ctx)

    result["applied_rules"] = list(ctx.applied_rules)
    result["rule_misses"] = [m.__dict__ for m in ctx.rule_misses]
    result["warnings"] = list(ctx.warnings)
    result["errors"] = list(getattr(ctx, "errors", []))

    if not ctx.is_successful():
        result["error"] = f"rules_failed: {'; '.join(ctx.errors)}"
        result["success"] = False
        return result

    if dry_run:
        result["success"] = True
        result["preview"] = {
            "title": ctx.canonical_title,
            "standard_number": ctx.canonical_std_no,
            "ocr_text_length": len(ctx.out_ocr_text_md),
            "tables_count": len(ctx.processed_tables),
            "miss_count": len(ctx.rule_misses),
        }
        return result

    os.makedirs(write_dir, exist_ok=True)

    # 3. 落盘写回规范交付资产
    ok1 = _safe_write_file(os.path.join(write_dir, "intermediate_specified.json"), ctx.out_intermediate_json, is_json=True)
    ok2 = _safe_write_file(os.path.join(write_dir, "ocr_text_specified.md"), ctx.out_ocr_text_md, is_json=False)
    ok3 = _safe_write_file(os.path.join(write_dir, "tables_specified.md"), ctx.out_tables_md, is_json=False)

    # 资产 4~7: 检查并同步更新 indicators, compliance, extracted, 体检报告
    _sync_auxiliary_assets(doc_dir, ctx, out_dir=write_dir, source_mode=source_mode)

    if ok1 and ok2 and ok3:
        result["success"] = True
    else:
        result["error"] = "write_specified_files_failed"

    return result


def _sync_auxiliary_assets(
    doc_dir: str,
    ctx: RuleContext,
    out_dir: Optional[str] = None,
    source_mode: str = "allow_specified_fallback",
) -> None:
    """同步其余 4 个交付资产中的元数据与标题，确保一致性 (支持本地暂存目录与极速内存匹配)"""
    try:
        dir_entries = set(os.listdir(doc_dir))
    except Exception:
        return

    target_dir = out_dir if out_dir else doc_dir
    raw_only = source_mode == "raw_only"

    def _pick_src(raw_name: str, spec_name: str) -> Optional[str]:
        if raw_name in dir_entries:
            return raw_name
        if not raw_only and spec_name in dir_entries:
            return spec_name
        return None

    # 1. indicators_specified.json
    src_name = _pick_src("indicators.json", "indicators_specified.json")
    if src_name:
        p = os.path.join(doc_dir, src_name)
        try:
            if os.path.getsize(p) > 0:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    if "meta" in data and isinstance(data["meta"], dict):
                        data["meta"]["standard_number"] = ctx.canonical_std_no
                        data["meta"]["title"] = ctx.canonical_title
                    _safe_write_file(os.path.join(target_dir, "indicators_specified.json"), data, is_json=True)
        except Exception:
            pass

    # 2. compliance_report_specified.json
    src_name = _pick_src("compliance_report.json", "compliance_report_specified.json")
    if src_name:
        p = os.path.join(doc_dir, src_name)
        try:
            if os.path.getsize(p) > 0:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    if "meta" in data and isinstance(data["meta"], dict):
                        data["meta"]["standard_number"] = ctx.canonical_std_no
                        data["meta"]["title"] = ctx.canonical_title
                    _safe_write_file(os.path.join(target_dir, "compliance_report_specified.json"), data, is_json=True)
        except Exception:
            pass

    # 3. extracted_specified.md
    src_name = _pick_src("extracted.md", "extracted_specified.md")
    if src_name:
        p = os.path.join(doc_dir, src_name)
        try:
            if os.path.getsize(p) > 0:
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
                lines = txt.splitlines()
                if lines:
                    lines[0] = f"# {ctx.canonical_std_no} {ctx.canonical_title} - 技术指标抽取结果"
                    _safe_write_file(os.path.join(target_dir, "extracted_specified.md"), "\n".join(lines), is_json=False)
        except Exception:
            pass

    # 4. 体检报告_specified.md
    src_name = _pick_src("体检报告.md", "体检报告_specified.md")
    if src_name:
        p = os.path.join(doc_dir, src_name)
        try:
            if os.path.getsize(p) > 0:
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
                lines = txt.splitlines()
                if lines:
                    lines[0] = f"# {ctx.canonical_std_no} {ctx.canonical_title} - 规范性与指标体检综合报告"
                    _safe_write_file(os.path.join(target_dir, "体检报告_specified.md"), "\n".join(lines), is_json=False)
        except Exception:
            pass

safe_write_file = _safe_write_file
sync_auxiliary_assets = _sync_auxiliary_assets


def main():
    parser = argparse.ArgumentParser(description="Phase 2: Canonical Regeneration Engine")
    parser.add_argument("--doc-dir", type=str, help="单个标准目录路径")
    parser.add_argument("--batch-dir", type=str, help="批量标准根目录路径")
    parser.add_argument("--dry-run", action="store_true", help="试运行预览，不落盘")
    parser.add_argument("--force", action="store_true", default=True, help="强制生成覆盖")
    parser.add_argument("--workers", type=int, default=48, help="并行工作进程数")
    parser.add_argument("--limit", type=int, default=None, help="限制处理数量")
    parser.add_argument(
        "--source-mode",
        choices=["raw_only", "allow_specified_fallback"],
        default="allow_specified_fallback",
        help="事实源模式；生产全量重建请用 raw_only",
    )

    args = parser.parse_args()

    if args.doc_dir:
        res = regen_single_directory(
            args.doc_dir,
            dry_run=args.dry_run,
            force=args.force,
            source_mode=args.source_mode,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    if args.batch_dir:
        root_p = Path(args.batch_dir)
        subdirs = [os.path.join(args.batch_dir, d) for d in os.listdir(root_p) if os.path.isdir(os.path.join(args.batch_dir, d))]
        subdirs.sort()
        if args.limit:
            subdirs = subdirs[:args.limit]

        total = len(subdirs)
        print(f"[*] 开始批量重生成: 共 {total} 部标准, 工作进程: {args.workers}, dry_run: {args.dry_run}, source_mode: {args.source_mode}")
        start_t = time.time()
        success_cnt = 0
        error_cnt = 0

        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(regen_single_directory, sd, args.dry_run, args.force, args.source_mode): sd
                for sd in subdirs
            }
            for idx, fut in enumerate(as_completed(futures), 1):
                res = fut.result()
                if res["success"]:
                    success_cnt += 1
                else:
                    error_cnt += 1
                if idx % 100 == 0 or idx == total:
                    elapsed = time.time() - start_t
                    rate = idx / elapsed if elapsed > 0 else 0
                    print(f"[{idx}/{total}] 成功: {success_cnt} | 异常: {error_cnt} | 速率: {rate:.1f} 部/秒")

        print(f"[+] 批量处理完成! 耗时: {time.time() - start_t:.1f} 秒")


if __name__ == "__main__":
    main()
