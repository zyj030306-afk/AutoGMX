# Analysis Row Click Auto-Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a user click on any non-checkbox cell of a complete analysis dataset row visibly check and load that dataset, retain explicit checkbox cancellation, then validate the release against the existing dimer MD trajectory.

**Architecture:** Keep `AnalysisDatasetPanel`'s current-row and checked-batch states separate, but bridge them only from the tree's user-generated `itemClicked` signal. Reuse the existing `itemChanged` path for checked-ID notifications and the existing current-item path for TPR/residue loading. Package the change as AutoGMX 0.6.03, then run the unchanged RMSD/RMSF/Rg and big-thesis workflows on a read-only existing dataset into a new output root.

**Tech Stack:** Python 3.12, PySide6 `QTreeWidget`, pytest/QtTest, AutoGMX source archive builder, GROMACS, MDAnalysis, Matplotlib/Plotly reporting, Windows UU Remote.

## Global Constraints

- A complete dataset is still unchecked immediately after discovery; only a real user row click may auto-check it.
- Clicking column `CHECK_COLUMN` must retain Qt's native check/uncheck behavior and must never be re-checked by the new handler.
- Incomplete or ambiguous datasets remain non-checkable and cannot load a residue catalog.
- Programmatic `set_current_dataset_id()` calls must never auto-check a row.
- Do not change analysis algorithms, multimer aggregate membership, PBC processing, selected-residue defaults, big-thesis sampling, or output units.
- Treat `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md` and every original TPR/XTC/GRO/PDB/EDR/NDX beneath it as read-only.
- Remote validation writes only to a previously absent independent root, `F:\gromacsWin\autogmx\1\v0603_validation_20260831` or a collision-free suffixed variant.
- The source snapshot has no `.git` directory. Do not initialize or fabricate a repository; replace commit steps with recorded file hashes, diffs, and test evidence.

---

### Task 1: Dataset-row user interaction

**Files:**
- Modify: `tests/test_analysis_dataset_panel_v0601.py`
- Modify: `app/gui/analysis_dataset_panel.py:75-78,342-358`

**Interfaces:**
- Consumes: `AnalysisDatasetPanel.tree: QTreeWidget`, `_datasets_by_id: dict[str, AnalysisDataset]`, `checked_dataset_ids() -> tuple[str, ...]`.
- Produces: `AnalysisDatasetPanel._on_item_clicked(item: QTreeWidgetItem, column: int) -> None`; it mutates only a selectable row's checkbox when `column != CHECK_COLUMN`.

- [ ] **Step 1: Add a Qt mouse-click helper and failing row-click tests**

Add `QTest` to the existing test import and use a real viewport click so the tests distinguish user action from `set_current_dataset_id()`:

```python
from PySide6.QtTest import QSignalSpy, QTest


def _click_cell(
    panel: AnalysisDatasetPanel,
    dataset_id: str,
    column: int,
    app,
) -> None:
    panel.resize(1200, 480)
    panel.show()
    app.processEvents()
    item = panel.item_for_dataset(dataset_id)
    row = panel.tree.indexOfTopLevelItem(item)
    index = panel.tree.model().index(row, column)
    point = panel.tree.visualRect(index).center()
    QTest.mouseClick(
        panel.tree.viewport(),
        Qt.MouseButton.LeftButton,
        pos=point,
    )
    app.processEvents()
```

Add these contracts:

