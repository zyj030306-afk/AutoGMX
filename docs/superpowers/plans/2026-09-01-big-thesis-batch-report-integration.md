# Big-Thesis Batch Report Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every selected analysis combination own, open, and report its validated big-thesis RMSD/RMSF figures while keeping the batch summary lightweight and link-only.

**Architecture:** Add a Qt-free adapter that converts a validated `big_thesis_plot_manifest.json` summary into scientific-report figure records. Run final report generation only after the big-thesis stage, then freeze each batch item's big-thesis result beside its report path so GUI actions resolve the currently selected combination instead of the shared batch root. Extend the batch summary with safe relative status and links; do not copy images or rerun GROMACS.

**Tech Stack:** Python 3.12, PySide6, Matplotlib, pathlib, JSON, pytest, AutoGMX standalone analysis and release archive builder.

## Global Constraints

- Baseline is AutoGMX `0.6.04`; the completed fix must release as `0.6.05`.
- Do not change RMSD, RMSF, Rg, PBC, multimer, selected-residue, or GROMACS numerical calculations.
- Do not rerun GROMACS to create big-thesis report records.
- Do not copy big-thesis figures into the batch root.
- Embed big-thesis figures in each combination's HTML, Markdown, and PDF report.
- The batch summary displays status, count, and links only; it contains no embedded combination images.
- Resolve “打开大论文图” from the currently selected complete combination.
- Accept only manifest-listed, real `.png`, `.tiff`, `.pdf`, and `.svg` files below that combination's `big_thesis_plots` directory.
- Preserve original TPR, XTC, GRO, EDR, PDB, old releases, and previous validation results.
- Keep multi-primary-ligand support out of this release.
- The current source snapshot has no valid Git metadata. Do not initialize a repository without user authorization. Each commit step records the intended checkpoint; run the command only if valid Git metadata becomes available.

---

## File Structure

- Create `analysis/big_thesis_reporting.py`: validate one combination's manifest-listed figures and build report records without Qt.
- Create `tests/test_big_thesis_reporting_v0605.py`: adapter path-safety, format grouping, metadata, and partial/failed contracts.
- Modify `analysis/scientific_report.py`: render a distinct big-thesis section and download links in Markdown/HTML/PDF.
- Modify `app/gui/main_window.py`: finalize reports after big-thesis rendering and keep per-dataset big-thesis GUI state.
- Modify `analysis/batch_analysis.py`: add link-only big-thesis status/count/links to machine and HTML batch summaries.
- Modify `tests/test_scientific_report_v0524.py`: big-thesis report section and companion-format link regressions.
- Modify `tests/test_big_thesis_workflow_v0601.py`: worker order, no-extra-GROMACS, final report, and failure behavior.
- Modify `tests/test_big_thesis_gui_v0601.py`: selected-combination button and path isolation regressions.
- Modify `tests/test_analysis_batch_v0601.py`: batch summary status/link/no-image and path-safety regressions.
- Create `tests/test_release_v0605.py`: synchronized version and source-archive inventory contract.
- Modify `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, and `packaging/installer.nsi`: synchronize `0.6.05`.
- Modify `packaging/build_release_archives.py`: include 0.6.05 evidence files.
- Create `MODIFIED_FILES_V0605.md` and `PYTHON_TEST_REPORT_V0605.md`: release scope and verified test/remote evidence.

---

### Task 1: Convert a Big-Thesis Manifest into Safe Report Records

**Files:**
- Create: `analysis/big_thesis_reporting.py`
- Create: `tests/test_big_thesis_reporting_v0605.py`

**Interfaces:**
- Consumes: `output_dir: Path` and the nested `summary["big_thesis_plots"]: Mapping[str, object]` returned by `run_big_thesis_plots`.
- Produces: `BigThesisReportBundle(records, plot_paths, warnings, status)` and `build_big_thesis_report_bundle(output_dir, big_summary) -> BigThesisReportBundle`.
- Later tasks consume `bundle.records` as additional `generate_scientific_report(..., figure_records=...)` entries and use `bundle.plot_paths` for verified GUI/batch counts.

- [ ] **Step 1: Write the failing safe-grouping tests**

Create `tests/test_big_thesis_reporting_v0605.py` with fixtures that write one source XVG and four same-stem output formats:

```python
from pathlib import Path

