"""Periodic-image assembly for SASA surfaces and receptor-relative ligands."""

from __future__ import annotations

from hashlib import sha256
import itertools
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence, TypedDict

import numpy as np

from workflow.components import COFACTORS
from workflow.solvent_selection import METAL_RESIDUES
from workflow.system_builder import read_index_atom_groups
from .scientific_identity import (
    SASA_COMPONENT_IMAGE_REFERENCE,
    SASA_IMAGE_POLICY_ID,
    SASA_MAPPING_DESCRIPTION,
    SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE,
)


SASA_ASSEMBLY_POLICIES = frozenset({
    "single_bound_complex",
    "multi_component_bound_complex",
    "membrane_or_extended_system",
    "independent_solutes",
})

# V11 keeps the SASA and ligand image contracts explicit and separate.
SASA_IMAGE_POLICY = SASA_IMAGE_POLICY_PER_FRAME_NEAREST_IMAGE
SASA_CONTACT_VALIDATION_POLICY = "representative-atom-contact-exact-lattice-v2"
COMPONENT_WHOLE_POLICY_VERSION = "component-whole-v2-exact-lattice"
MULTICHAIN_ANCHOR_POLICY_VERSION = "multichain-geometry-cluster-spatial-v3"
LIGAND_TEMPORAL_IMAGE_POLICY = "TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY"
LIGAND_TEMPORAL_ASSESSMENT_POLICY_VERSION = "v11-nearest-lattice-cadence-v2"
LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD = 0.8
LIGAND_SPARSE_INTERVAL_PS = 1000.0
LIGAND_NEAREST_IMAGE_ASSUMPTION = (
    "successive saved frames are sufficiently sampled for nearest-image "
    "continuity to be physically meaningful"
)


class LigandTemporalUnwrapAssessment(TypedDict, total=False):
    policy_version: str
    status: str
    code: str
    nearest_image_continuity_assumption: str
    minimum_image_step: dict[str, Any]
    sampling_interval: dict[str, Any]
    lattice_tie_frames: list[dict[str, Any]]
    risk_frames: list[dict[str, Any]]
    velocity_evidence_available: bool
    velocity_evidence_used: bool
    predictive_evidence_available: bool
    confidence: str
    heuristic: bool
    reason: str


class SASAAssemblyPolicy(TypedDict, total=False):
    status: str
    code: str
    policy: str
    system_type: str
    component_count: int
    anchor_policy: str
    image_policy_id: str
    mapping_description: str
    component_image_reference: dict[str, Any]
    threshold_kind: str
    heuristic: bool
    reason: str


class SASASurfaceSpatialDefinition(TypedDict, total=False):
    status: str
    code: str
    surface_group: str
    surface_atom_count: int
    surface_atom_indices: list[int]
    membership_sha256: str
    receptor_chain_partition: dict[str, Any]
    anchor_components: list[dict[str, Any]]
    components: list[dict[str, Any]]
    component_atom_counts: dict[str, int]
    component_roles: dict[str, str]
    assembly_policy: SASAAssemblyPolicy
    image_policy_id: str
    mapping_description: str
    component_image_reference: dict[str, Any]
    trajectory_role: str
    path: str
    sha256: str
    source_sha256: str
    parent_sha256: str
    atom_count: int
    time_evidence: dict[str, Any]
    box_preserved: bool
    atom_order_preserved: bool
    fitting_applied: bool
    continuity_validation: dict[str, Any]
    geometry_validation_status: str
    internal_geometry_status: str
    component_topology_validation: dict[str, Any]
    compactness_validation: dict[str, Any]


