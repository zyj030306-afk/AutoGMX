# AutoGMX v0.6.07 Undefined-Name Hotfix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship AutoGMX v0.6.07 with the real-GROMACS preflight `runner` regression fixed, every Python undefined-name diagnostic removed, and the repaired `best.pdb` path verified locally and through UU Remote.

**Architecture:** Keep the existing runtime and repair pipelines intact. Add narrow tests that force the previously untested real-GROMACS branch and resolve runtime annotations, apply only the three undefined-name fixes found by Pyflakes 3.4.0, then use the existing release builder and a clean remote install for end-to-end validation.

**Tech Stack:** Python 3.14, pytest, Pyflakes 3.4.0, PowerShell 7, GROMACS 2025.1/CUDA, PySide6, Git, GitHub, UU Remote.

## Global Constraints

- The release identity is exactly `0.6.07` in every active version source.
- Do not change the atom-repair algorithm, box-candidate algorithm, force field, water model, or MD parameters.
- Do not run a production MD simulation; remote validation stops after preflight.
- Never overwrite v0.6.06, the original local structure, or `C:\Users\LPY\Desktop\best.pdb`.
- Production-code and test-code undefined-name diagnostics must both be zero before packaging.
- Ignore no F821 finding globally; every remaining non-F821 Pyflakes diagnostic must be recorded separately.
- Build `D:\gromacs\AutoGMX-Source-v0.6.07.zip` and `D:\gromacs\AutoGMX-Source-v0.6.07.zip.sha256` from the tested source tree.
- Publish only after local tests, archive verification, and UU Remote preflight all pass.
- The default GitHub target is a new private repository named `AutoGMX` in the user's connected account.

## File Structure

- Create `.gitignore`: exclude local caches, preview sessions, build products, logs, and generated manifests from the new repository.
- Modify `workflow/pipeline.py`: use the `CommandRunner` returned by `create_runtime()` throughout exact box measurement.
- Modify `analysis/standalone.py`: import `typing.Mapping` so runtime annotation resolution and static analysis succeed.
- Create `tests/test_undefined_name_regressions_v0607.py`: reproduce both undefined-name defects without a real GROMACS dependency.
- Create `tests/test_release_v0607.py`: lock the v0.6.07 identity and release-evidence contract.
- Modify `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, and `packaging/installer.nsi`: synchronize v0.6.07.
- Modify `packaging/build_release_archives.py`: include v0.6.07 top-level evidence records.
- Create `MODIFIED_FILES_V0607.md` and `PYTHON_TEST_REPORT_V0607.md`: record exact changed files and verification evidence.
- Use the approved spec `docs/superpowers/specs/2026-09-03-v0607-undefined-name-hotfix-design.md` and this plan as packaged design evidence.

---

### Task 1: Establish a Clean Local Git Baseline

**Files:**
- Create: `.gitignore`
- Include: `docs/superpowers/specs/2026-09-03-v0607-undefined-name-hotfix-design.md`
- Include: `docs/superpowers/plans/2026-09-03-v0607-undefined-name-hotfix.md`

**Interfaces:**
- Consumes: the unversioned v0.6.06 source directory at `D:\gromacs\AutoGMX-Source-v0.6.05`.
- Produces: a local `main` branch whose first commit is the auditable v0.6.06 baseline plus the approved v0.6.07 design and plan.

- [ ] **Step 1: Add repository hygiene rules**

Create `.gitignore` with exactly:

```gitignore
__pycache__/
*.py[cod]
.pytest_cache/
.test-venv/
.audit-venv/
.autogmx_preview_sessions/
dist/
build/
*.egg-info/
.coverage
htmlcov/
/source-manifest.json
/pytest-*.log
```

- [ ] **Step 2: Initialize Git and set repository-local commit identity**

Run from `D:\gromacs\AutoGMX-Source-v0.6.05`:

```powershell
git init -b main
git config user.name "AutoGMX Maintainer"
git config user.email "autogmx-maintainer@users.noreply.github.com"
```

Expected: `.git` exists and `git branch --show-current` prints `main`.

- [ ] **Step 3: Audit the baseline before staging**

Run:

```powershell
git status --short --ignored
Get-ChildItem -Recurse -File | Where-Object Length -gt 50MB | Select-Object FullName,Length
```

Expected: caches, `dist/`, `.autogmx_preview_sessions/`, and `source-manifest.json` are ignored; no user `best.pdb`, project trajectory, credential, or file larger than 50 MB is staged.

- [ ] **Step 4: Commit the baseline**

```powershell
git add .
git diff --cached --check
git commit -m "chore: establish AutoGMX 0.6.06 baseline"
git status --short
```

Expected: the commit succeeds and the final status is empty.

---

### Task 2: Reproduce and Fix the Real-GROMACS Runner Regression

**Files:**
- Create: `tests/test_undefined_name_regressions_v0607.py`
- Modify: `workflow/pipeline.py:1114-1125`
- Test: `tests/test_md_state_machine_v0541.py:51-80`

**Interfaces:**
- Consumes: `pipeline.create_runtime(config, require_gmx=True) -> tuple[Path, CommandRunner, CheckpointStore, dict[str, Any]]`.
- Produces: `_validate_project_uncached()` passes that exact `CommandRunner` as `runner=` to `measure_box_candidates()`.

- [ ] **Step 1: Write the failing branch-coverage test**

Create `tests/test_undefined_name_regressions_v0607.py` with:

```python
from __future__ import annotations

