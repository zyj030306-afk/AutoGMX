"""Operating-system, hardware, toolchain and network detection."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterable

from .common import run_command
from .installation_scanner import best_gromacs, scan_installations, verify_gromacs
from .wsl_support import discover_wsl_distributions, ordered_wsl_candidates
from .models import NetworkCheck, SystemProfile

DEFAULT_ENDPOINTS = (
    "https://github.com/",
    "https://conda.anaconda.org/conda-forge/",
    "https://ftp.gromacs.org/",
)


def _linux_distribution() -> str | None:
    path = Path("/etc/os-release")
    if not path.is_file():
        return None
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value.strip().strip('"')
    return values.get("PRETTY_NAME") or values.get("NAME")


def _is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def _is_admin() -> bool:
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _memory_gib() -> float | None:
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
                ("total_phys", ctypes.c_ulonglong), ("avail_phys", ctypes.c_ulonglong),
                ("total_page", ctypes.c_ulonglong), ("avail_page", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong), ("avail_virtual", ctypes.c_ulonglong),
                ("avail_extended_virtual", ctypes.c_ulonglong),
            ]
        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        try:
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.total_phys / 1024**3, 2)
        except (AttributeError, OSError):
            return None
    try:
        memory = Path("/proc/meminfo").read_text(encoding="ascii", errors="replace")
        match = re.search(r"MemTotal:\s+(\d+)", memory)
        return round(int(match.group(1)) / 1024**2, 2) if match else None
    except OSError:
        return None


def _cpu_model() -> str:
    value = platform.processor().strip()
    if value:
        return value
    if Path("/proc/cpuinfo").is_file():
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        match = re.search(r"(?:model name|Hardware)\s*:\s*(.+)", text)
        if match:
            return match.group(1).strip()
    return platform.machine()


def _gpu() -> tuple[str | None, str | None, int | None, str | None, str | None]:
    nvidia = run_command(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"], timeout=10)
    if nvidia.ok and nvidia.stdout.strip():
        fields = [item.strip() for item in nvidia.stdout.splitlines()[0].split(",")]
        memory = int(float(fields[1])) if len(fields) > 1 else None
        cuda = run_command(["nvidia-smi"], timeout=10)
        cuda_match = re.search(r"CUDA Version:\s*([\d.]+)", cuda.stdout + cuda.stderr)
        cuda_version = cuda_match.group(1) if cuda_match else None
        return "NVIDIA", fields[0], memory, cuda_version, None
    rocm = run_command(["rocminfo"], timeout=10)
    if rocm.ok:
        name = re.search(r"Name:\s+(gfx\S+)", rocm.stdout)
        version = run_command(["rocminfo", "--version"], timeout=10)
        return "AMD", name.group(1) if name else "AMD GPU", None, None, version.stdout.strip() or None
    return None, None, None, None, None


def _gromacs(tools: dict[str, str | None]) -> tuple[str | None, str | None]:
    for name in ("gmx", "gmx_mpi", "gmx_d"):
        path = tools.get(name)
        if not path:
            continue
        candidate = verify_gromacs(Path(path), source="PATH")
        if candidate.valid:
            return candidate.version, candidate.path
    return None, None


def check_network(url: str, proxy: str | None = None, timeout: int = 8) -> NetworkCheck:
    handlers: list[urllib.request.BaseHandler] = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "AutoGMX-Installer/0.3"})
    started = time.monotonic()
    try:
        with opener.open(request, timeout=timeout) as response:
            return NetworkCheck(url, True, response.status, int((time.monotonic() - started) * 1000))
    except urllib.error.HTTPError as exc:
        # A reachable server may reject HEAD; 4xx still proves DNS/TLS/connectivity.
        return NetworkCheck(url, exc.code < 500, exc.code, int((time.monotonic() - started) * 1000), str(exc))
    except (urllib.error.URLError, ssl.SSLError, socket.timeout, OSError) as exc:
        return NetworkCheck(url, False, error=str(exc))


def detect_system(
    prefix: Path,
    *,
    network: bool = True,
    proxy: str | None = None,
    scan_installed: bool = True,
    full_scan: bool = False,
    scan_roots: Iterable[Path] | None = None,
) -> SystemProfile:
    tools = {name: shutil.which(name) for name in (
        "gmx", "gmx_mpi", "gmx_d", "micromamba", "mamba", "conda", "docker", "wsl",
        "cmake", "gcc", "g++", "clang", "clang++", "nvcc", "rocminfo", "nvidia-smi", "winget",
        "apt-get", "dnf", "yum", "zypper", "pacman", "brew",
    )}
    if os.name == "nt":
        from .windows_msvc import find_msvc_installation
        msvc = find_msvc_installation()
        tools["msvc"] = str(msvc.root) if msvc is not None else None
    # CUDA's Windows installer records its host location even when nvcc.exe is
    # not on PATH.  Honor that native installation before deciding that the
    # machine can only build the CPU variant.
    if os.name == "nt" and not tools.get("nvcc"):
        cuda_root = os.environ.get("CUDA_PATH")
        cuda_nvcc = Path(cuda_root) / "bin" / "nvcc.exe" if cuda_root else None
        if cuda_nvcc and cuda_nvcc.is_file():
            tools["nvcc"] = str(cuda_nvcc.resolve())
    if tools.get("wsl"):
        preferred = os.environ.get("AUTOGMX_WSL_DISTRIBUTION")
        discovered = discover_wsl_distributions(str(tools["wsl"]))
        ordered = ordered_wsl_candidates(discovered, preferred)
        selected = next((item for item in ordered if item.version != 1), None)
        tools["wsl_distribution"] = selected.name if selected else None
        tools["wsl_version"] = str(selected.version) if selected and selected.version else None
    else:
        tools["wsl_distribution"] = None
        tools["wsl_version"] = None
    gromacs_version, gromacs_command = _gromacs(tools)
    installed_candidates: list[dict[str, object]] = []
    if scan_installed:
        scan_report = scan_installations(
            prefix, full=full_scan, roots=scan_roots,
            max_depth=8 if full_scan else 5,
            max_directories=50_000 if full_scan else 6_000,
            timeout_seconds=120 if full_scan else 15,
        )
        installed_candidates = [item.to_dict() for item in scan_report.candidates]
        found = best_gromacs(scan_report)
        if found:
            gromacs_version, gromacs_command = found.version, found.path
            tools["gmx_scan"] = found.path
    vendor, gpu_model, gpu_memory, cuda, rocm = _gpu()
    checks = [check_network(url, proxy) for url in DEFAULT_ENDPOINTS] if network else []
    return SystemProfile(
        os_name=platform.system(), os_version=platform.version(), architecture=platform.machine().lower(),
        distribution=_linux_distribution(), is_wsl=_is_wsl(), cpu_model=_cpu_model(),
        cpu_cores=os.cpu_count() or 1, memory_gib=_memory_gib(),
        disk_free_gib=round(shutil.disk_usage(prefix.parent if prefix.parent.exists() else Path.cwd()).free / 1024**3, 2),
        is_admin=_is_admin(), gpu_vendor=vendor, gpu_model=gpu_model, gpu_memory_mib=gpu_memory,
        cuda_version=cuda, rocm_version=rocm, tools=tools,
        gromacs_version=gromacs_version, gromacs_command=gromacs_command,
        installed_candidates=installed_candidates, network=checks,
    )


def save_profile(profile: SystemProfile, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
