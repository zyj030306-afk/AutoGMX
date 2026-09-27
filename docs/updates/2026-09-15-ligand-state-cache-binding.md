# 已解析状态绑定参数缓存与参数化审计

## 实际发现的断点

workflow/topology.py 的 _ligand_parameter_cache_key 只对配体坐标、参数文件、ligand_config、力场、pH、执行与 WSL 设置取指纹，不含已解析化学状态。ligand_config 里的 net_charge 只能反映旧手动字段，无法区分“电荷相同但状态身份不同”（例如不同质子位点、不同电子态标注）。

build_topology 也没有接收已解析状态的入口，因此即使 resolver 产生新状态，缓存查找与 prepare_ligand 都看不到它；参数化审计记录里也没有状态指纹。后果与 V3 情况 C 相同：状态变化后仍可能命中旧拓扑缓存。

## 修改

- _ligand_parameter_cache_key 增加可选 selected_state 参数，并在指纹中加入 chemical_state = state.fingerprint()；缓存键 schema_version 由 2 升为 3，使旧键一次性失效。未提供状态时保持旧调用形状（指纹含 chemical_state: null）。
- build_topology 增加可选 resolved_states: Mapping[component_id, SelectedMolecularState]。
  - 每个配体取 ligand_state = resolved_states.get(original.id)。
  - 状态存在时以 state.net_formal_charge 作为 expected_charge，覆盖 ligand_config 的 net_charge；否则沿用旧字段。
  - 状态指纹进入缓存键与参数化审计（PASS 与 FAIL 两条记录都写入 chemical_state）。
  - selected_state 转发给 prepare_ligand。
- 复用现有 fingerprint、SelectedMolecularState.fingerprint 与缓存结构，未新建平行状态或缓存系统（ponytail）。

## 测试证据

新增 tests/test_ligand_state_cache_binding.py 共 5 项：

```text
1. 状态指纹变化会改变缓存键；同一状态稳定；无状态时与显式 None 同键。
2. ligand_config 电荷变化同样会改变缓存键。
3. build_topology 会把状态对象原样转发给 prepare_ligand，并写入审计指纹。
4. 无状态时转发 None，审计 chemical_state 为 null，保持旧行为。
5. 端到端失效验证（同一电荷、不同状态身份）：
   首次 reused=False
   同状态再次 reused=True
   仅状态身份变化 reused=False
```

第 5 项是关键证明：两个状态的净电荷完全相同，差异只在状态指纹，因此缓存重新生成只可能由状态指纹引起。

```powershell
python -m pytest tests/test_ligand_state_cache_binding.py -q -p no:cacheprovider --basetemp .pytest-state-cache3
# 5 passed

python -m pytest tests/test_ligand_state_cache_binding.py tests/test_acpype_state_binding.py tests/test_chemical_state.py tests/test_ligand_electronic_parity.py tests/test_ligand_cache_integrity.py tests/test_ligand_topology.py tests/test_topology_nonpolymer_v051.py tests/test_ligand_only_topology_v056.py tests/test_solvent_autoparam_v055.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_smiles_ligand_v055.py tests/test_ligand_mol2_guard.py tests/test_runtime_foundation_repair.py tests/test_ligand_identity_auto.py tests/test_primary_ligand_selection.py tests/test_ligand_folder_import_v0569.py tests/test_buffer_autoparam_v0569.py tests/test_explicit_buffers_v0568.py tests/test_phosphate_buffer_v0566.py tests/test_heme_workflow_v0565.py tests/test_validation_cache.py -q -p no:cacheprovider --basetemp .pytest-state-cache-reg
# 167 passed in 21.05s

python -m compileall -q workflow/topology.py workflow/ligand.py tests/test_ligand_state_cache_binding.py
# 退出码 0
```

## 边界

- 状态指纹目前只覆盖 state_id、原子（原子序数/形式电荷/同位素/氢计数）、键表与多重度；它不是完整分子图规范化指纹，不能区分连接性相同而质子位点不同的结构。
- resolved_states 是调用方传入的接口；当前 pipeline 尚未调用 resolver，因此生产路径默认仍传 None，AUTO 请求仍未真正被消费。
- 系统总电荷、离子中和计数、checkpoint/resume 与报告的指纹绑定仍未完成。
- 未运行真实 ACPYPE / Open Babel，未操作用户 MD 进程，未重新打包。

整体状态仍为 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，不宣称 V3 完成。
