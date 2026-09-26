# AutoGMX 0.5.77 全仓代码审查与测试报告

- 日期：2026-07-29
- 审查方法：`code-review-skill` 的 Python、Qt、架构、性能、安全、异常和并发清单；`code-review-expert` 的 SOLID、安全、可靠性和删除候选清单。
- 审查范围：151 个生产 Python 文件、55,456 行生产 Python、127 个测试文件，以及 PowerShell、YAML、JSON、TOML、批处理和发布脚本。

## 日志与根因

`commands(5).log` 含 72 条合法 JSONL 命令记录，返回码全部为 0，无超时、取消或 GROMACS 失败。原项目已完成建盒、溶剂化、加离子、EM、Heating、NVT 和 NPT。因此原报错来自旧版断点恢复契约缺少 `topol_preion.top`，不是 CUDA、GROMACS 或分子参数化失败。

## 已修复发现

### P1（高）

1. 通过科学比较的暂存 pre-solvation 拓扑在 `TemporaryDirectory` 销毁前没有持久化，导致旧项目无法安全恢复。
2. 仅缺 `topol_postion.top` 时仍可能落回重跑 `genion`，存在覆盖已完成离子结果的风险。现在三种快照缺失组合均先恢复和验证，失败即停止。
3. 旧离子体系只比较盒和残基数量，可能误接受“组成相同但蛋白/配体原子已移动”的错误 GRO。现在逐个核对受保护原子的身份、顺序和坐标，并拒绝重复 `[ molecules ]` 行。
4. 环境检测/安装的 Qt worker 没有 Python 强引用，可能在线程启动前被回收，表现为点击后无反应。现在 worker 生命周期与线程一致。

### P2（中）

1. 清理 7 个未使用局部变量/导入；Pyflakes 结果从 9 项降为 0 项。

## 自动验证结果

- Pytest：`862 passed, 12 subtests passed`。
- 定向断点恢复、诊断和 Qt 生命周期：`38 passed`。
- Pyflakes：0 个未定义名称、重定义或未使用项。
- AST：0 个解析错误、重复定义、可变默认参数、裸 `except`、`return in finally` 或 `shell=True`。
- Python `compileall`：通过。
- UTF-8：457 个文本文件无非法 UTF-8、U+FFFD 或 NUL。
- 配置：9 JSON、16 YAML/YML、1 TOML 全部可解析。
- PowerShell AST：0 个语法错误。
- 版本：`version.py`、`pyproject.toml`、应用、安装器和打包元数据均为 0.5.77。
- 安全扫描：未发现源码密钥、私钥、`os.system`、`shell=True` 或不安全 YAML/Pickle 反序列化。

## 保留的架构债务

- `ProjectPage`、`AnalysisPage`、`run_standard_analyses()` 和 `build_system()` 仍然较大。它们是高耦合的科学工作流热路径；本次不做大规模拆分，以免在没有真实 GROMACS 端到端基线时引入行为漂移。建议后续按阶段提取纯函数，并逐步增加真实小体系集成测试。
- 同一 MD 项目不应由两个 AutoGMX 进程同时写入。检查点文件本身原子写入，但全流程尚无跨进程项目锁；后续可增加只保护写阶段的项目级锁。
- 本机验证使用自动化测试和命令替身，没有重新运行真实 100 ns GROMACS 作业；发布后应在 CPU、CUDA、原生 Windows/WSL 各做一次小体系 smoke test。
