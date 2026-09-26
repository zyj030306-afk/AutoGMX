from __future__ import annotations

import pytest
from pathlib import Path
from types import SimpleNamespace

from analysis.metric_pbc import resolve_metric_pbc_policy
from analysis.scientific_validation import validate_scientific_evidence
from analysis.standard import run_standard_analyses
from analysis.standalone import ALL_ANALYSES


def _modern_boolean_options() -> dict[str, object]:
    toggle = lambda name: {
        "toggle_supported": True,
        "default": True,
        "positive_flag": f"-{name}",
        "negative_flag": f"-no{name}",
    }
    return {
        "gromacs_version": "2026.2",
        "boolean_options": {
            "mindist": {"pbc": toggle("pbc")},
            "distance": {"pbc": toggle("pbc"), "rmpbc": toggle("rmpbc")},
            "hbond": {"pbc": toggle("pbc"), "rmpbc": toggle("rmpbc")},
            "sasa": {"pbc": toggle("pbc"), "rmpbc": toggle("rmpbc")},
        },
    }


def test_periodic_contact_fixture_and_metric_flags() -> None:
    box_length_nm = 3.0
    receptor_x_nm, ligand_x_nm = 0.05, 2.95
    direct_distance_nm = abs(ligand_x_nm - receptor_x_nm)
    minimum_image_nm = min(direct_distance_nm, box_length_nm - direct_distance_nm)
    assert direct_distance_nm == pytest.approx(2.90)
    assert minimum_image_nm == pytest.approx(0.10)
    assert minimum_image_nm < 0.45 < direct_distance_nm

    policy = resolve_metric_pbc_policy(
        "contacts", "mindist", _modern_boolean_options(),
    )
    assert policy.trajectory_role == "geometry"
    assert policy.minimum_image_policy == "enabled"
    assert policy.actual_flags == ("-pbc",)
    assert "-nopbc" not in policy.actual_flags


def test_modern_distance_and_hbond_keep_measurement_pbc() -> None:
    features = _modern_boolean_options()
    for metric, subcommand in (("distance", "distance"), ("hbond", "hbond"), ("sasa", "sasa")):
        policy = resolve_metric_pbc_policy(metric, subcommand, features)
        assert policy.trajectory_role == (
            "SASAAnalysisTrajectory" if metric == "sasa" else "geometry"
        )
        assert policy.actual_flags == ("-normpbc", "-pbc")
        assert policy.measurement_pbc_policy == "enabled"


def test_legacy_hbond_does_not_receive_modern_pbc_flags() -> None:
    policy = resolve_metric_pbc_policy(
        "hbond", "hbond-legacy",
        {"gromacs_version": "2020.3", "hbond_backend": "legacy-subcommand", "boolean_options": {}},
    )
    assert policy.actual_flags == ()
    assert policy.measurement_pbc_policy == "backend_intrinsic_unverified"


@pytest.mark.parametrize(
    ("role", "argv", "expected"),
    (
        ("aligned", ["gmx", "mindist", "-f", "md_fit.xtc", "-pbc"], "CONTACT_PBC_DEFINITION_INVALID"),
        ("geometry", ["gmx", "mindist", "-f", "md_center.xtc", "-nopbc"], "CONTACT_PBC_DEFINITION_INVALID"),
        ("geometry", ["gmx", "mindist", "-f", "md_center.xtc", "-pbc"], "VALIDATION_PASS"),
    ),
)
def test_contact_validator_checks_role_and_actual_measurement_pbc(
    role: str, argv: list[str], expected: str,
) -> None:
    evidence = {
        "parameters": {
            "atom_basis": "heavy-atom",
            "heavy_groups_available": True,
            "trajectory_role": role,
            "minimum_image_pbc": True,
            "metric_pbc_policy": {
                "metric": "contacts",
                "trajectory_role": "geometry",
                "measurement_pbc_policy": "enabled",
                "minimum_image_policy": "enabled",
            },
            "actual_command": {"argv": argv, "subcommand": "mindist"},
        }
    }
    result = validate_scientific_evidence("contacts", evidence)
    assert result.code == expected
    assert result.allows_scientific_interpretation == (expected == "VALIDATION_PASS")


