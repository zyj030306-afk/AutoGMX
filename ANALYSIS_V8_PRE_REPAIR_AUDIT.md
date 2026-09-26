# AutoGMX v0.6.18 Analysis V8 Pre-Repair Audit

Date: 2026-09-23  
Scope: RMSD tolerance provenance, pre-resume scientific backend identity, EDR energy parsing, PCA convergence semantics, exact command provenance, H-bond trust, viewer PBC roles, digest boundaries, and release gates.

This audit was performed against the current v0.6.18 source before code changes. No implementation edits were made while collecting this evidence. The requested handoff files `01_AUTOGMX_HANDOFF_CONTEXT.md` and `02_NEXT_CHAT_STARTER_PROMPT.txt`, and `AGENTS.md`, were not present in the source/workspace search. The required V6/V7 reports and v0.6.18 release notes were read in full.

## Preserved v0.6.18 behavior

`analysis/trajectory.py::preprocess_trajectory` still reconstructs monomer trajectories at native frame resolution as `whole → effective first-frame reference → nojump → mol/center → fit`. The nojump coordinate reference and TPR molecule-definition source are distinct; `frame_stride` is deliberately not passed to raw reconstruction and downstream heavy-analysis sampling is separate. No regression was found in that scientific pipeline. The changes planned below must retain it.

The current machine has PySide6 and MDAnalysis available. No native `gmx`, `gmx_mpi`, `gmx.exe`, or `gmx_mpi.exe` was found. WSL is installed, but neither the requested `/data/Software/gromacs-gpu-2020.3/bin/gmx_mpi` nor `gmx`/`gmx_mpi` on the Ubuntu WSL PATH was found. Thus real-tool execution is presently unavailable; the source regression gate can still be tested, while the scientific runtime gate must remain `NOT RUN` unless an executable/fixture becomes available.

## Findings

### 1. RMSD internal zero tolerance is circular — P0

- **File/function:** `analysis/first_frame_rmsd.py::write_first_frame_rmsd`; `analysis/scientific_validation.py::RMSDScientificValidator.validate`.
- **Current implementation / actual behavior:** after calculating the first frame against itself, the writer sets `observed_floor_nm = abs(baseline)` and `validated_tolerance_nm = max(1e-9, observed_floor_nm * 100, numerical_floor_nm)`. The validator accepts any finite non-negative tolerance and does not validate the evidence that produced it. A 0.10 nm baseline can therefore authorize a 10 nm tolerance and pass.
- **Official behavior / published-method expectation:** a same-frame comparison is a numerical identity check, not a physical RMSD threshold. Neither a paper nor GROMACS defines a universal physical zero tolerance; a numerical bound must be calibrated independently of the current value being judged.
- **Remaining defect / risk:** a grossly invalid frame-zero result can self-authorize its acceptance threshold and receive trusted status.
- **Planned fix:** separate `InternalSameFrameZeroTolerance` from `GromacsEquivalenceTolerance`; derive the internal threshold from a documented floating-point forward-error bound, coordinate scale, selection size and synthetic fixtures. Require structured `RMSDZeroToleranceEvidence` with an explicit independence claim before PASS.
- **Required regression:** self-derived 0.10/0.05 nm thresholds fail; a calibrated synthetic numerical-floor value passes; evidence missing `independent_of_observed_baseline=true` is SUSPECT/INVALID.

### 2. Real `gmx rms` comparison validates only the first point and uses a self-scaled threshold — P0

- **File/function:** `tests/test_first_frame_rmsd_gromacs_equivalence.py::test_python_engine_matches_gmx_rms_within_measured_tolerance`.
- **Current implementation / actual behavior:** it obtains a GROMACS same-frame value, multiplies that observed value by 100 (with a floor), then compares only AutoGMX and GROMACS first RMSD values. It writes a full GROMACS series but does not compare frame count, timestamps, or all RMSD values.
- **Official behavior / published-method expectation:** numeric equivalence must compare the same effective trajectory, reference, selections and window; tolerance calibration must be independent of the candidate curve. `gmx rms` is a trajectory operation and provides a full time series.
- **Remaining defect / risk:** a bad tolerance can hide an invalid GROMACS baseline, while later frame/time mismatches go untested.
- **Planned fix:** report the internal and GROMACS-equivalence thresholds separately; use a separately validated precision fixture for the latter; compare first point, frame count, every timestamp, maximum and mean absolute series difference. Keep `REAL_GMX_RMS_EQUIVALENCE = NOT RUN` when unavailable.
- **Required regression:** fixtures with equal first points but changed interior values, shifted timestamps, or missing frames must fail full-series equivalence.

