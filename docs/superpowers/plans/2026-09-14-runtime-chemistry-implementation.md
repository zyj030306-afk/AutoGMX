# Runtime and chemical-state integration

User request: implement the eight previously listed gaps; do not run tests,
compile checks, real chemistry jobs, GUI validation, or packaging in this turn.
Reading code and adding runtime validation logic remain necessary implementation work.

## Interfaces and ordered work

1. Runtime: TaskScope and per-capability registry; stable environment key separate
   from observed runtime versions. Installer serializes on the stable key.
2. GUI: runtime install uses a separate QProcess, no project owner capture;
   can_edit_project differs from can_start_task, and pending preflight reloads
   the saved project before continuation.
3. WSL: long-project launcher persists Linux pid/pgid/starttime/token and outcome
   beside the command; synchronous probes keep their existing captured return path.
4. Source/state: immutable source metadata, explicit hydrogen/electronic-state
   requirements, graph-sensitive fingerprint independent of display name.
5. Molecular graph: explicit graph matching with bounded ambiguity; unknown
   protonation/microstate cannot be inferred from a filename.
6. Routes: metal, covalent, modified residue and open-shell decisions precede
   ordinary GAFF2; unknown capabilities remain blocked.
7. ACPYPE/cache: bind commands to requested state and electronic state; provenance
   records typing and charge models separately. Reject unproven legacy caches.
8. Topology: inspect preprocessed [defaults]/parameter definitions, preserving
   per-molecule nrexcl semantics. Reject positive -maxwarn for production grompp.

## Implementation record

Only code actually connected to a caller may be reported as integrated.
No test result may be claimed for this turn. Remaining integrations, if any,
must be listed explicitly rather than marked complete because classes exist.
