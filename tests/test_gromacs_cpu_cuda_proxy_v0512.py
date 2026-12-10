"""CPU/CUDA selection and Windows-to-WSL gmx command regression tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from installer.environment_manager import EnvironmentManager
from installer.gromacs_acceleration import (
    acceleration_from_version_output,
    decide_gromacs_acceleration,
    gromacs_conda_match_spec,
    gromacs_version_matches,
    normalize_gromacs_version_request,
)
from installer.models import SystemProfile
from installer.planner import plan_install
from installer.windows_gmx_proxy import install_windows_gmx_proxy, powershell_proxy_content


ROOT = Path(__file__).resolve().parents[1]


def _profile(*, nvidia: bool) -> SystemProfile:
    return SystemProfile(
        os_name="Linux", os_version="WSL2", architecture="x86_64",
        distribution="Ubuntu 24.04", is_wsl=True, cpu_model="fixture",
        cpu_cores=12, memory_gib=32, disk_free_gib=100, is_admin=False,
        gpu_vendor="NVIDIA" if nvidia else None,
        gpu_model="NVIDIA RTX fixture" if nvidia else None,
        gpu_memory_mib=8192 if nvidia else None,
        cuda_version="12.8" if nvidia else None,
        tools={"nvidia-smi": "/usr/bin/nvidia-smi" if nvidia else None},
    )


def test_auto_selects_cuda_only_when_wsl_driver_probe_passes() -> None:
    cuda = decide_gromacs_acceleration(_profile(nvidia=True), "auto")
    cpu = decide_gromacs_acceleration(_profile(nvidia=False), "auto")
    assert cuda.selected == "cuda" and cuda.cuda_candidate
    assert cpu.selected == "cpu" and not cpu.cuda_candidate
    with pytest.raises(ValueError, match="已指定 CUDA"):
        decide_gromacs_acceleration(_profile(nvidia=False), "cuda")


def test_planner_records_hardware_selected_build() -> None:
    plan = plan_install(_profile(nvidia=True), Path("/tmp/autogmx"), "micromamba")
    assert plan.gromacs_acceleration == "cuda"
    assert "nvidia-smi" in plan.acceleration_reason
    source = plan_install(_profile(nvidia=True), Path("/tmp/autogmx"), "source")
    assert source.gromacs_acceleration == "cpu"
    assert "nvcc" in source.acceleration_reason


def test_explicit_version_does_not_reuse_a_different_existing_release() -> None:
    profile = _profile(nvidia=True)
    profile.gromacs_command = "/opt/gromacs/bin/gmx"
    profile.gromacs_version = "2025.4"
    selected = plan_install(
        profile, Path("/tmp/autogmx"), "auto", gromacs_version="2024.5",
    )
    assert selected.mode == "micromamba"
    assert selected.gromacs_version_request == "2024.5"
    reuse = plan_install(
        profile, Path("/tmp/autogmx"), "existing", gromacs_version="2024.5",
    )
    assert reuse.gromacs_command is None
    assert "不符合请求版本" in reuse.reason
    with pytest.raises(ValueError, match="Docker.*auto"):
        plan_install(
            _profile(nvidia=False), Path("/tmp/autogmx"), "docker",
            gromacs_version="2025.4",
        )


def test_conda_specs_pin_cpu_and_cuda_build_families() -> None:
    assert "nompi_cuda_*" in gromacs_conda_match_spec("cuda")
    assert "nompi_h*" in gromacs_conda_match_spec("cpu")
    assert acceleration_from_version_output("GPU support: CUDA\n") == "cuda"
    assert acceleration_from_version_output("GPU support: disabled\n") == "cpu"


def test_version_selection_accepts_2020_plus_and_pins_matchspec() -> None:
    assert normalize_gromacs_version_request("latest") == "2026.4"
    assert not gromacs_version_matches("2026.3", "latest")
    assert normalize_gromacs_version_request("2025") == "2025.*"
    assert normalize_gromacs_version_request("2025.*") == "2025.*"
    assert normalize_gromacs_version_request("2025.4") == "2025.4"
    assert gromacs_version_matches("2025.4", "2025")
    assert not gromacs_version_matches("2026.0", "2025.4")
    assert "version='2025.4'" in gromacs_conda_match_spec("cuda", "2025.4")
    assert "version='2025.*'" in gromacs_conda_match_spec("cpu", "2025")
    assert normalize_gromacs_version_request("2020.7") == "2020.7"
    with pytest.raises(ValueError, match="不得低于"):
        normalize_gromacs_version_request("2019.6")


def test_environment_manager_materializes_explicit_cuda_matchspec(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "environment.yml").write_text(
        "name: autogmx\nchannels:\n  - conda-forge\ndependencies:\n"
        "  - python=3.12\n  - gromacs>=2020,<2027\n",
        encoding="utf-8",
    )
    manager = EnvironmentManager(tmp_path / "runtime", source)
    resolved = manager._resolved_gromacs_environment("cuda", "2025.4")
    text = resolved.read_text(encoding="utf-8")
    assert "build='nompi_cuda_*'" in text
    assert "version='2025.4'" in text
    assert "gromacs>=2020,<2027\n" not in text


def test_windows_proxy_supports_version_and_path_translation(tmp_path: Path) -> None:
    content = powershell_proxy_content("Ubuntu-24.04", "/opt/autogmx/bin/gmx")
    assert "wslpath -a" in content
    assert "--cd" in content
    assert "/opt/autogmx/bin/gmx" in content
    result = install_windows_gmx_proxy(
        tmp_path / "runtime", "Ubuntu-24.04", "/opt/autogmx/bin/gmx",
        configure_path=False,
    )
    assert result["ok"]
    assert Path(result["command"]).read_text(encoding="ascii").startswith("@echo off")
    record = json.loads(Path(result["record"]).read_text(encoding="utf-8"))
    assert record["usage"].endswith("gmx --version")


def test_visual_installer_configures_path_and_exposes_build_choice() -> None:
    text = (ROOT / "visual_installer.py").read_text(encoding="utf-8")
    assert 'values=("auto", "cuda", "cpu")' in text
    assert "values=RECOMMENDED_GROMACS_VERSIONS" in text
    assert '"latest" if os.name == "nt" else "auto"' in text
    assert '"--yes", "--configure-path"' in text
    install = (ROOT / "install.py").read_text(encoding="utf-8")
    assert install.count('"--gromacs-acceleration"') >= 2
    assert install.count('"--gromacs-version"') >= 2
    assert "install_windows_gmx_proxy" in install
