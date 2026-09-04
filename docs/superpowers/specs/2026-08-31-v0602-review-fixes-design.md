# AutoGMX v0.6.02 复核问题修复设计

## 背景

v0.6.02 多聚体功能复核确认了两处实现偏差：独立分析生成的 `Complex` 仍等于全部 `Solute`，没有保持“受体＋主配体”的传统语义；同时 `Ligand_*` 的宽泛筛选把 `Ligand_Component_N` 再次纳入传统逐配体分析，造成重复计算。最终发布还缺少一次真实 GROMACS 多聚体四步轨迹验收。

本设计是已批准的 `2026-08-30-multimer-md-analysis-design.md` 的修复补充，不改变原有多聚体定义。

## 目标

1. 独立分析明确记录每套组合的主配体，并允许用户在分析页逐组合选择。
2. `Complex` 始终为全部受体原子与主配体原子的稳定去重并集。
3. `Multimer_Aggregate` 继续包含全部蛋白链和全部已选配体，排除溶剂和离子。
4. 传统按残基名的配体分析与多聚体按组件分析互不重复。
5. 主配体选择改变时旧缓存失效。
6. 修复后重新执行自动测试、发布包一致性校验和真实 GROMACS 四步验收。

## 非目标

- 不改变 MD 力场、积分、约束或生产模拟参数。
- 不增加链间约束、虚拟键或防解离势。
- 不修改用户原始 TPR、XTC、EDR、PDB、GRO 或 NDX。
- 不把溶剂或离子加入 `Multimer_Aggregate`。

## 主配体数据模型与界面

`AnalysisInputs` 新增 `primary_ligand_resname: str | None`。配体残基名按坐标中的稳定检测顺序保存；未显式选择时，第一种检测到的配体作为默认主配体。没有检测到配体时该字段为 `None`。

独立分析页在组合列表下方提供“主配体（用于 Complex）”下拉框。每套组合单独保存选择，切换组合后恢复；无配体时禁用并显示“未检测到配体”。批量计划冻结每套组合的选择，运行过程中不得读取后来变化的控件状态。

CLI 新增 `--primary-ligand-resname`。指定值必须属于当前检测或显式加入的配体残基名，否则在创建索引前报错。`run_from_paths` 提供同名可选参数。

## 索引语义

通用 `write_analysis_index` 增加可选的 `complex_ligand_residue_names` 参数：

- 参数为 `None` 时保留旧调用方行为；
- 参数为空序列时，`Complex` 仅包含受体；
- 参数包含主配体时，`Complex` 为受体加该主配体；
- `extra_atom_groups` 仍可按现有优先级覆盖规范组。

独立分析始终显式传入空序列或单元素主配体序列，因此不再把全部 `Solute` 当作 `Complex`。`Multimer_Aggregate` 仍从 TPR 组件合同构造并逐原子验证。

## 配体分析分流

新增一个共享的传统配体组筛选函数：选择有效的 `Ligand_<resname>` 组，但明确排除 `Ligand_Component_<N>`。`run_standard_analyses` 与项目分析计划使用同一函数。

- 传统配体 RMSD、RMSF、氢键、距离、接触和 SASA 使用 `Ligand_<resname>`；
- 多聚体 `by_ligand` RMSD/RMSF 只使用 `Ligand_Component_<N>`；
- `Ligand` 聚合组仅在没有任何传统逐配体组时作为回退。

多聚体命令预估从 TPR 合同取得蛋白链数和配体组件数，为 RMSD/RMSF 加上逐链、逐组件及整体多聚体命令，保证进度总数不因新分流而系统性偏低。

## 缓存、报告与错误处理

分析缓存模式版本递增，并把规范化后的 `primary_ligand_resname` 写入签名载荷。分析输入摘要、批量详情和分析计划随 `AnalysisInputs.as_dict()` 记录该字段。

主配体不属于已选配体、主配体在坐标中没有原子，或无法构建受体时，独立分析在运行 GROMACS 前给出明确错误，不静默回退到全部溶质。

## 验证标准

1. 两种配体的独立索引中，`Complex` 等于受体＋所选主配体，且小于 `Multimer_Aggregate`。
2. 更换主配体会改变 `Complex` 成员和缓存签名。
3. `Ligand_Component_N` 不再进入传统逐配体分析，只在 `by_ligand` 输出中出现一次。
4. 项目与独立分析计划不再列出重复组件组。
5. GUI 每套组合独立保存和恢复主配体选择。
6. 聚焦测试与完整回归通过。
7. 发布 ZIP 与源码清单逐文件一致，并生成新的 SHA256。
8. 在真实 GROMACS 上对二聚体执行 `whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit`，每一步输出 `System`，原始输入指纹保持不变。
