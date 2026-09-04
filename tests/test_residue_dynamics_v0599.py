"""Streaming selected-residue numerical analysis (AutoGMX 0.5.99)."""

from __future__ import annotations

import csv
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
from types import ModuleType

import numpy as np
import pytest

import analysis.residue_dynamics as residue_dynamics_module
from analysis.residue_dynamics import (
    RESIDUE_DYNAMICS_REVISION,
    ReferenceFrameRequest,
    ResidueDynamicsRequest,
    ResidueDynamicsResult,
    ResolvedReference,
    analyze_selected_residues,
    build_residue_dynamics_signature,
    calculate_dihedral_degrees,
    kabsch_transform,
    load_valid_residue_dynamics_cache,
    resolve_reference_frame,
    run_residue_dynamics,
    unwrap_degrees,
    write_residue_dynamics_outputs,
)
from analysis.residue_dynamics_plotting import plot_residue_dynamics
from analysis.residue_selection import (
    DihedralDefinition,
    ResidueCatalog,
    ResidueCatalogEntry,
)
from workflow.errors import ValidationError, WorkflowCancelled


class _FakeTS:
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
        return self._universe._frames[self._universe._frame, self.indices].copy()

    @property
    def names(self) -> np.ndarray:
        return self._universe._names[self.indices].copy()

    def __getitem__(self, indices):
        selected = self.indices[np.asarray(indices)]
        return _FakeAtomGroup(self._universe, np.atleast_1d(selected))


class _FakeTrajectory:
    def __init__(self, universe: "_FakeUniverse", times: np.ndarray) -> None:
        self._universe = universe
        self._times = np.asarray(times, dtype=float)
        self.visits: list[int] = []

    def __len__(self) -> int:
        return len(self._times)

    @property
    def n_frames(self) -> int:
        return len(self)

    @property
    def ts(self) -> _FakeTS:
        frame = self._universe._frame
        return _FakeTS(frame, float(self._times[frame]))

    def __getitem__(self, frame: int) -> _FakeTS:
        frame = int(frame)
        if frame < 0 or frame >= len(self):
            raise IndexError(frame)
        self._universe._frame = frame
        self.visits.append(frame)
        return self.ts

    def rewind(self) -> None:
        self._universe._frame = 0


class _FakeUniverse:
    def __init__(self, frames: np.ndarray, times: np.ndarray, names: tuple[str, ...]) -> None:
        self._frames = np.asarray(frames, dtype=float)
        self._names = np.asarray(names, dtype=object)
        self._frame = 0
        self.atoms = _FakeAtomGroup(self, np.arange(self._frames.shape[1]))
        self.trajectory = _FakeTrajectory(self, np.asarray(times, dtype=float))


def _install_fake_mdanalysis(
    monkeypatch: pytest.MonkeyPatch,
    universe: _FakeUniverse,
) -> list[tuple[object, object, dict[str, object]]]:
    calls: list[tuple[object, object, dict[str, object]]] = []
    module = ModuleType("MDAnalysis")

    def factory(topology, trajectory, **kwargs):
        calls.append((topology, trajectory, dict(kwargs)))
        return universe

    module.Universe = factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MDAnalysis", module)
    return calls


def _entry(
    residue_index: int,
    atom_indices: tuple[int, ...],
    atom_names: tuple[str, ...],
    *,
    masses: tuple[float | None, ...] | None = None,
    dihedrals: tuple[DihedralDefinition, ...] = (),
    chain: str = "A",
    resid: int | None = None,
) -> ResidueCatalogEntry:
    if masses is None:
        masses = tuple(12.0 for _ in atom_indices)
    return ResidueCatalogEntry(
        key=f"residue:{residue_index}",
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=residue_index + 1 if resid is None else resid,
        insertion_code="",
        resname="SER",
        residue_index=residue_index,
        atom_indices=atom_indices,
        heavy_atom_indices=atom_indices,
        atom_names=atom_names,
        atom_masses=masses,
        dihedrals=dihedrals,
    )


def _request(
    tmp_path: Path,
    catalog: ResidueCatalog,
    selected_keys: tuple[str, ...],
    *,
    reference: ReferenceFrameRequest | None = None,
    fit_group_indices=(),
    analyze_interactions: bool = False,
) -> ResidueDynamicsRequest:
    return ResidueDynamicsRequest(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "viewer_full.xtc",
        catalog=catalog,
        selected_keys=selected_keys,
        reference=reference or ReferenceFrameRequest(),
        output_dir=tmp_path / "selected_residues",
        fit_group_indices=fit_group_indices,
        analyze_interactions=analyze_interactions,
    )


def _basic_catalog(selected: ResidueCatalogEntry) -> ResidueCatalog:
    backbone = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    return ResidueCatalog(
        entries=(backbone, selected),
        topology_atom_count=max((*backbone.atom_indices, *selected.atom_indices)) + 1,
        chain_source="segid",
        warning=None,
    )


def test_time_reference_uses_nearest_and_ties_choose_earlier() -> None:
    got = resolve_reference_frame(
        np.array([0.0, 1000.0, 2000.0]),
        ReferenceFrameRequest("time_ns", 1.5),
    )
    assert got.frame_index == 1
    assert got.frame_number == 2
    assert got.time_ps == 1000.0
    assert got.requested_mode == "time_ns"
    assert got.requested_value == 1.5
    assert got.mapping_error_ps == 500.0


def test_first_and_one_based_frame_references() -> None:
    times = np.array([20.0, 40.0, 80.0])
    first = resolve_reference_frame(times, ReferenceFrameRequest())
    second = resolve_reference_frame(times, ReferenceFrameRequest("frame", 2))
    assert (first.frame_index, first.frame_number, first.time_ps) == (0, 1, 20.0)
    assert (second.frame_index, second.frame_number, second.time_ps) == (1, 2, 40.0)


@pytest.mark.parametrize(
    ("times", "ref_request"),
    [
        ([], ReferenceFrameRequest()),
        ([0.0, float("nan")], ReferenceFrameRequest()),
        ([1.0, 0.0], ReferenceFrameRequest()),
        ([0.0], ReferenceFrameRequest("frame", 0)),
        ([0.0], ReferenceFrameRequest("frame", 1.5)),
        ([0.0], ReferenceFrameRequest("frame", 2)),
        ([0.0], ReferenceFrameRequest("time_ns", -0.1)),
        ([0.0], ReferenceFrameRequest("time_ns", float("inf"))),
        ([0.0], ReferenceFrameRequest("time_ns", 1e308)),
        ([0.0], ReferenceFrameRequest("mystery", 1)),
    ],
)
def test_invalid_reference_requests_are_rejected(times, ref_request) -> None:
    with pytest.raises(ValidationError):
        resolve_reference_frame(np.asarray(times, dtype=float), ref_request)


