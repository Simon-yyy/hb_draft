#!/usr/bin/env bash
# Linux: 批量体检 + 断点续传（对应 批量体检.bat）
# 用法:
#   ./批量体检.sh
#   ./批量体检.sh "/path/to/pdf目录" [0|1|2]
#     0/空 = resume + Excel（默认）
#     1   = resume，只重试失败 + Excel
#     2   = force 全量重跑 + Excel
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || { echo "[ERROR] bad project path"; exit 1; }

VENV_PY="$ROOT/.venv/bin/python"

echo "============================================"
echo "  Batch Standard Inspection + Resume"
echo "============================================"
echo

if [[ ! -x "$VENV_PY" ]]; then
  echo "[ERROR] .venv missing. 请先运行: bash 安装环境.sh"
  exit 1
fi

indir="${1:-}"
if [[ -z "$indir" ]]; then
  read -r -p "PDF folder path: " indir
fi
indir="${indir#"${indir%%[![:space:]]*}"}"
indir="${indir%"${indir##*[![:space:]]}"}"
indir="${indir%\"}"
indir="${indir#\"}"
indir="${indir%\'}"
indir="${indir#\'}"

if [[ -z "$indir" ]]; then
  echo "[ERROR] no folder path"
  exit 1
fi
if [[ ! -d "$indir" ]]; then
  echo "[ERROR] folder not found:"
  echo "$indir"
  exit 1
fi

opt="${2:-}"
if [[ -z "$opt" && -t 0 && $# -lt 1 ]]; then
  echo
  echo "Mode:"
  echo "  Enter = resume + Excel (default)"
  echo "  1     = resume, retry failed only + Excel"
  echo "  2     = force rerun all + Excel"
  read -r -p "选择: " opt
fi

EXTRA=(--export-xlsx --no-audit --resume)
case "$opt" in
  1) EXTRA=(--export-xlsx --no-audit --resume --retry-failed) ;;
  2) EXTRA=(--export-xlsx --no-audit --force) ;;
esac

# 输入在「行标文件」下时自动交付（交付根只放 part 文件夹）：
#   成功 → 已解析行标文件/已解析part_X/<PDF同名>/
#   缺五字段 → 已解析行标文件/失败数据_part_X/<PDF同名>/
#   中间工作/检查点/清单 → 行标解析工作区/
# 也可显式指定：DELIVER_ROOT=/mnt/tra_bk/已解析行标文件 ./批量体检.sh ...
if [[ -n "${DELIVER_ROOT:-}" ]]; then
  EXTRA+=(--deliver-root "$DELIVER_ROOT")
fi
if [[ -n "${OUTPUT_ROOT:-}" ]]; then
  EXTRA+=(--output-root "$OUTPUT_ROOT")
fi

echo
echo "Start folder=$indir"
echo "args=${EXTRA[*]}"
echo "--------------------------------------------"
set +e
"$VENV_PY" "$ROOT/scripts/batch_run.py" "$indir" "${EXTRA[@]}"
RC=$?
set -e
echo
echo "============================================"
if [[ "$RC" -ne 0 ]]; then
  echo "FAILED exit=$RC"
else
  echo "DONE. 交付目录见磁盘阵列「已解析行标文件」"
fi
echo "============================================"
exit "$RC"
