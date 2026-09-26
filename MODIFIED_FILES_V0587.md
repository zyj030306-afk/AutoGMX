# AutoGMX 0.5.87 修改文件清单

- `app/gui/main_window.py`：新增独立正式/续跑 CUDA Graphs 复选框，CUDA 默认值、禁用逻辑、YAML 持久化、状态说明和 benchmark 显式值优先显示。
- `workflow/resource_control.py`：新增 `cuda_graphs_decision()`，统一检查 dynamics、CUDA、gpu-priority、全 GPU 任务、单 rank 与单 GPU。
- `workflow/simulation.py`：正式 MD/续跑读取持久化值，结合 GROMACS 能力报告记录启用或安全回退原因；EM/平衡不变。
- `workflow/benchmark.py`：应用推荐参数时保留用户显式 `hardware.cuda_graphs`，现有候选测速保持不变。
- `tests/test_resource_control_v0517.py`：覆盖成功门槛、CPU/混合/多 rank/多 GPU、能力缺失、日志与 `.cpt` 续跑。
- `tests/test_gromacs_benchmark_v0523.py`：覆盖显式生产开关优先级。
- `tests/test_gui_safe_defaults_v0546.py`、`tests/test_gpu_autotuning_v0585.py`：覆盖 GUI 默认、置灰和非字面量持久化。
- 版本、说明、安装与发布文件更新至 0.5.87。

本次改动只影响 GROMACS 运行时 kernel 调度，不改 TPR、力场、积分、温压耦合、轨迹或数值结果。
