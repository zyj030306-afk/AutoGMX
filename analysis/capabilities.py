"""Runtime GROMACS analysis feature probing with a small invalidating cache."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Mapping


def _executable_identity(gmx: str) -> dict[str, Any]:
    resolved = shutil.which(gmx) if Path(gmx).parent == Path(".") else gmx
    path = Path(resolved or gmx).expanduser()
    identity: dict[str, Any] = {"command": gmx, "resolved": str(resolved or gmx)}
    try:
        stat = path.stat()
    except OSError:
        return identity
    identity.update({"size": stat.st_size, "mtime_ns": stat.st_mtime_ns})
    return identity


def _call_help(runner: Any, command: list[str], cwd: Path) -> tuple[bool, str]:
    result = runner.run(
        command,
        cwd=cwd,
        required_inputs=[],
        expected_outputs=[],
        allow_failure=True,
    )
    text = f"{getattr(result, 'stdout', '')}\n{getattr(result, 'stderr', '')}"
    return int(getattr(result, "returncode", 1)) == 0, text


def probe_analysis_features(
    gmx: str,
    runner: Any,
    cache_path: Path,
    *,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Probe exact CLI features used by the optimized analysis workflow.

    The GROMACS version command is intentionally checked on every application
    run.  The more expensive help calls are reused only when both version text
    and executable file identity still match.
    """
    work = Path(cwd or cache_path.parent)
    work.mkdir(parents=True, exist_ok=True)
    ok_version, raw_version = _call_help(runner, [gmx, "--version"], work)
    identity = _executable_identity(gmx)
    identity["version_sha256"] = hashlib.sha256(
        raw_version.encode("utf-8", errors="replace")
    ).hexdigest()

    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        cached = {}
    if (
        ok_version
        and isinstance(cached, Mapping)
        and cached.get("schema_version") == 2
        and cached.get("identity") == identity
        and isinstance(cached.get("features"), Mapping)
    ):
        result = dict(cached)
        result["cache_hit"] = True
        return result

    help_text: dict[str, str] = {}
    help_ok: dict[str, bool] = {}
    help_command = "help"
    # Query the installed executable instead of assuming that every GROMACS
    # release exposes the same trajectory/PBC switches.  In particular, the
    # selection API uses ``-normpbc`` while classic tools use ``-nopbc`` and a
    # few tools expose neither.  These calls are cached per executable build.
    subcommands = (
        "distance", "mindist", "hbond", "hbond-legacy", "dssp",
        "do_dssp", "rms", "rmsf", "gyrate", "gyrate-legacy", "sasa",
        "covar", "anaeig", "cluster", "mdmat",
    )
    for subcommand in subcommands:
        okay, text = _call_help(runner, [gmx, help_command, subcommand], work)
        help_ok[subcommand] = okay
        help_text[subcommand] = text

    distance_help = help_text["distance"]
    mindist_help = help_text["mindist"]
    legacy_help = help_text["hbond-legacy"]
    pbc_disable_flags: dict[str, str] = {}
    for subcommand in subcommands:
        if not help_ok[subcommand]:
            continue
        text = help_text[subcommand].casefold()
        if "rmpbc" in text:
            pbc_disable_flags[subcommand] = "-normpbc"
        elif re.search(r"(?:\[no\]pbc|\bnopbc\b)", text):
            pbc_disable_flags[subcommand] = "-nopbc"
    features = {
        "dssp_command": ok_version and help_ok["dssp"],
        "do_dssp_command": ok_version and help_ok["do_dssp"],
        "hbond_selection_command": ok_version and help_ok["hbond"],
        "distance_selection_file": ok_version and help_ok["distance"] and "-sf" in distance_help,
        "distance_all_output": ok_version and help_ok["distance"] and "-oall" in distance_help,
        "mindist_multiple_groups": ok_version and help_ok["mindist"] and "-ng" in mindist_help,
        "mindist_distance_output": ok_version and help_ok["mindist"] and "-od" in mindist_help,
        "mindist_contact_output": ok_version and help_ok["mindist"] and "-on" in mindist_help,
        "hbond_legacy_nomerge": ok_version and help_ok["hbond-legacy"] and "-nomerge" in legacy_help,
        "hbond_legacy_nthreads": ok_version and help_ok["hbond-legacy"] and "-nthreads" in legacy_help,
        "pbc_disable_flags": pbc_disable_flags,
    }
    version_match = re.search(
        r"GROMACS\s+version\s*:\s*([^\s]+)",
        raw_version,
        flags=re.IGNORECASE,
    )
    payload = {
        "schema_version": 2,
        "identity": identity,
        "gromacs_version": version_match.group(1) if version_match else None,
        "version_command_ok": ok_version,
        "features": features,
        "help_commands": help_ok,
        "cache_hit": False,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, cache_path)
    return payload
