# Selected-Residue Analysis Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put four independently selectable, default-off selected-amino-acid analyses in the main analysis checklist, move the residue list out of VMD, calculate only the chosen residues and metrics, and always expose the generated figure directory.

**Architecture:** Keep the residue catalog/selection widget as the single source of residue identity, while moving VMD-only controls into the VMD group. Add an immutable metric set and time-window sampling fields to the residue numerical request; a pure selected-residue workflow extracted from the current Qt worker is invoked as an optional second stage of the existing standalone analysis worker. The numerical, CSV, plot, cache, and manifest layers all consume the same metric set so an unchecked metric is neither calculated nor emitted.

**Tech Stack:** Python 3.12, PySide6, MDAnalysis, NumPy, Matplotlib, GROMACS command runner, pytest/pytest-qt, PowerShell release packaging.

## Global Constraints

- New flags are `selected_residue_rmsd`, `selected_residue_rmsf`, `selected_residue_com`, and `selected_residue_dihedrals`.
- All four flags are unchecked at startup and excluded from every existing preset, including `all`.
- Only the 1–50 residues explicitly selected through the TPR-backed table/manual union may be analyzed.
- RMSD, RMSF, and COM displacement each produce nm, Å, and dual-unit figures in PNG, SVG, PDF, and TIFF.
- Dihedrals produce raw and unwrapped degree plots only for angles that actually exist.
- Selected-residue output remains under `analysis_standalone/selected_residues/plots/{combined,by_residue}`.
- The original TPR, trajectory, coordinates, EDR, NDX, CPT, and existing valid result directories are never overwritten.
- Existing public `ResidueDynamicsRequest` callers retain all-metric behavior when `metrics` is omitted.
- A selected-residue request uses the main start/end time and maximum-analysis-frame controls.
- An interaction-only request remains valid with at least two selected residues.
- Current checkout has no valid Git metadata; run the listed commit commands only if `.git` is restored. Otherwise record each task's changed-file list in the execution log and do not initialize a repository.

---

## File Structure

- Modify `analysis/residue_dynamics.py`: metric constants, validated request fields, frame-window selection, conditional calculation, dynamic CSV/manifest/cache output, interaction-only support.
- Modify `analysis/residue_dynamics_plotting.py`: render only requested metrics and remove stale unrequested figures from rebuilt directories.
- Create `analysis/residue_workflow.py`: pure orchestration extracted from `ResidueDynamicsWorker`; prepare/reuse the multimer-safe VMD trajectory and run residue dynamics without Qt access.
- Modify `app/gui/residue_focus.py`: make the widget own only catalog/search/table/manual/reference/interaction state; accept VMD mode as a snapshot argument; remove its three action buttons.
- Modify `app/gui/main_window.py`: add flags, place the independent residue section, create VMD-only focus controls, validate/split selections, invoke residue workflow from the main worker, merge summaries, and open the figure directory.
- Create `tests/test_selected_residue_metric_selection_v0601.py`: numerical gating, sampling, CSV, plot, cache, and interaction-only tests.
- Create `tests/test_selected_residue_analysis_gui_v0601.py`: layout, defaults, presets, validation, VMD sharing, main worker orchestration, and open-plots-button tests.
- Create `tests/selected_residue_v0601_helpers.py`: concrete catalog, request, result, and offscreen-page builders shared by the two new test modules.
- Modify `tests/test_residue_focus_gui_v0599.py` and `tests/test_residue_interactions_gui_v0600.py`: update legacy assertions for the selection-only widget and main-run interaction flow.
- Create `tests/test_release_v0601.py`; modify `version.py`, `app/__init__.py`, and `pyproject.toml`: release identity and source-archive smoke coverage.

---

### Task 1: Metric and Frame-Window Request Contract

**Files:**
- Modify: `analysis/residue_dynamics.py:60-180, 659-1225`
- Create: `tests/test_selected_residue_metric_selection_v0601.py`
- Create: `tests/selected_residue_v0601_helpers.py`

**Interfaces:**
- Consumes: `ReferenceFrameRequest`, `ResidueCatalog`, existing `ResidueDynamicsRequest` fields.
- Produces: `RESIDUE_DYNAMICS_METRICS: tuple[str, ...]`, `ResidueDynamicsRequest.metrics: tuple[str, ...]`, `start_ns: float`, `end_ns: float | None`, `max_analysis_frames: int`, and `_selected_frame_indices(times_ps, request) -> tuple[int, ...]`.

