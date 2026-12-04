"""Complete full-frame VMD session integration (v0.5.40)."""

from __future__ import annotations

from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

import analysis.vmd_integration as vmd_integration_module
from analysis.trajectory import prepare_full_viewer_trajectory
from analysis.vmd_integration import (
    VmdInstallation,
    VmdIntegrationError,
    candidate_vmd_executables,
    discover_vmd,
    estimate_vmd_session_resources,
    launch_vmd_script,
    launch_vmd_session,
    load_vmd_record,
    prepare_vmd_session,
    render_vmd_tcl,
    save_vmd_record,
    validate_vmd_executable,
)
from workflow.system_builder import write_analysis_index


def _gro_text() -> str:
    atoms = [
        (1, "ALA", "N", 1),
        (1, "ALA", "CA", 2),
        (1, "ALA", "C", 3),
        (2, "UNL", "C1", 4),
        (3, "SOL", "OW", 5),
        (4, "NA", "NA", 6),
    ]
    rows = ["AutoGMX VMD test", str(len(atoms))]
    rows.extend(
        f"{resid:5d}{resname:<5}{name:>5}{index:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}"
        for resid, resname, name, index in atoms
    )
    rows.append("   3.00000   3.00000   3.00000")
    return "\n".join(rows) + "\n"


class RecordingRunner:
    def __init__(self, gro_text: str) -> None:
        self.calls: list[tuple[list[str], str | None]] = []
        self.gro_text = gro_text

    def run(self, command, **kwargs):
        argv = [str(item) for item in command]
        self.calls.append((argv, kwargs.get("stdin")))
        for output in kwargs.get("expected_outputs", []):
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.suffix.lower() == ".gro":
                path.write_text(self.gro_text, encoding="utf-8")
            else:
                path.write_bytes((path.name + "\n").encode("utf-8"))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_vmd_probe_parses_version_and_requires_tcl_marker(tmp_path: Path) -> None:
    executable = tmp_path / "VMD Folder" / "vmd.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"exe")
    probe_path: Path | None = None

    def fake_run(command, **kwargs):
        nonlocal probe_path
        assert command[0] == str(executable.resolve())
        assert command[1:4] == ["-dispdev", "text", "-e"]
        probe_path = Path(kwargs["cwd"]) / command[4]
        assert command[4] == "probe.tcl"
        assert command[5:] == ["-eofexit"]
        script = probe_path.read_text(encoding="utf-8")
        assert "AUTOGMX_VMD_PROBE_OK" in script
        assert "vmdinfo version" in script
        assert "quit" in script
        assert "input" not in kwargs
        assert "creationflags" not in kwargs
        return SimpleNamespace(
            returncode=0,
            stdout="Info) VMD for WIN64, version 1.9.4a57\nAUTOGMX_VMD_PROBE_OK\n",
            stderr="",
        )

    result = validate_vmd_executable(executable, run=fake_run)

    assert result.validated is True
    assert result.version == "1.9.4a57"
    assert probe_path is not None
    assert not probe_path.exists()


def test_vmd_probe_timeout_is_bounded_and_cleans_script(tmp_path: Path) -> None:
    executable = tmp_path / "VMD Folder" / "vmd.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"exe")
    probe_paths: list[Path] = []

    def fake_timeout(command, **kwargs):
        probe_paths.append(Path(kwargs["cwd"]) / command[4])
        assert probe_paths[-1].is_file()
        assert kwargs["timeout"] == 60.0
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    result = validate_vmd_executable(executable, run=fake_timeout)

    assert result.validated is False
    assert "60" in result.detail
    assert probe_paths and not probe_paths[0].exists()


def test_vmd_20_probe_accepts_missing_legacy_vmdinfo_and_eofexit(
    tmp_path: Path,
) -> None:
    """VMD 2 alpha launchers may omit vmdinfo/-eofexit but still run Tcl."""
    executable = tmp_path / "vmd2" / "vmd"
    executable.parent.mkdir()
    executable.write_bytes(b"vmd2")
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append([str(item) for item in command])
        script = (Path(kwargs["cwd"]) / command[command.index("-e") + 1]).read_text(encoding="utf-8")
        assert "catch {vmdinfo version}" in script
        if "-eofexit" in command:
            return SimpleNamespace(
                returncode=2,
                stdout="VMD 2.0.0a6\n",
                stderr="unknown option -eofexit\n",
            )
        return SimpleNamespace(
            returncode=0,
            stdout="AUTOGMX_VMD_PROBE_OK\nVMD 2.0.0a6\n",
            stderr="",
        )

    result = validate_vmd_executable(executable, run=fake_run)

    assert result.validated is True
    assert result.version == "2.0.0a6"
    assert len(calls) == 2
    assert calls[0][-1] == "-eofexit"
    assert "-eofexit" not in calls[1]


