# 全量测试真实审计与修复状态

## 环境问题（本轮发现并处理，此前所有结果受污染）

1. 源码树内 311 个 `.pyc` 的 `co_filename` 指向 `D:\gromacs\AutoGMX-Source-v0.6.05` 旧源码树，导致 pytest 可能加载旧代码。已删除当前源码树内 `__pycache__`（纯编译缓存，可再生）。
2. 源码树被 386 个 `.pytest-*` / `.pytest_cache` 临时目录污染，令 release 测试的 `source_paths()` 全树扫描极慢，且污染源归档候选。已删除 386 个。
3. 36 个遗留 `python -m pytest` 进程（前序会话中止留下），占用资源并锁住临时目录。已终止（均为测试进程，未触碰任何 MD/GROMACS 进程）。
4. 系统临时目录 `C:\Users\name is zyj\AppData\Local\Temp\pytest-of-name is zyj` 权限损坏（scandir/mkdir 均 Access Denied），导致 pytest 默认 `tmp_path` 失败。改用 `--basetemp=$TEMP\autogmx-pytest` 规避。

## 权威全量结果（清理后）

```text
75 failed, 2976 passed, 23 skipped, 12 subtests passed
```

失败全部集中在本次未改动的子系统，不包含任何 V4 配体化学状态改动导致的回归。

后续已逐类修复：干净全量降至 `1 failed, 3050 passed, 23 skipped`，剩余 1 项为
既有跨测试污染 flaky。详见 docs/reports/2026-09-16-pre-existing-failures-fixed.md。

## 失败归类

### 1. 分析可信管线 / 独立分析（约 60 项）

`test_analysis_trust_pipeline_v0614.py`、`test_analysis_trust_standalone_v0614.py`、`test_standalone_analysis_v055.py`、`test_analysis_upgrade_v0532.py`。

根因：RMSD 首帧 reference 代码 `analysis/trajectory.py::capture_effective_first_frame` 用 MDAnalysis 直接读取轨迹/拓扑，而这些测试用合成（非二进制）`.tpr`/`.xtc` 字节，本机 MDAnalysis 2.10.0 报 `Invalid tpr file` / `XDR read error = magic`。

这是 RMSD 首帧工作与测试夹具之间的既有缺口，与配体化学状态无关。

### 2. GUI 生命周期 / 进程（约 10 项）

`test_analysis_comparison_lifecycle_v0613.py`、`test_qt_vmd_box_preview_v0553.py`、`test_resume_dashboard_v0575.py`、`test_selected_residue_analysis_gui_v0601.py`。

涉及窗口关闭取消重试、VMD 预览去抖、外部续跑安全停止路由、假停止跳过。为独立 GUI 生命周期问题。

### 3. runner 检查点超时（1 项）

`test_runner_checkpoint.py::test_timeout_is_logged_with_partial_output`。

### 4. 日志 / 独立分析杂项（2 项）

`test_log_issue_completion_v0610.py`、`test_standalone_analysis_v055.py` 其余。

## 本轮已修复并验证（干净环境）

- 安全停止流式测试 `test_console_runner_stream_v0610.py::test_stream_stop_waits_without_force`：更新为进程后端契约，断言 SAFE 走 `request_safe_stop` 且不调用 `force_stop`。5 passed。
- V4 配体化学状态：resolver、缓存、续跑、诊断、GUI AUTO、状态连续性审计。相关回归 255 passed；md_restart 全系列 175 passed / 8 skipped。

## 未完成

- 上述 75 项失败为预先存在、跨多个子系统（尤其分析可信管线与 MDAnalysis 版本），需单独排期，未在本轮强行修改。
- 真实 ACPYPE（本机无 AmberTools/WSL）与 Windows 冻结包内 RDKit 未验证。

整体：LIGAND_CHEMICAL_STATE_CHAIN_BROKEN（V4 未宣称完成）；Windows frozen RDKit 未验证。
