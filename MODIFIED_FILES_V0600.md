# AutoGMX 0.6.00 modified-file manifest

Date: 2026-08-26

## Selected-residue interaction implementation

- `analysis/residue_interactions.py` — exact selected-residue pair construction, mass/geometric centers, minimum-image COM and heavy-atom distances, contact state, explicit donor-hydrogen-acceptor analysis, summaries, validation, and cancellation.
- `analysis/residue_interaction_plotting.py` — pair CSV files, occupancy heatmaps, nm/Å/dual-unit plots, deterministic top-20 pair plots, nested report/manifest, fingerprints, cache validation, and short same-directory atomic temporary names that remain below the classic Windows path limit.
- `analysis/residue_dynamics.py` — immutable default-off request flag, separate per-residue and combined cache identities, optional staged pair calculation, nested output linking, warning/failure separation, atomic publication, and shortened staging/temporary names for long remote project paths.
- `analysis/__init__.py` — exports for the new numerical layer.

## GUI and background worker

- `app/gui/residue_focus.py` — default-off “分析所选氨基酸之间的距离、接触和氢键” checkbox, two-selection enable/clear behavior, and immutable selection snapshot.
- `app/gui/main_window.py` — freezes and transfers the option to the background worker and reports interaction progress, outputs, warnings, and cache reuse without worker access to widgets.

## Automated tests

- `tests/test_residue_interactions_v0600.py` — selected-only pairing, geometry and thresholds, PBC, missing-hydrogen unavailable semantics, units, outputs, top-20 ranking, cache, corruption, cancellation, partial plotting, and a regression proving atomic files use short same-directory temporary names.
- `tests/test_residue_interactions_gui_v0600.py` — default state, selection count, immutable GUI-to-worker transfer, progress, and completion behavior.
- `tests/test_residue_interactions_integration_v0600.py` — six-frame two-chain simulator with duplicate residue numbers, an unselected residue, a box crossing, explicit hydrogen, real CSV/image/cache validation, and interactions off/on behavior.
- `tests/test_residue_dynamics_v0599.py` — combined orchestration/cache transition regressions.
- `tests/test_residue_focus_gui_v0599.py` — legacy worker and selected-residue GUI compatibility.
- `tests/test_residue_focus_integration_v0599.py` — display-step and revision-2 cache compatibility probes.
- `tests/test_release_v0600.py` — synchronized version, documentation, required-file, source archive, checksum, and source-hygiene contracts.
- `tests/test_release_v0599.py` — retains 0.5.99 release-record, source-discovery, and archive verification as a historical contract without incorrectly asserting that 0.5.99 remains the current version.

## Design, documentation, version, and packaging

- `docs/superpowers/specs/2026-08-25-selected-residue-interaction-analysis-design.md` — approved scientific and user-visible contract.
- `docs/superpowers/plans/2026-08-25-selected-residue-interaction-analysis.md` — task-by-task implementation and measured checkpoints.
- `README.md` — 0.6.00 behavior, exact selected-only boundary, scientific definitions, output tree, units, and interpretation limits.
- `USER_GUIDE.md` — complete checkbox-off/on workflow, definitions, all-frame/PBC behavior, unavailable hydrogen semantics, and result locations.
- `INSTALLATION.md` — 0.6.00 source-only installation, upgrade, rollback, and preservation instructions.
- `version.py`, `pyproject.toml`, `app/__init__.py`, `workflow/__init__.py` — synchronized public and fallback version `0.6.00`.
- `packaging/installer.iss`, `packaging/installer.nsi` — synchronized installer default version `0.6.00`; no installer executable was built.
- `packaging/build_release_archives.py` — discovers all 0.6.00 implementation/evidence files and excludes caches, temporary trees, test environments, bytecode, and executables from source archives.
- `PYTHON_TEST_REPORT_V0600.md` — measured automated evidence, the real 10,001-frame two-chain acceptance, and the Windows long-path regression/deployment result.
- `MODIFIED_FILES_V0600.md` — this manifest.

## Preserved scope and data

- Existing selected-residue heavy-atom RMSD, RMSF, center-of-mass displacement, and φ/ψ/χ1–χ4 analysis remains available and is still selected-only.
- Interaction analysis is opt-in, needs at least two selected protein residues, and never adds unselected residues, ligands, water, or ions.
- VMD display settings do not enter the scientific interaction cache identity, and VMD is not required for calculation.
- Existing original simulation inputs, results, historical release evidence, and old versions are not overwritten.
- This extracted tree has no `.git` metadata; no repository was initialized and no synthetic commit was created.
