# AutoGMX 分子动力学全流程详细操作手册（含实例）

适用版本：AutoGMX 0.5.90。本手册面向命令行与图形界面两种用法，逐步讲清楚从“安装/复用 GROMACS 2020+”到“预检 → 建盒 → 分级 EM → 独立升温/NVT/NPT → 多重复生产 MD → 逐重复分析 → 汇总报告”的完整流程。

0.5.90 在实时采样不足或 benchmark 失败时读取旧 MD/NPT/NVT 的 GROMACS `Performance`，使生产和续跑 ETA 数字常显并继续实时校准。0.5.89 的可拖拽布局、0.5.87 的生产/续跑 CUDA Graphs 持久化和安全门槛保持不变。

0.5.86 在确认 CUDA 构建时默认把 CUDA Graphs 加入 GPU-resident 短测候选。环境变量只对该候选和实测胜出的正式 mdrun 生效，不兼容或较慢时自动保持普通 CUDA 调度。

0.5.85 将性能目标分为单轨迹 ns/day 和多重复总 ns/day。显式测试 PP/PME/bonded/update 任务映射及 CPU 线程数；多重复并发仅在两个隔离短测的合计速度至少提升 5% 时采用。所有重复先完成 NPT，再进入最多两个并发的生产批次，文件和检查点互不共享。

0.5.84 为运行中的日志读取增加 Windows 文件锁容错。监控采样遇到一次 `Permission denied` 时沿用上一条有效进度、ETA 和 GPU 映射，下一秒自动重试；这不会停止或重启 mdrun。

0.5.83 删除导致 GROMACS 2025.1 `PME tuning was still active` fatal 的固定 `-resetstep 400`。短测速让 mdrun 正常完成并按 Performance 排名；日志解析同时显示 PP/PME/bonded/update 的实际 GPU/CPU 任务映射。

0.5.82 将自动性能测速改为优化而非关卡：已有生产 `.cpt` 时跳过；新阶段只有得到 Performance 才排名，若组合已经启动但短窗超时则以该组合回退，全部 fatal 时仍停止。新项目默认 1000 步/组。

0.5.81 修复 GROMACS 布尔帮助参数解析：`-[no]append` 现在正确映射为支持 `-append`，已有 `.cpt` 的阶段可用 `-cpi/-append` 继续；GROMACS 仍负责校验被追加文件的 checkpoint checksum。

0.5.80 将 checkpoint 的全局配置哈希改为可审计的跨版本迁移：只有该阶段已记录的输入指纹与当前输入完全一致、输出内容指纹也完全一致时才迁移。新版增加无关默认字段不会再阻断受限 EM；真实输入或输出变化仍停止。

0.5.79 在拓扑快照恢复基础上增加受限 EM 与普通 EM 完整旧输出认领。恢复须通过 mdrun 完成标记、当前质量检查和输入/输出指纹；缺少能量摘要时只从已有 EDR 重建。GRO 残基序号可由 GROMACS 合法重排，但原子顺序、残基/原子名称、坐标、盒矢量及动态分子数量仍须一致。

0.5.76 将根拓扑 `[ system ]` 的自由文本标题列为非科学显示字段，兼容 `Protein` 与 solvate 生成的 `Protein in water`；其他拓扑内容继续严格比较。

0.5.75 从首页继续旧项目后自动进入 MD“运行进度与日志”页；首页仍持有唯一续跑进程，MD 页复用同一项目的阶段/物理时间/ETA 与 CPU、内存、GPU、显存遥测，并把安全停止请求回传给该进程。

0.5.74 识别根 `topol.top` 的阶段：旧项目在 solvate/genion 后增加的 SOL、标准离子、分子离子和显式缓冲液 `[ molecules ]` 数量不再与参数化初始状态直接比较；蛋白、配体、include 和参数仍严格一致，最终数量由后续体系一致性检查验证。

0.5.73 将旧拓扑恢复改为科学语义比较：忽略生成器注释、空白、路径根、显示标签和等价数值写法，但严格比较 GROMACS section/token/参数、依赖关系及 GRO 原子、坐标和盒。真实差异记录在 `reports/topology_recovery_diff.json`。

