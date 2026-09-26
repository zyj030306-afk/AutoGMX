# AutoGMX v0.6.20 — Analysis Scientific Correctness V9

- Materialize named GeometryAnalysisTrajectory (`md_center.xtc`) and AlignedAnalysisTrajectory (`md_fit.xtc`) roles without duplicating raw PBC reconstruction. Record both hashes, source/parent lineage, frame/time/atom evidence and their metric routes.
- Route distance, contacts, H-bond, SASA, secondary structure and residue-distance matrices to geometry; retain aligned RMSD/RMSF/PCA/DCCM/FEL paths. Preserve the V8 RMSD numerical method and viewer PBC roles.
- Separate tool molecule reconstruction from periodic measurement. Generic `mindist` explicitly uses `-pbc` on geometry; modern selection tools use help-supported `-normpbc` and `-pbc` independently. Legacy H-bond periodicity remains unverified and fallback remains SUSPECT.
- Build and audit `SASA_Surface` from molecular solute plus selected ligands and reviewed bound/cofactor atoms, excluding bulk solvent. Require every complex-context output to be a surface subset; P450 mode requires HEME. Isolated-ligand SASA remains a separate observable.
- Add metric PBC, contact and SASA trust validation; bind definitions to plans, realized provenance, integrated/standalone resume and quantitative comparison compatibility. Changed scientific definitions trigger reanalysis rather than silent cache reuse.

`SOURCE_REGRESSION_GATE = PASS`: full pytest **3653 passed, 33 skipped, 12 subtests passed**; compile, version and archive integrity checks are detailed in [the V9 report](ANALYSIS_SCIENTIFIC_CORRECTNESS_V9_REPORT.md) and [release record](docs/releases/v0.6.20.md).

`SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN`: no real GROMACS 2020.3 or modern executable is available on this host/Ubuntu WSL. Synthetic/command-fixture PASS is not production numerical validation. Reanalysis and retention rules are in the V9 report.

```text
AUTOGMX_V0620_SOURCE_REGRESSION_PASS
```
