"""Create the real AutoGMX main window during post-install verification."""

from __future__ import annotations

import json
import os
import sys
import traceback


def main() -> int:
    try:
        from PySide6.QtCore import QLibraryInfo, qVersion
        from PySide6.QtWidgets import QApplication
        from app.gui.main_window import MainWindow
        from app.gui.theme import apply_theme, cjk_font_status

        arguments = ["autogmx-gui-probe"]
        if sys.platform == "win32":
            arguments.extend(["-platform", "windows"])
        elif (
            (os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"))
            and os.environ.get("DISPLAY")
        ):
            arguments.extend(["-platform", "xcb"])
        elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            arguments.extend(["-platform", "offscreen"])

        app = QApplication(arguments)
        app.setApplicationName("AutoGMX GUI verification")
        apply_theme(app)
        font_status = cjk_font_status(app)
        # The installer checks analysis dependencies separately. Leave the
        # startup probes idle so closeEvent can close this verification window.
        window = MainWindow(open_project=True, start_background_checks=False)
        window.show()
        app.processEvents()
        result = {
            "ok": bool(window.isVisible()) and bool(font_status["ok"]),
            "qt_version": qVersion(),
            "platform": app.platformName(),
            "plugin_path": QLibraryInfo.path(QLibraryInfo.PluginsPath),
            "window_title": window.windowTitle(),
            "cjk_font_ok": bool(font_status["ok"]),
            "cjk_font_family": str(font_status["family"]),
            "cjk_sample": str(font_status["sample"]),
        }
        window.close()
        app.processEvents()
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 2
    except Exception:
        traceback.print_exc(file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
