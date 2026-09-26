# AutoGMX Analysis Batch Dataset and Residue Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make selected-amino-acid controls the first numbered analysis section and let users discover, explicitly select, configure, and serially analyze multiple safe GROMACS input combinations into one chosen output root.

**Architecture:** Add a Qt-free dataset discovery layer that conservatively groups same-directory GROMACS files and reports ambiguous/incomplete groups instead of silently taking the first candidate. Add a focused dataset table widget and serializable residue-panel draft state, then let `AnalysisPage` bind the current table row to the existing single-dataset VMD/residue machinery. Preserve the proven `StandaloneAnalysisWorker`; a small batch queue starts one existing worker at a time, records each outcome atomically, and continues after per-dataset failures.

**Tech Stack:** Python 3.12, standard-library `dataclasses`/`pathlib`/`hashlib`/`json`, PySide6 Qt widgets and worker threads, existing GROMACS/MDAnalysis analysis workflows, pytest/pytest-qt, PowerShell, standard-library ZIP/SHA256 tooling.

## Global Constraints

- Scan only files and folders manually selected by the user; maximum directory depth remains exactly 4 and existing directory-count limits remain active.
- Never scan parent directories, other disks, symlink targets, desktop history, or WSL filesystems.
- Never silently combine files from different scanned directories.
- A selectable dynamic dataset requires exactly one unambiguous `.tpr` plus one unambiguous `.xtc`, `.trr`, or `.tng`; `.gro`/`.pdb`, `.edr`, and `.ndx` are optional.
- Complete datasets start unchecked; incomplete and ambiguous datasets stay visible but cannot be checked.
- Each dataset owns independent residue keys, reference settings, interaction setting, and selected-residue RMSD/RMSF/COM/dihedral flags; all start empty/unchecked.
- Ordinary analysis flags and big-thesis output settings remain batch-wide.
- Run checked datasets serially in table order; a failed dataset is recorded and later datasets continue, while a user stop prevents the next dataset from starting.
- The user selects one output root; every dataset receives a stable, unique subdirectory and may not overwrite another dataset.
- Do not change scientific definitions, units, plotting methods, VMD PBC/multimer/solvent behavior, or existing single-dataset cache semantics.
- Do not delete or modify user TPR, trajectory, coordinate, energy, index, PDB, or other simulation files.
- The supplied source tree has an empty `.git` directory and is not a valid repository. Do not initialize or repair Git without explicit user authorization; where a task lists a commit, record the checkpoint file list instead unless Git is restored.
- Rebuild `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip` and its SHA256 only after focused tests, full regression, compileall, and extracted-package release identity pass.

## File Structure

- Create `analysis/input_datasets.py`: Qt-free dataset grouping, ambiguity reporting, stable IDs, and unique output slugs.
- Create `analysis/batch_analysis.py`: Qt-free batch queue records, atomic JSON summary writer, and safe movable HTML report renderer.
- Create `app/gui/analysis_dataset_panel.py`: dataset count/status table, current-row signal, explicit check state, and output-subdirectory preview.
- Modify `analysis/standalone.py`: expose the bounded candidate-file scan through a public compatibility wrapper; retain `discover_inputs` for existing callers.
- Modify `app/gui/residue_focus.py`: export and restore a complete immutable UI draft after a catalog is loaded.
- Modify `app/gui/main_window.py`: reorder sections, bind current dataset to existing residue/VMD controls, maintain per-dataset flags/drafts, preflight all selected datasets, and drive one existing worker at a time.
- Create `tests/test_analysis_input_datasets_v0601.py`: grouping and safety contract.
- Create `tests/test_analysis_dataset_panel_v0601.py`: table selection/default/disabled-row/output-preview contract.
- Create `tests/test_analysis_batch_v0601.py`: queue and atomic summary contract.
- Modify `tests/test_selected_residue_analysis_gui_v0601.py`: page ordering, independent dataset drafts, stale catalog protection, preflight, serial continuation, and stop contract.
- Modify `tests/test_manual_project_and_layout_v0535.py`: preserve bounded manual scanning and legacy `discover_inputs` behavior.
- Modify `tests/test_release_v0601.py`: require new source modules and tests in the extracted release.

---

### Task 1: Conservative Multi-Dataset Discovery

**Files:**
- Create: `analysis/input_datasets.py`
- Modify: `analysis/standalone.py`
- Create: `tests/test_analysis_input_datasets_v0601.py`
- Modify: `tests/test_manual_project_and_layout_v0535.py`

**Interfaces:**
- Consumes: `analysis.standalone.AnalysisInputs` and the existing bounded `_iter_candidate_files(paths, max_depth, max_directories)` behavior.
- Produces: `DatasetStatus`, `AnalysisDataset`, `AnalysisDatasetDiscovery`, `discover_analysis_datasets`, and `unique_output_slugs` for GUI and batch tasks.

- [ ] **Step 1: Expose the existing bounded scan without changing legacy behavior**

Add this public wrapper to `analysis/standalone.py`; keep `_iter_candidate_files` as the implementation so there is only one scan boundary:

```python
def scan_candidate_files(
    paths: Sequence[Path],
    *,
    max_depth: int = DEFAULT_PROJECT_SCAN_DEPTH,
    max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT,
) -> tuple[list[Path], dict[str, Any]]:
    """Return only candidates inside explicitly selected roots."""
    return _iter_candidate_files(
        paths,
        max_depth=max_depth,
        max_directories=max_directories,
    )
```

Change `discover_inputs` to call `scan_candidate_files` and add a legacy regression asserting its selected candidate and warnings are unchanged.

- [ ] **Step 2: Write failing dataset-discovery tests**

Create tests with real temporary paths and byte placeholders:

```python
def test_same_directory_prefixes_form_two_ready_datasets(tmp_path: Path) -> None:
    for name in (
        "md.tpr", "md.xtc", "md.edr", "md.gro",
        "benchmark.tpr", "benchmark.xtc", "benchmark.edr",
    ):
        (tmp_path / name).write_bytes(b"x")
    found = discover_analysis_datasets([tmp_path])
    ready = [item for item in found.datasets if item.selectable]
    assert [item.prefix for item in ready] == ["benchmark", "md"]
    assert ready[0].inputs.energy == (tmp_path / "benchmark.edr").resolve()
    assert ready[1].inputs.coordinates == (tmp_path / "md.gro").resolve()


def test_folder_scan_never_cross_pairs_directories(tmp_path: Path) -> None:
    left = tmp_path / "left"
    right = tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "md.tpr").write_bytes(b"tpr")
    (right / "md.xtc").write_bytes(b"xtc")
    found = discover_analysis_datasets([tmp_path])
    assert not any(item.selectable for item in found.datasets)
    assert {item.status for item in found.datasets} == {DatasetStatus.INCOMPLETE}


def test_ambiguous_files_are_visible_but_not_selectable(tmp_path: Path) -> None:
    for name in ("a.tpr", "b.tpr", "traj.xtc"):
        (tmp_path / name).write_bytes(b"x")
    found = discover_analysis_datasets([tmp_path])
    assert len(found.datasets) == 1
    assert found.datasets[0].status is DatasetStatus.AMBIGUOUS
    assert found.datasets[0].selectable is False
    assert ".tpr" in " ".join(found.datasets[0].reasons)


def test_same_names_in_two_directories_have_distinct_ids_and_slugs(tmp_path: Path) -> None:
    for directory_name in ("replica_1", "replica_2"):
        directory = tmp_path / directory_name
        directory.mkdir()
        (directory / "md.tpr").write_bytes(b"tpr")
        (directory / "md.xtc").write_bytes(b"xtc")
    found = discover_analysis_datasets([tmp_path])
    ready = [item for item in found.datasets if item.selectable]
    assert len({item.dataset_id for item in ready}) == 2
    assert len({item.output_slug for item in ready}) == 2
```

Also cover: depth 5 exclusion, symlink skipping, explicit manual files forming one manual group, unique one-TPR/one-trajectory pairing with different stems, orphan optional files, and deterministic sorting.

- [ ] **Step 3: Run the focused tests and verify they fail for missing interfaces**

Run:

```powershell
python -m pytest tests/test_analysis_input_datasets_v0601.py tests/test_manual_project_and_layout_v0535.py -q
```

Expected before implementation: collection fails because `analysis.input_datasets` does not exist.

- [ ] **Step 4: Implement the immutable discovery contract**

Use these exact public types in `analysis/input_datasets.py`:

```python
class DatasetStatus(str, Enum):
    READY = "ready"
    INCOMPLETE = "incomplete"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class AnalysisDataset:
    dataset_id: str
    label: str
    source_root: Path
    directory: Path
    relative_directory: str
    prefix: str
    inputs: AnalysisInputs
    status: DatasetStatus
    reasons: tuple[str, ...]
    output_slug: str

    @property
    def selectable(self) -> bool:
        return self.status is DatasetStatus.READY


@dataclass(frozen=True)
class AnalysisDatasetDiscovery:
    datasets: tuple[AnalysisDataset, ...]
    selected_roots: tuple[str, ...]
    scan_summary: dict[str, Any]

    @property
    def ready_count(self) -> int:
        return sum(item.selectable for item in self.datasets)

    @property
    def blocked_count(self) -> int:
        return len(self.datasets) - self.ready_count
```

Add `discover_analysis_datasets(paths: Sequence[Path], *, max_depth: int = 4, max_directories: int = DEFAULT_PROJECT_SCAN_DIRECTORY_LIMIT) -> AnalysisDatasetDiscovery` and `unique_output_slugs(datasets: Sequence[AnalysisDataset]) -> dict[str, str]`.

Implementation rules are exact: group folder-discovered files by resolved parent directory; pair exact case-folded stems when multiplicity exists; allow a different-stem pair only when one TPR and one trajectory are the only required candidates; emit one blocked row rather than guessing when required candidates remain non-unique; attach an optional kind by exact stem or by its sole candidate; build IDs from SHA256 of normalized source-root-relative directory, prefix, and resolved required paths; sanitize output slugs to `[A-Za-z0-9._-]`, prefix them later with table order, and add an eight-character ID suffix only on collision. Construct `AnalysisInputs` explicitly for every ready row, set its candidate lists to only that row's matched files, and carry scan warnings without reintroducing first-candidate selection.

- [ ] **Step 5: Run discovery tests and legacy standalone tests**

Run:

```powershell
python -m pytest tests/test_analysis_input_datasets_v0601.py tests/test_manual_project_and_layout_v0535.py tests/test_standalone_analysis_v055.py -q
```

Expected: all pass; legacy `discover_inputs` still prefers the same explicitly selected file and never scans outside selected roots.

- [ ] **Step 6: Record the Task 1 checkpoint**

Record `analysis/input_datasets.py`, `analysis/standalone.py`, and both test files as the checkpoint. If a valid repository has been restored, use:

```powershell
git add analysis/input_datasets.py analysis/standalone.py tests/test_analysis_input_datasets_v0601.py tests/test_manual_project_and_layout_v0535.py
git commit -m "feat: discover safe analysis datasets"
```

---

### Task 2: Dataset Table Widget

**Files:**
- Create: `app/gui/analysis_dataset_panel.py`
- Create: `tests/test_analysis_dataset_panel_v0601.py`

