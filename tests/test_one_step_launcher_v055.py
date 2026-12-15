"""No-EXE one-step install+launch: entry files ship, launcher reports missing install (0.5.5)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as bra  # noqa: E402
import build_windows_exe as bwe  # noqa: E402

ENTRY_FILES = ("AutoGMX.bat", "Start-AutoGMX.ps1", "Install-AutoGMX-All.bat", "AutoGMX.sh")


def test_entry_files_exist():
    for name in ENTRY_FILES:
        assert (ROOT / name).is_file(), f"missing entry file {name}"


def test_entry_files_ship_in_both_packages():
    for name in ENTRY_FILES:
        assert name in bra.SOURCE_FILES, f"{name} not in source archive"
        assert name in bwe.PACKAGE_FILES, f"{name} not in EXE payload"


def test_shared_wsl_protocol_ships_in_both_packages():
    assert "autogmx_wsl.py" in bra.SOURCE_FILES
    assert "autogmx_wsl.py" in bwe.PACKAGE_FILES


def test_release_zip_writer_creates_a_fresh_dist_directory(tmp_path):
    output = tmp_path / "new-dist" / "archive.zip"
    source = tmp_path / "source.txt"
    source.write_text("verified", encoding="utf-8")
    bra.write_zip(output, [(source, "source.txt")])
    assert output.is_file()


def test_windows_shell_scripts_are_ascii_only():
    # A Chinese Windows console reads .bat as the OEM codepage (GBK); UTF-8
    # Chinese bytes then garble and can be misread as command separators,
    # breaking parsing. Keep the .bat/.ps1 launch+build entry scripts pure ASCII.
    for name in (
        "AutoGMX.bat",
        "Start-AutoGMX.ps1",
        "Install-AutoGMX-All.bat",
        "Setup-Ligand-Env.bat",
        "Build-AutoGMX-Windows.bat",
        "build-windows-exe.ps1",
    ):
        (ROOT / name).read_text(encoding="ascii")  # raises UnicodeDecodeError if non-ASCII


def test_powershell_51_safe_checksum_and_exit_syntax():
    script = (ROOT / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    assert "PSObject.Properties | Where-Object" in script
    assert "exit $(if" not in script
    assert "$failureCode" in script
    assert "$InstalledPython = Get-AutoGMXInstalledPython $RuntimePrefix" in script
    assert "$Python = $InstalledPython" in script
    # Native Micromamba progress must be visible but must not leak into the
    # function's success pipeline and corrupt the returned python.exe path.
    assert ") | Out-Host" in script
    assert 'install.py") @Arguments | Out-Host' in script
    assert "$bootstrapResults = @(Get-AutoGMXBootstrapPython $RuntimePrefix)" in script
    assert "$bootstrapResults | Select-Object -Last 1" in script
    assert "Test-AutoGMXPython $Python $true" in script
    assert "Test-AutoGMXScientificPython" in script
    assert "Test-AutoGMXRecordedGromacs" in script
    assert "stale or damaged" in script
    assert "install-progress.json" in script
    assert "Test-AutoGMXRecordedWslRuntime" in script
    assert 'installed_system) -eq "Linux"' in script
    assert "Start-AutoGMXVisualInstaller" in script


def test_launcher_reports_not_installed(tmp_path, monkeypatch, capsys):
    # The one-step scripts rely on this contract: with no install record, the
    # launcher exits 2 with a clear message (so the wrapper triggers install).
    monkeypatch.setenv("AUTOGMX_APP_ROOT", str(tmp_path))
    monkeypatch.setenv("AUTOGMX_RUNTIME_PREFIX", str(tmp_path / "runtime"))
    monkeypatch.setattr("installer.runtime_pointer.resolve_runtime", lambda _prefix: None)
    import launcher
    launcher = importlib.reload(launcher)
    assert launcher.main(["gui"]) == 2
    assert "尚未安装" in capsys.readouterr().err
