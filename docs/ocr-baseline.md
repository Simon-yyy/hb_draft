# 原始项目能力复用与 OCR 基线

更新：2026-10-22。来源为本地 `.archive/origin_project/ZCodeProject`。原项目 41 份 Python 源码在当前项目中均有对应文件；本轮补齐真实样本、历史产物和检查入口，使已有解析能力可以用同一批材料持续对照。

## 已保留的能力

当前项目已沿用原始项目的逐页识别缓存、原图/清洗图/OCR 输入图保存、表格结构解析、串行检测、表格质量标记、高分辨率重跑及可选视觉兜底。这些逻辑继续由 `skills/parse_standard/` 与 `corelib/` 中的现有模块负责。

历史结果仍有已知限制：部分块没有坐标，图像只登记而未保存，公式专用识别关闭，旧 Markdown 集中列出表格并附加全文。因此，历史文件可用于对比差异，完整内容和原文顺序仍需逐页核对 PDF。

## 四组材料与来源

材料位于 `.archive/ocr_baseline/`：`source/` 保存原 PDF，`baseline/<doc_id>/` 保存独立复制的历史产物与逐页证据。[manifest.json](../.archive/ocr_baseline/manifest.json) 记录全部 331 份导入文件的来源、大小及 SHA-256，总计约 115.65 MiB。

- `验证_GBT20994`：25 页扫描国标，重点检查温度表、扭矩表和多级表头，包含 M16/M20 对应数值的断言。
- `验证_GBT15843`：20 页扫描国标，检查预置参数表及第 2、6、18、19 页的历史重跑记录。
- `验证_丝绸内裤`：7 页带水印样本，保留 `warn` 与 `ocr_text_anomaly` 的预期，已知 OCR 问题用于检验异常是否仍被识别。
- `验证_连衣裙`：6 页带水印样本，检查含合并单元格的表格。

原始 PDF、页面 JSON、图片和结果文件保持导入时的字节内容，原项目统一存放于 `.archive/origin_project/`。旧 JSON 中的 `source_file` 和解析时间仍属于历史记录；当前样本定位以 [quality_cases.py](../scripts/quality_cases.py) 和导入清单为准。

PDF、页面图片、历史产物与导入清单统一归档，受 `.archive/` 忽略规则保护；当前代码和本文纳管。迁移环境时需同时带走这组归档材料，或按清单从归档中的原始项目重新复制。

## 检查历史结果

在工程根目录执行：

```bash
.venv/bin/python -B -m scripts.run_ocr_baseline --inspect --historical
```

检查源 PDF 是否存在、页面图片是否真实存在且非空、PDF 类型和扫描页数、关键表格行列、质量标记及历史重跑记录。报告写入 `.archive/ocr_baseline/reports/<doc_id>/`，可指定 `--doc-id 验证_GBT20994` 只检查一份。命令通过表示历史结果符合注册的局部断言，不表示全文识别正确。

## 对照当前解析结果

每次重新解析使用新的运行输出，避免将缓存和历史产物写回样本目录。例如：

```bash
.venv/bin/python -B -m scripts.stage1_ocr ".archive/ocr_baseline/source/连衣裙-unlocked.pdf" --doc-id 验证_连衣裙 --out output/验证_连衣裙 --no-audit
.venv/bin/python -B -m scripts.run_ocr_baseline --inspect --doc-id 验证_连衣裙
```

第二条命令默认检查注册的当前 `output/<doc_id>/`，报告写在对应运行目录。第一条需要实际 GPU OCR 环境；跳过模型审核会保留未核验状态。

后续改进按相同 PDF 对比文字遗漏、数字与单位、表格行列及合并关系、图像文件、公式和阅读顺序。优先补上人工确认的预期，再增加新的断言，不为迎合某次结果降低要求。
