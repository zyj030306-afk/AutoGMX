# AutoGMX 0.6.02 Modified Files

## Unified multimer contract and topology

- `analysis/multimer.py` — immutable TPR-derived protein-chain, backbone, ligand-component, aggregate-membership, and SHA256 identity contract.
- `workflow/config.py`, `workflow/system_builder.py`, and `workflow/engine.py` — persisted configuration migration, run-owned augmented index construction, production-TPR multimer validation, and explicit receptor-plus-primary-ligand `Complex` construction.
- `analysis/trajectory.py` — shared strict `whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit` preprocessing.

## Analysis and visualization

- `analysis/pipeline.py`, `analysis/standalone.py`, `analysis/input_datasets.py`, and `analysis/residue_workflow.py` — strict mode propagation, cache isolation, aggregate identity, deterministic per-dataset primary-ligand selection, CLI propagation, and selected-residue reuse checks.
- `analysis/standard.py` — whole-multimer, per-chain, and per-ligand RMSD/RMSF outputs, with legacy residue-name ligand groups separated from component groups to prevent duplicate scheduling.
- `analysis/plotting.py` and `analysis/big_thesis_plotting.py` — non-monotonic component-boundary segmentation without sorting, interpolation, smoothing, or invented points.
- `analysis/scientific_report.py` — interpretation boundary between whole-multimer and per-chain self-fit RMSD.
- `analysis/vmd_integration.py` — processed-session aggregate fingerprint, strict cache/index validation, complete manifest provenance, and no monomer fallback.
- `analysis/batch_analysis.py` — frozen multimer provenance in batch JSON and HTML.
- `analysis/residue_interaction_plotting.py` — bounded retry for transient Windows directory-promotion locks discovered by the complete pressure run.
- `environment/persistence.py` — bounded retry for transient Windows environment-registry atomic-replace locks.

## GUI and documentation

- `app/gui/main_window.py` — shared MD/analysis/VMD controls, automatic chain detection, per-dataset frozen multimer and primary-ligand state, summary invalidation, command estimates, and batch propagation.
- `app/gui/main_window.py` — input-first analysis workflow and precise catalog-state guidance: users add files and select a complete combination before the independent amino-acid controls become editable.
- `USER_GUIDE.md` and `MODIFICATION_NOTES.md` — group semantics, four-step flow, solvent/ion retention, no-restraint boundary, and scientific interpretation limits.
- `docs/superpowers/specs/2026-08-30-multimer-md-analysis-design.md`, `docs/superpowers/plans/2026-08-30-multimer-md-analysis.md`, `docs/superpowers/specs/2026-08-31-v0602-review-fixes-design.md`, and `docs/superpowers/plans/2026-08-31-v0602-review-fixes.md` — approved designs and implementation plans.
- `docs/superpowers/specs/2026-08-31-analysis-input-before-residue-selection-design.md` and `docs/superpowers/plans/2026-08-31-analysis-input-before-residue-selection.md` — approved input-before-residue interaction design and implementation/acceptance plan.

## Release and tests

- `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, `packaging/installer.nsi`, and `packaging/build_release_archives.py` — synchronized 0.6.02 release identity and archive evidence.
- `tests/test_multimer_contract_v0602.py`, `tests/test_multimer_analysis_v0602.py`, `tests/test_multimer_gui_v0602.py`, and `tests/test_release_v0602.py` — topology, analysis, GUI, failure, cache, and release contracts.
- Existing VMD, batch, selected-residue, big-thesis, configuration, and release tests were extended where their public contracts changed.
- `tests/test_selected_residue_analysis_gui_v0601.py` — per-dataset primary-ligand persistence, disabled no-ligand state, frozen worker inputs, multimer operation-plan accounting, section order, and catalog-driven residue-control readiness.
- `tests/test_environment_registry_v055.py`, `tests/test_residue_interactions_integration_v0600.py`, `tests/test_vmd_residue_focus_v0599.py`, and `tests/test_residue_focus_integration_v0599.py` — Windows atomic-publication stability and revision-current cache regressions.
