# Issue: 第②段提取准入与可信入库

## What to build

建立“提取准入”这一端到端垂直切片：默认使用本地 regex 抽取；把指标文件、提取审核结果和执行模式收敛为可追溯的准入决定；只有有效的 `accepted` 决定才能写入 SQLite。生成 `extraction_admission.json`，并在体检报告中展示该决定。

LLM 仅保留为显式候选路径；在尚无表/页/章节来源链的前提下，它必须产生 `needs_review`，不能自动入库。`--no-audit` 与审核异常同样不能绕过入库。直接调用 `store.py` 也必须验证准入证据与 `indicators.json` 的 SHA-256。

## Acceptance criteria

- [ ] 默认第②段选择 regex；既有 CLI 参数名不变。
- [ ] 每次第②段都写出可追溯的 `extraction_admission.json`；它绑定 doc_id、指标摘要、审核摘要、决定和入库状态。
- [ ] regex + 可接受审核可入库；warn 不改变现有可用性。
- [ ] LLM、审核 fail/缺失/异常、`--no-audit` 和摘要不匹配都不能写 SQLite。
- [ ] 非准入重跑不删除同 doc_id 的已入库记录；`--no-store` 记录用户跳过而不写库。
- [ ] 直接 store 调用无法绕过准入证据。
- [ ] 报告展示准入结果；旧 output 缺证据时仍能生成报告。
- [ ] 新增测试无网络、无 GPU、无真实数据库写入；既有纯本地测试继续通过。

## Blocked by

None - can start immediately.
