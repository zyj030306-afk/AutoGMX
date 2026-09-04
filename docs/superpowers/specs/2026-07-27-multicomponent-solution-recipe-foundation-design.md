# AutoGMX 多组分溶液配方基础引擎设计

日期：2026-07-27  
目标版本：AutoGMX 0.5.45  
状态：用户已批准并完成 AutoGMX 0.5.45 第一阶段实施

## 1. 阶段边界

用户总需求覆盖多小分子身份、显式缓冲剂、多有机溶剂、多盐/离子、特殊金属、拓扑构建、GUI、平衡、分析和报告等多个独立子系统。本规格只实现第一阶段基础能力：

1. 列表化、可迁移的多组分溶液配置模型；
2. 溶剂、缓冲剂、盐和离子的审定属性目录；
3. 浓度/组成、酸碱分布、分子数、电荷、中和和离子强度的纯计算引擎；
4. 自动值、手动覆盖、公式、来源、风险与最终值的数据模型；
5. JSON 与 Markdown 规划报告；
6. 旧单组分配置的无损内存迁移；
7. 完整的单元测试和现有功能回归。

本阶段不把多个新组分实际插入 GROMACS 坐标，不生成它们的拓扑，不新增 GUI 页面，也不新增轨迹分析。后续阶段必须复用本阶段的规范化配方和规划结果，不能再创建第二套数量计算规则。

跨阶段安全不变量：规划器可以为缺少拓扑的物种计算建议数量，但任何后续实际插入都必须满足以下之一：拓扑已人工审定；或参数化已明确成功、产物通过结构/电荷/原子数校验且用户确认。仅有化学属性目录记录、文件路径或 `imported` 标记不构成可插入证明。

## 2. 现有能力与缺口

AutoGMX 0.5.44 已有：

- 多个已选择配体及每配体配置；
- 一种有机共溶剂的 `% v/v`、`% w/w` 或 `mol%` 估算与实际组成报告；
- 一种审定多原子离子；
- 独立的一种 NaCl/KCl 体相盐；
- 按最终盒体积显式计算 `-np/-nn`，并扣除已有单原子离子；
- `genion` 只选择 `SOL`；
- 显式缓冲剂缺少参数时阻止自动构建；
- 金属、血红素和复杂辅因子进入人工审查；
- 力场族、水模型、坐标/拓扑、电荷与 atomtype 冲突的部分检查。

主要缺口是当前配置和构建器只允许一个 `environment.solution`、一个 `environment.salt` 和一个记录型 `environment.buffer`，无法表达或联合计算多个共溶剂、多个缓冲状态、多盐和直接离子目标。

## 3. 模块边界

新增四个模块，均不得调用 GROMACS 或修改文件系统中的用户项目：

### 3.1 `workflow/solution_catalog.py`

负责审定化学属性，不负责数量计算。公开：

- `SpeciesRecord`：一种实际分子/离子形式；
- `BufferRecord`：一个包含一个或多个质子化形式的缓冲体系；
- `SaltRecord`：一个盐化学式及其离子化学计量；
- `species_record(identifier)`；
- `buffer_record(identifier)`；
- `salt_record(identifier)`。

每条记录必须包含稳定标识符、显示名、分子量、净电荷、角色、属性来源和确认状态。液体溶剂还包含密度及参考温度；缓冲体系包含有序 pKa、酸碱形式及每个形式的电荷；盐包含离子标识和整数化学计量。

目录属性只是推荐值。目录记录不得宣称已有 GROMACS 参数；每个实际形式单独保存 `parameter_status`，取值为 `missing`、`imported`、`generated` 或 `reviewed`。

第一阶段内置并测试：

