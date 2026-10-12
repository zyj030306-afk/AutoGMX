# v0.6.32 PCA/XVG Axis Semantics — 源码验证

日期：2026-10-03。已批准[设计](2026-10-03-pca-axis-semantics-design.md)，按[计划](2026-10-03-pca-axis-semantics-plan.md)就地实施，不覆盖既有 dirty worktree。

## 已实施

plotting.py 增加共享标签识别与轴诊断，PCA 独立消费者视图；scientific_report.py 使用同一语义；scientific_validation.py 保留数值失败并拒绝矛盾轴证据；energy_landscape.py 和 FEL 绘图保持真实时间约束。新增 test_xvg_axis_semantics.py。version.py / pyproject / installer 元数据 / runtime compatibility generation 同步为 0.6.32，README 与集中更新说明区同步。

仅裸序数 “second eigenvector” 不视为秒；明确 Time、单位 fs/ps/ns/us/μs/µs/ms、seconds、(s)/(second) 仍严格验证。两列 PCA 缺头不造时间，三列必须检查时间；双文件 FEL 要求两条时间轴匹配。NaN/Inf、错误行、低置信度、缓存隔离和冻结依赖链保持门禁。

## 验证记录

- RED：旧代码下初始 33 测试有 21 failed / 12 passed，复现真实 PC1/PC2 误判。
- 首轮 GREEN：33 passed；补强后 53 passed（14.50 s）。
- 初轮广回归：311 passed / 0 failed / 72 warnings，667.74 s。覆盖解析、PCA/FEL、诊断/热力学、逐图报告、adapter、integrated/standalone 信任、comparison、复用和 V12 闭合。warnings 来自 MDAnalysis XTCReader 析构缺失 `_xdr`，不是测试失败。
- 补强双文件和两列显式坏时间之后的相关回归：82 passed / 0 failed，40.44 s。
- 最终补强与版本同步后的定向回归：382 passed / 0 failed / 2 skipped / 72 warnings，655.22 s（10 分 55 秒）。覆盖上述分析范围以及 release identity/versioning；两项跳过为 Windows 不适用的 POSIX 权限位保留测试。72 条警告仍为 MDAnalysis XTCReader 析构缺失 `_xdr`（pipeline 21 条、standalone 51 条），未归为测试通过的无警告结果。没有以旧版 4191 全量通过替代本版测试。

最终执行器为 `py -3.14 -m pytest`；JUnit 记录为仓库外 `../.pytest-pca-axis-release-final-20261003.xml`。`git diff --check`、修改的 Python 文件编译检查和 `packaging/versioning.py check` 均通过；本版更新文档的本地相对链接核验通过。

上述批次存在重叠，不合计为独立覆盖。JUnit 在仓库外 `.pytest-pca-axis-*-20261003.xml`，缓存也在仓库外；无发行归档重建。

## 真实文件的本地读-only核验

旧 v0.6.30 文件 SHA256 `6bade9737f802a340b1539f0633eb88443285217c77882c2d3209e76b0f75a59`；本次 v0.6.31 文件 SHA256 `e3ae44fbb0e7571b10dbc65e8da6b0f6b734bf327e3cf2e33b081cdc6554a8bf`。均有 3334 行、两列 PC1/PC2。修复源码：NON_TEMPORAL / NOT_APPLICABLE、analysis_warning 为空、sampled_conformations；不报告源推导时间范围，读取前后哈希一致。

原始依据：[GROMACS 2025.1 gmx anaeig](https://manual.gromacs.org/2025.1/onlinehelp/gmx-anaeig.html)，`-2d` 是两个特征向量上的投影，而非 `-proj` 时间序列。单元测试验证 basin/FEL 数组与同一坐标直接计算逐值相同；这不建立轨迹收敛或科学置信度。

## 审查结论与边界

自审补上 second/seconds 区分、双文件时间约束、显式坏时间 FEL 绘图、矛盾 NOT_APPLICABLE/duplicate 证据拒绝。所有修改只影响语义分类与已有门禁的适用，不改变源文件、采样、PBC、拟合或科学置信度阈值。

v0.6.31 真实任务已完成但 19 个结果非 SUCCESS，见[独立审计](REMOTE_ANALYSIS_V0631_RETEST_20261003.md)。轴修复尚未部署；PCA/DCCM 低置信度、SASA、hbond、动画登记与 GB 级元数据仍独立保留。不自动重写旧结果、不降低阈值、不启动 best.pdb MD。当前无 v0.6.32 全量/真实远程验证或发布包结论。
