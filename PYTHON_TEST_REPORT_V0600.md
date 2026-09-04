# AutoGMX 0.6.00 Python and acceptance test report

Date: 2026-08-26

## Environment

- Python 3.12.13
- pytest 9.1.1
- PySide6 6.11.1
- NumPy 2.3.5
- Matplotlib 3.11.1
- Platform: Windows 11 (`Windows-11-10.0.26200-SP0`)
- MDAnalysis is not installed in the isolated developer test environment. Numerical topology/trajectory tests use deterministic fake universes; the established real GROMACS project is reserved for the separate graphical remote acceptance.

All complete pytest commands set `QT_QPA_PLATFORM=offscreen`, use a unique directory under the user-local temporary directory as `--basetemp`, and disable pytest's cache provider. This avoids the protected historical workspace cache and prevents test output from entering the source archive.

## Implemented behavior under test

- The option “分析所选氨基酸之间的距离、接触和氢键” is unchecked by default, requires at least two selected residues, and is copied as a plain immutable boolean before background execution.
- The exact deduplicated table/manual selection defines every unordered pair. Duplicate residue numbers on different chains remain distinct, while unselected protein residues, ligands, water, and ions are excluded.
- Every stored frame of the validated PBC-corrected trajectory is analyzed. VMD frame step, representation, visibility, current frame, and playback state are excluded from numerical cache identity.
- Each pair receives center distance, minimum heavy-atom distance, contact at `<= 0.45 nm`, and explicit hydrogen bonds at donor-acceptor `<= 0.35 nm` and donor-hydrogen-acceptor angle `>= 150 degrees`.
- Missing explicit bonded hydrogens produces an `unavailable` hydrogen-bond state and a scoped warning; it is never serialized as false zero occupancy.
- Pair CSV values enforce angstrom = nm times 10. Output includes contact/hydrogen-bond heatmaps, mean distance in nm/angstrom/dual units, and deterministic individual plots for at most the 20 most variable pairs.
- The existing selected-residue heavy-atom RMSD, RMSF, center-of-mass displacement, and available phi/psi/chi1-chi4 time series remain unchanged and run whether or not interactions are requested.

## Focused measured checkpoints

- Checkbox/GUI foundation: `21 passed in 1.63s`.
- Numerical core and selected-only/PBC review: `72 passed in 48.46s`.
- Output, plots, unit validation, and cache review: `33 passed in 8.87s`.
- Residue-dynamics orchestration/cache transitions: `86 passed in 57.64s`.
- GUI worker/thread/VMD compatibility: `37 passed in 2.30s`.
- Integrated selected-residue scientific regression: `193 passed in 117.49s`.
- `.test-venv\Scripts\python.exe -m compileall -q analysis app tests`: exit code 0.

## Release-contract red and intermediate runs

The first `tests/test_release_v0600.py` run deliberately preceded implementation of release metadata and records. Measured result: `4 failed, 1 passed in 0.84s`; failures were the expected 0.5.99 identifiers, absent 0.6.00 source discovery entries/reports, and missing documentation.

After version, packaging, and documentation updates, the combined 0.6.00/0.5.99 release-contract run measured `1 failed, 7 passed in 2.14s`. The sole failure was the deliberate absence of `MODIFIED_FILES_V0600.md` and this report before measured complete-suite evidence existed.

## Complete pre-report verification

