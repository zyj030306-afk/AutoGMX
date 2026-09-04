"""GROMACS–CP2K QM/MM preparation, smoke validation and continuation."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .checkpoint import output_fingerprints
from .config import checkpoint_interval_minutes, nsteps
from .errors import ValidationError
from .heme_validation import (
    require_passing_checks,
    validate_common_bundle,
    validate_confirmed_center,
    write_validation_evidence,
)
from .runner import CommandRunner
from .state_machine import ExecutionResult, NodeDefinition, WorkflowBlocked, WorkflowDefinition


LOG = logging.getLogger("autogmx.heme_qmmm")


@dataclass(frozen=True)
class QmmmBundle:
    root: Path
    topology: Path
    coordinates: Path
    index: Path
    mdp: Path
    tpr: Path
    custom_cp2k_input: Path | None
    evidence: Path


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(dict(payload), indent=2, ensure_ascii=False, default=str), encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def qmmm_node_definitions(
    dependency: str, production_params: Mapping[str, Any] | None = None,
) -> tuple[NodeDefinition, ...]:
    return (
        NodeDefinition("qmmm_base", "qmmm_base", "验证基础 MM 拓扑来源", (dependency,)),
        NodeDefinition(
            "qmmm_input", "qmmm_input", "生成 QM/MM 输入", ("qmmm_base",),
            params=dict(production_params or {}),
        ),
        NodeDefinition("qmmm_single_point", "qmmm_single_point", "QM/MM 单点测试", ("qmmm_input",)),
        NodeDefinition("qmmm_smoke", "qmmm_smoke", "QM/MM 10 步冒烟测试", ("qmmm_single_point",)),
    )


def build_qmmm_route_definition(center: Mapping[str, Any]) -> WorkflowDefinition:
    qmmm = center.get("qmmm", {})
    qmmm = qmmm if isinstance(qmmm, Mapping) else {}
    simulation = center.get("_project_simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    production_params = {
        "production_time_ns": qmmm.get(
            "production_time_ns", simulation.get("production_time_ns", 100),
        ),
        "timestep_fs": qmmm.get("timestep_fs", simulation.get("timestep_fs", 1.0)),
        "qm_group": qmmm.get("qm_group"),
        "qm_charge": qmmm.get("qm_charge"),
        "qm_multiplicity": qmmm.get("qm_multiplicity"),
        "qm_method": qmmm.get("qm_method"),
        "cp2k_input": qmmm.get("cp2k_input"),
        "base_topology_mode": qmmm.get("base_topology_mode"),
        "route_inputs": center.get("_route_input_fingerprints", []),
    }
    common = NodeDefinition(
        "chemistry_review", "chemistry_review", "化学状态确认", hard_gate=True,
        params={key: center.get(key) for key in (
            "heme_type", "oxidation_state", "spin_state", "multiplicity",
            "coordination_number", "confirmed_ph", "axial_ligands",
        )},
    )
    return WorkflowDefinition(
        id="heme_" + str(center["id"]), template_id="heme_qmmm",
        # Version 3 separates the 10-step capability smoke test from the real
        # user-duration production TPR.  This deliberately invalidates the
        # unsafe development bundle and binds inputs to the prepared system.
        template_version=3,
        nodes=(common, *qmmm_node_definitions(common.id, production_params)),
    )


def _base_paths(
    config: Mapping[str, Any], center: Mapping[str, Any], workspace: Path,
) -> tuple[Path | None, Path | None, dict[str, Any]]:
    qmmm = center.get("qmmm", {})
    qmmm = qmmm if isinstance(qmmm, Mapping) else {}
    mode = str(qmmm.get("base_topology_mode") or "forcefield-template")
    project = config.get("project", {})
    project = project if isinstance(project, Mapping) else {}
    root = Path(str(project.get("output_directory") or "md_project")).expanduser().resolve()
    if mode == "import":
        topology = Path(str(qmmm.get("imported_topology") or "")).expanduser()
        coordinates = Path(str(qmmm.get("imported_coordinates") or "")).expanduser()
        return topology, coordinates, {"mode": mode}
    if mode == "mcpb":
        raw_manifest = str(qmmm.get("mcpb_bundle") or "").strip()
        manifest = Path(raw_manifest).expanduser() if raw_manifest else None
        if manifest is None:
            project = config.get("project", {})
            project = project if isinstance(project, Mapping) else {}
            parameter_root = root / "parameterization"
            candidates = sorted(
                path for path in (parameter_root / "heme").glob("*/*/mcpb_bundle.json")
                if path.is_file() and path.parent.name == str(center.get("id") or "")
            )
            if len(candidates) > 1:
                raise WorkflowBlocked(
                    "Multiple completed MCPB bundles match this heme center",
                    "在 QM/MM 路线中明确选择要采用的 mcpb_bundle.json。",
                )
            manifest = candidates[0] if candidates else workspace / "mcpb_bundle.json"
        if manifest.is_file():
            try:
                payload = json.loads(manifest.read_text(encoding="utf-8"))["bundle"]
            except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
                raise WorkflowBlocked(
                    f"Invalid MCPB bundle manifest: {manifest}",
                    "选择由完成的 MCPB 路线生成且未被手工修改的 mcpb_bundle.json。",
                ) from exc
            return (
                Path(payload["gromacs_topology"]),
                Path(payload["gromacs_coordinates"]),
                {"mode": mode, "manifest": str(manifest)},
            )
        return None, None, {"mode": mode, "manifest": str(manifest)}
    return (
        root / "02_topology" / "topol.top",
        root / "05_ions" / "ionized.gro",
        {"mode": "forcefield-template"},
    )


def qmmm_complete_base_bundle(config: Mapping[str, Any]) -> dict[str, Any] | None:
    """Expose a reviewed complete imported/MCPB base to the project builder."""
    centers = config.get("heme", {}).get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    selected = [
        (str(center_id), center) for center_id, center in centers.items()
        if isinstance(center, Mapping) and center.get("route") == "qmmm"
    ]
    if not selected:
        return None
    if len(selected) != 1:
        raise ValidationError("Exactly one coherent QM/MM center is required")
    center_id, center = selected[0]
    qmmm = center.get("qmmm", {})
    qmmm = qmmm if isinstance(qmmm, Mapping) else {}
    mode = str(qmmm.get("base_topology_mode") or "forcefield-template")
    if mode == "forcefield-template":
        return None
    from .heme_runner import heme_route_workspace

    topology, coordinates, metadata = _base_paths(
        config, {"id": center_id, **dict(center)}, heme_route_workspace(config, center_id),
    )
    if topology is None or coordinates is None or not topology.is_file() or not coordinates.is_file():
        raise WorkflowBlocked(
            "QM/MM complete base topology or coordinates are missing",
            "选择已完成的 MCPB 清单，或导入相互匹配的完整 .top/.gro。",
        )
    return {
        "center_id": center_id,
        "gromacs_topology": str(topology),
        "gromacs_coordinates": str(coordinates),
        "complete_topology_source": "mcpb" if mode == "mcpb" else "reviewed-import",
        **metadata,
    }


def _prepared_system_paths(
    config: Mapping[str, Any], center: Mapping[str, Any], workspace: Path,
) -> tuple[Path | None, Path | None, dict[str, Any]]:
    """Prefer the boxed/solvated/ionized project produced from the reviewed base."""
    project = config.get("project", {})
    project = project if isinstance(project, Mapping) else {}
    root = Path(str(project.get("output_directory") or "md_project")).expanduser().resolve()
    topology = root / "02_topology" / "topol.top"
    coordinates = root / "05_ions" / "ionized.gro"
    if topology.is_file() and coordinates.is_file():
        return topology, coordinates, {"mode": "prepared-project-system"}
    # Standalone integrations/tests can deliberately supply an already complete
    # reviewed pair without invoking AutoGMX's system builder.
    return _base_paths(config, center, workspace)


def _parse_axial_labels(center: Mapping[str, Any]) -> set[tuple[str, int, str]]:
    result: set[tuple[str, int, str]] = set()
    for label in center.get("axial_ligands", []):
        match = re.search(r"(?:^|:)([A-Za-z0-9]+)(-?\d+):([A-Za-z0-9]+)$", str(label))
        if match:
            result.add((match.group(1).upper(), int(match.group(2)), match.group(3).upper()))
    return result


def _write_qm_index(center: Mapping[str, Any], coordinates: Path, output: Path) -> tuple[str, int]:
    lines = coordinates.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        atom_count = int(lines[1].strip())
    except (IndexError, ValueError) as exc:
        raise ValidationError(f"Invalid GRO coordinates: {coordinates}") from exc
    axial = _parse_axial_labels(center)
    selected: list[int] = []
    for line in lines[2:2 + atom_count]:
        try:
            resid = int(line[0:5])
            resname = line[5:10].strip().upper()
            atom_name = line[10:15].strip().upper()
            atom_number = int(line[15:20])
        except ValueError:
            continue
        if resname in {"HEM", "HEME", "HEC"} or (resname, resid, atom_name) in axial:
            selected.append(atom_number)
    if not selected:
        raise WorkflowBlocked(
            "No heme atoms could be mapped into the prepared GRO file",
            "导入与当前拓扑匹配的 index 组，或检查 heme 残基/原子命名。",
        )
    group = "AUTOGMX_HEME_QM"
    rows = ["[ " + group + " ]"]
    rows.extend(" ".join(map(str, selected[index:index + 15])) for index in range(0, len(selected), 15))
    output.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return group, len(selected)


def _validate_custom_cp2k(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"(?im)^\s*@INCLUDE\b", text):
        raise ValidationError("Incremental @INCLUDE is not allowed in GROMACS CP2K input")
    required = ("RUN_TYPE", "ENERGY_FORCE", "CHARGE", "MULTIPLICITY", "COORD_FILE_NAME")
    missing = [item for item in required if item not in text.upper()]
    if missing:
        raise ValidationError("Custom CP2K input is missing: " + ", ".join(missing))


def _write_mdp(
    center: Mapping[str, Any], group: str, output: Path, *, nsteps: int,
    timestep_fs: float = 1.0,
) -> tuple[Path, Path | None]:
    qmmm = center.get("qmmm", {})
    qmmm = qmmm if isinstance(qmmm, Mapping) else {}
    method = str(qmmm.get("qm_method") or "PBE").upper()
    if method not in {"PBE", "BLYP", "INPUT"}:
        raise ValidationError(f"Unsupported GROMACS CP2K QM method: {method}")
    custom = None
    if method == "INPUT":
        custom = Path(str(qmmm.get("cp2k_input") or "")).expanduser()
        if not custom.is_file():
            raise WorkflowBlocked(
                "Custom CP2K INPUT mode requires an input file",
                "选择包含 ENERGY_FORCE、CHARGE、MULTIPLICITY 和坐标指令的 CP2K 输入。",
            )
        _validate_custom_cp2k(custom)
    dt_fs = float(timestep_fs)
    if not math.isfinite(dt_fs) or not 0.1 <= dt_fs <= 2.0:
        raise ValidationError("QM/MM timestep must be finite and between 0.1 and 2.0 fs")
    options = {
        "integrator": "md", "dt": f"{dt_fs / 1000.0:g}", "nsteps": str(int(nsteps)),
        "cutoff-scheme": "Verlet", "nstlist": "10", "rlist": "1.0",
        "coulombtype": "PME", "rcoulomb": "1.0", "vdwtype": "Cut-off", "rvdw": "1.0",
        "tcoupl": "no", "pcoupl": "no", "constraints": "none", "pbc": "xyz",
        "gen-vel": "yes", "gen-temp": "300", "gen-seed": "-1",
        "qmmm-cp2k-active": "yes", "qmmm-cp2k-qmgroup": group,
        "qmmm-cp2k-qmmethod": method,
        "qmmm-cp2k-qmcharge": str(int(qmmm.get("qm_charge") or 0)),
        "qmmm-cp2k-qmmultiplicity": str(int(qmmm.get("qm_multiplicity") or center.get("multiplicity") or 1)),
    }
    output.write_text(
        "\n".join(f"{key} = {value}" for key, value in options.items()) + "\n",
        encoding="utf-8",
    )
    return output, custom


def _production_settings(
    config: Mapping[str, Any], center: Mapping[str, Any],
) -> tuple[Any, float, int]:
    """Return the persisted QM/MM duration, time step and exact step count.

    The common production duration remains the single user-facing duration.
    A route-specific timestep is allowed because QM/MM commonly needs a more
    conservative step than classical MD; otherwise the project's chosen step
    is used.  ``nsteps`` performs the same exact unit/divisibility validation
    as the ordinary production workflow.
    """
    simulation = config.get("simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    qmmm = center.get("qmmm", {})
    qmmm = qmmm if isinstance(qmmm, Mapping) else {}
    duration = qmmm.get("production_time_ns", simulation.get("production_time_ns", 100))
    timestep_fs = float(qmmm.get("timestep_fs", simulation.get("timestep_fs", 1.0)))
    return duration, timestep_fs, nsteps(duration, timestep_fs, default_unit="ns")


def _grompp(
    runner: CommandRunner, gmx: str, mdp: Path, coordinates: Path, topology: Path,
    index: Path, tpr: Path, custom: Path | None,
) -> None:
    command = [gmx, "grompp", "-f", str(mdp), "-c", str(coordinates), "-p", str(topology),
               "-n", str(index), "-o", str(tpr)]
    inputs = [mdp, coordinates, topology, index]
    if custom is not None:
        command.extend(["-qmi", str(custom)])
        inputs.append(custom)
    runner.run(command, cwd=tpr.parent, required_inputs=inputs, expected_outputs=[tpr])


def _check_qmmm_log(log: Path, output_coordinates: Path) -> list[dict[str, Any]]:
    text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    finite = not re.search(r"(?i)(?:\bnan\b|\binf\b|fatal error)", text)
    quantum = bool(re.search(r"(?i)(?:Quantum En\.|CP2K)", text))
    return [
        {"id": "qmmm_log_finite", "status": "PASS" if finite else "FAIL", "detail": str(log)},
        {"id": "quantum_energy", "status": "PASS" if quantum else "FAIL", "detail": "Quantum En./CP2K marker"},
        {"id": "output_coordinates", "status": "PASS" if output_coordinates.is_file() else "FAIL",
         "detail": str(output_coordinates)},
    ]


def qmmm_executors(
    *, center: Mapping[str, Any], config: Mapping[str, Any], environment: Mapping[str, Any],
    runner: CommandRunner, workspace: Path, phase: str, **_kwargs,
) -> Mapping[str, Callable]:
    capability = environment.get("gromacs_capabilities", {})
    capability = capability if isinstance(capability, Mapping) else {}
    gmx = str(environment.get("gromacs_executable") or config.get("hardware", {}).get("gmx_executable") or "gmx")

    def chemistry(context):
        checks = validate_confirmed_center(center)
        try:
            require_passing_checks(checks, "Heme QM/MM chemistry")
        except ValidationError as exc:
            raise WorkflowBlocked(str(exc), "确认 pH、氧化态、自旋多重度和轴向配体。") from exc
        evidence = context.project_root / "chemistry_review.json"
        write_validation_evidence(evidence, route="qmmm", checks=checks)
        return ExecutionResult((evidence,), "化学状态已确认")

    def base(context):
        topology, coordinates, metadata = _base_paths(config, center, workspace)
        qmmm = center.get("qmmm", {})
        mode = str((qmmm if isinstance(qmmm, Mapping) else {}).get("base_topology_mode") or "forcefield-template")
        if mode == "forcefield-template":
            from .heme_runner import resolve_template
            selected = resolve_template(center, environment)
            metadata["template_directory"] = str(selected)
            status = "READY_FOR_SYSTEM_BUILD"
        elif topology is None or coordinates is None or not topology.is_file() or not coordinates.is_file():
            raise WorkflowBlocked(
                "QM/MM base MM topology is not available",
                "先完成 MCPB.py 全体系，或导入审定的完整 .top/.gro。",
            )
        else:
            validation = validate_common_bundle(topology, coordinates, center)
            require_passing_checks(validation["checks"], "QM/MM base topology")
            status = "PASS"
        plan = context.project_root / "qmmm_base_plan.json"
        _atomic_json(plan, {
            "status": status, "topology": str(topology) if topology else None,
            "coordinates": str(coordinates) if coordinates else None, **metadata,
        })
        route_evidence = context.project_root / "route_evidence.json"
        _atomic_json(route_evidence, {
            "schema_version": 1, "route": "qmmm", "status": status,
            "detail": "基础拓扑来源已确认；完整体系构建后执行 CP2K 冒烟测试",
            "artifacts": {**metadata, "topology": str(topology) if topology else None,
                          "coordinates": str(coordinates) if coordinates else None},
        })
        return ExecutionResult((plan, route_evidence), "QM/MM 基础拓扑来源已确认")

    def inputs(context):
        if phase != "post-system":
            raise WorkflowBlocked(
                "QM/MM system input waits for the complete solvated base system",
                "继续项目准备；体系构建完成后 AutoGMX 会自动进入 post-system 阶段。",
            )
        if capability.get("qmmm_cp2k") is False:
            raise WorkflowBlocked(
                "The selected GROMACS build explicitly disables CP2K QM/MM",
                "选择已链接 CP2K 8.1+ 的 GROMACS；不要替换当前普通 MD 运行时。",
            )
        topology, coordinates, prepared_metadata = _prepared_system_paths(
            config, center, workspace,
        )
        if topology is None or coordinates is None or not topology.is_file() or not coordinates.is_file():
            raise WorkflowBlocked(
                "Prepared QM/MM base topology or coordinates are missing",
                "先完成 AutoGMX 体系构建，或检查导入的完整 .top/.gro。",
            )
        validation = validate_common_bundle(topology, coordinates, center)
        require_passing_checks(validation["checks"], "QM/MM prepared base")
        qmmm_dir = context.project_root / "qmmm"
        qmmm_dir.mkdir(exist_ok=True)
        index = qmmm_dir / "qmmm.ndx"
        group, atom_count = _write_qm_index(center, coordinates, index)
        single_mdp, custom = _write_mdp(
            center, group, qmmm_dir / "single_point.mdp", nsteps=0, timestep_fs=1.0,
        )
        smoke_mdp, _custom = _write_mdp(
            center, group, qmmm_dir / "smoke.mdp", nsteps=10, timestep_fs=1.0,
        )
        duration, production_dt_fs, production_steps = _production_settings(config, center)
        production_mdp, _production_custom = _write_mdp(
            center, group, qmmm_dir / "production.mdp",
            nsteps=production_steps, timestep_fs=production_dt_fs,
        )
        single_tpr = qmmm_dir / "single_point.tpr"
        smoke_tpr = qmmm_dir / "smoke.tpr"
        production_tpr = qmmm_dir / "production.tpr"
        _grompp(runner, gmx, single_mdp, coordinates, topology, index, single_tpr, custom)
        _grompp(runner, gmx, smoke_mdp, coordinates, topology, index, smoke_tpr, custom)
        _grompp(
            runner, gmx, production_mdp, coordinates, topology, index,
            production_tpr, custom,
        )
        manifest = _atomic_json(qmmm_dir / "input_manifest.json", {
            "topology": str(topology), "coordinates": str(coordinates),
            "index": str(index), "single_tpr": str(single_tpr), "smoke_tpr": str(smoke_tpr),
            "smoke_mdp": str(smoke_mdp), "custom_cp2k_input": str(custom) if custom else None,
            "production_mdp": str(production_mdp), "production_tpr": str(production_tpr),
            "production_duration": str(duration), "production_timestep_fs": production_dt_fs,
            "production_nsteps": production_steps, "qm_atom_count": atom_count,
            "coordinate_source": prepared_metadata,
        })
        return ExecutionResult(
            (
                index, single_mdp, smoke_mdp, production_mdp,
                single_tpr, smoke_tpr, production_tpr, manifest,
            ),
            f"QM/MM 输入已生成；QM 原子 {atom_count}；正式计算 {production_steps:,} 步",
        )

    def single_point(context):
        qmmm_dir = context.project_root / "qmmm"
        runner.run(
            [gmx, "mdrun", "-s", str(qmmm_dir / "single_point.tpr"),
             "-deffnm", "single_point", "-nsteps", "0"],
            cwd=qmmm_dir, required_inputs=[qmmm_dir / "single_point.tpr"],
            expected_outputs=[qmmm_dir / "single_point.gro", qmmm_dir / "single_point.log"],
        )
        checks = _check_qmmm_log(qmmm_dir / "single_point.log", qmmm_dir / "single_point.gro")
        require_passing_checks(checks, "QM/MM single point")
        evidence = context.project_root / "qmmm_single_point.json"
        write_validation_evidence(evidence, route="qmmm", checks=checks)
        return ExecutionResult((evidence,), "QM/MM 单点能量与力已验证")

    def smoke(context):
        qmmm_dir = context.project_root / "qmmm"
        runner.run(
            [gmx, "mdrun", "-s", str(qmmm_dir / "smoke.tpr"),
             "-deffnm", "smoke", "-nsteps", "10"],
            cwd=qmmm_dir, required_inputs=[qmmm_dir / "smoke.tpr"],
            expected_outputs=[qmmm_dir / "smoke.gro", qmmm_dir / "smoke.log"],
        )
        checks = _check_qmmm_log(qmmm_dir / "smoke.log", qmmm_dir / "smoke.gro")
        require_passing_checks(checks, "QM/MM smoke test")
        input_manifest = json.loads((qmmm_dir / "input_manifest.json").read_text(encoding="utf-8"))
        topology = Path(input_manifest["topology"])
        coordinates = Path(input_manifest["coordinates"])
        evidence = context.project_root / "route_evidence.json"
        write_validation_evidence(
            evidence, route="qmmm", checks=checks, artifacts={
                "topology": str(topology), "coordinates": str(coordinates),
                "index": input_manifest["index"],
                "smoke_tpr": input_manifest["smoke_tpr"],
                "production_tpr": input_manifest["production_tpr"],
                "production_nsteps": input_manifest["production_nsteps"],
                "production_timestep_fs": input_manifest["production_timestep_fs"],
                "custom_cp2k_input": input_manifest["custom_cp2k_input"],
                "capability_basis": "explicit-version-field" if capability.get("qmmm_cp2k") is True else "smoke-test",
            },
        )
        bundle = QmmmBundle(
            root=qmmm_dir, topology=topology, coordinates=coordinates,
            index=Path(input_manifest["index"]),
            mdp=Path(input_manifest["production_mdp"]),
            tpr=Path(input_manifest["production_tpr"]),
            custom_cp2k_input=(
                Path(input_manifest["custom_cp2k_input"])
                if input_manifest["custom_cp2k_input"] else None
            ), evidence=evidence,
        )
        manifest = _atomic_json(context.project_root / "qmmm_bundle.json", {
            "bundle": {key: str(value) if value is not None else None for key, value in asdict(bundle).items()},
            "fingerprints": output_fingerprints([
                bundle.topology, bundle.coordinates, bundle.index, bundle.mdp, bundle.tpr, bundle.evidence,
            ]),
        })
        return ExecutionResult((evidence, manifest), "QM/MM 冒烟测试已通过")

    return {
        "chemistry_review": chemistry,
        "qmmm_base": base,
        "qmmm_input": inputs,
        "qmmm_single_point": single_point,
        "qmmm_smoke": smoke,
    }


def load_qmmm_bundle(config: Mapping[str, Any]) -> QmmmBundle:
    from .heme_runner import heme_route_workspace

    centers = config.get("heme", {}).get("centers", {})
    selected = [
        str(center_id) for center_id, center in centers.items()
        if isinstance(center, Mapping) and center.get("route") == "qmmm"
    ] if isinstance(centers, Mapping) else []
    if len(selected) != 1:
        raise ValidationError("Exactly one coherent QM/MM center is required")
    manifest = heme_route_workspace(config, selected[0]) / "qmmm_bundle.json"
    if not manifest.is_file():
        raise WorkflowBlocked(
            "Prepared QM/MM production bundle is missing",
            "先运行 prepare/heme post-system，完成基础体系、单点与 10 步冒烟测试。",
        )
    payload = json.loads(manifest.read_text(encoding="utf-8"))["bundle"]
    bundle = QmmmBundle(**{
        key: Path(value) if value is not None else None for key, value in payload.items()
    })
    center = centers[selected[0]]
    expected_duration, expected_dt_fs, expected_steps = _production_settings(config, center)
    text = bundle.mdp.read_text(encoding="utf-8", errors="replace") if bundle.mdp.is_file() else ""
    step_match = re.search(r"(?im)^\s*nsteps\s*=\s*(\d+)", text)
    dt_match = re.search(r"(?im)^\s*dt\s*=\s*([0-9.eE+-]+)", text)
    actual_steps = int(step_match.group(1)) if step_match else None
    actual_dt_fs = float(dt_match.group(1)) * 1000.0 if dt_match else None
    if (
        bundle.tpr.name == "smoke.tpr"
        or actual_steps != expected_steps
        or actual_dt_fs is None
        or not math.isclose(actual_dt_fs, expected_dt_fs, rel_tol=0.0, abs_tol=1e-9)
    ):
        raise WorkflowBlocked(
            "Prepared QM/MM production input does not match the saved duration/timestep "
            f"(expected {expected_duration}, {expected_dt_fs:g} fs, {expected_steps} steps; "
            f"found {actual_dt_fs} fs, {actual_steps} steps)",
            "重新运行 prepare 或 heme --phase post-system；只会重建失效的 QM/MM 输入节点。",
        )
    return bundle


def run_qmmm_bundle(
    bundle: QmmmBundle, runner: CommandRunner, gmx: str,
    config: Mapping[str, Any], resume: bool = True,
) -> dict[str, Any]:
    if bundle.tpr.name == "smoke.tpr" or bundle.mdp.name == "smoke.mdp":
        raise WorkflowBlocked(
            "Legacy QM/MM bundle points production at the 10-step smoke test",
            "重新运行 heme post-system 准备；新版会生成独立 production.mdp/production.tpr。",
        )
    production = bundle.root / "production"
    production.mkdir(exist_ok=True)
    checkpoint = production / "qmmm.cpt"
    checkpoint_minutes = checkpoint_interval_minutes(config)
    command = [
        str(gmx), "mdrun", "-s", str(bundle.tpr),
        "-deffnm", "qmmm", "-cpt", str(checkpoint_minutes),
    ]
    LOG.info(
        "自动检查点：每 %d 分钟；文件：%s",
        checkpoint_minutes, checkpoint,
    )
    if resume and checkpoint.is_file():
        command.extend(["-cpi", str(checkpoint), "-append"])
    runner.run(
        command, cwd=production, required_inputs=[bundle.tpr],
        expected_outputs=[production / "qmmm.gro", production / "qmmm.edr"],
    )
    mdp_text = bundle.mdp.read_text(encoding="utf-8", errors="replace")
    step_match = re.search(r"(?im)^\s*nsteps\s*=\s*(\d+)", mdp_text)
    dt_match = re.search(r"(?im)^\s*dt\s*=\s*([0-9.eE+-]+)", mdp_text)
    return {
        "stage": "qmmm", "coordinates": str(production / "qmmm.gro"),
        "energy": str(production / "qmmm.edr"), "checkpoint": str(checkpoint),
        "checkpoint_interval_minutes": checkpoint_minutes,
        "production_nsteps": int(step_match.group(1)) if step_match else None,
        "timestep_ps": float(dt_match.group(1)) if dt_match else None,
    }


def prepare_qmmm_bundle(
    config: Mapping[str, Any], center: Mapping[str, Any], base_topology: Path | None,
    base_coordinates: Path | None, runner: CommandRunner, output_dir: Path,
) -> QmmmBundle:
    """Standalone preparation entry for tests and reviewed external integrations."""
    if base_topology is None or base_coordinates is None:
        raise WorkflowBlocked(
            "QM/MM requires a verified base MM topology",
            "选择模板、MCPB.py 全体系或审定导入的 .top/.gro。",
        )
    local_center = dict(center)
    qmmm = dict(local_center.get("qmmm", {}))
    qmmm.update({
        "base_topology_mode": "import", "imported_topology": str(base_topology),
        "imported_coordinates": str(base_coordinates),
    })
    local_center["qmmm"] = qmmm
    local_config = dict(config)
    local_config["heme"] = {"enabled": True, "centers": {str(center["id"]): local_center}}
    local_config.setdefault("project", {})["_parameterization_output_directory_override"] = str(output_dir.parent)
    from .heme_runner import register_heme_route, run_heme_routes

    register_heme_route("qmmm", build_qmmm_route_definition, qmmm_executors)
    environment = {
        "gromacs_executable": str(local_config.get("hardware", {}).get("gmx_executable") or "gmx"),
        "gromacs_capabilities": {"qmmm_cp2k": None},
        "optional_tools": {},
    }
    input_path = Path(str(local_config["project"]["input_structure"]))
    run_heme_routes(local_config, input_path, [], [], environment, runner, phase="preflight")
    run_heme_routes(local_config, input_path, [], [], environment, runner, phase="post-system")
    return load_qmmm_bundle(local_config)
