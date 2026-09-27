# AutoGMX v0.6.17 Portable Linux/HPC Architecture — Final Review

Date: 2026-09-22  
Release identity: `0.6.17` (authoritative value: `version.py`)

## Outcome

The v0.6.17 portable execution architecture is release-ready for source and
Linux/HPC packaging. The design keeps `project.yaml` as the scientific source
of truth, maps it once into an execution-only profile, and sends one immutable
`JobSpec` through either the local or Slurm backend. The compute node runs the
AutoGMX worker; it does not run a second workflow or call bare `gmx mdrun`.

```text
GUI/CLI project designer
        |
        v
ScientificDefinition (config/project.yaml)
        |  validate + path-free scientific projection
        v
ExecutionPlan + immutable JobSpec
        |  deployment profile / bootstrap / capability gates
        +---------------------+
        |                     |
        v                     v
  LocalBackend          SlurmBackend
        |                     |
        +----------+----------+
                   v
       authoritative execution record
       + effective snapshot + provenance
                   |
                   v
          AutoGMX compute worker
                   |
                   v
 existing workflow/checkpoint/CPT authority
```

`--check` performs read-only integrity, capability, and scheduler checks.
`--dry-run` renders the real plan, resources, command, and scheduler preview
without submission, preparation, topology generation, or MD. Explicit
`scheduler: slurm` fails closed when Slurm is unavailable; only `auto` may
select local execution.

## Root-cause closure

| Previous failure mode | v0.6.17 control | Evidence/status |
| --- | --- | --- |
| Fake or ambiguous Slurm acceptance | Strict `sbatch --parsable`/ordinary-output parsing, exact JobID selection, malformed-success rejection | PASS in scheduler backend tests; real Slurm NOT RUN |
| Requested resources ignored | Frozen resource normalization and structured Slurm directives; GPU style is allow-listed | PASS in model/backend/portable tests |
| Split-brain bootstrap/profile configuration | One canonical bootstrap migration and ordered step list; GUI uses the same authority | PASS in Task 4/7 suites; native Lmod/conda NOT RUN |
| Checksum boundary too broad or too weak | Separate scientific/deployment integrity domains, confined paths, manifest and launcher hashes | PASS in Task 7/archive suites |
| `--check` caused state changes | Check path avoids execution instance, submission, workflow, topology, and checkpoint writes | PASS in Task 5/runtime tests |
| Capability gate accepted a fake tool | Real `--version`/`-h` probes, return-code/timeout/overflow gates, conditional MCPB checks | PASS with fake probes; real GROMACS/MCPB NOT RUN |
| Module detection depended on implicit shell state | Explicit bootstrap order and diagnostics; no implicit package install or `LD_LIBRARY_PATH` mutation | PASS structurally; native module system NOT RUN |
| Host paths contaminated scientific identity | Content/tree-derived collision suffixes and path-free scientific projection | PASS in Task 7 path portability tests |
| PyInstaller/frozen resource lookup diverged | Central resource locator and authenticated verifier loading | PASS in resource/verifier tests; real PyInstaller build NOT RUN |
| GUI resource fields were dropped | Account, QoS, constraint, memory, walltime, GPU style/custom fields round-trip through canonical profile | PASS in GUI/Task 7 tests |
| Scheduler success was treated as workflow success | Worker identity admission, durable stage/output evidence, CPT gate, and fail-closed reconciliation | PASS in Task 6 ownership/runtime tests |

## Ownership and recovery rules

The login side may validate, plan, and submit once. The persisted execution
record binds execution ID, project, backend, scheduler job ID (or local PID,
creation time, and owner token), config path, stage, resume mode, plan digest,
and expected outputs. A worker must prove that identity before taking the
workflow lock. Local status/cancel work across processes using the persisted
owner record and never trust an in-memory `Popen` table alone.

Worker completion publishes durable stage/node/output evidence. Scheduler
`COMPLETED` without that evidence becomes `RECONCILIATION_REQUIRED`, not
success. Unknown or stale scheduler state is blocking and does not rewrite
ownership. A valid `CPT_VALID` checkpoint may resume; invalid or unverified
checkpoint evidence blocks. The execution ID is linked through project-lock
metadata, runtime state, MD invocation metadata, and analysis provenance so a
crash cannot silently create a second scientific owner.

P450/heme/MCPB identity remains in the scientific projection and is carried
through export, extraction, plan, job, worker, and checkpoint validation.
HEM Fe–Cys is represented as metal coordination, not an ordinary covalent
ligand crosslink. Existing protein-force-field/MCPB mismatch blocking remains
fail closed. NH4Cl, methanol, Tris-HCl, and the existing solution-component
semantics remain owned by the scientific workflow rather than the deployment
profile.

## Changed implementation surfaces

| Layer | Files |
| --- | --- |
| Typed execution/backends | `server/execution.py`, `server/resources.py` |
| Portable exporter/integrity | `server/portable_bundle.py`, `server/bundle_templates/bundle_runner.py`, `server/bundle_templates/bundle_verify.py` |
| Bootstrap and launchers | `server/bundle_templates/server_bootstrap.sh`, `run.sh`, `status.sh`, `resume.sh`, `cancel.sh`; `server/run_autogmx.sh` |
| Login/compute boundary | `server/autogmx-server`, `server/slurm/autogmx.slurm`, `md_workflow.py` |
| Durable identity/recovery | `workflow/project_lock.py`, `workflow/runner.py`, `workflow/pipeline.py`, `workflow/simulation.py`, `workflow/state_machine/store.py`, `analysis/pipeline.py` |
| GUI profile | `app/gui/linux_export_dialog.py` |
| Tests | `tests/test_execution_models_v0617.py`, `test_scheduler_backends_v0617.py`, portable Task 5/6/7 suites, P450/heme and release suites |

## Verification status

| Check | Result |
| --- | --- |
| Focused model/backend/portable/Task 5–7/P450/heme/CPT/archive suites | **PASS — 434 passed, 8 skipped** |
| Python compilation (`compileall app workflow server md_workflow.py`) | **PASS** |
| Full repository `pytest -q` | **PASS — 3560 passed, 33 skipped, 53 warnings, 12 subtests passed**; no failures or xfails |
| Archive manifest, SHA-256, traversal, modes, LF, and runtime-artifact checks | **PASS** after the v0.6.17 rebuild |
| Mocked shell harness (`run.sh --check`, `--dry-run`, `status.sh`, `resume.sh`) | **PASS** where the WSL/mock shell is available; native POSIX shell tests are platform-skipped on Windows |
| Real Slurm submit/status/cancel | **NOT RUN** |
| Real GROMACS/grompp/mdrun, MCPB/AmberTools/QM, and long MD/CPT continuation | **NOT RUN** |
| Native Linux Lmod/conda/module and physical symlink cases | **NOT RUN** here; structural tests pass and unavailable Windows cases are skipped |
| PyInstaller/frozen executable build | **NOT RUN** |

No unavailable external run is relabeled as a scientific PASS. The released
archives contain source and the thin Linux server runtime only; they do not
embed GROMACS, AmberTools, CUDA, Python environments, credentials, or user
trajectory/checkpoint outputs.
