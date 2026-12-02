#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/plan_source_alignment_backfill.py

存量标准对齐规划清单生成脚本（批次 E，只读）。
按证据完整度将存量解析产物划分为 4 个层级：
  - Tier 1: 证据完整（具备原生块、坐标与几何事实，可纯离线重算七资产）
  - Tier 2: 文本在、几何缺失（需版面重放或文本层坐标映射）
  - Tier 3: 部分页面失败（仅针对问题页/区域增量复识别）
  - Tier 4: 证据不足或源件不匹配（需人工核查或全篇重新排队解析）
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, Any, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def classify_standard(doc_dir: Path) -> Dict[str, Any]:
    """对单份标准解析产物目录进行证据分级诊断。"""
    res = {
        "doc_id": doc_dir.name,
        "path": str(doc_dir),
        "tier": "TIER_4_INSUFFICIENT_EVIDENCE",
        "action": "needs_investigation",
        "has_meta": False,
        "has_intermediate": False,
        "has_specified_assets": False,
        "source_evidence_version": None,
        "page_count": 0,
        "pages_with_blocks": 0,
        "blocks_count": 0,
        "tables_count": 0,
        "tables_with_bbox": 0,
        "failed_pages": [],
        "blockers": [],
    }

    meta_p = doc_dir / "meta.json"
    if meta_p.exists():
        res["has_meta"] = True

    inter_p = doc_dir / "intermediate.json"
    if not inter_p.exists():
        inter_p = doc_dir / "intermediate_specified.json"

    if not inter_p.exists():
        res["blockers"].append("missing_intermediate_json")
        return res

    res["has_intermediate"] = True
    spec_md = doc_dir / "ocr_text_specified.md"
    res["has_specified_assets"] = spec_md.exists()

    try:
        with open(inter_p, "r", encoding="utf-8") as fp:
            d = json.load(fp)
    except Exception as e:
        res["blockers"].append(f"corrupt_intermediate_json: {e}")
        return res

    res["source_evidence_version"] = d.get("source_evidence_version")
    pages = d.get("pages") or []
    res["page_count"] = len(pages)
    tables = d.get("tables") or []
    res["tables_count"] = len(tables)

    pages_with_blocks = 0
    total_blocks = 0
    failed_pages = []

    for p in pages:
        p_no = p.get("page", 0)
        blks = p.get("blocks") or []
        if blks:
            pages_with_blocks += 1
            total_blocks += len(blks)
        else:
            # 可能是空白页或识别失败页
            failed_pages.append(p_no)

    res["pages_with_blocks"] = pages_with_blocks
    res["blocks_count"] = total_blocks

    tables_with_bbox = 0
    for t in tables:
        if t.get("table_bbox") and t.get("page"):
            tables_with_bbox += 1
    res["tables_with_bbox"] = tables_with_bbox

    # 检查 audit 文件
    audit_p = doc_dir / "ocr_audit.json"
    audit_failed = False
    if audit_p.exists():
        try:
            audit_d = json.loads(audit_p.read_text(encoding="utf-8"))
            if audit_d.get("status") == "failed" and not audit_d.get("override"):
                audit_failed = True
                res["blockers"].append("audit_failed")
        except Exception:
            pass

    # 分级决策
    if pages and pages_with_blocks == len(pages) and total_blocks > 0:
        if failed_pages or audit_failed:
            res["tier"] = "TIER_3_PARTIAL_PAGE_FAILURES"
            res["action"] = "patch_page_ocr"
            res["failed_pages"] = failed_pages
        else:
            res["tier"] = "TIER_1_COMPLETE_EVIDENCE"
            res["action"] = "offline_faithful_rerender"
    elif total_blocks > 0 and pages_with_blocks > 0:
        res["tier"] = "TIER_3_PARTIAL_PAGE_FAILURES"
        res["action"] = "patch_page_ocr"
        res["failed_pages"] = failed_pages
    elif d.get("sections") or d.get("raw_text") or (doc_dir / "ocr_text.md").exists():
        res["tier"] = "TIER_2_TEXT_WITHOUT_GEOMETRY"
        res["action"] = "layout_replay_needed"
    else:
        res["tier"] = "TIER_4_INSUFFICIENT_EVIDENCE"
        res["action"] = "needs_full_reparse"

    return res


