# AutoGMX 自审边界修复设计 — 2026-10-12

状态：用户已确认口头设计；本文经过规格自审，待用户核对书面设计。尚未实施、重跑测试、修改版本、打包或推送。

审查基线：AutoGMX v0.6.34，分支 `autogmx-v0623-analysis-v12`，提交 `0c20bbfab6302a5ac66caf3bed8f9c538f657df8`。原只读报告及失败复现保存在本机 `D:/autogmx/reports/AutoGMX-v0.6.34-self-review-20261012-01.md`；路径是本机证据位置，不是便携配置。

## 1. 目标、方案和范围

关闭已确定复现的四项边界缺陷，不改变 MD/分析算法：

1. P1：命令输出受环境变量影响，但环境没有进入缓存身份。
2. P1：报告逐图正文已使用冻结结果，PCA、轨迹能力和实际帧来源摘要仍读取未绑定的 `standard` 数字。
3. P1：父进程超时或停止后，继承 stdout/stderr 的后代可能让输出排空无限等待。
4. P2：一个非时间数据点被错误解释为一个 MD 时间帧。

采用已批准的“保守证据闭合”：给命令身份补足执行环境证据；给摘要建立生产冻结与消费投影边界；给停止后的输出读取独立期限；修正显式非时间语义的优先级。按四个独立可测试单元实施，每项保留 RED，完成 GREEN 和相邻回归后再整合审查。

比较过的替代方案是直接禁用受影响的缓存、删除摘要显示并仅缩短等待。这能局部止损，但丢失复用与有用文本，也不能建立统一的身份和来源契约，因此不采用。不要借本任务整体重构 runner/report、添加新的通用调度框架或清理历史证据。

## 2. 全局约束

- 维护源码、Git、测试源和受版本控制的设计/更新文档留在当前源码仓库。
- 全部新增生成物放在 `D:/autogmx`：测试目录、缓存、字节码、TEMP/TMP、Matplotlib 缓存、原始日志、JUnit、诊断脚本、报告、证据、构建及归档。使用本机 `D:/autogmx/scripts/Run-AutoGMXTests.ps1` 并指定唯一 RunName；不得把此宿主路径写进便携项目配置。
- 不删除或覆盖既有 RED、旧失败记录、迁移证据、`None/` 和无关草稿；不绕过权限拒绝，不遍历重解析点。
- 不更改科学 validator、TPR、力场、SASA probe/半径、PBC/拟合/抽帧算法、来源角色和 hash 门禁，也不为通过测试全局屏蔽 warnings。
- INVALID/SUSPECT/BLOCKED/LEGACY_UNVERIFIED 不晋升为正常科学成功；未知实际帧数不能用计划帧数补齐。
- 本轮不自动推送或重新打包。设计提交不改 v0.6.34；完成修复后按既有版本同步策略处理版本，不在设计阶段制造已发行声明。
- 本机 Python/模拟命令回归与真实 UU GUI、GROMACS、MD、Linux/HPC 验证分开报告；未执行的项目明确标记 NOT RUN。

## 3. 单元 A：执行环境进入命令缓存身份

### 数据流与接口

`run()` 在查询断点前构造一次有效环境快照：继承的 `os.environ` 加显式 `env` 覆盖。身份计算和 `Popen` 使用同一份快照，不分别读取可变的宿主环境。平台的环境键大小写语义必须与实际执行映射一致。

`workflow/runner.py` 的普通 identity 和 exact-scope `scientific_identity` 均加入版本化环境证据。证据只保存整个规范化有效环境的 SHA256 摘要及格式版本，不保存变量名和值的清单。摘要不是加密或低熵秘密的保密保证；禁止在新增日志、checkpoint 或异常中输出有效环境原文。原来仅记录安全字段的日志策略不能扩大成记录全部覆盖。