from analysis.big_thesis_reporting import build_big_thesis_report_bundle


def _summary(paths, *, status="complete", point_records=()):
    return {
        "status": status,
        "plot_paths": list(paths),
        "point_records": list(point_records),
        "warnings": [],
        "failed_outputs": [],
    }


def test_groups_four_formats_into_one_report_record(tmp_path: Path) -> None:
    source = tmp_path / "analysis" / "rmsd" / "backbone.xvg"
    source.parent.mkdir(parents=True)
    source.write_text('0 0.1\n1 0.2\n', encoding="utf-8")
    base = tmp_path / "big_thesis_plots/standard/rmsd/angstrom/backbone"
    base.parent.mkdir(parents=True)
    paths = []
    for suffix in (".png", ".tiff", ".pdf", ".svg"):
        path = base.with_suffix(suffix)
        path.write_bytes(suffix.encode())
        paths.append(path.relative_to(tmp_path).as_posix())

    bundle = build_big_thesis_report_bundle(
        tmp_path,
        _summary(
            paths,
            point_records=({
                "source": str(source),
                "metric": "rmsd",
                "unit": "angstrom",
                "source_point_count": 2,
                "rendered_point_count": 2,
                "sampling_method": "all_points",
            },),
        ),
    )

    assert bundle.status == "complete"
    assert len(bundle.records) == 1
    record = bundle.records[0]
    assert Path(record["files"][0]).suffix == ".png"
    assert {Path(item).suffix for item in record["download_files"]} == {
        ".tiff", ".pdf", ".svg",
    }
    assert record["report_group"] == "big_thesis"
    assert record["big_thesis_metadata"]["sampling_method"] == "all_points"
```

Add a second test that lists `big_thesis_plots/../outside.png`, a missing file, and a valid PNG. Assert only the valid contained PNG appears and both invalid entries produce compact warnings.

- [ ] **Step 2: Run the adapter tests and verify the import failure**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_reporting_v0605.py -q -p no:cacheprovider
```

Expected: collection fails with `ModuleNotFoundError: analysis.big_thesis_reporting`.

- [ ] **Step 3: Implement the immutable adapter contract**

Create `analysis/big_thesis_reporting.py` with the exact public surface:

```python
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


ALLOWED_BIG_THESIS_SUFFIXES = (".png", ".tiff", ".pdf", ".svg")


@dataclass(frozen=True)
class BigThesisReportBundle:
    records: tuple[dict[str, object], ...]
    plot_paths: tuple[Path, ...]
    warnings: tuple[str, ...]
    status: str


def build_big_thesis_report_bundle(
    output_dir: Path,
    big_summary: Mapping[str, object],
) -> BigThesisReportBundle:
    ...
```

Implementation rules:

1. Resolve `output_dir` and fixed `root = output_dir / "big_thesis_plots"`.
2. Iterate only `big_summary["plot_paths"]`; never call `rglob`.
3. Resolve relative paths against `output_dir` and reject paths outside `root`, missing files, links/reparse components, and disallowed suffixes.
4. Group files by `path.with_suffix("")`; require a PNG before creating a report record.
5. Infer `metric` and `unit` from validated path components (`rmsd|rmsf`, `angstrom|nm`).
6. Match point evidence by metric, unit, and source stem when available.
7. Put the PNG first in `files`, non-PNG siblings in `download_files`, and set `report_group="big_thesis"`.
8. Copy `status` only from `complete|partial|failed`; normalize unknown values to `failed` and add a warning.

Use a record shape that later report code can consume directly:

```python
{
    "source": str(source_path) if source_path else "",
    "kind": metric,
    "title": f"Big-thesis {metric.upper()} ({unit_label})",
    "files": [str(png_path)],
    "download_files": [str(path) for path in companion_paths],
    "report_group": "big_thesis",
    "big_thesis_metadata": {
        "metric": metric,
        "unit": unit,
        "source_point_count": source_count,
        "rendered_point_count": rendered_count,
        "sampling_method": sampling_method,
    },
}
```

- [ ] **Step 4: Add partial/failed and multiple-source tests**

Add tests asserting:

