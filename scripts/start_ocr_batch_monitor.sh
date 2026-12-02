#!/bin/bash
# 启动 OCR 批跑异常监控（常驻）
# 用法：
#   bash scripts/start_ocr_batch_monitor.sh
#   bash scripts/start_ocr_batch_monitor.sh --no-kill-orphan
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"
LOG="$ROOT/logs/ocr_batch_monitor.log"
PIDFILE="$ROOT/logs/ocr_batch_monitor.pid"
mkdir -p "$ROOT/logs"

if [[ -f "$PIDFILE" ]]; then
  old=$(cat "$PIDFILE" || true)
  if [[ -n "${old:-}" ]] && kill -0 "$old" 2>/dev/null; then
    echo "[monitor] 已在运行 pid=$old"
    exit 0
  fi
fi

nohup "$PY" -u "$ROOT/scripts/monitor_ocr_batch.py" "$@" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
echo "[monitor] started pid=$(cat "$PIDFILE") log=$LOG"
