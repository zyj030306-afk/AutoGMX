# AutoGMX 0.6.08 modified files

- `workflow/mdrun_recovery.py`: classify precise cuFFT execution failures and create immutable, checkpoint-backed fallback plans.
- `workflow/simulation.py`: retry only eligible failed production `mdrun` invocations, with bounded serial fallback attempts after parallel initial work settles.
- `workflow/diagnostics.py`: provide a dedicated user-facing diagnosis for the reported GPU PME cuFFT execution failure.
- `tests/test_mdrun_cufft_recovery_v0608.py`: cover classification, safe command planning, bounded recovery, inherited CUDA Graph settings, checkpoint requirements and output preservation.
- `tests/test_parallel_production_v0585.py`: verify that failed replicas recover serially while successful replicas are not rerun.
- `tests/test_diagnostics_and_discovery_v055.py`: cover the exact cuFFT diagnosis without broadening generic CUDA classification.
- `tests/test_release_v0608.py`: require synchronized 0.6.08 identity and package the recovery module, tests, approved specification, implementation plan and release evidence.
- `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, `packaging/installer.nsi`: synchronize the exact 0.6.08 release identity, including installer compile examples.
- `packaging/build_release_archives.py`: include both v0.6.08 release-evidence reports in reviewed source archives.
- `docs/superpowers/specs/2026-09-03-v0608-cufft-fallback-design.md`: approved design for bounded, checkpoint-safe cuFFT recovery.
- `docs/superpowers/plans/2026-09-04-v0608-cufft-fallback.md`: approved implementation plan, with its Task 1 interface aligned to the reviewed optional inherited-environment parameter and production `os.environ` caller.
- `PYTHON_TEST_REPORT_V0608.md`: pre-validation record that Task 5 must replace with measured release results.

No existing trajectory, energy, log, coordinate or checkpoint deletion policy is changed. Historical v0.6.07 release records remain unchanged.
