# Project Environment Preflight Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make “保存配置并预检” detect project-required ACPYPE tools, offer one-click audited WSL installation, automatically continue the saved preflight, and always show startup failures.

**Architecture:** Add a pure project-requirement classifier under `workflow/`, expose the existing installer's recent verified WSL record through a small public function, and make `ProjectPage` an explicit three-state controller: save/check, install, validate. Reuse the existing `install.py install-ligand-environment` and `md_workflow.py validate` child-process entrypoints; do not duplicate installers or scientific validation.

**Tech Stack:** Python 3.10+, PySide6/QProcess, YAML configuration, existing WSL2 Miniforge/AmberTools/ACPYPE installer, pytest with Qt offscreen.

## Global Constraints

- Do not change force fields, box settings, salt concentrations, run lengths, replicas, CPU/GPU settings, or analysis selections.
- Do not require WSL for protein-only projects or projects importing reviewed ITP/GRO files.
- Do not silently install WSL, elevate privileges, reboot Windows, or execute administrator commands.
- Reuse the pinned Miniforge/SHA256/24-hour-cache implementation in `installer/wsl_ligand_installer.py`.
- External commands remain argument arrays; never use `shell=True` or shell string concatenation.
- An approved install may auto-continue the same saved configuration at most once.
- The source directory is not a Git repository; replace commit steps with explicit test/report checkpoints.

---

### Task 1: Classify project-required ligand capabilities

**Files:**
- Create: `workflow/project_requirements.py`
- Create: `tests/test_project_environment_preflight_v0542.py`

**Interfaces:**
- Consumes: normalized AutoGMX project `Mapping[str, Any]`.
- Produces: `ProjectEnvironmentRequirements` and `project_environment_requirements(config: Mapping[str, Any]) -> ProjectEnvironmentRequirements`.

- [ ] **Step 1: Write failing pure-function tests**

```python
def test_imported_ligands_do_not_require_wsl_toolchain():
    cfg = {"ligands": {"component_3": {"parameterization": "import"}}}
    result = project_environment_requirements(cfg)
    assert not result.needs_ligand_toolchain
    assert result.reasons == ()


def test_acpype_ligands_and_nh4cl_report_every_reason():
    cfg = {
        "ligands": {
            "component_4": {"parameterization": "acpype"},
            "component_5": {"parameterization": "ACPYPE"},
        },
        "environment": {"solution": {
            "category": "ion", "component": "NH4Cl", "amount": 1000,
            "parameterization": "acpype",
        }},
    }
    result = project_environment_requirements(cfg)
    assert result.needs_ligand_toolchain
    assert result.reasons == ("Ligand component_4", "Ligand component_5", "溶液组分 NH4Cl")
```

- [ ] **Step 2: Run the tests and verify missing-module failure**

Run: `python -m pytest tests/test_project_environment_preflight_v0542.py -q`  
Expected: FAIL because `workflow.project_requirements` does not exist.

- [ ] **Step 3: Implement the immutable requirement result and classifier**

```python
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class ProjectEnvironmentRequirements:
    needs_ligand_toolchain: bool
    reasons: tuple[str, ...]


def project_environment_requirements(config: Mapping[str, Any]) -> ProjectEnvironmentRequirements:
    reasons: list[str] = []
    ligands = config.get("ligands", {})
    if isinstance(ligands, Mapping):
        for component_id, raw in ligands.items():
            item = raw if isinstance(raw, Mapping) else {}
            if str(item.get("parameterization") or "import").lower() == "acpype":
                reasons.append(f"Ligand {component_id}")
    environment = config.get("environment", {})
    environment = environment if isinstance(environment, Mapping) else {}
    solution = environment.get("solution", {})
    solution = solution if isinstance(solution, Mapping) else {}
    if (
        float(solution.get("amount", 0) or 0) > 0
        and str(solution.get("parameterization") or "import").lower() == "acpype"
    ):
        reasons.append(f"溶液组分 {solution.get('component') or '未命名'}")
    unique = tuple(dict.fromkeys(reasons))
    return ProjectEnvironmentRequirements(bool(unique), unique)
```

- [ ] **Step 4: Add organic-cosolvent, zero-amount, malformed-mapping, and protein-only cases**

The tests must assert zero amount does not trigger installation, duplicate reasons are removed in order, and malformed optional mappings return an empty requirement instead of raising.

- [ ] **Step 5: Run the focused tests**

