# Skill: extract_indicators（指标抽取）

从 `intermediate.json` 的表格与正文中抽取技术指标，字段化后交给 `store_indicators` 入库。
这是「指标体检」线的核心。

## 指标字段（指标库表的列）
| 字段 | 说明 | 示例 |
|------|------|------|
| indicator_name | 指标名称 | 抗拉强度 / 水分 / 外观 |
| value | 指标值（保留原文） | ≥ 315 / ≤ 0.5 / 3.0~5.0 |
| unit | 单位 | MPa / % / mm |
| op | 比较运算符 | ≥ / ≤ / = / ~ (范围) |
| lower / upper | 上下限（数值，便于比较） | 315 / null |
| test_method | 对应试验方法 | GB/T 228.1 |
| section | 所在章节号 | 5.2.1 |
| source_type | 来源 | table / text |
| source_loc | 定位 | 表2 / p16 |

## 抽取策略（两层）
1. **确定性（正则）**：从表格的"指标列"和正文"≥/≤/±/范围"句式抽。覆盖率高、可复现。
2. **语义兜底（LLM，可选）**：对含糊表述（如"应符合X要求"）用大模型补抽。
   原型期先只做确定性，必要时再开 LLM。

默认使用正则提取。显式使用 LLM 的结果仅作为候选项，准入结论为 `needs_review`，不得自动入库；未执行提取审核也不得入库。

`extract.py` 仅生成 `indicators.json`，不执行审核、不生成提取准入证据，也不能直接写入 SQLite。需要审核、准入和条件入库时，使用受支持的第②段入口：`python scripts/stage2_extract.py output/<doc_id> --engine regex`。

## 用法
```bash
python skills/extract_indicators/extract.py output/<doc_id>/intermediate.json --doc-id <doc_id>
# 输出 output/<doc_id>/indicators.json
```
