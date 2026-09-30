"""Plain-data protocol for chain-safe, live VMD residue focusing.

The state and acknowledgement files in this module are deliberately not Tcl.
Only fixed ASCII records and validated integers cross the Python/VMD boundary.
"""

from __future__ import annotations

import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path


FOCUS_SCHEMA = 1
FOCUS_ACK_SCHEMA = 1
FOCUS_STATE_NAME = "selected_residues.state"
FOCUS_ACK_NAME = "selected_residues.ack"
FOCUS_MAX_GROUPS = 50
FOCUS_MODES = frozenset({"context", "selected_only"})
FOCUS_MAX_WIRE_INTEGER = 999_999_999
FOCUS_MAX_STATE_BYTES = 4 * 1024 * 1024

_TOKEN_RE = re.compile(r"[0-9a-f]{64}")
_POSITIVE_INTEGER_RE = re.compile(r"[1-9][0-9]{0,8}")
_NONNEGATIVE_INTEGER_RE = re.compile(r"0|[1-9][0-9]{0,8}")


class FocusStateError(ValueError):
    """The residue-focus request or wire data is invalid."""


@dataclass(frozen=True)
class FocusGroup:
    """One selected residue and its VMD representation color."""

    key: str
    color_id: int
    atom_indices: tuple[int, ...]


@dataclass(frozen=True)
class ResidueFocusRequest:
    """Validated display mode and ordered residue groups."""

    mode: str
    groups: tuple[FocusGroup, ...]


@dataclass(frozen=True)
class FocusState:
    """Parsed state file with its locked session identity."""

    token: str
    revision: int
    focus: ResidueFocusRequest

    @property
    def mode(self) -> str:
        return self.focus.mode

    @property
    def groups(self) -> tuple[FocusGroup, ...]:
        return self.focus.groups


@dataclass(frozen=True)
class FocusAck:
    """VMD confirmation for one successfully applied revision."""

    token: str
    revision: int
    frame: int
    representation_count: int


def _integer(value: object, *, label: str, minimum: int, maximum: int | None = None) -> int:
    if type(value) is not int:
        raise FocusStateError(f"{label}必须是整数。")
    integer = int(value)
    if integer < minimum or (maximum is not None and integer > maximum):
        upper = f"–{maximum}" if maximum is not None else f"且不小于 {minimum}"
        raise FocusStateError(f"{label}必须在 {minimum}{upper} 范围内。")
    return integer


def _wire_integer(
    text: str,
    *,
    label: str,
    positive: bool = False,
    maximum: int = FOCUS_MAX_WIRE_INTEGER,
) -> int:
    pattern = _POSITIVE_INTEGER_RE if positive else _NONNEGATIVE_INTEGER_RE
    if pattern.fullmatch(text) is None:
        kind = "正整数" if positive else "非负整数"
        raise FocusStateError(f"{label}必须是至多 9 位的规范{kind}。")
    try:
        value = int(text)
    except (TypeError, ValueError) as exc:
        raise FocusStateError(f"{label}无法转换为整数。") from exc
    if value > maximum:
        raise FocusStateError(f"{label}超出允许范围。")
    return value


def normalize_focus_request(focus: ResidueFocusRequest) -> ResidueFocusRequest:
    """Return a deterministic request after strict validation."""
    if not isinstance(focus, ResidueFocusRequest):
        raise FocusStateError("残基焦点请求类型无效。")
    if focus.mode not in FOCUS_MODES:
        raise FocusStateError("残基显示模式必须为 context 或 selected_only。")
    if not isinstance(focus.groups, tuple):
        raise FocusStateError("残基焦点组必须是不可变元组。")
    if not 1 <= len(focus.groups) <= FOCUS_MAX_GROUPS:
        raise FocusStateError("残基焦点组数量必须为 1–50。")

    normalized: list[FocusGroup] = []
    keys: set[str] = set()
    for position, group in enumerate(focus.groups, start=1):
        if not isinstance(group, FocusGroup):
            raise FocusStateError(f"第 {position} 个残基焦点组类型无效。")
        key = str(group.key)
        if not key or any(ord(character) < 32 for character in key):
            raise FocusStateError(f"第 {position} 个残基焦点组缺少有效键。")
        if key in keys:
            raise FocusStateError(f"残基焦点键重复：{key}")
        keys.add(key)
        color_id = _integer(
            group.color_id,
            label=f"第 {position} 个焦点组颜色",
            minimum=0,
            maximum=31,
        )
        if not isinstance(group.atom_indices, tuple) or not group.atom_indices:
            raise FocusStateError(f"第 {position} 个残基焦点组没有原子索引。")
        atom_indices = tuple(sorted({
            _integer(
                atom_index,
                label=f"第 {position} 个焦点组原子索引",
                minimum=0,
                maximum=FOCUS_MAX_WIRE_INTEGER,
            )
            for atom_index in group.atom_indices
        }))
        normalized.append(FocusGroup(key, color_id, atom_indices))
    return ResidueFocusRequest(focus.mode, tuple(normalized))


