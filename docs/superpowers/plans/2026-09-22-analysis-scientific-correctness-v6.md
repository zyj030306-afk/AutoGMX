# Analysis Scientific Correctness v6 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Align AutoGMX v0.6.17 Analysis observable definitions, executed GROMACS commands, provenance, cache/resume identity, trust gate, and report language without replacing the existing result/trust/P450/comparison architecture.

**Architecture:** Preserve `AnalysisResult`, `AnalysisStatus`, artifact manifests, provenance, registry, checkpoint/resume, and the existing trajectory/RMSD/comparison interfaces. Add small validation/identity helpers at existing boundaries, make trajectory preprocessing and artifact collection explicit, and route diagnostics through the existing trust publication path. Use synthetic/unit regressions for deterministic semantics and report real GROMACS verification as not run when no executable is available.

**Tech Stack:** Python 3.14, pathlib/dataclasses/JSON, NumPy, pytest, existing GROMACS `CommandRunner` and MDAnalysis adapters.

## Global Constraints

- Verify the current source before changing it; do not invent behavior from the prompt alone.
- Keep the two v0.6.17 analysis packages synchronized if both are present; this source tree is the authoritative package when no second tree is found.
- Do not use exception swallowing, RMSD baseline subtraction, fabricated FEL probabilities, command-name-only backend selection, mock PASS as real-GROMACS PASS, hidden frame clamps, or unsupported kinetic terminology.
- Preserve P450/heme, comparison/ensemble, HPC/Windows/Linux, result registry, trust, manifest, provenance, and resume architecture.
- If a real GROMACS executable is unavailable, write `REAL_GROMACS_VERIFICATION = NOT RUN`.

---

### Task 1: Evidence audit and reproducible baseline

**Files:**
- Create: `ANALYSIS_V6_PRE_REPAIR_AUDIT.md`
- Create: `docs/superpowers/plans/2026-09-22-analysis-scientific-correctness-v6.md`
- Test/inspect: `analysis/standalone.py`, `analysis/trajectory.py`, `analysis/plan.py`, `analysis/plotting.py`, `analysis/energy_landscape.py`, `analysis/pca.py`, `analysis/hbond.py`, `analysis/capabilities.py`, `analysis/provenance.py`, and focused analysis tests.

**Interfaces:**
- Produces a source-evidence matrix with module, function, current behavior, actual command, observable, expected scientific meaning, risk, correction, and regression strategy.

- [x] **Step 1: Read the task specification, skill instructions, and search for handoff files.**
- [x] **Step 2: Run the requested standalone regression with a workspace-local basetemp and record environment permission failure separately from code results.**
- [ ] **Step 3: Complete the audit from source and test evidence, explicitly marking unverified real-tool behavior.**

### Task 2: Structured standalone artifact collection

**Files:**
- Modify: `analysis/standalone.py:_summary_output_paths`, cache publication helpers.
- Test: `tests/test_analysis_trust_standalone_v0614.py` and a new focused regression module if needed.

**Interfaces:**
- `_summary_output_paths(summary: dict[str, Any]) -> list[Path]` collects only explicit artifact/path fields and manifest records; narrative/statistics strings are never converted to candidate paths.

- [ ] **Step 1: Add failing cases for long/Chinese/JSON-like/non-path text, valid/missing relative paths, absolute paths, and structured artifact records.**
- [ ] **Step 2: Implement typed field collection with root-aware resolution and de-duplication.**
- [ ] **Step 3: Run focused standalone tests and verify no ordinary string reaches `Path.is_file/stat`.**

### Task 3: Monomer trajectory and sampling semantics

**Files:**
- Modify: `analysis/trajectory.py`, `analysis/plan.py`, `analysis/standalone.py`, sampling/provenance integration.
- Test: `tests/test_trajectory_preprocess_v0524.py` plus new synthetic PBC/sampling regressions.

**Interfaces:**
- Monomer policy executes adequate-resolution PBC reconstruction, effective first-frame reference capture, `-pbc nojump`, then center/wrap policy and fit; multimer policy remains separate.
- Sampling output contains requested, estimated, and actual evidence including timestamps, stride, monotonicity, duplicate/reset/gap diagnostics.

