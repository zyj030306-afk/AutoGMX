"""Contract tests for wheel-safe GUI input controls (v0.6.27)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QLineEdit, QSpinBox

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


