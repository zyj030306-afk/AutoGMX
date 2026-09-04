# AutoGMX 0.5.86 回归测试报告

- 日期：2026-07-30
- 目标：在已验证 CUDA 构建的新 GUI 项目中默认测试 CUDA Graphs，同时避免不兼容实验路径直接进入正式 MD。

## 验证边界

- 未检测到 CUDA：GPU 与 CUDA Graphs 均默认关闭。
- 检测到 CUDA：GPU 目标 100%，CUDA Graphs 候选默认勾选。
- 仅候选进程获得 `GMX_CUDA_GRAPH=1`；胜出后推荐硬件记录才把该环境传给正式 mdrun。
- 候选失败或 ns/day 不占优时沿用普通 CUDA 候选。

## 自动测试

- CUDA Graphs/GUI/benchmark 定向测试：25 项通过。
- 完整测试按 PySide6 原生生命周期隔离为非 Qt 主套件与三个 Qt 文件：880 + 4 + 3 + 10 = 897 项测试及 12 个子测试通过。
- 三个 Qt 文件在同一 pytest 进程连续加载时，Windows/PySide6 会在文件切换处原生退出且不产生 pytest 失败条目；各文件独立进程全部通过，产品代码无断言失败。
- Pyflakes、compileall 与 12 个 PowerShell 脚本 AST：通过。
- 发布 ZIP：SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件检查通过。