- `partial` preserves the valid record and warnings.
- `failed` with no PNG returns zero records and does not create a fake path.
- two different PNG stems create two records even when metric/unit match.
- absolute paths inside the combination are accepted; absolute paths outside are rejected.
- only manifest-listed files are returned even if extra files exist beside them.

- [ ] **Step 5: Run the adapter suite**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_reporting_v0605.py -q -p no:cacheprovider
```

Expected: all tests pass.

- [ ] **Step 6: Record the Task 1 checkpoint**

If a valid Git repository is available:

```powershell
git add analysis/big_thesis_reporting.py tests/test_big_thesis_reporting_v0605.py
git commit -m "feat: adapt big thesis manifests for reports"
```

Otherwise record the changed-file list in `MODIFIED_FILES_V0605.md` during Task 6 and continue without initializing Git.

---

### Task 2: Render a Distinct Big-Thesis Section in Combination Reports

**Files:**
- Modify: `analysis/scientific_report.py:1842-2242`
- Modify: `tests/test_scientific_report_v0524.py`

**Interfaces:**
- Consumes: figure records from Task 1 with `report_group == "big_thesis"`, `download_files`, and `big_thesis_metadata`.
- Produces: HTML/Markdown/PDF reports that embed validated PNG previews and link the companion TIFF/PDF/SVG files.

- [ ] **Step 1: Write failing report-section tests**

Append a test to `tests/test_scientific_report_v0524.py` that creates a minimal ordinary PNG record and one big-thesis record, calls `generate_scientific_report`, and asserts:

```python
markdown = Path(result["markdown"]).read_text(encoding="utf-8")
html = Path(result["html"]).read_text(encoding="utf-8")
assert "## 5. 大论文图" in markdown
assert "该图为展示版，不改变原始 RMSD/RMSF 数值" in markdown
assert ".pdf" in markdown and ".svg" in markdown and ".tiff" in markdown
assert "Big-thesis RMSD (Å)" in html
assert "<img" in html
assert Path(result["pdf"]).is_file()
```

Add a no-big-thesis test asserting legacy reports retain `## 5. 构象盆地与代表结构` and do not contain the new section.

- [ ] **Step 2: Run the focused report tests and verify failure**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_scientific_report_v0524.py -q -p no:cacheprovider
```

Expected: the new section/link assertions fail while existing report tests still pass.

- [ ] **Step 3: Split records by report group without changing analysis semantics**

Inside `generate_scientific_report`, retain one `analyses` entry per record, then derive:

```python
ordinary_entries = [
    (record, analysis)
    for record, analysis in zip(figure_records, analyses)
    if record.get("report_group") != "big_thesis"
]
big_thesis_entries = [
    (record, analysis)
    for record, analysis in zip(figure_records, analyses)
    if record.get("report_group") == "big_thesis"
]
```

Extract the existing per-record Markdown append block into a private helper:

```python
def _append_report_figure(
    lines: list[str],
    report_dir: Path,
    index: int,
    record: Mapping[str, Any],
    analysis: Mapping[str, Any],
    *,
    big_thesis: bool = False,
) -> bool:
    """Append one real PNG figure and return whether it was emitted."""
```

The helper must preserve all existing statistics and caution text. When `big_thesis=True`, append:

```python
metadata = _mapping(record.get("big_thesis_metadata"))
lines.extend([
    "- 该图为展示版，不改变原始 RMSD/RMSF 数值。",
    f"- 原始有效点：{metadata.get('source_point_count', '未记录')}。",
    f"- 实际绘制点：{metadata.get('rendered_point_count', '未记录')}。",
    f"- 取点方法：{metadata.get('sampling_method', '未记录')}。",
])
```

For each real path in `download_files`, add a report-relative link labelled `PDF`、`SVG` or `TIFF`. Reject missing or outside-root links rather than emitting them.

- [ ] **Step 4: Add the conditional section and stable numbering**

Render ordinary entries under `## 4. 图文结果`. When `big_thesis_entries` is non-empty, append `## 5. 大论文图`, render them, and number later sections 6–9. When empty, retain existing later section numbers 5–8.

Keep PDF input as the full `figure_records`/`analyses` sequence so `_write_pdf` embeds the same PNGs. Do not add companion vector files to PDF pages.

