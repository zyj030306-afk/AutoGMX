# AutoGMX v0.6.24 — GUI Contract Closure V13 (candidate)

This document describes the v0.6.24 candidate while the checked source still reports **0.6.23**. See the [V13 evidence report](GUI_CONTRACT_V13_REPORT.md) and [practical GUI checklist](GUI_RUNTIME_VALIDATION_CHECKLIST.md). Release version synchronization and archive qualification are subsequent steps.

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

- Focused V13: **62 passed**; supported GUI: **266 passed**; Analysis: **874 passed, 13 skipped, 79 warnings**. Full suite on the byte-preserving source copy: **3,862 passed, 33 skipped, 86 warnings, 12 subtests passed in 1017.14s**; `compileall` exited 0. A CRLF-sensitive archive-test assertion found in a separate Git-archive extraction was corrected; the affected test passes under both LF and CRLF source copies. The final version-synchronized suite and archive checks remain required.
- `GUI_BACKEND_SOURCE_GATE = PASS` for the tested v0.6.23 source identity. `GUI_RUNTIME_GATE = PASS` for automated real-PySide6 offscreen tests; the 18-step practical desktop walkthrough is pending.
- `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED / NOT RUN`: real GROMACS 2020.3 and modern runtime validation has not been performed. No release archive count, manifest result or SHA-256 is claimed yet.
- `ANALYSIS_IMPLEMENTATION_GENERATION` remains the V12 value. V13 exposes an existing RMSD scientific option through the GUI and changes wording/triggering, without a global scientific cache invalidation.
