# AutoGMX v0.6.19 — Analysis Scientific Correctness V8

Date: 2026-09-24  
Baseline: v0.6.18  
Scope: RMSD numerical-zero validation, scientific backend cache identity, EDR statistics, PCA convergence, command/provenance equality, H-bond definitions and trust, viewer PBC roles, relocatable identity, and split release gates.

## Gate status

```text
SOURCE_REGRESSION_GATE = PASS
SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN
AUTOGMX_V0619_SOURCE_REGRESSION_PASS
```

The host and configured WSL environment do not provide GROMACS. Real GROMACS 2020.3, modern GROMACS, and real numeric/tool interoperability therefore remain `NOT RUN`. A source test or command fixture is not runtime validation.

Source gate evidence:

- Full project `python -m pytest -q`: **3633 passed, 33 skipped, 12 subtests passed, 75 warnings**. Platform-privilege symlink cases and unavailable GROMACS cases are explicit skips. The warnings are MDAnalysis XDR reader deallocator warnings, not test failures.
- `python -m compileall -q .`: **exit 0**. It reported that two pre-existing pytest scratch/cache directories could not be listed. Explicit product tree compile (`analysis app workflow server tests packaging`) also completed with **exit 0**.
- `python packaging/versioning.py check`: **PASS**, active version `0.6.19`.
- Source archive: `dist/AutoGMX-Source-v0.6.19.zip`, **917 manifest entries**, reopened manifest/entry sizes/SHA-256 verified. Checksum: `dist/AutoGMX-Source-v0.6.19.zip.sha256`.
- Linux archive: `dist/AutoGMX-Linux-v0.6.19.tar.gz`, **785 entries**, reopened required paths/version/executable modes/SHA-256 verified. Checksum: `dist/AutoGMX-Linux-v0.6.19.tar.gz.sha256`.
- Archive scan found no local checkout path in shipped Markdown/text. Source and Linux archive filters and checksums were verified after the final report was written.

## Required V8 questions

1. **Is the RMSD-zero tolerance independent of the baseline?** Yes. `InternalSameFrameZeroTolerance` is computed from float64 epsilon, coordinate scale, fit/measure atom counts, a versioned operation bound, and Å-to-nm conversion. The observed baseline is not an input.
2. **Must 0.10 nm fail?** Yes for the tested independent error evidence; 0.10 nm and 0.05 nm are far above that numerical bound and fail as `RMSD_REFERENCE_BASELINE_INVALID`.
3. **What is the internal tolerance?** `16 × eps(float64) × coordinate_scale(Å) × (fit_atoms + measure_atoms) × 0.1 nm/Å`. As a concrete synthetic-fixture example, coordinate scale 100 Å with 120 fit and 300 measurement atoms gives `1.4921397450962103e-11 nm`. The production value is run-specific; this is not a physical RMSD constant.
4. **What is the GROMACS-equivalence tolerance?** It is a separate `GromacsEquivalenceTolerance` loaded only from an independent, hashed, real-tool calibration fixture matching tool version and trajectory format. No calibrated real-tool fixture is available here, so no numeric production equivalence threshold is claimed.
5. **Was the full AutoGMX vs `gmx rms` series validated?** No: `REAL_GMX_RMS_EQUIVALENCE = NOT RUN`. The test contract compares first point, frame count, all timestamps and values, maximum/mean absolute error when real GROMACS and an independent calibration fixture are supplied.
6. **Is the scientific backend fingerprint resolved before resume?** Yes. The lightweight version/help capability probe and fingerprint are computed before `_load_resumable_replica_summary()`.
7. **Does switching GROMACS 2020.3 to a modern backend force revalidation?** Yes. The stored and current fingerprints must match exactly; a mismatch or unresolved fingerprint records `SCIENTIFIC_BACKEND_CACHE_MISS` and reanalyzes.
8. **Does the EDR parser accept real rows with units?** Yes. It accepts trailing parenthesized units and preserves the observed unit and raw row.
9. **Are total-energy spellings normalized exactly?** Yes. `Total-Energy`, `Total Energy`, and `Total_Energy` canonicalize to the same exact term. `Potential` remains a separate exact term; arbitrary substring matching is not used.
10. **Is split-half overlap from two covariance eigenvector sets?** Yes. The effective heavy trajectory is split by its strictly increasing sampled timestamps; each half runs a separately bounded `gmx covar`, and the first `k` TRR eigenvector frames are compared using double-precision canonical-subspace SVD. `gmx anaeig -over` independently cross-checks the result at the tool's three-decimal output resolution. XPM color quantization is not used for the reported value. The source calculation remains runtime-unverified here because GROMACS is unavailable.
11. **Do both halves share the fitting structure?** Yes. Both covariance commands use the same TPR, index/mapping, fit/measurement group, mass policy, PBC policy, covariance flags, and mode range; evidence verifies command parity and TPR hash.
12. **Are replica PCA comparisons restricted to compatible bases?** Yes. Independent eigenvector subspaces require matching fit-reference, group, atom mapping, mass weighting, mode count, PBC policy and covariance digest. Projection comparisons require an explicit shared basis ID and are labelled a heuristic orientation similarity, not a subspace overlap. Otherwise overlap is `INSUFFICIENT_DATA`.
13. **Is projection-orientation similarity clearly heuristic?** Yes. It is named `split_half_projection_orientation_similarity` and records `heuristic=true` and `not_eigenvector_subspace_overlap=true`.
14. **Is PCA confidence labelled as AutoGMX policy?** Yes. `PCAConfidenceAssessment.type = AUTOGMX_HEURISTIC`, policy version and thresholds are reported alongside raw PC variance, cosine content, true overlap, replica state, ESS, frame count, and unsampled fraction.
15. **Does executed argv equal recorded provenance argv?** Yes. Call sites resolve immutable `ResolvedAnalysisCommand` values before execution; the same argv is supplied to the runner and command-attempt provenance. Regression checks cover the analysis tool matrix.
16. **Does `run_optional()` append scientific flags during execution?** No. It rejects non-resolved commands; PBC/backend flags are resolved at each call site before execution.
17. **What is the effective H-bond definition?** Version-specific help defaults and supported option signatures are stored with backend/version, distance and neighbor-search cutoffs, angle and convention, donor/acceptor rules/elements, merge policy, selection and PBC semantics. Supported geometry values are passed explicitly. The current modern GROMACS manual documents reference defaults of donor-acceptor distance 0.35 nm, A-D-H angle cutoff 30°, and donor/acceptor elements N/O; AutoGMX parses the installed backend's help instead of assuming those values. Legacy rules are recorded independently. This host cannot provide a real version-specific instance.
18. **Does modern-to-legacy fallback lower trust?** Yes. Successful fallback retains initial backend/failure and fallback backend/result, and returns `SUSPECT/HBOND_BACKEND_SEMANTICS_WARNING`; legacy is not silently assumed correct.
19. **Does viewer `-pbc mol` use a TPR?** Yes. Viewer `-pbc mol` uses the TPR molecule-definition source; viewer `nojump` retains the effective first-frame coordinate GRO. Viewer and scientific trajectories are distinct products.
20. **What is the source regression gate?** `PASS`: full project regression, compile, release identity, source manifest/archive integrity, Linux archive layout/modes/version, and checksums all passed.
21. **What is the scientific runtime gate?** `NOT RUN` on this machine. It is separate from the source gate.
22. **Was GROMACS 2020.3 tested?** `NOT RUN` (the configured WSL path is absent).
23. **Was modern GROMACS tested?** `NOT RUN` (no native or WSL executable found).
24. **Which v0.6.18 results need recomputation?** v0.6.18 numeric caches have no v0.6.19 implementation-generation identity and therefore are not adopted as current trusted numeric results. Recompute RMSD results lacking structured independent tolerance evidence; H-bond results lacking a frozen effective definition or produced through semantic fallback before review; PCA split-half confidence/overlap results produced by the projection/XPM method rather than TRR subspace comparison; and any analysis whose input content, backend, fitting/mapping, realized argv, or scientific definition differs. Real-tool equivalence remains unverified until run on GROMACS.
25. **Which results may be retained?** Unchanged raw TPR/XTC/EDR/index/GRO inputs and P450/heme lineage evidence remain valid inputs/evidence. v0.6.18 derived artifacts may be kept for audit, but are not silently reused as trusted v0.6.19 numeric caches; presentation-only files and unchanged source inputs remain useful.