- [ ] **Step 5: Run report tests and verify legacy compatibility**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_scientific_report_v0524.py tests/test_big_thesis_reporting_v0605.py -q -p no:cacheprovider
```

Expected: all tests pass; no existing report title or capability-table assertion changes.

- [ ] **Step 6: Record the Task 2 checkpoint**

If Git is available:

```powershell
git add analysis/scientific_report.py tests/test_scientific_report_v0524.py
git commit -m "feat: embed big thesis figures in combination reports"
```

Otherwise defer the file inventory to `MODIFIED_FILES_V0605.md`.

---

### Task 3: Generate the Final Combination Report after Big-Thesis Rendering

**Files:**
- Modify: `app/gui/main_window.py:5663-6152`
- Modify: `tests/test_big_thesis_workflow_v0601.py`

**Interfaces:**
- Consumes: `build_big_thesis_report_bundle` from Task 1 and `generate_scientific_report` from Task 2.
- Produces: `_finalize_combined_analysis_report(output_dir, summary, language) -> dict[str, object]`, called by `StandaloneAnalysisWorker` after optional residue and big-thesis stages.

- [ ] **Step 1: Write failing finalization tests**

Add a pure helper test that supplies a summary with one ordinary record and one valid big-thesis manifest. Monkeypatch `generate_scientific_report` and assert it receives both records and returns the replacement `summary["report"]`.

Add a worker-order test using an event list:

```python
events = []
monkeypatch.setattr(
    "analysis.big_thesis_plotting.run_big_thesis_plots",
    lambda *_a, **_k: events.append("big") or big_summary,
)
monkeypatch.setattr(
    "app.gui.main_window._finalize_combined_analysis_report",
    lambda *_a, **_k: events.append("report") or final_summary,
)
worker.run()
assert events[-2:] == ["big", "report"]
```

Also assert the standard GROMACS runner mock receives the same number of commands as before.

- [ ] **Step 2: Run workflow tests and verify failure**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_workflow_v0601.py -q -p no:cacheprovider
```

Expected: new helper/order tests fail because final report generation is still inside the standard stage.

- [ ] **Step 3: Implement `_finalize_combined_analysis_report` outside Qt classes**

Add a module-level helper near `_write_analysis_summary_atomic`:

```python
def _finalize_combined_analysis_report(
    output_dir: Path,
    summary: dict[str, object],
    language: str,
) -> dict[str, object]:
    from analysis.big_thesis_reporting import build_big_thesis_report_bundle
    from analysis.scientific_report import generate_scientific_report

    final = dict(_json_safe_analysis_value(summary))
    records = list(_analysis_summary_items(final, "figure_records"))
    nested = final.get("big_thesis_plots")
    if isinstance(nested, dict):
        bundle = build_big_thesis_report_bundle(output_dir, nested)
        records.extend(bundle.records)
        final["big_thesis_report_plot_count"] = len(bundle.records)
        final["warnings"] = [
            *_analysis_summary_items(final, "warnings"),
            *bundle.warnings,
        ]
    report = generate_scientific_report(
        output_dir,
        final.get("inputs", {}),
        tuple(final.get("selected_analyses", ())),
        final,
        records,
        basins=final.get("free_energy_basins"),
        language=language,
    )
    final["figure_records"] = records
    final["report"] = report
    return final
```

Validate mappings/sequences before passing them; never trust arbitrary string iteration as a record list.

- [ ] **Step 4: Move final report invocation to the worker tail**

After residue and big-thesis summaries are merged, call the helper when `has_big_thesis` or `removed_previous_big_thesis` is true. Then atomically write `analysis_summary.json` using the updated report paths.

Do not remove the standard analysis's early report until final generation succeeds. If final generation raises, let the worker fail with its existing early report and generated figures preserved for diagnosis.

- [ ] **Step 5: Add partial/failed report tests**

Add tests for:

- `partial`: successful PNG appears in final records and failure warnings survive.
- `failed`: final report is still regenerated with zero big-thesis image records and a failure warning.
- final report exception: worker emits `failed`, leaves early report file untouched, and does not claim completion.
- cache hit: final report rebuild occurs, but `run_big_thesis_plots` reports `cache_hit=True` and no standard numerical command is repeated.

