#!/usr/bin/env bash
# 停止 GPU 2 上的两路常驻 OCR 服务 (端口 9102 与 9103)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOG_DIR="$ROOT/logs"

stop_instance() {
  local port="$1"
  local pid_file="$LOG_DIR/ocr_service_gpu2_${port}.pid"

  if [[ -f "$pid_file" ]]; then
    local pid
    pid="$(cat "$pid_file" 2>/dev/null || true)"
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      echo "[INFO] 正在终止 GPU 2 OCR 实例 (端口: $port, PID: $pid) ..."
      kill "$pid" 2>/dev/null || true
      sleep 1
      if kill -0 "$pid" 2>/dev/null; then
        kill -9 "$pid" 2>/dev/null || true
      fi
      echo "[OK] 端口 $port 已停止"
    else
      echo "[WARN] 端口 $port 未在运行"
    fi
    rm -f "$pid_file"
  else
    # 兜底按端口杀
    local pids
    pids=$(lsof -ti :"$port" 2>/dev/null || true)
    if [[ -n "$pids" ]]; then
      echo "[INFO] 根据端口清理残留进程: $pids"
      kill -9 $pids 2>/dev/null || true
    fi
  fi
}

stop_instance 9102
stop_instance 9103
echo "[OK] GPU 2 OCR 服务已全部停止"
