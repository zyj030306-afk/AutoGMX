"""PySide6 desktop launcher."""

from __future__ import annotations

import datetime
import os
import sys
import traceback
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


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
        from .gui.main_window import MainWindow
        from .gui.theme import apply_theme
        app = QApplication([sys.argv[0], *(argv or [])])
        app.setApplicationName("AutoGMX GROMACS MD Studio")
        apply_theme(app)
        window = MainWindow(open_project="--new-project" in (argv or []))
        window.show()
        return app.exec()
    except Exception:
        report = traceback.format_exc()
        print("AutoGMX 图形主界面初始化失败：", file=sys.stderr)
        sys.stderr.write(report)
        _append_error_log(report)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