from pathlib import Path

from workflow import pipeline
from workflow.checkpoint import CheckpointStore
from workflow.config import default_config_path, load_yaml
from workflow.runner import CommandRunner


def _protein_pdb(path: Path) -> None:
    path.write_text(
        "ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00  0.00           N  \n"
        "ATOM      2  CA  ALA A   1       1.450   0.000   0.000  1.00  0.00           C  \n"
        "ATOM      3  C   ALA A   1       2.100   1.300   0.000  1.00  0.00           C  \n"
        "ATOM      4  O   ALA A   1       1.600   2.400   0.000  1.00  0.00           O  \n"
        "END\n",
        encoding="utf-8",
    )


def test_real_gromacs_preflight_passes_runtime_runner_to_box_measurement(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "protein.pdb"
    _protein_pdb(source)
    root = tmp_path / "project"
    config = load_yaml(default_config_path())
    config["project"]["input_structure"] = str(source)
    config["project"]["output_directory"] = str(root)
    config["components"].update({
        "selected": ["component_1"],
        "proteins": ["component_1"],
        "ligands": [],
        "primary_ligand": None,
    })
    config["environment"]["system_type"] = "protein-only"
    pipeline.initialize_directories(root)
    runtime_runner = CommandRunner(root / "logs", dry_run=False)
    checkpoints = CheckpointStore(root, config)
    environment = {
        "gromacs_executable": "gmx",
        "optional_tools": {},
        "gromacs_topology_dirs": [],
    }
    monkeypatch.setattr(
        pipeline,
        "create_runtime",
        lambda _config, require_gmx=True: (
            root, runtime_runner, checkpoints, environment,
        ),
    )
    monkeypatch.setattr(
        pipeline, "find_gromacs_topology_entry",
        lambda *_args, **_kwargs: tmp_path / "installed",
    )
    captured: dict[str, object] = {}

    def fake_measure(selected_pdb, comparison, *, runner, gmx, water_box, work_root):
        captured.update({
            "selected_pdb": selected_pdb,
            "runner": runner,
            "gmx": gmx,
            "water_box": water_box,
            "work_root": work_root,
        })
        result = dict(comparison)
        result["measurement_method"] = "controlled exact measurement"
        return result

    monkeypatch.setattr(pipeline, "measure_box_candidates", fake_measure)

    result = pipeline._validate_project_uncached(config, require_gmx=True)

    assert captured["runner"] is runtime_runner
    assert captured["gmx"] == "gmx"
    assert Path(captured["selected_pdb"]).is_file()
    assert result["box_comparison"]["measurement_method"] == (
        "controlled exact measurement"
    )
```

- [ ] **Step 2: Run the new test and preserve the failure evidence**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_undefined_name_regressions_v0607.py -q
```

Expected before the fix: FAIL at `workflow/pipeline.py:1116` with `NameError: name '_runner' is not defined`.

- [ ] **Step 3: Apply the minimal implementation**

In `workflow/pipeline.py`, change only these expressions:

```python
and input_path.suffix.lower() == ".pdb" and not runner.dry_run
```

and:

```python
preview_solute, box_comparison, runner=runner,
```

- [ ] **Step 4: Run the focused and neighboring tests**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest `
  tests/test_undefined_name_regressions_v0607.py `
  tests/test_md_state_machine_v0541.py::test_real_uncached_validation_uses_environment_config_for_system_type `
  tests/test_structure_repair_v0606.py -q
```

Expected: 6 tests pass and no GROMACS executable is launched.

- [ ] **Step 5: Commit the runner fix**

```powershell
git add workflow/pipeline.py tests/test_undefined_name_regressions_v0607.py
git diff --cached --check
git commit -m "fix: use runtime runner during box preflight"
```

---

### Task 3: Resolve the Additional Undefined Typing Name and Audit All Python Files

**Files:**
- Modify: `analysis/standalone.py:30`
- Modify: `tests/test_undefined_name_regressions_v0607.py`
- Evidence outside repository: `D:\gromacs\pyflakes-v0607-production.log`
- Evidence outside repository: `D:\gromacs\pyflakes-v0607-tests.log`

**Interfaces:**
- Consumes: `_load_complete_analysis_cache(output_dir: Path, signature: str, signature_payload: Mapping[str, Any]) -> dict[str, Any] | None`.
- Produces: `typing.get_type_hints()` can resolve the function annotations, and Pyflakes reports no `undefined name` in production or tests.

- [ ] **Step 1: Add the failing runtime-annotation test**

Append to `tests/test_undefined_name_regressions_v0607.py`:

```python
from typing import get_type_hints

from analysis import standalone


def test_standalone_cache_annotations_resolve_without_missing_names() -> None:
    hints = get_type_hints(standalone._load_complete_analysis_cache)
    assert hints["signature_payload"] == standalone.Mapping[str, standalone.Any]
```

- [ ] **Step 2: Run the annotation test and confirm the failure**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest `
  tests/test_undefined_name_regressions_v0607.py::test_standalone_cache_annotations_resolve_without_missing_names -q
```

Expected before the fix: FAIL with `NameError: name 'Mapping' is not defined`.

- [ ] **Step 3: Import the missing type**

Change the import in `analysis/standalone.py` to:

```python
from typing import Any, Callable, Mapping, Sequence
```

- [ ] **Step 4: Run both undefined-name regression tests**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_undefined_name_regressions_v0607.py -q
```

Expected: 2 passed.

- [ ] **Step 5: Run the fixed-version Pyflakes audit**

Use the already isolated Pyflakes 3.4.0 installation at `D:\gromacs\.pyflakes-v0607`:

```powershell
$python = 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe'
$env:PYTHONPATH = 'D:\gromacs\.pyflakes-v0607'
$production = @(
  (Get-ChildItem workflow,analysis,app,installer -Recurse -File -Filter '*.py').FullName
) + @((Get-ChildItem . -File -Filter '*.py').FullName)
$tests = @((Get-ChildItem tests -Recurse -File -Filter '*.py').FullName)
& $python -m pyflakes @production 2>&1 | Tee-Object 'D:\gromacs\pyflakes-v0607-production.log'
& $python -m pyflakes @tests 2>&1 | Tee-Object 'D:\gromacs\pyflakes-v0607-tests.log'
$undefined = @(
  Select-String -Path 'D:\gromacs\pyflakes-v0607-production.log','D:\gromacs\pyflakes-v0607-tests.log' `
    -Pattern 'undefined name'
)
if ($undefined) { $undefined; throw 'Undefined-name audit failed' }
```

Expected: zero `undefined name` lines. The already observed non-F821 findings—one placeholder-free f-string, unused imports/locals, and imported-name shadowing—remain logged but are outside this narrowly approved hotfix.

- [ ] **Step 6: Text-search the original defect name**

```powershell
rg -n '\b_runner\b' workflow analysis app installer
```

Expected: no production-code `_runner` reference remains unless it is visibly defined as a parameter or local variable on the same code path.

- [ ] **Step 7: Commit the additional fix**

```powershell
git add analysis/standalone.py tests/test_undefined_name_regressions_v0607.py
git diff --cached --check
git commit -m "fix: resolve standalone cache type annotations"
```

---

### Task 4: Synchronize the v0.6.07 Release Identity

**Files:**
- Create: `tests/test_release_v0607.py`
- Modify: `version.py:10`
- Modify: `pyproject.toml:3`
- Modify: `app/__init__.py:6`
- Modify: `workflow/__init__.py:6`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`

**Interfaces:**
- Consumes: the top-level `version.__version__` single source of truth.
- Produces: every package and installer fallback advertises exactly `0.6.07`.

- [ ] **Step 1: Create the release-identity test**

Create `tests/test_release_v0607.py` with:

```python
from __future__ import annotations

import importlib
import re
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import build_release_archives as archives  # noqa: E402


RELEASE_RECORDS = {
    "MODIFIED_FILES_V0607.md",
    "PYTHON_TEST_REPORT_V0607.md",
}
REQUIRED_V0607_PATHS = {
    "tests/test_undefined_name_regressions_v0607.py",
    "tests/test_release_v0607.py",
    "docs/superpowers/specs/2026-09-03-v0607-undefined-name-hotfix-design.md",
    "docs/superpowers/plans/2026-09-03-v0607-undefined-name-hotfix.md",
    *RELEASE_RECORDS,
}


def test_v0607_release_identity_is_exact_and_synchronized() -> None:
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    workflow = importlib.import_module("workflow")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert version.__version__ == "0.6.07"
    assert app.__version__ == "0.6.07"
    assert workflow.__version__ == "0.6.07"
    assert project["project"]["version"] == "0.6.07"
    for relative in ("app/__init__.py", "workflow/__init__.py"):
        source = (ROOT / relative).read_text(encoding="utf-8")
        assert re.findall(
            r'^\s+__version__\s*=\s*"([^"]+)"\s*$', source, flags=re.MULTILINE,
        ) == ["0.6.07"]
    assert re.findall(
        r'^#define AppVersion "([^"]+)"$',
        (ROOT / "packaging/installer.iss").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    ) == ["0.6.07"]
    assert re.findall(
        r'^!define APP_VERSION "([^"]+)"$',
        (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    ) == ["0.6.07"]
```

- [ ] **Step 2: Run the identity test and confirm it fails on v0.6.06**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_release_v0607.py -q
```

Expected before the bump: FAIL because `version.__version__` is `0.6.06`.

- [ ] **Step 3: Replace only active v0.6.06 identifiers with v0.6.07**

Set `0.6.07` in `version.py`, `pyproject.toml`, the fallback assignments in `app/__init__.py` and `workflow/__init__.py`, and both the active definitions and compile-command comments in `packaging/installer.iss` and `packaging/installer.nsi`. Do not rewrite historical documentation or historical tests.

- [ ] **Step 4: Verify the release identity**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_release_v0607.py tests/test_main_window_title_v0604.py -q
rg -n --glob '*.py' --glob '*.toml' --glob '*.iss' --glob '*.nsi' '0\.6\.06' `
  version.py pyproject.toml app workflow packaging
```

Expected: both tests pass; remaining `0.6.06` hits are historical comments/evidence only, not active version assignments.

- [ ] **Step 5: Commit the version bump**

```powershell
git add version.py pyproject.toml app/__init__.py workflow/__init__.py `
  packaging/installer.iss packaging/installer.nsi tests/test_release_v0607.py
git diff --cached --check
git commit -m "chore: bump AutoGMX to 0.6.07"
```

---

### Task 5: Add Release Evidence and Run the Complete Local Gate

**Files:**
- Modify: `packaging/build_release_archives.py:96-98`
- Modify: `tests/test_release_v0607.py`
- Create: `MODIFIED_FILES_V0607.md`
- Create: `PYTHON_TEST_REPORT_V0607.md`

**Interfaces:**
- Consumes: Pyflakes logs from Task 3 and the full pytest result.
- Produces: packaged, machine-checked v0.6.07 evidence with no pending status.

- [ ] **Step 1: Reserve the v0.6.07 top-level records in the archive**

Immediately after the v0.6.06 entries in `SOURCE_FILES`, add:

```python
    # 0.6.07 undefined-name hotfix and verified release evidence.
    "MODIFIED_FILES_V0607.md", "PYTHON_TEST_REPORT_V0607.md",
```

- [ ] **Step 2: Add the release-evidence test**

Append to `tests/test_release_v0607.py`:

```python
def test_v0607_release_evidence_exists_and_is_packaged() -> None:
    assert RELEASE_RECORDS <= set(archives.SOURCE_FILES)
    assert all((ROOT / relative).is_file() for relative in REQUIRED_V0607_PATHS)
    discovered = {
        path.relative_to(ROOT).as_posix() for path in archives.source_paths()
    }
    assert REQUIRED_V0607_PATHS <= discovered
```

- [ ] **Step 3: Create exact modified-file evidence**

Create `MODIFIED_FILES_V0607.md` listing: `workflow/pipeline.py`, `analysis/standalone.py`, both new tests, all six version/installer files, `packaging/build_release_archives.py`, the v0.6.07 spec and plan, `.gitignore`, and `PYTHON_TEST_REPORT_V0607.md`. State that no simulation settings or repair policy changed.

- [ ] **Step 4: Create the test report and run the complete suite**

Create `PYTHON_TEST_REPORT_V0607.md` with these release gates: Pyflakes 3.4.0 scanned 154 production Python files plus all test Python files with zero undefined names; the branch regression passed with a non-dry-run `CommandRunner`; structure repair retained `HO3A`/`HO3B`; expected full result is `1599 passed, 5 skipped, 2 warnings, 12 subtests passed`.

Then run:

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest -q --basetemp 'D:\gromacs\pytest-v0607' 2>&1 | `
  Tee-Object 'D:\gromacs\pytest-v0607.log'
if ($LASTEXITCODE -ne 0) { throw 'Full pytest gate failed' }
```

Expected: `1599 passed, 5 skipped, 2 warnings, 12 subtests passed`. The five skips are Windows symlink-privilege tests; the two warnings are the pre-existing MDAnalysis `XTCReader` cleanup warnings. If the exact observed counts differ, inspect the test list and update `PYTHON_TEST_REPORT_V0607.md` to the observed passing result before proceeding; any failure blocks release.

- [ ] **Step 5: Re-run release, repair, and undefined-name gates after finalizing the report**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_release_v0607.py tests/test_structure_repair_v0606.py `
  tests/test_undefined_name_regressions_v0607.py -q
Select-String -Path 'D:\gromacs\pyflakes-v0607-production.log','D:\gromacs\pyflakes-v0607-tests.log' `
  -Pattern 'undefined name'
```

Expected: 8 tests pass and the search returns no lines.

- [ ] **Step 6: Commit the verified release evidence**

```powershell
git add packaging/build_release_archives.py tests/test_release_v0607.py `
  MODIFIED_FILES_V0607.md PYTHON_TEST_REPORT_V0607.md
git diff --cached --check
git commit -m "docs: record AutoGMX 0.6.07 validation"
git status --short
```

Expected: the commit succeeds and the worktree is clean.

---

### Task 6: Build and Verify the v0.6.07 Source Archive

**Files:**
- Produce outside repository: `D:\gromacs\AutoGMX-Source-v0.6.07.zip`
- Produce outside repository: `D:\gromacs\AutoGMX-Source-v0.6.07.zip.sha256`
- Temporary extraction: `D:\gromacs\v0607-release-check`

**Interfaces:**
- Consumes: a clean, fully tested Git commit whose `version.__version__ == "0.6.07"`.
- Produces: a manifest-verified source archive and matching SHA-256 sidecar.

- [ ] **Step 1: Build with the existing release builder**

```powershell
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  packaging/build_release_archives.py --source-only
Copy-Item -LiteralPath 'dist\AutoGMX-Source-v0.6.07.zip' -Destination 'D:\gromacs\AutoGMX-Source-v0.6.07.zip' -Force
Copy-Item -LiteralPath 'dist\AutoGMX-Source-v0.6.07.zip.sha256' -Destination 'D:\gromacs\AutoGMX-Source-v0.6.07.zip.sha256' -Force
```

Expected: builder exits 0 and reports version `0.6.07`.

- [ ] **Step 2: Verify the external checksum**

```powershell
$zip = 'D:\gromacs\AutoGMX-Source-v0.6.07.zip'
$expected = (Get-Content "$zip.sha256").Split()[0].ToLowerInvariant()
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
if ($actual -ne $expected) { throw "SHA256 mismatch: $actual != $expected" }
```

Expected: calculated and recorded hashes are identical.

- [ ] **Step 3: Verify a clean extraction**

Before deletion, resolve `D:\gromacs\v0607-release-check` and confirm it is a child of `D:\gromacs`; then run:

```powershell
$check = [IO.Path]::GetFullPath('D:\gromacs\v0607-release-check')
if (-not $check.StartsWith([IO.Path]::GetFullPath('D:\gromacs') + [IO.Path]::DirectorySeparatorChar)) {
  throw "Unsafe verification path: $check"
}
if (Test-Path -LiteralPath $check) { Remove-Item -LiteralPath $check -Recurse -Force }
Expand-Archive -LiteralPath 'D:\gromacs\AutoGMX-Source-v0.6.07.zip' -DestinationPath $check
$source = Join-Path $check 'AutoGMX-Source-v0.6.07'
Push-Location $source
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -c "import version, app, workflow; assert {version.__version__, app.__version__, workflow.__version__} == {'0.6.07'}"
& 'C:\Users\name is zyj\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  -m pytest tests/test_release_v0607.py tests/test_structure_repair_v0606.py `
  tests/test_undefined_name_regressions_v0607.py -q
Pop-Location
```

Expected: version import succeeds and 8 archive-contained tests pass.

- [ ] **Step 4: Remove only the verified temporary extraction**

Recheck the same resolved child-path condition, then remove `D:\gromacs\v0607-release-check`. Keep the ZIP, SHA-256, pytest log, and Pyflakes logs.

---

### Task 7: Verify v0.6.07 Through UU Remote with the Real best.pdb

**Files:**
- Transfer to: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.07.zip`
- Extract to: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.07`
- Read only: `C:\Users\LPY\Desktop\best.pdb`
- Create: `C:\Users\LPY\Desktop\autogmx_repair_test_0607`

**Interfaces:**
- Consumes: the exact archive hash verified in Task 6 and the remote GROMACS 2025.1/CUDA environment.
- Produces: a successful real preflight plus repaired PDB and JSON/TXT audit evidence showing `HO3 -> HO3A` and `HO3 -> HO3B`.

- [ ] **Step 1: Load and follow the computer-use skill before controlling UU Remote**

Read the entire computer-use skill available in the session. Immediately before launching the newly transferred executable/source entry point, obtain the fresh confirmation required by that skill; do not treat the earlier design approval as launch confirmation.

- [ ] **Step 2: Transfer and hash-check the release archive**

Use the existing UU Remote connection to `DESKTOP-BEHPHH3`. Copy the ZIP to `F:\gromacsWin\autogmx\1` and compare its remote SHA-256 with `D:\gromacs\AutoGMX-Source-v0.6.07.zip.sha256`.

Expected: hashes match exactly.

- [ ] **Step 3: Extract beside, not over, v0.6.06**

Create `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.07`; do not modify `AutoGMX-Source-v0.6.06`. Confirm the extracted tree contains `AutoGMX.bat`, `version.py`, `workflow/pipeline.py`, and both v0.6.07 regression tests.

- [ ] **Step 4: Launch the approved v0.6.07 copy and configure preflight**

Confirm the title is `AutoGMX GROMACS MD Studio · v0.6.07` and the environment panel identifies `F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe` as GROMACS 2025.1/CUDA. Select `C:\Users\LPY\Desktop\best.pdb`, set the new output directory to `C:\Users\LPY\Desktop\autogmx_repair_test_0607`, and run validation/preflight only.

- [ ] **Step 5: Inspect the repaired structure and audit reports**

Verify these files exist:

```text
C:\Users\LPY\Desktop\autogmx_repair_test_0607\01_structure\complex_input.repaired.pdb
C:\Users\LPY\Desktop\autogmx_repair_test_0607\01_structure\structure_repair.json
C:\Users\LPY\Desktop\autogmx_repair_test_0607\01_structure\structure_repair.txt
```

Read the reports as data. Confirm the duplicate identity is `F/1/NAP/HO3/`, the two distinct atoms are named `HO3A` and `HO3B`, the original `best.pdb` hash is unchanged, and no traceback contains `_runner`, `NameError`, or `Duplicate atom identifiers`.

- [ ] **Step 6: Stop before production MD**

Close or leave the app idle after successful validation. Do not click the action that starts parameterization/MD. Preserve the v0.6.07 output directory as remote verification evidence.

---

### Task 8: Publish the Verified Baseline to the User's GitHub Account

**Files:**
- Publish: the tracked source tree at the final clean commit.
- Exclude: all ignored caches, build outputs, test logs, `.zip` files, trajectories, user structures, and credentials.

**Interfaces:**
- Consumes: a clean `main` branch, successful remote evidence, and the user-approved private repository name `AutoGMX`.
- Produces: a private GitHub repository with `main` and annotated tag `v0.6.07`, both pointing to the verified release commit.

- [ ] **Step 1: Perform the final repository hygiene audit**

```powershell
git status --short
git ls-files | rg -i '(best\.pdb|\.xtc$|\.trr$|\.edr$|credential|token|secret|pytest-v0607|pyflakes-v0607|\.zip$)'
git log --oneline --decorate -5
```

Expected: worktree is clean and the sensitive/generated-file search returns no lines.

- [ ] **Step 2: Create the private empty GitHub repository**

Open the authenticated GitHub “New repository” page, set repository name to `AutoGMX`, visibility to **Private**, and do not initialize README, `.gitignore`, or license. Capture the resulting exact `owner/AutoGMX` URL from the browser instead of guessing the account name.

- [ ] **Step 3: Authenticate Git without exposing credentials**

Run `git credential-manager github login` and complete the browser/device authorization in the user's GitHub session. Do not print, save, or paste tokens into the repository or command line.

- [ ] **Step 4: Push main and the release tag**

Using the exact repository URL copied from Step 2, assign it to `$repositoryUrl`, derive the owner, and push:

```powershell
$repositoryUrl = (Get-Clipboard).Trim().TrimEnd('/')
if ($repositoryUrl -notmatch '^https://github\.com/[^/]+/AutoGMX$') {
  throw "Clipboard is not the new AutoGMX repository URL: $repositoryUrl"
}
$owner = ([Uri]$repositoryUrl).Segments[1].TrimEnd('/')
if (-not $owner) { throw "Cannot derive GitHub owner from $repositoryUrl" }
git remote add origin "https://github.com/$owner/AutoGMX.git"
git tag -a v0.6.07 -m "AutoGMX 0.6.07"
git push -u origin main
git push origin v0.6.07
```

Copy the literal repository URL from the browser before running the block; the owner must not be inferred from the Windows username.

- [ ] **Step 5: Verify the uploaded content through GitHub**

Use the GitHub connector to search the installed repositories for exact name `AutoGMX`, then fetch `version.py`, `workflow/pipeline.py`, `tests/test_undefined_name_regressions_v0607.py`, and `PYTHON_TEST_REPORT_V0607.md` from `main`. Confirm the visible version is `0.6.07`, both box-measurement references use `runner`, and the tag resolves to the same commit as the pushed release.

- [ ] **Step 6: Report completion**

Return the GitHub repository URL, final commit SHA, release tag, source ZIP path, SHA-256, local pytest result, static-audit result, and UU Remote `best.pdb` repair result. If repository creation or authentication fails, leave the tested local repository and release archive intact and report the exact blocking step without publishing elsewhere.
