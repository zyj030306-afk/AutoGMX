"""Qt regressions for the v0.6.11 live-progress freshness model."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.gui import main_window as gui
from workflow.progress import SimulationProgress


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


def test_project_page_does_not_use_benchmark_as_live_eta(tmp_path, monkeypatch):
    app = qt_app()
    page = gui.ProjectPage()
    prepare_project_page(page, tmp_path, monkeypatch)
    page.active_config["hardware"]["benchmark_aggregate_ns_per_day"] = 172.973
    monkeypatch.setattr(
        gui,
        "collect_simulation_progress",
        lambda *_: simulation_snapshot(step=26_772_000, percent=49.51, status="ok"),
    )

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
    times = iter([0.0, 10.0, 15.0, 71.0])
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_: next(snapshots))
    monkeypatch.setattr(gui, "time", SimpleNamespace(monotonic=lambda: next(times)))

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


def test_project_page_expires_when_log_is_unreadable_from_first_tick(
    tmp_path, monkeypatch,
):
    app = qt_app()
    page = gui.ProjectPage()
    prepare_project_page(page, tmp_path, monkeypatch)
    unreadable = simulation_snapshot(
        step=0, percent=0, status="temporarily_unreadable",
    )
    times = iter([0.0, 60.0])
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_: unreadable)
    monkeypatch.setattr(gui, "time", SimpleNamespace(monotonic=lambda: next(times)))

    page._update_progress()
    assert "正在校准" in page.progress.format()
    assert "进度日志暂被写入或占用" in page.wall_time_label.text()
    page._update_progress()
    assert "进度暂不可读" in page.progress.format()
    assert "距上次可信进度 60 秒" in page.wall_time_label.text()
    page.deleteLater()
    app.processEvents()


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
    monkeypatch.setattr(gui, "time", SimpleNamespace(monotonic=lambda: next(times)))

    window._update_resume_progress()
    assert "正在校准" in window.resume_progress.format()
    window._update_resume_progress()
    window._update_resume_progress()
    assert "00:01:15" in window.resume_progress.format()
    window._update_resume_progress()
    assert "进度暂不可读" in window.resume_status.text()
    window.deleteLater()
    app.processEvents()
