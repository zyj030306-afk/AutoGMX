# AutoGMX v0.6.22 V11 SASA and Ligand Image Policy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish V11 scientific correctness by separating per-frame SASA assembly from temporal ligand imaging, validating final SASA coordinates, fixing multi-chain receptor partitioning, decoupling isolated SASA, and propagating temporal uncertainty into trust and cache identity.

**Architecture:** Preserve V10 `GeometryAnalysisTrajectory`, `AlignedAnalysisTrajectory`, `SASAAnalysisTrajectory`, `ReceptorRelativeLigandTrajectory`, `_minimum_image()`, selection identity, result registry, provenance, resume and comparison systems. Add two explicit high-level policies and use narrow validators and routing changes at the existing boundaries.

**Tech Stack:** Python, NumPy, MDAnalysis, existing GROMACS command runner, pytest, packaging/versioning scripts.

## Global Constraints

- `SASAImagePolicy = PER_FRAME_NEAREST_IMAGE_ASSEMBLY`.
- `LigandTemporalImagePolicy = TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY`.
- SASA cannot use previous-frame SASA output coordinates.
- Ligand temporal imaging records a nearest-image continuity assumption and never claims unique physical branch recovery.
- Reuse the existing triclinic `_minimum_image()` implementation.
- `Complex = Receptor + Primary_Ligand` remains unchanged.
- Unsupported membrane, independent-solute, unresolved extended assemblies and noncoherent components fail closed.
- Isolated SASA may be valid while complex SASA is invalid.
- Synthetic and mocked tests are never reported as real GROMACS validation.
- Do not bump the version until the source gate passes.

---

### Task 1: Establish V11 test fixtures and policy contracts

**Files:**
- Modify: `tests/test_analysis_v10_periodic_assembly.py` or create `tests/test_analysis_v11_periodic_assembly.py`
- Create: `tests/test_analysis_v11_sasa_ligand_policy.py`
- Modify: `analysis/periodic_assembly.py` only for exported policy constants/types if tests require a named contract

**Interfaces:**
- Consumes: existing `_minimum_image()`, `write_periodic_assembly_trajectory()`, `discover_sasa_spatial_components()`.
- Produces: failing tests that name `SASAImagePolicy`, `LigandTemporalImagePolicy`, separate writer entry points, exact multi-chain error codes, and isolated SASA independence.

- [ ] **Step 1: Add policy and regression tests before implementation**

```python
def test_v11_policies_have_distinct_scientific_semantics():
    assert SASA_IMAGE_POLICY == "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"
    assert LIGAND_TEMPORAL_IMAGE_POLICY == "TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY"
    assert SASA_IMAGE_POLICY != LIGAND_TEMPORAL_IMAGE_POLICY

def test_sasa_1_5_9_uses_each_frame_nearest_image(tmp_path):
    result = write_sasa_assembly_trajectory(...)
    assert result["frame_reference_positions"] == pytest.approx([1.0, 5.0, -1.0])

def test_final_coordinate_tampering_fails_compactness(tmp_path):
    result = write_sasa_assembly_trajectory(...)
    tamper_final_component_coordinate(result["path"])
    validation = validate_scientific_evidence("sasa_compactness", evidence_for(result))
    assert validation.code == "SASA_SURFACE_GEOMETRY_INVALID"

def test_exact_multichain_partition_returns_all_anchor_components(tmp_path):
    definition = discover_sasa_spatial_components(index_with_disjoint_chains)
    assert definition["status"] == "VALID"
    assert [item["component_id"] for item in definition["anchor_components"]] == ["Protein_Chain_1", "Protein_Chain_2"]

def test_overlapping_multichain_partition_fails_closed(tmp_path):
    definition = discover_sasa_spatial_components(index_with_overlapping_chains)
    assert definition["code"] == "MULTICHAIN_RECEPTOR_PARTITION_INVALID"
```

