#!/usr/bin/env python3
"""Build deterministic AutoGMX Linux server ZIP/TAR.GZ releases."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import re
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path


try:
    from .versioning import (
        VersionSyncError,
        authoritative_version,
        prepare_release_version,
    )
except ImportError:  # script/module execution from the packaging directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from versioning import (  # type: ignore[no-redef]
        VersionSyncError,
        authoritative_version,
        prepare_release_version,
    )
try:
    from .archive_payload import sanitized_archive_payload
except ImportError:  # script/module execution from the packaging directory
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from archive_payload import sanitized_archive_payload  # type: ignore[no-redef]


ROOT = Path(__file__).resolve().parents[1]


def project_version(source_root: Path) -> str:
    """Read the release version from the shared version authority."""
    return authoritative_version(Path(source_root))


VERSION = project_version(ROOT)
DIRECTORIES = (
    "analysis", "app", "compatibility", "config", "configs", "docs",
    "environment", "examples", "installer", "packaging", "server",
    "templates", "tests", "vendor", "virtualization", "workflow",
)
DESKTOP_SHELL_LAUNCHERS = ("AutoGMX.sh", "install.sh", "run-autogmx.sh")
ROOT_FILES = (
    *DESKTOP_SHELL_LAUNCHERS,
    "AGENTS.md", "autogmx_wsl.py", "Dockerfile", "docker-compose.yml", "environment-python.yml",
    "environment.yml", "install.py", "INSTALLATION.md", "launcher.py",
    "md_workflow.py", "docs/updates/MODIFICATION_NOTES.md", "docs/updates/MODIFIED_FILES_V0612.md",
    "pyproject.toml", "README.md", "requirements.txt", "uninstall.py", "USER_GUIDE.md",
    "version.py", "visual_installer.py", "WSL_COMPATIBILITY.md",
    "docs/updates/ANALYSIS_V9_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V9_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.20.md",
    "docs/updates/ANALYSIS_V10_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V10_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.21.md",
    "docs/updates/ANALYSIS_V11_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V11_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.22.md",
    "docs/updates/ANALYSIS_V12_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_SCIENTIFIC_CORRECTNESS_V12_REPORT.md",
    "REAL_GROMACS_VALIDATION_CHECKLIST.md",
    "docs/updates/RELEASE_NOTES_v0.6.23.md",
    "docs/updates/GUI_CONTRACT_V13_PRE_REPAIR_AUDIT.md",
    "docs/updates/GUI_CONTRACT_V13_REPORT.md",
    "docs/updates/GUI_RUNTIME_VALIDATION_CHECKLIST.md",
    "docs/updates/RELEASE_NOTES_v0.6.24.md",
    "docs/updates/v0.6.24.md",
    "docs/updates/ANALYSIS_REUSE_V14_PRE_REPAIR_AUDIT.md",
    "docs/updates/ANALYSIS_INTERMEDIATE_REUSE_V14_REPORT.md",
    "docs/updates/PERFORMANCE_REUSE_V14_REPORT.md",
    "docs/updates/REAL_GROMACS_PERFORMANCE_VALIDATION_CHECKLIST.md",
    "docs/updates/SASA_VALIDATION_V14_PRE_REPAIR_AUDIT.md",
    "docs/updates/SASA_VALIDATION_REUSE_V14_REPORT.md",
    "docs/updates/SASA_VALIDATION_PERFORMANCE_REPORT.md",
    "docs/updates/REAL_SASA_RUNTIME_VALIDATION_CHECKLIST.md",
    "docs/updates/2026-09-28-sasa-validation-v14-3-design.md",
    "docs/updates/2026-09-28-sasa-validation-v14-3-implementation-plan.md",
    "docs/updates/RELEASE_NOTES_v0.6.25.md",
    "docs/updates/v0.6.25.md",
    "docs/updates/2026-09-29-v0.6.26-analysis-closure-design.md",
    "docs/updates/2026-09-29-v0.6.26-analysis-closure-plan.md",
    "docs/updates/ANALYSIS_CLOSURE_V15_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.26.md",
    "docs/updates/v0.6.26.md",
    "docs/updates/GUI_WHEEL_SAFETY_V15_PRE_REPAIR_AUDIT.md",
    "docs/updates/GUI_WHEEL_SAFETY_V15_REPORT.md",
    "docs/updates/ANALYSIS_RESUME_V16_PRE_REPAIR_AUDIT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_PRE_REPAIR_AUDIT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_REPORT.md",
    "docs/updates/COMPARISON_PROVENANCE_V16_FOLLOWUP_FINDINGS.md",
    "docs/updates/TRAJECTORY_CAPABILITY_V17_PRE_REPAIR_AUDIT.md",
    "docs/updates/TRAJECTORY_CAPABILITY_V17_REPORT.md",
    "docs/updates/SINGLE_FRAME_PLOTTING_V17_REPORT.md",
    "docs/updates/RELEASE_NOTES_v0.6.27.md",
    "docs/updates/v0.6.27.md",
)
IGNORED_PARTS = {
    "runtime", "dist", "__pycache__", ".pytest_cache", ".git",
    ".autogmx_preview_sessions",
}
IGNORED_SUFFIXES = {
    ".pyc", ".pyo", ".exe", ".dll", ".xtc", ".trr", ".edr", ".tpr",
    ".cpt", ".log", ".tmp", ".bak", ".bat", ".ps1", ".iss", ".nsi",
    ".spec",
}
LOCAL_ONLY_DESIGN_DRAFTS = {
    "docs/superpowers/plans/2026-09-29-v0627-gui-wheel-safe-controls.md",
    "docs/superpowers/plans/2026-09-29-v0627-persistent-analysis-resume.md",
    "docs/superpowers/plans/2026-09-30-comparison-provenance-p0.md",
}
FIXED_ZIP_TIME = (2026, 9, 9, 0, 0, 0)


@dataclass(frozen=True)
class ServerRelease:
    zip_path: Path
    tarball: Path
    zip_checksum: Path
    tar_checksum: Path
    release_notes: Path


@dataclass(frozen=True)
class LinuxRelease:
    tarball: Path
    tar_checksum: Path
    release_notes: Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _included_files(root: Path) -> list[Path]:
    candidates = [root / name for name in ROOT_FILES]
    for name in DIRECTORIES:
        directory = root / name
        if directory.is_dir():
            candidates.extend(path for path in directory.rglob("*") if path.is_file())
    result: list[Path] = []
    for path in sorted(set(candidates), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if relative.as_posix() in LOCAL_ONLY_DESIGN_DRAFTS:
            continue
        if IGNORED_PARTS.intersection(relative.parts):
            continue
        if path.suffix.lower() in IGNORED_SUFFIXES:
            continue
        if path.name.startswith(".pytest-") or path.name.endswith("-results.xml"):
            continue
        result.append(path)
    return result


def _release_notes(root: Path, version: str) -> str:
    """Use the versioned release document as the archive-visible source."""

    path = Path(root) / "docs" / "updates" / f"v{version}.md"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Release notes are missing for v{version}: {path}") from exc


def _preflight(root: Path, requested_version: str | None = None) -> str:
    """Require synchronized metadata before touching release outputs."""
    active = prepare_release_version(root)
    if requested_version is not None and requested_version != active:
        raise VersionSyncError(
            f"Requested release version {requested_version} differs from authoritative version {active}"
        )
    return active


def _write_checksum(path: Path) -> Path:
    checksum = path.with_name(path.name + ".sha256")
    checksum.write_text(f"{sha256(path)}  {path.name}\n", encoding="ascii")
    return checksum


def _archive_entries(root: Path, prefix: str) -> list[tuple[Path, str]]:
    entries = [
        (path, f"{prefix}/{path.relative_to(root).as_posix()}")
        for path in _included_files(root)
    ]
    return entries


def _linux_archive_entries(root: Path, prefix: str) -> list[tuple[Path, str]]:
    """Exclude Windows-only implementation and test files from Linux payloads."""

    return [
        (source, target)
        for source, target in _archive_entries(root, prefix)
        if not any("windows" in part.casefold() for part in source.relative_to(root).parts)
    ]


def _archive_mode(source: Path) -> int:
    if source.name in DESKTOP_SHELL_LAUNCHERS or (
        source.parent.name in {"server", "slurm"} and source.suffix in {"", ".sh", ".slurm"}
    ):
        return 0o755
    return 0o644


def _write_zip(path: Path, entries: list[tuple[Path, str]], notes_name: str, notes: bytes) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source, target in entries:
            info = zipfile.ZipInfo(target, FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = _archive_mode(source) << 16
            archive.writestr(
                info,
                sanitized_archive_payload(source) or source.read_bytes(),
            )
        info = zipfile.ZipInfo(notes_name, FIXED_ZIP_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        archive.writestr(info, notes)


def _write_tar_gz(path: Path, entries: list[tuple[Path, str]], notes_name: str, notes: bytes) -> None:
    with path.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive:
                for source, target in entries:
                    info = archive.gettarinfo(str(source), arcname=target)
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    info.mode = _archive_mode(source)
                    payload = sanitized_archive_payload(source)
                    if payload is not None:
                        info.size = len(payload)
                        archive.addfile(info, io.BytesIO(payload))
                    else:
                        with source.open("rb") as handle:
                            archive.addfile(info, handle)
                info = tarfile.TarInfo(notes_name)
                info.size = len(notes)
                info.mode = 0o644
                info.uid = info.gid = info.mtime = 0
                archive.addfile(info, io.BytesIO(notes))


def build_server_release(
    source_root: Path,
    output_dir: Path,
    release_version: str | None = None,
) -> ServerRelease:
    root = Path(source_root).resolve()
    output = Path(output_dir).resolve()
    version = _preflight(root, release_version)
    if not (root / "server" / "install_server.sh").is_file():
        raise FileNotFoundError(f"Server release files are missing under {root}")
    output.mkdir(parents=True, exist_ok=True)
    prefix = f"AutoGMX-Server-v{version}"
    entries = _archive_entries(root, prefix)
    notes_text = _release_notes(root, version)
    notes = notes_text.encode("utf-8")
    zip_path = output / f"{prefix}.zip"
    tarball = output / f"{prefix}.tar.gz"
    for target in (zip_path, tarball):
        if target.exists():
            target.unlink()
    _write_zip(zip_path, entries, f"{prefix}/RELEASE_NOTES.md", notes)
    _write_tar_gz(tarball, entries, f"{prefix}/RELEASE_NOTES.md", notes)
    release_notes = output / "RELEASE_NOTES.md"
    release_notes.write_text(notes_text, encoding="utf-8")
    return ServerRelease(
        zip_path=zip_path,
        tarball=tarball,
        zip_checksum=_write_checksum(zip_path),
        tar_checksum=_write_checksum(tarball),
        release_notes=release_notes,
    )


def build_linux_release(
    source_root: Path,
    output_dir: Path,
    release_version: str | None = None,
) -> LinuxRelease:
    """Build the single official Linux TAR.GZ artifact."""
    root = Path(source_root).resolve()
    output = Path(output_dir).resolve()
    version = _preflight(root, release_version)
    if not (root / "server" / "install_server.sh").is_file():
        raise FileNotFoundError(f"Linux release files are missing under {root}")
    output.mkdir(parents=True, exist_ok=True)
    prefix = f"AutoGMX-Linux-v{version}"
    entries = _linux_archive_entries(root, prefix)
    notes_text = _release_notes(root, version)
    notes = notes_text.encode("utf-8")
    tarball = output / f"{prefix}.tar.gz"
    if tarball.exists():
        tarball.unlink()
    _write_tar_gz(tarball, entries, f"{prefix}/RELEASE_NOTES.md", notes)
    release_notes = output / "LINUX_RELEASE_NOTES.md"
    release_notes.write_text(notes_text, encoding="utf-8")
    return LinuxRelease(
        tarball=tarball,
        tar_checksum=_write_checksum(tarball),
        release_notes=release_notes,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--linux-only", action="store_true", help="Build only the AutoGMX-Linux TAR.GZ release.")
    parser.add_argument("--release-version", help="Synchronize release metadata to X.Y.Z before building.")
    args = parser.parse_args(argv)
    release_version = prepare_release_version(args.source_root, args.release_version)
    if args.linux_only:
        result = build_linux_release(args.source_root, args.output_dir, release_version)
        for path in (result.tarball, result.tar_checksum, result.release_notes):
            print(path)
        return 0
    result = build_server_release(args.source_root, args.output_dir, release_version)
    for path in (result.zip_path, result.zip_checksum, result.tarball, result.tar_checksum, result.release_notes):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
