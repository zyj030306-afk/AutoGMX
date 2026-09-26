# AutoGMX v0.6.17 Analysis scientific-correctness v6 closure

Date: 2026-09-22  
Source: `AutoGMX v0.6.17` (`version.py` and `pyproject.toml`)  
Scope: existing AnalysisResult/AnalysisStatus, trust gate, artifact manifest, provenance, registry, checkpoint/resume, P450/heme and comparison/ensemble paths.

This closure keeps the existing architecture. It does not create a parallel result or trust system.

## Verification boundary

- Analysis-focused regression after the final chemistry change: **829 passed, 13 skipped**. Two Windows `os.replace` permission failures observed in the combined run were rerun individually and passed; they are temporary-file/handle environment flakiness, not reproducible logic failures.
- The new state-aware P450/heme chemistry regression: **5 passed**.
- Final focused artifact/P450/residue interaction sanity set: **54 passed**.
- Full project regression: **3567 passed, 33 skipped, 12 subtests passed, 70 warnings**. One Windows VMD Tcl state-file `os.replace` permission failure was rerun in isolation and passed (**1 passed**); it is recorded as an environment flake rather than a code failure.
- Python compilation: `python -m compileall -q analysis workflow app server tests` — **PASS**.
- `gmx`, `gmx_mpi`, `gmx.exe`, and `gmx_mpi.exe` were not discoverable in this environment.

`REAL_GROMACS_VERIFICATION = NOT RUN`

Mock/unit tests are not reported as real GROMACS verification. GROMACS 2020.x and 2024+ command paths therefore remain an explicit external verification requirement.

## Static audit closure

- No executable `center → nojump` path remains; the only matching validator text is the intentional rejection diagnostic.
- No raw reconstruction command contains `-skip` before `nojump`; heavy downsampling is post-reconstruction.
- No hidden `min(1000, requested_max_frames)` heavy-analysis clamp remains in `analysis`, `workflow` or `app`.
- No `rmsd -= rmsd[0]` baseline manipulation exists.
- No positive-minimum pseudo-probability fill or `metastable` production terminology remains in the Analysis FEL paths.
- Generic contact/clustering cutoffs are labelled configurable/provenance-recorded presets, not universal physical cutoffs.
- No report/test result is used as a substitute for real GROMACS verification.

## Answers to the 30 required questions