def _validate_token(token: object) -> str:
    value = str(token)
    if _TOKEN_RE.fullmatch(value) is None:
        raise FocusStateError("VMD 残基焦点会话令牌无效。")
    return value


def _atomic_write_ascii(path: Path, text: str) -> None:
    """Replace *path* atomically and never leave a stale fixed-name temp file."""
    path = Path(path)
    try:
        encoded_size = len(text.encode("ascii"))
    except UnicodeEncodeError as exc:
        raise FocusStateError("VMD 残基焦点状态只能包含 ASCII 数据。") from exc
    if encoded_size > FOCUS_MAX_STATE_BYTES:
        raise FocusStateError("VMD 残基焦点状态超过允许的 4 MiB。")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        # Tcl/VMD may briefly hold the destination open on Windows while it
        # polls the state file. Keep the atomic replacement contract and retry
        # only that transient sharing denial; do not erase a persistent error.
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 7:
                    raise
                time.sleep(0.025 * (attempt + 1))
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _serialize_focus_state(
    focus: ResidueFocusRequest,
    *,
    token: str,
    revision: int,
) -> str:
    normalized = normalize_focus_request(focus)
    safe_token = _validate_token(token)
    safe_revision = _integer(
        revision,
        label="残基焦点 revision",
        minimum=1,
        maximum=FOCUS_MAX_WIRE_INTEGER,
    )
    rows = [
        f"AUTOGMX_RESIDUE_FOCUS {FOCUS_SCHEMA}",
        f"token {safe_token}",
        f"revision {safe_revision}",
        f"mode {normalized.mode}",
    ]
    rows.extend(
        "group %d %s" % (
            group.color_id,
            " ".join(str(atom_index) for atom_index in group.atom_indices),
        )
        for group in normalized.groups
    )
    return "\n".join(rows) + "\n"


def _read_ascii_lines(path: Path, *, label: str) -> list[str]:
    path = Path(path)
    try:
        with path.open("r", encoding="ascii", newline="") as handle:
            text = handle.read(FOCUS_MAX_STATE_BYTES + 1)
    except (OSError, UnicodeError) as exc:
        raise FocusStateError(f"无法读取{label}：{exc}") from exc
    if len(text) > FOCUS_MAX_STATE_BYTES:
        raise FocusStateError(f"{label}超过允许的 4 MiB。")
    if "\r" in text:
        raise FocusStateError(f"{label}必须使用 LF 换行，不能包含 CR。")
    if not text.endswith("\n") or text.endswith("\n\n"):
        raise FocusStateError(f"{label}必须以且仅以一个 LF 结束。")
    lines = text[:-1].split("\n")
    if not lines or any(not line for line in lines):
        raise FocusStateError(f"{label}为空或包含空记录。")
    return lines


