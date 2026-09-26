# AutoGMX 0.5.96 VMD Memory-Safe Loading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent VMD out-of-memory termination by choosing a safe visualization-only frame stride, while preserving full-frame trajectories and analysis and publishing a verified AutoGMX 0.5.96 source release.

**Architecture:** Add one pure standard-library planner in `analysis/vmd_integration.py` that resolves automatic or manual VMD loading strides from the existing trajectory resource estimate. Pass the resolved stride through the existing Qt worker into Tcl, record it separately from the full-frame processing signature, and refresh only the small Tcl/manifest files when a cached trajectory is reused. Permit a narrowly checked 0.5.95-to-0.5.96 cache migration because the PBC processing pipeline is unchanged.

**Tech Stack:** Python 3.12, PySide6/Qt widgets and worker threads, VMD Tcl, pytest, PowerShell, standard-library JSON/ZIP/SHA256 tooling.

## Global Constraints

- Target version is exactly `0.5.96`.
- Automatic VMD loading targets at most `min(2 GiB, 20% of physical RAM)` estimated coordinate memory and at most approximately 2,000 loaded frames.
- If frame or coordinate-memory metadata is unavailable, automatic mode uses at least `step=10` and reports the incomplete estimate.
- `step=0` means automatic in the GUI; the value passed to Tcl must be an integer in `1..10000`.
- VMD stride affects visualization only. GROMACS commands, full-frame PBC processing, trajectories, analysis inputs, MD, `.cpt`, checkpoints and scientific results remain unchanged.
- A stride change must reuse valid `viewer_center.xtc`, `viewer_nojump.xtc` and `viewer_full.xtc` outputs and update only Tcl plus manifest metadata.
- Cross-version reuse is allowed only from 0.5.95 to 0.5.96 when every processing-signature field except `autogmx_version` is identical and every output fingerprint remains valid.
- Add no dependency, sampled XTC product, VMD installer, architecture probe, memory-monitor thread or unrelated refactor.
- Build only the reviewed source ZIP and SHA256; no EXE is required.
- Preserve `dist/AutoGMX-Source-v0.5.95.zip` with SHA256 `1786445135ecbe4b09f5a381333480f26a1ecb818a89d88654121dec73fbaf0e` and preserve its checksum record unchanged.
- The source tree has no usable Git metadata, so commit steps are replaced by test checkpoints and a versioned source archive.

---

### Task 1: Add the deterministic VMD frame-loading planner

**Files:**
- Create: `tests/test_vmd_memory_safety_v0596.py`
- Modify: `analysis/vmd_integration.py:25-45`
- Modify: `analysis/vmd_integration.py:674-725`

**Interfaces:**
- Consumes: `resources: Mapping[str, object]`, `requested_step: int`, and `total_memory_bytes: int | float`.
- Produces: `plan_vmd_frame_loading(...) -> dict[str, object]` with `viewer_frame_step`, `viewer_frame_step_source`, safe target, loaded estimates, risk flag and optional warning.

- [ ] **Step 1: Write the failing planner tests**

Create `tests/test_vmd_memory_safety_v0596.py` with these focused cases:

