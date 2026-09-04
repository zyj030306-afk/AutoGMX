# AutoGMX 铁卟啉三路线自动编排设计

- 日期：2026-07-31
- 基线：AutoGMX 0.5.90
- 状态：用户已批准设计内容，等待用户审阅本文档

## 1. 目标

在现有铁卟啉识别与配置界面上增加三条可选择、可持久化和可断点恢复的执行路线：

1. 已验证 CHARMM/AMBER heme 模板；
2. MCPB.py + QM 自定义参数化；
3. GROMACS–CP2K QM/MM。

界面必须同时显示适用条件、优点、限制、环境状态、自动化程度、参数化或准备时间，以及后续模拟预计时间。AutoGMX 应自动完成科学上可靠且许可证允许的步骤；遇到化学状态不明确、授权软件缺失、计算不收敛或校验失败时安全暂停，补齐条件后从检查点继续。

## 2. 非目标与安全边界

- 不承诺任意 heme、氧化态、自旋态和轴向配体都能套用现成模板。
- 不自动下载、打包或绕过 Gaussian 等商业或需单独授权的软件。
- 不把普通 ACPYPE、GAFF 或通用小分子拓扑当作铁中心参数。
- 不在未经用户确认时自动切换路线。
- 不覆盖既有 MD 项目、轨迹、拓扑或检查点。
- QM/MM 是反应和电子态问题的独立模拟路线，不伪装成经典力场参数生成器。
- 本功能不改变已有经典 MD 的积分算法或物理参数。

## 3. 用户界面

### 3.1 化学状态确认

路线选择前显示并保存：

- heme b、heme c 或其他类型；
- Fe(II) 或 Fe(III)；
- 低、中或高自旋及相应多重度；
- 4、5 或 6 配位；
- 轴向配体、连接原子和质子化状态；
- 体系 pH 及其对残基和轴向配体质子化的确认；
- 自动识别依据、置信度和用户人工确认状态。

AutoGMX 可自动识别 Fe、四个卟啉氮、3 Å 内轴向候选及 PDB `CONECT`，但不得把推断结果直接视为已确认的氧化态或自旋态。

### 3.2 三张路线卡

每张路线卡固定显示：

- `推荐`、`可用`、`受限`、`缺少环境` 或 `不适用`；
- 适用条件；
- 优点和限制；
- 自动化程度；
- 参数化或准备 ETA；
- 后续模拟 ETA；
- 不可用的具体原因；
- `选择此路线` 按钮。

默认推荐规则：

1. 有完全匹配且已验证模板时推荐模板路线；
2. 目标是经典长时间 MD、但无可靠模板时推荐 MCPB.py；
3. 目标包含反应、成键/断键或电子态变化时推荐 QM/MM；
4. 化学状态未确认时三条路线均不得启动。

### 3.3 预计耗时

初始经验范围：

- 模板：5–20 分钟；
- MCPB.py：2–12 小时，复杂模型可为 1–3 天；
- QM/MM：准备 30–120 分钟，正式计算通常为数小时至数周。

开始计算后，ETA 根据当前硬件、模型原子数、QM 区大小、方法、已完成循环和最近阶段速度动态更新。MCPB.py 从 QM 优化或 SCF 循环估算；QM/MM 先运行单点或短步测试再外推。界面显示区间和估算依据，不给出虚假的精确时间。

## 4. 架构

### 4.1 复用与边界

- `app/gui/heme_panel.py` 负责展示、输入校验和发送用户选择，不执行外部计算。
- `workflow/heme.py` 继续负责结构检测、化学状态模型和通用 heme 校验。
- 新的路线编排层负责统一状态机、环境探测、检查点和 ETA。
- 三个路线执行器只实现各自的输入准备、执行、产物收集和专项校验。
- 现有命令运行器、安装器、日志、错误报告和路径处理逻辑必须复用，避免新增第二套进程管理系统。

### 4.2 统一状态机

```text
未检测
  → 等待化学确认
  → 路线已选择
  → 检查环境
  → 准备输入
  → 正在计算
  → 等待用户处理（可选）
  → 结果校验
  → 已并入拓扑或已生成 QM/MM 任务
  → 完成
```

失败分为三类：

- `blocked`：缺少授权软件、化学信息或用户选择，可补齐后继续；
- `retryable`：网络、暂时性进程或可调整的 QM 收敛问题；
- `invalid`：输入与输出不一致、参数缺失或科学校验失败，禁止继续正式模拟。

### 4.3 持久化配置

项目配置保存以下稳定字段：

