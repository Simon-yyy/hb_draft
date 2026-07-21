# 离线交付包 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 生成一个不含私有运行数据或密钥、带双重 SHA-256 校验的 Windows 离线 ZIP 交付包。

**Architecture:** 使用系统临时目录的白名单组装目录承载所有中间文件；只在项目同级 `交付包/` 写入最终 ZIP 与 ZIP 校验值。包内清单校验每个交付文件，随后在第二个临时目录解压复验，保证最终归档可移交且不改写源码或数据。

**Tech Stack:** Windows PowerShell、`Copy-Item`、`Compress-Archive`、`Get-FileHash`、`Expand-Archive`。

---

## File Structure

- Create (temporary): `%TEMP%\zcode-transfer-stage-*\企业标准多模态体检系统\` — 隔离的 ZIP 组装目录。
- Create (temporary): `%TEMP%\zcode-transfer-verify-*\` — ZIP 解压和清单复验目录。
- Create (inside ZIP only): `企业标准多模态体检系统\DELIVERY.md` — 接收方环境、安装、运行、隐私和校验说明。
- Create (inside ZIP only): `企业标准多模态体检系统\SHA256SUMS.txt` — 所有交付文件的 SHA-256。
- Create: `C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\交付包\企业标准多模态体检系统_交付包_2026-07-11.zip` — 最终交付物。
- Create: `C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\交付包\企业标准多模态体检系统_交付包_2026-07-11.zip.sha256` — 归档 SHA-256。
- No source modifications: 不修改源码、配置、模型、样本、数据库或输出数据；仅保留已确认的设计/计划文档。

### Task 1: 建立白名单组装目录与交付说明

**Files:**
- Create: `%TEMP%\zcode-transfer-stage-*\企业标准多模态体检系统\DELIVERY.md`
- Copy: `contracts/`, `corelib/`, `docs/`, `models/`, `samples/`, `scripts/`, `skills/`
- Copy: `README.md`, `CONTEXT.md`, `schema.md`, `pyproject.toml`, `requirements.txt`, `安装环境.bat`, `体检标准.bat`, `使用说明.txt`, `.gitignore`

- [ ] **Step 1: 创建系统临时组装目录与白名单根目录**

Run:

```powershell
$stage = Join-Path $env:TEMP ("zcode-transfer-stage-" + [guid]::NewGuid())
$packageRoot = Join-Path $stage '企业标准多模态体检系统'
New-Item -ItemType Directory -Path $packageRoot -Force | Out-Null
```

Expected: `$packageRoot` 存在，且不位于项目目录内。

- [ ] **Step 2: 按白名单复制目录和根文件**

Run:

```powershell
$source = 'C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\ZCodeProject'
$directories = 'contracts','corelib','docs','models','samples','scripts','skills'
$files = 'README.md','CONTEXT.md','schema.md','pyproject.toml','requirements.txt','安装环境.bat','体检标准.bat','使用说明.txt','.gitignore'
foreach ($name in $directories) { Copy-Item -LiteralPath (Join-Path $source $name) -Destination $packageRoot -Recurse -Force }
foreach ($name in $files) { Copy-Item -LiteralPath (Join-Path $source $name) -Destination $packageRoot -Force }
```

Expected: 七个目录和九个根文件均存在于 `$packageRoot`。

- [ ] **Step 3: 删除白名单目录中意外出现的私有/生成物**

Run:

```powershell
Get-ChildItem -LiteralPath $packageRoot -Recurse -Force -Directory |
  Where-Object { $_.Name -in '__pycache__','.pytest_cache','.mypy_cache' } |
  Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath $packageRoot -Recurse -Force -File |
  Where-Object { $_.Name -like '.env*' -or $_.Extension -in '.pyc','.pyo','.db','.sqlite','.sqlite3' } |
  Remove-Item -Force