```python
"""Memory-safe VMD loading regressions for AutoGMX 0.5.96."""

from __future__ import annotations

from pathlib import Path

import pytest

from analysis.vmd_integration import (
    VmdIntegrationError,
    plan_vmd_frame_loading,
    prepare_vmd_session,
    render_vmd_tcl,
)


GIB = 1024**3


def test_auto_step_keeps_small_trajectory_complete() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 100, "estimated_vmd_coordinate_memory_bytes": 128 * 1024**2},
        requested_step=0,
        total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] == 1
    assert plan["viewer_frame_step_source"] == "auto"
    assert plan["estimated_vmd_loaded_frames"] == 100
    assert plan["high_risk"] is False


def test_auto_step_matches_user_out_of_memory_session() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 33069846654},
        requested_step=0,
        total_memory_bytes=31.82 * GIB,
    )
    assert plan["viewer_frame_step"] == 16
    assert plan["estimated_vmd_loaded_frames"] == 626
    assert plan["estimated_vmd_loaded_memory_bytes"] == 2066865416
    assert plan["safe_vmd_memory_target_bytes"] == 2 * GIB


def test_auto_step_caps_loaded_frame_count_for_small_system() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 100 * 1024**2},
        requested_step=0,
        total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] == 6
    assert plan["estimated_vmd_loaded_frames"] == 1667


@pytest.mark.parametrize("resources", [
    {"frames": None, "estimated_vmd_coordinate_memory_bytes": 100 * 1024**2},
    {"frames": 100, "estimated_vmd_coordinate_memory_bytes": None},
])
def test_auto_step_uses_safe_fallback_when_metadata_is_incomplete(resources) -> None:
    plan = plan_vmd_frame_loading(
        resources, requested_step=0, total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] >= 10
    assert "不完整" in str(plan["viewer_warning"])


@pytest.mark.parametrize("step", [1, 10, 20])
def test_manual_step_is_preserved(step: int) -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 33069846654},
        requested_step=step,
        total_memory_bytes=31.82 * GIB,
    )
    assert plan["viewer_frame_step"] == step
    assert plan["viewer_frame_step_source"] == "manual"


@pytest.mark.parametrize("step", [-1, 10001])
def test_requested_step_outside_gui_contract_is_rejected(step: int) -> None:
    with pytest.raises(VmdIntegrationError, match="1.*10,000|自动"):
        plan_vmd_frame_loading({}, requested_step=step, total_memory_bytes=16 * GIB)
```

- [ ] **Step 2: Run the tests and verify the planner import fails**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py -q
```

Expected: collection fails because `plan_vmd_frame_loading` does not exist.

- [ ] **Step 3: Add centralized safety constants and the pure planner**

Add these constants near the existing VMD constants in `analysis/vmd_integration.py`:

```python
VMD_VIEW_MEMORY_CAP_BYTES = 2 * 1024**3
VMD_VIEW_MEMORY_FRACTION = 0.20
VMD_VIEW_MAX_FRAMES = 2000
VMD_VIEW_FALLBACK_STEP = 10
VMD_VIEW_MAX_STEP = 10000
```

Add `plan_vmd_frame_loading` after `estimate_vmd_session_resources`:

```python
def plan_vmd_frame_loading(
    resources: Mapping[str, object],
    *,
    requested_step: int = 0,
    total_memory_bytes: int | float = 0,
) -> dict[str, object]:
    """Resolve one safe visualization-only stride from trajectory metadata."""
    try:
        requested = int(requested_step)
    except (TypeError, ValueError) as exc:
        raise VmdIntegrationError("VMD 加载步长必须是整数；0 表示自动。") from exc
    if requested < 0 or requested > VMD_VIEW_MAX_STEP:
        raise VmdIntegrationError("VMD 加载步长必须为自动或 1–10,000。")

    frames = int(resources.get("frames") or 0)
    memory = int(resources.get("estimated_vmd_coordinate_memory_bytes") or 0)
    physical = max(0, int(float(total_memory_bytes or 0)))
    target = min(
        VMD_VIEW_MEMORY_CAP_BYTES,
        int(physical * VMD_VIEW_MEMORY_FRACTION),
    ) if physical else VMD_VIEW_MEMORY_CAP_BYTES
    target = max(1, target)

    memory_step = math.ceil(memory / target) if memory else 1
    frame_step = math.ceil(frames / VMD_VIEW_MAX_FRAMES) if frames else 1
    incomplete = not memory or not frames
    automatic = max(1, memory_step, frame_step)
    if incomplete:
        automatic = max(automatic, VMD_VIEW_FALLBACK_STEP)
    step = automatic if requested == 0 else requested
    source = "auto" if requested == 0 else "manual"
    loaded_frames = math.ceil(frames / step) if frames else None
    loaded_memory = math.ceil(memory / step) if memory else None
    high_risk = source == "manual" and (
        (incomplete and step == 1)
        or (loaded_memory is not None and loaded_memory > target)
        or (loaded_frames is not None and loaded_frames > VMD_VIEW_MAX_FRAMES)
    )
    warning = "轨迹帧数或坐标内存估算不完整；自动使用保守步长。" if incomplete else None
    return {
        "viewer_frame_step": step,
        "viewer_frame_step_source": source,
        "recommended_viewer_frame_step": automatic,
        "safe_vmd_memory_target_bytes": target,
        "estimated_vmd_loaded_frames": loaded_frames,
        "estimated_vmd_loaded_memory_bytes": loaded_memory,
        "high_risk": high_risk,
        "viewer_warning": warning,
    }
