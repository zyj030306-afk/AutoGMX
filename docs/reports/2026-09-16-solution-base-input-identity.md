# 多组分起始拓扑输入身份校验

复现：相同 config 下替换 molecular_ion.itp、molecular_ion.gro 或 topology_components.json 电荷台账，原多组分路径继续重建，未识别旧基准与新输入不一致。

修复：topology_before_solvation 的输入指纹纳入 complex.gro、完整拓扑元数据、全部 solution 组件 ITP/GRO/可选 PRM，以及起始拓扑可发现的本地 include 依赖。沿用 CheckpointStore，不新建平行缓存系统（ponytail）。不把可被 solvate/genion 修改的 topol.top 当作自身快照输入。

三个新反例修复前失败，修复后相关回归 65 passed in 8.56s。再补“未变输入可重试且不覆盖基准”正例，builder 测试文件 13 passed in 3.95s。compileall 退出码 0。测试使用模拟 GROMACS，不是真实力场验收。

这是保守拦截，不是自动重建事务。所有旧多组分基准若缺少新的输入指纹将拒绝沿用，需要在新的系统构建目录重建。未修改 legacy builder。配置整体哈希检查仍较保守；尚未细化只失效受影响阶段。外部力场安装文件版本、完整执行计划/台账指纹及 GUI/CLI 的全部入口接入仍未完成。

METHANOL_NH4CL_EXECUTION_INCOMPLETE
REAL_GROMACS_METHANOL_NH4CL_NOT_RUN

未重新打包。
