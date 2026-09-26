# 独立分析动画 XDR 恢复实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** 让可选轨迹动画的 XDR 读取失败不再阻断独立分析的数值结果、图片和报告。

**Architecture:** 动画模块把轨迹读取错误转换为专用、可序列化诊断；standalone 编排层把该诊断记录为 warning 和 `trajectory_animation.json` 的不可用状态后继续已有输出流程。成功路径和 MP4 缓存协议不变。

**Tech Stack:** Python、MDAnalysis、pytest、现有 standalone/report pipeline。

## Global Constraints

- 不修改原始轨迹、processed XTC、TPR 或已有分析输出。
- 不静默丢弃坏帧；动画失败只跳过动画，不伪造 MP4。
- 不捕获取消信号；用户取消仍必须终止任务。
- FFmpeg 环境错误继续抛出，不能误标成 XDR 轨迹错误。

---

### Task 1: 定义动画不可用诊断并覆盖失败路径

**Files:**
- Modify: `analysis/animation.py`
- Test: `tests/test_animation_xdr_recovery_v0610.py`

**Interfaces:**
- Produces: `AnimationUnavailable(RuntimeError)`，属性 `stage`, `topology`, `trajectory`, `error`，以及 `as_dict()`。

- [x] **Step 1: 写失败测试**

为 fake Universe 的首个轨迹访问抛出 `RuntimeError("XDR read error = notfound")`，断言 `generate_trajectory_animation` 抛出 `AnimationUnavailable`，且诊断包含输入路径和 `xdr` 文本。

- [x] **Step 2: 运行测试确认失败**

运行：`python -m pytest tests/test_animation_xdr_recovery_v0610.py -q --basetemp D:\autogmx-animation-test-1`

预期：新增测试因缺少 `AnimationUnavailable` 或仍抛原始异常而失败。

- [x] **Step 3: 实现最小错误边界**

增加异常类和 `_animation_read_error` 辅助函数，仅包装拓扑/轨迹打开及帧读取阶段的 XDR/IO 错误；不要包住 FFmpeg 初始化和编码错误。`as_dict()` 返回 JSON 可序列化的字符串字段。

- [x] **Step 4: 运行动画测试**

运行同一 pytest 命令，预期新增测试与既有动画测试全部通过。

### Task 2: 让 standalone 跳过失败动画并继续报告

**Files:**
- Modify: `analysis/standalone.py`
- Test: `tests/test_standalone_analysis_v055.py`

**Interfaces:**
- Consumes: `AnimationUnavailable.as_dict()`。
- Produces: `trajectory_animation.json` with `status="unavailable"` and no fake `mp4`/`preview` fields; the returned `trajectory_animation` summary carries the same diagnostic and standard analysis outputs continue.

- [x] **Step 1: 写编排层失败测试**

替换 `generate_trajectory_animation` 为抛出 `AnimationUnavailable` 的 fake，运行一个已有标准分析夹具，断言结果包含 animation warning、结果状态为 completed/报告阶段可继续，且没有 MP4 路径。

- [x] **Step 2: 实现捕获和诊断落盘**

在 standalone 动画调用周围只捕获 `AnimationUnavailable`；调用现有 note/warning 机制，写入 `output_dir / "animation" / "trajectory_animation.json"`，然后把不可用诊断放入 `trajectory_animation` 摘要并进入绘图与报告流程。其他异常原样抛出。

同时将不可用动画摘要排除出完整缓存命中，确保修复轨迹后可以重试动画。

- [x] **Step 3: 运行专项测试**

运行：`python -m pytest tests/test_standalone_analysis_v055.py tests/test_animation_xdr_recovery_v0610.py -q --basetemp D:\autogmx-animation-test-2`

预期：失败恢复和成功动画路径均通过。

### Task 3: 回归验证与文档记录

**Files:**
- Modify: `MODIFICATION_NOTES.md`
- Test: `tests/test_standalone_analysis_v055.py`、`tests/test_real_report_regressions_v0533.py`

- [x] **Step 1: 运行相关回归**

运行动画、standalone、pipeline、report 相关测试，使用工作区短临时目录，避免系统 pytest 临时目录权限问题。

- [x] **Step 2: 运行语法和 diff 检查**

运行 `python -m py_compile analysis/animation.py analysis/standalone.py` 和 `git diff --check`。

- [x] **Step 3: 记录限制**

在修改记录中说明：XDR 失败会跳过动画并保留诊断；它不证明 XTC 已科学修复，仍需重新生成或独立检查 processed 轨迹。
