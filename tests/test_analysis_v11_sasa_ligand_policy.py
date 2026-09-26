"""V11 contracts for distinct SASA and receptor-relative ligand PBC policies.

These are deliberately small synthetic MDAnalysis fixtures.  They exercise the
scientific contract at the boundary; they are not a substitute for GROMACS
runtime validation.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from analysis.periodic_assembly import (
    LIGAND_TEMPORAL_IMAGE_POLICY,
    SASA_IMAGE_POLICY,
    discover_sasa_spatial_components,
)
from analysis.trajectory import multichain_geometry_anchor_evidence
from analysis.scientific_validation import validate_scientific_evidence


def _isolated_fixture(tmp_path: Path, *, split: bool = False):
    import MDAnalysis as mda

    universe = mda.Universe.empty(
        4, n_residues=2, atom_resindex=np.asarray([0, 0, 1, 1]), trajectory=True,
    )
    universe.add_TopologyAttr("names", ["CA", "CB", "C1", "C2"])
    universe.add_TopologyAttr("resnames", ["ALA", "LIG"])
    universe.add_TopologyAttr("resids", [1, 2])
    universe.dimensions = [10.0, 10.0, 10.0, 90.0, 90.0, 90.0]
    topology = tmp_path / "isolated.gro"
    universe.atoms.positions = np.asarray(
        [[1.0, 1.0, 1.0], [1.8, 1.0, 1.0], [3.0, 1.0, 1.0], [9.8 if split else 3.4, 1.0, 1.0]],
        dtype=np.float32,
    )
    universe.atoms.write(str(topology))
    geometry = tmp_path / "geometry.xtc"
    with mda.Writer(str(geometry), n_atoms=4, precision=6) as writer:
        writer.write(universe.atoms)
    index = _write_index(tmp_path / "isolated.ndx", {
        "System": [1, 2, 3, 4], "Protein": [1, 2], "Receptor": [1, 2],
        "Molecular_Complex": [1, 2, 3, 4], "SASA_Surface": [1, 2, 3, 4],
        "Ligand_A": [3, 4],
    })
    return topology, geometry, index


class _SASARunner:
    def __init__(self):
        self.calls: list[list[str]] = []

    def run(self, command, *, expected_outputs=(), **_kwargs):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        for output in expected_outputs:
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_text('@ xaxis label "Time (ps)"\n0 1.0\n', encoding="ascii")
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()


def test_isolated_ligand_sasa_is_independent_of_invalid_complex_assembly(tmp_path: Path):
    from copy import deepcopy
    from analysis.comparison import (
        MetricSeriesKey, NumericSeries, SeriesSource, _compatibility,
        _sasa_scientific_identity,
    )
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from workflow.system_builder import read_index_groups
    import hashlib

    topology, geometry, index = _isolated_fixture(tmp_path)
    options = {name: False for name in ALL_ANALYSES}
    geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
    options.update({
        "sasa": True,
        "geometry_analysis_trajectory": str(geometry),
        "geometry_reference_structure": str(topology),
        "sasa_spatial_definition": {
            "status": "INVALID", "code": "SASA_SURFACE_PBC_SPLIT",
            "trajectory_role": "SASAAnalysisTrajectory",
        },
        "trajectory_role_evidence": {
            "geometry": {"role": "geometry", "path": str(geometry), "sha256": geometry_hash},
        },
        "trajectory_preprocessed_time_range": True,
        "gromacs_analysis_features": {"gromacs_version": "2026.2", "boolean_options": {
            "sasa": {"pbc": {"toggle_supported": True, "default": True,
                                "positive_flag": "-pbc", "negative_flag": "-nopbc"}},
        }},
    })
    runner = _SASARunner()
    result = run_standard_analyses(
        "gmx", topology, geometry, None, index, tmp_path / "analysis",
        read_index_groups(index), options, runner,
    )
    outcomes = {item["target"]: item for item in result["analysis_outcomes"] if item["analysis"] == "sasa"}
    assert outcomes["molecular_complex"]["status"] == "invalid"
    assert outcomes["ligand_a_isolated"]["status"] == "produced"
    assert result["sasa_observable_statuses"]["ComplexContextSASAStatus"] == "INVALID"
    assert result["sasa_observable_statuses"]["IsolatedLigandSASAStatus"] == "VALID"
    assert len(runner.calls) == 1
    command = runner.calls[0]
    assert command[command.index("-f") + 1] == str(geometry)
    assert command[command.index("-surface") + 1] == 'group "Ligand_A"'
    assert command[command.index("-output") + 1] == 'group "Ligand_A"'
    trace = outcomes["ligand_a_isolated"]["provenance"]
    assert trace["parameters"]["observable_type"] == "isolated_ligand_sasa"
    assert trace["parameters"]["trajectory_role"] == "geometry"
    assert "receptor-anchored" not in trace["reference"].casefold()
    assert trace["parameters"]["observable_definition_digest"] != outcomes["molecular_complex"]["provenance"]["parameters"]["observable_definition_digest"]
    assert trace["parameters"]["surface_definition"]["surface_atom_count"] == 2
    assert trace["parameters"]["surface_definition"]["surface_components"] == {"Ligand_A": 2}
    trust = validate_scientific_evidence("sasa", trace)
    assert trust.status.value == "SUCCESS", trust.to_dict()

    def source(name: str, provenance: dict[str, object]) -> SeriesSource:
        return SeriesSource(
            key=MetricSeriesKey("sasa", name, None, "nm^2"),
            path=tmp_path / f"{name}.xvg",
            series=NumericSeries((0.0,), (1.0,), "Time (ps)", "nm^2"),
            provenance=provenance,
        )

    isolated_source = source("Ligand_A", trace)
    assert _sasa_scientific_identity(trace) is not None
    assert _compatibility(isolated_source, source("Ligand_A", deepcopy(trace)))[1] is None
    old_whole_trace = deepcopy(trace)
    old_whole_trace["parameters"]["component_whole_definition"]["details"]["definition_version"] = "component-whole-v1"
    assert _compatibility(isolated_source, source("Ligand_A", old_whole_trace))[1] is not None
    complex_trace = outcomes["molecular_complex"]["provenance"]
    assert _sasa_scientific_identity(trace) != _sasa_scientific_identity(complex_trace)
    assert _compatibility(isolated_source, source("Ligand_A", complex_trace))[1] is not None


def test_isolated_split_component_fails_whole_validation_even_with_geometry(tmp_path: Path):
    topology, geometry, index = _isolated_fixture(tmp_path, split=True)
    result = validate_scientific_evidence("component_whole", {
        "parameters": {
            "selection": "Ligand_A", "index_path": str(index),
            "topology_path": str(topology), "trajectory_path": str(geometry),
            "atom_indices": [3, 4], "trajectory_role": "geometry",
        },
    })
    assert result.status.value == "INVALID"
    assert result.code == "COMPONENT_NOT_WHOLE"


def test_isolated_observable_digest_does_not_depend_on_complex_assembly_policy(tmp_path: Path):
    from analysis.plan import planned_metric_definitions

    _topology, _geometry, index = _isolated_fixture(tmp_path)
    common = dict(
        selected_analyses=["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities={"features": {}}, contact_cutoff_nm=0.45,
        contact_atom_basis="heavy-atom",
    )
    single = planned_metric_definitions(**common, sasa_assembly_policy="single_bound_complex")
    multi = planned_metric_definitions(**common, sasa_assembly_policy="multi_component_bound_complex")
    assert single["sasa_observable_definition_digests"]["complex_context"] != multi["sasa_observable_definition_digests"]["complex_context"]
    assert single["sasa_observable_definition_digests"]["isolated_ligands"] == multi["sasa_observable_definition_digests"]["isolated_ligands"]


def test_final_fix_policy_versions_change_only_affected_planned_identities(tmp_path: Path, monkeypatch):
    import analysis.periodic_assembly as policies
    from analysis.plan import planned_metric_definitions
    from analysis.provenance import digest_json

    _topology, _geometry, index = _isolated_fixture(tmp_path)
    common = dict(
        index=index, ligand_groups=["Ligand_A"], capabilities={"features": {}},
        contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    sasa = planned_metric_definitions(selected_analyses=["sasa"], **common)
    ligand = planned_metric_definitions(selected_analyses=["rmsd"], **common)
    receptor = planned_metric_definitions(selected_analyses=["rmsd"], **{**common, "ligand_groups": []})
    monkeypatch.setattr(policies, "SASA_CONTACT_VALIDATION_POLICY", "old-center-check")
    old_contact = planned_metric_definitions(selected_analyses=["sasa"], **common)
    assert sasa["sasa_observable_definition_digests"]["complex_context"] != old_contact["sasa_observable_definition_digests"]["complex_context"]
    assert sasa["sasa_observable_definition_digests"]["isolated_ligands"] == old_contact["sasa_observable_definition_digests"]["isolated_ligands"]
    monkeypatch.setattr(policies, "COMPONENT_WHOLE_POLICY_VERSION", "component-whole-v1")
    old_whole = planned_metric_definitions(selected_analyses=["sasa"], **common)
    assert old_whole["sasa_observable_definition_digests"]["isolated_ligands"] != old_contact["sasa_observable_definition_digests"]["isolated_ligands"]
    assert old_whole["sasa_observable_definition_digests"]["complex_context"] == old_contact["sasa_observable_definition_digests"]["complex_context"]
    sasa_before_anchor_change = old_whole["sasa_observable_definition_digests"]
    monkeypatch.setattr(policies, "MULTICHAIN_ANCHOR_POLICY_VERSION", "old-optional-proof")
    old_anchor = planned_metric_definitions(selected_analyses=["rmsd"], **common)
    assert sasa_before_anchor_change == planned_metric_definitions(selected_analyses=["sasa"], **common)["sasa_observable_definition_digests"]
    assert digest_json(ligand["ligand_image_definition"]) != digest_json(old_anchor["ligand_image_definition"])
    assert ligand["ligand_image_definition"]["anchor_validation_policy"]["policy_version"] == "multichain-geometry-cluster-spatial-v3"
    assert ligand["ligand_positional_observable_definition_digests"]["ligand_pose_rmsd"] != old_anchor["ligand_positional_observable_definition_digests"]["ligand_pose_rmsd"]
    before_rmsf = planned_metric_definitions(selected_analyses=["rmsf"], **common)
    monkeypatch.setattr(policies, "MULTICHAIN_ANCHOR_POLICY_VERSION", "multichain-geometry-cluster-spatial-v3")
    after_rmsf = planned_metric_definitions(selected_analyses=["rmsf"], **common)
    assert before_rmsf["ligand_positional_observable_definition_digests"]["ligand_positional_rmsf"] != after_rmsf["ligand_positional_observable_definition_digests"]["ligand_positional_rmsf"]
    assert receptor == planned_metric_definitions(selected_analyses=["rmsd"], **{**common, "ligand_groups": []})


def test_complex_sasa_rejects_command_trajectory_different_from_spatial_evidence(tmp_path: Path):
    import hashlib
    import shutil
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    topology, source = _sasa_fixture(tmp_path)
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "assembled.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("HEM", "cofactor", [3]), _spec("Ligand", "selected_ligand", [4, 5])],
        surface_atom_indices=[1, 2, 3, 4, 5],
    )
    spatial = {**spatial, "membership_sha256": "surface-membership"}
    wrong = tmp_path / "different-name-and-file.trr"
    shutil.copy2(spatial["path"], wrong)
    wrong_hash = hashlib.sha256(wrong.read_bytes()).hexdigest()
    result = validate_scientific_evidence("sasa_geometry", {
        "analysis": "sasa",
        "trajectory_policy": {
            "metric_trajectory_role": "SASAAnalysisTrajectory",
            "metric_trajectory_path": str(wrong),
            "metric_trajectory_sha256": wrong_hash,
        },
        "parameters": {
            "trajectory_role": "SASAAnalysisTrajectory",
            "sasa_spatial_definition": spatial,
            "surface_definition": {
                "status": "VALID",
                "surface_membership_sha256": spatial["membership_sha256"],
            },
            "trajectory_parent_sha256": spatial["parent_sha256"],
            "trajectory_path": str(wrong), "trajectory_sha256": wrong_hash,
            "actual_command": {"argv": ["gmx", "sasa", "-f", str(wrong)]},
        },
    })
    assert result.status.value == "INVALID"
    assert result.code == "SASA_TRAJECTORY_IDENTITY_MISMATCH"


def test_isolated_component_rejects_incomplete_ligand_ndx_membership(tmp_path: Path):
    topology, geometry, _index = _isolated_fixture(tmp_path)
    incomplete = _write_index(tmp_path / "incomplete-ligand.ndx", {"Ligand_A": [3]})
    result = validate_scientific_evidence("component_whole", {
        "parameters": {
            "selection": "Ligand_A", "index_path": str(incomplete),
            "topology_path": str(topology), "trajectory_path": str(geometry),
            "atom_indices": [3], "trajectory_role": "geometry",
        },
    })
    assert result.status.value == "INVALID"
    assert result.code == "COMPONENT_SELECTION_INCOMPLETE"
    assert result.details["missing_one_based_atom_indices"] == [4]


def test_standalone_cache_keeps_isolated_signature_and_reuses_exact_command(tmp_path: Path):
    import sys
    from analysis.standalone import (
        AnalysisInputs, _analysis_cache_signature, _default_standalone_runner,
    )
    from analysis.plan import planned_metric_definitions

    topology, geometry, index = _isolated_fixture(tmp_path)
    common = dict(
        selected_analyses=["sasa"], index=index, ligand_groups=["Ligand_A"],
        capabilities={"features": {}}, contact_cutoff_nm=0.45,
        contact_atom_basis="heavy-atom",
    )
    single = planned_metric_definitions(**common, sasa_assembly_policy="single_bound_complex")
    multi = planned_metric_definitions(**common, sasa_assembly_policy="multi_component_bound_complex")
    inputs = AnalysisInputs(
        topology=topology, trajectory=geometry, coordinates=topology, index=index,
        ligand_resnames=["LIG"], primary_ligand_resname="LIG",
    )
    signature_args = dict(
        start_ns=0.0, end_ns=None, gmx=sys.executable, max_analysis_frames=5000,
        analysis_cpu_threads=0, generate_complex_only=False,
        animation_max_frames=180, animation_fps=20, language="en",
        multimer_mode=False, aggregate_fingerprint=None,
    )
    signature_single, payload_single = _analysis_cache_signature(
        inputs, ["sasa"], metric_definitions=single, **signature_args,
    )
    signature_multi, payload_multi = _analysis_cache_signature(
        inputs, ["sasa"], metric_definitions=multi, **signature_args,
    )
    assert signature_single != signature_multi
    assert payload_single["observable_cache_signatures"]["complex_context_sasa"] != payload_multi["observable_cache_signatures"]["complex_context_sasa"]
    assert payload_single["observable_cache_signatures"]["isolated_ligand_sasa"] == payload_multi["observable_cache_signatures"]["isolated_ligand_sasa"]

    work = tmp_path / "checkpoint-work"
    work.mkdir()
    output = work / "isolated.xvg"
    counter = work / "executions.txt"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; p=Path('executions.txt'); p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); Path('isolated.xvg').write_text('0 1\\n')",
    ]
    first = _default_standalone_runner(tmp_path / "standalone").run(
        command, cwd=work, required_inputs=[geometry], expected_outputs=[output],
    )
    second = _default_standalone_runner(tmp_path / "standalone").run(
        command, cwd=work, required_inputs=[geometry], expected_outputs=[output],
    )
    assert first.returncode == second.returncode == 0
    assert counter.read_text() == "1"
    assert "断点复用" in second.stdout


def _md_fixture(tmp_path: Path, frames: list[list[list[float]]], *, box, times: list[float]):
    """Write a tiny topology plus trajectory, retaining explicit time/box data."""
    import MDAnalysis as mda

    n_atoms = len(frames[0])
    universe = mda.Universe.empty(
        n_atoms, n_residues=n_atoms, atom_resindex=np.arange(n_atoms), trajectory=True,
    )
    universe.add_TopologyAttr("names", ["CA", "CB", "FE", "C1", "C2", "C3"][:n_atoms])
    universe.add_TopologyAttr("resnames", ["ALA", "ALA", "HEM", "LIG", "LIG", "DIS"][:n_atoms])
    universe.add_TopologyAttr("resids", list(range(1, n_atoms + 1)))
    universe.dimensions = np.asarray(box, dtype=np.float32)
    topology = tmp_path / "fixture.gro"
    universe.atoms.write(str(topology))
    source = tmp_path / "fixture.xtc"
    with mda.Writer(str(source), n_atoms=n_atoms, precision=6) as writer:
        for coordinates, time_ps in zip(frames, times, strict=True):
            universe.atoms.positions = np.asarray(coordinates, dtype=np.float32)
            universe.trajectory.ts.time = time_ps
            universe.dimensions = np.asarray(box, dtype=np.float32)
            writer.write(universe.atoms)
    return topology, source


def _write_index(path: Path, groups: dict[str, list[int]]) -> Path:
    lines: list[str] = []
    for name, members in groups.items():
        lines += [f"[ {name} ]", " ".join(str(item) for item in members), ""]
    path.write_text("\n".join(lines), encoding="ascii")
    return path


def _spec(component_id: str, role: str, atom_indices: list[int]) -> dict[str, object]:
    return {
        "component_id": component_id, "role": role, "atom_indices": atom_indices,
        **({"shared_image_approved": True} if role == "selected_ligand" and len(atom_indices) > 1 else {}),
    }


def _sasa_fixture(tmp_path: Path):
    # A 1 -> 5 -> 9 reference path crossing an orthorhombic boundary.
    frames = [
        [[1.0, 1.0, 1.0], [1.8, 1.0, 1.0], [2.0, 1.0, 1.0], [5.0, 1.0, 1.0], [5.4, 1.0, 1.0], [25.0, 25.0, 25.0]],
        [[5.0, 1.0, 1.0], [5.8, 1.0, 1.0], [6.0, 1.0, 1.0], [9.0, 1.0, 1.0], [9.4, 1.0, 1.0], [25.0, 25.0, 25.0]],
        [[9.0, 1.0, 1.0], [9.8, 1.0, 1.0], [10.0, 1.0, 1.0], [-1.0, 1.0, 1.0], [-0.6, 1.0, 1.0], [25.0, 25.0, 25.0]],
    ]
    return _md_fixture(tmp_path, frames, box=[10.0, 10.0, 10.0, 90.0, 90.0, 90.0], times=[0.0, 10.0, 20.0])


def test_v11_policies_have_distinct_scientific_semantics():
    assert SASA_IMAGE_POLICY == "PER_FRAME_NEAREST_IMAGE_ASSEMBLY"
    assert LIGAND_TEMPORAL_IMAGE_POLICY == "TEMPORAL_RECEPTOR_RELATIVE_NEAREST_IMAGE_CONTINUITY"
    assert SASA_IMAGE_POLICY != LIGAND_TEMPORAL_IMAGE_POLICY


def test_sasa_1_5_9_uses_each_frame_nearest_image(tmp_path: Path):
    topology, source = _sasa_fixture(tmp_path)
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    result = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "sasa.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("HEM", "cofactor", [3]), _spec("Ligand", "selected_ligand", [4, 5])],
        surface_atom_indices=[1, 2, 3, 4, 5],
    )
    assert result["frame_reference_positions"] == pytest.approx([1.0, 5.0, -1.0])
    # The anchor sequence alone can pass even if the selected component is
    # left in its raw wrapped image.  Inspect the materialized trajectory and
    # bind the target component's coordinates to the per-frame assembly.
    import MDAnalysis as mda

    assembled = mda.Universe(str(result["path"]))
    ligand_x: list[list[float]] = []
    ligand_spans: list[float] = []
    try:
        for _timestep in assembled.trajectory:
            coordinates = np.asarray(assembled.atoms[[3, 4]].positions, dtype=float)
            ligand_x.append(coordinates[:, 0].tolist())
            ligand_spans.append(float(np.ptp(coordinates[:, 0])))
    finally:
        assembled.trajectory.close()
    assert np.asarray(ligand_x) == pytest.approx(
        np.asarray([[5.0, 5.4], [9.0, 9.4], [9.0, 9.4]]), abs=1e-3,
    )
    assert ligand_spans == pytest.approx([0.4, 0.4, 0.4], abs=1e-3)
    assert np.asarray(result["frame_target_reference_positions"]) == pytest.approx(
        np.asarray([[3.8, 0.0, 0.0], [3.8, 0.0, 0.0], [-0.2, 0.0, 0.0]]), abs=1e-3,
    )


def _tamper_final_component_coordinate(path: str | Path) -> None:
    import os
    import MDAnalysis as mda

    path = Path(path)
    temporary = path.with_name(path.stem + ".tampered" + path.suffix)
    universe = mda.Universe(str(path))
    try:
        final_frame = len(universe.trajectory) - 1
        with mda.Writer(str(temporary), n_atoms=universe.atoms.n_atoms, precision=6) as writer:
            for frame, _timestep in enumerate(universe.trajectory):
                if frame == final_frame:
                    universe.atoms.positions[-1, 0] += 3.0
                writer.write(universe.atoms)
    finally:
        universe.trajectory.close()
    os.replace(temporary, path)


def _evidence_for(result: dict[str, object]) -> dict[str, object]:
    return {"analysis": "sasa", "parameters": {"sasa_assembly": result}}


def test_final_coordinate_tampering_fails_compactness(tmp_path: Path):
    topology, source = _sasa_fixture(tmp_path)
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    result = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "sasa-tampered.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("HEM", "cofactor", [3]), _spec("Ligand", "selected_ligand", [4, 5])],
        surface_atom_indices=[1, 2, 3, 4, 5],
    )
    _tamper_final_component_coordinate(result["path"])
    validation = validate_scientific_evidence("sasa_compactness", _evidence_for(result))
    assert validation.code == "SASA_SURFACE_GEOMETRY_INVALID"


@pytest.mark.parametrize("ligand", [[[13, 0, 0], [14, 0, 0]], [[13.5, 0, 0]]])
def test_compactness_rejects_cog_nearest_but_worse_atom_contact(tmp_path: Path, ligand):
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    frame = [[-14, 0, 0], [7, 0, 0], [7, 0.2, 0], *ligand]
    topology, source = _md_fixture(tmp_path, [frame, frame], box=[30, 30, 30, 90, 90, 90], times=[0, 1])
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "contact-disagreement.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2, 3])],
        components=[_spec("Ligand", "selected_ligand", list(range(4, len(frame) + 1)))],
        surface_atom_indices=list(range(1, len(frame) + 1)),
    )
    assert spatial["status"] == "VALID", spatial
    result = validate_scientific_evidence("sasa_compactness", _evidence_for(spatial))
    assert result.status.value == "INVALID", result.to_dict()
    assert result.code == "SASA_SURFACE_GEOMETRY_INVALID"
    contact = result.details["representative_geometry"]["Ligand"]
    assert contact["chosen_minimum_contact_distance_angstrom"] == pytest.approx(6 if len(ligand) == 2 else 6.5, abs=1e-4)
    assert contact["best_periodic_contact_distance_angstrom"] == pytest.approx(2 if len(ligand) == 2 else 2.5, abs=1e-4)
    assert [-1, 0, 0] in contact["best_lattice_shifts"]
    assert contact["distance_checks"] == 3 * len(ligand)


def test_compactness_contact_finds_combined_multiple_cell_shift(tmp_path: Path):
    from MDAnalysis.lib.mdamath import triclinic_box
    from analysis.periodic_assembly import _minimum_image, write_sasa_assembly_trajectory

    cell = np.asarray([[10, 0, 0], [4.9, 2, 0], [0, 0, 10]], dtype=float)
    delta = np.asarray([0, -3, 0], dtype=float)
    nearest, shift, tie = _minimum_image(delta, cell)
    assert nearest == pytest.approx([-0.2, 1, 0])
    assert shift.tolist() == [-1, 2, 0] and not tie
    assert min(np.linalg.norm(delta + sign * row) for row in cell for sign in (-1, 1)) > np.linalg.norm(delta)
    # COG mapping stays at zero; the atomic contact requires (-1,+2,0).
    frame = [[0, 3, 0], [0, -1.5, 4], [0, -1.5, -4], [0, 0, 0]]
    topology, source = _md_fixture(tmp_path, [frame, frame], box=triclinic_box(*cell), times=[0, 1])
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "skew-contact.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2, 3])],
        components=[_spec("Metal", "cofactor", [4])], surface_atom_indices=[1, 2, 3, 4],
    )
    assert spatial["status"] == "VALID", spatial
    result = validate_scientific_evidence("sasa_compactness", _evidence_for(spatial))
    assert result.status.value == "INVALID", result.to_dict()
    contact = result.details["representative_geometry"]["Metal"]
    assert contact["chosen_minimum_contact_distance_angstrom"] == pytest.approx(3, abs=1e-4)
    assert contact["best_periodic_contact_distance_angstrom"] == pytest.approx(np.linalg.norm(nearest), abs=1e-4)
    assert contact["best_lattice_shifts"] == [[-1, 2, 0]]


def test_compactness_large_component_uses_bounded_atom_contacts(tmp_path: Path):
    import MDAnalysis as mda
    from analysis.periodic_assembly import SASA_CONTACT_VALIDATION_POLICY, write_sasa_assembly_trajectory

    # More than 64 atoms must not silently skip checking an ordinary cofactor.
    universe = mda.Universe.empty(280, n_residues=2, atom_resindex=[0] * 200 + [1] * 80, trajectory=True)
    universe.add_TopologyAttr("names", ["C"] * 280)
    universe.add_TopologyAttr("resnames", ["ALA", "HEM"])
    universe.add_TopologyAttr("resids", [1, 2])
    universe.dimensions = [100, 100, 100, 90, 90, 90]
    universe.atoms.positions = [[0, i * 0.001, 0] for i in range(200)] + [[2, i * 0.001, 0] for i in range(80)]
    topology, source = tmp_path / "large.gro", tmp_path / "large.trr"
    universe.atoms.write(str(topology))
    with mda.Writer(str(source), n_atoms=280) as writer:
        for time in (0, 1):
            universe.trajectory.ts.time = time
            writer.write(universe.atoms)
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "large-assembled.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", list(range(1, 201)))],
        components=[_spec("HEM", "cofactor", list(range(201, 281)))],
        surface_atom_indices=list(range(1, 281)),
    )
    assert spatial["status"] == "VALID", spatial
    assert spatial["compactness_validation_policy"] == SASA_CONTACT_VALIDATION_POLICY
    result = validate_scientific_evidence("sasa_compactness", _evidence_for(spatial))
    assert result.status.value == "SUCCESS", result.to_dict()
    contact = result.details["representative_geometry"]["HEM"]
    assert contact["status"] == "VALID"
    assert contact["atom_count"] == 80
    assert len(contact["component_representative_atom_indices"]) == 8
    assert len(contact["anchor_representative_atom_indices"]) == 128
    assert contact["distance_checks"] == 1024
    assert contact["anchor_heavy_or_fallback_atom_count"] == 200
    assert contact["chosen_minimum_contact_distance_angstrom"] == pytest.approx(2, abs=1e-4)


@pytest.mark.parametrize("case", ["tie_then_clear", "weak_improvement"])
def test_compactness_inconclusive_contact_is_suspect_across_frames(tmp_path: Path, case: str):
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    if case == "tie_then_clear":
        frames = [
            [[-5, 0, 0], [2.5, 10, 0], [2.5, -10, 0], [0, 0, 0]],
            [[-4, 0, 0], [2, 10, 0], [2, -10, 0], [0, 0, 0]],
        ]
        box = [10, 30, 30, 90, 90, 90]
    else:
        frame = [[-14, 0, 0], [7, 0, 0], [7, 0.2, 0], [11.6, 0, 0]]
        frames, box = [frame, frame], [30, 30, 30, 90, 90, 90]
    topology, source = _md_fixture(tmp_path, frames, box=box, times=[0, 1])
    spatial = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "uncertain-contact.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2, 3])],
        components=[_spec("Metal", "cofactor", [4])], surface_atom_indices=[1, 2, 3, 4],
    )
    assert spatial["status"] == "VALID", spatial
    result = validate_scientific_evidence("sasa_compactness", _evidence_for(spatial))
    assert result.status.value == "SUSPECT", result.to_dict()
    assert result.code == "SASA_SURFACE_COMPACTNESS_EVIDENCE_INSUFFICIENT"
    contact = result.details["representative_geometry"]["Metal"]
    assert contact["frame"] == 0
    assert contact["status"] == "INSUFFICIENT_DATA"
    if case == "tie_then_clear":
        assert contact["lattice_tie"]
    else:
        assert contact["chosen_minimum_contact_distance_angstrom"] - contact["best_periodic_contact_distance_angstrom"] == pytest.approx(0.2, abs=1e-4)


@pytest.mark.parametrize("delta, expected_status, expected_code", [
    ([4.3806, 0.588, 0], "INVALID", "COMPONENT_NOT_WHOLE"),
    ([1.4406, -0.612, 0], "SUCCESS", "VALIDATION_PASS"),
])
def test_component_whole_exact_skew_triclinic_equivalent_representations(tmp_path: Path, delta, expected_status, expected_code):
    cell = 0.6 * np.asarray([[10, 0, 0], [4.9, 2, 0], [0, 0, 10]], dtype=float)
    result = _whole_two_atom_file_validation(tmp_path, delta, cell)
    assert result.status.value == expected_status, result.to_dict()
    assert result.code == expected_code
    if expected_status == "SUCCESS":
        assert result.details["definition_version"] == "component-whole-v2-exact-lattice"
        assert result.details["frame_count"] == 2


def _whole_two_atom_file_validation(tmp_path: Path, delta, cell):
    import MDAnalysis as mda
    from MDAnalysis.lib.mdamath import triclinic_box

    universe = mda.Universe.empty(2, n_residues=1, atom_resindex=[0, 0], trajectory=True)
    universe.add_TopologyAttr("names", ["C1", "C2"])
    universe.add_TopologyAttr("resnames", ["LIG"])
    universe.add_TopologyAttr("resids", [1])
    universe.dimensions = triclinic_box(*cell)
    universe.atoms.positions = [[0, 0, 0], delta]
    topology, trajectory = tmp_path / "whole.gro", tmp_path / "whole.trr"
    universe.atoms.write(str(topology))
    with mda.Writer(str(trajectory), n_atoms=2) as writer:
        for time in (0, 1):
            universe.trajectory.ts.time = time
            writer.write(universe.atoms)
    index = _write_index(tmp_path / "whole.ndx", {"Ligand": [1, 2]})
    return validate_scientific_evidence("component_whole", {"parameters": {
        "selection": "Ligand", "index_path": str(index), "topology_path": str(topology),
        "trajectory_path": str(trajectory), "trajectory_role": "geometry", "atom_indices": [1, 2],
    }})


@pytest.mark.parametrize("sign", [-1, 1])
def test_component_whole_lattice_tie_is_suspect_for_both_representations(tmp_path: Path, sign: int):
    result = _whole_two_atom_file_validation(tmp_path, [5 * sign, 0, 0], np.diag([10, 10, 10]))
    assert result.status.value == "SUSPECT", result.to_dict()
    assert result.code == "COMPONENT_WHOLE_AMBIGUOUS"
    assert result.details["ambiguous_frames"] == [0, 1]


def test_exact_multichain_partition_returns_all_anchor_components(tmp_path: Path):
    index = _write_index(tmp_path / "disjoint.ndx", {
        "SASA_Surface": [1, 2, 3, 4, 5, 6], "Receptor": [1, 2, 3, 4],
        "Protein_Chain_1": [1, 2], "Protein_Chain_2": [3, 4],
        "HEM": [5], "Ligand_Component_1": [6],
    })
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "VALID"
    assert [item["component_id"] for item in definition["anchor_components"]] == ["Protein_Chain_1", "Protein_Chain_2"]
    assert [item["role"] for item in definition["anchor_components"]] == [
        "receptor_primary_anchor", "receptor_anchor_subunit",
    ]
    assert definition["receptor_chain_partition"]["membership_sha256"]
    assert definition["receptor_chain_partition"]["atom_indices"] == [1, 2, 3, 4]
    assert all(item["membership_sha256"] for item in definition["anchor_components"])
    assert not {
        item["component_id"] for item in definition["components"]
    } & {"Protein_Chain_1", "Protein_Chain_2"}


def test_overlapping_multichain_partition_fails_closed(tmp_path: Path):
    index = _write_index(tmp_path / "overlap.ndx", {
        "SASA_Surface": [1, 2, 3, 4, 5, 6], "Receptor": [1, 2, 3, 4],
        "Protein_Chain_1": [1, 2, 3], "Protein_Chain_2": [3, 4],
        "HEM": [5], "Ligand_Component_1": [6],
    })
    definition = discover_sasa_spatial_components(index)
    assert definition["code"] == "MULTICHAIN_RECEPTOR_PARTITION_INVALID"


def test_incomplete_multichain_partition_fails_closed(tmp_path: Path):
    index = _write_index(tmp_path / "incomplete.ndx", {
        "SASA_Surface": [1, 2, 3, 4, 5, 6], "Receptor": [1, 2, 3, 4],
        "Protein_Chain_1": [1, 2], "Protein_Chain_2": [3],
        "HEM": [5], "Ligand_Component_1": [6],
    })
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_RECEPTOR_PARTITION_INVALID"


def test_receptor_contained_heme_is_rejected_as_component_overlap(tmp_path: Path):
    index = _write_index(tmp_path / "receptor-heme.ndx", {
        "SASA_Surface": [1, 2, 3, 4, 5], "Receptor": [1, 2, 3, 4],
        "Protein_Chain_1": [1, 2], "Protein_Chain_2": [3, 4],
        "HEM": [3, 4], "Ligand_Component_1": [5],
    })
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "INVALID"
    assert definition["code"] == "SASA_COMPONENT_MEMBERSHIP_AMBIGUOUS"
    assert "overlaps the receptor anchor" in definition["reason"]


def test_production_multimer_geometry_evidence_requires_policy_role_hash_and_cluster(tmp_path: Path):
    geometry = tmp_path / "geometry.xtc"
    geometry.write_bytes(b"geometry")
    clustered = tmp_path / "clustered.xtc"
    clustered.write_bytes(b"clustered")
    import hashlib

    processed = {
        "geometry": geometry,
        "clustered": clustered,
        "trajectory_policy": "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit",
        "trajectory_roles": {"geometry": {
            "role": "geometry", "path": str(geometry),
            "sha256": hashlib.sha256(geometry.read_bytes()).hexdigest(),
        }},
    }
    evidence = multichain_geometry_anchor_evidence(processed, multimer_mode=True)
    assert evidence is not None
    assert evidence["status"] == "VALID"
    assert evidence["receptor_coherent"] is True

    assert multichain_geometry_anchor_evidence(processed, multimer_mode=False) is None
    assert multichain_geometry_anchor_evidence(
        {**processed, "trajectory_policy": "unverified"}, multimer_mode=True,
    ) is None
    assert multichain_geometry_anchor_evidence(
        {**processed, "clustered": tmp_path / "missing.xtc"}, multimer_mode=True,
    ) is None
    tampered = {**processed, "trajectory_roles": {"geometry": {
        **processed["trajectory_roles"]["geometry"], "sha256": "0" * 64,
    }}}
    assert multichain_geometry_anchor_evidence(tampered, multimer_mode=True) is None


def test_multichain_p450_sasa_assembles_receptor_before_heme_and_ligand(tmp_path: Path):
    topology, source = _md_fixture(
        tmp_path,
        [
            [[9.0, 1, 1], [9.4, 1, 1], [0.2, 1, 1], [0.6, 1, 1], [0.9, 1, 1], [1.2, 1, 1]],
            [[9.2, 1, 1], [9.6, 1, 1], [0.4, 1, 1], [0.8, 1, 1], [1.1, 1, 1], [1.4, 1, 1]],
        ],
        box=[10.0, 10.0, 10.0, 90.0, 90.0, 90.0], times=[0.0, 10.0],
    )
    index = _write_index(tmp_path / "p450.ndx", {
        "SASA_Surface": [1, 2, 3, 4, 5, 6], "Receptor": [1, 2, 3, 4],
        "Protein_Chain_1": [1, 2], "Protein_Chain_2": [3, 4],
        "HEM": [5], "Ligand_Component_1": [6],
    })
    definition = discover_sasa_spatial_components(index)
    assert definition["status"] == "VALID"

    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    result = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "p450-sasa.trr",
        anchor_components=definition["anchor_components"],
        components=definition["components"],
        surface_atom_indices=definition["surface_atom_indices"],
    )
    assert result["status"] == "VALID"
    assert [item["role"] for item in result["anchor_components"]] == [
        "receptor_primary_anchor", "receptor_anchor_subunit",
    ]
    assert all(
        "Protein_Chain_2" in frame["components"]
        and "HEM" in frame["components"]
        and "Ligand_Component_1" in frame["components"]
        for frame in result["frame_evidence"]
    )
    from analysis.periodic_assembly import validate_sasa_frame_evidence

    # The production trajectory-preparation boundary combines discovery and
    # resolved policy with the writer's frame evidence before validating it.
    from analysis.periodic_assembly import (
        resolve_sasa_assembly_policy, surface_membership_hash,
    )
    full_definition = {
        **definition,
        **result,
        "assembly_policy": resolve_sasa_assembly_policy(
            system_type="metalloenzyme", component_count=3,
        ),
        "membership_sha256": surface_membership_hash(result["surface_atom_indices"]),
    }
    frame_validation = validate_sasa_frame_evidence(full_definition)
    assert frame_validation["status"] == "VALID", frame_validation
    compactness = validate_scientific_evidence(
        "sasa_compactness", {"analysis": "sasa", "parameters": {"sasa_assembly": result}},
    )
    assert compactness.status.value == "SUCCESS", compactness.to_dict()


class _CopyTrajectoryRunner:
    def __init__(self, topology: Path):
        self.topology = topology
        self.calls: list[list[str]] = []

    def run(self, command, *, expected_outputs=(), **_kwargs):
        import MDAnalysis as mda

        argv = [str(item) for item in command]
        self.calls.append(argv)
        source = Path(argv[argv.index("-f") + 1])
        output = Path(argv[argv.index("-o") + 1])
        universe = mda.Universe(str(self.topology), str(source))
        try:
            with mda.Writer(str(output), n_atoms=universe.atoms.n_atoms, precision=6) as writer:
                for _timestep in universe.trajectory:
                    writer.write(universe.atoms)
        finally:
            universe.trajectory.close()


def _prepare_multichain_ligand_anchor(
    tmp_path: Path, *, validated: bool, evidence_case: str | None = None,
    frames_override=None, box=None, partition_case: str | None = None,
    geometry_case: str | None = None,
):
    import hashlib
    import shutil
    from analysis.trajectory import prepare_v10_spatial_analysis_trajectories
    from workflow.system_builder import read_index_groups

    tmp_path.mkdir(parents=True, exist_ok=True)
    frames = [
            [[9.0, 1, 1], [9.4, 1, 1], [0.2, 1, 1], [0.6, 1, 1], [0.9, 1, 1], [1.2, 1, 1]],
            [[9.2, 1, 1], [9.6, 1, 1], [0.4, 1, 1], [0.8, 1, 1], [1.1, 1, 1], [1.4, 1, 1]],
    ]
    if frames_override is not None:
        frames = frames_override
    if validated:
        # Valid-path fixture is already clustered by its upstream owner.
        for frame in frames:
            for atom in frame[2:]:
                atom[0] += 10.0
    topology, geometry = _md_fixture(
        tmp_path, frames,
        box=box if box is not None else [10.0, 10.0, 10.0, 90.0, 90.0, 90.0],
        times=[10.0 * index for index in range(len(frames))],
    )
    index_groups = {
        "System": [1, 2, 3, 4, 5, 6], "Backbone": [1, 2, 3, 4],
        "SASA_Surface": [1, 2, 3, 4, 5, 6], "Receptor": [1, 2, 3, 4],
        "Protein": [1, 2, 3, 4], "Complex": [1, 2, 3, 4, 5, 6],
        "Protein_Chain_1": [1, 2], "Protein_Chain_2": [3, 4],
        "HEM": [5], "Ligand_Component_1": [6], "Ligand_A": [6],
    }
    if partition_case == "overlap":
        index_groups["Protein_Chain_2"] = [2, 3, 4]
    elif partition_case == "incomplete":
        index_groups["Protein_Chain_2"] = [3]
    index = _write_index(tmp_path / "ligand-anchor.ndx", index_groups)
    if geometry_case == "empty":
        geometry.write_bytes(b"")
    elif geometry_case == "nonfinite":
        import MDAnalysis as mda

        universe = mda.Universe(str(topology), str(geometry))
        try:
            universe.trajectory[0]
            coordinates = universe.atoms.positions.copy()
            coordinates[2] = [np.nan, 1, 1]
            universe.atoms.positions = coordinates
            with mda.Writer(str(tmp_path / "nonfinite.xtc"), n_atoms=6, precision=6) as writer:
                writer.write(universe.atoms)
        finally:
            universe.trajectory.close()
        shutil.copyfile(tmp_path / "nonfinite.xtc", geometry)
    elif geometry_case == "missing":
        geometry.unlink()
    evidence = None
    if (validated or evidence_case) and geometry_case != "missing":
        clustered = tmp_path / "clustered.xtc"
        shutil.copyfile(geometry, clustered)
        evidence = multichain_geometry_anchor_evidence({
            "geometry": geometry, "clustered": clustered,
            "trajectory_policy": "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit",
            "trajectory_roles": {"geometry": {
                "role": "geometry", "path": str(geometry),
                "sha256": hashlib.sha256(geometry.read_bytes()).hexdigest(),
            }},
        }, multimer_mode=True)
        assert evidence is not None
    if evidence_case == "bare_true":
        evidence = True
    elif evidence_case == "status_only":
        evidence = {
            "status": "VALID", "trajectory_role": "geometry",
            "receptor_coherent": True,
            "pbc_pipeline": "whole -> cluster(Multimer_Aggregate) -> mol-center -> fit",
        }
    elif evidence_case and evidence_case.startswith("missing_"):
        evidence.pop(evidence_case.removeprefix("missing_"))
    elif evidence_case == "stale_geometry":
        evidence["sha256"] = "0" * 64
    elif evidence_case == "changed_geometry_bytes":
        geometry.write_bytes(geometry.read_bytes() + b"changed")
    elif evidence_case == "stale_clustered":
        clustered.write_bytes(b"stale clustered evidence")
    elif evidence_case == "wrong_path":
        evidence["path"] = str(clustered)
    elif evidence_case == "wrong_pipeline":
        evidence["pbc_pipeline"] = "unverified"
    runner = _CopyTrajectoryRunner(topology)
    result = prepare_v10_spatial_analysis_trajectories(
        "gmx", topology, geometry, topology, index, tmp_path / "ligand-derived",
        read_index_groups(index), runner,
        prepare_sasa=False, prepare_ligand_pose=True,
        multichain_geometry_evidence=evidence,
    )
    return result, runner


def test_multichain_ligand_anchor_requires_validated_geometry_evidence(tmp_path: Path):
    unverified, runner = _prepare_multichain_ligand_anchor(
        tmp_path / "unverified", validated=False,
    )
    definition = unverified["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert "receptor_relative_ligand_trajectory" not in unverified
    assert not runner.calls


def test_multichain_intact_record_cannot_validate_split_geometry(tmp_path: Path):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    validation = definition["anchor_validation"]
    assert validation["failed_frame"] == 0
    assert validation["failed_chain_id"] == "Protein_Chain_2"
    assert validation["image_length_excess_angstrom"] > validation["precision_tolerance_angstrom"]
    assert validation["geometry_sha256"] == validation["evidence"]["sha256"]
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_ligand_anchor_uses_validated_geometry_without_reassembly(tmp_path: Path):
    validated, runner = _prepare_multichain_ligand_anchor(
        tmp_path / "validated", validated=True,
    )
    definition = validated["ligand_image_definition"]
    assert definition["status"] == "VALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_VALIDATED"
    assert definition["anchor_components"][0]["component_id"] == "Receptor"
    assert len(definition["anchor_components"]) == 1
    assert definition["receptor_chain_partition"]["chain_count"] == 2
    validation = definition["anchor_validation"]
    assert validation["frame_count"] == 2
    assert validation["checked_chain_ids"] == ["Protein_Chain_1", "Protein_Chain_2"]
    assert validation["policy_version"] == "multichain-geometry-cluster-spatial-v3"
    assert validation["geometry_sha256"] == validation["evidence"]["sha256"]
    assert validation["maximum_image_discrepancy_angstrom"] == pytest.approx(0.0)
    assert Path(validated["receptor_relative_ligand_trajectory"]).is_file()
    assert len(runner.calls) == 1
    assert len(validated["analysis_commands"]) == 1
    assert runner.calls[0] == definition["fit_command"]
    assert definition["anchor_validation"]["evidence"]["clustered_sha256"]


def test_multichain_anchor_rejects_exact_skew_triclinic_split(tmp_path: Path):
    from MDAnalysis.lib.mdamath import triclinic_box

    cell = 0.6 * np.asarray([[10, 0, 0], [4.9, 2, 0], [0, 0, 10]], dtype=float)
    frames = [
        [[1, 1, 1], [1.2, 1, 1], [5.3806, 1.588, 1], [5.5806, 1.588, 1], [2, 1, 1], [3, 1, 1]],
    ]
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
        frames_override=frames, box=triclinic_box(*cell),
    )
    definition = result["ligand_image_definition"]
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert definition["anchor_validation"]["failed_frame"] == 0
    assert definition["anchor_validation"]["failed_chain_id"] == "Protein_Chain_2"
    assert definition["anchor_validation"]["image_length_excess_angstrom"] > 0
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


@pytest.mark.parametrize("sign", [-1, 1])
def test_multichain_anchor_rejects_half_cell_tie(tmp_path: Path, sign: int):
    frames = [
        [[1, 1, 1], [1, 1, 1], [1 + 5 * sign, 1, 1], [1 + 5 * sign, 1, 1], [2, 1, 1], [3, 1, 1]],
    ]
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record", frames_override=frames,
    )
    definition = result["ligand_image_definition"]
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert definition["anchor_validation"]["image_tie"] is True
    assert definition["anchor_validation"]["failed_frame"] == 0
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


@pytest.mark.parametrize("sign", [-1, 1])
@pytest.mark.parametrize("side", [-1, 1], ids=["inside", "outside"])
def test_multichain_anchor_rejects_precision_near_half_cell_on_both_sides(
    tmp_path: Path, sign: int, side: int,
):
    displacement = sign * (5.0 + side * 0.00001)
    frame = [
        [1, 1, 1], [1, 1, 1],
        [1 + displacement, 1, 1], [1 + displacement, 1, 1],
        [2, 1, 1], [3, 1, 1],
    ]
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
        frames_override=[frame, frame],
    )
    definition = result["ligand_image_definition"]
    validation = definition["anchor_validation"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert validation["failed_frame"] == 0
    assert validation["failed_chain_id"] == "Protein_Chain_2"
    assert validation["image_tie"] is False
    assert (validation["image_shift"] == [0, 0, 0]) is (side == -1)
    assert 0 <= validation["alternative_image_margin_angstrom"] <= validation["precision_tolerance_angstrom"]
    assert "ambiguous" in validation["reason"]
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_anchor_rejects_skew_triclinic_precision_near_tie(tmp_path: Path):
    from MDAnalysis.lib.mdamath import triclinic_box

    cell = 0.6 * np.asarray([[10, 0, 0], [4.9, 2, 0], [0, 0, 10]], dtype=float)
    displacement = 0.5 * (cell[0] - 2 * cell[1]) * (1 - 0.00001)
    frame = [
        [1, 2, 1], [1, 2, 1],
        (np.asarray([1, 2, 1]) + displacement).tolist(),
        (np.asarray([1, 2, 1]) + displacement).tolist(),
        [2, 2, 1], [3, 2, 1],
    ]
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
        frames_override=[frame, frame], box=triclinic_box(*cell),
    )
    definition = result["ligand_image_definition"]
    validation = definition["anchor_validation"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert validation["failed_frame"] == 0
    assert validation["failed_chain_id"] == "Protein_Chain_2"
    assert validation["image_shift"] == [0, 0, 0]
    assert validation["image_tie"] is False
    assert 0 <= validation["alternative_image_margin_angstrom"] <= validation["precision_tolerance_angstrom"]
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_anchor_accepts_clearly_separated_nearest_image(tmp_path: Path):
    frame = [[1, 1, 1], [1, 1, 1], [3, 1, 1], [3, 1, 1], [2, 1, 1], [4, 1, 1]]
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
        frames_override=[frame, frame],
    )
    definition = result["ligand_image_definition"]
    validation = definition["anchor_validation"]
    assert definition["status"] == "VALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_VALIDATED"
    assert validation["frame_count"] == 2
    assert validation["minimum_alternative_image_margin_angstrom"] > 1.0
    assert Path(result["receptor_relative_ligand_trajectory"]).is_file()
    assert len(runner.calls) == 1


@pytest.mark.parametrize("geometry_case", ["empty", "nonfinite", "missing"])
def test_multichain_anchor_rejects_unreadable_or_nonfinite_geometry(tmp_path: Path, geometry_case: str):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record", geometry_case=geometry_case,
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    if geometry_case == "nonfinite":
        assert "non-finite" in definition["anchor_validation"]["reason"]
        assert definition["anchor_validation"]["failed_frame"] == 0
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_anchor_rejects_singular_geometry_cell(tmp_path: Path):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case="intact_complete_record",
        box=[10.0, 10.0, 0.0, 90.0, 90.0, 90.0],
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert "cell" in definition["anchor_validation"]["reason"]
    assert definition["anchor_validation"]["failed_frame"] == 0
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_anchor_policy_mismatch_blocks_comparison(tmp_path: Path):
    from copy import deepcopy
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility

    result, _runner = _prepare_multichain_ligand_anchor(tmp_path, validated=True)
    definition = result["ligand_image_definition"]

    def source(image_definition):
        return SeriesSource(
            key=MetricSeriesKey("ligand_rmsd", "Ligand_Component_1", None, "nm"),
            path=tmp_path / "ligand.xvg",
            series=NumericSeries((0.0, 10.0), (0.0, 0.1), "Time (ps)", "nm"),
            provenance={"parameters": {"ligand_image_definition": image_definition}},
        )

    prior = deepcopy(definition)
    prior["anchor_validation_policy"]["policy_version"] = "multichain-geometry-cluster-hash-bound-v2"
    assert _compatibility(source(definition), source(deepcopy(definition)))[1] is None
    assert _compatibility(source(definition), source(prior))[1] is not None


def test_multichain_v3_policy_enters_realized_ligand_positional_digest(tmp_path: Path):
    from copy import deepcopy
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from workflow.system_builder import read_index_groups

    spatial, _runner = _prepare_multichain_ligand_anchor(tmp_path, validated=True)
    definition = spatial["ligand_image_definition"]
    topology = tmp_path / "fixture.gro"
    geometry = tmp_path / "fixture.xtc"
    index = tmp_path / "ligand-anchor.ndx"
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "rmsd": True, "rmsf": True,
        "rmsd_reference_mode": "tpr",
        "geometry_analysis_trajectory": str(geometry),
        "geometry_reference_structure": str(topology),
        "analysis_reference_structure": str(topology),
        "receptor_relative_ligand_trajectory": str(spatial["receptor_relative_ligand_trajectory"]),
        "ligand_image_definition": definition,
        "trajectory_role_evidence": spatial["trajectory_roles"],
        "trajectory_preprocessed_time_range": True,
    })
    def realized(image_definition, root):
        run_options = {**options, "ligand_image_definition": image_definition}
        standard = run_standard_analyses(
            "gmx", topology, geometry, None, index, root,
            read_index_groups(index), run_options, _SASARunner(),
        )
        return {
            parameters["observable_type"]: parameters
            for item in standard["analysis_outcomes"]
            if (parameters := item.get("provenance", {}).get("parameters", {})).get("observable_type")
            in {"ligand_pose_rmsd", "ligand_positional_rmsf"}
        }

    current = realized(definition, tmp_path / "standard-v3")
    prior = deepcopy(definition)
    prior["anchor_validation_policy"]["policy_version"] = "multichain-geometry-cluster-hash-bound-v2"
    old = realized(prior, tmp_path / "standard-v2")
    assert set(current) == set(old) == {"ligand_pose_rmsd", "ligand_positional_rmsf"}
    for observable_type in current:
        assert current[observable_type]["ligand_image_definition"]["anchor_validation_policy"]["policy_version"] == "multichain-geometry-cluster-spatial-v3"
        assert current[observable_type]["observable_definition_digest"] != old[observable_type]["observable_definition_digest"]


@pytest.mark.parametrize("partition_case", ["overlap", "incomplete"])
def test_multichain_anchor_rejects_invalid_real_index_partition(tmp_path: Path, partition_case: str):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=True, partition_case=partition_case,
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_RECEPTOR_PARTITION_INVALID"
    assert definition["anchor_validation"]["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


@pytest.mark.parametrize("evidence_case", [
    "bare_true", "status_only", "missing_path", "missing_sha256",
    "missing_clustered_path", "missing_clustered_sha256", "missing_multimer_mode",
    "stale_geometry", "changed_geometry_bytes", "stale_clustered", "wrong_path", "wrong_pipeline",
])
def test_multichain_public_api_rejects_unbound_or_stale_split_anchor(tmp_path: Path, evidence_case: str):
    result, runner = _prepare_multichain_ligand_anchor(
        tmp_path, validated=False, evidence_case=evidence_case,
    )
    definition = result["ligand_image_definition"]
    assert definition["status"] == "INVALID"
    assert definition["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert definition["anchor_validation"]["status"] == "UNVERIFIED"
    assert "receptor_relative_ligand_trajectory" not in result
    assert not runner.calls


def test_multichain_bare_true_cannot_validate_nonexistent_geometry():
    from analysis.trajectory import _multichain_ligand_anchor_validation

    result = _multichain_ligand_anchor_validation(
        True, topology=Path("nonexistent.gro"), geometry=Path("nonexistent.trr"),
        receptor_chain_partition={"chain_count": 2},
    )
    assert result["code"] == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"
    assert result["status"] == "UNVERIFIED"


def test_fixture_includes_triclinic_box_and_disconnected_component(tmp_path: Path):
    topology, source = _md_fixture(
        tmp_path,
        [[[1, 1, 1], [2, 2, 2], [8, 8, 8]]],
        box=[10.0, 11.0, 12.0, 80.0, 100.0, 75.0], times=[4.0],
    )
    assert topology.exists() and source.exists()
    import MDAnalysis as mda

    universe = mda.Universe(str(topology), str(source))
    try:
        assert universe.trajectory[0].time == pytest.approx(4.0)
        assert universe.trajectory[0].dimensions == pytest.approx(
            [10.0, 11.0, 12.0, 80.0, 100.0, 75.0], abs=1e-4,
        )
        assert not np.allclose(universe.trajectory[0].triclinic_dimensions, np.diag([10.0, 11.0, 12.0]))
    finally:
        universe.trajectory.close()

    disconnected_index = _write_index(tmp_path / "disconnected.ndx", {
        "SASA_Surface": [1, 2, 3], "Receptor": [1], "Ligand_A": [2],
    })
    definition = discover_sasa_spatial_components(disconnected_index)
    assert definition["status"] == "UNSUPPORTED"
    assert definition["code"] == "SASA_ASSEMBLY_POLICY_UNSUPPORTED"
    assert definition["unassigned_surface_atoms"] == [3]


def test_writer_rejects_disconnected_same_resname_component(tmp_path: Path):
    """Same-resname residues are not translation-coherent without topology connectivity."""
    import MDAnalysis as mda

    universe = mda.Universe.empty(
        4, n_residues=3, atom_resindex=np.asarray([0, 0, 1, 2]), trajectory=True,
    )
    universe.add_TopologyAttr("names", ["CA", "CB", "C1", "C2"])
    universe.add_TopologyAttr("resnames", ["ALA", "LIG", "LIG"])
    universe.add_TopologyAttr("resids", [1, 2, 3])
    universe.atoms.positions = np.asarray([
        [1.0, 1.0, 1.0], [1.8, 1.0, 1.0],
        [2.0, 2.0, 2.0], [8.0, 8.0, 8.0],
    ], dtype=np.float32)
    universe.dimensions = np.asarray([10.0, 10.0, 10.0, 90.0, 90.0, 90.0], dtype=np.float32)
    topology = tmp_path / "same-resname.gro"
    universe.atoms.write(str(topology))
    source = tmp_path / "same-resname.xtc"
    with mda.Writer(str(source), n_atoms=4, precision=6) as writer:
        writer.write(universe.atoms)
    from analysis.periodic_assembly import write_sasa_assembly_trajectory

    result = write_sasa_assembly_trajectory(
        topology, source, tmp_path / "disconnected-same-resname.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[{"component_id": "Ligand", "role": "selected_ligand", "atom_indices": [3, 4]}],
        surface_atom_indices=[1, 2, 3, 4],
    )
    assert result["status"] == "INVALID"
    assert result["code"] == "SASA_COMPONENT_NOT_TRANSLATION_COHERENT"


def test_duplicate_resid_in_distinct_segments_is_not_one_residue(monkeypatch: pytest.MonkeyPatch):
    """Topology identity must win when independent LIG residues reuse a resid."""
    import MDAnalysis as mda
    from analysis.periodic_assembly import validate_sasa_component_topology

    universe = mda.Universe.empty(
        4, n_residues=3, n_segments=3,
        atom_resindex=np.asarray([0, 0, 1, 2]),
        residue_segindex=np.asarray([0, 1, 2]), trajectory=True,
    )
    universe.add_TopologyAttr("names", ["CA", "CB", "C1", "C2"])
    universe.add_TopologyAttr("resnames", ["ALA", "LIG", "LIG"])
    universe.add_TopologyAttr("resids", [1, 2, 2])
    universe.add_TopologyAttr("segids", ["PRO", "LGA", "LGB"])
    assert universe.atoms[[2, 3]].resindices.tolist() == [1, 2]
    assert universe.atoms[[2, 3]].resids.tolist() == [2, 2]
    monkeypatch.setattr(mda, "Universe", lambda _path: universe)

    result = validate_sasa_component_topology(
        Path("in-memory-topology"),
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[{"component_id": "Ligand", "role": "selected_ligand", "atom_indices": [3, 4]}],
    )
    assert result["status"] == "INVALID"
    assert result["code"] == "SASA_COMPONENT_NOT_TRANSLATION_COHERENT"
    assert result["topology_evidence"]["Ligand"]["residue_count"] == 2


def _temporal_ligand_result(tmp_path: Path, steps: list[list[float]], *, box=None, times=None):
    from analysis.periodic_assembly import write_receptor_relative_ligand_trajectory

    frames = [
        [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0],
         [1.0 + x, 1.0 + y, 1.0 + z], [1.0 + x, 1.0 + y, 1.0 + z]]
        for x, y, z in steps
    ]
    topology, source = _md_fixture(
        tmp_path, frames,
        box=box or [10.0, 10.0, 10.0, 90.0, 90.0, 90.0],
        times=times or [float(i * 10) for i in range(len(frames))],
    )
    result = write_receptor_relative_ligand_trajectory(
        topology, source, tmp_path / "relative.trr",
        anchor_components=[_spec("Protein", "receptor_anchor", [1, 2])],
        components=[_spec("Ligand_A", "selected_ligand", [3, 4])],
        surface_atom_indices=[1, 2, 3, 4],
    )
    return topology, result


def _temporal_validation(result: dict[str, object], analysis: str):
    return validate_scientific_evidence("ligand_periodic_image", {
        "analysis": analysis,
        "parameters": {
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
            "trajectory_sha256": result["sha256"],
            "trajectory_parent_sha256": result["parent_sha256"],
            "ligand_image_definition": result,
        },
    })


def test_temporal_ordinary_wrapped_crossing_is_valid_under_assumption(tmp_path: Path):
    _topology, result = _temporal_ligand_result(
        tmp_path, [[4.9, 0, 0], [-4.9, 0, 0]],
    )
    assessment = result["temporal_unwrap_assessment"]
    assert assessment["status"] == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION"
    assert assessment["heuristic"] is True
    assert assessment["velocity_evidence_available"] is False
    assert assessment["velocity_evidence_used"] is False
    assert assessment["risk_frames"] == []
    assert assessment["minimum_image_step"]["max_norm_angstrom"] == pytest.approx(0.2, abs=0.01)
    assert "sufficiently sampled" in assessment["nearest_image_continuity_assumption"]
    assert result["component_image_reference"] == {"mode": "center_of_geometry", "version": 1}
    assert _temporal_validation(result, "rmsd").status.value == "SUCCESS"


def test_temporal_exact_lattice_tie_is_ambiguous_and_blocks_pose(tmp_path: Path):
    _topology, result = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [5, 0, 0]],
    )
    assessment = result["temporal_unwrap_assessment"]
    assert assessment["status"] == "AMBIGUOUS"
    assert assessment["lattice_tie_frames"]
    pose = _temporal_validation(result, "rmsd")
    assert pose.status.value == "INVALID"
    assert pose.code == "LIGAND_TEMPORAL_IMAGE_AMBIGUOUS"


def test_temporal_sparse_weak_branch_evidence_is_suspect_for_pose_and_rmsf(tmp_path: Path):
    _topology, result = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [4.8, 0, 0]], times=[0.0, 100.0],
    )
    assessment = result["temporal_unwrap_assessment"]
    assert result["status"] == "VALID"
    assert assessment["status"] == "SUSPECT"
    assert assessment["confidence"] == "LOW"
    assert assessment["risk_frames"][0]["reason"]
    assert assessment["sampling_interval"]["median_ps"] == pytest.approx(100.0)
    for analysis in ("rmsd", "rmsf"):
        validation = _temporal_validation(result, analysis)
        assert validation.status.value == "SUSPECT"
        assert validation.code == "LIGAND_TEMPORAL_ALIAS_RISK"


def test_temporal_real_dissociation_is_preserved_without_pocket_tether(tmp_path: Path):
    import MDAnalysis as mda

    topology, result = _temporal_ligand_result(
        tmp_path, [[0.5, 0, 0], [1.5, 0, 0], [-4.5, 0, 0]],
    )
    universe = mda.Universe(str(topology), result["path"])
    try:
        distances = [
            float(universe.atoms[[2, 3]].positions[:, 0].mean()
                  - universe.atoms[[0, 1]].positions[:, 0].mean())
            for _ in universe.trajectory
        ]
    finally:
        universe.trajectory.close()
    assert distances == pytest.approx([0.5, 1.5, 5.5], abs=1e-3)
    assert result["pocket_tether"] is False
    assert result["temporal_unwrap_assessment"]["status"] == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION"


def test_temporal_triclinic_risk_uses_nearest_lattice_geometry(tmp_path: Path):
    from analysis.periodic_assembly import _minimum_image

    _topology, result = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [5, 7, 0]],
        box=[10.0, 10.0, 10.0, 90.0, 90.0, 60.0],
    )
    diagnostic = result["continuity_validation"]["jump_diagnostics"][0]
    nearest, _shift, _tie = _minimum_image(
        np.asarray(diagnostic["raw_relative_displacement_angstrom"]),
        np.asarray(diagnostic["box_vectors_angstrom"]),
    )
    assert np.asarray(diagnostic["minimum_image_displacement_angstrom"]) == pytest.approx(nearest)
    assert np.linalg.norm(nearest) < 2.0
    assert result["temporal_unwrap_assessment"]["status"] == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION"


def test_temporal_policy_and_risk_identity_do_not_change_receptor_cache(tmp_path: Path):
    from copy import deepcopy
    import sys
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility
    from analysis.plan import planned_metric_definitions
    from analysis.standalone import AnalysisInputs, _analysis_cache_signature

    topology, geometry, index = _isolated_fixture(tmp_path)
    common = dict(
        selected_analyses=["rmsd", "rmsf", "pca"], index=index,
        ligand_groups=["Ligand_A"], capabilities={"features": {}},
        contact_cutoff_nm=0.45, contact_atom_basis="heavy-atom",
    )
    planned = planned_metric_definitions(**common)
    changed = deepcopy(planned)
    changed["ligand_image_definition"]["mapping_policy"] = "changed_temporal_policy"
    inputs = AnalysisInputs(
        topology=topology, trajectory=geometry, coordinates=topology, index=index,
        ligand_resnames=["LIG"], primary_ligand_resname="LIG",
    )
    signature_args = dict(
        start_ns=0.0, end_ns=None, gmx=sys.executable, max_analysis_frames=5000,
        analysis_cpu_threads=0, generate_complex_only=False,
        animation_max_frames=180, animation_fps=20, language="en",
        multimer_mode=False, aggregate_fingerprint=None,
    )
    _first, first_payload = _analysis_cache_signature(
        inputs, ["rmsd", "rmsf", "pca"], metric_definitions=planned, **signature_args,
    )
    _second, second_payload = _analysis_cache_signature(
        inputs, ["rmsd", "rmsf", "pca"], metric_definitions=changed, **signature_args,
    )
    first_cache = first_payload["observable_cache_signatures"]
    second_cache = second_payload["observable_cache_signatures"]
    assert first_cache["ligand_pose_rmsd"] != second_cache["ligand_pose_rmsd"]
    assert first_cache["ligand_positional_rmsf"] != second_cache["ligand_positional_rmsf"]
    assert first_cache["receptor_rmsd"] == second_cache["receptor_rmsd"]
    assert first_cache["pca"] == second_cache["pca"]
    changed_risk_definitions = deepcopy(planned)
    changed_risk_definitions["ligand_image_definition"]["temporal_unwrap_assessment"] = {
        "status": "SUSPECT", "confidence": "LOW", "risk_frames": [{"frame": 1}],
    }
    _third, third_payload = _analysis_cache_signature(
        inputs, ["rmsd", "rmsf", "pca"], metric_definitions=changed_risk_definitions,
        **signature_args,
    )
    third_cache = third_payload["observable_cache_signatures"]
    assert third_cache["ligand_pose_rmsd"] != first_cache["ligand_pose_rmsd"]
    assert third_cache["receptor_rmsd"] == first_cache["receptor_rmsd"]

    def source(definition: dict[str, object]) -> SeriesSource:
        return SeriesSource(
            key=MetricSeriesKey("ligand_rmsd", "Ligand_A", None, "nm"),
            path=tmp_path / "ligand.xvg",
            series=NumericSeries((0.0, 10.0), (0.0, 0.1), "Time (ps)", "nm"),
            provenance={"parameters": {"ligand_image_definition": definition}},
        )

    image = {
        "status": "VALID", "trajectory_role": "ReceptorRelativeLigandTrajectory",
        "image_anchor": "Protein", "mapping_policy": "continuous minimum-image",
        "policy": LIGAND_TEMPORAL_IMAGE_POLICY, "pocket_tether": False,
        "observable": "protein-aligned ligand positional motion",
        "minimum_image_mapping_heuristic": True,
        "temporal_unwrap_assessment": {"status": "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION", "confidence": "MODERATE"},
    }
    changed_risk = deepcopy(image)
    changed_risk["temporal_unwrap_assessment"]["status"] = "SUSPECT"
    assert _compatibility(source(image), source(changed_risk))[1] is not None


def test_temporal_unverified_multichain_anchor_keeps_explicit_invalid_code():
    result = validate_scientific_evidence("ligand_periodic_image", {
        "analysis": "rmsf",
        "parameters": {"ligand_image_definition": {
            "status": "INVALID", "code": "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED",
            "trajectory_role": "ReceptorRelativeLigandTrajectory",
        }},
    })
    assert result.status.value == "INVALID"
    assert result.code == "MULTICHAIN_LIGAND_ANCHOR_UNVERIFIED"


def test_temporal_report_says_assumption_and_branch_uncertainty(tmp_path: Path):
    from analysis.scientific_report import build_figure_metadata

    _topology, definition = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [4.8, 0, 0]], times=[0.0, 100.0],
    )
    metadata = build_figure_metadata({
        "source": str(tmp_path / "ligand_positional_atoms.xvg"),
        "kind": "rmsf",
        "provenance": {"parameters": {"ligand_image_definition": definition}},
    })
    assert "receptor-relative trajectory reconstructed under the nearest-image temporal-continuity assumption" in metadata["reference"]["ligand_relative_motion"]
    assert "Temporal branch uncertainty" in metadata["reference"]["ligand_temporal_branch_uncertainty"]
    assert metadata["selections"]["ligand_temporal_assessment_status"] == "SUSPECT"
    assert metadata["selections"]["ligand_component_image_reference"]


def test_temporal_velocity_is_only_a_branch_cross_check():
    from analysis.periodic_assembly import assess_ligand_temporal_unwrap

    box = np.diag([10.0, 10.0, 10.0]).tolist()
    frames = [
        {"frame": 0, "box_vectors_angstrom": box, "components": {"Ligand_A": {
            "relative_center_velocity_angstrom_per_ps": [1.1, 0, 0],
        }}},
        {"frame": 1, "box_vectors_angstrom": box, "components": {"Ligand_A": {
            "raw_relative_displacement_angstrom": [1, 0, 0],
            "minimum_image_displacement_angstrom": [1, 0, 0],
            "relative_center_velocity_angstrom_per_ps": [1.1, 0, 0],
        }}},
    ]
    assessment = assess_ligand_temporal_unwrap(frames, [0.0, 10.0], [])
    assert assessment["status"] == "SUSPECT"
    assert assessment["velocity_evidence_available"] is True
    assert assessment["velocity_evidence_used"] is True
    assert "velocity cross-check" in assessment["risk_frames"][0]["reason"]
    del frames[0]["components"]["Ligand_A"]["relative_center_velocity_angstrom_per_ps"]
    del frames[1]["components"]["Ligand_A"]["relative_center_velocity_angstrom_per_ps"]
    no_velocity = assess_ligand_temporal_unwrap(frames, [0.0, 10.0], [])
    assert no_velocity["status"] == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION"
    assert no_velocity["velocity_evidence_used"] is False


def test_temporal_assessment_missing_risk_evidence_fails_closed(tmp_path: Path):
    from copy import deepcopy

    _topology, result = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [4.8, 0, 0]], times=[0.0, 100.0],
    )
    tampered = deepcopy(result)
    tampered["temporal_unwrap_assessment"]["risk_frames"] = []
    validation = _temporal_validation(tampered, "rmsd")
    assert validation.status.value == "INVALID"
    assert validation.code == "LIGAND_TEMPORAL_ASSESSMENT_INVALID"


def test_internal_self_aligned_ligand_rmsf_has_no_temporal_image_dependency(tmp_path: Path):
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility

    source = SeriesSource(
        key=MetricSeriesKey("rmsf", "ligand_internal_atoms", None, "nm"),
        path=tmp_path / "internal.xvg",
        series=NumericSeries((1.0, 2.0), (0.1, 0.2), "Atom", "nm"),
        provenance={"parameters": {
            "observable_type": "ligand_internal_rmsf", "trajectory_role": "aligned",
        }},
    )
    assert _compatibility(source, source)[1] is None


def test_temporal_suspect_propagates_to_realized_ligand_pose_and_positional_rmsf(tmp_path: Path):
    import hashlib
    from analysis.standard import run_standard_analyses
    from analysis.standalone import ALL_ANALYSES
    from tests.test_analysis_standard_v0524 import _Runner, _inputs

    tpr, aligned, energy, index = _inputs(tmp_path)
    (tmp_path / "assessment").mkdir()
    trajectory = tmp_path / "relative.xtc"
    trajectory.write_bytes(b"synthetic-relative-trajectory")
    trajectory_hash = hashlib.sha256(trajectory.read_bytes()).hexdigest()
    _topology, assembly = _temporal_ligand_result(
        tmp_path / "assessment", [[0, 0, 0], [4.8, 0, 0]], times=[0.0, 100.0],
    )
    definition = {
        **assembly, "path": str(trajectory), "sha256": trajectory_hash,
    }
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "rmsd": True, "rmsf": True, "rmsd_reference_mode": "tpr",
        "receptor_relative_ligand_trajectory": str(trajectory),
        "trajectory_role_evidence": {
            "ReceptorRelativeLigandTrajectory": {
                "role": "ReceptorRelativeLigandTrajectory", "path": str(trajectory),
                "sha256": trajectory_hash, "parent_role": "geometry",
                "parent_sha256": assembly["parent_sha256"],
            },
        },
        "ligand_image_definition": definition,
    })
    result = run_standard_analyses(
        "gmx", tpr, aligned, energy, index, tmp_path / "analysis",
        {"Protein": 1, "Backbone": 2, "Ligand_LIG": 3, "Complex": 4}, options, _Runner(),
    )
    ligand = [
        item for item in result["analysis_outcomes"]
        if item["target"] in {"ligand_lig_after_protein_fit", "ligand_lig_positional_atoms"}
    ]
    assert len(ligand) == 2
    assert all(item["status"] == "produced" for item in ligand)
    assert all(item["scientific_validation"]["status"] == "SUSPECT" for item in ligand)
    assert all(item["scientific_validation"]["code"] == "LIGAND_TEMPORAL_ALIAS_RISK" for item in ligand)
    receptor = [
        item for item in result["analysis_outcomes"]
        if item["target"] in {"receptor_backbone", "receptor_residue"}
    ]
    assert all(item.get("validation_kind") != "ligand_periodic_image" for item in receptor)


def test_temporal_validator_requires_current_policy_and_complete_assessment(tmp_path: Path):
    from copy import deepcopy

    _topology, valid = _temporal_ligand_result(tmp_path, [[0, 0, 0], [1, 0, 0]])
    assert _temporal_validation(valid, "rmsd").status.value == "SUCCESS"
    for change in ("missing_policy", "unknown_policy", "missing_assessment", "incomplete_assessment"):
        definition = deepcopy(valid)
        if change == "missing_policy":
            del definition["policy"]
        elif change == "unknown_policy":
            definition["policy"] = "UNREVIEWED_LIGAND_TEMPORAL_POLICY"
        elif change == "missing_assessment":
            del definition["temporal_unwrap_assessment"]
        else:
            del definition["temporal_unwrap_assessment"]["minimum_image_step"]
        for analysis in ("rmsd", "rmsf"):
            result = _temporal_validation(definition, analysis)
            assert result.status.value == "INVALID", change
            assert result.code == "LIGAND_TEMPORAL_ASSESSMENT_INVALID", change


def test_temporal_sparse_cadence_changes_two_frame_risk_without_velocity(tmp_path: Path):
    from copy import deepcopy

    (tmp_path / "short").mkdir()
    (tmp_path / "long").mkdir()
    _short_topology, short = _temporal_ligand_result(
        tmp_path / "short", [[0, 0, 0], [1, 0, 0]], times=[0.0, 10.0],
    )
    _long_topology, long = _temporal_ligand_result(
        tmp_path / "long", [[0, 0, 0], [1, 0, 0]], times=[0.0, 10_000.0],
    )
    assert short["temporal_unwrap_assessment"]["status"] == "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION"
    assessment = long["temporal_unwrap_assessment"]
    assert assessment["status"] == "SUSPECT"
    assert assessment["code"] == "LIGAND_TEMPORAL_ALIAS_RISK"
    assert assessment["policy_version"]
    assert assessment["sampling_interval"]["median_ps"] == pytest.approx(10_000.0)
    assert "sampling interval" in assessment["risk_frames"][0]["reason"]
    assert assessment["velocity_evidence_available"] is False
    assert assessment["velocity_evidence_used"] is False
    assert short["temporal_unwrap_assessment"]["minimum_image_step"]["max_norm_angstrom"] == pytest.approx(
        assessment["minimum_image_step"]["max_norm_angstrom"], abs=0.01,
    )
    assert _temporal_validation(long, "rmsd").code == "LIGAND_TEMPORAL_ALIAS_RISK"
    hidden_risk = deepcopy(long)
    hidden_assessment = hidden_risk["temporal_unwrap_assessment"]
    hidden_assessment.update({
        "status": "VALID_UNDER_NEAREST_IMAGE_ASSUMPTION",
        "code": "LIGAND_TEMPORAL_NEAREST_IMAGE_ASSUMPTION",
        "confidence": "MODERATE", "risk_frames": [],
    })
    assert _temporal_validation(hidden_risk, "rmsd").code == "LIGAND_TEMPORAL_ASSESSMENT_INVALID"


def test_temporal_comparison_requires_complete_matching_current_assessment(tmp_path: Path):
    from copy import deepcopy
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility
    from analysis.periodic_assembly import ligand_temporal_assessment_error

    _topology, image = _temporal_ligand_result(tmp_path, [[0, 0, 0], [1, 0, 0]])

    def source(definition):
        return SeriesSource(
            key=MetricSeriesKey("ligand_rmsd", "Ligand_A", None, "nm"),
            path=tmp_path / "ligand.xvg",
            series=NumericSeries((0.0, 10.0), (0.0, 0.1), "Time (ps)", "nm"),
            provenance={"parameters": {"ligand_image_definition": definition}},
        )

    assert _compatibility(source(image), source(deepcopy(image)))[1] is None
    for mutation in ("missing_policy", "unknown_policy", "missing_assessment", "incomplete_assessment"):
        changed = deepcopy(image)
        if mutation == "missing_policy":
            del changed["policy"]
        elif mutation == "unknown_policy":
            changed["policy"] = "UNREVIEWED_POLICY"
        elif mutation == "missing_assessment":
            del changed["temporal_unwrap_assessment"]
        else:
            del changed["temporal_unwrap_assessment"]["sampling_interval"]
        assert _compatibility(source(changed), source(deepcopy(changed)))[1] is not None, mutation

    for field in ("minimum_image_step", "sampling_interval", "nearest_image_continuity_assumption", "risk_frames", "confidence"):
        changed = deepcopy(image)
        assessment = changed["temporal_unwrap_assessment"]
        if field == "minimum_image_step":
            step = assessment[field]["per_frame"][0]
            step["norm_angstrom"] += 0.01
            step["nearest_to_alternative_ratio"] = (
                step["norm_angstrom"] / step["nearest_alternative_norm_angstrom"]
            )
            assessment[field]["max_norm_angstrom"] = step["norm_angstrom"]
        elif field == "sampling_interval":
            assessment[field]["intervals_ps"][0] += 1.0
            assessment[field]["median_ps"] += 1.0
            assessment["minimum_image_step"]["per_frame"][0]["sampling_interval_ps"] += 1.0
        elif field == "nearest_image_continuity_assumption":
            assessment[field] += " changed"
        elif field == "risk_frames":
            assessment[field].append({"frame": 1, "reason": "synthetic changed risk"})
        else:
            assessment[field] = "LOW"
        if field in {"minimum_image_step", "sampling_interval"}:
            assert ligand_temporal_assessment_error(changed) is None
        assert _compatibility(source(image), source(changed))[1] is not None, field


def test_temporal_comparison_rejects_equal_truncated_three_frame_assessments(tmp_path: Path):
    from copy import deepcopy
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource, _compatibility

    _topology, complete = _temporal_ligand_result(
        tmp_path, [[0, 0, 0], [1, 0, 0], [2, 0, 0]], times=[0.0, 10.0, 20.0],
    )

    def source(definition):
        return SeriesSource(
            key=MetricSeriesKey("ligand_rmsd", "Ligand_A", None, "nm"),
            path=tmp_path / "ligand.xvg",
            series=NumericSeries((0.0, 10.0, 20.0), (0.0, 0.1, 0.2), "Time (ps)", "nm"),
            provenance={"parameters": {"ligand_image_definition": definition}},
        )

    assert _compatibility(source(complete), source(deepcopy(complete)))[1] is None
    truncated = deepcopy(complete)
    assessment = truncated["temporal_unwrap_assessment"]
    assessment["minimum_image_step"]["per_frame"].pop()
    assessment["sampling_interval"]["intervals_ps"].pop()
    assert len(assessment["minimum_image_step"]["per_frame"]) == 1
    assert truncated["time_evidence"]["frame_count"] == 3
    assert _compatibility(source(truncated), source(deepcopy(truncated)))[1] is not None
