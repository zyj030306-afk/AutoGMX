# AutoGMX 0.5.84 回归测试报告

- 日期：2026-07-30
- 触发现象：MD 与 GPU 运行正常，但 Windows GUI 偶发显示 `[Errno 13] Permission denied`，同时该次进度和 ETA 不可用。
- 根因：GROMACS 正在刷新增长日志时，监控线程直接打开同一文件且没有处理 Windows 瞬时共享锁。

## 修复验证

- 日志读取遇到 `PermissionError/OSError` 时返回暂无新采样，并在下一次 GUI 定时刷新自动重试。
- 同一阶段的新采样低于上次 Step 时保留上一条有效快照，避免进度、ETA 和 GPU 映射闪断。
- 配置值错误仍抛出原异常，不会被文件锁容错掩盖。
- GPU 运行参数没有变化；GPU 88%、显存 2/8 GiB 属于计算利用率高而体系显存需求较小的正常状态。

## 自动测试

- 定向进度、GUI 续跑、诊断、版本和打包测试：39 项通过。
- 完整 Pytest：883 项测试及 12 个子测试通过（Python 3.12）。
- Pyflakes、compileall 与 12 个 PowerShell 脚本 AST：通过。
- 发布 ZIP：SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件检查通过。
