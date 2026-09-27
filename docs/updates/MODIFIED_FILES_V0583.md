# AutoGMX 0.5.83 修改文件清单

- `workflow/benchmark.py`
  - 删除固定 `-resetstep 400`，避免 GROMACS 2025.1 的 PME tuning fatal。
  - 增加测速协议版本并纳入 fingerprint。
- `workflow/progress.py`
  - 从 mdrun 日志解析 PP、PME、bonded、update 的实际 GPU/CPU 映射。
- `app/gui/main_window.py`
  - 在实时资源和阶段状态中显示实际任务映射，不再只显示目标卸载强度。
- `workflow/diagnostics.py`
  - 新增 PME tuning/resetstep 错误的 0.5.83 诊断。
- `tests/test_gromacs_benchmark_v0523.py`、`tests/test_progress.py`
  - 验证测速命令没有 resetstep、协议指纹更新及 GPU/CPU 任务摘要。
- 版本元数据、手册和发布脚本更新至 0.5.83。

0.5.82 的非阻断安全回退、0.5.81 的 `-[no]append` 解析和此前所有断点恢复规则全部保留。
