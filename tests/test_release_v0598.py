"""Release-contract regressions for AutoGMX 0.5.98."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as archives  # noqa: E402


def test_source_archive_reserves_v0598_release_records() -> None:
    listed = set(archives.SOURCE_FILES)
    assert "docs/updates/MODIFIED_FILES_V0598.md" in listed
    assert "docs/updates/PYTHON_TEST_REPORT_V0598.md" in listed


def test_v0598_release_records_exist_and_are_discoverable() -> None:
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    for name in ("docs/updates/MODIFIED_FILES_V0598.md", "docs/updates/PYTHON_TEST_REPORT_V0598.md"):
        assert (ROOT / name).is_file()
        assert name in discovered
