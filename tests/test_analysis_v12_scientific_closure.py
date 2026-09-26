"""V12 source regressions for canonical identities and trust contracts.

The MDAnalysis and mock-runner fixtures below are source-level tests only; they
do not execute or represent real GROMACS validation.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys

import numpy as np
import pytest

from analysis.comparison import (
    MetricSeriesKey,
    NumericSeries,
    SeriesSource,
    _compatibility,
    _distance_scientific_identity,
    _hbond_scientific_identity,
    _sasa_scientific_identity,
)
from analysis.periodic_assembly import (
    LIGAND_TEMPORAL_IMAGE_POLICY,
    SASA_IMAGE_POLICY,
    validate_frame_image_diagnostics,
    validate_sasa_frame_evidence,
    write_receptor_relative_ligand_trajectory,
)
from analysis.scientific_identity import (
    ANALYSIS_IMPLEMENTATION_GENERATION,
    SASA_COMPONENT_IMAGE_REFERENCE,
    SASA_IMAGE_POLICY_ID,
    SASA_MAPPING_DESCRIPTION,
    canonical_hbond_backend_family,
)
from analysis.scientific_validation import validate_scientific_evidence
from analysis.standard import _aggregate_sasa_trust
from analysis.trajectory import prepare_v10_spatial_analysis_trajectories


def _write_fixture(tmp_path: Path, *, p450: bool = False):
    import MDAnalysis as mda

    atom_count = 5 if p450 else 4
    atom_resindex = np.asarray([0, 0, 1, 2, 2] if p450 else [0, 0, 1, 1])
    universe = mda.Universe.empty(
        atom_count,
        n_residues=3 if p450 else 2,
        atom_resindex=atom_resindex,
        trajectory=True,
    )
    universe.add_TopologyAttr(
        "names", ["CA", "CB", "FE", "C1", "C2"][:atom_count],
    )
    universe.add_TopologyAttr(
        "resnames", ["ALA", "HEM", "LIG"] if p450 else ["ALA", "LIG"],
    )
    universe.add_TopologyAttr(
        "resids", [1, 2, 3] if p450 else [1, 2],
    )
    universe.add_TopologyAttr(
        "elements", ["C", "C", "FE", "C", "C"][:atom_count],
    )
    universe.dimensions = [10.0, 10.0, 10.0, 90.0, 90.0, 90.0]
    coordinates = np.asarray(
        [[1.0, 1.0, 1.0], [2.0, 1.0, 1.0], [2.5, 1.0, 1.0],
         [3.0, 1.0, 1.0], [3.4, 1.0, 1.0]][:atom_count],
        dtype=np.float32,
    )
    universe.atoms.positions = coordinates
    topology = tmp_path / ("p450.gro" if p450 else "protein-ligand.gro")
    universe.atoms.write(str(topology))
    trajectory = tmp_path / ("p450.xtc" if p450 else "protein-ligand.xtc")
    with mda.Writer(str(trajectory), n_atoms=atom_count, precision=6) as writer:
        universe.trajectory.ts.time = 0.0
        writer.write(universe.atoms)
    universe.trajectory.close()

    ligand = [4, 5] if p450 else [3, 4]
    all_atoms = list(range(1, atom_count + 1))
    groups = {
        "System": all_atoms,
        "Protein": [1, 2],
        "Receptor": [1, 2],
        "Protein_Chain_1": [1, 2],
        "Backbone": [1, 2],
        "C-alpha": [1],
        "Receptor_Heavy": [1, 2],
        "SASA_Surface": all_atoms,
        "Molecular_Complex": all_atoms,
        "Complex": all_atoms,
        "Primary_Ligand": ligand,
        "Ligand_A": ligand,
        "Ligand_A_Heavy": ligand,
        "Ligand_Component_1": ligand,
        "SASA_Selected_Ligands": ligand,
        "SASA_Bound_Components": ligand,
    }
    if p450:
        groups["HEM"] = [3]
        groups["SASA_Bound_Components"] = [3, *ligand]
    index = tmp_path / ("p450.ndx" if p450 else "protein-ligand.ndx")
    lines = []
    for name, members in groups.items():
        lines.extend((f"[ {name} ]", " ".join(map(str, members)), ""))
    index.write_text("\n".join(lines), encoding="ascii")
    return topology, trajectory, index, groups


class _MockAnalysisRunner:
    def run(self, command, *, expected_outputs=(), **_kwargs):
        for raw_path in expected_outputs:
            path = Path(raw_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('@ xaxis label "Time (ps)"\n0 1.0\n', encoding="ascii")
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def _source(metric: str, provenance: dict[str, object]) -> SeriesSource:
    return SeriesSource(
        key=MetricSeriesKey(metric, "receptor-Ligand_A", None, "nm"),
        path=Path(f"{metric}.xvg"),
        series=NumericSeries((0.0, 1.0), (0.1, 0.2), "Time (ps)", "nm"),
        provenance={"metric": metric, **provenance},
    )


def _selection(name: str, digest: str) -> dict[str, object]:
    return {
        "group": name,
        "role": "receptor" if name == "Receptor" else "ligand",
        "selection_identity": {
            "status": "VALID",
            "semantic_type": "protein" if name == "Receptor" else "ligand",
            "atom_count": 2,
            "membership_sha256": digest,
            "component_ids": [name],
            "component_roles": [{"role": "selected_component"}],
        },
    }


def _distance_provenance() -> dict[str, object]:
    return {
        "metric": "center-of-mass separation",
        "selection": {"measure": "COM(Receptor) to COM(Ligand_A)"},
        "object_a": _selection("Receptor", "a" * 64),
        "object_b": _selection("Ligand_A", "b" * 64),
        "trajectory_policy": {"metric_trajectory_role": "geometry"},
        "parameters": {
            "trajectory_role": "geometry",
            "measurement_type": "center_of_mass_separation",
            "center_definition": "center_of_mass",
            "mass_weighting_semantics": "mass-weighted COM",
            "selection_semantics": "explicit object_a/object_b selections",
            "backend_semantic_family": "gmx-distance-com",
            "metric_pbc_policy": {
                "trajectory_role": "geometry",
                "measurement_pbc_policy": "enabled",
                "minimum_image_policy": "enabled",
                "tool_rmpbc_policy": "disabled_after_upstream_reconstruction",
                "trajectory_reconstruction_owner": "AutoGMX",
                "molecule_reconstruction_policy": "upstream",
            },
        },
    }


def _hbond_provenance() -> dict[str, object]:
    return {
        "metric": "hydrogen-bond count per frame",
        "selection": {"measure": ["Receptor", "Ligand_A"]},
        "object_a": _selection("Receptor", "a" * 64),
        "object_b": _selection("Ligand_A", "b" * 64),
        "trajectory_policy": {"metric_trajectory_role": "geometry"},
        "parameters": {
            "trajectory_role": "geometry",
            "backend": "modern-selection",
            "backend_semantic_family": "modern-selection",
            "gromacs_version": "2026.2",
            "distance_definition": "donor-acceptor",
            "distance_cutoff_nm": 0.35,
            "angle_definition": "hydrogen-donor-acceptor",
            "angle_cutoff_degrees": 30,
            "angle_convention": "D-H-A angle >= 150 degrees",
            "donor_elements": ["N", "O"],
            "acceptor_elements": ["N", "O"],
            "donor_rule": "topology hydrogens attached to N/O",
            "merge_policy": "merge duplicate donor-acceptor pairs",
            "selection_semantics": "modern-selection-pairs",
            "metric_pbc_policy": {
                "trajectory_role": "geometry",
                "measurement_pbc_policy": "enabled",
                "minimum_image_policy": "enabled",
                "tool_rmpbc_policy": "disabled_after_upstream_reconstruction",
                "trajectory_reconstruction_owner": "AutoGMX",
                "molecule_reconstruction_policy": "upstream",
            },
        },
    }


def _complex_sasa_provenance(image_policy: str = SASA_IMAGE_POLICY_ID):
    return {
        "parameters": {
            "context": "complex",
            "observable_type": "complex_context_sasa",
            "effective_probe_radius_nm": 0.14,
            "effective_ndots": 96,
            "surface_definition": {
                "status": "VALID",
                "surface_group": "SASA_Surface",
                "surface_components": {"Protein": 2, "Ligand_A": 2},
            },
            "sasa_spatial_definition": {
                "status": "VALID",
                "trajectory_role": "SASAAnalysisTrajectory",
                "image_policy_id": image_policy,
                "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
                "assembly_policy": {"policy": "single_bound_complex"},
                "compactness_validation_policy": "representative-atom-contact-exact-lattice-v2",
            },
            "metric_pbc_policy": {
                "trajectory_role": "SASAAnalysisTrajectory",
                "measurement_pbc_policy": "enabled",
                "minimum_image_policy": "enabled",
                "tool_rmpbc_policy": "disabled_after_upstream_reconstruction",
            },
        },
    }


def test_canonical_generation_and_sasa_policy_are_shared_by_planning_and_cache(tmp_path: Path):
    from analysis import pipeline, standalone
    from analysis.plan import planned_metric_definitions
    from analysis.standalone import AnalysisInputs, _analysis_cache_signature

    assert ANALYSIS_IMPLEMENTATION_GENERATION == "v0.6.23-analysis-scientific-correctness-v12"
    assert pipeline.ANALYSIS_IMPLEMENTATION_GENERATION is ANALYSIS_IMPLEMENTATION_GENERATION
    assert standalone.ANALYSIS_IMPLEMENTATION_GENERATION is ANALYSIS_IMPLEMENTATION_GENERATION
    assert SASA_IMAGE_POLICY == SASA_IMAGE_POLICY_ID == "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"

    topology, trajectory, index, raw_groups = _write_fixture(tmp_path)
    definitions = planned_metric_definitions(
        ["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities={"features": {}}, contact_cutoff_nm=0.45,
        contact_atom_basis="heavy-atom",
    )
    spatial = definitions["sasa_spatial_definition"]
    observable = definitions["sasa_observables"]["complex_context"]
    assert spatial["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert observable["image_policy_id"] == spatial["image_policy_id"]
    assert definitions["sasa_observable_definition_digests"]["complex_context"]

    inputs = AnalysisInputs(
        topology=topology, trajectory=trajectory, coordinates=topology,
        index=index, ligand_resnames=["LIG"], primary_ligand_resname="LIG",
    )
    _signature, payload = _analysis_cache_signature(
        inputs, ["sasa"], start_ns=0.0, end_ns=None, gmx=sys.executable,
        max_analysis_frames=10, analysis_cpu_threads=0,
        generate_complex_only=False, animation_max_frames=10,
        animation_fps=20, language="en", multimer_mode=False,
        aggregate_fingerprint=None, metric_definitions=definitions,
    )
    definition = payload["analysis_definition"]
    assert definition["analysis_implementation_generation"] == ANALYSIS_IMPLEMENTATION_GENERATION
    assert definition["sasa_spatial_definition"]["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert payload["observable_cache_signatures"]["complex_context_sasa"]

    energy = tmp_path / "md.edr"
    energy.write_bytes(b"synthetic energy identity")
    planned, _digest = pipeline._planned_analysis_definition(
        config={"analysis": {}}, tpr=topology, xtc=trajectory,
        edr=energy, index=index,
        groups={name: number for number, name in enumerate(raw_groups, start=1)},
        selected_analyses=["sasa"], start_ns=0.0, end_ns=None,
        multimer_mode=False, backend_fingerprint={"gromacs_version": "2026.2"},
    )
    assert ANALYSIS_IMPLEMENTATION_GENERATION in repr(planned)


@pytest.mark.parametrize("p450", [False, True], ids=["protein-ligand", "p450-heme-substrate"])
def test_single_frame_sasa_is_spatially_valid_without_temporal_continuity(tmp_path: Path, p450: bool):
    from analysis.scientific_validation import validate_scientific_evidence
    from analysis.sasa_surface import audit_sasa_surface

    topology, trajectory, index, groups = _write_fixture(tmp_path, p450=p450)
    prepared = prepare_v10_spatial_analysis_trajectories(
        "gmx", topology, trajectory, topology, index, tmp_path / "spatial",
        {name: position for position, name in enumerate(groups, start=1)},
        runner=object(), system_type="metalloenzyme" if p450 else "protein-ligand",
        prepare_sasa=True, prepare_ligand_pose=False,
    )
    spatial = prepared["sasa_spatial_definition"]
    assert spatial["status"] == "VALID", spatial
    assert spatial["code"] == "PERIODIC_ASSEMBLY_VALID"
    assert spatial["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert spatial["time_axis_status"] == "SINGLE_FRAME"
    assert spatial["temporal_status"] == "NOT_APPLICABLE"
    assert spatial["continuity_validation"]["status"] == "NOT_APPLICABLE"
    assert spatial["continuity_validation"]["code"] == "PERIODIC_IMAGE_CONTINUITY_NOT_APPLICABLE"
    assert spatial["continuity_validation"]["allows_scientific_interpretation"] is False
    assert spatial["component_topology_validation"]["status"] == "VALID"
    assert spatial["component_topology_validation"]["allows_scientific_interpretation"] is True
    spatial_validation = validate_sasa_frame_evidence(spatial)
    assert spatial_validation["status"] == "VALID"
    assert spatial_validation["code"] == "SASA_SPATIAL_FRAME_EVIDENCE_VALID"
    assert spatial_validation["allows_scientific_interpretation"] is True
    tampered_spatial = deepcopy(spatial)
    first_component = str(tampered_spatial["components"][0]["component_id"])
    tampered_spatial["frame_evidence"][0]["components"][first_component]["lattice_shift"] = [0.5, 0, 0]
    invalid_spatial = validate_sasa_frame_evidence(tampered_spatial)
    assert invalid_spatial["status"] == "INVALID"
    assert invalid_spatial["allows_scientific_interpretation"] is False
    tampered_spatial = deepcopy(spatial)
    tampered_spatial["component_topology_validation"]["status"] = "INVALID"
    assert validate_sasa_frame_evidence(tampered_spatial)["status"] == "INVALID"

    surface = audit_sasa_surface(
        index,
        required_ligand_groups=["Ligand_Component_1"],
        required_cofactor_groups=["HEM"] if p450 else [],
        p450_mode=p450,
    )
    assert surface["status"] == "VALID", surface
    role = prepared["trajectory_roles"]["SASAAnalysisTrajectory"]
    evidence = validate_scientific_evidence("sasa_geometry", {
        "trajectory_policy": {
            "metric_trajectory_role": "SASAAnalysisTrajectory",
            "metric_trajectory_path": spatial["path"],
            "metric_trajectory_sha256": spatial["sha256"],
        },
        "parameters": {
            "trajectory_role": "SASAAnalysisTrajectory",
            "sasa_spatial_definition": spatial,
            "surface_definition": surface,
            "trajectory_parent_sha256": spatial["parent_sha256"],
            "trajectory_path": spatial["path"],
            "trajectory_sha256": spatial["sha256"],
            "actual_command": {"argv": ["gmx", "sasa", "-f", spatial["path"]]},
        },
    })
    assert evidence.status.value == "SUCCESS", evidence.to_dict()
    assert evidence.code == "VALIDATION_PASS"
    assert evidence.allows_scientific_interpretation is True
    assert role["image_policy_id"] == SASA_IMAGE_POLICY_ID


def test_realized_sasa_provenance_digest_and_comparison_share_canonical_policy(tmp_path: Path):
    from analysis.plan import planned_metric_definitions
    from analysis.provenance import digest_json
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from workflow.system_builder import read_index_groups

    topology, trajectory, index, _raw_groups = _write_fixture(tmp_path)
    groups = read_index_groups(index)
    planned = planned_metric_definitions(
        ["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities={"features": {}}, contact_cutoff_nm=0.45,
        contact_atom_basis="heavy-atom",
    )
    prepared = prepare_v10_spatial_analysis_trajectories(
        "gmx", topology, trajectory, topology, index, tmp_path / "spatial",
        groups, runner=object(), prepare_sasa=True, prepare_ligand_pose=False,
    )
    spatial = prepared["sasa_spatial_definition"]
    assert spatial["image_policy_id"] == planned["sasa_spatial_definition"]["image_policy_id"]
    role_evidence = dict(prepared["trajectory_roles"])
    role_evidence["geometry"] = {
        "role": "geometry", "path": str(trajectory),
        "sha256": __import__("hashlib").sha256(trajectory.read_bytes()).hexdigest(),
    }
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "sasa": True,
        "geometry_analysis_trajectory": str(trajectory),
        "geometry_reference_structure": str(topology),
        "sasa_analysis_trajectory": str(spatial["path"]),
        "sasa_spatial_definition": spatial,
        "trajectory_role_evidence": role_evidence,
        "trajectory_preprocessed_time_range": True,
        "sasa_probe_radius_nm": 0.14,
        "sasa_ndots": 96,
        "gromacs_analysis_features": {
            "gromacs_version": "2026.2",
            "boolean_options": {
                "sasa": {
                    "pbc": {"toggle_supported": True, "default": True, "positive_flag": "-pbc"},
                    "rmpbc": {"toggle_supported": True, "default": True, "negative_flag": "-normpbc"},
                },
            },
        },
    })
    result = run_standard_analyses(
        "gmx", topology, trajectory, None, index, tmp_path / "analysis",
        groups, options, _MockAnalysisRunner(),
    )
    complex_outcome = next(
        item for item in result["analysis_outcomes"]
        if item.get("observable_type") == "complex_context_sasa"
    )
    trace = complex_outcome["provenance"]
    parameters = trace["parameters"]
    assert complex_outcome["status"] == "produced"
    assert parameters["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert parameters["sasa_spatial_definition"]["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert _sasa_scientific_identity(trace)["image_policy_id"] == SASA_IMAGE_POLICY_ID

    spatial_definition = parameters["sasa_spatial_definition"]
    expected_digest_input = {
        "observable_type": parameters["observable_type"],
        "trajectory_role": parameters["trajectory_role"],
        "surface_selection": parameters["surface_selection"],
        "output_selection": parameters["output_selection"],
        "output_atom_indices": parameters["output_atom_indices"],
        "probe_radius_nm": parameters["probe_radius_nm"],
        "ndots": parameters["ndots"],
        "surface_membership_sha256": parameters["surface_definition"]["surface_membership_sha256"],
        "image_policy_id": spatial_definition["image_policy_id"],
        "mapping_description": spatial_definition["mapping_description"],
        "component_image_reference": spatial_definition["component_image_reference"],
        "sasa_image_policy": spatial_definition["image_policy_id"],
        "sasa_assembly_policy": spatial_definition["assembly_policy"],
        "sasa_spatial_status": spatial_definition["status"],
        "compactness_validation_policy": spatial_definition["compactness_validation_policy"],
    }
    assert parameters["observable_definition_digest"] == digest_json(expected_digest_input)


def test_single_frame_ligand_trajectory_is_not_claimed_temporally_valid(tmp_path: Path):
    topology, trajectory, _index, _groups = _write_fixture(tmp_path)
    result = write_receptor_relative_ligand_trajectory(
        topology, trajectory, tmp_path / "ligand-relative.trr",
        anchor_components=[{"component_id": "Receptor", "role": "receptor_anchor", "atom_indices": [1, 2]}],
        components=[{"component_id": "Ligand_A", "role": "selected_ligand", "atom_indices": [3, 4], "shared_image_approved": True}],
        surface_atom_indices=[1, 2, 3, 4],
        policy=LIGAND_TEMPORAL_IMAGE_POLICY,
    )
    assert result["trajectory_role"] == "ReceptorRelativeLigandTrajectory"
    assert result["temporal_status"] == "INSUFFICIENT_DATA"
    assert result["status"] == "INVALID"
    assert result["code"] == "PERIODIC_IMAGE_TEMPORAL_EVIDENCE_INSUFFICIENT"
    assert result["allows_scientific_interpretation"] is False
    assert result["temporal_validation"] == {
        "status": "INSUFFICIENT_DATA",
        "code": "PERIODIC_IMAGE_CONTINUITY_INSUFFICIENT_DATA",
        "allows_scientific_interpretation": False,
    }
    assert result["component_topology_validation"]["status"] == "NOT_APPLICABLE"
    assert result["component_topology_validation"]["code"] == "SASA_COMPONENT_TOPOLOGY_NOT_APPLICABLE"
    assert validate_frame_image_diagnostics(result)["status"] == "INVALID"
    validation = validate_scientific_evidence("ligand_periodic_image", {
        "parameters": {
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "trajectory_sha256": result["sha256"],
            "trajectory_parent_sha256": result["parent_sha256"],
            "ligand_image_definition": result,
        },
    })
    assert validation.status.value == "INVALID"
    assert validation.allows_scientific_interpretation is False


def test_geometry_and_aligned_trajectory_fit_provenance_match_command(tmp_path: Path):
    trajectory = tmp_path / "geometry.xtc"
    trajectory.write_bytes(b"synthetic trajectory identity")
    geometry = {
        "fit": {"applied": False, "group": None, "reference": None},
        "trajectory_policy": {
            "metric_trajectory_role": "geometry",
            "metric_trajectory_path": str(trajectory),
        },
        "parameters": {
            "trajectory_role": "geometry",
            "trajectory_path": str(trajectory),
            "fit_applied": False,
            "trajectory_definition": {
                "role": "geometry", "fitting_applied": False,
                "human_name": "GeometryAnalysisTrajectory",
            },
            "actual_command": {"argv": ["gmx", "distance", "-f", str(trajectory)]},
        },
    }
    assert validate_scientific_evidence("trajectory_role_provenance", geometry).status.value == "SUCCESS"

    fitted_command = deepcopy(geometry)
    fitted_command["parameters"]["actual_command"]["argv"].extend(["-fit", "rot+trans"])
    invalid = validate_scientific_evidence("trajectory_role_provenance", fitted_command)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_INCONSISTENT"

    conflicting_fit_flag = deepcopy(geometry)
    conflicting_fit_flag["parameters"]["fit_applied"] = True
    invalid = validate_scientific_evidence("trajectory_role_provenance", conflicting_fit_flag)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_INCONSISTENT"

    conflicting_pbc_role = deepcopy(geometry)
    conflicting_pbc_role["parameters"]["metric_pbc_policy"] = {
        "trajectory_role": "aligned",
    }
    invalid = validate_scientific_evidence("trajectory_role_provenance", conflicting_pbc_role)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_INCONSISTENT"

    conflicting_role = deepcopy(geometry)
    conflicting_role["trajectory_policy"]["metric_trajectory_role"] = "aligned"
    invalid = validate_scientific_evidence("trajectory_role_provenance", conflicting_role)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_INCONSISTENT"

    unknown_role = deepcopy(geometry)
    unknown_role["parameters"]["trajectory_role"] = "GeometryAnalysisTrajectory"
    unknown_role["trajectory_policy"]["metric_trajectory_role"] = "GeometryAnalysisTrajectory"
    invalid = validate_scientific_evidence("trajectory_role_provenance", unknown_role)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_ROLE_UNKNOWN"

    aligned = {
        "fit": {"applied": True, "group": "Backbone", "reference": "first analyzed frame"},
        "trajectory_policy": {
            "metric_trajectory_role": "aligned",
            "metric_trajectory_path": str(trajectory),
        },
        "parameters": {
            "trajectory_role": "aligned",
            "trajectory_path": str(trajectory),
            "fit_applied": True,
            "trajectory_definition": {
                "role": "aligned", "fitting_applied": True,
                "fit_group": "Backbone", "fit_reference": "first analyzed frame",
            },
            "actual_command": {"argv": ["gmx", "covar", "-f", str(trajectory)]},
        },
    }
    assert validate_scientific_evidence("trajectory_role_provenance", aligned).status.value == "SUCCESS"

    missing_aligned_fit = deepcopy(aligned)
    missing_aligned_fit["fit"]["applied"] = False
    invalid = validate_scientific_evidence("trajectory_role_provenance", missing_aligned_fit)
    assert invalid.status.value == "INVALID"
    assert invalid.code == "TRAJECTORY_PROVENANCE_INCONSISTENT"


@pytest.mark.parametrize("field,value", [
    ("trajectory_role", "aligned"),
    ("measurement_type", "center_of_geometry_separation"),
    ("center_definition", "center_of_geometry"),
    ("mass_weighting_semantics", "not_applicable"),
    ("minimum_image_policy", "disabled"),
    ("measurement_pbc_policy", "disabled"),
])
def test_distance_comparison_rejects_changed_effective_definition(field: str, value: object):
    left = _distance_provenance()
    right = deepcopy(left)
    if field in {"trajectory_role", "measurement_type", "center_definition", "mass_weighting_semantics"}:
        right["parameters"][field] = value
        if field == "trajectory_role":
            right["trajectory_policy"]["metric_trajectory_role"] = value
    else:
        right["parameters"]["metric_pbc_policy"][field] = value
    assert _distance_scientific_identity(left) != _distance_scientific_identity(right)
    error = _compatibility(_source("distance", left), _source("distance", right))[1]
    assert error is not None and "DISTANCE_COMPARISON_INCOMPATIBLE" in error


def test_distance_comparison_fails_closed_on_missing_selection_identity():
    incomplete = _distance_provenance()
    incomplete["object_a"].pop("selection_identity")
    assert _distance_scientific_identity(incomplete) is None

    conflicting_role = _distance_provenance()
    conflicting_role["parameters"]["metric_pbc_policy"]["trajectory_role"] = "aligned"
    assert _distance_scientific_identity(conflicting_role) is None


@pytest.mark.parametrize("field,value", [
    ("backend_semantic_family", "legacy-hbond"),
    ("distance_cutoff_nm", 0.40),
    ("angle_convention", "H-D-A angle <= 30 degrees"),
    ("donor_elements", ["N"]),
    ("acceptor_elements", ["O"]),
    ("merge_policy", "keep duplicate donor-acceptor pairs separate"),
    ("minimum_image_policy", "disabled"),
    ("measurement_pbc_policy", "disabled"),
])
def test_hbond_comparison_rejects_changed_effective_definition(field: str, value: object):
    left = _hbond_provenance()
    right = deepcopy(left)
    if field in {"minimum_image_policy", "measurement_pbc_policy"}:
        right["parameters"]["metric_pbc_policy"][field] = value
    else:
        right["parameters"][field] = value
    assert _hbond_scientific_identity(left) != _hbond_scientific_identity(right)
    error = _compatibility(_source("hbond", left), _source("hbond", right))[1]
    assert error is not None and "HBOND_COMPARISON_INCOMPATIBLE" in error


def test_hbond_version_is_provenance_but_legacy_modern_family_is_incompatible():
    modern = _hbond_provenance()
    other_version = deepcopy(modern)
    other_version["parameters"]["gromacs_version"] = "2027.1"
    assert _hbond_scientific_identity(modern) == _hbond_scientific_identity(other_version)
    assert _compatibility(_source("hbond", modern), _source("hbond", other_version))[1] is None

    legacy = deepcopy(modern)
    legacy["parameters"].update({
        "backend": "legacy-subcommand",
        "backend_semantic_family": "legacy-hbond",
    })
    error = _compatibility(_source("hbond", modern), _source("hbond", legacy))[1]
    assert error is not None and "HBOND_COMPARISON_INCOMPATIBLE" in error

    legacy_alias = deepcopy(modern)
    legacy_alias["parameters"].update({
        "backend": "hbond-legacy",
        "backend_semantic_family": "hbond-legacy",
    })
    assert _hbond_scientific_identity(legacy_alias)["backend_semantic_family"] == "legacy-hbond"
    conflicting_backend = deepcopy(modern)
    conflicting_backend["parameters"]["backend"] = "legacy-subcommand"
    assert _hbond_scientific_identity(conflicting_backend) is None
    assert canonical_hbond_backend_family("unprobed") is None
    assert canonical_hbond_backend_family("hbond") is None


def test_sasa_comparison_rejects_temporal_and_unidentified_image_policies():
    current = _complex_sasa_provenance()
    legacy = _complex_sasa_provenance("FRAME_CONTINUOUS_MINIMUM_IMAGE_RELATIVE_TO_ANCHOR")
    assert _sasa_scientific_identity(current)["image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert _sasa_scientific_identity(legacy) is None
    error = _compatibility(_source("sasa", current), _source("sasa", legacy))[1]
    assert error is not None and "SASA_COMPARISON_INCOMPATIBLE" in error

    unidentified = _complex_sasa_provenance()
    unidentified["parameters"]["sasa_spatial_definition"].pop("image_policy_id")
    assert _sasa_scientific_identity(unidentified) is None

    conflicting_reference = _complex_sasa_provenance()
    conflicting_reference["parameters"]["component_image_reference"] = {
        "mode": "center_of_mass", "version": 1,
    }
    assert _sasa_scientific_identity(conflicting_reference) is None

    conflicting_assembly = _complex_sasa_provenance()
    conflicting_assembly["parameters"]["assembly_policy"] = {
        "status": "SUPPORTED", "policy": "multi_component_bound_complex",
    }
    assert _sasa_scientific_identity(conflicting_assembly) is None


def test_sasa_figure_metadata_separates_policy_id_from_description():
    from analysis.scientific_report import build_figure_metadata

    metadata = build_figure_metadata({
        "source": "complex_sasa.xvg",
        "kind": "timeseries",
        "provenance": {"parameters": {
            "sasa_spatial_definition": {
                "image_policy_id": SASA_IMAGE_POLICY_ID,
                "mapping_description": SASA_MAPPING_DESCRIPTION,
                "assembly_policy": {"policy": "single_bound_complex"},
                "status": "VALID",
                "surface_atom_count": 4,
            },
        }},
    })
    assert metadata["reference"]["sasa_image_policy_id"] == SASA_IMAGE_POLICY_ID
    assert metadata["reference"]["sasa_periodic_image_policy"] == SASA_MAPPING_DESCRIPTION

    legacy = build_figure_metadata({
        "source": "legacy_sasa.xvg", "kind": "timeseries",
        "provenance": {"parameters": {
            "sasa_spatial_definition": {"assembly_policy": {"policy": "single_bound_complex"}},
        }},
    })
    assert legacy["reference"]["sasa_image_policy_id"] == "unrecorded"


def test_sasa_trust_precedence_fails_closed():
    def item(outcome: str, provenance: str | None):
        result = {
            "status": "produced",
            "scientific_validation": {"status": outcome},
        }
        if provenance is not None:
            result["provenance"] = {"scientific_validation": {"status": provenance}}
        return result

    assert _aggregate_sasa_trust([item("INVALID", "VALID")]) == "INVALID"
    assert _aggregate_sasa_trust([item("VALID", "SUSPECT")]) == "SUSPECT"
    assert _aggregate_sasa_trust([item("VALID", "SUCCESS")]) == "VALID"
    assert _aggregate_sasa_trust([item("unrecognized", "VALID")]) == "INVALID"
    assert _aggregate_sasa_trust([item("VALID", None)]) == "INVALID"
    assert _aggregate_sasa_trust([item("WARNING", "SUCCESS")]) == "SUSPECT"
    assert _aggregate_sasa_trust([]) == "INVALID"
