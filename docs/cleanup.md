# 项目清理与恢复

## 当前目录约定

工程根目录保留 `corelib/`、`contracts/`、`scripts/`、`skills/`、`docs/` 和必要的离线模型 `models/`，以及项目配置与 Agate 协作元数据。

当前监控会持续向 `logs/` 写入新的日志和状态，该实时运行目录保留；旧日志已单独封存。清理没有停止或重配监控服务。

`contexts/context.md`、`MAP.md`、`AGENTS.md`、`TASK.md`、`MEMORY.md` 属于工程框架要求，保留原位置。用户明确要求集中的是业务文档；门禁脚本保持原样。

当前业务说明集中在本目录，`rules/` 保留有效命名规范。历史机制与业务参考统一移至 `.archive/docs/reference/`，历史审查记录移至 `.archive/docs/reviews/`。历史文件不再存放于根目录或活动子目录，也不保留原路径软链接。

## 历史数据位置

- 原始项目：`.archive/origin_project/`。
- 四组 OCR 历史样本、产物和来源清单：`.archive/ocr_baseline/`；历史基线检查报告也写入其 `reports/` 子目录。
- 历史业务参考与审查记录：`.archive/docs/`。
- 本次迁移前文档、配置和清单快照：`.archive/history_layout_20261022/before.tar.gz`；迁移记录见同级 `manifest.json`。

- 先前的恢复备份：`.archive/backup/`。原有快照、归档文件和清单未删除。
- 五个已移出根目录的数据目录：`.archive/backup/project_cleanup_20261022_3963b8ad/root_data_cleanup/archive/` 下的同名目录。
- 先前的日志、输出和指定件暂存：`.archive/runtime_before_20261022/`。
- 本轮文档整理快照与清单：`.archive/docs_cleanup_20261022/before.tar.gz`、`manifest.json`。

旧清单中以 `backup/` 开头的归档定位，当前应在前面加 `.archive/`；其原始清单和文件内容保留，历史记录不重写。归档中的绝对旧路径属于当时事实，不代表目前仍有根目录入口。

恢复时先解到独立目录并核对清单，再恢复需要的工作副本。运行中的批处理应显式指定输入、输出及检查点，避免直接写入历史归档。新任务仍可能按现有工具的默认参数创建新的 `output/`、`logs/` 等运行目录。

## 文档更新快照

2026-10-22 当前说明更新前的文档、工程地图和 Agate 上下文保存于 `.archive/project_docs_update_20261022/before.tar.gz`，文件摘要与本次核验结果见同级 `manifest.json`。当前文档新增 [系统说明](current-system.md)，工程地图收敛为入口导航；历史业务细节保留在原文快照及参考资料。

## 本轮文档取舍

- 保留命名 v1.1，移除 v1.0；保留交接 V3，移除 V2。
- 移除 2026-09-08 的旧重生成任务计划，保留较新的重生成风险审查及规则机制说明。
- 移除重复的历史分卷操作汇总和旧 Windows MVP 使用说明；当前使用入口见本目录首页。
- 审查和业务资料的历史日期、样本结果以及待实施状态不当作当前生产结论。
