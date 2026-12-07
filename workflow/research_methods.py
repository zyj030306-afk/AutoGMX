"""Method contracts for explicitly selected research jobs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite
from types import MappingProxyType
from typing import Mapping

from .errors import ValidationError


class Category(str, Enum):
    PREPARATION = "体系准备 · System Preparation"
    SIMULATION = "分子动力学模拟 · MD Simulation"
    PATH = "构象转变与路径 · Transition Path"
    FREE_ENERGY = "自由能 · Free Energy"
    TRAJECTORY = "轨迹与结构 · Trajectory Analysis"
    STATISTICS = "统计与动力学 · Statistical and Kinetic Analysis"
    REPORT = "结果可视化 · Visualization and Reporting"


class Execution(str, Enum):
    SAMPLING = "enhanced_sampling"
    ESTIMATION = "free_energy_estimation"
    TRAJECTORY = "trajectory_analysis"
    KINETICS = "kinetic_analysis"
    VISUALIZATION = "visualization"


class DataType(str, Enum):
    STRUCTURE = "molecular_structure"
    TOPOLOGY = "molecular_topology"
    INDEX = "index_groups"
    MDP = "gromacs_parameter_file"
    SMD = "nonequilibrium_pull_path"
    WINDOWS = "equilibrium_umbrella_windows"
    PMF = "wham_pmf"
    REPORT = "pmf_visualization"
    RUN_INPUT = "gromacs_run_input"
    TRAJECTORY = "md_trajectory"
    DESCRIPTIVE = "descriptive_trajectory_metric"
    RDF = "radial_distribution_and_coordination"
    MSD = "mean_squared_displacement_curve"
    DIFFUSION = "self_diffusion_estimate"
    NORMAL_MODES = "isolated_molecule_normal_modes"
    QHA = "trajectory_quasi_harmonic_modes"
    POCKET_VOLUME = "seed_connected_pocket_volume"
    TUNNEL = "grid_tunnel_centerline"
    POCKET_CATALOG = "automatic_geometric_pocket_catalog"
    TUNNEL_SERIES = "grid_tunnel_track_series"
    WATER_RESIDENCE = "water_shell_residence_distribution"
    WATER_BRIDGES = "single_water_hydrogen_bond_bridges"
    SOLVENT_DENSITY = "receptor_aligned_solvent_density"
    SPATIAL_VIEW = "interactive_spatial_view"
    ENDPOINT = "endpoint_free_energy_estimate"
    BORESCH_TOPOLOGY = "boresch_restraint_topologies"
    EXECUTABLE = "local_executable"
    REPLICA_EXCHANGE = "temperature_replica_exchange"
    REST2_RUN = "rest2_two_state_exchange"
    REUS_RUN = "gromacs_reus_sampling"
    EXCHANGE_REPORT = "replica_exchange_report"
    WALKER_TRAJECTORIES = "replica_exchange_walker_trajectories"
    EXCHANGE_ENERGY = "replica_exchange_energy_overlap"
    HAMILTONIAN_OVERLAP = "neighbor_hamiltonian_reduced_energy_overlap"
    BIASED = "plumed_biased_sampling"
    METAD_EXCHANGE_RUN = "plumed_metadynamics_replica_exchange"
    INFREQUENT_RUN = "infrequent_metadynamics_first_passages"
    INFREQUENT_STATS = "infrequent_metadynamics_statistics"
    BPMD_RUN = "binding_pose_metadynamics_replicates"
    BPMD_SCORE = "binding_pose_stability_metrics"
    FUNNEL_RUN = "funnel_metadynamics_sampling"
    FUNNEL_BINDING = "funnel_standard_binding_estimate"
    TARGET = "target_conformation"
    SUBSTRATE_ENTRY = "docking_guided_substrate_entry"
    REACTION_PRODUCT = "imported_reaction_product_state"
    REACTION_MAPPING = "reaction_product_atom_mapping"
    REACTION_LOG = "external_reaction_calculation_log"
    REACTION_QMMM_INPUT = "reviewed_qmmm_reaction_inputs"
    REACTION_QMMM = "gromacs_cp2k_driven_reaction"
    PATH_REFERENCE = "mapped_path_reference"
    PATH_WINDOWS = "equilibrium_path_umbrella_windows"
    ADAPTIVE_PATH_RUN = "adaptive_metadynamics_path_sampling"
    POTENTIAL_PATH = "minimum_potential_energy_path"
    SWARM_STRING = "finite_temperature_cv_string"
    TPS_RUN = "fixed_duration_transition_path_chain"
    WE_RUN = "transient_absorbing_weighted_ensemble"
    WE_ARRIVALS = "weighted_first_passage_distribution"
    WE_SOURCE_ENSEMBLE = "weighted_ensemble_source_conformations"
    WE_RECYCLE_RUN = "endpoint_recycling_weighted_ensemble"
    WE_FLUX = "weighted_ensemble_target_flux"
    FES = "metadynamics_fes"
    FES_FIGURE = "fes_visualization"
    AWH_RUN = "gromacs_awh_sampling"
    REDUCED_ENERGIES = "alchemical_reduced_energy_matrix"
    LAMBDA_DERIVATIVES = "alchemical_lambda_derivatives"
    ALCHEMICAL_ESTIMATE = "alchemical_leg_estimate"
    BINDING_ESTIMATE = "binding_free_energy_cycle"
    CYCLE_CLOSURE = "binding_free_energy_closure"
    LAMBDA_SAMPLING = "scalar_lambda_sampling"
    ALCHEMICAL_TOPOLOGY = "alchemical_hybrid_topology"
    KINETIC_FEATURES = "time_ordered_features"
    STATE_ASSIGNMENTS = "time_ordered_state_assignments"
    KINETIC_MODEL = "kinetic_model"
    TRANSITION_FLUX = "markov_reactive_flux"


@dataclass(frozen=True)
class Parameter:
    label: str
    kind: type
    unit: str = ""
    default: object = None
    minimum: float | None = None
    maximum: float | None = None
    native: str = ""
    choices: tuple[str, ...] = ()
    hint: str = ""

    def validate(self, name: str, value: object) -> object:
        valid_type = type(value) in (int, float) if self.kind is float else type(value) is self.kind
        if not valid_type:
            raise ValidationError(f"{name} 必须是 {self.kind.__name__}。")
        if self.kind in (int, float):
            try:
                valid_range = isfinite(value) and (self.minimum is None or value >= self.minimum) and (
                    self.maximum is None or value <= self.maximum
                )
            except OverflowError:
                valid_range = False
            if not valid_range:
                raise ValidationError(f"{name} 超出允许范围 [{self.minimum}, {self.maximum}] {self.unit}。")
        if self.kind is str:
            value = value.strip()
            if not value or (self.choices and value not in self.choices):
                raise ValidationError(f"{name} 要求非空有效值。允许选项 {self.choices or '见参数说明'}。")
        return value


@dataclass(frozen=True)
class Input:
    label: str
    kind: DataType
    suffixes: tuple[str, ...]
    required: bool = True
    single_frame: bool = True

    @property
    def accepts_conformation(self) -> bool:
        return (self.single_frame and self.kind in (DataType.STRUCTURE, DataType.TARGET)
                and bool({".pdb", ".gro"}.intersection(self.suffixes)))

    @property
    def binding_suffixes(self) -> tuple[str, ...]:
        return (*self.suffixes, ".json") if self.accepts_conformation else self.suffixes

    def accepts_output(self, output: DataType) -> bool:
        if output is DataType.STRUCTURE and not self.single_frame:
            return False
        return self.kind is output or (self.kind is DataType.TARGET and output is DataType.STRUCTURE)


@dataclass(frozen=True)
class Method:
    id: str
    label: str
    category: Category
    execution: Execution
    backend: str
    commands: tuple[str, ...]
    inputs: Mapping[str, Input]
    parameters: Mapping[str, Parameter]
    output: DataType
    additional_categories: tuple[Category, ...] = ()
    endpoint: bool = False
    checkpoint_resume: bool = False
    validation_status: str = "conditional"

    @property
    def samples(self) -> bool:
        return self.execution is Execution.SAMPLING

    def normalize(self, values: Mapping[str, object]) -> dict[str, object]:
        unknown = values.keys() - self.parameters.keys()
        if unknown:
            raise ValidationError(f"{self.id} 未支持的参数 {', '.join(sorted(unknown))}。")
        result = {}
        for key, spec in self.parameters.items():
            value = values.get(key, spec.default)
            if value is None and spec.default is None:
                raise ValidationError(f"{self.id} 缺少参数 {key}（{spec.label}）。")
            result[key] = spec.validate(key, value)
        return result


_PULL_INPUTS = {
    "topology": Input("体系拓扑", DataType.TOPOLOGY, (".top",)),
    "index": Input("原子组索引", DataType.INDEX, (".ndx",)),
    "mdp": Input("基础模拟参数", DataType.MDP, (".mdp",)),
}
_DYNAMICS = {
    "steps": Parameter("采样步数", int, "step", minimum=1, maximum=2**31-1, native="nsteps"),
    "stride": Parameter("输出间隔", int, "step", default=10, minimum=1, maximum=2**31-1,
                        native="nstxout-compressed"),
    "threads": Parameter("OpenMP 线程", int, default=1, minimum=1, maximum=128, native="mdrun -ntomp"),
    "checkpoint_minutes": Parameter("保存检查点间隔", float, "min", default=5.0, minimum=0.01,
                                    native="mdrun -cpt"),
    "gpu": Parameter("GPU 非键合计算", bool, default=False, native="mdrun -nb"),
}
_COORDINATE_STRUCTURE = Input("起始坐标", DataType.STRUCTURE, (".gro", ".pdb"))
_LOCAL_EXECUTABLES = ("", ".exe", ".bat", ".cmd", ".sh", ".py")
_SEED = Parameter("随机种子", int, default=1729, minimum=1, maximum=2**31-1,
                  native="gen-seed, mdrun -reseed")
_MPI_INPUTS = {**_PULL_INPUTS, "structure": _COORDINATE_STRUCTURE,
               "mpi_launcher": Input("MPI 启动程序 mpirun", DataType.EXECUTABLE, _LOCAL_EXECUTABLES)}
_MPI_PARAMETERS = {
    "mpi_ranks": Parameter("MPI rank 总数", int, default=4, minimum=2, maximum=32768, native="mpirun -np"),
    "exchange_steps": Parameter("交换尝试间隔", int, "step", default=1000, minimum=1, maximum=2**31-1,
                                native="mdrun -replex"),
}
_PULL_PARAMETERS = {
    **_DYNAMICS,
    "reference_group": Parameter("参考原子组", str, native="pull-group1-name"),
    "mobile_group": Parameter("移动原子组", str, native="pull-group2-name"),
    "force_constant": Parameter("谐和力常数", float, "kJ mol⁻¹ nm⁻²", minimum=1e-9, native="pull-coord1-k"),
    "reference_pbcatom": Parameter("参考组 PBC 锚点，0 为自动", int, default=0, minimum=0,
                                   native="pull-group1-pbcatom"),
    "mobile_pbcatom": Parameter("移动组 PBC 锚点，0 为自动", int, default=0, minimum=0,
                                native="pull-group2-pbcatom"),
}


_TRAJECTORY = {
    "tpr": Input("轨迹对应的 GROMACS TPR", DataType.RUN_INPUT, (".tpr",)),
    "trajectory": Input("已有 MD 轨迹", DataType.TRAJECTORY, (".xtc", ".trr", ".tng")),
    "index": Input("原子组索引", DataType.INDEX, (".ndx",), required=False),
    "coordinates": Input("同映射结构", DataType.STRUCTURE, (".gro", ".pdb"), required=False),
}
_ANALYSIS_TIME = {
    "begin_ps": Parameter("分析起点", float, "ps", default=0.0, minimum=0),
    "end_ps": Parameter("分析终点", float, "ps", default=1e20, minimum=0, hint="默认分析到末帧。"),
}
_INDEXED_TRAJECTORY = {**{key: _TRAJECTORY[key] for key in ("tpr", "trajectory")},
                       "index": Input("原子组索引", DataType.INDEX, (".ndx",))}
_SPATIAL_INPUTS = {"structure": Input("全原子单帧结构", DataType.STRUCTURE, (".pdb", ".gro")),
                   "index": _INDEXED_TRAJECTORY["index"]}
_SPATIAL_TRAJECTORY = Input("与结构同顺序的轨迹", DataType.TRAJECTORY, (".xtc", ".trr"))
_GRID_GEOMETRY = {
    "geometry_reviewed": Parameter("已核对原子映射、结构拼合及网格坐标系", bool, default=False),
    "obstacle_group": Parameter("作为障碍的 NDX 原子组", str),
    "seed_nm": Parameter("种子的 x、y、z 坐标", list, "nm", hint="例如 [2.1, 3.0, 1.8]。"),
    "grid_spacing_nm": Parameter("网格间距", float, "nm", default=.1, minimum=.02, maximum=1),
    "half_grid_steps": Parameter("沿三个轴的单侧网格步数", list, default=[10, 10, 10], hint="例如 [10, 10, 20]。"),
    "probe_radius_nm": Parameter("球形探针半径", float, "nm", default=.14, minimum=0, maximum=2),
    "element_radii_nm": Parameter("自定义元素半径", list, default=[], hint='例如 [{"element":"ZN","radius_nm":0.15}]。'),
}
_EXIT_FACE = Parameter("通道出口所在的网格面", str, choices=("x-", "x+", "y-", "y+", "z-", "z+"))
_ANALYSIS_PARAMETERS = {
    **_ANALYSIS_TIME,
    "system_type": Parameter("体系类型", str, default="protein-ligand",
                             choices=("protein-ligand", "protein", "protein-protein")),
    "trajectory_semantics": Parameter("来源轨迹统计性质", str, default="unknown",
                                      choices=("unknown", "unbiased", "biased_or_driven"),
                                      hint="只计算输入构象的描述统计。"),
}
_ENDPOINT_INPUTS = {
    "tpr": _TRAJECTORY["tpr"], "trajectory": _TRAJECTORY["trajectory"], "index": _PULL_INPUTS["index"],
    "topology": _PULL_INPUTS["topology"],
    "executable": Input("gmx_MMPBSA 可执行文件（可按环境检测）", DataType.EXECUTABLE,
                        ("", ".exe", ".bat", ".cmd", ".sh", ".py"), required=False),
}
_ENDPOINT_PARAMETERS = {
    **_ANALYSIS_TIME,
    "system_group": Parameter("全体系组", str, default="System"),
    "receptor_group": Parameter("受体组", str, default="Receptor"),
    "ligand_group": Parameter("配体组", str, default="Ligand"),
    "stride_ps": Parameter("分析抽帧间隔", float, "ps", default=100.0, minimum=1e-6, native="trjconv -dt"),
    "salt_molar": Parameter("离子强度", float, "mol/L", default=0.15, minimum=0, maximum=20,
                            native="saltcon / istrng"),
    "internal_dielectric": Parameter("内部介电常数", float, default=1.0, minimum=1, native="intdiel / indi"),
    "external_dielectric": Parameter("外部介电常数", float, default=78.5, minimum=1, native="extdiel / exdi"),
    "residue_decomposition": Parameter("按残基分解", bool, default=False, native="idecomp"),
    "normal_mode_entropy": Parameter("正则模熵修正", bool, default=False, native="nmode"),
    "equilibrium_ensemble_reviewed": Parameter("已核对平衡系综与周期边界", bool, default=False),
}


_PLUMED_INPUTS = {**_PULL_INPUTS, "structure": _COORDINATE_STRUCTURE,
                  "plumed_kernel": Input("PLUMED 内核动态库（可选）", DataType.EXECUTABLE,
                                         (".so", ".dylib", ".dll"), required=False)}
_TEMPERATURE = Parameter("采样温度", float, "K", minimum=1, maximum=5000)
_STOCHASTIC_PATH_INPUTS = {**_PLUMED_INPUTS, "structure": Input("完整起始 GRO", DataType.STRUCTURE, (".gro",))}
_STOCHASTIC_PATH_PARAMETERS = {
    **{key: _DYNAMICS[key] for key in ("threads", "gpu", "checkpoint_minutes")}, "seed": _SEED,
    "temperature_K": _TEMPERATURE,
    "ensemble_reviewed": Parameter("已核对起始构象、全体系映射和无额外势的 sd 系综", bool, default=False),
    "distance_atoms": Parameter("状态距离的两个原子编号", list, hint="例如 [1,4]。"),
    "target_bounds_nm": Parameter("目标态距离区间", list, "nm", hint="例如 [0.65,1.15]。"),
    "segment_steps": Parameter("一个动力学分段的步数", int, "step", minimum=2, maximum=2**31-1),
    "observation_stride": Parameter("距离观测间隔", int, "step", default=1, minimum=1, maximum=2**31-1),
}
_PATH_CV_INPUTS = {
    **_PLUMED_INPUTS, "path": Input("已登记的路径参考清单", DataType.PATH_REFERENCE, (".json",), required=False),
    "references": Input("已映射的多帧参考 PDB", DataType.STRUCTURE, (".pdb",), required=False, single_frame=False),
}
_PATH_CV_PARAMETERS = {
    "frames_reviewed": Parameter("参考帧的原子映射和周期镜像已核对", bool, default=False),
    "smoothing_nm_minus2": Parameter("平方 RMSD 路径平滑参数", float, "nm⁻²", minimum=1e-9, native="PATHMSD LAMBDA"),
}
_COLVAR_STRIDE = Parameter("COLVAR 输出间隔", int, "step", default=10, minimum=1, maximum=2**31-1,
                           native="PRINT STRIDE")
_METAD_PARAMETERS = {
    **_DYNAMICS,
    "cvs": Parameter("CV 定义（含 Gaussian σ 与可选墙势）", list,
                     native="DISTANCE, COM, ANGLE, TORSION, COORDINATION",
                     hint='[{"kind":"distance","atoms":[1,2],"sigma":0.05}]；角度单位 rad，距离单位 nm。'),
    "height_kj_mol": Parameter("Gaussian 高度", float, "kJ/mol", minimum=1e-9, native="METAD HEIGHT"),
    "pace": Parameter("Gaussian 沉积间隔", int, "step", minimum=1, maximum=2**31-1, native="METAD PACE"),
    "colvar_stride": _COLVAR_STRIDE,
}


_BIAS_FACTOR = Parameter("偏置因子", float, minimum=1.00001, native="METAD BIASFACTOR")
_REPLICATES = Parameter("独立重复次数", int, default=10, minimum=2, maximum=128)
_METAD_EXCHANGE_INPUTS = {**_PLUMED_INPUTS, "mpi_launcher": _MPI_INPUTS["mpi_launcher"]}
_METAD_EXCHANGE_PARAMETERS = {**_METAD_PARAMETERS, **_MPI_PARAMETERS, "bias_factor": _BIAS_FACTOR, "seed": _SEED}
_STRIDE = Parameter("抽帧间隔", int, "frame", default=1, minimum=1, maximum=10**8,
                    hint="可依据自相关时间增大抽帧间隔。")
_OVERLAP = Parameter("最小双向状态重叠", float, default=0.01, minimum=1e-9, maximum=0.5)
_FEP_PARAMETERS = {
    **_DYNAMICS, "temperature_K": _TEMPERATURE, "seed": _SEED,
    "allow_zero_transform": Parameter("明确允许完全相同的端点", bool, default=False),
    "lambda_schedule": Parameter("λ 状态表（留空使用 MDP）", list, default=[],
                                 native="fep-, coul-, vdw-, bonded-, restraint-lambdas",
                                 hint='示例 [{"coul":0,"vdw":0},{"coul":1,"vdw":0},{"coul":1,"vdw":1}]'),
    "sc_alpha": Parameter("软核 α（-1 使用 MDP）", float, default=-1.0, minimum=-1, maximum=100, native="sc-alpha"),
    "sc_sigma_nm": Parameter("软核 σ（0 使用 MDP）", float, "nm", default=0.0, minimum=0, maximum=100,
                             native="sc-sigma"),
    "sc_power": Parameter("软核 λ 幂指数", str, default="mdp", choices=("mdp", "1", "2"), native="sc-power"),
}
_ALCHEMICAL_INPUTS = {**_PULL_INPUTS,
                      "structure": Input("起始坐标（末端拓扑可提供）", DataType.STRUCTURE, (".gro", ".pdb"), required=False),
                      "index": Input("原子组索引（末端拓扑可提供）", DataType.INDEX, (".ndx",), required=False),
                      "topology": Input("预处理 TOP 文件", DataType.TOPOLOGY, (".top",), required=False),
                      "hybrid": Input("已登记的自动 A/B 拓扑", DataType.ALCHEMICAL_TOPOLOGY, (".json",), required=False)}
_BORESCH_INPUT = Input("已登记的 Boresch 约束拓扑", DataType.BORESCH_TOPOLOGY, (".json",), required=False)
_BORESCH_CONSTANTS = {
    "k_distance": Parameter("距离力常数", float, "kJ mol⁻¹ nm⁻²", minimum=1e-8, maximum=1e9),
    **{f"k_{kind}_{i}": Parameter(f"{'夹角' if kind == 'angle' else '扭角'} {i} 力常数",
                                  float, "kJ mol⁻¹ rad⁻²", minimum=1e-8, maximum=1e9)
       for kind, count in (("angle", 2), ("torsion", 3)) for i in range(1, count + 1)},
}
_LEG_IDENTITY = {
    "leg_role": Parameter("结合循环分支方向", str, default="unassigned",
                          choices=("unassigned", "rbfe_complex_a_to_b", "rbfe_solution_a_to_b",
                                   "abfe_solution_decouple", "abfe_complex_decouple_restrained",
                                   "abfe_complex_attach_restraints")),
    "ligand_a": Parameter("初始配体 ID（结合循环用）", str, default="unspecified"),
    "ligand_b": Parameter("终态配体 ID（RBFE 用）", str, default="unspecified"),
    "receptor_id": Parameter("受体 ID（复合物分支用）", str, default="unspecified"),
    "restraint_id": Parameter("约束定义 ID（ABFE 复合物分支用）", str, default="unspecified"),
}
_BINDING = {
    "temperature_K": _TEMPERATURE,
    "cycle_reviewed": Parameter("已核对各分支的端点、方向与参考态", bool, default=False),
    "net_charge_change_e": Parameter("变换净电荷差", float, "e", default=0.0),
    "additional_correction_kj_mol": Parameter("加入最终结合自由能的有符号修正", float, "kJ/mol", default=0.0),
    "correction_reference": Parameter("额外修正方法及出处", str, default="none"),
    "independent_leg_errors_reviewed": Parameter("已核对分支误差可独立合成", bool, default=False),
    "correction_uncertainty_reviewed": Parameter("已核对修正项误差", bool, default=False),
    "correction_se_kj_mol": Parameter("额外修正标准误", float, "kJ/mol", default=0.0, minimum=0),
}
_BOUND_COMPLEX = Input("复合物分支估计", DataType.ALCHEMICAL_ESTIMATE, (".json",))
_FREE_SOLUTION = Input("溶液分支估计", DataType.ALCHEMICAL_ESTIMATE, (".json",))
_RBFE_EDGE = Input("RBFE 边结果清单", DataType.BINDING_ESTIMATE, (".json",))
_ALCHEMICAL_TIME = {
    **_ANALYSIS_TIME, **_LEG_IDENTITY,
    "stride_frames": _STRIDE,
    "ensemble_reviewed": Parameter("已核对每个 λ 的平衡样本与输入单位", bool, default=False),
}
_LAMBDA_SAMPLING_INPUT = Input("已登记 FEP 采样结果", DataType.LAMBDA_SAMPLING, (".json",), required=False)
_MATRIX = {"matrix": Input("各状态约化能矩阵（CSV，kT）", DataType.REDUCED_ENERGIES, (".csv",), required=False),
           "sampling": _LAMBDA_SAMPLING_INPUT}
_REWEIGHT = {**_ALCHEMICAL_TIME, "temperature_K": _TEMPERATURE, "min_overlap": _OVERLAP}


_KINETIC_PARAMETERS = {
    "time_semantics": Parameter("输入轨迹的时间性质", str, default="unknown",
                                choices=("unknown", "unbiased_continuous", "replica_exchange",
                                         "biased_or_driven", "unordered")),
    "stationarity_reviewed": Parameter("已核对同一系综、平衡片段与轨迹时间顺序", bool, default=False),
    "frame_interval_ps": Parameter("帧间隔", float, "ps", minimum=1e-9),
    "lag_frames": Parameter("模型时滞", int, "frame", minimum=1, maximum=10**8),
}


EXCHANGE_SOURCES = {
    "temperature": (DataType.REPLICA_EXCHANGE, "t_remd", "T-REMD"),
    "hamiltonian": (DataType.LAMBDA_SAMPLING, "h_remd", "H-REMD"),
    "umbrella": (DataType.REUS_RUN, "reus", "REUS"),
    "rest2": (DataType.REST2_RUN, "rest2", "REST2"),
    "bias_metad": (DataType.METAD_EXCHANGE_RUN, "bias_exchange_metad", "Bias Exchange MetaD"),
    "pt_metad": (DataType.METAD_EXCHANGE_RUN, "parallel_tempering_metad", "Parallel Tempering MetaD"),
}
_EXCHANGE_INPUTS = {key: Input(f"已有 {label} 结果", kind, (".json",), required=False)
                    for key, (kind, _, label) in EXCHANGE_SOURCES.items()}
SAMPLING_CONFORMATION_SOURCES = MappingProxyType({
    **EXCHANGE_SOURCES,
    "windows": (DataType.WINDOWS, ("umbrella", "umbrella_extend"), "距离伞形采样"),
    "path_windows": (DataType.PATH_WINDOWS, "path_umbrella", "路径伞形采样"),
    "smd": (DataType.SMD, ("smd", "product_release"), "SMD / 产物释放"),
    "substrate_entry": (DataType.SUBSTRATE_ENTRY, "substrate_entry", "底物入袋"),
    "reaction_qmmm": (DataType.REACTION_QMMM, "reaction_qmmm", "QM/MM 反应轨迹"),
    "biased": (DataType.BIASED, None, "TMD / MetaD"),
    "awh": (DataType.AWH_RUN, "awh", "AWH"),
})
_POTENTIAL_PATH_INPUTS = {**_PULL_INPUTS, "structure": Input("固定起点 GRO", DataType.STRUCTURE, (".gro",)),
                          "target": Input("固定终点 GRO", DataType.TARGET, (".gro",)),
                          "waypoint": Input("初始路径中间构象 GRO（可选）", DataType.TARGET, (".gro",), required=False)}
_POTENTIAL_PATH_PARAMETERS = {
    "images": Parameter("路径图像数（含端点）", int, default=7, minimum=3, maximum=64),
    "iterations": Parameter("最大优化迭代", int, default=50, minimum=1, maximum=2000),
    "step_scale": Parameter("力到松弛位移的比例", float, "nm² mol/kJ", default=.001, minimum=1e-10),
    "max_displacement_nm": Parameter("每次每原子的最大松弛位移", float, "nm", default=.02, minimum=1e-9),
    "force_tolerance": Parameter("最大原子残力收敛阈值", float, "kJ mol⁻¹ nm⁻¹", default=5, minimum=1e-9),
    "moving_group": Parameter("可移动的 NDX 原子组", str, default="System"),
    "threads": _DYNAMICS["threads"],
    "geometry_reviewed": Parameter("已核对原子映射、固定正交盒和连续周期像", bool, default=False),
}


_WE_PARAMETERS = {**_STOCHASTIC_PATH_PARAMETERS,
    "bin_edges_nm": Parameter("距离分箱的升序内部边界", list, "nm", hint="例如 [0.35,0.45,0.55]。"),
    "initial_walkers": Parameter("源构象的初始副本数", int, default=8, minimum=1, maximum=256),
    "walkers_per_bin": Parameter("每个占用箱的目标副本数", int, default=4, minimum=1, maximum=64),
    "iterations": Parameter("传播与重采样轮数", int, default=20, minimum=1, maximum=2048)}


METHODS = MappingProxyType({method.id: method for method in (
    Method("tica", "时滞独立成分分析 · tICA", Category.STATISTICS, Execution.KINETICS, "SciPy", (),
           {"features": Input("按轨迹分段的特征时间序列（CSV）", DataType.KINETIC_FEATURES, (".csv",))},
           {**_KINETIC_PARAMETERS,
            "components": Parameter("保留成分数", int, default=2, minimum=1, maximum=128),
            "rank_rtol": Parameter("协方差相对截断阈值", float, default=1e-8, minimum=1e-15, maximum=0.1)},
           DataType.KINETIC_MODEL, validation_status="analytical_reference"),
    Method("vamp", "变分马尔科夫过程 · VAMP", Category.STATISTICS, Execution.KINETICS, "SciPy", (),
           {"features": Input("按轨迹分段的特征时间序列（CSV）", DataType.KINETIC_FEATURES, (".csv",))},
           {**_KINETIC_PARAMETERS, "components": Parameter("保留成分数", int, default=2, minimum=1, maximum=128),
            "rank_rtol": Parameter("协方差相对截断阈值", float, default=1e-8, minimum=1e-15, maximum=0.1)},
           DataType.KINETIC_MODEL, validation_status="analytical_reference"),
    Method("msm", "马尔科夫状态模型 · MSM", Category.STATISTICS, Execution.KINETICS, "SciPy", (),
           {"assignments": Input("按轨迹分段的状态标签（CSV）", DataType.STATE_ASSIGNMENTS, (".csv",))},
           {**_KINETIC_PARAMETERS,
            "mfpt_target_state": Parameter("首次通过时间目标状态（-1 关闭）", int, default=-1, minimum=-1,
                                           maximum=10**7)},
           DataType.KINETIC_MODEL, validation_status="analytical_reference"),
    Method("tpt", "转变路径理论 · TPT", Category.STATISTICS, Execution.KINETICS, "NumPy", (),
           {"msm": Input("已登记的平稳 MSM", DataType.KINETIC_MODEL, (".json",))},
           {"source_states": Parameter("起点状态集合", list, hint="例如 [0, 1]"),
            "target_states": Parameter("终点状态集合", list, hint="例如 [2]"),
            "msm_reviewed": Parameter("已核对时滞和 MSM 适用性", bool, default=False)},
           DataType.TRANSITION_FLUX, (Category.PATH,), validation_status="analytical_reference"),
    Method("rmsd", "均方根偏差 · RMSD", Category.TRAJECTORY, Execution.TRAJECTORY,
           "AutoGMX / GROMACS", ("rms",), _TRAJECTORY,
           {**_ANALYSIS_PARAMETERS,
            "reference_mode": Parameter("对齐参考", str, default="first_analyzed_frame",
                                        choices=("first_analyzed_frame", "tpr"))}, DataType.DESCRIPTIVE, validation_status="existing_backend"),
    Method("rmsf", "均方根波动 · RMSF", Category.TRAJECTORY, Execution.TRAJECTORY,
           "AutoGMX / GROMACS", ("rmsf",), _TRAJECTORY, _ANALYSIS_PARAMETERS, DataType.DESCRIPTIVE, validation_status="existing_backend"),
    Method("pca", "主成分分析 · PCA", Category.TRAJECTORY, Execution.TRAJECTORY,
           "AutoGMX / GROMACS", ("covar", "anaeig"), _TRAJECTORY,
           {**_ANALYSIS_PARAMETERS,
            "max_frames": Parameter("协方差分析最多抽取帧数", int, default=5000, minimum=10, maximum=1000000),
            "mass_weighted": Parameter("质量加权协方差", bool, default=False, native="covar -mwa")},
           DataType.DESCRIPTIVE, (Category.STATISTICS,), validation_status="existing_backend"),
    Method("rdf", "径向分布与配位数 · RDF", Category.TRAJECTORY, Execution.TRAJECTORY,
           "GROMACS rdf", ("rdf",), _INDEXED_TRAJECTORY,
           {**_ANALYSIS_TIME, "reference_group": Parameter("参考原子组", str),
            "target_group": Parameter("目标原子组", str),
            "bin_width_nm": Parameter("径向分箱宽度", float, "nm", default=.01, minimum=.001, native="rdf -bin"),
            "max_radius_nm": Parameter("最大距离，0 为按盒子确定", float, "nm", default=0., minimum=0,
                                       maximum=1000, native="rdf -rmax")}, DataType.RDF, validation_status="native_smoke"),
    Method("msd", "原子均方位移 · MSD", Category.TRAJECTORY, Execution.TRAJECTORY,
           "GROMACS msd", ("check", "msd"), _INDEXED_TRAJECTORY,
           {**_ANALYSIS_TIME, "atom_group": Parameter("跟踪原子的 NDX 组", str),
            "direction": Parameter("位移方向", str, default="xyz", choices=("xyz", "xy", "xz", "yz", "x", "y", "z")),
            "origin_interval_ps": Parameter("时间原点间隔", float, "ps", minimum=1e-6, native="msd -trestart"),
            "max_lag_ps": Parameter("最大滞后时间", float, "ps", minimum=1e-6, native="msd -maxtau"),
            "continuous_trajectory_reviewed": Parameter("已核对连续无偏轨迹、全原子映射与周期边界", bool, default=False)},
           DataType.MSD, (Category.STATISTICS,), validation_status="native_smoke"),
    Method("diffusion", "自扩散系数 · Diffusion", Category.STATISTICS, Execution.KINETICS,
           "NumPy", (), {"msd": Input("已登记的 MSD 结果", DataType.MSD, (".json",))},
           {"fit_begin_ps": Parameter("线性拟合滞后起点", float, "ps", minimum=0),
            "fit_end_ps": Parameter("线性拟合滞后终点", float, "ps", minimum=0),
            "diffusive_regime_reviewed": Parameter("已核对拟合区间处于线性扩散区", bool, default=False)},
           DataType.DIFFUSION, validation_status="analytical_reference"),
    Method("nma", "孤立分子简正振动 · NMA", Category.TRAJECTORY, Execution.TRAJECTORY,
           "GROMACS double precision", ("editconf", "grompp", "mdrun", "nmeig", "nmtraj"),
           {"structure": _COORDINATE_STRUCTURE, "topology": _PULL_INPUTS["topology"]},
           {"structure_reviewed": Parameter("已核对单分子、坐标完整及拓扑映射", bool, default=False),
            "min_steps": Parameter("共轭梯度最小化步数上限", int, default=10000, minimum=1, maximum=1_000_000),
            "force_tolerance": Parameter("最小化最大力阈值", float, "kJ mol⁻¹ nm⁻¹", default=.001, minimum=1e-7,
                                         maximum=.001, native="emtol"),
            "temperature_K": _TEMPERATURE, "threads": _DYNAMICS["threads"],
            "mode": Parameter("动画内部模式，1 为最低频", int, default=1, minimum=1, maximum=2994),
            "animation_frames": Parameter("动画帧数", int, default=30, minimum=4, maximum=240, native="nmtraj -nframes")},
           DataType.NORMAL_MODES, validation_status="native_smoke"),
    Method("qha", "质量加权准谐分析 · QHA", Category.TRAJECTORY, Execution.TRAJECTORY,
           "GROMACS covar / NumPy", ("covar",), _INDEXED_TRAJECTORY,
           {**_ANALYSIS_TIME, "atom_group": Parameter("拟合与协方差共用 NDX 原子组", str),
            "temperature_K": _TEMPERATURE,
            "ensemble_reviewed": Parameter("已核对平衡无偏轨迹、非共线原子及周期拼合", bool, default=False)},
           DataType.QHA, validation_status="native_smoke"),
    Method("pocket_volume", "指定区域的口袋体积 · Pocket Volume", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / SciPy", (), {**_SPATIAL_INPUTS,
                                       "trajectory": Input(_SPATIAL_TRAJECTORY.label, DataType.TRAJECTORY,
                                                           _SPATIAL_TRAJECTORY.suffixes, required=False)},
           {**_GRID_GEOMETRY, **_ANALYSIS_TIME,
            "frame_stride": Parameter("轨迹每隔多少帧计算一次", int, "frame", default=1, minimum=1, maximum=100000)},
           DataType.POCKET_VOLUME, validation_status="native_smoke"),
    Method("tunnel", "格点通道与瓶颈 · Tunnel", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / SciPy", (), _SPATIAL_INPUTS,
           {**_GRID_GEOMETRY, "exit_face": _EXIT_FACE},
           DataType.TUNNEL, validation_status="native_smoke"),
    Method("pocket_discovery", "自动候选口袋发现 · Pocket Discovery", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / SciPy", (), _SPATIAL_INPUTS,
           {**{key: _GRID_GEOMETRY[key] for key in ("obstacle_group", "geometry_reviewed", "element_radii_nm")},
            "grid_spacing_nm": Parameter("全受体搜索网格间距", float, "nm", default=.2, minimum=.02, maximum=1),
            "small_probe_nm": Parameter("小探针半径", float, "nm", default=.10, minimum=.01, maximum=1),
            "large_probe_nm": Parameter("大探针半径", float, "nm", default=.40, minimum=.03, maximum=2),
            "min_volume_nm3": Parameter("最小候选体积", float, "nm³", default=.03, minimum=0),
            "max_candidates": Parameter("最多导出的候选数", int, default=10, minimum=1, maximum=20)},
           DataType.POCKET_CATALOG, validation_status="analytical_reference"),
    Method("tunnel_tracking", "逐帧通道追踪 · Tunnel Tracking", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / SciPy", (), {**_SPATIAL_INPUTS, "trajectory": _SPATIAL_TRAJECTORY},
           {**_GRID_GEOMETRY, **_ANALYSIS_TIME, "exit_face": _EXIT_FACE,
            "extra_exit_faces": Parameter("附加出口面", list, default=[], hint='例如 ["x-","y+"]，与主出口不能相同。'),
            "frame_stride": Parameter("抽帧间隔", int, "frame", default=1, minimum=1, maximum=100000),
            "track_rmsd_nm": Parameter("同一轨迹通道的中心线 RMS 距离容差", float, "nm", default=.25, minimum=.001, maximum=10),
            "max_gap_frames": Parameter("允许暂时中断的分析帧数", int, "frame", default=1, minimum=0, maximum=1000)},
           DataType.TUNNEL_SERIES, validation_status="native_smoke"),
    Method("water_residence", "水分子连续驻留 · Water Residence", Category.STATISTICS, Execution.KINETICS,
           "MDAnalysis / NumPy", (), {**_SPATIAL_INPUTS, "trajectory": _SPATIAL_TRAJECTORY},
           {**_ANALYSIS_TIME, "site_group": Parameter("位点的 NDX 原子组", str),
            "water_oxygen_group": Parameter("水氧 NDX 组，每个水只选一个氧", str),
            "shell_radius_nm": Parameter("到任一位点原子的壳层半径", float, "nm", default=.35, minimum=.01, maximum=2),
            "kinetics_reviewed": Parameter("已核对连续无偏轨迹及水分子身份", bool, default=False)},
           DataType.WATER_RESIDENCE, (Category.TRAJECTORY,), validation_status="native_smoke"),
    Method("water_bridge", "显式氢键水桥 · Water Bridge", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / NumPy", (), {**_SPATIAL_INPUTS, "trajectory": _SPATIAL_TRAJECTORY},
           {**_ANALYSIS_TIME, "site_a_group": Parameter("位点 A 的 NDX 原子组", str),
            "site_b_group": Parameter("位点 B 的 NDX 原子组", str),
            "water_oxygen_group": Parameter("水氧 NDX 组，每个水只选一个氧", str),
            "donor_bonds_a": Parameter("A 的显式供体–氢键表", list, default=[], hint="例如 [[4,5],[11,12]]，采用全体系原子编号。"),
            "donor_bonds_b": Parameter("B 的显式供体–氢键表", list, default=[], hint="例如 [[4,5],[11,12]]，采用全体系原子编号。"),
            "acceptors_a": Parameter("A 的受体原子编号", list, default=[]),
            "acceptors_b": Parameter("B 的受体原子编号", list, default=[]),
            "distance_cutoff_nm": Parameter("供体–受体最大距离", float, "nm", default=.35, minimum=.15, maximum=1),
            "angle_cutoff_deg": Parameter("D–H···A 最小角度", float, "°", default=150., minimum=90, maximum=180),
            "max_water_order": Parameter("水桥中的最多水分子数", int, default=1, minimum=1, maximum=5),
            "frame_stride": Parameter("抽帧间隔", int, "frame", default=1, minimum=1, maximum=100000),
            "chemistry_reviewed": Parameter("已核对原子映射、供体键与受体质子化", bool, default=False)},
           DataType.WATER_BRIDGES, validation_status="native_smoke"),
    Method("solvent_density", "受体对齐溶剂三维密度 · Solvent Density", Category.TRAJECTORY, Execution.TRAJECTORY,
           "MDAnalysis / SciPy / OpenDX", (), {**_SPATIAL_INPUTS, "trajectory": _SPATIAL_TRAJECTORY},
           {**_ANALYSIS_TIME, "fit_group": Parameter("受体拟合 NDX 原子组", str),
            "solvent_group": Parameter("溶剂标记原子的 NDX 组", str),
            "center_nm": Parameter("参考结构中的网格中心 x、y、z", list, "nm", hint="例如 [2.1,3.0,1.8]。"),
            "grid_spacing_nm": _GRID_GEOMETRY["grid_spacing_nm"], "half_grid_steps": _GRID_GEOMETRY["half_grid_steps"],
            "frame_stride": Parameter("抽帧间隔", int, "frame", default=1, minimum=1, maximum=100000),
            "isosurface_nm3": Parameter("VMD 等值面密度，0 为自动", float, "atoms/nm³", default=0., minimum=0, maximum=1e7),
            "geometry_reviewed": Parameter("已核对全原子映射与受体周期拼合", bool, default=False)},
           DataType.SOLVENT_DENSITY, validation_status="native_smoke"),
    Method("spatial_view", "口袋或通道三维图", Category.REPORT, Execution.VISUALIZATION,
           "Plotly / VMD 会话", (), {"pocket": Input("口袋体积结果", DataType.POCKET_VOLUME, (".json",), required=False),
                          "tunnel": Input("通道结果", DataType.TUNNEL, (".json",), required=False),
                          "pocket_catalog": Input("自动发现的口袋候选", DataType.POCKET_CATALOG, (".json",), required=False),
                          "tunnel_series": Input("逐帧追踪通道结果", DataType.TUNNEL_SERIES, (".json",), required=False)},
           {"candidate_rank": Parameter("自动口袋的候选排名", int, default=1, minimum=1, maximum=20),
            "tunnel_exit": Parameter("通道追踪预览的出口", str, default="first_open",
                                     choices=("first_open", *_EXIT_FACE.choices), hint="first_open 表示最早开放的出口。")},
           DataType.SPATIAL_VIEW, validation_status="native_smoke"),
    Method("structure_view", "单帧构象三维预览", Category.REPORT, Execution.VISUALIZATION,
           "MDAnalysis / Plotly / VMD 会话", (), {"structure": _SPATIAL_INPUTS["structure"]},
           {"show_hydrogen": Parameter("显示氢原子", bool, default=False)},
           DataType.SPATIAL_VIEW, validation_status="native_smoke"),
    Method("structure_compare", "构象叠合与差异比较 · Structure Comparison", Category.REPORT, Execution.VISUALIZATION,
           "NumPy / MDAnalysis / VMD", (),
           {"reference": Input("参考构象", DataType.STRUCTURE, (".gro", ".pdb")),
            "target": Input("目标构象", DataType.TARGET, (".gro", ".pdb")),
            "index": _INDEXED_TRAJECTORY["index"]},
           {"fit_group": Parameter("拟合 NDX 组", str, default="Backbone"),
            "measure_group": Parameter("RMSD 测量 NDX 组", str, default="Protein"),
            "ligand_group": Parameter("配体 NDX 组（none 关闭配体比较）", str, default="none"),
            "receptor_group": Parameter("配体接触分析的受体 NDX 组", str, default="Protein"),
            "contact_cutoff_nm": Parameter("残基接触截断距离", float, "nm", default=.45, minimum=.01),
            "mapping_reviewed": Parameter("已核对原子映射、化学状态和周期拼合", bool, default=False)},
           DataType.SPATIAL_VIEW, (Category.PATH, Category.TRAJECTORY), validation_status="native_smoke"),
    Method("mmpbsa", "MM/PBSA", Category.FREE_ENERGY, Execution.ESTIMATION, "gmx_MMPBSA",
           ("trjconv",), _ENDPOINT_INPUTS, _ENDPOINT_PARAMETERS, DataType.ENDPOINT, endpoint=True, validation_status="mmpbsa_smoke"),
    Method("mmgbsa", "MM/GBSA", Category.FREE_ENERGY, Execution.ESTIMATION, "gmx_MMPBSA",
           ("trjconv",), _ENDPOINT_INPUTS,
           {**_ENDPOINT_PARAMETERS,
            "gb_model": Parameter("GB 模型编号", str, default="5", choices=("1", "2", "5", "7", "8"),
                                  native="igb")}, DataType.ENDPOINT, endpoint=True, validation_status="mmpbsa_smoke"),
    Method("metad", "标准元动力学 · MetaD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PLUMED_INPUTS, _METAD_PARAMETERS,
           DataType.BIASED, validation_status="plumed_smoke"),
    Method("wt_metad", "良调元动力学 · WT-MetaD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PLUMED_INPUTS,
           {**_METAD_PARAMETERS,
            "temperature_K": Parameter("恒温温度", float, "K", minimum=1, maximum=5000, native="METAD TEMP"),
            "bias_factor": Parameter("偏置因子", float, minimum=1.00001, native="METAD BIASFACTOR")},
           DataType.BIASED, validation_status="plumed_smoke"),
    Method("mw_metad", "多行者良调元动力学 · Multiple Walkers", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PLUMED_INPUTS,
           {**_METAD_PARAMETERS, "seed": _SEED,
            "temperature_K": _TEMPERATURE,
            "bias_factor": Parameter("偏置因子", float, minimum=1.00001, native="METAD BIASFACTOR"),
            "walkers": Parameter("并行行者数", int, default=2, minimum=2, maximum=8, native="WALKERS_N"),
            "walker_read_stride": Parameter("读取共享偏置的步数间隔", int, "step", default=500, minimum=1,
                                            maximum=2**31-1, native="WALKERS_RSTRIDE")},
           DataType.BIASED, validation_status="plumed_smoke"),
    Method("infrequent_metad", "低频元动力学 · Infrequent MetaD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PLUMED_INPUTS,
           {**_DYNAMICS, "temperature_K": _TEMPERATURE, "bias_factor": _BIAS_FACTOR, "seed": _SEED,
            "replicates": _REPLICATES, "cvs": _METAD_PARAMETERS["cvs"],
            "height_kj_mol": _METAD_PARAMETERS["height_kj_mol"], "pace": _METAD_PARAMETERS["pace"],
            "source_bounds": Parameter("起始盆地 CV 区间", list, hint='按 CV 顺序，例如 [[0.35,0.45]]。'),
            "target_bounds": Parameter("目标盆地 CV 区间", list, hint='按 CV 顺序，例如 [[0.6,1.5]]。')},
           DataType.INFREQUENT_RUN, validation_status="plumed_smoke"),
    Method("bias_exchange_metad", "偏置交换元动力学 · Bias Exchange MetaD", Category.SIMULATION, Execution.SAMPLING,
           "PLUMED GREX / GROMACS MPI", ("grompp", "mdrun"), _METAD_EXCHANGE_INPUTS,
           {**_METAD_EXCHANGE_PARAMETERS, "temperature_K": _TEMPERATURE,
            "cvs": Parameter("每个副本各偏置一个 CV", list, hint="支持 2–8 个不同的 CV，每行含类型、选区和 σ。")},
           DataType.METAD_EXCHANGE_RUN, validation_status="plumed_smoke"),
    Method("parallel_tempering_metad", "平行回火元动力学 · Parallel Tempering MetaD", Category.SIMULATION,
           Execution.SAMPLING, "PLUMED GREX / GROMACS MPI", ("grompp", "mdrun"), _METAD_EXCHANGE_INPUTS,
           {**_METAD_EXCHANGE_PARAMETERS, "temperatures_K": Parameter("各副本的升序温度", list, "K",
                                                                    hint="支持 2–8 个温度。")},
           DataType.METAD_EXCHANGE_RUN, validation_status="plumed_smoke"),
    Method("infrequent_statistics", "首次到达时间统计 · Infrequent MetaD Statistics", Category.STATISTICS,
           Execution.KINETICS, "SciPy", (),
           {"sampling": Input("低频元动力学结果清单", DataType.INFREQUENT_RUN, (".json",))},
           {"min_events": Parameter("进入分布检验所需的最少事件", int, default=20, minimum=5, maximum=128),
            "significance": Parameter("显著性水平", float, default=0.05, minimum=0.001, maximum=0.25),
            "bootstrap_repeats": Parameter("参数 Bootstrap 次数", int, default=2000, minimum=200, maximum=100000),
            "bootstrap_seed": _SEED,
            "kinetic_assumptions_reviewed": Parameter("已核对起始系综、CV 和过渡态偏置条件", bool, default=False)},
           DataType.INFREQUENT_STATS, validation_status="analytical_reference"),
    Method("bpmd", "结合姿势元动力学 · Binding Pose MetaD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"),
           {**_PLUMED_INPUTS, "reference": Input("同原子映射参考姿势（默认起始结构）", DataType.TARGET,
                                                (".gro", ".pdb"), required=False)},
           {**_DYNAMICS, "temperature_K": _TEMPERATURE, "seed": _SEED, "replicates": _REPLICATES,
            "pose_label": Parameter("姿势标识", str),
            "colvar_stride": _COLVAR_STRIDE, "height_kj_mol": _METAD_PARAMETERS["height_kj_mol"],
            "pace": _METAD_PARAMETERS["pace"],
            "sigma_nm": Parameter("配体 RMSD 的 Gaussian 宽度", float, "nm", minimum=1e-9, native="METAD SIGMA"),
            "align_group": Parameter("受体对齐 NDX 组", str, native="RMSD REFERENCE occupancy"),
            "measure_group": Parameter("配体测量 NDX 组", str, native="RMSD REFERENCE B-factor"),
            "anchor_atom": Parameter("拟合组内靠近配体的周期边界锚点", int, minimum=1, native="WRAPAROUND AROUND"),
            "target_mapping_reviewed": Parameter("已核对参考原子映射、拟合组顺序和 PBC 镜像", bool, default=False),
            "contacts": Parameter("接触或氢键原子列表", list, default=[], native="DISTANCE, ANGLE",
                                  hint='接触 [{"kind":"contact","atoms":[1,10]}]。氢键原子顺序为供体、氢、受体。')},
           DataType.BPMD_RUN, validation_status="plumed_smoke"),
    Method("bpmd_score", "结合姿势稳定性 · Pose Stability", Category.TRAJECTORY, Execution.TRAJECTORY,
           "Python", (), {"sampling": Input("BPMD 重复结果清单", DataType.BPMD_RUN, (".json",))},
           {**_ANALYSIS_TIME,
            "rmsd_tolerance_nm": Parameter("RMSD 容差", float, "nm", default=0.2, minimum=1e-9),
            "min_pose_fraction": Parameter("低于 RMSD 容差的最小帧比例", float, default=0.5, minimum=0, maximum=1),
            "contact_distance_nm": Parameter("接触距离上限", float, "nm", default=0.45, minimum=1e-9),
            "hbond_distance_nm": Parameter("氢键供体–受体距离上限", float, "nm", default=0.35, minimum=1e-9),
            "hbond_angle_deg": Parameter("氢键 D–H–A 角下限", float, "deg", default=150, minimum=0, maximum=180),
            "min_contact_persistence": Parameter("起始接触平均保持率下限", float, default=0.5, minimum=0, maximum=1)},
           DataType.BPMD_SCORE, validation_status="plumed_smoke"),
    Method("funnel_metad", "漏斗良调元动力学 · Funnel MetaD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PLUMED_INPUTS,
           {**_DYNAMICS, "colvar_stride": _COLVAR_STRIDE, "temperature_K": _TEMPERATURE, "bias_factor": _BIAS_FACTOR,
            "height_kj_mol": _METAD_PARAMETERS["height_kj_mol"], "pace": _METAD_PARAMETERS["pace"],
            "sigma_nm": Parameter("轴向投影 Gaussian 宽度", float, "nm", minimum=1e-9, native="METAD SIGMA"),
            "align_group": Parameter("受体对齐 NDX 组", str, native="FIT_TO_TEMPLATE"),
            "ligand_group": Parameter("配体质心 NDX 组", str, native="COM"),
            "anchor_atom": Parameter("拟合组内靠近配体的周期边界锚点", int, minimum=1, native="WRAPAROUND AROUND"),
            "axis_start_nm": Parameter("轴原点 [x,y,z]", list, "nm", hint="坐标来自起始结构参考系。"),
            "axis_end_nm": Parameter("溶剂方向上的轴定向点 [x,y,z]", list, "nm"),
            "z_min_nm": Parameter("轴向下壁", float, "nm", native="LOWER_WALLS AT"),
            "z_max_nm": Parameter("轴向上壁", float, "nm", native="UPPER_WALLS AT"),
            "switch_nm": Parameter("锥体到圆柱的切换投影", float, "nm"),
            "cone_angle_deg": Parameter("圆锥半角", float, "deg", minimum=0.001, maximum=89),
            "radius_nm": Parameter("圆柱半径", float, "nm", minimum=1e-6, maximum=100),
            "radial_kappa": Parameter("径向墙系数", float, "kJ mol⁻¹ nm⁻²", minimum=1e-6, native="UPPER_WALLS KAPPA"),
            "axial_kappa": Parameter("轴向墙系数", float, "kJ mol⁻¹ nm⁻²", minimum=1e-6),
            "geometry_reviewed": Parameter("已核对漏斗轴、周期像和模拟盒余量", bool, default=False)},
           DataType.FUNNEL_RUN, validation_status="plumed_smoke"),
    Method("funnel_pmf", "漏斗轴向自由能 · Funnel PMF", Category.FREE_ENERGY, Execution.ESTIMATION,
           "PLUMED sum_hills", (),
           {"sampling": Input("漏斗元动力学结果", DataType.FUNNEL_RUN, (".json",)),
            "plumed": Input("本机 PLUMED 命令行程序", DataType.EXECUTABLE, _LOCAL_EXECUTABLES)},
           {"bins": Parameter("轴向网格分箱数", int, default=200, minimum=10, maximum=500),
            "bound_region_nm": Parameter("锥体内结合区 [下界,上界]", list, "nm"),
            "bulk_region_nm": Parameter("圆柱内体相区 [下界,上界]", list, "nm")},
           DataType.FES, validation_status="plumed_smoke"),
    Method("funnel_binding", "漏斗标准态结合自由能 · Funnel Binding Estimate", Category.FREE_ENERGY,
           Execution.ESTIMATION, "SciPy", (), {"pmf": Input("已有漏斗轴向 PMF", DataType.FES, (".json",))},
           {"concentration_M": Parameter("标准态浓度", float, "mol/L", default=1, minimum=1e-12, maximum=100),
            "bulk_flatness_kj_mol": Parameter("体相平台允许起伏", float, "kJ/mol", default=2.5, minimum=0),
            "min_region_frames": Parameter("每个区间最少 COLVAR 帧数", int, default=20, minimum=2),
            "min_transitions": Parameter("两区之间最少切换次数", int, default=4, minimum=2),
            "assumptions_reviewed": Parameter("已核对收敛、结合区未受限及体相区无受体作用", bool, default=False)},
           DataType.FUNNEL_BINDING, validation_status="analytical_reference"),
    Method("metad_fes", "从 HILLS 重构自由能景观 · MetaD FES", Category.FREE_ENERGY, Execution.ESTIMATION,
           "PLUMED sum_hills", (),
           {"sampling": Input("已有 MetaD 结果清单", DataType.BIASED, (".json",)),
            "plumed": Input("本机 PLUMED 命令行程序", DataType.EXECUTABLE, _LOCAL_EXECUTABLES)},
           {"bins": Parameter("每个方向的网格分箱数", int, default=100, minimum=2, maximum=500)},
           DataType.FES, validation_status="plumed_smoke"),
    Method("exchange_metad_fes", "交换 MetaD 单槽自由能 · Slot FES", Category.FREE_ENERGY, Execution.ESTIMATION,
           "PLUMED sum_hills", (),
           {"sampling": Input("已完成的 MetaD 交换结果", DataType.METAD_EXCHANGE_RUN, (".json",)),
            "plumed": Input("本机 PLUMED 命令行程序", DataType.EXECUTABLE, _LOCAL_EXECUTABLES)},
           {"slot": Parameter("待分析的副本槽（从 0 开始）", int, default=0, minimum=0, maximum=7),
            "bins": Parameter("每个方向的网格分箱数", int, default=100, minimum=2, maximum=500)},
           DataType.FES, validation_status="plumed_smoke"),
    Method("fes_plot", "自由能景观图表 · FES Plot", Category.REPORT, Execution.VISUALIZATION,
           "Matplotlib", (), {"fes": Input("已登记的 FES 网格", DataType.FES, (".json",))},
           {"title": Parameter("图题", str, default="Relative free-energy landscape"),
            "colormap": Parameter("二维网格色图", str, default="viridis", choices=("viridis", "cividis", "magma")),
            "dpi": Parameter("PNG 分辨率", int, "dpi", default=180, minimum=72, maximum=600)},
           DataType.FES_FIGURE, validation_status="plumed_smoke"),
    Method("tmd", "目标导向分子动力学 · TMD", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"),
           {**_PLUMED_INPUTS, "target": Input("同原子映射目标构象", DataType.TARGET, (".gro", ".pdb"))},
           {**_DYNAMICS, "colvar_stride": _COLVAR_STRIDE,
            "align_group": Parameter("RMSD 对齐 NDX 组", str, native="RMSD REFERENCE occupancy"),
            "measure_group": Parameter("RMSD 测量 NDX 组", str, native="RMSD REFERENCE B-factor"),
            "initial_rmsd_nm": Parameter("起始 RMSD 偏置中心", float, "nm", minimum=1e-9, native="AT0"),
            "target_rmsd_nm": Parameter("终点 RMSD 偏置中心", float, "nm", default=0.0, minimum=0, native="AT1"),
            "target_mode": Parameter("目标状态处理", str, default="disabled",
                                     choices=("disabled", "observe", "first"),
                                     hint="observe 仅记录；first 由 PLUMED 在首次满足时请求安全停止。"),
            "target_logic": Parameter("组合条件逻辑", str, default="and", choices=("and", "or")),
            "target_rule": Parameter("目标检测判据", str, default="first",
                                     choices=("first", "hold", "consecutive", "occupancy", "entries")),
            "target_duration_ps": Parameter("连续保持时间或占比滑动窗口长度", float, "ps", default=1.0, minimum=1e-9),
            "target_samples": Parameter("连续采样次数或进入事件次数", int, default=2, minimum=1, maximum=1000000),
            "target_fraction": Parameter("滑动窗口内命中样本比例", float, default=.8, minimum=1e-9, maximum=1),
            "target_conditions": Parameter("目标状态的 CV 条件", list, default=[],
                                           hint="RMSD、距离、质心距离、角度、二面角、配位数或线性组合；可设下限、上限。"),
            "target_check_stride": Parameter("目标状态检查间隔", int, "step", default=10, minimum=1, maximum=2**31-1),
            "target_tolerance_nm": Parameter("结果判定的 RMSD 容差", float, "nm", default=0.05, minimum=0,
                                              hint="基于 COLVAR 已输出的帧，记录接近目标与否。"),
            "force_constant": _PULL_PARAMETERS["force_constant"],
            "target_mapping_reviewed": Parameter("已核对原子映射和 PBC 拼合", bool, default=False)},
           DataType.BIASED, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("substrate_entry", "底物定向进入对接口袋", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun", "trjconv"),
           {**_PLUMED_INPUTS, "target": Input("已映射的全体系对接目标构象", DataType.TARGET, (".gro", ".pdb"))},
           {**_DYNAMICS, "align_group": Parameter("受体对齐组（至少三个非共线原子）", str),
            "measure_group": Parameter("完整底物原子组", str),
            "force_constant": _PULL_PARAMETERS["force_constant"],
            "entry_rmsd_nm": Parameter("底物入袋的对接姿势 RMSD 阈值", float, "nm", default=.15, minimum=1e-6),
            "target_mapping_reviewed": Parameter("已核对全体系原子映射与周期拼合", bool, default=False)},
           DataType.SUBSTRATE_ENTRY, validation_status="plumed_smoke"),
    Method("reaction_qmmm_input", "准备入袋后的 QM/MM 反应", Category.PATH, Execution.TRAJECTORY,
           "GROMACS–CP2K 输入准备", (),
           {"entry": Input("已达标的底物入袋结果", DataType.SUBSTRATE_ENTRY, (".json",)), **_PULL_INPUTS},
           {**{key: _DYNAMICS[key] for key in ("steps", "stride")}, "seed": _SEED,
            "qm_group": Parameter("量子区域的 NDX 原子组", str),
            "qm_charge": Parameter("量子区域净电荷", int, "e"),
            "qm_multiplicity": Parameter("量子区域自旋多重度", int, minimum=1),
            "qm_method": Parameter("CP2K 泛函", str, default="PBE", choices=("PBE", "BLYP")),
            "reaction_restraints": Parameter("反应距离引导", list,
                hint='例如 [{"atoms":[1,4],"target_nm":0.18,"force_constant":1000}]。原子编号从 1 开始。'),
            "qm_region_reviewed": Parameter("已核对质子化、电荷、自旋、QM/MM 边界和反应原子", bool, default=False)},
           DataType.REACTION_QMMM_INPUT, validation_status="native_smoke"),
    Method("reaction_qmmm", "运行 QM/MM 反应距离引导", Category.PATH, Execution.SAMPLING,
           "GROMACS / CP2K", ("grompp", "mdrun", "energy"),
           {"prepared": Input("已准备的 QM/MM 反应输入", DataType.REACTION_QMMM_INPUT, (".json",))},
           {"threads": _DYNAMICS["threads"], "checkpoint_minutes": _DYNAMICS["checkpoint_minutes"]},
           DataType.REACTION_QMMM, validation_status="qmmm_smoke"),
    Method("reaction_product", "导入并核对反应产物态", Category.PATH, Execution.TRAJECTORY,
           "GROMACS grompp · 产物态交接", ("grompp",),
           {"entry": Input("已达标的底物入袋结果", DataType.SUBSTRATE_ENTRY, (".json",)),
            "qmmm": Input("已完成的 QM/MM 结果（或手动导入三个外部文件）", DataType.REACTION_QMMM, (".json",), required=False),
            "reaction_start": Input("外部反应计算实际起点 GRO", DataType.STRUCTURE, (".gro",), required=False),
            "reaction_end": Input("外部反应计算全体系终点 GRO（保持起点原子顺序）", DataType.STRUCTURE, (".gro",), required=False),
            "reaction_log": Input("外部反应计算输出日志", DataType.REACTION_LOG, (".out", ".log", ".txt"), required=False),
            "structure": Input("经典产物体系的原子命名及顺序模板 GRO", DataType.STRUCTURE, (".gro",)),
            "atom_map": Input("换序时的全体系映射 CSV（reaction_atom,product_atom）",
                              DataType.REACTION_MAPPING, (".csv",), required=False),
            **_PULL_INPUTS},
           {"reaction_changes": Parameter("要核对的成键与断键距离", list,
                                          hint='按反应 GRO 的原子行号，从 1 开始。例如 [{"atoms":[1,4],"change":"form","threshold_nm":0.18}]。'),
            "reaction_mapping_reviewed": Parameter("已核对反应方法、产物身份、全体系原子对应关系和周期边界",
                                                   bool, default=False)},
           DataType.REACTION_PRODUCT, validation_status="native_smoke"),
    Method("product_release", "反应产物导向释放", Category.PATH, Execution.SAMPLING,
           "GROMACS SMD", ("grompp", "mdrun"),
           {"reaction": Input("已核对的反应产物态结果（或填写下方全部手动输入）",
                              DataType.REACTION_PRODUCT, (".json",), required=False),
            "entry": Input("手动模式 · 底物入袋结果", DataType.SUBSTRATE_ENTRY, (".json",), required=False),
            "structure": Input("手动模式 · 已建模的全体系产物 GRO", DataType.STRUCTURE, (".gro",), required=False),
            "topology": Input("手动模式 · 体系拓扑", DataType.TOPOLOGY, (".top",), required=False),
            "index": Input("手动模式 · 原子组索引", DataType.INDEX, (".ndx",), required=False),
            "mdp": Input("手动模式 · 基础模拟参数", DataType.MDP, (".mdp",), required=False)},
           {**_PULL_PARAMETERS,
            "product_receptor_fit_group": Parameter("产物体系中与入袋受体对应的对齐 NDX 组", str),
            "receptor_rmsd_limit_nm": Parameter("换产物时受体对齐 RMSD 上限", float, "nm", default=.2, minimum=1e-6),
            "rate_nm_ps": Parameter("向外拉伸速率", float, "nm/ps", minimum=1e-9),
            "release_distance_nm": Parameter("产物释放的质心距离阈值", float, "nm", minimum=1e-6),
            "product_state_reviewed": Parameter("已核对反应产物、拓扑、口袋放置和共用受体原子映射", bool, default=False)},
           DataType.SMD, checkpoint_resume=True, validation_status="native_smoke"),
    Method("tmd_path", "目标导向轨迹取帧 · TMD Path", Category.PATH, Execution.TRAJECTORY,
           "GROMACS", ("trjconv",), {"sampling": Input("已完成 TMD 结果", DataType.BIASED, (".json",))},
           {**_ANALYSIS_TIME, "milestones": Parameter("路径里程碑数", int, default=8, minimum=2, maximum=64),
            "frames_reviewed": Parameter("已核对轨迹时间范围和原子映射", bool, default=False)},
           DataType.PATH_REFERENCE, validation_status="plumed_smoke"),
    Method("trajectory_frame", "选择轨迹构象 · Trajectory Frame", Category.PATH, Execution.TRAJECTORY,
           "GROMACS trjconv", ("trjconv",), {key: _TRAJECTORY[key] for key in ("tpr", "trajectory")},
           {"selection": Parameter("按帧编号或时间选择", str, default="time", choices=("time", "frame")),
            "frame_number": Parameter("轨迹帧编号（从 1 开始）", int, default=1, minimum=1, maximum=2**31-1),
            "time_ps": Parameter("目标时间", float, "ps", default=0, minimum=0),
            "tolerance_ps": Parameter("匹配时间的最大误差", float, "ps", default=.001, minimum=0),
            "mapping_reviewed": Parameter("已核对 TPR 与轨迹原子映射", bool, default=False)},
           DataType.STRUCTURE, (Category.TRAJECTORY,), validation_status="native_smoke"),
    Method("sampling_conformation", "选择已登记的采样构象", Category.PATH, Execution.TRAJECTORY,
           "GROMACS trjconv", ("trjconv",),
           {key: Input(f"已有 {label} 结果", kind, (".json",), required=False)
            for key, (kind, _, label) in SAMPLING_CONFORMATION_SOURCES.items()},
           {"source_index": Parameter("窗口、槽位或行者（从 1 开始，0 自动）", int, default=0, minimum=0, maximum=250,
                                      hint="自动优先使用目标温度槽、未缩放 REST2 槽或唯一来源。"),
            "selection": Parameter("取帧方式", str, default="last", choices=("last", "frame", "time")),
            "frame_number": Parameter("轨迹帧编号（从 1 开始）", int, default=1, minimum=1, maximum=2**31-1),
            "time_ps": Parameter("目标时间", float, "ps", default=0, minimum=0),
            "tolerance_ps": Parameter("匹配时间的最大误差", float, "ps", default=.001, minimum=0)},
           DataType.STRUCTURE, (Category.TRAJECTORY,), validation_status="native_smoke"),
    Method("cluster_conformation", "选择聚类代表构象 · Cluster Representative", Category.PATH, Execution.TRAJECTORY,
           "GROMACS cluster log / trjconv", ("trjconv",),
           {**{key: _TRAJECTORY[key] for key in ("tpr", "trajectory")},
            "cluster_log": Input("GROMACS 聚类日志（时间单位 ps）", DataType.DESCRIPTIVE, (".log",))},
           {"selection": Parameter("选择最大簇或指定簇", str, default="largest", choices=("largest", "cluster_id")),
            "cluster_id": Parameter("指定簇编号", int, default=1, minimum=1),
            "tolerance_ps": Parameter("代表时间允许的最大取帧误差", float, "ps", default=.001, minimum=0),
            "mapping_reviewed": Parameter("已核对 TPR、原轨迹及聚类时间轴", bool, default=False)},
           DataType.STRUCTURE, (Category.TRAJECTORY,), validation_status="native_smoke"),
    Method("fel_conformation", "选择自由能景观构象 · FEL Representative", Category.PATH, Execution.TRAJECTORY,
           "GROMACS trjconv / NumPy", ("trjconv",),
           {"tpr": _TRAJECTORY["tpr"], "trajectory": _SPATIAL_TRAJECTORY,
            "landscape": Input("二维 FEL 直方图网格", DataType.DESCRIPTIVE, (".npz",)),
            "projection": Input("带时间的投影表（常规 PCA 或多重复 PCA）", DataType.DESCRIPTIVE, (".csv",))},
           {"selection": Parameter("选择该副本的最低能帧或指定坐标区域", str, default="minimum", choices=("minimum", "region")),
            "replica": Parameter("源轨迹副本编号（单轨迹填 1）", int, default=1, minimum=1),
            "x_min": Parameter("区域 X 下限", float, default=0), "x_max": Parameter("区域 X 上限", float, default=0),
            "y_min": Parameter("区域 Y 下限", float, default=0), "y_max": Parameter("区域 Y 上限", float, default=0),
            "max_relative_energy": Parameter("相对整个网格最低值的能量上限（负值不限）", float, default=-1),
            "tolerance_ps": Parameter("时间匹配容差", float, "ps", default=.001, minimum=0),
            "legacy_grid_kj_mol": Parameter("已确认旧版网格以 kJ/mol 为单位", bool, default=False),
            "mapping_reviewed": Parameter("已核对网格、投影、源轨迹和 TPR 映射", bool, default=False)},
           DataType.STRUCTURE, (Category.FREE_ENERGY, Category.TRAJECTORY), validation_status="native_smoke"),
    Method("state_conformation", "选择指定状态构象 · State Representative", Category.PATH, Execution.TRAJECTORY,
           "GROMACS trjconv", ("trjconv",),
           {"tpr": _TRAJECTORY["tpr"], "trajectory": _SPATIAL_TRAJECTORY,
            "assignments": Input("状态标签 CSV（segment,time_ps,state）", DataType.STATE_ASSIGNMENTS, (".csv",))},
           {"segment": Parameter("源轨迹段 ID", str), "state_id": Parameter("状态编号", int, default=0, minimum=0, maximum=2**31-1),
            "tolerance_ps": Parameter("时间匹配容差", float, "ps", default=.001, minimum=0),
            "mapping_reviewed": Parameter("已核对状态标签、源轨迹段与 TPR 映射", bool, default=False)},
           DataType.STRUCTURE, (Category.STATISTICS, Category.TRAJECTORY), validation_status="native_smoke"),
    Method("fes_conformation", "选择 MetaD 自由能构象 · FES Representative", Category.PATH, Execution.TRAJECTORY,
           "PLUMED FES / GROMACS trjconv / SciPy", ("trjconv",),
           {"fes": Input("已登记的 MetaD FES", DataType.FES, (".json",)),
            "sampling": Input("同源 MetaD 采样", DataType.BIASED, (".json",), required=False),
            "exchange_sampling": Input("同源 MetaD 交换采样", DataType.METAD_EXCHANGE_RUN, (".json",), required=False)},
           {"selection": Parameter("最低能帧或指定 CV 区域", str, default="minimum", choices=("minimum", "region")),
            "walker_index": Parameter("多行者编号（从 0 开始）", int, default=0, minimum=0, maximum=7),
            "x_min": Parameter("CV1 下限", float, default=0), "x_max": Parameter("CV1 上限", float, default=0),
            "y_min": Parameter("CV2 下限（二维网格）", float, default=0),
            "y_max": Parameter("CV2 上限（二维网格）", float, default=0),
            "max_relative_energy": Parameter("相对 FES 最低值的能量上限（负值不限）", float, "kJ/mol", default=-1),
            "tolerance_ps": Parameter("时间匹配容差", float, "ps", default=.001, minimum=0)},
           DataType.STRUCTURE, (Category.FREE_ENERGY, Category.TRAJECTORY), validation_status="plumed_smoke"),
    Method("vina_conformation", "选择 Vina 对接构象 · Docking Pose", Category.PATH, Execution.TRAJECTORY,
           "AutoDock Vina PDBQT / GROMACS GRO", (),
           {"poses": Input("Vina poses.pdbqt", DataType.DESCRIPTIVE, (".pdbqt",)),
            "structure": Input("复合物坐标模板", DataType.STRUCTURE, (".gro",)), "index": _PULL_INPUTS["index"],
            "atom_map": Input("配体映射 CSV（pose_atom,system_atom）", DataType.DESCRIPTIVE, (".csv",))},
           {"pose_rank": Parameter("对接排名（从 1 开始）", int, default=1, minimum=1),
            "ligand_group": Parameter("全配体原子组", str, default="Ligand"),
            "mapping_reviewed": Parameter("已核对配体身份、映射和共同坐标系", bool, default=False)},
           DataType.STRUCTURE, (Category.PREPARATION,)),
    Method("interpolate_path", "构象路径插值 · Path Reference", Category.PATH, Execution.TRAJECTORY,
           "NumPy / PLUMED PATHMSD PDB", (), {key: value for key, value in _POTENTIAL_PATH_INPUTS.items() if key != "mdp"},
           {"align_group": Parameter("构象对齐 NDX 组", str), "measure_group": Parameter("进度测量 NDX 组", str),
            "milestones": Parameter("路径里程碑数", int, default=8, minimum=2, maximum=64),
            "frames_reviewed": Parameter("已核对各构象的原子映射及周期镜像", bool, default=False)},
           DataType.PATH_REFERENCE),
    Method("neb", "弹性带势能路径 · Nudged Elastic Band", Category.PATH, Execution.TRAJECTORY,
           "GROMACS rerun / NumPy", ("grompp", "mdrun", "energy", "traj"), _POTENTIAL_PATH_INPUTS,
           {**_POTENTIAL_PATH_PARAMETERS,
            "spring_kj_mol_nm2": Parameter("图像之间的弹簧系数", float, "kJ mol⁻¹ nm⁻²", default=100, minimum=1e-9),
            "climb_after": Parameter("启用攀爬图像的迭代号（0 关闭）", int, default=0, minimum=0, maximum=2000)},
           DataType.POTENTIAL_PATH, validation_status="native_smoke"),
    Method("potential_string", "零温弦方法 · Potential-Energy String", Category.PATH, Execution.TRAJECTORY,
           "GROMACS rerun / NumPy", ("grompp", "mdrun", "energy", "traj"), _POTENTIAL_PATH_INPUTS,
           _POTENTIAL_PATH_PARAMETERS,
           DataType.POTENTIAL_PATH, validation_status="native_smoke"),
    Method("swarm_string", "有限温度弦方法 · String with Swarms", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED / NumPy", ("grompp", "mdrun"),
           {**_POTENTIAL_PATH_INPUTS, "plumed_kernel": _PLUMED_INPUTS["plumed_kernel"]},
           {**{key: _DYNAMICS[key] for key in ("threads", "gpu", "checkpoint_minutes")}, "seed": _SEED,
            "geometry_reviewed": _POTENTIAL_PATH_PARAMETERS["geometry_reviewed"], "temperature_K": _TEMPERATURE,
            "distance_pairs": Parameter("两个距离 CV 的 1-based 原子对", list, hint="例如 [[1,2],[1,4]]。"),
            "images": Parameter("图像数（含两端）", int, default=7, minimum=3, maximum=32),
            "iterations": Parameter("路径最大迭代次数", int, default=20, minimum=1, maximum=200),
            "swarm_size": Parameter("每个内点的独立释放数", int, default=8, minimum=2, maximum=64),
            "equilibration_steps": Parameter("每个成员的受限平衡步数", int, "step", minimum=2, maximum=2**31-1),
            "swarm_steps": Parameter("每个成员的无偏释放步数", int, "step", minimum=2, maximum=2**31-1),
            "force_constant": _PULL_PARAMETERS["force_constant"],
            "release_tolerance_nm": Parameter("释放前在二维 CV 空间的最大误差", float, "nm", default=.1, minimum=1e-6),
            "relaxation_fraction": Parameter("平均漂移的节点更新比例", float, default=.5, minimum=1e-6, maximum=1),
            "node_tolerance_nm": Parameter("最大节点位移阈值", float, "nm", default=.005, minimum=1e-6),
            "stable_iterations": Parameter("连续达到位移阈值的次数", int, default=3, minimum=1, maximum=200)},
           DataType.SWARM_STRING, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("tps", "过渡路径采样 · TPS 固定长度正向射击", Category.PATH, Execution.SAMPLING,
           "GROMACS SD / PLUMED", ("grompp", "mdrun"), _STOCHASTIC_PATH_INPUTS,
           {**_STOCHASTIC_PATH_PARAMETERS,
            "source_bounds_nm": Parameter("起始态距离区间", list, "nm"),
            "path_segments": Parameter("每条路径的固定分段数", int, default=4, minimum=2, maximum=128),
            "seed_attempts": Parameter("寻找初始反应路径的尝试上限", int, default=16, minimum=1, maximum=512),
            "shooting_moves": Parameter("正向射击提案次数", int, default=50, minimum=1, maximum=2048)},
           DataType.TPS_RUN, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("weighted_ensemble", "加权系综采样 · Weighted Ensemble", Category.PATH, Execution.SAMPLING,
           "GROMACS SD / PLUMED", ("grompp", "mdrun"), _STOCHASTIC_PATH_INPUTS,
           _WE_PARAMETERS,
           DataType.WE_RUN, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("we_source_ensemble", "建立 WE 源构象集合", Category.PATH, Execution.TRAJECTORY,
           "Python / NumPy", (),
           {f"source_{i}": Input(f"源构象 {i}（GRO）", DataType.STRUCTURE, (".gro",), required=(i == 1))
            for i in range(1, 9)},
           {"source_weights": Parameter("按已填写构象编号排列的权重（空为等权）", list, default=[],
                                        hint="例如 [1, 3] 表示两个源构象的概率分别为 25% 和 75%。")},
           DataType.WE_SOURCE_ENSEMBLE, validation_status="native_smoke"),
    Method("weighted_ensemble_recycle", "回收式加权系综采样 · Recycling WE", Category.PATH, Execution.SAMPLING,
           "GROMACS SD / PLUMED", ("grompp", "mdrun"),
           {**_STOCHASTIC_PATH_INPUTS, "structure": Input("单一完整源 GRO", DataType.STRUCTURE, (".gro",), required=False),
            "source_ensemble": Input("已登记的加权源构象集合", DataType.WE_SOURCE_ENSEMBLE, (".json",), required=False)},
           {**_WE_PARAMETERS,
            "recycling_detection": Parameter("回收时的目标检测", str, default="endpoint",
                                             choices=("endpoint", "observed"),
                                             hint="endpoint 仅在轮末检测；observed 在每个观测点检测，命中后从源态重跑本轮剩余时间。"),
            "native_target_stop": Parameter("段内检测使用 PLUMED 原生停机", bool, default=False,
                                            hint="仅用于 observed。需要支持 COMMITTOR 的 GROMACS 与 PLUMED。"),
            "source_bounds_nm": Parameter("源态距离区间（多构象必填）", list, "nm", default=[],
                                         hint="填写 [下限, 上限]，所有源构象都须在区间内，并与目标区间分离。")},
           DataType.WE_RECYCLE_RUN, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("we_flux", "加权系综通量和速率 · WE Flux", Category.STATISTICS, Execution.KINETICS,
           "Python / NumPy", (),
           {"sampling": Input("已登记的回收式 WE 采样", DataType.WE_RECYCLE_RUN, (".json",)),
            **{f"repeat_{i}": Input(f"独立重复 {i}（可选）", DataType.WE_RECYCLE_RUN, (".json",), required=False)
               for i in range(2, 9)}},
           {"first_iteration": Parameter("分析起始轮（从 1 开始）", int, default=1, minimum=1, maximum=2048),
            "last_iteration": Parameter("分析结束轮（0 使用共有末轮）", int, default=0, minimum=0, maximum=2048),
            "stationarity_reviewed": Parameter("已核对通量平台与烧入区间，计算稳态速率估计", bool, default=False),
            "bootstrap_draws": Parameter("独立重复的贝叶斯 Bootstrap 次数", int, default=4000, minimum=1000, maximum=100000),
            "bootstrap_seed": _SEED},
           DataType.WE_FLUX, validation_status="native_smoke"),
    Method("we_first_passage", "加权首次到达 · WE First Passage", Category.STATISTICS, Execution.KINETICS,
           "Python", (), {"sampling": Input("已登记的吸收式 WE 采样", DataType.WE_RUN, (".json",))}, {},
           DataType.WE_ARRIVALS, validation_status="native_smoke"),
    Method("path_metad", "路径良调元动力学 · Path MetaD", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PATH_CV_INPUTS,
           {**_DYNAMICS, "colvar_stride": _COLVAR_STRIDE,
            "temperature_K": _TEMPERATURE,
            "height_kj_mol": _METAD_PARAMETERS["height_kj_mol"], "pace": _METAD_PARAMETERS["pace"],
            "bias_factor": Parameter("偏置因子", float, minimum=1.00001, native="METAD BIASFACTOR"),
            **_PATH_CV_PARAMETERS,
            "sigma_s": Parameter("路径进度 Gaussian 宽度", float, minimum=1e-9, native="METAD SIGMA"),
            "bias_path_deviation": Parameter("同时偏置路径偏离量", bool, default=False),
            "sigma_z_nm2": Parameter("路径偏离 Gaussian 宽度", float, "nm²", default=0.02, minimum=1e-9,
                                    native="METAD SIGMA")},
           DataType.BIASED, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("adaptive_path_metad", "自适应路径元动力学 · Adaptive Path MetaD", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED mapping", ("grompp", "mdrun"), _PATH_CV_INPUTS,
           {**_DYNAMICS, "colvar_stride": _COLVAR_STRIDE, "temperature_K": _TEMPERATURE,
            "height_kj_mol": _METAD_PARAMETERS["height_kj_mol"], "pace": _METAD_PARAMETERS["pace"],
            "bias_factor": _BIAS_FACTOR, "frames_reviewed": _PATH_CV_PARAMETERS["frames_reviewed"],
            "path_update_steps": Parameter("路径更新间隔", int, "step", default=500, minimum=1, native="UPDATE"),
            "halflife_steps": Parameter("平均位移的半衰期（0 为无限记忆）", int, "step", default=0, minimum=0,
                                        native="HALFLIFE"),
            "reparameterize_tolerance": Parameter("路径等距重参数化容差", float, default=1e-4, minimum=1e-10,
                                                  maximum=.1, native="TOLERANCE"),
            "sigma_s": Parameter("几何进度 Gaussian 宽度", float, minimum=1e-9, native="METAD SIGMA"),
            "bias_path_deviation": Parameter("同时偏置几何路径偏离量", bool, default=False),
            "sigma_z_nm": Parameter("几何路径偏离 Gaussian 宽度", float, "nm", default=.05, minimum=1e-9,
                                    native="METAD SIGMA")},
           DataType.ADAPTIVE_PATH_RUN, (Category.SIMULATION,), validation_status="mapping_smoke"),
    Method("freeze_adaptive_path", "冻结自适应路径 · Freeze Path Reference", Category.PATH, Execution.TRAJECTORY,
           "PLUMED path PDB", (),
           {"sampling": Input("已完成的自适应路径结果", DataType.ADAPTIVE_PATH_RUN, (".json",))},
           {"frames_reviewed": Parameter("已核对末步路径构象和节点变化", bool, default=False)}, DataType.PATH_REFERENCE),
    Method("path_umbrella", "路径伞形采样 · Path Umbrella", Category.PATH, Execution.SAMPLING,
           "GROMACS / PLUMED", ("grompp", "mdrun"), _PATH_CV_INPUTS,
           {**_DYNAMICS, **_PATH_CV_PARAMETERS, "colvar_stride": _COLVAR_STRIDE, "temperature_K": _TEMPERATURE,
            "seed": _SEED, "centers_s": Parameter("升序路径窗口中心 s", list, native="RESTRAINT AT"),
            "force_constant": Parameter("路径进度力常数", float, "kJ/mol", minimum=1e-9, native="RESTRAINT KAPPA")},
           DataType.PATH_WINDOWS, (Category.SIMULATION,), validation_status="plumed_smoke"),
    Method("path_umbrella_mbar", "路径进度自由能 · Path Umbrella MBAR", Category.FREE_ENERGY, Execution.ESTIMATION,
           "SciPy", (), {"sampling": Input("路径伞形窗口结果", DataType.PATH_WINDOWS, (".json",))},
           {**_ANALYSIS_TIME, "min_overlap": _OVERLAP, "stride_frames": _STRIDE,
            "equilibrium_ensemble_reviewed": Parameter("窗口已平衡且已核对采样覆盖", bool, default=False),
            "bins": Parameter("直方图分箱", int, default=30, minimum=2, maximum=10000)},
           DataType.PMF, validation_status="plumed_smoke"),
    Method("t_remd", "温度副本交换 · T-REMD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / external MPI", ("grompp", "mdrun"),
           _MPI_INPUTS,
           {**_DYNAMICS, **_MPI_PARAMETERS, "seed": _SEED,
            "ladder": Parameter("温度阶梯", str, default="geometric", choices=("geometric", "linear", "manual")),
            "replicas": Parameter("线性或几何阶梯副本数", int, default=4, minimum=2, maximum=128),
            "low_K": Parameter("最低温度", float, "K", default=300.0, minimum=1, maximum=5000),
            "high_K": Parameter("最高温度", float, "K", default=360.0, minimum=1, maximum=5000),
            "target_K": Parameter("目标分析温度", float, "K", default=300.0, minimum=1, maximum=5000),
            "temperatures_K": Parameter("手动温度序列", list, "K", default=[])},
           DataType.REPLICA_EXCHANGE, checkpoint_resume=True, validation_status="mpi_smoke"),
    Method("h_remd", "哈密顿量副本交换 · H-REMD", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / external MPI", ("grompp", "mdrun"), {**_MPI_INPUTS, **_ALCHEMICAL_INPUTS},
           {**_FEP_PARAMETERS, **_MPI_PARAMETERS,
            "target_state": Parameter("目标分析 λ 槽（起始编号 0）", int, default=0, minimum=0, maximum=63)},
           DataType.LAMBDA_SAMPLING, (Category.FREE_ENERGY,), checkpoint_resume=True, validation_status="mpi_smoke"),
    Method("rest2", "溶质回火副本交换 · REST2", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS MPI / PLUMED HREX", ("grompp", "mdrun"),
           {**_MPI_INPUTS, "plumed_kernel": _PLUMED_INPUTS["plumed_kernel"]},
           {**_DYNAMICS, **_MPI_PARAMETERS, "seed": _SEED, "temperature_K": _TEMPERATURE,
            "hot_group": Parameter("回火的 NDX 原子组", str),
            "hot_scope": Parameter("热区范围", str, default="whole_molecules", choices=("whole_molecules", "local_atoms"),
                                   hint="局部原子模式需要 HREX 缩放梯度与显式热区键合参数。"),
            "scale": Parameter("双副本模式的回火缩放因子", float, default=.8, minimum=.01, maximum=.9999),
            "scales": Parameter("HREX 多副本缩放梯度", list, default=[],
                                hint="留空使用 GROMACS 双副本模式。多副本需 PLUMED 补丁，例如 [1, 0.85, 0.7]。")},
           DataType.REST2_RUN, checkpoint_resume=True, validation_status="mpi_smoke"),
    Method("reus", "距离窗口副本交换 · REUS", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS / external MPI", ("grompp", "mdrun"), _MPI_INPUTS,
           {**_PULL_PARAMETERS, **_MPI_PARAMETERS, "temperature_K": _TEMPERATURE, "seed": _SEED,
            "centers_nm": Parameter("距离窗口中心列表", list, "nm",
                                    hint="输入从小到大的中心数组，所有窗口共用相同力常数。")},
           DataType.REUS_RUN, (Category.FREE_ENERGY,), checkpoint_resume=True, validation_status="mpi_smoke"),
    Method("reus_mbar", "REUS 距离自由能 · MBAR", Category.FREE_ENERGY, Execution.ESTIMATION, "SciPy", (),
           {"sampling": Input("已有 REUS 采样清单", DataType.REUS_RUN, (".json",))},
           {**_ANALYSIS_TIME, "min_overlap": _OVERLAP, "stride_frames": _STRIDE,
            "bins": Parameter("直方图分箱", int, default=30, minimum=2, maximum=10000)},
           DataType.PMF, validation_status="mpi_smoke"),
    Method("smd", "导向分子动力学 · SMD", Category.PATH, Execution.SAMPLING, "GROMACS",
           ("grompp", "mdrun"),
           {**_PULL_INPUTS, "structure": Input("起始坐标", DataType.STRUCTURE, (".gro", ".pdb"))},
           {**_PULL_PARAMETERS,
            "offset_nm": Parameter("相对于起始距离的偏移", float, "nm", default=0.0, native="pull-coord1-init"),
            "rate_nm_ps": Parameter("拉伸速率", float, "nm/ps", native="pull-coord1-rate")},
           DataType.SMD, (Category.SIMULATION,), checkpoint_resume=True, validation_status="native_smoke"),
    Method("umbrella", "静态距离伞形采样 · Umbrella Sampling", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS", ("grompp", "mdrun"),
           {**_PULL_INPUTS, "path": Input("已登记 SMD 路径", DataType.SMD, (".json",), required=False)},
           {**_PULL_PARAMETERS,
            "windows": Parameter("窗口列表（显式结构或从 SMD 提取）", list,
                                 native="pull-coord1-init, pull-coord1-k, grompp -c"),
            "parallel_windows": Parameter("本机同时运行的窗口数", int, default=1, minimum=1, maximum=32,
                                          hint="并行仅使用 CPU。总线程数为并行窗口数乘以每窗口线程数。"),
            "seed": Parameter("窗口独立随机种子的根种子", int, default=1729, minimum=1, maximum=2**31-1,
                              native="gen-seed, ld-seed"),
            "equilibration_steps": Parameter("每窗口平衡步数", int, "step", default=0, minimum=0,
                                            maximum=2**31-1, native="nsteps"),
            "selection_tolerance_nm": Parameter("路径取帧距离容差", float, "nm", default=0.05, minimum=1e-9,
                                                native="trjconv -dump")},
           DataType.WINDOWS, checkpoint_resume=True, validation_status="native_smoke"),
    Method("umbrella_extend", "独立延长伞形窗口 · Extend Umbrella Window", Category.SIMULATION,
           Execution.SAMPLING, "GROMACS", ("convert-tpr", "mdrun", "trjconv"),
           {"windows": Input("已完成的原生伞形采样", DataType.WINDOWS, (".json",))},
           {"window_index": Parameter("源窗口编号（从 1 开始）", int, default=1, minimum=1, maximum=250),
            "additional_steps": Parameter("额外生产采样步数", int, "step", minimum=1, maximum=2**31-1,
                                          native="convert-tpr -nsteps"),
            **{key: _DYNAMICS[key] for key in ("threads", "gpu", "checkpoint_minutes")}},
           DataType.WINDOWS, checkpoint_resume=True, validation_status="native_smoke"),
    Method("awh", "加速权重直方图 · AWH 距离采样", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS", ("grompp", "mdrun"),
           {**_PULL_INPUTS, "structure": _COORDINATE_STRUCTURE},
           {**_PULL_PARAMETERS, "seed": _SEED,
            "range_min_nm": Parameter("采样距离下界", float, "nm", minimum=0, native="awh1-dim1-start"),
            "range_max_nm": Parameter("采样距离上界", float, "nm", minimum=1e-9, native="awh1-dim1-end"),
            "diffusion_nm2_ps": Parameter("初始扩散估计", float, "nm²/ps", minimum=1e-12,
                                         native="awh1-dim1-diffusion"),
            "initial_error_kj_mol": Parameter("初始 PMF 误差估计", float, "kJ/mol", default=10.0,
                                             minimum=1e-9, native="awh1-error-init"),
            "sample_stride": Parameter("AWH 采样间隔", int, "step", default=10, minimum=1,
                                       native="awh-nstsample"),
            "samples_per_update": Parameter("每次偏置更新的采样数", int, default=10, minimum=1,
                                            native="awh-nsamples-update"),
            "bias_output_stride": Parameter("偏置输出间隔", int, "step", default=1000, minimum=1,
                                            native="awh-nstout")},
           DataType.AWH_RUN, (Category.FREE_ENERGY,), checkpoint_resume=True, validation_status="native_smoke"),
    Method("awh_pmf", "提取 AWH 自由能 · AWH PMF", Category.FREE_ENERGY, Execution.ESTIMATION,
           "GROMACS", ("awh",), {"sampling": Input("AWH 采样结果清单", DataType.AWH_RUN, (".json",))},
           {**_ANALYSIS_TIME, "skip": Parameter("每次曲线提取之间跳过的记录数", int, default=0,
                                               minimum=0, native="awh -skip")},
           DataType.PMF, validation_status="native_smoke"),
    Method("umbrella_mbar", "一维伞形 PMF · MBAR", Category.FREE_ENERGY, Execution.ESTIMATION,
           "SciPy / GROMACS", ("dump",),
           {"windows": Input("窗口 TPR/拉伸坐标清单", DataType.WINDOWS, (".json",))},
           {**_ANALYSIS_TIME, "temperature_K": _TEMPERATURE, "min_overlap": _OVERLAP,
            "stride_frames": _STRIDE,
            "bins": Parameter("直方图分箱", int, default=30, minimum=2, maximum=10000)},
           DataType.PMF, validation_status="analytical_reference"),
    Method("hybrid_topology", "固定骨架 A/B 拓扑 · Alchemical Hybrid Topology", Category.PREPARATION,
           Execution.TRAJECTORY, "Python / GROMACS TOP", (),
           {"state_a": Input("端态 A 展开 TOP", DataType.TOPOLOGY, (".top",)),
            "state_b": Input("端态 B 展开 TOP", DataType.TOPOLOGY, (".top",))},
           {"molecule_a": Parameter("A 的配体 moleculetype", str), "molecule_b": Parameter("B 的配体 moleculetype", str),
            "allow_charge_change": Parameter("净电荷变化已核对修正方案", bool, default=False)},
           DataType.ALCHEMICAL_TOPOLOGY, validation_status="native_smoke"),
    Method("terminal_topology", "增减末端原子的 A/B 拓扑 · Terminal Atom Hybrid", Category.PREPARATION,
           Execution.TRAJECTORY, "GROMACS A/B TOP", (),
           {"state_a": Input("端态 A 展开 TOP", DataType.TOPOLOGY, (".top",)),
            "state_b": Input("端态 B 展开 TOP", DataType.TOPOLOGY, (".top",)),
            "structure_a": Input("端态 A 的完整 GRO", DataType.STRUCTURE, (".gro",)),
            "structure_b": Input("端态 B 的完整 GRO", DataType.STRUCTURE, (".gro",))},
           {"molecule_a": Parameter("A 的配体 moleculetype", str), "molecule_b": Parameter("B 的配体 moleculetype", str),
            "endpoints_reviewed": Parameter("已核对共同骨架、周期像与坐标系", bool, default=False)},
           DataType.ALCHEMICAL_TOPOLOGY, validation_status="native_smoke"),
    Method("boresch_topology", "Boresch 约束拓扑 · ABFE Restraints", Category.PREPARATION, Execution.TRAJECTORY,
           "GROMACS TOP / NumPy", (), {"topology": _PULL_INPUTS["topology"], "structure": _POTENTIAL_PATH_INPUTS["structure"],
                                       "index": Input("自动选锚点的候选原子组", DataType.INDEX, (".ndx",), required=False)},
           {"ligand_molecule": Parameter("配体 moleculetype", str),
            "anchor_mode": Parameter("锚点选择方式", str, default="manual", choices=("manual", "covalent_geometry")),
            "receptor_atoms": Parameter("三个有序受体锚点 [p1, p2, p3]", list, default=[]),
            "ligand_atoms": Parameter("三个有序配体锚点 [l1, l2, l3]", list, default=[]),
            "receptor_group": Parameter("自动选点的受体候选组", str, default="Receptor"),
            "ligand_group": Parameter("自动选点的配体候选组", str, default="Ligand"),
            "anchor_distance_min_nm": Parameter("自动选点的跨分子距离下限", float, "nm", default=.25, minimum=.001),
            "anchor_distance_max_nm": Parameter("自动选点的跨分子距离上限", float, "nm", default=.8, minimum=.001),
            "anchors_reviewed": Parameter("已核对锚点映射、周期像和稳定性", bool, default=False), **_BORESCH_CONSTANTS},
           DataType.BORESCH_TOPOLOGY, validation_status="native_smoke"),
    Method("fep_sampling", "炼金 λ 采样 · FEP", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS", ("grompp", "mdrun"), {**_ALCHEMICAL_INPUTS, "boresch": _BORESCH_INPUT},
           _FEP_PARAMETERS,
           DataType.LAMBDA_SAMPLING, (Category.FREE_ENERGY,), checkpoint_resume=True,
           validation_status="native_smoke"),
    Method("abfe_decouple", "配体自动去耦合采样 · ABFE Decoupling", Category.SIMULATION, Execution.SAMPLING,
           "GROMACS couple-moltype", ("grompp", "mdrun"),
           {key: value for key, value in {**_ALCHEMICAL_INPUTS, "boresch": _BORESCH_INPUT}.items() if key != "hybrid"},
           {**_FEP_PARAMETERS, "decouple_molecule": Parameter("唯一待去耦合的配体 moleculetype", str, native="couple-moltype"),
            "sc_alpha": Parameter("VdW 软核 α", float, default=.5, minimum=1e-9, maximum=100, native="sc-alpha"),
            "allow_charge_change": Parameter("有净电荷变化时已核对修正方案", bool, default=False)},
           DataType.LAMBDA_SAMPLING, (Category.FREE_ENERGY,), checkpoint_resume=True, validation_status="native_smoke"),
    Method("bar", "双态 Bennett 接受率 · BAR", Category.FREE_ENERGY, Execution.ESTIMATION,
           "SciPy", (), _MATRIX, _REWEIGHT, DataType.ALCHEMICAL_ESTIMATE,
           validation_status="analytical_reference"),
    Method("mbar", "多态 Bennett 接受率 · MBAR", Category.FREE_ENERGY, Execution.ESTIMATION,
           "SciPy", (), _MATRIX,
           {**_REWEIGHT, "states": Parameter("炼金状态数", int, minimum=2, maximum=250)},
           DataType.ALCHEMICAL_ESTIMATE, validation_status="analytical_reference"),
    Method("ti", "热力学积分 · TI", Category.FREE_ENERGY, Execution.ESTIMATION,
           "NumPy", (), {"derivatives": Input("λ 导数序列（CSV，kJ/mol）", DataType.LAMBDA_DERIVATIVES,
                                             (".csv",), required=False), "sampling": _LAMBDA_SAMPLING_INPUT},
           {**_ALCHEMICAL_TIME, "blocks": Parameter("每状态统计块数", int, default=5, minimum=2, maximum=1000),
            "temperature_K": Parameter("外部 TI 数据的采样温度（0 为未声明）", float, "K", default=0.0,
                                       minimum=0, maximum=5000)},
           DataType.ALCHEMICAL_ESTIMATE, validation_status="analytical_reference"),
    Method("rbfe_cycle", "相对结合自由能循环 · RBFE", Category.FREE_ENERGY, Execution.ESTIMATION, "SciPy", (),
           {"complex": _BOUND_COMPLEX, "solution": _FREE_SOLUTION}, _BINDING, DataType.BINDING_ESTIMATE,
           validation_status="analytical_reference"),
    Method("abfe_cycle", "双去耦合结合循环 · ABFE", Category.FREE_ENERGY, Execution.ESTIMATION, "SciPy", (),
           {"solvent_decouple": _FREE_SOLUTION, "bound_decouple": _BOUND_COMPLEX,
            "bound_attach": Input("耦合态复合物施加约束分支", DataType.ALCHEMICAL_ESTIMATE, (".json",))},
           {**_BINDING,
            "concentration_M": Parameter("标准态浓度", float, "mol/L", default=1.0, minimum=1e-12, maximum=100),
            "distance_nm": Parameter("Boresch 距离中心", float, "nm", minimum=1e-6, maximum=100),
            "angle_1_deg": Parameter("Boresch 夹角 1 中心", float, "deg", minimum=0.001, maximum=179.999),
            "angle_2_deg": Parameter("Boresch 夹角 2 中心", float, "deg", minimum=0.001, maximum=179.999),
            **_BORESCH_CONSTANTS},
           DataType.BINDING_ESTIMATE, validation_status="analytical_reference"),
    Method("rbfe_closure", "相对结合自由能闭合检验 · Cycle Closure", Category.FREE_ENERGY,
           Execution.ESTIMATION, "Python", (),
           {"edge_ab": _RBFE_EDGE, "edge_bc": _RBFE_EDGE, "edge_ca": _RBFE_EDGE},
           {f"ligand_{name}": Parameter(f"闭合回路配体 {name.upper()} 的 ID", str) for name in "abc"},
           DataType.CYCLE_CLOSURE, validation_status="analytical_reference"),
    Method("wham", "一维伞形 PMF · GROMACS WHAM", Category.FREE_ENERGY, Execution.ESTIMATION,
           "GROMACS", ("dump", "wham"),
           {"windows": Input("窗口 TPR/拉伸坐标清单", DataType.WINDOWS, (".json",))},
           {"temperature_K": Parameter("所有窗口的共同参考温度", float, "K", minimum=1e-6, native="-temp"),
            "begin_ps": Parameter("分析起点", float, "ps", default=0.0, minimum=0, native="-b"),
            "end_ps": Parameter("分析终点", float, "ps", default=1e20, minimum=0, native="-e"),
            "bins": Parameter("直方图分箱", int, default=100, minimum=2, maximum=10000, native="-bins"),
            "bootstrap": Parameter("直方图 Bootstrap 重复数", int, default=0, minimum=0,
                                   maximum=10000, native="-nBootstrap"),
            "seed": Parameter("Bootstrap 随机种子", int, default=1729, minimum=1, maximum=2**31-1,
                              native="-bs-seed"),
            "autocorrelation": Parameter("估计窗口自相关并加权", bool, default=False, native="-ac"),
            "min_overlap": Parameter("相邻窗口归一化重叠下限", float, default=0.01, minimum=1e-9, maximum=1.0)},
           DataType.PMF, validation_status="native_smoke"),
    Method("exchange_report", "副本交换诊断图 · Replica Exchange Report", Category.REPORT,
           Execution.VISUALIZATION, "Matplotlib", (),
           _EXCHANGE_INPUTS,
           {"title": Parameter("图题", str, default="Replica exchange diagnostics"),
            "max_walkers": Parameter("最多绘制的副本数", int, default=8, minimum=1, maximum=64),
            "dpi": Parameter("PNG 分辨率", int, "dpi", default=180, minimum=72, maximum=600)},
           DataType.EXCHANGE_REPORT, validation_status="mpi_smoke"),
    Method("exchange_demux", "副本轨迹解复用 · Replica Demultiplexing", Category.TRAJECTORY,
           Execution.TRAJECTORY, "Python / GROMACS XTC", (), _EXCHANGE_INPUTS, {},
           DataType.WALKER_TRAJECTORIES, validation_status="mpi_smoke"),
    Method("exchange_energy", "温度副本势能重叠 · T-REMD Energy Overlap", Category.STATISTICS,
           Execution.TRAJECTORY, "GROMACS / NumPy", ("energy",),
           {"temperature": Input("已有 T-REMD 结果", DataType.REPLICA_EXCHANGE, (".json",))},
           {**_ANALYSIS_TIME, "bins": Parameter("共同能量区间的分箱数", int, default=30, minimum=2, maximum=1000)},
           DataType.EXCHANGE_ENERGY, validation_status="mpi_smoke"),
    Method("hamiltonian_overlap", "相邻哈密顿量重叠 · H-REMD / REUS", Category.STATISTICS,
           Execution.TRAJECTORY, "GROMACS DHDL / NumPy", (),
           {key: _EXCHANGE_INPUTS[key] for key in ("hamiltonian", "umbrella")},
           {**_ANALYSIS_TIME, "bins": Parameter("各相邻槽共用分箱数", int, default=30, minimum=2, maximum=1000)},
           DataType.HAMILTONIAN_OVERLAP, validation_status="mpi_smoke"),
    Method("pmf_plot", "PMF 图表 · PMF Plot", Category.REPORT, Execution.VISUALIZATION,
           "Matplotlib", (),
           {"pmf": Input("带重构来源的 PMF 结果", DataType.PMF, (".json",))},
           {"title": Parameter("图题", str, default="Potential of mean force"),
            "color": Parameter("曲线颜色", str, default="#175a77"),
            "dpi": Parameter("PNG 分辨率", int, "dpi", default=200, minimum=72, maximum=600)},
           DataType.REPORT, validation_status="native_smoke"),
)})
