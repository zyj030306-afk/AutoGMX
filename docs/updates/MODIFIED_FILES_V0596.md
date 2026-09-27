# AutoGMX 0.5.96 modified-file manifest

## VMD memory-safe loading

- `analysis/vmd_integration.py` — deterministic automatic/manual viewer stride planning, Tcl stride validation, viewer-only manifest metadata, cached-script refresh and strict 0.5.95-to-0.5.96 cache migration.
- `app/gui/main_window.py` — automatic/recommended stride control, default-cancel high-risk confirmation, worker propagation and launch-status estimates.
- `tests/test_vmd_memory_safety_v0596.py` — planner, real user parameters, Tcl, same-version cache reuse, cross-version migration rejection and GUI wiring regressions.
- `tests/test_release_v0596.py` — current version and source-release contract.
- `tests/test_release_v0595.py` — retains historical 0.5.95 record checks while removing its obsolete former-current-version assertion.

## Design and plan

- `docs/superpowers/specs/2026-08-21-vmd-memory-safe-loading-v0596-design.md`
- `docs/superpowers/plans/2026-08-21-vmd-memory-safe-loading-v0596.md`

## Version, packaging and documentation

- `version.py`
- `pyproject.toml`
- `app/__init__.py`
- `workflow/__init__.py`
- `packaging/installer.iss`
- `packaging/installer.nsi`
- `packaging/build_release_archives.py`
- `README.md`
- `USER_GUIDE.md`
- `INSTALLATION.md`
- `MODIFICATION_NOTES.md`
- `PYTHON_TEST_REPORT_V0596.md`

## Scientific and release invariants

- VMD stride changes display only; full PBC trajectories, GROMACS commands, MD, analyses, `.cpt`, checkpoints and numerical results remain unchanged.
- No sampled XTC, dependency, VMD installer or architecture probe is added.
- `dist/AutoGMX-Source-v0.5.95.zip` and its SHA256 record remain untouched; 0.5.96 is added as a new source release.
