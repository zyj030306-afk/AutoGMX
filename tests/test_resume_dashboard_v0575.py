"""Homepage resume tasks must use the normal MD telemetry dashboard."""

from __future__ import annotations

import os
import time
import json

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QProcess
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QSplitter

from app.gui import main_window as gui
from workflow.resource_control import ResourceSnapshot
from workflow.progress import SimulationProgress


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _config(project_root) -> dict:
    return {
        "project": {
            "input_structure": str(project_root / "input.pdb"),
            "output_directory": str(project_root),
        },
        "hardware": {
            "gpu_id": 0,
            "cpu_target_percent": 75,
            "memory_limit_gib": 24,
            "gpu_target_percent": 100,
        },
    }


def test_external_resume_opens_runtime_page_and_routes_safe_stop(tmp_path, monkeypatch) -> None:
    app = _app()
    project_root = tmp_path / "md_project"
    config_path = project_root / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("project: {}\n", encoding="utf-8")
    requested: list[bool] = []
    page = gui.ProjectPage()

    page.monitor_external_resume(
        project_root,
        config_path,
        _config(project_root),
        started_at=time.monotonic(),
        stop_callback=lambda: requested.append(True),
    )

    assert page.external_resume_active is True
    assert page.workflow_tabs.currentIndex() == 1
    assert page.project_root == project_root
    assert page.config_path == config_path
    assert page.progress_timer.isActive()
    assert page.stop_button.isEnabled()
    assert page.has_active_workflow()

    page._stop_workflow()
    assert requested == [True]

    monkeypatch.setattr(page, "_update_progress", lambda: None)
    page.finish_external_resume(130, cancelled=True)
    assert page.external_resume_active is False
    assert not page.progress_timer.isActive()
    assert not page.stop_button.isEnabled()
    assert "检查点" in page.stage_label.text()

    page.deleteLater()
    app.processEvents()


def test_runtime_dashboard_formats_cpu_memory_gpu_and_vram(tmp_path, monkeypatch) -> None:
    app = _app()
    page = gui.ProjectPage()
    page.active_config = _config(tmp_path)
    page._last_resource_snapshot = None
    monkeypatch.setattr(
        gui,
        "collect_resource_snapshot",
        lambda _gpu_id: ResourceSnapshot(
            cpu_percent=68.0,
            memory_percent=25.0,
            memory_used_gib=8.0,
            memory_total_gib=32.0,
            gpu_percent=76.0,
            gpu_memory_used_mib=2048.0,
            gpu_memory_total_mib=8192.0,
            gpu_id=0,
        ),
    )

    page._update_resource_usage()
    page._resource_future.result(timeout=5)
    page._update_resource_usage()

    label = page.resource_usage_label.text()
    assert "CPU 68%" in label
    assert "8.0/32.0 GiB" in label
    assert "GPU 0：76%" in label
    assert "显存 2.0/8.0 GiB" in label

    page.deleteLater()
    app.processEvents()


def test_runtime_and_installer_panels_are_mouse_resizable() -> None:
    app = _app()
    page = gui.ProjectPage()

    assert isinstance(page.run_splitter, QSplitter)
    assert page.run_splitter.orientation() == gui.Qt.Vertical
    assert page.run_splitter.count() == 2
    assert not page.run_splitter.childrenCollapsible()
    assert page.run_splitter.handleWidth() >= 8
    assert "拖动" in page.run_splitter.handle(1).toolTip()

    window = gui.MainWindow()
    assert window.statusBar().isSizeGripEnabled()
    assert isinstance(window.analysis_page.analysis_splitter, QSplitter)
    assert not window.analysis_page.analysis_splitter.childrenCollapsible()
    assert isinstance(window.environment_page.environment_splitter, QSplitter)
    assert not window.environment_page.environment_splitter.childrenCollapsible()
    wizard = gui.InstallWizard(window)
    from app.gui.safe_inputs import WheelSafeComboBox

    assert wizard.isSizeGripEnabled()
    installer_splitters = wizard.findChildren(QSplitter, "AdjustablePanelSplitter")
    assert installer_splitters
    assert all(not splitter.childrenCollapsible() for splitter in installer_splitters)
    mode_page = wizard.page(2)
    for name in ("mode", "gromacs_version", "gromacs_acceleration"):
        assert isinstance(getattr(mode_page, name), WheelSafeComboBox)

    wizard.deleteLater()
    window.deleteLater()
    page.deleteLater()
    app.processEvents()