`inspect_resume_checkpoint()` 和 `can_resume()` 增加向后兼容的可选关键字 `env=None`，沿用与 `run()` 相同的合并/摘要规则；既有无 env 调用仍按当前继承环境检查。涉及 `analysis/input_binding.py` 等包装的调用链一并验证，不让预检与执行身份分叉。

### 复用和兼容

- 有效环境相同且原有命令、输入、backend 和输出校验全通过时，允许复用。
- 显式或继承环境发生变化时，普通/exact-scope 两种路径均不得命中原 checkpoint。
- 初版不豁免线程数、GPU 开关、临时路径、语言或其他所谓“只影响性能”的变量；没有独立等价证据就保守失效。这可能降低跨环境/跨位置复用率，是本轮选择的安全代价。
- 缺少受支持环境证据的旧 identity 不复用，不因 full source hash、版本迁移或 portable comparison 而自动补写为已证明一致。旧 marker 保留；重算成功后才写新 marker。
- executable 身份必须对应实际执行选择。PATH/工作目录/显式 executable 的解析差异不能凭宿主默认 PATH 假定一致；无法证明选择一致时不得复用。
- 只读预检保持只读，不写迁移 marker、不获得运行租约，不改变结果或原输出。

### 验收

将已保存的 environment-A/B 外部命令复现转为维护回归，覆盖 ordinary/exact-scope、显式/继承覆盖、相同有效环境命中、环境顺序无关、旧证据拒绝、无明文泄漏、预检/执行一致和 PATH/backend 选择。原输入/输出内容、same-size replacement、portable 与版本迁移回归继续有效；若旧测试默认允许无环境证据复用，改为明确检验拒绝，而非移除用例。

## 4. 单元 B：冻结摘要证据，关闭 `standard` 数字旁路

### 生产和冻结

沿用 `AnalysisResult`、`AnalysisResultRegistry`、`RunProvenance`、metadata references 和发布事务，不增加可以冒充数值结果的 publication-control 行。为现有 result-local `details` 增加版本化报告证据字段，由生产适配边界在冻结前写入；它随现有 result-set digest 一起受保护。

生产侧保留三类有用证据：

- PCA：继续使用当前结果局部的 `scientific_validation.details.diagnostics`，记录来源及结果状态，不把 `standard.pca_diagnostics` 当成另一个权威来源。
- 轨迹能力：冻结本次已物化、已测量的能力记录；计划/preflight 记录不得改名为实际观测。
- 指标帧来源：把当前 outcome 与其精确轨迹角色、source/hash、实际读取状态、实际帧数及采样策略绑定后，冻结到对应结果；多对象/多来源必须精确匹配，不用结果顺序或第一个同名对象猜测。

`analysis/standalone.py` 和 `analysis/pipeline.py` 在已有准入/读取/适配阶段提供证据，`analysis/legacy_result_adapter.py` 在冻结边界规范化并关联；必要的共享核验/投影逻辑放在小型 Qt-free 模块。不能仅将原 `standard.frame_sources` 原样复制进冻结结果就宣称来源已验证。数值前提至少包括本次来源关联、SHA256 与角色一致、实际 reader 的 OK 状态；帧数必须是非负整数，不接受 bool、计划数或未观测估算。

冻结证据以现有 run/execution lineage 为准。摘要的来源冲突、无唯一匹配、坏 schema/hash 或 reader 不可用都保持未知，并给可追踪原因；不修改原 AnalysisStatus。无有效结果的空选择不能凭摘要创建新的科学发布。

### 消费、显示与旧 API

`analysis/scientific_report.py` 从当前 `FrozenAnalysisResultRegistry` 投影摘要。调用签名仍可接受 `standard` 以兼容旧调用的非科学描述信息，但上述 PCA、轨迹能力、帧来源数字不得从它回填。

