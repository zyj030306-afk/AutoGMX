# Methanol + NH4Cl 执行链实现进度

规范 V5 目标：用户配置 Water + Methanol + NH4Cl，经 SolutionRecipe → Chemical
Solution Plan → Execution Plan → 真实 GROMACS builder → 最终 GRO+TOP → grompp PASS。

## 已完成

### 审计（P0）

`docs/reports/CURRENT_METHANOL_NH4CL_EXECUTION_AUDIT.md` 回答规范 9 个问题。结论：
schema 与 planner 已支持多组分，但 `build_system` 走 legacy 单 `solution_definition`，
多组分 schema 下直接抛错，是 execution 断点。

### 执行编译层

新增 `workflow/solution_execution.py`：

- `MolecularComponentSpec` / `MolecularComponentBinding` / `MonatomicComponentBinding`；
- `molecular_component_specs(config)`：从 `SolutionRecipe` 编译参数化描述（不含 count，
  供 topology 阶段产 ITP/GRO）；
- `compile_solution_execution(config, box_volume, temp, charge, accessible_water)`：
  编译含 count 的执行绑定 + bulk/neutralization ledger。
- 化学角色 → 执行绑定：base solvent→solvate，molecular cosolvent→insert-molecules，
  polyatomic ion（NH4+）→insert-molecules，monatomic ion（Cl-）→genion。
- Methanol 用 solvent-capacity（water-reference probe）basis，NH4Cl 用 cell-volume
  basis；neutralization 的 NH4+ 在 pre-solvation insertion 前并入分子插入数，Cl- 并入 genion。

### 参数化层支持显式 solution

`cosolvent.py` / `molecular_ions.py` 的 `prepare_*` 与 `_prepare_*_attempt` 增加可选
`solution` 参数，允许编译层逐个产出组件而不触发 legacy `solution_definition`。

### topology collection

`topology.py`：`solution_topology`（单）升级为 `solution_topologies`（0..N collection），
保留 `solution_topology` 作为 `solution_topologies[0]` 的兼容视图。`_prepare_solution_components`
统一 legacy 与 multi-component 两条参数化路径。

### system builder 接入

`system_builder.py`：

- `_load_solution_topologies`：读 collection（兼容 legacy 单字段）；
- `_build_multi_component_solution`：依次 insert-molecules 所有 molecular 组件 →
  单次 solvate water → 校验分子数不变 → 写 composition ledger；
- `_build_multi_component_system`：box → molecular insert → water fill → grompp →
  genion monatomic → `_validate_existing_ion_stage` 校验 protected 组件与 GRO/TOP 一致；
- genion 前显式检查 `replaceable_water >= required_monatomic`，否则 BLOCK 且不运行 genion；
- `build_system` 在多组分 schema 下 delegate 到 `_build_multi_component_system`。

### 测试

- `test_solution_execution_compile_v5.py`（6 项）：编译绑定、negative/positive charge
  ledger、polyatomic neutralizer 不等待 genion、legacy 拒绝、blocked plan。
- `test_solution_multi_component_builder_v5.py`（2 项）：mock GROMACS 完整走
  insert × 2 + solvate + genion；water 不足时 BLOCK。
- 相关回归合计 174 passed；compileall 通过。

## 未完成 / 已知限制

1. **真实 GROMACS 未安装**：本机无 `gmx`，只能 mock 验证命令编排，最终状态
   `REAL_GROMACS_METHANOL_NH4CL_NOT_RUN`，不能算 PASS。
2. `ion_config_signature` 仍按 legacy bulk_salt+单 solution 摘要；多组分 composition
   identity 的 checkpoint 失效需补充绑定（Methanol %、NH4Cl 浓度、salt identity、
   neutralization、topology identity、execution-plan version）。
3. `_finalize_system_result` 在多组分下暂用空 placeholder 跳过单 solution
   organic-solvent / molecular-ion summary 分支；collection 的 index group 与
   summary 展示待补。
4. complete-system MCPB 路线与多组分 solution 的 `unmerged_additions` 安全 gate
   尚未核对。
5. 只支持一个 cosolvent + 一个 molecular-ion（stem 固定 cosolvent / molecular_ion）；
   多 cosolvent 或多 polyatomic ion 的文件名会冲突，需 stem 命名去重。

## 最终状态

```text
METHANOL_NH4CL_EXECUTION_INCOMPLETE
```

核心执行链已连通并通过 mock 端到端验证，但真实 GROMACS 与 checkpoint identity
仍缺失，不能宣称 `METHANOL_NH4CL_EXECUTION_READY`。