def parse_focus_state(path: Path) -> FocusState:
    """Parse the exact state schema; no row is treated as executable text."""
    lines = _read_ascii_lines(path, label="VMD 残基焦点状态")
    if lines[0] != f"AUTOGMX_RESIDUE_FOCUS {FOCUS_SCHEMA}":
        raise FocusStateError("VMD 残基焦点状态 schema 不受支持。")
    if not 5 <= len(lines) <= 4 + FOCUS_MAX_GROUPS:
        raise FocusStateError("VMD 残基焦点状态必须包含 1–50 个组。")

    token_match = re.fullmatch(r"token ([0-9a-f]{64})", lines[1])
    revision_match = re.fullmatch(r"revision ([1-9][0-9]{0,8})", lines[2])
    mode_match = re.fullmatch(r"mode (context|selected_only)", lines[3])
    if token_match is None or revision_match is None or mode_match is None:
        raise FocusStateError("VMD 残基焦点状态头字段无效。")

    groups: list[FocusGroup] = []
    for position, line in enumerate(lines[4:], start=1):
        match = re.fullmatch(
            r"group (0|[1-9][0-9]{0,8}) "
            r"((?:0|[1-9][0-9]{0,8})(?: (?:0|[1-9][0-9]{0,8}))*)",
            line,
        )
        if match is None:
            raise FocusStateError(f"VMD 残基焦点第 {position} 个组格式无效。")
        color_id = _wire_integer(
            match.group(1), label=f"VMD 残基焦点第 {position} 个组颜色"
        )
        if not 0 <= color_id <= 31:
            raise FocusStateError(f"VMD 残基焦点第 {position} 个组颜色超出范围。")
        raw_indices = tuple(
            _wire_integer(
                item, label=f"VMD 残基焦点第 {position} 个组原子索引"
            )
            for item in match.group(2).split(" ")
        )
        if tuple(sorted(set(raw_indices))) != raw_indices:
            raise FocusStateError(f"VMD 残基焦点第 {position} 个组索引必须有序且唯一。")
        groups.append(FocusGroup(f"group:{position}", color_id, raw_indices))

    focus = normalize_focus_request(
        ResidueFocusRequest(mode_match.group(1), tuple(groups))
    )
    return FocusState(
        token=_validate_token(token_match.group(1)),
        revision=_wire_integer(
            revision_match.group(1), label="VMD 残基焦点 revision", positive=True
        ),
        focus=focus,
    )


def initialize_focus_session(
    session_dir: Path,
    focus: ResidueFocusRequest,
) -> dict[str, object]:
    """Start a new focus controller and clear any acknowledgement from the old one."""
    directory = Path(session_dir).expanduser().resolve()
    normalized = normalize_focus_request(focus)
    token = secrets.token_hex(32)
    revision = 1
    state_path = directory / FOCUS_STATE_NAME
    ack_path = directory / FOCUS_ACK_NAME
    _atomic_write_ascii(
        state_path,
        _serialize_focus_state(normalized, token=token, revision=revision),
    )
    _atomic_write_ascii(ack_path, "")
    return {
        "focus_mode": normalized.mode,
        "focus_token": token,
        "focus_revision": revision,
        "focus_state_path": str(state_path),
        "focus_ack_path": str(ack_path),
    }


def update_focus_state(session_dir: Path, focus: ResidueFocusRequest) -> int:
    """Publish the next revision while preserving the running VMD's token."""
    directory = Path(session_dir).expanduser().resolve()
    state_path = directory / FOCUS_STATE_NAME
    current = parse_focus_state(state_path)
    revision = current.revision + 1
    _atomic_write_ascii(
        state_path,
        _serialize_focus_state(
            normalize_focus_request(focus),
            token=current.token,
            revision=revision,
        ),
    )
    return revision


def _parse_focus_ack(path: Path) -> FocusAck:
    lines = _read_ascii_lines(path, label="VMD 残基焦点确认")
    if len(lines) != 5 or lines[0] != f"AUTOGMX_RESIDUE_FOCUS_ACK {FOCUS_ACK_SCHEMA}":
        raise FocusStateError("VMD 残基焦点确认 schema 或记录数无效。")
    token_match = re.fullmatch(r"token ([0-9a-f]{64})", lines[1])
    revision_match = re.fullmatch(r"revision ([1-9][0-9]{0,8})", lines[2])
    frame_match = re.fullmatch(r"frame (0|[1-9][0-9]{0,8})", lines[3])
    reps_match = re.fullmatch(r"representations (0|[1-9][0-9]{0,8})", lines[4])
    if None in (token_match, revision_match, frame_match, reps_match):
        raise FocusStateError("VMD 残基焦点确认字段无效。")
    assert token_match is not None
    assert revision_match is not None
    assert frame_match is not None
    assert reps_match is not None
    representation_count = _wire_integer(
        reps_match.group(1), label="VMD 残基焦点确认 representations"
    )
    if not 1 <= representation_count <= FOCUS_MAX_GROUPS:
        raise FocusStateError("VMD 残基焦点确认 representations 必须为 1–50。")
    return FocusAck(
        token=_validate_token(token_match.group(1)),
        revision=_wire_integer(
            revision_match.group(1), label="VMD 残基焦点确认 revision", positive=True
        ),
        frame=_wire_integer(frame_match.group(1), label="VMD 残基焦点确认 frame"),
        representation_count=representation_count,
    )


def read_focus_ack(session_dir: Path) -> FocusAck | None:
    """Return an acknowledgement only when it belongs to the current state token."""
    directory = Path(session_dir).expanduser().resolve()
    try:
        state = parse_focus_state(directory / FOCUS_STATE_NAME)
        ack = _parse_focus_ack(directory / FOCUS_ACK_NAME)
    except FocusStateError:
        return None
    if ack.token != state.token:
        return None
    return ack


