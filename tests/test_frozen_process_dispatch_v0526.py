"""Source/frozen child-process dispatch regressions."""

from pathlib import Path

from app import cli, paths


def test_source_process_uses_current_python(monkeypatch) -> None:
    monkeypatch.setattr(paths, "is_frozen", lambda: False)
    monkeypatch.setattr(paths.sys, "executable", r"C:\Python\python.exe")
    arguments = [r"C:\AutoGMX\md_workflow.py", "resume"]
    assert paths.script_process_command(arguments) == (
        r"C:\Python\python.exe", arguments,
    )


def test_console_process_dispatch_source_and_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, 'is_frozen', lambda: False)
    _, args = paths.console_process_command(['help'])
    assert args == ['-u', '-m', 'app.cli', 'console', 'help']
    monkeypatch.setattr(paths, 'is_frozen', lambda: True)
    monkeypatch.setattr(paths, '_is_windows', lambda: True)
    monkeypatch.setattr(paths.sys, 'executable', str(tmp_path / 'AutoGMX.exe'))
    companion = tmp_path / 'autogmx-cli.exe'
    companion.write_bytes(b'fixture')
    assert paths.console_process_command(['help']) == (str(companion), ['console', 'help'])


def test_frozen_process_routes_workflow_and_installer_to_console_companion(
    monkeypatch, tmp_path: Path,
) -> None:
    gui = tmp_path / "AutoGMX.exe"
    console = tmp_path / "autogmx-cli.exe"
    gui.write_bytes(b"gui")
    console.write_bytes(b"cli")
    monkeypatch.setattr(paths, "is_frozen", lambda: True)
    monkeypatch.setattr(paths, "_is_windows", lambda: True)
    monkeypatch.setattr(paths.sys, "executable", str(gui))

    assert paths.script_process_command(
        [str(tmp_path / "md_workflow.py"), "resume", "--config", "p.yaml"],
    ) == (str(console), ["workflow", "resume", "--config", "p.yaml"])
    assert paths.script_process_command(
        [str(tmp_path / "install.py"), "scan", "--full"],
    ) == (str(console), ["installer", "scan", "--full"])


def test_installer_cli_forwards_raw_installer_subcommands(monkeypatch) -> None:
    import install

    observed: list[str] = []

    def fake_main(arguments):
        observed.extend(arguments)
        return 17

    monkeypatch.setattr(install, "main", fake_main)
    assert cli.main(["installer", "analysis-environment", "--repair"]) == 17
    assert observed == ["analysis-environment", "--repair"]
