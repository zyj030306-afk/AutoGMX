"""Optional, reproducible VMD sessions for complete GROMACS trajectories."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import webbrowser
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from workflow.checkpoint import output_fingerprints
from workflow.box_preview import BoxPreviewState, matrix_volume_nm3
from workflow.components import AMINO_ACIDS, IONS, NUCLEIC_ACIDS, WATERS
from workflow.runner import CommandRunner
from workflow.system_builder import parse_gro, read_index_atom_groups

from .multimer import multimer_aggregate_fingerprint
from .trajectory import MULTIMER_PBC_PIPELINE, prepare_full_viewer_trajectory
from .vmd_residue_focus import (
    FocusStateError,
    ResidueFocusRequest,
    initialize_focus_session,
    normalize_focus_request,
    parse_focus_state,
    render_focus_tcl,
    update_focus_state,
)
from version import __version__


VMD_DOWNLOAD_URL = "https://www.ks.uiuc.edu/Development/Download/download.cgi?PackageName=VMD"
VMD_RECORD_SCHEMA = 1
VMD_SESSION_SCHEMA = 3
VMD_SESSION_DIRNAME = "vmd_session"
VMD_BOX_PREVIEW_SCHEMA = 1
VMD_BOX_PREVIEW_CACHE_DIRNAME = ".autogmx_preview_sessions"
VMD_BOX_PREVIEW_DIR = Path("vmd_box")
LEGACY_VMD_BOX_PREVIEW_DIR = Path(".autogmx_preview") / "vmd_box"
VMD_VIEW_MEMORY_CAP_BYTES = 2 * 1024**3
VMD_VIEW_MEMORY_FRACTION = 0.20
VMD_VIEW_MAX_FRAMES = 2000
VMD_VIEW_FALLBACK_STEP = 10
VMD_VIEW_MAX_STEP = 10000
VMD_PROCESSING_REVISION = 4
VMD_LEGACY_CACHE_VERSIONS = frozenset({"0.5.95", "0.5.96", "0.5.97"})
MONOMER_PBC_PIPELINE = "whole -> effective-first-frame nojump -> mol-center -> rot+trans fit"
LEGACY_VMD_BOX_PREVIEW_FILES = frozenset({
    "solute_preview.pdb",
    "box_state.dat",
    "autogmx_box_preview.tcl",
    "vmd_box_preview.log",
})
_ATOMIC_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


class VmdIntegrationError(RuntimeError):
    """A user-facing VMD discovery, preparation, or launch error."""


def _replace_with_permission_retry(source: Path, destination: Path) -> None:
    """Replace one file after bounded retries for transient Windows locks."""
    for attempt in range(len(_ATOMIC_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if attempt >= len(_ATOMIC_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_ATOMIC_REPLACE_RETRY_DELAYS[attempt])


@dataclass(frozen=True)
class ProteinChainDetection:
    """Advisory protein-chain count obtained from a TPR topology."""

    count: int | None
    source: str
    warning: str | None = None


def detect_protein_chain_count(topology: Path) -> ProteinChainDetection:
    """Count protein chains without reading trajectory coordinates.

    Detection only supplies a GUI default.  Unsupported TPR files or missing
    topology labels therefore return an unavailable result instead of blocking
    the VMD workflow; users can still select multimer display manually.
    """
    try:
        import MDAnalysis as mda

        universe = mda.Universe(
            str(Path(topology).expanduser().resolve()),
            topology_format="TPR",
        )
    except Exception as exc:  # noqa: BLE001 - advisory detection must be nonfatal
        return ProteinChainDetection(None, "unavailable", str(exc))
    return protein_chains_from_universe(universe)


def protein_chains_from_universe(universe) -> ProteinChainDetection:
    """Compute the chain display default from an already-open topology."""
    try:
        protein = universe.select_atoms("protein")
        if len(protein) == 0:
            return ProteinChainDetection(0, "protein_segments")

        segments = {
            str(segment.segid).strip()
            for segment in protein.segments
            if len(segment.atoms.select_atoms("protein")) > 0
        }
        segments.discard("")
        if segments:
            return ProteinChainDetection(len(segments), "protein_segments")

        chain_ids = {str(value).strip() for value in protein.chainIDs}
        chain_ids.discard("")
        if chain_ids:
            return ProteinChainDetection(len(chain_ids), "protein_chain_ids")
        return ProteinChainDetection(
            None,
            "unavailable",
            "TPR 未提供可区分的蛋白链标识。",
        )
    except Exception as exc:  # noqa: BLE001 - advisory detection must be nonfatal
        return ProteinChainDetection(None, "unavailable", str(exc))


@dataclass(frozen=True)
class VmdInstallation:
    executable: Path
    version: str | None
    source: str
    validated: bool
    detail: str = ""

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["executable"] = str(self.executable)
        return payload


@dataclass(frozen=True)
class VmdBoxPreviewLaunch:
    process: Any
    pid: int
    command: tuple[str, ...]
    session_dir: Path
    log_path: Path


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    _replace_with_permission_retry(temporary, path)
    return path


def _write_text_atomic(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    _replace_with_permission_retry(temporary, path)
    return path


def _unique_candidates(
    candidates: Iterable[tuple[Path, str]],
) -> list[tuple[Path, str]]:
    result: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for raw, source in candidates:
        try:
            path = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        result.append((path, source))
    return result


def _advertised_vmd_target(shortcut: Path) -> Path | None:
    """Read the installed executable behind a Windows Installer shortcut."""
    import ctypes

    msi = ctypes.WinDLL("msi.dll")
    product = ctypes.create_unicode_buffer(39)
    component = ctypes.create_unicode_buffer(39)
    link = msi.MsiGetShortcutTargetW
    link.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p)
    link.restype = ctypes.c_uint
    if link(str(shortcut), product, None, component) != 0:
        return None
    target = ctypes.create_unicode_buffer(32768)
    size = ctypes.c_uint(len(target))
    component_path = msi.MsiGetComponentPathW
    component_path.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint))
    component_path.restype = ctypes.c_int
    if component_path(product.value, component.value, target, ctypes.byref(size)) != 3:  # INSTALLSTATE_LOCAL
        return None
    path = Path(target.value)
    return path if path.is_absolute() and path.name.casefold() in {"vmd.exe", "vmd2.exe"} else None


def _windows_vmd_shortcuts(user_home: Path, env: Mapping[str, str]) -> Iterable[Path]:
    roots = [user_home / "Desktop"]
    if env.get("PUBLIC"):
        roots.append(Path(env["PUBLIC"]) / "Desktop")
    for key in ("APPDATA", "PROGRAMDATA"):
        if env.get(key):
            roots.append(Path(env[key]) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    for root in roots:
        for pattern in ("VMD*.lnk", "VMD*/VMD*.lnk", "University of Illinois*/VMD*.lnk", "University of Illinois*/VMD*/VMD*.lnk"):
            try:
                yield from root.glob(pattern)
            except OSError:
                continue


def candidate_vmd_executables(
    preferred: str | Path | None = None,
    *,
    system: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> list[tuple[Path, str]]:
    """Return bounded, platform-aware VMD candidates without a full-disk scan."""
    env = dict(os.environ if environ is None else environ)
    platform_name = (system or platform.system()).lower()
    user_home = (home or Path.home()).expanduser()
    candidates: list[tuple[Path, str]] = []
    if preferred:
        candidates.append((Path(preferred), "用户记录/手动选择"))
    for command in (
        ("vmd.exe", "vmd", "vmd2")
        if platform_name == "windows"
        else ("vmd", "vmd2")
    ):
        located = which(command)
        if located:
            candidates.append((Path(located), "PATH"))

    if platform_name == "windows":
        if os.name == "nt":
            for shortcut in _windows_vmd_shortcuts(user_home, env):
                try:
                    target = _advertised_vmd_target(shortcut)
                except OSError:
                    continue
                if target is not None:
                    candidates.append((target, "Windows Installer 快捷方式"))
        roots = [
            Path(value) for value in (
                env.get("ProgramFiles"),
                env.get("ProgramFiles(x86)"),
                env.get("LOCALAPPDATA"),
            ) if value
        ]
        relative_candidates = (
            Path("VMD") / "vmd.exe",
            Path("VMD") / "bin" / "vmd.exe",
            Path("University of Illinois") / "VMD" / "vmd.exe",
            Path("University of Illinois") / "VMD" / "bin" / "vmd.exe",
            Path("Programs") / "VMD" / "vmd.exe",
            Path("Programs") / "VMD" / "bin" / "vmd.exe",
        )
        for root in roots:
            candidates.extend((root / item, "常见安装目录") for item in relative_candidates)
            for pattern in (
                "VMD*/vmd.exe",
                "VMD*/bin/vmd.exe",
                "University of Illinois/VMD*/vmd.exe",
                "University of Illinois/VMD*/bin/vmd.exe",
                "Programs/VMD*/vmd.exe",
                "Programs/VMD*/bin/vmd.exe",
            ):
                try:
                    candidates.extend((item, "常见安装目录") for item in root.glob(pattern))
                except OSError:
                    pass
    elif platform_name == "darwin":
        for root in (Path("/Applications"), user_home / "Applications"):
            for pattern in (
                "VMD*.app/Contents/MacOS/VMD",
                "VMD*.app/Contents/MacOS/startup.command",
            ):
                try:
                    candidates.extend((item, "macOS Applications") for item in root.glob(pattern))
                except OSError:
                    pass
    else:
        candidates.extend([
            (Path("/usr/local/bin/vmd"), "常见安装目录"),
            (Path("/usr/bin/vmd"), "常见安装目录"),
            (Path("/usr/local/bin/vmd2"), "VMD 2 常见安装目录"),
            (Path("/usr/bin/vmd2"), "VMD 2 常见安装目录"),
            (user_home / "bin" / "vmd", "用户 bin"),
            (user_home / "bin" / "vmd2", "VMD 2 用户 bin"),
        ])
        for root in (Path("/usr/local"), Path("/opt"), user_home):
            for pattern in ("VMD*/bin/vmd", "vmd-2*/bin/vmd"):
                try:
                    candidates.extend((item, "VMD 2 常见安装目录") for item in root.glob(pattern))
                except OSError:
                    pass
    return _unique_candidates(candidates)


def _hidden_subprocess_options() -> dict[str, object]:
    if os.name != "nt" or not hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {}
    return {"creationflags": subprocess.CREATE_NO_WINDOW}


def _parse_vmd_version(output: str) -> str | None:
    patterns = (
        # 1.9.x prints e.g. ``VMD for WIN64, version 1.9.4a57``.
        r"\bVMD\b[^\r\n]*?\bversion\s*[:=]?\s*([0-9][^\s,)]+)",
        # VMD 2 alpha builds have appeared as both ``VMD 2.0.0a6`` and
        # ``VMD version: 2.0.0a6``.  Keep this deliberately permissive: the
        # value is informational and must not gate a validated executable.
        r"\bVMD\s+(?:for\s+[^,\r\n]+,\s*)?([0-9]+\.[0-9]+(?:\.[0-9]+)?[A-Za-z0-9.-]*)",
        r"\b(?:version|release)\s*[:=]?\s*(2\.[0-9]+(?:\.[0-9]+)?[A-Za-z0-9.-]*)",
    )
    for pattern in patterns:
        match = re.search(pattern, output, re.IGNORECASE)
        if match:
            return match.group(1)
    return None


def validate_vmd_executable(
    executable: str | Path,
    *,
    source: str = "手动选择",
    timeout: float = 60.0,
    run: Callable[..., Any] = subprocess.run,
) -> VmdInstallation:
    """Verify that a candidate executes VMD's text-mode Tcl interpreter."""
    path = Path(executable).expanduser().resolve()
    if not path.is_file():
        return VmdInstallation(path, None, source, False, "文件不存在")
    marker = "AUTOGMX_VMD_PROBE_OK"
    try:
        with tempfile.TemporaryDirectory(prefix="autogmx-vmd-probe-") as temporary:
            probe_path = Path(temporary) / "probe.tcl"
            # Print the marker before querying optional introspection APIs.
            # VMD 2.0 alpha builds retain Tcl scripting but some builds do not
            # expose the legacy ``vmdinfo version`` command.  A missing command
            # must not turn an otherwise working viewer into a false negative.
            probe_path.write_text(
                f"puts {{{marker}}}\n"
                'if {[catch {vmdinfo version} autogmx_vmd_version]} { set autogmx_vmd_version unknown }\n'
                'puts "VMD version $autogmx_vmd_version"\n'
                "quit\n",
                encoding="utf-8",
            )
            command = [str(path), "-dispdev", "text", "-e", probe_path.name, "-eofexit"]
            completed = run(
                command,
                cwd=probe_path.parent,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=timeout,
                check=False,
            )
            # A few VMD 2.0 alpha launchers accept ``-e`` but reject the
            # historical ``-eofexit`` switch.  The probe script calls quit,
            # so retry once without that optional switch after a non-zero
            # result.  Do not retry on a successful process or on exceptions.
            if int(getattr(completed, "returncode", 1) or 0) != 0:
                completed = run(
                    command[:-1],
                    cwd=probe_path.parent,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    capture_output=True,
                    timeout=timeout,
                    check=False,
                )
    except subprocess.TimeoutExpired:
        return VmdInstallation(
            path, None, source, False,
            f"VMD 文本探测在 {timeout:g} 秒内未退出；已停止探测。",
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return VmdInstallation(path, None, source, False, str(exc))
    output = f"{getattr(completed, 'stdout', '')}\n{getattr(completed, 'stderr', '')}"
    version = _parse_vmd_version(output)
    ok = int(getattr(completed, "returncode", 1) or 0) == 0 and marker in output
    detail = "VMD 文本模式验证通过" if ok else output.strip()[-1200:]
    return VmdInstallation(path, version, source, ok, detail)


def discover_vmd(
    preferred: str | Path | None = None,
    *,
    candidates: Sequence[tuple[Path, str]] | None = None,
    validator: Callable[..., VmdInstallation] = validate_vmd_executable,
) -> VmdInstallation | None:
    """Return the first validated VMD installation from a bounded scan."""
    items = list(candidates) if candidates is not None else candidate_vmd_executables(preferred)
    for path, source in items:
        if not Path(path).is_file():
            continue
        result = validator(path, source=source)
        if result.validated:
            return result
    return None


def load_vmd_record(path: Path) -> str | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None
    if payload.get("schema_version") != VMD_RECORD_SCHEMA:
        return None
    value = str(payload.get("executable") or "").strip()
    return value or None


def save_vmd_record(path: Path, installation: VmdInstallation) -> Path:
    if not installation.validated:
        raise VmdIntegrationError("拒绝记录未通过验证的 VMD 可执行文件。")
    payload = {
        "schema_version": VMD_RECORD_SCHEMA,
        "saved_utc": datetime.now(timezone.utc).isoformat(),
        **installation.as_dict(),
    }
    return _write_json_atomic(path, payload)


def open_vmd_download_page(
    open_url: Callable[[str], Any] = webbrowser.open,
) -> bool:
    return bool(open_url(VMD_DOWNLOAD_URL))


def is_legacy_box_preview_only_project(project_root: Path) -> bool:
    """Recognize the exact preview-only tree written by AutoGMX 0.5.53.

    This deliberately accepts no unrelated file.  It lets a user save a new
    project into a directory that the old live preview made non-empty, without
    deleting or silently ignoring arbitrary user data.
    """
    root = Path(project_root).expanduser().resolve()
    if not root.is_dir():
        return False
    try:
        top_level = list(root.iterdir())
    except OSError:
        return False
    legacy_parent = root / LEGACY_VMD_BOX_PREVIEW_DIR.parent
    legacy_session = root / LEGACY_VMD_BOX_PREVIEW_DIR
    if top_level != [legacy_parent] or legacy_parent.is_symlink():
        return False
    if not legacy_session.is_dir() or legacy_session.is_symlink():
        return False
    try:
        for item in legacy_parent.rglob("*"):
            if item.is_symlink():
                return False
            if item.is_dir():
                if item != legacy_session:
                    return False
                continue
            name = item.name.removesuffix(".tmp")
            if item.parent != legacy_session or name not in LEGACY_VMD_BOX_PREVIEW_FILES:
                return False
    except OSError:
        return False
    return True


def box_preview_session_dir(project_root: Path) -> Path:
    """Create a deterministic sibling cache without creating the MD project."""
    project = Path(project_root).expanduser().resolve()
    parent = project.parent
    parent.mkdir(parents=True, exist_ok=True)
    project_key = hashlib.sha256(
        os.path.normcase(str(project)).encode("utf-8")
    ).hexdigest()[:24]
    preview_parent = parent / VMD_BOX_PREVIEW_CACHE_DIRNAME
    project_cache = preview_parent / project_key
    lexical_session = project_cache / VMD_BOX_PREVIEW_DIR
    for candidate in (preview_parent, project_cache, lexical_session):
        if candidate.exists() and candidate.is_symlink():
            raise VmdIntegrationError(
                f"VMD box preview path must not be a symbolic link: {candidate}"
            )
    session = lexical_session.resolve()
    resolved_preview_parent = preview_parent.resolve()
    if resolved_preview_parent not in session.parents:
        raise VmdIntegrationError(
            f"VMD box preview directory escaped its sibling cache: {session}"
        )
    session.mkdir(parents=True, exist_ok=True)
    resolved = session.resolve()
    if resolved_preview_parent not in resolved.parents:
        raise VmdIntegrationError(
            f"VMD box preview directory escaped its sibling cache: {resolved}"
        )
    return resolved


def _finite_preview_values(state: BoxPreviewState) -> list[float]:
    return [
        *state.origin_nm,
        *(component for vector in state.vectors_nm for component in vector),
        state.minimum_face_distance_nm,
        state.volume_nm3,
    ]


def write_vmd_box_preview_state(
    session_dir: Path,
    state: BoxPreviewState,
) -> Path:
    """Atomically publish a numeric-only state record for the VMD watcher."""
    session = Path(session_dir).expanduser().resolve()
    if state.schema_version != VMD_BOX_PREVIEW_SCHEMA:
        raise VmdIntegrationError(
            f"Unsupported VMD box-preview schema: {state.schema_version}"
        )
    if state.revision < 1 or state.structure_revision < 1:
        raise VmdIntegrationError("VMD box-preview revision values must be positive")
    if state.source not in {"planned", "actual"}:
        raise VmdIntegrationError(f"Unsupported VMD box-preview source: {state.source}")
    if not all(math.isfinite(value) for value in _finite_preview_values(state)):
        raise VmdIntegrationError("VMD box-preview numeric values must be finite")
    measured_volume = matrix_volume_nm3(state.vectors_nm)
    if measured_volume <= 1e-12 or state.volume_nm3 <= 1e-12:
        raise VmdIntegrationError("VMD box-preview matrix must have positive volume")
    if not math.isclose(measured_volume, state.volume_nm3, rel_tol=1e-6, abs_tol=1e-9):
        raise VmdIntegrationError("VMD box-preview matrix and recorded volume disagree")

    def numbers(values: Sequence[float]) -> str:
        return " ".join(f"{float(value):.9g}" for value in values)

    lines = [
        f"AUTOGMX_BOX_PREVIEW {VMD_BOX_PREVIEW_SCHEMA}",
        f"revision {state.revision}",
        f"structure_revision {state.structure_revision}",
        f"source {state.source}",
        f"box_type {state.box_type}",
        f"origin_nm {numbers(state.origin_nm)}",
        f"vector_a_nm {numbers(state.vectors_nm[0])}",
        f"vector_b_nm {numbers(state.vectors_nm[1])}",
        f"vector_c_nm {numbers(state.vectors_nm[2])}",
        f"inside {1 if state.inside else 0}",
        f"atom_count {state.atom_count}",
        f"outside_atoms {state.outside_atom_count}",
        f"minimum_face_distance_nm {state.minimum_face_distance_nm:.9g}",
        f"volume_nm3 {state.volume_nm3:.9g}",
        "",
    ]
    return _write_text_atomic(session / "box_state.dat", "\n".join(lines))


def render_vmd_box_preview_tcl(
    ligand_resnames: Sequence[str],
    *,
    poll_ms: int = 250,
) -> str:
    """Render a fixed-file VMD watcher with no network or command transport."""
    if int(poll_ms) < 50:
        raise VmdIntegrationError("VMD box-preview polling interval must be at least 50 ms")
    ligands: list[str] = []
    for raw in ligand_resnames:
        name = str(raw).strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,5}", name):
            raise VmdIntegrationError(f"Unsafe VMD preview residue name: {raw!r}")
        if name not in ligands:
            ligands.append(name)
    ligand_selection = " ".join(ligands)
    ligand_block = ""
    if ligand_selection:
        ligand_block = f'''    mol selection "resname {ligand_selection}"
    mol representation Licorice 0.200000 12.000000 12.000000
    mol color Name
    mol material Opaque
    mol addrep $autogmx_molid
'''
    return f'''# AutoGMX live simulation-box preview
if {{[llength $argv] != 1}} {{
    error "AutoGMX box preview requires one session directory argument"
}}
set autogmx_session [file normalize [lindex $argv 0]]
set autogmx_state_file [file join $autogmx_session box_state.dat]
set autogmx_structure_file [file join $autogmx_session solute_preview.pdb]
set autogmx_revision -1
set autogmx_structure_revision -1
set autogmx_molid -1
set autogmx_first_view 1

proc autogmx_read_state {{path}} {{
    set handle [open $path r]
    set content [read $handle]
    close $handle
    set lines [split $content "\n"]
    if {{[lindex $lines 0] ne "AUTOGMX_BOX_PREVIEW 1"}} {{
        error "Invalid AutoGMX box preview state"
    }}
    array set result {{}}
    foreach line [lrange $lines 1 end] {{
        set fields [split [string trim $line]]
        if {{[llength $fields] < 2}} {{ continue }}
        set key [lindex $fields 0]
        switch -- $key {{
            revision - structure_revision - source - box_type - inside - atom_count - outside_atoms - minimum_face_distance_nm - volume_nm3 {{
                set result($key) [lindex $fields 1]
            }}
            origin_nm - vector_a_nm - vector_b_nm - vector_c_nm {{
                if {{[llength $fields] != 4}} {{ error "Invalid vector in AutoGMX box preview state" }}
                set result($key) [lrange $fields 1 3]
            }}
        }}
    }}
    foreach required {{revision structure_revision origin_nm vector_a_nm vector_b_nm vector_c_nm inside}} {{
        if {{![info exists result($required)]}} {{ error "Missing AutoGMX box preview field: $required" }}
    }}
    return [array get result]
}}

proc autogmx_add {{left right}} {{
    return [list [expr {{[lindex $left 0] + [lindex $right 0]}}] [expr {{[lindex $left 1] + [lindex $right 1]}}] [expr {{[lindex $left 2] + [lindex $right 2]}}]]
}}

proc autogmx_angstrom {{value}} {{
    return [list [expr {{10.0 * [lindex $value 0]}}] [expr {{10.0 * [lindex $value 1]}}] [expr {{10.0 * [lindex $value 2]}}]]
}}

proc autogmx_load_structure {{structure_revision}} {{
    global autogmx_structure_file autogmx_structure_revision autogmx_molid autogmx_first_view
    if {{$autogmx_molid >= 0}} {{ mol delete $autogmx_molid }}
    mol new $autogmx_structure_file type pdb waitfor all
    set autogmx_molid [molinfo top]
    mol delrep 0 $autogmx_molid
    if {{[[atomselect $autogmx_molid "protein or nucleic"] num] > 0}} {{
        mol selection "protein or nucleic"
        mol representation NewCartoon 0.300000 10.000000 4.100000 0
        mol color Structure
        mol material Opaque
        mol addrep $autogmx_molid
    }}
{ligand_block.rstrip()}
    set autogmx_structure_revision $structure_revision
    if {{$autogmx_first_view}} {{
        display resetview
        set autogmx_first_view 0
    }}
}}

proc autogmx_draw_box {{origin a b c inside}} {{
    set o $origin
    set oa [autogmx_add $o $a]
    set ob [autogmx_add $o $b]
    set oc [autogmx_add $o $c]
    set oab [autogmx_add $oa $b]
    set oac [autogmx_add $oa $c]
    set obc [autogmx_add $ob $c]
    set oabc [autogmx_add $oab $c]
    draw delete all
    draw color [expr {{$inside ? 7 : 1}}]
    foreach edge [list [list $o $oa] [list $o $ob] [list $o $oc] [list $oa $oab] [list $oa $oac] [list $ob $oab] [list $ob $obc] [list $oc $oac] [list $oc $obc] [list $oab $oabc] [list $oac $oabc] [list $obc $oabc]] {{
        draw line [lindex $edge 0] [lindex $edge 1] width 3
    }}
}}

proc autogmx_poll {{}} {{
    global autogmx_state_file autogmx_revision autogmx_structure_revision
    if {{[file exists $autogmx_state_file]}} {{
        if {{![catch {{autogmx_read_state $autogmx_state_file}} values]}} {{
            array set state $values
            if {{$state(revision) != $autogmx_revision}} {{
                if {{$state(structure_revision) != $autogmx_structure_revision}} {{
                    autogmx_load_structure $state(structure_revision)
                }}
                autogmx_draw_box [autogmx_angstrom $state(origin_nm)] [autogmx_angstrom $state(vector_a_nm)] [autogmx_angstrom $state(vector_b_nm)] [autogmx_angstrom $state(vector_c_nm)] $state(inside)
                set autogmx_revision $state(revision)
            }}
        }}
    }}
    after {int(poll_ms)} autogmx_poll
}}

autogmx_poll
'''


