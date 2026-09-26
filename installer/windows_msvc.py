"""Detect or explicitly install the Windows MSVC toolchain for native GROMACS."""

from __future__ import annotations

import os
import logging
import shutil
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .common import InstallerError, run_command


LOG = logging.getLogger("autogmx.installer")

VC_COMPONENT = "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
VC_WORKLOAD = "Microsoft.VisualStudio.Workload.VCTools"
WINGET_PACKAGE = "Microsoft.VisualStudio.2022.BuildTools"
BUILD_TOOLS_BOOTSTRAPPER_URL = "https://aka.ms/vs/17/release/vs_buildtools.exe"
_MICROSOFT_DOWNLOAD_HOSTS = {"aka.ms", "download.visualstudio.microsoft.com"}


@dataclass(frozen=True, slots=True)
class MsvcInstallation:
    root: Path
    source: str


def _valid_installation(path: Path) -> bool:
    root = path.expanduser().resolve()
    return (
        (root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat").is_file()
        and (root / "MSBuild" / "Current" / "Bin" / "MSBuild.exe").is_file()
    )


def _vswhere_candidates(environ: Mapping[str, str]) -> list[Path]:
    rows: list[Path] = []
    discovered = shutil.which("vswhere") or shutil.which("vswhere.exe")
    if discovered:
        rows.append(Path(discovered))
    program_files_x86 = environ.get("ProgramFiles(x86)") or environ.get("PROGRAMFILES(X86)")
    if program_files_x86:
        rows.append(Path(program_files_x86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe")
    return list(dict.fromkeys(path.expanduser().resolve() for path in rows))


def find_msvc_installation(
    *,
    runner: Callable[..., object] = run_command,
    environ: Mapping[str, str] | None = None,
) -> MsvcInstallation | None:
    """Find VS 2022 C++ Build Tools even when ``cl.exe`` is not on PATH."""
    values = dict(os.environ if environ is None else environ)
    for vswhere in _vswhere_candidates(values):
        if not vswhere.is_file():
            continue
        result = runner(
            [str(vswhere), "-latest", "-products", "*", "-version", "[17.0,18.0)",
             "-requires", VC_COMPONENT, "-property", "installationPath", "-utf8"],
            timeout=30, check=False,
        )
        if not getattr(result, "ok", False):
            continue
        for line in str(getattr(result, "stdout", "") or "").splitlines():
            candidate = Path(line.strip()) if line.strip() else None
            if candidate is not None and _valid_installation(candidate):
                return MsvcInstallation(candidate.resolve(), "vswhere")

    program_files = values.get("ProgramFiles") or values.get("PROGRAMFILES")
    if program_files:
        base = Path(program_files) / "Microsoft Visual Studio" / "2022"
        for edition in ("BuildTools", "Community", "Professional", "Enterprise"):
            candidate = base / edition
            if _valid_installation(candidate):
                return MsvcInstallation(candidate.resolve(), "fixed-location")
    return None


def visual_studio_generator_args() -> list[str]:
    """Use CMake's VS generator so vcvars/nmake PATH activation is unnecessary."""
    return ["-G", "Visual Studio 17 2022", "-A", "x64"]


def winget_build_tools_command(winget: str | Path) -> list[str]:
    """Return the exact, reviewable official Build Tools installation command."""
    return [
        str(winget), "install", "--id", WINGET_PACKAGE, "--exact", "--source", "winget",
        "--silent", "--accept-package-agreements", "--accept-source-agreements",
        "--disable-interactivity", "--override",
        f"--wait --passive --norestart --add {VC_WORKLOAD} --includeRecommended",
    ]


def bootstrapper_build_tools_command(bootstrapper: str | Path) -> list[str]:
    """Return Microsoft's documented passive Build Tools bootstrap command."""
    return [
        str(bootstrapper), "--wait", "--passive", "--norestart", "--nocache",
        "--add", VC_WORKLOAD, "--includeRecommended",
    ]


def verify_windows_authenticode(path: Path) -> None:
    """Require a Windows-trusted Authenticode signature using WinVerifyTrust."""
    if os.name != "nt":
        raise InstallerError("Visual Studio Build Tools 引导器只能在 Windows 上验证和执行。")
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8),
        ]

    class WINTRUST_FILE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pcwszFilePath", wintypes.LPCWSTR),
            ("hFile", wintypes.HANDLE),
            ("pgKnownSubject", ctypes.c_void_p),
        ]

    class WINTRUST_DATA(ctypes.Structure):
        _fields_ = [
            ("cbStruct", wintypes.DWORD),
            ("pPolicyCallbackData", ctypes.c_void_p),
            ("pSIPClientData", ctypes.c_void_p),
            ("dwUIChoice", wintypes.DWORD),
            ("fdwRevocationChecks", wintypes.DWORD),
            ("dwUnionChoice", wintypes.DWORD),
            ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
            ("dwStateAction", wintypes.DWORD),
            ("hWVTStateData", wintypes.HANDLE),
            ("pwszURLReference", wintypes.LPCWSTR),
            ("dwProvFlags", wintypes.DWORD),
            ("dwUIContext", wintypes.DWORD),
        ]

    action = GUID(
        0x00AAC56B, 0xCD44, 0x11D0,
        (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE),
    )
    resolved = str(path.expanduser().resolve())
    file_info = WINTRUST_FILE_INFO(
        ctypes.sizeof(WINTRUST_FILE_INFO), resolved, None, None,
    )
    trust_data = WINTRUST_DATA(
        ctypes.sizeof(WINTRUST_DATA), None, None,
        2, 1, 1, ctypes.pointer(file_info), 1, None, None, 0x40, 0,
    )
    win_verify_trust = ctypes.windll.wintrust.WinVerifyTrust
    win_verify_trust.argtypes = [wintypes.HWND, ctypes.POINTER(GUID), ctypes.c_void_p]
    win_verify_trust.restype = wintypes.LONG
    status = int(win_verify_trust(None, ctypes.byref(action), ctypes.byref(trust_data)))
    trust_data.dwStateAction = 2
    win_verify_trust(None, ctypes.byref(action), ctypes.byref(trust_data))
    if status != 0:
        unsigned = status & 0xFFFFFFFF
        raise InstallerError(
            f"Visual Studio Build Tools 引导器的 Windows Authenticode 验证失败："
            f"0x{unsigned:08X}；已拒绝执行 {resolved}。"
        )


