"""Select and describe the GROMACS CPU/CUDA build without third-party imports."""

from __future__ import annotations

import re
from dataclasses import dataclass

from config.version_policy import MIN_GROMACS_YEAR
from .manifest import load_manifest
from .models import SystemProfile


VALID_ACCELERATIONS = {"auto", "cpu", "cuda"}
RECOMMENDED_GROMACS_VERSIONS = ("latest", "auto", "2026.4", "2026.3", "2026.0", "2025.4", "2025.3", "2025.2", "2024.5")


@dataclass(frozen=True)
class AccelerationDecision:
    requested: str
    selected: str
    reason: str
    cuda_candidate: bool


def decide_gromacs_acceleration(
    profile: SystemProfile,
    requested: str = "auto",
) -> AccelerationDecision:
    """Return the build to install from real, local hardware observations.

    ``nvidia-smi`` must work in the host operating system that will run
    GROMACS.  On Windows, a later source-plan check also requires host ``nvcc``
    before selecting a native CUDA build.  The package/build result and the
    post-install ``gmx --version`` probe remain the final authority.
    """
    requested = str(requested or "auto").strip().lower()
    if requested not in VALID_ACCELERATIONS:
        raise ValueError(f"未知 GROMACS 加速类型：{requested}")

    architecture = str(profile.architecture or "").lower()
    supported_arch = architecture in {"amd64", "x86_64", "x64"}
    nvidia = str(profile.gpu_vendor or "").upper() == "NVIDIA"
    cuda_candidate = bool(nvidia and profile.gpu_model and profile.cuda_version and supported_arch)
    location = "WSL" if profile.is_wsl else f"当前{profile.os_name or '宿主'}系统"

    if requested == "cpu":
        return AccelerationDecision(
            requested, "cpu", "用户指定 CPU 版本；不会安装 CUDA 构建。", cuda_candidate,
        )
    if requested == "cuda":
        if not cuda_candidate:
            raise ValueError(
                f"已指定 CUDA，但{location}没有同时检测到可用的 NVIDIA GPU、CUDA 驱动接口和 x86-64 架构。"
            )
        return AccelerationDecision(
            requested, "cuda",
            f"用户指定 CUDA；{location}已检测到 {profile.gpu_model}，驱动报告 CUDA {profile.cuda_version}。",
            True,
        )
    if cuda_candidate:
        return AccelerationDecision(
            requested, "cuda",
            f"自动选择 CUDA：{location}的 nvidia-smi 已识别 {profile.gpu_model}，"
            f"驱动报告 CUDA {profile.cuda_version}；安装后还会核对 GROMACS 构建类型。",
            True,
        )
    missing = []
    if not nvidia or not profile.gpu_model:
        missing.append("NVIDIA GPU")
    if not profile.cuda_version:
        missing.append("可用的 CUDA 驱动接口")
    if not supported_arch:
        missing.append("x86-64 架构")
    return AccelerationDecision(
        requested, "cpu",
        f"自动选择 CPU：{location}未同时满足 " + "、".join(missing) + "。",
        False,
    )


def normalize_gromacs_version_request(value: str | None) -> str:
    """Validate a user-selected GROMACS 2020+ or future version."""
    text = str(value or "auto").strip().lower()
    if text in {"", "auto", "自动"}:
        return "auto"
    if text in {"latest", "最新版"}:
        text = str(load_manifest()["artifacts"]["gromacs_source"]["version"])
    match = re.fullmatch(r"(\d{4})(?:\.(\d+|\*))?", text)
    if not match:
        raise ValueError("GROMACS 版本必须为 latest、auto、年份（如 2025）或完整版本（如 2025.4）。")
    year = int(match.group(1))
    if year < MIN_GROMACS_YEAR:
        raise ValueError(f"GROMACS 版本不得低于 {MIN_GROMACS_YEAR}。")
    suffix = match.group(2)
    return f"{year}.{suffix}" if suffix is not None else f"{year}.*"


def gromacs_version_matches(installed: str | None, requested: str | None) -> bool:
    """Whether an installed version satisfies the user's explicit selection."""
    request = normalize_gromacs_version_request(requested)
    if request == "auto":
        return True
    value = str(installed or "").strip()
    if request.endswith(".*"):
        return value == request[:-2] or value.startswith(request[:-1])
    return value == request or value.startswith(request + "-")


def gromacs_conda_match_spec(acceleration: str, version_request: str = "auto") -> str:
    """Return an explicit conda-forge MatchSpec for a non-MPI build."""
    value = str(acceleration).strip().lower()
    requested = normalize_gromacs_version_request(version_request)
    version_spec = f">={MIN_GROMACS_YEAR}" if requested == "auto" else requested
    if value == "cuda":
        return f"gromacs[version='{version_spec}',build='nompi_cuda_*']"
    if value == "cpu":
        return f"gromacs[version='{version_spec}',build='nompi_h*']"
    raise ValueError(f"环境定义需要已解析的 CPU/CUDA 类型，收到：{acceleration}")


def acceleration_from_version_output(text: str) -> str:
    """Infer the compiled GROMACS accelerator from ``gmx --version``."""
    value = str(text or "")
    match = re.search(r"(?im)^\s*GPU support\s*:\s*([^\r\n]+)", value)
    field = match.group(1).strip().lower() if match else ""
    if "cuda" in field:
        return "cuda"
    if "sycl" in field:
        return "sycl"
    if "hip" in field or "rocm" in field:
        return "hip"
    if "opencl" in field:
        return "opencl"
    if field and any(token in field for token in ("disabled", "none", "off", "no")):
        return "cpu"
    if re.search(r"(?i)\bCUDA\b", value):
        return "cuda"
    if re.search(r"(?i)\bSYCL\b", value):
        return "sycl"
    if re.search(r"(?i)\b(?:HIP|ROCm)\b", value):
        return "hip"
    if re.search(r"(?i)\bOpenCL\b", value):
        return "opencl"
    return "unknown"
