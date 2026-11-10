# 首次分析预检与严格解码后台准备

日期：2026-11-10；基线 `78d4f24`，0.6.34 开发分支。承接用户“继续”的修复指令，按此前逐任务实施、独立审查方式执行。

## 问题与目标

当前 `_run_admitted` 在 GUI 调用 `choose_analysis_sampling`，重点残基请求采集还会同步哈希拓扑；冻结后 `_start_frozen_single_analysis` 又在 GUI 严格解码，包含完整拓扑身份检查和目录重建。大型输入会阻塞界面，停止按钮在这段时间也无法响应。

将这些读取纳入已有首次冻结后台阶段。GUI 保持参数快照、单帧确认、对象装配与启动；完整身份校验和科学门槛保留。取消和失败继续等实际生产者退出、日志收尾后释放原租约。

## 实现边界

1. 首次新分析在 GUI 捕获完整参数、所选残基身份和当时的目录指纹；同步私有请求构建接口可保留默认严格行为，但真实 `_run` 不再同步读取拓扑。后台对快照里的目录指纹做完整校验，拒绝失配和旧原子索引，不降低哈希门槛。
2. 复用 `AnalysisResumeIOWorker` 的后台线程、启动门、取消标记和身份注册表，增加仅首次 GUI 入口启用的准备选项；直接 freeze/inspect 调用默认契约保持。保持 `SingleFreezeTask` 对 token、具体 thread/worker、原生退出和失败锁存的校验。
3. 在后台读取轨迹能力，保持同一时窗、参考模式和 `cache_identity=False` 的元数据语义。单帧确认仍由 GUI 展示原提示，后台通过线程安全事件等待回答并检查取消，不跨握手持有 RLock。拒绝或取消不得写冻结请求、状态、清除 stop 或启动科学命令。允许此前已持锁创建的本次会话日志，持有者旧文件保护继续成立。
4. 后台冻结保持原请求格式和输入完整 SHA256；随后用原严格解码器重建领域数据，在 `file_validation_scope` 中保留取消检查点。返回带原冻结请求的准备结果，GUI 不得再调用同步解码后备路径。请求失败已写入的证据保留，按原状态图与错误处理收尾。
5. GUI 等实际冻结/解码生产者退出后，仅使用该任务准备的数据构造科学 worker。跨环境准备等待也绑定同一请求摘要和输出目录，磁盘请求改变须拒绝，不从当前控件采集替代参数。科学 worker 的 `frozen_input_records` 完整身份 preflight 必须继续在任何科学命令之前运行，覆盖解码后输入变化；不能用更早的验证结果替代这道检查。
6. 正常停止、窗口拒绝关闭、迟到/错误/重复消息、start-before/noop/after、日志故障、持续状态保存错误和租约释放失败保持既有已修复行为。不得通过 GUI 阻塞 wait、terminate、processEvents 包装同步读取；后台不访问 QWidget。无新通用执行框架。

## 文件与验证

主要修改 `app/gui/main_window.py` 和 `app/gui/analysis_resume_worker.py`；可增加一个专门的数据/握手辅助模块，避免扩大窗口模块。新增 `tests/test_analysis_single_background_preparation.py`，仅调整实际受影响的既有启动测试夹具，不削弱科学断言。

先写维护回归并运行 RED，再实现、定向 GREEN。使用真实 Qt 事件循环和有界 Event，分别阻塞轨迹元数据、目录指纹/严格解码和残基目录构建，断言执行于后台线程及 GUI 至少五次心跳；不把受控阻塞当真实大型数据基准。覆盖单帧同意/拒绝、等待确认时停止/关闭、目录指纹改变、准备失败、参数快照、环境前后身份、迟到消息和实际退出前锁占用。必须保留直接 worker/inspect、原生启动故障及持续状态写入错误测试。

定向通过后运行一次相关覆盖：新文件、`test_analysis_single_startup_ownership.py`、`test_analysis_persistent_resume_v0627.py`、`test_analysis_verified_execution_preparation.py`，加受影响的单引用模式和残基 GUI 请求节点。先检查真实收集到的节点，再运行；失败只复测具体修改的节点，不以重复全批代替解释。每轮先读完整结果和原生退出码后才能开始下一操作，不并行测试/编辑。

所有新产物使用唯一 RunName 的 `D:/autogmx/scripts/Run-AutoGMXTests.ps1`，生成到 D:/autogmx；源码、测试源码、跟踪说明留在原检出。保留原四项未跟踪内容、历史失败及诊断。当前没有可用的 selected-environment skills，因此不引入新的技能审批步骤。