### 3. Integrated resume resolves version-sensitive backends after the reuse decision — P0/P1

- **File/function:** `analysis/pipeline.py::_planned_analysis_definition`, `_analyze_replica`, `_load_resumable_replica_summary`; `analysis/capabilities.py::probe_analysis_features`.
- **Current implementation / actual behavior:** planned identity contains placeholders such as `hbond_backend="capability-resolved"` and `backend-default-geometry`. `_analyze_replica` computes the planned digest and calls `_load_resumable_replica_summary` before `probe_analysis_features`; the probe is around line 710, after a successful recovery return.
- **Official behavior / published-method expectation:** GROMACS versions expose distinct scientific implementations. Modern GROMACS H-bond/gyrate behavior and covariance/analysis switches must be resolved from version and option capability before numerical output is reused.
- **Remaining defect / risk:** identical TPR/XTC/config can adopt an old result produced by a different H-bond, gyrate, DSSP or covariance implementation.
- **Planned fix:** resolve a bounded `ScientificBackendFingerprint` before the resume gate from version family plus observable-relevant help signatures; include only scientific backend semantics, not CPU/GPU/hostname/GUI metadata. Compare it to stored identity and record `SCIENTIFIC_BACKEND_CACHE_MISS` on change.
- **Required regression:** a synthetic legacy-to-modern capability change with unchanged files/config must bypass summary adoption; same backend must retain current presentation-only reuse behavior.

### 4. EDR summary parser rejects real rows with trailing units — P1

- **File/function:** `analysis/thermodynamics.py::parse_gmx_energy_statistics`; `analysis/standard.py` thermodynamics energy-term loop.
- **Current implementation / actual behavior:** the row regex requires end-of-line after four numbers; a line such as `Temperature 300.125 0.032 1.250 0.010 (K)` fails. The caller supplies a unit string, so the parser does not extract the row's actual unit. Energy term matching uses exact-or-substring matching after `casefold`.
- **Official behavior / published-method expectation:** GROMACS `gmx energy` prints Average, error estimate, RMSD/fluctuation and drift from EDR evidence and may format output with labels/units; the primary statistics source must be the parsed output actually observed.
- **Remaining defect / risk:** valid EDR summary statistics are discarded as unavailable; XVG approximation may be used unnecessarily, and a requested total-energy label may not match output spelling.
- **Planned fix:** accept an optional parenthesized unit after the four numeric fields and save that parsed unit and raw row. Add `canonical_energy_term_name()` using normalized exact names plus explicit aliases; do not use loose substrings.
- **Required regression:** parse Temperature `(K)`, Pressure `(bar)`, Total Energy `(kJ/mol)`, Potential `(kJ/mol)`, and Density `(kg/m^3)`; `Total-Energy` maps to `Total Energy`, while `Potential` does not match a different term.

### 5. `split_half_subspace_overlap` is a projection-orientation heuristic, not an eigenvector subspace overlap — P1 HIGH

- **File/function:** `analysis/standard.py::_dominant_covariance_direction`, `_direction_overlap`, `_pca_eigenvalue_diagnostics`.
- **Current implementation / actual behavior:** the full-trajectory PC1/PC2 projection is split by row; each half forms a 2×2 projection covariance and the code compares each dominant 2-D direction. The result is published under `split_half_subspace_overlap` and is used in PCA confidence.
- **Official behavior / published-method expectation:** convergence overlap compares covariance eigenvector subspaces estimated from the first and second trajectory halves. GROMACS `gmx anaeig -over/-inpr` compares eigenvectors from two covariance calculations and explicitly requires the same fitting structure. Hess (2002) supports cosine content as a bad-sampling diagnostic, not this projection-direction calculation as eigenvector convergence.
- **Remaining defect / risk:** reports describe a standard eigenvector subspace diagnostic that was never computed; confidence may be overstated or understated by the surrogate.
- **Planned fix:** compute covariance independently on first/second time halves from the same heavy-analysis trajectory using the same atom mapping, fit selection/reference, `-mwa`, PBC flags and covariance options; compare the produced eigenvector sets with `gmx anaeig -over/-inpr` or a separately validated equivalent. Rename the current value to `split_half_projection_orientation_similarity` and mark it heuristic.
- **Required regression:** command fixtures prove two separate half-window `gmx covar` invocations share the fitting reference/options; an overlap result cannot be populated from a single full-trajectory eigenbasis and PC projection alone.

