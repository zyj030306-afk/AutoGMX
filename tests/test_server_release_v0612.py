from __future__ import annotations

import tarfile
import zipfile
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
from build_server_release import (  # noqa: E402
    VERSION,
    VersionSyncError,
    build_linux_release,
    build_server_release,
    project_version,
    sha256,
    sanitized_archive_payload,
)


def test_project_version_comes_from_pyproject() -> None:
    assert project_version(ROOT) == VERSION


def test_linux_release_has_platform_name_checksum_and_no_zip(tmp_path: Path) -> None:
    result = build_linux_release(ROOT, tmp_path)
    assert result.tarball.name == f"AutoGMX-Linux-v{VERSION}.tar.gz"
    assert result.tar_checksum.read_text(encoding="ascii").split()[0] == sha256(result.tarball)
    assert list(tmp_path.glob("*.zip")) == []

    notes_path = ROOT / f"docs/updates/v{VERSION}.md"
    expected_notes = notes_path.read_text(encoding="utf-8")
    expected_archive_notes = sanitized_archive_payload(notes_path) or notes_path.read_bytes()
    prefix = f"AutoGMX-Linux-v{VERSION}/"
    with tarfile.open(result.tarball, "r:gz") as archive:
        names = archive.getnames()
        for launcher in ("AutoGMX.sh", "install.sh", "run-autogmx.sh"):
            member = archive.getmember(prefix + launcher)
            assert member.mode & 0o111
        assert prefix + "USER_GUIDE.md" in names
        assert prefix + f"docs/updates/v{VERSION}.md" in names
        assert {
            prefix + "docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md",
            prefix + "docs/updates/GUI_CONTRACT_V13_REPORT.md",
            prefix + "docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md",
            prefix + "docs/updates/RELEASE_NOTES_v0.6.24.md",
            prefix + "docs/updates/v0.6.24.md",
            prefix + "docs/updates/ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md",
            prefix + "docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md",
            prefix + "docs/updates/PERFORMANCE_REUSE_V14_REPORT.md",
            prefix + "docs/updates/REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md",
            prefix + "docs/updates/RELEASE_NOTES_v0.6.25.md",
            prefix + "docs/updates/v0.6.25.md",
            prefix + "docs/updates/ANALYSIS_CLOSURE_V15_REPORT.md",
            prefix + "docs/updates/RELEASE_NOTES_v0.6.26.md",
            prefix + "docs/updates/v0.6.26.md",
        } <= set(names)
        root_notes = archive.extractfile(prefix + "RELEASE_NOTES.md")
        archived_notes = archive.extractfile(prefix + f"docs/updates/v{VERSION}.md")
        assert root_notes is not None and archived_notes is not None
        assert root_notes.read().decode("utf-8") == expected_notes
        # The versioned source record follows the source-payload sanitation
        # contract byte-for-byte; generated root notes are text-decoded above.
        assert archived_notes.read() == expected_archive_notes
        source_reports = [
            archive.extractfile(name).read()
            for name in names
            if name.lower().endswith((".md", ".txt"))
        ]
    assert all(str(ROOT).encode("utf-8") not in payload for payload in source_reports)


def test_server_release_builds_both_formats_and_checksums(tmp_path: Path) -> None:
    result = build_server_release(ROOT, tmp_path)
    assert result.zip_path.is_file()
    assert result.tarball.is_file()
    assert result.zip_checksum.read_text(encoding="ascii").split()[0] == sha256(result.zip_path)
    assert result.tar_checksum.read_text(encoding="ascii").split()[0] == sha256(result.tarball)


def test_server_archives_include_cli_and_exclude_runtime(tmp_path: Path) -> None:
    result = build_server_release(ROOT, tmp_path)
    prefix = f"AutoGMX-Server-v{VERSION}/"
    with zipfile.ZipFile(result.zip_path) as archive:
        zip_names = archive.namelist()
    with tarfile.open(result.tarball, "r:gz") as archive:
        tar_names = archive.getnames()
    for names in (zip_names, tar_names):
        assert prefix + "server/install_server.sh" in names
        assert prefix + "server/slurm/autogmx.slurm" in names
        assert prefix + "md_workflow.py" in names
        assert prefix + "RELEASE_NOTES.md" in names
        assert not any("/runtime/" in name for name in names)
        assert not any("\\" in name or name.startswith(("C:", "F:")) for name in names)
        assert len(names) == len(set(names))


