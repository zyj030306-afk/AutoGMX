# AutoGMX 自动配体选择与 CUDA 100% 默认值实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新输入结构自动勾选全部小分子配体，并在确认 CUDA GROMACS 时把新项目 GPU 卸载强度默认设为 100%。

**Architecture:** 把默认配体 ID 计算放入 `workflow.components` 的纯函数，GUI 只消费结果并继续使用现有多选控件。GPU 默认值在 GUI、默认 YAML 和测速候选三个入口统一为 100；旧项目加载继续以已保存值覆盖初值。

**Tech Stack:** Python 3.10+、PySide6、PyYAML、pytest。

## Global Constraints

- 目标版本为 AutoGMX `0.5.46`，GROMACS 兼容下限仍为 2020。
- 只自动选择 `kind == "small-molecule ligand"` 且 `selectable` 的组分。
- 辅因子、金属、离子、水、缓冲剂、蛋白和核酸不得自动进入 Ligand 选择。
- GPU 100 只表示任务卸载策略，不保证驱动监控利用率为 100%。
- CPU 构建或 CUDA 未确认时不得自动启用 GPU。
- 旧项目保存的 GPU 目标值必须保留。
- 源码目录不是 Git 仓库，每个任务以聚焦测试通过为检查点，不生成虚假提交记录。

---

### Task 1: 纯函数计算默认小分子配体 ID

**Files:**
- Modify: `workflow/components.py:319-324`
- Modify: `tests/test_components.py`

**Interfaces:**
- Consumes: `Iterable[Component]`。
- Produces: `default_selected_ligand_ids(components: Iterable[Component]) -> list[str]`，保持输入顺序且不修改输入对象。

- [ ] **Step 1: 写失败测试**

```python
def test_default_selection_contains_only_all_small_molecule_ligands() -> None:
    components = [
        Component("protein", "Protein", "protein", "A", ["ALA"], ["1"], [1], 1, 1),
        Component("ligand_a", "Ligand A", "small-molecule ligand", "L", ["L01"], ["1"], [2], 1, 1),
        Component("cofactor", "HEM", "cofactor", "H", ["HEM"], ["1"], [3], 1, 1),
        Component("ligand_b", "Ligand B", "small-molecule ligand", "M", ["L02"], ["1"], [4], 1, 1),
        Component("ion", "Zinc", "ion", "Z", ["ZN"], ["1"], [5], 1, 1),
    ]
    assert default_selected_ligand_ids(components) == ["ligand_a", "ligand_b"]
```

同时断言 water、buffer/additive 和 nucleic acid 不在结果中，覆盖所有排除类型。

- [ ] **Step 2: 运行测试确认缺少接口而失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_components.py -q`

Expected: import/attribute failure for `default_selected_ligand_ids`。

- [ ] **Step 3: 实现最小纯函数**

```python
def default_selected_ligand_ids(components: Iterable[Component]) -> list[str]:
    """Return every selectable small-molecule ligand in input order."""
    return [
        component.id for component in components
        if component.selectable and component.kind == "small-molecule ligand"
    ]
```

- [ ] **Step 4: 运行组分测试**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_components.py tests/test_structure_multi_v051.py -q`

Expected: PASS；现有 `ligand_candidate_components` 仍包含可供用户主动选择的 cofactor。

---

### Task 2: GUI 扫描后自动勾选全部小分子

**Files:**
- Modify: `app/gui/main_window.py:20-35,2710-2756`
- Create: `tests/test_gui_safe_defaults_v0546.py`

**Interfaces:**
- Consumes: Task 1 的 `default_selected_ligand_ids` 和现有 `MultiComponentSelector.set_components(components, selected_ids)`。
- Produces: `_scan()` 成功后，候选列表保持全部可选择非聚合物，但 selected IDs 仅为全部小分子配体。

- [ ] **Step 1: 写扫描集成失败测试**

用 AST/源码结构检查 `_scan()` 必须调用纯函数，并把结果传给 `set_components`；另用 `MultiComponentSelector` 的现有 Qt 测试模式验证多个 ID 同时勾选：

```python
def test_scan_uses_all_small_molecule_ids_as_initial_selection() -> None:
    tree = ast.parse((ROOT / "app/gui/main_window.py").read_text(encoding="utf-8"))
    project_page = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ProjectPage")
    scan = next(node for node in project_page.body if isinstance(node, ast.FunctionDef) and node.name == "_scan")
    names = {
        node.func.id for node in ast.walk(scan)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "default_selected_ligand_ids" in names

def test_selector_checks_every_supplied_default_id() -> None:
    app = QApplication.instance() or QApplication([])
    selector = MultiComponentSelector()
    selector.set_components(components, {"ligand_a", "ligand_b"})
    assert selector.checked_ids() == ["ligand_a", "ligand_b"]
    selector.deleteLater()
    app.processEvents()
```

