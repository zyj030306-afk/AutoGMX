# 0.6.25 重型分析采样与科学中间结果复用（2026-09-28）

- 当前行为以 v0.6.25 源码与本节为准；下文各旧版本条目仅是当时修改记录，不应当作当前采样契约。
- 所选时间窗先完整执行 `whole`、必要时 `nojump`、`center` 和拟合；仅在完整 PBC 重建之后，才对 PCA、聚类、DCCM 的重型 aligned 轨迹执行计划步长的 `-skip`。FEL 由同一 PCA 投影派生；`mdmat` 保持完整 Geometry 轨迹。`max_analysis_frames=0` 保持全帧。
- 修复 v0.6.24 将预计输出帧数当成重型输入帧数、导致上限可能未实际物化的问题。已知重型物化帧数超限会以 `SAMPLING_CAP_NOT_REALIZED` 失败，不会把估计值写成实际值。
- 精确科学文件身份仍为全内容 SHA-256；运行内重复读取、SASA 空间验证、兼容 RMSD 拟合、component-whole 几何遍历、NDX/XVG 解析和同定义 FEL 表面可安全复用。独立运行的指标轨迹来源与物理计数见 `analysis_frame_sources.json`、`analysis_reuse_summary.json` 及报告。真实 GROMACS/HPC 性能仍需用户实测。

# 0.6.11 实时 MD 进度刷新修复（2026-09-08）

- 对增长中的 `md.log` 使用同一文件句柄执行有界尾部读取，读取量最多 8 MiB；短暂共享冲突按 0、20、50 ms 的有限序列重试。
- 明确区分日志缺失、暂时不可读、尾部记录未写完整和有效 Step/Time；监控失败保留上一可信数值及当前失败原因，不再折算为 Step 0。
- 主项目页与首页续跑页共用实时 ETA 跟踪器。只有实际前进的生产 Step 才校准速度，完成期限在正常日志间隔内固定，不使用 benchmark 或历史 `Performance:` 冒充当前生产速度。
- 60 秒没有可信前进时清除数字 ETA，显示进度读取与重新校准状态；收到下一条有效前进记录后自动恢复。
- 本版只读取进度证据，不写入生产日志、检查点、轨迹、能量、TPR 或项目配置；远程正在运行的旧实例未被停止、覆盖或热更新。
- 版本同步为 0.6.11；完整验证、源码包、独立解压测试和 SHA-256 证据当前为 `PENDING`，完成后更新 `PYTHON_TEST_REPORT_V0611.md`。

# 0.6.10 重新设置参数输入框修复（2026-09-08）

- 重新设置参数时保留可编辑复合控件内部输入框的启用状态，修复温度、压力、时长、CPU 和内存输入框变灰、无法键入的问题。
- 新增五项真实 Qt 键盘输入回归，覆盖取消后再次进入；重启 GUI 与停止/预检专项共 26 项通过。
- 使用 `release-20260908-parameter-input-fix` 中的新完整包；此前同版本压缩包不含此修复。

# 0.6.10 停止后预检互锁修复（2026-09-08）

- 修复父进程退出后、子进程仍存活时错误宣告“已停止”的状态：所有子进程退出后才恢复预检/编辑/继续。
- 首页续跑同样等待受跟踪子进程；父进程消失时安全停止入口仍可用。
- 停止超时不再自动 terminate/kill 父进程；改为用户明确选择等待或强制已验证身份的当前项目进程树，WSL 与未知身份保护保持。
- 保存配置前检查活动任务；启动被阻止时恢复可用按钮并说明原因；正常退出后重新启用“重新设置参数”。
- 不修改已有轨迹或检查点；远程旧程序未热更新。详见 `docs/updates/v0.6.10-stop-preflight-20260908.md`。

# 0.6.10 日志问题完整核对补丁（2026-09-07）

- 纠正先前“notfound 即轨迹损坏”的判断：本机使用相同有效 XTC 复现了 Windows 中文路径读取失败。动画现在通过临时英文路径只读别名加载，并在 reader 关闭后清理；已验证中文目录下实际 MP4 编码成功、原 XTC 哈希不变。其他真实读帧错误仍保留诊断，不丢帧冒充成功。
- PCA 两列兼容补齐常规自由能景观、独立 surface-only 选择、CSV 标题和统计说明；显式列索引不再被自动布局覆盖，不伪造时间。独立分析缓存 schema 更新为 4，避免同版本旧报告被误复用。
- 距离批处理在探测支持时使用 `-oav`。每个选择恰好是一对质心，平均值等于该对距离；该输出带选择名称图例，而 GROMACS 2025.1 `-oall` 源码明确未添加 legends。旧版本保持安全回退，不按列位置猜配体。
- 氢键预检仅依据 TPR 显式元素和合法索引跳过 C/H-only 组；缺失元素或存在候选元素时尝试 legacy 验证，不将读取器/元素元数据问题断言成化学事实。原 TPR 不修改。
- `help do_dssp` 退出 2 是旧命令不存在的能力探测；用户两份日志后续 `dssp` 均退出 0，二级结构分析无需重做。
- 保留既有 VMD 2 alpha（vmd2、bin 路径、缺失 vmdinfo 和 -eofexit）修复。

# 0.6.10 完整流程验证（2026-09-08）

- 从最终发布包独立解压后执行全量回归：1958 passed，13 skipped，4 warnings，12 subtests passed。
- 13 个跳过项均因 Windows 当前账户没有符号链接权限；4 条为 MDAnalysis 合成坏 XTC 的已知析构警告。
- 发布包保留 `examples/two_peptide_complex.pdb` 这一小型组件识别样例，避免完整包解压后示例测试缺文件。

# 0.6.10 分析警告恢复修复（2026-09-07）

- 兼容 GROMACS `anaeig -2d` 仅输出 `PC1 PC2` 两列的版本；PCA 投影和自由能盆地分析不再要求时间列，也不改写原始 XVG。
- 氢键分析在新命令或 legacy 回退报告“无供体/受体”时统一记录为 `not-applicable`，不把化学上不适用误报为失败。
- 保留 XDR 动画失败的可恢复诊断：动画跳过不阻断数值分析、图片或 HTML/PDF 报告。
- 新增两列 PCA 与氢键诊断回归测试；相关分析回归共 84 项通过（3 项 MDAnalysis 析构警告，不影响结果）。

# 0.6.10 整合版（2026-09-07）：控制台与文字换行修复

- 将原 ui-wrap-20260906 界面修复纳入正式 v0.6.10 完整压缩包，无需另外应用补丁。
- 运行进度标签按窗口宽度自动换行；Qt 原生滚动容器和动态高度避免长路径／性能摘要被分隔条压缩裁切。
- 安全停止、重新设置参数及报告按钮位于状态滚动区之外，实时日志保持独立滚动。
- 控制台、项目互斥锁、MD 重启归档、cuFFT 安全降级完整保留；不修改运行中的用户项目。
- 压缩包解压后界面相关测试 29 passed；完整回归 1896 passed、1 环境自检失败（短路径单独重测通过）、13 skipped、2 warnings。详见 `docs/updates/v0.6.10.md`。

# 0.6.09：结束本次 MD／重新设置参数

- 针对 GROMACS 2025.1 的 GPU PME cuFFT R2C 错误：关闭 CUDA Graphs 时覆盖继承环境变量，错误报告引导无检查点项目通过归档旧 MD 输出后从已验证 NPT 重新启动。
- 新增干净首次启动的 cuFFT 自动回退：仅当 mdrun 启动前不存在任何阶段输出时，失败后先把 GROMACS 残留文件移到带时间戳的隐藏归档目录，再从头关闭 CUDA Graphs；仍失败则改用 GPU 非键计算＋CPU PME/bonded/update。已有部分输出且无 `.cpt` 时继续保护性停止，不自动覆盖。
- 项目运行页可结束当前生产尝试；首页可载入已有项目后直接重新设置参数。
- 安全停止等待全部已跟踪子进程退出；超时由用户选择继续等待、强制结束或取消。原生进程强制结束仅作用于当前配置对应的工作流及子进程。
- 从原配置填充参数，只更新用户修改的字段；预览通过后台线程核对输入和输出证据，显示各重复的复用/重建阶段、文件清单和大小。
- 归档或永久删除需明确确认；提交失败会回滚文件和状态，崩溃后可以恢复未完成事务。连续重启保留经过验证的上游检查点。
- WSL 中的配体工具仍使用安全停止，不对缺少 Linux 进程归属证据的任务执行强制结束。真实 GROMACS/UU 验证状态见 PYTHON_TEST_REPORT_V0609.md。

# 0.6.10：项目控制台

- 新增独立 GUI“控制台”页与 `autogmx console` 命令行入口；仅接受 AutoGMX 白名单命令，不执行任意 PowerShell/CMD、管道或脚本。
- 控制台支持选择项目、status、logs、validate、prepare、run、resume、analyze、report 和安全 stop；运行输出可实时显示并保存会话日志。
- GUI/CLI 写入型工作流按规范化输出目录共享跨进程运行锁，避免同一项目重复启动；停止请求仍由项目控制文件协作完成。
- 保留原 MD、分析、重启事务和 cuFFT 回退行为；本版本未完成真实 UU 远程 GROMACS 科学验证。

# 0.6.06：常见 PDB 原子记录自动修复与统一项目输出

- 预检、完整准备和独立参数化都会先复制输入结构，再对项目副本执行保守修复；用户原始文件始终不覆盖。
- 同一残基内坐标不同但标识重复的原子会获得确定性的唯一名称；坐标完全相同的重复记录去重；altLoc 按占有率选择；非法名称仅在元素明确时规范化。未知元素、多模型和无法安全判断的化学问题继续阻止自动运行。
- `01_structure/structure_repair.json` 与 `.txt` 记录来源、修复副本、行号、旧名、新名和动作。结构检查点同时保存修复副本及报告路径，续跑仍可审计。
- 参数化、MD、分析和报告统一放在用户选择的一套项目目录中；参数化写入 `parameterization/run_XXX`，GUI 不再要求第二次选择输出目录。
- 使用真实 `best.pdb` 复现 `F/1/NAP/HO3/`，项目副本将两条记录改为 `HO3A`/`HO3B`，原文件 SHA-256 保持不变。

# 0.6.03：分析输入组合的行点击勾选

- 扫描完成后仍保持所有组合默认不勾选；不完整或有歧义的组合继续不可勾选，也不会加载残基目录。
- 点击完整组合行中左侧复选框以外的任意单元格会同时选中该组合、显示左侧勾号并加载其氨基酸列表；再次点击左侧勾选框可把它移出运行队列，当前组合和已加载的残基草稿仍保留。
- 已勾选组合再次点击左侧复选框以外的任意单元格不会取消或重复发出批量选择信号；程序内部恢复当前组合也不会自动勾选。
- 本次修改只桥接用户产生的 Qt `itemClicked` 事件，继续复用原有当前组合和批量勾选信号，不改变分析算法、多聚体聚合、PBC、残基默认项、大论文图采样或输出单位。

# 0.6.02：统一多聚体 MD、分析、大论文图与 VMD

- 项目页和独立分析页自动检测多条蛋白链并默认勾选；用户人工选择按项目/数据集保留。该选项不添加链间约束或虚拟键，不改变生产 MD 势能函数。
- 新建 `Multimer_Aggregate`：包含全部蛋白链和全部已选配体，不包含水和离子；输出轨迹仍为完整 `System`。传统 `Complex` 仍表示全部受体＋主配体，未被重定义。
- 独立/批量分析新增每套输入组合独立保存的“主配体（用于 Complex）”选择，默认取首个检测到的配体。`Complex` 严格写为全部受体链＋当前主配体；`Multimer_Aggregate` 仍含全部已选配体。非法选择在调用 GROMACS 前停止，更换主配体会隔离缓存。
- 自动分析、独立/批量分析、所选残基、大论文图、动画和 processed VMD 共用 `whole → cluster(Multimer_Aggregate) → mol-center → rot+trans fit`。聚合组指纹、模式、缓存或运行索引不一致时立即停止，不回退旧单体结果。
- 传统 `Ligand_<resname>` 分析与多聚体 `Ligand_Component_N` 分量输出分流，逐组件结果不再被传统配体调度重复计算；命令数和操作计划同时计入多聚体整体、逐链及逐配体 RMSD/RMSF。
- RMSD 新增整个多聚体、逐链自身拟合和逐配体受体骨架拟合输出；RMSF 逐链/逐配体单独输出。标准图与“大论文图”会在旧式合并源横轴重置处断线，不平滑、插值、排序或伪造点，清单记录段数。
- VMD 会话清单和批量 JSON/HTML 记录模式、链数、检测来源、聚合组、聚合指纹和 PBC 流程。原始 VMD 模式仍可作对照，但明确绕过共享预处理。
- 报告明确区分整体多聚体 RMSD（三级＋四级变化）与逐链自身拟合 RMSD（链内变化）；PBC 修正或高 RMSD 都不能单独证明二聚体结合/解离，需结合链间距离和界面接触。

# 0.5.97：VMD 溶剂/离子初始显示与自动播放

- 分析页新增“打开 VMD 时显示溶剂和离子”复选框，默认隐藏。该选项只控制水和离子表示的初始可见性；相关原子始终保留在轨迹和 VMD 表示列表中，不减少文件大小或内存。
- 多帧会话在全部帧、表示和视角加载完成后从第 0 帧自动循环播放；单帧保持静止，暂停与播放速度仍由 VMD 控制。
- 处理后轨迹、原始轨迹和等权联合轨迹共用相同的显示与播放行为；0.5.96 自动内存安全步长、GROMACS 命令、PBC、MD、分析和检查点均不改变，仍推荐官方 64 位 VMD。
- VMD 处理缓存改由显式处理修订号管理。只有处理字段完全一致且全部输出内容指纹有效的 0.5.95/0.5.96 会话才可迁移；纯 Tcl/显示变化只更新脚本和清单，不重新运行 GROMACS。
- 新增 Tcl、会话缓存、Qt 界面和发布契约回归；0.5.96 源码 ZIP 及 SHA256 记录保持不变。

# 0.5.96：VMD 内存安全加载

- 根据用户 `vmd_launch.log` 的 `VMD for WIN32`、约 4095 MB 地址空间和 `gromacsplugin) Error reading timestep, out of memory`，以及会话中的 183,703 原子、10,001 帧和约 30.80 GiB 内存估算，确认崩溃来自 VMD 全帧加载而非轨迹损坏。
- 新增“VMD 加载步长”，默认按 2 GiB/本机内存 20% 和约 2,000 帧上限自动选择；用户会话自动得到 `step=16`。手动高风险值需要明确确认且默认取消。
- 查看步长只写入 VMD Tcl；GROMACS 全帧 PBC 校正、原始轨迹、MD、分析、检查点和科研数值全部不变。
- 同一会话更换步长只更新 Tcl 和清单。0.5.95 缓存仅在除版本外的处理签名完全一致且全部输出指纹有效时迁移，其他情况安全重建。
- 新增自动规划、Tcl、缓存迁移、GUI 和发布契约回归；0.5.95 发布物保持不变。

# 0.5.95：VMD 进度线程安全修复

- 根据用户提供的 Windows 原生故障栈定位到 `VmdSessionWorker.run → started.emit → lambda → _on_vmd_progress → QProgressBar.setValue`；后台线程直接访问 QWidget 导致退出码 `3221225477`（`0xC0000005`）。
- 删除只用于启动提示的 worker `started` 信号、emit 和无 QObject 接收者上下文的 `lambda`；主界面在线程启动前同步设置 1% 状态，后续进度继续通过现有 Qt 队列槽更新。
- 完成、失败、取消、日志、会话缓存和按钮恢复路径保持；VMD Tcl、VMD 探测、GROMACS 命令、PBC、轨迹帧、配体显示、MD、分析数值和检查点均未改变。
- 新增聚焦线程边界与发布契约回归，并生成独立复验的 0.5.95 源码 ZIP/SHA256；0.5.94 发布物保持不变。

# 0.5.94：RMSD 原始曲线图

- 单轨迹 RMSD 图统一使用标题 `RMSD`、横轴 `Time (ns)`、纵轴 `RMSD (nm)` 和左上角 `RMSD (nm)` 图例。
- RMSD 时间序列只绘制原始曲线，不再在图中叠加均值虚线、移动平均线或统计文本框；同名 JSON/Markdown 分析说明继续保留描述性统计。
- 三重复 RMSD 联合图继续保留 `Replica 1`、`Replica 2`、`Replica 3` 三条独立原始曲线，图例固定在左上角，不绘制跨重复平均线。
- PNG、SVG、PDF、TIFF、CSV 和分析说明输出保持；RMSD 数值、XVG、MDP、TPR、MD 命令、轨迹、`.cpt` 和恢复检查点均未改变。

# 0.5.92：所有 GROMACS 阶段每 5 分钟自动保存检查点

- `hardware.checkpoint_interval_minutes` 成为普通 EM、升温、NVT、NPT、生产 MD 与 GROMACS–CP2K QM/MM 的唯一检查点间隔，缺省值保持 5 分钟。
- 每条正式 `mdrun` 命令都显式带 `-cpt 5`；项目使用其他 1–60 分钟整数时，全部运行路径读取相同值，不再存在 QM/MM 分叉。
- 已有 `.cpt` 的普通 MD 和 QM/MM 继续同时使用 `-cpi <checkpoint> -append`，不会覆盖不匹配的旧输出。
- 运行日志显示自动检查点间隔和目标 `.cpt` 文件；安全停止仍由 GROMACS 写出最后检查点。
- 非整数、布尔、非有限或超出 1–60 分钟的配置会在启动前被拒绝，避免静默截断。
- 本次改动仅统一 GROMACS 原生运行时检查点调度，不改变 MDP、TPR、力场、积分、轨迹或数值结果；突然断电时从最近一次成功写入的检查点恢复。

# 0.5.91：铁卟啉三路线可恢复参数化与 QM/MM 正式生产

- 每个 Fe–卟啉中心显示三张可比较路线卡：审定力场模板、MCPB.py + QM、GROMACS–CP2K QM/MM；同时显示适用条件、优缺点、自动化边界、环境状态和实测 ETA。
- 新增可恢复 heme 状态机和中心隔离工作区；缺少模板、授权 Gaussian、QM 输出、基础 MM 拓扑或 CP2K 能力时进入可重试 BLOCKED，不覆盖项目或伪造参数。
- MCPB 路线验证 `MCPB.py`、ParmEd、Gaussian 正常终止、formatted checkpoint/Hessian、输入输出电荷与多重度，并在 ParmEd 转换后运行真实 `gmx grompp` 全体系检查。
- MCPB 完整体系若还配置普通配体、显式缓冲液或额外共溶剂，会列明不支持的合并并保护性停止，绝不静默丢失组分；水、普通盐和中和离子仍由后续装箱阶段处理。
- QM/MM 仅接受审定模板、完整 MCPB 体系或审定导入作为基础 MM 拓扑；CP2K 能力未知时执行单点和 10 步冒烟测试，明确不支持时停止。
- 10 步冒烟 TPR 与正式生产完全分离；正式 `production.mdp/production.tpr` 按项目保存的时长和步长生成，配置变化会只使相关节点失效，`.cpt` 续跑继续使用 `-cpi/-append`。
- 本次改动不改变普通经典 MD 的力场、MDP、TPR、积分或数值结果；QM/MM 生产是用户明确选择的独立路线，商业 QM 软件不会被下载或绕过许可证。

# 0.5.90：生产与续跑 ETA 数字常显

- 新增 GROMACS `Performance: ns/day` 解析和项目历史吞吐检索，按旧 MD → NPT → NVT → Heating 的顺序选择最接近当前体系的速度。
- ETA 优先级为实时 Step 速度 → 有效 benchmark → 历史阶段 Performance → 上一有效 ETA；任一来源成功后不因日志锁定或重复 Step 清空。
- 旧项目 `.cpt` 续跑刚启动、尚未形成第二个实时样本时即可显示数字 ETA，随后自动用当前速度校准。
- 多重复并发时按保存的 `production_parallel_jobs` 将单轨迹历史速度换算为总吞吐。
- 旧 benchmark JSON 合法但没有 `best/ns_per_day` 时不再误报“无法读取”，明确显示使用 MD/NPT 历史速度。
- 只读取既有日志并改变 GUI 估算，不增加 mdrun 输出、不修改 GROMACS 命令、TPR、轨迹或检查点。

# 0.5.89：主窗口与过程面板可拖拽调整大小

- 主窗口启用右下角尺寸柄，保留系统原生四边/四角缩放；安全关闭时保存窗口位置和尺寸，下次启动自动恢复。
- MD 运行页新增垂直分隔条，可用鼠标调整进度遥测区与实时日志区高度。
- 独立分析页、环境管理页及可视化安装向导使用相同分隔条，覆盖模拟、分析、环境与安装全过程。
- 分隔条悬停和按下时高亮并显示调整光标/提示；所有面板禁止完全折叠，保留日志安全最小高度。
- 各页面分别持久化分隔比例。改动仅涉及 Qt 布局和用户首选项，不改变 MD、分析、环境安装命令或科学结果。

# 0.5.88：MD 与断点续跑 ETA 稳定显示

- ETA 同时显示在进度条和独立时间行；时间行支持自动换行并保留最小高度，窗口尺寸变化时仍可见。
- 实时步速样本不足时，读取项目测速报告中的单任务或多重复总 `ns/day` 立即估算；形成至少 10 秒的有效实时样本后自动校准。
- 进度采样只保存真正前进的 Step，避免重复读数挤掉有效速度；日志短暂锁定、暂时没有新 Step 或读取异常时保留上一有效 ETA。
- `.cpt` 续跑即使跳过新测速，也会继续读取旧项目已有 benchmark 报告；不重跑测速、不修改模拟结果。
- 进度率只按 MD 自身百分比估算，不再把后续分析的 10% 权重错误外推为 MD 运行时间；分析阶段继续使用自己的 ETA。
- 清理资源行与 mdrun 任务映射之间的重复句号/分号。此修改仅影响 GUI 监控和时间估算，不改 MDP、TPR、GROMACS 命令、轨迹、检查点或数值结果。

