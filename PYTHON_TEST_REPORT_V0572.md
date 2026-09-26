# AutoGMX 0.5.72 Python 测试报告

- 日期：2026-07-29
- 命令：`.test-venv/Scripts/python.exe -m pytest -q`
- 结果：`845 passed, 12 subtests passed`
- 用时：68.05 秒

## 本次新增回归

1. 旧版组件 PDB 仅 `REMARK 950` 标题不同：恢复成功，原文件字节保持不变。
2. 旧标题不同且任一 ATOM 坐标改变：恢复被拒绝，原文件保持不变。
3. v0.5.71 的输入、拓扑、建系、CPT、分析、报告和多项目扫描回归全部继续通过。
