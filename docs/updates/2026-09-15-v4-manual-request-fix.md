# V4 手动请求与旧配置迁移修复

旧项目只有 net_charge 时，原实现会默认 AUTO，丢失既有手动意图。本轮在 _ligand_state_mode 中优先保留显式模式；无模式而有 net_charge_override 或 net_charge 时采用 legacy_manual。显式 AUTO 不被旧电荷字段改写。override 优先于 net_charge，且零电荷有效。

复用 ligand.py 的 validate_ligand_state_request，在拓扑解析入口与直接候选解析入口统一拒绝手动模式缺少电荷、布尔、小数、字符串或容器类型；不再通过 int() 截断或强制转换。校验发生于 Open Babel 调用前。手动电荷依然必须与候选图一致，不会修改图电荷来消除错误。

新增 17 项检查。相关测试合计 50 passed in 7.81s，compileall 退出码 0。测试集合：test_ligand_manual_request_v4、test_ligand_state_chain_v4、test_ligand_state_ph_continuity_v4、test_ligand_state_cache_binding、test_acpype_state_binding。

采用 ponytail 复用共用入口。本轮未完成 GUI 请求模式恢复、多重度请求迁移、唯一 MOL2 候选来源、完整 checkpoint/resume 或真实 ACPYPE/冻结包验证；仍不能宣称 V4 完成。未重新打包。
