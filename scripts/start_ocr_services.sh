#!/bin/bash
# 启动双卡 4 实例常驻 OCR 高并发集群（每卡 2 份模型，总计 4 实例 + 8 线程）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
LOGDIR="$ROOT/logs"
mkdir -p "$LOGDIR"

nvidia-smi >/dev/null || {
  echo "nvidia-smi failed — fix GPU first"
  exit 1
}

stop_port() {
  local port=$1
  local pids
  pids=$(ss -ltnp 2>/dev/null | awk -v p=":$port" '$4 ~ p {print}' | sed -n 's/.*pid=\([0-9]*\).*//p' | sort -u)
  if [[ -z "$pids" ]]; then
    pids=$(pgrep -f "ocr_service.py --host .* --port $port" || true)
  fi
  for pid in $pids; do
    kill "$pid" 2>/dev/null || true
  done
  sleep 1
  for pid in $pids; do
    kill -9 "$pid" 2>/dev/null || true
  done
}

echo "=== stop old ocr services (9100, 9101, 9102, 9103) ==="
stop_port 9100
stop_port 9101
stop_port 9102
stop_port 9103
pkill -f 'scripts/ocr_service.py' 2>/dev/null || true
sleep 1

cd "$ROOT"
echo "=== start GPU0 :9100 & :9102 ==="
CUDA_VISIBLE_DEVICES=0 nohup "$PY" scripts/ocr_service.py --host 127.0.0.1 --port 9100 >"$LOGDIR/ocr_service_gpu0_9100.log" 2>&1 &
echo $! | tee "$LOGDIR/ocr_service_gpu0_9100.pid"
CUDA_VISIBLE_DEVICES=0 nohup "$PY" scripts/ocr_service.py --host 127.0.0.1 --port 9102 >"$LOGDIR/ocr_service_gpu0_9102.log" 2>&1 &
echo $! | tee "$LOGDIR/ocr_service_gpu0_9102.pid"

echo "=== start GPU1 :9101 & :9103 ==="
CUDA_VISIBLE_DEVICES=1 nohup "$PY" scripts/ocr_service.py --host 127.0.0.1 --port 9101 >"$LOGDIR/ocr_service_gpu1_9101.log" 2>&1 &
echo $! | tee "$LOGDIR/ocr_service_gpu1_9101.pid"
CUDA_VISIBLE_DEVICES=1 nohup "$PY" scripts/ocr_service.py --host 127.0.0.1 --port 9103 >"$LOGDIR/ocr_service_gpu1_9103.log" 2>&1 &
echo $! | tee "$LOGDIR/ocr_service_gpu1_9103.pid"

echo "=== wait ready ==="
for i in $(seq 1 120); do
  ok0=$(curl -sf http://127.0.0.1:9100/health 2>/dev/null | grep -c '"ready": true' || true)
  ok1=$(curl -sf http://127.0.0.1:9101/health 2>/dev/null | grep -c '"ready": true' || true)
  ok2=$(curl -sf http://127.0.0.1:9102/health 2>/dev/null | grep -c '"ready": true' || true)
  ok3=$(curl -sf http://127.0.0.1:9103/health 2>/dev/null | grep -c '"ready": true' || true)
  if [[ "$ok0" -ge 1 && "$ok1" -ge 1 && "$ok2" -ge 1 && "$ok3" -ge 1 ]]; then
    curl -s http://127.0.0.1:9100/health; echo
    curl -s http://127.0.0.1:9101/health; echo
    curl -s http://127.0.0.1:9102/health; echo
    curl -s http://127.0.0.1:9103/health; echo
    exit 0
  fi
  sleep 2
done
echo "timeout waiting for 4 services"
exit 1
