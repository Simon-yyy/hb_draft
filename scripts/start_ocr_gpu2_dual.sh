#!/usr/bin/env bash
# 在 GPU 2 (新加 4090) 上启动两路常驻 PaddleOCR (PPStructureV3) 服务 (端口 9102 与 9103)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="$ROOT/.venv/bin/python"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "[ERROR] 未找到 Python 虚拟环境: $PYTHON_BIN"
  exit 1
fi

export CUDA_VISIBLE_DEVICES=2

start_instance() {
  local port="$1"
  local log_file="$LOG_DIR/ocr_service_gpu2_${port}.log"
  local pid_file="$LOG_DIR/ocr_service_gpu2_${port}.pid"

  if [[ -f "$pid_file" ]]; then
    local old_pid
    old_pid="$(cat "$pid_file" 2>/dev/null || true)"
    if [[ -n "$old_pid" ]] && kill -0 "$old_pid" 2>/dev/null; then
      echo "[WARN] 端口 $port 已在运行中 (PID: $old_pid)，跳过启动"
      return 0
    fi
    rm -f "$pid_file"
  fi

  echo "[INFO] 正在启动 GPU 2 OCR 实例 (端口: $port) ..."
  nohup "$PYTHON_BIN" "$ROOT/scripts/ocr_service.py" \
    --host 127.0.0.1 \
    --port "$port" \
    --preload > "$log_file" 2>&1 &

  local pid=$!
  echo "$pid" > "$pid_file"
  echo "[INFO] 实例已在后台运行 (PID: $pid), 日志: $log_file"
}

start_instance 9102
start_instance 9103

echo "[INFO] 等待两路实例加载模型与就绪健康检测 (最多 45 秒)..."
wait_ready() {
  local port="$1"
  local ok=0
  for i in $(seq 1 45); do
    if curl -s "http://127.0.0.1:${port}/health" | grep -q '"ready":\s*true'; then
      echo "[OK] 端口 $port 实例已就绪就绪 (ready=true)!"
      ok=1
      break
    fi
    sleep 1
  done
  if [[ $ok -ne 1 ]]; then
    echo "[ERROR] 端口 $port 实例启动超时，请查看对应日志: $LOG_DIR/ocr_service_gpu2_${port}.log"
    return 1
  fi
}

wait_ready 9102
wait_ready 9103

echo "=================================================="
echo "  GPU 2 两路 OCR 常驻服务已全部就绪！"
echo "  - http://127.0.0.1:9102 (PID: $(cat "$LOG_DIR/ocr_service_gpu2_9102.pid"))"
echo "  - http://127.0.0.1:9103 (PID: $(cat "$LOG_DIR/ocr_service_gpu2_9103.pid"))"
echo "=================================================="
