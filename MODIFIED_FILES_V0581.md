# AutoGMX 0.5.81 修改文件清单

- `workflow/state_machine/capabilities.py`
  - 识别 GROMACS 官方帮助中的普通参数与 `-[no]布尔参数` 写法。
- `workflow/diagnostics.py`
  - 新增 `-[no]append` 误判的升级和检查点保护说明。
- `tests/test_md_state_machine_v0541.py`
  - 使用接近真实 GROMACS 2025 帮助的 `-cpi`、`-[no]append` 片段验证解析。
- `tests/test_resource_control_v0517.py`
  - 验证续跑命令包含 `-cpi <checkpoint> -append`。
- `workflow/simulation.py` 的严格续跑策略保持不变：只有 `cpi` 和 `append` 均确认支持时才从 `.cpt` 追加。
- 版本元数据、手册和发布脚本更新至 0.5.81。

0.5.80 的跨版本 marker 哈希迁移和此前所有受限 EM、拓扑、离子阶段恢复规则全部保留。
