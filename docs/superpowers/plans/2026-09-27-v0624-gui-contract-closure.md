# AutoGMX v0.6.24 GUI Contract Closure V13 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close evidenced Analysis/Comparison GUI → frozen request → worker → backend contract gaps without changing existing scientific algorithms.

**Architecture:** Retain `AnalysisPage`, frozen `AnalysisBatchJob`, `StandaloneAnalysisWorker`, and the existing `ComparisonRequest`/`ComparisonWorker` path. Add only the missing RMSD selection propagation, mode-aware output wording/preflight, comparison state reporting/manual trigger, and human-readable labels/preset synchronization. Treat existing scientific identity and comparison compatibility code as a boundary to test, not rewrite.

**Tech Stack:** Python 3, PySide6 (installed on this host), pytest, GROMACS command wrappers, Markdown release evidence, source ZIP and Linux TAR.GZ builders. `pytest-qt` is not installed; existing tests use `QApplication`/`QSignalSpy` directly.

## Global Constraints

- Baseline is v0.6.23; candidate is v0.6.24 only after source, GUI, Analysis, full-suite, compile, metadata, and archive gates.
- Audit every finding first as `CONFIRMED_BUG`, `SEMANTIC_PARITY_GAP`, `UI_LABEL_MISMATCH`, `UX_ENHANCEMENT`, `REGRESSION_ONLY`, or `ALREADY_CORRECT` with current-source evidence.
- Preserve `max_analysis_frames=0` as all frames; preserve existing frozen batch jobs and stable `dataset_id` selection.
- Preserve machine metric IDs and `geometry`/`aligned` roles; do not alter SASA, PBC, RMSD, PCA, H-bond, or comparison scientific algorithms without newly demonstrated regression.
- Do not bump `ANALYSIS_IMPLEMENTATION_GENERATION` for GUI propagation or wording alone; do not claim real GROMACS validation.
- Keep all release, test, scientific audit, and GUI validation documents under `docs/updates/`; historical release records remain immutable.
- Any final `.py` or test edit after a full run requires another complete `python -m pytest -q` on the final tree.

## File Structure and Interfaces

| Path | Responsibility |
| --- | --- |
| `app/gui/main_window.py` | Analysis control display, frozen batch job, worker parameters, output preflight, comparison lifecycle/status, preset synchronization |
| `app/gui/analysis_comparison_panel.py` | Existing stable-ID comparison controls and new manual-trigger button/signal |
| `analysis/scientific_report.py` | Human-readable COM label; machine `distance` identity unchanged |
| `tests/test_gui_backend_contract_v0624.py` | New Qt/runtime contract tests using existing direct-QApplication pattern |
| Existing `tests/test_analysis_comparison_lifecycle_v0613.py`, `tests/test_rmsd_reference_mode_gui.py`, `tests/test_release_identity.py` | Extend only where an existing fixture is a better fit |
| `docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md` | Source-evidence classification matrix before behavior edits |
| `docs/updates/GUI_CONTRACT_V13_REPORT.md`, `GUI_RUNTIME_VALIDATION_CHECKLIST.md`, `RELEASE_NOTES_v0.6.24.md`, `v0.6.24.md` | Final evidence, manual validation, release notes, release identity |
| `packaging/build_release_archives.py`, `packaging/build_server_release.py`, `tests/test_release_identity.py` | Ensure new evidence documents are present in both verified archives |
| `README.md`, `INSTALLATION.md`, `docs/updates/README.md` | Current version, user-facing behavior, version index |

**Exact data contract to add:** `AnalysisBatchJob.rmsd_reference_mode: str`; add keyword-only `rmsd_reference_mode: str = "first_analyzed_frame"` to `StandaloneAnalysisWorker.__init__`; its `run()` passes `rmsd_reference_mode=self.rmsd_reference_mode` to `run_standalone_analysis()`. Both GUI launch sites supply the selected canonical value explicitly.

---

### Task 1: Evidence-classified pre-repair audit

**Files:** Create `docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md`; inspect `app/gui/main_window.py`, `app/gui/analysis_comparison_panel.py`, `app/gui/comparison_worker.py`, `analysis/standalone.py`, `analysis/pipeline.py`, `analysis/plan.py`, `analysis/comparison.py`, `analysis/scientific_identity.py`, `analysis/scientific_validation.py`, `analysis/scientific_report.py`.

**Interfaces:** Produces one row per requested control/contract. No runtime code changes.

