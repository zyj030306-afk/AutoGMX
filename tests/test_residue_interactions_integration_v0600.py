"""Cross-feature selected-residue interaction regressions for AutoGMX 0.6.00.

The simulator intentionally contains duplicate ``resid=45`` values on two
chains.  Only B:45 and B:46 are selected.  Six stored frames move B:45 across
an orthorhombic box boundary while preserving one explicit LYS-H...ASP
hydrogen-bond geometry.  Production orchestration, CSV, plotting, manifests,
fingerprints, cache validation, staging, and promotion remain real.
"""

from __future__ import annotations

import csv
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import matplotlib.image as mpimg
import numpy as np
import pytest

import analysis.residue_dynamics as dynamics_module
import analysis.residue_dynamics_plotting as dynamics_plotting
import analysis.residue_interaction_plotting as interaction_plotting
from analysis.residue_dynamics import (
    ReferenceFrameRequest,
    ResidueDynamicsRequest,
    load_valid_residue_dynamics_cache,
    run_residue_dynamics,
)
from analysis.residue_interactions import ResidueInteractionRequest
from analysis.residue_interaction_plotting import (
    build_residue_interaction_signature,
    load_valid_residue_interaction_cache,
    run_selected_residue_interactions,
)
from analysis.residue_selection import (
    DihedralDefinition,
    ResidueCatalog,
    ResidueCatalogEntry,
)
from workflow.errors import WorkflowCancelled


FRAME_COUNT = 6
BOX_ANGSTROM = 20.0
SELECTED_KEYS = ("residue:1", "residue:2")
ATOM_NAMES = (
    "N", "CA", "C", "O", "CB",       # unselected A:45
    "NZ", "HZ1", "CB", "CG", "CD",  # selected B:45 LYS
    "N", "CA", "C", "O", "OD1",     # selected B:46 ASP
)
ATOM_MASSES = (
    14.0, 12.0, 12.0, 16.0, 12.0,
    14.0, 1.0, 12.0, 12.0, 12.0,
    14.0, 12.0, 12.0, 16.0, 16.0,
)
ATOM_ELEMENTS = (
    "N", "C", "C", "O", "C",
    "N", "H", "C", "C", "C",
    "N", "C", "C", "O", "O",
)


class _AtomGroup:
    def __init__(self, universe: "_Universe", indices) -> None:
        self._universe = universe
        self.indices = np.asarray(indices, dtype=int)

    def __len__(self) -> int:
        return len(self.indices)

    @property
    def n_atoms(self) -> int:
        return len(self)

    @property
    def positions(self) -> np.ndarray:
        return self._universe.frames[self._universe.frame, self.indices].copy()

    @property
    def names(self) -> np.ndarray:
        return self._universe.names[self.indices].copy()

    @property
    def masses(self) -> np.ndarray:
        return self._universe.masses[self.indices].copy()

    @property
    def elements(self) -> np.ndarray:
        return self._universe.elements[self.indices].copy()

    def __getitem__(self, indices) -> "_AtomGroup":
        selected = self.indices[np.asarray(indices)]
        return _AtomGroup(self._universe, np.atleast_1d(selected))


class _Trajectory:
    def __init__(self, universe: "_Universe") -> None:
        self._universe = universe
        self.times_ps = np.arange(FRAME_COUNT, dtype=float) * 10.0
        self.dimensions = np.repeat(
            np.asarray(
                [[BOX_ANGSTROM, BOX_ANGSTROM, BOX_ANGSTROM, 90.0, 90.0, 90.0]],
                dtype=float,
            ),
            FRAME_COUNT,
            axis=0,
        )
        self.visits: list[int] = []

    def __len__(self) -> int:
        return FRAME_COUNT

    @property
    def n_frames(self) -> int:
        return len(self)

    @property
    def ts(self):
        index = self._universe.frame
        return SimpleNamespace(
            frame=index,
            time=float(self.times_ps[index]),
            dimensions=self.dimensions[index].copy(),
        )

    def __getitem__(self, frame: int):
        frame = int(frame)
        if frame < 0 or frame >= len(self):
            raise IndexError(frame)
        self._universe.frame = frame
        self.visits.append(frame)
        return self.ts

    def __iter__(self):
        for frame in range(len(self)):
            yield self[frame]

    def rewind(self) -> None:
        self._universe.frame = 0


class _Bonds:
    def __init__(self, indices) -> None:
        self.indices = np.asarray(indices, dtype=int).reshape((-1, 2))