def test_known_dihedral_and_unwrap_crossing() -> None:
    angle = calculate_dihedral_degrees(
        np.array(
            [[1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 1.0, 1.0]]
        )
    )
    assert angle == pytest.approx(90.0)
    assert unwrap_degrees(np.array([170.0, 179.0, -179.0, -170.0])).tolist() == pytest.approx(
        [170.0, 179.0, 181.0, 190.0]
    )


def test_dihedral_degenerate_and_unwrap_nan_segments() -> None:
    assert math.isnan(calculate_dihedral_degrees(np.zeros((4, 3))))
    values = unwrap_degrees(np.array([170.0, -170.0, np.nan, -170.0, 170.0]))
    assert values[:2].tolist() == pytest.approx([170.0, 190.0])
    assert math.isnan(values[2])
    assert values[3:].tolist() == pytest.approx([-170.0, -190.0])
    assert np.isnan(unwrap_degrees(np.array([np.nan, np.nan]))).all()


def test_kabsch_recovers_known_rigid_rotation_translation() -> None:
    reference = np.array(
        [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 3.0]]
    )
    theta = np.deg2rad(37.0)
    rotation = np.array(
        [[np.cos(theta), -np.sin(theta), 0.0], [np.sin(theta), np.cos(theta), 0.0], [0.0, 0.0, 1.0]]
    )
    mobile = reference @ rotation + np.array([4.0, -2.0, 7.0])
    got_rotation, got_translation = kabsch_transform(mobile, reference)
    aligned = mobile @ got_rotation + got_translation
    assert aligned == pytest.approx(reference, abs=1e-12)
    assert np.linalg.det(got_rotation) == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize(
    ("mobile", "reference"),
    [
        (np.zeros((2, 3)), np.zeros((2, 3))),
        (np.zeros((3, 2)), np.zeros((3, 2))),
        (np.zeros((3, 3)), np.zeros((4, 3))),
        (np.full((3, 3), np.nan), np.zeros((3, 3))),
    ],
)
def test_kabsch_rejects_invalid_inputs(mobile, reference) -> None:
    with pytest.raises(ValidationError):
        kabsch_transform(mobile, reference)


def test_kabsch_corrects_reflection_to_a_proper_rotation() -> None:
    mobile = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 3.0]]
    )
    reference = mobile.copy()
    reference[:, 0] *= -1.0
    rotation, _translation = kabsch_transform(mobile, reference)
    assert np.linalg.det(rotation) == pytest.approx(1.0, abs=1e-12)


def test_kabsch_rejects_collinear_fit_coordinates() -> None:
    collinear = np.array(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [3.0, 0.0, 0.0]]
    )
    with pytest.raises(ValidationError, match="共线|退化"):
        kabsch_transform(collinear, collinear)


def test_rigid_motion_is_removed_and_local_motion_is_measured(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(3, (4,), ("CB",), masses=(12.0,))
    catalog = _basic_catalog(selected)
    reference = np.array(
        [[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4], [1, 1, 1]], dtype=float
    )
    moved = reference + np.array([10.0, -2.0, 5.0])
    moved[4] += np.array([1.0, 0.0, 0.0])
    universe = _FakeUniverse(
        np.stack([reference, moved]), np.array([0.0, 1000.0]), ("N", "CA", "C", "O", "CB")
    )
    calls = _install_fake_mdanalysis(monkeypatch, universe)
    progress: list[tuple[str, int, int]] = []

    result = analyze_selected_residues(
        _request(tmp_path, catalog, (selected.key,)),
        progress=lambda message, completed, total: progress.append((message, completed, total)),
    )

    assert calls == [(str(tmp_path / "md.tpr"), str(tmp_path / "viewer_full.xtc"), {})]
    rows = [row for row in result.timeseries_rows if row["residue_key"] == selected.key]
    assert len(rows) == 2
    assert rows[0]["rmsd_nm"] == pytest.approx(0.0, abs=1e-12)
    assert rows[1]["rmsd_nm"] == pytest.approx(0.1)
    assert rows[1]["rmsd_angstrom"] == pytest.approx(1.0)
    assert rows[1]["com_displacement_nm"] == pytest.approx(0.1)
    assert rows[1]["com_displacement_angstrom"] == pytest.approx(1.0)
    assert rows[1]["time_ns"] == pytest.approx(1.0)
    assert result.alignment_group == "Backbone"
    assert result.metadata["frame_count"] == 2
    assert result.metadata["every_stored_frame"] is True
    assert result.metadata["selected_residues"][0]["heavy_atom_indices"] == [4]
    assert result.metadata["reference_request"] == {"mode": "first", "value": None}
    assert result.metadata["resolved_reference"]["frame_number"] == 1
    assert result.metadata["fit_group"]["name"] == "Backbone"
    assert universe.trajectory.visits.count(0) >= 2
    assert universe.trajectory.visits.count(1) >= 2
    assert progress[0][1] == 0
    assert progress[-1][1] == progress[-1][2]
    assert all(0 <= completed <= total for _, completed, total in progress)
    for row in rows:
        assert row["rmsd_angstrom"] == pytest.approx(row["rmsd_nm"] * 10.0)
        assert row["com_displacement_angstrom"] == pytest.approx(
            row["com_displacement_nm"] * 10.0
        )

    atom_row, summary_row = result.rmsf_rows
    assert atom_row["atom_index"] == 4
    assert atom_row["atom_name"] == "CB"
    assert atom_row["rmsf_nm"] == pytest.approx(0.05)
    assert atom_row["rmsf_angstrom"] == pytest.approx(0.5)
    assert summary_row["atom_name"] == "__RESIDUE_RMS__"
    assert summary_row["rmsf_nm"] == pytest.approx(0.05)


def test_mass_weighted_com_and_massless_geometry_fallback_warns_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    weighted = _entry(3, (4, 5), ("CB", "OG"), masses=(1.0, 3.0))
    massless = _entry(4, (6, 7), ("CB", "OG"), masses=(None, 3.0), resid=5)
    backbone = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    catalog = ResidueCatalog(
        entries=(backbone, weighted, massless),
        topology_atom_count=8,
        chain_source="segid",
        warning=None,
    )
    reference = np.array(
        [[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4], [0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]],
        dtype=float,
    )
    moved = reference.copy()
    moved[5, 0] = 2.0
    moved[7, 0] = 2.0
    universe = _FakeUniverse(
        np.stack([reference, moved]),
        np.array([0.0, 10.0]),
        ("N", "CA", "C", "O", "CB", "OG", "CB", "OG"),
    )
    _install_fake_mdanalysis(monkeypatch, universe)

    result = analyze_selected_residues(
        _request(tmp_path, catalog, (weighted.key, massless.key))
    )
    final = {row["residue_key"]: row for row in result.timeseries_rows if row["frame_index"] == 1}
    assert final[weighted.key]["com_displacement_nm"] == pytest.approx(0.15)
    assert final[massless.key]["com_displacement_nm"] == pytest.approx(0.1)
    fallback_warnings = [warning for warning in result.warnings if massless.key in warning and "几何中心" in warning]
    assert len(fallback_warnings) == 1
    assert not any(weighted.key in warning and "几何中心" in warning for warning in result.warnings)


def _dihedral_points(angle_degrees: float) -> np.ndarray:
    theta = np.deg2rad(angle_degrees)
    return np.array(
        [[1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 1.0, 0.0], [np.cos(theta), 1.0, np.sin(theta)]]
    )


def test_phi_psi_chi_columns_and_finite_segment_unwrap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(
        3,
        (4, 5, 6, 7),
        ("N", "CA", "C", "CB"),
        dihedrals=(
            DihedralDefinition("phi", (4, 5, 6, 7)),
            DihedralDefinition("chi1", (4, 5, 6, 7)),
        ),
    )
    catalog = _basic_catalog(selected)
    fit = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4]], dtype=float)
    frames = np.stack(
        [
            np.vstack([fit, _dihedral_points(170.0)]),
            np.vstack([fit, _dihedral_points(-170.0)]),
            np.vstack([fit, np.zeros((4, 3))]),
            np.vstack([fit, _dihedral_points(-170.0)]),
            np.vstack([fit, _dihedral_points(170.0)]),
        ]
    )
    universe = _FakeUniverse(
        frames,
        np.arange(5, dtype=float) * 100.0,
        ("N", "CA", "C", "O", "N", "CA", "C", "CB"),
    )
    _install_fake_mdanalysis(monkeypatch, universe)

    result = analyze_selected_residues(_request(tmp_path, catalog, (selected.key,)))
    rows = list(result.timeseries_rows)
    assert [row["phi_deg"] for row in rows[:2]] == pytest.approx([170.0, -170.0])
    assert [row["phi_unwrapped_deg"] for row in rows[:2]] == pytest.approx([170.0, 190.0])
    assert math.isnan(rows[2]["phi_deg"])
    assert [row["phi_unwrapped_deg"] for row in rows[3:]] == pytest.approx([-170.0, -190.0])
    assert [row["chi1_deg"] for row in rows[:2]] == pytest.approx([170.0, -170.0])
    assert all(math.isnan(row["psi_deg"]) for row in rows)
    assert all(math.isnan(row["chi4_deg"]) for row in rows)
    availability = result.metadata["dihedral_availability"][0]
    assert availability["defined_angles"] == ["phi", "chi1"]
    assert set(availability["missing_angles"]) == {
        "psi", "chi2", "chi3", "chi4",
    }
    assert any("psi" in warning and selected.key in warning for warning in result.warnings)


