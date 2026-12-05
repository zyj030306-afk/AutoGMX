# 高级科研工作流方法注册清单

| Method ID | GUI 名称 | 主分类及其他入口 | 执行类型 | 输入端口 | 输出类型 | 后端 | 验证 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| tica | 时滞独立成分分析 · tICA | 统计与动力学 · Statistical and Kinetic Analysis | kinetic_analysis | features=time_ordered_features | kinetic_model | SciPy | 解析/可手算数据检查 |
| vamp | 变分马尔科夫过程 · VAMP | 统计与动力学 · Statistical and Kinetic Analysis | kinetic_analysis | features=time_ordered_features | kinetic_model | SciPy | 解析/可手算数据检查 |
| msm | 马尔科夫状态模型 · MSM | 统计与动力学 · Statistical and Kinetic Analysis | kinetic_analysis | assignments=time_ordered_state_assignments | kinetic_model | SciPy | 解析/可手算数据检查 |
| tpt | 转变路径理论 · TPT | 统计与动力学 · Statistical and Kinetic Analysis；构象转变与路径 · Transition Path | kinetic_analysis | msm=kinetic_model | markov_reactive_flux | NumPy | 解析/可手算数据检查 |
| rmsd | 均方根偏差 · RMSD | 轨迹与结构 · Trajectory Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| rmsf | 均方根波动 · RMSF | 轨迹与结构 · Trajectory Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| pca | 主成分分析 · PCA | 轨迹与结构 · Trajectory Analysis；统计与动力学 · Statistical and Kinetic Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| rdf | 径向分布与配位数 · RDF | 轨迹与结构 | trajectory_analysis | TPR、轨迹、NDX | radial_distribution_and_coordination | GROMACS rdf | 已知原子间距及配位数对照 |
| msd | 原子均方位移 · MSD | 轨迹与结构；统计与动力学 | trajectory_analysis | TPR、轨迹、NDX | mean_squared_displacement_curve | GROMACS msd | 跨周期边界轨迹与解析位移对照 |
| diffusion | 自扩散系数 · Diffusion | 统计与动力学 | kinetic_analysis | msd=mean_squared_displacement_curve | self_diffusion_estimate | NumPy | 线性拟合、方向维数与单位换算 |
| nma | 孤立分子简正振动 · NMA | 轨迹与结构 | trajectory_analysis | 单帧结构、单分子 TOP | isolated_molecule_normal_modes | 双精度 GROMACS | 质量加权谱、严格最小化及 PDB 动画帧 |
| qha | 质量加权准谐分析 · QHA | 轨迹与结构 | trajectory_analysis | TPR、轨迹、NDX | trajectory_quasi_harmonic_modes | GROMACS covar / NumPy | 原生加权谱与独立协方差对照 |
| pocket_volume | 指定区域的口袋体积 · Pocket Volume | 轨迹与结构 | trajectory_analysis | 单帧结构、NDX、轨迹（可选） | seed_connected_pocket_volume | MDAnalysis / SciPy | 已知网格的体积和占据比例 |
| tunnel | 格点通道与瓶颈 · Tunnel | 轨迹与结构 | trajectory_analysis | 单帧结构、NDX | grid_tunnel_centerline | MDAnalysis / SciPy | 绕行、阻断、出口和保守瓶颈 |
| water_residence | 水分子连续驻留 · Water Residence | 统计与动力学；轨迹与结构 | kinetic_analysis | 全原子结构、轨迹、NDX | water_shell_residence_distribution | MDAnalysis / NumPy | XTC/TRR 周期映射、驻留及删失 |
| water_bridge | 显式氢键水桥 · Water Bridge | 轨迹与结构 | trajectory_analysis | 全原子结构、轨迹、NDX、供受体编号 | single_water_hydrogen_bond_bridges | MDAnalysis / NumPy | 单水与多水氧链、周期氢键几何和分阶占有率 |
| solvent_density | 受体对齐溶剂三维密度 · Solvent Density | 轨迹与结构 | trajectory_analysis | 全原子结构、轨迹、拟合组与溶剂组 | receptor_aligned_solvent_density | MDAnalysis / SciPy / OpenDX | 旋转和周期穿越对齐、积分和 DX 读取 |
| pocket_discovery | 自动候选口袋发现 · Pocket Discovery | 轨迹与结构 | trajectory_analysis | 单帧结构、NDX | automatic_geometric_pocket_catalog | MDAnalysis / SciPy | 封闭空腔的种子、体积和轮廓 |
| tunnel_tracking | 逐帧通道追踪 · Tunnel Tracking | 轨迹与结构 | trajectory_analysis | 参考结构、已对齐轨迹、NDX | grid_tunnel_track_series | MDAnalysis / SciPy | 多出口独立开闭、路线编号与瓶颈 |
| spatial_view | 口袋或通道三维图 | 结果可视化 | visualization | 口袋或通道分析结果清单 | interactive_spatial_view | VMD / Plotly | 已登记结果生成 VMD 会话及离线 HTML |
| structure_view | 单帧构象三维预览 | 结果可视化 | visualization | 单帧 GRO/PDB | interactive_spatial_view | MDAnalysis / VMD / Plotly | VMD 会话、离线点击选原子与 NDX 导出 |
| structure_compare | 构象叠合与差异比较 · Structure Comparison | 结果可视化、构象转变与路径、轨迹与结构 | visualization | 两份同映射单帧 GRO/PDB、NDX | interactive_spatial_view | NumPy / MDAnalysis / VMD | 已知刚体变换、配体位移与残基接触差异 |
| fel_conformation | 选择自由能景观构象 · FEL Representative | 构象转变与路径、自由能、轨迹与结构 | trajectory_analysis | TPR、全原子 XTC/TRR、二维 FEL NPZ、投影 CSV | molecular_structure | GROMACS trjconv / MDAnalysis / NumPy | Windows 原生 PCA、抽帧映射和路径绑定 |
| state_conformation | 选择指定状态构象 · State Representative | 构象转变与路径、统计与动力学、轨迹与结构 | trajectory_analysis | TPR、XTC/TRR、分段状态 CSV | molecular_structure | GROMACS trjconv | 原生时间和状态到全体系坐标的验证 |
| sampling_conformation | 选择已登记的采样构象 | 构象转变与路径、轨迹与结构 | trajectory_analysis | 一份已登记的交换、窗口、拉伸、TMD、AWH 或 MetaD 采样清单 | molecular_structure | GROMACS trjconv | 真实窗口帧与 REST2 未缩放槽分开取帧 |
| fes_conformation | 选择 MetaD 自由能构象 · FES Representative | 构象转变与路径、自由能、轨迹与结构 | trajectory_analysis | 已登记的 MetaD FES 和生成它的采样清单 | molecular_structure | PLUMED FES / SciPy / GROMACS trjconv | WSL 实跑一维、二维、多行者及两种交换 MetaD |
| mmpbsa | MM/PBSA | 自由能 · Free Energy | free_energy_estimation | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups；topology=molecular_topology；executable=local_executable（可选） | endpoint_free_energy_estimate | gmx_MMPBSA | GROMACS 2025.4、gmx_MMPBSA 1.7.1 与 AmberTools 26.0 的单轨迹小体系 |
| mmgbsa | MM/GBSA | 自由能 · Free Energy | free_energy_estimation | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups；topology=molecular_topology；executable=local_executable（可选） | endpoint_free_energy_estimate | gmx_MMPBSA | GROMACS 2025.4、gmx_MMPBSA 1.7.1 与 AmberTools 26.0 的单轨迹小体系 |
| metad | 标准元动力学 · MetaD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；plumed_kernel=local_executable（可选） | plumed_biased_sampling | GROMACS / PLUMED | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| wt_metad | 良调元动力学 · WT-MetaD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；plumed_kernel=local_executable（可选） | plumed_biased_sampling | GROMACS / PLUMED | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| mw_metad | 多行者良调元动力学 · Multiple Walkers | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；plumed_kernel=local_executable（可选） | plumed_biased_sampling | GROMACS / PLUMED | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| metad_fes | 从 HILLS 重构自由能景观 · MetaD FES | 自由能 · Free Energy | free_energy_estimation | sampling=plumed_biased_sampling；plumed=local_executable | metadynamics_fes | PLUMED sum_hills | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| fes_plot | 自由能景观图表 · FES Plot | 结果可视化 · Visualization and Reporting | visualization | fes=metadynamics_fes | fes_visualization | Matplotlib | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| tmd | 目标导向分子动力学 · TMD | 构象转变与路径 · Transition Path；分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；plumed_kernel=local_executable（可选）；target=target_conformation | plumed_biased_sampling | GROMACS / PLUMED | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| substrate_entry | 底物定向进入对接口袋 | 构象转变与路径 | enhanced_sampling | 完整底物起点及同映射对接目标、TOP、NDX、MDP | docking_guided_substrate_entry | GROMACS / PLUMED | 实测底物 RMSD、已达标的全原子帧 |
| product_release | 反应产物导向释放 | 构象转变与路径 | enhanced_sampling | 已达标入袋结果、另行准备的产物 GRO/TOP/NDX/MDP | nonequilibrium_pull_path | GROMACS SMD | 受体映射、独立拓扑、拉伸轨迹与末帧距离 |
| tmd_path | 目标导向轨迹取帧 · TMD Path | 构象转变与路径 · Transition Path | trajectory_analysis | sampling=plumed_biased_sampling | mapped_path_reference | GROMACS | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| path_metad | 路径良调元动力学 · Path MetaD | 构象转变与路径 · Transition Path；分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；plumed_kernel=local_executable（可选）；path=mapped_path_reference（可选）；references=molecular_structure（可选） | plumed_biased_sampling | GROMACS / PLUMED | 真实 GROMACS / PLUMED 小体系或独立绘图验证 |
| t_remd | 温度副本交换 · T-REMD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；mpi_launcher=local_executable | temperature_replica_exchange | GROMACS / external MPI | WSL 外部 MPI 小体系实跑 |
| h_remd | 哈密顿量副本交换 · H-REMD | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；mpi_launcher=local_executable | scalar_lambda_sampling | GROMACS / external MPI | WSL 外部 MPI 小体系实跑 |
| reus | 距离窗口副本交换 · REUS | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；mpi_launcher=local_executable | gromacs_reus_sampling | GROMACS / external MPI | WSL 外部 MPI 小体系实跑 |
| reus_mbar | REUS 距离自由能 · MBAR | 自由能 · Free Energy | free_energy_estimation | sampling=gromacs_reus_sampling | wham_pmf | SciPy | WSL 外部 MPI 小体系实跑 |
| smd | 导向分子动力学 · SMD | 构象转变与路径 · Transition Path；分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | nonequilibrium_pull_path | GROMACS | 本机原生小体系或独立渲染实跑 |
| umbrella | 静态距离伞形采样 · Umbrella Sampling | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；path=nonequilibrium_pull_path（可选） | equilibrium_umbrella_windows | GROMACS | 本机原生小体系或独立渲染实跑 |
| umbrella_extend | 独立延长伞形窗口 · Extend Umbrella Window | 分子动力学模拟 | enhanced_sampling | 原生 GROMACS 伞形窗口采样清单及检查点 | equilibrium_umbrella_windows | GROMACS convert-tpr / mdrun | 从单窗口检查点继续、保留历史帧和该批次的 PMF 输入 |
| awh | 加速权重直方图 · AWH 距离采样 | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | gromacs_awh_sampling | GROMACS | 本机原生小体系或独立渲染实跑 |
| awh_pmf | 提取 AWH 自由能 · AWH PMF | 自由能 · Free Energy | free_energy_estimation | sampling=gromacs_awh_sampling | wham_pmf | GROMACS | 本机原生小体系或独立渲染实跑 |
| umbrella_mbar | 一维伞形 PMF · MBAR | 自由能 · Free Energy | free_energy_estimation | windows=equilibrium_umbrella_windows | wham_pmf | SciPy / GROMACS | 解析/可手算数据检查 |
| fep_sampling | 炼金 λ 采样 · FEP | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | scalar_lambda_sampling | GROMACS | 本机原生小体系或独立渲染实跑 |
| bar | 双态 Bennett 接受率 · BAR | 自由能 · Free Energy | free_energy_estimation | matrix=alchemical_reduced_energy_matrix（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | SciPy | 解析/可手算数据检查 |
| mbar | 多态 Bennett 接受率 · MBAR | 自由能 · Free Energy | free_energy_estimation | matrix=alchemical_reduced_energy_matrix（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | SciPy | 解析/可手算数据检查 |
| ti | 热力学积分 · TI | 自由能 · Free Energy | free_energy_estimation | derivatives=alchemical_lambda_derivatives（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | NumPy | 解析/可手算数据检查 |
| rbfe_cycle | 相对结合自由能循环 · RBFE | 自由能 · Free Energy | free_energy_estimation | complex=alchemical_leg_estimate；solution=alchemical_leg_estimate | binding_free_energy_cycle | SciPy | 解析/可手算数据检查 |
| abfe_cycle | 双去耦合结合循环 · ABFE | 自由能 · Free Energy | free_energy_estimation | solvent_decouple=alchemical_leg_estimate；bound_decouple=alchemical_leg_estimate；bound_attach=alchemical_leg_estimate | binding_free_energy_cycle | SciPy | 解析/可手算数据检查 |
| rbfe_closure | 相对结合自由能闭合检验 · Cycle Closure | 自由能 · Free Energy | free_energy_estimation | edge_ab=binding_free_energy_cycle；edge_bc=binding_free_energy_cycle；edge_ca=binding_free_energy_cycle | binding_free_energy_closure | Python | 解析/可手算数据检查 |
| wham | 一维伞形 PMF · GROMACS WHAM | 自由能 · Free Energy | free_energy_estimation | windows=equilibrium_umbrella_windows | wham_pmf | GROMACS | 本机原生小体系或独立渲染实跑 |
| exchange_report | 副本交换诊断图 · Replica Exchange Report | 结果可视化 · Visualization and Reporting | visualization | temperature=temperature_replica_exchange（可选）；hamiltonian=scalar_lambda_sampling（可选）；umbrella=gromacs_reus_sampling（可选） | replica_exchange_report | Matplotlib | WSL 外部 MPI 小体系实跑 |
| exchange_demux | 副本轨迹解复用 · Replica Demultiplexing | 轨迹与结构 · Trajectory Analysis | trajectory_analysis | temperature、hamiltonian、umbrella 三选一 | replica_exchange_walker_trajectories | Python / GROMACS XTC | 三类 WSL 外部 MPI 小体系实跑及 `gmx check` |
| exchange_energy | 温度副本势能重叠 · T-REMD Energy Overlap | 统计与动力学 · Statistical and Kinetic Analysis | trajectory_analysis | temperature=temperature_replica_exchange | replica_exchange_energy_overlap | GROMACS / NumPy | WSL 外部 MPI 的 T-REMD 原生 EDR |
| infrequent_metad | 低频元动力学 · Infrequent MetaD | 分子动力学模拟 | enhanced_sampling | 拓扑、索引、MDP、起始结构、PLUMED 内核（可选） | infrequent_metadynamics_first_passages | GROMACS / PLUMED | WSL 原生加速因子和真实首次到达 |
| infrequent_statistics | 首次到达时间统计 | 统计与动力学 | kinetic_analysis | sampling=infrequent_metadynamics_first_passages | infrequent_metadynamics_statistics | SciPy | 手算事件、右删失与合成指数样本 |
| bpmd | 结合姿势元动力学 · Binding Pose MetaD | 分子动力学模拟 | enhanced_sampling | 拓扑、索引、MDP、起始结构、参考姿势与 PLUMED 内核（可选） | binding_pose_metadynamics_replicates | GROMACS / PLUMED | WSL 真实 RMSD 偏置与接触输出 |
| bpmd_score | 结合姿势稳定性 | 轨迹与结构 | trajectory_analysis | sampling=binding_pose_metadynamics_replicates | binding_pose_stability_metrics | Python | WSL 原生 COLVAR 及独立统计 |
| funnel_metad | 漏斗良调元动力学 · Funnel MetaD | 分子动力学模拟 | enhanced_sampling | 拓扑、索引、MDP、起始结构、PLUMED 内核（可选） | funnel_metadynamics_sampling | GROMACS / PLUMED | WSL 原生轴向、径向、墙势解析参考 |
| funnel_pmf | 漏斗轴向自由能 | 自由能 | free_energy_estimation | sampling=funnel_metadynamics_sampling；plumed=local_executable | metadynamics_fes | PLUMED sum_hills | WSL 真实 HILLS 生成轴向 PMF |
| funnel_binding | 漏斗标准态结合自由能 | 自由能 | free_energy_estimation | pmf=metadynamics_fes（漏斗约束系综） | funnel_standard_binding_estimate | SciPy | 横截面积积分和恒定 PMF 解析检查 |
| rest2 | 两副本溶质回火 · REST2 | 分子动力学模拟 | enhanced_sampling | TOP、GRO/PDB、NDX、MDP、mpirun | rest2_two_state_exchange | GROMACS / external MPI | WSL 原生交换、热区/交叉/环境势能及解复用 |
| hybrid_topology | 固定骨架 A/B 拓扑 | 体系准备 | trajectory_analysis | 两份已参数化的展开 TOP | alchemical_hybrid_topology | Python | GROMACS 两端态的势能对照 |
| abfe_decouple | 配体自动去耦合采样 | 分子动力学模拟；自由能 | enhanced_sampling | TOP、GRO/PDB、NDX、MDP | scalar_lambda_sampling | GROMACS couple-moltype | 有无配体对环境相互作用的势能对照 |
| neb | 弹性带势能路径 · NEB | 构象转变与路径 | trajectory_analysis | TOP、NDX、MDP、端点 GRO、中间 GRO（可选） | minimum_potential_energy_path | GROMACS rerun / NumPy | 真正逐原子力、势能及固定端点检查 |
| potential_string | 零温弦方法 | 构象转变与路径 | trajectory_analysis | TOP、NDX、MDP、端点 GRO、中间 GRO（可选） | minimum_potential_energy_path | GROMACS rerun / NumPy | 弧长重采样及原生逐原子力 |
| tps | 过渡路径采样 · TPS 固定长度正向射击 | 构象转变与路径；分子动力学模拟 | enhanced_sampling | TOP、NDX、MDP、起始 GRO、PLUMED 内核（可选） | fixed_duration_transition_path_chain | GROMACS SD / PLUMED | 原生路径分支、提案接受与拒绝 |
| weighted_ensemble | 加权系综采样 · Weighted Ensemble | 构象转变与路径；分子动力学模拟 | enhanced_sampling | TOP、NDX、MDP、起始 GRO、PLUMED 内核（可选） | transient_absorbing_weighted_ensemble | GROMACS SD / PLUMED | 原生分支、重采样与概率权重守恒 |
| we_first_passage | 加权首次到达 · WE First Passage | 统计与动力学 | kinetic_analysis | sampling=transient_absorbing_weighted_ensemble | weighted_first_passage_distribution | Python | 原生 WE 结果独立计算 |
| we_source_ensemble | 建立 WE 源构象集合 | 构象转变与路径 | trajectory_analysis | 2–8 个完整 GRO 或构象清单、可选权重 | weighted_ensemble_source_conformations | Python / NumPy | 概率与坐标签名，同原子顺序与周期盒核对 |
| weighted_ensemble_recycle | 回收式加权系综采样 · Recycling WE | 构象转变与路径；分子动力学模拟 | enhanced_sampling | TOP、NDX、MDP、单一源 GRO 或加权源构象集合、PLUMED 内核（可选） | endpoint_recycling_weighted_ensemble | GROMACS SD / PLUMED | 原生段端点、多源抽样、轮末或段内回收、原生停机与分箱 |
| we_flux | 加权系综通量和速率 · WE Flux | 统计与动力学 | kinetic_analysis | 一至八份已登记的回收式 WE 结果 | weighted_ensemble_target_flux | Python / NumPy | 独立运行流校验、轮次通量、贝叶斯 Bootstrap 与离散观测速率 |
| pmf_plot | PMF 图表 · PMF Plot | 结果可视化 · Visualization and Reporting | visualization | pmf=wham_pmf | pmf_visualization | Matplotlib | 本机原生小体系或独立渲染实跑 |

