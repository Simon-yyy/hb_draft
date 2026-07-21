# 企业标准多模态体检系统解析质量优化规格

状态：已确认设计，待实现计划拆解  
日期：2026-07-05  
范围：`ZCodeProject` 解析层、水印预处理、扫描件支持、表格结构修复、质量门控与报告证据链  
备注：当前项目目录未发现 `.git`，本规格无法按默认流程提交 commit。

## 1. 背景

当前系统通过 `parse_standard -> intermediate.json -> extract_indicators/check_compliance/store_indicators` 完成企业标准体检。`问题总结/问题.docx` 记录的问题集中在解析质量：

- 带水印企业标准中，某些表格提取不到。
- 手动改出去水印后，水印可去掉，但文字变糊，影响识别。
- 扫描版国标 PDF 识别失败或不稳定。
- 复杂表格出现串行，例如表 3 中 `M16 M20` 与 `30 52`、`15 26` 被串在一起。

勘察发现现有解析层存在几处关键脆弱点：

- `skills/parse_standard/parse.py` 在渲染后调用 `watermark_remove.process_dir(..., method="threshold", thresh=110)`，会用固定阈值二值化并覆盖页面 PNG。
- `scripts/watermark_remove.py` 的固定阈值策略只输出黑白图，容易让小字、细线和扫描噪声变糊或断裂。
- `audit_ocr` 读取的 `pages/page_XXXX.png` 可能已经是清洗后的图，而不是原始 PDF 渲染图，无法审计预处理是否损伤文字。
- `paddle_engine.py` 当前主要从 `pred_html` 转为 `header/rows` 文本网格，未保存单元格坐标、置信度、跨行跨列和表格质量证据。
- 表题回填使用同页第一个匹配表，跨页表格合并依赖题名中的“续表”，对扫描国标、多级表头和复杂合并单元格不足。

## 2. 目标

本次优化的目标是建立“解析质量闭环”，不推翻现有流水线。

核心目标：

- 原图、清洗图、OCR 输入图分离保存，禁止清洗步骤覆盖原始渲染图。
- 水印处理从固定阈值改为策略化选择，并记录每页处理依据与回退原因。
- 对扫描 PDF 自动识别并启用高 DPI、去噪、倾斜矫正和失败页兜底。
- 表格结构从单纯文本矩阵升级为“文本 + 单元格结构 + 质量标记”。
- 低质量表格不能静默进入指标抽取和指标库，必须触发重跑、视觉兜底或人工复核。
- 报告中解释每页和每张表的解析质量、修复动作和复核建议。

## 3. 非目标

- 不重写整个体检系统。
- 不在第一阶段强制迁移 SQLite 指标库结构。
- 不把所有文档都默认切到视觉 API。
- 不承诺完全自动修复所有扫描表格；无法可靠修复时必须暴露为人工复核。

## 4. 推荐架构

采用方案 B：质量门控 + 多版本页面图 + 表格结构增强。

新的逻辑链路：

```text
PDF
  -> 页面渲染与 PDF 画像
  -> 多版本页面图生成
  -> 预处理策略选择
  -> PaddleOCR / PP-Structure
  -> 表格结构归一化
  -> 表格修复与质量评分
  -> intermediate.json v2
  -> 指标抽取 / 规范性检查 / 报告
```

模块边界：

- `pdf_render.py`：稳定渲染、页面基础画像、扫描页识别。
- `preprocess.py`：水印检测、图像增强、二值化、质量评分、回退策略。
- `paddle_engine.py`：OCR、版面、表格原始结果归一化。
- `table_repair.py`：表格结构修复、质量诊断和兜底建议。
- `parse.py`：编排页面画像、预处理、识别、修复、组装中间 JSON。
- `extract_indicators`：只消费质量合格或可接受的表格，跳过 fail 表格。
- `audit_ocr`：同时支持原图与 OCR 输入图审计。

## 5. 数据契约 v2

保持当前顶层字段兼容。新增字段均为可选字段，旧下游不读取也能继续运行。

新增顶层字段：

```jsonc
{
  "schema_version": "2.0",
  "parse_profile": {
    "pdf_type": "born_digital | scanned | hybrid",
    "default_dpi": 180,
    "fallback_dpi": 260,
    "engine": "paddle",
    "quality_gate_enabled": true
  },
  "pages": [
    {
      "page": 3,
      "raw_image": "pages/raw/page_0003.png",
      "clean_image": "pages/clean/page_0003.png",
      "ocr_input_image": "pages/ocr_input/page_0003.png",
      "pdf_text_length": 0,
      "image_count": 1,
      "watermark_score": 0.82,
      "text_sharpness_score": 0.74,
      "preprocess_strategy": "mild_enhance | binarize | none | fallback_raw",
      "ocr_quality": {
        "overall": 86,
        "table_structure": 78,
        "numeric_symbol": 92,
        "flags": ["scan_page", "watermark_overlap"]
      }
    }
  ]
}
```

