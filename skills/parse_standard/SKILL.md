# Skill: parse_standard（视觉大模型驱动）

解析企业标准 PDF → 统一中间格式 JSON（章节树 + 表格 + 图清单 + 引用）。
这是所有下游 Skill（指标抽取 / 规范性体检 / 入库）的唯一数据来源。

## 为什么用视觉模型
中文标准 PDF 常用 CID/Identity-H 字体编码且丢失 Unicode 映射，导致文字层是乱码、
无法直接选中复制。视觉模型"看页面图"而非"读文字层"，从根本上绕开该问题，同时一步
完成 OCR + 版面分析 + 图表分离。

## 流程
1. PyMuPDF 把每页渲染成 PNG（`scripts/pdf_render.py`，默认 180dpi）
2. 视觉大模型逐页识别（`prompts.py` 固化指令）→ 每页结构化 JSON
3. 跨页合并（拼正文 / 合并续表 / 建章节树 / 抽引用）
4. 输出 `intermediate.json`

## 用法
```bash
# 先配置 API（复制 scripts/.env.example 为 scripts/.env 并填 Key）
# 全文解析
python skills/parse_standard/parse.py <pdf> [--doc-id ID] [--out output/<id>]

# 只解析指定页（调试 prompt）
python skills/parse_standard/parse.py <pdf> --page-only 16

# 指定页范围
python skills/parse_standard/parse.py <pdf> --start 1 --end 10
```

## 断点续跑
每页结果缓存于 `output/<doc_id>/pages/page_XXXX.json`，已存在则跳过（省 token）。
删掉对应缓存即可重跑某页。

## 输入/输出
- 输入：原生数字 PDF（扫描件也可，视觉模型同样处理）
- 输出：`output/<doc_id>/intermediate.json`（契约见根目录 `schema.md`）

## 关键设计
- **prompt 固化在 `prompts.py`**：保证多次调用结果可复现（体检要求稳定）。
- **温度 0.1**：降低随机性。
- **续表合并**：`is_continued` 标记的跨页表自动拼接到前一张表。
- **section_id 回填**：表/图按题注匹配到所属章节，保证可追溯。

## 依赖
- PyMuPDF（渲染）、openai SDK（视觉 API，见 `scripts/llm_client.py`）
- 需在 `scripts/.env` 配置 `VISION_LLM_API_KEY / BASE_URL / MODEL`