- [ ] **Step 2: Run the focused tests and record the expected failures**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-contract-red tests/test_analysis_v11_sasa_ligand_policy.py --tb=short`  
Expected: FAIL because the new policy constants, writers and compactness validator do not yet exist.

- [ ] **Step 3: Keep fixture data minimal**

Use five to eight atom MDAnalysis fixtures with explicit box dimensions, timestamps and atom groups. Include orthorhombic, triclinic, 1→5→9 SASA, two disjoint receptor chains, overlapping chains, HEME, ligand and a disconnected two-molecule component. Do not add a new fixture framework.

### Task 2: Split SASA and ligand high-level writers

**Files:**
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/trajectory.py`
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py`

**Interfaces:**
- Consumes: `_minimum_image()`, existing component specifications, V10 output evidence.
- Produces: `write_sasa_assembly_trajectory(...)`, `write_receptor_relative_ligand_trajectory(...)`, `SASA_IMAGE_POLICY`, `LIGAND_TEMPORAL_IMAGE_POLICY`, and role-specific definition fields.

- [ ] **Step 1: Define explicit policy constants and component reference metadata**

```python
SASA_IMAGE_POLICY = "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"
LIGAND_TEMPORAL_IMAGE_POLICY = "TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY"
COMPONENT_IMAGE_REFERENCE = {"mode": "center_of_geometry", "version": 1}
```

Include these dictionaries in `sasa_spatial_definition` and `ligand_image_definition` so their values enter existing plan/digest serialization.

- [ ] **Step 2: Extract shared input and output helpers without changing `_minimum_image()`**

Move only coordinate loading, component membership checks, TRR writing, hash calculation, box/time evidence, and internal geometry checks into private helpers. Keep `_minimum_image()` byte-for-byte unchanged unless a new regression proves a mathematical defect.

- [ ] **Step 3: Implement per-frame SASA assembly**

For each frame, assemble all receptor anchor components first. Compute each target component’s current reference relative to that frame’s assembled anchor, call `_minimum_image()`, apply exactly one lattice translation to that component, and write the coordinates. Do not read previous frame output coordinates or update cumulative target positions. Record frame reference positions, lattice choices and policy metadata.

- [ ] **Step 4: Implement the ligand temporal writer as the only cumulative path**

Retain previous raw relative positions only in `write_receptor_relative_ligand_trajectory()`. Record:

```python
"assumption": "successive saved frames are sufficiently sampled for nearest-image continuity to be physically meaningful",
"policy": LIGAND_TEMPORAL_IMAGE_POLICY,
"pocket_tether": False,
```

Preserve true cumulative relative movement and dissociation.

- [ ] **Step 5: Route V10 preparation through the separate functions**

`prepare_v10_spatial_analysis_trajectories()` must call the SASA writer for `SASAAnalysisTrajectory` and the ligand writer for `ReceptorRelativeLigandTrajectory`. Preserve output paths, parent hashes, fit command and existing role names.

- [ ] **Step 6: Run policy and trajectory regressions**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-policy-green tests/test_analysis_v11_sasa_ligand_policy.py tests/test_analysis_v10_periodic_assembly.py --tb=short`  
Expected: all policy, 1→5→9, triclinic, dissociation and existing V10 tests pass.

### Task 3: Validate final SASA coordinates and topology coherence

**Files:**
- Modify: `analysis/scientific_validation.py`
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/trajectory.py`
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py`

**Interfaces:**
- Consumes: final `SASAAnalysisTrajectory`, spatial definition, component metadata and `_minimum_image()`.
- Produces: `SASASurfaceCompactnessValidator`, `AssemblyComponentTopologyValidator`, `sasa_compactness` validation kind, and trust codes `SASA_SURFACE_SPATIALLY_ASSEMBLED`, `SASA_SURFACE_PBC_SPLIT`, `SASA_SURFACE_GEOMETRY_INVALID`, `SASA_COMPONENT_NOT_TRANSLATION_COHERENT`.

- [ ] **Step 1: Add topology/coherence validation before writing**

Validate each non-anchor component as one topology molecule or an explicitly approved shared-image unit. Return `SASA_COMPONENT_NOT_TRANSLATION_COHERENT` before writing when disconnected members would require different images. Carry the component evidence into the spatial definition and digest.

- [ ] **Step 2: Add final-coordinate compactness validation**

Implement a validator that opens `definition["path"]`, reads every frame, calculates final anchor and component references from output coordinates, recomputes the nearest image using the recorded box, and compares the actual displacement to the expected per-frame representation. Reject final-coordinate mismatch even when `jump_diagnostics` are internally consistent.

