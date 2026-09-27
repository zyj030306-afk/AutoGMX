# 结构路线与 prepare_ligand 的统一状态接入

## 实际发现的断点

SMILES 路线（generate_gaff2_topology_from_smiles）在此前已接受 selected_state，但另外两条 GAFF2 执行入口仍未接入：

- generate_gaff2_topology_from_structure（结构文件 / RCSB 路线）
- prepare_ligand（非聚合物拓扑构建的正式配体入口，被 workflow/topology.py 调用）

两者只读取旧的 net_charge 整数，且调用 _validate_mol2_electronic_parity 时不传状态，因此即使上游解析出新的化学状态，ACPYPE 仍可能使用旧电荷（规格 V3 情况 A）。原生和 WSL 分支都存在该问题。

## 修改

- workflow/ligand.py：模块级导入 build_acpype_command，去掉 _run_acpype_via_wsl 中的局部重复导入。
- generate_gaff2_topology_from_structure 增加可选 selected_state；提供时以状态的形式电荷为准，覆盖传入的旧 net_charge；原生与 WSL 两条路径都通过 build_acpype_command 生成含 -n/-m 的命令，并将状态传入组成校验。
- prepare_ligand 增加可选 selected_state，并做同样的覆盖与命令构建；WSL 调用转发状态。
- 未提供状态时行为不变：仍只使用旧净电荷（不含 -m），保留既有调用方的兼容性。
- 复用已有 build_acpype_command 与 _validate_mol2_electronic_parity，未新建平行校验或状态系统（ponytail）。

## 测试证据

新增 6 项测试：结构路线原生/WSL 状态覆盖旧电荷、结构路线组成不符时在 ACPYPE 前拦截、prepare_ligand 原生/WSL 状态覆盖旧电荷、以及无状态时保留旧行为（只含 -n，不含 -m）。

```powershell
python -m pytest tests/test_acpype_state_binding.py -q -p no:cacheprovider --basetemp .pytest-struct-handoff
# 14 passed

python -m pytest tests/test_acpype_state_binding.py tests/test_chemical_state.py tests/test_ligand_electronic_parity.py tests/test_ligand_cache_integrity.py tests/test_ligand_topology.py tests/test_topology_nonpolymer_v051.py tests/test_ligand_only_topology_v056.py tests/test_solvent_autoparam_v055.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_smiles_ligand_v055.py tests/test_ligand_mol2_guard.py tests/test_runtime_foundation_repair.py tests/test_ligand_identity_auto.py tests/test_primary_ligand_selection.py tests/test_ligand_folder_import_v0569.py -q -p no:cacheprovider --basetemp .pytest-struct-handoff-reg2
# 130 passed in 16.72s

python -m compileall -q workflow/ligand.py tests/test_acpype_state_binding.py tests/test_runtime_foundation_repair.py
# 退出码 0
```

既有测试 tests/test_runtime_foundation_repair.py::test_structure_generator_passes_charge_to_parity_guard 的桩函数签名过窄（只接受 path, charge），随接口扩展更新为接受 *args/**kwargs；其“电荷必须传给奇偶校验”的断言保持不变。

## 边界

- 这些是执行器侧的显式状态接口。当前仓库仍没有生产 resolver 生成 SelectedMolecularState，因此原生执行链尚未真正获得解析后的状态，AUTO 请求仍未被消费。
- 组成校验只能比较元素多重集，不能识别元素数量相同但质子位置或连接不同的结构。
- 未运行真实 ACPYPE / Open Babel，未操作用户 MD 进程，未重新打包。

整体状态仍为 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，不宣称 V3 完成。