- [ ] **Step 6: Run workflow and report suites**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest `
  tests/test_big_thesis_workflow_v0601.py `
  tests/test_big_thesis_reporting_v0605.py `
  tests/test_scientific_report_v0524.py `
  -q -p no:cacheprovider
```

Expected: all tests pass.

- [ ] **Step 7: Record the Task 3 checkpoint**

If Git is available:

```powershell
git add app/gui/main_window.py tests/test_big_thesis_workflow_v0601.py
git commit -m "fix: finalize reports after big thesis rendering"
```

Otherwise defer the inventory to Task 6.

---

### Task 4: Add Link-Only Big-Thesis Status to Batch Summaries

**Files:**
- Modify: `analysis/batch_analysis.py:113-267`
- Modify: `tests/test_analysis_batch_v0601.py`

**Interfaces:**
- Consumes batch `item_details` fields: `big_thesis_status`, `big_thesis_plot_count`, `big_thesis_manifest`, `big_thesis_directory`, and `report_html`.
- Produces movable JSON and HTML batch summaries with safe relative links and no `<img>` tags.

- [ ] **Step 1: Write failing batch summary tests**

Extend `test_html_report_matches_json_and_uses_relative_report_links` with a real contained manifest/directory and details:

```python
details["one"].update({
    "big_thesis_status": "complete",
    "big_thesis_plot_count": 8,
    "big_thesis_manifest": str(manifest),
    "big_thesis_directory": str(manifest.parent),
})
```

Assert JSON fields are preserved, HTML contains `complete`, `8`, relative links to the combination report and manifest/directory, and `"<img" not in html.lower()`.

Add traversal/symlink tests asserting outside or linked manifests do not produce anchors.

- [ ] **Step 2: Run batch tests and verify new assertions fail**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_analysis_batch_v0601.py -q -p no:cacheprovider
```

Expected: status/count/link assertions fail because the HTML has only the existing report column.

- [ ] **Step 3: Implement contained big-thesis links**

Add a private formatter that accepts `root_path`, `record.output_dir`, and item details, validates contained regular files/directories without following links, and returns escaped status/count/link HTML:

```python
def _format_big_thesis_details(
    root: Path,
    item_output: Path,
    details: Mapping[str, object],
) -> str:
    status = str(details.get("big_thesis_status") or "not_requested")
    count = max(0, int(details.get("big_thesis_plot_count") or 0))
    # Emit only root-relative, URL-quoted links validated below item_output.
```

Add a `大论文图` table column after `图文报告`. Display status and count even when links are invalid, but omit unsafe anchors. Do not emit any `<img>` tag.

- [ ] **Step 4: Preserve the machine summary contract**

Keep `schema_version == 1` because item details are already extensible. Confirm `_json_safe` produces only relative-safe display values in the HTML and does not leak the absolute total output root.

- [ ] **Step 5: Run batch tests**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_analysis_batch_v0601.py -q -p no:cacheprovider
```

Expected: all tests pass, including injection, symlink, junction, and movable-link regressions.

- [ ] **Step 6: Record the Task 4 checkpoint**

If Git is available:

```powershell
git add analysis/batch_analysis.py tests/test_analysis_batch_v0601.py
git commit -m "feat: link big thesis results from batch reports"
```

Otherwise defer the inventory to Task 6.

---

### Task 5: Make Big-Thesis GUI Actions Follow the Selected Combination

**Files:**
- Modify: `app/gui/main_window.py:6612-7555, 10035-10325, 10752-10883, 11009-11065`
- Modify: `tests/test_big_thesis_gui_v0601.py`
- Modify: `tests/test_selected_residue_analysis_gui_v0601.py` only if its test doubles require the new label/result registries.

**Interfaces:**
- Consumes each finished batch payload's `big_thesis_plots` summary and the `AnalysisBatchJob.output_dir` frozen for that dataset.
- Produces `_dataset_big_thesis_results`, `_completed_dataset_big_thesis_results`, `_current_big_thesis_context()`, and selection-aware button/status updates.

- [ ] **Step 1: Write the two-combination regression that reproduces the real bug**

In `tests/test_big_thesis_gui_v0601.py`, create two frozen jobs and two output trees. Give dataset one a valid manifest-listed PNG and dataset two no big-thesis request. After simulating `_finalize_batch`, set the dataset panel current ID to one and assert:

```python
assert page._output_dir == total_root
page._update_batch_report_buttons()
assert page.open_big_thesis_plots_button.isEnabled()
page._open_big_thesis_plots()
assert Path(opened[-1]).resolve() == (
    total_root / "01_one" / "big_thesis_plots"
).resolve()
```

Switch to dataset two and assert the button disables and the status text is `未请求大论文图` rather than inheriting dataset one's state.

- [ ] **Step 2: Run GUI tests and verify the batch-root failure**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_big_thesis_gui_v0601.py -q -p no:cacheprovider
```

