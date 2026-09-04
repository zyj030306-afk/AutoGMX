"""Select a Linux backend by the documented priority (WSL2 first, then SSH VM)."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from workflow import wsl_backend as wb
from workflow.wsl_backend import ligand_backend_mode

from .base import BackendStatus, LinuxBackend
from .ssh_vm_backend import SSHVirtualMachineBackend, ssh_config_from_config
from .wsl_backend import WSLBackend


def candidate_backends(config: Mapping[str, Any], *, run: Callable[..., Any] | None = None,
                       windows: bool | None = None) -> list[LinuxBackend]:
    """All configured backends, in priority order (WSL before SSH VM)."""
    backends: list[LinuxBackend] = [WSLBackend(wb.wsl_settings_from_config(config), run=run, windows=windows)]
    ssh = ssh_config_from_config(config)
    if ssh is not None:
        backends.append(SSHVirtualMachineBackend(ssh, run=run))
    return backends


def available_backends(config: Mapping[str, Any], *, run: Callable[..., Any] | None = None,
                       windows: bool | None = None) -> list[BackendStatus]:
    """Detect every configured backend and return their statuses."""
    return [backend.detect() for backend in candidate_backends(config, run=run, windows=windows)]


def select_backend(
    config: Mapping[str, Any], *, run: Callable[..., Any] | None = None, windows: bool | None = None,
) -> tuple[LinuxBackend | None, str]:
    """Pick a Linux backend; returns ``(backend_or_None, human_readable_reason)``.

    Priority (``ligand_backend: auto``):
      1. an available WSL2 backend with all ligand tools present (healthy);
      2. an available WSL2 backend missing tools (usable after a repair);
      3. a reachable, healthy SSH virtual machine;
      4. otherwise none — report why.

    ``ligand_backend: wsl`` / ``ssh`` / ``windows`` force a specific choice;
    ``windows``/``disabled`` return no Linux backend on purpose.
    """
    mode = ligand_backend_mode(config)
    if mode in {"windows", "disabled"}:
        return None, f"配置 ligand_backend={mode}：不使用 Linux 后端。"

    wsl = WSLBackend(wb.wsl_settings_from_config(config), run=run, windows=windows)
    ssh_config = ssh_config_from_config(config)
    ssh = SSHVirtualMachineBackend(ssh_config, run=run) if ssh_config else None

    if mode == "wsl":
        status = wsl.detect()
        return (wsl, "强制使用 WSL2。") if status.available else (None, "强制 WSL2，但未检测到可用 WSL。")
    if mode == "ssh":
        if ssh is None:
            return None, "强制 SSH 虚拟机，但没有 virtual_machine.backend=ssh 配置。"
        status = ssh.detect()
        return (ssh, "强制使用 SSH 虚拟机。") if status.available else (None, "强制 SSH，但虚拟机不可连接。")

    # auto
    wsl_status = wsl.detect()
    if wsl_status.available and wsl_status.healthy:
        return wsl, "自动选择：WSL2 且配体工具齐全。"
    if ssh is not None:
        ssh_status = ssh.detect()
        if ssh_status.available and ssh_status.healthy:
            return ssh, "自动选择：SSH 虚拟机可用且工具齐全。"
    if wsl_status.available:
        missing = ", ".join(wsl_status.missing_tools())
        return wsl, f"自动选择：WSL2 可用，但缺少工具（{missing}），可在环境管理页一键修复。"
    if ssh is not None:
        return ssh, "自动选择：仅 SSH 虚拟机已配置（请确认其可连接并安装工具）。"
    return None, "没有可用的 Linux 后端：请安装/启用 WSL2，或配置一台 SSH Linux 虚拟机。"
