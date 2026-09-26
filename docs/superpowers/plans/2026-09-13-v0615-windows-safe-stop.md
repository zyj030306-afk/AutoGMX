# AutoGMX v0.6.15 Windows Safe Stop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement a truthful, resumable Windows safe-stop flow for AutoGMX v0.6.15, with project-scoped process control, checkpoint validation, multi-replica aggregation, and paired Windows/Linux release artifacts.

**Architecture:** Add a platform process-control boundary and a runtime-state store. The runner registers every external process, dispatches cooperative signals through a Windows process group/helper or POSIX signal backend, waits within a bounded grace period, validates applicable checkpoints, and publishes a workflow aggregate. The GUI renders that aggregate and only offers force termination after explicit confirmation against the registered project/run process tree.

**Tech Stack:** Python 3, `subprocess`, `ctypes`/Win32 console APIs on Windows, `psutil`, PySide6, pytest, existing GROMACS command-line tools, existing paired ZIP/TAR.GZ packagers.

## Global Constraints

- Target version is `0.6.15`; v0.6.14 projects must remain resumable.
- `STOPPED_SAFE` requires owned process exit and valid checkpoints for every applicable stage/replica.
- Safe-stop timeout never calls `terminate()` or `kill()` automatically.
- Force stop is explicit, project/run scoped, and reported as `STOPPED_FORCE`.
- Windows stoppable commands use `CREATE_NEW_PROCESS_GROUP` without `CREATE_NEW_CONSOLE`.
- Stop requests are bound to `request_id`, `run_id`, and `project_id`.
- Existing Linux/Slurm, analysis cancellation, project locking, restart transactions, `-cpt`, `-cpi`, and `-append` behavior must pass regression tests.
- No global `taskkill /IM gmx.exe /F` or equivalent image-wide kill is allowed.
- Do not touch or signal an unrelated user-run MD process during development or testing.
- The source directory has no `.git`; do not initialize Git, fabricate commits, or claim a commit was made.

---

### Task 1: Add runtime/request state primitives and failing regression tests

**Files:**
- Create: `workflow/runtime_state.py`
- Modify: `workflow/control.py`
- Modify: `workflow/project_lock.py`
- Test: `tests/test_windows_safe_stop_v0615_state.py`
- Test: `tests/test_console_project_lock_v0610.py` (extend existing project-lock coverage)

**Interfaces:**
- Produces `RuntimeStateStore(root, run_id, project_id)`, `ProcessRecord`, `RuntimeSnapshot`, and `aggregate_stop_state(records)`.
- Produces `request_stop(root, *, requested_mode="SAFE", run_id=None, project_id=None, reason="用户从图形界面请求安全停止")` with backward-compatible parsing of old schema files.
- Produces `read_runtime_state(root)` and `append_safe_stop_event(root, event)`.

- [ ] **Step 1: Write request/state tests that fail**

```python
def test_safe_request_contains_generation_identity(tmp_path):
    path = request_stop(tmp_path, run_id="run-a", project_id="project-a")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 2
    assert payload["requested_mode"] == "SAFE"
    assert payload["run_id"] == "run-a"
    assert payload["project_id"] == "project-a"
    assert payload["request_id"]


def test_stale_request_is_not_active_for_new_run(tmp_path):
    request_stop(tmp_path, run_id="old", project_id="project-a")
    assert read_matching_stop_request(tmp_path, run_id="new", project_id="project-a") is None


def test_aggregate_cannot_be_safe_with_one_unresolved_replica():
    assert aggregate_stop_state([
        {"state": "STOPPED_SAFE", "replica": 1},
        {"state": "SAFE_STOP_TIMEOUT", "replica": 2},
    ]) == "SAFE_STOP_TIMEOUT"


def test_status_publication_failure_is_not_silent(tmp_path, monkeypatch):
    store = RuntimeStateStore(tmp_path, "run-a", "project-a")
    monkeypatch.setattr(os, "replace", Mock(side_effect=OSError("disk full")))
    with pytest.raises(RuntimeStateWriteError, match="disk full"):
        store.transition("STOP_REQUESTED")
```