```python
@pytest.mark.parametrize(
    "column",
    (
        AnalysisDatasetPanel.NAME_COLUMN,
        AnalysisDatasetPanel.TPR_COLUMN,
        AnalysisDatasetPanel.TRAJECTORY_COLUMN,
    ),
)
def test_user_click_on_ready_row_checks_and_selects_dataset(
    panel, discovery, keep_qapplication_alive, column
) -> None:
    panel.set_discovery(discovery)
    checked = QSignalSpy(panel.checkedDatasetIdsChanged)

    _click_cell(panel, "ready-1", column, keep_qapplication_alive)

    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ("ready-1",)
    assert checked.count() == 1
    assert checked.at(0) == [("ready-1",)]


def test_repeated_normal_cell_click_keeps_single_check_signal(
    panel, discovery, keep_qapplication_alive
) -> None:
    panel.set_discovery(discovery)
    checked = QSignalSpy(panel.checkedDatasetIdsChanged)

    _click_cell(panel, "ready-1", panel.NAME_COLUMN, keep_qapplication_alive)
    _click_cell(panel, "ready-1", panel.TPR_COLUMN, keep_qapplication_alive)

    assert panel.checked_dataset_ids() == ("ready-1",)
    assert checked.count() == 1


def test_checkbox_click_can_cancel_without_changing_current_dataset(
    panel, discovery, keep_qapplication_alive
) -> None:
    panel.set_discovery(discovery)
    _click_cell(panel, "ready-1", panel.NAME_COLUMN, keep_qapplication_alive)

    _click_cell(panel, "ready-1", panel.CHECK_COLUMN, keep_qapplication_alive)

    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ()

    _click_cell(panel, "ready-1", panel.NAME_COLUMN, keep_qapplication_alive)
    assert panel.checked_dataset_ids() == ("ready-1",)


def test_user_click_on_blocked_row_does_not_check_it(
    panel, discovery, keep_qapplication_alive
) -> None:
    panel.set_discovery(discovery)

    _click_cell(panel, "blocked", panel.NAME_COLUMN, keep_qapplication_alive)

    assert panel.current_dataset_id() == "blocked"
    assert panel.checked_dataset_ids() == ()
```

Keep `test_current_row_does_not_imply_batch_check` unchanged because it is the programmatic-selection regression.

- [ ] **Step 2: Run the new tests and verify the intended red state**

Run:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_analysis_dataset_panel_v0601.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-row-click-red'
```

Expected: the new non-checkbox row-click tests fail because no `itemClicked` handler currently checks the row; all pre-existing tests remain green.

- [ ] **Step 3: Implement the minimal user-click bridge**

In `AnalysisDatasetPanel.__init__`, connect the signal next to the existing tree connections:

```python
self.tree.itemClicked.connect(self._on_item_clicked)
```

Add the handler before `_on_item_changed`:

```python
def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
    if column == self.CHECK_COLUMN:
        return
    dataset_id = item.data(self.CHECK_COLUMN, Qt.ItemDataRole.UserRole)
    dataset = self._datasets_by_id.get(dataset_id)
    if dataset is None or not dataset.selectable:
        return
    if item.checkState(self.CHECK_COLUMN) is Qt.CheckState.Checked:
        return
    item.setCheckState(self.CHECK_COLUMN, Qt.CheckState.Checked)
```

Do not emit `currentDatasetChanged` or `checkedDatasetIdsChanged` here; the existing Qt selection and `_on_item_changed` paths own those signals.

- [ ] **Step 4: Run the focused panel and page-integration tests**

Run:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_analysis_dataset_panel_v0601.py' `
  'tests\test_selected_residue_analysis_gui_v0601.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-row-click-green'
```

Expected: all tests pass; programmatic selection remains unchecked, real row click checks once, checkbox click cancels, and per-dataset residue drafts still restore independently.

- [ ] **Step 5: Record a reviewable source checkpoint**

Run:

```powershell
Get-FileHash -Algorithm SHA256 `
  'app\gui\analysis_dataset_panel.py', `
  'tests\test_analysis_dataset_panel_v0601.py'
```

Append the two hashes and focused test result to `PYTHON_TEST_REPORT_V0603.md` in Task 3. No Git commit is attempted because the supplied source tree is not a Git worktree.

---

### Task 2: AutoGMX 0.6.03 release identity and user documentation

**Files:**
- Create: `tests/test_release_v0603.py`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`
- Modify: `USER_GUIDE.md`
- Modify: `MODIFICATION_NOTES.md`

