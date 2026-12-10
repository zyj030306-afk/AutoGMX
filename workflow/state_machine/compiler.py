"""Compile one project configuration into the shared template/expert graph."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping

from .fingerprint import stable_hash
from .schema import NodeDefinition, WorkflowDefinition
from .store import WorkflowStore
from ..config import time_to_ps
from ..workflow_templates import load_workflow_template


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _seed_base(config: Mapping[str, Any], template_id: str) -> int:
    configured = int(_mapping(config.get("simulation")).get("random_seed", -1))
    if configured >= 0:
        return configured
    project = _mapping(config.get("project"))
    digest = stable_hash({
        "template": template_id,
        "input": str(project.get("input_structure") or ""),
        "output": str(project.get("output_directory") or ""),
        "name": str(project.get("name") or ""),
    })
    return int(digest[:8], 16) % 2_000_000_000 + 1


def _restraint_schedule(protocol: Mapping[str, Any]) -> list[float]:
    values = protocol.get("restraint_schedule_kj_mol_nm2")
    if isinstance(values, list) and values:
        return [float(item) for item in values]
    kcal = protocol.get("restraint_schedule_kcal_mol_a2")
    if isinstance(kcal, Mapping):
        start = float(kcal.get("start", 0))
        halvings = max(0, int(kcal.get("halvings", 0)))
        result = [start * 418.4 / (2 ** index) for index in range(halvings + 1)]
        final = float(kcal.get("final", 0)) * 418.4
        if not result or result[-1] != final:
            result.append(final)
        return result
    return [1000.0, 0.0]


def compile_workflow_definition(
    config: Mapping[str, Any], *, workflow_id: str | None = None,
) -> WorkflowDefinition:
    """Create the DAG used by both ordinary and expert GUI modes."""
    workflow = _mapping(config.get("workflow"))
    expert_definition = workflow.get("expert_definition")
    if str(workflow.get("mode") or "").lower() == "expert" and isinstance(
        expert_definition, Mapping,
    ):
        return WorkflowDefinition.from_dict(expert_definition)
    requested_template_id = str(workflow.get("template_id") or "standard_md")
    profile = load_workflow_template(requested_template_id)
    template_id = requested_template_id if workflow else "legacy_import"
    protocol = _mapping(workflow.get("protocol")) or copy.deepcopy(profile["protocol"])
    sim = _mapping(config.get("simulation"))
    environment = _mapping(config.get("environment"))
    box = _mapping(config.get("box"))
    forcefield = _mapping(config.get("forcefield"))
    qm = _mapping(config.get("qm"))
    replicas = max(1, int(sim.get("replicas", profile["defaults"]["simulation"]["replicas"])))
    seed_base = _seed_base(config, template_id)
    nodes: list[NodeDefinition] = []

    def add(
        node_id: str,
        kind: str,
        title: str,
        dependencies: tuple[str, ...] = (),
        *,
        params: Mapping[str, Any] | None = None,
        optional: bool = False,
        hard_gate: bool = False,
        metadata: Mapping[str, Any] | None = None,
    ) -> str:
        nodes.append(NodeDefinition(
            node_id, kind, title, dependencies,
            params=dict(params or {}), optional=optional, hard_gate=hard_gate,
            metadata=dict(metadata or {}),
        ))
        return node_id

    add("environment_check", "environment_check", "运行环境与 GROMACS 能力", hard_gate=True,
        metadata={"capability_scope": ["gromacs", "python", "platform"]})
    add("component_review", "component_review", "组分与角色确认", ("environment_check",),
        params=_mapping(config.get("components")), hard_gate=True)
    add("structure_repair", "structure_repair", "结构修复与缺失检查", ("component_review",),
        params=_mapping(environment.get("structure_repair")), hard_gate=True)
    add("ligand_state_review", "ligand_state_review", "配体状态审核", ("structure_repair",),
        params={"ligand": _mapping(config.get("ligand")), "ligands": _mapping(config.get("ligands"))},
        optional=True)
    add("protonation_review", "protonation_review", "质子化状态确认", ("ligand_state_review",),
        params={"ph": environment.get("ph"), "protonation": _mapping(environment.get("protonation"))},
        hard_gate=True)
    add("crystal_water_selection", "crystal_water_selection", "晶体水、金属与辅因子选择",
        ("protonation_review",), params=_mapping(environment.get("special_components")))
    forcefield_node = add("forcefield_selection", "forcefield_selection", "力场与水模型",
        ("crystal_water_selection",), params=forcefield, hard_gate=True)
    if qm.get("enabled") and qm.get("engine") == "gaussian" and qm.get("mode", "export") == "export":
        add("qm_export", "qm_export", "导出 Gaussian 输入", ("ligand_state_review",), params=qm)
    elif bool(qm.get("enabled", False)):
        add("qm", "qm", "可选 QM 底物计算", ("ligand_state_review",), params=qm, hard_gate=True)
        forcefield_node = add("qm_review", "qm_review", "QM 结果审核", (forcefield_node, "qm"), hard_gate=True)
    add("box_design", "box_design", "模拟盒精确设计", (forcefield_node,), params=box, hard_gate=True)
    add("solution_recipe", "solution_recipe", "溶剂、盐、缓冲液与共溶剂",
        ("box_design",), params={
            "buffer": _mapping(environment.get("buffer")),
            "salt": _mapping(environment.get("salt")),
            "solution": _mapping(environment.get("solution")),
        }, hard_gate=True)
    add("system_build", "system_build", "拓扑与体系预构建", ("solution_recipe",), hard_gate=True)

    previous = "system_build"
    restraints = _restraint_schedule(protocol)
    for index, force_constant in enumerate(restraints):
        if force_constant <= 0:
            continue
        previous = add(
            f"em:restrained_{index + 1:02d}", "em_restrained",
            f"受限能量最小化 {force_constant:g} kJ mol⁻¹ nm⁻²", (previous,),
            params={"position_restraint_k": force_constant}, hard_gate=True,
        )
    add("em", "em_unrestrained", "无限制能量最小化", (previous,), params={
        "steps": int(sim.get("minimization_steps", 50000)),
        "emtol": float(sim.get("em_force_tolerance_kj_mol_nm", 1000)),
    }, hard_gate=True)

    heating = _mapping(protocol.get("heating"))
    production_nodes: list[str] = []
    for replica in range(1, replicas + 1):
        suffix = f"r{replica:03d}"
        previous_replica = "em"
        seed = seed_base + replica - 1
        if bool(heating.get("enabled", False)) and float(heating.get("duration_ps", 0)) > 0:
            previous_replica = add(
                f"heating:{suffix}", "heating", f"升温 · 重复 {replica}", (previous_replica,),
                params={
                    "replica": replica, "seed": seed,
                    "start_K": float(heating.get("start_K", 50)),
                    "target_K": float(sim.get("temperature_K", 300)),
                    "duration_ps": float(heating.get("duration_ps", 100)),
                }, hard_gate=True,
            )
        previous_replica = add(
            f"nvt:{suffix}", "nvt", f"NVT · 重复 {replica}", (previous_replica,),
            params={
                "replica": replica, "seed": seed,
                "duration_ps": float(sim.get("nvt_time_ps", 1000)),
                "temperature_K": float(sim.get("temperature_K", 300)),
            }, hard_gate=True,
        )
        previous_replica = add(
            f"npt:{suffix}", "npt", f"NPT · 重复 {replica}", (previous_replica,),
            params={
                "replica": replica,
                "duration_ps": float(sim.get("npt_time_ps", 2000)),
                "temperature_K": float(sim.get("temperature_K", 300)),
                "pressure_bar": float(sim.get("pressure_bar", 1)),
                "auto_extend_ps": float(protocol.get("npt_auto_extend_ps", 0)),
                "max_total_ps": float(protocol.get("npt_max_total_ps", sim.get("npt_time_ps", 2000))),
            }, hard_gate=True,
        )
        previous_replica = add(
            f"equilibration_gate:{suffix}", "equilibration_gate",
            f"平衡质量门 · 重复 {replica}", (previous_replica,),
            params={"replica": replica}, hard_gate=False,
        )
        production = add(
            f"md:{suffix}", "production_md", f"生产期 MD · 重复 {replica}",
            (previous_replica,), params={
                "replica": replica,
                "duration_ns": time_to_ps(
                    sim.get("production_time_ns", 100), default_unit="ns",
                ) / 1000.0,
                "timestep_fs": float(sim.get("timestep_fs", 2)),
                "trajectory_interval_ps": float(sim.get("trajectory_interval_ps", 10)),
                "energy_interval_ps": float(sim.get("energy_interval_ps", 2)),
            }, hard_gate=True,
        )
        production_nodes.append(production)

    add("replica_convergence", "replica_convergence", "重复间收敛检查",
        tuple(production_nodes), params={"replicas": replicas})
    add("analysis_window", "analysis_window", "有效分析区间选择", ("replica_convergence",),
        params=_mapping(config.get("analysis")))
    add("analysis", "analysis", "轨迹与自由能分析", ("analysis_window",), params={
        "analysis": _mapping(config.get("analysis")),
        "free_energy": _mapping(config.get("free_energy")),
    })
    add("report", "report", "图文方法与结果报告", ("analysis",))

    project = _mapping(config.get("project"))
    raw_id = workflow_id or str(project.get("name") or "autogmx_workflow")
    safe_id = "".join(character if character.isalnum() or character in "_.:-" else "_" for character in raw_id)
    if not safe_id or not safe_id[0].isalpha():
        safe_id = "workflow_" + safe_id
    return WorkflowDefinition(
        id=safe_id,
        template_id=template_id,
        template_version=int(workflow.get("template_version", profile["version"])),
        nodes=tuple(nodes),
        metadata={
            "mode": str(workflow.get("mode") or "legacy-import"),
            "template_title": (
                str(profile["title"]) if workflow
                else "旧项目导入（保留原有参数）"
            ),
            "protocol": copy.deepcopy(protocol),
            "evidence": copy.deepcopy(
                workflow.get("evidence") or profile["evidence"] if workflow else {
                    "type": "legacy-import",
                    "note": "保留旧项目参数；切换模板前不会静默改成标准MD默认值。",
                }
            ),
            "replicas": replicas,
            "replica_seeds": [seed_base + index for index in range(replicas)],
        },
    )


def write_protocol_preview(
    project_root: Path,
    definition: WorkflowDefinition,
    config: Mapping[str, Any],
) -> Path:
    reports = Path(project_root) / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    sim = _mapping(config.get("simulation"))
    box = _mapping(config.get("box"))
    environment = _mapping(config.get("environment"))
    production_ns = time_to_ps(sim.get("production_time_ns", 100), default_unit="ns") / 1000
    lines = [
        "# AutoGMX MD 协议预览",
        "",
        f"- 模板：{definition.metadata.get('template_title')} (`{definition.template_id}` v{definition.template_version})",
        f"- 模式：{definition.metadata.get('mode')}",
        f"- 独立重复：{definition.metadata.get('replicas')}；种子：{definition.metadata.get('replica_seeds')}",
        f"- 生产期：每重复 {str(production_ns).removesuffix('.0')} ns",
        f"- NVT/NPT：{sim.get('nvt_time_ps')} / {sim.get('npt_time_ps')} ps",
        f"- 盒：{box.get('semantic_type') or box.get('type')}；边距 {box.get('distance_nm')} nm",
        f"- 盐：{_mapping(environment.get('salt'))}",
        f"- pH：{environment.get('ph')}（固定质子化，不是恒 pH MD）",
        "",
        "## 节点",
        "",
        "| ID | 阶段 | 依赖 | 硬门禁 |",
        "| --- | --- | --- | --- |",
    ]
    for node_id in definition.topological_order():
        node = definition.node(node_id)
        lines.append(
            f"| `{node.id}` | {node.title} | {', '.join(node.depends_on) or '—'} | {node.hard_gate} |"
        )
    evidence = _mapping(definition.metadata.get("evidence"))
    lines.extend([
        "",
        "## 依据和边界",
        "",
        f"- 类型：{evidence.get('type')}",
        f"- 来源：{evidence.get('citation') or 'AutoGMX reviewed template'}",
        f"- 说明：{evidence.get('note')}",
        "- 正式运行前仍需审查结构、质子化、晶体水、盒、实际离子数和 GROMACS grompp 输出。",
    ])
    path = reports / "protocol_preview.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def materialize_workflow(
    project_root: Path,
    config: Mapping[str, Any],
) -> tuple[WorkflowDefinition, WorkflowStore, Path]:
    definition = compile_workflow_definition(config)
    store = WorkflowStore(project_root)
    store.initialize(definition)
    preview = write_protocol_preview(project_root, definition, config)
    return definition, store, preview
