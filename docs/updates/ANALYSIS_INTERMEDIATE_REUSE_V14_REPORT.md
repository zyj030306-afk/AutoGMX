# AutoGMX v0.6.25 — Analysis Scientific Intermediate Reuse V14.2 source report

V14.3 SASA validation closure is part of the same v0.6.25 source qualification. See [the SASA pre-repair audit](SASA_VALIDATION_V14_PRE_REPAIR_AUDIT.md), [reuse/source report](SASA_VALIDATION_REUSE_V14_REPORT.md), [performance report](SASA_VALIDATION_PERFORMANCE_REPORT.md) and [real runtime checklist](REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md). The combined full-suite and archive results are recorded below; real scientific-runtime validation remains a separate user gate.

Date: 2026-09-28. Baseline: v0.6.24 commit `e31ddde`. This report distinguishes source inspection and synthetic/fixture tests from a real GROMACS 2020.3 or HPC run. The [pre-repair audit](ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md) records the v0.6.24 source evidence; the [performance report](PERFORMANCE_REUSE_V14_REPORT.md) records work counts, not invented speedups.

## Gates and evidence boundary

| Gate | Current result |
| --- | --- |
| `ANALYSIS_REUSE_SOURCE_GATE` | **PASS** for the source-level checks below, including the clean-extraction full suite and archive structure. |
| `SCIENTIFIC_RUNTIME_VALIDATION_GATE` | **USER_VALIDATION_REQUIRED / NOT RUN.** No real GROMACS 2020.3/modern executable or 120,000-atom, 8 GB XTC, 200 ns HPC workload was run here. |
| Multi-term `gmx energy` / multi-output `gmx sasa` | **NOT ENABLED / NOT VERIFIED** without version-specific artifact and provenance equivalence evidence. |

## Review follow-ups applied before final qualification

- The sampling-plan cache is now schema v3 and keyed by exact trajectory and topology content identities. It no longer uses a bounded checkpoint-style fingerprint for a large XTC; same-size/restored-mtime replacements cannot retain a stale plan stride.
- Any positive heavy-analysis frame limit now requires a measured materialized frame count, including when preliminary frame inspection fell back to the full trajectory. Unknown evidence fails with `SAMPLING_EVIDENCE_UNAVAILABLE`; explicit full-frame mode (`max_analysis_frames=0`) is unchanged.
- `analysis_reuse_summary.json` now exposes cache-hit counters required by V14.2; trajectory-metadata scan counters remain explicit `null` because they are not instrumented.

Source and synthetic tests can verify routing, identities, numerical fixture equivalence and fail-closed checks. They cannot establish real GROMACS materialization, production wall time, or production scientific equivalence. The [real-workload checklist](REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md) is the separate user gate.

## Required V14.2 answers

### Sampling and metric scope (1–11)

1. **Confirmed.** In v0.6.24, the capped heavy path could return the full fitted trajectory despite a capped plan.
2. **Yes.** Standalone and Pipeline passed `estimated_analyzed_frames` (output estimate) as the materializer's source-frame estimate.
3. `choose_analysis_sampling()` owns the canonical plan; its source interval count, stride, output estimate and time window are passed to the materializer.
4. The 100001/5000 fixture plans stride 21, output estimate 4762, and asserts `gmx trjconv ... -skip 21` on the fitted input. This is command/fixture proof, not an actual 100001-frame GROMACS run.
5. A known materialized count above 5000 raises `SAMPLING_CAP_NOT_REALIZED`; a missing/unreadable count raises `SAMPLING_EVIDENCE_UNAVAILABLE` whenever a positive frame limit was requested, including a pre-inspection full-frame fallback. The 4762/100001 fixture checks the capped branches; a real heavy output count is **not yet measured**. An unavailable count is never replaced by the 4762 estimate or reported as a successful capped run.
6. Yes. The raw selected interval is reconstructed at full temporal resolution; `-skip` is absent from whole/cluster/nojump/center and is applied only after fit for heavy analysis.
7. Yes. `max_analysis_frames=0` remains full-frame, stride 1, without a `heavy_uniform.xtc` command.
8. Both entry points pass the same plan owner fields (`source_interval_frame_count`, `planned_stride`) to the same materializer. The source-wiring and plan fixtures pass; no separate production run of both entry points is claimed.
9. The cap governs PCA, clustering, DCCM and FEL derived from the PCA projection; it does not globally cap RMSD, RMSF, SASA, H-bond, Distance, Contacts or `mdmat`.
10. Yes. Current GUI, README and scientific report describe the heavy-only scope and full-PBC-before-sampling order.
11. Yes. `mdmat` still consumes GeometryAnalysisTrajectory, not the heavy aligned trajectory.

### Exact and bounded file identity (12–20)

