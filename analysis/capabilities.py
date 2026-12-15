"""Runtime GROMACS analysis feature probing with a small invalidating cache."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
from pathlib import Path
from typing import Any, Mapping, Sequence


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


def parse_gromacs_version(version_text: str | None) -> tuple[int, int, int] | None:
    """Parse the numeric GROMACS release from a version/help banner."""
    match = re.search(
        r"(?:GROMACS\s+version\s*:\s*|version\s+|^)(\d+)(?:\.(\d+))?(?:\.(\d+))?",
        str(version_text or ""), flags=re.IGNORECASE,
    )
    if not match:
        return None
    return tuple(int(item or 0) for item in match.groups())  # type: ignore[return-value]


def parse_boolean_option_capabilities(
    help_text: str,
    option_names: Sequence[str] = ("fit", "mwa", "pbc", "rmpbc"),
) -> dict[str, dict[str, object]]:
    """Parse GROMACS ``-[no]option`` boolean help declarations.

    GROMACS help normally advertises a toggle as ``-[no]fit`` rather than
    printing the negative spelling ``-nofit``.  The parser returns the
    concrete positive/negative flags, default (when stated), and whether a
    toggle is supported.  It is intentionally conservative: an option is not
    considered supported merely because an unrelated word contains its name.
    """

    text = str(help_text or "")
    result: dict[str, dict[str, object]] = {}
    for raw_name in option_names:
        name = str(raw_name).lstrip("-").lower()
        if not name:
            continue
        pattern = re.compile(
            rf"-\[no\]\s*{re.escape(name)}\b|"
            rf"(?<![A-Za-z0-9_])-{re.escape(name)}\b|"
            rf"(?<![A-Za-z0-9_])-no{re.escape(name)}\b",
            re.IGNORECASE,
        )
        matches = list(pattern.finditer(text))
        if not matches:
            result[name] = {
                "option": name,
                "positive_flag": f"-{name}",
                "negative_flag": f"-no{name}",
                "default": None,
                "toggle_supported": False,
            }
            continue
        default: bool | None = None
        for match in matches:
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            if line_end < 0:
                line_end = len(text)
            line = text[line_start:line_end].casefold()
            # Help formats vary: ``(yes)``, ``default yes`` and ``yes`` after
            # the option are all observed in supported GROMACS releases.
            if re.search(r"(?:default\s*[:=]?\s*|\()yes\b|\byes\s*\)", line):
                default = True
                break
            if re.search(r"(?:default\s*[:=]?\s*|\()no\b|\bno\s*\)", line):
                default = False
                break
        result[name] = {
            "option": name,
            "positive_flag": f"-{name}",
            "negative_flag": f"-no{name}",
            "default": default,
            "toggle_supported": bool(
                re.search(rf"-\[no\]\s*{re.escape(name)}\b", text, re.IGNORECASE)
                or (
                    re.search(rf"(?<![A-Za-z0-9_])-{re.escape(name)}\b", text, re.IGNORECASE)
                    and re.search(rf"(?<![A-Za-z0-9_])-no{re.escape(name)}\b", text, re.IGNORECASE)
                )
            ),
        }
    return result


def hbond_backend_from_capabilities(
    *,
    gromacs_version: str | None,
    hbond_help: str = "",
    legacy_help: str = "",
    hbond_help_ok: bool = False,
    legacy_help_ok: bool = False,
) -> str:
    """Choose H-bond semantics from both release and supported options.

    GROMACS 2020.x exposes a legacy ``gmx hbond`` command while recent
    releases expose selection options on the same spelling.  The separate
    ``hbond-legacy`` subcommand is used only when its help command exists.
    """
    version = parse_gromacs_version(gromacs_version)
    text = str(hbond_help or "").casefold()
    selection_signature = (
        bool(re.search(r"(?m)^\s*-r\s+<selection\b", text))
        and bool(re.search(r"(?m)^\s*-t\s+<selection\b", text))
    )
    if hbond_help_ok and selection_signature and (version is None or version[0] >= 2024):
        return "modern-selection"
    if hbond_help_ok:
        return "legacy-gmx-hbond"
    if legacy_help_ok:
        return "legacy-subcommand"
    return "unavailable"


def gyrate_backend_from_capabilities(
    *,
    gromacs_version: str | None,
    gyrate_help_ok: bool = False,
    legacy_help_ok: bool = False,
    gyrate_help: str = "",
    legacy_help: str = "",
) -> str:
    """Choose the versioned gyrate implementation explicitly."""
    version = parse_gromacs_version(gromacs_version)
    help_text = str(gyrate_help or "").casefold()
    # A successful ``gmx help gyrate`` call alone only proves that a command
    # exists.  Require the I/O signature used by this analysis before calling
    # it a compatible backend; otherwise use an explicitly probed legacy
    # subcommand or fail closed.
    compatible_signature = all(
        re.search(rf"(?:^|\s){re.escape(flag)}(?:\s|$)", help_text)
        for flag in ("-f", "-o")
    )
    modern_selection_signature = bool(
        re.search(r"(?:^|\s)-sel(?:ection)?\b|selection framework|selection syntax", help_text)
    )
    if gyrate_help_ok and compatible_signature:
        if version is not None and version[0] >= 2024 and modern_selection_signature:
            return "modern"
        return "legacy-gyrate"
    legacy_text = str(legacy_help or "").casefold()
    legacy_signature = all(
        re.search(rf"(?:^|\s){re.escape(flag)}(?:\s|$)", legacy_text)
        for flag in ("-f", "-o")
    )
    if legacy_help_ok and legacy_signature:
        return "legacy-subcommand"
    return "unavailable"


def _help_option_line(help_text: str, option: str) -> str:
    # GROMACS can mention a flag in prose before its typed option table.
    # Only take defaults from a declaration, never from parentheses in prose.
    pattern = re.compile(rf"^\s*-(?:\[no\])?{re.escape(option)}\s+(?:<[^>]+>|\()", re.IGNORECASE)
    lines = str(help_text or "").splitlines()
    for index, line in enumerate(lines):
        if not pattern.match(line):
            continue
        declaration = line.strip()
        if option in {"a", "hba"} and index + 1 < len(lines):
            description = lines[index + 1]
            if description.startswith((" ", "\t")) and not description.lstrip().startswith("-"):
                declaration = f"{declaration} {description.strip()}".strip()
        return declaration
    return ""


def _help_default(help_text: str, option: str) -> str | None:
    line = _help_option_line(help_text, option)
    match = re.search(r"\(([^()]+)\)", line)
    return match.group(1).strip() if match else None


def _help_numeric_default(help_text: str, option: str) -> float | None:
    raw = _help_default(help_text, option)
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _help_element_default(help_text: str, option: str) -> list[str] | None:
    raw = _help_default(help_text, option)
    if raw is None:
        return None
    values = [item.strip().upper() for item in re.split(r"[,\s]+", raw) if item.strip()]
    return values or None


def _hbond_angle_convention(help_text: str, option: str) -> str | None:
    line = _help_option_line(help_text, option).casefold()
    compact = re.sub(r"[^a-z]", "", line)
    if "acceptordonorhydrogen" in compact or "adh" in compact:
        return "A-D-H"
    if "hydrogendonoracceptor" in compact or "hda" in compact:
        return "H-D-A"
    return None


def hbond_geometry_from_help(
    *,
    backend: str,
    modern_help: str = "",
    legacy_help: str = "",
) -> dict[str, Any]:
    """Extract the selected GROMACS H-bond backend's actual help defaults."""

    if backend == "modern-selection":
        text = str(modern_help or "")
        angle_option, distance_option = "hba", "hbr"
        merge_option = "m"
        angle = _help_numeric_default(text, angle_option)
        distance = _help_numeric_default(text, distance_option)
        elements_donor = _help_element_default(text, "de")
        elements_acceptor = _help_element_default(text, "ae")
        angle_convention = _hbond_angle_convention(text, angle_option)
        bools = parse_boolean_option_capabilities(text, (merge_option,))
        merge = bools[merge_option].get("default")
        cutoff = _help_numeric_default(text, "cutoff")
        resolved = all(value is not None for value in (
            angle, distance, elements_donor, elements_acceptor,
            angle_convention, merge, cutoff,
        ))
        return {
            "backend": backend,
            "definition_source": "version-specific gmx help defaults",
            "distance_cutoff_nm": distance,
            "neighbor_search_cutoff_nm": cutoff,
            "angle_cutoff_degrees": angle,
            "angle_convention": angle_convention,
            "donor_elements": elements_donor,
            "acceptor_elements": elements_acceptor,
            "merge_duplicate_donor_acceptor_pairs": merge,
            "boolean_options": bools,
            "resolved": bool(resolved),
            "help_options": {
                name: _help_option_line(text, name)
                for name in ("cutoff", "hbr", "hba", "de", "ae", "m")
            },
        }
    if backend in {"legacy-gmx-hbond", "legacy-subcommand"}:
        text = str(legacy_help if backend == "legacy-subcommand" else modern_help or "")
        angle = _help_numeric_default(text, "a")
        distance = _help_numeric_default(text, "r")
        angle_convention = _hbond_angle_convention(text, "a")
        bools = parse_boolean_option_capabilities(text, ("da", "nitacc", "merge"))
        distance_da = bools["da"].get("default")
        nitrogen_acceptor = bools["nitacc"].get("default")
        merge = bools["merge"].get("default")
        resolved = all(value is not None for value in (
            angle, distance, angle_convention, distance_da,
            nitrogen_acceptor, merge,
        ))
        return {
            "backend": backend,
            "definition_source": "version-specific gmx help defaults",
            "distance_cutoff_nm": distance,
            "angle_cutoff_degrees": angle,
            "angle_convention": angle_convention,
            "distance_definition": "donor-acceptor" if distance_da else "hydrogen-acceptor",
            "donor_rule": "topology-bonded-hydrogen donor recognition",
            "nitrogen_acceptors": nitrogen_acceptor,
            "merge_duplicate_donor_acceptor_pairs": merge,
            "boolean_options": bools,
            "resolved": bool(resolved),
            "help_options": {
                name: _help_option_line(text, name)
                for name in ("r", "a", "da", "nitacc", "merge")
            },
        }
    return {
        "backend": str(backend or "unavailable"),
        "definition_source": "backend unavailable",
        "resolved": backend == "unavailable",
    }


