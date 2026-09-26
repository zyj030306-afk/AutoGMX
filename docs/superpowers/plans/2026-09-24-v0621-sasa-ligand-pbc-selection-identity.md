# AutoGMX v0.6.21 SASA Assembly, Ligand Imaging and Selection Identity Plan

> Execution: inline in the current task. The user-provided V10 contract authorizes implementation. The source snapshot has no Git metadata, so commits are unavailable.

**Goal:** Validate spatially assembled SASA, make protein-aligned ligand pose/positional observables periodic-image safe, and make reported complex identities agree with actual NDX membership.

**Architecture:** Keep V9 GeometryAnalysisTrajectory and AlignedAnalysisTrajectory. Add SASAAnalysisTrajectory and ReceptorRelativeLigandTrajectory as derived artifacts, each with explicit PBC policy, hash lineage, scientific validator and cache identity. Centralize the three complex selection meanings and derive SelectionIdentity from actual index membership. Reuse the current result registry, digest, resume, comparison and reporting systems.

**Tech Stack:** Python, NumPy, MDAnalysis XTC readers/writers, GROMACS `trjconv`, existing index/manifest/validator infrastructure, pytest.

## Global constraints

- `Complex = Receptor + Primary_Ligand` remains the legacy numeric observable.
- `Selected_Complex = Receptor + all selected ligands`.
- `Molecular_Complex = Receptor + selected ligands + configured cofactors/prosthetic groups`.
- SASA image assembly must preserve internal coordinates, atom order, box and timestamps and must not rotate/translate the trajectory.
- Receptor-relative ligand imaging must retain true relative motion and dissociation; no pocket tether or universal distance cutoff.
- Unsupported membrane/extended or independent-solute cases fail closed unless their assembly is explicitly defined.
- Runtime results from mocks/synthetic data are never labeled real GROMACS validation.
- Keep source and runtime release gates distinct; do not bump version until the source gate passes.

## File map

- `workflow/system_builder.py`, `analysis/standalone.py`: materialize the same taxonomy groups while preserving existing `Complex` membership.
- `analysis/selection_identity.py` (new), `analysis/standard.py`: canonical actual-membership hash and per-output identity evidence.
- `analysis/periodic_assembly.py` (new), `analysis/trajectory.py`: framewise minimum-image component placement, trajectory writing, topology/time/box preservation and lineage.
- `analysis/standard.py`, `analysis/scientific_validation.py`: create/use SASAAnalysisTrajectory and ReceptorRelativeLigandTrajectory; fail closed on spatial/image discontinuities and internal-geometry changes.
- `analysis/plan.py`, `analysis/pipeline.py`, `analysis/standalone.py`, `analysis/comparison.py`: assembly, image mapping, observable type and membership in identity/cache/comparison.
- `analysis/scientific_report.py`: report exact selection semantics and hashes; remove configured-name inference that contradicts actual membership.
- `tests/test_analysis_v10_*.py` plus affected V6–V9 tests: spatial split/assembly, image jumps versus real motion/dissociation, selection identity, digest/resume/comparison.
- `ANALYSIS_V10_PRE_REPAIR_AUDIT.md`, V10 report, v0.6.21 release notes and release record.

### Task 1: Complex taxonomy and SelectionIdentity

- Add `Primary_Ligand`, `Selected_Complex`, and `Molecular_Complex` in project and standalone index construction without changing existing group membership/order before legacy groups.
- Add `SelectionIdentity` with group name, semantic type, atom count, sorted-index SHA-256, component IDs and roles derived from actual groups.
- Attach identity to molecular objects/provenance. Validate the recorded atom list/hash and semantic type; mismatches become INVALID trust evidence.
- Correct report defaults so Complex Rg/RMSD says receptor plus primary ligand. Keep selected and molecular complexes separate.
- Test all three exact memberships for Protein + Ligand_A primary + Ligand_B secondary + HEME; test report and stored hash match NDX.

### Task 2: SASA assembly policy and trajectory

- Add explicit policies `single_bound_complex`, `multi_component_bound_complex`, `membrane_or_extended_system`, and `independent_solutes`; unsupported topology/context returns `SASA_ASSEMBLY_POLICY_UNSUPPORTED`.
- Implement a shared triclinic minimum-image translation for whole components. Use receptor as anchor, move selected bound ligands/cofactors by lattice vectors only, and preserve atom ordering, frame times, dimensions and within-component geometry.
- Materialize `SASAAnalysisTrajectory` from geometry, record source/parent hashes, assembly policy, per-frame correction and validation evidence. SASA alone consumes it.
- Validate expected members, shared image, continuity, internal geometry, output subset, surface atom count and actual argv. Invalid geometry suppresses scientific interpretation.
- Test periodic-edge protein/HEME/substrate membership-valid-but-split input becomes assembled, geometry remains unchanged, split detection fails closed, solvent stays excluded, and unsupported policies fail closed.

### Task 3: Receptor-relative ligand trajectory

- For each selected ligand, unwrap ligand-minus-receptor COM displacement using minimum-image frame-to-frame increments. This prevents image jumps while retaining cumulative real translation/dissociation.
- Apply receptor rot+trans fitting after imaging, materialize `ReceptorRelativeLigandTrajectory`, and record framewise image shifts, box/time/atom evidence and parent hash.
- Route protein-aligned ligand pose RMSD and positional RMSF through this role. Label positional RMSF explicitly; do not combine it with ligand-self-aligned internal RMSF.
- Add `LigandPeriodicImageValidator`; uncorrected jumps invalidate positional RMSF and pose interpretation. Never use RMSD/box-length alone as the validator.
- Test boundary-only image changes give continuous pose/RMSF, genuine pocket movement increases them, and dissociation remains distant and is not mapped back to the pocket.

### Task 4: Scientific identity, cache and comparison

- Add SASA assembly policy and assembled trajectory identity, receptor-relative mapping identity, ligand observable mode, and all selection membership digests to planned/realized definitions.
- Require cache mismatch on every new definition change; validate derived trajectory hashes/parents on resume.
- Reject comparisons with mismatched selection semantic type, membership/component roles, SASA assembly, ligand image policy, or trajectory role.
- Verify unaffected receptor-only RMSD/RMSF/PCA/DCCM/FEL/thermodynamic identities remain compatible when their definitions do not change.

### Task 5: Runtime, release and evidence

- Probe the configured GROMACS 2020.3 binary, native modern GROMACS, WSL, and other configured executables. Run real-tool matrices only where executable and independently inspected fixtures are available.
- Keep `SOURCE_REGRESSION_GATE` and `SCIENTIFIC_RUNTIME_VALIDATION_GATE` separate and record each required row as PASS/FAIL/NOT RUN with actual argv and artifacts.
- Run focused V10, Analysis V6–V9, full pytest and compileall; only after source regression passes, synchronize 0.6.21, build source/Linux archives, reopen them and verify manifests, hashes, filters and Linux modes.
- If real GROMACS is unavailable, leave runtime `NOT RUN` and emit only `AUTOGMX_V0621_SOURCE_REGRESSION_PASS`.
