# AutoGMX v0.6.22 V11 SASA and Ligand Image Policy Design

**Goal:** Finish the V10 spatial correctness work by separating per-frame SASA image assembly from temporal ligand imaging, validating final SASA coordinates, fixing multi-chain receptor partitioning, decoupling isolated SASA, and reporting temporal unwrap uncertainty honestly.

**Architecture:** Keep `GeometryAnalysisTrajectory`, `AlignedAnalysisTrajectory`, `SASAAnalysisTrajectory`, `ReceptorRelativeLigandTrajectory`, the existing `_minimum_image()` primitive, and V10 provenance/cache/trust infrastructure. Add two explicit high-level policies and route each observable through the policy that matches its scientific definition. Add validators that consume final coordinates and independent evidence at trust boundaries.

**Tech Stack:** Python, NumPy, MDAnalysis, existing GROMACS command runner, pytest, current archive builders.

## Global constraints

- `SASAImagePolicy = PER_FRAME_NEAREST_IMAGE_ASSEMBLY`.
- `LigandTemporalImagePolicy = TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY`.
- SASA never depends on previous-frame SASA output coordinates.
- Ligand temporal imaging records a nearest-image continuity assumption; wrapped positions do not prove a unique physical branch.
- Reuse the existing triclinic `_minimum_image()` implementation.
- `Complex = Receptor + Primary_Ligand` remains unchanged.
- Unsupported membrane, independent-solute and unresolved extended assemblies fail closed.
- Real GROMACS evidence is never inferred from synthetic or mocked tests.
- The source release marker is `AUTOGMX_V0622_SOURCE_REGRESSION_PASS` unless all required real runtime tests pass.

## Design

### 1. Policy and writer boundary

`analysis/periodic_assembly.py` will expose separate high-level functions:

- `write_sasa_assembly_trajectory(...)`: for each frame, assemble all receptor anchor chains first, then map each bound component by the current raw component reference relative to the current assembled anchor. It applies one lattice translation to the whole component and writes final coordinates. It does not read or update a previous-frame output position.
- `write_receptor_relative_ligand_trajectory(...)`: retains temporal nearest-image continuity for ligand-minus-receptor displacement and records its assumption and evidence. It remains the only writer that uses previous-frame raw/relative state.

Both functions call the existing `_minimum_image()` and shared coordinate/box utilities. `ComponentImageReference(mode="center_of_geometry")` is recorded in each definition and enters digest/comparison identity.

### 2. SASA final-coordinate validation

`SASASurfaceCompactnessValidator` will reopen the materialized SASA trajectory. For every frame it will calculate the actual output reference points, independently compute the nearest image relative to the assembled receptor anchor, and compare the final output displacement and lattice representation. It will validate timestamps, box vectors, atom order and component internal geometry from the existing evidence. The validator will not accept a shift log as its only evidence. A component-anchor atomic geometry cross-check will examine representative heavy/contact atoms for small ligands, HEME and small cofactors; an obviously worse image is INVALID and inconclusive heuristic evidence is SUSPECT.

### 3. Multi-chain receptor and topology coherence

Chain groups are a receptor decomposition only when their union equals `Receptor` and every pair is disjoint. All valid chains become `anchor_components`, with the first as primary anchor and later chains as receptor anchor subunits. Chain overlap returns `MULTICHAIN_RECEPTOR_PARTITION_INVALID`. Ligand/cofactor overlap remains invalid. Each non-anchor assembly component must have topology evidence for one molecule or an explicit shared-image approval; otherwise `SASA_COMPONENT_NOT_TRANSLATION_COHERENT` is returned. The assembled receptor anchor is reused for ligand imaging, and multi-chain evidence is recorded as `MULTICHAIN_LIGAND_ANCHOR_VALIDATED` or `MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED`.

### 4. Isolated SASA dependency graph

Complex-context SASA consumes `SASAAnalysisTrajectory` and requires canonical membership, spatial assembly and compactness validation. Isolated ligand/receptor SASA consumes `GeometryAnalysisTrajectory` (or a separately validated whole component trajectory), validates only the requested component selection, whole status and finite input coordinates, and does not read complex spatial status. Provenance, planned/realized definitions, cache keys, registry status and report language identify isolated and complex observables independently.

### 5. Temporal unwrap risk assessment

`LigandTemporalUnwrapAssessment` records status, assumption text, minimum-image steps, sampling intervals, lattice ties, risk frames, velocity evidence, predictive evidence and confidence. A normal periodic crossing is valid under the nearest-image assumption; exact lattice ties are `AMBIGUOUS`; sparse or weakly supported branches are `SUSPECT`. No raw displacement half-box rule is used, including for triclinic cells. Velocity is a cross-check only. SUSPECT propagates to ligand pose RMSD and positional RMSF; AMBIGUOUS/INVALID blocks interpretation. Genuine dissociation remains in receptor-relative distance and is never pocket-tethered.

### 6. Provenance, cache and reporting

V11 fields are added to existing definition digests and comparison compatibility: high-level policy, component reference mode, chain partition, topology coherence, compactness policy, isolated/complex observable type, temporal assumption and risk assessment. Reports say that SASA is spatially assembled under the configured AutoGMX nearest-image policy and that ligand trajectories are reconstructed under the nearest-image temporal-continuity assumption. They do not claim biological proof or unique physical branch recovery.

## Error handling and trust

Invalid or unsupported component partitions, final-coordinate compactness failures, ambiguous image ties and missing whole/anchor evidence fail closed for the affected observable. Isolated SASA may remain VALID when complex SASA is INVALID. Trust states are propagated per observable; a shared `sasa_valid` flag is not used to suppress independent isolated results.

## Regression matrix

- Orthorhombic, triclinic and skewed-triclinic `_minimum_image()` calls, including exact ties.
- SASA 1→5→9 cumulative-drift fixture: old cumulative representation fails compactness; per-frame assembly ends at the nearest image and passes.
- Final-trajectory tampering fails compactness even when shift diagnostics are unchanged.
- Exact disjoint multi-chain receptor partition passes; overlapping chains return `MULTICHAIN_RECEPTOR_PARTITION_INVALID`; all chains appear in `anchor_components`.
- Multi-chain P450 Protein/HEME/substrate assembly passes compactness and uses the assembled receptor anchor.
- Disconnected component fails translation-coherence validation.
- Invalid complex assembly with whole valid ligand yields invalid complex SASA and valid isolated ligand SASA using Geometry.
- Normal ligand boundary crossing is valid under the temporal assumption; exact tie is ambiguous; sparse evidence is suspect; true dissociation is retained.
- Temporal risk propagates to pose RMSD/positional RMSF and V11 policy fields change cache/comparison identity.

## Release evidence

Run focused V11 and existing Analysis tests, then a clean full `python -m pytest -q`, source-directory compilation plus `python -m compileall -q .` where permissions allow, version consistency, source/Linux archive reopen checks, SHA-256 checks, path/secret/bytecode filters and Linux modes. Probe GROMACS 2020.3 and modern binaries; if unavailable, record every runtime row as `NOT RUN` and publish only the source regression marker.
