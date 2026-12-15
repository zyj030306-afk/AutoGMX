from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from analysis.periodic_assembly import (
    _minimum_image, discover_sasa_spatial_components, resolve_sasa_assembly_policy,
    write_periodic_assembly_trajectory,
)
from analysis.scientific_validation import validate_scientific_evidence
from analysis.trajectory import prepare_v10_spatial_analysis_trajectories
from workflow.system_builder import write_analysis_index


def _source_files(tmp_path: Path, frame_positions, box=30.0, times=None):
    import MDAnalysis as mda

    n_atoms = len(frame_positions[0])
    # Encode molecular units as residues: receptor, optional HEME, ligand.
    # A multi-atom ligand must not rely on same-resname disconnected residues.
    atom_resindex = np.asarray(
        [0, 0, *([1] if n_atoms >= 3 else []), *([2] * max(0, n_atoms - 3))],
        dtype=np.int32,
    )[:n_atoms]
    n_residues = int(atom_resindex.max()) + 1
    universe = mda.Universe.empty(n_atoms, n_residues=n_residues, atom_resindex=atom_resindex, trajectory=True)
    names = ["CA", "CB", "FE", "C1", "C2"][:n_atoms]
    universe.add_TopologyAttr("names", names)
    universe.add_TopologyAttr("resnames", ["ALA", *(["HEM"] if n_residues >= 2 else []), *(["LIG"] if n_residues >= 3 else [])])
    universe.add_TopologyAttr("resids", list(range(1, n_residues + 1)))
    universe.dimensions = [box, box, box, 90.0, 90.0, 90.0]
    gro = tmp_path / "system.gro"
    universe.atoms.write(str(gro))
    xtc = tmp_path / "source.xtc"
    frame_times = list(times or [float(i * 10) for i in range(len(frame_positions))])
    with mda.Writer(str(xtc), n_atoms=n_atoms, precision=6) as writer:
        for coordinates, time_ps in zip(frame_positions, frame_times, strict=True):
            universe.atoms.positions = np.asarray(coordinates, dtype=np.float32)
            universe.trajectory.ts.time = time_ps
            universe.dimensions = [box, box, box, 90.0, 90.0, 90.0]
            writer.write(universe.atoms)
    return gro, xtc


def _spec(name: str, role: str, indices: list[int]) -> dict[str, object]:
    return {
        "component_id": name, "role": role, "atom_indices": indices,
        **({"shared_image_approved": True} if role == "selected_ligand" and len(indices) > 1 else {}),
    }


def test_minimum_image_maps_box_edge_pair_without_changing_internal_geometry() -> None:
    cell = np.diag([30.0, 30.0, 30.0])
    image, shift, ambiguous = _minimum_image(np.array([-28.7, 0.0, 0.0]), cell)
    assert image == pytest.approx([1.3, 0.0, 0.0])
    assert shift.tolist() == [1, 0, 0]
    assert ambiguous is False
    _, _, half_box_tie = _minimum_image(np.array([15.0, 0.0, 0.0]), cell)
    assert half_box_tie is True