```

Do not change the existing full-trajectory estimate or its 1.5 overhead multiplier.

- [ ] **Step 4: Run the focused planner tests**

Run the Step 2 command again.

Expected: all planner tests pass; session/Tcl tests added in Task 2 may still fail until their implementation is complete.

### Task 2: Apply the stride to Tcl, manifests and reusable caches

**Files:**
- Modify: `analysis/vmd_integration.py:735-760`
- Modify: `analysis/vmd_integration.py:795-920`
- Modify: `analysis/vmd_integration.py:893-1115`
- Modify: `tests/test_vmd_memory_safety_v0596.py`
- Modify: `tests/test_vmd_integration_v0540.py:145-360`

**Interfaces:**
- Consumes: `viewer_frame_step: int` and `viewer_frame_step_source: str` from the GUI worker.
- Produces: Tcl containing `step N`; session fields `viewer_frame_step`, `viewer_frame_step_source`, `estimated_vmd_loaded_frames`, and `estimated_vmd_loaded_memory_bytes`; strict one-time 0.5.95 cache migration.

- [ ] **Step 1: Add failing Tcl, manifest, same-version reuse and migration tests**

Append focused tests to `tests/test_vmd_memory_safety_v0596.py`. Reuse the `RecordingRunner`, `_gro_text` and input construction patterns from `tests/test_vmd_integration_v0540.py`; keep the new test file independent by defining its own six-atom GRO helper and recording runner.

The tests must assert these exact contracts:

```python
def test_tcl_uses_validated_viewer_step() -> None:
    script = render_vmd_tcl(
        {
            "protein": True, "nucleic": False, "ligand_resnames": [],
            "water_resnames": [], "ion_resnames": [], "other_resnames": [],
        },
        frame_step=16,
    )
    assert "first 0 last -1 step 16 waitfor all" in script
    assert "step 1 waitfor all" not in script


@pytest.mark.parametrize("step", [0, -1, 10001])
def test_tcl_rejects_non_launchable_step(step: int) -> None:
    with pytest.raises(VmdIntegrationError, match="1.*10,000"):
        render_vmd_tcl({}, frame_step=step)
```

For a newly prepared session with `viewer_frame_step=16` and source `auto`, assert:

```python
assert session["viewer_frame_step"] == 16
assert session["viewer_frame_step_source"] == "auto"
assert session["estimated_vmd_loaded_frames"] == 7  # 100 full frames
assert "step 16" in Path(str(session["script"])).read_text(encoding="utf-8")
```

Call `prepare_vmd_session` again for the same input with `viewer_frame_step=20`. Assert `reused is True`, the second runner has no calls, the script now contains `step 20` and not `step 16`, and the script fingerprint in `output_fingerprints` matches the rewritten script.

For the migration test, create a valid current session, edit its manifest so both `signature_payload.autogmx_version` and top-level `autogmx_version` are `0.5.95`, recompute the stored signature from the modified payload, then call `prepare_vmd_session` under 0.5.96. Assert reuse, zero runner calls, `cache_migrated_from_version == "0.5.95"`, and current signature metadata. Add two rejection variants: change `pbc_pipeline` and corrupt one output; each must refuse migration and invoke the runner.

- [ ] **Step 2: Run the new session tests and verify the old fixed-step behavior fails**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py -q
```