0.5.72 修复多个 `component_*.pdb` 因旧版标题/备注文字不同而无法续跑的问题。程序忽略非科学描述行，但继续严格比较原子记录、坐标、TER 链边界和 CONECT 连接；结构内容改变仍会保护性停止。

0.5.71 将断点重续扩展到输入转换、拓扑依赖树、建系、全部 MD 阶段、逐重复分析、集合汇总和最终报告。首页既可直接选择 `config/project.yaml`，也可扫描一个上级目录并从全部项目中选择。恢复证据见 `reports/resume_recovery.json`；任何内容、配置、轨迹或拓扑不一致都会保留现场并停止。

0.5.70 修复旧项目续跑时 `01_structure` 被误判为未跟踪文件的问题：时间戳变化不会否定相同 SHA256；标记缺失时仅在临时重建输出逐字节一致后恢复检查点。未完成的 NPT/MD 继续使用同目录 `.cpt`，不会重做已通过阶段或覆盖不匹配文件。

0.5.69 中，显式缓冲液可在 AMBER 蛋白力场路线下自动调用 Open Babel + AmberTools/ACPYPE 生成固定质子化 GAFF2/AM1-BCC 候选参数。项目配置保存参数化方法、各形态 SMILES/电荷/比例；拓扑阶段生成 ITP/GRO 并写入 `reports/buffer_parameterization.json`。若环境缺失，项目预检会先触发统一环境检测/安装，而不是要求用户手工准备文件。自动生成参数必须与 `grompp`、电荷和结构质量门一起审查，不能当作实验验证。

> 若项目使用 ACPYPE 自动参数化配体、NH₄Cl 分子离子或有机共溶剂，图形界面会在保存配置后检查 WSL 配体工具链。缺失时可确认“一键安装并继续”；成功后自动续接同一个预检。导入现成拓扑和蛋白单独模拟不触发这项安装。

> 术语：物理模拟时间 ≠ 电脑运行时间。`1 ns` 指轨迹覆盖的分子物理时间（10⁻⁹ 秒），实际算完可能要数小时到数天。

---

## 0. 流程总览

AutoGMX 的主链与 GROMACS 官方典型流程一致：

```
pdb2gmx → editconf → [insert-molecules] → solvate → 显式离子计数/genion → 分级 EM → 每重复独立升温 → NVT → NPT/质量门 → 生产 MD → 逐重复分析 → 汇总报告
```

命令行对应的阶段命令：

```
init → validate → parameterize(可选) → prepare → run → analyze → report
                                                └────────── resume 一条龙 ──────────┘
```

| 阶段 | 命令 | 做什么 | 关键产物 |
|---|---|---|---|
| 初始化 | `init` | 识别组分、交互生成 `project.yaml` | `config/project.yaml` |
| 预检 | `validate` | 检查依赖、力场是否安装、组分角色、溶剂方案 | `reports/solvent_selection_report.md` |
| 仅拓扑（可选） | `parameterize` | 逐一生成所选组分的独立结构与非溶剂化拓扑，并记录拓扑净电荷、来源及模型不确定性 | `parameterization/run_XXX/` |
| 准备 | `prepare` | 结构清理、拓扑、建盒、加水、加离子 | `01_structure`…`05_ions`、`config/project_metadata.json` |
| 运行 | `run` | 分级 EM → heating → NVT → NPT → 生产 MD | `06_em`…`09_md` |
| 分析 | `analyze` | RMSD/RMSF/Rg/氢键/接触/SASA/PCA/FEL/DCCM/RDCM | `analysis/`、`plots/` |
| 报告 | `report` | 汇总 Markdown/HTML 报告；分析阶段另生成逐图 MD/HTML/PDF | `reports/final_report.html`、`analysis/report/MD_analysis_report.html` |

图形分析页另提供可选 VMD 完整轨迹会话。它使用独立的 `analysis/vmd_session/`，固定保留每个保存帧，不受 RMSD/PCA 的均匀分析抽样影响；默认执行 `whole/center → nojump → rot+trans fit`，也可直接打开原始 XTC/TRR。VMD 必须由用户从官方渠道安装并接受许可证，缺少 VMD 不影响上述命令行主流程。