- [ ] **Step 3: Add representative atomic geometry cross-check**

For HEME, small ligand and small cofactor components, compare minimum representative heavy/contact atom distances for the chosen image against nearby alternative lattice images. Return INVALID when the chosen image is clearly worse; return SUSPECT when the evidence is insufficient. Keep the cross-check bounded to representatives rather than an all-protein O(N²) scan.

- [ ] **Step 4: Compose compactness with the existing SASA geometry validator**

`SASASurfaceGeometryValidator` must require compactness status `VALID` after membership, role, parent, box/order and internal geometry checks. Do not remove the existing membership validator.

- [ ] **Step 5: Run tamper and topology regressions**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-compactness tests/test_analysis_v11_sasa_ligand_policy.py -k 'compactness or topology or triclinic' --tb=short`  
Expected: final-coordinate tampering and disconnected components fail closed; valid orthorhombic/triclinic output passes.

### Task 4: Fix multi-chain receptor discovery and ligand anchor evidence

**Files:**
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/trajectory.py`
- Modify: `analysis/standard.py` only where ligand anchor evidence is attached
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py`

**Interfaces:**
- Consumes: NDX groups `Receptor`, `Protein_Chain_*`, ligand/cofactor groups, V10 multimer trajectory evidence.
- Produces: exact chain partition metadata, all anchor components, `MULTICHAIN_RECEPTOR_PARTITION_INVALID`, `MULTICHAIN_LIGAND_ANCHOR_VALIDATED`, `MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED`.

- [ ] **Step 1: Validate chain union and pairwise disjointness**

When chain groups exist, require `union(chains) == Receptor` and every pair intersection to be empty. Return the exact V11 invalid code for overlap or incomplete union. If no chain decomposition exists, preserve the single receptor anchor behavior.

- [ ] **Step 2: Return every valid chain as an anchor component**

Return the first chain as `receptor_primary_anchor` and all later chains as `receptor_anchor_subunit`. Do not pass chain groups through the target component `add()` path. Keep ligand/cofactor overlap rules unchanged for non-anchor components.

- [ ] **Step 3: Assemble the receptor anchor before targets**

The SASA writer maps secondary receptor chains to the primary anchor for the current frame, then maps HEME/ligands/cofactors against the complete assembled receptor. The ligand writer records whether the upstream geometry/multimer evidence proves the full receptor anchor coherent; otherwise it returns `MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED` and fails closed for positional observables.

- [ ] **Step 4: Run multi-chain regressions**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-multichain tests/test_analysis_v11_sasa_ligand_policy.py -k 'multichain or chain or p450' --tb=short`  
Expected: exact disjoint chains pass and appear in `anchor_components`; overlapping chains fail with the exact code; multi-chain P450 assembly remains compact.

### Task 5: Decouple isolated and complex-context SASA

**Files:**
- Modify: `analysis/standard.py`
- Modify: `analysis/trajectory_roles.py`
- Modify: `analysis/scientific_validation.py`
- Modify: `analysis/plan.py`, `analysis/pipeline.py`, `analysis/standalone.py`
- Modify: `analysis/scientific_report.py`
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py`

**Interfaces:**
- Consumes: `GeometryAnalysisTrajectory`, `SASAAnalysisTrajectory`, canonical surface definition and isolated selection groups.
- Produces: separate `ComplexContextSASAStatus`, `IsolatedLigandSASAStatus`, `IsolatedReceptorSASAStatus`, `ComponentWholeValidator`, isolated trajectory/policy provenance and digest fields.

- [ ] **Step 1: Add isolated whole validation**

Implement `ComponentWholeValidator` for the selected ligand or receptor group. It must verify group membership, finite input coordinates and whole-component evidence without reading complex spatial status.

- [ ] **Step 2: Split trajectory and validation selection in `run_sasa_output()`**

For `isolated=True`, use `GeometryAnalysisTrajectory` and the isolated group as both surface and output. Skip complex `sasa_spatial_definition` and compactness checks. For complex-context outputs, require `SASAAnalysisTrajectory`, valid surface membership, valid spatial assembly and valid compactness.

- [ ] **Step 3: Make provenance and cache identity observable-specific**

Isolated provenance must identify `trajectory_role="geometry"`, `observable_type="isolated_ligand_sasa"` or `isolated_receptor_sasa`, and a whole/selection definition. Complex provenance must identify `trajectory_role="SASAAnalysisTrajectory"`, `observable_type="complex_context_sasa"`, and the V11 spatial fields. Include these fields in existing planned/realized definitions and resume checks.

- [ ] **Step 4: Propagate independent trust states and report wording**

An invalid complex result must not change a valid isolated result. Reports must state “isolated ligand/receptor SASA” for isolated outputs and “complex-context SASA assembled under the configured AutoGMX nearest-image policy” for complex outputs.

- [ ] **Step 5: Run the independence regression**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-isolated tests/test_analysis_v11_sasa_ligand_policy.py -k isolated --tb=short`  
Expected: invalid complex plus whole valid ligand yields invalid complex SASA, valid isolated ligand SASA, Geometry trajectory in its command and no complex assembly claim in provenance.

