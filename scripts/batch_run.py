# -*- coding: utf-8 -*-
"""批量体检：扫描目录下全部 PDF，逐个跑 run_all，支持断点续传。

断点续传层级：
  1) 文档级：已成功的 doc 跳过（检查点 + 工作目录产物）
  2) 阶段级：OCR 已完成但 stage2 未完成 → 只补跑 stage2
  3) 页级：parse.py 对已有 pages/page_XXXX.json 自动跳过（无需额外参数）

交付约定（输入在「行标文件/需解析行标_partX」时）：
  成功 → 已解析行标文件/已解析part_X/<PDF同名>/（仅 .md/.json）
  失败 → 已解析行标文件/失败数据_part_X/<PDF同名>/
  中间工作/检查点/清单 → 行标解析工作区/（与交付根同级，不混入 part 目录）

用法：
  python scripts/batch_run.py "Z:\\行标文件\\需解析行标_part003" --no-audit --export-xlsx
  python scripts/batch_run.py "Z:\\行标文件\\需解析行标_part003" --resume          # 默认已开启
  python scripts/batch_run.py "Z:\\行标文件\\需解析行标_part003" --force           # 强制全量重跑
  python scripts/batch_run.py "Z:\\行标文件\\需解析行标_part003" --retry-failed    # 只重试失败项
  python scripts/batch_run.py "..." --include-deferred   # 把此前延后的超大扫描件纳入本轮
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LEGACY_STATE_DIR = ROOT / "output" / "_batch_state"

# 超大扫描件：MediaBox 把像素当点（如 2480×3507），默认延后，避免拖垮整批
DEFAULT_MEGA_SIDE_PT = 2000.0


def make_doc_id(pdf_path: Path) -> str:
    """文件名 → doc_id：优先抽标准编号，否则用净化后的文件名。"""
    name = pdf_path.stem
    name = name.replace(" ", "_").replace("　", "_")
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")

    m = re.match(
        r"^("
        r"(?:GB/T|GB|NB/T|NBT|QX/T|QXT|YY/T|HG/T|QB/T|AQ|DB(?:\d+/)?T?|Q/[A-Za-z0-9]+)"
        r"[\s_\-]*"
        r"\d+(?:[.\-—]\d+)*(?:[\-—_]\d{4})?"
        r")",
        name,
        re.I,
    )
    if m:
        short = re.sub(r"[\s/]+", "_", m.group(1)).strip("_")
        short = re.sub(r"_+", "_", short)
        if short:
            return short[:80]
    return name[:80] or "doc"


# Linux 单路径分量 UTF-8 上限 255；超长 PDF 文件名用 doc_id 作交付目录名
MAX_DELIVER_NAME_BYTES = 200


def _utf8_trim(s: str, max_bytes: int) -> str:
    b = s.encode("utf-8")
    if len(b) <= max_bytes:
        return s
    n = max_bytes
    while n > 0:
        try:
            return b[:n].decode("utf-8")
        except UnicodeDecodeError:
            n -= 1
    return "doc"


def deliver_folder_name(pdf: Path, doc_id: str | None = None, out_dir: Path | None = None) -> str:
    """交付子目录名：优先使用解析出的【标准号 标准中文名称】，过滤机构与前缀噪音，失败时优雅回退。"""
    raw_title = ""
    try:
        from scripts.export_std_catalog import (
            extract_one,
            _is_bad_title,
            _title_from_name,
            _std_code_from_name,
        )
        code = ""
        name = ""
        clean_stem = re.sub(r"-unlocked$", "", pdf.stem, flags=re.I)
        clean_stem = re.sub(r"^[（(][^）)]+[）)]\s*", "", clean_stem)
        file_code = _std_code_from_name(clean_stem)
        stem_title = _title_from_name(clean_stem)

        if out_dir and out_dir.is_dir():
            data = extract_one(out_dir)
            code = str(data.get("std_code") or "").strip()
            name = str(data.get("std_chinesename") or "").strip()

        # 企标 PDF：文件名标准号优先，禁止正文 GB/T、引用方法标准污染目录名
        if clean_stem.upper().startswith("Q") and file_code:
            code = file_code
            if stem_title and not _is_bad_title(stem_title, min_cjk=1):
                name = stem_title

        # 如果正文解析的名称偏短/缺失主词，而文件名提炼的标题更完整，优先更完整名称
        if stem_title and (not name or (len(stem_title) > len(name) and name in stem_title)):
            name = stem_title

        if name and _is_bad_title(name, min_cjk=1):
            name = stem_title if stem_title and not _is_bad_title(stem_title, min_cjk=1) else ""

        if code and name:
            # 彻底清洗开头的各类异构/重复标准号变体（如 G-B∕T 18690.4-2023, GBT, GB/T 等）
            clean_name = re.sub(rf"^{re.escape(code)}\s*", "", name, flags=re.I)
            clean_name = re.sub(
                r"^(?:[A-Za-z0-9\/\s\-—_∕＃#\(\)（）\.]*?\d{3,5}(?:\.\d+)*(?:[\-—_]\d{4})?)\s*",
                "",
                clean_name,
                flags=re.I
            ).strip(" _-—")
            # 再剥一层企标号前缀残留
            if file_code:
                clean_name = re.sub(
                    rf"^{re.escape(file_code)}\s*", "", clean_name, flags=re.I
                ).strip(" _-—")
            if clean_name:
                raw_title = f"{code} {clean_name}"
            else:
                raw_title = f"{code} {name}"
        elif code:
            raw_title = code
        elif name:
            raw_title = name
    except Exception:
        pass

    if not raw_title:
        # 清洗 PDF 原文件名作为默认回退
        raw_title = re.sub(r"-unlocked$", "", pdf.stem, flags=re.I)
        raw_title = re.sub(r"^[（(][^）)]+[）)]\s*", "", raw_title)

    cleaned = re.sub(r'[\/\\:\*\?"<>\|]+', '_', raw_title).strip()
    cleaned = re.sub(r'\s+', ' ', cleaned)
    if len(cleaned.encode("utf-8")) <= MAX_DELIVER_NAME_BYTES:
        return cleaned
    d = doc_id or make_doc_id(pdf)
    return _utf8_trim(d, MAX_DELIVER_NAME_BYTES)


def resolve_existing_deliver_dir(
    parent: Path | None,
    pdf: Path,
    doc_id: str | None = None,
) -> Path | None:
    """查找已存在的交付目录（兼容 stem 与 doc_id 两种命名）。"""
    if parent is None:
        return None
    seen: set[str] = set()
    for name in (pdf.stem, deliver_folder_name(pdf, doc_id)):
        if name in seen:
            continue
        seen.add(name)
        cand = parent / name
        try:
            if cand.is_dir() and (
                (cand / "ocr_text.md").exists() or (cand / "intermediate.json").exists()
            ):
                return cand
        except OSError:
            continue
    return None


def list_pdfs(input_dir: Path, *, recursive: bool) -> list[Path]:
    pattern = "**/*.pdf" if recursive else "*.pdf"
    files = sorted(input_dir.glob(pattern), key=lambda p: p.name.lower())
    seen = set()
    out = []
    for p in files:
        key = str(p.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def probe_mega_scan(pdf_path: Path, *, side_pt: float = DEFAULT_MEGA_SIDE_PT) -> dict | None:
    """若抽样页 MediaBox 最长边 ≥ side_pt，视为超大扫描件，返回画像；否则 None。"""
    try:
        import fitz
    except Exception:
        return None
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        return {"error": str(e), "max_side_pt": 0.0, "pages": 0}
    try:
        n = len(doc)
        max_side = 0.0
        for i in range(min(3, n)):
            r = doc[i].rect
            max_side = max(max_side, float(r.width), float(r.height))
        size_mb = pdf_path.stat().st_size / (1024 * 1024)
        if max_side < float(side_pt):
            return None
        return {
            "max_side_pt": round(max_side, 1),
            "pages": n,
            "size_mb": round(size_mb, 1),
            "threshold_pt": float(side_pt),
        }
    finally:
        doc.close()


def write_deferred_manifest(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "count": len(rows),
                "items": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    txt = path.with_suffix(".txt")
    lines = [
        f"# deferred mega-scan PDFs  count={len(rows)}  {datetime.now().isoformat(timespec='seconds')}",
        "# pdf\\tpages\\tmax_side_pt\\tsize_mb\\tdoc_id",
    ]
    for r in rows:
        lines.append(
            f"{r.get('pdf','')}\t{r.get('pages','')}\t{r.get('max_side_pt','')}\t"
            f"{r.get('size_mb','')}\t{r.get('doc_id','')}"
        )
    txt.write_text("\n".join(lines) + "\n", encoding="utf-8")


def derive_deferred_mega_dir(deliver_root: Path) -> Path:
    """交付根下统一目录：延后处理_超大扫描（各 part 共用，不按 part 再建子目录）。"""
    return deliver_root / "延后处理_超大扫描"


def stage_deferred_pdfs(rows: list[dict], dest_dir: Path) -> list[str]:
    """把延后超大件 PDF 拷到 dest_dir（按原文件名）。返回已拷贝文件名。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for r in rows:
        src = Path(str(r.get("pdf") or ""))
        if not src.is_file():
            print(f"[deferred][warn] 源 PDF 不存在: {src}", flush=True)
            continue
        dst = dest_dir / src.name
        try:
            if dst.exists() and dst.stat().st_size == src.stat().st_size:
                copied.append(src.name)
                continue
            if dst.exists():
                print(
                    f"[deferred][warn] 同名已存在且大小不同，覆盖: {dst.name}",
                    flush=True,
                )
            shutil.copy2(src, dst)
            copied.append(src.name)
        except OSError as e:
            print(f"[deferred][warn] 拷贝失败 {src.name}: {e}", flush=True)
    return copied


def _state_filename(input_dir: Path) -> str:
    key = str(input_dir.resolve()).lower().encode("utf-8", errors="ignore")
    digest = hashlib.md5(key).hexdigest()[:12]
    safe = re.sub(r"[^\w\-]+", "_", input_dir.name)[:40] or "batch"
    return f"{safe}_{digest}.json"


def _state_path(input_dir: Path, state_dir: Path | None = None) -> Path:
    base = state_dir if state_dir is not None else LEGACY_STATE_DIR
    return base / _state_filename(input_dir)


