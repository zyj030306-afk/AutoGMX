from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import workflow.progress as progress_module
from workflow.progress import (
    LiveEtaState,
    LiveEtaTracker,
    MdrunPoint,
    MdrunProgressRead,
    SimulationProgress,
    collect_simulation_progress,
    format_live_progress_diagnostic,
    read_mdrun_progress,
    reconcile_simulation_progress,
)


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


def simulation_snapshot(
    *, step: int, percent: float, status: str,
) -> SimulationProgress:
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


def test_status_reader_distinguishes_missing_partial_and_valid(tmp_path):
    missing = read_mdrun_progress(tmp_path / "missing.log")
    assert missing.status == "missing" and missing.point is None

    log = tmp_path / "md.log"
    log.write_text("Step           Time\n29856000", encoding="utf-8")
    partial = read_mdrun_progress(log)
    assert partial.status == "no_complete_record" and partial.point is None

    log.write_text(
        "Step           Time\n29856000 59712.00000\n", encoding="utf-8",
    )
    valid = read_mdrun_progress(log)
    assert valid.status == "ok"
    assert valid.point == MdrunPoint(29_856_000, 59_712.0)


def test_19_mib_appended_restart_log_returns_newest_point(tmp_path):
    log = tmp_path / "md.log"
    padding = (b"Energy conservation diagnostic line\n" * 600_000)[
        :19 * 1024 * 1024
    ]
    log.write_bytes(
        b"Step Time\n26772000 53544.00000\n"
        + padding
        + b"cuFFT error\nDisabling CUDA Graphs\n"
        + b"Step           Time\n29856000 59712.00000\n"
    )
    result = read_mdrun_progress(log)
    assert result.status == "ok"
    assert result.point == MdrunPoint(29_856_000, 59_712.0)
    assert result.file_size == log.stat().st_size
    assert result.bytes_examined <= 8 * 1024 * 1024


def test_reader_expands_backward_without_exceeding_maximum(tmp_path):
    log = tmp_path / "md.log"
    log.write_bytes(
        b"Step Time\n5000 10.0\n"
        + b"x" * (3 * 1024 * 1024)
    )
    result = read_mdrun_progress(log)
    assert result.point == MdrunPoint(5000, 10.0)
    assert result.bytes_examined <= 8 * 1024 * 1024


def test_reader_does_not_path_stat_after_open(tmp_path, monkeypatch):
    log = tmp_path / "md.log"
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    monkeypatch.setattr(
        Path,
        "stat",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError()),
    )
    assert read_mdrun_progress(log).point == MdrunPoint(5000, 10.0)


def test_growth_after_same_handle_size_is_seen_on_next_read(tmp_path, monkeypatch):
    log = tmp_path / "md.log"
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    real_open = Path.open
    appended = False

    class GrowingHandle:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            self._handle.__enter__()
            return self

        def __exit__(self, *args):
            return self._handle.__exit__(*args)

        def seek(self, *args):
            return self._handle.seek(*args)

        def tell(self):
            nonlocal appended
            size = self._handle.tell()
            if not appended:
                with real_open(log, "ab") as writer:
                    writer.write(b"Step Time\n6000 12.0\n")
                appended = True
            return size

        def read(self, *args):
            return self._handle.read(*args)

    def growing_open(path, *args, **kwargs):
        handle = real_open(path, *args, **kwargs)
        if Path(path) == log and args and args[0] == "rb":
            return GrowingHandle(handle)
        return handle

    monkeypatch.setattr(Path, "open", growing_open)
    first = read_mdrun_progress(log)
    second = read_mdrun_progress(log)
    assert first.point == MdrunPoint(5000, 10.0)
    assert second.point == MdrunPoint(6000, 12.0)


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


def test_reader_reports_persistent_share_error(tmp_path, monkeypatch):
    log = tmp_path / "md.log"
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    monkeypatch.setattr(
        Path, "open", lambda *_args, **_kwargs: (_ for _ in ()).throw(
            PermissionError(13, "sharing violation")
        ),
    )
    monkeypatch.setattr(progress_module.time, "sleep", lambda _delay: None)
    result = read_mdrun_progress(log)
    assert result.status == "temporarily_unreadable"
    assert result.point is None
    assert result.bytes_examined == 0
    assert "sharing violation" in (result.detail or "")


def test_partial_latest_record_preserves_preceding_point(tmp_path):
    log = tmp_path / "md.log"
    log.write_text(
        "Step Time\n5000 10.0\nStep Time\n6000", encoding="utf-8",
    )
    result = read_mdrun_progress(log)
    assert result.status == "no_complete_record"
    assert result.point == MdrunPoint(5000, 10.0)