# 0.5.87：正式生产和续跑持久化 CUDA Graphs 主开关

- GUI 新增“正式/续跑启用 CUDA Graphs（实验性）”，独立于 benchmark 候选，并保存为 `hardware.cuda_graphs`。
- 新项目确认 CUDA 构建时默认勾选；非 CUDA 时取消、禁用并置灰。
- `.cpt` 续跑跳过测速时仍直接读取持久化主开关；benchmark 合并硬件推荐时不再覆盖用户显式值。
- 仅正式 MD 且 `use_gpu=True`、gpu-priority、PP/PME/bonded/update 全 GPU、单 rank、显式单 GPU，并且能力报告支持所需参数时设置 `GMX_CUDA_GRAPH=1`。
- 不满足门槛时环境变量不设置，GUI/日志显示具体原因；EM 与平衡阶段保持现状。
- CUDA Graphs 只降低 kernel 启动/同步开销，常对小体系和延迟受限运行更明显；不改变 TPR、物理模型、积分算法或数值结果。

# 0.5.86：CUDA 构建默认加入 CUDA Graphs 短测候选

- 安装记录确认 GROMACS CUDA 构建时，GUI 默认勾选 CUDA Graphs 候选；未确认 CUDA 时保持关闭。
- 仅 GPU-resident 候选获得 `GMX_CUDA_GRAPH=1`，普通候选环境不受影响。
- CUDA Graphs 只有成功完成并以 ns/day 胜出后才进入正式 MD；不兼容、失败或更慢时自动淘汰。
- 不以 GPU/显存百分比强制选择，避免为了表面 100% 降低真实模拟速度。

# 0.5.85：按 ns/day 自动选择 GPU 任务映射与多重复并发

- 性能候选显式区分 PP、PME、bonded、update 的 CPU/GPU 放置，并在用户 CPU 上限内测试多个线程数。
- 多重复总吞吐模式额外并发短测两个隔离任务；总 ns/day 至少提升 5% 才采用最多两个生产任务并发。
- 所有重复先完成 NPT 和生产 TPR；每个并发 mdrun 使用独立目录、日志、轨迹与 `.cpt`，停止、失败和续跑不删除另一任务结果。
- 命令 JSONL 日志增加线程锁，两个任务同时结束不会交错写坏记录。
- CUDA Graphs 作为显式标注的实验候选，默认关闭；不兼容或不更快时不会采用。
- GPU 利用率和显存占用仅用于监控，最终选择只依据 GROMACS Performance。

# 0.5.84：运行中日志锁不再打断进度显示

- Windows 上读取 GROMACS 正在增长的日志遇到瞬时 `PermissionError/OSError` 时，监控读取返回“本次暂无新数据”，不影响 mdrun。
- 主 MD 页面与首页续跑页面保留上一次有效阶段、Step、ETA 和 GPU 任务映射；同一阶段不会因一次锁冲突倒退到 0。
- 界面将锁冲突显示为“GROMACS 正在写入进度文件，自动重试”，不再显示 `[Errno 13] Permission denied`。
- 配置或程序逻辑错误仍会正常显示；容错范围仅限监控文件访问。
- 文档明确区分 GPU 计算利用率与显存占用，避免把“占满显存”误作性能目标。

# 0.5.83：移除打断 PME 调优的早期 resetstep，恢复 GPU 候选

- 用户测速报告证明 GPU PP/PME/bonded/update 已正确映射，但固定 `-resetstep 400` 在 PME 自动调优仍活跃时触发 GROMACS 2025.1 fatal。
- 性能测速不再传入 `-resetstep`；短跑完整结束后直接读取 GROMACS 的 Performance 行。
- 测速协议版本进入 fingerprint，旧 CPU 回退结果不会被复用为新协议排名。
- GUI 从 mdrun 日志显示实际任务映射，例如 `GPU=短程非键合/键合/PME；CPU=坐标更新/约束`，与瞬时 GPU 利用率分开解释。
- 已有 CPU 回退生产任务可安全停止后用 0.5.83 从 `.cpt` 继续，项目原 GPU 优先参数会重新应用。

# 0.5.82：自动性能测速不再阻断已有项目续跑

- 已有生产期 `.cpt` 时跳过自动测速，保持原硬件设置并直接使用 checkpoint 续跑。
- 新阶段全部短测无 Performance 时，只有进入 `starting mdrun/step` 且无 fatal 的组合才可作为非阻断回退。
- GPU update 不兼容而较保守组合能启动时，采用第一个有启动证据的组合；不会盲目沿用失败的 GPU 100% 参数。
- 全部组合均为 fatal error 时仍严格失败；手动独立测速仍保持原有严格语义。
- 新项目默认每组由 2000 步缩短为 1000 步，界面显示 SKIPPED_RESUME/FALLBACK 原因并保留旧失败报告。

# 0.5.81：识别 GROMACS `-[no]append` 并安全继续 `.cpt`

- 根因是 GROMACS 官方帮助把布尔开关显示为 `-[no]append`，旧解析器只匹配字面量 `-append`，因此把 GROMACS 2025.1 的正常能力误判为缺失。
- 帮助参数解析同时支持普通 `-cpi` 与布尔 `-[no]append` 形式。
- 已有 checkpoint 时继续生成 `-cpi <cpt> -append`；GROMACS 自身继续用 checkpoint 内的输出校验和验证可追加性。
- 真正缺少任一安全续跑参数时仍停止，不会退化为无 checkpoint 的重跑。
- 诊断新增该错误的明确升级与 `.cpt` 保留说明。

# 0.5.80：跨版本迁移阶段检查点的全局配置哈希

- 根因是 checkpoint 先比较整个合并配置的哈希；新版增加默认字段后，即使受限 EM 的阶段输入和输出未改变，也会被误判为完整性失败。
- 当 marker 记录的阶段输入指纹与当前 MDP、输入坐标、拓扑和索引完全一致，且全部输出内容指纹仍一致时，允许迁移全局配置哈希。
- marker 的 `metadata.config_hash_migrations` 保存旧/新哈希、UTC 时间和验证依据，迁移可审计。
- 输入被替换、输出内容变化、marker 未记录阶段输入时仍拒绝迁移，不会覆盖旧模拟结果。
- 测试会话持有唯一离屏 `QApplication`，避免跨 Qt 测试模块销毁并重建单例导致 Python 偶发直接退出。

# 0.5.79：恢复缺少阶段标记的完整受限 EM/普通 EM

- 完整的旧受限 EM 输出会先验证 mdrun 完成标记和当前质量检查，再按当前 MDP、输入坐标、拓扑及索引指纹认领。
- 如果受限 EM 的 TPR/GRO/EDR/LOG 完整而仅缺能量摘要，只从已有 EDR 重新提取 `Potential`，不重跑 mdrun。
- 普通 EM 的完整旧结果会在 TPR 冲突判断之前认领，修复“结果完整但无 CPT，因已有 TPR 被提前拒绝”的顺序错误。
- 已存在但完整性校验失败的检查点不会被替换；部分输出仍会保护性停止。

# 0.5.78：兼容 GROMACS 合法 GRO 残基重新编号

- 离子阶段恢复仍逐原子核对受保护原子的顺序、残基名、原子名与坐标，但不再把 GRO 的 `resid` 当作稳定分子身份。
- 这是因为 GROMACS 写出 GRO 时可能重新开始或压缩残基编号；例如同一 `MET/N` 可从残基 290 写成残基 1，而结构和拓扑未发生科学变化。
- 新增回归测试，确保仅残基编号变化可以续跑，而原子名、残基名、顺序或坐标变化仍会保护性停止。

# 0.5.77：旧项目拓扑快照安全恢复

- `commands(5).log` 的 72 条命令全部返回 0；旧项目已完成建盒、NH4Cl 装箱、solvate、两步 genion、EM、Heating、NVT 和 NPT，当前失败不是 GROMACS/CUDA 错误。
- 根因是 staged topology 通过科学比较后被临时目录删除，后续建系模块又强制要求早期版本没有保存的 `topol_preion.top`。
- 暂存比较成功后立即保存并指纹化 `topol_before_solvation.top`；已被 v0.5.76 认领的旧项目也可从其严格验证标记恢复该基础快照。
- 根据 pre-ion 坐标重建动态行，根据 ionized 坐标验证 post-ion 拓扑；同时核对盒矢量、非水组分及 SOL/离子/显式溶液组分数量。
- 验证通过后认领已有离子结果，不调用新的 GROMACS 命令；验证失败立即停止，不再落入可能覆盖旧文件的 solvate/genion 路径。
- 错误诊断新增该模式的明确升级和续跑说明。

# 0.5.76：solvate 体系标题兼容与全源码字符审查

- 用户最新 `topology_recovery_diff.json` 将唯一差异定位为 `[ system ]` 标题：旧拓扑 `Protein in water`，当前重建 `Protein`。
- 根拓扑恢复比较忽略 `[ system ]` 的自由文本标题；该字段不包含原子、分子数、include 或力场参数。
- SOL/离子/当前显式溶液组分仍使用 allow-list；蛋白、配体、未知分子数量、include 和全部参数继续严格比较。
- 回归同时验证标题变化可恢复、Protein 数量变化拒绝、include 变化拒绝。
- 全源码执行严格 UTF-8、替换字符、NUL、乱码特征、Python 编译、JSON/YAML/TOML、PowerShell 语法、版本和完整测试审查。

# 0.5.75：首页续跑进入 MD 实时监控页

- 首页直接选择或扫描选定旧项目后，立即切换到 MD“运行进度与日志”页，不再让用户停留在只能看到简略状态的首页。
- 续跑复用现有进度采样：持续显示准备/EM/NVT/NPT/Production/分析阶段、累计物理时间、ETA、整机 CPU、内存、GPU 和显存。
- 首页仍是唯一 QProcess 所有者；MD 页只接收日志与遥测，并把“安全停止并保留断点”回调给同一个进程，避免双进程写项目。
- 活动续跑纳入关闭保护；成功、失败或取消后停止遥测定时器并保留最终状态。
- 保留 0.5.74 的阶段感知根拓扑比较，后期 SOL/离子/显式缓冲液数量可恢复，蛋白、配体、include、参数和未知分子仍严格校验。

# 0.5.74：后期装箱拓扑的阶段感知恢复

- 根据用户 `topology_recovery_diff.json` 确认唯一剩余差异为根 topol.top 语句数 26 对 23，其他 ITP/GRO/JSON 均科学等价。
- 根拓扑比较在 `[ molecules ]` 中忽略仅由 solvate/genion 后期改变的 SOL、标准离子、当前分子离子与显式缓冲液数量。
- 蛋白、配体和未知分子的数量变化仍拒绝；新增测试证明 NH4/SOL/NA/CL 后期行可恢复而 Protein 计数变化不可恢复。
- 动态组成仍由 pre-ion/post-ion topology、ionized.gro 和后续离子一致性检查验证。

# 0.5.73：旧拓扑的科学语义恢复与差异诊断

- GROMACS TOP/ITP/PRM 比较忽略注释、空白、路径分隔和等价 Decimal 数值格式，同时保留 section、token、include 和参数顺序。
- GRO 比较忽略标题，但严格比较原子/残基编号、名称、坐标、速度和盒矢量。
- topology_components.json 忽略版本、显示标签和诊断文字，继续比较分子身份、电荷、原子范围、溶剂/缓冲液拓扑和依赖清单。
- 拒绝恢复时新增 `reports/topology_recovery_diff.json`，记录每个文件第一处科学差异。

# 0.5.72：旧组件 PDB 的结构语义恢复

- 修复 v0.5.71 对旧版 `component_*.pdb` 的 REMARK/TITLE 文本差异过度敏感，导致所有组件被误报不一致的问题。
- 恢复比较忽略非科学描述行和 TER 的可选显示字段，但严格保留 ATOM/HETATM/ANISOU/SIGATM/SIGUIJ/CRYST1、TER 顺序、MODEL 和 CONECT。
- 只改旧标题时恢复且不改写原文件；修改任一坐标时仍拒绝。恢复证据写入结构检查点和 `reports/resume_recovery.json`。

# 0.5.71：全部项目与全部阶段安全断点重续

- 首页新增项目目录扫描，统一发现旧版/新版 `config/project.yaml`，显示阶段、进度、CPT 与活动状态后选择续跑。
- 输入转换、结构拆分、完整拓扑依赖树使用临时重建和 SHA256 比较安全认领；不完整或不一致文件保持原样。
- 旧版命令检查点可跨 AutoGMX 版本与纯时间戳变化迁移；模拟阶段在同阶段 `.cpt` 存在时恢复 TPR 证据并由 `mdrun -cpi -append` 继续。
- 完成但缺标记的 Heating/NVT/NPT/MD 仅在完成日志、完整输出和当前质量检查均通过时恢复；部分输出没有 CPT 仍保护性停止。
- 旧离子阶段会核对盒矢量、非水残基、GRO 计数和 `[ molecules ]` 计数；逐重复分析、集合汇总和最终报告增加输入指纹。
- 所有恢复决策写入 `reports/resume_recovery.json`；完整测试为 843 passed、12 subtests passed。

# 0.5.70：安全恢复旧项目与运行中关闭保护

- 修复输出内容未变但文件修改时间变化时检查点失效的问题；仍严格校验路径、大小、SHA256 和哈希策略。
- 修复旧项目续跑报错 `Refusing to overwrite untracked files in 01_structure`：在临时目录按当前输入和配置重新生成预期结构，只有逐文件内容完全一致才恢复标记。
- 内容不同、输出不完整或缺少可用 GROMACS 检查点时仍拒绝覆盖，用户原文件保持不变。
- MD/分析运行中禁止直接关闭主窗口，要求先执行“安全停止并保留断点”。
- `preflight_gui.log` 记录工作流退出码、退出状态与停止请求，便于诊断 GUI、Python、GROMACS 或外部终止。

# 0.5.69：缓冲液自动参数化与配体参数文件夹

- 新增常用缓冲液固定质子化结构库；磷酸盐/PBS、Tris、HEPES、MOPS、MES、PIPES、BES、TES、TAPS、CHES、CAPS、乙酸盐、柠檬酸盐、McIlvaine、甘氨酸、组氨酸、琥珀酸盐、碳酸氢盐和硼酸盐均出现在可视化选项中。
- 显式缓冲液默认使用 Open Babel + AmberTools/ACPYPE 计算 GAFF2/AM1-BCC 候选参数，项目预检自动请求同一套可修复环境；旧项目和主动选择的审定 ITP/GRO 导入路线保持兼容。
- 根据目标 pH 为甘氨酸、琥珀酸、柠檬酸和碳酸氢盐选择最近的共轭酸碱对；生成结果继续执行电荷、原子、单残基、命名和力场家族检查。
- 新增 `reports/buffer_parameterization.json`，记录参数来源、SMILES、电荷及生成文件路径；报告明确自动生成结果不是实验验证，并提示重点复核磷酸根、硼酸盐等无机/高电荷体系。
- Ligand 参数界面新增文件夹扫描，自动寻找并验证 ITP/GRO/PRM 组合；多候选时必须由用户指定。

# 0.5.68：通用缓冲液真实显式装箱

- 新增 `workflow/explicit_buffer.py`：支持 1–4 种固定质子化形态、审定参数校验、pH/pKa 两形态比例、手动多形态比例、整数分子数分配和反离子规划。
- 新增通用图形面板：每种形态单独设置名称、形式净电荷、摩尔比例及 ITP/GRO/PRM；Tris、HEPES、PBS 等预设给出可修改的 pKa、电荷和反离子起始建议。
- 所有常用缓冲液都可进入真实 GROMACS 建系：安装 BF1–BF4 moleculetype、依次 `insert-molecules`、补水、加入 Na⁺/K⁺/Cl⁻，再处理体相盐与中和。
- 通用显式缓冲液纳入输入指纹、拓扑依赖、断点续跑、索引组、体系组成、NPT 后盐浓度扣除和最终报告。
- McIlvaine 默认切换为四形态手动模式；碳酸氢盐等固定组成模型仍会保留开放 CO2 平衡的科学限制说明。
- 不自动猜测或生成未经确认的质子化与参数。缺少审定参数时显式预检停止，不会退化成“仅记录”后继续模拟。

# 0.5.67：常用缓冲液预设与即时科学提示

- 新增 20 种常见实验缓冲液选择，集中保存稳定 ID、中文标签、推荐 pH 区间、pKa、典型浓度和体系相关注意事项。
- 图形界面选择缓冲液后即时显示适用范围；PBS 明确与独立 NaCl/KCl 设置分开，避免重复计数。
- 目标 pH 超出所选缓冲液常用范围时在预检和 `solvent_selection_report` 中警告，但保留用户输入，不擅自更改实验条件。
- 只有已有审定参数门禁的 K2HPO4/KH2PO4 可启用显式装箱；其他预设自动保持仅记录，复杂显式体系仍要求人工预装配。
- 兼容 `tris-hcl`、`K2HPO4/KH2PO4`、`phosphate-buffered-saline` 等历史/常见别名；未知自定义名称仍可读取并标记人工核对。

# 0.5.66：显式 K2HPO4/KH2PO4 磷酸盐缓冲液

- 新增专用图形面板：总磷酸盐浓度、目标 pH/pKa2 自动比例、手动 K2HPO4 比例、两种阴离子 ITP/GRO/PRM 和确认门禁。
- H2PO4⁻ 与 HPO4²⁻ 拓扑分别校验 −1/−2 e、单残基、原子名称/顺序、力场家族和唯一残基名；复制到项目后把 moleculetype 原子化重命名为 PB1/PB2，不改原始参数文件。
- 实际构建按整数分子数插入 KH2PO4/K2HPO4 对应阴离子，补水后按 1/2 个 K⁺化学计量补钾，再独立加入体相盐并中和。
- KCl 规划和 NPT 后有效盐统计扣除属于磷酸缓冲液的 K⁺；体系组成、索引组和最终报告新增磷酸盐实际浓度与计数。
- 自动两形态近似限定 pH 5.5–9.5；不允许与另一额外多原子离子/有机共溶剂同时自动装箱，避免未实现组合被静默忽略。

# 0.5.65：血红素 / 铁卟啉专用审查与拓扑流程

- 自动识别 HEM/HEME/HEC 中的 Fe、卟啉氮、轴向配体距离候选和 PDB `CONECT` 跨残基连接，并为多中心体系分别保存状态。
- 新增图形化专用面板：必须确认血红素类型、Fe 氧化态、自旋态、配位数、轴向配体和参数来源；软件不依据坐标擅自猜测关键电子态。
- 明确分为完整本地 `.ff`、MCPB.py 交接、QM/MM 和 apo 排除四条路线。只有同蛋白力场家族且通过 RTP/specbond/来源检查的完整模板可自动继续经典 MD；其余路线生成审计证据后安全停止。
- HEM/HEC 永不进入普通 ACPYPE 配体路径。通过审查的中心随蛋白进入 `pdb2gmx`，普通配体继续独立参数化，修复蛋白＋血红素＋普通配体时的组分映射冲突。
- 预检、参数化和准备阶段统一输出 `heme_workflow.json/.md`；本地模板文件纳入输入指纹和拓扑依赖，修改参数后旧检查点自动失效。

# 0.5.64：ACPYPE PRMTOP 编码自动恢复

日期：2026-07-28

- 修复 Antechamber、Parmchk、Tleap 均成功后，ACPYPE 2023.10.27 因 `*_AC.prmtop` 含非 UTF-8 标题字节而在 `createMolTopol()` 崩溃的问题。
- 进入 AmberTools 前把 MOL2 标题和非结构文本规范为 ASCII；原子、键、坐标、电荷、残基名及用户确认净电荷保持不变。
- 仅检测到明确的 UTF-8 `UnicodeDecodeError` 且找到非 UTF-8 PRMTOP 时执行一次恢复：保存原始 `.autogmx-nonutf8.bak`，等长替换非 ASCII 文本字节并重用已完成的 Antechamber/Parmchk/Tleap 结果。
- 其他 ACPYPE、价态、电荷、Tleap 和文件缺失错误仍原样失败；不会用重试掩盖科学或结构问题。
- 审查全部生产源码的文本文件与子进程解码路径，修复唯一一个未显式编码的 `/proc/meminfo` 读取；内部 JSON/YAML 继续严格 UTF-8 校验。

# 0.5.63：等价精简、快速探测与实时工具链校验

日期：2026-07-28

- 在不改变 MD、参数化、分析结果和断点续跑语义的前提下，删除无调用方法、重复实现和未使用导入；生产 Python 净减 56 行。
- Python 候选、GROMACS 子命令和可选软件探测使用有上限的标准库线程池；短命令受控基准约加速 4.7 倍，并保持原始结果顺序。
- 删除 Pydantic、Typer、Rich 三个未使用依赖，并把 pytest 从用户运行环境移到构建环境，减少首次环境求解与下载负担。
- Windows 原生 GROMACS 源码构建前实时重新发现 MSVC，避免安装扫描后工具链被移动或卸载造成错误复用。
- 发布包不再逐版塞入历史修改/测试报告；开发源码仍保留历史记录，正式包携带当前报告和总修改记录。

# 0.5.62：GROMACS 2026.3 MSVC/H5MD 编译修复

日期：2026-07-28

- v0.5.61 的完整 `gromacs-source-build.log` 成功定位 `install(10).log`：GROMACS 2026.3 H5MD 头文件在 MSVC 14.44 下未直接声明 `std::string`，触发 C2039/C2065 后产生模板级联错误。
- GROMACS 官方将 H5MD 描述为 2026 新增的实验输出格式，通过 `GMX_USE_HDF5=ON` 启用；AutoGMX 现有模拟、断点续跑和分析使用 XTC/TRR/EDR/CPT，不需要 H5MD。
- Windows 本机构建显式传入 `GMX_USE_HDF5=OFF`，防止私有 Python 环境中的传递 HDF5 依赖使实验目标参与编译；Linux/macOS 与已有外部 GROMACS 不受影响。
- 不修改通过固定 SHA256 校验的 GROMACS 上游源码。CMake 重新配置会更新旧缓存、移除 H5MD 目标并保留其他已完成目标。
- 修复最后一次失败仍显示“将以更低并行度重试”的状态误报；仅在循环中确实还有下一次尝试时显示。

