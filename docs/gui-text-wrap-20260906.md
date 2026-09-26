# v0.6.10 界面文字换行修复

## 范围与实现

- 只修改 `app/gui/main_window.py` 的运行进度页布局，不改变 MD、分析算法、项目配置或 GROMACS 命令。
- 状态 QLabel 原先已开启自动换行；问题是垂直分隔条限制了总高度，标签因此被压缩。
- 采用 Qt 原生 `QScrollArea`、`widgetResizable=True` 与布局 `SetMinAndMaxSize`，让内容按宽度重排，空间不足时纵向滚动。不手动反复设置标签尺寸。
- “安全停止／重新设置参数”和报告按钮保持在状态滚动区之外，日志依旧独立滚动；原分隔条拖动和保存功能保留。
- 没有新增依赖，没有调整字体大小来掩盖截断，没有删减状态文本。

## 验证

- 专项状态页：12 passed；真实主题、可见运行标签页、模拟中文状态和长 Windows 路径。
- 已检查 1024×768、1160×900、1440×900 的离屏截图及布局尺寸，并使用 `QT_SCALE_FACTOR=1.5` 验证 150% 缩放：文本高度满足换行所需高度，普通窗口无横向滚动，按钮完整可见。
- 回归覆盖运行中文本变长、字体增大、文本缩短后的高度恢复，以及两处滚动区互不影响。
- 完整回归：1896 passed，1 failed，13 skipped，2 warnings，12 subtests passed，423.57 秒。证据为本机工作目录 `.autogmx-ui-wrap-work/full-results.xml`。
- 唯一失败是 `test_current_interpreter_passes_disposable_isolation_test`（安装器临时 Python 环境自检，非界面逻辑）；日志中 venv、pip 和标准库探测子命令均返回 0。原测试目录较长；换用 `D:/gromacs/uiwrap-isolation-check-20260906` 单独重测：1 passed，11.19 秒。未修改安装器或降低断言，不宣称首次全量无失败。
- 13 个跳过项均因本机无创建符号链接权限；2 个警告来自既有 MDAnalysis XTCReader 清理行为。
- 两个修改文件的 Python 语法检查及 `git diff --check` 通过。

## 安装注意

这是独立打包的 v0.6.10 界面修复版，主版本号未变；以 `ui-wrap-20260906` 目录区分原版。原版压缩包不覆盖。

本次未使用 UU，未触碰远程项目或正在运行的 MD。请等当前 MD 完成后再关闭程序并解压至独立目录；不要在运行期间覆盖程序或移动项目。