---

## 1. 安装 GROMACS、选择安装位置、配置 PATH

### 1.1 选择安装位置

GROMACS 与 AutoGMX 私有 Python 运行环境都会安装到你指定的**运行环境目录**（下称 `prefix`）。

- 命令行：用 `--prefix` 指定，例如 `--prefix F:\AutoGMX\runtime`（Windows）或 `--prefix ~/autogmx-runtime`（Linux/WSL）。不指定时默认是程序目录下的 `runtime/`。
- 图形界面：安装向导第一步的"运行环境目录"就是这个位置；安装策略页也会再次说明。
- 已有 GROMACS 想直接复用：用 `existing` 模式，或 `--existing-gmx /path/to/gmx` 指向一个能跑 `gmx --version` 且版本 ≥ 2020 的可执行文件。软件还会探测实际子命令与 MDP 能力，较新功能不会被错误下发给旧版本。

### 1.2 安装

```bash
python install.py detect                 # 检测系统/硬件/网络/已有 GROMACS
python install.py scan                   # 快速查找已有 GROMACS/Conda/Micromamba
python install.py plan  --prefix ~/autogmx-runtime --mode auto
python install.py install --prefix ~/autogmx-runtime --mode auto --yes --configure-path
```

安装模式（`--mode`）：`auto`（推荐）、`existing`（复用已有 gmx）、`micromamba`（隔离环境，无需管理员）、`wsl`（Windows 生产推荐）、`source`（源码构建）、`system`（系统包管理器）、`docker`（仅命令行）。

### 1.3 安装完成后自动配置 PATH（0.5.5 新增）

- 加上 `--configure-path`（图形界面对应"安装完成后自动把 GROMACS 加入 PATH"复选框，默认勾选）后：
  - **Linux/WSL**：把一段带标记的 `source` 语句幂等写入 `~/.bashrc` 和 `~/.profile`（重复安装只刷新、不重复叠加）。新开终端即可直接用 `gmx`。
  - **Windows**：用 PowerShell 把 GROMACS 的 `bin` 目录前插到**用户级** PATH（不改系统 PATH、不提权）。重开终端生效。
- **无论是否勾选**，安装器都会在 `<prefix>/install/` 下生成可手动使用的激活脚本：
  - `activate-autogmx.sh`（`source <prefix>/install/activate-autogmx.sh`）
  - `activate-autogmx.ps1`（`. <prefix>\install\activate-autogmx.ps1`）
- 安装记录 `<prefix>/install/installation.json` 会写入 `path_configuration` 字段，记录激活脚本路径、GROMACS bin 目录和是否已写入全局 PATH。

验证：

```bash
gmx --version            # 配置 PATH 或 source 激活脚本后应能直接执行
python install.py verify --prefix ~/autogmx-runtime
```

### 1.4 可点击应用、卸载与错误日志（安装后自动创建）

- 可点击启动：安装成功后自动在**桌面和开始菜单**创建 `AutoGMX` 快捷方式（Linux 写 `~/.local/share/applications/autogmx.desktop`），双击即打开 GUI，无需命令行。加 `install --no-shortcuts` 可不创建。
- 卸载：Windows 在**设置 → 应用**里出现 "AutoGMX Molecular Dynamics Studio"，点"卸载"即可；也可手动运行安装目录下的 `Uninstall-AutoGMX.cmd`，或 `python uninstall.py --prefix <运行环境目录>`。卸载会移除快捷方式、注册表项、shell PATH 段与运行环境目录（不会碰盘符根/主目录）。
- 错误日志：单一文件 `<运行环境目录>/logs/autogmx.log` 记录启动器与 GUI 的输出/异常；首页点"打开错误日志"可直接查看。遇到问题先看它，再看具体项目里的 `reports/error_report.md`。

---

## 2. 准备输入文件

