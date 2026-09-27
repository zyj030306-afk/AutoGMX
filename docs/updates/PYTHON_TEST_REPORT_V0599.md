# AutoGMX 0.5.99 Python and acceptance test report

Date: 2026-08-24

## Environment

- Python 3.12.13
- pytest 9.1.1
- PySide6 6.11.1
- NumPy 2.3.5
- Matplotlib 3.11.1
- Platform: Windows (`win32`)
- The isolated developer test environment does not install MDAnalysis; topology/trajectory tests inject deterministic fake MDAnalysis universes. Real MDAnalysis/GROMACS/VMD behavior is covered separately by the remote-data acceptance section after it runs.

All final local pytest commands use a unique workspace-local `--basetemp`, disable pytest's cache provider, and set `QT_QPA_PLATFORM=offscreen` for GUI coverage. This avoids the host's pre-existing protected `.pytest_cache` while leaving product behavior unchanged.

## Implemented behavior under test

- The TPR-backed residue catalog uses stable residue and atom indices, rejects chain-free duplicate identifiers, accepts qualified unions/ranges, and limits execution to 50 residues.
- Processed VMD sessions can start in context or selected-only focus mode and accept validated live state revisions without reloading coordinates, resetting frame/view/playback, deleting user representations, or removing ligand/solvent/ion atoms.
- Numerical analysis aligns and evaluates every stored frame, independent of the VMD display step, and produces heavy-atom RMSD, COM displacement, RMSF, φ/ψ/χ1–χ4 raw/unwrapped series, nm output, exact Å = nm × 10 output, and linked dual-unit figures.
- Cache signatures include scientific inputs, selection, reference, fit group, and analysis revision while excluding display-only colors/mode. Corruption, cancellation, partial plotting, active-session overwrite protection, and non-continuous replica boundaries have explicit failure behavior.

## Focused verification

- Topology catalog/parser checkpoint: `69 passed`.
- VMD focus/legacy regression checkpoint: `118 passed`; the broader VMD protocol checkpoint previously completed with `123 passed`.
- Catalog and numerical layer checkpoint: `111 passed`.
- Plot/cache checkpoint: `42 passed`; after Windows atomic-promotion coverage was added, the complete dynamics module completed with `44 passed in 62.74s`.
- GUI layout/startup/worker lifecycle checkpoint: `15 passed`.
- Task 6 cross-feature simulator set: `214 passed in 90.33s`; independent end-to-end file: `8 passed in 22.05s`.
- GROMACS benchmark progress stability: `19 passed in 1.68s`.
- Workflow state-store stability: `25 passed`, with the previously failing QMMM case also passing.
- VMD atomic writer and multimer compatibility set: `38 passed`.
- Tcl simulator stress: 20 isolated target runs (`80/80 passed`) and five complete-module runs (`190/190 passed`), with no skipped protocol assertion.
- Installer report cleanup: complete module `26 passed`, followed by 10 isolated target runs (`10/10 passed`).
- `python -m compileall -q analysis app tests`: exit code 0.

## Complete pre-report verification

Command:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest -q --basetemp .tmp-full-v0599-pre-report-20260824d -p no:cacheprovider
```

Measured result:

- 1241 passed
- 12 passed subtests
- 1 expected release-record failure
- 262.54 seconds (4 minutes 22 seconds)

The sole failure was `test_v0599_release_records_exist_and_are_discoverable`, because this report and `MODIFIED_FILES_V0599.md` intentionally did not exist until measured pre-report evidence was available. Earlier complete runs exposed transient Windows file locks in four atomic publication paths and repeated Tcl runtime initialization; each was investigated, bounded narrowly, and covered by focused regressions before this measured pre-report run.

## Final report-present verification

Initial report-present release contract:

- `tests/test_release_v0599.py`: 5 passed in 1.02 seconds.

Final complete command:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest -q --basetemp .tmp-full-v0599-report-present-20260824a -p no:cacheprovider
```

Measured final result:

- 1242 passed
- 12 passed subtests
- 0 failures
- 258.56 seconds (4 minutes 18 seconds)

Final release-contract checks after inserting the complete-suite values: 5 passed in 0.94 seconds, followed by a post-record confirmation of 5 passed in 1.07 seconds.

## Remote real-data acceptance

### Confirmed topology, selection, and live-VMD evidence