1. **Final monomer PBC pipeline:** selected time window → `trjconv -pbc whole` at native temporal resolution → materialized effective first-frame reference → `trjconv -pbc nojump` using that reference → `trjconv -pbc mol -center -ur compact` → `trjconv -fit rot+trans`; heavy-analysis downsampling is a later derived step.
2. **center → nojump:** no. The executable monomer path and `analysis_plan` make `nojump` precede centering; the scientific validator rejects the old order.
3. **skip-before-nojump:** no. `-skip`/heavy caps are not passed to the raw reconstruction; downsampling occurs after continuity reconstruction. The old first-`trjconv` expectation was removed.
4. **nojump reference:** `effective_pbc_reference.gro`, dumped from the reconstructed whole trajectory's effective first frame (not an unprocessed TPR coordinate). The run records its path, SHA-256, timestamp/effective frame metadata, atom identity and policy in provenance/validation. A fixed hash cannot be stated for a source package because it is input-run-specific.
5. **Multimer policy:** independently defined and tested as `whole → cluster(Multimer_Aggregate) → mol-center → fit`; it is not silently forced through monomer `nojump`.
6. **Actual frame count:** reread from the materialized fitted trajectory after preprocessing; heavy-analysis trajectories have their own actual sampling evidence and stride diagnostics.
7. **`rmsd_reference_mode` cache identity:** yes. It is in the standalone AnalysisDefinitionDigest payload and checkpoint/cache compatibility checks; changing it causes a scientific cache miss.
8. **First-frame RMSD invariant:** production validation is enabled. Effective trajectory frame 0 is used as both reference and mobile with the same atom identity, fit group and measurement group; a failed baseline is SUSPECT/INVALID and cannot receive deterministic interpretation. Real-tool numerical tolerance equivalence remains NOT RUN.
9. **SASA contexts:** separated. Complex, receptor-in-complex and ligand-in-complex use the complex surface; isolated ligand output is labelled `*_isolated` and uses the ligand surface.
10. **SASA Van der Waals warnings:** stderr diagnostics for missing/guessed radii become `SASA_RESULT_SUSPECT` and enter the trust/provenance record.
11. **GROMACS 2020.x legacy hbond:** dispatch is version + help capability based; the legacy `gmx hbond` interface is not mislabelled as modern. Real 2020 execution is NOT RUN.
12. **GROMACS 2024+ modern hbond:** modern selection capability is used only when help proves it; an actually available `hbond-legacy` is a separate backend. Real 2024+ execution is NOT RUN.
13. **PCA mass weighting:** default is non-mass-weighted Cartesian covariance (`-mwa` is absent); if explicitly requested, `-mwa` is emitted and provenance changes to mass-weighted. Actual argv and the recorded boolean are compared.
14. **PCA fitting owner:** AutoGMX preprocessing owns alignment when an explicit no-fit capability is available; otherwise provenance records that the detected `gmx covar` default owns fitting. No silent double-fit claim is made.
15. **PCA/DCCM PBC owner:** AutoGMX preprocessing owns trajectory reconstruction; a supported `-nopbc`/`-normpbc` flag is added to the tool when capability probing finds one. The actual flag/owner is recorded for both PCA and DCCM.
16. **Flag/provenance parity:** yes for PCA/DCCM (`argv`, `-mwa`, fit flag, PBC flag and ownership are persisted and validated). External GROMACS execution is still NOT RUN.
17. **Hidden 1000-frame clamp:** removed from the scientific path. Heavy sampling is explicit `auto`, `full` or `capped`, with requested limit, actual frame count, stride and policy recorded.
18. **Malformed XVG:** no longer silently swallowed as a clean scientific input. The parser records rejected rows and reasons (`MALFORMED_XVG_ROW`, `RAGGED_XVG_COLUMNS`, nonfinite values); FEL and trust validators block or downgrade affected results.
19. **Scientific time axis:** finite, monotonic and duplicate timestamps are checked; resets/non-monotonic axes are invalid and duplicate/unexpected gaps are suspect.
20. **Dual-XVG FEL alignment:** coordinates are paired only when timestamps match within the declared tolerance. Length truncation/row-order pairing is rejected as `COORDINATE_TIME_AXIS_MISMATCH`.
21. **FEL zero-count bins:** all unsampled bins remain masked/`NaN`; no pseudo-probability fill is used.
22. **Standalone FEL temperature:** no fixed 310 K assumption. Reliable metadata or an explicit temperature is required for kJ/mol relative FEL; otherwise only a dimensionless `-ln(P/Pmax)` probability landscape is emitted.
23. **Geometric minima terminology:** geometric minima are reported as FEL basins/geometric free-energy minima/nearest-minimum partition populations, never as kinetic metastable states without kinetic validation.
24. **Contacts:** generic contacts default to receptor-heavy ↔ ligand-heavy atom selections. The 0.45 nm value is a configurable, provenance-recorded generic heavy-atom preset, not a universal binding cutoff.
25. **Clustering:** GROMOS/backbone/0.2 nm remains a configurable preset; method, atom selection, metric, cutoff, ownership, actual frames and sampling are recorded. Sensitivity is not promoted to an exact count of stable states.
26. **Bootstrap algorithm:** `circular_block_bootstrap_mean`; block length is selected from estimated autocorrelation time/statistical inefficiency when possible (or an explicit user value), with method, length and correlation time recorded.
27. **Thermodynamic primary statistics:** when EDR is supplied, primary terms are obtained through `gmx energy` and marked `gmx_energy_full_precision`; missing-EDR/XVG-only paths are explicitly approximate or skipped, never conflated.
28. **`_summary_output_paths()`:** it now consumes only typed artifact/path fields and manifest artifact records. Ordinary narrative, Chinese text, JSON-like statistics and warnings are never sent to `Path.stat()`/`is_file()`.
29. **SUSPECT/INVALID reporting:** existing `AnalysisStatus`, `trust_status` and `allows_scientific_interpretation` are reused. SUSPECT/INVALID validation evidence blocks deterministic scientific interpretation while retaining artifacts, diagnostics and lineage.
30. **Results requiring recomputation:** see the explicit lists below. In brief, any result produced with the old PBC order/downsampling, old RMSD reference, self-surface SASA, unverified hbond/gyrate backend, mismatched PCA/DCCM flags or fitting, old XVG/FEL pairing/bin semantics, or incomplete scientific digest must be recomputed.