def test_runtime_telemetry_long_text_wraps_inside_scrollable_panel(tmp_path, monkeypatch) -> None:
    from PySide6.QtCore import QPoint, QSettings
    from PySide6.QtGui import QTextOption
    from app.gui.theme import apply_theme

    app = _app()
    old_font, old_palette, old_stylesheet = app.font(), app.palette(), app.styleSheet()
    apply_theme(app)
    # Rendering tests must not restore or overwrite the user's splitter settings.
    monkeypatch.setattr(gui, "QSettings", lambda *_: QSettings(
        str(tmp_path / "layout.ini"), QSettings.IniFormat,
    ))
    page = gui.ProjectPage()
    long_text = (
        "当前阶段：生产期 MD；Step 1,923,000/50,000,000；动力学 6.88%；"
        "CUDA GPU offload 已由 mdrun 日志确认（GPU=短程非键合；CPU=坐标更新/约束）；"
        "工作目录：F:/gromacsWin/autogmx/1/AutoGMX-Source-v0.6.10-optimized-auto-all-environments/"
        "AutoGMX-Source-v0.6.10/md_project/09_md；输出与诊断文件保留。"
    )
    try:
        # The run tab must be visible: hidden QLabel geometry is stale.
        page.workflow_tabs.setCurrentIndex(1)
        page.show()
        page.run_splitter.setSizes([390, 380])
        labels = (page.stage_label, page.physical_time_label, page.wall_time_label,
                  page.resource_usage_label, page.benchmark_status_label)
        for label in labels:
            label.setText(long_text)
        page.log.setPlainText("\n".join(long_text for _ in range(100)))
        scroll = page.telemetry_scroll
        for width, height in ((1160, 900), (1024, 768), (1440, 900), (1160, 900)):
            page.resize(width, height)
            for _ in range(5):
                app.processEvents()
            assert scroll.isVisible()
            assert page.width() == width  # no off-screen minimum-width expansion
            assert scroll.horizontalScrollBar().maximum() == 0
            for label in labels:
                assert label.wordWrap()
                assert label.height() >= label.heightForWidth(label.width())

        # Changing text and font at runtime must also trigger native reflow.
        font = page.benchmark_status_label.font()
        font.setPointSize(14)
        page.benchmark_status_label.setFont(font)
        page.benchmark_status_label.setText(long_text * 8)
        for _ in range(5):
            app.processEvents()
        assert page.benchmark_status_label.height() >= page.benchmark_status_label.heightForWidth(
            page.benchmark_status_label.width(),
        )
        assert scroll.verticalScrollBar().maximum() > 0
        log_bar = page.log.verticalScrollBar()
        log_bar.setValue(10)
        for value in (0, scroll.verticalScrollBar().maximum()):
            scroll.verticalScrollBar().setValue(value)
            app.processEvents()
            assert log_bar.value() == 10
            for button in (page.stop_button, page.restart_button, page.open_report_button):
                assert button.isVisible() and not scroll.isAncestorOf(button)
                assert page.rect().contains(button.mapTo(page, QPoint(0, 0)))
                assert page.rect().contains(button.mapTo(page, button.rect().bottomRight()))
                assert button.width() >= button.sizeHint().width()
        assert page.log.lineWrapMode() == gui.QPlainTextEdit.WidgetWidth
        assert page.log.wordWrapMode() == QTextOption.WrapAtWordBoundaryOrAnywhere
        assert page.log.maximumBlockCount() == 2000

        # Replacing a long diagnostic with a short one removes stale height.
        old_height = scroll.widget().height()
        for label in labels:
            label.setText("运行中")
        for _ in range(5):
            app.processEvents()
        assert scroll.widget().height() < old_height
        assert page.wall_time_label.minimumHeight() >= 34
    finally:
        page.close()
        page.deleteLater()
        app.processEvents()
        app.setFont(old_font)
        app.setPalette(old_palette)
        app.setStyleSheet(old_stylesheet)


def test_runtime_eta_stays_visible_and_keeps_last_valid_value(tmp_path) -> None:
    app = _app()
    page = gui.ProjectPage()
    snapshot = SimulationProgress(
        phase="running", stage="md", stage_label="生产期 MD",
        replica=1, replicas=1, stage_step=2500, stage_total_steps=5000,
        stage_completed_ps=5_000.0, stage_total_ps=10_000.0,
        aggregate_completed_ps=5_000.0, aggregate_total_ps=10_000.0,
        percent=50.0, has_simulation_log=True, simulation_complete=False,
        gpu_requested=True, gpu_confirmed=True, gpu_summary="短程非键合/PME",
    )

    assert page.wall_time_label.wordWrap()
    assert page.wall_time_label.minimumHeight() >= 34
    assert "预计剩余" in page.progress.format()
    assert page._throughput_eta(snapshot, {
        "hardware": {"benchmark_aggregate_ns_per_day": 100.0},
    }) == 4320.0
    assert page._resolve_eta("md", 4320.0) == 4320.0
    assert page._resolve_eta("md", None) == 4320.0
    assert page._resolve_eta("analysis", None) is None

    page.deleteLater()
    app.processEvents()


