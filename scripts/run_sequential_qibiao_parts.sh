#!/bin/bash
# 企标全量串行：需解析企标_part001 … partNNN（每卷约 5000）
# 用法：
#   bash scripts/run_sequential_qibiao_parts.sh           # 从 part001 跑到末卷
#   bash scripts/run_sequential_qibiao_parts.sh 3          # 从 part003 起
#   bash scripts/run_sequential_qibiao_parts.sh 1 5        # 只跑 part001～005
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
SCRIPT="$ROOT/scripts/batch_run.py"
PART_ROOT="/mnt/std_bk/标准文件解析/企标解析工作区/需解析企标_分卷"
WORK_BASE="/mnt/std_bk/标准文件解析/企标解析工作区/_work"
DELIVER="/mnt/std_bk/标准文件解析/企标文件"
LOG_DIR="$ROOT/logs"

START="${1:-1}"
END="${2:-0}"

if [[ ! -x "$PY" ]]; then
  echo "[error] python venv 不存在: $PY" >&2
  exit 1
fi

mapfile -t PARTS < <(ls -d "$PART_ROOT"/需解析企标_part* 2>/dev/null | sort)
if [[ ${#PARTS[@]} -eq 0 ]]; then
  echo "[error] 无分卷目录: $PART_ROOT/需解析企标_part*" >&2
  exit 1
fi

mkdir -p "$LOG_DIR" "$WORK_BASE" \
  /mnt/std_bk/标准文件解析/企标解析工作区/_batch_state \
  /mnt/std_bk/标准文件解析/失败数据_企标文件 \
  "$DELIVER"

run_one() {
  local part_dir="$1"
  local name
  name="$(basename "$part_dir")"
  local log="$LOG_DIR/企标全量_${name}.log"
  local work="$WORK_BASE/${name}"
  mkdir -p "$work"
  echo "=================================================="
  echo "[$(date '+%F %T')] 开始 $name  →  $log"
  echo "=================================================="
  PYTHONPATH="$ROOT:${PYTHONPATH:-}" \
  OCR_HTTP_DISABLE=1 OCR_CONCURRENCY=4 \
    "$PY" -u "$SCRIPT" "$part_dir" \
      --deliver-root "$DELIVER" \
      --deliver-flat \
      --output-root "$work" \
      --engine paddle --workers "${WORKERS:-4}" --gpus "${GPUS:-2}" --resume --retry-failed --no-audit \
      --job-timeout-sec 600 --hang-idle-sec 600 --job-retries 2 \
      >>"$log" 2>&1 || rc=$?
  rc=${rc:-0}
  echo "[$(date '+%F %T')] 完成 $name (batch_exit=$rc)"
  # 有失败件时 batch_run 可能非 0；不中断后续分卷
  unset rc
}

for part_dir in "${PARTS[@]}"; do
  base="$(basename "$part_dir")"
  num="${base##*part}"
  num=$((10#$num))
  if (( num < START )); then
    continue
  fi
  if (( END > 0 && num > END )); then
    break
  fi
  # 分卷尚未建好（空目录）则跳过等待下一轮
  cnt=$(find "$part_dir" -maxdepth 1 -type f | wc -l)
  if (( cnt == 0 )); then
    echo "[skip] $base 尚无文件，停止串行（后续分卷可能仍在建队）"
    exit 0
  fi
  run_one "$part_dir"
done

echo "=================================================="
echo "[ALL DONE] 企标串行分卷已跑完（本轮范围 start=$START end=${END:-末}）"
echo "=================================================="