def default_aux_root(deliver_root: Path) -> Path:
    """交付根旁的辅助工作区：放 _work / 检查点 / 清单，不污染仅含 part 的交付目录。"""
    name_str = str(deliver_root)
    if "企标" in name_str or "qibiao" in name_str.lower():
        aux_name = "企标解析工作区"
    elif "国标" in name_str or "guobiao" in name_str.lower() or "gb" in name_str.lower():
        aux_name = "国标解析工作区"
    elif "行标" in name_str or "hangbiao" in name_str.lower():
        aux_name = "行标解析工作区"
    else:
        aux_name = "标准解析工作区"
    return deliver_root.parent / aux_name


def resolve_output_root(
    *,
    explicit: str,
    deliver_root: Path | None,
    deliver_part_dir: Path | None,
) -> Path:
    """批量工作根目录：默认「行标解析工作区/_work/<part>/」，不写交付根、不写项目 output/。"""
    if explicit:
        return Path(explicit)
    if deliver_root is not None and deliver_part_dir is not None:
        return default_aux_root(deliver_root) / "_work" / deliver_part_dir.name
    return ROOT / "output"


def resolve_out_dir(
    doc_id: str,
    output_root: Path,
    *,
    legacy_roots: list[Path] | None = None,
) -> Path:
    """优先新工作根；兼容项目 output/ 与旧版「已解析行标文件/_work」遗留目录。"""
    primary = output_root / doc_id
    if primary.exists():
        return primary
    for root in legacy_roots or []:
        cand = root / doc_id
        if cand.exists():
            return cand
    legacy = ROOT / "output" / doc_id
    if output_root.resolve() != (ROOT / "output").resolve() and legacy.exists():
        return legacy
    return primary


def cleanup_after_deliver(out_dir: Path, output_root: Path) -> None:
    """交付后：删掉 pages/ 大图；若仍在项目 output/ 下则整目录删掉，避免污染仓库目录。"""
    if not out_dir.is_dir():
        return
    pages = out_dir / "pages"
    if pages.is_dir():
        shutil.rmtree(pages, ignore_errors=True)
    try:
        under_project = out_dir.resolve().is_relative_to((ROOT / "output").resolve())
    except AttributeError:
        under_project = str(out_dir.resolve()).startswith(str((ROOT / "output").resolve()))
    try:
        under_work = out_dir.resolve().is_relative_to(output_root.resolve())
    except AttributeError:
        under_work = str(out_dir.resolve()).startswith(str(output_root.resolve()))
    if under_project and not under_work:
        shutil.rmtree(out_dir, ignore_errors=True)


def load_checkpoint(path: Path) -> dict:
    if not path.exists():
        return {
            "version": 1,
            "input_dir": "",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "updated_at": "",
            "items": {},
        }
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "version": 1,
            "input_dir": "",
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "updated_at": "",
            "items": {},
        }


