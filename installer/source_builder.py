"""Verified, user-prefix GROMACS source build."""

from __future__ import annotations

import logging
import os
import posixpath
import re
import shutil
import tarfile
from pathlib import Path
from typing import Mapping

from .common import InstallerError, run_command
from .downloader import Downloader, verify_sha256
from .gromacs_acceleration import gromacs_version_matches, normalize_gromacs_version_request
from .manifest import load_manifest
from .models import CommandResult, SystemProfile
from .windows_msvc import find_msvc_installation, visual_studio_generator_args


LOG = logging.getLogger("autogmx.installer")


def source_build_parallel_jobs(profile: SystemProfile, *, native_windows: bool) -> int:
    """Choose a compiler-safe job count without discarding available CPU."""
    cores = max(1, int(profile.cpu_cores or 1))
    if not native_windows:
        return cores
    # Several concurrent MSVC C++ frontends can each consume well over 1 GiB
    # while compiling GROMACS.  Keep headroom for Windows, CMake and the GUI.
    if profile.memory_gib is None:
        memory_jobs = 4
    else:
        memory_jobs = max(1, int((float(profile.memory_gib) - 2.0) / 1.5))
    return max(1, min(cores, memory_jobs, 8))


_BUILD_ERROR_RE = re.compile(
    r"(?:fatal error\s+C\d+|error\s+C\d+|error\s+LNK\d+|error\s+MSB\d+|"
    r"CMake Error|internal compiler error|out of (?:heap|memory)|"
    r"insufficient system resources|系统资源不足|虚拟内存)",
    re.IGNORECASE,
)


def build_failure_excerpt(result: CommandResult, *, limit: int = 6000) -> str:
    """Keep compiler diagnostics even when parallel output continues afterward."""
    text = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if not text:
        return "编译器未返回文本输出。"
    lines = text.splitlines()
    selected: list[str] = []
    for index, line in enumerate(lines):
        if not _BUILD_ERROR_RE.search(line):
            continue
        start = max(0, index - 2)
        end = min(len(lines), index + 4)
        block = "\n".join(lines[start:end]).strip()
        if block and block not in selected:
            selected.append(block)
        if len("\n\n".join(selected)) >= limit // 2:
            break
    tail = "\n".join(lines[-40:]).strip()
    sections = selected + (["输出末尾：\n" + tail] if tail else [])
    return "\n\n".join(sections)[-limit:]


