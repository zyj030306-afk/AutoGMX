# ACPYPE ITP 与已解析状态的一致性闭环

## 实际发现的断点

V3 规格第 114/115 节要求输出 state continuity 审计，并在

```text
Resolved = -1
ACPYPE   = -1
ITP      = -1
Topology metadata = 0
```

这类不一致时判定 STATE CONTINUITY: FAIL 并阻止下游。

核对发现：generate_gaff2_topology_from_smiles 与 generate_gaff2_topology_from_structure 收集 ACPYPE 输出后直接返回，没有把 ITP 总电荷与已解析状态比较。prepare_ligand 虽然把 expected_charge 传给 validate_ligand_files，但错误类型不带明确的状态连续性代码。因此 ACPYPE 产出与解析状态不同的电荷时，溶剂、分子离子、缓冲与结构路线都不会报告状态链断裂。

## 修改

- workflow/ligand.py 新增 _verify_itp_state_continuity(itp, gro, selected_state)。
  - selected_state 为 None 时直接返回，保持旧调用方行为。
  - 提供状态时调用 validate_ligand_files(itp, gro, state.net_formal_charge)，并将校验失败重写为 ConfigurationError("STATE_CONTINUITY_FAIL: ...")。
  - 再以 0.05 容差确认总电荷与状态形式电荷一致。
- 三条 GAFF2 执行路径都在收集输出后调用该校验：SMILES 路线、结构路线、prepare_ligand。
- 复用既有 validate_ligand_files 与容差，未新建独立电荷统计逻辑（ponytail）。

## 测试证据

tests/test_acpype_state_binding.py 新增 3 项：状态电荷与 ITP 一致时通过、ITP 电荷漂移时 STATE_CONTINUITY_FAIL、无状态时为 no-op。原有的 SMILES 命令测试改为产出真实可解析的 ITP/GRO，使连续性校验真正执行。

修改过程中该校验立即暴露了测试桩自身的不一致（桩返回 ITP 电荷 10.000 而状态为 +1），说明检查确实生效，而非空跑。

```powershell
python -m pytest tests/test_acpype_state_binding.py -q -p no:cacheprovider --basetemp .pytest-continuity2
# 17 passed

python -m pytest tests/test_acpype_state_binding.py tests/test_chemical_state.py tests/test_ligand_electronic_parity.py tests/test_ligand_cache_integrity.py tests/test_ligand_topology.py tests/test_topology_nonpolymer_v051.py tests/test_ligand_only_topology_v056.py tests/test_solvent_autoparam_v055.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_smiles_ligand_v055.py tests/test_ligand_mol2_guard.py tests/test_runtime_foundation_repair.py tests/test_ligand_identity_auto.py tests/test_primary_ligand_selection.py tests/test_ligand_folder_import_v0569.py tests/test_buffer_autoparam_v0569.py tests/test_buffer_presets_v0567.py tests/test_explicit_buffers_v0568.py tests/test_phosphate_buffer_v0566.py -q -p no:cacheprovider --basetemp .pytest-continuity-reg2
# 160 passed in 18.00s

python -m compileall -q workflow/ligand.py tests/test_acpype_state_binding.py
# 退出码 0
```

## 边界

- 该校验只核对形式净电荷，不核对多重度对应的自旋态、质子位置或分子图；元素数量相同而质子位点不同仍可能通过。
- 只有显式传入 selected_state 的调用会执行连续性校验；当前生产链仍无 resolver 提供状态，因此默认执行路径尚未触发它。
- 系统总电荷、离子中和计数、checkpoint/resume 与报告中的状态指纹仍未与已解析状态绑定。
- 未运行真实 ACPYPE / Open Babel，未操作用户 MD 进程，未重新打包。

整体状态仍为 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，不宣称 V3 完成。
