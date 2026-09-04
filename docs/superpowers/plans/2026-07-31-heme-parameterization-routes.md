# Heme Parameterization Routes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add three visible, resumable and scientifically gated heme routes—reviewed force-field template, MCPB.py + QM, and GROMACS–CP2K QM/MM—with route comparison, environment status and measured ETA.

**Architecture:** Keep `workflow/heme.py` as the structure/chemistry authority, reuse the existing generic workflow state machine and `CommandRunner`, and add focused template, MCPB and QM/MM executors. Each heme center gets an isolated route workspace under the user-selected parameterization directory; verified route artifacts are referenced from the MD project rather than copied over existing project data.

**Tech Stack:** Python 3.10+, PySide6, PyYAML, GROMACS 2020+ capability probing, AmberTools/MCPB.py in the existing WSL/Miniforge environment, optional user-licensed Gaussian, and GROMACS linked to CP2K 8.1+ for QM/MM.

## Global Constraints

- Preserve existing per-center route IDs: `forcefield-template`, `mcpb`, `qmmm`, and `exclude`.
- Preserve AutoGMX ordinary-workflow compatibility with GROMACS 2020+; enable QM/MM only after actual CP2K capability or smoke-test evidence.
- Do not download, redistribute or bypass licenses for Gaussian or other restricted QM programs.
- Do not treat ACPYPE/GAFF output as an Fe-center parameter set.
- Do not silently change a user's selected route or overwrite existing projects, trajectories, topology files or checkpoints.
- Use `CommandRunner` argument arrays; never interpolate user paths or settings into an untrusted shell command.
- Store parameterization files under `project.parameterization_output_directory`, outside the MD output directory.
- A QM/MM route requires a verified base MM topology from a reviewed template, completed MCPB run or reviewed import.
- Every expensive result is reused only when configuration, executable identity, input fingerprints and output fingerprints match.
- Deliver one source ZIP and one matching SHA256 file after all tests pass.
- The source tree is not currently a Git repository. Each task retains a commit boundary, but execution must not initialize Git without user authorization.
- When Git is unavailable, append the task number and completion timestamp to `docs/superpowers/plans/2026-07-31-heme-parameterization-routes.execution.log`; this is the exact implementation-boundary log referenced below.

---

## File Map

**Create**

- `workflow/heme_plan.py`: route metadata, recommendation and availability decisions; no subprocesses.
- `workflow/heme_runner.py`: per-center route definitions, isolated workspaces and generic state-machine orchestration.
- `workflow/heme_mcpb.py`: MCPB input generation, verified stage commands, Gaussian/manual QM handoff, Amber-to-GROMACS conversion.
- `workflow/heme_qmmm.py`: base-topology checks, QM group/index creation, CP2K MDP/input generation, smoke test and production continuation.
- `workflow/heme_validation.py`: shared/template/MCPB/QM-MM artifact validation and machine-readable evidence.
- `tests/test_heme_route_plan_v0591.py`: route model, recommendation and environment requirement tests.
- `tests/test_heme_route_runner_v0591.py`: state-machine, template selection, MCPB and resume tests with fake executables.
- `tests/test_heme_qmmm_v0591.py`: CP2K capability, base topology and generated-command tests.
- `tests/test_heme_route_gui_v0591.py`: route-card layout, configuration round trip and visible status tests.
- `tests/test_heme_route_integration_v0591.py`: CLI/pipeline sequencing and failure/recovery tests.
- `MODIFIED_FILES_V0591.md`: release file manifest.

**Modify**

- `workflow/state_machine/engine.py`: persist intentional blocked nodes and retry them only on a later explicit run.
- `workflow/state_machine/__init__.py`: export `WorkflowBlocked` with the other public state-machine types.
- `workflow/state_machine/capabilities.py`: tri-state CP2K capability.
- `workflow/environment.py`, `workflow/wsl_backend.py`: discover `MCPB.py` and `parmed` in native/WSL environments.
- `installer/wsl_ligand_installer.py`: verify MCPB.py/ParmEd as part of the AmberTools environment.
- `workflow/project_requirements.py`: express MCPB, external QM and CP2K requirements separately.
- `workflow/config.py`: normalize new heme paths and per-center route fields.
- `workflow/heme.py`: consume completed route evidence instead of permanently blocking MCPB/QM-MM.
- `workflow/pipeline.py`: run heme preparation before topology construction and dispatch QM/MM projects correctly.
- `workflow/progress.py`: parse heme workflow progress and calculate route ETA ranges.
- `app/gui/heme_panel.py`: route cards, route-specific settings, status, advantages, limitations and ETA.
- `app/gui/main_window.py`: pass pH, run route environment checks, sequence heme preparation before validation and display progress.
- `md_workflow.py`: add the `heme` command and resumable failure reporting.
- `version.py`, `pyproject.toml`, `MODIFICATION_NOTES.md`: 0.5.91 release metadata.

---

### Task 1: Resumable blocked nodes and pure route planning

**Files:**

- Create: `workflow/heme_plan.py`
- Modify: `workflow/state_machine/engine.py`
- Modify: `workflow/state_machine/__init__.py`
- Test: `tests/test_heme_route_plan_v0591.py`
- Test: `tests/test_md_state_machine_v0541.py`

**Interfaces:**

- Produces: `WorkflowBlocked(detail: str, remediation: str)`.
- Produces: `HemeRouteOption(id, title, applicability, advantages, limitations, automation, eta_low_seconds, eta_high_seconds, status, status_detail)`.
- Produces: `route_options(center, capabilities, objective) -> Sequence[HemeRouteOption]`.
- Produces: `recommend_route(options) -> str | None`.

- [ ] **Step 1: Write failing state-machine and route-choice tests**

```python
def test_blocked_node_is_persisted_and_can_retry_on_next_explicit_run(tmp_path):
    attempts = 0
    def gated(context):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise WorkflowBlocked("Gaussian executable is missing", "Select an executable")
        output = context.project_root / "result.dat"
        output.write_text("ok", encoding="utf-8")
        return ExecutionResult((output,), "QM result accepted")

    definition = WorkflowDefinition(
        "heme_test", "heme", 1,
        (NodeDefinition("qm", "qm", "QM"),),
    )
    engine = WorkflowEngine(tmp_path, definition, {"qm": gated})
    engine.initialize()
    with pytest.raises(WorkflowBlocked):
        engine.run()
    assert WorkflowStore(tmp_path).read_state()["nodes"]["qm"]["status"] == "blocked"
    engine.run()
    assert WorkflowStore(tmp_path).read_state()["nodes"]["qm"]["status"] == "passed"


def test_route_recommendation_prefers_exact_template_then_mcpb_then_qmmm():
    center = {"state_confirmed": True, "oxidation_state": 3, "spin_state": "low"}
    template = route_options(center, {"template_exact": True}, "structure-md")
    assert recommend_route(template) == "forcefield-template"
    custom = route_options(center, {"template_exact": False, "mcpb": True}, "structure-md")
    assert recommend_route(custom) == "mcpb"
    reaction = route_options(center, {"cp2k": True, "base_topology": True}, "reaction")
    assert recommend_route(reaction) == "qmmm"
```