def test_sasa_assembly_aligns_protein_heme_and_substrate_images_and_preserves_frames(tmp_path: Path) -> None:
    import MDAnalysis as mda

    frames = [
        [[28.5, 10, 10], [29.5, 10, 10], [0.1, 10, 10], [0.5, 10, 10], [0.7, 10, 10]],
        [[28.6, 10, 10], [29.6, 10, 10], [0.2, 10, 10], [0.6, 10, 10], [0.8, 10, 10]],
    ]
    topology, source = _source_files(tmp_path, frames, box=30.0, times=[10.0, 20.0])
    output = tmp_path / "sasa_analysis.trr"
    result = write_periodic_assembly_trajectory(
        topology, source, output,
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("HEM", "cofactor", [3]), _spec("Ligand_A", "selected_ligand", [4, 5])],
        surface_atom_indices=[1, 2, 3, 4, 5],
        policy="multi_component_bound_complex",
        trajectory_role="SASAAnalysisTrajectory",
    )
    assert result["status"] == "VALID"
    assert result["fitting_applied"] is False
    assert result["time_evidence"]["timestamps_ps"] == pytest.approx([10.0, 20.0])
    assert result["continuity_validation"]["initial_image_assembly_shifts"]["HEM"] == 1
    assert result["continuity_validation"]["periodic_image_jump_frames_corrected"]["HEM"] == 0
    original = mda.Universe(str(topology), str(source))
    assembled = mda.Universe(str(topology), str(output))
    try:
        distances = []
        protein_heme_raw = None
        protein_heme_assembled = None
        for left, right in zip(original.trajectory, assembled.trajectory, strict=True):
            source_internal = np.linalg.norm(left.positions[3] - left.positions[4])
            output_internal = np.linalg.norm(right.positions[3] - right.positions[4])
            distances.append(output_internal - source_internal)
            if left.frame == 0:
                protein_center_raw = left.positions[[0, 1]].mean(axis=0)
                protein_center_assembled = right.positions[[0, 1]].mean(axis=0)
                protein_heme_raw = float(np.linalg.norm(protein_center_raw - left.positions[2]))
                protein_heme_assembled = float(np.linalg.norm(protein_center_assembled - right.positions[2]))
        assert distances == pytest.approx([0.0, 0.0], abs=1e-5)
        assert protein_heme_raw > 20.0
        assert protein_heme_assembled < 2.0
        radius_angstrom = 3.4
        split_surface_area = 8.0 * np.pi * radius_angstrom**2
        separation = float(protein_heme_assembled)
        cap_height = radius_angstrom - separation / 2.0
        assembled_surface_area = split_surface_area - 4.0 * np.pi * radius_angstrom * cap_height
        assert assembled_surface_area < split_surface_area
    finally:
        original.trajectory.close()
        assembled.trajectory.close()


def test_sasa_assembly_maps_all_selected_ligands_with_the_same_anchor(tmp_path: Path) -> None:
    import MDAnalysis as mda

    frames = [[
        [28.5, 10, 10], [29.5, 10, 10], [0.1, 10, 10],
        [0.5, 10, 10], [1.0, 10, 10],
    ], [
        [28.6, 10, 10], [29.6, 10, 10], [0.2, 10, 10],
        [0.6, 10, 10], [1.1, 10, 10],
    ]]
    topology, source = _source_files(tmp_path, frames, box=30.0, times=[0.0, 10.0])
    output = tmp_path / "sasa_multi.trr"
    components = [
        _spec("HEM", "cofactor", [3]),
        _spec("Ligand_A", "selected_ligand", [4]),
        _spec("Ligand_B", "selected_ligand", [5]),
    ]
    result = write_periodic_assembly_trajectory(
        topology, source, output,
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=components, surface_atom_indices=[1, 2, 3, 4, 5],
        policy="multi_component_bound_complex", trajectory_role="SASAAnalysisTrajectory",
    )
    assert result["status"] == "VALID"
    assert {name for name, count in result["continuity_validation"]["initial_image_assembly_shifts"].items() if count} == {
        "HEM", "Ligand_A", "Ligand_B",
    }
    assembled = mda.Universe(str(topology), str(output))
    try:
        for frame in assembled.trajectory:
            receptor_center = assembled.atoms[[0, 1]].positions.mean(axis=0)
            ligand_a_delta = assembled.atoms[3].position[0] - receptor_center[0]
            ligand_b_delta = assembled.atoms[4].position[0] - receptor_center[0]
            assert 0.0 < ligand_a_delta < 3.0
            assert ligand_a_delta < ligand_b_delta < 3.0
    finally:
        assembled.trajectory.close()


