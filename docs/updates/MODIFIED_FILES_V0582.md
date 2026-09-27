# AutoGMX 0.5.82 修改文件清单

- `workflow/benchmark.py`
  - 区分 PASS、TIMEOUT 与 FAIL；只有实际启动的超时候选可作自动回退。
  - 新增续跑跳过记录，不覆盖原测速诊断报告。
- `workflow/simulation.py`
  - 已有生产 `.cpt` 时跳过测速；全新阶段安全回退时采用已启动组合，否则保留严格失败。
- `app/gui/main_window.py`
  - 显示 SKIPPED_RESUME/FALLBACK 原因；新项目默认 1000 步/组。
- `configs/default.yaml`
  - 默认测速从 2000 步/组缩短为 1000 步/组。
- `workflow/diagnostics.py`
  - 新增全部测速组合失败的 0.5.82 续跑说明。
- `tests/test_gromacs_benchmark_v0523.py`
  - 覆盖超时回退、全 fatal 拒绝、GPU update 不兼容时选择已启动组合、续跑跳过和旧报告保留。
- 版本元数据、手册和发布脚本更新至 0.5.82。

0.5.81 的 `-[no]append` 修复与 0.5.80 的跨版本 marker 迁移全部保留。
