"""Windows installer layer: version single-source, data dirs, Inno/PyInstaller assets."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# --- version single source --------------------------------------------------

def _pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"\s*$', text)
    assert match, "no version in pyproject.toml"
    return match.group(1)


def test_version_is_single_sourced():
    import version
    import app
    assert version.__version__ == _pyproject_version()
    assert app.__version__ == version.__version__


# --- data directories -------------------------------------------------------

def test_data_dir_env_override(monkeypatch, tmp_path):
    from app import paths
    monkeypatch.setenv("AUTOGMX_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("AUTOGMX_CONFIG_DIR", str(tmp_path / "c"))
    assert paths.user_data_dir() == tmp_path / "d"
    assert paths.config_dir() == tmp_path / "c"
    assert paths.logs_dir() == tmp_path / "d" / "logs"
    created = paths.ensure_dirs()
    assert created["logs"].is_dir() and created["config"].is_dir()


def test_windows_appdata_layout(monkeypatch, tmp_path):
    from app import paths
    monkeypatch.delenv("AUTOGMX_DATA_DIR", raising=False)
    monkeypatch.delenv("AUTOGMX_CONFIG_DIR", raising=False)
    monkeypatch.setattr(paths, "_is_windows", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert paths.user_data_dir() == tmp_path / "Local" / "AutoGMX"
    assert paths.config_dir() == tmp_path / "Roaming" / "AutoGMX" / "config"
    # user data never lives under Program Files
    assert "Program Files" not in str(paths.user_data_dir())


# --- packaging assets -------------------------------------------------------

def test_packaging_files_exist():
    for name in (
        "packaging/installer.iss", "packaging/autogmx.spec",
        "packaging/build_windows.ps1", "packaging/build_installer.ps1",
        "packaging/clean_build.ps1", "packaging/verify_build.ps1",
        "packaging/entry_gui.py", "packaging/entry_cli.py",
    ):
        assert (ROOT / name).is_file(), f"missing {name}"


def test_inno_script_has_required_directives():
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    assert '#define AppName "AutoGMX"' in iss
    assert "DefaultDirName={autopf}\\{#AppName}" in iss         # installs to Program Files
    assert "AppId=" in iss                                      # stable id -> upgrade support
    assert "OutputBaseFilename=AutoGMX-Setup-x64" in iss
    assert ".autogmx" in iss                                    # file association
    # uninstall removes only the program dir; user projects are never deleted
    assert "{app}" in iss and "usPostUninstall" in iss
    assert "不会被删除" in iss or "will NOT be removed" in iss


def test_inno_script_is_utf8_bom():
    # Inno Setup needs a UTF-8 BOM to read the Chinese strings correctly.
    assert (ROOT / "packaging" / "installer.iss").read_bytes()[:3] == b"\xef\xbb\xbf"


def test_installer_assets_ship_in_source_archive():
    import sys
    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as bra
    rels = {p.relative_to(bra.ROOT).as_posix() for p in bra.source_paths()}
    for needed in ("version.py", "app/paths.py", "packaging/installer.iss",
                   "packaging/autogmx.spec", "packaging/build_installer.ps1"):
        assert needed in rels, f"{needed} missing from the source archive"


def test_pyinstaller_spec_builds_two_exes():
    spec = (ROOT / "packaging" / "autogmx.spec").read_text(encoding="utf-8")
    assert 'name="AutoGMX"' in spec and 'name="autogmx-cli"' in spec
    assert "console=False" in spec and "console=True" in spec
