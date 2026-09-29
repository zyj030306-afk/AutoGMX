"""Task 6 request-freeze boundary regressions."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from analysis.resume import acquire_output_lease, read_frozen_request
from analysis.standalone import AnalysisInputs
from app.gui.analysis_resume_worker import AnalysisResumeIOWorker
from app.gui.analysis_resume_worker import decode_frozen_request
from app.gui.main_window import _analysis_request_json, build_single_analysis_request
from analysis.residue_dynamics import ReferenceFrameRequest
from analysis.residue_selection import ResidueCatalog
from analysis.residue_workflow import SelectedResidueWorkflowRequest


class _Value:
    def __init__(self, value):
        self._value = value

    def value(self):
        return self._value

    def isChecked(self):
        return bool(self._value)

    def currentData(self):
        return self._value


def _page(tmp_path: Path):
    topology = tmp_path / "topology.tpr"
    trajectory = tmp_path / "trajectory.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    page = SimpleNamespace()
    page._inputs = AnalysisInputs(topology=topology, trajectory=trajectory)
    page._selected_flags = lambda: ["rmsd", "trajectory_animation"]
    page._resolved_analysis_output_dir = lambda: tmp_path / "analysis"
    page._selected_rmsd_reference_mode = lambda: "tpr"
    page._default_gmx = lambda: "gmx-custom"
    page.start_ns = _Value(1.5)
    page.end_ns = _Value(4.0)
    page.use_end = _Value(True)
    page.max_analysis_frames = _Value(500)
    page.analysis_execution_profile = _Value("balanced")
    page.rmsd_reference_mode = _Value("tpr")
    page.multimer_mode = _Value(True)
    page.analysis_cpu_threads = _Value(3)
    page.generate_complex_only = _Value(True)
    page.animation_max_frames = _Value(100)
    page.animation_fps = _Value(24)
    page.report_language = _Value("en")
    page._frozen_selection = ("rmsd",)
    page._frozen_residue_request = None
    page._frozen_big_thesis_request = None
    page._frozen_big_thesis_only = False
    return page


def test_single_request_snapshot_is_json_safe_and_preserves_controls(tmp_path):
    snapshot = build_single_analysis_request(_page(tmp_path))
    json.dumps(snapshot, ensure_ascii=False)
    assert snapshot["request"]["rmsd_reference_mode"] == "tpr"
    assert snapshot["request"]["end_enabled"] is True
    assert snapshot["request"]["analysis_cpu_threads"] == 3
    assert snapshot["input_paths"]["topology"]


def test_freeze_worker_persists_request_before_scientific_execution(tmp_path):
    page = _page(tmp_path)
    snapshot = build_single_analysis_request(page)
    output_dir = Path(snapshot["output_dir"])
    output_dir.mkdir()
    with acquire_output_lease(output_dir, None) as lease:
        worker = AnalysisResumeIOWorker("freeze", snapshot, output_dir, lease=lease)
        successes, failures = [], []
        worker.succeeded.connect(successes.append)
        worker.failed.connect(failures.append)
        worker.run()
        assert not failures
        assert successes
        request = read_frozen_request(output_dir)
        assert request["request_digest"] == successes[0]["request_digest"]
        assert request["inputs"][0]["sha256"]


def test_inspect_worker_is_read_only(tmp_path):
    output_dir = tmp_path / "analysis"
    output_dir.mkdir()
    worker = AnalysisResumeIOWorker("inspect", {}, output_dir)
    successes, failures = [], []
    worker.succeeded.connect(successes.append)
    worker.failed.connect(failures.append)
    worker.run()
    assert not failures
    assert successes[0].status.value == "corrupt_resume_manifest"
    assert not (output_dir / ".analysis_cache" / "resume" / "writer.lock").exists()


def test_selected_residue_fingerprints_round_trip_as_tuples(tmp_path):
    topology = tmp_path / "topology.tpr"
    trajectory = tmp_path / "trajectory.xtc"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    fingerprint = (str(topology.resolve()), topology.stat().st_size, "a" * 64)
    selected = SelectedResidueWorkflowRequest(
        topology=topology, trajectory=trajectory, coordinates=None,
        ligand_resnames=(), catalog=ResidueCatalog((), 0, "test"),
        selected_keys=(), reference=ReferenceFrameRequest(),
        topology_fingerprint=fingerprint, active_vmd_pid=None,
        active_vmd_mode=None, active_vmd_signature=None, active_vmd_manifest=None,
        active_vmd_topology_fingerprint=None, output_dir=tmp_path / "analysis",
        gmx="gmx", multimer_mode=False, detected_protein_chain_count=None,
        multimer_detection_source="test", metrics=("rmsd",),
    )
    request = {
        "request": {
            "inputs_snapshot": _analysis_request_json(AnalysisInputs(topology=topology, trajectory=trajectory)),
            "selection": [], "start_ns": 0.0, "end_ns": None, "gmx": "gmx",
            "report_language": "en", "animation_max_frames": 100,
            "animation_fps": 20, "max_analysis_frames": 0,
            "analysis_cpu_threads": 1, "generate_complex_only": False,
            "rmsd_reference_mode": "first_analyzed_frame", "multimer_mode": False,
            "residue_request": _analysis_request_json(selected),
            "big_thesis_request": None, "big_thesis_only": False,
        }
    }
    decoded = decode_frozen_request(request)["residue_request"]
    assert isinstance(decoded.topology_fingerprint, tuple)
    assert decoded.topology_fingerprint == fingerprint
    assert decoded.active_vmd_topology_fingerprint is None
