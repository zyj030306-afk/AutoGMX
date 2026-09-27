# AutoGMX 0.5.82 回归测试报告

- 日期：2026-07-30
- 触发错误：生产 TPR 的所有短测速组合均未在 60 秒内打印 Performance，自动测速错误地阻断了 checkpoint 续跑。
- 证据：最后一个 CPU 组合已读取 TPR、显示 `starting mdrun` 并运行到 resetstep，没有 fatal error。

## 安全修复

- 已有生产 `.cpt`：跳过测速并保留当前设置。
- 新生产阶段、候选已启动但短时超时：采用第一个有启动证据的候选继续。
- 全部候选 fatal：仍停止。
- 手动独立测速：仍严格报告全部失败。
- 新项目默认 1000 步/组；旧项目配置不被静默重写。

## 自动测试

- 定向 benchmark、GUI 默认值、资源命令、诊断、版本和打包测试：52 项测试及 12 个子测试通过。
- 完整 Pytest：877 项测试及 12 个子测试通过（Python 3.12.13）。
- Pyflakes 与 compileall：通过。
- UTF-8 严格解码、U+FFFD/NUL、JSON/YAML/TOML、PowerShell AST：通过。
- 发布 ZIP：独立核对 SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件，全部通过。
