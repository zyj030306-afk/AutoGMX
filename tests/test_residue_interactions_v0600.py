from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import ModuleType, SimpleNamespace
import csv
import json
import math
import sys

import numpy as np
import pytest

from analysis.residue_interactions import (
    MAX_INDIVIDUAL_PAIR_PLOTS,
    ResidueInteractionRequest,
    ResidueInteractionResult,
    analyze_selected_residue_interactions,
    build_selected_pairs,
    contact_from_minimum_distance,
    hydrogen_bond_geometry_matches,
)
from analysis.residue_interaction_plotting import (
    build_residue_interaction_signature,
    load_valid_residue_interaction_cache,
    plot_residue_interactions,
    run_selected_residue_interactions,
    safe_pair_name,
    write_residue_interaction_outputs,
)
from analysis.residue_dynamics import ReferenceFrameRequest, ResidueDynamicsRequest
from analysis.residue_selection import ResidueCatalog, ResidueCatalogEntry
from workflow.errors import ValidationError, WorkflowCancelled


def _entry(
    key: str,
    chain: str,
    resid: int,
    residue_index: int,
    atom_indices: tuple[int, ...],
    atom_names: tuple[str, ...],
    *,
    resname: str = "ALA",
    heavy_atom_indices: tuple[int, ...] | None = None,
    atom_masses: tuple[float | None, ...] | None = None,
) -> ResidueCatalogEntry:
    if heavy_atom_indices is None:
        heavy_atom_indices = atom_indices
    if atom_masses is None:
        atom_masses = tuple(12.0 for _ in atom_indices)
    return ResidueCatalogEntry(
        key=key,
        chain_label=chain,
        segid=f"seg_{chain}",
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname=resname,
        residue_index=residue_index,
        atom_indices=atom_indices,
        heavy_atom_indices=heavy_atom_indices,
        atom_names=atom_names,
        atom_masses=atom_masses,
        dihedrals=(),
    )


def _catalog_A45_B45_C90() -> ResidueCatalog:
    return ResidueCatalog(
        entries=(
            _entry("residue:0", "A", 45, 0, (0,), ("CA",)),
            _entry("residue:1", "B", 45, 1, (1,), ("CA",)),
            _entry("residue:2", "C", 90, 2, (2,), ("CA",)),
        ),
        topology_atom_count=3,
        chain_source="chainID",
    )


def test_build_selected_pairs_uses_only_stable_selected_keys():
    catalog = _catalog_A45_B45_C90()
    pairs = build_selected_pairs(catalog, ("residue:0", "residue:1"))
    assert [(pair.first.key, pair.second.key) for pair in pairs] == [
        ("residue:0", "residue:1")
    ]
    assert "residue:2" not in repr(pairs)


def test_residue_dynamics_request_defaults_off_and_normalizes_interaction_flag(
    tmp_path,
):
    catalog = _catalog_A45_B45_C90()
    common = {
        "topology": tmp_path / "md.tpr",
        "trajectory": tmp_path / "viewer_full.xtc",
        "catalog": catalog,
        "selected_keys": ("residue:0", "residue:1"),
        "reference": ReferenceFrameRequest(),
        "output_dir": tmp_path / "selected_residues",
    }
    assert ResidueDynamicsRequest(**common).analyze_interactions is False
    assert (
        ResidueDynamicsRequest(**common, analyze_interactions=1).analyze_interactions
        is True
    )


def test_build_selected_pairs_uses_catalog_order_not_request_order():
    pairs = build_selected_pairs(
        _catalog_A45_B45_C90(), ("residue:2", "residue:0", "residue:1")
    )
    assert [pair.key for pair in pairs] == [
        "residue:0__residue:1",
        "residue:0__residue:2",
        "residue:1__residue:2",
    ]


@pytest.mark.parametrize(
    "selected_keys",
    [
        ("residue:0",),
        ("residue:0", "residue:0"),
        ("residue:0", "residue:missing"),
    ],
)
def test_build_selected_pairs_rejects_invalid_selection(selected_keys):
    with pytest.raises(ValidationError):
        build_selected_pairs(_catalog_A45_B45_C90(), selected_keys)


def test_build_selected_pairs_rejects_more_than_fifty_residues():
    entries = tuple(
        _entry(f"residue:{index}", "A", index + 1, index, (index,), ("CA",))
        for index in range(51)
    )
    catalog = ResidueCatalog(entries, 51, "chainID")
    with pytest.raises(ValidationError, match="50"):
        build_selected_pairs(catalog, tuple(item.key for item in entries))


