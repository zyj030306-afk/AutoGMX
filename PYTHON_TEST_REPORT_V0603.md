# AutoGMX 0.6.03 Python and Release Validation Report

Validation date: 2026-08-31  
Source root: `C:\Users\name is zyj\Desktop\school\postgraduate\Royal Jelly acid\codex\autogmx_v0534_upgrade_20260724\AutoGMX-Source-v0.5.33`

## Scope

AutoGMX 0.6.03 adds one user-interaction bridge: clicking any cell outside the left checkbox on a complete analysis dataset row selects, visibly checks, and loads that dataset. The left checkbox remains the only click target that can remove an already checked dataset from the run queue. Programmatic current-row restoration remains separate from batch checks.

No MD or analysis algorithm is changed.

## Task 1 TDD: dataset-row interaction

Red command:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_analysis_dataset_panel_v0601.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-row-click-red'
```

Red result: `5 failed, 13 passed, 1 skipped in 5.46s`. All five failures were the new user-click contracts before an `itemClicked` bridge existed. Every pre-existing test passed. The skip was the environment-dependent Windows symbolic-link creation contract (`WinError 1314`).

Green command:

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_analysis_dataset_panel_v0601.py' `
  'tests\test_selected_residue_analysis_gui_v0601.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-row-click-green'
```

Green result: `78 passed, 1 skipped in 10.76s`. The same environment-dependent symbolic-link test was skipped.

Task 1 source checkpoints:

```text
B56FDCF8557218480C6043AE90C8C3C1B8483B710AFE119D8CDA5D6C75DEF470  app/gui/analysis_dataset_panel.py
6481C32C0DA21DA3F2C6C3AC62EC4B7A594DB228BEAAC0BEBDF5FD28E45B769A  tests/test_analysis_dataset_panel_v0601.py
```

## Task 2 TDD and review: release identity and evidence contracts

Initial red command:

```powershell
& '.\.test-venv\Scripts\python.exe' -m pytest `
  'tests\test_release_v0603.py' `
  -q -p no:cacheprovider `
  --basetemp '.\.tmp\v0603-release-red'
```

Initial red result: `2 failed in 0.72s`: active identity was still `0.6.02`, and the source builder did not declare the two V0603 evidence files.

Initial focused green result after synchronizing the release identity and builder declaration: `79 passed, 2 skipped in 27.88s`. Review then strengthened the contracts so missing Task 3 evidence fails explicitly instead of being skipped, converted the 0.6.02 test to historical-evidence-only, and replaced source-text substring checks with `SOURCE_FILES`/`source_paths()` checks.

Review-stage release result before this report existed: `4 passed, 1 failed in 27.33s`; the sole failure explicitly named `MODIFIED_FILES_V0603.md` and `PYTHON_TEST_REPORT_V0603.md`. There was no stale 0.6.02 identity failure and no release-test skip.

Review-stage combined release/GUI result before this report existed: `82 passed, 1 skipped, 1 failed in 33.32s`; the only failure was the two missing Task 3 evidence files, and the only skip was the Windows symbolic-link privilege contract.

Current release/source hashes before adding this report:

```text
F5B19DA9DF2F6658776A9574A5CAF32D9CA6D7A5BA9A4C52190CDDE2666F2BF2  tests/test_release_v0602.py
BF8BD8EFE121E0FC98AE8EDDF1F35D988F6928901E72388BBF6093FD181E80C1  tests/test_release_v0603.py
76C296FC7B1AB03449CE9C863A17EEAC8ED46906B8170465132DD7BFFF1C9C50  version.py
620C6EC708719A5517CCA6B81AD0C2C3D5B55C7747FA7A0FC95A74F1C1EBDF52  pyproject.toml
3105CA7879AF68DC3D756EDE477E0E8E32AEC2AB53765217F60725F657C90ACB  app/__init__.py
FB70966F59032055058BC05F4AFA93CC6CFDD070C28F1CF2B34FB3249D328FA3  workflow/__init__.py
03BA5F09BB069BD2D9CE19E6B8647CEBC8A92C09FE19FA690D0BAA82070D8ACC  packaging/installer.iss
1A18D86C47F1364945D98F4DEBD2AFF6809D6A27BC1D5185CDB46FF9A1D4D1B6  packaging/installer.nsi
D4CF38AB17B5494C3B26579CF6662A29097C7C48C0F76E127D75D21D2E92D001  packaging/build_release_archives.py
69873FBDD59BD8A5A005CD96FBF63A94C3265DCD0C4770B04388BBE94E1143DD  USER_GUIDE.md
03477B7BFFCE63235B8FC6421C6CE6437B0CD82216FA3F85DD729C4371C351C5  MODIFICATION_NOTES.md
F44EB25FED89BCA02C552876836B0386CC6F05EF7BE56681BED11D0014CB179F  docs/superpowers/specs/2026-08-31-analysis-row-click-check-design.md
7441414F347D0F526C433E842600E08E01B4A96531506EE32CD7F3BDC6EA1817  docs/superpowers/plans/2026-08-31-analysis-row-click-check.md
```