def hbond_geometry_command_flags(geometry: Mapping[str, Any]) -> list[str]:
    """Make the parsed backend geometry explicit on the exact command line."""

    if geometry.get("resolved") is not True:
        return []
    backend = str(geometry.get("backend") or "")
    options = dict(geometry.get("help_options") or {})
    bools_raw = geometry.get("boolean_options")
    bools = dict(bools_raw) if isinstance(bools_raw, Mapping) else {}
    if backend == "modern-selection":
        required = ("cutoff", "hbr", "hba", "de", "ae")
        if any(not options.get(name) for name in required):
            return []
        flags = [
            "-cutoff", f"{float(geometry['neighbor_search_cutoff_nm']):g}",
            "-hbr", f"{float(geometry['distance_cutoff_nm']):g}",
            "-hba", f"{float(geometry['angle_cutoff_degrees']):g}",
            "-de", *geometry["donor_elements"],
            "-ae", *geometry["acceptor_elements"],
        ]
        merge_capability = dict(bools.get("m") or {})
        if merge_capability.get("toggle_supported"):
            flags.append(
                str(merge_capability.get("positive_flag") if geometry.get(
                    "merge_duplicate_donor_acceptor_pairs"
                ) else merge_capability.get("negative_flag"))
            )
        return flags
    if backend in {"legacy-gmx-hbond", "legacy-subcommand"}:
        if not options.get("r") or not options.get("a"):
            return []
        flags = [
            "-r", f"{float(geometry['distance_cutoff_nm']):g}",
            "-a", f"{float(geometry['angle_cutoff_degrees']):g}",
        ]
        for name, enabled in (
            ("da", geometry.get("distance_definition") == "donor-acceptor"),
            ("nitacc", geometry.get("nitrogen_acceptors")),
            ("merge", geometry.get("merge_duplicate_donor_acceptor_pairs")),
        ):
            capability = dict(bools.get(name) or {})
            if capability.get("toggle_supported"):
                flags.append(str(
                    capability.get("positive_flag") if enabled
                    else capability.get("negative_flag")
                ))
        return flags
    return []


