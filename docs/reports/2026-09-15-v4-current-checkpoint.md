# V4 当前开发检查点（未完成）

已加入 RDKit 候选解析器，扩展现有 SelectedMolecularState；build_topology 的 ACPYPE 分支在缓存查询前调用解析器。Open Babel 与 RDKit 本机可用，真实 ACPYPE/AmberTools 和完整 MD 验收尚未完成。

最新定向回归：56 passed in 8.89s（pH 连续性、RDKit、Open Babel 往返、模拟 ACPYPE 输出的构建链及诊断）。compileall 对本轮主要源码通过。全套测试此前已出现多个失败，等待被中断，无完整通过结果。不得将定向通过表述为完整 V4 验收。

后续增量：手动/旧项目电荷迁移校验、GUI AUTO 保存不固化手动、状态连续性审计（resolved==ITP==topology）均已完成；相关回归累计 249 passed in 37.90s。

重要修正：上述“249 passed”及更早回归是在含 D 盘污染字节码的环境下得到的，不可作为最终结论。已清理 311 个指向 D 盘的 .pyc，并在干净缓存下复验：V4 相关 255 passed，md_restart 全系列 175 passed / 8 skipped。详见 docs/reports/2026-09-15-pycache-contamination-and-revalidation.md。

本次复查额外修复：pH=0 不再被 truthiness fallback 覆盖；prepare_ligand 使用 selected_state.target_ph 生成 MOL2，而不是重新读取不同的环境 pH。新增六项测试验证优先级与 WSL 参数转发。

仍需修复/验证的关键问题：

- 当前候选由结构直接转 canonical SMILES，随后又独立生成 MOL2；尚未满足“规范化 MOL2 是唯一候选来源”的完整图身份闭环。
- legacy 只有 net_charge 的项目尚可能变为 AUTO；手动模式缺少请求电荷的处理需收紧。
- GUI AUTO 仍调用会设置手动复选框的确认函数；requested/resolved persistence 尚未验收。
- 指纹包含输入原子顺序，芳香键被四舍五入，同位素未完整传播；不是最终 canonical identity。
- 同电荷不同质子位点、金属适用域、外部提供状态的 cache-before-policy 需要进一步防护。
- 某些共享 helper 仍允许无状态手写 ACPYPE 命令。
- checkpoint/resume、完整 state provenance/report、installer/frozen RDKit 尚未完成。
- 全测试旧路径 traceback 可能来自复制的 pyc 的 co_filename；单凭路径不能断言实际导入了另一源码树。
- Open Babel 曾警告 Cannot open UFF.prm，生成坐标存在全零情况；往返通过不能证明 3D 质量或参数化可用。

整体：LIGAND_CHEMICAL_STATE_CHAIN_BROKEN。
Windows frozen：WINDOWS_PACKAGED_RDKIT_NOT_VERIFIED。
未重新生成发行压缩包。
