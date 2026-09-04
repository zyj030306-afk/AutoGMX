# AutoGMX 多组分溶液配方基础引擎实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不破坏 AutoGMX 现有单组分 MD 路径的前提下，融合多溶剂、缓冲剂、多盐和直接离子的规范配置、确定性数量规划与可审计报告。

**Architecture:** 新功能由四个聚焦模块组成：只读化学目录、不可变 schema/旧配置迁移、无副作用规划器和原子写报告器。`workflow.config` 只提供窄入口；旧 `solution_definition`/`salt_definition` 保持原行为，新 schema 不交给现有 GROMACS 构建器静默降级。

**Tech Stack:** Python 3.10+、标准库 `dataclasses`/`decimal`/`json`/`math`/`pathlib`、PyYAML、pytest。

## Global Constraints

- 目标版本为 AutoGMX `0.5.45`，GROMACS 兼容下限仍为 2020。
- 不新增第三方运行依赖，不执行网络、GROMACS、WSL 或外部参数化程序。
- 所有目录对象、规范配方和计划对象不可变；相同输入产生相同计划结果。
- 不向 `configs/default.yaml` 注入空的新 schema，防止默认深度合并伪装成用户显式配置。
- 缺少化学属性时不得猜测；规划条目标记 `needs_review`，最终化/构建请求必须阻断。
- 现有源码目录不是 Git 仓库，因此每项以聚焦测试通过作为检查点，不伪造提交记录。

---

### Task 1: 审定化学属性目录

**Files:**
- Create: `workflow/solution_catalog.py`
- Create: `tests/test_solution_catalog_v0545.py`

**Interfaces:**
- Produces: `SpeciesRecord`、`BufferRecord`、`SaltRecord`、`species_record(identifier)`、`buffer_record(identifier)`、`salt_record(identifier)`。
- Consumes: 无；仅使用标准库。

- [ ] **Step 1: 写目录查找和不可变性失败测试**

```python
def test_catalog_exposes_reviewable_species_and_stoichiometry():
    assert species_record("DMSO").molar_mass_g_mol == pytest.approx(78.13)
    assert buffer_record("phosphate").pka_values
    assert salt_record("MgCl2").stoichiometry == (("Mg2+", 1), ("Cl-", 2))

def test_catalog_records_are_immutable():
    with pytest.raises(FrozenInstanceError):
        species_record("water").charge_e = 1
```

- [ ] **Step 2: 运行测试并确认因模块不存在而失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_catalog_v0545.py -q`

- [ ] **Step 3: 实现冻结记录和显式目录**

```python
@dataclass(frozen=True, slots=True)
class SpeciesRecord:
    identifier: str
    display_name: str
    molar_mass_g_mol: float | None
    charge_e: int | None
    role: str
    source: str
    confirmed: bool
    density_g_ml: float | None = None
    density_reference_temperature_K: float | None = None
```

目录必须包含规格列出的 water、10 种有机溶剂、8 种缓冲体系、单/多原子离子和 9 种盐；未知标识返回 `None`，不回退到近似名称。

- [ ] **Step 4: 运行聚焦测试并确认通过**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_catalog_v0545.py -q`

---

### Task 2: 不可变 schema、字段验证与旧配置迁移

**Files:**
- Create: `workflow/solution_schema.py`
- Create: `tests/test_solution_schema_v0545.py`
- Modify: `workflow/config.py`

**Interfaces:**
- Consumes: Task 1 的目录查找函数。
- Produces: `CompositionTarget`、`CosolventRequest`、`BufferRequest`、`SaltRequest`、`IonRecipe`、`SolutionRecipe`、`normalize_solution_recipe(config)`、`migrate_legacy_solution_recipe(config)`、`solution_recipe_to_dict(recipe)`。

- [ ] **Step 1: 写规范化、往返、迁移和冲突测试**

```python
def test_legacy_nacl_and_dmso_migrate_without_mutation():
    original = deepcopy(config)
    recipe = migrate_legacy_solution_recipe(config)
    assert config == original
    assert recipe.provenance == "legacy_migration"

def test_new_schema_round_trip_is_stable():
    recipe = normalize_solution_recipe(config)
    assert normalize_solution_recipe({"environment": solution_recipe_to_dict(recipe)}) == recipe

def test_new_and_legacy_conflict_requires_explicit_replacement():
    with pytest.raises(ConfigurationError, match="replaces_legacy"):
        normalize_solution_recipe(conflicting_config)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_schema_v0545.py -q`