- [ ] **Step 1: Read the controlling paths and list control-to-backend evidence.** Run `rg -n 'AnalysisBatchJob|StandaloneAnalysisWorker|rmsd_reference_mode|analysis_standalone|auto_compare_checkbox|ANALYSIS_LABELS|max_analysis_frames' app/gui analysis` and inspect every cited current implementation before assigning classifications.
- [ ] **Step 2: Write the audit matrix with all required columns.** Start from this concrete schema and fill each cell with actual source location/value, not assumptions:

```markdown
| file/class/function | GUI control/visible label/stored value | worker field | backend parameter/default | actual behavior/scientific meaning | classification | source evidence | action | test |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
```

- [ ] **Step 3: Include single/batch output, RMSD parity, auto-off status, manual comparison, distance/H-bond/RMSF labels, presets, all metric checkboxes, orphan controls, Project parity, Geometry/SASA wording, immutable jobs, and dataset IDs.** Mark unknown evidence as not yet proven rather than a bug.
- [ ] **Step 4: Review classification against the design and commit the audit.** Run `git diff --check`; commit only the audit with `git add docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md` and `git commit -m "docs: audit v0.6.24 GUI contracts"`.

### Task 2: Output-directory mode contract

**Files:** Modify `app/gui/main_window.py`; create/extend `tests/test_gui_backend_contract_v0624.py`.

**Interfaces:** `AnalysisPage._refresh_output_mode_contract()` reads `_dataset_discovery is not None`; `_build_batch_plan()` remains the authoritative safe-path/writability preflight.

- [ ] **Step 1: Write failing Qt tests.** Instantiate `AnalysisPage`; assert empty single output resolves to `analysis_standalone`; set batch mode and empty output, call `_run()` with an already-ready analysis environment and spy on `_start_batch`/worker creation to prove no worker starts; set explicit output and assert plan reaches `_start_batch`; switch back and assert optional wording returns. Test the exact batch message `请选择批量分析的总输出目录。`.
- [ ] **Step 2: Run `python -m pytest tests/test_gui_backend_contract_v0624.py -q` and observe expected failures.** Do not interpret missing fixture setup as a product failure; correct the test harness first.
- [ ] **Step 3: Implement minimal mode-dependent label/placeholder and batch message.** Use a retained `QLabel` reference and one refresh function called after discovery changes:

```python
batch = self._dataset_discovery is not None
self.output_label.setText("批量分析总输出目录（必选）" if batch else "输出目录（可选）")
self.output.setPlaceholderText(
    "请选择批量分析的总输出目录" if batch
    else "留空则在第一个输入文件同级创建 analysis_standalone/"
)
```

- [ ] **Step 4: Run focused tests and the existing dataset GUI tests.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_dataset_panel_v0601.py tests/test_selected_residue_analysis_gui_v0601.py -q`.
- [ ] **Step 5: Commit this independently testable behavior.** `git add app/gui/main_window.py tests/test_gui_backend_contract_v0624.py`; `git commit -m "fix(gui): expose output contract by analysis mode"`.

### Task 3: Standalone RMSD reference propagation

**Files:** Modify `app/gui/main_window.py`; extend `tests/test_gui_backend_contract_v0624.py` and, if needed, `tests/test_rmsd_reference_mode_gui.py`.

**Interfaces:** Add the exact field/worker signature in File Structure; `analysis.standalone.run_standalone_analysis` already accepts keyword `rmsd_reference_mode` and validates `first_analyzed_frame`/`tpr`.

- [ ] **Step 1: Write failing tests for both combo values and both launch paths.** Capture `AnalysisBatchJob` from `_build_batch_plan()`, verify frozen `tpr` after the widget changes, capture worker constructor args for batch and single, and monkeypatch backend call to assert `rmsd_reference_mode="tpr"` reaches it. Keep a ProjectPage `tpr` config test and a backend invalid/TPR-no-fallback test.
- [ ] **Step 2: Run `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_rmsd_reference_mode_gui.py tests/test_rmsd_reference_mode_wiring.py -q` and confirm the new tests fail for missing standalone propagation.**
- [ ] **Step 3: Add the control and freeze it.** Use only canonical data values:

```python
self.rmsd_reference_mode = QComboBox()
self.rmsd_reference_mode.addItem("分析区间第一帧（推荐）", "first_analyzed_frame")
self.rmsd_reference_mode.addItem("TPR 参考结构", "tpr")
```

Add `rmsd_reference_mode: str` to the frozen job, assign `str(self.rmsd_reference_mode.currentData())` in `_build_batch_plan()`, pass `job.rmsd_reference_mode` at the batch worker site and the current combo value at the single worker site, and pass `self.rmsd_reference_mode` explicitly from worker to backend. Reject any value other than the two canonical IDs before starting work.
- [ ] **Step 4: Re-run focused and existing batch/worker tests.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_rmsd_reference_mode_gui.py tests/test_rmsd_reference_mode_wiring.py tests/test_selected_residue_analysis_gui_v0601.py tests/test_big_thesis_workflow_v0601.py -q`.
- [ ] **Step 5: Commit.** `git add app/gui/main_window.py tests/test_gui_backend_contract_v0624.py`; `git commit -m "fix(gui): propagate standalone RMSD reference"`.

