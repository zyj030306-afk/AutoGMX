from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.comparison import ComparisonRequest
from analysis.resume import (
    big_thesis_request_json,
    comparison_request_json,
    decode_big_thesis_request,
    decode_comparison_request,
    selected_residue_request_json,
    decode_selected_residue_request,
)


def test_selected_residue_adapter_keeps_only_primitives():
    request = SimpleNamespace(
        topology_fingerprint=("C:/verified.tpr", 7, "a" * 64),
        ligand_resnames=("LIG",), selected_keys=("Protein-1:42",),
        reference=SimpleNamespace(mode="frame", value=3), output_dir=Path("C:/out"),
        gmx="gmx", multimer_mode=True, detected_protein_chain_count=2,
        multimer_detection_source="tpr", metrics=("rmsd", "rmsf"), start_ns=1.0,
        end_ns=2.0, max_analysis_frames=500, analyze_interactions=True,
        catalog=object(), active_vmd_pid=123, active_vmd_signature="live",
    )
    payload = selected_residue_request_json(request)
    assert payload["selected_keys"] == ["Protein-1:42"]
    assert payload["reference"] == {"mode": "frame", "value": 3}
    assert {"catalog", "active_vmd_pid", "active_vmd_signature"}.isdisjoint(payload)
    assert set(payload) == {
        "topology_fingerprint", "ligand_resnames", "selected_keys", "reference",
        "output_dir", "gmx", "multimer_mode", "detected_protein_chain_count",
        "multimer_detection_source", "metrics", "start_ns", "end_ns",
        "max_analysis_frames", "analyze_interactions", "contact_cutoff_nm",
        "hbond_distance_cutoff_nm", "hbond_angle_cutoff_deg",
    }


def test_big_thesis_request_round_trip():
    from analysis.big_thesis_plotting import BigThesisPlotRequest
    request = BigThesisPlotRequest(
        output_dir=Path("C:/out"), standard_root=Path("C:/out/analysis"),
        selected_residue_root=Path("C:/out/selected_residues"),
        plot_standard_rmsd=True, plot_selected_rmsf=True, unit_mode="both",
        max_render_points=42,
    )
    restored = decode_big_thesis_request(big_thesis_request_json(request))
    assert restored == request


def test_comparison_request_round_trip_and_rejects_unknown_schema():
    request = ComparisonRequest(
        "reference", ("comparator",), ("ligand_rmsd",), Path("C:/comparison"),
        bootstrap_seed=19, bootstrap_replicates=100, block_length=4,
        system_colors=(("reference", "#112233"), ("comparator", "#AABBCC")),
    )
    restored = decode_comparison_request(comparison_request_json(request))
    assert restored == request
    payload = comparison_request_json(request)
    payload["unexpected"] = True
    with pytest.raises(ValueError, match="schema"):
        decode_comparison_request(payload)


def _residue_payload(topology: Path):
    import hashlib
    return selected_residue_request_json(SimpleNamespace(
        topology_fingerprint=(str(topology.resolve()), topology.stat().st_size,
                              hashlib.sha256(topology.read_bytes()).hexdigest()),
        ligand_resnames=(), selected_keys=("stable:1",),
        reference=SimpleNamespace(mode="first", value=None), output_dir=topology.parent / "out",
        gmx="gmx", multimer_mode=False, detected_protein_chain_count=1,
        multimer_detection_source="test", metrics=("rmsd",), start_ns=0.0,
        end_ns=None, max_analysis_frames=10, analyze_interactions=False,
    ))


def test_selected_residue_catalog_race_and_duplicate_key_fail_closed(tmp_path, monkeypatch):
    topology, trajectory = tmp_path / "topology.tpr", tmp_path / "trajectory.xtc"
    topology.write_bytes(b"verified-topology")
    trajectory.write_bytes(b"trajectory")
    payload = _residue_payload(topology)
    import analysis.residue_selection as selection
    import analysis.residue_workflow as workflow
    monkeypatch.setattr(workflow, "SelectedResidueWorkflowRequest", lambda **kwargs: kwargs)
    monkeypatch.setattr(selection, "build_residue_catalog", lambda _path: SimpleNamespace(
        warning=None, entries=(SimpleNamespace(key="stable:1"),),
    ))
    restored = decode_selected_residue_request(
        payload, verified_topology=topology, verified_trajectory=trajectory,
    )
    assert restored["catalog"].entries[0].key == "stable:1"

    def swap_after_catalog(_path):
        topology.write_bytes(b"changed-topology")
        return SimpleNamespace(warning=None, entries=(SimpleNamespace(key="stable:1"),))
    monkeypatch.setattr(selection, "build_residue_catalog", swap_after_catalog)
    with pytest.raises(Exception, match="topology|race|input"):
        decode_selected_residue_request(payload, verified_topology=topology, verified_trajectory=trajectory)

    topology.write_bytes(b"verified-topology")
    payload = _residue_payload(topology)
    monkeypatch.setattr(selection, "build_residue_catalog", lambda _path: SimpleNamespace(
        warning=None, entries=(SimpleNamespace(key="stable:1"), SimpleNamespace(key="stable:1")),
    ))
    with pytest.raises(ValueError, match="missing or ambiguous"):
        decode_selected_residue_request(payload, verified_topology=topology, verified_trajectory=trajectory)


def test_comparison_restore_gate_pending_runnable_and_reused(tmp_path, monkeypatch):
    from app.gui import comparison_worker
    request = ComparisonRequest("ref", ("cmp",), ("ligand_rmsd",), tmp_path / "comparison")
    payload = comparison_request_json(request)
    datasets = {
        "ref": SimpleNamespace(output_dir=tmp_path / "ref"),
        "cmp": SimpleNamespace(output_dir=tmp_path / "cmp"),
    }
    monkeypatch.setattr(comparison_worker, "load_snapshot_or_legacy", lambda _path: SimpleNamespace(
        status="INVALID", snapshot=None,
    ))
    assert comparison_worker.restore_comparison_request(payload, datasets).state == "pending"
    assert comparison_worker.restore_comparison_request(payload, {"ref": datasets["ref"]}).state == "pending"
    monkeypatch.setattr(comparison_worker, "load_snapshot_or_legacy", lambda _path: SimpleNamespace(
        status=comparison_worker.AnalysisStatus.SUCCESS, snapshot=object(),
    ))
    assert comparison_worker.restore_comparison_request(payload, datasets).state == "runnable"
    request.output_root.mkdir()
    saved = dict(payload)
    saved["output_root"] = "."
    (request.output_root / "comparison_request.json").write_text(__import__("json").dumps(saved), encoding="utf-8")
    (request.output_root / "comparison_summary.json").write_text("{}", encoding="utf-8")
    (request.output_root / "COMPARISON_REPORT.md").write_text("complete", encoding="utf-8")
    assert comparison_worker.restore_comparison_request(payload, datasets).state == "reused"
