from __future__ import annotations

import json
import sys
from pathlib import Path

import app
import version
import workflow


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

from build_platform_releases import (  # noqa: E402
    _release_from_output,
    build_platform_releases,
    verify_release_pair,
)
from build_release_archives import sha256  # noqa: E402


def _fake_windows_artifacts(directory: Path, release_version: str) -> Path:
    """Create the minimal, internally consistent Windows build inputs.

    The release-pair contract is exercised without claiming that a test byte
    string is a production Windows executable.
    """

    directory.mkdir(parents=True, exist_ok=True)
    executable = directory / f"AutoGMX-Setup-v{release_version}.exe"
    executable.write_bytes(b"MZ-test-autogmx-v0615")
    digest = sha256(executable)
    executable.with_suffix(".exe.sha256").write_text(
        f"{digest}  {executable.name}\n", encoding="ascii"
    )
    (directory / "windows-build-report.json").write_text(
        json.dumps(
            {
                "product": "AutoGMX",
                "version": release_version,
                "executable": str(executable),
                "sha256": digest,
            }
        ),
        encoding="utf-8",
    )
    return directory


def test_v0615_metadata_is_retained_as_historical_release_evidence() -> None:
    # v0.6.15 remains historical; the active source identity is authoritative.
    assert version.__version__ == app.__version__ == workflow.__version__
    notes = (ROOT / "docs/releases/v0.6.15.md").read_text(encoding="utf-8")
    assert "# AutoGMX v0.6.15" in notes


def test_v0615_release_notes_state_safe_stop_and_real_windows_boundary() -> None:
    notes = (ROOT / "docs/releases/v0.6.15.md").read_text(encoding="utf-8")
    for phrase in (
        "STOP_REQUESTED",
        "SIGNAL_SENT",
        "CHECKPOINT_VALID",
        "STOPPED_SAFE",
        "STOPPED_FORCE",
        "NOT VERIFIED ON REAL WINDOWS PROCESS CONTROL",
        "AutoGMX-Windows-v0.6.15.zip",
        "AutoGMX-Linux-v0.6.15.tar.gz",
    ):
        assert phrase in notes


def test_v0615_paired_release_names_checksums_and_manifest(tmp_path: Path) -> None:
    # Keep the generic paired-release contract covered while the active source
    # identity is owned by the shared version authority.
    release_version = version.__version__
    expected = _release_from_output(release_version, tmp_path / "release")
    assert expected.windows_zip.name == f"AutoGMX-Windows-v{release_version}.zip"
    assert expected.linux_tarball.name == f"AutoGMX-Linux-v{release_version}.tar.gz"

    release = build_platform_releases(
        ROOT,
        expected.output_dir,
        _fake_windows_artifacts(tmp_path / "windows-artifacts", release_version),
    )
    manifest = verify_release_pair(release)

    assert release.windows_zip == expected.windows_zip
    assert release.linux_tarball == expected.linux_tarball
    assert release.windows_checksum.read_text(encoding="ascii").split() == [
        sha256(release.windows_zip),
        release.windows_zip.name,
    ]
    assert release.linux_checksum.read_text(encoding="ascii").split() == [
        sha256(release.linux_tarball),
        release.linux_tarball.name,
    ]
    assert manifest["complete"] is True
    assert manifest["version"] == release_version
    assert (release.manifest).is_file()