def _write_build_attempt_log(path: Path, attempts: list[tuple[int, CommandResult]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sections: list[str] = []
    for number, (jobs, result) in enumerate(attempts, start=1):
        command = " ".join(result.command)
        sections.append(
            f"===== attempt {number}; parallel={jobs}; exit={result.returncode} =====\n"
            f"COMMAND: {command}\n\nSTDOUT:\n{result.stdout}\n\nSTDERR:\n{result.stderr}\n"
        )
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text("\n".join(sections), encoding="utf-8", errors="replace")
    os.replace(temporary, path)


def safe_extract_tar(archive: Path, destination: Path) -> Path:
    """Extract a tar safely, materializing verified internal links as copies.

    Official GROMACS release tarballs contain relative symlinks.  Native
    Windows extraction cannot create them without extra privileges, so a
    verified link to another regular archive member is copied after all
    ordinary members are extracted.  Absolute, escaping, chained, special,
    ambiguous, or missing link targets remain forbidden.
    """
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with tarfile.open(archive, "r:*") as bundle:
        members = bundle.getmembers()
        by_name: dict[str, tarfile.TarInfo] = {}
        links: list[tuple[tarfile.TarInfo, str, str]] = []
        for member in members:
            if "\\" in member.name:
                raise InstallerError(f"压缩包成员使用了不安全的反斜杠路径：{member.name}")
            normalized_name = posixpath.normpath(member.name)
            if normalized_name in {"", ".", ".."} or normalized_name.startswith("../"):
                raise InstallerError(f"压缩包包含越界路径：{member.name}")
            if normalized_name in by_name:
                raise InstallerError(f"压缩包包含重复路径：{member.name}")
            by_name[normalized_name] = member
            target = (root / member.name).resolve()
            if root != target and root not in target.parents:
                raise InstallerError(f"压缩包包含越界路径：{member.name}")
            if member.issym() or member.islnk():
                if not member.linkname or "\\" in member.linkname:
                    raise InstallerError(f"压缩包链接目标无效：{member.name}")
                if member.issym():
                    link_target = posixpath.normpath(posixpath.join(
                        posixpath.dirname(normalized_name), member.linkname,
                    ))
                else:
                    link_target = posixpath.normpath(member.linkname)
                if (
                    member.linkname.startswith("/")
                    or link_target in {"", ".", ".."}
                    or link_target.startswith("../")
                ):
                    raise InstallerError(
                        f"压缩包链接越过解压目录：{member.name} -> {member.linkname}"
                    )
                resolved_link_target = (root / link_target).resolve()
                if root != resolved_link_target and root not in resolved_link_target.parents:
                    raise InstallerError(
                        f"压缩包链接越过解压目录：{member.name} -> {member.linkname}"
                    )
                links.append((member, normalized_name, link_target))
            elif not (member.isfile() or member.isdir()):
                raise InstallerError(f"压缩包包含不支持的特殊成员：{member.name}")

        for member, normalized_name, link_target in links:
            target_member = by_name.get(link_target)
            target_prefix = link_target.rstrip("/") + "/"
            target_is_directory = bool(
                (target_member is not None and target_member.isdir())
                or any(name.startswith(target_prefix) for name in by_name)
            )
            if target_member is not None and (target_member.issym() or target_member.islnk()):
                raise InstallerError(
                    f"压缩包包含链接链，安全策略拒绝解压：{member.name} -> {member.linkname}"
                )
            if target_is_directory and any(
                (candidate.issym() or candidate.islnk()) and name.startswith(target_prefix)
                for name, candidate in by_name.items()
            ):
                raise InstallerError(
                    f"压缩包目录链接目标仍包含链接，安全策略拒绝解压：{member.name}"
                )
            normalized_prefix = normalized_name.rstrip("/") + "/"
            if target_is_directory and link_target.startswith(normalized_prefix):
                raise InstallerError(
                    f"压缩包目录链接目标与输出目录重叠：{member.name} -> {member.linkname}"
                )
            if target_member is None and not target_is_directory:
                raise InstallerError(
                    f"压缩包链接目标不在同一压缩包内：{member.name} -> {member.linkname}"
                )
            if member.islnk() and (
                target_member is None or not target_member.isfile()
            ):
                raise InstallerError(
                    f"压缩包硬链接目标不是普通文件：{member.name} -> {member.linkname}"
                )

        ordinary_members = [
            member for member in members if not (member.issym() or member.islnk())
        ]
        if hasattr(tarfile, "data_filter"):
            bundle.extractall(root, members=ordinary_members, filter="data")
        else:  # Python 3.10/3.11 compatibility; paths and links were checked above.
            bundle.extractall(root, members=ordinary_members)

        for member, normalized_name, link_target in links:
            source = (root / link_target).resolve()
            target = (root / normalized_name).resolve()
            if not source.exists():
                raise InstallerError(
                    f"压缩包安全链接的目标解压后不存在：{member.name} -> {member.linkname}"
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                if target.exists() and not target.is_dir():
                    target.unlink()
                shutil.copytree(source, target, dirs_exist_ok=True, copy_function=shutil.copy2)
            else:
                if target.exists() and target.is_dir():
                    shutil.rmtree(target)
                shutil.copy2(source, target)
    top = {member.name.split("/", 1)[0] for member in members if member.name and not member.name.startswith(".")}
    if len(top) != 1:
        raise InstallerError("GROMACS 源码包没有唯一顶层目录")
    return root / next(iter(top))


def _cmake_version(executable: str | Path = "cmake", *, env: Mapping[str, str] | None = None) -> tuple[int, ...]:
    result = run_command([executable, "--version"], timeout=20, env=env)
    match = re.search(r"cmake version\s+([\d.]+)", result.stdout)
    return tuple(int(value) for value in match.group(1).split(".")) if result.ok and match else ()


def _nvcc_version(executable: str | Path, *, env: Mapping[str, str] | None = None) -> tuple[int, ...]:
    """Return the CUDA Toolkit release reported by nvcc."""
    result = run_command([executable, "--version"], timeout=20, env=env)
    text = result.stdout + "\n" + result.stderr
    match = re.search(r"\brelease\s+(\d+)\.(\d+)", text, re.IGNORECASE)
    return (int(match.group(1)), int(match.group(2))) if result.ok and match else ()


def _compiler_version(
    executable: str | Path, *, env: Mapping[str, str] | None = None,
) -> tuple[int, ...]:
    """Return the first conventional compiler major/minor version."""
    result = run_command([executable, "--version"], timeout=20, env=env)
    text = result.stdout + "\n" + result.stderr
    match = re.search(r"(?<!\d)(\d{1,3})\.(\d+)(?:\.\d+)?", text)
    return (int(match.group(1)), int(match.group(2))) if result.ok and match else ()


class SourceBuilder:
    def __init__(
        self, prefix: Path, profile: SystemProfile, *, proxy: str | None = None,
        offline: Path | None = None, install_prefix: Path | None = None,
        acceleration: str = "cpu",
        gromacs_version: str = "auto",
        cmake_executable: str | Path | None = None,
        build_env: Mapping[str, str] | None = None,
    ) -> None:
        self.prefix = prefix.resolve()
        self.profile = profile
        self.offline = offline.resolve() if offline else None
        self.install_prefix = install_prefix.expanduser().resolve() if install_prefix else self.prefix / "gromacs"
        self.acceleration = str(acceleration or "cpu").lower()
        self.gromacs_version = normalize_gromacs_version_request(gromacs_version)
        self.cmake = str(cmake_executable or shutil.which("cmake") or "cmake")
        self.build_env = dict(build_env or {})
        self.cache = self.prefix / "cache"
        self.downloader = Downloader(self.cache, proxy=proxy)

    def _source_archive(self) -> Path:
        spec = load_manifest()["artifacts"]["gromacs_source"]
        if not gromacs_version_matches(str(spec.get("version") or ""), self.gromacs_version):
            raise InstallerError(
                f"当前离线校验源码清单只包含 GROMACS {spec.get('version')}，"
                f"不符合请求版本 {self.gromacs_version}。请选择 auto 使用清单版本，"
                "或选择电脑中已安装且版本匹配的本地 gmx。"
            )
        if self.offline:
            candidates = [self.offline / "cache" / spec["filename"], self.offline / spec["filename"]]
            archive = next((path for path in candidates if path.is_file()), None)
            if not archive:
                raise InstallerError(f"离线包缺少 {spec['filename']}")
            verify_sha256(archive, spec["sha256"])
            return archive
        return self.downloader.download(spec["url"], spec["filename"], spec["sha256"])

    def build(self) -> Path:
        native_windows = self.profile.os_name.lower() == "windows" and not self.profile.is_wsl
        if _cmake_version(self.cmake, env=self.build_env) < (3, 28):
            raise InstallerError("宿主机源码构建需要 CMake 3.28+；请修复 AutoGMX 私有构建环境后重试。")
        msvc = None
        if native_windows:
            discovered_msvc = find_msvc_installation()
            msvc = discovered_msvc.root if discovered_msvc is not None else None
            if msvc is None:
                raise InstallerError(
                    "Windows 本机 GROMACS 源码构建缺少 Microsoft Visual Studio 2022 C++ Build Tools。"
                    "请在安装界面勾选“缺少时自动安装 VS 2022 C++ Build Tools”，"
                    "或手动安装 Desktop development with C++ 后重试。"
                )
        has_gnu = bool(self.profile.tools.get("gcc") and self.profile.tools.get("g++"))
        has_clang = bool(self.profile.tools.get("clang") and self.profile.tools.get("clang++"))
        if not native_windows and not (has_gnu or has_clang):
            raise InstallerError("源码构建需要完整的 C/C++ 编译器对（GCC/G++ 或 Clang/Clang++）。")
        if not native_windows and has_gnu:
            compiler = str(self.profile.tools["gcc"])
            compiler_version = _compiler_version(compiler, env=self.build_env)
            if compiler_version and compiler_version < (11, 0):
                raise InstallerError(
                    "GROMACS 2026 源码构建要求 GCC 11+；"
                    f"当前 {compiler} 报告 {'.'.join(map(str, compiler_version))}。"
                )
        elif not native_windows and has_clang:
            compiler = str(self.profile.tools["clang"])
            compiler_version = _compiler_version(compiler, env=self.build_env)
            if compiler_version and compiler_version < (14, 0):
                raise InstallerError(
                    "GROMACS 2026 源码构建要求 Clang 14+；"
                    f"当前 {compiler} 报告 {'.'.join(map(str, compiler_version))}。"
                )
        archive = self._source_archive()
        source = safe_extract_tar(archive, self.prefix / "src")
        # Keep the VS generator cache separate from old failed NMake builds.
        platform_dir = "windows-vs2022" if native_windows else self.profile.os_name.lower()
        build = self.prefix / "build" / platform_dir / source.name
        install = self.install_prefix
        options = [
            self.cmake, "-S", str(source), "-B", str(build),
            # BUILD_TESTING is the top-level CTest switch.  Disabling only
            # GMX_BUILD_UNITTESTS leaves some GROMACS releases traversing
            # test directories that reference targets which were not built
            # (for example utility-test in 2026.3).
            "-DBUILD_TESTING=OFF",
            "-DGMX_BUILD_UNITTESTS=OFF",
            f"-DCMAKE_INSTALL_PREFIX={install}", "-DCMAKE_BUILD_TYPE=Release",
        ]
        if native_windows:
            options += visual_studio_generator_args()
            # GROMACS documents that GMX_BUILD_OWN_FFTW does not work on
            # Windows.  FFTPACK and static libraries keep the local build
            # self-contained and avoid unsupported DLL layouts.
            options += [
                "-DGMX_FFT_LIBRARY=fftpack", "-DBUILD_SHARED_LIBS=OFF",
                "-DGMXAPI=OFF",
                # H5MD is an experimental GROMACS 2026 feature and is not
                # used by AutoGMX (which writes XTC/TRR).  Explicitly keep it
                # off on MSVC so transitive HDF5 packages cannot enable the
                # 2026.3 headers that omit their direct <string> dependency.
                "-DGMX_USE_HDF5=OFF",
            ]
        else:
            options.append("-DGMX_BUILD_OWN_FFTW=ON")
        if self.acceleration == "cuda":
            nvcc = self.profile.tools.get("nvcc")
            if not nvcc:
                raise InstallerError(
                    "本机 CUDA 构建需要宿主机可用的 nvcc；当前只检测到驱动接口。"
                    "请安装 CUDA Toolkit，或选择 CPU 构建。"
                )
            source_version = str(load_manifest()["artifacts"]["gromacs_source"].get("version") or "")
            cuda_toolkit_version = _nvcc_version(nvcc, env=self.build_env)
            if source_version.startswith("2026") and cuda_toolkit_version < (12, 1):
                raise InstallerError(
                    f"GROMACS {source_version} 的 NVIDIA CUDA 构建要求 CUDA Toolkit 12.1+；"
                    f"当前 nvcc 报告 {'.'.join(map(str, cuda_toolkit_version)) or '未知版本'}。"
                    "请升级宿主机 CUDA Toolkit，或选择 CPU 构建。"
                )
            options.append("-DGMX_GPU=CUDA")
        else:
            options.append("-DGMX_GPU=OFF")
        try:
            run_command(options, timeout=1200, check=True, env=self.build_env)
        except InstallerError as exc:
            if not native_windows:
                raise
            raise InstallerError(
                "Windows 本机 GROMACS 配置失败。VS 2022 C++ Build Tools 已在下载源码前通过检测，"
                "CMake 也已显式使用 Visual Studio 17 2022 x64 生成器；"
                "请根据下方 CMake 原始错误修复工具链组件、CUDA 或源码配置。"
                "程序不会回退到 WSL/虚拟机。\n"
                f"CMake：{str(exc)[-1800:]}"
            ) from exc
        jobs = source_build_parallel_jobs(self.profile, native_windows=native_windows)
        build_log = self.prefix / "logs" / "gromacs-source-build.log"
        attempts: list[tuple[int, CommandResult]] = []
        job_attempts = list(dict.fromkeys((jobs, max(1, jobs // 2))))
        for attempt_index, attempt_jobs in enumerate(job_attempts):
            build_command = [
                self.cmake, "--build", str(build), "--config", "Release",
                "--parallel", str(attempt_jobs),
            ]
            result = run_command(
                build_command, timeout=7200, check=False, env=self.build_env,
            )
            attempts.append((attempt_jobs, result))
            _write_build_attempt_log(build_log, attempts)
            if result.ok:
                break
            if attempt_index + 1 < len(job_attempts):
                next_jobs = job_attempts[attempt_index + 1]
                LOG.warning(
                    "GROMACS 并行编译失败；将保留已完成目标并以 %s 个任务增量重试。完整日志：%s",
                    next_jobs, build_log,
                )
        if not attempts[-1][1].ok:
            result = attempts[-1][1]
            raise InstallerError(
                f"GROMACS 源码编译失败（退出码 {result.returncode}）。完整 MSVC 输出：{build_log}\n"
                f"关键诊断：\n{build_failure_excerpt(result)}"
            )
        run_command([self.cmake, "--install", str(build), "--config", "Release"], timeout=1200, check=True, env=self.build_env)
        gmx = install / "bin" / ("gmx.exe" if native_windows else "gmx")
        if not gmx.is_file():
            raise InstallerError(f"源码安装完成但未找到 {gmx}")
        return gmx