Expected: new Tcl/session/migration tests fail because `render_vmd_tcl` and `prepare_vmd_session` do not accept a viewer step; existing tests still pass.

- [ ] **Step 3: Parameterize Tcl without changing trajectory generation**

Change the `render_vmd_tcl` signature to:

```python
def render_vmd_tcl(
    components: Mapping[str, object],
    *,
    trajectory_type: str = "xtc",
    replica_boundaries: Mapping[str, object] | None = None,
    frame_step: int = 1,
) -> str:
```

Convert and validate `frame_step` against `1..VMD_VIEW_MAX_STEP`, then replace only the fixed Tcl token:

```python
f"mol addfile $autogmx_trajectory type {traj_type} first 0 last -1 step {step} waitfor all",
```

Leave `prepare_full_viewer_trajectory` and every GROMACS command unchanged. Existing callers that omit `frame_step` remain at 1.

- [ ] **Step 4: Separate viewer metadata from the full-frame processing signature**

Keep `_session_signature(...)["frame_step"] == 1`; it describes the full processed trajectory. Extend `prepare_vmd_session` with keyword-only defaults:

```python
viewer_frame_step: int = 1,
viewer_frame_step_source: str = "manual",
```

Validate the step and source before cache lookup. Add a small private helper that derives these four manifest fields from the already estimated/cached resources:

```python
{
    "viewer_frame_step": step,
    "viewer_frame_step_source": source,
    "estimated_vmd_loaded_frames": math.ceil(frames / step) if frames else None,
    "estimated_vmd_loaded_memory_bytes": math.ceil(memory / step) if memory else None,
}
```

Apply these fields to both new and reused payloads. Pass `frame_step=step` to `render_vmd_tcl` in both paths.

- [ ] **Step 5: Add strict 0.5.95-to-0.5.96 cache compatibility**

Extend `_valid_cached_session` to receive the current `signature_payload`. An exact signature remains the first accepted case. A mismatched signature is accepted only when:

```python
old_payload.get("autogmx_version") == "0.5.95"
and new_payload.get("autogmx_version") == "0.5.96"
and {k: v for k, v in old_payload.items() if k != "autogmx_version"}
    == {k: v for k, v in new_payload.items() if k != "autogmx_version"}
```

The existing full `output_fingerprints(paths) == output_rows` verification must run before returning either exact or migrated payload. For a migrated payload, set `cache_migrated_from_version` to `0.5.95`, replace its signature and signature payload with current values, and let `prepare_vmd_session` atomically write the migrated manifest. No other version pair is compatible.

- [ ] **Step 6: Refresh only the cached Tcl and its fingerprint**

On a valid cached session:

1. reconstruct the script path, trajectory suffix and cached components;
2. atomically rewrite the script with the requested `frame_step` and existing replica-boundary mapping;
3. replace only the script row in `output_fingerprints` with `output_fingerprints([script])[0]`;
4. update viewer metadata, `reused`, `last_reused_utc`, VMD installation and manifest path;
5. atomically write the manifest and return without invoking `runner`.

Do not re-fingerprint unchanged multi-gigabyte trajectories after `_valid_cached_session` has already validated them.

- [ ] **Step 7: Run VMD core and cache regressions**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: all selected tests pass. Existing default callers still produce `step 1`; new explicit viewer steps update Tcl without sampled GROMACS output.

### Task 3: Add the automatic/manual GUI control and worker wiring

**Files:**
- Modify: `app/gui/main_window.py:5609-5685`
- Modify: `app/gui/main_window.py:5825-5910`
- Modify: `app/gui/main_window.py:6258-6288`
- Modify: `app/gui/main_window.py:6370-6525`
- Modify: `app/gui/main_window.py:6577-6595`
- Modify: `tests/test_vmd_memory_safety_v0596.py`
- Test: `tests/test_qt_analysis_layout_v0535.py`
- Test: `tests/test_vmd_progress_thread_safety_v0595.py`