def test_receptor_relative_unwrap_retains_true_motion_and_dissociation(tmp_path: Path) -> None:
    import MDAnalysis as mda

    frames = [
        [[8.9, 5, 5], [9.1, 5, 5], [9.4, 5, 5], [9.6, 5, 5]],
        [[8.9, 5, 5], [9.1, 5, 5], [0.4, 5, 5], [0.6, 5, 5]],
        [[8.9, 5, 5], [9.1, 5, 5], [4.4, 5, 5], [4.6, 5, 5]],
    ]
    topology, source = _source_files(tmp_path, frames, box=10.0)
    output = tmp_path / "relative.trr"
    result = write_periodic_assembly_trajectory(
        topology, source, output,
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("Ligand_A", "selected_ligand", [3, 4])],
        surface_atom_indices=[1, 2, 3, 4],
        policy="receptor_relative_ligand",
        trajectory_role="ReceptorRelativeLigandTrajectory",
    )
    assert result["status"] == "VALID"
    ligand_jump = next(
        item for item in result["continuity_validation"]["jump_diagnostics"]
        if item["component"] == "Ligand_A" and item["periodic_image_jump"]
    )
    assert np.linalg.norm(ligand_jump["raw_relative_displacement_angstrom"]) > np.linalg.norm(
        ligand_jump["minimum_image_displacement_angstrom"]
    )
    image_validation = validate_scientific_evidence("ligand_periodic_image", {
        "analysis": "rmsf", "parameters": {
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "trajectory_sha256": result["sha256"],
            "trajectory_parent_role": "geometry",
            "trajectory_parent_sha256": result["parent_sha256"],
            "ligand_image_definition": result,
        },
    })
    assert image_validation.status.value == "SUCCESS"
    assembled = mda.Universe(str(topology), str(output))
    try:
        relative = []
        for ts in assembled.trajectory:
            receptor_center = assembled.atoms[[0, 1]].positions.mean(axis=0)
            ligand_center = assembled.atoms[[2, 3]].positions.mean(axis=0)
            relative.append(float(ligand_center[0] - receptor_center[0]))
        assert relative == pytest.approx([0.5, 1.5, 5.5], abs=1e-4)
        assert relative[-1] > relative[1]  # dissociation remains real displacement
    finally:
        assembled.trajectory.close()


def test_half_box_mapping_tie_fails_closed(tmp_path: Path) -> None:
    frames = [[[1.0, 1, 1], [1.0, 1, 1], [5.95, 1, 1], [6.05, 1, 1]]]
    topology, source = _source_files(tmp_path, frames, box=10.0, times=[0.0])
    result = write_periodic_assembly_trajectory(
        topology, source, tmp_path / "ambiguous.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("Ligand_A", "selected_ligand", [3, 4])],
        surface_atom_indices=[1, 2, 3, 4],
        policy="receptor_relative_ligand",
        trajectory_role="ReceptorRelativeLigandTrajectory",
    )
    assert result["status"] == "INVALID"
    assert result["continuity_validation"]["status"] == "INSUFFICIENT_DATA"
    assert result["code"] == "PERIODIC_IMAGE_MAPPING_AMBIGUOUS"


def test_sasa_policy_supports_bound_complexes_and_blocks_ambiguous_systems() -> None:
    assert resolve_sasa_assembly_policy(
        system_type="protein-only", component_count=1,
    )["policy"] == "single_bound_complex"
    assert resolve_sasa_assembly_policy(
        system_type="protein-ligand", component_count=2,
    )["policy"] == "single_bound_complex"
    assert resolve_sasa_assembly_policy(
        system_type="metalloenzyme", component_count=3,
    )["policy"] == "multi_component_bound_complex"
    for system_type, requested in (
        ("membrane-protein", None), ("protein-ligand", "independent_solutes"),
        ("protein-only", "independent_solutes"),
    ):
        result = resolve_sasa_assembly_policy(
            system_type=system_type, component_count=2, requested=requested,
        )
        assert result["status"] == "UNSUPPORTED"
        assert result["code"] == "SASA_ASSEMBLY_POLICY_UNSUPPORTED"


def test_sasa_component_discovery_partitions_surface_by_receptor_heme_ligand(tmp_path: Path) -> None:
    topology, _source = _source_files(tmp_path, [
        [[1, 1, 1], [1.1, 1, 1], [1.2, 1, 1], [1.3, 1, 1], [1.4, 1, 1]],
    ], box=10.0, times=[0.0])
    index = tmp_path / "index.ndx"
    write_analysis_index(
        topology, index,
        extra_residue_groups={"Ligand_A": ["LIG"]},
        extra_atom_groups={"SASA_Bound_Components": [3]},
        complex_ligand_residue_names=["LIG"],
        allow_empty_solvent=True,
    )
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "VALID"
    assert definition["surface_atom_count"] == 5
    assert definition["anchor_components"][0]["component_id"] == "Receptor"
    assert {item["component_id"] for item in definition["components"]} == {"HEM", "Ligand_A"}