- [ ] **Step 1: Replace the old center-before-nojump test contract with a synthetic cross-box trajectory regression.**
- [ ] **Step 2: Implement separate `MonomerTrajectoryPolicy` and `MultimerTrajectoryPolicy` metadata and move analysis downsampling after continuity reconstruction.**
- [ ] **Step 3: Capture/record effective PBC reference identity and actual postprocessing frame evidence.**
- [ ] **Step 4: Update the machine-readable plan and focused tests.**

### Task 4: Scientific/cache identity and trust validators

**Files:**
- Modify: `analysis/standalone.py`, `analysis/provenance.py`, `analysis/result_model.py` or existing validator boundary, checkpoint/resume compatibility code.
- Test: new cache identity and validator regressions, existing trust/cache tests.

**Interfaces:**
- Define deterministic `AnalysisDefinitionDigest`, `ExecutionDigest`, and `PresentationDigest` payloads; scientific parameters affect cache/resume, presentation-only parameters do not.
- Add/extend `ScientificValidationResult` validators while keeping `AnalysisStatus` and `allows_scientific_interpretation` as the trust gate.

- [ ] **Step 1: Add cache-hit/miss tests for each scientific parameter and presentation-only parameter.**
- [ ] **Step 2: Implement digest payloads and summary/checkpoint compatibility checks.**
- [ ] **Step 3: Route trajectory/sampling/RMSD/SASA/H-bond/PCA/XVG/FEL/thermodynamic diagnostics into existing trust publication.**
- [ ] **Step 4: Run focused identity/trust regressions.**

### Task 5: Observable/backend correctness

**Files:**
- Modify: `analysis/first_frame_rmsd.py`, `analysis/rmsd.py`, `analysis/standard.py`, `analysis/hbond.py`, `analysis/capabilities.py`, `analysis/pca.py`, `analysis/contacts.py`, `analysis/clustering.py`, `analysis/residue_interactions.py`.
- Test: focused RMSD/SASA/H-bond/PCA/DCCM/contacts/clustering/chemistry tests and capability fixtures.

**Interfaces:**
- RMSD first-frame invariant is validated without post-hoc baseline subtraction.
- SASA reports isolated versus complex-context selections and stderr/radii diagnostics.
- H-bond and gyrate dispatch uses version plus help signature; PCA/DCCM record fitting, PBC, and mass-weighting ownership; contacts/clustering/chemistry provenance names exact definitions.

- [ ] **Step 1: Add failing semantic/provenance tests.**
- [ ] **Step 2: Implement minimal observable and backend dispatch corrections.**
- [ ] **Step 3: Run focused tests; leave real-tool tests skipped/not-run when GROMACS is absent.**

### Task 6: XVG/FEL/statistics/thermodynamics/report language

**Files:**
- Modify: `analysis/plotting.py`, `analysis/energy_landscape.py`, `analysis/free_energy.py`, `analysis/scientific_report.py`, thermodynamic helpers.
- Test: `tests/test_fel_and_pca_provenance.py` and new malformed-XVG/FEL/statistical wording tests.

**Interfaces:**
- Strict XVG parser returns structured diagnostics and trust-relevant errors.
- Both FEL implementations mask empty bins, require explicit/known temperature, timestamp-align paired XVGs, and call minima geometric FEL basins rather than kinetic states.
- Report wording distinguishes descriptive plateau and within-trajectory uncertainty from convergence/replica claims.

- [ ] **Step 1: Add failing parser/FEL/report tests.**
- [ ] **Step 2: Implement strict diagnostics, masked bins, timestamp matching, explicit temperature, and terminology changes.**
- [ ] **Step 3: Validate thermodynamic statistic source and bootstrap naming/metadata.**

### Task 7: Full regression, documentation, and release artifacts

**Files:**
- Create: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V6_REPORT.md`
- Modify: release/manifest files only as required by existing packaging workflow.

**Interfaces:**
- Final report answers all 30 required questions and includes `RESULTS_REQUIRING_REANALYSIS`, `RESULTS_SAFE_TO_RETAIN`, `REAL_GROMACS_VERIFICATION_STATUS`, and `KNOWN_REMAINING_LIMITATIONS`.

- [ ] **Step 1: Run focused analysis tests, full `pytest`, and `python -m compileall -q .`.**
- [ ] **Step 2: Probe real GROMACS availability and run only supported real-tool regressions; otherwise record `REAL_GROMACS_VERIFICATION = NOT RUN`.**
- [ ] **Step 3: Rebuild source/Linux archives with fresh hashes and verify manifests if the existing release workflow applies.**
- [ ] **Step 4: Write the final report from measured results, not assumptions.**
