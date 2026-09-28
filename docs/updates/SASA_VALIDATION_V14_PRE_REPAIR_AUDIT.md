# AutoGMX v0.6.25 V14.3 SASA validation pre-repair audit

Date: 2026-09-28. Baseline is the current V14.2 working tree before shared outer-geometry reuse. The trust-reducer helper had been added when the fixture was measured, but it does not change geometry, compactness or SHA call paths. This is a tiny synthetic MDAnalysis/GROMACS-fake fixture, not the user's 120,000-atom, 8 GB run.

## Measured fixture

`tests/test_analysis_v14_3_sasa_validation.py::test_pre_repair_count_three_complex_outputs` wraps the existing successful V10 standard-analysis fixture and opens the same run-scoped SASA/strong-file registries used by the normal invocation. Its first valid `run_standard_analyses()` call produces complex, receptor and ligand-in-complex SASA outputs. The later invalid-assembly call in the inherited fixture is excluded from these counts.

| Work unit | Pre-repair count | Evidence boundary |
| --- | ---: | --- |
| Successful complex-context outputs | 3 | Measured outcome records. |
| `sasa_geometry` validator requests | 9 | Instrumented `SASASurfaceGeometryValidator.validate()`; three per output. |
| Compactness requests | 9 | `SASASpatialValidationMemo.requests`. |
| Actual compactness validator executions | 1 | `SASASpatialValidationMemo.actual_runs`; existing V14.2 reuse already works. |
| Exact SHA requests, all files | 68 | `StrongFileIdentityRegistry.requests`; includes other standard-analysis consumers. |
| Actual exact full-file reads, all files | 3 | Earlier `StrongFileIdentityRegistry.actual_full_reads` snapshot. Per-file names were not recorded then, so the file-level attribution is unknown. |
| SASA trajectory full scans | 1 | Source-inferred from one actual compactness execution, which opens and iterates the materialized trajectory; not separately reader-instrumented. |
| Source trajectory full scans | 1 | Source-inferred from the same compactness execution; not separately reader-instrumented. |
| GROMACS `sasa` wall time | Not measured | Fixture runner writes XVG text and does not invoke GROMACS. |
| Validation-only wall time | Not measured | Pytest duration includes fixture construction, hashing, other analyses and assertions. |

## Classified findings

- `CONFIRMED_DUPLICATE_VALIDATION`: `run_sasa_output()` performs one geometry request and `record_outcome()` repeats it for the common outcome and detail. V14.2 memo already prevents duplicate compactness scans in this fixture, but the outer validator, file identity lookups, binding and metadata work still repeat 9 times.
- `CONFIRMED_HOT_LOOP_WASTE`: compactness constructs outside indices and component arrays in the frame loop, reads the source frame per component, and materializes full output positions repeatedly.
- `CONFIRMED_VALIDATION_STATE_BUG`: `record_outcome()` previously assigned a later geometry success over an earlier GROMACS VdW `SASA_RESULT_SUSPECT`. The new reducer's isolated unit tests cover precedence; outcome integration remains a final gate.
- `CONFIRMED_PROGRESS_VISIBILITY_GAP`: command progress is emitted by `AnalysisProgressRunner.run()`, but direct Python validation has no corresponding substage.
- `CONFIRMED_CANCELLATION_GAP`: compactness frame iteration does not poll the existing runner cancellation state.
- `SAFE_RUN_SCOPED_REUSE`: the existing spatial memo and strong SHA registry already avoid repeated compactness scans and physical hashes for stable artifacts; extend these boundaries rather than adding a path-only or persistent cache.
- `SCIENTIFICALLY_REQUIRED_WORK`: full-file exact SHA on a new identity, every selected validation frame once, source/output coordinate comparison, representative contacts, pairwise small-component geometry, output membership and command binding all remain necessary.
- `OPTIONAL_PROFILE_DRIVEN_OPTIMIZATION`: rewriting `_minimum_image()` or vectorizing contact checks is excluded without real profile and exact-equivalence evidence.

Without the live F: drive log or process identity, this audit does not assert whether the user's current CPU load is in Python or GROMACS.
