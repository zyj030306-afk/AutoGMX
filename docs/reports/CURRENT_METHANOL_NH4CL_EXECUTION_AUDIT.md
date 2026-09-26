# CURRENT_METHANOL_NH4CL_EXECUTION_AUDIT

审计时间（UTC）：2026-09-16
源码基线：`.autogmx-v0611-source-133104`（无 Git 仓库；以当前文件内容为准）
本文件回答 V5 规范第 1、2 节的 9 个问题，只描述当前源码真实行为。

## 1. schema 是否已能同时表示 Methanol + NH4Cl？

是。`workflow/solution_schema.py` 的 `SolutionRecipe` 使用：

- `SolventRecipe.cosolvents: tuple[CosolventRequest, ...]` 容纳 Methanol；
- `SolutionRecipe.salts: tuple[SaltRequest, ...]` 容纳 NH4Cl；
- `IonRecipe.direct / preferred_*_counterion` 表达 neutralization。

`normalize_solution_recipe` 已能从 canonical schema 同时解析 cosolvent 与 salt，且测试
`test_schema_can_express_methanol_and_nh4cl_together` 已通过。

## 2. planner 是否已经能计算它？

是。`workflow/solution_planner.py::plan_solution_recipe` 输出 `SolutionPlan.components`
（tuple of `ComponentPlan`），其中包含：

- `methanol`（category=cosolvent，按 %v/v 组成 basis）；
- `NH4Cl`（parent salt，按 mM → formula units）；
- `NH4+` 与 `Cl-`（category=ion，来自 salt stoichiometry）；
- neutralization ions（category=neutralization，取决于 `existing_net_charge_e`）。

测试 `test_planner_expands_nh4cl_stoichiometry`、`test_negative_solute_adds_solution_native_nh4`、
`test_positive_solute_adds_extra_chloride_only` 已覆盖 bulk/neutralization 记账。

## 3. execution 在什么位置停止？

在 `workflow/system_builder.py::build_system` 的最开始。它仍调用
`solution_definition(config)` 与 `salt_definition(config)`，这两个函数在
`has_multicomponent_solution_schema(config) is True` 时直接
`raise ConfigurationError("...cannot be truncated to the legacy single-component builder...")`。
因此 multi-component recipe 无法进入真实 GROMACS builder。

## 4. solution_topology 是否仍然只有一个 mapping？

是。`workflow/topology.py` 中：

```python
solution_topology: dict[str, Any] | None = None
if organic_solvent is not None:
    solution_topology = {...}   # organic-solvent
elif molecular_ion is not None:
    solution_topology = {...}   # molecular-ion
```

二选一，最多一个。`system_builder.py::_load_solution_topology` 也只返回一个 dict。

## 5. topology 是否仍然是 organic-solvent elif molecular-ion？

是。见第 4 点；`workflow/topology.py` 第 943-963 行正是 `if organic_solvent ... elif molecular_ion`。

## 6. 哪些代码假设最多一个额外 molecular topology？

- `workflow/topology.py`：`solution_topology` 单 dict；`forcefield_info` 里 `solution_molecule` 单值。
- `workflow/system_builder.py`：`_load_solution_topology` 单返回；
  `build_system` 的 `if solution_topology ... elif is_reviewed_molecular_ion` 互斥分支；
  `_finalize_system_result(solution_topology)` 单参数；genion 的 `molecular_counterion` 单值。
- `workflow/pipeline.py`：`metadata.get("solution_topology")`（第 365 行）单读取。
- `workflow/md_restart.py`：`solution = solution_definition(config)` 及单 solution 分支。
- `workflow/reporting.py`：`solution = solution_definition(config)`。

## 7. 为什么当前 combined recipe 不能进入真实 builder？

`build_system` 的入口 `solution_definition(config)` / `salt_definition(config)` 在
multi-component schema 下 raise，且没有从 `SolutionRecipe` 编译 execution plan 的路径。
`prepare_organic_solvent` 与 `prepare_molecular_ion` 也分别从 legacy `solution_definition` 读取，
无法同时产出 Methanol 与 NH4+ 两组 ITP/GRO。

## 8. 当前哪个 test 仍然期望 combined recipe 抛 ConfigurationError？

`tests/test_methanol_nh4cl_combined_v5.py::test_legacy_executor_still_refuses_the_combined_recipe`，
它文档化了当前 execution blocker。另外 `test_new_schema_is_not_silently_confused_with_legacy` 期望
legacy+new 混合字段被拒绝（这是正确的，应保留）。

## 9. 哪些 checkpoint/cache identity 会受多组分 solution 影响？

- `build_system` 的 `ion_config_signature`（约第 1300 行）只 hash 单 `bulk_salt` + 单 `solution`；
- `workflow/topology.py` 的 `_ligand_parameter_cache_key` 已含 ligand chemical state，但
  solution 组件走 `prepare_solution_package`，其缓存身份需核对；
- `md_restart.py` 的 solvate/ion checkpoint 输入列表以单 solution 分支决定；
- `ion_config_signature_path`（`05_ions/ion_config_signature.json`）仅含 bulk_salt + solution 摘要。

## 结论

```text
METHANOL_NH4CL_EXECUTION_INCOMPLETE
```

未完成项：

1. `topology.py` 的 `solution_topology`（单）→ `solution_topologies`（collection）。
2. `build_system` 从 `SolutionRecipe` 编译通用 execution plan，而不是 legacy 单 solution 分支。
3. Methanol 与 NH4+ 两组 ITP/GRO 都能由 `prepare_solution_package` 产出并进入 topology。
4. 电荷台账在 NH4+ pre-solvation insertion 之前完成（neutralization NH4+ 不能等到 genion）。
5. Methanol count 用 solvent-capacity（water reference）basis，NH4Cl 用 cell-volume basis。
6. genion 前 `replaceable_water >= N_required`，否则 BLOCK 且不运行 genion。
7. 验证 Methanol/NH4+ 在 genion 前后不变；GRO/TOP 计数一致。
8. checkpoint/cache identity 绑定多组分 solution composition。

真实 GROMACS 本机未安装，最终只能报告 `REAL_GROMACS_METHANOL_NH4CL_NOT_RUN`。
