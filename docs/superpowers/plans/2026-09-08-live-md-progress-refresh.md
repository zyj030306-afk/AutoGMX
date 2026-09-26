# AutoGMX v0.6.11 Live MD Progress Refresh Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make AutoGMX reliably display advancing Step/physical time from a large, actively written GROMACS log and show a live-evidence ETA that cannot remain falsely frozen or slide forward indefinitely.

**Architecture:** Extend `workflow.progress` with a bounded, status-aware same-handle tail reader and a pure stateful ETA tracker. Propagate read status through `SimulationProgress`, then make both GUI progress paths use the same tracker and diagnostics while retaining existing analysis/preparation behavior.

**Tech Stack:** Python 3.11+, `pathlib`, binary file I/O, dataclasses, PySide6, pytest/unittest, ZIP/SHA-256 release tooling.

## Global Constraints

- Do not stop, signal, restart, install over, or write into the remote production MD.
- Never write to production `.log`, `.cpt`, `.xtc`, `.edr`, `.tpr`, or project configuration while monitoring.
- Version every corrected deliverable as 0.6.11; do not reuse the ambiguous 0.6.10 label.
- Bound each progress-log read to at most 8 MiB and each timer-tick retry sequence to short delays of 0, 20, and 50 ms.
- Invalidate a numeric live ETA after 60 seconds without a trusted advancing Step.
- Do not use benchmark or historical `Performance:` values as live production ETA.
- Preserve all unrelated dirty-worktree changes. Do not make implementation commits in the shared dirty integration tree unless a scoped commit is proven not to capture pre-existing file changes.
- Report source-tree and extracted-archive test results separately.

---

## File Map

- Modify `workflow/progress.py`: structured read result, same-handle bounded reader, status propagation, reconciliation, live ETA tracker, and progress-diagnostic formatting.
- Modify `app/gui/main_window.py`: initialize/reset trackers and render identical freshness/ETA behavior in project and home-resume views.
- Create `tests/test_live_progress_v0611.py`: reader, large-log, retry, status, reconciliation, and ETA unit regressions.
- Modify `tests/test_progress.py`: preserve compatibility expectations for the legacy point-only helper.
- Modify `tests/test_resume_dashboard_v0575.py`: replace obsolete historical/benchmark live-ETA assertions.
- Create `tests/test_live_progress_gui_v0611.py`: deterministic Qt integration tests for both progress views.
- Modify `version.py`, `app/__init__.py`, `workflow/__init__.py`, `pyproject.toml`, `packaging/installer.iss`, and `packaging/installer.nsi`: synchronize 0.6.11 identity.
- Modify `packaging/build_release_archives.py`: include v0.6.11 release evidence files.
- Create `tests/test_release_v0611.py`: version, source selection, and archive-content contract.
- Modify `README.md` and `MODIFICATION_NOTES.md`; create `MODIFIED_FILES_V0611.md`, `PYTHON_TEST_REPORT_V0611.md`, and `docs/releases/v0.6.11.md`: accurate user-facing release/evidence records.

### Task 1: Status-aware bounded GROMACS log reader

**Files:**
- Modify: `workflow/progress.py:1-25, 180-205, 386-401`
- Create: `tests/test_live_progress_v0611.py`
- Modify: `tests/test_progress.py:1-22, 134-147`

**Interfaces:**
- Produces: `LogReadStatus = Literal["ok", "missing", "temporarily_unreadable", "no_complete_record"]`.
- Produces: `MdrunProgressRead(point, status, file_size, bytes_examined, detail)`.
- Produces: `read_mdrun_progress(path, *, tail_bytes=2*1024*1024, max_tail_bytes=8*1024*1024, retry_delays=(0.0, 0.02, 0.05)) -> MdrunProgressRead`.
- Preserves: `parse_mdrun_progress(path: Path, *, tail_bytes: int = 2 * 1024 * 1024) -> MdrunPoint | None` as a compatibility wrapper.

- [ ] **Step 1: Write failing structured-reader tests**

```python
def test_status_reader_distinguishes_missing_partial_and_valid(tmp_path):
    missing = read_mdrun_progress(tmp_path / "missing.log")
    assert missing.status == "missing" and missing.point is None

    log = tmp_path / "md.log"
    log.write_text("Step           Time\n29856000", encoding="utf-8")
    partial = read_mdrun_progress(log)
    assert partial.status == "no_complete_record" and partial.point is None

    log.write_text("Step           Time\n29856000 59712.00000\n", encoding="utf-8")
    valid = read_mdrun_progress(log)
    assert valid.status == "ok"
    assert valid.point == MdrunPoint(29_856_000, 59_712.0)
```