class _Universe:
    def __init__(self, *, explicit_hydrogen: bool = True) -> None:
        self.names = np.asarray(ATOM_NAMES, dtype=object)
        self.masses = np.asarray(ATOM_MASSES, dtype=float)
        self.elements = np.asarray(ATOM_ELEMENTS, dtype=object)
        self.frames = _six_frames()
        self.frame = 0
        self.atoms = _AtomGroup(self, np.arange(len(ATOM_NAMES)))
        self.bonds = _Bonds(((5, 6),) if explicit_hydrogen else ())
        self.trajectory = _Trajectory(self)


def _six_frames() -> np.ndarray:
    frames: list[np.ndarray] = []
    donor_x = (18.0, 18.4, 18.8, 19.2, 19.6, 0.0)
    for frame, x in enumerate(donor_x):
        positions = np.asarray(
            [
                [8.0, 0.0, 0.0],
                [9.2, 0.0, 0.0],
                [9.2, 1.3, 0.0],
                [9.2, 1.3, 1.1],
                [8.8, -1.0, 0.6],
                [x, 0.0, 0.0],
                [(x + 1.0) % BOX_ANGSTROM, 0.0, 0.0],
                [x, 5.0, 0.0],
                [x, 5.0, 1.0 + 0.05 * frame],
                [(x + 1.0) % BOX_ANGSTROM, 5.0, 1.0],
                [10.0, 3.0, 0.0],
                [10.0, 4.2, 0.0],
                [10.0, 4.2, 1.3],
                [10.0, 3.0, 1.3],
                [2.0, 0.0, 0.0],
            ],
            dtype=float,
        )
        frames.append(positions)
    return np.stack(frames)


def _cell_matrix(dimensions) -> np.ndarray:
    a, b, c, alpha_deg, beta_deg, gamma_deg = np.asarray(dimensions, dtype=float)
    alpha, beta, gamma = np.deg2rad((alpha_deg, beta_deg, gamma_deg))
    va = np.asarray([a, 0.0, 0.0])
    vb = np.asarray([b * np.cos(gamma), b * np.sin(gamma), 0.0])
    cx = c * np.cos(beta)
    cy = c * (np.cos(alpha) - np.cos(beta) * np.cos(gamma)) / np.sin(gamma)
    cz = math.sqrt(max(0.0, c * c - cx * cx - cy * cy))
    return np.vstack((va, vb, np.asarray([cx, cy, cz])))


def _minimum_vectors(vectors, box) -> np.ndarray:
    values = np.asarray(vectors, dtype=float)
    if box is None:
        return values.copy()
    cell = _cell_matrix(box)
    fractional = values @ np.linalg.inv(cell)
    fractional -= np.round(fractional)
    return fractional @ cell


def _distance_array(first, second, box=None) -> np.ndarray:
    vectors = (
        np.asarray(second, dtype=float)[None, :, :]
        - np.asarray(first, dtype=float)[:, None, :]
    )
    distances = np.linalg.norm(
        _minimum_vectors(vectors.reshape((-1, 3)), box), axis=1
    )
    return distances.reshape((len(first), len(second)))


def _install_fake_mdanalysis(
    monkeypatch: pytest.MonkeyPatch,
    *,
    explicit_hydrogen: bool = True,
) -> _Universe:
    universe = _Universe(explicit_hydrogen=explicit_hydrogen)
    mda = ModuleType("MDAnalysis")
    mda.Universe = lambda *args, **kwargs: universe  # type: ignore[attr-defined]
    lib = ModuleType("MDAnalysis.lib")
    distances = ModuleType("MDAnalysis.lib.distances")
    distances.distance_array = _distance_array  # type: ignore[attr-defined]
    distances.minimize_vectors = _minimum_vectors  # type: ignore[attr-defined]
    lib.distances = distances  # type: ignore[attr-defined]
    mda.lib = lib  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MDAnalysis", mda)
    monkeypatch.setitem(sys.modules, "MDAnalysis.lib", lib)
    monkeypatch.setitem(sys.modules, "MDAnalysis.lib.distances", distances)
    return universe