def test_build_selected_pairs_rejects_selected_residue_without_heavy_atoms():
    catalog = _catalog_A45_B45_C90()
    broken = replace(catalog.entries[1], heavy_atom_indices=())
    catalog = replace(catalog, entries=(catalog.entries[0], broken, catalog.entries[2]))
    with pytest.raises(ValidationError, match="heavy|重原子"):
        build_selected_pairs(catalog, ("residue:0", "residue:1"))


@pytest.mark.parametrize(
    ("minimum_nm", "expected_contact"),
    [(0.449999, True), (0.45, True), (0.450001, False)],
)
def test_contact_threshold_is_inclusive(minimum_nm, expected_contact):
    assert contact_from_minimum_distance(minimum_nm, 0.45) is expected_contact


@pytest.mark.parametrize(
    ("distance_nm", "angle_deg", "expected"),
    [
        (0.35, 150.0, True),
        (0.350001, 150.0, False),
        (0.35, 149.999, False),
    ],
)
def test_hydrogen_bond_thresholds_are_inclusive(
    distance_nm, angle_deg, expected
):
    assert hydrogen_bond_geometry_matches(
        distance_nm,
        angle_deg,
        distance_cutoff_nm=0.35,
        angle_cutoff_deg=150.0,
    ) is expected


class _FakeAtoms:
    def __init__(self, names, masses, elements):
        self.names = np.asarray(names, dtype=object)
        self.masses = np.asarray(masses, dtype=float)
        self.elements = np.asarray(elements, dtype=object)
        self.positions = np.zeros((len(names), 3), dtype=float)

    def __len__(self):
        return len(self.names)


class _FakeBonds:
    def __init__(self, indices):
        self.indices = np.asarray(indices, dtype=int).reshape((-1, 2))


class _FakeTrajectory:
    def __init__(self, universe, frames, dimensions, times):
        self._universe = universe
        self._frames = np.asarray(frames, dtype=float)
        self._dimensions = np.asarray(dimensions, dtype=float)
        self._times = np.asarray(times, dtype=float)

    def __len__(self):
        return len(self._frames)

    def __iter__(self):
        for index, positions in enumerate(self._frames):
            self._universe.atoms.positions = positions.copy()
            yield SimpleNamespace(
                frame=index,
                time=float(self._times[index]),
                dimensions=self._dimensions[index].copy(),
            )


class _FakeUniverse:
    def __init__(self, names, masses, elements, bonds, frames, dimensions, times=None):
        self.atoms = _FakeAtoms(names, masses, elements)
        self.bonds = _FakeBonds(bonds)
        if times is None:
            times = np.arange(len(frames), dtype=float) * 10.0
        self.trajectory = _FakeTrajectory(self, frames, dimensions, times)


def _cell_matrix(dimensions):
    a, b, c, alpha_deg, beta_deg, gamma_deg = np.asarray(dimensions, dtype=float)
    alpha, beta, gamma = np.deg2rad([alpha_deg, beta_deg, gamma_deg])
    va = np.array([a, 0.0, 0.0])
    vb = np.array([b * np.cos(gamma), b * np.sin(gamma), 0.0])
    cx = c * np.cos(beta)
    cy = c * (np.cos(alpha) - np.cos(beta) * np.cos(gamma)) / np.sin(gamma)
    cz = math.sqrt(max(0.0, c * c - cx * cx - cy * cy))
    return np.vstack((va, vb, np.array([cx, cy, cz])))


def _minimum_vectors(vectors, box):
    values = np.asarray(vectors, dtype=float)
    if box is None:
        return values.copy()
    cell = _cell_matrix(box)
    fractional = values @ np.linalg.inv(cell)
    fractional -= np.round(fractional)
    return fractional @ cell


def _distance_array(first, second, box=None):
    vectors = np.asarray(second, dtype=float)[None, :, :] - np.asarray(first, dtype=float)[:, None, :]
    return np.linalg.norm(_minimum_vectors(vectors.reshape((-1, 3)), box), axis=1).reshape(
        (len(first), len(second))
    )


def _install_fake_mdanalysis(monkeypatch, universe):
    mda = ModuleType("MDAnalysis")
    mda.Universe = lambda *args, **kwargs: universe
    lib = ModuleType("MDAnalysis.lib")
    distances = ModuleType("MDAnalysis.lib.distances")
    distances.distance_array = _distance_array
    distances.minimize_vectors = _minimum_vectors
    lib.distances = distances
    mda.lib = lib
    monkeypatch.setitem(sys.modules, "MDAnalysis", mda)
    monkeypatch.setitem(sys.modules, "MDAnalysis.lib", lib)
    monkeypatch.setitem(sys.modules, "MDAnalysis.lib.distances", distances)