def scan_targets(target_paths: List[str]) -> List[Path]:
    """收集待扫描的标准目录列表。"""
    dirs = []
    for tp in target_paths:
        p = Path(tp)
        if not p.exists():
            continue
        if (p / "intermediate.json").exists() or (p / "intermediate_specified.json").exists():
            dirs.append(p)
        elif p.is_dir():
            for child in p.iterdir():
                if child.is_dir() and not child.name.startswith("."):
                    if (child / "intermediate.json").exists() or (child / "intermediate_specified.json").exists():
                        dirs.append(child)
                    else:
                        # 尝试子分桶遍历
                        for sub in child.iterdir():
                            if sub.is_dir() and ((sub / "intermediate.json").exists() or (sub / "intermediate_specified.json").exists()):
                                dirs.append(sub)
    return sorted(list(set(dirs)))


def main():
    parser = argparse.ArgumentParser(description="存量标准源对齐分级规划生成工具（批次 E，只读）")
    parser.add_argument("targets", nargs="+", help="待扫描的目录或标准产物路径")
    parser.add_argument("--output-json", default="source_alignment_backfill_plan.json", help="输出 JSON 清单路径")
    parser.add_argument("--output-md", default="source_alignment_backfill_plan.md", help="输出 Markdown 摘要路径")
    parser.add_argument("--limit", type=int, default=0, help="最多扫描数量（0为不限制）")
    args = parser.parse_args()

    doc_dirs = scan_targets(args.targets)
    if args.limit > 0:
        doc_dirs = doc_dirs[: args.limit]

    print(f"[*] 找到 {len(doc_dirs)} 份解析产物目录，正在逐份进行证据分级检查...")

    records = []
    tier_counts = Counter()

    for d in doc_dirs:
        info = classify_standard(d)
        records.append(info)
        tier_counts[info["tier"]] += 1

    summary = {
        "total_scanned": len(records),
        "tier_summary": dict(tier_counts),
        "items": records,
    }

    # 写入 JSON
    with open(args.output_json, "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=2)
    print(f"[✓] 规划清单已写入: {args.output_json}")

    # 生成 Markdown 摘要
    md_lines = [
        "# 存量标准源对齐回刷分级规划报告",
        "",
        f"- **扫描总数**: {len(records)}",
        f"- **Tier 1 (证据完整，可离线重算)**: {tier_counts.get('TIER_1_COMPLETE_EVIDENCE', 0)}",
        f"- **Tier 2 (文本在、几何缺失，需版面重放)**: {tier_counts.get('TIER_2_TEXT_WITHOUT_GEOMETRY', 0)}",
        f"- **Tier 3 (部分页面失败，需增量补扫)**: {tier_counts.get('TIER_3_PARTIAL_PAGE_FAILURES', 0)}",
        f"- **Tier 4 (证据不足，需人工/整篇复析)**: {tier_counts.get('TIER_4_INSUFFICIENT_EVIDENCE', 0)}",
        "",
        "## 抽样前 50 部清单",
        "",
        "| 标准/目录 | 等级 | 建议动作 | 页数 | 块数 | 表数 | 阻断说明 |",
        "|---|---|---|---|---|---|---|",
    ]

    for item in records[:50]:
        blocker_str = ",".join(item["blockers"]) if item["blockers"] else "无"
        md_lines.append(
            f"| `{item['doc_id']}` | {item['tier']} | `{item['action']}` | {item['page_count']} | {item['blocks_count']} | {item['tables_count']} | {blocker_str} |"
        )

    with open(args.output_md, "w", encoding="utf-8") as fp:
        fp.write("\n".join(md_lines) + "\n")
    print(f"[✓] Markdown 报告已写入: {args.output_md}")


if __name__ == "__main__":
    main()
