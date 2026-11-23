"""PySide6 desktop launcher."""

from __future__ import annotations

import datetime
import faulthandler
import os
import sys
import tempfile
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def error_log_path() -> Path:
    """Single, findable app error log under the runtime prefix."""
    prefix = os.environ.get("AUTOGMX_RUNTIME_PREFIX")
    base = Path(prefix) if prefix else Path(__file__).resolve().parents[1] / "runtime"
    return base / "logs" / "autogmx.log"


def _append_error_log(text: str) -> None:
    try:
        log = error_log_path()
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"\n[{datetime.datetime.now().isoformat()}] GUI 启动失败：\n{text}\n")
    except OSError:
        pass


@contextmanager
def _capture_gui_faults() -> Iterator[None]:
    """Keep one independent fault log open throughout the GUI lifetime."""
    directory = error_log_path().parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="wb", dir=directory, prefix=f"gui-fault-{os.getpid()}-", suffix=".log", delete=False,
        )
    except OSError:
        yield
        return

    path = Path(handle.name)
    previously_enabled = faulthandler.is_enabled()
    try:
        with handle:
            faulthandler.enable(file=handle)
            try:
                yield
            finally:
                if previously_enabled and sys.stderr is not None:
                    faulthandler.enable(file=sys.stderr)
                else:
                    faulthandler.disable()
    finally:
        try:
            if path.stat().st_size == 0:
                path.unlink()
        except OSError:
            pass


def _run_gui(argv: list[str]) -> int:
    from PySide6.QtWidgets import QApplication

    from .gui.main_window import MainWindow
    from .gui.theme import apply_theme

    project = None
    if "--prepared-md" in argv:
        index = argv.index("--prepared-md")
        if index + 1 >= len(argv):
            raise ValueError("--prepared-md requires a project path")
        project = Path(argv[index + 1])
        argv = [*argv[:index], *argv[index + 2:]]
    app = QApplication([sys.argv[0], *argv])
    app.setApplicationName("AutoGMX GROMACS MD Studio")
    apply_theme(app)
    window = MainWindow(open_project="--new-project" in argv)
    if project is not None and window.prepared_md_page is not None:
        window.prepared_md_page.open_project(project)
        window.main_tabs.setCurrentWidget(window.prepared_md_page)
    window.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    try:
        with _capture_gui_faults():
            return _run_gui(argv or [])
    except Exception:
        report = traceback.format_exc()
        _append_error_log(report)
        if sys.stderr is not None:
            print("AutoGMX 图形主界面初始化失败：", file=sys.stderr)
            sys.stderr.write(report)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
