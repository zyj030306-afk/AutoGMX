# SelectedMolecularState 输入边界修复

## 实际发现

当前配置还没有统一的 AUTO 请求字段或生产 resolver 调用，不能只加模式判断就宣称解决 cache-before-resolution。本轮改为修复它依赖的现有状态验证器：小数形式电荷、布尔/浮点原子序数、不合法原子对象、损坏的键索引此前可能进入命令构建，或者产生 AttributeError 等非预期异常。

## 修改

- workflow/chemical_state.py：验证状态类型、非空标识、原子字段整数类型及范围、同位素质量数下限、键端点/重复/自连接、多重度和非负电子数。
- 当前电子数实现只计显式原子。非零 hydrogen_count 尚无隐式/总氢数量约定，因此以 EXPLICIT_HYDROGEN_STATE_REQUIRED 阻止静默忽略它，而不擅自猜测氢数。
- workflow/acpype_command.py：结构校验失败立即退出，再读取状态字段和计算奇偶性。
- tests/test_chemical_state.py：新增 22 个参数化检查。修改前 16 failed / 9 passed，包含已有测试及此前已能拒绝的多重度情况。

## 验收范围与限制

相关回归最终 84 passed in 7.47s；compileall 退出码 0。命令：

```powershell
python -m pytest tests/test_chemical_state.py tests/test_acpype_state_binding.py tests/test_ligand_electronic_parity.py tests/test_solvent_autoparam_v055.py tests/test_ligand_cache_integrity.py tests/test_ligand_topology.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_smiles_ligand_v055.py -q -p no:cacheprovider --basetemp .pytest-state-validation-green
python -m compileall -q workflow/chemical_state.py workflow/acpype_command.py tests/test_chemical_state.py
```

此处是表示层校验，不是 RDKit sanitization、形式电荷预测、价态/质子化合理性判断，也不证明氢已完整。未建立新平行状态类，沿用 ponytail 的最小共用入口修复。

AUTO/manual 收敛、resolver-before-cache、结构身份绑定、下游传播仍未完成。整体仍为 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN。

未操作用户 MD 进程，未运行真实 ACPYPE，未重新打包。