- [ ] **Step 2: Run the focused tests and verify the missing interfaces fail**

Run: `python -m pytest tests/test_heme_route_plan_v0591.py tests/test_md_state_machine_v0541.py -q`

Expected: FAIL because `WorkflowBlocked`, `route_options` and `recommend_route` do not exist.

- [ ] **Step 3: Add intentional blocking semantics**

```python
class WorkflowBlocked(RuntimeError):
    def __init__(self, detail: str, remediation: str) -> None:
        super().__init__(detail)
        self.detail = str(detail)
        self.remediation = str(remediation)


# In WorkflowEngine.refresh_ready(), include NodeStatus.BLOCKED in the statuses
# eligible for a later explicit run. In run_node(), catch before Exception:
except WorkflowBlocked as exc:
    self.store.transition(
        node_id, NodeStatus.BLOCKED,
        detail=exc.detail,
        error={"type": "WorkflowBlocked", "message": exc.detail,
               "remediation": exc.remediation},
    )
    raise
```

Import and include `WorkflowBlocked` in `workflow/state_machine/__init__.py.__all__` so callers and tests use the public state-machine interface.

- [ ] **Step 4: Add immutable route metadata and deterministic recommendation**

```python
@dataclass(frozen=True)
class HemeRouteOption:
    id: str
    title: str
    applicability: str
    advantages: Sequence[str]
    limitations: Sequence[str]
    automation: str
    eta_low_seconds: float
    eta_high_seconds: float
    status: str
    status_detail: str


def recommend_route(options: Sequence[HemeRouteOption]) -> str | None:
    available = {item.id: item for item in options if item.status in {"available", "recommended"}}
    for route_id in ("forcefield-template", "mcpb", "qmmm"):
        if route_id in available and available[route_id].status == "recommended":
            return route_id
    return next((route_id for route_id in ("forcefield-template", "mcpb", "qmmm")
                 if route_id in available), None)
```

`route_options` must return all three routes even when blocked. It sets `unconfirmed` for every route until chemical state and pH/protonation confirmation are complete, recommends QM/MM only for the explicit `reaction` objective, and never mutates the center configuration.

- [ ] **Step 5: Run focused tests**

Run: `python -m pytest tests/test_heme_route_plan_v0591.py tests/test_md_state_machine_v0541.py -q`

Expected: PASS.

- [ ] **Step 6: Record the commit boundary**

If `git rev-parse --is-inside-work-tree` succeeds:

```powershell
git add workflow/heme_plan.py workflow/state_machine/engine.py workflow/state_machine/__init__.py tests/test_heme_route_plan_v0591.py tests/test_md_state_machine_v0541.py
git commit -m "feat: add resumable heme route planning"
```

Otherwise append `Task 1 complete; Git unavailable in supplied source tree` with an ISO-8601 timestamp to `docs/superpowers/plans/2026-07-31-heme-parameterization-routes.execution.log` and continue without creating a repository.

---

### Task 2: Capability detection and project requirements

**Files:**

- Modify: `workflow/state_machine/capabilities.py`
- Modify: `workflow/environment.py`
- Modify: `workflow/wsl_backend.py`
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `workflow/project_requirements.py`
- Modify: `workflow/heme_plan.py`
- Test: `tests/test_heme_route_plan_v0591.py`
- Test: `tests/test_project_environment_preflight_v0542.py`
- Test: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**

- Produces: `GromacsCapabilities.qmmm_cp2k: bool | None`.
- Produces: `ProjectEnvironmentRequirements.needs_mcpb_toolchain`, `.needs_external_qm`, `.needs_qmmm_cp2k`.
- Produces: `heme_route_capabilities(config: Mapping[str, Any], environment: Mapping[str, Any]) -> dict[str, dict[str, Any]]`.
- Consumes: per-center `route`, `mcpb.qm_engine`, and `qmmm.base_topology_mode`.

- [ ] **Step 1: Add failing CP2K and environment-requirement tests**

```python
def test_explicit_cp2k_build_status_is_parsed_but_absence_is_unknown():
    enabled = GromacsCapabilities.parse(
        "GROMACS version: 2026.2\nCP2K QM/MM support: enabled\n",
    )
    assert enabled.qmmm_cp2k is True
    old = GromacsCapabilities.parse("GROMACS version: 2025.1\n")
    assert old.qmmm_cp2k is None


def test_mcpb_and_qmmm_requirements_are_separate():
    config = {"heme": {"centers": {
        "h1": {"route": "mcpb", "mcpb": {"qm_engine": "gaussian"}},
        "h2": {"route": "qmmm", "qmmm": {"base_topology_mode": "forcefield-template"}},
    }}}
    result = project_environment_requirements(config)
    assert result.needs_ligand_toolchain
    assert result.needs_mcpb_toolchain
    assert result.needs_external_qm
    assert result.needs_qmmm_cp2k
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_heme_route_plan_v0591.py tests/test_project_environment_preflight_v0542.py tests/test_wsl_ligand_installer_v055.py -q`

Expected: FAIL on missing capability and requirement fields.

- [ ] **Step 3: Add tri-state CP2K parsing**

```python
def _enabled_field(value: str | None) -> bool | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"enabled", "yes", "on", "true"}:
        return True
    if normalized in {"disabled", "no", "off", "false", "none"}:
        return False
    return None


cp2k = _field(version_output, "CP2K QM/MM support") or _field(version_output, "CP2K support")
qmmm_cp2k = _enabled_field(cp2k)
```

Expose `qmmm_cp2k` in `to_dict()`. Do not infer `False` merely because GROMACS 2020–2025 omits the field; those builds remain `None` until the route smoke test supplies evidence.

- [ ] **Step 4: Extend the verified WSL AmberTools tool list**

```python
# workflow/wsl_backend.py
LIGAND_TOOLS = (
    "acpype", "antechamber", "parmchk2", "tleap", "obabel", "MCPB.py", "parmed",
)

# installer/wsl_ligand_installer.py
REQUIRED_TOOLS = (
    "acpype", "antechamber", "parmchk2", "tleap", "obabel", "MCPB.py", "parmed",
)
```

