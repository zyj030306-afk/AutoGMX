"""Isolated, resumable execution of per-center heme routes."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping

from .checkpoint import file_fingerprints, fingerprint
from .components import AtomRecord, Component
from .environment import gromacs_topology_search_dirs
from .errors import ValidationError
from .heme import _template_assets, inspect_heme_centers
from .heme_validation import (
    require_passing_checks,
    validate_confirmed_center,
    write_validation_evidence,
)
from .runner import CommandRunner
from .state_machine import (
    ExecutionResult,
    NodeDefinition,
    WorkflowBlocked,
    WorkflowDefinition,
    WorkflowEngine,
)


DefinitionBuilder = Callable[[Mapping[str, Any]], WorkflowDefinition]
ExecutorBuilder = Callable[..., Mapping[str, Callable]]
_ROUTES: dict[str, tuple[DefinitionBuilder, ExecutorBuilder]] = {}


def register_heme_route(
    route_id: str, definition_builder: DefinitionBuilder, executor_builder: ExecutorBuilder,
) -> None:
    _ROUTES[str(route_id)] = (definition_builder, executor_builder)


def _safe_id(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._")
    return cleaned or "heme_center"


def heme_route_workspace(config: Mapping[str, Any], center_id: str) -> Path:
    project = config.get("project", {})
    project = project if isinstance(project, Mapping) else {}
    md_root = Path(str(project.get("output_directory") or "md_project")).expanduser().resolve()
    internal_override = str(project.get("_parameterization_output_directory_override") or "").strip()
    parameter_root = (
        Path(internal_override).expanduser().resolve()
        if internal_override else md_root / "parameterization"
    )
    centers = config.get("heme", {}).get("centers", {})
    center = centers.get(center_id, {}) if isinstance(centers, Mapping) else {}
    inputs = {
        "input": file_fingerprints([Path(str(project.get("input_structure") or ""))]),
        "forcefield": config.get("forcefield", {}),
        "center_id": str(center_id),
        "center": center,
    }
    if isinstance(center, Mapping) and center.get("route") == "mcpb":
        from .heme_mcpb import reviewed_mcpb_files

        inputs["mcpb_version"] = 3
        mcpb = center.get("mcpb") or {}
        if mcpb.get("reviewed_input"):
            inputs["reviewed_files"] = file_fingerprints(reviewed_mcpb_files(Path(mcpb["reviewed_input"])))
    identity = fingerprint(inputs)[:16]
    return parameter_root / "heme" / identity / _safe_id(center_id)


def build_template_route_definition(center: Mapping[str, Any]) -> WorkflowDefinition:
    common = NodeDefinition(
        "chemistry_review", "chemistry_review", "化学状态确认", hard_gate=True,
        params={key: center.get(key) for key in (
            "heme_type", "oxidation_state", "spin_state", "multiplicity",
            "coordination_number", "confirmed_ph", "axial_ligands",
        )},
    )
    return WorkflowDefinition(
        id="heme_" + _safe_id(str(center["id"])),
        template_id="heme_forcefield_template",
        template_version=1,
        nodes=(
            common,
            NodeDefinition(
                "template_resolve", "template_resolve", "匹配模板",
                (common.id,), hard_gate=True,
                params={
                    "template_directory": center.get("template_directory"),
                    "route_inputs": center.get("_route_input_fingerprints", []),
                },
            ),
            NodeDefinition(
                "template_validate", "template_validate", "验证模板",
                ("template_resolve",), hard_gate=True,
            ),
        ),
    )


def resolve_template(
    center: Mapping[str, Any], environment: Mapping[str, Any],
) -> Path:
    candidates: list[Path] = []
    configured = str(center.get("template_directory") or "").strip()
    if configured:
        candidates.append(Path(configured).expanduser().resolve())
    for directory in gromacs_topology_search_dirs(dict(environment)):
        candidates.extend(sorted(path.resolve() for path in directory.glob("*.ff")))
    candidates = list(dict.fromkeys(candidates))
    protein_forcefield = str(center.get("protein_forcefield") or "")
    passing: list[Path] = []
    rejected: list[str] = []
    for candidate in candidates:
        reviewed = dict(center)
        reviewed["template_directory"] = str(candidate)
        blockers, _warnings = _template_assets(reviewed, protein_forcefield)
        if blockers:
            rejected.append(f"{candidate.name}: {'; '.join(blockers)}")
        else:
            passing.append(candidate)
    if not passing:
        detail = "；".join(rejected[:5]) or "未找到包含 heme RTP/specbond 的完整 .ff"
        raise WorkflowBlocked(
            "没有精确匹配的 heme 力场模板：" + detail,
            "选择经过审定、与蛋白力场同家族的完整 .ff 目录，或改用 MCPB.py。",
        )
    if len(passing) > 1:
        raise WorkflowBlocked(
            "检测到多个可用 heme 模板，不能静默选择：" + ", ".join(str(path) for path in passing),
            "在路线卡中明确选择一个完整 .ff 目录。",
        )
    return passing[0]


def _template_executors(
    *, center: Mapping[str, Any], environment: Mapping[str, Any], **_kwargs,
) -> Mapping[str, Callable]:
    def chemistry(context):
        checks = validate_confirmed_center(center)
        try:
            require_passing_checks(checks, "Heme chemistry review")
        except ValidationError as exc:
            raise WorkflowBlocked(str(exc), "确认 pH、氧化态、自旋多重度、配位数和轴向配体。") from exc
        output = context.project_root / "chemistry_review.json"
        write_validation_evidence(output, route=str(center["route"]), checks=checks)
        return ExecutionResult((output,), "化学状态已确认")

    def resolve(context):
        selected = resolve_template(center, environment)
        output = context.project_root / "resolved_template.json"
        output.write_text(
            json.dumps({"template_directory": str(selected)}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return ExecutionResult((output,), "精确模板已唯一确定", {"template_directory": str(selected)})

    def validate(context):
        resolved = json.loads(
            (context.project_root / "resolved_template.json").read_text(encoding="utf-8")
        )
        selected = Path(str(resolved["template_directory"]))
        reviewed = dict(center)
        reviewed["template_directory"] = str(selected)
        blockers, warnings = _template_assets(reviewed, str(center.get("protein_forcefield") or ""))
        checks = [{
            "id": "template_assets", "status": "PASS" if not blockers else "FAIL",
            "detail": "; ".join(blockers or ["RTP/specbond/force-field family verified"]),
        }]
        require_passing_checks(checks, "Heme template")
        evidence = context.project_root / "route_evidence.json"
        write_validation_evidence(
            evidence, route="forcefield-template", checks=checks,
            artifacts={"template_directory": str(selected), "warnings": warnings},
        )
        return ExecutionResult((evidence,), "heme 模板已验证", {"template_directory": str(selected)})

    return {
        "chemistry_review": chemistry,
        "template_resolve": resolve,
        "template_validate": validate,
    }


register_heme_route("forcefield-template", build_template_route_definition, _template_executors)

# Import after the template registration to avoid a circular dependency: the
# MCPB module consumes register_heme_route but does not own route orchestration.
from .heme_mcpb import build_mcpb_route_definition, mcpb_executors  # noqa: E402

register_heme_route("mcpb", build_mcpb_route_definition, mcpb_executors)

from .heme_qmmm import build_qmmm_route_definition, qmmm_executors  # noqa: E402

register_heme_route("qmmm", build_qmmm_route_definition, qmmm_executors)


def load_center_route_evidence(
    config: Mapping[str, Any], center_id: str,
) -> dict[str, Any]:
    path = heme_route_workspace(config, center_id) / "route_evidence.json"
    if not path.is_file():
        return {"status": "MISSING", "detail": "路线尚未完成", "path": str(path)}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "INVALID", "detail": str(exc), "path": str(path)}
    payload["path"] = str(path)
    return payload


def completed_mcpb_bundle(config: Mapping[str, Any]) -> dict[str, Any] | None:
    centers = config.get("heme", {}).get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    bundles: list[dict[str, Any]] = []
    for center_id, center in centers.items():
        if not isinstance(center, Mapping) or center.get("route") != "mcpb":
            continue
        evidence = load_center_route_evidence(config, str(center_id))
        artifacts = evidence.get("artifacts", {})
        if evidence.get("status") == "PASS" and isinstance(artifacts, Mapping):
            bundles.append({"center_id": str(center_id), **dict(artifacts)})
    if not bundles:
        return None
    if len(bundles) != 1:
        raise ValidationError("Automatic MCPB complete-system adoption requires one coherent bundle")
    return bundles[0]


def run_heme_routes(
    config: Mapping[str, Any],
    path: Path,
    atoms: list[AtomRecord],
    components: list[Component],
    environment: Mapping[str, Any],
    runner: CommandRunner,
    phase: str = "preflight",
) -> dict[str, Any]:
    if phase not in {"preflight", "post-system"}:
        raise ValueError(f"Unsupported heme route phase: {phase}")
    centers = config.get("heme", {}).get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    detected = {
        str(item["id"]): item
        for item in inspect_heme_centers(Path(path), atoms, components)
    }
    reports: list[dict[str, Any]] = []
    for center_id, raw in centers.items():
        if not isinstance(raw, Mapping):
            continue
        route = str(raw.get("route") or "unconfigured")
        if route in {"unconfigured", "exclude"}:
            continue
        registered = _ROUTES.get(route)
        if registered is None:
            raise WorkflowBlocked(
                f"Heme route executor is not registered: {route}",
                "安装包含该路线执行器的完整 AutoGMX 版本。",
            )
        center = {**dict(detected.get(str(center_id), {})), "id": str(center_id), **dict(raw)}
        center["protein_forcefield"] = str(config.get("forcefield", {}).get("protein") or "")
        simulation = config.get("simulation", {})
        center["_project_simulation"] = (
            dict(simulation) if isinstance(simulation, Mapping) else {}
        )
        route_inputs: list[Path] = []
        raw_template_directory = str(center.get("template_directory") or "").strip()
        template_directory = Path(raw_template_directory) if raw_template_directory else None
        if template_directory is not None and template_directory.is_dir():
            route_inputs.extend(
                path for path in sorted(template_directory.rglob("*")) if path.is_file()
            )
        qmmm = center.get("qmmm", {})
        qmmm = qmmm if isinstance(qmmm, Mapping) else {}
        for key in ("mcpb_bundle", "imported_topology", "imported_coordinates", "cp2k_input"):
            value = str(qmmm.get(key) or "").strip()
            if value:
                route_inputs.append(Path(value))
        project = config.get("project", {})
        project = project if isinstance(project, Mapping) else {}
        project_root = Path(str(project.get("output_directory") or "md_project")).expanduser().resolve()
        if route == "qmmm":
            route_inputs.extend((
                project_root / "02_topology" / "topol.top",
                project_root / "05_ions" / "ionized.gro",
            ))
        center["_route_input_fingerprints"] = file_fingerprints(route_inputs)
        definition_builder, executor_builder = registered
        workspace = heme_route_workspace(config, str(center_id))
        workspace.mkdir(parents=True, exist_ok=True)
        definition = definition_builder(center)
        executors = executor_builder(
            center=center, config=config, path=Path(path), atoms=atoms,
            components=components, environment=environment, runner=runner,
            workspace=workspace, phase=phase,
        )
        engine = WorkflowEngine(workspace, definition, executors)
        engine.initialize()
        engine.reconcile(capabilities=dict(environment))
        selected_nodes = None
        if route == "qmmm" and phase == "preflight":
            selected_nodes = ("chemistry_review", "qmmm_base")
        try:
            engine.run(selected_nodes)
        except WorkflowBlocked as exc:
            evidence = workspace / "route_evidence.json"
            raise WorkflowBlocked(
                f"{exc.detail}\nRoute workspace: {workspace}\n"
                f"Route evidence: {evidence}",
                exc.remediation,
            ) from exc
        reports.append({
            "center_id": str(center_id), "route": route,
            "workspace": str(workspace), "state": engine.store.read_state(),
            "evidence": load_center_route_evidence(config, str(center_id)),
        })
    return {"schema_version": 1, "phase": phase, "centers": reports}