Expected: dataset one cannot open after `_output_dir` becomes the total root.

- [ ] **Step 3: Add per-dataset result registries**

Initialize and clear these alongside existing report registries:

```python
self._dataset_big_thesis_results: dict[str, dict[str, object]] = {}
self._completed_dataset_big_thesis_results = MappingProxyType({})
```

On `_on_batch_item_done`, freeze a JSON-safe copy of `payload["big_thesis_plots"]` and populate item details using Task 1 validation against `job.output_dir`:

```python
details.update({
    "big_thesis_status": bundle.status,
    "big_thesis_plot_count": len(bundle.plot_paths),
    "big_thesis_manifest": nested.get("manifest"),
    "big_thesis_directory": str(job.output_dir / "big_thesis_plots"),
})
```

During `_finalize_batch`, freeze the mapping with `MappingProxyType(dict(...))` before clearing active maps.

- [ ] **Step 4: Resolve an explicit current context**

Add:

```python
def _current_big_thesis_context(
    self,
) -> tuple[Path, dict[str, object]] | None:
    dataset_id = self.dataset_panel.current_dataset_id()
    jobs = (
        self._batch_jobs_by_id
        if self._batch_active
        else self._completed_batch_jobs_by_id
    )
    results = (
        self._dataset_big_thesis_results
        if self._batch_active
        else self._completed_dataset_big_thesis_results
    )
    job = jobs.get(dataset_id or "")
    nested = results.get(dataset_id or "")
    if job is not None and isinstance(nested, dict):
        return job.output_dir, nested
    if not self._batch_active and not self._completed_batch_jobs_by_id:
        output = getattr(self, "_output_dir", None)
        summary = getattr(self, "_big_thesis_summary", None)
        if output is not None and isinstance(summary, dict):
            return Path(output), summary
    return None
```

Refactor `_big_thesis_plots_dir` and `_existing_big_thesis_plots` to take explicit `output_dir` and summary arguments. `_open_big_thesis_plots` must call `_current_big_thesis_context` and never fall back from a completed batch to the total root.

- [ ] **Step 5: Add and update visible status**

Create `self.big_thesis_result_status = QLabel("尚未生成大论文图。")`, use object name `Hint`, and place it below the run-button grid. Extend `_update_batch_report_buttons` so row changes update:

- `大论文图完成；已验证 N 个文件。`
- `大论文图部分失败；已验证 N 个文件。`
- `大论文图生成失败。`
- `未请求大论文图。`

Call this updater after `_set_current_dataset`, `_on_batch_item_done`, `_finalize_batch`, `_install_dataset_discovery`, and `_clear_dataset_state`.

- [ ] **Step 6: Add current-combination isolation tests**

Test all of the following:

- two successful datasets open different directories after row switches;
- a missing manifest disables only its dataset;
- a traversal path cannot enable the button;
- the total root containing a stray `big_thesis_plots` directory is ignored;
- the existing non-batch direct-run test still opens `<output>/big_thesis_plots`.

- [ ] **Step 7: Run GUI, dataset, and thread-affinity tests**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest `
  tests/test_big_thesis_gui_v0601.py `
  tests/test_selected_residue_analysis_gui_v0601.py `
  tests/test_analysis_batch_thread_affinity_v0604.py `
  tests/test_qt_analysis_layout_v0535.py `
  -q --basetemp=.pytest-v0605-gui -p no:cacheprovider
```