**Interfaces:**
- Consumes: `AnalysisDatasetDiscovery` and `AnalysisDataset` from Task 1.
- Produces: `AnalysisDatasetPanel.currentDatasetChanged`, `checkedDatasetIdsChanged`, `set_discovery`, `current_dataset_id`, `checked_dataset_ids`, and `set_output_root`.

- [ ] **Step 1: Write failing Qt widget tests**

Use synthetic immutable dataset objects; tests must not launch GROMACS:

```python
def test_panel_starts_with_no_checked_dataset(qtbot, discovery) -> None:
    panel = AnalysisDatasetPanel()
    qtbot.addWidget(panel)
    panel.set_discovery(discovery)
    assert panel.checked_dataset_ids() == ()
    assert "2 套完整可分析组合" in panel.summary_label.text()


def test_blocked_row_cannot_be_checked(qtbot, discovery) -> None:
    panel = AnalysisDatasetPanel()
    qtbot.addWidget(panel)
    panel.set_discovery(discovery)
    blocked = panel.item_for_dataset("blocked")
    assert not bool(blocked.flags() & Qt.ItemIsUserCheckable)
    assert "有歧义" in blocked.text(panel.STATUS_COLUMN)


def test_current_row_does_not_imply_batch_check(qtbot, discovery) -> None:
    panel = AnalysisDatasetPanel()
    qtbot.addWidget(panel)
    panel.set_discovery(discovery)
    panel.set_current_dataset_id("ready-1")
    assert panel.current_dataset_id() == "ready-1"
    assert panel.checked_dataset_ids() == ()


def test_output_preview_uses_ordered_unique_subdirectories(qtbot, discovery, tmp_path) -> None:
    panel = AnalysisDatasetPanel()
    qtbot.addWidget(panel)
    panel.set_discovery(discovery)
    panel.set_output_root(tmp_path)
    assert panel.output_subdirectory("ready-1").name.startswith("01_")
    assert panel.output_subdirectory("ready-2").name.startswith("02_")
```

- [ ] **Step 2: Verify widget tests fail before implementation**

Run:

```powershell
python -m pytest tests/test_analysis_dataset_panel_v0601.py -q
```

Expected: collection fails because `app.gui.analysis_dataset_panel` does not exist.

- [ ] **Step 3: Implement the focused table widget**

Create a `QWidget` containing a summary label and `QTreeWidget`. Use these signals and column constants exactly:

```python
class AnalysisDatasetPanel(QWidget):
    currentDatasetChanged = Signal(str)
    checkedDatasetIdsChanged = Signal(object)

    CHECK_COLUMN = 0
    NAME_COLUMN = 1
    TPR_COLUMN = 2
    TRAJECTORY_COLUMN = 3
    COORDINATES_COLUMN = 4
    ENERGY_COLUMN = 5
    INDEX_COLUMN = 6
    STATUS_COLUMN = 7
    OUTPUT_COLUMN = 8
```

Implement these exact methods: `set_discovery(self, discovery: AnalysisDatasetDiscovery) -> None`, `clear(self) -> None`, `current_dataset_id(self) -> str | None`, `set_current_dataset_id(self, dataset_id: str | None) -> None`, `checked_dataset_ids(self) -> tuple[str, ...]`, `set_output_root(self, root: Path | None) -> None`, `output_subdirectory(self, dataset_id: str) -> Path | None`, and `item_for_dataset(self, dataset_id: str) -> QTreeWidgetItem`.

Store `dataset_id` in `Qt.UserRole`. Show root-relative paths where possible and absolute tooltips for every file cell. `set_discovery` first blocks tree signals, clears rows/maps, writes the exact ready/blocked count, creates one row per dataset, and finally unblocks signals; it never programmatically checks ready rows. Strip `Qt.ItemIsUserCheckable` from blocked rows. `checked_dataset_ids` traverses top-level rows in visible order. `set_output_root` recomputes every output cell from `01_<slug>`, `02_<slug>` order and stores the resolved `Path` in an internal dataset-ID map. Unknown IDs raise `KeyError` from `item_for_dataset` and return `None` from current/output getters.

- [ ] **Step 4: Run the widget tests**

Run:

```powershell
python -m pytest tests/test_analysis_dataset_panel_v0601.py -q
```

Expected: all pass under the existing offscreen Qt test configuration.

- [ ] **Step 5: Record the Task 2 checkpoint**

If Git is restored:

```powershell
git add app/gui/analysis_dataset_panel.py tests/test_analysis_dataset_panel_v0601.py
git commit -m "feat: add selectable analysis dataset table"
```

Otherwise record both files in the execution checkpoint.

---

### Task 3: Reversible Per-Dataset Residue UI Drafts

**Files:**
- Modify: `app/gui/residue_focus.py`
- Create: `tests/test_residue_focus_draft_v0601.py`

**Interfaces:**
- Consumes: the existing `ResidueFocusPanel.set_catalog`, `clear_catalog`, `snapshot`, and `ReferenceFrameRequest` behavior.
- Produces: immutable `ResidueFocusDraft`, `ResidueFocusPanel.export_draft`, and `ResidueFocusPanel.restore_draft`.

- [ ] **Step 1: Write round-trip and foreign-catalog tests**