## 参数支持

### tica · 时滞独立成分分析 · tICA

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| time_semantics | 输入轨迹的时间性质 | — | "unknown" | unknown, unbiased_continuous, replica_exchange, biased_or_driven, unordered | 工作流验证或内部计算 |
| stationarity_reviewed | 已核对同一系综、平衡片段与轨迹时间顺序 | — | false | — | 工作流验证或内部计算 |
| frame_interval_ps | 帧间隔 | ps | 必填 | 1e-09 – 不限 | 工作流验证或内部计算 |
| lag_frames | 模型时滞 | frame | 必填 | 1 – 100000000 | 工作流验证或内部计算 |
| components | 保留成分数 | — | 2 | 1 – 128 | 工作流验证或内部计算 |
| rank_rtol | 协方差相对截断阈值 | — | 1e-08 | 1e-15 – 0.1 | 工作流验证或内部计算 |

### vamp · 变分马尔科夫过程 · VAMP

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| time_semantics | 输入轨迹的时间性质 | — | "unknown" | unknown, unbiased_continuous, replica_exchange, biased_or_driven, unordered | 工作流验证或内部计算 |
| stationarity_reviewed | 已核对同一系综、平衡片段与轨迹时间顺序 | — | false | — | 工作流验证或内部计算 |
| frame_interval_ps | 帧间隔 | ps | 必填 | 1e-09 – 不限 | 工作流验证或内部计算 |
| lag_frames | 模型时滞 | frame | 必填 | 1 – 100000000 | 工作流验证或内部计算 |
| components | 保留成分数 | — | 2 | 1 – 128 | 工作流验证或内部计算 |
| rank_rtol | 协方差相对截断阈值 | — | 1e-08 | 1e-15 – 0.1 | 工作流验证或内部计算 |

