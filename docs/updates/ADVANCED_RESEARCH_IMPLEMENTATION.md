# 高级科研工作流

## 从 GUI 运行

1. 打开左侧「高级科研工作流」，按「科研分类」或名称筛选。选中一个方法后填写输入和显示的参数。有些方法必填且没有推荐初值，初值仅作填写参考。
2. 给任务起唯一名称，保存到工作流。填写文件型输入时，可以拖入文件。工作流中已有且类型匹配的上游任务可通过 @任务ID 绑定。
3. 在「任务与执行」选择本机 GROMACS 和独立输出目录。只勾选此次需要执行的任务。使用「导出」保存含生效配置的 JSON。重新导入配置后，运行选择保持未勾选。
4. 「运行记录」显示命令和结果清单路径。重试时，使用同一输出目录和任务 ID。状态及清单保存在 workflow_state.json、artifacts.json 和 tasks/<任务ID>/attempt-* 中。采样任务可以请求安全停止。SMD、伞形窗口、AWH、FEP 和 T-REMD 使用原生检查点及经验证的阶段复用。PLUMED 偏置采样重试使用独立新目录，HILLS 接续仍需专门验收。

## 工作流依赖

    SMD → Umbrella Sampling → WHAM 或 Umbrella MBAR → PMF 图表
    AWH 距离采样 → AWH PMF → PMF 图表
    FEP λ 采样或 H-REMD → BAR / MBAR / TI → ABFE/RBFE 循环
    已参数化的端态 A/B → 固定骨架 A/B 拓扑 → FEP 或 H-REMD
    配体自动去耦合 → BAR / MBAR / TI → ABFE 分支
    3 条 RBFE 边 → 三角闭合误差
    REUS → 窗口 MBAR → PMF 图表
    T-REMD / H-REMD / REUS → 副本轨迹解复用
    T-REMD → 温度副本势能重叠
    REST2 或交换 MetaD → 交换诊断或副本轨迹解复用
    构象路径插值 → 路径伞形窗口 → 路径进度 MBAR → PMF 绘图
    已映射的固定端点 → NEB 或零温弦方法 → 势能剖面
    TMD → 已映射路径里程碑 → Path MetaD → HILLS → FES → FES 图表
    MetaD / WT-MetaD / Multiple Walkers → HILLS → FES → FES 图表
    Infrequent MetaD → 首次到达时间统计
    Binding Pose MetaD → 姿势稳定性
    Funnel MetaD → 漏斗轴向 PMF → FES 图表或标准态结合自由能
    MSM → TPT

可以导入各步骤结果清单并只执行后面的分析。WHAM / Umbrella MBAR 的「配对已有窗口」可把外部 TPR 与同一窗口的 pullx 绑定成清单。计算时检查真实 TPR 中的中心、力常数、拉伸原子组、拓扑和主要系综参数。叠加偏置或重叠不足会阻断对应估计。原始输入归属和系综可比性仍需由操作者核对。用于筛选的时间以 ps 表示。

## 科研适用性