- 基础溶剂：water；
- 有机溶剂：DMSO、ethanol、methanol、isopropanol、acetonitrile、acetone、glycerol、ethylene-glycol、THF、DMF；
- 缓冲体系：Tris、HEPES、MES、MOPS、phosphate、acetate、citrate、carbonate；
- 单原子离子：Na+、K+、Cl−、Mg2+、Ca2+；
- 多原子离子记录：NH4+、acetate−、H2PO4−、HPO4²−、PO4³−、HCO3−、CO3²−；
- 盐：NaCl、KCl、MgCl2、CaCl2、NH4Cl、NaH2PO4、Na2HPO4、KH2PO4 和 K2HPO4。

目录若缺少安全计算所需的 pKa、密度、分子量或形式电荷，规划器返回 `needs_review`，不得填零或猜测。

### 3.2 `workflow/solution_schema.py`

负责配置解析、规范化、旧配置迁移和字段级验证。公开：

- `CompositionTarget`；
- `CosolventRequest`；
- `BufferRequest`；
- `SaltRequest`；
- `IonRecipe`；
- `SolutionRecipe`；
- `normalize_solution_recipe(config)`；
- `migrate_legacy_solution_recipe(config)`；
- `solution_recipe_to_dict(recipe)`。

模块只产生不可变规范对象，不改变传入字典。

### 3.3 `workflow/solution_planner.py`

负责纯计算。公开：

- `PlanningContext`；
- `SpeciesPlan`；
- `CalculationEvidence`；
- `SolutionPlan`；
- `plan_solution_recipe(recipe, context)`；
- `apply_solution_overrides(plan, overrides)`。

相同输入必须产生相同结果；不读取环境变量，不执行网络请求，不写文件。

### 3.4 `workflow/solution_reporting.py`

负责序列化和人类可读报告。公开：

- `solution_plan_payload(plan)`；
- `render_solution_plan_markdown(plan)`；
- `write_solution_plan_reports(plan, output_directory)`。

写文件只发生在显式调用 `write_solution_plan_reports` 时，使用临时文件后原子替换，输出 `solution_plan.json` 与 `solution_plan.md`。

## 4. 新配置结构

新配置位于现有 `environment` 下：

```yaml
environment:
  solvents:
    schema_version: 1
    base:
      species: water
      model: tip3p
    composition_basis: percent_vv
    cosolvents:
      - id: dmso_bulk
        species: DMSO
        target: {value: 5.0, unit: percent_vv}
        parameter_status: missing
      - id: glycerol_bulk
        species: glycerol
        target: {value: 2.0, unit: percent_vv}
        parameter_status: imported
        topology_reference: topology/solvents/glycerol/glycerol.itp

  buffers:
    schema_version: 1
    items:
      - id: tris_buffer
        system: Tris
        total: {value: 50.0, unit: mM}
        target_ph: 7.5
        ratio_mode: auto
        confirmed: false
        manual_form_counts: {}

  salts:
    schema_version: 1
    items:
      - id: physiological_nacl
        salt: NaCl
        target: {value: 150.0, unit: mM}
      - id: magnesium_chloride
        salt: MgCl2
        target: {value: 2.0, unit: mM}

  ions:
    schema_version: 1
    mode: salts
    direct: []
    target_ionic_strength_M: null
    mixture_ratios: {}
    neutralize: true
    neutralization_strategy: add_counterions
    preferred_positive_counterion: Na+
    preferred_negative_counterion: Cl-
```

允许单位的规范值：

- `M`；
- `mM`；
- `percent_vv`；
- `percent_ww`；
- `percent_wv`；
- `mole_fraction`；
- `count`。

字符串 `% v/v`、`% w/w`、`% w/v` 和 `mol%` 仅作为旧配置输入别名；规范化后分别保存为 `percent_vv`、`percent_ww`、`percent_wv` 和 `mole_fraction`，其中 `mol%` 的数值先除以 100。

每个列表项的 `id` 在所属列表内唯一。`species/system/salt` 使用目录稳定标识，不直接用任意显示名参与计算。用户自定义条目必须提供目录记录所需的全部属性及来源，缺一项即 `needs_review`。

`ions.mode` 是唯一的离子配方选择器：