def _entry(
    key: str,
    chain: str,
    resid: int,
    resname: str,
    residue_index: int,
    atom_indices: tuple[int, ...],
    heavy_atom_indices: tuple[int, ...],
    dihedrals: tuple[DihedralDefinition, ...] = (),
) -> ResidueCatalogEntry:
    return ResidueCatalogEntry(
        key=key,
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname=resname,
        residue_index=residue_index,
        atom_indices=atom_indices,
        heavy_atom_indices=heavy_atom_indices,
        atom_names=tuple(ATOM_NAMES[index] for index in atom_indices),
        atom_masses=tuple(ATOM_MASSES[index] for index in atom_indices),
        dihedrals=dihedrals,
    )


def _catalog() -> ResidueCatalog:
    return ResidueCatalog(
        entries=(
            _entry("residue:0", "A", 45, "SER", 0, (0, 1, 2, 3, 4), (0, 1, 2, 3, 4)),
            _entry(
                "residue:1",
                "B",
                45,
                "LYS",
                1,
                (5, 6, 7, 8, 9),
                (5, 7, 8, 9),
                (DihedralDefinition("chi1", (5, 7, 8, 9)),),
            ),
            _entry("residue:2", "B", 46, "ASP", 2, (10, 11, 12, 13, 14), (10, 11, 12, 13, 14)),
        ),
        topology_atom_count=len(ATOM_NAMES),
        chain_source="segid",
        warning=None,
    )


def _inputs(tmp_path: Path) -> tuple[Path, Path]:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "viewer_full.xtc"
    topology.write_bytes(b"two-chain-topology-v0600")
    trajectory.write_bytes(b"six-frame-pbc-trajectory-v0600")
    return topology, trajectory


def _dynamics_request(
    tmp_path: Path,
    output_dir: Path,
    *,
    selected_keys: tuple[str, ...] = SELECTED_KEYS,
    analyze_interactions: bool,
) -> ResidueDynamicsRequest:
    topology, trajectory = _inputs(tmp_path)
    return ResidueDynamicsRequest(
        topology=topology,
        trajectory=trajectory,
        catalog=_catalog(),
        selected_keys=selected_keys,
        reference=ReferenceFrameRequest(),
        output_dir=output_dir,
        analyze_interactions=analyze_interactions,
    )


def _interaction_request(
    tmp_path: Path,
    *,
    selected_keys: tuple[str, ...] = SELECTED_KEYS,
) -> ResidueInteractionRequest:
    topology, trajectory = _inputs(tmp_path)
    return ResidueInteractionRequest(
        topology=topology,
        trajectory=trajectory,
        catalog=_catalog(),
        selected_keys=selected_keys,
    )


def _stub_save_figure(_figure, output_base: Path) -> list[Path]:
    paths: list[Path] = []
    for suffix in (".png", ".tiff", ".pdf", ".svg"):
        path = Path(output_base).with_suffix(suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"simulated:{path.name}\n".encode("ascii"))
        paths.append(path)
    return paths


def _save_real_png(figure, output_base: Path) -> list[Path]:
    """Keep the integration probe fast while still creating real raster data."""

    path = Path(output_base).with_suffix(".png")
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, format="png", dpi=80, bbox_inches="tight")
    return [path]


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _assert_image(path: Path) -> None:
    assert path.is_file() and path.stat().st_size > 0
    image = np.asarray(mpimg.imread(path))
    assert image.ndim >= 2
    assert image.shape[0] > 0 and image.shape[1] > 0


