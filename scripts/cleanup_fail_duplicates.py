# -*- coding: utf-8 -*-
"""删除失败交付目录中已被成功目录覆盖的旧副本。"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.batch_run import check_catalog_fields  # noqa: E402


def cleanup_fail_duplicates(
    fail_dir: Path,
    success_dir: Path,
    *,
    dry_run: bool = False,
) -> dict[str, list[str]]:
    """若 success 目录已有同名且字段更完整，则删除 fail 副本。"""
    removed: list[str] = []
    kept_no_success: list[str] = []
    kept_both_incomplete: list[str] = []

    if not fail_dir.is_dir():
        return {"removed": removed, "kept_no_success": kept_no_success, "kept_both_incomplete": kept_both_incomplete}

    for d in sorted(fail_dir.iterdir()):
        if not d.is_dir():
            continue
        succ = success_dir / d.name
        if not succ.is_dir():
            kept_no_success.append(d.name)
            continue
        ok_s, data_s, miss_s = check_catalog_fields(succ)
        ok_f, data_f, miss_f = check_catalog_fields(d)
        should_remove = ok_s or (
            len(miss_s) < len(miss_f)
            or (bool(data_s.get("drafter")) and not data_f.get("drafter"))
        )
        if should_remove:
            if not dry_run:
                shutil.rmtree(d)
            removed.append(d.name)
        else:
            kept_both_incomplete.append(d.name)

    return {
        "removed": removed,
        "kept_no_success": kept_no_success,
        "kept_both_incomplete": kept_both_incomplete,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="清理失败目录中已被成功目录覆盖的副本")
    p.add_argument(
        "--fail-dir",
        type=Path,
        default=Path("/mnt/tra_bk/已解析行标文件/失败数据_part_003"),
    )
    p.add_argument(
        "--success-dir",
        type=Path,
        default=Path("/mnt/tra_bk/已解析行标文件/已解析part_003"),
    )
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    result = cleanup_fail_duplicates(args.fail_dir, args.success_dir, dry_run=args.dry_run)
    print(f"removed: {len(result['removed'])}")
    print(f"kept (no success copy): {len(result['kept_no_success'])}")
    print(f"kept (both incomplete): {len(result['kept_both_incomplete'])}")
    if result["removed"]:
        print("removed:")
        for name in result["removed"][:20]:
            print(f"  {name}")
        if len(result["removed"]) > 20:
            print(f"  ... and {len(result['removed']) - 20} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
