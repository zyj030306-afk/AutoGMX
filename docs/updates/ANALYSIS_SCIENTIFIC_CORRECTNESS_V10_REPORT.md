# AutoGMX v0.6.21 — Analysis Scientific Correctness V10 Report

Date: 2026-09-25  
Baseline: v0.6.20 / Analysis Scientific Correctness V9  
Scope: SASA spatial assembly, receptor-relative ligand imaging, and selection identity.

## Outcome

V10 adds two derived trajectory roles without replacing the V9 dual-trajectory model: `SASAAnalysisTrajectory` and `ReceptorRelativeLigandTrajectory`. SASA and protein-aligned ligand pose/positional metrics use the corresponding roles; distance, contacts, and H-bond remain on `GeometryAnalysisTrajectory`, while global RMSD/RMSF/PCA/DCCM/FEL remain on the V9 aligned route. Legacy `Complex` membership remains receptor plus primary ligand.

## SASA membership and spatial assembly

1. **Membership:** the canonical `SASA_Surface` remains the reviewed set of receptor, selected ligand components, and explicitly included bound cofactors/prosthetic groups. Bulk solvent and unrelated ions are excluded; the output group must be a subset of the surface.
2. **Spatial definition:** `SASASurfaceSpatialDefinition` records the surface group and membership hash separately from the assembly policy, anchor, component IDs/roles/counts, periodic-image policy, trajectory lineage, continuity evidence, box/time/order checks, and geometry status.
3. **Policy:** the resolver supports soluble `single_bound_complex` and `multi_component_bound_complex`. Membrane/extended, independent-solute, unknown, and unassigned-component cases are unsupported and fail closed as `SASA_ASSEMBLY_POLICY_UNSUPPORTED`; the implementation does not mechanically apply `-pbc cluster`.
4. **Trajectory:** `SASAAnalysisTrajectory` is assembled from the canonical geometry trajectory by whole-component lattice translations around the receptor anchor. It is not fitted. The TRR derivative records frame timestamps and triclinic boxes and preserves atom count/order and within-component geometry; provenance contains source/parent hashes and framewise image diagnostics. Only SASA consumes this role.
5. **Validation/trust:** `SASASurfaceGeometryValidator` checks canonical membership identity, exact component partition, trajectory role/parent, no fitting, preserved box/order, minimum-image continuity/ambiguity, and internal-geometry status. Split, unsupported, or unverifiable spatial evidence becomes `INVALID`, suppressing scientific interpretation. Membership validity alone is not a pass.
6. **P450 and multiple components:** Protein/receptor is the anchor. HEME, selected substrates/ligands, and configured bound components are mapped to the same receptor-relative image. All selected ligand components are processed against the same anchor. Ambiguous or unassigned components fail closed rather than being guessed.
7. **Synthetic SASA check:** the boundary-crossing Protein/HEME/substrate fixture verifies spatial assembly, unchanged component-internal distances, and a lower analytical overlapping-sphere exposed area than the split-image case. This is a geometric synthetic regression, not a GROMACS SASA runtime measurement.

## Ligand periodic imaging and observables

8. **Trajectory:** `ReceptorRelativeLigandTrajectory` is derived from `GeometryAnalysisTrajectory`. Ligand-minus-receptor displacement is unwrapped by frame-to-frame minimum-image increments, then fit to the receptor `Backbone` reference. Its role, source/parent hashes, image shifts, fit command, timestamps, boxes, and continuity evidence are recorded.
9. **Mapping semantics:** the first image is chosen by minimum image relative to the receptor; later images preserve continuous minimum-image increments. Half-box ties/ambiguous mappings fail closed. This is periodic equivalence mapping, not pocket tethering.
10. **Dissociation:** genuine relative translation accumulates in the unwrapped displacement. A synthetic trajectory retains a change from 0.5 Å relative displacement to 1.5 Å across a periodic representation change and then to 5.5 Å after real movement; the latter is not remapped into the pocket.
11. **Protein-aligned ligand pose RMSD:** routed through `ReceptorRelativeLigandTrajectory` after receptor Backbone fitting. Provenance distinguishes fit group, ligand measurement group, image policy, reference, atom mapping, implementation, and validator state.
12. **Ligand positional RMSF:** routed through the same receptor-relative fitted trajectory and explicitly labeled as internal motion + pose/orientation + relative translation. No ligand-self-aligned internal RMSF is currently exposed under this name; any future internal observable must use a separate mode/label.
13. **Trust gate:** `LigandPeriodicImageValidator` requires matching role/hash/parent evidence, a validated untethered image definition, and clean frame diagnostics. Missing/ambiguous evidence yields `LIGAND_POSE_RMSD_PBC_INVALID` or `LIGAND_POSITIONAL_RMSF_PBC_INVALID`; invalid results cannot be scientifically interpreted. A box-length-only RMSD heuristic is not the principal validator.

## Selection identity, provenance, cache and comparison

