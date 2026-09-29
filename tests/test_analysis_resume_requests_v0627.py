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
