"""WSL2 implementation of :class:`LinuxBackend` (wraps workflow.wsl_backend)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable, Sequence

from workflow import wsl_backend as wb

from .base import BackendStatus, CommandResult, LinuxBackend


class WSLBackend(LinuxBackend):
    """Run Linux tools through ``wsl.exe`` using the audited safe command builder.

    File "transfer" is a no-op path translation: WSL sees Windows drives under
    ``/mnt/<drive>``, so upload/download only validate the mapped path exists.
    """

    kind = "wsl"

    def __init__(self, settings: wb.WslSettings | None = None,
                 *, run: Callable[..., Any] | None = None, windows: bool | None = None) -> None:
        self.settings = settings or wb.WslSettings()
        self._run = run or subprocess.run
        self._windows = windows  # None -> auto (os.name); tests force True on Linux

    @property
    def label(self) -> str:
        return f"WSL:{self.settings.distribution or '(default)'}"

    def detect(self) -> BackendStatus:
        status = wb.detect_wsl(run=self._run, windows=self._windows)
        if not status.available:
            return BackendStatus(kind=self.kind, available=False,
                                 detail=status.error or "未检测到 WSL", error=status.error)
        chosen = status.best_distribution(self.settings.distribution)
        name = chosen.name if chosen else None
        version = str(chosen.version) if chosen and chosen.version else None
        probe_settings = self.settings if self.settings.distribution or not name else wb.WslSettings(
            distribution=name, conda_enabled=self.settings.conda_enabled,
            conda_root=self.settings.conda_root, conda_environment=self.settings.conda_environment,
            executable_paths=self.settings.executable_paths,
        )
        tools = {tool: bool(path) for tool, path in wb.detect_ligand_tools(probe_settings, run=self._run).items()}
        required_ok = all(tools.get(t) for t in ("acpype", "antechamber", "obabel"))
        return BackendStatus(
            kind=self.kind, available=True, name=name, version=version,
            detail=f"发行版 {name}" if name else "无可用发行版",
            healthy=bool(name) and required_ok, tools=tools,
        )

    def start(self) -> None:
        # WSL starts on demand when a command is issued; nothing to do.
        return None

    def stop(self) -> None:
        return None

    def run(self, command: Sequence[str], cwd: str | None = None,
            *, timeout: float | None = None) -> CommandResult:
        argv = wb.build_wsl_command(list(command), self.settings, cwd_wsl=cwd)
        try:
            proc = self._run(argv, capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            return CommandResult(tuple(map(str, command)), 127, "", str(exc), self.kind)
        return CommandResult(
            tuple(map(str, command)),
            int(getattr(proc, "returncode", 1)),
            wb.decode_wsl_output(getattr(proc, "stdout", "") or ""),
            wb.decode_wsl_output(getattr(proc, "stderr", "") or ""),
            self.kind,
        )

    def to_backend_path(self, windows_path: Path) -> str:
        return wb.windows_to_wsl_path(windows_path, distribution=self.settings.distribution, run=self._run)

    def upload(self, source: Path, destination: str) -> None:
        # WSL shares Windows drives; "upload" is a path mapping, not a copy.
        if not Path(source).is_file():
            raise FileNotFoundError(f"源文件不存在：{source}")

    def download(self, source: str, destination: Path) -> None:
        Path(destination).parent.mkdir(parents=True, exist_ok=True)

    def health_check(self) -> BackendStatus:
        return self.detect()
