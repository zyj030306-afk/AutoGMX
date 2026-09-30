"""Memory-safe VMD loading regressions for AutoGMX 0.5.96."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.vmd_integration import (
    VmdIntegrationError,
    plan_vmd_frame_loading,
    prepare_vmd_session,
    render_vmd_tcl,
)


GIB = 1024**3


def _gro_text() -> str:
    atoms = [
        (1, "ALA", "N", 1),
        (1, "ALA", "CA", 2),
        (1, "ALA", "C", 3),
        (2, "UNL", "C1", 4),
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


class RecordingRunner:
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
                path.write_bytes((path.name + "\n").encode("utf-8"))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> SimpleNamespace:
    topology = tmp_path / "topol.tpr"
    trajectory = tmp_path / "md.xtc"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    coordinates.write_text(_gro_text(), encoding="utf-8")
    return SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=coordinates,
        ligand_resnames=["UNL"],
    )


def _metadata(_path: Path) -> dict[str, object]:
    return {
        "frames": 100,
        "atoms": 6,
        "start_ps": 0.0,
        "end_ps": 99.0,
        "dt_ps": 1.0,
        "inspection_method": "test",
        "warning": None,
    }


def _downgrade_manifest_to_v0595(
    manifest: Path,
    *,
    change_pipeline: bool = False,
) -> dict[str, object]:
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["autogmx_version"] = "0.5.95"
    payload["signature_payload"]["autogmx_version"] = "0.5.95"
    payload["signature_payload"].pop("vmd_processing_revision", None)
    if change_pipeline:
        payload["signature_payload"]["pbc_pipeline"] = "incompatible-test-pipeline"
    payload["signature"] = hashlib.sha256(
        json.dumps(
            payload["signature_payload"], sort_keys=True, ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def test_auto_step_keeps_small_trajectory_complete() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 100, "estimated_vmd_coordinate_memory_bytes": 128 * 1024**2},
        requested_step=0,
        total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] == 1
    assert plan["viewer_frame_step_source"] == "auto"
    assert plan["estimated_vmd_loaded_frames"] == 100
    assert plan["high_risk"] is False


def test_auto_step_matches_user_out_of_memory_session() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 33069846654},
        requested_step=0,
        total_memory_bytes=31.82 * GIB,
    )
    assert plan["viewer_frame_step"] == 16
    assert plan["estimated_vmd_loaded_frames"] == 626
    assert plan["estimated_vmd_loaded_memory_bytes"] == 2066865416
    assert plan["safe_vmd_memory_target_bytes"] == 2 * GIB


def test_auto_step_caps_loaded_frame_count_for_small_system() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 100 * 1024**2},
        requested_step=0,
        total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] == 6
    assert plan["estimated_vmd_loaded_frames"] == 1667


@pytest.mark.parametrize(
    "resources",
    [
        {"frames": None, "estimated_vmd_coordinate_memory_bytes": 100 * 1024**2},
        {"frames": 100, "estimated_vmd_coordinate_memory_bytes": None},
    ],
)
def test_auto_step_uses_safe_fallback_when_metadata_is_incomplete(
    resources: dict[str, object],
) -> None:
    plan = plan_vmd_frame_loading(
        resources, requested_step=0, total_memory_bytes=16 * GIB,
    )
    assert plan["viewer_frame_step"] >= 10
    assert "不完整" in str(plan["viewer_warning"])


@pytest.mark.parametrize("step", [1, 10, 20])
def test_manual_step_is_preserved(step: int) -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 33069846654},
        requested_step=step,
        total_memory_bytes=31.82 * GIB,
    )
    assert plan["viewer_frame_step"] == step
    assert plan["viewer_frame_step_source"] == "manual"


def test_manual_full_frame_user_session_is_high_risk_and_recommends_auto() -> None:
    plan = plan_vmd_frame_loading(
        {"frames": 10001, "estimated_vmd_coordinate_memory_bytes": 33069846654},
        requested_step=1,
        total_memory_bytes=31.82 * GIB,
    )
    assert plan["high_risk"] is True
    assert plan["recommended_viewer_frame_step"] == 16


@pytest.mark.parametrize("step", [-1, 10001])
def test_requested_step_outside_gui_contract_is_rejected(step: int) -> None:
    with pytest.raises(VmdIntegrationError, match="1.*10,000|自动"):
        plan_vmd_frame_loading({}, requested_step=step, total_memory_bytes=16 * GIB)


def test_tcl_uses_validated_viewer_step() -> None:
    script = render_vmd_tcl(
        {
            "protein": True,
            "nucleic": False,
            "ligand_resnames": [],
            "water_resnames": [],
            "ion_resnames": [],
            "other_resnames": [],
        },
        frame_step=16,
    )
    assert "first 0 last -1 step 16 waitfor all" in script
    assert "step 1 waitfor all" not in script


@pytest.mark.parametrize("step", [0, -1, 10001])
def test_tcl_rejects_non_launchable_step(step: int) -> None:
    with pytest.raises(VmdIntegrationError, match="1.*10,000"):
        render_vmd_tcl({}, frame_step=step)


def test_cached_session_rewrites_only_viewer_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata", _metadata,
    )
    inputs = _inputs(tmp_path)
    first_runner = RecordingRunner()
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=first_runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        enforce_disk_space=False,
    )
    assert first["viewer_frame_step"] == 16
    assert first["viewer_frame_step_source"] == "auto"
    assert first["estimated_vmd_loaded_frames"] == 7
    assert "step 16" in Path(str(first["script"])).read_text(encoding="utf-8")

    second_runner = RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=second_runner,
        viewer_frame_step=20,
        viewer_frame_step_source="manual",
        enforce_disk_space=False,
    )
    script = Path(str(second["script"]))
    script_text = script.read_text(encoding="utf-8")
    assert second["reused"] is True
    assert second_runner.calls == []
    assert "step 20" in script_text and "step 16" not in script_text
    script_row = next(
        row for row in second["output_fingerprints"]
        if Path(str(row["path"])).resolve() == script.resolve()
    )
    assert script_row["sha256"] == hashlib.sha256(script.read_bytes()).hexdigest()


def test_v0595_cache_migrates_only_when_processing_signature_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata", _metadata,
    )
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.96")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_frame_step=1,
        enforce_disk_space=False,
    )
    manifest = Path(str(first["manifest"]))
    _downgrade_manifest_to_v0595(manifest)

    runner = RecordingRunner()
    migrated = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        enforce_disk_space=False,
    )
    assert migrated["reused"] is True
    assert migrated["cache_migrated_from_version"] == "0.5.95"
    assert migrated["signature_payload"]["autogmx_version"] == "0.5.96"
    assert runner.calls == []


def test_v0595_cache_migration_rejects_processing_signature_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata", _metadata,
    )
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.96")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        enforce_disk_space=False,
    )
    _downgrade_manifest_to_v0595(
        Path(str(first["manifest"])), change_pipeline=True,
    )

    runner = RecordingRunner()
    rebuilt = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        enforce_disk_space=False,
    )
    assert rebuilt["reused"] is False
    assert runner.calls


def test_v0595_cache_migration_rejects_corrupt_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata", _metadata,
    )
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.96")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        enforce_disk_space=False,
    )
    _downgrade_manifest_to_v0595(Path(str(first["manifest"])))
    Path(str(first["trajectory"])).write_bytes(b"corrupt")

    runner = RecordingRunner()
    rebuilt = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        enforce_disk_space=False,
    )
    assert rebuilt["reused"] is False
    assert runner.calls


def test_gui_source_wires_auto_step_without_reintroducing_thread_bug() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    worker_start = source.index("class VmdSessionWorker(QObject):")
    worker_end = source.index("class AnalysisPage(QWidget):", worker_start)
    worker = source[worker_start:worker_end]
    startup_start = source.index("    def _start_vmd_session(\n")
    startup_end = source.index(
        "    @Slot(str, float)\n    def _on_vmd_progress", startup_start,
    )
    startup = source[startup_start:startup_end]

    assert "self.vmd_frame_step = WheelSafeSpinBox()" in source
    assert "self.vmd_frame_step.setRange(0, 10000)" in source
    assert 'self.vmd_frame_step.setSpecialValueText("自动（推荐）")' in source
    assert "self.vmd_frame_step.setEnabled(not busy)" in source
    assert "plan_vmd_frame_loading(" in startup
    assert "requested_step=self.vmd_frame_step.value()" in startup
    assert "viewer_frame_step" in worker
    assert "viewer_frame_step_source" in worker
    assert "worker.started.connect(lambda" not in startup
    assert "QMessageBox.No" in startup
