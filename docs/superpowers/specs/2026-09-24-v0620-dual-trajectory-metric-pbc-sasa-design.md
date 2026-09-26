# AutoGMX v0.6.20 Analysis V9 Design

Date: 2026-09-24  
Source basis: current v0.6.19 files and `ANALYSIS_V9_PRE_REPAIR_AUDIT.md`. The user-supplied V9 contract defines the target behavior and release gates. This source snapshot has no `.git` metadata, so this specification is saved without a commit.

## Decision and boundaries

Reuse `md_center.xtc` as the canonical GeometryAnalysisTrajectory and `md_fit.xtc` as its AlignedAnalysisTrajectory child. This adds semantic roles to the existing single reconstruction path; the raw trajectory is never reconstructed twice. Existing `centered`/`fitted` keys remain compatibility aliases. The viewer path, V8 RMSD numerical implementation, PCA overlap mathematics, trust model, result registry and historical releases remain in their existing architecture.

A second raw-to-PBC branch would introduce two continuity definitions, while ad hoc trajectory selection inside each metric would make provenance and cache identity drift. The role router is the single source for each metric's input.

## Data flow and interfaces

`preprocess_trajectory()` returns `geometry` and `aligned` paths plus per-role SHA-256, atom count, frame count, timestamp status and parent/source hashes. The geometry artifact is the output of `whole → effective reference → nojump → mol/center` for monomers (the existing aggregate cluster route for multimers). The aligned artifact is produced only by applying `rot+trans` fitting to geometry.

`AnalysisTrajectoryRouter` maps coordinate metrics to a required role. Distance, contacts/mindist, H-bond, SASA and other box-relative distance metrics consume geometry. RMSD, RMSF, PCA, DCCM, FEL and other alignment-dependent coordinates consume aligned. Metric call sites request a trajectory by metric name; a missing required role fails before launching the tool. The plan, realized definition and per-output provenance record this same role/path/hash.

`MetricPBCPolicy` records trajectory role, upstream reconstruction owner, tool molecule reconstruction, measurement minimum-image PBC, supported flags, backend/version and rationale. The resolver reads the probed `boolean_options` for `pbc` and `rmpbc` separately. `gmx mindist` preserves/enables measurement `-pbc` on geometry; modern `distance`/`hbond` use supported `-normpbc` for duplicate molecule reconstruction while preserving `-pbc`. Legacy H-bond receives only flags actually found in its own help; unknown periodic behavior is recorded and trust remains cautious. Aligned coordinate metrics retain their existing fit/PBC ownership where source evidence supports it.

`ContactDefinition` carries receptor/ligand atom basis, minimum atom-pair metric, cutoff, geometry role/hash, minimum-image policy, backend/version, actual resolved argv and sampling. Contact validation rejects aligned input or disabled minimum-image PBC in the default generic mode. Comparison requires compatible atom basis, cutoff, metric PBC and geometry-trajectory definition.

## SASA surface

`SASA_Surface` is an index group built from canonical molecular `Solute` membership plus explicitly identified selected receptor/ligand/cofactor and bound-metal component ranges. Project topology component metadata (`component_id`, `component_kind`, atom range) and standalone selected ligand/index data provide reviewed membership. Bulk water, bulk cosolvents and bulk ions are excluded; a selected structural metal is included only with explicit component evidence. The generated group records component members, atom count and a membership digest.

Before `gmx sasa`, validate that the surface exists, includes every required selected ligand and P450 HEME/cofactor, excludes bulk solvent, and contains each output selection. The complex-context surface always uses `SASA_Surface`; isolated ligand SASA keeps its separate surface and name. `SASASurfaceScientificValidator` also checks probe/ndots against the resolved argv, trajectory role and backend PBC policy. Missing or contradictory membership fails closed with `SASA_SURFACE_UNAVAILABLE` or `SASA_OUTPUT_NOT_SUBSET_OF_SURFACE`.

## Identity, trust and compatibility

Planned scientific identity stores metric-to-role/PBC definitions, ContactDefinition inputs and SASA surface membership digest. Realized identity stores both trajectory hashes, atom/time evidence, actual command, surface member count/components and validation status. Resume and standalone cache reuse compare these fields; a scientific mismatch is a cache miss. Comparison refuses quantitative contacts/SASA pairs when their scientific definitions differ. v0.6.19 contact, distance, H-bond or complex-context SASA results with changed role/PBC/surface require reanalysis; unaffected aligned metrics may retain compatible numeric results.

## Verification and release

Add command-fixture and synthetic periodic-boundary tests that distinguish short minimum-image contact from the old `-nopbc`/fitted path. Add multi-ligand and P450/HEME surface membership and occlusion tests, invalid-surface/subset tests, role/argv/provenance tests and comparison/cache tests. Preserve V8 regressions. Probe real GROMACS 2020.3 and a modern build; run real RMSD, PBC, contact, SASA, H-bond, PCA and energy matrices only where executables and fixtures exist. `SCIENTIFIC_RUNTIME_VALIDATION_GATE` is `NOT RUN` when they do not.

After source regression, compile, version and archive checks pass, synchronize 0.6.20 and build verified Source ZIP/Linux TAR.GZ with SHA-256 sidecars. Keep `SOURCE_REGRESSION_GATE` separate from the real-tool gate. Shared PCA basis, H-bond distribution comparison and clustering cutoff sensitivity remain optional enhancements outside this release's correctness blockers.