- 首选一个同时包含受体与配体的**对接复合物 `.pdb`**，保留正确的 chain ID、residue name、atom name 和元素列，且只有一个明确构象。
- 也支持 `.gro`（需 GROMACS 转换）、`.mol2`/`.sdf`（需 Open Babel，通常只含配体）。
- 缺失重原子、异常键级、共价连接不能只靠坐标推断，必须在 `pdb2gmx/grompp` 前人工修复。
- 配体参数二选一：
  - **导入已审定 ITP/GRO/PRM**（默认、最稳妥，任意力场家族）；
  - **自动 ACPYPE/GAFF2**（仅 AMBER 力场，需 `obabel`、`acpype`、`antechamber`）。**原生 Windows** 上 GROMACS/GPU 保持原生，AmberTools/ACPYPE 在 **WSL2** 中自动调用：AutoGMX 会检测 WSL 发行版、（可选）激活 Conda 环境、转换 `F:\…` → `/mnt/f/…` 路径并安全调用，无需手动进 WSL。首次使用请在 WSL 内准备好环境：

普通蛋白–配体项目只选择一个最终候选小分子，并将其保存为 `components.primary_ligand`。不要把多个对接候选一起勾入同一体系；只有它们确实同时存在于同一复合物时，才启用 `components.allow_multiple_ligands`。`UNL` 只是 RCSB 的未知配体占位符，不能用于下载参考结构。可点击“反向识别并生成当前配体的 GROMACS 参数”：程序从所选构象的元素组成和 Open Babel 推断键图生成规范 SMILES/InChIKey，反向检索 RCSB，并继续用当前构象生成 GAFF2 ITP/GRO。只有唯一精确描述符命中才认定 CCD 候选；图搜索结果和同分异构体不会自动认定。正式模拟前仍应核对原始 SDF/MOL2/SMILES、键级、质子化状态和净电荷。

```bash
# 在 Ubuntu(WSL2) 中一次性安装配体工具
source ~/miniforge3/etc/profile.d/conda.sh
conda create -n autogmx-ligand -c conda-forge python=3.11 ambertools acpype openbabel -y
```

配置项（`config/project.yaml`，均有默认值）：`execution.ligand_backend: auto|windows|wsl|disabled`；`wsl.distribution`（留空自动选）、`wsl.conda_root`、`wsl.conda_environment`，或 `wsl.conda_enabled: false` 时用 `wsl.executable_paths` 指定绝对路径。

---

## 3. 实例 A：最小双肽体系（照抄可跑通）

这是仓库自带的链路验证实例，只有两条标准短肽、不需要小分子参数，**只验证软件链路，不具备科研采样意义**。

### 3.1 一键跑法

```bash
# 在已配置好 GROMACS 的环境中，进入源码目录
python md_workflow.py validate --config examples/minimal.yaml
python md_workflow.py prepare  --config examples/minimal.yaml
python md_workflow.py run      --config examples/minimal.yaml
python md_workflow.py analyze  --config examples/minimal.yaml --skip-free-energy
python md_workflow.py report   --config examples/minimal.yaml
```

或用安装器的内置自检（等价于跑一遍最小体系）：

```bash
python install.py install --prefix ~/autogmx-runtime --mode auto --yes --configure-path --run-smoke-test
```

### 3.2 期望产物

成功后在 `examples/minimal.yaml` 指定的输出目录下会看到分层结果：`01_structure`、`02_topology`、`03_box`、`04_solvation`、`05_ions`、`06_em`、`07_nvt`、`08_npt`、`09_md`、`analysis`、`plots`、`reports`、`logs`、`.checkpoints`，以及 `reports/final_report.html`。

---

## 4. 实例 B：蛋白–配体复合物（两条参数化路线）

从你的对接 `docking_complex.pdb` 开始。

### 4.1 初始化并生成配置

```bash
python md_workflow.py init --input docking_complex.pdb --output md_project
# 交互式会依次询问：蛋白/配体组分编号、pH、体相盐(NaCl/KCl)、额外溶液组分、
# 配体参数方式(import/acpype)、力场、水模型、温度、压力、生产期时长、重复数、GPU 等。
```

非交互（脚本化）示例——**导入已审定参数**（CHARMM 体系）：

```bash
python md_workflow.py init --input docking_complex.pdb --output md_project \
  --non-interactive --yes \
  --components 1,2 \
  --ligand-method import --ligand-itp /abs/ligand.itp --ligand-gro /abs/ligand.gro \
  --ligand-forcefield-family charmm
# 随后把 config/project.yaml 里的 forcefield.protein 改成 charmm36-jul2022（与配体家族一致）
```

