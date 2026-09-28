# AutoGMX v0.6.25 — SASA V14.3 performance evidence

This report contains work counts, not a claimed real-world speedup. The user's 120,000-atom/8 GB task and its F: drive log were unavailable for measurement.

| Work unit | Before V14.3 (tiny three-output fixture) | After V14.3 (same fixture) | Boundary |
| --- | ---: | ---: | --- |
| Complex-context SASA outputs | 3 | 3 | No command coalescing. |
| Outer geometry requests | 9 | 3 | One output binding per observable; `record_outcome()` uses an identity-bound handoff. |
| Common geometry executions | No separate common-geometry counter; 9 outer requests | 1 | One unchanged spatial identity; the pre-repair 9 is not a count of physical trajectory scans. |
| Common geometry memo hits | 0 | 2 | Later receptor/ligand output selections. |
| Compactness logical requests | 9 | 1 | Existing V14.2 memo already made pre-repair physical compactness executions 1. |
| Compactness physical executions | 1 | 1 | V14.3 reduces outer work, not an already-memoized physical scan in this fixture. |
| Exact SHA requests across scoped standard analysis | 68 | 75 | Logical requests include output binding and stronger V14.3 evidence-key checks; these are not full-file reads. |
| Actual full SHA reads across scoped standard analysis | 3 | 4 | Final fixture names: source XTC, topology GRO, index NDX and SASA TRR, once each. The earlier pre-repair snapshot did not record per-file names, so this row is not a controlled per-file delta. |
| SASA/output and source trajectory full scans | 1 each, source-inferred | 1 each, source-inferred | Separate reader-open counters are not yet instrumented; no fabricated count. |
| Outside-index construction | Per frame × compactness execution | Once per compactness execution | No change in membership definition. |
| Source frame access | Outside comparison plus each component, source-inferred | Once per validated frame, source-inspected | All checks use the same materialized positions; a separate reader-access counter was not run. |
| Output full float64 materialization | Anchor/outside/components/contacts, source-inferred | Once per validated frame, source-inspected | Views are reused; a separate NumPy allocation counter was not run. |

The full-file SHA-256 algorithm is unchanged and the run-scoped registry is mutation-aware. The frame evidence and time/membership digests are recomputed before a cache hit, so more cheap CPU work may occur per request; no wall-time speedup is claimed. No validation frames, `2e-3` coordinate threshold, representative-contact checks, small-component pair distances, minimum-image tie semantics, GROMACS `sasa` flags, or XVG values were dropped or altered. A future real profile may justify further contact-kernel optimization, but this release does not vectorize `_minimum_image()`.
