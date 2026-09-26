# AutoGMX v0.6.15 Windows Safe Stop Design

**Status:** Design approved in conversation; implementation has not started.

**Target:** AutoGMX v0.6.15, preserving v0.6.14 behavior outside the safe-stop path.

**Scope:** Correct Windows local `gmx mdrun` safe stop, checkpoint retention/validation, GUI truthfulness, run/request isolation, multiple production replicas, and explicit project-scoped force stop. Linux/Slurm stop behavior remains platform-specific and must not regress.

## Problem and root cause

The current v0.6.14 path treats a stop request file and a non-zero supervisor exit as evidence of a successful safe stop. `workflow/runner.py` raises a successful-looking `WorkflowCancelled` message after cancellation without requiring signal delivery, mdrun exit, or checkpoint validation. Its timeout path can also call `terminate()`/`kill()` automatically. `workflow/control.py` stores no run generation, request id, or project id, so an old request can be observed by a later run. The GUI uses the presence of a request/exit code to show “safe stopped”. These behaviors can report success while `gmx/mdrun` is still alive or while no usable checkpoint exists.

Python’s Windows contract requires `CREATE_NEW_PROCESS_GROUP` for `CTRL_BREAK_EVENT`; `CREATE_NEW_PROCESS_GROUP` is ignored when combined with `CREATE_NEW_CONSOLE`. Windows console control events are delivered only to a process group sharing the caller’s console. Therefore the implementation must register the actual process identity and make signal delivery an observable backend operation, not a UI assumption.

## Goals

1. Distinguish user intent, signal delivery, process lifetime, checkpoint validity, and workflow outcome.
2. Make `STOPPED_SAFE` impossible until all applicable mdrun processes have exited and their checkpoints pass validation.
3. Make signal failure and bounded safe-stop timeout visible and recoverable.
4. Stop every active replica for the current `run_id`, without affecting unrelated projects.
5. Make force stop an explicit user choice and label it `STOPPED_FORCE`.
6. Preserve normal completion, `-cpt`, `-cpi/-append`, Linux/Slurm behavior, analysis cancellation, and existing project recovery.
7. Produce Windows integration evidence; if real Windows/GROMACS tests cannot run, report that limitation explicitly.

## Non-goals

- Changing GROMACS GPU offload policy or CUDA performance settings.
- Global image/name based process killing such as `taskkill /IM gmx.exe /F`.
- Treating a stop request file as a success record.
- Replacing the project lock or restart transaction system.
- Claiming real Windows process-control success based only on mocked tests.

## Architecture

### Platform control boundary

Create `workflow/process_control.py` with a platform-neutral interface and two implementations:

```python
class ProcessControlBackend:
    def register_process(self, process, *, run_id, project_id, stage,
                         replica, command, cwd, checkpoint_paths): ...
    def request_safe_stop(self, target): ...
    def poll(self, target): ...
    def force_stop(self, target): ...
```

`PosixProcessController` keeps the existing cooperative signal semantics. `WindowsProcessController` owns Windows creation flags, console signal delivery, process identity checks, and project-scoped force termination. GUI and workflow code call this boundary rather than embedding platform-specific calls.

### Windows signal strategy

1. Stoppable commands are created with `CREATE_NEW_PROCESS_GROUP` only; they are never created with `CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP`.
2. The backend records the root PID returned by `Popen`, its creation time, PPID, executable path, command line, process-group root, and descendants.
3. The backend first dispatches `CTRL_BREAK_EVENT` through the registered process group.
4. If the runner cannot share the target console, a short-lived `workflow.windows_signal_helper` process attaches to the target console, ignores the event in the helper, calls `GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, group_id)`, captures the Boolean return and `GetLastError()`, then detaches.
5. A successful API call produces `SIGNAL_SENT`; it does not produce `STOPPED_SAFE`. A failed API call produces `SIGNAL_FAILED` with PID, group id, strategy, exception/Win32 error, executable, command, run id, and replica.
6. `terminate()` and `kill()` are exposed only through the explicit force API. Safe-stop timeout never calls them.