def _receptor_anchor_partition(
    groups: Mapping[str, Sequence[int]], receptor_group: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Resolve the exact, disjoint receptor-chain partition from NDX members."""

    receptor = set(map(int, groups.get(receptor_group) or ()))
    chain_names = sorted(
        (
            name for name, members in groups.items()
            if name.startswith("Protein_Chain_")
            and name.removeprefix("Protein_Chain_").isdigit()
        ),
        key=lambda name: int(name.removeprefix("Protein_Chain_")),
    )
    if not chain_names:
        members = sorted(receptor)
        anchor = {
            "component_id": receptor_group,
            "role": "receptor_anchor",
            "atom_indices": members,
            "membership_sha256": _member_hash(members),
        }
        return [anchor], {
            "status": "NOT_APPLICABLE",
            "code": "SINGLE_RECEPTOR_ANCHOR",
            "receptor_group": receptor_group,
            "chain_count": 0,
            "atom_indices": members,
            "membership_sha256": _member_hash(members),
            "exact_union": True,
            "pairwise_disjoint": True,
            "chains": [],
        }

    chain_sets = [set(map(int, groups[name])) for name in chain_names]
    chain_union = set().union(*chain_sets)
    overlap_atoms: set[int] = set()
    overlap_pairs: list[list[str]] = []
    for left_index, left in enumerate(chain_sets):
        for right_index in range(left_index + 1, len(chain_sets)):
            overlap = left & chain_sets[right_index]
            if overlap:
                overlap_atoms.update(overlap)
                overlap_pairs.append([chain_names[left_index], chain_names[right_index]])
    exact_union = chain_union == receptor
    pairwise_disjoint = not overlap_atoms
    empty_chains = [
        name for name, members in zip(chain_names, chain_sets, strict=True)
        if not members
    ]
    valid_partition = exact_union and pairwise_disjoint and not empty_chains
    chains = [
        {
            "component_id": name,
            "role": (
                "receptor_primary_anchor" if position == 0
                else "receptor_anchor_subunit"
            ),
            "atom_indices": sorted(members),
            "membership_sha256": _member_hash(sorted(members)),
        }
        for position, (name, members) in enumerate(zip(chain_names, chain_sets, strict=True))
    ]
    partition = {
        "status": "VALID" if valid_partition else "INVALID",
        "code": (
            "MULTICHAIN_RECEPTOR_PARTITION_VALID"
            if valid_partition
            else "MULTICHAIN_RECEPTOR_PARTITION_INVALID"
        ),
        "receptor_group": receptor_group,
        "chain_count": len(chains),
        "atom_indices": sorted(receptor),
        "membership_sha256": _member_hash(sorted(receptor)),
        "exact_union": exact_union,
        "pairwise_disjoint": pairwise_disjoint,
        "missing_receptor_atoms": sorted(receptor - chain_union),
        "outside_receptor_atoms": sorted(chain_union - receptor),
        "overlap_atoms": sorted(overlap_atoms),
        "overlap_pairs": overlap_pairs,
        "empty_chains": empty_chains,
        "chains": chains,
    }
    return chains, partition


def resolve_sasa_assembly_policy(
    *, system_type: str | None, component_count: int,
    requested: str | None = None,
) -> SASAAssemblyPolicy:
    """Choose only the soluble bound-complex policies with defined semantics."""

    request = str(requested or "auto").strip().casefold()
    system = str(system_type or "protein-ligand").strip().casefold()
    supported_systems = {
        "protein", "protein-only", "protein-ligand", "protein-protein", "dna", "rna",
        "enzyme-substrate", "metalloenzyme",
    }
    if request != "auto" and request not in SASA_ASSEMBLY_POLICIES:
        return {
            "status": "UNSUPPORTED", "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "policy": request, "reason": "unknown assembly policy",
        }
    if (
        request in {"membrane_or_extended_system", "independent_solutes"}
        or "membrane" in system or "extended" in system or system == "other"
        or system not in supported_systems
    ):
        return {
            "status": "UNSUPPORTED", "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "policy": request if request != "auto" else system,
            "reason": "no reviewed spatial assembly definition is configured for this system",
        }
    selected = request if request != "auto" else (
        "single_bound_complex" if int(component_count) <= 2
        else "multi_component_bound_complex"
    )
    if selected not in {"single_bound_complex", "multi_component_bound_complex"}:
        return {
            "status": "UNSUPPORTED", "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "policy": selected, "reason": "assembly policy has no implementation",
        }
    return {
        "status": "SUPPORTED", "code": "SASA_ASSEMBLY_POLICY_SUPPORTED",
        "policy": selected,
        "system_type": system,
        "component_count": int(component_count),
        "anchor_policy": "receptor_group_center_of_geometry",
        "image_policy_id": SASA_IMAGE_POLICY_ID,
        "mapping_description": SASA_MAPPING_DESCRIPTION,
        "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
        "threshold_kind": "none; lattice-image consistency only",
        "heuristic": True,
    }


def discover_sasa_spatial_components(index: Path) -> SASASurfaceSpatialDefinition:
    """Partition the canonical surface into disjoint, evidenced components."""

    try:
        groups = read_index_atom_groups(Path(index))
    except (OSError, ValueError) as exc:
        return {"status": "INVALID", "code": "SASA_SURFACE_UNAVAILABLE", "reason": str(exc)}
    surface = set(groups.get("SASA_Surface") or ())
    receptor_group = next(
        (name for name in ("Receptor", "Protein", "Nucleic") if groups.get(name)),
        None,
    )
    if not surface or receptor_group is None:
        return {
            "status": "INVALID", "code": "SASA_SURFACE_UNAVAILABLE",
            "reason": "canonical surface or receptor anchor is absent",
        }
    receptor = set(groups[receptor_group])
    if not receptor <= surface:
        return {
            "status": "INVALID", "code": "SASA_SURFACE_COMPONENT_OUTSIDE_SURFACE",
            "reason": "receptor anchor is not a subset of SASA_Surface",
        }

    anchors, chain_partition = _receptor_anchor_partition(groups, receptor_group)
    if chain_partition["status"] == "INVALID":
        return {
            "status": "INVALID",
            "code": "MULTICHAIN_RECEPTOR_PARTITION_INVALID",
            "reason": (
                "Protein_Chain_* groups must be pairwise disjoint and their union "
                "must equal Receptor exactly"
            ),
            "receptor_chain_partition": chain_partition,
            "anchor_components": anchors,
        }

    candidates: list[dict[str, Any]] = []

    def add(name: str, role: str) -> None:
        members = set(groups.get(name) or ())
        if not members:
            return
        if not members <= surface:
            raise ValueError(f"component group {name!r} is outside SASA_Surface")
        if members & receptor:
            raise ValueError(f"component group {name!r} overlaps the receptor anchor")
        if any(members == set(item["atom_indices"]) for item in candidates):
            return
        if any(members & set(item["atom_indices"]) for item in candidates):
            raise ValueError(f"component group {name!r} partially overlaps another component")
        candidates.append({"component_id": name, "role": role, "atom_indices": sorted(members)})

    covered = set(receptor)
    selected_ligand_groups = sorted(
        (name for name in groups
         if name.startswith("Ligand_Component_")
         and name.removeprefix("Ligand_Component_").isdigit()
         and groups.get(name)),
        key=lambda name: int(name.removeprefix("Ligand_Component_")),
    )
    if not selected_ligand_groups:
        selected_ligand_groups = sorted(
            name for name in groups
            if name.startswith("Ligand_") and name != "Ligand_Heavy"
            and not name.endswith("_Heavy") and groups.get(name)
        )
    configured_bound = set(
        groups.get("Molecular_Complex_Cofactors")
        or groups.get("SASA_Bound_Components")
        or ()
    )
    cofactor_groups = sorted(
        name for name in groups
        if name.upper() in COFACTORS and groups.get(name)
        and set(groups[name]) <= surface
    )
    bound_metal_groups = sorted(
        name for name in groups
        if name.upper() in METAL_RESIDUES and groups.get(name)
        and set(groups[name]) <= configured_bound
        and set(groups[name]) <= surface
    )
    bound = set(groups.get("SASA_Bound_Components") or ()) & surface
    component_ranges = sorted(
        (name for name in groups
         if name.startswith("Component_") and groups.get(name)
         and set(groups[name]) <= bound),
        key=lambda name: (
            name.removeprefix("Component_").isdigit(), name.casefold(),
        ),
    )
    try:
        for name in selected_ligand_groups:
            add(name, "selected_ligand")
        for name in component_ranges:
            members = set(groups[name])
            if members & receptor:
                raise ValueError(
                    f"configured bound component group {name!r} overlaps the receptor anchor"
                )
            if members <= covered or any(members == set(c["atom_indices"]) for c in candidates):
                continue
            if members & bound:
                add(name, "configured_bound_component")
        for name in cofactor_groups:
            members = set(groups[name])
            if members & receptor:
                raise ValueError(f"cofactor group {name!r} overlaps the receptor anchor")
            if members <= covered:
                continue
            if members & covered:
                raise ValueError(
                    f"cofactor group {name!r} overlaps explicit component ranges ambiguously"
                )
            add(name, "cofactor")
        for name in bound_metal_groups:
            members = set(groups[name])
            if members & receptor:
                raise ValueError(f"bound metal group {name!r} overlaps the receptor anchor")
            if members <= covered:
                continue
            if members & covered:
                raise ValueError(
                    f"bound metal group {name!r} overlaps component ranges ambiguously"
                )
            add(name, "configured_bound_metal")
    except ValueError as exc:
        return {"status": "INVALID", "code": "SASA_COMPONENT_MEMBERSHIP_AMBIGUOUS", "reason": str(exc)}

    covered.update(index for item in candidates for index in item["atom_indices"])
    unresolved = sorted(surface - covered)
    if unresolved:
        return {
            "status": "UNSUPPORTED", "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "reason": "surface atoms are not assigned to a reviewed molecular component",
            "unassigned_surface_atoms": unresolved,
            "surface_atom_count": len(surface),
        }
    return {
        "status": "VALID", "code": "SASA_COMPONENTS_RESOLVED",
        "surface_group": "SASA_Surface",
        "surface_atom_indices": sorted(surface),
        "surface_atom_count": len(surface),
        "anchor_components": anchors,
        "receptor_chain_partition": chain_partition,
        "components": candidates,
        "component_atom_counts": {
            item["component_id"]: len(item["atom_indices"])
            for item in [*anchors, *candidates]
        },
        "component_roles": {
            item["component_id"]: item["role"] for item in [*anchors, *candidates]
        },
        "required_ligand_groups": selected_ligand_groups,
        "required_cofactor_groups": cofactor_groups,
    }


def _minimum_image(displacement: np.ndarray, box_vectors: np.ndarray) -> tuple[np.ndarray, np.ndarray, bool]:
    """Return closest reduced-cell image, its integer shift and tie state."""

    cell = np.asarray(box_vectors, dtype=np.float64)
    delta = np.asarray(displacement, dtype=np.float64)
    if cell.shape != (3, 3) or delta.shape != (3,) or not np.all(np.isfinite(cell)):
        raise ValueError("PBC box vectors or displacement are invalid")
    determinant = float(np.linalg.det(cell))
    if not math.isfinite(determinant) or determinant <= np.finfo(np.float64).tiny:
        raise ValueError("PBC box matrix is singular or left-handed")
    inverse = np.linalg.inv(cell)
    fractional = delta @ inverse
    initial_lattice = np.rint(fractional).astype(np.int64)
    initial_vector = delta - initial_lattice @ cell
    radius = float(np.linalg.norm(initial_vector)) * float(np.linalg.norm(inverse, ord=2))
    radius += np.finfo(np.float64).eps * max(1.0, float(np.linalg.norm(fractional))) * 32.0
    lower = np.ceil(fractional - radius).astype(np.int64)
    upper = np.floor(fractional + radius).astype(np.int64)
    candidate_count = int(np.prod(upper - lower + 1))
    if candidate_count > 250_000:
        raise ValueError("triclinic cell is too ill-conditioned for bounded minimum-image validation")
    candidates = []
    for lattice_tuple in itertools.product(*(range(int(lo), int(hi) + 1) for lo, hi in zip(lower, upper, strict=True))):
        lattice = np.asarray(lattice_tuple, dtype=np.int64)
        vector = delta - lattice @ cell
        candidates.append((float(vector @ vector), vector, -lattice))
    candidates.sort(key=lambda item: (item[0], tuple(item[2].tolist())))
    best = candidates[0]
    scale = max(1.0, float(np.linalg.norm(delta)), float(np.linalg.norm(cell, ord=2)))
    tie_tolerance = np.finfo(np.float64).eps * scale * scale * 64.0
    ambiguous = len(candidates) > 1 and abs(candidates[1][0] - best[0]) <= tie_tolerance
    return best[1], best[2], bool(ambiguous)


def _nearest_alternative_lattice_distance(step: np.ndarray, cell: np.ndarray) -> float:
    """Distance to the next image of a minimum step in the cell's Wigner-Seitz geometry."""

    nearest_basis = min(
        float(np.linalg.norm(step + sign * basis))
        for basis in cell for sign in (-1, 1)
    )
    radius = float(np.linalg.norm(step)) + nearest_basis
    inverse = np.linalg.inv(cell)
    bounds = np.ceil(radius * np.linalg.norm(inverse, axis=0) + 1e-10).astype(int)
    if int(np.prod(2 * bounds + 1)) > 250_000:
        raise ValueError("triclinic alternative-image search is too ill-conditioned")
    alternative = nearest_basis
    for lattice_tuple in itertools.product(*(range(-int(bound), int(bound) + 1) for bound in bounds)):
        if lattice_tuple == (0, 0, 0):
            continue
        candidate = step + np.asarray(lattice_tuple, dtype=np.float64) @ cell
        alternative = min(alternative, float(np.linalg.norm(candidate)))
    return alternative


def assess_ligand_temporal_unwrap(
    frames: Sequence[Mapping[str, Any]],
    times_ps: Sequence[float],
    ties: Sequence[Mapping[str, Any]],
) -> LigandTemporalUnwrapAssessment:
    """Assess branch risk; never claim recovery of the unique physical path."""

    intervals = [float(right - left) for left, right in zip(times_ps, times_ps[1:])]
    steps: list[dict[str, Any]] = []
    risks: list[dict[str, Any]] = []
    velocity_available = False
    velocity_used = False
    predictive_available = False
    failure: str | None = None
    previous_by_component: dict[str, tuple[np.ndarray, float]] = {}
    for frame in frames[1:]:
        frame_index = int(frame["frame"])
        dt = intervals[frame_index - 1]
        cell = np.asarray(frame["box_vectors_angstrom"], dtype=np.float64)
        preceding = frames[frame_index - 1]
        for component_id, record in frame["components"].items():
            previous = preceding["components"].get(component_id, {})
            step = np.asarray(record["minimum_image_displacement_angstrom"], dtype=np.float64)
            raw = np.asarray(record["raw_relative_displacement_angstrom"], dtype=np.float64)
            if step.shape != (3,) or raw.shape != (3,) or not np.all(np.isfinite(step)):
                failure = "minimum-image step evidence is incomplete or nonfinite"
                continue
            try:
                alternative = _nearest_alternative_lattice_distance(step, cell)
            except (ValueError, np.linalg.LinAlgError) as exc:
                failure = str(exc)
                continue
            nearest = float(np.linalg.norm(step))
            ratio = nearest / alternative if alternative > 0 else 1.0
            entry = {
                "frame": frame_index, "component_id": str(component_id),
                "norm_angstrom": nearest,
                "nearest_alternative_norm_angstrom": alternative,
                "nearest_to_alternative_ratio": ratio,
                "sampling_interval_ps": dt,
            }
            steps.append(entry)
            reasons: list[str] = []
            if ratio >= LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD:
                reasons.append(
                    "the nearest and alternative lattice branches have similar step lengths "
                    "at this sampling interval"
                )
            previous_velocity = previous.get("relative_center_velocity_angstrom_per_ps")
            current_velocity = record.get("relative_center_velocity_angstrom_per_ps")
            velocity_supported = False
            if previous_velocity is not None and current_velocity is not None:
                velocity_available = True
                predicted = (
                    np.asarray(previous_velocity, dtype=np.float64)
                    + np.asarray(current_velocity, dtype=np.float64)
                ) * (dt / 2.0)
                if predicted.shape == (3,) and np.all(np.isfinite(predicted)):
                    velocity_used = True
                    velocity_supported = True
                    predicted_branch = predicted + _minimum_image(raw - predicted, cell)[0]
                    nearest_error = float(np.linalg.norm(predicted - step))
                    branch_error = float(np.linalg.norm(predicted - predicted_branch))
                    if (
                        not np.allclose(predicted_branch, step, rtol=0.0, atol=1e-6)
                        and branch_error + 0.1 * (nearest + alternative) < nearest_error
                    ):
                        reasons.append("velocity cross-check favors a different lattice branch")
                    entry["velocity_cross_check"] = {
                        "predicted_step_angstrom": predicted.tolist(),
                        "nearest_error_angstrom": nearest_error,
                        "predicted_branch_error_angstrom": branch_error,
                    }
            prior = previous_by_component.get(str(component_id))
            if dt >= LIGAND_SPARSE_INTERVAL_PS and not velocity_supported and prior is None:
                reasons.append(
                    "the sampling interval is too sparse to distinguish intervening lattice branches "
                    "without velocity or prior-step evidence"
                )
            if prior is not None:
                predictive_available = True
                prior_step, prior_dt = prior
                if prior_dt > 0 and dt / prior_dt <= 2.0 and ratio >= 0.7:
                    predicted = prior_step * (dt / prior_dt)
                    predicted_branch = predicted + _minimum_image(raw - predicted, cell)[0]
                    if (
                        not np.allclose(predicted_branch, step, rtol=0.0, atol=1e-6)
                        and np.linalg.norm(predicted - predicted_branch) + 0.1 * (nearest + alternative)
                        < np.linalg.norm(predicted - step)
                    ):
                        reasons.append("prior-step prediction favors a different lattice branch")
            previous_by_component[str(component_id)] = (step, dt)
            if reasons:
                risks.append({**entry, "reason": "; ".join(reasons)})

    tie_frames = [dict(item) for item in ties]
    if tie_frames:
        status, code, confidence = "AMBIGUOUS", "LIGAND_TEMPORAL_IMAGE_AMBIGUOUS", "NONE"
        reason = "an exact nearest-lattice tie has no unique image branch"
    elif failure or not steps:
        status, code, confidence = "INVALID", "LIGAND_TEMPORAL_ASSESSMENT_INVALID", "NONE"
        reason = failure or "at least two saved frames are required for temporal assessment"
    elif risks:
        status, code, confidence = "SUSPECT", "LIGAND_TEMPORAL_ALIAS_RISK", "LOW"
        reason = "one or more saved-frame steps have plausible alternative lattice branches"
    else:
        status, code, confidence = (
            "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION",
            "LIGAND_TEMPORAL_NEAREST_IMAGE_ASSUMPTION", "MODERATE",
        )
        reason = "nearest-image steps are separated from alternative branches under the stated assumption"
    return {
        "schema_type": "LigandTemporalUnwrapAssessment",
        "policy_version": LIGAND_TEMPORAL_ASSESSMENT_POLICY_VERSION,
        "status": status,
        "code": code, "nearest_image_continuity_assumption": LIGAND_NEAREST_IMAGE_ASSUMPTION,
        "minimum_image_step": {
            "max_norm_angstrom": max((item["norm_angstrom"] for item in steps), default=None),
            "per_frame": steps,
        },
        "sampling_interval": {
            "intervals_ps": intervals,
            "median_ps": float(np.median(intervals)) if intervals else None,
        },
        "lattice_tie_frames": tie_frames, "risk_frames": risks,
        "velocity_evidence_available": velocity_available,
        "velocity_evidence_used": velocity_used,
        "predictive_evidence_available": predictive_available,
        "confidence": confidence, "heuristic": True, "reason": reason,
        "risk_threshold_nearest_to_alternative_ratio": LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD,
        "sparse_interval_ps": LIGAND_SPARSE_INTERVAL_PS,
    }


def ligand_temporal_assessment_error(definition: Mapping[str, Any]) -> str | None:
    """Return the first missing or inconsistent current-policy evidence field."""

    if definition.get("policy") != LIGAND_TEMPORAL_IMAGE_POLICY:
        return "unrecognized ligand temporal image policy"
    if definition.get("assumption") != LIGAND_NEAREST_IMAGE_ASSUMPTION:
        return "nearest-image temporal-continuity assumption is missing or changed"
    assessment = definition.get("temporal_unwrap_assessment")
    if not isinstance(assessment, Mapping):
        return "ligand temporal unwrap assessment is missing"
    statuses = {
        "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION": ("LIGAND_TEMPORAL_NEAREST_IMAGE_ASSUMPTION", "MODERATE"),
        "SUSPECT": ("LIGAND_TEMPORAL_ALIAS_RISK", "LOW"),
        "AMBIGUOUS": ("LIGAND_TEMPORAL_IMAGE_AMBIGUOUS", "NONE"),
        "INVALID": ("LIGAND_TEMPORAL_ASSESSMENT_INVALID", "NONE"),
    }
    status = assessment.get("status")
    if not isinstance(status, str) or status not in statuses:
        return "ligand temporal assessment status is unrecognized"
    if (
        assessment.get("schema_type") != "LigandTemporalUnwrapAssessment"
        or assessment.get("policy_version") != LIGAND_TEMPORAL_ASSESSMENT_POLICY_VERSION
        or (assessment.get("code"), assessment.get("confidence")) != statuses[status]
        or assessment.get("nearest_image_continuity_assumption") != LIGAND_NEAREST_IMAGE_ASSUMPTION
        or assessment.get("heuristic") is not True
        or type(assessment.get("velocity_evidence_available")) is not bool
        or type(assessment.get("velocity_evidence_used")) is not bool
        or type(assessment.get("predictive_evidence_available")) is not bool
        or assessment.get("velocity_evidence_used") and not assessment.get("velocity_evidence_available")
        or assessment.get("risk_threshold_nearest_to_alternative_ratio") != LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD
        or assessment.get("sparse_interval_ps") != LIGAND_SPARSE_INTERVAL_PS
        or not str(assessment.get("reason") or "").strip()
    ):
        return "ligand temporal assessment status, policy, or evidence flags are inconsistent"
    step_evidence = assessment.get("minimum_image_step")
    sampling = assessment.get("sampling_interval")
    ties = assessment.get("lattice_tie_frames")
    risks = assessment.get("risk_frames")
    if (
        not isinstance(step_evidence, Mapping)
        or not isinstance(sampling, Mapping)
        or not isinstance(ties, list)
        or not isinstance(risks, list)
        or not isinstance(step_evidence.get("per_frame"), list)
        or not isinstance(sampling.get("intervals_ps"), list)
    ):
        return "ligand temporal step, sampling, tie, or risk evidence is incomplete"
    steps = step_evidence["per_frame"]
    intervals = sampling["intervals_ps"]
    time_evidence = definition.get("time_evidence")
    continuity = definition.get("continuity_validation")
    anchors = definition.get("anchor_components")
    targets = definition.get("components")
    if (
        not isinstance(time_evidence, Mapping)
        or not isinstance(continuity, Mapping)
        or not isinstance(continuity.get("jump_diagnostics"), list)
        or not isinstance(anchors, list) or not anchors
        or not isinstance(targets, list) or not targets
    ):
        return "ligand temporal frame count, diagnostics, or component membership is missing"
    if not steps or not intervals:
        if status not in {"AMBIGUOUS", "INVALID"}:
            return "ligand temporal step or sampling evidence is empty"
    try:
        frame_count = int(time_evidence.get("frame_count"))
        if frame_count < 1 or len(intervals) != frame_count - 1:
            return "ligand temporal sampling does not cover the recorded frame count"
        component_ids = [
            str(item.get("component_id") or "")
            for item in [*anchors[1:], *targets]
            if isinstance(item, Mapping)
        ]
        if not component_ids or any(not name for name in component_ids) or len(component_ids) != len(set(component_ids)):
            return "ligand temporal component membership is incomplete"
        expected_keys = {
            (frame, name)
            for frame in range(1, frame_count)
            for name in component_ids
        }
        diagnostic_keys = {
            (int(item.get("frame")), str(item.get("component") or ""))
            for item in continuity["jump_diagnostics"]
            if isinstance(item, Mapping)
        }
        if (
            len(diagnostic_keys) != len(continuity["jump_diagnostics"])
            or diagnostic_keys != expected_keys
        ):
            return "ligand temporal image diagnostics do not cover every recorded frame and component"
        interval_values = [float(value) for value in intervals]
        if any(not math.isfinite(value) or value <= 0 for value in interval_values):
            return "ligand temporal sampling intervals are invalid"
        median = float(np.median(interval_values)) if interval_values else None
        if median is None and sampling.get("median_ps") is not None:
            return "ligand temporal sampling median is inconsistent"
        if median is not None and not math.isclose(float(sampling.get("median_ps")), median, rel_tol=1e-8, abs_tol=1e-6):
            return "ligand temporal sampling median is inconsistent"
        norms: list[float] = []
        step_keys: set[tuple[int, str]] = set()
        for item in steps:
            if not isinstance(item, Mapping) or not str(item.get("component_id") or ""):
                return "ligand temporal frame-step evidence is incomplete"
            frame = int(item.get("frame"))
            nearest = float(item.get("norm_angstrom"))
            alternative = float(item.get("nearest_alternative_norm_angstrom"))
            ratio = float(item.get("nearest_to_alternative_ratio"))
            dt = float(item.get("sampling_interval_ps"))
            if (
                frame < 1 or frame > len(interval_values)
                or not all(math.isfinite(value) for value in (nearest, alternative, ratio, dt))
                or nearest < 0 or alternative <= 0 or ratio < 0
                or not math.isclose(dt, interval_values[frame - 1], rel_tol=1e-8, abs_tol=1e-6)
                or not math.isclose(ratio, nearest / alternative, rel_tol=1e-8, abs_tol=1e-6)
            ):
                return "ligand temporal frame-step evidence is inconsistent"
            norms.append(nearest)
            step_keys.add((frame, str(item["component_id"])))
            if status == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION" and (
                ratio >= LIGAND_NEAREST_BRANCH_RATIO_THRESHOLD
                or frame == 1 and dt >= LIGAND_SPARSE_INTERVAL_PS
                and "velocity_cross_check" not in item
            ):
                return "valid temporal status conflicts with branch-margin or sparse-cadence evidence"
        if len(step_keys) != len(steps) or step_keys != expected_keys:
            return "ligand temporal minimum-image steps do not cover every recorded frame and component"
        maximum = max(norms, default=None)
        if bool(any("velocity_cross_check" in item for item in steps)) != assessment["velocity_evidence_used"]:
            return "ligand temporal velocity cross-check evidence is inconsistent"
        if maximum is None and step_evidence.get("max_norm_angstrom") is not None:
            return "ligand temporal maximum step is inconsistent"
        if maximum is not None and not math.isclose(
            float(step_evidence.get("max_norm_angstrom")), maximum, rel_tol=1e-8, abs_tol=1e-6,
        ):
            return "ligand temporal maximum step is inconsistent"
        for item in [*ties, *risks]:
            if not isinstance(item, Mapping) or int(item.get("frame")) < 0:
                return "ligand temporal tie or risk frame is malformed"
        if any((int(item["frame"]), str(item.get("component_id") or "")) not in step_keys for item in risks):
            return "ligand temporal risk frame has no matching minimum-image step"
        if any(not str(item.get("reason") or "").strip() for item in risks):
            return "ligand temporal risk reasons are missing"
    except (TypeError, ValueError, OverflowError):
        return "ligand temporal numerical evidence is malformed"
    if (
        status == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION" and (ties or risks)
        or status == "SUSPECT" and (ties or not risks)
        or status == "AMBIGUOUS" and not ties
    ):
        return "ligand temporal status disagrees with tie or risk evidence"
    return None