- [ ] **Step 2: 运行测试确认当前只选择无受体单分子而失败**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_gui_safe_defaults_v0546.py -q`

- [ ] **Step 3: 修改 `_scan()` 默认选择**

```python
ligand_candidates = ligand_candidate_components(self.components)
initial_ligand_ids = set(default_selected_ligand_ids(self.components))
self.ligand_component.set_components(ligand_candidates, initial_ligand_ids)
```

删除旧的“只有无受体且唯一候选才自动选择”分支。保留 `_component_selection_changed()`、盒推荐、电荷和身份刷新顺序。

- [ ] **Step 4: 验证取消选择后不被保存阶段重新加入**

测试直接设置 selector 勾选状态后调用现有配置收集入口，断言 `components.ligands` 只包含仍勾选 ID。不得在 `_save` 或 `_collect_config` 中调用默认选择函数。

- [ ] **Step 5: 运行 GUI 与多配体回归**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_gui_safe_defaults_v0546.py tests/test_qt_md_controls_v0537.py tests/test_primary_ligand_selection.py tests/test_component_export_v0534.py -q`

---

### Task 3: CUDA 条件化的 100% 初值

**Files:**
- Modify: `app/gui/main_window.py:809-865`
- Modify: `configs/default.yaml:140-160`
- Modify: `workflow/benchmark.py:80-120`
- Modify: `tests/test_gui_safe_defaults_v0546.py`
- Modify: `tests/test_gromacs_benchmark_v0523.py`
- Modify: `tests/test_main_window_startup_v0514.py`

**Interfaces:**
- Consumes: `_installed_gromacs_has_cuda()` 和 `gpu_offload_policy(100)`。
- Produces: CUDA 新项目为 `use_gpu=True, gpu_target_percent=100`；非 CUDA 为 `use_gpu=False`。

- [ ] **Step 1: 写三个默认值失败测试**

```python
def test_packaged_gpu_target_default_is_100() -> None:
    config = load_yaml(default_config_path())
    assert config["hardware"]["gpu_target_percent"] == 100

def test_gui_gpu_target_initial_value_is_100() -> None:
    source = (ROOT / "app/gui/main_window.py").read_text(encoding="utf-8")
    assert "self.gpu_target_percent.setValue(100)" in source

def test_gpu_priority_benchmark_candidate_uses_100() -> None:
    candidate = next(item for item in benchmark_candidates(_config()) if item.policy == "gpu-priority")
    assert candidate.gpu_target_percent == 100
```

- [ ] **Step 2: 运行测试确认当前 90 失败**

Run: `.\.test-venv\Scripts\python.exe -m pytest tests/test_gui_safe_defaults_v0546.py tests/test_gromacs_benchmark_v0523.py tests/test_main_window_startup_v0514.py -q`

- [ ] **Step 3: 统一新项目初值和测速候选**

把 GUI `setValue(90)`、默认 YAML `gpu_target_percent: 90`、benchmark 的默认读取 90 和 GPU 优先候选 90 改为 100。混合策略仍保留原有 40–79 档位。

- [ ] **Step 4: 增加 CUDA/CPU 条件测试**

```python
def test_cuda_detection_controls_checkbox_not_the_numeric_default(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(module, "_installed_gromacs_has_cuda", lambda: False)
    page = ProjectPage()
    assert not page.gpu.isChecked()
    assert not page.gpu_target_percent.isEnabled()
    assert page.gpu_target_percent.value() == 100
    page.deleteLater()
    app.processEvents()
```

再以返回 True 构造页面，断言 checkbox 和控件启用。使用临时安装记录，不修改用户 runtime。

- [ ] **Step 5: 验证旧项目恢复值**

用 `deep_merge(load_yaml(default_config_path()), {"hardware": {"gpu_target_percent": 60}})` 模拟旧项目覆盖默认值，断言合并结果仍为 60；再通过现有续跑配置测试确认运行时读取项目值。新建页面不负责编辑已有项目，因此不增加不存在的“旧项目载入编辑器”行为。

- [ ] **Step 6: 运行资源/GPU/测速回归**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_gui_safe_defaults_v0546.py tests/test_gromacs_benchmark_v0523.py tests/test_resource_control_v0517.py tests/test_gromacs_cpu_cuda_proxy_v0512.py tests/test_main_window_startup_v0514.py -q`

---

### Task 4: 本子系统编译与回归检查点

**Files:**
- Modify: `docs/superpowers/plans/2026-07-27-auto-ligand-gpu-defaults-implementation.md` only to mark completed checkboxes after evidence exists

**Interfaces:**
- Consumes: Tasks 1–3。
- Produces: 可独立通过测试的界面默认行为；版本和发布包由 WSL 修复计划最终任务统一处理。

- [ ] **Step 1: 编译检查**

Run: `.\.test-venv\Scripts\python.exe -m compileall -q workflow app`

- [ ] **Step 2: 聚焦测试**

Run: `$env:QT_QPA_PLATFORM='offscreen'; .\.test-venv\Scripts\python.exe -m pytest tests/test_components.py tests/test_gui_safe_defaults_v0546.py tests/test_gromacs_benchmark_v0523.py tests/test_resource_control_v0517.py tests/test_main_window_startup_v0514.py -q`

- [ ] **Step 3: 记录检查点**

在实施记录中写入实际通过数量和耗时；若任何测试失败，不进入 WSL 修复或版本打包。
