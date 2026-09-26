# AutoGMX 0.6.11 修改记录

## 实时进度读取与 ETA

- `workflow/progress.py`：新增状态化、有界、同句柄的 GROMACS 日志读取；传播活动日志状态，保持进度单调；提供只由可信前进样本驱动的固定期限 ETA 与统一诊断文字。
- `app/gui/main_window.py`：项目运行页和首页续跑页共用实时 ETA/新鲜度状态，在任务边界重置跟踪器，不再把 benchmark 或历史阶段速度显示为活动生产 MD 的实时 ETA。
- `tests/test_live_progress_v0611.py`：覆盖约 19 MiB 追加日志、cuFFT/重启文字、共享冲突重试、部分写入、状态传播、单调协调、ETA 过期和恢复。
- `tests/test_live_progress_gui_v0611.py`：覆盖两个 GUI 入口的校准、固定完成期限、60 秒过期和恢复。
- `tests/test_progress.py`、`tests/test_resume_dashboard_v0575.py`：保留旧解析接口兼容，并更新不再适用的历史/benchmark 实时 ETA 契约。

## 发布身份与证据

- `version.py`、`app/__init__.py`、`workflow/__init__.py`、`pyproject.toml`：统一版本为 0.6.11。
- `packaging/installer.iss`、`packaging/installer.nsi`：同步 Windows 安装器的默认版本及构建示例。
- `packaging/build_release_archives.py`：把本版修改记录与测试报告加入源码发布清单。
- `tests/test_release_v0610.py`：保留 0.6.10 控制台历史发布契约，不再拥有当前版本断言。
- `tests/test_release_v0611.py`：校验当前版本、安装器元数据和实时进度发布证据进入完整源码包。
- `README.md`、`MODIFICATION_NOTES.md`、`docs/releases/v0.6.11.md`、`PYTHON_TEST_REPORT_V0611.md`：记录用户可见行为、部署边界和待完成验证。

## 安全边界

本版监控代码只读生产证据。开发与测试不停止、不重启、不覆盖远程正在运行的 MD，也不修改其 `.log`、`.cpt`、`.xtc`、`.edr`、`.tpr` 或项目配置。完整测试、打包和独立解压验证结果在实际完成前保持 `PENDING`。
