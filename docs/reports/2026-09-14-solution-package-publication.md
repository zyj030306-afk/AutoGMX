# Solution package staging and rollback

## Scope

Both prepare_organic_solvent and prepare_molecular_ion now call the shared
prepare_solution_package helper. Each invokes its original chemical/format
checks in a fresh attempt directory. No graph identity validation is claimed.
Automatic generation remains generic_gaff2, never literature-validated.

Formal charge (configured integer) and topology partial-charge sum are separate
manifest fields. ITP/GRO and optional PRM hashes are recorded.

## Publication

PREPARING/complete=false precedes generation. All old output files are copied
to the attempt directory before publication begins. Files are replaced one at
a time, checked by hash, and the COMPLETE manifest is committed last.
An exception rolls changed files back to their saved copies; newly published
files without previous versions are moved into the diagnostic staging area.
Old PRM files are retired when a new package has no PRM.

Rollback failure is explicitly recorded with rollback_status=FAILED and
rollback_errors; complete stays false. Old manifests are retained only as
diagnostic copies, not reused as the success state for a failed attempt.
There is no recursive cleanup or control of user MD processes.

## Tests

tests/test_solution_package_publication.py covers both routes: successful
publication, failed generation after success, changed-output publication
failure with byte-for-byte restoration, first-publication failure, and failed
rollback diagnostics. Existing co-solvent staging tests remain in place.

## Limits

This is exception rollback, not crash-atomic multi-file publication. A machine
crash can leave PREPARING and partially replaced files; downstream consumers
must not infer readiness from file existence. Startup recovery and universal
manifest enforcement across old cache consumers are still pending.
Standalone ligand/structure generation has not been migrated.
SelectedMolecularState, graph/atom-mapping verification, capability lifecycle,
and full scientific validation remain incomplete. Mock ACPYPE tests do not
establish real AmberTools/WSL/GROMACS validation. Release archives were not rebuilt.