**Interfaces:**
- Consumes: the existing single release identity read by `version`, `app`, `workflow`, installers, and archive builder.
- Produces: consistent version string `0.6.03` and source-archive evidence declarations for the new design, plan, modified-files record, validation report, and release test.

- [ ] **Step 1: Write the failing 0.6.03 release contract**

Create `tests/test_release_v0603.py` with the same version-field extraction used by `tests/test_release_v0602.py`, but assert `0.6.03`. Its required evidence set must be:

```python
required = {
    "app/gui/analysis_dataset_panel.py",
    "tests/test_analysis_dataset_panel_v0601.py",
    "tests/test_release_v0603.py",
    "docs/superpowers/specs/2026-08-31-analysis-row-click-check-design.md",
    "docs/superpowers/plans/2026-08-31-analysis-row-click-check.md",
    "MODIFIED_FILES_V0603.md",
    "PYTHON_TEST_REPORT_V0603.md",
}
```

Also assert that `packaging/build_release_archives.py` explicitly contains both `"MODIFIED_FILES_V0603.md"` and `"PYTHON_TEST_REPORT_V0603.md"`.

- [ ] **Step 2: Run the release contract and confirm it fails on 0.6.02**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_release_v0603.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-release-red'
```

Expected: failure reports `0.6.02 != 0.6.03` and missing 0.6.03 evidence declarations.

- [ ] **Step 3: Synchronize the release identity**

Replace only the active release identity values with `0.6.03` in:

```text
version.py
pyproject.toml
app/__init__.py
workflow/__init__.py
packaging/installer.iss
packaging/installer.nsi
```

In `packaging/build_release_archives.py`, add:

```python
# 0.6.03 analysis dataset row-click selection and validation evidence.
"MODIFIED_FILES_V0603.md", "PYTHON_TEST_REPORT_V0603.md",
```

Do not rewrite historical 0.6.02 tests or evidence; they remain historical records and may be excluded from an active-version-only assertion where appropriate.

- [ ] **Step 4: Document the visible behavior**

Add this user-facing rule to the analysis-input section of `USER_GUIDE.md` and the 0.6.03 entry of `MODIFICATION_NOTES.md`:

```text
点击完整组合行中的文件或组合名称会同时选中该组合、显示左侧勾号并加载其氨基酸列表；再次点击左侧勾选框可把它移出运行队列，当前组合和已加载的残基草稿仍保留。
```

Document that incomplete/ambiguous rows cannot be checked and that scan results still begin with no checks.

- [ ] **Step 5: Run release and behavior tests**

Run:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_release_v0603.py' `
  'tests\test_analysis_dataset_panel_v0601.py' `
  'tests\test_selected_residue_analysis_gui_v0601.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-release-green'
```

Expected: all selected tests pass and every active version field is `0.6.03`.

---

### Task 3: Regression, evidence, and source archive

**Files:**
- Create: `MODIFIED_FILES_V0603.md`
- Create: `PYTHON_TEST_REPORT_V0603.md`
- Modify: `packaging/build_release_archives.py` only if archive verification exposes an omitted top-level evidence file
- Output: `dist/final_v0603/AutoGMX-Source-v0.6.03-rowclick.zip`
- Output: `dist/final_v0603/AutoGMX-Source-v0.6.03-rowclick.zip.sha256`

**Interfaces:**
- Consumes: the completed source tree and existing source-only archive builder.
- Produces: reproducible test evidence plus a self-verifying 0.6.03 archive with one `AutoGMX-Source-v0.6.03/` top-level directory.

- [ ] **Step 1: Run Python compilation and the scientific regression subset**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' -m compileall -q `
  'analysis' 'app' 'workflow' 'tests'
$env:QT_QPA_PLATFORM = 'offscreen'
$files = @(rg --files tests -g 'test_*.py' | rg 'analysis_dataset|selected_residue|multimer|pbc|primary_ligand|vmd|publication|thesis|rmsd|rmsf|report')
& '.\.test-venv\Scripts\python.exe' -m pytest $files `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-scientific'
```