- `salts`：使用 `salts.items[].target`，此时 `direct`、`target_ionic_strength_M` 和 `mixture_ratios` 必须为空；
- `direct`：使用 `direct` 条目，条目结构为 `{id, species, target: {value, unit}}`，其中单位只能为 M、mM 或 count；此时盐目标和离子强度字段不得同时生效；
- `ionic_strength`：使用 `target_ionic_strength_M` 和以 `salts.items[].id` 为键的 `mixture_ratios`；盐条目在此模式只定义盐种类，不提供独立目标浓度。

非当前模式字段若为非空即阻断，不允许静默忽略，避免界面切换后遗留的隐藏配置改变结果。

## 5. 旧配置迁移

`migrate_legacy_solution_recipe` 支持 AutoGMX 0.5.44 及更早配置：

1. `environment.solution.category: organic-solvent` 转为一个 `cosolvents` 条目；
2. `environment.solution` 为非自动盐多原子离子时转为 `ions.direct` 或对应盐请求，并保留电荷、反离子和参数引用；
3. `environment.salt` 转为一个 `salts.items` 条目；
4. `environment.buffer` 转为一个缓冲请求；`explicit: false` 标记为 `record_only`，不产生加入数量；
5. 旧 `environment.ions.NaCl_mM/KCl_mM` 只在没有新 `schema_version` 时解释为旧格式；
6. 所有迁移项添加 `provenance: legacy_migration` 和原始字段路径；
7. 迁移不删除、覆盖或重写原字典。

配置优先级：显式存在且 `schema_version: 1` 的新配置优先；缺少新配置时才迁移旧字段。新旧字段冲突时输出阻断错误，除非新条目明确声明 `replaces_legacy: true`。

本阶段不会把新多组分配置投喂给旧单组分 GROMACS 构建器。后续构建器接入前，调用者若请求“可执行构建配置”，必须得到明确错误：新配方目前仅可规划，不能被缩减为单组分后静默执行。

## 6. 规划上下文

`PlanningContext` 包含：

- `box_volume_nm3`：必填且大于零；
- `effective_solvent_volume_nm3`：可选且不大于盒体积；
- `temperature_K`：必填；
- `target_ph`：可选；
- `existing_species`：不可变记录列表；每条记录包含 `species_id`、`count`、`role` 和 `source`，其中 `role` 为 `bulk`、`structural`、`catalytic` 或 `unknown`；
- `existing_net_charge_e`：不含将要新增物种、但已经包含全部 `existing_species` 电荷的当前体系净电荷；
- `base_solvent_count`：可选，用于已有纯水参考盒；
- `stage`：`geometric_estimate`、`post_solvation` 或 `post_npt`。

规划体积优先级：有效溶剂体积存在时使用它，否则使用几何盒体积，并在报告中添加“未扣除溶质排除体积”的风险。`post_npt` 必须使用实际平均盒体积；不得把初始几何体积标记为 NPT 校准值。

## 7. 数量计算

统一常数：`N_A / 10^24 = 0.602214076` molecules·L·mol⁻¹·nm⁻³。

### 7.1 摩尔浓度

当 `C` 为 mol/L、`V` 为 nm³：

```text
Nraw = C × V × 0.602214076
```

`mM` 先除以 1000。

### 7.2 体积分数

当 `φ` 为 0–1 体积分数、`ρ` 为 g/mL、`M` 为 g/mol：

```text
Nraw = 602.214076 × φ × V × ρ / M
```

多个 `percent_vv` 共溶剂联合检查 `Σφ < 1`，各自按目标体积计算，基础溶剂使用剩余体积。

### 7.3 质量/体积分数

`percent_wv` 表示每 100 mL 最终溶液中的克数：

```text
w_v = value / 100
Nraw = 602.214076 × w_v × V / M
```

### 7.4 质量分数

同一配方的所有质量分数使用 `percent_ww`，令各有机溶剂质量分数为 `w_i`，基础溶剂为 `w_0 = 1 - Σw_i`。以各纯组分参考密度近似理想体积可加性：

