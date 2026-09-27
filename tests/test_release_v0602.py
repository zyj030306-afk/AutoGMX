"""Historical source-archive evidence for AutoGMX 0.6.02."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_V0602_PATHS = {
    "analysis/multimer.py",
    "tests/test_multimer_contract_v0602.py",
    "tests/test_multimer_analysis_v0602.py",
    "tests/test_multimer_gui_v0602.py",
    "tests/test_release_v0602.py",
    "docs/superpowers/specs/2026-08-30-multimer-md-analysis-design.md",
    "docs/superpowers/plans/2026-08-30-multimer-md-analysis.md",
    "docs/updates/MODIFIED_FILES_V0602.md",
    "docs/updates/PYTHON_TEST_REPORT_V0602.md",
}
V0602_TOP_LEVEL_EVIDENCE = {
    "docs/updates/MODIFIED_FILES_V0602.md",
    "docs/updates/PYTHON_TEST_REPORT_V0602.md",
}


def _load_archive_builder() -> ModuleType:
    path = ROOT / "packaging" / "build_release_archives.py"
    spec = importlib.util.spec_from_file_location(
        "autogmx_build_release_archives_v0602",
        path,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot import source archive builder: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ARCHIVES = _load_archive_builder()


def test_v0602_historical_multimer_evidence_exists_and_is_packaged() -> None:
    materialized = {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file()
    }
    source_paths = {
        path.relative_to(ROOT).as_posix() for path in ARCHIVES.source_paths()
    }

    assert REQUIRED_V0602_PATHS.issubset(materialized)
    assert REQUIRED_V0602_PATHS.issubset(source_paths)


def test_source_builder_keeps_v0602_top_level_evidence_members() -> None:
    assert V0602_TOP_LEVEL_EVIDENCE.issubset(set(ARCHIVES.SOURCE_FILES))
