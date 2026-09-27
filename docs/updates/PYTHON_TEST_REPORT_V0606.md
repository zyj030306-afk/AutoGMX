# AutoGMX 0.6.06 test report

- Platform: Windows, Python 3.14, local validation under `D:\gromacs`.
- Full suite: **1595 passed, 5 skipped, 2 third-party MDAnalysis cleanup warnings, 12 subtests passed**.
- Real structure: `best.pdb`, duplicate identifier `F/1/NAP/HO3/` at lines 5078 and 5080.
- Repaired project copy: `HO3A` and `HO3B`; the original SHA-256 remained `C93C7CE008F76EDBB2C8594DAC744D0E7F3C6BF5035C3F6E997246F3CB1911A6`.
- Pipeline verification confirmed repair occurs before structure validation and that checkpoint metadata records the repaired copy and audit-report paths.

The five skipped tests require Windows symbolic-link privileges. The two warnings are an upstream MDAnalysis `XTCReader` destructor warning in mocked/short test paths and did not fail analysis tests.