- 有本次绑定证据时保留中文能力说明、PCA 诊断和实际帧来源表，不以全面隐藏摘要替代修复。
- 没有冻结证据时明确写“未知/未记录”，不宣称“仅来自已读取证据”却发布外部值。
- PCA INVALID/SUSPECT 仅可展示被清楚标记的失败/诊断证据，不给正常 HIGH 可信度、收敛或成功结论。
- 汇总公共轨迹能力须对各结果的冻结证据做一致性检查；冲突保持未知，不能选第一个值。
- `analysis_frame_sources.json`、Markdown、HTML、PDF 及 report trace/manifest 使用同一个冻结摘要投影，记录 result_key 和 run/execution 关联。renderer 不读取原始 XVG 重算、不读旧 summary 数字或外部 capability 文件恢复缺失信息。
- 旧冻结 snapshot 缺此字段时仍可渲染逐图证据和缺失说明，不伪造新的绑定证据。metadata references 展开继续使用现有严格解析和指针保护。

### 验收

保留 INVALID PCA snapshot 加未绑定 HIGH/cosine/count 输入的原 RED；验证注入数字在 MD/HTML/CSV/JSON/PDF 的科学摘要中均不出现，状态与 result-set digest 不被改变。增加有合法冻结证据时中文摘要仍显示、旧缺证据显示未知、SUSPECT 诊断限制、来源冲突/多对象、计划帧数拒绝、冻结后输入字典修改无效、metadata reference 和两条生产路径一致性测试。PDF 用真实生成/文本提取测试；缺所需依赖则显式 skip，不称为通过。

## 5. 单元 C：停止后的 bounded drain

### 生命周期与时间预算

普通 timeout、用户 safe-stop、显式 force-stop 仍是不同事件，保留已有进程所有权、fresh checkpoint 校验和状态分类。输出 EOF 不是 safe-stop 成功条件，也不能替代停止控制器给出的结果。

两种执行路径都以 monotonic 时间设独立 post-exit/post-stop drain 期限，默认 0.5 秒：父进程已经退出但管道未 EOF，或现有停止流程已经给出终态后开始计时；普通 timeout 的短启动宽限与既有 safe-stop 等待预算仍分别计数。父进程先退出、timeout 尚未触发的继承管道场景也必须有期限，而非只修 kill 分支。

在排空期限内保留已收到的输出；停止后继续读取的新增保留量每流最多 1 MiB。这个上限只针对停止/退出后的读取阶段，不截断正常运行中供下游解析的成功命令输出。超过时间或容量时显式标记 `COMMAND_OUTPUT_INCOMPLETE`，并在 `CommandResult` 和命令记录中以向后兼容字段表示输出完整性及原因，不滥用已有 `diagnostics_available` 的缓存诊断含义。

### 安全返回和清理

- 非 streaming 路径不能在停止/退出后调用无期限 `communicate()`；streaming 路径不能无限等待“两管道 EOF”。
- 退出后的 reader/writer/dispatcher join 使用同一个剩余预算，不能每个线程额外叠加 2 秒或无期限 join。
- 截止时切换到有界丢弃/清理模式，不再增长日志队列；不能从主线程调用可能阻塞在 reader 锁上的 pipe close，使上界失效。
- 无 EOF 但父进程退出不代表应杀后代。仅由现有所有权机制证明、且停止请求授权的进程可采用原控制器规则；不能按 PID 猜测、杀全局进程树或把 safe-stop 升级为 force-stop。
- 无所有权后代若仍持有管道，必须明确记录输出不完整和清理限制；后台清理不能阻塞调用者，不允许新增无界内存保留。保留原安全停止失败/超时的活进程所有权与重试能力。
- timeout 仍返回 124，取消/停止与 callback failure 保持现有契约。父进程正常退出但输出排空不完整时，保留真实 exit code 并明确 `output_complete=False`；需要解析完整 stdout 的调用者不能把截断内容当成完整诊断。输出不完整时不发布新的命令成功 checkpoint，不因 exit code 0 或输出文件存在而绕过此限制；用户停止后的 fresh MD checkpoint 仍按原独立校验规则分类和保留。