- Application/version: AutoGMX 0.5.99 with VMD 1.9.3.
- Remote project: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md`, using the existing `md.tpr`, `md.xtc`, `md.gro`, and `md.edr` inputs without replacing them.
- The TPR catalog detected two protein chains and AutoGMX enabled multimer display by default.
- The table selection was `seg_0_Protein_chain_C / MET / resid 1 / internal 0`.
- The manual selection was `seg_1_Protein_chain_D:290`, resolving the first MET of the second protein chain. This TPR uses continuous residue numbering, and the catalog chain key is the full segid; the shorthand `D:290` was correctly rejected rather than being silently resolved to the wrong chain.
- The processed VMD session loaded 197 display frames with `viewer_frame_step = 16` and autoplay enabled. This is display downsampling only; all three numerical runs independently consumed all 10001 stored trajectory frames.
- Three live focus updates were acknowledged in the same running VMD session: revision 2 reported two AutoGMX focus representations at frame 4; revision 3 reported one representation at frame 150; revision 4 reported two representations at frame 61. The nonzero, advancing/wrapping frame values and continued autoplay confirm that the live selection/mode updates did not reload the trajectory or reset playback to frame 0.
- Both focus display treatments were exercised: the context treatment retained a transparent protein background, while selected-only hid that background and retained the selected-residue representations. The running view remained usable while the focus state was changed.
- Ligands `L01` and `L02` remained visible throughout the focus changes. Water and ion atoms remained in the `System` trajectory and their representations remained independently switchable; they were not included in the multimer aggregation group.
- The multimer treatment used all protein chains plus ligands as the aggregation/centering complex. The two-chain complex remained displayed as one assembled multimer under the processed-PBC view.

### Selected-residue numerical analysis

| Reference request | Resolved reference | Mapping error | Stored frames analyzed | Manifest status | Declared outputs | Warnings | Failures |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: |
| First frame | frame 1 (zero-based index 0), 0 ps / 0 ns | 0 ps | 10001 | `complete` | 207 | 2 | 0 |
| Explicit frame 2 | frame 2 (zero-based index 1), 10 ps / 0.01 ns | 0 ps | 10001 | `complete` | 207 | 2 | 0 |
| Time 50 ns | frame 5001 (zero-based index 5000), 50000 ps / 50 ns | 0 ps | 10001 | `complete` | 207 | 2 | 0 |

Each manifest selected exactly `residue:0` and `residue:289`, corresponding to `seg_0_Protein_chain_C MET1` and `seg_1_Protein_chain_D MET290`. Each output declaration includes `SELECTED_RESIDUE_REPORT.md`, `selection_manifest.json`, the time-series CSV, the RMSF CSV, nm figures, Å figures, linked dual-unit figures, and raw/unwrapped plots for every defined dihedral.

The first-reference time-series CSV contained 20002 rows (two residues × 10001 stored frames) and the RMSF CSV contained 18 rows. A full finite-row conversion scan gave maximum absolute error 0 for all 20002 RMSD pairs, all 20002 COM-displacement pairs, and all 18 RMSF pairs under `angstrom = nm × 10`. The representative combined `com_displacement_nm.png`, `com_displacement_angstrom.png`, `com_displacement_dual_unit.png`, `chi1_raw.png`, and `chi1_unwrapped.png` files were opened and visually checked; titles, axes, units, residue legends, and plotted data were present.

All six numerical warnings were the same expected scientific limitation: `phi` is undefined for both selected terminal/break-adjacent MET residues, so those columns remain `NaN`. No analysis manifest contains a `failures` field, and no numerical run reported a crash, out-of-range reference, or memory error.

The current `viewer_session.json` reports `PASS`, AutoGMX 0.5.99, VMD 1.9.3, processed mode, processing revision 2, 183703 atoms, two detected protein chains, multimer group `Complex`, PBC pipeline `whole -> cluster(Complex) -> mol-center -> rot+trans fit`, ligand resnames `L01`/`L02`, display step 16, solvent/ion initial visibility off, and autoplay on. The live `selected_residues.ack` reports revision 4, frame 61, and two representations, matching the final UI observation.

The cumulative VMD log contains historical errors from superseded earlier attempts (`out of memory` and truncated/format reads) and one unrelated post-load drag-and-drop rejection of a desktop shortcut. The current 2026-08-25 02:19 launch block itself loaded 197 frames and then reported frame step 16, solvent/ion visibility off, multimer display on, residue focus on, and autoplay on. These retained historical/post-load messages are not analysis failures and did not interrupt the controlled session.

Accordingly, the topology-backed chain-safe selection, processed multimer VMD, live focus acknowledgement, playback preservation, ligand visibility, solvent/ion preservation, three reference modes, quantitative outputs, exact unit conversion, and raw/unwrapped angle plotting all pass remote real-data acceptance.

## Archive

The final source-only archive is rebuilt after this report update and independently checked against its SHA-256 sidecar. No Windows EXE is requested or built. The final absolute path, byte size, and verified digest are reported after that post-report build so the archive does not attempt to contain a self-referential digest of itself.

## Scope and interpretation

RMSD, displacement, RMSF, and dihedral traces describe geometric behavior under the selected reference/alignment choices. They do not by themselves prove biological function, binding stability, convergence, or statistical significance. Missing terminal/side-chain atoms yield explicit local angle warnings rather than fabricated values.

The extracted source directory contains no `.git`; tests and file records are used as the implementation audit trail, and no synthetic commit was created.
