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
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LEGACY_STATE_DIR = ROOT / "output" / "_batch_state"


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


def _state_filename(input_dir: Path) -> str:
    key = str(input_dir.resolve()).lower().encode("utf-8", errors="ignore")
    digest = hashlib.md5(key).hexdigest()[:12]
    safe = re.sub(r"[^\w\-]+", "_", input_dir.name)[:40] or "batch"
    return f"{safe}_{digest}.json"


def _state_path(input_dir: Path, state_dir: Path | None = None) -> Path:
    base = state_dir if state_dir is not None else LEGACY_STATE_DIR
    return base / _state_filename(input_dir)


def default_aux_root(deliver_root: Path) -> Path:
    """交付根旁的「行标解析工作区」：放 _work / 检查点 / 清单，不污染仅含 part 的交付目录。"""
    return deliver_root.parent / "行标解析工作区"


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


def run_one(
    pdf: Path,
    doc_id: str,
    args,
    out_dir: Path,
    *,
    stage_override: str | None = None,
    gpu_id: int | None = None,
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
    gpu_tag = ""
    if gpu_id is not None:
        env["CUDA_VISIBLE_DEVICES"] = str(gpu_id)
        gpu_tag = f" gpu={gpu_id}"
    print(f"\n{'=' * 60}", flush=True)
    print(f"[batch] doc_id={doc_id}  stage={stage}{gpu_tag}", flush=True)
    print(f"[batch] pdf={pdf}", flush=True)
    print(f"[batch] out={out_dir}", flush=True)
    print(f"{'=' * 60}", flush=True)
    return subprocess.run(cmd, cwd=str(ROOT), env=env).returncode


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


def resolve_deliver_part_dir(input_dir: Path, deliver_root: Path | None) -> Path | None:
    """返回 .../已解析行标文件/已解析part_XXX ；未启用交付则 None。"""
    if deliver_root is None:
        return None
    part = derive_processed_part_name(input_dir)
    return deliver_root / part


def default_deliver_root(input_dir: Path) -> Path | None:
    """若输入在 .../行标文件/需解析行标_partX 下，默认交付到同级 已解析行标文件/。"""
    parent = input_dir.parent
    if parent.name == "行标文件":
        return parent.parent / "已解析行标文件"
    return None


def deliver_md_json(out_dir: Path, pdf: Path, target_parent: Path) -> tuple[Path, list[str]]:
    """把 out_dir 下全部 .md/.json 拷到 target_parent/<PDF同名文件夹>/。"""
    dest = target_parent / pdf.stem
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    if not out_dir.is_dir():
        return dest, copied
    for p in sorted(out_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in {".md", ".json"}:
            shutil.copy2(p, dest / p.name)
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
    import importlib
    import scripts.export_std_catalog as esc

    importlib.reload(esc)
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
                         "双 4090 建议先试 2~4；配合 --auto-workers 时为初始值）")
    ap.add_argument("--auto-workers", action="store_true",
                    help="按 GPU/内存实时自动调节并发（见 --workers-min/max）")
    ap.add_argument("--workers-min", type=int, default=2,
                    help="自动调节时并发下限（默认 2）")
    ap.add_argument("--workers-max", type=int, default=0,
                    help="自动调节时并发上限（默认 0=按 GPU 数×6，至少 8）")
    ap.add_argument("--workers-interval", type=float, default=20.0,
                    help="自动调节采样间隔秒（默认 20）")
    ap.add_argument("--gpus", default="auto",
                    help="使用的 GPU，如 0,1 或 auto（默认自动探测）")
    args = ap.parse_args()

    if args.force:
        args.resume = False
    workers = max(1, int(args.workers or 1))
    gpu_ids = parse_gpu_list(args.gpus)
    auto_workers = bool(args.auto_workers)
    workers_min = max(1, int(args.workers_min or 2))
    workers_max = int(args.workers_max or 0)
    if workers_max <= 0:
        workers_max = max(8, len(gpu_ids) * 6)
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
    deliver_part_dir = resolve_deliver_part_dir(input_dir, deliver_root)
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

    # 兼容旧工作目录：已解析行标文件/_work/<part>
    legacy_work_roots: list[Path] = []
    if deliver_root is not None and deliver_part_dir is not None:
        old = deliver_root / "_work" / deliver_part_dir.name
        if old.exists() and old.resolve() != output_root.resolve():
            legacy_work_roots.append(old)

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
    print(f"[batch] workers={workers}  gpus={gpu_ids}"
          f"{'  auto=[%d..%d] interval=%ss' % (workers_min, workers_max, args.workers_interval) if auto_workers else ''}")
    print(f"[batch] 成功交付: {deliver_part_dir or '(关闭)'}")
    print(f"[batch] 失败交付: {fail_part_dir or '(关闭)'}")
    if not pdfs:
        print("[error] 目录下没有 .pdf 文件。若在子目录，请加 --recursive")
        return 1

    rows = []
    ok = fail = skip = field_fail = 0
    catalog_ok_dirs: list[Path] = []
    ck_lock = threading.Lock()
    run_jobs: list[dict] = []
    xlsx_lock = threading.Lock()
    last_xlsx_count = 0
    refresh_every = max(0, int(args.xlsx_refresh_every or 0))

    xlsx_paths: list[Path] = []
    if args.export_xlsx:
        xlsx_paths = [ROOT / "output" / "标准入库清单.xlsx"]
        if aux_root is not None:
            part_tag = deliver_part_dir.name if deliver_part_dir else "batch"
            xlsx_paths.append(aux_root / f"标准入库清单_{part_tag}.xlsx")

    def _refresh_xlsx(force: bool = False, label: str = ""):
        nonlocal last_xlsx_count
        if not args.export_xlsx or not xlsx_paths:
            return
        with xlsx_lock:
            dirs = collect_catalog_ok_dirs(deliver_part_dir, catalog_ok_dirs)
            n = len(dirs)
            if not force:
                if refresh_every <= 0:
                    return
                if n <= last_xlsx_count:
                    return
                gained = n - last_xlsx_count
                # 每新增 refresh_every 条刷一次（按区间判断，避免全量扫描后长期不刷新）
                if gained < refresh_every:
                    if (n // refresh_every) <= (last_xlsx_count // refresh_every):
                        return
            export_catalog_xlsx(dirs, xlsx_paths, label=label or f"n={n}")
            last_xlsx_count = n

    def _try_deliver(out_dir: Path, pdf: Path, target_parent: Path | None, status_label: str) -> tuple[str, str]:
        if target_parent is None:
            return "", status_label
        try:
            dest, copied = deliver_md_json(out_dir, pdf, target_parent)
            print(f"[deliver] {dest}  ({len(copied)} files: {', '.join(copied)})", flush=True)
            if fail_part_dir is not None and target_parent == deliver_part_dir:
                stale = fail_part_dir / pdf.stem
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
                if parent is None:
                    continue
                cand = parent / pdf.stem
                if (cand / "ocr_text.md").exists():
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
            )
            return dest, msg, "ok", missing
        tip = f"missing_fields:{','.join(missing)}"
        print(f"[catalog][fail] {doc_id} 五字段均未采集到", flush=True)
        dest, msg = _try_deliver(
            out_dir if out_dir.is_dir() else catalog_src,
            pdf,
            fail_part_dir,
            f"{status_label}; {tip}".strip("; "),
        )
        return dest, msg, "field_fail", missing

    def _save_item(doc_id: str, item: dict, row: dict):
        nonlocal ok, fail, skip, field_fail
        with ck_lock:
            items[doc_id] = item
            rows.append(row)
            save_checkpoint(ck_path, state)

    # 第一遍：决定动作；skip 当场处理；需跑的进队列
    for idx, pdf in enumerate(pdfs, 1):
        doc_id = make_doc_id(pdf)
        out_dir = resolve_out_dir(doc_id, output_root, legacy_roots=legacy_work_roots)
        prev = items.get(doc_id) or {}
        ck_status = prev.get("status", "")
        action = decide_action(
            out_dir, args.stage,
            resume=args.resume, force=args.force,
            retry_failed=args.retry_failed, ck_status=ck_status,
        )
        print(f"\n[{idx}/{len(pdfs)}] {doc_id} → {action}", flush=True)

        if action == "skip":
            deliver_dir, msg, cat_st, missing = _deliver_by_fields(out_dir, pdf, doc_id, "already_done")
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
            "status": "running",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "returncode": None,
            "message": action,
            "out_dir": str(out_dir),
        }
        save_checkpoint(ck_path, state)
        run_jobs.append({
            "idx": idx,
            "pdf": pdf,
            "doc_id": doc_id,
            "out_dir": out_dir,
            "action": action,
            "stage_override": "2" if action == "stage2_only" else None,
            "gpu_id": gpu_ids[(len(run_jobs)) % len(gpu_ids)],
        })

    # 调度阶段结束后先刷一版（含已 skip 成功项）
    _refresh_xlsx(force=True, label="after-schedule")

    def _finalize_run(job: dict, rc: int, err: Exception | None):
        nonlocal ok, fail, field_fail
        pdf = job["pdf"]
        doc_id = job["doc_id"]
        out_dir = job["out_dir"]
        action = job["action"]
        stage_override = job["stage_override"]
        deliver_dir = ""
        missing: list[str] = []
        msg = ""

        if err is not None:
            fail += 1
            if fail_part_dir is not None and out_dir.exists():
                deliver_dir, _ = _try_deliver(out_dir, pdf, fail_part_dir, f"pipeline_error:{err}")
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

        if rc == 0 and pipeline_done(out_dir, args.stage if not stage_override else "all"):
            deliver_dir, msg, cat_st, missing = _deliver_by_fields(out_dir, pdf, doc_id, "")
            if cat_st == "ok":
                ok += 1
                status = "ok"
                src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir or out_dir)
                catalog_ok_dirs.append(src)
                _refresh_xlsx(label="incremental")
            elif cat_st == "field_fail":
                field_fail += 1
                fail += 1
                status = "field_fail"
                rc = 1
            else:
                ok += 1
                status = "ok"
                src = out_dir if (out_dir / "ocr_text.md").exists() else Path(deliver_dir or out_dir)
                catalog_ok_dirs.append(src)
                _refresh_xlsx(label="incremental")
        elif rc == 0:
            fail += 1
            status = "fail"
            msg = "exit=0_but_outputs_incomplete"
            rc = 1
            if fail_part_dir is not None:
                deliver_dir, msg = _try_deliver(out_dir, pdf, fail_part_dir, msg)
        else:
            fail += 1
            status = "fail"
            msg = f"exit={rc}"
            if fail_part_dir is not None and out_dir.exists():
                deliver_dir, msg = _try_deliver(out_dir, pdf, fail_part_dir, msg)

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

    if run_jobs:
        print(f"\n[batch] 待跑任务: {len(run_jobs)}  workers={workers}"
              f"{' (auto)' if auto_workers else ''}", flush=True)
        if workers == 1 and not auto_workers:
            for job in run_jobs:
                try:
                    rc = run_one(
                        job["pdf"], job["doc_id"], args, job["out_dir"],
                        stage_override=job["stage_override"],
                        gpu_id=job["gpu_id"],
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

            def _exec(job: dict):
                if limiter is not None:
                    limiter.acquire()
                try:
                    rc = run_one(
                        job["pdf"], job["doc_id"], args, job["out_dir"],
                        stage_override=job["stage_override"],
                        gpu_id=job["gpu_id"],
                    )
                    return job, rc, None
                except Exception as e:
                    return job, 1, e
                finally:
                    if limiter is not None:
                        limiter.release()

            pool_size = workers_max if auto_workers else workers
            with ThreadPoolExecutor(max_workers=pool_size) as ex:
                futs = [ex.submit(_exec, job) for job in run_jobs]
                for fut in as_completed(futs):
                    job, rc, err = fut.result()
                    if err is not None:
                        print(f"[error] {job['doc_id']}: {err}", flush=True)
                    _finalize_run(job, rc, err)
            if controller is not None:
                controller.stop()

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
    print(f"  成功: {ok}  失败: {fail}（其中缺字段: {field_fail}）  跳过: {skip}  合计: {len(pdfs)}")
    print(f"  检查点: {ck_path}")
    print(f"  工作目录: {output_root}")
    print(f"  汇总: {summary_path}")
    if deliver_part_dir is not None:
        print(f"  成功交付: {deliver_part_dir}")
        print(f"  失败交付: {fail_part_dir}")

    if args.export_xlsx:
        print("\n[batch] 导出入库 Excel（最终）...")
        _refresh_xlsx(force=True, label="final")

    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