**Interfaces:**
- Consumes: `plan_vmd_frame_loading` and `QSpinBox.value()` where 0 means automatic.
- Produces: resolved viewer step/source passed through `VmdSessionWorker` into `prepare_vmd_session`; user-visible prediction and default-cancel high-risk confirmation.

- [ ] **Step 1: Add failing GUI source and worker-contract tests**

Append tests that read the `AnalysisPage` and `VmdSessionWorker` source sections and assert:

```python
assert "self.vmd_frame_step = QSpinBox()" in source
assert "self.vmd_frame_step.setRange(0, 10000)" in source
assert 'self.vmd_frame_step.setSpecialValueText("自动（推荐）")' in source
assert "self.vmd_frame_step.setEnabled(not busy)" in source
assert "plan_vmd_frame_loading(" in startup
assert "requested_step=self.vmd_frame_step.value()" in startup
assert "viewer_frame_step" in worker
assert "viewer_frame_step_source" in worker
assert "QMessageBox.No" in startup
```

Also preserve the v0.5.95 thread-safety assertions: no worker-started lambda, GUI startup status before `thread.start()`, and QObject-slot progress connection.

- [ ] **Step 2: Run the GUI contract tests and verify the control is absent**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_qt_analysis_layout_v0535.py -q
```

Expected: new GUI assertions fail; existing thread and layout checks pass.

- [ ] **Step 3: Add the non-technical stride control**

In the “完整轨迹与 VMD” group, create:

```python
self.vmd_frame_step = QSpinBox()
self.vmd_frame_step.setRange(0, 10000)
self.vmd_frame_step.setValue(0)
self.vmd_frame_step.setSpecialValueText("自动（推荐）")
self.vmd_frame_step.setToolTip(
    "只控制 VMD 显示多少帧；自动模式不会改变分析或原始轨迹。"
)
vmd_options = QFormLayout()
vmd_options.addRow("VMD 加载步长", self.vmd_frame_step)
vmd_layout.addLayout(vmd_options)
```

Update the hint to state that automatic mode limits VMD memory while analysis and corrected trajectories retain all frames. In `_update_vmd_buttons`, add `self.vmd_frame_step.setEnabled(not busy)` after the existing early guard.

- [ ] **Step 4: Pass the resolved plan through the existing worker**

Extend `VmdSessionWorker.__init__` with `viewer_frame_step: int` and `viewer_frame_step_source: str`; store both and pass them as keyword arguments to `prepare_vmd_session`.

In `_start_vmd_session`, replace the old 80%-RAM full-frame warning with:

```python
from analysis.vmd_integration import plan_vmd_frame_loading

viewer_plan = plan_vmd_frame_loading(
    resources,
    requested_step=self.vmd_frame_step.value(),
    total_memory_bytes=total_memory_bytes,
)
viewer_step = int(viewer_plan["viewer_frame_step"])
viewer_source = str(viewer_plan["viewer_frame_step_source"])
```

If `viewer_plan["high_risk"]` is true, show one confirmation containing the selected step, loaded-frame estimate, loaded-memory estimate and recommended automatic step. Use `QMessageBox.Yes | QMessageBox.No` with `QMessageBox.No` as the default; return unless the user explicitly chooses Yes. Automatic mode never prompts when it satisfies its own target.

Append one analysis log line with the chosen step/source and estimates. Pass `viewer_step` and `viewer_source` into `VmdSessionWorker`. Keep all existing VMD/GROMACS concurrency, disk-space, thread-safety and lifecycle logic unchanged.

- [ ] **Step 5: Report the effective step after launch**

In `_on_vmd_done`, include `result["viewer_frame_step"]`, estimated loaded frames and loaded memory in `vmd_status` and the analysis log before the existing PID/session text. Use “自动” or “手动” from `viewer_frame_step_source`; do not call it an analysis sampling step.

- [ ] **Step 6: Run GUI, worker and VMD regressions**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_qt_analysis_layout_v0535.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_integration_v0540.py -q
```

Expected: all selected tests pass and the v0.5.95 GUI-thread fix remains intact.

### Task 4: Synchronize the 0.5.96 release contract and documentation

