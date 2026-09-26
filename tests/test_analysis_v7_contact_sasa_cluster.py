"""v0.6.18 provenance/trust regressions for contacts and clustering."""

from analysis.standalone import AnalysisInputs, _analysis_cache_signature

from analysis.scientific_validation import validate_scientific_evidence


def test_all_atom_contact_fallback_is_never_labelled_heavy_atom() -> None:
    result = validate_scientific_evidence(
        "contacts",
        {"parameters": {
            "atom_basis": "all_atom_fallback",
            "trajectory_role": "geometry", "minimum_image_pbc": True,
            "metric_pbc_policy": {
                "trajectory_role": "geometry", "measurement_pbc_policy": "enabled",
                "minimum_image_policy": "enabled", "actual_flags": ["-pbc"],
            },
            "actual_command": {"argv": ["gmx", "mindist", "-f", "md_center.xtc", "-pbc"]},
        }},
    )
    assert result.code == "CONTACT_HEAVY_GROUP_UNAVAILABLE"
    assert result.status.value == "SUSPECT"
    assert not result.allows_scientific_interpretation


def test_contact_atom_basis_changes_numeric_cache_identity(tmp_path) -> None:
    inputs = AnalysisInputs(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "md.xtc",
        ligand_resnames=["LIG"],
    )
    inputs.topology.write_bytes(b"tpr")
    inputs.trajectory.write_bytes(b"xtc")
    common = {
        "start_ns": 0.0,
        "end_ns": None,
        "gmx": "missing-gmx",
        "max_analysis_frames": 5000,
        "analysis_cpu_threads": 0,
        "generate_complex_only": False,
        "animation_max_frames": 180,
        "animation_fps": 20,
        "language": "zh",
        "multimer_mode": False,
        "aggregate_fingerprint": None,
    }
    heavy, heavy_payload = _analysis_cache_signature(
        inputs, ["contacts"], contact_atom_basis="heavy-atom", **common,
    )
    fallback, fallback_payload = _analysis_cache_signature(
        inputs, ["contacts"], contact_atom_basis="all_atom_fallback", **common,
    )
    assert heavy != fallback
    assert heavy_payload["contact_atom_basis"] == "heavy-atom"
    assert fallback_payload["contact_atom_basis"] == "all_atom_fallback"


def test_cpu_thread_count_changes_execution_digest_not_numeric_identity(tmp_path) -> None:
    tpr = tmp_path / "md.tpr"
    xtc = tmp_path / "md.xtc"
    tpr.write_bytes(b"tpr")
    xtc.write_bytes(b"xtc")
    inputs = AnalysisInputs(topology=tpr, trajectory=xtc)
    common = {
        "start_ns": 0.0,
        "end_ns": None,
        "gmx": "missing-gmx",
        "max_analysis_frames": 5000,
        "generate_complex_only": False,
        "animation_max_frames": 180,
        "animation_fps": 20,
        "language": "zh",
        "multimer_mode": False,
        "aggregate_fingerprint": None,
        "scientific_backend_fingerprint": {
            "resolved": True, "fingerprint_digest": "backend-v1",
        },
    }
    signature4, payload4 = _analysis_cache_signature(
        inputs, ["rmsd"], analysis_cpu_threads=4, **common,
    )
    signature8, payload8 = _analysis_cache_signature(
        inputs, ["rmsd"], analysis_cpu_threads=8, **common,
    )
    assert signature4 == signature8
    assert payload4["analysis_definition_digest"] == payload8["analysis_definition_digest"]
    assert payload4["execution_digest"] != payload8["execution_digest"]


def test_clustering_records_global_and_pairwise_semantics() -> None:
    result = validate_scientific_evidence(
        "clustering",
        {
            "parameters": {
                "global_trajectory_alignment": "AutoGMX preprocessing",
                "pairwise_rmsd_fitting": "GROMOS metric default",
                "pbc_behavior": "preprocessed PBC-clean trajectory",
            }
        },
    )
    assert result.status.value == "SUCCESS"


def test_missing_clustering_semantics_are_suspect() -> None:
    result = validate_scientific_evidence("clustering", {"parameters": {"method": "gromos"}})
    assert result.code == "CLUSTERING_PROVENANCE_INCOMPLETE"
    assert result.status.value == "SUSPECT"
