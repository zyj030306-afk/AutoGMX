"""Shared builders for selected-residue analysis tests (AutoGMX 0.6.01)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import sys
from types import ModuleType

import numpy as np

from analysis.residue_dynamics import (
    ReferenceFrameRequest,
    RESIDUE_DYNAMICS_REVISION,
    ResidueDynamicsRequest,
    ResidueDynamicsResult,
    ResolvedReference,
    _OUTPUT_SCHEMA_VERSION,
)
from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry


def write_selected_residue_csvs(tmp_path: Path) -> Path:
    """Write deterministic canonical-nm residue data plus one stale CSV key."""

    root = tmp_path / "selected_residues"
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    identities = (
        ("residue:10", "A", "SER", 10),
        ("residue:210", "B", "TYR", 210),
    )
    timeseries: list[dict[str, object]] = []
    for key, chain, resname, resid in identities:
        for frame, (time_ns, rmsd_nm) in enumerate(
            ((0.0, 0.10), (1.0, 0.13), (2.0, 0.09))
        ):
            timeseries.append(
                {
                    "frame_index": frame,
                    "frame_number": frame + 1,
                    "time_ps": time_ns * 1000.0,
                    "time_ns": time_ns,
                    "residue_key": key,
                    "chain_label": chain,
                    "resname": resname,
                    "resid": resid,
                    "rmsd_nm": rmsd_nm,
                    "rmsd_angstrom": rmsd_nm * 10.0,
                }
            )

    rmsf: list[dict[str, object]] = []
    for ordinal, (key, chain, resname, resid) in enumerate(identities):
        atom_values = (
            (ordinal * 100 + 4, "CA", 0.02),
            (ordinal * 100 + 8, "CB", 0.04),
        )
        for atom_index, atom_name, rmsf_nm in atom_values:
            rmsf.append(
                {
                    "residue_key": key,
                    "chain_label": chain,
                    "resname": resname,
                    "resid": resid,
                    "atom_index": atom_index,
                    "atom_name": atom_name,
                    "row_type": "atom",
                    "rmsf_nm": rmsf_nm,
                    "rmsf_angstrom": rmsf_nm * 10.0,
                }
            )
        rmsf.append(
            {
                "residue_key": key,
                "chain_label": chain,
                "resname": resname,
                "resid": resid,
                "atom_index": "",
                "atom_name": "__RESIDUE_RMS__",
                "row_type": "residue_summary",
                "rmsf_nm": 0.03,
                "rmsf_angstrom": 0.30,
            }
        )

    for frame, time_ns in enumerate((0.0, 1.0, 2.0)):
        timeseries.append(
            {
                "frame_index": frame,
                "frame_number": frame + 1,
                "time_ps": time_ns * 1000.0,
                "time_ns": time_ns,
                "residue_key": "residue:stale",
                "chain_label": "Z",
                "resname": "GLY",
                "resid": 999,
                "rmsd_nm": 9.9,
                "rmsd_angstrom": 99.0,
            }
        )
    rmsf.append(
        {
            "residue_key": "residue:stale",
            "chain_label": "Z",
            "resname": "GLY",
            "resid": 999,
            "atom_index": 9999,
            "atom_name": "CA",
            "row_type": "atom",
            "rmsf_nm": 9.9,
            "rmsf_angstrom": 99.0,
        }
    )

    def write_rows(path: Path, rows: list[dict[str, object]]) -> None:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    write_rows(data / "selected_residue_timeseries.csv", timeseries)
    write_rows(data / "selected_residue_rmsf.csv", rmsf)
    (root / "selection_manifest.json").write_text(
        json.dumps(
            {
                "schema_version": _OUTPUT_SCHEMA_VERSION,
                "analysis_revision": RESIDUE_DYNAMICS_REVISION,
                "status": "complete",
                "requested_metrics": ["rmsd", "rmsf"],
                "successful_metrics": ["rmsd", "rmsf"],
                "selected_keys": ["residue:10", "residue:210"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return root


class _FakeTimestep:
    def __init__(self, frame: int, time: float) -> None:
        self.frame = frame
        self.time = time


class _FakeAtomGroup:
    def __init__(self, universe: "_FakeUniverse", indices) -> None:
        self._universe = universe
        self.indices = np.asarray(indices, dtype=int)

    def __len__(self) -> int:
        return len(self.indices)

    @property
    def n_atoms(self) -> int:
        return len(self)

    @property
    def positions(self) -> np.ndarray:
        return self._universe.frames[
            self._universe.frame, self.indices
        ].copy()

    @property
    def names(self) -> np.ndarray:
        return self._universe.names[self.indices].copy()

    def __getitem__(self, indices):
        selected = self.indices[np.asarray(indices)]
        return _FakeAtomGroup(self._universe, np.atleast_1d(selected))


class _FakeTrajectory:
    def __init__(self, universe: "_FakeUniverse", times: np.ndarray) -> None:
        self._universe = universe
        self.times = np.asarray(times, dtype=float)
        self.visits: list[int] = []

    def __len__(self) -> int:
        return len(self.times)

    @property
    def ts(self) -> _FakeTimestep:
        frame = self._universe.frame
        return _FakeTimestep(frame, float(self.times[frame]))

    def __getitem__(self, frame: int) -> _FakeTimestep:
        frame = int(frame)
        if frame < 0 or frame >= len(self):
            raise IndexError(frame)
        self._universe.frame = frame
        self.visits.append(frame)
        return self.ts

    def rewind(self) -> None:
        self._universe.frame = 0


class _FakeUniverse:
    def __init__(
        self,
        frames: np.ndarray,
        times: np.ndarray,
        names: tuple[str, ...],
    ) -> None:
        self.frames = np.asarray(frames, dtype=float)
        self.names = np.asarray(names, dtype=object)
        self.frame = 0
        self.atoms = _FakeAtomGroup(self, np.arange(self.frames.shape[1]))
        self.trajectory = _FakeTrajectory(self, times)


def install_fake_mdanalysis(
    monkeypatch,
    frames: np.ndarray,
    times: np.ndarray,
    names: tuple[str, ...] = ("N", "CA", "C", "O", "N", "CA", "OG"),
) -> _FakeUniverse:
    universe = _FakeUniverse(frames, times, names)
    module = ModuleType("MDAnalysis")
    module.Universe = lambda *_args, **_kwargs: universe  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MDAnalysis", module)
    return universe


def make_frames(count: int = 5) -> np.ndarray:
    base = np.asarray(
        [
            [0.0, 0.0, 0.0],
            [2.0, 0.0, 0.0],
            [0.0, 3.0, 0.0],
            [0.0, 0.0, 4.0],
            [1.0, 1.0, 1.0],
            [1.5, 1.0, 1.0],
            [1.0, 1.5, 1.0],
        ],
        dtype=float,
    )
    frames = np.repeat(base[None, :, :], count, axis=0)
    for frame_index in range(count):
        frames[frame_index, 4:, 0] += float(frame_index)
    return frames


def make_catalog() -> ResidueCatalog:
    backbone = ResidueCatalogEntry(
        "residue:0",
        "A",
        "A",
        "A",
        1,
        "",
        "ALA",
        0,
        (0, 1, 2, 3),
        (0, 1, 2, 3),
        ("N", "CA", "C", "O"),
        (14.0, 12.0, 12.0, 16.0),
        (),
    )
    selected = ResidueCatalogEntry(
        "residue:1",
        "A",
        "A",
        "A",
        2,
        "",
        "SER",
        1,
        (4, 5, 6),
        (4, 5, 6),
        ("N", "CA", "OG"),
        (14.0, 12.0, 16.0),
        (),
    )
    return ResidueCatalog((backbone, selected), 7, "segid", None)


def make_request(tmp_path: Path, **changes) -> ResidueDynamicsRequest:
    values = dict(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "viewer_full.xtc",
        catalog=make_catalog(),
        selected_keys=("residue:1",),
        reference=ReferenceFrameRequest(),
        output_dir=tmp_path / "selected_residues",
        fit_group_indices=(("Backbone", (0, 1, 2, 3)),),
    )
    values.update(changes)
    return ResidueDynamicsRequest(**values)


def make_rmsd_result() -> ResidueDynamicsResult:
    return ResidueDynamicsResult(
        reference=ResolvedReference(0, 1, 0.0, "first", None, 0.0),
        alignment_group="Backbone",
        timeseries_rows=(
            {
                "frame_index": 0,
                "frame_number": 1,
                "time_ps": 0.0,
                "time_ns": 0.0,
                "residue_key": "residue:1",
                "chain_label": "A",
                "resname": "SER",
                "resid": 2,
                "rmsd_nm": 0.1,
            },
        ),
        rmsf_rows=(),
        warnings=(),
        metadata={
            "requested_metrics": ["rmsd"],
            "start_ns": 0.0,
            "end_ns": None,
            "max_analysis_frames": 0,
            "frame_count": 1,
            "trajectory_frame_count": 1,
            "selected_frame_indices": [0],
            "selected_keys": ["residue:1"],
            "selected_residues": [
                {
                    "key": "residue:1",
                    "chain_label": "A",
                    "resname": "SER",
                    "resid": 2,
                }
            ],
        },
    )


def make_analysis_page(monkeypatch):
    from PySide6.QtWidgets import QApplication

    from app.gui.main_window import AnalysisPage

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        AnalysisPage, "_check_analysis_environment", lambda _self: None
    )
    monkeypatch.setattr(AnalysisPage, "_scan_vmd", lambda _self: None)
    return AnalysisPage()


def make_workflow_request(tmp_path: Path, **changes):
    from analysis.residue_workflow import SelectedResidueWorkflowRequest

    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    values = dict(
        topology=topology,
        trajectory=trajectory,
        coordinates=None,
        ligand_resnames=(),
        catalog=make_catalog(),
        selected_keys=("residue:1",),
        reference=ReferenceFrameRequest(),
        topology_fingerprint=(str(topology.resolve()), 3, "test-hash"),
        active_vmd_pid=None,
        active_vmd_mode=None,
        active_vmd_signature=None,
        active_vmd_manifest=None,
        active_vmd_topology_fingerprint=None,
        output_dir=tmp_path / "analysis_standalone",
        gmx="gmx",
        multimer_mode=False,
        detected_protein_chain_count=2,
        multimer_detection_source="test",
        metrics=("rmsd",),
        start_ns=10.0,
        end_ns=20.0,
        max_analysis_frames=500,
        analyze_interactions=False,
    )
    values.update(changes)
    return SelectedResidueWorkflowRequest(**values)
