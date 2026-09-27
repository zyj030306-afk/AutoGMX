# AutoGMX 0.6.01 Modified Files

Date: 2026-08-29

## User-visible changes

- Moved the independent amino-acid selection panel to the first numbered section of the analysis page.
- Added conservative discovery of multiple independently analyzable GROMACS file combinations. Ready combinations remain unchecked until the user explicitly selects them.
- Added per-combination amino-acid selections and selected-residue analysis settings, with one chosen batch output root and stable per-combination subdirectories.
- Added serial batch execution that continues after an individual failure and writes atomic JSON and movable HTML summaries.
- Added independent buttons for opening the current combination report and the batch summary report, with path containment and regular-file revalidation.

## Implementation and tests

- `analysis/input_datasets.py` — bounded, same-directory dataset grouping and stable output identities.
- `analysis/batch_analysis.py` — serial batch state plus atomic JSON/HTML summaries.
- `analysis/standalone.py` — public compatibility wrapper for the existing bounded candidate scan.
- `app/gui/analysis_dataset_panel.py` — unchecked dataset table and output preview.
- `app/gui/residue_focus.py` — immutable export/restore support for per-dataset drafts.
- `app/gui/main_window.py` — first-section layout, per-dataset state, preflight, serial workers, reports, and safe opening.
- `tests/test_analysis_input_datasets_v0601.py`
- `tests/test_analysis_dataset_panel_v0601.py`
- `tests/test_residue_focus_draft_v0601.py`
- `tests/test_analysis_batch_v0601.py`
- `tests/test_selected_residue_analysis_gui_v0601.py`
- `tests/test_manual_project_and_layout_v0535.py`
- `tests/test_release_v0601.py`
- `docs/superpowers/specs/2026-08-29-analysis-batch-dataset-residue-selection-design.md`
- `docs/superpowers/plans/2026-08-29-analysis-batch-dataset-residue-selection.md`
- `packaging/build_release_archives.py`
- `workflow/__init__.py`, `packaging/installer.iss`, and `packaging/installer.nsi` — synchronized 0.6.01 fallback and installer metadata.

## Validation evidence

Final focused/full test counts, compile result, read-only desktop-data acceptance, archive size, and SHA256 are recorded in the Task 7 completion report. Historical release records were not rewritten.
