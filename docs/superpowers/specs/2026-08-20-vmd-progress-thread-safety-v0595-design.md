# AutoGMX 0.5.95 VMD 进度线程安全修复设计

目标版本：0.5.95

## 1. 问题与证据

AutoGMX 0.5.94 在 Windows 上点击“准备完整轨迹并用 VMD 打开”或“直接用 VMD 打开原始轨迹”后，可立即以退出码 `3221225477`（`0xC0000005`）崩溃。用户提供的原生故障栈依次指向：

1. `VmdSessionWorker.run()` 调用 `self.started.emit()`；
2. `AnalysisPage._start_vmd_session()` 中连接到 `worker.started` 的 Python `lambda`；
3. `AnalysisPage._on_vmd_progress()` 调用 `QProgressBar.setValue()`。

`VmdSessionWorker.run()` 位于后台 `QThread`。无 QObject 接收者上下文的 `lambda` 在该后台线程直接执行，并由此访问只允许主界面线程操作的 QWidget。故障发生在轨迹准备和 VMD 启动之前，因此不是 TPR、XTC、GRO、VMD 1.9.3 或 GROMACS 输入损坏造成的。

## 2. 目标与非目标

### 目标

- 完全移除 `worker.started → lambda → QWidget` 跨线程调用路径。
- 保持 VMD 轨迹准备、启动、进度、停止、恢复和日志行为不变。
- 增加一个可运行的回归检查，使相同危险连接不能重新进入源码。
- 以新版本 0.5.95 发布源码 ZIP 和 SHA256；保留 0.5.94 发布物不变。

### 非目标

- 不修改 VMD Tcl、VMD 发现或可执行文件验证逻辑。
- 不修改 GROMACS 命令、PBC 处理、轨迹内容、帧数或配体显示逻辑。
- 不允许分析与 VMD 同时扫描同一大型轨迹。
- 不增加新的线程封装、依赖或通用抽象。

## 3. 采用方案

删除 `VmdSessionWorker.started` 信号、`run()` 开头的 `self.started.emit()`，以及 `worker.started.connect(lambda: ...)`。在 `AnalysisPage._start_vmd_session()` 中完成线程、工作对象和信号连接后，由主界面线程同步调用：

```python
self._on_vmd_progress("正在启动 VMD 工作线程", 1.0)
thread.start()
```

这样，初始进度更新确定发生在 GUI 线程；工作线程启动后的实际 GROMACS/VMD 阶段仍通过现有 `worker.progress.connect(self._on_vmd_progress)` 传递。该连接以 `AnalysisPage` 的 `@Slot(str, float)` 为 QObject 接收者，Qt 会跨线程排队执行。

未采用以下替代方案：

- 新增专用 `@Slot()` 接收 `worker.started`：线程安全，但保留了不需要的信号和方法。
- 强制 `QueuedConnection` 或使用 `QTimer.singleShot`：可以工作，但对 PySide 调度细节依赖更强，代码意图不如主线程同步初始化直接。

## 4. 数据流与生命周期

修复后的顺序为：

1. 主界面验证 VMD、TPR 和轨迹输入。
2. 主界面创建 `QThread` 与 `VmdSessionWorker`，建立 `progress/finished/failed/cancelled` 连接。
3. 主界面把进度设为 1%，显示“正在启动 VMD 工作线程”。
4. 主界面调用 `thread.start()`。
5. 工作线程执行轨迹准备并发出 `progress`；Qt 将界面槽排队到主线程执行。
6. `finished/failed/cancelled` 结束工作线程，现有 `_vmd_session_finished()` 释放强引用并恢复按钮。

初始状态更新不再依赖工作线程回调；后续阶段和生命周期保持原实现。

## 5. 错误处理

- 线程未能启动时，界面可能停留在 1% 和“正在启动”；现有 VMD 路径没有启动看门狗，本次聚焦崩溃修复不新增该机制。无论启动是否成功，都不再从后台线程更新控件。
- GROMACS、VMD 启动、用户停止和磁盘/内存预检异常继续走现有 `failed` 或 `cancelled` 信号。
- 失败不删除轨迹、分析结果、命令检查点或 VMD 会话缓存。

## 6. 测试设计

新增一个聚焦回归测试，至少验证：

- GUI 源码不再包含 `worker.started.connect(lambda`。
- `VmdSessionWorker` 不再声明或发出仅用于 GUI 启动提示的 `started` 信号。
- `_on_vmd_progress("正在启动 VMD 工作线程", 1.0)` 出现在 `thread.start()` 之前。
- 既有 `worker.progress.connect(self._on_vmd_progress)`、完成/失败/取消连接和 worker 强引用仍存在。

随后运行：

1. 新增回归测试与既有 VMD 定向测试；
2. GUI/线程、分析和版本一致性测试；
3. 完整 pytest 回归与 Python 语法编译；
4. 从最终 ZIP 解压后再次运行聚焦测试，证明归档不依赖开发树。

真实 Windows VMD 冒烟测试仍需在装有 VMD 的用户机器上完成；测试环境不下载或重新分发 VMD。

## 7. 版本与发布

- 将当前版本从 0.5.94 提升到 0.5.95，复用项目现有版本一致性机制。
- 更新 README、用户指南、安装指南、修改记录、0.5.95 修改文件清单和测试报告；历史 0.5.94 记录保持原样。
- 生成 `dist/AutoGMX-Source-v0.5.95.zip` 与对应 `.sha256`。
- 重新打开 ZIP，验证唯一顶层目录、文件清单、逐文件内容与版本；再比较外部 SHA256 记录。
- 不覆盖或删除 `dist/AutoGMX-Source-v0.5.94.zip` 及其校验文件。

## 8. 完成标准

- 用户截图中的调用链在源码中已不存在。
- 所有 VMD 初始和后续界面更新均由 GUI 线程执行。
- 聚焦、相关和完整测试通过；若存在与本修复无关的既有失败，必须单独记录且不得宣称完整通过。
- 0.5.95 版本元数据一致，ZIP 与 SHA256 复验通过，0.5.94 发布物保持不变。
