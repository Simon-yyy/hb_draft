#!/usr/bin/env bash
# Linux: 创建 .venv 并安装 GPU 依赖（对应 安装环境.bat）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT" || { echo "[ERROR] bad project path"; exit 1; }

VENV_PY="$ROOT/.venv/bin/python"
VENV_PIP="$ROOT/.venv/bin/pip"

echo "============================================"
echo "  Install environment (.venv) [Linux]"
echo "============================================"
echo

echo "[1/5] Check Python ..."
BASE_PY=""
for cand in python3.11 python3.10 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver="$("$cand" -c 'import sys; print("%d.%d"%sys.version_info[:2])' 2>/dev/null || true)"
    # paddle 3.0 建议 3.10/3.11
    case "$ver" in
      3.10|3.11) BASE_PY="$(command -v "$cand")"; break ;;
    esac
  fi
done
if [[ -z "$BASE_PY" ]]; then
  echo "[ERROR] 需要 Python 3.10 或 3.11（当前 PATH 中未找到）"
  exit 1
fi
"$BASE_PY" --version
echo "Using: $BASE_PY"
echo

echo "[2/5] Prepare .venv ..."
if [[ -x "$VENV_PY" ]]; then
  # 若仍是 Windows venv（Scripts/python.exe），则重建
  if [[ -f "$ROOT/.venv/Scripts/python.exe" ]] && [[ ! -x "$ROOT/.venv/bin/python" ]]; then
    echo "[WARN] 检测到 Windows .venv，将重建为 Linux 环境"
    rm -rf "$ROOT/.venv"
  fi
fi
if [[ ! -x "$VENV_PY" ]]; then
  echo "Creating .venv ..."
  "$BASE_PY" -m venv .venv
else
  echo ".venv already exists"
fi
echo

echo "[3/5] Install paddlepaddle-gpu (cu118) ..."
"$VENV_PIP" install -U pip setuptools wheel
"$VENV_PIP" uninstall -y paddlepaddle-gpu paddlepaddle >/dev/null 2>&1 || true
"$VENV_PIP" install paddlepaddle-gpu==3.0.0 -i https://www.paddlepaddle.org.cn/packages/stable/cu118/
echo

echo "[4/5] Install project deps ..."
"$VENV_PIP" install -e .
"$VENV_PIP" install "paddlex[ocr]==3.7.2"
echo

echo "[5/5] Verify ..."
"$VENV_PY" -c "import paddle; print(paddle.__version__, paddle.is_compiled_with_cuda())"
"$VENV_PY" -c "from paddleocr import PPStructureV3; print('paddleocr OK')"
"$VENV_PY" -c "import fitz; print('PyMuPDF OK')"
echo
echo "============================================"
echo "  Install done"
echo "============================================"
