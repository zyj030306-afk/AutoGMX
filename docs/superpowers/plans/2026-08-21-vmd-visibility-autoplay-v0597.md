# AutoGMX 0.5.97 VMD Visibility and Autoplay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users choose the initial solvent/ion visibility and automatically play multi-frame VMD trajectories without changing trajectory contents, sampling or scientific analysis.

**Architecture:** Extend the existing viewer-only state passed from `AnalysisPage` through `VmdSessionWorker` to `prepare_vmd_session()` and `render_vmd_tcl()`. Keep solvent/ion atoms in every trajectory, vary only representation visibility, and issue a guarded `animate forward` after all frames and representations load. Replace application-version cache invalidation with an explicit VMD processing revision so Tcl-only releases reuse validated multi-gigabyte outputs.

**Tech Stack:** Python 3.12, PySide6/Qt widgets and worker threads, VMD Tcl, GROMACS command wrappers, pytest, PowerShell, standard-library JSON/ZIP/SHA256 tooling.

## Global Constraints

- Target version is exactly `0.5.97`.
- The GUI exposes one checkbox labelled `打开 VMD 时显示溶剂和离子`; it defaults to unchecked.
- The checkbox changes initial VMD representation visibility only; it never removes atoms or reduces file/memory size.
- Multi-frame sessions execute guarded `animate forward` after `waitfor all`, representation creation, loop setup, frame zero and view reset.
- Single-frame sessions remain static; playback speed remains controlled by VMD.
- Processed, raw and equal-weight ensemble VMD paths use the same visibility/autoplay behavior.
- VMD stride, memory planning, GROMACS commands, PBC, trajectories, MD, analyses, `.cpt`, checkpoints and scientific results remain unchanged.
- `vmd_processing_revision=1` replaces application version as the full-trajectory cache boundary; pure Tcl/display changes do not invalidate GROMACS outputs.
- Legacy 0.5.95/0.5.96 caches migrate only when processing fields match and every output fingerprint is valid.
- Add no dependency, sampled/solute-only trajectory, separate solvent/ion switches, speed control, live IPC or VMD installer.
- Build only the reviewed source ZIP and SHA256; no EXE is required.
- Preserve `dist/AutoGMX-Source-v0.5.96.zip` with SHA256 `9c4cdb41463f41f337afe72762b1ba5d9c70470e5ed0c42bc6b62e27c3869c6e` and its checksum record unchanged.
- The source tree has no usable Git metadata, so commit steps are replaced by test checkpoints and a versioned source archive.

---

### Task 1: Render initial solvent/ion visibility and guarded autoplay

**Files:**
- Create: `tests/test_vmd_visibility_autoplay_v0597.py`
- Modify: `analysis/vmd_integration.py:850-955`
- Test: `tests/test_vmd_integration_v0540.py`
- Test: `tests/test_vmd_memory_safety_v0596.py`

**Interfaces:**
- Consumes: `render_vmd_tcl(..., show_solvent_and_ions: bool = False)`.
- Produces: water/ion representations with initial visible flag 0 or 1 and guarded post-load autoplay Tcl.

- [ ] **Step 1: Write failing visibility and autoplay tests**

Create `tests/test_vmd_visibility_autoplay_v0597.py`:

```python
"""VMD solvent/ion visibility and autoplay regressions for 0.5.97."""

from __future__ import annotations

from pathlib import Path

import pytest

from analysis.vmd_integration import VmdIntegrationError, render_vmd_tcl


COMPONENTS = {
    "protein": True,
    "nucleic": False,
    "ligand_resnames": ["L01"],
    "water_resnames": ["SOL"],
    "ion_resnames": ["CL", "NA", "NH4"],
    "other_resnames": ["TRIS"],
}


def _line(script: str, token: str) -> str:
    return next(line for line in script.splitlines() if token in line)


def test_solvent_and_ions_are_kept_but_hidden_by_default() -> None:
    script = render_vmd_tcl(COMPONENTS)
    assert "{water}" in script
    assert "resname CL NA NH4" in script
    assert _line(script, "{water}").endswith(" 0")
    assert _line(script, "resname CL NA NH4").endswith(" 0")


def test_solvent_and_ions_can_start_visible_without_changing_other_reps() -> None:
    script = render_vmd_tcl(COMPONENTS, show_solvent_and_ions=True)
    assert _line(script, "{water}").endswith(" 1")
    assert _line(script, "resname CL NA NH4").endswith(" 1")
    assert _line(script, "resname TRIS").endswith(" 0")
    assert _line(script, "resname L01").endswith(" 1")


@pytest.mark.parametrize("value", [0, 1, "yes", None])
def test_visibility_option_rejects_non_boolean_values(value) -> None:
    with pytest.raises(VmdIntegrationError, match="布尔"):
        render_vmd_tcl(COMPONENTS, show_solvent_and_ions=value)


def test_multiframe_session_autoplays_only_after_loading_and_reset() -> None:
    script = render_vmd_tcl(COMPONENTS)
    guard = "if {[molinfo $autogmx_molid get numframes] > 1} { animate forward }"
    assert guard in script
    assert script.index("waitfor all") < script.index(guard)
    assert script.index("autogmx_add_rep") < script.index(guard)
    assert script.index("animate goto 0") < script.index(guard)
    assert script.index("display resetview") < script.index(guard)


def test_script_reports_visibility_and_autoplay_state() -> None:
    script = render_vmd_tcl(COMPONENTS, show_solvent_and_ions=True)
    assert "AutoGMX VMD solvent/ion visibility: on" in script
    assert "AutoGMX VMD autoplay: on when multiple frames are loaded" in script
```

