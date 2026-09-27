# AutoGMX 0.5.88 修改文件清单

- `app/gui/main_window.py`：ETA 固定双位置显示、有效值缓存、旧 benchmark 复用、续跑即时估算、布局可见性和资源行标点修复。
- `workflow/progress.py`：新增按剩余物理时间与持久化 `ns/day` 计算后备 ETA 的纯函数。
- `tests/test_progress.py`：覆盖吞吐后备估算、完成状态与无效输入。
- `tests/test_resume_dashboard_v0575.py`：覆盖 ETA 可见性、日志停顿时缓存、进度条显示和 `.cpt` 续跑复用旧测速报告。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`、`PYTHON_COMPATIBILITY.md`、`MODIFICATION_NOTES.md`：记录新行为和使用说明。
- `version.py`、`pyproject.toml`、安装/打包元数据：版本更新至 0.5.88。

本次修改只影响 GUI 监控与剩余时间估算，不改变 MDP、TPR、GROMACS 命令、轨迹、检查点或任何物理/数值结果。
