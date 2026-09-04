# Five-Minute GROMACS Checkpoints Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every AutoGMX-launched GROMACS `mdrun`, including CP2K QM/MM production and checkpoint continuation, use the single persisted five-minute checkpoint interval.

**Architecture:** Normalize and validate the interval once in `workflow.config`, consume that helper from both the classical simulation command builder and the QM/MM runner, and keep GROMACS `.cpt` plus `-cpi/-append` as the only continuation mechanism. Existing default configuration remains `5`; no duplicate GUI setting or file-copy timer is introduced.

**Tech Stack:** Python 3.10+, PySide6, PyYAML, GROMACS 2020+, pytest, PowerShell release verification.

## Global Constraints

- `hardware.checkpoint_interval_minutes` is the only authoritative setting and defaults to exactly `5`.
- Accepted values are integral minutes from `1` through `60`; fractional, non-finite, Boolean and out-of-range values are rejected.
- Every ordinary EM/heating/NVT/NPT/MD and QM/MM production `mdrun` receives `-cpt <validated minutes>`.
- Existing `.cpt` continuation remains `-cpi <checkpoint> -append`; never overwrite partial outputs without a usable checkpoint.
- Do not copy `.xtc`, `.edr` or `.log` on a timer and do not delete or rename existing `.cpt` files.
- Do not change MDP, TPR, force fields, integration algorithms, trajectories or numerical results.
- The supplied source tree is not a Git repository; do not initialize one. Record task boundaries in an execution log instead of committing.
- Deliver exactly one new `AutoGMX-Source-v0.5.92.zip` and one matching `.sha256` after all tests pass.

---

## File Map

**Create**

- `tests/test_checkpoint_interval_v0592.py` — shared interval validation and ordinary `mdrun` command regressions.
- `MODIFIED_FILES_V0592.md` — release manifest and verification commands.
- `docs/superpowers/plans/2026-08-01-five-minute-gromacs-checkpoints.execution.log` — non-Git implementation boundaries.

**Modify**

- `workflow/config.py` — expose one strict interval normalizer and call it during full configuration validation.
- `workflow/simulation.py` — consume the normalizer for every ordinary `mdrun` and log the schedule.
- `workflow/heme_qmmm.py` — add `-cpt` to fresh and resumed QM/MM production from the same config.
- `workflow/pipeline.py` — pass the persisted project config to the QM/MM runner.
- `tests/test_heme_qmmm_v0591.py` — verify fresh/resumed QM/MM checkpoint commands and a non-default legal interval.
- `version.py`, `app/__init__.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/installer.nsi` — version 0.5.92.
- `packaging/build_release_archives.py`, `MODIFICATION_NOTES.md`, `README.md`, `USER_GUIDE.md` — ship and document the release.

---

### Task 1: One validated checkpoint interval for ordinary GROMACS stages

**Files:**

- Create: `tests/test_checkpoint_interval_v0592.py`
- Modify: `workflow/config.py:1-15, 692-695`
- Modify: `workflow/simulation.py:15-22, 188-211`
- Create: `docs/superpowers/plans/2026-08-01-five-minute-gromacs-checkpoints.execution.log`

**Interfaces:**

- Produces: `checkpoint_interval_minutes(config: Mapping[str, Any]) -> int`.
- Consumes: `config["hardware"]["checkpoint_interval_minutes"]`, defaulting to `5` when absent.
- Preserves: `_mdrun_command(gmx, stem, config, checkpoint, *, tpr=None) -> list[str]`.

- [ ] **Step 1: Write failing normalizer and ordinary-command tests**

```python
import logging

import pytest

from workflow.config import checkpoint_interval_minutes
from workflow.errors import ConfigurationError
from workflow.simulation import _mdrun_command


def _config(value=None):
    hardware = {
        "use_gpu": False, "mpi_ranks": 1, "openmp_threads": 2,
        "gpu_target_percent": 0,
    }
    if value is not None:
        hardware["checkpoint_interval_minutes"] = value
    return {"hardware": hardware, "runtime": {"gromacs_capabilities": {}}}


def test_default_checkpoint_interval_is_five_minutes():
    assert checkpoint_interval_minutes(_config()) == 5
    command = _mdrun_command("gmx", "md", _config(), None)
    assert command[command.index("-cpt") + 1] == "5"


def test_one_explicit_interval_drives_every_ordinary_stage(caplog):
    caplog.set_level(logging.INFO, logger="autogmx.simulation")
    for stage in ("em", "heating", "nvt", "npt", "md"):
        command = _mdrun_command("gmx", stage, _config(7), None)
        assert command[command.index("-cpt") + 1] == "7"
    assert "每 7 分钟" in caplog.text


@pytest.mark.parametrize("value", [0, 61, 5.5, float("inf"), True, "abc"])
def test_invalid_checkpoint_intervals_are_rejected(value):
    with pytest.raises(ConfigurationError, match="checkpoint_interval_minutes"):
        checkpoint_interval_minutes(_config(value))
```

