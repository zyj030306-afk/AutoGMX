# AutoGMX 0.5.95 VMD Progress Thread-Safety Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate the Windows `0xC0000005` crash caused by a VMD worker-thread lambda updating Qt widgets, then publish a verified AutoGMX 0.5.95 source archive without changing trajectory science or overwriting 0.5.94.

**Architecture:** Remove the one-purpose `VmdSessionWorker.started` signal and its unbound Python lambda. Initialize the 1% VMD startup status synchronously on `AnalysisPage` before `QThread.start()`, while retaining the existing QObject-slot connection for all later worker progress. Lock the thread boundary with a focused source regression, then reuse the established version, documentation, source-archive, manifest, and SHA256 release machinery.

**Tech Stack:** Python 3.12, PySide6/Qt `QObject` and `QThread`, pytest, PowerShell, standard-library ZIP/SHA256 tooling.

## Global Constraints

- Target version is exactly `0.5.95`.
- Remove `worker.started → lambda → QWidget`; no worker-thread callable may directly update a QWidget.
- Keep `worker.progress.connect(self._on_vmd_progress)` and all finished/failed/cancelled lifecycle connections.
- Do not change VMD Tcl, VMD discovery/validation, GROMACS commands, PBC handling, trajectory frames/content, ligand display, analysis concurrency, MD, `.cpt`, command checkpoints, or recovery behavior.
- Add no dependency, thread wrapper, shared abstraction, VMD download, or silent installation path.
- Build only the reviewed source ZIP and SHA256; no EXE is required.
- Preserve `dist/AutoGMX-Source-v0.5.94.zip` with SHA256 `fe081b5aff0ac401d36ad683c6f1ae03158abeac8f6a1304b09c9eb949ad7531` and preserve its checksum record unchanged.
- The source tree has no usable Git metadata, so no commit steps can be executed.

---

### Task 1: Lock and remove the cross-thread QWidget startup path

**Files:**
- Create: `tests/test_vmd_progress_thread_safety_v0595.py`
- Modify: `app/gui/main_window.py:5609-5629`
- Modify: `app/gui/main_window.py:6496-6527`
- Test: `tests/test_vmd_integration_v0540.py`
- Test: `tests/test_analysis_worker_lifetime_v0529.py`

**Interfaces:**
- Consumes: `VmdSessionWorker.run() -> None`, `AnalysisPage._on_vmd_progress(str, float) -> None`, and the existing `VmdSessionWorker.progress: Signal(str, float)`.
- Produces: startup progress initialized on the GUI thread before `QThread.start()`; unchanged queued worker progress and completion lifecycle.

- [ ] **Step 1: Write the failing thread-boundary regression**

Create `tests/test_vmd_progress_thread_safety_v0595.py` with the exact checks below:

```python
"""VMD GUI-thread regressions for AutoGMX 0.5.95."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
GUI_SOURCE = (ROOT / "app" / "gui" / "main_window.py").read_text(
    encoding="utf-8",
)


def _section(start: str, end: str) -> str:
    begin = GUI_SOURCE.index(start)
    finish = GUI_SOURCE.index(end, begin)
    return GUI_SOURCE[begin:finish]


def test_vmd_worker_has_no_started_signal_that_can_call_widgets_directly() -> None:
    worker = _section("class VmdSessionWorker(QObject):", "class AnalysisPage(QWidget):")
    assert "started = Signal()" not in worker
    assert "self.started.emit()" not in worker


def test_vmd_startup_status_is_set_on_gui_before_qthread_start() -> None:
    startup = _section(
        "    def _start_vmd_session(self, mode: str) -> None:",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    marker = 'self._on_vmd_progress("正在启动 VMD 工作线程", 1.0)'
    assert "worker.started.connect(lambda" not in startup
    assert startup.index(marker) < startup.index("thread.start()")


def test_vmd_runtime_progress_keeps_the_qobject_slot_connection() -> None:
    startup = _section(
        "    def _start_vmd_session(self, mode: str) -> None:",
        "    @Slot(str, float)\n    def _on_vmd_progress",
    )
    assert "worker.progress.connect(self._on_vmd_progress)" in startup
    assert "worker.finished.connect(self._on_vmd_done)" in startup
    assert "worker.failed.connect(self._on_vmd_failed)" in startup
    assert "worker.cancelled.connect(self._on_vmd_cancelled)" in startup
    assert "self._vmd_worker = worker" in startup
```