### 6. Replica overlap can compare unrelated PCA coordinate bases — P1 HIGH

- **File/function:** `analysis/standard.py::_pca_eigenvalue_diagnostics`, `_load_replica_basis`, `_matrix_subspace_overlap`.
- **Current implementation / actual behavior:** independent projection files are reduced to each file's dominant PC1/PC2 projection direction and compared directly. Bare numeric eigenvector arrays are accepted without fit-reference, mapping, group, mass-weighting or basis metadata.
- **Official behavior / published-method expectation:** independent PCA bases can rotate/sign-flip and are comparable only with compatible atom mapping and fitting definition/eigenvectors. Direct PC1/PC2 distributions are comparable only after projection onto one shared basis. GROMACS `anaeig -over/-inpr` requires a common fitting structure.
- **Remaining defect / risk:** numerically high or low “replica overlap” may compare axes that represent different physical directions.
- **Planned fix:** allow either compatible eigenvector-subspace comparison with validated metadata (`fit_reference_hash`, fit/measure selections, atom mapping, `-mwa`, mode count, PBC/covariance options) or an explicit shared PCA basis identifier. Otherwise return `REPLICA_PCA_OVERLAP = INSUFFICIENT_DATA`.
- **Required regression:** unrelated independent PC coordinate series cannot produce an overlap; identical shared basis permits projection comparison; incompatible metadata returns `PCA_SUBSPACE_COMPARISON_INCOMPATIBLE`.

### 7. PCA confidence is an AutoGMX policy but is not labelled as one — P1 HIGH

- **File/function:** `analysis/standard.py::_pca_eigenvalue_diagnostics`; `analysis/scientific_validation.py::PCAScientificValidator`; scientific reports.
- **Current implementation / actual behavior:** fixed cutoffs (e.g. PC1+PC2 variance 0.20/0.40, cosine 0.50/0.20, overlap 0.50/0.75, ESS 10/50, frame count 20/50/100) populate a `PCAConfidenceAssessment` without an assessment-type identifier. Raw measurements are present in diagnostic data, while downstream trust/report layers primarily consume its level/reasons.
- **Official behavior / published-method expectation:** Hess (2002) presents cosine content as an indicator of bad sampling; those numeric confidence cutoffs are not universal published convergence standards.
- **Remaining defect / risk:** users may read policy thresholds as method-defined scientific constants or treat “HIGH” as proof of convergence.
- **Planned fix:** label the assessment `type = AUTOGMX_HEURISTIC` with policy/version, retain and report every raw metric, and phrase cosine as a bad-sampling diagnostic rather than proof of convergence.
- **Required regression:** serialized JSON/report exposes raw PC1/PC2 variance, cosine, true overlap, replica status, ESS, frames and unsampled fraction beside the heuristic label and threshold policy.

### 8. Executed argv can differ from provenance argv — P1

- **File/function:** `analysis/standard.py::run_optional`, its nested `run` wrapper, all `run_optional` callsites; `analysis/provenance.py` realized definition construction.
- **Current implementation / actual behavior:** `run_optional` appends the capability-selected `-nopbc`/`-normpbc` directly to a local argv after most provenance is constructed. Some commands record an `actual_command` before this append; many do not record full argv. PCA and energy records show pre-wrapper argv assembly.
- **Official behavior / published-method expectation:** scientific reproducibility binds observable definition, exact subprocess argv, numeric output and provenance to the same execution.
- **Remaining defect / risk:** an audit can show an argv without the executed PBC flag, or a numeric artifact without its complete command.
- **Planned fix:** add one immutable `ResolvedAnalysisCommand` representation; resolve all flags before execution and pass that same argv object to the runner, provenance, realized definition and digest. Remove late flag mutation from the execution wrapper.
- **Required regression:** parameterized subcommands across RMS/RMSF/Gyrate/distance/mindist/H-bond/SASA/DSSP/covar/anaeig/cluster/mdmat assert byte-for-byte equality of runner argv and provenance argv.