def test_receptor_then_explicit_solute_alignment_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    receptor_entry = _entry(0, (0, 1, 2), ("CB", "CG", "CD"))
    selected = _entry(3, (3,), ("CE",))
    receptor_catalog = ResidueCatalog(
        entries=(receptor_entry, selected), topology_atom_count=4, chain_source="segid"
    )
    frame = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [1, 1, 1]], dtype=float)
    universe = _FakeUniverse(np.stack([frame]), np.array([0.0]), ("CB", "CG", "CD", "CE"))
    _install_fake_mdanalysis(monkeypatch, universe)
    result = analyze_selected_residues(_request(tmp_path, receptor_catalog, (selected.key,)))
    assert result.alignment_group == "Receptor"

    solute_selected = _entry(3, (3,), ("CE",))
    solute_catalog = ResidueCatalog(
        entries=(solute_selected,), topology_atom_count=5, chain_source="segid"
    )
    solute_frame = np.vstack([frame, [[8, 8, 8]]])
    solute_universe = _FakeUniverse(
        np.stack([solute_frame]), np.array([0.0]), ("CB", "CG", "CD", "CE", "OW")
    )
    _install_fake_mdanalysis(monkeypatch, solute_universe)
    solute_result = analyze_selected_residues(
        _request(
            tmp_path,
            solute_catalog,
            (solute_selected.key,),
            fit_group_indices={"Solute": (0, 1, 2)},
        )
    )
    assert solute_result.alignment_group == "Solute"


def test_degenerate_backbone_falls_back_to_nondegenerate_receptor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    receptor = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "CB"))
    selected = _entry(3, (4,), ("OG",))
    catalog = ResidueCatalog(
        entries=(receptor, selected), topology_atom_count=5, chain_source="segid"
    )
    frame = np.array(
        [[0, 0, 0], [1, 0, 0], [3, 0, 0], [0, 2, 0], [0, 1, 1]],
        dtype=float,
    )
    universe = _FakeUniverse(
        np.stack([frame]), np.array([0.0]), ("N", "CA", "C", "CB", "OG")
    )
    _install_fake_mdanalysis(monkeypatch, universe)

    result = analyze_selected_residues(_request(tmp_path, catalog, (selected.key,)))

    assert result.alignment_group == "Receptor"
    assert any("Backbone" in warning and "共线" in warning for warning in result.warnings)


def test_full_system_is_not_silently_used_as_solute(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(3, (3,), ("CB",))
    catalog = ResidueCatalog(entries=(selected,), topology_atom_count=4, chain_source="segid")
    frame = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [1, 1, 1]], dtype=float)
    universe = _FakeUniverse(np.stack([frame]), np.array([0.0]), ("OW", "HW1", "HW2", "CB"))
    _install_fake_mdanalysis(monkeypatch, universe)
    with pytest.raises(ValidationError, match="System|溶剂"):
        analyze_selected_residues(
            _request(
                tmp_path,
                catalog,
                (selected.key,),
                fit_group_indices={"Solute": (0, 1, 2, 3)},
            )
        )


