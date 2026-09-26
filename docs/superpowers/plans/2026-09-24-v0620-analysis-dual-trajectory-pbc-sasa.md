# AutoGMX v0.6.20 Dual Trajectory, Metric PBC and SASA Implementation Plan

> **Execution:** Inline in the current task. The user-supplied V9 specification is the approved behavior contract. This extracted source has no `.git` metadata, so commits are unavailable; each task still has a test gate.

**Goal:** Make every Analysis metric consume the scientifically correct trajectory, preserve periodic measurement where required, validate the complete SASA surface, and publish v0.6.20 with independent source/runtime gates.

**Architecture:** Reuse the existing centered and fitted outputs as geometry/aligned roles. Route metrics and resolve PBC from one policy module; build and validate a canonical surface from existing index/topology component evidence; bind roles/policies/surface to planned and realized identity, trust and comparison. Keep the V8 result/provenance architecture.

**Tech Stack:** Python 3, pytest, NumPy, MDAnalysis, existing CommandRunner/GROMACS capability probes and release builders.

## Global Constraints

- Monomer reconstruction order remains `whole → effective first-frame reference → nojump → mol/center → rot+trans fit`; sampling follows reconstruction.
- No second raw-to-PBC reconstruction path; `GeometryAnalysisTrajectory` is the only upstream source for `AlignedAnalysisTrajectory`.
- Measurement `-pbc` and tool reconstruction `-rmpbc` are independent switches. No unsupported modern flags on legacy H-bond.
- Preserve existing V8 RMSD zero tolerance, backend fingerprint, PCA eigenvector overlap, energy parser, trust/result registry, P450 chemistry taxonomy and viewer PBC roles.
- Fail closed when canonical SASA surface or required output membership cannot be verified.
- Source and real-tool release gates are separate; real GROMACS absent means runtime `NOT RUN`.
- Version remains 0.6.19 until source regression passes. Optional shared PCA basis, H-bond distributions and clustering sensitivity do not block this release.

## File responsibilities

- `analysis/trajectory.py`: expose geometry/aligned aliases and lineage evidence.
- `analysis/metric_pbc.py` (new): metric route and PBC policy values, version/help-supported flags and self-consistency checks.
- `analysis/capabilities.py`, `analysis/commands.py`, `analysis/standard.py`: resolve actual metric-specific argv and use the routed trajectory.
- `workflow/system_builder.py`, `analysis/sasa_surface.py` (new): construct/audit the SASA surface from atom membership/component evidence.
- `analysis/scientific_validation.py`: contact, metric-PBC and SASA surface trust gates.
- `analysis/plan.py`, `analysis/pipeline.py`, `analysis/standalone.py`, `analysis/comparison.py`: plan, cache, realized identity and quantitative comparison compatibility.
- `tests/test_analysis_v9_*.py`: periodic geometry, routing, surface, trust, digest and comparison regressions; existing V6–V8 tests remain active.
- V9 audit/report/release metadata: precise source/runtime gate evidence and artifacts.

### Task 1: Trajectory roles and router

- [ ] Add failing tests in `tests/test_analysis_v9_trajectories.py` asserting `processed["geometry"] == processed["centered"]`, `processed["aligned"] == processed["fitted"]`, no fit before geometry, fit input equals geometry, and exact RMSD reference string.
- [ ] Add the two aliases and parent/source metadata in `preprocess_trajectory()`; use the existing materialized outputs and keep compatibility aliases.
- [ ] Add `AnalysisTrajectoryRouter` with explicit role map (`distance`, `contacts`, `hbond`, `sasa` → geometry; `rmsd`, `rmsf`, `pca`, `dccm`, `fel` → aligned) and a missing-role error. Pass both paths into integrated and standalone standard-analysis options.
- [ ] Run the new test plus `tests/test_trajectory_preprocess_v0524.py` and viewer reference-role tests; expect command order and viewer outputs unchanged.

### Task 2: Metric PBC policy and command routing