- [ ] **Step 2: Write failing large appended-log regression**

```python
def test_19_mib_appended_restart_log_returns_newest_point(tmp_path):
    log = tmp_path / "md.log"
    padding = (b"Energy conservation diagnostic line\n" * 600_000)[:19 * 1024 * 1024]
    log.write_bytes(
        b"Step Time\n26772000 53544.00000\n" + padding
        + b"cuFFT error\nDisabling CUDA Graphs\n"
        + b"Step           Time\n29856000 59712.00000\n"
    )
    result = read_mdrun_progress(log)
    assert result.status == "ok"
    assert result.point.step == 29_856_000
    assert result.bytes_examined <= 8 * 1024 * 1024
```

- [ ] **Step 3: Write failing same-handle and retry tests**

```python
def test_reader_does_not_path_stat_after_open(tmp_path, monkeypatch):
    log = tmp_path / "md.log"
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    monkeypatch.setattr(Path, "stat", lambda *_: (_ for _ in ()).throw(AssertionError()))
    assert read_mdrun_progress(log).point.step == 5000

def test_reader_retries_transient_windows_share_error(tmp_path, monkeypatch):
    log = tmp_path / "md.log"
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    real_open = Path.open
    attempts = 0

    def flaky_open(path, *args, **kwargs):
        nonlocal attempts
        if Path(path) == log:
            attempts += 1
            if attempts < 3:
                raise PermissionError(13, "sharing violation")
        return real_open(path, *args, **kwargs)

    delays = []
    monkeypatch.setattr(Path, "open", flaky_open)
    monkeypatch.setattr(progress_module.time, "sleep", delays.append)
    result = read_mdrun_progress(log)
    assert result.point == MdrunPoint(5000, 10.0)
    assert attempts == 3
    assert delays == [0.02, 0.05]
```

- [ ] **Step 4: Run the focused tests and confirm they fail**

Run: `python -m pytest -q tests/test_live_progress_v0611.py tests/test_progress.py`

Expected: collection/import failures for `MdrunProgressRead` and `read_mdrun_progress`.

- [ ] **Step 5: Implement the result type and bounded reader**

```python
from collections.abc import Sequence

LogReadStatus = Literal[
    "ok", "missing", "temporarily_unreadable", "no_complete_record",
]

@dataclass(frozen=True)
class MdrunProgressRead:
    point: MdrunPoint | None
    status: LogReadStatus
    file_size: int | None
    bytes_examined: int
    detail: str | None = None

def read_mdrun_progress(
    path: Path,
    *,
    tail_bytes: int = 2 * 1024 * 1024,
    max_tail_bytes: int = 8 * 1024 * 1024,
    retry_delays: Sequence[float] = (0.0, 0.02, 0.05),
) -> MdrunProgressRead:
    target = Path(path)
    for attempt, delay in enumerate(retry_delays):
        if delay:
            time.sleep(delay)
        try:
            with target.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                window = min(size, max(1, tail_bytes))
                while True:
                    handle.seek(max(0, size - window), os.SEEK_SET)
                    payload = handle.read(window)
                    point = parse_mdrun_progress_text(
                        payload.decode("utf-8", errors="replace")
                    )
                    if point is not None:
                        return MdrunProgressRead(point, "ok", size, len(payload))
                    if window >= size or window >= max_tail_bytes:
                        return MdrunProgressRead(
                            None, "no_complete_record", size, len(payload)
                        )
                    window = min(size, max_tail_bytes, window * 2)
        except FileNotFoundError:
            return MdrunProgressRead(None, "missing", None, 0)
        except OSError as exc:
            transient = isinstance(exc, PermissionError) or getattr(
                exc, "winerror", None
            ) in {32, 33}
            if not transient:
                raise
            if attempt == len(retry_delays) - 1:
                return MdrunProgressRead(
                    None, "temporarily_unreadable", None, 0, str(exc)
                )
    raise AssertionError("retry loop must return")
```

- [ ] **Step 6: Keep the old helper as a one-line compatibility wrapper**

```python
def parse_mdrun_progress(path: Path, *, tail_bytes: int = 2 * 1024 * 1024):
    return read_mdrun_progress(path, tail_bytes=tail_bytes).point
```

- [ ] **Step 7: Run reader regressions**

Run: `python -m pytest -q tests/test_live_progress_v0611.py tests/test_progress.py`

