# AutoGMX 0.5.86 修改文件清单

- `app/gui/main_window.py`：确认 CUDA 构建时默认勾选 CUDA Graphs 短测候选；工具提示说明实测选择和失败回退。
- `tests/test_gui_safe_defaults_v0546.py`：覆盖 CUDA/非 CUDA 两种默认状态。
- `tests/test_gromacs_benchmark_v0523.py`：验证 CUDA Graphs 候选具有 GPU-resident 映射和 `GMX_CUDA_GRAPH=1` 环境。
- 版本、安装器定义、README、操作手册、MD 手册、兼容性与发布脚本更新至 0.5.86。

CUDA Graphs 仍由 ns/day 排名决定是否用于正式 MD，没有改变 TPR 科学参数或已有断点策略。