def validate_sasa_component_topology(
    topology: Path,
    *,
    anchor_components: Sequence[Mapping[str, Any]],
    components: Sequence[Mapping[str, Any]],
    universe: Any | None = None,
) -> dict[str, Any]:
    """Check that each SASA component is a single translatable topology unit.

    A centre translation is only meaningful for one molecule (or a connected
    residue unit).  Index groups are deliberately not treated as proof of that
    property: when no bond graph is available, a component spanning multiple
    topology residues is rejected unless its metadata explicitly approves a shared
    image.  This keeps the common one-residue ligand/HEME/cofactor case valid
    while failing closed for independent solutes accidentally merged together.
    """

    owns_universe = universe is None
    try:
        if owns_universe:
            import MDAnalysis as mda

            universe = mda.Universe(str(Path(topology)))
    except Exception as exc:
        return {
            "status": "INVALID", "code": "SASA_COMPONENT_NOT_TRANSLATION_COHERENT",
            "allows_scientific_interpretation": False,
            "reason": f"topology could not be opened: {exc}", "component_id": None,
            "topology_evidence": {},
        }
    try:
        n_atoms = int(universe.atoms.n_atoms)
        evidence: dict[str, Any] = {}
        # Anchor units are the reference and are not independently translated.
        for spec in components:
            component_id = str(spec.get("component_id") or "")
            raw_indices = [int(item) for item in (spec.get("atom_indices") or ())]
            approved = any(
                bool(spec.get(key))
                for key in (
                    "shared_image_approved", "translation_coherence_approved",
                    "approved_shared_image", "shared_image_unit",
                )
            )
            if not component_id or not raw_indices or any(i < 1 or i > n_atoms for i in raw_indices):
                return {
                    "status": "INVALID", "code": "SASA_COMPONENT_NOT_TRANSLATION_COHERENT",
                    "allows_scientific_interpretation": False,
                    "reason": "component atom membership is empty or outside topology",
                    "component_id": component_id or None, "topology_evidence": evidence,
                }
            atoms = universe.atoms[np.asarray(sorted(set(raw_indices)), dtype=np.int64) - 1]
            residue_count = len(atoms.residues)
            resnames = [str(value) for value in getattr(atoms, "resnames", ())]
            atom_count = len(raw_indices)
            connected = False
            # Prefer the actual bond graph where a topology provides one.
            try:
                graph: dict[int, set[int]] = {int(atom.index): set() for atom in atoms}
                selected = set(graph)
                for bond in atoms.bonds:
                    left, right = (int(atom.index) for atom in bond.atoms)
                    if left in selected and right in selected:
                        graph[left].add(right)
                        graph[right].add(left)
                if graph:
                    seen = {next(iter(graph))}
                    stack = list(seen)
                    while stack:
                        for neighbour in graph[stack.pop()]:
                            if neighbour not in seen:
                                seen.add(neighbour)
                                stack.append(neighbour)
                    connected = len(seen) == len(graph)
            except Exception:
                connected = False
            one_residue = residue_count == 1
            coherent = bool(approved or connected or one_residue)
            item = {
                "component_id": component_id,
                "atom_count": atom_count,
                "residue_count": residue_count,
                "residue_names": sorted(set(resnames)),
                "bond_connected": bool(connected),
                "shared_image_approved": bool(approved),
                "translation_coherent": bool(coherent),
            }
            evidence[component_id] = item
            if not coherent:
                return {
                    "status": "INVALID", "code": "SASA_COMPONENT_NOT_TRANSLATION_COHERENT",
                    "allows_scientific_interpretation": False,
                    "reason": "selected component contains disconnected independent topology units without explicit shared-image approval",
                    "component_id": component_id, "topology_evidence": evidence,
                }
        return {
            "status": "VALID", "code": "SASA_COMPONENT_TOPOLOGY_VALID",
            "allows_scientific_interpretation": True,
            "reason": "each non-anchor SASA component is one topology-connected unit or explicitly approved shared-image unit",
            "component_id": None, "topology_evidence": evidence,
        }
    finally:
        if owns_universe:
            try:
                universe.trajectory.close()
            except Exception:
                pass