Keep the existing `python=3.11 ambertools acpype openbabel` environment recipe; AmberTools supplies MCPB.py and ParmEd. A PASS cache is valid only when both additional commands are present.

- [ ] **Step 5: Extend project requirements without breaking old callers**

```python
@dataclass(frozen=True)
class ProjectEnvironmentRequirements:
    needs_ligand_toolchain: bool
    reasons: Sequence[str]
    needs_mcpb_toolchain: bool = False
    needs_external_qm: bool = False
    needs_qmmm_cp2k: bool = False
```

Set MCPB requirements only for selected heme centers. `qm_engine=manual` does not request an automatic external engine; it reports a recoverable manual handoff. A `qmmm` route always requests CP2K capability.

`heme_route_capabilities` combines exact template candidates, `optional_tools["MCPB.py"]`, `optional_tools["parmed"]`, configured QM executable availability, base-topology availability and tri-state `gromacs_capabilities["qmmm_cp2k"]`. It returns one row per route with `status` and `detail`; it does not install or execute anything.

- [ ] **Step 6: Run focused tests**

Run: `python -m pytest tests/test_heme_route_plan_v0591.py tests/test_project_environment_preflight_v0542.py tests/test_wsl_ligand_installer_v055.py -q`

Expected: PASS, including existing ACPYPE-only behavior.

- [ ] **Step 7: Record the commit boundary**

```powershell
git add workflow/state_machine/capabilities.py workflow/environment.py workflow/wsl_backend.py installer/wsl_ligand_installer.py workflow/project_requirements.py workflow/heme_plan.py tests
git commit -m "feat: detect MCPB and CP2K route capabilities"
```

Skip only when Git is unavailable, using the Task 1 logging rule.

---

### Task 3: Route-card GUI and per-center configuration

**Files:**

- Modify: `app/gui/heme_panel.py`
- Modify: `app/gui/main_window.py:666-667, 3548, 3711`
- Modify: `workflow/config.py:271-282`
- Test: `tests/test_heme_route_gui_v0591.py`
- Test: `tests/test_heme_workflow_v0565.py`

**Interfaces:**

- Produces: `HemeWorkflowPanel.set_route_capabilities(center_id, rows)`.
- Produces: `HemeWorkflowPanel.configuration(forcefield_family, ph=None)`.
- Preserves: `HemeWorkflowPanel.route` as a hidden compatibility control for existing saved-state and tests.

- [ ] **Step 1: Write failing GUI round-trip tests**

```python
def test_three_route_cards_show_tradeoffs_status_and_eta(qapp):
    panel = HemeWorkflowPanel()
    cards = panel.route_cards
    assert set(cards) == {"forcefield-template", "mcpb", "qmmm"}
    assert "优点" in cards["mcpb"].details.text()
    assert "预计" in cards["qmmm"].eta.text()
    panel.set_route_capabilities("component_2", {
        "forcefield-template": {"status": "available", "detail": "exact match"},
        "mcpb": {"status": "missing", "detail": "MCPB.py missing"},
        "qmmm": {"status": "unknown", "detail": "smoke test required"},
    })
    assert "MCPB.py missing" in cards["mcpb"].status.text()


def test_route_specific_configuration_round_trips(qapp):
    panel = configured_panel()
    panel.route_cards["mcpb"].button.click()
    panel.mcpb_engine.setCurrentIndex(panel.mcpb_engine.findData("manual"))
    panel.confirmed_ph.setValue(7.4)
    center = panel.configuration("amber", 7.4)["centers"]["component_2"]
    assert center["route"] == "mcpb"
    assert center["confirmed_ph"] == 7.4
    assert center["mcpb"]["qm_engine"] == "manual"
```

- [ ] **Step 2: Run GUI tests and verify failure**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_gui_v0591.py tests/test_heme_workflow_v0565.py -q`

Expected: FAIL on missing route cards and fields.

- [ ] **Step 3: Add a compact reusable route-card widget**

```python
class _RouteCard(QFrame):
    selected = Signal(str)

    def __init__(self, route_id: str, title: str, details: str, eta: str, parent=None):
        super().__init__(parent)
        self.route_id = route_id
        self.button = QRadioButton(title)
        self.status = QLabel("保存配置后检测环境")
        self.details = QLabel(details)
        self.eta = QLabel(eta)
        self.details.setWordWrap(True)
        self.button.toggled.connect(
            lambda checked: self.selected.emit(self.route_id) if checked else None
        )
```

Lay out the three cards in a responsive `QGridLayout` and keep `exclude` as a separate explicit apo checkbox/option. The visible text must use the approved advantages, limitations and initial ETA ranges. Do not remove the old `self.route` data model; hide it and synchronize it with the selected card.

- [ ] **Step 4: Add route-specific fields**

Add:

- common `multiplicity`, `confirmed_ph`, and parameter source;
- MCPB `qm_engine` (`manual`, `gaussian`), executable, method and basis;
- QM/MM base topology mode (`forcefield-template`, `mcpb`, `import`), imported topology/coordinates, QM group, charge, multiplicity, method (`PBE`, `BLYP`, `INPUT`) and optional CP2K input;
- a `检查三条路线环境` signal/button and status labels.

`_route_changed` enables only the selected route's controls. `_store` and `_target_changed` must preserve nested `mcpb` and `qmmm` mappings per center.

- [ ] **Step 5: Pass the project pH and normalize every path**

```python
# main_window.py
config["heme"] = self.heme_panel.configuration(
    system_family, float(config["environment"]["ph"]),
)
```

In `workflow/config.py`, resolve `template_directory`, `mcpb.qm_executable`, `qmmm.imported_topology`, `qmmm.imported_coordinates`, and `qmmm.cp2k_input` relative to the YAML file. Reject a `confirmed_ph` that differs from `environment.ph` unless the user reconfirms protonation.

- [ ] **Step 6: Run GUI and existing heme tests**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_gui_v0591.py tests/test_heme_workflow_v0565.py -q`

Expected: PASS and no regression to old per-center persistence.

- [ ] **Step 7: Record the commit boundary**

```powershell
git add app/gui/heme_panel.py app/gui/main_window.py workflow/config.py tests/test_heme_route_gui_v0591.py tests/test_heme_workflow_v0565.py
git commit -m "feat: add heme route comparison cards"
```

Skip only when Git is unavailable.

---

### Task 4: Isolated route orchestration and automatic template resolution

**Files:**

