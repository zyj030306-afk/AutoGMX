# AutoGMX 0.6.07 modified files

- `workflow/pipeline.py`: replace two undefined `_runner` references with the `runner` returned by `create_runtime()` in exact box preflight measurement.
- `analysis/standalone.py`: import `typing.Mapping` so cache annotations resolve at runtime and pass static analysis.
- `tests/test_undefined_name_regressions_v0607.py`: cover the real-GROMACS, non-dry-run PDB branch and runtime annotation resolution.
- `tests/test_release_v0607.py`: require exact synchronized 0.6.07 identity and packaged release evidence.
- `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py`, `packaging/installer.iss`, `packaging/installer.nsi`: synchronize the 0.6.07 release identity.
- `packaging/build_release_archives.py`: include the v0.6.07 release records in the reviewed source archive.
- `.gitignore`: exclude generated caches, previews, test environments, build products, logs and manifests from the new repository.
- `docs/superpowers/specs/2026-09-03-v0607-undefined-name-hotfix-design.md`, `docs/superpowers/plans/2026-09-03-v0607-undefined-name-hotfix.md`: approved design and implementation plan.
- `PYTHON_TEST_REPORT_V0607.md`: local static-analysis, regression and full-suite evidence.

No atom-repair policy, box-selection algorithm, force field, water model or MD parameter was changed.
