"""Deployment layer: dependency manifest, NSIS installer, packaging inclusion (0.5.5)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_deploy_files_exist():
    for name in (
        "packaging/dependency-manifest.yaml", "packaging/installer.nsi",
        "packaging/build-offline-installer.ps1", "packaging/build-online-installer.ps1",
        "packaging/verify-installer.ps1",
    ):
        assert (ROOT / name).is_file(), f"missing {name}"


def test_nsis_script_directives_and_encoding():
    raw = (ROOT / "packaging" / "installer.nsi").read_bytes()
    assert raw[:3] == b"\xef\xbb\xbf"           # UTF-8 BOM so Unicode NSIS reads Chinese
    nsi = raw.decode("utf-8-sig")
    assert "Unicode true" in nsi
    assert "$PROGRAMFILES64" in nsi              # installs into Program Files
    assert 'MUI_LANGUAGE "SimpChinese"' in nsi and 'MUI_LANGUAGE "English"' in nsi
    assert ".autogmx" in nsi                     # file association
    assert 'Section "Uninstall"' in nsi
    assert "will NOT be removed" in nsi          # projects preserved on uninstall


def test_dependency_manifest_parses():
    try:
        import yaml
    except ImportError:
        import pytest
        pytest.skip("PyYAML not installed")
    data = yaml.safe_load((ROOT / "packaging" / "dependency-manifest.yaml").read_text(encoding="utf-8"))
    assert data["product"] == "AutoGMX"
    env = data["components"]["autogmx_ligand_environment"]
    assert env["conda_environment"] == "autogmx-ligand"
    assert "acpype" in " ".join(env["dependencies"])
    assert data["installer"]["output"] == "AutoGMX-Setup-x64.exe"


def test_virtualization_package_ships_in_source_archive():
    sys.path.insert(0, str(ROOT / "packaging"))
    import build_release_archives as bra
    rels = {p.relative_to(bra.ROOT).as_posix() for p in bra.source_paths()}
    for needed in (
        "virtualization/base.py", "virtualization/wsl_backend.py",
        "virtualization/ssh_vm_backend.py", "virtualization/manager.py",
        "installer/install_state.py", "packaging/installer.nsi",
        "packaging/dependency-manifest.yaml",
    ):
        assert needed in rels, f"{needed} missing from source archive"


def test_virtualization_importable_and_wired():
    import virtualization as v
    assert hasattr(v, "select_backend") and hasattr(v, "WSLBackend") and hasattr(v, "SSHVirtualMachineBackend")
    assert issubclass(v.WSLBackend, v.LinuxBackend) and issubclass(v.SSHVirtualMachineBackend, v.LinuxBackend)
