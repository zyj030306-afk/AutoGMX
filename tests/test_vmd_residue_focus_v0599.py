"""Chain-safe VMD residue-focus protocol regressions for AutoGMX 0.5.99."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import analysis.vmd_residue_focus as focus_protocol

from analysis.vmd_integration import (
    VmdIntegrationError,
    prepare_vmd_session,
    render_vmd_tcl,
)
from analysis.vmd_residue_focus import (
    FocusGroup,
    FocusStateError,
    ResidueFocusRequest,
    initialize_focus_session,
    parse_focus_state,
    read_focus_ack,
    render_focus_tcl,
    update_focus_state,
)


COMPONENTS = {
    "atom_count": 6,
    "protein": True,
    "nucleic": False,
    "ligand_resnames": ["L01"],
    "water_resnames": ["SOL"],
    "ion_resnames": ["NA"],
    "other_resnames": [],
}

_TCL_INIT_ATTEMPTS = 3


def _is_transient_tcl_init_read_error(error: BaseException) -> bool:
    """Recognize only the intermittent Windows ``init.tcl`` read failure."""
    message = str(error).casefold()
    return (
        "init.tcl" in message
        and "no error" in message
        and (
            "can't find a usable init.tcl" in message
            or "couldn't read file" in message
        )
    )


def _create_tcl_interpreter(tkinter_module):
    """Create Tcl once, retrying only its known transient Windows read error."""
    for attempt in range(_TCL_INIT_ATTEMPTS):
        try:
            return tkinter_module.Tcl()
        except tkinter_module.TclError as error:
            if (
                attempt + 1 == _TCL_INIT_ATTEMPTS
                or not _is_transient_tcl_init_read_error(error)
            ):
                raise
            time.sleep(0.025 * (attempt + 1))
    raise AssertionError("unreachable Tcl initialization retry state")


@pytest.fixture(scope="module")
def tcl_runtime():
    """Reuse one successfully initialized Tcl runtime throughout this module."""
    tkinter = pytest.importorskip("tkinter")
    return SimpleNamespace(
        module=tkinter,
        interpreter=_create_tcl_interpreter(tkinter),
    )


@pytest.fixture
def focus_reader_tcl(tcl_runtime):
    """Reset focus-reader globals while retaining the shared Tcl runtime."""
    interpreter = tcl_runtime.interpreter
    interpreter.eval(
        "set ::autogmx_molid 0; "
        "set ::autogmx_focus_background_repname {}; "
        "proc molinfo {args} {return 6}; "
        "proc after {args} {return {}}"
    )
    interpreter.eval(render_focus_tcl())
    return tcl_runtime


def _focus(
    *,
    mode: str = "context",
    key: str = "residue:3",
    color_id: int = 1,
    atom_indices: tuple[int, ...] = (0, 1, 2),
) -> ResidueFocusRequest:
    return ResidueFocusRequest(
        mode=mode,
        groups=(FocusGroup(key, color_id, atom_indices),),
    )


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
        "frames": 10,
        "atoms": 6,
        "start_ps": 0.0,
        "end_ps": 9.0,
        "dt_ps": 1.0,
        "inspection_method": "test",
        "warning": None,
    }


def test_focus_state_is_plain_data_and_round_trips(tmp_path: Path) -> None:
    meta = initialize_focus_session(tmp_path, _focus(atom_indices=(2, 0, 2, 1)))

    state_path = tmp_path / "selected_residues.state"
    text = state_path.read_text(encoding="ascii")
    parsed = parse_focus_state(state_path)

    assert "source" not in text.lower()
    assert "eval" not in text.lower()
    assert "exec" not in text.lower()
    assert parsed.token == meta["focus_token"]
    assert parsed.revision == 1
    assert parsed.focus.mode == "context"
    assert parsed.focus.groups[0].color_id == 1
    assert parsed.focus.groups[0].atom_indices == (0, 1, 2)
    assert meta["focus_mode"] == "context"
    assert meta["focus_revision"] == 1
    assert len(str(meta["focus_token"])) == 64
    assert (tmp_path / "selected_residues.ack").read_text("ascii") == ""


@pytest.mark.parametrize(
    "text",
    [
        "AUTOGMX_RESIDUE_FOCUS 1\nmode context; exec calc\n",
        "AUTOGMX_RESIDUE_FOCUS 1\ngroup 1 2 x\n",
        "AUTOGMX_RESIDUE_FOCUS 1\nrevision -1\n",
        "AUTOGMX_RESIDUE_FOCUS 1\ntoken not-hex\n",
        "AUTOGMX_RESIDUE_FOCUS 99\n",
        (
            "AUTOGMX_RESIDUE_FOCUS 1\n"
            + "token " + "a" * 64 + "\n"
            + "revision 1\nmode context\ngroup 1 0\nextra row\n"
        ),
    ],
)
def test_invalid_state_rows_are_rejected(text: str, tmp_path: Path) -> None:
    path = tmp_path / "selected_residues.state"
    path.write_text(text, encoding="ascii")
    with pytest.raises(FocusStateError):
        parse_focus_state(path)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda text: text.replace("\n", "\r\n"),
        lambda text: text + "\n",
        lambda text: text.replace("group 1 ", "group 01 "),
        lambda text: text.replace("group 1 0 ", "group 1 00 "),
    ],
    ids=("crlf", "extra-blank-row", "leading-zero-color", "leading-zero-index"),
)
def test_python_and_tcl_reject_the_same_noncanonical_wire_rows(
    tmp_path: Path, mutate, focus_reader_tcl
) -> None:
    tkinter = focus_reader_tcl.module
    initialize_focus_session(tmp_path, _focus())
    state_path = tmp_path / "selected_residues.state"
    canonical = state_path.read_bytes().decode("ascii")
    interpreter = focus_reader_tcl.interpreter

    state_path.write_bytes(mutate(canonical).encode("ascii"))
    with pytest.raises(FocusStateError):
        parse_focus_state(state_path)
    with pytest.raises(tkinter.TclError):
        interpreter.call("autogmx_focus_read_state", str(state_path))


def test_oversized_wire_integers_stay_inside_protocol_error_boundary(
    tmp_path: Path,
) -> None:
    meta = initialize_focus_session(tmp_path, _focus())
    state_path = tmp_path / "selected_residues.state"
    state_path.write_text(
        "AUTOGMX_RESIDUE_FOCUS 1\n"
        f"token {meta['focus_token']}\n"
        f"revision {'9' * 5000}\n"
        "mode context\n"
        "group 1 0\n",
        encoding="ascii",
        newline="\n",
    )
    with pytest.raises(FocusStateError):
        parse_focus_state(state_path)

    current = initialize_focus_session(tmp_path, _focus())
    (tmp_path / "selected_residues.ack").write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {current['focus_token']}\n"
        f"revision {'9' * 5000}\n"
        "frame 0\n"
        "representations 1\n",
        encoding="ascii",
        newline="\n",
    )
    assert read_focus_ack(tmp_path) is None

    with pytest.raises(FocusStateError):
        initialize_focus_session(
            tmp_path, _focus(atom_indices=(1_000_000_000,))
        )


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing denial only")
def test_atomic_focus_state_retries_transient_windows_sharing_denial(
    tmp_path: Path, monkeypatch,
) -> None:
    path = tmp_path / "selected_residues.state"
    path.write_text("old", encoding="ascii")
    real_replace = focus_protocol.os.replace
    attempts = 0

    def temporarily_locked(source, target):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("transient sharing denial")
        return real_replace(source, target)

    monkeypatch.setattr(focus_protocol.os, "replace", temporarily_locked)
    focus_protocol._atomic_write_ascii(path, "new")
    assert attempts == 3
    assert path.read_text(encoding="ascii") == "new"
    assert not path.with_suffix(".state.tmp").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing denial only")
def test_atomic_focus_state_preserves_old_bytes_when_lock_persists(
    tmp_path: Path, monkeypatch,
) -> None:
    path = tmp_path / "selected_residues.state"
    path.write_text("old", encoding="ascii")
    attempts = 0

    def persistently_locked(_source, _target):
        nonlocal attempts
        attempts += 1
        raise PermissionError("persistent sharing denial")

    monkeypatch.setattr(focus_protocol.os, "replace", persistently_locked)
    with pytest.raises(PermissionError, match="persistent"):
        focus_protocol._atomic_write_ascii(path, "new")
    assert attempts == 8
    assert path.read_text(encoding="ascii") == "old"
    assert not path.with_suffix(".state.tmp").exists()


def test_python_and_tcl_bound_state_reads_to_four_mib(
    tmp_path: Path, focus_reader_tcl
) -> None:
    tkinter = focus_reader_tcl.module
    oversized = tmp_path / "oversized.state"
    oversized.write_bytes(b"x" * (focus_protocol.FOCUS_MAX_STATE_BYTES + 1))
    with pytest.raises(FocusStateError, match="4 MiB"):
        parse_focus_state(oversized)

    interpreter = focus_reader_tcl.interpreter
    with pytest.raises(tkinter.TclError):
        interpreter.call("autogmx_focus_read_state", str(oversized))

    output = tmp_path / "too-large-output.state"
    with pytest.raises(FocusStateError, match="4 MiB"):
        focus_protocol._atomic_write_ascii(
            output, "x" * (focus_protocol.FOCUS_MAX_STATE_BYTES + 1)
        )
    assert not output.exists()


@pytest.mark.parametrize(
    "focus",
    [
        ResidueFocusRequest("bad", (FocusGroup("residue:1", 1, (0,)),)),
        ResidueFocusRequest("context", ()),
        ResidueFocusRequest("context", (FocusGroup("residue:1", -1, (0,)),)),
        ResidueFocusRequest("context", (FocusGroup("residue:1", 32, (0,)),)),
        ResidueFocusRequest("context", (FocusGroup("residue:1", 1, ()),)),
        ResidueFocusRequest("context", (FocusGroup("residue:1", 1, (-1,)),)),
        ResidueFocusRequest(
            "context",
            tuple(FocusGroup(f"residue:{i}", i % 32, (i,)) for i in range(51)),
        ),
    ],
)
def test_focus_request_validation_rejects_invalid_values(
    focus: ResidueFocusRequest,
    tmp_path: Path,
) -> None:
    with pytest.raises(FocusStateError):
        initialize_focus_session(tmp_path, focus)


def test_update_increments_revision_preserves_token_and_cleans_temp(
    tmp_path: Path,
) -> None:
    first = initialize_focus_session(tmp_path, _focus())
    revision = update_focus_state(
        tmp_path,
        _focus(mode="selected_only", key="residue:8", atom_indices=(5, 4)),
    )
    parsed = parse_focus_state(tmp_path / "selected_residues.state")

    assert revision == 2
    assert parsed.revision == 2
    assert parsed.token == first["focus_token"]
    assert parsed.focus.mode == "selected_only"
    assert parsed.focus.groups[0].atom_indices == (4, 5)
    assert not (tmp_path / "selected_residues.state.tmp").exists()


def test_ack_requires_exact_schema_and_current_session_token(tmp_path: Path) -> None:
    meta = initialize_focus_session(tmp_path, _focus())
    ack = tmp_path / "selected_residues.ack"
    ack.write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {meta['focus_token']}\n"
        "revision 1\nframe 7\nrepresentations 1\n",
        encoding="ascii",
        newline="\n",
    )
    assert read_focus_ack(tmp_path) is not None
    assert read_focus_ack(tmp_path).frame == 7

    ack.write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {'b' * 64}\n"
        "revision 1\nframe 7\nrepresentations 1\n",
        encoding="ascii",
        newline="\n",
    )
    assert read_focus_ack(tmp_path) is None

    ack.write_text(
        "AUTOGMX_RESIDUE_FOCUS_ACK 1\n"
        f"token {meta['focus_token']}\n"
        "revision 1\nframe 7\nrepresentations 0\n",
        encoding="ascii",
        newline="\n",
    )
    assert read_focus_ack(tmp_path) is None


def test_focus_tcl_polls_plain_state_without_executing_it() -> None:
    script = render_vmd_tcl(COMPONENTS, residue_focus_enabled=True)
    lowered = script.lower()

    assert "selected_residues.state" in script
    assert "selected_residues.ack" in script
    assert "after 500 autogmx_focus_poll" in script
    assert "source $autogmx_focus_state" not in script
    for forbidden in ("eval", "exec", "subst", "uplevel"):
        assert forbidden not in lowered
    assert "mol showrep" in script
    assert "mol modselect" in script
    assert "mol modmaterial" in script


def test_focus_tcl_validates_every_field_before_touching_molecule() -> None:
    fragment = render_focus_tcl()

    assert "AUTOGMX_RESIDUE_FOCUS 1" in fragment
    assert "^[0-9a-f]{64}$" in fragment
    assert "context" in fragment and "selected_only" in fragment
    assert "autogmx_focus_token" in fragment
    assert "autogmx_focus_last_revision" in fragment
    assert "autogmx_focus_atom_count" in fragment
    assert "index $atom_text" in fragment
    assert "< $::autogmx_focus_atom_count" in fragment
    assert fragment.index("autogmx_focus_read_state") < fragment.index("mol modselect")


def test_focus_update_does_not_reset_animation_view_or_trajectory() -> None:
    fragment = render_focus_tcl().lower()
    for forbidden in (
        "animate goto",
        "animate forward",
        "animate pause",
        "display resetview",
        "mol new",
        "mol addfile",
        "mol delete",
    ):
        assert forbidden not in fragment


def test_focus_tcl_only_tracks_autogmx_owned_representations() -> None:
    fragment = render_focus_tcl()

    assert "::autogmx_focus_repnames" in fragment
    assert "::autogmx_focus_background_repname" in fragment
    assert "mol repname" in fragment
    assert "mol repindex" in fragment
    assert "molinfo $::autogmx_molid get numreps" not in fragment
    assert "resname" not in fragment
    assert "mol delrep" not in fragment
    assert "Transparent" in fragment
    assert "Opaque" in fragment


def test_poll_reschedules_after_caught_errors_and_writes_atomic_ack() -> None:
    fragment = render_focus_tcl()
    poll_start = fragment.index("proc autogmx_focus_poll")
    poll_body = fragment[poll_start:]

    assert "catch {autogmx_focus_apply_once}" in poll_body
    assert "after 500 autogmx_focus_poll" in poll_body
    assert ".tmp" in fragment
    assert "file rename -force" in fragment
    assert "representations" in fragment


def test_tcl_simulator_retries_corrupt_state_and_retires_on_wrong_token(
    tmp_path: Path, tcl_runtime
) -> None:
    initialize_focus_session(tmp_path, _focus())
    interpreter = tcl_runtime.interpreter
    interpreter.eval(
        r'''
        set ::autogmx_molid 0
        set ::autogmx_focus_background_repname background0
        set ::autogmx_sim_commands {}
        set ::autogmx_sim_after {}
        set ::autogmx_sim_next_repid 0
        proc molinfo {molid action field} {
            if {$field eq "numatoms"} { return 6 }
            if {$field eq "frame"} { return 7 }
            error "unsupported molinfo field"
        }
        proc mol {command args} {
            if {$command eq "repname"} {
                return "owned_[lindex $args 1]"
            }
            if {$command eq "repindex"} {
                set name [lindex $args 1]
                if {$name eq "background0"} { return 0 }
                if {[regexp {^owned_([0-9]+)$} $name ignored index]} {
                    return $index
                }
                return -1
            }
            lappend ::autogmx_sim_commands [linsert $args 0 $command]
        }
        proc autogmx_add_rep {molid selection representation coloring visible {material Opaque}} {
            incr ::autogmx_sim_next_repid
            lappend ::autogmx_sim_commands [list add_owned $::autogmx_sim_next_repid $selection]
            return $::autogmx_sim_next_repid
        }
        proc after {milliseconds callback} {
            lappend ::autogmx_sim_after [list $milliseconds $callback]
        }
        '''
    )
    interpreter.eval(render_focus_tcl())
    interpreter.call(
        "set", "::autogmx_focus_state", str(tmp_path / "selected_residues.state")
    )
    interpreter.call(
        "set", "::autogmx_focus_ack", str(tmp_path / "selected_residues.ack")
    )
    interpreter.eval(
        "set ::autogmx_focus_token "
        "[lindex [autogmx_focus_read_state $::autogmx_focus_state] 0]"
    )
    interpreter.eval("autogmx_focus_poll")

    first_ack = read_focus_ack(tmp_path)
    assert first_ack is not None
    assert first_ack.revision == 1
    assert first_ack.frame == 7
    assert first_ack.representation_count == 1
    assert int(interpreter.eval("set ::autogmx_focus_last_revision")) == 1
    assert "modselect" in interpreter.eval("set ::autogmx_sim_commands")

    update_focus_state(tmp_path, _focus(mode="selected_only"))
    interpreter.eval("autogmx_focus_poll")
    second_ack = read_focus_ack(tmp_path)
    assert second_ack is not None and second_ack.revision == 2
    command_count = int(interpreter.eval("llength $::autogmx_sim_commands"))
    after_count = int(interpreter.eval("llength $::autogmx_sim_after"))

    state_path = tmp_path / "selected_residues.state"
    valid_state = state_path.read_text(encoding="ascii")
    focus_protocol._atomic_write_ascii(
        state_path,
        valid_state.replace("mode selected_only", "mode corrupt"),
    )
    interpreter.eval("autogmx_focus_poll")
    assert int(interpreter.eval("set ::autogmx_focus_retired")) == 0
    assert int(interpreter.eval("llength $::autogmx_sim_after")) == after_count + 1
    assert int(interpreter.eval("llength $::autogmx_sim_commands")) == command_count

    tampered = valid_state.replace(
        f"token {second_ack.token}", f"token {'b' * 64}",
    ).replace("revision 2", "revision 3")
    focus_protocol._atomic_write_ascii(state_path, tampered)
    interpreter.eval("autogmx_focus_poll")

    assert int(interpreter.eval("set ::autogmx_focus_last_revision")) == 2
    assert int(interpreter.eval("llength $::autogmx_sim_commands")) == command_count
    assert int(interpreter.eval("llength $::autogmx_sim_after")) == after_count + 1
    assert int(interpreter.eval("set ::autogmx_focus_retired")) == 1
    interpreter.eval("autogmx_focus_poll")
    assert int(interpreter.eval("llength $::autogmx_sim_after")) == after_count + 1
    ack_text = (tmp_path / "selected_residues.ack").read_text(encoding="ascii")
    assert "revision 2" in ack_text


def test_render_focus_flag_requires_boolean() -> None:
    with pytest.raises(VmdIntegrationError, match="布尔"):
        render_vmd_tcl(COMPONENTS, residue_focus_enabled=1)


def test_new_focus_controller_flag_requires_boolean(tmp_path: Path) -> None:
    with pytest.raises(VmdIntegrationError, match="布尔"):
        prepare_vmd_session(
            _inputs(tmp_path),
            tmp_path / "analysis",
            gmx="gmx",
            runner=RecordingRunner(),
            viewer_start_new_focus_controller=1,
            enforce_disk_space=False,
        )


def test_raw_mode_rejects_focus_before_creating_session(tmp_path: Path) -> None:
    output = tmp_path / "analysis"
    with pytest.raises(VmdIntegrationError, match="原始.*残基|残基.*原始"):
        prepare_vmd_session(
            _inputs(tmp_path),
            output,
            gmx="gmx",
            runner=RecordingRunner(),
            mode="raw",
            viewer_residue_focus=_focus(),
            enforce_disk_space=False,
        )
    assert not (output / "vmd_session" / "selected_residues.state").exists()


def test_processed_focus_validates_atom_count_before_writing_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    output = tmp_path / "analysis"
    with pytest.raises(VmdIntegrationError, match="原子"):
        prepare_vmd_session(
            _inputs(tmp_path),
            output,
            gmx="gmx",
            runner=RecordingRunner(),
            viewer_residue_focus=_focus(atom_indices=(6,)),
            enforce_disk_space=False,
        )
    assert not (output / "vmd_session" / "selected_residues.state").exists()


def test_processed_focus_records_manifest_without_fingerprinting_mutable_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    result = prepare_vmd_session(
        _inputs(tmp_path),
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )

    assert result["viewer_residue_focus_enabled"] is True
    assert result["viewer_residue_focus_mode"] == "context"
    assert result["viewer_residue_focus_selected_keys"] == ["residue:3"]
    assert len(result["viewer_residue_focus_atom_index_sha256"]) == 64
    assert result["viewer_residue_focus_revision"] == 1
    assert len(result["viewer_residue_focus_token"]) == 64
    assert Path(result["viewer_residue_focus_state_path"]).is_file()
    assert Path(result["viewer_residue_focus_ack_path"]).is_file()
    fingerprint_paths = {
        str(Path(str(row["path"])).resolve()) for row in result["output_fingerprints"]
    }
    assert str(Path(result["viewer_residue_focus_state_path"]).resolve()) not in fingerprint_paths
    assert str(Path(result["viewer_residue_focus_ack_path"]).resolve()) not in fingerprint_paths
    assert "selected_residues.state" in Path(result["script"]).read_text("utf-8")


def test_focus_change_reuses_coordinates_preserves_token_and_runs_no_gromacs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )

    runner = RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_residue_focus=_focus(
            mode="selected_only", key="residue:9", color_id=4, atom_indices=(4, 5),
        ),
        enforce_disk_space=False,
    )

    assert second["reused"] is True
    assert runner.calls == []
    assert second["signature"] == first["signature"]
    assert second["viewer_residue_focus_token"] == first["viewer_residue_focus_token"]
    assert second["viewer_residue_focus_revision"] == 2
    parsed = parse_focus_state(Path(second["viewer_residue_focus_state_path"]))
    assert parsed.focus.mode == "selected_only"
    assert parsed.focus.groups[0].atom_indices == (4, 5)


def test_cached_new_focus_controller_rotates_token_without_gromacs_or_signature_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )
    Path(first["viewer_residue_focus_ack_path"]).write_text(
        "stale acknowledgement", encoding="ascii"
    )

    runner = RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_residue_focus=_focus(
            mode="selected_only", key="residue:9", color_id=4, atom_indices=(4, 5),
        ),
        viewer_start_new_focus_controller=True,
        enforce_disk_space=False,
    )

    assert second["reused"] is True
    assert runner.calls == []
    assert second["signature"] == first["signature"]
    assert "viewer_start_new_focus_controller" not in second["signature_payload"]
    assert second["viewer_residue_focus_token"] != first["viewer_residue_focus_token"]
    assert second["viewer_residue_focus_revision"] == 1
    assert Path(second["viewer_residue_focus_ack_path"]).read_bytes() == b""
    parsed = parse_focus_state(Path(second["viewer_residue_focus_state_path"]))
    assert parsed.token == second["viewer_residue_focus_token"]
    assert parsed.revision == 1
    assert parsed.focus.mode == "selected_only"
    assert parsed.focus.groups[0].atom_indices == (4, 5)


def test_cached_prepare_without_focus_does_not_rotate_or_mutate_live_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )
    state_path = Path(first["viewer_residue_focus_state_path"])
    before = state_path.read_bytes()

    runner = RecordingRunner()
    second = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        enforce_disk_space=False,
    )

    assert second["reused"] is True
    assert runner.calls == []
    assert state_path.read_bytes() == before
    assert parse_focus_state(state_path).token == first["viewer_residue_focus_token"]


def test_state_and_ack_changes_do_not_invalidate_processed_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    inputs = _inputs(tmp_path)
    first = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )
    Path(first["viewer_residue_focus_ack_path"]).write_text("changed", encoding="ascii")
    update_focus_state(Path(first["viewer_residue_focus_state_path"]).parent, _focus())

    runner = RecordingRunner()
    reused = prepare_vmd_session(
        inputs,
        tmp_path / "analysis",
        gmx="gmx",
        runner=runner,
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )

    assert reused["reused"] is True
    assert runner.calls == []


def test_manifest_stays_valid_json_after_focus_reuse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("analysis.vmd_integration._trajectory_reader_metadata", _metadata)
    result = prepare_vmd_session(
        _inputs(tmp_path),
        tmp_path / "analysis",
        gmx="gmx",
        runner=RecordingRunner(),
        viewer_residue_focus=_focus(),
        enforce_disk_space=False,
    )
    payload = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
    assert payload["viewer_residue_focus_enabled"] is True
