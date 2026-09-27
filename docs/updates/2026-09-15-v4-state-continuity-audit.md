# V4 状态连续性审计

在 build_topology 生成 topology_components.json 和返回值中加入 state_continuity，逐配体证明 resolved charge == ITP charge == topology charge，并核对状态指纹一致。任何 FAIL 立即以 STATE_CONTINUITY_FAIL 阻断，满足 V4 第 36/64/65 节。

新增 _build_state_continuity_audit 与 4 项单测（含指纹漂移、拓扑电荷漂移、导入 ITP 无状态为 NOT_APPLICABLE）。链式测试补充断言最终审计 status PASS、resolved/itp/topology 均为 -1、指纹一致。

相关回归（含 heme、缓冲、溶剂、分子离子、GUI、诊断、RDKit、Open Babel 往返）249 passed in 37.90s；compileall 通过。采用 ponytail 复用既有 component_charges 与指纹，不另建电荷计算。

剩余：项目重载的 requested/resolved 显示与解析状态持久化、resume 显式校验、真实 ACPYPE/冻结包验证。整体仍 LIGAND_CHEMICAL_STATE_CHAIN_BROKEN，未重新打包。
