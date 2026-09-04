# AutoGMX 0.5.89 修改文件清单

- `app/gui/main_window.py`：主窗口尺寸持久化；MD、分析与环境管理页面新增可拖拽、不可完全折叠且可记忆比例的状态—日志分隔条。
- `app/gui/install_wizard.py`：安装向导启用尺寸柄、窗口几何持久化及安装状态—日志分隔条。
- `app/gui/theme.py`：增加分隔条的边界、悬停和按下高亮样式。
- `tests/test_resume_dashboard_v0575.py`：覆盖主窗口尺寸柄、MD/分析/环境/安装分隔条、拖动提示及防完全折叠。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`、`PYTHON_COMPATIBILITY.md`、`MODIFICATION_NOTES.md`：更新操作说明。
- `version.py`、`pyproject.toml`、安装/打包元数据：版本更新至 0.5.89。

本次修改仅影响 Qt 界面布局和持久化的用户界面首选项，不改变 MD、分析、环境安装命令或科学结果。
