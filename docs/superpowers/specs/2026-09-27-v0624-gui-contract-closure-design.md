# AutoGMX v0.6.24 — GUI Contract Closure V13 设计

日期：2026-09-27。当前源码基线：v0.6.23。此文档记录用户确认的定向契约修复方案；实现前的逐项证据与最终分类另存于 `docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md`。当前仓库未找到任务中提到的 `01_AUTOGMX_HANDOFF_CONTEXT.md` 和 `02_NEXT_CHAT_STARTER_PROMPT.txt`，因此以当前源码而非历史叙述作为事实来源。

## 目标与边界

目标是使 Analysis/Comparison 页面展示、存储、冻结请求、worker 参数、已有 backend 科学定义、来源记录及最终状态一致。本轮不修改 RMSD、PCA、SASA、最小镜像、P450、多链受体或比较兼容性的科学算法；不改变 canonical metric ID、`geometry`/`aligned` 机器角色、`max_analysis_frames=0` 的全帧含义，以及已有数据集 `dataset_id` 身份。`ANALYSIS_IMPLEMENTATION_GENERATION` 保持 V12，除非实现审计发现确有数值定义或科学缓存身份变更，并以证据另行论证。

实现遵循六类证据：`CONFIRMED_BUG`、`SEMANTIC_PARITY_GAP`、`UI_LABEL_MISMATCH`、`UX_ENHANCEMENT`、`REGRESSION_ONLY`、`ALREADY_CORRECT`。前面三类可更改现有行为；enhancement 单列；已经正确的路径仅测试或保持。审计逐项记录文件、类/函数、控件标签/值、请求字段、worker/backend 参数与默认值、实际行为、科学意义、源码位置、决定和测试。

## 架构和组件

1. `app/gui/main_window.py` 的 `AnalysisPage` 负责模式相关提示、输入预检及请求冻结。`AnalysisBatchJob` 保持 frozen dataclass，只增补必需的 `rmsd_reference_mode`。`StandaloneAnalysisWorker` 继续只接收构造时冻结的值，不读取 Qt 控件；对 single 和 batch 都显式把 reference mode 传入现有 `run_standalone_analysis()`。
2. `app/gui/analysis_comparison_panel.py` 负责配置和展示自动/手动比较意图；`AnalysisPage` 负责使用既有 `ComparisonRequest`、`ComparisonWorker` 与完成数据快照启动比较。手动按钮是 `UX_ENHANCEMENT`，不创建第二套比较 backend，也不直接读取 XVG 绕过 provenance。`analysis/comparison.py` 的现有科学兼容性门保持唯一权威。
3. `analysis/scientific_report.py` 及 GUI 的 human-readable 名称仅修陈旧表述。`distance` 仍是质量加权受体—配体 COM separation，contacts 仍是最小原子对距离/接触数，`hbond` 仍是受体—配体跨组氢键，`rmsf` 仍保持原 machine ID 与实际多种输出。报告/控件改名不进入缓存、observable digest 或比较 key。
4. `analysis/standalone.py`、`analysis/pipeline.py`、`analysis/plan.py`、`analysis/scientific_identity.py`、`analysis/scientific_validation.py` 的现有科学定义作为对照和断言对象；只有审计证明真实参数传递缺口时才做局部修复。Project 的 `first_analyzed_frame` 与 `tpr` 语义不重新定义。

## 用户可见行为与数据流

### 输出目录

模式由当前实际执行分支决定：`_dataset_discovery is not None` 为 dataset/batch；否则为 single-input。single 留空时继续使用 `_resolved_analysis_output_dir()` 创建同级 `analysis_standalone/`，显示“输出目录（可选）／留空自动创建”；batch 显示“批量分析总输出目录（必选）”，留空时在创建或启动 worker 前报“请选择批量分析的总输出目录。”。两种模式切换时标签、placeholder/帮助同步恢复，不改变已有产物目录规则。batch 的写入能力、安全路径检查仍由现有预检执行。

### RMSD 参考

Standalone 新控件只存 `first_analyzed_frame` 或 `tpr`，默认前者。提示说明前者是时间窗/采样后实际进入分析的第一帧，而非原始轨迹 frame 0；`tpr` 是 TPR 参考坐标。数据流为控件值 → single 构造参数或 frozen `AnalysisBatchJob.rmsd_reference_mode` → `StandaloneAnalysisWorker.rmsd_reference_mode` → `run_standalone_analysis(rmsd_reference_mode=...)` → 既有 planned/realized definition、命令、provenance、报告。运行期间编辑控件不会改变已经冻结的 job。TPR 不可用时明确失败，绝不降级为第一分析帧。Project 页面原有选择继续显式写入项目配置并用同样两个 canonical 值。

