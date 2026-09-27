# AutoGMX 0.5.81 回归测试报告

- 日期：2026-07-29
- 触发错误：GROMACS 2025.1 已支持 checkpoint 续跑，但 AutoGMX 报告帮助中没有同时出现 `-cpi/-append`。
- 根因：GROMACS 将布尔开关显示为 `-[no]append`，旧正则只识别 `-append`。

## 安全修复

- 同时识别 `-flag` 与 `-[no]flag` 帮助格式。
- `.cpt` 存在且能力确认后生成 `-cpi <checkpoint> -append`。
- 任一参数确实缺失时仍保护性停止。
- 不删除、不改名、不绕过 GROMACS 自身的 checkpoint 输出校验和检查。

## 自动测试

- 定向能力解析、资源命令、模拟、诊断、版本和打包测试：51 项测试及 12 个子测试通过。
- 完整 Pytest：871 项测试及 12 个子测试通过（Python 3.12.13）。
- Pyflakes 与 compileall：通过。
- UTF-8 严格解码、U+FFFD/NUL、JSON/YAML/TOML、PowerShell AST：通过。
- 发布 ZIP：独立核对 SHA256、重复条目、路径穿越、CRC、清单版本和必要修复文件，全部通过。
