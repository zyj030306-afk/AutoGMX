"""Turn a raw workflow failure into an actionable, categorized diagnosis.

The workflow already stops cleanly and never fabricates results.  This module
adds a human-facing layer on top: it matches an error message against common
GROMACS/AutoGMX failure patterns and emits the likely cause plus a concrete fix,
and it writes a ``reports/error_report.md`` (with the last failing gmx command's
output) so a user can quickly correct inputs or configuration and re-run.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

_GMX_REPORT_EXECUTABLE = (
    r"(?:gmx(?:_mpi)?(?:\.exe)?|"
    r"[^\s\"'<>|]+[\\/]gmx(?:_mpi)?(?:\.exe)?|"
    r"'(?:[^'\r\n]*[\\/])?gmx(?:_mpi)?(?:\.exe)?'|"
    r'"(?:[^"\r\n]*[\\/])?gmx(?:_mpi)?(?:\.exe)?")'
)
_MPI_REPORT_EXECUTABLE = (
    r"(?:mpi(?:run|exec)(?:\.exe)?|"
    r"[^\s\"'<>|]+[\\/]mpi(?:run|exec)(?:\.exe)?|"
    r"'(?:[^'\r\n]*[\\/])?mpi(?:run|exec)(?:\.exe)?'|"
    r'"(?:[^"\r\n]*[\\/])?mpi(?:run|exec)(?:\.exe)?")'
)
_MDRUN_COMMAND_EVIDENCE = (
    r"(?:^|\r?\n)[ \t]*Command\s+failed(?:[ \t]*\([^\r\n)]*\))?[ \t]*:[ \t]*"
    + r"(?:"
    + _MPI_REPORT_EXECUTABLE
    + r"[ \t]+(?:-np|-n)[ \t]+[1-9]\d*[ \t]+)?"
    + _GMX_REPORT_EXECUTABLE
    + r"[ \t]+mdrun(?=[ \t\r\n]|$)"
)

# (pattern, cause, suggestion) - ordered from most specific to most general.
_RULES: list[tuple[str, str, str]] = [
    (r"(?:MCPB\.py|MCPB).*(?:missing|not found|未找到|缺少)|"
     r"(?:ParmEd|parmed).*(?:missing|not found|未找到|缺少)",
     "MCPB.py 金属中心工具链不完整",
     "在 AutoGMX 的 AmberTools 环境中同时检查 MCPB.py 与 ParmEd；环境检查通过后从该 heme 路线断点继续，不要用 ACPYPE/GAFF 代替铁中心参数。"),
    (r"Configured Gaussian executable is missing|Gaussian.*(?:not authorized|license|授权)|"
     r"formchk is required",
     "MCPB.py 的授权 QM 程序或 formchk 不可用",
     "选择本机已授权的 Gaussian 及同一安装中的 formchk，或改用手动 QM 导入；AutoGMX 不下载、不绕过商业许可证。"),
    (r"QM output did not pass|QM.*(?:nonconver|failed|未收敛)|Normal termination|"
     r"Hessian.*(?:missing|failed|缺少)",
     "MCPB.py 所需 QM 优化、Hessian 或电荷结果未通过",
     "在路线工作区检查 small_opt/small_fc/large_mk 的日志、formatted checkpoint、收敛状态及输入/输出电荷和多重度；修正失败任务后原目录续跑。"),
    (r"QM/MM base MM topology|base topology.*(?:missing|not available)|"
     r"requires a verified base MM topology",
     "QM/MM 缺少已验证的基础 MM 拓扑",
     "先完成精确 heme 模板或 MCPB.py 全体系路线，或导入审定且相互匹配的完整 .top/.gro；不能直接对裸铁卟啉启动 QM/MM。"),
    (r"(?:disables CP2K|CP2K.*(?:not linked|unsupported|smoke.*fail|冒烟.*失败))",
     "当前 GROMACS 未提供可验证的 CP2K QM/MM 接口",
     "选择以 CP2K 8.1+ 构建并启用 GMX_CP2K 的 GROMACS；版本字段未知时让 AutoGMX 完成单点和 10 步冒烟测试，失败时保留路线日志。"),
    (r"Legacy QM/MM bundle points production at the 10-step smoke test",
     "旧 QM/MM 路线错误地把冒烟 TPR 当成正式生产输入",
     "重新运行 heme post-system 准备；新版会按项目时长和步长生成独立 production.mdp/production.tpr，已有冒烟结果不会被当作正式轨迹。"),
    (r"cannot yet be safely merged with.*(?:ordinary ligand|explicit buffer|solution component)|"
     r"will not silently omit",
     "MCPB 完整体系尚不能安全合并额外溶质或显式缓冲液",
     "导入一个已审定、包含全部溶质的预组装完整拓扑，或暂时移除列出的额外组分；AutoGMX 会保护性停止而不会静默漏掉配体、缓冲液或共溶剂。"),
    # --- Ordinary ligand chemical state (kept ahead of the QM/MCPB rule) ----
    # An ordinary ACPYPE ligand failure must never be answered with Fe/MCPB
    # advice (V4 spec sections 49-51).  Listing these first also guarantees a
    # plain ligand parity/state error is not captured by the QM rule below.
    (r"MANUAL_CHARGE_DISAGREES_WITH_CANDIDATE_GRAPH",
     "人工指定的形式净电荷与结构感知结果不一致",
     "该配体的 Open Babel/RDKit 候选结构与手工填写的净电荷不符。请改回自动识别，"
     "或修正输入的质子化/键级与净电荷后重试；AutoGMX 不会用其中一个静默覆盖另一个。"),
    (r"ELECTRON_MULTIPLICITY_PARITY_MISMATCH",
     "配体电子数与多重度不匹配（普通 GAFF2/ACPYPE 路线）",
     "电子数为偶数才能使用单重态多重度 1。请依次检查：配体质子化状态、形式净电荷、"
     "显式氢数量、目标 pH 以及候选化学状态；不要用修改 pdb2gmx 质子化的方式掩盖电荷错误。"),
    (r"OPEN_SHELL_CANDIDATE|ODD_ELECTRON_COUNT|OPEN_SHELL_REQUIRES_EXPERT_REVIEW",
     "候选配体为开壳层（奇数电子或编码自由基），标准自动路线不予批准",
     "AutoGMX 的标准配体路线只批准闭壳层（偶数电子、无编码自由基、多重度 1）。"
     "请先核对质子化状态与是否缺少显式氢，再决定是否改用专家路线；"
     "AutoGMX 不会把奇数电子配体自动设为多重度 2 后继续运行 ACPYPE。"),
    (r"STATE_CONTINUITY_FAIL|LIGAND_TOPOLOGY_CHARGE_MISMATCH",
     "配体拓扑电荷与已解析化学状态不一致",
     "ACPYPE 生成的 ITP [ atoms ] 电荷总和与所选化学状态不同。请确认参数缓存是否来自旧状态、"
     "输入结构是否存在错误的质子化或键级，并重新生成本配体参数；不要直接继续构建体系。"),
    (r"POST_NORMALIZATION_CHEMICAL_STATE_MISMATCH",
     "归一化后送往 ACPYPE 的 MOL2 与所选化学状态不一致",
     "Open Babel 归一化改变了原子组成（例如少加或多加氢）。请检查输入结构的显式氢、"
     "目标 pH 与质子化设置，修正后重新参数化该配体。"),
    (r"LIGAND_STATE_CANDIDATE_MISSING|CANONICAL_GRAPH_PARSE_FAILED|"
     r"CANONICAL_GRAPH_SANITIZATION_FAILED|EXPLICIT_HYDROGEN_STATE_REQUIRED|"
     r"MOLECULAR_STATE_UNRESOLVED|MULTIPLICITY_UNRESOLVED",
     "配体化学状态无法解析为可信的规范结构",
     "请提供键级与显式氢正确的输入（SDF/MOL2/SMILES），或修正该配体的质子化状态；"
     "AutoGMX 不会用 MOL2 部分电荷求和冒充形式净电荷。"),
    (r"LIGAND_STATE_RDKIT_UNAVAILABLE|LIGAND_STATE_MODE_UNSUPPORTED",
     "配体化学状态解析所需的 RDKit 或模式不可用",
     "自动配体化学状态解析需要 RDKit；请使用 AutoGMX 自带的 Python 环境（conda-forge rdkit），"
     "或把该配体改为导入已审定参数。不要只在开发机临时安装后继续使用发行包。"),
    # --- QM / MCPB context only (V4 spec section 50) ------------------------
    (r"(?=[\s\S]*(?:charge[\s\S]{0,40}multiplicity|multiplicity[\s\S]{0,40}charge|"
     r"电荷[\s\S]{0,40}多重度|多重度[\s\S]{0,40}电荷))"
     r"(?=[\s\S]*(?:MCPB|QM/MM|\bQM\b|qm_charge|qm_multiplicity|氧化态|自旋态|heme|血红素))",
     "QM 电荷或自旋多重度与已确认化学状态冲突",
     "逐个核对 Fe 氧化态、轴向配体质子化、QM 区总电荷和多重度；输入与 QM 输出必须一致后才能续跑。"),
    (r"PBC condition treatment does not work together with rotational fit|"
     r"run trjconv in a second step|(?:-pbc\s+nojump[\s\S]{0,160}-fit\s+rot\+trans|"
     r"-fit\s+rot\+trans[\s\S]{0,160}-pbc\s+nojump)",
     "轨迹 PBC 处理与旋转拟合被错误地合并在同一次 trjconv",
     "GROMACS 2024/2025 要求先单独执行 -pbc nojump，再对其输出执行 -fit rot+trans。"
     "AutoGMX 0.5.24 已拆分这两步；升级后重新点击续跑即可，原始轨迹不会被覆盖。"),
    (r"force field is not installed|Selected GROMACS force field|solvent coordinate box is missing|GMXLIB",
     "所选力场或水盒未安装在本机 GROMACS 数据目录",
     "确认目标 *.ff（如 charmm36-jul2022.ff）与水盒（spc216.gro / tip4p.gro）真实存在，不要用其他版本替代；`gmx pdb2gmx -h` 可查看本机可用力场。"),
    (r"lacks topology parameters|reviewed ITP|ITP file is missing|selected ligand lacks",
     "配体缺少可用的拓扑参数",
     "提供经审定的 ITP/GRO（拓扑需要时加 PRM），或在 AMBER 力场下装好 obabel/acpype/antechamber 走自动 ACPYPE 路线；也可点“自动查找配体参数”在输入目录中搜索。"),
    (r"globally unique \[ moleculetype \] names|duplicate name\(s\)",
     "多个已选组分的 ITP 使用了相同的 GROMACS molecule type 名称",
     "升级到 AutoGMX 0.5.52 后从断点继续；新版只在项目暂存副本中按组件顺序规范为 L01、L02……，不会修改原始 ITP。若仍出现冲突，请检查 reports/ligand_parameterization.json 中的来源名和最终名。"),
    (r"[Ii]ncompatible force|force[- ]?field family|must match the system force|parameter family|贴标签|跨家族",
     "配体与蛋白力场家族不一致",
     "配体家族必须与蛋白力场一致：AMBER↔GAFF、CHARMM↔CGenFF、OPLS↔LigParGen、GROMOS↔ATB；不要跨家族混用。"),
    (r"WSL 后端|wsl --install|wsl --set-version|WSL 发行版|WSL2|WSL1",
     "Windows 的 WSL2 配体后端未就绪",
     "Windows 上 ACPYPE/AmberTools 在 WSL2 运行。未装 WSL：`wsl --install -d Ubuntu`；为 WSL1：`wsl --set-version <发行版> 2`；在 WSL 内 conda 环境装 ambertools/acpype/openbabel 后重试，或把 execution.ligand_backend 设为 windows 走导入路线。"),
    (r"StopIteration|setResNameCheckCoords|empty MOL2|no @<TRIPOS>ATOM|UNL.*(?:placeholder|占位符|未知配体)|不含原子坐标|atoms but no bonds",
     "配体结构为空、缺少键级或使用了 RCSB 未知配体占位符",
     "UNL 不是可参数化的真实 CCD 结构。点击“反向识别并生成当前配体的 GROMACS 参数”可直接使用所选对接构象；也可提供真实 CCD 代码或带键级的 SDF/MOL2/SMILES，并确认净电荷。"),
    (r"does not match selected|heavy elements|HETATM.*(?:record type|记录类型)|多个配体代码",
     "RCSB 候选与当前配体身份不一致，或把 PDB 记录类型当成了配体代码",
     "HETATM 是坐标记录类型；真正的残基名在 PDB 第 18-20 列。RCSB 候选只有在重元素组成与当前配体一致时才可用，否则请直接参数化当前选中构象。"),
    (r"Molecular-ion insertion requires environment\.solution\.(?:itp|gro)",
     "分子离子被按手动导入参数路线检查",
     "若选择自动 ACPYPE，请确认 environment.solution.parameterization 为 acpype 且填写 SMILES；新版会自动生成 ITP/GRO。只有 import 路线才应预先提供审定的 ITP/GRO。"),
    (r"(?:exit\s+3221225786|0xC000013A|STATUS_CONTROL_C_EXIT)",
     "WSL/ACPYPE 任务被 Ctrl+C、关闭窗口或外部操作终止",
     "该状态不是 CUDA 失败。配体参数化主要使用 CPU，期间不要关闭 AutoGMX、WSL 或相关控制台，也不要点击取消；重新运行会保留诊断并可复用已完成缓存。"),
    (r"ACPYPE FAILED|Antechamber.*failed|antechamber.*error",
     "ACPYPE/Antechamber 无法为该配体建立 GAFF2 参数",
     "检查输入是否含真实原子和键级、是否只有一个分子、质子化/互变异构体及净电荷是否正确；优先使用 SDF/MOL2/SMILES，必要时导入经审定参数。"),
    (r"missing command|missing executable|需要安装|(?:obabel|acpype|antechamber).*(?:not found|missing|未找到|缺少)",
     "自动参数化所需命令缺失",
     "自动 ACPYPE 需同时有 obabel、acpype、antechamber（AmberTools）；原生 Windows 会自动改在 WSL2 中调用，请确保 WSL 内已安装，或改走“导入已审定参数”。"),
    (r"non-?integral|not.*integral|integral topology charge|total charge",
     "拓扑净电荷不是整数或与设定不符",
     "复核配体质子化/互变异构体与净电荷；自动路线用正确的净电荷，导入 ITP 时检查 [atoms] 电荷列求和是否为整数。"),
    (rf"\A(?=[\s\S]*{_MDRUN_COMMAND_EVIDENCE})(?=[\s\S]*(?:"
     r"\bcufft_exec_failed\b|"
     r"\bcufft\b(?:(?!\n\s*\n)[\s\S]){0,200}?\berror\s+code\s*(?::|=)?\s*6\b|"
     r"(?=[\s\S]*\bcufft(?:\b|_))"
     r"(?=[\s\S]*\br2c\s+(?:execution\s+fail(?:ed|ure)|transform\s+failed)\b)))",
     "GPU PME 的 cuFFT 执行失败",
      "有有效 .cpt 时从检查点继续；AutoGMX 0.6.09 会先显式关闭 CUDA Graphs，"
      "同类错误持续时改用 GPU 非键计算与 CPU PME/更新。全新启动且尚无任何 mdrun 输出时，"
      "程序会先归档失败产生的残留文件并安全地从头重试；若已有旧的部分输出而没有 .cpt，"
      "请点击“结束本次 MD／重新设置参数”，归档旧的 09_md 输出，关闭“正式/续跑 CUDA Graphs”，"
      "再从已验证的 NPT 复用并重新开始 MD。"),
    (r"LINCS|Particle coordinate is nan|\bnan\b|blowing up|1-4 interaction not",
     "模拟数值不稳定（LINCS / NaN / 体系爆炸）",
      "检查原子重叠、质子化、电荷、缺失参数、时间步与位置限制；先能量最小化再短 NVT，不要用 GPU 报错掩盖结构问题。"),
    (r"timestep above 2\.5 fs|mass repartitioning|mass-repartition-factor",
     "4 fs 积分步长缺少经过审查的氢质量重分配条件",
     "普通 constraints=h-bonds 不能单独证明 4 fs 安全。改回 2 fs，或在 GROMACS 2024+ 中显式使用 mass-repartition-factor（通常 3）并复核所选力场方案。"),
    (r"box\.distance_nm=.*smaller than|largest cutoff",
     "模拟盒边界小于生成 MDP 的最大非键截断",
     "增大溶质到盒边界距离；CHARMM 模板当前最大截断为 1.2 nm，其他内置模板为 1.0 nm。若研究需要更小盒，必须给出专家理由并人工检查周期镜像。"),
    (r"Production position restraints require|production.*position restraints",
     "生产期位置限制缺少明确科学依据",
     "默认只在 NVT/NPT 使用位置限制。不要为了让配体不移动而在生产期保留 POSRES；确有拉伸、参考态或专用协议时填写专家理由。"),
    (r"Maximum force .*required <=|Energy minimization did not reach|Quality control failed for em",
     "能量最小化未达到最大力质量要求",
     "检查严重原子重叠、配体/金属参数、质子化和拓扑连接；修正输入或采用经审查的分阶段最小化，不要直接进入 NVT。"),
    (r"NPT diagnostics did not identify|equilibration_report\.html",
     "NPT 后半段窗口仍显示温度、密度或体积均值漂移",
     "打开 equilibration_report.html 和 effective_sample_size.csv，检查每个重复并延长/修正平衡；不要仅凭完成固定时长或一条 RMSD 宣告平衡。"),
    (r"Cannot safely reconstruct the topology before solvation|topol_preion\.top|"
     r"Existing ionized outputs could not be validated|ion-stage outputs failed scientific validation",
     "旧项目缺少溶剂化/加离子阶段的拓扑快照",
     "不要删除或手动编辑旧 topol.top、ionized.gro 和 solvation 文件。升级到 AutoGMX 0.5.80 后"
     "继续原项目；新版会从已通过暂存重建校验的拓扑及现有坐标重建缺失快照，并在任何科学差异时保护性停止。"),
    (r"Untracked restrained EM outputs|Completed-stage integrity check failed for restrained EM",
     "旧项目的受限能量最小化输出缺少检查点标记，或已有标记与当前文件不一致",
     "升级到 AutoGMX 0.5.80 后继续原项目；若阶段输入与输出内容指纹完全一致，旧 marker 的全局配置哈希会留下审计记录后安全迁移。"
     "若仍报告完整性失败，说明阶段输入或输出内容真实变化；请保留目录，不要强制覆盖。"),
    (r"mdrun help does not expose both -cpi and -append",
     "GROMACS 布尔参数帮助格式被旧版 AutoGMX 误判",
     "GROMACS 将 append 显示为 -[no]append，但实际支持 -append。升级到 AutoGMX 0.5.81 后继续原项目；"
     "不要删除现有 .cpt，GROMACS 会用 checkpoint 内的输出校验和验证安全追加。"),
    (r"全部 GROMACS 性能测速组合均失败",
     "可选短测速错误地阻断了正式 MD",
     "升级到 AutoGMX 0.5.82 后继续原项目：已有生产期 .cpt 会直接跳过测速；"
     "新任务若有组合已启动但仅因短时超时未输出 Performance，会采用该安全组合继续。"
     "若全部组合都是 GROMACS fatal error，程序仍会停止并保留测速报告。"),
    (r"PME tuning was still active[\s\S]*reset(?:ting)? (?:mdrun )?counters|resethandler\.cpp",
     "测速过早重置计时器，打断了 GROMACS PME 自动调优",
     "升级到 AutoGMX 0.5.87；新版测速不再传入固定的 -resetstep 400，GPU PP/PME 候选可完成调优并输出 Performance。"
     "已有生产 .cpt 可安全停止后用 0.5.87 继续，项目配置中的 GPU 优先参数会重新用于 mdrun。"),
    (r"untracked|Refusing to overwrite|拒绝覆盖",
     "输出目录已存在未跟踪的旧结果",
     "为保护旧数据程序拒绝覆盖；请移开/备份旧目录，或用与原配置匹配的项目续跑。"),
    (r"was not detected|Executable not found|GROMACS was not detected|找不到.*gmx",
     "找不到 GROMACS 可执行文件",
     "同一 shell 先执行 `gmx --version`；source `<prefix>/install/activate-autogmx.sh`，或重新安装时加 --configure-path；MPI 构建用 gmx_mpi。"),
    (r"MODEL records|multiple .*model",
     "输入 PDB 含多个 MODEL/构象",
     "先抽取并复核唯一一个对接构象，再初始化项目。"),
    (r"single-residue|one single-residue|exactly one \[ moleculetype",
     "溶剂/离子的单分子拓扑不规范",
     "溶剂/分子离子的 GRO 必须只含一个（中性或整数电荷的）单残基分子，且原子名/顺序与 ITP 完全一致。"),
    (r"Protein/Receptor column|selectable protein|at least one component|必选",
     "没有选择受体蛋白/核酸",
     "在 Protein/Receptor 栏至少勾选一个蛋白或核酸组分。"),
    (r"(?:grompp[\s\S]{0,240}(?:failed|failure|fatal|error|exit\s*[1-9]|returncode[^0-9-]*-?[1-9])|"
     r"(?:failed|failure|fatal|error|exit\s*[1-9]|returncode[^0-9-]*-?[1-9])[\s\S]{0,240}grompp|"
     r"residue[^\n]*(?:not found|not in (?:the )?residue topology|topology database)|"
     r"position restraint[^\n]*(?:not found|mismatch|invalid|error)|"
     r"atomtype[^\n]*(?:not found|already defined|conflict|invalid)|"
     r"No default (?:Bond|Angle|Proper Dih|Improper Dih)|No such moleculetype|"
     r"Invalid order for directive|重复.*原子类型)",
     "grompp 预处理失败（残基 / 原子类型 / 参数问题）",
     "修复残基命名或缺失重原子、补齐非标准残基参数、去除重复/冲突 atomtype；不要用 -maxwarn 掩盖。看下方 gmx 命令输出定位具体行。"),
    (r"Output directory is not empty|目录.*非空|请选择空目录",
     "输出目录非空",
     "为保护结果请选择一个空的输出父目录；不要直接选已有轨迹/分析数据的目录。"),
]
_COMPILED = [(re.compile(pattern, re.I), cause, fix) for pattern, cause, fix in _RULES]

# Live GUI output contains successful JSON reports as well as errors.  Words
# such as "grompp", "missing heavy atoms" and "WSL2" legitimately occur in
# limitations/recommendations, so rule matching alone is not proof of failure.
# Keep this gate deliberately limited to unambiguous failure evidence.
_FAILURE_EVIDENCE = re.compile(
    r"Traceback|\b(?:Validation|Configuration|CommandExecution)Error\b|WorkflowBlocked|"
    r"\bFatal\s+error\b|\bError\s+in\s+user\s+input\b|"
    r"\bCommand\s+failed\b|\b(?:failed|failure|exception|timed\s+out)\b|"
    r'"returncode"\s*:\s*-?[1-9]\d*|\bexit(?:\s+code)?\s*[:=]?\s*-?[1-9]\d*|'
    r"\bLINCS\s+warning\b|Particle coordinate is nan|"
    r"失败|错误|异常|超时|退出码\s*-?[1-9]\d*",
    re.I,
)


def diagnose(
    message: str,
    *,
    include_fallback: bool = True,
    require_failure_evidence: bool = False,
) -> list[dict[str, str]]:
    """Return de-duplicated {cause, suggestion} entries matching the message.

    With ``include_fallback=False`` only pattern matches are returned (possibly
    empty).  The live GUI additionally sets ``require_failure_evidence=True``
    because successful validation JSON can mention tools such as ``grompp`` in
    explanatory limitations without reporting a failed command.
    """
    text = str(message or "")
    if require_failure_evidence and not _FAILURE_EVIDENCE.search(text):
        return []
    matched: list[dict[str, str]] = []
    seen: set[str] = set()
    for pattern, cause, fix in _COMPILED:
        if pattern.search(text) and cause not in seen:
            seen.add(cause)
            matched.append({"cause": cause, "suggestion": fix})
    if not matched and include_fallback:
        matched.append({
            "cause": "未匹配到已知模式的错误",
            "suggestion": "请阅读下方完整错误信息，并查看 logs/commands.log 中最后一条 gmx 命令的输出定位问题。",
        })
    return matched


def last_failed_command(commands_log: Path) -> dict | None:
    """Return the last non-zero-return-code command record from commands.log."""
    path = Path(commands_log)
    if not path.is_file():
        return None
    failed: dict | None = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if int(record.get("returncode", 0)) != 0:
            failed = record
    return failed


def write_error_report(
    root: Path,
    *,
    stage: str,
    error_type: str,
    message: str,
    commands_log: Path | None = None,
    traceback_text: str | None = None,
) -> Path:
    """Write reports/error_report.md with the diagnosis and last gmx output."""
    root = Path(root)
    reports = root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    lines = [
        "# AutoGMX 错误报告",
        "",
        f"- 时间（UTC）：{datetime.now(timezone.utc).isoformat()}",
        f"- 阶段：{stage}",
        f"- 错误类型：{error_type}",
        "",
        "## 错误信息",
        "",
        "```",
        str(message).strip()[-4000:],
        "```",
        "",
    ]
    if traceback_text:
        lines += [
            "## Python Traceback",
            "",
            "```text",
            str(traceback_text).strip()[-12000:],
            "```",
            "",
        ]
    lines += ["## 可能原因与修改建议", ""]
    for index, item in enumerate(diagnose(message), 1):
        lines.append(f"{index}. **{item['cause']}**")
        lines.append(f"   - 建议：{item['suggestion']}")
        lines.append("")
    failed = last_failed_command(commands_log) if commands_log else None
    if failed:
        combined = (str(failed.get("stdout", "")) + "\n" + str(failed.get("stderr", ""))).strip()[-3000:]
        lines += [
            "## 最后一条失败的 GROMACS 命令",
            "",
            "```",
            " ".join(str(item) for item in failed.get("command", [])),
            "```",
            "",
            "```",
            combined or "(无输出)",
            "```",
            "",
        ]
    lines.append("> 修正配置或输入后重新运行同一命令；程序会依据 checkpoint 安全续跑未完成阶段。")
    path = reports / "error_report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
