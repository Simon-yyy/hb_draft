# OCR 能力基线、回归硬化与自动兜底优化设计

状态：设计待评审  
日期：2026-07-05  
范围：`ZCodeProject` 解析质量验证、OCR 能力边界评估、回归脚本、异常表自动修复兜底  
前置背景：`docs/superpowers/specs/2026-07-05-parse-quality-optimization-design.md` 已完成第一轮解析质量闭环设计与实现验证。

## 1. 背景

`问题总结/问题.docx` 中的问题已经被第一轮解析质量优化覆盖：水印表格漏提、固定二值化导致文字变糊、扫描国标解析不稳定、表 3 行列串行。当前验证能证明现有流水线对若干样本已有可用产物，并且 GBT 20994 表 3 在一次新鲜单页 OCR 重跑中可以正确解析。

但这还不能等价为“本地 OCR 本身已经胜任所有问题样本”。特别是强斜向水印、小字号、扫描噪声和复杂合并表头场景，可能出现结构正确但文字错认的问题。已知例子是丝绸内裤样本：表格结构可解析，但个别文字和序号被水印干扰，当前只能标记为 `warn + ocr_text_anomaly`，尚未自动修好。

因此下一阶段必须先建立 OCR 能力基线，再硬化回归验证，最后提升自动修复率。

## 2. 目标

本阶段目标分三步：

1. 建立 OCR 能力基线：回答本地 PaddleOCR 在问题样本上到底能胜任哪些输入形态，哪些场景必须进入裁剪重识别或视觉兜底。
2. 硬化回归验证：让回归脚本稳定、可重复、可失败，能够准确回答“问题.docx 中的问题是否仍被解决”。
3. 提升自动修复率：对 `warn + ocr_text_anomaly`、`fail`、`needs_review` 的表格，按证据选择裁剪重识别或视觉模型兜底，而不是静默通过。

## 3. 非目标

- 不重写 OCR 引擎或替换 PP-StructureV3。
- 不把所有文档默认切到视觉 API。
- 不承诺本地 OCR 能自动修复所有强水印文字错认。
- 不改 SQLite 指标库 schema，除非后续实现计划证明必要。
- 不把人工复核移除；无法可靠自动修复时仍必须暴露复核证据。

## 4. 推荐顺序

采用“2.0 OCR 能力基线 -> 2.1 回归验证硬化 -> 1 自动修复率提升”的顺序。

### 4.1 OCR 能力基线

新增一组基线测试，针对同一页或同一表格区域比较多种输入形态：

- `raw`：原始 PDF 渲染图。
- `clean`：预处理清洗图。
- `ocr_input`：当前实际送 OCR 的图。
- `hd`：高 DPI 页图。
- `crop`：表格区域裁剪图。

每个样本至少记录：

- OCR 输入图路径。
- 解析出的表头、行数、列数、关键单元格。
- `quality.status`、`quality.flags`、`quality.evidence`。
- 对关键表的人工期望值断言。
- 本地 OCR 是否可胜任，结论为 `ocr_ok`、`ocr_borderline`、`ocr_not_enough`。

基线不只看“是否有表”，还必须看关键文字和数值是否正确。

### 4.2 回归验证硬化

改造 `scripts/run_parse_quality_regression.py`，让它成为可靠验收入口：

- 固定问题样本到 doc_id/output_dir 的映射，避免国标文件名和 `验证_` 前缀导致误报缺失。
- 全程 UTF-8 输出，避免 Windows GBK 打印符号失败。
- 将关键验收项变成断言并影响退出码。
- 区分 blocking failure 与 advisory warning。
- 增加合成质量门控测试，覆盖 `pass`、`warn`、`fail`、`needs_review`、`possible_row_shift`、`ocr_text_anomaly`。

关键断言包括：

- GBT 20994 表 2、表 3、表 4 必须存在并为 `pass`。
- GBT 20994 表 3 必须包含 `M16, 30, 15` 和 `M20, 52, 26`，不得出现 `possible_row_shift`。
- GB/T 15843.2 必须识别为 `scanned`，并记录高 DPI 兜底页。
- 带水印企标必须保留 `pages/raw`、`pages/clean`、`pages/ocr_input`。
- 低质量表不得静默进入指标抽取。
- 已知 `ocr_text_anomaly` 表应保持 `warn` 或被明确修复为 `pass`，不能无证据消失。

### 4.3 自动修复率提升

在回归验证稳定后，对低质量表执行分层兜底：

1. 对 `ocr_borderline` 的表优先尝试表格区域裁剪重识别。
2. 对 `ocr_not_enough` 的表，如果配置视觉 API Key，则调用视觉兜底。
3. 兜底结果必须回灌到统一表结构，并再次经过 `table_repair.process_table()` 评分。
4. 修复成功才允许变为 `pass`；否则保持 `warn`、`fail` 或 `needs_review`。
5. 所有兜底尝试记录在 `table.fallback.attempts` 和 `table.fallback.selected`。