def save_checkpoint(path: Path, state: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    state["updated_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def stage1_done(out_dir: Path) -> bool:
    return (out_dir / "intermediate.json").exists() and (out_dir / "ocr_text.md").exists()


def stage2_done(out_dir: Path) -> bool:
    # 体检报告 + 合规结果即可视为 stage2 完成（指标可为 0 条）
    return (out_dir / "compliance_report.json").exists() and (out_dir / "体检报告.md").exists()


def pipeline_done(out_dir: Path, stage: str) -> bool:
    if stage == "1":
        return stage1_done(out_dir)
    if stage == "2":
        return stage2_done(out_dir)
    return stage1_done(out_dir) and stage2_done(out_dir)


def decide_action(out_dir: Path, stage: str, *, resume: bool, force: bool,
                  retry_failed: bool, ck_status: str) -> str:
    """返回: skip | run | stage2_only | force_run"""
    # 进程崩溃后残留的 running/queued/interrupted 一律不当成功，按磁盘产物重判
    if ck_status in ("running", "queued", "interrupted"):
        ck_status = ""
    if ck_status == "deferred":
        # 延后项默认不当成功；是否本轮跑由调用方在入队前决定
        ck_status = ""
    if force:
        return "force_run"
    if retry_failed:
        if ck_status in ("fail", "field_fail") or (out_dir.exists() and not pipeline_done(out_dir, stage)):
            if stage in ("all", "2") and stage1_done(out_dir) and not stage2_done(out_dir):
                return "stage2_only"
            return "run"
        if pipeline_done(out_dir, stage) or ck_status == "ok":
            return "skip"
        return "run"
    if not resume:
        return "run"
    # resume 默认路径
    if pipeline_done(out_dir, stage) or ck_status == "ok":
        # 磁盘产物优先；若检查点说 ok 但产物缺失则重跑
        if pipeline_done(out_dir, stage):
            return "skip"
    if stage in ("all", "2") and stage1_done(out_dir) and not stage2_done(out_dir):
        return "stage2_only"
    return "run"


def _query_gpu_util(gpu_id: int | None) -> float | None:
    """读单卡 utilization.gpu（百分比）；失败返回 None。"""
    if gpu_id is None:
        return None
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                f"--id={int(gpu_id)}",
                "--query-gpu=utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=3,
        )
        line = (out or "").strip().splitlines()[0].strip()
        return float(line)
    except Exception:
        return None


def _parse_proc_stat(pid: int) -> tuple[int | None, int | None]:
    """返回 (ppid, pgrp)。"""
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as f:
            stat = f.read()
        rparen = stat.rfind(")")
        if rparen < 0:
            return None, None
        fields = stat[rparen + 2 :].split()
        # state, ppid, pgrp, session, ...
        if len(fields) < 3:
            return None, None
        return int(fields[1]), int(fields[2])
    except (OSError, ValueError, IndexError):
        return None, None


def _list_descendant_pids(root_pid: int) -> list[int]:
    """从 /proc 收集 root 的全部子孙 PID（不含 root）。"""
    children_map: dict[int, list[int]] = {}
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            ppid, _ = _parse_proc_stat(pid)
            if ppid is None:
                continue
            children_map.setdefault(ppid, []).append(pid)
    except OSError:
        return []

    out: list[int] = []
    stack = list(children_map.get(root_pid, []))
    seen = {root_pid}
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        out.append(pid)
        stack.extend(children_map.get(pid, []))
    return out


def _list_pgrp_pids(pgid: int) -> list[int]:
    """同一进程组内全部 PID（父死后孤儿仍保留原 pgrp，靠这个才能打到）。"""
    if pgid <= 1:
        return []
    out: list[int] = []
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            _, pgrp = _parse_proc_stat(pid)
            if pgrp == pgid:
                out.append(pid)
    except OSError:
        pass
    return out


def _list_pids_matching_doc(doc_id: str) -> list[int]:
    """cmdline 含 --doc-id <doc_id> 的相关进程（parse/run_all/stage1）。"""
    if not doc_id or len(doc_id) < 3:
        return []
    needle = f"--doc-id {doc_id}"
    out: list[int] = []
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            try:
                raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            except OSError:
                continue
            cmd = raw.replace(b"\x00", b" ").decode("utf-8", errors="replace")
            if needle not in cmd:
                continue
            if not any(k in cmd for k in ("parse.py", "run_all.py", "stage1_ocr")):
                continue
            out.append(pid)
    except OSError:
        pass
    return out


def _signal_pid(pid: int, sig: int) -> None:
    try:
        os.kill(pid, sig)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except OSError:
        return False


def _collect_kill_targets(root: int, doc_id: str) -> set[int]:
    """快照：root + 子孙 + 同 pgrp + 同 doc_id 的 OCR 进程。"""
    targets: set[int] = set()
    if root > 1:
        targets.add(root)
        targets.update(_list_descendant_pids(root))
        _, pgrp = _parse_proc_stat(root)
        # setsid 后会话头的 pgrp 通常 == root；禁止扫 pgrp=0/1
        if pgrp is not None and pgrp > 1:
            targets.update(_list_pgrp_pids(pgrp))
        if root > 1:
            targets.update(_list_pgrp_pids(root))
    targets.update(_list_pids_matching_doc(doc_id))
    return {p for p in targets if p > 1}



def _kill_process_tree(proc: subprocess.Popen, *, doc_id: str = "") -> None:
    """超时/假死后杀净整树，保证 600s 语义落到 parse.py。

    关键：父进程先死后子孙变成 ppid=1，不能再只靠「父子树」判断是否杀完；
    必须在杀之前快照 PID，并按 pgrp / --doc-id 补打 SIGKILL。
    """
    root = int(proc.pid) if proc.pid else 0
    # 杀前快照（之后父子关系会断）
    targets = _collect_kill_targets(root, doc_id)
    if not targets and root <= 0:
        return

    def _blast(sig: int, pids: set[int]) -> None:
        if root > 0:
            try:
                os.killpg(root, sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        for pid in list(pids):
            _signal_pid(pid, sig)

    _blast(signal.SIGTERM, targets)
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline:
        # 刷新：同 doc / 同 pgrp 可能还有漏网
        targets |= _collect_kill_targets(root, doc_id)
        alive = [p for p in targets if _pid_alive(p)]
        if not alive and (root <= 0 or proc.poll() is not None):
            break
        time.sleep(0.3)

    targets |= _collect_kill_targets(root, doc_id)
    _blast(signal.SIGKILL, targets)
    try:
        if root > 0:
            proc.wait(timeout=5)
    except Exception:
        pass
    # 最终再扫一轮同 doc_id
    leftover = [p for p in _collect_kill_targets(root, doc_id) if _pid_alive(p)]
    for pid in leftover:
        _signal_pid(pid, signal.SIGKILL)
    if leftover:
        print(
            f"[watchdog] 补杀残留 {len(leftover)} 个进程 doc_id={doc_id} pids={leftover}",
            flush=True,
        )


def _run_subprocess_with_watchdog(
    cmd: list[str],
    *,
    cwd: str,
    env: dict,
    preexec,
    timeout_sec: float,
    hang_idle_sec: float,
    gpu_id: int | None,
    doc_id: str,
) -> int:
    """跑子进程：硬超时 + GPU 近零利用率假死检测；超时/假死返回 124。"""
    start = time.monotonic()
    idle_accum = 0.0
    last_tick = start
    poll_every = 5.0
    util_busy_threshold = 3.0  # %；低于此视为空闲

    popen_kwargs: dict = {
        "cwd": cwd,
        "env": env,
    }
    if preexec is not None:
        popen_kwargs["preexec_fn"] = preexec
    else:
        # 无 mem preexec 时仍建会话，便于超时杀进程组
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    reason = ""
    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                # 父已退：仍清扫同 doc 残留 parse，避免「exit=1 但 GPU 孤儿还在」
                if rc != 0:
                    extra = [p for p in _list_pids_matching_doc(doc_id) if _pid_alive(p)]
                    for pid in extra:
                        _signal_pid(pid, signal.SIGKILL)
                    if extra:
                        print(
                            f"[watchdog] 父进程已退出 rc={rc}，补杀同 doc 残留 {extra}",
                            flush=True,
                        )
                return int(rc)
            now = time.monotonic()
            elapsed = now - start
            dt = now - last_tick
            last_tick = now

            if timeout_sec > 0 and elapsed >= timeout_sec:
                reason = f"timeout {timeout_sec:g}s"
                break

            if hang_idle_sec > 0 and gpu_id is not None:
                util = _query_gpu_util(gpu_id)
                if util is None or util < util_busy_threshold:
                    idle_accum += dt
                else:
                    idle_accum = 0.0
                if idle_accum >= hang_idle_sec:
                    reason = f"hang_idle {hang_idle_sec:g}s (gpu={gpu_id} util≈{util})"
                    break

            time.sleep(poll_every)
    except Exception as e:
        reason = f"watchdog_error:{e}"

    # 超时/假死：无论父进程是否已退出，都必须按 doc 杀净（落实 600s 上限）
    print(f"[watchdog] 终止 {doc_id}: {reason or 'unknown'}", flush=True)
    _kill_process_tree(proc, doc_id=doc_id)
    return 124



def run_one(
    pdf: Path,
    doc_id: str,
    args,
    out_dir: Path,
    *,
    stage_override: str | None = None,
    gpu_id: int | None = None,
    gpu_ids: list[int] | None = None,
) -> int:
    stage = stage_override or args.stage
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "run_all.py"),
        str(pdf),
        "--doc-id", doc_id,
        "--out", str(out_dir),
        "--extract-engine", args.extract_engine,
        "--engine", args.engine,
        "--stage", stage,
    ]
    if args.pages:
        cmd += ["--pages", args.pages]
    if args.no_audit:
        cmd.append("--no-audit")
    env = os.environ.copy()
    # 巨型扫描页自适应降 DPI（parse 内默认开；此处显式写入便于日志/子进程一致）
    env.setdefault("OCR_ADAPTIVE_DPI", "1")
    gpu_tag = ""
    # 开工瞬间按 OCR 服务空闲度选卡（默认开）；无服务时回退传入的 gpu_id
    pick_ids = list(gpu_ids) if gpu_ids else ([gpu_id] if gpu_id is not None else [])
    acquired_gid: int | None = None
    selected_gid: int | None = None
    if pick_ids:
        idle_pick = (os.environ.get("OCR_HTTP_IDLE_PICK") or "1").strip().lower() not in {
            "0", "false", "no", "off",
        }
        if idle_pick and len(pick_ids) > 1:
            gid, ocr_url = pick_ocr_endpoint(pick_ids)
        else:
            gid = int(pick_ids[0] if gpu_id is None else gpu_id)
            base = (os.environ.get("OCR_SERVICE_BASE") or "http://127.0.0.1").rstrip("/")
            port0 = int(os.environ.get("OCR_SERVICE_PORT0") or 9100)
            port1 = int(os.environ.get("OCR_SERVICE_PORT1") or 9101)
            port = port0 if gid % 2 == 0 else port1
            ocr_url = f"{base}:{port}"
        selected_gid = int(gid)
        env["CUDA_VISIBLE_DEVICES"] = str(gid)
        gpu_tag = f" gpu={gid}"
        multi = _ocr_urls_for_gpus(pick_ids)
        force = (os.environ.get("OCR_HTTP_FORCE") or "").strip() in {"1", "true", "yes"}
        disable_http = (os.environ.get("OCR_HTTP_DISABLE") or "").strip().lower() in {
            "1", "true", "yes", "on",
        }
        # 仅当显式 FORCE，或 /health 探测成功时走 HTTP；服务已停则本进程加载模型
        use_http = (not disable_http) and (
            force or bool(_ocr_service_status(ocr_url, use_cache=False).get("probe_ok"))
        )
        if use_http:
            # 多卡时注入 URL 列表，parse 内按页负载均衡；单卡仍用单个 URL
            if "," in multi:
                env["OCR_HTTP_URLS"] = multi
                env.pop("OCR_HTTP_URL", None)
                gpu_tag += f" ocr=[{multi}]"
            else:
                env["OCR_HTTP_URL"] = ocr_url
                env.pop("OCR_HTTP_URLS", None)
                gpu_tag += f" ocr={ocr_url}"
        else:
            env.pop("OCR_HTTP_URL", None)
            env.pop("OCR_HTTP_URLS", None)
            gpu_tag += " ocr=local"
        with _OCR_LOCAL_LOCK:
            _OCR_LOCAL_INFLIGHT[gid] = int(_OCR_LOCAL_INFLIGHT.get(gid, 0)) + 1
            acquired_gid = gid
    mem_gb = float(getattr(args, "worker_mem_gb", 0) or 0)
    mem_preexec = None
    if mem_gb > 0:
        from corelib.mem_limit import preexec_address_space_limit_gb
        env["BATCH_WORKER_MEM_GB"] = str(mem_gb)
        mem_preexec = preexec_address_space_limit_gb(mem_gb)
        gpu_tag += f" mem≤{mem_gb:g}G"

    def _preexec_setsid_and_mem():
        os.setsid()
        if mem_preexec is not None:
            mem_preexec()

    timeout_sec = float(getattr(args, "job_timeout_sec", 0) or 0)
    hang_idle_sec = float(getattr(args, "hang_idle_sec", 0) or 0)
    extra_retries = max(0, int(getattr(args, "job_retries", 0) or 0))
    attempts = 1 + extra_retries

    print(f"\n{'=' * 60}", flush=True)
    print(f"[batch] doc_id={doc_id}  stage={stage}{gpu_tag}", flush=True)
    print(f"[batch] pdf={pdf}", flush=True)
    print(f"[batch] out={out_dir}", flush=True)
    if timeout_sec > 0 or hang_idle_sec > 0 or extra_retries > 0:
        print(
            f"[batch] watchdog timeout={timeout_sec:g}s hang_idle={hang_idle_sec:g}s "
            f"retries={extra_retries} (max_attempts={attempts})",
            flush=True,
        )
    print(f"{'=' * 60}", flush=True)

    last_rc = 1
    try:
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                print(
                    f"[batch][retry] {doc_id} 第 {attempt}/{attempts} 次尝试 "
                    f"(上次 rc={last_rc})",
                    flush=True,
                )
            use_watchdog = timeout_sec > 0 or hang_idle_sec > 0
            if use_watchdog:
                last_rc = _run_subprocess_with_watchdog(
                    cmd,
                    cwd=str(ROOT),
                    env=env,
                    preexec=_preexec_setsid_and_mem,
                    timeout_sec=timeout_sec,
                    hang_idle_sec=hang_idle_sec,
                    gpu_id=selected_gid,
                    doc_id=doc_id,
                )
            else:
                last_rc = subprocess.run(
                    cmd, cwd=str(ROOT), env=env, preexec_fn=_preexec_setsid_and_mem
                ).returncode
            if last_rc == 0:
                return 0
            if attempt < attempts:
                # 半成品可能卡死残留；清关键产物强迫下轮重跑 OCR
                for name in (
                    "intermediate.json",
                    "ocr_text.md",
                    "tables.md",
                    "compliance_report.json",
                    "indicators.json",
                    "extracted.md",
                    "体检报告.md",
                ):
                    p = out_dir / name
                    if p.exists():
                        try:
                            p.unlink()
                        except OSError:
                            pass
        return int(last_rc if last_rc is not None else 1)
    finally:
        if acquired_gid is not None:
            with _OCR_LOCAL_LOCK:
                _OCR_LOCAL_INFLIGHT[acquired_gid] = max(
                    0, int(_OCR_LOCAL_INFLIGHT.get(acquired_gid, 0)) - 1
                )


def parse_gpu_list(spec: str) -> list[int]:
    """解析 --gpus：空=自动探测；'0,1'；'1'。"""
    spec = (spec or "").strip()
    if not spec or spec.lower() in {"auto", "all"}:
        try:
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"],
                text=True,
            )
            ids = [int(x.strip()) for x in out.splitlines() if x.strip().isdigit()]
            return ids or [0]
        except Exception:
            return [0]
    ids = []
    for part in spec.split(","):
        part = part.strip()
        if part.isdigit():
            ids.append(int(part))
    return ids or [0]


_OCR_READY_CACHE: dict[str, bool] = {}
_OCR_RR = 0
_OCR_RR_LOCK = threading.Lock()
_OCR_LOCAL_INFLIGHT: dict[int, int] = {}
_OCR_LOCAL_LOCK = threading.Lock()


def _ocr_service_ready(url: str) -> bool:
    """探测常驻 OCR /health；结果短缓存，避免每个任务都打一次。"""
    st = _ocr_service_status(url, use_cache=True)
    return bool(st.get("ready"))


def _ocr_service_status(url: str, *, use_cache: bool = False) -> dict:
    """读 /health，返回 {ready, busy, inflight}。选闲卡时不要用长缓存。"""
    import json
    import urllib.error
    import urllib.request

    u = url.rstrip("/")
    if use_cache and u in _OCR_READY_CACHE:
        return {"ready": _OCR_READY_CACHE[u], "busy": False, "inflight": 0, "probe_ok": True}
    # 默认：连不上 = 服务不在（勿注入 HTTP，否则会 Connection refused）
    out = {"ready": False, "busy": True, "inflight": 10**6, "probe_ok": False}
    try:
        with urllib.request.urlopen(u + "/health", timeout=0.35) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                out = {
                    "ready": bool(data.get("ready") or data.get("ok")),
                    "busy": bool(data.get("busy", False)),
                    "inflight": int(data.get("inflight") or 0),
                    "probe_ok": True,
                }
    except TimeoutError:
        # busy 时 health 常因 GIL 超时：仍视为服务在，但很忙
        out = {"ready": True, "busy": True, "inflight": 10**5, "probe_ok": False}
    except urllib.error.URLError as e:
        reason = str(getattr(e, "reason", e)).lower()
        if "timed out" in reason or "timeout" in reason:
            out = {"ready": True, "busy": True, "inflight": 10**5, "probe_ok": False}
        # connection refused / reset → 保持 ready=False
    except Exception:
        pass
    if out.get("probe_ok"):
        _OCR_READY_CACHE[u] = bool(out.get("ready"))
    return out