```text
mixture_specific_volume = Σ(w_i / ρ_i)
total_mass = V_mL / mixture_specific_volume
mass_i = w_i × total_mass
Nraw_i = mass_i × N_A / M_i
```

报告必须注明混合体积收缩/膨胀未在初始估算中建模，需 NPT 后重算。

### 7.5 摩尔分数

同一配方的所有分数使用 `mole_fraction`，令基础溶剂 `x_0 = 1 - Σx_i`，并以纯组分摩尔体积 `M_i/ρ_i` 近似：

```text
average_molar_volume = Σ(x_i × M_i / ρ_i)
total_moles = V_mL / average_molar_volume
moles_i = x_i × total_moles
Nraw_i = moles_i × N_A
```

### 7.6 指定数量

`count` 必须是非负整数，直接成为推荐数量，不进行体积换算，但仍计算实现后的浓度和组成。

### 7.7 组成基准约束

混合溶剂的百分比或摩尔分数分母只包含基础溶剂和 `cosolvents.items`，不包含缓冲剂、盐、直接离子或中和离子。缓冲剂、盐和离子统一视为添加剂；它们不改变目标混合溶剂分母，但其可计算的质量和体积必须计入“完整溶液实现偏差”。

一个混合溶剂配方的所有百分比/分数条目必须共享 `composition_basis`。`cosolvents.items` 内不得把百分比/摩尔分数目标与 M、mM 或 count 目标混用；M、mM 和 count 只用于添加剂列表。`percent_vv`、`percent_ww`、`percent_wv` 或 `mole_fraction` 等不同基准混用时返回阻断错误，不做顺序计算。

## 8. 整数化

所有联合分配使用确定性的最大余数法：

1. 对每项取 `floor(Nraw)`；
2. 计算需要补足的总数；
3. 按小数余数降序分配；
4. 余数相同时按稳定 `id` 字典序；
5. 保存原始值、向下取整值、增量和最终值。

缓冲各形式和按比例求解的盐使用同一算法，保证整数化后各项总数等于已确定的总分子数/配方单元数。独立摩尔浓度目标各自四舍五入，不强制共享总数。

## 9. 缓冲酸碱分布

### 9.1 单级体系

对 `HA ⇌ H+ + A−`：

```text
r = 10^(pH - pKa)
fraction_HA = 1 / (1 + r)
fraction_A = r / (1 + r)
```

### 9.2 多级体系

对具有 `n` 个有序 pKa 的多质子酸，使用完整分布分数。第 `j` 个去质子化形式的未归一化权重在对数空间计算：

```text
log10(weight_j) = Σ(k=1..j)(pH - pKa_k)
```

以最大 log 权重平移后指数化并归一，避免极端 pH 上溢/下溢。形式顺序、pKa 顺序和电荷必须由目录或用户确认记录明确提供。

所有形式都保留在计划中；不按阈值静默删除。最大余数法可能使极低丰度形式最终为零，报告仍显示其理论比例、原始数量和零计数原因。

pKa 记录包含参考温度和来源。规划温度与参考温度相差超过 5 K 时添加风险，不自动温度修正。缺少目标 pH、pKa、形式电荷或用户确认时状态为 `needs_review`。

每一种质子化形式是独立 species 和未来独立 `moleculetype`；不得通过重命名复用另一形式的拓扑。

## 10. 多盐、直接离子与离子强度

### 10.1 按盐配置

每个盐请求先把目标浓度换算为整数配方单元数，再乘目录中的整数化学计量。不同盐产生的相同离子汇总。例如 NaCl 150 mM 与 MgCl2 2 mM 分别贡献 Na+、Mg2+ 和总 Cl−。

### 10.2 按各离子配置

`ions.mode: direct` 时，每个离子使用 M/mM/count 目标独立计算。若目标最终电荷不为零且 `neutralize: false`，状态为 `blocked`；开启中和则按第 10.4 节处理。

### 10.3 按目标离子强度