Run: `python -m pytest tests/test_project_environment_preflight_v0542.py -q`  
Expected: all Task 1 tests PASS.

### Task 2: Expose the verified ligand-environment cache safely

**Files:**
- Modify: `installer/wsl_ligand_installer.py`
- Modify: `tests/test_wsl_ligand_installer_v055.py`

**Interfaces:**
- Consumes: AutoGMX runtime prefix.
- Produces: `recent_wsl_ligand_environment(prefix: Path) -> WslLigandEnvironmentResult | None`.

- [ ] **Step 1: Write tests for current PASS, expired PASS, and failed records**

```python
def test_public_recent_record_only_returns_unexpired_pass(tmp_path):
    # Write a current PASS record using the existing result serialization.
    current = _write_record(tmp_path, WslLigandEnvironmentResult(
        "PASS", "ready", datetime.now(timezone.utc).isoformat(),
        distribution="Ubuntu",
    ))
    assert recent_wsl_ligand_environment(tmp_path).status == "PASS"
```

Use existing test helpers to write an expired PASS and a FAIL; both must return `None`.

- [ ] **Step 2: Run the focused test and confirm import failure**

Run: `python -m pytest tests/test_wsl_ligand_installer_v055.py -q`  
Expected: FAIL because the public function is missing.

- [ ] **Step 3: Add a public read-only wrapper around the existing cache validator**

```python
def recent_wsl_ligand_environment(prefix: Path) -> WslLigandEnvironmentResult | None:
    """Return only a still-current verified PASS record; never install or mutate."""
    return _cached_pass(Path(prefix).expanduser().resolve(), force=False)
```

- [ ] **Step 4: Run WSL installer regression tests**

Run: `python -m pytest tests/test_wsl_ligand_installer_v055.py -q`  
Expected: all tests PASS; existing install/resume behavior is unchanged.

### Task 3: Turn ProjectPage into an explicit save/install/validate controller

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `tests/test_project_environment_preflight_v0542.py`

**Interfaces:**
- Consumes: Task 1 classifier, Task 2 recent PASS reader, existing `script_process_command`.
- Produces these `ProjectPage` methods: `_preflight_clicked()`, `_begin_saved_preflight(config_path: Path, config: dict)`, `_start_project_environment_install()`, `_continue_preflight_after_environment()`, `_project_process_error(error)`, `_restore_project_actions()`, `_append_preflight_gui_log(event: str, detail: str)`.

- [ ] **Step 1: Write a click-signal regression test**

Instantiate `ProjectPage` under `QT_QPA_PLATFORM=offscreen`, replace `_begin_create_and_launch` with a recorder, click `preflight_button`, process events, and assert the recorder receives `False`. Also assert the visible status changes before a mocked slow save begins.

- [ ] **Step 2: Write controller tests with no real WSL or GROMACS**

Use monkeypatches for `_write_project`, `recent_wsl_ligand_environment`, `QMessageBox.question`, and `_start_workflow_process`:

```python
def test_missing_required_environment_starts_audited_installer(page, monkeypatch, tmp_path):
    config = {"ligands": {"component_4": {"parameterization": "acpype"}}}
    monkeypatch.setattr(page, "_write_project", lambda: (tmp_path / "config/project.yaml", config))
    monkeypatch.setattr(gui, "recent_wsl_ligand_environment", lambda _prefix: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    started = []
    monkeypatch.setattr(page, "_start_workflow_process", lambda *a, **k: started.append((a, k)))
    page._preflight_clicked()
    args = started[0][0][0]
    assert args[0].endswith("install.py")
    assert args[1:3] == ["install-ligand-environment", "--prefix"]
    assert "--allow-admin" not in args
```

Add cases for no requirement/direct validate, current PASS/direct validate, user cancellation/restored controls, successful installer/one validate continuation, and failed re-probe/no loop.

- [ ] **Step 3: Replace lambda connections with explicit protected slots**

Connect `preflight_button.clicked` to `_preflight_clicked` and `start_button.clicked` to `_full_run_clicked`. Both call a top-level guarded method that catches unexpected exceptions, logs with `LOG.exception`, updates `stage_label`, restores actions, appends the project log, and shows `QMessageBox.critical`.

- [ ] **Step 4: Add immediate visible feedback and saved-config context**

Initialize:

```python
self._pending_preflight_config: tuple[Path, dict] | None = None
self._environment_install_continuations = 0
self._process_start_failed = False
```

