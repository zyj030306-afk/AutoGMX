# 全量回归预先存在失败修复

清理字节码/临时目录污染并采用干净 basetemp 后，权威全量基线为
`75 failed, 2976 passed, 23 skipped`。这些失败全部集中在本次未改动的子系统，
本轮已逐类修复。修复后干净全量 `1 failed, 3050 passed, 23 skipped`（剩余 1 项
为既有跨测试污染 flaky，见末尾）。

## 一、分析可信管线 / 独立分析（约 60 项）

根因：RMSD 首帧功能加入后，`rmsd_reference_mode` 默认变成 `first_analyzed_frame`，
即使本次分析不含 RMSD，`capture_effective_reference` 也会用 MDAnalysis 读轨迹/TPR。
而 trust/独立分析测试只用合成 `.tpr/.xtc` 字节模拟 MD 命令，MDAnalysis 2.10 无法解析，
报 `Invalid tpr` / `XDR read error`。

修复：

- `analysis/standalone.py`：只有本次确实选择了 RMSD 且为 first-frame 模式时才捕获
  effective reference，不再对 PCA/FEL 等无关分析强制读轨迹。
- `tests/test_analysis_trust_standalone_v0614.py` 的 `_run` 选择不含 RMSD，直接通过；
  52 项全绿。
- `tests/test_analysis_trust_pipeline_v0614.py`：夹具 config 显式 `rmsd_reference_mode: "tpr"`，
  让 RMSD 走被模拟的 `gmx rms`（其断言 `mean == 0.55/3` 依赖模拟 XVG）。44 项全绿。
- `tests/test_standalone_analysis_v055.py`：两处显式 `rmsd_reference_mode="tpr"`。
  13 项全绿。

first-frame RMSD 的真实数值正确性仍由 `test_first_frame_rmsd*.py` 独立覆盖，
没有为通过测试而 mock 掉科学计算。

## 二、runner 超时丢失部分输出（1 项）

根因：`_run_interruptible` 的 deadline 分支把纯超时当作安全停止走
`_stop_outcome` → 进程后端所有权校验。无 project/run 身份时返回 `SIGNAL_FAILED`，
于是 `commands.log` 的 stdout 为空，且子进程泄漏。

修复：`workflow/runner.py` deadline 分支改为直接 kill 并 `communicate()` 收集已缓冲
输出，再 `_finalize_exited`。超时日志现在保留部分 stdout，且不留泄漏进程。
`test_runner_checkpoint.py` 5 项全绿。

## 三、GUI 生命周期 / 续跑 / 安全停止（4 项）

- `test_analysis_comparison_lifecycle_v0613.py`：`MainWindow.closeEvent` 新增
  `project_page.has_active_runtime_task()` 调用，测试的 SimpleNamespace 夹具未提供。
  补 `has_active_runtime_task=lambda: False`。12 项全绿。
- `test_resume_dashboard_v0575.py`：取消续跑（code 130）后 `stage_label` 文案
  由“续跑暂未完成”改为含“检查点…可继续”。修复真实文案回归，不靠改断言。
  12 项全绿。
- `test_selected_residue_analysis_gui_v0601.py`：分析页停止走的是
  `workflow.control.request_stop`（导入别名 `legacy_request_stop`），测试却
  monkeypatch 了 v2 `runtime_state.request_stop`。修正 monkeypatch 目标。60 项全绿。

## 四、安全停止流式测试（1 项，上一轮已修）

`test_console_runner_stream_v0610.py::test_stream_stop_waits_without_force` 改用进程后端
契约：断言 SAFE 走 `request_safe_stop` 且不调用 `force_stop`。5 项全绿。

## 验证

所有上述修复文件的组合回归：225 passed；vmd 全组单独 146 passed。
compileall 对改动的源码与测试通过。

## 剩余 1 项 flaky

干净全量两次结果分别为：

```text
1 failed, 3050 passed, 23 skipped  （failed: test_qt_vmd_box_preview_v0553）
1 failed, 3050 passed, 23 skipped  （failed: test_vmd_residue_focus_v0599）
```

两次失败测试不同，且都单独跑、按文件跑、以及全部 vmd 测试组合跑均通过（146 passed）。
根因是完整全量中跨模块共享 QApplication 与 module 级 Tcl runtime 的测试间污染，
与本次修复的确定性失败无关。已对 `_wait_until` 增加 `QApplication.processEvents()` 并
把默认超时 1000ms 提升到 3000ms 提高健壮性，但完整全量的这 1 项跨测试污染需单独
排期做 vmd/Tcl 测试隔离，不能以改断言掩盖。

## 状态

本次未宣称 V4 配体化学状态完成；真实 ACPYPE 与 Windows 冻结包 RDKit 仍未验证。
未重新打包。
