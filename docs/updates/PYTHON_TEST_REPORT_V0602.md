# AutoGMX 0.6.02 Validation Report

Validation date: 2026-08-31 (Asia/Singapore).

## Completed focused validation

- Task 5 propagation/cache/VMD subset: 145 passed, 1 skipped because this Windows account lacks symbolic-link privilege.
- Task 6 multimer-resolved RMSD/RMSF and plotting: 74 passed.
- Task 7 VMD/GUI/batch/documentation subset: 193 passed, 1 skipped for the same symbolic-link privilege.
- Windows stability subset after bounded atomic-replace retry fixes: 109 passed.
- Python syntax compilation of `analysis`, `app`, `workflow`, and `tests` completed successfully.

### Input-before-residue correction

- TDD red check: `test_input_section_precedes_residue_selection` failed once
  because the existing first two headings were `1. 选择氨基酸` and
  `2. 选择输入文件`.
- Task 1 focused order/ownership regression: `2 passed, 50 deselected in 1.80s`.
  The numbered order is now input files, amino acids, analysis items, then time
  range/output; the residue selector remains outside the VMD group.
- Extended Task 1 GUI acceptance (including independent per-dataset drafts and
  reports): `3 passed, 49 deselected in 2.00s` using the project-owned
  `--basetemp .tmp/input-first-task1-acceptance`.

### Task 2 catalog-driven disabled states

- TDD red check: the focused initial/scanned/invalid/clear group produced
  `2 failed, 2 passed, 51 deselected in 2.23s`. The failures proved that both
  the scanned-without-selection state and the cleared-input state still reused
  the old generic guidance.
- Focused state-transition regression after the minimal message correction:
  `4 passed, 51 deselected in 1.85s`, using project-owned
  `--basetemp .tmp/input-first-task2-green-focused`.
- Task 2 dataset/input restoration subset:
  `80 passed, 3 skipped in 7.68s`, using project-owned
  `--basetemp .tmp/input-first-task2-subset`. The three skips are the existing
  WinError 1314 symbolic-link privilege cases. Valid catalogs enable the
  existing catalog-driven controls with zero residues selected; invalid or
  cleared datasets remove the visible catalog and keep those controls disabled.
- Task 2 P2 review correction: a red run covering empty, incomplete-only, and
  ambiguous-only discoveries produced `3 failed, 1 passed, 54 deselected in
  2.21s`, proving that zero-ready scans incorrectly requested a click on a
  nonexistent complete combination. After branching only the status text on
  `discovery.ready_count`, the expanded focused group passed as `7 passed, 51
  deselected in 1.92s`. The related dataset/input restoration subset then
  passed as `83 passed, 3 skipped in 7.62s`; the same three skips are the
  documented WinError 1314 symbolic-link privilege cases.
- Task 2 blocked-row follow-up: the focused red run produced `1 failed, 1
  passed, 58 deselected in 1.92s`. A blocked row in a zero-ready discovery
  retained its concrete reason but incorrectly suggested selecting a complete
  combination; the same blocked-row action remained correct when a READY row
  existed. `_set_current_dataset()` now derives one fallback from the current
  discovery's `ready_count`: zero-ready scans direct the user to inspect or
  re-add inputs, while mixed scans continue to point to a complete combination.
  The expanded focused group passed as `9 passed, 51 deselected in 2.07s`, and
  the related dataset/input subset passed as `85 passed, 3 skipped in 7.35s`.
  The skips remain the documented WinError 1314 symbolic-link cases.

### Task 3 run validation and scientific regression

- Selected-residue opt-in validation passed as `4 passed, 83 deselected in
  1.63s`, using the project-owned base temporary directory
  `.tmp/input-first-task3-metric-selection`. The retained tests confirm that
  selected-residue flags are GUI-only, default off, and independently restored
  per dataset; an empty residue selection is rejected only after a
  selected-residue metric is explicitly enabled. Standard RMSD/RMSF remain on
  the ordinary analysis path and do not require a residue selection. The
  existing standard-only batch-plan regression, with standard RMSD enabled and
  no selected residues, passed separately as `1 passed in 1.31s`.

  Reproducible commands:

  ```powershell
  $env:QT_QPA_PLATFORM = 'offscreen'
  & '.\.test-venv\Scripts\python.exe' -m pytest `
    'tests\test_selected_residue_metric_selection_v0601.py' `
    'tests\test_selected_residue_analysis_gui_v0601.py' `
    -q -p no:cacheprovider `
    --basetemp '.\.tmp\input-first-task3-metric-selection' `
    -k 'residue_metric_without_residue_is_blocked or selected_residue_flags_are_not_standard_analysis_flags or default_off or switching_datasets'

  & '.\.test-venv\Scripts\python.exe' -m pytest `
    'tests\test_selected_residue_analysis_gui_v0601.py::test_batch_plan_freezes_checked_jobs_in_table_order' `
    -q -p no:cacheprovider `
    --basetemp '.\.tmp\input-first-task3-standard-empty-residues'
  ```

