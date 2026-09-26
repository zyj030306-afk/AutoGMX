"""Heme-center detection, scientific-state review, and route validation."""

from __future__ import annotations

import json
import math
import re
import shutil
from pathlib import Path
from typing import Any, Mapping

from .components import AtomRecord, Component
from .config import PROTEIN_FORCEFIELD_FAMILIES
from .errors import ValidationError
from .heme_relations import (
    HEME_RESIDUES as RELATION_HEME_RESIDUES,
    classify_heme_pair,
    relation_record,
)
from .scientific_identity import p450_identity_projection, p450_projection_digest


HEME_RESIDUES = set(RELATION_HEME_RESIDUES)
HEME_ROUTES = {"forcefield-template", "mcpb", "qmmm", "exclude"}
AXIAL_ELEMENTS = {"N", "O", "S", "C"}


def _distance(left: AtomRecord, right: AtomRecord) -> float:
    return math.dist((left.x, left.y, left.z), (right.x, right.y, right.z))


def _atom_label(atom: AtomRecord) -> str:
    return f"{atom.chain}:{atom.resname}{atom.resid}:{atom.name}"


def _conect_pairs(path: Path) -> set[tuple[int, int]]:
    pairs: set[tuple[int, int]] = set()
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if raw[0:6].strip().upper() != "CONECT":
            continue
        try:
            serials = [
                int(raw[index:index + 5])
                for index in range(6, len(raw), 5)
                if raw[index:index + 5].strip()
            ]
        except ValueError:
            continue
        if len(serials) >= 2:
            pairs.update(tuple(sorted((serials[0], other))) for other in serials[1:])
    return pairs


def inspect_heme_centers(
    path: Path, atoms: list[AtomRecord], components: list[Component],
) -> list[dict[str, Any]]:
    """Return serializable heme centers and distance-based axial candidates."""
    atom_by_index = {atom.source_index: atom for atom in atoms}
    atom_by_serial = {atom.serial: atom for atom in atoms}
    conect = _conect_pairs(path) if Path(path).suffix.lower() == ".pdb" else set()
    centers: list[dict[str, Any]] = []
    for component in components:
        if not set(component.residue_names) & HEME_RESIDUES:
            continue
        members = [atom_by_index[index] for index in component.atom_indices if index in atom_by_index]
        iron_atoms = [atom for atom in members if atom.element == "FE" or atom.name.upper() == "FE"]
        for iron_number, iron in enumerate(iron_atoms, 1):
            porphyrin_nitrogens = [
                {"label": _atom_label(atom), "serial": atom.serial, "distance_A": round(_distance(iron, atom), 3)}
                for atom in members
                if atom.element == "N" and 1.5 <= _distance(iron, atom) <= 2.5
            ]
            candidates = []
            member_serials = {atom.serial for atom in members}
            for atom in atoms:
                if atom.serial in member_serials or atom.element not in AXIAL_ELEMENTS:
                    continue
                distance = _distance(iron, atom)
                if 1.5 <= distance <= 3.0:
                    candidates.append({
                        "label": _atom_label(atom),
                        "serial": atom.serial,
                        "chain": atom.chain,
                        "resname": atom.resname,
                        "resid": atom.resid,
                        "atom_name": atom.name,
                        "element": atom.element,
                        "distance_A": round(distance, 3),
                    })
            candidates.sort(key=lambda item: (item["distance_A"], item["label"]))
            covalent_crosslinks = []
            coordination_links = []
            for left, right in conect:
                if (left in member_serials) == (right in member_serials):
                    continue
                heme_serial, other_serial = (left, right) if left in member_serials else (right, left)
                heme_atom, other_atom = atom_by_serial.get(heme_serial), atom_by_serial.get(other_serial)
                if heme_atom and other_atom:
                    distance = _distance(heme_atom, other_atom)
                    relation = relation_record(
                        heme_atom, other_atom, distance_A=distance,
                    )
                    kind = classify_heme_pair(heme_atom, other_atom)
                    if kind == "metal_coordination":
                        relation["metal_atom"] = relation["heme_atom"]
                        relation["metal_serial"] = relation["heme_serial"]
                        relation["relation_type"] = kind
                        relation["is_metal_coordination"] = True
                        relation["is_covalent_crosslink"] = False
                        coordination_links.append(relation)
                    elif kind == "heme_c_covalent":
                        relation["relation_type"] = kind
                        relation["is_metal_coordination"] = False
                        relation["is_covalent_crosslink"] = True
                        covalent_crosslinks.append(relation)
            inferred_type = (
                "c" if "HEC" in component.residue_names
                or bool(covalent_crosslinks)
                else "b"
            )
            center_id = component.id if len(iron_atoms) == 1 else f"{component.id}_fe{iron_number}"
            centers.append({
                "id": center_id,
                "component_id": component.id,
                "component_label": component.label,
                "residue_names": list(component.residue_names),
                "heme_type_suggestion": inferred_type,
                "iron": {"label": _atom_label(iron), "serial": iron.serial},
                "porphyrin_nitrogens": porphyrin_nitrogens,
                "axial_candidates": candidates,
                "suggested_axial_ligands": [item["label"] for item in candidates[:2]],
                "covalent_crosslinks": covalent_crosslinks,
                "coordination_links": coordination_links,
            })
    return centers


