# 项目模块地图 (MAP.md / Agent Navigation)

更新：2026-10-22。当前范围为标准 PDF → OCR → 结构化 → 指标抽取 → 规范性体检 → 交付，以及必要运维和回归验证。新业务流程尚未重设计。

## 一、定位与寻路

工程路径：`/home/zkbz01/std_datadraft`。当前使用 `.venv/` 中的 Python 3.11；依赖版本以 [pyproject.toml](pyproject.toml) 为准，离线 OCR 权重在 `models/`。

按 `MAP.md` → [contexts/context.md](contexts/context.md) → 目标源码/脚本寻路，严禁全仓盲扫。业务文档统一从 [docs/README.md](docs/README.md) 进入；流程和资产语义见 [当前系统说明](docs/current-system.md)。

## 二、核心入口

- **OCR 与审核**：[stage1_ocr.py](scripts/stage1_ocr.py) → [parse.py](skills/parse_standard/parse.py)、[paddle_engine.py](skills/parse_standard/paddle_engine.py)、[assemble.py](skills/parse_standard/assemble.py)；落盘中间数据并导出正文与表格。
- **指标、准入与体检**：[stage2_extract.py](scripts/stage2_extract.py) → [extract.py](skills/extract_indicators/extract.py)、[extraction_admission.py](corelib/extraction_admission.py)、[check.py](skills/check_compliance/check.py)；报告由 [run_all.py](scripts/run_all.py) 的 `build_report` 生成。
- **存储**：[store.py](skills/store_indicators/store.py) 校验准入证据后写本地 SQLite。历史实体治理使用的生产 MySQL 不属于当前主链路。
- **标准比对与防伪核查**：[compare_standards.py](scripts/compare_standards.py) → [skills/standard_comparator/comparator.py](skills/standard_comparator/comparator.py)、[generate_enterprise_water_comparison.py](scripts/generate_enterprise_water_comparison.py) 与 [generate_service_unit_water_comparison.py](scripts/generate_service_unit_water_comparison.py)；输入多份同类标准 PDF 自动判别、穿透附录提取全量表格、执行数值物理回溯校验（Number Grounding），一键生成 0 处 `<br>` 的 Typora 原生 Markdown 看板、含原生表格与对比总表的多 Sheet Excel 以及结构化 JSON。
- **批跑**：[batch_run.py](scripts/batch_run.py) 管理检查点、超时、重试、收尾和交付；入口参数见 `--help`。`run_all.py` 的 `--stage` 存在已知问题，独立阶段命令见业务首页。
- **分卷**：[build_qibiao_hardlink_parts.py](scripts/build_qibiao_hardlink_parts.py) 读取 `QIBIAO_QUEUE_CSV`，可用 `QIBIAO_PART_ROOT` 指定硬链目标；[run_sequential_qibiao_parts.sh](scripts/run_sequential_qibiao_parts.sh) 仍绑定历史 NAS 分卷布局，使用前核对路径。

## 三、公共模块与契约

- [contracts/intermediate.py](contracts/intermediate.py)：中间文档、表格质量、结构与兜底元数据契约。
- [preprocess.py](corelib/preprocess.py)、[pdf_render.py](corelib/pdf_render.py)：图像预处理与 PDF 渲染。
- [export_text.py](corelib/export_text.py)：新解析正文与表格导出。
- [source_layout.py](corelib/source_layout.py)、[source_render.py](corelib/source_render.py)、[source_fidelity.py](corelib/source_fidelity.py)：页面顺序、来源关联、渲染及内容保留核验。
- [standard_naming.py](corelib/standard_naming.py)、[standard_metadata.py](corelib/standard_metadata.py)、[organization_names.py](corelib/organization_names.py)：标准身份、元数据与机构名公共处理。
- [llm_client.py](corelib/llm_client.py)：多模态与文本模型客户端；[mem_limit.py](corelib/mem_limit.py)：进程地址空间限制。

## 四、规整、交付与索引

- [format_standard_md.py](scripts/format_standard_md.py)：离线规整正文与表格，默认生成指定件；不等于补齐七份资产。
- [regen_specified.py](scripts/regen_specified.py)、[regen_rules/](scripts/regen_rules)、[verify_specified.py](scripts/verify_specified.py)：规则重生成与 G1～G7 检查；[run_specified_pipeline.py](scripts/run_specified_pipeline.py) 为批量入口。
- [standard_assets.py](corelib/standard_assets.py)：从文档快照构建七份指定资产；[asset_publication.py](corelib/asset_publication.py)：清单、备份与逐文件发布。
- [merge_hangbiao_by_std.py](scripts/merge_hangbiao_by_std.py)、[hangbiao_std_id.py](scripts/hangbiao_std_id.py)、[normalize_hangbiao_prefixes.py](scripts/normalize_hangbiao_prefixes.py)：行标交付与前缀治理。
- [refresh_connector_index_from_by_std.py](scripts/refresh_connector_index_from_by_std.py)：由交付目录重建连接器索引；[export_std_catalog.py](scripts/export_std_catalog.py)：目录清单导出。

