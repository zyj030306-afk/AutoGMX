"""Focused V12 regression tests for planned geometry trajectory roles."""

from pathlib import Path

import pytest

from analysis.plan import planned_metric_definitions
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