扩展 `tables[]`：

```jsonc
{
  "id": "t3",
  "title": "表3 电容器的导电杆能承受的扭矩",
  "page": 12,
  "section_id": "s2.12.2",
  "header": ["接线头螺纹", "螺母扳手的扭矩/(N·m)", "螺母扳手的扭矩/(N·m)"],
  "rows": [["M10", "10", "5"]],
  "raw_html": "<table>...</table>",
  "structure": {
    "cells": [
      {
        "row": 0,
        "col": 0,
        "rowspan": 2,
        "colspan": 1,
        "text": "接线头螺纹",
        "bbox": [120, 340, 280, 390],
        "confidence": 0.91
      }
    ],
    "row_count": 5,
    "col_count": 3,
    "source": "paddle_table_recognition",
    "repair_applied": ["multi_header_flatten", "rowspan_expand"]
  },
  "quality": {
    "score": 84,
    "status": "pass | warn | fail | needs_review",
    "flags": ["multi_level_header", "merged_cells", "possible_row_shift"],
    "evidence": ["第3行第1列疑似包含两个螺纹规格：M16 M20"]
  },
  "fallback": {
    "attempts": ["paddle_180dpi", "paddle_260dpi", "vision_table_only"],
    "selected": "paddle_260dpi"
  }
}
```

兼容原则：

- 继续保留 `header`、`rows`、`raw_html`。
- 新增 `structure` 给复杂表格修复和后续精准抽取使用。
- 新增 `quality` 给抽取层、报告层和人工复核使用。
- 新增 `pages[]` 保存每页处理证据。

## 6. 处理流程

### 6.1 PDF 画像

每页采集：

- PDF 文字层长度。
- 图片数量。
- 是否整页图片。
- 页面尺寸。
- 渲染后初始锐度和噪声估计。

整份文档类型：

- `born_digital`：多数页面有有效文字层或非整页扫描图。
- `scanned`：多数页面文字层为空，且每页接近整页图片。
- `hybrid`：两类页面混合。

扫描页默认进入高 DPI 和扫描预处理候选流程。

### 6.2 多版本页面图

目录布局：

```text
output/<doc_id>/pages/raw/page_0001.png
output/<doc_id>/pages/clean/page_0001.png
output/<doc_id>/pages/ocr_input/page_0001.png
output/<doc_id>/pages/page_0001.json
```

兼容层可以继续写 `pages/page_0001.png`，但其含义应明确为 `ocr_input` 的拷贝或软兼容路径。审核默认应读取 `raw_image` 和 `ocr_input_image`，不能只看清洗后的图。

### 6.3 预处理策略选择

每页先计算：

- `watermark_score`：水印或浅色覆盖物强度。
- `text_sharpness_score`：文字锐度。
- `line_integrity_score`：表格线完整度。
- `noise_score`：扫描噪声强度。

策略：

- `watermark_score < 0.3`：使用 `none`。
- `0.3 <= watermark_score < 0.7`：使用 `mild_enhance`。
- `watermark_score >= 0.7`：尝试 `binarize`，但必须比较清洗前后锐度和线条完整度。
- 若清洗图质量下降超过阈值，使用 `fallback_raw`。

固定阈值二值化不再作为默认策略，也不得覆盖原图。

### 6.4 OCR 与表格归一化

PaddleOCR 输出归一化要求：

- 保留 block 的 bbox、文本、类别、页码。
- 保留 raw OCR boxes 的文本、坐标、角度、置信度。
- 从 table result 中提取 HTML、单元格结构、bbox、rowspan、colspan 和置信度。
- 表题回填按空间距离匹配最近表格，而不是同页第一个表格。
- 对扫描件启用高 DPI 重跑候选，不改变默认 born-digital 页成本。

### 6.5 表格修复与质量门控

新增 `table_repair.py`：

- 多级表头扁平化。
- 合并单元格展开。
- 空列/空行清理。
- 续表表头重复清理。
- 表题和表格空间匹配。
- 疑似串行检测。
- 行列数量一致性检查。

质量门控：

- `pass >= 85`：可直接进入指标抽取。
- `warn 70-84`：可进入抽取，但报告标记需复核。
- `fail < 70`：不得进入指标抽取，触发高 DPI 或视觉表格兜底。
- 兜底后仍失败：进入人工复核队列。

兜底顺序：

```text
原图 Paddle 180dpi
  -> 温和增强 Paddle 180dpi
  -> 高 DPI 260/300
  -> 表格区域裁剪 OCR
  -> 视觉模型仅识别失败表格
  -> 人工复核
```