12. A fixed unchanged file is requested five times in the strong-registry fixture. Production source-XTC request count is workload-dependent and is emitted per run as `exact_sha_requests`.
13. Those five fixture requests perform **one** physical full-content SHA read. Production physical passes and bytes are emitted as `exact_sha_actual_full_reads` and `exact_sha_bytes_read`; no 8 GB result is claimed.
14. Yes. Scientific identity remains full-content SHA-256 over every byte.
15. Yes. The bounded fingerprint retains the v0.6.24 full/sampled strategy and serialized record; small/large fixture equality and invalidation are tested.
16. No permanent path-only digest cache was introduced. The run-local exact key checks resolved path, device/inode where available, size and high-resolution mutation times, checks identity before/after a miss, and invalidates CommandRunner outputs. Windows uses `FILE_BASIC_INFO.ChangeTime` because Python's Windows `st_ctime_ns` is creation time; if the stronger Windows token is unavailable, that call is not cached.
17. Yes. When aligned role evidence has a matching exact hash and complete timestamps, actual sampling derives from that evidence.
18. No second complete aligned timestamp scan is needed in that verified path; the fixture records one role-evidence reader opening before the derived result. A fallback scan remains if evidence cannot be verified.
19. No second *physical* full-content hash is performed in the scoped path; `capture_effective_first_frame()` requests exact identity through the strong registry and still reads first-frame coordinates. The fixture observes one physical trajectory hash read across role evidence and reference capture.
20. Yes on the synthetic TRR fixture: optimized and legacy reference identity, frame-sequence identity, first-frame digest, first/last time, frame count and NPZ coordinates/box match. Real GROMACS equivalence remains unrun.

### Scientific validation and numerical reuse (21–38)

21. The four-output synthetic SASA fixture requests spatial compactness validation four times; actual production requests are emitted per run.
22. The fixture executes the expensive compactness validator **once** for the unchanged spatial definition; production actual runs are emitted per run.
23. Yes, the common verified spatial artifact is shared by complex/receptor/two-ligand outputs in the fixture.
24. Per-output command, surface subset/membership, probe/ndots, observable digest and trust evaluation remain independent; only the materialized compactness result is memoized.
25. Yes. Changing the materialized SASA artifact, Geometry source, topology or surface-membership definition causes a miss/rerun in fixture tests.
26. The RMSD fixture requests three first-frame series.
27. Those compatible series use **one** trajectory pass; a differing trajectory is grouped separately by the caller.
28. Yes. The fixture shares the Backbone fit transform for the two compatible series on each of four frames; C-alpha self-fit is a different transform.
29. The batch receives one effective trajectory and groups transforms by exact fit membership/masses from one TPR. The caller partitions requests by trajectory path; receptor-relative ligand pose is not merged with aligned receptor RMSD. The synthetic fixture exercises different fit membership; production isolation remains subject to runtime validation.
30. Yes. Ligand pose RMSD keeps ReceptorRelativeLigandTrajectory when its image evidence is valid; missing/invalid image evidence is not silently replaced by aligned input.
31. Yes. A compatible two-component fixture performs one Geometry pass.
32. Yes. The same fixture retains independent valid/invalid component verdicts and details.
33. Yes. The unchanged NDX fixture parses once and preserves first-seen group order, one-based membership and copy isolation; edits invalidate the snapshot.
34. Yes. Existing PCA projection generation remains a single producer; no second PCA projection path was added.
35. Yes. FEL surface reuse requires matching source bytes, columns, bins, temperature, second-source identity and coordinate bytes. Definition changes miss the cache.
36. Yes on fixed numerical fixtures: free-energy grid and both edge arrays match the previous plot/basin formulas within the asserted tolerance. Actual plotting and basin consumers share one surface for the same 60-bin/temperature definition.
37. Yes. The unchanged XVG fixture parses once for two requests; each consumer receives an independent mutable copy, and file edits invalidate the cache.
38. Yes. `read_xvg()` and report generation retain uncached operation without an active analysis scope; report-specific tests run independently.

### Deliberate exclusions and contracts (39–58)

