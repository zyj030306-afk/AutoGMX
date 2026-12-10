# AutoGMX Python 兼容性说明

## 结论

AutoGMX 0.5.90 的源码最低要求是 Python 3.10，不设置人为最高版本；未发布的 Python 版本只能通过预发布/CI 声明“待验证”，不能冒充已实机兼容。Windows 用户通常不需要预装 Python：双击 `AutoGMX.bat` 后，启动器会用经过 SHA256 校验的 Micromamba 创建、复用或修复私有 Python 3.14 环境。VMD 是用户单独安装的可选图形程序，不进入 Python 依赖求解，也不会改变系统或私有 Python。没有 winget 时，Python 安装器可下载并验证微软官方 VS 2022 Build Tools 引导器；随后 Python 继续下载、配置和构建真正的 GROMACS，但不通过 pip 安装系统编译器或伪 GROMACS 包。Windows 编译任务数按内存限制，失败后自动降低并行度增量续编；未被 AutoGMX 使用的实验 H5MD/HDF5 输出在 Windows 构建中保持关闭。

系统中的 Python 3.10、3.11、3.12、3.13、3.14、3.15、3.16（包括未来可能出现的 3.16.6）及后续 3.x 只作为“引导候选”进行实际探测，不会被卸载、降级或写入依赖。Python 3.13 及更新版本不会因为版本较新而直接失败；它们通过探测后可以运行轻量安装器，但含二进制扩展的科学依赖使用平台对应的 AutoGMX 私有 Python。

截至 2026-07-22，Python 3.16 仍是开发分支，官方文档版本为 3.16.0a0，尚不存在可真实验证的正式版 3.16.6。因此 AutoGMX 对 `3.16.6` 的标记是“前向识别与隔离回退策略已测试”，不是宣称已在该解释器上完成真实科学依赖验证。

## 解释器发现与验证

`installer/python_compatibility.py` 会检查用户指定路径、当前解释器、PATH、Windows `py` 启动器、python.org 常见目录、Microsoft Store/新 Python Manager 常见目录以及 Conda、Anaconda、Miniconda、Miniforge 常见目录。每个候选都必须实际执行探针，记录：

- 绝对路径、版本、实现、位数、`sys.prefix` 与虚拟环境状态；
- `python -m pip --version`；
- `venv`、`ensurepip`、SSL 与 Tkinter 能力；
- 是否适合作为引导解释器，以及为何未被选择。

版本比较由无第三方依赖的数值解析器完成，支持 `3.14.0rc1`、`2025.1-custom` 等格式，不使用字符串大小比较。

## 诊断命令

```powershell
python install.py python-scan --prefix D:\AutoGMX-runtime
python install.py python-check --python-path "D:\Python 3.13\python.exe"
python install.py python-plan --prefix D:\AutoGMX-runtime
python install.py python-test --python-path "D:\Python 3.14\python.exe" --prefix D:\AutoGMX-runtime
python install.py python-test --python-path "D:\Python 3.16\python.exe" --prefix D:\AutoGMX-runtime
python install.py python-report --prefix D:\AutoGMX-runtime
python install.py python-repair --prefix D:\AutoGMX-runtime --yes
```

`python-test` 只在 AutoGMX 缓存目录创建临时 venv，测试 pip 和标准库后立即清理；它不会向系统 Python 安装包。`python-repair` 只修复 AutoGMX 私有科学环境，并要求显式 `--yes`。

## 兼容范围和诚实标记

- 本次本机全量审查使用 Python 3.12.13。
- Python 3.10、3.11、3.13、3.14 的选择和状态逻辑有模拟单元测试，并提供 GitHub Actions 双系统矩阵；3.15 与假设版本 3.16.6 另有前向识别模拟测试，未在本机伪装为真实运行验证。
- Python 3.14 或更高版本通过轻量探针，不等于 PySide6、NumPy、SciPy、MDAnalysis 等二进制依赖已支持该 ABI。
- Windows 正式科学环境固定为 Python 3.14，Linux/macOS 环境固定为 Python 3.12，由 Conda 分别求解兼容构建，避免把同一组 wheel 强装到所有系统解释器。

机器可读策略见 `compatibility/python_matrix.json` 与 `compatibility/dependency_matrix.json`。