def test_catalog_atom_count_index_and_atom_name_order_are_validated(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(3, (4,), ("CB",))
    catalog = _basic_catalog(selected)
    frame = np.zeros((5, 3), dtype=float)
    universe = _FakeUniverse(np.stack([frame]), np.array([0.0]), ("N", "CA", "C", "O", "CG"))
    _install_fake_mdanalysis(monkeypatch, universe)
    with pytest.raises(ValidationError, match="atom name|原子名称"):
        analyze_selected_residues(_request(tmp_path, catalog, (selected.key,)))

    bad_count = ResidueCatalog(catalog.entries, 6, catalog.chain_source)
    with pytest.raises(ValidationError, match="原子数"):
        analyze_selected_residues(_request(tmp_path, bad_count, (selected.key,)))

    invalid = _entry(3, (8,), ("CB",))
    invalid_catalog = ResidueCatalog((catalog.entries[0], invalid), 5, "segid")
    with pytest.raises(ValidationError, match="residue:3|索引"):
        analyze_selected_residues(_request(tmp_path, invalid_catalog, (invalid.key,)))


def test_nonfinite_coordinates_report_exact_frame_and_residue(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(3, (4,), ("CB",))
    catalog = _basic_catalog(selected)
    frame = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4], [1, 1, 1]], dtype=float)
    bad = frame.copy()
    bad[4, 0] = np.nan
    universe = _FakeUniverse(
        np.stack([frame, bad]), np.array([0.0, 1.0]), ("N", "CA", "C", "O", "CB")
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    with pytest.raises(ValidationError, match=r"residue:3.*2|2.*residue:3"):
        analyze_selected_residues(_request(tmp_path, catalog, (selected.key,)))


def test_cancellation_is_checked_during_time_scan_and_before_return(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    selected = _entry(3, (4,), ("CB",))
    catalog = _basic_catalog(selected)
    frame = np.array([[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4], [1, 1, 1]], dtype=float)
    universe = _FakeUniverse(
        np.stack([frame, frame]), np.array([0.0, 1.0]), ("N", "CA", "C", "O", "CB")
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    with pytest.raises(WorkflowCancelled):
        analyze_selected_residues(
            _request(tmp_path, catalog, (selected.key,)), cancelled=cancelled
        )
    assert len(universe.trajectory.visits) < 2


def test_fifty_residues_are_supported_and_fifty_one_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    backbone = _entry(100, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    selected = tuple(
        _entry(index, (index + 4,), ("CB",), resid=index + 1)
        for index in range(50)
    )
    catalog = ResidueCatalog(
        entries=(backbone, *selected), topology_atom_count=54, chain_source="segid"
    )
    frame = np.zeros((54, 3), dtype=float)
    frame[1] = [2, 0, 0]
    frame[2] = [0, 3, 0]
    frame[3] = [0, 0, 4]
    names = ("N", "CA", "C", "O", *("CB" for _ in range(50)))
    universe = _FakeUniverse(np.stack([frame]), np.array([0.0]), names)
    _install_fake_mdanalysis(monkeypatch, universe)
    result = analyze_selected_residues(
        _request(tmp_path, catalog, tuple(item.key for item in selected))
    )
    assert len(result.timeseries_rows) == 50
    assert len(result.rmsf_rows) == 100

    too_many = (*selected, _entry(51, (53,), ("CB",), resid=52))
    too_many_catalog = ResidueCatalog(
        entries=(backbone, *too_many), topology_atom_count=54, chain_source="segid"
    )
    with pytest.raises(ValidationError, match="50"):
        analyze_selected_residues(
            _request(tmp_path, too_many_catalog, tuple(item.key for item in too_many))
        )


def _known_result(
    tmp_path: Path,
    *,
    keys: tuple[str, ...] = ("residue:3",),
    display_mode: str = "context",
) -> ResidueDynamicsResult:
    rows: list[dict[str, object]] = []
    rmsf_rows: list[dict[str, object]] = []
    selected: list[dict[str, object]] = []
    availability: list[dict[str, object]] = []
    for residue_offset, key in enumerate(keys):
        residue_index = int(key.split(":", 1)[1])
        resid = residue_index + 1
        atom_index = 10 + residue_offset
        selected.append(
            {
                "key": key,
                "chain_label": "A",
                "resname": "SER",
                "resid": resid,
                "atom_indices": [atom_index],
                "heavy_atom_indices": [atom_index],
            }
        )
        availability.append(
            {
                "residue_key": key,
                "defined_angles": ["phi"],
                "missing_angles": ["psi", "chi1", "chi2", "chi3", "chi4"],
                "all_nan_angles": [],
            }
        )
        for frame_index, (rmsd, displacement, phi) in enumerate(
            ((0.0, 0.0, 170.0), (0.1 + residue_offset * 0.01, 0.2, -170.0))
        ):
            row: dict[str, object] = {
                "frame_index": frame_index,
                "frame_number": frame_index + 1,
                "time_ps": frame_index * 1000.0,
                "time_ns": float(frame_index),
                "residue_key": key,
                "chain_label": "A",
                "resname": "SER",
                "resid": resid,
                "rmsd_nm": rmsd,
                # Deliberately wrong: writers must derive Å from canonical nm.
                "rmsd_angstrom": -999.0,
                "com_displacement_nm": displacement,
                "com_displacement_angstrom": -999.0,
            }
            for angle in ("phi", "psi", "chi1", "chi2", "chi3", "chi4"):
                raw = phi if angle == "phi" else float("nan")
                row[f"{angle}_deg"] = raw
                row[f"{angle}_unwrapped_deg"] = (
                    (170.0, 190.0)[frame_index] if angle == "phi" else float("nan")
                )
            rows.append(row)
        rmsf_rows.extend(
            (
                {
                    "residue_key": key,
                    "chain_label": "A",
                    "resname": "SER",
                    "resid": resid,
                    "atom_index": atom_index,
                    "atom_name": "CB",
                    "row_type": "atom",
                    "rmsf_nm": 0.05 + residue_offset * 0.01,
                    "rmsf_angstrom": -999.0,
                },
                {
                    "residue_key": key,
                    "chain_label": "A",
                    "resname": "SER",
                    "resid": resid,
                    "atom_index": None,
                    "atom_name": "__RESIDUE_RMS__",
                    "row_type": "residue_summary",
                    "rmsf_nm": 0.05 + residue_offset * 0.01,
                    "rmsf_angstrom": -999.0,
                },
            )
        )
    metadata = {
        "topology": str(tmp_path / "md.tpr"),
        "trajectory": str(tmp_path / "viewer_full.xtc"),
        "output_dir": str(tmp_path / "selected_residues"),
        "topology_atom_count": 30,
        "frame_count": 2,
        "selected_keys": list(keys),
        "selected_residues": selected,
        "reference_request": {"mode": "first", "value": None},
        "resolved_reference": {
            "frame_index": 0,
            "frame_number": 1,
            "time_ps": 0.0,
            "requested_mode": "first",
            "requested_value": None,
            "mapping_error_ps": 0.0,
        },
        "alignment_group": "Backbone",
        "alignment_atom_count": 4,
        "alignment_atom_indices": [0, 1, 2, 3],
        "fit_group": {"name": "Backbone", "atom_indices": [0, 1, 2, 3]},
        "dihedral_availability": availability,
        "coordinate_input_unit": "angstrom",
        "time_input_unit": "ps",
        "canonical_distance_unit": "nm",
        "angstrom_per_nm": 10.0,
        "every_stored_frame": True,
        "streaming_passes": 2,
        "focus_display_mode": display_mode,
        "vmd_frame_step": 99,
    }
    return ResidueDynamicsResult(
        reference=ResolvedReference(0, 1, 0.0, "first", None, 0.0),
        alignment_group="Backbone",
        timeseries_rows=tuple(rows),
        rmsf_rows=tuple(rmsf_rows),
        warnings=("residue:3 无适用侧链角。",),
        metadata=metadata,
    )


def _touch_analysis_inputs(tmp_path: Path) -> None:
    (tmp_path / "md.tpr").write_bytes(b"topology-v1")
    (tmp_path / "viewer_full.xtc").write_bytes(b"trajectory-v1")


def test_csv_contains_exact_nm_and_angstrom_pairs_and_traceable_report(
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    summary = write_residue_dynamics_outputs(_known_result(tmp_path), tmp_path / "out")
    rows = list(
        csv.DictReader(Path(summary["timeseries_csv"]).open(encoding="utf-8", newline=""))
    )
    assert rows
    for row in rows:
        assert float(row["rmsd_angstrom"]) == pytest.approx(float(row["rmsd_nm"]) * 10.0)
        assert float(row["com_displacement_angstrom"]) == pytest.approx(
            float(row["com_displacement_nm"]) * 10.0
        )
    rmsf_rows = list(
        csv.DictReader(Path(summary["rmsf_csv"]).open(encoding="utf-8", newline=""))
    )
    assert all(
        float(row["rmsf_angstrom"]) == pytest.approx(float(row["rmsf_nm"]) * 10.0)
        for row in rmsf_rows
    )
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    # AutoGMX 0.6.01 uses schema v2 so metric-filtered outputs cannot be
    # mistaken for the historical fixed all-metric schema.
    assert manifest["schema_version"] == 2
    assert manifest["analysis_revision"] == RESIDUE_DYNAMICS_REVISION == 1
    assert manifest["selected_residues"][0]["atom_indices"] == [10]
    assert manifest["inputs"]["topology"]["sha256"]
    report = Path(summary["report"]).read_text(encoding="utf-8")
    assert "圆统计" in report
    assert "普通线性平均" in report
    assert "不能单独证明功能、稳定性或结合强度" in report
    assert "算术平均角" not in report


def test_each_distance_metric_and_angle_has_all_publication_figures(
    tmp_path: Path,
) -> None:
    paths = plot_residue_dynamics(_known_result(tmp_path), tmp_path / "plots")
    relative = {path.relative_to(tmp_path / "plots").as_posix() for path in paths}
    for folder in ("combined", "by_residue/residue_3"):
        for stem in (
            "rmsd_nm",
            "rmsd_angstrom",
            "rmsd_dual_unit",
            "com_displacement_nm",
            "com_displacement_angstrom",
            "com_displacement_dual_unit",
            "rmsf_nm",
            "rmsf_angstrom",
            "rmsf_dual_unit",
            "phi_raw",
            "phi_unwrapped",
        ):
            for suffix in (".svg", ".pdf", ".tiff", ".png"):
                assert f"{folder}/{stem}{suffix}" in relative
    assert not any("psi_raw" in item for item in relative)
    assert all(path.is_file() and path.stat().st_size > 0 for path in paths)


def test_signature_excludes_display_only_fields_but_includes_scientific_fields(
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    base = _known_result(tmp_path)
    changed_display = _known_result(tmp_path, display_mode="selected_only")
    assert build_residue_dynamics_signature(base)[0] == build_residue_dynamics_signature(
        changed_display
    )[0]
    changed_reference_metadata = dict(base.metadata)
    changed_reference_metadata["resolved_reference"] = {
        **dict(base.metadata["resolved_reference"]),
        "frame_number": 2,
        "frame_index": 1,
        "time_ps": 1000.0,
    }
    changed_reference = replace(
        base,
        reference=ResolvedReference(1, 2, 1000.0, "frame", 2.0, 0.0),
        metadata=changed_reference_metadata,
    )
    assert build_residue_dynamics_signature(base)[0] != build_residue_dynamics_signature(
        changed_reference
    )[0]


def _fast_plot(result, plots_dir, **_kwargs):
    path = Path(plots_dir) / "combined" / "rmsd_nm.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"plot")
    return [path]


def _interaction_test_catalog() -> ResidueCatalog:
    entries = (
        _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O")),
        _entry(1, (4,), ("CB",)),
        _entry(2, (5,), ("CG",)),
    )
    return ResidueCatalog(entries, 6, "segid")


def _install_interaction_orchestration_stub(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[tuple[str, ...]],
    *,
    status: str = "complete",
    warnings: tuple[str, ...] = (),
) -> None:
    def signature_for(request) -> str:
        return "interaction:" + "|".join(request.selected_keys)

    monkeypatch.setattr(
        "analysis.residue_dynamics.build_residue_interaction_signature",
        lambda request: (signature_for(request), {"selected_keys": list(request.selected_keys)}),
    )

    def fake_run(request, output_dir, **_kwargs):
        calls.append(tuple(request.selected_keys))
        root = Path(output_dir)
        data_dir = root / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        pair_csv = data_dir / "selected_pair_timeseries.csv"
        pair_csv.write_text(
            ",".join(request.selected_keys) + "\n", encoding="utf-8"
        )
        report = root / "SELECTED_RESIDUE_INTERACTION_REPORT.md"
        report.write_text(
            "hydrogen_bond_status=unavailable\n" + "\n".join(warnings),
            encoding="utf-8",
        )
        signature = signature_for(request)
        manifest = root / "interaction_manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "status": status,
                    "signature": signature,
                    "selected_keys": list(request.selected_keys),
                }
            ),
            encoding="utf-8",
        )
        return {
            "status": status,
            "signature": signature,
            "manifest": str(manifest),
            "report": str(report),
            "pair_count": len(request.selected_keys)
            * (len(request.selected_keys) - 1)
            // 2,
            "frame_count": 2,
            "outputs": [
                "data/selected_pair_timeseries.csv",
                report.name,
            ],
            "plot_paths": [],
            "warnings": list(warnings),
            "cache_reused": False,
        }

    def fake_load(output_dir, signature):
        manifest = Path(output_dir) / "interaction_manifest.json"
        if not manifest.is_file():
            return None
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if payload.get("status") != "complete" or payload.get("signature") != signature:
            return None
        return {
            "status": "complete",
            "signature": signature,
            "manifest": str(manifest),
            "warnings": list(warnings),
            "cache_reused": True,
        }

    monkeypatch.setattr(
        "analysis.residue_dynamics.run_selected_residue_interactions", fake_run
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics.load_valid_residue_interaction_cache",
        fake_load,
    )


def _without_finite_angles(result: ResidueDynamicsResult) -> ResidueDynamicsResult:
    rows: list[dict[str, object]] = []
    for source in result.timeseries_rows:
        row = dict(source)
        for angle in ("phi", "psi", "chi1", "chi2", "chi3", "chi4"):
            row[f"{angle}_deg"] = float("nan")
            row[f"{angle}_unwrapped_deg"] = float("nan")
        rows.append(row)
    metadata = dict(result.metadata)
    metadata["dihedral_availability"] = [
        {
            "residue_key": key,
            "defined_angles": [],
            "missing_angles": ["phi", "psi", "chi1", "chi2", "chi3", "chi4"],
            "all_nan_angles": [],
        }
        for key in metadata.get("selected_keys", ())
    ]
    return replace(result, timeseries_rows=tuple(rows), metadata=metadata)


def test_incremental_plot_rebuild_removes_stale_combined_angles_but_keeps_history(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def fake_save(_figure, output_base):
        path = Path(output_base).with_suffix(".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"plot")
        return [path]

    monkeypatch.setattr("analysis.residue_dynamics_plotting._save_figure", fake_save)
    plots = tmp_path / "plots"
    plot_residue_dynamics(
        _known_result(tmp_path, keys=("residue:3", "residue:4")), plots
    )
    historical = plots / "by_residue" / "residue_3" / "phi_raw.png"
    stale_combined = plots / "combined" / "phi_raw.png"
    assert historical.is_file() and stale_combined.is_file()

    plot_residue_dynamics(
        _without_finite_angles(_known_result(tmp_path, keys=("residue:4",))),
        plots,
    )

    assert historical.is_file()
    assert not stale_combined.exists()


def test_circular_mean_is_undefined_when_resultant_vector_is_zero(
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    result = _known_result(tmp_path)
    rows = [dict(row) for row in result.timeseries_rows]
    rows[0]["phi_deg"] = 0.0
    rows[1]["phi_deg"] = 180.0
    summary = write_residue_dynamics_outputs(
        replace(result, timeseries_rows=tuple(rows)), tmp_path / "circular"
    )
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    phi = next(
        item for item in manifest["circular_angle_summaries"]
        if item["angle"] == "phi"
    )
    assert phi["circular_mean_deg"] is None
    assert phi["mean_direction_defined"] is False
    assert phi["mean_resultant_length"] < 1e-12
    assert "未定义" in Path(summary["report"]).read_text(encoding="utf-8")


def test_plot_save_failure_always_closes_matplotlib_figure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import matplotlib.pyplot as plt

    plt.close("all")
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting._save_figure",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("save failed")),
    )
    with pytest.raises(OSError, match="save failed"):
        plot_residue_dynamics(_known_result(tmp_path), tmp_path / "failed-plots")
    assert plt.get_fignums() == []


def test_run_reuses_only_fingerprint_valid_complete_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    selected = _entry(3, (4,), ("CB",))
    request = _request(tmp_path, _basic_catalog(selected), (selected.key,))
    calls: list[tuple[str, ...]] = []

    def fake_analyze(current, **_kwargs):
        calls.append(current.selected_keys)
        return _known_result(tmp_path, keys=current.selected_keys)

    monkeypatch.setattr("analysis.residue_dynamics.analyze_selected_residues", fake_analyze)
    monkeypatch.setattr("analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot)
    first = run_residue_dynamics(request)
    second = run_residue_dynamics(request)
    assert calls == [(selected.key,)]
    assert first["cache_reused"] is False
    assert second["cache_reused"] is True
    assert load_valid_residue_dynamics_cache(request.output_dir, first["signature"])

    Path(first["timeseries_csv"]).write_text("corrupt", encoding="utf-8")
    third = run_residue_dynamics(request)
    assert calls == [(selected.key,), (selected.key,)]
    assert third["cache_reused"] is False


def test_default_request_never_invokes_pairwise_analysis(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    first_entry = _entry(3, (4,), ("CB",))
    second_entry = _entry(4, (5,), ("CG",))
    backbone = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    catalog = ResidueCatalog((backbone, first_entry, second_entry), 6, "segid")
    calls: list[object] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.run_selected_residue_interactions",
        lambda *args, **kwargs: calls.append((args, kwargs)),
        raising=False,
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: _known_result(
            tmp_path, keys=current.selected_keys
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )

    summary = run_residue_dynamics(
        _request(
            tmp_path,
            catalog,
            (first_entry.key, second_entry.key),
            analyze_interactions=False,
        )
    )

    assert calls == []
    assert summary["interactions"]["requested"] is False
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    assert manifest["interactions"] == {
        "requested": False,
        "status": "not_requested",
    }


def test_enabled_request_uses_only_request_selected_keys(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    entries = (
        _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O")),
        _entry(1, (4,), ("CB",)),
        _entry(2, (5,), ("CG",)),
    )
    catalog = ResidueCatalog(entries, 6, "segid")
    captured: list[object] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: _known_result(
            tmp_path, keys=current.selected_keys
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )

    def fake_interactions(request, output_dir, **_kwargs):
        captured.append(request)
        interaction_dir = Path(output_dir)
        interaction_dir.mkdir(parents=True, exist_ok=True)
        manifest = interaction_dir / "interaction_manifest.json"
        report = interaction_dir / "SELECTED_RESIDUE_INTERACTION_REPORT.md"
        manifest.write_text("{}", encoding="utf-8")
        report.write_text("interaction report", encoding="utf-8")
        return {
            "status": "complete",
            "signature": "interaction-test-signature",
            "manifest": str(manifest),
            "report": str(report),
            "pair_count": 1,
            "frame_count": 2,
            "outputs": [report.name],
            "plot_paths": [],
            "warnings": [],
            "cache_reused": False,
        }

    monkeypatch.setattr(
        "analysis.residue_dynamics.run_selected_residue_interactions",
        fake_interactions,
        raising=False,
    )
    request = _request(
        tmp_path,
        catalog,
        ("residue:0", "residue:2"),
        analyze_interactions=True,
    )

    run_residue_dynamics(request)

    assert captured[0].selected_keys == ("residue:0", "residue:2")


def test_interaction_cache_transitions_keep_per_residue_identity_separate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    per_residue_calls: list[tuple[str, ...]] = []
    interaction_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: per_residue_calls.append(current.selected_keys)
        or _known_result(tmp_path, keys=current.selected_keys),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    _install_interaction_orchestration_stub(monkeypatch, interaction_calls)
    keys = ("residue:1", "residue:2")

    first_off = run_residue_dynamics(
        _request(tmp_path, catalog, keys, analyze_interactions=False)
    )
    off_manifest = json.loads(
        Path(first_off["manifest"]).read_text(encoding="utf-8")
    )
    second_off = run_residue_dynamics(
        _request(tmp_path, catalog, keys, analyze_interactions=False)
    )
    first_on = run_residue_dynamics(
        _request(tmp_path, catalog, keys, analyze_interactions=True)
    )
    on_manifest = json.loads(
        Path(first_on["manifest"]).read_text(encoding="utf-8")
    )
    second_on = run_residue_dynamics(
        _request(tmp_path, catalog, keys, analyze_interactions=True)
    )

    assert first_off["cache_reused"] is False
    assert second_off["cache_reused"] is True
    assert first_on["cache_reused"] is False
    assert second_on["cache_reused"] is True
    assert per_residue_calls == [keys]
    assert interaction_calls == [keys]
    assert (
        off_manifest["per_residue_request_payload"]
        == on_manifest["per_residue_request_payload"]
    )
    assert "interactions" not in on_manifest["per_residue_request_payload"]
    assert off_manifest["combined_request_payload"]["interactions"]["requested"] is False
    assert on_manifest["combined_request_payload"]["interactions"]["requested"] is True
    assert any(
        str(path).startswith("interactions/") for path in on_manifest["outputs"]
    )
    assert len(on_manifest["outputs"]) == len(on_manifest["output_fingerprints"])

    final_off = run_residue_dynamics(
        _request(tmp_path, catalog, keys, analyze_interactions=False)
    )
    manifest = json.loads(Path(final_off["manifest"]).read_text(encoding="utf-8"))
    assert per_residue_calls == [keys]
    assert interaction_calls == [keys]
    assert manifest["interactions"] == {
        "requested": False,
        "status": "not_requested",
    }
    assert all(
        not str(path).startswith("interactions/") for path in manifest["outputs"]
    )
    assert not (Path(final_off["manifest"]).parent / "interactions").exists()


def test_changed_selection_invalidates_only_needed_per_residue_rows_and_pair_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    per_residue_calls: list[tuple[str, ...]] = []
    interaction_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: per_residue_calls.append(current.selected_keys)
        or _known_result(tmp_path, keys=current.selected_keys),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    _install_interaction_orchestration_stub(monkeypatch, interaction_calls)

    run_residue_dynamics(
        _request(
            tmp_path,
            catalog,
            ("residue:0", "residue:1"),
            analyze_interactions=True,
        )
    )
    changed = run_residue_dynamics(
        _request(
            tmp_path,
            catalog,
            ("residue:1", "residue:2"),
            analyze_interactions=True,
        )
    )

    assert per_residue_calls == [
        ("residue:0", "residue:1"),
        ("residue:2",),
    ]
    assert interaction_calls == [
        ("residue:0", "residue:1"),
        ("residue:1", "residue:2"),
    ]
    pair_csv = (
        Path(changed["manifest"]).parent
        / "interactions"
        / "data"
        / "selected_pair_timeseries.csv"
    ).read_text(encoding="utf-8")
    assert "residue:1,residue:2" in pair_csv
    assert "residue:0" not in pair_csv


def test_vmd_display_state_is_excluded_from_both_cache_layers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    per_residue_calls: list[tuple[str, ...]] = []
    interaction_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: per_residue_calls.append(current.selected_keys)
        or _known_result(tmp_path, keys=current.selected_keys),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    _install_interaction_orchestration_stub(monkeypatch, interaction_calls)
    request = _request(
        tmp_path,
        catalog,
        ("residue:1", "residue:2"),
        analyze_interactions=True,
    )

    run_residue_dynamics(request)
    (tmp_path / "viewer_session.json").write_text(
        '{"frame_step": 99, "focus_mode": "selected_only", "color": "red"}',
        encoding="utf-8",
    )
    cached = run_residue_dynamics(request)

    assert cached["cache_reused"] is True
    assert per_residue_calls == [("residue:1", "residue:2")]
    assert interaction_calls == [("residue:1", "residue:2")]


def test_missing_hydrogen_warning_is_scoped_but_main_run_remains_complete(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    calls: list[tuple[str, ...]] = []
    warning = "所选残基缺少显式键合氢原子；氢键状态为 unavailable。"
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: _known_result(
            tmp_path, keys=current.selected_keys
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    _install_interaction_orchestration_stub(
        monkeypatch, calls, warnings=(warning,)
    )

    summary = run_residue_dynamics(
        _request(
            tmp_path,
            catalog,
            ("residue:1", "residue:2"),
            analyze_interactions=True,
        )
    )
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))

    assert summary["status"] == "complete"
    assert manifest["status"] == "complete"
    assert warning in summary["warnings"]
    assert manifest["interactions"]["status"] == "complete"
    assert "unavailable" in (
        Path(summary["manifest"]).parent
        / "interactions"
        / "SELECTED_RESIDUE_INTERACTION_REPORT.md"
    ).read_text(encoding="utf-8")


def test_partial_interaction_outputs_never_make_main_manifest_complete_or_full_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    per_residue_calls: list[tuple[str, ...]] = []
    interaction_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: per_residue_calls.append(current.selected_keys)
        or _known_result(tmp_path, keys=current.selected_keys),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    _install_interaction_orchestration_stub(
        monkeypatch,
        interaction_calls,
        status="numeric_complete_plots_partial",
        warnings=("相互作用图表生成失败或不完整。",),
    )
    request = _request(
        tmp_path,
        catalog,
        ("residue:1", "residue:2"),
        analyze_interactions=True,
    )

    first = run_residue_dynamics(request)
    second = run_residue_dynamics(request)

    assert first["status"] == second["status"] == "numeric_complete_plots_partial"
    assert interaction_calls == [
        ("residue:1", "residue:2"),
        ("residue:1", "residue:2"),
    ]
    assert per_residue_calls == [("residue:1", "residue:2")]
    manifest = json.loads(Path(second["manifest"]).read_text(encoding="utf-8"))
    assert manifest["status"] != "complete"
    assert manifest["per_residue_status"] == "complete"
    assert (
        load_valid_residue_dynamics_cache(
            request.output_dir, str(second["signature"])
        )
        is None
    )


def test_cancellation_during_interactions_never_promotes_main_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    catalog = _interaction_test_catalog()
    request = _request(
        tmp_path,
        catalog,
        ("residue:1", "residue:2"),
        analyze_interactions=True,
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: _known_result(
            tmp_path, keys=current.selected_keys
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics.run_selected_residue_interactions",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            WorkflowCancelled("cancelled during pair streaming")
        ),
    )

    with pytest.raises(WorkflowCancelled, match="pair streaming"):
        run_residue_dynamics(request)

    assert not (request.output_dir / "selection_manifest.json").exists()
    assert not list(tmp_path.glob(".sr-*"))


def test_incremental_add_analyzes_only_missing_residue_and_merges_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    first_entry = _entry(3, (4,), ("CB",))
    second_entry = _entry(4, (5,), ("CG",))
    backbone = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    catalog = ResidueCatalog((backbone, first_entry, second_entry), 6, "segid")
    calls: list[tuple[str, ...]] = []

    def fake_analyze(current, **_kwargs):
        calls.append(current.selected_keys)
        return _known_result(tmp_path, keys=current.selected_keys)

    monkeypatch.setattr("analysis.residue_dynamics.analyze_selected_residues", fake_analyze)
    monkeypatch.setattr("analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot)
    run_residue_dynamics(_request(tmp_path, catalog, (first_entry.key,)))
    result = run_residue_dynamics(
        _request(tmp_path, catalog, (first_entry.key, second_entry.key))
    )
    assert calls == [(first_entry.key,), (second_entry.key,)]
    assert result["incremental_reused_keys"] == [first_entry.key]
    rows = list(csv.DictReader(Path(result["timeseries_csv"]).open(encoding="utf-8")))
    assert {row["residue_key"] for row in rows} == {first_entry.key, second_entry.key}


def test_incremental_remove_filters_warnings_for_removed_residue(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    first_entry = _entry(3, (4,), ("CB",))
    second_entry = _entry(4, (5,), ("CG",))
    backbone = _entry(0, (0, 1, 2, 3), ("N", "CA", "C", "O"))
    catalog = ResidueCatalog((backbone, first_entry, second_entry), 6, "segid")

    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda current, **_kwargs: _known_result(
            tmp_path, keys=current.selected_keys
        ),
    )
    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", _fast_plot
    )
    run_residue_dynamics(
        _request(tmp_path, catalog, (first_entry.key, second_entry.key))
    )
    reduced = run_residue_dynamics(
        _request(tmp_path, catalog, (second_entry.key,))
    )

    assert not any(first_entry.key in warning for warning in reduced["warnings"])


def test_cancelled_run_never_promotes_final_manifest(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    selected = _entry(3, (4,), ("CB",))
    request = _request(tmp_path, _basic_catalog(selected), (selected.key,))

    def cancelled_analyze(*_args, **_kwargs):
        raise WorkflowCancelled("cancelled")

    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues", cancelled_analyze
    )
    with pytest.raises(WorkflowCancelled):
        run_residue_dynamics(request)
    assert not (request.output_dir / "selection_manifest.json").exists()
    assert not list(tmp_path.glob(".sr-*"))


def test_directory_promotion_retries_transient_windows_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    destination = tmp_path / "selected_residues"
    destination.mkdir()
    (destination / "version.txt").write_text("old", encoding="utf-8")
    staging = tmp_path / ".selected_residues.staging-test"
    staging.mkdir()
    (staging / "version.txt").write_text("new", encoding="utf-8")
    real_replace = residue_dynamics_module.os.replace
    promotion_attempts = 0
    delays: list[float] = []

    def transient_replace(source, target):
        nonlocal promotion_attempts
        if Path(source) == staging and Path(target) == destination:
            promotion_attempts += 1
            if promotion_attempts < 3:
                raise PermissionError(
                    13, "simulated transient Windows lock", str(target)
                )
        return real_replace(source, target)

    monkeypatch.setattr(residue_dynamics_module.os, "replace", transient_replace)
    monkeypatch.setattr(residue_dynamics_module.time, "sleep", delays.append)

    residue_dynamics_module._promote_directory(staging, destination)

    assert promotion_attempts == 3
    assert delays == list(residue_dynamics_module._PROMOTION_RETRY_DELAYS[:2])
    assert (destination / "version.txt").read_text(encoding="utf-8") == "new"
    assert not staging.exists()
    assert not list(tmp_path.glob(".selected_residues.backup-*"))


def test_atomic_text_retries_transient_windows_permission_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    destination = tmp_path / "report.md"
    real_replace = residue_dynamics_module.os.replace
    replace_attempts = 0
    delays: list[float] = []

    def transient_replace(source, target):
        nonlocal replace_attempts
        if Path(target) == destination:
            replace_attempts += 1
            if replace_attempts < 3:
                raise PermissionError(
                    13, "simulated transient Windows file lock", str(target)
                )
        return real_replace(source, target)

    monkeypatch.setattr(residue_dynamics_module.os, "replace", transient_replace)
    monkeypatch.setattr(residue_dynamics_module.time, "sleep", delays.append)

    residue_dynamics_module._atomic_text(destination, "verified\n")

    assert replace_attempts == 3
    assert delays == list(residue_dynamics_module._PROMOTION_RETRY_DELAYS[:2])
    assert destination.read_text(encoding="utf-8") == "verified\n"
    assert not list(tmp_path.glob(".tmp-*"))


def test_directory_promotion_restores_previous_output_after_retry_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    destination = tmp_path / "selected_residues"
    destination.mkdir()
    (destination / "version.txt").write_text("old", encoding="utf-8")
    staging = tmp_path / ".selected_residues.staging-test"
    staging.mkdir()
    (staging / "version.txt").write_text("new", encoding="utf-8")
    real_replace = residue_dynamics_module.os.replace
    promotion_attempts = 0
    recovery_attempts = 0

    def locked_replace(source, target):
        nonlocal promotion_attempts, recovery_attempts
        source_path = Path(source)
        target_path = Path(target)
        if source_path == staging and target_path == destination:
            promotion_attempts += 1
            raise PermissionError(
                13, "simulated persistent Windows lock", str(target)
            )
        if (
            source_path.name.startswith(".selected_residues.backup-")
            and target_path == destination
        ):
            recovery_attempts += 1
            if recovery_attempts < 3:
                raise PermissionError(
                    13, "simulated transient rollback lock", str(target)
                )
        return real_replace(source, target)

    monkeypatch.setattr(residue_dynamics_module.os, "replace", locked_replace)
    monkeypatch.setattr(residue_dynamics_module.time, "sleep", lambda _delay: None)

    with pytest.raises(PermissionError, match="persistent Windows lock"):
        residue_dynamics_module._promote_directory(staging, destination)

    assert (
        promotion_attempts
        == len(residue_dynamics_module._PROMOTION_RETRY_DELAYS) + 1
    )
    assert recovery_attempts == 3
    assert (destination / "version.txt").read_text(encoding="utf-8") == "old"
    assert (staging / "version.txt").read_text(encoding="utf-8") == "new"
    assert not list(tmp_path.glob(".selected_residues.backup-*"))


def test_plot_failure_promotes_numeric_csv_with_partial_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _touch_analysis_inputs(tmp_path)
    selected = _entry(3, (4,), ("CB",))
    request = _request(tmp_path, _basic_catalog(selected), (selected.key,))
    monkeypatch.setattr(
        "analysis.residue_dynamics.analyze_selected_residues",
        lambda *_args, **_kwargs: _known_result(tmp_path),
    )

    def fail_plot(*_args, **_kwargs):
        raise OSError("simulated plot failure")

    monkeypatch.setattr(
        "analysis.residue_dynamics_plotting.plot_residue_dynamics", fail_plot
    )
    summary = run_residue_dynamics(request)
    assert summary["status"] == "numeric_complete_plots_partial"
    assert Path(summary["timeseries_csv"]).is_file()
    assert "simulated plot failure" in "\n".join(summary["warnings"])
    assert load_valid_residue_dynamics_cache(request.output_dir, summary["signature"]) is None