- 距离采样接收同原子顺序的 GRO/PDB、预处理展开的 TOP、NDX 与动力学 MDP。MDP 应对应准备完成的体系。拉伸输入中的参考组、移动组和用于 PBC 的锚点必须来自 NDX。窗口轨迹可由指定起始结构产生，也可按明确的距离容差从 SMD 中提取。SMD 做功和静态 PMF 的物理含义不同。
- WHAM、伞形 MBAR 和 AWH 的输出是给定坐标和条件下的相对 PMF。距离 PMF 保留所选坐标的径向测度。标准态、体积、取向、几何和约束修正需要按科学问题独立推导。WHAM 提供 GROMACS 的可选 Bootstrap 与自相关方法。伞形 MBAR 提供状态重叠与 Kish 加权有效帧数，后者未校正时间相关。
- 炼金采样接受已准备的 A/B 拓扑和显式的标量 fep-lambdas（含 0、1）。从真实 DHDL 输出读取导数和所有状态的势能差，再以 RT 转换为 kT。两态 MBAR 给出平衡 BAR 解，多态 MBAR 使用同一方程。TI 用梯形积分和统计块误差估算，误差范围不含数值积分偏差。结果对应单段炼金变换。
- T-REMD 使用 GROMACS 外部 MPI、mpirun、-multidir 和 -replex。只有实际出现交换尝试的日志才可登记交换结果。按目标温度槽输出轨迹，并记录相邻交换及往返。温度槽中的帧跳变使其不适用于普通物理动力学分析。
- MetaD CV 支持原子距离、质心距离、角与二面角。可配置多维 σ、HEIGHT、PACE、WT 的 BIASFACTOR 和非周期 CV 的可选墙势。TMD 使用同映射目标结构与独立的对齐、测量原子组，通过 RMSD 移动谐和约束驱动。生成的目标 PDB 随结果登记。TMD 描述受驱动路径。FES 重构接受无额外墙势的 1–2 维 HILLS。
- MM/PBSA 与 MM/GBSA 使用已有轨迹、TPR、TOP、NDX 和经核对的体系、受体、配体组。支持不同盐浓度、介电常数、按残基分解与可选的正则模熵。GROMACS 2026 现有兼容门禁仍生效。已用 GROMACS 2025.4、gmx_MMPBSA 1.7.1、AmberTools 26.0 验证标准单轨迹流程。结果登记原生报告、逐帧 CSV、原生日志、总端点估计和报告帧数。能量采用 kcal/mol。
- tICA/MSM 只接收已声明且按连续轨迹段分开的等间隔无偏时间序列。跨段不计转移。判定模型在指定时滞下适用仍需收敛、滞后和独立重复检验。
- 每条清单登记计算状态、收敛状态和科学验证状态。当前新计算结果的科学适用性默认未判定。分析与绘图可使用已发布的中间结果，验证使用结果内 SHA-256。

## 外部数据格式

| 方法 | 导入数据 |
| --- | --- |
| BAR / MBAR | CSV 列为 state,time_ps,u_0_kT,u_1_kT,…。每一行是在 state 采到的构象，并包含该构象在所有状态的一致约化能。GROMACS FEP 产生相对于该构象本身状态的能量差，同一列的能量零点平移不影响 MBAR。 |
| TI | CSV 列为 lambda,time_ps,dhdl_kj_mol。同一标量变换路径，λ 包含 0 与 1。 |
| tICA | CSV 首两列为 segment,time_ps，之后是同一顺序的特征值列。 |
| MSM | CSV 列为 segment,time_ps,state。状态须是非负整数，MFPT 目标由已出现的状态标签指定。 |
| WHAM / 伞形 MBAR | GUI 配对各窗口 TPR 和 pullx XVG 后生成清单，或直接使用伞形任务结果。 |

## WSL 副本交换

在 Windows 的「任务与执行」启用「使用本机 WSL 运行高级任务」。填写已配置的 WSL 发行版、Python 和 GROMACS。Python 环境须能导入 NumPy、SciPy、PyYAML 和 psutil。绘图还需要 Matplotlib。选定本地 Windows 磁盘上的工作目录，运行记录显示实际 WSL 命令与输出。软件不会安装任何依赖。

原生 MPI 运行需要与 GROMACS 构建匹配的 mpirun。可在文件输入框键入 wsl:/绝对路径，普通 Windows 文件可拖入。默认支持 WSL 标准 /mnt/盘符 的本机磁盘映射。输出目录统一显示为 Windows 路径，可从图形界面发送安全停止请求。

H-REMD 使用实际 λ 状态作为 MPI 槽。REUS 将相同距离的两个谐和势按 λ 插值。有效中心在两个端点之间线性移动，窗口共用力常数。程序逐样本比较原生外来能量和双谐和势解析值，再登记 REUS 坐标。之后可只选择 REUS MBAR 重构 PMF，或导入交换结果生成诊断图。

