# AutoGMX 0.6.04 Modified Files

## Batch-analysis stability

- `app/gui/main_window.py` — routes batch worker terminal signals through a
  GUI-thread `BatchTerminalRelay`, preserving each worker's generation and
  dataset identity while preventing cross-thread widget access. The relay is
  released after the worker finishes.
- `tests/test_analysis_worker_lifetime_v0529.py` — guards against regressions
  to unqueued terminal lambdas and verifies the relay wiring.
- `tests/test_analysis_batch_thread_affinity_v0604.py` — runs a real Qt worker
  thread and confirms terminal handling executes on the GUI thread.
- `tests/test_selected_residue_analysis_gui_v0601.py` — updates the test
  thread double with the Qt dynamic-property API used by production threads.

## Main-window version identity

- `app/gui/main_window.py` — appends `· v<version>` to the main window title,
  using `version.__version__` as the single source.
- `tests/test_main_window_title_v0604.py` — verifies the exact visible title.
- `docs/superpowers/specs/2026-09-01-version-in-title-design.md` and
  `docs/superpowers/plans/2026-09-01-version-in-title.md` — approved design and
  implementation plan.

## Release identity and evidence

- `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py` —
  synchronized release identity `0.6.04`.
- `packaging/installer.iss`, `packaging/installer.nsi` — synchronized installer
  version declarations and build comments.
- `packaging/build_release_archives.py` — reserves the 0.6.04 evidence files
  in source archives.
- `tests/test_release_v0604.py` — checks the active 0.6.04 identity and source
  archive inventory.
- `PYTHON_TEST_REPORT_V0604.md` — records targeted, full-suite, packaging, and
  remote validation evidence.

## Scientific non-change boundary

This release changes only Qt batch terminal delivery and release packaging. It
does not change GROMACS commands, RMSD/RMSF/Rg algorithms, multimer membership,
PBC processing, residue-analysis defaults, publication-plot sampling, output
units, trajectories, TPR files, or previously generated analysis output.