Expected: all reader and legacy progress tests pass.

- [ ] **Step 8: Review the scoped diff instead of committing user-owned dirty files**

Run: `git diff --check -- workflow/progress.py tests/test_progress.py tests/test_live_progress_v0611.py`

Expected: no whitespace errors; leave changes uncommitted in this dirty integration tree.

### Task 2: Propagate trustworthy read state through simulation progress

**Files:**
- Modify: `workflow/progress.py:25-48, 404-446, 470-610`
- Modify: `tests/test_live_progress_v0611.py`

**Interfaces:**
- Extends: `SimulationProgress.log_read_status: LogReadStatus | None = None`.
- Extends: `SimulationProgress.log_read_detail: str | None = None`.
- Consumes: `read_mdrun_progress(path: Path, *, tail_bytes: int, max_tail_bytes: int, retry_delays: Sequence[float]) -> MdrunProgressRead` from Task 1.
- Preserves: `reconcile_simulation_progress(previous, current) -> tuple[SimulationProgress, bool]`.

- [ ] **Step 1: Write failing collection/status tests**

```python
def production_project(root: Path) -> tuple[dict, Path]:
    config = {"simulation": {
        "timestep_fs": 2,
        "minimization_steps": 100,
        "nvt_time_ps": "10 ps",
        "npt_time_ps": "20 ps",
        "production_time_ns": "0.1 ns",
        "replicas": 1,
    }}
    for stage, directory in (("em", "06_em"), ("nvt", "07_nvt"), ("npt", "08_npt")):
        for suffix in ("gro", "edr"):
            path = root / directory / f"{stage}.{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("done", encoding="utf-8")
    log = root / "09_md" / "md.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    return config, log

def simulation_snapshot(*, step: int, percent: float, status: str) -> SimulationProgress:
    return SimulationProgress(
        phase="simulation",
        stage="md",
        stage_label="生产期 MD",
        replica=1,
        replicas=1,
        stage_step=step,
        stage_total_steps=50_000_000,
        stage_completed_ps=step * 0.002,
        stage_total_ps=100_000.0,
        aggregate_completed_ps=step * 0.002,
        aggregate_total_ps=100_000.0,
        percent=percent,
        has_simulation_log=True,
        simulation_complete=False,
        gpu_requested=True,
        gpu_confirmed=True,
        gpu_summary="GPU=短程非键合；CPU=PME/键合/坐标更新",
        log_read_status=status,
    )

def test_unreadable_active_log_is_not_reported_as_trusted_zero(
    tmp_path, monkeypatch,
):
    config, log = production_project(tmp_path)
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    previous = collect_simulation_progress(tmp_path, config)
    monkeypatch.setattr(
        progress_module,
        "read_mdrun_progress",
        lambda path, **kwargs: MdrunProgressRead(
            None, "temporarily_unreadable", 18_000_000, 0, "sharing violation"
        ),
    )
    current = collect_simulation_progress(tmp_path, config)
    assert current.log_read_status == "temporarily_unreadable"
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert stale is True
    assert snapshot.stage_step == previous.stage_step
    assert snapshot.log_read_status == "temporarily_unreadable"
```

- [ ] **Step 2: Write failing partial, advancing, and rollback reconciliation tests**

```python
def test_reconciliation_recovers_on_first_advancing_point():
    previous = simulation_snapshot(step=5000, percent=50, status="temporarily_unreadable")
    current = simulation_snapshot(step=6000, percent=60, status="ok")
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert stale is False and snapshot.stage_step == 6000

def test_valid_same_step_is_not_a_read_failure():
    previous = simulation_snapshot(step=5000, percent=50, status="ok")
    current = simulation_snapshot(step=5000, percent=50, status="ok")
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert stale is False and snapshot == current

def test_valid_same_stage_rollback_remains_monotonic():
    previous = simulation_snapshot(step=6000, percent=60, status="ok")
    current = simulation_snapshot(step=5000, percent=50, status="ok")
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert stale is True and snapshot.stage_step == 6000
```

- [ ] **Step 3: Run focused tests and confirm failures**

Run: `python -m pytest -q tests/test_live_progress_v0611.py -k "status or reconcil"`

Expected: missing fields/status propagation assertions fail.

- [ ] **Step 4: Add defaulted status fields to `SimulationProgress`**

```python
@dataclass(frozen=True)
class SimulationProgress:
    # Existing fields remain in their current order.
    log_read_status: LogReadStatus | None = None
    log_read_detail: str | None = None
```

