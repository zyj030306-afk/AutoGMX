"""Regression coverage for the visible AutoGMX version in the main title."""

from __future__ import annotations


def test_main_window_title_includes_single_source_version(
    keep_qapplication_alive,
) -> None:
    from app.gui.main_window import MainWindow
    import version

    window = MainWindow()
    assert window.windowTitle() == (
        f"AutoGMX GROMACS MD Studio · v{version.__version__}"
    )
    window.deleteLater()
    keep_qapplication_alive.processEvents()
