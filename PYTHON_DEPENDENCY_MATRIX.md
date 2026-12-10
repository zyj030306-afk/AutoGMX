# Python 依赖与回退矩阵

## 运行环境策略

| Python | 轻量安装器 | 科学/GUI 依赖 | 默认处理 |
| --- | --- | --- | --- |
| 3.9 | 不支持 | 不安装 | 使用 `AutoGMX.bat` 创建私有 3.12 |
| 3.10 | 支持探测与安装器 | 不写入系统 Python | 创建/复用私有 3.12 |
| 3.11 | 推荐引导 | 不写入系统 Python | 创建/复用私有 3.12 |
| 3.12 | 推荐且本机验证 | 私有环境固定版本 | 首选 |
| 3.13 | 支持引导探测 | 二进制 ABI 不默认信任 | 回退私有 3.12 |
| 3.14 | 临时 venv 探测后决定 | 未经真实矩阵验证 | 回退私有 3.12 |
| 3.15 | 前向引导探测 | 预发布/ABI 未经完整验证 | 回退私有 3.12 |
| 3.16 / 假设的 3.16.6 | 前向引导探测与模拟测试 | 尚无可验证的正式 3.16.6 科学依赖矩阵 | 回退私有 3.12 |
| 未来 3.x | 不按版本号直接拒绝 | 必须隔离验证 | 失败即回退私有 3.12 |

## 依赖组

| 组 | 主要包/程序 | 安装来源 | 主要风险 | 回退 |
| --- | --- | --- | --- | --- |
| 安装器核心 | Python 标准库、PyYAML | 私有环境/项目依赖 | 编码、SSL、venv | 私有 Python 3.12 |
| GUI | PySide6、Pydantic、Typer、Rich、psutil | conda-forge | Qt 与 CPython ABI | 私有 Python 3.12 |
| 数值分析 | NumPy、Pandas、Matplotlib、Seaborn、Plotly | conda-forge 求解 | NumPy ABI、编译工具链 | 同一私有 Conda 环境 |
| 轨迹分析 | MDAnalysis、Biopython | conda-forge | C 扩展与 NumPy ABI | Python 3.12 兼容构建 |
| 配体参数化 | AmberTools、ACPYPE、Open Babel | WSL2 私有 Miniforge | Windows 原生包缺失、Linux 工具链 | 已验证 WSL2 环境 |
| 分子动力学 | GROMACS 2020+ | 已有原生程序或私有 Conda/源码 | 命令差异、GPU/MPI 后端 | 子命令与 MDP/卸载能力测试后选择；2024+ 专项功能不向旧版本下发 |

`environment-python-win.yml`、`environment-python.yml` 和 `environment.yml` 分别在 Windows 固定 `python=3.14`、在 Linux/macOS 固定 `python=3.12`，由 Conda 求解平台匹配的构建。`requirements.txt` 是开发/现有 Python 环境的辅助清单，不是默认向系统 Python 安装的路径。

机器可读明细位于 `compatibility/dependency_matrix.json`、`python_matrix.json`、`gromacs_matrix.json`、`cuda_matrix.json`、`software_matrix.json` 和 `os_matrix.json`。
