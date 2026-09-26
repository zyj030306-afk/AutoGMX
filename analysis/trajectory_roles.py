"""Scientific trajectory roles for standard Analysis observables."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


METRIC_TRAJECTORY_ROLES = {
    "distance": "geometry",
    "contacts": "geometry",
    "hbond": "geometry",
    "sasa": "SASAAnalysisTrajectory",
    "ligand_pose_rmsd": "ReceptorRelativeLigandTrajectory",
    "ligand_positional_rmsf": "ReceptorRelativeLigandTrajectory",
    "residue_contact_matrix": "geometry",
    "secondary_structure": "geometry",
    "rmsd": "aligned",
    "rmsf": "aligned",
    "pca": "aligned",
    "dccm": "aligned",
    "fel": "aligned",
    "free_energy_landscape": "aligned",
    "free_energy_basins": "aligned",
    "gyration": "aligned",
    "clustering": "aligned",
    "trajectory_animation": "aligned",
}


@dataclass(frozen=True)
class AnalysisTrajectoryRouter:
    geometry: Path | None
    aligned: Path | None
    sasa: Path | None = None
    receptor_relative_ligand: Path | None = None

    def role_for(self, metric: str) -> str:
        try:
            return METRIC_TRAJECTORY_ROLES[str(metric)]
        except KeyError as exc:
            raise ValueError(f"No scientific trajectory role for {metric!r}") from exc

    def trajectory_for(self, metric: str) -> Path:
        role = self.role_for(metric)
        path = {
            "geometry": self.geometry,
            "aligned": self.aligned,
            "SASAAnalysisTrajectory": self.sasa,
            "ReceptorRelativeLigandTrajectory": self.receptor_relative_ligand,
        }.get(role)
        if path is None:
            raise ValueError(f"missing {role} trajectory for {metric}")
        return Path(path)
