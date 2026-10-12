"""Machine-readable analysis plan written before expensive commands start."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from version import __version__
from .artifact_manifest import _no_links, _replace_with_retry
from .metric_pbc import resolve_metric_pbc_policy
from .provenance import digest_json
from .runtime_metadata import normalize_runtime_metadata
from .metadata_references import compact_repeated_metadata
from .sasa_surface import audit_sasa_surface
from .selection_identity import build_selection_identity
from .trajectory_roles import AnalysisTrajectoryRouter, METRIC_TRAJECTORY_ROLES
from .scientific_identity import (
    SASA_COMPONENT_IMAGE_REFERENCE,
    SASA_IMAGE_POLICY_ID,
    SASA_MAPPING_DESCRIPTION,
)
from workflow.components import COFACTORS
from workflow.system_builder import read_index_atom_groups


_GEOMETRY_COMMANDS = {
    "distance": "distance", "contacts": "mindist", "hbond": "hbond",
    "sasa": "sasa", "secondary_structure": "dssp",
    "residue_contact_matrix": "mdmat",
    "free_energy_landscape": "pca", "free_energy_basins": "pca",
}


def planned_metric_definitions(
    selected_analyses: Sequence[str], *, index: Path,
    ligand_groups: Sequence[str], capabilities: Mapping[str, Any],
    contact_cutoff_nm: float, contact_atom_basis: str,
    p450_mode: bool = False, probe_radius_nm: float | None = None,
    ndots: int | None = None, receptor_group: str = "Receptor",
    system_type: str = "protein-ligand", sasa_assembly_policy: str = "auto",
) -> dict[str, Any]:
    """Resolve pre-execution scientific roles, PBC and surface membership."""

    features = dict(capabilities.get("features") or {})
    router = AnalysisTrajectoryRouter(None, None)
    roles = {
        metric: router.role_for(metric)
        for metric in selected_analyses if metric in METRIC_TRAJECTORY_ROLES
    }
    if ligand_groups:
        if "rmsd" in selected_analyses:
            roles["ligand_pose_rmsd"] = router.role_for("ligand_pose_rmsd")
        if "rmsf" in selected_analyses:
            roles["ligand_positional_rmsf"] = router.role_for("ligand_positional_rmsf")
    policies = {
        metric: resolve_metric_pbc_policy(
            metric, _GEOMETRY_COMMANDS.get(metric, metric), features,
        ).to_dict()
        for metric in roles
        if metric not in {"ligand_pose_rmsd", "ligand_positional_rmsf"}
    }
    result: dict[str, Any] = {
        "metric_trajectory_role": roles,
        "metric_pbc_policy": policies,
        "trajectory_lineage": {
            "geometry": "whole/effective-reference/nojump/mol-center",
            "aligned": "geometry/rot+trans-fit",
            "sasa": "geometry/framewise receptor-anchored periodic image assembly; no fit",
            "receptor_relative_ligand": (
                "geometry/cumulative nearest-image receptor-relative reconstruction under "
                "the temporal-continuity assumption, then receptor rot+trans fit"
            ),
        },
    }
    if "contacts" in roles:
        result["contact_definition"] = {
            "receptor_selection": "Receptor_Heavy" if contact_atom_basis == "heavy-atom" else receptor_group,
            "ligand_selection": [
                f"{name}_Heavy" if contact_atom_basis == "heavy-atom" else name
                for name in ligand_groups
            ],
            "atom_basis": contact_atom_basis,
            "distance_metric": "minimum_atom_pair",
            "cutoff_nm": float(contact_cutoff_nm),
            "trajectory_role": "geometry",
            "minimum_image_pbc": policies["contacts"]["minimum_image_policy"],
        }
    if "sasa" in roles:
        try:
            index_groups = read_index_atom_groups(Path(index))
        except (OSError, ValueError):
            index_groups = {}
        component_ligands = sorted(
            (name for name in index_groups if name.startswith("Ligand_Component_")
             and name.removeprefix("Ligand_Component_").isdigit()),
            key=lambda name: int(name.removeprefix("Ligand_Component_")),
        )
        sasa_ligands = component_ligands or list(ligand_groups)
        cofactors = sorted(name for name in index_groups if name.upper() in COFACTORS)
        surface = audit_sasa_surface(
            Path(index), required_ligand_groups=sasa_ligands,
            required_cofactor_groups=cofactors, p450_mode=p450_mode,
        )
        result["sasa_surface"] = {
            "status": surface["status"],
            "code": surface["code"],
            "surface_group": "SASA_Surface",
            "surface_membership_sha256": surface.get("surface_membership_sha256"),
            "surface_atom_count": surface.get("surface_atom_count"),
            "surface_components": surface.get("surface_components"),
            "required_ligand_groups": sasa_ligands,
            "required_cofactor_groups": cofactors,
            "p450_mode": bool(p450_mode),
            "context": "complex-context-plus-isolated",
            "probe_radius_nm": probe_radius_nm if probe_radius_nm is not None else "gromacs_default",
            "ndots": ndots if ndots is not None else "gromacs_default",
        }
        from .periodic_assembly import (
            COMPONENT_WHOLE_POLICY_VERSION, SASA_CONTACT_VALIDATION_POLICY,
            discover_sasa_spatial_components, resolve_sasa_assembly_policy,
        )
        spatial = discover_sasa_spatial_components(Path(index))
        assembly = resolve_sasa_assembly_policy(
            system_type=system_type,
            component_count=1 + len(spatial.get("components") or ()),
            requested=sasa_assembly_policy,
        )
        result["sasa_spatial_definition"] = {
            "definition_version": "sasa-spatial-assembly-v1",
            "membership_status": surface.get("status"),
            "membership_sha256": surface.get("surface_membership_sha256"),
            "component_resolution_status": spatial.get("status"),
            "component_resolution_code": spatial.get("code"),
            "component_atom_counts": spatial.get("component_atom_counts"),
            "component_roles": spatial.get("component_roles"),
            "surface_components": spatial.get("components"),
            "assembly_policy": assembly,
            "trajectory_role": "SASAAnalysisTrajectory",
            "image_policy_id": SASA_IMAGE_POLICY_ID,
            "mapping_description": SASA_MAPPING_DESCRIPTION,
            "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
            "temporal_status": "NOT_APPLICABLE",
            "fitting_applied": False,
            "compactness_validation_policy": SASA_CONTACT_VALIDATION_POLICY,
        }
        complex_observable = {
            "observable_type": "complex_context_sasa",
            "trajectory_role": "SASAAnalysisTrajectory",
            "surface_selection": "SASA_Surface",
            "surface_membership_sha256": surface.get("surface_membership_sha256"),
            "assembly_policy": assembly,
            "image_policy_id": SASA_IMAGE_POLICY_ID,
            "mapping_description": SASA_MAPPING_DESCRIPTION,
            "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
            "temporal_status": "NOT_APPLICABLE",
            "compactness_validation_policy": SASA_CONTACT_VALIDATION_POLICY,
            "requires": ["canonical_surface", "output_subset", "spatial_assembly", "compactness"],
        }
        isolated_observables = [
            {
                "observable_type": "isolated_ligand_sasa",
                "trajectory_role": "geometry",
                "surface_selection": ligand,
                "output_selection": ligand,
                "selection_membership_sha256": build_selection_identity(Path(index), ligand).get("membership_sha256"),
                "selection_atom_count": len(index_groups.get(ligand) or ()),
                "whole_definition": COMPONENT_WHOLE_POLICY_VERSION,
                "requires": ["exact_ndx_membership", "component_whole", "finite_coordinates"],
            }
            for ligand in sasa_ligands
        ]
        result["sasa_observables"] = {
            "complex_context": complex_observable,
            "isolated_ligands": isolated_observables,
        }
        result["sasa_observable_definition_digests"] = {
            "complex_context": digest_json(complex_observable),
            "isolated_ligands": {
                item["output_selection"]: digest_json(item)
                for item in isolated_observables
            },
        }
    if any(metric in roles for metric in ("rmsd", "rmsf")) and ligand_groups:
        from .periodic_assembly import (
            LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD,
            LIGAND_NEAREST_IMAGE_ASSUMPTION,
            LIGAND_SPARSE_INTERVAL_PS,
            LIGAND_TEMPORAL_ASSESSMENT_POLICY_VERSION,
            LIGAND_TEMPORAL_IMAGE_POLICY,
            MULTICHAIN_ANCHOR_POLICY_VERSION,
        )
        result["ligand_image_definition"] = {
            "definition_version": "receptor-relative-ligand-image-v1",
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "policy": LIGAND_TEMPORAL_IMAGE_POLICY,
            "assumption": LIGAND_NEAREST_IMAGE_ASSUMPTION,
            "temporal_unwrap_assessment_policy": {
                "schema_type": "LigandTemporalUnwrapAssessment",
                "policy_version": LIGAND_TEMPORAL_ASSESSMENT_POLICY_VERSION,
                "method": "Wigner-Seitz branch margin and sparse-cadence evidence",
                "risk_threshold_nearest_to_alternative_ratio": LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD,
                "sparse_interval_ps": LIGAND_SPARSE_INTERVAL_PS,
                "requires": ["minimum_image_step", "sampling_interval", "lattice_tie_frames", "risk_frames"],
            },
            "anchor_validation_policy": {
                "policy_version": MULTICHAIN_ANCHOR_POLICY_VERSION,
                "multichain_valid_code": "MULTICHAIN_LIGAND_ANCHOR_VALIDATED",
                "multichain_unverified_code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
            },
            "component_image_reference": {"mode": "center_of_geometry", "version": 1},
            "image_anchor": "Receptor",
            "mapping_policy": "continuous minimum-image unwrapping of ligand-minus-receptor displacement",
            "pocket_tether": False,
            "observable": "protein-aligned ligand positional motion",
            "minimum_image_mapping_heuristic": True,
        }
    # Selection identity enters the planned digest only when this run includes
    # a V10 spatial observable. Unchanged receptor-only analyses retain the
    # V9 numeric cache identity; the input index hash already guards their
    # exact group membership.
    if "sasa" in roles or "ligand_image_definition" in result:
        try:
            index_groups = read_index_atom_groups(Path(index))
        except (OSError, ValueError):
            index_groups = {}
        identity_groups = []
        identity_groups.extend(
            name for name in ("Complex", "Selected_Complex", "Molecular_Complex")
            if name in index_groups
        )
        if "rmsd" in roles:
            identity_groups.extend(
                f"{name}_Heavy" if f"{name}_Heavy" in index_groups else name
                for name in ligand_groups
            )
        if "rmsf" in roles:
            identity_groups.extend(ligand_groups)
        result["selection_identity_definition_version"] = "selection-taxonomy-v1"
        result["selection_identities"] = {
            name: {
                key: value for key, value in build_selection_identity(Path(index), name).items()
                if key not in {"index_path", "index_sha256"}
            }
            for name in dict.fromkeys(identity_groups)
            if name in index_groups
        }
    if "ligand_image_definition" in result:
        result["ligand_positional_observable_definition_digests"] = {
            name: digest_json({
                "observable_type": name,
                "image_definition": result["ligand_image_definition"],
                "selection_identities": {
                    key: value for key, value in result.get("selection_identities", {}).items()
                    if key.startswith("Ligand")
                },
            })
            for name in ("ligand_pose_rmsd", "ligand_positional_rmsf")
            if (name == "ligand_pose_rmsd" and "rmsd" in roles)
            or (name == "ligand_positional_rmsf" and "rmsf" in roles)
        }
    return result


def build_planned_analysis_definition(
    *,
    inputs: Mapping[str, Any],
    selected_analyses: Sequence[str],
    time_range_ns: Mapping[str, Any],
    scientific_options: Mapping[str, Any],
    groups: Mapping[str, Any] | None = None,
    multimer_mode: bool = False,
) -> dict[str, Any]:
    """Build the pre-execution scientific request used by resume/cache gates.

    This function intentionally contains no realized trajectory or command
    evidence.  The resulting JSON object is persisted in the plan and later
    extended by the pipeline with a separate realized definition.
    """

    return {
        "schema_version": 1,
        "kind": "PlannedAnalysisDefinition",
        "inputs": dict(inputs),
        "selected_analyses": list(selected_analyses),
        "time_range_ns": dict(time_range_ns),
        "multimer_mode": bool(multimer_mode),
        "groups": dict(groups or {}),
        "scientific_options": dict(scientific_options),
    }


def build_realized_analysis_definition(
    *, planned: Mapping[str, Any],
    realized: Mapping[str, Any],
) -> dict[str, Any]:
    """Combine observed evidence, normalizing only runtime path metadata."""

    return normalize_runtime_metadata({
        "schema_version": 1,
        "kind": "RealizedAnalysisDefinition",
        "planned_definition": dict(planned),
        "realized": dict(realized),
    })


def build_analysis_plan(
    *,
    inputs: Mapping[str, Any],
    selected_analyses: Sequence[str],
    ligand_groups: Sequence[str],
    time_range_ns: Mapping[str, float | None],
    sampling: Mapping[str, Any],
    capabilities: Mapping[str, Any],
    estimated_command_count: int,
    generate_complex_only: bool,
    multimer_mode: bool = False,
    excluded_components: Sequence[str] = (),
    contact_cutoff_nm: float = 0.45,
    contact_atom_basis: str = "heavy-atom",
    pca_mass_weighting: bool = False,
    cluster_cutoff_nm: float = 0.2,
) -> dict[str, Any]:
    features = dict(capabilities.get("features") or {})
    router = AnalysisTrajectoryRouter(None, None)
    multiple_ligands = len(ligand_groups) > 1
    distance_batch = bool(
        multiple_ligands
        and features.get("distance_selection_file")
        and features.get("distance_all_output")
    )
    mindist_batch = bool(
        multiple_ligands
        and features.get("mindist_multiple_groups")
        and features.get("mindist_distance_output")
        and features.get("mindist_contact_output")
    )
    if multimer_mode:
        preprocessing = [
            {
                "id": "trajectory_whole", "type": "gromacs", "status": "pending",
                "dependencies": [], "inputs": ["topology", "trajectory", "index"],
                "outputs": ["processed/md_whole.xtc"], "optional": False,
                "time_filter": True, "sampling": False, "pbc_policy": "whole",
            },
            {
                "id": "trajectory_cluster", "type": "gromacs", "status": "pending",
                "dependencies": ["trajectory_whole"], "inputs": ["processed/md_whole.xtc"],
                "outputs": ["processed/md_cluster.xtc"], "optional": False,
                "time_filter": False, "sampling": False,
                "pbc_policy": "cluster(Multimer_Aggregate)",
            },
            {
                "id": "trajectory_center", "type": "gromacs", "status": "pending",
                "dependencies": ["trajectory_cluster"], "inputs": ["processed/md_cluster.xtc"],
                "outputs": ["processed/md_center.xtc"], "optional": False,
                "time_filter": False, "sampling": False,
                "pbc_policy": "mol-center aggregate",
            },
        ]
    else:
        preprocessing = [
            {
                "id": "trajectory_whole", "type": "gromacs", "status": "pending",
                "dependencies": [], "inputs": ["topology", "trajectory", "index"],
                "outputs": ["processed/md_whole.xtc"], "optional": False,
                "time_filter": True, "sampling": False, "pbc_policy": "whole",
            },
            {
                "id": "effective_pbc_reference", "type": "gromacs", "status": "pending",
                "dependencies": ["trajectory_whole"], "inputs": ["processed/md_whole.xtc"],
                "outputs": ["processed/effective_pbc_reference.gro"], "optional": False,
                "time_filter": False, "sampling": False,
            },
            {
                "id": "trajectory_nojump", "type": "gromacs", "status": "pending",
                "dependencies": ["effective_pbc_reference"],
                "inputs": ["processed/md_whole.xtc", "processed/effective_pbc_reference.gro"],
                "outputs": ["processed/md_nojump.xtc"], "optional": False,
                "time_filter": False, "sampling": False,
                "pbc_policy": "nojump before center",
            },
            {
                "id": "trajectory_center", "type": "gromacs", "status": "pending",
                "dependencies": ["trajectory_nojump"], "inputs": ["processed/md_nojump.xtc"],
                "outputs": ["processed/md_center.xtc"], "optional": False,
                "time_filter": False, "sampling": False,
            },
        ]
    preprocessing.append({
        "id": "geometry_reference", "type": "gromacs", "status": "pending",
        "dependencies": ["trajectory_center"], "inputs": ["processed/md_center.xtc"],
        "outputs": ["processed/geometry_reference.gro"], "optional": False,
        "time_filter": False, "sampling": False,
    })
    preprocessing.append({
        "id": "trajectory_fit", "type": "gromacs", "status": "pending",
        "dependencies": ["trajectory_center"], "inputs": ["processed/md_center.xtc"],
        "outputs": ["processed/md_fit.xtc"], "optional": False,
        "time_filter": False, "sampling": False, "fit_policy": "rot+trans",
    })
    if "sasa" in selected_analyses:
        preprocessing.append({
            "id": "sasa_surface_assembly", "type": "analysis_spatial_transform",
            "status": "pending", "dependencies": ["trajectory_center", "geometry_reference"],
            "inputs": ["processed/md_center.xtc", "processed/geometry_reference.gro", "index"],
            "outputs": ["processed/spatial/sasa_analysis.trr"],
            "optional": False, "fit_policy": "none",
            "assembly_policy": "resolved SASAAssemblyPolicy",
        })
    has_ligand_pose = bool(ligand_groups) and bool({"rmsd", "rmsf"} & set(selected_analyses))
    if has_ligand_pose:
        preprocessing.append({
            "id": "receptor_relative_ligand", "type": "analysis_spatial_transform",
            "status": "pending", "dependencies": ["trajectory_center", "geometry_reference"],
            "inputs": ["processed/md_center.xtc", "processed/geometry_reference.gro", "index"],
            "outputs": [
                "processed/spatial/receptor_relative_unfitted.trr",
                "processed/spatial/receptor_relative_ligand.xtc",
            ],
            "optional": False, "fit_policy": "rot+trans receptor Backbone after imaging",
            "pocket_tether": False,
            "image_policy": "TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY",
            "component_image_reference": {"mode": "center_of_geometry", "version": 1},
        })
    preprocessing.append({
        "id": "heavy_analysis_sampling", "type": "gromacs", "status": "pending",
        "dependencies": ["trajectory_fit"], "inputs": ["processed/md_fit.xtc"],
        "outputs": ["processed/heavy/heavy_uniform.xtc"], "optional": True,
        "time_filter": False, "sampling": True,
        "sampling_policy": "post-PBC analysis-specific downsampling",
    })
    if generate_complex_only:
        preprocessing.append({
            "id": "complex_only_export",
            "type": "gromacs",
            "status": "pending",
            "dependencies": ["trajectory_fit"],
            "inputs": ["processed/md_fit.xtc"],
            "outputs": ["processed/complex_fit.xtc"],
            "optional": True,
            "explicitly_requested": True,
        })

    def figure_scope(name: str) -> dict[str, Any]:
        paired = name in {"hbond", "distance", "contacts"}
        if paired:
            object_scope = {
                "object_a": "Protein or Nucleic receptor index group",
                "object_b": list(ligand_groups),
                "one_figure_per_target": True,
            }
        elif name in {"dccm", "residue_contact_matrix"}:
            object_scope = {
                "object_a": "receptor residue i",
                "object_b": "receptor residue j",
                "one_figure_per_target": False,
            }
        else:
            object_scope = {
                "object_a": (
                    "Backbone" if name in {"pca", "clustering", "rmsd"}
                    else "metric-specific selected group"
                ),
                "object_b": None,
                "one_figure_per_target": False,
            }
        return {
            "object_scope": object_scope,
            "must_record": [
                "object name", "component ID", "role", "index/atom selection",
                "reference/fitting definition", "time interval", "axis units",
                "scientific question",
            ],
            "interpretation_policy": (
                "Use only observed values; distinguish time frames from residues, "
                "modes, clusters and matrix cells; do not infer causality."
            ),
        }

    analysis_tasks = [
        {
            "id": f"analysis_{name}",
            "analysis": name,
            "type": "gromacs_or_postprocess",
            "status": "pending",
            "dependencies": (
                ["sasa_surface_assembly"] if name == "sasa" else
                ["trajectory_center"] if router.role_for(name) == "geometry" else
                ["trajectory_fit", "receptor_relative_ligand"]
                if name in {"rmsd", "rmsf"} and has_ligand_pose else
                ["trajectory_fit"]
            ),
            "inputs": (
                ["processed/spatial/sasa_analysis.trr"] if name == "sasa" else
                ["processed/md_center.xtc"] if router.role_for(name) == "geometry" else
                ["processed/md_fit.xtc", "processed/spatial/receptor_relative_ligand.xtc"]
                if name in {"rmsd", "rmsf"} and has_ligand_pose else
                ["processed/md_fit.xtc"]
            ),
            "metric_trajectory_role": router.role_for(name),
            "selection_trajectory_roles": (
                {
                    "complex_context": "SASAAnalysisTrajectory",
                    "isolated_ligand": "geometry",
                }
                if name == "sasa" else
                {
                    "receptor_or_complex": "aligned",
                    "ligand_pose_or_positional": "ReceptorRelativeLigandTrajectory",
                }
                if name in {"rmsd", "rmsf"} and has_ligand_pose else
                {"default_selection": router.role_for(name)}
            ),
            **({
                "observable_dependencies": {
                    "complex_context_sasa": ["sasa_surface_assembly"],
                    "isolated_ligand_sasa": ["trajectory_center", "component_whole_validation"],
                },
            } if name == "sasa" else {}),
            "outputs": [],
            "optional": True,
            "execution_mode": (
                "batch" if name == "distance" and distance_batch
                else "batch" if name == "contacts" and mindist_batch
                else "per_ligand" if name in {"distance", "contacts", "hbond"}
                else "single"
            ),
            "figure_reporting": figure_scope(name),
        }
        for name in selected_analyses
    ]
    batch_tasks = [
        {
            "id": "distance_batch",
            "type": "gromacs",
            "status": "pending" if distance_batch and "distance" in selected_analyses else "disabled",
            "dependencies": ["trajectory_center"],
            "inputs": ["processed/md_center.xtc", "index"],
            "outputs": ["distance/receptor_ligands_com_distance.xvg"],
            "optional": True,
        },
        {
            "id": "contacts_batch",
            "type": "gromacs",
            "status": "pending" if mindist_batch and "contacts" in selected_analyses else "disabled",
            "dependencies": ["trajectory_center"],
            "inputs": ["processed/md_center.xtc", "index"],
            "outputs": [
                "contacts/receptor_ligands_minimum_distance.xvg",
                "contacts/receptor_ligands_contact_count.xvg",
            ],
            "optional": True,
        },
    ]
    fallback_tasks = [
        {
            "id": "distance_per_ligand_fallback",
            "type": "gromacs",
            "status": "standby",
            "dependencies": ["distance_batch"],
            "inputs": ["processed/md_center.xtc", "index"],
            "outputs": ["distance/per-ligand XVG"],
            "optional": True,
        },
        {
            "id": "contacts_per_ligand_fallback",
            "type": "gromacs",
            "status": "standby",
            "dependencies": ["contacts_batch"],
            "inputs": ["processed/md_center.xtc", "index"],
            "outputs": ["contacts/per-ligand minimum-distance and contact-count XVG"],
            "optional": True,
        },
    ]
    return {
        "schema_version": 1,
        "version": __version__,
        "workflow_version": __version__,
        "status": "planned",
        "input_files": dict(inputs),
        "inputs": dict(inputs),
        "time_range": {
            "start_ns": time_range_ns.get("start"),
            "end_ns": time_range_ns.get("end"),
        },
        "selected_analyses": list(selected_analyses),
        "selected_ligands": list(ligand_groups),
        "ligand_groups": list(ligand_groups),
        "excluded_components": list(excluded_components),
        "multimer_mode": bool(multimer_mode),
        "time_range_ns": dict(time_range_ns),
        "sampling": dict(sampling),
        "actual_sampling": dict(sampling.get("actual_sampling") or {}),
        "scientific_definition": {
            "pbc_policy": (
                "whole -> effective-first-frame nojump -> mol-center -> rot+trans fit"
                if not multimer_mode else
                "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"
            ),
            "contact_atom_basis": str(contact_atom_basis),
            "contact_cutoff_nm": float(contact_cutoff_nm),
            "clustering": {
                "method": "gromos",
                "atom_selection": "Backbone",
                "rmsd_cutoff_nm": float(cluster_cutoff_nm),
                "cutoff_is_configurable_preset": True,
            },
            "sasa": "complex-context outputs plus isolated-ligand outputs",
            "pca_mass_weighting": bool(pca_mass_weighting),
            "fel": "relative sampled probability landscape; zero-count bins masked",
        },
        "gromacs_capabilities": dict(capabilities),
        "estimated_gromacs_commands": max(1, int(estimated_command_count)),
        "estimated_command_count": max(1, int(estimated_command_count)),
        "preprocessing_tasks": preprocessing,
        "preprocessing": preprocessing,
        "analysis_tasks": analysis_tasks,
        "tasks": analysis_tasks,
        "batch_tasks": batch_tasks,
        "fallback_tasks": fallback_tasks,
        "fallback_policy": {
            "distance": "per-ligand when batch command or legend mapping fails",
            "contacts": "per-ligand when either batch XVG is missing or ambiguous",
        },
        "figure_description_contract": {
            "schema_version": 2,
            "required_fields": [
                "object_a", "object_b", "selections", "reference",
                "time_range", "units", "method", "question",
            ],
            "single_object_policy": (
                "Record object_b as not applicable instead of inventing a pair."
            ),
            "legacy_policy": (
                "Infer only standard index groups from filenames and mark unknown "
                "component identities as unrecorded."
            ),
        },
    }


def write_analysis_plan(path: Path, plan: Mapping[str, Any]) -> Path:
    path = Path(path).absolute()
    _no_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    compacted = compact_repeated_metadata(plan)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            for chunk in json.JSONEncoder(ensure_ascii=False, indent=2).iterencode(compacted):
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        _no_links(path)
        _replace_with_retry(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return path