def pick_ocr_endpoint(gpu_ids: list[int]) -> tuple[int, str]:
    """按 inflight/busy + 本地在途文档数选卡；平手轮询，避免永远选 GPU0。"""
    global _OCR_RR
    base = (os.environ.get("OCR_SERVICE_BASE") or "http://127.0.0.1").rstrip("/")
    port0 = int(os.environ.get("OCR_SERVICE_PORT0") or 9100)
    port1 = int(os.environ.get("OCR_SERVICE_PORT1") or 9101)
    scored: list[tuple[int, int, int, int, str]] = []
    with _OCR_LOCAL_LOCK:
        local = {int(g): int(_OCR_LOCAL_INFLIGHT.get(int(g), 0)) for g in gpu_ids}
    for gid in gpu_ids:
        gid = int(gid)
        port = port0 if gid % 2 == 0 else port1
        url = f"{base}:{port}"
        st = _ocr_service_status(url, use_cache=False)
        scored.append((
            local.get(gid, 0),
            int(st.get("inflight") or 0),
            1 if st.get("busy") else 0,
            gid,
            url,
        ))
    if not scored:
        gid = int(gpu_ids[0])
        port = port0 if gid % 2 == 0 else port1
        return gid, f"{base}:{port}"
    scored.sort()
    # 前两名同样闲 → 轮询
    if len(scored) >= 2 and scored[0][0:3] == scored[1][0:3]:
        with _OCR_RR_LOCK:
            _OCR_RR += 1
            pick = scored[_OCR_RR % len(scored)]
        return pick[3], pick[4]
    return scored[0][3], scored[0][4]


def _ocr_urls_for_gpus(gpu_ids: list[int]) -> str:
    base = (os.environ.get("OCR_SERVICE_BASE") or "http://127.0.0.1").rstrip("/")
    port0 = int(os.environ.get("OCR_SERVICE_PORT0") or 9100)
    port1 = int(os.environ.get("OCR_SERVICE_PORT1") or 9101)
    urls = []
    for gid in gpu_ids:
        port = port0 if int(gid) % 2 == 0 else port1
        u = f"{base}:{port}"
        if u not in urls:
            urls.append(u)
    return ",".join(urls)


def write_summary(rows: list[dict], path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "doc_id", "pdf", "status", "action", "returncode",
                "out_dir", "deliver_dir", "message",
            ],
        )
        w.writeheader()
        w.writerows(rows)


def derive_processed_part_name(input_dir: Path) -> str:
    """需解析行标_part003 → 已解析part_003。"""
    name = input_dir.name
    m = re.match(
        r"^(?:需解析行标_part|已解析行标_part|已处理行标_part|已解析part_?|已解析prat_?)(\d+)$",
        name,
        re.I,
    )
    if m:
        return f"已解析part_{m.group(1)}"
    if name.startswith("已解析part"):
        return name
    if name.startswith("需解析行标"):
        return name.replace("需解析行标_part", "已解析part_", 1).replace("需解析行标", "已解析part_", 1)
    return f"已解析part_{name}"


def resolve_deliver_part_dir(
    input_dir: Path,
    deliver_root: Path | None,
    *,
    flat: bool = False,
) -> Path | None:
    """返回交付父目录。flat=True 时直接用 deliver_root，不套「已解析part_*」。"""
    if deliver_root is None:
        return None
    if flat:
        return deliver_root
    part = derive_processed_part_name(input_dir)
    return deliver_root / part


def default_deliver_root(input_dir: Path) -> Path | None:
    """若输入在 .../行标文件/需解析行标_partX 下，默认交付到同级 已解析行标文件/。"""
    parent = input_dir.parent
    if parent.name == "行标文件":
        return parent.parent / "已解析行标文件"
    return None


def _fast_copy_file(src: Path, dst: Path) -> bool:
    """同盘 hardlink 优先；已存在且大小/mtime 一致则跳过。"""
    if dst.exists():
        try:
            st_s, st_d = src.stat(), dst.stat()
            if st_s.st_size == st_d.st_size and int(st_s.st_mtime) == int(st_d.st_mtime):
                return False
        except OSError:
            pass
        dst.unlink(missing_ok=True)
    try:
        if src.stat().st_dev == dst.parent.stat().st_dev:
            os.link(src, dst)
            return True
    except OSError:
        pass
    shutil.copyfile(src, dst)
    return True


# 与行标 by_std 终态一致：仅交付 7 大 *_specified（+ meta.json）
SPECIFIED_DELIVER_FILES = (
    "intermediate_specified.json",
    "ocr_text_specified.md",
    "tables_specified.md",
    "indicators_specified.json",
    "extracted_specified.md",
    "compliance_report_specified.json",
    "体检报告_specified.md",
)


def ensure_specified_assets(out_dir: Path, *, force: bool = False) -> dict:
    """在工作目录生成 7 大 *_specified（复用行标 specify 逻辑）。"""
    repo_root = ROOT.parent  # …/std_datadraft
    scripts_dir = repo_root / "scripts"
    for p in (str(repo_root), str(scripts_dir)):
        if p not in sys.path:
            sys.path.insert(0, p)
    from organize_and_specify_all_industry_standards import specify_single_dir

    return specify_single_dir(str(out_dir), force=force)