在「轨迹与结构」选择「副本轨迹解复用」，绑定一份已完成的 T-REMD、H-REMD、REUS、REST2 或交换 MetaD 清单。任务逐帧检查各槽的 XTC 步数、时间及原子数，再按原生日志把帧分配给初始副本。同一步的帧使用接受交换之前的槽。任务输出每个副本的无损 XTC、逐帧槽位 CSV 与用于读取原子映射的参考 TPR。跨槽轨迹可经历温度、哈密顿量或偏置变化。计算单一目标系综的构象统计应使用该状态的原始槽轨迹。

在「统计与动力学」选择「温度副本势能重叠」。任务用 `gmx energy` 从每个温度槽的 EDR 提取势能，根据所选时间范围和共同分箱计算各槽的概率质量，以及相邻槽逐箱取小值后的总和。输出包括每槽势能序列、直方图和 0–1 重叠系数。该系数随采样长度、分析时间和分箱变化。它与原生交换接受率是两项独立的诊断量。

## 多维 λ 与结合循环

- 在 FEP 或 H-REMD 的 λ 状态表填写 JSON 数组。各行可包含 fep、coul、vdw、bonded、restraint。显式分量从 0 单调到 1，整组向量逐行唯一。留空则读取 MDP 中对应序列。可覆盖软核 sc-alpha、sc-sigma 和 sc-power。核对 GROMACS 实际 DHDL 的分量标签、外来状态和本态能量差。
- RBFE 需要同一 A→B 方向的复合物和溶液分支。值为复合物变换自由能减去溶液变换自由能，再加用户登记的有符号修正。三角闭合支持自动反向符号，但要求同一受体、温度和确切的三个配体身份。
- ABFE 需要三条独立分支，分别为溶液去耦合、受约束复合物去耦合和耦合复合物附加约束。在估计器参数中填写分支类型、配体、受体和约束定义 ID。输入 Boresch 距离、两个夹角及六个力常数。使用带径向与角度 Jacobian 的积分计算标准态约束项，再合成双去耦合循环。力常数单位为 kJ mol⁻¹ nm⁻² 或 kJ mol⁻¹ rad⁻²。扭角项采用最近周期像的谐和势。
- 净电荷变化需要给出修正来源。软件只使用用户登记的有符号修正。合成标准误须事先核对分支独立性，且所有分支均有可用标准误。交换槽 TI 当前不生成忽略跨槽相关性的合成标准误。

## REST2

在「分子动力学模拟」选择「溶质回火副本交换」，填写显式 NVT MDP、完整并净中性的分子 NDX 组、外部 MPI 启动器与缩放因子。各副本使用相同物理温度。缩放为 λ 时，热区内部能量乘 λ，热区–环境相互作用乘 √λ，环境内部项保持原值。缩放梯度留空时，GROMACS 通过 A/B 端态做双副本交换。使用带 PLUMED 补丁的 GROMACS 时可输入从 1 开始递减的 2–8 个缩放值，例如 `[1, 0.875, 0.75]`，为每槽生成独立 TOP 并由 `-hrex` 计算跨哈密顿量能量差。交换报告和轨迹解复用均可读取结果。单一目标系综分析应使用未缩放的槽 0。

当前热区须覆盖所选 moleculetype 的所有实例与原子，使用 Lorentz–Berthelot 混合规则和直接截断的库仑/LJ，不含自定义非键覆盖、热区 1–4 pairs、约束或虚拟点。热区支持若干显式键、角、扭角函数。多副本模式从新目录启动，常见生产力场及 PME、指定残基局部回火仍需接入和验证。

## 自动炼金拓扑和去耦合

在「体系准备」选「固定骨架 A/B 拓扑」，提供同一环境的两份展开 TOP，并填写各自的配体 moleculetype。按配体内残基序号及唯一原子名映射，可纠正 B 的原子排列。程序检查质量、非配体拓扑、键合参数、分子构成与原子类型，并输出映射 CSV 和可独立使用的混合 TOP。默认拒绝净电荷变化。支持相同原子集合、相同键合势下的原子类型及电荷变换。使用 A 顺序的结构和索引。FEP 与 H-REMD 可拖入 TOP，或绑定自动拓扑任务。

