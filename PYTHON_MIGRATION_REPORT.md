# Python 与安装流程迁移报告

## 修改前后对照

| 项目 | 修改前风险 | 0.5.29 处理结果 |
| --- | --- | --- |
| Windows 首次启动 | 依赖系统 Python 或不同脚本各自发现 Python | `AutoGMX.bat`/`Start-AutoGMX.ps1` 创建并复用私有 Python 3.12；图形安装入口复用同一启动器 |
| Python 版本 | 版本范围和文档不一致 | 源码最低 3.10；3.13/3.14/未来版本先探测，科学环境回退到 3.12 |
| 解释器判断 | 容易按命令名或目录猜测 | 对每个绝对路径执行 JSON 探针和 `python -m pip --version` |
| 版本比较 | 分散解析可能误判预发布/定制版本 | `installer/versioning.py` 统一进行数值与预发布比较 |
| 依赖安装 | 可能混入系统解释器 | Micromamba 私有前缀；项目安装使用环境内 `python -m pip` |
| 外部命令 | 失败信息不含完整执行元数据 | `CommandResult` 记录参数、可执行文件、工作目录、退出码、耗时、超时和异常 |
| GROMACS 复用 | 只看版本可能误接不完整安装 | 执行 `--version`、`help commands` 及工作流所用子命令能力测试 |
| WSL 配体环境 | GUI 曾有另一套 Miniforge 下载命令 | GUI、CLI、诊断提示统一调用固定版本与 SHA256 的 `wsl_ligand_installer` |
| 兼容性报告 | 安装后才看到问题 | 安装修改前生成 JSON、Markdown、文本报告 |
| 源码交付 | 依赖 EXE 构建 | 默认交付源码 ZIP；Windows 双击批处理完成私有环境安装和启动 |

## 标准库与语法审查

源码扫描禁止 `distutils`、`imp`、`collections.Mapping` 等已移除接口，禁止 `os.system`、`shell=True` 以及无法确认解释器归属的直接 pip 子进程。所有文本报告按 UTF-8 写入；旧 Windows 控制台不能输出中文时，控制台 JSON 自动转义而文件仍保持 UTF-8。

Python 3.9 未纳入运行范围，因为现有源码真实使用 Python 3.10 的联合类型和其他语法。与其大面积降级语法并增加分支，本版本选择清晰的 `requires-python = ">=3.10"`，Windows 无 Python 用户由私有 3.12 启动器覆盖。

## 合并的重复功能

1. `visual-install.ps1` 只负责进入统一的 `Start-AutoGMX.ps1 -Wizard`，不再重复发现/安装 Python。
2. 环境检测、系统检测和安装器共用 GROMACS 验证逻辑。
3. WSL 配体工具链只保留 `installer/wsl_ligand_installer.py` 这一套真实安装实现；GUI 工作线程只是调用它。
4. Python 扫描、选择、单解释器检查和报告共用 `installer/python_compatibility.py`。

## 保留的边界

PowerShell 启动器仍需一小段无 Python 的引导逻辑，这是在“电脑没有任何 Python”时启动 Python 模块的必要边界，不与 Python 层的详细兼容性扫描混用。构建脚本仍可选生成 EXE，但本次交付不把 EXE 作为必要产物。
