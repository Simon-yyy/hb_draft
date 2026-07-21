# 第②段提取准入设计

状态：已完成设计访谈，待书面规格复核

## 目标

在不改变 `intermediate.json`、`indicators.json`、`extract_audit.json` 或 SQLite 表结构的前提下，建立“提取准入”module，作为第②段指标进入 SQLite 的唯一 seam。默认路径保持本地：`regex` 提取；LLM 仅由 `--extract-engine llm` 显式选择。

## 范围

本切片负责第②段的抽取结果、提取审核结果、准入决定、SQLite 写入与报告摘要之间的闭环。

本切片不改 OCR、表格修复、审核 prompt、LLM client、SQLite schema、`intermediate.json`、`indicators.json` 或历史产物迁移。LLM 结果的表/页/章节来源链属于后续 Intermediate Artifact 深化工作。

## 领域术语

- **提取准入（Extraction Admission）**：对一份指标提取结果是否可写入 SQLite 的可追溯决定。它不是指标抽取，也不是审核；它消费二者的已有结果。
- **准入证据（Admission Evidence）**：`extraction_admission.json`，将指标文件和审核文件的摘要与一次准入决定绑定。

## Module 与 interface

新增 `corelib/extraction_admission.py`，集中拥有：

1. 读取指标、审核和执行模式，得出准入决定。
2. 写入与读取准入证据。
3. 在入库前验证准入状态、`doc_id` 和指标文件 SHA-256；失败时给出可定位拒绝原因。

调用方不解析准入 JSON，也不自行复制规则。`stage2_extract.py` 请求并记录决定；`store.py` 请求入库许可；报告只读取记录的证据。

## 状态语义

| 状态 | 条件 | SQLite |
|---|---|---|
| `accepted` | `regex` 提取；审核已执行；审核无错误与 `fail`；`warn` 可存在 | 允许 |
| `needs_review` | 显式 LLM、`--no-audit`、审核缺失、审核异常或审核含 `fail` | 禁止 |
| `rejected` | 指标文件或必需输入不可解析、`doc_id` 或摘要不一致 | 禁止 |

`--no-store` 保留原含义：即使结果 `accepted`，也不写 SQLite，并记录 `skipped_by_user`。当状态不是 `accepted` 时，绝不调用现有的删后写逻辑；同一 `doc_id` 的既有 accepted 记录保持不变。

## 准入证据

新增 `output/<doc_id>/extraction_admission.json`，字段为：

- `schema_version`、`doc_id`、`created_at`、`extract_engine`
- `indicators`: 相对路径、SHA-256、指标数量
- `audit`: 是否请求、相对路径、SHA-256（未审核为 `null`）、观察到的状态
- `decision`: `accepted`、`needs_review` 或 `rejected`，以及原因列表
- `storage`: `pending`、`stored`、`skipped_by_user` 或 `not_permitted`，及数量

该证据是附加产物；旧 output 没有它时，旧报告仍能生成，但旧 `indicators.json` 不能再直接写入 SQLite。

## 行为兼容性

保留所有既有命令和参数名。以下是刻意的安全收紧：

- `scripts/run_all.py` 与 `scripts/stage2_extract.py` 的默认 `--extract-engine` 从 `llm` 改为 `regex`。
- `--no-audit` 不再绕过可信入库；只产生待核结果。
- `skills/store_indicators/store.py <indicators.json>` 需要同目录有效且摘要匹配的准入证据。

表格质量状态及其阈值不变；`warn` 仍可入库。未引入新的审核分数阈值。

## 报告

体检报告新增简短“指标入库准入”摘要：决定、实际入库或跳过数量、原因、以及准入证据相对路径。没有证据时保持旧报告行为。

## 测试与验收

全部测试本地运行，不调用网络、GPU、模型或真实 SQLite：

1. `regex + audit pass` 与 `regex + audit warn` 为 `accepted`。
2. 审核 `fail`、缺失、异常、`--no-audit` 与显式 LLM 均为 `needs_review`。
3. 损坏输入、`doc_id` 不一致和 SHA-256 不一致均为 `rejected`。
4. 非 `accepted` 和 `--no-store` 不写入临时 SQLite；非准入重跑保留旧 accepted 记录。
5. `store.py` 的直接调用必须拒绝无证据、非准入和摘要不匹配。
6. 报告在存在证据时展示摘要，在旧 output 缺证据时保持兼容。
7. 既有契约、质量门控、模型 JSON 解析和导入冒烟检查持续通过。

验收完成条件：默认全流程不触发远程提取；没有有效准入证据的任何调用路径都不能写 SQLite；报告、准入证据与 SQLite 写入结果一致。

## 回滚与迁移

不进行数据库 schema 迁移，也不自动为旧 `indicators.json` 补发证据。旧数据库记录保持不动；若需按新规则重新入库，必须重新运行第②段。回滚只需移除本切片的代码路径；新增证据文件不影响旧产物读取。
