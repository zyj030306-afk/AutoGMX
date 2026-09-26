# AutoGMX v0.6.14 test report

Platform: Windows 11 host, PowerShell, Python 3.14 bundled runtime. Date: 2026-09-12. Tests used project-local `--basetemp` directories because the shared Windows temporary directory denied pytest enumeration.

## Executed evidence

| Command | Result |
|---|---|
| `python -m pytest tests/test_analysis_comparison_colors_v0614.py tests/test_analysis_comparison_plotting_v0613.py -q` | 47 passed, 1 platform skip |
| `QT_QPA_PLATFORM=offscreen python -m pytest tests/test_analysis_comparison_color_gui_v0614.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py -q` | 27 passed |
| `python -m pytest tests/test_windows_safe_stop_v0614.py tests/test_console_runner_stream_v0610.py -q` | 8 passed |
| `QT_QPA_PLATFORM=offscreen python -m pytest tests/test_analysis_comparison_color_gui_v0614.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py tests/test_windows_safe_stop_v0614.py -q` | 30 passed |
| `python -m pytest tests/test_console_runner_stream_v0610.py -q` | 5 passed |
| PowerShell `$files = Get-ChildItem tests -Filter '*v0614.py'; python -m pytest $files -q --basetemp=.pytest-v0614-focused-final-20260912` | 484 passed, 4 platform skips |
| `python -m pytest tests/test_scientific_report_v0524.py tests/test_real_report_regressions_v0533.py tests/test_figure_reporting_v0533.py tests/test_standalone_analysis_v055.py tests/test_ensemble_analysis_v0593.py tests/test_resume_recovery_v0571.py tests/test_analysis_comparison_v0613.py tests/test_analysis_comparison_plotting_v0613.py tests/test_analysis_comparison_reporting_v0613.py tests/test_analysis_comparison_gui_v0613.py tests/test_analysis_comparison_lifecycle_v0613.py tests/test_analysis_comparison_acceptance_v0613.py -q --basetemp=.pytest-v0614-related-regression-20260912b` | 205 passed, 4 platform skips (after v0.6.14 pairwise-format compatibility fix) |
| `python -m pytest tests/test_release_v0614.py tests/test_release_v0612.py tests/test_server_release_v0612.py tests/test_dual_platform_release_v0612.py -q` | 17 passed |
| full repository `python -m pytest -q --basetemp=.pytest-v0614-full-20260912` | 2631 passed, 21 skips, 4 failures before final compatibility fixes |
| `python -m pytest tests/test_analysis_trust_pipeline_v0614.py -q --basetemp=.pytest-v0614-pipeline-final-20260913` | 44 passed |
| cache/multimer/release identity compatibility focus | 3 passed |
| `python -m pytest tests/test_analysis_trust_standalone_v0614.py tests/test_analysis_trust_pipeline_v0614.py tests/test_release_v0614.py -q --basetemp=.pytest-v0614-postfix-trust-20260913` | 99 passed |
| `powershell -NoProfile -ExecutionPolicy Bypass -File .\\build-windows-exe.ps1` | Windows EXE v0.6.14 built; paired publication completed |
| `python packaging/build_platform_releases.py --source-root . --windows-artifact-dir dist --output-dir dist/release-v0.6.14-verify` | paired archive build and verification passed |
| final `verify_release_pair` on `dist/release-v0.6.14` | complete=True; checksums matched the adjacent `.sha256` files and `RELEASE_MANIFEST.json` |
| `python -m py_compile app/gui/analysis_comparison_panel.py app/gui/comparison_worker.py app/gui/main_window.py workflow/control.py workflow/runner.py` | passed |

The plotting skip is the existing Windows symlink-capability check. Real GROMACS/Windows console signal delivery is **NOT VERIFIED ON REAL WINDOWS PROCESS CONTROL**; no running MD input was touched.

The initial full-suite run exposed four compatibility issues; all four were reproduced or reviewed and fixed/isolated by the focused runs above. The final full suite was not repeated after those fixes. This source tree intentionally has no Git repository; no commit was created.