- [ ] **Step 5: Carry each incomplete segment's structured read into the active snapshot**

Use `read.point` for numeric progress, `read.status != "missing"` for log evidence,
and attach only the active segment's status/detail to the returned snapshot.

```python
read = read_mdrun_progress(log)
point = read.point
step = min(point.step if point else 0, segment_total_steps)
segments.append({
    "stage": stage,
    "label": label,
    "replica": replica,
    "total_steps": segment_total_steps,
    "total_ps": segment_total_ps,
    "step": step,
    "log": log,
    "log_exists": read.status != "missing",
    "log_read_status": read.status,
    "log_read_detail": read.detail,
    "complete": complete,
})
```

- [ ] **Step 6: Preserve current failure evidence while retaining old numbers**

```python
if current.log_read_status in {"temporarily_unreadable", "no_complete_record"}:
    return replace(
        previous,
        log_read_status=current.log_read_status,
        log_read_detail=current.log_read_detail,
    ), True
```

Keep the existing monotonic lower-step guard and GPU-evidence inheritance.

- [ ] **Step 7: Run progress suites**

Run: `python -m pytest -q tests/test_live_progress_v0611.py tests/test_progress.py tests/test_gui_resume_v0524.py`

Expected: all pass.

- [ ] **Step 8: Review the scoped diff**

Run: `git diff --check -- workflow/progress.py tests/test_live_progress_v0611.py`

Expected: no whitespace errors.

### Task 3: Implement fixed-deadline live ETA tracking

**Files:**
- Modify: `workflow/progress.py:231-276`
- Modify: `tests/test_live_progress_v0611.py`

**Interfaces:**
- Produces: `LiveEtaState(remaining_seconds, phase, stale_seconds, advanced)`.
- Produces: `LiveEtaTracker(stale_after_seconds=60.0, minimum_window_seconds=10.0)`.
- Produces methods: `reset()` and `update(snapshot, *, now: float) -> LiveEtaState`.
- Consumes: `SimulationProgress.percent`, `stage`, `replica`, `stage_step`, `simulation_complete`, and `log_read_status`.

- [ ] **Step 1: Write failing calibration/deadline test**

```python
def test_live_eta_uses_fixed_deadline_between_steps():
    tracker = LiveEtaTracker()
    first = simulation_snapshot(step=100, percent=10, status="ok")
    second = simulation_snapshot(step=200, percent=20, status="ok")
    assert tracker.update(first, now=0).phase == "calibrating"
    live = tracker.update(second, now=10)
    assert live.remaining_seconds == pytest.approx(80)
    unchanged = tracker.update(second, now=15)
    assert unchanged.remaining_seconds == pytest.approx(75)
```

- [ ] **Step 2: Write failing 60-second invalidation and recovery tests**

```python
def test_live_eta_expires_and_recovers():
    tracker = LiveEtaTracker()
    tracker.update(simulation_snapshot(step=100, percent=10, status="ok"), now=0)
    tracker.update(simulation_snapshot(step=200, percent=20, status="ok"), now=10)
    stale = tracker.update(
        simulation_snapshot(step=200, percent=20, status="ok"), now=71
    )
    assert stale.phase == "stale" and stale.remaining_seconds is None
    recovered = tracker.update(
        simulation_snapshot(step=300, percent=30, status="ok"), now=72
    )
    assert recovered.phase in {"calibrating", "live"}
    assert recovered.advanced is True
```

- [ ] **Step 3: Write failing read-error and stage-reset tests**

```python
def test_live_eta_read_error_expires_without_sliding_deadline():
    tracker = LiveEtaTracker()
    first = simulation_snapshot(step=100, percent=10, status="ok")
    second = simulation_snapshot(step=200, percent=20, status="ok")
    tracker.update(first, now=0)
    tracker.update(second, now=10)
    locked = replace(second, log_read_status="temporarily_unreadable")
    immediate = tracker.update(locked, now=11)
    assert immediate.phase == "live"
    assert immediate.remaining_seconds == pytest.approx(79)
    stale = tracker.update(locked, now=70)
    assert stale.phase == "stale" and stale.remaining_seconds is None

def test_live_eta_resets_on_replica_change():
    tracker = LiveEtaTracker()
    first = simulation_snapshot(step=100, percent=10, status="ok")
    second = simulation_snapshot(step=200, percent=20, status="ok")
    tracker.update(first, now=0)
    assert tracker.update(second, now=10).phase == "live"
    next_replica = replace(second, replica=2, stage_step=10, percent=51)
    reset = tracker.update(next_replica, now=11)
    assert reset.phase == "calibrating"
    assert reset.remaining_seconds is None
```

