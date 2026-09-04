# AutoGMX 0.5.71 Python 测试报告

- 日期：2026-07-29
- 测试解释器：AutoGMX 项目 `.test-venv` 的 Python 3.12 运行时
- 命令：`.test-venv/Scripts/python.exe -m pytest -q`
- 结果：`843 passed, 12 subtests passed`
- 用时：61.46 秒（版本、文档和打包元数据同步后的最终完整回归）

## 重点覆盖

- 缺失检查点的输入转换、结构拆分和完整拓扑依赖树恢复。
- 修改输入、篡改拓扑或不完整输出时保护性停止。
- 旧版命令检查点跨版本/mtime 迁移。
- Heating、NVT、NPT、Production MD 的 TPR/CPT、`-cpi -append` 和无 CPT 保护。
- 逐重复分析、集合汇总、最终报告的输入指纹与旧标记升级。
- 建盒、磷酸盐/通用显式缓冲液、混合溶剂、分子离子及 genion 后体系一致性。
- 多项目目录扫描、重复消除、旧活动状态提示和 GUI 导入。

版本同步后另运行版本、语法和发布包检查；压缩包 SHA256 单独随包提供。
