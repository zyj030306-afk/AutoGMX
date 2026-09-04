# AutoGMX 0.5.98 modified-file manifest

## Multimer-aware VMD processing

- `analysis/vmd_integration.py` — topology-only protein-chain detection, mode-aware session signatures and cache migration, multimer metadata, and VMD status output.
- `analysis/trajectory.py` — optional full-frame `whole → cluster(Complex) → mol-center → rot+trans fit` display pipeline that writes `System` at every step.
- `app/gui/main_window.py` — automatically selected but user-overridable multimer checkbox, detection status, immutable worker inputs, and an explicit raw-mode warning.

## Tests

- `tests/test_vmd_multimer_v0598.py` — chain detection, GROMACS command sequence, retained-system selections, signatures, manifests, cache migration, and raw-mode backend coverage.
- `tests/test_vmd_multimer_gui_v0598.py` — GUI defaults, manual override, worker wiring, busy-state, and raw-mode warning coverage.
- `tests/test_vmd_visibility_autoplay_v0597.py` — processing-revision and display-only cache regressions updated for the 0.5.98 signature.
- `tests/test_release_v0598.py` — synchronized version and source-release record contract.
- `tests/test_release_v0597.py` — retained as the historical 0.5.97 release-record contract.

## Design and implementation records

- `docs/superpowers/specs/2026-08-24-multimer-vmd-display-design.md`
- `docs/superpowers/plans/2026-08-24-multimer-vmd-display-plan.md`

## Version, packaging, and documentation

- `version.py`
- `pyproject.toml`
- `packaging/installer.iss`
- `packaging/installer.nsi`
- `packaging/build_release_archives.py`
- `README.md`
- `USER_GUIDE.md`
- `PYTHON_TEST_REPORT_V0598.md`

## Scientific and release invariants

- Two or more detected protein chains enable multimer display by default; the user can turn it off before launch.
- Multimer clustering uses `Complex`, containing all protein chains and recognized ligands. Solvent and ions remain in the full `System` trajectory but do not define the aggregate.
- The multimer branch preserves every trajectory frame and does not use `-skip`, `-dt`, or `nojump`.
- Raw VMD mode performs no PBC repair and warns when multimer display was selected.
- The feature changes generated visualization artifacts only. Original trajectories, MD outputs, checkpoints, and scientific analyses are not modified.
- Processing revision 1 can migrate only to a compatible monomer session with valid output fingerprints; multimer sessions rebuild under revision 2.