def scientific_backend_fingerprint(
    capability_record: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return only backend/version facts that can change scientific semantics.

    Resource counts, device identity, paths, host names, and scheduler fields
    are deliberately excluded. A missing version/backend definition is marked
    unresolved so callers can fail closed before adopting cached results.
    """

    record = dict(capability_record or {})
    raw_features = record.get("features")
    features = dict(raw_features) if isinstance(raw_features, Mapping) else {}
    raw_help = record.get("help_commands")
    help_commands = dict(raw_help) if isinstance(raw_help, Mapping) else {}
    version = str(record.get("gromacs_version") or features.get("gromacs_version") or "")
    parsed_version = parse_gromacs_version(version)
    version_family = (
        f"{parsed_version[0]}.{parsed_version[1]}"
        if parsed_version is not None else None
    )

    hbond_backend = str(features.get("hbond_backend") or "")
    hbond_geometry_raw = features.get("hbond_geometry")
    hbond_geometry = (
        dict(hbond_geometry_raw)
        if isinstance(hbond_geometry_raw, Mapping) else None
    )
    hbond_legacy_geometry_raw = features.get("hbond_legacy_geometry")
    hbond_legacy_geometry = (
        dict(hbond_legacy_geometry_raw)
        if isinstance(hbond_legacy_geometry_raw, Mapping) else None
    )
    gyrate_backend = str(features.get("gyrate_backend") or "")
    if help_commands.get("dssp"):
        dssp_backend = "gmx dssp"
    elif help_commands.get("do_dssp"):
        dssp_backend = "gmx do_dssp"
    elif "dssp" in help_commands and "do_dssp" in help_commands:
        dssp_backend = "unavailable"
    else:
        dssp_backend = ""

    covar_help_ok = help_commands.get("covar")
    anaeig_help_ok = help_commands.get("anaeig")
    covar_boolean_raw = features.get("covar_boolean_options")
    covar_boolean = (
        dict(covar_boolean_raw)
        if isinstance(covar_boolean_raw, Mapping) else None
    )
    anaeig_boolean_raw = features.get("anaeig_boolean_options")
    anaeig_boolean = (
        dict(anaeig_boolean_raw)
        if isinstance(anaeig_boolean_raw, Mapping) else None
    )
    pbc_flags_raw = features.get("pbc_disable_flags")
    pbc_flags = (
        {str(key): str(value) for key, value in pbc_flags_raw.items() if value}
        if isinstance(pbc_flags_raw, Mapping) else None
    )

    resolved = bool(
        record.get("version_command_ok") is True
        and parsed_version is not None
        and hbond_backend
        and (
            hbond_backend == "unavailable"
            or (
                hbond_geometry is not None
                and hbond_geometry.get("resolved") is True
            )
        )
        and gyrate_backend
        and dssp_backend
        and isinstance(covar_help_ok, bool)
        and isinstance(anaeig_help_ok, bool)
        and (covar_help_ok is False or covar_boolean is not None)
        and (anaeig_help_ok is False or anaeig_boolean is not None)
        and pbc_flags is not None
    )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "resolved": resolved,
        "gromacs_version": version or None,
        "gromacs_version_family": version_family,
        "hbond_backend": hbond_backend or None,
        "hbond_geometry": hbond_geometry,
        "hbond_legacy_geometry": hbond_legacy_geometry,
        "gyrate_backend": gyrate_backend or None,
        "dssp_backend": dssp_backend or None,
        "covar_fit_flag": list(features.get("pca_fit_flag") or ()),
        "covar_boolean_options": covar_boolean,
        "covar_pbc_disable_flag": pbc_flags.get("covar") if pbc_flags else None,
        "anaeig_projection_semantics_id": (
            "gmx-anaeig-fit-to-eigenvector-or-structure-v1"
            if anaeig_help_ok else None
        ),
        "anaeig_boolean_options": anaeig_boolean,
        "pbc_disable_flags": pbc_flags,
        "sasa_scientific_defaults": features.get("sasa_scientific_defaults"),
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")
    payload["fingerprint_digest"] = hashlib.sha256(encoded).hexdigest()
    return payload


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
    validate_output = getattr(runner, "validate_native_output", None)
    register_input = getattr(runner, "register_native_input", None)
    if callable(validate_output):
        cache_path = validate_output(cache_path)
    work = Path(cwd or cache_path.parent)
    work.mkdir(parents=True, exist_ok=True)
    ok_version, raw_version = _call_help(runner, [gmx, "--version"], work)
    identity = _executable_identity(gmx)
    identity["version_sha256"] = hashlib.sha256(
        raw_version.encode("utf-8", errors="replace")
    ).hexdigest()

    try:
        cached_bytes = cache_path.read_bytes()
        cached = json.loads(cached_bytes.decode("utf-8"))
    except (OSError, ValueError, TypeError):
        cached = {}
    if (
        ok_version
        and isinstance(cached, Mapping)
        and cached.get("schema_version") == 5
        and cached.get("identity") == identity
        and isinstance(cached.get("features"), Mapping)
    ):
        result = dict(cached)
        result["cache_hit"] = True
        if callable(register_input):
            register_input(cache_path, role="runtime_capabilities",
                           expected_sha256=hashlib.sha256(cached_bytes).hexdigest())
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
    boolean_options: dict[str, dict[str, dict[str, object]]] = {}
    for subcommand in subcommands:
        if not help_ok[subcommand]:
            continue
        boolean_options[subcommand] = parse_boolean_option_capabilities(
            help_text[subcommand], ("fit", "mwa", "pbc", "rmpbc")
        )
        text = help_text[subcommand].casefold()
        if "rmpbc" in text:
            pbc_disable_flags[subcommand] = "-normpbc"
        elif re.search(r"(?:\[no\]pbc|\bnopbc\b)", text):
            pbc_disable_flags[subcommand] = "-nopbc"
    version_match = re.search(
        r"GROMACS\s+version\s*:\s*([^\s]+)",
        raw_version,
        flags=re.IGNORECASE,
    )
    gromacs_version = version_match.group(1) if version_match else None
    hbond_backend = hbond_backend_from_capabilities(
        gromacs_version=gromacs_version,
        hbond_help=help_text.get("hbond", ""),
        legacy_help=help_text.get("hbond-legacy", ""),
        hbond_help_ok=help_ok.get("hbond", False),
        legacy_help_ok=help_ok.get("hbond-legacy", False),
    )
    hbond_geometry = hbond_geometry_from_help(
        backend=hbond_backend,
        modern_help=help_text.get("hbond", ""),
        legacy_help=help_text.get("hbond-legacy", ""),
    )
    hbond_legacy_geometry = hbond_geometry_from_help(
        backend="legacy-subcommand",
        legacy_help=help_text.get("hbond-legacy", ""),
    ) if help_ok.get("hbond-legacy") else {
        "backend": "unavailable",
        "definition_source": "legacy command help unavailable",
        "resolved": False,
    }
    gyrate_backend = gyrate_backend_from_capabilities(
        gromacs_version=gromacs_version,
        gyrate_help_ok=help_ok.get("gyrate", False),
        legacy_help_ok=help_ok.get("gyrate-legacy", False),
        gyrate_help=help_text.get("gyrate", ""),
        legacy_help=help_text.get("gyrate-legacy", ""),
    )
    covar_help = help_text.get("covar", "").casefold()
    covar_boolean = parse_boolean_option_capabilities(help_text.get("covar", ""))
    if bool(covar_boolean.get("fit", {}).get("toggle_supported")):
        pca_fit_flag: list[str] = ["-nofit"]
    elif re.search(r"-fit[^\n]*\bnone\b", covar_help):
        pca_fit_flag = ["-fit", "none"]
    else:
        pca_fit_flag = []
    # Projection fitting is anaeig's own analysis semantic.  It must not
    # inherit a covariance ``-nofit`` flag merely because covar supports one.
    anaeig_fit_flag: list[str] = []
    anaeig_boolean = parse_boolean_option_capabilities(
        help_text.get("anaeig", ""), ("fit", "pbc", "rmpbc")
    )
    features = {
        "gromacs_version": gromacs_version,
        "dssp_command": ok_version and help_ok["dssp"],
        "do_dssp_command": ok_version and help_ok["do_dssp"],
        "hbond_selection_command": hbond_backend == "modern-selection",
        "hbond_backend": hbond_backend,
        "hbond_geometry": hbond_geometry,
        "hbond_legacy_geometry": hbond_legacy_geometry,
        "hbond_legacy_available": ok_version and help_ok["hbond-legacy"],
        "gyrate_backend": gyrate_backend,
        "gyrate_command": (
            "gyrate-legacy" if gyrate_backend == "legacy-subcommand" else "gyrate"
        ),
        "pca_fit_flag": pca_fit_flag,
        "anaeig_fit_flag": anaeig_fit_flag,
        "covar_boolean_options": covar_boolean,
        "anaeig_boolean_options": anaeig_boolean,
        "boolean_option_parser": "-[no]option-aware",
        "pca_mass_weighting": False,
        "distance_selection_file": ok_version and help_ok["distance"] and "-sf" in distance_help,
        "distance_all_output": ok_version and help_ok["distance"] and "-oall" in distance_help,
        "distance_average_output": ok_version and help_ok["distance"] and "-oav" in distance_help,
        "mindist_multiple_groups": ok_version and help_ok["mindist"] and "-ng" in mindist_help,
        "mindist_distance_output": ok_version and help_ok["mindist"] and "-od" in mindist_help,
        "mindist_contact_output": ok_version and help_ok["mindist"] and "-on" in mindist_help,
        "hbond_legacy_nomerge": ok_version and help_ok["hbond-legacy"] and "-nomerge" in legacy_help,
        "hbond_legacy_nthreads": ok_version and help_ok["hbond-legacy"] and "-nthreads" in legacy_help,
        "pbc_disable_flags": pbc_disable_flags,
        "boolean_options": boolean_options,
    }
    payload = {
        "schema_version": 5,
        "identity": identity,
        "gromacs_version": gromacs_version,
        "version_command_ok": ok_version,
        "features": features,
        "help_commands": help_ok,
        "cache_hit": False,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
    if callable(validate_output):
        validate_output(temporary)
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    temporary.write_text(text, encoding="utf-8")
    if callable(validate_output):
        validate_output(cache_path)
    os.replace(temporary, cache_path)
    if callable(register_input):
        register_input(cache_path, role="runtime_capabilities",
                       expected_sha256=hashlib.sha256(text.replace("\n", os.linesep).encode("utf-8")).hexdigest())
    return payload
