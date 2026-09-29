"""Contract tests for wheel-safe GUI input controls (v0.6.27)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, qVersion
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QLineEdit,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from app.gui.restart_support import control_value, hydrate_restart_controls, set_control_value
from app.gui.safe_inputs import (
    WheelSafeComboBox,
    WheelSafeDoubleSpinBox,
    WheelSafeSpinBox,
)


def send_wheel(widget, *, angle_y=-120, pixel_y=0, modifiers=Qt.KeyboardModifier.NoModifier):
    local = QPointF(widget.width() / 2, widget.height() / 2)
    global_pos = QPointF(widget.mapToGlobal(local.toPoint()))
    event = QWheelEvent(
        local, global_pos, QPoint(0, pixel_y), QPoint(0, angle_y),
        Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False,
    )
    QApplication.sendEvent(widget, event)
    return event


@pytest.mark.parametrize(
    ("control_type", "initial"),
    [(WheelSafeSpinBox, 5000), (WheelSafeDoubleSpinBox, 300.0)],
)
def test_spin_controls_ignore_focused_and_unfocused_wheel_input(control_type, initial, keep_qapplication_alive):
    control = control_type()
    control.setRange(0, initial * 2)
    control.setValue(initial)
    control.show()
    control.resize(120, 40)
    assert control.focusPolicy() == Qt.FocusPolicy.StrongFocus
    spy = QSignalSpy(control.valueChanged)
    cases = [
        {"angle_y": 120}, {"angle_y": -120}, {"angle_y": 30},
        {"angle_y": -30}, {"pixel_y": 1},
        {"angle_y": 120, "modifiers": Qt.KeyboardModifier.ShiftModifier},
    ]
    for focused in (True, False):
        if focused:
            control.setFocus()
            QTest.qWait(0)
            assert control.hasFocus()
        else:
            control.clearFocus()
            QTest.qWait(0)
            assert not control.hasFocus()
        for case in cases:
            for _ in range(50):
                event = send_wheel(control, **case)
                assert event.isAccepted() is False
            assert control.value() == initial
            assert spy.count() == 0


def test_combo_control_ignores_wheel_input_without_selection_signals(keep_qapplication_alive):
    control = WheelSafeComboBox()
    control.addItems(["zero", "one", "two", "three"])
    control.setCurrentIndex(2)
    control.show()
    control.resize(120, 40)
    assert control.focusPolicy() == Qt.FocusPolicy.StrongFocus
    index_spy = QSignalSpy(control.currentIndexChanged)
    text_spy = QSignalSpy(control.currentTextChanged)
    cases = [
        {"angle_y": 120}, {"angle_y": -120}, {"angle_y": 30},
        {"angle_y": -30}, {"pixel_y": 1},
        {"angle_y": 120, "modifiers": Qt.KeyboardModifier.ShiftModifier},
    ]
    for focused in (True, False):
        if focused:
            control.setFocus()
            QTest.qWait(0)
            assert control.hasFocus()
        else:
            control.clearFocus()
            QTest.qWait(0)
            assert not control.hasFocus()
        for case in cases:
            event = send_wheel(control, **case)
            assert event.isAccepted() is False
            assert control.currentIndex() == 2
            assert control.currentText() == "two"
            assert index_spy.count() == 0
            assert text_spy.count() == 0


WHEEL_EDGE_CASES = (
    {"angle_y": 0}, {"angle_y": 1}, {"angle_y": -1},
    {"angle_y": 0, "pixel_y": 1}, {"angle_y": 0, "pixel_y": -1},
)


def _edge_case_control(control_type, initial):
    control = control_type()
    if isinstance(control, QComboBox):
        control.addItems(["zero", "one", "two", "three"])
        control.setCurrentIndex(initial)
    else:
        control.setRange(0, initial * 2)
        control.setValue(initial)
    control.resize(120, 40)
    control.show()
    return control


@pytest.mark.parametrize(
    ("control_type", "initial", "signal_name"),
    [
        (WheelSafeSpinBox, 5000, "valueChanged"),
        (WheelSafeDoubleSpinBox, 300.0, "valueChanged"),
        (WheelSafeComboBox, 2, "currentIndexChanged"),
    ],
)
def test_safe_controls_ignore_enabled_zero_small_and_pixel_wheel_input(
    control_type, initial, signal_name, keep_qapplication_alive,
):
    control = _edge_case_control(control_type, initial)
    spy = QSignalSpy(getattr(control, signal_name))
    for case in WHEEL_EDGE_CASES:
        event = send_wheel(control, **case)
        assert event.isAccepted() is False
        assert (control.currentIndex() if isinstance(control, QComboBox) else control.value()) == initial
        assert spy.count() == 0


@pytest.mark.parametrize(
    ("control_type", "initial", "signal_name"),
    [
        (WheelSafeSpinBox, 5000, "valueChanged"),
        (WheelSafeDoubleSpinBox, 300.0, "valueChanged"),
        (WheelSafeComboBox, 2, "currentIndexChanged"),
    ],
)
def test_safe_controls_ignore_disabled_zero_small_and_pixel_wheel_input(
    control_type, initial, signal_name, keep_qapplication_alive,
):
    control = _edge_case_control(control_type, initial)
    spy = QSignalSpy(getattr(control, signal_name))
    control.setEnabled(False)
    for case in WHEEL_EDGE_CASES:
        send_wheel(control, **case)
    assert (control.currentIndex() if isinstance(control, QComboBox) else control.value()) == initial
    assert spy.count() == 0


def test_safe_spin_and_combo_preserve_intentional_native_edits(keep_qapplication_alive):
    spin = WheelSafeSpinBox()
    spin.setRange(0, 100)
    spin.setValue(10)
    spin.resize(120, 40)
    spin.show()
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(spin.lineEdit(), "42")
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Return)
    assert spin.value() == 42
    QTest.keyClick(spin, Qt.Key.Key_Up)
    assert spin.value() == 43
    QTest.keyClick(spin, Qt.Key.Key_Down)
    assert spin.value() == 42
    QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=QPoint(spin.width() - 5, 8))
    assert spin.value() == 43

    combo = WheelSafeComboBox()
    combo.addItems([f"item {index}" for index in range(30)])
    combo.setMaxVisibleItems(4)
    combo.setCurrentIndex(0)
    combo.resize(120, 40)
    combo.show()
    spy = QSignalSpy(combo.currentIndexChanged)
    combo.showPopup()
    keep_qapplication_alive.processEvents()
    view = combo.view()
    target = view.model().index(3, 0)
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(target).center())
    assert combo.currentIndex() == 3
    assert spy.count() == 1
    combo.showPopup()
    keep_qapplication_alive.processEvents()
    scrollbar = view.verticalScrollBar()
    view.setFixedHeight(80)
    keep_qapplication_alive.processEvents()
    scrollbar.setValue(0)
    event = send_wheel(view.viewport(), angle_y=-120)
    keep_qapplication_alive.processEvents()
    assert event.isAccepted()
    assert scrollbar.value() > 0
    combo.hidePopup()


def test_ignored_wheel_is_expected_to_propagate_to_parent_scroll_area(keep_qapplication_alive):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    spin = WheelSafeSpinBox()
    spin.setRange(0, 100)
    spin.setValue(50)
    layout.addWidget(spin)
    for _ in range(80):
        layout.addWidget(QWidget())
    scroll.setWidget(content)
    scroll.resize(240, 140)
    scroll.show()
    keep_qapplication_alive.processEvents()
    before = scroll.verticalScrollBar().value()
    event = send_wheel(spin, angle_y=-120)
    keep_qapplication_alive.processEvents()
    assert spin.value() == 50
    assert event.isAccepted() is False
    if QApplication.platformName() == "offscreen" and qVersion() == "6.11.2":
        pytest.xfail("Qt 6.11.2 offscreen does not propagate ignored child wheel events to QScrollArea")
    assert scroll.verticalScrollBar().value() != before


def test_analysis_frame_cap_wheel_keeps_balanced_profile_and_reproduction_scroll_contract(
    monkeypatch, keep_qapplication_alive,
):
    from app.gui.main_window import AnalysisPage

    monkeypatch.setattr(AnalysisPage, "_check_analysis_environment", lambda _self: None)
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    page = AnalysisPage()
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setWidget(page)
    scroll.resize(320, 180)
    scroll.show()
    keep_qapplication_alive.processEvents()
    balanced = page.analysis_execution_profile.findData(5000)
    page.analysis_execution_profile.setCurrentIndex(balanced)
    page.max_analysis_frames.setValue(5000)
    before = scroll.verticalScrollBar().value()
    event = send_wheel(page.max_analysis_frames, angle_y=-120)
    keep_qapplication_alive.processEvents()
    assert page.max_analysis_frames.value() == 5000
    assert page.analysis_execution_profile.currentData() == 5000
    assert event.isAccepted() is False
    if QApplication.platformName() == "offscreen" and qVersion() == "6.11.2":
        page.deleteLater()
        pytest.xfail("Qt 6.11.2 offscreen does not propagate ignored child wheel events to QScrollArea")
    assert scroll.verticalScrollBar().value() != before
    page.deleteLater()


def test_heme_panel_uses_wheel_safe_production_controls(keep_qapplication_alive):
    from app.gui.heme_panel import HemeWorkflowPanel

    panel = HemeWorkflowPanel()
    expected = {
        "heme_type": WheelSafeComboBox, "oxidation": WheelSafeComboBox,
        "spin": WheelSafeComboBox, "coordination": WheelSafeComboBox,
        "multiplicity": WheelSafeSpinBox, "confirmed_ph": WheelSafeDoubleSpinBox,
        "qmmm_charge": WheelSafeSpinBox, "qmmm_multiplicity": WheelSafeSpinBox,
        "qmmm_method": WheelSafeComboBox, "mechanistic_class": WheelSafeComboBox,
        "electron_donor": WheelSafeComboBox, "oxidant_source": WheelSafeComboBox,
        "catalytic_state": WheelSafeComboBox,
    }
    for name, control_type in expected.items():
        assert isinstance(getattr(panel, name), control_type)
    panel.deleteLater()


def test_safe_controls_preserve_restart_support_type_handling(keep_qapplication_alive):
    combo = WheelSafeComboBox()
    combo.addItem("Alpha", "alpha")
    combo.addItem("Beta", "beta")
    combo.setCurrentIndex(1)
    spin = WheelSafeSpinBox()
    spin.setRange(0, 10000)
    spin.setValue(5000)
    double_spin = WheelSafeDoubleSpinBox()
    double_spin.setRange(0.0, 1000.0)
    double_spin.setValue(300.0)

    assert isinstance(combo, QComboBox)
    assert isinstance(spin, QSpinBox)
    assert isinstance(double_spin, QDoubleSpinBox)
    assert combo.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert spin.focusPolicy() == Qt.FocusPolicy.StrongFocus
    assert double_spin.focusPolicy() == Qt.FocusPolicy.StrongFocus

    combo_value = control_value(combo)
    set_control_value(combo, combo_value)
    assert control_value(combo) == "beta"
    assert combo.currentData() == "beta"

    spin_value = control_value(spin)
    set_control_value(spin, spin_value)
    assert control_value(spin) == 5000

    double_spin_value = control_value(double_spin)
    set_control_value(double_spin, double_spin_value)
    assert control_value(double_spin) == 300.0


def test_safe_controls_survive_restart_hydration_with_native_types(keep_qapplication_alive):
    combo_names = {
        "timestep", "rmsd_reference_mode", "cpu_limit_mode", "memory_limit_mode",
        "benchmark_goal", "duration_unit", "duration_preset",
    }
    spin_names = {
        "em_steps", "replicas", "random_seed", "cpu_limit_value", "gpu_device",
        "gpu_target_percent", "benchmark_steps", "max_parallel_replicas",
    }
    double_names = {
        "temperature", "pressure", "em_force_tolerance", "nvt_time", "npt_time",
        "trajectory_interval", "energy_interval", "memory_limit_value", "duration_value",
    }
    check_names = {
        "hmr", "equilibration_restraints", "production_restraints", "require_stable_npt",
        "gpu", "auto_benchmark", "benchmark_cuda_graphs", "production_cuda_graphs",
    }
    page = SimpleNamespace(**{
        **{name: WheelSafeComboBox() for name in combo_names},
        **{name: WheelSafeSpinBox() for name in spin_names},
        **{name: WheelSafeDoubleSpinBox() for name in double_names},
        **{name: QCheckBox() for name in check_names},
        "production_restraint_reason": QLineEdit(),
    })
    page.timestep.addItem("2 fs", 2.0)
    page.rmsd_reference_mode.addItem("average", "average")
    page.cpu_limit_mode.addItem("percent", "percent")
    page.memory_limit_mode.addItem("GiB", "gib")
    page.benchmark_goal.addItem("balanced", "balanced")
    page.duration_unit.addItem("ns", "ns")
    page.duration_preset.addItem("custom", "custom")

    config = {
        "simulation": {
            "temperature_K": 310.5, "pressure_bar": 1.2, "timestep_fs": 2.0,
            "mass_repartition_factor": 3.0, "minimization_steps": 1234,
            "em_force_tolerance_kj_mol_nm": 987.6, "nvt_time_ps": 500,
            "npt_time_ps": 600, "trajectory_interval_ps": 10, "energy_interval_ps": 20,
            "position_restraints": True, "production_position_restraints": False,
            "production_restraint_reason": "test", "replicas": 4, "random_seed": 42,
            "production_time_ns": 25,
        },
        "analysis": {"rmsd_reference_mode": "average"},
        "equilibration": {"require_stable_before_production": True},
        "hardware": {
            "cpu_limit_mode": "percent", "cpu_limit_value": 75,
            "memory_limit_mode": "gib", "memory_limit_value": 12.5, "use_gpu": True,
            "gpu_id": 1, "gpu_target_percent": 80, "auto_benchmark": True,
            "benchmark_steps": 200, "benchmark_goal": "balanced", "max_parallel_replicas": 2,
            "benchmark_cuda_graphs": True, "cuda_graphs": False,
        },
    }

    displayed = hydrate_restart_controls(page, config)

    assert isinstance(page.timestep, QComboBox)
    assert isinstance(page.em_steps, QSpinBox)
    assert isinstance(page.temperature, QDoubleSpinBox)
    assert control_value(page.timestep) == 2.0
    assert control_value(page.em_steps) == 1234
    assert control_value(page.temperature) == 310.5
    assert displayed["timestep"] == 2.0
    assert displayed["em_steps"] == 1234
    assert displayed["temperature"] == 310.5