「配体自动去耦合」用 GROMACS `couple-moltype` 依次关闭库仑和 VdW，保留分子内作用。选择只有一份副本的配体分子类型、已有 TOP、起始构象及索引。可填写分阶段 λ 表，留空采用预设的两阶段路径。生成的 DHDL 可交给 BAR、MBAR 或 TI 处理。

「Boresch 约束拓扑」从已准备的单态复合物 TOP 和 GRO 读取用户指定的 3 个受体锚点与 3 个配体锚点。计算一个距离、两个夹角、三个扭角的中心，并保存力常数和两份可绑定的 TOP。「炼金 λ 采样」绑定该结果时使用从零到全强度的约束附加拓扑。「配体自动去耦合」绑定同一结果时使用固定全强度的复合物约束。两条分支分别运行并估计自由能；标准态循环使用输出的几何参数和对应力常数。锚点的长时间稳定性和净电荷修正仍需单独核对。

## 固定端点势能路径

「弹性带势能路径」和「零温弦方法」分别使用 GROMACS rerun 力做优化。NEB 支持可选攀爬图像；弦方法对全力松弛后按弧长重新分配图像。导入相同原子顺序和正交盒的起点、终点及一个可选中间构象，可选 NDX 移动组、图像数、步长和最大迭代数。其余原子在所有图像上固定。结果保留 G96 图像、原生能量与力、势能剖面和每轮残力。报告区分达到阈值和达到迭代上限。该结果的横轴是路径长度，G96 时间列是图像编号。零温弦和 NEB 计算势能路径，有限温度自由能路径和动力学需要各自的计算方法。

## 路径元动力学

可独立从 TMD 结果提取指定时间范围的里程碑。原子 ID、拟合和测量权重来自已登记的 TMD 目标参考。Path MetaD 可绑定该结果，或导入用 END/ENDMDL 分隔的多帧参考 PDB。在确认原子映射和周期镜像后，可偏置路径进度 s，也可同时偏置偏离量 z。路径偏离量的 Gaussian σ 用 nm²。保存原生路径 PDB、COLVAR 与 HILLS。兼容的 PLUMED 内核是动态库，旧版 GROMACS 可在方法输入中显式选择。

「构象路径插值」读取同映射的起终点 GRO 和一个可选中间构象。使用 NDX 拟合组对齐，按测量组的笛卡尔弧长等距插值，生成可绑定 Path MetaD 或 Path Umbrella 的参考 PDB。折线路径可用于初始化，构象空间的采样覆盖由后续运行检查。

「路径伞形采样」使用固定参考路径，对无量纲进度 s 施加静态谐和势，并记录偏离量 z。填写升序窗口中心、NVT 温度和力常数。可独立选择「路径进度自由能」，核对平衡后的分析区间和窗口重叠，再用 MBAR 输出相对 PMF。小体系已完成从三个原生窗口到 PMF 图的检查。生产运行要检验正交自由度的覆盖和窗口间重叠。

## 多行者与自由能网格

使用「多行者良调元动力学」时，为所有行者配置相同的集体变量、温度、沉积参数和共享偏置读取步数。每个行者有单独的初速度种子及日志。运行结束后用 PLUMED 原生的读入记录检查共享偏置确实生效。多行者使用同一输出目录的本地文件系统共享 HILLS。各行者只交换偏置信息。中途停止后的共享 HILLS 联合续算仍待验证。

「从 HILLS 重构自由能景观」可读取一维或二维、无额外墙势的受支持 MetaD 结果。多行者模式逐一纳入全部已登记 HILLS。图表任务读取已有 FES，接受新的图题、色图和分辨率，可独立导出 CSV、PNG、SVG 和 PDF。Windows 使用 WSL 内核时在方法输入填写 wsl:/绝对路径，纯绘图可直接用 Windows Python。

## 偏置交换和平行回火 MetaD

