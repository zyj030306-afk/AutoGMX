"""Regression tests for v0.6.26 analysis identity and recovery closure."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from analysis.plotting import parsed_xvg_scope, read_xvg
from analysis.reuse_context import collect_reuse_counters
from analysis.sasa_validation_runtime import SASAValidationRuntimeContext
from analysis.standalone import AnalysisProgressRunner
from analysis.standard import run_standard_analyses
from analysis.scientific_validation import (
    SASASpatialValidationMemo, _pass, make_sasa_prevalidated_geometry,
    reuse_prevalidated_sasa_geometry, validate_component_whole_batch,
)
from test_analysis_v14_3_sasa_validation import _real_spatial_evidence
from test_analysis_upgrade_v0532 import RecordingRunner, _files, _groups, _options
from workflow.errors import WorkflowCancelled
from workflow.file_identity import strong_file_identity_scope
from workflow.runner import CommandRunner


def _heavy_case(tmp_path: Path, **enabled: bool):
    tpr, fitted, edr, index = _files(tmp_path)
    heavy = tmp_path / "heavy_uniform.xtc"
    heavy.write_bytes(b"four measured heavy frames")
    options = _options(**enabled)
    options.update({
        "heavy_analysis_trajectory": str(heavy),
        "heavy_analysis_sampling": {
            "estimated_output_frames": 5,
            "actual_sampling": {
                "frame_count": 4, "time_axis_status": "OK",
                "actual_timestamps_ps": [0.0, 10.0, 20.0, 30.0],
            },
        },
        "trajectory_role_evidence": {
            "aligned": {
                "role": "aligned", "path": str(fitted),
                "sha256": hashlib.sha256(fitted.read_bytes()).hexdigest(),
            },
        },
    })
    runner = RecordingRunner()
    result = run_standard_analyses(
        "gmx", tpr, fitted, edr, index, tmp_path / "analysis",
        _groups(), options, runner,
    )
    return result, runner, fitted, heavy


@pytest.mark.parametrize("analysis,enabled,command", [
    ("clustering", {"clustering": True}, "cluster"),
    ("dccm", {"dccm": True, "pca": False}, "covar"),
    ("pca", {"pca": True}, "covar"),
])
def test_heavy_outcome_uses_actual_command_trajectory(
    tmp_path: Path, analysis: str, enabled: dict[str, bool], command: str,
) -> None:
    result, runner, fitted, heavy = _heavy_case(tmp_path, **enabled)
    actual_command = next(
        call for call in runner.calls if len(call) > 1 and call[1] == command
    )
    assert actual_command[actual_command.index("-f") + 1] == str(heavy)
    outcome = next(
        item for item in result["analysis_outcomes"]
        if item["analysis"] == analysis and item["status"] == "produced"
    )
    expected_sha = hashlib.sha256(heavy.read_bytes()).hexdigest()
    assert expected_sha != hashlib.sha256(fitted.read_bytes()).hexdigest()
    traces = [outcome["provenance"]] + [
        result["provenance"][path] for path in outcome["outputs"]
    ]
    for trace in traces:
        assert trace["parameters"]["trajectory_path"] == str(heavy)
        assert trace["parameters"]["trajectory_sha256"] == expected_sha
        assert trace["trajectory_policy"]["metric_trajectory_path"] == str(heavy)
        assert trace["trajectory_policy"]["metric_trajectory_sha256"] == expected_sha
        assert trace.get("scientific_validation", {}).get("code") != "TRAJECTORY_PROVENANCE_INCONSISTENT"
    if analysis == "clustering":
        assert outcome["provenance"]["parameters"]["actual_frame_count"] == 4


def test_command_checkpoint_replays_diagnostics_and_marks_legacy_unknown(tmp_path: Path) -> None:
    output = tmp_path / "result.xvg"
    counter = tmp_path / "launches.txt"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; import sys; "
        "p=Path('launches.txt'); p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); "
        "Path('result.xvg').write_text('0 1\\n'); "
        "print('Could not find Van der Waals radius; guessed radius', file=sys.stderr)",
    ]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    first = runner.run(command, cwd=tmp_path, expected_outputs=[output])
    second = CommandRunner(tmp_path / "logs", resume=True).run(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    assert first.returncode == second.returncode == 0
    assert first.stderr == second.stderr
    assert "断点复用" in second.stdout
    assert counter.read_text() == "1"
    with patch.object(Path, "glob", side_effect=AssertionError("exact checkpoint must not scan history")):
        direct = CommandRunner(tmp_path / "logs", resume=True).run(
            command, cwd=tmp_path, expected_outputs=[output],
        )
    assert direct.stderr == first.stderr
    assert counter.read_text() == "1"

    checkpoint = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["schema_version"] = 1
    payload.pop("stdout", None)
    payload.pop("stderr", None)
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    legacy = CommandRunner(tmp_path / "logs", resume=True).run(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    assert "COMMAND_DIAGNOSTICS_UNAVAILABLE" in legacy.stdout
    assert legacy.diagnostics_available is False
    assert counter.read_text() == "1"


def test_cross_version_checkpoint_migration_keeps_original_warning(tmp_path: Path) -> None:
    output = tmp_path / "result.xvg"
    command = [
        sys.executable, "-c",
        "from pathlib import Path; import sys; "
        "Path('result.xvg').write_text('0 1\\n'); "
        "print('Van der Waals radius missing', file=sys.stderr)",
    ]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    first = runner.run(command, cwd=tmp_path, expected_outputs=[output])
    current = next(runner.command_checkpoints.glob("*.json"))
    payload = json.loads(current.read_text(encoding="utf-8"))
    payload["identity"]["autogmx_version"] = "0.6.25"
    older = current.with_name("older-version.json")
    older.write_text(json.dumps(payload), encoding="utf-8")
    current.unlink()

    resumed = CommandRunner(tmp_path / "logs", resume=True).run(
        command, cwd=tmp_path, expected_outputs=[output],
    )
    migrated = json.loads(current.read_text(encoding="utf-8"))
    assert resumed.stderr == first.stderr
    assert resumed.diagnostics_available is True
    assert migrated["schema_version"] == 2
    assert migrated["stderr"] == first.stderr
    assert migrated["migrated_from"] == str(older)


def test_xvg_cache_reparses_when_windows_change_time_unavailable(tmp_path: Path) -> None:
    source = tmp_path / "series.xvg"
    source.write_text("0 1\n1 2\n", encoding="utf-8")
    with patch("workflow.file_identity._windows_change_time_ns", return_value=None):
        with parsed_xvg_scope() as registry:
            assert read_xvg(source)["columns"][1] == [1.0, 2.0]
            stat = source.stat()
            source.write_text("0 9\n1 8\n", encoding="utf-8")
            os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            assert read_xvg(source)["columns"][1] == [9.0, 8.0]
            assert registry.actual_parses == 2
            assert registry.cache_hits == 0


def test_gui_runner_summary_reads_underlying_physical_counters() -> None:
    base = SimpleNamespace(
        bounded_fingerprint_registry=SimpleNamespace(
            requests=10, actual_reads=2, cache_hits=8, bytes_read=32,
        ),
        command_invocations=8, external_command_launches=4,
        command_checkpoint_hits=4,
    )
    wrapped = AnalysisProgressRunner(base, 8, lambda *_args: None)
    direct = collect_reuse_counters(base, {})
    gui = collect_reuse_counters(wrapped, {})
    for key in (
        "bounded_fingerprint_requests", "bounded_fingerprint_actual_reads",
        "command_invocations", "external_command_launches", "command_checkpoint_hits",
    ):
        assert gui[key] == direct[key]


def test_unknown_frame_total_is_throttled_without_trajectory_length_lookup() -> None:
    events: list[tuple[str, int, int]] = []
    runtime = SASAValidationRuntimeContext(
        progress_callback=lambda stage, current, total: events.append((stage, current, total)),
        min_emit_seconds=60.0,
    )
    runtime.report("验证孤立组分完整性", 0, 0, force=True)
    for frame in range(1, 10_001):
        runtime.report("验证孤立组分完整性", frame, 0)
    runtime.report("验证孤立组分完整性", 10_000, 10_000, force=True)
    assert events == [
        ("验证孤立组分完整性", 0, 0),
        ("验证孤立组分完整性", 10_000, 10_000),
    ]


def _component_rows(tmp_path: Path) -> list[dict[str, object]]:
    mda = pytest.importorskip("MDAnalysis")
    universe = mda.Universe.empty(
        4, n_residues=2, atom_resindex=[0, 0, 1, 1], trajectory=True,
    )
    universe.add_TopologyAttr("names", ["A1", "A2", "B1", "B2"])
    universe.add_TopologyAttr("resnames", ["LGA", "LGB"])
    universe.add_TopologyAttr("resids", [1, 2])
    universe.dimensions = [30, 30, 30, 90, 90, 90]
    universe.atoms.positions = [[1, 1, 1], [2, 1, 1], [10, 1, 1], [11, 1, 1]]
    topology, trajectory = tmp_path / "whole.gro", tmp_path / "whole.trr"
    universe.atoms.write(str(topology))
    with mda.Writer(str(trajectory), n_atoms=4) as writer:
        for frame in range(20):
            universe.trajectory.ts.time = float(frame)
            writer.write(universe.atoms)
    index = tmp_path / "index.ndx"
    index.write_text("[ Ligand_A ]\n1 2\n[ Ligand_B ]\n3 4\n", encoding="utf-8")
    return [{"parameters": {
        "selection": name, "index_path": str(index),
        "topology_path": str(topology), "trajectory_path": str(trajectory),
        "trajectory_role": "geometry", "atom_indices": indices,
    }} for name, indices in (("Ligand_A", [1, 2]), ("Ligand_B", [3, 4]))]


@pytest.mark.parametrize("component_count,stop_after_checks", [(1, 4), (2, 5)])
def test_component_whole_safe_stop_polls_during_geometry_frames(
    tmp_path: Path, component_count: int, stop_after_checks: int,
) -> None:
    rows = _component_rows(tmp_path)[:component_count]
    full = validate_component_whole_batch(rows)
    assert all(item.status.value == "SUCCESS" for item in full)
    checks = 0
    events: list[tuple[str, int, int]] = []

    def cancel() -> None:
        nonlocal checks
        checks += 1
        if checks >= stop_after_checks:
            raise WorkflowCancelled("stop during component geometry frames")

    runtime = SASAValidationRuntimeContext(
        cancel_check=cancel,
        progress_callback=lambda stage, current, total: events.append((stage, current, total)),
        cancel_poll_frames=16,
    )
    with pytest.raises(WorkflowCancelled, match="component geometry"):
        validate_component_whole_batch(rows, runtime_context=runtime)
    assert checks == stop_after_checks
    assert any(stage == "验证孤立组分完整性" and current == 0 for stage, current, _ in events)


def test_spatial_handoff_checks_cancel_and_keeps_completed_token(tmp_path: Path) -> None:
    spatial = _real_spatial_evidence(tmp_path)
    evidence = {"parameters": {
        "sasa_spatial_definition": spatial,
        "observable_definition_digest": "observable-a",
        "output_atom_indices": [1, 2],
    }}
    with strong_file_identity_scope():
        token = make_sasa_prevalidated_geometry(evidence, _pass("verified"))
        assert token is not None
        checks = 0

        def cancel() -> None:
            nonlocal checks
            checks += 1
            if checks == 3:
                raise WorkflowCancelled("stop during SASA handoff")

        runtime = SASAValidationRuntimeContext(cancel_check=cancel)
        with pytest.raises(WorkflowCancelled, match="handoff"):
            reuse_prevalidated_sasa_geometry(evidence, token, runtime_context=runtime)
        assert checks == 3
        assert reuse_prevalidated_sasa_geometry(evidence, token) is not None


def test_selected_bond_iteration_preserves_topology_connectivity() -> None:
    mda = pytest.importorskip("MDAnalysis")
    from analysis.periodic_assembly import validate_sasa_component_topology

    universe = mda.Universe.empty(4, n_residues=2, atom_resindex=[0, 0, 1, 1])
    universe.add_TopologyAttr("names", ["A", "B", "C", "D"])
    universe.add_TopologyAttr("resnames", ["R1", "R2"])
    universe.add_TopologyAttr("resids", [1, 2])
    universe.add_TopologyAttr("bonds", [(0, 1), (1, 2), (2, 3)])
    assert {(a.index, b.index) for a, b in (
        bond.atoms for bond in universe.atoms[[0, 1]].bonds
    )} == {(0, 1), (1, 2)}
    connected = validate_sasa_component_topology(
        Path("unused.gro"), anchor_components=(),
        components=({"component_id": "joined", "atom_indices": [1, 2, 3]},),
        universe=universe,
    )
    assert connected["status"] == "VALID"
    assert connected["topology_evidence"]["joined"]["bond_connected"] is True


def test_resumed_sasa_keeps_vdw_suspect_and_legacy_is_not_upgraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import analysis.standard as standard
    from test_analysis_v10_periodic_assembly import (
        test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories,
    )

    command_runner = CommandRunner(tmp_path / "real-command-logs", resume=True)
    original_standard = standard.run_standard_analyses
    captured: list[dict[str, object]] = []

    class SasaCheckpointProxy:
        def __init__(self, fallback):
            self.fallback = fallback
            self.calls = fallback.calls

        def run(self, command, **kwargs):
            argv = [str(item) for item in command]
            if len(argv) > 1 and argv[1] == "sasa":
                self.calls.append(argv)
                output = Path(kwargs["expected_outputs"][0])
                surrogate = [
                    sys.executable, "-c",
                    "from pathlib import Path; import sys; "
                    "Path(sys.argv[1]).write_text('0 1\\n10 2\\n'); "
                    "print('Could not find Van der Waals radius; guessed radius', file=sys.stderr)",
                    str(output),
                ]
                return command_runner.run(surrogate, **kwargs)
            return self.fallback.run(command, **kwargs)

    def repeated_standard(*args, **kwargs):
        args = (*args[:-1], SasaCheckpointProxy(args[-1]))
        first = original_standard(*args, **kwargs)
        if Path(args[5]).name == "invalid-analysis":
            return first
        second = original_standard(*args, **kwargs)
        for checkpoint in command_runner.command_checkpoints.glob("*.json"):
            payload = json.loads(checkpoint.read_text(encoding="utf-8"))
            payload["schema_version"] = 1
            payload.pop("stdout", None)
            payload.pop("stderr", None)
            checkpoint.write_text(json.dumps(payload), encoding="utf-8")
        legacy = original_standard(*args, **kwargs)
        captured.extend((first, second, legacy))
        return first

    monkeypatch.setattr(standard, "run_standard_analyses", repeated_standard)
    test_standard_routes_sasa_and_ligand_pose_metrics_to_v10_trajectories(tmp_path)
    assert command_runner.command_checkpoint_hits >= 4
    for result in captured[:2]:
        outputs = [
            item for item in result["analysis_outcomes"]
            if item.get("analysis") == "sasa" and item.get("status") == "produced"
        ]
        assert outputs
        assert all(
            item["scientific_validation"]["code"] == "SASA_RESULT_SUSPECT"
            for item in outputs
        )
    legacy_outputs = [
        item for item in captured[2]["analysis_outcomes"]
        if item.get("analysis") == "sasa" and item.get("status") == "produced"
    ]
    assert legacy_outputs
    assert all(
        item["scientific_validation"]["code"] == "SASA_COMMAND_DIAGNOSTICS_UNAVAILABLE"
        for item in legacy_outputs
    )