**Files:**
- Create: `tests/test_release_v0596.py`
- Modify: `tests/test_release_v0595.py`
- Modify: `version.py:10`
- Modify: `pyproject.toml:3`
- Modify: `app/__init__.py:6`
- Modify: `workflow/__init__.py:6`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`
- Modify: `packaging/build_release_archives.py:57`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `INSTALLATION.md`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0596.md`
- Existing: `docs/superpowers/specs/2026-08-21-vmd-memory-safe-loading-v0596-design.md`
- Existing: `docs/superpowers/plans/2026-08-21-vmd-memory-safe-loading-v0596.md`

**Interfaces:**
- Consumes: current version constants and `packaging.build_release_archives.SOURCE_FILES`.
- Produces: a consistent 0.5.96 release contract and source-builder inclusion of the new records.

- [ ] **Step 1: Write failing 0.5.96 release tests**

Create `tests/test_release_v0596.py` by following `tests/test_release_v0595.py`, changing every active target to 0.5.96 and requiring:

```python
assert version.__version__ == "0.5.96"
assert app.__version__ == "0.5.96"
assert workflow.__version__ == "0.5.96"
assert project["project"]["version"] == "0.5.96"
assert 'AppVersion "0.5.96"' in installer_iss
assert '!define APP_VERSION "0.5.96"' in installer_nsi
assert "MODIFIED_FILES_V0596.md" in archives.SOURCE_FILES
assert "PYTHON_TEST_REPORT_V0596.md" in archives.SOURCE_FILES
```

Add an existence/discovery test for both new record files, understanding that the test report deliberately remains absent until Task 5 records measured results.

- [ ] **Step 2: Run the release test and verify the 0.5.95 identifiers fail**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0596.py -q
```

Expected: target-version and source-list checks fail; the report-existence check also fails.

- [ ] **Step 3: Update only active version/fallback identifiers**

Set 0.5.96 in `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, and both installer fallback/example locations. Do not rewrite historical 0.5.95 specs, plans, reports or release sections; the obsolete former-current-version test is the sole exception described next.

`tests/test_release_v0595.py::test_all_current_version_identifiers_are_v0595` is explicitly a former-current-version assertion and becomes false by design. Remove only that test and its now-unused `tomllib`, `app`, `version` and `workflow` imports. Keep both 0.5.95 source-record/discovery tests unchanged so the historical release files remain protected.

- [ ] **Step 4: Reserve the 0.5.96 records and write user-facing documentation**

Add `MODIFIED_FILES_V0596.md` and `PYTHON_TEST_REPORT_V0596.md` immediately after the 0.5.95 pair in `SOURCE_FILES`.

Update current-version text and add a leading 0.5.96 section to the four user documents. State these facts consistently:

- default VMD loading is automatic and visualization-only;
- `0` means automatic, manual `1..10000` remains available;
- the user case selects `step=16` instead of loading all 10,001 frames;
- full trajectories, PBC processing and scientific analysis are not sampled;
- compatible 0.5.95 VMD outputs are migrated without rerunning GROMACS;
- 64-bit VMD remains recommended even though the safe stride supports the reported 32-bit failure case.

Create `MODIFIED_FILES_V0596.md` listing production code, tests, design/plan, version/packaging files, documentation and final test report. Explicitly record scientific invariants and preserved 0.5.95 artifacts.

- [ ] **Step 5: Run release, installer and packaging tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0596.py tests\test_release_v0595.py tests\test_installer_layer_v055.py tests\test_packaging_fusion_v055.py tests\test_deploy_layer_v055.py -q
```

Expected: only the deliberate missing `PYTHON_TEST_REPORT_V0596.md` existence assertion fails. The retained 0.5.95 source-record/discovery tests pass. Do not weaken archive-record preservation checks.

### Task 5: Complete verification, report and source release

**Files:**
- Create: `PYTHON_TEST_REPORT_V0596.md`
- Create: `dist/AutoGMX-Source-v0.5.96.zip`
- Create: `dist/AutoGMX-Source-v0.5.96.zip.sha256`
- Preserve: `dist/AutoGMX-Source-v0.5.95.zip`
- Preserve: `dist/AutoGMX-Source-v0.5.95.zip.sha256`

**Interfaces:**
- Consumes: the completed 0.5.96 implementation and release contract.
- Produces: measured test evidence, independently verified source ZIP/SHA256 and extracted-package regression evidence.

- [ ] **Step 1: Compile all shipped Python source**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q analysis app config configs environment installer packaging tests virtualization workflow *.py
```