def test_sasa_component_discovery_fails_closed_on_unassigned_surface_atoms(tmp_path: Path) -> None:
    topology, _source = _source_files(tmp_path, [
        [[1, 1, 1], [1.1, 1, 1], [1.2, 1, 1], [1.3, 1, 1], [1.4, 1, 1]],
    ], box=10.0, times=[0.0])
    index = tmp_path / "index.ndx"
    write_analysis_index(
        topology, index,
        extra_residue_groups={"Ligand_A": ["LIG"]},
        extra_atom_groups={"SASA_Bound_Components": [3]},
        complex_ligand_residue_names=["LIG"],
        allow_empty_solvent=True,
    )
    text = index.read_text(encoding="ascii")
    text += "[ SASA_Surface ]\n6\n"
    index.write_text(text, encoding="ascii")
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "UNSUPPORTED"
    assert definition["code"] == "SASA_ASSEMBLY_POLICY_UNSUPPORTED"
    assert definition["unassigned_surface_atoms"]


def test_v10_preparation_exposes_assembled_sasa_and_receptor_relative_roles(tmp_path: Path) -> None:
    import shutil
    import MDAnalysis as mda
    from workflow.system_builder import read_index_groups

    frames = [
        [[28.5, 10, 10], [29.5, 10, 10], [0.1, 10, 10], [0.2, 10, 10], [0.5, 10, 10]],
        [[28.6, 10, 10], [29.6, 10, 10], [0.2, 10, 10], [0.3, 10, 10], [0.6, 10, 10]],
    ]
    topology, geometry = _source_files(tmp_path, frames, box=30.0, times=[0.0, 10.0])
    coordinates = tmp_path / "coordinates.gro"
    shutil.copy2(topology, coordinates)
    index = tmp_path / "index.ndx"
    write_analysis_index(
        coordinates, index, extra_residue_groups={"Ligand_A": ["LIG"]},
        extra_atom_groups={"SASA_Bound_Components": [3]},
        complex_ligand_residue_names=["LIG"], allow_empty_solvent=True,
    )
    groups = read_index_groups(index)

    class FitRunner:
        calls: list[list[str]] = []

        def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), **_kwargs):
            argv = [str(item) for item in command]
            self.calls.append(argv)
            source = Path(argv[argv.index("-f") + 1])
            output = Path(argv[argv.index("-o") + 1])
            source_universe = mda.Universe(str(coordinates), str(source))
            try:
                with mda.Writer(str(output), n_atoms=source_universe.atoms.n_atoms, precision=6) as writer:
                    for timestep in source_universe.trajectory:
                        writer.write(source_universe.atoms)
            finally:
                source_universe.trajectory.close()

    runner = FitRunner()
    result = prepare_v10_spatial_analysis_trajectories(
        "gmx", coordinates, geometry, coordinates, index, tmp_path / "derived",
        groups, runner, system_type="metalloenzyme", prepare_sasa=True,
        prepare_ligand_pose=True,
    )
    assert result["sasa_spatial_definition"]["status"] == "VALID"
    assert result["sasa_spatial_definition"]["trajectory_role"] == "SASAAnalysisTrajectory"
    assert result["sasa_spatial_definition"]["fitting_applied"] is False
    assert result["ligand_image_definition"]["status"] == "VALID"
    assert result["ligand_image_definition"]["pocket_tether"] is False
    assert (
        result["trajectory_roles"]["ReceptorRelativeLigandTrajectory"]["parent_sha256"]
        == result["trajectory_roles"]["ReceptorRelativeLigandTrajectory"]["source_sha256"]
    )
    assert len(runner.calls) == 1 and "-fit" in runner.calls[0]


