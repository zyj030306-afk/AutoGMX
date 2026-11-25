"""Derive external runtime requirements from one saved project configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class ProjectEnvironmentRequirements:
    """Capabilities that must exist before this specific project can validate."""

    needs_ligand_toolchain: bool
    reasons: tuple[str, ...]
    needs_mcpb_toolchain: bool = False
    needs_external_qm: bool = False
    needs_qmmm_cp2k: bool = False
    needs_acpype_toolchain: bool = False


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _positive_amount(value: Any) -> bool:
    try:
        return float(value or 0) > 0
    except (TypeError, ValueError):
        return False


def project_environment_requirements(
    config: Mapping[str, Any],
) -> ProjectEnvironmentRequirements:
    """Return project-triggered requirements without probing or changing a system."""
    reasons: list[str] = []
    ligands = _mapping(config.get("ligands"))
    component_roles = _mapping(config.get("components"))
    selected_raw = component_roles.get("ligands")
    selected = (
        tuple(str(item) for item in selected_raw)
        if isinstance(selected_raw, (list, tuple)) else tuple(str(item) for item in ligands)
    )
    for component_id in selected:
        item = _mapping(ligands.get(component_id, {}))
        if str(item.get("parameterization") or "import").strip().lower() == "acpype":
            reasons.append(f"Ligand {component_id}")

    if not ligands:
        ligand = _mapping(config.get("ligand"))
        if str(ligand.get("parameterization") or "import").strip().lower() == "acpype":
            component = component_roles.get("ligand") or "legacy"
            reasons.append(f"Ligand {component}")

    environment = _mapping(config.get("environment"))
    solution = _mapping(environment.get("solution"))
    if (
        _positive_amount(solution.get("amount"))
        and str(solution.get("parameterization") or "import").strip().lower() == "acpype"
    ):
        reasons.append(f"溶液组分 {solution.get('component') or '未命名'}")

    buffer_config = _mapping(environment.get("buffer"))
    if bool(buffer_config.get("explicit", False)):
        buffer_name = str(buffer_config.get("name") or "未命名")
        normalized_name = buffer_name.strip().lower()
        if normalized_name in {"phosphate", "potassium-phosphate", "k2hpo4/kh2po4"}:
            method = str(buffer_config.get("parameterization") or "acpype").lower()
        else:
            model = _mapping(buffer_config.get("explicit_model"))
            method = str(model.get("parameterization") or "acpype").lower()
        if method == "acpype":
            reasons.append(f"显式缓冲液 {buffer_name}")

    needs_acpype = bool(reasons)
    needs_mcpb = False
    needs_external_qm = False
    needs_qmmm_cp2k = False
    heme = _mapping(config.get("heme"))
    centers = _mapping(heme.get("centers"))
    for center_id, raw_center in centers.items():
        center = _mapping(raw_center)
        route = str(center.get("route") or "unconfigured").strip().lower()
        if route == "mcpb":
            needs_mcpb = True
            reasons.append(f"血红素中心 {center_id} 的 MCPB.py 参数化")
            mcpb = _mapping(center.get("mcpb"))
            if str(mcpb.get("qm_engine") or "manual").lower() != "manual":
                needs_external_qm = True
        elif route == "qmmm":
            needs_qmmm_cp2k = True
            qmmm = _mapping(center.get("qmmm"))
            if str(qmmm.get("base_topology_mode") or "forcefield-template") == "mcpb":
                needs_mcpb = True
                reasons.append(f"血红素中心 {center_id} 的 QM/MM 基础 MCPB.py 拓扑")

    unique_reasons = tuple(dict.fromkeys(reasons))
    return ProjectEnvironmentRequirements(
        bool(unique_reasons), unique_reasons,
        needs_mcpb_toolchain=needs_mcpb,
        needs_external_qm=needs_external_qm,
        needs_qmmm_cp2k=needs_qmmm_cp2k,
        needs_acpype_toolchain=needs_acpype,
    )