- [ ] **Step 1: Create concrete shared test builders**

```python
from pathlib import Path

from analysis.residue_dynamics import (
    ReferenceFrameRequest,
    ResidueDynamicsRequest,
    ResidueDynamicsResult,
    ResolvedReference,
)
from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry


def make_catalog() -> ResidueCatalog:
    backbone = ResidueCatalogEntry(
        "residue:0", "A", "A", "A", 1, "", "ALA", 0,
        (0, 1, 2, 3), (0, 1, 2, 3), ("N", "CA", "C", "O"),
        (14.0, 12.0, 12.0, 16.0), (),
    )
    selected = ResidueCatalogEntry(
        "residue:1", "A", "A", "A", 2, "", "SER", 1,
        (4, 5, 6), (4, 5, 6), ("N", "CA", "OG"),
        (14.0, 12.0, 16.0), (),
    )
    return ResidueCatalog((backbone, selected), 7, "segid", None)


def make_request(tmp_path: Path, **changes) -> ResidueDynamicsRequest:
    values = dict(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "viewer_full.xtc",
        catalog=make_catalog(),
        selected_keys=("residue:1",),
        reference=ReferenceFrameRequest(),
        output_dir=tmp_path / "selected_residues",
        fit_group_indices=(("Backbone", (0, 1, 2, 3)),),
    )
    values.update(changes)
    return ResidueDynamicsRequest(**values)


def make_rmsd_result() -> ResidueDynamicsResult:
    return ResidueDynamicsResult(
        reference=ResolvedReference(0, 1, 0.0, "first", None, 0.0),
        alignment_group="Backbone",
        timeseries_rows=({
            "frame_index": 0, "frame_number": 1, "time_ps": 0.0,
            "time_ns": 0.0, "residue_key": "residue:1", "chain_label": "A",
            "resname": "SER", "resid": 2, "rmsd_nm": 0.1,
        },),
        rmsf_rows=(),
        warnings=(),
        metadata={
            "requested_metrics": ["rmsd"],
            "selected_keys": ["residue:1"],
            "selected_residues": [{
                "key": "residue:1", "chain_label": "A", "resname": "SER", "resid": 2,
            }],
        },
    )
```

- [ ] **Step 2: Write request-validation and frame-selection tests**

```python
import numpy as np
import pytest

from analysis.residue_dynamics import (
    RESIDUE_DYNAMICS_METRICS,
    ValidationError,
    _selected_frame_indices,
)
from selected_residue_v0601_helpers import make_request


def test_metric_contract_is_canonical_and_deduplicated(tmp_path):
    narrowed = make_request(tmp_path, metrics=("rmsf", "rmsd", "rmsf"))
    assert narrowed.metrics == ("rmsd", "rmsf")
    assert RESIDUE_DYNAMICS_METRICS == (
        "rmsd", "rmsf", "com_displacement", "dihedrals"
    )


def test_unknown_metric_is_rejected(tmp_path):
    with pytest.raises(ValidationError, match="未知的重点残基指标"):
        make_request(tmp_path, metrics=("radius",))


def test_selected_frame_indices_respect_window_and_uniform_cap(tmp_path):
    bounded = make_request(
        tmp_path, start_ns=0.002, end_ns=0.009, max_analysis_frames=4
    )
    assert _selected_frame_indices(np.arange(11, dtype=float), bounded) == (
        2, 4, 7, 9
    )


def test_empty_metrics_require_interactions(tmp_path):
    with pytest.raises(ValidationError, match="至少选择一个"):
        make_request(tmp_path, metrics=(), analyze_interactions=False)
    assert make_request(tmp_path, metrics=(), analyze_interactions=True).metrics == ()
```

- [ ] **Step 3: Run the focused tests and verify they fail**

Run:

```powershell
python -m pytest tests/test_selected_residue_metric_selection_v0601.py -q
```

Expected: collection/import failures for the new constant/helper and constructor failures for the new fields.

- [ ] **Step 4: Implement the immutable contract**

Add the canonical tuple and fields with backward-compatible defaults:

