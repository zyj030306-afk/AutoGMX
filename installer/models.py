"""Serializable installer data models (standard-library only)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class CommandResult:
    command: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    executable: str = ""
    cwd: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    exception: str | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class NetworkCheck:
    url: str
    ok: bool
    status: int | None = None
    latency_ms: int | None = None
    error: str | None = None


@dataclass
class SystemProfile:
    os_name: str
    os_version: str
    architecture: str
    distribution: str | None
    is_wsl: bool
    cpu_model: str
    cpu_cores: int
    memory_gib: float | None
    disk_free_gib: float
    is_admin: bool
    gpu_vendor: str | None = None
    gpu_model: str | None = None
    gpu_memory_mib: int | None = None
    cuda_version: str | None = None
    rocm_version: str | None = None
    tools: dict[str, str | None] = field(default_factory=dict)
    gromacs_version: str | None = None
    gromacs_command: str | None = None
    installed_candidates: list[dict[str, Any]] = field(default_factory=list)
    network: list[NetworkCheck] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InstallPlan:
    mode: str
    reason: str
    prefix: str
    gromacs_prefix: str | None = None
    gromacs_command: str | None = None
    requires_admin: bool = False
    requires_reboot: bool = False
    commands: list[list[str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)
    gromacs_acceleration: str = "auto"
    acceleration_reason: str = ""
    gromacs_version_request: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str
    required: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