- [ ] **Step 2: Run the focused tests to verify failure**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_state.py -q`

Expected: FAIL because v2 identity, runtime storage, and aggregate functions do not exist.

- [ ] **Step 3: Implement the minimal state store**

Use atomic `*.tmp` plus `os.replace`, `<project>/.autogmx-control/runtime.lock`, UTC ISO timestamps, and append audit events to `<project>/logs/safe_stop.jsonl`. `read_matching_stop_request` must return `None` for a mismatched `run_id` or `project_id`; malformed files must become a structured `INVALID_REQUEST` diagnostic and must not trigger a stop. Implement request lifecycle values `REQUESTED`, `ACKNOWLEDGED`, `COMPLETED`, `FAILED`, and `ARCHIVED`; status publication failures must raise `RuntimeStateWriteError` instead of being silently swallowed.

Extend `project_run_lock` metadata with a generated `run_id` and resolved `project_id`, while accepting old active metadata without those keys for v0.6.14 compatibility. After a new run acquires the project lock, archive any pre-existing request as stale before publishing the new active generation.

- [ ] **Step 4: Run the focused tests to verify they pass**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_state.py tests/test_console_project_lock_v0610.py -q`

Expected: PASS.

- [ ] **Step 5: Run the existing control/project-lock regression tests**

Run: `python -m pytest tests -k "control or project_lock or stop" -q`

Expected: PASS with no change to v0.6.14 legacy request parsing.

---

### Task 2: Implement process registration and platform backends

**Files:**
- Create: `workflow/process_control.py`
- Create: `workflow/windows_signal_helper.py`
- Test: `tests/test_windows_safe_stop_v0615_process_control.py`
- Test: `tests/test_windows_safe_stop_v0614.py` (update only assertions whose old behavior was the bug)

**Interfaces:**
- Consumes `ProcessRecord` from `workflow.runtime_state`.
- Produces `ProcessIdentity`, `SignalResult`, `ForceResult`, `ProcessControlBackend`, `PosixProcessController`, and `WindowsProcessController`.
- `register_process(process, *, run_id, project_id, stage, replica, command, cwd, checkpoint_paths) -> ProcessRecord`.
- `request_safe_stop(record, *, process=None) -> SignalResult` with states `SIGNAL_SENT`, `SIGNAL_FAILED`, or `PROCESS_EXITED`.
- `force_stop(record) -> ForceResult` that validates creation time and project ownership before terminating.

- [ ] **Step 1: Write backend unit tests that fail**

```python
from types import SimpleNamespace


def record_for(process, *, create_time=8.0):
    return ProcessRecord(
        run_id="run-a", project_id="project-a", stage="md", replica=1,
        pid=process.pid, create_time=create_time, ppid=1,
        executable="C:/gromacs/bin/gmx.exe",
        command=("gmx", "mdrun", "-deffnm", "md"), cwd="C:/project/md",
        process_group_id=process.pid, checkpoint_paths=("C:/project/md/md.cpt",),
    )


def test_windows_creation_flags_never_combine_new_console(monkeypatch):
    flags = WindowsProcessController.creation_flags(stoppable=True)
    assert flags & subprocess.CREATE_NEW_PROCESS_GROUP
    assert not (flags & subprocess.CREATE_NEW_CONSOLE)


def test_signal_exception_is_structured(monkeypatch):
    process = SimpleNamespace(pid=4400, poll=lambda: None)
    process.send_signal = Mock(side_effect=OSError(87, "invalid parameter"))
    result = WindowsProcessController().request_safe_stop(record_for(process), process=process)
    assert result.state == "SIGNAL_FAILED"
    assert result.error_type == "OSError"
    assert "invalid parameter" in result.error_message


def test_force_rejects_pid_reuse(monkeypatch):
    process = SimpleNamespace(pid=4400)
    monkeypatch.setattr("workflow.process_control.current_process_identity", lambda pid: {"create_time": 9.0})
    with pytest.raises(ProcessOwnershipError):
        WindowsProcessController().force_stop(record_for(process, create_time=8.0))
```