```

Expected: 白名单组装目录内无缓存、`.env*`、SQLite 或 Python 字节码。

- [ ] **Step 4: 创建面向接收方的交付说明**

Create `DELIVERY.md` with the following content:

```markdown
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
```

Expected: `$packageRoot\DELIVERY.md` 说明 Windows 环境、安装入口、默认本地 OCR、隐私边界和准入行为。

### Task 2: 生成清单与 ZIP

**Files:**
- Create: `%TEMP%\zcode-transfer-stage-*\企业标准多模态体检系统\SHA256SUMS.txt`
- Create: `C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\交付包\企业标准多模态体检系统_交付包_2026-07-11.zip`
- Create: `C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\交付包\企业标准多模态体检系统_交付包_2026-07-11.zip.sha256`

- [ ] **Step 1: 对每个拟交付文件生成稳定的 SHA-256 清单**

Run:

```powershell
$manifest = Join-Path $packageRoot 'SHA256SUMS.txt'
Get-ChildItem -LiteralPath $packageRoot -Recurse -Force -File |
  Where-Object { $_.FullName -ne $manifest } |
  Sort-Object FullName |
  ForEach-Object {
    $relative = $_.FullName.Substring($packageRoot.Length + 1).Replace('\','/')
    "$( (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant() )  $relative"
  } | Set-Content -LiteralPath $manifest -Encoding UTF8
```

Expected: `SHA256SUMS.txt` 非空，每行包含 64 位 SHA-256、两个空格和相对路径。

- [ ] **Step 2: 创建最终 ZIP 和 ZIP 自身校验值**

Run:

```powershell
$deliveryDir = 'C:\Users\linzh\Desktop\企业标准多模态体检系统_完整版\交付包'
$zip = Join-Path $deliveryDir '企业标准多模态体检系统_交付包_2026-07-11.zip'
New-Item -ItemType Directory -Path $deliveryDir -Force | Out-Null
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -LiteralPath $packageRoot -DestinationPath $zip -CompressionLevel Optimal
$zipHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
"$zipHash  $(Split-Path -Leaf $zip)" | Set-Content -LiteralPath "$zip.sha256" -Encoding ASCII
```

Expected: ZIP 与同级 `.sha256` 均存在；ZIP 中的顶层目录是 `企业标准多模态体检系统/`。

### Task 3: 解压复验、排除扫描与清理

**Files:**
- Read: ZIP、ZIP 同级 `.sha256` 与 ZIP 内 `SHA256SUMS.txt`
- Create/Delete (temporary): `%TEMP%\zcode-transfer-verify-*\`
- Delete (temporary): `%TEMP%\zcode-transfer-stage-*\`

- [ ] **Step 1: 在独立临时目录解压，并校验 ZIP SHA-256**

Run:

```powershell
$verify = Join-Path $env:TEMP ("zcode-transfer-verify-" + [guid]::NewGuid())
Expand-Archive -LiteralPath $zip -DestinationPath $verify -Force
$expectedZipHash = (Get-Content -LiteralPath "$zip.sha256" -Encoding ASCII).Split(' ')[0]
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant() -ne $expectedZipHash) { throw 'ZIP SHA-256 mismatch' }
$extracted = Join-Path $verify '企业标准多模态体检系统'
```

Expected: `$extracted\DELIVERY.md` 与 `$extracted\SHA256SUMS.txt` 存在，且 ZIP SHA-256 匹配。

- [ ] **Step 2: 逐条复算包内文件 SHA-256，并扫描强制排除项**

Run:

```powershell
$manifest = Join-Path $extracted 'SHA256SUMS.txt'
foreach ($line in Get-Content -LiteralPath $manifest -Encoding UTF8) {
  if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw "Invalid manifest line: $line" }
  $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $extracted $matches[2])).Hash.ToLowerInvariant()
  if ($actual -ne $matches[1]) { throw "Manifest mismatch: $($matches[2])" }
}
$forbidden = Get-ChildItem -LiteralPath $extracted -Recurse -Force | Where-Object {
  $_.Name -like '.env*' -or $_.Name -in 'db','output','tmp','问题总结','.scratch','__pycache__','.pytest_cache','.mypy_cache' -or
  (!$_.PSIsContainer -and $_.Extension -in '.pyc','.pyo','.db','.sqlite','.sqlite3')
}
if ($forbidden) { throw ('Forbidden package entries: ' + (($forbidden | Select-Object -ExpandProperty FullName) -join '; ')) }
```

Expected: 所有清单摘要匹配，且不存在任何禁止的文件或目录。

- [ ] **Step 3: 报告验收结果并清理临时目录**

Run:

```powershell
Remove-Item -LiteralPath $stage -Recurse -Force
Remove-Item -LiteralPath $verify -Recurse -Force
Get-Item -LiteralPath $zip,"$zip.sha256" | Select-Object FullName,Length,LastWriteTime
```

Expected: 仅最终 ZIP 和 `.sha256` 留在 `交付包/`；临时目录已删除。

## Plan Self-Review

- Spec coverage: Task 1 covers whitelist and delivery guidance; Task 2 covers archive and both manifests; Task 3 covers independent extraction, integrity, exclusions, and cleanup.
- Placeholder scan: no unfinished placeholders, implicit validation, or unspecified paths remain.
- Consistency: all commands use the same `$packageRoot`, `$zip`, and fixed output directory; no command writes to project data directories.