def test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories(tmp_path: Path) -> None:
    import shutil
    import MDAnalysis as mda
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from workflow.system_builder import read_index_groups, write_analysis_index

    frames = [
        [[28.5, 10, 10], [29.5, 10, 10], [0.1, 10, 10], [0.2, 10, 10], [0.5, 10, 10]],
        [[28.6, 10, 10], [29.6, 10, 10], [0.2, 10, 10], [0.3, 10, 10], [0.6, 10, 10]],
    ]
    topology, geometry = _source_files(tmp_path, frames, box=30.0, times=[0.0, 10.0])
    coordinates = tmp_path / "coordinates.gro"
    shutil.copy2(topology, coordinates)
    index = tmp_path / "index.ndx"
    write_analysis_index(
        coordinates, index, extra_residue_groups={"Ligand_A": ["LIG"]},
        extra_atom_groups={"SASA_Bound_Components": [3]},
        complex_ligand_residue_names=["LIG"], allow_empty_solvent=True,
    )
    groups = read_index_groups(index)

    class Runner:
        def __init__(self):
            self.calls: list[list[str]] = []

        def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), **_kwargs):
            argv = [str(item) for item in command]
            self.calls.append(argv)
            for item in expected_outputs:
                path = Path(item)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('@ xaxis label "Time (ps)"\n0 0.1\n10 0.2\n', encoding="ascii")
            return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    fit_runner = type("FitRunner", (), {
        "calls": [],
        "run": lambda self, command, **kwargs: _write_xtc_from_source(
            self, command, kwargs, coordinates, mda,
        ),
    })()
    spatial = prepare_v10_spatial_analysis_trajectories(
        "gmx", coordinates, geometry, coordinates, index, tmp_path / "derived",
        groups, fit_runner, system_type="metalloenzyme", prepare_sasa=True,
        prepare_ligand_pose=True,
    )
    from analysis.sasa_surface import audit_sasa_surface
    surface_check = audit_sasa_surface(index, required_ligand_groups=("Ligand_A",))
    assert spatial["sasa_spatial_definition"]["membership_sha256"] == surface_check["surface_membership_sha256"]
    from analysis.scientific_validation import validate_scientific_evidence
    direct_spatial_validation = validate_scientific_evidence("sasa_geometry", {
        "analysis": "sasa",
        "trajectory_policy": {
            "metric_trajectory_role": "SASAAnalysisTrajectory",
            "metric_trajectory_path": spatial["sasa_spatial_definition"]["path"],
            "metric_trajectory_sha256": spatial["sasa_spatial_definition"]["sha256"],
        },
        "parameters": {
            "trajectory_role": "SASAAnalysisTrajectory",
            "sasa_spatial_definition": spatial["sasa_spatial_definition"],
            "surface_definition": surface_check,
            "trajectory_parent_sha256": spatial["sasa_spatial_definition"]["parent_sha256"],
            "trajectory_path": spatial["sasa_spatial_definition"]["path"],
            "trajectory_sha256": spatial["sasa_spatial_definition"]["sha256"],
            "actual_command": {"argv": [
                "gmx", "sasa", "-f", spatial["sasa_spatial_definition"]["path"],
            ]},
        },
    })
    assert direct_spatial_validation.status.value == "SUCCESS", direct_spatial_validation.to_dict()
    role_evidence = dict(spatial["trajectory_roles"])
    import hashlib
    geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
    role_evidence["geometry"] = {"role": "geometry", "path": str(geometry), "sha256": geometry_hash}
    role_evidence["aligned"] = {"role": "aligned", "path": str(geometry), "sha256": "b" * 64,
                                 "parent_sha256": geometry_hash}
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "rmsd": True, "rmsf": True, "sasa": True,
        "rmsd_reference_mode": "tpr",
        "geometry_analysis_trajectory": str(geometry),
        "geometry_reference_structure": str(coordinates),
        "analysis_reference_structure": str(coordinates),
        "sasa_analysis_trajectory": str(spatial["sasa_analysis_trajectory"]),
        "receptor_relative_ligand_trajectory": str(spatial["receptor_relative_ligand_trajectory"]),
        "sasa_spatial_definition": spatial["sasa_spatial_definition"],
        "ligand_image_definition": spatial["ligand_image_definition"],
        "trajectory_role_evidence": role_evidence,
        "trajectory_preprocessed_time_range": True,
        "gromacs_analysis_features": {"gromacs_version": "2026.2", "boolean_options": {
            "sasa": {
                "pbc": {"toggle_supported": True, "default": True, "positive_flag": "-pbc", "negative_flag": "-nopbc"},
                "rmpbc": {"toggle_supported": True, "default": True, "positive_flag": "-rmpbc", "negative_flag": "-normpbc"},
            },
        }},
    })
    runner = Runner()
    standard = run_standard_analyses(
        "gmx", coordinates, geometry, None, index, tmp_path / "analysis", groups, options, runner,
    )
    sasa_outcomes = [item for item in standard["analysis_outcomes"] if item.get("analysis") == "sasa"]
    assert any(len(call) > 1 and call[1] == "sasa" for call in runner.calls), [
        {
            "id": item["id"], "status": item["status"], "reason": item.get("reason"),
            "spatial_hash": (item.get("provenance") or {}).get("parameters", {}).get("sasa_spatial_definition", {}).get("membership_sha256"),
            "surface_hash": (item.get("provenance") or {}).get("parameters", {}).get("surface_definition", {}).get("surface_membership_sha256"),
            "validation": (item.get("provenance") or {}).get("scientific_validation"),
        }
        for item in sasa_outcomes
    ]
    sasa = next(call for call in runner.calls if len(call) > 1 and call[1] == "sasa")
    sasa_output_groups = [
        call[call.index("-output") + 1]
        for call in runner.calls if len(call) > 1 and call[1] == "sasa"
    ]
    assert sasa_output_groups[0] == 'group "Molecular_Complex"'
    assert sasa_output_groups[1] == 'group "Protein"'
    assert sasa_output_groups.count('group "Ligand_A"') >= 1
    ligand_rmsd = next(
        call for call in runner.calls if len(call) > 1 and call[1] == "rms"
        and "_after_protein_fit.xvg" in " ".join(call)
    )
    ligand_rmsf = next(
        call for call in runner.calls if len(call) > 1 and call[1] == "rmsf"
        and "_positional_atoms.xvg" in " ".join(call)
    )
    assert sasa[sasa.index("-f") + 1] == str(spatial["sasa_analysis_trajectory"])
    assert ligand_rmsd[ligand_rmsd.index("-f") + 1] == str(spatial["receptor_relative_ligand_trajectory"])
    assert ligand_rmsf[ligand_rmsf.index("-f") + 1] == str(spatial["receptor_relative_ligand_trajectory"])
    sasa_trace = next(trace for trace in standard["provenance"].values() if trace.get("analysis") == "sasa")
    assert sasa_trace["parameters"]["sasa_spatial_definition"]["status"] == "VALID"
    assert all(trace.get("parameters", {}).get("trajectory_role") != "aligned"
               for trace in standard["provenance"].values()
               if trace.get("analysis") == "sasa")
    invalid_options = dict(options)
    invalid_options["rmsd"] = False
    invalid_options["rmsf"] = False
    invalid_options["sasa_spatial_definition"] = {
        **spatial["sasa_spatial_definition"], "status": "INVALID",
        "code": "SASA_SURFACE_PBC_SPLIT",
    }
    invalid_runner = Runner()
    invalid_result = run_standard_analyses(
        "gmx", coordinates, geometry, None, index,
        tmp_path / "invalid-analysis", groups, invalid_options, invalid_runner,
    )
    invalid_sasa = [item for item in invalid_result["analysis_outcomes"] if item.get("analysis") == "sasa"]
    complex_sasa = [item for item in invalid_sasa if item.get("observable_type") == "complex_context_sasa"]
    isolated_sasa = [item for item in invalid_sasa if item.get("observable_type") == "isolated_ligand_sasa"]
    assert complex_sasa and all(item["status"] == "invalid" for item in complex_sasa)
    assert all(item["scientific_validation"]["code"] == "SASA_SURFACE_PBC_SPLIT" for item in complex_sasa)
    assert isolated_sasa and all(item["status"] == "produced" for item in isolated_sasa)
    assert len([call for call in invalid_runner.calls if len(call) > 1 and call[1] == "sasa"]) == len(isolated_sasa)


