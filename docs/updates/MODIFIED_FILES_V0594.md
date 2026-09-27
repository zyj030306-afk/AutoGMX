# AutoGMX 0.5.94 modified-file manifest

## RMSD presentation

- `analysis/plotting.py` — RMSD-only raw-curve presentation with exact title, axes and upper-left single-series legend; existing analysis sidecars and other metrics remain unchanged.
- `analysis/ensemble.py` — exact RMSD labels and upper-left three-replica legend while retaining three independent unaveraged curves.
- `tests/test_rmsd_raw_plot_v0594.py` — raw line counts, labels, legend position, value preservation, output formats, CSV and non-RMSD scope regressions.

## Design and plan

- `docs/superpowers/specs/2026-08-20-rmsd-raw-curve-design.md`
- `docs/superpowers/plans/2026-08-20-rmsd-raw-curve-v0594.md`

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
- `PYTHON_TEST_REPORT_V0594.md`

## Scientific invariants

- RMSD numeric values and input XVG files are unchanged.
- Force fields, MDP, TPR, MD commands, integration, trajectories, `.cpt` files, command checkpoints and recovery behavior are unchanged.
- PNG, SVG, PDF, TIFF, CSV and JSON/Markdown analysis outputs remain available.
- Three-replica RMSD retains one independent raw curve per production replica and never replaces them with a cross-replica mean.