Command:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest -q --basetemp "$env:LOCALAPPDATA\Temp\autogmx_v0600_full_pre_report" -p no:cacheprovider
```

Measured result:

- 1300 passed
- 12 passed subtests
- 1 expected release-record failure
- 265.23 seconds (4 minutes 25 seconds)

The only failure was `test_v0600_release_records_exist_and_are_discoverable`, because the two measured release records intentionally did not exist until this run completed. No scientific, GUI, worker, legacy VMD, installer, or packaging behavior failed.

## Report-present verification

Initial report-present release contract:

- `tests/test_release_v0600.py`: 5 passed in 1.08 seconds.

Complete command:

```powershell
$env:QT_QPA_PLATFORM='offscreen'
.test-venv\Scripts\python.exe -m pytest -q --basetemp "$env:LOCALAPPDATA\Temp\autogmx_v0600_full_report_present" -p no:cacheprovider
```

Measured result:

- 1301 passed
- 12 passed subtests
- 0 failures
- 245.28 seconds (4 minutes 5 seconds)

The release contract is rerun after inserting these complete-suite values. Its exact confirmation is reported with the local source archive handoff because embedding that later result here would itself change an archived input.

## Post-deployment Windows long-path regression

The first real ON run exposed a classic Windows path-length failure while atomically writing `selected_pair_hydrogen_bonds.csv`: the nested staging plus temporary filename exceeded 260 characters. The numerical calculation itself had completed, but the staged result was correctly not promoted.

The deployed correction keeps atomic files in the same destination directory while using an OS-created `.tmp-` name and shortens the two staging prefixes to `.sr-` and `.si-`. Measured verification after the correction:

- targeted selected-residue/interaction suite: `109 passed in 147.01 seconds`;
- complete suite: `1302 passed`, `12 passed subtests`, `0 failures` in `290.16 seconds`;
- `tests/test_release_v0600.py`: `5 passed in 0.94 seconds`;
- `python -m compileall -q analysis app tests`: exit code 0.

The corrected source archive was transferred through the graphical UU file-transfer workflow, extracted beside the existing installation, and the same ON request completed without the earlier path error.

## Real two-chain acceptance

Acceptance used the established project `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md`, containing 578 protein residues, 183,703 atoms, two protein chains identified from `segid`, and 10,001 stored frames. Existing source inputs and VMD were preserved.

The GUI automatically enabled multimer handling for the two detected chains. The residue-selection table/manual union contained exactly:

- `residue:0` — `seg_0_Protein_chain_C:MET1`;
- `residue:289` — `seg_1_Protein_chain_D:MET290`.

The checkbox-off round completed the existing per-residue analysis without producing a current-run `interactions/` result. The checkbox-on round completed under the module's canonical output root `analysis_standalone/selected_residues/` and atomically added `interactions/`.

Measured ON evidence downloaded through the graphical file-transfer workflow:

- `selected_pair_timeseries.csv`: 10,001 rows, frame numbers 1-10,001, time 0-100 ns, and one unique pair only: `residue:0__residue:289`;
- both pair labels are exactly `seg_0_Protein_chain_C:MET1` and `seg_1_Protein_chain_D:MET290`; searches found zero ligand (`L01`/`L02`), water, ion, or unselected-residue names;
- COM and minimum-distance Å columns equal their nm columns times 10 with measured maximum absolute error `0`;
- maximum consecutive COM-distance change was `0.633829010015729 nm`, and maximum consecutive minimum-distance change was `0.724808694823191 nm`; neither shows a box-length discontinuity;
- one-pair summary: 10,001 finite frames, mean minimum distance `5.186738378188746 nm`, contact occupancy `0`, hydrogen-bond status `available`, hydrogen-bond occupancy `0`, and no warnings;
- the empty hydrogen-bond detail CSV contains its complete schema header, while the summary/report explicitly distinguish available zero occupancy from unavailable topology;
- the nested interaction manifest is `complete`, reports one pair and 10,001 frames, and declares 52 outputs including 48 plots: contact and hydrogen-bond heatmaps plus nm, Å, and dual-unit mean/COM/minimum-distance figures in PDF, PNG, SVG, and TIFF.

Existing selected-residue metrics remained intact:

- 20,002 time-series rows, exactly 10,001 for each selected residue;
- 18 RMSF rows for the two selected MET residues, with no other residue or solvent/ligand/ion names;
- RMSD, center-of-mass displacement, and RMSF Å columns each equal nm times 10 with maximum absolute error `0`;
- the parent manifest is `complete`, records both stable keys, 10,001 frames, 260 declared outputs, and 204 original per-residue plots;
- ψ and χ1-χ3 each contain 20,002 finite values. Both selected MET residues are chain starts, so φ is structurally unavailable, and MET has no χ4; those columns are correctly `nan` rather than fabricated values.

The numerical analysis used the validated processed trajectory and did not call VMD for scientific calculations. The existing VMD process remained open and unchanged only as a viewer.

## Scientific limitations

- Distance, contact, and hydrogen-bond time series are descriptive measurements of the supplied finite trajectory; alone they do not prove binding, biological function, catalysis, stability, kinetics, or free energy.
- Hydrogen-bond availability depends on explicit bonded hydrogens in the topology and the documented standard amino-acid donor/acceptor table.
- Only explicitly selected protein-residue pairs are in scope. Ligand-residue, water-mediated, ion-mediated, salt-bridge, aromatic-stacking, affinity, and free-energy analyses are non-goals for 0.6.00.
- The maximum selection remains 50 residues (1,225 unordered pairs). All pair rows remain in CSV/heatmaps, while individual pair plots are bounded to 20.

## Release state at this report revision

- Source release target: `0.6.00`.
- Windows EXE build: prohibited for this delivery and not invoked.
- Source ZIP/SHA-256: measured after this report revision and reported externally with the local handoff; the digest is not embedded in an input file to avoid a self-referential archive change.
- Repository: extracted source without `.git`; no repository was initialized and no commit exists.