### msm · 马尔科夫状态模型 · MSM

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| time_semantics | 输入轨迹的时间性质 | — | "unknown" | unknown, unbiased_continuous, replica_exchange, biased_or_driven, unordered | 工作流验证或内部计算 |
| stationarity_reviewed | 已核对同一系综、平衡片段与轨迹时间顺序 | — | false | — | 工作流验证或内部计算 |
| frame_interval_ps | 帧间隔 | ps | 必填 | 1e-09 – 不限 | 工作流验证或内部计算 |
| lag_frames | 模型时滞 | frame | 必填 | 1 – 100000000 | 工作流验证或内部计算 |
| mfpt_target_state | 首次通过时间目标状态（-1 关闭） | — | -1 | -1 – 10000000 | 工作流验证或内部计算 |

### tpt · 转变路径理论 · TPT

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| source_states | 起点状态集合 | — | 必填 | — | 工作流验证或内部计算 |
| target_states | 终点状态集合 | — | 必填 | — | 工作流验证或内部计算 |
| msm_reviewed | 已核对时滞和 MSM 适用性 | — | false | — | 工作流验证或内部计算 |

### rmsd · 均方根偏差 · RMSD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| system_type | 体系类型 | — | "protein-ligand" | protein-ligand, protein, protein-protein | 工作流验证或内部计算 |
| trajectory_semantics | 来源轨迹统计性质 | — | "unknown" | unknown, unbiased, biased_or_driven | 工作流验证或内部计算 |
| reference_mode | 对齐参考 | — | "first_analyzed_frame" | first_analyzed_frame, tpr | 工作流验证或内部计算 |

