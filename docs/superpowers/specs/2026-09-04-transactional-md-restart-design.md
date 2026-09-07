# Transactional Production-MD Restart Design

**Date:** 2026-09-04  
**Target:** AutoGMX after v0.6.08  
**Status:** User-approved design

## 1. Problem

AutoGMX can currently resume a GROMACS run from a valid checkpoint and can ask a running workflow to stop safely. It does not provide an explicit way to abandon a production-MD attempt, edit parameters, and start a scientifically consistent new attempt.

This is especially visible when a first production attempt fails before GROMACS writes `md.cpt`: partial files such as `md.xtc`, `md.edr`, and `md.log` exist, but the existing non-destructive resume guard correctly refuses to overwrite them. The user then has no supported GUI path to preserve or remove the failed attempt and restart from the last valid upstream stage.

## 2. Goals

- Add an explicit `结束本次 MD／重新设置参数` action beside the current resume and safe-stop actions.
- Make the action available while production MD is running, safely paused, failed, or abnormally interrupted with partial output.
- Let the user choose safe stop or immediate forced stop when a process is still running.
- Let the user choose timestamped archival or permanent deletion of superseded results on every restart.
- Reopen editable parameters, compare the normalized old and new configuration, and preview the exact reuse/rebuild plan before modifying the project.
- Reuse valid upstream work when its effective inputs have not changed; rebuild from the earliest affected stage when they have.
- Handle the `0 ps`, no-`md.cpt`, partial-output failure safely.
- Prevent old production trajectories, analyses, and reports from being mistaken for results of the new attempt.
- Keep every restart auditable and recoverable if AutoGMX or Windows stops mid-operation.

## 3. Non-goals

- This feature is not a shortcut for silently changing the molecular system, force field, topology, protonation, box, solvent, or ion composition while retaining incompatible downstream results.
- It does not weaken normal checkpoint continuation rules or allow GROMACS output to be appended without a valid matching checkpoint.
- It does not kill unrelated GROMACS or Python processes.
- It does not treat the mere existence of a file as evidence that a stage is reusable.

## 4. User Experience

### 4.1 Entry point and availability

Add a dedicated button to the run page beside `从断点继续` and `安全停止并保留断点`:

`结束本次 MD／重新设置参数`

The button is enabled for a project whose production MD is:

- running;
- safely paused;
- failed;
- abnormally interrupted; or
- blocked from resume by partial outputs without a usable checkpoint.

The action remains distinct from safe pause/resume. A normal pause keeps the current attempt resumable; a restart explicitly supersedes that attempt.

### 4.2 Stop choice

If the workflow still owns a running process, the first dialog offers:

1. **安全停止** — use the existing control-file and Ctrl-Break/SIGINT path so GROMACS can write a checkpoint. If it times out, offer `继续等待` or `强制结束`.
2. **立即强制结束** — terminate only the process tree owned by the current AutoGMX project, with a warning that the tail of the output may be incomplete.
3. **取消** — leave the attempt untouched.

For paused or failed attempts, this dialog is skipped because no live process needs stopping.

### 4.3 Old-result choice

After the process is stopped, offer:

- **归档旧结果** — preserve the superseded production attempt and dependent outputs in a timestamped project-local archive.
- **永久删除** — show the confined paths, file count, and total size, then require a second explicit confirmation.
- **取消** — retain the stopped state and leave all result files unchanged.

No file is moved or deleted while the user is only viewing or editing the restart plan.

### 4.4 Parameter editing and preview

Return to the parameter page with the current values populated. The page shows that it is preparing a new attempt and that the previous attempt is stopped.

When the user requests the restart:

1. validate the proposed configuration;
2. normalize units and value types;
3. compare the proposed configuration with the stored baseline of the superseded attempt;
4. validate the completion markers and exact stage inputs/outputs proposed for reuse;
5. display a plan listing:
   - changed effective parameters;
   - reusable stages;
   - stages that must be rebuilt;
   - the reason for each decision;
   - files to archive or delete; and
   - the stage from which execution will begin;