- Create: `workflow/heme_runner.py`
- Create: `workflow/heme_validation.py`
- Modify: `workflow/heme.py`
- Test: `tests/test_heme_route_runner_v0591.py`

**Interfaces:**

- Produces: `heme_route_workspace(config, center_id) -> Path`.
- Produces: `build_template_route_definition(center: Mapping[str, Any]) -> WorkflowDefinition`.
- Produces: `register_heme_route(route_id: str, definition_builder, executor_builder) -> None`.
- Produces: `run_heme_routes(config, path, atoms, components, environment, runner, phase="preflight") -> dict`.
- Produces: `resolve_template(center, environment) -> Path`.
- Produces: `validate_common_bundle(topology: Path, coordinates: Path, center: Mapping[str, Any]) -> dict[str, Any]` and `write_validation_evidence(path: Path, route: str, checks: Sequence[Mapping[str, Any]]) -> Path`.

- [ ] **Step 1: Write failing workspace, auto-template and non-overwrite tests**

```python
def test_route_workspace_is_outside_md_project(tmp_path):
    config = project_config(tmp_path)
    root = heme_route_workspace(config, "component_2")
    assert root.parent.parent == tmp_path / "parameters" / "heme"
    assert tmp_path / "md_project" not in root.parents


def test_exact_installed_template_is_selected_but_ambiguity_blocks(tmp_path):
    environment = installed_forcefields(tmp_path, count=1)
    assert resolve_template(configured_center(), environment).name.endswith(".ff")
    environment = installed_forcefields(tmp_path, count=2)
    with pytest.raises(WorkflowBlocked, match="multiple"):
        resolve_template(configured_center(), environment)
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_heme_route_runner_v0591.py -q`

Expected: FAIL because the runner and validators do not exist.

- [ ] **Step 3: Build one workflow definition per center**

```python
def build_template_route_definition(center: Mapping[str, Any]) -> WorkflowDefinition:
    common = NodeDefinition("chemistry_review", "chemistry_review", "化学状态确认", hard_gate=True)
    route_nodes = (
        NodeDefinition("template_resolve", "template_resolve", "匹配模板", (common.id,), hard_gate=True),
        NodeDefinition("template_validate", "template_validate", "验证模板", ("template_resolve",), hard_gate=True),
    )
    return WorkflowDefinition(
        id="heme_" + str(center["id"]), template_id="heme_forcefield_template",
        template_version=1, nodes=(common, *route_nodes),
    )
```

Register this builder and its executors under `forcefield-template`. `run_heme_routes` raises an intentional `WorkflowBlocked` for an unregistered route, so Task 4 remains runnable before Tasks 5 and 6 register their builders. Instantiate `WorkflowEngine` at `parameterization_output_directory/heme/<project-fingerprint>/<center-id>`. Reuse `ArtifactManifest` and the existing state/event files inside that isolated root.

- [ ] **Step 4: Resolve only exact, complete templates**

Scan the configured local `.ff` first, then GROMACS topology search directories. For each candidate, call the existing `_template_assets` checks and require the protein force-field family, heme residue, coordination model and special bonds to match. One passing candidate is selected; zero or multiple candidates raise `WorkflowBlocked` with actionable remediation.

- [ ] **Step 5: Add shared validation evidence**

```python
def write_validation_evidence(path: Path, *, route: str, checks: Sequence[Mapping[str, Any]]) -> Path:
    payload = {
        "schema_version": 1,
        "route": route,
        "status": "PASS" if all(row["status"] == "PASS" for row in checks) else "FAIL",
        "checks": [dict(row) for row in checks],
    }
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)
    return path
```

Common checks cover atom identity/order, unique moleculetype names, confirmed charge/spin/protonation, Fe coordination labels, finite numeric parameters and route-source metadata.

- [ ] **Step 6: Run route-runner tests**

Run: `python -m pytest tests/test_heme_route_runner_v0591.py tests/test_heme_workflow_v0565.py -q`

Expected: PASS.

- [ ] **Step 7: Record the commit boundary**

```powershell
git add workflow/heme_runner.py workflow/heme_validation.py workflow/heme.py tests/test_heme_route_runner_v0591.py
git commit -m "feat: orchestrate verified heme template routes"
```

Skip only when Git is unavailable.

---

### Task 5: MCPB.py execution, licensed-QM pause and verified resume

**Files:**

- Create: `workflow/heme_mcpb.py`
- Modify: `workflow/heme_runner.py`
- Modify: `workflow/heme_validation.py`
- Test: `tests/test_heme_route_runner_v0591.py`
- Test: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**

- Produces: `mcpb_node_definitions(dependency: str) -> Sequence[NodeDefinition]`.
- Produces: `mcpb_executors(center, atoms, component, runner, workspace) -> Mapping[str, NodeExecutor]`.
- Produces: `run_mcpb_route(center: Mapping[str, Any], model: McpbFiles, runner: CommandRunner, workspace: Path) -> McpbBundle`.
- Produces: `McpbBundle(prmtop, inpcrd, gromacs_topology, gromacs_coordinates, evidence)`.
- Consumes: verified `MCPB.py`, `tleap`, `parmed`; optional configured Gaussian executable or manual result import.

- [ ] **Step 1: Write failing MCPB command and pause/resume tests**

```python
def test_mcpb_stages_use_argument_arrays_and_manual_qm_blocks(tmp_path):
    runner = FakeRunner()
    center = configured_mcpb_center(qm_engine="manual")
    with pytest.raises(WorkflowBlocked, match="QM outputs"):
        run_mcpb_route(center, model_inputs(tmp_path), runner, tmp_path)
    assert [call.command[-2:] for call in runner.calls if "MCPB.py" in call.command[0]] == [
        ("-s", "1"), ("-s", "2"),
    ]
    assert all(isinstance(call.command, tuple) for call in runner.calls)


def test_manual_qm_outputs_resume_at_mcpb_stage_three(tmp_path):
    first = FakeRunner(materialize_until="qm_inputs")
    with pytest.raises(WorkflowBlocked):
        run_mcpb_route(configured_mcpb_center("manual"), model_inputs(tmp_path), first, tmp_path)
    write_reviewed_qm_outputs(tmp_path)
    second = FakeRunner(materialize_all=True)
    bundle = run_mcpb_route(configured_mcpb_center("manual"), model_inputs(tmp_path), second, tmp_path)
    assert any(call.command[-2:] == ("-s", "3") for call in second.calls)
    assert bundle.gromacs_topology.is_file()
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_heme_route_runner_v0591.py -k mcpb -q`

Expected: FAIL on missing MCPB implementation.