```python
RESIDUE_DYNAMICS_METRICS = (
    "rmsd", "rmsf", "com_displacement", "dihedrals",
)

@dataclass(frozen=True)
class ResidueDynamicsRequest:
    # existing fields stay in their current order
    metrics: tuple[str, ...] = RESIDUE_DYNAMICS_METRICS
    start_ns: float = 0.0
    end_ns: float | None = None
    max_analysis_frames: int = 0
```

In `__post_init__`, canonicalize by the order in `RESIDUE_DYNAMICS_METRICS`, reject unknown names, require either metrics or interactions, enforce `start_ns >= 0`, `end_ns is None or end_ns > start_ns`, and `max_analysis_frames >= 0`.

Implement `_selected_frame_indices` by filtering real `times_ps` inclusively to `[start_ns, end_ns]`, then selecting `min(cap, count)` monotonic unique indices with rounded `numpy.linspace(0, count - 1, target)`. A cap of zero keeps all bounded frames; an empty bounded range raises `ValidationError`.

- [ ] **Step 5: Gate the numerical pass by metric**

Change `analyze_selected_residues` so it:

```python
requested = set(request.metrics)
need_heavy_timeseries = bool(requested & {"rmsd", "com_displacement"})
need_rmsf = "rmsf" in requested
need_angles = "dihedrals" in requested
frame_indices = _selected_frame_indices(np.asarray(times, dtype=float), request)
```

Only allocate RMSF Welford states when `need_rmsf`, only build angle definitions when `need_angles`, only compute the selected distance columns, and only append time-series rows when a time-series metric is requested. Resolve `first` against the first bounded frame, and map frame/time reference requests against bounded real frame times. Record `requested_metrics`, `selected_frame_indices`, `start_ns`, `end_ns`, and `max_analysis_frames` in result metadata.

- [ ] **Step 6: Run numerical tests**

Run:

```powershell
python -m pytest tests/test_selected_residue_metric_selection_v0601.py tests/test_residue_dynamics_v0599.py -q
```

Expected: all new tests pass; legacy requests still calculate all four metrics.

- [ ] **Step 7: Commit when Git is available**

```powershell
git add analysis/residue_dynamics.py tests/selected_residue_v0601_helpers.py tests/test_selected_residue_metric_selection_v0601.py
git commit -m "feat: gate selected-residue metrics and frames"
```

---

### Task 2: Conditional CSV, Plot, Manifest, and Cache Outputs

**Files:**
- Modify: `analysis/residue_dynamics.py:1200-2180`
- Modify: `analysis/residue_dynamics_plotting.py:276-376`
- Modify: `tests/test_selected_residue_metric_selection_v0601.py`

**Interfaces:**
- Consumes: `ResidueDynamicsResult.metadata["requested_metrics"]` from Task 1.
- Produces: `_timeseries_columns(metrics)`, `_rmsf_columns(metrics)`, metric-filtered `plot_residue_dynamics`, manifest `requested_metrics`, and summary `plot_paths` containing only existing requested figures.

- [ ] **Step 1: Add failing output-gating tests**

```python
from pathlib import Path

from analysis.residue_dynamics import write_residue_dynamics_outputs
from analysis.residue_dynamics_plotting import plot_residue_dynamics
from selected_residue_v0601_helpers import make_rmsd_result


def test_rmsd_only_writes_only_rmsd_csv_columns_and_figures(tmp_path):
    rmsd_result = make_rmsd_result()
    summary = write_residue_dynamics_outputs(rmsd_result, tmp_path)
    header = Path(summary["timeseries_csv"]).read_text(encoding="utf-8").splitlines()[0]
    assert "rmsd_nm" in header
    assert "com_displacement_nm" not in header
    assert not (tmp_path / "data" / "selected_residue_rmsf.csv").exists()

    outputs = plot_residue_dynamics(rmsd_result, tmp_path / "plots")
    names = {path.name for path in outputs}
    assert "rmsd_nm.png" in names
    assert not any(name.startswith("rmsf_") for name in names)
    assert not any(name.startswith("com_displacement_") for name in names)


def test_each_distance_metric_has_three_units_and_four_formats(tmp_path):
    rmsd_result = make_rmsd_result()
    outputs = plot_residue_dynamics(rmsd_result, tmp_path / "plots")
    expected = {
        f"rmsd_{variant}.{suffix}"
        for variant in ("nm", "angstrom", "dual_unit")
        for suffix in ("png", "svg", "pdf", "tiff")
    }
    assert expected <= {path.name for path in outputs}
```