## 五、运维入口

- [start_ocr_services.sh](scripts/start_ocr_services.sh) / [stop_ocr_services.sh](scripts/stop_ocr_services.sh)：GPU 0、1 四实例，端口 9100～9103。
- [start_ocr_gpu2_dual.sh](scripts/start_ocr_gpu2_dual.sh) / [stop_ocr_gpu2_dual.sh](scripts/stop_ocr_gpu2_dual.sh)：GPU 2 双实例，复用 9102、9103，与四实例方案存在端口冲突。
- [ocr_service.py](scripts/ocr_service.py)：本地 HTTP OCR 服务。
- [monitor_ocr_batch.py](scripts/monitor_ocr_batch.py) 及对应启停脚本：批跑异常与孤儿进程监控；[monitor_gpu_oom.sh](scripts/monitor_gpu_oom.sh)：GPU 显存守护。
- [remount_tra_bk.sh](scripts/remount_tra_bk.sh)：历史 NAS 挂载恢复工具。

服务脚本含启停进程、挂载和固定路径操作。当前 `logs/` 仍有监控写入，属于实时运行数据。

## 六、目录与文档边界

根目录保留 `corelib/`、`contracts/`、`scripts/`、`skills/`、`docs/`、必要环境、模型及项目配置。`.archive/ocr_baseline/` 保存四组真实 OCR 样本及来源清单，`.archive/origin_project/` 保留用户提供的原项目。运行工具可能重新生成 `output/`、`db/`、`logs/` 等目录。历史原项目、样本、审查与参考资料统一存放于 `.archive/`，不得重新放入根目录或活动子目录，也不在原位置保留兼容软链接。

`MAP.md`、指向它的 `AGENTS.md`、`TASK.md`、`MEMORY.md`、`contexts/context.md` 属于 Agate 工程元数据，保留原位。`docs/rules/` 为业务规范；`.archive/docs/reference/` 为机制和历史业务参考；`.archive/docs/reviews/` 为历史审查记录，不能据此推定问题已修复。

历史脚本、台账、批跑输入/检查点、输出与旧日志已归档到 `.archive/`。恢复位置、迁移核验口径和快照见 [清理与恢复说明](docs/cleanup.md)。生产库及外部交付数量未在本轮重新核验。

## 七、验证入口

开展 PDF 识别准确度、图表公式完整性或原文顺序改造前，先读 [code review](<docs/code review.md>)，按其中的当前证据与实施批次确定范围；文档中的待实施方案不能当作已完成功能。

轻量回归清单、数据契约与已知问题见 [工程上下文](contexts/context.md)。四份历史 OCR 基线的 PDF、逐页缓存和产物已从原项目导入；[基线说明](docs/ocr-baseline.md) 提供检查命令。历史产物不是全文真值，本地断言通过仍需结合真实 PDF 与 GPU 验收。

## 八、Agate 协作门禁与安全公理 (Agate Gate Rules)

1. **两阶段硬门禁 (Two-Phase Gate)**: 遇到任何排查、修改或开发任务，首轮仅输出根因分析、精简方案与拟改动文件清单，严禁直接动手修改代码。必须等待用户明确回复「执行」后方可在下一轮落盘实施。（冷启动完善 MAP.md/context.md 享受协议豁免）。
2. **两步门禁验证（改文件后强制）**: 每次 Agent 写入/修改文件后，强制执行：
   - 第 1 步：`~/.local/bin/agent-cli check`（环境与沙盒合规校验）
   - 第 2 步：`agate verify --skip-guard`（闭环测试与门禁自检）
3. **动作外溢死锁与显式授权公理 (The Explicit Mandate Rule)**:
   - Git 提交/推送、数据库 DDL/DML 变更、破坏性删除等外溢操作**默认处于 100% 绝对死锁状态**；
   - 用户回复常规“执行”、“好的”仅解锁本地闭环动作，唯有用户在当前指令中给出指向该动作的明确动词（如“提交代码”、“推送到远程”）时方可解锁执行。
4. **文档维护神圣公理**: 业务文档维护**严格仅限本文件 (`MAP.md`) 与 `contexts/context.md`**，严禁篡改业务 README 或外部交付手册。

当前会话中，用户已明确授权清理并更新 `docs/` 下的业务文档；该授权覆盖本次文档维护范围。后续任务仍按当时用户授权执行。
