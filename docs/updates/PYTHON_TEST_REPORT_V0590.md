# AutoGMX 0.5.90 回归测试报告

- 日期：2026-07-30
- 目标：让旧项目生产 MD 与 `.cpt` 续跑在 benchmark 无效、实时 Step 样本不足时仍常显数字 ETA。

## 验证范围

- 解析 GROMACS 最后一条有效 `Performance: ns/day`。
- 旧 MD 优先于 NPT/NVT；没有旧 MD 时使用已完成 NPT。
- 初次刷新只有一个 Step、无 benchmark 时立即显示数字 ETA。
- 有效 ETA 在日志锁定或 Step 未变化时继续保留。
- 旧 benchmark 无 `best` 时显示历史速度回退说明，不误报无法读取。

## 自动测试

- ETA/GUI 定向测试：23 项通过。
- 全树 `compileall` 与 Pyflakes：通过。
- 非 Qt 回归：816 项及 12 个子测试通过。
- 16 个 Qt 测试文件分别独立运行：95 项通过。
- 合计：911 项及 12 个子测试通过。
- 发布 ZIP：SHA256、重复条目、路径穿越、CRC、版本与必要文件检查通过。
