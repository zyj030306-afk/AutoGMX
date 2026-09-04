# Time Units and VMD Probe Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make saved production durations such as `100 ns` work through every preflight/expert execution path, and make Windows VMD validation terminate predictably without changing graphical trajectory viewing.

**Architecture:** Keep project YAML backward-compatible with numeric and unit-bearing time values, but normalize to numeric nanoseconds only at interfaces that require numbers. Replace the VMD stdin/EOF probe with a temporary Tcl script that prints a unique marker and version, then calls `quit`; invoke it with an argument array and a bounded 60-second timeout.

**Tech Stack:** Python 3.10+, PySide6, existing `workflow.config.time_to_ps`, GROMACS workflow DAG, VMD Tcl, pytest with Qt offscreen.

## Global Constraints

- Preserve the physical duration: `100`, `100 ns`, and `0.1 us` must all mean 100 ns.
- Do not change force fields, equilibration settings, replicas, CPU/GPU choices, analysis settings, or user project results.
- Keep existing numeric YAML accepted; do not rewrite all configuration values into a new schema.
- Invalid time text must raise a clear validation error instead of being guessed or silently replaced.
- Use argument arrays for every external command; do not add `shell=True` or command-string concatenation.
- VMD validation may briefly show its text console on Windows, as approved; the actual graphical VMD launch remains unchanged.
- Do not download, install, or upgrade VMD as part of this repair.
- Always remove the temporary Tcl probe after success, failure, or timeout.
- The source directory is not a Git repository; replace commit steps with explicit test/report checkpoints.

---

### Task 1: Lock the production-time compatibility contract with failing tests

**Files:**
- Create: `tests/test_time_units_v0543.py`
- Reference: `workflow/config.py`
- Reference: `workflow/state_machine/compiler.py`
- Reference: `workflow/simulation.py`
- Reference: `app/gui/workflow_graph.py`
- Reference: `app/gui/main_window.py`

- [ ] **Step 1: Add template compilation regression cases**

```python
@pytest.mark.parametrize("value", [100, "100 ns", "0.1 us"])
def test_standard_template_normalizes_production_duration_to_ns(value):
    config = load_yaml(default_config_path())
    config["simulation"]["production_time_ns"] = value
    definition = compile_workflow_definition(config)
    durations = [node.params["duration_ns"] for node in definition.nodes if node.kind == "production_md"]
    assert durations and set(durations) == {100.0}
```

- [ ] **Step 2: Add expert runtime and preview regression cases**

```python
def test_expert_runtime_accepts_unit_string_from_project_config():
    config = _expert_config_with_md_node(duration_ns=None)
    config["simulation"]["production_time_ns"] = "100 ns"
    definition = compile_workflow_definition(config)
    runtime = _stage_runtime_config(config, definition, "md", 1)
    assert runtime["simulation"]["production_time_ns"] == 100.0


def test_expert_preview_accepts_unit_string_from_project_config(qtbot):
    editor = WorkflowGraphEditor()
    qtbot.addWidget(editor)
    editor.project_config = _config_with_production_time("100 ns")
    preview = editor._node_execution_preview(_production_node_without_duration())
    assert "nsteps" in preview
```

- [ ] **Step 3: Add existing-project GUI load regression**

Create a small `ProjectPage`/workflow-page test using the existing Qt fixture, apply a configuration whose `simulation.production_time_ns` is `"100 ns"`, and assert that the duration control displays `100` with unit `ns` without raising.

- [ ] **Step 4: Run the focused tests and verify the four direct-float failures**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_time_units_v0543.py -q
```

Expected: FAIL at the existing direct `float("100 ns")` boundaries before implementation.

---

### Task 2: Normalize production time at all numeric boundaries

**Files:**
- Modify: `workflow/state_machine/compiler.py`
- Modify: `workflow/simulation.py`
- Modify: `app/gui/workflow_graph.py`
- Modify: `app/gui/main_window.py`
- Test: `tests/test_time_units_v0543.py`

- [ ] **Step 1: Normalize template-node parameters**

Import the existing parser and replace the direct float conversion:

```python
from ..config import time_to_ps

production_time_ns = time_to_ps(
    sim.get("production_time_ns", 100), default_unit="ns",
) / 1000.0
```

Use `production_time_ns` for every generated `production_md` node.

- [ ] **Step 2: Normalize expert runtime-node parameters**

In `_stage_runtime_config`, parse either the node override or project fallback:

```python
value = params.get("duration_ns", sim.get("production_time_ns", 100))
sim["production_time_ns"] = time_to_ps(value, default_unit="ns") / 1000.0
```

- [ ] **Step 3: Normalize expert MDP/command preview parameters**

Apply the same conversion in `WorkflowGraphEditor._node_execution_preview` before calling `render_mdp`, so selecting an MD node cannot fail when the saved project uses `100 ns`.

- [ ] **Step 4: Normalize existing-project values before populating controls**

In `ProjectPage._apply_selected_workflow_template`, convert the loaded value through `time_to_ps(..., default_unit="ns") / 1000.0` before `duration_value.setValue(...)`.

- [ ] **Step 5: Audit remaining direct production-time conversions**

Run:

```powershell
rg -n "float\([^\n]*production_time_ns|production_time_ns[^\n]*float" workflow app
```

Any remaining match must either be changed to unit-aware parsing or documented as already-normalized internal data.

- [ ] **Step 6: Run the time-unit tests**

Run the focused command from Task 1.

Expected: PASS, including numeric, `ns`, and `us` inputs across compilation, preview, runtime, and GUI load.

---

### Task 3: Lock the terminating VMD probe contract with failing tests

**Files:**
- Modify: `tests/test_vmd_integration_v0540.py`
- Modify: `analysis/vmd_integration.py`

- [ ] **Step 1: Replace the stdin-probe expectations**

The fake runner must inspect the script while the validator is running:

```python
probe_path = None