def test_runtime_progress_ignores_benchmark_until_live_rate_is_calibrated(
    tmp_path, monkeypatch,
) -> None:
    app = _app()
    page = gui.ProjectPage()
    page.project_root = tmp_path
    page.active_config = _config(tmp_path)
    page.active_config["hardware"]["benchmark_aggregate_ns_per_day"] = 100.0
    page.started_at = time.monotonic()
    snapshot = SimulationProgress(
        phase="running", stage="md", stage_label="生产期 MD",
        replica=1, replicas=1, stage_step=2500, stage_total_steps=5000,
        stage_completed_ps=5_000.0, stage_total_ps=10_000.0,
        aggregate_completed_ps=5_000.0, aggregate_total_ps=10_000.0,
        percent=50.0, has_simulation_log=True, simulation_complete=False,
        gpu_requested=True, gpu_confirmed=True, gpu_summary="短程非键合/PME",
    )
    monkeypatch.setattr(page, "_update_resource_usage", lambda: None)
    monkeypatch.setattr(page, "_refresh_benchmark_status", lambda: None)
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_args: snapshot)

    page._update_progress()

    assert page._throughput_eta(snapshot, page.active_config) == 4320.0
    assert page.active_config["hardware"]["benchmark_aggregate_ns_per_day"] == 100.0
    assert "MD 预计剩余 正在校准" in page.progress.format()
    assert "MD 预计剩余：正在校准" in page.wall_time_label.text()
    assert "01:12:00" not in page.wall_time_label.text()

    page.deleteLater()
    app.processEvents()


def test_production_npt_history_is_diagnostic_only_until_live_calibration(
    tmp_path, monkeypatch,
) -> None:
    app = _app()
    page = gui.ProjectPage()
    page.project_root = tmp_path
    page.active_config = _config(tmp_path)
    page.started_at = time.monotonic()
    npt_log = tmp_path / "08_npt" / "replica_001" / "npt.log"
    npt_log.parent.mkdir(parents=True)
    npt_log.write_text("Performance: 100.0 0.24\n", encoding="utf-8")
    snapshot = SimulationProgress(
        phase="running", stage="md", stage_label="生产期 MD",
        replica=1, replicas=1, stage_step=2500, stage_total_steps=5000,
        stage_completed_ps=5_000.0, stage_total_ps=10_000.0,
        aggregate_completed_ps=5_000.0, aggregate_total_ps=10_000.0,
        percent=50.0, has_simulation_log=True, simulation_complete=False,
        gpu_requested=True, gpu_confirmed=True, gpu_summary="短程非键合/PME",
    )
    monkeypatch.setattr(page, "_update_resource_usage", lambda: None)
    monkeypatch.setattr(page, "_refresh_benchmark_status", lambda: None)
    monkeypatch.setattr(gui, "collect_simulation_progress", lambda *_args: snapshot)

    page._update_progress()

    assert page._historical_eta(snapshot) == 4320.0
    assert "MD 预计剩余 正在校准" in page.progress.format()
    assert "MD 预计剩余：正在校准" in page.wall_time_label.text()
    assert "01:12:00" not in page.wall_time_label.text()

    page.deleteLater()
    app.processEvents()


def test_failed_old_benchmark_report_labels_historical_speed_as_diagnostic(tmp_path) -> None:
    app = _app()
    page = gui.ProjectPage()
    page.project_root = tmp_path
    page.active_config = _config(tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "gromacs_benchmark.json").write_text(json.dumps({
        "status": "FALLBACK",
        "best": None,
        "detail": "旧测速未得到 Performance",
    }), encoding="utf-8")

    page._refresh_benchmark_status()

    assert "已有 MD/NPT 历史速度" in page.benchmark_status_label.text()
    assert "无法读取" not in page.benchmark_status_label.text()

    page.deleteLater()
    app.processEvents()