`ions.mode: ionic_strength` 必须提供正的 `target_ionic_strength_M` 和非空 `mixture_ratios`。键必须引用 `salts.items[].id`，值为有限且非负的相对配方单元数，并且至少一个值大于零；未引用的盐视为比例零。规划器先把这些比例归一化，再由单位缩放下的离子强度求唯一缩放因子，之后整数化配方单元并报告离散误差。没有有效比例时阻断，因为目标离子强度不能唯一确定盐组成。

### 10.4 已有离子和中和

只扣除 `existing_species` 中 `role == bulk` 的已有游离体相记录。同一个 `species_id` 可以有多条不同角色记录，因此体相 Na+ 可以扣除，同时结构性 Na+ 原样保留。`structural`、`catalytic` 和 `unknown` 金属不从目标盐数量中扣除，也不允许作为中和离子移除。因为 `existing_net_charge_e` 已包含这些记录的电荷，规划器计算总电荷时不得再次把 `existing_species` 电荷重复相加。

默认中和策略 `add_counterions`：以已经包含全部已有物种电荷的 `existing_net_charge_e` 为起点，只累加本次计划新增的缓冲形式、共溶剂、盐和直接离子电荷，再额外加入优选反离子。反离子必须是目录中已审定的单原子离子，且电荷能产生整数解；否则阻断。

预留 `adjust_target_ions` 枚举值，但第一阶段返回 `needs_review`，不自动改变用户盐配比。

### 10.5 离子强度

按最终计划浓度计算：

```text
I = 0.5 × Σ(c_i × z_i²)
```

包括目标盐、直接离子、已有 bulk 离子和新增中和离子；不把结构/催化金属计入体相离子强度。报告同时给出连续目标值、整数计数实现值和偏差。

## 11. 自动值、覆盖与状态

每个 `SpeciesPlan` 保存：

- `target`：用户输入目标；
- `recommended_count_raw`；
- `recommended_count`；
- `user_override_count`；
- `final_count`；
- `achieved_concentration` 和所有可计算组成指标；
- `charge_e`；
- `parameter_status`；
- `provenance`；
- `calculation_evidence`；
- `warnings`。

手动覆盖必须是非负整数，并要求非空理由和 `confirmed: true`。应用覆盖后重新计算总体积近似、浓度、缓冲比例、电荷和离子强度；覆盖不能绕过缺失电荷、未知物种或电中性阻断。

计划状态：

- `ready`：所有计算属性完整且没有阻断，但不代表已有 GROMACS 拓扑；
- `needs_review`：数值已算但仍需确认，或因缺少必要属性而保持未解析，等待用户补全 pKa、质子化形式、参数来源、混合近似或覆盖；
- `blocked`：输入无定义、数学上无解、比例超限、电荷无法中和，或调用者要求最终化/构建仍含未解决的 `needs_review` 条目。

状态严重性取最高值：`blocked > needs_review > ready`。

## 12. 错误与风险语义

阻断错误至少覆盖：

- 未知单位或百分比未声明类型；
- 负浓度/数量、NaN 或无穷值；
- 总体积/质量/摩尔分数不小于 1；
- 混用多个组成基准；
- 多级 pKa 未严格递增；
- 盐化学计量或形式标识重复；
- 目标离子强度没有混合比例；
- 反离子方向错误或无法整数中和；
- 手动覆盖不是整数、未确认或没有理由；
- 新旧配置冲突且未声明替代；
- 调用者试图把不可折叠的多组分配方交给旧单组分构建器。

缺少分子量、密度、pKa、形式电荷、盐化学计量或其他安全计算必需数据时，受影响条目状态为 `needs_review`，对应数量保持未解析且不得猜测。若调用者请求最终化、导出可执行配方或进入构建阶段，任何未解决条目都升级为阻断错误。

风险提示至少覆盖：

- 使用几何盒体积而非有效溶剂体积；
- 纯组分密度与理想体积可加近似；
- pKa 温度差超过 5 K；
- 整数化造成目标偏差；
- 中和离子改变实际盐组成；
- 参数状态不是 `reviewed`；
- NPT 后需要以实际平均体积重新规划。

