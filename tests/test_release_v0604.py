"""Historical release contract for the AutoGMX 0.6.04 maintenance release."""

from __future__ import annotations

import importlib
import re
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import build_release_archives as archives  # noqa: E402


RELEASE_RECORDS = {
    "docs/updates/MODIFIED_FILES_V0604.md",
    "docs/updates/PYTHON_TEST_REPORT_V0604.md",
}


def test_v0604_release_identity_remains_historical_under_newer_release() -> None:
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    workflow = importlib.import_module("workflow")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    current = version.__version__

    assert tuple(int(part) for part in current.split(".")) >= (0, 6, 5)
    assert app.__version__ == current
    assert workflow.__version__ == current
    assert project["project"]["version"] == current
    for package in ("app", "workflow"):
        source = (ROOT / package / "__init__.py").read_text(encoding="utf-8")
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


def test_v0604_release_records_are_present_and_packaged() -> None:
    assert RELEASE_RECORDS <= set(archives.SOURCE_FILES)
    discovered = {
        path.relative_to(ROOT).as_posix() for path in archives.source_paths()
    }
    assert all((ROOT / relative).is_file() for relative in RELEASE_RECORDS)
    assert RELEASE_RECORDS <= discovered
    assert "tests/test_analysis_batch_thread_affinity_v0604.py" in discovered