### 验收

将原 0.7 秒 timeout、有限 3 秒继承管道后代的两条 RED 转为维护测试：在正常调度下 2 秒内返回 124，不等后代 EOF，保留早期输出并标记不完整。再覆盖父进程正常先退出、两种后端、大量输出背压、callback failure、停止 dispatcher 完成与 EOF 的竞态、safe-stop 与 fresh checkpoint。时间预算逻辑增加可控时钟测试，避免只靠一条机器负载敏感的 wall-clock 断言。测试子进程有限且只在 D: 生成物；不得遗留常驻测试进程。

## 6. 单元 D：非时间单点语义

`analysis/frozen_report_projection.py::_basis()` 先处理显式 `NON_TEMPORAL`，采用受支持的 clusters/histogram_bins/residue_or_atom_positions/eigenmodes/matrix_cells 等 basis；缺有效 hint 时仍是 `non_temporal`。

只有显式 SNAPSHOT，或明确 TIME_SERIES 且确为单个观测时间点，才走 snapshot。没有明确时间语义的旧数据，即便 n_points/n_frames 为 1，也不推断为一个 MD 帧，使用保守 frozen_result/未知说明。实际时间单帧继续不评估 SD/CI/ESS/ACF、漂移和收敛。

单簇、单箱、单残基位置保留 canonical mean/min/max 等可用描述统计；不得错误清空它们或从不存在的 `value` 生成“单帧数值”。单箱仍说明统计对象是纵轴箱高度，不将其冒称为分布的加权物理均值。

验收覆盖原三类 RED、真实 TIME_SERIES 单点、显式 SNAPSHOT、未知语义单点和多点对照；检查 MD/HTML/CSV/PDF 的 basis、中文解释和数字一致。不得因此改变 canonical statistics 本身或附加时间收敛断言。

## 7. 验证、文档与完成标准

先加入受维护测试源，并使用新唯一 D: RunName 记录其基线 RED；原自审 RED 保留。每项 GREEN 后运行对应已有 runner/checkpoint/stop 或 projector/report/PDF/adapter/publication 回归，再进行整合 diff 审查和源码保全核对。修改过的测试预期必须说明契约改变，不能简单删除历史用例。

完成报告逐批列出测试总数、失败/skip 原因、时间、日志/JUnit 路径，以及实际执行范围。测试均通过但新科学运行未执行时只称源码边界回归闭合，不称整个软件无缺陷或真实科学运行成功。全文档维护在 `docs/updates`；生成的自审/运行报告在 `D:/autogmx/reports`。更新说明追加 dated 状态，不能改写旧“失败/未验证”的历史快照。

本设计不包含已有 SASA type/mass、非有限 geometry offset、V15 unknown-mass、invalid-TPR/netCDF4 日志类别和大型唯一 metadata 写入性能问题的修复；继续披露它们，不宣称“此前全部问题已解决”。

完成标准是四类原复现有维护 GREEN、对应兼容/安全边界与相邻回归通过、没有身份/状态门禁放宽、文档和证据真实一致。发布包、GitHub 推送、UU/GROMACS/MD/Linux/HPC 验证不属于该完成标准，需后续用户请求及实际证据。

## 8. 规格自审

- 无占位实施要求：已规定每项输入、权威来源、拒绝行为、兼容策略及验证对象。
- 缓存环境“全摘要”与旧证据 fail-closed 一致，未给未经证明的性能型变量豁免。
- 报告新增证据纳入既有结果 digest，不另造科学结果或放宽 publication 门禁；冻结本身不替代来源校验。
- drain 期限与安全停止控制器预算分离，明确正常成功输出不被新增容量上限截断，join 不叠加等待。
- 非时间优先、未知语义保守与真实单帧限制没有互相矛盾。
- 四项可分别审查和回归；没有无关重构、自动发布或未运行科学认证。