- [ ] **Step 3: Generate an audited MCPB project**

Generate `center_model.pdb`, MCPB input, residue mappings, charge/multiplicity record and README from the confirmed center. The node sequence is:

```python
@dataclass(frozen=True)
class McpbFiles:
    input_file: Path
    model_pdb: Path
    stage1_outputs: Sequence[Path]
    qm_inputs: Sequence[Path]
    qm_outputs: Sequence[Path]
    prmtop: Path
    inpcrd: Path


@dataclass(frozen=True)
class McpbBundle:
    prmtop: Path
    inpcrd: Path
    gromacs_topology: Path
    gromacs_coordinates: Path
    evidence: Path
```

```python
(
    NodeDefinition("mcpb_model", "mcpb_model", "建立金属中心模型", (dependency,)),
    NodeDefinition("mcpb_step1", "mcpb_step1", "MCPB step 1", ("mcpb_model",)),
    NodeDefinition("mcpb_step2", "mcpb_step2", "生成 QM 输入", ("mcpb_step1",)),
    NodeDefinition("mcpb_qm", "mcpb_qm", "QM 几何/Hessian/电荷", ("mcpb_step2",)),
    NodeDefinition("mcpb_step3", "mcpb_step3", "生成金属参数", ("mcpb_qm",)),
    NodeDefinition("mcpb_step4", "mcpb_step4", "生成 Amber 全体系", ("mcpb_step3",)),
    NodeDefinition("mcpb_convert", "mcpb_convert", "转换完整 GROMACS 体系", ("mcpb_step4",)),
    NodeDefinition("mcpb_validate", "mcpb_validate", "MCPB 科学校验", ("mcpb_convert",)),
)
```

Register `mcpb_node_definitions` and `mcpb_executors` under route ID `mcpb` through `register_heme_route`; this replaces the intentional unregistered-route block from Task 4.

- [ ] **Step 4: Execute MCPB stages with explicit expected outputs**

```python
runner.run(
    [mcpb, "-i", str(files.input_file), "-s", "1"], cwd=workspace,
    required_inputs=[files.input_file, files.model_pdb],
    expected_outputs=files.stage1_outputs,
)
runner.run(
    [mcpb, "-i", str(files.input_file), "-s", "2"], cwd=workspace,
    required_inputs=files.stage1_outputs, expected_outputs=files.qm_inputs,
)
```

For `qm_engine=manual`, write `QM_JOBS.json` with exact expected output filenames and raise `WorkflowBlocked`. On the next explicit run, fingerprints and MCPB parsers validate the imported results before stage 3.

- [ ] **Step 5: Support verified Gaussian execution without shell redirection**

Read each generated Gaussian input and call:

```python
result = runner.run(
    [executable], cwd=qm_directory, stdin=input_path.read_text(encoding="utf-8"),
    required_inputs=[input_path], timeout=float(center["mcpb"]["qm_timeout_seconds"]),
    allow_failure=True,
)
temporary_log.write_text(result.stdout + result.stderr, encoding="utf-8")
os.replace(temporary_log, output_log)
```

A non-zero exit, missing normal-termination marker or missing required checkpoint/Hessian output blocks the node. Do not use `<`, `>`, `bash -c` or `cmd /c`.

- [ ] **Step 6: Convert the complete Amber system, not isolated HEM**

After MCPB stages 3 and 4, require the complete `prmtop` and `inpcrd`. Generate a ParmEd command file:

```text
outparm system.top system.gro
quit
```

Run:

```python
runner.run(
    [parmed, "-O", "-p", str(prmtop), "-c", str(inpcrd), "-i", str(parmed_input)],
    cwd=convert_dir, required_inputs=[prmtop, inpcrd, parmed_input],
    expected_outputs=[gromacs_topology, gromacs_coordinates],
)
```

The validator compares atom order, total charge, Fe coordination, finite bonded parameters and a `gmx grompp` smoke test before emitting `McpbBundle`.

- [ ] **Step 7: Run MCPB and WSL tests**

Run: `python -m pytest tests/test_heme_route_runner_v0591.py tests/test_wsl_ligand_installer_v055.py -q`

Expected: PASS, including block → import → resume.

- [ ] **Step 8: Record the commit boundary**

```powershell
git add workflow/heme_mcpb.py workflow/heme_runner.py workflow/heme_validation.py tests/test_heme_route_runner_v0591.py tests/test_wsl_ligand_installer_v055.py
git commit -m "feat: automate resumable MCPB heme parameterization"
```

Skip only when Git is unavailable.

---

### Task 6: GROMACS–CP2K QM/MM preparation, smoke test and continuation

**Files:**

- Create: `workflow/heme_qmmm.py`
- Modify: `workflow/heme_runner.py`
- Modify: `workflow/heme_validation.py`
- Test: `tests/test_heme_qmmm_v0591.py`

**Interfaces:**

- Produces: `qmmm_node_definitions(dependency: str) -> Sequence[NodeDefinition]`.
- Produces: `prepare_qmmm_bundle(config, center, base_topology, base_coordinates, runner, output_dir) -> QmmmBundle`.
- Produces: `load_qmmm_bundle(config: Mapping[str, Any]) -> QmmmBundle`.
- Produces: `run_qmmm_bundle(bundle: QmmmBundle, runner: CommandRunner, gmx: str, resume: bool = True) -> dict[str, Any]`.
- Consumes: verified base topology and coordinates, user-confirmed QM region/charge/multiplicity, and GROMACS CP2K capability.

- [ ] **Step 1: Write failing base-topology, MDP and command tests**

```python
def test_qmmm_requires_verified_base_topology(tmp_path):
    with pytest.raises(WorkflowBlocked, match="base MM topology"):
        prepare_qmmm_bundle(
            qmmm_project_config(tmp_path), configured_qmmm_center(),
            None, None, FakeRunner(), tmp_path,
        )


def test_qmmm_mdp_and_grompp_include_confirmed_group_charge_spin(tmp_path):
    runner = FakeGromacsRunner(cp2k=True)
    bundle = prepare_qmmm_bundle(
        qmmm_project_config(tmp_path),
        qmmm_center(qm_charge=-1, qm_multiplicity=6, qm_method="PBE"),
        valid_topology(tmp_path), valid_coordinates(tmp_path), runner, tmp_path / "qmmm",
    )
    mdp = bundle.mdp.read_text(encoding="utf-8")
    assert "qmmm-cp2k-active = yes" in mdp
    assert "qmmm-cp2k-qmcharge = -1" in mdp
    assert "qmmm-cp2k-qmmultiplicity = 6" in mdp
    assert any(call.command[1] == "grompp" and "-n" in call.command for call in runner.calls)
```

