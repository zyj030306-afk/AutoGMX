# AutoGMX v0.6.28 — Dataset Binding V17.2.1 Report

日期：2026-09-30（Asia/Singapore）。基线：v0.6.27，
`4c1a97000bef8f03699b0494a8339a8fae5d4704`。本报告对应用户确认后的最小修复，
不改写 [实施前审计](DATASET_BINDING_PROVENANCE_V17_2_1_PRE_REPAIR_AUDIT.md)。
最终全量门禁见 [回归报告](V17_2_1_REGRESSION_REPORT.md)。

## 结论与证据等级

`DATASET_BINDING_BUG_NOT_REPRODUCED`。明确选择 WT 的 M5/WT/MUT 同名夹具中，
真实 GUI panel、discovery 对象、batch-plan builder 和 standalone coordinator
始终指向 WT；GROMACS、环境检测与数值输出使用测试替身。这不是用户原始 GUI
会话或真实 GROMACS 重放，不能解释尚未提供的历史 selection 事件。

没有重写 GUI selection、scheduler、dataset database 或 request framework。
正式源码回归修复的是已复现的执行边界缺口：source mutation、跨 run 派生轨迹
混用、大输入的抽样 checkpoint 身份、发布与完整缓存返回前的来源复核。

## 附件要求的十个问题

| # | 问题 | 答案与证据 |
| ---: | --- | --- |
| 1 | Dataset binding bug 是否复现？ | 未复现。`test_binding_evidence_five_stage_wt` 的五阶段断言全为 WT；三个 dataset ID 不同，trusted loader 返回 SUCCESS。 |
| 2 | identity 在哪一层改变？ | 当前五阶段没有 divergence，不能指定一个未经证实的 GUI 缺陷层。故障注入的 expected WT/actual M5 与 foreign heavy 是边界负例，不是 GUI 自行错绑的证据。 |
| 3 | 历史 run 为什么显示 M5？ | 附件所述 plan、AnalysisInputs、source command 已指向 M5，只能说明这些观测点的执行来源为 M5。缺少同期 GUI selected ID、discovery snapshot 和冻结时刻，无法区分误选、旧 request、较宽选择范围或更早的真正错绑。`REQUEST_ALREADY_BOUND_TO_M5` 不是本轮独立确认的历史结论。 |
| 4 | 是否有 broad re-discovery？ | 已绑定 GUI job → numerical worker → standalone 不再 discovery；冻结请求恢复也不 discovery。convenience/CLI 在执行前于用户给定 scope 内调用既有 conservative resolver，要求唯一组合；不是执行中重新猜 dataset。旧 `discover_inputs()` inventory API 保留，未宣称其择优关联策略可以作为安全执行绑定。 |
| 5 | single execution 是否扩大 selected root？ | 不向父目录、workspace 或 drive root 搜索；WT/09_md 只在所选目录关联。用户明确选择 project 进入发现模式时，多个候选仍要求显式选择，单次 convenience 执行遇到歧义返回 AMBIGUOUS_TOPOLOGY/TRAJECTORY。 |
| 6 | 是否依赖 row index？ | 否。panel 的 `Qt.UserRole` 保存 dataset ID，再查 `_datasets_by_id`；排序当前关闭。row-index reuse 专项修复为 NOT_APPLICABLE，不创建无意义的行号测试。 |
| 7 | 是否存在 stale selection？ | 当前 audit 未复现。refresh 重新安装 ID/check/current 状态，已有异步 catalog 的 dataset ID/generation/topology guards 保留；正式 stale-catalog 回归继续执行。这不等于证明所有真实 GUI 交互时序无问题。 |
| 8 | duplicate basename 是否安全？ | fixture 中 M5/WT/MUT 均为 md.tpr/md.xtc，ID 与五阶段 WT 断言仍区分数据集。分析 checkpoint 将 frozen source roles 的完整 SHA/size、命令、backend、派生角色纳入科学投影；不同源内容不因 basename 相同复用。 |
| 9 | source 何时冻结？ | GUI job/worker 先 deepcopy 来源结构；persistent IO worker 冻结输入记录，实际 numerical worker 再核对。standalone/integrated 在 sampling/probe/坐标导出等来源消费前创建 execution boundary，记录 canonical source、lexical alias 与 stat；preflight 不扫描完整 SHA。实际来源消费时取得初始 exact content identity，后续检查及发布/可信缓存返回必须仍匹配。冻结是请求与内容证据，不是阻止其他进程写文件的 OS 锁。 |
| 10 | downstream lineage 如何保证同一 dataset？ | `AnalysisExecutionBoundary` 使用本 run 严格 root 和显式登记表；runner 输出登记 required parents 的角色/SHA，native 物化需提供 matching parent SHA。preprocessed/heavy/spatial helper 返回后先准入，再让 numerical modules 消费；foreign run、同 root 未登记或变化的轨迹均拒绝。后续 `-f md_fit.xtc/heavy_uniform.xtc` 合法，不强制等于原 source XTC。 |

