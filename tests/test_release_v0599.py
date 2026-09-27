"""Historical release-record regressions for AutoGMX 0.5.99."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as archives  # noqa: E402


RELEASE_RECORDS = {
    "docs/updates/MODIFIED_FILES_V0599.md",
    "docs/updates/PYTHON_TEST_REPORT_V0599.md",
}
REQUIRED_RELEASE_PATHS = {
    "analysis/residue_selection.py",
    "analysis/vmd_residue_focus.py",
    "analysis/residue_dynamics.py",
    "analysis/residue_dynamics_plotting.py",
    "app/gui/residue_focus.py",
    "tests/test_residue_selection_v0599.py",
    "tests/test_vmd_residue_focus_v0599.py",
    "tests/test_residue_dynamics_v0599.py",
    "tests/test_residue_focus_gui_v0599.py",
    "tests/test_residue_focus_integration_v0599.py",
    "tests/test_release_v0599.py",
    "docs/superpowers/specs/2026-08-24-selected-residue-vmd-analysis-design.md",
    "docs/superpowers/plans/2026-08-24-selected-residue-vmd-analysis.md",
    *RELEASE_RECORDS,
}


def test_v0599_source_archive_reserves_all_new_files() -> None:
    assert REQUIRED_RELEASE_PATHS <= set(archives.SOURCE_FILES)
    materialized_paths = REQUIRED_RELEASE_PATHS - RELEASE_RECORDS
    assert all((ROOT / relative).is_file() for relative in materialized_paths)
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    assert materialized_paths <= discovered


def test_v0599_release_records_exist_and_are_discoverable() -> None:
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    for name in sorted(RELEASE_RECORDS):
        assert (ROOT / name).is_file()
        assert name in discovered


def test_v0599_source_archive_name_manifest_and_checksum(
    tmp_path: Path, monkeypatch
) -> None:
    fixture = ROOT / "version.py"
    current = archives.version()
    monkeypatch.setattr(archives, "DIST", tmp_path)
    monkeypatch.setattr(archives, "source_paths", lambda: [fixture])

    output = archives.build_source_archive(current)
    assert output == tmp_path / f"AutoGMX-Source-v{current}.zip"
    checksum = output.with_suffix(".zip.sha256")
    assert checksum.is_file()
    assert checksum.read_text(encoding="ascii") == (
        f"{archives.sha256(output)}  AutoGMX-Source-v{current}.zip\n"
    )

    verified = archives.verify_source_archive(output, current)
    assert verified == {
        "path": str(output),
        "version": current,
        "files": 1,
        "sha256": archives.sha256(output),
    }

    prefix = f"AutoGMX-Source-v{current}/"
    manifest_name = prefix + "source-manifest.json"
    with zipfile.ZipFile(output, "r") as archive:
        names = archive.namelist()
        assert all(name.startswith(prefix) for name in names)
        assert set(names) == {prefix + "version.py", manifest_name}
        manifest = json.loads(archive.read(manifest_name).decode("utf-8"))

    assert manifest["schema_version"] == 1
    assert manifest["version"] == current
    assert [row["path"] for row in manifest["files"]] == ["version.py"]
    assert manifest["files"][0]["size"] == fixture.stat().st_size
    assert manifest["files"][0]["sha256"] == archives.sha256(fixture)
