"""Windows MSVC preflight, explicit installation and CMake generator regression."""

from __future__ import annotations

from pathlib import Path

import pytest

import install
from installer.common import InstallerError
from installer.models import CommandResult, InstallPlan, SystemProfile
from installer.source_builder import (
    SourceBuilder, build_failure_excerpt, source_build_parallel_jobs,
)
from installer.windows_msvc import (
    BUILD_TOOLS_BOOTSTRAPPER_URL, MsvcInstallation, VC_WORKLOAD, WINGET_PACKAGE,
    bootstrapper_build_tools_command, download_build_tools_bootstrapper,
    find_msvc_installation, install_msvc_build_tools,
    visual_studio_generator_args, winget_build_tools_command,
)


def _profile(*, msvc: str | None = None) -> SystemProfile:
    return SystemProfile(
        os_name="Windows", os_version="test", architecture="amd64",
        distribution=None, is_wsl=False, cpu_model="test", cpu_cores=8,
        memory_gib=16, disk_free_gib=100, is_admin=False,
        tools={"msvc": msvc, "winget": "winget.exe"},
    )


def test_fixed_visual_studio_location_is_detected_without_cl_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "Microsoft Visual Studio" / "2022" / "BuildTools"
    vcvars = root / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    msbuild = root / "MSBuild" / "Current" / "Bin" / "MSBuild.exe"
    vcvars.parent.mkdir(parents=True)
    msbuild.parent.mkdir(parents=True)
    vcvars.write_text("@echo off\n", encoding="utf-8")
    msbuild.write_bytes(b"test")

    monkeypatch.setattr("installer.windows_msvc.shutil.which", lambda _name: None)
    found = find_msvc_installation(environ={"ProgramFiles": str(tmp_path)})

    assert found is not None
    assert found.root == root.resolve()
    assert found.source == "fixed-location"


def test_winget_command_is_exact_and_includes_cpp_workload() -> None:
    command = winget_build_tools_command("winget.exe")
    assert command[:6] == [
        "winget.exe", "install", "--id", WINGET_PACKAGE, "--exact", "--source",
    ]
    assert command[6] == "winget"
    assert VC_WORKLOAD in command[-1]
    assert "--includeRecommended" in command[-1]
    assert visual_studio_generator_args() == [
        "-G", "Visual Studio 17 2022", "-A", "x64",
    ]


class _Response:
    def __init__(self, payload: bytes, final_url: str) -> None:
        self.payload = payload
        self.final_url = final_url
        self.offset = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args) -> None:
        return None

    def geturl(self) -> str:
        return self.final_url

    def read(self, size: int) -> bytes:
        chunk = self.payload[self.offset:self.offset + size]
        self.offset += len(chunk)
        return chunk


class _Opener:
    def __init__(self, response: _Response) -> None:
        self.response = response

    def open(self, _request, timeout: int):
        assert timeout == 60
        return self.response


def test_python_downloader_accepts_only_microsoft_https_and_verified_pe(tmp_path: Path) -> None:
    payload = b"MZ" + b"x" * (128 * 1024)
    verified: list[Path] = []
    output = download_build_tools_bootstrapper(
        tmp_path,
        opener=_Opener(_Response(payload, "https://download.visualstudio.microsoft.com/test.exe")),
        signature_verifier=lambda path: verified.append(path),
    )

    assert output.read_bytes() == payload
    assert verified and verified[0].name.endswith(".part")

    with pytest.raises(InstallerError, match="非微软 HTTPS"):
        download_build_tools_bootstrapper(
            tmp_path / "bad",
            opener=_Opener(_Response(payload, "https://example.com/test.exe")),
            signature_verifier=lambda _path: None,
        )


def test_missing_winget_falls_back_to_python_signed_bootstrapper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    bootstrapper = tmp_path / "vs_buildtools_2022.exe"
    bootstrapper.write_bytes(b"MZ-test")
    installed = MsvcInstallation(tmp_path / "VS2022", "test")
    commands: list[list[str]] = []
    monkeypatch.setattr("installer.windows_msvc.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "installer.windows_msvc.download_build_tools_bootstrapper",
        lambda *_args, **_kwargs: bootstrapper,
    )
    monkeypatch.setattr(
        "installer.windows_msvc.find_msvc_installation",
        lambda **_kwargs: installed,
    )

    def runner(command, **_kwargs):
        commands.append(list(command))
        return CommandResult(list(command), 0)

    result = install_msvc_build_tools(
        runner=runner, cache_dir=tmp_path / "downloads",
    )

    assert result == installed
    assert commands == [bootstrapper_build_tools_command(bootstrapper)]
    assert BUILD_TOOLS_BOOTSTRAPPER_URL.startswith("https://aka.ms/")


def test_source_plan_requires_explicit_admin_only_when_auto_install_is_selected() -> None:
    plain = InstallPlan("source", "test", "C:/runtime")
    install._include_windows_build_tools_in_plan(_profile(), plain, False)
    assert plain.requires_admin is False
    assert any("未检测到" in item for item in plain.warnings)

    automatic = InstallPlan("source", "test", "C:/runtime")
    install._include_windows_build_tools_in_plan(_profile(), automatic, True)
    assert automatic.requires_admin is True
    assert automatic.commands[0][0] == "winget.exe"

    without_winget = InstallPlan("source", "test", "C:/runtime")
    profile = _profile()
    profile.tools["winget"] = None
    install._include_windows_build_tools_in_plan(profile, without_winget, True)
    assert without_winget.requires_admin is True
    assert without_winget.commands[0][:3] == [
        "AutoGMX-Python", "download", BUILD_TOOLS_BOOTSTRAPPER_URL,
    ]
    assert "--verify-authenticode" in without_winget.commands[0]


