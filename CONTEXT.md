# 项目领域词汇表（CONTEXT.md）

> 本文件是**领域语言**的单一真相源，只记录业务/领域概念，不含实现细节。
> 术语在 `/grill-with-docs`、`/codebase-design`、`/improve-codebase-architecture` 等 skill 会话中**一旦结晶就立即写入**，不批量补。
> 与代码冲突时以代码为准，并在此处修正。

## 待体检文档 / The Document Under Inspection

- **企业标准（Enterprise Standard）**：受检对象。一份含图、表、文字、水印的多模态 PDF，遵循 GB/T 1.1-2020 起草规则。例：`Q/XXX 001-2024 某食品理化指标`。
- **体检（Inspection）**：对一份企业标准做两条线的检查：① 规范性体检（结构/编号/引用/图表）② 指标体检（抽取技术指标入库）。产物是「体检报告」。
- **体检报告（Inspection Report）**：最终交付物，一份 Markdown，汇总规范性结论 + 指标清单 + 解析质量证据链 + 审核结论。

## 检查线 / Inspection Lines

- **规范性体检（Compliance Inspection）**：对照 GB/T 1.1-2020 等元标准，检查标准文档自身的规范性（前言/范围/引用文件/编号连续性/层级/引用年代号/图表编号等，规则 C1–C10）。确定性规则，不依赖 LLM。
- **指标体检（Indicator Inspection）**：从正文/表格抽取技术指标（指标名/运算符/数值/单位），结构化入库。

## 流水线 / The Pipeline

- **双段双审（Two-Stage Two-Audit）**：核心流程隐喻。第①段 OCR 解析后跟一个 OCR 审核；第②段指标提取后跟一个提取审核。每段产出都经"机器做 + AI 审"两道。
- **第①段 / Stage 1（OCR 段）**：PDF → PaddleOCR 解析 → `intermediate.json` → 导出 `ocr_text.md` → OCR 审核。产出可读文本与结构化中间产物。
- **第②段 / Stage 2（提取段）**：`ocr_text.md`/`intermediate.json` → 指标提取 → 提取审核 → 提取准入 →（获准时）入库 → 规范性体检 → 汇总报告。

## 数据契约 / The Contract

- **中间产物（Intermediate Artifact）**：`intermediate.json`。第①段的唯一产出，第②段所有下游技能的唯一输入。是"单 Agent + Skills"与未来"多智能体"之间的解耦点。包含章节树 / 表格 / 图清单 / 引用 / 全文 / 解析画像。
- **指标（Indicator）**：一个结构化的技术指标，含指标名、运算符、数值、单位、所属章节、来源表。入库到 SQLite。
- **提取准入（Extraction Admission）**：对一次指标提取是否可以进入指标库的业务判定；结论可为接受、待复核或拒绝。

## LLM 交互 / LLM Interaction

- **模型输出（Model Output）**：LLM 对一次 prompt 的原始文本返回。不可信——可能裹 ```json 代码块、带前后解释文字、截断、含多余逗号。需经"解析"才能信任。
- **解析模型 JSON（parse model JSON）**：把不可信的**模型输出**转成可信的 `dict` 的动作。手段包括剥离 ```json 包裹、截取首个 `{` 到末个 `}`、容错重试。这是 `llm_client` 的**内部接缝**（internal seam），不暴露给 skill——skill 只用 `vision_json` / `text_json` 等公开入口。

---

_最后更新：2026-07-06（grilling 候选⑤，确立「模型输出 / 解析模型 JSON」术语）_