### rmsf · 均方根波动 · RMSF

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| system_type | 体系类型 | — | "protein-ligand" | protein-ligand, protein, protein-protein | 工作流验证或内部计算 |
| trajectory_semantics | 来源轨迹统计性质 | — | "unknown" | unknown, unbiased, biased_or_driven | 工作流验证或内部计算 |

### pca · 主成分分析 · PCA

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| system_type | 体系类型 | — | "protein-ligand" | protein-ligand, protein, protein-protein | 工作流验证或内部计算 |
| trajectory_semantics | 来源轨迹统计性质 | — | "unknown" | unknown, unbiased, biased_or_driven | 工作流验证或内部计算 |
| max_frames | 协方差分析最多抽取帧数 | — | 5000 | 10 – 1000000 | 工作流验证或内部计算 |
| mass_weighted | 质量加权协方差 | — | false | — | covar -mwa |

### mmpbsa · MM/PBSA

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| system_group | 全体系组 | — | "System" | — | 工作流验证或内部计算 |
| receptor_group | 受体组 | — | "Receptor" | — | 工作流验证或内部计算 |
| ligand_group | 配体组 | — | "Ligand" | — | 工作流验证或内部计算 |
| stride_ps | 分析抽帧间隔 | ps | 100.0 | 1e-06 – 不限 | trjconv -dt |
| salt_molar | 离子强度 | mol/L | 0.15 | 0 – 20 | saltcon / istrng |
| internal_dielectric | 内部介电常数 | — | 1.0 | 1 – 不限 | intdiel / indi |
| external_dielectric | 外部介电常数 | — | 78.5 | 1 – 不限 | extdiel / exdi |
| residue_decomposition | 按残基分解 | — | false | — | idecomp |
| normal_mode_entropy | 正则模熵修正 | — | false | — | nmode |
| equilibrium_ensemble_reviewed | 已核对平衡系综与周期边界 | — | false | — | 工作流验证或内部计算 |