- [ ] **Step 2: Run the focused tests to verify failure**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_process_control.py -q`

Expected: FAIL because the backend and helper do not exist.

- [ ] **Step 3: Implement identity-safe registration**

Capture PID, creation time, PPID, executable path, command line, cwd, process-group root, stage, replica, run id, project id, and checkpoint paths. Enumerate descendants with `psutil` for diagnostics and force scope, but never use executable name alone as ownership.

- [ ] **Step 4: Implement cooperative signal dispatch**

On POSIX send the existing cooperative signal. On Windows call `Popen.send_signal(signal.CTRL_BREAK_EVENT)` only for a process created with the new-process-group flag. If the direct call reports a console-sharing error, invoke the helper against the registered target/group once. Convert `OSError`, `ValueError`, missing process, and Win32 helper nonzero results into `SignalResult` with error details; do not call `terminate()`/`kill()` from this method.

- [ ] **Step 5: Implement the Windows helper**

`windows_signal_helper.py` must use `ctypes.WinDLL("kernel32", use_last_error=True)` for `AttachConsole`, `SetConsoleCtrlHandler`, `GenerateConsoleCtrlEvent`, and `FreeConsole`. It must set the helper to ignore control events before generating `CTRL_BREAK_EVENT`, return a JSON result containing `ok`, `target_pid`, `group_id`, and `win32_error`, and always detach in `finally`. Non-Windows invocation must exit with a clear unsupported-platform error.

- [ ] **Step 6: Implement explicit project-scoped force**

Force only the registered root/descendant records whose run id, project id, creation time, and cwd still match. Return `STOPPED_FORCE` and a warning payload; reject WSL or unrelated processes. Do not expose a global image kill API.

- [ ] **Step 7: Run the focused process-control tests**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_process_control.py tests/test_windows_safe_stop_v0614.py -q`

Expected: PASS.

---

### Task 3: Add checkpoint verification and attach stage/replica metadata

**Files:**
- Create: `workflow/checkpoint_verifier.py`
- Modify: `workflow/simulation.py`
- Modify: `workflow/pipeline.py`
- Test: `tests/test_windows_safe_stop_v0615_checkpoint.py`
- Test: `tests/test_windows_safe_stop_v0615_simulation.py`

**Interfaces:**
- Produces `CheckpointSnapshot`, `CheckpointVerification`, `snapshot(paths)`, and `verify(paths, *, process_exited, before=None, gmx_executable=None, timeout=10.0)`.
- Extends `MdrunInvocation` with `stage`, `replica`, `run_id`, and `checkpoint_paths` without removing existing fields.
- `create_runtime()` supplies the active run id/project id to `CommandRunner` and simulation invocation builders.

- [ ] **Step 1: Write failing checkpoint tests**

```python
def test_nonempty_readable_checkpoint_is_valid_even_when_mtime_unchanged(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint")
    before = snapshot([checkpoint])
    result = verify([checkpoint], process_exited=True, before=before, gmx_executable=None)
    assert result.valid is True
    assert result.status == "CHECKPOINT_VALID"


def test_checkpoint_requires_process_exit(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_bytes(b"checkpoint")
    result = verify([checkpoint], process_exited=False, gmx_executable=None)
    assert result.valid is False
    assert result.status == "CHECKPOINT_PENDING"
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_checkpoint.py -q`

Expected: FAIL because the verifier and invocation metadata are absent.

- [ ] **Step 3: Implement filesystem and optional GROMACS validation**

Record existence, size, and `mtime_ns` before stop. After exit require every applicable checkpoint to be present, non-empty, and readable. If `gmx_executable` resolves, run `gmx dump -cp <checkpoint>` with a bounded timeout and retain return code plus a bounded output tail. Do not fail solely because mtime is unchanged.

- [ ] **Step 4: Thread stage/replica/checkpoint metadata through simulation**

Populate metadata for EM, heating, NVT, NPT, production, QM-MM production, and every concurrent production replica. Keep output paths isolated by existing replica directories and preserve `-cpt`, `-cpi`, and `-append` command construction.