def test_server_tar_preserves_shell_executable_bits(tmp_path: Path) -> None:
    result = build_server_release(ROOT, tmp_path)
    member_name = f"AutoGMX-Server-v{VERSION}/server/install_server.sh"
    with tarfile.open(result.tarball, "r:gz") as archive:
        member = archive.getmember(member_name)
    assert member.mode & 0o111


def _seed_release_root(root: Path, version: str = "0.6.17") -> Path:
    (root / "packaging").mkdir(parents=True)
    (root / "workflow").mkdir()
    (root / "docs" / "updates").mkdir(parents=True)
    (root / "server").mkdir()
    (root / "version.py").write_text(f'__version__ = "{version}"\n', encoding="utf-8")
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "fixture"\nversion = "{version}"\n', encoding="utf-8"
    )
    (root / "packaging" / "installer.iss").write_text(
        f'#define AppVersion "{version}"\n', encoding="utf-8"
    )
    (root / "packaging" / "installer.nsi").write_text(
        f'!define APP_VERSION "{version}"\n', encoding="utf-8"
    )
    (root / "workflow" / "runtime_capabilities.py").write_text(
        f'compatibility_generation: str = "v{version}"\n', encoding="utf-8"
    )
    (root / "docs" / "updates" / f"v{version}.md").write_text("fixture notes\n", encoding="utf-8")
    (root / "server" / "install_server.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("builder", [build_server_release, build_linux_release])
def test_server_and_linux_preflight_rejects_drift_without_touching_existing_output(
    tmp_path: Path, builder
) -> None:
    root = _seed_release_root(tmp_path / "source")
    output = tmp_path / "existing-output"
    output.mkdir()
    sentinel = output / "sentinel.bin"
    sentinel.write_bytes(b"preserve-me")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.6.16"\n', encoding="utf-8"
    )

    with pytest.raises(VersionSyncError):
        builder(root, output)
    assert sentinel.read_bytes() == b"preserve-me"
    assert sorted(path.name for path in output.iterdir()) == ["sentinel.bin"]


@pytest.mark.parametrize("builder", [build_server_release, build_linux_release])
def test_server_and_linux_requested_version_mismatch_is_fail_closed(
    tmp_path: Path, builder
) -> None:
    root = _seed_release_root(tmp_path / "source")
    output = tmp_path / "missing-output"
    with pytest.raises(VersionSyncError):
        builder(root, output, "0.6.18")
    assert not output.exists()


def test_server_cli_forwards_explicit_release_version_before_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import build_server_release as module

    captured: dict[str, object] = {}

    def fake_prepare(root: Path, requested: str | None = None) -> str:
        captured["prepare"] = (root, requested)
        return "0.6.18"

    def fake_build(root: Path, output: Path, release_version: str | None = None):
        captured["build"] = (root, output, release_version)
        return type(
            "Result",
            (),
            {
                "zip_path": output / "a.zip",
                "zip_checksum": output / "a.zip.sha256",
                "tarball": output / "a.tar.gz",
                "tar_checksum": output / "a.tar.gz.sha256",
                "release_notes": output / "RELEASE_NOTES.md",
            },
        )()

    monkeypatch.setattr(module, "prepare_release_version", fake_prepare)
    monkeypatch.setattr(module, "build_server_release", fake_build)
    assert module.main(["--source-root", str(tmp_path / "source"), "--output-dir", str(tmp_path / "out"), "--release-version", "0.6.18"]) == 0
    assert captured["prepare"] == (tmp_path / "source", "0.6.18")
    assert captured["build"] == (tmp_path / "source", tmp_path / "out", "0.6.18")


def test_linux_only_cli_builds_no_server_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import build_server_release as module

    captured: list[tuple[Path, Path, str | None]] = []

    def fake_build(root: Path, output: Path, version: str | None = None):
        captured.append((root, output, version))
        return type("LinuxResult", (), {
            "tarball": output / "AutoGMX-Linux-v0.6.20.tar.gz",
            "tar_checksum": output / "AutoGMX-Linux-v0.6.20.tar.gz.sha256",
            "release_notes": output / "LINUX_RELEASE_NOTES.md",
        })()

    monkeypatch.setattr(module, "prepare_release_version", lambda _root, _requested: "0.6.20")
    monkeypatch.setattr(module, "build_linux_release", fake_build)
    monkeypatch.setattr(module, "build_server_release", lambda *_args: pytest.fail("server archive built"))
    assert module.main([
        "--source-root", str(tmp_path / "source"), "--output-dir", str(tmp_path / "out"),
        "--linux-only", "--release-version", "0.6.20",
    ]) == 0
    assert captured == [(tmp_path / "source", tmp_path / "out", "0.6.20")]