def _write_deliver_meta(
    dest: Path,
    *,
    pdf: Path,
    out_dir: Path,
    doc_id: str | None,
) -> None:
    """交付目录写精简 meta.json（对齐行标 by_std）。"""
    folder = dest.name
    std_no = folder.split(" ", 1)[0] if " " in folder else folder
    title = folder.split(" ", 1)[1] if " " in folder else ""
    meta = {
        "std_no": std_no,
        "title": title,
        "doc_id": doc_id or make_doc_id(pdf),
        "source_pdf": pdf.name,
        "work_dir": str(out_dir),
        "deliver_dir": str(dest),
        "assets": list(SPECIFIED_DELIVER_FILES),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    inter_spec = dest / "intermediate_specified.json"
    if inter_spec.exists():
        try:
            data = json.loads(inter_spec.read_text(encoding="utf-8"))
            m = data.get("meta") or {}
            if m.get("standard_number"):
                meta["std_no"] = m["standard_number"]
            if m.get("title"):
                meta["title"] = m["title"]
        except Exception:
            pass
    (dest / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _enrich_qibiao_intermediate(out_dir: Path, pdf: Path) -> None:
    """企标：用文件名标准号/中文名回写 intermediate.meta，供 *_specified 规整使用。"""
    stem = re.sub(r"-unlocked$", "", pdf.stem, flags=re.I)
    if not stem.upper().startswith("Q"):
        return
    inter_p = out_dir / "intermediate.json"
    if not inter_p.is_file():
        return
    try:
        from scripts.export_std_catalog import _std_code_from_name, _title_from_name
    except Exception:
        return
    code = _std_code_from_name(stem)
    title = _title_from_name(stem)
    if code and title:
        # 去掉标题里重复的标准号段
        title = re.sub(re.escape(code), "", title, flags=re.I).strip(" _-—")
        title = re.sub(
            r"^Q[\w\s()（）.\-/]*?\d{4}\s*",
            "",
            title,
            flags=re.I,
        ).strip(" _-—")
    try:
        data = json.loads(inter_p.read_text(encoding="utf-8"))
    except Exception:
        return
    meta = data.get("meta")
    if not isinstance(meta, dict):
        meta = {}
        data["meta"] = meta
    if code:
        meta["standard_number"] = code
        meta["standard_type"] = "企业标准"
    if title:
        meta["title"] = title
    inter_p.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def deliver_md_json(
    out_dir: Path,
    pdf: Path,
    target_parent: Path,
    doc_id: str | None = None,
    *,
    specified_only: bool = False,
) -> tuple[Path, list[str]]:
    """拷贝交付物到 target_parent/<交付文件夹>/。

    specified_only=True：先生成 7 大 *_specified，只交付它们 + meta.json
    （与行标 by_std 终态一致）；并清掉目标目录中非白名单旧文件。
    """
    dest = target_parent / deliver_folder_name(pdf, doc_id, out_dir=out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    if not out_dir.is_dir():
        return dest, copied

    if specified_only:
        try:
            _enrich_qibiao_intermediate(out_dir, pdf)
            res = ensure_specified_assets(out_dir)
            if res.get("error"):
                print(f"[specify][warn] {out_dir.name}: {res['error']}", flush=True)
        except Exception as e:
            print(f"[specify][error] {out_dir.name}: {e}", flush=True)

        allow = set(SPECIFIED_DELIVER_FILES) | {"meta.json"}
        for name in SPECIFIED_DELIVER_FILES:
            src = out_dir / name
            if not src.is_file() or src.stat().st_size <= 0:
                print(f"[deliver][warn] missing {name} in {out_dir}", flush=True)
                continue
            if _fast_copy_file(src, dest / name):
                copied.append(name)
            elif (dest / name).exists():
                copied.append(name)
        try:
            _write_deliver_meta(dest, pdf=pdf, out_dir=out_dir, doc_id=doc_id)
            copied.append("meta.json")
        except Exception as e:
            print(f"[deliver][warn] meta.json: {e}", flush=True)
        # 清掉历史误拷的过程件
        for p in list(dest.iterdir()):
            if p.is_file() and p.name not in allow:
                try:
                    p.unlink()
                    print(f"[deliver] removed extra: {p.name}", flush=True)
                except OSError as e:
                    print(f"[deliver][warn] cannot remove {p.name}: {e}", flush=True)
        return dest, copied

    for p in sorted(out_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in {".md", ".json"}:
            if _fast_copy_file(p, dest / p.name):
                copied.append(p.name)
            elif (dest / p.name).exists():
                copied.append(p.name)
    return dest, copied


# 入库必填 5 字段（id / create_time 为系统生成，不计入）
REQUIRED_CATALOG_FIELDS = (
    "std_code",
    "std_chinesename",
    "ccs",
    "ics",
    "drafter",
)


def derive_fail_part_dir(deliver_part_dir: Path) -> Path:
    """已解析part_003 → 同级 失败数据_part_003。"""
    name = deliver_part_dir.name
    m = re.match(r"^已解析(?:part|prat)_(\d+)$", name)
    if m:
        fail_name = f"失败数据_part_{m.group(1)}"
    else:
        fail_name = f"失败数据_{name}"
    return deliver_part_dir.parent / fail_name


def check_catalog_fields(out_dir: Path) -> tuple[bool, dict, list[str]]:
    """检查入库字段。五字段全缺才算失败；返回 (deliver_ok, data, missing_keys)。"""
    from scripts import export_std_catalog as esc

    data = esc.extract_one(out_dir)
    missing = esc.missing_catalog_fields(data)
    return esc.catalog_deliver_ok(data), data, missing


def collect_catalog_ok_dirs(success_dir: Path | None, fallback_dirs: list[Path] | None = None) -> list[Path]:
    """扫成功交付目录；至少采集到一个字段即纳入入库清单。"""
    if success_dir is not None and success_dir.is_dir():
        dirs = []
        for p in sorted(success_dir.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_dir():
                continue
            if (p / "ocr_text.md").exists() or (p / "intermediate.json").exists():
                deliver_ok, _, _ = check_catalog_fields(p)
                if deliver_ok:
                    dirs.append(p)
        return dirs
    out: list[Path] = []
    seen: set[str] = set()
    for p in fallback_dirs or []:
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def export_catalog_xlsx(
    dirs: list[Path],
    paths: list[Path],
    *,
    label: str = "",
) -> int:
    """写入入库清单；返回写入条数。失败时打印警告不抛出。"""
    if not paths:
        return 0
    try:
        import importlib
        import scripts.export_std_catalog as esc

        importlib.reload(esc)
        write_xlsx = esc.write_xlsx
        extract_one = esc.extract_one
    except Exception as e:
        print(f"[warn] Excel 模块加载失败: {e}", flush=True)
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    xrows = []
    for i, d in enumerate(dirs, 1):
        try:
            data = extract_one(d)
        except Exception:
            continue
        xrows.append({
            "id": i,
            "std_code": data.get("std_code", ""),
            "std_chinesename": data.get("std_chinesename", ""),
            "ccs": data.get("ccs", ""),
            "ics": data.get("ics", ""),
            "publish_date": data.get("publish_date", ""),
            "implement_date": data.get("implement_date", ""),
            "drafter": data.get("drafter", ""),
            "missing_fields": data.get("missing_fields", ""),
            "need_review": data.get("need_review", ""),
            "review_note": data.get("review_note", ""),
            "create_time": now,
        })
    for out_xlsx in paths:
        try:
            write_xlsx(xrows, out_xlsx)
            tip = f" ({label})" if label else ""
            print(f"[xlsx] 已写入 {len(xrows)} 条 -> {out_xlsx}{tip}", flush=True)
        except OSError as e:
            print(f"[warn] Excel 写入失败 {out_xlsx}: {e}", flush=True)
    return len(xrows)


def main():
    ap = argparse.ArgumentParser(description="批量处理目录内 PDF（断点续传）")
    ap.add_argument("input_dir", help="PDF 目录，如 Z:\\行标文件\\需解析行标_part003")
    ap.add_argument("--recursive", action="store_true", help="递归扫描子目录")
    ap.add_argument("--limit", type=int, default=0, help="最多处理 N 个（调试用，0=全部）")
    ap.add_argument("--resume", dest="resume", action="store_true", default=True,
                    help="断点续传（默认开启）：跳过已完成文档，未完成则续跑")
    ap.add_argument("--no-resume", dest="resume", action="store_false",
                    help="关闭断点续传（每份都重新调度；页级缓存仍生效）")
    ap.add_argument("--force", action="store_true",
                    help="强制重跑全部（忽略检查点与已有产物）")
    ap.add_argument("--retry-failed", action="store_true",
                    help="只重试失败/未完成项，已成功的仍跳过")
    ap.add_argument(
        "--job-timeout-sec",
        type=float,
        default=600.0,
        help="单文档墙钟超时秒数（默认 600=10 分钟；0=关闭）。超时杀进程组并计入失败",
    )
    ap.add_argument(
        "--hang-idle-sec",
        type=float,
        default=600.0,
        help="假死辅助：GPU 利用率近零累计达该秒数则杀进程（默认 600；0=关闭）",
    )
    ap.add_argument(
        "--job-retries",
        type=int,
        default=2,
        help="首次失败后再重试次数（默认 2，即最多共 3 轮；仍失败则进失败合集并跳过）",
    )
    ap.add_argument("--engine", choices=["paddle", "vision"], default="paddle")
    ap.add_argument("--extract-engine", choices=["llm", "regex"], default="regex")
    ap.add_argument("--stage", choices=["1", "2", "all"], default="all")
    ap.add_argument("--pages", default="", help="页范围，如 1-5（调试）")
    ap.add_argument("--no-audit", action="store_true")
    ap.add_argument("--export-xlsx", action="store_true",
                    help="导出入库清单.xlsx（仅成功项；写到项目 output/ 与行标解析工作区；"
                         "运行中按 --xlsx-refresh-every 增量刷新）")
    ap.add_argument("--xlsx-refresh-every", type=int, default=5,
                    help="成功交付每 N 条刷新一次入库清单（默认 5；0=仅结束时写）")
    ap.add_argument("--deliver-root", default="",
                    help="交付根目录，如 /mnt/tra_bk/已解析行标文件；"
                         "不传时若输入在「行标文件」下则自动用同级「已解析行标文件」")
    ap.add_argument(
        "--deliver-flat",
        action="store_true",
        help="交付目录不套「已解析part_*」，标准产物直接落在 --deliver-root 下",
    )
    ap.add_argument(
        "--deliver-specified-only",
        dest="deliver_specified_only",
        action="store_true",
        default=None,
        help="仅交付 7 大 *_specified + meta.json（默认：与 --deliver-flat 同时开启）",
    )
    ap.add_argument(
        "--deliver-all-artifacts",
        dest="deliver_specified_only",
        action="store_false",
        help="交付工作目录全部 .md/.json（旧行为，含过程件）",
    )
    ap.add_argument("--output-root", default="",
                    help="OCR/中间产物工作根目录；默认用「行标解析工作区/_work/<已解析part_X>/」")
    ap.add_argument("--no-deliver", action="store_true",
                    help="关闭交付同步（即使位于行标文件目录下也不拷贝）")
    ap.add_argument("--summary", default="",
                    help="汇总 CSV 路径（默认写到行标解析工作区或 output/）")
    ap.add_argument("--checkpoint", default="",
                    help="检查点文件路径（默认写到行标解析工作区/_batch_state/）")
    ap.add_argument("--workers", type=int, default=1,
                    help="并发 worker 数（每个 worker 独立加载 OCR 模型；"
                         "双 4090(24G) 建议 6~8；配合 --auto-workers 时为初始值）")
    ap.add_argument("--auto-workers", action="store_true",
                    help="按 GPU/内存实时自动调节并发（见 --workers-min/max）")
    ap.add_argument("--workers-min", type=int, default=2,
                    help="自动调节时并发下限（默认 2）")
    ap.add_argument("--workers-max", type=int, default=0,
                    help="自动调节时并发上限（默认 0=按 GPU 数×3，至少 6）")
    ap.add_argument("--workers-interval", type=float, default=20.0,
                    help="自动调节采样间隔秒（默认 20）")
    ap.add_argument("--worker-mem-gb", type=float, default=48.0,
                    help="单个 worker 地址空间上限 GiB（RLIMIT_AS，默认 48；"
                         "0=不限制。防止单进程把整机内存吃光）")
    ap.add_argument("--gpus", default="auto",
                    help="使用的 GPU，如 0,1 或 auto（默认自动探测）")
    ap.add_argument(
        "--defer-mega",
        dest="defer_mega",
        action="store_true",
        default=True,
        help="超大扫描件（MediaBox 单边过大）默认延后不跑（默认开启）",
    )
    ap.add_argument(
        "--no-defer-mega",
        dest="defer_mega",
        action="store_false",
        help="关闭超大扫描件延后，全部照常跑",
    )
    ap.add_argument(
        "--mega-side-pt",
        type=float,
        default=DEFAULT_MEGA_SIDE_PT,
        help=f"判定超大扫描的 MediaBox 最长边阈值（pt，默认 {DEFAULT_MEGA_SIDE_PT:g}）",
    )
    ap.add_argument(
        "--include-deferred",
        action="store_true",
        help="本轮把检查点里 status=deferred 的超大件纳入处理（专用后跑）",
    )
    ap.add_argument(
        "--deferred-only",
        action="store_true",
        help="只处理延后项（隐含 --include-deferred；其余 PDF 跳过调度）",
    )
    ap.add_argument(
        "--backlog-first",
        action="store_true",
        help="仅并行交付/收尾已 OCR 完成的积压项，本轮不跑新 OCR；清完后再正常 --resume",
    )
    args = ap.parse_args()

    if args.deferred_only:
        args.include_deferred = True
        args.defer_mega = False  # 本轮就是来跑超大件的

    if args.force:
        args.resume = False
    workers = max(1, int(args.workers or 1))
    gpu_ids = parse_gpu_list(args.gpus)
    auto_workers = bool(args.auto_workers)
    workers_min = max(1, int(args.workers_min or 2))
    workers_max = int(args.workers_max or 0)
    if workers_max <= 0:
        workers_max = max(6, len(gpu_ids) * 3)
    workers_max = max(workers_min, workers_max)
    if auto_workers:
        workers = max(workers_min, min(workers_max, workers))

    input_dir = Path(args.input_dir)
    if not input_dir.is_dir():
        print(f"[error] 目录不存在: {input_dir}")
        return 1

    if args.no_deliver:
        deliver_root = None
    elif args.deliver_root:
        deliver_root = Path(args.deliver_root)
    else:
        deliver_root = default_deliver_root(input_dir)
    deliver_part_dir = resolve_deliver_part_dir(
        input_dir, deliver_root, flat=bool(args.deliver_flat)
    )
    # 扁平企标交付默认只落 7 大 specified；显式 --deliver-all-artifacts 可关闭
    if args.deliver_specified_only is None:
        deliver_specified_only = bool(args.deliver_flat)
    else:
        deliver_specified_only = bool(args.deliver_specified_only)
    fail_part_dir = derive_fail_part_dir(deliver_part_dir) if deliver_part_dir else None
    if deliver_part_dir is not None:
        deliver_part_dir.mkdir(parents=True, exist_ok=True)
    if fail_part_dir is not None:
        fail_part_dir.mkdir(parents=True, exist_ok=True)

    output_root = resolve_output_root(
        explicit=args.output_root,
        deliver_root=deliver_root,
        deliver_part_dir=deliver_part_dir,
    )
    output_root.mkdir(parents=True, exist_ok=True)

    aux_root = default_aux_root(deliver_root) if deliver_root is not None else None
    if aux_root is not None:
        aux_root.mkdir(parents=True, exist_ok=True)
    state_dir = (aux_root / "_batch_state") if aux_root is not None else LEGACY_STATE_DIR
    if args.checkpoint:
        ck_path = Path(args.checkpoint)
    else:
        ck_path = _state_path(input_dir, state_dir)
        # 续跑：若新位置没有、项目里或旧交付根下还有检查点，沿用
        candidates = [
            _state_path(input_dir, LEGACY_STATE_DIR),
        ]
        if deliver_root is not None:
            candidates.append(_state_path(input_dir, deliver_root / "_batch_state"))
        if not ck_path.exists():
            for cand in candidates:
                if cand.exists():
                    ck_path = cand
                    break
    state = load_checkpoint(ck_path)
    state["input_dir"] = str(input_dir.resolve())
    items = state.setdefault("items", {})

    # 续跑：崩溃残留的 running/queued → interrupted（decide_action 会按磁盘产物重判，不当成功）
    if args.resume:
        n_fix = 0
        for k, v in list(items.items()):
            if isinstance(v, dict) and v.get("status") in ("running", "queued"):
                v = dict(v)
                v["status"] = "interrupted"
                prev_msg = str(v.get("message") or "").strip()
                v["message"] = (prev_msg + "; " if prev_msg else "") + "interrupted_on_resume"
                v["updated_at"] = datetime.now().isoformat(timespec="seconds")
                items[k] = v
                n_fix += 1
        if n_fix:
            save_checkpoint(ck_path, state)
            print(f"[batch] 续跑：已将 {n_fix} 条残留 running/queued 标为 interrupted", flush=True)

    # 兼容旧工作目录：交付根/_work、<行标解析工作区>/_work（切到本地 --output-root 时仍能续跑）
    legacy_work_roots: list[Path] = []
    if deliver_root is not None and deliver_part_dir is not None:
        for old in (
            deliver_root / "_work" / deliver_part_dir.name,
            default_aux_root(deliver_root) / "_work" / deliver_part_dir.name,
            # Tra BK 原工作区：交付改到本地时仍可读已 OCR 产物
            Path("/mnt/tra_bk/行标解析工作区/_work") / deliver_part_dir.name,
            Path("/mnt/tra_bk/已解析行标文件/_work") / deliver_part_dir.name,
        ):
            if old.exists() and old.resolve() != output_root.resolve():
                if old.resolve() not in {p.resolve() for p in legacy_work_roots}:
                    legacy_work_roots.append(old)
    if legacy_work_roots:
        print(
            "[batch] 兼容工作目录: "
            + ", ".join(str(p) for p in legacy_work_roots),
            flush=True,
        )

    pdfs = list_pdfs(input_dir, recursive=args.recursive)
    if args.limit and args.limit > 0:
        pdfs = pdfs[: args.limit]

    print(f"[batch] 目录: {input_dir}")
    print(f"[batch] 找到 PDF: {len(pdfs)} 个")
    print(f"[batch] 断点续传: {'开' if args.resume and not args.force else '关'}"
          f"{'（仅重试失败）' if args.retry_failed else ''}"
          f"{'（强制全量）' if args.force else ''}")
    print(f"[batch] 检查点: {ck_path}")
    print(f"[batch] 工作目录: {output_root}")
    mem_tip = f"  worker_mem≤{float(args.worker_mem_gb):g}G" if float(args.worker_mem_gb or 0) > 0 else ""
    auto_tip = (
        f"  auto=[{workers_min}..{workers_max}] interval={args.workers_interval}s"
        if auto_workers else ""
    )
    print(f"[batch] workers={workers}  gpus={gpu_ids}{auto_tip}{mem_tip}")
    idle_pick = (os.environ.get("OCR_HTTP_IDLE_PICK") or "1").strip().lower() not in {
        "0", "false", "no", "off",
    }
    if idle_pick and len(gpu_ids) > 1:
        print("[batch] OCR 派单: 按服务 inflight/busy 选空闲卡（OCR_HTTP_IDLE_PICK=0 可关）", flush=True)
    print(f"[batch] 成功交付: {deliver_part_dir or '(关闭)'}")
    print(f"[batch] 失败交付: {fail_part_dir or '(关闭)'}")
    if not pdfs:
        print("[error] 目录下没有 .pdf 文件。若在子目录，请加 --recursive")
        return 1

    rows = []
    ok = fail = skip = field_fail = deferred = 0
    catalog_ok_dirs: list[Path] = []
    deferred_rows: list[dict] = []
    finalize_jobs: list[dict] = []
    ck_lock = threading.Lock()
    stats_lock = threading.Lock()
    _ck_dirty = 0
    _ck_last_flush = time.monotonic()
    # 大批次写盘：少刷、锁外序列化，避免 8 路 GIL 互抢
    CK_FLUSH_EVERY = 80
    CK_FLUSH_SEC = 20.0
    run_jobs: list[dict] = []
    xlsx_lock = threading.Lock()
    last_xlsx_count = 0
    refresh_every = max(0, int(args.xlsx_refresh_every or 0))

    def _flush_checkpoint(force: bool = False) -> None:
        """快照在锁内，json 序列化在锁外，避免 worker 卡在写盘。"""
        nonlocal _ck_dirty, _ck_last_flush
        snap = None
        with ck_lock:
            now = time.monotonic()
            if not force and _ck_dirty < CK_FLUSH_EVERY and now - _ck_last_flush < CK_FLUSH_SEC:
                return
            if _ck_dirty <= 0 and not force:
                return
            snap = {
                "version": state.get("version", 1),
                "input_dir": state.get("input_dir", ""),
                "created_at": state.get("created_at", ""),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "items": dict(items),
            }
            for k, v in state.items():
                if k not in snap and k != "items":
                    snap[k] = v
            _ck_dirty = 0
            _ck_last_flush = now
        if snap is None:
            return
        ck_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = ck_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(ck_path)
        with ck_lock:
            state["updated_at"] = snap["updated_at"]

    def _deliver_dir_ready(path: Path | None) -> bool:
        if not path:
            return False
        try:
            return path.is_dir() and (
                (path / "ocr_text.md").exists() or (path / "intermediate.json").exists()
            )
        except OSError:
            return False

    xlsx_paths: list[Path] = []
    if args.export_xlsx:
        xlsx_paths = [ROOT / "output" / "标准入库清单.xlsx"]
        part_tag = deliver_part_dir.name if deliver_part_dir else "batch"
        if aux_root is not None:
            xlsx_paths.append(aux_root / f"标准入库清单_{part_tag}.xlsx")
        # 与既有 part003/004/005 一致：清单也落在「已解析行标文件」根目录，方便在交付目录直接看到
        if deliver_root is not None:
            xlsx_paths.append(deliver_root / f"标准入库清单_{part_tag}.xlsx")

    def _refresh_xlsx(force: bool = False, label: str = ""):
        nonlocal last_xlsx_count
        if not args.export_xlsx or not xlsx_paths:
            return
        # --xlsx-refresh-every 0：跳过增量导表。必须先 return，禁止先跑
        # collect_catalog_ok_dirs（会对每个交付目录 extract_one，3000+ 条约 2 分钟，
        # 且持 xlsx_lock，会把 finalize 池串行卡死成 ~30/h）。
        if not force and refresh_every <= 0:
            return
        with xlsx_lock:
            try:
                dirs = collect_catalog_ok_dirs(deliver_part_dir, catalog_ok_dirs)
                n = len(dirs)
                if not force:
                    if n <= last_xlsx_count:
                        return
                    gained = n - last_xlsx_count
                    # 每新增 refresh_every 条刷一次（按区间判断，避免全量扫描后长期不刷新）
                    if gained < refresh_every:
                        if (n // refresh_every) <= (last_xlsx_count // refresh_every):
                            return
                export_catalog_xlsx(dirs, xlsx_paths, label=label or f"n={n}")
                last_xlsx_count = n
            except Exception as e:
                # 导表失败不得拖垮整批（历史上曾因 extract 规则热更新 NameError 中断）
                print(f"[xlsx][warn] refresh failed ({label or 'n/a'}): {e}", flush=True)

    def _try_deliver(
        out_dir: Path,
        pdf: Path,
        target_parent: Path | None,
        status_label: str,
        doc_id: str | None = None,
    ) -> tuple[str, str]:
        if target_parent is None:
            return "", status_label
        try:
            dest, copied = deliver_md_json(
                out_dir,
                pdf,
                target_parent,
                doc_id=doc_id,
                specified_only=deliver_specified_only,
            )
            print(f"[deliver] {dest}  ({len(copied)} files: {', '.join(copied)})", flush=True)
            if fail_part_dir is not None and target_parent == deliver_part_dir:
                for name in {pdf.stem, deliver_folder_name(pdf, doc_id)}:
                    stale = fail_part_dir / name
                    if stale.is_dir():
                        shutil.rmtree(stale)
                        print(f"[deliver] removed stale fail copy: {stale.name}", flush=True)
            cleanup_after_deliver(out_dir, output_root)
            return str(dest), status_label
        except Exception as e:
            print(f"[deliver][error] {pdf.name}: {e}", flush=True)
            return "", f"{status_label}; deliver_failed:{e}"

    def _deliver_by_fields(out_dir: Path, pdf: Path, doc_id: str, status_label: str) -> tuple[str, str, str, list[str]]:
        if deliver_part_dir is None:
            return "", status_label, "skip_nodeliver", []
        # 工作目录已清时，从已交付目录读字段
        catalog_src = out_dir
        if not (out_dir / "ocr_text.md").exists():
            for parent in (deliver_part_dir, fail_part_dir):
                cand = resolve_existing_deliver_dir(parent, pdf, doc_id)
                if cand is not None and (cand / "ocr_text.md").exists():
                    catalog_src = cand
                    break
        fields_ok, _data, missing = check_catalog_fields(catalog_src)
        if fields_ok:
            if missing:
                tip = f"missing_fields:{','.join(missing)}"
                label = f"{status_label}; {tip}".strip("; ")
                print(f"[catalog][partial] {doc_id} 缺字段: {missing}", flush=True)
            else:
                label = status_label or "catalog_ok"
            dest, msg = _try_deliver(
                out_dir if out_dir.is_dir() else catalog_src,
                pdf,
                deliver_part_dir,
                label,
                doc_id=doc_id,
            )
            return dest, msg, "ok", missing
        tip = f"missing_fields:{','.join(missing)}"
        print(f"[catalog][fail] {doc_id} 五字段均未采集到", flush=True)
        dest, msg = _try_deliver(
            out_dir if out_dir.is_dir() else catalog_src,
            pdf,
            fail_part_dir,
            f"{status_label}; {tip}".strip("; "),
            doc_id=doc_id,
        )
        return dest, msg, "field_fail", missing

    def _save_item(doc_id: str, item: dict, row: dict):
        nonlocal ok, fail, skip, field_fail, deferred, _ck_dirty
        with ck_lock:
            items[doc_id] = item
            rows.append(row)
            _ck_dirty += 1
        # 成功收尾不必每次刷盘；攒一批再写，避免占满 OCR 槽
        _flush_checkpoint(force=False)

    # 第一遍：决定动作；skip 当场处理；需跑的进队列
    for idx, pdf in enumerate(pdfs, 1):
        doc_id = make_doc_id(pdf)
        out_dir = resolve_out_dir(doc_id, output_root, legacy_roots=legacy_work_roots)
        prev = items.get(doc_id) or {}
        ck_status = prev.get("status", "")

        # 超大扫描件延后：未成功且未要求本轮纳入时，只记账不跑
        mega_info = None
        if args.defer_mega and not args.include_deferred and ck_status != "ok":
            mega_info = probe_mega_scan(pdf, side_pt=float(args.mega_side_pt))
            if mega_info and not mega_info.get("error"):
                tip = (
                    f"deferred_mega side≥{args.mega_side_pt:g}pt "
                    f"(max={mega_info['max_side_pt']}pt pages={mega_info['pages']} "
                    f"{mega_info['size_mb']}MB)"
                )
                print(f"\n[{idx}/{len(pdfs)}] {doc_id} → deferred  {tip}", flush=True)
                deferred += 1
                row_def = {
                    "doc_id": doc_id,
                    "pdf": str(pdf),
                    "pages": mega_info["pages"],
                    "max_side_pt": mega_info["max_side_pt"],
                    "size_mb": mega_info["size_mb"],
                    "reason": tip,
                }
                deferred_rows.append(row_def)
                _save_item(doc_id, {
                    "pdf": str(pdf),
                    "status": "deferred",
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                    "returncode": None,
                    "message": tip,
                    "out_dir": str(out_dir),
                    "mega": mega_info,
                }, {
                    "doc_id": doc_id, "pdf": str(pdf), "status": "deferred",
                    "action": "deferred", "returncode": None,
                    "out_dir": str(out_dir), "deliver_dir": "", "message": tip,
                })
                continue

        # 已标记 deferred、本轮仍不纳入 → 保持延后
        if ck_status == "deferred" and not args.include_deferred:
            tip = str(prev.get("message") or "deferred_mega")
            print(f"\n[{idx}/{len(pdfs)}] {doc_id} → deferred  (checkpoint) {tip}", flush=True)
            deferred += 1
            mega_prev = prev.get("mega") if isinstance(prev.get("mega"), dict) else {}
            deferred_rows.append({
                "doc_id": doc_id,
                "pdf": str(pdf),
                "pages": mega_prev.get("pages", ""),
                "max_side_pt": mega_prev.get("max_side_pt", ""),
                "size_mb": mega_prev.get("size_mb", ""),
                "reason": tip,
            })
            _save_item(doc_id, {
                **prev,
                "pdf": str(pdf),
                "status": "deferred",
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "out_dir": str(out_dir),
            }, {
                "doc_id": doc_id, "pdf": str(pdf), "status": "deferred",
                "action": "deferred", "returncode": None,
                "out_dir": str(out_dir), "deliver_dir": "", "message": tip,
            })
            continue

        # 只跑延后项：其它未完成的直接跳过调度
        if args.deferred_only and ck_status not in ("deferred", "ok"):
            # 若本身是超大件但尚未记 deferred，仍允许本轮跑
            mega_info = mega_info or probe_mega_scan(pdf, side_pt=float(args.mega_side_pt))
            if not (mega_info and not mega_info.get("error")):
                print(f"\n[{idx}/{len(pdfs)}] {doc_id} → skip_not_deferred", flush=True)
                skip += 1
                continue

        action = decide_action(
            out_dir, args.stage,
            resume=args.resume, force=args.force,
            retry_failed=args.retry_failed, ck_status=ck_status,
        )
        print(f"\n[{idx}/{len(pdfs)}] {doc_id} → {action}", flush=True)

        if action == "skip":
            # 续跑时：检查点已 ok 且交付目录仍在，不再重复拷到 SMB（否则调度阶段极慢）
            prev_deliver_s = str(prev.get("deliver_dir") or "").strip()
            prev_deliver = Path(prev_deliver_s) if prev_deliver_s else None
            deliver_dest = resolve_existing_deliver_dir(
                deliver_part_dir, pdf, doc_id
            )
            if ck_status == "ok" and _deliver_dir_ready(prev_deliver):
                deliver_dir = str(prev_deliver)
                msg = "already_done; deliver_reuse"
                cat_st = "ok"
                missing = list(prev.get("missing_fields") or [])
                print(f"[deliver][reuse] {prev_deliver.name}", flush=True)
            elif deliver_dest is not None and _deliver_dir_ready(deliver_dest):
                deliver_dir = str(deliver_dest)
                msg = "already_done; deliver_exists"
                cat_st = "ok"
                missing = list(prev.get("missing_fields") or [])
                print(f"[deliver][reuse] {deliver_dest.name}", flush=True)
            elif ck_status == "ok" and prev_deliver and not _deliver_dir_ready(prev_deliver):
                # 检查点 ok 但交付目录缺失 → 工作区已完成则收尾重交付
                print(
                    f"[deliver][warn] checkpoint ok but missing deliver dir for {doc_id}",
                    flush=True,
                )
                if pipeline_done(out_dir, args.stage):
                    finalize_jobs.append({
                        "idx": idx,
                        "pdf": pdf,
                        "doc_id": doc_id,
                        "out_dir": out_dir,
                        "action": action,
                        "stage_override": None,
                        "finalize_only": True,
                    })
                    print(f"[finalize][defer] {doc_id}", flush=True)
                    continue
                deliver_dir, msg, cat_st, missing = _deliver_by_fields(
                    out_dir, pdf, doc_id, "redeliver_missing"
                )
            elif pipeline_done(out_dir, args.stage):
                # 工作区已跑完但未交付 → 并行收尾，避免调度阶段串行 extract/deliver
                finalize_jobs.append({
                    "idx": idx,
                    "pdf": pdf,
                    "doc_id": doc_id,
                    "out_dir": out_dir,
                    "action": action,
                    "stage_override": None,
                    "finalize_only": True,
                })
                print(f"[finalize][defer] {doc_id}", flush=True)
                continue
            else:
                deliver_dir, msg, cat_st, missing = _deliver_by_fields(
                    out_dir, pdf, doc_id, "already_done"
                )
            if cat_st == "ok":
                skip += 1
                status = "skip"
                src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir or out_dir)
                catalog_ok_dirs.append(src)
            elif cat_st == "field_fail":
                field_fail += 1
                fail += 1
                status = "field_fail"
            else:
                skip += 1
                status = "skip"
            _save_item(doc_id, {
                "pdf": str(pdf),
                "status": "ok" if cat_st == "ok" else ("field_fail" if cat_st == "field_fail" else "ok"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "returncode": 0 if cat_st != "field_fail" else 1,
                "message": msg,
                "deliver_dir": deliver_dir,
                "out_dir": str(out_dir),
                "missing_fields": missing,
            }, {
                "doc_id": doc_id, "pdf": str(pdf), "status": status,
                "action": action, "returncode": 0 if cat_st != "field_fail" else 1,
                "out_dir": str(out_dir), "deliver_dir": deliver_dir, "message": msg,
            })
            continue

        items[doc_id] = {
            "pdf": str(pdf),
            # 调度入队用 queued；真正开工再改 running，避免崩溃后整批卡在 running
            "status": "queued",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "returncode": None,
            "message": action,
            "out_dir": str(out_dir),
        }
        with ck_lock:
            _ck_dirty += 1
        _flush_checkpoint()
        run_jobs.append({
            "idx": idx,
            "pdf": pdf,
            "doc_id": doc_id,
            "out_dir": out_dir,
            "action": action,
            "stage_override": "2" if action == "stage2_only" else None,
            "gpu_id": gpu_ids[(len(run_jobs)) % len(gpu_ids)],
        })

    # 调度阶段结束后：仅在启用增量刷新时先刷一版；every=0 则留到 final，避免数千条时堵死
    if refresh_every > 0:
        _refresh_xlsx(force=True, label="after-schedule")
    elif args.export_xlsx:
        print("[xlsx] skip after-schedule（--xlsx-refresh-every 0），收尾再写", flush=True)

    # 超大扫描延后清单（便于单独后跑）
    if deferred_rows:
        part_tag = deliver_part_dir.name if deliver_part_dir else "batch"
        deferred_paths = []
        deferred_pdf_dir = None
        if deliver_root is not None:
            deferred_pdf_dir = derive_deferred_mega_dir(deliver_root)
            # 只写进统一目录延后处理_超大扫描/，文件名带 part，避免散落在交付根目录
            deferred_paths.append(deferred_pdf_dir / f"清单_{part_tag}.json")
        if aux_root is not None:
            deferred_paths.append(aux_root / f"延后处理_超大扫描_{part_tag}.json")
        deferred_paths.append(ROOT / "output" / f"延后处理_超大扫描_{part_tag}.json")
        for dp in deferred_paths:
            try:
                write_deferred_manifest(dp, deferred_rows)
                print(f"[deferred] {len(deferred_rows)} 条 -> {dp}", flush=True)
                print(f"[deferred] txt -> {dp.with_suffix('.txt')}", flush=True)
            except OSError as e:
                print(f"[deferred][warn] 写入失败 {dp}: {e}", flush=True)
        if deferred_pdf_dir is not None:
            n_cp = stage_deferred_pdfs(deferred_rows, deferred_pdf_dir)
            print(
                f"[deferred] PDF 已放入 {deferred_pdf_dir}（{len(n_cp)}/{len(deferred_rows)}）",
                flush=True,
            )

    def _mark_running(doc_id: str):
        """仅更新内存状态；不立刻刷盘，避免开工瞬间 8 路抢写 checkpoint。"""
        nonlocal _ck_dirty
        with ck_lock:
            cur = items.get(doc_id) or {}
            cur = dict(cur)
            cur["status"] = "running"
            cur["updated_at"] = datetime.now().isoformat(timespec="seconds")
            items[doc_id] = cur
            _ck_dirty += 1

    def _note_ok(src: Path) -> None:
        nonlocal ok
        with stats_lock:
            ok += 1
            catalog_ok_dirs.append(src)
        # refresh_every=0 时 _refresh_xlsx 会立刻 return；此处仍调用以保持接口一致
        if refresh_every > 0:
            _refresh_xlsx(label="incremental")

    def _note_fail(*, field: bool = False) -> None:
        nonlocal fail, field_fail
        with stats_lock:
            fail += 1
            if field:
                field_fail += 1

    def _finalize_run(job: dict, rc: int, err: Exception | None):
        pdf = job["pdf"]
        doc_id = job["doc_id"]
        out_dir = job["out_dir"]
        action = job["action"]
        stage_override = job["stage_override"]
        deliver_dir = ""
        missing: list[str] = []
        msg = ""
        fast = bool(job.get("finalize_only"))

        if err is not None:
            _note_fail()
            if fail_part_dir is not None and out_dir.exists():
                deliver_dir, _ = _try_deliver(
                    out_dir, pdf, fail_part_dir, f"pipeline_error:{err}", doc_id=doc_id
                )
            _save_item(doc_id, {
                "pdf": str(pdf), "status": "fail",
                "updated_at": datetime.now().isoformat(timespec="seconds"),
                "returncode": 1, "message": str(err), "deliver_dir": deliver_dir,
            }, {
                "doc_id": doc_id, "pdf": str(pdf), "status": "error",
                "action": action, "returncode": 1, "out_dir": str(out_dir),
                "deliver_dir": deliver_dir, "message": str(err),
            })
            return

        stage = args.stage if not stage_override else "all"
        if rc == 0 and pipeline_done(out_dir, stage):
            # 统一快速交付：跳过逐条 extract_one（字段留到收尾 --export-xlsx 统一抽）
            if deliver_part_dir is not None:
                tip = "finalize_only" if fast else "fast_deliver"
                deliver_dir, msg = _try_deliver(
                    out_dir, pdf, deliver_part_dir, tip, doc_id=doc_id
                )
                status = "ok" if deliver_dir else "fail"
                if deliver_dir:
                    src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir)
                    _note_ok(src)
                else:
                    _note_fail()
                    rc = 1
            else:
                deliver_dir, msg, cat_st, missing = _deliver_by_fields(out_dir, pdf, doc_id, "")
                if cat_st == "ok":
                    status = "ok"
                    src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir or out_dir)
                    _note_ok(src)
                elif cat_st == "field_fail":
                    _note_fail(field=True)
                    status = "field_fail"
                    rc = 1
                else:
                    status = "ok"
                    src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir or out_dir)
                    _note_ok(src)
        elif rc == 0:
            _note_fail()
            status = "fail"
            msg = "exit=0_but_outputs_incomplete"
            rc = 1
            if fail_part_dir is not None:
                deliver_dir, msg = _try_deliver(
                    out_dir, pdf, fail_part_dir, msg, doc_id=doc_id
                )
        else:
            _note_fail()
            status = "fail"
            msg = f"exit={rc}"
            if fail_part_dir is not None and out_dir.exists():
                deliver_dir, msg = _try_deliver(
                    out_dir, pdf, fail_part_dir, msg, doc_id=doc_id
                )

        _save_item(doc_id, {
            "pdf": str(pdf), "status": status,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "returncode": rc, "message": msg or action,
            "deliver_dir": deliver_dir, "missing_fields": missing,
        }, {
            "doc_id": doc_id, "pdf": str(pdf), "status": status,
            "action": action, "returncode": rc, "out_dir": str(out_dir),
            "deliver_dir": deliver_dir, "message": msg,
        })

    all_jobs = finalize_jobs + run_jobs
    if args.backlog_first and finalize_jobs:
        print(
            f"\n[batch] backlog-first: 仅收尾 {len(finalize_jobs)} 份，"
            f"暂停 OCR {len(run_jobs)} 份（下轮正常 --resume 再跑）",
            flush=True,
        )
        run_jobs = []
        all_jobs = finalize_jobs
    if all_jobs:
        n_fin = len(finalize_jobs)
        n_run = len(run_jobs)
        if args.backlog_first:
            finalize_workers = min(24, max(16, n_fin))
        else:
            finalize_workers = min(16, max(workers * 2, 8, n_fin or 0))
        print(
            f"\n[batch] 待跑任务: {len(all_jobs)}  "
            f"(收尾={n_fin}  OCR={n_run})  "
            f"workers={workers}  finalize_workers={finalize_workers}"
            f"{' (auto)' if auto_workers else ''}",
            flush=True,
        )
        if workers == 1 and not auto_workers:
            for job in all_jobs:
                try:
                    if job.get("finalize_only"):
                        _finalize_run(job, 0, None)
                    else:
                        _mark_running(job["doc_id"])
                        rc = run_one(
                            job["pdf"], job["doc_id"], args, job["out_dir"],
                            stage_override=job["stage_override"],
                            gpu_id=job["gpu_id"],
                            gpu_ids=gpu_ids,
                        )
                        _finalize_run(job, rc, None)
                except Exception as e:
                    print(f"[error] {job['doc_id']}: {e}", flush=True)
                    _finalize_run(job, 1, e)
        else:
            limiter = None
            controller = None
            if auto_workers:
                from corelib.auto_workers import AutoWorkerController, ConcurrencyLimiter

                limiter = ConcurrencyLimiter(workers)

                def _on_adjust(old: int, new: int, m, reason: str):
                    print(
                        f"[auto-workers] {old}->{new}  ({reason}; {m.summary()}; "
                        f"in_use={limiter.in_use})",
                        flush=True,
                    )

                controller = AutoWorkerController(
                    limiter,
                    min_workers=workers_min,
                    max_workers=workers_max,
                    gpu_ids=gpu_ids,
                    interval_sec=args.workers_interval,
                    on_adjust=_on_adjust,
                )
                controller.start()
                print(
                    f"[auto-workers] 已启动  limit={workers}  range=[{workers_min},{workers_max}]  "
                    f"interval={args.workers_interval}s",
                    flush=True,
                )

            def _exec_finalize(job: dict):
                try:
                    _finalize_run(job, 0, None)
                    return job, 0, None
                except Exception as e:
                    _finalize_run(job, 1, e)
                    return job, 1, e

            def _exec_ocr_only(job: dict):
                """只跑 OCR，立刻释放 worker 槽；收尾交给 finalize 池。"""
                try:
                    _mark_running(job["doc_id"])
                    if limiter is not None:
                        limiter.acquire()
                    try:
                        rc = run_one(
                            job["pdf"], job["doc_id"], args, job["out_dir"],
                            stage_override=job["stage_override"],
                            gpu_id=job["gpu_id"],
                            gpu_ids=gpu_ids,
                        )
                        return job, rc, None
                    finally:
                        if limiter is not None:
                            limiter.release()
                except Exception as e:
                    return job, 1, e

            pool_size = workers_max if auto_workers else workers
            # OCR 与收尾分池：OCR 跑完立刻腾槽，避免交付/写 checkpoint 占满 4 路
            fin_ex = ThreadPoolExecutor(max_workers=finalize_workers)
            ocr_ex = ThreadPoolExecutor(max_workers=pool_size)
            try:
                futs = []
                futs.extend(fin_ex.submit(_exec_finalize, job) for job in finalize_jobs)
                ocr_futs = [ocr_ex.submit(_exec_ocr_only, job) for job in run_jobs]
                for fut in as_completed(ocr_futs):
                    job, rc, err = fut.result()
                    if err is not None:
                        print(f"[error] {job['doc_id']}: {err}", flush=True)
                    # 收尾异步，不占 OCR worker
                    futs.append(fin_ex.submit(_finalize_run, job, rc, err))
                for fut in as_completed(futs):
                    try:
                        res = fut.result()
                        # finalize_only 路径返回 tuple；_finalize_run 返回 None
                        if isinstance(res, tuple) and len(res) == 3 and res[2] is not None:
                            print(f"[error] {res[0]['doc_id']}: {res[2]}", flush=True)
                    except Exception as e:
                        print(f"[error] finalize: {e}", flush=True)
            finally:
                fin_ex.shutdown(wait=True)
                ocr_ex.shutdown(wait=True)
            if controller is not None:
                controller.stop()
        _flush_checkpoint(force=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if args.summary:
        summary_path = Path(args.summary)
    elif aux_root is not None:
        part_tag = deliver_part_dir.name if deliver_part_dir else stamp
        summary_path = aux_root / f"batch_summary_{part_tag}_{stamp}.csv"
    else:
        summary_path = ROOT / "output" / f"batch_summary_{stamp}.csv"
    # 按原始顺序重排汇总（并发完成顺序可能乱）
    order = {make_doc_id(p): i for i, p in enumerate(pdfs)}
    rows.sort(key=lambda r: order.get(r.get("doc_id", ""), 10**9))
    write_summary(rows, summary_path)

    print(f"\n========== 批量完成 ==========")
    print(
        f"  成功: {ok}  失败: {fail}（其中缺字段: {field_fail}）  "
        f"跳过: {skip}  延后超大件: {deferred}  合计: {len(pdfs)}"
    )
    print(f"  检查点: {ck_path}")
    print(f"  工作目录: {output_root}")
    print(f"  汇总: {summary_path}")
    if deferred:
        print(
            f"  延后说明: MediaBox 单边≥{args.mega_side_pt:g}pt 的扫描件已跳过；"
            f"后跑加 --deferred-only 或 --include-deferred"
        )
        if deliver_root is not None:
            print(f"  延后PDF目录: {derive_deferred_mega_dir(deliver_root)}")
    if deliver_part_dir is not None:
        print(f"  成功交付: {deliver_part_dir}")
        print(f"  失败交付: {fail_part_dir}")

    if args.export_xlsx:
        print("\n[batch] 导出入库 Excel（最终）...")
        _refresh_xlsx(force=True, label="final")

    # 延后不算失败
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
