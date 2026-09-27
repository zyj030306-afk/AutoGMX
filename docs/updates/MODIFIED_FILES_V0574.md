# AutoGMX 0.5.74 修改文件清单

- `workflow/pipeline.py`
  - 从 topology metadata 收集当前分子离子、共溶剂及显式缓冲液 moleculetype。
  - 根 topol.top 的 `[ molecules ]` 比较忽略后期 SOL、标准离子和当前动态溶液组分数量。
  - 蛋白、配体及未知分子的数量仍严格比较。
  - 差异报告在序列长度不同时同时输出额外语句。
- `tests/test_resume_recovery_v0571.py`
  - NH4/SOL/NA/CL 后期数量差异可恢复。
  - Protein 数量变化继续拒绝。
- 文档、版本、安装器和打包元数据更新至 0.5.74。

该修复依据用户 v0.5.73 的 `topology_recovery_diff.json`：实际根拓扑 26 条、重建 23 条，而所有 ITP/GRO/JSON 已通过科学语义检查。
