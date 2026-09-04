# AutoGMX 0.5.85 修改文件清单

## GPU 与总吞吐自动调优

- `workflow/resource_control.py`：显式 PP/PME/bonded/update 放置及可选 CUDA Graphs 环境。
- `workflow/benchmark.py`：最多 8 个单任务候选、双任务合计 ns/day 探针、5% 采用阈值、JSON/CSV/Markdown 报告。
- `workflow/runner.py`：并发任务的命令 JSONL 写入锁。
- `workflow/simulation.py`：阶段优先准备、最多两个独立生产重复并发、逐重复 QC/检查点和失败保留。
- `workflow/config.py`、`configs/default.yaml`、`workflow/md_planning.py`：新增目标、并发上限、任务映射和 CUDA Graphs 配置/计划记录。
- `app/gui/main_window.py`：测速目标、并发上限、实验候选和选中结果显示。

## 测试与发布

- `tests/test_parallel_production_v0585.py`：并发重叠、失败保留 `.cpt`、并发边界。
- `tests/test_gpu_autotuning_v0585.py`：默认配置、GUI、计划和阶段顺序连接。
- 扩展 benchmark、资源控制、配置和诊断回归。
- 文档、版本、安装器定义和发布脚本更新至 0.5.85。

没有改变 TPR 中的科学参数、力场、时间步长、温压耦合、输出间隔或模拟时长。