6. require confirmation before committing the restart.

Equivalent values such as `100 ns` and `100000 ps` compare equal. Cancelling the parameter editor or plan leaves the stopped attempt and files unchanged.

### 4.5 Progress display

After commit, the run page displays:

- a monotonically increasing production attempt number;
- the new attempt's effective parameters;
- the earliest stage being rebuilt; and
- the preserved archive path when archival was selected.

## 5. Reuse and Invalidation Policy

The planner uses the earliest affected stage. Every later dependent stage is rebuilt. A completed stage is reused only when its marker, stage-specific input fingerprints, and required output fingerprints remain valid.

| Effective change | Earliest affected work |
| --- | --- |
| CPU, GPU, CUDA Graphs, concurrency, memory limit, checkpoint interval | No upstream simulation stage; apply to the new run |
| Production duration, production trajectory/energy write interval, production position restraints | Production MD |
| Pressure, NPT duration, pressure-coupling policy, NPT stability gate | NPT |
| Temperature, NVT duration, random seed, heating protocol, equilibration restraints | Heating when enabled, otherwise NVT |
| Time step, constraint policy, hydrogen mass repartitioning | First enabled dynamics stage |
| EM step count or force tolerance | EM |
| Input structure, force field, topology, ligand parameters, protonation, box, solvent, or ion composition | System preparation; never silently handled as an MD-only reset |

Additional rules:

- With no relevant effective change, the planner reuses a valid NPT endpoint and regenerates production inputs before starting MD at time zero.
- A missing, empty, corrupted, or fingerprint-mismatched upstream artifact moves the restart point back to that stage even when the configuration value is unchanged.
- Partial production outputs without `md.cpt` are never adopted or appended. They are included in the selected archive/delete operation.
- Changes that require system preparation produce an explicit plan beginning at the applicable preparation stage. They cannot be mislabeled as a production-only restart.
- Analysis-only setting changes do not rerun simulation, but the new production attempt still invalidates any analysis derived from the superseded trajectory.

## 6. Multiple Replicas

- Configuration changes apply consistently to every active replica affected by that setting.
- Existing replicas may reuse their independently validated upstream endpoints.
- Increasing the replica count preserves valid existing replicas; new replicas begin at the earliest stage needed to create an independent equilibrated endpoint.
- Decreasing the replica count includes removed-replica production results and derived outputs in the archive/delete manifest.
- The restart preview lists its decision per replica rather than hiding partial reuse behind one project-wide status.

## 7. Transaction Model

### 7.1 Restart record

Each operation receives a unique `restart_id` and writes a project-local journal under `.autogmx-control/`. The record moves through explicit states:

`planned -> stopping -> stopped -> staged -> committed -> cleaned`

An error records `failed` plus the last completed state and rollback result. The journal is written atomically using a temporary file and `os.replace`.

The restart record includes:

- restart ID, timestamp, and AutoGMX version;
- requested and actual stop mode;
- safe-stop checkpoint outcome;
- old and proposed normalized configuration snapshots;
- effective parameter differences;
- per-stage and per-replica reuse decisions;
- archive/delete manifest with sizes;
- checkpoint/status markers invalidated;
- original and final paths; and
- final commit, cleanup, or rollback status.

### 7.2 File layout

For archival, move superseded material to:

`restart_archive/<timestamp>_<restart_id>/`

The archive mirrors relevant project-relative paths, including production directories and analysis/report files derived from the old production trajectory. It also contains `restart-plan.json`, `project.before.yaml`, `project.after.yaml`, and the file manifest.

For permanent deletion, first rename the same confined paths into:

`.autogmx-trash/<restart_id>/`

This staging rename is reversible until the new configuration, invalidated state, and attempt metadata are committed. Only then is that restart-specific trash directory recursively deleted.

### 7.3 Path confinement