```python
def test_residue_focus_draft_round_trips_all_editable_state(qtbot, catalog) -> None:
    panel = ResidueFocusPanel()
    qtbot.addWidget(panel)
    panel.set_catalog(catalog)
    panel.set_checked_keys(("residue:1",))
    panel.manual_input.setText("A:3")
    panel.reference_mode.setCurrentIndex(panel.reference_mode.findData("time_ns"))
    panel.reference_time.setValue(2.5)
    panel.interaction_checkbox.setChecked(True)
    draft = panel.export_draft()
    panel.clear_catalog()
    panel.set_catalog(catalog)
    panel.restore_draft(draft)
    assert panel.export_draft() == draft


def test_restore_drops_keys_missing_from_new_catalog(qtbot, catalog, other_catalog) -> None:
    panel = ResidueFocusPanel()
    qtbot.addWidget(panel)
    panel.set_catalog(catalog)
    panel.set_checked_keys(("residue:1",))
    draft = panel.export_draft()
    panel.set_catalog(other_catalog)
    missing = panel.restore_draft(draft)
    assert missing == ("residue:1",)
    assert panel.checked_keys() == ()
```

- [ ] **Step 2: Verify tests fail on missing draft API**

Run:

```powershell
python -m pytest tests/test_residue_focus_draft_v0601.py -q
```

Expected: failure because `export_draft` and `restore_draft` are absent.

- [ ] **Step 3: Implement the immutable UI draft**

Use an explicit UI-state type rather than serializing widgets:

```python
@dataclass(frozen=True)
class ResidueFocusDraft:
    table_checked_keys: tuple[str, ...] = ()
    manual_expression: str = ""
    reference_mode: str = "first"
    reference_frame: int = 1
    reference_time_ns: float = 0.0
    analyze_interactions: bool = False
```

`export_draft()` returns sorted table keys plus literal manual text and reference fields. `restore_draft()` requires a loaded catalog, blocks widget signals while restoring, resolves the manual expression against the current catalog, returns missing table keys as a tuple, and finishes with one `_update_control_state()` call. It must not restore resolved atom indices from another TPR.

- [ ] **Step 4: Run focused and existing residue widget tests**

Run:

```powershell
python -m pytest tests/test_residue_focus_draft_v0601.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_residue_selection_v0599.py -q
```

Expected: all pass.

- [ ] **Step 5: Record the Task 3 checkpoint**

If Git is restored:

```powershell
git add app/gui/residue_focus.py tests/test_residue_focus_draft_v0601.py
git commit -m "feat: preserve residue drafts per dataset"
```

Otherwise record the two files in the checkpoint.

---

### Task 4: First-Section Layout and Current-Dataset Binding

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py`
- Modify: `tests/test_qt_analysis_layout_v0535.py`

**Interfaces:**
- Consumes: `AnalysisDatasetPanel` from Task 2 and `ResidueFocusDraft` from Task 3.
- Produces: per-dataset `AnalysisDatasetDraft`, current-dataset selection binding, and current-dataset use by existing VMD/residue paths.

- [ ] **Step 1: Add failing source-order and state-isolation tests**

Test both widget order and behavior:

```python
def test_selected_residue_section_is_first_numbered_section(page) -> None:
    headings = [
        label.text()
        for label in page.findChildren(QLabel)
        if re.match(r"^\d+\. ", label.text())
    ]
    assert headings[:4] == [
        "1. 选择氨基酸",
        "2. 选择输入文件",
        "3. 选择分析项目",
        "4. 时间范围与输出",
    ]


def test_switching_datasets_restores_independent_residue_flags(page, two_datasets) -> None:
    page._install_dataset_discovery_for_test(two_datasets)
    page._set_current_dataset("one")
    page._apply_catalog_for_test("one", two_datasets.catalogs["one"])
    page.residue_focus_panel.set_checked_keys(("residue:1",))
    page._checks["selected_residue_rmsd"].setChecked(True)
    page._set_current_dataset("two")
    page._apply_catalog_for_test("two", two_datasets.catalogs["two"])
    assert page.residue_focus_panel.checked_keys() == ()
    assert not page._checks["selected_residue_rmsd"].isChecked()
    page.residue_focus_panel.set_checked_keys(("residue:9",))
    page._checks["selected_residue_rmsf"].setChecked(True)
    page._set_current_dataset("one")
    assert page.residue_focus_panel.checked_keys() == ("residue:1",)
    assert page._checks["selected_residue_rmsd"].isChecked()
    assert not page._checks["selected_residue_rmsf"].isChecked()
```

Add tests that row selection does not check the batch box, current `_inputs` drives VMD, clear input clears all drafts, and a catalog result tagged for dataset A cannot overwrite current dataset B.

- [ ] **Step 2: Run the focused GUI tests and verify failure**

Run:

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_qt_analysis_layout_v0535.py -q
```

Expected: ordering/state tests fail against the current single-input page.

- [ ] **Step 3: Add explicit per-dataset page state**

Define this UI-only dataclass near `AnalysisPage`:

```python
@dataclass
class AnalysisDatasetDraft:
    residue: ResidueFocusDraft = field(default_factory=ResidueFocusDraft)
    selected_residue_flags: tuple[str, ...] = ()
    catalog: ResidueCatalog | None = None
    topology_fingerprint: tuple[str, int, str] | None = None
```

Add page fields:

```python
self._dataset_discovery: AnalysisDatasetDiscovery | None = None
self._datasets_by_id: dict[str, AnalysisDataset] = {}
self._dataset_drafts: dict[str, AnalysisDatasetDraft] = {}
self._current_dataset_id: str | None = None
self._catalog_request_dataset_id: str | None = None
```

Implement `_save_current_dataset_draft()`, `_set_current_dataset(dataset_id)`, `_restore_current_dataset_draft()`, and `_clear_dataset_state()`. Saving captures the four keys in `SELECTED_RESIDUE_ANALYSIS_FLAGS`; restoring explicitly sets all four checkboxes, including false values.

- [ ] **Step 4: Reorder and connect the GUI**