```yaml
environment:
  ph: 7.0
project:
  parameterization_output_directory: "D:/AutoGMX/heme_parameters"
heme:
  enabled: true
  centers:
    component_3:
      route: forcefield-template  # forcefield-template | mcpb | qmmm | exclude
      state_confirmed: true
      heme_type: b
      oxidation_state: 3
      spin_state: high
      multiplicity: 6
      coordination_number: 5
      axial_ligands: []
      axial_ligands_confirmed: true
      confirmed_ph: 7.0
      parameter_source: "reviewed force-field source"
      template_directory: null
      template_source: null
      mcpb:
        qm_engine: null
        qm_executable: null
        method: null
        basis: null
      qmmm:
        base_topology_mode: forcefield-template
        imported_topology: null
        imported_coordinates: null
        qm_group: null
        qm_charge: 0
        qm_multiplicity: 1
        cp2k_input: null
```

示例路径仅展示字段格式；实际值由用户选择。`null` 明确表示该路线字段尚未配置或当前路线不使用。参数文件沿用现有 `project.parameterization_output_directory`，不再增加第二个输出目录字段。每个中心的 `route` 是显式主选择，不允许由性能测试或自动推荐静默覆盖；保留现有 `forcefield-template` 标识以兼容旧项目。

运行状态单独写入检查点 JSON，至少包含：模式版本、当前阶段、输入指纹、已完成步骤、产物路径与 SHA256、外部软件版本、最近错误、开始/更新时间和 ETA 数据。配置文件描述用户意图，检查点描述运行事实，两者不得混写。

## 5. 路线执行设计

### 5.1 已验证模板

1. 扫描当前 GROMACS 数据目录、AutoGMX 已验证清单和用户指定 `.ff`。
2. 按 heme 类型、氧化态、自旋、配位数、轴向配体和力场家族进行精确匹配。
3. 只允许清单中记录了来源、版本、许可证、校验和及受支持化学状态的模板自动使用。
4. 自动应用 residue/patch/specbond 连接，生成拓扑。
5. 执行拓扑完整性检查、`gmx grompp` 和短能量最小化。
6. 无精确匹配时停止并解释差异，不采用“最接近”模板。

允许按经过审阅的下载清单获取可再分发或许可证允许自动获取的公开资源；许可证不清晰的资源只提供来源说明和本地导入入口。

### 5.2 MCPB.py + QM

1. 检测或安装 AutoGMX 管理的 AmberTools/MCPB.py 环境。
2. 从已确认化学状态生成金属中心模型、残基映射、MCPB 输入和 QM 输入。
3. 检测用户选择的、已经验证兼容的 QM 引擎适配器。
4. 引擎可运行时提交 QM 任务并解析进度；缺少授权引擎时保存完整输入并进入 `blocked`。
5. QM 正常完成后继续 MCPB 参数构建、电荷处理和 LEaP 产物生成。
6. 使用经过测试的转换路径生成 GROMACS 拓扑，并保留原始 Amber 产物供审计。
7. 通过共同门槛和 MCPB 专项校验后才允许进入经典 MD。

首个实现只把官方 MCPB.py 流程已验证的 QM 输出格式标记为可自动执行。其他引擎可生成输入或由用户导入结果，但在建立回归样例前不得声称全自动兼容。

### 5.3 GROMACS–CP2K QM/MM

1. 要求选择并验证基础 MM 拓扑来源：已验证模板、已完成的 MCPB.py 全体系结果，或用户审定导入的完整拓扑与坐标。QM/MM 不得绕过该前提。
2. 检测 `gmx --version`、`gmx grompp -h` 和实际功能，确认当前 GROMACS 构建已链接 CP2K。
3. 若不支持，提供独立的受控安装或构建入口；不得静默替换用户现有 `gmx`。
4. 让用户确认 QM 原子组、边界键、QM 电荷、多重度和方法。
5. 生成 index、MDP 和可选 CP2K 自定义输入。
6. 先运行单点能量/力检查，再运行短 NVT 冒烟测试。
7. 测试通过后才生成正式 QM/MM 任务；使用与普通 MD 相同的停止、日志和检查点机制。

默认采用 GROMACS 官方 CP2K 接口。需要明确提示：CP2K 8.1+ 必须在编译时链接；QM 区增大可能带来近似立方级计算成本增长；当前接口的压力/virial 限制使 NPT 需要特别谨慎。

## 6. 环境管理

- 模板路线优先复用当前 GROMACS 力场数据和已验证本地资源。
- MCPB.py 复用现有 WSL/Miniforge AmberTools 环境管理逻辑。
- QM 引擎分为 `已检测`、`可自动安装`、`需用户安装/授权` 和 `不兼容`。
- GROMACS–CP2K 作为独立运行时能力检测，不因普通 GROMACS 可运行而误判为可用。
- 所有安装和下载显示阶段进度、下载来源、文件大小、SHA256、目标位置和失败日志。
- 用户可选择运行时与参数输出位置；不得与 MD 阶段要求为空的项目目录冲突。

## 7. 错误处理与恢复

