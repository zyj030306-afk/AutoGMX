# AutoGMX v0.6.20 — Analysis Scientific Correctness V9

Date: 2026-09-24. Source baseline: v0.6.19. The source tree has no Git metadata, so no commit identity is claimed.

## Gate status

```text
SOURCE_REGRESSION_GATE = PASS
SCIENTIFIC_RUNTIME_VALIDATION_GATE = NOT RUN
AUTOGMX_V0620_SOURCE_REGRESSION_PASS
```

Source evidence: V9-focused tests, V6–V8 and integrated/standalone resume and comparison regressions passed. The final full project run completed with **3653 passed, 33 skipped, 12 subtests passed, 77 warnings**; `python -m compileall -q analysis app workflow server tests packaging` exited 0. The skips are platform capability and unavailable GROMACS cases. The final source-package and Linux archive reopening, version and SHA-256 checks are recorded in `docs/releases/v0.6.20.md`.

Native `gmx`/`gmx_mpi` are absent. Ubuntu WSL has no `gmx`/`gmx_mpi` on PATH, and `/data/Software/gromacs-gpu-2020.3/bin/gmx_mpi` is absent. Command-fixture and synthetic geometry tests are **not** real GROMACS execution. No numerical equivalence or production scientific-readiness claim is made.

## Answers to the required 31 questions

1. **Geometry chain:** selected raw time interval → `whole` → effective first-frame reference → `nojump` → `mol`/center, materialized as `md_center.xtc`. Multimer mode keeps its established `whole → cluster(Multimer_Aggregate) → mol`/center route. Sampling is not inserted before continuity reconstruction.
2. **Aligned chain:** GeometryAnalysisTrajectory → `rot+trans` fit → `md_fit.xtc`; aligned SHA-256 records the geometry SHA-256 as parent. Heavy-analysis sampling occurs later.
3. **Geometry metrics:** distance, contacts/mindist, H-bond, SASA, secondary structure, and residue mean-smallest-distance matrix/mdmat.
4. **Aligned metrics:** RMSD, RMSF, PCA, DCCM, FEL/basins, gyration, clustering and trajectory animation. Thermodynamic EDR analysis is not a coordinate trajectory metric.
5. **Contacts on `md_fit.xtc`?** No. Generic `gmx mindist` consumes `md_center.xtc`.
6. **Contacts `-nopbc`?** No. The default generic command explicitly receives `-pbc`; tool reconstruction flags are not conflated with measurement PBC.
7. **Minimum-image actually enabled?** Source-level argv and policy require it, and the 3-nm synthetic boundary case distinguishes 0.10-nm minimum-image distance from 2.90-nm direct distance. Real GROMACS numeric confirmation is **NOT RUN**.
8. **Contact validator?** Yes. It rejects aligned input, disabled/unresolved minimum-image policy, `-nopbc`, or missing explicit `-pbc`. All-atom fallback remains SUSPECT, not a heavy-atom result.
9. **Distance trajectory?** Geometry, for batch and per-ligand fallback.
10. **Distance measurement PBC?** The resolver keeps `-pbc` where help advertises it; `-rmpbc` is handled independently. An unresolved backend policy cannot be interpreted as verified periodic geometry.
11. **H-bond trajectory?** Geometry for modern, legacy, and fallback paths.
12. **Modern H-bond policy?** Use help-probed `-normpbc` only for duplicate molecule reconstruction and `-pbc` for periodic measurement when supported; actual argv and backend geometry scope are recorded.
13. **Legacy H-bond periodicity?** Backend-intrinsic and **unverified** without a real version-specific run. Modern flags are not invented for legacy; semantic fallback stays SUSPECT.
14. **SASA surface source?** The run-owned index's canonical molecular `Solute`, selected ligand components, and explicitly reviewed bound/cofactor atoms form `SASA_Surface`; the atom list, count, components and SHA-256 membership digest are audited.
15. **Bulk solvent exclusion?** Yes: water, bulk ions and configured solution/cosolvent residues are excluded; a bound ion needs explicit component/index evidence.
16. **All selected ligands?** Every required selected ligand/component index group must be a subset of `SASA_Surface`, including secondary ligands; otherwise the complex-context output fails closed.
17. **P450 HEME?** Integrated P450 mode requires a HEM/HEME/HEC-containing surface and fails closed if it is missing. Standalone inputs have no P450 catalytic-mode declaration; identified heme/cofactor groups are still included and required when present.
18. **Relevant cofactors?** Identified cofactor index groups are required in the canonical surface. Reviewed bound components are added from topology component ranges.
19. **Output subset?** Every complex-context `-output` selection is checked against the surface before invoking `gmx sasa`; the validator repeats the membership and argv check.
20. **`surface=System` fallback?** Removed. Invalid/missing canonical membership is reported as `SASA_SURFACE_UNAVAILABLE` or a component/subset error; it is never replaced with bulk-solvent `System`.
21. **Duplicated RMSD reference string?** It was already absent in the audited v0.6.19 source. The exact `effective_analysis_trajectory_frame_0` value now has a V9 regression; V8 numerical RMSD logic was not rewritten.
22. **Real GROMACS 2020.3?** NOT RUN; the configured WSL binary is absent.
23. **Real modern GROMACS?** NOT RUN; no native/WSL executable was found.
24. **Real contact PBC golden test?** NOT RUN. Only synthetic minimum-image arithmetic and command/provenance tests ran.
25. **Real full-series RMSD equivalence?** NOT RUN; no independent GROMACS curve or calibration fixture was available.
26. **Real SASA test?** NOT RUN. Membership, output subset and synthetic heme-occlusion tests are source-level evidence only.
27. **Real PCA `covar`/`anaeig`?** NOT RUN. Existing V8 command, TRR/SVD and provenance regressions passed, but cross-version execution remains unverified.
28. **v0.6.19 results requiring recomputation:** contacts produced from fitted coordinates or `mindist -nopbc`; periodic distance results whose trajectory/PBC definition changed; H-bond results using the old aligned path; and complex-context SASA whose old `Complex` omitted selected ligands, HEME or cofactors. Any changed input, backend, command, surface, role or corrupted role hash also causes a scientific cache miss. A whole-bundle resume can miss even when one unaffected aligned metric remains numerically valid.
29. **Results that may be retained:** unchanged source TPR/XTC/EDR/index/GRO files and lineage evidence; aligned RMSD/RMSF/PCA/DCCM/FEL numeric artifacts whose original scientific definition and trust evidence remain compatible. They are retained as auditable evidence, not silently promoted into a newly trusted V9 bundle merely because the version changed.
30. **Source gate?** PASS for the full regression and compile; version/archive integrity evidence is in the release record.
31. **Scientific runtime gate?** NOT RUN. The full `AUTOGMX_V0620_SCIENTIFIC_RUNTIME_PASS` marker is intentionally absent.

Optional shared PCA basis, H-bond geometry-distribution comparison, and clustering cutoff sensitivity were not used as correctness substitutes and remain outside this release's blocking scope.