### mmgbsa · MM/GBSA

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| system_group | 全体系组 | — | "System" | — | 工作流验证或内部计算 |
| receptor_group | 受体组 | — | "Receptor" | — | 工作流验证或内部计算 |
| ligand_group | 配体组 | — | "Ligand" | — | 工作流验证或内部计算 |
| stride_ps | 分析抽帧间隔 | ps | 100.0 | 1e-06 – 不限 | trjconv -dt |
| salt_molar | 离子强度 | mol/L | 0.15 | 0 – 20 | saltcon / istrng |
| internal_dielectric | 内部介电常数 | — | 1.0 | 1 – 不限 | intdiel / indi |
| external_dielectric | 外部介电常数 | — | 78.5 | 1 – 不限 | extdiel / exdi |
| residue_decomposition | 按残基分解 | — | false | — | idecomp |
| normal_mode_entropy | 正则模熵修正 | — | false | — | nmode |
| equilibrium_ensemble_reviewed | 已核对平衡系综与周期边界 | — | false | — | 工作流验证或内部计算 |
| gb_model | GB 模型编号 | — | "5" | 1, 2, 5, 7, 8 | igb |

### metad · 标准元动力学 · MetaD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| cvs | CV 定义（含 Gaussian σ 与可选墙势） | — | 必填 | — | DISTANCE, COM, ANGLE, TORSION |
| height_kj_mol | Gaussian 高度 | kJ/mol | 必填 | 1e-09 – 不限 | METAD HEIGHT |
| pace | Gaussian 沉积间隔 | step | 必填 | 1 – 2147483647 | METAD PACE |
| colvar_stride | COLVAR 输出间隔 | step | 10 | 1 – 2147483647 | PRINT STRIDE |

### wt_metad · 良调元动力学 · WT-MetaD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| cvs | CV 定义（含 Gaussian σ 与可选墙势） | — | 必填 | — | DISTANCE, COM, ANGLE, TORSION |
| height_kj_mol | Gaussian 高度 | kJ/mol | 必填 | 1e-09 – 不限 | METAD HEIGHT |
| pace | Gaussian 沉积间隔 | step | 必填 | 1 – 2147483647 | METAD PACE |
| colvar_stride | COLVAR 输出间隔 | step | 10 | 1 – 2147483647 | PRINT STRIDE |
| temperature_K | 恒温温度 | K | 必填 | 1 – 5000 | METAD TEMP |
| bias_factor | 偏置因子 | — | 必填 | 1.00001 – 不限 | METAD BIASFACTOR |

### mw_metad · 多行者良调元动力学 · Multiple Walkers

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| cvs | CV 定义（含 Gaussian σ 与可选墙势） | — | 必填 | — | DISTANCE, COM, ANGLE, TORSION |
| height_kj_mol | Gaussian 高度 | kJ/mol | 必填 | 1e-09 – 不限 | METAD HEIGHT |
| pace | Gaussian 沉积间隔 | step | 必填 | 1 – 2147483647 | METAD PACE |
| colvar_stride | COLVAR 输出间隔 | step | 10 | 1 – 2147483647 | PRINT STRIDE |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| bias_factor | 偏置因子 | — | 必填 | 1.00001 – 不限 | METAD BIASFACTOR |
| walkers | 并行行者数 | — | 2 | 2 – 8 | WALKERS_N |
| walker_read_stride | 读取共享偏置的步数间隔 | step | 500 | 1 – 2147483647 | WALKERS_RSTRIDE |