- [ ] **Step 2: Run tests and verify unwanted files are currently generated**

```powershell
python -m pytest tests/test_selected_residue_metric_selection_v0601.py -q
```

Expected: failures show fixed all-column CSVs and unconditional RMSD/RMSF/COM/angle figures.

- [ ] **Step 3: Implement dynamic output schemas**

Create base identity columns plus per-metric columns. Normalize and validate only requested numeric fields. Write `selected_residue_timeseries.csv` only for RMSD, COM, or dihedrals; write `selected_residue_rmsf.csv` only for RMSF. Return missing CSVs as `None` and omit them from `outputs` and fingerprints.

Add `metrics` to `_request_payload`, `_signature_payload`, report methods, manifest records, and cache validation. Increment `_OUTPUT_SCHEMA_VERSION` from `1` to `2` so old all-metric manifests cannot masquerade as filtered outputs.

- [ ] **Step 4: Filter plotting by requested metrics**

At the start of `plot_residue_dynamics`:

```python
metrics = tuple(getattr(result, "metadata", {}).get(
    "requested_metrics", RESIDUE_DYNAMICS_METRICS
))
requested_metrics = set(metrics)
```

Wrap each metric family in membership checks. Rebuild `combined` and current per-residue directories before rendering so cached unrequested files cannot survive. Preserve the existing nm/Å/dual variants and four-format `_save_figure` contract.

- [ ] **Step 5: Support interaction-only publishing**

When `metrics == ()` and `analyze_interactions` is true, create a minimal selection result/manifest without scanning metric coordinates, write no numerical CSV or local-dynamics plots, run only `run_selected_residue_interactions`, and publish its outputs/status under `selected_residues/interactions`. The wrapper report must state “未请求局部动力学指标”.

- [ ] **Step 6: Run output and cache regressions**

```powershell
python -m pytest tests/test_selected_residue_metric_selection_v0601.py tests/test_residue_dynamics_v0599.py tests/test_residue_interactions_v0600.py -q
```

Expected: all pass, including partial-plot preservation and incremental-cache tests.

- [ ] **Step 7: Commit when Git is available**

```powershell
git add analysis/residue_dynamics.py analysis/residue_dynamics_plotting.py tests/test_selected_residue_metric_selection_v0601.py
git commit -m "feat: emit only requested residue analyses"
```

---

### Task 3: Pure Selected-Residue Workflow and Main Worker Stage

**Files:**
- Create: `analysis/residue_workflow.py`
- Modify: `app/gui/main_window.py:5526-5948`
- Modify: `tests/selected_residue_v0601_helpers.py`
- Create: `tests/test_selected_residue_analysis_gui_v0601.py`

**Interfaces:**
- Consumes: `ResidueDynamicsRequest`, `run_residue_dynamics`, current `prepare_vmd_session` safety/cache functions, frozen catalog/selection data.
- Produces: `SelectedResidueWorkflowRequest` and `run_selected_residue_workflow(request, *, progress, cancelled) -> dict[str, object]`; `StandaloneAnalysisWorker(..., residue_request: SelectedResidueWorkflowRequest | None)`.

- [ ] **Step 1: Add offscreen page and workflow-request test builders**

Append to `tests/selected_residue_v0601_helpers.py` after Task 1 creates the new production type:

```python
def make_analysis_page(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.gui.main_window import AnalysisPage

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    return AnalysisPage()


def make_workflow_request(tmp_path: Path, **changes):
    from analysis.residue_workflow import SelectedResidueWorkflowRequest

    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    values = dict(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
        catalog=make_catalog(),
        selected_keys=("residue:1",),
        reference=ReferenceFrameRequest(),
        topology_fingerprint=(str(topology), 3, "test-hash"),
        active_vmd_pid=None,
        active_vmd_mode=None,
        active_vmd_signature=None,
        active_vmd_manifest=None,
        active_vmd_topology_fingerprint=None,
        output_dir=tmp_path / "analysis_standalone",
        gmx="gmx",
        viewer_multimer_mode=True,
        detected_protein_chain_count=2,
        multimer_detection_source="test",
        metrics=("rmsd",),
        start_ns=10.0,
        end_ns=20.0,
        max_analysis_frames=500,
        analyze_interactions=False,
    )
    values.update(changes)
    return SelectedResidueWorkflowRequest(**values)
```

