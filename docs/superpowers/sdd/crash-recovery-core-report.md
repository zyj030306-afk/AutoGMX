# AutoGMX v0.6.16 crash-recovery core report

## Scope

This change implements a focused, fail-closed classifier for orphaned topology
trees. It does not claim or perform real GROMACS execution, CPT continuation,
or Windows parent-crash process adoption.

## Implementation

- Added `workflow/crash_recovery.py`.
  - `classify_topology_recovery(...)` is side-effect free.
  - It returns exactly one of `METADATA_ONLY`, `SCIENTIFIC_DIFFERENCE`, or
    `UNRESOLVED`.
  - Only `METADATA_ONLY` has `recoverable=True`.
  - It canonicalizes run-local path roots and removes narrowly enumerated
    runtime/presentation fields while retaining molecule identities, solvent
    amounts/counts, ion counts, charges, dependency names, and all other
    scientific metadata.
  - Missing/unsafe dependencies, malformed collections, unsupported values,
    and comparison errors are `UNRESOLVED`, never recoverable.
  - `write_topology_recovery_report(...)` publishes JSON through the existing
    flushed/fsynced same-directory atomic writer. It refuses destinations
    inside either compared topology tree.
- Integrated the classifier into `workflow/pipeline.py`.
  - Existing artifact canonicalizers remain the authority for TOP/ITP/PRM/GRO
    content and the local dependency graph.
  - The topology adoption gate now writes
    `reports/topology_recovery_classification.json` before deciding.
  - `SCIENTIFIC_DIFFERENCE` retains the detailed per-artifact diff and blocks.
  - `UNRESOLVED` writes evidence and blocks.
  - Only `METADATA_ONLY` reaches checkpoint adoption.
  - Existing production topology files are never rewritten by classification
    or reporting.
- Hardened topology metadata loading so a non-mapping payload or invalid
  dependency entry becomes a controlled validation failure.
- Changed the detailed topology diff writer to use the established atomic JSON
  writer.

## Project-lock audit

`workflow/project_lock.py` was reviewed and not changed. Its owner check binds
PID, process creation time, and resolved project root; therefore a recycled PID
alone cannot be adopted. Missing or malformed owner metadata raises
`ProjectBusyError`, which is fail-closed. The focused lock regression suite
remained green.

## Regression coverage

Added `tests/test_crash_recovery_v0616.py` covering:

1. A Methanol + NH4+/Cl- multi-component topology with only runtime metadata,
   label, schema, and staging-root differences is `METADATA_ONLY` and
   recoverable.
2. A changed Methanol molecule count is `SCIENTIFIC_DIFFERENCE` and blocked.
3. Non-mapping, incomplete, or malformed metadata is `UNRESOLVED` and blocked.
4. Classification does not create either topology tree, atomic report
   publication leaves no temporary file, and report publication inside the
   production topology tree is rejected.

Commands and results:

```text
python -m py_compile workflow/crash_recovery.py workflow/pipeline.py tests/test_crash_recovery_v0616.py
PASS

python -m pytest -q tests/test_crash_recovery_v0616.py tests/test_resume_recovery_v0571.py --basetemp=.pytest-crash-core-full
24 passed

python -m pytest -q tests/test_console_project_lock_v0610.py --basetemp=.pytest-crash-lock-audit
5 passed

python -m pytest -q tests/test_solution_multi_component_builder_v5.py --basetemp=.pytest-crash-multicomponent
16 passed
```

Pytest emitted only the pre-existing Windows cache-directory warning. Test
basetemp directories were distinct, and no production scientific output was
deleted or overwritten.

## Remaining verification boundary

No real GROMACS executable was available or invoked. Cross-process parent crash
to live `mdrun` orphan adoption, CPT semantic validation, and real continuation
remain separate verification work and must not be represented as passing based
on this unit/integration evidence.