- [ ] **Step 2: Run the regression and verify it fails on 0.5.94**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_progress_thread_safety_v0595.py -q
```

Expected: two tests fail because `VmdSessionWorker.started`, `self.started.emit()`, and `worker.started.connect(lambda: ...)` still exist and the GUI-thread startup marker is absent; the lifecycle-preservation test passes.

- [ ] **Step 3: Delete the one-purpose worker startup signal and emit**

In `VmdSessionWorker`, change the signal declarations and the start of `run()` to:

```python
class VmdSessionWorker(QObject):
    """Prepare a checkpointed full/raw trajectory session and launch VMD."""

    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    # __init__ remains unchanged.

    @Slot()
    def run(self) -> None:
        try:
            # Existing imports and preparation logic remain unchanged.
```

Delete only `started = Signal()` and `self.started.emit()`. Do not alter `progress`, terminal signals, `ProgressRunner`, or VMD/GROMACS calls.

- [ ] **Step 4: Initialize startup progress in the GUI thread**

Replace the unsafe startup connection and final start sequence with:

```python
worker.moveToThread(thread)
thread.started.connect(worker.run)
worker.progress.connect(self._on_vmd_progress)
worker.finished.connect(self._on_vmd_done)
worker.failed.connect(self._on_vmd_failed)
worker.cancelled.connect(self._on_vmd_cancelled)
# Existing quit/deleteLater connections remain unchanged.