- [ ] **Step 3: 实现严格解析和旧别名归一化**

```python
@dataclass(frozen=True, slots=True)
class CompositionTarget:
    value: float
    unit: Literal["M", "mM", "percent_vv", "percent_ww", "percent_wv", "mole_fraction", "count"]
```

解析器拒绝负值、NaN/无穷、重复 id、未知单位、非整数 count、非当前 `ions.mode` 的非空字段和未声明的混合组成基准。迁移只读项目原始配置，不依据深度合并后的默认值判断新 schema 是否存在。

- [ ] **Step 4: 在 `workflow.config` 增加窄入口**

```python
def solution_recipe_definition(config: Mapping[str, Any]) -> SolutionRecipe:
    return normalize_solution_recipe(config)
```

`load_config` 继续原有默认合并与旧单组分迁移；新入口按需调用，不改变旧构建器输入。

- [ ] **Step 5: 运行 schema 与旧配置回归**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_schema_v0545.py tests/test_solution_v051.py tests/test_config_mdp.py -q`

---

### Task 3: 混合溶剂数量与确定性整数化

**Files:**
- Create: `workflow/solution_planner.py`
- Create: `tests/test_solution_planner_composition_v0545.py`

**Interfaces:**
- Consumes: Task 1 的目录记录与 Task 2 的 `SolutionRecipe`。
- Produces: `ExistingSpecies`、`PlanningContext`、`CalculationEvidence`、`SpeciesPlan`、`SolutionPlan`、`plan_solution_recipe(recipe, context)`、`apply_solution_overrides(plan, overrides)`。

- [ ] **Step 1: 写 M/mM、v/v、w/w、w/v、摩尔分数和 count 测试**

```python
def test_150_mm_nacl_in_1000_nm3_uses_avogadro_conversion():
    plan = plan_solution_recipe(recipe, PlanningContext(box_volume_nm3=1000, temperature_K=300))
    assert plan.by_id("physiological_nacl").recommended_count == 90

def test_three_component_vv_preserves_shared_denominator():
    assert plan.by_id("dmso_bulk").recommended_count_raw > 0
    assert plan.by_id("glycerol_bulk").recommended_count_raw > 0
    assert plan.base_solvent_fraction == pytest.approx(0.93)
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_planner_composition_v0545.py -q`

- [ ] **Step 3: 实现纯计算公式和最大余数法**

```python
MOLECULES_PER_MOLAR_NM3 = 0.602214076

def _count_for_molarity(concentration_M: float, volume_nm3: float) -> float:
    return concentration_M * volume_nm3 * MOLECULES_PER_MOLAR_NM3

def _largest_remainder(values: Mapping[str, float], target_total: int) -> dict[str, int]:
    floors = {key: math.floor(value) for key, value in values.items()}
    order = sorted(values, key=lambda key: (-(values[key] - floors[key]), key))
    for key in order[: target_total - sum(floors.values())]:
        floors[key] += 1
    return floors
```

体积优先使用 `effective_solvent_volume_nm3`；否则使用盒体积并记录风险。百分比/分数只以基础溶剂和共溶剂为分母，添加剂只进入最终实现偏差。

- [ ] **Step 4: 实现有理由且已确认的数量覆盖**

覆盖后重算所有可推导浓度、组成、总电荷和风险；覆盖不可清除缺失属性或未知物种状态。

- [ ] **Step 5: 运行组成规划测试**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_planner_composition_v0545.py -q`

---

### Task 4: 缓冲分布、多盐、已有离子、中和与离子强度

**Files:**
- Modify: `workflow/solution_planner.py`
- Create: `tests/test_solution_planner_electrolytes_v0545.py`

**Interfaces:**
- Consumes: Task 3 的规划上下文和计划对象。
- Produces: 同一个 `plan_solution_recipe` 中的缓冲形式、盐配方单元、汇总离子、电中性和离子强度结果。

- [ ] **Step 1: 写 Henderson–Hasselbalch、多级 pKa、多盐和角色隔离测试**