def download_build_tools_bootstrapper(
    cache_dir: Path,
    *,
    proxy: str | None = None,
    opener=None,
    signature_verifier: Callable[[Path], None] = verify_windows_authenticode,
) -> Path:
    """Download Microsoft's evergreen bootstrapper with HTTPS and signature checks."""
    cache = Path(cache_dir).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    destination = cache / "vs_buildtools_2022.exe"
    if destination.is_file():
        try:
            signature_verifier(destination)
            return destination
        except InstallerError:
            destination.unlink(missing_ok=True)

    handlers: list[urllib.request.BaseHandler] = []
    if proxy:
        parsed_proxy = urllib.parse.urlparse(proxy)
        if parsed_proxy.scheme not in {"http", "https"} or not parsed_proxy.netloc:
            raise InstallerError("HTTPS 代理必须是完整的 http:// 或 https:// 地址")
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    active_opener = opener or urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        BUILD_TOOLS_BOOTSTRAPPER_URL,
        headers={"User-Agent": "AutoGMX-Installer/0.5"},
    )
    partial = destination.with_suffix(".exe.part")
    try:
        LOG.info("Python 下载 VS 2022 C++ Build Tools 官方引导器：%s", BUILD_TOOLS_BOOTSTRAPPER_URL)
        with active_opener.open(request, timeout=60) as response:
            final_url = str(getattr(response, "geturl", lambda: BUILD_TOOLS_BOOTSTRAPPER_URL)())
            parsed = urllib.parse.urlparse(final_url)
            if parsed.scheme != "https" or (parsed.hostname or "").lower() not in _MICROSOFT_DOWNLOAD_HOSTS:
                raise InstallerError(
                    f"Build Tools 引导器重定向到非微软 HTTPS 地址，已拒绝下载：{final_url}"
                )
            downloaded = 0
            with partial.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    downloaded += len(chunk)
                    if downloaded > 64 * 1024 * 1024:
                        raise InstallerError("Build Tools 引导器大小异常（超过 64 MiB），已拒绝。")
                output.flush()
                os.fsync(output.fileno())
        if downloaded < 100 * 1024:
            raise InstallerError("Build Tools 引导器下载内容过小，可能是不完整响应。")
        with partial.open("rb") as handle:
            signature = handle.read(2)
        if signature != b"MZ":
            raise InstallerError("Build Tools 引导器不是有效的 Windows PE 文件。")
        signature_verifier(partial)
        os.replace(partial, destination)
        LOG.info("Build Tools 引导器已通过 HTTPS 来源、PE 格式和 Authenticode 校验：%s", destination)
        return destination
    except (OSError, ssl.SSLError, urllib.error.URLError) as exc:
        raise InstallerError(f"Python 下载微软 Build Tools 引导器失败：{exc}") from exc
    finally:
        partial.unlink(missing_ok=True)


def install_msvc_build_tools(
    *, runner: Callable[..., object] = run_command,
    cache_dir: Path | None = None,
    proxy: str | None = None,
) -> MsvcInstallation:
    """Install Build Tools via winget or Python-downloaded signed bootstrapper."""
    winget = shutil.which("winget") or shutil.which("winget.exe")
    winget_error: InstallerError | None = None
    if winget:
        try:
            runner(
                winget_build_tools_command(winget), timeout=7200, check=True, interactive=True,
            )
            installation = find_msvc_installation(runner=runner)
            if installation is not None:
                return installation
        except InstallerError as exc:
            winget_error = exc

    bootstrapper = download_build_tools_bootstrapper(
        cache_dir or (Path.home() / ".cache" / "AutoGMX" / "downloads"),
        proxy=proxy,
    )
    result = runner(
        bootstrapper_build_tools_command(bootstrapper),
        timeout=7200, check=False, interactive=True,
    )
    returncode = int(getattr(result, "returncode", 1))
    if returncode not in {0, 3010}:
        detail = str(getattr(result, "stderr", "") or getattr(result, "stdout", ""))[-2000:]
        prefix = f"winget 失败后回退 Python 下载。winget：{winget_error}\n" if winget_error else ""
        raise InstallerError(
            f"{prefix}Visual Studio Build Tools 引导器失败（退出码 {returncode}）：{detail}"
        )
    installation = find_msvc_installation(runner=runner)
    if installation is None:
        raise InstallerError(
            "Build Tools 安装命令已结束，但仍未检测到 VS 2022 C++ 工具链。"
            "请检查 Visual Studio Installer 是否包含 Desktop development with C++，必要时重启后续装。"
        )
    return installation


__all__ = [
    "BUILD_TOOLS_BOOTSTRAPPER_URL", "MsvcInstallation", "VC_COMPONENT",
    "VC_WORKLOAD", "WINGET_PACKAGE", "bootstrapper_build_tools_command",
    "download_build_tools_bootstrapper", "find_msvc_installation",
    "install_msvc_build_tools", "verify_windows_authenticode",
    "visual_studio_generator_args", "winget_build_tools_command",
]
