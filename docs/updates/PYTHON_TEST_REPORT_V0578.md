# AutoGMX 0.5.78 回归测试报告

- 日期：2026-07-29
- 触发错误：同一受保护原子在 pre-ion GRO 中为 `(290, MET, N)`，在 ionized GRO 中为 `(1, MET, N)`。
- 根因：0.5.77 错误地把 GRO 残基编号 `resid` 当作跨 GROMACS 写出过程稳定的分子身份。

## 修复后的科学判据

- 允许：仅 GRO 残基序号重新开始、压缩或变化。
- 必须相同：受保护原子的顺序、残基名、原子名和三维坐标。
- 必须相同：模拟盒矢量和非水/非简单离子组成。
- 必须一致：post-ion 拓扑动态分子数量；重复 `[ molecules ]` 行仍被拒绝。
- 验证失败时仍不会重跑 `solvate` 或 `genion`，旧文件保持不变。

## 自动测试

- 定向恢复、诊断和离子校验：35 项通过。
- 完整 Pytest：`863 passed, 12 subtests passed`。
- Pyflakes：0 项。
- Python `compileall`：通过。
- UTF-8、JSON、YAML、TOML 和 PowerShell AST：通过。
- 发布 ZIP 内容、路径安全性和 SHA256：通过。
