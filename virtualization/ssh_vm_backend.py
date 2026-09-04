"""SSH implementation of :class:`LinuxBackend` for a separate Linux VM.

Uses key-based authentication only — passwords are never accepted or stored in
config. Commands and file transfers are built as argv lists with ``shlex.quote``
applied to every user-supplied value, so nothing is interpolated into a shell.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from workflow.wsl_backend import quote_conda_root as _quote_remote_path

from .base import BackendStatus, CommandResult, LinuxBackend

LIGAND_TOOLS = ("obabel", "acpype", "antechamber", "parmchk2", "tleap")
_SAFE_HOST = re.compile(r"^[A-Za-z0-9._:\[\]-]+$")
_SAFE_USERNAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,31}$")


@dataclass(frozen=True)
class SSHConfig:
    host: str
    port: int = 22
    username: str = "autogmx"
    identity_file: str | None = None          # path to a private key; no passwords
    working_directory: str = "~/autogmx-work"
    conda_root: str = "~/miniforge3"
    conda_environment: str = "autogmx-ligand"

    def __post_init__(self) -> None:
        if not _SAFE_HOST.fullmatch(self.host) or not _SAFE_USERNAME.fullmatch(self.username):
            raise ValueError("SSH host 或 username 包含命令行不安全字符")
        if not 1 <= int(self.port) <= 65535:
            raise ValueError("SSH 端口必须在 1–65535 之间")


def ssh_config_from_config(config: Mapping[str, Any]) -> SSHConfig | None:
    """Read an ``virtual_machine: {backend: ssh, ...}`` block, or return None."""
    vm = config.get("virtual_machine") if isinstance(config, Mapping) else None
    vm = vm if isinstance(vm, Mapping) else {}
    if str(vm.get("backend") or "").lower() != "ssh":
        return None
    if vm.get("password"):
        raise ValueError("SSH 后端不接受明文密码；请改用 identity_file（私钥）。")
    if not vm.get("host"):
        raise ValueError("SSH 后端缺少 host。")
    return SSHConfig(
        host=str(vm["host"]),
        port=int(vm.get("port", 22)),
        username=str(vm.get("username") or "autogmx"),
        identity_file=(str(vm["identity_file"]) if vm.get("identity_file") else None),
        working_directory=str(vm.get("working_directory") or "~/autogmx-work"),
        conda_root=str(vm.get("conda_root") or "~/miniforge3"),
        conda_environment=str(vm.get("conda_environment") or "autogmx-ligand"),
    )


class SSHVirtualMachineBackend(LinuxBackend):
    kind = "ssh-vm"

    def __init__(self, config: SSHConfig, *, run: Callable[..., Any] | None = None) -> None:
        self.config = config
        self._run = run or subprocess.run

    @property
    def label(self) -> str:
        return f"SSH:{self.config.username}@{self.config.host}:{self.config.port}"

    def _ssh_base(self) -> list[str]:
        base = ["ssh", "-p", str(self.config.port),
                "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
        if self.config.identity_file:
            base += ["-i", self.config.identity_file]
        base.append(f"{self.config.username}@{self.config.host}")
        return base

    def _scp_base(self) -> list[str]:
        base = ["scp", "-P", str(self.config.port), "-o", "BatchMode=yes"]
        if self.config.identity_file:
            base += ["-i", self.config.identity_file]
        return base

    def _remote(self, prefix: str = "") -> str:
        return f"{self.config.username}@{self.config.host}:{_quote_remote_path(prefix)}"

    def _payload(self, command: Sequence[str], cwd: str | None) -> str:
        parts: list[str] = []
        root = (self.config.conda_root or "~/miniforge3").rstrip("/")
        parts.append(f"source {_quote_remote_path(root)}/etc/profile.d/conda.sh")
        if self.config.conda_environment:
            parts.append(f"conda activate {shlex.quote(self.config.conda_environment)}")
        if cwd:
            parts.append(f"cd {_quote_remote_path(cwd)}")
        parts.append(" ".join(shlex.quote(str(item)) for item in command))
        return " && ".join(parts)

    def build_run_command(self, command: Sequence[str], cwd: str | None = None) -> list[str]:
        payload = self._payload(command, cwd)
        return self._ssh_base() + ["bash -lc " + shlex.quote(payload)]

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def run(self, command: Sequence[str], cwd: str | None = None,
            *, timeout: float | None = None) -> CommandResult:
        argv = self.build_run_command(command, cwd)
        try:
            proc = self._run(argv, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return CommandResult(tuple(map(str, command)), 255, "", str(exc), self.kind)
        return CommandResult(
            tuple(map(str, command)), int(getattr(proc, "returncode", 1)),
            getattr(proc, "stdout", "") or "", getattr(proc, "stderr", "") or "", self.kind,
        )

    def build_upload_command(self, source: Path, destination: str) -> list[str]:
        return self._scp_base() + [str(source), self._remote(destination)]

    def build_download_command(self, source: str, destination: Path) -> list[str]:
        return self._scp_base() + [self._remote(source), str(destination)]

    def upload(self, source: Path, destination: str) -> None:
        if not Path(source).is_file():
            raise FileNotFoundError(f"源文件不存在：{source}")
        proc = self._run(self.build_upload_command(source, destination), capture_output=True, text=True)
        if int(getattr(proc, "returncode", 1)) != 0:
            raise RuntimeError(f"SFTP 上传失败：{getattr(proc, 'stderr', '')}")

    def download(self, source: str, destination: Path) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        proc = self._run(self.build_download_command(source, destination), capture_output=True, text=True)
        if int(getattr(proc, "returncode", 1)) != 0:
            raise RuntimeError(f"SFTP 下载失败：{getattr(proc, 'stderr', '')}")

    def detect(self) -> BackendStatus:
        probe = self.run(["true"])
        if not probe.ok:
            return BackendStatus(kind=self.kind, available=False, name=self.config.host,
                                 detail="SSH 不可连接（检查主机、端口、密钥、虚拟机是否运行）",
                                 error=probe.stderr or "unreachable")
        tools: dict[str, bool] = {}
        for tool in LIGAND_TOOLS:
            tools[tool] = self.run(["command", "-v", tool]).ok
        required_ok = all(tools.get(t) for t in ("acpype", "antechamber", "obabel"))
        return BackendStatus(
            kind=self.kind, available=True, name=self.config.host, detail=self.label,
            healthy=required_ok, tools=tools,
        )

    def health_check(self) -> BackendStatus:
        return self.detect()