class AssemblyComponentTopologyValidator:
    """Callable adapter exposing the SASA component topology contract."""

    def validate(
        self,
        topology: Path,
        *,
        anchor_components: Sequence[Mapping[str, Any]],
        components: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        return validate_sasa_component_topology(
            topology,
            anchor_components=anchor_components,
            components=components,
        )

    __call__ = validate


def _hash_bytes(path: Path) -> str:
    digest = sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atom_identity_hash(universe: Any) -> str:
    """Hash ordered topology identity, not merely the atom count/range."""

    atoms = universe.atoms
    payload = [
        {
            "index": int(atom.index) + 1,
            "name": str(getattr(atom, "name", "")),
            "type": str(getattr(atom, "type", "")),
            "resname": str(getattr(atom, "resname", "")),
            "resid": int(getattr(atom, "resid", 0)),
        }
        for atom in atoms
    ]
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _write_periodic_assembly_trajectory_impl(
    topology: Path,
    source: Path,
    output: Path,
    *,
    anchor_components: Sequence[Mapping[str, Any]],
    components: Sequence[Mapping[str, Any]],
    surface_atom_indices: Sequence[int],
    policy: str,
    trajectory_role: str,
    temporal: bool,
) -> dict[str, Any]:
    """Continuously image whole components around a receptor anchor, no fitting."""

    allowed_policies = {
        "single_bound_complex", "multi_component_bound_complex", "receptor_relative_ligand",
        SASA_IMAGE_POLICY, LIGAND_TEMPORAL_IMAGE_POLICY,
    }
    if policy not in allowed_policies:
        return {"status": "UNSUPPORTED", "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED", "reason": str(policy)}
    if trajectory_role not in {"SASAAnalysisTrajectory", "ReceptorRelativeLigandTrajectory"}:
        raise ValueError(f"Unsupported derived trajectory role: {trajectory_role}")
    anchors = [dict(item) for item in anchor_components]
    targets = [dict(item) for item in components]
    if not anchors:
        raise ValueError("periodic assembly requires a receptor anchor component")
    all_specs = [*anchors, *targets]
    expected = set(map(int, surface_atom_indices))
    seen: set[int] = set()
    for spec in all_specs:
        indices = set(map(int, spec.get("atom_indices") or ()))
        if not indices or seen & indices:
            raise ValueError("periodic assembly component membership is empty or overlaps")
        seen.update(indices)
    if seen != expected:
        raise ValueError("periodic assembly components do not exactly partition the required atoms")

    topology_validation = validate_sasa_component_topology(
        topology,
        anchor_components=anchors,
        components=targets,
    ) if trajectory_role == "SASAAnalysisTrajectory" else {
        "status": "NOT_APPLICABLE",
        "code": "SASA_COMPONENT_TOPOLOGY_NOT_APPLICABLE",
        "allows_scientific_interpretation": False,
        "reason": "receptor-relative ligand trajectory uses its dedicated temporal policy",
        "component_id": None, "topology_evidence": {},
    }
    if (
        trajectory_role == "SASAAnalysisTrajectory"
        and topology_validation.get("status") != "VALID"
    ):
        return {
            "status": "INVALID",
            "code": "SASA_COMPONENT_NOT_TRANSLATION_COHERENT",
            "allows_scientific_interpretation": False,
            "reason": topology_validation.get("reason"),
            "trajectory_role": trajectory_role,
            "component_topology_validation": topology_validation,
            "topology_path": str(Path(topology).resolve()),
            "source_path": str(Path(source).resolve()),
        }

    import MDAnalysis as mda
    from MDAnalysis.coordinates.TRR import TRRWriter

    topology, source, output = Path(topology), Path(source), Path(output)
    universe = mda.Universe(str(topology), str(source))
    n_atoms = int(universe.atoms.n_atoms)
    if any(index < 1 or index > n_atoms for index in seen):
        raise ValueError("periodic assembly component index is outside the trajectory atom range")
    to_zero = lambda values: np.asarray(sorted(set(map(int, values))), dtype=np.int64) - 1
    anchor_indices = [to_zero(spec["atom_indices"]) for spec in anchors]
    target_indices = [to_zero(spec["atom_indices"]) for spec in targets]
    if any(not indices.size for indices in [*anchor_indices, *target_indices]):
        raise ValueError("periodic assembly contains an empty component")
    assembled_anchor_indices = np.concatenate(anchor_indices)

    state: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    frame_evidence: list[dict[str, Any]] = []
    input_times: list[float] = []
    input_boxes: list[np.ndarray] = []
    max_internal_residual = 0.0
    max_translation_residual = 0.0
    initial_image_shifts: dict[str, int] = {str(item["component_id"]): 0 for item in all_specs}
    corrected_frames: dict[str, int] = {str(item["component_id"]): 0 for item in all_specs}
    ambiguous: list[dict[str, Any]] = []
    temp_output = output.with_name(output.stem + ".tmp" + output.suffix)
    temp_output.parent.mkdir(parents=True, exist_ok=True)

    def center(coordinates: np.ndarray, indices: np.ndarray) -> np.ndarray:
        return coordinates[indices].mean(axis=0, dtype=np.float64)

    def continuous_image(
        component_id: str, current_relative: np.ndarray, box: np.ndarray, frame: int,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, bool]:
        if component_id not in state:
            imaged, lattice, tie = _minimum_image(current_relative, box)
            state[component_id] = (current_relative.copy(), imaged.copy())
            return imaged, lattice, current_relative.copy(), np.zeros(3, dtype=np.float64), tie
        previous_raw, previous_imaged = state[component_id]
        raw_step = current_relative - previous_raw
        image_step, lattice, tie = _minimum_image(raw_step, box)
        current_imaged = previous_imaged + image_step
        state[component_id] = (current_relative.copy(), current_imaged.copy())
        return current_imaged, lattice, raw_step, image_step, tie

    try:
        with TRRWriter(str(temp_output), n_atoms=n_atoms, convert_units=True) as writer:
            for frame, timestep in enumerate(universe.trajectory):
                original = np.asarray(universe.atoms.positions, dtype=np.float64)
                coordinates = original.copy()
                velocities = (
                    np.asarray(timestep.velocities, dtype=np.float64).copy()
                    if temporal and timestep.has_velocities else None
                )
                cell = np.asarray(timestep.triclinic_dimensions, dtype=np.float64)
                time_ps = float(timestep.time)
                if not math.isfinite(time_ps) or cell.shape != (3, 3):
                    raise ValueError("periodic assembly requires finite timestamps and triclinic box vectors")
                input_times.append(time_ps)
                input_boxes.append(cell.copy())
                primary_anchor = anchors[0]
                primary_indices = anchor_indices[0]
                frame_map: dict[str, Any] = {
                    "frame": frame, "time_ps": time_ps,
                    "box_vectors_angstrom": cell.tolist(), "components": {},
                    "reference_position_angstrom": coordinates[primary_indices[0]].tolist(),
                }

                primary_center = center(coordinates, primary_indices)
                for spec, indices in zip(anchors[1:], anchor_indices[1:], strict=True):
                    component_id = str(spec["component_id"])
                    raw_center = center(coordinates, indices)
                    current_relative = raw_center - primary_center
                    if temporal:
                        imaged_relative, lattice, raw_step, image_step, tie = continuous_image(
                            "anchor:" + component_id, current_relative, cell, frame,
                        )
                    else:
                        imaged_relative, lattice, tie = _minimum_image(current_relative, cell)
                        raw_step = current_relative.copy()
                        image_step = imaged_relative.copy()
                    if tie:
                        ambiguous.append({"frame": frame, "component_id": component_id, "role": spec.get("role")})
                    translation = primary_center + imaged_relative - raw_center
                    coordinates[indices] += translation
                    if np.any(lattice):
                        if frame == 0:
                            initial_image_shifts[component_id] += 1
                        elif temporal:
                            corrected_frames[component_id] += 1
                    frame_map["components"][component_id] = {
                        "lattice_shift": lattice.astype(int).tolist(),
                        "raw_relative_center_angstrom": current_relative.tolist(),
                        "imaged_relative_center_angstrom": imaged_relative.tolist(),
                        "raw_relative_displacement_angstrom": raw_step.tolist(),
                        "minimum_image_displacement_angstrom": image_step.tolist(),
                        "periodic_image_jump": bool(
                            frame > 0 and not np.array_equal(lattice, np.zeros(3, dtype=np.int64))
                        ),
                    }

                assembled_anchor_center = coordinates[assembled_anchor_indices].mean(axis=0, dtype=np.float64)
                assembled_anchor_velocity = (
                    center(velocities, assembled_anchor_indices)
                    if velocities is not None else None
                )
                for spec, indices in zip(targets, target_indices, strict=True):
                    component_id = str(spec["component_id"])
                    raw_center = center(original, indices)
                    current_relative = raw_center - assembled_anchor_center
                    if temporal:
                        imaged_relative, lattice, raw_step, image_step, tie = continuous_image(
                            component_id, current_relative, cell, frame,
                        )
                    else:
                        imaged_relative, lattice, tie = _minimum_image(current_relative, cell)
                        raw_step = current_relative.copy()
                        image_step = imaged_relative.copy()
                    if tie:
                        ambiguous.append({"frame": frame, "component_id": component_id, "role": spec.get("role")})
                    translation = assembled_anchor_center + imaged_relative - raw_center
                    translated = original[indices] + translation
                    coordinates[indices] = translated
                    if np.any(lattice):
                        if frame == 0:
                            initial_image_shifts[component_id] += 1
                        elif temporal:
                            corrected_frames[component_id] += 1
                    frame_map["components"][component_id] = {
                        "lattice_shift": lattice.astype(int).tolist(),
                        "raw_relative_center_angstrom": current_relative.tolist(),
                        "imaged_relative_center_angstrom": imaged_relative.tolist(),
                        "raw_relative_displacement_angstrom": raw_step.tolist(),
                        "minimum_image_displacement_angstrom": image_step.tolist(),
                        "periodic_image_jump": bool(
                            frame > 0 and not np.array_equal(lattice, np.zeros(3, dtype=np.int64))
                        ),
                        **({
                            "relative_center_velocity_angstrom_per_ps": (
                                center(velocities, indices)
                                - assembled_anchor_velocity
                            ).tolist(),
                        } if velocities is not None else {}),
                    }

                for spec, indices in zip(all_specs, [*anchor_indices, *target_indices], strict=True):
                    delta = coordinates[indices] - original[indices]
                    residual = delta - delta[:1]
                    max_internal_residual = max(max_internal_residual, float(np.max(np.abs(residual))))
                coordinates32 = coordinates.astype(np.float32)
                precision_bound = float(
                    np.finfo(np.float32).eps
                    * max(1.0, float(np.max(np.abs(coordinates32))))
                    * 16.0
                )
                max_translation_residual = max(max_translation_residual, precision_bound)
                universe.atoms.positions = coordinates32
                writer.write(universe.atoms)
                frame_evidence.append(frame_map)
    except BaseException:
        try:
            temp_output.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        universe.trajectory.close()

    if len(input_times) < 1:
        temp_output.unlink(missing_ok=True)
        raise ValueError("periodic assembly input contains no frames")
    if any(right <= left for left, right in zip(input_times, input_times[1:])):
        temp_output.unlink(missing_ok=True)
        raise ValueError("periodic assembly requires strictly increasing frame timestamps")

    check = mda.Universe(str(topology), str(temp_output))
    output_times: list[float] = []
    output_boxes: list[np.ndarray] = []
    try:
        for timestep in check.trajectory:
            output_times.append(float(timestep.time))
            output_boxes.append(np.asarray(timestep.triclinic_dimensions, dtype=np.float64).copy())
    finally:
        check.trajectory.close()
    if len(output_times) != len(input_times):
        temp_output.unlink(missing_ok=True)
        raise ValueError("periodic assembly changed the frame count")
    time_bound = np.finfo(np.float32).eps * max(1.0, max(map(abs, input_times))) * 8.0
    box_bound = np.finfo(np.float32).eps * max(1.0, max(float(np.max(np.abs(box))) for box in input_boxes)) * 8.0
    if any(abs(left - right) > time_bound for left, right in zip(input_times, output_times, strict=True)):
        temp_output.unlink(missing_ok=True)
        raise ValueError("periodic assembly changed frame timestamps")
    if any(np.max(np.abs(left - right)) > box_bound for left, right in zip(input_boxes, output_boxes, strict=True)):
        temp_output.unlink(missing_ok=True)
        raise ValueError("periodic assembly changed the periodic box")
    temp_output.replace(output)
    mapping_payload = json.dumps(frame_evidence, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    time_differences = np.diff(np.asarray(input_times, dtype=np.float64))
    time_axis_status = (
        "strictly_increasing" if len(input_times) > 1
        else "SINGLE_FRAME" if len(input_times) == 1
        else "INSUFFICIENT_DATA"
    )
    time_evidence = {
        "status": "OK", "frame_count": len(input_times),
        "timestamps_ps": input_times,
        "time_axis_status": time_axis_status,
        "median_dt_ps": float(np.median(time_differences)) if time_differences.size else None,
    }
    geometry_status = "VALID" if max_internal_residual <= max_translation_residual else "INVALID"
    if temporal:
        temporal_status = "INSUFFICIENT_DATA" if ambiguous or len(input_times) < 2 else "VALID"
        continuity_status = temporal_status
    else:
        temporal_status = "INVALID" if ambiguous else "NOT_APPLICABLE"
        continuity_status = temporal_status
    continuity_codes = {
        "VALID": "PERIODIC_IMAGE_CONTINUITY_VALID",
        "NOT_APPLICABLE": "PERIODIC_IMAGE_CONTINUITY_NOT_APPLICABLE",
        "INSUFFICIENT_DATA": "PERIODIC_IMAGE_CONTINUITY_INSUFFICIENT_DATA",
        "INVALID": "PERIODIC_IMAGE_CONTINUITY_INVALID",
    }
    continuity_code = continuity_codes[continuity_status]

    def representative_members(spec: Mapping[str, Any]) -> list[int]:
        explicit = spec.get("representative_atom_indices")
        if explicit:
            return [int(value) for value in explicit][:8]
        heavy: list[int] = []
        for value in spec["atom_indices"]:
            atom = universe.atoms[int(value) - 1]
            element = str(getattr(atom, "element", "") or "").upper()
            name = str(getattr(atom, "name", "") or "").upper()
            if element not in {"H", "D"} and not name.startswith(("H", "D")):
                heavy.append(int(value))
        return (heavy or [int(value) for value in spec["atom_indices"]])[:8]

    anchor_records = [
        {"component_id": str(item["component_id"]), "role": str(item.get("role") or "receptor_anchor"),
         "atom_count": len(item["atom_indices"]),
         "atom_indices": [int(value) for value in item["atom_indices"]],
         "membership_sha256": _member_hash(item["atom_indices"])}
        for item in anchors
    ]
    anchor_members = sorted({
        int(value) for item in anchors for value in item["atom_indices"]
    })
    receptor_chain_partition = {
        "status": "VALID" if len(anchors) > 1 else "NOT_APPLICABLE",
        "code": (
            "MULTICHAIN_RECEPTOR_PARTITION_VALID"
            if len(anchors) > 1 else "SINGLE_RECEPTOR_ANCHOR"
        ),
        "chain_count": len(anchors) if len(anchors) > 1 else 0,
        "atom_indices": anchor_members,
        "membership_sha256": _member_hash(anchor_members),
        "exact_union": True,
        "pairwise_disjoint": True,
        "chains": anchor_records if len(anchors) > 1 else [],
    }
    assembly_status = "VALID" if geometry_status == "VALID" and (
        continuity_status == "VALID" or continuity_status == "NOT_APPLICABLE"
    ) else "INVALID"
    if assembly_status == "VALID":
        assembly_code = "PERIODIC_ASSEMBLY_VALID"
    elif ambiguous:
        assembly_code = "PERIODIC_IMAGE_MAPPING_AMBIGUOUS"
    elif temporal and continuity_status == "INSUFFICIENT_DATA":
        assembly_code = "PERIODIC_IMAGE_TEMPORAL_EVIDENCE_INSUFFICIENT"
    else:
        assembly_code = "COMPONENT_INTERNAL_GEOMETRY_CHANGED"
    return {
        "status": assembly_status,
        "code": assembly_code,
        "allows_scientific_interpretation": assembly_status == "VALID",
        "trajectory_role": trajectory_role,
        "topology_path": str(topology.resolve()),
        "path": str(output.resolve()),
        "file_mtime_ns": int(output.stat().st_mtime_ns),
        "sha256": _hash_bytes(output),
        "source_path": str(source.resolve()),
        "source_sha256": _hash_bytes(source),
        "topology_sha256": _hash_bytes(topology),
        "parent_role": "geometry",
        "parent_sha256": _hash_bytes(source),
        "policy": policy,
        "image_policy_id": (
            SASA_IMAGE_POLICY_ID if trajectory_role == "SASAAnalysisTrajectory" else policy
        ),
        "mapping_description": (
            SASA_MAPPING_DESCRIPTION if trajectory_role == "SASAAnalysisTrajectory"
            else "temporal nearest-image reconstruction of ligand-minus-receptor displacement"
        ),
        "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
        **({
            "image_anchor": str(anchors[0]["component_id"]),
            "mapping_policy": (
                "continuous minimum-image unwrapping of ligand-minus-receptor displacement"
                if temporal else "per-frame nearest-image assembly relative to receptor anchor"
            ),
            "pocket_tether": False,
            "observable": "protein-aligned ligand positional motion",
            "minimum_image_mapping_heuristic": True,
        } if trajectory_role == "ReceptorRelativeLigandTrajectory" else {}),
        "anchor_components": anchor_records,
        "receptor_chain_partition": receptor_chain_partition,
        "components": [
            {"component_id": str(item["component_id"]), "role": str(item.get("role") or "component"),
             "atom_count": len(item["atom_indices"]),
             "atom_indices": [int(value) for value in item["atom_indices"]],
             "representative_atom_indices": representative_members(item),
             "membership_sha256": _member_hash(item["atom_indices"])}
            for item in targets
        ],
        "surface_atom_count": len(expected),
        "surface_atom_indices": sorted(int(value) for value in expected),
        "component_atom_counts": {
            str(item["component_id"]): len(item["atom_indices"])
            for item in all_specs
        },
        "component_roles": {
            str(item["component_id"]): str(item.get("role") or "component")
            for item in all_specs
        },
        "atom_count": n_atoms,
        "atom_identity_sha256": _atom_identity_hash(universe),
        "atom_order_sha256": sha256(json.dumps(list(range(1, n_atoms + 1)), separators=(",", ":")).encode("ascii")).hexdigest(),
        "time_evidence": time_evidence,
        "time_axis_status": time_axis_status,
        "temporal_status": temporal_status,
        "temporal_validation": {
            "status": temporal_status,
            "code": continuity_code,
            "allows_scientific_interpretation": temporal_status == "VALID",
        },
        "source_frame_count": len(input_times),
        "box_preserved": True,
        "atom_order_preserved": True,
        "fitting_applied": False,
        "internal_geometry_status": geometry_status,
        "max_internal_translation_residual_angstrom": max_internal_residual,
        "internal_geometry_precision_bound_angstrom": max_translation_residual,
        "continuity_validation": {
            "status": continuity_status,
            "code": continuity_code,
            "allows_scientific_interpretation": continuity_status == "VALID",
            "periodic_image_jump_frames_corrected": corrected_frames,
            "initial_image_assembly_shifts": initial_image_shifts,
            "jump_diagnostics": [
                {
                    "frame": int(frame["frame"]),
                    "time_ps": float(frame["time_ps"]),
                    "component": str(component_id),
                    "raw_relative_displacement_angstrom": component.get("raw_relative_displacement_angstrom"),
                    "minimum_image_displacement_angstrom": component.get("minimum_image_displacement_angstrom"),
                    "box_vectors_angstrom": frame.get("box_vectors_angstrom"),
                    "periodic_image_jump": bool(component.get("periodic_image_jump")),
                }
                for frame in frame_evidence
                for component_id, component in frame["components"].items()
                if int(frame["frame"]) > 0
            ],
            "ambiguous_frames": ambiguous,
            "frame_mapping_sha256": sha256(mapping_payload).hexdigest(),
            "image_policy_id": (
                policy if temporal else SASA_IMAGE_POLICY_ID
            ),
            "mapping_description": (
                "temporal nearest-image reconstruction of ligand-minus-receptor displacement"
                if temporal else SASA_MAPPING_DESCRIPTION
            ),
            "heuristic": True,
        },
        "geometry_validation_status": geometry_status,
        "component_topology_validation": topology_validation,
        "_frame_evidence": frame_evidence,
    }


def write_sasa_assembly_trajectory(
    topology: Path,
    source: Path,
    output: Path,
    *,
    anchor_components: Sequence[Mapping[str, Any]],
    components: Sequence[Mapping[str, Any]],
    surface_atom_indices: Sequence[int],
    policy: str = SASA_IMAGE_POLICY,
) -> dict[str, Any]:
    """Write a per-frame nearest-image SASA assembly trajectory.

    Each component is mapped independently from the current raw frame to the
    currently assembled receptor anchor.  No state from an earlier frame is
    consulted, so wrapped trajectories cannot accumulate unbounded diffusion.
    """
    if policy != SASA_IMAGE_POLICY:
        return {
            "status": "UNSUPPORTED",
            "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "allows_scientific_interpretation": False,
            "reason": "SASA writer requires the per-frame nearest-image policy",
            "policy": policy,
            "trajectory_role": "SASAAnalysisTrajectory",
        }
    evidence = _write_periodic_assembly_trajectory_impl(
        topology, source, output,
        anchor_components=anchor_components,
        components=components,
        surface_atom_indices=surface_atom_indices,
        policy=policy,
        trajectory_role="SASAAnalysisTrajectory",
        temporal=False,
    )
    evidence["policy"] = policy
    evidence["component_image_reference"] = dict(SASA_COMPONENT_IMAGE_REFERENCE)
    evidence["image_policy_id"] = SASA_IMAGE_POLICY_ID
    evidence["mapping_description"] = SASA_MAPPING_DESCRIPTION
    evidence["mapping_policy"] = SASA_MAPPING_DESCRIPTION
    evidence["compactness_validation_policy"] = SASA_CONTACT_VALIDATION_POLICY
    # The first target's per-frame reference is retained as explicit evidence;
    # this is intentionally independent of any previous output coordinates.
    frame_positions: list[float] = []
    frame_reference_vectors: list[list[float]] = []
    target_positions: list[list[float]] = []
    target_shifts: list[list[int]] = []
    target_id = str(components[-1]["component_id"]) if components else None
    frame_records = evidence.pop("_frame_evidence", [])
    component_records: dict[str, list[dict[str, Any]]] = {
        str(spec["component_id"]): [] for spec in components
    }
    for frame in frame_records:
        raw = frame.get("reference_position_angstrom") or [float("nan")]
        box = np.asarray(frame.get("box_vectors_angstrom"), dtype=np.float64)
        raw_vector = np.asarray(raw, dtype=np.float64)
        try:
            reference_vector, _reference_shift, _reference_tie = _minimum_image(raw_vector, box)
        except ValueError:
            reference_vector = raw_vector
        frame_reference_vectors.append(reference_vector.tolist())
        # Retain the compact scalar projection used by the original fixture;
        # the authoritative representation is the full triclinic vector above.
        scalar_reference = float(reference_vector[0])
        # Preserve the historical positive half-box display convention for
        # the compact scalar projection; full vectors remain authoritative.
        display_period = float(np.linalg.norm(box[0])) if box.shape == (3, 3) else 0.0
        half_box_tolerance = np.finfo(np.float64).eps * max(1.0, display_period) * 128.0
        if (
            scalar_reference < 0.0 and float(raw_vector[0]) > 0.0
            and display_period > 0.0
            and abs(2.0 * abs(scalar_reference) - display_period) <= half_box_tolerance
        ):
            scalar_reference = abs(scalar_reference)
        frame_positions.append(scalar_reference)
        component = frame.get("components", {}).get(target_id or "", {})
        target_positions.append(list(component.get("imaged_relative_center_angstrom") or ()))
        target_shifts.append([int(v) for v in (component.get("lattice_shift") or ())])
        for component_id in component_records:
            details = frame.get("components", {}).get(component_id, {})
            component_records[component_id].append({
                "frame": int(frame.get("frame", len(component_records[component_id]))),
                "time_ps": float(frame.get("time_ps")),
                "box_vectors_angstrom": frame.get("box_vectors_angstrom"),
                "raw_relative_center_angstrom": details.get("raw_relative_center_angstrom"),
                "imaged_relative_center_angstrom": details.get("imaged_relative_center_angstrom"),
                "lattice_shift": details.get("lattice_shift"),
                "periodic_image_jump": bool(details.get("periodic_image_jump")),
            })
    evidence["frame_reference_positions"] = frame_positions
    evidence["frame_reference_vectors_angstrom"] = frame_reference_vectors
    evidence["frame_target_reference_positions"] = target_positions
    evidence["frame_reference_shifts"] = target_shifts
    evidence["frame_evidence"] = frame_records
    evidence["component_frame_evidence"] = component_records
    evidence["frame_reference_positions_by_component"] = {
        component_id: [item.get("imaged_relative_center_angstrom") for item in records]
        for component_id, records in component_records.items()
    }
    evidence["internal_geometry_evidence"] = {
        "status": evidence.get("internal_geometry_status"),
        "max_internal_translation_residual_angstrom": evidence.get(
            "max_internal_translation_residual_angstrom", 0.0
        ),
    }
    return evidence


def write_receptor_relative_ligand_trajectory(
    topology: Path,
    source: Path,
    output: Path,
    *,
    anchor_components: Sequence[Mapping[str, Any]],
    components: Sequence[Mapping[str, Any]],
    surface_atom_indices: Sequence[int],
    policy: str = LIGAND_TEMPORAL_IMAGE_POLICY,
) -> dict[str, Any]:
    """Write the cumulative temporal nearest-image ligand trajectory."""
    if policy != LIGAND_TEMPORAL_IMAGE_POLICY:
        return {
            "status": "UNSUPPORTED",
            "code": "SASA_ASSEMBLY_POLICY_UNSUPPORTED",
            "reason": "ligand writer requires the temporal nearest-image policy",
            "policy": policy,
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
        }
    evidence = _write_periodic_assembly_trajectory_impl(
        topology, source, output,
        anchor_components=anchor_components,
        components=components,
        surface_atom_indices=surface_atom_indices,
        policy=policy,
        trajectory_role="ReceptorRelativeLigandTrajectory",
        temporal=True,
    )
    evidence["policy"] = policy
    evidence["assumption"] = LIGAND_NEAREST_IMAGE_ASSUMPTION
    evidence["component_image_reference"] = dict(SASA_COMPONENT_IMAGE_REFERENCE)
    evidence["temporal_unwrap_assessment"] = assess_ligand_temporal_unwrap(
        evidence.get("_frame_evidence") or [],
        evidence.get("time_evidence", {}).get("timestamps_ps") or [],
        evidence.get("continuity_validation", {}).get("ambiguous_frames") or [],
    )
    evidence["pocket_tether"] = False
    return evidence


def write_periodic_assembly_trajectory(
    topology: Path,
    source: Path,
    output: Path,
    *,
    anchor_components: Sequence[Mapping[str, Any]],
    components: Sequence[Mapping[str, Any]],
    surface_atom_indices: Sequence[int],
    policy: str,
    trajectory_role: str,
) -> dict[str, Any]:
    """V10 compatibility dispatcher for the split V11 writers."""
    if trajectory_role == "SASAAnalysisTrajectory":
        return write_sasa_assembly_trajectory(
            topology, source, output,
            anchor_components=anchor_components,
            components=components,
            surface_atom_indices=surface_atom_indices,
            policy=SASA_IMAGE_POLICY,
        )
    if trajectory_role == "ReceptorRelativeLigandTrajectory":
        return write_receptor_relative_ligand_trajectory(
            topology, source, output,
            anchor_components=anchor_components,
            components=components,
            surface_atom_indices=surface_atom_indices,
            policy=LIGAND_TEMPORAL_IMAGE_POLICY,
        )
    raise ValueError(f"Unsupported derived trajectory role: {trajectory_role}")


def _member_hash(indices: Sequence[int]) -> str:
    encoded = json.dumps(sorted(set(map(int, indices))), separators=(",", ":")).encode("ascii")
    return sha256(encoded).hexdigest()


def surface_membership_hash(indices: Sequence[int]) -> str:
    """Public canonical hash for the exact one-based SASA surface members."""

    return _member_hash(indices)


def validate_frame_image_diagnostics(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Independently check frame coverage, minimum images and jump labels."""

    try:
        import numpy as np

        continuity = definition.get("continuity_validation")
        continuity = continuity if isinstance(continuity, Mapping) else {}
        time_evidence = definition.get("time_evidence")
        time_evidence = time_evidence if isinstance(time_evidence, Mapping) else {}
        diagnostics = continuity.get("jump_diagnostics")
        frame_count = int(time_evidence.get("frame_count") or 0)
        if (
            continuity.get("status") != "VALID"
            or time_evidence.get("time_axis_status") != "strictly_increasing"
            or not isinstance(diagnostics, Sequence)
            or isinstance(diagnostics, (str, bytes))
            or not diagnostics
            or frame_count < 2
        ):
            return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INCOMPLETE"}

        anchors = definition.get("anchor_components") or ()
        targets = definition.get("components") or ()
        if not isinstance(anchors, Sequence) or not isinstance(targets, Sequence) or not anchors:
            return {"status": "INVALID", "code": "PERIODIC_IMAGE_COMPONENTS_UNRESOLVED"}
        component_names = {
            str(item.get("component_id"))
            for item in [*anchors[1:], *targets]
            if isinstance(item, Mapping) and item.get("component_id")
        }
        expected = {
            (frame, name) for frame in range(1, frame_count) for name in component_names
        }
        observed: set[tuple[int, str]] = set()
        for item in diagnostics:
            if not isinstance(item, Mapping):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}
            frame = int(item.get("frame", -1))
            component = str(item.get("component") or "")
            key = (frame, component)
            if key not in expected or key in observed:
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}
            observed.add(key)
            box = np.asarray(item.get("box_vectors_angstrom"), dtype=np.float64)
            raw = np.asarray(item.get("raw_relative_displacement_angstrom"), dtype=np.float64)
            recorded = np.asarray(item.get("minimum_image_displacement_angstrom"), dtype=np.float64)
            if box.shape != (3, 3) or raw.shape != (3,) or recorded.shape != (3,):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}
            if not np.all(np.isfinite(box)) or not np.all(np.isfinite(raw)) or not np.all(np.isfinite(recorded)):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}
            minimum, shift, tie = _minimum_image(raw, box)
            tolerance = np.finfo(np.float64).eps * max(1.0, float(np.linalg.norm(box, ord=2))) * 128.0
            if tie or not np.allclose(minimum, recorded, rtol=0.0, atol=tolerance):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_MISMATCH"}
            expected_jump = bool(np.any(shift))
            if item.get("periodic_image_jump") is not expected_jump:
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_MISMATCH"}
            if not np.allclose(raw - minimum, -shift @ box, rtol=0.0, atol=tolerance):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_MISMATCH"}
            if not math.isfinite(float(item.get("time_ps"))):
                return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}
        if observed != expected:
            return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INCOMPLETE"}
        return {"status": "VALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_VALID"}
    except Exception:
        return {"status": "INVALID", "code": "PERIODIC_IMAGE_DIAGNOSTICS_INVALID"}


def _validate_sasa_frame_evidence_impl(
    definition: Mapping[str, Any], *, runtime_context: Any = None,
) -> dict[str, Any]:
    """Validate SASA spatial evidence without imposing a temporal contract.

    SASA is a per-frame spatial observable.  A single frame has enough spatial
    information when its component memberships, box, image mapping and final
    compactness evidence are present; temporal jump diagnostics belong to the
    receptor-relative ligand observable only.
    """

    try:
        if definition.get("trajectory_role") != "SASAAnalysisTrajectory":
            return {"status": "INVALID", "code": "SASA_SPATIAL_ROLE_INVALID"}
        if definition.get("image_policy_id") != SASA_IMAGE_POLICY_ID:
            return {"status": "INVALID", "code": "SASA_IMAGE_POLICY_ID_INVALID"}
        if definition.get("component_image_reference") != dict(SASA_COMPONENT_IMAGE_REFERENCE):
            return {"status": "INVALID", "code": "SASA_COMPONENT_IMAGE_REFERENCE_INVALID"}
        assembly = definition.get("assembly_policy")
        if (
            not isinstance(assembly, Mapping)
            or assembly.get("status") != "SUPPORTED"
            or assembly.get("policy") not in {"single_bound_complex", "multi_component_bound_complex"}
        ):
            return {"status": "INVALID", "code": "SASA_ASSEMBLY_POLICY_INVALID"}
        topology = definition.get("component_topology_validation")
        if (
            not isinstance(topology, Mapping)
            or topology.get("status") != "VALID"
            or topology.get("code") != "SASA_COMPONENT_TOPOLOGY_VALID"
            or topology.get("allows_scientific_interpretation") is not True
        ):
            return {"status": "INVALID", "code": "SASA_COMPONENT_TOPOLOGY_INVALID"}
        time_evidence = definition.get("time_evidence")
        if not isinstance(time_evidence, Mapping) or time_evidence.get("status") != "OK":
            return {"status": "INVALID", "code": "SASA_SPATIAL_TIME_EVIDENCE_MISSING"}
        frame_count = int(time_evidence.get("frame_count") or 0)
        if frame_count < 1:
            return {"status": "INVALID", "code": "SASA_SPATIAL_FRAME_COUNT_INVALID"}
        time_axis = str(time_evidence.get("time_axis_status") or "")
        if (
            frame_count == 1 and time_axis != "SINGLE_FRAME"
            or frame_count > 1 and time_axis != "strictly_increasing"
        ):
            return {"status": "INVALID", "code": "SASA_SPATIAL_TIME_AXIS_INVALID"}
        timestamps = time_evidence.get("timestamps_ps")
        if not isinstance(timestamps, Sequence) or isinstance(timestamps, (str, bytes)) or len(timestamps) != frame_count:
            return {"status": "INVALID", "code": "SASA_SPATIAL_TIME_EVIDENCE_INVALID"}
        values = [float(value) for value in timestamps]
        if not all(math.isfinite(value) for value in values):
            return {"status": "INVALID", "code": "SASA_SPATIAL_TIME_EVIDENCE_INVALID"}
        if frame_count > 1 and any(right <= left for left, right in zip(values, values[1:])):
            return {"status": "INVALID", "code": "SASA_SPATIAL_TIME_AXIS_INVALID"}
        continuity = definition.get("continuity_validation")
        if (
            not isinstance(continuity, Mapping)
            or continuity.get("status") != "NOT_APPLICABLE"
            or continuity.get("code") != "PERIODIC_IMAGE_CONTINUITY_NOT_APPLICABLE"
            or continuity.get("allows_scientific_interpretation") is not False
            or continuity.get("ambiguous_frames")
        ):
            return {"status": "INVALID", "code": "SASA_SPATIAL_TEMPORAL_STATUS_INVALID"}
        anchors = definition.get("anchor_components")
        frames = definition.get("frame_evidence")
        if not isinstance(anchors, Sequence) or isinstance(anchors, (str, bytes)) or not anchors:
            return {"status": "INVALID", "code": "SASA_SPATIAL_ANCHORS_UNRESOLVED"}
        if not isinstance(frames, Sequence) or isinstance(frames, (str, bytes)) or len(frames) != frame_count:
            return {"status": "INVALID", "code": "SASA_SPATIAL_FRAME_EVIDENCE_INCOMPLETE"}
        components = definition.get("components")
        if not isinstance(components, Sequence) or isinstance(components, (str, bytes)):
            return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENTS_UNRESOLVED"}
        surface_indices = [int(value) for value in (definition.get("surface_atom_indices") or ())]
        if (
            not surface_indices or len(surface_indices) != len(set(surface_indices))
            or any(value < 1 for value in surface_indices)
            or int(definition.get("surface_atom_count") or -1) != len(surface_indices)
            or definition.get("membership_sha256") != _member_hash(surface_indices)
        ):
            return {"status": "INVALID", "code": "SASA_SPATIAL_SURFACE_MEMBERSHIP_INVALID"}
        all_components = [*anchors, *components]
        component_names: list[str] = []
        covered: set[int] = set()
        component_counts = definition.get("component_atom_counts")
        if not isinstance(component_counts, Mapping):
            return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_COUNTS_INVALID"}
        for item in all_components:
            if not isinstance(item, Mapping) or not item.get("component_id"):
                return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENTS_UNRESOLVED"}
            component_id = str(item["component_id"])
            if component_id in component_names:
                return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENTS_OVERLAP"}
            component_names.append(component_id)
            indices = [int(value) for value in (item.get("atom_indices") or ())]
            if not indices or len(indices) != len(set(indices)) or covered.intersection(indices):
                return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENTS_OVERLAP"}
            if (
                item.get("membership_sha256") != _member_hash(indices)
                or int(component_counts.get(component_id) or -1) != len(indices)
            ):
                return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_COUNTS_INVALID"}
            covered.update(indices)
        if covered != set(surface_indices):
            return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_PARTITION_INVALID"}
        topology_evidence = topology.get("topology_evidence")
        if not isinstance(topology_evidence, Mapping) or any(
            not isinstance(topology_evidence.get(str(item.get("component_id"))), Mapping)
            or topology_evidence[str(item.get("component_id"))].get("translation_coherent") is not True
            for item in components
        ):
            return {"status": "INVALID", "code": "SASA_COMPONENT_TOPOLOGY_INVALID"}
        # The primary chain defines the reference; every other chain and each
        # selected cofactor/ligand receives a per-frame lattice mapping.
        frame_component_names = set(component_names[1:])
        if runtime_context is not None:
            runtime_context.check_cancelled()
            runtime_context.report("校验帧映射", 0, frame_count, force=True)
        for expected_frame, frame in enumerate(frames):
            if runtime_context is not None and expected_frame % runtime_context.cancel_poll_frames == 0:
                runtime_context.check_cancelled()
            if not isinstance(frame, Mapping) or int(frame.get("frame", -1)) != expected_frame:
                return {"status": "INVALID", "code": "SASA_SPATIAL_FRAME_EVIDENCE_INVALID"}
            box = np.asarray(frame.get("box_vectors_angstrom"), dtype=np.float64)
            determinant = float(np.linalg.det(box)) if box.shape == (3, 3) else 0.0
            frame_time = float(frame.get("time_ps"))
            if (
                box.shape != (3, 3) or not np.all(np.isfinite(box))
                or not math.isfinite(determinant) or determinant <= np.finfo(float).tiny
                or not math.isfinite(frame_time)
                or not math.isclose(frame_time, values[expected_frame], rel_tol=1e-10, abs_tol=1e-7)
            ):
                return {"status": "INVALID", "code": "SASA_SPATIAL_BOX_INVALID"}
            observed = frame.get("components")
            if not isinstance(observed, Mapping) or set(observed) != frame_component_names:
                return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_EVIDENCE_INCOMPLETE"}
            for component_id in frame_component_names:
                details = observed.get(component_id)
                if not isinstance(details, Mapping):
                    return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_EVIDENCE_INVALID"}
                raw = np.asarray(details.get("raw_relative_center_angstrom"), dtype=np.float64)
                imaged = np.asarray(details.get("imaged_relative_center_angstrom"), dtype=np.float64)
                raw_shift = np.asarray(details.get("lattice_shift"), dtype=np.float64)
                if raw.shape != (3,) or imaged.shape != (3,) or raw_shift.shape != (3,):
                    return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_EVIDENCE_INVALID"}
                if (
                    not np.all(np.isfinite(raw)) or not np.all(np.isfinite(imaged))
                    or not np.all(np.isfinite(raw_shift))
                    or not np.array_equal(raw_shift, np.rint(raw_shift))
                ):
                    return {"status": "INVALID", "code": "SASA_SPATIAL_COMPONENT_EVIDENCE_INVALID"}
                try:
                    expected_imaged, expected_shift, tied = _minimum_image(raw, box)
                except ValueError:
                    return {"status": "INVALID", "code": "SASA_SPATIAL_IMAGE_MAPPING_INVALID"}
                if tied:
                    return {"status": "INVALID", "code": "SASA_SPATIAL_IMAGE_MAPPING_AMBIGUOUS"}
                if (
                    not np.array_equal(raw_shift.astype(np.int64), expected_shift)
                    or not np.allclose(imaged, expected_imaged, rtol=1e-10, atol=1e-8)
                ):
                    return {"status": "INVALID", "code": "SASA_SPATIAL_IMAGE_MAPPING_INVALID"}
            if runtime_context is not None:
                runtime_context.report("校验帧映射", expected_frame + 1, frame_count)
        temporal_validation = definition.get("temporal_validation")
        if (
            definition.get("temporal_status") != "NOT_APPLICABLE"
            or not isinstance(temporal_validation, Mapping)
            or temporal_validation.get("status") != "NOT_APPLICABLE"
            or temporal_validation.get("code") != "PERIODIC_IMAGE_CONTINUITY_NOT_APPLICABLE"
            or temporal_validation.get("allows_scientific_interpretation") is not False
        ):
            return {"status": "INVALID", "code": "SASA_SPATIAL_TEMPORAL_STATUS_INVALID"}
        return {"status": "VALID", "code": "SASA_SPATIAL_FRAME_EVIDENCE_VALID"}
    except (TypeError, ValueError, OverflowError):
        return {"status": "INVALID", "code": "SASA_SPATIAL_FRAME_EVIDENCE_INVALID"}


def validate_sasa_frame_evidence(
    definition: Mapping[str, Any], *, runtime_context: Any = None,
) -> dict[str, Any]:
    """Return spatial validation under the shared status/code/trust contract."""

    result = _validate_sasa_frame_evidence_impl(
        definition, runtime_context=runtime_context,
    )
    status = result.get("status")
    code = result.get("code")
    if (
        status not in {"VALID", "INVALID"}
        or not isinstance(code, str) or not code.strip()
        or status == "VALID" and not code.endswith("VALID")
        or status == "INVALID" and code.endswith("VALID")
    ):
        return {
            "status": "INVALID",
            "code": "SASA_SPATIAL_STATUS_CODE_CONTRACT_INVALID",
            "allows_scientific_interpretation": False,
        }
    result["allows_scientific_interpretation"] = status == "VALID"
    return result