### Task 6: Add temporal unwrap risk assessment and trust propagation

**Files:**
- Modify: `analysis/periodic_assembly.py`
- Modify: `analysis/scientific_validation.py`
- Modify: `analysis/standard.py`
- Modify: `analysis/plan.py`, `analysis/pipeline.py`, `analysis/standalone.py`, `analysis/comparison.py`
- Modify: `analysis/scientific_report.py`
- Test: `tests/test_analysis_v11_sasa_ligand_policy.py`

**Interfaces:**
- Consumes: ligand frame diagnostics, timestamps, box vectors, optional velocities and receptor-relative distances.
- Produces: `LigandTemporalUnwrapAssessment`, risk fields, trust propagation and comparison/cache identity.

- [ ] **Step 1: Add evidence-based assessment**

Record `status`, `nearest_image_continuity_assumption`, `minimum_image_step`, `sampling_interval`, `lattice_tie_frames`, `risk_frames`, `velocity_evidence_available`, `predictive_evidence_available`, `confidence`, and `heuristic=True`. Use nearest-lattice geometry from `_minimum_image()`; do not use raw displacement > half-box as an alias rule.

- [ ] **Step 2: Handle the four temporal regressions**

Normal boundary crossing returns `VALID_UNDER_NEAREST_IMAGE_ASSUMPTION`; exact ties return `AMBIGUOUS`; sparse or branch-ambiguous evidence returns `SUSPECT`; genuine dissociation remains in the cumulative receptor-relative distance. Velocity, when present, is only a cross-check.

- [ ] **Step 3: Propagate assessment to ligand observables**

SUSPECT yields SUSPECT pose RMSD/positional RMSF with scientific interpretation restricted. AMBIGUOUS or INVALID yields the existing invalid codes and `allows_scientific_interpretation=False`. Preserve internal ligand self-aligned RMSF independence if that observable exists.

- [ ] **Step 4: Add multi-chain anchor status to ligand definition**

If upstream multimer evidence validates a coherent full receptor, record `MULTICHAIN_LIGAND_ANCHOR_VALIDATED`; otherwise record `MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED` and fail closed rather than inventing a second receptor assembly.

- [ ] **Step 5: Update digest and comparison gates**

Include temporal policy, assumption, assessment status/confidence, multi-chain anchor status and component reference in existing definition digests. Reject comparisons with incompatible risk/policy/trajectory role; do not invalidate receptor-only metrics whose definitions are unchanged.

