# AutoGMX 0.5.95 modified-file manifest

## VMD thread safety

- `app/gui/main_window.py` — removes the worker-thread startup signal/lambda path and initializes VMD startup progress on the GUI thread before `QThread.start()`.
- `tests/test_vmd_progress_thread_safety_v0595.py` — locks removal of the unsafe call chain while preserving queued runtime progress and terminal lifecycle connections.
- `tests/test_release_v0595.py` — locks the target version and source-release records.
- `tests/test_qt_analysis_layout_v0535.py` — isolates layout-only pages from their delayed automatic VMD scan so Qt tests cannot destroy a live probe thread between test cases.

## Design and plan

- `docs/superpowers/specs/2026-08-20-vmd-progress-thread-safety-v0595-design.md`
- `docs/superpowers/plans/2026-08-20-vmd-progress-thread-safety-v0595.md`

## Version, packaging and documentation

- `version.py`
- `pyproject.toml`
- `app/__init__.py`
- `workflow/__init__.py`
- `packaging/installer.iss`
- `packaging/installer.nsi`
- `packaging/build_release_archives.py`
- `README.md`
- `USER_GUIDE.md`
- `INSTALLATION.md`
- `MODIFICATION_NOTES.md`
- `PYTHON_TEST_REPORT_V0595.md`

## Scientific and release invariants

- VMD Tcl, discovery and validation are unchanged.
- GROMACS commands, PBC handling, trajectories, frame counts, ligand display, MD, analyses, `.cpt`, command checkpoints and recovery behavior are unchanged.
- `dist/AutoGMX-Source-v0.5.94.zip` and its SHA256 record remain untouched; 0.5.95 is added as a new source release.
