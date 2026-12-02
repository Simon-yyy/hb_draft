# -*- coding: utf-8 -*-
"""
corelib/asset_publication.py

规范化产物发布层：manifest 校验、仅替换 *_specified、原子写入与摘要对账。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from corelib.standard_naming import (
    StandardIdentity,
    parse_standard_identity,
    recover_identity_from_directory,
)

SPECIFIED_ASSET_NAMES = (
    "intermediate_specified.json",
    "ocr_text_specified.md",
    "tables_specified.md",
    "indicators_specified.json",
    "extracted_specified.md",
    "compliance_report_specified.json",
    "体检报告_specified.md",
)

DEFAULT_SOURCE_ROOT = "/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标"
DEFAULT_TARGET_ROOT = "/mnt/std_bk/标准文件解析/国标文件_已纠正"

_BAD_TITLE_KEYWORDS = (
    "中华人民共和国", "中华人民共和", "中华人民共和国国家标准",
    "国家标准", "中国国家标准", "行业标准", "封面",
)


def resolve_identity_for_source(source_dir: str) -> Tuple[Optional[StandardIdentity], str]:
    """按《标准目录命名规范》从源目录/中间件解析规范身份。

    返回 (identity, fail_reason)；成功时 fail_reason 为空。
    """
    p = Path(source_dir)
    if not p.is_dir():
        return None, "source_dir_not_found"

    # 1) 目录名直接解析（兼容 GB_T 1603 / GB_T_1603 / GB 18265 等脏名）
    ident = parse_standard_identity(p.name)
    if ident.is_valid and ident.folder_title:
        return ident, ""

    # 2) 目录内省（ocr_text_specified / 源 PDF 名）
    recovered = recover_identity_from_directory(p)
    if recovered is not None and recovered.is_valid and recovered.folder_title:
        return recovered, ""

    # 3) 原始 intermediate.json meta + 目录题名兜底
    inter = p / "intermediate.json"
    dir_title = ""
    parts = p.name.split(" ", 1)
    if len(parts) > 1:
        dir_title = parts[1].strip()

    if inter.is_file() and inter.stat().st_size > 0:
        try:
            meta = (json.loads(inter.read_text(encoding="utf-8")).get("meta") or {})
            sn = str(meta.get("standard_number") or "").strip()
            meta_title = str(meta.get("title") or "").strip()
            if any(bad in meta_title for bad in _BAD_TITLE_KEYWORDS):
                meta_title = ""
            hint = meta_title or dir_title
            if sn:
                cand = f"{sn} {hint}".strip() if hint else sn
                ident3 = parse_standard_identity(cand, hint_title=hint)
                if ident3.is_valid and ident3.folder_title:
                    return ident3, ""
                if ident3.std_id and hint:
                    # 强制用目录题名补全
                    ident4 = parse_standard_identity(f"{ident3.std_id} {hint}", hint_title=hint)
                    if ident4.is_valid and ident4.folder_title:
                        return ident4, ""
        except Exception as e:
            return None, f"intermediate_meta_unreadable:{e}"

    # 4) 目录名可解析出 std_id 但缺题名/有冲突
    if ident.std_id:
        if dir_title and not ident.folder_title:
            ident5 = parse_standard_identity(f"{ident.std_id} {dir_title}", hint_title=dir_title)
            if ident5.is_valid and ident5.folder_title:
                return ident5, ""
        reason = "identity_conflicts:" + ",".join(ident.conflicts) if ident.conflicts else "identity_incomplete"
        return None, reason

    return None, "identity_unresolved"


def sha256_file(path: str, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_specified_name(name: str) -> bool:
    return "_specified." in name or name.endswith("_specified.md") or name.endswith("_specified.json")


def validate_roots(source_root: str, target_root: str, staging_root: Optional[str] = None) -> None:
    src = os.path.realpath(source_root)
    tgt = os.path.realpath(target_root)
    if src == tgt:
        raise ValueError("source-root 与 target-root 不得相同")
    if staging_root:
        stg = os.path.realpath(staging_root)
        if stg in (src, tgt):
            raise ValueError("staging-root 不得与 source-root / target-root 相同")
    tgt_name = os.path.basename(tgt.rstrip("/\\"))
    if tgt_name != "国标文件_已纠正":
        raise ValueError(
            f"target-root 必须指向「国标文件_已纠正」，当前 basename={tgt_name!r}"
        )
    if not os.path.isdir(src):
        raise FileNotFoundError(f"source-root 不存在: {source_root}")
    if not os.path.isdir(tgt):
        raise FileNotFoundError(f"target-root 不存在: {target_root}")


def load_manifest(manifest_path: str) -> Dict[str, Any]:
    with open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or "items" not in data:
        raise ValueError("manifest 必须是含 items 列表的 JSON 对象")
    if not isinstance(data["items"], list):
        raise ValueError("manifest.items 必须为列表")
    return data


def save_manifest(manifest_path: str, data: Dict[str, Any]) -> None:
    parent = os.path.dirname(manifest_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = manifest_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, manifest_path)


def build_same_name_manifest(
    source_root: str,
    target_root: str,
    dir_names: List[str],
    batch_id: Optional[str] = None,
) -> Dict[str, Any]:
    """为已知源目录构建「规范 folder_name」目标映射清单。

    - source_dir 保持源库真实路径（可脏名）
    - dir_name / target_dir 使用命名规范 folder_name（如 GB_T_1603-2025 题名）
    - 同 folder_name 多源冲突标记为 target_collision，不进入可发布集
    """
    batch_id = batch_id or time.strftime("batch-%Y%m%d-%H%M%S")
    items: List[Dict[str, Any]] = []
    folder_owners: Dict[str, List[int]] = {}

    for name in dir_names:
        src = os.path.join(source_root, name)
        inter = os.path.join(src, "intermediate.json")
        status = "unique_match"
        reason = ""
        sha = ""
        std_id = ""
        std_no = ""
        title_zh = ""
        folder_name = ""
        target_dir = ""

        if not os.path.isdir(src):
            status = "source_missing"
            reason = "source_dir_not_found"
        elif not os.path.isfile(inter) or os.path.getsize(inter) == 0:
            status = "raw_intermediate_missing"
            reason = "missing_or_empty_intermediate.json"
        else:
            try:
                sha = sha256_file(inter)
            except OSError as e:
                status = "raw_intermediate_unreadable"
                reason = str(e)

        if status == "unique_match":
            ident, fail = resolve_identity_for_source(src)
            if ident is None:
                status = "identity_unresolved"
                reason = fail or "identity_unresolved"
            else:
                std_id = ident.std_id
                std_no = ident.std_no
                title_zh = ident.folder_title or ident.title_zh
                folder_name = ident.folder_name
                target_dir = os.path.join(target_root, folder_name)
                if ident.conflicts:
                    status = "identity_conflict"
                    reason = ",".join(ident.conflicts)

        item = {
            "source_dir": src,
            "source_dir_name": name,
            "target_dir": target_dir,
            "dir_name": folder_name or name,  # 暂存/发布相对名 = 规范 folder_name
            "folder_name": folder_name,
            "std_id": std_id,
            "std_no": std_no,
            "title_zh": title_zh,
            "status": status,
            "conflict_reason": reason,
            "intermediate_sha256": sha,
        }
        items.append(item)
        if folder_name and status == "unique_match":
            key = folder_name.casefold()
            folder_owners.setdefault(key, []).append(len(items) - 1)

    # 目标规范名碰撞隔离
    for idxs in folder_owners.values():
        if len(idxs) <= 1:
            continue
        owners = [items[i]["source_dir_name"] for i in idxs]
        for i in idxs:
            items[i]["status"] = "target_collision"
            items[i]["conflict_reason"] = "folder_name_collision:" + " | ".join(owners)

    return {
        "batch_id": batch_id,
        "source_root": source_root,
        "target_root": target_root,
        "naming_spec": "标准目录命名规范 v1.1",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
    }


def publishable_items(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [it for it in manifest.get("items", []) if it.get("status") == "unique_match"]


def atomic_replace_file(src_file: str, dst_file: str) -> str:
    """写临时文件后 os.replace；返回目标文件 sha256。"""
    if not is_specified_name(os.path.basename(dst_file)):
        raise ValueError(f"拒绝发布非 _specified 文件: {dst_file}")
    parent = os.path.dirname(dst_file)
    os.makedirs(parent, exist_ok=True)
    tmp = dst_file + f".{os.getpid()}.publishing"
    try:
        with open(src_file, "rb") as sf, open(tmp, "wb") as df:
            shutil.copyfileobj(sf, df)
            df.flush()
            os.fsync(df.fileno())
        # 轻量校验
        name = os.path.basename(dst_file)
        if name.endswith(".json"):
            with open(tmp, "r", encoding="utf-8") as f:
                json.load(f)
        else:
            if os.path.getsize(tmp) <= 0:
                raise ValueError(f"空 Markdown: {src_file}")
        os.replace(tmp, dst_file)
        return sha256_file(dst_file)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def backup_existing_specified(target_dir: str, backup_dir: str) -> List[Dict[str, str]]:
    """备份目标目录中将被覆盖的 _specified 文件。"""
    records: List[Dict[str, str]] = []
    if not os.path.isdir(target_dir):
        return records
    os.makedirs(backup_dir, exist_ok=True)
    for name in os.listdir(target_dir):
        if not is_specified_name(name):
            continue
        src = os.path.join(target_dir, name)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(backup_dir, name)
        shutil.copy2(src, dst)
        records.append({
            "name": name,
            "sha256": sha256_file(dst),
            "backup_path": dst,
        })
    return records


def publish_one_item(
    item: Dict[str, Any],
    staging_root: str,
    backup_root: Optional[str] = None,
    overwrite_specified: bool = True,
) -> Dict[str, Any]:
    """将暂存区一本标准的 _specified 资产发布到目标目录。"""
    dir_name = item["dir_name"]
    staging_dir = os.path.join(staging_root, dir_name)
    target_dir = item["target_dir"]
    result: Dict[str, Any] = {
        "dir_name": dir_name,
        "status": "fail",
        "published": [],
        "skipped": [],
        "backup": [],
        "error": None,
    }
    if not os.path.isdir(staging_dir):
        result["error"] = "staging_dir_missing"
        return result

    staged = [
        f for f in os.listdir(staging_dir)
        if os.path.isfile(os.path.join(staging_dir, f)) and is_specified_name(f)
    ]
    if not staged:
        result["error"] = "no_specified_in_staging"
        return result

    # 拒绝暂存区混入无后缀原始文件名（同名但无 _specified）
    for f in os.listdir(staging_dir):
        fp = os.path.join(staging_dir, f)
        if os.path.isfile(fp) and not is_specified_name(f):
            result["error"] = f"non_specified_in_staging:{f}"
            return result

    try:
        if backup_root:
            bdir = os.path.join(backup_root, dir_name)
            result["backup"] = backup_existing_specified(target_dir, bdir)

        os.makedirs(target_dir, exist_ok=True)
        for name in staged:
            src_f = os.path.join(staging_dir, name)
            dst_f = os.path.join(target_dir, name)
            if (not overwrite_specified) and os.path.exists(dst_f):
                result["skipped"].append(name)
                continue
            digest = atomic_replace_file(src_f, dst_f)
            result["published"].append({"name": name, "sha256": digest})

        # 写成功标记
        marker = {
            "dir_name": dir_name,
            "folder_name": item.get("folder_name") or dir_name,
            "std_id": item.get("std_id"),
            "std_no": item.get("std_no"),
            "source_dir": item.get("source_dir"),
            "source_dir_name": item.get("source_dir_name"),
            "intermediate_sha256": item.get("intermediate_sha256"),
            "published_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": result["published"],
        }
        marker_path = os.path.join(target_dir, ".gb_regeneration_published.json")
        tmp = marker_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(marker, f, ensure_ascii=False, indent=2)
        os.replace(tmp, marker_path)
        result["status"] = "ok"
    except Exception as e:
        result["error"] = str(e)
        result["status"] = "fail"
    return result


def publish_from_manifest(
    manifest: Dict[str, Any],
    staging_root: str,
    backup_root: Optional[str] = None,
    overwrite_specified: bool = True,
    workers: int = 8,
) -> Dict[str, Any]:
    """按 manifest 串行/受控发布（默认串行更稳妥；workers 仅保留接口）。"""
    del workers  # CIFS 下默认串行，避免会话踩踏
    items = publishable_items(manifest)
    summary = {
        "total": len(items),
        "ok": 0,
        "fail": 0,
        "results": [],
    }
    for it in items:
        r = publish_one_item(
            it,
            staging_root=staging_root,
            backup_root=backup_root,
            overwrite_specified=overwrite_specified,
        )
        summary["results"].append(r)
        if r["status"] == "ok":
            summary["ok"] += 1
        else:
            summary["fail"] += 1
    return summary
