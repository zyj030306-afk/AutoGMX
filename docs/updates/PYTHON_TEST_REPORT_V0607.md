# AutoGMX 0.6.07 test report

- Platform: Windows, Python 3.14, local validation under `D:\gromacs`.
- Static analysis: Pyflakes 3.4.0 scanned 154 production Python files and 183 test Python files; undefined-name diagnostics: **0**.
- Real-branch regression: a non-dry-run `CommandRunner` with `require_gmx=True`, a detected GROMACS executable and PDB input reached exact box measurement and passed the same runtime runner object.
- Annotation regression: `typing.get_type_hints()` resolves `_load_complete_analysis_cache()` without a missing `Mapping` name.
- Structure repair regression: coordinate-distinct duplicate `HO3` atoms remain repaired to `HO3A` and `HO3B`; the input structure is not overwritten.
- Full suite: **1599 passed, 5 skipped, 2 warnings, 12 subtests passed**.

The five skipped tests require Windows symbolic-link privileges. The two warnings are the pre-existing upstream MDAnalysis `XTCReader` destructor warnings in mocked or short test paths. Non-F821 Pyflakes style findings remain recorded in `D:\gromacs\pyflakes-v0607-production.log` and `D:\gromacs\pyflakes-v0607-tests.log`; they are unrelated to undefined-name execution failures and were not folded into this narrow hotfix.
