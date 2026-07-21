# -*- coding: utf-8 -*-
"""将失败目录中五字段已齐全、但尚未进入成功目录的条目迁出。"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.batch_run import (  # noqa: E402
    check_catalog_fields,
    deliver_md_json,
    list_pdfs,
)


def migrate_fail_complete(
    fail_dir: Path,
    success_dir: Path,
    pdf_dir: Path,
    *,
    dry_run: bool = False,
) -> dict[str, list[str]]:
    pdfs_by_stem = {p.stem: p for p in list_pdfs(pdf_dir, recursive=False)}
    migrated: list[str] = []
    removed_dup: list[str] = []
    skipped: list[str] = []

    for d in sorted(fail_dir.iterdir()):
        if not d.is_dir():
            continue
        ok, _data, missing = check_catalog_fields(d)
        if not ok:
            skipped.append(f"{d.name} (missing:{','.join(missing)})")
            continue

        succ = success_dir / d.name
        if succ.is_dir():
            if not dry_run:
                shutil.rmtree(d)
            removed_dup.append(d.name)
            continue

        pdf = pdfs_by_stem.get(d.name)
        if pdf is None:
            skipped.append(f"{d.name} (no matching pdf)")
            continue

        if not dry_run:
            deliver_md_json(d, pdf, success_dir)
            shutil.rmtree(d)
        migrated.append(d.name)

    return {"migrated": migrated, "removed_dup": removed_dup, "skipped": skipped}


def main() -> int:
    p = argparse.ArgumentParser(description="迁移失败目录中五字段齐全的条目到成功目录")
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
    p.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("/mnt/tra_bk/行标文件/需解析行标_part003"),
    )
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    result = migrate_fail_complete(
        args.fail_dir, args.success_dir, args.pdf_dir, dry_run=args.dry_run
    )
    print(f"migrated: {len(result['migrated'])}")
    print(f"removed_dup (success already had): {len(result['removed_dup'])}")
    print(f"skipped: {len(result['skipped'])}")
    for name in result["migrated"][:15]:
        print(f"  + {name}")
    if len(result["migrated"]) > 15:
        print(f"  ... and {len(result['migrated']) - 15} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