def _write_xtc_from_source(self, command, kwargs, coordinates: Path, mda) -> None:
    argv = [str(item) for item in command]
    self.calls.append(argv)
    source = Path(argv[argv.index("-f") + 1])
    output = Path(argv[argv.index("-o") + 1])
    source_universe = mda.Universe(str(coordinates), str(source))
    try:
        with mda.Writer(str(output), n_atoms=source_universe.atoms.n_atoms, precision=6) as writer:
            for timestep in source_universe.trajectory:
                writer.write(source_universe.atoms)
    finally:
        source_universe.trajectory.close()


def test_geometry_and_ligand_image_validators_fail_closed() -> None:
    from analysis.periodic_assembly import (
        LIGAND_NEAREST_IMAGE_ASSUMPTION, LIGAND_TEMPORAL_IMAGE_POLICY,
        assess_ligand_temporal_unwrap,
    )
    sasa = validate_scientific_evidence("sasa_geometry", {
        "parameters": {"sasa_spatial_definition": {
            "status": "INVALID", "code": "SASA_SURFACE_PBC_SPLIT",
            "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
        }},
    })
    assert sasa.status.value == "INVALID"
    assert sasa.code == "SASA_SURFACE_PBC_SPLIT"

    full_sasa = validate_scientific_evidence("sasa", {"parameters": {
        "trajectory_role": "SASAAnalysisTrajectory", "minimum_image_pbc": True,
        "metric_pbc_policy": {
            "trajectory_role": "SASAAnalysisTrajectory", "measurement_pbc_policy": "enabled",
            "minimum_image_policy": "enabled", "actual_flags": ["-pbc"],
        },
        "surface_selection": "SASA_Surface", "output_selection": "Ligand_A",
        "surface_definition": {
            "status": "VALID", "surface_group": "SASA_Surface",
            "surface_atoms": [1, 2], "surface_atom_count": 2,
            "surface_components": {"Protein": 1, "Ligand_A": 1},
            "required_ligand_groups": ["Ligand_A"],
            "required_cofactor_groups": [], "bulk_solvent_overlap_atoms": [],
        },
        "sasa_spatial_definition": {
            "status": "INVALID", "code": "SASA_SURFACE_PBC_SPLIT",
            "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
        },
        "output_atom_indices": [2], "probe_radius_nm": 0.14, "ndots": 96,
        "actual_command": {"argv": [
            "gmx", "sasa", "-surface", 'group "SASA_Surface"',
            "-output", 'group "Ligand_A"', "-probe", "0.14", "-ndots", "96", "-pbc",
        ]},
    }})
    assert full_sasa.status.value == "INVALID"
    assert full_sasa.code == "SASA_SURFACE_PBC_SPLIT"

    valid_definition = {
        "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        "policy": LIGAND_TEMPORAL_IMAGE_POLICY,
        "assumption": LIGAND_NEAREST_IMAGE_ASSUMPTION,
        "temporal_unwrap_assessment": assess_ligand_temporal_unwrap([
            {"frame": 0, "components": {"Ligand_A": {}}},
            {"frame": 1, "box_vectors_angstrom": [[10.0, 0, 0], [0, 10.0, 0], [0, 0, 10.0]],
             "components": {"Ligand_A": {
                 "raw_relative_displacement_angstrom": [1.0, 0, 0],
                 "minimum_image_displacement_angstrom": [1.0, 0, 0],
             }}},
        ], [0.0, 10.0], []),
        "image_anchor": "Protein", "mapping_policy": "minimum_image_unwrap",
        "pocket_tether": False, "sha256": "a" * 64, "path": "relative.xtc",
        "parent_role": "geometry", "parent_sha256": "g" * 64,
        "continuity_validation": {"status": "VALID", "jump_diagnostics": [{
            "frame": 1, "time_ps": 10.0, "component": "Ligand_A", "periodic_image_jump": False,
            "box_vectors_angstrom": [[10.0, 0, 0], [0, 10.0, 0], [0, 0, 10.0]],
            "raw_relative_displacement_angstrom": [1.0, 0, 0],
            "minimum_image_displacement_angstrom": [1.0, 0, 0],
        }]},
        "anchor_components": [{"component_id": "Protein", "role": "receptor_anchor", "atom_indices": [1]}],
        "components": [{"component_id": "Ligand_A", "role": "selected_ligand", "atom_indices": [2]}],
        "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
    }
    result = validate_scientific_evidence("ligand_periodic_image", {
        "analysis": "rmsf", "parameters": {
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "trajectory_sha256": "a" * 64,
            "trajectory_parent_role": "geometry", "trajectory_parent_sha256": "g" * 64,
            "ligand_image_definition": valid_definition,
        },
    })
    assert result.status.value == "SUCCESS"
    invalid = {**valid_definition, "pocket_tether": True}
    result = validate_scientific_evidence("ligand_periodic_image", {
        "analysis": "rmsf", "parameters": {
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "trajectory_sha256": "a" * 64,
            "trajectory_parent_role": "geometry", "trajectory_parent_sha256": "g" * 64,
            "ligand_image_definition": invalid,
        },
    })
    assert result.status.value == "INVALID"
    assert result.code == "LIGAND_POSITIONAL_RMSF_PBC_INVALID"