14. **`Complex`:** exactly `Receptor + Primary_Ligand`; this is the legacy numeric selection and remains unchanged.
15. **`Selected_Complex`:** receptor plus all selected ligands.
16. **`Molecular_Complex`:** receptor plus all selected ligands plus explicitly configured cofactors/prosthetic groups. Bulk solvent and unrelated ions are excluded.
17. **Identity evidence:** `SelectionIdentity` is derived from the actual NDX group and records group name, semantic type, atom count, sorted atom-membership hash, component IDs/roles. `SelectionIdentityValidator` rejects a missing/tampered index or report mismatch as `SELECTION_IDENTITY_MISMATCH` / INVALID. Reports prefer this evidence over configured-name inference.
18. **Legacy behavior:** `Complex` RMSD/Rg do not silently become all-ligand observables. A label/provenance correction with identical numeric membership needs report regeneration only; changed numeric membership needs reanalysis.
19. **Definition digest:** planned/realized identities include selection membership, SASA policy/role, ligand image policy/role, and positional observable mode. Changed definitions cause `SCIENTIFIC_CACHE_MISS`.
20. **Comparison:** SASA comparisons require matching surface membership and spatial policy/role; ligand positional comparisons require matching observable/imaging/trajectory semantics; selection semantic/component identity mismatches return `SCIENTIFIC_COMPARISON_INCOMPATIBLE`.

## Runtime validation and release gates

Real GROMACS binaries were unavailable on this host: no `gmx`, `gmx_mpi`, `gmx.exe` or `gmx_mpi.exe` on PATH and no configured `/data/Software/gromacs-gpu-2020.3/bin/gmx_mpi`. Therefore the following remain **NOT RUN**, not PASS: real GROMACS 2020.3, modern GROMACS, real SASA split-vs-assembled run, real ligand-PBC run, RMSD equivalence, contacts/mindist, legacy/modern H-bond, PCA covar/anaeig, and energy/parser runtime. The existing real RMSD test was skipped with `REAL_GMX_RMS_EQUIVALENCE = NOT RUN: GROMACS unavailable`.

| Gate | Status | Evidence |
|---|---|---|
| Focused V10 periodic assembly + identity | PASS | 17 tests passed. |
| Full Analysis suite | PASS | 756 passed, 13 skipped, 0 failed; 71 MDAnalysis/XTC deallocator warnings were emitted. Symlink-dependent tests skipped because this Windows host does not permit symlink creation. |
| Full project test coverage | PASS, composed verification | Full run: 3,679 passed, 33 skipped, one stale figure-title assertion failed. The assertion was updated to test V10 semantics; the complete affected figure-reporting module plus V10 identity module then passed (21 passed). No production source changed between those runs. Thus every collected test ID passed or skipped across the full and targeted runs; this was not one clean monolithic full-suite invocation. |
| Python compilation | PASS (source scope) | `compileall -q` passed for analysis, app, workflow, packaging, tests and all other release source directories; root Python scripts passed `py_compile`. The broad `compileall -q .` invocation also traversed unrelated historical scratch workspaces and reported it could not list two permission-restricted directories (`.pytest-full-v0611-20260908-r2`, `.pytest_cache`); no Python syntax errors were reported. |
| Release metadata/archive verification | PASS | Version synchronization passed. Source ZIP: 939 manifest files / 940 ZIP entries. Linux TAR.GZ: 807 unique entries; Linux executable modes, package version, V10 evidence files and checksum sidecars verified. Both archives were reopened; no bytecode/cache/test-temp/virtualenv entries or exact workspace-root path leaks were found. |
| Scientific runtime validation | NOT RUN | GROMACS not available; synthetic/mocked tests do not satisfy this gate. |

`SOURCE_REGRESSION_GATE = PASS` by the composed evidence above. The monolithic full-project run had one obsolete figure-label assertion; the assertion was updated to V10 semantics and the complete affected module was rerun successfully. The broad compileall scratch-directory limitation is disclosed above. The source-only release marker is `AUTOGMX_V0621_SOURCE_REGRESSION_PASS`. Do not mark this release `FULLY_RUNTIME_VALIDATED`.

## V10 contract answers

