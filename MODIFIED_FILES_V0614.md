# Modified files — AutoGMX v0.6.14

## Trust and analysis (Tasks 1–11)

- `analysis/result_model.py`, `analysis/provenance.py`, `analysis/artifact_manifest.py`, `analysis/result_registry.py`
- `analysis/legacy_result_adapter.py`, `analysis/report_consistency.py`, `analysis/scientific_report.py`
- `analysis/standalone.py` (legacy cache compatibility and explicit no-op empty-selection path)
- `analysis/comparison.py`, `analysis/comparison_reporting.py`, `analysis/plotting.py`
- `analysis/pipeline.py`, `analysis/ensemble.py`, `workflow/pipeline.py`, `workflow/reporting.py`
- Related v0.6.14 trust tests and JSON schemas under `tests/` and `docs/schemas/`.

## Comparison plots and GUI (Tasks 12–13)

- `analysis/comparison_plotting.py`
- `app/gui/analysis_comparison_panel.py`
- `app/gui/comparison_worker.py`
- `app/gui/main_window.py`
- `tests/test_analysis_comparison_colors_v0614.py`
- `tests/test_analysis_comparison_color_gui_v0614.py`
- `tests/test_analysis_comparison_acceptance_v0613.py` (legacy four-format assertion scoped around new PNG/SVG pairwise overlays)

## Windows Safe Stop

- `workflow/control.py`
- `workflow/runner.py`
- `tests/test_windows_safe_stop_v0614.py`

## Release and evidence (Task 14)

- `version.py`, `app/__init__.py`, `workflow/__init__.py`, `pyproject.toml`
- `packaging/installer.nsi`, `packaging/installer.iss`
- `packaging/build_release_archives.py` (v0.6.14 evidence assets)
- `tests/test_release_v0612.py`, `tests/test_server_release_v0612.py`, `tests/test_dual_platform_release_v0612.py`
- `docs/releases/v0.6.14.md`, `MODIFIED_FILES_V0614.md`, `PYTHON_TEST_REPORT_V0614.md`
