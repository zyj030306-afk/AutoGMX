# AutoGMX 0.5.92 modified-file manifest

## Runtime changes

- `workflow/config.py` — strict shared `checkpoint_interval_minutes(config) -> int`, default 5 and legal range 1–60 integral minutes.
- `workflow/simulation.py` — all ordinary EM/heating/NVT/NPT/MD commands consume the shared interval and log the target `.cpt`.
- `workflow/heme_qmmm.py` — fresh and resumed QM/MM production add the same `-cpt` value and report it in results/logs.
- `workflow/pipeline.py` — passes the persisted project configuration into the QM/MM production runner.
- `configs/default.yaml` — existing authoritative default remains `checkpoint_interval_minutes: 5`.

## Tests

- `tests/test_checkpoint_interval_v0592.py` — default, all ordinary stages, logging and invalid value coverage.
- `tests/test_heme_qmmm_v0591.py` — fresh/resumed QM/MM and explicit non-default shared interval coverage.

## Release and documentation

- `version.py`, `app/__init__.py`, `pyproject.toml`
- `packaging/installer.iss`, `packaging/installer.nsi`, `packaging/build_release_archives.py`
- `MODIFICATION_NOTES.md`, `README.md`, `USER_GUIDE.md`, `INSTALLATION.md`
- `docs/superpowers/specs/2026-08-01-five-minute-gromacs-checkpoints-design.md`
- `docs/superpowers/plans/2026-08-01-five-minute-gromacs-checkpoints.md`
- `docs/superpowers/plans/2026-08-01-five-minute-gromacs-checkpoints.execution.log`

## Verification

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_checkpoint_interval_v0592.py tests\test_config_mdp.py tests\test_md_state_machine_v0541.py -q
# 39 passed

$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_heme_qmmm_v0591.py tests\test_heme_route_integration_v0591.py tests\test_checkpoint_interval_v0592.py -q
# 25 passed

& '.\.test-venv\Scripts\python.exe' -c "from pathlib import Path; import py_compile; files=[p for p in Path('.').rglob('*.py') if not any(x in p.parts for x in ('.test-venv','.pytest_cache','__pycache__','.autogmx_preview_sessions','md_project','runtime'))]; [py_compile.compile(str(p), doraise=True) for p in files]; print(f'compiled={len(files)}')"
# compiled=292

& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_checkpoint_interval_v0592.py tests\test_heme_qmmm_v0591.py tests\test_heme_route_integration_v0591.py tests\test_config_mdp.py tests\test_md_state_machine_v0541.py tests\test_resume_recovery_v0571.py tests\test_installer_layer_v055.py -q
# 83 passed

& '.\.test-venv\Scripts\python.exe' -m pytest -q
# 952 passed, 12 subtests passed
```

This change only controls GROMACS native checkpoint scheduling. It does not change MDP, TPR, force fields, integration, trajectories or numerical results.