self._vmd_thread = thread
self._vmd_worker = worker
self._vmd_output_dir = output_dir
# Existing ensemble-boundary log remains unchanged.
self._update_vmd_buttons()
self._on_vmd_progress("正在启动 VMD 工作线程", 1.0)
thread.start()
```

Delete only `worker.started.connect(lambda: self._on_vmd_progress(...))`. Calling `_on_vmd_progress` here is safe because `_start_vmd_session` is entered from the GUI button handler on the main Qt thread.

- [ ] **Step 5: Run the focused VMD and worker-lifetime tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_progress_thread_safety_v0595.py tests\test_vmd_integration_v0540.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: all selected tests pass; the source regression proves the screenshot call chain no longer exists and the established VMD lifecycle remains present.

### Task 2: Synchronize the 0.5.95 release contract

**Files:**
- Create: `tests/test_release_v0595.py`
- Modify: `version.py:10`
- Modify: `pyproject.toml:3`
- Modify: `app/__init__.py:6`
- Modify: `workflow/__init__.py:6`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`
- Modify: `packaging/build_release_archives.py:56`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `INSTALLATION.md`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0595.md`
- Existing: `docs/superpowers/specs/2026-08-20-vmd-progress-thread-safety-v0595-design.md`
- Existing: `docs/superpowers/plans/2026-08-20-vmd-progress-thread-safety-v0595.md`

**Interfaces:**
- Consumes: `version.__version__: str`, package fallback identifiers, installer fallback identifiers, and `packaging.build_release_archives.SOURCE_FILES`.
- Produces: one consistent `0.5.95` version contract and a source manifest that reserves both final 0.5.95 release records.

- [ ] **Step 1: Write failing target-version and packaging-list tests**

Create `tests/test_release_v0595.py`:

```python
"""Release-contract regressions for AutoGMX 0.5.95."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import app
import version
import workflow


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as archives  # noqa: E402


def test_all_current_version_identifiers_are_v0595() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert version.__version__ == "0.5.95"
    assert app.__version__ == "0.5.95"
    assert workflow.__version__ == "0.5.95"
    assert project["project"]["version"] == "0.5.95"
    assert 'AppVersion "0.5.95"' in (
        ROOT / "packaging" / "installer.iss"
    ).read_text(encoding="utf-8")
    assert '!define APP_VERSION "0.5.95"' in (
        ROOT / "packaging" / "installer.nsi"
    ).read_text(encoding="utf-8")


def test_source_archive_reserves_v0595_release_records() -> None:
    listed = set(archives.SOURCE_FILES)
    assert "MODIFIED_FILES_V0595.md" in listed
    assert "PYTHON_TEST_REPORT_V0595.md" in listed
```

- [ ] **Step 2: Run the release tests and verify they fail on 0.5.94**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0595.py -q
```

Expected: both tests fail because current identifiers are `0.5.94` and the 0.5.95 records are not listed.

- [ ] **Step 3: Update only current/fallback release identifiers**

Set `0.5.95` in:

```text
version.py                         __version__
pyproject.toml                     project.version
app/__init__.py                    fallback __version__
workflow/__init__.py               fallback __version__
packaging/installer.iss            command example and AppVersion fallback
packaging/installer.nsi            command example and APP_VERSION fallback
```

Do not rewrite historical version strings in earlier specs, plans, reports, modification sections, or versioned test filenames.

- [ ] **Step 4: Reserve the two 0.5.95 release records in the source builder**

Immediately after the 0.5.94 pair in `SOURCE_FILES`, add:

```python
"MODIFIED_FILES_V0594.md", "PYTHON_TEST_REPORT_V0594.md",
"MODIFIED_FILES_V0595.md", "PYTHON_TEST_REPORT_V0595.md",
```

The report file is created after the measured full test run in Task 3; `source_paths()` already ignores absent paths safely.

- [ ] **Step 5: Add concise current-version documentation and the modified-file manifest**

Make these exact documentation changes:

- `README.md`: change the current version and default source ZIP to 0.5.95; insert a first release section explaining the VMD `0xC0000005` Qt-thread fix and unchanged trajectory/MD behavior.
- `USER_GUIDE.md`: change the applicable/current source package to 0.5.95; add that VMD startup progress is now initialized on the GUI thread and normal worker progress remains queued.
- `INSTALLATION.md`: change current source package examples to 0.5.95; state that users affected by the immediate VMD crash must launch from the new extracted 0.5.95 directory, while existing runtime/GROMACS/project data are reusable.
- `MODIFICATION_NOTES.md`: insert a leading `# 0.5.95：VMD 进度线程安全修复` section naming the screenshot stack, removed signal/lambda path, unchanged scientific inputs, and verified source release boundary.
- `MODIFIED_FILES_V0595.md`: list `app/gui/main_window.py`, both new tests, this spec and plan, the six version/installer files, source builder, four documentation files, and `PYTHON_TEST_REPORT_V0595.md`; record that VMD/GROMACS/trajectory/MD/checkpoints are unchanged.

Do not delete or edit the historical 0.5.94 release section or files.

- [ ] **Step 6: Run version, release, installer, and packaging tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0595.py tests\test_installer_layer_v055.py tests\test_packaging_fusion_v055.py tests\test_deploy_layer_v055.py -q
```

Expected: all selected tests pass with project, app, workflow, installer, and source-builder metadata resolving to 0.5.95.

### Task 3: Run complete verification and publish the measured test report

**Files:**
- Modify: `tests/test_release_v0595.py`
- Create: `PYTHON_TEST_REPORT_V0595.md`
- Test: complete source tree

**Interfaces:**
- Consumes: the Task 1 thread fix and Task 2 release contract.
- Produces: measured compile/test evidence and source-path proof for both 0.5.95 release records.

- [ ] **Step 1: Add the failing release-record existence test**

Append to `tests/test_release_v0595.py`:

```python
def test_v0595_release_records_exist_and_are_discoverable() -> None:
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    for name in ("MODIFIED_FILES_V0595.md", "PYTHON_TEST_REPORT_V0595.md"):
        assert (ROOT / name).is_file()
        assert name in discovered
```

- [ ] **Step 2: Run the new existence test and verify the report is still missing**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0595.py::test_v0595_release_records_exist_and_are_discoverable -q
```

Expected: FAIL because `PYTHON_TEST_REPORT_V0595.md` does not yet exist; do not create a report containing guessed results.

- [ ] **Step 3: Compile all shipped Python source**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q analysis app config configs environment installer packaging tests virtualization workflow *.py
```

Expected: exit code 0 with no syntax errors.

- [ ] **Step 4: Run the focused VMD/release regression set**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_progress_thread_safety_v0595.py tests\test_vmd_integration_v0540.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py tests\test_release_v0595.py -q
```

Expected: only the deliberately premature release-record existence test fails because the measured report is not written yet; every production-code, VMD, thread, and version check passes.

- [ ] **Step 5: Run the complete test suite**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: the same single release-record existence test fails and no other test fails. Record the exact pass/fail/subtest/warning counts and elapsed time from this run; this establishes that the report itself is the only missing release input.

- [ ] **Step 6: Write the measured 0.5.95 test report**

First print the environment versions:

```powershell
& '.\.test-venv\Scripts\python.exe' -c "import platform,sys,pytest,PySide6; print('Python='+platform.python_version()); print('PySide6='+PySide6.__version__); print('pytest='+pytest.__version__); print('Platform='+sys.platform)"
```

Create `PYTHON_TEST_REPORT_V0595.md` with the fixed title `# AutoGMX 0.5.95 Python test report` and date `2026-08-20`. Copy the four printed environment values verbatim. Record the original `VmdSessionWorker.run → started.emit → lambda → _on_vmd_progress → QProgressBar.setValue` stack and native `0xC0000005` result. Record the observed pre-fix focused failure count, compilation result, pre-report focused/full results, and then the final post-report focused/full counts from Step 7. State that the startup signal/lambda was removed while queued worker progress and terminal lifecycle remain; VMD Tcl, GROMACS, PBC, trajectories, analysis, MD and checkpoints are unchanged. Do not claim a real installed-VMD smoke test unless one actually ran, and do not leave labels such as `TBD`, `pending`, or `exact count here` in the report.

- [ ] **Step 7: Re-run focused and complete tests with the report present**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_progress_thread_safety_v0595.py tests\test_vmd_integration_v0540.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py tests\test_release_v0595.py -q
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: both commands pass with zero failures. Update `PYTHON_TEST_REPORT_V0595.md` once with the final exact counts and elapsed times if they differ from the pre-report run.

### Task 4: Build and independently verify the 0.5.95 source release

**Files:**
- Create: `dist/AutoGMX-Source-v0.5.95.zip`
- Create: `dist/AutoGMX-Source-v0.5.95.zip.sha256`
- Preserve: `dist/AutoGMX-Source-v0.5.94.zip`
- Preserve: `dist/AutoGMX-Source-v0.5.94.zip.sha256`

**Interfaces:**
- Consumes: the complete tested 0.5.95 source tree and `packaging.build_release_archives.main(["--source-only"])`.
- Produces: one internally and independently verified source ZIP plus matching lowercase SHA256 record.

- [ ] **Step 1: Reconfirm the immutable 0.5.94 baseline before building**

Run:

```powershell
$old = (Get-FileHash -Algorithm SHA256 -LiteralPath 'dist\AutoGMX-Source-v0.5.94.zip').Hash.ToLowerInvariant()
if ($old -ne 'fe081b5aff0ac401d36ad683c6f1ae03158abeac8f6a1304b09c9eb949ad7531') { throw "0.5.94 ZIP changed before release" }
$oldRecord = (Get-Content -LiteralPath 'dist\AutoGMX-Source-v0.5.94.zip.sha256' -Raw).Trim()
if ($oldRecord -ne 'fe081b5aff0ac401d36ad683c6f1ae03158abeac8f6a1304b09c9eb949ad7531  AutoGMX-Source-v0.5.94.zip') { throw "0.5.94 checksum record changed" }
```

Expected: no output and exit code 0.

- [ ] **Step 2: Build and internally verify only the source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected outputs:

```text
dist/AutoGMX-Source-v0.5.95.zip
dist/AutoGMX-Source-v0.5.95.zip.sha256
```

The builder must re-open the ZIP and validate its unique top-level prefix, manifest schema/version, unique deflated entries, file set, sizes, and per-file SHA256 values.

- [ ] **Step 3: Independently compare the 0.5.95 SHA256 record**

Run:

```powershell
$zip = 'dist\AutoGMX-Source-v0.5.95.zip'
$record = 'dist\AutoGMX-Source-v0.5.95.zip.sha256'
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
$expected = ((Get-Content -LiteralPath $record -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
if ($actual -ne $expected) { throw "0.5.95 SHA256 mismatch" }
Write-Output ("SHA256=" + $actual)
```

Expected: one `SHA256=<64 lowercase hex characters>` line and exit code 0.

- [ ] **Step 4: Test the extracted archive without reading development modules**

Run in a new verification directory; fail instead of deleting if it already exists:

```powershell
$verify = Join-Path (Get-Location) '.release-verify-v0595'
if (Test-Path -LiteralPath $verify) { throw "Verification directory already exists: $verify" }
Expand-Archive -LiteralPath 'dist\AutoGMX-Source-v0.5.95.zip' -DestinationPath $verify
$packaged = Join-Path $verify 'AutoGMX-Source-v0.5.95'
$python = (Resolve-Path '.\.test-venv\Scripts\python.exe').Path
Push-Location $packaged
try {
    & $python -m pytest tests\test_vmd_progress_thread_safety_v0595.py tests\test_vmd_integration_v0540.py tests\test_release_v0595.py -q
    if ($LASTEXITCODE -ne 0) { throw "Packaged regression tests failed" }
} finally {
    Pop-Location
}
```

Expected: all packaged focused tests pass from the extracted tree.

- [ ] **Step 5: Reconfirm 0.5.94 preservation and hand off 0.5.95**

Run the Step 1 baseline command again. Expected: the same 0.5.94 ZIP hash and record; only the new 0.5.95 pair is added.

Report these final facts to the user:

- fixed source file and removed unsafe call chain;
- focused and complete test counts;
- 0.5.95 ZIP absolute path, size, and SHA256;
- extracted-archive regression result;
- explicit statement that no real VMD smoke test ran unless it actually did;
- instruction to extract 0.5.95 into a new directory, reuse the existing runtime/GROMACS/project, and retry “直接用 VMD 打开原始轨迹” first.
