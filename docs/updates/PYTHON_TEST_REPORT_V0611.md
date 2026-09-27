# AutoGMX 0.6.11 验证记录

日期：2026-09-08。

## 验证状态

| 范围 | 计划命令/检查 | 状态 | 实际结果 |
|---|---|---|---|
| Python 编译 | `python -m compileall -q analysis app workflow tests packaging` | PASS | exit 0 |
| 聚焦进度与生命周期回归 | `python -m pytest -q tests/test_progress.py tests/test_live_progress_v0611.py tests/test_live_progress_gui_v0611.py tests/test_resume_dashboard_v0575.py tests/test_md_restart_gui_v0609.py tests/test_stop_preflight_state_v0610.py tests/test_release_v0609.py tests/test_release_v0610.py tests/test_release_v0611.py` | PASS | 84 passed in 39.16 s |
| 完整源码树回归 | `python -m pytest -q --basetemp=.pytest-full-v0611-20260908-r2 --junitxml=.pytest-full-v0611-20260908-results-r2.xml` | LIMITATION | 1,981 passed, 13 skipped, 1 failed, 6 errors, 12 subtests passed in 647.96 s; 6 Tcl tests lack usable `init.tcl`, and one unrelated Qt VMD timing test failed in the full-suite run but passed alone |
| Qt VMD timing failure isolated retry | `python -m pytest -q tests/test_qt_vmd_box_preview_v0553.py::test_rapid_changes_publish_once_and_keep_one_process` | PASS | 1 passed in 4.05 s |
| Tcl VMD module isolated retry | `python -m pytest -q tests/test_vmd_residue_focus_v0599.py` | LIMITATION | 32 passed, 6 errors; bundled Python Tcl runtime still reports missing `init.tcl` |
| 源码包构建与清单验证 | `python packaging/build_release_archives.py --source-only --optimized-alias` | PASS | 版本 0.6.11；两个 ZIP 均通过构建器内部清单验证 |
| 独立解压专项回归 | 在全新解压目录运行进度、GUI 与发布契约测试 | PASS | 42 passed |
| ZIP/SHA-256 独立复核 | 比较两个 ZIP 哈希、清单、条目数及旁置 `.sha256` | PASS | 两个 ZIP 各 635 entries（634 manifest files），条目唯一，manifest version 0.6.11；旁置 `.sha256` 与 ZIP 字节哈希一致 |

## 证据规则

- 只有命令实际完成后，才会把对应 `PENDING` 行替换为观察到的通过数、跳过数、警告数、耗时或失败信息。
- 完整源码树与独立解压包的结果分别记录，不相互代替。
- 聚焦发布元数据测试不替代完整源代码回归、打包验证或真实 GROMACS 科学运行。
- 当前正在运行的远程旧实例未被热更新、停止或修改；本报告不声称 0.6.11 已在该生产任务中加载。