偏置交换为 2–8 个同温副本分别配置一个 CV。平行回火为各温度槽使用同一组 CV，并根据各槽温度生成良调偏置。两者都需要支持 GREX 的 PLUMED 补丁版外部 MPI GROMACS、相容的 PLUMED 内核和 `mpirun`。填写采样步数、沉积间隔、交换间隔、MPI rank 数和输出来运行。每槽保存独立 HILLS、COLVAR、XTC 和原生日志，报告相邻交换接受率及 GREX 偏置项。可用「交换 MetaD 单槽自由能」对已登记的一维或二维 HILLS 生成相对自由能网格。当前按槽独立重构，联合重加权和历史偏置续算仍待实现。

## 低频元动力学

选择「低频元动力学」，填写按 CV 顺序排列的起始和目标区间。区间互不重叠，当前接受无额外墙势的 1–4 个 CV。每个重复使用相同的起始坐标、独立的速度与动力学随机种子，以及独立的 HILLS。各重复最多运行至设定步数。逐步输出的 COLVAR 保留首次进入目标区时的 PLUMED 原生平均加速因子，重标定时间为进入时刻乘该因子。未进入目标区的重复按最大运行时长登记为右删失。逐步输出会增加磁盘占用。

「首次到达时间统计」可独立读取结果。分布检验对拟合指数分布做参数 Bootstrap，并对每个模拟样本重新拟合均值。仅在没有删失、事件数达标、未见最后离开起始区至到达目标之间的 Gaussian 沉积、通过分布检验且用户已核对科研前提时，才报告平均首次到达时间及指数模型区间。沉积筛查和分布检验均无法确定过渡态实际受到的偏置。生产计算需要单独确认起始系综、选择的 CV、沉积间隔和过渡态区域的影响。

## 结合姿势元动力学

每个 BPMD 任务使用一个已准备的复合物姿势，可选同原子映射的外部参考。通过工作流将多个姿势建成多个可独立运行的任务。每个任务可指定受体对齐组、完整的配体测量组、靠近配体的受体周期边界锚点、Gaussian 参数及独立重复次数。PLUMED 在受体拟合后偏置配体 RMSD，输出每个重复的 HILLS 和 COLVAR。输入接触是配体和受体间两个原子编号，氢键输入按供体、氢、受体编号。

「结合姿势稳定性」独立设置分析时间范围、距离和角度界值、RMSD 容差与保持率。可查看每个重复的均值、RMSD 容差内帧比例、起始接触或氢键的占有率。含多个姿势的工作流可并列查看各任务输出。该实现用用户列出的几何接触和氢键判据，并采用所选分析区间。文献或商业软件中的自动水网络平衡、对称原子重映射和复合评分仍需独立处理。

## 漏斗元动力学

输入受体拟合组、配体质心组和受体锚点。轴原点与定向点在输入结构的参考坐标系给出，单位为 nm。正方向指向溶剂。轴向限制由上下壁定义，锥半角、切换位置和圆柱半径控制形状。实现使用 PLUMED 通用动作构造解析漏斗。轴向进度是唯一受 MetaD 沉积偏置的坐标，径向距离与静态墙势随 COLVAR 输出。配置时须核对配体在选定周期像下能完整访问结合区、通道和圆柱区。

另建「漏斗轴向自由能」任务，选择锥体内结合区、圆柱内体相区和 PLUMED 可执行文件。用 `sum_hills` 重构的是漏斗约束系综的一维 PMF，同时输出两个区间的帧数与切换数。已有 PMF 可独立绘图，或在「漏斗标准态结合自由能」选择标准浓度和平台容差。修正使用软径向壁的有效横截面积积分。计算前会检查区域采样数、切换数和体相平台，并要求用户核对独立收敛、结合区未截断、圆柱体相区没有显著受体相互作用。已用原生小体系核对坐标及力场势能，并用解析数据核对标准态修正。真实蛋白质–配体体系的定量基准仍待完成。

## VAMP 与 TPT

