# AutoGMX v0.6.21 — Analysis Scientific Correctness V10

## Analysis

- Added a separately identified, un-fitted `SASAAnalysisTrajectory` that assembles reviewed SASA components around a receptor anchor while preserving frame time, box, atom ordering, and component internal geometry.
- Added fail-closed spatial validation for canonical SASA membership, component partition, periodic-image continuity, and geometry. Unsupported membrane/extended and independent-solute policies are not guessed.
- Added `ReceptorRelativeLigandTrajectory` for protein-aligned ligand pose RMSD and positional RMSF. Minimum-image continuity removes image jumps without tethering ligands to the pocket or suppressing genuine movement/dissociation.
- Made selection identity evidence reflect actual NDX membership: `Complex = Receptor + Primary_Ligand`, `Selected_Complex = Receptor + all selected ligands`, `Molecular_Complex = Receptor + selected ligands + explicitly configured cofactors`.
- Added the V10 spatial/image/selection definitions to provenance, cache identity, trust decisions, and comparison compatibility while retaining the V9 dual-trajectory routing.

## Validation limits

- Source tests: 756 Analysis tests passed (13 skipped). Full project coverage is documented in [the V10 report](ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md), including the corrected legacy figure assertion and targeted rerun.
- Real GROMACS 2020.3/modern, SASA-PBC, ligand-PBC, RMSD, contacts, H-bond, PCA, and energy runtime validations were **NOT RUN** because no usable GROMACS executable was available on the build host.
- Release marker: `AUTOGMX_V0621_SOURCE_REGRESSION_PASS`; this is not a claim of full runtime validation.

For the scoped scientific definitions, legacy-result review guidance, and complete gate status, see [ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md](ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md).
