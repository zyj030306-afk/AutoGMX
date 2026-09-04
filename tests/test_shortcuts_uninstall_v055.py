"""Launcher/shortcut/uninstall builders and the uninstaller (0.5.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

import uninstall
from installer import shortcuts


# --- pure content / command builders ---------------------------------------

def test_windows_launch_cmd_content():
    text = shortcuts.windows_launch_cmd_content(
        ["C:\\env\\pythonw.exe", "C:\\app\\launcher.py", "gui"], "C:\\app", "C:\\rt\\logs\\autogmx.log",
    )
    assert 'cd /d "C:\\app"' in text
    assert '"C:\\env\\pythonw.exe" "C:\\app\\launcher.py" "gui"' in text
    assert '>> "C:\\rt\\logs\\autogmx.log" 2>&1' in text


def test_windows_launcher_vbs_content():
    vbs = shortcuts.windows_launcher_vbs_content("C:\\rt\\AutoGMX-launch.cmd")
    assert 'WScript.Shell' in vbs and ', 0, False' in vbs and "AutoGMX-launch.cmd" in vbs


def test_linux_desktop_entry_content():
    entry = shortcuts.linux_desktop_entry_content("/rt/autogmx-launch.sh")
    assert entry.startswith("[Desktop Entry]")
    assert "Exec=/rt/autogmx-launch.sh" in entry and "Terminal=false" in entry


def test_windows_shortcut_powershell():
    ps = shortcuts.windows_shortcut_powershell(
        "C:\\U\\Desktop\\AutoGMX.lnk", "wscript.exe", '"C:\\rt\\Start-AutoGMX.vbs"', "C:\\rt",
    )
    assert "CreateShortcut('C:\\U\\Desktop\\AutoGMX.lnk')" in ps
    assert "$s.TargetPath = 'wscript.exe'" in ps and "$s.Save()" in ps


def test_windows_uninstall_cmd_content():
    text = shortcuts.windows_uninstall_cmd_content("C:\\env\\python.exe", "C:\\app", "C:\\rt")
    assert '"C:\\env\\python.exe" "C:\\app\\uninstall.py"' in text
    assert "--no-runtime-delete" in text
    assert 'rmdir /s /q "C:\\rt"' in text


def test_uninstall_registry_commands():
    cmds = shortcuts.uninstall_registry_commands(Path("C:/rt"), "0.5.5", 'cmd /c "C:\\rt\\Uninstall-AutoGMX.cmd"')
    joined = [" ".join(c) for c in cmds]
    assert any("DisplayName" in c and "AutoGMX Molecular Dynamics Studio" in c for c in joined)
    assert any("UninstallString" in c and "Uninstall-AutoGMX.cmd" in c for c in joined)
    assert all(r"HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\AutoGMX" in c for c in joined)


# --- filesystem actions -----------------------------------------------------

def test_write_launcher_scripts_linux(tmp_path):
    scripts = shortcuts.write_launcher_scripts(
        tmp_path / "rt", ["python", "launcher.py", "gui"], tmp_path / "app",
        tmp_path / "rt" / "logs" / "autogmx.log", windows=False,
    )
    sh = Path(scripts["sh"])
    assert sh.is_file()
    body = sh.read_text(encoding="utf-8")
    assert body.startswith("#!/usr/bin/env bash")
    assert "exec python launcher.py gui" in body and "autogmx.log" in body


def test_create_linux_desktop_entry(tmp_path):
    sh = tmp_path / "autogmx-launch.sh"
    sh.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    entry = shortcuts.create_linux_desktop_entry(sh, home=tmp_path)
    assert entry is not None
    assert Path(entry).is_file() and Path(entry).name == "autogmx.desktop"


def test_register_windows_uninstall_uses_run():
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    ok = shortcuts.register_windows_uninstall(Path("C:/rt"), "0.5.5", "cmd /c x", run=fake_run)
    assert ok is True
    assert calls and all(c[0] == "reg" and c[1] == "add" for c in calls)


# --- uninstaller ------------------------------------------------------------

def test_refuse_dangerous_paths():
    with pytest.raises(SystemExit):
        uninstall._refuse_dangerous(Path("/"))
    with pytest.raises(SystemExit):
        uninstall._refuse_dangerous(Path.home())


def test_remove_profile_block(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    from installer.path_configurator import append_to_profile
    activate = str(tmp_path / "rt" / "install" / "activate-autogmx.sh")
    bashrc = tmp_path / ".bashrc"
    bashrc.write_text("export FOO=1\n", encoding="utf-8")
    append_to_profile(activate, bashrc)
    assert "AutoGMX PATH" in bashrc.read_text(encoding="utf-8")
    changed = uninstall._remove_profile_block()
    assert str(bashrc) in changed
    text = bashrc.read_text(encoding="utf-8")
    assert "AutoGMX PATH" not in text and "export FOO=1" in text


def test_command_uninstall_keeps_runtime_with_flag(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    prefix = tmp_path / "software" / "runtime"
    prefix.mkdir(parents=True)
    (prefix / "keep.txt").write_text("x", encoding="utf-8")
    apps = tmp_path / ".local" / "share" / "applications"
    apps.mkdir(parents=True)
    (apps / "autogmx.desktop").write_text("[Desktop Entry]\n", encoding="utf-8")
    args = type("A", (), {"prefix": str(prefix), "yes": True, "no_runtime_delete": True})()
    assert uninstall.command_uninstall(args) == 0
    assert prefix.is_dir()  # runtime kept
    assert not (apps / "autogmx.desktop").is_file()  # desktop entry removed


def test_command_uninstall_removes_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    prefix = tmp_path / "software" / "runtime"
    prefix.mkdir(parents=True)
    (prefix / "keep.txt").write_text("x", encoding="utf-8")
    args = type("A", (), {"prefix": str(prefix), "yes": True, "no_runtime_delete": False})()
    assert uninstall.command_uninstall(args) == 0
    assert not prefix.exists()  # runtime removed
