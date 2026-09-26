"""Abstract Linux execution backend and shared result/status types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class CommandResult:
    """Result of running a command inside a Linux backend."""

    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    backend: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


@dataclass
class BackendStatus:
    """Detected state of a Linux backend and its ligand tool chain."""

    kind: str                     # "wsl" | "ssh-vm" | ...
    available: bool
    name: str | None = None       # distribution / host label
    version: str | None = None
    detail: str = ""
    healthy: bool = False         # reachable AND required tools present
    tools: dict[str, bool] = field(default_factory=dict)
    error: str | None = None

    def missing_tools(self, required: Sequence[str] = ("acpype", "antechamber", "obabel")) -> list[str]:
        return [tool for tool in required if not self.tools.get(tool)]


class LinuxBackend(ABC):
    """One way to run Linux commands (WSL2, SSH VM, ...).

    Implementations must build commands safely (no shell string interpolation of
    user data) and never mutate a user's existing environment implicitly.
    """

    #: short machine id, e.g. "wsl" or "ssh-vm"
    kind: str = "linux"

    @property
    def label(self) -> str:
        return self.kind

    @abstractmethod
    def detect(self) -> BackendStatus:
        """Probe availability, version and the ligand tool chain (read-only)."""

    @abstractmethod
    def start(self) -> None:
        """Ensure the backend is running (no-op where not applicable)."""

    @abstractmethod
    def stop(self) -> None:
        """Stop the backend if this implementation manages its lifecycle."""

    @abstractmethod
    def run(self, command: Sequence[str], cwd: str | None = None,
            *, timeout: float | None = None) -> CommandResult:
        """Run ``command`` (argv list) inside the backend and return its result."""

    @abstractmethod
    def upload(self, source: Path, destination: str) -> None:
        """Make a Windows-side file available at ``destination`` inside the backend."""

    @abstractmethod
    def download(self, source: str, destination: Path) -> None:
        """Copy a backend-side file to the Windows-side ``destination``."""

    @abstractmethod
    def health_check(self) -> BackendStatus:
        """Full readiness check used before registering the backend as usable."""