def prepare_vmd_box_preview_session(
    project_root: Path,
    pdb_text: str,
    state: BoxPreviewState,
    *,
    ligand_resnames: Sequence[str],
) -> dict[str, object]:
    """Write or refresh one project's persistent VMD box-preview session."""
    session = box_preview_session_dir(project_root)
    structure = _write_text_atomic(session / "solute_preview.pdb", str(pdb_text))
    state_path = write_vmd_box_preview_state(session, state)
    script = _write_text_atomic(
        session / "autogmx_box_preview.tcl",
        render_vmd_box_preview_tcl(ligand_resnames),
    )
    return {
        "schema_version": VMD_BOX_PREVIEW_SCHEMA,
        "session_dir": str(session),
        "structure": str(structure),
        "state": str(state_path),
        "script": str(script),
        "ligand_resnames": [str(item).upper() for item in ligand_resnames],
    }


def launch_vmd_box_preview(
    installation: VmdInstallation,
    session: Mapping[str, object],
    *,
    popen: Callable[..., Any] = subprocess.Popen,
    startup_delay: float = 0.35,
) -> VmdBoxPreviewLaunch:
    """Launch one visible, persistent VMD watcher without a command shell."""
    if not installation.validated:
        raise VmdIntegrationError("VMD has not been validated and cannot be launched")
    session_dir = Path(str(session.get("session_dir") or "")).expanduser().resolve()
    script = Path(str(session.get("script") or "")).expanduser().resolve()
    structure = Path(str(session.get("structure") or "")).expanduser().resolve()
    state_path = Path(str(session.get("state") or "")).expanduser().resolve()
    if not all(path.is_file() for path in (script, structure, state_path)):
        raise VmdIntegrationError("VMD box-preview session files are incomplete")
    if session_dir not in script.parents or session_dir not in structure.parents or session_dir not in state_path.parents:
        raise VmdIntegrationError("VMD box-preview files escaped the session directory")
    log_path = session_dir / "vmd_box_preview.log"
    command = [
        str(installation.executable),
        "-e", str(script),
        "-args", str(session_dir),
    ]
    options: dict[str, object] = {
        "cwd": str(session_dir),
        "stdin": subprocess.DEVNULL,
        "shell": False,
    }
    options.update(_hidden_subprocess_options())
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(
                f"\n[{datetime.now().astimezone().isoformat()}] "
                f"Launching live box preview: {json.dumps(command, ensure_ascii=False)}\n"
            )
            handle.flush()
            process = popen(
                command,
                stdout=handle,
                stderr=subprocess.STDOUT,
                **options,
            )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise VmdIntegrationError(
            f"VMD box-preview launch failed: {exc}. Log: {log_path}"
        ) from exc
    if startup_delay > 0:
        time.sleep(float(startup_delay))
    poll = getattr(process, "poll", None)
    if callable(poll):
        returncode = poll()
        if returncode not in (None, 0):
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            except OSError:
                tail = ""
            raise VmdIntegrationError(
                f"VMD box preview exited immediately with code {returncode}. "
                f"Log: {log_path}\n{tail}"
            )
    return VmdBoxPreviewLaunch(
        process=process,
        pid=int(getattr(process, "pid", 0) or 0),
        command=tuple(command),
        session_dir=session_dir,
        log_path=log_path,
    )


