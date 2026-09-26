"""Shared pytest process fixtures."""

from __future__ import annotations

import os

import pytest


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def keep_qapplication_alive():
    """Keep one Qt application alive across GUI test modules.

    PySide can terminate the interpreter when a destroyed QApplication is
    recreated later in the same process.  Holding the session instance also
    matches the real AutoGMX GUI, which owns one application for its lifetime.
    """
    try:
        from PySide6.QtWidgets import QApplication
    except ModuleNotFoundError:
        yield None
        return
    application = QApplication.instance() or QApplication([])
    yield application
    application.processEvents()
