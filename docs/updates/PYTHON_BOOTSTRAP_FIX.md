# Python 3.9 启动错误修复

此修复解决启动脚本把 Python 3.9 当作可用引导解释器的问题。

- 启动器现在优先查找 Python 3.12、3.11、3.10，并验证版本不低于 3.10。
- Python 3.9 不再启动 `install.py`，因此不会出现 `int | None` 的 TypeError 堆栈。
- 若没有合格 Python，可视化启动器会继续使用 winget 安装 Python 3.12。
- 直接用旧 Python 运行 `install.py`、`visual_installer.py` 或 `launcher.py` 时，会显示明确的版本提示。

建议双击 `Start-AutoGMX-Installer.bat` 或 `AutoGMX.bat`，不要手动调用 Python 3.9 的 `pythonw.exe`。