非交互——**自动 ACPYPE/GAFF2**（AMBER 体系，需 obabel/acpype/antechamber）：

```bash
python md_workflow.py init --input docking_complex.pdb --output md_project \
  --non-interactive --yes --components 1,2 \
  --ligand-method acpype --ligand-forcefield-family amber
# project.yaml 的 forcefield.protein 用 amber99sb-ildn 或 amber14sb
```

配体导入的 YAML 片段（供手工编辑 `md_project/config/project.yaml` 时参考）：

```yaml
ligand:
  parameterization: import
  forcefield_family: charmm     # 按参数包真实来源填写，不能由目标力场反推
  residue_name: LIG
  net_charge: -1
  itp: /absolute/path/ligand.itp
  gro: /absolute/path/ligand.gro   # 可省略，省略时从对接 PDB 坐标生成
  prm: /absolute/path/ligand.prm   # 仅拓扑需要时提供
```

### 4.2 先只看拓扑（可选，强烈建议）

在建盒加水前先核对参数与电荷：

```bash
python md_workflow.py parameterize --config md_project/config/project.yaml
```

产物在 `md_project/parameterization/run_001/`：分离结构、非溶剂化 `topol.top`/`complex.gro`、逐原子求和的精确净电荷、结构与溶剂选择审计报告。**不建盒、不加水、不跑 MD。** 确认无误再继续。

### 4.3 预检 → 准备 → 运行 → 分析 → 报告

```bash
python md_workflow.py validate  --config md_project/config/project.yaml
python md_workflow.py prepare   --config md_project/config/project.yaml
python md_workflow.py run       --config md_project/config/project.yaml
python md_workflow.py analyze   --config md_project/config/project.yaml
python md_workflow.py report    --config md_project/config/project.yaml
```

一条命令续跑所有未完成阶段（依据 checkpoint 与 `.cpt` 安全恢复）：

```bash
python md_workflow.py resume --config md_project/config/project.yaml
```

只跑 NVT→生产、并跳过端点自由能：

```bash
python md_workflow.py run     --config md_project/config/project.yaml --from nvt --to md
python md_workflow.py analyze --config md_project/config/project.yaml --skip-free-energy
```

随时查看进度/状态：

```bash
python md_workflow.py status --config md_project/config/project.yaml
```

### 4.4 0.5.37 的 MD 规划与质量门

执行 `validate` 后先查看：

- `reports/box_comparison.md`：各盒型的建盒前体积、水分子数、总原子数和相对成本估计；
- `reports/md_execution_plan.md`：输入组分、固定质子化 pH、力场、水模型、每阶段时长/步数、位置限制、重复/种子、硬件与预计磁盘占用；
- `reports/md_reference_evidence.yaml`：被采用、部分采用或拒绝的规则来源与理由。

图形界面的`VMD 盒子预览`可在预检前显示规划盒，并在 `editconf` 预检后切换为 GRO 中的实测盒矩阵。改变盒型、边距或所选溶质时，同一个 VMD 窗口会防抖更新；绿色/红色盒框分别表示全部原子在盒内/存在越界。`关闭 VMD 预览`只结束当前 AutoGMX 会话启动的预览窗口，手动 VMD 不受影响。该显示是几何审查工具，不改变 `project.yaml`，也不能替代实际预检和 `reports/box_comparison.*`。

默认使用 2 fs。4 fs 只有在目标 GROMACS 实际支持 HMR、显式 `mass-repartition-factor=3` 和所需约束同时存在时通过配置校验。标准模板在最终无约束 EM 后生成 3 个独立分支；每个分支分别产生速度、升温、NVT、NPT、CPT 和 100 ns 生产轨迹。NPT 诊断可评估但不稳定时每次延长 0.5 ns，最多 5 ns；可靠性模板的硬门默认开启，缺少可评估数据或仍未稳定都会阻止生产期。每个重复单独分析，随后报告跨重复均值与样本标准差。

