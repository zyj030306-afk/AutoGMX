# 显式分子状态 → ACPYPE 调用修复

## 本轮已完成

- SelectedMolecularState 增加 multiplicity（默认 1），指纹包含多重度。
- build_acpype_command 默认读取所选状态的多重度；不一致的外部覆盖以 MULTIPLICITY_STATE_MISMATCH 拒绝。
- 多重度先做整数/奇偶校验，再经现有 classify_route 的开壳层政策拦截；奇偶兼容不等于路线批准。
- generate_gaff2_topology_from_smiles 原先丢弃构建后的命令。本轮让显式状态构建器结果成为实际传入重试执行器的命令，包括 -i/-n/-m。
- WSL helper 接收同一 selected_state；所选状态覆盖旧 q，并进入 MOL2 parity gate 和实际 WSL ACPYPE 命令。
- 保留未传状态的 legacy 调用，以免在 resolver 尚未接入时擅自推断分子离子/溶剂状态。

## 验证

新增测试先运行：4 failed, 1 passed。失败分别暴露缺少状态多重度、覆盖可改变状态、native/WSL 命令丢失 -m。

修改后首轮：30 passed。相关回归最终：56 passed in 6.48s。

```powershell
python -m pytest tests/test_ligand_topology.py tests/test_ligand_mol2_guard.py tests/test_smiles_ligand_v055.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_acpype_state_binding.py tests/test_chemical_state.py tests/test_ligand_electronic_parity.py tests/test_solvent_autoparam_v055.py -q -p no:cacheprovider --basetemp .pytest-state-handoff-regression
python -m compileall -q workflow/chemical_state.py workflow/acpype_command.py workflow/ligand.py
```

compileall 退出码 0。native/WSL 新测试捕获生产函数送往执行器的命令，转换器、MOL2 gate 和外部执行被模拟：不是 RDKit/Open Babel/ACPYPE 的真实化学集成验收。

## 仍未完成

整体状态仍为 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，不能发布为 V3 完成版。

- AUTO resolver、manual/legacy canonical 收敛尚未完成；prepare_ligand/structure 等路径仍有旧 q 路径。
- 状态模型仍未具有完整 H/图/质子位置/立体化学身份验证；现有 fingerprint 不是最终化学规范化指纹。
- 归一化后的 MOL2 仍只有原有安全门，未与所选状态进行完整结构身份对比。
- classify_route 此处只接通开壳层分支，metal/covalent/modified-residue 的生产识别链尚未接通。
- 参数化 provenance、cache-before-resolution 次序、系统电荷/离子/恢复/报告的 state fingerprint 闭环尚未完成。
- 没有运行真实 ACPYPE、Windows 打包验证，也没有重建 ZIP；已有 ZIP 不包含本轮更改。

采用 ponytail 方式复用现有 SelectedMolecularState、command builder 和 route policy，未另建平行状态系统。