def fake_run(command, **kwargs):
    nonlocal probe_path
    assert command[:4] == [str(executable.resolve()), "-dispdev", "text", "-e"]
    probe_path = Path(command[4])
    assert command[5:] == ["-eofexit"]
    script = probe_path.read_text(encoding="utf-8")
    assert "AUTOGMX_VMD_PROBE_OK" in script
    assert "vmdinfo version" in script
    assert "quit" in script
    assert "input" not in kwargs
    assert "creationflags" not in kwargs
    return SimpleNamespace(returncode=0, stdout="VMD version 1.9.4\nAUTOGMX_VMD_PROBE_OK\n", stderr="")

result = validate_vmd_executable(executable, run=fake_run)
assert result.validated
assert probe_path is not None and not probe_path.exists()
```

- [ ] **Step 2: Add a bounded-timeout cleanup regression**

```python
def fake_timeout(command, **kwargs):
    captured.append(Path(command[4]))
    raise subprocess.TimeoutExpired(command, kwargs["timeout"])

result = validate_vmd_executable(executable, run=fake_timeout)
assert not result.validated
assert "60" in result.detail
assert captured and not captured[0].exists()
```

- [ ] **Step 3: Run the VMD test and verify old command assumptions fail**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_vmd_integration_v0540.py -q
```

Expected: FAIL until the validator creates and executes the Tcl script.

---

### Task 4: Implement the VMD Tcl-file probe

**Files:**
- Modify: `analysis/vmd_integration.py`
- Test: `tests/test_vmd_integration_v0540.py`

- [ ] **Step 1: Create a private temporary Tcl script per probe**

Use `tempfile.TemporaryDirectory(prefix="autogmx-vmd-probe-")`, then write UTF-8 text:

```tcl
puts {AUTOGMX_VMD_PROBE_OK}
puts "VMD version [vmdinfo version]"
quit
```

- [ ] **Step 2: Execute the script through VMD arguments**

```python
command = [
    str(path), "-dispdev", "text", "-e", str(probe_path), "-eofexit",
]
completed = run(
    command,
    text=True,
    encoding="utf-8",
    errors="replace",
    capture_output=True,
    timeout=timeout,
    check=False,
)
```

Do not call `_hidden_subprocess_options()` for this validation command; it is intentionally allowed to show a short Windows text console. Keep the helper for unrelated launches that already use it.

- [ ] **Step 3: Raise the default timeout and return actionable timeout detail**

Set `timeout: float = 60.0`. Catch `subprocess.TimeoutExpired` separately and return a failed `VmdInstallation` explaining that the text probe did not exit within the configured number of seconds. Keep all other subprocess errors handled without crashing the GUI worker.

- [ ] **Step 4: Preserve strict validation**

Validation succeeds only when return code is zero and output contains the unique marker or a parsable VMD version. A file that merely exists is not accepted.

- [ ] **Step 5: Run VMD focused tests**

Run the command from Task 3.

Expected: PASS; script exists during the fake process call and is absent afterward, including timeout.

---

### Task 5: Verify the integrated preflight and GUI behavior

**Files:**
- Test: `tests/test_time_units_v0543.py`
- Test: `tests/test_vmd_integration_v0540.py`
- Test: `tests/test_project_environment_preflight_v0542.py`
- Test: `tests/test_qt_md_controls_v0537.py`
- Test: `tests/test_md_state_machine_v0541.py`

- [ ] **Step 1: Compile all touched Python packages**

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q workflow analysis app md_workflow.py
```

- [ ] **Step 2: Run the focused integration set**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_time_units_v0543.py tests/test_vmd_integration_v0540.py tests/test_project_environment_preflight_v0542.py tests/test_qt_md_controls_v0537.py tests/test_md_state_machine_v0541.py -q
```

- [ ] **Step 3: Run the complete suite**

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: no failure and no skipped repair-path regression.

---

### Task 6: Version, report, and build one source delivery

**Files:**
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `install.py`
- Modify: version-bearing Docker/packaging metadata found by audit
- Modify: `packaging/build_release_archives.py`
- Create: `MODIFIED_FILES_V0543.md`
- Create: `PYTHON_TEST_REPORT_V0543.md`
- Modify: `MODIFICATION_NOTES.md`

- [ ] **Step 1: Update all current version sources to `0.5.43`**

Run a repository-wide audit for `0.5.42`, update active version metadata, and retain only clearly labelled historical references.

- [ ] **Step 2: Record exact changes and exact test counts**

Document the four unit-normalization boundaries, VMD Tcl probe behavior, visible-console decision, timeout behavior, and the complete-suite result. Add both v0.5.43 reports to `SOURCE_FILES`.

- [ ] **Step 3: Build one clean source archive and SHA256**

Create a new release directory containing only:

- `AutoGMX-Source-v0.5.43.zip`
- `AutoGMX-Source-v0.5.43.zip.sha256`

Exclude `.test-venv`, `.pytest_cache`, `__pycache__`, `*.pyc`, `dist`, old ZIP/SHA files, build caches, runtime environments, and user project results.

- [ ] **Step 4: Verify archive contents and checksum**

Open the archive inventory, confirm the v0.5.43 reports and changed source files are present, confirm excluded directories are absent, and independently recompute SHA256.