def _trajectory_reader_metadata(trajectory: Path) -> dict[str, object]:
    result: dict[str, object] = {
        "frames": None,
        "atoms": None,
        "start_ps": None,
        "end_ps": None,
        "dt_ps": None,
        "inspection_method": None,
        "warning": None,
    }
    reader = None
    try:
        import MDAnalysis as mda

        factory = getattr(
            getattr(getattr(mda, "coordinates", None), "core", None),
            "reader",
            None,
        )
        if not callable(factory):
            raise RuntimeError("MDAnalysis trajectory-only reader 不可用")
        reader = factory(str(trajectory))
        total = int(len(reader))
        result["frames"] = total
        result["atoms"] = int(getattr(reader, "n_atoms", 0) or 0) or None
        result["inspection_method"] = "MDAnalysis trajectory-only reader"
        if total:
            first = reader[0]
            last = reader[-1]
            result["start_ps"] = float(getattr(first, "time", 0.0))
            result["end_ps"] = float(getattr(last, "time", 0.0))
            dt = getattr(reader, "dt", None)
            result["dt_ps"] = None if dt is None else float(dt)
    except Exception as exc:  # optional preflight must not replace GROMACS validation
        result["warning"] = f"无法预读轨迹帧信息：{exc}"
    finally:
        close = getattr(reader, "close", None)
        if callable(close):
            close()
    return result


