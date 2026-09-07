# AutoGMX 0.6.10 验证记录

日期：2026-09-06。解释器：Python 3.14.5。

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