### Process identity and ownership

Each active process record is keyed by `(run_id, replica, stage, pid, creation_time)`. A target is eligible for a signal or force operation only when:

- its `run_id` and `project_id` match the request;
- its PID still exists with the same creation time;
- its current executable/cwd is consistent with the registered project;
- it is either the registered root or a registered descendant;
- its command is the recorded command or a validated mdrun descendant.

Wrapper processes are retained in the record. If a descendant is the actual `gmx/mdrun`, its executable and command line are recorded separately. The backend never searches by executable name alone.

## Request and runtime state

### Stop request schema v2

`<project>/.autogmx-control/workflow.stop.json` is an intent record:

```json
{
  "schema_version": 2,
  "request_id": "uuid",
  "run_id": "uuid",
  "project_id": "sha256-of-resolved-project-root",
  "requested_mode": "SAFE",
  "status": "STOP_REQUESTED",
  "requested_utc": "2026-09-13T00:00:00Z",
  "reason": "用户在 AutoGMX 图形界面点击安全停止"
}
```

The runner accepts a request only when `run_id` and `project_id` match its active generation. Admission of a new run archives or clears stale requests only after acquiring the project lock.

### Runtime state

`<project>/.autogmx-control/runtime.json` contains the active generation, workflow aggregate state, per-process records, signal result, checkpoint observations, and terminal outcome. Writes are atomic and guarded by the project control lock.

Each safe-stop transition is also appended to `<project>/logs/safe_stop.jsonl`. An audit line contains `run_id`, `request_id`, `project_id`, stage, replica, timestamps, PID/executable/command, signal strategy and result, checkpoint path and validation result, exit code, and error details when present.

## State machine

### Per-process states

```text
RUNNING
  -> STOP_REQUESTED
  -> SIGNAL_DISPATCHING
  -> SIGNAL_SENT
  -> CHECKPOINT_PENDING
  -> PROCESS_EXITED
  -> CHECKPOINT_VALID
  -> STOPPED_SAFE
```

Failure or user-action states are:

```text
SIGNAL_FAILED
SAFE_STOP_TIMEOUT
FORCE_STOP_CONFIRM_REQUIRED
FORCE_STOPPING
STOPPED_FORCE
FAILED
```

`SIGNAL_SENT` means only that the OS dispatch operation returned success. `PROCESS_EXITED` means the registered process tree has been re-checked and no active owned target remains. `CHECKPOINT_VALID` requires the checkpoint policy for that stage/replica. `STOPPED_SAFE` is allowed only after both conditions hold.

For preparation or analysis commands with no checkpoint requirement, safe completion requires all owned processes to exit and no active mdrun record. For EM, heating, NVT, NPT, production MD, and QM-MM production stages that declare checkpoint outputs, the checkpoint policy applies.

### Workflow aggregate states

The workflow aggregate remains `STOP_REQUESTED`/`SIGNAL_DISPATCHING` until every active process has a terminal result. It becomes `STOPPED_SAFE` only when every applicable replica is `STOPPED_SAFE`. One `SIGNAL_FAILED`, `SAFE_STOP_TIMEOUT`, or unresolved active replica prevents that result. A force operation produces `STOPPED_FORCE`, never `STOPPED_SAFE`.

## Checkpoint verification

`workflow/checkpoint_verifier.py` provides:

```python
def snapshot(paths) -> dict: ...
def verify(paths, *, process_exited, gmx_executable=None) -> CheckpointVerification: ...
```

The pre-stop snapshot records existence, size, and `mtime_ns`. Post-exit validation requires an existing, non-empty, readable file. When a usable GROMACS executable is available, the verifier runs read-only `gmx dump -cp <checkpoint>` with a bounded timeout and records its return code and output summary. An unchanged mtime is not a failure when the file is valid and the process cooperatively exited. Missing or unreadable checkpoint data produces `CHECKPOINT_INVALID` and prevents `STOPPED_SAFE`.