错误消息包含字段路径、输入值、采用公式或缺失依据，以及可执行的修改建议；不得只写“计算失败”。

## 13. 报告

`solution_plan.json` 保存完整机器可读对象、schema version、时间戳、软件版本、目录记录来源和计算证据。

`solution_plan.md` 至少包含：

1. 规划阶段与采用体积；
2. 基础溶剂与共溶剂目标/推荐/覆盖/最终数量；
3. 缓冲各形式的理论比例、原始数量、整数数量、电荷和 pKa 来源；
4. 每种盐配方单元和汇总离子；
5. 已有 bulk 离子扣除记录；
6. 结构/催化金属排除记录；
7. 中和步骤；
8. 总电荷和离子强度；
9. 目标值、初始实现值与偏差；
10. 使用的每条公式；
11. `ready/needs_review/blocked` 状态与风险；
12. 明确限制：“此报告仅为第一阶段规划结果，尚未证明多组分拓扑和坐标已构建”。

## 14. 集成边界

- `workflow/config.py` 只增加调用规范化/迁移所需的窄适配器；现有 `solution_definition`、`salt_definition` 和旧构建路径保持兼容。
- 第一阶段不向 `configs/default.yaml` 注入空的新 schema 块，避免深度合并后把“默认空块”误判为用户显式采用新 schema。只有项目配置实际包含新字段或旧字段时才执行规范化/迁移；现有默认配置保持不变。
- 不修改 `workflow/system_builder.py`、`workflow/topology.py`、MDP、状态机执行器或分析流水线的行为。
- 不在现有 GUI 中显示尚不能实际构建的多组分控件。
- 后续阶段接入前，规划器可以被测试、CLI/开发接口调用和生成报告，但普通用户工作流仍使用现有单组分能力。

## 15. 测试与验收

新增测试至少覆盖：

1. 旧 NaCl、KCl、DMSO、多原子离子和记录型缓冲配置迁移；
2. 新配置序列化往返且不改变原输入；
3. 50 mM Tris＋150 mM NaCl；
4. 5% v/v DMSO；
5. 水、DMSO、甘油三元 `percent_vv` 联合计算；
6. `percent_ww`、`percent_wv`、`mole_fraction`、M、mM 和 count；
7. NaCl＋MgCl2 的 Cl−汇总、电荷和离子强度；
8. 磷酸盐多级分布在不同 pH 下归一为 1；
9. 直接离子模式的电中性检查；
10. 带比例的目标离子强度求解及无比例阻断；
11. 已有 bulk 离子扣除，结构/催化金属不扣除；
12. 最大余数法的确定性和总数守恒；
13. 自动中和及中和后实际离子强度；
14. 手动覆盖后全部派生量重算；
15. 缺属性、单位混用、比例超限、电荷错误和冲突配置的明确错误；
16. JSON/Markdown 报告包含公式、来源、风险和阶段限制；
17. 现有单蛋白/单配体/纯水及全部 AutoGMX 测试保持通过。

验收时运行新增聚焦测试、配置/溶剂/离子/报告相关回归、`compileall` 和完整 pytest。测试不得调用真实网络、GROMACS、WSL 或修改用户环境。

## 16. 后续阶段顺序

第一阶段完成后按以下独立规格继续：

1. 多小分子分子图身份、相同实例拓扑复用和唯一命名；
2. 多组分拓扑注册表、atomtype 冲突处理和坐标顺序验证；
3. 有机溶剂、缓冲形式、多原子离子和多盐的实际体系构建；
4. GUI 表格、推荐/覆盖/确认页面和项目恢复；
5. 混合溶剂分阶段平衡、组成验证与门禁；
6. 混合溶剂/离子/缓冲轨迹分析与中文图文解释；
7. 金属、共价配体和复杂辅因子的专门审查/外部参数接入。

每个阶段都必须复用本阶段 `SolutionRecipe`/`SolutionPlan`，保持旧项目迁移和全部现有功能。