## Scientific method and runtime references

- GROMACS [`gmx trjconv`](https://manual.gromacs.org/current/onlinehelp/gmx-trjconv.html): `-pbc mol` uses run-input molecule definitions; `nojump` has a coordinate-reference role.
- GROMACS [`gmx covar`](https://manual.gromacs.org/current/onlinehelp/gmx-covar.html) writes eigenvectors as TRR frames; [`gmx anaeig`](https://manual.gromacs.org/current/onlinehelp/gmx-anaeig.html) documents overlap and the same-fitting-structure requirement. The native `-over` result is rounded to three decimals in the documented implementation, so TRR/SVD is the numeric source and native output is a precision-bounded cross-check.
- The upstream [`gmx_anaeig.cpp` implementation](https://gitlab.com/gromacs/gromacs/-/raw/main/src/gromacs/gmxana/gmx_anaeig.cpp) writes the `-over` ordinates with a `%.3f`-equivalent format and uses 41 XPM color levels for `-inpr`; this is why the report's numeric overlap comes from TRR eigenvectors rather than XPM.
- GROMACS [`gmx energy`](https://manual.gromacs.org/current/onlinehelp/gmx-energy.html) reports EDR-derived average/error/RMSD/drift separately from XVG time-series statistics.
- GROMACS [H-bond reference](https://manual.gromacs.org/current/reference-manual/analysis/hydrogen-bonds.html) and version-specific [`gmx hbond` help](https://manual.gromacs.org/current/onlinehelp/gmx-hbond.html) describe backend-dependent selection and geometry.
- Hess, “Convergence of sampling in protein simulations,” *Phys. Rev. E* 65, 031910 (2002), [doi:10.1103/PhysRevE.65.031910](https://doi.org/10.1103/PhysRevE.65.031910): cosine content is a poor-sampling diagnostic, not proof of convergence.

```text
SOURCE_REGRESSION_GATE = PASS
SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN
AUTOGMX_V0619_SOURCE_REGRESSION_PASS
```