def _nested_mapping_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key))
            keys.update(_nested_mapping_keys(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            keys.update(_nested_mapping_keys(item))
    return keys


def test_six_frame_selected_only_pipeline_off_on_units_real_plots_and_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(dynamics_plotting, "_save_figure", _stub_save_figure)
    monkeypatch.setattr(interaction_plotting, "_save_figure", _save_real_png)
    output = tmp_path / "analysis" / "selected_residues"
    output.parent.mkdir(parents=True)
    viewer_session = output.parent / "viewer_session.json"
    focus_state = output.parent / "selected_residues.state"
    viewer_session.write_text(
        json.dumps({"autogmx_version": "0.5.99", "vmd_processing_revision": 2, "viewer_frame_step": 3}),
        encoding="utf-8",
    )
    focus_state.write_text("revision 1\nmode context\n", encoding="utf-8")

    off = run_residue_dynamics(
        _dynamics_request(
            tmp_path, output, analyze_interactions=False
        )
    )
    off_manifest = json.loads(Path(str(off["manifest"])).read_text(encoding="utf-8"))
    assert off_manifest["interactions"] == {
        "requested": False,
        "status": "not_requested",
    }
    assert not (output / "interactions").exists()

    calls: list[tuple[str, ...]] = []
    real_analyze = interaction_plotting.analyze_selected_residue_interactions

    def counted_analyze(request, **kwargs):
        calls.append(tuple(request.selected_keys))
        return real_analyze(request, **kwargs)

    monkeypatch.setattr(
        interaction_plotting, "analyze_selected_residue_interactions", counted_analyze
    )
    request = _dynamics_request(tmp_path, output, analyze_interactions=True)
    on = run_residue_dynamics(request)
    assert calls == [SELECTED_KEYS]
    assert on["cache_reused"] is False

    manifest = json.loads(Path(str(on["manifest"])).read_text(encoding="utf-8"))
    interaction_root = output / "interactions"
    interaction_manifest = json.loads(
        (interaction_root / "interaction_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["status"] == "complete"
    assert manifest["frame_count"] == FRAME_COUNT
    assert manifest["methods"]["every_stored_frame"] is True
    assert manifest["interactions"]["status"] == "complete"
    assert interaction_manifest["frame_count"] == FRAME_COUNT
    assert interaction_manifest["methods"]["every_stored_frame"] is True
    assert interaction_manifest["selected_keys"] == list(SELECTED_KEYS)

    residue_rows = _read_csv(Path(str(on["timeseries_csv"])))
    assert len(residue_rows) == FRAME_COUNT * len(SELECTED_KEYS)
    assert {row["residue_key"] for row in residue_rows} == set(SELECTED_KEYS)
    assert {int(row["frame_number"]) for row in residue_rows} == set(range(1, 7))
    assert "residue:0" not in json.dumps(residue_rows)
    for row in residue_rows:
        assert float(row["rmsd_angstrom"]) == pytest.approx(float(row["rmsd_nm"]) * 10.0)
        assert float(row["com_displacement_angstrom"]) == pytest.approx(
            float(row["com_displacement_nm"]) * 10.0
        )
        assert {
            "phi_deg", "phi_unwrapped_deg", "psi_deg", "psi_unwrapped_deg",
            "chi1_deg", "chi1_unwrapped_deg", "chi2_deg", "chi2_unwrapped_deg",
            "chi3_deg", "chi3_unwrapped_deg", "chi4_deg", "chi4_unwrapped_deg",
        } <= set(row)
    assert any(
        row["residue_key"] == "residue:1" and math.isfinite(float(row["chi1_deg"]))
        for row in residue_rows
    )

    rmsf_rows = _read_csv(Path(str(on["rmsf_csv"])))
    assert {row["residue_key"] for row in rmsf_rows} == set(SELECTED_KEYS)
    assert {row["row_type"] for row in rmsf_rows} == {"atom", "residue_summary"}
    for row in rmsf_rows:
        assert float(row["rmsf_angstrom"]) == pytest.approx(float(row["rmsf_nm"]) * 10.0)

    pair_csv = interaction_root / "data" / "selected_pair_timeseries.csv"
    pair_text = pair_csv.read_text(encoding="utf-8")
    pair_rows = _read_csv(pair_csv)
    assert len(pair_rows) == FRAME_COUNT
    assert {row["first_key"] for row in pair_rows} | {
        row["second_key"] for row in pair_rows
    } == set(SELECTED_KEYS)
    assert "residue:0" not in pair_text
    assert [int(row["frame_number"]) for row in pair_rows] == list(range(1, 7))
    minimum = [float(row["minimum_distance_nm"]) for row in pair_rows]
    assert minimum == pytest.approx([0.40, 0.36, 0.32, 0.28, 0.24, 0.20])
    assert max(abs(second - first) for first, second in zip(minimum, minimum[1:])) < 0.1
    for row, expected_hbond_count in zip(pair_rows, (0, 0, 1, 1, 1, 1)):
        assert float(row["com_distance_angstrom"]) == pytest.approx(
            float(row["com_distance_nm"]) * 10.0
        )
        assert float(row["minimum_distance_angstrom"]) == pytest.approx(
            float(row["minimum_distance_nm"]) * 10.0
        )
        assert row["hydrogen_bond_status"] == "available"
        assert int(row["hydrogen_bond_count"]) == expected_hbond_count

    summary_rows = _read_csv(interaction_root / "data" / "selected_pair_summary.csv")
    assert len(summary_rows) == 1
    for stem in (
        "mean_minimum_distance", "std_minimum_distance",
        "minimum_distance", "maximum_distance",
    ):
        assert float(summary_rows[0][f"{stem}_angstrom"]) == pytest.approx(
            float(summary_rows[0][f"{stem}_nm"]) * 10.0
        )
    hbond_rows = _read_csv(
        interaction_root / "data" / "selected_pair_hydrogen_bonds.csv"
    )
    assert len(hbond_rows) == 4
    assert all(
        float(row["distance_angstrom"])
        == pytest.approx(float(row["distance_nm"]) * 10.0)
        for row in hbond_rows
    )

    plots = interaction_root / "plots"
    for stem in (
        "contact_occupancy_heatmap",
        "hydrogen_bond_occupancy_heatmap",
        "pair_mean_distance_nm",
        "pair_mean_distance_angstrom",
        "pair_mean_distance_dual_unit",
    ):
        _assert_image(plots / f"{stem}.png")
    top_pair = next((plots / "top_pairs").iterdir())
    for stem in (
        "com_distance_nm", "com_distance_angstrom", "com_distance_dual_unit",
        "minimum_distance_nm", "minimum_distance_angstrom",
        "minimum_distance_dual_unit", "contact_and_hbond_state",
    ):
        _assert_image(top_pair / f"{stem}.png")

    signature = str(manifest["interactions"]["signature"])
    assert load_valid_residue_interaction_cache(interaction_root, signature) is not None
    assert load_valid_residue_dynamics_cache(output, str(on["signature"])) is not None
    viewer_session.write_text('{"viewer_frame_step": 99, "representation": "VDW"}', encoding="utf-8")
    focus_state.write_text("revision 900\nmode selected_only\n", encoding="utf-8")
    cached = run_residue_dynamics(request)
    assert cached["cache_reused"] is True
    assert cached["interactions"]["cache_reused"] is True
    assert calls == [SELECTED_KEYS]
    assert cached["interactions"]["signature"] == signature
    signature_keys = _nested_mapping_keys(interaction_manifest["signature_payload"])
    assert {
        "viewer_frame_step", "viewer_frame_step_source", "representation",
        "focus_mode", "playback_state", "vmd_processing_revision",
    }.isdisjoint(signature_keys)


def test_cross_layer_corruption_threshold_selection_missing_h_and_plot_partial(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(dynamics_plotting, "_save_figure", _stub_save_figure)
    monkeypatch.setattr(interaction_plotting, "_save_figure", _stub_save_figure)
    output = tmp_path / "selected_residues"
    request = _dynamics_request(tmp_path, output, analyze_interactions=True)

    calls: list[tuple[str, ...]] = []
    real_analyze = interaction_plotting.analyze_selected_residue_interactions

    def counted_analyze(interaction_request, **kwargs):
        calls.append(tuple(interaction_request.selected_keys))
        return real_analyze(interaction_request, **kwargs)

    monkeypatch.setattr(
        interaction_plotting, "analyze_selected_residue_interactions", counted_analyze
    )
    first = run_residue_dynamics(request)
    assert len(calls) == 1
    pair_csv = output / "interactions" / "data" / "selected_pair_timeseries.csv"
    pair_csv.write_text("corrupt pair csv", encoding="utf-8")
    repaired_csv = run_residue_dynamics(request)
    assert repaired_csv["cache_reused"] is False
    assert len(calls) == 2
    assert len(_read_csv(pair_csv)) == FRAME_COUNT

    nested_manifest = output / "interactions" / "interaction_manifest.json"
    nested_manifest.write_text("{broken json", encoding="utf-8")
    repaired_manifest = run_residue_dynamics(request)
    assert repaired_manifest["cache_reused"] is False
    assert len(calls) == 3
    assert json.loads(nested_manifest.read_text(encoding="utf-8"))["status"] == "complete"

    direct = _interaction_request(tmp_path)
    direct_output = tmp_path / "threshold_interactions"
    baseline = run_selected_residue_interactions(direct, direct_output)
    changed = run_selected_residue_interactions(
        replace(direct, contact_cutoff_nm=0.40), direct_output
    )
    assert changed["signature"] != baseline["signature"]
    assert changed["cache_reused"] is False

    changed_selection = _dynamics_request(
        tmp_path,
        output,
        selected_keys=("residue:0", "residue:2"),
        analyze_interactions=True,
    )
    selection_summary = run_residue_dynamics(changed_selection)
    changed_text = (
        output / "interactions" / "data" / "selected_pair_timeseries.csv"
    ).read_text(encoding="utf-8")
    assert "residue:0" in changed_text and "residue:2" in changed_text
    assert "residue:1" not in changed_text
    assert selection_summary["interactions"]["status"] == "complete"

    _install_fake_mdanalysis(monkeypatch, explicit_hydrogen=False)
    missing_h_output = tmp_path / "missing_h"
    missing_h = run_residue_dynamics(
        _dynamics_request(
            tmp_path, missing_h_output, analyze_interactions=True
        )
    )
    missing_rows = _read_csv(
        missing_h_output / "interactions" / "data" / "selected_pair_timeseries.csv"
    )
    assert missing_h["status"] == "complete"
    assert missing_h["interactions"]["status"] == "complete"
    assert {row["hydrogen_bond_status"] for row in missing_rows} == {"unavailable"}
    assert {row["hydrogen_bond_count"].strip().lower() for row in missing_rows} <= {
        "", "nan"
    }
    assert any("unavailable" in warning for warning in missing_h["warnings"])

    _install_fake_mdanalysis(monkeypatch)
    fail_count = 0

    def fail_one_plot(figure, output_base: Path) -> list[Path]:
        nonlocal fail_count
        fail_count += 1
        if fail_count == 1:
            raise OSError("simulated one-plot failure")
        return _stub_save_figure(figure, output_base)

    monkeypatch.setattr(interaction_plotting, "_save_figure", fail_one_plot)
    partial_output = tmp_path / "plot_partial"
    partial = run_residue_dynamics(
        _dynamics_request(tmp_path, partial_output, analyze_interactions=True)
    )
    partial_manifest = json.loads(
        (partial_output / "selection_manifest.json").read_text(encoding="utf-8")
    )
    nested_partial = json.loads(
        (partial_output / "interactions" / "interaction_manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert partial["status"] == "numeric_complete_plots_partial"
    assert partial_manifest["interactions"]["status"] == "numeric_complete_plots_partial"
    assert nested_partial["failed_plot_paths"]
    assert Path(str(partial["timeseries_csv"])).is_file()
    assert Path(str(partial["rmsf_csv"])).is_file()
    changed_signature, _ = build_residue_interaction_signature(_interaction_request(tmp_path))
    assert load_valid_residue_interaction_cache(
        partial_output / "interactions", changed_signature
    ) is None


def test_cancellation_after_per_residue_outputs_never_promotes_combined_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(dynamics_plotting, "_save_figure", _stub_save_figure)
    output = tmp_path / "cancelled_selected_residues"
    observed = {"per_residue_ready": False}

    def cancel_pairwise(_request, interaction_output, **_kwargs):
        staging = Path(interaction_output).parent
        observed["per_residue_ready"] = (
            staging / "data" / "selected_residue_timeseries.csv"
        ).is_file() and (
            staging / "data" / "selected_residue_rmsf.csv"
        ).is_file()
        raise WorkflowCancelled("cancel after per-residue output")

    monkeypatch.setattr(
        dynamics_module, "run_selected_residue_interactions", cancel_pairwise
    )
    with pytest.raises(WorkflowCancelled, match="cancel after"):
        run_residue_dynamics(
            _dynamics_request(tmp_path, output, analyze_interactions=True)
        )
    assert observed["per_residue_ready"] is True
    assert not (output / "selection_manifest.json").exists()
    assert not output.exists()
    assert not list(tmp_path.glob(".sr-*"))


def test_interaction_directory_promotion_retries_transient_windows_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    destination = tmp_path / "interactions"
    destination.mkdir()
    (destination / "version.txt").write_text("old", encoding="utf-8")
    staging = tmp_path / ".interactions.staging-test"
    staging.mkdir()
    (staging / "version.txt").write_text("new", encoding="utf-8")
    real_replace = interaction_plotting.os.replace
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

    monkeypatch.setattr(interaction_plotting.os, "replace", transient_replace)
    monkeypatch.setattr(interaction_plotting.time, "sleep", delays.append)

    interaction_plotting._promote_directory(staging, destination)

    assert promotion_attempts == 3
    assert delays == list(interaction_plotting._PROMOTION_RETRY_DELAYS[:2])
    assert (destination / "version.txt").read_text(encoding="utf-8") == "new"
    assert not staging.exists()
    assert not list(tmp_path.glob(".interactions.backup-*"))
