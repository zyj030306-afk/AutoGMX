from __future__ import annotations

import json
from pathlib import Path

from workflow.project_catalog import scan_projects


def _project(root: Path, name: str, *, cpt=False, active=False) -> Path:
    project = root / name
    (project / "config").mkdir(parents=True)
    (project / "09_md").mkdir()
    config = project / "config" / "project.yaml"
    config.write_text(
        "project:\n"
        f"  name: {name}\n"
        f"  output_directory: '{project.as_posix()}'\n"
        "simulation:\n  replicas: 1\n  production_time_ns: 100\n  timestep_fs: 2\n",
        encoding="utf-8",
    )
    if cpt:
        (project / "09_md" / "md.cpt").write_text("checkpoint", encoding="utf-8")
    if active:
        (project / "stage_status.json").write_text(json.dumps({
            "stages": {"md:replica_001": {"status": "running"}},
        }), encoding="utf-8")
    return config


def test_scan_projects_finds_old_and_new_projects_and_deduplicates(tmp_path: Path) -> None:
    first = _project(tmp_path, "first", cpt=True, active=True)
    _project(tmp_path / "nested", "second")
    (first.parent / "project.yml").write_text(first.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "broken" / "config").mkdir(parents=True)
    (tmp_path / "broken" / "config" / "project.yaml").write_text("not: a project\n")

    entries = scan_projects(tmp_path)

    assert {entry.name for entry in entries} == {"first", "second"}
    first_entry = next(entry for entry in entries if entry.name == "first")
    assert first_entry.config_path.name == "project.yaml"
    assert first_entry.has_checkpoint is True
    assert first_entry.active_hint is True


def test_scan_projects_returns_empty_for_missing_root(tmp_path: Path) -> None:
    assert scan_projects(tmp_path / "missing") == []