- [ ] **Step 2: Run tests and verify failure**

Run: `python -m pytest tests/test_heme_qmmm_v0591.py -q`

Expected: FAIL on missing QM/MM module.

- [ ] **Step 3: Validate the base topology source**

Define the bundle before validating it:

```python
@dataclass(frozen=True)
class QmmmBundle:
    root: Path
    topology: Path
    coordinates: Path
    index: Path
    mdp: Path
    tpr: Path
    custom_cp2k_input: Path | None
    evidence: Path
```

Register `qmmm_node_definitions` and the QM/MM executor builder under route ID `qmmm` through `register_heme_route`; this replaces the intentional unregistered-route block from Task 4.

Split its execution into two explicit phases: `preflight` verifies or produces the selected base topology source, while `post-system` builds the QM group, TPR and smoke test only after AutoGMX has prepared the complete solvated system. The preflight command must not block merely because post-system coordinates do not exist yet.

Accept exactly one of:

- passing template-route topology evidence;
- passing `McpbBundle` evidence;
- imported complete `.top`/`.gro` pair whose hashes and shared validation pass.

Reject a bare heme ITP, missing coordinates or an ordinary ACPYPE ligand directory.

- [ ] **Step 4: Build and verify the QM atom group**

Create the default group from the heme residue plus confirmed axial-ligand residues, map it against the prepared GRO by residue/atom identity, write an `.ndx`, and include a human-readable table of every QM atom. If mapping is not one-to-one, raise `WorkflowBlocked` and require a reviewed imported index group.

- [ ] **Step 5: Generate official CP2K-interface MDP options**

```python
qmmm_options = {
    "qmmm-cp2k-active": "yes",
    "qmmm-cp2k-qmgroup": group_name,
    "qmmm-cp2k-qmmethod": method,
    "qmmm-cp2k-qmcharge": int(qm_charge),
    "qmmm-cp2k-qmmultiplicity": int(qm_multiplicity),
}
```

Allow `PBE`, `BLYP` or `INPUT`. For `INPUT`, require the selected CP2K input and pass `-qmi <path>` to `gmx grompp`. Reject incremental `@INCLUDE`, non-`ENERGY_FORCE` run types, or missing charge/multiplicity/coordinate directives before invoking GROMACS.

- [ ] **Step 6: Use an actual smoke test as the authoritative pre-2026 capability gate**

Run `gmx grompp` and a short `gmx mdrun -nsteps 10` in an isolated `smoke/` directory. Parse the log for finite `Quantum En.`, finite forces and normal completion. An explicit `qmmm_cp2k=False` blocks before execution; `None` attempts the isolated smoke test and records its result as capability evidence.

- [ ] **Step 7: Add resumable production commands**

At the end of the smoke-test node, atomically write `qmmm_bundle.json` containing every `QmmmBundle` path and its fingerprint. Load it deterministically from the selected center workspace:

```python
def load_qmmm_bundle(config: Mapping[str, Any]) -> QmmmBundle:
    centers = config.get("heme", {}).get("centers", {})
    selected = [
        (str(center_id), dict(center))
        for center_id, center in centers.items()
        if isinstance(center, Mapping) and center.get("route") == "qmmm"
    ]
    if len(selected) != 1:
        raise ValidationError("Exactly one coherent QM/MM center is required")
    center_id, _center = selected[0]
    manifest = heme_route_workspace(config, center_id) / "qmmm_bundle.json"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    return QmmmBundle(**{
        key: Path(value) if value is not None else None
        for key, value in payload["bundle"].items()
    })
```

Then build the production command:

```python
command = [gmx, "mdrun", "-deffnm", "qmmm"]
if checkpoint.is_file():
    command.extend(["-cpi", str(checkpoint), "-append"])
runner.run(
    command, cwd=production_dir, required_inputs=[tpr],
    expected_outputs=[production_dir / "qmmm.gro", production_dir / "qmmm.edr"],
)
```

Warn that GROMACS releases before the 2026 checkpoint enhancement do not preserve every QM-subsystem centering detail as robustly as current releases. The route remains available only after the smoke test and records the exact GROMACS/CP2K version.

- [ ] **Step 8: Run QM/MM tests**

Run: `python -m pytest tests/test_heme_qmmm_v0591.py -q`

Expected: PASS for supported, unknown-with-smoke and explicitly unsupported cases.

- [ ] **Step 9: Record the commit boundary**

```powershell
git add workflow/heme_qmmm.py workflow/heme_runner.py workflow/heme_validation.py tests/test_heme_qmmm_v0591.py
git commit -m "feat: add gated CP2K QM/MM heme route"
```

Skip only when Git is unavailable.

---

### Task 7: CLI, preflight and MD/QM-MM dispatch integration

**Files:**

- Modify: `md_workflow.py:603-758`
- Modify: `workflow/heme.py:196-297`
- Modify: `workflow/pipeline.py:760-850, 1291-1660`
- Modify: `app/gui/main_window.py:4208-4310, 5050-5120`
- Test: `tests/test_heme_route_integration_v0591.py`
- Test: `tests/test_project_environment_preflight_v0542.py`

**Interfaces:**

- Produces: CLI `python md_workflow.py heme --config <project.yaml>`.
- Produces: `prepare_heme_routes(config, phase="preflight", force=False) -> dict` in `workflow/pipeline.py`.
- Produces: `load_center_route_evidence(config: Mapping[str, Any], center_id: str) -> dict[str, Any]` in `workflow/heme_runner.py`.
- Produces: `active_qmmm_center(config: Mapping[str, Any]) -> dict[str, Any] | None` in `workflow/heme.py`.
- Consumes: route evidence emitted by Tasks 4–6.

- [ ] **Step 1: Write failing CLI and GUI sequencing tests**

```python
def test_heme_command_runs_before_validate(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(
        pipeline, "prepare_heme_routes",
        lambda config, phase="preflight", force=False: calls.append(phase) or {},
    )
    assert md_workflow.main(["heme", "--config", str(project_yaml(tmp_path))]) == 0
    assert calls == ["preflight"]


def test_saved_mcpb_project_starts_heme_process_before_validate(qapp, monkeypatch, tmp_path):
    page = ProjectPage()
    config_path = project_yaml(tmp_path, route="mcpb")
    started = []
    monkeypatch.setattr(page, "_start_workflow_process", lambda *args, **kwargs: started.append(args))
    page._pending_preflight_config = (config_path, load_config(config_path))
    page._launch_heme_preparation(config_path)
    assert started[0][0][1:3] == ["heme", "--config"]
    assert started[0][1] == "heme-prepare"
```