Expected: compilation exits `0`; the entire selected scientific/GUI suite passes except only previously documented environment-dependent skips.

- [ ] **Step 2: Run the complete test suite in a fresh project-owned temp root**

Run:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-full-20260831-01'
```

Expected: no failures; record passed, skipped, subtest, and elapsed totals verbatim. A transient environment failure is diagnostic only; fix a real deterministic regression or rerun once in a new unique `--basetemp` after documenting the first result.

- [ ] **Step 3: Write complete modification and validation evidence**

`MODIFIED_FILES_V0603.md` must list the interaction code, tests, release identity, documentation, specification, plan, and validation report. `PYTHON_TEST_REPORT_V0603.md` must record:

```text
- red and green focused commands/results
- source SHA256 checkpoint hashes
- compileall result
- scientific subset file count and test totals
- complete regression totals
- archive filename, byte size, SHA256, top-level root, and manifest audit
- remote dataset input paths and read-only boundary
- remote GUI click/check/cancel/re-check observations
- analysis output paths and existence/size checks
- numerical unit/time/frame checks and scientific interpretation limits
```

Do not claim the remote analysis passed until Task 4 has completed; leave the report's remote section explicitly marked `pending remote validation`, not with invented values.

- [ ] **Step 4: Build and independently inspect the source archive**

Run:

```powershell
& '.\.test-venv\Scripts\python.exe' `
  'packaging\build_release_archives.py' --source-only
$source = '.\dist\AutoGMX-Source-v0.6.03.zip'
$final = '.\dist\final_v0603'
New-Item -ItemType Directory -Path $final -Force | Out-Null
Copy-Item -LiteralPath $source `
  -Destination (Join-Path $final 'AutoGMX-Source-v0.6.03-rowclick.zip') -Force
Copy-Item -LiteralPath ($source + '.sha256') `
  -Destination (Join-Path $final 'AutoGMX-Source-v0.6.03-rowclick.zip.sha256') -Force
Get-FileHash -Algorithm SHA256 `
  (Join-Path $final 'AutoGMX-Source-v0.6.03-rowclick.zip')