# 0.5.61：Windows GROMACS 编译自恢复与完整错误日志

日期：2026-07-28

- `install(9).log` 显示 v0.5.60 的 CMake 配置已成功，新的失败发生在 `cmake --build --parallel 12`；此前日志只保存输出末尾 2000 字符，真正的并行编译错误被覆盖。
- Windows 初始编译并行度现在按 CPU 和内存共同确定，最多 8 路；为系统、安装界面和多个 `cl.exe` 前端保留内存。Linux/macOS 仍使用全部检测核心。
- 首次编译失败时保留已完成的 Visual Studio 目标，自动以一半并行度增量重试一次，不重新下载源码或从零编译。
- 每次尝试的完整命令、stdout、stderr、退出码和并行度原子写入 `<runtime>/logs/gromacs-source-build.log`。
- 失败摘要会扫描全部输出并提取 `Cxxxx`、`LNKxxxx`、`MSBxxxx`、CMake、内部编译器和内存错误，随后附上末尾输出；不再只显示一串仍在成功编译的文件名。
- 新增内存并行计算、位于长输出中间的 MSVC 错误提取，以及“首次失败、降低并行度后增量成功”的端到端模拟测试。

# 0.5.60：GROMACS 2026.3 Python 自动安装配置修复

日期：2026-07-28

- `install(8).log` 证明私有 Python、分析依赖、VS 2022 Build Tools 与 GROMACS 2026.3 官方源码均已成功准备；失败不是 Python 环境或编译器缺失。
- 根因是 CMake 只收到 `GMX_BUILD_UNITTESTS=OFF`，顶层 `BUILD_TESTING` 仍为默认 ON，因而进入测试目录并尝试链接没有创建的 `utility-test`。
- Python 驱动的源码构建现在同时传入 `BUILD_TESTING=OFF` 和 `GMX_BUILD_UNITTESTS=OFF`。这与 GROMACS 的 CTest/单元测试开关层级一致，并避免生产安装构建开发测试目标。
- `gmx`、`mdrun`、分析工具、力场数据与 CPU/CUDA 选项不受影响；安装完成后仍执行真实版本、能力和可选烟雾测试。
- Windows 没有官方 `pip` GROMACS 二进制包；所谓 Python 安装是由 AutoGMX Python 流程完成安全下载、CMake 配置、原生编译和用户目录安装，MSVC 仍是 Windows 本机构建的必要依赖。

# 0.5.59：无 winget 时使用 Python 安全安装 VS Build Tools

日期：2026-07-28

- 修复 Windows 未安装 Package Manager 时直接报错、无法继续本机 GROMACS 源码构建的问题。
- 保留 winget 作为优先路线；缺少或失败时，AutoGMX Python 安装器从微软官方固定入口下载 VS 2022 Build Tools 引导器。
- 下载只允许 HTTPS，且最终主机限定为微软下载域名；执行前检查 PE 文件头并调用 Windows `WinVerifyTrust` 验证 Authenticode 信任链。缓存文件每次复用前也重新验签。
- 官方引导器用参数数组安装 `Microsoft.VisualStudio.Workload.VCTools` 与推荐组件；不使用 Shell 字符串拼接，也不通过 pip 假装安装系统编译器。
- 仍要求用户同时勾选自动安装 Build Tools 和允许管理员操作。安装结束后重新发现 `vcvars64.bat` 与 `MSBuild.exe`，验证失败就停止，不会继续配置 GROMACS。
- Tk、Qt 和 CLI 文案均说明“winget 或 Python 官方下载”；安装计划明确列出下载地址、签名校验和工作负载。

# 0.5.58：MD 溶液组成合并与 Windows MSVC 前置安装

- MD 参数页把水模型、NaCl/KCl 体相盐、附加分子离子/有机共溶剂和自动中和合并为一个“溶液组成”区域；高级区只显示所选附加组分的参数化细节。
- 删除 `NH4Cl` 同时存在于“体相盐”和“分子离子”的重复入口及保存时的特殊改写分支。NH₄Cl 只走审定分子离子拓扑路线；NaCl/KCl 只走单原子 bulk salt 路线，两者可独立共存且不会双计。
- 中和开关以 `environment.salt.neutralize` 为新项目唯一持久化来源；不再写第三份旧 `environment.ions` 镜像。兼容层仍按 `salt → solution → ions` 读取旧项目。
- 普通模板和专家状态机预览现在使用同一 `_solution_ui_state()`，避免画布预览与最终 `project.yaml` 的盐/附加组分不一致。
- `install(7).log` 的失败与 Python/分析环境无关：CMake 选择 NMake，但电脑没有 `nmake`、C 或 C++ 编译器。Windows 源码路线现于下载前检测 VS 2022 C++ Build Tools。
- 两个安装界面和 CLI 新增显式`--install-build-tools`授权；结合`--allow-admin`后通过官方 winget 安装 Desktop development with C++。已安装工具链通过 `vswhere`/固定位置复用。
- CMake 固定使用 Visual Studio 17 2022 x64 生成器并隔离到 `windows-vs2022` 构建目录，不依赖 PATH 中的 `nmake`，也不会读到此前失败的 NMake 缓存。
- `compileall` 通过；完整回归共 `778 passed, 12 subtests passed`，无失败、无跳过。

# 0.5.57：卸载残留隔离、后台重试与只读扫描

- `install(6).log` 的最后一行是卸载失败而非成功：`runtime\\mamba-root` 在递归清理返回后仍存在，旧界面无法区分完整删除和残留。
- 私有环境卸载改为先把每个精确受控目录原子改名为唯一的 `.autogmx-delete-pending-*`，再递归清理；原环境前缀立即释放，避免半删目录继续被 Micromamba 识别或复用。
- 临时文件锁导致物理清理未完成时启动隐藏的精确路径重试进程，报告状态为 `PASS_WITH_DEFERRED_CLEANUP`，记录残留路径、内容摘要和 PID。两个 GUI 显示警告而不是“完全卸载”。
- Conda/Miniforge 扫描不再实例化会创建目录的 `EnvironmentManager`，因此卸载后扫描不会重新生成空的 `mamba-root`/`cache`。
- 仅剩私有缓存、隔离目录或待清理目录时仍列为 `AutoGMX 私有环境/待清理残留`，用户可以再次选择清理；删除范围仍限制在 AutoGMX 已知私有路径。
- 定向卸载与 GUI 回归通过；完整测试数量见 `PYTHON_TEST_REPORT_V0557.md`。

# 0.5.56：GROMACS 2026.3 Windows 安全解压与安装路径一致性

- `install(5).log` 证明 AutoGMX 私有 Python/分析环境创建成功，唯一失败为官方 `gromacs-2026.3.tar.gz` 中 `src/gromacs/options/.clang-tidy` 符号链接被旧策略一律拒绝。
- TAR 解压器现在先验证全部成员和链接图，再只把同包内、相对、非链式且不重叠的安全链接物化成普通副本。绝对/越界/缺失/链式链接、特殊设备、重复路径和目录递归重叠继续拒绝。
- 使用固定清单 SHA256 的官方 45,914,529 字节 GROMACS 2026.3 源码包完成真实解压：9,545 个成员，3 个 `.clang-tidy` 文件链接和 1 个 Boost 目录链接均转为普通文件/目录。
- Tk 安装器把`GROMACS 新安装位置`移到主要计算环境页并预填本机默认目录；所选路径、版本、加速方式和离线包在 UAC 重启后保留。
- Qt 安装向导检测、计划和安装统一传入当前 runtime 的 `--prefix`；主界面显式把 `RUNTIME_PREFIX` 传给向导，修复自定义 runtime 与源码旁默认 runtime 混用。
- GROMACS 目标目录新增冲突门：禁止覆盖/包含源码和 runtime，禁止进入私有 Python、Micromamba、缓存、日志或安装状态目录；允许专用 `<runtime>/gromacs-windows`。
- 安装、卸载、续装、记录和验证继续共用 `install.py`/`InstallPlan`/`SourceBuilder`，两个 GUI 只负责采集参数，没有复制第二套安装实现。
- `compileall` 通过；完整回归分两个干净 Windows 离屏 Qt 进程执行，共 `765 passed, 12 subtests passed`，无失败、无跳过。

# 0.5.55：多 Conda 环境选择卸载与 VMD 主动关闭

- 新增 Windows/WSL Conda 环境只读发现器：列出 AutoGMX 私有环境、常见位置/PATH/Windows“已安装程序”登记的 Conda base 与子环境，以及当前记录的 WSL Conda base 与全部子环境。每个候选使用后端、发行版和绝对路径生成稳定 ID。
- 可视化安装器和主界面环境页均改为先扫描、再选择一个精确目标。外部环境要求额外确认，整个 base 再明确确认其中全部子环境将一起删除；命令行对应 `--yes`、`--allow-external` 与 `--allow-base` 三层授权。
- Windows 子环境调用其 Conda 管理器的精确 `--prefix`；Windows base 只调用已发现的官方卸载器。WSL 子环境使用参数数组调用 Conda；常见 base 名在精确路径、`conda-meta` 和 Conda 可执行文件复核后由 WSL 系统 Python删除。非标准根目录保持受保护。
- 删除前重新扫描并按稳定 ID 复核；当前 AutoGMX/Python 位于待删 Windows 环境时拒绝自删。环境检测、安装、扫描和卸载互斥；运行中禁止关闭界面，避免留下不确定状态。
- 删除已记录的 WSL 配体子环境或 base 后，把配体状态记录原子更新为 `REMOVED`，防止 24 小时成功缓存误报。GROMACS、WSL 发行版本身、项目、轨迹、分析结果、日志和其他未选择环境保留。
- VMD 盒子预览新增`关闭 VMD 预览`按钮。它只终止当前 AutoGMX 控制器启动的 VMD 进程；手动 VMD 不受影响，关闭 AutoGMX 时保留 VMD 的既有行为不变。
- `compileall` 通过；完整回归以两个干净的 Windows 离屏 Qt 进程执行，共 `761 passed, 12 subtests passed`，无失败、无跳过。测试未删除当前电脑上的真实 Conda、Miniforge、GROMACS 或项目数据。

# 0.5.54：自选参数化目录与预览目录冲突修复

- 参数页新增`参数化文件目录`与本机目录浏览；当前对接配体、RCSB、SMILES 和独立组分/拓扑导出统一使用该目录，每次运行选择新子目录，旧证据不覆盖。
- 新项目把绝对参数化目录写入 `project.parameterization_output_directory`；独立拓扑的结构、拓扑、报告和配体缓存均落到所选位置，并拒绝把显式目录放回 MD 项目内部。
- 未设置新字段的旧配置仍沿用原 `parameterization/run_XXX`，避免破坏旧项目和命令行脚本。
- VMD 盒子预览从 `<MD项目>/.autogmx_preview` 迁到项目目录旁的 `.autogmx_preview_sessions/<项目路径哈希>/vmd_box`；打开预览不再创建待用 MD 目录，因此不会触发“目录非空”。
- 若 0.5.53 已在 MD 目录留下预览，程序只在目录树精确匹配 AutoGMX 预览文件时允许继续；出现任意轨迹、拓扑、用户文件、额外目录或符号链接仍按非空目录保护。

# 0.5.53：VMD 实时周期盒预览

- 在“模拟盒”设置后加入 VMD 实时预览控制：打开、重新连接和手动选择 VMD；VMD 维持单个可交互窗口，支持原生鼠标旋转、平移和缩放。
- 新增共享周期盒几何层，统一生成 cubic、dodecahedron、octahedron 和 triclinic 的盒向量、体积与面间距；包含性判断使用倒易向量/分数坐标，不把非正交盒错误当作轴对齐长方体。
- 控件变化使用 300 ms 防抖并通过项目内固定数字状态文件更新 VMD；不重复启动进程、不重置用户视角、不开放 socket、不执行状态文件代码。
- 预检前显示规划盒；GROMACS `editconf` 成功后解析实际 GRO 的 3/9 项盒向量并切换为实测盒。绿色表示全部所选溶质原子位于盒内，红色表示存在越界原子。
- VMD 关闭或异常退出后保留最后有效状态和退出码，可显式重连；关闭 AutoGMX 只停止内部定时器，不强制终止用户的 VMD。
- 预览会话严格限制在项目 `.autogmx_preview/vmd_box`，拒绝符号链接绕出项目；Tcl 只读取固定路径和固定格式数字。

# 0.5.52：GROMACS 安全卸载与维护锁修复

- 可视化维护界面新增独立的 `卸载 GROMACS…` 操作；执行前显示安装模式、运行后端、精确删除目录和 `gmx` 命令，项目、轨迹、分析结果、源码与日志明确保留。
- 新增 fail-closed 的 GROMACS 所有权计划和卸载器：仅删除安装记录证明由 AutoGMX 创建的 `source`/`micromamba` 目录；`existing`、`system`、`docker`、手动安装及归属不明目录全部保护。
- Windows 本机卸载先把单一目标目录原子改名为隔离目录再递归删除；WSL 卸载通过参数数组调用 `wsl.exe -d <发行版> --exec python3 -c <标准库删除器> <精确目录>`，不构造 `rm -rf` Shell 字符串。
- 修复 `environment-operation.lock` 以追加模式打开导致旧 owner JSON 连续拼接的问题。锁现以可覆写二进制模式打开；释放后只保留一个 NUL，旧损坏锁在未被进程占用时可自动恢复。
- 维护向导固定使用源码包的 bootstrap Python，避免从正要删除的私有环境启动后触发“当前 Python 正在使用该目录”的自删失败。
- `卸载旧 AutoGMX 私有环境` 与 `卸载 GROMACS` 分离；前者会为外置/WSL GROMACS保留最小归属记录，使用户之后仍可执行独立 GROMACS 卸载。
- 卸载成功写入 `<runtime>/logs/gromacs-removal.json`；安装记录原子更新为 inactive，Windows `gmx` 代理只在其位于当前 AutoGMX runtime 内时移除。
- 完整回归：715 项测试与 12 个子测试通过，无失败、无跳过。

# 0.5.51：多组分 ITP 的 molecule type 命名空间

- `build_topology()` 将每个已选非聚合物的项目暂存 ITP 规范为确定性的 `L01`、`L02`……，防止多个 ACPYPE/导入包都声明 `L01`。
- 原始 ITP 永不修改；只替换暂存副本 `[ moleculetype ]` 的名称行，不改变残基、原子、坐标、电荷或参数。
- 参数化审计同时记录来源名称与最终名称，电荷解析和 `[ molecules ]` 使用最终唯一名称。
- 错误诊断新增重复 molecule type 的明确原因和升级/审计建议。

# 0.5.50：resume 结构水筛选变量修复

- `prepare_project()` 现在保留 `identify_components()` 返回的 `atoms`，并把同一列表传给 `_select_structural_waters()`。
- 新增运行级回归，确保流程能越过此前 `NameError` 的准确位置。
- 日志确认 GROMACS 2025.1 CUDA、预检和四种盒型实测均已成功；本补丁不改变已有 checkpoint，可直接续跑。

# 0.5.49：WSL 全链路 `--exec` 与参数化前置条件

- 根据 `install(3).rar` 继续修复主目录探针之后的失败：所有选定发行版内的 `wslpath`、`bash/sh`、`uname`、Miniforge 安装、GUI 启动、GROMACS 代理和 ACPYPE 实际调用统一显式使用 `--exec`。
- 参数化前必须先设置并确认目标 pH 与蛋白力场；更改任一条件会自动撤销确认并禁用参数化按钮。
- pH 在界面中明确为固定质子化状态，不宣称恒 pH MD；配体质子化与净电荷仍逐个复核。
- 修复 RCSB 参数化的未定义 `net_charge`，并删除当前对接配体重复确认净电荷的逻辑。

# 0.5.48：WSL 直接 Python 主目录探针

- 真实 v0.5.47 记录确认 stdout 正常但九个标记值全部为空，根因是 WSL 额外 Shell 解析层提前展开 `$变量`。
- 主目录探针改为 `wsl.exe -d <发行版> --exec python3 -c <源码>`；`--exec` 绕过默认 Linux Shell，源码只使用 Python 标准库且不含 Shell 变量。
- passwd/HOME 优先级、写权限、4 GiB 空间和 Miniforge 状态由 WSL Python 读取；不创建交换文件、不增加依赖、不修改 WSL。
- `probe_attempt` 改为 `python-direct`；v0.5.47 的 `sh-fallback` 和更早状态记录继续可读。

# 0.5.47：WSL 探针输出通道兼容修复

- 根据真实日志修复 `wsl.exe` 退出码为 0、但位置标记不在 stdout 时被误判为“无法确定主目录”的问题；解析器合并 stdout/stderr，并兼容 BOM、NUL、CRLF、ANSI 和启动前缀。
- 主 `bash -lc` 成功但缺少标记时只执行一次 `sh -c` 备用探针；非零退出、冲突标记、相对/根目录、不可写目录和空间不足均立即停止，不会被重试掩盖。
- 安装状态记录新增探针类型、退出码、stdout/stderr 字符数和已脱敏的有限尾部；v0.5.46 状态文件继续可读。
- 两级探针只读，不创建、删除、移动或覆盖 WSL 文件；Miniforge 残缺目录仍返回 `NEEDS_REPAIR`。

# 0.5.46：安全默认值、常见共溶剂测试与 WSL Miniforge 前缀修复

- 输入结构扫描完成后默认勾选全部“小分子配体”；辅因子、金属/离子、水、缓冲添加物和聚合物保持未选，保存时不会重新覆盖用户选择。
- 已验证 CUDA 的新项目默认启用 GPU，卸载强度初始值为 100；CPU/未确认 CUDA 时禁用。旧项目中显式保存的资源配置保持不变。
- WSL 配体安装增加 Linux passwd/HOME、绝对主目录、写权限、4 GiB 剩余空间和 Miniforge 完整性探针；安装前在 WSL 内复核下载文件，并使用显式绝对前缀且清除继承 Conda 变量。
- 残缺 `~/miniforge3` 返回 `NEEDS_REPAIR` 并记录准确路径，不自动删除或覆盖；失败记录新增阶段、用户、主目录、安装脚本与修复路径。
- 项目环境安装输出不再触发面向 MD 工作流的实时诊断，避免脚本文本被误判为旧输出目录冲突。
- 新增甲醇等常见有机共溶剂专项测试：甲醇、乙醇、异丙醇、乙腈、丙酮、DMSO、甘油、乙二醇、THF 和 DMF 的 5% v/v 规划，以及全部内置自动参数化预设。

# 0.5.45：多组分溶液配方基础引擎

- 新增审定物性目录、不可变多组分 schema、旧配置迁移、纯计算规划器和 JSON/Markdown 审计报告。
- 支持多共溶剂组成、多个缓冲体系、多个盐、直接离子、目标离子强度、已有 bulk 离子扣除、结构/催化金属保护与自动中和。
- 独立浓度目标分别整数化；只有比例约束的目标离子强度联合分配，避免一个盐的余数改变另一个盐的用户目标。
- 新 schema 与旧单组分执行器之间增加明确门禁，不会只取第一个组分后静默运行。
- 本阶段只融合规划基础，不把未审定的缓冲/溶剂/离子拓扑插入 GROMACS 坐标。

# 0.5.44：WSL Miniforge 国内镜像安全回退

- 根据真实 `install(1).rar` 定位到 GitHub Miniforge 下载连续 10060 超时；Windows 私有 Python、分析环境和 GROMACS 2025.1 CUDA 均正常，不再被重复安装。
- Miniforge 固定更新到 26.3.2-3；x86_64 与 aarch64 摘要分别通过 GitHub 官方和 USTC 镜像 `.sha256` 文件交叉验证。
- 下载顺序为已验证缓存、GitHub 官方源、USTC HTTPS 镜像。所有来源共用固定 SHA256，错误文件不会执行。
- 双源失败时，错误日志列出每个来源、精确资产名和 `<runtime>\downloads` 手动缓存补救路径。
- `gmx dssp` 可用而旧 `do_dssp` 不存在仍按 GROMACS 2025 正常兼容处理，不作为安装失败。

# 0.5.43：生产时长单位兼容与 VMD 探测可靠性修复

- 修复“下一步：保存配置并预检”读取 `100 ns`、`0.1 us` 等带单位生产时长时触发 `ValueError` 的问题。模板 DAG、专家 MDP 预览、专家节点实际执行和模板控件载入统一使用 `time_to_ps`，数值仍按 ns 兼容。
- VMD 可执行文件验证不再依赖标准输入和 EOF；改为运行临时 Tcl 文件，输出探测标记与版本后主动 `quit`。默认超时由 20 秒调整为 60 秒，超时会显示明确原因，临时脚本始终清理。
- 按用户选择，Windows 验证阶段允许短暂显示 VMD 文本窗口；正式图形轨迹观看逻辑、轨迹内容和分析设置不变。
- 新增 7 项回归测试；完整测试结果为 `570 passed, 12 subtests passed`。

# 0.5.42：项目缺失环境按需安装与预检自动续接

- 根据保存后的项目配置判断 ACPYPE 工具链是否成为必需能力；自动配体、NH₄Cl 和自动共溶剂逐项列出触发原因，导入拓扑或蛋白单独模拟不触发 WSL 安装。
- 缺失时复用统一的固定 Miniforge/SHA256/AmberTools/ACPYPE/Open Babel 安装器；确认安装成功后只自动续接一次原 `project.yaml` 预检，不重新读取可能变化的控件。
- 按钮改为显式 Qt 槽并增加顶层异常保护；保存、依赖检查、安装、子进程启动、取消和失败都显示在项目页，并写入 `logs/preflight_gui.log`。
- `QProcess.FailedToStart`、安装失败、用户取消和需要系统级 WSL 操作时恢复按钮，不再留下“点击没有反应”或永久禁用状态；不会静默提权、安装 WSL 或重启。
- 发布前 `compileall` 通过；完整回归为 `563 passed, 12 subtests passed`，无失败、无跳过。

