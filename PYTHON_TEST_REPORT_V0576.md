# AutoGMX 0.5.76 代码与字符审查报告

- 日期：2026-07-29
- 定向续跑/GUI 回归：`21 passed`；加入发布一致性检查后为 `24 passed`。
- 严格 UTF-8：453 个文本文件，0 个解码错误，0 个 U+FFFD，0 个 NUL，0 个常见乱码特征命中。
- 配置解析：10 个 JSON、16 个 YAML、1 个 TOML，0 个错误。
- PowerShell：12 个脚本通过 AST 语法解析。
- POSIX shell：4 个短入口脚本完成逐行审查；当前 Windows 的 WSL 启动权限不足，无法在本机调用 `bash -n`，不属于脚本语法错误。
- Python：生产代码、安装器、分析、打包与测试目录全部通过 `compileall`。
- Python 定义审计：134 个生产 Python 文件，0 个同作用域重复函数、类或方法定义。
- 版本：`app`、`workflow`、`version.py` 与 `pyproject.toml` 均为 0.5.76。
- 用户实物拓扑：以上传的 `topol.top` 与 `topology_components.json` 计算动态 allow-list，排除 `[ system ]` 标题和 NH4C/SOL/NA/CL 后，21 条规范化科学语句全部一致。
- 完整回归：按 127 个 `tests/test_*.py` 文件分为 5 个无重叠隔离批次，依次为 `192 passed`、`204 passed`、`82 passed`、`112 passed`、`264 passed, 12 subtests passed`。
- 汇总结果：`854 passed, 12 subtests passed`，无失败、无跳过。

32 文件的第三批在同一进程运行时曾无 traceback 提前退出；拆成两个无重叠的 16 文件进程后分别全部通过。现象与桌面测试进程资源或 Qt 生命周期隔离相符；没有观察到测试断言失败、生产异常或字符错误。