```

Then use Python `zipfile` in a read-only verification command to assert one top-level root, no duplicate entries, no `.pyc`, `.pytest_cache`, `.test-venv`, `.tmp*`, old release-extract directories, or original MD trajectories, and matching manifest sizes/SHA256 values.

- [ ] **Step 5: Update the report with immutable local release evidence**

Replace `pending local packaging` in `PYTHON_TEST_REPORT_V0603.md` with the exact archive byte size, SHA256, manifest file count, and verification result. Re-run `tests/test_release_v0603.py` after this documentation-only change.

---

### Task 4: UU Remote interaction and existing-dimer MD acceptance

**Files:**
- Transfer: `dist/final_v0603/AutoGMX-Source-v0.6.03-rowclick.zip`
- Remote read-only inputs: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md\replica_001\md.tpr`, `md.xtc`, and optional matching `md.gro`, `md.edr`, `md.ndx`
- Remote output: `F:\gromacsWin\autogmx\1\v0603_validation_20260831\`
- Modify after evidence collection: `PYTHON_TEST_REPORT_V0603.md`

**Interfaces:**
- Consumes: the reviewed 0.6.03 archive and the existing AutoGMX GUI analysis workflow.
- Produces: a visible interaction acceptance record, generated RMSD/RMSF/Rg data and plots, and an evidence-bounded interpretation of the dimer trajectory.

- [ ] **Step 1: Deploy without overwriting an installed version**

Through UU Remote file transfer and File Explorer, copy the archive to a new remote location and extract it as:

```text
F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.03-rowclick\AutoGMX-Source-v0.6.03
```

Do not delete, rename, move, or overwrite v0.5.68, v0.6.02, the original `09_md` tree, or any old validation output. Launch the pre-existing extracted 0.6.03 entry only after confirming the archive name and folder identity.

- [ ] **Step 2: Verify row-click/check/cancel/re-check behavior**

In the 0.6.03 analysis module:

1. Select `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md`.
2. Confirm the scan begins with all complete combinations unchecked.
3. Click the `replica_001 / md` name or TPR cell, not its checkbox; confirm the row becomes current, its left checkbox displays a tick, and the residue panel loads 578 protein residues.
4. Click the left checkbox; confirm the tick clears while `replica_001 / md` remains current and the residue catalog remains visible.
5. Click a normal cell again; confirm the tick returns.
6. Click `replica_001 / dimer_check`, which lacks TPR; confirm it cannot receive a tick and does not replace the valid residue catalog with false data.

Capture screenshots or exact observations for every state transition in `PYTHON_TEST_REPORT_V0603.md`.

- [ ] **Step 3: Configure the unchanged analysis path**

Use only the complete `replica_001 / md` combination. Keep all selected-residue analyses off and select:

```text
普通 RMSD = on
普通 RMSF = on
Rg = on
大论文图 = on
大论文图/普通 RMSD = on
大论文图/普通 RMSF = on
输出单位 = Å
多聚体分析与显示 = on (全部蛋白链 + 主配体 L01 聚合)
溶剂和离子初始显示 = off; atoms remain in the source trajectory
```

Set the new output root to `F:\gromacsWin\autogmx\1\v0603_validation_20260831`. If that path already exists, use `v0603_validation_20260831_02` and record the exact path; never reuse a non-empty output root.

- [ ] **Step 4: Run and monitor to terminal completion**

Start analysis once, monitor the GUI progress/log without using or automating a terminal, and wait until the batch reports completion or a concrete error. On success, use “打开当前组合报告” and “打开批量汇总报告”; on failure, preserve the log and diagnose before retrying. Do not start a second run while the first is active.

- [ ] **Step 5: Verify generated artifacts and provenance**

Using the report and output folder, verify non-empty CSV and PNG/SVG/PDF outputs for ordinary RMSD, RMSF, Rg, and the selected big-thesis RMSD/RMSF plots. Confirm report/manifest provenance exactly names `replica_001/md.tpr` and `replica_001/md.xtc`, records the actual time range/frame count, records Å display output, and does not include `dimer_check.xtc` as an analyzed trajectory.

Where both units are exported, check representative rows satisfy:

```text
value_angstrom = 10 × value_nm
```

Check that all values are finite, RMSD/Rg time is strictly increasing, RMSF residue/index order is coherent, output tables have more than a trivial number of source points, and big-thesis curves retain the same raw source-point count rather than silently smoothing or inventing samples.

- [ ] **Step 6: Interpret correctness and the dimer result**

Report separately:

```text
Computational correctness:
- input provenance, successful commands, non-empty outputs, finite values,
  time/frame consistency, 10× Å/nm conversion, and raw-point preservation.

Scientific observation:
- RMSD equilibration/platform or drift;
- RMSF flexible residue regions;
- Rg stability or expansion;
- any abrupt discontinuity consistent with residual PBC handling issues.

Evidence limit:
- visual PBC aggregation removes display artifacts but does not prove binding;
- RMSD/RMSF/Rg alone cannot conclusively prove dimer association or dissociation;
- a strong dimer claim additionally needs chain-chain COM distance, interface contacts,
  hydrogen bonds and/or buried surface area over time.
```

Conclude “result calculation is correct” only if the computational checks pass. Conclude “dimer is stable” only when the observed curves are compatible with stability and explicitly label it provisional unless interface-specific metrics are also available.

- [ ] **Step 7: Finalize evidence and re-hash the handoff archive if documentation is rebuilt**

Write the exact remote results and interpretation into `PYTHON_TEST_REPORT_V0603.md`. Because this changes a shipped file, rebuild the source archive, repeat its manifest audit, update the final `.sha256`, and record the final immutable archive hash. Do not leave the earlier pre-remote hash as the handoff hash.