- [ ] **Step 2: Write a failing pure-workflow delegation test**

```python
from selected_residue_v0601_helpers import make_workflow_request


def test_selected_residue_workflow_forwards_metrics_and_window(tmp_path, monkeypatch):
    captured = {}
    workflow_request = make_workflow_request(tmp_path)

    def fake_session(*args, **kwargs):
        viewer = tmp_path / "viewer_full.xtc"
        viewer.write_bytes(b"viewer")
        return {"trajectory": str(viewer)}

    monkeypatch.setattr("analysis.residue_workflow.prepare_vmd_session", fake_session)
    monkeypatch.setattr(
        "analysis.residue_workflow._topology_content_fingerprint",
        lambda _path: workflow_request.topology_fingerprint,
    )

    def fake_run(request, **kwargs):
        captured["request"] = request
        return {"status": "complete", "plot_paths": []}

    monkeypatch.setattr("analysis.residue_workflow.run_residue_dynamics", fake_run)
    run_selected_residue_workflow(workflow_request)
    forwarded = captured["request"]
    assert forwarded.metrics == ("rmsd",)
    assert forwarded.start_ns == 10.0
    assert forwarded.end_ns == 20.0
    assert forwarded.max_analysis_frames == 500
```

- [ ] **Step 3: Implement the pure request and orchestration**

Move the non-Qt body currently in `ResidueDynamicsWorker.run` into `analysis/residue_workflow.py`. The frozen request carries the current topology fingerprint and active processed-VMD context so the existing “reuse matching read-only cache or refuse unsafe overwrite” behavior remains unchanged. It prepares/reuses `viewer_full.xtc`, then constructs:

```python
ResidueDynamicsRequest(
    topology=request.topology,
    trajectory=viewing_trajectory,
    catalog=request.catalog,
    selected_keys=request.selected_keys,
    reference=request.reference,
    output_dir=request.output_dir / "selected_residues",
    metrics=request.metrics,
    start_ns=request.start_ns,
    end_ns=request.end_ns,
    max_analysis_frames=request.max_analysis_frames,
    analyze_interactions=request.analyze_interactions,
)
```

Keep `ResidueDynamicsWorker` as a thin compatibility wrapper that calls this pure function and translates callbacks into Qt signals.

- [ ] **Step 4: Write worker-stage tests**

```python
from types import SimpleNamespace
from app.gui.main_window import StandaloneAnalysisWorker


def test_main_worker_skips_standard_pipeline_for_residue_only(tmp_path, monkeypatch):
    workflow_request = make_workflow_request(tmp_path)
    standard = Mock(side_effect=AssertionError("standard pipeline must not run"))
    residue = Mock(return_value={
        "status": "complete",
        "plot_paths": ["selected_residues/plots/combined/rmsd_nm.png"],
        "csv_files": ["selected_residues/data/selected_residue_timeseries.csv"],
        "warnings": [],
    })
    monkeypatch.setattr("analysis.standalone.run_standalone_analysis", standard)
    monkeypatch.setattr("analysis.residue_workflow.run_selected_residue_workflow", residue)
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(), tmp_path, [], 0.0, None, "gmx", "zh",
        180, 20, 5000, 1, False, residue_request=workflow_request,
    )
    emitted = []
    worker.finished.connect(emitted.append)
    worker.run()
    standard.assert_not_called()
    residue.assert_called_once()
    assert emitted[0]["selected_residues"]["status"] == "complete"
```

- [ ] **Step 5: Extend `StandaloneAnalysisWorker`**

Accept standard flags separately from the optional frozen residue workflow request. Run standard analysis only when the standard list is nonempty; otherwise start with an empty JSON-serializable summary. Run the residue workflow sequentially in the same worker thread, map its progress to the remaining progress range, and merge:

```python
summary["selected_residues"] = residue_summary
summary["plots"] = [*summary.get("plots", []), *residue_summary.get("plot_paths", [])]
summary["csv_files"] = [*summary.get("csv_files", []), *residue_summary.get("csv_files", [])]
summary["warnings"] = [*summary.get("warnings", []), *residue_summary.get("warnings", [])]
```

Atomically rewrite `analysis_summary.json` after the merge. A residue failure fails the requested combined run; a partial plot status remains visible in the merged summary.