def _template_assets(center: Mapping[str, Any], protein_forcefield: str) -> tuple[list[str], list[str]]:
    blockers: list[str] = []
    warnings: list[str] = []
    directory = Path(str(center.get("template_directory") or ""))
    if not directory.is_dir() or directory.suffix.lower() != ".ff":
        return ["请选择经过审定的完整 GROMACS .ff 力场目录"], warnings
    if any(path.is_symlink() for path in directory.rglob("*")):
        blockers.append("本地力场目录不能包含符号链接；请提供可审计的完整普通文件副本")
    if not (directory / "forcefield.itp").is_file():
        blockers.append("本地 .ff 目录缺少 forcefield.itp")
    rtp_files = list(directory.glob("*.rtp"))
    residue_names = {str(item).upper() for item in center.get("residue_names", [])}
    residue_names.update({"HEM", "HEME", "HEC"})
    pattern = re.compile(
        r"^\s*\[\s*(?:" + "|".join(sorted(map(re.escape, residue_names))) + r")\s*\]",
        re.I | re.M,
    )
    if not any(pattern.search(path.read_text(encoding="utf-8", errors="replace")) for path in rtp_files):
        blockers.append("本地 .ff 目录的 RTP 数据库中未找到 HEM/HEME/HEC 构建块")
    expected_axial = max(0, int(center.get("coordination_number") or 0) - 4)
    needs_special_bonds = expected_axial > 0 or str(center.get("heme_type")) == "c"
    specbond = directory / "specbond.dat"
    if needs_special_bonds:
        text = specbond.read_text(encoding="utf-8", errors="replace") if specbond.is_file() else ""
        if not any(name in text.upper() for name in ("HEM", "HEME", "HEC")):
            blockers.append("所选配位/共价模型需要包含 HEM/HEC 记录的 specbond.dat")
    system_family = PROTEIN_FORCEFIELD_FAMILIES.get(str(protein_forcefield).lower())
    if str(center.get("forcefield_family") or "").lower() != system_family:
        blockers.append(
            f"血红素模板家族必须与蛋白力场一致：需要 {system_family or '受支持家族'}"
        )
    return blockers, warnings


def _write_mcpb_export(
    root: Path, center: Mapping[str, Any], atoms: list[AtomRecord], component: Component,
) -> str:
    target = root / "mcpb" / str(center["id"])
    target.mkdir(parents=True, exist_ok=True)
    selected_residues = {
        (item["chain"], item["resname"], item["resid"])
        for item in center.get("axial_candidates", [])
        if item["label"] in set(center.get("configured_axial_ligands", []))
    }
    component_indices = set(component.atom_indices)
    model_atoms = [
        atom for atom in atoms
        if atom.source_index in component_indices
        or (atom.chain, atom.resname, atom.resid) in selected_residues
    ]
    (target / "center_model.pdb").write_text(
        "\n".join(atom.raw for atom in model_atoms if atom.raw) + "\nEND\n",
        encoding="utf-8",
    )
    payload = dict(center)
    payload["note"] = (
        "This is an audited MCPB.py project handoff, not a completed metal parameter set. "
        "QM geometry/Hessian/charge work and expert review remain required."
    )
    (target / "heme_center.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    (target / "README.md").write_text(
        "# MCPB.py heme-center handoff\n\n"
        f"- Center: `{center['id']}`\n"
        f"- Heme type: {center.get('heme_type')}\n"
        f"- Fe oxidation state: {center.get('oxidation_state')}\n"
        f"- Spin state: {center.get('spin_state')}\n"
        f"- Coordination number: {center.get('coordination_number')}\n"
        f"- Axial ligands: {', '.join(center.get('configured_axial_ligands', [])) or 'none'}\n\n"
        "MCPB.py bonded-model parameterization requires a reviewed QM model, charges, geometry and Hessian. "
        "After generating the complete Amber protein–heme topology, convert the complete system—not an isolated "
        "HEME ligand—to GROMACS and validate energies and coordination geometry.\n",
        encoding="utf-8",
    )
    return str(target)


