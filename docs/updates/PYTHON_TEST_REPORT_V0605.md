# AutoGMX 0.6.05 Python and Release Validation Report

## Scope

AutoGMX 0.6.05 integrates each selected combination's validated big-thesis
RMSD/RMSF figures into its own Markdown, HTML, and PDF reports. The batch
summary remains link-only, and the GUI resolves the currently selected
combination rather than the shared batch output root.

## Validation record

Only results actually executed in the main validation session are recorded.

- 0.6.04 historical plus 0.6.05 release contracts — **4 passed in 1.03 s**.
- Compile check for the four modified analysis/GUI modules — **passed**.
- Final targeted report, batch, GUI, worker-order, thread-affinity, and release
  suite — **60 passed, 2 skipped in 16.99 s**. Both skips are Windows
  symlink-creation tests skipped because the current account lacks the
  symlink privilege.
- Complete `tests` regression suite — **1588 passed, 5 skipped, 12 subtests
  passed in 363.45 s**. All five skips have the same unavailable Windows
  symlink-creation privilege; there were no deterministic failures.
- Source ZIP verification and SHA256 comparison — initial verified build
  succeeded; the final hash is recorded after the post-evidence rebuild.
- UU-remote 0.6.05 dimer acceptance — **pending**.

## Planned reproducible commands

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

.\.test-venv\Scripts\python.exe -m pytest tests -q `
  --basetemp=.pytest-v0605-full -p no:cacheprovider

.\.test-venv\Scripts\python.exe packaging\build_release_archives.py --source-only
```

## Package and remote acceptance

The final source-archive filename, SHA256, manifest verification, UU-remote
runtime result, report-link checks, and dimer interpretation will be recorded
only after those steps have completed. The remote check must use a new output
root and must leave original MD inputs, AutoGMX 0.6.04, and the earlier 0.6.04
validation output unchanged.

## Scientific boundary

This release does not alter MD input, trajectory, topology, GROMACS commands,
RMSD/RMSF/Rg algorithms, PBC policy, multimer membership, residue defaults,
plot sampling, or output units. A dimer dissociation conclusion must be based
on PBC-corrected chain distance together with interface contacts and hydrogen
bonds, not on RMSD alone.