- [ ] **Step 2: Run the tests and verify the new keyword is absent**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py -q
```

Expected: the visible-option tests fail with an unexpected keyword and the autoplay tests fail because `animate forward` is absent.

- [ ] **Step 3: Add strict boolean visibility to `render_vmd_tcl`**

Extend the signature:

```python
def render_vmd_tcl(
    components: Mapping[str, object],
    *,
    trajectory_type: str = "xtc",
    replica_boundaries: Mapping[str, object] | None = None,
    frame_step: int = 1,
    show_solvent_and_ions: bool = False,
) -> str:
```

Validate with `type(show_solvent_and_ions) is bool`; raise `VmdIntegrationError("VMD 溶剂/离子显示选项必须是布尔值。")` otherwise. Set `solution_visible = 1 if show_solvent_and_ions else 0` and use it only as the final argument of the existing water and ion `autogmx_add_rep` lines. Keep protein/ligand visible and other components hidden.

- [ ] **Step 4: Start animation after the complete session is ready**

Keep the current loop and first-frame setup, then emit this exact order:

```python
"animate style Loop",
"animate goto 0",
"display resetview",
'if {[molinfo $autogmx_molid get numframes] > 1} { animate forward }',
```

Add diagnostic lines:

```python
f'puts "AutoGMX VMD solvent/ion visibility: {"on" if show_solvent_and_ions else "off"}"',
'puts "AutoGMX VMD autoplay: on when multiple frames are loaded"',
```

Do not add `animate speed`, timers, callbacks or unconditional playback.

- [ ] **Step 5: Run Tcl and existing VMD rendering tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_vmd_integration_v0540.py tests\test_vmd_memory_safety_v0596.py -q
```

Expected: all selected tests pass; existing frame-step and representation tests remain valid.

### Task 2: Store viewer state and decouple cache signatures from app versions

**Files:**
- Modify: `analysis/vmd_integration.py:30-45`
- Modify: `analysis/vmd_integration.py:790-830`
- Modify: `analysis/vmd_integration.py:960-1165`
- Modify: `tests/test_vmd_visibility_autoplay_v0597.py`
- Test: `tests/test_vmd_memory_safety_v0596.py`

**Interfaces:**
- Consumes: `prepare_vmd_session(..., viewer_show_solvent_and_ions: bool = False)`.
- Produces: viewer metadata, script-only cache refresh, version-independent processing signatures and strict legacy migration.

- [ ] **Step 1: Add failing session/cache tests**

Extend the new test file with a six-atom GRO helper and `RecordingRunner` matching the established pattern in `tests/test_vmd_memory_safety_v0596.py`. Add tests asserting:

```python
first = prepare_vmd_session(
    inputs, output, gmx="gmx", runner=first_runner,
    viewer_frame_step=16,
    viewer_frame_step_source="auto",
    viewer_show_solvent_and_ions=False,
    enforce_disk_space=False,
)
assert first["viewer_show_solvent_and_ions"] is False
assert first["viewer_autoplay"] is True

second = prepare_vmd_session(
    inputs, output, gmx="gmx", runner=second_runner,
    viewer_frame_step=16,
    viewer_frame_step_source="auto",
    viewer_show_solvent_and_ions=True,
    enforce_disk_space=False,
)
assert second["reused"] is True
assert second_runner.calls == []
assert second["viewer_show_solvent_and_ions"] is True
assert "visibility: on" in Path(second["script"]).read_text(encoding="utf-8")
```