- [ ] **Step 2: Run the focused test and verify it fails on the missing helper/log**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_checkpoint_interval_v0592.py -q
```

Expected: collection fails because `checkpoint_interval_minutes` is not exported.

- [ ] **Step 3: Add the strict shared normalizer**

Add `import math` to `workflow/config.py` and define:

```python
def checkpoint_interval_minutes(config: Mapping[str, Any]) -> int:
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    raw = hardware.get("checkpoint_interval_minutes", 5)
    if isinstance(raw, bool):
        raise ConfigurationError(
            "hardware.checkpoint_interval_minutes must be an integer from 1 to 60"
        )
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(
            "hardware.checkpoint_interval_minutes must be an integer from 1 to 60"
        ) from exc
    if not math.isfinite(value) or not value.is_integer() or not 1 <= value <= 60:
        raise ConfigurationError(
            "hardware.checkpoint_interval_minutes must be an integer from 1 to 60"
        )
    return int(value)
```

Replace the existing `_require_range(...)` call at lines 692–695 with:

```python
checkpoint_interval_minutes(config)
```

- [ ] **Step 4: Make every ordinary `mdrun` consume the helper and log it**

Import `checkpoint_interval_minutes` beside `time_to_ps` in `workflow/simulation.py`. In `_mdrun_command` compute once:

```python
checkpoint_minutes = checkpoint_interval_minutes(config)
LOG.info(
    "自动检查点：每 %d 分钟；文件：%s.cpt",
    checkpoint_minutes, stem,
)
```

Then replace the inline cast with:

```python
"-pin", "on", "-cpt", str(checkpoint_minutes),
```

- [ ] **Step 5: Run the focused and configuration regression tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_checkpoint_interval_v0592.py tests\test_config_mdp.py tests\test_md_state_machine_v0541.py -q
```

Expected: PASS; every tested stage contains the same validated `-cpt` value.

- [ ] **Step 6: Record the Task 1 boundary**

Append one ISO-8601 line to `docs/superpowers/plans/2026-08-01-five-minute-gromacs-checkpoints.execution.log` stating that Task 1 passed and Git was unavailable. Do not initialize a repository.

---

### Task 2: Apply the same interval to fresh and resumed QM/MM production

**Files:**

- Modify: `workflow/heme_qmmm.py:1-22, 559-585`
- Modify: `workflow/pipeline.py:1808-1814`
- Modify: `tests/test_heme_qmmm_v0591.py:141-161`

**Interfaces:**

- Consumes: `checkpoint_interval_minutes(config) -> int` from Task 1.
- Changes: `run_qmmm_bundle(bundle, runner, gmx, config, resume=True) -> dict[str, Any]`.
- Preserves: `.cpt` continuation with `-cpi <absolute checkpoint> -append`.

- [ ] **Step 1: Extend the existing QM/MM test before changing production code**

Change the existing call to pass `config`, then assert the command contains the default interval:

```python
result = run_qmmm_bundle(bundle, runner, "gmx", config, resume=True)
command = runner.calls[-1]
assert command[command.index("-cpt") + 1] == "5"
assert "-cpi" in command and "-append" in command
```

Add a fresh-run non-default regression:

```python
def test_qmmm_uses_the_same_explicit_checkpoint_interval(tmp_path):
    center = _center(tmp_path)
    config, environment = _config(tmp_path, center, cp2k=True)
    config.setdefault("hardware", {})["checkpoint_interval_minutes"] = 9
    runner = FakeGromacsRunner()
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="preflight",
    )
    run_heme_routes(
        config, Path(config["project"]["input_structure"]), [], [],
        environment, runner, phase="post-system",
    )
    run_qmmm_bundle(load_qmmm_bundle(config), runner, "gmx", config, resume=False)
    command = runner.calls[-1]
    assert command[command.index("-cpt") + 1] == "9"
    assert "-cpi" not in command and "-append" not in command
```