- The 22-file scientific subset was selected from `test_*.py` files with the
  name filter `multimer|pbc|primary_ligand|vmd|publication|thesis|rmsd|rmsf|report`.
  Its first run produced `1 failed, 296 passed in 57.91s` because one shared-Tcl
  VMD residue-focus simulator read raised an otherwise message-free `TclError`.
  The precise failing node was
  `tests/test_vmd_residue_focus_v0599.py::test_tcl_simulator_retries_corrupt_state_and_retires_on_wrong_token`,
  at the initial `autogmx_focus_read_state` call. This first run was a failed
  run and is not acceptance evidence. That exact test passed in isolation as
  `1 passed in 0.86s`.
  A clean rerun in a new project-owned base temporary directory passed as
  `297 passed in 53.65s`, with no skips.

  First failed run:

  ```powershell
  $env:QT_QPA_PLATFORM = 'offscreen'
  $files = @(rg --files tests -g 'test_*.py' | rg 'multimer|pbc|primary_ligand|vmd|publication|thesis|rmsd|rmsf|report')
  & '.\.test-venv\Scripts\python.exe' -m pytest $files `
    -q -p no:cacheprovider `
    --basetemp '.\.tmp\input-first-task3-scientific'
  ```

  Isolated diagnostic rerun:

  ```powershell
  $env:QT_QPA_PLATFORM = 'offscreen'
  & '.\.test-venv\Scripts\python.exe' -m pytest `
    'tests\test_vmd_residue_focus_v0599.py::test_tcl_simulator_retries_corrupt_state_and_retires_on_wrong_token' `
    -q -p no:cacheprovider `
    --basetemp '.\.tmp\input-first-task3-tcl-rerun'
  ```

  Clean acceptance rerun:

  ```powershell
  $env:QT_QPA_PLATFORM = 'offscreen'
  $files = @(rg --files tests -g 'test_*.py' | rg 'multimer|pbc|primary_ligand|vmd|publication|thesis|rmsd|rmsf|report')
  & '.\.test-venv\Scripts\python.exe' -m pytest $files `
    -q -p no:cacheprovider `
    --basetemp '.\.tmp\input-first-task3-scientific-rerun'
  ```

- No production code was changed for Task 3. The numerical algorithms,
  multimer aggregate membership, four-stage PBC pipeline, primary-ligand
  semantics, VMD behavior, RMSD/RMSF units, publication/thesis plotting style,
  and report generation path are unchanged.
- Post-documentation self-check selected exactly `22` source test files, and
  `pytest --collect-only` collected exactly `297 tests in 3.41s`; the scientific
  suite itself was not rerun during this documentation-only correction.

## Current complete regression: input-before-residue source tree

- Python syntax compilation of `analysis`, `app`, `workflow`, and `tests`
  completed with exit code 0 immediately before the complete regression.
- The first complete run used the unique project-owned base temporary directory
  `.tmp/input-before-residue-full-20260831-task4a-01`. It produced `1 failed,
  1567 passed, 4 skipped, 12 subtests passed in 441.79s`. The only failure was
  `test_current_interpreter_passes_disposable_isolation_test`: its nested
  temporary virtual-environment path was 242 characters and its generated
  `Scripts/python.exe` path was 261 characters, so `python -m venv` exited 1 at
  the traditional Windows 260-character path boundary. This failed run is
  retained as diagnostic evidence and is not acceptance evidence.
- The exact isolation test was rerun with the short project-owned base temporary
  directory `.t4a` and passed as `1 passed in 21.19s`. With path length isolated
  as the cause, the complete suite was rerun from scratch with the new short
  project-owned base temporary directory `.t4full`; the longest corresponding
  nested `Scripts/python.exe` path was approximately 219 characters.
- Current complete acceptance result:

  ```text
  1568 passed, 4 skipped, 12 subtests passed in 428.30s (0:07:08)
  ```

  The four skips are the previously documented WinError 1314 symbolic-link
  privilege cases. No numerical, multimer, GUI, VMD, cache, release, selected-
  residue, standard RMSD/RMSF, or publication-plot test was skipped.

  Reproducible acceptance command:

  ```powershell
  $env:QT_QPA_PLATFORM = 'offscreen'
  & '.\.test-venv\Scripts\python.exe' -m pytest -q -p no:cacheprovider `
    --basetemp '.\.t4full'
  ```

