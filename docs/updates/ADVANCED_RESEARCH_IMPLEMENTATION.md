# 高级科研工作流

## 从 GUI 运行

1. 打开左侧「高级科研工作流」，按「科研分类」或名称筛选。选中一个方法后填写输入和显示的参数。有些方法必填且没有推荐初值，初值仅作填写参考。
2. 给任务起唯一名称，保存到工作流。填写文件型输入时，可以拖入文件。工作流中已有且类型匹配的上游任务可通过 @任务ID 绑定。
3. 在「任务与执行」选择本机 GROMACS 和独立输出目录。只勾选此次需要执行的任务。使用「导出」保存含生效配置的 JSON。重新导入配置后，运行选择保持未勾选。
4. 「运行记录」显示命令和结果清单路径。重试时，使用同一输出目录和任务 ID。状态及清单保存在 workflow_state.json、artifacts.json 和 tasks/<任务ID>/attempt-* 中。采样任务可以请求安全停止。SMD、伞形窗口、AWH、FEP 和 T-REMD 使用原生检查点及经验证的阶段复用。PLUMED 偏置采样重试使用独立新目录，HILLS 接续仍需专门验收。

## 工作流依赖

    SMD → Umbrella Sampling → WHAM 或 Umbrella MBAR → PMF 图表
    AWH 距离采样 → AWH PMF → PMF 图表
    FEP λ 采样 → BAR / MBAR / TI
    MetaD / WT-MetaD → HILLS → FES

可以导入各步骤结果清单并只执行后面的分析。WHAM / Umbrella MBAR 的「配对已有窗口」可把外部 TPR 与同一窗口的 pullx 绑定成清单。计算时检查真实 TPR 中的中心、力常数、拉伸原子组、拓扑和主要系综参数。叠加偏置或重叠不足会阻断对应估计。原始输入归属和系综可比性仍需由操作者核对。用于筛选的时间以 ps 表示。

## 科研适用性

- 距离采样接收同原子顺序的 GRO/PDB、预处理展开的 TOP、NDX 与动力学 MDP。MDP 应对应准备完成的体系。拉伸输入中的参考组、移动组和用于 PBC 的锚点必须来自 NDX。窗口轨迹可由指定起始结构产生，也可按明确的距离容差从 SMD 中提取。SMD 做功和静态 PMF 的物理含义不同。
- WHAM、伞形 MBAR 和 AWH 的输出是给定坐标和条件下的相对 PMF。距离 PMF 保留所选坐标的径向测度。标准态、体积、取向、几何和约束修正需要按科学问题独立推导。WHAM 提供 GROMACS 的可选 Bootstrap 与自相关方法。伞形 MBAR 提供状态重叠与 Kish 加权有效帧数，后者未校正时间相关。
- 炼金采样接受已准备的 A/B 拓扑和显式的标量 fep-lambdas（含 0、1）。从真实 DHDL 输出读取导数和所有状态的势能差，再以 RT 转换为 kT。两态 MBAR 给出平衡 BAR 解，多态 MBAR 使用同一方程。TI 用梯形积分和统计块误差估算，误差范围不含数值积分偏差。结果对应单段炼金变换。
- T-REMD 使用 GROMACS 外部 MPI、mpirun、-multidir 和 -replex。只有实际出现交换尝试的日志才可登记交换结果。按目标温度槽输出轨迹，并记录相邻交换及往返。温度槽中的帧跳变使其不适用于普通物理动力学分析。
- MetaD CV 支持原子距离、质心距离、角与二面角。可配置多维 σ、HEIGHT、PACE、WT 的 BIASFACTOR 和非周期 CV 的可选墙势。TMD 使用同映射目标结构与独立的对齐、测量原子组，通过 RMSD 移动谐和约束驱动。生成的目标 PDB 随结果登记。TMD 描述受驱动路径。FES 重构接受无额外墙势的 1–2 维 HILLS。
- MM/PBSA 与 MM/GBSA 使用已有轨迹、TPR、TOP、NDX 和经核对的体系、受体、配体组。支持不同盐浓度、介电常数、按残基分解与可选的正则模熵。GROMACS 2026 现有兼容门禁仍生效。输出为端点估计。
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

## 尚未完成

- H-REMD、REST/REST2、REUS 与完整交换诊断，包括能量分布重叠和副本解复用。
- Path、Funnel、Binding Pose、Infrequent、Multiple Walkers、Bias Exchange、Parallel Tempering MetaD，以及针对上述变体的重加权、事件统计和自由能验证。
- String Method、NEB、TPS、WE、自动路径构建和对接或聚类结果的专用构象目录。当前可直接选择已导出的结构文件。
- ABFE/RBFE 的自动拓扑变换、热力学循环和标准态修正，多维炼金路径与自动误差控制。
- 全套高级分析，包括 NMA/QHA、VAMP、TPT、溶剂动力学、口袋与通道。原项目已有的分析入口继续独立使用。
- 跨节点队列、并行窗口、逐窗口 GUI 调度与终止事件、集群提交、拖拽式 DAG、完整 CV 编辑器及科学基准验收。

## 参考

- [GROMACS 拉伸与非平衡做功](https://manual.gromacs.org/current/reference-manual/special/pulling.html)
- [GROMACS 多模拟和副本交换](https://manual.gromacs.org/current/user-guide/mdrun-features.html)
- [GROMACS WHAM](https://manual.gromacs.org/current/onlinehelp/gmx-wham.html)
- [GROMACS AWH 输出](https://manual.gromacs.org/current/onlinehelp/gmx-awh.html)
- [PLUMED METAD](https://www.plumed.org/doc-v2.10/user-doc/html/_m_e_t_a_d.html) · [PLUMED RMSD](https://www.plumed.org/doc-v2.10/user-doc/html/_r_m_s_d.html)
- [Shirts 与 Chodera 的 MBAR 论文](https://pmc.ncbi.nlm.nih.gov/articles/PMC2671659/)
- [gmx_MMPBSA 参数说明](https://valdes-tresanco-ms.github.io/gmx_MMPBSA/1.7.1/input_file/)

[注册清单、输入输出与参数表](ADVANCED_RESEARCH_METHODS.md)