- [ ] **Step 6: Run worker tests**

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_worker_lifetime_v0529.py tests/test_residue_focus_integration_v0599.py -q
```

- [ ] **Step 7: Commit when Git is available**

```powershell
git add analysis/residue_workflow.py app/gui/main_window.py tests/selected_residue_v0601_helpers.py tests/test_selected_residue_analysis_gui_v0601.py
git commit -m "feat: run residue analysis from main worker"
```

---

### Task 4: Independent Residue Selector and VMD-Only Controls

**Files:**
- Modify: `app/gui/residue_focus.py:1-525`
- Modify: `app/gui/main_window.py:6261-6415, 6990-7700`
- Modify: `tests/test_residue_focus_gui_v0599.py`
- Modify: `tests/test_residue_interactions_gui_v0600.py`
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py`

**Interfaces:**
- Consumes: existing `ResidueFocusSelection`, catalog parsing, VMD `FocusGroup`/`ResidueFocusRequest`.
- Produces: `ResidueFocusPanel.snapshot(focus_mode: str = "context")`; main-window `vmd_residue_mode`, `apply_residue_to_vmd_button`, and `open_residue_vmd_button`.

- [ ] **Step 1: Write layout and ownership tests**

```python
from selected_residue_v0601_helpers import make_analysis_page, make_catalog


def test_residue_selector_is_not_a_child_of_vmd_group(monkeypatch):
    page = make_analysis_page(monkeypatch)
    assert page.isAncestorOf(page.residue_focus_panel)
    assert not page.vmd_group.isAncestorOf(page.residue_focus_panel)
    assert not hasattr(page.residue_focus_panel, "analyze_button")
    page.deleteLater()


def test_vmd_buttons_share_selector_snapshot(monkeypatch):
    page = make_analysis_page(monkeypatch)
    catalog = make_catalog()
    page.residue_focus_panel.set_catalog(catalog)
    page.residue_focus_panel.set_checked_keys(("residue:0",))
    snapshot = page._selected_residue_snapshot_for_vmd()
    assert tuple(entry.key for entry in snapshot.entries) == ("residue:0",)
    assert snapshot.focus.mode == "context"
    page.deleteLater()
```

- [ ] **Step 2: Refactor the selection widget**

Remove its `applyRequested`, `openRequested`, and `analyzeRequested` signals, `focus_mode` combo, three action buttons, and VMD-specific live status. Keep the searchable TPR catalog, manual/table union, reference controls, interaction checkbox, validation, and busy state. Accept the VMD mode as a `snapshot` argument and build the immutable `ResidueFocusRequest` from the same selected entries.

- [ ] **Step 3: Rebuild main-window layout**

Store `self.vmd_group = vmd_group` for ownership tests. In the VMD form create the display-mode combo and two VMD residue buttons. Add `ProjectPage._section("3. 选择氨基酸")` and `self.residue_focus_panel` after `analysis_checks_group`; renumber “时间范围与输出” to section 4. Connect VMD buttons to page methods that capture `self.residue_focus_panel.snapshot(self.vmd_residue_mode.currentData())` at click time.

- [ ] **Step 4: Separate status destinations**

Add `self.vmd_residue_status` inside VMD and keep `self.residue_analysis_status` in the residue section. Route VMD revision/ack/session messages only to the former and analysis progress/completion/failure messages only to the latter.

- [ ] **Step 5: Run Qt layout and legacy focus tests**

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_residue_focus_gui_v0599.py tests/test_residue_interactions_gui_v0600.py tests/test_qt_analysis_layout_v0535.py -q
```

Expected: no clipping at narrow/wide widths, one shared selection, no analysis button inside the selector.

- [ ] **Step 6: Commit when Git is available**

```powershell
git add app/gui/residue_focus.py app/gui/main_window.py tests/test_residue_focus_gui_v0599.py tests/test_residue_interactions_gui_v0600.py tests/test_selected_residue_analysis_gui_v0601.py
git commit -m "feat: separate residue selection from VMD"
```

---

### Task 5: Four Main Checkboxes, Validation, and Direct Plot Access

**Files:**
- Modify: `app/gui/main_window.py:5451-5473, 6365-6545, 6809-6815, 7770-8845`
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py`

