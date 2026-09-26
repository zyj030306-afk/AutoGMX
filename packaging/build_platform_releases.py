#!/usr/bin/env python3
"""Build, verify, and atomically publish paired Windows and Linux releases."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tarfile
import tempfile
import time
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

from build_release_archives import build_windows_archive, sha256
from build_server_release import LinuxRelease, build_linux_release, project_version
try:
    from .versioning import VersionSyncError, prepare_release_version
except ImportError:  # script/module execution from the packaging directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from versioning import VersionSyncError, prepare_release_version  # type: ignore[no-redef]


LOG = logging.getLogger(__name__)


def _replace_with_retry(source: Path, target: Path, *, attempts: int = 8) -> None:
    """Atomically rename a release path, tolerating brief Windows locks."""
    last_error: PermissionError | None = None
    for attempt in range(max(1, int(attempts))):
        try:
            os.replace(source, target)
            return
        except PermissionError as exc:
            last_error = exc
            if attempt + 1 >= max(1, int(attempts)):
                raise
            time.sleep(0.025 * (attempt + 1))
    if last_error is not None:  # pragma: no cover - defensive loop guard
        raise last_error


@dataclass(frozen=True)
class PlatformRelease:
    version: str
    output_dir: Path
    windows_zip: Path
    windows_checksum: Path
    linux_tarball: Path
    linux_checksum: Path
    manifest: Path

    def as_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "output_dir": str(self.output_dir),
            "windows_zip": str(self.windows_zip),
            "windows_checksum": str(self.windows_checksum),
            "linux_tarball": str(self.linux_tarball),
            "linux_checksum": str(self.linux_checksum),
            "manifest": str(self.manifest),
        }


def _release_from_output(version: str, output_dir: Path) -> PlatformRelease:
    output = Path(output_dir).resolve()
    windows_zip = output / f"AutoGMX-Windows-v{version}.zip"
    linux_tarball = output / f"AutoGMX-Linux-v{version}.tar.gz"
    return PlatformRelease(
        version=version,
        output_dir=output,
        windows_zip=windows_zip,
        windows_checksum=windows_zip.with_name(windows_zip.name + ".sha256"),
        linux_tarball=linux_tarball,
        linux_checksum=linux_tarball.with_name(linux_tarball.name + ".sha256"),
        manifest=output / "RELEASE_MANIFEST.json",
    )


def _verify_checksum(archive: Path, checksum: Path) -> str:
    if not archive.is_file() or not checksum.is_file():
        raise RuntimeError(f"Release artifact or checksum is missing: {archive}, {checksum}")
    fields = checksum.read_text(encoding="ascii").split()
    if len(fields) != 2 or fields[1] != archive.name:
        raise RuntimeError(f"Malformed checksum file: {checksum}")
    actual = sha256(archive)
    if fields[0].lower() != actual:
        raise RuntimeError(f"SHA-256 mismatch for {archive.name}")
    return actual


def _verify_windows_archive(path: Path, version: str) -> None:
    executable_name = f"AutoGMX-Setup-v{version}.exe"
    required = {
        executable_name,
        executable_name + ".sha256",
        "windows-build-report.json",
        "INSTALLATION.md",
        "README.md",
        "USER_GUIDE.md",
    }
    with zipfile.ZipFile(path, "r") as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise RuntimeError("Windows ZIP contains duplicate members")
        missing = sorted(required - set(names))
        if missing:
            raise RuntimeError(f"Windows ZIP is missing required members: {missing}")
        report = json.loads(archive.read("windows-build-report.json").decode("utf-8"))
        if report.get("version") != version:
            raise RuntimeError("Windows build report version does not match the release")
        executable_digest = hashlib.sha256(archive.read(executable_name)).hexdigest()
        checksum_fields = archive.read(executable_name + ".sha256").decode("ascii").split()
        if checksum_fields != [executable_digest, executable_name]:
            raise RuntimeError("Windows executable checksum inside the ZIP is invalid")
        if str(report.get("sha256", "")).lower() != executable_digest:
            raise RuntimeError("Windows build report executable checksum is invalid")


def _verify_linux_archive(path: Path, version: str) -> None:
    prefix = f"AutoGMX-Linux-v{version}/"
    required = {
        prefix + "server/install_server.sh",
        prefix + "server/autogmx-server",
        prefix + "server/doctor.sh",
        prefix + "server/run_autogmx.sh",
        prefix + "server/slurm/autogmx.slurm",
        prefix + "md_workflow.py",
        prefix + "version.py",
        prefix + "RELEASE_NOTES.md",
    }
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
        names = [member.name for member in members]
        if len(names) != len(set(names)):
            raise RuntimeError("Linux TAR.GZ contains duplicate members")
        missing = sorted(required - set(names))
        if missing:
            raise RuntimeError(f"Linux TAR.GZ is missing required members: {missing}")
        for name in names:
            if not name.startswith(prefix) or "\\" in name or re.match(r"^[A-Za-z]:", name):
                raise RuntimeError(f"Linux archive contains an invalid path: {name}")
            if name.lower().endswith(
                (".exe", ".dll", ".bat", ".ps1", ".iss", ".nsi", ".spec")
            ):
                raise RuntimeError(f"Linux archive contains a Windows-only artifact: {name}")
            relative_parts = Path(name.removeprefix(prefix)).parts
            if "runtime" in relative_parts:
                raise RuntimeError(f"Linux archive contains a runtime path: {name}")
        executable_members = {
            prefix + "server/install_server.sh",
            prefix + "server/autogmx-server",
            prefix + "server/doctor.sh",
            prefix + "server/run_autogmx.sh",
            prefix + "server/slurm/autogmx.slurm",
        }
        for name in executable_members:
            if archive.getmember(name).mode & 0o111 == 0:
                raise RuntimeError(f"Linux executable bit is missing: {name}")
        version_handle = archive.extractfile(prefix + "version.py")
        if version_handle is None:
            raise RuntimeError("Cannot read version.py from Linux archive")
        version_text = version_handle.read().decode("utf-8")
        if not re.search(rf'(?m)^__version__\s*=\s*"{re.escape(version)}"\s*$', version_text):
            raise RuntimeError("Linux archive version.py does not match the release")


def verify_release_pair(release: PlatformRelease) -> dict[str, object]:
    """Reopen and validate both platform artifacts and their checksums."""
    output = release.output_dir
    zip_files = sorted(output.glob("*.zip"))
    tar_files = sorted(output.glob("*.tar.gz"))
    if zip_files != [release.windows_zip] or tar_files != [release.linux_tarball]:
        raise RuntimeError(
            "A complete release must contain exactly one Windows ZIP and one Linux TAR.GZ"
        )
    windows_digest = _verify_checksum(release.windows_zip, release.windows_checksum)
    linux_digest = _verify_checksum(release.linux_tarball, release.linux_checksum)
    _verify_windows_archive(release.windows_zip, release.version)
    _verify_linux_archive(release.linux_tarball, release.version)
    return {
        "schema_version": 1,
        "product": "AutoGMX paired platform release",
        "version": release.version,
        "complete": True,
        "artifacts": {
            "windows": {
                "file": release.windows_zip.name,
                "size": release.windows_zip.stat().st_size,
                "sha256": windows_digest,
            },
            "linux": {
                "file": release.linux_tarball.name,
                "size": release.linux_tarball.stat().st_size,
                "sha256": linux_digest,
            },
        },
    }


def _publish_directory(staging: Path, final: Path) -> None:
    backup = final.parent / f".{final.name}.backup-{uuid.uuid4().hex}"
    moved_previous = False
    try:
        if final.exists():
            _replace_with_retry(final, backup)
            moved_previous = True
        _replace_with_retry(staging, final)
    except BaseException:
        if moved_previous and backup.exists() and not final.exists():
            _replace_with_retry(backup, final)
        raise
    else:
        if moved_previous and backup.exists():
            try:
                LOG.info(
                    "Release was published successfully; retained previous release "
                    "backup for explicit maintenance: %s",
                    backup,
                )
            except Exception:
                # Publication is already committed; diagnostics cannot
                # change the successful API outcome.
                pass


def build_platform_releases(
    source_root: Path,
    output_dir: Path,
    windows_artifact_dir: Path,
    release_version: str | None = None,
) -> PlatformRelease:
    """Build both platforms in staging and publish only after full verification."""
    root = Path(source_root).resolve()
    final = Path(output_dir).resolve()
    artifacts = Path(windows_artifact_dir).resolve()
    # Validate the complete release contract before creating staging/output
    # directories.  Library callers cannot silently synchronize a mismatch.
    version = prepare_release_version(root)
    if release_version is not None and release_version != version:
        raise VersionSyncError(
            f"Requested release version {release_version} differs from authoritative version {version}"
        )
    final.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{final.name}.staging-", dir=str(final.parent))
    ).resolve()
    try:
        build_windows_archive(version, staging, artifacts, source_root=root)
        linux: LinuxRelease = build_linux_release(root, staging, version)
        candidate = _release_from_output(version, staging)
        if linux.tarball != candidate.linux_tarball:
            raise RuntimeError("Linux packager returned an unexpected artifact path")
        verification = verify_release_pair(candidate)
        candidate.manifest.write_text(
            json.dumps(verification, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        _publish_directory(staging, final)
    except BaseException:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise
    return _release_from_output(version, final)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--windows-artifact-dir", type=Path, required=True)
    parser.add_argument("--release-version", help="Synchronize release metadata to X.Y.Z before building.")
    args = parser.parse_args(argv)
    version = prepare_release_version(args.source_root, args.release_version)
    release = build_platform_releases(
        args.source_root, args.output_dir, args.windows_artifact_dir, version
    )
    print(json.dumps(release.as_dict(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
