# AutoGMX 0.6.05 Modified Files

## Big-thesis report adapter

- `analysis/big_thesis_reporting.py` validates manifest-listed figure paths,
  groups PNG/TIFF/PDF/SVG companions, and converts each safe PNG group into a
  scientific-report figure record without scanning or copying result trees.
- `tests/test_big_thesis_reporting_v0605.py` covers grouping, containment,
  manifest-only discovery, partial output, and failed-output behavior.

## Final combination reports

- `analysis/scientific_report.py` renders a separate big-thesis section in
  each combination's Markdown, HTML, and PDF report. PNG files are previews;
  Markdown and HTML also link the validated companion formats.
- `app/gui/main_window.py` finalizes the combination report only after the
  optional big-thesis stage, preserving the earlier report if finalization
  fails and avoiding any repeat of the GROMACS numerical analysis.
- `tests/test_scientific_report_v0524.py` and
  `tests/test_big_thesis_workflow_v0601.py` cover rendering and stage order.

## Batch summary

- `analysis/batch_analysis.py` records per-combination big-thesis status and
  figure count, and emits contained links to the combination report, manifest,
  and figure directory. The batch summary does not embed combination images.
- `tests/test_analysis_batch_v0601.py` covers link-only output and rejects
  unsafe external or linked paths.

## Selected-combination GUI behavior

- `app/gui/main_window.py` retains big-thesis state for each batch combination;
  selecting a complete combination updates the button and resolves its own
  `big_thesis_plots` directory instead of the shared batch root.
- `tests/test_big_thesis_gui_v0601.py` covers combination switching, button
  state, and path isolation.

## Release identity and evidence

- `version.py`, `pyproject.toml`, `app/__init__.py`, and
  `workflow/__init__.py` synchronize the active version as `0.6.05`.
- `packaging/installer.iss` and `packaging/installer.nsi` synchronize their
  active installer version declarations and manual-build examples.
- `packaging/build_release_archives.py` includes this release's evidence files
  in source archives.
- `tests/test_release_v0604.py` retains 0.6.04 evidence while accepting the
  synchronized identity of the newer active release.
- `tests/test_release_v0605.py` verifies active identity and source inventory.
- `PYTHON_TEST_REPORT_V0605.md` records only validation actually executed.
- The approved design and implementation plan are retained under
  `docs/superpowers/specs/` and `docs/superpowers/plans/`.

## Scientific non-change boundary

AutoGMX 0.6.05 changes report assembly, batch-summary links, selected-item GUI
state, and release metadata only. It does not change GROMACS commands, RMSD,
RMSF, Rg, PBC or multimer calculations, residue-analysis defaults, figure
sampling, output units, or source MD inputs. Multi-primary-ligand support is
not part of this release.