def test_source_builder_stops_before_download_when_msvc_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("installer.source_builder._cmake_version", lambda *_args, **_kwargs: (3, 30))
    monkeypatch.setattr("installer.source_builder.find_msvc_installation", lambda: None)
    builder = SourceBuilder(
        tmp_path / "runtime", _profile(), install_prefix=tmp_path / "gromacs",
        cmake_executable="cmake",
    )
    monkeypatch.setattr(
        builder, "_source_archive",
        lambda: pytest.fail("source download must not start before compiler preflight"),
    )

    with pytest.raises(InstallerError, match=r"VS 2022 C\+\+ Build Tools"):
        builder.build()


def test_windows_source_build_parallelism_reserves_memory() -> None:
    profile = _profile(msvc=r"C:\VS\BuildTools")
    profile.cpu_cores = 12
    profile.memory_gib = 16
    assert source_build_parallel_jobs(profile, native_windows=True) == 8
    profile.memory_gib = 8
    assert source_build_parallel_jobs(profile, native_windows=True) == 4
    profile.memory_gib = None
    assert source_build_parallel_jobs(profile, native_windows=True) == 4
    assert source_build_parallel_jobs(profile, native_windows=False) == 12


def test_build_failure_excerpt_keeps_middle_msvc_error() -> None:
    output = "\n".join([
        *(f"compiled-before-{index}" for index in range(80)),
        r"source.cpp(42): fatal error C1060: compiler is out of heap space",
        *(f"parallel-output-after-{index}" for index in range(120)),
    ])
    result = CommandResult(["cmake", "--build"], 1, stdout=output)

    excerpt = build_failure_excerpt(result)

    assert "fatal error C1060" in excerpt
    assert "parallel-output-after-119" in excerpt


def test_windows_source_build_retries_incrementally_and_writes_full_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile(msvc=r"C:\VS\BuildTools")
    profile.cpu_cores = 12
    profile.memory_gib = 8
    install_prefix = tmp_path / "gromacs"
    builder = SourceBuilder(
        tmp_path / "runtime", profile, install_prefix=install_prefix,
        cmake_executable="cmake.exe",
    )
    monkeypatch.setattr("installer.source_builder._cmake_version", lambda *_args, **_kwargs: (3, 30))
    monkeypatch.setattr(
        "installer.source_builder.find_msvc_installation",
        lambda: MsvcInstallation(Path(r"C:\VS\BuildTools"), "test"),
    )
    monkeypatch.setattr(builder, "_source_archive", lambda: tmp_path / "gromacs.tar.gz")
    monkeypatch.setattr(
        "installer.source_builder.safe_extract_tar",
        lambda *_args, **_kwargs: tmp_path / "runtime" / "src" / "gromacs-2026.3",
    )
    build_jobs: list[int] = []
    configure_commands: list[list[str]] = []

    def fake_run(command, **_kwargs):
        args = list(map(str, command))
        if "-S" in args and "-B" in args:
            configure_commands.append(args)
        if "--build" in args:
            jobs = int(args[args.index("--parallel") + 1])
            build_jobs.append(jobs)
            if len(build_jobs) == 1:
                return CommandResult(
                    args, 1,
                    stdout="first output\nfile.cpp(2): fatal error C1060: out of heap\nlate output",
                )
            return CommandResult(args, 0, stdout="incremental retry completed")
        if "--install" in args:
            executable = install_prefix / "bin" / "gmx.exe"
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.write_bytes(b"gmx")
        return CommandResult(args, 0)

    monkeypatch.setattr("installer.source_builder.run_command", fake_run)

    assert builder.build() == install_prefix / "bin" / "gmx.exe"
    assert configure_commands and "-DGMX_USE_HDF5=OFF" in configure_commands[0]
    assert build_jobs == [4, 2]
    log_text = (
        tmp_path / "runtime" / "logs" / "gromacs-source-build.log"
    ).read_text(encoding="utf-8")
    assert "fatal error C1060" in log_text
    assert "incremental retry completed" in log_text


def test_cli_and_both_installers_expose_explicit_build_tools_option() -> None:
    parser = install.build_parser()
    plan = parser.parse_args(["plan", "--install-build-tools"])
    action = parser.parse_args(["install", "--install-build-tools", "--yes", "--allow-admin"])
    assert plan.install_build_tools is True
    assert action.install_build_tools is True and action.allow_admin is True

    root = Path(__file__).resolve().parents[1]
    tkinter_source = (root / "visual_installer.py").read_text(encoding="utf-8")
    qt_source = (root / "app" / "gui" / "install_wizard.py").read_text(encoding="utf-8")
    for source in (tkinter_source, qt_source):
        assert "缺少时" in source and "VS 2022 C++ Build Tools" in source
        assert "--install-build-tools" in source
    source_builder = (root / "installer" / "source_builder.py").read_text(encoding="utf-8")
    assert 'platform_dir = "windows-vs2022"' in source_builder
    assert "visual_studio_generator_args()" in source_builder