### Task 4: Correct auto-comparison disabled and failure reasons

**Files:** Modify `app/gui/main_window.py`; extend `tests/test_gui_backend_contract_v0624.py` and `tests/test_analysis_comparison_lifecycle_v0613.py`.

**Interfaces:** A small status-reason helper consumes frozen request, comparison results and batch stop state; it must never label `succeeded` as an error.

- [ ] **Step 1: Write a failing completion test** for configured request + successful Reference + auto checkbox off; assert no `_start_comparison()` and a clear auto-disabled message. Add reference missing/failed, comparator unready, stopped batch, and already-running cases.
- [ ] **Step 2: Run `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_comparison_lifecycle_v0613.py -q` and confirm the auto-off assertion fails.**
- [ ] **Step 3: Compute reason in priority order.** The first guard is the auto checkbox, then stop/Reference/Comparator states. The success case must be expressed as:

```python
if not self.comparison_panel.auto_compare_checkbox.isChecked():
    reason = "比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。"
```

Keep existing queue/generation guards and record a stable reason code alongside the display text only if current report/status consumers need it.
- [ ] **Step 4: Re-run focused lifecycle tests and commit.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_comparison_lifecycle_v0613.py -q`; commit `fix(gui): report real comparison non-start reason`.

### Task 5: Manual comparison through the existing scientific gate

**Files:** Modify `app/gui/analysis_comparison_panel.py`, `app/gui/main_window.py`; extend `tests/test_gui_backend_contract_v0624.py` and `tests/test_analysis_comparison_gui_v0613.py`.

**Interfaces:** `AnalysisComparisonPanel.runComparisonRequested = Signal()` and `run_comparison_button`; `AnalysisPage._run_manual_comparison()` builds `ComparisonRequest` from completed stable IDs/results and calls existing `_start_comparison()`.

- [ ] **Step 1: Write a failing Qt click test.** A completed batch with successful Reference/Comparator and selected metric enables the button; clicking captures the same `ComparisonRequest` type and completed datasets passed to `_start_comparison()`. Assert disabled for no completed batch, failed dataset, no metrics, active analysis, or active comparison. Exercise incompatible scientific identities through the existing comparison engine test path; do not add a GUI bypass.
- [ ] **Step 2: Run the new and existing comparison GUI tests to confirm failures are limited to the absent enhancement.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_trust_v0614.py -q`.
- [ ] **Step 3: Add the button and one shared request builder.** The panel emits a signal; the page resolves selected `dataset_id` values in `_comparison_datasets`, uses completed batch output root, freezes colors, creates `ComparisonRequest`, calls `.validate()`, then calls existing `_start_comparison()`. The existing `_build_comparison_request(plan)` and manual entry must share the constructor/validation logic. Never call `ComparisonEngine` directly from the button.
- [ ] **Step 4: Run focused GUI, lifecycle, compatibility and color tests.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py tests/test_analysis_comparison_color_gui_v0614.py tests/test_analysis_v12_comparison_identity.py -q`.
- [ ] **Step 5: Commit as enhancement.** `git add app/gui/analysis_comparison_panel.py app/gui/main_window.py tests/test_gui_backend_contract_v0624.py`; `git commit -m "feat(gui): run configured comparison on demand"`.

### Task 6: Align human-readable scientific labels

**Files:** Modify `app/gui/main_window.py`, `analysis/scientific_report.py`; extend `tests/test_gui_backend_contract_v0624.py`.

**Interfaces:** Keep `ANALYSIS_LABELS` keys and report machine metric IDs unchanged; only display strings/tooltip change.

- [ ] **Step 1: Write failing assertions** for `distance` GUI/report COM wording, `contacts` minimum distance/count wording, receptor–ligand `hbond` wording, RMSF output-scope tooltip, and unchanged selected flags/measurement identities.
- [ ] **Step 2: Run `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_v12_comparison_identity.py -q` to observe wording failures.**
- [ ] **Step 3: Replace only human-readable strings.** Use these exact active labels in `ANALYSIS_LABELS`:

```python
"distance": "受体–配体质心距离（COM）",
"contacts": "最小距离 / 接触数",
"hbond": "受体–配体氢键",
"rmsf": "RMSF 涨落分析",
```

Update the report's active `distance` title to COM; leave `measurement_type="center_of_mass_separation"`, canonical `distance`/`hbond` IDs and comparison identities unchanged. Search active GUI/report Geometry and SASA wording for obsolete fit or temporal claims and change only stale display text.
- [ ] **Step 4: Run focused report/identity tests and commit.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_scientific_report_trust_v0614.py tests/test_analysis_v12_provenance.py tests/test_analysis_v12_comparison_identity.py -q`; commit `docs(gui): align metric labels with observables`.

