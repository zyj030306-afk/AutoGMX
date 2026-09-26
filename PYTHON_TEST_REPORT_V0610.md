# AutoGMX 0.6.10 验证记录

## 重新设置参数输入框修复（2026-09-08）

- 修复前五项新增测试全部失败：外层 spinbox 已启用，内部 `qt_spinbox_lineedit` 却被禁用。
- 修复后 `tests/test_md_restart_gui_v0609.py` 与 `tests/test_stop_preflight_state_v0610.py`：26 passed，27.20 秒。
- 新测试通过 Qt 键盘事件输入温度、压力、时长、CPU 80、内存 95，验证配置提案、取消后重入及原始配置字节不变。
- 本轮未做远程 GUI/生产 MD 验证；运行中的旧实例需从新包重新启动才会加载修复。

## 完整流程回归（2026-09-08）

- 从发布压缩包解压后的独立目录执行全量测试：1958 passed，13 skipped，4 warnings，12 subtests passed，537.75 秒。
- 13 个跳过项均为当前 Windows 账户没有创建符号链接的权限（WinError 1314），不是代码失败。
- 4 条 warning 来自 MDAnalysis 合成坏 XTC 的析构路径，属于测试环境已知警告；没有 pytest 失败。
- 核心停止/重启/预检/续跑组合：248 passed，8 skipped；压缩包中的示例 PDB、启动脚本和 625 个源码文件已验证可用。

## 停止后预检互锁修复（2026-09-08）

- 新增最初 5 项回归在修复前全部失败，涵盖子进程存活时误启用预检、先写配置后检查、启动被阻止后不恢复按钮、超时自动杀父进程、孤儿子进程无法请求停止。
- 修复后停止/重启 GUI/预检环境/续跑组合：42 passed。
- 扩展组合（含真实 parent/child 生命周期、停止与重启事务、控制台锁）：99 passed，1 skipped（Windows symlink 权限不可用），71.05 秒。测试结束阶段输出两条已有后台 signal source deleted 异常；不是 pytest 失败，但不能称为运行日志零异常。
- 编译检查与 git diff --check 通过。本轮没有重跑全仓库测试。
- 未修改远程当前实例，未强制停止用户生产 MD；软件现场换版与生产项目验证仍需在用户确认退出后执行。

## 日志问题完整核对（2026-09-07）

- 修复前新增专项：3 failed，分别复现中文 XTC 动画、两列 surface 和 CSV 时间误标。
- 修复后日志/standalone/标准分析/能量景观组合：52 passed，4 个合成坏 XTC 析构警告。
- 最终新增专项及科学报告复验：16 passed，1 个合成坏 XTC 析构警告；包含真实 Windows XTC 编码为 MP4，不使用假 reader。
- 全量回归：1940 passed，13 skipped，1 failed，4 warnings，12 subtests passed，513.38 秒。失败为 `test_qt_vmd_box_preview_v0553.py::test_rapid_changes_publish_once_and_keep_one_process` 的定时器等待断言。
- VMD 盒子预览整文件单独复验：10 passed，1.97 秒。未稳定复现全量中的时序失败；未修改该控制器或放宽断言，不能宣称全量零失败。
- 环境隔离自检短路径额外验证：1 passed；它不是本次全量失败项。
- 最后报告时间文案及两项测试是在全量启动后补入，已包含在上述 16 项复验中，不重复计入全量通过数。
- compileall 和 git diff --check 通过。真实用户 F:\gromacsWin 项目在本机不存在，未对用户 10,001 帧生产轨迹及 L01/L02 TPR 复验；未构建 EXE。

日期：2026-09-07。解释器：Python 3.14.5。

## 分析警告恢复专项

- PCA 两列兼容、自由能盆地、氢键不适用和既有动画恢复回归：24 passed（包含在下方总数内）。
- 分析/报告/VMD/发布相关回归总计：84 passed，3 个 MDAnalysis `XTCReader` 析构警告；无测试失败。
- 两列 PCA 输入保持原始 XVG 不变；自由能盆地代表时间明确为 `null`，不伪造时间轴。

## 控制台专项

- 最终控制台专项（含版本及源码/冻结分发）：51 passed，15.94 秒。
- 最终全量回归：1896 passed，13 skipped，2 warnings，12 subtests passed，324.33 秒；结果文件为 `.pytest-console-final-all-results.xml`。
- 原有 cuFFT、资源控制、重启事务、CLI 和检查点测试保持通过。
- 本机 CLI smoke：`python -m app.cli console --config <project.yaml> status` 返回 JSON，未修改项目文件。
- Qt 真子进程测试：输出在进程退出前出现，安全停止后返回 130，另一个独立进程仍在运行。
- 流式输出验证：双输出流、大日志、跨块 UTF-8、stdin、无末尾换行、非零退出和超时。
- UI 离屏渲染已检查 760×560 与 1000×720，图像保存在源码目录外 `D:/gromacs/console-verification-v0610/`。
- Python 编译及 git diff --check 通过。当前解释器未安装 pyflakes，未声明全仓库 lint 零问题；fix 技能的 Yarn 命令不适用于 Python/Qt 项目。
- 源码包已构建并核验：`dist/AutoGMX-Source-v0.6.10.zip`（6,908,411 bytes），SHA-256 `ebe966a0c77bc3bd0e985b98c2d3d424e32b1c5e48ab7da603d6846fdd65b684`；优化别名包内容与哈希相同。ZIP 共 603 项，含控制台模块，不含 `.pytest-*`、`.xtc`、`.trr`、`.tpr` 或 `.edr` 运行数据。

## 范围说明

测试使用隔离项目和合成/假命令，不代替真实 GROMACS 模拟。UU 远程设备已连接但本任务没有可调用的远程 PowerShell 通道；因此不声称完成 UU 远程科学验证。

2026-09-06 已通过 computer-use 观察到 UU 的 DESKTOP-BEHPHH3 桌面；尚未把本次 v0.6.10 包传入、启动或运行真实 GROMACS。传输/启动将作为独立步骤，不操作旧项目的生产输出。
