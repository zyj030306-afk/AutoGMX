# AutoGMX v0.6.23 Analysis Scientific Correctness V12 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the remaining v0.6.22 source-level Analysis identity, provenance, single-frame SASA, comparison, trust and release-boundary defects without changing the reviewed numerical algorithms or claiming real GROMACS validation.

**Architecture:** Keep `SASAAnalysisTrajectory` as the per-frame spatial representation and `ReceptorRelativeLigandTrajectory` as the temporal ligand representation. Put shared scientific constants in one small `analysis/scientific_identity.py` module; make plan, realized evidence, provenance, cache and comparison consume the same identifiers. Separate trajectory definitions from fit definitions, and keep temporal image diagnostics on temporal observables only.

**Tech Stack:** Python 3.10+, pytest, MDAnalysis synthetic fixtures, existing GROMACS command/provenance adapters, deterministic ZIP/TAR.GZ builders.

## Global Constraints

- Preserve the existing SASA per-frame nearest-image algorithm, triclinic `_minimum_image()`, multichain partition, isolated SASA decoupling and temporal ligand algorithm.
- Do not execute or simulate real GROMACS validation; report `SCIENTIFIC_RUNTIME_VALIDATION_GATE = USER_VALIDATION_REQUIRED` / `NOT RUN`.
- The canonical implementation generation is exactly `v0.6.23-analysis-scientific-correctness-v12`.
- The canonical SASA machine image policy is exactly `PER_FRAME_NEAREST_IMAGE_ASSEMBLY`.
- Global generation bump intentionally permits one-time broad cache invalidation; do not add per-observable generation fields.
- Only synchronize release version and build archives after focused, Analysis, full pytest, compileall and archive checks pass.

---

### Task 1: Add shared scientific identity constants

**Files:**
- Create: `analysis/scientific_identity.py`
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/pipeline.py`
- Modify: `analysis/standalone.py`
- Test: `tests/test_analysis_v12_scientific_identity.py`

**Interfaces:**
- Produces `ANALYSIS_IMPLEMENTATION_GENERATION`, `SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE`, `SASA_IMAGE_POLICY_ID`, `SASA_MAPPING_DESCRIPTION`, `SASA_COMPONENT_IMAGE_REFERENCE`, and `GEOMETRY_UNFITTED_METRICS`.
- Existing imports of `analysis.periodic_assembly.SASA_IMAGE_POLICY` remain valid as an alias.

- [x] **Step 1: Write tests for one canonical generation and SASA ID.** Assert both cache paths expose the V12 generation, the periodic assembly alias equals the shared SASA ID, and no active scientific source contains the old v0.6.19/V8 generation.
- [x] **Step 2: Implement the shared constants and import them from active modules.** Replace both generation literals and the periodic assembly SASA literal; do not edit historical reports or release notes.
- [x] **Step 3: Run the focused identity tests.**

Run: `python -m pytest -q tests/test_analysis_v12_scientific_identity.py`

Expected: PASS.

---

### Task 2: Unify SASA image schema and allow single-frame spatial evidence

**Files:**
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/plan.py`
- Modify: `analysis/scientific_validation.py`
- Test: `tests/test_analysis_v12_sasa_policy.py`

**Interfaces:**
- Produces `validate_sasa_frame_evidence(definition) -> dict[str, Any]` for spatial SASA evidence.
- `validate_frame_image_diagnostics(definition)` remains the temporal ligand validator.

