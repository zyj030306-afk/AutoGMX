# AutoGMX v0.6.19 Analysis Runtime Validation and PCA Hardening Plan

> **For agentic workers:** This plan is executed inline in the current task. The user supplied and approved the detailed V8 requirements; no further design approval is needed.

**Goal:** Correct V8 Analysis runtime identity/provenance and PCA convergence claims, then publish v0.6.19 with source and scientific runtime gates reported independently.

**Architecture:** Preserve the existing `AnalysisResult`/`AnalysisStatus`, provenance, result registry, planned/realized definition, checkpoints, comparison/ensemble, and platform architecture. Reuse the current GROMACS capability probe before resume, make one resolved command the source for execution and provenance, and use actual covariance eigenvector calculations for PCA overlap. Upgrade the version only after the source regression gate passes.

**Tech Stack:** Python 3, pytest, NumPy, existing `CommandRunner`/GROMACS capability and archive builders.

## Global Constraints

- Preserve `whole → effective first-frame reference → nojump → mol/center → rot+trans fit → analysis sampling`.
- Keep `nojump` coordinate reference separate from the TPR molecule-definition source for `-pbc mol`.
- Do not change v0.6.18 release history; add new v0.6.19 report/release files.
- `InternalSameFrameZeroTolerance` and `GromacsEquivalenceTolerance` remain separate and independent of the observation under test.
- PCA confidence thresholds are labelled `AUTOGMX_HEURISTIC`, never universal convergence constants.
- `SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE` are reported separately.
- Missing GROMACS runtime evidence is `NOT RUN`, never a mock/unit PASS.
- `AUTOGMX_V0619_ANALYSIS_FULLY_RUNTIME_VALIDATED` is allowed only if both gates pass; otherwise use `AUTOGMX_V0619_SOURCE_REGRESSION_PASS`.

## File Responsibilities

- `analysis/first_frame_rmsd.py`: internal same-frame numerical bound and tolerance evidence.
- `analysis/scientific_validation.py`: fail closed on uncalibrated RMSD tolerance; validate H-bond fallback and PCA method/confidence evidence.
- `analysis/pipeline.py`, `analysis/capabilities.py`: resolve and compare `ScientificBackendFingerprint` before replica-summary adoption.
- `analysis/thermodynamics.py`, `analysis/standard.py`: parse real EDR summary rows/units and canonical energy-term names.
- `analysis/standard.py`: half-trajectory covariance analyses, eigenvector overlap, compatible replica comparison, confidence labels, resolved commands, H-bond semantics.
- `analysis/trajectory.py`: viewer PBC molecule-definition source.
- `analysis/provenance.py`, `analysis/standalone.py`, `analysis/pipeline.py`, `workflow/checkpoint.py`: path/content and execution/scientific identity boundaries.
- `tests/test_analysis_v8_*.py` plus existing V6/V7 tests: focused regression contracts.
- `ANALYSIS_V8_PRE_REPAIR_AUDIT.md`, `ANALYSIS_SCIENTIFIC_CORRECTNESS_V8_REPORT.md`, `RELEASE_NOTES_v0.6.19.md`: audit, final evidence and user-facing summary.
- `version.py`, `pyproject.toml`, installer/portable metadata, `docs/releases/v0.6.19.md`: update only after the source gate.

### Task 1: RMSD tolerance provenance and full-series equivalence

**Files:** `analysis/first_frame_rmsd.py`, `analysis/scientific_validation.py`, `tests/test_first_frame_rmsd.py`, `tests/test_first_frame_rmsd_gromacs_equivalence.py`.

- [x] Add a deterministic internal tolerance function using float64 epsilon, coordinate scale, selection size and the documented algorithmic error bound; it must not accept the observed baseline as input.
- [x] Persist `RMSDZeroToleranceEvidence` with evidence type, calibration method/fixture, precision, engine/version, threshold, and `independent_of_observed_baseline`.
- [x] Require valid independent evidence in `RMSDScientificValidator`; reject self-scaled tolerance with `RMSD_ZERO_TOLERANCE_UNCALIBRATED`.
- [x] Extend the GROMACS integration test to check first value, complete frame count, all timestamps, maximum and mean series error. Skip as `NOT RUN` when GROMACS/fixture is absent.
- [x] Add the mandatory 0.10 nm/0.05 nm rejection and calibrated numerical-floor acceptance regressions.

### Task 2: Scientific backend fingerprint before resume

**Files:** `analysis/capabilities.py`, `analysis/pipeline.py`, `analysis/plan.py`, `tests/test_analysis_trust_pipeline_v0614.py`, `tests/test_analysis_v8_resume.py`.

- [x] Reuse cached `probe_analysis_features()` before `_load_resumable_replica_summary()`; resolve only observable-relevant version/backend semantics into `ScientificBackendFingerprint`.
- [x] Include H-bond backend/geometry signature, Gyrate backend, DSSP backend, covariance fit/PBC toggles, anaeig semantics and GROMACS version family. Exclude threads, GPU, host and scheduler fields.
- [x] Persist and compare the fingerprint; mismatch records `SCIENTIFIC_BACKEND_CACHE_MISS` and re-analyzes.
- [x] Test same data/config with changed backend fingerprint as a miss, and stable fingerprint as a reusable result.

### Task 3: EDR energy parser and canonical names

**Files:** `analysis/thermodynamics.py`, `analysis/standard.py`, `tests/test_analysis_v7_thermodynamics.py`, `tests/test_analysis_v8_energy.py`.

