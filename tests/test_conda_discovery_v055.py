"""Conda discovery: any root, any environment with the ligand tools (0.5.5)."""

from __future__ import annotations

import json

from workflow import conda_discovery as cd
from workflow import wsl_backend as wb


class _FakeShell:
    """Simulates a WSL/Linux where AmberTools lives in a non-default env/root."""

    def __init__(self, base="/home/u/miniconda3",
                 envs=("/home/u/miniconda3", "/home/u/miniconda3/envs/ambertools"),
                 tools_by_env=None):
        self.base = base
        self.envs = list(envs)
        self.tools_by_env = tools_by_env or {
            "/home/u/miniconda3/envs/ambertools": {"acpype", "antechamber", "obabel", "parmchk2", "tleap"},
        }

    def __call__(self, payload):
        if "conda info --base" in payload:
            return (0, self.base + "\n")
        if "conda env list --json" in payload:
            return (0, json.dumps({"envs": self.envs}))
        if 'conda activate "' in payload:
            prefix = payload.split('conda activate "', 1)[1].split('"', 1)[0]
            have = self.tools_by_env.get(prefix, set())
            lines = []
            for tool in ("acpype", "antechamber", "obabel", "parmchk2", "tleap"):
                lines.append(f"{tool}={prefix}/bin/{tool}" if tool in have else f"{tool}=")
            return (0, "\n".join(lines))
        return (0, "")


def test_discovers_base_via_conda_info():
    assert cd.discover_conda_base(_FakeShell()) == "/home/u/miniconda3"


def test_discovers_base_via_root_scan_when_conda_not_on_path():
    def shell(payload):
        if "conda info --base" in payload:
            return (0, "")  # conda not on PATH
        if 'etc/profile.d/conda.sh' in payload and "for r in" in payload:
            return (0, "/home/u/anaconda3\n")
        return (0, "")
    assert cd.discover_conda_base(shell) == "/home/u/anaconda3"


def test_finds_tools_in_non_autogmx_env():
    scan = cd.discover_tool_environments(_FakeShell())
    assert scan.conda_base == "/home/u/miniconda3"
    best = cd.best_ligand_environment(scan)
    assert best is not None and best.name == "ambertools"
    assert best.tools["acpype"].endswith("/bin/acpype")
    assert best.has()  # all required present


def test_no_conda_reports_error():
    def shell(payload):
        return (0, "")  # nothing found anywhere
    scan = cd.discover_tool_environments(shell)
    assert scan.conda_base is None and "Conda" in (scan.error or "")
    assert cd.best_ligand_environment(scan) is None


def test_ranks_complete_env_first():
    shell = _FakeShell(
        envs=("/home/u/miniconda3", "/home/u/miniconda3/envs/partial", "/home/u/miniconda3/envs/full"),
        tools_by_env={
            "/home/u/miniconda3/envs/partial": {"obabel"},
            "/home/u/miniconda3/envs/full": {"acpype", "antechamber", "obabel"},
        },
    )
    scan = cd.discover_tool_environments(shell)
    assert scan.environments[0].name == "full"  # complete env ranked first


def test_discover_wsl_conda_upgrades_settings(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    fake = _FakeShell()

    def fake_run(command, **kwargs):
        payload = command[-1]
        rc, out = fake(payload)
        from types import SimpleNamespace
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")

    settings = wb.WslSettings(distribution="Ubuntu-24.04",
                              conda_root="~/miniforge3", conda_environment="autogmx-ligand")
    upgraded, scan = wb.discover_wsl_conda(settings, run=fake_run)
    assert upgraded is not None
    assert upgraded.conda_root == "/home/u/miniconda3"      # discovered, not the default
    assert upgraded.conda_environment == "ambertools"       # not autogmx-ligand
    assert upgraded.executable_paths["acpype"].endswith("/bin/acpype")