完成后本地提交、独立审查，必要时修正并定向复审；阶段报告保存 `D:/autogmx/reports/AutoGMX-single-background-preparation-20261110.md`。不推送、打包或升级版本。真实大型轨迹、MD/UU/Linux/HPC 和历史原生退出原因不属于此次源码验证结论。

## 2026-11-10 实施检查点

实际实施基线：`b5e0b474bbcfbc926f0d1a64045fe7a1708718da`（包含本计划）。实施、自审已完成；提交身份与完整命令见 `D:/autogmx/tmp/single-background-preparation-20261110/implementation-report.md`；独立审查由控制代理接续，不将自审称为独立批准。

- 首次入口只快照所选残基目录已有指纹；原同步私有构建器默认仍完整校验。后台执行同样的采样时窗、参考模式与 `cache_identity=False` 预检，校验捕获指纹后冻结输入。
- 单帧问题以原 GUI 提示展示，事件握手不持跨等待锁、不访问 QWidget；取消／拒绝在请求发布前停止。已持有的本任务日志允许留下，竞争持有者文件不受修改。
- `PreparedSingleAnalysis` 显式携带原冻结请求及 `DecodedFrozenExecution`；任务检查发送者、token、根目录、摘要及执行视图／输入记录一致性，原生退出后才装配 worker。GUI 不使用已销毁 worker 字段，也不回退严格解码。环境等待后比较当前磁盘请求与原请求，保留科学 worker 的完整输入验证。
- 严格解码失败保留已发布 request/state，并按原状态图记录 failed/cancelled。原门控、失败锁存、退出屏障、日志尾读和租约释放路径继续使用。恢复／重跑／复制准备机制未修改。
- 原跨线程预检测试改为 GUI QObject 的 queued Slot 调用 `_run`；残基首次运行测试改用真实 QThread 和 AnalysisInputs，保留原科学参数断言。磁盘重建测试显式提供已解码 bundle，仍检查所有有效字段。

按序完成并读完结果：RED `single-background-red-20261110-01` 4 failed／19.47s／shell与native均1（两个GUI线程断言、两个租约前确认断言）；GREEN `single-background-green-20261110-01` 13 passed／10.32s／均0；收集 `single-background-collect-20261110-01` 83项／6.22s／均0；唯一覆盖 `single-background-covering-20261110-01` 83 passed／2 warnings／63.55s／均0。没有并行运行测试或测试中编辑，也没有重复覆盖。

自审检查了默认直接 freeze/inspect 契约、取消握手、领域数据在 QObject 销毁后的存活、请求漂移拒绝、科学 preflight 和原生退出后释放。覆盖包含持续状态写入失败、启动前／后／静默失败、陈旧消息、锁竞争、两种参考模式及残基请求节点。保留两条既有合成 XTCReader `_xdr` 析构 warning，另有可选 netCDF4 warning 和合成 TPR 诊断日志。150ms有界阻塞只验证GUI事件循环继续运行；第三方读取／目录解析内部不能被强制抢占，取消在现有检查点收敛。原四项未跟踪内容与历史失败证据保留。

## 2026-11-10 独立审查与闭合

源码实现 `cf5e7f7769955ae4431fbdb3adbd5b40de9d11d7`，独立审查范围 `b5e0b474bbcfbc926f0d1a64045fe7a1708718da..cf5e7f7769955ae4431fbdb3adbd5b40de9d11d7`。结论 **Spec PASS / Quality APPROVED / Overall APPROVE**，无开放正确性问题；不需要审查修正或额外测试。前面的“待独立审查”检查点由本结论取代，历史RED和警告保持。

审查报告 `D:/autogmx/tmp/single-background-preparation-20261110/review.md`，SHA256 `71F6FEDDFA27313B262E315D54B7A7CC07A6F9B6759C5872BE6356681BEDF686`。阶段总结 `D:/autogmx/reports/AutoGMX-single-background-preparation-20261110.md`，SHA256 `6E815B04252D36DF16C855CFAB35770C395361597E310907EDB5C427F9D4BA1C`。报告均完整回读校验。

覆盖83 passed／2 warnings／63.55s，JUnit83项零失败／错误／跳过、63.541s，shell与native均0，适用于本轮最终源码；它不是仓库全量或真实科学验收。审查核对了后台RLock作用域、具体任务／消息身份、单帧握手、环境等待后的请求绑定、科学worker完整输入复查、原生退出和错误收尾，未重跑测试。仅跟踪文档结项在后，无应用／测试变更；原四项未跟踪内容和D盘历史证据保留。
