# 高级科研工作流方法注册清单

| Method ID | GUI 名称 | 主分类及其他入口 | 执行类型 | 输入端口 | 输出类型 | 后端 | 验证 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| tica | 时滞独立成分分析 · tICA | 统计与动力学 · Statistical and Kinetic Analysis | kinetic_analysis | features=time_ordered_features | kinetic_model | SciPy | 解析/可手算数据检查 |
| msm | 马尔科夫状态模型 · MSM | 统计与动力学 · Statistical and Kinetic Analysis | kinetic_analysis | assignments=time_ordered_state_assignments | kinetic_model | SciPy | 解析/可手算数据检查 |
| rmsd | 均方根偏差 · RMSD | 轨迹与结构 · Trajectory Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| rmsf | 均方根波动 · RMSF | 轨迹与结构 · Trajectory Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| pca | 主成分分析 · PCA | 轨迹与结构 · Trajectory Analysis；统计与动力学 · Statistical and Kinetic Analysis | trajectory_analysis | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups（可选）；coordinates=molecular_structure（可选） | descriptive_trajectory_metric | AutoGMX / GROMACS | 复用轨迹后端，已有轨迹实跑 |
| mmpbsa | MM/PBSA | 自由能 · Free Energy | free_energy_estimation | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups；topology=molecular_topology；executable=local_executable（可选） | endpoint_free_energy_estimate | gmx_MMPBSA | 参数映射与工具检查，真实端点计算待验 |
| mmgbsa | MM/GBSA | 自由能 · Free Energy | free_energy_estimation | tpr=gromacs_run_input；trajectory=md_trajectory；index=index_groups；topology=molecular_topology；executable=local_executable（可选） | endpoint_free_energy_estimate | gmx_MMPBSA | 参数映射与工具检查，真实端点计算待验 |
| metad | 标准元动力学 · MetaD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | plumed_biased_sampling | GROMACS / PLUMED | 本机能力门禁实测，PLUMED 执行待验 |
| wt_metad | 良调元动力学 · WT-MetaD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | plumed_biased_sampling | GROMACS / PLUMED | 本机能力门禁实测，PLUMED 执行待验 |
| metad_fes | 从 HILLS 重构自由能景观 · MetaD FES | 自由能 · Free Energy | free_energy_estimation | sampling=plumed_biased_sampling；plumed=local_executable | metadynamics_fes | PLUMED sum_hills | 本机能力门禁实测，PLUMED 执行待验 |
| tmd | 目标导向分子动力学 · TMD | 构象转变与路径 · Transition Path；分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；target=target_conformation | plumed_biased_sampling | GROMACS / PLUMED | 本机能力门禁实测，PLUMED 执行待验 |
| t_remd | 温度副本交换 · T-REMD | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure；mpi_launcher=local_executable | temperature_replica_exchange | GROMACS / external MPI | 本机 thread-MPI 拒绝实测，外部 MPI 实跑待验 |
| smd | 导向分子动力学 · SMD | 构象转变与路径 · Transition Path；分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | nonequilibrium_pull_path | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| umbrella | 静态距离伞形采样 · Umbrella Sampling | 分子动力学模拟 · MD Simulation | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；path=nonequilibrium_pull_path（可选） | equilibrium_umbrella_windows | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| awh | 加速权重直方图 · AWH 距离采样 | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | gromacs_awh_sampling | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| awh_pmf | 提取 AWH 自由能 · AWH PMF | 自由能 · Free Energy | free_energy_estimation | sampling=gromacs_awh_sampling | wham_pmf | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| umbrella_mbar | 一维伞形 PMF · MBAR | 自由能 · Free Energy | free_energy_estimation | windows=equilibrium_umbrella_windows | wham_pmf | SciPy / GROMACS | 解析/可手算数据检查 |
| fep_sampling | 标量炼金 λ 采样 · FEP | 分子动力学模拟 · MD Simulation；自由能 · Free Energy | enhanced_sampling | topology=molecular_topology；index=index_groups；mdp=gromacs_parameter_file；structure=molecular_structure | scalar_lambda_sampling | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| bar | 双态 Bennett 接受率 · BAR | 自由能 · Free Energy | free_energy_estimation | matrix=alchemical_reduced_energy_matrix（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | SciPy | 解析/可手算数据检查 |
| mbar | 多态 Bennett 接受率 · MBAR | 自由能 · Free Energy | free_energy_estimation | matrix=alchemical_reduced_energy_matrix（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | SciPy | 解析/可手算数据检查 |
| ti | 标量路径热力学积分 · TI | 自由能 · Free Energy | free_energy_estimation | derivatives=alchemical_lambda_derivatives（可选）；sampling=scalar_lambda_sampling（可选） | alchemical_leg_estimate | NumPy | 解析/可手算数据检查 |
| wham | 一维伞形 PMF · GROMACS WHAM | 自由能 · Free Energy | free_energy_estimation | windows=equilibrium_umbrella_windows | wham_pmf | GROMACS | 本机 GROMACS 小体系或独立渲染实跑 |
| pmf_plot | PMF 图表 · PMF Plot | 结果可视化 · Visualization and Reporting | visualization | pmf=wham_pmf | pmf_visualization | Matplotlib | 本机 GROMACS 小体系或独立渲染实跑 |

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