def _known_geometry_request(tmp_path: Path, monkeypatch) -> ResidueInteractionRequest:
    entries = (
        _entry(
            "residue:0",
            "A",
            45,
            0,
            (0, 1, 2),
            ("NZ", "HZ1", "CB"),
            resname="LYS",
            heavy_atom_indices=(0, 2),
            atom_masses=(14.0, 1.0, 12.0),
        ),
        _entry(
            "residue:1",
            "B",
            45,
            1,
            (3, 4),
            ("OD1", "CB"),
            resname="ASP",
            atom_masses=(16.0, 12.0),
        ),
        _entry("residue:2", "C", 90, 2, (5,), ("CB",)),
    )
    catalog = ResidueCatalog(entries, 6, "chainID")
    frame = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 2.0, 0.0],
            [3.0, 0.0, 0.0],
            [5.0, 2.0, 0.0],
            [50.0, 50.0, 50.0],
        ]
    )
    universe = _FakeUniverse(
        ("NZ", "HZ1", "CB", "OD1", "CB", "CB"),
        (14.0, 1.0, 12.0, 16.0, 12.0, 12.0),
        ("N", "H", "C", "O", "C", "C"),
        ((0, 1),),
        np.stack([frame]),
        np.array([[100.0, 100.0, 100.0, 90.0, 90.0, 90.0]]),
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    return ResidueInteractionRequest(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "processed.xtc",
        catalog=catalog,
        selected_keys=("residue:0", "residue:1"),
    )


def test_known_frame_emits_distances_contact_and_one_hbond(tmp_path, monkeypatch):
    result = analyze_selected_residue_interactions(
        _known_geometry_request(tmp_path, monkeypatch), progress=None, cancelled=None
    )
    row = result.timeseries_rows[0]
    assert row["pair_key"] == "residue:0__residue:1"
    assert row["minimum_distance_nm"] == pytest.approx(0.30)
    assert row["minimum_distance_angstrom"] == pytest.approx(3.0)
    first_center = np.average(
        np.asarray([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 2.0, 0.0]]),
        axis=0,
        weights=np.asarray([14.0, 1.0, 12.0]),
    )
    second_center = np.average(
        np.asarray([[3.0, 0.0, 0.0], [5.0, 2.0, 0.0]]),
        axis=0,
        weights=np.asarray([16.0, 12.0]),
    )
    assert row["com_distance_nm"] == pytest.approx(
        np.linalg.norm(second_center - first_center) / 10.0
    )
    assert row["contact"] is True
    assert row["hydrogen_bond_status"] == "available"
    assert row["hydrogen_bond_count"] == 1
    assert all("residue:2" not in repr(item) for item in result.timeseries_rows)
    assert len(result.hydrogen_bond_rows) == 1


def test_hydrogen_detection_falls_back_to_mass_and_name(tmp_path, monkeypatch):
    request = _known_geometry_request(tmp_path, monkeypatch)
    universe = sys.modules["MDAnalysis"].Universe()
    universe.atoms.elements = np.asarray(("", "", "", "", "", ""), dtype=object)
    result = analyze_selected_residue_interactions(request)
    assert result.timeseries_rows[0]["hydrogen_bond_status"] == "available"
    assert result.timeseries_rows[0]["hydrogen_bond_count"] == 1


def test_light_atom_without_hydrogen_name_is_not_inferred_as_hydrogen(
    tmp_path, monkeypatch
):
    request = _known_geometry_request(tmp_path, monkeypatch)
    universe = sys.modules["MDAnalysis"].Universe()
    universe.atoms.elements = np.asarray(("", "", "", "", "", ""), dtype=object)
    universe.atoms.names[1] = "Q1"
    entry = replace(
        request.catalog.entries[0], atom_names=("NZ", "Q1", "CB")
    )
    request = replace(
        request,
        catalog=replace(
            request.catalog,
            entries=(entry, *request.catalog.entries[1:]),
        ),
    )
    result = analyze_selected_residue_interactions(request)
    assert result.timeseries_rows[0]["hydrogen_bond_status"] == "unavailable"
    assert result.timeseries_rows[0]["hydrogen_bond_count"] is None


