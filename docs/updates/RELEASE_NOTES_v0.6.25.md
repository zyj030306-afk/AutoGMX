# AutoGMX v0.6.25 — Analysis Scientific Intermediate Reuse V14.2 + SASA Validation V14.3

## SASA validation closure

- Complex-context SASA now separates common spatial geometry proof from per-output binding. Under one verified spatial scientific identity, the first consumer executes the expensive geometry/compactness validation and later consumers reuse the immutable verdict; output selection, subset membership, command, probe/ndots and observable digest remain independent.
- The V14.3 fixture measured the pre-repair outer path as 9 geometry requests for 3 successful outputs, with 1 actual compactness execution from the existing V14.2 memo. The repaired path is 3 geometry requests for 3 output bindings, 1 common geometry execution and 2 common cache hits; no validation frames or scientific thresholds were removed.
- VdW warnings are aggregated fail-closed as `INVALID > SUSPECT > VALID`; a later geometry success cannot overwrite `SASA_RESULT_SUSPECT` or an invalid geometry result.
- Compactness validation prepares outside membership, component indices and representative memberships once; each frame reads source/output positions once and reuses the arrays for non-surface, translation, pair-distance and representative-contact checks. The triclinic minimum-image algorithm and numerical criteria are unchanged.
- Scientific validation has a throttled `SCIENTIFIC_VALIDATING` substage and polls the existing cancellation path at hash blocks and bounded frame intervals. Cancelled/partial results are not cached; completed GROMACS artifacts and checkpoints remain resumable.

## Corrected frame-set materialization

- The Standalone and post-MD Pipeline entry points now pass the source interval frame count and canonical stride to the heavy materializer. For 100001 source frames and cap 5000, the planned stride is 21 and expected output 4762; the heavy `gmx trjconv` command now receives `-skip 21` after the full PBC/fit chain. A measured output over the cap fails with `SAMPLING_CAP_NOT_REALIZED`; an unreadable capped-output count fails with `SAMPLING_EVIDENCE_UNAVAILABLE`.
- Geometry, Aligned, SASA and receptor-relative ligand trajectories retain separate scientific roles. Only PCA, clustering and DCCM use the capped heavy aligned trajectory; FEL derives from PCA. `mdmat` remains on Geometry. A cap of zero retains all frames.
- Command provenance now hashes the command's actual `-f` trajectory. A heavy command is not assigned the digest of its unsampled aligned parent.

## Verified reuse within one run

- Exact full-content SHA-256 and bounded checkpoint fingerprints have separate mutation-aware registries. Checkpoint schema and large-file sampling strategy are unchanged. The persistent sampling-plan cache now keys on exact trajectory and topology content identities, not bounded XTC samples.
- Existing aligned role timestamps feed actual sampling evidence and effective first-frame reference metadata. The first-frame coordinates are still read to create the reference.
- The expensive SASA compactness verdict is reused only under unchanged spatial/topology/source/membership identity. Output-specific subset, command, probe/ndots, digest and trust checks remain independent.
- Compatible first-frame RMSD requests share a trajectory pass and fit transform; different trajectory/fit groups remain isolated. Isolated component-whole checks can share a Geometry pass with independent verdicts. NDX, XVG and exact-definition FEL intermediate reuse is run-scoped.
- Reports include measured trajectory source/frame records and observed reuse counters; unknown values remain explicitly unknown. A positive frame cap fails closed if its materialized count cannot be measured, including after a pre-inspection full-frame fallback. GUI and active documentation describe the heavy-only cap.

## Cache and validation boundary

The implementation generation changes to `v0.6.25-analysis-sampling-reuse-v14` because corrected capped materialization can change PCA, clustering, DCCM and FEL numerical inputs. Pure I/O reuse is not the reason for the bump. The existing broad cache reset is an architectural consequence, not a claim that all 0.6.24 results are scientifically invalid.

Multi-term `gmx energy` and multi-output `gmx sasa` optimizations remain disabled because exact GROMACS 2020.3/modern-version artifact and provenance equivalence has not been demonstrated. No new scheduler or persistent cache was added. Source/archive qualification is documented in the [V14 final report](ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md) and [V14.3 SASA report](SASA_VALIDATION_REUSE_V14_REPORT.md). `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED` until the [real-workload checklist](REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md) is executed on the user's environment.
