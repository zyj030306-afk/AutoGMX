# AutoGMX 0.5.97 modified-file manifest

## VMD visibility, autoplay and cache reuse

- `analysis/vmd_integration.py` — default-hidden or explicitly visible solvent/ion representations, guarded multi-frame autoplay, viewer metadata and version-independent processing signatures with strict legacy migration.
- `app/gui/main_window.py` — default-off solvent/ion visibility checkbox, worker propagation and launch/status reporting without changing memory planning.
- `tests/test_vmd_visibility_autoplay_v0597.py` — Tcl visibility/autoplay, session metadata, strict cache migration and entry-point regressions.
- `tests/test_vmd_visibility_gui_v0597.py` — Qt checkbox, worker and startup wiring regressions.
- `tests/test_vmd_memory_safety_v0596.py` — preserves automatic/manual stride behavior and real 0.5.95 legacy-manifest migration coverage.
- `tests/test_release_v0597.py` — current version and source-release contract.
- `tests/test_release_v0596.py` — retains historical 0.5.96 release-record checks.

## Design and plan

- `docs/superpowers/specs/2026-08-21-vmd-visibility-autoplay-v0597-design.md`
- `docs/superpowers/plans/2026-08-21-vmd-visibility-autoplay-v0597.md`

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
- `PYTHON_TEST_REPORT_V0597.md`

## Scientific and release invariants

- The checkbox changes initial VMD representation visibility only; solvent and ion atoms remain in every trajectory and remain available in the representation list.
- Autoplay starts only for multi-frame sessions after loading and view setup; users retain VMD pause and speed controls.
- The 0.5.96 automatic/manual memory-safe stride, PBC pipeline, GROMACS commands, MD, analyses, `.cpt`, checkpoints and numerical results remain unchanged.
- A 0.5.95/0.5.96 cache is reused only when processing fields match and every stored output fingerprint validates; display-only changes never rerun GROMACS.
- Official 64-bit VMD remains recommended for large trajectories.
- `dist/AutoGMX-Source-v0.5.96.zip` and its SHA256 record remain untouched; 0.5.97 is added as a separate source release.
