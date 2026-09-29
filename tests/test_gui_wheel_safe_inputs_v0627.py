"""Contract tests for wheel-safe GUI input controls (v0.6.27)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QSpinBox

from app.gui.restart_support import control_value, set_control_value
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


