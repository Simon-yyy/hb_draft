#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OCR / batch_run 异常监控（常驻）。

监控：
  - ppid=1 的 orphan parse.py（可自动 SIGKILL）
  - GPU 显存打满且利用率近零（假满）
  - batch_run / 串行脚本掉线（对照近期日志）
  - 企标检查点 fail 飙升
  - 主日志长时间无更新

用法：
  python3 scripts/monitor_ocr_batch.py
  python3 scripts/monitor_ocr_batch.py --once
  python3 scripts/monitor_ocr_batch.py --no-kill-orphan
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOG = ROOT / "logs" / "ocr_batch_monitor.log"
DEFAULT_STATE = ROOT / "logs" / "ocr_batch_monitor_state.json"
SEQ_LOG = ROOT / "logs" / "企标全量_串行.log"
PART_LOG_GLOB = "企标全量_需解析企标_part*.log"
CKPT_DIR = Path("/mnt/std_bk/标准文件解析/企标解析工作区/_batch_state")
MARKER = "企业标准多模态体检系统"


@dataclass
class Alert:
    kind: str
    level: str
    message: str
    detail: dict = field(default_factory=dict)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {"ts": _now(), **event}
    line = json.dumps(event, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    level = event.get("level", "info")
    kind = event.get("kind", "")
    msg = event.get("message", "")
    prefix = {"info": "[info]", "warn": "[warn]", "error": "[ERROR]", "action": "[action]"}.get(
        level, "[info]"
    )
    print(f"{event['ts']} {prefix} {kind}: {msg}", flush=True)


def _read_cmdline(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def _read_ppid(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rparen = stat.rfind(")")
        fields = stat[rparen + 2 :].split()
        return int(fields[1])
    except (OSError, ValueError, IndexError):
        return None


def _proc_age_sec(pid: int) -> float | None:
    try:
        out = subprocess.check_output(
            ["ps", "-o", "etimes=", "-p", str(pid)], text=True, stderr=subprocess.DEVNULL
        ).strip()
        return float(out) if out else None
    except Exception:
        return None


def list_marker_procs() -> list[dict]:
    """列出与多模态体检系统相关的进程。"""
    rows: list[dict] = []
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            pid = int(name)
            cmd = _read_cmdline(pid)
            if MARKER not in cmd and "run_sequential_qibiao" not in cmd and "batch_run.py" not in cmd:
                continue
            if not any(
                k in cmd
                for k in (
                    "parse.py",
                    "batch_run.py",
                    "run_all.py",
                    "stage1_ocr",
                    "run_sequential_qibiao",
                    "monitor_ocr_batch",
                )
            ):
                continue
            if "monitor_ocr_batch" in cmd:
                continue
            ppid = _read_ppid(pid)
            kind = "other"
            if "parse.py" in cmd:
                kind = "parse"
            elif "batch_run.py" in cmd:
                kind = "batch_run"
            elif "run_sequential_qibiao" in cmd:
                kind = "sequential"
            elif "run_all.py" in cmd:
                kind = "run_all"
            elif "stage1_ocr" in cmd:
                kind = "stage1"
            rows.append(
                {
                    "pid": pid,
                    "ppid": ppid,
                    "kind": kind,
                    "cmd": cmd[:240],
                    "age_sec": _proc_age_sec(pid),
                    "orphan": ppid == 1 and kind == "parse",
                }
            )
    except OSError:
        pass
    return rows


def gpu_stats() -> list[dict]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=index,memory.used,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return []
    rows = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            idx, used, total, util = int(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])
        except ValueError:
            continue
        rows.append(
            {
                "index": idx,
                "mem_used_mib": used,
                "mem_total_mib": total,
                "util": util,
                "mem_pct": (used / total * 100.0) if total else 0.0,
            }
        )
    return rows


def newest_part_log(log_dir: Path) -> Path | None:
    cands = sorted(log_dir.glob(PART_LOG_GLOB), key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0] if cands else None


def newest_ckpt(ckpt_dir: Path) -> Path | None:
    if not ckpt_dir.is_dir():
        return None
    cands = sorted(ckpt_dir.glob("需解析企标_part*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0] if cands else None


def ckpt_status_counts(path: Path) -> dict[str, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    items = data.get("items") or {}
    return dict(Counter((v.get("status") if isinstance(v, dict) else "?") for v in items.values()))


def load_state(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def kill_orphans(orphans: list[dict], log_path: Path, min_age_sec: float) -> list[Alert]:
    alerts: list[Alert] = []
    for p in orphans:
        age = p.get("age_sec") or 0
        if age < min_age_sec:
            continue
        pid = int(p["pid"])
        try:
            os.kill(pid, signal.SIGKILL)
            msg = f"已 SIGKILL orphan parse pid={pid} age={age:.0f}s"
            alerts.append(Alert("orphan_killed", "action", msg, {"pid": pid, "cmd": p.get("cmd")}))
            _log(log_path, {"kind": "orphan_killed", "level": "action", "message": msg, "detail": {"pid": pid}})
        except (ProcessLookupError, PermissionError, OSError) as e:
            msg = f"杀 orphan 失败 pid={pid}: {e}"
            alerts.append(Alert("orphan_kill_fail", "error", msg, {"pid": pid}))
            _log(log_path, {"kind": "orphan_kill_fail", "level": "error", "message": msg})
    return alerts


def check_once(args, state: dict) -> tuple[list[Alert], dict]:
    alerts: list[Alert] = []
    procs = list_marker_procs()
    orphans = [p for p in procs if p.get("orphan")]
    batch_runs = [p for p in procs if p["kind"] == "batch_run"]
    sequentials = [p for p in procs if p["kind"] == "sequential"]
    parses_live = [p for p in procs if p["kind"] == "parse" and not p.get("orphan")]

    # orphan
    aged = [p for p in orphans if (p.get("age_sec") or 0) >= args.orphan_min_age_sec]
    if aged:
        alerts.append(
            Alert(
                "orphan_parse",
                "error",
                f"发现 {len(aged)} 个 orphan parse.py（age≥{args.orphan_min_age_sec:.0f}s）",
                {"pids": [p["pid"] for p in aged], "ages": [p.get("age_sec") for p in aged]},
            )
        )
        if args.kill_orphan:
            alerts.extend(kill_orphans(aged, Path(args.log), args.orphan_min_age_sec))

    # GPU fake-full
    gpus = gpu_stats()
    for g in gpus:
        if g["index"] == 2 and args.ignore_gpu2:
            continue
        if g["mem_pct"] >= args.gpu_mem_pct and g["util"] <= args.gpu_util_max:
            key = f"gpu_full_{g['index']}"
            since = state.get(key)
            now = time.time()
            if since is None:
                state[key] = now
            elif now - float(since) >= args.gpu_full_sec:
                if batch_runs or parses_live or orphans:
                    alerts.append(
                        Alert(
                            "gpu_fake_full",
                            "warn",
                            f"GPU{g['index']} 显存{g['mem_pct']:.0f}% util={g['util']:.0f}% "
                            f"已持续≥{args.gpu_full_sec:.0f}s",
                            g,
                        )
                    )
        else:
            state.pop(f"gpu_full_{g['index']}", None)

    # batch dropped vs recent log activity
    part_log = newest_part_log(ROOT / "logs")
    log_fresh = False
    if part_log and part_log.exists():
        age = time.time() - part_log.stat().st_mtime
        log_fresh = age <= args.log_stale_sec
        if batch_runs and age > args.log_stale_sec:
            alerts.append(
                Alert(
                    "log_stale",
                    "warn",
                    f"batch_run 在跑但日志 {part_log.name} 已 {age/60:.1f} 分钟无更新",
                    {"log": str(part_log), "age_sec": age},
                )
            )
        if (not batch_runs) and log_fresh and (SEQ_LOG.exists() and "开始" in SEQ_LOG.read_text(encoding="utf-8", errors="replace")[-2000:]):
            # 串行日志末尾刚写了开始，但 batch 已不在
            seq_age = time.time() - SEQ_LOG.stat().st_mtime
            if seq_age < args.log_stale_sec:
                alerts.append(
                    Alert(
                        "batch_missing",
                        "error",
                        "串行/分卷日志近期有活动，但未发现 batch_run 进程",
                        {"part_log": str(part_log) if part_log else "", "seq_age_sec": seq_age},
                    )
                )

    # fail spike from checkpoint
    ckpt = newest_ckpt(CKPT_DIR)
    if ckpt and ckpt.exists():
        counts = ckpt_status_counts(ckpt)
        fail_n = int(counts.get("fail", 0))
        prev = state.get("ckpt_fail")
        prev_ts = state.get("ckpt_fail_ts")
        now = time.time()
        if prev is not None and prev_ts is not None:
            dt = now - float(prev_ts)
            delta = fail_n - int(prev)
            if dt <= args.fail_window_sec and delta >= args.fail_spike:
                alerts.append(
                    Alert(
                        "fail_spike",
                        "warn",
                        f"检查点 fail +{delta}（{dt/60:.0f} 分钟内），当前 fail={fail_n}",
                        {"ckpt": str(ckpt), "counts": counts, "delta": delta},
                    )
                )
        state["ckpt_fail"] = fail_n
        state["ckpt_fail_ts"] = now
        state["ckpt_counts"] = counts
        state["ckpt_path"] = str(ckpt)

    # 企标交付命名防呆巡检：确保企标目录严格以 Q 开头
    qibiao_deliver = Path("/mnt/std_bk/标准文件解析/企标文件")
    if qibiao_deliver.exists():
        bad_dirs = [
            d.name for d in qibiao_deliver.iterdir()
            if d.is_dir() and not d.name.upper().startswith("Q") and d.name != "延后处理_超大扫描"
        ]
        if bad_dirs:
            alerts.append(
                Alert(
                    "qibiao_name_violation",
                    "error",
                    f"发现 {len(bad_dirs)} 个非 Q 开头的企标交付目录，存在命名污染风险",
                    {"bad_dirs": bad_dirs[:10]},
                )
            )

    # heartbeat summary
    state["last_check"] = _now()
    state["batch_run_n"] = len(batch_runs)
    state["parse_live_n"] = len(parses_live)
    state["orphan_n"] = len(orphans)
    state["gpus"] = gpus

    return alerts, state


def main() -> int:
    ap = argparse.ArgumentParser(description="OCR batch 异常监控")
    ap.add_argument("--interval", type=float, default=60.0, help="轮询秒数（默认 60）")
    ap.add_argument("--once", action="store_true", help="只跑一轮")
    ap.add_argument("--log", default=str(DEFAULT_LOG))
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--kill-orphan", dest="kill_orphan", action="store_true", default=True)
    ap.add_argument("--no-kill-orphan", dest="kill_orphan", action="store_false")
    ap.add_argument("--orphan-min-age-sec", type=float, default=60.0,
                    help="orphan 存活超过该秒才杀/告警（默认 60；看门狗 600s 后不应再残留）")
    ap.add_argument("--gpu-mem-pct", type=float, default=90.0)
    ap.add_argument("--gpu-util-max", type=float, default=3.0)
    ap.add_argument("--gpu-full-sec", type=float, default=180.0)
    ap.add_argument("--ignore-gpu2", action="store_true", default=True)
    ap.add_argument("--log-stale-sec", type=float, default=900.0)
    ap.add_argument("--fail-spike", type=int, default=30)
    ap.add_argument("--fail-window-sec", type=float, default=1800.0)
    args = ap.parse_args()

    log_path = Path(args.log)
    state_path = Path(args.state)
    state = load_state(state_path)
    _log(
        log_path,
        {
            "kind": "monitor_start",
            "level": "info",
            "message": f"启动 interval={args.interval}s kill_orphan={args.kill_orphan}",
            "detail": {"pid": os.getpid()},
        },
    )

    while True:
        try:
            alerts, state = check_once(args, state)
            save_state(state_path, state)
            if not alerts:
                _log(
                    log_path,
                    {
                        "kind": "heartbeat",
                        "level": "info",
                        "message": (
                            f"ok batch={state.get('batch_run_n', 0)} "
                            f"parse={state.get('parse_live_n', 0)} "
                            f"orphan={state.get('orphan_n', 0)}"
                        ),
                        "detail": {
                            "ckpt": state.get("ckpt_counts"),
                            "gpus": [
                                {
                                    "i": g.get("index"),
                                    "mem_pct": round(g.get("mem_pct", 0), 1),
                                    "util": g.get("util"),
                                }
                                for g in (state.get("gpus") or [])
                            ],
                        },
                    },
                )
            else:
                for a in alerts:
                    if a.kind == "orphan_killed":
                        continue  # 已在 kill 时写过
                    _log(
                        log_path,
                        {
                            "kind": a.kind,
                            "level": a.level,
                            "message": a.message,
                            "detail": a.detail,
                        },
                    )
        except Exception as e:
            _log(
                log_path,
                {
                    "kind": "monitor_error",
                    "level": "error",
                    "message": f"{type(e).__name__}: {e}",
                },
            )
        if args.once:
            break
        time.sleep(max(5.0, float(args.interval)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