计算化学公社论坛中的 PBC 断链、金属中心拓扑和平衡时长讨论被作为真实故障案例记录，但不会直接覆盖力场或 MDP 默认值。软件的硬性判定以 GROMACS 官方手册、本机 `gmx help`/版本能力以及用户明确选择为准。

---

### 4.5 铁卟啉中心不是普通配体

含 HEM/HEME/HEC 的输入会启用专用审查。不得把它加入 `components.ligands` 或交给 ACPYPE。图形界面会写出如下独立配置：

```yaml
heme:
  enabled: true
  centers:
    component_2:
      route: forcefield-template
      heme_type: b
      oxidation_state: 3
      spin_state: low
      coordination_number: 5
      axial_ligands: ["A:HIS93:NE2"]
      axial_ligands_confirmed: true
      parameter_source: "经过复核的参数集与 DOI"
      template_directory: "D:/parameters/reviewed-heme.ff"
      state_confirmed: true
      forcefield_family: amber
```

这只是格式示例，不代表所有 heme b 都是 Fe³⁺、低自旋或五配位。真实取值必须来自实验体系和参数集。预检会核对 `.ff` 完整性、RTP/specbond、轴向配体数量和蛋白力场家族。

0.5.91 也提供 `route: mcpb` 和 `route: qmmm`。MCPB 路线要求 AmberTools 中同时存在 `MCPB.py` 与 ParmEd，并验证 QM 正常终止、Hessian、电荷/多重度及转换后的完整 `grompp`。QM/MM 路线要求已验证的基础 MM `.top/.gro` 和带 CP2K 接口的 GROMACS；能力未知时实际运行单点与 10 步冒烟测试。正式 QM/MM 的 `production.mdp/production.tpr` 按 `simulation.production_time_ns` 与 `simulation.timestep_fs` 生成，冒烟 TPR 永不用于正式生产。

## 5. 溶液组成小抄

- **体相盐**：NaCl / KCl（genion 直接处理）或无体相盐。**NH₄Cl** 只属于附加分子离子：在 AMBER 力场下可用 ACPYPE 从 `[NH4+]` 生成拓扑，并按浓度插入化学计量 Cl⁻ 反离子。“无任何外加盐”会同时关闭这两层，自动中和仍单独控制。
- **额外溶液组分**（高级）：另配多原子分子离子或有机共溶剂（DMSO/乙醇…），可与体相盐叠加。
  - 导入路线：提供经审定的单分子 ITP/GRO（拓扑需要时加 PRM），家族必须与蛋白力场一致。
  - 自动路线：`parameterization: acpype` + SMILES（预设自带），仅 AMBER。
- **缓冲液**：PBS、Good's buffers、有机酸/氨基酸及无机缓冲体系均可记录或真实显式装箱。非磷酸盐路线导入 1–4 种固定质子化形态的审定 ITP/GRO，按 pH/pKa 或手动比例插入、补水并加入化学计量反离子。

---

### 5.1 通用显式缓冲液配置示例

```yaml
environment:
  ph: 7.48
  buffer:
    name: HEPES
    concentration_mM: 50
    explicit: true
    explicit_model:
      ratio_mode: target-ph       # 两形态；多形态使用 manual
      pka: 7.48
      counter_cation: NA          # 也可选 K
      counter_anion: CL
      forcefield_family: amber
      confirmed: true
      forms:
        - enabled: true
          form_id: acid
          label: HEPES-H
          formal_charge: 0
          fraction: 0.5           # target-ph 模式会按 pH/pKa 重算
          itp: D:/params/hepes_acid.itp
          gro: D:/params/hepes_acid.gro
          prm: null
        - enabled: true
          form_id: base
          label: HEPES-
          formal_charge: -1
          fraction: 0.5
          itp: D:/params/hepes_base.itp
          gro: D:/params/hepes_base.gro
          prm: null
```

每个 GRO 只含一个分子/残基；每个 ITP 的净电荷必须与 `formal_charge` 一致。自动两形态模式要求形态 2 比形态 1 少一个质子，因此电荷必须等于 `form1-1`。手动模式可启用最多四种形态，比例合计 1.0。程序安装 BF1–BF4，按体积插入并补反离子，最终输出 `Experimental_buffer` 索引组。