### msm · 马尔科夫状态模型 · MSM

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| time_semantics | 输入轨迹的时间性质 | — | "unknown" | unknown, unbiased_continuous, replica_exchange, biased_or_driven, unordered | 工作流验证或内部计算 |
| stationarity_reviewed | 已核对同一系综、平衡片段与轨迹时间顺序 | — | false | — | 工作流验证或内部计算 |
| frame_interval_ps | 帧间隔 | ps | 必填 | 1e-09 – 不限 | 工作流验证或内部计算 |
| lag_frames | 模型时滞 | frame | 必填 | 1 – 100000000 | 工作流验证或内部计算 |
| mfpt_target_state | 首次通过时间目标状态（-1 关闭） | — | -1 | -1 – 10000000 | 工作流验证或内部计算 |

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

### metad_fes · 从 HILLS 重构自由能景观 · MetaD FES

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| bins | 每个方向的网格分箱数 | — | 100 | 2 – 500 | 工作流验证或内部计算 |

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
| force_constant | 谐和力常数 | kJ mol⁻¹ nm⁻² | 必填 | 1e-09 – 不限 | pull-coord1-k |
| target_mapping_reviewed | 已核对原子映射和 PBC 拼合 | — | false | — | 工作流验证或内部计算 |

### t_remd · 温度副本交换 · T-REMD

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| steps | 采样步数 | step | 必填 | 1 – 2147483647 | nsteps |
| stride | 输出间隔 | step | 10 | 1 – 2147483647 | nstxout-compressed |
| threads | OpenMP 线程 | — | 1 | 1 – 128 | mdrun -ntomp |
| checkpoint_minutes | 保存检查点间隔 | min | 5.0 | 0.01 – 不限 | mdrun -cpt |
| gpu | GPU 非键合计算 | — | false | — | mdrun -nb |
| seed | 随机种子 | — | 1729 | 1 – 2147483647 | gen-seed, mdrun -reseed |
| ladder | 温度阶梯 | — | "geometric" | geometric, linear, manual | 工作流验证或内部计算 |
| replicas | 线性或几何阶梯副本数 | — | 4 | 2 – 128 | 工作流验证或内部计算 |
| low_K | 最低温度 | K | 300.0 | 1 – 5000 | 工作流验证或内部计算 |
| high_K | 最高温度 | K | 360.0 | 1 – 5000 | 工作流验证或内部计算 |
| target_K | 目标分析温度 | K | 300.0 | 1 – 5000 | 工作流验证或内部计算 |
| temperatures_K | 手动温度序列 | K | [] | — | 工作流验证或内部计算 |
| mpi_ranks | MPI rank 总数 | — | 4 | 2 – 32768 | mpirun -np |
| exchange_steps | 交换尝试间隔 | step | 1000 | 1 – 2147483647 | mdrun -replex |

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

### fep_sampling · 标量炼金 λ 采样 · FEP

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

### bar · 双态 Bennett 接受率 · BAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |

### mbar · 多态 Bennett 接受率 · MBAR

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| temperature_K | 采样温度 | K | 必填 | 1 – 5000 | 工作流验证或内部计算 |
| min_overlap | 最小双向状态重叠 | — | 0.01 | 1e-09 – 0.5 | 工作流验证或内部计算 |
| states | 炼金状态数 | — | 必填 | 2 – 250 | 工作流验证或内部计算 |

### ti · 标量路径热力学积分 · TI

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| begin_ps | 分析起点 | ps | 0.0 | 0 – 不限 | 工作流验证或内部计算 |
| end_ps | 分析终点 | ps | 1e+20 | 0 – 不限 | 工作流验证或内部计算 |
| stride_frames | 抽帧间隔 | frame | 1 | 1 – 100000000 | 工作流验证或内部计算 |
| ensemble_reviewed | 已核对每个 λ 的平衡样本与输入单位 | — | false | — | 工作流验证或内部计算 |
| blocks | 每状态统计块数 | — | 5 | 2 – 1000 | 工作流验证或内部计算 |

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

### pmf_plot · PMF 图表 · PMF Plot

| 参数 | 用途 | 单位 | 默认值 | 范围或选项 | 后端字段 |
| --- | --- | --- | --- | --- | --- |
| title | 图题 | — | "Potential of mean force" | — | 工作流验证或内部计算 |
| color | 曲线颜色 | — | "#175a77" | — | 工作流验证或内部计算 |
| dpi | PNG 分辨率 | dpi | 200 | 72 – 600 | 工作流验证或内部计算 |
