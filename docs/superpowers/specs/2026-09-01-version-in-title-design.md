# 主窗口标题显示版本号设计

## 目标

在 AutoGMX 主窗口顶部名称后显示当前应用版本，便于用户确认正在运行的
程序版本和排查远程验证时的版本差异。

## 用户可见行为

主窗口标题从：

`AutoGMX GROMACS MD Studio`

改为：

`AutoGMX GROMACS MD Studio · v0.6.04`

其中 `0.6.04` 必须来自项目唯一版本源 `version.py`。安装向导、分析页内
标题和其他独立窗口不重复添加版本号。

## 实现边界

- 在 `app/gui/main_window.py` 导入 `version.__version__`。
- 在 `MainWindow.__init__` 的现有 `setWindowTitle` 调用处拼接标题。
- 不复制硬编码版本号，不修改窗口尺寸、布局、分析流程或报告内容。

## 验证

- 添加回归测试，实例化 `MainWindow` 并断言 `windowTitle()` 包含应用名称、
  分隔符和当前 `version.__version__`。
- 运行标题回归测试及现有 GUI/发布测试。
