# AutoGMX 0.6.08 test report

- Platform: Windows, Python 3.14.5 (`Python 3.14.5`).
- Remote failure signature under test: `cuFFT R2C execution failure (error code 6)`.
- Validation status: all focused gates and the complete pytest suite passed. The
  archive build and extraction checks are recorded separately below after they
  are executed.

## Focused gates

Command:

```text
python -m pytest tests/test_mdrun_cufft_recovery_v0608.py tests/test_parallel_production_v0585.py tests/test_diagnostics_and_discovery_v055.py tests/test_release_v0608.py -q --basetemp D:\gromacs\pytest-v0608-focused-ab206415e2664d66906a153abad228d8
```

Result: **80 passed in 1.31s** (exit code 0). The first invocation without
`--basetemp` hit Windows `PermissionError [WinError 5]` while creating
pytest's default `%TEMP%\pytest-of-*` directory; no test assertion failed.

## Pyflakes 3.4.0

Pyflakes was not installed in the project interpreter. It was installed in the
external, repository-independent environment `D:\gromacs\pyflakes-v0608-venv`
(`Pyflakes 3.4.0 Python 3.14.5 on Windows`); project dependencies were not
changed.

- Production scan: 173 `.py` files; exit code 1 with six existing diagnostics
  (one f-string-without-placeholders warning in `workflow/heme_mcpb.py` and
  five unused/shadowed-import diagnostics in `app/gui/main_window.py`).
  F821/`undefined name` diagnostics: **0**.
- Test scan: 185 `.py` files; exit code 1 with ten existing unused
  import/variable diagnostics. F821/`undefined name` diagnostics: **0**.

Complete command output is retained in:

- `D:\gromacs\pyflakes-v0608-production.log`
- `D:\gromacs\pyflakes-v0608-tests.log`

## Complete pytest suite

Command:

```text
python -m pytest -q --basetemp D:\gromacs\pytest-v0608-full-0092ac06c4e84f2bb3f9d2dce2746b27
```

Result (exit code 0): **1661 passed, 5 skipped, 2 warnings, 12 subtests
passed in 303.10s (0:05:03)**. Complete output is retained in
`D:\gromacs\pytest-v0608.log`.

The five skips are the existing Windows symlink-permission guards
(`[WinError 1314]`); they cover tests that require creating file or directory
symlinks. The two warnings are identical `PytestUnraisableExceptionWarning`
reports from MDAnalysis' `XTCReader.__del__` cleanup (`_xdr` is absent) in
`test_standalone_analysis_v055.py`; both affected tests otherwise passed.

## Source archive and clean extraction

The initial archive build was superseded after the content audit identified the
repository's example PDB. Commit `713de5d` updates `source_paths()` to exclude
`.pdb`, `.ent`, `.cif`, `.xtc`, `.trr` and `.edr` molecular runtime files and
adds a release-contract regression test. The exclusion test and related
packaging contracts passed: **14 passed in 1.30s**.

Final build command:

```text
python packaging/build_release_archives.py --source-only
```

The source archive was copied to
`D:\gromacs\AutoGMX-Source-v0.6.08.zip` with the adjacent checksum file
`D:\gromacs\AutoGMX-Source-v0.6.08.zip.sha256`. The checksum file is the
authoritative digest for the delivered archive (the report itself is packaged
inside that archive, so the digest is intentionally not duplicated here).
The ZIP contains 577 file entries. Audit results are all clear:

- molecular runtime extensions (`.pdb`, `.ent`, `.cif`, `.xtc`, `.trr`,
  `.edr`): 0;
- pytest/Pyflakes logs: 0;
- `.git` metadata: 0;
- runtime/install logs: 0;
- credential/token/secret filenames and known key patterns: 0.

Two historical `docs/superpowers/plans/*.execution.log` files remain as
documentation; neither is a runtime/install, pytest or Pyflakes log.

The archive was extracted to the uniquely named directory
`D:\gromacs\v0608-release-check-2c638f2e145048afb4b98a4d62b933dc`.
Its sole top-level directory is `AutoGMX-Source-v0.6.08`; all required release
contract paths are present and `import version; version.__version__` reports
`0.6.08`. Focused gates from that extraction passed: **81 passed in 1.89s**
(exit code 0), using external basetemp
`D:\gromacs\pytest-v0608-extracted-2c638f2e145048afb4b98a4d62b933dc`.
