# AutoGMX 0.6.12 验证记录

日期：2026-09-09。

## 结果

- 聚焦回归：49 passed。
- 完整源码树：1997 passed、13 skipped、9 failed、12 subtests passed；其中 8 项为版本元数据/新增字段旧断言，修复后相关 24 项全部通过。
- VMD 去抖时序：完整套件中偶发 1 failed，隔离复跑 1 passed；与 0.6.11 已记录的 Windows Qt 时序限制一致。
- 服务器发行专项：脚本、ZIP/TAR.GZ 内容、可执行位、版本与 SHA-256 测试全部通过。
- 独立解压验证：ZIP 解压后 CLI 正常启动、版本为 `0.6.12`，包内专项 `19 passed`；TAR.GZ 解压后版本同样为 `0.6.12`。
- 此前通用服务器双格式包校验：ZIP SHA-256 为 `5786d2187dd32387a31c0d12c3a7ed58995e8e73d5919d70f07066297fd6c8c7`，TAR.GZ SHA-256 为 `8f806ee6c9b8dfce732faead894bce4f50645fd715e17277d9473add366e3339`；已由下方的正式 Windows/Linux 分平台交付取代。
- Python 编译：`version.py`、`md_workflow.py`、`workflow`、`app` 和发行构建器通过。

## 双平台强制发行验证

- 双平台专项回归：`26 passed`，覆盖动态版本、Windows ZIP、Linux TAR.GZ、SHA-256、Linux 可执行位、平台边界与单平台失败回滚。
- 全部版本发行兼容性测试：`37 passed`。
- 真实 Windows 构建：Python 3.10.16、Tcl/Tk 8.6.13、PyInstaller 6.21.0 成功生成 `AutoGMX-Setup-v0.6.12.exe`。
- Windows 包独立解压：在隔离的 `AUTOGMX_APP_ROOT` 中运行 `--run-installer-cli --help`，退出码 0。
- Linux 包独立解压：`md_workflow.py --help` 退出码 0，`version.__version__` 为 `0.6.12`。
- Linux 包不含 `.exe`、`.dll`、`.bat`、`.ps1`、`.iss`、`.nsi` 或 `.spec` Windows 专用文件。
- 最终 Windows ZIP SHA-256：`04d71804cf3864a2eaec9ff03074ec810880c42f08a14502fd0c264c093abdce`。
- 最终 Linux TAR.GZ SHA-256：`15e05b7c3ad060c254ab303759831248e66656e0cd0d97b9db15a733e738c080`。
- 两个实算值均与各自 `.sha256` 文件及 `RELEASE_MANIFEST.json` 一致。

## 环境限制

- 当前 Windows 主机没有可用 WSL/Git Bash，因此没有在本机真实执行 POSIX shell；脚本完成静态检查、归档权限检查，目标 Linux 服务器首次安装后必须执行 `autogmx-doctor`。
- 13 个跳过项均为 Windows 当前用户无符号链接创建权限。
- 测试未连接或改动任何用户正在运行的 MD 项目。