- [ ] **Step 4: Run ETA tests and confirm failures**

Run: `python -m pytest -q tests/test_live_progress_v0611.py -k eta`

Expected: import failures for `LiveEtaState` and `LiveEtaTracker`.

- [ ] **Step 5: Implement the pure tracker**

```python
@dataclass(frozen=True)
class LiveEtaState:
    remaining_seconds: float | None
    phase: Literal["calibrating", "live", "stale", "complete"]
    stale_seconds: float
    advanced: bool

class LiveEtaTracker:
    def __init__(
        self,
        *,
        stale_after_seconds: float = 60.0,
        minimum_window_seconds: float = 10.0,
    ) -> None:
        self.stale_after_seconds = stale_after_seconds
        self.minimum_window_seconds = minimum_window_seconds
        self.reset()

    def reset(self) -> None:
        self._scope = None
        self._last_step = None
        self._last_advance = None
        self._deadline = None
        self._samples = []

    def update(self, snapshot: SimulationProgress, *, now: float) -> LiveEtaState:
        if snapshot.simulation_complete:
            return LiveEtaState(0.0, "complete", 0.0, False)
        scope = (snapshot.stage, snapshot.replica)
        if scope != self._scope:
            self.reset()
            self._scope = scope
        read_ok = snapshot.log_read_status in {None, "ok"}
        advanced = bool(
            read_ok
            and (self._last_step is None or snapshot.stage_step > self._last_step)
        )
        if advanced:
            self._last_step = snapshot.stage_step
            self._last_advance = now
            if not self._samples or snapshot.percent > self._samples[-1][1]:
                self._samples.append((now, snapshot.percent))
                self._samples = self._samples[-900:]
            estimate = estimate_remaining_seconds(
                self._samples,
                snapshot.percent,
                minimum_window_seconds=self.minimum_window_seconds,
            )
            if estimate is not None:
                self._deadline = now + estimate
        age = 0.0 if self._last_advance is None else max(0.0, now - self._last_advance)
        if age >= self.stale_after_seconds:
            self._deadline = None
            return LiveEtaState(None, "stale", age, advanced)
        if self._deadline is None:
            return LiveEtaState(None, "calibrating", age, advanced)
        return LiveEtaState(
            max(0.0, self._deadline - now), "live", age, advanced
        )
```

- [ ] **Step 6: Run all pure progress tests**

Run: `python -m pytest -q tests/test_live_progress_v0611.py tests/test_progress.py`

Expected: all pass.

- [ ] **Step 7: Review the scoped diff**

Run: `git diff --check -- workflow/progress.py tests/test_live_progress_v0611.py`

Expected: no whitespace errors.

### Task 4: Integrate one freshness/ETA model into both GUI paths

**Files:**
- Modify: `app/gui/main_window.py:110-135, 520-540, 4715-4740, 4760-4790, 5548-5810, 12429-12450, 12718-12730, 12830-12920`
- Modify: `tests/test_resume_dashboard_v0575.py:230-320`
- Create: `tests/test_live_progress_gui_v0611.py`

**Interfaces:**
- Consumes: `LiveEtaTracker.update(snapshot: SimulationProgress, *, now: float) -> LiveEtaState`.
- Produces: `format_live_progress_diagnostic(snapshot, eta_state) -> str` in `workflow.progress`, shared by both views.
- Retains: analysis ETA and heme-route ETA logic outside active MD unchanged.

Add these complete helpers at the top of `tests/test_live_progress_gui_v0611.py`:

```python
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])

def minimal_config(root: Path) -> dict:
    return {
        "project": {"output_directory": str(root)},
        "simulation": {
            "timestep_fs": 2,
            "minimization_steps": 100,
            "nvt_time_ps": "10 ps",
            "npt_time_ps": "20 ps",
            "production_time_ns": "100 ns",
            "replicas": 1,
        },
        "hardware": {
            "use_gpu": True,
            "production_parallel_jobs": 1,
        },
    }

def simulation_snapshot(*, step: int, percent: float, status: str) -> SimulationProgress:
    return SimulationProgress(
        phase="simulation",
        stage="md",
        stage_label="生产期 MD",
        replica=1,
        replicas=1,
        stage_step=step,
        stage_total_steps=50_000_000,
        stage_completed_ps=step * 0.002,
        stage_total_ps=100_000.0,
        aggregate_completed_ps=step * 0.002,
        aggregate_total_ps=100_000.0,
        percent=percent,
        has_simulation_log=True,
        simulation_complete=False,
        gpu_requested=True,
        gpu_confirmed=True,
        gpu_summary="GPU=短程非键合；CPU=PME/键合/坐标更新",
        log_read_status=status,
    )

def prepare_project_page(page, root: Path, monkeypatch) -> None:
    page.project_root = root
    page.active_config = minimal_config(root)
    page.started_at = 0.0
    monkeypatch.setattr(page, "_update_resource_usage", lambda: None)
    monkeypatch.setattr(page, "_refresh_benchmark_status", lambda: None)
```

