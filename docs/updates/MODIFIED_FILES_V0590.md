# AutoGMX 0.5.90 修改文件清单

- `workflow/progress.py`：解析 GROMACS `Performance: ns/day`，按 MD/NPT/NVT/Heating 优先级读取历史阶段吞吐，为续跑提供即时数字 ETA。
- `app/gui/main_window.py`：实时、benchmark、历史阶段、缓存四级 ETA；多重复吞吐换算；旧失败 benchmark 的明确状态说明。
- `tests/test_progress.py`：覆盖多 Performance 解析、历史阶段优先级和吞吐 ETA。
- `tests/test_resume_dashboard_v0575.py`：覆盖无 benchmark、无第二个实时 Step 时用 NPT 速度立即常显 ETA，以及旧失败报告提示。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`、`PYTHON_COMPATIBILITY.md`、`MODIFICATION_NOTES.md`：更新操作说明。
- `version.py`、`pyproject.toml`、安装/打包元数据：版本更新至 0.5.90。

本次修改只读取既有 GROMACS 日志并更新 GUI 估算，不改变 mdrun 参数、TPR、轨迹、检查点或数值结果。