- [ ] Add a failing synthetic periodic fixture in `tests/test_analysis_v9_metric_pbc.py`: for a 3 nm orthorhombic box, atoms at 0.05 and 2.95 nm have 0.10 nm minimum-image distance and pass a 0.45 nm contact cutoff; the direct nonperiodic distance is 2.90 nm. Assert generic `mindist -nopbc` and aligned input are INVALID.
- [ ] Implement `MetricPBCPolicy` and a resolver that reads `boolean_options[subcommand]["rmpbc"]` separately from `["pbc"]`; `mindist` preserves/explicitly enables measurement PBC, modern distance/H-bond may disable only duplicate rmpbc, and legacy H-bond receives only supported options.
- [ ] Route all standard geometry metrics and keep RMSD/RMSF/PCA/DCCM/FEL on aligned. Update contact parameters to include a typed `ContactDefinition` (groups, basis, cutoff, role/hash, minimum image, backend/version, actual command, sampling).
- [ ] Add `MetricPBCScientificValidator` and extend `ContactScientificValidator`; assert actual argv, trajectory role and policy agree. Run V8 exact-command, contact and H-bond regressions.

### Task 3: Canonical SASA surface

- [ ] Add failing tests in `tests/test_analysis_v9_sasa_surface.py` for receptor plus two ligands, protein/HEME/substrate, selected bound metal, bulk water/ion exclusion, missing secondary ligand, output-not-subset, and invalid `System` fallback. A near-heme substrate geometry fixture must show a nonzero occlusion change when heme is included.
- [ ] Build `SASA_Surface` from canonical molecular Solute plus explicitly selected component ranges in project and standalone index construction; record component membership/count/hash and reject bulk solvent. Keep `Complex` primary-only for its existing non-SASA consumers.
- [ ] Run complex-context `gmx sasa -surface group "SASA_Surface"` on geometry; validate each output group is a subset before subprocess invocation. Keep isolated-ligand outputs separate.
- [ ] Add `SASASurfaceScientificValidator` checking surface membership, required ligands/cofactors/HEME, solvent exclusion, output subset, probe/ndots argv parity, role and PBC policy. Run existing V7 SASA and trust regressions.

### Task 4: Identity, plan and comparison

- [ ] Add tests in `tests/test_analysis_v9_identity_comparison.py` showing a changed contact PBC/role or SASA membership changes planned digest, while unchanged aligned RMSD identity does not. Comparison returns `CONTACT_COMPARISON_INCOMPATIBLE` or a SASA incompatibility on mismatched policies/surfaces.
- [ ] Make the plan branch geometry metrics from `trajectory_center` and aligned metrics from `trajectory_fit`. Store per-role paths/hash/frame/time/atom evidence and per-metric policy in planned/realized definitions and summary/provenance.
- [ ] Include the new scientific definitions in integrated and standalone cache signatures. Add comparison checks for contact basis/cutoff/periodicity/geometry definition and SASA context/surface/probe/ndots.
- [ ] Run resume, standalone relocation, comparison and ensemble regression sets.

### Task 5: Scientific runtime matrix and reports

- [ ] Probe native and Ubuntu WSL GROMACS 2020.3 and modern binaries; if absent record `NOT RUN` for each real-tool row.
- [ ] Where executable/fixtures exist, run true whole/nojump/mol/fit, periodic mindist/distance, H-bond, SASA, RMSD full-series equivalence, gyrate, covar/anaeig, cluster/mdmat and energy checks with actual argv/output/trust evidence. Do not label synthetic fixtures as real-tool PASS.
- [ ] Write `ANALYSIS_SCIENTIFIC_CORRECTNESS_V9_REPORT.md` answering the 31 requested questions and reanalysis/retention policy, with `SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE` separately.

### Task 6: Source gate and v0.6.20 packaging

- [ ] Run focused V9/V6–V8, full `python -m pytest -q` with a workspace basetemp, and `python -m compileall -q analysis app workflow server tests packaging` in the complete Python environment.
- [ ] Only after the source regression gate passes, create `RELEASE_NOTES_v0.6.20.md` and `docs/releases/v0.6.20.md`, synchronize active version metadata with `packaging/versioning.py set 0.6.20`, and rerun release identity tests.
- [ ] Build Source ZIP and Linux TAR.GZ plus sidecars. Reopen both archives; verify version, manifest/entry hash, Linux modes, path filters, absence of cache/temp/venv/secrets/local checkout paths, and sidecar SHA-256.
- [ ] Emit only `AUTOGMX_V0620_SOURCE_REGRESSION_PASS` when runtime is `NOT RUN`; emit the full runtime marker only when both gates pass.
