#!/usr/bin/env bash
# 监控显卡掉线 / 显存持续打满；出问题则自动软修 GPU，并以 workers=6 本地模式续跑当前批次
# 降并发条件：任一侧显存连续 >=VRAM_HIGH_MIB（默认 23000≈23GB）达到 VRAM_HIGH_STREAK 次采样
# 用法：
#   INTERVAL=30 ./monitor_gpu_oom.sh
#   切批次时用环境变量覆盖 BATCH_LOG / INPUT_DIR / CHECKPOINT 等
# 停止：kill $(cat ~/std_datadraft/logs/monitor_gpu_oom.pid)
set -u

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${ROOT:-$PROJECT_ROOT}"
LOG_DIR="${LOG_DIR:-$ROOT/logs}"
BATCH_LOG="${BATCH_LOG:-$LOG_DIR/part010_full_w8.log}"
BATCH_PID_FILE="${BATCH_PID_FILE:-$LOG_DIR/part010_full_w8.pid}"
ALERT_LOG="${ALERT_LOG:-$LOG_DIR/monitor_gpu_oom.log}"
STATUS_FILE="${STATUS_FILE:-$LOG_DIR/monitor_gpu_oom.status}"
PID_FILE="${PID_FILE:-$LOG_DIR/monitor_gpu_oom.pid}"
INTERVAL="${INTERVAL:-30}"
EXPECT_GPUS="${EXPECT_GPUS:-2}"
RECOVERY_WORKERS="${RECOVERY_WORKERS:-6}"
COOLDOWN_SEC="${COOLDOWN_SEC:-900}"          # 两次自动恢复最短间隔
MAX_AUTO_RECOVER="${MAX_AUTO_RECOVER:-8}"    # 本监控进程最多自动恢复次数
VRAM_HIGH_MIB="${VRAM_HIGH_MIB:-23000}"      # ≈23GB
VRAM_HIGH_STREAK="${VRAM_HIGH_STREAK:-3}"    # 连续 N 次采样都超阈值才降（默认约 90s）
INPUT_DIR="${INPUT_DIR:-/mnt/tra_bk/行标文件/需解析行标_part010}"
OUTPUT_ROOT="${OUTPUT_ROOT:-$ROOT/output/_work/已解析part_010}"
DELIVER_ROOT="${DELIVER_ROOT:-$ROOT/已解析行标文件}"
CHECKPOINT="${CHECKPOINT:-$ROOT/output/_batch_state/part010_full_w8.json}"
PY="${PY:-$ROOT/.venv/bin/python}"

mkdir -p "$LOG_DIR"
echo $$ >"$PID_FILE"

ts() { date '+%Y-%m-%d %H:%M:%S'; }

alert() {
  local msg="$1"
  local line="[$(ts)] ALERT $msg"
  echo "$line" | tee -a "$ALERT_LOG"
  if command -v notify-send >/dev/null 2>&1; then
    notify-send -u critical "GPU/OOM 监控" "$msg" 2>/dev/null || true
  fi
}

info() {
  echo "[$(ts)] $*" | tee -a "$ALERT_LOG"
}

gpu_healthy() {
  local smi_out gpu_count
  smi_out=$(nvidia-smi -L 2>&1) || return 1
  gpu_count=$(printf '%s\n' "$smi_out" | grep -c '^GPU ' || true)
  [[ "$gpu_count" -ge "$EXPECT_GPUS" ]] || return 1
  [[ -e /dev/nvidia0 && -e /dev/nvidia1 && -e /dev/nvidiactl ]] || return 1
  return 0
}

stop_current_batch() {
  info "停止当前 batch / parse / stage1 ..."
  local bp=""
  [[ -f "$BATCH_PID_FILE" ]] && bp=$(cat "$BATCH_PID_FILE" 2>/dev/null || true)
  if [[ -n "${bp:-}" ]] && kill -0 "$bp" 2>/dev/null; then
    pgrep -P "$bp" 2>/dev/null | while read -r c; do
      pgrep -P "$c" 2>/dev/null | while read -r gc; do kill -9 "$gc" 2>/dev/null || true; done
      kill -9 "$c" 2>/dev/null || true
    done
    kill -9 "$bp" 2>/dev/null || true
  fi
  # 从 INPUT_DIR / OUTPUT_ROOT 推导匹配串
  local in_base out_base
  in_base=$(basename "$INPUT_DIR")
  out_base=$(basename "$OUTPUT_ROOT")
  pkill -9 -f "scripts/batch_run.py .*${in_base}" 2>/dev/null || true
  pkill -9 -f "${out_base}.*(parse\\.py|stage1_ocr|run_all\\.py)" 2>/dev/null || true
  ps -ef | awk -v pat="scripts/batch_run.py .*${in_base}" '$0 ~ pat && !/awk/ {print $2}' \
    | while read -r p; do kill -9 "$p" 2>/dev/null || true; done
  ps -ef | awk -v pat="${out_base}" '$0 ~ pat && /(parse\.py|stage1_ocr|run_all\.py)/ && !/awk/ {print $2}' \
    | while read -r p; do kill -9 "$p" 2>/dev/null || true; done
  sleep 2
}

