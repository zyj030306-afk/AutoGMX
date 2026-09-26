# AutoGMX v0.6.17 P0 repair report

## Scope and boundary

This source tree contains the v0.6.17 P0 repairs for canonical
multi-component solution planning, scientific-identity invalidation, crash
recovery/orphan adoption, transaction journaling, and CPT resume hardening.
The solution path covers Methanol (`METHANOL/MOH`), NH4Cl (`NH4+` molecular
insertion plus chloride `genion`), and Tris-HCl (`HTris+` molecular insertion
plus chloride `genion`). Every generated solution component is staged and
verified in its own component directory.

## Verification verdicts

| Check | Verdict | Evidence |
| --- | --- | --- |
| v0.6.17 product/version/installer identity | PASS | Release identity tests passed; `version.py`, `app`, `workflow`, `pyproject.toml`, runtime capability metadata, and both installer definitions agree. |
| Scientific identity and downstream invalidation | PASS | `tests/test_scientific_identity_v0617.py` passed, including forcefield, solvent, salt, box, MDP, ligand, topology, system, TPR, and MD invalidation cases. |
| Canonical multi-component solution path | PASS | Canonical recipe/planner/execution and reporting/restart regressions passed; legacy `solution_definition()` is retained only at the normalization boundary. |
| Methanol identity isolation | PASS | `METHANOL/MOH` is component-scoped and protein `MET` is not rewritten. |
| NH4Cl and Tris-HCl chemistry routing | PASS | Molecular cation insertion and chloride `genion` routing, charge ledgers, and independent component manifests passed. |
| Manifest/hash and transaction integrity | PASS | Component identity, file hashes, topology/system transaction journals, and rollback/reconciliation regressions passed. |
| Crash recovery/orphan adoption | PASS | Owner PID/creation-time/executable/project/session checks and `PARENT_CRASH` reconciliation regressions passed. |
| CPT/MD resume hardening | PASS | Validated CPT resume and append gates passed; ambiguous or stale ownership remains fail-closed. |
| Focused P0 regression | PASS | `72 passed` (the focused command included v0.6.17 identity/recovery/release, component publication, molecular-ion, multi-component, and CPT tests). |
| Full source regression | PASS | `3131 passed, 23 skipped, 53 warnings, 12 subtests passed` in `860.23s` (`0:14:20`). |
| Python bytecode compilation | PASS | `python -m compileall -q .`; only third-party `pyparsing` SyntaxWarnings were emitted. |
| Source archive build/reopen/hash verification | PASS | `packaging/build_release_archives.py --source-only` builds and reopens the archive with the embedded manifest and SHA-256 checks. |
| Linux TAR.GZ build/reopen/path/executable-bit verification | PASS | `build_linux_release()` and the Linux release tests passed (`8 passed` for the Linux/server release set). |
| Real Windows/GROMACS/ACPYPE/AmberTools/xTB execution | NOT RUN | Those external executables are not available in this source-validation environment. |
| Unresolved source-level failures | PASS | Final full regression exit code was 0; no known source-level blocker remains. |

The full run skipped only environment-gated symlink and GROMACS tests. The
53 warnings are existing MDAnalysis reader deallocator warnings and do not
change the test exit status.

## Changed files (grouped)

- Version/release: `version.py`, `app/__init__.py`, `workflow/__init__.py`,
  `pyproject.toml`, `workflow/runtime_capabilities.py`,
  `packaging/installer.iss`, `packaging/installer.nsi`,
  `tests/test_release_v0617.py`, `docs/releases/v0.6.17.md`.
- Canonical solutions and scientific identity: `workflow/config.py`,
  `workflow/solution_schema.py`, `workflow/solution_catalog.py`,
  `workflow/solution_planner.py`, `workflow/solution_execution.py`,
  `workflow/scientific_identity.py`, `workflow/checkpoint.py`,
  `workflow/pipeline.py`, `workflow/topology.py`, `workflow/system_builder.py`,
  `workflow/reporting.py`, `workflow/md_restart.py`.
- Component parameter storage and chemistry validation:
  `workflow/solution_package.py`, `workflow/molecular_ions.py`,
  `workflow/cosolvent.py`, `workflow/parameter_manifest.py`, plus the
  `tests/test_component_identity_storage_v0617.py`,
  `tests/test_solution_package_publication.py`,
  `tests/test_molecular_ions_v053.py`, and related solution regressions.
- Recovery and resume hardening: `workflow/project_lock.py`,
  `workflow/recovery.py`, `workflow/runner.py`, `workflow/transactions.py`,
  `workflow/runtime_state.py`, `workflow/checkpoint.py`, and
  `tests/test_crash_recovery_v0617.py`,
  `tests/test_cpt_resume_hardening_v0616.py`, plus orphan/transaction tests.
- Release evidence: this report and the generated source/Linux archives and checksums.

## Release artifacts

- `dist/AutoGMX-Source-v0.6.17.zip`
- `dist/AutoGMX-Source-v0.6.17.zip.sha256`
- `dist/AutoGMX-Linux-v0.6.17.tar.gz`
- `dist/AutoGMX-Linux-v0.6.17.tar.gz.sha256`

`AUTOGMX_V0617_P0_SOURCE_REPAIR_PASS`

`REAL_WINDOWS_GROMACS_VERIFICATION = NOT RUN`