# 0.5.41：双模式状态机与标准 3×100 ns 工作流

- 普通审核模板与专家图形状态机使用同一 DAG；默认标准结构 MD 在最终 EM 后分为 3 个独立 100 ns 分支。
- 实际执行分级 EM、50–300 K 升温、NVT、带自动延长的 NPT、严格质量门和生产 MD；GROMACS 2020+ 由能力配置选择合法 MDP/卸载参数。
- 结构水、实际盒预构建、已有离子扣除、NPT 后有效盐浓度、多重复完整分析和跨重复不确定性进入报告。
- 进度覆盖所有重复、分析和报告，分析完成前不显示 100%；旧项目保持原参数导入。
- 专家节点提供按当前参数生成的 MDP/命令预览；未注册执行器的自定义节点明确阻止运行，不会被静默跳过。
- 发布前 `compileall` 通过；完整回归为 `549 passed, 12 subtests passed`，无失败、无跳过。
- 详细文件与测试见 `MODIFIED_FILES_V0541.md` 和 `PYTHON_TEST_REPORT_V0541.md`。

# 0.5.40：VMD 完整轨迹会话

- 分析页新增“完整轨迹与 VMD”，在 TPR + XTC/TRR/TNG 预检通过后即可使用，不要求先完成其他分析。
- 新增 `analysis/vmd_integration.py`：有边界地扫描 PATH 与 Windows/Linux/macOS 常见目录，文本模式验证 VMD，可手动选择并持久记录；未安装时打开官方下载页。VMD 需要用户注册/登录接受许可证，AutoGMX 不捆绑、代登录或静默下载。
- 新增不抽帧查看路径：PBC whole/center、nojump、rot+trans fit 和 GRO 导出各自为独立 GROMACS 命令；禁止 `-skip/-dt`，完整轨迹不受分析帧数上限影响。
- 会话保存 `viewer_full.xtc`、`viewer_structure.gro`、Tcl、JSON、阶段中间轨迹和 `vmd_launch.log`。输入、GROMACS、参数和输出指纹一致时直接复用；VMD 路径变化只更新查看器记录，不重做轨迹。
- Tcl 只从 argv 读取结构/轨迹路径，支持空格和中文；蛋白/核酸与每个配体默认显示，水、离子和其他组分创建为可切换的隐藏表示；VMD 以参数数组和可见图形窗口启动，Windows 不显示额外控制台。
- 增加原始轨迹入口、原子数/磁盘/内存预检、独立线程、动态 ETA、安全停止、阶段复用、会话目录和启动日志。VMD 失败不改变 MD、MP4 或分析状态。
- `write_analysis_index` 增加仅供查看器使用的无溶剂兼容开关，默认行为不变；干燥蛋白体系也能建立 VMD 索引。
- 用户提供的论坛页在审查时返回 HTTP 502；格式、PBC 和许可证结论以 VMD/GROMACS 官方文档为准，论坛链接作为用户经验参考保留在设计规格中。

## 验证

- VMD 后端、PBC 命令与真实无头 Qt 界面定向回归：30 passed。
- 全项目回归：525 passed，11 subtests passed，0 skipped、0 failed。
- 使用假 VMD 记录 argv，未在当前机器下载或安装 VMD；真实 VMD 图形播放仍需用户电脑完成可选冒烟测试。

# 0.5.39：Qt 超长缓存路径与可选旧环境卸载

- 新 `install(2).log` 显示 v0.5.38 已正确输出心跳和缺失模块，但 `qt6-main` 私有头文件缓存路径达到 261 字符；Windows 解压后缺失文件，清缓存重试仍必然复现。
- Windows Conda 缓存迁移到 `%USERPROFILE%\.agx\p\<runtime SHA256 前10位>`。该目录用户可写、路径短、不同 runtime 相互隔离；日志对应电脑的最深 Qt 路径估算从 261 降至约 244 字符。
- 路径预算改用真实 Qt 6 最深文件，不再只用较短的 MDAnalysis 样本；缓存仍需通过绝对路径、runtime 哈希和源码防删校验。
- 新增 `remove-old-environment` 命令、Tk “卸载旧环境…”按钮和 PySide6 “安装前卸载旧环境”复选框。
- 卸载仅删除 AutoGMX 私有 Python/Conda、Micromamba 状态、隔离环境、旧/新专属缓存、私有工具和自检文件；明确保留位于这些目录之外的 GROMACS、WSL、系统/用户 Python、源码、项目、轨迹、未知 runtime 文件和诊断日志。若 GROMACS 封装在待删 Conda 环境内，卸载报告会明确标记并由后续重装恢复。
- 当前解释器位于待删环境时 fail-closed；卸载报告写入 `logs/old-environment-removal.json`。

## 验证

- 安装路径与安全卸载定向回归：40 passed。
- 全项目回归：514 passed，11 subtests passed，0 skipped、0 failed。
- 删除测试使用真实目录与哨兵文件，确认外部 GROMACS、轨迹、源码、未知文件和日志均保留，并验证私有环境内 GROMACS 会被准确报告为随环境删除。

# 0.5.38：真实安装日志的缓存路径、并发争用与长步骤反馈修复

- 依据 2026-07-25 `install.log`，确认环境能力探针失败后 Micromamba 修复遭遇损坏缓存；清理重试尚未完成时又启动了第二轮安装，存在同一环境/缓存争用。
- Windows `CONDA_PKGS_DIRS` 从源码解压目录下的 `pkgs` 改为用户选择的 `<runtime>\pkgs`。更换源码包、微信下载目录或磁盘不再共享这份可变缓存。
- 缓存删除前执行 fail-closed 绝对路径校验：目标必须是当前 runtime 的严格子目录，并显式拒绝旧的 `<source>\pkgs`，即使调用方误传也不能删除源码旁目录。
- 为创建/修复核心环境和安装分析依赖增加跨进程文件锁；同一 runtime 已有操作时，第二个安装器立即给出当前 PID、操作和锁路径。
- Micromamba 创建、原位修复、缓存重试与分析依赖安装每 20 秒记录心跳和耗时；能力探针失败记录退出码与 traceback，避免数分钟无输出被误判为卡死。
- 扩展缓存故障识别，覆盖真实日志中的 `Error when extracting package` 与缓存路径内的 `remove_all: The directory is not empty`，仍坚持最多安全清理缓存后重试一次。

## 验证

- 安装日志定向回归：43 passed。
- 全项目回归：508 passed，11 subtests passed，0 skipped、0 failed。
- 未在当前机器修改或重放用户的 `C:\Users\LPY\AppData\Local\AutoGMX` 环境；修复通过隔离文件系统和可控 Micromamba 替身验证。

# 0.5.37：MD 参数可视化、科学安全门与可复现记录

- 在输入与参数页增加盒型自动/手动选择、盒边距、2/4 fs 与 HMR 联动、EM/NVT/NPT 时长、EM 最大力阈值、轨迹/能量写出间隔、平衡期/生产期位置限制、NPT 稳定性门和随机种子。
- 新增四类盒型规划比较。自动模式依据输入坐标尺寸与体系类型推荐盒型，同时输出建盒前体积、水分子数、总原子数和相对成本估计；实际盒向量与最终组成仍以 GROMACS 产物为准。
- 4 fs 路线必须同时显式启用 `mass-repartition-factor` 与含氢键/全键约束；默认保持 2 fs。生产期位置限制默认关闭，专家覆盖必须给出理由；盒边距小于非键截断时默认停止。
- EM 质量门解析最大力、收敛状态和达到最大步数情况；不合格时阻止进入平衡。NPT 总会生成后半段相邻窗口的温度、密度、体积与压力统计、简单 ESS 和 HTML 报告；硬门由用户显式启用。
- 预检新增 `box_comparison` 和 `md_execution_plan`；运行新增原子化 `stage_status.json`；项目输出软件版本与带指纹的文件清单。最终报告链接这些证据。
- 新增 `config/md_reference_evidence.yaml`。计算化学公社论坛只作为 PBC、金属拓扑和平衡时长的真实故障案例层；官方 GROMACS 手册和本机能力探测仍是参数与安全判定依据。
- 保留 0.5.36 的分析缓存、PBC 处理、共享重型分析轨迹和实测加权 ETA；本轮不改变生产 `mdrun` 的 CPU/GPU 资源分配策略。

## 验证

- MD 科学策略、盒型、EM/NPT 质量门、执行计划/状态/清单与 Qt 控件定向回归通过。
- 全项目回归：503 passed，11 subtests passed，0 skipped、0 failed。
- 当前测试环境未运行真实外部 GROMACS/CUDA 轨迹；复杂金属/共价体系继续明确停止并要求专用参数方案，不生成伪拓扑。

# 0.5.36：实测加权 ETA、进度阶段修复与 PCA PBC 闭环

- 根据 2026-07-25 真实日志修复进度在 32.8% 时因说明文字包含 “DCCM” 而直接跳到 96%：阶段识别改为严格前缀匹配，普通状态说明只更新文字与日志。
- 分析进度由等命令计数改为运行成本加权。`gmx help/--version` 几乎不占权重；预处理、RMS/SASA、PCA、聚类和 `mdmat` 按长短任务区分。
- ETA 不再按百分比平均速度外推。首个有效命令完成前显示“正在校准”；随后用最近 30 个有效命令的单位工作量实测耗时中位数滚动估算，并显示低/中/高置信度。
- 长命令超过当前预测时显示“正在重新估算”，不再错误显示 0 秒；进入动画/绘图时清除被能力缺失或 PBC 熔断跳过的剩余命令，单独估计后处理。
- `gmx anaeig -s` 使用拟合轨迹导出的 `analysis_reference.gro`，不再让大型体系的原始 TPR 再次触发分子 PBC 重建错误并连带跳过聚类、DCCM 和 `mdmat`。
- 版本统一为 0.5.36。

## 验证

- ETA/PBC 定向回归：22 passed。
- 完整回归：491 passed，11 subtests passed，无跳过、失败或错误。

---

# 0.5.35：真实分析日志修复、手动项目选择与完整结果加速

- 只扫描用户手动选择的项目目录，默认深度 4、最多 10,000 个目录，不跟随符号链接；不搜索父目录、相邻项目、其他磁盘或 WSL。
- 分析页最大化后使用响应式 1–4 列复选框和垂直滚动容器，避免文字裁切及横向空白。
- 根据 127,744 原子、10,001 帧真实日志修复重复 PBC 分子重建：按当前 GROMACS 子命令帮助分别加入 `-normpbc` 或 `-nopbc`；RMSF/`mdmat` 使用拟合轨迹导出的参考结构。
- 同类 PBC 错误触发坐标分析熔断，避免几十个命令重复失败；EDR 热力学分析仍继续。
- 三配体批量 distance selection 每条以分号结束；DSSP 只在能力探测确认存在时执行或回退，不再调用 GROMACS 2025.1 已删除的 `do_dssp`。
- PCA、聚类、DCCM 与残基距离矩阵共享最多约 1000 帧的重型分析轨迹；显式“全帧最高精度”不降采样。首次帧数检测改为轨迹直接 reader，并加入跨重启采样缓存。
- 完整结果缓存校验输入、设置、GROMACS/AutoGMX 版本及全部输出内容指纹；命令断点不再仅信任大小和修改时间。
- Windows Micromamba 包缓存回到用户选择的 AutoGMX 应用目录，避免在盘符根目录创建共享可变缓存。
- 版本统一为 0.5.35。

## 验证

- 日志相关定向回归：29 passed。
- 分析模块回归：76 passed。
- 完整回归：485 passed，11 subtests passed，无跳过、失败或错误。

---

# 0.5.34：双组分导出闭环、电荷不确定性与安装状态证据

## 本次修复

- 修复独立参数化的真实文件名错误：v0.5.33 导出 `component_001.pdb`，但电荷写入器随后查找 `component_1.pdb`，会在拓扑成功后写报告失败；现统一为 `component_1.pdb`、`component_2.pdb`……并加入端到端回归。
- “导出所选组分并生成拓扑”会逐一导出所有所选对象；只选两个时明确得到两个独立 PDB，并在 JSON、CSV、Markdown、PDB REMARK 和项目元数据中记录各自拓扑净电荷与来源。
- 把不确定性拆成两层：已通过整数校验的拓扑电荷求和具有 `numerical_uncertainty_e = 0`；质子化、互变异构体与力场赋值仍标记为 `model-dependent-not-quantified`，不再暗示化学状态已被实验确定。
- 安装记录新增 `initial_classification` 与完成后分类，安装进度不再把最终 `reusable` 状态误写成“安装前状态”。
- 扩展 GROMACS `hbond` 无供体/受体诊断识别，兼容 `hydrogen-bond donor/acceptor` 等文案；此类结果仍只记录一次“不适用”，不调用 `hbond-legacy`。
- 版本、联网 User-Agent、分析计划、工作流报告、Docker 与可选安装器默认值统一为 0.5.34。

## 验证

- 定向回归：14 passed。
- 完整回归：472 passed，11 subtests passed，无跳过、失败或错误（最终发布候选 59.70 秒）。
- 另执行语法编译、敏感文件/编译产物扫描以及源码 ZIP 清单/大小/SHA256 复验；详见 `PYTHON_TEST_REPORT.md`。

---

# 0.5.33：安装环境原位修复、真实报告回归和对象级图表解读

- 根据 `install.log` 定位到旧安装器把“仅缺 `imageio`”误判为整套环境损坏；清理失败又被吞掉，随后在非空非 Conda 前缀执行 `micromamba create`，稳定触发 `Non-conda folder exists at prefix`。
- 私有环境现在分类为未安装、可复用、合法 Conda 可修复、不完整/异物目录或锁定损坏。合法 Conda 环境使用 `micromamba install -f` 原位补齐、重装当前项目并同进程复检；只在确认 AutoGMX 所有权后隔离残留并新建。
- `robust_rmtree()` 不再吞掉只读/占用错误，删除后再次验证目录确实消失。外部无所有权目录拒绝修改；Non-conda 恢复与包缓存恢复都只允许一次，不执行盲目相同重试。
- 安装记录升级为结构化环境状态和动作；CLI、进度条、安装报告与 GUI 明确显示复用、原位修复、新建、隔离残留重建或缓存恢复。
- 根据用户提供的真实 `MD_analysis_report.md` 修复 `gmx anaeig` 组选择 EOF、无供体/受体氢键重复失败、NH4/离子/缓冲剂误作配体、能力表与实际产物矛盾等问题。
- 标准分析返回逐分析 outcome 和逐输出 provenance；每个图记录对象 A/B、选择、拟合/参考、时间窗、度量、单位和参数。
- 报告修正 complex RMSD/Rg/SASA、PCA 特征值谱、cluster size、DCCM 和残基距离矩阵的语义。非时间序列不再报告时间平台、持续漂移或逐帧自相关。
- 图注与结果分析明确实际组件 ID/名称/角色、指标问题、数值范围和证据边界；无供受体氢键标记为化学组成“不适用”，GROMACS 错误压缩为简明摘要。
- 内部版本统一为 0.5.33；分析计划、工作流报告、联网 User-Agent、Docker 标签和可选安装器默认值不再遗留 0.5.29/0.5.4。
- 源码发布器在写包后重新打开 ZIP，验证唯一顶层目录、无重复/目录条目、Deflate、清单集合、大小与逐文件 SHA256。

# 0.5.32：时间区间预处理、多配体批量分析和逐图结果解读

- 以 0.5.31 为唯一基线，保留统一抽帧、分析 CPU 线程、多配体汇总去重、NH4/NH4+ 离子识别、氢键无供受体跳过、`hbond-legacy -nomerge -nthreads`、安全停止、命令指纹和断点续算。
- `choose_analysis_sampling()` 现在按用户选定时间区间统计帧数；首次 `trjconv` 一次性应用 `-b/-e/-skip`。后续坐标分析不重复时间过滤，EDR 能量提取仍使用同一 `-b/-e`，避免坐标和热力学时间范围不一致。
- 默认只生成 center/nojump/fitted 三条预处理轨迹，不再无条件写出未使用的 `complex_fit.xtc`。GUI、CLI 和配置均保留显式导出开关。
- 独立分析配体识别新增 `BUFFERS` 排除，并允许 `--ligand-resname` 覆盖；HEM/FAD/FM​​N/NAD/ATP/SAM/PLP 等辅因子未被永久排除。
- 新增当前 GROMACS 帮助能力探测与可失效缓存。多配体 `gmx distance` 使用 selection 文件和单次 `-oall`；`gmx mindist -ng N` 使用一次中心组加 N 个次级组，并同时验证 `-od/-on` 两个输出。
- 批量 XVG 仅按 `@ sN legend` 唯一映射配体，不按固定列号猜测。命令失败、输出缺失、图例缺失或映射歧义时保留警告并自动退回逐配体命令；结果清单记录 `batch`、`per_ligand` 或 `per_ligand_fallback`。
- 新增 `analysis_plan.json`，在昂贵命令前披露输入、时间范围、采样、能力、配体、批量任务、备用任务、依赖和预计命令数；仍由原 `CommandRunner` 执行、校验、停止和续算。
- 一维科研图内增加精简的样本数、均值 ± SD 和描述性趋势；每个图基名旁写 `.analysis.md/.analysis.json`，并在总报告中链接。解释保持非因果、非过度收敛和非绝对结合自由能边界。
- 默认分析并发仍为 1，未对大型 XTC 同时启动多个 I/O 密集任务；没有为了提高 GPU 占用修改 RMSD、RMSF、接触阈值、PCA、PBC 或拟合参数。

# 0.5.31：独立分析与模拟后分析统一加速

- 根据用户日志定位到真实瓶颈：流程仍在推进，但一次 `gmx mindist` 完整轨迹扫描约耗时 1 小时 23 分；RMSD/RMSF 等命令也分别重复读取同一长轨迹。该阶段属于 GROMACS 后处理，主要使用 CPU，并非 CUDA `mdrun`，因此 GPU 利用率低属于正常现象。
- 独立分析与生产 MD 完成后的自动分析现在共用 `max_analysis_frames` 策略。默认读取轨迹总帧数并计算均匀步长，在第一次 `gmx trjconv` 时仅执行一次 `-skip N`，后续全部分析复用同一条 PBC/拟合轨迹；覆盖首尾完整时间范围。设置为 `0` 可恢复全部帧。
- 独立分析页新增“最多分析帧数”和“分析 CPU 线程”；模拟后分析沿用项目已有 CPU 线程上限，不修改生产 `mdrun`。GROMACS 子进程接收 `OMP_NUM_THREADS`/`GMX_OPENMP_MAX_THREADS`，支持显式线程参数的 `hbond-legacy` 同时使用 `-nthreads`。
- 多配体体系不再同时分析聚合 `Ligand` 组和每个 `Ligand_*` 组，避免同一配体被重复扫描；NH4/NH4+ 在分析识别中归为溶液离子，不再误当配体，同时保留现有 NH4Cl 分子离子参数化与拓扑校验。
- 新版 `gmx hbond` 若明确报告所选配体没有供体和受体，则直接记录科学警告，不再执行必然失败的旧实现；兼容回退改用 `gmx hbond-legacy -nomerge -nthreads N`，解决角度分布与 merge 冲突。
- 每次运行写出 `analysis_sampling.json`，并在 `analysis_summary.json` 与图文科学报告中披露原始帧数、抽帧步长、预计分析帧数和瞬态事件限制。回归测试覆盖独立分析、模拟后分析、抽帧只执行一次、CPU 线程、氢键回退、多配体去重和 NH4 识别。

# 0.5.30：MD/分析安全停止与断点续算、完整轨迹动画、科研出图统一

- MD 进度页、首页已有项目续跑和独立分析页均增加安全停止按钮；停止状态与失败状态分离，不弹错误报告。
- Windows 子命令使用隐藏控制台和独立进程组：界面不出现黑框，同时可向原生 GROMACS 发送 `CTRL_BREAK`，等待其写入检查点。
- 普通分析命令新增输入/命令/输出指纹断点；重新运行时仅复用身份一致且非空的已验证输出。
- 独立分析新增整体轨迹 MP4，均匀覆盖首帧到末帧；逐帧缓存和 MP4 签名支持停止后续算。
- ImageIO 与私有 `imageio-ffmpeg` 纳入核心分析环境定义、真实探针、自动下载和复检，无需系统 FFmpeg。
- 所有 Matplotlib 科研图统一白底、克制蓝/青/紫配色、无冗余网格、可编辑字体，并导出 SVG、PDF、600 dpi TIFF 和 300 dpi PNG。
- 动画预览写入图文报告，同时明确它是定性概览，不能替代 RMSD、距离、接触、聚类或自由能证据。
- 新增停止控制、运行中取消、命令断点、动画采样、环境策略和出图契约回归测试。

# 0.5.29：修复分析进度永久停在 0%，新增实时运行日志

- 根因是独立分析的 `StandaloneAnalysisWorker` 只保存在 `_run()` 局部变量中；PySide 可能在 `QThread.started` 调用工作对象前回收 Python 包装对象，留下仍在运行但没有实际工作的空线程。此时界面计时器继续更新，进度、命令和结果始终为 0。
- 页面现在在 `self._analysis_worker` 中保存工作对象的强引用，并且只在线程结束后释放，确保真正调用分析入口。
- 工作对象新增启动握手；正常启动后立即显示 0.5% 和“正在准备输入文件”。若 5 秒仍未启动，会停止空转并直接显示错误及日志入口，不再无限等待。
- 每次分析创建 UTF-8 `logs/analysis_live.log`，记录时间、输出目录、所选分析、阶段百分比和诊断；界面新增“打开运行日志”和“复制当前日志”。
- 页面每秒增量读取 `logs/commands.log`，显示 GROMACS 命令结果；失败或超时会附带最近 12 行 stdout/stderr。最终失败仍生成 `logs/analysis_failure.log`，汇总输入、进度、界面日志路径和最近命令证据。
- 打开分析页后，若真实导入发现 Matplotlib 或其他核心分析包缺失，会自动在 AutoGMX 私有环境中下载并复检；只安装实际缺失的包，不修改系统 Python，也不重装无关包。
- 对照 `analysis/` 实际导入、分析环境策略、三个 Conda 环境文件、`requirements.txt` 和 `pyproject.toml`；补齐标准 Python 包元数据中遗漏的 SciPy、Seaborn、Plotly、Pillow 与 MDAnalysis 等核心依赖，10 项核心分析包现在保持一致。
- `gmx_MMPBSA/AmberTools` 继续作为明确的可选高级端点自由能环境，不混入核心环境自动强装；其 GROMACS 版本约束仍在运行前单独拦截。
- 整库回归：407 passed、2 skipped（精简审查解释器无 Matplotlib），另有 11 subtests passed。