At click, disable the preflight button, set `stage_label` to `正在保存配置并检查项目环境…`, append the same text to the UI log, and call `QApplication.processEvents()` before synchronous serialization. Restore actions on every early return.

- [ ] **Step 5: Implement requirement-aware branching**

`_begin_saved_preflight` stores the exact `(config_path, config)` pair, records reasons, and either starts validate or asks permission. The installer command must be exactly:

```python
[
    str(ROOT / "install.py"), "install-ligand-environment",
    "--prefix", str(RUNTIME_PREFIX),
]
```

Do not add `--allow-admin`. Use run mode `project-environment`, disable workflow stop for this mode, and show installer output in the existing project log.

- [ ] **Step 6: Extend process completion for install-and-continue**

For `run_mode == "project-environment"`:

- code 0 plus a current PASS record: set status to environment ready and schedule `_continue_preflight_after_environment` with `QTimer.singleShot(0, ...)`;
- nonzero code or missing PASS record: restore controls, preserve pending config, show the record path `<runtime>/install/wsl-ligand-environment.json`, and do not call validate;
- increment continuation count before validate and refuse a second install loop.

- [ ] **Step 7: Handle QProcess startup failure as a completed visible failure**

Connect `errorOccurred` to `_project_process_error`. On `QProcess.FailedToStart`, append the actual program and `errorString()`, set a failure status, restore all project actions, disable stop, and prevent a later duplicate completion dialog. Add a test that directly invokes the handler with a fake process/error.

- [ ] **Step 8: Add the project-level GUI audit log**

Append UTF-8 JSON Lines to `<project>/logs/preflight_gui.log` with fields `time`, `event`, and `detail`. Create the directory only after a project root exists; logging failure is nonfatal and goes through `LOG.warning`.

- [ ] **Step 9: Run Qt/controller tests**

Run: `$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_project_environment_preflight_v0542.py tests/test_qt_md_controls_v0537.py tests/test_main_window_startup_v0514.py -q`  
Expected: PASS without launching WSL, GROMACS, or a real installer.

### Task 4: Version, documentation, full regression, and one-package release

**Files:**
- Modify: `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `install.py`, packaging metadata
- Modify: `README.md`, `USER_GUIDE.md`, `INSTALLATION.md`, `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0542.md`, `PYTHON_TEST_REPORT_V0542.md`
- Modify: `packaging/build_release_archives.py`

**Interfaces:**
- Produces: `AutoGMX-Source-v0.5.42.zip` and `AutoGMX-Source-v0.5.42.zip.sha256` only.

- [ ] **Step 1: Update all current version sources to 0.5.42**

Keep historical release notes unchanged. Add the two v0.5.42 report files to `SOURCE_FILES` in the release builder.

- [ ] **Step 2: Document the exact project-trigger behavior**

State that core/analysis PASS is not sufficient when the selected project requests ACPYPE; the project page will ask once, install through the audited WSL route, and continue. Document the status-record path and that missing WSL/administrator work is never silent.

- [ ] **Step 3: Run compile and focused regressions**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m compileall -q workflow installer app md_workflow.py install.py
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_project_environment_preflight_v0542.py tests/test_wsl_ligand_installer_v055.py tests/test_qt_md_controls_v0537.py -q
```

Expected: all pass.

- [ ] **Step 4: Run the complete test suite**

Run: `& '.\.test-venv\Scripts\python.exe' -m pytest -q`  
Expected: zero failures and zero skips; record exact counts in `PYTHON_TEST_REPORT_V0542.md`.

- [ ] **Step 5: Build and verify one source archive**

Run: `& '.\.test-venv\Scripts\python.exe' packaging/build_release_archives.py --source-only`.

Re-open the ZIP with `verify_source_archive`, assert it contains the v0.5.42 reports and no `.test-venv`, `.pytest_cache`, `__pycache__`, `dist`, `pkgs`, old archives, `.pyc`, or `.pyo` entries. Copy only the ZIP and checksum into a new `AutoGMX-v0.5.42-release` directory and report its SHA256.

- [ ] **Step 6: Record the non-Git checkpoint**

Because this source tree has no `.git`, do not fabricate commit hashes. Record changed files, focused/full test results, archive entry count, and checksum in `MODIFIED_FILES_V0542.md` and `PYTHON_TEST_REPORT_V0542.md`.