def test_vmd_20_version_formats_are_parsed() -> None:
    assert vmd_integration_module._parse_vmd_version(
        "Info) VMD 2.0.0a9\n"
    ) == "2.0.0a9"
    assert vmd_integration_module._parse_vmd_version(
        "VMD version: 2.0.1a1\n"
    ) == "2.0.1a1"


def test_vmd_version_banner_without_tcl_marker_is_not_validated(tmp_path):
    executable = tmp_path / "vmd.exe"
    executable.touch()
    result = validate_vmd_executable(executable, run=lambda *args, **kwargs: SimpleNamespace(
        returncode=0, stdout="Info) VMD for WIN64, version 2.0.0a7\n", stderr="couldn't read file probe.tcl",
    ))
    assert result.version == "2.0.0a7" and not result.validated


def test_vmd_discovery_resolves_custom_msi_installation_from_shortcut(tmp_path, monkeypatch):
    if vmd_integration_module.os.name != "nt":
        pytest.skip("Windows API candidate")
    shortcut = tmp_path / "Desktop" / "VMD 2.0.lnk"
    shortcut.parent.mkdir()
    shortcut.touch()
    executable = tmp_path / "other drive" / "vmd.exe"
    monkeypatch.setattr(vmd_integration_module, "_advertised_vmd_target", lambda link: executable if link == shortcut else None)
    candidates = candidate_vmd_executables(system="Windows", environ={}, home=tmp_path, which=lambda _: None)
    assert (executable.resolve(), "Windows Installer 快捷方式") in candidates


def test_script_uses_local_filename_and_checks_new_ready_marker(tmp_path):
    folder = tmp_path / "中文 results"
    folder.mkdir()
    script = folder / "open-vmd.tcl"
    script.write_text("puts ok\n", encoding="ascii")
    marker = "AUTOGMX_VMD_PREVIEW_READY"
    (folder / "vmd_launch.log").write_text(marker + " 99\n", encoding="ascii")
    installation = VmdInstallation(tmp_path / "vmd.exe", "2.0.0a7", "test", True)

    def run(command, **kwargs):
        assert command[-2:] == ["-e", "open-vmd.tcl"] and Path(kwargs["cwd"]) == folder
        kwargs["stdout"].write("AUTOGMX_VMD_PREVIEW_ERROR synthetic\n")
        kwargs["stdout"].flush()
        return SimpleNamespace(pid=42, poll=lambda: 0)

    with pytest.raises(VmdIntegrationError, match="未完成载入"):
        launch_vmd_script(installation, script, ready_marker=marker, popen=run)

    def loaded(_command, **kwargs):
        kwargs["stdout"].write(marker + " 3\n")
        kwargs["stdout"].flush()
        return SimpleNamespace(pid=42, poll=lambda: None)

    assert launch_vmd_script(installation, script, ready_marker=marker, popen=loaded)["pid"] == 42


def test_bounded_discovery_prefers_recorded_vmd_and_deduplicates(tmp_path: Path) -> None:
    preferred = tmp_path / "vmd.exe"
    preferred.write_bytes(b"vmd")
    candidates = candidate_vmd_executables(
        preferred,
        system="Windows",
        environ={"ProgramFiles": str(tmp_path)},
        home=tmp_path,
        which=lambda _name: str(preferred),
    )
    assert candidates[0][0] == preferred.resolve()
    assert sum(path == preferred.resolve() for path, _source in candidates) == 1

    def validator(path, *, source):
        return VmdInstallation(Path(path), "1.9.4", source, True, "ok")

    found = discover_vmd(candidates=candidates, validator=validator)
    assert found is not None
    assert found.executable == preferred.resolve()


def test_vmd_20_windows_bin_layout_is_discovered(tmp_path: Path) -> None:
    executable = tmp_path / "VMD 2.0.0a6" / "bin" / "vmd.exe"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"vmd2")
    candidates = candidate_vmd_executables(
        system="Windows",
        environ={"ProgramFiles": str(tmp_path)},
        which=lambda _name: None,
    )
    assert (executable.resolve(), "常见安装目录") in candidates