soft_fix_gpu() {
  info "软修 GPU：nvidia-modprobe（不卸模块）"
  nvidia-modprobe -u -c=0 2>/dev/null || true
  nvidia-modprobe -c=0 2>/dev/null || true
  nvidia-modprobe -c=1 2>/dev/null || true
  sudo -n nvidia-modprobe -u -c=0 2>/dev/null || true
  sudo -n nvidia-modprobe -c=0 2>/dev/null || true
  sudo -n nvidia-modprobe -c=1 2>/dev/null || true
  sudo -n nvidia-modprobe 2>/dev/null || true
  # 尝试重建常见节点（无 root 可能失败，忽略）
  local maj=195 uvm=234
  [[ -e /dev/nvidiactl ]] || mknod -m 666 /dev/nvidiactl c "$maj" 255 2>/dev/null || true
  [[ -e /dev/nvidia0 ]] || mknod -m 666 /dev/nvidia0 c "$maj" 0 2>/dev/null || true
  [[ -e /dev/nvidia1 ]] || mknod -m 666 /dev/nvidia1 c "$maj" 1 2>/dev/null || true
  [[ -e /dev/nvidia-uvm ]] || mknod -m 666 /dev/nvidia-uvm c "$uvm" 0 2>/dev/null || true
  sleep 2
}

wait_gpu() {
  local i
  for i in $(seq 1 30); do
    if gpu_healthy; then
      info "GPU 已恢复 (wait=${i})"
      return 0
    fi
    soft_fix_gpu
    sleep 3
  done
  return 1
}

start_batch_recovery_workers() {
  info "以 workers=${RECOVERY_WORKERS} 本地模式续跑 $(basename "$INPUT_DIR")"
  if [[ -f "$BATCH_LOG" ]]; then
    mv "$BATCH_LOG" "${BATCH_LOG}.bak_autorecover_$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
  fi
  # 确保不走 HTTP
  bash "$ROOT/scripts/stop_ocr_services.sh" 2>/dev/null || true
  cd "$ROOT"
  nohup env -u OCR_HTTP_FORCE -u OCR_HTTP_URL -u OCR_HTTP_URLS \
    OCR_HTTP_DISABLE=1 OCR_ADAPTIVE_DPI=1 \
    "$PY" scripts/batch_run.py "$INPUT_DIR" \
    --resume --no-audit --export-xlsx --xlsx-refresh-every 0 \
    --workers "$RECOVERY_WORKERS" --gpus 0,1 \
    --output-root "$OUTPUT_ROOT" \
    --deliver-root "$DELIVER_ROOT" \
    --checkpoint "$CHECKPOINT" \
    >"$BATCH_LOG" 2>&1 &
  echo $! >"$BATCH_PID_FILE"
  info "已启动 batch pid=$(cat "$BATCH_PID_FILE") workers=$RECOVERY_WORKERS xlsx_refresh=0(仅收尾)"
  VRAM_STREAK=0
}

auto_recover() {
  local reason="$1"
  local now
  now=$(date +%s)

  if [[ "$AUTO_COUNT" -ge "$MAX_AUTO_RECOVER" ]]; then
    alert "AUTO_RECOVER_SKIP 已达上限 ${MAX_AUTO_RECOVER} 次，请人工处理: $reason"
    return 1
  fi
  if [[ -n "${LAST_RECOVER_TS:-}" ]] && (( now - LAST_RECOVER_TS < COOLDOWN_SEC )); then
    alert "AUTO_RECOVER_COOLDOWN 距上次恢复仅 $((now - LAST_RECOVER_TS))s < ${COOLDOWN_SEC}s，跳过: $reason"
    return 1
  fi

  AUTO_COUNT=$((AUTO_COUNT + 1))
  LAST_RECOVER_TS=$now
  alert "AUTO_RECOVER_BEGIN (#${AUTO_COUNT}) reason=$reason → stop + softfix + workers=${RECOVERY_WORKERS}"
  printf 'recovering %s %s\n' "$(ts)" "$reason" >"$STATUS_FILE"

  stop_current_batch
  soft_fix_gpu
  if ! wait_gpu; then
    alert "AUTO_RECOVER_FAIL GPU 软修失败，未重启 batch（请人工 nvidia-modprobe / 检查驱动）"
    printf 'ALERT %s GPU_FIX_FAILED\n' "$(ts)" >"$STATUS_FILE"
    return 1
  fi

  start_batch_recovery_workers
  alert "AUTO_RECOVER_DONE (#${AUTO_COUNT}) batch=$(cat "$BATCH_PID_FILE") workers=$RECOVERY_WORKERS"
  printf 'ok %s recovered_workers=%s\n' "$(ts)" "$RECOVERY_WORKERS" >"$STATUS_FILE"
  return 0
}

