# AutoGMX v0.6.16 CPT / resume hardening report

Date: 2026-09-17

## Result

Source-level checkpoint recovery now has an explicit fail-closed decision
boundary.  A `.cpt` file's existence, size, and readability are no longer
sufficient to authorize crash continuation.  Interrupted stages require a
successful `gmx dump -cp <checkpoint>` using the selected GROMACS executable.

Real GROMACS status:

`CPT_GROMACS_VALIDATION = NOT RUN`

No `gmx`, `gmx_mpi`, or `mdrun` executable was available on this host.  No
real-GROMACS pass is claimed.

## Audit findings

- `workflow/simulation.py::_mdrun_command()` previously appended `-cpi` and
  `-append` whenever `checkpoint.is_file()` was true.
- `run_simulations()` previously adopted an existing TPR when any same-stage
  CPT existed, before proving that GROMACS could parse that CPT.
- `workflow/checkpoint_verifier.py` verifies post-exit filesystem capture for
  Safe Stop.  Its optional dump was diagnostic and a failed dump did not make
  the file invalid.  The new resume gate is intentionally separate: physical
  capture evidence is not semantic authorization to launch continuation.
- Completed-stage adoption already runs before partial-stage continuation.
  That ordering is retained, so a completed stage is not resumed merely
  because a leftover CPT exists.
- `CommandRunner` command checkpoints remain output-fingerprint records.  They
  do not bypass the new GROMACS CPT gate in the simulation recovery path.

## Implemented decision matrix

| Evidence | Decision |
| --- | --- |
| Completed-stage evidence and QC pass | `ADOPT_COMPLETED_STAGE` |
| Stage incomplete, scientific identity unchanged, `gmx dump -cp` succeeds | `MD_CHECKPOINT_RECOVERABLE` |
| No stage outputs and no CPT | `RESTART_CURRENT_STAGE_FROM_BEGINNING` |
| CPT corrupt or GROMACS rejects it | `BLOCK_RECOVERY` |
| CPT exists but GROMACS is unavailable | `BLOCK_RECOVERY`, validation recorded as NOT RUN |
| Partial outputs exist without a valid CPT | `BLOCK_RECOVERY` |
| Scientific identity differs | `BLOCK_RECOVERY` |

The decision function is pure and performs no writes, deletions, truncation,
or normalization of `.tpr`, `.cpt`, `.xtc`, `.trr`, `.edr`, `.log`, or `.gro`
files.

## Command preservation

Continuation is constructed from the already selected runtime command.  The
existing `-deffnm`, MPI/OpenMP, pinning, checkpoint interval, GPU task flags,
GPU id, and time-limit arguments remain unchanged; only `-cpi <name>` and
`-append` are added.  Re-applying the helper is idempotent, and conflicting or
duplicate continuation flags are rejected rather than rewritten.

## Files

- `workflow/md_resume.py`: semantic validation evidence, pure recovery
  classifier, and idempotent continuation command builder.
- `workflow/simulation.py`: GROMACS validation gate before TPR/CPT adoption and
  before interrupted-stage continuation.
- `tests/test_cpt_resume_hardening_v0616.py`: corrupt/NOT-RUN CPT blocking,
  completed-stage precedence, clean current-stage restart, runtime-option
  preservation, and no-duplicate-resume regressions.

## Verification

```text
python -m py_compile workflow/md_resume.py workflow/simulation.py
PASS

python -m pytest -q \
  tests/test_cpt_resume_hardening_v0616.py \
  tests/test_windows_safe_stop_v0615_simulation.py \
  tests/test_resource_control_v0517.py \
  tests/test_resume_recovery_v0571.py
42 passed
```

The pytest cache provider emitted a pre-existing Windows cache-directory
warning; it did not affect test results.

## Remaining real-environment gate

A real GROMACS installation is still required to run a short NVT, terminate
the AutoGMX parent at OS level, validate the produced CPT with the same
GROMACS build, and prove `mdrun -cpi ... -append` advances the trajectory.
Until then, the honest status remains
`REAL_WINDOWS_MDRUN_CRASH_RECOVERY_NOT_RUN`.