### Task 7: Bidirectional execution-preset state

**Files:** Modify `app/gui/main_window.py`; extend `tests/test_gui_backend_contract_v0624.py`.

**Interfaces:** Existing preset data remain 5000, 2500, 0. Add presentation-only Custom item with `None` data; backend continues receiving the spinbox integer.

- [ ] **Step 1: Write failing Qt signal tests** for 5000→balanced, 2500→long, 0→all frames, 800→Custom, 800→5000 restoration and no signal recursion. Verify `choose_analysis_sampling(topology, trajectory, 0)` retains all frames in an existing frame-inspection fixture.
- [ ] **Step 2: Run `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_standalone_analysis_v055.py -q` and observe Custom synchronization failure.**
- [ ] **Step 3: Add a Custom item and `max_analysis_frames.valueChanged` handler.** Use `QSignalBlocker` (or the existing blockSignals convention) only around combo selection; if preset data is `None`, `_analysis_execution_profile_changed()` must not write the spinbox. Find matching `currentData()` among 5000/2500/0; otherwise select Custom.
- [ ] **Step 4: Re-run focused tests and commit.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_standalone_analysis_v055.py -q`; commit `fix(gui): synchronize analysis preset with frame cap`.

### Task 8: Full GUI-control mapping and parity regressions

**Files:** Extend `tests/test_gui_backend_contract_v0624.py`; update `docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md` only to add evidence clarification, never erase pre-repair facts.

**Interfaces:** `_selected_flags()` remains the canonical checkbox output; `analysis.standalone.PRESETS` and backend selection mapping remain authoritative.

- [ ] **Step 1: Parametrize every ordinary Analysis checkbox** (`rmsd`, `rmsf`, `gyration`, `sasa`, `hbond`, `distance`, `contacts`, `secondary_structure`, `pca`, `clustering`, `dccm`, `residue_contact_matrix`, `free_energy_landscape`, `free_energy_basins`, `trajectory_animation`) so toggling on includes its exact canonical flag and toggling off excludes it. Check selected-residue and big-thesis controls separately through their existing request builders.
- [ ] **Step 2: Add snapshot/default parity tests** for time window, frame cap, CPU threads, animation settings, multimer and complex-only mode, stable comparison IDs, Geometry no-fit and SASA per-frame wording/identity. Record intentional Project/Standalone differences in the audit; do not create UI knobs for internal backend parameters.
- [ ] **Step 3: Run focused V13 + existing GUI/Analysis identity tests.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_analysis_v12_provenance.py tests/test_analysis_v12_comparison_identity.py tests/test_analysis_comparison_gui_v0613.py -q`.
- [ ] **Step 4: Commit regression protection and audit clarification.** `git add tests/test_gui_backend_contract_v0624.py docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md`; `git commit -m "test: protect GUI backend scientific contracts"`.

### Task 9: Source gates and release evidence before version synchronization

**Files:** Create `docs/updates/GUI_CONTRACT_V13_REPORT.md`, `docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md`, `docs/updates/RELEASE_NOTES_v0.6.24.md`, `docs/updates/v0.6.24.md`; modify `docs/updates/README.md` after evidence is available.

**Interfaces:** Release record is required by `packaging/versioning.py set`; report must distinguish source, Qt runtime, and real GROMACS gates.