- [ ] **Step 6: Run temporal regressions**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-temporal tests/test_analysis_v11_sasa_ligand_policy.py -k 'temporal or dissociation or alias or tie' --tb=short`  
Expected: normal crossing passes under the explicit assumption, exact tie is ambiguous, sparse evidence is suspect, and dissociation remains large.

### Task 7: Integrate V11 tests, reports and release metadata

**Files:**
- Modify: `tests/test_analysis_v10_periodic_assembly.py`, `tests/test_analysis_v10_selection_identity.py`, `tests/test_figure_reporting_v0533.py` only where V11 semantics require updated assertions
- Create: `ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md`
- Create: `RELEASE_NOTES_v0.6.22.md`
- Create: `docs/releases/v0.6.22.md`
- Modify: `packaging/build_release_archives.py`
- Modify: `packaging/build_server_release.py`
- Modify: `tests/test_release_identity.py`, `tests/test_release_versioning.py`

**Interfaces:**
- Consumes: completed V11 definitions, validator outputs, test counts and runtime probe results.
- Produces: complete 41-question V11 report, release notes, archive inclusion and version test expectations.

- [ ] **Step 1: Add focused V11 tests to the regular suite**

Run the V11 test module together with all existing V10–V6 Analysis tests. Ensure test names cover each required regression and do not label synthetic results as runtime PASS.

- [ ] **Step 2: Write the V11 report**

Answer all 41 attachment questions explicitly, including policy split, final-coordinate validation, multi-chain outcomes, isolated dependency, temporal assumption/risk, runtime status, reanalysis guidance and both release gates.

- [ ] **Step 3: Write release notes and release record**

Record `AUTOGMX_V0622_SOURCE_REGRESSION_PASS` only after the source gate. Keep `RELEASE_NOTES_v0.6.21.md` unchanged. State real runtime rows as NOT RUN when binaries are unavailable.

- [ ] **Step 4: Extend archive inclusion and version tests**

Add V11 audit/report/release files to source and Linux archive lists. Update current README/release workflow expectations only after the source tests pass.

### Task 8: Final source gate, version bump and archive verification

**Files:**
- Modify through `python packaging/versioning.py set 0.6.22`: `version.py`, `pyproject.toml`, installer metadata, runtime compatibility generation and any active current-release metadata.
- Create: `dist/AutoGMX-Source-v0.6.22.zip`, `dist/AutoGMX-Source-v0.6.22.zip.sha256`, `dist/v0.6.22/AutoGMX-Linux-v0.6.22.tar.gz`, `dist/v0.6.22/AutoGMX-Linux-v0.6.22.tar.gz.sha256`.

**Interfaces:**
- Consumes: all completed V11 code, tests, reports and release lists.
- Produces: source-gate PASS marker, verified v0.6.22 archives and separate runtime gate status.

- [ ] **Step 1: Run focused and Analysis regression suites**

Run: `python -m pytest -p no:cacheprovider -q --basetemp=.pytest-v11-focused tests/test_analysis_v11_sasa_ligand_policy.py tests/test_analysis_v10_periodic_assembly.py tests/test_analysis_v10_selection_identity.py tests/test_analysis_v9_*.py tests/test_analysis_v8_*.py tests/test_analysis_v7_*.py --tb=short`  
Expected: zero failures.

- [ ] **Step 2: Run a clean full project test command**

Run exactly: `python -m pytest -q` from the source root.  
Expected: `0 failed`; record platform skips and warnings without converting them to failures or runtime validation.

- [ ] **Step 3: Compile and check version consistency**

Run: `python -m compileall -q .` and `python packaging/versioning.py check`.  
Expected: compileall completes without source syntax errors; version check reports `{"status":"PASS","version":"0.6.22"}`. If historical scratch directories are inaccessible, rerun compileall over all release source directories and record the permission limitation explicitly.

- [ ] **Step 4: Synchronize v0.6.22 only after source tests pass**

Create `RELEASE_NOTES_v0.6.22.md` and `docs/releases/v0.6.22.md`, then run:

```powershell
python packaging/versioning.py set 0.6.22
python packaging/versioning.py check
```

- [ ] **Step 5: Build and reopen both archives**

Run:

```powershell
python packaging/build_release_archives.py --source-only
python packaging/build_server_release.py --linux-only --output-dir dist/v0.6.22 --release-version 0.6.22
```

Reopen each archive and verify version, manifest/file count, SHA-256 sidecar, Linux executable modes, V11 evidence files, no `__pycache__`, `.pyc`, pytest temp, virtualenv, secret, or machine-specific absolute path entries.

- [ ] **Step 6: Probe runtime and finalize report**

Probe native GROMACS, the configured 2020.3 path and WSL. Run the real matrix only when a usable executable and inspected fixture are present. Otherwise record every real runtime row as `NOT RUN` and publish only `AUTOGMX_V0622_SOURCE_REGRESSION_PASS`.