def render_focus_tcl() -> str:
    """Render a Tcl 8.5/VMD 1.9.3 compatible, data-only polling fragment."""
    return r'''# AutoGMX residue-focus controller (fixed ASCII data only)
set ::autogmx_focus_state [file join [file dirname [info script]] selected_residues.state]
set ::autogmx_focus_ack [file join [file dirname [info script]] selected_residues.ack]
set ::autogmx_focus_last_revision 0
set ::autogmx_focus_repnames {}
set ::autogmx_focus_token ""
set ::autogmx_focus_atom_count [molinfo $::autogmx_molid get numatoms]
set ::autogmx_focus_retired 0
if {![info exists ::autogmx_focus_background_repname]} {
    set ::autogmx_focus_background_repname ""
}

proc autogmx_focus_read_state {path} {
    if {![file isfile $path]} { error "focus state is missing" }
    set channel [open $path r]
    fconfigure $channel -encoding ascii -translation lf
    if {[catch {set payload [read $channel 4194305]} read_problem]} {
        close $channel
        error "focus state read failed"
    }
    close $channel
    if {[string length $payload] > 4194304} { error "focus state is too large" }
    if {[string first "\r" $payload] >= 0} { error "focus state has CR data" }
    if {[string length $payload] < 1 || [string index $payload end] ne "\n"} {
        error "focus state must end with one LF"
    }
    set payload [string range $payload 0 end-1]
    if {[string length $payload] < 1 || [string index $payload end] eq "\n"} {
        error "focus state has an extra terminal row"
    }
    set rows [split $payload "\n"]
    set row_count [llength $rows]
    if {$row_count < 5 || $row_count > 54} { error "focus row count is invalid" }
    if {[lindex $rows 0] ne "AUTOGMX_RESIDUE_FOCUS 1"} { error "focus schema is invalid" }

    if {![regexp {^token (.+)$} [lindex $rows 1] ignored token]} { error "focus token row is invalid" }
    if {![regexp {^[0-9a-f]{64}$} $token]} { error "focus token is invalid" }
    if {![regexp {^revision ([1-9][0-9]{0,8})$} [lindex $rows 2] ignored revision]} { error "focus revision is invalid" }
    if {![string is integer -strict $revision]} { error "focus revision is too large" }
    if {![regexp {^mode (context|selected_only)$} [lindex $rows 3] ignored mode]} { error "focus mode is invalid" }

    set groups {}
    foreach row [lrange $rows 4 end] {
        if {![regexp {^group (0|[1-9][0-9]{0,8}) ((0|[1-9][0-9]{0,8})( (0|[1-9][0-9]{0,8}))*)$} $row ignored color atom_text first_atom atom_tail last_atom]} {
            error "focus group is invalid"
        }
        if {![string is integer -strict $color] || $color < 0 || $color > 31} {
            error "focus color is invalid"
        }
        set previous -1
        foreach atom_index [split $atom_text " "] {
            if {![string is integer -strict $atom_index] || $atom_index < 0} {
                error "focus atom index is invalid"
            }
            if {$atom_index <= $previous} { error "focus atom indices are not unique and sorted" }
            set previous $atom_index
        }
        lappend groups [list $color $atom_text]
    }
    if {[llength $groups] < 1 || [llength $groups] > 50} { error "focus group count is invalid" }
    return [list $token $revision $mode $groups]
}

proc autogmx_focus_write_ack {revision frame representation_count} {
    set temporary "$::autogmx_focus_ack.tmp"
    set channel [open $temporary w]
    fconfigure $channel -encoding ascii -translation lf
    puts $channel "AUTOGMX_RESIDUE_FOCUS_ACK 1"
    puts $channel "token $::autogmx_focus_token"
    puts $channel "revision $revision"
    puts $channel "frame $frame"
    puts $channel "representations $representation_count"
    close $channel
    file rename -force $temporary $::autogmx_focus_ack
}

proc autogmx_focus_resolve_rep {repname} {
    if {$repname eq ""} { return -1 }
    if {[catch {set repid [mol repindex $::autogmx_molid $repname]}]} {
        return -1
    }
    if {![string is integer -strict $repid] || $repid < 0} { return -1 }
    return $repid
}

proc autogmx_focus_add_group_rep {selection color} {
    set repid [autogmx_add_rep $::autogmx_molid $selection [list Licorice 0.200000 12.000000 12.000000] [list ColorID $color] 1 Opaque]
    return [list $repid [mol repname $::autogmx_molid $repid]]
}

proc autogmx_focus_add_background_rep {} {
    set repid [autogmx_add_rep $::autogmx_molid {protein} [list NewCartoon 0.300000 10.000000 4.100000 0] [list Structure] 1 Transparent]
    set ::autogmx_focus_background_repname [mol repname $::autogmx_molid $repid]
    return $repid
}

proc autogmx_focus_apply_once {} {
    set state [autogmx_focus_read_state $::autogmx_focus_state]
    set token [lindex $state 0]
    set revision [lindex $state 1]
    set mode [lindex $state 2]
    set groups [lindex $state 3]
    if {$::autogmx_focus_token eq ""} {
        error "focus token does not match this VMD session"
    }
    if {$token ne $::autogmx_focus_token} {
        set ::autogmx_focus_retired 1
        catch {puts "AutoGMX residue focus controller retired: session token changed"}
        return
    }
    if {$revision <= $::autogmx_focus_last_revision} { return }

    # Validate every atom against the loaded System before changing any rep.
    foreach group $groups {
        set atom_text [lindex $group 1]
        foreach atom_index [split $atom_text " "] {
            if {$atom_index < 0 || !($atom_index < $::autogmx_focus_atom_count)} {
                error "focus atom index exceeds loaded System"
            }
        }
    }

    set active_count 0
    foreach group $groups {
        set color [lindex $group 0]
        set atom_text [lindex $group 1]
        set selection "index $atom_text"
        set repid -1
        if {$active_count < [llength $::autogmx_focus_repnames]} {
            set repname [lindex $::autogmx_focus_repnames $active_count]
            set repid [autogmx_focus_resolve_rep $repname]
        }
        if {$repid < 0} {
            set created [autogmx_focus_add_group_rep $selection $color]
            set repid [lindex $created 0]
            set repname [lindex $created 1]
            if {$active_count < [llength $::autogmx_focus_repnames]} {
                lset ::autogmx_focus_repnames $active_count $repname
            } else {
                lappend ::autogmx_focus_repnames $repname
            }
        }
        mol modselect $repid $::autogmx_molid $selection
        mol modstyle $repid $::autogmx_molid Licorice 0.200000 12.000000 12.000000
        mol modcolor $repid $::autogmx_molid ColorID $color
        mol modmaterial $repid $::autogmx_molid Opaque
        mol showrep $::autogmx_molid $repid 1
        incr active_count
    }
    for {set position $active_count} {$position < [llength $::autogmx_focus_repnames]} {incr position} {
        set repid [autogmx_focus_resolve_rep [lindex $::autogmx_focus_repnames $position]]
        if {$repid >= 0} { mol showrep $::autogmx_molid $repid 0 }
    }

    set background_repid [autogmx_focus_resolve_rep $::autogmx_focus_background_repname]
    if {$mode eq "context" && $background_repid < 0} {
        set background_repid [autogmx_focus_add_background_rep]
    }
    if {$background_repid >= 0} {
        if {$mode eq "context"} {
            mol modmaterial $background_repid $::autogmx_molid Transparent
            mol showrep $::autogmx_molid $background_repid 1
        } else {
            mol showrep $::autogmx_molid $background_repid 0
        }
    }
    set current_frame [molinfo $::autogmx_molid get frame]
    autogmx_focus_write_ack $revision $current_frame $active_count
    set ::autogmx_focus_last_revision $revision
}

# Lock this script to the token that existed when this VMD session started.
if {![catch {set autogmx_focus_initial [autogmx_focus_read_state $::autogmx_focus_state]} initial_problem]} {
    set ::autogmx_focus_token [lindex $autogmx_focus_initial 0]
}

proc autogmx_focus_poll {} {
    if {$::autogmx_focus_retired} { return }
    if {[catch {autogmx_focus_apply_once} poll_problem]} {
        catch {puts "AutoGMX residue focus ignored: $poll_problem"}
    }
    if {!$::autogmx_focus_retired} { after 500 autogmx_focus_poll }
}
after 500 autogmx_focus_poll'''


__all__ = [
    "FocusAck",
    "FocusGroup",
    "FocusState",
    "FocusStateError",
    "ResidueFocusRequest",
    "initialize_focus_session",
    "normalize_focus_request",
    "parse_focus_state",
    "read_focus_ack",
    "render_focus_tcl",
    "update_focus_state",
]