### 9. H-bond geometry is not frozen and a successful legacy fallback appears as ordinary production — P1

- **File/function:** `analysis/capabilities.py::probe_analysis_features`; `analysis/standard.py` H-bond branch; `analysis/scientific_validation.py::HbondScientificValidator`.
- **Current implementation / actual behavior:** H-bond provenance says “GROMACS backend default” and “topology/element-aware recognition”; the help output is used to choose a backend but the geometry/default clauses are not persisted as an effective definition. On modern-command failure followed by successful `hbond-legacy`, the output is recorded as `produced` with the fallback backend; the validator generally passes `legacy-subcommand` on modern GROMACS and does not inspect the initial failure.
- **Official behavior / published-method expectation:** modern GROMACS help exposes `-cutoff`, `-hbr`, `-hba`, donor `-de`, acceptor `-ae` (defaults in current docs are approximately 0.35 nm, 30°, N/O); legacy options/semantics differ. Backend-specific criteria must be recorded, not assumed constant across versions.
- **Remaining defect / risk:** results can hide disagreement in donor/acceptor recognition and can be reported with only vague defaults.
- **Planned fix:** parse actual version/help declarations or pass explicit supported settings, persist effective geometry/element/merge/PBC semantics and backend; record initial and fallback backends/errors. Successful semantic fallback validates as `SUSPECT/HBOND_BACKEND_SEMANTICS_WARNING`.
- **Required regression:** modern hbond fails and legacy succeeds ⇒ output retained but SUSPECT with both attempts in provenance; geometry evidence must match help or exact command flags.

### 10. Viewer `-pbc mol` uses a coordinate GRO for `-s` — P1

- **File/function:** `analysis/trajectory.py::prepare_full_viewer_trajectory`.
- **Current implementation / actual behavior:** both monomer and multimer viewer center commands pass `viewer_pbc_reference.gro` as `-s` while requesting `-pbc mol`; nojump also uses that GRO, correctly for a coordinate reference.
- **Official behavior / published-method expectation:** current GROMACS `gmx trjconv` states `-pbc mol` requires a run-input file supplied through `-s`; nojump's starting coordinates may come from the coordinate reference. Viewer and scientific trajectories remain different products, but reference roles should match.
- **Remaining defect / risk:** viewer molecule reconstruction can lack TPR/run-input molecule definitions and diverge/fail on actual GROMACS.
- **Planned fix:** use the TPR for viewer `-pbc mol` commands; keep the effective first-frame GRO for `nojump`; record those roles separately in viewer metadata.
- **Required regression:** command assertions check `-s TPR` on `-pbc mol` for monomer/multimer, and `-s effective-frame-GRO` on `nojump`.

### 11. Planned scientific input identity includes absolute paths — P2, non-blocking

- **File/function:** `analysis/pipeline.py::_planned_analysis_definition`, `_validate_analysis_summary`; `analysis/provenance.py`; `workflow/checkpoint.py::file_fingerprints`.
- **Current implementation / actual behavior:** planned inputs include `{path, sha256}`; plan/resume validation also requires exact resolved input paths, and checkpoint file fingerprints serialize resolved paths with hash/size.
- **Official behavior / published-method expectation:** scientific identity describes input roles/content; location is provenance. Identical bytes moved with a project can be revalidated without changing the observable definition.
- **Remaining defect / risk:** moving an otherwise identical project changes planned/cache identity and forces avoidable analysis recomputation.
- **Planned fix:** store role/content hash/format in scientific identity and paths in provenance; on relocation rehash required inputs and revalidate declared outputs before adoption. Keep provenance paths pathful.
- **Required regression:** relocate identical role-matched TPR/XTC/EDR/index and retain cache only after content hashes/artifacts are revalidated; changed content must miss.

### 12. Standalone thread count can force numeric cache invalidation — P2, non-blocking

- **File/function:** `analysis/standalone.py::_analysis_cache_signature`.
- **Current implementation / actual behavior:** CPU threads are correctly placed in `execution_payload`, but the numeric cache signature is a hash of both the analysis-definition digest and full execution digest; thread-count change therefore changes the cache signature. Integrated planned options also retain all non-presentation config keys, including a configured `analysis_cpu_threads` key.
- **Official behavior / published-method expectation:** thread count is execution provenance unless a backend has demonstrated it changes the scientific definition beyond documented numerical tolerance.
- **Remaining defect / risk:** `4 → 8` threads can force unnecessary numerical recomputation and confuses execution identity with observable identity.
- **Planned fix:** keep the requested/effective thread count in execution provenance, exclude it from the scientific definition and numeric reuse compatibility key. Preserve other backend compatibility checks.
- **Required regression:** same inputs/definition at 4 and 8 threads reuses numeric output while recording distinct execution metadata.