Expected: all tests pass; no Qt cross-thread callback or layout regression.

- [ ] **Step 8: Record the Task 5 checkpoint**

If Git is available:

```powershell
git add app/gui/main_window.py tests/test_big_thesis_gui_v0601.py tests/test_selected_residue_analysis_gui_v0601.py
git commit -m "fix: open big thesis plots for selected batch item"
```

Otherwise defer the inventory to Task 6.

---

### Task 6: Release 0.6.05, Package, and Perform Real Remote Acceptance

**Files:**
- Create: `tests/test_release_v0605.py`
- Create: `MODIFIED_FILES_V0605.md`
- Create: `PYTHON_TEST_REPORT_V0605.md`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py`

**Interfaces:**
- Consumes all passing feature and regression tests from Tasks 1–5.
- Produces synchronized version `0.6.05`, a self-verifying source ZIP, SHA256 sidecar, and UU-remote acceptance evidence.

- [ ] **Step 1: Write the failing release contract**

Copy the structure of `tests/test_release_v0604.py` into `tests/test_release_v0605.py`. Require:

```python
assert current == "0.6.05"
RELEASE_RECORDS = {
    "MODIFIED_FILES_V0605.md",
    "PYTHON_TEST_REPORT_V0605.md",
}
```

Also assert these files are discoverable in `archives.source_paths()`:

- `analysis/big_thesis_reporting.py`
- `tests/test_big_thesis_reporting_v0605.py`
- `tests/test_release_v0605.py`
- the approved design and implementation plan.

- [ ] **Step 2: Run the release test and verify the version failure**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_release_v0605.py -q -p no:cacheprovider
```

Expected: failure because the active version remains `0.6.04` and evidence files are absent.

- [ ] **Step 3: Synchronize version declarations**

Change only the active version fields to `0.6.05` in:

```text
version.py
pyproject.toml
app/__init__.py
workflow/__init__.py
packaging/installer.iss
packaging/installer.nsi
```

Do not rewrite historical 0.6.04 test records or package names.

- [ ] **Step 4: Add release inventory and evidence skeletons**

Add `MODIFIED_FILES_V0605.md` with sections for report adapter, final report order, batch summary, selected-combination GUI, version identity, and scientific non-change boundary.

Add `PYTHON_TEST_REPORT_V0605.md` with the exact commands below and initially record only results already executed. After every subsequent run, replace the corresponding entry with its actual pass/fail/skip count and wall time; do not claim unexecuted results.

Add both evidence filenames to `SOURCE_FILES` in `packaging/build_release_archives.py` under a 0.6.05 comment.

- [ ] **Step 5: Run compile and targeted suites**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m py_compile `
  analysis\big_thesis_reporting.py `
  analysis\scientific_report.py `
  analysis\batch_analysis.py `
  app\gui\main_window.py

.\.test-venv\Scripts\python.exe -m pytest `
  tests/test_big_thesis_reporting_v0605.py `
  tests/test_big_thesis_plotting_v0601.py `
  tests/test_big_thesis_workflow_v0601.py `
  tests/test_big_thesis_gui_v0601.py `
  tests/test_scientific_report_v0524.py `
  tests/test_analysis_batch_v0601.py `
  tests/test_analysis_batch_thread_affinity_v0604.py `
  tests/test_release_v0605.py `
  -q --basetemp=.pytest-v0605-targeted -p no:cacheprovider
```

Expected: compile succeeds and all targeted tests pass.

- [ ] **Step 6: Run the complete regression suite**

Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests -q `
  --basetemp=.pytest-v0605-full -p no:cacheprovider
```

Expected: no deterministic failure. If an existing timing-flaky test fails, rerun only that exact node ID in a fresh `--basetemp`, record both results, and do not hide the first failure.

- [ ] **Step 7: Build and verify the source release**

Run:

```powershell
.\.test-venv\Scripts\python.exe packaging\build_release_archives.py --source-only
```

Verify:

```powershell
Get-FileHash -Algorithm SHA256 dist\AutoGMX-Source-v0.6.05.zip
Get-Content dist\AutoGMX-Source-v0.6.05.zip.sha256
```

