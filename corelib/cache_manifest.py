# -*- coding: utf-8 -*-
"""
corelib/cache_manifest.py

缓存清单与版本隔离模块 (Cache Manifest & Invalidation):
解决 CR-01: 缓存不绑定源文件和处理版本。
1. 计算源文件 SHA-256 及处理配置摘要；
2. 记录与核验 pages/cache_manifest.json；
3. 参数或源文件变更时，安全失效/隔离旧缓存，杜绝跨源/跨版本混用；
4. 相同配置与源文件时支持断点续跑。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from typing import Any, Dict, Optional, Tuple


def compute_file_sha256(file_path: str, block_size: int = 65536) -> str:
    """流式计算文件 SHA-256 摘要。文件不存在或无法读取时返回空字符串。"""
    if not file_path or not os.path.exists(file_path) or not os.path.isfile(file_path):
        return ""
    hasher = hashlib.sha256()
    try:
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(block_size), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except (OSError, PermissionError):
        return ""


def compute_dir_weights_sha256(dir_path: str) -> str:
    """计算模型目录中主要权重与配置文件的联合哈希 (S-04)。"""
    if not dir_path or not os.path.exists(dir_path):
        return ""
    if os.path.isfile(dir_path):
        return compute_file_sha256(dir_path)
    hasher = hashlib.sha256()
    target_files = []
    for root, _, files in os.walk(dir_path):
        for f in sorted(files):
            if any(f.endswith(ext) for ext in (".pdparams", ".pdiparams", ".json", ".onnx", ".bin", ".safetensors", ".yml", ".yaml")):
                target_files.append(os.path.join(root, f))
    for fp in sorted(target_files):
        rel = os.path.relpath(fp, dir_path)
        hasher.update(rel.encode("utf-8"))
        try:
            with open(fp, "rb") as bf:
                chunk = bf.read(65536)
                hasher.update(chunk)
                sz = os.path.getsize(fp)
                hasher.update(str(sz).encode("utf-8"))
        except OSError:
            pass
    return hasher.hexdigest()


def build_config_signature(
    source_sha256: str,
    *,
    engine: str = "paddle",
    model: Optional[str] = None,
    dpi: int = 180,
    fallback_dpi: int = 260,
    rm_watermark: bool = True,
    schema_version: str = "2.0",
    formula_mode: str = "off",
    formula_model_dir: Optional[str] = None,
    adapter_version: str = "1.0",
    table_rules_version: str = "1.0",
    quality_rules_version: str = "1.0",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """生成标准化配置签名字典。包含缩心扫描裁切等坐标变换与识别参数 (V-06, 方案阶段1)。"""
    inset_enabled = (os.environ.get("OCR_INSET_CROP") or "1").strip().lower() not in {"0", "false", "no", "off"}
    formula_weights_hash = compute_dir_weights_sha256(formula_model_dir) if formula_model_dir else ""
    model_weights_hash = compute_dir_weights_sha256(model) if model else ""
    cfg = {
        "source_sha256": source_sha256,
        "engine": engine or "paddle",
        "model": model or "",
        "model_weights_hash": model_weights_hash,
        "dpi": int(dpi),
        "fallback_dpi": int(fallback_dpi),
        "rm_watermark": bool(rm_watermark),
        "schema_version": schema_version,
        "ocr_inset_crop": inset_enabled,
        "formula_mode": str(formula_mode or "off"),
        "formula_model_dir": str(formula_model_dir or ""),
        "formula_weights_hash": formula_weights_hash,
        "adapter_version": str(adapter_version or "1.0"),
        "table_rules_version": str(table_rules_version or "1.0"),
        "quality_rules_version": str(quality_rules_version or "1.0"),
    }
    if extra:
        cfg["extra"] = extra

    blob = json.dumps(cfg, sort_keys=True, ensure_ascii=True)
    cfg_hash = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    return {
        "config": cfg,
        "config_hash": cfg_hash,
    }


def load_cache_manifest(pages_dir: str) -> Optional[Dict[str, Any]]:
    """读取 pages/cache_manifest.json。不存在或损坏时返回 None。"""
    manifest_path = os.path.join(pages_dir, "cache_manifest.json")
    if not os.path.exists(manifest_path):
        return None
    try:
        with open(manifest_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "config_hash" in data:
            return data
    except Exception:
        pass
    return None


def save_cache_manifest(pages_dir: str, manifest: Dict[str, Any]) -> str:
    """保存 cache_manifest.json 到 pages 目录（原子文件替换）。"""
    os.makedirs(pages_dir, exist_ok=True)
    manifest_path = os.path.join(pages_dir, "cache_manifest.json")
    tmp_path = manifest_path + f".tmp.{os.getpid()}_{int(time.time()*1000)}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, manifest_path)
    return manifest_path


def validate_and_sync_cache(
    pages_dir: str,
    expected_signature: Dict[str, Any],
    *,
    isolate_on_mismatch: bool = True,
) -> Tuple[bool, str]:
    """
    核验当前缓存与期望配置：
    - 若 manifest 存在且 config_hash 一致 -> 返回 (True, "valid")；
    - 若不存在或 config_hash 不一致：
      - 若 isolate_on_mismatch=True，将已有的旧 page_XXXX.json 隔离或清理，防止被旧代码静默加载；
      - 重新初始化并写入新的 cache_manifest.json；
      - 返回 (False, "invalidated" 或 "created")。
    """
    os.makedirs(pages_dir, exist_ok=True)
    existing = load_cache_manifest(pages_dir)
    exp_hash = expected_signature.get("config_hash", "")

    if existing and existing.get("config_hash") == exp_hash:
        return True, "valid"

    # 配置不匹配或首次创建：处理旧缓存文件
    reason = "manifest_missing" if not existing else "config_mismatch"
    if isolate_on_mismatch:
        _isolate_stale_pages(pages_dir)

    new_manifest = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "config": expected_signature.get("config", {}),
        "config_hash": exp_hash,
        "pages": {},
    }
    save_cache_manifest(pages_dir, new_manifest)
    return False, reason


def _isolate_stale_pages(pages_dir: str) -> None:
    """隔离或清理与当前配置不匹配的旧逐页 json 缓存与派生图像。"""
    stale_files = []
    try:
        for fname in os.listdir(pages_dir):
            if fname.startswith("page_") and fname.endswith(".json"):
                stale_files.append(fname)
    except OSError:
        return

    # 清除派生 clean 与 ocr_input 图像，确保与新配置对齐
    for sname in ("clean", "ocr_input"):
        sdir = os.path.join(pages_dir, sname)
        if os.path.exists(sdir):
            try:
                shutil.rmtree(sdir)
            except OSError:
                pass

    if not stale_files:
        return

    # 创建备份隔离目录
    stale_backup_dir = os.path.join(pages_dir, f".stale_cache_{int(time.time()*1000)}")
    os.makedirs(stale_backup_dir, exist_ok=True)
    for fname in stale_files:
        src = os.path.join(pages_dir, fname)
        dst = os.path.join(stale_backup_dir, fname)
        try:
            shutil.move(src, dst)
        except OSError:
            try:
                os.remove(src)
            except OSError:
                pass


def update_page_cache_status(
    pages_dir: str,
    page_no: int,
    status: str = "ok",
    extra: Optional[Dict[str, Any]] = None,
) -> None:
    """更新单页在清单中的完成状态（加文件排他锁保证多线程/多进程并发安全）。"""
    import fcntl

    os.makedirs(pages_dir, exist_ok=True)
    lock_path = os.path.join(pages_dir, ".cache_manifest.lock")
    try:
        with open(lock_path, "w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                manifest = load_cache_manifest(pages_dir)
                if not manifest:
                    return
                pages_map = manifest.setdefault("pages", {})
                entry = {
                    "status": status,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
                if extra:
                    entry.update(extra)
                pages_map[str(page_no)] = entry
                save_cache_manifest(pages_dir, manifest)
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
    except Exception:
        # 兜底：若锁机制不可用，执行普通更新
        manifest = load_cache_manifest(pages_dir)
        if not manifest:
            return
        pages_map = manifest.setdefault("pages", {})
        entry = {
            "status": status,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if extra:
            entry.update(extra)
        pages_map[str(page_no)] = entry
        save_cache_manifest(pages_dir, manifest)
