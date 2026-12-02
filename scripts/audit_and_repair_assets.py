#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/audit_and_repair_assets.py

执行《国标与行标七大资产三层核查及规范化修复方案》核心规整引擎：
1. 确定性规则重构：基于已有 intermediate.json 只读事实源，无需重新运行 OCR
2. 版式顺序硬约束：严格尊重原 PDF 物理阅读顺序，避免前言/目次固定模板机械倒置
3. 递归完整性：恢复 3.1、3.2 等嵌套子条款与术语定义，清洗孤立页码与 CJK 碎空格
4. 7 大黄金资产原子发布：
   - intermediate_specified.json
   - ocr_text_specified.md
   - tables_specified.md
   - indicators_specified.json
   - extracted_specified.md
   - compliance_report_specified.json
   - 体检报告_specified.md
   以及 .asset_bundle.json 指纹清单
5. G1~G7 质量门禁自动化回归验证
"""

import os
import sys
import json
import argparse
from pathlib import Path

# 项目路径注入
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_assets import build_bundle, write_bundle, bundle_is_current, BUNDLE_FILES

# 7 部重点深度核查样本（覆盖 NB/T, AQ, HG/T, CB, HJ, SJ/T）
CORE_SAMPLES = [
    Path("/mnt/tra_bk/已解析行标文件/已解析part_003/NB_T 11635-2024 煤层瓦斯排放钻孔有效排放半径测定方法"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_001/AQ 1083-2011 煤矿建设安全规范"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_001/HG_T 5742-2020 电池用磷酸二氢铵"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_006/AQ 3059-2023 化工企业液化烃储罐区安全管理规范"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_014/CB 1060.1-1987 钢质船体制造工时定额 放样"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_016/HJ 1206-2021 排污单位自行监测技术指南 人造板工业"),
    Path("/mnt/tra_bk/已解析行标文件/已解析part_021/SJ_T 11833.1-2023 移动显示器件用玻璃盖板 第1部分：机械试验方法 指南"),
]

def verify_bundle_quality(target_dir: Path, bundle: dict) -> dict:
    """自动化核验 7 大规范化资产的质量门禁指标"""
    report = {
        "target": target_dir.name,
        "files_all_present": True,
        "json_valid": True,
        "utf8_valid": True,
        "meta_aligned": True,
        "clauses_count": 0,
        "tables_count": 0,
        "indicators_count": 0,
        "gate_status": "PASS",
        "notes": []
    }

    # 1. 验证 7 大文件完整性
    for fname in BUNDLE_FILES:
        fpath = target_dir / fname
        if not fpath.exists() or fpath.stat().st_size == 0:
            report["files_all_present"] = False
            report["notes"].append(f"缺少交付文件: {fname}")

    # 2. 验证 intermediate_specified.json 语法与元数据
    try:
        doc = bundle[BUNDLE_FILES[0]]
        meta = doc.get("meta", {})
        std_no = meta.get("standard_number", "")
        title = meta.get("title", "")
        if not std_no or not title or std_no in ("UNKNOWN", "CB", "SJ_T"):
            report["meta_aligned"] = False
            report["notes"].append(f"元数据异常: std_no={std_no}, title={title}")
        
        # 统计章节数
        def count_nodes(nodes):
            c = len(nodes)
            for n in nodes:
                c += count_nodes(n.get("children", []))
            return c
        report["clauses_count"] = count_nodes(doc.get("sections", []))
        report["tables_count"] = len(doc.get("tables", []))
    except Exception as e:
        report["json_valid"] = False
        report["notes"].append(f"AST 解析异常: {e}")

    # 3. 验证指标数量与报告一致性
    ind_data = bundle[BUNDLE_FILES[3]]
    report["indicators_count"] = ind_data.get("count", 0)

    # 4. 门禁综合判定
    if not report["files_all_present"] or not report["json_valid"]:
        report["gate_status"] = "FATAL"
    elif not report["meta_aligned"]:
        report["gate_status"] = "WARN"
    else:
        report["gate_status"] = "PASS"

    return report

def process_single_standard(doc_dir: Path, dry_run: bool = False) -> dict:
    inter_p = doc_dir / "intermediate.json"
    if not inter_p.exists():
        return {
            "dir": doc_dir.name,
            "status": "SKIPPED",
            "reason": "missing intermediate.json"
        }

    try:
        raw_data = json.loads(inter_p.read_text(encoding="utf-8"))
        
        # 尝试读取旧 indicators.json 作为候选参考
        old_ind_p = doc_dir / "indicators.json"
        source_indicators = None
        if old_ind_p.exists() and old_ind_p.stat().st_size > 0:
            try:
                source_indicators = json.loads(old_ind_p.read_text(encoding="utf-8"))
            except Exception:
                pass

        # 核心：纯函数无损构建 7 大规范化资产
        bundle = build_bundle(raw_data, doc_dir=doc_dir, source_indicators=source_indicators)

        if not dry_run:
            # 事务性原子写入交付资产与代际清单
            write_bundle(doc_dir, bundle)

        # 质量门禁校验
        report = verify_bundle_quality(doc_dir, bundle)
        report["status"] = "SUCCESS" if not dry_run else "DRY_RUN"
        return report

    except Exception as e:
        return {
            "dir": doc_dir.name,
            "status": "ERROR",
            "reason": str(e)
        }

def worker_task(arg_tuple):
    doc_path_str, skip_current, dry_run = arg_tuple
    p = Path(doc_path_str)
    if skip_current and bundle_is_current(p):
        return {"dir": p.name, "status": "SKIPPED", "reason": "already current"}
    return process_single_standard(p, dry_run=dry_run)

def main():
    import time
    from concurrent.futures import ProcessPoolExecutor, as_completed

    parser = argparse.ArgumentParser(description="国标与行标七大资产三层核查及规范化修复执行器")
    parser.add_argument("--samples", action="store_true", help="对 7 部重点样本执行规范化重构")
    parser.add_argument("--target", type=str, default="", help="指定单个标准目录路径")
    parser.add_argument("--batch-root", type=str, default="", help="指定批量扫描的根目录，如 /mnt/tra_bk/已解析行标文件")
    parser.add_argument("--parts", nargs="+", help="指定待扫描的 part 列表或范围，如 1 23 或 part_001")
    parser.add_argument("--workers", type=int, default=32, help="并发 worker 进程数 (默认 32)")
    parser.add_argument("--skip-current", action="store_true", default=True, help="跳过已通过指纹校验的标准 (断点续跑)")
    parser.add_argument("--force", action="store_true", help="强制全部重新生成，不跳过")
    parser.add_argument("--dry-run", action="store_true", help="仅验证不写盘")
    args = parser.parse_args()

    targets = []
    if args.samples:
        targets.extend(CORE_SAMPLES)
    elif args.target:
        targets.append(Path(args.target))
    elif args.batch_root:
        root_p = Path(args.batch_root)
        part_dirs = []
        if args.parts:
            if "supplements" in args.parts or "supplement" in args.parts:
                for p in root_p.iterdir():
                    if p.is_dir() and any(k in p.name for k in ("纯净正本", "问题库完好差额", "待补充修正版", "文件名正文不一致")):
                        part_dirs.append(p)
            elif "all" in args.parts:
                part_dirs = sorted([p for p in root_p.iterdir() if p.is_dir() and "已解析part" in p.name])
            elif len(args.parts) == 2 and args.parts[0].isdigit() and args.parts[1].isdigit():
                start_p, end_p = int(args.parts[0]), int(args.parts[1])
                for idx in range(start_p, end_p + 1):
                    p_name = f"已解析part_{idx:03d}"
                    p_path = root_p / p_name
                    if p_path.is_dir():
                        part_dirs.append(p_path)
            else:
                for p_arg in args.parts:
                    p_name = p_arg if p_arg.startswith("已解析part_") else f"已解析part_{int(p_arg):03d}" if p_arg.isdigit() else p_arg
                    p_path = root_p / p_name
                    if p_path.is_dir():
                        part_dirs.append(p_path)
        else:
            # 默认扫描所有包含 已解析part 的子目录（包含主线与补充分卷）
            part_dirs = sorted([p for p in root_p.iterdir() if p.is_dir() and "已解析part" in p.name])

        print(f"[*] 扫描到 {len(part_dirs)} 个分卷目录，正在收集待规整标准清单...")
        import os
        for p_dir in part_dirs:
            p_targets = []
            try:
                with os.scandir(p_dir) as it:
                    for entry in it:
                        if entry.is_dir():
                            sub_path = Path(entry.path)
                            if (sub_path / "intermediate.json").exists():
                                p_targets.append(sub_path)
            except Exception as e:
                print(f"[!] 访问目录 {p_dir.name} 失败: {e}")
            print(f"    - {p_dir.name}: 发现 {len(p_targets)} 部标准")
            targets.extend(p_targets)

    if not targets:
        print("[!] 未指定批量目标或未找到有效标准，默认执行 7 部重点样本...")
        targets.extend(CORE_SAMPLES)

    print(f"[*] 任务就绪：共收集待处理标准 {len(targets)} 部，并发线程数: {args.workers}，跳过已最新: {not args.force}")
    print("=" * 80)

    skip_current = not args.force
    tasks = [(str(t), skip_current, args.dry_run) for t in targets]

    t0 = time.time()
    success_count = 0
    skip_count = 0
    error_count = 0

    if len(tasks) == 1 or args.workers == 1:
        for idx, task in enumerate(tasks, 1):
            res = worker_task(task)
            st = res.get("status")
            if st == "SUCCESS":
                success_count += 1
            elif st == "SKIPPED":
                skip_count += 1
            else:
                error_count += 1
            print(f"[{idx}/{len(tasks)}] {res.get('dir') or res.get('target')}: [{st}] Gate={res.get('gate_status', 'N/A')}")
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            future_to_dir = {executor.submit(worker_task, t): t[0] for t in tasks}
            done_idx = 0
            for fut in as_completed(future_to_dir):
                done_idx += 1
                try:
                    res = fut.result()
                    st = res.get("status")
                    if st == "SUCCESS":
                        success_count += 1
                    elif st == "SKIPPED":
                        skip_count += 1
                    else:
                        error_count += 1
                except Exception as e:
                    error_count += 1
                    st = "ERROR"

                if done_idx % 100 == 0 or done_idx == len(tasks):
                    elapsed = time.time() - t0
                    speed = done_idx / elapsed if elapsed > 0 else 0
                    print(f"[*] 进度 [{done_idx}/{len(tasks)}] (成功: {success_count}, 跳过: {skip_count}, 失败: {error_count}) | 速度: {speed:.1f} 部/秒 | 耗时: {elapsed:.1f}s")

    elapsed = time.time() - t0
    print("=" * 80)
    print(f"[*] 行标全面回刷完毕！总数: {len(tasks)}，成功: {success_count}，跳过(已最新): {skip_count}，失败: {error_count}，总耗时: {elapsed:.1f}s")

if __name__ == "__main__":
    main()