视觉兜底不能直接覆盖表格。它输出的结构必须通过同一套质量门控。

## 5. 数据与产物

新增或扩展以下产物：

```text
output/<doc_id>/ocr_baseline.json
output/<doc_id>/ocr_baseline.md
output/<doc_id>/tables/crops/table_<id>.png
```

`ocr_baseline.json` 建议结构：

```jsonc
{
  "doc_id": "验证_GBT20994",
  "source_file": "问题总结/测试/GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf",
  "cases": [
    {
      "case_id": "GBT20994_table3",
      "page": 14,
      "table_hint": "表3 电容器的导电杆能承受的扭矩",
      "input_variants": {
        "raw": {"status": "pass", "key_cells_ok": true},
        "ocr_input": {"status": "pass", "key_cells_ok": true},
        "crop": {"status": "pass", "key_cells_ok": true}
      },
      "expected_cells": [
        ["M16", "30", "15"],
        ["M20", "52", "26"]
      ],
      "conclusion": "ocr_ok",
      "notes": []
    }
  ]
}
```

## 6. 测试样本

第一批必须覆盖：

- `GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf`
  - 重点：表 2、表 3、表 4。
- `（高清版）GB∕T 15843.2-2024 网络安全技术 实体鉴别 第2部分：采用鉴别式加密的机制.pdf`
  - 重点：扫描页识别、高 DPI 兜底页。
- `丝绸内裤-unlocked.pdf`
  - 重点：强水印小字文字错认，验证本地 OCR 是否不足。
- `连衣裙-unlocked.pdf`
  - 重点：带水印表格结构与指标抽取。
- `丝绸团扇/丝绸围巾/丝绸旗袍`
  - 重点：多表、合并单元格、空行列修复。

## 7. 成功标准

### 7.1 OCR 能力基线

- 每个问题样本都有明确结论：`ocr_ok`、`ocr_borderline` 或 `ocr_not_enough`。
- 对关键表格有人工期望值断言，而不是只检查表数量。
- 丝绸内裤这类已知文字错认场景不得被标为完全通过，除非自动修复后关键单元格也正确。

### 7.2 回归验证

- `--inspect` 能正确找到现有 `验证_*` 产物。
- Windows PowerShell 下无编码异常。
- 关键断言失败时命令返回非 0。
- 普通警告不阻断，但必须在汇总里清晰展示。
- 合成门控测试可单独运行，也可纳入回归脚本。

### 7.3 自动兜底

- `warn + ocr_text_anomaly` 表进入兜底候选。
- 裁剪重识别或视觉兜底成功时，表结构和关键单元格通过断言。
- 兜底失败时，报告仍给出 raw/ocr_input/crop 图证据和人工复核建议。

## 8. 风险与缓解

- 风险：OCR 基线需要人工期望值，初始维护成本增加。  
  缓解：只为问题样本和关键表建立小而稳定的断言集。

- 风险：视觉 API 结果可能幻觉或改写表格。  
  缓解：视觉输出必须通过结构化校验和关键单元格断言，不直接信任。

- 风险：裁剪区域定位错误导致误判 OCR 不足。  
  缓解：保留 crop 图，并在 baseline 中记录 crop 路径供人工核查。

- 风险：回归脚本变复杂。  
  缓解：分成 inspect、assert、synthetic 三层，输出仍保持简单汇总。

## 9. 实施里程碑

### M1：OCR 能力基线

- 增加固定样本配置。
- 增加关键表格期望值。
- 对 raw/clean/ocr_input/hd/crop 形成对比结果。
- 输出 `ocr_baseline.json` 与 `ocr_baseline.md`。

### M2：回归脚本硬化

- 修复 output 目录匹配。
- 修复 Windows UTF-8 输出。
- 增加关键断言和退出码。
- 增加合成质量门控测试。

### M3：裁剪重识别兜底

- 为低质量表生成 crop 图。
- 调用 PaddleOCR 对 crop 图重识别。
- 将重识别结果接回 `table_repair` 评分。

### M4：视觉兜底接入

- 仅对 `ocr_not_enough` 或裁剪重识别失败表启用。
- 统一结构化输出和质量门控。
- 记录兜底证据。

### M5：报告集成

- 体检报告展示 OCR 能力结论。
- 展示已自动修复表和仍需复核表。
- 给出对应 raw/ocr_input/crop 路径。

## 10. 完成定义

本阶段完成后，应满足：

- 能明确回答“本地 OCR 是否胜任这个识别工作”，并给出样本级证据。
- 回归脚本能稳定证明 `问题.docx` 中的问题没有回归。
- 自动兜底只在 OCR 基线证明必要时触发。
- 任何无法自动修复的表都有可追溯证据和人工复核入口。
- 新增能力不破坏现有 `intermediate.json`、指标抽取、规范性体检和报告生成链路。