- [ ] **Step 1: Write failing project-page GUI tests**

```python
def test_project_page_does_not_use_benchmark_as_live_eta(tmp_path, monkeypatch):
    app = qt_app()
    page = gui.ProjectPage()
    prepare_project_page(page, tmp_path, monkeypatch)
    page.active_config["hardware"]["benchmark_aggregate_ns_per_day"] = 172.973
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_: simulation_snapshot(
        step=26_772_000, percent=49.51, status="ok"
    ))
    page._update_progress()
    assert "正在校准" in page.progress.format()
    assert "172.973" not in page.wall_time_label.text()
    page.deleteLater()
    app.processEvents()

def test_project_page_fixed_deadline_then_stale_message(tmp_path, monkeypatch):
    app = qt_app()
    page = gui.ProjectPage()
    prepare_project_page(page, tmp_path, monkeypatch)
    snapshots = iter([
        simulation_snapshot(step=100, percent=10, status="ok"),
        simulation_snapshot(step=200, percent=20, status="ok"),
        simulation_snapshot(step=200, percent=20, status="ok"),
        simulation_snapshot(step=200, percent=20, status="temporarily_unreadable"),
    ])
    times = iter([0.0, 0.0, 10.0, 10.0, 15.0, 15.0, 71.0, 71.0])
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_: next(snapshots))
    monkeypatch.setattr(gui.time, "monotonic", lambda: next(times))
    page._update_progress()
    page._update_progress()
    assert "00:01:20" in page.progress.format()
    page._update_progress()
    assert "00:01:15" in page.progress.format()
    page._update_progress()
    assert "进度暂不可读" in page.wall_time_label.text()
    assert "距上次可信进度 61 秒" in page.wall_time_label.text()
    page.deleteLater()
    app.processEvents()
```

- [ ] **Step 2: Write failing home-resume GUI tests**

```python
def test_home_resume_uses_same_deadline_and_staleness(tmp_path, monkeypatch):
    app = qt_app()
    window = gui.MainWindow()
    window.resume_project_root = tmp_path
    window.resume_config = minimal_config(tmp_path)
    window.resume_started_at = 0.0
    snapshots = iter([
        simulation_snapshot(step=100, percent=10, status="ok"),
        simulation_snapshot(step=200, percent=20, status="ok"),
        simulation_snapshot(step=200, percent=20, status="ok"),
        simulation_snapshot(step=200, percent=20, status="no_complete_record"),
    ])
    times = iter([0.0, 10.0, 15.0, 71.0])
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_: next(snapshots))
    monkeypatch.setattr(gui.time, "monotonic", lambda: next(times))
    for _ in range(3):
        window._update_resume_progress()
    assert "00:01:15" in window.resume_progress.format()
    window._update_resume_progress()
    assert "进度暂不可读" in window.resume_status.text()
    window.deleteLater()
    app.processEvents()
```

- [ ] **Step 3: Update obsolete historical-ETA tests**

Replace `test_runtime_progress_bar_shows_and_retains_eta_when_log_stalls` and
`test_production_eta_is_immediately_numeric_from_completed_npt` with assertions
that benchmark/NPT values remain in the benchmark diagnostics but active MD is
`正在校准` until live progress advances.

- [ ] **Step 4: Run GUI tests and confirm failures**

Run: `python -m pytest -q tests/test_live_progress_gui_v0611.py tests/test_resume_dashboard_v0575.py`

Expected: old GUI uses benchmark/historical ETA and sliding `_last_eta_seconds`.

- [ ] **Step 5: Initialize and reset trackers at every run boundary**

```python
self._live_eta_tracker = LiveEtaTracker()
self._resume_live_eta_tracker = LiveEtaTracker()
```

Call `reset()` when a new full run, external resume, or home resume begins.

- [ ] **Step 6: Replace active-MD ETA fallback chains**