# 0.5.28：分析失败日志直接显示

- 分析环境检测或修复失败时，在“分析软件与环境”区域直接展开专用诊断面板，不再要求用户滚动到底部控制台寻找原因。
- 面板显示本次退出码、缺失 Python 包、缺失 GROMACS 命令、状态记录路径、完整安装日志路径和最近 180 行子进程输出；支持展开/收起、复制以及用系统程序打开完整日志。
- 子进程无法启动时同样生成可见诊断；下载中途失败且尚未写入新状态记录时不会误用旧记录。
- 独立轨迹分析失败时新增 `logs/analysis_failure.log`，保存错误诊断、输入清单、所选分析、已完成百分比和最近 240 条命令记录，并在页面显示“打开分析失败日志”按钮。
- 失败面板使用独立的红色证据边框，与常规深色运行控制台分层，正常运行和成功状态不会显示该面板。
- 整库回归：403 passed、2 skipped（精简审查解释器无 Matplotlib），另有 11 subtests passed。

# 0.5.27：分析环境下载响应、分析进度与 ETA

- 修复页面自动检测仍在运行时点击“自动下载 / 修复”被静默忽略的问题：修复请求现在会排队，检测结束后自动执行。
- 分析环境子进程增加明确的启动失败处理；缺少打包控制台组件或子进程无法启动时立即恢复按钮并显示原因，不再停在无反馈状态。
- 环境检测/下载/复检/保存过程使用机器可读进度事件，界面显示百分比、阶段与已耗时；Micromamba 首次下载长时间没有新日志时仍持续显示运行状态。
- 独立分析新增命令级进度：显示当前 GROMACS 子命令、完成比例、已耗时和动态预计剩余时间。兼容回退导致命令数增加时，进度不会倒退。
- 修复只勾选“最小距离 / 接触数”时因未同时勾选 COM 距离而不执行 `gmx mindist` 的独立选项逻辑。
- 整库回归：402 passed、2 skipped（精简审查解释器无 Matplotlib），另有 11 subtests passed。

# 0.5.26：检查点完整性、EXE 子进程与自由能环境修复

- 检查点新增输出路径和输出指纹校验；小文件使用完整 SHA256，大型轨迹使用首/中/尾采样、大小和纳秒时间戳，避免每次续跑完整读取超大 XTC。旧检查点首次读取时原位升级，后续修改可被发现。
- `grompp` 现在记录 MDP、坐标、拓扑、索引和前序 CPT 输入；MD 完成标记绑定 TPR。建盒、溶剂化和 QM 也补齐真实输入依赖，修改上游文件后不会静默复用旧结果。
- 源码 GUI 继续用当前 Python 运行脚本；PyInstaller GUI 改由同目录 `autogmx-cli` 分派安装器与工作流，修复 EXE 中扫描、安装、预检、参数化、模拟、续跑和分析环境修复误启动第二个 GUI 的问题。
- GROMACS 能力探测保留裸命令的 PATH 解析，不再把 `gmx` 错误改写成当前目录下不存在的文件。
- MM/GBSA 高级选项新增 `gmx_MMPBSA` 可执行文件/包装器选择；运行时依次解析显式配置、环境变量、已注册分析环境和 PATH，并把选中程序所在目录前置到子进程 PATH，配置错误会明确停止而不是静默使用另一套工具。
- 整库回归：400 passed、2 skipped（精简审查解释器无 Matplotlib），另有 11 subtests passed。

# 0.5.25：分析环境自动下载与 GROMACS 官方兼容自查

- 核心分析环境统一纳入安装器：NumPy、SciPy、Pandas、Matplotlib、Seaborn、Plotly、Pillow、Jinja2、Markdown、MDAnalysis 随 AutoGMX 私有环境自动下载并真实导入验证，不写入系统 Python。
- 安装流程新增“自动下载并检查分析环境”阶段；分析页新增状态、重新检测和“自动下载 / 修复”，旧环境缺包时可在 GUI 日志内完成修复并继续原分析，无黑色控制台窗口。
- GROMACS 分析命令按真实 `gmx help` 检查；`hbond/hbond-legacy`、`dssp/do_dssp`使用兼容替代组，并记录 `sham/xpm2ps` 等可选能力。
- 复用已有 GROMACS 时接受官方支持路线中的 CPU、CUDA、SYCL、HIP 与 OpenCL 构建，不再把 AMD/Intel/Apple GPU 后端误判为损坏。
- GROMACS 2026 源码 CUDA 构建新增 CUDA Toolkit 12.1+ 检查；Linux/macOS 源码构建提前拒绝可识别的 GCC <11 或 Clang <14。
- 第三方 `gmx_MMPBSA` 不冒充 GROMACS 官方组件；当前上游要求 GROMACS `<2026`，检测到 2026 时明确停止该可选端点自由能步骤，基础分析和概率 FEL 不受影响。
- 新增 `GROMACS_OFFICIAL_AUDIT.md`，记录 `trjconv` 组合限制、`hbond` 新旧实现、`covar` 二次方规模风险、`sham` 解释边界及尚需真实硬件/人工复核的项目。

# 0.5.24：GROMACS 2025 轨迹预处理修复与论文级图文分析报告

- 修复真实运行中的 GROMACS 2025.1 致命错误：不再把 `-pbc nojump` 与 `-fit rot+trans` 放在同一次 `gmx trjconv`。新顺序为 `-pbc mol/center` → 单独 `-pbc nojump` → 单独 `-fit rot+trans` → 导出复合物；原始轨迹不会被覆盖。
- 错误诊断现在能识别 “PBC condition treatment does not work together with rotational fit”，直接提示升级后续跑，不再显示“未匹配到已知模式”。
- 分析页新增“快速分析、标准论文分析、酶催化分析、蛋白–配体分析、蛋白稳定性、完整高级分析”预设和“打开图文报告”按钮。
- 所有一维 XVG 图输出 300 dpi PNG、矢量 SVG/PDF、原始 CSV；时间序列加入均值虚线和滑动平均，RMSD/Rg/SASA/热力学/距离/接触等同时输出概率分布。
- PCA 使用按模拟时间着色的 PC1–PC2 散点图；FEL、DCCM 和残基距离矩阵同步输出 SVG。
- 每张图均计算均值、中位数、标准差、IQR、范围、自相关时间、有效样本数和自相关修正 95% CI；时间序列用滑动窗口斜率、均值变化和方差变化估计相对平台。
- 自动生成 `analysis/report/MD_analysis_report.md/.html/.pdf`，每张图包含图注、关键结果、结果分析、科学意义、需要结合的结果和注意事项；缺失项目明确记录缺什么、如何补充和对其他分析的影响。
- 不同配体残基建立独立 `Ligand_<resname>` 组并分别输出 RMSD、RMSF、SASA、氢键、距离和接触，同时保留原有合并配体结果用于向后兼容。
- 温度、压力、密度、势能、总能量、动能、体积和守恒能量改为分别调用 `gmx energy`；某个可选能量项不存在时不会丢失其他成功项目。
- 首页新增“继续已有项目”：选择旧项目的 `config/project.yaml` 后直接调用可断点续跑工作流，实时显示阶段、累计物理时间、完成百分比、GPU 确认状态和预计剩余时间；成功后自动打开最终报告，失败后自动打开新的错误报告。
- 整库回归：378 passed、2 skipped（精简测试解释器无 Matplotlib），另有 11 subtests passed；在带 Matplotlib 的真实渲染环境中，新增 PNG/SVG/PDF 与图文报告测试全部通过。

# 0.5.23：真实体系快速测速并自动采用最快 GROMACS 参数

- “系综、采样与硬件”新增“生产 MD 前测试最快 GROMACS 参数并自动采用”；新建图形项目默认开启，旧项目和纯命令行默认保持关闭，升级不会偷偷增加计算。
- 测速在 NPT 完成并生成生产期 TPR 后运行，同一份 TPR 只改变 `-ntmpi`、`-ntomp`、CPU/GPU 任务放置和 GPU 设备，不改变力场、积分步长、温压耦合、坐标或拓扑。
- 按用户要求采用快速模式：默认每组 2000 步、最多 5 组、单组 60 秒超时，测试当前配置、GPU 优先的较少 CPU 线程、CPU/GPU 均衡、GPU 非键合 + CPU PME，以及 CPU 对照；无 GPU 时改测不同 MPI/OpenMP 组合。
- 从 GROMACS `Performance: ns/day hour/ns` 读取实际速度，按 `ns/day` 排名，自动把本轮测试最快的成功组合用于生产 MD；不支持的组合只记为失败，所有组合失败才停止。
- 运行页实时显示第几组/共几组；完成后显示本轮最快 `ns/day`、MPI/OpenMP、GPU 策略、完整命令及所选生产期的粗略耗时估算。
- 结果输出 `reports/gromacs_benchmark.md/.csv/.json`，完整列出每组参数、状态、速度和失败原因；相同 TPR/GROMACS/候选设置复用已有结果，命令行也可运行 `md_workflow.py benchmark --config ...`。
- 修复“关闭 CUDA 后不传任务放置参数、CUDA 构建仍可能自动用 GPU”的歧义；CPU 模式和测速 CPU 对照现在显式使用 `-nb cpu -pme cpu -bonded cpu -update cpu`，且不传 `-gpu_id`。

# 0.5.22：宿主机原生 GROMACS 与跨平台路径兼容

- Windows 自动模式不再把 GROMACS、AutoGMX 图形界面或文件选择器转入 WSL/Docker/虚拟机：优先复用本机 `gmx.exe`，否则把已校验的 GROMACS 2026.3 官方源码构建到用户选择的 Windows 目录。
- Windows 本地构建由 AutoGMX 私有环境提供 CMake 3.28+，使用 Visual Studio 2022 C++ Build Tools、Release 配置、静态库和 GROMACS 支持的 FFTPACK；CUDA 构建要求宿主机 CUDA Toolkit，并兼容从 `CUDA_PATH` 发现未加入 PATH 的 `nvcc.exe`。
- Linux 与 macOS 继续使用各自宿主机上的 Micromamba GROMACS 环境；显式 WSL/Docker 模式仍保留用于兼容，但永远不会由 Windows 自动模式偷偷选中。
- 分子输入、项目目录、输出目录和独立分析输入统一从宿主机原生文件对话框选择；迁移旧项目时可把 `/mnt/c/...` 起始路径转换回 `C:\...`。
- 旧版“整个 GUI/GROMACS 位于 WSL”的安装记录在 Windows 上会进入可视迁移/修复，不再重新打开只能浏览 Linux 路径的 WSL 图形界面；旧环境不删除，非 GUI 命令行兼容入口仍保留。
- WSL2 仍可由用户单独勾选为 AmberTools/ACPYPE 配体参数化后端，它不决定 GROMACS 的安装位置，也不改变 Windows 原生文件选择。

# 0.5.21：安装器改为分子动力学工作站校准界面

- 按 `frontend-design` 重新建立安装器视觉方向：以科学仪器控制台为主题，使用石墨蓝、实验室白和分子青，唯一的强调元素是“检测电脑 → 选择方案 → 安装组件 → 运行验证”实时轨道。
- 撤回 0.5.20 的“显示高级选项”安装布局；安装模式、AutoGMX 位置、版本、CPU/CUDA 和配体环境位于“安装方案”，GROMACS 独立位置、代理、离线包、验证与权限位于“路径、网络与验证”，不再依赖隐藏开关。
- 修复 Tk 表单输入控件被打包为卡片并排兄弟、导致理想窗口宽度达到 2049 像素的问题；调整候选表列宽，并加入整页滚动以兼容 1366×768 等低高度屏幕。
- 实时日志改为深色仪器读数面板，进度和耗时保持可见；PySide6 向导使用同一阶段轨道、分组表单和实时进度条，失败后仍可原地重试。
- 保留 0.5.20 的危险目录拒绝、固定 SHA256、HTTPS 降级保护、脚本路径引用、SSH 参数校验及卸载保护，没有为视觉层新增第三方依赖。

# 0.5.20：安装界面精简与安全边界审查

- 按 ponytail 原则删除安装页重复的只读“软件目录”展示，只保留真正可修改的“AutoGMX 安装位置”；代理、离线包、独立 GROMACS 目录、烟雾测试和管理员许可默认收进“高级选项”。
- 安装设置增加就地校验，提前拒绝危险目录、无效代理、缺失离线包和未选择 GROMACS 的 `existing` 路线；失败弹窗给出日志路径，底部可直接打开日志目录。
- PySide6 安装向导增加高级选项折叠、可访问日志名称、进程启动失败处理和“重试当前步骤”，不引入新的 UI 依赖。
- 修复 Windows 卸载批处理在 Python 清理失败后仍继续删除目录的问题；现在先校验可处置目录，要求安装记录存在，并在前一步失败时立即停止。
- 离线 Micromamba 改为使用 AutoGMX 内置下载清单的固定 SHA256，不再信任离线包内可同时被替换的旁置摘要；离线清单拒绝绝对路径和 `..` 越界。
- 下载器拒绝 HTTPS 跳转降级到 HTTP；自动生成的 Bash、PowerShell、CMD 激活/启动脚本统一安全引用用户路径；SSH 主机、用户名与端口增加边界校验。
- 完整回归为 356 passed，另有 11 subtests passed。

# 0.5.19：多电脑兼容安装与核心/可选 WSL 拆分

- 修复“已检测到可复用 GROMACS 2025.1，仍因自动追加 WSL 安装而变成 `requires_admin=true`，最终报缺少 `--allow-admin`”的问题。
- 可视化安装器默认执行核心安装：复用已有 GROMACS 时不安装 WSL、不要求管理员权限或重启，仍会创建/验证 AutoGMX 私有 Python、GUI 和分析环境。
- AmberTools、ACPYPE、Open Babel 改为明确的可选 WSL2 配体环境；已有 `.itp/.gro` 拓扑时无需安装。此前已有且验证通过的配体环境会自动复用。
- 用户主动选择配体环境但电脑未启用 WSL 时，界面先提供“完整路线 / 改为核心安装 / 返回”选择；继续完整路线时使用 Windows UAC 重新启动安装器，并保留安装目录及已选 `gmx.exe`。
- 安装设置新增实时路线摘要，明确是否会用到 WSL、管理员权限和重启；Tk 与 PySide6 两套安装向导使用相同的可选项和命令参数。
- 新增三类跨电脑回归：已有 GROMACS 且无 WSL 的核心安装、无 WSL 的显式配体路线、已有 WSL 的配体路线，并检查两套图形安装器参数传递。

# 0.5.18：隐藏运行期 WSL 黑色控制台窗口

- 根据用户截图定位到运行期 ACPYPE/Antechamber 由 `workflow.runner.CommandRunner` 启动 `wsl.exe`，此前仅启动器隐藏了控制台，长时间参数化仍会保留黑色 WSL 窗口。
- Windows 后台工作流命令现在统一使用 `CREATE_NO_WINDOW`；stdout/stderr 继续捕获到 `commands.log`、工作流日志和 GUI 日志面板，不影响进度与错误诊断。
- WSL 发行版检测、`wslpath` 转换、Conda/工具探测以及安装器非交互检测也使用无窗口启动，消除环境扫描阶段的闪烁黑框。
- 保留“打开 WSL 终端”按钮的交互行为；用户主动点击时仍会显示终端。需要管理员交互的安装命令也不强制隐藏。
- 新增后台运行入口覆盖测试，并回归 WSL 探测、Conda 发现、命令日志和安装器逻辑。

# 0.5.17：可选 CPU、内存与 GPU 资源分配及实时监测

- “输入与参数”页新增资源控制：CPU 可按目标百分比或线程数选择；内存可按百分比或 GiB 设置软上限；GPU 可选择设备编号和 10–100% 卸载强度。
- CPU 请求按本机逻辑处理器换算成 `mdrun -ntomp`；GPU 强度不是伪造的硬利用率限制，而是映射为轻度混合、均衡混合和 GPU 优先三种确定的任务分配。
- 动力学阶段 10–39% 只把非键任务放到 GPU；40–79% 把非键和 PME 放到 GPU、键合与更新保留在 CPU；80–100% 请求非键、PME、键合和更新全卸载。能量最小化仍只请求其支持的非键 GPU 计算。
- 内存上限明确标为软限制：GROMACS 没有受支持的硬 RAM 百分比参数，运行中超过阈值会在界面警告，不会突然杀死进程破坏轨迹或 checkpoint。
- 运行页每 3 秒显示整机 CPU、系统内存、所选 NVIDIA GPU 利用率和显存占用，并同时显示用户目标/软上限；`nvidia-smi` 查询在 Windows 后台隐藏且带超时。
- 新增纯函数资源换算、GPU 分档、混合 mdrun 命令和 GUI 控件回归测试。

# 0.5.16：CUDA 优先、CPU 参数化提示与模拟物理时间/ETA

- 根据用户日志确认本次尚未进入 GROMACS MD：任务停在 WSL 内 ACPYPE/Antechamber 的 AM1-BCC/GAFF2 配体参数化，该阶段主要使用 CPU，不能利用 GROMACS CUDA；`3221225786`（`0xC000013A`）表示进程被 Ctrl+C、关闭窗口或外部操作终止。
- 已验证安装记录显示 `GPU support: CUDA` 时，GUI 默认勾选“CUDA 优先”。动力学阶段使用单 GPU 全卸载参数：`-nb gpu -pme gpu -bonded gpu -update gpu`，并指定 GPU 0、启用 CPU 线程绑定；能量最小化只卸载其支持的非键相互作用。
- 从 `mdrun` 日志读取 GPU 任务映射，在界面显示“已请求/已确认/未确认 GPU offload”，避免只凭任务管理器利用率猜测。
- 准备阶段识别 ACPYPE、Antechamber、Open Babel、pdb2gmx、grompp、溶剂与离子步骤，显示主要资源、步骤已用时间及典型参考剩余范围；明确提示此时 MD 物理时间仍为 0。
- 进入 EM/NVT/NPT/生产 MD 后每秒读取 Step/Time，显示当前阶段和累计物理时间、总体百分比、任务总用时、动态预计剩余时间及预计完成时刻。ETA 使用近期实际进度速率，不再把前期配体参数化时间错误放大到 MD 估算中。

# 0.5.15：成功预检被误报为 grompp 失败的修复

- 根据用户提供的两组 `commands.log`、`workflow.log`、`checks.jsonl` 和完整界面文本复核：GROMACS 2025.1/CUDA 与 RTX 4060 检测均成功，全部预检为 PASS，实际没有执行 `grompp`。
- 修复实时日志诊断器把成功预检 JSON 中“`pdb2gmx/grompp` 是后续权威检查”的正常限制说明误判为“grompp 预处理失败”。实时诊断现在必须先看到明确失败证据，例如非零退出码、`Command failed`、`Fatal error`、异常或超时。
- 收紧 grompp 规则：不再仅凭单词 `grompp` 或任意 `Fatal error` 报告拓扑错误；真实的 grompp 非零退出、残基拓扑缺失、atomtype 冲突等仍会给出原有修复建议。
- 新增成功预检文本、真实 grompp 失败和 GUI 必须启用失败证据门控的回归测试。此修复不改变已选多配体、逐配体参数化或 NH₄Cl 配置。

# 0.5.14：首页启动崩溃与双电脑安装路径修复

- 修复 0.5.13 首页把 `runtime_status` 定义误放到独立分析页、随后在 `MainWindow._home()` 中引用未定义变量，导致主界面初始化以代码 2 退出的问题。
- 新增首页作用域回归检查，并在无图形显示服务器的测试环境中真实执行首页构造；分别覆盖“尚无安装记录”和“已有 GROMACS 2025.1/CUDA 安装记录”。
- 明确并测试两类电脑的自动路线：已安装受支持的 GROMACS 2024+ 时只复用和验证现有 `gmx`；未安装时进入 WSL 安装路线，保留用户所选 GROMACS 版本及 CPU/CUDA 自动选择。
- 本次修复只更新 AutoGMX 源码，已经安装的 GROMACS、私有 Python 环境和运行目录无需删除或重装。

# 0.5.13：GROMACS 版本选择与“下一步”静默失败修复

- 可视化安装器和 PySide6 安装向导新增可编辑的 GROMACS 版本选择：`auto`、2026.0、2025.4、2025.3、2025.2、2024.5，也允许输入其他 2024+ 年份或完整版本。
- 版本选择、CPU/CUDA 构建选择彼此独立；生成的 Micromamba 环境使用同时包含具体版本与 CPU/CUDA build 的 MatchSpec。显式版本不会误复用另一版本的已有 GROMACS。
- 安装计划、进度、安装记录和自检报告同时记录“请求版本”和“实际版本”；具体版本不匹配会作为必需检查失败，不再假装安装成功。
- 修复隐藏 `wsl.exe` 后主界面启动错误被吞掉、表现为打开 `AutoGMX.bat` 却不进入下一步的问题：WSL GUI 输出写入 `runtime/logs/gui.log`，失败时弹出中文错误、日志路径和末尾详情。
- 可视化安装器启动失败后保留并改名右下角按钮为“重试：进入模拟设置”；“已有环境只检查”在 Windows 遇到 WSL 安装时会把检查委托给相应 WSL2 发行版，不再用 Windows Python 错查 Linux 路径。

