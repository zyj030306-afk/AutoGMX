"""CPU/RAM/GPU resource-control regressions for AutoGMX 0.5.17."""

from pathlib import Path

import pytest

from workflow.resource_control import (
    cpu_percent_from_threads,
    cpu_threads_from_request,
    gpu_offload_policy,
    gpu_task_flags,
    cuda_graphs_decision,
    mdrun_environment,
    memory_limit_gib_from_request,
)
from workflow.simulation import _mdrun_command, _mdrun_environment


def test_cpu_percentage_and_thread_modes_are_bounded() -> None:
    assert cpu_threads_from_request("percent", 50, logical_cpus=16) == 8
    assert cpu_threads_from_request("percent", 100, logical_cpus=16) == 16
    assert cpu_threads_from_request("threads", 99, logical_cpus=16) == 16
    assert cpu_percent_from_threads(8, logical_cpus=16) == 50


def test_memory_percentage_and_size_resolve_to_soft_gib_limit() -> None:
    assert memory_limit_gib_from_request("percent", 75, total_gib=32) == 24
    assert memory_limit_gib_from_request("gib", 12, total_gib=32) == 12
    assert memory_limit_gib_from_request("gib", 64, total_gib=32) == 32


def test_gpu_target_maps_to_reviewed_offload_levels() -> None:
    assert gpu_offload_policy(0) == "cpu"
    assert gpu_offload_policy(25) == "mixed-light"
    assert gpu_offload_policy(60) == "mixed-balanced"
    assert gpu_offload_policy(90) == "gpu-priority"
    assert gpu_task_flags(0, dynamics=True) == [
        "-nb", "cpu", "-pme", "cpu", "-bonded", "cpu", "-update", "cpu",
    ]
    assert gpu_task_flags(25, dynamics=True) == [
        "-nb", "gpu", "-pme", "cpu", "-bonded", "cpu", "-update", "cpu",
    ]
    assert gpu_task_flags(60, dynamics=True) == [
        "-nb", "gpu", "-pme", "gpu", "-bonded", "cpu", "-update", "cpu",
    ]
    assert gpu_task_flags(90, dynamics=True) == [
        "-nb", "gpu", "-pme", "gpu", "-bonded", "gpu", "-update", "gpu",
    ]


def test_explicit_gpu_assignment_overrides_intensity_without_changing_physics() -> None:
    assignment = {
        "nb": "gpu", "pme": "gpu", "bonded": "cpu", "update": "gpu",
    }
    assert gpu_task_flags(100, dynamics=True, assignment=assignment) == [
        "-nb", "gpu", "-pme", "gpu", "-bonded", "cpu", "-update", "gpu",
    ]
    assert gpu_task_flags(100, dynamics=False, assignment=assignment) == ["-nb", "gpu"]


def test_cuda_graph_environment_is_explicit_and_dynamics_only() -> None:
    hardware = {
        "use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 100,
        "mpi_ranks": 1, "gpu_id": 0,
    }
    assert mdrun_environment(hardware, dynamics=True) == {"GMX_CUDA_GRAPH": "1"}
    assert mdrun_environment(hardware, dynamics=False) == {}


def test_cuda_graphs_gate_rejects_nonresident_multirank_and_multigpu() -> None:
    full = {
        "use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 100,
        "mpi_ranks": 1, "gpu_id": 0,
    }
    cases = (
        ({**full, "use_gpu": False}, "GPU"),
        ({**full, "gpu_target_percent": 60}, "gpu-priority"),
        ({**full, "mpi_ranks": 2}, "单 rank"),
        ({**full, "gpu_id": "0,1"}, "单 GPU"),
        ({**full, "gpu_task_assignment": {
            "nb": "gpu", "pme": "gpu", "bonded": "cpu", "update": "gpu",
        }}, "全 GPU"),
    )
    for hardware, reason_fragment in cases:
        enabled, reason = cuda_graphs_decision(hardware, dynamics=True)
        assert enabled is False
        assert reason_fragment in reason
        assert mdrun_environment(hardware, dynamics=True) == {}


def test_mdrun_uses_selected_threads_and_balanced_gpu_policy() -> None:
    config = {"hardware": {
        "use_gpu": True,
        "gpu_target_percent": 60,
        "gpu_id": 1,
        "mpi_ranks": 1,
        "openmp_threads": 12,
    }}
    command = _mdrun_command("gmx", "md", config, None)
    assert command[command.index("-ntomp") + 1] == "12"
    assert command[command.index("-gpu_id") + 1] == "1"
    assert command[command.index("-nb") + 1] == "gpu"
    assert command[command.index("-pme") + 1] == "gpu"
    assert command[command.index("-bonded") + 1] == "cpu"
    assert command[command.index("-update") + 1] == "cpu"