## Previous complete-regression baseline

The result below predates the current input-before-residue correction. It is a
historical baseline only, not the Task 3 result and not a final result for the
current source tree. The current source tree has now been rerun; its clean result
is recorded above as `1568 passed, 4 skipped, 12 subtests passed`.

Command environment: `QT_QPA_PLATFORM=offscreen`, isolated project-owned
`--basetemp`, cache provider disabled, Python 3.12.13 from `.test-venv`.

Previous baseline result:

```text
1554 passed, 4 skipped, 12 subtests passed in 395.01 s
```

All four skips require Windows symbolic-link privilege (WinError 1314), which
the current account does not have. They cover safe handling of linked batch
reports, linked dataset output roots, directory-link scanning, and propagation
of link-scan warnings. No numerical, multimer, GUI, VMD, cache, or release test
was skipped.

The full-suite pressure run also exposed two transient Windows filesystem lock
paths. `environment/persistence.py` and
`analysis/residue_interaction_plotting.py` now retry only `PermissionError`
for a bounded 1.575 seconds total; persistent locks still fail, and unrelated
I/O errors are not retried. Dedicated simulated-lock tests are included.

## Read-only real-data acceptance

Inputs:

| File | Bytes | Last write UTC | SHA256 |
|---|---:|---|---|
| `C:\Users\name is zyj\Desktop\md.tpr` | 6,616,940 | 2026-08-24T04:29:31.0643466Z | `BCE34BCB075075344FEE5F5CE91B40A16415059869440003AECBD200ED58F3E9` |
| `C:\Users\name is zyj\Desktop\dimer_check.xtc` | 69,039,868 | 2026-08-24T04:29:36.6633566Z | `E24E67BADF37C2A8AD75188F5AEA20DF89F88861DC68480A7F231DE871B20FEC` |
| `C:\Users\name is zyj\Desktop\IR-14_yintong_out_1.-6.5.complex.pdb` | 348,888 | 2026-08-24T04:30:39.8287483Z | `5167845946F01C9FC9CD88FC3814486A669CB015A1FF8EFF719A51D0EF55C1BA` |

Before/after size, nanosecond mtime, and SHA256 values were identical for all
three files. No source file was opened for writing, moved, renamed, or deleted.

MDAnalysis 2.10.0 read the real TPR and all 101 XTC frames (0–100,000 ps):

- `System`: 183,703 atoms at both the first and last frame.
- Protein chains: C and D, 4,161 atoms each; backbone groups: 867 atoms each.
- Ligand components: 74, 74, and 24 atoms. Both L01 copies and the L02 copy
  were included.
- `Multimer_Aggregate`: 8,494 atoms, SHA256 membership fingerprint
  `8fb90a06d583486bebe7e8ba088cf95ffe590616286d47224dc732c2c852686e`.
- `Solvent_and_ions`: 175,209 atoms, retained in `System` and disjoint from
  `Multimer_Aggregate`.
- The run-owned NDX contained non-empty `Protein_Chain_1/2`, both backbone
  groups, all three ligand-component groups, and `Multimer_Aggregate`.

The local terminal had no `gmx` executable and the previously configured
`F:\gromacsWin` drive was not mounted. Therefore the exact external GROMACS
`trjconv` chain was not falsely marked as executed. The production command
contract is fully covered by automated tests, while this real-data run used an
independent, read-only equivalent diagnostic: whole each molecular component,
place components in the nearest periodic image, globally fit both backbones,
then calculate RMSD/RMSF, chain-centre distance, and inter-chain contacts.

Real-trajectory diagnostic results after that PBC correction:

| Quantity | Result |
|---|---:|
| Whole multimer, global-fit RMSD | mean 0.423 nm; max 0.557 nm |
| Chain C, self-fit backbone RMSD | mean 0.214 nm; max 0.274 nm |
| Chain D, self-fit backbone RMSD | mean 0.232 nm; max 0.330 nm |
| Minimum-image backbone COM distance | 2.692–3.182 nm; median 2.811 nm |
| Inter-chain Cα contacts within 0.8 nm | 179–228 per frame; median 197 |

