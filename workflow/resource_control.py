"""Resource allocation helpers and lightweight runtime telemetry.

GROMACS exposes CPU thread counts and task placement, but it does not expose
hard CPU/RAM/GPU percentage limit switches.  AutoGMX therefore translates the
requested CPU percentage to an OpenMP thread count, treats RAM as a monitored
soft ceiling, and translates GPU intensity to reviewed task-placement levels.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
import subprocess
from typing import Any, Mapping


GIB = 1024 ** 3


@dataclass(frozen=True)
class ResourceSnapshot:
    """One non-blocking/bounded sample of whole-machine resource usage."""

    cpu_percent: float | None
    memory_percent: float | None
    memory_used_gib: float | None
    memory_total_gib: float | None
    gpu_percent: float | None
    gpu_memory_used_mib: float | None
    gpu_memory_total_mib: float | None
    gpu_id: int | None


def logical_cpu_count() -> int:
    return max(1, int(os.cpu_count() or 1))


def total_memory_gib() -> float | None:
    try:
        import psutil

        return float(psutil.virtual_memory().total) / GIB
    except (ImportError, AttributeError, OSError):
        return None


def cpu_threads_from_request(
    mode: str, value: float, *, logical_cpus: int | None = None,
) -> int:
    """Convert a GUI percentage/thread request to ``mdrun -ntomp``."""
    cores = max(1, int(logical_cpus or logical_cpu_count()))
    if str(mode).lower() == "threads":
        return max(1, min(cores, int(round(float(value)))))
    percent = max(1.0, min(100.0, float(value)))
    return max(1, min(cores, int(round(cores * percent / 100.0))))


def cpu_percent_from_threads(threads: int, *, logical_cpus: int | None = None) -> float:
    cores = max(1, int(logical_cpus or logical_cpu_count()))
    return min(100.0, max(0.0, int(threads) * 100.0 / cores))


def memory_limit_gib_from_request(
    mode: str, value: float, *, total_gib: float | None = None,
) -> float | None:
    """Resolve the monitored RAM ceiling; this is intentionally not a kill limit."""
    total = total_gib if total_gib is not None else total_memory_gib()
    if str(mode).lower() == "gib":
        requested = max(0.25, float(value))
        return min(requested, total) if total else requested
    if total is None:
        return None
    percent = max(1.0, min(100.0, float(value)))
    return total * percent / 100.0


def gpu_offload_policy(target_percent: int | float) -> str:
    """Map a best-effort GPU target to a deterministic GROMACS task policy."""
    target = max(0.0, min(100.0, float(target_percent)))
    if target <= 0:
        return "cpu"
    if target < 40:
        return "mixed-light"
    if target < 80:
        return "mixed-balanced"
    return "gpu-priority"


def gpu_policy_label(target_percent: int | float) -> str:
    return {
        "cpu": "CPU 模式",
        "mixed-light": "轻度 GPU 混合（非键合上 GPU）",
        "mixed-balanced": "CPU/GPU 均衡（非键合与 PME 上 GPU）",
        "gpu-priority": "CUDA GPU 优先（动力学任务尽量全卸载）",
    }[gpu_offload_policy(target_percent)]


def gpu_task_flags(
    target_percent: int | float,
    *,
    dynamics: bool,
    assignment: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return supported ``mdrun`` task-placement flags for an intensity level."""
    policy = gpu_offload_policy(target_percent)
    if policy == "cpu":
        if not dynamics:
            return ["-nb", "cpu"]
        return [
            "-nb", "cpu", "-pme", "cpu", "-bonded", "cpu", "-update", "cpu",
        ]
    # Energy minimization cannot use PME/update GPU offload.
    if not dynamics:
        return ["-nb", "gpu"]
    if assignment:
        allowed_tasks = ("nb", "pme", "bonded", "update")
        normalized: dict[str, str] = {}
        for task in allowed_tasks:
            value = str(assignment.get(task, "")).strip().lower()
            if value not in {"cpu", "gpu"}:
                raise ValueError(
                    f"GPU task assignment {task!r} must be 'cpu' or 'gpu'"
                )
            normalized[task] = value
        unknown = set(assignment) - set(allowed_tasks)
        if unknown:
            raise ValueError(
                "Unknown GPU task assignment key(s): " + ", ".join(sorted(unknown))
            )
        return [
            item
            for task in allowed_tasks
            for item in (f"-{task}", normalized[task])
        ]
    if policy == "mixed-light":
        return [
            "-nb", "gpu", "-pme", "cpu", "-bonded", "cpu", "-update", "cpu",
        ]
    if policy == "mixed-balanced":
        return [
            "-nb", "gpu", "-pme", "gpu", "-bonded", "cpu", "-update", "cpu",
        ]
    return [
        "-nb", "gpu", "-pme", "gpu", "-bonded", "gpu", "-update", "gpu",
    ]


