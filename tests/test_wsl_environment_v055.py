"""WSL environment-management: safe create command, probe table, readiness (0.5.5)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from workflow import wsl_backend as wb


def test_validate_conda_env_name():
    assert wb.validate_conda_env_name("autogmx-ligand") == "autogmx-ligand"
    for bad in ("", "a b", "x;rm -rf /", "$(evil)", "a" * 41):
        with pytest.raises(ValueError):
            wb.validate_conda_env_name(bad)


def test_install_guidance_uses_the_audited_pinned_installer():
    settings = wb.WslSettings(distribution="Ubuntu", conda_root="~/miniforge3",
                              conda_environment="autogmx-ligand")
    guidance = wb.install_guidance(settings)
    assert "install-ligand-environment" in guidance
    assert "--distribution Ubuntu" in guidance
    assert "latest/download" not in guidance
    assert "conda create" not in guidance


def _fake_run_factory(present: set[str], conda: bool = True):
    def fake_run(command, **kwargs):
        text = " ".join(str(item) for item in command)
        if "--list" in command and "--verbose" in command:
            return SimpleNamespace(stdout="  NAME      STATE      VERSION\n* Ubuntu    Running    2\n", returncode=0)
        payload = command[-1] if command else ""
        if "test -f" in payload and "conda.sh" in payload:
            return SimpleNamespace(stdout="", returncode=0 if conda else 1)
        for tool in wb.ENV_LIGAND_TOOLS:
            if f"command -v {tool}" in payload:
                if tool in present:
                    return SimpleNamespace(stdout=f"/home/u/miniforge3/envs/autogmx-ligand/bin/{tool}\n", returncode=0)
                return SimpleNamespace(stdout="", returncode=1)
        return SimpleNamespace(stdout="", returncode=1)
    return fake_run


def test_probe_environment_reports_present_and_missing(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    fake = _fake_run_factory(present={"obabel", "acpype", "antechamber", "parmchk2", "MCPB.py"}, conda=True)
    settings = wb.WslSettings(distribution="Ubuntu")
    rows = wb.probe_environment(settings, run=fake, windows=True)
    by = {row["component"]: row for row in rows}
    assert by["WSL2"]["status"] == "ok" and by["WSL2"]["version"] == "2"
    assert by["Linux 发行版"]["status"] == "ok"
    assert by["Miniforge/Conda"]["status"] == "ok"
    assert by["acpype"]["status"] == "ok" and by["acpype"]["detail"].startswith("/")
    assert by["MCPB.py"]["status"] == "ok" and by["MCPB.py"]["detail"].endswith("/bin/MCPB.py")
    assert by["tleap"]["status"] == "missing"  # not in the present set
    # required tools (acpype/antechamber/obabel) present -> ready
    assert wb.environment_ready(rows) is True


def test_probe_environment_without_wsl_marks_tools_unknown(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: None)  # no wsl.exe on this host
    rows = wb.probe_environment(wb.WslSettings(), windows=True)
    by = {row["component"]: row for row in rows}
    assert by["WSL2"]["status"] == "missing"
    assert by["acpype"]["status"] == "unknown"
    assert wb.environment_ready(rows) is False


def test_environment_diagnostic_text_includes_install_commands(monkeypatch):
    settings = wb.WslSettings(distribution="Ubuntu")
    rows = [{"component": "acpype", "status": "missing", "backend": "WSL", "version": "", "detail": "缺失"}]
    text = wb.environment_diagnostic_text(settings, rows)
    assert "环境诊断" in text and "install-ligand-environment" in text and "acpype" in text