- [ ] **Step 1: Run gates on the current implementation tree:** `python -m pytest tests/test_gui_backend_contract_v0624.py -q`; for GUI files use PowerShell `$gui = rg --files tests | rg 'test_.*gui.*\.py$'; python -m pytest -q $gui`; for Analysis use `$analysis = rg --files tests | rg 'test_analysis.*\.py$'; python -m pytest -q $analysis`; then `python -m pytest -q` and `python -m compileall -q .`. Capture exact counts, skips, warnings and any environment-dependent failures. If any `.py`/test fix follows, repeat the full suite.
- [ ] **Step 2: Write V13 report answering all 48 required questions from actual evidence.** Record `GUI_BACKEND_SOURCE_GATE`, `GUI_RUNTIME_GATE`, `SCIENTIFIC_RUNTIME_VALIDATION_GATE`, classification counts, generation/cache decision, test history and any remaining limitation. Never infer real GROMACS PASS from source tests.
- [ ] **Step 3: Write the 18-item practical GUI checklist and release notes** with separate Bug Fix, Semantic Parity, UI Scientific Wording, UX Enhancement, and Regression Protection sections. Add `v0.6.24.md` with current measured evidence and runtime gate boundaries, without claiming final archive results before they exist.
- [ ] **Step 4: Run `git diff --check` and Markdown local-link checks, then commit these evidence documents.** `git add docs/updates/GUI_CONTRACT_V13_REPORT.md docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md docs/updates/RELEASE_NOTES_v0.6.24.md docs/updates/v0.6.24.md`; `git commit -m "docs: record v0.6.24 GUI contract evidence"`.

### Task 10: Candidate version, final tests, archives and handoff

**Files:** Modify `version.py`, `pyproject.toml` and other metadata only through `packaging/versioning.py set`; modify `README.md`, `INSTALLATION.md`, `docs/updates/README.md`, `packaging/build_release_archives.py`, `packaging/build_server_release.py`, `tests/test_release_identity.py`; finalize `docs/updates/GUI_CONTRACT_V13_REPORT.md` and `docs/updates/v0.6.24.md`.

**Interfaces:** Candidate artifact names `AutoGMX-Source-v0.6.24.zip`, `AutoGMX-Linux-v0.6.24.tar.gz`, each with adjacent `.sha256`.

- [ ] **Step 1: Synchronize candidate identity only after Task 9 source gates pass.** Run `python packaging/versioning.py set 0.6.24` and `python packaging/versioning.py check`; update README/installation/current-version index, packaging required-document lists and release identity test to include the V13 audit/report/notes/checklist.
- [ ] **Step 2: Run version-synchronized final gates.** `python -m pytest tests/test_gui_backend_contract_v0624.py tests/test_release_identity.py -q`; GUI tests; Analysis tests; `python -m pytest -q`; `python -m compileall -q .`; `python packaging/versioning.py check`. Any code/test correction restarts the final full-suite gate.
- [ ] **Step 3: Build source and Linux artifacts.** Run `python packaging/build_release_archives.py --source-only` and `python packaging/build_server_release.py --linux-only --output-dir dist/v0.6.24 --release-version 0.6.24`. Reopen both archives, verify version, manifest/file count, SHA-256 sidecars, safe paths, Linux executable mode, and absence of cache/bytecode/temp/venv/secrets/local absolute paths. If feasible, extract into a clean directory and run `python -m pytest -q` plus `python -m compileall -q .` there.
- [ ] **Step 4: Update final report with actual gate and artifact counts; rebuild artifacts if the report is included in payload.** Recheck both sidecars and extracted evidence after the final rebuild. Do not cite pre-update archive hashes as final.
- [ ] **Step 5: Final review and commit.** Run `git diff --check`, local Markdown-link check and `git status --short`; commit only verified source/docs/packaging files, not generated archives or ignored runtime data. If any required gate fails after candidate synchronization, run `python packaging/versioning.py set 0.6.23` and restore only this task's uncommitted current-version documentation through `apply_patch`, retaining the v0.6.24 evidence as a candidate record; do not claim `AUTOGMX_V0624_GUI_CONTRACT_SOURCE_PASS` or commit a completed release. Report the exact blocker and leave historical v0.6.23 claims unchanged.

## Self-Review Checklist

- Every requested class of finding is assigned in Task 1 before behavior changes; Tasks 2–8 each preserve scientific identity boundaries.
- Both single and batch RMSD paths, output modes, auto/manual comparison, labels, preset, full-frame, frozen job and stable ID have explicit tests.
- Real Qt tests use the installed PySide6; missing `pytest-qt` does not by itself prohibit the existing direct-QApplication test pattern.
- Version synchronization is a candidate step after source tests; formal v0.6.24 is not announced until final version-synchronized tests and rebuilt archives pass.

## Execution Handoff

Execute the plan task by task, reviewing each focused test result and commit before the next task. The current worktree is shared; preserve unrelated user changes. No subagent is dispatched unless the user chooses that execution style explicitly.