def cuda_graphs_decision(
    hardware: Mapping[str, Any] | None,
    *,
    dynamics: bool,
) -> tuple[bool, str]:
    """Decide whether one run satisfies the conservative CUDA Graphs gate.

    CUDA Graphs changes kernel launch/synchronization scheduling only.  It does
    not change the force calculation or integration and is numerically
    equivalent.  GROMACS 2023+ can use it for supported GPU-resident runs and
    falls back internally when a feature cannot be captured safely.
    """
    values = hardware if isinstance(hardware, Mapping) else {}
    if not values.get("cuda_graphs", False):
        return False, "正式/续跑 CUDA Graphs 未请求。"
    if not dynamics:
        return False, "能量最小化不是 CUDA Graphs dynamics 路径。"
    if not values.get("use_gpu", False):
        return False, "未启用 GPU，CUDA Graphs 安全回退为普通运行。"
    target = float(values.get("gpu_target_percent", 0))
    if gpu_offload_policy(target) != "gpu-priority":
        return False, "GPU 卸载不是 gpu-priority，未启用 CUDA Graphs。"
    assignment = values.get("gpu_task_assignment")
    if isinstance(assignment, Mapping):
        tasks = ("nb", "pme", "bonded", "update")
        all_gpu = set(assignment) == set(tasks) and all(
            str(assignment.get(task, "")).strip().lower() == "gpu"
            for task in tasks
        )
        if not all_gpu:
            return False, "PP/PME/bonded/update 不是全 GPU 映射，未启用 CUDA Graphs。"
    try:
        ranks = int(values.get("mpi_ranks", 1))
    except (TypeError, ValueError):
        ranks = 0
    if ranks != 1:
        return False, "CUDA Graphs 生产安全门槛要求单 rank。"
    gpu_id = values.get("gpu_id")
    gpu_text = str(gpu_id).strip() if gpu_id is not None else ""
    if not gpu_text or any(separator in gpu_text for separator in (",", ";", " ", "\t")):
        return False, "CUDA Graphs 生产安全门槛要求显式选择单 GPU。"
    return True, (
        "CUDA Graphs 已用于正式/续跑：GPU priority、PP/PME/bonded/update 全 GPU、"
        "单 rank、单 GPU。"
    )


def mdrun_environment(
    hardware: Mapping[str, Any] | None,
    *,
    dynamics: bool,
) -> dict[str, str]:
    """Return runtime environment after the CUDA Graphs safety decision."""
    enabled, _reason = cuda_graphs_decision(hardware, dynamics=dynamics)
    if enabled:
        return {"GMX_CUDA_GRAPH": "1"}
    return {}


def _first_gpu_id(value: Any) -> int:
    try:
        return max(0, int(str(value).split(",", 1)[0].strip()))
    except (TypeError, ValueError):
        return 0


def collect_resource_snapshot(gpu_id: Any = 0) -> ResourceSnapshot:
    """Collect whole-machine CPU/RAM and selected-NVIDIA-GPU telemetry.

    ``nvidia-smi`` is bounded and hidden on Windows so progress polling cannot
    leave a console window behind.  Missing telemetry is represented by None.
    """
    cpu_percent = memory_percent = used_gib = total_gib = None
    try:
        import psutil

        cpu_percent = float(psutil.cpu_percent(interval=None))
        memory = psutil.virtual_memory()
        memory_percent = float(memory.percent)
        used_gib = float(memory.total - memory.available) / GIB
        total_gib = float(memory.total) / GIB
    except (ImportError, AttributeError, OSError):
        pass

    selected_gpu = _first_gpu_id(gpu_id)
    gpu_percent = gpu_used = gpu_total = None
    executable = shutil.which("nvidia-smi")
    if executable:
        command = [
            executable,
            "--query-gpu=index,utilization.gpu,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ]
        kwargs: dict[str, Any] = {}
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=1.5, check=False, **kwargs,
            )
            for line in completed.stdout.splitlines():
                fields = [item.strip() for item in line.split(",")]
                if len(fields) < 4 or int(fields[0]) != selected_gpu:
                    continue
                gpu_percent = float(fields[1])
                gpu_used = float(fields[2])
                gpu_total = float(fields[3])
                break
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    return ResourceSnapshot(
        cpu_percent, memory_percent, used_gib, total_gib,
        gpu_percent, gpu_used, gpu_total, selected_gpu if executable else None,
    )
