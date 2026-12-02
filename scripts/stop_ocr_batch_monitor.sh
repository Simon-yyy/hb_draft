#!/bin/bash
# 停止 OCR 批跑异常监控
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDFILE="$ROOT/logs/ocr_batch_monitor.pid"
if [[ -f "$PIDFILE" ]]; then
  pid=$(cat "$PIDFILE" || true)
  if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 1
    kill -9 "$pid" 2>/dev/null || true
    echo "[monitor] stopped pid=$pid"
  else
    echo "[monitor] 无运行中进程"
  fi
  rm -f "$PIDFILE"
else
  # 兜底
  pkill -f 'monitor_ocr_batch.py' 2>/dev/null || echo "[monitor] 未找到进程"
fi