**Interfaces:**
- Consumes: Task 3 `SelectedResidueWorkflowRequest`, Task 4 selector snapshot.
- Produces: `SELECTED_RESIDUE_ANALYSIS_FLAGS: dict[str, str]`, `_selected_residue_metrics()`, `_selected_residue_workflow_request(checked_flags, output_dir)`, `_open_selected_residue_plots()`, and enabled `open_selected_residue_plots_button`.

- [ ] **Step 1: Write default/preset/validation tests**

```python
SELECTED_FLAGS = (
    "selected_residue_rmsd",
    "selected_residue_rmsf",
    "selected_residue_com",
    "selected_residue_dihedrals",
)


def test_selected_residue_flags_are_visible_independent_and_default_off(monkeypatch):
    page = make_analysis_page(monkeypatch)
    assert all(flag in page._checks for flag in SELECTED_FLAGS)
    assert all(not page._checks[flag].isChecked() for flag in SELECTED_FLAGS)
    page.deleteLater()


@pytest.mark.parametrize("preset", ("quick", "standard_paper", "enzyme", "protein_ligand", "protein_stability", "all"))
def test_presets_never_enable_selected_residue_flags(monkeypatch, preset):
    page = make_analysis_page(monkeypatch)
    page._apply_preset(preset)
    assert all(not page._checks[flag].isChecked() for flag in SELECTED_FLAGS)
    page.deleteLater()


def test_residue_metric_without_residue_is_blocked(tmp_path, monkeypatch):
    page = make_analysis_page(monkeypatch)
    page._checks["selected_residue_rmsd"].setChecked(True)
    with pytest.raises(ValueError, match="请选择 1–50 个蛋白残基"):
        page._selected_residue_workflow_request(
            page._selected_flags(), tmp_path / "analysis_standalone"
        )
    page.deleteLater()
```

- [ ] **Step 2: Add labels and keep presets default-off**

Add the four labels to `ANALYSIS_LABELS`, but do not add them to `analysis.standalone.ALL_ANALYSES` or `PRESETS`. `_apply_preset` naturally leaves them false because the standard presets do not contain these GUI-only orchestration flags. Add a regression assertion that applying `all` after manually checking one turns it off.

- [ ] **Step 3: Validate and split the main selection**

In `_run`, split checked flags using:

```python
SELECTED_RESIDUE_ANALYSIS_FLAGS = {
    "selected_residue_rmsd": "rmsd",
    "selected_residue_rmsf": "rmsf",
    "selected_residue_com": "com_displacement",
    "selected_residue_dihedrals": "dihedrals",
}
```

Freeze the selector snapshot before creating the worker. If local metrics or interactions are requested, enforce catalog validity, 1–50 selected entries, and two entries for interactions. Pass only standard flags to the normal standalone selection and pass the local metric tuple through `SelectedResidueWorkflowRequest`. Permit a run with no standard flags when local metrics/interactions are selected.

- [ ] **Step 4: Add the direct plots button**

Create `self.open_selected_residue_plots_button = QPushButton("打开所选氨基酸图")`, disabled initially. `_open_selected_residue_plots` resolves only `<output>/selected_residues/plots`, verifies it is a directory containing at least one of `.png/.svg/.pdf/.tiff`, then calls `QDesktopServices.openUrl(QUrl.fromLocalFile(...))`.

In `_on_done`, inspect `summary["selected_residues"]`, log the plot count and absolute directory, enable the button only when at least one listed plot exists, and state “数值完成、图表部分失败” when status is `numeric_complete_plots_partial`.

- [ ] **Step 5: Run GUI orchestration tests**

```powershell
python -m pytest tests/test_selected_residue_analysis_gui_v0601.py tests/test_analysis_worker_lifetime_v0529.py tests/test_qt_analysis_layout_v0535.py -q
```

- [ ] **Step 6: Commit when Git is available**

```powershell
git add app/gui/main_window.py tests/test_selected_residue_analysis_gui_v0601.py
git commit -m "feat: expose selected-residue analyses and figures"
```

---

### Task 6: Regression, Real-Trajectory Acceptance, and v0.6.01 Package

