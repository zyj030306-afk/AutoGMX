# Co-solvent preparation staging repair

## Verified change

Public prepare_organic_solvent now runs both import and ACPYPE routes in a
fresh directory per attempt. The existing format, atom-order, single-residue,
name and net-charge checks run there before any result is returned to topology.py.
The output directory is protected by the existing cross-process file lock.

parameter_manifest.json is set to PREPARING/complete=false before generation,
and to FAILED/complete=false when generation, validation or publication fails.
The prior manifest is preserved in the attempt directory for diagnosis.
COMPLETE is committed atomically only after file publication and ITP/GRO
hash checks. Failed attempt directories are retained and never reused by this
preparation path. No user parameter inputs or running MD processes were removed
or controlled.

## Test evidence

Command:

```text
python -m pytest -p no:cacheprovider --basetemp .pytest-staging-regression tests/test_parameter_manifest.py tests/test_solvent_autoparam_v055.py tests/test_solution_parameter_preflight.py tests/test_molecular_ions_v053.py tests/test_molecular_ion_system_v053.py tests/test_chemical_state.py tests/test_acpype_state_binding.py -q
```

Result: 43 passed. New tests exercise failed rerun after success, fresh staging
on retry, rejected generated charge, publication interruption, and successful
manifest completion. ACPYPE output is simulated.

## Limits / remaining work

- This is a co-solvent preparation repair, not a completed global parameter cache.
- File replacements are individually atomic; the package marker is committed
  last. A publication interruption may leave mixed files, but the function
  raises and leaves the current manifest incomplete. External consumers must
  not treat file existence as cache validity.
- Graph identity, explicit atom mapping, SelectedMolecularState completeness,
  tool-version cache keys, and source-policy compatibility are still pending.
  Manifest chemical_identity_status is explicitly NOT_VERIFIED.
- Independent ligand/structure/molecular-ion generation paths have not been
  migrated to this staging protocol.
- No real AmberTools/ACPYPE/WSL/GROMACS scientific end-to-end run was performed.
- Existing release archives predate this source change and were not rebuilt.
