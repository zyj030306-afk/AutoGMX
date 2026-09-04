# AutoGMX 0.5.75 Python 测试报告

- 日期：2026-07-29
- Python：项目 `.test-venv` 测试解释器
- 聚焦命令：`.test-venv/Scripts/python.exe -m pytest -q tests/test_resume_dashboard_v0575.py tests/test_resume_recovery_v0571.py tests/test_gui_close_guard_v0570.py`
- 聚焦结果：`21 passed`；加入发布一致性检查后为 `24 passed`
- 完整回归：按 127 个 `tests/test_*.py` 文件的排序分为 4 个隔离批次执行，结果依次为 `192 passed`、`204 passed`、`194 passed`、`264 passed, 12 subtests passed`
- 汇总结果：`854 passed, 12 subtests passed`

一次性完整命令在桌面终端的单次运行时限内未完成，因此使用等价的无重叠全文件分片；每个测试文件恰好执行一次，无失败和跳过。重点验证阶段感知拓扑恢复、首页续跑跳页、CPU/内存/GPU/显存遥测、安全停止、窗口关闭保护，以及既有安装、MD、分析和打包逻辑。
