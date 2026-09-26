"""Project-level file and software inventories."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping

from .checkpoint import output_fingerprints


# Synchronization files are not simulation outputs. Reading their locked bytes
# through another handle fails on Windows while the workflow owns the project.
_INTERNAL_LOCK_PATHS = frozenset({
    ".workflow_state.lock",
    ".autogmx-control/project.run.lock",
    ".autogmx-control/admission.lock",
    ".autogmx-control/restart.lock",
})


def write_software_versions(project_root: Path, environment: Mapping[str, Any]) -> Path:
    path = Path(project_root) / "software_versions.txt"
    lines = [
        f"gromacs_version={environment.get('gromacs_version', 'not recorded')}",
        f"gromacs_executable={environment.get('gromacs_executable', 'not recorded')}",
        f"python={environment.get('python', 'not recorded')}",
        f"platform={environment.get('platform', 'not recorded')}",
        "optional_tools=" + json.dumps(environment.get("optional_tools", {}), ensure_ascii=False, sort_keys=True),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_file_manifest(project_root: Path) -> Path:
    root = Path(project_root).resolve()
    output = root / "file_manifest.csv"
    files = sorted(
        path for path in root.rglob("*")
        if path.is_file()
        and path.resolve() != output
        and "__pycache__" not in path.parts
        and path.relative_to(root).as_posix() not in _INTERNAL_LOCK_PATHS
    )
    fingerprints = output_fingerprints(files)
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["relative_path", "size_bytes", "mtime_ns", "sha256", "hash_strategy"])
        for item in fingerprints:
            path = Path(str(item["path"]))
            writer.writerow([
                path.relative_to(root).as_posix(), item.get("size", 0),
                item.get("mtime_ns", ""), item.get("sha256", ""), item.get("strategy", ""),
            ])
    return output