def test_protonated_histidine_nitrogen_is_not_also_an_acceptor(tmp_path, monkeypatch):
    entries = (
        _entry(
            "residue:0",
            "A",
            10,
            0,
            (0, 1),
            ("ND1", "HD1"),
            resname="HSD",
            heavy_atom_indices=(0,),
            atom_masses=(14.0, 1.0),
        ),
        _entry(
            "residue:1",
            "B",
            20,
            1,
            (2, 3),
            ("NZ", "HZ1"),
            resname="LYS",
            heavy_atom_indices=(2,),
            atom_masses=(14.0, 1.0),
        ),
    )
    catalog = ResidueCatalog(entries, 4, "chainID")
    frame = np.asarray(
        [[3.0, 0.0, 0.0], [4.0, 0.0, 0.0], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    )
    universe = _FakeUniverse(
        ("ND1", "HD1", "NZ", "HZ1"),
        (14.0, 1.0, 14.0, 1.0),
        ("N", "H", "N", "H"),
        ((0, 1), (2, 3)),
        np.stack([frame]),
        np.asarray([[20.0, 20.0, 20.0, 90.0, 90.0, 90.0]]),
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    request = ResidueInteractionRequest(
        tmp_path / "md.tpr",
        tmp_path / "processed.xtc",
        catalog,
        ("residue:0", "residue:1"),
    )
    result = analyze_selected_residue_interactions(request)
    assert result.timeseries_rows[0]["hydrogen_bond_status"] == "available"
    assert result.timeseries_rows[0]["hydrogen_bond_count"] == 0


def test_unselected_nonfinite_coordinates_do_not_enter_calculation(tmp_path, monkeypatch):
    request = _known_geometry_request(tmp_path, monkeypatch)
    universe = sys.modules["MDAnalysis"].Universe()
    universe.trajectory._frames[0, 5] = np.nan
    result = analyze_selected_residue_interactions(request)
    assert result.metadata["selected_keys"] == ("residue:0", "residue:1")
    assert result.metadata["pair_count"] == 1


def _two_atom_request(
    tmp_path,
    monkeypatch,
    second_x,
    dimensions,
    *,
    elements=("C", "C"),
):
    entries = (
        _entry("residue:0", "A", 1, 0, (0,), ("CA",)),
        _entry("residue:1", "B", 1, 1, (1,), ("CA",)),
    )
    catalog = ResidueCatalog(entries, 2, "chainID")
    frames = np.asarray(
        [[[0.0, 0.0, 0.0], [float(value), 0.0, 0.0]] for value in second_x]
    )
    boxes = np.repeat(np.asarray(dimensions, dtype=float)[None, :], len(frames), axis=0)
    universe = _FakeUniverse(
        ("CA", "CA"),
        (12.0, 12.0),
        elements,
        (),
        frames,
        boxes,
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    return ResidueInteractionRequest(
        tmp_path / "md.tpr",
        tmp_path / "processed.xtc",
        catalog,
        ("residue:0", "residue:1"),
    )


def test_minimum_image_prevents_split_dimer_distance_jump(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (8.0, 7.9, 8.1),
        (10.0, 10.0, 10.0, 90.0, 90.0, 90.0),
    )
    result = analyze_selected_residue_interactions(request)
    distances = [row["minimum_distance_nm"] for row in result.timeseries_rows]
    assert distances == pytest.approx([0.20, 0.21, 0.19])
    assert [row["com_distance_nm"] for row in result.timeseries_rows] == pytest.approx(
        distances
    )


def test_triclinic_minimum_image_uses_full_box_geometry(tmp_path, monkeypatch):
    box = (10.0, 10.0, 10.0, 90.0, 90.0, 60.0)
    # The atoms differ by 0.9 of the triclinic b lattice vector.
    second = 0.9 * _cell_matrix(box)[1]
    request = _two_atom_request(tmp_path, monkeypatch, (second[0],), box)
    universe = sys.modules["MDAnalysis"].Universe()
    universe.trajectory._frames[0, 1] = second
    result = analyze_selected_residue_interactions(request)
    assert result.timeseries_rows[0]["minimum_distance_nm"] == pytest.approx(0.1)


def test_missing_explicit_hydrogen_is_unavailable_not_zero(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0,),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    result = analyze_selected_residue_interactions(request)
    row = result.timeseries_rows[0]
    summary = result.summary_rows[0]
    assert row["hydrogen_bond_status"] == "unavailable"
    assert row["hydrogen_bond_count"] is None
    assert summary["hydrogen_bond_status"] == "unavailable"
    assert math.isnan(summary["hydrogen_bond_occupancy"])
    assert any("氢" in warning for warning in result.warnings)


def test_unselected_bonded_water_hydrogen_does_not_make_selected_pairs_available(
    tmp_path, monkeypatch
):
    entries = (
        _entry("residue:0", "A", 1, 0, (0,), ("CA",)),
        _entry("residue:1", "B", 1, 1, (1,), ("CA",)),
    )
    catalog = ResidueCatalog(entries, 4, "chainID")
    frame = np.asarray(
        [[0.0, 0.0, 0.0], [3.0, 0.0, 0.0], [10.0, 0.0, 0.0], [11.0, 0.0, 0.0]]
    )
    universe = _FakeUniverse(
        ("CA", "CA", "OW", "HW1"),
        (12.0, 12.0, 16.0, 1.0),
        ("C", "C", "O", "H"),
        ((2, 3),),
        np.stack([frame]),
        np.asarray([[20.0, 20.0, 20.0, 90.0, 90.0, 90.0]]),
    )
    _install_fake_mdanalysis(monkeypatch, universe)
    request = ResidueInteractionRequest(
        tmp_path / "md.tpr",
        tmp_path / "processed.xtc",
        catalog,
        ("residue:0", "residue:1"),
    )
    result = analyze_selected_residue_interactions(request)
    assert result.timeseries_rows[0]["hydrogen_bond_status"] == "unavailable"
    assert result.timeseries_rows[0]["hydrogen_bond_count"] is None
    assert result.summary_rows[0]["hydrogen_bond_status"] == "unavailable"
    assert math.isnan(result.summary_rows[0]["hydrogen_bond_occupancy"])


def test_missing_masses_use_geometric_centers_with_one_warning_per_residue(
    tmp_path, monkeypatch
):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, 3.1, 3.2),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    entries = tuple(
        replace(entry, atom_masses=(None,)) for entry in request.catalog.entries
    )
    request = replace(request, catalog=replace(request.catalog, entries=entries))
    result = analyze_selected_residue_interactions(request)
    mass_warnings = [warning for warning in result.warnings if "质量" in warning]
    assert len(mass_warnings) == 2
    assert [row["com_distance_nm"] for row in result.timeseries_rows] == pytest.approx(
        [0.3, 0.31, 0.32]
    )


def test_all_finite_angstrom_values_are_derived_from_nm(tmp_path, monkeypatch):
    result = analyze_selected_residue_interactions(
        _known_geometry_request(tmp_path, monkeypatch)
    )
    row = result.timeseries_rows[0]
    summary = result.summary_rows[0]
    assert row["com_distance_angstrom"] == pytest.approx(
        row["com_distance_nm"] * 10.0
    )
    assert row["minimum_distance_angstrom"] == pytest.approx(
        row["minimum_distance_nm"] * 10.0
    )
    for nm_key, angstrom_key in (
        ("mean_minimum_distance_nm", "mean_minimum_distance_angstrom"),
        ("std_minimum_distance_nm", "std_minimum_distance_angstrom"),
        ("minimum_distance_nm", "minimum_distance_angstrom"),
        ("maximum_distance_nm", "maximum_distance_angstrom"),
    ):
        assert summary[angstrom_key] == pytest.approx(summary[nm_key] * 10.0)


def test_nonfinite_coordinates_report_exact_frame_and_pair(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, float("nan")),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    with pytest.raises(ValidationError) as error:
        analyze_selected_residue_interactions(request)
    message = str(error.value)
    assert "frame 2" in message
    assert "residue:0__residue:1" in message


def test_cancellation_is_checked_at_least_once_per_frame(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, 3.1, 3.2, 3.3, 3.4),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(WorkflowCancelled):
        analyze_selected_residue_interactions(request, cancelled=cancelled)
    assert checks == 3


def test_progress_is_bounded_by_actual_stored_frame_count(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, 3.1, 3.2),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    calls = []
    result = analyze_selected_residue_interactions(
        request, progress=lambda message, current, total: calls.append((current, total))
    )
    assert result.metadata["frame_count"] == 3
    assert calls[-1] == (3, 3)
    assert all(0 <= current <= total == 3 for current, total in calls)


def test_topology_atom_name_mismatch_is_rejected(tmp_path, monkeypatch):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0,),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    universe = sys.modules["MDAnalysis"].Universe()
    universe.atoms.names[1] = "CB"
    with pytest.raises(ValidationError, match="name|名称"):
        analyze_selected_residue_interactions(request)


def _synthetic_output_result(pair_count: int = 2) -> ResidueInteractionResult:
    selected_keys = tuple(f"residue:{index}" for index in range(pair_count + 1))
    timeseries_rows: list[dict[str, object]] = []
    summary_rows: list[dict[str, object]] = []
    hbond_rows: list[dict[str, object]] = []
    for pair_index in range(pair_count):
        first_key = selected_keys[0]
        second_key = selected_keys[pair_index + 1]
        pair_key = f"{first_key}__{second_key}"
        status = "unavailable" if pair_index == 1 else "available"
        values = (0.20 + pair_index * 0.01, 0.30 + pair_index * 0.03)
        for frame_index, minimum_nm in enumerate(values):
            com_nm = minimum_nm + 0.05
            timeseries_rows.append(
                {
                    "pair_key": pair_key,
                    "first_key": first_key,
                    "first_label": f"A:ALA{pair_index + 1}",
                    "second_key": second_key,
                    "second_label": f"B:SER{pair_index + 2}",
                    "frame_index": frame_index,
                    "frame_number": frame_index + 1,
                    "time_ps": frame_index * 10.0,
                    "time_ns": frame_index * 0.01,
                    "com_distance_nm": com_nm,
                    "com_distance_angstrom": com_nm * 10.0,
                    "minimum_distance_nm": minimum_nm,
                    "minimum_distance_angstrom": minimum_nm * 10.0,
                    "contact": minimum_nm <= 0.45,
                    "hydrogen_bond_status": status,
                    "hydrogen_bond_count": (frame_index if status == "available" else None),
                }
            )
        mean_nm = sum(values) / len(values)
        std_nm = float(np.std(values))
        summary_rows.append(
            {
                "pair_key": pair_key,
                "first_key": first_key,
                "first_label": f"A:ALA{pair_index + 1}",
                "second_key": second_key,
                "second_label": f"B:SER{pair_index + 2}",
                "frame_count": 2,
                "finite_count": 2,
                "mean_minimum_distance_nm": mean_nm,
                "mean_minimum_distance_angstrom": mean_nm * 10.0,
                "std_minimum_distance_nm": std_nm,
                "std_minimum_distance_angstrom": std_nm * 10.0,
                "minimum_distance_nm": min(values),
                "minimum_distance_angstrom": min(values) * 10.0,
                "maximum_distance_nm": max(values),
                "maximum_distance_angstrom": max(values) * 10.0,
                "contact_occupancy": 1.0,
                "hydrogen_bond_status": status,
                "hydrogen_bond_occupancy": (0.5 if status == "available" else math.nan),
                "contact_cutoff_nm": 0.45,
                "hbond_distance_cutoff_nm": 0.35,
                "hbond_angle_cutoff_deg": 150.0,
            }
        )
        if status == "available":
            hbond_rows.append(
                {
                    "pair_key": pair_key,
                    "frame_index": 1,
                    "frame_number": 2,
                    "time_ps": 10.0,
                    "time_ns": 0.01,
                    "donor_residue_key": first_key,
                    "donor_atom_index": 0,
                    "donor_atom_name": "N",
                    "hydrogen_atom_index": 1,
                    "hydrogen_atom_name": "H",
                    "acceptor_residue_key": second_key,
                    "acceptor_atom_index": pair_index + 2,
                    "acceptor_atom_name": "O",
                    "distance_nm": 0.30,
                    "distance_angstrom": 3.0,
                    "angle_deg": 170.0,
                }
            )
    return ResidueInteractionResult(
        timeseries_rows=tuple(timeseries_rows),
        summary_rows=tuple(summary_rows),
        hydrogen_bond_rows=tuple(hbond_rows),
        warnings=("synthetic warning",),
        metadata={
            "analysis_revision": 1,
            "selected_keys": selected_keys,
            "selected_residues": tuple(
                {
                    "key": key,
                    "atom_indices": (index,),
                    "heavy_atom_indices": (index,),
                }
                for index, key in enumerate(selected_keys)
            ),
            "pair_count": pair_count,
            "frame_count": 2,
            "every_stored_frame": True,
            "contact_cutoff_nm": 0.45,
            "hbond_distance_cutoff_nm": 0.35,
            "hbond_angle_cutoff_deg": 150.0,
            "hydrogen_bond_status": "mixed",
        },
    )


def test_output_writer_emits_three_csv_report_manifest_and_exact_units(tmp_path):
    interaction_dir = tmp_path / "interactions"
    summary = write_residue_interaction_outputs(
        _synthetic_output_result(), interaction_dir
    )
    required = {
        "data/selected_pair_timeseries.csv",
        "data/selected_pair_summary.csv",
        "data/selected_pair_hydrogen_bonds.csv",
        "SELECTED_RESIDUE_INTERACTION_REPORT.md",
        "interaction_manifest.json",
    }
    assert required <= {
        path.relative_to(interaction_dir).as_posix()
        for path in interaction_dir.rglob("*")
        if path.is_file()
    }
    with Path(summary["timeseries_csv"]).open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    for row in rows:
        assert float(row["com_distance_angstrom"]) == pytest.approx(
            float(row["com_distance_nm"]) * 10.0
        )
        assert float(row["minimum_distance_angstrom"]) == pytest.approx(
            float(row["minimum_distance_nm"]) * 10.0
        )
    unavailable = next(row for row in rows if row["hydrogen_bond_status"] == "unavailable")
    assert unavailable["hydrogen_bond_count"].strip().lower() in {"", "nan"}
    with Path(summary["summary_csv"]).open(encoding="utf-8", newline="") as handle:
        summaries = list(csv.DictReader(handle))
    unavailable_summary = next(
        row for row in summaries if row["hydrogen_bond_status"] == "unavailable"
    )
    assert unavailable_summary["hydrogen_bond_occupancy"].strip().lower() in {
        "",
        "nan",
    }
    assert unavailable_summary["hydrogen_bond_occupancy"] != "0"


def test_plotter_writes_heatmaps_overall_units_and_deterministic_top_twenty(
    tmp_path, monkeypatch
):
    def lightweight_save(_figure, output_base):
        paths = [output_base.with_suffix(suffix) for suffix in (".svg", ".pdf", ".tiff", ".png")]
        output_base.parent.mkdir(parents=True, exist_ok=True)
        for path in paths:
            path.write_bytes(b"test-figure")
        return paths

    monkeypatch.setattr(
        "analysis.residue_interaction_plotting._save_figure", lightweight_save
    )
    pair_count = 22
    result = _synthetic_output_result(pair_count)
    # Give every pair a distinct variability, including a stable-key tie.
    rows = []
    for index, row in enumerate(result.summary_rows):
        updated = dict(row)
        value = float((index + 1) // 2) / 100.0
        updated["std_minimum_distance_nm"] = value
        updated["std_minimum_distance_angstrom"] = value * 10.0
        rows.append(updated)
    result = replace(result, summary_rows=tuple(rows))
    interaction_dir = tmp_path / "interactions"
    paths = plot_residue_interactions(result, interaction_dir)
    top_dirs = sorted((interaction_dir / "plots" / "top_pairs").iterdir())
    assert len(top_dirs) == MAX_INDIVIDUAL_PAIR_PLOTS
    ranked = sorted(
        result.summary_rows,
        key=lambda row: (-float(row["std_minimum_distance_nm"]), row["pair_key"]),
    )
    assert {path.name for path in top_dirs} == {
        safe_pair_name(row["pair_key"])
        for row in ranked[:MAX_INDIVIDUAL_PAIR_PLOTS]
    }
    stems = {path.stem for path in paths}
    assert {
        "contact_occupancy_heatmap",
        "hydrogen_bond_occupancy_heatmap",
        "pair_mean_distance_nm",
        "pair_mean_distance_angstrom",
        "pair_mean_distance_dual_unit",
    } <= stems
    top_pair_stems = {path.stem for path in top_dirs[0].iterdir()}
    required_stems = {
        "com_distance_nm",
        "com_distance_angstrom",
        "com_distance_dual_unit",
        "minimum_distance_nm",
        "minimum_distance_angstrom",
        "minimum_distance_dual_unit",
        "contact_and_hbond_state",
    }
    assert required_stems <= top_pair_stems
    for stem in required_stems:
        assert {path.suffix for path in top_dirs[0].glob(f"{stem}.*")} == {
            ".png",
            ".pdf",
            ".svg",
            ".tiff",
        }


def test_heatmaps_mask_self_pairs_and_preserve_off_diagonal_occupancy(
    tmp_path, monkeypatch
):
    import matplotlib.axes

    captured: list[np.ma.MaskedArray] = []
    labels: list[str] = []
    original_imshow = matplotlib.axes.Axes.imshow
    original_text = matplotlib.axes.Axes.text

    def capture_imshow(axis, values, *args, **kwargs):
        captured.append(np.ma.array(values, copy=True))
        return original_imshow(axis, values, *args, **kwargs)

    def capture_text(axis, _x, _y, label, *args, **kwargs):
        labels.append(str(label))
        return original_text(axis, _x, _y, label, *args, **kwargs)

    def lightweight_save(_figure, output_base):
        paths = [output_base.with_suffix(suffix) for suffix in (".svg", ".pdf", ".tiff", ".png")]
        output_base.parent.mkdir(parents=True, exist_ok=True)
        for path in paths:
            path.write_bytes(b"test-figure")
        return paths

    monkeypatch.setattr(matplotlib.axes.Axes, "imshow", capture_imshow)
    monkeypatch.setattr(matplotlib.axes.Axes, "text", capture_text)
    monkeypatch.setattr(
        "analysis.residue_interaction_plotting._save_figure", lightweight_save
    )
    plot_residue_interactions(_synthetic_output_result(), tmp_path / "interactions")

    contact, hbond = captured[:2]
    assert np.diag(np.ma.getmaskarray(contact)).all()
    assert np.diag(np.ma.getmaskarray(hbond)).all()
    assert float(contact[0, 1]) == pytest.approx(1.0)
    assert float(hbond[0, 1]) == pytest.approx(0.5)
    assert np.ma.is_masked(hbond[0, 2])
    assert labels.count("—") >= 6
    assert "N/A" in labels


def test_run_publishes_atomically_reuses_valid_cache_and_rejects_corruption(
    tmp_path, monkeypatch
):
    def lightweight_save(_figure, output_base):
        paths = [output_base.with_suffix(suffix) for suffix in (".svg", ".pdf", ".tiff", ".png")]
        output_base.parent.mkdir(parents=True, exist_ok=True)
        for path in paths:
            path.write_bytes(b"test-figure")
        return paths

    monkeypatch.setattr(
        "analysis.residue_interaction_plotting._save_figure", lightweight_save
    )
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, 3.1),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    request.topology.write_text("topology", encoding="utf-8")
    request.trajectory.write_text("trajectory", encoding="utf-8")
    output_dir = tmp_path / "interactions"
    first = run_selected_residue_interactions(request, output_dir)
    assert first["status"] == "complete"
    assert first["cache_reused"] is False
    assert not list(tmp_path.glob(".si-*"))
    second = run_selected_residue_interactions(request, output_dir)
    assert second["cache_reused"] is True
    signature, _ = build_residue_interaction_signature(request)
    assert load_valid_residue_interaction_cache(output_dir, signature) is not None
    Path(first["timeseries_csv"]).write_text("corrupt", encoding="utf-8")
    assert load_valid_residue_interaction_cache(output_dir, signature) is None


def test_atomic_output_uses_short_same_directory_temporary_name(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import analysis.residue_interaction_plotting as plotting

    observed: list[Path] = []
    real_mkstemp = plotting.tempfile.mkstemp

    def capture_mkstemp(*, prefix: str, dir: str):
        descriptor, raw_path = real_mkstemp(prefix=prefix, dir=dir)
        observed.append(Path(raw_path))
        return descriptor, raw_path

    monkeypatch.setattr(plotting.tempfile, "mkstemp", capture_mkstemp)
    target = tmp_path / "data" / "selected_pair_hydrogen_bonds.csv"
    plotting._write_csv_atomic(target, ("value",), ({"value": 1},))

    assert target.read_text(encoding="utf-8") == "value\n1\n"
    assert len(observed) == 1
    assert observed[0].parent == target.parent
    assert observed[0].name.startswith(".tmp-")
    assert len(observed[0].name) <= 20
    assert target.stem not in observed[0].name


def test_plot_failure_keeps_numeric_outputs_but_is_not_a_complete_cache_hit(
    tmp_path, monkeypatch
):
    request = _two_atom_request(
        tmp_path,
        monkeypatch,
        (3.0, 3.1),
        (20.0, 20.0, 20.0, 90.0, 90.0, 90.0),
    )
    request.topology.write_text("topology", encoding="utf-8")
    request.trajectory.write_text("trajectory", encoding="utf-8")
    import analysis.residue_interaction_plotting as plotting

    calls = 0

    def fail_once(fig, output_base):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("simulated plot failure")
        paths = [output_base.with_suffix(suffix) for suffix in (".svg", ".pdf", ".tiff", ".png")]
        output_base.parent.mkdir(parents=True, exist_ok=True)
        for path in paths:
            path.write_bytes(b"test-figure")
        return paths

    monkeypatch.setattr(plotting, "_save_figure", fail_once)
    output_dir = tmp_path / "interactions"
    summary = run_selected_residue_interactions(request, output_dir)
    assert summary["status"] == "numeric_complete_plots_partial"
    assert Path(summary["timeseries_csv"]).is_file()
    manifest = json.loads(Path(summary["manifest"]).read_text(encoding="utf-8"))
    assert manifest["failed_plot_paths"]
    assert load_valid_residue_interaction_cache(
        output_dir, summary["signature"]
    ) is None