Open the ZIP inventory programmatically through `verify_source_archive`; confirm it contains no TPR, XTC, GRO, EDR, PDB, `.pytest_cache`, `__pycache__`, `.pyc`, `.tmp*`, prior dist ZIP, or remote validation directory.

- [ ] **Step 8: Transfer and launch without touching old results**

Through the already-authorized UU remote workflow:

1. Copy the new ZIP and SHA256 to the remote AutoGMX parent directory.
2. Extract to a new `AutoGMX-Source-v0.6.05` directory.
3. Keep 0.6.04, source MD files, and `v0604_validation_20260901` unchanged.
4. Launch the pre-existing AutoGMX entry point and verify the title contains `v0.6.05`.

Do not automate a terminal through the remote UI. Use visible application/file-manager controls only where allowed by the Computer Use policy.

- [ ] **Step 9: Run real dimer acceptance in a new output root**

Use the previously validated complete combination:

```text
md.tpr + md.xtc + md.gro + md.edr
```

Select multimer mode, retain solvent/ions, ordinary RMSD, ordinary RMSF, Rg, big-thesis ordinary RMSD/RMSF, Å, balanced acceleration, and maximum 5,000 analysis frames. Use a new output root named `v0605_validation_20260901`.

Acceptance checks:

- 100% completion without `0xC0000005`;
- the selected combination's “打开大论文图” opens `02_md/big_thesis_plots`;
- requested PNG/TIFF/PDF/SVG files exist and the manifest lists them;
- combination HTML/Markdown/PDF reports contain big-thesis figures;
- batch summary contains status/count/links and no embedded figures;
- switching to a combination without figures disables the button;
- old program, original MD inputs, and old validation outputs remain unchanged.

- [ ] **Step 10: Inspect the scientific results and record the dimer conclusion**

Read the new combination report and compare whole-multimer RMSD, per-chain RMSD, Rg, chain-centroid distance, interface contacts, and interface hydrogen bonds when available. Classify the visual separation as:

- PBC/display artifact when aggregated/PBC-corrected chain distances and contacts remain stable;
- probable physical dissociation only when PBC-corrected chain distance rises persistently while contacts and interface hydrogen bonds fall toward zero;
- inconclusive when only whole-multimer RMSD/Rg are available.

Record exact values and time ranges in `PYTHON_TEST_REPORT_V0605.md`; do not infer dissociation from RMSD alone.

- [ ] **Step 11: Finalize evidence and rerun the release contract**

Update `PYTHON_TEST_REPORT_V0605.md` with actual targeted/full/package/remote results and the dimer interpretation. Run:

```powershell
.\.test-venv\Scripts\python.exe -m pytest tests/test_release_v0605.py -q -p no:cacheprovider
.\.test-venv\Scripts\python.exe packaging\build_release_archives.py --source-only
```

Expected: release contract passes and the rebuilt ZIP/SHA256 include final evidence.

- [ ] **Step 12: Record the final checkpoint**

If Git is available:

```powershell
git add version.py pyproject.toml app/__init__.py workflow/__init__.py `
  packaging/installer.iss packaging/installer.nsi `
  packaging/build_release_archives.py tests/test_release_v0605.py `
  MODIFIED_FILES_V0605.md PYTHON_TEST_REPORT_V0605.md
git commit -m "release: prepare AutoGMX 0.6.05"
```

Otherwise deliver the verified ZIP, SHA256, evidence files, and exact modified-file inventory without initializing Git.

---

## Plan Self-Review Results

- **Spec coverage:** Tasks 1–3 cover manifest validation and combination HTML/Markdown/PDF integration; Task 4 covers link-only batch summaries; Task 5 covers selected-combination opening and status; Task 6 covers versioning, regression, packaging, remote acceptance, and dimer interpretation.
- **Scope:** Multi-primary-ligand support remains outside this release as required.
- **Type consistency:** `BigThesisReportBundle`, `build_big_thesis_report_bundle`, `_finalize_combined_analysis_report`, and `_current_big_thesis_context` use the same names and return types in every consuming task.
- **Data safety:** All figure/report links are manifest-driven and combination-contained; no task scans or modifies original MD inputs.
- **Placeholder scan:** The plan contains no deferred implementation placeholders; each code step specifies a concrete interface, assertion, command, and expected result.