### metad_fes · 从 HILLS 重构自由能景观 · MetaD FES

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| bins | 每个方向的网格分箱数 | — | 100 | 2 – 500 | 工作流验证或内部计算 |

### fes_plot · 自由能景观图表 · FES Plot

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| title | 图题 | — | "Relative free-energy landscape" | — | 工作流验证或内部计算 |
| colormap | 二维网格色图 | — | "viridis" | viridis, cividis, magma | 工作流验证或内部计算 |
| dpi | PNG 分辨率 | dpi | 180 | 72 – 600 | 工作流验证或内部计算 |

### tmd · 目标导向分子动力学 · TMD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| colvar_stride | COLVAR 输出间隔 | step | 10 | 1 – 2147483647 | PRINT STRIDE |
| align_group | RMSD 对齐 NDX 组 | — | 必填 | — | RMSD REFERENCE occupancy |
| measure_group | RMSD 测量 NDX 组 | — | 必填 | — | RMSD REFERENCE B-factor |
| initial_rmsd_nm | 起始 RMSD 偏置中心 | nm | 必填 | 1e-09 – 不限 | AT0 |
| target_rmsd_nm | 终点 RMSD 偏置中心 | nm | 0.0 | 0 – 不限 | AT1 |
| target_tolerance_nm | 结果判定的 RMSD 容差 | nm | 0.05 | 0 – 不限 | 工作流验证或内部计算 |
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| target_mapping_reviewed | 已核对原子映射和 PBC 拼合 | — | false | — | 工作流验证或内部计算 |

### tmd_path · 目标导向轨迹取帧 · TMD Path

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| milestones | 路径里程碑数 | — | 8 | 2 – 64 | 工作流验证或内部计算 |
| frames_reviewed | 已核对轨迹时间范围和原子映射 | — | false | — | 工作流验证或内部计算 |

### path_metad · 路径良调元动力学 · Path MetaD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| colvar_stride | COLVAR 输出间隔 | step | 10 | 1 – 2147483647 | PRINT STRIDE |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| height_kj_mol | Gaussian 高度 | kJ/mol | 必填 | 1e-09 – 不限 | METAD HEIGHT |
| pace | Gaussian 沉积间隔 | step | 必填 | 1 – 2147483647 | METAD PACE |
| bias_factor | 偏置因子 | — | 必填 | 1.00001 – 不限 | METAD BIASFACTOR |
| frames_reviewed | 参考帧的原子映射和周期镜像已核对 | — | false | — | 工作流验证或内部计算 |
| smoothing_nm_minus2 | 平方 RMSD 路径平滑参数 | nm⁻² | 必填 | 1e-09 – 不限 | PATHMSD LAMBDA |
| sigma_s | 路径进度 Gaussian 宽度 | — | 必填 | 1e-09 – 不限 | METAD SIGMA |
| bias_path_deviation | 同时偏置路径偏离量 | — | false | — | 工作流验证或内部计算 |
| sigma_z_nm2 | 路径偏离 Gaussian 宽度 | nm² | 0.02 | 1e-09 – 不限 | METAD SIGMA |

### t_remd · 温度副本交换 · T-REMD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| mpi_ranks | MPI rank 总数 | — | 4 | 2 – 32768 | mpirun -np |
| exchange_steps | 交换尝试间隔 | step | 1000 | 1 – 2147483647 | mdrun -replex |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| ladder | 温度阶梯 | — | "geometric" | geometric, linear, manual | 工作流验证或内部计算 |
| replicas | 线性或几何阶梯副本数 | — | 4 | 2 – 128 | 工作流验证或内部计算 |
| low_K | 最低温度 | K | 300.0 | 1 – 5000 | 工作流验证或内部计算 |
| high_K | 最高温度 | K | 360.0 | 1 – 5000 | 工作流验证或内部计算 |
| target_K | 目标分析温度 | K | 300.0 | 1 – 5000 | 工作流验证或内部计算 |
| temperatures_K | 手动温度序列 | K | [] | — | 工作流验证或内部计算 |

### h_remd · 哈密顿量副本交换 · H-REMD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| allow_zero_transform | 明确允许完全相同的端点 | — | false | — | 工作流验证或内部计算 |
| lambda_schedule | λ 状态表（留空使用 MDP） | — | [] | — | fep-, coul-, vdw-, bonded-, restraint-lambdas |
| sc_alpha | 软核 α（-1 使用 MDP） | — | -1.0 | -1 – 100 | sc-alpha |
| sc_sigma_nm | 软核 σ（0 使用 MDP） | nm | 0.0 | 0 – 100 | sc-sigma |
| sc_power | 软核 λ 幂指数 | — | "mdp" | mdp, 1, 2 | sc-power |
| mpi_ranks | MPI rank 总数 | — | 4 | 2 – 32768 | mpirun -np |
| exchange_steps | 交换尝试间隔 | step | 1000 | 1 – 2147483647 | mdrun -replex |
| target_state | 目标分析 λ 槽（起始编号 0） | — | 0 | 0 – 63 | 工作流验证或内部计算 |

### reus · 距离窗口副本交换 · REUS

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| reference_group | 参考原子组 | — | 必填 | — | pull-group1-name |
| mobile_group | 移动原子组 | — | 必填 | — | pull-group2-name |
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| reference_pbcatom | 参考组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group1-pbcatom |
| mobile_pbcatom | 移动组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group2-pbcatom |
| mpi_ranks | MPI rank 总数 | — | 4 | 2 – 32768 | mpirun -np |
| exchange_steps | 交换尝试间隔 | step | 1000 | 1 – 2147483647 | mdrun -replex |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| centers_nm | 距离窗口中心列表 | nm | 必填 | — | 工作流验证或内部计算 |