# 0.5.12：Windows `gmx` 命令、CPU/CUDA 自动选择与运行环境状态

- 修复 WSL 安装完成后 PowerShell 无法识别 `gmx`/`Gmx`：安装器会生成 Windows→WSL 参数转接脚本，将绝对 Windows 文件路径转换为 WSL 路径，并把代理目录加入当前用户 PATH；重新打开 PowerShell 后可直接运行 `gmx --version`。
- 可视化安装器新增 `auto / cuda / cpu` 构建选择，默认 `auto`。Windows 检测只负责预选，进入真正运行 GROMACS 的 WSL/Linux 后再次调用 `nvidia-smi` 确认 NVIDIA GPU、驱动 CUDA 接口和架构。
- Micromamba 环境使用明确的 conda-forge CPU/CUDA build MatchSpec，不再让求解器任意选择；auto 模式下 CUDA 环境不可创建时只清理 AutoGMX 私有环境并自动回退 CPU，原因写入安装计划和报告。
- 安装后用真实 `gmx --version` 核对版本及 `GPU support` 构建字段；首页显示 GROMACS 版本、CPU/CUDA 类型、实际命令和 Windows PowerShell 转接状态。
- 可视化安装默认配置用户 PATH；Windows PATH 更新后广播环境变更。此前修复的无黑色 WSL 窗口、xcb 后端和中文字体检查继续保留。

# 0.5.11：WSL/Qt 中文方框与字体能力自检修复

- 根据用户截图确认问题是 WSLg/Linux 缺少 CJK 字形，而不是 UTF-8 文本解码：英文正常、所有中文统一显示为空心方框。
- Linux/WSL 环境定义新增 conda-forge `font-ttf-noto-cjk=2.004`；Qt 启动时优先查找真实支持中文的字体，并可直接加载 Conda 环境字体或 WSL 下 `/mnt/c/Windows/Fonts` 中用户已安装的微软雅黑/宋体等字体，不复制、不重新分发 Windows 字体。
- 字体选择不再只设置一串可能不存在的名称，而是用 `QFontMetrics.inFontUcs4` 检查“中文分子动力学模拟”的每个字形；控制台字体栈也加入中文后备字体。
- 安装后的真实 GUI 探针新增 `cjk_font_ok` 与字体族报告；窗口可见但中文缺字时安装检查失败，不再误报 GUI 已通过。Windows 启动器检查 WSL 环境时也执行相同的离屏字形探针，从而触发字体环境更新。
- Windows→WSL GUI 子进程使用 `CREATE_NO_WINDOW`，不再弹出持续存在的黑色 `wsl.exe` 终端；WSLg 同时有 X11 时强制选择 PySide6 已带的 `xcb` 平台插件，避免 `Could not find the Qt platform plugin "wayland"`。

# 0.5.10：PowerShell 中文安装计划、可视安装入口与续做逻辑复核

- 以用户提供的 `AutoGMX-Source-v0.5.8` ZIP 为逐文件参考基线复核，确认参考包的全部 228 个源码文件均保留；当前版本只新增进度协议、对应测试和交接说明，没有缺失参考文件。
- 修复 Windows PowerShell 5.1 把 Python UTF-8 中文安装计划按 GBK/OEM 代码页解码，进而吞掉 JSON 双引号并报“传入的数组无效，应为 `,`”的问题。`plan` 输出现在无条件使用 ASCII `\uXXXX` 转义，PowerShell 端另有 UTF-8 和环境变量双重保护。
- 恢复参考包的默认全程可视安装入口：普通双击在环境缺失或失效时打开图形安装器；只有 `-InstallOnly` 自动化路线才走控制台计划解析。图形界面显示阶段百分比、耗时和逐项检查。
- 所有 PowerShell JSON 文件读取显式使用 UTF-8；安装器输出通过 `Out-Host` 显示，避免日志或进度文字污染函数返回值及退出码。
- 恢复并改进参考包的断点续做记录：状态改存于所选运行环境的 `install/installer-state.json`，避免不同安装目录共用 ProgramData 状态；复用前仍必须通过科学 Python 和 GROMACS 的真实能力检查。

# 0.5.9：首次安装 Python 路径污染修复与 3.16 前向识别

- 修复 `Start-AutoGMX.ps1` 首次创建私有 Python 3.12 时，Micromamba 的进度输出进入 PowerShell 成功管道，导致 `$Python` 同时包含整段安装文字和 `python.exe` 路径的问题。
- Micromamba 输出现在通过 `Out-Host` 只显示、不参与函数返回；调用端只取最后一个返回候选，并再次执行 Python 版本、Tk 和路径探针后才继续。
- 已经成功创建的 `C:\Users\<用户>\AppData\Local\AutoGMX\bootstrap\python` 可直接复用，无需删除或重新下载。
- Windows `py` 启动器和兼容性扫描新增 3.15、3.16 选择器；模拟 `3.16.6` 会标记为“可引导、必须隔离回退”，不会向该解释器强装科学二进制依赖。
- 截至 2026-07-22，官方 Python 3.16 仍是 3.16.0a0 开发分支，并没有正式 3.16.6；因此本项只宣称前向策略与模拟测试，不虚构真实 ABI 验证。
- 修复旧安装报告为 PASS、但记录的科学 Python 已损坏时仍跳过安装，随后报 `Installation passed but the recorded AutoGMX Python environment is not runnable` 的问题。启动器现在会重新执行 Tk、PySide6、NumPy/Pandas 等真实导入和 GROMACS 2024+ `--version` 检查；失效时自动进入修复。
- 私有环境复用不再只看 `python.exe` 与 `conda-meta/history` 是否存在；实际能力探针失败会在安全的私有环境范围内执行干净重建，再运行完整 Python、GUI、GROMACS/`mdrun` 自检。
- 安装命令新增结构化阶段进度、百分比、耗时和逐项检查结果；可视化安装器实时显示，持久状态写入 `runtime/install/install-progress.json`，也可用 `install.py progress --prefix <目录>` 只读查看。

# 0.5.8：ACPYPE 电荷确认、卡住超时与可视进度修复

- 修复 GUI 和项目配置把 Open Babel/Gasteiger 部分电荷求和静默四舍五入后直接传给 ACPYPE `-n` 的问题；`-n -4` 之类候选值现在必须由用户针对当前 Ligand 明确确认。
- 手动/确认的形式净电荷继续按组件 ID 独立保存；切换多个 Ligand 时不会把一个组分的电荷带到另一个组分。
- 当前构象和 RCSB 自动参数化都必须收到明确的整数形式净电荷；底层接口拒绝用 MOL2 部分电荷自动代替。
- 配体参数化期间进度页每秒显示实际等待时间，并明确提示不要关闭 WSL/命令行；Antechamber/ACPYPE 最长等待 30 分钟，之后自动停止。
- 命令超时现在以退出码 124 写入 `commands.log`，包含超时秒数和已产生的部分 stdout/stderr，便于区分结构、电荷与环境问题。
- 全量回归为 302 passed，另有 11 subtests passed；新增超时审计与 RCSB 形式电荷护栏测试。

# 0.5.7：Open Babel 重复 MOL2 原子名修复

- 修复对接配体经 WSL/Open Babel 转成 MOL2 后，多个氢原子都叫 `H` 而被预检直接拒绝的问题。
- ACPYPE 前处理现在为重复或不符合 Antechamber 限制的名称生成确定性的元素编号名；名称不超过四字符并按大小写不敏感规则保持唯一。
- 只修改 MOL2 的原子名称字段；原子 ID、坐标、Tripos 原子类型、键连接、残基归属和部分电荷保持不变。
- 重复原子 ID、键引用缺失原子、无键多原子结构等真正的结构错误仍会阻止参数化。
- 新增 `C11O/UNL` 加重复 `H`/已有 `H1` 的回归样例，验证不会产生二次名称冲突。

# 2026-07-21 配体反向识别、记录复用与 UNL 自动参数化修复

- 新增当前配体自动路线：从所选对接复合物中只分离最终选中的小分子，保留其坐标，经 Open Babel 和 ACPYPE 生成匹配的 GAFF2 `ligand.itp`/`ligand.gro`；不会把多个候选配体合并进一次普通 MD。
- `UNL/LIG/MOL` 等未知残基不再当作 RCSB CCD 代码；`HETATM` 明确识别为 PDB 记录类型，`UNL 、HET`、`UNL/HET` 等输入会拆分、忽略占位符并逐个核对真实候选。
- 在同一份目标 pH MOL2 上生成规范 SMILES 与 InChIKey，不重复做坐标转换；先按 InChIKey 精确反向检索 RCSB CCD，再把图搜索结果按当前重元素组成过滤。RCSB 只接收描述符，不上传坐标。
- 只有唯一精确描述符命中才记录 CCD 编号与名称；分子式相同或图搜索相近只列为候选，不自动认定同分异构体。数据库身份不会替换当前对接构象。
- 新增 `ligand_structure_descriptors.json`、`ligand_identification.json`、参数化最新记录和追加历史；RCSB 查询按结构指纹缓存 7 天，离线失败短时缓存。即使 ACPYPE 失败，已有身份检查和失败原因仍会保留。
- 修复 ACPYPE 接收空/无 ATOM 的 MOL2 时产生不透明 `StopIteration` 的问题，提前检查原子、键和残基字段；修复自动生成分子离子/有机共溶剂时配置校验仍错误要求预先存在 ITP/GRO 的问题。
- 普通模式明确保存 `components.primary_ligand`，默认只允许一个最终小分子进入 MD；真正同时存在的多配体复合物仍需显式启用多配体模式并为每个组分提供参数。

# 2026-07-21 WSL 自定义 GROMACS 路径执行修复

- 修复 `install.py` 的 `_wsl_install()` 分支调用未定义 `LOG`，导致 `NameError: name 'LOG' is not defined`。
- 新增 Windows→WSL 安装执行回归测试，覆盖发行版回退、运行目录转换和 `--gromacs-prefix D:\\gromacs` 转换为 `/mnt/d/gromacs`。
- 安装计划中显示 `Ubuntu-22.04` 时，表示系统检测到该发行版；执行阶段仍会重新验证并可回退到 Ubuntu 24.04、后续 Ubuntu 或其他可用 WSL2 发行版。


## 0.5.6 全环境自动安装与 Ligand-only 交互

- Windows 默认双击 `AutoGMX.bat`：无需预装 Python，使用包内固定 SHA256 的 Micromamba 创建/复用私有 Python 3.12 与 Qt 环境。
- 自动复用 GROMACS 2024+；原生 GROMACS 可与 WSL2 内固定 Miniforge/AmberTools/ACPYPE/Open Babel 组合。安装状态、失败、待重启和 24 小时 PASS 缓存均持久化，重复启动可续做。
- 只有 Python、真实 GUI、GROMACS 和所要求的配体环境全部通过时，安装报告才标记成功；“已有环境只检查”保持只读。
- 主界面移除 Protein/Ligand 双栏：全部蛋白/核酸受体链自动保留，只显示可多选的 Ligand 清单。体系类型自动推断，多选明确表示共同进入一个体系。
- 单独 SDF/MOL2 支持 Ligand-only 拓扑参数化；无受体时完整 MD 明确停止。保留当前选定构象反向识别、RCSB、CHARMM-GUI、SMILES 与逐配体配置。
- 恢复缺失的共享 WSL 解析模块，修复 PowerShell 5.1 动态属性/退出码、环境指纹复用、路径配置和安装成功判定，并新增自动环境与拓扑模式回归测试。

### 0.5.6 Python 3.10+ 与外部软件兼容审查

- 源码最低版本明确为 Python 3.10；系统 Python 只作为实际探测后的引导候选，GUI、NumPy/MDAnalysis 等二进制依赖统一进入私有 Python 3.12，不污染或降级用户解释器。
- 新增 `python-scan`、`python-check`、`python-plan`、`python-test`、`python-repair`、`python-report`；3.14/未来 3.x 先做临时 venv 隔离测试，失败时回退而不是硬编码拒绝。
- 新增 Python、GROMACS、CUDA、依赖、软件和操作系统机器可读矩阵，以及安装前 JSON/Markdown/TXT 兼容性报告；“本机真实验证”和“模拟单元测试”分别标记。
- GROMACS 复用除 2024+ 年份外，还会检查 `help commands` 和工作流实际使用的全部子命令；版本标签解析统一到 `config/version_policy.py`。
- 子进程结果新增可执行文件、工作目录、退出码、耗时、超时和异常；支持 UTF-8、本地 Windows 编码与 WSL UTF-16LE 输出，并修复 NVIDIA 型号数字被误判为驱动版本的问题。
- 合并 GUI/命令行重复的 WSL 配体环境安装路线；删除 `latest` 下载方案，统一使用固定版本、SHA256 校验、状态记录和可恢复安装。
- 本地 Windows/Python 3.12.13 全量测试为 299 passed + 11 subtests；未安装的真实 GROMACS、Python 3.13/3.14 和实际 GUI 运行不伪装成已验证，详见 `PYTHON_TEST_REPORT.md`。

## 0.5.5 WSL 发行版动态兼容补丁

- 删除安装阶段对 `Ubuntu-22.04` 的隐式依赖，支持 Ubuntu 24.04 和后续版本。
- 使用字节模式读取并兼容 UTF-16LE、本地化的 `wsl --list --verbose` 输出。
- 忽略 `docker-desktop`，识别默认标记和 WSL1/WSL2 版本。
- 实际探测 `bash`、`python3`、Windows 挂载目录和 `wslpath`，失效发行版自动回退。
- 启动已安装环境时也会重新选择可用发行版，并更新旧的安装记录。
- 新增未来 Ubuntu 版本、UTF-16、WSL1 跳过和 22.04→24.04 回退测试。

# AutoGMX 0.5.5 修改说明

本版本以 0.5.4 为代码基线，保留 Windows 原生环境、已有 GROMACS 2024+ 复用、可选安装位置、CHARMM-GUI 只读查询、有机共溶剂、分子离子和拓扑恢复保护。0.5.5 的核心新增是可选的溶剂/分子离子自动 GAFF2 参数化，并附带界面主题、性能优化与版本号提升；详见下方 0.5.5 小节。0.5.4 及更早历史保留在后。

## 0.5.4 主要变化

- Protein/Receptor 与 Ligand 两栏改为复选列表：左栏可选择多个蛋白/核酸受体，右栏可选择零个、一个或多个其他组分；索引组、电荷、拓扑和报告均按实际角色列表生成。
- 每个被选中的非聚合物都有独立的参数页状态，可分别选择导入或 ACPYPE，并分别指定 ITP/GRO/PRM 与参数家族；拓扑合并仍检查重复/冲突原子类型。
- 新增 `先参数化并生成拓扑`：在 `parameterization/run_XXX` 中生成分离结构、非溶剂化 `topol.top`/`complex.gro`、精确电荷和验证报告，不执行建盒、加水、加离子或 MD。
- 溶剂设置拆分为独立层次：
  - 体相 NaCl/KCl 浓度与中和策略；
  - 可选、经审定的 NH₄Cl/自定义多原子离子盐；
  - 可选有机共溶剂；
  - 实验缓冲液名称/浓度，以及“仅记录”或显式请求；
  - 结构水、金属和辅因子策略。
- 体相盐可与 NH₄Cl 或有机共溶剂同时存在；离子强度和最终组成分别计数，避免旧界面互相覆盖。
- 力场–水模型兼容表加入 AMBER14SB、GROMOS54A7/SPC；界面仅显示已审查组合。所选 `.ff` 或水盒在本机 GROMACS 中不存在时仍会停止。
- 预检输出 `reports/solvent_selection_report.md/.json`。膜蛋白、未建模金属、显式缓冲液和要求保留但未审定的结构水会明确阻止普通水盒流程；固定 pH、His/活性中心复核和忽略低浓度有机物等决策会留痕。
- GROMOS 参数家族可作为人工导入来源；辅因子不再仅因分类而无条件报错，但必须在 Ligand 栏被选中并提供同家族、经审定参数。

## 0.5.5 界面、性能与代码质量优化

本次在不改变科学流程、命令链与既有安全阻断的前提下做工程优化：

- 桌面界面引入统一视觉主题 `app/gui/theme.py`：分子学青绿主色、slate 文本、浅色表面，以及作为“仪器读数”的深色日志/遥测控制台；主按钮、次按钮、分区标题、进度条、页签、滚动条和选择态统一风格。`QApplication` 启动时经 `apply_theme` 应用，属纯表现层，不触及工作流逻辑。
- “输入与参数”长表单按 1–8 编号分区（输入识别、配体参数、QM 单点、体系/pH/缓冲、盐与溶液、力场与水模型、系综、采样与硬件），统一间距与提示层级，降低单页阅读负担；每个控件仍只创建一次。
- 组分识别 `_component_from_atoms` 的残基去重由 O(n²) 列表成员判断改为单遍有序 `dict.fromkeys`，`identify_components` 在每次扫描/预检/准备时更快，结果顺序不变。
- GUI 每秒进度轮询 `collect_simulation_progress` 不再解析已完成阶段的日志，`parse_mdrun_progress_text` 改为流式保留最后一条 `Step/Time`，降低读盘与正则开销；对外进度数值完全一致。
- 清理 `_identify_gro` 中未使用的临时变量等无用代码。既有单元测试未因本次改动新增失败。

## 0.5.5 新增：溶剂/分子离子自动参数化（可选）

在保留"导入已审定 ITP/GRO"为默认与最稳妥路线的前提下，新增可选的自动参数化路线，让有机共溶剂和多原子分子离子无需手工准备拓扑：

- 溶液组分新增 `parameterization` 字段（`import` 默认 / `acpype`）与 `smiles` 字段。选择 `acpype` 时，程序用 Open Babel `--gen3d` 从 SMILES 生成单分子三维结构，再用 ACPYPE/AM1-BCC 生成 GAFF2 拓扑——与既有 AMBER 配体自动参数化完全同一条经过验证的链路。
- 内置预设（DMSO、乙醇、甲醇、乙腈、甘油、异丙醇、丙酮、乙二醇，以及 NH₄Cl 的 NH₄⁺）自带规范 SMILES，选预设即自动填充；自定义分子填写 SMILES 即可。
- 护栏与配体自动路线一致：仅在 AMBER 蛋白力场下可用，必须检测到 `obabel`、`acpype`、`antechamber`；生成后仍走原有校验——单残基单分子、共溶剂中性/分子离子整数电荷、与内置水/离子名不冲突。有机共溶剂仍需真实摩尔质量与密度用于分子数估算。
- 图形界面"额外溶液组分"新增"溶液组分参数化"下拉与"溶液分子 SMILES"输入；选自动时自动隐藏 ITP/GRO 导入项。命令行 `init` 新增 `--solvent-parameterization {import,acpype}` 与 `--solvent-smiles`，交互式 `init` 也会询问溶液参数方式（import/acpype）并在选自动时提示 SMILES、跳过 ITP/GRO。
- 发布版本从 0.5.4 提升至 0.5.5；`pyproject.toml`、`app`/`workflow` 的 `__version__`、报告与 CSML User-Agent 同步更新，源码与 Windows 包命名随之变为 `v0.5.5`。
- 自动生成的 GAFF2/AM1-BCC 参数属于通用力场估计，正式研究前仍应复核电荷、质子化与原子类型；本路线面向常见小分子溶剂，复杂或强极化物种请仍走审定导入。新增 7 个单元测试覆盖生成、校验与护栏。

## 0.5.5 分析增强：DCCM 与残基距离矩阵

参考社区 GROMACS 分析技能（DuIvySkills 的 gromacs-protein-analysis、gromacs-md-executor），在既有 RMSD/RMSF/Rg/氢键/接触/SASA/PCA/自由能景观之上补齐两类残基级矩阵分析，保持"真实 gmx + 轻量后处理"风格：

- Cα 动态互相关矩阵（DCCM）：用 `gmx covar -ascii` 对 C-alpha 选择生成协方差，再在 `analysis/matrices.py` 里按 `C_ij = <Δr_i·Δr_j>` 求 3×3 块迹并归一化为 [−1,1] 的 N×N 相关矩阵，红蓝热图区分协同/反相关运动。
- 残基最小距离/接触矩阵（RDCM）：用 `gmx mdmat -mean` 生成 XPM，内置 XPM 解析器转为数值矩阵并作距离热图。
- 两者都写入 `analysis/dccm`、`analysis/contacts`，输出 300-dpi PNG/PDF 与原始 `.npz`，并纳入 `analysis_summary.json`（含 DCCM 描述量与解释性说明）和最终报告的图表区；默认由 `analysis.dccm`、`analysis.residue_contact_matrix` 开关控制，可关闭。可选工具/组缺失时按既有方式记录警告，不伪造结果。新增 5 个单元测试覆盖协方差归一化、DCCM 相关性符号与 XPM 解析。

## 0.5.5 界面精简：默认只看必要项 + NH4Cl 一键盐

- "输入与参数"页拆成"必要项"与折叠的"高级选项"。默认只显示常用流程：对接文件与组分识别、配体参数（导入或自动 ACPYPE）、pH 与体相盐、蛋白力场与水模型、温度/压力/时长/重复数/GPU。载入对接文件后，用户主要就是勾选几个配体再往下走。
- 体系类型、实验缓冲液、额外溶液组分（分子离子/有机共溶剂全部字段）、结构水与辅因子策略、CHARMM-GUI 联网、QM 单点、MM/GBSA 收进一个默认折叠的"高级选项"面板，点按钮展开；所有原有功能与写入的 YAML 完全不变，只是默认不占屏。
- 体相盐下拉新增 `NH4Cl`。因为 NH₄⁺ 不是单原子 genion 物种，选它会自动走分子离子路线：在 AMBER 力场下用 ACPYPE 从内置 `[NH4+]` SMILES 生成 NH₄⁺ 拓扑，按盐浓度插入并配 CL⁻ 反离子；非 AMBER 力场会给出明确提示，且不与高级选项里的额外溶液组分重复配置。NaCl/KCl 仍走原 genion 路线。