- [x] **Step 1: Add failing tests for canonical fields and one-frame SASA.** Use a one-frame Protein+Ligand fixture and a one-frame Protein+HEME+substrate fixture; require `VALID`, `SINGLE_FRAME`, `NOT_APPLICABLE`, and the canonical `image_policy_id`. Assert planned and realized SASA definitions use the same ID.
- [x] **Step 2: Update writer evidence without changing coordinate mapping.** Record `image_policy_id`, human `mapping_description`, `component_image_reference`, `assembly_policy`, and separate `temporal_status`; use `SINGLE_FRAME` for one frame. For SASA, mark temporal status `NOT_APPLICABLE` and make overall evidence valid when spatial geometry is valid; retain temporal `INSUFFICIENT_DATA` for the ligand writer.
- [x] **Step 3: Implement SASA-specific frame validation.** Require at least one frame, valid per-frame component mappings, finite boxes, coherent membership and compactness inputs; do not require jump diagnostics or two timestamps. Route `SASASurfaceGeometryValidator` through it.
- [x] **Step 4: Update `planned_metric_definitions` and observable digests.** Use the same canonical ID, mapping description, assembly policy and center-of-geometry reference in planned, realized and digest payloads.
- [x] **Step 5: Run V12 SASA tests and existing V10/V11 SASA tests.**

Run: `python -m pytest -q tests/test_analysis_v12_sasa_policy.py tests/test_analysis_v10_periodic_assembly.py tests/test_analysis_v11_sasa_ligand_policy.py`

Expected: PASS with no real GROMACS execution.

---

### Task 3: Separate geometry trajectory provenance from fit provenance

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/scientific_validation.py`
- Modify: `analysis/comparison.py`
- Test: `tests/test_analysis_v12_provenance.py`

**Interfaces:**
- Produces `TrajectoryRoleProvenanceValidator.validate(evidence) -> ScientificValidationResult`.
- Geometry metric provenance exposes `trajectory_definition` and a null fit definition; aligned metrics preserve actual fit evidence.

- [x] **Step 1: Add failing geometry/aligned provenance tests.** Cover distance, contacts, hbond, secondary_structure and residue_contact_matrix with `trajectory_role="geometry"`, no fit flags and null fit fields; cover receptor RMSD/PCA as aligned and fitted. Include a command with a geometry `-fit` flag and require `TRAJECTORY_PROVENANCE_INCONSISTENT`.
- [x] **Step 2: Implement centralized provenance normalization.** In `make_provenance` and `with_command_evidence`, force only the geometry metric set to `fit_applied=false`, `fit_group=null`, `fit_reference=null`; put the trajectory description in `trajectory_definition`.
- [x] **Step 3: Implement and apply the validator to actual resolved commands.** Compare `trajectory_role`, `-f` path/role evidence and `fit_flags`; fail closed on unknown role or inconsistent fit state.
- [x] **Step 4: Update `_fit_identity` to read only the fit object.** Do not fall back from top-level trajectory description into fit reference.
- [x] **Step 5: Run V12 provenance tests and existing metric-PBC/command tests.**

Run: `python -m pytest -q tests/test_analysis_v12_provenance.py tests/test_analysis_v9_metric_pbc.py tests/test_analysis_v8_commands.py`

Expected: PASS.

---

### Task 4: Add distance and H-bond scientific comparison identities

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/comparison.py`
- Test: `tests/test_analysis_v12_comparison_identity.py`

**Interfaces:**
- Produces `_distance_scientific_identity(provenance) -> object | None` and `_hbond_scientific_identity(provenance) -> object | None`.
- `_compatibility` returns `DISTANCE_COMPARISON_INCOMPATIBLE` or `HBOND_COMPARISON_INCOMPATIBLE` when effective definitions differ or are incomplete.

- [x] **Step 1: Add failing identity tests.** Distinguish COM/COG/atom observables, geometry/aligned roles, minimum-image/PBC/rmpbc ownership, selection semantics and backend family. For H-bond, vary backend family, cutoffs, angle convention, donor/acceptor policies, merge policy and PBC. Verify raw GROMACS version alone does not reject identical effective definitions, while legacy versus modern semantic families do.
- [x] **Step 2: Emit complete definitions from standard analysis provenance.** Add explicit distance measurement type, center and mass semantics, selection semantics, backend and resolved metric PBC; retain actual command evidence. Add H-bond semantic-family fields derived from effective geometry and backend.
- [x] **Step 3: Implement fail-closed comparison helpers and compatibility gates.** Keep version as provenance evidence unless semantic family differs.
- [x] **Step 4: Run V12 and existing comparison tests.**

