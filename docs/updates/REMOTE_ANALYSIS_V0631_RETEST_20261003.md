# v0.6.31 真实远程复测与发布审计

日期：2026-10-03。此报告是 v0.6.31 已发布归档的真实运行证据，不是当前 v0.6.32 轴修复的远程验证。

## 运行身份与完成证据

UU 远程 DESKTOP-BEHPHH3，GUI 明示 AutoGMX v0.6.31 / 已完成 / 100%，耗时 00:54:24。GROMACS 2025.1 CUDA，完整 md 数据集，无外部 NDX。15 项分析、全区间、12 线程、heavy cap 5000（实际 3334 均匀帧）、动画 180 帧/20 fps 不变；L01/L02 同时纳入。未安全停止、重启或缩减参数。

- 原输出：`F:\gromacsWin\autogmx\1\20261003\v0631-retest-1750\01_md-8dafae33`。
- 原输入：`F:\gromacsWin\autogmx\1\20260902\wt\09_md`。
- 原日志：05:54:11 进入 97% 报告阶段；06:00:57 记录 100% 完成；06:09:01 GUI 工作线程结束，302 图表、41 CSV、6 警告。时间来自文件，界面耗时另行记录，二者不假定相同。
- 通过 UU 仅传入日志、report、tables、manifest、control、sampling 及二维 PCA 文件；远端原始文件保持不变。

## 已核验的发布证据

manifest 为 revision 1 / `analysis_complete`，run_id `82e29945c3f1777cbdcbc20e2ea2199f435e68a52769786e6e3a6d5e394e19ad`，execution_id `e42ec541-9e00-4953-a5e5-810ef4a41af2`。

使用项目 canonical digest 与 frozen loader 校验不可变快照：

| 证据 | 摘要 | 结果 |
| --- | --- | --- |
| run 快照 | `239c0afed95ad55a734ea531c967aadbae47b262885ff3edb16d058b9c516504` | 匹配 manifest |
| results 快照 | `091342354bffa15592554081abc04f65acb0388c35c51360c1bb448af8e46409` | 匹配 manifest |
| result_set_digest | `03ff16a4abdf875068637068da5f7dc88fde56f628c21df54bb2a9dbddfa941e` | loader / manifest / report / trace 一致 |

report 的 MD/HTML/PDF/trace/report_manifest 共 5 文件逐字节 SHA256 和长度匹配 artifact manifest。trace 共 45 结果；非 SUCCESS/WARNING 的科学解释全部被抑制。另有 45 个 manifest 登记路径（数值、矩阵、summary 等）未下载，**没有宣称全量 artifact 内容校验或原始轨迹科学有效性**。summary 的存在与体积已在 UU 文件清单观察，但其 JSON 内容、mirror/cache/恢复可用性未审计。

## 冻结结果与未闭合问题

45 结果：26 SUCCESS、11 SUSPECT、5 INVALID、2 BLOCKED、1 FAILED。报告统计与冻结快照一致。

| 类别 | 真实状态 | 仍需处理 |
| --- | --- | --- |
| PCA projection | INVALID（虚假 NON_MONOTONIC_TIME_AXIS） | 两列轴误判由 v0.6.32 本地修复；尚未远程重跑 |
| PCA basis/eigenvalues、DCCM | 3 SUSPECT | PCA_LOW_CONFIDENCE；不能随轴修复消除 |
| FEL / basins | 2 BLOCKED | 保留上游信任与置信度阻断 |
| SASA complex 系列 | 4 INVALID | SASA_SURFACE_GEOMETRY_INVALID |
| SASA 两个 isolated ligands | 2 SUSPECT | missing/guessed VdW radii |
| hbond count/angle/distance × 两个配体 | 6 SUSPECT | HBOND_BACKEND_SEMANTICS_WARNING，TPR 化学/后端语义需审计 |
| trajectory_animation | FAILED | RESULT_NOT_RECORDED；不能据此认定视频没有生成 |

本次新 PCA 文件 3334 行、2 列，头部明确 PC1/PC2（nm）；SHA256 `e3ae44fbb0e7571b10dbc65e8da6b0f6b734bf327e3cf2e33b081cdc6554a8bf`。在本地修复源码读取后为 NON_TEMPORAL / NOT_APPLICABLE，无轴告警、无伪造时间，字节不变。没有覆写远端冻结状态。

## 新发现与后续边界

UU 清单显示 plan 1.26 GB、summary 1.81 GB；下载的不可变结果快照 80,587,047 字节。GB 级元数据可能影响末阶段性能，但体积本身不能证明根因；本轮未下载两个大型 JSON，也未删除/压缩/更改证据合约。应独立诊断重复载荷与发布耗时。

快照内已确认一处放大：4 个配体 RMSD/RMSF 结果各约 1990 万 JSON 字符。L01 拟合 RMSD 的 `selections.ligand_temporal_risk_evidence` 已成为约 496.6 万字符的字符串，展开到 caption 和 figure_metadata，再在 `figure_analysis` / `figure_analyses_by_source` 双份保存。这是快照体积的直接证据，尚不能归因整个 plan/summary 或运行耗时；修复需另行保证原科学证据与身份不丢失。

v0.6.31 源码 ZIP SHA256 `09d3c37fa072eae1a10f2d543269e0b41902386f43b5649e7d67b2f9efb0d33b`，Linux TAR.GZ `597566d66cc97689044b8914570ea22ec982cab45d34c4a5359d829758e5ff31`；本轮复算不变。无提交/推送、新包重建、新软件上传或新版本远程启动。best.pdb MD 未启动；不能把本次 WT 分析等同于 P450/heme 新模拟验证。
