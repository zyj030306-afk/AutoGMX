# AutoGMX v0.6.25 real GROMACS/HPC performance validation checklist

Status: `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED`. This template has no fabricated timings or production results. Run it on a copy of the user's real project with GROMACS 2020.3 and, separately, a modern supported version. Preserve the original TPR/XTC/EDR/index and production checkpoints.

Representative workload: approximately 120,000 atoms, 8 GB XTC, 200 ns, `max_analysis_frames=5000`, all applicable Analysis modules selected. Record exact GROMACS build, machine, storage, filesystem, job scheduler and AutoGMX commit/package SHA before each run. Use the same inputs and selection to compare v0.6.24 and v0.6.25; do not compare runs with different force fields, time windows or module selections.

## Identity and scientific result checks

| Item | v0.6.24 | v0.6.25 | Evidence file / note |
| --- | --- | --- | --- |
| Source TPR/XTC/EDR/NDX SHA-256 |  |  |  |
| Selected interval frame count |  |  |  |
| Planned stride and expected heavy frames |  |  |  |
| Materialized heavy trajectory actual frames |  |  |  |
| Geometry trajectory actual frames |  |  |  |
| Aligned trajectory actual frames |  |  |  |
| SASA trajectory actual frames |  |  |  |
| RMSD actual frames and reference identity |  |  |  |
| PCA, clustering, DCCM actual frames |  |  |  |
| `mdmat` actual frames and Geometry path |  |  |  |
| PBC reconstruction commands before heavy `-skip` |  |  |  |
| FEL surface/basin numerical comparison |  |  |  |
| SASA complex/isolated definitions and verdicts |  |  |  |
| Trust/provenance/comparison outcomes |  |  |  |

For each important metric, inspect `tables/analysis_frame_sources.json`, the Markdown report, its command `-f` input, and `analysis_summary.json`. A measured capped heavy count above 5000 must fail with `SAMPLING_CAP_NOT_REALIZED`; an unavailable count is not a PASS. Verify that original PBC commands contain no `-skip` before `nojump` and that `mdmat` still uses Geometry. Old capped-heavy results may legitimately differ because v0.6.24 could have used all fitted frames; unchanged full-frame and role-distinct results should not be called invalid solely due to cache-generation changes.

## I/O and performance measurements

| Item | v0.6.24 | v0.6.25 | Measurement source |
| --- | --- | --- | --- |
| Exact SHA physical full reads and bytes |  |  | `tables/analysis_reuse_summary.json`, I/O trace |
| Bounded fingerprint physical reads and bytes |  |  | Same summary / checkpoint trace |
| Trajectory metadata full scans |  |  | Instrumented trace if available |
| SASA compactness actual runs |  |  | Reuse summary / validator trace |
| RMSD requested series and trajectory passes |  |  | Reuse summary |
| Component-whole Geometry passes |  |  | Reuse summary |
| NDX and XVG actual parses |  |  | Reuse summary |
| FEL surface calculations |  |  | Reuse summary |
| GROMACS command launches / checkpoint hits |  |  | Reuse summary, commands.log |
| Analysis cache hits |  |  | analysis_summary.json |
| Wall time |  |  | Scheduler/time log |
| CPU time |  |  | Scheduler/time log |
| I/O bytes and wait |  |  | Scheduler/OS counters |

Do not interpret source-level reduction counts as measured wall-time speedup. Run warm-cache and cold-cache trials separately. Record any failure, cancellation, overwritten artifact, output digest mismatch or missing capability evidence verbatim. Multi-term `gmx energy` and multi-output `gmx sasa` remain disabled in this version, so no GROMACS-command reduction from those proposed optimizations should be claimed.

## Sign-off

- GROMACS 2020.3 execution date / binary SHA: ______
- Modern GROMACS execution date / binary SHA: ______
- HPC host and job identifiers: ______
- Input file checksums: ______
- Scientific comparison reviewer: ______
- Performance measurement reviewer: ______
- `SCIENTIFIC_RUNTIME_VALIDATION_GATE`: `USER_VALIDATION_REQUIRED` until all checks have measured evidence and reviewer sign-off.