### reus_mbar · REUS 距离自由能 · MBAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| bins | 直方图分箱 | — | 30 | 2 – 10000 | 工作流验证或内部计算 |

### smd · 导向分子动力学 · SMD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| reference_group | 参考原子组 | — | 必填 | — | pull-group1-name |
| mobile_group | 移动原子组 | — | 必填 | — | pull-group2-name |
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| reference_pbcatom | 参考组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group1-pbcatom |
| mobile_pbcatom | 移动组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group2-pbcatom |
| offset_nm | 相对于起始距离的偏移 | nm | 0.0 | — | pull-coord1-init |
| rate_nm_ps | 拉伸速率 | nm/ps | 必填 | — | pull-coord1-rate |

### umbrella · 静态距离伞形采样 · Umbrella Sampling

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| reference_group | 参考原子组 | — | 必填 | — | pull-group1-name |
| mobile_group | 移动原子组 | — | 必填 | — | pull-group2-name |
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| reference_pbcatom | 参考组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group1-pbcatom |
| mobile_pbcatom | 移动组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group2-pbcatom |
| windows | 窗口列表（显式结构或从 SMD 提取） | — | 必填 | — | pull-coord1-init, pull-coord1-k, grompp -c |
| seed | 窗口独立随机种子的根种子 | — | 1729 | 1 – 2147483647 | gen-seed, ld-seed |
| equilibration_steps | 每窗口平衡步数 | step | 0 | 0 – 2147483647 | nsteps |
| selection_tolerance_nm | 路径取帧距离容差 | nm | 0.05 | 1e-09 – 不限 | trjconv -dump |

### awh · 加速权重直方图 · AWH 距离采样

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| reference_group | 参考原子组 | — | 必填 | — | pull-group1-name |
| mobile_group | 移动原子组 | — | 必填 | — | pull-group2-name |
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| reference_pbcatom | 参考组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group1-pbcatom |
| mobile_pbcatom | 移动组 PBC 锚点，0 为自动 | — | 0 | 0 – 不限 | pull-group2-pbcatom |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| range_min_nm | 采样距离下界 | nm | 必填 | 0 – 不限 | awh1-dim1-start |
| range_max_nm | 采样距离上界 | nm | 必填 | 1e-09 – 不限 | awh1-dim1-end |
| diffusion_nm2_ps | 初始扩散估计 | nm²/ps | 必填 | 1e-12 – 不限 | awh1-dim1-diffusion |
| initial_error_kj_mol | 初始 PMF 误差估计 | kJ/mol | 10.0 | 1e-09 – 不限 | awh1-error-init |
| sample_stride | AWH 采样间隔 | step | 10 | 1 – 不限 | awh-nstsample |
| samples_per_update | 每次偏置更新的采样数 | — | 10 | 1 – 不限 | awh-nsamples-update |
| bias_output_stride | 偏置输出间隔 | step | 1000 | 1 – 不限 | awh-nstout |

### awh_pmf · 提取 AWH 自由能 · AWH PMF

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| skip | 每次曲线提取之间跳过的记录数 | — | 0 | 0 – 不限 | awh -skip |

### umbrella_mbar · 一维伞形 PMF · MBAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| bins | 直方图分箱 | — | 30 | 2 – 10000 | 工作流验证或内部计算 |

### fep_sampling · 炼金 λ 采样 · FEP

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| allow_zero_transform | 明确允许完全相同的端点 | — | false | — | 工作流验证或内部计算 |
| lambda_schedule | λ 状态表（留空使用 MDP） | — | [] | — | fep-, coul-, vdw-, bonded-, restraint-lambdas |
| sc_alpha | 软核 α（-1 使用 MDP） | — | -1.0 | -1 – 100 | sc-alpha |
| sc_sigma_nm | 软核 σ（0 使用 MDP） | nm | 0.0 | 0 – 100 | sc-sigma |
| sc_power | 软核 λ 幂指数 | — | "mdp" | mdp, 1, 2 | sc-power |

### bar · 双态 Bennett 接受率 · BAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| leg_role | 结合循环分支方向 | — | "unassigned" | unassigned, rbfe_complex_a_to_b, rbfe_solution_a_to_b, abfe_solution_decouple, abfe_complex_decouple_restrained, abfe_complex_attach_restraints | 工作流验证或内部计算 |
| ligand_a | 初始配体 ID（结合循环用） | — | "unspecified" | — | 工作流验证或内部计算 |
| ligand_b | 终态配体 ID（RBFE 用） | — | "unspecified" | — | 工作流验证或内部计算 |
| receptor_id | 受体 ID（复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| restraint_id | 约束定义 ID（ABFE 复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |

### mbar · 多态 Bennett 接受率 · MBAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| leg_role | 结合循环分支方向 | — | "unassigned" | unassigned, rbfe_complex_a_to_b, rbfe_solution_a_to_b, abfe_solution_decouple, abfe_complex_decouple_restrained, abfe_complex_attach_restraints | 工作流验证或内部计算 |
| ligand_a | 初始配体 ID（结合循环用） | — | "unspecified" | — | 工作流验证或内部计算 |
| ligand_b | 终态配体 ID（RBFE 用） | — | "unspecified" | — | 工作流验证或内部计算 |
| receptor_id | 受体 ID（复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| restraint_id | 约束定义 ID（ABFE 复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |
| states | 炼金状态数 | — | 必填 | 2 – 250 | 工作流验证或内部计算 |

