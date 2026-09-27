"""Historical row-click evidence for AutoGMX 0.6.03."""

from __future__ import annotations

import importlib
import importlib.util
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
REQUIRED_V0603_PATHS = {
    "app/gui/analysis_dataset_panel.py",
    "tests/test_analysis_dataset_panel_v0601.py",
    "tests/test_release_v0603.py",
    "docs/superpowers/specs/2026-08-31-analysis-row-click-check-design.md",
    "docs/superpowers/plans/2026-08-31-analysis-row-click-check.md",
    "docs/updates/MODIFIED_FILES_V0603.md",
    "docs/updates/PYTHON_TEST_REPORT_V0603.md",
}
V0603_TOP_LEVEL_EVIDENCE = {
    "docs/updates/MODIFIED_FILES_V0603.md",
    "docs/updates/PYTHON_TEST_REPORT_V0603.md",
}


def _load_archive_builder() -> ModuleType:
    path = ROOT / "packaging" / "build_release_archives.py"
    spec = importlib.util.spec_from_file_location(
        "autogmx_build_release_archives_v0603",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import source archive builder: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ARCHIVES = _load_archive_builder()


def test_v0603_release_identity_remains_historical_under_newer_release() -> None:
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    workflow = importlib.import_module("workflow")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    current = version.__version__
    assert tuple(int(part) for part in current.split(".")) >= (0, 6, 4)
    assert app.__version__ == current
    assert workflow.__version__ == current
    assert project["project"]["version"] == current

    for relative in ("app/__init__.py", "workflow/__init__.py"):
        source = (ROOT / relative).read_text(encoding="utf-8")
        # Import-failure fallbacks are deliberately non-release identities;
        # the authoritative version is provided by the normal import path.
        assert re.findall(
            r'^\s+__version__\s*=\s*"([^"]+)"\s*$',
            source,
            flags=re.MULTILINE,
        ) == ["0+unknown"]

    assert re.findall(
        r'^#define AppVersion "([^"]+)"$',
        (ROOT / "packaging/installer.iss").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    ) == [current]
    assert re.findall(
        r'^!define APP_VERSION "([^"]+)"$',
        (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8"),
        flags=re.MULTILINE,
    ) == [current]


def test_source_builder_declares_v0603_top_level_evidence() -> None:
    assert V0603_TOP_LEVEL_EVIDENCE.issubset(set(ARCHIVES.SOURCE_FILES))


def test_v0603_required_evidence_exists_and_is_packaged() -> None:
    materialized = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file()
    }
    source_paths = {
        path.relative_to(ROOT).as_posix() for path in ARCHIVES.source_paths()
    }
    missing_on_disk = REQUIRED_V0603_PATHS - materialized
    missing_from_source_archive = REQUIRED_V0603_PATHS - source_paths

    assert not missing_on_disk and not missing_from_source_archive, (
        f"missing on disk: {sorted(missing_on_disk)}; "
        f"missing from source_paths(): {sorted(missing_from_source_archive)}"
    )