def test_energy_minimization_only_requests_supported_gpu_work() -> None:
    config = {"hardware": {
        "use_gpu": True,
        "gpu_target_percent": 90,
        "gpu_id": 0,
        "mpi_ranks": 1,
        "openmp_threads": 4,
    }}
    command = _mdrun_command("gmx", "em", config, None)
    assert command[command.index("-nb") + 1] == "gpu"
    assert "-pme" not in command
    assert "-bonded" not in command
    assert "-update" not in command


def test_cpu_mode_explicitly_disables_automatic_gpu_detection() -> None:
    config = {"hardware": {
        "use_gpu": False,
        "gpu_target_percent": 0,
        "gpu_id": 0,
        "mpi_ranks": 1,
        "openmp_threads": 8,
    }}
    command = _mdrun_command("gmx", "md", config, None)
    for option in ("-nb", "-pme", "-bonded", "-update"):
        assert command[command.index(option) + 1] == "cpu"
    assert "-gpu_id" not in command


def test_checkpoint_resume_uses_supported_cpi_and_boolean_append(tmp_path: Path) -> None:
    checkpoint = tmp_path / "npt.cpt"
    checkpoint.write_text("checkpoint\n", encoding="utf-8")
    config = {
        "hardware": {"mpi_ranks": 1, "openmp_threads": 4},
        "runtime": {
            "gromacs_capabilities": {
                "mdrun_flags": {"cpi": True, "append": True, "cpt": True},
            },
        },
    }

    command = _mdrun_command("gmx", "npt", config, checkpoint)

    assert command[command.index("-cpi") + 1] == checkpoint.name
    assert "-append" in command


def test_checkpoint_resume_uses_persisted_production_cuda_graphs(tmp_path: Path) -> None:
    checkpoint = tmp_path / "md.cpt"
    checkpoint.write_text("checkpoint\n", encoding="utf-8")
    config = {
        "hardware": {
            "use_gpu": True,
            "cuda_graphs": True,
            "gpu_target_percent": 100,
            "gpu_id": 0,
            "mpi_ranks": 1,
            "openmp_threads": 8,
        },
        "runtime": {"gromacs_capabilities": {
            "gpu_backend": "CUDA",
            "release_year": 2025,
            "mdrun_flags": {
                "nb": True, "pme": True, "bonded": True, "update": True,
                "gpu_id": True, "cpi": True, "append": True, "cpt": True,
            },
        }},
    }
    assert _mdrun_environment(config, "md") == {"GMX_CUDA_GRAPH": "1"}
    command = _mdrun_command("gmx", "md", config, checkpoint)
    assert command[command.index("-cpi") + 1] == checkpoint.name
    assert "-append" in command


def test_production_cuda_graphs_fallback_reason_is_logged(caplog) -> None:
    config = {"hardware": {
        "use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 60,
        "mpi_ranks": 1, "gpu_id": 0,
    }}
    with caplog.at_level("INFO", logger="autogmx.simulation"):
        assert _mdrun_environment(config, "md") == {}
    assert "gpu-priority" in caplog.text


def test_disabled_production_graphs_override_inherited_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMX_CUDA_GRAPH", "1")
    config = {"hardware": {
        "use_gpu": True, "cuda_graphs": False, "gpu_target_percent": 100,
        "mpi_ranks": 1, "gpu_id": 0,
    }}
    assert _mdrun_environment(config, "md") == {"GMX_CUDA_GRAPH": "0"}


def test_production_cuda_graphs_requires_reported_full_gpu_flags(caplog) -> None:
    config = {
        "hardware": {
            "use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 100,
            "mpi_ranks": 1, "gpu_id": 0,
        },
        "runtime": {"gromacs_capabilities": {"mdrun_flags": {
            "nb": True, "pme": True, "bonded": True, "update": False,
            "gpu_id": True,
        }, "gpu_backend": "CUDA", "release_year": 2025}},
    }
    with caplog.at_level("INFO", logger="autogmx.simulation"):
        assert _mdrun_environment(config, "md") == {}
    assert "update" in caplog.text
    assert "安全回退" in caplog.text


def test_production_cuda_graphs_requires_gromacs_2023_cuda(caplog) -> None:
    base = {
        "hardware": {
            "use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 100,
            "mpi_ranks": 1, "gpu_id": 0,
        },
        "runtime": {"gromacs_capabilities": {
            "gpu_backend": "CUDA", "release_year": 2022,
        }},
    }
    with caplog.at_level("INFO", logger="autogmx.simulation"):
        assert _mdrun_environment(base, "md") == {}
    assert "2023+" in caplog.text
