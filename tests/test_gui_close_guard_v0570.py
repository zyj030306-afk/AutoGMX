"""The main window must not destroy an active workflow QProcess."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from app.gui import main_window as gui


def test_window_close_is_blocked_while_md_workflow_is_active(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    window = gui.MainWindow()
    monkeypatch.setattr(window.project_page, "has_active_workflow", lambda: True)
    warnings: list[tuple] = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *args: warnings.append(args))
    event = QCloseEvent()

    window.closeEvent(event)

    assert not event.isAccepted()
    assert warnings
    monkeypatch.setattr(window.project_page, "has_active_workflow", lambda: False)
    window.deleteLater()
    app.processEvents()
