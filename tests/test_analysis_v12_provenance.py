"""Focused V12 regression tests for planned geometry trajectory roles."""

from pathlib import Path

import pytest

from analysis.plan import planned_metric_definitions
from analysis.scientific_validation import validate_scientific_evidence
from analysis.trajectory_roles import AnalysisTrajectoryRouter


GEOMETRY_METRICS = (
    "distance",
    "contacts",
    "hbond",
    "secondary_structure",
    "residue_contact_matrix",
)


@pytest.mark.parametrize("metric", GEOMETRY_METRICS)
def test_planned_geometry_metrics_retain_geometry_role_and_trajectory(tmp_path: Path, metric: str):
    geometry = tmp_path / "geometry.xtc"
    aligned = tmp_path / "aligned.xtc"
    router = AnalysisTrajectoryRouter(geometry=geometry, aligned=aligned)

    planned = planned_metric_definitions(
        [metric],
        index=tmp_path / "analysis.ndx",
        ligand_groups=["Ligand_A"],
        capabilities={"features": {}},
        contact_cutoff_nm=0.35,
        contact_atom_basis="heavy-atom",
    )

    assert planned["metric_trajectory_role"][metric] == "geometry"
    assert router.role_for(metric) == "geometry"
    assert router.trajectory_for(metric) == geometry

    evidence = {
        "fit": {"applied": False, "group": None, "reference": None},
        "trajectory_policy": {
            "metric_trajectory_role": "geometry",
            "metric_trajectory_path": str(geometry),
        },
        "parameters": {
            "trajectory_role": "geometry",
            "trajectory_path": str(geometry),
            "fit_applied": False,
            "fit_group": None,
            "fit_reference": None,
            "trajectory_definition": {
                "role": "geometry",
                "fitting_applied": False,
            },
            "actual_command": {
                "argv": ["gmx", metric, "-f", str(geometry)],
            },
        },
    }
    assert validate_scientific_evidence(
        "trajectory_role_provenance", evidence,
    ).status.value == "SUCCESS"


@pytest.mark.parametrize("metric", ("rmsd", "pca"))
def test_aligned_metrics_retain_fit_provenance_and_command_path(tmp_path: Path, metric: str):
    aligned = tmp_path / "aligned.xtc"
    evidence = {
        "fit": {"applied": True, "group": "Backbone", "reference": "first analyzed frame"},
        "trajectory_policy": {
            "metric_trajectory_role": "aligned",
            "metric_trajectory_path": str(aligned),
        },
        "parameters": {
            "trajectory_role": "aligned",
            "trajectory_path": str(aligned),
            "fit_applied": True,
            "trajectory_definition": {
                "role": "aligned",
                "fitting_applied": True,
                "fit_group": "Backbone",
                "fit_reference": "first analyzed frame",
            },
            "actual_command": {
                "argv": ["gmx", metric, "-f", str(aligned), "-fit", "rot+trans"],
            },
        },
    }
    assert validate_scientific_evidence(
        "trajectory_role_provenance", evidence,
    ).status.value == "SUCCESS"