## 0.5.5 安装位置、自动 PATH 与全流程手册

- 安装位置：`--prefix` 决定 GROMACS 与私有运行环境的安装目录（图形界面第一步的运行环境目录）；`existing` 模式或 `--existing-gmx` 复用已有合格 GROMACS。
- 安装后自动配置 PATH（新增 `installer/path_configurator.py`）：`install --configure-path`（图形界面向导默认勾选）在 Linux/WSL 幂等写入 `~/.bashrc`/`~/.profile`，在 Windows 用 PowerShell 更新用户级 PATH（不改系统 PATH、不提权）。无论是否勾选，都会在 `<prefix>/install/` 生成 `activate-autogmx.sh`/`.ps1` 供手动 source；安装记录写入 `path_configuration`。新增 6 个单元测试覆盖脚本生成与幂等写入。
- 新增 [`MD_WORKFLOW_GUIDE.md`](../../MD_WORKFLOW_GUIDE.md)：从安装/选位置/配 PATH 到 `validate→prepare→EM/NVT/NPT→生产→analyze→report` 的详细操作手册，含最小双肽实例与蛋白–配体（导入 / 自动 ACPYPE）实例、输出目录说明、结果解读与排错。源码包与 Windows EXE payload 均包含该手册。

## 0.5.5 实时诊断、纯水选项与配体参数自动查找

- 实时报错与错误诊断（新增 `workflow/diagnostics.py`）：把常见 GROMACS/AutoGMX 失败信息归类为"可能原因 + 具体修改建议"（力场未安装、家族不兼容、缺 obabel/acpype、电荷非整数、LINCS/NaN、未跟踪输出、找不到 gmx、grompp 残基/原子类型等）。命令行失败时打印诊断并在 `reports/error_report.md` 写入报告（含最后一条失败 gmx 命令输出）；图形界面在运行日志里**实时**标出识别到的错误（`⚠ 实时诊断`），任务失败后可一键打开错误报告。新增 8 个单元测试。
- 体相盐新增"纯水（无额外盐）"选项：不加体相盐，是否加最少中和离子仍由"电荷处理"决定；选中时浓度输入自动禁用并置 0。
- 配体参数自动查找（新增 `workflow/param_discovery.py`）：按当前配体残基名，在输入文件所在目录及 `params`/`toppar`/`ligand` 等常见子目录搜索匹配的 ITP（按 `[ moleculetype ]` 名或文件名），并配对同名 GRO/PRM 自动填入；图形界面"自动查找配体参数"按钮一键完成。只定位候选文件，仍走原有导入校验，不发明参数。

## 0.5.5 Windows→WSL2 配体参数化后端（修复原生 Windows 找不到 ACPYPE/Antechamber）

问题：原生 Windows 只用 `shutil.which()` 检查 PATH，而 AmberTools/ACPYPE 只装在 WSL2 里，导致 GAFF2 配体参数化报 `missing command(s): acpype, antechamber`。0.5.5 新增混合后端（新增 `workflow/wsl_backend.py`），Windows 保持原生 GROMACS/GPU，配体工具在 WSL2 中调用：

- WSL 检测：解析 `wsl --list --verbose`（兼容 UTF-16、`*` 默认标记、本地化状态、WSL1/2 版本），选择合适的 v2 发行版。
- 工具检测：不再用 `shutil.which` 判断 WSL 内命令，而是 `wsl -d <发行版> bash -lc "…command -v acpype/antechamber/parmchk2/tleap/obabel"`，可先 `source ~/miniforge3/etc/profile.d/conda.sh && conda activate autogmx-ligand`；也支持不用 Conda、直接给绝对路径。`inspect_environment` 会把 WSL 内找到的工具并入 `optional_tools`，预检不再误报缺失。
- 路径转换：`windows_to_wsl_path` 优先 `wslpath -a`，失败回退确定性转换（`F:\a b\c` → `/mnt/f/a b/c`，正确处理空格与中文）；并有 `wsl_to_windows_path`。
- 安全执行：所有 WSL 命令构造为 argv（Windows 侧不用 `shell=True`），`bash -lc` 内每个路径/参数都 `shlex.quote` 转义，力场（gaff/gaff2）、电荷方法（bcc/…）、配体名（字母数字下划线）走白名单/格式校验，净电荷强制整数，杜绝命令注入。ACPYPE 在 WSL 内对挂载的 Windows 目录（/mnt）产出文件，Windows 侧照常收集并校验，且检查文件非空、不只看返回码。
- 配置：新增 `execution`（platform_mode / gromacs_backend / ligand_backend=auto|windows|wsl|disabled）与 `wsl`（enabled/distribution/conda_*/executable_paths）块，全部有默认值，旧配置自动兼容。错误信息给出 `wsl --install -d Ubuntu`、`wsl --set-version <发行版> 2` 和 conda 安装命令等具体指引。
- 新增 18 个单元测试（列表解析、UTF-16 解码、路径转换、安全命令构造与注入防护、工具检测、白名单校验、后端模式）。Windows GROMACS/GPU 检测与既有 Linux/WSL 安装流程均未改动。

## 0.5.5 联网从 RCSB 直取配体结构并自动生成拓扑

在只读 CHARMM-GUI 候选查询之外，新增一条真正"联网直取 + 本地生成拓扑"的路线（新增 `workflow/rcsb_fetch.py`）：

- 直取结构：按 PDB 化学组分三字母码（如 ATP/HEM）从 RCSB 公共化学组分库下载权威结构 `https://files.rcsb.org/ligands/download/<CODE>_ideal.sdf`（回退 `_model.sdf`）。请求固定主机 `files.rcsb.org`、拒绝跨主机重定向、有超时与 5 MB 大小上限、30 天缓存、记录 SHA256，不登录、不上传。CHARMM-GUI Ligand Reader 需登录、ATB 下载 API 为 on-request，故不适合直接爬取——这些仍走"打开页面 + 引导下载 + 导入"。
- 自动生成拓扑：`ligand.generate_gaff2_topology_from_structure` 用 Open Babel 把下载的 SDF 转 mol2、按目标 pH 处理质子化，再用 ACPYPE 生成 GAFF2 拓扑；`parameterize_ligand_from_rcsb` 一步完成"取结构→生成 ITP/GRO"。仅 AMBER 力场；原生 Windows 自动经上面新增的 WSL2 后端运行；产物仍走既有单残基/电荷校验，且检查文件非空。
- 图形界面："从 RCSB 联网获取配体并生成拓扑（GAFF2）"按钮，在后台线程（复用只读网络任务的安全关闭机制）下载并参数化，完成后自动填入 ITP/GRO 并切到导入方式；失败给实时诊断。
- 下载得到的是候选参考结构，质子化/互变异构体/电荷仍须人工复核。新增 7 个单元测试（代码校验、下载/缓存/回退/非 SDF 拒绝、取结构→ACPYPE 端到端、AMBER 限制），用可注入的 opener 与 MockRunner 覆盖，无需真实联网。

## 0.5.5 桌面集成：可点击启动器、卸载入口与错误日志

安装成功后自动创建桌面集成（新增 `installer/shortcuts.py`、根目录 `uninstall.py`，都会随源码包/EXE payload 发布），默认开启，`install --no-shortcuts` 可关闭：

- 可点击应用：生成无窗口启动器（Windows `AutoGMX-launch.cmd` + `Start-AutoGMX.vbs`，Linux `autogmx-launch.sh`），用 PowerShell `WScript.Shell` 在桌面和开始菜单创建 `AutoGMX.lnk`（Linux 写 `~/.local/share/applications/autogmx.desktop`）。双击即启动 GUI，输出统一追加到错误日志。
- 卸载：注册到 Windows「设置 → 应用/添加或删除程序」（`HKCU` Uninstall 键，无需管理员），点"卸载"运行生成的 `Uninstall-AutoGMX.cmd`——先跑 `uninstall.py`（删快捷方式、注册表项、shell PATH 段），再由 cmd 在解释器退出后 `rmdir` 运行环境，避免删除正在运行的 python。`uninstall.py` 跨平台，拒绝删除盘符根/主目录，只删安装记录的运行环境目录。
- 错误日志：单一可查文件 `<运行环境>/logs/autogmx.log`，启动器把 GUI 输出追加进去，GUI 启动异常也会写入；首页新增"打开错误日志"按钮，一键打开。
- 命令构造全部参数化并对路径加引号（空格/中文安全），PowerShell/reg 调用可注入以便测试；新增 13 个单元测试覆盖各内容/命令构造、Linux 启动脚本与 .desktop、注册表命令、卸载器（危险路径拒绝、profile 段移除、保留/删除运行环境）。Windows GROMACS/GPU 检测与既有安装流程未改。

## 0.5.5 自由能盆地分析模块（新增，不改动原分析流程）

针对 `workflow.log` 里"原生 Windows 只提示 WSL"的问题与"加一个分析模块"的需求，本轮做两件事：

- 配体不可用报错更可操作：`workflow/ligand.py` 在原生 Windows 缺 `acpype/antechamber` 时，不再只提示 WSL，而是列出三条已内置的回退路径——启用 WSL2 配体后端（`execution.ligand_backend: wsl`）、按 3 字母代码从 RCSB 直取并自动建拓扑、或把现成的 `<resname>.itp` 放进对接输入目录/`params`·`toppar`·`ligand` 子目录由自动查找加载。
- 新增 `analysis/energy_landscape.py`：把流程**已经产出**的两个集合坐标（默认 PCA 的 `pca/pc1_pc2.xvg`，也支持 RMSD×回转半径等任意 XVG 组合）通过玻尔兹曼反演 ΔG=−RT ln P 变成吉布斯自由能面，并定位自由能极小值（亚稳态）：给出每个盆地的 ΔG（kJ/mol 与 kcal/mol）、布居（最近邻帧占比）以及最接近盆心的代表帧/时间（便于 `gmx trjconv -dump` 抽结构），输出带标注的自由能面图、`.npz` 数据与 `.json` 汇总。纯 NumPy 后处理，**不触发任何 GROMACS 命令、不修改标准分析流程**。
- 加装方式与 DCCM 一致：`analysis/pipeline.py` 在既有 landscape 块之后新增一段只读 `pc1_pc2.xvg` 的附加块（`analysis.free_energy_basins` 开关，默认开），把结果写入 `analysis_summary.json` 的 `free_energy_basins` 与 `interpretation.basins`；`workflow/reporting.py` 把盆地图纳入图表并在"构象分析"列出每个亚稳态。`configs/default.yaml` 增补开关（向后兼容默认值）。新增 6 个单元测试（玻尔兹曼反演、极小值定位与非极大抑制、帧分配/代表帧、编排器 JSON），全套 153 passed。

## 0.5.5 一键构建：把当前源码全自动融合进单文件 EXE

需求：让"源码与压缩包完全融合"，即打进单个 EXE。原理上单文件 EXE 由 `packaging/build_windows_exe.py` 生成——它先用 `prepare_payload()` 把**整棵当前源码树**复制进 `payload/` 并写校验清单，再由 PyInstaller 以 `--add-data` 内嵌；所以只要在本机构建，生成的 EXE 必然融合最新源码。PyInstaller 不能交叉编译，这一步必须在 Windows 上跑（Linux 无法产出 Windows EXE），但已做到"给一个 Python、其余全自动、一键完成"：