### ti · 热力学积分 · TI

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| leg_role | 结合循环分支方向 | — | "unassigned" | unassigned, rbfe_complex_a_to_b, rbfe_solution_a_to_b, abfe_solution_decouple, abfe_complex_decouple_restrained, abfe_complex_attach_restraints | 工作流验证或内部计算 |
| ligand_a | 初始配体 ID（结合循环用） | — | "unspecified" | — | 工作流验证或内部计算 |
| ligand_b | 终态配体 ID（RBFE 用） | — | "unspecified" | — | 工作流验证或内部计算 |
| receptor_id | 受体 ID（复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| restraint_id | 约束定义 ID（ABFE 复合物分支用） | — | "unspecified" | — | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| blocks | 每状态统计块数 | — | 5 | 2 – 1000 | 工作流验证或内部计算 |
| temperature_K | 外部 TI 数据的采样温度（0 为未声明） | K | 0.0 | 0 – 5000 | 工作流验证或内部计算 |

### rbfe_cycle · 相对结合自由能循环 · RBFE

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| cycle_reviewed | 已核对各分支的端点、方向与参考态 | — | false | — | 工作流验证或内部计算 |
| net_charge_change_e | 变换净电荷差 | e | 0.0 | — | 工作流验证或内部计算 |
| additional_correction_kj_mol | 加入最终结合自由能的有符号修正 | kJ/mol | 0.0 | — | 工作流验证或内部计算 |
| correction_reference | 额外修正方法及出处 | — | "none" | — | 工作流验证或内部计算 |
| independent_leg_errors_reviewed | 已核对分支误差可独立合成 | — | false | — | 工作流验证或内部计算 |
| correction_uncertainty_reviewed | 已核对修正项误差 | — | false | — | 工作流验证或内部计算 |
| correction_se_kj_mol | 额外修正标准误 | kJ/mol | 0.0 | 0 – 不限 | 工作流验证或内部计算 |

### abfe_cycle · 双去耦合结合循环 · ABFE

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| cycle_reviewed | 已核对各分支的端点、方向与参考态 | — | false | — | 工作流验证或内部计算 |
| net_charge_change_e | 变换净电荷差 | e | 0.0 | — | 工作流验证或内部计算 |
| additional_correction_kj_mol | 加入最终结合自由能的有符号修正 | kJ/mol | 0.0 | — | 工作流验证或内部计算 |
| correction_reference | 额外修正方法及出处 | — | "none" | — | 工作流验证或内部计算 |
| independent_leg_errors_reviewed | 已核对分支误差可独立合成 | — | false | — | 工作流验证或内部计算 |
| correction_uncertainty_reviewed | 已核对修正项误差 | — | false | — | 工作流验证或内部计算 |
| correction_se_kj_mol | 额外修正标准误 | kJ/mol | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| concentration_M | 标准态浓度 | mol/L | 1.0 | 1e-12 – 100 | 工作流验证或内部计算 |
| distance_nm | Boresch 距离中心 | nm | 必填 | 1e-06 – 100 | 工作流验证或内部计算 |
| angle_1_deg | Boresch 夹角 1 中心 | deg | 必填 | 0.001 – 179.999 | 工作流验证或内部计算 |
| angle_2_deg | Boresch 夹角 2 中心 | deg | 必填 | 0.001 – 179.999 | 工作流验证或内部计算 |
| k_distance | 距离力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |
| k_angle_1 | 夹角 1 力常数 | kJ mol⁻¹ rad⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |
| k_angle_2 | 夹角 2 力常数 | kJ mol⁻¹ rad⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |
| k_torsion_1 | 扭角 1 力常数 | kJ mol⁻¹ rad⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |
| k_torsion_2 | 扭角 2 力常数 | kJ mol⁻¹ rad⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |
| k_torsion_3 | 扭角 3 力常数 | kJ mol⁻¹ rad⁻² | 必填 | 1e-08 – 1000000000.0 | 工作流验证或内部计算 |

### rbfe_closure · 相对结合自由能闭合检验 · Cycle Closure

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| ligand_a | 闭合回路配体 A 的 ID | — | 必填 | — | 工作流验证或内部计算 |
| ligand_b | 闭合回路配体 B 的 ID | — | 必填 | — | 工作流验证或内部计算 |
| ligand_c | 闭合回路配体 C 的 ID | — | 必填 | — | 工作流验证或内部计算 |

### wham · 一维伞形 PMF · GROMACS WHAM

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| temperature_K | 所有窗口的共同参考温度 | K | 必填 | 1e-06 – 不限 | -temp |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | -b |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | -e |
| bins | 直方图分箱 | — | 100 | 2 – 10000 | -bins |
| bootstrap | 直方图 Bootstrap 重复数 | — | 0 | 0 – 10000 | -nBootstrap |
| seed | Bootstrap 随机种子 | — | 1729 | 1 – 2147483647 | -bs-seed |
| autocorrelation | 估计窗口自相关并加权 | — | false | — | -ac |
| min_overlap | 相邻窗口归一化重叠下限 | — | 0.01 | 1e-09 – 1.0 | 工作流验证或内部计算 |

### exchange_report · 副本交换诊断图 · Replica Exchange Report

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| title | 图题 | — | "Replica exchange diagnostics" | — | 工作流验证或内部计算 |
| max_walkers | 最多绘制的副本数 | — | 8 | 1 – 64 | 工作流验证或内部计算 |
| dpi | PNG 分辨率 | dpi | 180 | 72 – 600 | 工作流验证或内部计算 |

### exchange_energy · 温度副本势能重叠 · T-REMD Energy Overlap

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0 | 非负 | 势能序列时间筛选 |
| end_ps | 分析终点 | ps | 末帧 | 大于起点 | 势能序列时间筛选 |
| bins | 共同能量区间的分箱数 | — | 30 | 2–1000 | 概率质量直方图 |

### pmf_plot · PMF 图表 · PMF Plot

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| title | 图题 | — | "Potential of mean force" | — | 工作流验证或内部计算 |
| color | 曲线颜色 | — | "#175a77" | — | 工作流验证或内部计算 |
| dpi | PNG 分辨率 | dpi | 200 | 72 – 600 | 工作流验证或内部计算 |
