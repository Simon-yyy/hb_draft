# Skill: audit_extract（提取审核Agent②）

纯文本大模型审核第②段提取结果的完整性、准确性、字段合理性。

## 职责
读【ocr_text.md原文】+【indicators.json提取结果】，逐项审核：
- 完整性：有无漏抽（原文有数值指标但结果没有）
- 准确性：有无误抽（型号/描述被当指标）
- 字段合理性：value/op/lower/upper 是否数学自洽

## 输入
`output/<doc_id>/ocr_text.md` + `indicators.json`

## 输出
`output/<doc_id>/extract_audit.json`（质量评分 + 逐项结果 + 漏抽/误抽清单）

## 用法
```bash
python skills/audit_extract/audit.py output/<doc_id>
```

## 设计
- 纯文本模型（TEXT_LLM_MODEL，比视觉模型便宜），不需要看图
- 复用 pass/warn/fail/needs_review 四态
- 同时输出 missing_indicators（漏抽）和 wrong_indicators（误抽）清单，便于迭代