VAMP 从分段特征表生成左右投影、奇异值和去中心特征上的训练 VAMP-2 分数。时间序列须等步长且连续，跨段不会构造样本对。TPT 读取已登记的平稳 MSM，允许输入互不重叠的起点和终点状态集合，输出正向、反向承诺概率、反应概率及净通量。适用性取决于 MSM 的状态定义与时滞。TPT 汇报的每 ps 通量是该平稳模型下的概率通量。

## 尚未完成

- REST2 的局部热区、常见生产力场与 PME 的能量验证，以及 H-REMD 和 REUS 的跨哈密顿量能量分布诊断。
- 交换 MetaD 的高维及跨槽重加权、联合续算与生产体系科学基准。
- 有限温度 String、Adaptive Path MetaD、TPS、WE，以及对接或聚类结果的专用构象目录。当前可直接选择已导出的结构文件。
- ABFE/RBFE 的增减原子及键合变化、自动选锚点、净电荷修正计算和完整配体基准。
- 全套高级分析，包括 NMA/QHA、溶剂动力学、口袋与通道。原项目已有的分析入口继续独立使用。
- 跨节点队列、并行窗口、逐窗口 GUI 调度与终止事件、集群提交、拖拽式 DAG、完整 CV 编辑器及科学基准验收。

## 参考

- [GROMACS 拉伸与非平衡做功](https://manual.gromacs.org/current/reference-manual/special/pulling.html)
- [GROMACS 多模拟和副本交换](https://manual.gromacs.org/current/user-guide/mdrun-features.html)
- [REST2 原论文](https://doi.org/10.1021/jp204407d) · [GROMACS 炼金参数](https://manual.gromacs.org/2025.4/user-guide/mdp-options.html#free-energy-calculations)
- [PLUMED HREX](https://www.plumed.org/doc-v2.9/user-doc/html/hrex.html) · [PLUMED 偏置交换示例](https://www.plumed.org/doc-v2.10/user-doc/html/special-replica-syntax.html)
- [NEB 切线原论文](https://doi.org/10.1063/1.1323224) · [零温弦方法](https://pubmed.ncbi.nlm.nih.gov/17477585/)
- [GROMACS XTC 与 EDR 文件格式](https://manual.gromacs.org/2025.4/reference-manual/file-formats.html) · [GROMACS 能量提取](https://manual.gromacs.org/2025.4/onlinehelp/gmx-energy.html)
- [GROMACS WHAM](https://manual.gromacs.org/current/onlinehelp/gmx-wham.html)
- [GROMACS AWH 输出](https://manual.gromacs.org/current/onlinehelp/gmx-awh.html)
- [PLUMED METAD](https://www.plumed.org/doc-v2.10/user-doc/html/_m_e_t_a_d.html) · [PLUMED RMSD](https://www.plumed.org/doc-v2.10/user-doc/html/_r_m_s_d.html)
- [低频 MetaD 加速时间与首次通过](https://doi.org/10.1103/PhysRevLett.111.230602) · [动力学分布检验](https://doi.org/10.1021/ct500040r)
- [OpenBPMD 方法](https://doi.org/10.1021/acs.jcim.2c01142) · [Funnel MetaD 原始方法](https://doi.org/10.1073/pnas.1303186110)
- [Boresch 标准态约束项](https://pubmed.ncbi.nlm.nih.gov/38640478/) · [PLUMED PATHMSD](https://www.plumed.org/doc-v2.10/user-doc/html/_p_a_t_h_m_s_d.html)
- [VAMP 原论文](https://arxiv.org/abs/1707.04659) · [TPT 原论文](https://epubs.siam.org/doi/10.1137/070699500)
- [Shirts 与 Chodera 的 MBAR 论文](https://pmc.ncbi.nlm.nih.gov/articles/PMC2671659/)
- [gmx_MMPBSA 参数说明](https://valdes-tresanco-ms.github.io/gmx_MMPBSA/1.7.1/input_file/)

[注册清单、输入输出与参数表](ADVANCED_RESEARCH_METHODS.md)