## 7. 下游变更

### 7.1 指标抽取

`extract_indicators` 读取表格时：

- 默认跳过 `quality.status = fail` 的表格。
- 对 `warn` 表格抽取指标，但在结果中保留 `source_quality_status`。
- 若表格存在 `structure.cells`，优先使用结构化单元格生成 `header/rows`，避免只依赖 HTML 文本。
- 对疑似串行的行不得直接抽取为指标，除非修复器已消除 `possible_row_shift`。

### 7.2 规范性检查

`check_compliance` 继续读取现有字段。可新增辅助项：

- 表格无题时，如果质量证据显示表题 OCR 失败，降为 `warn` 并提示“解析质量影响”。
- 章节标题缺失时，结合页面质量标记判断是否为 OCR 问题。

### 7.3 报告

体检报告新增“解析质量”章节：

- 文档类型和页面画像。
- 水印/扫描页数量。
- 每页预处理策略摘要。
- 低质量页清单。
- 失败表格清单。
- 表格修复动作。
- 兜底尝试结果。
- 人工复核建议。

## 8. 验收标准

### 8.1 问题复现组

样本：

- `问题总结/测试/GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf`
- `问题总结/测试/（高清版）GB∕T 15843.2-2024 网络安全技术　实体鉴别　第2部分：采用鉴别式加密的机制.pdf`
- `问题.docx` 中带水印企标截图对应原 PDF，若能定位到原件则纳入回归。

验收：

- `GBT 20994-2007` 的表 2、表 3、表 4 至少输出结构化表格。
- 表 3 不再把 `M16 M20` 与 `30 52`、`15 26`串到同一单元格。
- 表 4 多级表头和合并单元格应有 `quality.flags` 和修复证据。
- 无法可靠修复的表必须出现在人工复核清单中。

### 8.2 现有回归组

使用现有 10 份企标样本或其对应中间结果。

验收：

- 指标抽取数量允许小幅波动，但不能新增明显长串误抽。
- `Q_DW_VISTDN_001_2018` 这类长串误抽应减少或被标记为低质量来源。
- 规范性报告不应因新增字段破坏。
- 旧字段 `header/rows/raw_html` 仍可被旧脚本读取。

### 8.3 极端样本组

覆盖：

- 纯扫描国标。
- 带浅色水印企标。
- 带深色或斜向水印企标。
- 多级表头表格。
- 跨页续表。
- 整页大表。
- 表注密集表格。

验收：

- 报告能说明失败原因和兜底路径。
- 低质量表格不会静默进入指标库。
- 原图、清洗图、OCR 输入图均可追溯。

## 9. 实施里程碑

### M1：证据保全与 PDF 画像

- 增加页面画像。
- 增加 `pages/raw`、`pages/clean`、`pages/ocr_input`。
- 停止覆盖原图。
- `audit_ocr` 支持同时查看原图和 OCR 输入图。

### M2：水印预处理策略化

- 新增 `preprocess.py`。
- 改造固定阈值二值化为策略选择。
- 增加清洗质量评估和自动回退。
- 记录 `preprocess_strategy` 与评分。

### M3：表格结构 v2

- 扩展 `intermediate.json`。
- 保留旧字段兼容。
- 提取单元格结构、bbox、rowspan、colspan、confidence。

### M4：表格修复与质量门控

- 新增 `table_repair.py`。
- 实现多级表头、合并单元格、错位行和续表修复。
- `extract_indicators` 跳过 fail 表。

### M5：扫描国标专项兜底

- 扫描页自动高 DPI。
- 支持表格区域裁剪重跑。
- 支持失败表格视觉模型兜底。
- 对 `GBT 20994-2007` 建立专项回归。

### M6：报告与回归测试

- 体检报告增加解析质量章节。
- 增加固定回归命令。
- 增加指标数量、质量标记、失败表清单对比。

## 10. 风险与缓解

- 风险：高 DPI 增加耗时和显存压力。  
  缓解：只对扫描页或失败页高 DPI 重跑。

- 风险：视觉 API 成本不可控。  
  缓解：只对失败表格区域兜底，不整文档调用。

- 风险：表格修复误修。  
  缓解：修复动作必须记录在 `repair_applied`，低置信修复标记为 `warn` 或 `needs_review`。

- 风险：新增字段影响旧脚本。  
  缓解：只增加可选字段，保留 `header/rows/raw_html`。

## 11. 完成定义

本规格完成实现后，应满足：

- `问题.docx` 中四类问题均有明确处理路径。
- 解析质量证据可追溯到每页、每张表。
- 扫描国标失败不再表现为静默空结果。
- 带水印企标不会因为默认二值化导致文字变糊且无证据。
- 复杂表格串行不会静默进入指标库。
- 报告能指导用户复核失败页和失败表。

