# AutoGMX 0.6.04 Python and Release Validation Report

## Scope

AutoGMX 0.6.04 addresses a Windows access violation observed while a batch
analysis report was being finalized. The fix keeps terminal callbacks in the
GUI thread and freezes the originating dataset identity so a late signal from
an earlier serial item cannot complete the next item.

## Validation record

- Targeted analysis, dataset, panel, and worker-lifetime tests: **54 passed,
  4 skipped** (the skips are Windows symlink-permission guards).
- Added real Qt thread-affinity integration test plus worker-lifetime tests:
  **9 passed**.
- Main-window title/version regression and release contracts: **12 passed**.
- Final complete-suite run: **1581 passed, 4 skipped, 1 flaky failure** in the
  pre-existing VMD box-preview debounce test. That test passed alone in a fresh
  project-owned temp directory (**1 passed in 1.77s**), confirming an
  environment-sensitive timing failure unrelated to this release.
- An earlier complete-suite run before the final relay refinement reached **1575 passed,
  4 skipped, 4 failed**. Three failures were stale test doubles missing
  `setProperty/property`; the remaining checkpoint replacement failure passed
  when rerun alone in a fresh project-owned temp directory.
- After the relay refinement, the affected GUI and thread tests passed together
  (**9 passed**). The title test was first confirmed failing against the old
  title, then passed after the implementation.

## Scientific boundary

No MD input, trajectory, topology, GROMACS command, analysis algorithm, PBC
policy, multimer selection, residue-selection default, or plot-unit behavior is
changed by this maintenance release.

## Package

The source archive is built with the self-verifying archive builder and the
final SHA256 is supplied in the adjacent `.sha256` sidecar. The archive is
kept separate from the historical 0.6.03 package.