### 比较状态和手动触发

自动比较关闭且比较已配置时，分析结束显示“比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较”，不把 `succeeded` 误作失败原因。未配置、Reference 缺失/未就绪/失败、Comparator 未就绪、分析失败、批次停止和比较已运行分别产生可辨的原因与信息；内部可以用短常量/辅助函数，无需为状态文案重构核心状态机。手动“立即运行比较”仅在已有完成批次、成功的 Reference 和至少一个成功的 Comparator、已选择指标且没有正在进行的比较/分析时可用。自动与手动入口共用构建 `ComparisonRequest` 的辅助路径，均从稳定数据集 ID、已完成结果、输出根目录和颜色冻结请求，再交由 `ComparisonWorker` 及现有兼容性检查；不得为手动入口创建第二套科学门禁。

### 标签和执行策略

Analysis 页面使用“受体–配体质心距离（COM）”“最小距离 / 接触数”“受体–配体氢键”“RMSF 涨落分析”等与当前输出一致的名称；RMSF tooltip 明确受体结果及存在配体时可产生的受体对齐配体逐原子位置 RMSF。报告中的距离标题同步标为 COM。先核对各复选框对 canonical metric 的映射，再只改确有错配的控件/文案。

执行策略现有 5000、2500、0 三个数值保持；增加“自定义”展示态。选择预设更新 spinbox；手工改帧数时，5000/2500/0 自动显示对应预设，其他值显示自定义，不反向覆盖用户数值。同步时阻断信号或作局部 guard，避免循环。0 始终表示完整时间窗内的全部帧。

## 错误、测试和验收

输入/GUI 预检、运行命令失败及科学比较不兼容分别呈现可辨消息；不通过静默替换科学选项来消除错误。建立 `tests/test_gui_backend_contract_v0624.py` 或现有等价测试模块，覆盖输出模式双向切换和 worker 前拦截、single/batch RMSD 两值全链路及 TPR 不降级、Project 对照、自动比较关闭、手动比较复用及兼容门、COM/H-bond/RMSF 指标 ID、预设双向同步、全帧 0、frozen job、稳定 dataset ID、全部 Analysis 指标复选框和非孤儿控件。真实 Qt 测试只在 PySide6/pytest-qt 可用时记为已运行；缺依赖不以 fake Qt 代替。

先运行 V13 定向测试、可用 GUI 测试、Analysis 测试，再基于最终源码运行 `python -m pytest -q` 和 `python -m compileall -q .`。若最后任何 `.py` 或测试改动发生，完整测试必须重跑。候选源码门禁通过后才将候选构建树同步至 v0.6.24，生成并核对归档；只有 focused、GUI、Analysis、最终版本同步后的完整 pytest 零失败、compileall、版本一致性及归档完整性全部通过，才提交并宣布正式 v0.6.24。候选构建或验收失败时不提交为正式版本，并如实报告未完成门禁。

版本就绪后在 `docs/updates/` 保存 V13 预修复审计、正式报告、`RELEASE_NOTES_v0.6.24.md` 和 `v0.6.24.md`；更新根目录 README/安装说明、当前版本索引及发行包清单，创建 GUI 实机验证清单。生成 `AutoGMX-Source-v0.6.24.zip`、`AutoGMX-Linux-v0.6.24.tar.gz` 及 SHA-256，重新打开检查 manifest、路径安全、版本、文件数、Linux 可执行位和排除项；环境允许时在干净解压树跑测试。`GUI_BACKEND_SOURCE_GATE`、`GUI_RUNTIME_GATE` 与 `SCIENTIFIC_RUNTIME_VALIDATION_GATE` 分开记载，真实 GROMACS 没跑则始终为 `USER_VALIDATION_REQUIRED / NOT RUN`，不使用 `AUTOGMX_V0624_FULLY_RUNTIME_VALIDATED`。

## 与其他方案的取舍

本设计保留 single 自动目录与 batch 显式目录、既有 frozen job 和比较 worker，只补齐契约缺口。统一强制/统一自动生成 output 会改变已工作的模式契约；重写整套请求系统或科学分析算法会扩大回归面，都不属于 V13 目标。手动比较作为单独标记的 enhancement，只有复用现有 request/worker/兼容性门并能通过测试时才交付。
