# Portable HPC Execution Architecture v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harden the AutoGMX v0.6.17 Portable Linux/HPC bundle with a typed scientific-to-scheduler execution architecture while preserving the existing project schema, Windows workflow, P450/MCPB semantics, and checkpoint/resume authority.

**Architecture:** Keep `project.yaml` as `ScientificDefinition`, resolve it with an execution-only deployment profile into `ExecutionPlan` and scheduler-independent `JobSpec`, then dispatch through one authoritative `SchedulerBackend` interface implemented by `LocalBackend` and `SlurmBackend`. Persist one immutable effective execution snapshot and sanitized runtime provenance; never introduce a second workflow engine or scheduler/checkpoint state machine.

**Tech Stack:** Python 3.10+, existing PyYAML/PySide6/runtime modules, standard-library dataclasses, pathlib, hashlib, subprocess, tarfile, JSON/YAML, POSIX shell templates, pytest.

## Global Constraints

- Preserve the complete existing `project.yaml` schema and Windows local workflow.
- Keep scientific identity in `project.yaml` and existing AutoGMX identity/checkpoint modules.
- Keep one authoritative pre-Python bootstrap source and one post-Python deployment profile source.
- Do not add Nextflow, Snakemake, Parsl, TES, RO-Crate, BioCompute, CWL, REST, Kubernetes, PBS, or a second workflow engine dependency.
- `scheduler=slurm` must fail closed when Slurm is unavailable; only `scheduler=auto` may fall back to local.
- Bundle launchers may never call bare `gmx mdrun`; compute nodes run an AutoGMX worker that owns workflow stages/checkpoints.
- `--check` is side-effect-free; `--dry-run` renders a real JobSpec/backend preview without submission or MD.
- Job IDs, active job ownership, checkpoint/resume, and workflow completion remain authoritative in AutoGMX runtime metadata.
- Preserve P450/heme identity and MCPB force-field mismatch blocking.
- Do not install packages or mutate user checkpoints, logs, trajectories, topology, or completed outputs.
- Real Linux/GROMACS/Slurm/MCPB smoke tests are reported `NOT RUN` when unavailable.

## File Map

- Create `server/execution.py`: typed resource, plan, job, submission, status, and backend contracts; Local/Slurm implementations and parsers.
- Create `server/resources.py`: frozen/PyInstaller-safe resource locator shared by exporter/templates.
- Modify `server/portable_bundle.py`: deployment profile migration, execution-plan/job-spec construction, integrity domains, snapshot/provenance files, and capability metadata.
- Modify `server/bundle_templates/bundle_runner.py` and `bundle_verify.py`: side-effect-free checks, dry-run rendering, authoritative backend dispatch, capability gates, and snapshot handling.
- Modify `server/bundle_templates/server_bootstrap.sh` and generated profile schema: one bootstrap source, deterministic module initialization, no implicit `LD_LIBRARY_PATH` mutation.
- Modify `server/autogmx-server`, `server/run_autogmx.sh`, and add `server/worker.py` if needed: submit-node/compute-node ownership with an AutoGMX worker entrypoint.
- Modify `workflow/runtime_state.py`/`workflow/project_lock.py` only where execution-instance/job metadata can be integrated without changing existing checkpoint semantics.
- Modify `app/gui/linux_export_dialog.py`: account, qos, constraint, memory, walltime, GPU style, and profile round-trip fields.
- Add focused tests under `tests/test_execution_models_v0617.py`, `tests/test_scheduler_backends_v0617.py`, `tests/test_portable_architecture_v0617.py`, and extend existing portable/P450/runtime suites.
- Add `docs/reports/FINAL_ARCHITECTURE.md`, root-cause table, modified-file table, and final test report.

### Task 1: Typed execution models and pure normalization

**Files:** create `server/execution.py`, create `tests/test_execution_models_v0617.py`.

- [ ] Define immutable `ResourceRequest`, `SchedulerRequest`, `JobSpec`, `ExecutionPlan`, `SubmissionResult`, `SchedulerStatus`, `CancelResult`, and `SchedulerBackend` protocol/base class.
- [ ] Normalize memory (`16G` -> `16384` MB) and walltime (`24:00:00` -> `86400` seconds); validate positive nodes/ranks/threads and non-negative GPUs.
- [ ] Serialize/deserialize deterministic JSON-safe dictionaries with no scientific identity fields.
- [ ] Add failing-then-passing tests for validation, normalization, stable digest, and scheduler-independent command/resource semantics.
- [ ] Run `python -m pytest -q tests/test_execution_models_v0617.py` and `python -m compileall -q server`.

### Task 2: Local and Slurm backend contracts

**Files:** modify `server/execution.py`, create `tests/test_scheduler_backends_v0617.py`.

