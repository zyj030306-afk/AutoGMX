# AutoGMX v0.6.26 — Analysis Closure V15

## Correctness and recovery

- Each command-backed metric records the resolved command's real `-f` trajectory path and exact SHA-256 in outcome and per-output provenance, including PCA, DCCM and clustering on the materialized heavy trajectory.
- The shared covariance options are prepared when PCA or DCCM is enabled, so DCCM-only runs no longer depend on PCA variables. Clustering distinguishes measured heavy frames from estimated output frames.
- New completed-command checkpoints preserve stdout and stderr. On resume, the original GROMACS Van der Waals-radius warning remains available to SASA trust assessment. A pre-v0.6.26 checkpoint lacking diagnostics is still reusable for MD crash recovery; such a SASA result is `SUSPECT` with `SASA_COMMAND_DIAGNOSTICS_UNAVAILABLE` unless an explicit radius warning yields `SASA_RESULT_SUSPECT`.
- On Windows, an XVG file whose ChangeTime cannot be read is reparsed rather than cached under a weak stamp. GUI reports use the wrapped runner's actual command and fingerprint counters.

## Equivalent bounded-work improvements

- Component-whole validation reports checked frames and checks cancellation during setup and at bounded frame intervals. It does not query trajectory length merely to create a progress denominator, avoiding a possible extra large-XTC metadata scan. Spatial identity token creation/reuse exposes hash progress and cancellation. Cancelled validation is not published as a complete verdict.
- Component geometry converts only the selected atoms to float64 each frame and inspects bonds incident to the selected atoms. SASA/PBC assembly converts the full source coordinates once per frame and reuses that immutable original for disjoint component imaging and residual evidence; invariant anchor indices and each frame's anchor velocity center are also computed once. Existing fixture verdicts and spatial evidence are covered by regression tests; real-workload wall-time benefit is not claimed.
- No batch GROMACS `energy`/`sasa` command rewrite or persistent scientific cache was introduced, because cross-version numerical and artifact parity has not been established.
- An exact command-checkpoint hit no longer enumerates all historical checkpoint files. Cross-version candidate scanning still occurs after an exact miss, retaining recovery semantics.
- Source-compatibility tests prune ignored pytest/build workspaces before walking files, and historical release tests check their required paths directly rather than recursively enumerating the whole checkout. These only change validation work, not packaged source or scientific results.

## Validation boundary

Source tests, archive verification, and limitations are recorded in [the V15 report](ANALYSIS_CLOSURE_V15_REPORT.md). The analysis generation changes to `v0.6.26-analysis-closure-v15` because previous provenance and resumed-SASA trust could be wrong. Real GROMACS 2020.3/modern, the user's approximately 8 GB XTC and target HPC throughput remain `USER_VALIDATION_REQUIRED`.