In both update methods, call the tracker once per timer tick. Render:

- `正在校准` when `phase == "calibrating"`;
- the deadline-derived duration when `phase == "live"`;
- `进度暂不可读，正在重新校准` when `phase == "stale"`;
- zero only for completed simulation.

Do not call `_throughput_eta` or `_historical_eta` to fill an active production
ETA. Keep benchmark result/status display untouched.

```python
now = time.monotonic()
eta_state = self._live_eta_tracker.update(snapshot, now=now)
eta = eta_state.remaining_seconds
if eta_state.phase == "calibrating":
    eta_text = "正在校准"
elif eta_state.phase == "stale":
    eta_text = "进度暂不可读，正在重新校准"
else:
    eta_text = format_wall_time(eta)
self.progress.setFormat(f"{overall_percent:.1f}% · MD 预计剩余 {eta_text}")
```

- [ ] **Step 7: Add identical read-status diagnostics**

```python
def format_live_progress_diagnostic(snapshot, eta_state):
    age = int(round(eta_state.stale_seconds))
    if eta_state.phase == "stale":
        return f"进度暂不可读，正在重新校准；距上次可信进度 {age} 秒。"
    if snapshot.log_read_status == "temporarily_unreadable":
        return "进度日志暂被写入或占用，将自动重试。"
    if snapshot.log_read_status == "no_complete_record":
        return "进度日志尾部记录尚未写完整，将自动重试。"
    return ""
```

- [ ] **Step 8: Run focused lifecycle and GUI regressions**

Run: `python -m pytest -q tests/test_live_progress_gui_v0611.py tests/test_resume_dashboard_v0575.py tests/test_stop_preflight_state_v0610.py tests/test_md_restart_gui_v0609.py`

Expected: all pass.

- [ ] **Step 9: Review the scoped diff**

Run: `git diff --check -- app/gui/main_window.py workflow/progress.py tests/test_resume_dashboard_v0575.py tests/test_live_progress_gui_v0611.py`

Expected: no whitespace errors beyond pre-existing line-ending warnings.

### Task 5: Synchronize v0.6.11 release identity and evidence

**Files:**
- Modify: `version.py:10`
- Modify: `app/__init__.py:4-7`
- Modify: `workflow/__init__.py:4-7`
- Modify: `pyproject.toml:3`
- Modify: `packaging/installer.iss:3,14`
- Modify: `packaging/installer.nsi:2,13`
- Modify: `packaging/build_release_archives.py:70-100`
- Modify: `README.md:1-15`
- Modify: `MODIFICATION_NOTES.md:1`
- Create: `MODIFIED_FILES_V0611.md`
- Create: `PYTHON_TEST_REPORT_V0611.md`
- Create: `docs/releases/v0.6.11.md`
- Create: `tests/test_release_v0611.py`
- Modify: `tests/test_release_v0610.py:10-15`

**Interfaces:**
- Produces one version identity: `0.6.11` from `version.py`, package fallbacks, project metadata, and installer defaults.
- Produces release evidence files included by `SOURCE_FILES`.

- [ ] **Step 1: Write the failing release identity test**

```python
def test_v0611_release_identity_and_progress_files():
    assert version.__version__ == app.__version__ == workflow.__version__ == "0.6.11"
    assert project_version() == "0.6.11"
    required = {
        "tests/test_live_progress_v0611.py",
        "tests/test_live_progress_gui_v0611.py",
        "MODIFIED_FILES_V0611.md",
        "PYTHON_TEST_REPORT_V0611.md",
        "docs/releases/v0.6.11.md",
    }
    assert required <= {p.relative_to(ROOT).as_posix() for p in archives.source_paths()}
```

- [ ] **Step 2: Run release tests and confirm failure**

Run: `python -m pytest -q tests/test_release_v0611.py`

Expected: version remains 0.6.10 and evidence files are absent.

- [ ] **Step 3: Update all six runtime/build version literals**

Change exactly the active 0.6.10 literals in the files listed above to 0.6.11.
Do not rewrite historical paths embedded in old diagnostic fixtures.

- [ ] **Step 4: Make the v0.6.10 test historical instead of current-version owning**

Keep its console/source-entry assertions, but move the single current-version
contract exclusively to `tests/test_release_v0611.py`.

- [ ] **Step 5: Add release docs with pending evidence rows**

Create the release and modified-file records before testing. In
`PYTHON_TEST_REPORT_V0611.md`, use a table whose status is `PENDING` until the
corresponding command actually completes; never state a pass in advance.

