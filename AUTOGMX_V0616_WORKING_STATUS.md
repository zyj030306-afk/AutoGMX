# AutoGMX v0.6.16 working status

Updated 2026-09-16 (Windows host, Python 3.14).

## COMPLETED

- Audited the solution schema, planner, topology collection, execution compiler,
  checkpoint identity, and system-builder handoff.
- Multi-component Methanol + NH4Cl execution is implemented: Methanol and NH4+
  are inserted before solvation, Cl- is handled by `genion`, and the final
  `grompp` is fail-closed.
- Focused regression: 58 solution-chain tests passed.
- v0.6.15 Safe Stop/release regression: 40 tests passed.
- Open Babel CLI was resolved and version evidence was captured (`3.1.1`).
- Fixed a crash-recovery false positive: topology recovery now treats every
  `solution_topologies` molecule row as a dynamic insertion row, matching the
  existing single-component compatibility behavior without weakening scientific
  file comparison.
- Added regression coverage for the multi-component recovery comparator.
- Hardened checkpoint and resume-report JSON writes with flush/fsync plus atomic
  replacement, and fixed timeout handling so streaming commands retain partial
  stdout before the process is killed.
- Recovery/runner/topology regression set: 38 passed.
- Complete catalog-solvent compiler regression: 18 passed; multi-solvent
  Methanol + Ethanol + DMSO + NH4Cl builder regression: 16 passed.
- Added crash-recovery classification and pipeline gate: metadata-only orphan
  differences may be adopted; scientific or unresolved differences remain
  blocked. Recovery evidence is written atomically without rewriting production
  topology outputs.
- Crash-recovery/resume/project-lock/builder integration: 47 passed.
- Crash-recovery classifier and pipeline gate added; latest combined recovery
  regression: 45 passed; changed modules compile successfully.
- CPT/resume semantic gate added: checkpoint continuation requires selected
  GROMACS `dump -cp` validation; corrupt/unvalidated CPTs block and completed
  stages take precedence.
- Version identity synchronized to 0.6.16 and source archive built:
  `dist/AutoGMX-Source-v0.6.16.zip` (SHA-256
  `770b7ac55e740b30a9c2427b9b1a9a00097a36d27826bc021dfc5e57fe4e8181`).
- Fresh extracted v0.6.16 archive regression: 14 passed.

## CURRENT

- Focused all-solvent + NH4Cl and crash-recovery implementation is green;
  broader full-suite rerun remains pending.
- v0.6.16 source packaging is now complete; historical v0.6.15 binary artifacts
  remain unchanged.

## FAILED

- A prior full-suite attempt reported one failure before interruption; the
  isolated runner timeout-output failure was hardened with a bounded Windows
  startup drain and the targeted regression is green; the full-suite count
  remains unavailable.

## NOT RUN

- Real GROMACS (`gmx`/`mdrun`) system build, `grompp`, and short `mdrun`: executable unavailable.
- ACPYPE, AmberTools (`antechamber`/`sqm`), and xTB: executables unavailable.
- Real Windows process-control integration: no live GROMACS process was available.

## REMAINING

- Re-run the full suite to completion and classify the observed failure.
- Run a real cross-process parent-crash/GROMACS checkpoint continuation when
  GROMACS is installed.
- Validate semantic CPT readability with `gmx check`/`gmx dump` when available.
- Fresh extracted-archive verification is recorded above; repeat it after any
  subsequent source changes.

## Final gate

The source-level release is complete. Because real external programs are
unavailable, the truthful overall state remains
`AUTOGMX_V0616_REAL_ENV_VERIFICATION_PENDING`.