Move creation/addition of the existing `ResidueFocusPanel` block so the first numbered heading immediately after the page introduction is `1. 选择氨基酸`. Add `AnalysisDatasetPanel` under `2. 选择输入文件`, then renumber the existing analysis and output headings.

Replace `_refresh_detection()`'s primary discovery with:

```python
discovery = discover_analysis_datasets(self._paths, max_depth=4)
self._dataset_discovery = discovery
self._datasets_by_id = {item.dataset_id: item for item in discovery.datasets}
self.dataset_panel.set_discovery(discovery)
self._render_dataset_detection(discovery)
```

Connect `currentDatasetChanged` to `_set_current_dataset`. When a ready current row is selected, set `self._inputs = dataset.inputs` and call existing multimer/residue refresh methods. If no row is current, set `_inputs` to `None`, clear the catalog, and show “请先添加项目文件夹并在组合列表中点击一套组合。”

Carry `dataset_id` with every `ResidueCatalogWorker` request/result. Continue using the generation counter, and accept a result only when both generation and dataset ID match. Cache accepted catalogs inside the matching draft so returning to the row does not reread unchanged TPR.

- [ ] **Step 5: Preserve single-file entry and detection detail**

Keep `_select_files` and `_select_project_dir`. Explicit files become one manual dataset in Task 1 discovery. Replace duplicate filename-only text with dataset rows and root-relative paths; include exact ready/blocked counts and all scan warnings. The old `detected` console may remain as the detailed textual audit, but it may not claim an arbitrary first candidate is selected.

- [ ] **Step 6: Run focused GUI/layout/VMD tests**

Run:

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_dataset_panel_v0601.py tests/test_qt_analysis_layout_v0535.py tests/test_vmd_residue_focus_v0599.py tests/test_vmd_multimer_gui_v0598.py -q
```

Expected: all pass; VMD actions operate only on the current row and batch check state remains independent.

- [ ] **Step 7: Record the Task 4 checkpoint**

If Git is restored:

```powershell
git add app/gui/main_window.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_qt_analysis_layout_v0535.py
git commit -m "feat: bind residue selection to current dataset"
```

Otherwise record the three modified files.

---

### Task 5: Batch Queue, Atomic JSON Summary, and HTML Report

**Files:**
- Create: `analysis/batch_analysis.py`
- Create: `tests/test_analysis_batch_v0601.py`

**Interfaces:**
- Consumes: stable dataset IDs, labels, and output directories from Tasks 1–2.
- Produces: `BatchItemStatus`, `BatchRunItem`, `BatchRunRecord`, `AnalysisBatchState`, `write_batch_summary_atomic`, and `write_batch_report_atomic`.

- [ ] **Step 1: Write failing state-machine tests**

```python
def test_failure_records_and_advances_to_next_item(tmp_path: Path) -> None:
    state = AnalysisBatchState.create((
        BatchRunItem("one", "one", tmp_path / "01_one"),
        BatchRunItem("two", "two", tmp_path / "02_two"),
    ))
    assert state.begin_next().dataset_id == "one"
    state.finish_current(BatchItemStatus.FAILED, "boom")
    assert state.begin_next().dataset_id == "two"
    state.finish_current(BatchItemStatus.SUCCEEDED)
    assert [row.status for row in state.records] == [
        BatchItemStatus.FAILED,
        BatchItemStatus.SUCCEEDED,
    ]


def test_user_stop_prevents_next_item(tmp_path: Path) -> None:
    state = AnalysisBatchState.create((
        BatchRunItem("one", "one", tmp_path / "01_one"),
        BatchRunItem("two", "two", tmp_path / "02_two"),
    ))
    state.begin_next()
    state.request_stop()
    state.finish_current(BatchItemStatus.CANCELLED, "user stop")
    assert state.begin_next() is None
    assert state.skipped_dataset_ids == ("two",)


