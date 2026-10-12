# AutoGMX：Python + GROMACS 自动分子动力学工作流

> 新增完整安装层：系统/硬件/网络检测、私有 Micromamba 环境、自动 GROMACS、WSL2/Docker/源码模式、SHA256 校验、断点续传、离线包、PySide6 安装向导和安装自检；安装后自动创建桌面/开始菜单可点击快捷方式、Windows「添加或删除程序」卸载入口，以及统一错误日志 `<运行环境>/logs/autogmx.log`。第一次使用请看 [全程可视化操作手册](USER_GUIDE.md)；命令行全流程与照抄可跑的实例见 [MD 全流程详细操作手册](MD_WORKFLOW_GUIDE.md)；安装原理和命令行细节见 [INSTALLATION.md](INSTALLATION.md)。

> 当前源码版本为 **0.6.34**（未发行候选）。截至 2026-10-10 Task 2 文档快照，I1 列表索引别名保护修复已获 Task 1 独立规格 PASS / 质量 APPROVED（0 Critical、0 Important、3 Minor），**最终整合复审待完成**；后续独立结论见本机 `D:\autogmx\tmp\sdd\2026-10-10-i1-pointer-protection\final-integration-review.md`。新 RED 01：53 failed / 16 passed / 19 deselected / 11.80 s（含一项后来修正的控制测试断言）；RED 02：52 failed / 17 passed / 19 deselected / 10.26 s；二者 exit 1、无 warnings/skips/xfails。新 focused：119 passed / 20.03 s / exit 0，无 warnings/skips/xfails；17 文件 covering：524 passed / 3 Windows symlink 权限 skips / 157 未抑制 XTCReader warnings / 585.92 s / exit 0，无 failures/xfails/subtests。三项 Minor 是 reader 清理告警、独立日志的 172 TPR CRITICAL 加 1 netCDF4 warning、4 条 Git LF-to-CRLF 提示，继续单独跟踪；M1 fixture/JUnit 债务未豁免。此前独立复审的 **I2–I6 ADDRESSED / I1 NOT ADDRESSED（5/6）**与别名诊断 1 failed / 0.83 s / exit 1 保留为修复前历史。既有 v0.6.33 UU 仍为 45 项：27 SUCCESS / 12 SUSPECT / 4 INVALID / 2 BLOCKED，18 项解释抑制；科学数值、身份及 digest 未变。旧 43 项派生校验、52 页 PDF 视觉 PASS、97-pass 定向和 556-pass 覆盖均为本次 I1 修复前证据；本次仅重核原文件/PDF 哈希，没有重新渲染。原全量 4722 passed / 2 failed / 46 skipped / 2 xfailed / 220 warnings / 12 subtests / 1986.97 s、旧 533 passed / 3 skipped / 162 warnings / 923.85 s、fixture-only 的 5 passed / 1 warning / 7.08 s 和 121 passed / 13 warnings / 21.89 s、版本/打包契约 186 passed / 7 skipped / 118.71 s 均保留且不相加，不宣称 all-full GREEN。只读版本检查仍为 0.6.34；29 份历史说明与五处 live 身份不变。未提交、打包、推送或执行新的 UU/GROMACS/Linux/HPC/远程 GUI 运行；源码闭合与部署验证分开。详见[更新说明索引](docs/updates/README.md)、[本版记录](docs/updates/v0.6.34.md)及[I1 设计](docs/updates/2026-10-10-i1-list-pointer-protection-design.md)和[计划](docs/updates/2026-10-10-i1-list-pointer-protection-plan.md)。

## Release version synchronization

正式发行前先准备匹配的发布记录，再按以下顺序执行：

```text
python packaging/versioning.py set 0.6.34
python packaging/versioning.py check
python packaging/build_release_archives.py --source-only --output-dir D:\autogmx\releases\v0.6.34
python packaging/build_server_release.py --linux-only --output-dir D:\autogmx\releases\v0.6.34 --release-version 0.6.34
```

版本契约测试仍检查通用 `dist/v0.6.34` 命令文本；本机实际生成请使用上面的 `D:\autogmx\releases` 路径，避免把新归档写回 C:。本次未执行打包命令。
`python packaging/build_server_release.py --linux-only --output-dir dist/v0.6.34 --release-version 0.6.34`

无参数/普通构建只读并执行一致性检查，不会修改元数据。`versioning.py set X.Y.Z` 与正式构建入口的显式发行标志（例如 `--release-version X.Y.Z`）都是操作员授权的同步路径，并使用同一事务；显式发行标志会在下游构建和工具链检查之前同步元数据。若之后的构建或工具链步骤失败，不会回滚已经成功的元数据同步。正式打包前必须存在匹配版本的发布记录；没有命令会推断或自动递增版本。发行构建发现版本漂移时会 fail closed（停止且不发布不一致产物），历史发布记录保持不可变。

Windows 成对发行可直接双击 `Build-AutoGMX-Releases.bat`；无参数时保留现有的当前版本路径，也可将显式版本通过 `-ReleaseVersion 0.6.34` 传入，包装器会原样交给 Python 发行入口。源码测试、源码 ZIP、Linux TAR.GZ 和真实远程复测分别记录，不互相替代。

## 0.6.34 Analysis Narrative, Metadata and Diagnostics Closure（Task 2 快照：待最终整合复审，未发行）

- 报告正文从冻结 canonical statistics 与来源绑定元数据生成中文解读；RMSD 保留真实持续漂移限制，PCA 保留 LOW、实际 cosine content 诊断和阻断依赖。非时间/n=1 不添加时间统计或稳定性断言；成功但无一维统计的矩阵/动画只展示冻结证据。
- PDF 支持无 PNG 的可读正文；GUI 保留现有报告入口，新增失败详情完整流转。SASA 无效证据保留，无法读取 TPR 元素继续视为未知，现代氢键回退保持 SUSPECT。
- I1 修复按成功遍历记录真实保护路径，保留已接受的列表/tuple 索引别名、Mapping `01`/`1` 区别与引用身份；69 个新增案例在 focused/covering 中通过，Task 1 独立接受。非 JSON 值与错误引用继续严格拒绝。大型流式 JSON 降低峰值内存，但实测更慢；重复样例存储节省 33.3%，不宣称普遍提速。
- [本版记录](docs/updates/v0.6.34.md)分别列出源码批次、既有 UU 派生渲染与未执行的新远端运行；设计和计划见[索引](docs/updates/README.md)。

## 0.6.33 P0 Stop/Checkpoint and Publication Transaction Closure（历史版本）

- stop/checkpoint 状态机在 dispatcher 完成后判定终态，publication transaction 对关键输出覆盖失败回滚；保持 fail closed 与历史证据。
- 动画结果只登记当前生成器确认的非空输出；非时间数据不携带 ACF/ESS/CI；重复大型科学元数据使用带 SHA-256 的 canonical reference，读者遇到引用损坏即拒绝。
- 验证批次与限制见[本版记录](docs/updates/v0.6.33.md)；源码通过不等于真实 GROMACS/Linux/HPC、远程 GUI 或科学 runtime 通过。

## 0.6.32 PCA/XVG Axis Semantics Closure（历史版本）

- 解析、报告、数值 validator 共享 TIME / NON_TEMPORAL / IMPLICIT_TIME 语义；空间坐标与索引不误报时间倒退。
- 无标签两列 PCA 不生成时间；三列严格校验时间。NaN/Inf、参差列、错误行、低置信度与依赖阻断保留；原始数值、采样、拟合和 PBC 不变。
- 本地源码验证与 v0.6.31 远程证据分开记录。已发布的 v0.6.31 源码和 Linux 包保持不变；本版尚未打包、上传或远程运行。
- 详见[本版记录](docs/updates/v0.6.32.md)与[验证报告](docs/updates/PCA_XVG_AXIS_V0632_REPORT.md)。

## 0.6.31 Analysis Publication Closure（历史版本）

- 当版修复后全量：4191 通过、0 失败、34 跳过、2 个预期失败。首次全量发现的安全停止竞态已于 2026-10-03 经批准修复；失败历史保留，源码 ZIP / Linux TAR.GZ 已生成并核验。随后真实远程完成，见[审计](docs/updates/REMOTE_ANALYSIS_V0631_RETEST_20261003.md)。
- 显式元数据边界只将文本 PathLike 转为原路径字符串；未知对象、非字符串键、集合、bytes 和非有限数继续拒绝，冻结结果与全局 writer 不放宽。
- realized definition、最终 plan/summary、manifest、mirror 和 cache 的异常覆盖发布回滚，数值命令检查点保留；GUI 失败写入 `logs/analysis_traceback.log`。
- modern gyrate 传入本次 `index.ndx`；总能量按 EDR 名称 `Total-Energy` 提取，不硬编码菜单序号、不拼接替代值。轨迹采样、PBC、SASA 和 P450 科学参数不变。
- 流式停止在已退出子进程的 dispatcher 完成后再判定 checkpoint 与终态；缺失、空和不可读 checkpoint 仍拒绝，信号失败/安全等待超时不自动 force。
- 详见[本版记录](docs/updates/v0.6.31.md)及[验证报告](docs/updates/ANALYSIS_PUBLICATION_V0631_REPORT.md)。SASA/PCA/DCCM/动画的剩余真实问题仍单列。

## 0.6.30 Windows Report Metadata Serialization（历史版本）

- 报告发布前递归将 PathLike 元数据规范化为字符串，避免 WindowsPath 在最后阶段阻断 MD/HTML/PDF 报告；冻结结果仍由严格 JSON 合约校验。
- 新增 WindowsPath 回归测试；分析命令、轨迹采样、PBC/SASA、P450/heme 和科学数值实现不变。
- 详见[本版记录](docs/updates/v0.6.30.md)。

## 0.6.29 Native Analysis Input Admission（历史版本）

- 距离 `.sel` 和能力探测 JSON 在可信生成/缓存校验处显式登记，登记比对预期或实际解析的精确字节；不按扩展名自动接纳外来文件。
- 执行与续分析都独立校验 `-sf`；保持拓扑/索引父来源、当前运行目录范围和文件变化拒绝。数值命令参数、PBC/SASA/采样和 P450 参数不变。
- 详见[本版记录](docs/updates/v0.6.29.md)及[验证报告](docs/updates/NATIVE_INPUT_ADMISSION_V0629_REPORT.md)。旧失败日志、输入与检查点保留，MD 参数审核与新模拟另行确认。

## 0.6.28 Dataset Binding / External Input Provenance V17.2.1（历史版本）

- 三个同名数据集的 GUI→输入→计划→首条源命令追踪仍绑定 WT，错绑问题未复现；保留 dataset-ID 选择模型，仅增加诊断与断言。
- 来源允许位于输出目录之外，派生产物仍严格限制在当前运行目录；输入变化、错绑、缺失和外来轨迹停止发布可信结果。RunProvenance schema 3 增加 EDR/用户 NDX，继续读取 schemas 1/2。
- 分析命令检查点使用精确内容身份，并复用同会话的强哈希证据；源 GRO 变化使集成缓存失效。数值、PBC、SASA、P450 和重型采样保持不变。详见[本版记录](docs/updates/v0.6.28.md)及[回归报告](docs/updates/V17_2_1_REGRESSION_REPORT.md)。本版发行包未生成，真实 GROMACS/跨盘 IO/5+ GiB 性能尚待验证。

## 0.6.27 Trajectory Capability V17（历史版本）

- 所选时间区间实际只有一帧时，GUI 提示静态构象；RMSF、PCA、DCCM、聚类、FEL、动画和自参考 RMSD 在执行前标为不适用，SASA、Rg、距离、接触等静态指标继续。
- 单点图显示标记和 `n=1`，报告不再用单点作时间波动、趋势或收敛性结论；快照值不会与轨迹均值自动作定量比较。
- 同版还包含滚轮安全参数控件、可核验的跨会话续分析和跨目录科学输入来源修复。详见[发布记录](docs/updates/v0.6.27.md)、[详细说明](docs/updates/RELEASE_NOTES_v0.6.27.md)及[V17 验证报告](docs/updates/TRAJECTORY_CAPABILITY_V17_REPORT.md)。真实 GROMACS/用户 EM 输入仍需实测。

## 0.6.26 Analysis Closure V15（历史版本）

- 修复 PCA、DCCM 和聚类等重型命令的实际 `-f` 轨迹来源记录；DCCM 可在关闭 PCA 时独立运行，聚类只将测得的抽帧数称为实际帧数。
- 新命令检查点保留原始输出和警告；旧检查点仍可用于崩溃恢复，但缺少诊断的 SASA 结果标为 `SUSPECT`。SASA 长时间科学验证提供可取消的分阶段进度。
- 减少每帧重复的全系统坐标转换和非相关拓扑键遍历；不改科学公式、阈值或 GROMACS 命令族。真实 8 GB XTC/GROMACS/HPC 性能仍待用户实测。详见[发布记录](docs/updates/v0.6.26.md)、[详细说明](docs/updates/RELEASE_NOTES_v0.6.26.md)和[验证报告](docs/updates/ANALYSIS_CLOSURE_V15_REPORT.md)。

## 0.6.25 Analysis Scientific Intermediate Reuse V14.2 + SASA Validation V14.3（历史版本）

- 修复 `max_analysis_frames` 的重型轨迹物化：完整 PBC 重建与拟合后，按 canonical stride 对 PCA、聚类、DCCM 的输入抽帧；FEL 由 PCA 投影派生。`mdmat` 和其他指标不被偷偷切换到该轨迹。真实 GROMACS/HPC 验证仍需用户执行；详见 [0.6.25 发布记录](docs/updates/v0.6.25.md)、[V14 报告](docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md)和[详细更新说明](docs/updates/RELEASE_NOTES_v0.6.25.md)。
- SASA 复杂体系输出共享同一科学身份下的公共几何验证，但各输出仍独立检查成员、命令与结果；修复 VdW 可疑状态被覆盖，并为长时间验证增加进度与取消轮询。源码证据、工作量计数和真实运行清单见 [V14.3 SASA 报告](docs/updates/SASA_VALIDATION_REUSE_V14_REPORT.md)。
- 本版对精确哈希、检查点指纹、轨迹证据、SASA 空间验证、RMSD 拟合、component-whole、NDX/XVG 和 FEL 表面做运行内安全复用；不会因此更改科学定义或降低默认帧数。源码及归档门禁实测值见[更新索引](docs/updates/README.md)。