- 每个外部命令记录参数数组、工作目录、开始/结束时间、退出码和完整输出。
- 昂贵 QM 结果只在输入指纹、软件版本和关键参数一致时认领。
- 配置变化时保留旧结果并建立新任务目录，不覆盖或混用。
- QM 不收敛时保留输入、输出和最后结构，提供调整后继续；默认不无限自动重试。
- 许可证或可执行文件缺失属于可恢复暂停，不生成误导性的“参数化失败”。
- 路线不适用时显示具体不匹配字段。
- 用户关闭 GUI 不终止后台任务；用户主动终止时写入安全检查点。
- 命令以参数数组执行，不把中文、空格路径或用户输入拼接进 shell 字符串。

## 8. 科学校验

### 8.1 共同硬门槛

- 坐标和拓扑原子数、顺序及身份一致。
- `[ moleculetype ]` 名称全局唯一。
- Fe、卟啉氮和轴向配体连接关系与已确认状态一致。
- 总电荷、氧化态、质子化状态和自旋多重度有记录来源。
- 所有 atom type、bond、angle、dihedral 和 improper 参数均已定义。
- `gmx grompp` 不使用 `-maxwarn` 即可通过。
- 短能量最小化或 QM/MM 冒烟测试无 NaN、缺失参数和异常终止。

### 8.2 模板专项

- 力场家族、水模型和 heme 模板相容。
- residue、patch、specbond 和轴向连接均能回溯到模板清单。
- 报告记录模板来源、版本、许可证和 SHA256。

### 8.3 MCPB.py 专项

- QM 任务正常结束，几何、Hessian 和电荷产物完整。
- 拟合后电荷总和与确认的模型电荷一致。
- 金属中心键、角和非键参数完整且数值有限。
- 可疑负振动模式、几何显著偏离或电荷异常以高优先级警告要求人工复核。
- GROMACS 转换前后原子映射、电荷和参数条目一致。

### 8.4 QM/MM 专项

- 当前 GROMACS 构建真实暴露 CP2K QM/MM 功能。
- QM 区、边界键、电荷和多重度明确。
- 基础 MM 拓扑与坐标完整，且通过共同拓扑门槛。
- 单点能量和全部力为有限值。
- 短 NVT 测试完成且没有明显能量爆炸。
- 使用 NPT 时界面必须展示 GROMACS 官方记录的 virial/压力限制。

## 9. 测试策略

### 9.1 单元测试

- 三张路线卡状态、推荐规则和不可用原因。
- 化学状态未确认时禁止启动。
- 配置与 GUI 双向持久化。
- 状态机合法迁移、暂停、重启和继续。
- 输入指纹与产物 SHA256 认领。
- ETA 初始范围、动态更新和无进度回退。
- 命令参数数组及中文、空格路径。

### 9.2 路线测试

- 模板精确匹配成功、近似匹配拒绝和力场家族冲突。
- MCPB.py 环境存在、缺少授权 QM 引擎、QM 不收敛、结果导入和完整成功样例。
- CP2K 未链接、功能检测成功、单点失败和短 NVT 成功样例。

外部昂贵程序的常规测试使用固定小型样例和模拟执行器；真实 AmberTools/GROMACS/CP2K 集成测试作为明确标记的可选测试运行，不能让普通测试套件依赖商业软件。

### 9.3 兼容性

- Python 3.10+；不得承诺尚未发布或依赖不支持的 Python 版本。
- AutoGMX 普通工作流继续支持 GROMACS 2020+，重点测试 2024+。
- 模板和 MCPB 路线按实际命令能力检测，不只比较版本字符串。
- QM/MM 卡仅在实际构建支持 CP2K 时启用。
- 覆盖 Windows 本地 GROMACS、WSL 环境和原生 Linux 路径转换。

## 10. 验收标准

1. 导入含 heme 的结构后，三张路线卡均显示优缺点、适用条件、环境状态和 ETA。
2. 匹配的模板体系能够全自动生成、校验并接入 GROMACS 拓扑。
3. MCPB.py 在环境与授权引擎齐全时可自动执行；缺失时生成完整任务并安全暂停。
4. QM/MM 仅在确认 CP2K 支持后运行，并先通过单点与短 NVT 测试。
5. 三条路线均支持关闭程序、重启和按检查点继续。
6. 不适用、缺少环境和科学校验失败具有不同状态与可操作说明。
7. 任何路线都不能覆盖既有项目数据或绕过共同科学门槛。
8. 相关单元和集成测试通过，全树 `py_compile` 通过。

## 11. 权威依据

- GROMACS 2025.4，Hybrid Quantum-Classical simulations with CP2K interface：<https://manual.gromacs.org/documentation/2025.4/reference-manual/special/qmmm.html>
- GROMACS 2026-rc，Force field：<https://manual.gromacs.org/documentation/2026-rc/reference-manual/functions/force-field.html>
- Li and Merz, MCPB.py: A Python Based Metal Center Parameter Builder：<https://pubs.acs.org/doi/10.1021/acs.jcim.5b00674>
- CHARMM heme stream：<https://charmm-gui.org/?doc=open_toppar&filename=stream%2Fprot%2Ftoppar_all36_prot_heme.str>