def test_atomic_summary_contains_inputs_selections_and_status(tmp_path: Path) -> None:
    state = completed_state(tmp_path)
    path = write_batch_summary_atomic(
        tmp_path,
        state,
        item_details={"one": {"inputs": {"topology": "md.tpr"}, "selected_keys": ["residue:1"]}},
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["counts"] == {"succeeded": 1, "failed": 0, "cancelled": 0, "skipped": 0}
    assert not (tmp_path / "batch_analysis_summary.json.tmp").exists()


def test_html_report_matches_json_and_uses_relative_report_links(tmp_path: Path) -> None:
    state = completed_state(tmp_path)
    item_report = tmp_path / "01_one" / "analysis" / "report.html"
    item_report.parent.mkdir(parents=True)
    item_report.write_text("<html>one</html>", encoding="utf-8")
    details = {
        "one": {
            "inputs": {"topology": "md.tpr", "trajectory": "md.xtc"},
            "selected_keys": ["residue:1"],
            "report_html": str(item_report),
        }
    }
    path = write_batch_report_atomic(tmp_path, state, details)
    html = path.read_text(encoding="utf-8")
    assert "成功 1" in html
    assert "residue:1" in html
    assert 'href="01_one/analysis/report.html"' in html.replace("\\", "/")
    assert str(tmp_path) not in html
    assert not (tmp_path / "batch_analysis_report.html.tmp").exists()


def test_html_report_escapes_untrusted_labels_and_omits_missing_link(tmp_path: Path) -> None:
    state = completed_state(tmp_path, label='<script>alert("x")</script>')
    missing = tmp_path / "01_one" / "missing.html"
    path = write_batch_report_atomic(
        tmp_path, state, {"one": {"report_html": str(missing)}},
    )
    html = path.read_text(encoding="utf-8")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "missing.html</a>" not in html
```

- [ ] **Step 2: Verify tests fail before module creation**

Run:

```powershell
python -m pytest tests/test_analysis_batch_v0601.py -q
```

Expected: collection fails because `analysis.batch_analysis` does not exist.

- [ ] **Step 3: Implement the queue types**

Use these exact public types:

```python
class BatchItemStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class BatchRunItem:
    dataset_id: str
    label: str
    output_dir: Path


@dataclass(frozen=True)
class BatchRunRecord:
    dataset_id: str
    label: str
    output_dir: Path
    status: BatchItemStatus
    started_at: str | None
    finished_at: str | None
    message: str = ""


@dataclass
class AnalysisBatchState:
    items: tuple[BatchRunItem, ...]
    records: list[BatchRunRecord]
    current_index: int = -1
    stop_requested: bool = False
```

Implement `create`, `begin_next`, `finish_current`, `request_stop`, and the `skipped_dataset_ids` property. `create` builds one `PENDING` record per item and rejects duplicate dataset IDs and duplicate resolved output directories. `begin_next` returns `None` after a stop; otherwise it changes exactly the next pending record to `RUNNING`, assigns a timezone-aware ISO 8601 start time, and returns that item. `finish_current` only accepts `SUCCEEDED`, `FAILED`, or `CANCELLED`, requires a running current record, and replaces it with an end-timestamped record. `request_stop` sets the flag and changes every not-yet-started record to `SKIPPED`. `write_batch_summary_atomic(root, state, item_details)` writes UTF-8 JSON through `.tmp` and `os.replace`, including counts for succeeded/failed/cancelled/skipped and one row for every planned item.

Implement `write_batch_report_atomic(root: Path, state: AnalysisBatchState, item_details: Mapping[str, Mapping[str, object]]) -> Path`. It renders `batch_analysis_report.html` with UTF-8, escapes every label, path, and message through `html.escape`, includes the same four status counts and one table row per planned item, and shows inputs, selected residue keys, status, output directory, and error message. A per-item `report_html` becomes a link only when it is a regular non-link file contained by that item's resolved output directory; render its URL with `Path.relative_to(root).as_posix()` so moving the root preserves navigation. Write through `.tmp` and `os.replace`; never embed script, a remote resource, or absolute output-root paths.

- [ ] **Step 4: Run batch pure-logic tests**

Run:

```powershell
python -m pytest tests/test_analysis_batch_v0601.py -q
```

Expected: all pass; both `.tmp` files are absent and HTML/JSON status counts agree.

- [ ] **Step 5: Record the Task 5 checkpoint**

If Git is restored:

```powershell
git add analysis/batch_analysis.py tests/test_analysis_batch_v0601.py
git commit -m "feat: add serial analysis batch state"
```

Otherwise record both files.

---

### Task 6: Serial GUI Execution, Failure Continuation, Stop, and Report Buttons

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py`
- Modify: `tests/test_analysis_batch_v0601.py`

**Interfaces:**
- Consumes: checked IDs/output paths from `AnalysisDatasetPanel`, per-dataset drafts/catalogs from Task 4, and `AnalysisBatchState` from Task 5.
- Produces: frozen per-dataset run requests, serial reuse of `StandaloneAnalysisWorker`, progress text `组合 i/n`, JSON/HTML batch summaries, and independent current-item/batch report buttons.

- [ ] **Step 1: Write failing preflight and serial orchestration tests**

Add GUI tests with a fake worker factory:

```python
def test_run_requires_explicit_checked_dataset(page, tmp_path) -> None:
    page.output.setText(str(tmp_path / "out"))
    with pytest.raises(ValueError, match="至少勾选一套完整可分析组合"):
        page._build_batch_plan()


def test_residue_metric_requires_loaded_valid_draft_for_each_checked_dataset(page, configured_batch) -> None:
    configured_batch.check("one", "two")
    configured_batch.enable_residue_metric("two", "selected_residue_rmsd")
    with pytest.raises(ValueError, match="two.*请选择 1–50 个蛋白残基"):
        page._build_batch_plan()


def test_failed_first_worker_starts_second_and_writes_summary(page, fake_workers, tmp_path) -> None:
    plan = prepare_two_item_plan(page, tmp_path)
    page._start_batch(plan)
    fake_workers[0].failed.emit("first failed")
    fake_workers[0].thread_finished()
    assert fake_workers[1].started
    fake_workers[1].finished.emit({"plots": [], "csv_files": [], "warnings": []})
    fake_workers[1].thread_finished()
    payload = json.loads((tmp_path / "batch_analysis_summary.json").read_text("utf-8"))
    assert [row["status"] for row in payload["items"]] == ["failed", "succeeded"]


def test_safe_stop_never_starts_next_dataset(page, fake_workers, tmp_path) -> None:
    plan = prepare_two_item_plan(page, tmp_path)
    page._start_batch(plan)
    page._stop_analysis()
    fake_workers[0].cancelled.emit("user stop")
    fake_workers[0].thread_finished()
    assert len(fake_workers) == 1


def test_report_buttons_follow_current_dataset_and_batch_report(page, tmp_path) -> None:
    one = tmp_path / "01_one" / "analysis" / "report.html"
    two = tmp_path / "02_two" / "analysis" / "report.html"
    batch = tmp_path / "batch_analysis_report.html"
    for path in (one, batch):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("<html></html>", encoding="utf-8")
    install_completed_batch_records(page, {"one": one, "two": two}, batch)
    page.dataset_panel.set_current_dataset_id("one")
    assert page.open_current_dataset_report_button.isEnabled()
    assert page.open_batch_report_button.isEnabled()
    page.dataset_panel.set_current_dataset_id("two")
    assert not page.open_current_dataset_report_button.isEnabled()


def test_report_open_revalidates_deleted_target(page, monkeypatch, tmp_path) -> None:
    report = install_current_report(page, tmp_path / "01_one" / "report.html")
    report.unlink()
    opened: list[object] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda value: opened.append(value))
    page._open_current_dataset_report()
    assert opened == []
    assert not page.open_current_dataset_report_button.isEnabled()
```

- [ ] **Step 2: Run focused tests and verify failure**

Run:

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_batch_v0601.py -q
```

Expected: new batch plan/orchestration tests fail because `_build_batch_plan` and `_start_batch` do not exist.

- [ ] **Step 3: Freeze all selected dataset requests before starting**

Add a UI-layer frozen item:

```python
@dataclass(frozen=True)
class AnalysisBatchJob:
    dataset: AnalysisDataset
    output_dir: Path
    standard_selection: tuple[str, ...]
    residue_request: object | None
    big_thesis_request: object | None
    details: dict[str, object]
```

`_build_batch_plan()` must:

1. Save the current dataset draft.
2. Require one or more checked ready IDs.
3. Require an explicitly entered/chosen total output root and verify it is creatable/writable using the existing disk-space policy.
4. Iterate checked IDs in table order and use `dataset_panel.output_subdirectory(dataset_id)`.
5. Recheck every required input path exists and matches the discovery-time size/mtime fingerprint.
6. For any per-dataset selected-residue flag or batch-wide selected-residue big-thesis plot, require a cached catalog whose TPR fingerprint matches and validate 1–50 selected keys against it.
7. Build the existing `SelectedResidueWorkflowRequest` and `BigThesisPlotRequest` using each dataset's own inputs, keys, catalog, and output directory.
8. Reject all validation errors together in a dataset-labelled message before creating a worker.

Do not retain live widgets or mutable catalogs inside callbacks after plan construction.

- [ ] **Step 4: Drive one existing worker at a time**

Add fields:

```python
self._batch_jobs: tuple[AnalysisBatchJob, ...] = ()
self._batch_jobs_by_id: dict[str, AnalysisBatchJob] = {}
self._batch_state: AnalysisBatchState | None = None
self._active_batch_job: AnalysisBatchJob | None = None
self._batch_item_summary: dict[str, object] | None = None
```

Refactor current `_run` so its validation/configuration phase calls `_build_batch_plan`, then `_start_batch`. `_start_next_batch_job()` calls `state.begin_next()`, updates status to `组合 {index}/{total}：{label}`, and creates the unchanged `StandaloneAnalysisWorker` with that job's inputs/output/requests.

Connect success, failure, and cancellation to batch-aware handlers. A worker failure must not show a blocking modal for every later item; append the dataset-labelled error, write its per-dataset failure log, call `finish_current(FAILED, message)`, write both root summaries, and start the next job after its thread finishes. Success records `SUCCEEDED` and stores that item's actual HTML report path from the worker summary. Cancellation records `CANCELLED` and never starts another job when `stop_requested` is true. After every terminal item transition call both `write_batch_summary_atomic` and `write_batch_report_atomic`, so partial and failed batches remain browsable.

- [ ] **Step 5: Finalize controls and output actions**

At batch completion:

- write `batch_analysis_summary.json` and `batch_analysis_report.html` atomically;
- display exact succeeded/failed/cancelled/skipped counts;
- enable “打开输出目录” for the total root;
- enable selected-residue/big-thesis plot buttons only for the currently selected completed dataset, or relabel them to open the current dataset subdirectory;
- add separate `QPushButton` instances named `open_current_dataset_report_button` with text “打开当前组合报告” and `open_batch_report_button` with text “打开批量汇总报告”;
- update both report buttons on current-row change, item completion, batch completion, input clear, and immediately before opening;
- enable the current-item button only when the current dataset has a succeeded record whose `report_html` is a regular non-link file contained by that dataset output directory;
- enable the batch button only when `batch_analysis_report.html` is a regular non-link file contained by the selected total output root;
- `_open_current_dataset_report()` and `_open_batch_report()` must revalidate the same containment and reparse-point rules before `QDesktopServices.openUrl`; stale, deleted, linked, or escaped targets show a concise information dialog and disable the relevant button;
- keep the existing legacy `open_analysis_report_button` behavior for a pure old single-input session, but never use its global `_analysis_report` as the target for a different batch row;
- reset thread/worker/batch fields without clearing dataset drafts;
- retain “从断点继续分析” semantics for a stopped current subdirectory.

`_stop_analysis()` must call `self._batch_state.request_stop()` before writing the existing stop request for the active job. It may not create stop files in datasets that have not started.

- [ ] **Step 6: Run focused GUI, worker, stop, and cache tests**

Run:

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_batch_v0601.py tests/test_manual_project_and_layout_v0535.py tests/test_stop_resume_animation_v0530.py tests/test_big_thesis_gui_v0601.py -q
```

Expected: all pass, including failure continuation, stop-without-next-start, row-specific report targeting, HTML batch report opening, and refusal of stale, linked, or escaped report paths.

- [ ] **Step 7: Record the Task 6 checkpoint**

If Git is restored:

```powershell
git add app/gui/main_window.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_batch_v0601.py
git commit -m "feat: run selected analysis datasets serially"
```

Otherwise record the three modified files.

---

### Task 7: Full Regression, Real-File Acceptance, Cleanup, and v0.6.01 Rebuild

**Files:**
- Modify: `tests/test_release_v0601.py`
- Modify: `MODIFIED_FILES_V0600.md` only if this repository's current release notes use it for post-0.6.00 changes; otherwise create `MODIFIED_FILES_V0601.md` without rewriting historical records.
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip`
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip.sha256`

**Interfaces:**
- Consumes: all completed tasks and existing v0.6.01 release builder/tests.
- Produces: regression evidence, real-file discovery evidence, a clean extracted-package identity pass, and a newly hashed final source ZIP.

- [ ] **Step 1: Extend release identity coverage**

Require the extracted package to contain:

```python
required = {
    "analysis/input_datasets.py",
    "analysis/batch_analysis.py",
    "app/gui/analysis_dataset_panel.py",
    "tests/test_analysis_input_datasets_v0601.py",
    "tests/test_analysis_dataset_panel_v0601.py",
    "tests/test_analysis_batch_v0601.py",
    "tests/test_residue_focus_draft_v0601.py",
}
assert required.issubset(archive_paths)
```

Keep all existing version assertions exactly `0.6.01`.

- [ ] **Step 2: Run all focused tests together**

Run:

```powershell
python -m pytest tests/test_analysis_input_datasets_v0601.py tests/test_analysis_dataset_panel_v0601.py tests/test_residue_focus_draft_v0601.py tests/test_analysis_batch_v0601.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_big_thesis_gui_v0601.py tests/test_manual_project_and_layout_v0535.py -q
```

Expected: all pass.

- [ ] **Step 3: Run the full source regression and compilation**

Run:

```powershell
python -m pytest -q
python -m compileall -q analysis app workflow tests
```

Expected: zero failures and zero compile errors. Record exact test counts and duration.

- [ ] **Step 4: Validate discovery against the user's existing desktop data without modifying it**

Read only these existing inputs if present:

```text
C:\Users\name is zyj\Desktop\md.tpr
C:\Users\name is zyj\Desktop\dimer_check.xtc
C:\Users\name is zyj\Desktop\IR-14_yintong_out_1.-6.5.complex.pdb
```

Call `discover_analysis_datasets` with the three explicit paths and assert one manual ready dataset contains the exact resolved TPR/trajectory and optional PDB. Do not run destructive cleanup in the desktop directory and do not move/copy the source data.

- [ ] **Step 5: Perform an offscreen GUI acceptance**

Instantiate `AnalysisPage`, install a two-dataset temporary fixture, verify the first numbered section, verify zero default checks, click each row and choose distinct residues/flags, switch back to confirm restoration, select a temporary output root, and drive fake workers through one failure and one success. Verify JSON and HTML summary counts agree; the successful row enables “打开当前组合报告”, the failed row disables it, and “打开批量汇总报告” targets the HTML root report. Capture both root summaries as test evidence, then delete only the temporary fixture directory.

- [ ] **Step 6: Build a fresh verified source archive**

Use the existing release builder for version `0.6.01`, then copy only the verified archive into `dist/final_v0601` as `AutoGMX-Source-v0.6.01-final.zip`. Before replacement, verify the target is exactly inside the source tree's `dist/final_v0601`; do not recursively delete any computed path. Write the lowercase SHA256 record in this exact format:

```text
<64 lowercase hex characters>  AutoGMX-Source-v0.6.01-final.zip
```

The archive must exclude `.pytest_cache`, `.test-*`, `.tmp*`, `__pycache__`, `*.pyc`, prior `dist` contents, analysis result directories, VMD sessions, runtime environments, and all user simulation files.

- [ ] **Step 7: Extract and independently verify the final archive**

Extract to a new temporary directory under `dist/final_v0601`, run its `tests/test_release_v0601.py`, compare the sidecar SHA256 with `Get-FileHash`, verify one top-level source directory and no duplicate/path-traversal entries, and confirm each manifest hash. Delete only that verified extraction directory afterward; leave the final ZIP/SHA256 and source files.

Run:

```powershell
$zip = Resolve-Path 'dist\final_v0601\AutoGMX-Source-v0.6.01-final.zip'
$record = 'dist\final_v0601\AutoGMX-Source-v0.6.01-final.zip.sha256'
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLowerInvariant()
$expected = ((Get-Content -LiteralPath $record -Raw).Trim() -split '\s+')[0]
if ($actual -ne $expected) { throw 'final v0.6.01 SHA256 mismatch' }
```

- [ ] **Step 8: Record final evidence and checkpoint**

Report exact focused/full/extracted test counts, compileall result, desktop manual-discovery result, archive path, byte size, and new SHA256. Explicitly state that desktop TPR/XTC/PDB files were not changed or deleted and that only temporary test/extraction files were cleaned.

If Git is restored:

```powershell
git add analysis app/gui tests docs/superpowers MODIFIED_FILES_V0601.md
git commit -m "feat: add batch analysis dataset selection"
```

If it remains unavailable, do not initialize Git; record the final modified-file inventory in the release report.

## Plan Self-Review

- Spec coverage: page ordering is Task 4; bounded safe grouping is Task 1; unchecked/disabled selection is Task 2; independent per-dataset residue state is Tasks 3–4; one output root and unique subdirectories are Tasks 1–2 and 6; serial continuation/stop and JSON/HTML summaries are Tasks 5–6; current-item and batch report buttons plus unsafe-path refusal are Task 6; regression, real files, cleanup, ZIP, and SHA256 are Task 7.
- Placeholder scan: no implementation step is left as TBD/TODO and no code block contains an omitted method body. The only remaining ellipsis tokens are Python's required `tuple[T, ...]` variadic tuple type syntax.
- Type consistency: GUI tasks consume `AnalysisDataset.dataset_id/output_slug/inputs`, `ResidueFocusDraft`, and `AnalysisBatchState` with the exact names defined in Tasks 1, 3, and 5.
- Scope: the plan changes input discovery and orchestration only; it does not alter scientific analysis algorithms, VMD processing, or introduce multi-replica statistical aggregation.
