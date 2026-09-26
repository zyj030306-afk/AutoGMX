# Analysis Input Before Residue Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the independent analysis workflow load and select input datasets before enabling per-dataset amino-acid selection.

**Architecture:** Reorder the existing Qt sections without changing analysis algorithms, then use the existing `ResidueFocusPanel` catalog-driven enablement as the single source of truth. Dataset switching continues to save and restore `AnalysisDatasetDraft`; only status text and clearing paths are tightened so a missing, invalid, or unselected TPR can never expose stale residue controls.

**Tech Stack:** Python 3.12, PySide6, pytest/pytest-qt, existing AutoGMX dataset discovery and residue catalog workers, PowerShell release verification.

## Global Constraints

- The numbered order is exactly: `1. 选择输入文件`, `2. 选择氨基酸`, `3. 选择分析项目`, `4. 时间范围与输出`.
- Residues and complete dataset combinations remain unselected by default.
- Residue selection remains independent from the VMD group and independently persisted per dataset.
- Original TPR, XTC, PDB/GRO, EDR, and NDX files are read-only inputs and must not be modified, moved, renamed, or deleted.
- Multimer aggregation, the four-stage PBC pipeline, primary-ligand semantics, numerical analysis, and “大论文图” styling are unchanged.
- Remote acceptance output must use a new dedicated directory and must not overwrite existing AutoGMX version directories.
- The source directory has no `.git`; do not initialize a repository. Replace commit steps with explicit tested checkpoints in `PYTHON_TEST_REPORT_V0602.md`.

## File Structure

- Modify `app/gui/main_window.py`: reorder the two Qt sections and provide precise catalog-state messages during initial, scanned, invalid-dataset, failed-TPR, and cleared states.
- Reuse `app/gui/residue_focus.py`: its existing `_update_control_state()` already disables search, table, manual input, reference controls, and interactions while `catalog is None`; no new parallel state is introduced.
- Modify `tests/test_selected_residue_analysis_gui_v0601.py`: specify section order, disabled-state transitions, invalid-dataset clearing, successful catalog enablement, and per-dataset restoration.
- Modify `PYTHON_TEST_REPORT_V0602.md`: record focused/full regression, release digest, and UU acceptance results.
- Modify `MODIFIED_FILES_V0602.md`: document this interaction correction.
- Produce `dist/final_v0602/AutoGMX-Source-v0.6.02.zip` and its `.sha256` sidecar only after all tests pass.

---

### Task 1: Lock the Input-First Section Order with a Failing GUI Test