- [ ] **Step 2: Run integration tests and verify failure**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_integration_v0591.py tests/test_project_environment_preflight_v0542.py -q`

Expected: FAIL because the CLI and sequencing methods do not exist.

- [ ] **Step 3: Add the resumable CLI command**

Add `heme` to the common config-command parser, include `--phase` with choices `preflight` and `post-system` plus `--force-recheck`, clear the existing stop request, and call:

```python
elif args.command == "heme":
    print(json.dumps(
        prepare_heme_routes(config, phase=args.phase, force=args.force_recheck),
        indent=2, ensure_ascii=False,
    ))
```

- [ ] **Step 4: Sequence environment → heme route → validation**

`ProjectPage._begin_saved_preflight` first satisfies the AmberTools requirement. It then starts the `heme` command whenever a selected center uses one of the three active routes. A successful `heme-prepare` process launches saved validation exactly once; blocked exit status leaves configuration and route workspace intact and displays remediation without an installation loop.

- [ ] **Step 5: Make preflight consume evidence instead of unconditional blockers**

Replace the current unconditional MCPB and QM/MM blocker strings in `evaluate_heme_workflow`:

```python
route_evidence = load_center_route_evidence(config, center["id"])
if route == "mcpb" and route_evidence.get("status") != "PASS":
    center_blockers.append(route_evidence.get("detail") or "MCPB route is not complete")
elif route == "qmmm" and route_evidence.get("status") != "PASS":
    center_blockers.append(route_evidence.get("detail") or "QM/MM route is not ready")
```

Template and MCPB evidence can allow classical topology construction. QM/MM evidence sets `execution_mode=qmmm`; it does not mark ordinary fixed-topology production as allowed.

Update `heme_template_directory(config)` to use an explicitly saved `template_directory` first and otherwise read the single exact auto-resolved directory from passing route evidence. Multiple resolved directories or missing evidence remain blocking; do not write the auto-selected path back into the user's YAML silently.

- [ ] **Step 6: Integrate completed MCPB/base-topology bundles**

When route evidence provides a complete topology and coordinates, `prepare_project` adopts them only after `validate_common_bundle` passes and records their exact fingerprints. It must not rebuild or overwrite the bundle. The ordinary topology builder remains unchanged for non-heme and template-route projects.

After `prepare_project` has created the complete solvated base system, call `prepare_heme_routes(config, phase="post-system")` for QM/MM projects. This second phase creates and smoke-tests the CP2K bundle; it is skipped for template and completed MCPB classical projects.

- [ ] **Step 7: Dispatch QM/MM runs explicitly**

Add a single-center guard:

```python
def active_qmmm_center(config: Mapping[str, Any]) -> dict[str, Any] | None:
    centers = config.get("heme", {}).get("centers", {})
    selected = [
        {"id": str(center_id), **dict(center)}
        for center_id, center in centers.items()
        if isinstance(center, Mapping) and center.get("route") == "qmmm"
    ]
    if len(selected) > 1:
        raise ValidationError("One whole-system QM/MM run cannot use multiple independent route definitions")
    return selected[0] if selected else None
```

```python
def run_project(config, from_stage=None, to_stage=None, *, force_checks=False):
    qmmm_center = active_qmmm_center(config)
    if qmmm_center is not None:
        if from_stage not in {None, "md"} or to_stage not in {None, "md"}:
            raise ValidationError("QM/MM route accepts only the prepared QM/MM production stage")
        validation = validate_project(config, require_gmx=True, force=force_checks)
        root, runner, checkpoints, environment = create_runtime(
            config, require_gmx=True, environment_override=validation["environment"],
        )
        bundle = load_qmmm_bundle(config)
        return [run_qmmm_bundle(
            bundle, runner, str(environment["gromacs_executable"]), resume=True,
        )]
    validation = validate_project(config, require_gmx=True, force=force_checks)
    root, runner, checkpoints, environment = create_runtime(
        config, require_gmx=True, environment_override=validation["environment"],
    )
    runtime_config = copy.deepcopy(dict(config))
    runtime_config.setdefault("runtime", {})["gromacs_capabilities"] = dict(
        environment.get("gromacs_capabilities") or {}
    )
    return run_simulations(
        root, runtime_config, runner, str(environment["gromacs_executable"]), checkpoints,
        from_stage=from_stage, to_stage=to_stage,
    )
```

Do not allow a mixed project containing one qmmm center and another center requesting ordinary production unless the configuration identifies one coherent whole-system execution mode.

- [ ] **Step 8: Run integration and legacy preflight tests**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_integration_v0591.py tests/test_project_environment_preflight_v0542.py tests/test_heme_workflow_v0565.py -q`

Expected: PASS.

- [ ] **Step 9: Record the commit boundary**

```powershell
git add md_workflow.py workflow/heme.py workflow/pipeline.py app/gui/main_window.py tests/test_heme_route_integration_v0591.py tests/test_project_environment_preflight_v0542.py
git commit -m "feat: integrate heme routes with project preflight"
```

Skip only when Git is unavailable.

---

### Task 8: Route progress, dynamic ETA and visible failure logs

**Files:**

- Modify: `workflow/progress.py`
- Modify: `app/gui/main_window.py:4819-5040`
- Modify: `app/gui/heme_panel.py`
- Test: `tests/test_heme_route_integration_v0591.py`
- Test: `tests/test_heme_route_gui_v0591.py`

**Interfaces:**

- Produces: `HemeRouteProgress(center_id, route, stage, completed, total, percent, eta_low_seconds, eta_high_seconds, detail)`.
- Produces: `collect_heme_route_progress(config: Mapping[str, Any]) -> Sequence[HemeRouteProgress]`.
- Consumes: `WorkflowStore` node progress and command-log timestamps.

- [ ] **Step 1: Write failing ETA and persistent-display tests**

```python
def test_mcpb_eta_uses_completed_qm_cycles(tmp_path):
    write_heme_state(tmp_path, route="mcpb", completed=8, total=20, elapsed=400)
    progress = collect_heme_route_progress(config_for(tmp_path))[0]
    assert progress.percent == pytest.approx(40.0)
    assert progress.eta_low_seconds > 0
    assert progress.eta_high_seconds >= progress.eta_low_seconds


def test_heme_progress_bar_keeps_numeric_eta_visible(qapp, tmp_path, monkeypatch):
    page = ProjectPage()
    page.run_mode = "heme-prepare"
    monkeypatch.setattr(gui, "collect_heme_route_progress", lambda config: (sample_progress(),))
    page._update_progress()
    assert "预计剩余" in page.progress.format()
    assert "计算中" not in page.progress.format()
```

