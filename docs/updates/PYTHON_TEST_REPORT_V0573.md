# AutoGMX 0.5.73 Python 测试报告

- 日期：2026-07-29
- 命令：`.test-venv/Scripts/python.exe -m pytest -q`
- 结果：`848 passed, 12 subtests passed`
- 用时：61.25 秒

重点验证：旧拓扑注释/空白/格式差异可恢复；电荷、分子身份、GRO 坐标等科学差异继续拒绝；差异报告可定位第一处不一致。
