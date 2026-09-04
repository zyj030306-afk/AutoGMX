# AutoGMX 0.5.93 modified-file manifest

## New files

- `analysis/ensemble.py` — equal-frame planning, identity/time validation, raw RMSD/RMSF overlays, replica-level statistics, combined trajectory and mapping, unified PCA/cluster/FEL, replica-first matrix aggregation, checkpoints, progress/ETA and reports.
- `tests/test_ensemble_analysis_v0593.py` — equal weighting, atom ordering, raw curves, RMSF mean/SD separation, Kabsch alignment, common PCA/clustering, Fisher-z DCCM, endpoint aggregation and pipeline-order tests.
- `docs/superpowers/specs/2026-08-04-multi-replica-ensemble-analysis-design.md` — approved scientific design.
- `docs/superpowers/plans/2026-08-04-multi-replica-ensemble-analysis.md` — implementation and verification plan.

## Modified runtime files

- `analysis/pipeline.py`
- `analysis/matrices.py`
- `analysis/vmd_integration.py`
- `app/gui/main_window.py`
- `workflow/config.py`
- `workflow/reporting.py`
- `configs/default.yaml`
- `config/workflow_template_standard.yaml`

## Modified tests

- `tests/test_config_mdp.py`
- `tests/test_md_state_machine_v0541.py`
- `tests/test_qt_md_controls_v0537.py`
- `tests/test_vmd_integration_v0540.py`

## Version, packaging and documentation

- `version.py`
- `app/__init__.py`
- `workflow/__init__.py`
- `pyproject.toml`
- `packaging/installer.iss`
- `packaging/installer.nsi`
- `packaging/build_release_archives.py`
- `README.md`
- `USER_GUIDE.md`
- `INSTALLATION.md`
- `MODIFICATION_NOTES.md`

## Scientific invariants

- Production TPR/MDP, force fields, integrator, original trajectories and `.cpt` files are unchanged.
- Every replica is analyzed independently before any cross-replica statistic.
- Equal-frame combined XTC boundaries are viewer boundaries, not physical time continuity.
- DCCM covariance never crosses a replica boundary.
- RMSD and RMSF raw replica curves remain available even when separate replica-level mean/SD outputs are generated.
