"""Resumable MCPB.py bonded-model route for reviewed heme centers."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import wsl_backend
from .components import AtomRecord, Component
from .errors import ValidationError
from .heme_validation import (
    require_passing_checks,
    validate_common_bundle,
    validate_confirmed_center,
    write_validation_evidence,
)
from .runner import CommandRunner
from .state_machine import ExecutionResult, NodeDefinition, WorkflowBlocked, WorkflowDefinition


@dataclass(frozen=True)
class McpbBundle:
    prmtop: Path
    inpcrd: Path
    gromacs_topology: Path
    gromacs_coordinates: Path
    evidence: Path


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(dict(payload), indent=2, ensure_ascii=False, default=str), encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def _tool(
    name: str, environment: Mapping[str, Any], config: Mapping[str, Any],
    workspace: Path, arguments: Sequence[str],
) -> list[str]:
    optional = environment.get("optional_tools", {})
    optional = optional if isinstance(optional, Mapping) else {}
    located = str(optional.get(name) or shutil.which(name) or name)
    if located.startswith("wsl:"):
        settings = wsl_backend.wsl_settings_from_config(config)
        converted: list[str] = []
        for argument in arguments:
            candidate = Path(str(argument))
            converted.append(
                wsl_backend.windows_to_wsl_path(candidate, distribution=settings.distribution)
                if candidate.is_absolute() else str(argument)
            )
        return wsl_backend.build_wsl_command(
            [name, *converted], settings,
            cwd_wsl=wsl_backend.windows_to_wsl_path(
                workspace, distribution=settings.distribution,
            ),
        )
    return [located, *map(str, arguments)]


def _find_one(root: Path, patterns: Sequence[str], label: str) -> Path:
    matches: list[Path] = []
    for pattern in patterns:
        matches.extend(path for path in root.rglob(pattern) if path.is_file() and path.stat().st_size > 0)
    matches = sorted(set(matches), key=lambda path: (path.stat().st_mtime_ns, str(path)))
    if not matches:
        raise ValidationError(f"MCPB.py did not produce {label} in {root}")
    return matches[-1]


def _write_center_model(
    center: Mapping[str, Any], atoms: list[AtomRecord], component: Component, output: Path,
) -> Path:
    component_indices = set(component.atom_indices)
    axial_labels = set(map(str, center.get("axial_ligands", [])))
    axial_residues = {
        (str(item.get("chain")), str(item.get("resname")), int(item.get("resid")))
        for item in center.get("axial_candidates", [])
        if str(item.get("label")) in axial_labels
    }
    selected = [
        atom for atom in atoms
        if atom.source_index in component_indices
        or (atom.chain, atom.resname, atom.resid) in axial_residues
    ]
    if not selected:
        raise ValidationError("MCPB.py center model contains no atoms")
    output.write_text(
        "\n".join(atom.raw for atom in selected if atom.raw) + "\nEND\n", encoding="utf-8",
    )
    return output


def _write_mcpb_input(center: Mapping[str, Any], model: Path, output: Path) -> Path:
    iron_serial = int((center.get("iron") or {}).get("serial") or 0)
    if iron_serial <= 0:
        raise ValidationError("MCPB.py requires the confirmed Fe atom serial")
    mcpb = center.get("mcpb", {})
    mcpb = mcpb if isinstance(mcpb, Mapping) else {}
    output.write_text(
        "original_pdb " + model.name + "\n"
        + f"group_name HEM_{center['id']}\n"
        + f"ion_ids {iron_serial}\n"
        + "software_version g16\n"
        + "force_field ff14SB\n"
        + "cut_off 2.8\n"
        + f"large_opt 1\n",
        encoding="utf-8",
    )
    _atomic_json(output.with_suffix(".chemistry.json"), {
        "center_id": center["id"],
        "oxidation_state": center.get("oxidation_state"),
        "spin_state": center.get("spin_state"),
        "multiplicity": center.get("multiplicity"),
        "confirmed_ph": center.get("confirmed_ph"),
        "method": mcpb.get("method"),
        "basis": mcpb.get("basis"),
    })
    return output


def _gaussian_charge_multiplicity(path: Path) -> tuple[int, int] | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(-?\d+)\s+(\d+)\s*", line)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


def _required_qm_outputs(path: Path) -> tuple[Path, ...]:
    outputs = [path.with_suffix(".log")]
    if path.stem.lower() in {"small_opt", "small_fc"}:
        outputs.append(path.with_suffix(".fchk"))
    return tuple(outputs)


def _gaussian_checkpoint(path: Path) -> Path:
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"(?im)^\s*%chk\s*=\s*(.+?)\s*$", text)
    if not match:
        return path.with_suffix(".chk")
    candidate = Path(match.group(1).strip().strip('"'))
    return candidate if candidate.is_absolute() else path.parent / candidate


def _formchk_executable(
    gaussian_executable: str, environment: Mapping[str, Any],
) -> str | None:
    optional = environment.get("optional_tools", {})
    optional = optional if isinstance(optional, Mapping) else {}
    configured = str(optional.get("formchk") or "").strip()
    if configured:
        return configured
    parent = Path(gaussian_executable).expanduser().parent
    for name in ("formchk.exe", "formchk"):
        candidate = parent / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("formchk")


def _validate_qm_artifacts(inputs: Sequence[Path]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for input_path in inputs:
        log = input_path.with_suffix(".log")
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        normal = "Normal termination" in text
        checks.append({
            "id": f"{input_path.stem}_normal_termination",
            "status": "PASS" if normal else "FAIL", "detail": str(log),
        })
        requested = _gaussian_charge_multiplicity(input_path)
        reported = re.search(
            r"(?i)Charge\s*=\s*(-?\d+)\s+Multiplicity\s*=\s*(\d+)", text,
        )
        charge_ok = requested is not None and reported is not None and requested == (
            int(reported.group(1)), int(reported.group(2)),
        )
        checks.append({
            "id": f"{input_path.stem}_charge_multiplicity",
            "status": "PASS" if charge_ok else "FAIL",
            "detail": f"input={requested}; output={reported.groups() if reported else None}",
        })
        fchk = input_path.with_suffix(".fchk")
        if fchk in _required_qm_outputs(input_path):
            fchk_text = fchk.read_text(encoding="utf-8", errors="replace") if fchk.is_file() else ""
            marker = (
                "Cartesian Force Constants" if input_path.stem.lower() == "small_fc"
                else "Current cartesian coordinates"
            )
            checks.append({
                "id": f"{input_path.stem}_formatted_checkpoint",
                "status": "PASS" if marker.lower() in fchk_text.lower() else "FAIL",
                "detail": f"{fchk}; required marker={marker}",
            })
    return checks


def mcpb_node_definitions(dependency: str) -> tuple[NodeDefinition, ...]:
    return (
        NodeDefinition("mcpb_model", "mcpb_model", "建立金属中心模型", (dependency,)),
        NodeDefinition("mcpb_step1", "mcpb_step1", "MCPB step 1", ("mcpb_model",)),
        NodeDefinition("mcpb_step2", "mcpb_step2", "生成 QM 输入", ("mcpb_step1",)),
        NodeDefinition("mcpb_qm", "mcpb_qm", "QM 几何/Hessian/电荷", ("mcpb_step2",)),
        NodeDefinition("mcpb_step3", "mcpb_step3", "生成金属参数", ("mcpb_qm",)),
        NodeDefinition("mcpb_step4", "mcpb_step4", "生成 Amber 全体系", ("mcpb_step3",)),
        NodeDefinition("mcpb_convert", "mcpb_convert", "转换完整 GROMACS 体系", ("mcpb_step4",)),
        NodeDefinition("mcpb_validate", "mcpb_validate", "MCPB 科学校验", ("mcpb_convert",)),
    )


def build_mcpb_route_definition(center: Mapping[str, Any]) -> WorkflowDefinition:
    common = NodeDefinition(
        "chemistry_review", "chemistry_review", "化学状态确认", hard_gate=True,
        params={key: center.get(key) for key in (
            "heme_type", "oxidation_state", "spin_state", "multiplicity",
            "coordination_number", "confirmed_ph", "axial_ligands",
        )},
    )
    return WorkflowDefinition(
        id="heme_" + str(center["id"]), template_id="heme_mcpb",
        template_version=2, nodes=(common, *mcpb_node_definitions(common.id)),
    )


def mcpb_executors(
    *, center: Mapping[str, Any], config: Mapping[str, Any], atoms: list[AtomRecord],
    components: list[Component], environment: Mapping[str, Any], runner: CommandRunner,
    workspace: Path, path: Path, **_kwargs,
) -> Mapping[str, Callable]:
    component = next(
        (item for item in components if item.id == str(center.get("component_id") or center["id"])),
        None,
    )
    model = workspace / "center_model.pdb"
    system_input = workspace / "system_input.pdb"
    mcpb_input = workspace / "heme_mcpb.in"

    def chemistry(context):
        checks = validate_confirmed_center(center)
        try:
            require_passing_checks(checks, "Heme MCPB chemistry")
        except ValidationError as exc:
            raise WorkflowBlocked(str(exc), "确认 pH、氧化态、自旋多重度和轴向配体。") from exc
        evidence = context.project_root / "chemistry_review.json"
        write_validation_evidence(evidence, route="mcpb", checks=checks)
        return ExecutionResult((evidence,), "化学状态已确认")

    def model_node(context):
        if component is None:
            raise WorkflowBlocked(
                f"Cannot find heme component {center.get('component_id') or center['id']}",
                "重新识别输入结构并确认 heme 组分。",
            )
        _write_center_model(center, atoms, component, model)
        shutil.copy2(Path(path), system_input)
        _write_mcpb_input(center, system_input, mcpb_input)
        return ExecutionResult(
            (model, system_input, mcpb_input), "MCPB 中心审计模型与完整体系输入已生成",
        )

    def run_stage(
        stage: str, context, patterns: Sequence[str],
        additional_inputs: Sequence[Path] = (),
    ):
        command = _tool("MCPB.py", environment, config, workspace, ["-i", mcpb_input.name, "-s", stage])
        runner.run(
            command, cwd=workspace,
            required_inputs=[mcpb_input, model, *additional_inputs],
        )
        outputs = []
        for pattern in patterns:
            outputs.extend(path for path in workspace.rglob(pattern) if path.is_file() and path.stat().st_size > 0)
        marker = context.project_root / f"mcpb_step_{stage}.json"
        _atomic_json(marker, {"stage": stage, "outputs": [str(path) for path in sorted(set(outputs))]})
        return ExecutionResult((marker, *sorted(set(outputs))), f"MCPB step {stage} 完成")

    def step1(context):
        return run_stage("1", context, ("*.mol2", "*.pdb", "*.fingerprint"))

    def step2(context):
        result = run_stage("2", context, ("*.com", "*.gjf", "*.inp"))
        qm_inputs = [path for path in result.outputs if path.suffix.lower() in {".com", ".gjf"}]
        if not qm_inputs:
            raise ValidationError("MCPB.py step 2 produced no Gaussian QM input")
        return result

    def qm(context):
        inputs = sorted([*workspace.rglob("*.com"), *workspace.rglob("*.gjf")])
        if not inputs:
            raise ValidationError("MCPB.py QM input files are missing")
        mcpb = center.get("mcpb", {})
        mcpb = mcpb if isinstance(mcpb, Mapping) else {}
        engine = str(mcpb.get("qm_engine") or "manual").lower()
        expected = [output for path in inputs for output in _required_qm_outputs(path)]
        if engine == "manual":
            missing = [path for path in expected if not path.is_file()]
            if missing:
                jobs = context.project_root / "QM_JOBS.json"
                _atomic_json(jobs, {
                    "engine": "manual",
                    "inputs": [str(path) for path in inputs],
                    "expected_outputs": [str(path) for path in expected],
                    "multiplicity": center.get("multiplicity"),
                })
                raise WorkflowBlocked(
                    "MCPB.py QM inputs are ready; reviewed QM outputs are required",
                    f"运行 {jobs} 中列出的任务，把对应 .log 放回原目录后点击继续。",
                )
        elif engine == "gaussian":
            executable = str(mcpb.get("qm_executable") or "").strip()
            if not executable or not Path(executable).expanduser().is_file():
                raise WorkflowBlocked(
                    "Configured Gaussian executable is missing",
                    "选择已授权的 Gaussian 可执行文件，或切换为手动 QM 导入。",
                )
            timeout = float(mcpb.get("qm_timeout_seconds") or 86400)
            for input_path in inputs:
                output_log = input_path.with_suffix(".log")
                if output_log.is_file() and "Normal termination" in output_log.read_text(
                    encoding="utf-8", errors="replace",
                ):
                    continue
                result = runner.run(
                    [executable], cwd=input_path.parent,
                    stdin=input_path.read_text(encoding="utf-8", errors="replace"),
                    required_inputs=[input_path], timeout=timeout, allow_failure=True,
                )
                temporary = output_log.with_suffix(output_log.suffix + ".tmp")
                temporary.write_text(result.stdout + result.stderr, encoding="utf-8")
                os.replace(temporary, output_log)
                if result.returncode != 0:
                    raise ValidationError(f"Gaussian failed for {input_path.name}")
                if input_path.with_suffix(".fchk") in _required_qm_outputs(input_path):
                    checkpoint = _gaussian_checkpoint(input_path)
                    formatted = input_path.with_suffix(".fchk")
                    if not checkpoint.is_file():
                        raise WorkflowBlocked(
                            f"Gaussian checkpoint is missing for {input_path.name}",
                            "检查 Gaussian 输入中的 %chk 路径和写入权限；保留日志后继续。",
                        )
                    formchk = _formchk_executable(executable, environment)
                    if not formchk:
                        raise WorkflowBlocked(
                            "Gaussian formchk is required for MCPB Hessian/geometry data",
                            "选择包含 formchk 的已授权 Gaussian 安装，或切换为手动 QM 导入。",
                        )
                    runner.run(
                        [formchk, str(checkpoint), str(formatted)],
                        cwd=input_path.parent, required_inputs=[checkpoint],
                        expected_outputs=[formatted], timeout=timeout,
                    )
        else:
            raise WorkflowBlocked(
                f"Unsupported automatic MCPB QM engine: {engine}",
                "使用手动导入或经过 AutoGMX 验证的 Gaussian 适配器。",
            )
        checks = _validate_qm_artifacts(inputs)
        bad = [item["detail"] for item in checks if item["status"] != "PASS"]
        if bad:
            raise WorkflowBlocked(
                "QM output did not pass convergence/Hessian/charge checks: " + "; ".join(bad),
                "检查收敛、电荷和多重度；保留日志并重新运行失败任务。",
            )
        qm_evidence = context.project_root / "mcpb_qm_validation.json"
        write_validation_evidence(qm_evidence, route="mcpb", checks=checks)
        return ExecutionResult((*tuple(expected), qm_evidence), "QM 输出、Hessian、电荷和多重度已验证")

    def step3(context):
        qm_inputs = sorted([*workspace.rglob("*.com"), *workspace.rglob("*.gjf")])
        qm_outputs = [output for item in qm_inputs for output in _required_qm_outputs(item)]
        return run_stage("3", context, ("*.frcmod", "*.mol2"), qm_outputs)

    def step4(context):
        parameter_files = sorted([*workspace.rglob("*.frcmod"), *workspace.rglob("*.mol2")])
        result = run_stage(
            "4", context, ("*.prmtop", "*.parm7", "*.inpcrd", "*.rst7"),
            parameter_files,
        )
        _find_one(workspace, ("*.prmtop", "*.parm7"), "complete Amber topology")
        _find_one(workspace, ("*.inpcrd", "*.rst7"), "complete Amber coordinates")
        return result

    def convert(context):
        prmtop = _find_one(workspace, ("*.prmtop", "*.parm7"), "complete Amber topology")
        inpcrd = _find_one(workspace, ("*.inpcrd", "*.rst7"), "complete Amber coordinates")
        convert_dir = context.project_root / "gromacs"
        convert_dir.mkdir(exist_ok=True)
        parmed_input = convert_dir / "convert.in"
        topology = convert_dir / "system.top"
        coordinates = convert_dir / "system.gro"
        parmed_input.write_text(
            f"outparm {topology.name} {coordinates.name}\nquit\n", encoding="utf-8",
        )
        command = _tool(
            "parmed", environment, config, convert_dir,
            ["-O", "-p", str(prmtop), "-c", str(inpcrd), "-i", str(parmed_input)],
        )
        runner.run(
            command, cwd=convert_dir, required_inputs=[prmtop, inpcrd, parmed_input],
            expected_outputs=[topology, coordinates],
        )
        return ExecutionResult((topology, coordinates, parmed_input), "完整 Amber 体系已转换")

    def validate(context):
        topology = context.project_root / "gromacs" / "system.top"
        coordinates = context.project_root / "gromacs" / "system.gro"
        validation = validate_common_bundle(topology, coordinates, center)
        frcmod = _find_one(workspace, ("*.frcmod",), "MCPB force constants")
        frcmod_text = frcmod.read_text(encoding="utf-8", errors="replace").upper()
        required_sections = ("MASS", "BOND", "ANGLE")
        validation["checks"].append({
            "id": "mcpb_bonded_parameter_sections",
            "status": "PASS" if all(item in frcmod_text for item in required_sections) else "FAIL",
            "detail": f"{frcmod}; required sections={','.join(required_sections)}",
        })
        validation_mdp = context.project_root / "gromacs" / "validation.mdp"
        validation_tpr = context.project_root / "gromacs" / "validation.tpr"
        validation_mdp.write_text(
            "integrator = steep\nnsteps = 0\ncutoff-scheme = Verlet\n"
            "coulombtype = PME\nrcoulomb = 1.0\nrvdw = 1.0\npbc = xyz\n",
            encoding="utf-8",
        )
        gmx = str(
            environment.get("gromacs_executable")
            or config.get("hardware", {}).get("gmx_executable") or "gmx"
        )
        grompp_result = runner.run(
            [gmx, "grompp", "-f", str(validation_mdp), "-c", str(coordinates),
             "-p", str(topology), "-o", str(validation_tpr)],
            cwd=validation_tpr.parent,
            required_inputs=[validation_mdp, coordinates, topology],
            expected_outputs=[validation_tpr],
        )
        nonintegral = bool(re.search(
            r"(?i)(?:non[- ]?integral|not an integer).{0,80}(?:charge|total charge)|"
            r"(?:charge|total charge).{0,80}(?:non[- ]?integral|not an integer)",
            grompp_result.stdout + "\n" + grompp_result.stderr,
        ))
        validation["checks"].append({
            "id": "grompp_complete_system",
            "status": "FAIL" if nonintegral else "PASS",
            "detail": str(validation_tpr),
        })
        require_passing_checks(validation["checks"], "MCPB GROMACS bundle")
        prmtop = _find_one(workspace, ("*.prmtop", "*.parm7"), "complete Amber topology")
        inpcrd = _find_one(workspace, ("*.inpcrd", "*.rst7"), "complete Amber coordinates")
        evidence = context.project_root / "route_evidence.json"
        write_validation_evidence(
            evidence, route="mcpb", checks=validation["checks"], artifacts={
                "prmtop": str(prmtop), "inpcrd": str(inpcrd),
                "gromacs_topology": str(topology),
                "gromacs_coordinates": str(coordinates),
                "validation_tpr": str(validation_tpr),
            },
        )
        bundle = McpbBundle(prmtop, inpcrd, topology, coordinates, evidence)
        manifest = _atomic_json(
            context.project_root / "mcpb_bundle.json",
            {"bundle": {key: str(value) for key, value in asdict(bundle).items()}},
        )
        return ExecutionResult((evidence, manifest), "MCPB.py 全体系参数已验证")

    return {
        "chemistry_review": chemistry,
        "mcpb_model": model_node,
        "mcpb_step1": step1,
        "mcpb_step2": step2,
        "mcpb_qm": qm,
        "mcpb_step3": step3,
        "mcpb_step4": step4,
        "mcpb_convert": convert,
        "mcpb_validate": validate,
    }


def run_mcpb_route(
    center: Mapping[str, Any], config: Mapping[str, Any], atoms: list[AtomRecord],
    components: list[Component], environment: Mapping[str, Any], runner: CommandRunner,
    workspace: Path,
) -> McpbBundle:
    """Direct adapter entry used by tests and non-GUI integrations."""
    from .heme_runner import register_heme_route, run_heme_routes

    register_heme_route("mcpb", build_mcpb_route_definition, mcpb_executors)
    run_heme_routes(
        config, Path(str(config["project"]["input_structure"])), atoms, components,
        environment, runner,
    )
    payload = json.loads((workspace / "mcpb_bundle.json").read_text(encoding="utf-8"))["bundle"]
    return McpbBundle(**{key: Path(value) for key, value in payload.items()})
