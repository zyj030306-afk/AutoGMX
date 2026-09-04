"""Pluggable Linux execution backends (WSL2, SSH virtual machine, ...).

The workflow talks to Linux through :class:`LinuxBackend` instead of hardcoding
``wsl.exe``, so the same ligand-parameterization code can run on WSL2 or on a
separate Linux VM reached over SSH. :func:`select_backend` picks one by the
documented priority.
"""

from .base import BackendStatus, CommandResult, LinuxBackend
from .manager import available_backends, select_backend
from .ssh_vm_backend import SSHVirtualMachineBackend
from .wsl_backend import WSLBackend

__all__ = [
    "BackendStatus", "CommandResult", "LinuxBackend",
    "WSLBackend", "SSHVirtualMachineBackend",
    "select_backend", "available_backends",
]
