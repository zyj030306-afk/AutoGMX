# AutoGMX v0.6.25 intermediate reuse design

Date: 2026-09-28. Approved source of requirements: the user supplied `AutoGMX_v0.6.25_Scientific_Intermediate_Reuse_V14.2.md` and explicitly requested source review, implementation and validation. The [pre-repair audit](../../updates/ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md) records where the v0.6.24 source confirms or limits its claims.

## Choice of approach

Three approaches were considered. A permanent on-disk cache would duplicate CommandRunner checkpoints and require a new invalidation protocol. A process-global dictionary would risk carrying stale content across runs and workers. The selected approach is narrow run-scoped reuse: the existing analysis entry points own the lifetime, immutable file/stat identity gates every reuse, and CommandRunner keeps its own bounded fingerprint registry. Standalone report use remains possible without an active reuse context.

## Correctness and data flow

`choose_analysis_sampling()` remains the plan owner and exposes both source interval count and planned stride. Standalone and Pipeline pass that stride unchanged to the heavy trajectory materializer. Preprocessing always performs full selected-interval PBC reconstruction and fitting first. The heavy materializer applies `-skip` only to the fitted aligned trajectory, reads actual sampling evidence, and refuses a known output over the requested cap. A cap of zero remains full-frame mode. Geometry metrics, including `mdmat`, continue to consume GeometryAnalysisTrajectory; PCA, clustering, DCCM and their FEL descendants consume the heavy aligned trajectory. Human-facing text and report frame-source records must state this per observable.

## Reuse boundaries

- Exact scientific hashes remain full SHA-256. A run-scoped registry keys by resolved path, file identifier, size and nanosecond timestamps, checks stat before/after reading, and invalidates successful CommandRunner outputs. Its digest values are byte-for-byte identical to uncached hashing.
- Bounded CommandRunner fingerprints preserve the existing checkpoint record, sampled/full strategy, schema and migration behavior. The runner owns a separate registry keyed additionally by strategy parameters and invalidates outputs after a command writes them.
- Already collected aligned trajectory timestamps feed actual sampling and first-frame reference metadata after file identity verification. The first-frame coordinates and NPZ artifact are still read and checked. Raw sampling inspection remains lazy.
- The SASA geometry validator still checks each output's actual command and surface membership. Only the costly materialized compactness validation may be memoized for the same immutable spatial input/topology/source/assembly definition. Isolated components retain individual verdicts while a batch scans Geometry once.
- First-frame RMSD requests group only when effective trajectory, reference, fit atom membership, fit masses and weighting agree. The fit transform is computed once per compatible group and frame; each measurement keeps its own XVG and provenance. TPR-reference RMSD remains GROMACS based.
- NDX and XVG parsing use run-scoped immutable snapshots or copy-on-read. FEL surface sharing requires exact source, columns, bin count, temperature and second-source identity; custom definitions compute separately. PCA projection itself is already shared.

## Failure and validation behavior

An identity mismatch recomputes. A file mutation during a hash or a known capped-output overrun fails closed. Invalid scientific evidence is never converted to success by a cache hit. All numerical, selection, PBC, fit, trust, planned/realized definition and comparison contracts remain in place. Multi-term `gmx energy` and multi-output `gmx sasa` remain on their existing paths until real GROMACS 2020.3 and modern-version evidence demonstrates exact artifact/provenance parity. No new scheduler or persistent cache is introduced.

Focused tests will cover the 100001/5000 handoff, full-frame/PBC behavior, registry invalidation and serialization, trajectory/reference identity, SASA and component verdicts, RMSD/FEL numerical equivalence, parse copy isolation, and forbidden cross-observable sharing. Then the Analysis suite, full pytest, compileall, version check and both archive qualifications run in order. Real GROMACS/HPC validation remains `USER_VALIDATION_REQUIRED` until actually performed.
