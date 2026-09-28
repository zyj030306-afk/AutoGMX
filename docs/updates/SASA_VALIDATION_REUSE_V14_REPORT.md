# AutoGMX v0.6.25 — SASA Validation Reuse V14.3 source report

Date: 2026-09-28. This report covers the combined V14.2 working tree and the V14.3 SASA closure. It distinguishes measured synthetic fixtures, source inspection and unavailable real runtime evidence.

## Source gate status

| Gate | Status |
| --- | --- |
| `SASA_VALIDATION_REUSE_SOURCE_GATE` | **PASS** for the source-level checks in this report and the combined V14.2 archive ledger. Marker: `AUTOGMX_V0625_SASA_VALIDATION_SOURCE_PASS`. |
| `SCIENTIFIC_RUNTIME_VALIDATION_GATE` | `USER_VALIDATION_REQUIRED / NOT RUN`. |
| Real 120k-atom, 200 ns, ~8 GB GROMACS run | Not available in this environment; the user's F: drive/log was not accessible. |

## Measured duplicate-validation closure

The fixture `tests/test_analysis_v14_3_sasa_validation.py::test_pre_repair_count_three_complex_outputs` uses the existing successful three-output V10 SASA path. Before V14.3 outer reuse, it measured 3 produced complex-context outputs, 9 outer geometry requests, 9 compactness requests and 1 actual compactness execution. After the repair, it measures 3 output binding requests, 1 common geometry execution and 2 common geometry cache hits; compactness remains 1 actual execution. The pre-repair snapshot measured 68 exact-hash requests and 3 physical full reads across its standard-analysis path. The final fixture measures 75 requests and four physical reads, one each for source XTC, topology GRO, index NDX and SASA TRR. The old snapshot did not name its files, so this is not evidence of a per-file read regression or speedup. These are fixture counts, not an 8 GB production benchmark.

The common key includes exact topology/source/SASA file identity, device/inode/size/timestamps, SASA role and parent identity, surface and component membership digests, frame-mapping digest, image/assembly/PBC/component-reference/compactness policies and the V14.3 validation boundary. A path alone cannot hit. Common complete `VALID`, `SUSPECT` or `INVALID` results may be reused; cancelled or partial work cannot enter the memo. Per-output command path, surface subset, output membership, probe, `ndots`, observable digest and warning status remain independent. Isolated component-whole SASA remains separate.

## Scientific correctness and hot-loop answers

1. The measured V14.2 fixture requested `sasa_geometry` 9 times for 3 outputs; the repaired source requests the common proof once and performs 3 cheap bindings. Production totals depend on enabled outputs and failure paths.
2. `record_outcome()` no longer rescans geometry when it receives an identity-matched runtime handoff; without a handoff it still validates.
3. Output detail copies the completed verdict and runs cheap binding; it does not reopen trajectories for common proof.
4. Compactness changed from 9 logical requests/1 execution in the fixture to 3 common-proof requests/1 execution; V14.2 already memoized the compactness execution.
5–9. Full SHA and trajectory scan totals are run-dependent. The final fixture measured four physical full reads across all exact identities: one source XTC, one topology GRO, one index NDX and one SASA TRR. One compactness source/output pass is source-inferred from the one physical compactness execution; separate reader-open/seek counters were not instrumented.
10. Outside membership is prepared once before the frame loop.
11. Component atom arrays are prepared once before the frame loop.
12. Component and anchor representative memberships are prepared once; the representative-contact calculation itself remains per frame.
13. Output coordinates are materialized once per frame and reused by all components.
14. Source coordinates are read/materialized once per frame and reused by outside/component checks.
15. The box norm/tolerance base is computed once per frame and reused.
16. Representative-contact atom-pair and exact triclinic minimum-image decisions are unchanged.
17. Small-component internal pair-distance checks remain enabled for `1 < n <= 64`.
18. A VdW `SASA_RESULT_SUSPECT` is merged after geometry and cannot be overwritten by later success.
19. Aggregation is `INVALID > SUSPECT > VALID`; missing/unknown status fails closed.
20. `SASASpatialValidationMemo` binds file identity, role/parent, membership, frame mapping and all assembly policies; runtime callbacks are excluded.
21. Changing only output selection hits common proof and independently validates output membership.
22. Changing surface membership, file content or policy changes the key or fails closed and revalidates.
23. Isolated SASA remains on the Geometry/component-whole contract.
24–25. Cancel/progress callbacks live only in `SASAValidationRuntimeContext`; they are not serialized or hashed.
26. Existing runner cancellation is polled before validation, during exact-hash blocks, during frame-evidence digesting and every bounded frame interval in both frame-mapping and compactness loops.
27. The source contract is a maximum of `cancel_poll_frames` frames (default 16), plus the current hash block boundary; actual wall latency is workload-dependent.
28. Cancellation propagates and no result is stored by the common memo.
29. Successful command outputs/checkpoints are not removed. A Python-command surrogate fixture verifies cancel-after-command, checkpoint hit on resume and a new validation execution; real GROMACS resume remains unrun.
30. `AnalysisProgressRunner` emits `SASA <command>/<total> · 科学验证 <frame>/<total> 帧` as a substage, and SHA stages use byte/GiB units. A live GUI observation remains unrun.
31. Runtime progress is throttled to at most one event per 0.75 seconds, plus distinct start/final events.
32. No `gmx sasa` resolved command flags were changed.
33. XVG numerical calculation is untouched.
34. Existing V11 SASA/PBC fixtures remain scientifically equivalent in source-level tests: the latest focused SASA/PBC set passed 127 tests (6 MDAnalysis warnings).
35. Final full pytest after the last production-source edit, on clean extracted source with a short Windows temp path: **3908 passed, 33 skipped, 86 warnings, 12 subtests passed, 0 failed** in 975.07 seconds. An earlier complete run with a very long temp path had two Windows path/temporary-environment failures; both passed in isolation with a short path and in complete short-path reruns.
36. `python -m compileall -q .` passed in the clean extracted source tree after the last production-source edit.
37. Real GROMACS 2020.3 was not run here.
38. `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED`.

The earlier V14.2 sampling, identity, RMSD, component-whole, NDX/XVG and FEL repairs remain part of this same v0.6.25 source qualification. No GitHub push is included.
