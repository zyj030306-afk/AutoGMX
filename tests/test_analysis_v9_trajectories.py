from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.trajectory import preprocess_trajectory
from analysis.trajectory_roles import AnalysisTrajectoryRouter


class _Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(), **_kwargs):
        argv = [str(item) for item in command]
        self.calls.append(argv)
        for raw in expected_outputs:
            path = Path(raw)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic trajectory fixture")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_geometry_precedes_and_owns_aligned_trajectory(tmp_path: Path, monkeypatch) -> None:
    tpr, raw, index = (tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx"))
    tpr.write_bytes(b"tpr")
    raw.write_bytes(b"raw trajectory")
    index.write_text("[ System ]\n1 2\n[ Complex ]\n1 2\n[ Backbone ]\n1 2\n", encoding="ascii")
    monkeypatch.setattr(
        "analysis.trajectory.capture_effective_first_frame",
        lambda *_args, **_kwargs: tmp_path / "first-frame.json",
    )
    runner = _Runner()

    processed = preprocess_trajectory(
        "gmx", tpr, raw, index, tmp_path / "processed",
        {"System": 0, "Complex": 1, "Backbone": 2, "Solute": 1},
        runner,
        capture_effective_reference=True,
    )

    assert processed["geometry"] == processed["centered"]
    assert processed["aligned"] == processed["fitted"]
    fit = next(call for call in runner.calls if "rot+trans" in call)
    assert fit[fit.index("-f") + 1] == str(processed["geometry"])
    assert all("rot+trans" not in call for call in runner.calls[:runner.calls.index(fit)])
    roles = processed["trajectory_roles"]
    assert roles["geometry"]["sha256"] == hashlib.sha256(
        Path(processed["geometry"]).read_bytes()
    ).hexdigest()
    assert roles["aligned"]["parent_sha256"] == roles["geometry"]["sha256"]
    assert roles["geometry"]["source_sha256"] == hashlib.sha256(raw.read_bytes()).hexdigest()
    assert processed["reference_roles"]["rmsd_reference"] == "effective_analysis_trajectory_frame_0"


def test_router_assigns_geometry_and_aligned_metrics(tmp_path: Path) -> None:
    geometry = tmp_path / "md_center.xtc"
    aligned = tmp_path / "md_fit.xtc"
    sasa = tmp_path / "sasa_analysis.trr"
    relative = tmp_path / "ligand_relative.xtc"
    router = AnalysisTrajectoryRouter(
        geometry=geometry, aligned=aligned, sasa=sasa,
        receptor_relative_ligand=relative,
    )

    for metric in ("distance", "contacts", "hbond"):
        assert router.trajectory_for(metric) == geometry
        assert router.role_for(metric) == "geometry"
    assert router.trajectory_for("sasa") == sasa
    assert router.role_for("sasa") == "SASAAnalysisTrajectory"
    assert router.trajectory_for("ligand_pose_rmsd") == relative
    assert router.role_for("ligand_positional_rmsf") == "ReceptorRelativeLigandTrajectory"
    for metric in ("rmsd", "rmsf", "pca", "dccm", "fel"):
        assert router.trajectory_for(metric) == aligned
        assert router.role_for(metric) == "aligned"
    with pytest.raises(ValueError, match="missing geometry trajectory"):
        AnalysisTrajectoryRouter(geometry=None, aligned=aligned).trajectory_for("contacts")
    with pytest.raises(ValueError, match="missing SASAAnalysisTrajectory trajectory"):
        AnalysisTrajectoryRouter(geometry=geometry, aligned=aligned).trajectory_for("sasa")