### 13. One V7 PASS marker combines source and runtime gates — release/reporting defect

- **File/function:** `ANALYSIS_SCIENTIFIC_CORRECTNESS_V7_REPORT.md`, `docs/releases/v0.6.18.md`, `RELEASE_NOTES_v0.6.18.md`.
- **Current implementation / actual behavior:** the source report ends in `AUTOGMX_V0618_ANALYSIS_REMAINING_CLOSURE_PASS` while separately stating real GROMACS is `NOT RUN`.
- **Scientific expectation:** source regression and real-tool scientific validation are distinct evidence classes; mock/unit coverage cannot assert runtime compatibility.
- **Remaining defect / risk:** a reader can interpret source regression PASS as actual GROMACS runtime validation.
- **Planned fix:** split status into `SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE`; only emit `AUTOGMX_V0619_ANALYSIS_FULLY_RUNTIME_VALIDATED` if both pass. If tools remain unavailable, emit only `AUTOGMX_V0619_SOURCE_REGRESSION_PASS` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN`.
- **Required regression:** release report tests reject the full-runtime marker when real-tool matrix rows are `NOT RUN`.

### 14. Optional clustering sensitivity scan

- **File/function:** current clustering cutoff is configurable and provenance-recorded in `analysis/standard.py`.
- **Current implementation / behavior:** one requested GROMOS cutoff is executed; no neighboring-cutoff sensitivity scan is emitted.
- **Published-method expectation / risk:** counts/populations depend on method and cutoff; an optional robustness diagnostic may help, but no universal scale multiplier should be introduced.
- **Planned fix:** defer the optional `0.8× / 1.0× / 1.2×` scan for this closure. It is not a v0.6.19 blocker and no new physical-constant claim will be added.
- **Required regression:** none in this release; existing cutoff identity/provenance tests remain.

## Source and scientific references

- [GROMACS 2026.3 `gmx trjconv`](https://manual.gromacs.org/current/onlinehelp/gmx-trjconv.html): `-pbc mol` requires run input through `-s`; `nojump` starting coordinates come from `-s` when supplied; output format precision varies.
- [GROMACS 2026.3 `gmx covar`](https://manual.gromacs.org/current/onlinehelp/gmx-covar.html) and [GROMACS 2026.3 `gmx anaeig`](https://manual.gromacs.org/current/onlinehelp/gmx-anaeig.html): covariance analysis, separate projection fitting, `-over`/`-inpr`, and same-fitting-structure requirement.
- [GROMACS 2026.3 `gmx hbond`](https://manual.gromacs.org/current/onlinehelp/gmx-hbond.html), [legacy H-bond help](https://manual.gromacs.org/5.1-current/onlinehelp/gmx-hbond.html), and [hydrogen-bond reference manual](https://manual.gromacs.org/current/reference-manual/analysis/hydrogen-bonds.html): versioned commands and geometry/selection semantics.
- [GROMACS 2024 `gmx gyrate`](https://manual.gromacs.org/documentation/2024.0/onlinehelp/gmx-gyrate.html): selection-based implementation introduced in 2024 and distinction from legacy gyrate.
- [GROMACS 2026.3 `gmx energy`](https://manual.gromacs.org/current/onlinehelp/gmx-energy.html): EDR summary statistics use full-precision energy values and differ from XVG frame series.
- [Hess, “Convergence of sampling in protein simulations,” Phys. Rev. E 65, 031910 (2002)](https://doi.org/10.1103/PhysRevE.65.031910): cosine content is an indicator of bad sampling; it does not establish convergence by itself.

## Audit disposition

Proceed with the scoped V8 repairs above. Keep the currently correct analysis PBC trajectory, SASA/FEL semantics, heavy-contact basis, modern/legacy Gyrate dispatch, covariance/projection separation, and V6/V7 architecture unchanged. The runtime gate is currently unavailable because no GROMACS executable is present in host PATH or the specified WSL location.