## 0.6.24 GUI Contract Closure V13（历史版本）

- 补齐单输入/批量输出目录提示、Standalone RMSD 参考模式冻结与传递、比较自动关闭状态及手动触发；修正 Distance/Contacts/H-bond/RMSF 文案和执行预设双向同步。机器指标 ID 和科学算法保持不变；详见 [0.6.24 发布记录](docs/updates/v0.6.24.md)、[V13 报告](docs/updates/GUI_CONTRACT_V13_REPORT.md)及[详细更新说明](docs/updates/RELEASE_NOTES_v0.6.24.md)。
- 实际测试与归档门禁结果见[更新索引](docs/updates/README.md)；桌面逐项检查和真实 GROMACS 运行仍分别按清单人工验证，不从源码测试推断为通过。

## 0.6.23 Analysis Scientific Correctness V12

- 收紧 Analysis 的科学身份、来源追溯、单帧 SASA、比较兼容性和信任判定；详见 [0.6.23 发布记录](docs/updates/v0.6.23.md)及[详细更新说明](docs/updates/RELEASE_NOTES_v0.6.23.md)。
- 当时的完整源码测试为 **3,799 passed、33 skipped、0 failed**，源码 ZIP 与 Linux TAR.GZ 已核对；真实 GROMACS 2020.3/现代版本运行仍为 **NOT RUN**，Windows EXE 成对发行尚未完成。

## 0.6.22 Analysis Scientific Correctness V11

- 区分逐帧 SASA 空间组装和随时间的配体成像，加入多链受体锚点、Geometry 轨迹及配体位置可信度检查；详见 [0.6.22 发布记录](docs/updates/v0.6.22.md)。
- 修正后的源码验收以独立干净目录中的测试与归档核对为依据；真实 GROMACS 验证未运行。

## 0.6.21 Analysis Scientific Correctness V10

- 加入失败时保守停止的 SASA 空间组装、相对受体的配体成像，以及依据实际 NDX 成员确定的选择身份；详见 [0.6.21 发布记录](docs/updates/v0.6.21.md)。

## 0.6.20 Analysis Scientific Correctness V9

- 修复双科学轨迹、按指标区分的周期性边界处理、标准化 SASA 表面与科学身份；详见 [0.6.20 发布记录](docs/updates/v0.6.20.md)。

## 0.6.19 Analysis Scientific Correctness V8

- 强化 RMSD 容差来源、分析缓存身份、EDR 能量解析、PCA 可比性、GROMACS 命令参数记录和氢键语义信任；详见 [0.6.19 发布记录](docs/updates/v0.6.19.md)。

## 0.6.18 Analysis Scientific Correctness V7

- 补齐计划值与实际值定义、续跑、PCA/FEL、热力学、回转半径、接触、SASA、聚类及 Windows 发布事务的源码级缺口；详见 [0.6.18 发布记录](docs/updates/v0.6.18.md)。

## 0.6.17 P0 修复与 Linux/HPC 可移植执行包

- 修复多组分溶液规划、科学身份失效、崩溃恢复、孤儿任务接管、事务日志和 CPT 续跑门禁，并完善 P450/heme 结构语义；新增薄型 Linux/HPC 任务导出和目标端执行计划；详见 [0.6.17 发布记录](docs/updates/v0.6.17.md)。
- 源码及模拟环境测试通过；真实 GROMACS、Windows 及目标 HPC 工具链验证未运行。

## 0.6.16 源码包身份

- 同步版本身份并核对源码 ZIP 的清单、文件大小和 SHA-256；该次变更只发布源码包，未生成 Windows/Linux 平台归档；详见 [0.6.16 发布记录](docs/updates/v0.6.16.md)。

## 0.6.15 Windows 安全停止状态机

- 安全停止只有在所属进程退出且所需 checkpoint 有效后才成立；信号失败、超时及显式强制停止分别记录，保留既有项目续跑兼容性；详见 [0.6.15 发布记录](docs/updates/v0.6.15.md)。
- 真实 Windows 子进程信号测试通过，但真实 GROMACS checkpoint/续跑集成未验证。

## 0.6.14 来源优先的分析与比较

- 引入不可变分析结果、来源与产物清单、过期结果保护、可信结果比较及稳定的数据集配色；详见 [0.6.14 发布记录](docs/updates/v0.6.14.md)。
- 不声称已修复 PBC、测得结合自由能或完成真实 Windows/GROMACS 进程控制验证。

## 0.6.13 双平台发行与 Comparative Analysis

- 每个 AutoGMX 正式版本必须成对交付：`AutoGMX-Windows-v<version>.zip` 用于 Windows GUI/安装器，`AutoGMX-Linux-v<version>.tar.gz` 用于 Linux CLI/服务器/Slurm。
- 缺少任一压缩包或任一 SHA-256 文件时，该版本视为不完整；统一构建入口会在两个包都通过验证后才替换正式发行目录。
- “无任何外加盐”不再生成体相 NaCl/KCl 盐对；自动中和净电荷所需的最少离子仍独立有效，并在报告中分类显示。
- 双击 `Build-AutoGMX-Releases.bat` 可构建当前版本的完整 Windows/Linux 交付对。

## 0.6.12 历史章节：无体相盐

0.6.12 的无体相盐语义与发行记录保留在 [0.6.12 发布记录](docs/updates/v0.6.12.md)；0.6.13 双平台归档同样是历史记录。该历史阶段记录曾以 v0.6.28 为当前版本；当前版本见文档顶部及[更新索引](docs/updates/README.md)。

## 0.6.11 实时 MD 进度刷新

- 对持续增长的大型 GROMACS 日志使用同一文件句柄和最多 8 MiB 的有界尾部读取；区分日志缺失、短暂占用和尾部记录未写完整，不再把读取问题伪装成 Step 0。
- 运行页和首页续跑页共用同一套进度新鲜度与 ETA 逻辑：只用实际前进的生产期 Step 校准速度，完成时间在两次有效进度之间保持固定。
- 60 秒没有可信 Step 前进时清除数字 ETA，并显示“进度暂不可读，正在重新校准”；下一条有效进度出现后自动恢复。
- 完整源码包和 SHA-256 将在源代码全量测试、独立解压测试及清单复核完成后生成；验证状态见 [0.6.11 发布记录](docs/updates/v0.6.11.md) 和 [测试报告](docs/updates/PYTHON_TEST_REPORT_V0611.md)。
- 当前正在运行的远程 MD 不会被热更新、停止或改写。请等任务结束并关闭旧程序后，再从新的独立目录启动 0.6.11。

## 0.6.10 历史整合版