- [ ] **Step 2: Run focused tests and verify failure**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_integration_v0591.py tests/test_heme_route_gui_v0591.py -k "eta or progress" -q`

Expected: FAIL on missing progress collector.

- [ ] **Step 3: Add route-stage weighting and measured ETA**

```python
@dataclass(frozen=True)
class HemeRouteProgress:
    center_id: str
    route: str
    stage: str
    completed: float
    total: float
    percent: float
    eta_low_seconds: float | None
    eta_high_seconds: float | None
    detail: str
```

Use fixed initial ranges only before measurements:

```python
ROUTE_STAGE_WEIGHTS = {
    "forcefield-template": {"template_resolve": 0.35, "template_validate": 0.65},
    "mcpb": {"mcpb_model": 0.05, "mcpb_step1": 0.08, "mcpb_step2": 0.07,
             "mcpb_qm": 0.65, "mcpb_step3": 0.05, "mcpb_step4": 0.04,
             "mcpb_convert": 0.03, "mcpb_validate": 0.03},
    "qmmm": {"qmmm_base": 0.10, "qmmm_input": 0.10, "qmmm_single_point": 0.35,
              "qmmm_smoke": 0.45},
}
```

For growing QM iteration counts, compute a rate from at least two samples and show a low/high interval. When progress is temporarily unreadable, retain the last numeric ETA with a `进度暂未更新` suffix rather than reverting to no value.

- [ ] **Step 4: Display heme progress in both the main telemetry panel and selected route card**

When `run_mode == "heme-prepare"`, `_update_progress` uses the aggregate route percentage, shows current center/stage, estimated interval and finish range, and appends the last blocking remediation or failed-command log path. Keep the existing MD and analysis branches unchanged.

- [ ] **Step 5: Run progress tests**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_heme_route_integration_v0591.py tests/test_heme_route_gui_v0591.py -q`

Expected: PASS.

- [ ] **Step 6: Record the commit boundary**

```powershell
git add workflow/progress.py app/gui/main_window.py app/gui/heme_panel.py tests/test_heme_route_integration_v0591.py tests/test_heme_route_gui_v0591.py
git commit -m "feat: show measured heme route progress and ETA"
```

Skip only when Git is unavailable.

---

### Task 9: Scientific validation, compatibility regression and release

**Files:**

- Modify: `workflow/heme_validation.py`
- Modify: `workflow/diagnostics.py`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0591.md`
- Test: `tests/test_heme_route_integration_v0591.py`
- Test: all related and full test suites

**Interfaces:**

- Produces: `reports/heme_route_summary.json`, `reports/heme_route_summary.md`, route-specific validation evidence and actionable error diagnostics.
- Produces: AutoGMX 0.5.91 source archive and SHA256.

- [ ] **Step 1: Add end-to-end failure and success fixtures**

Cover:

```python
@pytest.mark.parametrize("failure", [
    "unconfirmed_ph", "template_ambiguity", "missing_mcpb", "missing_qm_license",
    "qm_nonconvergence", "charge_mismatch", "duplicate_moleculetype",
    "missing_base_topology", "cp2k_disabled", "qmmm_nan_force",
])
def test_route_failure_is_actionable_and_preserves_artifacts(failure, tmp_path):
    result = execute_fixture(failure, tmp_path)
    assert result.status in {"blocked", "failed"}
    assert result.remediation
    assert result.workspace.is_dir()
    assert not result.overwrote_existing_files
```

Add passing fixtures for exact template, MCPB manual-output resume, MCPB Gaussian fake execution, CP2K unknown → smoke PASS, and explicit CP2K unsupported.

- [ ] **Step 2: Run the new integration suite and repair every scientific-gate failure**

Run: `python -m pytest tests/test_heme_route_integration_v0591.py tests/test_heme_route_runner_v0591.py tests/test_heme_qmmm_v0591.py -q`

Expected: PASS.

- [ ] **Step 3: Add diagnostic mappings**

Map `WorkflowBlocked`, MCPB normal-termination failures, charge/multiplicity conflicts, template ambiguity, missing base topology and CP2K smoke failures to concise Chinese causes and next actions. Include the route workspace, evidence JSON and last command-log path in the error report.

- [ ] **Step 4: Run compatibility and legacy suites**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
python -m pytest tests/test_heme_workflow_v0565.py tests/test_md_state_machine_v0541.py tests/test_project_environment_preflight_v0542.py tests/test_wsl_ligand_installer_v055.py tests/test_resume_recovery_v0571.py tests/test_resume_dashboard_v0575.py -q
```

Expected: PASS.

- [ ] **Step 5: Compile the entire Python tree**

Run:

```powershell
python -c "from pathlib import Path; import py_compile; files=[p for p in Path('.').rglob('*.py') if not any(x in p.parts for x in ('.test-venv','.pytest_cache','__pycache__'))]; [py_compile.compile(str(p), doraise=True) for p in files]; print(f'compiled={len(files)}')"
```

Expected: prints a positive compiled count and exits 0.

- [ ] **Step 6: Run the full test suite**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest -q`

Expected: PASS with no newly introduced skip hiding a route test.

- [ ] **Step 7: Bump and document version 0.5.91**

Set both version sources to `0.5.91`. Add a top `MODIFICATION_NOTES.md` section explaining:

- three route cards and their automation boundaries;
- MCPB/CP2K environment checks;
- blocked/resume behavior;
- base MM topology requirement for QM/MM;
- scientific validation and ETA;
- no change to the numerical model of ordinary classical MD.

List every created/modified file and exact verification commands in `MODIFIED_FILES_V0591.md`.

- [ ] **Step 8: Build exactly one source archive and checksum**

Create `AutoGMX-Source-v0.5.91.zip` from the source tree while excluding `.test-venv`, `.pytest_cache`, `__pycache__`, `.autogmx_preview_sessions`, runtime projects and previous `dist` products. Write `AutoGMX-Source-v0.5.91.zip.sha256` with the lowercase SHA256 and archive filename. Verify by recomputing the hash and listing the ZIP once.

- [ ] **Step 9: Record the final commit boundary**

```powershell
git add workflow app installer tests md_workflow.py version.py pyproject.toml MODIFICATION_NOTES.md MODIFIED_FILES_V0591.md docs/superpowers
git commit -m "feat: release automated heme route workflows"
```

Skip only when Git is unavailable; do not initialize a repository merely to satisfy this step.
