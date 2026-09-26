# AutoGMX 0.5.91 modified-file manifest

## New route implementation

- `workflow/heme_plan.py` — immutable three-route metadata, capability status and recommendation.
- `workflow/heme_runner.py` — isolated per-center workspaces, resumable route dispatch and evidence paths.
- `workflow/heme_mcpb.py` — MCPB.py stages, manual/licensed-Gaussian handoff, Hessian and charge checks, ParmEd conversion and complete-system `grompp`.
- `workflow/heme_qmmm.py` — verified base topology, QM index, CP2K single-point/smoke gates, independent production TPR and checkpoint continuation.
- `workflow/heme_validation.py` — common machine-readable scientific checks.

## Modified runtime and GUI

- `workflow/state_machine/engine.py`, `workflow/state_machine/__init__.py` — recoverable `WorkflowBlocked` state.
- `workflow/state_machine/capabilities.py` — tri-state CP2K capability.
- `workflow/environment.py`, `workflow/wsl_backend.py`, `installer/wsl_ligand_installer.py`, `workflow/project_requirements.py` — MCPB.py/ParmEd/CP2K requirements and probes.
- `workflow/config.py`, `workflow/heme.py`, `workflow/pipeline.py`, `workflow/progress.py`, `workflow/diagnostics.py` — configuration, topology adoption, safety gates, progress/ETA and actionable reports.
- `app/gui/heme_panel.py`, `app/gui/main_window.py` — three route cards, route-specific fields, environment status and visible progress.
- `md_workflow.py` — `heme --phase preflight|post-system`, dispatch and blocked-route remediation.

## Tests

- `tests/test_heme_route_plan_v0591.py`
- `tests/test_heme_route_gui_v0591.py`
- `tests/test_heme_route_runner_v0591.py`
- `tests/test_heme_qmmm_v0591.py`
- `tests/test_heme_route_integration_v0591.py`
- Updated compatibility coverage in `tests/test_diagnostics_and_discovery_v055.py` and existing environment/state-machine suites.

## Release metadata and documentation

- `version.py`, `app/__init__.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/installer.nsi`, `packaging/build_release_archives.py`
- `README.md`, `USER_GUIDE.md`, `MD_WORKFLOW_GUIDE.md`, `INSTALLATION.md`, `MODIFICATION_NOTES.md`
- `docs/superpowers/specs/2026-07-31-heme-parameterization-routes-design.md`
- `docs/superpowers/plans/2026-07-31-heme-parameterization-routes.md`
- `docs/superpowers/plans/2026-07-31-heme-parameterization-routes.execution.log`

## Verification commands

```powershell
$env:QT_QPA_PLATFORM='offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_heme_route_plan_v0591.py tests\test_heme_route_gui_v0591.py tests\test_heme_route_runner_v0591.py tests\test_heme_qmmm_v0591.py tests\test_heme_route_integration_v0591.py -q
& '.\.test-venv\Scripts\python.exe' -m pytest tests\test_heme_workflow_v0565.py tests\test_md_state_machine_v0541.py tests\test_project_environment_preflight_v0542.py tests\test_wsl_ligand_installer_v055.py tests\test_resume_recovery_v0571.py tests\test_resume_dashboard_v0575.py tests\test_diagnostics_and_discovery_v055.py -q
& '.\.test-venv\Scripts\python.exe' -c "from pathlib import Path; import py_compile; files=[p for p in Path('.').rglob('*.py') if not any(x in p.parts for x in ('.test-venv','.pytest_cache','__pycache__'))]; [py_compile.compile(str(p), doraise=True) for p in files]; print(f'compiled={len(files)}')"
& '.\.test-venv\Scripts\python.exe' -m pytest -q
& '.\.test-venv\Scripts\python.exe' packaging\build_release_archives.py --source-only
```

This release does not change the physical model or numerical results of ordinary classical MD. The new QM/MM route is explicit and uses its own verified production input.