def estimate_vmd_session_resources(
    trajectory: Path,
    output_dir: Path,
    *,
    structure: Path | None = None,
    disk_usage: Callable[[str | os.PathLike[str]], Any] = shutil.disk_usage,
) -> dict[str, object]:
    """Estimate full-frame conversion disk use and VMD coordinate memory."""
    raw = Path(trajectory).expanduser().resolve()
    output = Path(output_dir).expanduser().resolve()
    if not raw.is_file():
        raise VmdIntegrationError(f"轨迹文件不存在：{raw}")
    output.mkdir(parents=True, exist_ok=True)
    metadata = _trajectory_reader_metadata(raw)
    structure_atoms = None
    if structure is not None and Path(structure).suffix.lower() == ".gro":
        try:
            structure_atoms = len(parse_gro(Path(structure))[0])
        except (OSError, ValueError):
            structure_atoms = None
    trajectory_atoms = metadata.get("atoms")
    if structure_atoms and trajectory_atoms and structure_atoms != trajectory_atoms:
        raise VmdIntegrationError(
            f"结构与轨迹原子数不一致：结构 {structure_atoms:,}，"
            f"轨迹 {int(trajectory_atoms):,}。"
        )
    raw_size = raw.stat().st_size
    estimated_stage = raw_size if raw.suffix.lower() == ".xtc" else max(
        64 * 1024 * 1024, raw_size // 4,
    )
    required_disk = estimated_stage * 3 + 512 * 1024 * 1024
    free_disk = int(disk_usage(output).free)
    frames = metadata.get("frames")
    atoms = trajectory_atoms or structure_atoms
    estimated_memory = None
    if frames and atoms:
        # Coordinates are at least float32 xyz.  The 1.5 multiplier reserves
        # conservative per-frame/plugin overhead without claiming exact VMD use.
        estimated_memory = int(int(frames) * int(atoms) * 3 * 4 * 1.5)
    return {
        **metadata,
        "structure_atoms": structure_atoms,
        "trajectory_bytes": raw_size,
        "estimated_output_bytes": estimated_stage,
        "estimated_working_disk_bytes": required_disk,
        "free_disk_bytes": free_disk,
        "disk_sufficient": free_disk >= required_disk,
        "estimated_vmd_coordinate_memory_bytes": estimated_memory,
    }


def plan_vmd_frame_loading(
    resources: Mapping[str, object],
    *,
    requested_step: int = 0,
    total_memory_bytes: int | float = 0,
) -> dict[str, object]:
    """Resolve one memory-safe, visualization-only trajectory stride."""
    try:
        requested = int(requested_step)
    except (TypeError, ValueError) as exc:
        raise VmdIntegrationError("VMD 加载步长必须是整数；0 表示自动。") from exc
    if requested < 0 or requested > VMD_VIEW_MAX_STEP:
        raise VmdIntegrationError("VMD 加载步长必须为自动或 1–10,000。")

    frames = int(resources.get("frames") or 0)
    memory = int(resources.get("estimated_vmd_coordinate_memory_bytes") or 0)
    physical = max(0, int(float(total_memory_bytes or 0)))
    target = (
        min(
            VMD_VIEW_MEMORY_CAP_BYTES,
            int(physical * VMD_VIEW_MEMORY_FRACTION),
        )
        if physical
        else VMD_VIEW_MEMORY_CAP_BYTES
    )
    target = max(1, target)

    memory_step = math.ceil(memory / target) if memory else 1
    frame_step = math.ceil(frames / VMD_VIEW_MAX_FRAMES) if frames else 1
    incomplete = not memory or not frames
    automatic = max(1, memory_step, frame_step)
    if incomplete:
        automatic = max(automatic, VMD_VIEW_FALLBACK_STEP)
    step = automatic if requested == 0 else requested
    source = "auto" if requested == 0 else "manual"
    loaded_frames = math.ceil(frames / step) if frames else None
    loaded_memory = math.ceil(memory / step) if memory else None
    high_risk = source == "manual" and (
        (incomplete and step == 1)
        or (loaded_memory is not None and loaded_memory > target)
        or (loaded_frames is not None and loaded_frames > VMD_VIEW_MAX_FRAMES)
    )
    warning = (
        "轨迹帧数或坐标内存估算不完整；自动使用保守步长。"
        if incomplete
        else None
    )
    return {
        "viewer_frame_step": step,
        "viewer_frame_step_source": source,
        "recommended_viewer_frame_step": automatic,
        "safe_vmd_memory_target_bytes": target,
        "estimated_vmd_loaded_frames": loaded_frames,
        "estimated_vmd_loaded_memory_bytes": loaded_memory,
        "high_risk": high_risk,
        "viewer_warning": warning,
    }


