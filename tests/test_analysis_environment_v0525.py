"""Automatic analysis environment and official-compatibility regressions."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.free_energy import _reject_unsupported_mmpbsa_gromacs
from installer import source_builder, verification
from installer.analysis_environment import (
    PROBE_MARKER,
    _gromacs_analysis_ready,
    _python_probe_code,
    ensure_analysis_environment,
    load_analysis_policy,
    probe_analysis_environment,
)
from installer.gromacs_acceleration import acceleration_from_version_output
from installer.models import CommandResult
from workflow.errors import DependencyError


ROOT = Path(__file__).resolve().parents[1]


class _Manager:
    def __init__(
        self,
        prefix: Path,
        *,
        missing_first: bool = False,
        missing_module: str = "scipy",
    ) -> None:
        self.prefix = prefix
        self.project_root = ROOT
        self.env_prefix = prefix / "envs" / "autogmx"
        self.missing_first = missing_first
        self.missing_module = missing_module
        self.installed: list[str] = []

    def run_in_environment(self, _args, **_kwargs) -> CommandResult:
        policy = load_analysis_policy()
        modules = {
            name: {
                "ok": not (
                    self.missing_first
                    and not self.installed
                    and name == self.missing_module
                ),
                "version": "test",
            }
            for name in policy["python_modules"]
        }
        payload = {"modules": modules, "tools": {"gmx_MMPBSA": None}}
        return CommandResult(
            ["python"], 0, PROBE_MARKER + json.dumps(payload), "",
        )

    def install_conda_packages(self, packages, **_kwargs) -> None:
        self.installed.extend(str(item) for item in packages)


def _gmx_runner(command, **_kwargs) -> CommandResult:
    if "--version" in command:
        output = "GROMACS version: 2026.3\nGPU support: SYCL\n"
    elif command[-2:] == ["help", "commands"]:
        output = "Available commands"
    else:
        output = f"Help for {command[-1]}"
    return CommandResult([str(item) for item in command], 0, output, "")


def test_policy_and_dynamic_probe_are_valid() -> None:
    policy = load_analysis_policy()
    compile(_python_probe_code(policy), "<analysis-probe>", "exec")
    required_specs = {
        "numpy>=1.23",
        "scipy>=1.10",
        "pandas>=1.5",
        "matplotlib>=3.6",
        "seaborn>=0.13",
        "plotly>=5",
        "pillow>=10",
        "jinja2>=3.1",
        "markdown>=3.4",
        "mdanalysis>=2.7",
        "imageio>=2.31",
        "imageio-ffmpeg>=0.5",
    }
    assert required_specs <= set(policy["conda_packages"])
    assert all(
        bool(definition.get("required"))
        for definition in policy["python_modules"].values()
    )
    assert policy["third_party_optional_tools"]["gmx_MMPBSA"]["managed_by_core_environment"] is False
    for name in ("environment.yml", "environment-python.yml", "environment-python-win.yml"):
        text = (ROOT / name).read_text(encoding="utf-8").casefold()
        assert all(spec.casefold() in text for spec in required_specs)
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8").casefold()
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").casefold()
    assert all(spec.casefold() in requirements for spec in required_specs)
    assert all(spec.casefold() in pyproject for spec in required_specs)


def test_analysis_probe_accepts_command_alternatives(tmp_path: Path) -> None:
    policy = load_analysis_policy()
    commands = {
        name: True for name in policy["gromacs_required_commands"]
    }
    commands.update({"hbond": False, "hbond-legacy": True, "dssp": False, "do_dssp": True})
    ready, missing = _gromacs_analysis_ready(
        policy, {"supported": True, "commands": commands},
    )
    assert ready
    assert missing == []
    payload = probe_analysis_environment(_Manager(tmp_path), "gmx", runner=_gmx_runner)
    assert payload["core_ready"]
    assert payload["gromacs"]["acceleration"] == "sycl"


def test_missing_analysis_package_is_installed_then_rechecked(tmp_path: Path) -> None:
    manager = _Manager(tmp_path, missing_first=True)
    progress = []
    payload, checks = ensure_analysis_environment(
        manager, "gmx", repair=True, runner=_gmx_runner,
        progress=lambda percent, stage, detail: progress.append(
            (percent, stage, detail)
        ),
    )
    assert payload["core_ready"]
    assert payload["repair_performed"]
    assert "scipy>=1.10" in manager.installed
    assert all(item.ok for item in checks if item.required)
    record = tmp_path / "install" / "analysis-environment.json"
    assert json.loads(record.read_text(encoding="utf-8"))["core_ready"]
    assert json.loads(record.read_text(encoding="utf-8"))["record_path"] == str(record)
    assert [item[0] for item in progress] == [10, 25, 82, 95]


def test_missing_matplotlib_is_installed_automatically_and_selectively(
    tmp_path: Path,
) -> None:
    manager = _Manager(
        tmp_path,
        missing_first=True,
        missing_module="matplotlib",
    )
    payload, _checks = ensure_analysis_environment(
        manager,
        "gmx",
        repair=True,
        runner=_gmx_runner,
    )
    assert payload["core_ready"]
    assert manager.installed == ["matplotlib>=3.6"]


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("SYCL", "sycl"),
        ("HIP", "hip"),
        ("ROCm HIP", "hip"),
        ("OpenCL", "opencl"),
    ],
)
def test_current_gpu_backends_are_recognized(field: str, expected: str) -> None:
    assert acceleration_from_version_output(f"GPU support: {field}\n") == expected


def test_existing_sycl_gromacs_passes_generic_reuse_check(monkeypatch) -> None:
    monkeypatch.setattr(verification, "run_command", _gmx_runner)
    checks = verification.check_gromacs("gmx")
    acceleration = next(item for item in checks if item.name == "GROMACS CPU/CUDA 构建")
    assert acceleration.ok
    assert "SYCL" in acceleration.detail


def test_cuda_2026_toolkit_version_parser(monkeypatch) -> None:
    monkeypatch.setattr(
        source_builder,
        "run_command",
        lambda *_args, **_kwargs: CommandResult(
            ["nvcc"], 0,
            "Cuda compilation tools, release 12.1, V12.1.105", "",
        ),
    )
    assert source_builder._nvcc_version("nvcc") == (12, 1)


def test_current_compiler_version_parser(monkeypatch) -> None:
    monkeypatch.setattr(
        source_builder,
        "run_command",
        lambda *_args, **_kwargs: CommandResult(
            ["gcc"], 0, "gcc (Ubuntu 13.2.0-23ubuntu4) 13.2.0", "",
        ),
    )
    assert source_builder._compiler_version("gcc") == (13, 2)


class _WorkflowRunner:
    def __init__(self, version: str) -> None:
        self.version = version

    def run(self, _command, **_kwargs):
        return SimpleNamespace(
            stdout=f"GROMACS version: {self.version}\n",
            stderr="",
            returncode=0,
        )


def test_mmpbsa_is_stopped_for_currently_unsupported_gromacs_2026(tmp_path: Path) -> None:
    with pytest.raises(DependencyError, match=r"GROMACS <2026"):
        _reject_unsupported_mmpbsa_gromacs(
            "gmx", tmp_path, _WorkflowRunner("2026.3"),  # type: ignore[arg-type]
        )
    _reject_unsupported_mmpbsa_gromacs(
        "gmx", tmp_path, _WorkflowRunner("2025.4"),  # type: ignore[arg-type]
    )


def test_launcher_and_installers_expose_automatic_analysis_repair() -> None:
    launcher = (ROOT / "Start-AutoGMX.ps1").read_bytes()
    launcher.decode("ascii")
    assert b"scipy,pandas,matplotlib,seaborn,plotly,PIL" in launcher
    install = (ROOT / "install.py").read_text(encoding="utf-8")
    gui = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    visual = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    assert '"analysis-environment"' in install and "ensure_analysis_environment" in install
    assert "自动下载 / 修复" in gui
    assert "自动安装缺失分析组件到 AutoGMX 私有环境" in gui
    assert "_repair_after_env_check" in gui
    assert "parse_progress_line" in gui
    assert "analysis_env_progress" in gui
    assert "analysis_env_failure_log" in gui
    assert "_show_analysis_environment_failure_log" in gui
    assert "复制失败日志" in gui
    assert "打开完整日志" in gui
    assert "analysis_failure.log" in gui
    assert "_update_analysis_timing" in gui
    assert "Signal(str, float)" in gui
    assert 'payload.get("gromacs_command")' in gui
    assert "核心分析环境随 AutoGMX 自动下载并验证" in visual


def test_analysis_failure_console_has_dedicated_visual_treatment() -> None:
    theme = (ROOT / "app" / "gui" / "theme.py").read_text(encoding="utf-8")
    assert "QPlainTextEdit#ErrorConsole" in theme
    assert "border-left: 4px solid" in theme
    assert "p['danger']" in theme
