# AutoGMX 0.5.78 修改文件清单

- `workflow/system_builder.py`
  - 修正旧离子体系恢复校验：GRO `resid` 允许由 GROMACS 合法重新编号。
  - 继续严格核对受保护原子的顺序、残基名、原子名和三维坐标。
  - 继续严格核对盒矢量、动态分子数量与重复 `[ molecules ]` 行。
- `tests/test_molecular_ion_system_v053.py`
  - 新增 `MET 290 → MET 1` 残基重新编号回归测试。
  - 保留原子坐标被移动、拓扑分子行重复时必须失败的测试。
- `workflow/diagnostics.py`
  - 恢复建议升级到 AutoGMX 0.5.78。
- 版本、安装文档、用户手册和发布元数据统一更新至 0.5.78。

0.5.77 的拓扑快照恢复、原子级保护校验和 Qt worker 生命周期修复全部保留。