def test_complete_point_before_partial_tail_is_accepted_as_trusted_advance(
    tmp_path,
):
    config, log = production_project(tmp_path)
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    previous = collect_simulation_progress(tmp_path, config)
    log.write_text(
        "Step Time\n5000 10.0\n"
        "Step Time\n6000 12.0\n"
        "Step Time\n7000",
        encoding="utf-8",
    )

    read = read_mdrun_progress(log)
    current = collect_simulation_progress(tmp_path, config)
    snapshot, stale = reconcile_simulation_progress(previous, current)

    assert read.status == "no_complete_record"
    assert read.point == MdrunPoint(6000, 12.0)
    assert current.log_point_trusted is True
    assert snapshot.stage_step == 6000
    assert snapshot.log_read_status == "no_complete_record"
    assert stale is False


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
            None, "temporarily_unreadable", 18_000_000, 0,
            "sharing violation",
        ),
    )
    current = collect_simulation_progress(tmp_path, config)
    assert current.log_read_status == "temporarily_unreadable"
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert stale is True
    assert snapshot.stage_step == previous.stage_step
    assert snapshot.log_read_status == "temporarily_unreadable"
    assert snapshot.log_read_detail == "sharing violation"


def test_partial_active_log_propagates_status_and_retains_previous(tmp_path):
    config, log = production_project(tmp_path)
    log.write_text("Step Time\n5000 10.0\n", encoding="utf-8")
    previous = collect_simulation_progress(tmp_path, config)
    log.write_text("Step Time\n6000", encoding="utf-8")
    current = collect_simulation_progress(tmp_path, config)
    snapshot, stale = reconcile_simulation_progress(previous, current)
    assert current.log_read_status == "no_complete_record"
    assert stale is True
    assert snapshot.stage_step == 5000
    assert snapshot.log_read_status == "no_complete_record"


def test_reconciliation_recovers_on_first_advancing_point():
    previous = simulation_snapshot(
        step=5000, percent=50, status="temporarily_unreadable",
    )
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


def test_live_eta_uses_fixed_deadline_between_steps():
    tracker = LiveEtaTracker()
    first = simulation_snapshot(step=100, percent=10, status="ok")
    second = simulation_snapshot(step=200, percent=20, status="ok")
    assert tracker.update(first, now=0).phase == "calibrating"
    live = tracker.update(second, now=10)
    assert live.remaining_seconds == pytest.approx(80)
    unchanged = tracker.update(second, now=15)
    assert unchanged.remaining_seconds == pytest.approx(75)


def test_live_eta_expires_and_recovers():
    tracker = LiveEtaTracker()
    tracker.update(simulation_snapshot(step=100, percent=10, status="ok"), now=0)
    tracker.update(simulation_snapshot(step=200, percent=20, status="ok"), now=10)
    stale = tracker.update(
        simulation_snapshot(step=200, percent=20, status="ok"), now=71,
    )
    assert stale.phase == "stale" and stale.remaining_seconds is None
    recovered = tracker.update(
        simulation_snapshot(step=300, percent=30, status="ok"), now=72,
    )
    assert recovered.phase in {"calibrating", "live"}
    assert recovered.advanced is True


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


def test_live_eta_accepts_trusted_advance_before_partial_tail():
    tracker = LiveEtaTracker()
    first = simulation_snapshot(step=100, percent=10, status="ok")
    partial_tail = replace(
        simulation_snapshot(step=200, percent=20, status="no_complete_record"),
        log_point_trusted=True,
    )
    tracker.update(first, now=0)
    live = tracker.update(partial_tail, now=10)
    assert live.phase == "live"
    assert live.advanced is True
    assert live.remaining_seconds == pytest.approx(80)


def test_live_eta_expires_when_no_trusted_point_has_ever_arrived():
    tracker = LiveEtaTracker()
    unreadable = simulation_snapshot(
        step=0, percent=0, status="temporarily_unreadable",
    )
    first = tracker.update(unreadable, now=100)
    almost_stale = tracker.update(unreadable, now=159)
    stale = tracker.update(unreadable, now=160)
    assert first.phase == "calibrating" and first.stale_seconds == 0
    assert almost_stale.phase == "calibrating"
    assert almost_stale.stale_seconds == 59
    assert stale.phase == "stale" and stale.stale_seconds == 60

    recovered = tracker.update(
        simulation_snapshot(step=100, percent=10, status="ok"), now=161,
    )
    assert recovered.phase == "calibrating"
    assert recovered.advanced is True
    assert recovered.stale_seconds == 0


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


def test_live_eta_complete_state():
    tracker = LiveEtaTracker()
    complete = replace(
        simulation_snapshot(step=100, percent=100, status="ok"),
        simulation_complete=True,
    )
    assert tracker.update(complete, now=10) == LiveEtaState(
        remaining_seconds=0.0,
        phase="complete",
        stale_seconds=0.0,
        advanced=False,
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("temporarily_unreadable", "进度日志暂被写入或占用，将自动重试。"),
        ("no_complete_record", "进度日志尾部记录尚未写完整，将自动重试。"),
        ("ok", ""),
    ],
)
def test_live_progress_diagnostic_formats_read_status(status, expected):
    snapshot = simulation_snapshot(step=200, percent=20, status=status)
    eta = LiveEtaState(None, "calibrating", 1.0, False)
    assert format_live_progress_diagnostic(snapshot, eta) == expected


def test_live_progress_diagnostic_reports_stale_age():
    snapshot = simulation_snapshot(step=200, percent=20, status="ok")
    eta = LiveEtaState(None, "stale", 61.2, False)
    assert format_live_progress_diagnostic(snapshot, eta) == (
        "进度暂不可读，正在重新校准；距上次可信进度 61 秒。"
    )
