# AutoGMX 0.6.06 modified files

- `workflow/structure_repair.py`: conservative PDB atom-record repair and JSON/TXT audit reports.
- `workflow/pipeline.py`: repair before component/structure validation in preflight, preparation and standalone parameterization; checkpoint provenance; duplicate renderer cleanup.
- `app/gui/main_window.py`, `workflow/heme_runner.py`: one project output directory with parameterization under `parameterization/`.
- `version.py`, `app/__init__.py`, `workflow/__init__.py`, `pyproject.toml`, `packaging/installer.iss`, `packaging/installer.nsi`: synchronized 0.6.06 identity.
- `tests/test_structure_repair_v0606.py`, `tests/test_unified_project_output_v0606.py` and updated historical contracts: repair, provenance, unified-output and release regression coverage.
- `README.md`, `USER_GUIDE.md`, `MODIFICATION_NOTES.md`: user-facing behavior and safety boundary.

