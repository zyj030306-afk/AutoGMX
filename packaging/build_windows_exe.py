#!/usr/bin/env python3
"""Build a verified single-file Windows AutoGMX setup executable."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone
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


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "windows-exe"
PAYLOAD = BUILD / "payload"
DIST = ROOT / "dist"
PACKAGE_DIRS = ("analysis", "app", "compatibility", "config", "configs", "docs/updates", "environment", "examples", "installer", "templates", "vendor", "virtualization", "workflow")
# These directories are also read relative to the frozen PyInstaller bundle
# (rather than only from the staged application payload).  Keep them as
# explicit PyInstaller data so compatibility reports work before installation.
PYINSTALLER_DATA_DIRS = ("compatibility",)
PACKAGE_FILES = (
    "docker-compose.yml", "Dockerfile", "autogmx_wsl.py", "environment-python.yml", "environment-python-win.yml",
    "environment.yml",
    "install.py", "install.ps1", "install.sh", "INSTALLATION.md", "launcher.py", "uninstall.py",
    "md_workflow.py", "docs/updates/MODIFICATION_NOTES.md", "pyproject.toml", "README.md", "USER_GUIDE.md",
    "MD_WORKFLOW_GUIDE.md", "docs/updates/GROMACS_OFFICIAL_AUDIT.md",
    "requirements.txt", "requirements-build.txt", "version.py",
    "run-autogmx.ps1", "run-autogmx.sh", "visual_installer.py", "visual-install.ps1",
    "visual-install.sh", "Start-AutoGMX-Installer.bat",
    # 让释放出来的程序目录也能一键重建单文件 EXE（源码更新后自给自足）。
    "build-windows-exe.ps1", "Build-AutoGMX-Windows.bat", "Build-AutoGMX-Releases.bat",
    # 无 EXE 的一步式安装并启动入口。
    "AutoGMX.bat", "Start-AutoGMX.ps1", "Install-AutoGMX-All.bat", "AutoGMX.sh",
    "Setup-Ligand-Env.bat",
)
CONDA_RUNTIME_DLLS = (
    "liblzma.dll", "libbz2.dll", "tcl86t.dll", "tk86t.dll",
    "libssl-3-x64.dll", "libcrypto-3-x64.dll", "ffi-8.dll",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def project_version() -> str:
    """Read the active release version from the shared authority."""
    return authoritative_version(ROOT)


def _preflight(requested_version: str | None = None) -> str:
    """Validate synchronized metadata before changing build or dist paths."""
    active = prepare_release_version(ROOT)
    if requested_version is not None and requested_version != active:
        raise VersionSyncError(
            f"Requested release version {requested_version} differs from authoritative version {active}"
        )
    return active


def conda_runtime_binaries() -> list[Path]:
    """Return DLLs hidden behind a venv layered on a Conda base Python."""
    directory = Path(sys.base_prefix) / "Library" / "bin"
    if not directory.is_dir():
        return []
    return [directory / name for name in CONDA_RUNTIME_DLLS if (directory / name).is_file()]


def validate_build_runtime() -> str:
    """Refuse EXEs that cannot run the payload or the Tk setup window."""
    if sys.version_info < (3, 10):
        raise SystemExit("AutoGMX EXE builds require Python 3.10+ because the bundled payload uses modern type syntax.")
    try:
        import tkinter
        return str(tkinter.Tcl().eval("info patchlevel"))
    except Exception as exc:
        raise SystemExit(f"AutoGMX EXE builds require a working Tcl/Tk installation: {exc}") from exc


def safe_remove(path: Path) -> None:
    resolved = path.resolve()
    root = ROOT.resolve()
    if resolved == root or root not in resolved.parents:
        raise RuntimeError(f"Refusing to remove outside project: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def prepare_payload(version: str) -> Path:
    _preflight(version)
    safe_remove(BUILD)
    PAYLOAD.mkdir(parents=True)
    for name in PACKAGE_DIRS:
        shutil.copytree(
            ROOT / name, PAYLOAD / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
        )
    for name in PACKAGE_FILES:
        shutil.copy2(ROOT / name, PAYLOAD / name)
    files = [
        {"path": path.relative_to(PAYLOAD).as_posix(), "size": path.stat().st_size, "sha256": sha256(path)}
        for path in sorted(PAYLOAD.rglob("*")) if path.is_file()
    ]
    manifest = {
        "schema_version": 1, "product": "AutoGMX", "version": version,
        "created_utc": datetime.now(timezone.utc).isoformat(), "files": files,
    }
    (PAYLOAD / "payload-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return PAYLOAD


def write_version_file(version: str, original_filename: str = "AutoGMX-Setup.exe") -> Path:
    _preflight(version)
    parts = [int(item) for item in version.split(".")]
    while len(parts) < 4: parts.append(0)
    numeric = ", ".join(str(item) for item in parts[:4])
    path = BUILD / "windows-version.txt"
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({numeric}), prodvers=({numeric}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('CompanyName', 'AutoGMX Project'),
    StringStruct('FileDescription', 'AutoGMX GROMACS Visual Setup'),
    StringStruct('FileVersion', '{version}'),
    StringStruct('InternalName', 'AutoGMX-Setup'),
    StringStruct('OriginalFilename', '{original_filename}'),
    StringStruct('ProductName', 'AutoGMX Molecular Dynamics Studio'),
    StringStruct('ProductVersion', '{version}')
  ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])]
)\n""", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-version", help="Synchronize release metadata to X.Y.Z before building.")
    args = parser.parse_args(argv)
    # This is the only path that may synchronize metadata.  The no-argument
    # build performs a read-only release-note-aware preflight.
    release_version = prepare_release_version(ROOT, args.release_version)
    if os.name != "nt":
        raise SystemExit("Windows EXE must be built on Windows; PyInstaller is not a cross-compiler.")
    tcl_version = validate_build_runtime()
    try:
        import PyInstaller.__main__
    except ImportError as exc:
        raise SystemExit("PyInstaller is missing. Run build-windows-exe.ps1 first.") from exc
    version = release_version
    artifact_stem = f"AutoGMX-Setup-v{version}"
    payload = prepare_payload(version)
    DIST.mkdir(parents=True, exist_ok=True)
    version_file = write_version_file(version, f"{artifact_stem}.exe")
    separator = os.pathsep
    runtime_binaries = conda_runtime_binaries()
    pyinstaller_args = [
        str(ROOT / "exe_bootstrap.py"),
        "--name", artifact_stem, "--onefile", "--console", "--noconfirm", "--clean", "--noupx",
        "--additional-hooks-dir", str(ROOT / "packaging" / "hooks"),
        "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), "--specpath", str(ROOT / "packaging"),
        "--version-file", str(version_file), "--add-data", f"{payload}{separator}payload",
    ]
    for directory_name in PYINSTALLER_DATA_DIRS:
        directory = ROOT / directory_name
        if directory.is_dir():
            pyinstaller_args.extend(["--add-data", f"{directory}{separator}{directory_name}"])
    for binary in runtime_binaries:
        pyinstaller_args.extend(["--add-binary", f"{binary}{separator}."])
    PyInstaller.__main__.run(pyinstaller_args)
    executable = DIST / f"{artifact_stem}.exe"
    if not executable.is_file():
        raise SystemExit(f"Build finished without expected output: {executable}")
    digest = sha256(executable)
    checksum = executable.with_suffix(executable.suffix + ".sha256")
    checksum.write_text(f"{digest}  {executable.name}\n", encoding="ascii")
    report = {
        "product": "AutoGMX", "version": version, "executable": str(executable),
        "size_bytes": executable.stat().st_size, "sha256": digest,
        "built_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version,
        "tcl_tk": tcl_version,
        "bundled_conda_runtime_dlls": [path.name for path in runtime_binaries],
    }
    (DIST / "windows-build-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
