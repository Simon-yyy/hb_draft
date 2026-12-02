# 标准解析与交付工程

当前保留 PDF → OCR → 结构化 → 指标抽取 → 规范性体检 → 七大资产交付，以及必要的运维和回归验证。新业务的输入、流程和验收条件尚待重新定义；本轮整理不改变解析与交付算法。

更新：2026-10-22。

## 入口与源码

- [当前系统说明](current-system.md)：处理流程、七份资产、审核与指标准入、后续业务调整边界。
- [code review](<code review.md>)：结合原始项目与历史产物的当前流水线升级方案，含问题证据、拟改文件、实施批次与验收要求。
- [PDF 完整识别升级实施方案](PDF完整识别升级实施方案.md)：保留七阶段任务、契约、测试和回退目标，已同步部分功能接入状态；最新问题与表格细化设计见下一份整改方案。
- [代码审查整改与四向表格识别方案](代码审查整改与四向表格识别方案.md)：汇总 2026-10-27 的 10 项 P1、证据与整改验收条件，并细化上下左右边界定位、全局网格和复杂表格渲染；当前整改与完整验收未完成。
- [工程导航](../MAP.md)：按模块定位入口。
- [Agate 工程上下文](../contexts/context.md)：数据契约、已知问题和验证边界，保留原路径。
- [解析技能](../skills/parse_standard/parse.py)、[指标抽取](../skills/extract_indicators/extract.py)、[规范性体检](../skills/check_compliance/check.py)、[存储准入](../corelib/extraction_admission.py)。
- [批跑调度](../scripts/batch_run.py)、[资产构建](../corelib/standard_assets.py)、[发布与备份](../corelib/asset_publication.py)。

## 本地使用

在工程根目录运行，使用已有的 `.venv/bin/python`。以下路径和 `DOC_ID` 均需替换；两段命令中的目录末级名称须与第一段 `--doc-id` 相同。依赖声明见 [pyproject.toml](../pyproject.toml)；离线权重保留在 `models/`，GPU 服务按需启动。

分两段执行可以明确区分 OCR 与抽取；以下示例不进行入库：

```bash
.venv/bin/python -m scripts.stage1_ocr /path/to/standard.pdf --doc-id DOC_ID --out output/DOC_ID --no-audit
.venv/bin/python -m scripts.stage2_extract output/DOC_ID --engine regex --no-audit --no-store
```

跳过审核会记录为未核验，不代表通过审核。生产入库需要与当前指标相匹配的准入证据。`run_all.py` 的阶段选择存在已记录问题，见工程上下文；当前使用上面的独立阶段入口。

若需要执行模型审核，先配置工程上下文列出的模型连接参数，再移除对应 `--no-audit`；OCR 审核失败需中断时添加 `--strict-audit`。只要第二阶段保留 `--no-store`，它就不会请求写入指标库。

存量规整默认输出正文和表格指定件，保留原件；该命令不等于补齐七份资产：

```bash
.venv/bin/python -m scripts.format_standard_md /path/to/standard-directory
```

批跑和规整参数可先通过帮助核对：

```bash
.venv/bin/python -B -m scripts.batch_run --help
.venv/bin/python -B -m scripts.format_standard_md --help
```

批跑示例暂不固定 NAS 或 GPU 参数；其 `--no-deliver` 仅关闭交付同步，不能代替独立第二阶段的 `--no-store`。

## 文档目录

当前说明与有效规则保留在 `docs/`；历史业务参考和审查记录统一存放于 `.archive/docs/`，下列历史资料链接直接指向归档。

- [原始项目复用与 OCR 基线](ocr-baseline.md)：四组真实 PDF、历史产物、逐页证据与可执行检查命令。
- [标准目录命名规范 v1.1](rules/标准目录命名规范.md)：保留题名有效符号的命名约束。
- [格式规则](../.archive/docs/reference/format-rulebook.md)、[跨标准复用框架](../.archive/docs/reference/cross-standard-pipeline-reuse-framework.md)、[规整操作说明](../.archive/docs/reference/标准格式规整与多标准复用操作手册.md)：历史设计与业务参考，使用前对照当前源码和命令帮助。
- [去重规范](../.archive/docs/reference/file-and-data-deduplication-specification.md)、[全链路业务规范](../.archive/docs/reference/标准大数据解析与治理全链路规范总则.md)、[内容质检](../.archive/docs/reference/标准文件内容规范化与深度穿透质检工程指南.md)。
- [七资产说明](../.archive/docs/reference/标准7大规范化交付资产重构与内容规范工程指南.md)、[规则重生成 SOP](../.archive/docs/reference/specified-regen-sop.md)、[交付交接 V3](../.archive/docs/reference/行业标准最新数据同步与数据库增量更新交接文档_V3.md)。
- [通用审查](<../.archive/docs/reviews/code review文档.md>)、[国标审查](<../.archive/docs/reviews/国标code review文档.md>)、[行标章节审查](<../.archive/docs/reviews/code review_行标修复.md>)、[七资产核查](../.archive/docs/reviews/国标与行标七大资产三层核查及规范化修复方案.md)、[2026-10-20 重生成方案](../.archive/docs/reviews/OCR_full_regeneration_plan.md)。审查中的“待实施”属于当时记录，本轮未重新验证每个发现的现状。
- [清理与恢复说明](cleanup.md)：根目录整理范围、快照和历史数据位置。

## 验证与边界

轻量回归使用 `.venv/bin/python -B -m scripts.<测试模块>`。常用入口为 `scripts.smoke_imports`、`scripts.test_contracts`、`scripts.run_quality_unit_tests`；完整模块清单和 2026-10-22 已执行结果见工程上下文。改文件后仍须依次运行 `~/.local/bin/agent-cli check` 和 `agate verify --skip-guard`；Agate 当前只有静态检查。

四份历史 OCR 基线的源 PDF、逐页图片与历史结果现已从原始项目导入 `.archive/ocr_baseline/`。使用 `.venv/bin/python -B -m scripts.run_ocr_baseline --inspect --historical` 检查局部断言；历史结果仍需对照原件，轻量检查通过不能代替真实 PDF 全文核验和 GPU 端到端验收。历史交付数量、外部数据库状态和 NAS 路径仅作为原文参考，本轮未重新盘点，也未执行生产库写入。
