"""WSLg GUI launch must not expose a terminal and must avoid missing Wayland plugins."""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_windows_to_wsl_launcher_uses_no_console_creation_flag():
    source = (ROOT / "launcher.py").read_text(encoding="utf-8")
    assert 'creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)' in source
    assert 'base = [wsl, "-d", distribution, "--exec"]' in source


def test_visual_launcher_hides_non_frozen_child_console_too():
    source = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    assert 'subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0' in source
    assert "FROZEN and os.name" not in source


def test_runtime_and_environment_wsl_calls_are_hidden_too():
    runner = (ROOT / "workflow" / "runner.py").read_text(encoding="utf-8")
    backend = (ROOT / "workflow" / "wsl_backend.py").read_text(encoding="utf-8")
    installer = (ROOT / "installer" / "common.py").read_text(encoding="utf-8")
    discovery = (ROOT / "installer" / "wsl_support.py").read_text(encoding="utf-8")
    assert 'process_options["creationflags"] = subprocess.CREATE_NO_WINDOW' in runner
    assert 'kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)' in backend
    assert 'process_options["creationflags"] = subprocess.CREATE_NO_WINDOW' in installer
    assert 'process_options["creationflags"] = subprocess.CREATE_NO_WINDOW' in discovery
    # The explicit “打开 WSL 终端” button remains interactive by design; only
    # captured background work is hidden.
    assert "not interactive" in installer


def test_wsl_gui_and_probe_choose_xcb_instead_of_wayland():
    launcher = (ROOT / "launcher.py").read_text(encoding="utf-8")
    probe = (ROOT / "installer" / "gui_probe.py").read_text(encoding="utf-8")
    assert 'env["QT_QPA_PLATFORM"] = "xcb"' in launcher
    assert 'arguments.extend(["-platform", "xcb"])' in probe