def test_checkpoint_resume_reuses_existing_benchmark_for_immediate_eta(tmp_path) -> None:
    app = _app()
    page = gui.ProjectPage()
    page.project_root = tmp_path
    page.active_config = _config(tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    (reports / "gromacs_benchmark_progress.json").write_text(
        json.dumps({"status": "SKIPPED_RESUME", "detail": "已有 .cpt，跳过测速"}),
        encoding="utf-8",
    )
    (reports / "gromacs_benchmark.json").write_text(json.dumps({
        "best": {
            "ns_per_day": 125.0,
            "mpi_ranks": 1,
            "openmp_threads": 8,
            "gpu_policy_label": "GPU 优先",
            "command": ["gmx", "mdrun"],
            "hardware": {"use_gpu": True},
        },
        "recommended_hardware": {
            "use_gpu": True,
            "mpi_ranks": 1,
            "openmp_threads": 8,
        },
    }), encoding="utf-8")

    page._refresh_benchmark_status()

    hardware = page.active_config["hardware"]
    assert hardware["benchmark_ns_per_day"] == 125.0
    assert hardware["benchmark_aggregate_ns_per_day"] == 125.0

    page.deleteLater()
    app.processEvents()


def test_home_resume_launcher_switches_to_md_dashboard(tmp_path, monkeypatch) -> None:
    app = _app()
    project_root = tmp_path / "md_project"
    config_path = project_root / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text("project: {}\n", encoding="utf-8")
    config = _config(project_root)
    window = gui.MainWindow()

    class Signal:
        def __init__(self) -> None:
            self.callbacks: list = []

        def connect(self, callback) -> None:
            self.callbacks.append(callback)

    class FakeProcess:
        NotRunning = 0
        Running = 2
        MergedChannels = 1

        def __init__(self, _parent=None) -> None:
            self.readyReadStandardOutput = Signal()
            self.finished = Signal()
            self.errorOccurred = Signal()
            self._state = self.NotRunning
            self.started = Signal()
            self.command: tuple[str, list[str]] | None = None

        def setWorkingDirectory(self, _path: str) -> None:  # noqa: N802 - Qt API
            pass

        def setProcessChannelMode(self, _mode) -> None:  # noqa: N802 - Qt API
            pass

        def start(self, program: str, arguments: list[str]) -> None:
            self.command = (program, arguments)
            self._state = self.Running

        def state(self):
            return self._state

    monkeypatch.setattr(gui, "load_config", lambda _path: config)
    monkeypatch.setattr(gui, "QProcess", FakeProcess)

    window._start_resumed_project(config_path)

    assert window.main_tabs.currentWidget() is window.project_page
    assert window.project_page.workflow_tabs.currentIndex() == 1
    assert window.project_page.external_resume_active
    assert window.resume_process is not None
    assert window.resume_process.command is not None

    window.resume_timer.stop()
    monkeypatch.setattr(window.project_page, "_update_progress", lambda: None)
    window.project_page.finish_external_resume(130, cancelled=True)
    window.resume_process = None
    window.deleteLater()
    app.processEvents()


def test_main_window_keeps_tabs_and_blocks_close_for_home_resume(monkeypatch) -> None:
    app = _app()
    window = gui.MainWindow()
    assert window.main_tabs.currentWidget() is not None

    class ActiveResume:
        @staticmethod
        def state():
            return QProcess.Running

    window.resume_process = ActiveResume()
    warnings: list[tuple] = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: warnings.append(args))
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    assert warnings
    window.resume_process = None
    window.deleteLater()
    app.processEvents()


def test_failed_resume_process_start_restores_gui_and_close_guard(tmp_path, monkeypatch) -> None:
    app = _app()
    project_root = tmp_path / "md_project"
    config_path = project_root / "config" / "project.yaml"
    config_path.parent.mkdir(parents=True)
    window = gui.MainWindow()
    window.resume_process = QProcess(window)
    window.project_page.monitor_external_resume(
        project_root,
        config_path,
        _config(project_root),
        started_at=time.monotonic(),
        stop_callback=window._stop_resumed_project,
    )
    monkeypatch.setattr(window.project_page, "_update_progress", lambda: None)
    messages: list[tuple] = []
    monkeypatch.setattr(gui.QMessageBox, "critical", lambda *args: messages.append(args))

    window._resume_process_error(QProcess.ProcessError.FailedToStart)

    assert window.resume_process is None
    assert not window.project_page.external_resume_active
    assert window.resume_button.isEnabled()
    assert window.resume_scan_button.isEnabled()
    assert not window.resume_stop_button.isEnabled()
    assert messages
    window.deleteLater()
    app.processEvents()


def test_telemetry_is_single_flight_and_discards_previous_run(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from unittest.mock import Mock

    app = _app()
    page = gui.ProjectPage()
    page.active_config = _config(tmp_path)
    previous, current = Future(), Future()
    submit = Mock(side_effect=[previous, current])
    monkeypatch.setattr(gui._RESOURCE_POOL, "submit", submit)
    page._update_resource_usage()
    page._update_resource_usage()
    assert submit.call_count == 1
    page.started_at += 1
    previous.set_result(ResourceSnapshot(73, None, None, None, None, None, None, None))
    page._update_resource_usage()
    assert submit.call_count == 2 and "73%" not in page.resource_usage_label.text()
    current.set_result(ResourceSnapshot(51, None, None, None, None, None, None, None))
    page._update_resource_usage()
    assert "51%" in page.resource_usage_label.text()
    page.deleteLater()
    app.processEvents()