| # | Question | Answer |
|---:|---|---|
| 1 | How is `SASA_Surface` membership defined? | Canonical reviewed receptor + selected ligands + explicitly configured bound cofactors/prosthetic groups; membership hash comes from actual index atoms. |
| 2 | How is SASA spatial assembly defined? | Separate policy and component-level image mapping around the receptor anchor, recorded apart from membership. |
| 3 | Is `SASAAnalysisTrajectory` established? | Yes; it is a hashed geometry child, not fitted, and is used only by SASA. |
| 4 | Is surface PBC splitting validated? | Yes; image continuity, mapping ambiguity and component diagnostics are checked; invalid results fail closed. |
| 5 | Are P450 Protein/HEME/substrate components imaged consistently? | Yes, when topology/index metadata resolves all members; otherwise unsupported/invalid, not guessed. |
| 6 | Are multi-ligand SASA components checked together? | Yes; all selected ligand groups use the same receptor anchor and partition validation. |
| 7 | Does invalid SASA geometry fail closed? | Yes; validator returns INVALID and blocks scientific interpretation and command execution. |
| 8 | Is `ReceptorRelativeLigandTrajectory` established? | Yes; framewise ligand-relative-to-receptor imaging precedes receptor Backbone fitting. |
| 9 | How is ligand imaging performed? | Continuous frame-to-frame minimum-image unwrapping of ligand-minus-receptor displacement; ambiguous ties fail closed. |
| 10 | Can real dissociation be pulled back into the pocket? | No pocket tether is applied; genuine accumulated relative translation is retained. |
| 11 | Does protein-aligned ligand RMSD use the new trajectory? | Yes; the role is required and recorded in the RMSD provenance. |
| 12 | Does ligand positional RMSF use the new trajectory? | Yes; it is explicitly positional (internal + pose + relative translation). |
| 13 | Are internal and positional RMSF distinguished? | Positional RMSF is explicitly labeled; no self-aligned internal RMSF is conflated with it. |
| 14 | Exact `Complex` definition? | Legacy `Receptor + Primary_Ligand`, unchanged. |
| 15 | Exact `Selected_Complex` definition? | Receptor + all selected ligands. |
| 16 | Exact `Molecular_Complex` definition? | Receptor + selected ligands + explicitly configured cofactors/prosthetic groups. |
| 17 | Is actual membership hash-equivalent to reported identity? | `SelectionIdentityValidator` verifies NDX atom hash/count and semantic type; mismatch is INVALID. |
| 18 | Is legacy `Complex` numeric definition preserved? | Yes; new broader groups are separate observables. |
| 19 | Was real GROMACS 2020.3 run? | NOT RUN; executable unavailable. |
| 20 | Was modern GROMACS run? | NOT RUN; executable unavailable. |
| 21 | Was a real SASA PBC fixture run? | NOT RUN; synthetic geometry regression only. |
| 22 | Was a real ligand-PBC fixture run? | NOT RUN; synthetic frame fixtures only. |
| 23 | Did real RMSD equivalence pass? | NOT RUN; the gated real-GROMACS test was skipped because GROMACS is unavailable. |
| 24 | Did real contact PBC validation pass? | NOT RUN. |
| 25 | Did real legacy/modern H-bond runtime validation pass? | NOT RUN. |
| 26 | Did PCA `covar`/`anaeig` runtime pass? | NOT RUN. |
| 27 | Did real `gmx energy` parser runtime pass? | NOT RUN. |
| 28 | Which v0.6.20 SASA results need reanalysis? | Multi-component/P450/cofactor results without evidence of spatial continuity are unverified; reanalyze if split or equivalence cannot be established. |
| 29 | Which ligand RMSD/RMSF results need reanalysis? | Outputs with a detected image jump require reanalysis; outputs without receptor-relative evidence remain unverified pending continuity evidence. |
| 30 | Which results need report regeneration only? | Labels/provenance for numerically unchanged primary-only `Complex`; do not recompute those values. |
| 31 | Source regression gate? | PASS by composed full-suite + corrected affected-module evidence, source compilation, metadata consistency and archive verification. |
| 32 | Scientific runtime validation gate? | NOT RUN; no full-runtime-validated release claim is made. |

## v0.6.20 results requiring review

- **SASA:** old multi-component, P450/HEME, multi-ligand, and cofactor SASA whose framewise component imaging was not recorded is `LEGACY_RESULT_SPATIAL_VALIDITY_UNVERIFIED`. Reanalyze if the old trajectory was split or if no evidence can establish an equivalent assembled surface. Do not automatically invalidate a proved single-image result.
- **Ligand pose RMSD / positional RMSF:** old outputs without receptor-relative image evidence are unverified. If a periodic image jump occurred, reanalysis is required; if continuity evidence establishes no jump and the exact observable/selection matches, the numeric result may be retained.
- **Complex identity:** if only the report label/provenance was wrong and the actual primary-only membership is unchanged, regenerate the report; do not recalculate numbers. If the actual atom membership changes, reanalysis is required.
- **Unaffected observables:** do not force recalculation of receptor-only RMSD/RMSF, PCA, DCCM, FEL, thermodynamics, contacts or distance unless their own trajectory, selection, or definition evidence changed.

## Detailed evidence

The pre-repair audit is [ANALYSIS_V10_PRE_REPAIR_AUDIT.md](ANALYSIS_V10_PRE_REPAIR_AUDIT.md). Synthetic regressions are in `tests/test_analysis_v10_periodic_assembly.py` and `tests/test_analysis_v10_selection_identity.py`; the legacy Complex reporting expectation is updated in `tests/test_figure_reporting_v0533.py` to check actual primary-only membership.