- [x] Parse four finite summary values plus optional trailing parenthesized unit and preserve the exact raw row/unit.
- [x] Add `canonical_energy_term_name()` with normalized exact matching and explicit aliases for `Total-Energy`/`Total Energy`/`Total_Energy`.
- [x] Keep `Potential` exact; never match by arbitrary substring.
- [x] Test Temperature `(K)`, Pressure `(bar)`, Total Energy/Potential `(kJ/mol)`, Density `(kg/m^3)`, term aliasing and non-matching terms.
- [x] Preserve source labels `gmx_energy_edr` and `python_xvg_approximation`; a failed parser cannot claim EDR full-precision evidence.

### Task 4: True PCA split-half overlap and comparable replica bases

**Files:** `analysis/standard.py`, `analysis/scientific_validation.py`, `analysis/scientific_report.py`, `analysis/ensemble.py`, `tests/test_analysis_v7_diagnostics.py`, `tests/test_analysis_v8_pca_overlap.py`.

- [x] Rename the existing PC1/PC2 orientation statistic to `split_half_projection_orientation_similarity`, with `heuristic=true` and `not_eigenvector_subspace_overlap=true`.
- [x] Split the actual heavy-analysis trajectory in time order; run first/second-half `gmx covar` with identical TPR/reference, atom order, fit/measure groups, `-mwa`, PBC policy, flags and time intervals.
- [x] Compare those two eigenvector sets using `gmx anaeig -over/-inpr` (or a numerical equivalent independently validated against that output); publish `split_half_eigenvector_subspace_overlap` only from that result.
- [x] For replicas, calculate overlap only for compatible eigenvector metadata or projections with a recorded shared basis ID. Otherwise return `INSUFFICIENT_DATA`.
- [x] Mark confidence `type=AUTOGMX_HEURISTIC`, version the threshold policy, expose every raw diagnostic, and describe cosine content only as a bad-sampling indicator.
- [x] Test that projection-orientation similarity cannot populate the true overlap field, basis mismatch fails closed, and shared/compatible bases compare correctly.

### Task 5: Resolved commands, H-bond semantics, and viewer PBC

**Files:** `analysis/standard.py`, `analysis/capabilities.py`, `analysis/scientific_validation.py`, `analysis/trajectory.py`, relevant Analysis/VMD tests.

- [x] Introduce `ResolvedAnalysisCommand` and `resolve_analysis_command(...)`; resolve PBC/fit/mass-weighting/selection flags before execution and remove late argv mutation from `run_optional()`.
- [x] Use the resolved argv object for subprocess execution, provenance, realized digest and report for RMS, RMSF, Gyrate, distance, mindist, H-bond, SASA, DSSP, covar, anaeig, cluster and mdmat.
- [x] Freeze H-bond effective cutoffs, donor/acceptor element sets, angle convention, merge and PBC semantics from help or explicit supported flags.
- [x] Record initial modern H-bond failure and fallback attempt; successful modern-to-legacy fallback must be `SUSPECT/HBOND_BACKEND_SEMANTICS_WARNING`.
- [x] Pass the TPR as `-s` for viewer `-pbc mol`, while retaining the first-frame GRO as the viewer nojump coordinate reference.
- [x] Test exact equality between subprocess argv and provenance argv, fallback trust downgrade, and viewer `-s` role selection.

### Task 6: P2 path/thread identity separation

**Files:** `analysis/pipeline.py`, `analysis/provenance.py`, `analysis/standalone.py`, `workflow/checkpoint.py`, cache/resume tests.

- [x] Put input role/content hash/format in scientific identity and retain path only in provenance/location metadata.
- [x] Revalidate content hashes and output artifacts before adopting a relocated project cache.
- [x] Keep CPU thread count in execution provenance and out of the scientific digest and numerical cache compatibility key.
- [x] Test relocated identical inputs reuse after revalidation; changed bytes miss; thread count changes execution metadata without numeric cache miss.

### Task 7: Source regression gate, separate runtime gate, version and archives

**Files:** current version metadata, `docs/releases/v0.6.19.md`, V8 report/release notes, packaging manifests/builders and release tests.

- [x] Run focused V8 plus existing V6/V7 Analysis tests, full `python -m pytest -q`, and `python -m compileall -q .` in the available complete Python environment.
- [x] Probe GROMACS 2020.3 and a modern executable/fixture if actually available; otherwise record each runtime row as `NOT RUN`.
- [x] Record `SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE` separately in the report.
- [x] Only after source tests/compile pass, synchronize active release metadata from `0.6.18` to `0.6.19` and create current release notes.
- [x] Build `AutoGMX-Source-v0.6.19.zip` and `AutoGMX-Linux-v0.6.19.tar.gz` with SHA-256 sidecars; reopen, validate manifests/version/path filters/modes/checksums and local-path/secret exclusion.
- [x] Write `AUTOGMX_V0619_ANALYSIS_FULLY_RUNTIME_VALIDATED` only if both gates pass; when real GROMACS remains absent, write only `AUTOGMX_V0619_SOURCE_REGRESSION_PASS`.

## Decisions and explicit deferrals

- The supplied V8 specification is the approved design; the audit serves as the code-grounded implementation boundary.
- Keep the optional clustering-cutoff sensitivity scan deferred; it is explicitly not a release blocker.
- The current host has no discoverable GROMACS executable and the specified WSL path is absent; no runtime PASS can be inferred from fixtures or unit tests.
- Implementation and source publication are complete. `SOURCE_REGRESSION_GATE = PASS`; `SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN` because this environment has no GROMACS executable. The full runtime marker is intentionally absent.