class _Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), **_kwargs):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        for raw in expected_outputs:
            path = Path(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("0 0.1\n1 0.2\n", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_geometry_metric_commands_and_provenance_share_the_actual_policy(tmp_path: Path) -> None:
    tpr, geometry, aligned, index = (
        tmp_path / name for name in ("md.tpr", "md_center.xtc", "md_fit.xtc", "index.ndx")
    )
    for path in (tpr, geometry, aligned):
        path.write_bytes(b"synthetic input")
    index.write_text(
        "[ System ]\n1 2 3 4 5 6\n[ Protein ]\n1 2 3\n"
        "[ Backbone ]\n1 2\n[ Complex ]\n1 2 3 4 5 6\n"
        "[ Ligand_LIG ]\n4 5 6\n[ Receptor_Heavy ]\n1 2 3\n"
        "[ Ligand_LIG_Heavy ]\n4 5 6\n"
        "[ Solute ]\n1 2 3 4 5 6\n[ Solvent_and_ions ]\n"
        "[ Primary_Ligand ]\n4 5 6\n[ Selected_Complex ]\n1 2 3 4 5 6\n"
        "[ Molecular_Complex ]\n1 2 3 4 5 6\n[ Molecular_Complex_Cofactors ]\n"
        "[ SASA_Surface ]\n1 2 3 4 5 6\n[ SASA_Selected_Ligands ]\n4 5 6\n"
        "[ SASA_Bound_Components ]\n[ SASA_Bulk_Water ]\n",
        encoding="ascii",
    )
    groups = {
        "System": 0, "Protein": 1, "Backbone": 2, "Complex": 3,
        "Ligand_LIG": 4, "Receptor_Heavy": 5, "Ligand_LIG_Heavy": 6,
    }
    import hashlib
    from analysis.sasa_surface import audit_sasa_surface
    surface_definition = audit_sasa_surface(index, required_ligand_groups=("Ligand_LIG",))
    geometry_hash = hashlib.sha256(geometry.read_bytes()).hexdigest()
    options = {name: False for name in ALL_ANALYSES}
    options.update({
        "distance": True, "contacts": True, "hbond": True, "sasa": True,
        "geometry_analysis_trajectory": str(geometry),
        "sasa_analysis_trajectory": str(geometry),
        "sasa_spatial_definition": {
            "status": "VALID", "code": "PERIODIC_ASSEMBLY_VALID",
            "trajectory_role": "SASAAnalysisTrajectory", "fitting_applied": False,
            "box_preserved": True, "atom_order_preserved": True,
            "membership_sha256": surface_definition["surface_membership_sha256"],
            "surface_atom_count": surface_definition["surface_atom_count"],
            "component_atom_counts": {"Protein": 3, "Ligand_LIG": 3},
            "anchor_components": [{"component_id": "Protein", "atom_indices": [1, 2, 3]}],
            "components": [{"component_id": "Ligand_LIG", "atom_indices": [4, 5, 6]}],
            "parent_role": "geometry", "parent_sha256": geometry_hash,
            "continuity_validation": {"status": "VALID", "jump_diagnostics": [{
                "frame": 1, "time_ps": 10.0, "component": "Ligand_LIG", "periodic_image_jump": False,
                "box_vectors_angstrom": [[30.0, 0, 0], [0, 30.0, 0], [0, 0, 30.0]],
                "raw_relative_displacement_angstrom": [0.1, 0, 0],
                "minimum_image_displacement_angstrom": [0.1, 0, 0],
            }]},
            "time_evidence": {"frame_count": 2, "time_axis_status": "strictly_increasing"},
            "internal_geometry_status": "VALID",
            "assembly_policy": {"policy": "multi_component_bound_complex"},
            "geometry_validation_status": "VALID",
        },
        "trajectory_role_evidence": {
            "SASAAnalysisTrajectory": {
                "role": "SASAAnalysisTrajectory", "path": str(geometry),
                "sha256": "s" * 64, "parent_role": "geometry",
                "parent_sha256": geometry_hash,
            },
        },
        "trajectory_preprocessed_time_range": True,
        "gromacs_analysis_features": {
            **_modern_boolean_options(),
            "hbond_backend": "modern-selection",
            "hbond_legacy_available": False,
        },
    })
    runner = _Runner()

    result = run_standard_analyses(
        "gmx", tpr, aligned, None, index, tmp_path / "analysis", groups, options, runner,
    )

    commands = [
        call for call in runner.calls
        if len(call) > 1 and call[1] in {"distance", "mindist", "hbond", "sasa"}
    ]
    # This fixture writes placeholder bytes, not a readable topology or
    # trajectory. V11 must reject SASA before a command can run; valid SASA
    # command routing is exercised with materialized fixtures in V10/V11 tests.
    assert {call[1] for call in commands} == {"distance", "mindist", "hbond"}
    for call in commands:
        assert call[call.index("-f") + 1] == str(geometry)
        assert "-pbc" in call
        assert "-nopbc" not in call
    for trace in result["provenance"].values():
        if trace.get("analysis") not in {"distance", "contacts", "hbond"}:
            continue
        parameters = trace["parameters"]
        assert parameters["trajectory_role"] == "geometry"
        assert parameters["metric_pbc_policy"]["measurement_pbc_policy"] == "enabled"
        assert parameters["actual_command"]["argv"] in commands
    sasa_outcomes = [
        item for item in result["analysis_outcomes"] if item.get("analysis") == "sasa"
    ]
    assert sasa_outcomes
    assert all(item["status"] == "invalid" for item in sasa_outcomes)
    assert all(item["scientific_validation"]["status"] == "INVALID" for item in sasa_outcomes)
    contacts = [
        trace for trace in result["provenance"].values()
        if trace.get("analysis") == "contacts"
    ]
    assert contacts
    assert all(trace["parameters"]["contact_definition"]["minimum_image_pbc"] for trace in contacts)
