# Task 1 report — complete organic solvent preset registry

## Status

Implemented. No Git repository or commit is available for this source tree.

## Changes

- `workflow/config.py`: aligned the ethylene glycol preset with the canonical
  catalog identifier `ethylene-glycol`; added reviewed count metadata and
  canonical SMILES for `THF` (`C1CCOC1`) and `DMF` (`CN(C)C=O`).
- `tests/test_solution_execution_compile_v5.py`: added a parameterized compiler
  regression covering every catalog organic solvent (`DMSO`, `ethanol`,
  `methanol`, `isopropanol`, `acetonitrile`, `acetone`, `glycerol`,
  `ethylene-glycol`, `THF`, `DMF`) together with `NH4Cl`. The test verifies one
  molecular binding per solvent, an `NH4+` molecular binding, and a `Cl-`
  monatomic binding with matching salt counts.

Unknown/unparameterized solvents remain fail-closed because no fallback preset
or topology is introduced.

## Verification

- `python -m py_compile workflow/config.py tests/test_solution_execution_compile_v5.py` — passed.
- Focused compiler test: `16 passed`.
- Focused catalog/compiler regression:
  `python -m pytest tests/test_solution_execution_compile_v5.py tests/test_common_organic_solvents_v0546.py tests/test_solution_catalog_v0545.py -q --basetemp=.pytest-task1-solvents-reg` — `70 passed`.
- Real GROMACS/ACPYPE execution: not run; this task only adds metadata and
  unit-level compiler coverage.

## Concerns

Pytest emitted the existing Windows cache-path warning (`WinError 183`); it did
not affect test outcomes.

## Review fix

The compiler now fails closed before planning when a cosolvent is unknown or
has the default `missing` parameter status. This prevents an unresolved
cosolvent from becoming a zero-count or otherwise silently accepted binding;
the valid `generated`, `imported`, and `reviewed` states remain supported.
Regression coverage also asserts exact molecular/monatomic binding lengths and
unique identifiers/species, plus explicit bogus-solvent and missing-status
failures.

Fix verification:

- `python -m py_compile workflow/solution_execution.py tests/test_solution_execution_compile_v5.py` — passed.
- Focused compiler tests: `18 passed`.
- Combined Task 1/builder/schema/planner regression: `52 passed`.
