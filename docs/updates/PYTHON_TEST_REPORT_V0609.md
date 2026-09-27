# AutoGMX 0.6.09 验证记录

日期：2026-09-05。解释器：Python 3.14.5，已有 pytest、PySide6、PyYAML、psutil。

## 已取得结果

- 重启后端：169 passed、8 skipped，36.01 秒。跳过项是当前 Windows 账户不能创建符号链接的测试；junction 检查另有覆盖。
- 新增重启 GUI、首页续跑、普通停止/恢复：37 passed，16.40 秒。
- 版本同步后的组合回归：211 passed、8 skipped，51.43 秒；结果写入 `.pytest-v0609-rerun-final-results.xml`。
- 全量回归（含本次首次启动回退）：1848 passed、13 skipped、2 warnings、12 subtests passed，305.80 秒；结果写入 `.pytest-v0609-cufft-full-final-results.xml`。
- cuFFT/资源控制/诊断与并行生产专项回归：95 passed，1.00 秒；覆盖 CUDA Graphs 环境变量覆盖、cuFFT 两级回退、干净首次启动的归档后从头回退、无检查点保护和诊断文案。
- 源码发布包已构建并重新打开校验：`dist/AutoGMX-Source-v0.6.09.zip`，589 个清单文件，590 个 ZIP 条目；旁侧 `.sha256` 文件记录最终校验值，不含 `.pytest-*` 或轨迹/结构运行数据。
- 真实 Qt 后台线程执行事务提交；参数预览保持文件字节和时间戳；取消保留结果；连续重启保持上游复用。
- 原生进程测试实际创建专属父/子进程并结束它们，同时验证另一个测试进程仍在运行。

## 仍需补齐的验证

全量回归和源码 ZIP 校验已完成；Windows EXE 包与解压后安装测试仍未执行。

尚未进行本次功能的真实 GROMACS 模拟或 UU M5 远程验证；测试轨迹为合成数据，不能给出科学模拟结果结论。

## 静态检查

此前 AST 及 git diff --check 通过。Pyflakes 报告了 main_window.py 原有未使用导入/field 名称遮蔽，以及 md_restart.py 为兼容保留的 CheckpointStore 导入；不应将此报告写为全仓库 lint 零问题。
