# AutoGMX 0.5.83 回归测试报告

- 日期：2026-07-30
- 触发现象：界面显示 GPU 目标 100%，实际 GPU 约 3%，CPU 约 70%。
- 直接证据：四个 GPU 候选均已把 PP/PME 等任务映射到 GPU，但都因 `PME tuning was still active when attempting to reset mdrun counters at step 400` 失败；CPU 对照仅超时，因而被 0.5.82 选为回退。

## 修复

- 删除测速命令的固定 `-resetstep 400`。
- 测速协议版本进入缓存 fingerprint。
- 正式运行继续按最快成功候选或项目 GPU 优先设置生成 mdrun 参数。
- GUI 同时显示瞬时 GPU 利用率与 mdrun 实际任务映射。
- 不承诺操作系统显示恒定 100% GPU；体系规模、输出、CPU 约束/update 和采样窗口仍会影响利用率。

## 自动测试

- 定向 benchmark、GPU 任务解析、GUI、诊断、版本和打包测试：50 项测试及 12 个子测试通过。
- 完整 Pytest：880 项测试及 12 个子测试通过（Python 3.12.13）。
- Pyflakes 与 compileall：通过。
- UTF-8 严格解码、U+FFFD/NUL、JSON/YAML/TOML、PowerShell AST：通过。
- 发布 ZIP：独立核对 SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件，全部通过。
