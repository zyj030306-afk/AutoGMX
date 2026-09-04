"""End-to-end wiring checks for GPU/replica autotuning in 0.5.85."""

from pathlib import Path

from workflow.config import load_yaml
from workflow.md_planning import build_md_execution_plan


ROOT = Path(__file__).resolve().parents[1]


def test_default_config_is_backward_safe_and_declares_new_keys() -> None:
    config = load_yaml(ROOT / "configs" / "default.yaml")
    hardware = config["hardware"]
    assert hardware["benchmark_goal"] == "single"
    assert hardware["max_parallel_replicas"] == 2
    assert hardware["production_parallel_jobs"] == 1
    assert hardware["benchmark_cuda_graphs"] is False
    assert hardware["cuda_graphs"] is False


def test_gui_exposes_objective_concurrency_and_experimental_graphs() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    for token in (
        "self.benchmark_goal", "self.max_parallel_replicas",
        "self.benchmark_cuda_graphs", '"benchmark_goal":',
        "self.production_cuda_graphs",
        '"max_parallel_replicas":', '"benchmark_cuda_graphs":',
        "总 ns/day 至少提高 5%",
    ):
        assert token in source
    assert '"cuda_graphs": False' not in source
    assert '"cuda_graphs": (' in source


def test_execution_plan_records_runtime_autotuning_policy() -> None:
    config = load_yaml(ROOT / "configs" / "default.yaml")
    config["simulation"]["replicas"] = 3
    config["hardware"].update({
        "use_gpu": True,
        "benchmark_goal": "throughput",
        "production_parallel_jobs": 2,
        "gpu_task_assignment": {
            "nb": "gpu", "pme": "gpu", "bonded": "cpu", "update": "gpu",
        },
        "cuda_graphs": False,
    })
    plan = build_md_execution_plan(
        config, [{"id": "component_1", "label": "Protein", "atom_count": 1000}],
    )
    assert plan["hardware"]["benchmark_goal"] == "throughput"
    assert plan["hardware"]["production_parallel_jobs"] == 2
    assert plan["hardware"]["gpu_task_assignment"]["pme"] == "gpu"


def test_simulation_prepares_each_stage_for_all_replicas_before_next_stage() -> None:
    source = (ROOT / "workflow" / "simulation.py").read_text(encoding="utf-8")
    stage_loop = source.index("for stage in chosen:")
    replica_loop = source.index("for replica in range(1, replicas + 1):", stage_loop)
    assert stage_loop < replica_loop
    assert "pending_production" in source
    assert "_run_mdrun_batch" in source