def evaluate_heme_workflow(
    config: Mapping[str, Any], path: Path, atoms: list[AtomRecord], components: list[Component],
    report_root: Path,
) -> dict[str, Any]:
    """Validate every detected heme center and write review/MCPB handoff files."""
    detected = inspect_heme_centers(path, atoms, components)
    configured = config.get("heme", {})
    configured = configured if isinstance(configured, Mapping) else {}
    center_configs = configured.get("centers", {})
    center_configs = center_configs if isinstance(center_configs, Mapping) else {}
    ligand_ids = set(config.get("components", {}).get("ligands", []))
    component_by_id = {component.id: component for component in components}
    reviewed: list[dict[str, Any]] = []
    blocking: list[str] = []
    warnings: list[str] = []
    p450_config = config.get("p450", {})
    p450_config = p450_config if isinstance(p450_config, Mapping) else {}
    p450_redox = p450_config.get("redox")
    p450_mechanism = p450_config.get("mechanistic_class")
    p450_mode = p450_config.get("catalytic_mode") or p450_config.get("catalytic_state")
    p450_issues = []
    if p450_redox is not None or p450_mechanism is not None or p450_mode is not None:
        from .p450.models import P450RedoxInputModel
        from .p450.state_registry import P450StateRegistry
        from .p450.validators import MechanismRedoxConsistencyValidator
        try:
            redox_model = P450RedoxInputModel.from_dict(p450_redox or {})
            p450_issues.extend(MechanismRedoxConsistencyValidator.validate(
                str(p450_mechanism or "UNKNOWN"), redox_model, str(p450_mode or ""),
                p450_config.get("provenance") if isinstance(p450_config.get("provenance"), Mapping) else None,
            ))
        except (TypeError, ValueError) as exc:
            p450_issues.append({"code": "REDOX_INPUT_UNRESOLVED", "severity": "BLOCK", "message": str(exc)})
        state_data = p450_config.get("catalytic_state")
        if isinstance(state_data, Mapping):
            from .p450.models import P450CatalyticState
            state = P450CatalyticState.from_dict(state_data)
            p450_issues.extend(P450StateRegistry.validate(state))
        elif p450_mode:
            p450_issues.append({"code": "P450_STATE_UNCONFIRMED", "severity": "BLOCK", "message": "catalytic state must be structured and confirmed"})
        for item in p450_issues:
            if hasattr(item, "to_dict"):
                item = item.to_dict()
            blocking.append(f"P450: {item.get('code')}: {item.get('message', '')}")
    protein_forcefield = str(config.get("forcefield", {}).get("protein") or "")
    for detected_center in detected:
        center = dict(detected_center)
        declared = center_configs.get(center["id"], {})
        declared = dict(declared) if isinstance(declared, Mapping) else {}
        center.update(declared)
        center_blockers: list[str] = []
        route = str(center.get("route") or "unconfigured").lower()
        from .heme_runner import load_center_route_evidence
        route_evidence = load_center_route_evidence(config, str(center["id"]))
        if center["component_id"] in ligand_ids:
            center_blockers.append("HEM/HEC 不能作为普通 Ligand 进入 ACPYPE；请使用血红素专用流程")
        if route not in HEME_ROUTES:
            center_blockers.append("尚未选择血红素路线：本地力场模板、MCPB.py、QM/MM 或明确排除")
        if route == "exclude":
            if not str(center.get("exclusion_reason") or "").strip() or not center.get("state_confirmed"):
                center_blockers.append("排除血红素以建立 apo 体系时必须填写理由并确认")
        else:
            for key, label in (
                ("heme_type", "血红素类型"),
                ("oxidation_state", "Fe 氧化态"),
                ("spin_state", "自旋态"),
                ("coordination_number", "配位数"),
            ):
                if center.get(key) in {None, "", 0, "unconfirmed"}:
                    center_blockers.append(f"尚未确认{label}")
            if not center.get("state_confirmed"):
                center_blockers.append("尚未确认氧化态、自旋态与参数来源")
            if not center.get("axial_ligands_confirmed"):
                center_blockers.append("尚未确认轴向配体")
            expected = max(0, int(center.get("coordination_number") or 4) - 4)
            configured_axial = [str(item) for item in center.get("axial_ligands", []) if item]
            known = {item["label"] for item in center.get("axial_candidates", [])}
            center["configured_axial_ligands"] = configured_axial
            if len(configured_axial) != expected:
                center_blockers.append(
                    f"配位数 {center.get('coordination_number')} 需要确认 {expected} 个轴向配体，当前为 {len(configured_axial)} 个"
                )
            unknown = [item for item in configured_axial if item not in known]
            if unknown:
                center_blockers.append("轴向配体不在距离候选中：" + ", ".join(unknown))
        if route == "forcefield-template":
            if not center.get("template_directory"):
                artifacts = route_evidence.get("artifacts", {})
                if isinstance(artifacts, Mapping) and artifacts.get("template_directory"):
                    center["template_directory"] = artifacts["template_directory"]
            extra_blockers, extra_warnings = _template_assets(center, protein_forcefield)
            center_blockers.extend(extra_blockers)
            warnings.extend(f"{center['id']}: {item}" for item in extra_warnings)
            if not str(center.get("parameter_source") or "").strip():
                center_blockers.append("必须记录血红素参数来源/文献")
        elif route == "mcpb" and not center_blockers:
            if route_evidence.get("status") == "PASS":
                center["route_evidence"] = route_evidence
            else:
                component = component_by_id.get(str(center["component_id"]))
                if component is not None:
                    center["mcpb_export"] = _write_mcpb_export(report_root, center, atoms, component)
                center_blockers.append(str(
                    route_evidence.get("detail")
                    or "MCPB.py 全体系参数化尚未完成；运行 heme 预处理后继续"
                ))
        elif route == "qmmm" and not center_blockers:
            if route_evidence.get("status") in {"PASS", "READY_FOR_SYSTEM_BUILD"}:
                center["route_evidence"] = route_evidence
            else:
                center_blockers.append(str(
                    route_evidence.get("detail")
                    or "QM/MM 基础拓扑来源尚未通过预检"
                ))
        center["status"] = "BLOCKED" if center_blockers else "PASS"
        center["blocking"] = center_blockers
        reviewed.append(center)
        blocking.extend(f"{center['id']}: {item}" for item in center_blockers)
    if not detected and center_configs:
        warnings.append("配置包含血红素中心，但输入结构未检测到 HEM/HEME/HEC 中的 Fe")
    p450_projection = p450_identity_projection(config)
    p450_digest = p450_projection_digest(p450_projection)
    if p450_projection.get("normalization_error"):
        identity_issue = {
            "code": "P450_IDENTITY_UNRESOLVED", "severity": "BLOCK",
            "message": p450_projection["normalization_error"],
        }
        p450_issues.append(identity_issue)
        blocking.append(
            "P450: P450_IDENTITY_UNRESOLVED: "
            + str(p450_projection["normalization_error"])
        )
    report = {
        "schema_version": 1,
        "detected": bool(detected),
        "center_count": len(detected),
        "centers": reviewed,
        "blocking": blocking,
        "warnings": warnings,
        "p450_validation": [item.to_dict() if hasattr(item, "to_dict") else item for item in p450_issues],
        "p450_identity": p450_projection,
        "p450_identity_digest": p450_digest,
        "execution_mode": (
            "qmmm" if any(item.get("route") == "qmmm" for item in reviewed)
            else "classical"
        ),
        "classical_md_allowed": (
            ((bool(detected) and not blocking) or not detected)
            and not any(item.get("route") == "qmmm" for item in reviewed)
        ),
    }
    report_root.mkdir(parents=True, exist_ok=True)
    (report_root / "heme_workflow.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    lines = ["# Heme / iron-porphyrin workflow", "", f"- Centers detected: {len(detected)}"]
    for center in reviewed:
        lines.extend([
            "", f"## {center['id']}",
            f"- Route: {center.get('route', 'unconfigured')}",
            f"- Suggested type: {center.get('heme_type_suggestion')}",
            f"- Confirmed state: Fe{center.get('oxidation_state')}, {center.get('spin_state')} spin, coordination {center.get('coordination_number')}",
            f"- Axial candidates: {', '.join(item['label'] + ' (' + str(item['distance_A']) + ' Å)' for item in center.get('axial_candidates', [])) or 'none'}",
            f"- Coordination links: {', '.join(item['heme_atom'] + ' ↔ ' + item['partner'] + ' (' + str(item.get('distance_A')) + ' Å)' for item in center.get('coordination_links', [])) or 'none'}",
            f"- Covalent heme links: {', '.join(item['heme_atom'] + ' ↔ ' + item['partner'] for item in center.get('covalent_crosslinks', [])) or 'none'}",
            f"- Status: {center['status']}",
        ])
        lines.extend(f"  - BLOCK: {item}" for item in center.get("blocking", []))
    (report_root / "heme_workflow.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def embedded_heme_components(
    components: list[Component], config: Mapping[str, Any], report: Mapping[str, Any] | None = None,
) -> list[Component]:
    """Return reviewed template-route hemes that belong inside the receptor topology."""
    passing = {
        str(center.get("component_id"))
        for center in (report or {}).get("centers", [])
        if (
            center.get("route") == "forcefield-template"
            or (
                center.get("route") == "qmmm"
                and str((center.get("qmmm") or {}).get("base_topology_mode") or "forcefield-template")
                == "forcefield-template"
            )
        ) and center.get("status") == "PASS"
    }
    if not report:
        centers = config.get("heme", {}).get("centers", {})
        if isinstance(centers, Mapping):
            passing = {
                str(center_id).split("_fe", 1)[0]
                for center_id, value in centers.items()
                if isinstance(value, Mapping) and (
                    value.get("route") == "forcefield-template"
                    or (
                        value.get("route") == "qmmm"
                        and str((value.get("qmmm") or {}).get("base_topology_mode") or "forcefield-template")
                        == "forcefield-template"
                    )
                )
            }
    if not passing:
        return []
    return [
        component for component in components
        if getattr(component, "id", None) in passing
    ]


def heme_template_directory(config: Mapping[str, Any]) -> Path | None:
    centers = config.get("heme", {}).get("centers", {})
    if not isinstance(centers, Mapping):
        return None
    paths: set[Path] = set()
    from .heme_runner import load_center_route_evidence
    for center_id, value in centers.items():
        if not isinstance(value, Mapping):
            continue
        uses_template = value.get("route") == "forcefield-template" or (
            value.get("route") == "qmmm"
            and str((value.get("qmmm") or {}).get("base_topology_mode") or "forcefield-template")
            == "forcefield-template"
        )
        if not uses_template:
            continue
        configured = str(value.get("template_directory") or "").strip()
        if configured:
            paths.add(Path(configured).expanduser().resolve())
            continue
        evidence = load_center_route_evidence(config, str(center_id))
        artifacts = evidence.get("artifacts", {})
        if isinstance(artifacts, Mapping) and artifacts.get("template_directory"):
            paths.add(Path(str(artifacts["template_directory"])).expanduser().resolve())
    if not paths:
        return None
    if len(paths) != 1:
        raise ValidationError("All template-route heme centers must use the same complete .ff directory")
    return next(iter(paths))


def install_heme_forcefield(config: Mapping[str, Any], output_dir: Path) -> str | None:
    """Copy the reviewed complete .ff package locally and return its pdb2gmx name."""
    source = heme_template_directory(config)
    if source is None:
        return None
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / "autogmx_heme.ff"
    if target.exists():
        raise ValidationError(f"Refusing to overwrite local heme force field: {target}")
    shutil.copytree(source, target)
    return target.stem


def heme_input_files(config: Mapping[str, Any]) -> list[Path]:
    directory = heme_template_directory(config)
    return sorted(path for path in directory.rglob("*") if path.is_file()) if directory else []


def active_qmmm_center(config: Mapping[str, Any]) -> dict[str, Any] | None:
    centers = config.get("heme", {}).get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    selected = [
        {"id": str(center_id), **dict(center)}
        for center_id, center in centers.items()
        if isinstance(center, Mapping) and center.get("route") == "qmmm"
    ]
    if len(selected) > 1:
        raise ValidationError(
            "One whole-system QM/MM run cannot use multiple independent center definitions"
        )
    return selected[0] if selected else None
