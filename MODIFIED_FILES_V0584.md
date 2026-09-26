# AutoGMX 0.5.84 修改文件清单

## 运行进度

- `workflow/progress.py`
  - 有界读取 GROMACS 增长日志时容忍 Windows 瞬时文件锁。
  - 同一运行阶段出现一次不可读采样时保留上一条单调进度和 GPU 映射。
- `app/gui/main_window.py`
  - 主 MD 监控页和首页续跑页缓存最后有效进度。
  - 文件正在写入时显示自动重试提示，不再暴露 `Permission denied`。
- `tests/test_progress.py`
  - 覆盖三类日志读取锁、单调进度保留及非文件配置错误不被吞掉。

## 发布与文档

- `version.py`、`pyproject.toml`、包版本回退、安装器定义与 Docker 标签更新至 0.5.84。
- `README.md`、`USER_GUIDE.md`、`MD_WORKFLOW_GUIDE.md`、`INSTALLATION.md`、`PYTHON_COMPATIBILITY.md` 和 `MODIFICATION_NOTES.md` 更新。
- `packaging/build_release_archives.py` 与打包测试纳入本清单和 0.5.84 测试报告。

未修改 GROMACS 正式运行参数、GPU 卸载策略、已有 `.cpt` 或用户项目结果。