39. Multi-term `gmx energy` was not enabled: term order, units, legend, statistics and missing-term behavior have no real 2020.3/modern parity proof.
40. Multi-output `gmx sasa` was not enabled: selection-specific XVGs and command provenance have no real version-parity proof.
41. No real version capability evidence was produced for either optional optimization; both remain **NOT ENABLED / NOT VERIFIED**.
42. No. PCA Backbone covariance is not reused for DCCM C-alpha covariance.
43. Yes. Split-half PCA convergence still calculates independent half-window covariances; the full covariance is not substituted.
44. Yes. COM Distance, minimum-pair Contacts and H-bond remain separate observables and backend definitions.
45. Yes. Complex-context SASA and isolated-ligand SASA retain different trajectories, surface meanings and validation.
46. No. SASA spatial per-frame writer and ligand temporal-continuity writer remain separate; no merge or rollback was needed.
47. Yes. CommandRunner resume/checkpoint architecture is retained; a runner-local bounded registry only avoids repeated fingerprint reads.
48. Yes. Complete analysis cache is retained; no second persistent cache/scheduler was introduced.
49. Planned/realized definitions, per-output provenance, comparison compatibility and trust aggregation remain in their existing paths. The regression gate below is the source-level evidence; it is not a real scientific runtime claim.
50. Yes. `ANALYSIS_IMPLEMENTATION_GENERATION` is `v0.6.25-analysis-sampling-reuse-v14`.
51. The generation bump is due to corrected capped heavy input frame-set semantics, **not** pure SHA/parse/memo reuse.
52. The current broad generation gate intentionally invalidates old analysis cache entries, including v0.6.24 capped-heavy results that may have used full fitted frames. No per-observable cache redesign was introduced.
53. Yes. Invalidation is not proof that every old numerical result was wrong: full-frame runs and observables outside heavy sampling may remain scientifically valid.
54. In the 2048-byte exact-hash fixture, five unchanged requests change from five uncached full reads (10,240 bytes) to one (2,048 bytes): **8,192 duplicate bytes avoided**. This is a fixture count, not an 8 GB workload measurement.
55. The verified aligned timestamp path changes from role scan plus actual-sampling scan to role scan only (**2 → 1** source-level full scans). No production-wide trajectory-scan counter is instrumented.
56. The four-output SASA fixture changes compactness executions **4 → 1** for the same unchanged spatial identity; output-specific validation is not removed.
57. Existing analysis command families remain; corrected capped mode adds the heavy `trjconv -skip` command that v0.6.24 erroneously omitted. No production total command count or wall time is claimed.
58. Multi-term energy and multi-output SASA remain disabled for lack of real capability/equivalence proof; animation reuse was deferred.

### Final qualification (59–65)

59. Focused SASA/PBC tests: 127 passed, 6 MDAnalysis warnings on the current source before the final full-project gate. Checkpoint/GUI/release focused tests: 151 passed, 2 Windows-inapplicable POSIX permission tests skipped.
60. All Analysis tests: **918 passed, 13 skipped, 79 warnings** in 592.89 seconds on Windows/Python 3.14.5. The skips are principally unavailable Windows symlink privileges.
61. Final full pytest after the last production-source edit, on a clean source-ZIP extraction with a short Windows temp path: **3908 passed, 33 skipped, 86 warnings, 12 subtests passed, 0 failed**, in 975.07 seconds. An earlier full run on a clean extraction with a very long pytest temp path had two Windows path/temporary-environment failures; both passed individually with a short temp path and passed in complete short-path reruns. The dirty long-lived checkout's full run was interrupted during a recursive compatibility scan over historical scratch directories and is not counted as PASS.
62. `python -m compileall -q .`: **PASS** in the clean extracted source tree; no production-source edits followed this gate.
63. Source ZIP/Linux TAR.GZ archive qualification: source ZIP has **990 manifest files plus `source-manifest.json`**; Linux TAR.GZ has **936 regular files**. Internal ZIP manifest hashes/sizes, checksum sidecars, unique/safe paths, excluded cache/build directories and executable bits for the Linux installer/launcher/doctor/Slurm script all pass. The release builders reverify the final archives after this report update.
64. No real GROMACS 2020.3 or modern production analysis was run here.
65. `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED`.

## Source and archive qualification ledger

The source-level test gate passed in a clean extraction. The final archive hashes are carried by the adjacent `.sha256` sidecars (an archive cannot contain its own final byte hash without changing that hash). The source-level marker is **`AUTOGMX_V0625_INTERMEDIATE_REUSE_SOURCE_PASS`**. `AUTOGMX_V0625_FULLY_RUNTIME_VALIDATED` is prohibited until the real-workload gate is executed.

| Archive gate | Evidence |
| --- | --- |
| Reviewed source ZIP | `dist/AutoGMX-Source-v0.6.25.zip`; 990 manifest files, 991 ZIP entries including manifest; embedded SHA-256 and file-size verification passed. |
| Linux source TAR.GZ | `dist/AutoGMX-Linux-v0.6.25.tar.gz`; 936 unique regular-file entries; all paths stay under the release prefix and reject `..`; executable mode `0755` on `server/install_server.sh`, `server/run_autogmx.sh`, `server/doctor.sh` and `server/slurm/autogmx.slurm`. |
| External integrity | Each archive's adjacent `.sha256` sidecar matched its actual SHA-256 digest after build. The sidecars are the authority for final byte hashes, because recording those hashes inside the archive would change the archive. |
| Platform boundary | Windows could not execute native POSIX permission/symlink cases or a real GROMACS workload. Those remain explicit skips/user validation, not source-test failures. |
