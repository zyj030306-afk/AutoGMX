"""Windows→WSL2 ligand backend: detection, path conversion, safe commands (0.5.5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow import wsl_backend as wb


def _proc(stdout: str = "", returncode: int = 0):
    return type("Proc", (), {"stdout": stdout, "stderr": "", "returncode": returncode})()


# --- wsl --list --verbose parsing ------------------------------------------

def test_parse_wsl_list_verbose_default_and_versions():
    text = (
        "  NAME            STATE           VERSION\n"
        "* Ubuntu          Running         2\n"
        "  Debian          Stopped         1\n"
    )
    distros = wb.parse_wsl_list_verbose(text)
    assert [d.name for d in distros] == ["Ubuntu", "Debian"]
    ubuntu = distros[0]
    assert ubuntu.default is True and ubuntu.version == 2
    assert distros[1].version == 1 and distros[1].default is False


def test_decode_utf16_and_localized_state():
    raw = "* Ubuntu 正在运行 2\n".encode("utf-16-le")
    text = wb.decode_wsl_output(raw)
    distros = wb.parse_wsl_list_verbose(text)
    assert distros and distros[0].name == "Ubuntu" and distros[0].version == 2


def test_detect_wsl_uses_run(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "/fake/wsl.exe")
    text = "  NAME STATE VERSION\n* Ubuntu Running 2\n  docker-desktop Stopped 2\n"
    status = wb.detect_wsl(run=lambda *a, **k: _proc(text), windows=True)
    assert status.available and status.has_v2() and status.default == "Ubuntu"


def test_detect_wsl_none_when_not_windows():
    assert wb.detect_wsl(windows=False).available is False


# --- path conversion --------------------------------------------------------

@pytest.mark.parametrize("win,expected", [
    ("F:\\gromacsWin\\1\\md_project\\ligand.mol2", "/mnt/f/gromacsWin/1/md_project/ligand.mol2"),
    ("F:\\My Projects\\GROMACS Test\\md_project", "/mnt/f/My Projects/GROMACS Test/md_project"),
    ("F:\\分子动力学\\测试项目", "/mnt/f/分子动力学/测试项目"),
    ("C:\\Users\\x\\a.pdb", "/mnt/c/Users/x/a.pdb"),
])
def test_manual_windows_to_wsl_path(win, expected):
    assert wb.manual_windows_to_wsl_path(win) == expected


def test_windows_to_wsl_path_prefers_manual_when_not_windows():
    # windows=False skips wslpath and uses the deterministic fallback.
    assert wb.windows_to_wsl_path("F:\\a b\\c", windows=False) == "/mnt/f/a b/c"


def test_wsl_to_windows_path():
    assert wb.wsl_to_windows_path("/mnt/f/a b/c") == Path("F:\\a b\\c")


# --- safe command building --------------------------------------------------

def test_compose_payload_quotes_and_no_injection():
    settings = wb.WslSettings(distribution="Ubuntu", conda_enabled=True)
    argv = ["acpype", "-i", "lig and.mol2", "-b", "LIG", "-c", "bcc", "-n", "0"]
    payload = wb.compose_linux_payload(argv, settings, cwd_wsl="/mnt/f/My Proj")
    # Leading ~/ is preserved (not quoted) so bash expands it; the rest is safe.
    assert "source ~/miniforge3/etc/profile.d/conda.sh" in payload
    assert "conda activate autogmx-ligand" in payload
    assert "cd '/mnt/f/My Proj'" in payload
    assert "'lig and.mol2'" in payload  # space filename is quoted
    # A malicious filename cannot break out of the quoting.
    danger = wb.compose_linux_payload(["acpype", "-i", "x; rm -rf ~"], settings)
    assert "'x; rm -rf ~'" in danger


def test_build_wsl_command_structure():
    settings = wb.WslSettings(distribution="Ubuntu")
    cmd = wb.build_wsl_command(["acpype", "--version"], settings)
    assert cmd[-4:-1] == ["--exec", "bash", "-lc"]
    assert "-d" in cmd and "Ubuntu" in cmd


def test_windows_to_wsl_path_uses_explicit_exec(monkeypatch):
    commands = []
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")

    def fake_run(command, **_kwargs):
        commands.append(list(command))
        return _proc("/mnt/f/project/input.pdb\n", 0)

    result = wb.windows_to_wsl_path(
        r"F:\project\input.pdb", distribution="Ubuntu", run=fake_run, windows=True,
    )

    assert result == "/mnt/f/project/input.pdb"
    assert commands[0][3:5] == ["--exec", "wslpath"]


def test_conda_disabled_has_no_prelude():
    settings = wb.WslSettings(conda_enabled=False)
    assert wb.conda_prelude(settings) == ""


# --- tool detection ---------------------------------------------------------

def test_wsl_which_parses_command_v(monkeypatch):
    settings = wb.WslSettings(distribution="Ubuntu")
    good = _proc("/home/u/miniforge3/envs/autogmx-ligand/bin/acpype\n", 0)
    assert wb.wsl_which("acpype", settings, run=lambda *a, **k: good) == \
        "/home/u/miniforge3/envs/autogmx-ligand/bin/acpype"
    assert wb.wsl_which("acpype", settings, run=lambda *a, **k: _proc("", 1)) is None


def test_missing_ligand_tools(monkeypatch):
    settings = wb.WslSettings(distribution="Ubuntu")

    def fake_run(cmd, **kwargs):
        payload = cmd[-1]
        if "antechamber" in payload:
            return _proc("", 1)  # antechamber missing
        return _proc("/opt/bin/tool", 0)

    missing = wb.missing_ligand_tools(settings, run=fake_run)
    assert missing == ["antechamber"]


# --- validation + config ----------------------------------------------------

def test_validators():
    assert wb.validate_forcefield("GAFF2") == "gaff2"
    assert wb.validate_charge_method("bcc") == "bcc"
    assert wb.validate_basename("LIG_1") == "LIG_1"
    for bad in ("charmm", ):
        with pytest.raises(ValueError):
            wb.validate_forcefield(bad)
    with pytest.raises(ValueError):
        wb.validate_basename("a b")
    with pytest.raises(ValueError):
        wb.validate_charge_method("resp")


def test_should_use_wsl_for_ligand_modes():
    base = {"execution": {"ligand_backend": "auto"}, "wsl": {"enabled": True}}
    assert wb.should_use_wsl_for_ligand(base, windows=True) is True
    assert wb.should_use_wsl_for_ligand(base, windows=False) is False
    assert wb.should_use_wsl_for_ligand({"execution": {"ligand_backend": "disabled"}}, windows=True) is False
    assert wb.should_use_wsl_for_ligand({"execution": {"ligand_backend": "windows"}}, windows=True) is False
    assert wb.should_use_wsl_for_ligand({"execution": {"ligand_backend": "wsl"}}, windows=True) is True


def test_settings_from_config():
    settings = wb.wsl_settings_from_config({"wsl": {
        "distribution": "Debian", "conda_root": "~/mamba", "conda_environment": "lig",
        "executable_paths": {"acpype": "/usr/bin/acpype"},
    }})
    assert settings.distribution == "Debian"
    assert settings.conda_root == "~/mamba" and settings.conda_environment == "lig"
    assert settings.executable_paths["acpype"] == "/usr/bin/acpype"
