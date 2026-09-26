"""Cross-feature selected-residue regressions for AutoGMX 0.5.99.

These tests deliberately join the topology catalog, chain-safe VMD focus
state, processed trajectory cache, and every-frame numerical analysis.  The
external MDAnalysis/GROMACS file readers are simulated, while the production
orchestrators, cache manifests, CSV writers, and plot dispatch remain real.
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

import analysis.residue_dynamics as dynamics_module
import analysis.residue_dynamics_plotting as plotting_module
import analysis.vmd_integration as vmd_module
from analysis.residue_dynamics import (
    ReferenceFrameRequest,
    ResidueDynamicsRequest,
    load_valid_residue_dynamics_cache,
    run_residue_dynamics,
)
from analysis.residue_selection import (
    ResidueCatalog,
    ResidueCatalogEntry,
    build_residue_catalog,
    parse_residue_expression,
)
from analysis.vmd_integration import prepare_vmd_session
from analysis.vmd_residue_focus import (
    FocusGroup,
    ResidueFocusRequest,
    parse_focus_state,
    read_focus_ack,
    update_focus_state,
)
from workflow.errors import WorkflowCancelled


ATOM_NAMES = (
    "N", "CA", "C", "O", "CB",
    "N", "CA", "C", "O", "CB",
    "C1", "OW", "NA",
)
PROTEIN_ATOM_COUNT = 10
SYSTEM_ATOM_COUNT = len(ATOM_NAMES)
FRAME_COUNT = 6


class _TopologyAtomGroup:
    def __init__(
        self,
        indices=(),
        names=(),
        *,
        masses=(),
        elements=(),
        chain_ids=(),
        residues=(),
        fragments=(),
        bonds=(),
    ) -> None:
        self.indices = tuple(indices)
        self.names = tuple(names)
        self.masses = tuple(masses)
        self.elements = tuple(elements)
        self.chainIDs = tuple(chain_ids)
        self.residues = tuple(residues)
        self.fragments = tuple(fragments)
        self.bonds = tuple(bonds)

    def __len__(self) -> int:
        return len(self.indices)

    @property
    def n_atoms(self) -> int:
        return len(self)


@dataclass(frozen=True)
class _Segment:
    ix: int
    segid: str


class _TopologyResidue:
    def __init__(self, index: int, chain: str, atom_start: int) -> None:
        self.ix = index
        self.resid = 45
        self.resname = "SER"
        self.segid = chain
        self.icode = ""
        self.segment = _Segment(index, chain)
        indices = tuple(range(atom_start, atom_start + 5))
        names = ATOM_NAMES[atom_start:atom_start + 5]
        self.atoms = _TopologyAtomGroup(
            indices,
            names,
            masses=(14.0, 12.0, 12.0, 16.0, 12.0),
            elements=("N", "C", "C", "O", "C"),
            chain_ids=(chain,) * 5,
        )


class _TopologyUniverse:
    def __init__(self) -> None:
        residues = (
            _TopologyResidue(0, "A", 0),
            _TopologyResidue(1, "B", 5),
        )
        fragments = (
            _TopologyAtomGroup(indices=range(0, 5)),
            _TopologyAtomGroup(indices=range(5, 10)),
        )
        self._protein = _TopologyAtomGroup(
            indices=range(PROTEIN_ATOM_COUNT),
            names=ATOM_NAMES[:PROTEIN_ATOM_COUNT],
            residues=residues,
            fragments=fragments,
            bonds=(),
        )
        self.atoms = _TopologyAtomGroup(
            indices=range(SYSTEM_ATOM_COUNT), names=ATOM_NAMES,
        )

    def select_atoms(self, selection: str) -> _TopologyAtomGroup:
        assert selection == "protein"
        return self._protein


class _DynamicsTimestep:
    def __init__(self, frame: int, time_ps: float) -> None:
        self.frame = frame
        self.time = time_ps


class _DynamicsAtomGroup:
    def __init__(self, universe: "_DynamicsUniverse", indices) -> None:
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
            self._universe.frame, self.indices,
        ].copy()

    @property
    def names(self) -> np.ndarray:
        return self._universe.names[self.indices].copy()

    def __getitem__(self, indices) -> "_DynamicsAtomGroup":
        chosen = self.indices[np.asarray(indices)]
        return _DynamicsAtomGroup(self._universe, np.atleast_1d(chosen))


class _DynamicsTrajectory:
    def __init__(self, universe: "_DynamicsUniverse", times_ps: np.ndarray) -> None:
        self._universe = universe
        self.times_ps = np.asarray(times_ps, dtype=float)
        self.visits: list[int] = []

    def __len__(self) -> int:
        return len(self.times_ps)

    @property
    def n_frames(self) -> int:
        return len(self)

    @property
    def ts(self) -> _DynamicsTimestep:
        frame = self._universe.frame
        return _DynamicsTimestep(frame, float(self.times_ps[frame]))

    def __getitem__(self, frame: int) -> _DynamicsTimestep:
        frame = int(frame)
        if frame < 0 or frame >= len(self):
            raise IndexError(frame)
        self._universe.frame = frame
        self.visits.append(frame)
        return self.ts

    def rewind(self) -> None:
        self._universe.frame = 0


class _DynamicsUniverse:
    def __init__(self) -> None:
        base = np.asarray(
            [
                [0.0, 0.0, 0.0],
                [1.3, 0.0, 0.0],
                [1.4, 1.4, 0.0],
                [1.5, 1.5, 1.0],
                [1.1, -1.1, 0.6],
                [4.0, 0.1, 0.2],
                [5.3, 0.2, 0.1],
                [5.4, 1.6, 0.5],
                [5.5, 1.7, 1.5],
                [5.2, -1.0, 0.9],
                [8.0, 0.0, 0.0],
                [9.0, 0.0, 0.0],
                [10.0, 0.0, 0.0],
            ],
            dtype=float,
        )
        frames: list[np.ndarray] = []
        for frame in range(FRAME_COUNT):
            local = base.copy()
            local[9] += np.asarray([0.2 * frame, 0.05 * frame, 0.0])
            angle = 0.07 * frame
            rotation = np.asarray(
                [
                    [np.cos(angle), -np.sin(angle), 0.0],
                    [np.sin(angle), np.cos(angle), 0.0],
                    [0.0, 0.0, 1.0],
                ]
            )
            translation = np.asarray([1.5 * frame, -0.8 * frame, 0.2 * frame])
            frames.append(local @ rotation + translation)
        self.frames = np.stack(frames)
        self.names = np.asarray(ATOM_NAMES, dtype=object)
        self.frame = 0
        self.atoms = _DynamicsAtomGroup(self, range(SYSTEM_ATOM_COUNT))
        self.trajectory = _DynamicsTrajectory(
            self, np.arange(FRAME_COUNT, dtype=float) * 1000.0,
        )


@dataclass
class _FakeWorld:
    topology: _TopologyUniverse
    dynamics: _DynamicsUniverse
    universe_calls: list[tuple[tuple[object, ...], dict[str, object]]]


def _install_fake_mdanalysis(
    monkeypatch: pytest.MonkeyPatch,
) -> _FakeWorld:
    world = _FakeWorld(_TopologyUniverse(), _DynamicsUniverse(), [])
    module = ModuleType("MDAnalysis")

    def universe_factory(*args, **kwargs):
        world.universe_calls.append((tuple(args), dict(kwargs)))
        if kwargs == {"topology_format": "TPR"} and len(args) == 1:
            return world.topology
        if not kwargs and len(args) == 2:
            return world.dynamics
        raise AssertionError(f"unexpected fake MDAnalysis call: {args!r}, {kwargs!r}")

    module.Universe = universe_factory  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "MDAnalysis", module)
    return world


def _gro_text() -> str:
    residue_rows = (
        *((45, "SER", name) for name in ATOM_NAMES[:5]),
        *((45, "SER", name) for name in ATOM_NAMES[5:10]),
        (46, "L01", "C1"),
        (47, "SOL", "OW"),
        (48, "NA", "NA"),
    )
    rows = ["two-chain integration fixture", str(len(residue_rows))]
    for serial, (resid, resname, atom_name) in enumerate(residue_rows, start=1):
        rows.append(
            f"{resid:5d}{resname:<5}{atom_name:>5}{serial:5d}"
            f"{0.01 * serial:8.3f}{0.02 * serial:8.3f}{0.03 * serial:8.3f}"
        )
    rows.append("  4.00000  4.00000  4.00000")
    return "\n".join(rows) + "\n"


class _RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def run(self, command, **kwargs):
        argv = [str(item) for item in command]
        self.calls.append((argv, kwargs))
        for raw_output in kwargs.get("expected_outputs", ()):
            path = Path(raw_output)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".gro":
                path.write_text(_gro_text(), encoding="utf-8")
            else:
                path.write_bytes(f"simulated:{path.name}\n".encode("ascii"))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> SimpleNamespace:
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"topology-v1")
    trajectory.write_bytes(b"six-frame-trajectory-v1")
    coordinates.write_text(_gro_text(), encoding="utf-8")
    return SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=coordinates,
        ligand_resnames=["L01"],
    )


def _trajectory_metadata(_path: Path) -> dict[str, object]:
    return {
        "frames": FRAME_COUNT,
        "atoms": SYSTEM_ATOM_COUNT,
        "start_ps": 0.0,
        "end_ps": 5000.0,
        "dt_ps": 1000.0,
        "inspection_method": "two-chain integration simulator",
        "warning": None,
    }


def _focus(entry: ResidueCatalogEntry, mode: str = "context") -> ResidueFocusRequest:
    return ResidueFocusRequest(
        mode,
        (FocusGroup(entry.key, 4, entry.atom_indices),),
    )


def _stub_save_figure(_figure, output_base: Path) -> list[Path]:
    paths: list[Path] = []
    for suffix in (".svg", ".pdf", ".tiff", ".png"):
        path = Path(output_base).with_suffix(suffix)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"simulated publication figure")
        paths.append(path)
    return paths


def _request(
    inputs: SimpleNamespace,
    trajectory: Path,
    catalog: ResidueCatalog,
    selected_keys: tuple[str, ...],
    output_dir: Path,
    *,
    reference: ReferenceFrameRequest | None = None,
) -> ResidueDynamicsRequest:
    return ResidueDynamicsRequest(
        topology=inputs.topology,
        trajectory=trajectory,
        catalog=catalog,
        selected_keys=selected_keys,
        reference=reference or ReferenceFrameRequest(),
        output_dir=output_dir,
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_two_chain_focus_to_vmd_and_every_frame_dynamics_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(vmd_module, "_trajectory_reader_metadata", _trajectory_metadata)
    monkeypatch.setattr(plotting_module, "_save_figure", _stub_save_figure)
    inputs = _inputs(tmp_path)

    catalog = build_residue_catalog(inputs.topology)
    assert [(item.chain_label, item.resid) for item in catalog.entries] == [
        ("A", 45),
        ("B", 45),
    ]
    resolution = parse_residue_expression("B:45", catalog)
    assert resolution.errors == ()
    assert len(resolution.entries) == 1
    selected = resolution.entries[0]
    assert selected.chain_label == "B"
    assert selected.atom_indices == (5, 6, 7, 8, 9)

    first_runner = _RecordingRunner()
    session = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=first_runner,
        viewer_frame_step=3,
        viewer_frame_step_source="manual",
        viewer_show_solvent_and_ions=True,
        viewer_multimer_mode=True,
        viewer_residue_focus=_focus(selected, "context"),
        detected_protein_chain_count=2,
        multimer_detection_source="TPR segments",
        enforce_disk_space=False,
    )
    state_path = Path(str(session["viewer_residue_focus_state_path"]))
    state = parse_focus_state(state_path)
    assert state.focus.mode == "context"
    assert state.focus.groups[0].atom_indices == selected.atom_indices
    viewer_trajectory = Path(str(session["trajectory"]))
    viewer_hash = _sha256(viewer_trajectory)
    assert session["viewer_frame_step"] == 3
    assert session["multimer_cluster_group"] == "Multimer_Aggregate"
    assert (viewer_trajectory.parent / "intermediate" / "viewer_cluster.xtc").is_file()

    script = Path(str(session["script"])).read_text(encoding="utf-8")
    assert "mol addfile $autogmx_trajectory type xtc first 0 last -1 step 3" in script
    assert "animate style Loop" in script
    assert "{ animate forward }" in script
    assert "AutoGMX VMD multimer display: on" in script
    assert "selected_residues.state" in script

    live_revision = update_focus_state(
        state_path.parent, _focus(selected, "selected_only")
    )
    assert live_revision == 2
    assert parse_focus_state(state_path).focus.mode == "selected_only"
    assert _sha256(viewer_trajectory) == viewer_hash

    cached_runner = _RecordingRunner()
    cached = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=cached_runner,
        viewer_frame_step=3,
        viewer_frame_step_source="manual",
        viewer_show_solvent_and_ions=True,
        viewer_multimer_mode=True,
        viewer_residue_focus=_focus(selected, "selected_only"),
        detected_protein_chain_count=2,
        multimer_detection_source="TPR segments",
        enforce_disk_space=False,
    )
    assert cached["reused"] is True
    assert cached_runner.calls == []
    assert cached["signature"] == session["signature"]
    assert _sha256(viewer_trajectory) == viewer_hash

    summary = run_residue_dynamics(
        _request(
            inputs,
            viewer_trajectory,
            catalog,
            (selected.key,),
            tmp_path / "analysis" / "selected_residues",
        )
    )
    rows = list(
        csv.DictReader(
            Path(str(summary["timeseries_csv"])).open(
                encoding="utf-8", newline="",
            )
        )
    )
    assert len(rows) == FRAME_COUNT
    assert [int(row["frame_number"]) for row in rows] == list(range(1, 7))
    assert all(row["residue_key"] == selected.key for row in rows)
    for row in rows:
        assert float(row["rmsd_angstrom"]) == pytest.approx(
            float(row["rmsd_nm"]) * 10.0
        )
        assert float(row["com_displacement_angstrom"]) == pytest.approx(
            float(row["com_displacement_nm"]) * 10.0
        )

    manifest = json.loads(
        Path(str(summary["manifest"])).read_text(encoding="utf-8")
    )
    assert manifest["frame_count"] == FRAME_COUNT
    assert manifest["methods"]["every_stored_frame"] is True
    assert manifest["result_metadata"]["every_stored_frame"] is True
    assert manifest["selected_residues"][0]["chain_label"] == "B"
    plot_names = {Path(path).name for path in summary["plot_paths"]}
    assert {"rmsd_nm.png", "rmsd_angstrom.png", "rmsd_dual_unit.png"} <= plot_names
    assert {
        "com_displacement_nm.png",
        "com_displacement_angstrom.png",
        "com_displacement_dual_unit.png",
    } <= plot_names


def test_numerical_cache_tracks_selection_reference_and_output_corruption(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(plotting_module, "_save_figure", _stub_save_figure)
    inputs = _inputs(tmp_path)
    catalog = build_residue_catalog(inputs.topology)
    by_chain = {item.chain_label: item for item in catalog.entries}
    output = tmp_path / "selected_residues"

    real_analyze = dynamics_module.analyze_selected_residues
    calls: list[tuple[tuple[str, ...], str, float | None]] = []

    def counted_analyze(request, **kwargs):
        calls.append(
            (
                tuple(request.selected_keys),
                request.reference.mode,
                request.reference.value,
            )
        )
        return real_analyze(request, **kwargs)

    monkeypatch.setattr(dynamics_module, "analyze_selected_residues", counted_analyze)
    first_request = _request(
        inputs,
        inputs.trajectory,
        catalog,
        (by_chain["B"].key,),
        output,
    )
    first = run_residue_dynamics(first_request)
    reused = run_residue_dynamics(first_request)
    assert first["cache_reused"] is False
    assert reused["cache_reused"] is True
    assert len(calls) == 1

    expanded_request = _request(
        inputs,
        inputs.trajectory,
        catalog,
        (by_chain["B"].key, by_chain["A"].key),
        output,
    )
    expanded = run_residue_dynamics(expanded_request)
    assert expanded["signature"] != first["signature"]
    assert expanded["incremental_reused_keys"] == [by_chain["B"].key]
    assert calls[-1][0] == (by_chain["A"].key,)

    changed_reference_request = _request(
        inputs,
        inputs.trajectory,
        catalog,
        (by_chain["B"].key, by_chain["A"].key),
        output,
        reference=ReferenceFrameRequest("frame", 2),
    )
    changed_reference = run_residue_dynamics(changed_reference_request)
    assert changed_reference["signature"] != expanded["signature"]
    assert calls[-1] == (
        (by_chain["B"].key, by_chain["A"].key), "frame", 2,
    )
    before_corruption_count = len(calls)
    assert run_residue_dynamics(changed_reference_request)["cache_reused"] is True
    assert len(calls) == before_corruption_count

    Path(str(changed_reference["timeseries_csv"])).write_text(
        "corrupt numerical cache", encoding="utf-8",
    )
    recomputed = run_residue_dynamics(changed_reference_request)
    assert recomputed["cache_reused"] is False
    assert len(calls) == before_corruption_count + 1
    assert load_valid_residue_dynamics_cache(
        output, str(recomputed["signature"])
    ) is not None


def test_corrupt_focus_state_and_ack_leave_processed_trajectory_intact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(vmd_module, "_trajectory_reader_metadata", _trajectory_metadata)
    inputs = _inputs(tmp_path)
    selected = ResidueCatalogEntry(
        key="residue:1",
        chain_label="B",
        segid="B",
        chain_id="B",
        resid=45,
        insertion_code="",
        resname="SER",
        residue_index=1,
        atom_indices=(5, 6, 7, 8, 9),
        heavy_atom_indices=(5, 6, 7, 8, 9),
        atom_names=ATOM_NAMES[5:10],
        atom_masses=(14.0, 12.0, 12.0, 16.0, 12.0),
        dihedrals=(),
    )
    session = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        viewer_multimer_mode=True,
        viewer_residue_focus=_focus(selected),
        enforce_disk_space=False,
    )
    trajectory = Path(str(session["trajectory"]))
    script = Path(str(session["script"]))
    trajectory_hash = _sha256(trajectory)
    script_hash = _sha256(script)
    state = Path(str(session["viewer_residue_focus_state_path"]))
    ack = Path(str(session["viewer_residue_focus_ack_path"]))
    state.write_text("not a focus state\n", encoding="ascii", newline="\n")
    ack.write_text("not an acknowledgement\n", encoding="ascii", newline="\n")

    assert read_focus_ack(state.parent) is None
    assert _sha256(trajectory) == trajectory_hash
    assert _sha256(script) == script_hash

    runner = _RecordingRunner()
    recovered = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_multimer_mode=True,
        viewer_residue_focus=_focus(selected, "selected_only"),
        enforce_disk_space=False,
    )
    assert recovered["reused"] is True
    assert runner.calls == []
    assert parse_focus_state(state).revision == 1
    assert parse_focus_state(state).focus.mode == "selected_only"
    assert _sha256(trajectory) == trajectory_hash


def test_cancellation_during_second_pass_never_promotes_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = _install_fake_mdanalysis(monkeypatch)
    inputs = _inputs(tmp_path)
    catalog = build_residue_catalog(inputs.topology)
    selected = next(item for item in catalog.entries if item.chain_label == "B")
    output = tmp_path / "selected_residues"

    def cancel_after_first_metric_frame_is_loaded() -> bool:
        # Six time-pass reads plus one reference read precede the metric pass.
        return len(world.dynamics.trajectory.visits) >= FRAME_COUNT + 2

    with pytest.raises(WorkflowCancelled, match="安全停止"):
        run_residue_dynamics(
            _request(
                inputs,
                inputs.trajectory,
                catalog,
                (selected.key,),
                output,
            ),
            cancelled=cancel_after_first_metric_frame_is_loaded,
        )
    assert world.dynamics.trajectory.visits[-1] == 0
    assert not (output / "selection_manifest.json").exists()
    assert not list(tmp_path.glob(".sr-*"))


def test_one_plot_save_failure_keeps_csv_and_marks_partial_with_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    inputs = _inputs(tmp_path)
    catalog = build_residue_catalog(inputs.topology)
    selected = next(item for item in catalog.entries if item.chain_label == "B")
    failing_bases: list[Path] = []

    def fail_one_figure(figure, output_base: Path) -> list[Path]:
        output_base = Path(output_base)
        if output_base.name == "rmsd_angstrom" and not failing_bases:
            failing_bases.append(output_base)
            raise OSError(f"cannot save publication figure: {output_base}")
        return _stub_save_figure(figure, output_base)

    monkeypatch.setattr(plotting_module, "_save_figure", fail_one_figure)
    summary = run_residue_dynamics(
        _request(
            inputs,
            inputs.trajectory,
            catalog,
            (selected.key,),
            tmp_path / "selected_residues",
        )
    )
    assert summary["status"] == "numeric_complete_plots_partial"
    assert Path(str(summary["timeseries_csv"])).is_file()
    assert Path(str(summary["rmsf_csv"])).is_file()
    assert failing_bases
    warning_text = "\n".join(str(value) for value in summary["warnings"])
    assert str(failing_bases[0]) in warning_text
    assert (Path(str(summary["manifest"])).parent / "plots" / "combined" / "rmsd_nm.png").is_file()
    assert load_valid_residue_dynamics_cache(
        Path(str(summary["manifest"])).parent, str(summary["signature"])
    ) is None


@pytest.mark.parametrize("multimer_mode", [False, True], ids=["monomer", "multimer"])
def test_v0598_revision_three_cache_reuses_with_residue_focus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    multimer_mode: bool,
) -> None:
    if multimer_mode:
        _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(vmd_module, "_trajectory_reader_metadata", _trajectory_metadata)
    monkeypatch.setattr(vmd_module, "__version__", "0.5.98")
    inputs = _inputs(tmp_path)
    focus = ResidueFocusRequest(
        "context", (FocusGroup("residue:1", 4, (5, 6, 7, 8, 9)),),
    )
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        viewer_multimer_mode=multimer_mode,
        viewer_residue_focus=focus,
        enforce_disk_space=False,
    )
    trajectory_hash = _sha256(Path(str(first["trajectory"])))

    monkeypatch.setattr(vmd_module, "__version__", "0.5.99")
    runner = _RecordingRunner()
    reused = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_multimer_mode=multimer_mode,
        viewer_residue_focus=ResidueFocusRequest(
            "selected_only", focus.groups,
        ),
        enforce_disk_space=False,
    )
    assert reused["reused"] is True
    assert runner.calls == []
    assert reused["cache_migrated_from_version"] == "0.5.98"
    assert reused["vmd_processing_revision"] == vmd_module.VMD_PROCESSING_REVISION
    assert reused["viewer_residue_focus_enabled"] is True
    assert _sha256(Path(str(reused["trajectory"]))) == trajectory_hash


@pytest.mark.parametrize("multimer_mode", [False, True], ids=["monomer", "multimer"])
def test_v0599_revision_three_processed_cache_is_scientifically_reusable_in_v0600(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    multimer_mode: bool,
) -> None:
    """A version/display-only change must not rebuild the scientific trajectory."""

    if multimer_mode:
        _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(vmd_module, "_trajectory_reader_metadata", _trajectory_metadata)
    monkeypatch.setattr(vmd_module, "__version__", "0.5.99")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        viewer_frame_step=3,
        viewer_frame_step_source="manual",
        viewer_multimer_mode=multimer_mode,
        detected_protein_chain_count=2,
        multimer_detection_source="TPR segments",
        enforce_disk_space=False,
    )
    trajectory = Path(str(first["trajectory"]))
    trajectory_hash = _sha256(trajectory)
    assert first["vmd_processing_revision"] == vmd_module.VMD_PROCESSING_REVISION

    monkeypatch.setattr(vmd_module, "__version__", "0.6.00")
    runner = _RecordingRunner()
    reused = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_frame_step=11,
        viewer_frame_step_source="manual",
        viewer_multimer_mode=multimer_mode,
        detected_protein_chain_count=2,
        multimer_detection_source="TPR segments",
        enforce_disk_space=False,
    )
    assert reused["reused"] is True
    assert runner.calls == []
    assert reused["cache_migrated_from_version"] == "0.5.99"
    assert reused["vmd_processing_revision"] == vmd_module.VMD_PROCESSING_REVISION
    assert reused["viewer_frame_step"] == 11
    assert _sha256(trajectory) == trajectory_hash


def test_residue_focus_never_enables_revision_one_multimer_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake_mdanalysis(monkeypatch)
    monkeypatch.setattr(vmd_module, "_trajectory_reader_metadata", _trajectory_metadata)
    monkeypatch.setattr(vmd_module, "__version__", "0.5.97")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        viewer_multimer_mode=False,
        enforce_disk_space=False,
    )
    manifest_path = Path(str(first["manifest"]))
    legacy = json.loads(manifest_path.read_text(encoding="utf-8"))
    signature_payload = legacy["signature_payload"]
    signature_payload.pop("vmd_processing_revision", None)
    signature_payload.pop("viewer_multimer_mode", None)
    legacy["vmd_processing_revision"] = 1
    for key in (
        "viewer_multimer_mode",
        "detected_protein_chain_count",
        "multimer_detection_source",
        "multimer_cluster_group",
    ):
        legacy.pop(key, None)
    legacy["signature"] = vmd_module._hash_vmd_processing_signature(signature_payload)
    manifest_path.write_text(
        json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8",
    )

    runner = _RecordingRunner()
    rebuilt = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_multimer_mode=True,
        viewer_residue_focus=ResidueFocusRequest(
            "context", (FocusGroup("residue:1", 4, (5, 6, 7, 8, 9)),),
        ),
        detected_protein_chain_count=2,
        multimer_detection_source="TPR segments",
        enforce_disk_space=False,
    )
    assert rebuilt["reused"] is False
    assert rebuilt["viewer_multimer_mode"] is True
    assert rebuilt["viewer_residue_focus_enabled"] is True
    # Multimer viewer sessions now record an effective reference derived from
    # the whole/clustered trajectory before centering and fitting.
    assert len(runner.calls) == 6