## RESULTS_REQUIRING_REANALYSIS

- Any effective trajectory produced before the `whole → effective-reference → nojump → center → fit` monomer policy, including any run that used `-skip` before `nojump`.
- RMSD/RMSF/PCA/DCCM/clustering/FEL/residue-distance values that depend on that trajectory or on an unrecorded PBC reference.
- RMSD values whose `rmsd_reference_mode`, fit group or measurement group is absent or differs from the new digest.
- SASA values previously labelled as ligand-in-complex when the ligand was also the surface selection; recompute complex-context and isolated observables separately.
- H-bond results from a backend selected only because a command name existed, without version/help capability provenance; all P450/protonation-sensitive interaction results with ambiguous chemistry are non-deterministic until reviewed.
- PCA/DCCM values where actual `-mwa`, fit ownership or PBC-disable flag is absent/mismatched, or where the heavy-analysis sampling policy was an implicit cap.
- FEL values made by truncating two time axes by row, filling empty bins with a positive pseudo-probability, assuming 310 K, or calling geometric minima metastable states.
- Generic contact/clustering results lacking the heavy-atom basis or configurable cutoff in provenance.
- Any old cache/checkpoint that has only path identity (for example, “same `md.xtc`”) but no compatible AnalysisDefinitionDigest/ExecutionDigest.

## RESULTS_SAFE_TO_RETAIN

- Immutable raw topology, source trajectory, EDR, index and coordinate inputs, together with their content hashes, remain valid inputs (they do not certify an old derived observable).
- P450/heme structural identity records that passed the existing explicit Fe/coordination-versus-covalent classification and whose source structure/topology is unchanged may be retained as lineage evidence; they do not replace real QM/MM or GROMACS verification.
- Existing artifacts may be retained for audit when their trust state is `LEGACY_UNVERIFIED`, SUSPECT or INVALID, provided they are not reused as trusted numerical results.
- Presentation-only changes (language, report style, animation FPS, DPI/font) do not invalidate a compatible numerical digest; they may reuse numerical outputs while regenerating presentation artifacts.
- Comparison/ensemble records with complete dataset-local reference identity, replica lineage and a compatible scientific digest may be retained; individual replica RMSD remains relative to its own initial analyzed conformation unless a validated shared reference exists.

## REAL_GROMACS_VERIFICATION_STATUS

`REAL_GROMACS_VERIFICATION = NOT RUN`

No `gmx` or `gmx_mpi` executable was available on PATH. Therefore the following were not executed against real tools: legacy 2020.x and modern 2024+ `trjconv`, RMSD, RMSF, H-bond, SASA, gyrate, PCA/covar/anaeig, clustering, DCCM and DSSP. The passing tests are source-level/unit/synthetic regressions only.

## KNOWN_REMAINING_LIMITATIONS

- A source-only Windows environment cannot establish GROMACS version-specific CLI semantics, numerical equivalence or filesystem behavior on Linux/HPC; the portable bundle's real Slurm/MCPB/QM and long-MD gates remain NOT RUN when those tools are absent.
- Effective reference hashes and actual sampling counts are run-specific and become available only after a real trajectory is materialized; this report cannot provide a universal hash.
- Explicit protonation names and topology bonds are strong evidence but do not substitute for a validated electronic-structure model. A contradictory or unsupported P450/heme residue is deliberately marked `CHEMISTRY_AMBIGUOUS` rather than assigned a guessed donor/acceptor.
- A single trajectory still supplies an approximate autocorrelation-adjusted within-trajectory uncertainty estimate, not independent-replica confidence or proof of convergence.
- The old visible regression that required first-command `-skip` encoded scientifically incorrect skip-before-nojump behavior. **OLD TEST CONTRACT WAS SCIENTIFICALLY INCORRECT**; the replacement contract tests reconstruction before downsampling.
