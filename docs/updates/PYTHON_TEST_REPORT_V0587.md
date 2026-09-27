# AutoGMX 0.5.87 回归测试报告

- 日期：2026-07-30
- 目标：让正式生产和 `.cpt` 续跑独立使用持久化 CUDA Graphs 主开关，同时保留 benchmark 候选与严格安全门槛。

## 验证范围

- GPU priority、四类任务全 GPU、单 rank、单 GPU生产 MD设置 `GMX_CUDA_GRAPH=1`。
- CPU、混合卸载、多 rank、多 GPU、能力报告缺项和非生产阶段不设置并记录原因。
- benchmark 推荐不能覆盖显式生产开关。
- 保存项目后的 `hardware.cuda_graphs=True` 在 `.cpt` 续跑时与 `-cpi/-append` 同时生效。
- CUDA Graphs 是纯 kernel 启动/同步调度优化，不改变物理或数值算法。

## 自动测试

- CUDA Graphs/续跑/GUI/benchmark 定向测试：40 项通过。
- 完整回归按 PySide6 原生生命周期隔离：非 Qt 886 项及 12 个子测试，Qt 4 + 3 + 10 项；合计 903 项测试及 12 个子测试通过。
- Pyflakes、compileall 与 12 个 PowerShell 脚本 AST：通过。
- 发布 ZIP：SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件检查通过。
