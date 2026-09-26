"""Multimer detection and VMD processing regressions for AutoGMX 0.5.98."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.vmd_integration import (
    ProteinChainDetection,
    VmdIntegrationError,
    _hash_vmd_processing_signature,
    _prepare_index_and_coordinates,
    _session_signature,
    detect_protein_chain_count,
    prepare_vmd_session,
    render_vmd_tcl,
)
from analysis.multimer import MultimerAtomGroup, MultimerTopology
from analysis.vmd_residue_focus import FocusGroup, ResidueFocusRequest
from analysis.trajectory import prepare_full_viewer_trajectory
from workflow.system_builder import read_index_atom_groups


class _FakeProteinAtoms:
    def __init__(
        self,
        atom_count: int,
        segment_ids: tuple[str, ...],
        chain_ids: tuple[str, ...],
    ) -> None:
        self._atom_count = atom_count
        self.chainIDs = list(chain_ids)
        self.segments = [
            SimpleNamespace(
                segid=segid,
                atoms=SimpleNamespace(
                    select_atoms=lambda _selection: [object()],
                ),
            )
            for segid in segment_ids
        ]

    def __len__(self) -> int:
        return self._atom_count


def _fake_mda(
    *,
    atom_count: int = 10,
    protein_segments: tuple[str, ...] = (),
    chain_ids: tuple[str, ...] = (),
):
    protein = _FakeProteinAtoms(atom_count, protein_segments, chain_ids)

    class Universe:
        def __init__(self, filename: str, topology_format: str) -> None:
            self.filename = filename
            self.topology_format = topology_format

        def select_atoms(self, selection: str):
            assert selection == "protein"
            return protein

    return SimpleNamespace(Universe=Universe)


def _topology(tmp_path: Path) -> Path:
    path = tmp_path / "md.tpr"
    path.write_bytes(b"tpr")
    return path


def test_detects_two_protein_segments(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setitem(
        sys.modules,
        "MDAnalysis",
        _fake_mda(
            protein_segments=("Protein_chain_A", "Protein_chain_B"),
            chain_ids=("A", "B"),
        ),
    )

    result = detect_protein_chain_count(_topology(tmp_path))

    assert result == ProteinChainDetection(2, "protein_segments", None)


def test_detects_one_protein_segment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setitem(
        sys.modules,
        "MDAnalysis",
        _fake_mda(protein_segments=("Protein_chain_A",), chain_ids=("A",)),
    )

    result = detect_protein_chain_count(_topology(tmp_path))

    assert result.count == 1
    assert result.source == "protein_segments"
    assert result.warning is None


def test_detector_falls_back_to_chain_ids(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setitem(
        sys.modules,
        "MDAnalysis",
        _fake_mda(protein_segments=(), chain_ids=("A", "A", "B")),
    )

    result = detect_protein_chain_count(_topology(tmp_path))

    assert result == ProteinChainDetection(2, "protein_chain_ids", None)


def test_detector_reports_no_protein(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setitem(sys.modules, "MDAnalysis", _fake_mda(atom_count=0))

    result = detect_protein_chain_count(_topology(tmp_path))

    assert result == ProteinChainDetection(0, "protein_segments", None)


def test_detector_failure_is_nonfatal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class Universe:
        def __init__(self, *_args, **_kwargs) -> None:
            raise RuntimeError("unsupported TPR")

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=Universe))

    result = detect_protein_chain_count(_topology(tmp_path))

    assert result.count is None
    assert result.source == "unavailable"
    assert result.warning is not None
    assert "unsupported TPR" in result.warning


class _RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def run(self, command, **kwargs):
        argv = [str(item) for item in command]
        self.calls.append((argv, kwargs))
        for output in kwargs.get("expected_outputs", []):
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".gro":
                path.write_text(_gro_text(), encoding="utf-8")
            else:
                path.write_bytes(path.name.encode("utf-8"))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _trajectory_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    tpr = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    index = tmp_path / "viewer.ndx"
    for path in (tpr, trajectory, index):
        path.write_bytes(b"input")
    return tpr, trajectory, index


def _viewer_groups() -> dict[str, int | None]:
    return {
        "System": 0,
        "Solute": 1,
        "Receptor": 3,
        "Backbone": 5,
        "Complex": 9,
        "Multimer_Aggregate": 10,
    }


def _gro_text() -> str:
    atoms = [
        (1, "ALA", "N", 1),
        (1, "ALA", "CA", 2),
        (1, "ALA", "C", 3),
        (2, "L01", "C1", 4),
        (3, "SOL", "OW", 5),
        (4, "NA", "NA", 6),
    ]
    rows = ["test", str(len(atoms))]
    rows.extend(
        f"{resid:5d}{resname:<5}{atom:>5}{serial:5d}"
        f"{0.01 * serial:8.3f}{0.02 * serial:8.3f}{0.03 * serial:8.3f}"
        for resid, resname, atom, serial in atoms
    )
    rows.append("  3.00000  3.00000  3.00000")
    return "\n".join(rows) + "\n"


def _session_inputs(tmp_path: Path):
    topology = tmp_path / "md.tpr"
    trajectory = tmp_path / "md.xtc"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    coordinates.write_text(_gro_text(), encoding="utf-8")
    return SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=coordinates,
        ligand_resnames=["L01"],
    )


def _trajectory_metadata(_path: Path) -> dict[str, object]:
    return {
        "frames": 101,
        "atoms": 6,
        "start_ps": 0.0,
        "end_ps": 100000.0,
        "dt_ps": 1000.0,
        "inspection_method": "test",
        "warning": None,
    }


def _patch_valid_session_multimer(
    monkeypatch: pytest.MonkeyPatch,
) -> MultimerTopology:
    contract = MultimerTopology(
        (MultimerAtomGroup("Protein_Chain_1", "chain A", (1, 2, 3), "protein", "A"),),
        (MultimerAtomGroup(
            "Protein_Chain_1_Backbone", "chain A backbone", (1, 2, 3),
            "protein_backbone", "A",
        ),),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (4,), "ligand", "L01"),),
        "tpr-auto",
    )
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: contract,
    )
    return contract


def test_vmd_run_index_contains_tpr_derived_multimer_groups(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = MultimerTopology(
        (
            MultimerAtomGroup("Protein_Chain_1", "chain C", (1, 2), "protein", "C"),
            MultimerAtomGroup("Protein_Chain_2", "chain D", (3,), "protein", "D"),
        ),
        (
            MultimerAtomGroup(
                "Protein_Chain_1_Backbone", "chain C backbone", (1, 2),
                "protein_backbone", "C",
            ),
            MultimerAtomGroup(
                "Protein_Chain_2_Backbone", "chain D backbone", (3,),
                "protein_backbone", "D",
            ),
        ),
        (MultimerAtomGroup("Ligand_Component_1", "L01", (4,), "ligand", "L01"),),
        "tpr-auto",
    )
    monkeypatch.setattr(
        "analysis.standalone.inspect_tpr_multimer",
        lambda *_args, **_kwargs: contract,
    )

    _coordinates, index, groups = _prepare_index_and_coordinates(
        _session_inputs(tmp_path),
        tmp_path / "vmd_session",
        "gmx",
        _RecordingRunner(),
    )

    memberships = read_index_atom_groups(index)
    assert groups["Multimer_Aggregate"] is not None
    assert memberships["Protein_Chain_1"] == [1, 2]
    assert memberships["Protein_Chain_2"] == [3]
    assert memberships["Protein_Chain_1_Backbone"] == [1, 2]
    assert memberships["Protein_Chain_2_Backbone"] == [3]
    assert memberships["Ligand_Component_1"] == [4]
    assert memberships["Multimer_Aggregate"] == [1, 2, 3, 4]
    assert not set(memberships["Multimer_Aggregate"]) & {5, 6}


def test_multimer_viewer_pipeline_clusters_complex_and_keeps_system(
    tmp_path: Path,
) -> None:
    tpr, trajectory, index = _trajectory_inputs(tmp_path)
    runner = _RecordingRunner()

    outputs = prepare_full_viewer_trajectory(
        "gmx",
        tpr,
        trajectory,
        index,
        tmp_path / "session",
        _viewer_groups(),
        runner,
        multimer_mode=True,
    )

    assert len(runner.calls) == 6
    commands = [call[0] for call in runner.calls]
    assert commands[0][-2:] == ["-pbc", "whole"]
    assert commands[1][-2:] == ["-pbc", "cluster"]
    assert "-dump" in commands[2]
    assert "-pbc" in commands[3] and "mol" in commands[3]
    assert commands[3][commands[3].index("-s") + 1] == str(tpr)
    assert commands[4][-2:] == ["-fit", "rot+trans"]
    assert "-dump" in commands[5]
    assert runner.calls[0][1]["stdin"] == "0\n"
    assert runner.calls[1][1]["stdin"] == "10\n0\n"
    assert runner.calls[2][1]["stdin"] == "0\n"
    assert runner.calls[3][1]["stdin"] == "10\n0\n"
    assert runner.calls[4][1]["stdin"] == "5\n0\n"
    assert runner.calls[5][1]["stdin"] == "0\n"
    assert all("-skip" not in command and "-dt" not in command for command in commands)
    assert all("nojump" not in command for command in commands)
    assert outputs["whole"].name == "viewer_whole.xtc"
    assert outputs["clustered"].name == "viewer_cluster.xtc"
    assert outputs["centered"].name == "viewer_center.xtc"
    assert outputs["fitted"].name == "viewer_full.xtc"
    assert outputs["structure"].name == "viewer_structure.gro"


def test_multimer_viewer_pipeline_requires_boolean_mode(tmp_path: Path) -> None:
    tpr, trajectory, index = _trajectory_inputs(tmp_path)

    with pytest.raises(ValueError, match="布尔"):
        prepare_full_viewer_trajectory(
            "gmx",
            tpr,
            trajectory,
            index,
            tmp_path / "session",
            _viewer_groups(),
            _RecordingRunner(),
            multimer_mode="yes",
        )


def test_multimer_viewer_pipeline_never_falls_back_without_aggregate(
    tmp_path: Path,
) -> None:
    tpr, trajectory, index = _trajectory_inputs(tmp_path)
    groups = _viewer_groups()
    groups.pop("Multimer_Aggregate")

    with pytest.raises(ValueError, match="Multimer_Aggregate"):
        prepare_full_viewer_trajectory(
            "gmx", tpr, trajectory, index, tmp_path / "session",
            groups, _RecordingRunner(), multimer_mode=True,
        )


def test_session_signature_tracks_multimer_processing_mode(tmp_path: Path) -> None:
    inputs = _session_inputs(tmp_path)

    monomer_signature, monomer_payload = _session_signature(
        inputs,
        gmx="gmx",
        mode="processed",
        viewer_multimer_mode=False,
    )
    multimer_signature, multimer_payload = _session_signature(
        inputs,
        gmx="gmx",
        mode="processed",
        viewer_multimer_mode=True,
        multimer_aggregate_fingerprint="a" * 64,
    )

    assert monomer_signature != multimer_signature
    assert monomer_payload["multimer_mode"] is False
    assert multimer_payload["multimer_mode"] is True
    assert monomer_payload["viewer_multimer_mode"] is False
    assert multimer_payload["viewer_multimer_mode"] is True
    assert multimer_payload["multimer_aggregate_fingerprint"] == "a" * 64
    assert monomer_payload["pbc_pipeline"] == "whole -> effective-first-frame nojump -> mol-center -> rot+trans fit"
    assert multimer_payload["pbc_pipeline"] == (
        "whole -> cluster(Multimer_Aggregate) -> mol-center -> rot+trans fit"
    )


def test_multimer_session_records_detection_and_cluster_group(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        _trajectory_metadata,
    )
    contract = _patch_valid_session_multimer(monkeypatch)
    runner = _RecordingRunner()

    result = prepare_vmd_session(
        _session_inputs(tmp_path),
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_multimer_mode=True,
        detected_protein_chain_count=2,
        multimer_detection_source="protein_segments",
        enforce_disk_space=False,
    )

    assert result["multimer_mode"] is True
    assert result["viewer_multimer_mode"] is True
    assert result["detected_protein_chain_count"] == 2
    assert result["multimer_detection_source"] == "protein_segments"
    assert result["multimer_cluster_group"] == "Multimer_Aggregate"
    assert result["multimer_aggregate_fingerprint"] == (
        contract.aggregate_fingerprint
    )
    assert result["signature_payload"]["multimer_mode"] is True
    assert result["signature_payload"]["viewer_multimer_mode"] is True
    assert result["signature_payload"]["multimer_aggregate_fingerprint"] == (
        contract.aggregate_fingerprint
    )
    assert len(runner.calls) == 6


def test_multimer_focus_change_reuses_clustered_coordinates_and_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        _trajectory_metadata,
    )
    _patch_valid_session_multimer(monkeypatch)
    inputs = _session_inputs(tmp_path)
    first_focus = ResidueFocusRequest(
        "context",
        (FocusGroup("residue:0", 1, (0, 1, 2)),),
    )
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        viewer_multimer_mode=True,
        viewer_residue_focus=first_focus,
        detected_protein_chain_count=2,
        multimer_detection_source="protein_segments",
        enforce_disk_space=False,
    )

    second_runner = _RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=second_runner,
        viewer_multimer_mode=True,
        viewer_residue_focus=ResidueFocusRequest(
            "selected_only",
            (FocusGroup("residue:1", 4, (3,)),),
        ),
        detected_protein_chain_count=2,
        multimer_detection_source="protein_segments",
        enforce_disk_space=False,
    )

    assert second["reused"] is True
    assert second_runner.calls == []
    assert second["signature"] == first["signature"]
    assert second["viewer_residue_focus_token"] == first["viewer_residue_focus_token"]
    assert second["viewer_residue_focus_revision"] == 2
    assert second["multimer_cluster_group"] == "Multimer_Aggregate"


def test_raw_session_rejects_multimer_processing(tmp_path: Path) -> None:
    with pytest.raises(VmdIntegrationError, match="原始"):
        prepare_vmd_session(
            _session_inputs(tmp_path),
            tmp_path / "analysis",
            gmx="gmx",
            runner=_RecordingRunner(),
            mode="raw",
            viewer_multimer_mode=True,
            enforce_disk_space=False,
        )


def test_vmd_script_reports_multimer_display_state() -> None:
    components = {
        "protein": True,
        "nucleic": False,
        "ligand_resnames": ["L01"],
        "water_resnames": ["SOL"],
        "ion_resnames": ["NA"],
        "other_resnames": [],
    }

    script = render_vmd_tcl(components, multimer_mode=True)

    assert "AutoGMX VMD multimer display: on" in script


def _downgrade_to_revision_one(manifest: Path) -> dict[str, object]:
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    signature_payload = payload["signature_payload"]
    signature_payload.pop("vmd_processing_revision", None)
    signature_payload.pop("multimer_mode", None)
    signature_payload.pop("viewer_multimer_mode", None)
    signature_payload.pop("multimer_aggregate_fingerprint", None)
    payload["vmd_processing_revision"] = 1
    for key in (
        "multimer_mode",
        "viewer_multimer_mode",
        "multimer_aggregate_fingerprint",
        "detected_protein_chain_count",
        "multimer_detection_source",
        "multimer_cluster_group",
    ):
        payload.pop(key, None)
    payload["signature"] = _hash_vmd_processing_signature(signature_payload)
    manifest.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload


def test_revision_one_cache_migrates_only_for_monomer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        _trajectory_metadata,
    )
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.97")
    _patch_valid_session_multimer(monkeypatch)
    inputs = _session_inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=_RecordingRunner(),
        enforce_disk_space=False,
    )
    manifest = Path(str(first["manifest"]))
    legacy = _downgrade_to_revision_one(manifest)

    monomer_runner = _RecordingRunner()
    migrated = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=monomer_runner,
        enforce_disk_space=False,
    )

    assert migrated["reused"] is True
    assert migrated["vmd_processing_revision"] == 4
    assert migrated["cache_migrated_from_processing_revision"] == 1
    assert migrated["multimer_mode"] is False
    assert migrated["viewer_multimer_mode"] is False
    assert monomer_runner.calls == []

    manifest.write_text(
        json.dumps(legacy, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    multimer_runner = _RecordingRunner()
    rebuilt = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=multimer_runner,
        viewer_multimer_mode=True,
        detected_protein_chain_count=2,
        multimer_detection_source="protein_segments",
        enforce_disk_space=False,
    )

    assert rebuilt["reused"] is False
    assert rebuilt["multimer_mode"] is True
    assert rebuilt["viewer_multimer_mode"] is True
    assert len(multimer_runner.calls) == 6
