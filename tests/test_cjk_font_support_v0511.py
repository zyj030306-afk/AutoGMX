"""WSL/Linux GUI distributions must contain and verify real Chinese glyphs."""

from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_linux_environments_install_noto_cjk_but_windows_uses_system_fonts():
    linux_full = (ROOT / "environment.yml").read_text(encoding="utf-8")
    linux_python = (ROOT / "environment-python.yml").read_text(encoding="utf-8")
    windows_python = (ROOT / "environment-python-win.yml").read_text(encoding="utf-8")
    assert "font-ttf-noto-cjk=2.004" in linux_full
    assert "font-ttf-noto-cjk=2.004" in linux_python
    assert "font-ttf-noto-cjk" not in windows_python


def test_theme_loads_conda_or_windows_cjk_fonts_and_checks_glyphs():
    source = (ROOT / "app" / "gui" / "theme.py").read_text(encoding="utf-8")
    assert 'Path("/mnt/c/Windows/Fonts")' in source
    assert 'Path(sys.prefix) / "fonts"' in source
    assert "QFontDatabase.addApplicationFont" in source
    assert "inFontUcs4" in source
    assert "configure_cjk_font(app)" in source


def test_post_install_and_wsl_launch_checks_reject_missing_chinese_glyphs():
    probe = (ROOT / "installer" / "gui_probe.py").read_text(encoding="utf-8")
    launcher = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    assert 'bool(window.isVisible()) and bool(font_status["ok"])' in probe
    assert '"cjk_font_ok"' in probe
    assert "cjk_font_status(app)['ok']" in launcher