# --- 扫描起点 ---
AUTO_COUNT=0
LAST_RECOVER_TS=0
LAST_XID_HASH=""
VRAM_STREAK=0

info "monitor+autorecover start pid=$$ interval=${INTERVAL}s vram>=${VRAM_HIGH_MIB}MiB x${VRAM_HIGH_STREAK} → workers=$RECOVERY_WORKERS cooldown=${COOLDOWN_SEC}s"
echo "ok" >"$STATUS_FILE"

while true; do
  problems=()
  need_recover=0
  recover_reason=""

  # --- 1) 显卡 ---
  smi_out=$(nvidia-smi -L 2>&1) || smi_out="nvidia-smi_failed: $smi_out"
  gpu_count=$(printf '%s\n' "$smi_out" | grep -c '^GPU ' || true)
  if ! printf '%s\n' "$smi_out" | grep -q '^GPU '; then
    problems+=("GPU_DOWN nvidia-smi 失败: $(echo "$smi_out" | head -1)")
    need_recover=1
    recover_reason="GPU_DOWN"
  elif [[ "$gpu_count" -lt "$EXPECT_GPUS" ]]; then
    problems+=("GPU_MISSING 只看到 ${gpu_count}/${EXPECT_GPUS} 张卡")
    need_recover=1
    recover_reason="GPU_MISSING"
  fi

  for dev in /dev/nvidia0 /dev/nvidia1 /dev/nvidiactl; do
    if [[ ! -e "$dev" ]]; then
      problems+=("GPU_DEV_MISSING $dev")
      need_recover=1
      recover_reason="GPU_DEV_MISSING"
    fi
  done

  # dmesg 严重掉卡（仅告警；Xid  alone 不自动重启，避免误杀）
  if command -v dmesg >/dev/null 2>&1; then
    fallen=$(dmesg -T 2>/dev/null | grep -iE 'GPU has fallen off the bus' | tail -1 || true)
    if [[ -n "${fallen:-}" ]]; then
      fh=$(printf '%s' "$fallen" | md5sum | awk '{print $1}')
      if [[ "${LAST_XID_HASH:-}" != "$fh" ]]; then
        problems+=("GPU_FALLEN $fallen")
        LAST_XID_HASH=$fh
        need_recover=1
        recover_reason="GPU_FALLEN"
      fi
    fi
  fi

  # --- 2) 显存连续打满（≥约 23GB）---
  mem=$(nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>/dev/null \
    | tr '\n' '; ' || echo 'n/a')
  high_now=0
  high_detail=""
  while IFS=',' read -r idx used total util; do
    idx=$(echo "$idx" | tr -d ' ')
    used_n=$(echo "$used" | tr -dc '0-9')
    [[ -z "$used_n" ]] && continue
    if [[ "$used_n" -ge "$VRAM_HIGH_MIB" ]]; then
      high_now=1
      high_detail="${high_detail}gpu${idx}=${used_n}MiB "
    fi
  done < <(nvidia-smi --query-gpu=index,memory.used --format=csv,noheader,nounits 2>/dev/null || true)

  if [[ "$high_now" -eq 1 ]]; then
    VRAM_STREAK=$((VRAM_STREAK + 1))
  else
    VRAM_STREAK=0
  fi

  if [[ "$VRAM_STREAK" -ge "$VRAM_HIGH_STREAK" ]]; then
    problems+=("VRAM_HIGH_STREAK ${VRAM_STREAK}x >=${VRAM_HIGH_MIB}MiB (${high_detail})")
    need_recover=1
    recover_reason="VRAM_HIGH"
  elif [[ "$VRAM_STREAK" -gt 0 ]]; then
    # 仅记状态，未达连续阈值不告警刷屏
    :
  fi

  if [[ ${#problems[@]} -eq 0 ]]; then
    printf 'ok %s gpus=%s mem=%s vram_streak=%s/%s auto_recover=%s\n' \
      "$(ts)" "$gpu_count" "$mem" "$VRAM_STREAK" "$VRAM_HIGH_STREAK" "$AUTO_COUNT" >"$STATUS_FILE"
  else
    for p in "${problems[@]}"; do
      alert "$p"
    done
    printf 'ALERT %s %s\n' "$(ts)" "${problems[*]}" >"$STATUS_FILE"
    if [[ "$need_recover" -eq 1 ]]; then
      if auto_recover "$recover_reason"; then
        VRAM_STREAK=0
      fi
    fi
  fi

  sleep "$INTERVAL"
done