**Files:**
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py:95-115`
- Modify: `app/gui/main_window.py:6750-6795`

**Interfaces:**
- Consumes: `AnalysisPage` construction and `ProjectPage._section(text: str) -> QLabel`.
- Produces: a stable visible heading order; no new public API.

- [ ] **Step 1: Replace the old order assertion with the approved order**

```python
def test_input_section_precedes_residue_selection(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    headings = [
        label.text()
        for label in page.findChildren(QLabel)
        if re.match(r"^\d+\. ", label.text())
    ]
    assert headings[:4] == [
        "1. 选择输入文件",
        "2. 选择氨基酸",
        "3. 选择分析项目",
        "4. 时间范围与输出",
    ]
    assert page.isAncestorOf(page.residue_focus_panel)
    assert not page.vmd_group.isAncestorOf(page.residue_focus_panel)
    page.deleteLater()
```

- [ ] **Step 2: Run the focused test and verify the old UI fails**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_selected_residue_analysis_gui_v0601.py::test_input_section_precedes_residue_selection -q -p no:cacheprovider
```

Expected: FAIL because the current first two headings are reversed.

- [ ] **Step 3: Move the existing file-selection block before the residue block**

In `AnalysisPage.__init__`, preserve each existing widget and signal connection but construct them in this order:

```python
outer.addWidget(ProjectPage._section("1. 选择输入文件"))
# existing file_row, dataset_panel, detected, primary ligand, VMD widgets

outer.addWidget(ProjectPage._section("2. 选择氨基酸"))
self.residue_focus_panel = ResidueFocusPanel()
outer.addWidget(self.residue_focus_panel)
self.residue_focus_panel.catalog_status.setText(
    "请先添加输入文件或项目文件夹。"
)
# existing residue_analysis_status
```

Do not duplicate or recreate the VMD group, analysis checkboxes, or dataset signal connections.

- [ ] **Step 4: Run the order and ownership tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_selected_residue_analysis_gui_v0601.py -q -p no:cacheprovider -k 'input_section_precedes_residue_selection or residue_selector_is_not_a_child_of_vmd_group'
```

Expected: PASS; the residue panel remains outside the VMD group.

- [ ] **Step 5: Record the Task 1 checkpoint**

Append the exact focused-test count and result under a new “Input-before-residue correction” subsection in `PYTHON_TEST_REPORT_V0602.md`. Do not initialize Git.

---

### Task 2: Specify and Implement Catalog-Driven Disabled States

**Files:**
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py:640-810`
- Modify: `app/gui/main_window.py:7333-7545`
- Verify unchanged behavior: `app/gui/residue_focus.py:188-260,505-536`

**Interfaces:**
- Consumes: `ResidueFocusPanel.clear_catalog()`, `ResidueFocusPanel.set_catalog(catalog)`, `AnalysisPage._set_current_dataset(dataset_id)`, and `AnalysisPage._install_dataset_discovery(discovery)`.
- Produces: precise disabled-state status messages while retaining the existing `catalog is None` enablement contract.

- [ ] **Step 1: Add a helper assertion and initial-state test**

```python
def assert_residue_controls_enabled(page, expected: bool) -> None:
    panel = page.residue_focus_panel
    for widget in (
        panel.search_input,
        panel.residue_table,
        panel.manual_input,
        panel.reference_mode,
    ):
        assert widget.isEnabled() is expected


def test_residue_controls_wait_for_input_and_current_dataset(monkeypatch) -> None:
    page = make_analysis_page(monkeypatch)
    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "请先添加输入文件或项目文件夹" in (
        page.residue_focus_panel.catalog_status.text()
    )
    page.deleteLater()
```

- [ ] **Step 2: Add scanned-without-selection and successful-catalog tests**

```python
def test_scanned_datasets_require_click_before_residue_selection(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    discovery = _two_dataset_discovery(tmp_path)
    _install_discovery_without_workers(page, monkeypatch, discovery)
    assert page._current_dataset_id is None
    assert_residue_controls_enabled(page, False)
    assert "请先在组合列表中选择一套完整组合" in (
        page.residue_focus_panel.catalog_status.text()
    )
    _cache_catalog(page, "one", make_catalog())
    page._set_current_dataset("one")
    assert page.residue_focus_panel.catalog is not None
    assert page.residue_focus_panel.checked_keys() == ()
    assert_residue_controls_enabled(page, True)
    page.deleteLater()
```

- [ ] **Step 3: Add invalid-current-dataset and clear-input regressions**

Add `from dataclasses import replace` beside the existing imports, then construct one selectable and one non-selectable dataset using the existing helpers:

```python
def test_invalid_current_dataset_clears_previous_residue_catalog(
    tmp_path: Path, monkeypatch,
) -> None:
    page = make_analysis_page(monkeypatch)
    valid = _analysis_dataset(tmp_path, "one", "replica_1")
    invalid = replace(
        _analysis_dataset(tmp_path, "broken", "replica_broken"),
        status=DatasetStatus.INCOMPLETE,
        reasons=("缺少轨迹",),
    )
    discovery = AnalysisDatasetDiscovery(
        datasets=(valid, invalid),
        selected_roots=(str(tmp_path.resolve()),),
        scan_summary={"scanned_directories": 3, "max_depth": 4},
    )
    _install_discovery_without_workers(page, monkeypatch, discovery)
    _cache_catalog(page, "one", make_catalog())
    page._set_current_dataset("one")
    assert page.residue_focus_panel.catalog is not None

    page._set_current_dataset("broken")

    assert page.residue_focus_panel.catalog is None
    assert_residue_controls_enabled(page, False)
    assert "当前组合不可分析" in (
        page.residue_focus_panel.catalog_status.text()
    )
    assert "缺少轨迹" in page.residue_focus_panel.catalog_status.text()
    page.deleteLater()
```

Extend the existing `test_clear_files_clears_datasets_current_row_and_all_drafts` assertions after `page._clear_files()`:

```python
assert page._dataset_drafts == {}
assert page.residue_focus_panel.catalog is None
assert_residue_controls_enabled(page, False)
assert "请先添加输入文件或项目文件夹" in (
    page.residue_focus_panel.catalog_status.text()
)
```

- [ ] **Step 4: Run the new tests and verify status wording fails where expected**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_selected_residue_analysis_gui_v0601.py -q -p no:cacheprovider -k 'residue_controls_wait or scanned_datasets_require or invalid_current_dataset or clear_files'
```

Expected before implementation: at least the initial/scanned message assertions fail because the old generic message is reused.

- [ ] **Step 5: Centralize the three non-ready messages in existing state transitions**

Use these exact messages, without adding a second readiness flag:

```python
NO_INPUT_RESIDUE_STATUS = "请先添加输入文件或项目文件夹。"
NO_DATASET_RESIDUE_STATUS = "请先在组合列表中选择一套完整组合。"
```

Apply `NO_INPUT_RESIDUE_STATUS` in initial construction and `_clear_dataset_state()`. Apply `NO_DATASET_RESIDUE_STATUS` in `_install_dataset_discovery()` when discovery has rows but no current row. Keep the existing detailed `当前组合不可分析：{detail}。请选择一套完整组合。` for non-selectable rows. `_clear_active_residue_catalog(status)` remains responsible for setting `catalog = None` and calling `ResidueFocusPanel.clear_catalog()`.

- [ ] **Step 6: Preserve asynchronous TPR success/failure behavior**

Do not change worker generation/fingerprint guards. Confirm `_on_residue_catalog_ready(...)` still calls `set_catalog(catalog)`, and `_on_residue_catalog_failed(...)` clears the active catalog and reports the worker error only for the matching dataset generation.

- [ ] **Step 7: Run the state-transition and dataset-restoration subset**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_dataset_panel_v0601.py tests/test_analysis_input_datasets_v0601.py -q -p no:cacheprovider
```

Expected: PASS, including independent empty defaults and restoration for two datasets.

- [ ] **Step 8: Record the Task 2 checkpoint**

Add the exact subset result to `PYTHON_TEST_REPORT_V0602.md`; do not initialize Git.

---

### Task 3: Protect Run Validation and Existing Scientific Behavior

**Files:**
- Modify only if a failing regression proves necessary: `app/gui/main_window.py:7845-7925,9810-9920,10280-10340`
- Test: `tests/test_selected_residue_metric_selection_v0601.py`
- Test: `tests/test_selected_residue_analysis_gui_v0601.py`
- Test: existing multimer, VMD, plotting, and report suites under `tests/`

**Interfaces:**
- Consumes: `AnalysisPage._selected_residue_workflow_request(...)` and immutable per-dataset `AnalysisDatasetDraft` snapshots.
- Produces: unchanged opt-in validation: empty residues block only selected-residue metrics, never standard RMSD/RMSF.

- [ ] **Step 1: Retain the two existing opt-in validation tests without adding test-only interfaces**

Keep `test_selected_residue_flags_are_not_standard_analysis_flags` unchanged; it proves GUI-only selected-residue flags do not enter `ALL_ANALYSES` or any preset. Keep `test_residue_metric_without_residue_is_blocked` unchanged; its call matches the production signature exactly:

```python
with pytest.raises(ValueError, match="请选择 1–50 个蛋白残基"):
    page._selected_residue_workflow_request(
        page._selected_flags(), tmp_path / "analysis_standalone"
    )
```

Do not add an `inputs` keyword: `_selected_residue_workflow_request(checked_flags, output_dir, *, extra_metrics=())` does not accept it. Do not introduce production-only test hooks.

- [ ] **Step 2: Run the metric-selection tests**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests/test_selected_residue_metric_selection_v0601.py tests/test_selected_residue_analysis_gui_v0601.py -q -p no:cacheprovider -k 'residue_metric_without_residue_is_blocked or selected_residue_flags_are_not_standard_analysis_flags or default_off or switching_datasets'
```

Expected: PASS without production changes. If a failure reveals an actual gap, make the smallest change inside `_selected_residue_workflow_request`; do not change standard flag defaults.

- [ ] **Step 3: Run scientific regression subsets**

Run the existing test files selected by these names:

```powershell
$files = @(rg --files tests -g 'test_*.py' | rg 'multimer|pbc|primary_ligand|vmd|publication|thesis|rmsd|rmsf|report')
& '.\.test-venv\Scripts\python.exe' -m pytest $files -q -p no:cacheprovider
```

Expected: PASS except the already documented Windows symlink-permission skips. No ligand component, aggregate membership, PBC command, plot-unit, or report expectation changes.

- [ ] **Step 4: Record the Task 3 checkpoint**

Add exact pass/skip counts and confirm that the scientific path was unchanged in `PYTHON_TEST_REPORT_V0602.md`.

---

### Task 4: Full Regression, Release Archive, and UU Remote Acceptance

**Files:**
- Modify: `PYTHON_TEST_REPORT_V0602.md`
- Modify: `MODIFIED_FILES_V0602.md`
- Generate: `dist/final_v0602/AutoGMX-Source-v0.6.02.zip`
- Generate: `dist/final_v0602/AutoGMX-Source-v0.6.02.zip.sha256`

**Interfaces:**
- Consumes: all completed source/test changes and `packaging/build_release_archives.py --source-only`.
- Produces: verified release ZIP plus real-machine acceptance evidence.

- [ ] **Step 1: Compile Python sources**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q analysis app workflow tests
```

Expected: exit code 0.

- [ ] **Step 2: Run the complete isolated suite**

Run:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest -q -p no:cacheprovider --basetemp '.\.tmp\input-before-residue-full'
```

Expected: all tests pass; only the four documented WinError 1314 symlink tests may skip. Record the actual pass, skip, subtest, and elapsed-time counts.

- [ ] **Step 3: Update documentation evidence**

Add to `MODIFIED_FILES_V0602.md`:

```markdown
- `app/gui/main_window.py` — input-first analysis workflow and catalog-state guidance.
- `tests/test_selected_residue_analysis_gui_v0601.py` — section-order and residue-control readiness regression coverage.
```

Update `PYTHON_TEST_REPORT_V0602.md` with focused and full-suite results. Do not alter the previously recorded real-trajectory scientific values unless a new read-only run produces independently verified values.

- [ ] **Step 4: Build and verify the reviewed source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' 'packaging\build_release_archives.py' --source-only
Get-FileHash -Algorithm SHA256 -LiteralPath '.\dist\final_v0602\AutoGMX-Source-v0.6.02.zip'
Get-Content -LiteralPath '.\dist\final_v0602\AutoGMX-Source-v0.6.02.zip.sha256'
```

Expected: builder verification succeeds and the computed SHA256 matches the sidecar. Confirm the archive contains one `AutoGMX-Source-v0.6.02/` root and excludes `.tmp*`, `md_project`, and user trajectory files.

- [ ] **Step 5: Transfer under a unique filename and extract independently**

Copy the final ZIP for transfer as `AutoGMX-Source-v0.6.02-inputfirst.zip`. In UU, place and extract it under a new directory such as `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.02-inputfirst\`; do not overwrite existing versions.

- [ ] **Step 6: Run UU acceptance in the corrected order**

After the required action-time confirmation for running newly transferred software:

1. Open the analysis module and verify the first two headings are input then amino acids.
2. Before input, confirm the residue controls are disabled and the input-first hint is visible.
3. Add `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md` and confirm combinations are detected without auto-checking.
4. Click the complete `md.tpr + md.xtc + md.edr + md.gro` combination and confirm the residue catalog becomes editable with no checked residues.
5. Confirm protein chains C and D trigger the default multimer checkbox and L01/L02 appear in primary-ligand selection.
6. Select a small explicit residue set, opt into selected-residue RMSD/RMSF, standard RMSD/RMSF, and “大论文图”.
7. Choose a new output directory under a dedicated acceptance root and run the analysis.
8. Verify reports, PNG/SVG/PDF plots, Å/nm outputs, processed VMD/animation files, and absence of duplicated legacy `Ligand_Component_N` outputs.

- [ ] **Step 7: Interpret the dimer result without overstating it**

Compare PBC-corrected chain-centre distance and inter-chain contacts with raw display behavior. The existing verified trajectory result—minimum-image COM distance 2.692–3.182 nm and 179–228 inter-chain Cα contacts while raw distance reaches 12.900 nm—supports a PBC display artefact, not proof of permanent binding. Report any new result using the same scientific boundary.

- [ ] **Step 8: Verify source fingerprints and clean only run-owned temporary data**

Recompute size, mtime, and SHA256 for the original TPR/XTC/PDB inputs and confirm they match the pre-run records. Remove only project-owned `.tmp/input-before-residue-*` and dedicated acceptance output when the user has explicitly confirmed cleanup; never delete remote or desktop original inputs.

- [ ] **Step 9: Record the final checkpoint**

Write the final archive byte size, SHA256, remote extraction directory, acceptance observations, output directory, and source-fingerprint comparison into `PYTHON_TEST_REPORT_V0602.md`. No Git commit is possible or required in this non-repository source tree.
