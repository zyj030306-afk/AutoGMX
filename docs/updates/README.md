# AutoGMX 更新与验证记录

这里集中保存版本发布说明、逐版本修改清单、测试报告、科学正确性审计、专项修复报告，以及本版设计与实施计划。软件使用方法仍见仓库根目录的 [README](../../README.md)、[用户指南](../../USER_GUIDE.md) 和 [MD 工作流指南](../../MD_WORKFLOW_GUIDE.md)。

## 当前源码版本：0.6.28

| 用途 | 文件 |
| --- | --- |
| 版本记录 | [v0.6.28](v0.6.28.md) |
| 绑定证据与修复说明 | [数据集绑定报告](DATASET_BINDING_V17_2_1_REPORT.md) · [外部输入来源报告](EXTERNAL_INPUT_PROVENANCE_V17_2_1_REPORT.md) |
| 源码回归与剩余真实运行门禁 | [V17.2.1 回归报告](V17_2_1_REGRESSION_REPORT.md) |
| 设计与实施计划 | [V17.2.1 计划](2026-09-30-v17-2-1-input-binding-implementation-plan.md) · [预修复审计](DATASET_BINDING_PROVENANCE_V17_2_1_PRE_REPAIR_AUDIT.md) |
| 真实 GROMACS/HPC 操作清单 | [V14 清单](REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md) · [SASA 清单](REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md) |

v0.6.28 的源码门禁以 [V17.2.1 回归报告](V17_2_1_REGRESSION_REPORT.md) 的实测记录为准。本轮未生成源码、Linux 或 Windows 发行归档，也未推送 GitHub。真实 Windows/GROMACS、跨盘 IO 与 5+ GiB 性能为 **USER_VALIDATION_REQUIRED / NOT RUN**，不以源码测试替代。v0.6.27 的历史源码与归档门禁仍见 [V17 报告](TRAJECTORY_CAPABILITY_V17_REPORT.md)。

## 历史版本

发布记录按 `v<版本>.md` 命名，以下从新到旧排列。当前版本 0.6.28 的记录见上方，历史验证结论不随版本递增而改写。

| 版本 | 主要内容 |
| --- | --- |
| [0.6.27](v0.6.27.md) | 单帧轨迹能力 V17、GUI 滚轮保护、跨会话续分析及对比来源；[当时的验证报告](TRAJECTORY_CAPABILITY_V17_REPORT.md) · [详细更新](RELEASE_NOTES_v0.6.27.md) |
| [0.6.26](v0.6.26.md) | Analysis Closure V15；[当时的验证报告](ANALYSIS_CLOSURE_V15_REPORT.md) |
| [0.6.25](v0.6.25.md) | 重型抽帧物化与科学中间结果复用；[V14 报告](ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md) · [性能报告](PERFORMANCE_REUSE_V14_REPORT.md) · [SASA V14.3 报告](SASA_VALIDATION_REUSE_V14_REPORT.md) |
| [0.6.24](v0.6.24.md) | GUI Contract V13；[当时的完整验证记录](GUI_CONTRACT_V13_REPORT.md) |
| [0.6.23](v0.6.23.md) | Analysis V12：科学身份、来源、SASA 与比较可信度 |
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
