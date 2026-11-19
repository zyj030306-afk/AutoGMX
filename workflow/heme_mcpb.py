"""Resumable MCPB.py bonded-model route for reviewed heme centers."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import wsl_backend
from .checkpoint import file_fingerprints, fingerprint
from .components import AtomRecord, Component, parse_pdb_atoms
from .errors import ValidationError
from .gaussian import (
    LINK, OPT, ROUTE, THEORY, GaussianSettings, gaussian_program, integer, run_gaussian, validate_gaussian_log,
)
from .heme_validation import (
    require_passing_checks,
    validate_common_bundle,
    validate_confirmed_center,
    write_validation_evidence,
)
from .runner import CommandRunner
from .state_machine import ExecutionResult, NodeDefinition, WorkflowBlocked, WorkflowDefinition


ALL_CHECK = re.compile(r"(?i)\bGeom(?:\s*=\s*(?:\(\s*)?|\s*\(\s*)AllCheck(?:point)?\b")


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


def reviewed_mcpb_files(path: Path) -> list[Path]:
    """Resolve the reviewed, same-directory assets used by a heme MCPB input."""
    fields = {}
    for line in path.read_text(encoding="ascii").splitlines():
        parts = line.split("#", 1)[0].split()
        if parts and parts[0] in {"original_pdb", "ion_mol2files", "naa_mol2files", "frcmod_files"}:
            if parts[0] in fields:
                raise ValidationError(f"Duplicate {parts[0]} in {path}")
            fields[parts[0]] = parts[1:]
    if len(fields.get("original_pdb", [])) != 1 or not fields.get("ion_mol2files") or not fields.get("naa_mol2files"):
        raise ValidationError("Reviewed MCPB input needs original_pdb, ion_mol2files and naa_mol2files")
    files = [path]
    for key in ("original_pdb", "ion_mol2files", "naa_mol2files", "frcmod_files"):
        suffix = {"original_pdb": ".pdb", "frcmod_files": ".frcmod"}.get(key, ".mol2")
        for name in fields.get(key, []):
            item = path.parent / name
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or item.suffix.lower() != suffix or not item.is_file() or item.resolve().parent != path.parent.resolve():
                raise ValidationError(f"Cannot resolve reviewed MCPB {key} asset: {name}")
            files.append(item)
    return files


def _validate_reviewed_center(center, selected: Path, reviewed: Path, reviewed_serial: int) -> dict:
    """Verify the reviewed Fe identifier against the selected metal and donor geometry."""
    selected_atoms = {atom.serial: atom for atom in parse_pdb_atoms(selected)}
    reviewed_atoms = parse_pdb_atoms(reviewed)
    selected_serial = int(center["iron"]["serial"])
    iron = selected_atoms[selected_serial]

    def matches(atom):
        return [candidate for candidate in reviewed_atoms if candidate.element == atom.element
                and math.dist((candidate.x, candidate.y, candidate.z), (atom.x, atom.y, atom.z)) <= 0.03]

    irons = matches(iron)
    if iron.element != "FE" or len(irons) != 1 or irons[0].serial != reviewed_serial:
        raise ValidationError("Reviewed MCPB ion_ids does not uniquely identify the confirmed Fe at its original position")
    ligands = set(center.get("axial_ligands", []))
    donors = [*center.get("porphyrin_nitrogens", []),
              *(item for item in center.get("axial_candidates", []) if item.get("label") in ligands)]
    if len({item["serial"] for item in center.get("porphyrin_nitrogens", [])}) != 4:
        raise ValidationError("Reviewed MCPB model needs a confirmed Fe with four identified porphyrin nitrogens")
    mapping = {}
    for donor in donors:
        original = selected_atoms[int(donor["serial"])]
        candidates = matches(original)
        if len(candidates) != 1:
            raise ValidationError(f"Reviewed MCPB structure could not uniquely map donor {donor['label']}")
        mapping[str(original.serial)] = candidates[0].serial
    return {"selected_iron": selected_serial, "reviewed_iron": reviewed_serial, "donors": mapping}


def _write_mcpb_input(center: Mapping[str, Any], model: Path, output: Path) -> tuple[Path, ...]:
    iron_serial = int((center.get("iron") or {}).get("serial") or 0)
    if iron_serial <= 0:
        raise ValidationError("MCPB.py requires the confirmed Fe atom serial")
    mcpb = center.get("mcpb", {})
    mcpb = mcpb if isinstance(mcpb, Mapping) else {}
    reviewed = mcpb.get("reviewed_input")
    staged = []
    mapping = None
    if reviewed:
        source, original, *assets = reviewed_mcpb_files(Path(reviewed))
        content = source.read_text(encoding="ascii")
        ions = re.search(r"(?m)^[ \t]*ion_ids[ \t]+([^#\n]+)", content)
        if not ions or not re.fullmatch(r"\d+", ions[1].strip()):
            raise ValidationError("Reviewed MCPB ion_ids must specify one iron atom")
        mapping = _validate_reviewed_center(center, model, original, int(ions[1]))
        group = re.search(r"(?m)^[ \t]*group_name[ \t]+([^#\n]+)", content)
        if group and not re.fullmatch(r"[A-Za-z0-9_-]+", group[1].strip()):
            raise ValidationError("Reviewed MCPB group_name must be a simple name")
        reviewed_model = output.parent / "reviewed_system_input.pdb"
        content = re.sub(r"(?m)^[ \t]*original_pdb[ \t]+[^\n]+", "original_pdb " + reviewed_model.name, content)
        staged.append(Path(shutil.copy2(original, reviewed_model)))
        for asset in dict.fromkeys(assets):
            staged.append(Path(shutil.copy2(asset, output.parent / asset.name)))
    else:
        content = (
            f"original_pdb {model.name}\n"
            f"group_name HEM_{center['id']}\n"
            f"ion_ids {iron_serial}\n"
            "software_version g16\n"
            "force_field ff14SB\n"
            "cut_off 2.8\n"
            "large_opt 1\n"
        )
    content = _confirm_model_spin(content, "smmodel_spin", center.get("multiplicity"))
    content = _confirm_model_spin(content, "lgmodel_spin", mcpb.get("large_multiplicity"))
    output.write_text(content, encoding="utf-8")
    review = _atomic_json(output.with_suffix(".chemistry.json"), {
        "center_id": center["id"],
        "oxidation_state": center.get("oxidation_state"),
        "spin_state": center.get("spin_state"),
        "multiplicity": center.get("multiplicity"),
        "confirmed_ph": center.get("confirmed_ph"),
        "method": mcpb.get("method"),
        "basis": mcpb.get("basis"),
        "reviewed_input": reviewed,
        "reviewed_center_mapping": mapping,
    })
    return output, review, *staged


def _confirm_model_spin(content: str, field: str, confirmed) -> str:
    recorded = re.findall(rf"(?m)^[ \t]*{field}[ \t]+([^#\n]+)", content)
    if len(recorded) > 1:
        raise ValidationError(f"MCPB input must specify {field} at most once")
    if not (recorded or confirmed):
        raise ValidationError(f"Set a reviewed multiplicity for the MCPB model ({field})")
    if recorded:
        value = integer(recorded[0].strip(), field, 1, 99)
        if confirmed and value != integer(confirmed, field, 1, 99):
            raise ValidationError(f"MCPB {field} differs from the confirmed multiplicity")
        return content
    return content.rstrip() + f"\n{field} {integer(confirmed, field, 1, 99)}\n"


def _gaussian_charge_multiplicity(path: Path) -> tuple[int, int] | None:
    text = path.read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(-?\d+)\s+(\d+)\s*", line)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None


def _required_qm_outputs(path: Path) -> tuple[Path, ...]:
    outputs = [path.with_suffix(".log")]
    if path.stem.lower().endswith("small_opt"):
        outputs.append(path.with_suffix(".fchk"))
    return tuple(outputs)


def _gaussian_checkpoint(path: Path) -> Path:
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"(?im)^\s*%chk\s*=\s*(.+?)\s*$", text)
    if not match:
        return path.with_suffix(".chk")
    name = match.group(1).strip().strip('"')
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.chk", name, re.I):
        raise ValidationError(f"MCPB checkpoint must be a local .chk filename: {path.name}")
    return path.parent / name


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


def _mcpb_decks(workspace: Path) -> tuple[Path, Path, Path]:
    paths = [*workspace.glob("*.com"), *workspace.glob("*.gjf")]
    ordered = []
    for role in ("small_opt", "small_fc", "large_mk"):
        found = [path for path in paths if path.stem.lower().endswith(role)]
        if len(found) != 1:
            raise ValidationError(f"MCPB.py step 1 must generate exactly one {role} Gaussian input")
        ordered.append(found[0])
    return tuple(ordered)


def _configured_mcpb_deck(source: str, settings: GaussianSettings) -> str:
    # Older AmberTools put a launcher marker above the Gaussian directives.
    source = re.sub(r"(?im)^\$RunGauss[ \t]*\n", "", source)
    configured = settings.apply(source)
    identity = "AutoGMX QM " + fingerprint({"deck": configured})[:24]
    parts = []
    for section in LINK.split(configured):
        route = ROUTE.search(section)
        keywords = route[0]
        if not ALL_CHECK.search(keywords):
            tail = section[route.end():]
            title = re.match(r"(\n[ \t]*\n)([^\n]+)", tail)
            if title is None:
                raise ValidationError("MCPB Gaussian input is missing its title")
            section = section[:route.end()] + tail[:title.start(2)] + identity + " | " + tail[title.start(2):]
        parts.append(section)
    return "--Link1--".join(parts)


def _mcpb_qm_checks(inputs: Sequence[Path]) -> list[dict[str, Any]]:
    small_opt, small_fc, _large_mk = inputs
    small_state = _gaussian_charge_multiplicity(small_opt)
    small_deck = small_opt.read_text(encoding="ascii")
    marker = re.search(r"AutoGMX QM [0-9a-f]{24}", small_deck)
    if small_state is None or marker is None:
        raise ValidationError("MCPB small-model input is missing its job identity or electronic state")
    checks = []
    for path in inputs:
        deck = path.read_text(encoding="ascii")
        output = path.with_suffix(".log").read_text(encoding="utf-8", errors="replace")
        expected = small_state if path == small_fc else None
        identity = re.search(r"AutoGMX QM [0-9a-f]{24}", deck) or (marker if path == small_fc else None)
        if identity is None:
            raise ValidationError(f"Could not identify exported MCPB job: {path.name}")
        try:
            state = validate_gaussian_log(deck, output, inherited_state=expected, provenance=identity[0])
        except ValidationError as exc:
            raise ValidationError(f"{path.name}: {exc}") from exc
        if path == small_fc and state != small_state:
            raise ValidationError("MCPB small model switched electronic state between Opt and Freq")
        checks.append({"id": path.stem, "status": "PASS", "detail": str(path.with_suffix(".log"))})
    fchk = small_opt.with_suffix(".fchk")
    contents = fchk.read_text(encoding="utf-8", errors="replace")
    fields = {}
    for key in ("Charge", "Multiplicity", "Number of atoms"):
        match = re.search(rf"(?m)^{key}[ \t]+I[ \t]+(-?\d+)[ \t]*$", contents)
        if match:
            fields[key] = int(match[1])
    if marker[0] not in contents or (fields.get("Charge"), fields.get("Multiplicity")) != small_state:
        raise ValidationError(f"MCPB formatted checkpoint belongs to a different small-model optimization: {fchk}")
    dimension = 3 * fields.get("Number of atoms", 0)
    for key, size in (("Current cartesian coordinates", dimension),
                      ("Cartesian Force Constants", dimension * (dimension + 1) // 2)):
        match = re.search(rf"(?m)^{key}[ \t]+R[ \t]+N=[ \t]*(\d+)[ \t]*$", contents)
        if dimension <= 0 or not match or int(match[1]) != size:
            raise ValidationError(f"MCPB formatted checkpoint lacks complete {key}: {fchk}")
        tokens = contents[match.end():].split(maxsplit=size + 1)[:size]
        try:
            complete = len(tokens) == size and all(math.isfinite(float(token.replace("D", "E"))) for token in tokens)
        except ValueError:
            complete = False
        if not complete:
            raise ValidationError(f"MCPB formatted checkpoint contains incomplete or invalid {key}: {fchk}")
    checks.append({"id": "small_model_hessian", "status": "PASS", "detail": str(fchk)})
    return checks


def mcpb_node_definitions(dependency: str) -> tuple[NodeDefinition, ...]:
    return (
        NodeDefinition("mcpb_model", "mcpb_model", "建立金属中心模型", (dependency,)),
        NodeDefinition("mcpb_step1", "mcpb_step1", "MCPB step 1", ("mcpb_model",)),
        NodeDefinition("mcpb_qm", "mcpb_qm", "QM 几何/Hessian/电荷", ("mcpb_step1",)),
        NodeDefinition("mcpb_step2", "mcpb_step2", "生成金属力常数", ("mcpb_qm",)),
        NodeDefinition("mcpb_step3", "mcpb_step3", "拟合电荷和残基参数", ("mcpb_step2",)),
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
        template_version=3, nodes=(common, *mcpb_node_definitions(common.id)),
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
    amber_outputs = workspace / "mcpb_amber_outputs.json"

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
        inputs = _write_mcpb_input(center, system_input, mcpb_input)
        return ExecutionResult(
            (model, system_input, *inputs), "MCPB 中心审计模型与完整体系输入已生成",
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
        result = run_stage("1", context, ("*.mol2", "*.pdb", "*.fingerprint"))
        settings = GaussianSettings.from_config(center.get("mcpb", {}), template=True)
        inputs = _mcpb_decks(workspace)
        for deck in inputs:
            source = deck.read_text(encoding="ascii")
            configured = _configured_mcpb_deck(source, settings)
            deck.write_text(configured, encoding="ascii")
        small_opt, small_fc, large_mk = inputs
        small_state = _gaussian_charge_multiplicity(small_opt)
        if small_state is None or small_state[1] != int(center.get("multiplicity") or 0):
            raise ValidationError("Small-model Gaussian multiplicity must match the confirmed heme center")
        large_spin = re.search(r"(?m)^[ \t]*lgmodel_spin[ \t]+(\d+)", mcpb_input.read_text(encoding="ascii"))
        large_state = _gaussian_charge_multiplicity(large_mk)
        if not large_spin or large_state is None or large_state[1] != int(large_spin[1]):
            raise ValidationError("Large-model Gaussian multiplicity must match the reviewed MCPB input")
        opt = ROUTE.search(small_opt.read_text(encoding="ascii"))[0]
        freq = ROUTE.search(small_fc.read_text(encoding="ascii"))[0]
        opt_theory, freq_theory = THEORY.search(opt), THEORY.search(freq)
        if (not OPT.search(opt) or not re.search(r"(?i)(?<!\S)freq\b", freq)
                or not opt_theory or not freq_theory or opt_theory[0].lower() != freq_theory[0].lower()
                or not ALL_CHECK.search(freq)
                or _gaussian_checkpoint(small_opt) != _gaussian_checkpoint(small_fc)):
            raise ValidationError("MCPB Freq must use the Small Opt checkpoint and the same method/basis")
        return ExecutionResult((*result.outputs, *inputs), "MCPB 模型及 Gaussian 作业已生成")

    def step2(context):
        qm_outputs = [output for path in _mcpb_decks(workspace) for output in _required_qm_outputs(path)]
        return run_stage("2", context, ("*.frcmod",), qm_outputs)

    def qm(context):
        inputs = _mcpb_decks(workspace)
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
                    "description": "Run the listed inputs in order, then formchk the shared small model checkpoint",
                    "inputs": [str(path) for path in inputs],
                    "expected_outputs": [str(path) for path in expected],
                    "format_checkpoint_after": str(inputs[1]),
                    "checkpoint": str(_gaussian_checkpoint(inputs[0])),
                    "multiplicity": center.get("multiplicity"),
                })
                raise WorkflowBlocked(
                    "MCPB.py QM inputs are ready; reviewed QM outputs are required",
                    f"运行 {jobs} 中列出的任务，把对应 .log 放回原目录后点击继续。",
                )
        elif engine == "gaussian":
            executable = gaussian_program(mcpb.get("qm_executable"), environment)
            timeout = float(mcpb.get("qm_timeout_seconds") or 86400)
            formchk = _formchk_executable(str(executable), environment)
            if not formchk:
                raise WorkflowBlocked(
                    "Gaussian formchk is required for MCPB Hessian/geometry data",
                    "选择包含 formchk 的已授权 Gaussian 安装，或切换为手动 QM 导入。",
                )
            attempt = Path(tempfile.mkdtemp(prefix="gaussian_", dir=workspace))
            scratch = attempt / "scratch"
            scratch.mkdir()
            decks = tuple(Path(shutil.copy2(item, attempt / item.name)) for item in inputs)
            for index, deck in enumerate(decks):
                run_gaussian(runner, executable, deck, timeout=timeout, scratch=scratch)
                inherited = _gaussian_charge_multiplicity(decks[0]) if index == 1 else None
                validate_gaussian_log(
                    deck.read_text(encoding="ascii"),
                    deck.with_suffix(".log").read_text(encoding="utf-8", errors="replace"),
                    inherited_state=inherited,
                )
                if index == 1:
                    checkpoint = _gaussian_checkpoint(decks[0])
                    if not checkpoint.is_file():
                        checkpoint = scratch / checkpoint.name
                    formatted = decks[0].with_suffix(".fchk")
                    runner.run(
                        [formchk, str(checkpoint), str(formatted)], cwd=attempt,
                        required_inputs=[checkpoint], expected_outputs=[formatted], timeout=timeout,
                    )
            _mcpb_qm_checks(decks)
            for target in expected:
                temporary = target.with_suffix(target.suffix + ".tmp")
                shutil.copy2(attempt / target.name, temporary)
                os.replace(temporary, target)
        else:
            raise WorkflowBlocked(
                f"Unsupported automatic MCPB QM engine: {engine}",
                "使用手动导入或经过 AutoGMX 验证的 Gaussian 适配器。",
            )
        try:
            checks = _mcpb_qm_checks(inputs)
        except ValidationError as exc:
            raise WorkflowBlocked(
                "QM output did not pass convergence/Hessian/charge checks: " + str(exc),
                "检查收敛、电荷和多重度；保留日志并重新运行失败任务。",
            ) from exc
        qm_evidence = context.project_root / "mcpb_qm_validation.json"
        write_validation_evidence(qm_evidence, route="mcpb", checks=checks)
        return ExecutionResult((*tuple(expected), qm_evidence), "QM 输出、Hessian、电荷和多重度已验证")

    def step3(context):
        qm_inputs = _mcpb_decks(workspace)
        qm_outputs = [output for item in qm_inputs for output in _required_qm_outputs(item)]
        return run_stage("3", context, ("*.frcmod", "*.mol2"), qm_outputs)

    def step4(context):
        parameter_files = sorted([*workspace.rglob("*.frcmod"), *workspace.rglob("*.mol2")])
        result = run_stage("4", context, ("*_tleap.in",), parameter_files)
        scripts = [item for item in result.outputs if item.name.endswith("_tleap.in")]
        if len(scripts) != 1:
            raise ValidationError("MCPB step 4 did not generate one TLeap input")
        script = scripts[0]
        dry_pairs = []
        solvated = set()
        for line in script.read_text(encoding="utf-8").splitlines():
            parts = line.split("#", 1)[0].split()
            if len(parts) >= 2 and parts[0].lower().startswith(("solvate", "addions")):
                solvated.add(parts[1])
            if len(parts) == 4 and parts[0].lower() == "saveamberparm" and parts[1] not in solvated:
                if all(re.fullmatch(r"[A-Za-z0-9_.-]+", name) for name in parts[2:]):
                    dry_pairs.append(tuple(workspace / name for name in parts[2:]))
        if len(dry_pairs) != 1:
            raise ValidationError("TLeap input must identify one unsolvated Amber topology and coordinate pair")
        prmtop, inpcrd = dry_pairs[0]
        command = _tool("tleap", environment, config, workspace, ["-s", "-f", script.name])
        runner.run(command, cwd=workspace, required_inputs=[script, *parameter_files],
                   expected_outputs=[prmtop, inpcrd])
        _atomic_json(amber_outputs, {"prmtop": prmtop.name, "inpcrd": inpcrd.name})
        return ExecutionResult((*result.outputs, prmtop, inpcrd, amber_outputs), "TLeap 已生成 Amber 全体系")

    def amber_pair():
        evidence = json.loads(amber_outputs.read_text(encoding="utf-8"))
        return workspace / evidence["prmtop"], workspace / evidence["inpcrd"]

    def convert(context):
        prmtop, inpcrd = amber_pair()
        convert_dir = context.project_root / "gromacs"
        convert_dir.mkdir(exist_ok=True)
        parmed_input = convert_dir / "convert.in"
        topology = convert_dir / "system.top"
        coordinates = convert_dir / "system.gro"
        parmed_input.write_text(
            "!!\n"
            "structure = amber_prmtop.parm\n"
            "structure.save('system.top', format='gromacs', overwrite=True)\n"
            "structure.save('system.gro', format='gro', overwrite=True)\n"
            "!!\nquit\n", encoding="utf-8",
        )
        command = _tool(
            "parmed", environment, config, convert_dir,
            ["-O", "-e", "-p", str(prmtop), "-c", str(inpcrd), "-i", str(parmed_input)],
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
        validation_gro = context.project_root / "gromacs" / "validation_box.gro"
        validation_mdp.write_text(
            "integrator = steep\nnsteps = 0\ncutoff-scheme = Verlet\n"
            "coulombtype = PME\nrcoulomb = 1.0\nrvdw = 1.0\npbc = xyz\n",
            encoding="utf-8",
        )
        gmx = str(
            environment.get("gromacs_executable")
            or config.get("hardware", {}).get("gmx_executable") or "gmx"
        )
        runner.run(
            [gmx, "editconf", "-f", str(coordinates), "-o", str(validation_gro), "-d", "1.1", "-bt", "cubic"],
            cwd=validation_tpr.parent, required_inputs=[coordinates], expected_outputs=[validation_gro],
        )
        grompp_result = runner.run(
            [gmx, "grompp", "-f", str(validation_mdp), "-c", str(validation_gro),
             "-p", str(topology), "-o", str(validation_tpr)],
            cwd=validation_tpr.parent,
            required_inputs=[validation_mdp, validation_gro, topology],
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
        prmtop, inpcrd = amber_pair()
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