def test_vmd_record_only_reuses_validated_executable(tmp_path: Path) -> None:
    executable = tmp_path / "vmd.exe"
    executable.write_bytes(b"vmd")
    record = tmp_path / "runtime" / "install" / "vmd.json"
    installation = VmdInstallation(executable.resolve(), "1.9.4", "manual", True)

    save_vmd_record(record, installation)

    assert load_vmd_record(record) == str(executable.resolve())
    with pytest.raises(VmdIntegrationError, match="未通过验证"):
        save_vmd_record(record, VmdInstallation(executable, None, "manual", False))


@pytest.mark.parametrize("writer", ["json", "text"])
def test_vmd_atomic_writers_retry_transient_permission_error(
    writer: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / ("viewer_session.json" if writer == "json" else "viewer.tcl")
    real_replace = vmd_integration_module.os.replace
    attempts = 0
    delays: list[float] = []

    def transient_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(
                13, "simulated transient Windows lock", str(destination),
            )
        return real_replace(source, destination)

    monkeypatch.setattr(vmd_integration_module.os, "replace", transient_replace)
    monkeypatch.setattr(vmd_integration_module.time, "sleep", delays.append)

    if writer == "json":
        vmd_integration_module._write_json_atomic(path, {"status": "new"})
        assert '"status": "new"' in path.read_text(encoding="utf-8")
    else:
        vmd_integration_module._write_text_atomic(path, "new")
        assert path.read_text(encoding="utf-8") == "new"

    assert attempts == 3
    assert delays == list(vmd_integration_module._ATOMIC_REPLACE_RETRY_DELAYS[:2])
    assert not path.with_suffix(path.suffix + ".tmp").exists()


@pytest.mark.parametrize("writer", ["json", "text"])
def test_vmd_atomic_writers_exhaust_permission_retries_and_preserve_target(
    writer: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / ("viewer_session.json" if writer == "json" else "viewer.tcl")
    old_text = '{"status": "old"}' if writer == "json" else "old"
    path.write_text(old_text, encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def locked_replace(_source, destination):
        nonlocal attempts
        attempts += 1
        raise PermissionError(
            13, "simulated persistent Windows lock", str(destination),
        )

    monkeypatch.setattr(vmd_integration_module.os, "replace", locked_replace)
    monkeypatch.setattr(vmd_integration_module.time, "sleep", delays.append)

    with pytest.raises(PermissionError, match="persistent Windows lock"):
        if writer == "json":
            vmd_integration_module._write_json_atomic(path, {"status": "new"})
        else:
            vmd_integration_module._write_text_atomic(path, "new")

    assert attempts == len(vmd_integration_module._ATOMIC_REPLACE_RETRY_DELAYS) + 1
    assert delays == list(vmd_integration_module._ATOMIC_REPLACE_RETRY_DELAYS)
    assert path.read_text(encoding="utf-8") == old_text


@pytest.mark.parametrize("writer", ["json", "text"])
def test_vmd_atomic_writers_do_not_retry_other_errors_and_preserve_target(
    writer: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / ("viewer_session.json" if writer == "json" else "viewer.tcl")
    old_text = '{"status": "old"}' if writer == "json" else "old"
    path.write_text(old_text, encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def failed_replace(_source, _destination):
        nonlocal attempts
        attempts += 1
        raise OSError("simulated non-permission filesystem failure")

    monkeypatch.setattr(vmd_integration_module.os, "replace", failed_replace)
    monkeypatch.setattr(vmd_integration_module.time, "sleep", delays.append)

    with pytest.raises(OSError, match="non-permission filesystem failure"):
        if writer == "json":
            vmd_integration_module._write_json_atomic(path, {"status": "new"})
        else:
            vmd_integration_module._write_text_atomic(path, "new")

    assert attempts == 1
    assert delays == []
    assert path.read_text(encoding="utf-8") == old_text


def test_tcl_loads_every_frame_and_creates_hidden_solution_representations() -> None:
    script = render_vmd_tcl({
        "protein": True,
        "nucleic": False,
        "ligand_resnames": ["UNL", "L02"],
        "water_resnames": ["SOL"],
        "ion_resnames": ["NA", "CL"],
        "other_resnames": ["TRIS"],
    })

    assert "first 0 last -1 step 1" in script
    assert "NewCartoon" in script
    assert "resname UNL" in script and "resname L02" in script
    assert "{water}" in script
    assert "resname NA CL" in script
    assert script.count(" 0\n") >= 3  # water, ions, other are initially hidden
    assert "[lindex $argv 0]" in script and "[lindex $argv 1]" in script


def test_tcl_labels_equal_weight_replica_boundaries_as_discontinuous() -> None:
    script = render_vmd_tcl(
        {
            "protein": True, "nucleic": False, "ligand_resnames": [],
            "water_resnames": [], "ion_resnames": [], "other_resnames": [],
        },
        replica_boundaries={
            "continuous_dynamics": False,
            "segments": [
                {
                    "replica": 1, "start_frame": 0, "end_frame": 9,
                    "original_start_ps": 0.0, "original_end_ps": 1000.0,
                },
                {
                    "replica": 2, "start_frame": 10, "end_frame": 19,
                    "original_start_ps": 0.0, "original_end_ps": 1000.0,
                },
            ],
        },
    )
    assert "equal-weight independent-replica ensemble" in script
    assert "boundaries are not continuous dynamics" in script
    assert "Replica 2: combined frames 10-19" in script


def test_complete_viewer_trajectory_never_skips_and_separates_nojump_fit(
    tmp_path: Path,
) -> None:
    tpr = tmp_path / "topol.tpr"
    xtc = tmp_path / "md.xtc"
    index = tmp_path / "index.ndx"
    for path in (tpr, xtc, index):
        path.write_bytes(b"input")
    runner = RecordingRunner(_gro_text())

    outputs = prepare_full_viewer_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "session",
        {"System": 0, "Complex": 8, "Solute": 1, "Backbone": 5, "Receptor": 3},
        runner,
    )

    commands = [call[0] for call in runner.calls]
    # The viewer uses an effective first-frame reference derived from the
    # whole trajectory before nojump; this is part of the scientific contract.
    assert len(commands) == 6
    assert all("-skip" not in command and "-dt" not in command for command in commands)
    assert commands[0][-2:] == ["-pbc", "whole"]
    assert "-dump" in commands[1]
    nojump = next(command for command in commands if "nojump" in command)
    molecule_commands = [command for command in commands if "-pbc" in command and "mol" in command]
    fitted = next(command for command in commands if "rot+trans" in command)
    assert "-fit" not in nojump
    assert len(molecule_commands) == 1
    assert molecule_commands[0][molecule_commands[0].index("-s") + 1] == str(tpr)
    assert nojump[nojump.index("-s") + 1] == str(outputs["pbc_reference"])
    assert outputs["nojump_coordinate_reference"] == outputs["pbc_reference"]
    assert outputs["molecule_definition_source"] == tpr
    assert "-pbc" not in fitted
    assert commands.index(nojump) > 1
    assert commands.index(fitted) > commands.index(nojump)
    assert outputs["fitted"].name == "viewer_full.xtc"
    assert outputs["structure"].name == "viewer_structure.gro"


def test_resource_preflight_rejects_atom_mismatch(tmp_path: Path, monkeypatch) -> None:
    trajectory = tmp_path / "md.xtc"
    trajectory.write_bytes(b"trajectory")
    structure = tmp_path / "md.gro"
    structure.write_text(_gro_text(), encoding="utf-8")
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        lambda _path: {
            "frames": 10, "atoms": 7, "start_ps": 0.0, "end_ps": 9.0,
            "dt_ps": 1.0, "inspection_method": "test", "warning": None,
        },
    )

    with pytest.raises(VmdIntegrationError, match="原子数不一致"):
        estimate_vmd_session_resources(trajectory, tmp_path / "out", structure=structure)


def test_processed_session_is_reproducible_and_reused(tmp_path: Path, monkeypatch) -> None:
    topology = tmp_path / "topol.tpr"
    trajectory = tmp_path / "md.xtc"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"xtc")
    coordinates.write_text(_gro_text(), encoding="utf-8")
    inputs = SimpleNamespace(
        topology=topology,
        trajectory=trajectory,
        coordinates=coordinates,
        ligand_resnames=["UNL"],
    )
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        lambda _path: {
            "frames": 100, "atoms": 6, "start_ps": 0.0, "end_ps": 99.0,
            "dt_ps": 1.0, "inspection_method": "test", "warning": None,
        },
    )
    first_runner = RecordingRunner(_gro_text())

    first = prepare_vmd_session(
        inputs, tmp_path / "analysis", gmx="gmx", runner=first_runner,
        enforce_disk_space=False,
    )
    second_runner = RecordingRunner(_gro_text())
    second = prepare_vmd_session(
        inputs, tmp_path / "analysis", gmx="gmx", runner=second_runner,
        enforce_disk_space=False,
    )

    assert first["reused"] is False
    assert second["reused"] is True
    assert second_runner.calls == []
    assert Path(str(first["manifest"])).is_file()
    assert Path(str(first["script"])).read_text(encoding="utf-8").count("step 1") == 1
    assert first["components"]["ligand_resnames"] == ["UNL"]
    assert first["resources"]["frames"] == 100


def test_launch_uses_argument_array_and_writes_log(tmp_path: Path) -> None:
    executable = tmp_path / "VMD App" / "vmd.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"exe")
    session_dir = tmp_path / "analysis" / "vmd_session"
    session_dir.mkdir(parents=True)
    structure = session_dir / "viewer structure.gro"
    trajectory = session_dir / "viewer full.xtc"
    script = session_dir / "autogmx_view.tcl"
    structure.write_text(_gro_text(), encoding="utf-8")
    trajectory.write_bytes(b"xtc")
    script.write_text("quit\n", encoding="utf-8")
    captured = {}

    class Process:
        pid = 4321

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return Process()

    result = launch_vmd_session(
        VmdInstallation(executable.resolve(), "1.9.4", "test", True),
        {"structure": structure, "trajectory": trajectory, "script": script},
        popen=fake_popen,
    )

    assert captured["command"] == [
        str(executable.resolve()), "-e", str(script.resolve()),
        "-args", str(structure.resolve()), str(trajectory.resolve()),
    ]
    assert captured["kwargs"]["shell"] is False
    assert result["pid"] == 4321
    assert Path(str(result["log"])).is_file()


def test_raw_session_does_not_apply_pbc_or_frame_sampling(tmp_path: Path, monkeypatch) -> None:
    topology = tmp_path / "topol.tpr"
    trajectory = tmp_path / "md.trr"
    coordinates = tmp_path / "md.gro"
    topology.write_bytes(b"tpr")
    trajectory.write_bytes(b"trr")
    coordinates.write_text(_gro_text(), encoding="utf-8")
    inputs = SimpleNamespace(
        topology=topology, trajectory=trajectory, coordinates=coordinates,
        ligand_resnames=["UNL"],
    )
    monkeypatch.setattr(
        "analysis.vmd_integration._trajectory_reader_metadata",
        lambda _path: {
            "frames": 3, "atoms": 6, "start_ps": 0.0, "end_ps": 2.0,
            "dt_ps": 1.0, "inspection_method": "test", "warning": None,
        },
    )
    runner = RecordingRunner(_gro_text())

    session = prepare_vmd_session(
        inputs, tmp_path / "analysis", gmx="gmx", runner=runner,
        mode="raw", enforce_disk_space=False,
    )

    assert len(runner.calls) == 1
    command = runner.calls[0][0]
    assert "-pbc" not in command and "-fit" not in command and "-skip" not in command
    script = Path(str(session["script"])).read_text(encoding="utf-8")
    assert "type trr first 0 last -1 step 1" in script
    assert Path(str(session["trajectory"])) == trajectory.resolve()


def test_vmd_index_allows_a_dry_protein_system(tmp_path: Path) -> None:
    gro = tmp_path / "dry.gro"
    rows = [
        "dry", "3",
        f"{1:5d}{'ALA':<5}{'N':>5}{1:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}",
        f"{1:5d}{'ALA':<5}{'CA':>5}{2:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}",
        f"{1:5d}{'ALA':<5}{'C':>5}{3:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}",
        "  2.0  2.0  2.0",
    ]
    gro.write_text("\n".join(rows) + "\n", encoding="utf-8")

    groups = write_analysis_index(
        gro, tmp_path / "viewer.ndx", allow_empty_solvent=True,
    )

    assert groups["System"] == 0
    assert groups["Solvent_and_ions"] is None


def test_analysis_gui_exposes_complete_vmd_workflow() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    for text in (
        "完整轨迹与 VMD",
        "准备完整轨迹并用 VMD 打开",
        "直接用 VMD 打开原始轨迹",
        "重新扫描 VMD",
        "手动选择 VMD",
        "打开 VMD 官方下载页",
        "停止准备",
        "VmdProbeWorker",
        "VmdSessionWorker",
        'scope="vmd"',
    ):
        assert text in source
