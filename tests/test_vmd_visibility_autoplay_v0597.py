"""VMD solvent/ion visibility and autoplay regressions for 0.5.97."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.vmd_integration import (
    VMD_PROCESSING_REVISION,
    VmdIntegrationError,
    _session_signature,
    prepare_vmd_session,
    render_vmd_tcl,
)


COMPONENTS = {
    "protein": True,
    "nucleic": False,
    "ligand_resnames": ["L01"],
    "water_resnames": ["SOL"],
    "ion_resnames": ["CL", "NA", "NH4"],
    "other_resnames": ["TRIS"],
}


def _line(script: str, token: str) -> str:
    return next(line for line in script.splitlines() if token in line)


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
        ligand_resnames=["L01"],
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


def _legacy_manifest(manifest: Path, version: str = "0.5.96") -> dict[str, object]:
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["autogmx_version"] = version
    signature_payload = payload["signature_payload"]
    signature_payload["autogmx_version"] = version
    signature_payload.pop("vmd_processing_revision", None)
    payload["signature"] = hashlib.sha256(
        json.dumps(signature_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def test_solvent_and_ions_are_kept_but_hidden_by_default() -> None:
    script = render_vmd_tcl(COMPONENTS)
    assert "{water}" in script
    assert "resname CL NA NH4" in script
    assert _line(script, "{water}").endswith(" 0")
    assert _line(script, "resname CL NA NH4").endswith(" 0")


def test_solvent_and_ions_can_start_visible_without_changing_other_reps() -> None:
    script = render_vmd_tcl(COMPONENTS, show_solvent_and_ions=True)
    assert _line(script, "{water}").endswith(" 1")
    assert _line(script, "resname CL NA NH4").endswith(" 1")
    assert _line(script, "resname TRIS").endswith(" 0")
    assert _line(script, "resname L01").endswith(" 1")


@pytest.mark.parametrize("value", [0, 1, "yes", None])
def test_visibility_option_rejects_non_boolean_values(value) -> None:
    with pytest.raises(VmdIntegrationError, match="布尔"):
        render_vmd_tcl(COMPONENTS, show_solvent_and_ions=value)


def test_multiframe_session_autoplays_only_after_loading_and_reset() -> None:
    script = render_vmd_tcl(COMPONENTS)
    guard = "if {[molinfo $autogmx_molid get numframes] > 1} { animate forward }"
    assert guard in script
    assert script.index("waitfor all") < script.index(guard)
    assert script.rindex("autogmx_add_rep") < script.index(guard)
    assert script.index("animate goto 0") < script.index(guard)
    assert script.index("display resetview") < script.index(guard)
    assert "\nanimate forward\n" not in script


def test_script_reports_visibility_and_autoplay_state() -> None:
    script = render_vmd_tcl(COMPONENTS, show_solvent_and_ions=True)
    assert "AutoGMX VMD solvent/ion visibility: on" in script
    assert "AutoGMX VMD autoplay: on when multiple frames are loaded" in script


def test_residue_focus_keeps_ligand_and_solution_visibility_contract() -> None:
    script = render_vmd_tcl(
        COMPONENTS,
        show_solvent_and_ions=True,
        residue_focus_enabled=True,
    )

    assert _line(script, "resname L01").endswith(" 1")
    assert _line(script, "{water}").endswith(" 1")
    assert _line(script, "resname CL NA NH4").endswith(" 1")
    assert script.index("resname L01") < script.index("autogmx_focus_read_state")
    assert script.index("autogmx_focus_read_state") < script.index("animate style Loop")
    assert "AutoGMX VMD residue focus: on" in script


def test_visibility_change_reuses_processing_and_refreshes_viewer_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    inputs = _inputs(tmp_path)
    first_runner = RecordingRunner()
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=first_runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        viewer_show_solvent_and_ions=False,
        enforce_disk_space=False,
    )
    assert first["viewer_show_solvent_and_ions"] is False
    assert first["viewer_autoplay"] is True

    second_runner = RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=second_runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        viewer_show_solvent_and_ions=True,
        enforce_disk_space=False,
    )
    assert second["reused"] is True
    assert second_runner.calls == []
    assert second["viewer_show_solvent_and_ions"] is True
    assert second["viewer_autoplay"] is True
    assert "visibility: on" in Path(str(second["script"])).read_text(encoding="utf-8")


@pytest.mark.parametrize("value", [0, 1, "yes", None])
def test_prepare_visibility_option_rejects_non_boolean_values(
    tmp_path: Path, value,
) -> None:
    with pytest.raises(VmdIntegrationError, match="布尔"):
        prepare_vmd_session(
            _inputs(tmp_path),
            tmp_path / "analysis",
            gmx="gmx",
            runner=RecordingRunner(),
            viewer_show_solvent_and_ions=value,
            enforce_disk_space=False,
        )


def test_processing_signature_ignores_app_version_but_tracks_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    inputs = _inputs(tmp_path)
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.97")
    signature_97, payload_97 = _session_signature(inputs, gmx="gmx", mode="processed")
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.98")
    signature_98, payload_98 = _session_signature(inputs, gmx="gmx", mode="processed")
    assert signature_97 == signature_98
    assert payload_97["vmd_processing_revision"] == VMD_PROCESSING_REVISION
    assert payload_98["autogmx_version"] == "0.5.98"

    monkeypatch.setattr(
        "analysis.vmd_integration.VMD_PROCESSING_REVISION",
        VMD_PROCESSING_REVISION + 1,
    )
    signature_next_revision, _ = _session_signature(
        inputs, gmx="gmx", mode="processed"
    )
    assert signature_next_revision != signature_98


def test_real_v0596_cache_migrates_without_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.97")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        enforce_disk_space=False,
    )
    _legacy_manifest(Path(str(first["manifest"])))

    runner = RecordingRunner()
    migrated = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_frame_step=16,
        viewer_frame_step_source="auto",
        viewer_show_solvent_and_ions=True,
        enforce_disk_space=False,
    )
    assert migrated["reused"] is True
    assert migrated["cache_migrated_from_version"] == "0.5.96"
    assert migrated["vmd_processing_revision"] == VMD_PROCESSING_REVISION
    assert (
        migrated["signature_payload"]["vmd_processing_revision"]
        == VMD_PROCESSING_REVISION
    )
    assert migrated["cache_migrated_from_processing_revision"] == 1
    assert migrated["signature_payload"]["autogmx_version"] == "0.5.97"
    assert migrated["viewer_show_solvent_and_ions"] is True
    assert runner.calls == []


@pytest.mark.parametrize("damage", ["pipeline", "output", "signature"])
def test_v0596_cache_migration_rejects_processing_or_integrity_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    monkeypatch.setattr("analysis.vmd_integration.__version__", "0.5.97")
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        enforce_disk_space=False,
    )
    manifest = Path(str(first["manifest"]))
    legacy = _legacy_manifest(manifest)
    if damage == "pipeline":
        legacy["signature_payload"]["pbc_pipeline"] = "incompatible-test-pipeline"
        legacy["signature"] = hashlib.sha256(
            json.dumps(
                legacy["signature_payload"], sort_keys=True, ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
        manifest.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")
    elif damage == "output":
        Path(str(first["trajectory"])).write_bytes(b"corrupt")
    else:
        legacy["signature"] = "0" * 64
        manifest.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")

    runner = RecordingRunner()
    rebuilt = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        enforce_disk_space=False,
    )
    assert rebuilt["reused"] is False
    assert runner.calls