- [ ] **Step 5: Run checkpoint and simulation regressions**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_checkpoint.py tests/test_windows_safe_stop_v0615_simulation.py -q`

Expected: PASS.

---

### Task 4: Integrate the runner state machine and bounded waiting

**Files:**
- Modify: `workflow/runner.py`
- Modify: `workflow/control.py`
- Test: `tests/test_windows_safe_stop_v0615_runner.py`
- Test: `tests/test_windows_safe_stop_v0614.py`

**Interfaces:**
- `CommandRunner.__init__` accepts `run_id`, `project_id`, `runtime_store`, and `process_backend` as optional keyword arguments while retaining existing callers.
- `_run_interruptible` and `_run_streaming` return actual `ProcessStopOutcome`/runtime terminal data instead of only `(result, timed_out, cancelled)`.
- `WorkflowCancelled` messages include the actual terminal state and never claim safe stop for failure/timeout/force.

- [ ] **Step 1: Write failing runner tests**

```python
def test_safe_timeout_does_not_terminate(monkeypatch, runner, fake_process, stop_request):
    monkeypatch.setattr(runner, "_request_process_stop", lambda *a, **k: SignalResult("SIGNAL_SENT"))
    fake_process.wait.side_effect = subprocess.TimeoutExpired("gmx", 1)
    result = runner.run(["gmx", "mdrun"], cwd=tmp_path, allow_failure=True)
    state = read_runtime_state(tmp_path)["workflow_state"]
    assert state == "SAFE_STOP_TIMEOUT"
    fake_process.terminate.assert_not_called()
    fake_process.kill.assert_not_called()


def test_signal_failed_is_not_reported_as_safe(monkeypatch, runner):
    monkeypatch.setattr(runner, "_request_process_stop", lambda *a, **k: SignalResult("SIGNAL_FAILED", error_message="boom"))
    with pytest.raises(WorkflowCancelled, match="SIGNAL_FAILED"):
        runner.run(["gmx", "mdrun"], cwd=tmp_path)
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_runner.py -q`

Expected: FAIL because the current runner auto-forces and emits unconditional safe-stop text.

- [ ] **Step 3: Register every spawned process**

Immediately after each `Popen`, register the process with stage/replica/run/project/checkpoint metadata. Update `alive`, exit code, and process identity on every terminal path, including callback errors and normal completion.

- [ ] **Step 4: Implement request matching and state transitions**

Accept only matching v2 requests. Transition through `STOP_REQUESTED`, `SIGNAL_DISPATCHING`, `SIGNAL_SENT`, and `CHECKPOINT_PENDING`; publish every transition to runtime JSONL. Keep stdout/stderr draining while the process exits.

- [ ] **Step 5: Implement bounded safe-stop waiting**

Use a testable grace timeout (mdrun default 60 seconds, non-mdrun default 15 seconds). After timeout publish `SAFE_STOP_TIMEOUT`, leave the process alive, and return control to the GUI/CLI. No automatic force call is permitted.

- [ ] **Step 6: Finalize process exit and checkpoint result**

After all owned targets exit, run the checkpoint verifier, publish `PROCESS_EXITED`, `CHECKPOINT_VALID` or a structured invalid result, then aggregate the workflow. Raise `WorkflowCancelled` with the exact aggregate state and remediation options.

- [ ] **Step 7: Run runner and related regressions**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_runner.py tests/test_windows_safe_stop_v0614.py tests -k "runner or command or cancel" -q`

Expected: PASS with no automatic terminate/kill in safe mode.

---

### Task 5: Integrate GUI runtime rendering and explicit force flow

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `app/gui/restart_support.py`
- Test: `tests/test_windows_safe_stop_v0615_gui.py`
- Test: existing GUI/restart tests selected by `-k "restart or main_window or safe_stop"`

**Interfaces:**
- `ProjectPage` and `MainWindow` poll `read_runtime_state(project_root)` and render the aggregate state.
- Safe stop calls `request_stop(project_root, requested_mode="SAFE", reason="用户在 AutoGMX 图形界面点击安全停止")`; force calls the registered backend only after the destructive confirmation.
- `OwnedWorkflowProcess.force()` delegates to project/run-scoped registered records and preserves identity checks.

- [ ] **Step 1: Write failing GUI state tests**