Add strict boolean rejection for `prepare_vmd_session`. Add direct `_session_signature` tests using monkeypatch:

```python
monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.97")
signature_97, payload_97 = _session_signature(inputs, gmx="gmx", mode="processed")
monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.98")
signature_98, payload_98 = _session_signature(inputs, gmx="gmx", mode="processed")
assert signature_97 == signature_98
assert payload_97["vmd_processing_revision"] == 1
assert payload_98["autogmx_version"] == "0.5.98"

monkeypatch.setattr("analysis.vmd_integration.VMD_PROCESSING_REVISION", 2)
signature_revision_2, _ = _session_signature(inputs, gmx="gmx", mode="processed")
assert signature_revision_2 != signature_98
```

Create a 0.5.96-shaped manifest by removing `vmd_processing_revision`, setting both version fields to `0.5.96`, and recomputing the old version-inclusive SHA256. Assert 0.5.97 reuses it, records `cache_migrated_from_version == "0.5.96"`, performs no runner calls, and writes revision 1. Change `pbc_pipeline` or corrupt an output in separate cases and assert a rebuild.

Update `_downgrade_manifest_to_v0595()` in `tests/test_vmd_memory_safety_v0596.py` to `pop("vmd_processing_revision", None)` before recomputing its legacy signature. This keeps the historical regression shaped like a real 0.5.95 manifest after the new revision field exists.

- [ ] **Step 2: Run the session/cache tests and verify failure**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_vmd_memory_safety_v0596.py -q
```

Expected: new session keyword, metadata, revision and migration tests fail; existing 0.5.96 tests pass.

- [ ] **Step 3: Introduce one processing revision and one hash helper**

Add:

```python
VMD_PROCESSING_REVISION = 1
VMD_LEGACY_CACHE_VERSIONS = frozenset({"0.5.95", "0.5.96"})


