#!/usr/bin/env bash
# Linux: 单份标准体检（对应 体检标准.bat）
# 用法:
#   ./体检标准.sh
#   ./体检标准.sh "/path/to/标准.pdf" [doc_id]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || { echo "[ERROR] bad project path"; exit 1; }

VENV_PY="$ROOT/.venv/bin/python"

echo "============================================"
echo "  Enterprise Standard Inspection"
echo "============================================"
echo

if [[ ! -x "$VENV_PY" ]]; then
  echo "[ERROR] .venv missing. 请先运行: bash 安装环境.sh"
  exit 1
fi

pdf="${1:-}"
if [[ -z "$pdf" ]]; then
  read -r -p "PDF path: " pdf
fi
# 去掉首尾空白与引号
pdf="${pdf#"${pdf%%[![:space:]]*}"}"
pdf="${pdf%"${pdf##*[![:space:]]}"}"
pdf="${pdf%\"}"
pdf="${pdf#\"}"
pdf="${pdf%\'}"
pdf="${pdf#\'}"

if [[ -z "$pdf" ]]; then
  echo "[ERROR] no PDF path"
  exit 1
fi
if [[ ! -f "$pdf" ]]; then
  echo "[ERROR] PDF not found:"
  echo "$pdf"
  exit 1
fi

docid="${2:-}"
if [[ -z "$docid" ]]; then
  if [[ -t 0 && $# -lt 1 ]]; then
    read -r -p "Doc-id (Enter = use filename): " docid
  fi
fi
if [[ -z "$docid" ]]; then
  docid="$(basename "$pdf")"
  docid="${docid%.*}"
fi
docid="${docid// /_}"

echo
echo "Start pdf=$pdf"
echo "doc-id=$docid"
echo "--------------------------------------------"
set +e
"$VENV_PY" "$ROOT/scripts/run_all.py" "$pdf" --doc-id "$docid" --extract-engine regex
RC=$?
set -e
echo
echo "============================================"
if [[ "$RC" -ne 0 ]]; then
  echo "FAILED exit=$RC"
else
  echo "DONE. See output/$docid/"
fi
echo "============================================"
exit "$RC"
