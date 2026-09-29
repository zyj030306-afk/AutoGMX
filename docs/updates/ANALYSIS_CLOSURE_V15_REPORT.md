# AutoGMX v0.6.26 Analysis Closure V15 — Validation Report

Date: 2026-09-29. Source baseline: v0.6.25 commit `89ee98c`.

## Completed source-level checks

- Final targeted regression group (V15 closure, V14.3 SASA, V14 reuse, V10 periodic assembly, command checkpoints and migration, release identity/versioning/builders, compatibility/source-scan checks): **174 passed, 2 skipped**, 12 MDAnalysis `PendingDeprecationWarning` notices. Both skips are POSIX permission preservation checks, which do not apply on Windows.
- `python packaging/versioning.py check`: **PASS**, version `0.6.26`.
- `python -B -m compileall -q analysis workflow packaging tests`: **PASS**.
- Full repository pytest was started but interrupted at approximately 14%; it has no complete-suite result. The focused group above was rerun to completion after the interruption.
- Reviewed source ZIP: `dist/AutoGMX-Source-v0.6.26.zip`, **996 manifest files**; archive manifest and every file size/SHA-256 verified by the builder.
- Linux TAR.GZ: `dist/v0.6.26/AutoGMX-Linux-v0.6.26.tar.gz`, **942 entries**, single expected top-level directory, no absolute or parent-traversal paths, and required V15 records present; the generated sidecar SHA-256 matches the archive.

## Evidence and remaining gate

The new regressions cover actual heavy `-f` identity in outcome and per-output provenance, DCCM without PCA, measured clustering frames, warning-preserving checkpoint resume, legacy diagnostic-unknown SASA trust, Windows XVG mutation, GUI physical counters, component/handoff cancellation, selected-bond connectivity, and real small-trajectory SASA/PBC fixture behavior. The periodic assembly work reduction preserves its original coordinate source and disjoint component partition, but no production wall-time improvement has been measured.

One validation-only bottleneck was observed: the old whole-repository `rglob` source check traversed hundreds of ignored historical pytest directories. It was replaced with a pruned source walk, and three historical release tests now check their required files directly. The source-scan regression and three release modules passed locally; this avoids treating scratch data as release source without weakening required-path checks.

Real GROMACS 2020.3 and modern GROMACS runs, the user's approximately 8 GB XTC, desktop progress display, and target Linux/HPC throughput were not available in this source environment: **USER_VALIDATION_REQUIRED / NOT RUN**. Do not interpret source tests or archive checks as those runtime gates.
