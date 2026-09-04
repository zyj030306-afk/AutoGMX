"""Machine-readable analysis plan written before expensive commands start."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from version import __version__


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
    excluded_components: Sequence[str] = (),
) -> dict[str, Any]:
    features = dict(capabilities.get("features") or {})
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
    preprocessing = [
        {
            "id": "trajectory_center",
            "type": "gromacs",
            "status": "pending",
            "dependencies": [],
            "inputs": ["topology", "trajectory", "index"],
            "outputs": ["processed/md_center.xtc"],
            "optional": False,
            "time_filter": True,
            "sampling": True,
        },
        {
            "id": "trajectory_nojump",
            "type": "gromacs",
            "status": "pending",
            "dependencies": ["trajectory_center"],
            "inputs": ["processed/md_center.xtc"],
            "outputs": ["processed/md_nojump.xtc"],
            "optional": False,
            "time_filter": False,
            "sampling": False,
        },
        {
            "id": "trajectory_fit",
            "type": "gromacs",
            "status": "pending",
            "dependencies": ["trajectory_nojump"],
            "inputs": ["processed/md_nojump.xtc"],
            "outputs": ["processed/md_fit.xtc"],
            "optional": False,
            "time_filter": False,
            "sampling": False,
        },
    ]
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
            "dependencies": ["trajectory_fit"],
            "inputs": ["processed/md_fit.xtc"],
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
            "dependencies": ["trajectory_fit"],
            "inputs": ["processed/md_fit.xtc", "index"],
            "outputs": ["distance/receptor_ligands_com_distance.xvg"],
            "optional": True,
        },
        {
            "id": "contacts_batch",
            "type": "gromacs",
            "status": "pending" if mindist_batch and "contacts" in selected_analyses else "disabled",
            "dependencies": ["trajectory_fit"],
            "inputs": ["processed/md_fit.xtc", "index"],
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
            "inputs": ["processed/md_fit.xtc", "index"],
            "outputs": ["distance/per-ligand XVG"],
            "optional": True,
        },
        {
            "id": "contacts_per_ligand_fallback",
            "type": "gromacs",
            "status": "standby",
            "dependencies": ["contacts_batch"],
            "inputs": ["processed/md_fit.xtc", "index"],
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
        "time_range_ns": dict(time_range_ns),
        "sampling": dict(sampling),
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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(dict(plan), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)
    return path