```python
def test_gui_does_not_show_safe_until_runtime_is_stopped_safe(project_page, qtbot):
    project_page._workflow_stop_requested = True
    project_page._apply_runtime_state({"workflow_state": "SIGNAL_SENT"})
    assert "安全停止" not in project_page.stage_label.text() or "等待" in project_page.stage_label.text()
    project_page._apply_runtime_state({"workflow_state": "STOPPED_SAFE"})
    assert "可继续" in project_page.stage_label.text()


def test_gui_offers_force_only_after_timeout(project_page, monkeypatch):
    project_page._apply_runtime_state({"workflow_state": "SAFE_STOP_TIMEOUT"})
    assert project_page._force_stop_available is True
```

- [ ] **Step 2: Run tests to verify failure**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_gui.py -q`

Expected: FAIL because the GUI currently infers success from stop request/exit code.

- [ ] **Step 3: Replace safe-stop request semantics**

Remove `confirm_force=True` from normal safe-stop calls. Immediately render `STOP_REQUESTED`, keep stop/retry reachable, and start a runtime polling timer rather than assuming the supervisor exit is sufficient.

- [ ] **Step 4: Render real failure and timeout actions**

Map `SIGNAL_FAILED` and `SAFE_STOP_TIMEOUT` to target/error details and buttons for wait, retry, and explicit force. Keep new run/restart controls disabled while owned processes remain unresolved.

- [ ] **Step 5: Scope force to the registered process tree**

Pass the active project root, run id, and registry to `OwnedWorkflowProcess.force()`. Reject missing identity, PID reuse, WSL child paths, and unrelated project records. Display `STOPPED_FORCE` warning text after a successful force.

- [ ] **Step 6: Run GUI and restart regressions**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_gui.py tests -k "restart or main_window or safe_stop" -q`

Expected: PASS.

---

### Task 6: Add Windows and multi-replica integration tests

**Files:**
- Create: `tests/windows_safe_stop_child.py`
- Create: `tests/gromacs_safe_stop_fixture.py`
- Create: `tests/test_windows_safe_stop_v0615_windows.py`
- Create: `tests/test_windows_safe_stop_v0615_multi_replica.py`
- Modify: `pytest.ini` or `pyproject.toml` marker configuration if required

**Interfaces:**
- Windows tests invoke the production `WindowsProcessController`, not a private mock-only shortcut.
- GROMACS test fixtures accept `AUTOGMX_GMX` or configured `gmx_executable` and skip with an explicit reason when unavailable.

- [ ] **Step 1: Add the signal child fixture**

The child installs a CTRL_BREAK handler, writes `started.marker`, writes `stopped.marker` from the handler, and exits with code 0. A `--ignore-signal` mode sleeps beyond the grace timeout for timeout tests. A `--spawn-child` mode provides a real wrapper/descendant tree so the test proves which PID and process group receive the event.

- [ ] **Step 2: Add real Windows signal tests**

Run: `python -m pytest -m windows_integration tests/test_windows_safe_stop_v0615_windows.py -q`

Verify marker creation, process exit, `SIGNAL_SENT`, structured wrong-PID failure, and `SAFE_STOP_TIMEOUT` without automatic force. On non-Windows, the marker tests are skipped with `reason="requires real Windows console control"`.

- [ ] **Step 3: Add project isolation and replica tests**

Start two registered child trees with distinct project/run ids, force only A, and assert B remains alive. Start two replica records for one run, request safe stop, and assert the aggregate is not `STOPPED_SAFE` until both records have exited and validated.

- [ ] **Step 4: Add real GROMACS safe-stop/resume test**

When `AUTOGMX_GMX` is available on Windows, `gromacs_safe_stop_fixture.py` generates a temporary 512-particle neutral cubic system, a self-contained topology, and an MD parameter file with a long `nsteps` value and `-cpt 1`. Run `gmx grompp`, start `gmx mdrun`, wait until its log contains a step record, request safe stop, assert `.cpt` validation and `STOPPED_SAFE`, then run the existing resume path with `-cpi/-append` and assert the resumed log step is greater than the pre-stop checkpoint step and the original trajectory is retained. If GROMACS is unavailable, emit an explicit skip; never convert the skip to a pass.

