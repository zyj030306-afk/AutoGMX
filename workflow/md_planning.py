"""Human-readable, machine-readable MD execution planning."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import nsteps
from .mdp import restraint_schedule


def build_md_execution_plan(
    config: Mapping[str, Any],
    selected_components: Sequence[Mapping[str, Any]],
    box_comparison: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    sim = config.get("simulation", {})
    hardware = config.get("hardware", {})
    box = config.get("box", {})
    replicas = int(sim.get("replicas", 1))
    seed = int(sim.get("random_seed", -1))
    dt = float(sim.get("timestep_fs", 2.0))
    atom_count = sum(int(item.get("atom_count", 0)) for item in selected_components)
    production_steps = nsteps(sim.get("production_time_ns", 100), dt, default_unit="ns")
    interval_steps = nsteps(sim.get("trajectory_interval_ps", 10), dt, default_unit="ps")
    frames_per_replica = production_steps // max(1, interval_steps) + 1
    # Compressed XTC size depends on precision and motion.  12 bytes/atom/frame
    # is explicitly a planning estimate, not a promised allocation.
    estimated_xtc_gib = atom_count * frames_per_replica * replicas * 12 / (1024 ** 3)
    seeds = [None if seed < 0 else seed + index for index in range(replicas)]
    stages = []
    workflow = config.get("workflow", {})
    protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
    heating = protocol.get("heating", {}) if isinstance(protocol, Mapping) else {}
    for index, force_constant in enumerate(
        (value for value in restraint_schedule(config) if value > 0), 1,
    ):
        value = int(sim.get("restrained_minimization_steps", min(
            10_000, int(sim.get("minimization_steps", 50_000)),
        )))
        stages.append({
            "stage": f"em_restrained_{index:02d}",
            "duration": value,
            "unit": "steps",
            "nsteps": value,
            "position_restraints": True,
            "position_restraint_k_kj_mol_nm2": force_constant,
            "replica_scope": "shared-before-branch",
        })
    base_stages = [
        ("em", sim.get("minimization_steps", 50000), "steps"),
    ]
    if (
        isinstance(heating, Mapping) and heating.get("enabled", False)
        and float(heating.get("duration_ps", 0) or 0) > 0
    ):
        base_stages.append(("heating", heating.get("duration_ps", 100), "ps"))
    base_stages.extend((
        ("nvt", sim.get("nvt_time_ps", 500), "ps"),
        ("npt", sim.get("npt_time_ps", 1000), "ps"),
        ("md", sim.get("production_time_ns", 100), "ns"),
    ))
    for stage, value, unit in base_stages:
        stages.append({
            "stage": stage,
            "duration": value,
            "unit": unit,
            "nsteps": int(value) if stage == "em" else nsteps(value, dt, default_unit=unit),
            "position_restraints": (
                bool(sim.get("position_restraints", True))
                if stage in {"heating", "nvt", "npt"}
                else bool(sim.get("production_position_restraints", False))
                if stage == "md" else False
            ),
            "replica_scope": "shared-before-branch" if stage == "em" else "independent-per-replica",
        })
    plan = {
        "schema_version": 1,
        "components": list(selected_components),
        "forcefield": dict(config.get("forcefield", {})),
        "target_ph": config.get("environment", {}).get("ph"),
        "fixed_protonation_not_constant_ph": True,
        "box": {
            "selected_type": box.get("type"),
            "selection_mode": box.get("selection_mode", "manual"),
            "distance_nm": box.get("distance_nm"),
            "recommendation": dict(box_comparison or {}),
        },
        "stages": stages,
        "replicas": replicas,
        "replica_seeds": seeds,
        "branch_point": "after final unrestrained EM",
        "npt_auto_extend_ps": float(protocol.get("npt_auto_extend_ps", 0) or 0),
        "npt_max_total_ps": float(protocol.get("npt_max_total_ps", sim.get("npt_time_ps", 1000))),
        "random_seed_policy": (
            "GROMACS random seed per replica" if seed < 0 else "deterministic base seed plus replica index"
        ),
        "estimated_input_solute_atoms": atom_count,
        "estimated_trajectory_frames_per_replica": frames_per_replica,
        "estimated_xtc_size_gib_before_filesystem_overhead": round(estimated_xtc_gib, 3),
        "hardware": {
            "use_gpu": bool(hardware.get("use_gpu", False)),
            "mpi_ranks": int(hardware.get("mpi_ranks", 1)),
            "openmp_threads": int(hardware.get("openmp_threads", 1)),
            "auto_benchmark": bool(hardware.get("auto_benchmark", False)),
            "benchmark_goal": str(hardware.get("benchmark_goal", "single")),
            "max_parallel_replicas": int(hardware.get("max_parallel_replicas", 2)),
            "production_parallel_jobs": int(hardware.get("production_parallel_jobs", 1)),
            "gpu_task_assignment": dict(hardware.get("gpu_task_assignment") or {}),
            "cuda_graphs": bool(hardware.get("cuda_graphs", False)),
        },
        "scientific_limits": [
            "计划中的磁盘与溶剂规模是估算值，建盒和溶剂化后会复算。",
            "固定质子化 MD 中 pH 仅通过初始质子化状态体现，不是恒 pH MD。",
            "完成预设 NVT/NPT 时间不等于体系已充分平衡；需审查平衡诊断。",
            "独立重复用于评估采样一致性，不能把同一轨迹连续分段冒充独立重复。",
        ],
        "method_evidence": {
            "record": "config/md_reference_evidence.yaml",
            "policy": "论坛用于实践案例；当前 GROMACS 官方文档与力场文献决定参数语义和安全边界。",
        },
    }
    return plan


def write_md_execution_plan(plan: Mapping[str, Any], report_dir: Path) -> tuple[Path, Path]:
    report_dir = Path(report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "md_execution_plan.json"
    md_path = report_dir / "md_execution_plan.md"
    json_path.write_text(json.dumps(dict(plan), indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# MD 执行计划",
        "",
        f"- 组分：{', '.join(str(item.get('label') or item.get('id')) for item in plan['components'])}",
        f"- 力场组合：`{plan['forcefield']}`",
        f"- 目标 pH：{plan['target_ph']}（固定质子化；不是恒 pH MD）",
        f"- 盒型：{plan['box']['selected_type']}；边界 {plan['box']['distance_nm']} nm；模式 {plan['box']['selection_mode']}",
        f"- 独立重复：{plan['replicas']}；种子：{plan['replica_seeds']}",
        f"- 估算每个重复轨迹帧数：{plan['estimated_trajectory_frames_per_replica']}",
        f"- 估算压缩轨迹体积：{plan['estimated_xtc_size_gib_before_filesystem_overhead']} GiB（仅规划值）",
        f"- CPU/GPU：`{plan['hardware']}`",
        f"- 方法证据：`{plan['method_evidence']['record']}`；{plan['method_evidence']['policy']}",
        "",
        "## 执行结构",
        "",
        f"- 分支点：{plan.get('branch_point')}；升温/NVT/NPT/生产均按重复独立运行",
        f"- NPT 自动延长：每次 {plan.get('npt_auto_extend_ps')} ps；总上限 {plan.get('npt_max_total_ps')} ps",
        "",
        "## 阶段",
        "",
        "| 阶段 | 时长/步数 | nsteps | 位置限制 | 重复范围 |",
        "| --- | ---: | ---: | --- | --- |",
    ]
    for stage in plan["stages"]:
        lines.append(
            f"| {stage['stage']} | {stage['duration']} {stage['unit']} | "
            f"{stage['nsteps']} | {stage['position_restraints']} | {stage['replica_scope']} |"
        )
    lines.extend(["", "## 科学解释边界", ""])
    lines.extend(f"- {item}" for item in plan["scientific_limits"])
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path