**Files:**
- Create: `tests/test_release_v0601.py`
- Modify: `version.py`
- Modify: `app/__init__.py`
- Modify: `pyproject.toml`
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip`
- Output: `dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip.sha256`

**Interfaces:**
- Consumes: all completed feature interfaces.
- Produces: tested source archive with SHA-256 evidence and a real-data manifest whose listed plots exist.

- [ ] **Step 1: Add release identity test**

```python
def test_v0601_release_identity():
    import version
    assert version.__version__ == "0.6.01"
    assert 'version = "0.6.01"' in Path("pyproject.toml").read_text(encoding="utf-8")
    assert "selected_residue_rmsd" in Path("app/gui/main_window.py").read_text(encoding="utf-8")
```

- [ ] **Step 2: Run the complete relevant suite**

```powershell
python -m pytest tests/test_selected_residue_metric_selection_v0601.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_residue_dynamics_v0599.py tests/test_residue_focus_gui_v0599.py tests/test_residue_focus_integration_v0599.py tests/test_residue_interactions_v0600.py tests/test_residue_interactions_gui_v0600.py tests/test_residue_interactions_integration_v0600.py tests/test_vmd_residue_focus_v0599.py tests/test_vmd_multimer_gui_v0598.py tests/test_qt_analysis_layout_v0535.py tests/test_analysis_worker_lifetime_v0529.py -q
```

Expected: zero failures, crashes, or unhandled Qt-thread warnings.

- [ ] **Step 3: Run real-data metric isolation**

Use the existing approved dimer `md.tpr` and valid trajectory. Select one residue from each chain and run RMSD only. Verify with PowerShell data reads:

```powershell
$root = 'F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md\analysis_standalone\selected_residues'
$manifest = Get-Content -LiteralPath "$root\selection_manifest.json" -Raw | ConvertFrom-Json
$manifest.requested_metrics
$manifest.plot_paths | ForEach-Object { Test-Path -LiteralPath $_ }
Get-ChildItem -LiteralPath "$root\plots" -Recurse -File
```

Expected: `requested_metrics` is only `rmsd`; every `plot_paths` entry exists; RMSD has 12 combined files and 12 files per selected residue; there are no RMSF, COM, or angle files.

- [ ] **Step 4: Run incremental RMSF acceptance**

Enable RMSF in addition to RMSD and rerun. Expected: the manifest lists `rmsd` and `rmsf`, RMSF creates nm/Å/dual figures in four formats, selected residue keys remain exactly the two user selections, and the GUI button opens `selected_residues/plots`.

- [ ] **Step 5: Bump version and build the final source archive**

Set `version.py`, the fallback in `app/__init__.py`, and `pyproject.toml` to `0.6.01`. Build into a clean final directory:

```powershell
python packaging/build_release_archives.py --help
python packaging/build_release_archives.py
```

Copy only the verified v0.6.01 source archive into `dist/final_v0601`, compute SHA-256 with `Get-FileHash`, and ensure the archive excludes `.analysis_cache`, `analysis_standalone`, test result directories, `__pycache__`, `.pyc`, prior `dist` archives, and original simulation files.

- [ ] **Step 6: Verify the archive in a fresh extraction directory**

```powershell
python -m zipfile -e dist/final_v0601/AutoGMX-Source-v0.6.01-final.zip dist/final_v0601/verify
python -m pytest dist/final_v0601/verify/AutoGMX-Source-v0.6.01/tests/test_release_v0601.py -q
```

Open the extracted GUI in the existing simulator/remote desktop and visually confirm that the four checkboxes are visible, all are initially unchecked, the residue list is outside VMD, and the direct plot button appears.

- [ ] **Step 7: Commit when Git is available**

```powershell
git add version.py app/__init__.py pyproject.toml tests/test_release_v0601.py
git commit -m "release: package AutoGMX 0.6.01"
```

Do not add generated archives to Git unless the project explicitly tracks release binaries.

---

## Plan Self-Review Result

- Spec coverage: all four default-off independent flags, explicit-residue-only computation, list/VMD separation, shared VMD selection, metric filtering, nm/Å/dual figures, four formats, interaction-only execution, main time/frame controls, direct plot access, error states, real-data verification, and final packaging have assigned tasks.
- Placeholder scan: no TBD/TODO/deferred implementation phrases remain; every task contains an executable test, implementation contract, verification command, and conditional commit command.
- Type consistency: `selected_residue_com` maps only to canonical `com_displacement`; `metrics` is a canonical tuple throughout request, workflow, plotting, manifest, and GUI; the main worker accepts `SelectedResidueWorkflowRequest | None`; output lookup consistently uses `<analysis_output>/selected_residues/plots`.