### 5.2 K2HPO4/KH2PO4 显式缓冲液配置

```yaml
environment:
  ph: 7.2
  buffer:
    name: phosphate
    concentration_mM: 50
    explicit: true
    ratio_mode: target-ph       # 或 manual
    pka2: 7.20
    manual_k2hpo4_fraction: 0.5
    forcefield_family: amber
    confirmed: true
    forms:
      KH2PO4:                   # 坐标/拓扑实际描述 H2PO4-
        itp: D:/params/h2po4.itp
        gro: D:/params/h2po4.gro
        prm: null
      K2HPO4:                   # 坐标/拓扑实际描述 HPO4^2-
        itp: D:/params/hpo4.itp
        gro: D:/params/hpo4.gro
        prm: null
```

盐式名称表示最终和 K⁺的化学计量；ITP/GRO 只描述对应的一个磷酸阴离子，K⁺由 `genion` 使用所选蛋白力场的离子参数加入。H2PO4⁻/HPO4²⁻ 拓扑电荷必须分别为 −1/−2 e。自动比例是固定质子化近似，不是 constant-pH MD。

## 6. 读懂输出目录

| 目录 | 内容 |
|---|---|
| `parameterization/run_XXX` | "先参数化"产物：分离结构、拓扑、电荷、报告（不含 MD） |
| `01_structure` | `component_1.pdb`、`component_2.pdb`… 合并结构、`component_charges.json/.csv` |
| `02_topology` | 蛋白与配体拓扑 `topol.top`、`complex.gro` |
| `03_box`–`05_ions` | 盒子、溶剂、离子体系 |
| `06_em`/`07_nvt`/`08_npt`/`09_md` | 能量最小化、平衡、生产轨迹、能量、日志、checkpoint |
| `analysis` | RMSD、RMSF、Rg、氢键、距离/接触、SASA、DSSP、聚类、PCA、DCCM、残基距离矩阵等原始数据 |
| `analysis/dccm` / `analysis/free_energy_landscape` | Cα 动态互相关协方差 / PC1–PC2 自由能景观原始数据 |
| `plots` | 可编辑 SVG、PDF、600 dpi TIFF、300 dpi PNG（含 DCCM 与接触矩阵热图） |
| `reports` | 最终 Markdown/HTML、结构水与溶剂审计、实测盒比较、显式离子计划与有效盐浓度、MD 执行计划、NPT 分窗与 ESS、软件版本和文件清单 |
| `logs` | 每条 gmx 命令、stdin/stdout/stderr、审计日志 |
| `.checkpoints` | 断点续跑标记（含配置、输入和输出内容指纹） |
| `stage_status.json` | 每个阶段和重复的实时状态、时间、说明与产物路径 |

图形界面运行中点击 `安全停止并保留断点`，程序会向 GROMACS 发送可处理的中断并等待 `.cpt` 写入；分析命令按输入/输出指纹记录，轨迹动画按帧缓存。再次点击 `从断点继续`，或在首页选择原 `config/project.yaml`，即可跳过已验证输出并从最新检查点续算。

生产 MD 完成后的自动分析与独立分析共用同一加速策略：`analysis.max_analysis_frames` 默认 5000，先在完整时间范围内均匀抽帧一次，再让全部 GROMACS 分析复用该轨迹；设为 0 表示全部帧。`analysis.cpu_threads: 0` 表示沿用项目的 `hardware.openmp_threads`，图形界面会自动写入用户选择的 CPU 上限。该设置不修改生产 `mdrun`，并会在 `analysis/analysis_sampling.json`、`analysis/analysis_summary.json` 和科学报告中留下审计记录。

---

## 7. 读懂结果

