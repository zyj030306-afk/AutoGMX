"""Read-only discovery of old and current AutoGMX projects."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Mapping

from .config import load_yaml
from .progress import collect_simulation_progress


SKIP_DIRECTORIES = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules",
    ".test-venv", ".venv", "venv", "envs", "pkgs",
}


@dataclass(frozen=True)
class ProjectResumeEntry:
    config_path: Path
    project_root: Path
    name: str
    percent: float
    stage: str
    modified_at: datetime
    has_checkpoint: bool
    active_hint: bool

    @property
    def label(self) -> str:
        checkpoint = "有 .cpt" if self.has_checkpoint else "无 .cpt"
        active = " · 上次状态仍为运行中" if self.active_hint else ""
        return (
            f"{self.name} · {self.percent:.1f}% · {self.stage} · {checkpoint}{active}\n"
            f"{self.project_root}"
        )


def _active_hint(project_root: Path) -> bool:
    path = project_root / "stage_status.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    stages = payload.get("stages")
    return bool(
        isinstance(stages, Mapping)
        and any(
            isinstance(item, Mapping)
            and item.get("status") in {"running", "pausing"}
            for item in stages.values()
        )
    )


def _has_md_checkpoint(project_root: Path) -> bool:
    for directory_name in ("06_em", "07_heating", "07_nvt", "08_npt", "09_md"):
        directory = project_root / directory_name
        if not directory.is_dir():
            continue
        if any(directory.glob("*.cpt")):
            return True
        if any(path.is_file() for child in directory.iterdir() if child.is_dir() for path in child.glob("*.cpt")):
            return True
    return False


def _entry(config_path: Path) -> ProjectResumeEntry | None:
    try:
        config = load_yaml(config_path)
        project = config.get("project")
        if not isinstance(project, Mapping):
            return None
        raw_root = str(project.get("output_directory") or "").strip()
        project_root = (
            Path(raw_root).expanduser().resolve()
            if raw_root else config_path.parent.parent.resolve()
        )
        if not project_root.is_dir():
            return None
        try:
            snapshot = collect_simulation_progress(project_root, config)
            percent = float(snapshot.percent)
            stage = str(snapshot.stage_label or snapshot.phase)
        except (OSError, ValueError, KeyError, TypeError):
            percent, stage = 0.0, "待预检/体系准备"
        status = project_root / "stage_status.json"
        modified_ns = max(
            config_path.stat().st_mtime_ns,
            status.stat().st_mtime_ns if status.is_file() else 0,
        )
        return ProjectResumeEntry(
            config_path=config_path.resolve(),
            project_root=project_root,
            name=str(project.get("name") or project_root.name),
            percent=max(0.0, min(100.0, percent)),
            stage=stage,
            modified_at=datetime.fromtimestamp(modified_ns / 1_000_000_000),
            has_checkpoint=_has_md_checkpoint(project_root),
            active_hint=_active_hint(project_root),
        )
    except (OSError, ValueError, TypeError):
        return None


def scan_projects(root: Path, *, limit: int = 500) -> list[ProjectResumeEntry]:
    """Find project.yaml/project.yml below ``root`` without modifying projects."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        return []
    candidates: list[Path] = []
    for current, directories, files in os.walk(root, onerror=lambda _error: None):
        directories[:] = [name for name in directories if name not in SKIP_DIRECTORIES]
        if Path(current).name.lower() != "config":
            continue
        for name in ("project.yaml", "project.yml"):
            if name in files:
                candidates.append(Path(current) / name)
                break
        directories[:] = []
        if len(candidates) >= limit:
            break
    by_root: dict[str, ProjectResumeEntry] = {}
    for candidate in candidates:
        entry = _entry(candidate)
        if entry is None:
            continue
        key = os.path.normcase(str(entry.project_root))
        previous = by_root.get(key)
        if previous is None or entry.modified_at > previous.modified_at:
            by_root[key] = entry
    return sorted(
        by_root.values(), key=lambda item: (item.modified_at, str(item.project_root)),
        reverse=True,
    )