def _hash_vmd_processing_signature(payload: Mapping[str, object]) -> str:
    signed = dict(payload)
    signed.pop("autogmx_version", None)
    encoded = json.dumps(signed, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
```

Add `"vmd_processing_revision": VMD_PROCESSING_REVISION` to `_session_signature` and use the helper for both the initial payload and the payload after adding `replica_boundaries`. Keep `autogmx_version` in stored metadata but outside the hash.

- [ ] **Step 4: Generalize valid cache migration without weakening fingerprints**

In `_valid_cached_session`, retain exact-signature acceptance. For a mismatch, accept only when:

1. old `autogmx_version` is in `VMD_LEGACY_CACHE_VERSIONS`;
2. old signature payload has no processing revision;
3. current revision is exactly 1;
4. removing `autogmx_version` from both and `vmd_processing_revision` from current makes the remaining mappings equal;
5. the existing full output fingerprint validation succeeds.

For exact or migrated caches whose metadata version differs from current, update top-level version, signature, signature payload and `cache_migrated_from_version`. Never accept an old processing revision different from current.

- [ ] **Step 5: Propagate and store viewer visibility**

Extend `prepare_vmd_session` with:

```python
viewer_show_solvent_and_ions: bool = False,
```

Validate the exact bool type before cache lookup. Pass it to `render_vmd_tcl` in new and cached paths. Add these fields to both payload paths:

```python
"viewer_show_solvent_and_ions": viewer_show_solvent_and_ions,
"viewer_autoplay": True,
```

Do not add either field to the processing signature. On a cache hit update the Tcl and its fingerprint exactly as the frame-step path already does; no trajectory fingerprint or GROMACS command changes.

- [ ] **Step 6: Run core, migration and cache regressions**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py -q
```

Expected: all selected tests pass, including the historical 0.5.95-to-0.5.96 migration regression and new 0.5.96-to-0.5.97 migration.

### Task 3: Add the GUI checkbox and worker propagation

**Files:**
- Modify: `app/gui/main_window.py:5609-5685`
- Modify: `app/gui/main_window.py:5850-5930`
- Modify: `app/gui/main_window.py:6270-6310`
- Modify: `app/gui/main_window.py:6470-6600`
- Modify: `tests/test_vmd_visibility_autoplay_v0597.py`
- Test: `tests/test_qt_analysis_layout_v0535.py`
- Test: `tests/test_vmd_progress_thread_safety_v0595.py`

**Interfaces:**
- Consumes: `QCheckBox.isChecked()`.
- Produces: `viewer_show_solvent_and_ions: bool` passed through `VmdSessionWorker` and reported after launch.

- [ ] **Step 1: Add failing GUI contract tests**

Append source-boundary checks:

```python
assert 'self.vmd_show_solvent_ions = QCheckBox("打开 VMD 时显示溶剂和离子")' in source
assert "self.vmd_show_solvent_ions.setChecked(False)" in source
assert "self.vmd_show_solvent_ions.setEnabled(not busy)" in source
assert "viewer_show_solvent_and_ions" in worker
assert "self.vmd_show_solvent_ions.isChecked()" in startup
assert "worker.started.connect(lambda" not in startup
```

Keep the existing tests that prove startup progress occurs on the GUI thread before `thread.start()`.

- [ ] **Step 2: Run GUI/Qt tests and verify the checkbox is absent**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_qt_analysis_layout_v0535.py tests\test_vmd_progress_thread_safety_v0595.py -q
```

Expected: new checkbox/worker assertions fail; existing Qt layout and thread tests pass.

- [ ] **Step 3: Add one default-off checkbox beside the stride control**

Create:

```python
self.vmd_show_solvent_ions = QCheckBox("打开 VMD 时显示溶剂和离子")
self.vmd_show_solvent_ions.setChecked(False)
self.vmd_show_solvent_ions.setToolTip(
    "只改变初始显示，不减少轨迹文件或内存；可在 VMD 表示列表中再次切换。"
)
vmd_options.addRow("初始显示", self.vmd_show_solvent_ions)
```

Update the hint to state that multi-frame sessions automatically play and the checkbox does not remove atoms. In `_update_vmd_buttons`, enable the checkbox only when no VMD preparation is active.

- [ ] **Step 4: Extend the worker and startup call**

Add `viewer_show_solvent_and_ions: bool` to `VmdSessionWorker.__init__`, store it with `bool(...)`, and pass it to `prepare_vmd_session`. In `_start_vmd_session`, capture `show_solvent_ions = self.vmd_show_solvent_ions.isChecked()` and pass it to the worker after the existing step/source arguments.

Append one log line before thread start: `VMD · 溶剂和离子初始显示：开启/隐藏；多帧轨迹将自动播放`. Do not change memory planning because hidden representations still retain all atoms.

- [ ] **Step 5: Report visibility/autoplay after launch**

In `_on_vmd_done`, include `viewer_show_solvent_and_ions` and `viewer_autoplay` in the status/log text. Keep the existing frame step, estimated frames/memory, PID, reuse and session path.

- [ ] **Step 6: Run GUI, worker and all VMD entry-point regressions**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_qt_analysis_layout_v0535.py tests\test_analysis_worker_lifetime_v0529.py tests\test_vmd_live_box_preview_v0553.py tests\test_qt_vmd_box_preview_v0553.py -q
```

Expected: all selected tests pass. The box-preview Tcl is unchanged because it does not load a trajectory.

### Task 4: Synchronize the 0.5.97 release contract and documentation

**Files:**
- Create: `tests/test_release_v0597.py`
- Modify: `tests/test_release_v0596.py`
- Modify: `version.py:10`
- Modify: `pyproject.toml:3`
- Modify: `app/__init__.py:6`
- Modify: `workflow/__init__.py:6`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`
- Modify: `packaging/build_release_archives.py:58`
- Modify: `README.md`
- Modify: `USER_GUIDE.md`
- Modify: `INSTALLATION.md`
- Modify: `MODIFICATION_NOTES.md`
- Create: `MODIFIED_FILES_V0597.md`
- Existing: `docs/superpowers/specs/2026-08-21-vmd-visibility-autoplay-v0597-design.md`
- Existing: `docs/superpowers/plans/2026-08-21-vmd-visibility-autoplay-v0597.md`

**Interfaces:**
- Consumes: current version constants and source archive file list.
- Produces: consistent 0.5.97 metadata, historical 0.5.96 record protection and reserved 0.5.97 release records.

- [ ] **Step 1: Write failing 0.5.97 release tests**

Create `tests/test_release_v0597.py` from the current release-contract shape and require every active version/installer identifier to equal `0.5.97`, both `MODIFIED_FILES_V0597.md` and `PYTHON_TEST_REPORT_V0597.md` to appear in `SOURCE_FILES`, and both files to exist/discover before packaging.

- [ ] **Step 2: Run the new release tests and verify 0.5.96 fails**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0597.py -q
```

Expected: active-version, archive-list and record-existence tests fail.

- [ ] **Step 3: Update active identifiers and preserve the historical release test**

Set 0.5.97 in the six current version/installer locations. In `tests/test_release_v0596.py`, remove only `test_all_current_version_identifiers_are_v0596` and now-unused imports; retain both 0.5.96 source-record/discovery tests unchanged.

- [ ] **Step 4: Reserve records and update user documentation**

Add the 0.5.97 record pair after 0.5.96 in `SOURCE_FILES`. Add leading 0.5.97 sections to README, user guide, installation guide and modification notes. State consistently:

- checkbox default is hidden and changes initial display only;
- water/ions remain in the trajectory and VMD representation list;
- multi-frame sessions automatically loop from frame zero;
- user controls pause/speed in VMD;
- 0.5.96 memory-safe stride remains unchanged;
- validated 0.5.96 caches migrate without GROMACS reruns.

Create `MODIFIED_FILES_V0597.md` listing production code, tests, design/plan, release files, documentation and test report, plus scientific invariants and 0.5.96 preservation.

- [ ] **Step 5: Run release, installer and packaging tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_release_v0597.py tests\test_release_v0596.py tests\test_release_v0595.py tests\test_installer_layer_v055.py tests\test_packaging_fusion_v055.py tests\test_deploy_layer_v055.py -q
```

Expected: only the deliberate missing `PYTHON_TEST_REPORT_V0597.md` existence assertion fails; all active identifiers and historical release records pass.

### Task 5: Complete verification, report and source release

**Files:**
- Create: `PYTHON_TEST_REPORT_V0597.md`
- Create: `dist/AutoGMX-Source-v0.5.97.zip`
- Create: `dist/AutoGMX-Source-v0.5.97.zip.sha256`
- Preserve: `dist/AutoGMX-Source-v0.5.96.zip`
- Preserve: `dist/AutoGMX-Source-v0.5.96.zip.sha256`

**Interfaces:**
- Consumes: completed 0.5.97 source and release contract.
- Produces: measured test evidence and an internally/independently verified source archive.

- [ ] **Step 1: Compile shipped Python source**

Run package compilation and root-module `py_compile` with `.test-venv\Scripts\python.exe`. Expected: zero syntax errors.

- [ ] **Step 2: Run focused and complete pre-report tests**

Run the Task 3 focused command with release tests, then:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest -q
```

Expected: the missing 0.5.97 report assertion is the only failure. Preserve exact counts, subtests and elapsed time.

- [ ] **Step 3: Write the measured report**

Create `PYTHON_TEST_REPORT_V0597.md` dated 2026-08-21. Record Python/PySide6/pytest/platform versions, the user log evidence (`loaded: 173 frames` without autoplay), TDD failures, visibility/autoplay/cache revision behavior, focused/full results and scientific invariants. State explicitly whether a real installed-VMD smoke test ran; do not claim one from unit tests.

- [ ] **Step 4: Re-run focused and complete report-present tests**

Run the focused set and full pytest again. Expected: zero failures. Update the report once with final exact counts and elapsed times.

- [ ] **Step 5: Verify the immutable 0.5.96 baseline**

Use `Get-FileHash` and the checksum record to require:

```text
9c4cdb41463f41f337afe72762b1ba5d9c70470e5ed0c42bc6b62e27c3869c6e  AutoGMX-Source-v0.5.96.zip
```

- [ ] **Step 6: Build and independently verify the source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

Compare the produced 0.5.97 ZIP hash with its `.sha256`, extract into a new `.release-verify-v0597` directory, and run from the extracted tree:

```powershell
& $python -m pytest tests\test_vmd_visibility_autoplay_v0597.py tests\test_vmd_memory_safety_v0596.py tests\test_vmd_integration_v0540.py tests\test_vmd_progress_thread_safety_v0595.py tests\test_release_v0597.py -q
```

Expected: all extracted focused tests pass without importing development-tree modules.

- [ ] **Step 7: Reconfirm preservation and hand off**

Repeat the 0.5.96 hash/record check. Report the absolute 0.5.97 ZIP path, size, SHA256, focused/full/extracted counts and absence/result of real VMD smoke testing. Instruct the user to extract into a new directory, keep automatic frame stride, choose the solvent/ion checkbox as desired, use the processed VMD button and verify immediate playback.
