# AutoGMX 0.5.99 modified-file manifest

## Selected-residue topology, VMD, and dynamics implementation

- `analysis/residue_selection.py` — immutable topology-backed protein-residue catalog, chain-safe manual-expression parser, atom-index selections, and standard φ/ψ/χ1–χ4 definitions.
- `analysis/vmd_residue_focus.py` — validated plain-data focus state/acknowledgement protocol, atomic state updates, session tokens/revisions, stable VMD representation names, and 500 ms Tcl polling.
- `analysis/residue_dynamics.py` — every-stored-frame alignment and per-residue heavy-atom RMSD, COM displacement, RMSF, and raw/unwrapped dihedral calculations; reference resolution, cache validation, incremental reuse, cancellation, and atomic publication.
- `analysis/residue_dynamics_plotting.py` — publication-format nm, Å, linked dual-unit, RMSF, and angle figures plus circular summaries and the selected-residue report.
- `analysis/vmd_integration.py` — processed-session residue focus initialization, cache/session metadata, Tcl integration, and bounded Windows atomic-write retries.
- `app/gui/residue_focus.py` — residue table/search/manual union panel, two focus modes, three reference modes, immutable snapshots, validation, and busy/live status.
- `app/gui/main_window.py` — background catalog and dynamics workers; topology/session fingerprint guards; processed-only chain safety; live VMD acknowledgement; active-session overwrite protection; reference pre-scan; and independent-replica continuity refusal.

## Cross-cutting Windows stability

- `workflow/benchmark.py` — bounded retry for transient Windows locks while atomically replacing benchmark progress JSON.
- `workflow/state_machine/store.py` — bounded retry for transient Windows locks while publishing workflow definitions and runtime state.

## Automated tests

- `tests/test_residue_selection_v0599.py` — chain ambiguity, expression grammar/limits, topology fallbacks, atom indices, masses, and dihedral mapping.
- `tests/test_vmd_residue_focus_v0599.py` — wire-format validation, Python/Tcl parity, live focus behavior, stable representation identity, acknowledgements, and a reusable/retried Tcl simulator runtime.
- `tests/test_residue_dynamics_v0599.py` — reference selection, PBC/alignment, every-frame metrics, units, angles, incremental cache, cancellation, partial plots, atomic promotion, and Windows lock recovery.
- `tests/test_residue_focus_gui_v0599.py` — panel state, immutable requests, workers, thread lifecycle, current-VMD updates, stale-result guards, and failure paths.
- `tests/test_residue_focus_integration_v0599.py` — six-frame, two-chain duplicate-resid end-to-end simulator joining catalog, processed VMD cache/focus, live mode changes, numerical analysis, corruption, cancellation, and 0.5.98 compatibility.
- `tests/test_release_v0599.py` — synchronized version/docs/file contracts plus real source-archive name, manifest, SHA-256 sidecar, and verification checks.
- `tests/test_release_v0598.py` — preserves only the historical 0.5.98 release-record contract.
- `tests/test_vmd_integration_v0540.py` — JSON/text atomic-writer retry boundaries and old-target preservation.
- `tests/test_vmd_memory_safety_v0596.py` — focus compatibility with display frame-step and memory-safety behavior.
- `tests/test_vmd_visibility_autoplay_v0597.py` — focus/cache separation with visibility and autoplay behavior.
- `tests/test_vmd_visibility_gui_v0597.py` — GUI compatibility for visibility and focused controls.
- `tests/test_vmd_multimer_v0598.py` — multimer processing/cache migration and residue-focus compatibility.
- `tests/test_vmd_multimer_gui_v0598.py` — multimer/focus GUI integration and immutable worker inputs.
- `tests/test_vmd_progress_thread_safety_v0595.py` — focus controls and VMD progress thread-safety compatibility.
- `tests/test_gromacs_benchmark_v0523.py` — transient/persistent/non-permission benchmark progress replacement coverage.
- `tests/test_md_state_machine_v0541.py` — transient/persistent/non-permission workflow-state replacement coverage.
- `tests/test_installer.py` — bounded cleanup for externally held installation-report test files without suppressing persistent failures.

## Design and implementation records

- `docs/superpowers/specs/2026-08-24-selected-residue-vmd-analysis-design.md` — approved scientific, GUI, VMD, cache, unit, and acceptance specification.
- `docs/superpowers/plans/2026-08-24-selected-residue-vmd-analysis.md` — task-by-task implementation and measured checkpoint record.

## Documentation, version, and packaging

- `README.md` — 0.5.99 overview, chain-safe syntax, live focus modes, metrics, units, outputs, and interpretation limits.
- `USER_GUIDE.md` — detailed table/manual workflow, processed-only safety, references, analysis outputs, and current installation instructions.
- `INSTALLATION.md` — current 0.5.99 source-package, upgrade, rollback, and troubleshooting instructions.
- `version.py`, `app/__init__.py`, `workflow/__init__.py`, `pyproject.toml` — synchronized public and fallback version `0.5.99`.
- `packaging/installer.iss`, `packaging/installer.nsi` — synchronized installer default version `0.5.99`.
- `packaging/build_release_archives.py` — discovers the new implementation, tests, design/plan, and release records and verifies source archives.
- `PYTHON_TEST_REPORT_V0599.md` — measured automated and remote acceptance evidence.
- `MODIFIED_FILES_V0599.md` — this manifest.

## Preserved invariants

- Original TPR, trajectory, energy, checkpoint, input structure, and existing scientific outputs are not overwritten.
- Solvent and ions stay in the processed trajectory; they do not define the multimer aggregation group and can be shown independently.
- VMD display frame step is display-only; selected-residue numerical analysis consumes every stored frame.
- The extracted source has no `.git`; no repository metadata or synthetic commit was created.