Run: `python -m pytest -q tests/test_analysis_v12_comparison_identity.py tests/test_analysis_v9_identity_comparison.py tests/test_analysis_comparison_v0613.py`

Expected: PASS.

---

### Task 5: Fix SASA identity and trust aggregation

**Files:**
- Modify: `analysis/comparison.py`
- Modify: `analysis/standard.py`
- Test: `tests/test_analysis_v12_trust.py`

**Interfaces:**
- SASA comparison identity includes `image_policy_id`, component image reference, assembly policy, compactness policy and role.
- SASA trust aggregation follows `INVALID/FAILED/BLOCKED > SUSPECT > VALID` and treats unknown validation status as invalid.

- [x] **Step 1: Add failing tests.** Compare old temporal SASA ID against current per-frame ID and require `SASA_COMPARISON_INCOMPATIBLE`; test planned/realized/trajectory/digest/comparison equality; test produced+scientific INVALID, VALID+SUSPECT, all VALID and unknown validation state.
- [x] **Step 2: Implement the canonical SASA identity and strict trust reducer.** Read both outcome-level and provenance-level validation records, preserve isolated/complex separation, and never promote missing or unknown validation to VALID.
- [x] **Step 3: Audit contacts/H-bond/PCA/trajectory/comparison reducers and change only evidence-backed invalid-state omissions.**
- [x] **Step 4: Run V12 trust and comparison tests plus existing trust tests.**

Run: `python -m pytest -q tests/test_analysis_v12_trust.py tests/test_analysis_comparison_trust_v0614.py tests/test_analysis_trust_pipeline_v0614.py tests/test_analysis_trust_standalone_v0614.py`

Expected: PASS.

---

### Task 6: Add V12 reports and manual Real GROMACS checklist

**Files:**
- Create: `REAL_GROMACS_VALIDATION_CHECKLIST.md`
- Create: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V12_REPORT.md`
- Create: `RELEASE_NOTES_v0.6.23.md`
- Create later: `docs/releases/v0.6.23.md`

- [x] **Step 1: Write the manual checklist with command templates and expected comparison items.** Cover GROMACS 2020.3 and modern `trjconv`, `rms`, `rmsf`, `distance`, `mindist`, `hbond`, `sasa`, `gyrate`, `mdmat`, `covar`, `anaeig`, `energy`, modern `hbond`, `gyrate`, `dssp`, `anaeig -over`, and the listed periodic/P450/PCA/energy fixtures. Record commands and expected evidence only; do not record fabricated results.
- [x] **Step 2: After final source tests, write the V12 report and release notes from actual evidence.** Answer all 29 required questions, disclose cache invalidation separately from numerical invalidity, and set runtime gate to `USER_VALIDATION_REQUIRED` / `NOT RUN`.

---

### Task 7: Version metadata, archive payloads and source release gate

**Files:**
- Modify: `version.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/installer.nsi`, `workflow/runtime_capabilities.py`, `README.md`
- Modify: `packaging/build_release_archives.py`, `packaging/build_server_release.py`
- Create: `docs/releases/v0.6.23.md`
- Create: `dist/AutoGMX-Source-v0.6.23.zip`, checksum
- Create: `dist/v0.6.23/AutoGMX-Linux-v0.6.23.tar.gz`, checksum

- [x] **Step 1: Run focused V12, all Analysis tests and full `python -m pytest -q` on the final source state.** Require zero failures; rerun the full suite after any source or test edit.
- [x] **Step 2: Run named-source `python -m compileall -q analysis app compatibility config configs environment installer packaging runtime server templates tests vendor virtualization workflow` and `python packaging/versioning.py check`.**
- [x] **Step 3: Only after the source gate passes, synchronize active metadata to 0.6.23 and add V12 payload entries to both archive builders.** Do not modify v0.6.22 historical notes.
- [x] **Step 4: Re-run version consistency and release tests, build both archives and `.sha256` files, reopen them, and verify version, manifest, paths, file counts, permissions, no caches/temporary outputs/virtualenv/secrets/machine paths.**
- [x] **Step 5: Commit the completed V12 source and release evidence with a clear message.** Do not push.