## Runner and pipeline flow

`workflow/pipeline.py` generates and passes one `run_id` to `CommandRunner`. `workflow/simulation.py` passes stage, replica, and expected checkpoint paths for every `MdrunInvocation`, including concurrently scheduled production replicas.

`workflow/runner.py` polls the request at its existing short intervals, transitions the runtime state, dispatches through `ProcessControlBackend`, and waits only up to the configured safe-stop grace period. The runner drains output while waiting, finalizes process records, verifies checkpoints, and raises `WorkflowCancelled` only with the actual terminal status. It never emits “GROMACS 已收到中断” for `SIGNAL_FAILED`, `SAFE_STOP_TIMEOUT`, or `STOPPED_FORCE`.

## GUI behavior

`app/gui/main_window.py` writes a `SAFE` request without `confirm_force=True`, then polls `runtime.json`. It keeps the stop/retry action reachable while stopping and disables new runs until the owned process tree is resolved.

The process-finished handler uses the runtime aggregate, not a non-zero exit code or file existence heuristic. It shows “已安全停止 · 可继续” only for `STOPPED_SAFE`. For `SIGNAL_FAILED` or `SAFE_STOP_TIMEOUT`, the dialog offers:

- 继续等待;
- 重试安全停止;
- 强制结束当前项目进程树.

The last option requires an explicit destructive confirmation, invokes the registered-process force API, and displays the `STOPPED_FORCE` warning that the newest checkpoint may predate the forced termination.

`app/gui/restart_support.py` remains the GUI ownership gate, but its force path consumes the run registry and creation-time checks instead of relying on an unscoped parent kill.

## Testing strategy

### Unit and focused integration tests

Add tests for:

- request v2 creation, run/project matching, stale request rejection, and atomic status publication;
- all state transitions and illegal success transitions;
- `SIGNAL_FAILED` with exception and Win32 details;
- safe-stop timeout with no `terminate()`/`kill()` call;
- checkpoint before/after snapshots, readable validation, optional dump failure, and unchanged-mtime acceptance;
- process registry ownership and force isolation between Project A and Project B;
- multiple replicas requiring an all-replica aggregate result;
- GUI rendering for safe, failed, timeout, and force outcomes.

### Real Windows integration tests

1. A console child registers a CTRL_BREAK handler, writes a marker, and exits. The official Windows backend must report `SIGNAL_SENT`, the marker must exist, and the child must exit.
2. A short real GROMACS mdrun is stopped after stepping begins. The test verifies process exit, checkpoint readability, `STOPPED_SAFE`, and a follow-up `-cpi/-append` continuation.
3. Wrong PID, detached console, and already-exited targets produce `SIGNAL_FAILED` or `PROCESS_EXITED` without a false success.
4. A child that ignores the signal produces `SAFE_STOP_TIMEOUT` and remains alive until the test explicitly selects force.
5. Two project trees are started; forcing Project A leaves Project B alive.
6. Multiple replicas are stopped and all per-replica records reach safe terminal state.

Tests that require GROMACS are marked and report a clear skip when GROMACS is unavailable. Release notes must state `NOT VERIFIED ON REAL WINDOWS PROCESS CONTROL` unless the Windows signal and real GROMACS tests pass on the target machine.

## Compatibility and release

- Version becomes `0.6.15` in the canonical version sources and release metadata.
- Windows release output: `AutoGMX-Windows-v0.6.15.zip`.
- Linux release output: `AutoGMX-Linux-v0.6.15.tar.gz`.
- Existing v0.6.14 projects can resume; their first v0.6.15 run creates a new request/runtime schema while retaining existing checkpoints.
- Normal completion, Linux/Slurm, analysis stop, project locking, and restart transactions must pass the existing regression suite.

## Known verification boundary

The current environment has no active `gmx`/`mdrun` process to inspect, and no real Windows GROMACS run has yet been performed for v0.6.15. The implementation summary must retain this limitation until the required integration tests are actually executed.
