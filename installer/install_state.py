"""Installer resume state and safe rollback (installer-state.json).

The multi-stage installer records progress so it can resume after an interruption
or a reboot, and roll back a failed run. Rollback deletes ONLY the files/dirs this
install created (recorded as ``created_artifacts``) — never a user's existing WSL
distribution, Conda environment, virtual machine, or project data.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Stage vocabulary mirrored from the spec's status set.
STAGES = (
    "pending", "ready", "running", "completed", "completed_with_warning",
    "failed", "cancelled", "waiting_for_reboot",
)


def state_path() -> Path:
    """Where installer-state.json lives (ProgramData on Windows; XDG state elsewhere)."""
    override = os.environ.get("AUTOGMX_INSTALLER_STATE")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("PROGRAMDATA") or (os.environ.get("SystemDrive", "C:") + "\\ProgramData")
        return Path(base) / "AutoGMX" / "installer-state.json"
    base = os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")
    return Path(base) / "autogmx" / "installer-state.json"


def _is_dangerous(path: Path) -> bool:
    """Refuse to delete filesystem/drive roots or the user's home directory."""
    try:
        resolved = path.expanduser().resolve()
    except (OSError, RuntimeError):
        return True
    if resolved == Path(resolved.anchor):        # drive / filesystem root
        return True
    if resolved == Path.home().resolve():        # home directory
        return True
    return False


@dataclass
class InstallState:
    stage: str = "pending"
    completed_components: list[str] = field(default_factory=list)
    pending_components: list[str] = field(default_factory=list)
    reboot_required: bool = False
    next_action: str | None = None
    created_artifacts: list[str] = field(default_factory=list)
    version: str | None = None

    def mark_completed(self, component: str) -> None:
        if component in self.pending_components:
            self.pending_components.remove(component)
        if component not in self.completed_components:
            self.completed_components.append(component)

    def record_artifact(self, path: str | os.PathLike) -> None:
        """Record a path this install created so rollback can remove exactly it."""
        text = str(Path(path))
        if text not in self.created_artifacts:
            self.created_artifacts.append(text)

    def resume_point(self) -> str | None:
        """The next action to take when resuming (explicit hint, else first pending)."""
        if self.next_action:
            return self.next_action
        return self.pending_components[0] if self.pending_components else None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InstallState":
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})


def save_state(state: InstallState, path: Path | None = None) -> Path:
    target = path or state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)
    return target


def load_state(path: Path | None = None) -> InstallState | None:
    target = path or state_path()
    if not target.is_file():
        return None
    try:
        return InstallState.from_dict(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def clear_state(path: Path | None = None) -> None:
    target = path or state_path()
    try:
        target.unlink(missing_ok=True)
    except OSError:
        pass


def rollback(state: InstallState) -> list[str]:
    """Delete only the artifacts this install created; return the ones removed.

    Deepest paths first, dangerous paths refused. Anything not recorded here —
    e.g. a pre-existing WSL distro or Conda env — is never touched.
    """
    removed: list[str] = []
    for raw in sorted(state.created_artifacts, key=len, reverse=True):
        path = Path(raw)
        if _is_dangerous(path):
            continue
        try:
            if path.is_symlink() or path.is_file():
                path.unlink()
                removed.append(raw)
            elif path.is_dir():
                shutil.rmtree(path)
                removed.append(raw)
        except OSError:
            continue
    state.created_artifacts = [a for a in state.created_artifacts if a not in removed]
    state.stage = "cancelled"
    return removed
