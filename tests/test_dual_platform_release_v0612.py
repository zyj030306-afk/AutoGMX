from __future__ import annotations

import json
import logging
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import build_platform_releases as platform_releases  # noqa: E402
from build_release_archives import build_windows_archive, sha256  # noqa: E402
from build_platform_releases import build_platform_releases, project_version  # noqa: E402

CURRENT_VERSION = project_version(ROOT)


def make_fake_windows_artifacts(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    executable = directory / f"AutoGMX-Setup-v{version}.exe"
    executable.write_bytes(b"MZ-test-autogmx")
    digest = sha256(executable)
    executable.with_suffix(".exe.sha256").write_text(
        f"{digest}  {executable.name}\n", encoding="ascii"
    )
    (directory / "windows-build-report.json").write_text(
        json.dumps(
            {
                "product": "AutoGMX",
                "version": version,
                "executable": str(executable),
                "sha256": digest,
            }
        ),
        encoding="utf-8",
    )
    return directory


def test_windows_archive_accepts_separate_artifact_and_output_directories(
    tmp_path: Path,
) -> None:
    artifacts = make_fake_windows_artifacts(tmp_path / "artifacts", CURRENT_VERSION)
    output = tmp_path / "output"
    result = build_windows_archive(CURRENT_VERSION, output, artifacts)
    assert result == output / f"AutoGMX-Windows-v{CURRENT_VERSION}.zip"
    assert result.is_file()
    assert result.with_suffix(".zip.sha256").is_file()


def test_dual_release_publishes_exactly_two_main_archives(tmp_path: Path) -> None:
    artifacts = make_fake_windows_artifacts(tmp_path / "artifacts", CURRENT_VERSION)
    output = tmp_path / "release"
    result = build_platform_releases(ROOT, output, artifacts)
    assert result.windows_zip.name == f"AutoGMX-Windows-v{CURRENT_VERSION}.zip"
    assert result.linux_tarball.name == f"AutoGMX-Linux-v{CURRENT_VERSION}.tar.gz"
    assert sorted(path.name for path in output.glob("*.zip")) == [result.windows_zip.name]
    assert sorted(path.name for path in output.glob("*.tar.gz")) == [
        result.linux_tarball.name
    ]
    assert result.windows_checksum.read_text(encoding="ascii").split()[0] == sha256(
        result.windows_zip
    )
    assert result.linux_checksum.read_text(encoding="ascii").split()[0] == sha256(
        result.linux_tarball
    )
    manifest = json.loads(result.manifest.read_text(encoding="utf-8"))
    assert manifest["version"] == CURRENT_VERSION
    assert set(manifest["artifacts"]) == {"windows", "linux"}
    assert manifest["artifacts"]["windows"]["file"] == result.windows_zip.name
    assert manifest["artifacts"]["linux"]["file"] == result.linux_tarball.name

    with zipfile.ZipFile(result.windows_zip) as archive:
        assert f"AutoGMX-Setup-v{CURRENT_VERSION}.exe" in archive.namelist()
    with tarfile.open(result.linux_tarball, "r:gz") as archive:
        prefix = f"AutoGMX-Linux-v{CURRENT_VERSION}/"
        names = archive.getnames()
        assert prefix + "server/install_server.sh" in names
        assert archive.getmember(prefix + "server/install_server.sh").mode & 0o111
        assert not any(
            name.lower().endswith((".exe", ".dll", ".bat", ".ps1", ".iss", ".nsi", ".spec"))
            for name in names
        )


def test_failed_platform_build_preserves_previous_complete_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "release"
    output.mkdir()
    marker = output / "previous-complete.txt"
    marker.write_text("keep", encoding="utf-8")
    artifacts = make_fake_windows_artifacts(tmp_path / "artifacts", CURRENT_VERSION)

    def fail_linux(*args, **kwargs):
        raise RuntimeError("linux failed")

    monkeypatch.setattr(platform_releases, "build_linux_release", fail_linux)
    with pytest.raises(RuntimeError, match="linux failed"):
        build_platform_releases(ROOT, output, artifacts)
    assert marker.read_text(encoding="utf-8") == "keep"
    assert list(output.glob("AutoGMX-*")) == []


def test_publish_swap_failure_restores_previous_complete_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "release"
    output.mkdir()
    marker = output / "previous-complete.txt"
    marker.write_text("keep", encoding="utf-8")
    artifacts = make_fake_windows_artifacts(tmp_path / "artifacts", CURRENT_VERSION)
    real_replace = platform_releases.os.replace
    replace_count = 0

    def fail_new_release_swap(source, destination):
        nonlocal replace_count
        replace_count += 1
        if replace_count == 2:
            raise OSError("swap failed")
        return real_replace(source, destination)

    monkeypatch.setattr(platform_releases.os, "replace", fail_new_release_swap)
    with pytest.raises(OSError, match="swap failed"):
        build_platform_releases(ROOT, output, artifacts)
    assert marker.read_text(encoding="utf-8") == "keep"
    assert not list(output.parent.glob(".release.backup-*"))


def test_successful_publish_retains_complete_previous_release_without_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    output = tmp_path / "release"
    output.mkdir()
    (output / "previous-complete.txt").write_text("keep", encoding="utf-8")
    artifacts = make_fake_windows_artifacts(tmp_path / "artifacts", CURRENT_VERSION)
    real_rmtree = platform_releases.shutil.rmtree
    backup_cleanup_attempts: list[Path] = []

    def forbid_backup_cleanup(path, *args, **kwargs):
        if ".release.backup-" in Path(path).name:
            backup_cleanup_attempts.append(Path(path))
            raise AssertionError("publisher must not destructively clean its rollback backup")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(platform_releases.shutil, "rmtree", forbid_backup_cleanup)
    caplog.set_level(logging.INFO, logger=platform_releases.__name__)
    result = build_platform_releases(ROOT, output, artifacts)

    assert backup_cleanup_attempts == []
    assert "retained previous release backup" in caplog.text
    assert result.manifest.is_file()
    assert result.windows_zip.is_file() and result.linux_tarball.is_file()
    assert not (output / "previous-complete.txt").exists()
    backups = list(output.parent.glob(".release.backup-*"))
    assert len(backups) == 1
    assert (backups[0] / "previous-complete.txt").read_text(encoding="utf-8") == "keep"


def test_windows_one_click_build_invokes_dual_platform_publisher() -> None:
    script = (ROOT / "build-windows-exe.ps1").read_text(encoding="utf-8")
    assert "build_platform_releases.py" in script
    assert "build_release_archives.py" not in script


def test_release_batch_describes_both_required_artifacts() -> None:
    text = (ROOT / "Build-AutoGMX-Releases.bat").read_text(encoding="utf-8")
    assert "AutoGMX-Windows-v" in text
    assert "AutoGMX-Linux-v" in text


def test_platform_preflight_failure_does_not_create_missing_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "missing-parent" / "release"

    def fail_preflight(*args, **kwargs):
        raise platform_releases.VersionSyncError("drift")

    monkeypatch.setattr(platform_releases, "prepare_release_version", fail_preflight)
    with pytest.raises(platform_releases.VersionSyncError):
        build_platform_releases(ROOT, output, tmp_path / "artifacts")
    assert not output.parent.exists()


def test_platform_requested_version_mismatch_is_rejected_before_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "missing-parent" / "release"
    monkeypatch.setattr(platform_releases, "prepare_release_version", lambda root: CURRENT_VERSION)
    major, minor, patch = (int(component) for component in CURRENT_VERSION.split("."))
    requested_version = f"{major}.{minor}.{patch + 1}"
    with pytest.raises(platform_releases.VersionSyncError):
        build_platform_releases(ROOT, output, tmp_path / "artifacts", requested_version)
    assert not output.parent.exists()


def test_platform_cli_forwards_explicit_release_version_before_publishing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_prepare(root: Path, requested: str | None = None) -> str:
        captured["prepare"] = (root, requested)
        return "0.6.18"

    def fake_build(root: Path, output: Path, artifacts: Path, release_version: str | None = None):
        captured["build"] = (root, output, artifacts, release_version)
        return type("Release", (), {"as_dict": lambda self: {"version": release_version}})()

    monkeypatch.setattr(platform_releases, "prepare_release_version", fake_prepare)
    monkeypatch.setattr(platform_releases, "build_platform_releases", fake_build)
    assert platform_releases.main([
        "--source-root", str(tmp_path / "source"),
        "--output-dir", str(tmp_path / "output"),
        "--windows-artifact-dir", str(tmp_path / "artifacts"),
        "--release-version", "0.6.18",
    ]) == 0
    assert captured["prepare"] == (tmp_path / "source", "0.6.18")
    assert captured["build"] == (
        tmp_path / "source", tmp_path / "output", tmp_path / "artifacts", "0.6.18"
    )