- 下载完整包：[AutoGMX-Source-v0.6.10.zip](https://github.com/zyj030306-afk/AutoGMX/blob/main/releases/v0.6.10/AutoGMX-Source-v0.6.10.zip)。包内已经包含文字换行修复，不需要再打补丁。
- [本版改动与验证记录](docs/updates/v0.6.10.md)；[SHA-256 校验文件](https://github.com/zyj030306-afk/AutoGMX/blob/main/releases/v0.6.10/AutoGMX-Source-v0.6.10.zip.sha256)。私有仓库下载需要登录授权账号。
- 独立项目控制台：GUI/CLI 共用白名单命令、实时输出、项目运行互斥和安全停止。
- 运行状态文字自动换行，长摘要可纵向滚动；安全停止／重新设置参数按钮保持可见，日志独立滚动。
- 保留可审计的 MD 重新设置参数、旧结果归档和 cuFFT 安全降级流程；不改变本次界面修复之前的科学参数及分析算法。
- 请在当前 MD 结束后关闭旧程序，再解压至独立目录使用；不要在运行期间覆盖程序或移动项目。

## 0.6.06 PDB 常见原子记录自动修复

- 预检在识别组分前修复项目内的 PDB 副本，不会覆盖用户原始结构。同一残基内重复原子标识、完全重复记录、altLoc 和可确定元素的非法原子名会按保守规则处理。
- 每次运行在 `01_structure/structure_repair.json` 和 `structure_repair.txt` 保存逐行审计证据；未知元素、多模型或不能可靠判断的化学问题仍会明确停止。
- 参数化与 MD 共用一次选择的项目输出目录；独立参数化结果位于 `parameterization/run_XXX`。

## 0.6.00 所选氨基酸相互作用分析

- 在“重点氨基酸观察”中通过表格勾选和手工表达式选择 1–50 个蛋白残基，两种输入取去重并集。新复选框“分析所选氨基酸之间的距离、接触和氢键”默认不勾选；少于两个残基时只禁用该可选项，单残基的原有分析仍可运行。
- 不勾选时仍只计算所选残基各自的重原子 RMSD、RMSF、质心位移以及可用的 φ、ψ、χ1–χ4 二面角。勾选后额外计算明确选择的蛋白残基之间的无序对；不会自动加入其他氨基酸、配体、水或离子，也不会默认分析所有氨基酸。
- 每个残基对在处理后的 PBC 校正轨迹上使用所有存储帧：输出质心距离、最小重原子距离、`≤ 0.45 nm` 接触状态，以及供体—受体距离 `≤ 0.35 nm` 且供体—氢—受体角 `≥ 150°` 的显式氢键。拓扑缺少显式成键氢时，氢键结果标记为“不可用”，而不是错误的零占有率。
- 结果位于 `analysis_standalone/selected_residues/interactions/`：`data/` 保存完整残基对时间序列、汇总和氢键明细，`plots/` 保存接触/氢键占有率热图、平均距离图及波动最大的前 20 个残基对时序图；20 对以内全部绘制。距离提供 nm、Å（`Å = nm × 10`）和双单位图。
- 这套数值分析不依赖 VMD。距离、接触和氢键是本次有限轨迹的描述性证据，单独使用不能证明结合、功能或稳定性；应结合重复模拟、其他界面指标及实验结果解释。

## 0.5.99 重点氨基酸 VMD 与定量变化分析

- “独立分析模块 → 完整轨迹与 VMD → 重点氨基酸观察”可在可搜索的拓扑残基表格中勾选，也可输入 `A:45,67-72; B:101`；手工结果与表格勾选取并集并同步。无链编号只在全体系唯一时接受；多链重号属于歧义，必须指定链，不会静默选中所有候选。一次最多选择 50 个残基。
- 链安全高亮只用于由同一 TPR 生成的处理后的轨迹；“直接用 VMD 打开原始轨迹”不保证原子顺序一致，因此不启用该功能。显示可选“蛋白仅显示选中残基（配体保留）”或“高亮选中残基，保留半透明蛋白背景”。“应用到当前 VMD”会实时更新本会话，不重载轨迹、不重启 VMD，也不重置当前帧、播放状态或视角。
- 参考构象默认第一帧，也可指定从 1 开始的帧编号或时间（ns）；时间映射到最近的真实帧，并列时取较早帧。分析输出每个残基的重原子 RMSD、质心位移、RMSF、主链 φ/ψ 和可用的侧链 χ1–χ4；缺失原子或不支持的非标准侧链角只产生局部警告。
- 距离 CSV 同时包含 nm 与 Å（`1 nm = 10 Å`），每类距离图同时生成 nm、Å 和严格联动的双单位版本。二面角图同时保留 `[-180°, 180°)` 原始周期角和用于连续观察的 unwrap 曲线；unwrap 不能解释为无限旋转，角度均值应使用圆统计。
- 结果写入 `analysis_standalone/selected_residues/`，包括选择清单、CSV、SVG/PDF/600 dpi TIFF/300 dpi PNG 和中文报告。局部高亮、RMSD、位移、RMSF 或角度变化只能描述本次轨迹，不能证明结合功能、催化作用或结构稳定性。

## 0.5.98 多聚体 VMD 显示

- 分析模块会从 TPR 自动检测蛋白链数量；检测到两条或更多蛋白链时，默认勾选“多聚体显示”，用户可以手动取消。
- 多聚体展示轨迹按 `whole → cluster(Complex) → center → Backbone fit` 处理；`Complex` 包含全部蛋白链和已识别配体。
- 每一步仍输出完整 `System`，因此溶剂和离子不会被删除，也不会参与多聚体聚合；是否初始显示溶剂和离子仍由原有复选框控制。
- 该模式只修正周期性边界下的 VMD 视觉效果，不改变原始轨迹或科研分析结果，也不能用于证明多聚体保持结合。
- “直接用 VMD 打开原始轨迹”不会执行聚合；多聚体选项开启时会先给出明确提示。

## 0.5.97 VMD 溶剂/离子显示与自动播放

- 分析页新增“打开 VMD 时显示溶剂和离子”复选框，默认不勾选。它只控制 VMD 启动后的初始可见性；水和离子始终保留在轨迹及 VMD 表示列表中，因此隐藏它们不会减少文件大小或内存占用。
- 多帧轨迹在全部加载并完成表示与视角设置后，从第 0 帧自动循环播放；暂停、继续和播放速度仍由用户在 VMD 中控制。单帧结构保持静止。
- 0.5.96 的自动内存安全步长保持不变，仍推荐使用官方 64 位 VMD。通过严格处理字段与全部输出指纹校验的 0.5.96 会话可直接迁移，只更新查看脚本和会话记录，不重新运行 GROMACS。

## 0.5.96 VMD 内存安全加载

- VMD 查看默认使用“自动（推荐）”步长：预计坐标内存不超过 2 GiB/本机内存 20% 中的较小值，并控制在约 2,000 帧以内；用户的 183,703 原子、10,001 帧会话会自动使用 `step=16`。
- 分析页允许手动设置 `1–10000`；高风险值默认取消启动。该步长只影响 VMD 显示，完整 PBC 校正轨迹、原始轨迹和科研分析仍保留全部帧。
- 0.5.95 的有效 VMD 会话在处理签名和输出指纹完全匹配时只更新 Tcl 与会话记录，不重新执行大型 GROMACS 转换。仍推荐使用官方 64 位 VMD。

## 0.5.95 VMD 进度线程安全修复

- 修复 Windows 上点击“准备完整轨迹并用 VMD 打开”或“直接用 VMD 打开原始轨迹”后，后台线程通过 Python `lambda` 直接更新 Qt 进度条并触发 `0xC0000005` 的问题。
- VMD 启动状态现在先由主界面线程设置；后续 GROMACS/VMD 进度继续通过 Qt 队列信号更新，完成、失败、取消与断点行为保持不变。
- 本次不修改 VMD Tcl、GROMACS 命令、PBC、轨迹、配体显示、MD、检查点或分析数值。

## 0.5.94 RMSD 原始曲线图

- RMSD 图统一使用标题 `RMSD`、横轴 `Time (ns)`、纵轴 `RMSD (nm)`；单轨迹左上角图例为 `RMSD (nm)`。
- 单轨迹图只显示原始 RMSD 曲线，不再叠加均值虚线、移动平均线或图内统计文本框。
- 三重复联合图继续保留 `Replica 1`、`Replica 2`、`Replica 3` 三条独立原始曲线；PNG、SVG、PDF、TIFF、CSV 和分析说明全部保留。
- 本次改动仅影响绘图展示，不修改 RMSD 数值、MD 流程、轨迹、检查点或恢复逻辑。

## 0.5.93 三重复等权联合分析

- 每个生产重复仍先独立完成全部分析和报告；联合阶段在相同时间窗内从每个重复抽取相同帧数，每个重复总权重相同，不把三条轨迹伪装成连续 300 ns。
- 新增 `analysis.combine_replicates`、`generate_combined_replica_trajectory` 和仅允许 `equal` 的 `replica_weighting`。多重复旧项目缺少开关时默认新增联合阶段，显式关闭或单重复时保持旧行为。
- 必须输出三条未经跨重复平均的原始 RMSD 曲线和三条各自独立计算的 RMSF 曲线；跨重复均值/SD 另存，不能替换原曲线，也不把轨迹帧当作独立重复。
- PCA、聚类和 PC1–PC2 构象概率景观使用一个共同参考与共同模型，并保留每帧 replica 标签；DCCM 先逐重复计算再做 Fisher-z 等权汇总，接触和二级结构先求每重复占有率再等权平均。
- 可选输出 `analysis/ensemble/combined_equal_weight.xtc`、`frame_replica_map.csv` 和 `replica_boundaries.json`。VMD 会显示每个重复的帧边界；边界处禁止解释扩散、时间自相关、驻留时间或动力学速率。
- 联合阶段分成独立可恢复子步骤，显示当前子步骤、完成率、已处理重复和 ETA；停止后复用输入/输出指纹一致的结果，不覆盖 `analysis/replica_001` 等原分析。

最简单：解压 `AutoGMX-Source-v0.5.99.zip` 后直接**双击 `AutoGMX.bat`**。Windows 无需预装 Python；环境缺失、中文字体缺失或需要修复时会先打开可视化安装器。电脑已有合格 GROMACS 2020+ 时可扫描、复用并验证；没有时由 AutoGMX 的 Python 安装流程下载经过 SHA256 校验的 GROMACS 官方源码，并构建到所选本机目录。Windows 本地源码构建仍需要真正的 C/C++ 编译器：有 winget 时优先安装 Build Tools；没有或执行失败时由 Python 下载并验签微软官方引导程序。CUDA 源码构建还需要与所选版本兼容的宿主机 CUDA Toolkit。

## 0.5.92 每 5 分钟自动检查点

- 普通 EM、升温、NVT、NPT、生产 MD 与 GROMACS–CP2K QM/MM 都从同一项目字段读取检查点间隔，默认 5 分钟。
- 全新运行使用 `-cpt 5`；已有 `.cpt` 时同时使用 `-cpi/-append`，从最近的有效检查点继续。
- 该调度不改变 MDP、TPR、力场、积分或数值结果。

## 0.5.91 铁卟啉三路线

- 审定力场模板、MCPB.py + QM 和 GROMACS–CP2K QM/MM 始终可见，并显示适用条件、优缺点、环境和 ETA。
- MCPB/QM/MM 使用可恢复的独立中心工作区；关键化学状态、Hessian、电荷/多重度、完整拓扑和 `grompp` 均为硬门槛。
- QM/MM 冒烟测试与正式生产分离，正式时长来自项目设置；续跑复用保存的 production TPR 和 `.cpt`。

## 0.5.90 MD ETA 数字常显

- ETA 来源按可靠性依次为：当前实时 Step 速度、有效 benchmark `ns/day`、旧 MD 的最终 `Performance`、已完成 NPT/NVT 的 `Performance`。
- 旧项目续跑刚启动、只有一个 Step 样本或 benchmark 失败时，也能立即用同一台电脑和同一体系的历史阶段速度显示数字 ETA。
- 任意来源一旦得到有效 ETA，日志暂时锁定或 Step 暂停刷新时继续保留，不再退回“计算中”。
- 实时样本形成后自动覆盖历史估算；不改变 GROMACS 计算和检查点。

## 0.5.89 可拖拽调整窗口和过程区域

- 主窗口外边框与右下角尺寸柄可自由拉伸，关闭时保存窗口尺寸和位置。
- MD 运行、分析、环境管理及安装向导均提供可拖拽分隔条；把鼠标放到两个区域之间的边界后上下拖动，即可调整状态区与日志区高度。
- 分隔比例会自动保存并在下次启动恢复；两个区域设有安全最小高度，不能误拖到完全消失。
- 本次仅修改 Qt 界面布局，不改变 MD、分析、安装命令或任何科研结果。

## 0.5.88 MD 剩余时间稳定显示

- MD ETA 同时显示在进度条和独立时间行；时间行启用换行并保留最小高度，窗口缩放时不再被日志区挤掉。
- 实时 Step 样本不足、日志暂时被占用或刚从 `.cpt` 续跑时，自动使用项目内已保存的 benchmark `ns/day`；得到实时步速后自动切换为实时估算。
- 仅记录实际前进的 Step，日志长时间未刷新不会用重复样本挤掉上一有效速度；临时读不到新步数时继续显示上一有效 ETA。
- 续跑会复用旧项目已有测速报告，不重新测速、不修改 TPR/轨迹/检查点或物理结果。

## 0.5.87 正式生产与续跑 CUDA Graphs 独立开关

- 新增独立于 benchmark 的“正式/续跑启用 CUDA Graphs（实验性）”，并持久化为 `hardware.cuda_graphs`。
- 生产和已有 `.cpt` 续跑直接读取该字段；benchmark 推荐不会覆盖用户显式开关。
- 仅正式 MD 的 CUDA、gpu-priority、PP/PME/bonded/update 全 GPU、单 rank、单 GPU路径设置 `GMX_CUDA_GRAPH=1`；否则记录原因并安全回退。
- 这是 kernel 启动/同步调度优化，不改变 TPR、力场、积分或数值结果。

## 0.5.86 CUDA 构建默认测试 CUDA Graphs

- 安装记录确认 GROMACS CUDA 构建时，GUI 默认勾选“测速时加入 CUDA Graphs”。
- `GMX_CUDA_GRAPH=1` 只进入 GPU-resident 短测候选；候选不兼容、失败或 ns/day 不占优时自动淘汰。
- 正式 MD 仅在该候选实测胜出后启用 CUDA Graphs，因此不会用“追求 GPU 100%”代替性能与兼容性检查。

## 0.5.85 GPU 自动调优与多重复总吞吐

- 在用户 CPU 线程上限内短测显式 PP/PME/bonded/update CPU/GPU 放置，按 GROMACS `Performance` 的 ns/day 排名，不按显存占用率排名。
- 多重复模式可同时短测两个隔离任务；只有总 ns/day 比最快单任务至少高 5% 才采用两个生产重复并发。
- 正式并发前先完成全部重复的 NPT 与生产 TPR；每个 mdrun 使用独立目录、轨迹、日志和 `.cpt`，安全停止与断点续跑保持有效。
- CUDA Graphs 作为实验性候选默认关闭；启用后只有成功且更快的候选会被采用。

## 0.5.84 运行中进度文件锁容错

- Windows 上 GROMACS、杀毒软件或网络文件系统短暂锁定增长中的日志时，MD 进程不受影响，界面下一秒自动重试。
- 主 MD 页和首页续跑页都会保留上一次有效进度、ETA 与 GPU 任务映射，不再把一次 `Permission denied` 显示成模拟错误或把进度退回 0。
- GPU 利用率与显存占用是不同指标：例如 GPU 88%、显存 2/8 GiB 表示计算核心繁忙而当前体系只需约 2 GiB；软件不会为占满显存而浪费内存。

## 0.5.83 GPU 测速不再被 PME 调优打断

- 删除短测速命令中的固定 `-resetstep 400`；GROMACS 可自行完成 PME/负载调优并在结束时输出 Performance。
- 测速协议版本进入指纹，旧 CPU 回退报告不会冒充新协议结果。
- GPU 优先候选继续测试 PP、PME、bonded 和 update 卸载；实际映射从 mdrun 日志显示为 GPU/CPU 任务摘要。
- 已经以 CPU 回退启动的项目可安全停止，在 0.5.83 中从 `.cpt` 继续；项目原先的 GPU 优先设置会重新生成正式 mdrun 参数。

## 0.5.82 自动测速不再阻断续跑

- 生产阶段已有 `.cpt` 时跳过自动测速，保留原硬件参数直接续跑。
- 新生产阶段的短测速若有组合已进入 mdrun、但在限时内没有打印 Performance，则采用第一个已验证能启动的组合继续。
- 所有组合均为 GROMACS fatal error 时仍停止；不会用回退掩盖真实体系或运行参数错误。
- 新项目默认从每组 2000 步缩短为 1000 步；手动独立测速仍保持严格失败语义。

## 0.5.81 GROMACS checkpoint 参数识别

- 兼容 GROMACS 官方帮助中的布尔参数写法 `-[no]append`，不再误判为缺少 `-append`。
- `.cpt` 存在且 `-cpi/-append` 能力通过时，继续使用 `-cpi <checkpoint> -append` 安全续跑。
- GROMACS 自身仍会根据 checkpoint 内的输出校验和验证旧输出；不匹配时由 GROMACS 在写文件前停止。

## 0.5.80 跨版本阶段检查点迁移

- 新版默认配置增加字段后，不再仅因整个项目配置哈希变化而拒绝已经完成的受限 EM。
- 只有 marker 记录的阶段输入（MDP、输入坐标、拓扑和索引）与全部输出内容指纹仍精确一致时，才迁移全局配置哈希。
- marker 会保留旧哈希、新哈希、迁移时间和验证依据；阶段输入或输出内容发生任何变化仍保护性停止。

## 0.5.79 旧项目阶段结果与拓扑快照恢复

- 暂存拓扑通过科学语义比较后，立即保存 `topol_before_solvation.top`，不再随临时目录删除。
- 对已经完成建盒、NH4Cl 装箱和加离子但缺少快照的旧项目，从现有 pre-ion/ionized 坐标与已验证 post-ion 根拓扑重建 `topol_preion.top`、`topol_postion.top`。
- 重建会核对盒矢量、非水组分、SOL/NH4C/NA/CL 数量及拓扑行；通过后直接认领旧结果，不重新执行 GROMACS。
- 任一验证失败都会保留现场并停止，不会继续运行可能改写拓扑的 `solvate` 或 `genion`。

## 0.5.76 旧拓扑体系标题兼容恢复

- 修复 `gmx solvate` 把 `[ system ]` 标题从 `Protein` 改成 `Protein in water` 后，续跑被误判为科学拓扑变化的问题。
- `[ system ]` 是写入 TPR 的自由文本标题，不定义原子、分子数或力场参数；恢复比较只忽略该标题文本。
- include、蛋白/配体数量、动态溶液 allow-list、原子参数和全部依赖仍按原规则严格校验。

## 0.5.75 续跑自动进入 MD 实时监控页

- 首页选择“继续已有项目”或扫描后选定项目，界面会立即跳到“新建并运行 MD → 运行进度与日志”。
- 同一页面实时显示当前阶段、累计物理模拟时间、ETA、整机 CPU、内存、GPU 利用率和显存占用；准备阶段也会显示正在执行的结构/拓扑步骤。
- 该页“安全停止并保留断点”会控制首页启动的同一个续跑进程；任务活动期间关闭窗口仍会被保护性拦截。
- v0.5.74 的阶段感知 `topol.top` 恢复规则继续保留，蛋白、配体和未知分子差异不会被放宽。

## 0.5.74 后期装箱拓扑的阶段感知恢复

- 已运行过 solvate/genion 的旧项目允许根拓扑 `[ molecules ]` 中 SOL、标准离子、当前分子离子和显式缓冲液数量不同于参数化初始状态。
- 蛋白、配体、include、所有力场参数及非动态分子数仍必须一致。
- 后期体系组成继续由 ionized.gro、post-ion topology 和离子阶段一致性检查验证，不会跳过科学检查。

## 0.5.73 旧拓扑科学语义恢复

- GROMACS/ACPYPE 生成文件的注释、空白、路径根和等价数值格式差异不再阻止旧项目续跑。
- 所有 section、原子类型、电荷、键角/二面角参数、分子数、include、GRO 坐标与盒矢量仍必须一致。
- 真实差异会保留现场，并写入 `reports/topology_recovery_diff.json` 显示每个文件第一处科学差异。

## 0.5.72 旧组件 PDB 兼容恢复

- 旧版 `component_*.pdb` 的 `REMARK/TITLE` 描述文字不同，不再被误判为结构变化。
- 恢复时仍逐项比较 ATOM/HETATM、坐标、占有率、温度因子、元素、TER 顺序与 CONECT；任一科学结构记录变化都会停止。
- 通过兼容恢复的文件保持原样，差异类型及文件名写入 `reports/resume_recovery.json` 和结构检查点。

## 0.5.71 全项目断点重续

- 首页可扫描一个上级目录内的全部旧版/新版项目，显示阶段、完成率、`.cpt` 和上次活动状态，再选择其中一个继续；仍禁止同时向同一项目启动多个写进程。
- 输入转换、结构拆分和完整拓扑树只在临时重建与现有文件一致时恢复；拓扑会校验全部声明依赖。
- Heating/NVT/NPT/Production MD 可从同阶段 `.cpt` 继续；旧版命令检查点可跨 AutoGMX 版本和文件时间戳迁移，GROMACS 继续使用 `-cpi -append` 验证 TPR/CPT 一致性。
- 盒、溶剂、显式缓冲液和离子沿用逐阶段检查点；缺失的离子标记仅在盒矢量、非水组分和拓扑分子数均一致时恢复。
- 单重复分析、跨重复汇总和最终报告均可续跑；生产轨迹或分析输入改变时保留旧结果并停止，不会静默覆盖。
- 每次恢复、复用、继续或阻止的证据写入 `reports/resume_recovery.json`。

## 0.5.70 中断续跑与界面关闭保护

- 检查点不再因文件内容未变、仅修改时间发生变化而失效；路径、大小和 SHA256 仍必须一致。
- `01_structure` 检查点缺失或失效时，程序在临时目录重新生成当前配置应得到的结构，并逐文件比较 SHA256。完全一致才恢复检查点；任何差异仍拒绝覆盖。
- MD/分析运行时主窗口禁止直接关闭，必须先点击“安全停止并保留断点”，防止窗口销毁连带终止 GROMACS。
- `preflight_gui.log` 新增工作流退出码、正常/崩溃状态和停止请求记录，便于区分软件错误、外部结束和用户安全停止。

## 0.5.69 缓冲液自动参数化与配体文件夹导入

- 缓冲液下拉框包含磷酸盐/PBS、Tris、HEPES、MOPS、MES、PIPES、BES、TES、TAPS、CHES、CAPS、乙酸盐、柠檬酸盐、McIlvaine、甘氨酸、组氨酸、琥珀酸盐、碳酸氢盐和硼酸盐。
- 显式模式默认从内置固定质子化结构库读取 SMILES、电荷和 pKa，并通过 Open Babel + AmberTools/ACPYPE 计算 GAFF2/AM1-BCC 候选 ITP/GRO；预检会自动检测并可安装同一套配体参数化环境。旧项目或用户主动选择时仍支持导入审定参数。
- 甘氨酸、琥珀酸、柠檬酸和碳酸氢盐会按目标 pH 选择最近的共轭酸碱对。所有生成文件都通过原子、电荷、单残基和命名校验，并写入 `reports/buffer_parameterization.json`；自动生成不等同于实验审定，高电荷无机体系必须重点复核。
- Ligand 参数区新增“选择参数文件夹并自动匹配”，递归查找兼容的 ITP/GRO/PRM；多组候选时由用户选择，不会按文件名静默猜测。

## 0.5.68 所有常用缓冲液真实显式装箱

- PBS、Tris、HEPES、MOPS、MES、PIPES、BES、TES、TAPS、CHES、CAPS、乙酸盐、柠檬酸盐、McIlvaine、甘氨酸、组氨酸、琥珀酸、碳酸氢盐和硼酸盐均可启用显式装箱，不再只记录名称。
- 每种缓冲液可导入 1–4 种固定质子化形态的审定 ITP/GRO（可选 PRM）。两形态可按目标 pH 与用户确认的 pKa 使用 Henderson–Hasselbalch 比例；多形态或混合缓冲液可手动设置摩尔比例。
- 程序按盒体积把总浓度转换为整数分子数，逐形态运行 `gmx insert-molecules`，再用 `gmx solvate` 补水；各形态作为真实 moleculetype 写入 `topol.top` 和最终 GRO。
- 根据实际装箱后总电荷加入化学计量 Na⁺、K⁺或 Cl⁻，再独立处理体相 NaCl/KCl 和蛋白净电荷中和；缓冲液反离子不会被误算成体相盐。
- 最终生成 `Experimental_buffer` 索引组，并在体系组成与图文报告中列出每种形态、实际分子数、反离子和达到的浓度。参数缺失、力场家族不匹配、形式电荷错误或比例不为 100% 时停止预检。

## 0.5.67 常用缓冲液预设

- 缓冲液下拉框新增 PBS、PIPES、BES、TES、TAPS、CHES、CAPS、柠檬酸-磷酸盐、组氨酸、琥珀酸和硼酸盐，并保留 Tris、HEPES、MOPS、MES、乙酸盐、柠檬酸盐、甘氨酸、碳酸氢盐及磷酸盐。
- 每个预设显示中文名称、常用 pH 区间、pKa、典型浓度区间和关键注意事项；目标 pH 超出常用范围时预检报告给出明确警告，不擅自改 pH。
- PBS 的 NaCl/KCl 仍在独立“体相盐”栏设置，避免把名称中的盐和实际离子浓度重复计算；碳酸氢盐、柠檬酸盐、硼酸盐等特殊化学边界会写入报告。
- 除审定参数的 K2HPO4/KH2PO4 路线外，其他缓冲液保持“仅记录”，界面不再允许误勾显式装箱。需要显式研究缓冲分子时，应提供完整人工预装配体系和匹配力场参数。

## 0.5.66 显式 K2HPO4/KH2PO4 磷酸盐缓冲液

- `phosphate（磷酸盐）`现在可选择“显式加入”，设置总磷酸盐浓度，并按目标 pH 与 pKa2=7.20 自动计算或手动指定 K2HPO4/KH2PO4 比例。
- 必须分别导入 H2PO4⁻（KH2PO4 对应形态，净电荷 −1）和 HPO4²⁻（K2HPO4 对应形态，净电荷 −2）的单阴离子 ITP/GRO；两套参数必须与蛋白力场同家族并经人工确认。程序不会用通用 GAFF 自动猜磷酸盐参数。
- 两种阴离子依次装箱后补水，再严格按 `KH2PO4:K+=1:1`、`K2HPO4:K+=1:2` 加入 K⁺；体相 NaCl/KCl 和净电荷中和随后独立执行。
- 属于缓冲液的 K⁺不会被误算成体相 KCl；最终报告记录两种磷酸盐分子数、化学计量 K⁺、实际总磷酸盐浓度和输入参数来源。
- 自动两形态模型限制在 pH 5.5–9.5。超出范围时 H3PO4/PO4³⁻不可忽略，软件会停止并要求人工多形态体系。当前显式磷酸盐不能与额外有机共溶剂或另一种多原子分子离子同时自动装箱。

## 0.5.65 血红素 / 铁卟啉专用流程

- 读取 PDB 后自动识别 HEM、HEME、HEC 中的 Fe、四个卟啉氮、3.0 Å 内轴向配体候选和跨残基 `CONECT` 连接，并在高级参数中为每个中心单独显示。
- HEM/HEC 不允许作为普通 Ligand 进入 ACPYPE/GAFF2。用户必须确认血红素类型、Fe 氧化态、自旋态、总配位数、轴向配体、参数来源和力场家族。
- “本地力场模板”只接受完整、经审定的 `.ff` 目录；必须含 `forcefield.itp`、HEM/HEME/HEC 的 RTP 定义，并在需要配位/共价连接时含相应 `specbond.dat`。模板会复制到项目拓扑目录并随项目留档，不改写系统 GROMACS。
- “MCPB.py”会导出中心模型、化学状态 JSON 和操作说明，但不会把交接文件冒充已完成参数；“QM/MM”会明确阻止固定拓扑经典 MD；构建 apo 体系必须填写排除理由并确认。
- 通过审查的血红素随蛋白一起进入 `pdb2gmx`，普通配体仍独立参数化；预检输出 `reports/heme_workflow.json` 与 `reports/heme_workflow.md`，未完成的化学状态会在建拓扑前停止。

## 0.5.64 ACPYPE 非 UTF-8 PRMTOP 自动恢复

- Open Babel 输出进入 AmberTools 前统一为合法 ASCII Tripos MOL2 元数据，原子、键、坐标、电荷和残基字段保持原语义。
- 若 Antechamber、Parmchk 和 Tleap 已成功，但 ACPYPE 2023.10.27 在读取 `*_AC.prmtop` 时触发 UTF-8 解码错误，AutoGMX 仅替换 PRMTOP 中的非 ASCII 文本字节并原地重试转换，不重复猜测电荷。
- 原始 PRMTOP 保存为 `.autogmx-nonutf8.bak`；真实的价态、电荷、Tleap 或文件缺失错误仍直接失败，不会被兼容层吞掉。
- WSL、Linux 和原生可用 ACPYPE 的入口统一调用同一恢复函数；内部 JSON/YAML 继续严格 UTF-8 校验。

## 0.5.63 等价精简与快速兼容性探测

- 不改变 MD、参数化、分析结果或断点续跑语义；删除无调用代码、重复实现与未使用导入。
- Python、GROMACS 子命令和可选软件探测使用有上限的标准库并发，短探测基准由约 1.45 秒降至约 0.31 秒。
- Pydantic、Typer、Rich 不再作为未使用的运行依赖；pytest 移到构建依赖，首次环境求解和安装更轻。
- Windows 源码构建前实时重新发现 MSVC，不再信任可能过期的安装扫描缓存。
- 正式源码包只携带当前修改、测试和精简审计报告，旧版历史报告仍保留在开发源码目录中。

## 0.5.62 GROMACS 2026.3 MSVC/H5MD 兼容修复

- v0.5.61 的完整日志已定位 `install(10).log`：H5MD 头文件在 MSVC 14.44 下使用 `std::string` 时缺少直接声明，产生 C2039、C2065、C2923、C2990 和 C2946；这不是内存或并行度故障。
- GROMACS 2026 的 H5MD 输出是需要 `GMX_USE_HDF5=ON` 才启用的实验功能；AutoGMX 生产轨迹与分析使用 XTC/TRR，不依赖 H5MD。
- Windows 本机配置现在显式传入 `-DGMX_USE_HDF5=OFF`，防止私有 Python 环境中的传递 HDF5 库意外启用该实验目标。标准 GROMACS 模拟、XTC/TRR、能量文件和全部现有分析不受影响。
- 不修改 SHA256 校验后的上游源码文件；重新配置会覆盖旧 CMake 缓存并移除 H5MD 目标，同时保留其他已编译目标。
- 修复最后一次编译失败后仍错误显示“将继续重试”的日志；只有确实存在下一次尝试时才显示该提示。

## 0.5.61 Windows 编译自恢复与完整诊断日志

- `install(9).log` 证明 v0.5.60 已成功完成 GROMACS 2026.3 CMake 配置；新失败发生在 12 路 MSVC 并行编译阶段。
- 旧日志只截取并行输出末尾，最早的 `Cxxxx/LNK/MSB` 错误被后续成功目标覆盖。新版始终把每次构建的完整 stdout/stderr 写到 `<runtime>/logs/gromacs-source-build.log`，错误弹窗提取中间的关键编译器诊断并保留输出末尾。
- Windows 初始编译任务数现在同时受 CPU、内存和 8 路上限约束，为系统、CMake 和界面保留内存；Linux/macOS 行为不变。
- 首次编译失败后不会清空源码或已完成目标，而是自动将并行度减半进行一次增量续编。重试成功直接进入安装和 `gmx` 验证；仍失败时给出完整日志路径。

## 0.5.60 GROMACS 2026.3 Python 自动安装修复

- `install(8).log` 显示 Python/分析环境、微软 Build Tools 和 GROMACS 2026.3 官方源码均已准备成功；真实失败点是 CMake 仍进入测试目录，却没有创建 `utility-test` 目标。
- Python 驱动的本机安装现在同时传入 `-DBUILD_TESTING=OFF` 与 `-DGMX_BUILD_UNITTESTS=OFF`，关闭顶层 CTest 和 GROMACS 单元测试，避免 2026.3 的未创建测试目标错误。
- 该调整只省略开发者测试二进制，不影响 `gmx`、`mdrun`、分析命令、力场数据或 CPU/CUDA 功能。安装完成后仍必须通过 `gmx --version`、`gmx mdrun -h` 和可选烟雾测试。
- 这是“Python 自动下载、配置、构建并安装 GROMACS”，不是不存在的 `pip install gromacs` Windows 二进制包。Windows 本机构建仍需 MSVC；日志已经证明目标电脑第二次 Build Tools 安装成功，升级后可直接续装。

## 0.5.59 无 winget 的 Python Build Tools 安装兜底

- 不再因电脑缺少 Windows Package Manager (`winget`) 直接失败。勾选`缺少时自动安装 VS 2022 C++ Build Tools`并允许管理员操作后，安装器会自动切换到 Python 下载路线。
- Python 只负责从微软官方固定入口下载 `vs_buildtools.exe`、限制最终 HTTPS 主机、校验 PE 格式与 Authenticode 信任链；编译器本身仍由微软官方安装器安装，不使用 `pip` 冒充系统工具链。
- 安装命令使用参数数组添加 `Microsoft.VisualStudio.Workload.VCTools` 与推荐组件；安装结束后重新运行真实工具链发现，未检测到完整 MSVC 时不会继续构建 GROMACS。
- 下载缓存位于所选 AutoGMX 运行目录的 `downloads` 子目录；代理沿用安装界面设置。界面日志会明确显示 Python 下载、签名校验、官方引导器执行和最终检测结果。

## 0.5.58 MD 溶液组成合并与 Windows 编译环境预检

- MD 参数页把水模型、NaCl/KCl 体相盐、附加分子离子/有机共溶剂和自动中和合并到一个“溶液组成”区域；高级区只保留附加组分的参数化细节。
- `NH4Cl` 不再同时出现在体相盐与分子离子两处。NaCl/KCl 只走单原子 `genion` 路线；NH₄Cl 只走带真实拓扑的分子离子路线，可与独立体相盐共存而不会重复计数。
- 新项目只在 `environment.salt.neutralize` 保存中和决定，不再写第三份旧 `environment.ions` 镜像；旧项目中的 `salt → solution → ions` 字段仍按确定优先级读取。
- `install(7).log` 的 Python/分析环境已成功，真正失败是缺少 `nmake`、C/C++ 编译器。新版在下载 GROMACS 源码前检测 VS 2022 C++ Build Tools，缺失时可显式授权官方 winget 安装。
- CMake 固定使用 `Visual Studio 17 2022` x64 生成器，不要求 `cl.exe/nmake` 预先进入 PATH；新建 `windows-vs2022` 构建目录，避开旧 NMake 失败缓存。

## 0.5.57 卸载残留与状态误报修复

- `install(6).log` 中的卸载并未成功：最后一步明确报告 `runtime\\mamba-root` 清理后仍存在。新版先把每个受控私有目录原子改名为唯一的 `autogmx-delete-pending` 隔离目录，再删除；原环境路径不会继续被识别为可运行环境。
- 被杀毒软件、索引器或尚未关闭的 Python/Conda/Micromamba 临时占用时，后台隐藏清理进程会对精确隔离目录重试。界面显示“残留等待清理”、路径和清理 PID，不再误报“已完全卸载”。
- 环境扫描改为真正只读，不再构造会自动创建 `mamba-root` 和 `cache` 的环境管理器；修复“刚删完，重新扫描后空目录又出现”。
- 只有 `mamba-root`、短包缓存或上次待清理目录残留时，也会显示为可重试的 `AutoGMX 私有环境/待清理残留`。外部 Conda、GROMACS、WSL 发行版、MD 项目、轨迹和分析结果继续保持受保护。

## 0.5.56 GROMACS 2026.3 Windows 解压与安装位置修复

- 修复官方 `gromacs-2026.3.tar.gz` 中 3 个 `.clang-tidy` 文件链接和 Boost 目录链接被一律拒绝的问题。新版先校验 SHA256、全部成员路径和链接目标，再把同包内的安全相对链接复制成普通文件/目录，避免 Windows 符号链接权限要求。
- 绝对链接、越界链接、链接链、缺失目标、特殊设备、重复路径和源/目标目录重叠继续 fail-closed。已用官方 45,914,529 字节源码包、9,545 个成员和固定 SHA256 `1094b7…aa0` 完整解压验证。
- Tk 安装器把`GROMACS 新安装位置`移到主要计算环境页并预填本机默认目录；用户可浏览改到任意安全本机目录。所选路径、版本、CPU/CUDA 和离线包在 UAC 重启后保留。
- Qt 安装向导现在把当前 AutoGMX runtime 的 `--prefix` 同时传给检测、计划和安装，避免自定义 runtime 与源码旁默认 runtime 混用；主界面启动向导时显式传入当前运行目录。
- GROMACS 目标若与 AutoGMX 源码、runtime 根目录、私有 Python、Micromamba、缓存、日志或安装记录目录冲突会在下载/构建前阻止；`<runtime>/gromacs-windows` 等专用子目录仍允许使用。

## 0.5.55 多 Conda 环境选择与安全卸载

- 可视化安装器和主界面“环境管理”页均提供 `选择并卸载环境…`：同时列出 AutoGMX 私有环境、Windows Conda/Miniconda/Miniforge base 与子环境，以及已记录 WSL 发行版中的 base 与所有子环境；每次只卸载明确选中的一项。
- AutoGMX 环境执行一次目标确认；外部环境还会提示它可能被其他软件或项目使用；选择整个 base 时再明确提示其中所有子环境都会一起删除。命令行分别要求 `--yes`、`--allow-external` 和 `--allow-base`。
- Windows 子环境通过其 Conda 管理器的精确 `--prefix` 删除；Windows base 只调用已发现的官方卸载器。WSL 子环境使用参数数组调用 Conda；常见的 Anaconda/Miniconda/Miniforge/Mambaforge base 经固定目录名、`conda-meta`、Conda 可执行文件和精确路径复核后才允许删除。
- 当前 AutoGMX/Python 正在使用所选 Windows 环境时拒绝自删；环境扫描、检测、安装和卸载互斥。GROMACS、WSL 发行版本身、MD 项目、轨迹、分析结果和其他未选择环境均保留。
- `VMD 盒子预览` 新增 `关闭 VMD 预览` 按钮，只终止当前 AutoGMX 会话启动的那个 VMD 进程；手动打开的其他 VMD 不受影响。直接关闭 AutoGMX 时仍保留正在操作的 VMD，只有点击该按钮才主动关闭。

## 0.5.54 独立参数化目录与盒子预览目录修复

- “参数化前条件”新增`参数化文件目录`和浏览按钮。当前配体、RCSB、SMILES、所选组分/拓扑导出均使用该父目录，并为每次运行创建不覆盖旧结果的独立子目录。
- 参数化目录必须位于 MD 项目目录之外；独立拓扑的结构、拓扑、报告和配体缓存均写入所选位置。
- VMD 实时盒子会话改到 MD 目录旁的 `.autogmx_preview_sessions/<项目哈希>/vmd_box`，预览不再提前创建或污染待用的 MD 项目目录。
- 0.5.53 已留下的 `<MD目录>/.autogmx_preview/vmd_box` 若只含 AutoGMX 预览文件，可直接继续保存项目；一旦目录中出现轨迹、拓扑或其他用户文件，覆盖保护仍会阻止。

## 0.5.53 VMD 实时盒子预览

- “模拟盒”设置下新增 `打开实时预览`、`重新连接` 和 `选择 VMD…`。VMD 保持为一个可交互窗口，可用鼠标旋转、平移和缩放；不内嵌第二套分子查看器。
- 盒型、边距或已选组分变化后，AutoGMX 以 300 ms 防抖更新同一个 VMD 窗口，不重复启动 VMD，也不重置用户当前视角。
- 预检前显示按当前结构估算的周期盒；GROMACS `editconf` 预检成功后自动切换为实测盒矩阵。绿色表示所有所选溶质原子在盒内，红色表示存在越界原子。
- 状态文件只包含固定格式数字，Tcl 脚本只轮询项目内固定目录；不开放网络端口、不执行状态文件代码、不拼接 Shell 命令。关闭 AutoGMX 不会强制关闭用户正在操作的 VMD。

## 0.5.52 安全卸载 GROMACS

- 可视化安装器新增独立的 `卸载 GROMACS…` 按钮；它与 `卸载旧 AutoGMX 私有环境` 分开，执行前显示安装模式、后端、精确目录与 `gmx` 命令。
- 只允许删除安装记录能证明由 AutoGMX 创建的 `source` 或 `micromamba` GROMACS。扫描复用、手动指定、系统包、Docker 和无法证明归属的版本一律保护，不会猜测删除。
- Windows 本机目录使用先隔离再删除；WSL 使用参数数组调用 `wsl.exe --exec python3` 删除单一已记录目录，不执行拼接的 Shell 删除命令。
- 修复旧环境卸载锁文件被追加成多个 JSON、维护向导使用待删除 Python 导致自删失败，以及先卸载私有 Python 后丢失 WSL GROMACS 归属记录的问题。
- 卸载不会删除 MD 项目、轨迹、分析结果、源码或诊断日志；结果写入 `<runtime>/logs/gromacs-removal.json`。

## 0.5.51 多组分拓扑 molecule type 自动命名

- 多个导入/缓存的配体 ITP 即使都使用通用 `[ moleculetype ] L01`，项目暂存副本也会按已选组件顺序规范为 `L01`、`L02`……，避免 `[ molecules ]` 全局重名。
- 只修改 `02_topology` 的暂存副本；用户原始 ITP、配体残基名、原子名、坐标、电荷和 PRM 参数均不改动。
- `reports/ligand_parameterization.json` 同时记录 `source_molecule_name` 和最终 `molecule_name`，便于审计。
- 电荷解析和组件原子范围使用最终唯一名称；旧 v0.5.50 项目可直接从失败的 topology checkpoint 继续。

## 0.5.50 resume 结构水阶段变量修复

- 修复 `prepare_project()` 识别结构后把原子列表保存为 `_atoms`、随后却以 `atoms` 传给结构水筛选而产生的 `NameError`。
- 新增真实进入 `resume → prepare_project → structural-water selection` 的回归测试，验证传入的是本次识别得到的同一个原子列表，而不是仅做源码字符串检查。
- 该修复不改变项目配置、拓扑、盒型、GROMACS 命令或 checkpoint；v0.5.49 失败项目可在 v0.5.50 中直接从断点继续。

## 0.5.49 WSL 全链路显式执行与参数化条件门禁

- `install(3).rar` 证明主目录探针已成功，但后续 `wslpath`、环境探针、安装脚本和实际 ACPYPE 调用仍可能被默认 Shell 提前解析；这些调用现统一使用参数数组与 `wsl.exe -d <发行版> --exec <程序>`。
- Windows→WSL 路径转换、发行版可用性检测、Miniforge 文件复核/安装、WSL GUI 启动、GROMACS 代理及配体运行后端使用同一执行规则。
- GUI 把目标 pH 和蛋白力场移到配体参数化之前；用户明确确认前，自动配体、RCSB、SMILES 和整体拓扑生成入口保持禁用。
- 修改 pH 或力场会自动撤销确认。界面明确说明目标 pH 表示固定质子化状态而非恒 pH MD；配体净电荷继续逐个人工确认。
- 修复 RCSB 参数化启动工作线程时 `net_charge` 未定义，以及当前对接配体净电荷确认弹窗重复出现的问题。

## 0.5.48 WSL 直接 Python 主目录探针

- 真实 v0.5.47 状态记录显示：探针退出码 0、stdout 171 字符、stderr 0，九个标记名全部存在但值全部为空；根因是额外 Shell 解析层提前展开 `$变量`，不是输出通道或编码失败。
- 主目录检测改为参数数组直接执行 `wsl.exe -d <发行版> --exec python3 -c <探针>`；`--exec` 绕过默认 Linux Shell，探针源码不含 Shell 变量、命令替换或临时交换文件。
- WSL Python 仅使用标准库读取 UID、passwd/HOME、写权限、可用空间和 Miniforge 状态；发行版选择阶段本来就要求 `python3`，因此没有新增环境依赖。
- 绝对路径、非根目录、4 GiB 空间、残缺 Miniforge、安全标记冲突、双输出通道和脱敏诊断保护全部保留；旧状态记录继续可读。

## 0.5.47 WSL 探针输出通道兼容修复

- 修复 `wsl.exe` 返回退出码 0、但主目录标记未出现在 stdout 时被误报为“无法确定主目录”的问题；探针现在合并解析 stdout 与 stderr。
- 标记解析兼容 UTF BOM、NUL、CRLF、ANSI 控制序列和标记前的启动噪声，同时拒绝相互冲突的主目录、写权限、剩余空间或 Miniforge 状态。
- 只有主 `bash -lc` 探针成功但缺少标记时才运行一次不加载登录配置的 `sh -c` 备用探针；不安全路径、空间不足和非零退出不会被重试掩盖。
- 状态 JSON 新增探针类型、退出码、两个输出通道字符数和已脱敏的有限输出尾部；旧 v0.5.46 状态记录继续可读。
- 两级探针均为只读，不创建、删除、移动或覆盖 WSL 文件；残缺 Miniforge 仍返回 `NEEDS_REPAIR`。

## 0.5.46 配体默认选择、CUDA 安全默认值与 WSL 安装修复

- 导入复合物后自动勾选所有识别为“小分子配体”的候选；辅因子、金属/离子、水、缓冲添加物和聚合物不会被误选，用户仍可逐项取消。
- 已确认 CUDA 的新项目默认启用 GPU，并把“GPU 卸载强度”设为 100；CPU 构建或未确认 CUDA 时保持关闭。该数值表示尽量使用可用 GPU 卸载路径，不承诺任务管理器持续显示 100% 利用率。
- WSL 配体环境安装先从 Linux passwd/HOME 解析绝对用户目录，检查可写性、至少 4 GiB 空间和 Miniforge 完整性，再下载或运行安装器；显式清除继承的 Conda 前缀，避免空前缀安装失败。
- 下载后的 `.sh` 会在 WSL 内再次验证存在、可读且非空。残缺的 `~/miniforge3` 不会被自动删除或覆盖，而是记录 `NEEDS_REPAIR`、失败阶段和需要处理的准确路径。
- 项目环境安装日志不再套用 MD 输出目录诊断规则，避免脚本文本触发无关的“旧结果拒绝覆盖”提示。

## 0.5.45 多组分溶液配方基础引擎

- 新增不可变的多溶剂、缓冲体系、多盐、直接离子和目标离子强度配置模型；旧 `environment.solution/salt/buffer/ions` 可无损迁移，显式新旧冲突会阻止。
- 新增浓度、v/v、w/w、w/v、摩尔分数、pH/pKa 分布、整数数量、中和和离子强度计算；已有 bulk 离子可扣除，结构/催化金属始终保留。
- 自动值、人工覆盖、公式、物性来源、风险、错误和阶段限制可输出为 UTF-8 JSON 与 Markdown。
- 这是实际构建前的基础规划层：新多组分 schema 不会被旧单组分 GROMACS 构建器静默截断；拓扑未审定或参数化未通过时不能进入实际插入。

## 0.5.44 WSL 配体环境下载容错

- Miniforge 固定为 26.3.2-3。AutoGMX 先复用 `<runtime>\downloads` 中 SHA256 正确的文件；无缓存时依次尝试 GitHub 官方源和 USTC HTTPS 镜像。
- 官方源与镜像必须匹配同一个固定官方 SHA256。任何校验失败的文件都会被拒绝，不会传入 WSL 执行。
- 若所有来源均失败，错误信息会给出精确文件名和缓存目录；把同名官方 `.sh` 文件放入该目录后重试即可。

## 0.5.43 预检时间单位与 VMD 验证修复

- 项目与专家节点中的生产时长现在统一支持数值、`100 ns`、`0.1 us` 等写法，保存配置、状态机编译、MDP 预览和实际执行使用同一单位换算规则。
- Windows VMD 验证改用会主动退出的临时 Tcl 脚本，默认最多等待 60 秒；成功、失败或超时都会清理脚本，正式图形轨迹播放方式不变。

## 0.5.42 项目缺失环境按需安装与预检续接

- “下一步：保存配置并预检”会先按当前项目判断真实依赖；导入现成 ITP/GRO 或蛋白单独模拟不会被要求安装 WSL。
- 若所选配体、NH₄Cl 分子离子或有机共溶剂使用 ACPYPE，且 WSL 配体工具链尚未通过检查，界面会列出触发对象并提供“一键安装并继续”。
- 安装复用现有固定 Miniforge/SHA256/AmberTools/ACPYPE/Open Babel 路线；成功后自动继续同一个 `project.yaml` 的预检，最多自动续接一次。
- 点击后立即显示保存、环境检查、安装和预检状态；配置异常、用户取消、安装失败及 `QProcess.FailedToStart` 都会恢复按钮，并写入 `logs/preflight_gui.log`，不再表现为“没有反应”。
- 不静默安装 WSL、提权或重启；需要系统级操作时停止并显示 `<runtime>/install/wsl-ligand-environment.json`。

## 0.5.41 双模式状态机与 3×100 ns 标准流程

- 普通模式提供快速预检、标准结构 MD、PLAS-5k 语义复现和 ESMACS 风格模板；默认标准流程为 `1000→500→100→0 kJ mol⁻¹ nm⁻² EM → 50–300 K 升温 → 1 ns NVT → 2 ns NPT → 100 ns MD`，并在最终 EM 后生成 3 个独立种子分支。
- 专家页可拖动查看状态图、编辑节点参数和依赖、克隆内置模板并保存到项目；每个重复的升温/NVT/NPT/MD 参数会生成自己的 MDP。当前执行器没有实现的外部自定义节点会明确阻止，而不会被静默忽略。
- 标准模板的 NPT 诊断若可评估但未稳定，会以 0.5 ns 为单位自动延长，最多 5 ns；温度、密度和体积质量门未通过时阻止生产期。GROMACS 2020 使用 Berendsen 初始压强耦合，2021+ 优先 C-rescale，生产期统一使用 Parrinello–Rahman。
- 盒比较在可用时实际运行短 `editconf/solvate` 预构建；结构水可全部审核保留或按主配体距离筛选；盐离子按盒体积显式计数并扣除已有离子，不使用会重复计数的 `genion -conc`。
- 每个生产重复单独完成完整分析和图文报告，再输出跨重复均值、样本标准差和分析窗口建议。分析建议不会自动删除生产轨迹；默认从生产期 0 ns 开始。
- 进度覆盖准备、所有重复的 MD、分析和报告；NPT 延长后的真实步数会进入进度和 ETA，MD 完成但分析未结束时不会提前显示 100%。

## 0.5.40 VMD 完整轨迹观看

- 分析页新增“完整轨迹与 VMD”：只要 TPR 与 XTC/TRR/TNG 通过预检，即可在 RMSD 等分析前准备和观看轨迹。
- 默认依次执行 `whole/center → nojump → rot+trans fit`，输出 `vmd_session/viewer_full.xtc`；全程固定 step=1，不使用 `-skip/-dt`，不受“最多分析帧数”影响。
- 同时提供“直接用 VMD 打开原始轨迹”，并明确提示周期性边界造成的视觉断裂不代表模拟失败。
- 自动扫描 PATH 与 Windows/Linux/macOS 常见 VMD 位置，也可手动选择；未安装时打开 VMD 官方下载页，安装后重新扫描。VMD 需要用户注册/登录并接受官方许可证，AutoGMX 不捆绑或静默下载 VMD。
- 会话保存 GRO、完整 XTC、Tcl、JSON 清单和启动日志；蛋白/核酸与所有已选配体默认可见，水、离子和其他组分默认隐藏但可在 VMD 表示列表中开启。
- 大轨迹转换前检查原子数、磁盘和内存风险；准备过程显示进度、已用时间和动态 ETA，可安全停止，完成阶段按命令与文件指纹复用。

## 0.5.39 Qt 超长缓存路径与旧环境卸载

- 新日志中的 Qt 头文件完整缓存路径为 261 字符，刚好越过传统 Windows MAX_PATH，导致文件缺失并在每次清缓存后复现。缓存现使用 `%USERPROFILE%\.agx\p\<runtime哈希>`；在日志对应电脑上预计约 244 字符。
- 每个 runtime 使用独立哈希缓存，不同安装位置不会共享可变包状态；路径预算改用日志中更长的 Qt 6 文件进行预检。
- Tk 安装器增加“环境维护 → 卸载旧环境…”按钮；PySide6 安装向导增加“安装前卸载旧 AutoGMX 私有环境”复选框。
- 卸载范围仅包括所选 runtime 的 `envs/autogmx`、隔离残留、Micromamba 状态、旧/新专属缓存、私有工具和自检文件。保留位于这些目录之外的 GROMACS、WSL、系统/用户 Python、源码、项目、轨迹、未知 runtime 文件与日志；若 GROMACS 原本就封装在待删 Conda 环境内，则会随该环境删除并在重装时恢复。
- 当前解释器位于待删环境时拒绝自删；必须从新包的 `AutoGMX.bat` 打开引导安装器。命令行等价入口为 `python install.py remove-old-environment --prefix <runtime> --yes`。

## 0.5.38 安装缓存与重复启动修复（保留）

- `CONDA_PKGS_DIRS` 从“源码解压目录\pkgs”迁移到“用户选择的 runtime\pkgs”，不会因更换源码包、微信目录或磁盘而共享可变缓存。
- 缓存修复前验证解析后的绝对路径必须位于当前 runtime 内；旧版源码旁的 `pkgs` 即使被误传也拒绝删除。
- 同一个 runtime 使用操作锁。已有 Micromamba 创建/修复任务时，第二个安装器会显示占用进程和操作，不再并发写环境。
- Micromamba 创建、修复、依赖安装和缓存重试每 20 秒记录已用时间；能力探针失败时直接记录退出码与缺失模块 traceback。
- 兼容真实日志中的 `Invalid package cache`、`Cannot find a valid extracted directory cache`、`Error when extracting package` 和缓存路径内的 `remove_all: directory is not empty`，最多清理私有缓存并重试一次。

## 0.5.37 MD 科学参数与质量门

- 盒型可选“自动推荐”、菱形十二面体、立方、三斜或截角八面体；自动模式按输入坐标外接尺寸与体系类型给出体积、预计水分子/总原子数和相对计算成本，真实盒向量仍在 `editconf`/溶剂化后重新记录。
- 默认 2 fs。4 fs 仅在 GROMACS 2024+、含氢键约束且显式启用 `mass-repartition-factor=3` 时允许；生产期位置限制默认关闭，只有专家确认并填写理由后才可开启。
- EM 结束后解析最大力与收敛状态，超过阈值或未收敛会阻止继续；NPT 报告比较后半段相邻窗口的温度、密度、体积并估算有效样本量。NPT 硬门默认关闭，用户可在 GUI 显式启用。
- 预检生成 `md_execution_plan` 与 `box_comparison`；运行期持续写 `stage_status.json`，完成后写 `software_versions.txt`、`file_manifest.csv`、平衡诊断 JSON/CSV/HTML，便于复现和逐阶段定位。
- `config/md_reference_evidence.yaml` 记录规则来源。计算化学公社论坛帖子只用于收集 PBC、金属拓扑和平衡时长等真实故障案例；参数默认值与硬性安全门以本机 GROMACS 能力和官方手册为准。

## 0.5.36 实测加权 ETA 与分析稳定性（保留）

- 修复状态说明中出现 “DCCM” 就把进度从 32.8% 错跳到 96% 的问题；只有严格匹配真实阶段前缀才推进阶段进度。
- 16 个 GROMACS 版本/帮助探测使用极低权重，轨迹预处理、RMS/SASA、PCA、聚类和 `mdmat` 按真实成本加权；运行中以最近有效命令的实测耗时持续校准 ETA，并显示低/中/高置信度。
- 首个有效耗时样本前明确显示“正在校准”；当前步骤超过预测时显示“正在重新估算”，不再倒计时到零后假装即将完成。进入动画或绘图后会丢弃被故障熔断跳过的命令估计，单独重算后处理时间。
- `gmx anaeig` 改用从已拟合轨迹导出的 PBC 中性参考结构，修复真实 127,744 原子体系仍发生 `inconsistent shifts over periodic boundaries` 并提前熔断 PCA 后续分析的问题。

同时保留 0.5.35 的分析稳定性、手动项目选择与完整结果加速：

- 分析页不会搜索桌面、其他磁盘、历史项目或 WSL；只在用户手动选择的项目目录内有界扫描，显式选择的单文件优先。
- 修复三配体批量 `gmx distance -sf`：每条 selection 用分号明确终止，不再把多条 COM 距离错误拼成一条表达式。
- 能力探测覆盖 15 个分析子命令。selection API 使用 `-normpbc`，经典工具使用 `-nopbc`；RMSF 和 `mdmat` 使用已拟合轨迹导出的 PBC 中性参考结构。
- 若仍出现 `There are inconsistent shifts over periodic boundaries`，坐标分析熔断器停止重复启动后续失败命令，EDR 热力学读取不受影响。
- `gmx dssp` 失败后，仅在能力表确认 `do_dssp` 存在时才回退；GROMACS 2025.1 不再调用不存在的旧命令。
- `max_analysis_frames` 只限制重型拟合轨迹上的 PCA、聚类和 DCCM，以及由同一 PCA 投影派生的 FEL；默认上限为 5000，设为 `0` 时重型分析使用全部帧。`mdmat` 仍用完整 Geometry 轨迹，RMSD/RMSF、SASA、氢键、距离和接触各用其科学定义指定的轨迹。先对所选时间窗完整执行 PBC 重建与拟合，再对重型轨迹均匀抽帧；不会在 `nojump` 前 `-skip`。报告的“实际帧数”仅采用物化轨迹读帧证据，未知时明确写“未测得”。完整缓存同时校验输入、参数、GROMACS、AutoGMX 和全部输出内容指纹。

同时保留 0.5.32 的分析性能改进：

- `analysis_plan.json` 在运行昂贵命令前记录输入、时间区间、配体、采样、能力、批处理任务、回退任务和预计命令数。
- `analysis_sampling.json` 分开记录轨迹总帧数、所选区间帧数、抽帧步长、预计分析帧数和实际请求时间。
- 默认不再额外写出 `complex_fit.xtc`；只有 GUI 勾选“额外导出仅复合物轨迹”、CLI 使用 `--generate-complex-only` 或配置明确开启时才生成。
- 多配体距离与接触分析保留批量 XVG 对比图，同时按图例拆出每个配体的 XVG、CSV 和单独图；不按固定列号猜测身份。
- PNG/SVG/PDF/TIFF 图内显示 `n`、均值 ± SD 和描述性趋势；同名 `.analysis.md/.json` 提供关键结果、统计表和解释边界。图内文字不把单条轨迹描述成因果机制或绝对结合自由能。
- GPU 利用率低不表示分析卡住：RMSD、RMSF、`mindist` 等常见 GROMACS 后处理主要受 CPU 与轨迹 I/O 限制。把“最多分析帧数”设为 0 会分析全部帧，仍可能耗时较长。

需要手工选择安装方式、安装位置或“已有环境只检查”时，双击 `Start-AutoGMX-Installer.bat` 打开图形安装向导。本版以源码 ZIP 和可双击批处理作为正式交付，不要求 EXE，也不要求把依赖安装进系统 Python。

进阶：想用图形安装向导可运行 `Start-AutoGMX-Installer.bat`；想手工分步执行可用以下命令：

```bash
python install.py detect
python install.py scan                 # 快速查找已有 GROMACS/Conda/Micromamba
# python install.py scan --full        # 可选：有时间和目录上限的全盘扫描
python install.py plan
python install.py python-scan          # 发现并实际验证本机所有 Python 候选
python install.py python-test          # 临时 venv 能力测试，完成后自动清理
python install.py python-report        # 写出 JSON/Markdown/TXT 兼容性报告
python install.py install
python launcher.py
```

AutoGMX 把对接复合物转为可审计、可断点续跑的 GROMACS 溶液 MD 项目。软件自动保留输入中的全部蛋白/核酸受体链，用户只需勾选零个、一个或多个要进入本次体系的 Ligand；不选 Ligand 即模拟受体，多选则共同进入同一体系。单独的 SDF/MOL2 可生成配体拓扑，但不能误启动完整 MD。它真实执行 `gmx`，保存每条命令、stdin、stdout、stderr、完整 YAML、MDP、checkpoint、分析数据和报告；缺少参数或遇到高风险化学体系时会停止，不会生成伪结果。

安装和必需自检通过后，安装器会自动关闭并直接打开“新建并运行 MD → 输入与参数”页，也可使用明确的“下一步：进入模拟设置”按钮。此后可全程通过界面选择结构文件；程序自动识别蛋白、核酸、小分子和辅因子，并分别填入 Protein 与 Ligand 下拉栏。软件先根据 PDB 正式电荷、标准残基或 Open Babel 给出有来源的估算，再从最终 GROMACS/ACPYPE 拓扑逐原子求和作为权威净电荷；未知值不会静默当成 0。设置参数后，按“下一步：保存配置并预检 → 下一步：开始完整模拟”推进。

已有项目中断或旧版在分析阶段失败时，在首页点击“继续已有项目…”，选择该项目的 `config/project.yaml`。AutoGMX 会跳过可信的已完成阶段，生产期优先读取 `.cpt` 检查点，并在首页显示阶段、已模拟物理时间和预计剩余时间。运行中可点“安全停止”；界面会等待当前命令保留检查点并显示“可继续”，这不算失败，也不会误生成错误报告。

如果所选目录中已经有完整的 AutoGMX 环境，可点击“已有 AutoGMX 环境：只检查（不下载、不重装）”。它只读取安装记录并运行 Python、Qt 真实主窗口及 GROMACS 自检；通过后直接启用“下一步”。缺少 Micromamba、环境或组件时仅报告问题，不自动下载或修改环境。

注意“物理模拟时间”和电脑实际运行时间不同：`1 ps = 10⁻¹² 秒`、`1 ns = 10⁻⁹ 秒`、`1 μs = 10⁻⁶ 秒`；完成 100 ns 轨迹可能需要数小时到数天，取决于体系规模、硬件和并行设置。

当前版本提供安全优先的桌面图形界面和命令行入口，适合普通可溶性蛋白–蛋白、蛋白–核酸，以及已有可靠配体拓扑（或 AMBER+ACPYPE 路线）的非共价蛋白–小分子体系。


## 宿主机与可选 WSL 兼容

Windows、Linux、macOS 的 GROMACS 与图形界面都在当前宿主操作系统运行。Windows 分子文件通过原生文件对话框从任意本机盘符选择。只有用户启用自动配体参数化时才会调用 WSL；该模块不固定 `Ubuntu-22.04`，会测试已安装的 WSL2 发行版并安全转换传入的 Windows 文件路径。详见 [WSL_COMPATIBILITY.md](WSL_COMPATIBILITY.md)。

## 功能

- PDB/GRO/MOL2/SDF 输入识别；PDB 是复合物首选格式。GRO 转换需 GROMACS，MOL2/SDF 转换需 Open Babel。
- 自动列出蛋白链、核酸链、离散配体、水、离子、辅因子与缓冲/结晶添加剂；全部受体链自动保留，界面只要求选择本次 Ligand（可多选或留空）；每个非聚合物都有独立参数配置。
- 坐标级检查：alternate location、重复原子、编号缺口、严重重叠、金属/复杂辅因子和组氨酸复核提示。
- 固定质子化状态策略与显式 `CHAIN:RESID -> RESNAME` 人工覆盖；明确不把目标 pH 宣称为 constant-pH MD。
- `pdb2gmx` 蛋白拓扑；导入配体 ITP/GRO/PRM 时必须独立确认参数来源家族，或在 AMBER 力场下调用 Open Babel + ACPYPE/AM1-BCC。
- 体相 NaCl/KCl 与额外 NH₄Cl/自定义分子离子盐或有机共溶剂分层设置，可同时存在。缓冲液默认只记录实验条件；未审定的显式缓冲、金属中心、结构水保留或膜蛋白请求会在报告后阻止。力场会过滤水模型兼容选项。
- `导出所选组分并生成拓扑`逐一生成全部所选组分的独立 PDB（选两个即导出两个）、非溶剂化拓扑，以及每个组分的拓扑净电荷、来源、数值不确定度和化学状态不确定性；不建盒、不加水、不运行 MD，便于先审核参数。
- 只读联网查询 CHARMM-GUI 公共 CSML 目录：固定官方 HTTPS 主机、有界超时、7 天缓存、下载大小和重定向限制；不会上传用户结构、登录或自动采用候选。NADP⁺/NADPH 等氧化态和质子化必须人工确认。
- EM、NVT、NPT、生产 MD；多重复、GPU/CPU 参数、`mdrun -cpi ... -append` 恢复。
- 真实体系快速性能测速：NPT 后用生产 TPR 测试最多 5 组 `-ntmpi/-ntomp/-nb/-pme/-bonded/-update/-gpu_id` 组合，界面显示组进度，按 `ns/day` 选用本轮最快参数，并导出 Markdown/CSV/JSON 排名；可关闭或调整步数。
- 图形界面一键执行 `validate → prepare → EM → NVT → NPT → production → analyze → report`，并从增长中的 GROMACS 日志实时计算进度和 ETA。
- 独立「分析模块」：无需先跑模拟，直接导入外部 GROMACS 文件（TPR + 轨迹，可选 EDR/索引/坐标），自动识别拓扑、轨迹与配体残基并在运行前报告缺失/不匹配；可运行 RMSD/RMSF/Rg/SASA/氢键/距离/接触/DSSP/PCA/聚类/DCCM/自由能盆地以及完整时间范围 MP4。长轨迹默认均匀分析最多 5000 帧，可改为全部帧，并可设置分析 CPU 线程；VMD 会话另行保留每一个保存帧，不受该抽样设置影响。界面显示逐阶段进度、已用时间、ETA 和实时日志，可安全停止并续算；输出 CSV、抽帧审计 JSON、可编辑 SVG、PDF、600 dpi TIFF 和 300 dpi PNG。GUI 与命令行 `autogmx analyze <文件…> -o <输出> --select …` 共用同一后端。
- 「环境管理」页：检测 WSL2、Linux 发行版、Miniforge/Conda 及 ACPYPE/AmberTools/Open Babel 等配体工具的状态表，并可一键创建/修复配体参数化所需的 WSL Conda 环境（只在用户空间、安全命令构造、装完自动复检），另可打开 WSL 终端、复制安装命令、导出诊断报告。
- 自动识别蛋白/小分子配体；WSL/Linux 完整环境包含 ACPYPE、Open Babel、AmberTools 和 xTB，用于 AMBER+GAFF2 参数化及可选底物单点 QM。原生 Windows 因 conda-forge 不提供 win-64 AmberTools，**GROMACS/GPU 保持原生、AmberTools/ACPYPE 自动在 WSL2 中调用**（自动检测发行版、可选激活 Conda、`F:\…`↔`/mnt/f/…` 路径转换、安全命令构造），由 `execution.ligand_backend`/`wsl` 配置控制；也可继续走“导入已审定参数”路线。
- 快速/全盘扫描发现合格 GROMACS 2020+ 后自动切换为 `existing`；显示并锁定所选 `gmx` 路径，安装时直接复用，只创建 AutoGMX Python/GUI 环境，不重复下载 GROMACS。是否支持 GPU、C-rescale、DSSP 等功能由实际帮助/MDP 能力决定。
- RMSD、RMSF、Rg、氢键、距离、接触、SASA、温度/压力/密度/势能、DSSP、聚类、PCA、PC1–PC2 概率自由能景观。
- Cα 动态互相关矩阵（DCCM，由 `gmx covar` 协方差归一化）与残基最小距离/接触矩阵（RDCM，`gmx mdmat`）；两者输出 SVG/PDF/TIFF/PNG 热图与原始 `.npz`，并写入报告与 `analysis_summary.json`。
- 实时错误诊断：图形界面运行日志实时标出识别到的错误并给修改建议；失败时写 `reports/error_report.md`（原因+建议+最后一条失败 gmx 命令输出）。体相盐支持 NaCl/KCl/NH4Cl 与"纯水（无额外盐）"；"自动查找配体参数"在输入目录及常见子目录搜索匹配的 ITP/GRO 自动填入。
- 联网从 RCSB 化学组分库按三字母码直取配体权威结构（`<CODE>_ideal.sdf`，固定主机/超时/大小上限/缓存/校验、不登录不上传），再用 Open Babel + ACPYPE 自动生成 GAFF2 拓扑（仅 AMBER，原生 Windows 经 WSL2）；图形界面一键完成。
- 对 `UNL/LIG` 等未知残基，可从当前选中坐标分离配体，在同一份目标 pH MOL2 上统计元素、推断键图并生成规范 SMILES/InChIKey，随后反向检索 RCSB CCD。唯一 InChIKey 命中才显示为精确候选；图搜索命中还会经过重元素组成过滤，且不会替换当前对接构象。
- 可选第三方 `gmx_MMPBSA` MM/PBSA/GBSA；可在高级参数中直接选择独立环境里的可执行文件，留空时依次使用已登记的分析环境、环境变量和 PATH。结果明确标记为端点近似。当前上游安装说明要求 GROMACS `<2026`，AutoGMX 检测到 2026 时会停止该可选步骤，不影响基础分析/PCA/FEL。
- XVG 自动输出可编辑 SVG、PDF、600-dpi TIFF 和 300-dpi PNG；克制配色、白底、可追溯 CSV/XVG 与 Markdown/HTML/PDF 报告遵循同一科研出图规范。

工作流主链与 GROMACS 官方典型流程一致：`pdb2gmx → editconf → [insert-molecules] → solvate → grompp/genion → grompp/mdrun`。所有 `grompp` 均保持 `-maxwarn 0`；命令详情以本机 `gmx help <command>` 和 [GROMACS 官方文档](https://manual.gromacs.org/current/)为准。

## 系统要求

- Windows 10/11、Linux 或 macOS；GROMACS 与 GUI 在当前宿主系统运行。Windows 自动本地构建需要 Visual Studio 2022 C++ Build Tools。
- 自动 ACPYPE/AmberTools 在 Windows 上可选用 WSL2；不启用时仍可导入已审定的配体参数。
- Windows 双击安装不要求预装 Python；开发/命令行源码运行需要 Python 3.10+（推荐 3.12）。
- GROMACS 2020+（推荐使用当前受维护版本）；串行包装器可为 `gmx`，MPI 包装器可为 `gmx_mpi`。
- 足够磁盘空间；100 ns 显式溶剂轨迹通常远大于示例测试。

Ubuntu/WSL 可先安装发行版版本：

```bash
sudo apt update
sudo apt install gromacs
gmx --version
```

需要更新版本、CUDA/SYCL 或集群 MPI 时，请按 [GROMACS Installation Guide](https://manual.gromacs.org/current/install-guide/index.html)从源码或 Conda 安装。

## Python 环境

Conda：

```bash
conda env create -f environment.yml
conda activate autogmx
```

或在已有 Python 环境：

```bash
python -m pip install -r requirements.txt
```

可选工具按体系安装：

- AmberTools + ACPYPE：AMBER/GAFF(2) 配体路线；安装后确认 `antechamber`、`acpype` 可用。
- Open Babel：MOL2/SDF 转换和 ACPYPE 前的目标 pH 配体形态生成。
- PROPKA/PDB2PQR：用于人工复核蛋白可滴定残基；当前版本不会把预测结果静默改写为力场残基名。
- DSSP：GROMACS 2024+ 使用原生 `gmx dssp`；工作流仍保留 `do_dssp`兼容回退并把失败写入报告。
- `gmx_MMPBSA` + AmberTools：第三方可选工具，仅在启用端点自由能分析时需要；它不属于 GROMACS 官方发行包，参见其[上游文档](https://valdes-tresanco-ms.github.io/gmx_MMPBSA/dev/installation/)。

## 快速开始

交互初始化：

```bash
python md_workflow.py init --input docking_complex.pdb --output md_project
```

兼容简写：

```bash
python md_workflow.py --input docking_complex.pdb --output md_project
```

初始化后先审阅 `md_project/config/project.yaml` 并运行 `validate`；任意数量已选目标组分的 PDB 和电荷报告会在 `prepare` 成功后生成。依次运行：

```bash
python md_workflow.py validate --config md_project/config/project.yaml
python md_workflow.py parameterize --config md_project/config/project.yaml  # 可选：仅拓扑
python md_workflow.py prepare  --config md_project/config/project.yaml
python md_workflow.py run      --config md_project/config/project.yaml
python md_workflow.py analyze  --config md_project/config/project.yaml
python md_workflow.py report   --config md_project/config/project.yaml
```

一条命令继续所有未完成阶段：

```bash
python md_workflow.py resume --config md_project/config/project.yaml
```

仅运行 NVT 到生产期、跳过自由能：

```bash
python md_workflow.py run --config md_project/config/project.yaml --from nvt --to md
python md_workflow.py analyze --config md_project/config/project.yaml --skip-free-energy
```

状态：

```bash
python md_workflow.py status --config md_project/config/project.yaml
```

## 最小短程示例

示例由两个标准短肽链组成，不需要小分子参数；它只验证软件链路，不具备科研采样意义：

```bash
python md_workflow.py validate --config examples/minimal.yaml
python md_workflow.py prepare  --config examples/minimal.yaml
python md_workflow.py run      --config examples/minimal.yaml
python md_workflow.py analyze  --config examples/minimal.yaml --skip-free-energy
python md_workflow.py report   --config examples/minimal.yaml
```

## 输入与配体参数

PDB 应只有一个明确构象，保留正确 chain ID、residue name、atom name 和元素列。程序保留 blank/A alternate location，并报告其他构象。缺失重原子、异常键级和共价连接不能仅由坐标可靠推断，必须在 `pdb2gmx/grompp` 前人工修复。

配体导入（默认且最稳妥）：

```yaml
ligand:
  parameterization: import
  forcefield_family: charmm   # 必须按参数包来源人工填写，不能由目标力场反推
  residue_name: LIG
  net_charge: -1
  itp: /absolute/path/ligand.itp
  gro: /absolute/path/ligand.gro   # 可省略；省略时从对接 PDB 坐标生成
  prm: /absolute/path/ligand.prm   # 仅拓扑需要时提供
```

程序检查 ITP/GRO 原子数、原子名称/顺序、总电荷和 molecule type。GRO 坐标必须与 ITP 顺序完全一致。导入时必须根据生成工具/参数包人工声明 `amber`、`charmm` 或 `opls`；程序要求它与系统力场家族一致，不会从目标力场反向替参数“贴标签”。显式 PRM 和 ITP 内参数会在所有 `moleculetype` 前合并，相同定义去重、冲突定义停止；未声明的嵌套 `#include` 也会在 `grompp` 前停止。CHARMM36 只能配 CGenFF/CHARMM 路线，OPLS-AA 只能配 LigParGen/OPLS 路线；禁止未经转换混合 AMBER、CHARMM、OPLS。

AMBER + ACPYPE：

```yaml
forcefield:
  protein: amber99sb-ildn
  ligand: gaff2
ligand:
  parameterization: acpype
  net_charge: -1
```

这一路线会调用 Open Babel 和 ACPYPE/AM1-BCC。自动结果仍须检查电荷、质子化/互变异构体、缺失参数和异常 GAFF 类型。高惩罚 CGenFF 参数、共价配体和金属配位不会自动接受。

原生 Windows 不再把 ACPYPE 当作默认能力。ACPYPE 预检会同时确认 `obabel`、`acpype`、`antechamber`；缺任何一个都会在开始建拓扑前停止并提示切换到 WSL2/Linux。仅有 `obabel.exe` 不能完成 AM1-BCC/GAFF2 参数化。

### CHARMM-GUI 公共目录联网查询

图形界面的“联网查询 CHARMM-GUI CSML（只读）”只把本地元素/残基指纹用于检索公开目录，不上传坐标。结果始终标记为候选，不会改写配置、电荷或拓扑。对 NADP(H) 一类 PDB，公开库可能同时给出氧化态 NADP/NAP（−2 e）和还原态 NDP/NDPH（−3 e）；PDB 通常不足以区分氢化/键级，必须结合实验化学状态人工确认。确认后应在 CHARMM-GUI Ligand Reader 获取完整、同一力场家族的 GROMACS 参数包，再走导入路线。不得把 CHARMM 参数直接拼进 AMBER/GAFF 或 OPLS 体系。

联网失败不会阻止离线导入。缓存只保留公开目录元数据 7 天；程序不实现未公开的 Ligand Reader 表单接口，不接收或保存 CHARMM-GUI 密码。

### 经审定的有机共溶剂

示例（文件必须与 `amber99sb-ildn` 同属 AMBER 家族）：

```yaml
environment:
  solution:
    category: organic-solvent
    component: DMSO
    amount: 5
    unit: "% v/v"          # 也可为 "% w/w" 或 "mol%"
    incorporation: automatic-reviewed
    neutralize: true
    itp: /absolute/path/dmso.itp
    gro: /absolute/path/one-dmso.gro
    prm: null
    molar_mass_g_mol: 78.13
    density_g_ml: 1.095
    forcefield_family: amber
```

GRO 必须只含一个中性、单残基共溶剂分子，且原子名称/顺序与 ITP 完全一致。程序先生成纯水参考盒估算分子数，再依据 [GROMACS 官方 mixed-solvent 指南](https://manual.gromacs.org/current/how-to/topology.html#mixed-solvent)把共溶剂插入空余体积、补水和中和；`04_solvation/organic_cosolvent_composition.json` 保存请求值、分子数、实际含量与偏差检查。有限盒和整数分子数导致偏差超过阈值时，最终报告会建议增大盒子或复核装箱。

可选自动参数化：把上例中的 `itp/gro/prm` 换成 `parameterization: acpype` 与 `smiles:`（预设自带 SMILES，可省略），程序会用 Open Babel `--gen3d` + ACPYPE/AM1-BCC 自动生成单分子 GAFF2 拓扑，走与 AMBER 配体相同的经验证链路；仅限 AMBER 蛋白力场，需 `obabel`、`acpype`、`antechamber`，生成后仍执行单残基/中性/命名校验。NH₄⁺ 一类分子离子同理用 `parameterization: acpype` 加 `smiles: "[NH4+]"`。自动 GAFF2 属通用力场估计，正式研究前应复核。

NH₄Cl 示例：`category: ion`、`component: NH4Cl`、`amount: 150`、`unit: mM`、`incorporation: automatic-reviewed`，同时设置 `itp`、`gro`、`forcefield_family`、`molecular_ion_charge: 1`、`counterion: CL`、`counterion_charge: -1`。NH₄⁺ ITP/GRO 必须描述一个单残基分子且拓扑电荷为 +1 e；软件不会把 NH₄⁺ 伪装成一个原子。

## 配置要点

- 图形界面的“生产期时长”可直接选择数值、`ps/ns/μs` 单位以及 1/10/50/100/200/500 ns、1 μs 常用预设；界面实时显示按 2 fs 步长换算的 GROMACS 步数。
- YAML 时间支持数值默认单位和字符串：`100 ps`、`10 ns`、`1 us`；程序严格换算为整数步数。短于 100 ns 的图形界面项目会将分析起点自动设为总时长的 20%，避免超出轨迹范围。
- `environment.salt` 独立记录体相 NaCl/KCl 和中和策略；`environment.solution` 仅记录额外多原子离子或有机共溶剂，因此二者可同时存在。
- 导入配体必须在 `ligand.forcefield_family`（多配体时为每个 `ligands.<id>.forcefield_family`）显式记录参数包来源，并与系统家族匹配。
- `components.primary_ligand` 明确指定最终分析配体。普通模式只允许一个候选小分子进入一次 MD；真实的同时多配体复合物必须显式设置 `components.allow_multiple_ligands: true`。辅因子仍可作为其他已审定组分保留。
- `UNL` 是 RCSB 的未知配体占位符（无原子、键和参考坐标），不能用于 RCSB→ACPYPE。此类对接配体应直接使用选中构象，或提供真实 CCD 代码、SDF/MOL2/SMILES 和正确净电荷。
- “反向识别并生成当前配体的 GROMACS 参数”会先记录元素式，再从 Open Babel 推断的完整键图生成规范 SMILES/InChIKey。分子式相同不等于同一化合物；同分异构体、立体化学、质子化/互变异构体和净电荷仍须复核。即使数据库命中，ACPYPE 仍使用当前所选构象，不改用 RCSB ideal 坐标。
- 非零有机共溶剂使用 `incorporation: automatic-reviewed`，并要求 `itp`、单分子 `gro`、摩尔质量、密度和与系统一致的 `forcefield_family`；缺少任一审定条件时预检停止，不会退化成纯水模拟。
- 旧式 `MgCl2_mM`、`CaCl2_mM` 或混合盐字段仍会安全停止；自定义分子离子路线只接受一个经审定的分子离子组分及一个受支持的单原子反离子，并严格检查整数化学计量。
- `simulation.replicas > 1` 时 EM 共享，但每个重复独立生成速度并分别 NVT/NPT/MD。
- `hardware.use_gpu: true` 会为 `mdrun` 请求 GPU 非键、PME、bonded 和 update；本机 GROMACS 构建和硬件必须支持这些选项。
- `free_energy.enabled: false` 为默认。启用前确认轨迹、拓扑、组编号及独立第三方环境适用于 `gmx_MMPBSA`；可在界面中指定其可执行文件，AutoGMX 会把该目录加入子进程 PATH，便于工具找到同环境的依赖。当前不得把它静默套用到 GROMACS 2026。

## 断点续跑与防覆盖

每个计算步骤完成后在 `.checkpoints/` 写入配置 SHA-256、输入内容指纹、预期输出清单和输出内容指纹。续跑前会重新核对这些记录；同名文件被替换、截断或输出集合变化时停止，避免把不同运行误当成已完成。旧版标记在首次验证成功后会原子升级。所有预检另写入 `.checks/*.json` 和追加式 `logs/checks.jsonl`；配置、输入文件内容与检查产物都未变化时直接复用 `config/validation.json`，不重复探测。安装/环境在项目外发生变化后可用 `--force-recheck` 明确重检。每个配体的参数化成功或失败记录在 `reports/ligand_parameterization.json`，成功产物按输入指纹保存在 `.parameter_cache/ligands/`，后续拓扑重试不会重复参数化已经成功的配体。当前配体自动路线另写 `ligand_structure_descriptors.json` 与 `ligand_identification.json`；RCSB 反向检索按结构指纹缓存 7 天，网络失败短时缓存并保留原因，不会在同一输入上连续重复查询。

生产阶段已有 `.cpt` 时使用同一 `-deffnm` 执行 `mdrun -cpi <stage>.cpt -append`。如果发现输出存在但没有匹配标记，程序拒绝覆盖；请先备份/移动旧目录，或恢复与原配置匹配的项目。

GROMACS checkpoint 的追加限制和校验规则见[官方“Managing long simulations”](https://manual.gromacs.org/current/user-guide/managing-simulations.html)。不要编辑或删除待追加运行的既有输出。

## 输出目录

结果按 `parameterization/run_XXX`（仅拓扑按钮）、`01_structure`、`02_topology`、`03_box`、`04_solvation`、`05_ions`、`06_em`、`07_nvt`、`08_npt`、`09_md`、`analysis`、`plots`、`reports`、`logs` 分层。`01_structure` 按实际选择生成 `component_1.pdb`、`component_2.pdb`……，并生成 `component_charges.json` 和 `component_charges.csv`；PDB 的 `REMARK 951` 也写入拓扑净电荷及来源。

## 常见错误

- “GROMACS was not detected”：在同一 shell 中先运行 `gmx --version`；MPI 安装可使用 `gmx_mpi`。
- “ligand lacks topology parameters”：提供经审定的 ITP/GRO/PRM，或安装 AmberTools/ACPYPE 并选 AMBER 路线。
- ACPYPE 在 `setResNameCheckCoords` 报 `StopIteration`：输入 MOL2 没有可解析原子/残基，常见原因是误用 `UNL`。新版会提前给出明确错误；换真实结构或直接参数化所选对接配体。
- “Incompatible force fields”：不要把 GAFF2 直接并入 CHARMM36m 或 OPLS-AA。
- “untracked outputs already exist”：程序正在保护旧结果；移动旧目录或使用原配置/标记恢复。
- `grompp` 未识别残基：先修复命名/缺失原子或建立正规非标准残基参数，不要用 `-maxwarn` 掩盖。
- LINCS、NaN 或爆炸：检查原子重叠、质子化、电荷、参数、时间步长和位置限制；当前流程将其列为 ERROR/FATAL。

## 正确解释自由能和稳定性

PC1–PC2 “自由能景观”来自构象概率 `ΔG = −RT ln P`，描述所采样坐标上的相对构象分布，不是绝对结合自由能。MM/PBSA/GBSA 是端点近似，适合在一致方案下谨慎比较；单轨迹法可能低估构象重排，熵项昂贵且误差大。严格 FEP/TI 需要两个明确定义的化学状态、原子映射、混合拓扑、λ 窗口和重复采样，当前版本不会自动声称完成。

RMSD 平台不等于结合强、亲和力高或有生物功能。应结合重复模拟、相互作用占有率、配体位置、收敛/不确定度和实验信息解释。

## 已知限制与扩展方向

- 对接构象可能不是真实结合构象；所有结论依赖起始结构、固定质子化、力场和采样时间。
- 当前不是 constant-pH MD；pH 用于选择/记录固定状态，配体形态和可滴定残基必须复核。
- 有机共溶剂需要可靠坐标和参数；本版本只从经审定的中性单分子 ITP/GRO 自动装箱，并报告请求值与最终实际值，不为自定义溶剂猜测参数。
- 共价配体、金属中心、血红素、铁硫簇、复杂辅因子通常需要人工参数化。
- 膜蛋白必须先用 CHARMM-GUI、INSANE 等膜构建工具生成经过审定的膜体系，不能直接走普通水盒流程。
- 自动接触分析目前提供距离/氢键层；盐桥、π–π、阳离子–π和金属配位可在后续接入 MDAnalysis/ProLIF 并逐类验证。
- 多重复会逐条轨迹独立分析并输出等权联合报告；联合 XTC 只用于查看和共同构象模型，不是连续动力学轨迹。
- 建议后续增加作业调度器（SLURM）、膜体系入口、严格 FEP/TI 项目生成器和人工审批界面。

## 测试

```bash
python -m pytest -q
```

单元测试不会启动长时间生产模拟；GROMACS 集成测试只有在环境显式提供 `AUTOGMX_RUN_GMX_TESTS=1` 时才应启用。


## 自定义 GROMACS 安装目录

可视化安装器现在提供“GROMACS 安装目录”选择框。留空时沿用自动位置；也可在命令行中使用：

```powershell
python install.py install --mode auto --prefix "D:\AutoGMX-runtime" --gromacs-prefix "D:\GROMACS-AutoGMX" --yes
```

- **WSL 模式**：自动将 Windows 路径转换为所选 WSL 发行版内的路径。
- **Micromamba 模式**：GROMACS 与其科学依赖安装在所选隔离环境目录中。
- **源码模式**：所选路径直接作为 `CMAKE_INSTALL_PREFIX`。
- **existing/system/docker 模式**：不会移动外部或系统管理的 GROMACS；所选目录仅记录在计划中或被忽略。

## 项目控制台（0.6.10）

PowerShell 可调用 AutoGMX 专用控制台（不是任意系统终端）：

```powershell
autogmx console --config "D:\my project\config\project.yaml" status
autogmx console --config "D:\my project\config\project.yaml" logs --tail 100
autogmx console --config "D:\my project\config\project.yaml" run --from md --to md
autogmx console --config "D:\my project\config\project.yaml" stop
```

GUI 的“控制台”标签页提供同样的项目级命令和实时输出。`stop` 只表示安全停止请求已发送；请用 `status` 查询退出情况。
# Linux 服务器 CLI 发行版

`server/` 提供无 GUI 的 Linux 安装、诊断、后台运行和 Slurm 模板。服务器端使用已有 GROMACS 或管理员指定的可执行文件，不携带 Windows runtime；请在服务器上重新 benchmark。

“无任何外加盐”会同时关闭 bulk NaCl/KCl 与非零附加分子盐，但自动中和仍可按净电荷加入必要离子。最终报告分别列出体相盐离子、分子离子反离子和中和离子。
