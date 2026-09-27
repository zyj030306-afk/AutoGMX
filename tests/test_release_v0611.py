"""Release identity and evidence contract for live MD progress refresh."""

from __future__ import annotations

import re

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 support
    tomllib = None

import app
import workflow
import version
from test_release_v0608 import ROOT, archives


def project_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if tomllib is not None:
        return str(tomllib.loads(text)["project"]["version"])
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', text)
    assert match is not None
    return match.group(1)


def test_v0611_progress_files_remain_packaged_under_newer_release() -> None:
    required = {
        "tests/test_live_progress_v0611.py",
        "tests/test_live_progress_gui_v0611.py",
        "docs/updates/MODIFIED_FILES_V0611.md",
        "docs/updates/PYTHON_TEST_REPORT_V0611.md",
        "docs/updates/v0.6.11.md",
    }
    packaged = {
        path.relative_to(ROOT).as_posix() for path in archives.source_paths()
    }
    assert required <= packaged