Expected: exit code 0 with no syntax errors.

- [ ] **Step 2: Run the focused VMD/release set before the report exists**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py tests\test_qt_analysis_layout_v0535.py tests\test_release_v0596.py -q
```

Expected: only the deliberate missing-report assertion fails; all production, cache, Tcl, GUI, thread and version checks pass.

- [ ] **Step 3: Run the complete pre-report suite**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: the same single missing-report assertion is the only failure. Preserve the command output so the report can quote exact counts, subtests, warnings and elapsed time without guessing.

- [ ] **Step 4: Write the measured 0.5.96 test report**

Print environment versions:

```powershell
& '.\.test-venv\Scripts\python.exe' -c "import platform,sys,pytest,PySide6; print('Python='+platform.python_version()); print('PySide6='+PySide6.__version__); print('pytest='+pytest.__version__); print('Platform='+sys.platform)"
```

Create `PYTHON_TEST_REPORT_V0596.md` with title `# AutoGMX 0.5.96 Python test report` and date `2026-08-21`. Copy environment and test outputs verbatim. Record the user evidence (`WIN32`, 183,703 atoms, 10,001 frames, 30.80 GiB estimate and VMD out-of-memory), automatic `step=16`, cache migration tests, scientific invariants, focused/full results, and whether a real installed-VMD smoke test ran. Do not claim an external VMD run unless it actually occurred.

- [ ] **Step 5: Re-run focused and complete tests with the report present**

Run the Step 2 focused command and then:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: both commands pass with zero failures. Update the report with final observed counts and elapsed times.

- [ ] **Step 6: Reconfirm the immutable 0.5.95 baseline**

Run:

```powershell
$old = (Get-FileHash -Algorithm SHA256 -LiteralPath 'dist\AutoGMX-Source-v0.5.95.zip').Hash.ToLowerInvariant()
if ($old -ne '1786445135ecbe4b09f5a381333480f26a1ecb818a89d88654121dec73fbaf0e') { throw "0.5.95 ZIP changed" }
$oldRecord = (Get-Content -LiteralPath 'dist\AutoGMX-Source-v0.5.95.zip.sha256' -Raw).Trim()
if ($oldRecord -ne '1786445135ecbe4b09f5a381333480f26a1ecb818a89d88654121dec73fbaf0e  AutoGMX-Source-v0.5.95.zip') { throw "0.5.95 checksum record changed" }
```

Expected: exit code 0.

- [ ] **Step 7: Build and internally verify only the 0.5.96 source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Expected outputs are `dist/AutoGMX-Source-v0.5.96.zip` and its `.sha256`; the builder reopens and verifies layout, manifest, sizes and per-file hashes.

- [ ] **Step 8: Independently verify SHA256 and extracted-package tests**

Compare the ZIP hash with the record using `Get-FileHash`. Extract into a new `.release-verify-v0596` directory that must not already exist. From the extracted `AutoGMX-Source-v0.5.96` directory, run:

```powershell
& $python -m pytest tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_release_v0596.py -q
```

Expected: all packaged focused tests pass without importing development-tree modules.

- [ ] **Step 9: Reconfirm preservation and hand off**

Repeat Step 6, then report the absolute 0.5.96 ZIP path, size, SHA256, focused/full/extracted test counts, automatic step for the user case, and the absence or result of a real VMD smoke test. Instruct the user to extract 0.5.96 to a new directory, reuse the existing runtime/GROMACS/project, leave “VMD 加载步长” on “自动（推荐）”, and retry the processed VMD button.
