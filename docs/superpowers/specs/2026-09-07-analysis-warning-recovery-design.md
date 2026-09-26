# Analysis Warning Recovery Design

## Goal

Make standalone analysis robust to common GROMACS output variations and chemically inapplicable selections while preserving raw inputs and numerical provenance.

## Scope

1. Accept `gmx anaeig -2d` XVG files containing only PC1 and PC2 columns. The plotting and free-energy paths will treat two-column data as a coordinate pair and will not invent simulation-time values.
2. Keep hydrogen-bond analysis explicitly `not-applicable` when a selected ligand has no detectable donor or acceptor atoms. The existing diagnostic remains in the summary/report, while avoidable fallback commands are not attempted.
3. Keep trajectory-animation failures recoverable: numerical outputs and reports complete, and a diagnostic JSON identifies the failing read stage and input trajectory.

## Non-goals

- Do not rewrite or repair an invalid XTC/TRR file.
- Do not fabricate time columns for PCA data.
- Do not suppress genuine GROMACS failures unrelated to missing hydrogen-bond chemistry.

## Validation

## Completion audit (2026-09-07, user requested all reported issues)

- Native Windows XDR Unicode-path failure reproduced with byte-identical valid XTC files. Use scoped read-only ASCII aliases (hard link, cross-volume copy fallback); close the reader before removing aliases. Never change cwd or edit input trajectories. An unavailable ASCII TEMP directory remains an actionable diagnostic.
- PCA two-column support must cover both pipeline surface generation and standalone surface-only selection, CSV headings, coordinate-only statistics, and explicit caller-selected column indices. Increment standalone cache schema to prevent reuse of incomplete reports from the same application version.
- Distance selections contain one COM pair each. Prefer probed `-oav`, which writes selection legends, instead of `-oall`, which GROMACS 2025.1 deliberately leaves without legends. Keep strict legend matching and conservative fallback for older builds.
- Hydrogen-bond preflight uses explicit TPR elements and verified index membership. Skip only confirmed C/H-only selections; missing element data or contradictory candidates require legacy verification, not an unsupported chemical conclusion. No original TPR is rewritten.
- `help do_dssp` exit 2 is capability discovery, not a failed DSSP calculation: both user logs show subsequent `dssp` exit 0. Preserve the raw diagnostic rather than falsifying command success.
- User F:\\gromacsWin project is not present on this host. Native synthetic XTC/MP4 verification does not substitute for rerunning the user's real system. Existing VMD 2 alpha compatibility remains covered by regression tests.

Unit tests will cover two-column PCA plotting/landscape input, donor/acceptor inapplicability handling, and the existing animation recovery path. The release archive will be rebuilt and extracted into a temporary directory to verify that all fixes and tests are included.