- [ ] Implement `LocalBackend.validate_environment/render/submit/status/cancel` using the AutoGMX worker command and the same JobSpec interface.
- [ ] Implement `SlurmBackend.validate_environment/render/submit/status/cancel` with argument lists only, command timeout/captured stdout/stderr/return code, structured resource mapping, and configurable safe GPU style (`gres` default, `gpus`, or `custom` allow-listed arguments).
- [ ] Parse `sbatch --parsable` values (`12345`, `12345;cluster`) and ordinary `Submitted batch job 12345`; malformed success is `AMBIGUOUS` and is never retried.
- [ ] Map Slurm states to `PENDING`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED`, `TIMEOUT`, `PREEMPTED`, `UNKNOWN`; never map unknown to failed.
- [ ] Add fake-command tests for render, submit, status, cancel, missing tools, command timeout, all states, and explicit-slurm/no-fallback behavior.
- [ ] Run focused scheduler tests and compile.

### Task 3: Authoritative runtime identity, snapshot, and provenance

**Files:** modify `server/portable_bundle.py`, `server/bundle_templates/bundle_runner.py`, `server/bundle_templates/bundle_verify.py`, create tests.

- [ ] Add `execution_instance_id` creation for each new local/HPC run and use existing project lock/runtime metadata to prevent duplicate active submissions.
- [ ] Create immutable `effective_execution.json` after local start or successful Slurm submit; include resolved resources, executable versions/paths, bootstrap/profile digests, JobSpec, execution-plan digest, submission time, and canonical job ID.
- [ ] Add atomic write/read/compatibility helpers; profile edits write override provenance and never mutate old snapshots.
- [ ] Sanitize `runtime_environment.json` to bounded, secret-free fields and link it to the execution instance/snapshot.
- [ ] Add tests for frozen snapshot, profile override, duplicate submit race, ambiguous submit, atomic writes, and no secret leakage.

### Task 4: Bootstrap/profile split-brain removal and resource lookup

**Files:** modify profile/template/exporter; create `server/resources.py` and tests.

- [ ] Define a single `bootstrap` section/file for pre-Python module initialization, conda activation, environment scripts, and PATH preparation; remove duplicate module/bootstrap fields from post-Python profile while retaining a compatibility migration for old bundles.
- [ ] Preserve command order exactly; support discoverable Lmod/Environment Modules initialization with explicit diagnostics and no package installation or automatic `LD_LIBRARY_PATH` modification.
- [ ] Centralize source/frozen/PyInstaller resource lookup using `sys._MEIPASS`/explicit resource roots; add frozen mock tests.
- [ ] Ensure generated shell files are LF and executable, and all path access stays confined to bundle root.
- [ ] Run bootstrap/resource focused tests and compile.

### Task 5: Side-effect-free check, real dry-run, and capability/dependency gates

**Files:** modify bundle templates/exporter/server worker entrypoint; create tests.

- [ ] Make `--check` verify integrity, portability, executable versions/help, conditional dependencies, capabilities, and scheduler availability without formal execution instance creation, checkpoint mutation, stage completion, production topology, or submission.
- [ ] Make `--dry-run` print scheduler, resolved resources, serialized JobSpec, Slurm script/command preview, working directory, and AutoGMX worker command without `sbatch`, `prepare`, `run`, or `gmx mdrun`.
- [ ] Add target capability query and semantic compatibility checks: missing required capability blocks; newer AutoGMX passes when capability is present; protein-only MCPB is `NOT_APPLICABLE`.
- [ ] Ensure GROMACS detection performs real `--version`; MCPB detection performs real `MCPB.py -h`; module failures explain initialization order.
- [ ] Add tests for scientific tamper, launcher tamper, profile override, path list/nested/directory portability, capability/version rules, and check side effects.

### Task 6: Login/compute ownership and checkpoint/scheduler reconciliation

**Files:** modify `server/autogmx-server`, `server/run_autogmx.sh`, `server/slurm/autogmx.slurm`, runtime integration; create tests.

- [ ] Make submit node perform preflight, plan, and `SlurmBackend.submit` only; make compute node invoke `autogmx-server worker` with execution ID/stage and let existing workflow call GROMACS.
- [ ] Prevent direct login-node production execution and prevent bundle scripts from embedding a duplicate scientific workflow.
- [ ] Query authoritative runtime state before submit: active job means no resubmit, completed workflow means no rerun, valid CPT resumes, invalid CPT blocks.
- [ ] Reconcile scheduler `COMPLETED` with expected AutoGMX outputs/checkpoints before declaring workflow complete; handle stale/unknown scheduler states fail closed.
- [ ] Add fake integration tests for login safety, duplicate submissions, completed-vs-workflow-incomplete, cancellation, resume, and stale state.

### Task 7: Integrity domains, path portability, and GUI profile fields

**Files:** modify exporter/GUI/manifest; create tests.

- [ ] Classify scientific payload and launcher as immutable; allow deployment profile changes only with explicit override provenance; retain archive traversal/symlink/tar mode protections.
- [ ] Make list/nested/directory input digests deterministic and path-free; preserve duplicate-basename collision safety and input content tamper detection.
- [ ] Add GUI account, qos, constraint, memory, walltime, and GPU resource style fields with profile load/save/reload round-trip; verify fields do not enter scientific projection.
- [ ] Preserve and test P450/heme/MCPB identity and force-field mismatch blocking across export/load/JobSpec/execution.

### Task 8: Documentation, release, and phase-gated verification

**Files:** create `docs/reports/FINAL_ARCHITECTURE.md`, modify release/server docs, add tests/smoke report.

- [ ] Document layer diagram, root-cause table (fake Slurm, ignored resources, split-brain config, checksum boundary, side-effect check, capability gate, module detection, path portability, PyInstaller, round-trip, scheduler ownership), modified files, and test status.
- [ ] Run `python -m compileall -q app workflow server md_workflow.py` after every phase.
- [ ] Run focused models/backend/runtime/P450/GUI/archive tests; then full `pytest -q` with passed/failed/skipped/xfailed/not-run counts.
- [ ] Run mock Linux shell harness (`run.sh --check`, `--dry-run`, `status.sh`, `resume.sh`) and archive safety checks.
- [ ] If real Slurm/GROMACS/MCPB is unavailable, record `NOT RUN`; never relabel it as PASS.
- [ ] Rebuild and reopen source/Linux archives, record SHA256, and ensure the final package contains the new architecture docs and code.

