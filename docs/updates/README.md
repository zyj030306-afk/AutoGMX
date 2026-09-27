# AutoGMX 更新与验证记录

这里集中保存版本发布说明、逐版本修改清单、测试报告、科学正确性审计和专项修复报告。软件使用方法仍见仓库根目录的 [README](../../README.md)、[用户指南](../../USER_GUIDE.md) 和 [MD 工作流指南](../../MD_WORKFLOW_GUIDE.md)；设计与实施计划留在 `docs/superpowers/`。

## 当前版本：0.6.23

| 用途 | 文件 |
| --- | --- |
| 版本发布记录 | [v0.6.23](v0.6.23.md) |
| 详细更新说明 | [RELEASE_NOTES_v0.6.23](RELEASE_NOTES_v0.6.23.md) |
| 科学正确性结论 | [Analysis V12 报告](ANALYSIS_SCIENTIFIC_CORRECTNESS_V12_REPORT.md) |
| 修复前基线 | [Analysis V12 审计](ANALYSIS_V12_PRE_REPAIR_AUDIT.md) |
| 本次仓库整理 | [2026-09-27 仓库与文档更新](2026-09-27-repository-documentation-update.md) |
| 尚需人工执行的真实 GROMACS 验证 | [验证清单](../../REAL_GROMACS_VALIDATION_CHECKLIST.md) |

截至 V12 源码验收，完整测试为 **3,799 passed、33 skipped、0 failed**；源码 ZIP 和 Linux TAR.GZ 已完成当时的清单与校验和核对。真实 GROMACS 2020.3/现代版本运行仍为 **USER_VALIDATION_REQUIRED / NOT RUN**。仓库文档整理不改变这一结论，也不把旧归档的文件数当作新归档的文件数。

## 历史版本

发布记录按 `v<版本>.md` 命名，以下从新到旧排列。当前版本 0.6.23 的记录见上方，历史验证结论不随版本递增而改写。

| 版本 | 主要内容 |
| --- | --- |
| [0.6.22](v0.6.22.md) | Analysis V11：SASA 空间组装与配体成像 |
| [0.6.21](v0.6.21.md) | Analysis V10：SASA 组装、NDX 成员身份 |
| [0.6.20](v0.6.20.md) | Analysis V9：双科学轨迹与指标级 PBC |
| [0.6.19](v0.6.19.md) | Analysis V8：来源、缓存、能量及比较可信度 |
| [0.6.18](v0.6.18.md) | Analysis V7：剩余源码级正确性缺口 |
| [0.6.17](v0.6.17.md) | P0 修复、P450/heme 与 Linux/HPC 执行包 |
| [0.6.16](v0.6.16.md) | 源码包版本身份与归档核对 |
| [0.6.15](v0.6.15.md) | Windows 安全停止状态机 |
| [0.6.14](v0.6.14.md) | 来源优先的分析与比较 |
| [0.6.13](v0.6.13.md) | Windows/Linux 成对发行与比较分析 |
| [0.6.12](v0.6.12.md) | 无体相盐语义 |
| [0.6.11](v0.6.11.md) | 实时 MD 进度刷新 |
| [0.6.10](v0.6.10.md) | 历史整合版 |

其他文件沿用原命名以便追溯：`MODIFIED_FILES_V*.md` 是逐版本修改清单，`PYTHON_TEST_REPORT*.md` 是测试记录，`ANALYSIS_*` 是科学正确性基线和结论，`RELEASE_NOTES_v*.md` 是较详细的发布说明，日期开头和专题命名的文件是专项审计、实现与验证报告。历史科学结论保持原样；必要的相对链接和当前仓库状态说明已同步修正。