- [ ] **Step 6: Add v0.6.11 evidence files to source packaging**

Append `MODIFIED_FILES_V0611.md` and `PYTHON_TEST_REPORT_V0611.md` to
`SOURCE_FILES`; tests and `docs/` content are already selected recursively.

- [ ] **Step 7: Run release/version tests**

Run: `python -m pytest -q tests/test_release_v0610.py tests/test_release_v0611.py tests/test_main_window_title_v0604.py`

Expected: all pass and every active version source reports 0.6.11.

- [ ] **Step 8: Review the release diff**

Run: `git diff --check -- version.py app/__init__.py workflow/__init__.py pyproject.toml packaging README.md MODIFICATION_NOTES.md MODIFIED_FILES_V0611.md PYTHON_TEST_REPORT_V0611.md docs/releases/v0.6.11.md tests/test_release_v0610.py tests/test_release_v0611.py`

Expected: no whitespace errors beyond pre-existing CRLF warnings.

### Task 6: Full verification and complete source archive

**Files:**
- Update: `PYTHON_TEST_REPORT_V0611.md`
- Update: `docs/releases/v0.6.11.md`
- Create outputs under: `dist/release-20260908-live-progress-v0611/`

**Interfaces:**
- Consumes: `packaging.build_release_archives.main`.
- Produces: complete source ZIP, optimized alias ZIP, matching `.sha256` files, verified manifest, and extracted-package test evidence.

- [ ] **Step 1: Run compile verification**

Run: `python -m compileall -q analysis app workflow tests packaging`

Expected: exit code 0.

- [ ] **Step 2: Run focused progress and lifecycle suites**

Run: `python -m pytest -q tests/test_progress.py tests/test_live_progress_v0611.py tests/test_live_progress_gui_v0611.py tests/test_resume_dashboard_v0575.py tests/test_md_restart_gui_v0609.py tests/test_stop_preflight_state_v0610.py tests/test_release_v0610.py tests/test_release_v0611.py`

Expected: all pass.

- [ ] **Step 3: Run the complete source-tree suite**

Run: `python -m pytest -q --basetemp=.pytest-full-v0611-20260908 --junitxml=.pytest-full-v0611-20260908-results.xml`

Expected: all non-environment-skipped tests pass. Record exact pass/skip/warning counts and elapsed time as source-tree evidence.

- [ ] **Step 4: Replace pending evidence rows with actual results**

Update `PYTHON_TEST_REPORT_V0611.md` and `docs/releases/v0.6.11.md` only with
observed commands, counts, warnings, and limitations. Run their scoped diff
check afterward.

- [ ] **Step 5: Build the source archive and optimized alias**

Run: `python packaging/build_release_archives.py --source-only --optimized-alias`

Expected: `dist/AutoGMX-Source-v0.6.11.zip`, optimized alias, and both checksum files pass internal manifest verification.

- [ ] **Step 6: Copy final artifacts into the dated release directory**

Create `dist/release-20260908-live-progress-v0611/` and copy the two ZIPs plus
their checksum files. Do not delete or overwrite older 0.6.10 release folders.

- [ ] **Step 7: Extract to a new clean verification directory**

Extract the primary ZIP to
`dist/.verify-live-progress-v0611-20260908/AutoGMX-Source-v0.6.11/` and verify
that the resolved extraction path remains under that exact `dist` verification
directory before replacing any prior same-name verification copy.

- [ ] **Step 8: Run extracted-package targeted tests from the extracted root**

Run: `python -m pytest -q tests/test_progress.py tests/test_live_progress_v0611.py tests/test_live_progress_gui_v0611.py tests/test_release_v0611.py --basetemp=.pytest-extracted-v0611`

Expected: all targeted tests pass from the extracted archive. Record this count
separately from the full source-tree count.

- [ ] **Step 9: Verify archive identity and hashes independently**

Run a read-only Python check that calls `verify_source_archive`, compares both
ZIP byte hashes, counts manifest files and ZIP entries, and confirms every
`.sha256` file matches its adjacent ZIP.

- [ ] **Step 10: Final scoped integrity check**

Run: `git diff --check`

Expected: no whitespace errors; CRLF conversion warnings may be reported but
must not be described as test failures.

- [ ] **Step 11: Deliver exact artifact paths and limitations**

Report ZIP size, SHA-256, manifest file count, ZIP entry count, source-tree test
results, extracted-package targeted results, and explicitly state that the
remote running 0.6.10 instance was not hot-upgraded or interrupted.
