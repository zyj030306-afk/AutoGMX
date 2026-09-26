from __future__ import annotations

import json
from pathlib import Path

import app
import version
import workflow

ROOT = Path(__file__).resolve().parents[1]


def _archives_module():
    import sys

    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as archives  # noqa: PLC0415

    return archives


def test_v0616_source_identity_is_synchronized() -> None:
    current = version.__version__
    assert version.__version__ == app.__version__ == workflow.__version__ == current
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{current}"' in pyproject
    assert f'#define AppVersion "{current}"' in (ROOT / "packaging/installer.iss").read_text(encoding="utf-8")
    assert f'!define APP_VERSION "{current}"' in (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8")


def test_v0616_source_archive_contract(tmp_path: Path, monkeypatch) -> None:
    archives = _archives_module()
    monkeypatch.setattr(archives, "DIST", tmp_path)
    current = version.__version__
    output = archives.build_source_archive(current)
    assert output.name == f"AutoGMX-Source-v{current}.zip"
    manifest = archives.verify_source_archive(output, current)
    assert manifest["version"] == current
    assert manifest["files"] > 0
    with __import__("zipfile").ZipFile(output) as archive:
        payload = json.loads(archive.read(f"AutoGMX-Source-v{current}/source-manifest.json"))
    paths = {row["path"] for row in payload["files"]}
    assert "version.py" in paths
    assert "pyproject.toml" in paths
    assert "tests/test_release_v0617.py" in paths


def test_v0616_source_release_does_not_claim_platform_or_gromacs_verification() -> None:
    notes = (ROOT / "docs/releases/v0.6.17.md").read_text(encoding="utf-8")
    assert "AutoGMX-Source-v0.6.17.zip" in notes
    assert "REAL_WINDOWS_GROMACS_VERIFICATION = NOT RUN" in notes
    assert "GROMACS/" in notes
