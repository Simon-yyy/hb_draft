# Skill: audit_ocr（OCR审核Agent）

视觉大模型逐页审核OCR结果是否忠实于原图。

## 职责
对每页标准文档，比对【页面原图】与【该页OCR识别出的文本】，逐项判断一致性，
标注出OCR错误（错字/漏字/表格错位/数字符号错误/水印误识等）。

## 输入
`output/<doc_id>/pages/page_XXXX.png`（原图）+ `page_XXXX.json`（OCR结果）

## 输出
- `pages/page_XXXX.audit.json`：逐页审核缓存
- `ocr_audit.json`：汇总（平均一致性、通过页数、低质量页清单、逐项结果）

## 审核维度（逐项 + 证据）
1. 文字一致性
2. 表格完整性（行列/错位）
3. 数字与符号准确性（≥≤±%/编号）—— 重点，影响指标提取
4. 内容遗漏（原图有OCR漏）
5. 多余内容（水印被当正文）

每项 pass/warn/fail/na + evidence（具体不一致原文片段）。

## 用法
```bash
python skills/audit_ocr/audit.py output/<doc_id>              # 全审
python skills/audit_ocr/audit.py output/<doc_id> --page-only 5  # 只审第5页
python skills/audit_ocr/audit.py output/<doc_id> --force       # 忽略缓存重审
```

## 设计
- 视觉模型同时看 [图 + OCR文本片段 + 审核指令]（用 llm_client.vision_json_with_text）
- prompt 固化在 prompts.py，保证可复现
- 逐页缓存省token，删 page_XXXX.audit.json 即重审该页
- 复用 pass/warn/fail/needs_review 状态体系，与 check_compliance 口径一致
