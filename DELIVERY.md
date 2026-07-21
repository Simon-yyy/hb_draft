# 企业标准多模态体检系统：离线交付说明

## 前置条件

- Windows、Python 3.10 或 3.11，以及支持 CUDA 11.8 的 NVIDIA GPU 和驱动。
- 运行 `安装环境.bat` 安装 `paddlepaddle-gpu` 与项目依赖；该安装过程可能需要网络访问。
- 本交付包已含 `models/`，默认 OCR 路径为本地 PaddleOCR；请勿将业务 PDF、输出目录、数据库或任何密钥回传给交付方。

## 安装与运行

1. 解压 ZIP 到任意可写目录。
2. 双击 `安装环境.bat`，确认 `paddle ... cuda: True`。
3. 双击 `体检标准.bat` 并拖入待检 PDF，或运行 `python scripts/run_all.py <标准.pdf> --doc-id <编号> --extract-engine regex`。
4. 仅在准入证据允许时，Stage 2 才会写入新的 SQLite 结果；详见 `README.md`。

## 内容与隐私边界

本包不含 `.env`、Token、既有 SQLite 数据库、`output/`、`tmp/`、`问题总结/` 或 `.scratch/`。接收方自行配置其环境和任何外部 LLM 凭据。

## 完整性验证

在解压目录运行：`Get-FileHash -Algorithm SHA256 -LiteralPath .\SHA256SUMS.txt` 只能验证清单文件本身；逐文件完整性由交付方生成的 `SHA256SUMS.txt` 供审计使用，ZIP 原件请使用同级 `.sha256` 校验。