## 执行证据链与最小改动

```text
panel item.UserRole / checked dataset IDs = WT
→ selected discovery object = WT/09_md
→ detached AnalysisBatchJob.inputs = WT/09_md/md.*
→ analysis_plan.inputs + execution_binding = WT
→ first source trjconv -s WT/md.tpr -f WT/md.xtc
→ admitted whole → nojump → center → geometry/aligned → heavy/spatial
→ source revalidation → trusted publication
```

`AnalysisInputs` 增加 `dataset_id`、`dataset_label`、`binding_paths` 诊断字段；
GUI/frozen decode/plan 保留该绑定，重定位在脱离原请求的执行副本上进行。
路径是 selection/relink/location 证据，不进入 `build_run_id()`。

启动日志列出 Dataset、Source topology、trajectory、coordinates、energy、
user index 与 Output directory，不能只打印“组合 1/1：md”。plan 首次生成时机
仍符合既有 coordinator 流程：无 GRO 的 frame0 导出可能早于首次 plan 写入，
但 admission 已先完成。plan 持续记录各阶段 execution_binding 和派生角色。

## 拒绝与回滚

- `SELECTED_SOURCE_INPUT_MISSING`：预检发现已选来源缺失，不找附近替代文件。
- `DATASET_BINDING_MISMATCH`：expected source 与实际路径不符，在任何数值命令前失败。
- `INPUT_CHANGED_DURING_RUN`：源文件 stamp/content、冻结记录或 command 输入变化，不能发布或留下新可信 command marker。
- `TRAJECTORY_LINEAGE_MISMATCH`：外来/未登记/变化的派生轨迹在 numerical consumer 前失败。
- `ARTIFACT_OUTSIDE_PUBLICATION_ROOT`：generated escape 与 source external policy 分开拒绝。

standalone 的最后 progress 回调也在 publication transaction 内进行来源复核；
失败时回滚 authoritative publication 和 complete-cache manifest。
integrated 已完成缓存身份纳入 source GRO，改变 GRO 不会收养旧 complete result。
安全异常为 RuntimeError 系列，避免被 optional-observable 的 ValueError 降级吞掉。

## 正式回归与限制

`tests/test_analysis_binding_boundary_v17_2_1.py` 覆盖五阶段 WT、明确文件与歧义
scope、缺失/错绑的 early timing、五种 source role 的 standalone/integrated
mutation、foreign heavy、same-root unadmitted trajectory、发布尾部回滚、GRO cache
失效、无可靠 ChangeTime 时内容复核。相关 checkpoint/handoff/schema/comparison
测试详见 [回归报告](V17_2_1_REGRESSION_REPORT.md)。

`test_generated_link_rejected_and_explicit_source_alias_binds_target` 在本机因为
无创建 symlink 权限而跳过；alias policy 的模拟单测不能替代真实链接 IO。
真实 Windows + GROMACS 2025.1、用户 F: 目录、真实不同卷与 5+ GiB workload
仍为 **USER_VALIDATION_REQUIRED**。

数学算法、whole/nojump/center/fit、PBC、SASA、P450 membership、comparison
statistics 与绘图系统均未重写。`10001 → stride 3 → 3334` 回归保持。
