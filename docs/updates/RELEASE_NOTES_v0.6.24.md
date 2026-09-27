# AutoGMX v0.6.24 — GUI Contract Closure V13

This release closes the V13 GUI-to-worker/backend contracts. Version identity, source test gates, archive checks, and remaining manual-runtime boundaries are recorded in the [V13 report](GUI_CONTRACT_V13_REPORT.md) and [practical GUI checklist](GUI_RUNTIME_VALIDATION_CHECKLIST.md).

## Bug Fix

- A configured comparison with automatic comparison disabled now reports that setting as the non-start reason, rather than citing a successful Reference as a failure.
- Editing the analysis frame cap updates the visible execution preset. An unmatched value displays `自定义`; returning to 5000, 2500, or 0 restores the matching preset.

## Semantic Parity

- Standalone Analysis exposes the same RMSD reference choices as Project: `first_analyzed_frame` and `tpr`. The selection is frozen for each batch job and passed explicitly through its worker to the existing backend mode; single-input runs pass it as well.
- The first-frame choice means the first frame actually used after window and sampling selection. An unavailable TPR reference must fail clearly rather than silently changing the scientific definition.

## UI Scientific Wording

- Output help now states the two established contracts: blank single-input Output creates `analysis_standalone/`, while batch/dataset runs require an explicit total output root. Batch preflight blocks a missing root before worker start.
- Distance is labeled receptor–ligand center-of-mass distance (COM) in GUI and report. Contacts remain minimum atom distance/contact count, with distinct observable identity.
- H-bond wording specifies receptor–ligand inter-group bonds. RMSF wording encompasses the outputs actually offered, with report series labels retaining their specific meanings.

## UX Enhancement

- `立即运行比较` lets a user start a comparison after a completed, comparison-ready batch. It creates the existing `ComparisonRequest` and uses the existing worker and compatibility checks.

## Regression Protection

- Direct offscreen Qt tests cover output modes, RMSD choices and frozen request propagation, comparison non-start/status and manual action, labels, two-way execution presets, all-frame `0`, and ordinary/advanced checkbox mapping. Existing scientific geometry, SASA, comparison identity, stable dataset IDs, and batch architecture remain in scope of the Analysis/full suites.

## Validation boundary

- Version-synchronized focused GUI/release gates: **120 passed, 2 platform skips**; supported GUI: **266 passed**; Analysis: **874 passed, 13 skipped, 79 warnings**. Final full suite: **3,862 passed, 33 skipped, 86 warnings, 12 subtests passed in 967.68s**; `compileall` and version check passed. A CRLF-sensitive archive-test assertion found in a Git-archive extraction was corrected and passes under LF and CRLF trees.
- Source ZIP verified with **969 manifest files / 970 ZIP entries** and its extracted tree passed the full suite (**3,862 passed, 33 skipped, 86 warnings, 12 subtests passed**) plus compileall. Linux TAR.GZ verified with **915 entries**, matching SHA-256 sidecar and installer mode 0755. `GUI_BACKEND_SOURCE_GATE = PASS`; `GUI_RUNTIME_GATE = PASS` for automated real-PySide6 offscreen tests; the 18-step practical desktop walkthrough is pending.
- `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED / NOT RUN`: real GROMACS 2020.3 and modern runtime validation has not been performed. No release archive count, manifest result or SHA-256 is claimed yet.
- `ANALYSIS_IMPLEMENTATION_GENERATION` remains the V12 value. V13 exposes an existing RMSD scientific option through the GUI and changes wording/triggering, without a global scientific cache invalidation.
