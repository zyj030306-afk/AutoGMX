"""Release-contract regressions for the AutoGMX 0.6.00 source release."""

from __future__ import annotations

import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

import app
import version
import workflow


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_release_archives as archives  # noqa: E402


RELEASE_RECORDS = {
    "docs/updates/MODIFIED_FILES_V0600.md",
    "docs/updates/PYTHON_TEST_REPORT_V0600.md",
}
REQUIRED_RELEASE_PATHS = {
    "analysis/residue_interactions.py",
    "analysis/residue_interaction_plotting.py",
    "tests/test_residue_interactions_v0600.py",
    "tests/test_residue_interactions_gui_v0600.py",
    "tests/test_residue_interactions_integration_v0600.py",
    "tests/test_release_v0600.py",
    "docs/superpowers/specs/2026-08-25-selected-residue-interaction-analysis-design.md",
    "docs/superpowers/plans/2026-08-25-selected-residue-interaction-analysis.md",
    *RELEASE_RECORDS,
}


def test_all_current_version_identifiers_remain_synchronized_after_v0600() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    current = version.__version__
    assert tuple(int(part) for part in current.split(".")) >= (0, 6, 0)
    assert app.__version__ == current
    assert workflow.__version__ == current
    assert project["project"]["version"] == current
    for package in ("app", "workflow"):
        source = (ROOT / package / "__init__.py").read_text(encoding="utf-8")
        fallback_versions = re.findall(
            r'^\s+__version__\s*=\s*"([^"]+)"\s*$', source, flags=re.MULTILINE
        )
        # Import-failure fallbacks are deliberately non-release identities;
        # the authoritative version is provided by the normal import path.
        assert fallback_versions == ["0+unknown"]

    installer_iss = (ROOT / "packaging" / "installer.iss").read_text(
        encoding="utf-8"
    )
    installer_nsi = (ROOT / "packaging" / "installer.nsi").read_text(
        encoding="utf-8"
    )
    assert re.findall(
        r'^#define AppVersion "([^"]+)"$', installer_iss, flags=re.MULTILINE
    ) == [current]
    assert re.findall(
        r'^!define APP_VERSION "([^"]+)"$', installer_nsi, flags=re.MULTILINE
    ) == [current]


def test_v0600_source_discovery_reserves_required_files_and_excludes_transients() -> None:
    assert REQUIRED_RELEASE_PATHS <= set(archives.SOURCE_FILES)
    materialized_paths = REQUIRED_RELEASE_PATHS - RELEASE_RECORDS
    assert all((ROOT / relative).is_file() for relative in materialized_paths)
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    assert materialized_paths <= discovered
    for relative in discovered:
        parts = Path(relative).parts
        assert not any(
            part in {"__pycache__", ".pytest_cache", ".test-venv"}
            or part.startswith(".tmp")
            for part in parts
        )
        assert Path(relative).suffix.lower() not in {".exe", ".pyc", ".pyo"}


def test_v0600_release_records_exist_and_are_discoverable() -> None:
    discovered = {
        path.relative_to(ROOT).as_posix()
        for path in archives.source_paths()
    }
    for name in sorted(RELEASE_RECORDS):
        assert (ROOT / name).is_file()
        assert name in discovered


def test_v0600_source_archive_name_manifest_checksum_and_hygiene(
    tmp_path: Path, monkeypatch
) -> None:
    fixture = ROOT / "version.py"
    current = archives.version()
    monkeypatch.setattr(archives, "DIST", tmp_path)
    monkeypatch.setattr(archives, "source_paths", lambda: [fixture])

    output = archives.build_source_archive(current)
    assert output == tmp_path / f"AutoGMX-Source-v{current}.zip"
    checksum = output.with_suffix(".zip.sha256")
    assert checksum.is_file()
    assert checksum.read_text(encoding="ascii") == (
        f"{archives.sha256(output)}  AutoGMX-Source-v{current}.zip\n"
    )

    verified = archives.verify_source_archive(output, current)
    assert verified == {
        "path": str(output),
        "version": current,
        "files": 1,
        "sha256": archives.sha256(output),
    }

    prefix = f"AutoGMX-Source-v{current}/"
    manifest_name = prefix + "source-manifest.json"
    with zipfile.ZipFile(output, "r") as archive:
        names = archive.namelist()
        assert all(name.startswith(prefix) for name in names)
        assert set(names) == {prefix + "version.py", manifest_name}
        assert not any(name.lower().endswith(".exe") for name in names)
        manifest = json.loads(archive.read(manifest_name).decode("utf-8"))

    assert manifest["schema_version"] == 1
    assert manifest["version"] == current
    assert [row["path"] for row in manifest["files"]] == ["version.py"]
    assert manifest["files"][0]["size"] == fixture.stat().st_size
    assert manifest["files"][0]["sha256"] == archives.sha256(fixture)


def test_v0600_user_docs_cover_selected_residue_interaction_contract() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    guide = (ROOT / "USER_GUIDE.md").read_text(encoding="utf-8")
    installation = (ROOT / "INSTALLATION.md").read_text(encoding="utf-8")
    combined = readme + "\n" + guide

    for text in (
        "### Windows 0.6.00 默认一键入口",
        "AutoGMX-Source-v0.6.00.zip",
        "把 0.6.00 解压到新的本机目录",
        "需要回滚时关闭 0.6.00",
        "不要用旧版本覆盖 0.6.00 的源码",
    ):
        assert text in installation
    assert "解压 0.6.00 源码包并双击 AutoGMX.bat" in guide
    assert "从新解压的 0.6.00 目录双击 `AutoGMX.bat`" in guide

    for document in (readme, guide):
        assert "分析所选氨基酸之间的距离、接触和氢键" in document
        assert "默认不勾选" in document
        assert "仅" in document and "选择" in document
        assert "interactions/" in document
        assert "不能证明" in document

    for text in (
        "1–50",
        "表格",
        "并集",
        "重原子 RMSD",
        "RMSF",
        "质心位移",
        "φ",
        "ψ",
        "χ1–χ4",
        "0.45 nm",
        "0.35 nm",
        "150°",
        "不可用",
        "所有存储帧",
        "PBC",
        "nm",
        "Å",
        "双单位",
        "热图",
        "前 20",
        "analysis_standalone/selected_residues/interactions/",
    ):
        assert text in combined