## Task 3 compilation and regression

- Python `compileall`: exit code `0` for `analysis`, `app`, `workflow`, and `tests`.
- Scientific/GUI regression subset: 25 files selected by the approved filename pattern; `402 passed, 1 skipped in 111.36s`. The only skip was Windows symbolic-link creation (`WinError 1314`).
- Complete pytest first run in fresh `.tmp/v0603-full-20260831-02`: `1 failed, 1576 passed, 4 skipped, 12 subtests passed in 438.04s`. The failure was `test_cached_combined_summary_does_not_duplicate_residue_suffix`, where Windows returned `WinError 5` while replacing the test-owned `analysis_summary.json`. The same node had passed in the scientific subset and passed again alone in a new temp root (`1 passed in 1.69s`).
- Complete pytest documented rerun in fresh `.tmp/v0603-full-20260831-03`: `2 failed, 1575 passed, 4 skipped, 12 subtests passed in 461.43s`. `test_wsl_owned_gromacs_uses_explicit_exec_python_and_cleans_proxy` received another transient Windows `WinError 5` while replacing a test-owned JSON file; `test_tcl_simulator_retries_corrupt_state_and_retires_on_wrong_token` raised a bare `_tkinter.TclError`. Both nodes had passed in other runs and passed together immediately afterward in a new temp root (`2 passed in 1.13s`).
- Classification: no deterministic regression was reproduced and no production/scientific source was modified for these environment-transient failures. All four skips in each complete run were pre-existing Windows symbolic-link privilege contracts (`WinError 1314`).
- Final V0602/V0603 release contracts after both evidence files existed: `5 passed in 43.87s`; no failure or skip.

## Final source archive

Final delivery filename: `dist/final_v0603/AutoGMX-Source-v0.6.03-rowclick.zip`.

The source inventory was frozen at 545 manifest files. Independent Python `zipfile` inspection requires 546 total ZIP entries (the 545 files plus `source-manifest.json`) under exactly one top-level root, `AutoGMX-Source-v0.6.03/`, with no duplicate or explicit directory entries. Every manifest member's byte size and SHA256 is recomputed from its ZIP payload. The exclusion audit rejects `__pycache__`, `.pytest_cache`, `.test-venv`, every `.tmp*` part, nested release-extract directories, `.pyc/.pyo`, original MD binary suffixes (`.xtc/.trr/.tpr/.edr/.cpt`), `md_project`, and `dimer_check`. All layout, manifest-membership, member-size/hash, cache/temp/release-extract, and original-MD checks passed in the pre-freeze audit and are required to pass again on the final renamed archive.

Because this report is itself an archive member, embedding the enclosing ZIP's own final byte size or SHA256 here would be self-referential and would change both values. The adjacent immutable `AutoGMX-Source-v0.6.03-rowclick.zip.sha256` sidecar records only the final archive SHA256 and filename; the exact final byte size and SHA256 are recorded together in the external release handoff/final response after the report is frozen and the final archive is rebuilt. No preliminary archive hash is presented as final evidence.

## Remote existing-dimer MD acceptance

Status: **not yet executed — pending remote validation**.

Planned read-only inputs only:

```text
F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md\replica_001\md.tpr
F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.5.68\md_project\09_md\replica_001\md.xtc
```

Optional matching `md.gro`, `md.edr`, and `md.ndx` beneath the same dataset may be read if present. The entire original `09_md` tree and all TPR/XTC/GRO/PDB/EDR/NDX files remain read-only. No remote output directory has been created, no GUI observation has been made, no analysis has been run, and no numerical/scientific conclusion is claimed in this local report stage.

Remote acceptance must later record the exact output root, GUI click/check/cancel/re-check observations, input provenance, generated artifact paths/sizes, time/frame/unit checks, finite-value checks, raw-point preservation, and the evidence-limited dimer interpretation.