def _resolved_executable_identity(command: str) -> dict[str, object]:
    candidate = Path(command).expanduser()
    if not candidate.is_file():
        located = shutil.which(command)
        candidate = Path(located) if located else candidate
    records = output_fingerprints([candidate])
    return records[0] if records else {"path": str(candidate), "missing": True}


def _hash_vmd_processing_signature(payload: Mapping[str, object]) -> str:
    signed = dict(payload)
    signed.pop("autogmx_version", None)
    encoded = json.dumps(signed, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _session_signature(
    inputs: Any,
    *,
    gmx: str,
    mode: str,
    viewer_multimer_mode: bool = False,
    multimer_aggregate_fingerprint: str | None = None,
) -> tuple[str, dict[str, object]]:
    if type(viewer_multimer_mode) is not bool:
        raise VmdIntegrationError("VMD 多聚体显示选项必须是布尔值。")
    aggregate_fingerprint = (
        str(multimer_aggregate_fingerprint or "").strip().lower()
    )
    if viewer_multimer_mode and not re.fullmatch(
        r"[0-9a-f]{64}", aggregate_fingerprint
    ):
        raise VmdIntegrationError(
            "VMD 多聚体会话缺少可验证的聚合组指纹。"
        )
    if not viewer_multimer_mode:
        aggregate_fingerprint = ""
    files = [inputs.topology, inputs.trajectory]
    if getattr(inputs, "coordinates", None) is not None:
        files.append(inputs.coordinates)
    payload: dict[str, object] = {
        "schema_version": VMD_SESSION_SCHEMA,
        "autogmx_version": __version__,
        "vmd_processing_revision": VMD_PROCESSING_REVISION,
        "mode": mode,
        "inputs": output_fingerprints([Path(item) for item in files if item is not None]),
        "gromacs": _resolved_executable_identity(gmx),
        "ligand_resnames": sorted(str(item) for item in inputs.ligand_resnames),
        "frame_step": 1,
        "multimer_mode": viewer_multimer_mode,
        # Compatibility alias for callers and manifests written before the
        # analysis-wide multimer setting acquired its canonical field name.
        "viewer_multimer_mode": viewer_multimer_mode,
        "multimer_aggregate_fingerprint": (
            aggregate_fingerprint if viewer_multimer_mode else None
        ),
        "pbc_pipeline": (
            MULTIMER_PBC_PIPELINE
            if mode == "processed" and viewer_multimer_mode
            else MONOMER_PBC_PIPELINE if mode == "processed" else "raw"
        ),
    }
    return _hash_vmd_processing_signature(payload), payload


def _safe_resname(value: str) -> str | None:
    token = str(value).strip()
    return token if re.fullmatch(r"[A-Za-z0-9_.+\-]{1,12}", token) else None


def describe_components(
    structure: Path,
    ligand_resnames: Sequence[str],
) -> dict[str, object]:
    atoms, _box = parse_gro(structure)
    present = list(dict.fromkeys(str(atom["resname"]).upper() for atom in atoms))
    present_set = set(present)
    ligands = [
        token for token in (_safe_resname(item.upper()) for item in ligand_resnames)
        if token and token in present_set
    ]
    ligand_set = set(ligands)
    water = sorted(present_set.intersection(WATERS) - ligand_set)
    ions = sorted(present_set.intersection(IONS) - ligand_set)
    known = set(AMINO_ACIDS) | set(NUCLEIC_ACIDS) | set(water) | set(ions) | set(ligands)
    other = [name for name in present if name not in known and _safe_resname(name)]
    return {
        "atom_count": len(atoms),
        "protein": any(name in AMINO_ACIDS for name in present_set),
        "nucleic": any(name in NUCLEIC_ACIDS for name in present_set),
        "ligand_resnames": ligands,
        "water_resnames": water,
        "ion_resnames": ions,
        "other_resnames": other,
    }


def _tcl_braced(value: str) -> str:
    return "{" + str(value).replace("\\", "\\\\").replace("}", "\\}") + "}"


def render_vmd_tcl(
    components: Mapping[str, object],
    *,
    trajectory_type: str = "xtc",
    replica_boundaries: Mapping[str, object] | None = None,
    frame_step: int = 1,
    show_solvent_and_ions: bool = False,
    multimer_mode: bool = False,
    residue_focus_enabled: bool = False,
) -> str:
    """Render a path-safe VMD session; file paths arrive only through argv."""
    traj_type = trajectory_type.lower().lstrip(".")
    if traj_type not in {"xtc", "trr"}:
        raise VmdIntegrationError(
            f"VMD 原始轨迹仅支持 XTC/TRR；当前为 {trajectory_type}。"
        )
    try:
        step = int(frame_step)
    except (TypeError, ValueError) as exc:
        raise VmdIntegrationError("VMD 加载步长必须为 1–10,000。") from exc
    if step < 1 or step > VMD_VIEW_MAX_STEP:
        raise VmdIntegrationError("VMD 加载步长必须为 1–10,000。")
    if type(show_solvent_and_ions) is not bool:
        raise VmdIntegrationError("VMD 溶剂/离子显示选项必须是布尔值。")
    if type(multimer_mode) is not bool:
        raise VmdIntegrationError("VMD 多聚体显示选项必须是布尔值。")
    if type(residue_focus_enabled) is not bool:
        raise VmdIntegrationError("VMD 残基焦点选项必须是布尔值。")
    solution_visible = 1 if show_solvent_and_ions else 0
    lines = [
        "# AutoGMX reproducible VMD session",
        "if {[llength $argv] < 2} {",
        '    error "AutoGMX VMD session requires structure and trajectory arguments"',
        "}",
        "set autogmx_structure [file normalize [lindex $argv 0]]",
        "set autogmx_trajectory [file normalize [lindex $argv 1]]",
        'mol new $autogmx_structure type gro waitfor all',
        f"mol addfile $autogmx_trajectory type {traj_type} first 0 last -1 step {step} waitfor all",
        "set autogmx_molid [molinfo top]",
        "mol delrep 0 $autogmx_molid",
        "proc autogmx_add_rep {molid selection representation coloring visible {material Opaque}} {",
        "    mol selection $selection",
        "    mol representation {*}$representation",
        "    mol color {*}$coloring",
        "    mol material $material",
        "    mol addrep $molid",
        "    set repid [expr {[molinfo $molid get numreps] - 1}]",
        "    if {!$visible} { mol showrep $molid $repid 0 }",
        "    return $repid",
        "}",
        "set ::autogmx_focus_background_repname {}",
    ]
    if components.get("protein"):
        lines.append(
            "set autogmx_protein_repid [autogmx_add_rep $autogmx_molid {protein} "
            "[list NewCartoon 0.300000 10.000000 4.100000 0] [list Structure] 1"
            "]"
        )
        lines.append(
            "set ::autogmx_focus_background_repname "
            "[mol repname $autogmx_molid $autogmx_protein_repid]"
        )
    if components.get("nucleic"):
        lines.append(
            "autogmx_add_rep $autogmx_molid {nucleic} "
            "[list NewCartoon 0.300000 10.000000 4.100000 0] [list Name] 1"
        )
    ligand_colors = (1, 4, 7, 10, 11, 3, 9, 12)
    for index, name in enumerate(components.get("ligand_resnames") or []):
        selection = _tcl_braced(f"resname {name}")
        color = ligand_colors[index % len(ligand_colors)]
        lines.append(
            f"autogmx_add_rep $autogmx_molid {selection} "
            f"[list Licorice 0.200000 12.000000 12.000000] [list ColorID {color}] 1"
        )
    if components.get("water_resnames"):
        lines.append(
            "autogmx_add_rep $autogmx_molid {water} "
            f"[list Lines 1.000000] [list Name] {solution_visible}"
        )
    ions = " ".join(str(item) for item in components.get("ion_resnames") or [])
    if ions:
        lines.append(
            f"autogmx_add_rep $autogmx_molid {_tcl_braced('resname ' + ions)} "
            f"[list VDW 0.600000 12.000000] [list Name] {solution_visible}"
        )
    other = " ".join(str(item) for item in components.get("other_resnames") or [])
    if other:
        lines.append(
            f"autogmx_add_rep $autogmx_molid {_tcl_braced('resname ' + other)} "
            "[list Licorice 0.150000 10.000000 10.000000] [list ResName] 0"
        )
    if residue_focus_enabled:
        lines.append(render_focus_tcl())
    lines.extend([
        "animate style Loop",
        "animate goto 0",
        "display resetview",
        'if {[molinfo $autogmx_molid get numframes] > 1} { animate forward }',
        'puts "AutoGMX VMD session loaded: [molinfo $autogmx_molid get numframes] frames"',
        f'puts "AutoGMX VMD frame step: {step}"',
        f'puts "AutoGMX VMD solvent/ion visibility: {"on" if show_solvent_and_ions else "off"}"',
        f'puts "AutoGMX VMD multimer display: {"on" if multimer_mode else "off"}"',
        f'puts "AutoGMX VMD residue focus: {"on" if residue_focus_enabled else "off"}"',
        'puts "AutoGMX VMD autoplay: on when multiple frames are loaded"',
        "puts \"Structure: $autogmx_structure\"",
        "puts \"Trajectory: $autogmx_trajectory\"",
    ])
    if replica_boundaries is not None:
        lines.extend([
            'puts "AutoGMX mode: equal-weight independent-replica ensemble"',
            'puts "WARNING: replica boundaries are not continuous dynamics."',
        ])
        for segment in replica_boundaries.get("segments", []):
            if not isinstance(segment, Mapping):
                continue
            lines.append(
                "puts \"Replica %s: combined frames %s-%s; original time %s-%s ps\""
                % (
                    segment.get("replica", "?"),
                    segment.get("start_frame", "?"),
                    segment.get("end_frame", "?"),
                    segment.get("original_start_ps", "?"),
                    segment.get("original_end_ps", "?"),
                )
            )
    lines.append("")
    return "\n".join(lines)


def _valid_cached_session(
    manifest_path: Path,
    signature: str,
    signature_payload: Mapping[str, object],
) -> dict[str, object] | None:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return None
    stored_schema = payload.get("schema_version")
    if (
        stored_schema not in {2, VMD_SESSION_SCHEMA}
        or payload.get("status") != "PASS"
    ):
        return None
    old_payload = payload.get("signature_payload")
    if not isinstance(old_payload, dict):
        return None
    old_comparable = dict(old_payload)
    new_comparable = dict(signature_payload)
    old_version = old_comparable.pop("autogmx_version", None)
    new_version = new_comparable.pop("autogmx_version", None)
    stored_version = payload.get("autogmx_version")
    migrated_from: str | None = None
    migrated_from_revision: int | None = None
    if payload.get("signature") == signature:
        if old_comparable != new_comparable:
            return None
        if stored_version != new_version or old_version != new_version:
            migrated_from = str(stored_version or old_version or "unknown")
    else:
        stored_signature = str(payload.get("signature") or "")
        current_style_signature = _hash_vmd_processing_signature(old_payload)
        legacy_style_signature = hashlib.sha256(
            json.dumps(old_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        if (
            not isinstance(stored_version, str)
            or stored_version not in VMD_LEGACY_CACHE_VERSIONS
            or old_version != stored_version
            or stored_signature not in {current_style_signature, legacy_style_signature}
            or new_comparable.get("multimer_mode") is not False
            or new_comparable.get("viewer_multimer_mode") is not False
            or new_comparable.get("multimer_aggregate_fingerprint") is not None
            or new_comparable.get("vmd_processing_revision") != VMD_PROCESSING_REVISION
        ):
            return None
        old_schema = old_comparable.pop("schema_version", stored_schema)
        old_canonical_mode = old_comparable.pop("multimer_mode", None)
        old_viewer_mode = old_comparable.pop("viewer_multimer_mode", None)
        old_aggregate_fingerprint = old_comparable.pop(
            "multimer_aggregate_fingerprint", None
        )
        old_revision = old_comparable.pop("vmd_processing_revision", 1)
        if (
            old_schema not in {2, VMD_SESSION_SCHEMA}
            or old_canonical_mode not in {None, False}
            or old_viewer_mode not in {None, False}
            or old_aggregate_fingerprint is not None
            or (
                old_canonical_mode is not None
                and old_viewer_mode is not None
                and old_canonical_mode is not old_viewer_mode
            )
            or old_revision != 1
        ):
            return None
        old_comparable["schema_version"] = VMD_SESSION_SCHEMA
        old_comparable["multimer_mode"] = False
        old_comparable["viewer_multimer_mode"] = False
        old_comparable["multimer_aggregate_fingerprint"] = None
        old_comparable["vmd_processing_revision"] = VMD_PROCESSING_REVISION
        if old_comparable != new_comparable:
            return None
        migrated_from = str(stored_version)
        migrated_from_revision = 1
    output_rows = payload.get("output_fingerprints")
    if not isinstance(output_rows, list):
        return None
    paths = [Path(str(item.get("path") or "")) for item in output_rows if isinstance(item, dict)]
    if len(paths) != len(output_rows) or output_fingerprints(paths) != output_rows:
        return None
    if migrated_from is not None:
        payload["cache_migrated_from_version"] = migrated_from
        if migrated_from_revision is not None:
            payload["cache_migrated_from_processing_revision"] = migrated_from_revision
        payload["autogmx_version"] = new_version
        payload["signature"] = signature
        payload["signature_payload"] = dict(signature_payload)
        payload["schema_version"] = VMD_SESSION_SCHEMA
    payload["vmd_processing_revision"] = VMD_PROCESSING_REVISION
    return payload


def _viewer_session_fields(
    resources: Mapping[str, object],
    frame_step: int,
    source: str,
) -> dict[str, object]:
    try:
        step = int(frame_step)
    except (TypeError, ValueError) as exc:
        raise VmdIntegrationError("VMD 加载步长必须为 1–10,000。") from exc
    if step < 1 or step > VMD_VIEW_MAX_STEP:
        raise VmdIntegrationError("VMD 加载步长必须为 1–10,000。")
    source_name = str(source).strip().lower()
    if source_name not in {"auto", "manual"}:
        raise VmdIntegrationError("VMD 加载步长来源必须为 auto 或 manual。")
    frames = int(resources.get("frames") or 0)
    memory = int(resources.get("estimated_vmd_coordinate_memory_bytes") or 0)
    return {
        "viewer_frame_step": step,
        "viewer_frame_step_source": source_name,
        "estimated_vmd_loaded_frames": math.ceil(frames / step) if frames else None,
        "estimated_vmd_loaded_memory_bytes": math.ceil(memory / step) if memory else None,
    }


def _prepare_index_and_coordinates(
    inputs: Any,
    session_dir: Path,
    gmx: str,
    runner: CommandRunner,
    *,
    multimer_required: bool = False,
) -> tuple[Path, Path, dict[str, int | None]]:
    from .standalone import resolve_coordinates, write_augmented_analysis_index

    intermediate = session_dir / "intermediate"
    coordinates = resolve_coordinates(inputs, intermediate, gmx, runner)
    index = intermediate / "viewer_index.ndx"
    groups = write_augmented_analysis_index(
        inputs,
        coordinates,
        index,
        allow_empty_solvent=True,
        multimer_required=multimer_required,
    )
    return coordinates, index, groups


def _validated_vmd_multimer_fingerprint(
    inputs: Any,
    enabled: bool,
) -> str | None:
    """Freeze exact TPR-derived aggregate identity before cache lookup."""

    if not enabled:
        return None
    from .standalone import inspect_tpr_multimer

    contract = inspect_tpr_multimer(
        Path(inputs.topology), tuple(str(name) for name in inputs.ligand_resnames)
    )
    try:
        contract.validate_for_multimer()
    except ValueError as exc:
        detail = f"：{contract.warning}" if contract.warning else ""
        raise VmdIntegrationError(
            f"VMD 无法从 TPR 建立 Multimer_Aggregate：{exc}{detail}"
        ) from exc
    return contract.aggregate_fingerprint


def _verify_vmd_index_aggregate(index: Path, expected_fingerprint: str) -> None:
    """Reject a generated run index whose aggregate differs from its signature."""

    try:
        members = read_index_atom_groups(index)["Multimer_Aggregate"]
        actual = multimer_aggregate_fingerprint(members)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise VmdIntegrationError(
            "VMD 运行索引缺少可验证的 Multimer_Aggregate。"
        ) from exc
    if actual != expected_fingerprint:
        raise VmdIntegrationError(
            "VMD 运行索引的 Multimer_Aggregate 与 TPR 指纹不一致；"
            "已停止且不会回退到单体会话。"
        )


def _disabled_residue_focus_fields() -> dict[str, object]:
    return {
        "viewer_residue_focus_enabled": False,
        "viewer_residue_focus_mode": None,
        "viewer_residue_focus_selected_keys": [],
        "viewer_residue_focus_atom_index_sha256": None,
        "viewer_residue_focus_token": None,
        "viewer_residue_focus_revision": None,
        "viewer_residue_focus_state_path": None,
        "viewer_residue_focus_ack_path": None,
    }


def _prepare_residue_focus_fields(
    session_dir: Path,
    focus: ResidueFocusRequest,
    *,
    atom_count: object,
    reuse_existing_token: bool,
) -> dict[str, object]:
    """Validate atom-order identity and publish display-only focus state."""
    try:
        normalized = normalize_focus_request(focus)
    except FocusStateError as exc:
        raise VmdIntegrationError(f"VMD 残基焦点请求无效：{exc}") from exc
    if type(atom_count) is not int or atom_count < 1:
        raise VmdIntegrationError("VMD 结构没有可验证的 System 原子数。")
    invalid_indices = [
        atom_index
        for group in normalized.groups
        for atom_index in group.atom_indices
        if atom_index >= atom_count
    ]
    if invalid_indices:
        raise VmdIntegrationError(
            "VMD 残基焦点原子索引超出当前 System 原子数；请重新准备会话。"
        )

    metadata: dict[str, object]
    if reuse_existing_token:
        try:
            existing = parse_focus_state(session_dir / "selected_residues.state")
        except FocusStateError:
            existing = None
        if existing is not None:
            try:
                revision = update_focus_state(session_dir, normalized)
            except (FocusStateError, OSError) as exc:
                raise VmdIntegrationError(f"无法更新 VMD 残基焦点状态：{exc}") from exc
            metadata = {
                "focus_mode": normalized.mode,
                "focus_token": existing.token,
                "focus_revision": revision,
                "focus_state_path": str(
                    (session_dir / "selected_residues.state").resolve()
                ),
                "focus_ack_path": str(
                    (session_dir / "selected_residues.ack").resolve()
                ),
            }
        else:
            try:
                metadata = initialize_focus_session(session_dir, normalized)
            except (FocusStateError, OSError) as exc:
                raise VmdIntegrationError(f"无法初始化 VMD 残基焦点状态：{exc}") from exc
    else:
        try:
            metadata = initialize_focus_session(session_dir, normalized)
        except (FocusStateError, OSError) as exc:
            raise VmdIntegrationError(f"无法初始化 VMD 残基焦点状态：{exc}") from exc

    canonical_indices = [
        list(group.atom_indices) for group in normalized.groups
    ]
    atom_index_sha256 = hashlib.sha256(
        json.dumps(canonical_indices, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    return {
        "viewer_residue_focus_enabled": True,
        "viewer_residue_focus_mode": normalized.mode,
        "viewer_residue_focus_selected_keys": [
            group.key for group in normalized.groups
        ],
        "viewer_residue_focus_atom_index_sha256": atom_index_sha256,
        "viewer_residue_focus_token": metadata["focus_token"],
        "viewer_residue_focus_revision": metadata["focus_revision"],
        "viewer_residue_focus_state_path": metadata["focus_state_path"],
        "viewer_residue_focus_ack_path": metadata["focus_ack_path"],
    }


def prepare_vmd_session(
    inputs: Any,
    output_dir: Path,
    *,
    gmx: str,
    runner: CommandRunner,
    installation: VmdInstallation | None = None,
    progress: Callable[[str, int, int], None] | None = None,
    mode: str = "processed",
    enforce_disk_space: bool = True,
    viewer_frame_step: int = 1,
    viewer_frame_step_source: str = "manual",
    viewer_show_solvent_and_ions: bool = False,
    viewer_multimer_mode: bool = False,
    viewer_residue_focus: ResidueFocusRequest | None = None,
    viewer_start_new_focus_controller: bool = False,
    detected_protein_chain_count: int | None = None,
    multimer_detection_source: str = "unavailable",
) -> dict[str, object]:
    """Create or reuse a complete processed/raw VMD session."""
    if inputs.topology is None or inputs.trajectory is None:
        raise VmdIntegrationError("VMD 轨迹观看需要同时提供 TPR 和 XTC/TRR/TNG。")
    if mode not in {"processed", "raw"}:
        raise VmdIntegrationError(f"未知 VMD 会话模式：{mode}")
    if type(viewer_show_solvent_and_ions) is not bool:
        raise VmdIntegrationError("VMD 溶剂/离子显示选项必须是布尔值。")
    if type(viewer_multimer_mode) is not bool:
        raise VmdIntegrationError("VMD 多聚体显示选项必须是布尔值。")
    if type(viewer_start_new_focus_controller) is not bool:
        raise VmdIntegrationError("VMD 新焦点控制器选项必须是布尔值。")
    if detected_protein_chain_count is not None and (
        type(detected_protein_chain_count) is not int
        or detected_protein_chain_count < 0
    ):
        raise VmdIntegrationError("检测到的蛋白链数量必须是非负整数或空值。")
    detection_source = str(multimer_detection_source).strip() or "unavailable"
    if mode == "raw" and viewer_multimer_mode:
        raise VmdIntegrationError("原始 VMD 模式不能执行多聚体聚合或 PBC 修复。")
    if mode == "raw" and viewer_residue_focus is not None:
        raise VmdIntegrationError(
            "原始 VMD 模式无法安全应用链特异的残基焦点；"
            "请使用校正后的完整轨迹会话。"
        )
    aggregate_fingerprint = _validated_vmd_multimer_fingerprint(
        inputs, viewer_multimer_mode
    )
    viewer_fields = _viewer_session_fields(
        {}, viewer_frame_step, viewer_frame_step_source,
    )
    step = int(viewer_fields["viewer_frame_step"])
    trajectory = Path(inputs.trajectory).expanduser().resolve()
    if mode == "raw" and trajectory.suffix.lower() not in {".xtc", ".trr"}:
        raise VmdIntegrationError("VMD 不能直接打开该原始格式；请使用校正后的 XTC 会话。")
    session_dir = Path(output_dir).expanduser().resolve() / VMD_SESSION_DIRNAME
    session_dir.mkdir(parents=True, exist_ok=True)
    manifest_name = "viewer_session.json" if mode == "processed" else "viewer_raw_session.json"
    manifest_path = session_dir / manifest_name
    replica_boundaries_path = trajectory.parent / "replica_boundaries.json"
    replica_boundaries: dict[str, object] | None = None
    if replica_boundaries_path.is_file():
        try:
            candidate = json.loads(replica_boundaries_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            candidate = None
        if isinstance(candidate, dict) and candidate.get("continuous_dynamics") is False:
            replica_boundaries = candidate
    signature, signature_payload = _session_signature(
        inputs,
        gmx=gmx,
        mode=mode,
        viewer_multimer_mode=viewer_multimer_mode,
        multimer_aggregate_fingerprint=aggregate_fingerprint,
    )
    if replica_boundaries is not None:
        signature_payload["replica_boundaries"] = output_fingerprints(
            [replica_boundaries_path]
        )[0]
        signature = _hash_vmd_processing_signature(signature_payload)
    cached = _valid_cached_session(manifest_path, signature, signature_payload)
    if cached is not None:
        result = dict(cached)
        script = Path(str(result.get("script") or "")).expanduser().resolve()
        viewing_trajectory = Path(
            str(result.get("trajectory") or "")
        ).expanduser().resolve()
        components = result.get("components")
        resources = result.get("resources")
        if not script.is_file() or not isinstance(components, Mapping):
            cached = None
        elif not isinstance(resources, Mapping):
            cached = None
    if cached is not None:
        result = dict(cached)
        script = Path(str(result["script"])).expanduser().resolve()
        viewing_trajectory = Path(str(result["trajectory"])).expanduser().resolve()
        resources = result["resources"]
        residue_focus_fields = _disabled_residue_focus_fields()
        if viewer_residue_focus is not None:
            residue_focus_fields = _prepare_residue_focus_fields(
                session_dir,
                viewer_residue_focus,
                atom_count=result["components"].get("atom_count"),
                reuse_existing_token=not viewer_start_new_focus_controller,
            )
        _write_text_atomic(
            script,
            render_vmd_tcl(
                result["components"],
                trajectory_type=viewing_trajectory.suffix,
                replica_boundaries=replica_boundaries,
                frame_step=step,
                show_solvent_and_ions=viewer_show_solvent_and_ions,
                multimer_mode=viewer_multimer_mode,
                residue_focus_enabled=viewer_residue_focus is not None,
            ),
        )
        output_rows = list(result.get("output_fingerprints") or [])
        script_fingerprint = output_fingerprints([script])[0]
        replaced = False
        for index, row in enumerate(output_rows):
            if not isinstance(row, Mapping):
                continue
            if Path(str(row.get("path") or "")).resolve() == script:
                output_rows[index] = script_fingerprint
                replaced = True
                break
        if not replaced:
            output_rows.append(script_fingerprint)
        result["output_fingerprints"] = output_rows
        result.update(
            _viewer_session_fields(
                resources, step, viewer_frame_step_source,
            )
        )
        result["vmd_processing_revision"] = VMD_PROCESSING_REVISION
        result["viewer_show_solvent_and_ions"] = viewer_show_solvent_and_ions
        result["multimer_mode"] = viewer_multimer_mode
        result["viewer_multimer_mode"] = viewer_multimer_mode
        result.update(residue_focus_fields)
        result["detected_protein_chain_count"] = detected_protein_chain_count
        result["multimer_detection_source"] = detection_source
        result["multimer_cluster_group"] = "Multimer_Aggregate" if viewer_multimer_mode else None
        result["multimer_aggregate_fingerprint"] = aggregate_fingerprint
        result["pbc_pipeline"] = signature_payload["pbc_pipeline"]
        result["viewer_autoplay"] = True
        result["reused"] = True
        result["last_reused_utc"] = datetime.now(timezone.utc).isoformat()
        if installation is not None:
            result["vmd"] = installation.as_dict()
        result["manifest"] = str(manifest_path.resolve())
        _write_json_atomic(manifest_path, result)
        if progress:
            progress("复用已验证的 VMD 会话", 5, 5)
        return result

    def emit(message: str, completed: int, total: int = 5) -> None:
        if progress:
            progress(message, completed, total)

    emit("检查完整轨迹资源需求", 0)
    resources = estimate_vmd_session_resources(
        trajectory,
        session_dir,
        structure=getattr(inputs, "coordinates", None),
    )
    if enforce_disk_space and not resources["disk_sufficient"]:
        required = int(resources["estimated_working_disk_bytes"])
        free = int(resources["free_disk_bytes"])
        raise VmdIntegrationError(
            f"完整轨迹准备预计需要约 {required / 1024**3:.2f} GiB 临时空间，"
            f"当前仅剩 {free / 1024**3:.2f} GiB。请更换输出目录或释放磁盘空间。"
        )

    emit("准备结构与 VMD 索引", 1)
    coordinates, index, groups = _prepare_index_and_coordinates(
        inputs, session_dir, gmx, runner,
        multimer_required=viewer_multimer_mode,
    )
    if aggregate_fingerprint is not None:
        _verify_vmd_index_aggregate(index, aggregate_fingerprint)
    if mode == "processed":
        emit("生成不抽帧的 PBC 校正完整轨迹", 2)
        outputs = prepare_full_viewer_trajectory(
            gmx,
            Path(inputs.topology),
            trajectory,
            index,
            session_dir,
            groups,
            runner,
            multimer_mode=viewer_multimer_mode,
        )
        structure = outputs["structure"]
        viewing_trajectory = outputs["fitted"]
        script = session_dir / "autogmx_view.tcl"
        output_paths = [
            outputs[name]
            for name in (
                "whole", "clustered", "pbc_reference", "centered", "nojump", "fitted", "structure",
            )
            if name in outputs
        ]
        output_paths.append(index)
    else:
        emit("导出与原始轨迹匹配的首帧结构", 2)
        structure = session_dir / "viewer_raw_structure.gro"
        system_group = groups.get("System")
        if system_group is None:
            raise VmdIntegrationError("原始轨迹没有可用的 System 索引组。")
        runner.run(
            [
                gmx, "trjconv", "-s", str(inputs.topology), "-f", str(trajectory),
                "-n", str(index), "-o", str(structure), "-dump", "0",
            ],
            cwd=session_dir,
            stdin=f"{system_group}\n",
            required_inputs=[Path(inputs.topology), trajectory, index],
            expected_outputs=[structure],
        )
        viewing_trajectory = trajectory
        script = session_dir / "autogmx_view_raw.tcl"
        output_paths = [structure, index, script]

    emit("生成 VMD 表示法与完整帧会话", 4)
    components = describe_components(structure, inputs.ligand_resnames)
    residue_focus_fields = _disabled_residue_focus_fields()
    if viewer_residue_focus is not None:
        residue_focus_fields = _prepare_residue_focus_fields(
            session_dir,
            viewer_residue_focus,
            atom_count=components.get("atom_count"),
            reuse_existing_token=False,
        )
    _write_text_atomic(
        script,
        render_vmd_tcl(
            components,
            trajectory_type=viewing_trajectory.suffix,
            replica_boundaries=replica_boundaries,
            frame_step=step,
            show_solvent_and_ions=viewer_show_solvent_and_ions,
            multimer_mode=viewer_multimer_mode,
            residue_focus_enabled=viewer_residue_focus is not None,
        ),
    )
    if script not in output_paths:
        output_paths.append(script)
    payload: dict[str, object] = {
        "schema_version": VMD_SESSION_SCHEMA,
        "status": "PASS",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "autogmx_version": __version__,
        "vmd_processing_revision": VMD_PROCESSING_REVISION,
        "mode": mode,
        "signature": signature,
        "signature_payload": signature_payload,
        "structure": str(structure.resolve()),
        "trajectory": str(viewing_trajectory.resolve()),
        "original_trajectory": str(trajectory),
        "script": str(script.resolve()),
        "index": str(index.resolve()),
        "groups": dict(groups),
        "components": components,
        "replica_boundaries": (
            str(replica_boundaries_path.resolve())
            if replica_boundaries is not None else None
        ),
        "continuous_dynamics": replica_boundaries is None,
        "resources": resources,
        **_viewer_session_fields(resources, step, viewer_frame_step_source),
        "viewer_show_solvent_and_ions": viewer_show_solvent_and_ions,
        "multimer_mode": viewer_multimer_mode,
        "viewer_multimer_mode": viewer_multimer_mode,
        **residue_focus_fields,
        "detected_protein_chain_count": detected_protein_chain_count,
        "multimer_detection_source": detection_source,
        "multimer_cluster_group": "Multimer_Aggregate" if viewer_multimer_mode else None,
        "multimer_aggregate_fingerprint": aggregate_fingerprint,
        "pbc_pipeline": signature_payload["pbc_pipeline"],
        "viewer_autoplay": True,
        "vmd": installation.as_dict() if installation is not None else None,
        "output_fingerprints": output_fingerprints(output_paths),
        "reused": False,
        "manifest": str(manifest_path.resolve()),
    }
    _write_json_atomic(manifest_path, payload)
    emit("VMD 会话准备完成", 5)
    return payload


def launch_vmd_session(
    installation: VmdInstallation,
    session: Mapping[str, object],
    *,
    popen: Callable[..., Any] = subprocess.Popen,
) -> dict[str, object]:
    """Launch VMD visibly without a shell while logging its console output."""
    structure = Path(str(session.get("structure") or "")).expanduser().resolve()
    trajectory = Path(str(session.get("trajectory") or "")).expanduser().resolve()
    script = Path(str(session.get("script") or "")).expanduser().resolve()
    return launch_vmd_script(installation, script, (structure, trajectory), popen=popen)


def launch_vmd_script(
    installation: VmdInstallation,
    script: Path,
    arguments: Sequence[Path] = (),
    *,
    ready_marker: str | None = None,
    popen: Callable[..., Any] = subprocess.Popen,
) -> dict[str, object]:
    """Start a local VMD session with an explicit script and optional file arguments."""
    if not installation.validated:
        raise VmdIntegrationError("VMD 尚未通过验证，不能启动。")
    script = script.resolve()
    missing = [str(path) for path in (*arguments, script) if not path.is_file()]
    if missing:
        raise VmdIntegrationError("VMD 会话文件缺失：" + "，".join(missing))
    session_dir = script.parent
    log_path = session_dir / "vmd_launch.log"
    # Preview payloads use fixed ASCII names in the working directory. Some
    # Windows builds corrupt Unicode characters in the -e command-line path.
    command = [str(installation.executable), "-e", str(script) if arguments else script.name]
    if arguments:
        command.extend(("-args", *(str(path) for path in arguments)))
    process_options: dict[str, object] = {
        "cwd": str(session_dir),
        "stdin": subprocess.DEVNULL,
        "shell": False,
    }
    process_options.update(_hidden_subprocess_options())
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(
                f"\n[{datetime.now().astimezone().isoformat()}] "
                f"Launching: {json.dumps(command, ensure_ascii=False)}\n"
            )
            handle.flush()
            offset = os.fstat(handle.fileno()).st_size
            process = popen(
                command,
                stdout=handle,
                stderr=subprocess.STDOUT,
                **process_options,
            )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise VmdIntegrationError(f"VMD 启动失败：{exc}。日志：{log_path}") from exc
    poll = getattr(process, "poll", None)
    if ready_marker:
        deadline = time.monotonic() + 15
        tail = ""
        while time.monotonic() < deadline:
            try:
                with log_path.open("rb") as native_log:
                    native_log.seek(offset)
                    tail = native_log.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            if ready_marker in tail:
                break
            if "AUTOGMX_VMD_PREVIEW_ERROR" in tail or (callable(poll) and poll() is not None):
                raise VmdIntegrationError(f"VMD 未完成载入。日志：{log_path}\n{tail[-1500:]}")
            time.sleep(.1)
        else:
            raise VmdIntegrationError(f"VMD 启动后 15 秒内未确认载入。日志：{log_path}\n{tail[-1500:]}")
    elif callable(poll):
        time.sleep(0.35)
        returncode = poll()
        if returncode not in (None, 0):
            try:
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            except OSError:
                tail = ""
            raise VmdIntegrationError(
                f"VMD 启动后立即退出（退出码 {returncode}）。日志：{log_path}\n{tail}"
            )
    return {
        "pid": int(getattr(process, "pid", 0) or 0),
        "command": command,
        "log": str(log_path),
        "session_dir": str(session_dir),
    }