Every source, archive, trash, and rollback path must be resolved and verified to remain inside the selected project root. Symlink/reparse-point traversal and overlapping source/destination paths are rejected. The deletion path never accepts a caller-provided arbitrary directory.

### 7.4 Commit order

1. Acquire the project restart lock.
2. Reconfirm process ownership and stop state.
3. Build and validate the complete plan without mutation.
4. Persist the pre-change snapshots and journal.
5. Atomically stage old results by rename.
6. Atomically save the new project configuration.
7. Invalidate only affected completion markers and stage statuses.
8. Write the new attempt metadata and committed journal state.
9. Permanently clean restart-specific trash when deletion was selected.
10. Release the lock and enable execution from the planned stage.

If a failure occurs before commit, restore staged paths and the previous configuration/markers. On application startup, an unfinished journal is detected and resolved through the same idempotent recovery routine before resume or restart is enabled.

## 8. Process Safety

- Reuse the existing graceful workflow-stop request for safe stop.
- Forced stop targets only the tracked worker process and descendants belonging to the active project.
- Recheck that the process command/project identity still matches immediately before termination.
- Never search for and kill all `gmx`, `python`, or `mdrun` processes globally.
- Disable start, resume, and a second restart while a restart transaction holds the project lock.

## 9. Analysis and Report Consistency

Production-derived analysis, combined-replica trajectories, VMD session material, big-thesis plots, and generated report links must not remain marked current after their source trajectory is superseded.

The restart planner identifies these outputs through project manifests and checkpoint dependencies. They are included in the archive/delete manifest or explicitly marked stale. Upstream preparation and equilibration diagnostics remain available when their validated inputs were reused.

## 10. Error Handling

- Invalid proposed parameters block plan confirmation without changing project state.
- A failed safe stop leaves the user the explicit choices to wait, force stop, or cancel.
- Failure to stage any file aborts and rolls back all paths already staged.
- Failure to save the new configuration restores the old configuration and staged paths.
- Cleanup failure after commit does not roll back a valid new attempt; it records pending trash cleanup and offers a safe retry.
- An unrecognized or internally inconsistent journal blocks simulation start and offers recovery rather than guessing.

## 11. Implementation Boundaries

Keep restart planning and transaction mechanics outside the GUI. A workflow-level module should expose typed plan/result objects and operations for:

- canonical configuration comparison;
- earliest-stage and per-replica planning;
- confined file-manifest construction;
- stop-state validation;
- transactional archive/delete, invalidation, commit, rollback, and recovery.

The GUI owns dialogs and presentation only. Existing simulation, checkpoint, stage-status, and process-control modules remain the authorities for their respective domains.

## 12. Verification

Automated coverage must include:

- canonical unit/type comparison;
- every parameter-to-stage rule in the policy table;
- identical parameters with valid versus invalid upstream artifacts;
- safe stop, forced stop, safe-stop timeout, and cancellation;
- archive, permanent deletion, and confined-path rejection;
- injected failure at every transaction boundary and idempotent recovery;
- selective checkpoint/status invalidation;
- stale analysis/report invalidation;
- the regression fixture `0 ps + no md.cpt + partial md.xtc/md.edr/md.log`;
- multiple-replica increase, decrease, and mixed reuse;
- GUI enablement, dialog choices, plan rendering, and cancellation;
- compatibility with ordinary checkpoint resume; and
- the full existing test suite.

After a release build passes locally, use the user's M5 project through UU for a real GUI validation. Remote files are archived or deleted only after a fresh, operation-specific confirmation in that session.

## 13. Acceptance Criteria

The feature is complete when a user can open an interrupted M5-like project, choose `结束本次 MD／重新设置参数`, choose a stop and result-retention policy, edit parameters, review the computed reuse/rebuild plan, and start a new scientifically consistent attempt without manually moving files. A no-checkpoint partial production attempt must no longer trap the user, while normal non-destructive resume protections remain intact.
