# AutoGMX 0.6.03 Modified Files

## Dataset-row interaction

- `app/gui/analysis_dataset_panel.py` — connects the tree's user-generated `itemClicked` signal and checks a selectable dataset only when the click is outside the left checkbox column.
- `tests/test_analysis_dataset_panel_v0601.py` — uses real Qt viewport mouse clicks to cover check/select, repeated clicks, explicit checkbox cancellation, re-checking, blocked rows, and programmatic-selection separation.

## Release contracts and packaging

- `tests/test_release_v0602.py` — preserves 0.6.02 as a historical evidence/packaging regression without asserting that the active application version remains 0.6.02.
- `tests/test_release_v0603.py` — checks the active 0.6.03 identity, required evidence, `SOURCE_FILES` declarations, and actual `source_paths()` membership.
- `version.py`
- `pyproject.toml`
- `app/__init__.py`
- `workflow/__init__.py`
- `packaging/installer.iss`
- `packaging/installer.nsi`
- `packaging/build_release_archives.py`

The active release identity in the files above is `0.6.03`. The archive builder explicitly reserves `MODIFIED_FILES_V0603.md` and `PYTHON_TEST_REPORT_V0603.md` as top-level source inputs.

## User documentation and review evidence

- `USER_GUIDE.md` — documents default-unchecked discovery, clicks on any cell outside the left checkbox, explicit checkbox cancellation, blocked rows, and programmatic selection semantics.
- `MODIFICATION_NOTES.md` — adds the 0.6.03 visible behavior and scientific non-change boundary.
- `docs/superpowers/specs/2026-08-31-analysis-row-click-check-design.md`
- `docs/superpowers/plans/2026-08-31-analysis-row-click-check.md`
- `MODIFIED_FILES_V0603.md`
- `PYTHON_TEST_REPORT_V0603.md`

## Scientific non-change boundary

This release does not change GROMACS commands, RMSD/RMSF/Rg algorithms, multimer membership, PBC processing, residue-analysis defaults, publication-plot sampling, output units, trajectories, TPR files, or any prior analysis output.