- 新增双击即用的 `Build-AutoGMX-Windows.bat`：以 `-ExecutionPolicy Bypass` 调 `build-windows-exe.ps1`，结束 `pause` 保留窗口；非技术用户双击一个文件即可。
- `build-windows-exe.ps1` 现在一条命令跑完全程：自动定位 Python 3.10–3.12（带 Tcl/Tk）→ 建私有 `.build-venv-exe` → 装 PyInstaller → `build_windows_exe.py` 把当前源码打进 `AutoGMX-Setup-v<版本>.exe` → **自动接力** `build_release_archives.py` 重打 `AutoGMX-Windows-v<版本>.zip` 与 `AutoGMX-Source-v<版本>.zip`（均带 `.sha256`）→ 列出 `dist\` 产物。只想要 EXE 可传 `-SkipArchives`；找不到 Python 时给出可执行的安装指引。
- 两个 `.bat`/`.ps1` 已登记进发布清单：`build_release_archives.SOURCE_FILES` 与 `build_windows_exe.PACKAGE_FILES` 均包含，故一键脚本随源码包发布、也进入 EXE payload（释放出来的程序目录可自给自足地重建）。
- 验证（可在 Linux 直接复现，因为 `prepare_payload` 只是复制+哈希，跨平台）：对当前树跑 `prepare_payload()` 得到 `payload version = 0.5.5`、110 个文件，且 `analysis/energy_landscape.py`、`installer/shortcuts.py`、`uninstall.py`、`Build-AutoGMX-Windows.bat` 等新代码全部在内——证明在 Windows 上构建时这些都会被打进 EXE。新增 `tests/test_packaging_fusion_v055.py`（3 项）守护"新代码与一键构建入口在两个发布清单里、版本一致"。

用法（Windows）：把 `AutoGMX-Source-v0.5.5.zip` 解压，双击 `Build-AutoGMX-Windows.bat`（或 `powershell -ExecutionPolicy Bypass -File build-windows-exe.ps1`），完成后 `dist\` 里的 `AutoGMX-Setup-v0.5.5.exe` 即为融合 0.5.5 源码的单文件安装程序。

## 0.5.5 无 EXE 的一步式安装并使用

需求："可以不用 EXE，只要能安装，然后一步能直接使用"。为此新增一个双击即用的入口，绕开 PyInstaller/Windows 交叉编译的限制，纯源码即可跑：

- 新增 `AutoGMX.bat`（Windows 双击）/ `AutoGMX.sh`（Linux·macOS）与其后端 `Start-AutoGMX.ps1`。逻辑：定位（必要时用 winget 引导）Python → 若 `runtime\install\installation.json` 不存在则**打开可视化安装向导 `visual_installer.py`**（与 0.5.4 相同的图形流程：系统/显卡检测、扫描并复用 PATH 上已有的 GROMACS、选择安装方式、实时安装日志，装完自动进入文件选择与模拟界面）→ 若已安装则直接无窗口启动 `launcher.py gui`。`AUTOGMX_APP_ROOT` 指向解压目录，运行环境落在同目录 `runtime\`，与 `launcher.py`、`visual_installer.py` 默认一致，无位置歧义。首次双击=图形安装+自动进界面，之后每次双击=直接打开。
- Linux/macOS 的 `AutoGMX.sh`：检测到桌面（`DISPLAY`/`WAYLAND_DISPLAY`）且 tkinter 可用时同样打开可视化向导，否则回退到控制台 `install.py install --yes`，装完启动界面。
- 编码修复（此前反馈：中文控制台下 `.bat` 报 `'run'/'ext'/'app'/'Policy' 不是内部或外部命令`）：`.bat` 被中文 Windows 以 GBK 读取，UTF-8 中文会乱码并可能被当作 `&` 拆行执行片段。已把 `AutoGMX.bat`·`Start-AutoGMX.ps1`·`Build-AutoGMX-Windows.bat`·`build-windows-exe.ps1` 全部改为**纯 ASCII 英文 + CRLF**（程序界面仍是中文，因为那是 UTF-8 的 Python，安全）；并加了守护测试禁止这些入口脚本再混入非 ASCII 字节。
- 与既有能力协同：安装阶段的桌面集成（`installer/shortcuts.py`）照旧创建桌面/开始菜单快捷方式；图形安装向导 `Start-AutoGMX-Installer.bat` 与 CLI 分步安装保持不变，未删除任何原有路径。
- 发布同步：三个入口 `AutoGMX.bat`·`Start-AutoGMX.ps1`·`AutoGMX.sh` 已登记进 `build_release_archives.SOURCE_FILES` 与 `build_windows_exe.PACKAGE_FILES`，随源码包发布并进入 EXE payload。
- 测试：新增 `tests/test_one_step_launcher_v055.py`——校验三个入口文件存在且在两个发布清单中，并验证"未安装时 `launcher.main(['gui'])` 返回 2 并提示"这一契约（一步脚本据此触发安装）。全套通过。

用法（Windows）：解压 `AutoGMX-Source-v0.5.5.zip` → 双击 `AutoGMX.bat`。Linux/macOS：`./AutoGMX.sh`。

## 0.5.5 独立分析模块（GUI「分析模块」页 + `autogmx analyze` CLI，共用后端）

需求：能单独打开分析模块、导入外部轨迹、自动执行常用分析并导出——不必先跑模拟。

- 新增共享后端 `analysis/standalone.py`：`discover_inputs()` 把一组文件或一个项目目录分类成拓扑(.tpr)/轨迹(.xtc·.trr，优先 xtc)/坐标(.gro)/能量(.edr)/索引(.ndx)，自动识别配体残基名（排除氨基酸/核酸/水/离子），并在开始前报告缺失或不匹配（满足"不得运行到中途才失败"）。`run_standalone_analysis()` 复用已审定的 `write_analysis_index`（从坐标建确定性索引与组号）、`preprocess_trajectory`（PBC 校正/居中/拟合）、`run_standard_analyses`（RMSD/RMSF/Rg/SASA/氢键/距离/接触/DSSP/PCA/聚类/DCCM/残基矩阵/能量），再做 `plot_xvg` 出图、每个 XVG 导出 CSV（不覆盖原始 XVG）、并在选了 PCA+盆地时用 `analyze_energy_landscape` 生成自由能盆地；写出 `analysis_summary.json`。
- 无 EDR 也能跑：`analysis/standard.py` 的能量提取块加了"有 EDR 才运行、否则记为跳过"的守护（全流程里 EDR 一定存在，向后兼容）。
- GUI：`app/gui/main_window.py` 新增「分析模块」标签页 `AnalysisPage` + 后台线程 `StandaloneAnalysisWorker`。支持选文件/选项目目录、显示识别到的拓扑/轨迹/配体、复选 14 个分析项与预设（全部/常用/蛋白稳定性/蛋白–配体）、时间范围、输出目录、实时进度与日志、失败时用 `diagnose()` 给出建议、一键打开输出目录。GUI 与 CLI 共用同一后端。
- CLI：`app/cli.py` 增加 `analyze` 子命令 → `analysis.standalone.main`；用法 `autogmx analyze <文件…|项目目录> -o <输出> --select common|all|protein_ligand|…`。
- 测试：新增 `tests/test_standalone_analysis_v055.py`（8 项）——分类与缺失/多轨迹告警、预设展开、选项映射、CSV 导出、配体残基识别、以及用注入式假 runner 跑通 `run_standalone_analysis` 全链路（含无 EDR 跳过与自由能盆地）。全套 168 passed（仅 2 个先前就有的 Windows-only launcher 用例失败，非本次改动）。

## 0.5.5 WSL 环境管理页（GUI「环境管理」标签）

- 后端（`workflow/wsl_backend.py` 新增）：`probe_environment()` 返回组件状态表（WSL2、Linux 发行版、Miniforge/Conda、obabel/acpype/antechamber/parmchk2/tleap），每行 `component/status(ok·missing·unknown)/backend/version/detail`；`wsl_conda_present()` 只检查 base conda（不激活尚不存在的目标环境）；`create_ligand_environment_command()` 返回**安全**的 `wsl.exe … bash -lc "source …conda.sh && conda create -n <env> -c conda-forge python=3.11 ambertools acpype openbabel -y"`（env 名经 `validate_conda_env_name` 校验并 `shlex.quote`，固定包集、无用户插值）；`environment_ready()`/`environment_diagnostic_text()` 供就绪判断与诊断导出。
- GUI（`app/gui/main_window.py` 新增 `EnvironmentPage` + `WslProbeWorker`/`WslInstallWorker`）：状态表格（正常绿/缺失红）、检测环境、一键“安装/修复配体环境”（后台流式日志，装完自动重测）、打开 WSL 终端、复制安装命令、导出诊断报告。检测与安装均在后台线程；安装前弹确认，只在用户空间创建 Conda 环境。作为主窗口「环境管理」标签页。
- 测试：`tests/test_wsl_environment_v055.py`（6 项）——env 名校验/拒绝注入、安全 create 命令、注入式假 run 的状态表（present/missing/conda）、无 WSL 时置为 unknown、诊断文本。

## 0.5.5 Windows 安装包层（Inno Setup + PyInstaller，源码交付）

把应用做成"真正可安装/卸载/升级"的标准 Windows 软件所需的构建资产（在 Windows 上运行脚本即产出 `AutoGMX-Setup-x64.exe`；Linux 无法交叉编译，只交付源码/脚本）：

- 版本单一来源：新增根 `version.py`（`__version__`），`app/__init__.py` 从它导入；测试断言 `version.py == pyproject.toml == app.__version__` 三者一致。
- 数据目录规范：新增 `app/paths.py`——程序目录（冻结时=EXE 目录）、用户数据 `%LOCALAPPDATA%\AutoGMX`（logs/cache）、配置 `%APPDATA%\AutoGMX\config`（Linux 用 XDG）；用户 MD 项目**不**放这里，卸载永不触碰。可用 `AUTOGMX_DATA_DIR`/`AUTOGMX_CONFIG_DIR` 覆盖。
- PyInstaller：`packaging/autogmx.spec`（冻结 GUI `AutoGMX.exe` 无控制台 + CLI `autogmx-cli.exe`，收集 PySide6/analysis/workflow 子模块与 configs/templates/docs 资源）+ 入口 `packaging/entry_gui.py`·`entry_cli.py`。不打包 GROMACS（运行时检测复用），Linux 工具走 WSL2。
- Inno Setup：`packaging/installer.iss`——装到 `{autopf}\AutoGMX`、开始菜单/可选桌面快捷方式、稳定 `AppId`（支持覆盖升级）、`.autogmx`/`.yaml` 关联（可选任务）、许可证/版本信息/安装日志/装完可启动；卸载只删 `{app}`，并在 `[Code]` 里明确提示"项目和结果不会被删除"，再分别询问是否删缓存/日志与用户配置（默认保留），**绝不**递归删除用户项目。为让中文正确显示，`.iss` 存为 UTF-8 BOM + CRLF。
- 构建脚本（PowerShell）：`clean_build.ps1`（清 build/dist/venv）、`build_windows.ps1`（建 venv→装依赖→跑测试→PyInstaller，测试失败拒绝出正式包，`-DevMode` 例外）、`verify_build.ps1`（校验两个 EXE + 冒烟 `autogmx-cli analyze --help`）、`build_installer.ps1`（定位 ISCC→按 `version.py` 编译→SHA256 + 含 git commit/时间/Python/Inno 的构建报告）。
- 测试：`tests/test_installer_layer_v055.py`（8 项）——版本单一来源、数据目录（覆盖/Windows AppData 布局、绝不落在 Program Files）、打包资产存在、`.iss` 关键指令（Program Files 安装、AppId、`.autogmx` 关联、卸载保留项目）、`.iss` 为 UTF-8 BOM、`.spec` 产出两个 EXE。

## 0.5.5 统一虚拟化后端层 + 安装断点恢复/回滚 + NSIS/清单

面向"一体化安装 + 多虚拟化后端自动调用"的大规格，本轮交付其可在 Linux 上完整实现并测试的架构核心（NSIS/PyInstaller 的实际编译仍需在 Windows 上跑）：

- 统一 Linux 后端（新增 `virtualization/` 包）：`base.LinuxBackend` 抽象接口（detect/start/stop/run/upload/download/health_check）+ `BackendStatus`/`CommandResult`；`WSLBackend` 包装既有 `workflow.wsl_backend`（WSL 共享盘，上传即路径映射）；`SSHVirtualMachineBackend` 走 SSH/SCP，**仅密钥、不接受明文密码**，命令与路径全部 `shlex.quote`，并修正了 `~/` 路径被引号包裹导致家目录不展开的问题（保留前导 `~/`）；`manager.select_backend()` 按优先级自动选择：健康的 WSL2 → 缺工具的 WSL2（可修复）→ 可连的 SSH 虚拟机 → 无，`ligand_backend=wsl/ssh/windows` 可强制。主工作流从此可经统一接口调用，不必硬编码 `wsl.exe`。12 项测试（安全命令构造、注入拒绝、检测、优先级选择）。
- 安装断点恢复与安全回滚（新增 `installer/install_state.py`）：`InstallState`（阶段、已完成/待完成组件、是否需要重启、`created_artifacts`）持久化到 `%ProgramData%\AutoGMX\installer-state.json`（可 `AUTOGMX_INSTALLER_STATE` 覆盖）；`save/load/clear`、`mark_completed`、`resume_point`（优先 `next_action`）；`rollback()` **只删除本次安装记录的产物**（自深到浅、拒绝根/家目录），绝不动用户已有的 WSL 发行版、Conda 环境或项目。7 项测试。
- NSIS 与清单：`packaging/dependency-manifest.yaml`（组件版本单一来源：GROMACS/Miniforge/配体 Conda 环境/可选 Linux VM 镜像，含 sha256/url 占位）；`packaging/installer.nsi`（Unicode MUI2，简中+英文 LangString，典型/完整/自定义组件，装进 `$PROGRAMFILES64\AutoGMX`，`.autogmx` 关联，卸载明确提示"项目不会被删除"、默认保留 AppData 配置、仅可选清缓存，`.nsi` 存为 UTF-8 BOM+CRLF）；`build-offline-installer.ps1`/`build-online-installer.ps1`（定位 makensis→按 `version.py` 编译→SHA256）与 `verify-installer.ps1`（校验产物大小与 SHA256）。`virtualization` 包已登记进两个发布清单。5 项打包测试。
- 全套 204 passed（仍为 2 个先前就有的 Windows-only launcher 用例失败，非本次改动）。

## 0.5.5 直接复用已有环境：Conda 发现 + 环境注册/持久化

针对"已装了 GROMACS/WSL/AmberTools/ACPYPE 却检测不到、被硬编码到 `~/miniforge3` 与 `autogmx-ligand`、重启后选择丢失"的问题：

- Conda 多根发现（新增 `workflow/conda_discovery.py`）：后端无关的 `run_bash(payload)->(rc,stdout)` 接口，在 `~/miniforge3`·`~/miniconda3`·`~/anaconda3`·`/opt/conda`·PATH 等处定位 Conda base（`conda info --base` 或候选根扫描），`conda env list --json` 列出**所有**环境,逐个 `conda activate <prefix>` 后 `command -v` 探测 acpype/antechamber/obabel/parmchk2/tleap;`discover_tool_environments()` 按"工具齐全优先"排序,`best_ligand_environment()` 返回**任意名字**的完整环境(不再要求叫 `autogmx-ligand`)。`workflow/wsl_backend.py` 增 `wsl_run_bash()` 适配器与 `discover_wsl_conda()`(返回指向已发现根/环境的升级版 `WslSettings`)。6 项测试(conda 在非默认根/环境、conda 不在 PATH 时扫描候选根、齐全环境排前、无 conda 报错、升级 WslSettings)。
- 工作流真正复用：`workflow/ligand.py` 的 `_resolve_wsl_ligand_settings` 在配置的环境缺工具时,先 `discover_wsl_conda()` 找已有环境并直接使用;仍找不到才报错,且报错改为环境感知(已选环境/Conda 根·环境名/缺失命令/是否已发现 Conda/可选操作),不再是笼统的 "missing command(s): acpype, antechamber"。
- 环境注册与持久化(新增 `environment/` 包):`RuntimeEnvironment` 统一模型(windows/wsl/linux/ssh_vm…,含 `ownership` 与验证状态)+ `make_environment_id()` 稳定 ID(按身份而非下拉框顺序);`persistence` 存到 `%APPDATA%\AutoGMX\environments.yaml`(Linux 用 XDG,`AUTOGMX_ENVIRONMENTS_FILE` 可覆盖,YAML/JSON 双读);`EnvironmentManager` 提供 register/list/get/select/get_selected/unregister。选择**重启后仍生效**;`unregister` 只删 AutoGMX 记录,`external` 环境永不被卸载删除,只有 `ownership=autogmx` 且用户显式勾选才可删。6 项测试(路径覆盖、稳定 ID、选择跨重启、external 只删记录并清选择、autogmx 可删、非法 ID/角色拒绝)。
- `environment` 包已登记进两个发布清单。全套 216 passed(仍为 2 个先前就有的 Windows-only launcher 用例,非本次改动)。

说明:本轮交付"发现+复用+持久化"的可测试核心;把 GUI「环境管理」页升级成"列出所有已有环境并勾选"、以及安装程序的"扫描已有环境优先"页,是可在此基础上继续叠加的下一步。

## 0.5.5 修复 Windows 深路径安装失败（MAX_PATH / WinError 145）

现象（用户日志）：`micromamba create` 后报"检测到损坏的 Micromamba 私有包缓存",自动清理又失败 `[WinError 145] 目录不是空的`,卡在 `...\AutoGMX-Source-v0.5.5\pkgs\https\conda.anaconda.org\conda-forge\win-64\mdanalysis-…\…\MDAnalysis\analysis\encore\dimensionality_reduction\__pycache__`。根因是**安装目录太深**:包缓存放在 `项目根\pkgs`,而项目根本身在 `F:\gromacsWin\autogmx\77\AUTOGM~3(4)\…` 这样的深目录里,叠加 MDAnalysis 深层文件后整条路径超过 Windows 260 字符上限,导致解压损坏、`shutil.rmtree` 又清不掉(conda 只读文件 + 超长路径)。修复(`installer/environment_manager.py`):

- 包缓存改放到**盘根短目录** `<盘符>:\.autogmx-pkgs`(如 `F:\.autogmx-pkgs`,多次安装共享去重),不再放在深项目目录下——这条最长的路径由此缩短约 60+ 字符,直接消除越界。盘根不可写时回退旧位置并由下面的预检拦截。
- 健壮删除 `robust_rmtree()`:清除只读位、加 `\\?\` 扩展长度前缀、对瞬时占用重试多次——修复 `WinError 145` 清理失败;`_remove_private_tree` 改用它。
- 安装前**路径预算预检** `windows_path_budget()`:在跑几分钟的 micromamba 之前,若运行环境路径叠加已知最深包成员会超过 260,就立即以**可操作的中文提示**失败——建议解压到 `F:\AutoGMX` 等短目录,或用 `AUTOGMX_RUNTIME_PREFIX` 指向很短的目录——而不是两分钟后给个含糊的"目录被占用"。
- 6 项测试(健壮删除只读树/缺失路径不报错、短路径预算通过、复现深缓存越界被拒且提示含 260 与 AUTOGMX_RUNTIME_PREFIX、短盘根缓存救回深前缀、非 Windows 恒通过)。全套 222 passed。

即时可用的绕过:把源码包解压到**很短的目录**(例如 `F:\AutoGMX`)再双击 `AutoGMX.bat`,当前版本也能装成功。

## 0.5.5 SMILES 找配体 + 防误触

- SMILES 生成配体：`workflow/ligand.py` 新增 `validate_smiles()`(字符集/长度/空白校验)、`SmilesLigandResult` 与 `parameterize_ligand_from_smiles()`——直接输入 SMILES,由 Open Babel `--gen3d` 建 3D 结构、ACPYPE 赋 GAFF2/AM1-BCC 电荷(复用已有的 SMILES→拓扑路径,支持 WSL 后端),仅可搭配 AMBER 蛋白力场。GUI 在配体区新增「从 SMILES 生成配体」按钮(在 RCSB 按钮旁),后台线程 `SmilesLigandWorker` + 处理器,依次询问 SMILES/残基名/净电荷,先本地校验再运行,完成后自动填入 ITP/GRO 并切到 import 路线;失败走实时诊断。关闭窗口时等待该线程。5 项后端测试(校验、非 AMBER 拒绝、返回结果、非法残基名拒绝)。
- 防误触:高消耗动作加二次确认——「开始完整模拟」点击后弹确认框(默认"否",提示可能耗时数小时并占用 GPU),避免手滑直接跑几小时;SMILES/RCSB 生成本就先经输入对话框与本地校验,且运行中按钮禁用、重复点击有提示。

## 0.5.5 安装复用 + 编码崩溃 + GUI 启动崩溃修复

- 安装环境复用(装一次，下次直接用)：新增 `installer/runtime_pointer.py`，安装成功后把运行环境位置写入稳定的 `%LOCALAPPDATA%\AutoGMX\runtime-location.json`。`launcher.py` 与 `Start-AutoGMX.ps1` 启动时先看同目录 `runtime`，没有就读该指针复用上次已装好的环境——**即使把源码重新解压到别的目录**也不再重装几百 MB 的环境。`install.py` 装完写指针。6 项测试(路径覆盖、已装判定、存取、优先同目录、同目录缺失时复用指针、都没有返回 None)。
- 修复安装时的 `UnicodeDecodeError: byte 0xb2`：中文 Windows 下 PowerShell/reg/Open Babel 输出是 GBK，而 `PYTHONUTF8=1` 让文本模式按 UTF-8 严格解码，导致读取子进程输出的线程崩溃刷屏。给 `installer/shortcuts.py`、`installer/path_configurator.py`、`workflow/charge.py`、`launcher.py`(wslpath) 的子进程读取统一加 `encoding="utf-8", errors="replace"`。
- 修复 GUI 启动崩溃(退出码 3221226505 / 0xC0000409，PySide6/Qt 原生崩溃)：`launcher.py` 在 Windows 改为**直接运行私有环境的 `python.exe`** 而不是 `micromamba run`——后者激活时会重排 PATH，可能让引导 Python 或 GROMACS 的冲突 Qt/MSVC DLL 先被加载而使 PySide6 崩溃；直接启动可由我们清理过的 PATH 决定 DLL 搜索顺序。同时设 `PYTHONFAULTHANDLER=1`，原生崩溃会在启动日志留下可读堆栈,便于进一步定位。全套 233 passed。

## 0.5.5 界面流畅度：窗口拖动不再卡顿

反馈：窗口拖动有延迟。主因是运行时实时日志 `QPlainTextEdit` 文档无上限地增长，越长重绘越贵，整窗（含拖动）就跟着卡。

- 新增 `_tune_console()` 并作用于全部 5 个控制台（首页扫描日志、运行日志、分析日志、分析检测框、环境管理日志）：`setMaximumBlockCount(2000)` 限制文档行数，让重绘始终廉价；`setUndoRedoEnabled(False)` 去掉只读控制台不需要的撤销历史。长时间模拟刷海量日志也不会把界面拖慢。
- 进度刷新（每秒一次）改为仅在"准备中/运行中"模式切换时才调用 `setRange`，避免每秒重复触发进度条样式重算。

## 0.5.5 去掉 GUI 后面拖着的命令行窗口

上一版为修 0xC0000409 崩溃，改成直接运行环境里的 `python.exe`——但 `python.exe` 会带一个控制台窗口。现修正：`launcher.py` 打开 GUI 时选用**无窗口的 `pythonw.exe`**（找不到才回退 `python.exe`），并以 `CREATE_NO_WINDOW` 创建进程；命令行模式仍用 `python.exe` 以便看到输出。既保留了"直接启动、由清理过的 PATH 决定 DLL 顺序"的防崩溃修复，又不再有多出来的黑窗口。

## 0.5.3 历史变化

- 组分选择改为两个并排的角色栏：
  - `Protein / Receptor` 必选，只列出蛋白或核酸组分。
  - `Ligand / 第二组分` 可选，可从体系中选择任意另一个可模拟组分。
  - Ligand 选择“不添加”时进入 `protein-only` 模式；自由能结合分析自动关闭。
  - 配置明确记录 `components.protein`、`components.ligand`、`components.mode`，同时保留旧 `component_1/2` 字段兼容。
- 结构、拓扑、精确电荷、索引组和项目元数据都支持一个或两个目标组分：
  - 仅蛋白时只生成 `component_1.pdb`。
  - 有 Ligand 时生成 `component_2.pdb`，并把 `Receptor`、`Ligand`、`Complex` 索引绑定到用户所选角色，而不是靠残基类型猜测。
- 溶液离子扩展：
  - NaCl/KCl 继续使用 GROMACS `genion -conc`。
  - 新增 NH₄Cl 预设和可编辑的自定义分子离子盐名称。
  - NH₄⁺ 等多原子离子必须提供同一力场家族、经审定的单分子 ITP/GRO（可选 PRM）；程序验证唯一 `moleculetype`、单残基、原子一致性和拓扑总电荷。
  - 按盒体积和 mM 浓度计算整数分子数，先用 `insert-molecules` 插入分子离子，再补水、按形式电荷加入整数化学计量的单原子反离子，最后单独中和溶质净电荷。
  - 输出 `04_solvation/molecular_ion_composition.json`，最终报告记录请求/实际浓度、分子数、反离子和化学计量。
  - 不把 NH₄⁺ 伪装成一个原子，也不自动发明力场参数。
- 命令行同步支持 `--protein-only`，以及 `--molecular-ion-charge`、`--counterion`、`--counterion-charge` 等分子离子配置。
- 发布版本升至 0.5.3；Windows EXE payload 和源码包均包含 `environment-python-win.yml`。

## 保留的 0.5.2 保护

- 原生 Windows 使用 `environment-python-win.yml`，不虚假声明 win-64 AmberTools；自动 ACPYPE/GAFF2 建议使用 WSL2/Linux。
- 可选择安装位置、扫描并复用 GROMACS 2024+，或对已有完整 AutoGMX 环境只检查不修改。
- 导入配体、共溶剂和分子离子参数时必须人工确认 AMBER、CHARMM 或 OPLS 家族，不能跨家族直接混用。
- ITP/PRM 依赖扁平化、原子类型合并去重与冲突阻断、正确水盒选择、`-maxwarn 0`、solvation/pre-ion/post-ion 拓扑快照和 checkpoint 恢复均保留。
- EM → NVT → NPT → production → analysis → report 分阶段执行，保存命令日志、RMSD/RMSF/Rg/氢键/接触/SASA/PCA/构象自由能景观及可选 MM/PBSA/GBSA 结果。

## 科学边界

自定义溶液路线当前一次接受一个经审定的分子离子组分和一个受支持的单原子反离子，不是任意多盐混合器。金属中心、共价配体、复杂辅因子、膜体系、反应过程和真正的 QM/MM MD 仍需专门参数与人工方案。

## Python 3.9-3.14 bootstrap compatibility

- Fixed the Python 3.9 crash caused by `Callable[[int, int | None], None]` being evaluated as a runtime type alias.
- Lowered the bootstrap source requirement to Python 3.9.
- Kept the private scientific Micromamba environment on Python 3.10-3.12.
- Added Python 3.13/3.14 and `pythoncore-*` discovery.
- Prevented Windows PowerShell 5.1 `NativeCommandError` when `py.exe` probes an unavailable version.

## VMD 2.0 alpha compatibility

- VMD discovery now recognizes the `vmd2` launcher and common VMD 2 alpha
  layouts such as `VMD 2.0.0a6\bin\vmd.exe` and `VMD 2*/bin/vmd`.
- The text-mode probe no longer treats the legacy `vmdinfo version` command as
  mandatory. It accepts a working Tcl interpreter when that optional command
  is absent, and retries once without `-eofexit` for VMD 2 alpha launchers that
  reject the older switch.
- Version parsing accepts VMD 2 alpha strings (`2.0.0a6`, `2.0.1a1`) while
  preserving VMD 1.9.x behavior. The existing Tcl session scripts remain the
  shared path for both generations.
- Focused VMD integration, memory-safety, multimer and residue-focus tests:
  `95 passed`.

## 独立分析 XDR 动画失败隔离

- 处理后的 XTC 在可选整体动画阶段出现 `XDR read error = notfound` 时，
  现在会写入 `animation/trajectory_animation.json`，记录读取阶段、拓扑、
  轨迹和原始错误，不删除或截断轨迹。
- 动画失败不再阻断已经完成的 RMSD/RMSF/SASA/PCA 等数值结果、CSV、图片和
  HTML/PDF 报告；报告会明确列出动画不可用警告。
- 完整可读轨迹的 MP4/预览成功路径保持不变；FFmpeg 环境错误和用户取消仍
  会正常中止，不会被误判为 XDR 问题。
- 新增 XDR 打开/逐帧读取和 standalone 继续报告测试；专项回归 `15 passed`。


## 自定义 GROMACS 安装目录

可视化安装器现在提供“GROMACS 安装目录”选择框。留空时沿用自动位置；也可在命令行中使用：

```powershell
python install.py install --mode auto --prefix "D:\AutoGMX-runtime" --gromacs-prefix "D:\GROMACS-AutoGMX" --yes
```

- **WSL 模式**：自动将 Windows 路径转换为所选 WSL 发行版内的路径。
- **Micromamba 模式**：GROMACS 与其科学依赖安装在所选隔离环境目录中。
- **源码模式**：所选路径直接作为 `CMAKE_INSTALL_PREFIX`。
- **existing/system/docker 模式**：不会移动外部或系统管理的 GROMACS；所选目录仅记录在计划中或被忽略。

## 0.5.28 hotfix — analysis env falsely reports all Python packages missing

**Symptom:** "更换/安装分析环境" fails with every package (numpy, scipy, pandas,
matplotlib, ... MDAnalysis) reported missing, each with the identical error
`module was unexpected at this time.` — even though the AutoGMX conda env has
them installed.

**Cause:** `installer/analysis_environment.py._python_probe_code()` built the
`python -c` probe as a MULTI-LINE string containing a real newline before
`for module,package in specs.items():`. The probe runs via
`micromamba run -p <env> python -c <code>`, and micromamba's Windows run wrapper
re-launches through a shell that splits on real newlines. cmd then saw a bare
`for module ...` and its `for` builtin failed with "module was unexpected at
this time.". `_probe_python_stack` stamps that same stderr onto every module, so
all packages looked missing and the auto-repair re-ran the same broken probe.

**Fix:** The probe is now a SINGLE physical line — the loop/try-except body is
embedded in `exec("...")` using escaped `\n` (no real newline in the argv), so no
shell layer can split it. The other environment probes already use single-line
payloads or `python -m installer.probe` module invocations and were unaffected.
Verified: single-line payload against the real 10-module policy emits the probe
marker; all 13 analysis-environment tests pass.
# 0.5.93：三重复等权联合分析与原始 RMSD/RMSF

- 多重复仍逐条轨迹完成原有完整分析，之后在相同时间窗内以相同帧数和每重复相同总权重运行独立联合阶段；单重复或显式关闭时保持原行为。
- 新增三条未经跨重复平均的原始逐帧 RMSD 图，以及三条各自独立计算的 RMSF 图；重复级均值、样本 SD、范围和探索性 95% t 区间另存，帧数不作为独立重复数。
- 联合轨迹先逐重复完成 PBC 修复，再对齐共同参考，输出 `combined_equal_weight.xtc`、`frame_replica_map.csv` 与 `replica_boundaries.json`；VMD 明确标出边界不是物理时间连续点。
- PCA、聚类和 PC1–PC2 构象概率景观共用一个等权模型并保留 replica 标签；DCCM 逐重复计算后 Fisher-z 等权汇总，接触与二级结构先求每重复占有率再平均。
- 联合阶段按输入指纹拆成 6 个可恢复子步骤，支持安全停止、续跑、进度和 ETA；不覆盖 `analysis/replica_NNN`、生产轨迹或 GROMACS `.cpt`。
- 本次改动只增加 MD 完成后的运行时后处理与报告，不改变力场、MDP、TPR、积分器、原生产轨迹、检查点或数值结果。
# 0.6.12 — Linux 服务器发行版与无任何外加盐

- 新增明确的 `environment.salt.enabled`，关闭时不生成 NaCl/KCl 盐对；自动中和保持独立。
- GUI 增加“无任何外加盐（快捷设置）”，同时关闭体相盐和附加盐。
- 报告分别显示体相盐、分子离子反离子和中和离子，不再把 `NaCl 0 mM` 表述为实际 NaCl。
- 新增 Linux CLI 安装、诊断、后台运行、Slurm 示例及 ZIP/TAR.GZ 发行构建器。