The raw (unwrapped but unclustered) chain-centre distance reached 12.900 nm,
whereas the minimum-image maximum was 3.182 nm and substantial inter-chain
contacts remained in every frame. This strongly supports the interpretation
that the visually abrupt separation was primarily a PBC imaging artefact.
It is not a binding-free-energy result and does not prove irreversible binding.

## Scientific boundary

The fixed PBC display pipeline removes periodic-image display artifacts. It does not prove that a dimer remains bound. Whole-multimer RMSD is not sufficient evidence of dissociation; chain distance, interface contacts/hydrogen bonds, buried surface area, and independent replicas remain necessary.

## Release archive

The reviewed formal handoff archive is retained under `dist/final_v0602/` with
one top-level `AutoGMX-Source-v0.6.02/` directory. The source-only builder itself
first writes `dist/AutoGMX-Source-v0.6.02.zip` and its `.sha256` sidecar, then
reopens that ZIP and rejects duplicate names, path traversal/unexpected roots,
explicit link/directory entries, non-deflated entries, manifest/archive set
mismatches, size mismatches, and SHA256 mismatches. The verified ZIP and sidecar
are copied into `dist/final_v0602/`; the adjacent sidecar is authoritative for
the final archive digest (an archive cannot contain its own final digest without
a self-reference cycle). User TPR/XTC/PDB files and all `.tmp*` acceptance paths
are excluded by construction and verified absent after build.

### Current local Stage 4A build

After the current complete regression passed, the following builder invocation
completed with exit code 0 and produced the verified archive and sidecar under
`dist/` (not directly under `dist/final_v0602/`):

```powershell
& '.\.test-venv\Scripts\python.exe' `
  'packaging\build_release_archives.py' --source-only
```

The formal archive, its builder-generated sidecar, and the uniquely named
transfer copy were then created with these actual copy semantics:

```powershell
$source = '.\dist\AutoGMX-Source-v0.6.02.zip'
$sourceSidecar = '.\dist\AutoGMX-Source-v0.6.02.zip.sha256'
$finalDir = '.\dist\final_v0602'
New-Item -ItemType Directory -Force -Path $finalDir | Out-Null
Copy-Item -LiteralPath $source `
  -Destination (Join-Path $finalDir 'AutoGMX-Source-v0.6.02.zip') -Force
Copy-Item -LiteralPath $sourceSidecar `
  -Destination (Join-Path $finalDir 'AutoGMX-Source-v0.6.02.zip.sha256') -Force
Copy-Item -LiteralPath $source `
  -Destination (Join-Path $finalDir 'AutoGMX-Source-v0.6.02-inputfirst.zip') -Force
```

The matching input-first sidecar was created as the single ASCII line
`fb032a3545abc3ea204974d4ea730474bbfdf2b92beaac3ee307e2b830c3e16c  AutoGMX-Source-v0.6.02-inputfirst.zip`.
Both final ZIP files were then independently checked with
`Get-FileHash -Algorithm SHA256 -LiteralPath <zip-path>`, and both sidecars were
read back with `Get-Content -LiteralPath <sidecar-path>` to confirm that each
digest and filename matched its corresponding artifact. Copying the verified
builder output replaced the previous same-name formal artifact; the new
authoritative values are:

| Artifact | Bytes | SHA256 |
|---|---:|---|
| `AutoGMX-Source-v0.6.02.zip` | 6,686,703 | `fb032a3545abc3ea204974d4ea730474bbfdf2b92beaac3ee307e2b830c3e16c` |
| `AutoGMX-Source-v0.6.02-inputfirst.zip` | 6,686,703 | `fb032a3545abc3ea204974d4ea730474bbfdf2b92beaac3ee307e2b830c3e16c` |

Both adjacent `.sha256` files name their corresponding artifact and match a
fresh independent SHA256 calculation. `verify_source_archive()` validated 540
manifest files plus the generated manifest entry (541 ZIP entries total).
Independent content audit found exactly one `AutoGMX-Source-v0.6.02/` root, no
duplicate or path-traversal names, no symbolic-link entries, and no `.tmp*`,
`.t4*`, `md_project`, XTC/TRR/TNG trajectory, `dimer_check.xtc`, `md.tpr`, or
`IR-14_yintong_out_1.-6.5.complex.pdb` entry. No transfer, extraction, launch,
UU/Windows UI operation, or removal of any original input was performed during
this local stage.
