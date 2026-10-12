"""The release packaging bakes the current source + one-click build into both packages (0.5.5)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as bra  # noqa: E402
import build_windows_exe as bwe  # noqa: E402


def test_source_archive_includes_new_module_and_build_entrypoints():
    rels = {path.relative_to(bra.ROOT).as_posix() for path in bra.source_paths()}
    for needed in (
        "analysis/energy_landscape.py",
        "tests/test_energy_landscape_v055.py",
        "uninstall.py",
        "installer/shortcuts.py",
        "workflow/ligand_identity.py",
        "workflow/rcsb_search.py",
        "tests/test_rcsb_reverse_search.py",
        "build-windows-exe.ps1",
        "Build-AutoGMX-Windows.bat",
        "workflow/heme.py",
        "app/gui/heme_panel.py",
        "tests/test_heme_workflow_v0565.py",
        "workflow/phosphate_buffer.py",
        "app/gui/phosphate_buffer_panel.py",
        "tests/test_phosphate_buffer_v0566.py",
        "tests/test_buffer_presets_v0567.py",
        "workflow/explicit_buffer.py",
        "app/gui/explicit_buffer_panel.py",
        "tests/test_explicit_buffers_v0568.py",
        "workflow/buffer_library.py",
        "tests/test_buffer_autoparam_v0569.py",
        "tests/test_ligand_folder_import_v0569.py",
        "tests/test_resume_structure_recovery_v0570.py",
        "tests/test_gui_close_guard_v0570.py",
            "docs/updates/MODIFIED_FILES_V0570.md",
            "docs/updates/PYTHON_TEST_REPORT_V0570.md",
            "docs/updates/MODIFIED_FILES_V0571.md",
            "docs/updates/PYTHON_TEST_REPORT_V0571.md",
            "docs/updates/MODIFIED_FILES_V0572.md",
            "docs/updates/PYTHON_TEST_REPORT_V0572.md",
            "docs/updates/MODIFIED_FILES_V0573.md",
            "docs/updates/PYTHON_TEST_REPORT_V0573.md",
            "docs/updates/MODIFIED_FILES_V0574.md",
            "docs/updates/PYTHON_TEST_REPORT_V0574.md",
            "docs/updates/MODIFIED_FILES_V0575.md",
            "docs/updates/PYTHON_TEST_REPORT_V0575.md",
            "docs/updates/MODIFIED_FILES_V0576.md",
            "docs/updates/PYTHON_TEST_REPORT_V0576.md",
            "docs/updates/MODIFIED_FILES_V0579.md",
            "docs/updates/PYTHON_TEST_REPORT_V0579.md",
            "docs/updates/MODIFIED_FILES_V0580.md",
            "docs/updates/PYTHON_TEST_REPORT_V0580.md",
            "docs/updates/MODIFIED_FILES_V0581.md",
            "docs/updates/PYTHON_TEST_REPORT_V0581.md",
            "docs/updates/MODIFIED_FILES_V0582.md",
            "docs/updates/PYTHON_TEST_REPORT_V0582.md",
            "docs/updates/MODIFIED_FILES_V0583.md",
            "docs/updates/PYTHON_TEST_REPORT_V0583.md",
            "docs/updates/MODIFIED_FILES_V0584.md",
            "docs/updates/PYTHON_TEST_REPORT_V0584.md",
            "docs/updates/MODIFIED_FILES_V0585.md",
            "docs/updates/PYTHON_TEST_REPORT_V0585.md",
            "docs/updates/MODIFIED_FILES_V0586.md",
            "docs/updates/PYTHON_TEST_REPORT_V0586.md",
            "docs/updates/MODIFIED_FILES_V0587.md",
            "docs/updates/PYTHON_TEST_REPORT_V0587.md",
            "docs/updates/MODIFIED_FILES_V0588.md",
            "docs/updates/PYTHON_TEST_REPORT_V0588.md",
            "docs/updates/MODIFIED_FILES_V0589.md",
            "docs/updates/PYTHON_TEST_REPORT_V0589.md",
            "docs/updates/MODIFIED_FILES_V0590.md",
            "docs/updates/PYTHON_TEST_REPORT_V0590.md",
        "docs/updates/PONYTAIL_AUDIT_V0563.md",
    ):
        assert needed in rels, f"source archive is missing {needed}"


def test_exe_payload_lists_new_code_and_one_click_build():
    # PACKAGE_DIRS/FILES are exactly what prepare_payload() bakes into the EXE.
    assert "analysis" in bwe.PACKAGE_DIRS
    assert "workflow" in bwe.PACKAGE_DIRS
    assert "compatibility" in bwe.PYINSTALLER_DATA_DIRS
    assert (bwe.ROOT / "analysis" / "energy_landscape.py").is_file()
    assert (bwe.ROOT / "workflow" / "rcsb_search.py").is_file()
    for needed in ("Build-AutoGMX-Windows.bat", "build-windows-exe.ps1", "requirements-build.txt", "uninstall.py"):
        assert needed in bwe.PACKAGE_FILES, f"EXE payload is missing {needed}"


def test_windows_and_source_versions_are_consistent():
    # Both builders read the same project version, so the fused EXE and zips always agree.
    assert bra.version() == bwe.project_version()


def test_windows_exe_main_preflights_and_forwards_explicit_version_without_toolchain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_prepare(root: Path, requested: str | None = None) -> str:
        captured["prepare"] = (root, requested)
        return "0.6.18"

    monkeypatch.setattr(bwe, "prepare_release_version", fake_prepare)
    monkeypatch.setattr(bwe.os, "name", "posix")
    monkeypatch.setattr(bwe, "BUILD", tmp_path / "build")
    monkeypatch.setattr(bwe, "PAYLOAD", tmp_path / "build" / "payload")
    monkeypatch.setattr(bwe, "DIST", tmp_path / "dist")
    with pytest.raises(SystemExit, match="must be built on Windows"):
        bwe.main(["--release-version", "0.6.18"])
    assert captured["prepare"] == (bwe.ROOT, "0.6.18")
    assert not (tmp_path / "build").exists()
    assert not (tmp_path / "dist").exists()


def test_windows_exe_drift_fails_before_os_or_payload_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_preflight(*args, **kwargs):
        raise bwe.VersionSyncError("drift")

    monkeypatch.setattr(bwe, "prepare_release_version", fail_preflight)
    monkeypatch.setattr(bwe.os, "name", "posix")
    monkeypatch.setattr(bwe, "BUILD", tmp_path / "build")
    monkeypatch.setattr(bwe, "PAYLOAD", tmp_path / "build" / "payload")
    monkeypatch.setattr(bwe, "DIST", tmp_path / "dist")
    with pytest.raises(bwe.VersionSyncError, match="drift"):
        bwe.main([])
    assert not (tmp_path / "build").exists()
    assert not (tmp_path / "dist").exists()
