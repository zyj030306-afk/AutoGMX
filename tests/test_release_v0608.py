"""Release contract for the AutoGMX 0.6.08 cuFFT fallback."""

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
    "docs/updates/MODIFIED_FILES_V0608.md",
    "docs/updates/PYTHON_TEST_REPORT_V0608.md",
}
REQUIRED_V0608_PATHS = {
    "workflow/mdrun_recovery.py",
    "tests/test_mdrun_cufft_recovery_v0608.py",
    "tests/test_release_v0608.py",
    "docs/superpowers/specs/2026-09-03-v0608-cufft-fallback-design.md",
    "docs/superpowers/plans/2026-09-04-v0608-cufft-fallback.md",
    *RELEASE_RECORDS,
}


def test_v0608_release_identity_is_synchronized_under_newer_release() -> None:
    version = importlib.import_module("version")
    app = importlib.import_module("app")
    workflow = importlib.import_module("workflow")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    current = version.__version__
    assert tuple(int(part) for part in current.split(".")) >= (0, 6, 8)
    assert app.__version__ == current
    assert workflow.__version__ == current
    assert project["project"]["version"] == current
    for relative in ("app/__init__.py", "workflow/__init__.py"):
        source = (ROOT / relative).read_text(encoding="utf-8")
        # Import-failure fallbacks are deliberately non-release identities;
        # the authoritative version is provided by the normal import path.
        assert re.findall(
            r'^\s+__version__\s*=\s*"([^"]+)"\s*$', source, flags=re.MULTILINE,
        ) == ["0+unknown"]

    installer_iss = (ROOT / "packaging/installer.iss").read_text(encoding="utf-8")
    assert re.findall(
        r'^#define AppVersion "([^"]+)"$', installer_iss, flags=re.MULTILINE,
    ) == [current]
    # The shipped script resolves the active version and passes it to ISCC;
    # a comment showing a manually typed historical command is not the build.
    installer_builder = (ROOT / "packaging/build_installer.ps1").read_text(encoding="utf-8")
    assert '"/DAppVersion=$Version"' in installer_builder

    installer_nsi = (ROOT / "packaging/installer.nsi").read_text(encoding="utf-8")
    assert re.findall(
        r'^!define APP_VERSION "([^"]+)"$', installer_nsi, flags=re.MULTILINE,
    ) == [current]
    nsis_builders = (
        ROOT / "packaging/build-offline-installer.ps1",
        ROOT / "packaging/build-online-installer.ps1",
    )
    assert all(
        '"/DAPP_VERSION=$Version"' in path.read_text(encoding="utf-8")
        for path in nsis_builders
    )


def test_v0608_release_evidence_exists_and_is_packaged() -> None:
    assert RELEASE_RECORDS <= set(archives.SOURCE_FILES)
    assert all((ROOT / relative).is_file() for relative in REQUIRED_V0608_PATHS)
    discovered = {
        path.relative_to(ROOT).as_posix() for path in archives.source_paths()
    }
    assert REQUIRED_V0608_PATHS <= discovered


def test_source_archive_excludes_molecular_runtime_files() -> None:
    forbidden = {".pdb", ".ent", ".cif", ".xtc", ".trr", ".edr"}
    discovered = archives.source_paths()
    molecular = {
        path.relative_to(ROOT).as_posix()
        for path in discovered
        if path.suffix.lower() in forbidden
    }
    assert molecular == {"examples/two_peptide_complex.pdb"}
