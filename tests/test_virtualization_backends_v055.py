"""Unified Linux backends: WSL + SSH VM command building, detection, selection (0.5.5)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from workflow import wsl_backend as wb
from virtualization import manager
from virtualization.base import LinuxBackend
from virtualization.ssh_vm_backend import SSHConfig, SSHVirtualMachineBackend, ssh_config_from_config
from virtualization.wsl_backend import WSLBackend


def _ns(stdout="", returncode=0, stderr=""):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


# --- SSH backend: safe command construction ---------------------------------

def test_ssh_config_rejects_plaintext_password():
    with pytest.raises(ValueError):
        ssh_config_from_config({"virtual_machine": {"backend": "ssh", "host": "h", "password": "secret"}})


def test_ssh_config_rejects_option_injection():
    with pytest.raises(ValueError):
        SSHConfig("-oProxyCommand=calc", 22, "u")
    with pytest.raises(ValueError):
        SSHConfig("host", 22, "-oProxyCommand")


def test_ssh_config_parsed():
    cfg = ssh_config_from_config({"virtual_machine": {
        "backend": "ssh", "host": "127.0.0.1", "port": 2222, "username": "autogmx",
        "identity_file": "~/.ssh/id_ed25519", "working_directory": "~/w"}})
    assert cfg == SSHConfig("127.0.0.1", 2222, "autogmx", "~/.ssh/id_ed25519", "~/w", "~/miniforge3", "autogmx-ligand")


def test_ssh_run_command_is_quoted_and_keyed():
    import shlex
    backend = SSHVirtualMachineBackend(SSHConfig("h", 2222, "u", "/k"))
    argv = backend.build_run_command(["acpype", "-i", "lig; rm -rf ~.mol2"], cwd="~/w")
    assert argv[:6] == ["ssh", "-p", "2222", "-o", "BatchMode=yes", "-o"]
    assert "-i" in argv and "/k" in argv and "u@h" in argv
    remote = argv[-1]
    assert remote.startswith("bash -lc ")
    # The whole payload is passed as a single shell token: dangerous characters
    # cannot break out. shlex.split recovers exactly [bash, -lc, payload].
    tokens = shlex.split(remote)
    assert tokens[:2] == ["bash", "-lc"]
    payload = tokens[2]
    assert "'lig; rm -rf ~.mol2'" in payload          # injection attempt is quoted
    assert "conda activate autogmx-ligand" in payload  # safe strings need no quotes
    assert "cd ~/w" in payload                          # leading ~ preserved for expansion
    assert "source ~/miniforge3/etc/profile.d/conda.sh" in payload


def test_ssh_scp_commands():
    backend = SSHVirtualMachineBackend(SSHConfig("h", 22, "u", "/k"))
    up = backend.build_upload_command(Path("/win/lig.mol2"), "~/w/lig.mol2")
    assert up[0] == "scp" and "-P" in up and "u@h:~/w/lig.mol2" in up
    down = backend.build_download_command("~/w/out.itp", Path("/win/out.itp"))
    assert down[0] == "scp" and "u@h:~/w/out.itp" in down


def test_ssh_detect_reports_tools():
    present = {"obabel", "acpype", "antechamber"}

    def fake(argv, **kw):
        payload = str(argv[-1])
        for tool in ("obabel", "acpype", "antechamber", "parmchk2", "tleap"):
            if f"command -v {tool}" in payload:
                return _ns("/usr/bin/" + tool if tool in present else "", 0 if tool in present else 1)
        return _ns("", 0)  # 'true'

    backend = SSHVirtualMachineBackend(SSHConfig("h", 22, "u", "/k"), run=fake)
    status = backend.detect()
    assert status.available and status.tools["acpype"] and not status.tools["tleap"]
    assert status.healthy  # required acpype/antechamber/obabel present
    assert isinstance(backend, LinuxBackend)


# --- WSL backend + manager selection ----------------------------------------

def _wsl_ssh_fake(wsl_tools: set[str], ssh_tools: set[str] | None = None):
    def fake(argv, **kw):
        a0 = str(argv[0])
        payload = str(argv[-1])
        if a0 in ("wsl.exe", "wsl"):
            if "--list" in argv and "--verbose" in argv:
                return _ns("  NAME    STATE    VERSION\n* Ubuntu  Running  2\n", 0)
            for tool in ("obabel", "acpype", "antechamber", "parmchk2", "tleap"):
                if f"command -v {tool}" in payload:
                    return _ns("/usr/bin/" + tool if tool in wsl_tools else "", 0 if tool in wsl_tools else 1)
            return _ns("", 0)
        if a0 == "ssh":
            tools = ssh_tools or set()
            for tool in ("obabel", "acpype", "antechamber", "parmchk2", "tleap"):
                if f"command -v {tool}" in payload:
                    return _ns("/usr/bin/" + tool if tool in tools else "", 0 if tool in tools else 1)
            return _ns("", 0)
        return _ns("", 1)
    return fake


def test_wsl_backend_run_builds_wsl_command(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    captured = {}

    def fake(argv, **kw):
        captured["argv"] = list(argv)
        return _ns("done\n", 0)

    backend = WSLBackend(wb.WslSettings(distribution="Ubuntu"), run=fake, windows=True)
    result = backend.run(["acpype", "-i", "lig.mol2"], cwd="/mnt/f/w")
    assert result.ok and result.backend == "wsl"
    assert captured["argv"][0] == "wsl.exe" and captured["argv"][1:3] == ["-d", "Ubuntu"]
    assert "acpype" in captured["argv"][-1] and "cd /mnt/f/w" in captured["argv"][-1]


def test_manager_auto_prefers_healthy_wsl(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    fake = _wsl_ssh_fake(wsl_tools={"obabel", "acpype", "antechamber", "parmchk2", "tleap"})
    backend, reason = manager.select_backend({"execution": {"ligand_backend": "auto"}}, run=fake, windows=True)
    assert isinstance(backend, WSLBackend) and "工具齐全" in reason


def test_manager_auto_falls_back_to_ssh_when_wsl_incomplete(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    fake = _wsl_ssh_fake(wsl_tools={"acpype"}, ssh_tools={"obabel", "acpype", "antechamber"})
    config = {"execution": {"ligand_backend": "auto"},
              "virtual_machine": {"backend": "ssh", "host": "h", "identity_file": "/k"}}
    backend, reason = manager.select_backend(config, run=fake, windows=True)
    assert isinstance(backend, SSHVirtualMachineBackend) and "SSH" in reason


def test_manager_auto_wsl_needs_repair_when_no_ssh(monkeypatch):
    monkeypatch.setattr(wb, "_wsl_executable", lambda: "wsl.exe")
    fake = _wsl_ssh_fake(wsl_tools={"acpype"})  # missing obabel/antechamber, no ssh configured
    backend, reason = manager.select_backend({"execution": {"ligand_backend": "auto"}}, run=fake, windows=True)
    assert isinstance(backend, WSLBackend) and "缺少工具" in reason


def test_manager_windows_mode_returns_none():
    backend, reason = manager.select_backend({"execution": {"ligand_backend": "windows"}})
    assert backend is None and "windows" in reason