- **RMSD**：受体骨架、拟合后配体 RMSD；进入平台 ≠ 结合强或亲和力高。
- **RMSF**：残基柔性；高值多在环区/末端。
- **Rg**：紧致度。
- **氢键 / 距离 / 接触 / SASA**：相互作用与埋藏程度。
- **PCA + PC1–PC2 自由能景观**：`ΔG = −RT ln P`，描述已采样构象的相对分布，**不是绝对结合自由能**。
- **DCCM（Cα 动态互相关矩阵）**：红=协同运动(+1)、蓝=反相关(−1)，看结构域协同性；`analysis_summary.json` 附有描述量。
- **RDCM（残基最小距离/接触矩阵）**：沿轨迹的残基对平均最小距离（nm），是接触/界面图，不是能量。
- **MM/PBSA/GBSA**（可选）：端点近似，只宜在一致方案下谨慎相对比较。

正式结论应结合**多个独立重复、相互作用占有率、收敛性/不确定度和实验信息**。当前报告只分析 replica 1。

---

## 8. 图形界面速通

1. 安装向导选模式与位置、勾选自动配置 PATH → 安装并自检 → 通过后自动进入"新建并运行 MD"。
2. "1. 输入与参数"页默认只显示必要项：选对接文件 → 勾选几个配体 → 配体参数（导入或自动 ACPYPE）→ pH 与体相盐 → 力场与水模型 → 温度/压力/时长/重复 → 设置 CPU、内存软上限和 GPU 卸载强度。更冷门的选项在"▸ 高级选项"里。
3. 可先点“导出所选组分并生成拓扑”核对分离结构、电荷证据和拓扑；再点“下一步：保存配置并预检 →”，通过后点“下一步：开始完整模拟 →”。
4. "2. 运行进度与日志"实时显示阶段、Step、百分比、物理时间、ETA，以及整机 CPU/内存/GPU/显存实际占用。启用快速测速时还会显示参数组进度和本轮最快 `ns/day`；完成后可打开结果目录、测速参数表和最终报告。

---

## 9. 常见错误与排查

失败时程序会自动帮你定位：命令行打印 `[AutoGMX 诊断]`（可能原因 + 具体修改建议）并写入 `reports/error_report.md`（含最后一条失败 gmx 命令的输出）；图形界面在运行日志里**实时**用 `⚠ 实时诊断` 标出识别到的错误，任务失败后可一键打开该报告。配体缺参数时，可点"自动查找配体参数"在输入目录及 `params/toppar/ligand` 等子目录按残基名搜索匹配的 ITP/GRO 自动填入。

| 现象 | 原因 / 处理 |
|---|---|
| `GROMACS was not detected` | 同一 shell 先 `gmx --version`；或 `source` 激活脚本 / 重新安装时加 `--configure-path`；MPI 版用 `gmx_mpi`。 |
| `ligand lacks topology parameters` | 提供经审定 ITP/GRO/PRM，或装好 AmberTools/ACPYPE 并选 AMBER 自动路线。 |
| `Incompatible force fields` | 不要把 GAFF2 直接并入 CHARMM36 或 OPLS-AA；配体家族必须与蛋白力场一致。 |
| `Selected GROMACS force field is not installed` | 目标 `*.ff`（如 `charmm36-jul2022.ff`）必须真实存在于本机 GROMACS 数据目录。 |
| `untracked outputs already exist` | 正在保护旧结果；移开旧目录，或用原配置/标记恢复。 |
| `grompp` 未识别残基 | 先修复命名/缺失原子或建正规非标准残基参数，不要用 `-maxwarn` 掩盖。 |
| LINCS / NaN / 爆炸 | 检查原子重叠、质子化、电荷、参数、时间步与位置限制；这些被列为 ERROR/FATAL。 |
| 自动 ACPYPE 缺命令 | 需同时有 `obabel`、`acpype`、`antechamber`；原生 Windows 请用 WSL2/Linux。 |

---

## 10. 科学解释边界

- 对接构象可能不是真实结合构象；所有结论依赖起始结构、固定质子化、力场和采样时间。
- 当前不是 constant-pH MD；pH 仅用于选择/记录固定质子化状态。
- 自动 GAFF2/AM1-BCC 参数属通用力场估计，正式研究前应复核电荷、质子化与原子类型。
- 严格 FEP/TI、共价配体、金属中心、膜蛋白、真正的 QM/MM MD 仍需专门参数与人工方案。

命令细节以本机 `gmx help <command>` 和 [GROMACS 官方文档](https://manual.gromacs.org/current/) 为准。
