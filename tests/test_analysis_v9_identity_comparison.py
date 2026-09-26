"""V9 scientific identity and quantitative-comparison boundaries."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility
from analysis.plan import (
    build_analysis_plan, build_planned_analysis_definition, planned_metric_definitions,
)
from analysis.provenance import planned_analysis_definition_digest
from analysis.scientific_identity import SASA_COMPONENT_IMAGE_REFERENCE, SASA_IMAGE_POLICY_ID


def _planned_digest(definitions: dict[str, object]) -> str:
    planned = build_planned_analysis_definition(
        inputs={"trajectory": {"sha256": "a" * 64}},
        selected_analyses=list(definitions["metric_trajectory_role"]),
        time_range_ns={"start": 0.0, "end": None},
        scientific_options=definitions,
    )
    return planned_analysis_definition_digest(planned)


def _index(path: Path, *, secondary: bool) -> Path:
    surface = "1 2 3" if secondary else "1 2"
    path.write_text(
        "[ System ]\n1 2 3\n[ Solute ]\n1 2 3\n"
        f"[ SASA_Surface ]\n{surface}\n"
        "[ Protein ]\n1\n[ Complex ]\n1 2\n[ Primary_Ligand ]\n2\n"
        "[ Ligand_A ]\n2\n",
        encoding="ascii",
    )
    return path


def test_planned_digest_changes_for_contact_pbc_and_sasa_membership(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.ndx", secondary=False)
    features = {"features": {"gromacs_version": "2026.2", "boolean_options": {
        "mindist": {"pbc": {"default": True, "toggle_supported": True, "positive_flag": "-pbc"}},
    }}}
    contacts = planned_metric_definitions(
        ["contacts"], index=index, ligand_groups=["Ligand_A"],
        capabilities=features, contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    changed = deepcopy(contacts)
    changed["metric_pbc_policy"]["contacts"]["minimum_image_policy"] = "disabled"
    assert _planned_digest(contacts) != _planned_digest(changed)
    assert contacts["contact_definition"]["trajectory_role"] == "geometry"

    sasa = planned_metric_definitions(
        ["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities=features, contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    assert sasa["sasa_surface"]["status"] == "VALID"
    _index(index, secondary=True)
    expanded = planned_metric_definitions(
        ["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities=features, contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    assert sasa["sasa_surface"]["surface_membership_sha256"] != expanded["sasa_surface"]["surface_membership_sha256"]
    assert _planned_digest(sasa) != _planned_digest(expanded)

    rmsd_a = planned_metric_definitions(
        ["rmsd"], index=index, ligand_groups=[], capabilities=features,
        contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    rmsd_b = planned_metric_definitions(
        ["rmsd"], index=index, ligand_groups=[], capabilities=features,
        contact_cutoff_nm=0.60, contact_atom_basis="all_atom_fallback",
    )
    assert _planned_digest(rmsd_a) == _planned_digest(rmsd_b)


def test_plan_routes_geometry_metrics_without_fit_dependency() -> None:
    plan = build_analysis_plan(
        inputs={}, selected_analyses=["contacts", "distance", "hbond", "sasa", "rmsd", "pca"],
        ligand_groups=["Ligand_A"], time_range_ns={"start": 0.0, "end": None},
        sampling={}, capabilities={"features": {}}, estimated_command_count=12,
        generate_complex_only=False,
    )
    tasks = {item["analysis"]: item for item in plan["analysis_tasks"]}
    for metric in ("contacts", "distance", "hbond", "sasa"):
        if metric == "sasa":
            assert tasks[metric]["dependencies"] == ["sasa_surface_assembly"]
            assert tasks[metric]["inputs"] == ["processed/spatial/sasa_analysis.trr"]
            assert tasks[metric]["metric_trajectory_role"] == "SASAAnalysisTrajectory"
        else:
            assert tasks[metric]["dependencies"] == ["trajectory_center"]
            assert tasks[metric]["inputs"] == ["processed/md_center.xtc"]
            assert tasks[metric]["metric_trajectory_role"] == "geometry"
    for metric in ("rmsd", "pca"):
        if metric == "rmsd":
            assert tasks[metric]["dependencies"] == ["trajectory_fit", "receptor_relative_ligand"]
            assert tasks[metric]["inputs"] == [
                "processed/md_fit.xtc", "processed/spatial/receptor_relative_ligand.xtc",
            ]
            assert tasks[metric]["selection_trajectory_roles"]["ligand_pose_or_positional"] == "ReceptorRelativeLigandTrajectory"
        else:
            assert tasks[metric]["dependencies"] == ["trajectory_fit"]
        assert tasks[metric]["metric_trajectory_role"] == "aligned"
    assert any(item["id"] == "geometry_reference" for item in plan["preprocessing_tasks"])


def _source(metric: str, parameters: dict[str, object]) -> SeriesSource:
    return SeriesSource(
        key=MetricSeriesKey(metric, "receptor-Ligand_A", None, "nm"),
        path=Path(f"{metric}.xvg"),
        series=NumericSeries((0.0, 1.0), (0.1, 0.2), "Time (ps)", "nm"),
        provenance={
            "metric": metric, "unit": "nm", "selection": {"measure": "Ligand_A"},
            "fit": {"group": None}, "reference": "GeometryAnalysisTrajectory",
            "trajectory_policy": {"pbc_pipeline": "whole -> nojump -> mol-center"},
            "object_a": {"group": "Protein"}, "object_b": {"group": "Ligand_A"},
            "parameters": parameters,
        },
    )


def test_contacts_comparison_requires_matching_role_basis_and_pbc() -> None:
    policy = {
        "trajectory_role": "geometry", "minimum_image_policy": "enabled",
        "measurement_pbc_policy": "enabled", "trajectory_reconstruction_owner": "AutoGMX",
        "molecule_reconstruction_policy": "upstream", "tool_rmpbc_policy": "not_exposed",
    }
    parameters = {
        "cutoff_nm": 0.45,
        "contact_definition": {
            "atom_basis": "heavy-atom", "distance_metric": "minimum_atom_pair",
            "trajectory_role": "geometry", "minimum_image_pbc": True,
        },
        "metric_pbc_policy": policy,
    }
    assert _compatibility(_source("contacts", parameters), _source("contacts", deepcopy(parameters)))[1] is None
    changed = deepcopy(parameters)
    changed["metric_pbc_policy"]["measurement_pbc_policy"] = "disabled"
    assert "CONTACT_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("contacts", parameters), _source("contacts", changed),
    )[1]
    assert "CONTACT_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("contacts", parameters), _source("contacts", {}),
    )[1]
    changed_source = _source("contacts", deepcopy(parameters))
    changed_source.provenance["trajectory_policy"]["pbc_pipeline"] = "whole -> cluster -> mol-center"
    assert "CONTACT_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("contacts", parameters), changed_source,
    )[1]


def test_sasa_comparison_requires_context_surface_and_probe_parity() -> None:
    parameters = {
        "context": "complex", "effective_probe_radius_nm": 0.14,
        "effective_ndots": 96,
        "surface_definition": {
            "status": "VALID", "surface_group": "SASA_Surface",
            "surface_components": {"Protein": 1, "Ligand_A": 1},
        },
        "sasa_spatial_definition": {
            "status": "VALID", "trajectory_role": "SASAAnalysisTrajectory",
            "image_policy_id": SASA_IMAGE_POLICY_ID,
            "component_image_reference": dict(SASA_COMPONENT_IMAGE_REFERENCE),
            "assembly_policy": {"policy": "multi_component_bound_complex"},
            "compactness_validation_policy": "representative-atom-contact-exact-lattice-v2",
        },
        "metric_pbc_policy": {
            "trajectory_role": "SASAAnalysisTrajectory", "measurement_pbc_policy": "enabled",
            "minimum_image_policy": "enabled",
            "tool_rmpbc_policy": "disabled_after_upstream_reconstruction",
        },
    }
    assert _compatibility(_source("sasa", parameters), _source("sasa", deepcopy(parameters)))[1] is None
    changed = deepcopy(parameters)
    changed["surface_definition"]["surface_components"].pop("Ligand_A")
    assert "SASA_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("sasa", parameters), _source("sasa", changed),
    )[1]
    changed = deepcopy(parameters)
    changed["sasa_spatial_definition"]["assembly_policy"]["policy"] = "single_bound_complex"
    assert "SCIENTIFIC_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("sasa", parameters), _source("sasa", changed),
    )[1]
    changed = deepcopy(parameters)
    changed["effective_probe_radius_nm"] = 0.20
    assert "SASA_COMPARISON_INCOMPATIBLE" in _compatibility(
        _source("sasa", parameters), _source("sasa", changed),
    )[1]


def test_isolated_sasa_comparison_uses_geometry_role_and_group_identity() -> None:
    parameters = {
        "context": "isolated_ligand", "observable_type": "isolated_ligand_sasa",
        "surface_selection": "Ligand_A", "output_selection": "Ligand_A",
        "effective_probe_radius_nm": 0.14, "effective_ndots": 96,
        "surface_definition": {
            "status": "VALID", "surface_group": "Ligand_A",
            "surface_components": {"Ligand_A": 2},
        },
        "component_whole_definition": {"status": "SUCCESS", "code": "VALIDATION_PASS"},
        "metric_pbc_policy": {
            "trajectory_role": "geometry", "measurement_pbc_policy": "enabled",
            "minimum_image_policy": "enabled", "tool_rmpbc_policy": "not_exposed",
        },
    }
    left = _source("sasa", parameters)
    assert _compatibility(left, _source("sasa", deepcopy(parameters)))[1] is None
    changed = deepcopy(parameters)
    changed["surface_selection"] = changed["output_selection"] = "Ligand_B"
    changed["surface_definition"]["surface_group"] = "Ligand_B"
    changed["surface_definition"]["surface_components"] = {"Ligand_B": 2}
    assert "SASA_COMPARISON_INCOMPATIBLE" in _compatibility(
        left, _source("sasa", changed),
    )[1]
    complex_parameters = deepcopy(parameters)
    complex_parameters.update({
        "context": "complex", "observable_type": "complex_context_sasa",
        "surface_selection": "SASA_Surface", "output_selection": "Ligand_A",
        "sasa_spatial_definition": {
            "status": "VALID", "trajectory_role": "SASAAnalysisTrajectory",
            "assembly_policy": {"policy": "multi_component_bound_complex"},
        },
    })
    complex_parameters["surface_definition"] = {
        "status": "VALID", "surface_group": "SASA_Surface",
        "surface_components": {"Protein": 1, "Ligand_A": 2},
    }
    complex_parameters["metric_pbc_policy"]["trajectory_role"] = "SASAAnalysisTrajectory"
    assert "SASA_COMPARISON_INCOMPATIBLE" in _compatibility(
        left, _source("sasa", complex_parameters),
    )[1]


def test_v10_planned_digest_binds_assembly_image_and_complex_identity(tmp_path: Path) -> None:
    index = _index(tmp_path / "index.ndx", secondary=False)
    features = {"features": {"gromacs_version": "2026.2", "boolean_options": {
        "sasa": {"pbc": {"toggle_supported": True, "default": True, "positive_flag": "-pbc"}},
    }}}
    base = planned_metric_definitions(
        ["sasa", "rmsd", "rmsf"], index=index, ligand_groups=["Ligand_A"],
        capabilities=features, contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    changed_assembly = deepcopy(base)
    changed_assembly["sasa_spatial_definition"]["assembly_policy"]["policy"] = "multi_component_bound_complex"
    changed_image = deepcopy(base)
    changed_image["ligand_image_definition"]["mapping_policy"] = "nearest_each_frame_pocket_tether"
    changed_selection = deepcopy(base)
    changed_selection["selection_identities"]["Complex"]["membership_sha256"] = "f" * 64
    assert len({
        _planned_digest(base), _planned_digest(changed_assembly),
        _planned_digest(changed_image), _planned_digest(changed_selection),
    }) == 4


def test_v10_ligand_pose_comparison_requires_matching_untethered_image_policy() -> None:
    from analysis.periodic_assembly import (
        LIGAND_NEAREST_IMAGE_ASSUMPTION, LIGAND_TEMPORAL_IMAGE_POLICY,
        assess_ligand_temporal_unwrap,
    )

    assessment = assess_ligand_temporal_unwrap([
        {"frame": 0, "components": {"Ligand_A": {}}},
        {"frame": 1, "box_vectors_angstrom": [[10.0, 0, 0], [0, 10.0, 0], [0, 0, 10.0]],
         "components": {"Ligand_A": {
             "raw_relative_displacement_angstrom": [1.0, 0, 0],
             "minimum_image_displacement_angstrom": [1.0, 0, 0],
         }}},
    ], [0.0, 10.0], [])
    left = _source("rmsd", {"ligand_image_definition": {
        "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        "policy": LIGAND_TEMPORAL_IMAGE_POLICY,
        "assumption": LIGAND_NEAREST_IMAGE_ASSUMPTION,
        "temporal_unwrap_assessment": assessment,
        "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
        "continuity_validation": {"status": "VALID", "jump_diagnostics": [{
            "frame": 1, "component": "Ligand_A", "time_ps": 10.0,
            "periodic_image_jump": False,
            "box_vectors_angstrom": [[10.0, 0, 0], [0, 10.0, 0], [0, 0, 10.0]],
            "raw_relative_displacement_angstrom": [1.0, 0, 0],
            "minimum_image_displacement_angstrom": [1.0, 0, 0],
        }]},
        "anchor_components": [{"component_id": "Protein", "role": "receptor_anchor", "atom_indices": [1]}],
        "components": [{"component_id": "Ligand_A", "role": "selected_ligand", "atom_indices": [2]}],
        "image_anchor": "Protein", "mapping_policy": "continuous_minimum_image",
        "pocket_tether": False, "observable": "protein-aligned ligand positional motion",
        "minimum_image_mapping_heuristic": True,
    }})
    right = _source("rmsd", deepcopy(left.provenance["parameters"]))
    assert _compatibility(left, right)[1] is None
    changed = deepcopy(left.provenance["parameters"])
    changed["ligand_image_definition"]["pocket_tether"] = True
    assert "SCIENTIFIC_COMPARISON_INCOMPATIBLE" in _compatibility(
        left, _source("rmsd", changed),
    )[1]


def test_v10_complex_and_molecular_complex_are_not_comparison_aliases() -> None:
    from dataclasses import replace

    left = _source("rmsd", {})
    right = _source("rmsd", {})
    left_provenance = dict(left.provenance)
    right_provenance = dict(right.provenance)
    left_provenance["object_a"] = {"group": "Complex", "selection_identity": {
        "semantic_type": "legacy_complex_primary_ligand", "atom_count": 300,
        "component_roles": [{"role": "receptor", "atom_count": 250},
                            {"role": "primary_ligand", "atom_count": 50}],
        "membership_sha256": "a" * 64,
    }}
    right_provenance["object_a"] = {"group": "Molecular_Complex", "selection_identity": {
        "semantic_type": "molecular_complex", "atom_count": 360,
        "component_roles": [{"role": "receptor", "atom_count": 250},
                            {"role": "selected_ligand", "atom_count": 50},
                            {"role": "configured_cofactor", "atom_count": 60}],
        "membership_sha256": "b" * 64,
    }}
    assert "SCIENTIFIC_COMPARISON_INCOMPATIBLE" in _compatibility(
        replace(left, provenance=left_provenance),
        replace(right, provenance=right_provenance),
    )[1]


def test_v10_same_selection_semantics_allow_dataset_local_membership_hashes() -> None:
    from dataclasses import replace

    left = _source("rmsd", {})
    right = _source("rmsd", {})
    for source, digest in ((left, "a" * 64), (right, "b" * 64)):
        source.provenance["object_a"] = {
            "name": "receptor", "role": "receptor", "group": "Protein",
            "selection_identity": {
                "semantic_type": "receptor_selection", "atom_count": 250,
                "component_roles": [{"role": "receptor", "atom_count": 250}],
                "membership_sha256": digest, "index_path": f"{digest[:4]}.ndx",
                "index_sha256": digest,
            },
        }
    left = replace(left, key=replace(left.key, target="receptor_backbone"))
    right = replace(right, key=replace(right.key, target="receptor_backbone"))
    assert _compatibility(left, right)[1] is None
