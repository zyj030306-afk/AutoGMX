"""Bounded disk scanner for existing GROMACS and environment managers."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

from config.version_policy import extract_gromacs_version, is_supported_gromacs_version
from .common import run_command


EXECUTABLES = {
    "gmx": "gromacs", "gmx.exe": "gromacs", "gmx_mpi": "gromacs", "gmx_mpi.exe": "gromacs",
    "gmx_d": "gromacs", "gmx_d.exe": "gromacs",
    "micromamba": "micromamba", "micromamba.exe": "micromamba",
    "mamba": "mamba", "mamba.exe": "mamba", "conda": "conda", "conda.exe": "conda",
}
EXCLUDED_DIRECTORIES = {
    "$recycle.bin", "system volume information", "windows", "winsxs", "node_modules",
    ".git", "__pycache__", ".cache", "proc", "sys", "dev", "run", "lost+found",
}


@dataclass
class InstallationCandidate:
    kind: str
    path: str
    source: str
    valid: bool
    version: str | None = None
    supported: bool = True
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class ScanReport:
    mode: str
    roots: list[str]
    candidates: list[InstallationCandidate] = field(default_factory=list)
    scanned_directories: int = 0
    permission_errors: int = 0
    elapsed_seconds: float = 0.0
    truncated: bool = False
    stop_reason: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def _path_key(path: Path) -> str:
    try:
        value = str(path.resolve(strict=False))
    except OSError:
        value = str(path.absolute())
    return os.path.normcase(value)


def _verify(path: Path, kind: str, source: str) -> InstallationCandidate:
    if kind == "gromacs":
        result = run_command([path, "--version"], timeout=20)
        text = result.stdout + "\n" + result.stderr
        version = extract_gromacs_version(text)
        supported = is_supported_gromacs_version(version)
        mdrun = run_command([path, "help", "mdrun"], timeout=20) if result.ok and version else None
        valid = bool(result.ok and version and supported and mdrun and mdrun.ok)
        detail = (
            "gmx --version and gmx help mdrun verified" if valid
            else ((mdrun.stderr or mdrun.stdout).strip()[-500:] if mdrun else text.strip()[-500:])
        )
        return InstallationCandidate(
            kind, str(path), source, valid, version, supported, detail,
        )
    result = run_command([path, "--version"], timeout=20)
    text = (result.stdout or result.stderr).strip()
    match = re.search(r"\d+(?:\.\d+)+(?:[-\w.]*)?", text)
    return InstallationCandidate(kind, str(path), source, result.ok, match.group(0) if match else None,
                                 result.ok, text[-500:])


def _fixed_drives() -> list[Path]:
    if os.name != "nt":
        return [Path("/")]
    drives: list[Path] = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for index in range(26):
            if mask & (1 << index):
                root = f"{chr(65 + index)}:\\"
                # DRIVE_FIXED=3. Skip optical, network and removable drives.
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 3:
                    drives.append(Path(root))
    except (AttributeError, OSError):
        drive = Path.cwd().anchor
        if drive:
            drives.append(Path(drive))
    return drives


def _registry_roots() -> list[Path]:
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    roots: list[Path] = []
    locations = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, key_name in locations:
        try:
            with winreg.OpenKey(hive, key_name) as key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, index)) as subkey:
                            display = str(winreg.QueryValueEx(subkey, "DisplayName")[0]).lower()
                            if not any(token in display for token in ("gromacs", "micromamba", "miniconda", "anaconda", "mambaforge", "miniforge")):
                                continue
                            location = str(winreg.QueryValueEx(subkey, "InstallLocation")[0]).strip()
                            if location:
                                roots.append(Path(location))
                    except OSError:
                        continue
        except OSError:
            continue
    return roots


def _common_roots(prefix: Path) -> list[Path]:
    home = Path.home()
    roots = [
        prefix, prefix.parent, home / ".local", home / ".conda" / "envs", home / "micromamba",
        home / "miniconda3", home / "anaconda3", home / "miniforge3", home / "mambaforge",
    ]
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        program_data = Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
        program_files = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
        roots += [
            local / "micromamba", local / "Programs" / "Python", program_data / "miniconda3",
            program_data / "anaconda3", program_files / "GROMACS", program_files / "gromacs",
        ]
        roots += _registry_roots()
    else:
        roots += [Path("/opt/gromacs"), Path("/opt/conda"), Path("/usr/local/gromacs"), Path("/usr/local/bin")]
    unique: dict[str, Path] = {}
    for root in roots:
        try:
            if root.exists():
                unique.setdefault(_path_key(root), root)
        except OSError:
            continue
    return list(unique.values())


def scan_installations(
    prefix: Path,
    *,
    full: bool = False,
    roots: Iterable[Path] | None = None,
    max_depth: int = 6,
    max_directories: int = 50_000,
    timeout_seconds: int = 120,
) -> ScanReport:
    """Scan safely without following symlinks, with hard work/time budgets."""
    started = time.monotonic()
    requested_roots = list(roots or (_fixed_drives() if full else _common_roots(prefix)))
    report = ScanReport("full" if full else "quick", [str(path) for path in requested_roots])
    candidates: dict[str, InstallationCandidate] = {}

    # PATH candidates are checked first and win preference ties.
    for name, kind in EXECUTABLES.items():
        found = shutil.which(name)
        if found:
            path = Path(found)
            candidates.setdefault(_path_key(path), _verify(path, kind, "PATH"))

    queue = deque()
    source_label = "custom" if roots else ("full-disk" if full else "common-location")
    for path in requested_roots:
        try:
            if path.exists():
                queue.append((path, 0, source_label))
        except OSError:
            report.permission_errors += 1
    visited: set[str] = set()
    while queue:
        if time.monotonic() - started >= timeout_seconds:
            report.truncated = True; report.stop_reason = f"time limit ({timeout_seconds}s)"; break
        if report.scanned_directories >= max_directories:
            report.truncated = True; report.stop_reason = f"directory limit ({max_directories})"; break
        directory, depth, source = queue.popleft()
        key = _path_key(directory)
        if key in visited:
            continue
        visited.add(key); report.scanned_directories += 1
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    name = entry.name.lower()
                    try:
                        if entry.is_file(follow_symlinks=False) and name in EXECUTABLES:
                            path = Path(entry.path)
                            candidate_key = _path_key(path)
                            if candidate_key not in candidates:
                                candidates[candidate_key] = _verify(path, EXECUTABLES[name], source)
                        elif entry.is_dir(follow_symlinks=False) and depth < max_depth and name not in EXCLUDED_DIRECTORIES:
                            queue.append((Path(entry.path), depth + 1, source))
                    except OSError:
                        report.permission_errors += 1
        except (PermissionError, OSError):
            report.permission_errors += 1

    source_rank = {"PATH": 0, "common-location": 1, "custom": 2, "full-disk": 3}
    report.candidates = sorted(candidates.values(), key=lambda item: (item.kind != "gromacs", not item.valid, source_rank.get(item.source, 9), item.path.lower()))
    report.elapsed_seconds = round(time.monotonic() - started, 3)
    return report


def best_gromacs(report: ScanReport) -> InstallationCandidate | None:
    return next((item for item in report.candidates if item.kind == "gromacs" and item.valid and item.supported), None)


def verify_gromacs(path: Path, source: str = "user-selected") -> InstallationCandidate:
    """Validate an explicitly selected executable before it can be reused."""
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        return InstallationCandidate("gromacs", str(resolved), source, False, detail="selected file does not exist")
    return _verify(resolved, "gromacs", source)


def save_scan_report(report: ScanReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