```python
def test_single_pka_distribution_matches_henderson_hasselbalch():
    assert plan.buffer_fraction("Tris", "base") / plan.buffer_fraction("Tris", "acid") == pytest.approx(10 ** (7.5 - 8.06))

def test_bulk_and_structural_same_species_are_not_conflated():
    context = PlanningContext(existing_species=(
        ExistingSpecies("Na+", 10, "bulk", "coordinates"),
        ExistingSpecies("Na+", 2, "structural", "active_site"),
    ), existing_net_charge_e=12, box_volume_nm3=1000, temperature_K=300)
    assert plan.deductions["Na+"] == 10
    assert plan.preserved_structural["Na+"] == 2
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_planner_electrolytes_v0545.py -q`

- [ ] **Step 3: 实现 log-space 多级酸碱分布**

```python
logs = [sum(target_ph - pka for pka in pka_values[:index]) for index in range(len(pka_values) + 1)]
shift = max(logs)
weights = [10.0 ** (value - shift) for value in logs]
fractions = [value / sum(weights) for value in weights]
```

- [ ] **Step 4: 实现盐化学计量、直接离子、目标离子强度和中和**

`existing_net_charge_e` 是已有体系总电荷起点，已有 species 电荷不得重复累加。只扣除 `role == "bulk"` 的记录；结构、催化和未知金属既不扣除也不移除。最终离子强度使用 `0.5 * sum(c_i * z_i**2)`。

- [ ] **Step 5: 运行电解质与现有离子回归**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_planner_electrolytes_v0545.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py -q`

---

### Task 5: JSON/Markdown 审计报告

**Files:**
- Create: `workflow/solution_reporting.py`
- Create: `tests/test_solution_reporting_v0545.py`

**Interfaces:**
- Consumes: Task 3/4 的 `SolutionPlan`。
- Produces: `solution_plan_payload(plan)`、`render_solution_plan_markdown(plan)`、`write_solution_plan_reports(plan, output_directory)`。

- [ ] **Step 1: 写报告内容和原子写测试**

```python
def test_report_contains_formula_provenance_risk_and_stage_limit(tmp_path):
    json_path, markdown_path = write_solution_plan_reports(plan, tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    text = markdown_path.read_text(encoding="utf-8")
    assert payload["schema_version"] == 1
    assert "0.602214076" in text
    assert "尚未证明多组分拓扑和坐标已构建" in text
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_reporting_v0545.py -q`

- [ ] **Step 3: 实现稳定 payload、中文 Markdown 和临时文件替换**

JSON 使用 UTF-8、`ensure_ascii=False`、稳定键序；Markdown 列出采用体积、目标/推荐/覆盖/最终值、缓冲形式、盐与汇总离子、扣除/保留、中和、总电荷、离子强度、公式、来源、状态和限制。

- [ ] **Step 4: 运行报告测试**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_reporting_v0545.py -q`

---

### Task 6: 融合回归、版本与交付

**Files:**
- Modify: `workflow/__init__.py`
- Modify: `app/__init__.py`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `install.py` only if it contains a literal fallback version
- Create: `MODIFIED_FILES_V0545.md`
- Create: `PYTHON_TEST_REPORT_V0545.md`

**Interfaces:**
- Consumes: Tasks 1–5 全部模块。
- Produces: AutoGMX 0.5.45 源码包、SHA256 和准确测试记录。

- [ ] **Step 1: 增加融合保护测试**

验证旧单组分 `solution_definition`/`salt_definition` 输出不变；新多组分配置可规划，但请求旧构建器可执行配置时得到明确 `ConfigurationError`，不能静默只取第一项。

- [ ] **Step 2: 运行聚焦测试和编译检查**

Run: `.\.test-venv\Scripts\python.exe -m compileall -q workflow app md_workflow.py`

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_solution_catalog_v0545.py tests/test_solution_schema_v0545.py tests/test_solution_planner_composition_v0545.py tests/test_solution_planner_electrolytes_v0545.py tests/test_solution_reporting_v0545.py tests/test_solution_v051.py -q`

- [ ] **Step 3: 运行完整回归**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest -q`

- [ ] **Step 4: 更新版本和准确测试文档**

把当前版本源统一更新为 `0.5.45`，报告记录实际通过/失败/跳过数量，不沿用历史数字。

- [ ] **Step 5: 生成唯一正式源码包和 SHA256**

发布目录只包含 `AutoGMX-Source-v0.5.45.zip` 与 `AutoGMX-Source-v0.5.45.zip.sha256`；排除 `.test-venv`、`.pytest_cache`、`__pycache__`、`*.pyc`、旧 ZIP/SHA、运行环境和用户项目结果。