- [ ] **Step 2: Run the QM/MM tests and verify the old signature/command fails**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_heme_qmmm_v0591.py -q
```

Expected: FAIL because the current runner does not accept `config` and does not emit `-cpt`.

- [ ] **Step 3: Add the shared interval to `run_qmmm_bundle`**

Import `logging` and `checkpoint_interval_minutes`, define `LOG = logging.getLogger("autogmx.heme_qmmm")`, and change the signature to:

```python
def run_qmmm_bundle(
    bundle: QmmmBundle, runner: CommandRunner, gmx: str,
    config: Mapping[str, Any], resume: bool = True,
) -> dict[str, Any]:
```

Build the command with the validated schedule:

```python
production = bundle.root / "production"
production.mkdir(exist_ok=True)
checkpoint = production / "qmmm.cpt"
checkpoint_minutes = checkpoint_interval_minutes(config)
command = [
    str(gmx), "mdrun", "-s", str(bundle.tpr),
    "-deffnm", "qmmm", "-cpt", str(checkpoint_minutes),
]
LOG.info(
    "自动检查点：每 %d 分钟；文件：%s",
    checkpoint_minutes, checkpoint,
)
```

Keep the existing conditional `-cpi/-append` block unchanged after this command construction.

- [ ] **Step 4: Pass the persisted project config from `workflow.pipeline.run_project`**

Change the internal call to:

```python
return [run_qmmm_bundle(
    bundle, runner, str(environment["gromacs_executable"]),
    config, resume=True,
)]
```

- [ ] **Step 5: Run QM/MM and pipeline integration tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_heme_qmmm_v0591.py tests\test_heme_route_integration_v0591.py tests\test_checkpoint_interval_v0592.py -q
```

Expected: PASS for fresh run, continuation and explicit non-default interval.

- [ ] **Step 6: Record the Task 2 boundary**

Append a second ISO-8601 line to the execution log with focused test totals and the non-Git note.

---

### Task 3: Release 0.5.92, full verification and source package

**Files:**

- Modify: `version.py:10`
- Modify: `app/__init__.py:6`
- Modify: `pyproject.toml:3`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`
- Modify: `packaging/build_release_archives.py:53`
- Modify: `MODIFICATION_NOTES.md`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Create: `MODIFIED_FILES_V0592.md`

**Interfaces:**

- Produces: version `0.5.92` from every version source.
- Produces: `dist/AutoGMX-Source-v0.5.92.zip` and `dist/AutoGMX-Source-v0.5.92.zip.sha256`.

- [ ] **Step 1: Update all version sources to 0.5.92**

Set:

```python
__version__ = "0.5.92"
```

in `version.py` and the `app/__init__.py` fallback; set `version = "0.5.92"` in `pyproject.toml`; update Inno Setup and NSIS default version literals to `0.5.92`.

- [ ] **Step 2: Document the five-minute guarantee and exact limitations**

Add a top `MODIFICATION_NOTES.md` section stating:

- ordinary and QM/MM `mdrun` share `hardware.checkpoint_interval_minutes`;
- the default remains five minutes;
- continuation still uses GROMACS `.cpt`, `-cpi` and `-append`;
- this is runtime checkpoint scheduling only and does not change numerical results;
- sudden power loss can roll back to the latest successfully written checkpoint.

Update the current-version headings in `README.md` and `USER_GUIDE.md`, and add `MODIFIED_FILES_V0592.md` to `packaging/build_release_archives.py`.

- [ ] **Step 3: Compile the complete Python tree**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -c "from pathlib import Path; import py_compile; files=[p for p in Path('.').rglob('*.py') if not any(x in p.parts for x in ('.test-venv','.pytest_cache','__pycache__','.autogmx_preview_sessions','md_project','runtime'))]; [py_compile.compile(str(p), doraise=True) for p in files]; print(f'compiled={len(files)}')"
```

Expected: exits zero and prints a positive compiled count.

- [ ] **Step 4: Run focused compatibility tests**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_checkpoint_interval_v0592.py tests\test_heme_qmmm_v0591.py tests\test_heme_route_integration_v0591.py tests\test_config_mdp.py tests\test_md_state_machine_v0541.py tests\test_resume_recovery_v0571.py tests\test_installer_layer_v055.py -q
```

Expected: PASS.

- [ ] **Step 5: Run the entire test suite**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: PASS with no newly skipped checkpoint or QM/MM tests.

- [ ] **Step 6: Write the final modified-file manifest and execution result**

`MODIFIED_FILES_V0592.md` must list every file changed by this plan, the commands from Steps 3–5, their actual results, and the statement that ordinary classical MD numerical behavior is unchanged. Append the final counts to the execution log.

- [ ] **Step 7: Build and independently verify exactly one new source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
$zip = Resolve-Path 'dist\AutoGMX-Source-v0.5.92.zip'
$sha = Resolve-Path 'dist\AutoGMX-Source-v0.5.92.zip.sha256'
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
$recorded = ((Get-Content -LiteralPath $sha -Encoding ASCII -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
if ($actual -ne $recorded) { throw 'SHA256 mismatch' }
```

Expected: one new ZIP, one matching checksum, a single `AutoGMX-Source-v0.5.92/` top-level directory, and no runtime project, cache, previous `dist` archive or virtual environment inside the ZIP.

- [ ] **Step 8: Record completion without initializing Git**

Append the 0.5.92 archive name, SHA256 and successful test totals to the execution log. Leave the supplied non-Git source tree unchanged as a non-Git tree.