- [ ] **Step 5: Run the focused integration matrix**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_multi_replica.py tests/test_windows_safe_stop_v0615_windows.py -q`

Expected: platform-appropriate PASS/SKIP with no unrelated process termination.

---

### Task 7: Update version, release notes, packaging, and verification

**Files:**
- Modify: `version.py`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.nsi` or version-bearing installer metadata
- Create/Modify: `docs/releases/v0.6.15*`
- Test: `tests/test_release_v0615.py`

**Interfaces:**
- `version.__version__ == app.__version__ == workflow.__version__ == "0.6.15"`.
- Existing `packaging/build_platform_releases.py` produces exactly one Windows ZIP and one Linux TAR.GZ with matching checksums and manifest.

- [ ] **Step 1: Write failing release/version assertions**

```python
def test_v0615_version_and_paired_artifact_names(tmp_path):
    assert version.__version__ == "0.6.15"
    release = _release_from_output("0.6.15", tmp_path)
    assert release.windows_zip.name == "AutoGMX-Windows-v0.6.15.zip"
    assert release.linux_tarball.name == "AutoGMX-Linux-v0.6.15.tar.gz"
```

- [ ] **Step 2: Run the release-focused test to verify failure**

Run: `python -m pytest tests/test_release_v0615.py -q`

Expected: FAIL while canonical version sources still identify v0.6.14.

- [ ] **Step 3: Update version and release documentation**

Set all canonical/fallback version declarations to `0.6.15`, add a release note describing the state machine and the exact limitation text `NOT VERIFIED ON REAL WINDOWS PROCESS CONTROL` until the integration result is known, and document both archive names.

- [ ] **Step 4: Build and verify paired archives**

Run: `powershell -NoProfile -ExecutionPolicy Bypass -File build-windows-exe.ps1`

Then run the packager’s verification command or `python -m pytest tests/test_release_v0615.py -q`. Expected: exactly one ZIP and one TAR.GZ, valid SHA-256 files, `complete=true`, and matching version metadata.

- [ ] **Step 5: Run release and compatibility tests**

Run: `python -m pytest tests/test_release_v0615.py tests/test_release_v0614.py tests -k "release or packaging or platform" -q`

Expected: PASS; v0.6.14 compatibility tests must remain green where their assertions are version-agnostic.

---

### Task 8: Full verification and implementation handoff

**Files:**
- Modify: `docs/releases/v0.6.15*` with actual test evidence only
- Create: `docs/reports/v0.6.15-safe-stop-verification.md`

- [ ] **Step 1: Run focused safe-stop suite**

Run: `python -m pytest tests/test_windows_safe_stop_v0615_state.py tests/test_windows_safe_stop_v0615_process_control.py tests/test_windows_safe_stop_v0615_checkpoint.py tests/test_windows_safe_stop_v0615_runner.py tests/test_windows_safe_stop_v0615_gui.py tests/test_windows_safe_stop_v0615_multi_replica.py -q`

Expected: PASS.

- [ ] **Step 2: Run Windows integration suite on the actual Windows host**

Run: `python -m pytest -m windows_integration tests/test_windows_safe_stop_v0615_windows.py -q`

Record exact result, OS build, Python version, GROMACS executable path/version, signal strategy, and any skip reason. Do not write “verified” when the suite was skipped.

- [ ] **Step 3: Run real GROMACS safe-stop/resume validation**

Run the GROMACS integration command from Task 6 with a short but stepping simulation. Record process exit, checkpoint validation, runtime aggregate, and `-cpi/-append` continuation output.

- [ ] **Step 4: Run regression matrix**

Run: `python -m pytest tests -q`

Expected: all existing tests pass, with only explicitly documented environment-dependent skips.

- [ ] **Step 5: Audit for prohibited behavior**

Run: `rg -n "taskkill /IM|terminate\(\)|kill\(\)|confirm_force=True|任务已安全停止" workflow app tests`

Review each match: terminate/kill may appear only in explicit force code; safe paths must not pass `confirm_force=True`; UI success text must be gated by `STOPPED_SAFE`.

- [ ] **Step 6: Write the implementation summary**

Write `docs/reports/v0.6.15-safe-stop-verification.md` with root cause, call chain before/after, modified files, signal strategy, checkpoint evidence, GUI states, test results, release hashes, and the exact limitation statement if real Windows/GROMACS verification did not pass.
