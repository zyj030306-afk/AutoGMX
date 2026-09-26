"""Thin Linux/HPC execution-bundle export service.

The exporter deliberately owns handoff packaging only.  It does not contain
the AutoGMX workflow, scheduler state machine, or checkpoint implementation;
the generated launcher delegates those operations to the target installation.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import platform
import re
import shutil
import shlex
import stat
import tarfile
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping, MutableMapping, Sequence

from version import __version__ as BUNDLE_VERSION

from .execution import ExecutionPlan, JobSpec, ResourceRequest, SchedulerRequest
from .resources import locate_resource

try:
    import yaml
except ImportError:  # pragma: no cover - normal AutoGMX installs include PyYAML
    yaml = None

BUNDLE_SCHEMA_VERSION = 1
_WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")
_UNC = re.compile(r"^(?:\\\\|//)")
_SECRET_KEYS = {
    "password", "passwd", "ssh_password", "private_key", "token", "cookie",
    "api_key", "apikey", "secret", "access_token", "refresh_token",
}
_SCIENTIFIC_PROFILE_KEYS = {
    "forcefield", "force_field", "protein_forcefield", "ligand_forcefield",
    "ligand", "ligands", "heme", "p450", "oxidation_state", "spin_state",
    "multiplicity", "coordination", "coordination_number", "axial_ligand",
    "axial_ligands", "pH", "ph", "salt", "buffer", "box", "simulation",
    "equilibration", "production", "replicates", "qm", "qmmm", "charge",
    "water_model", "topology", "molecular_ion", "solvent", "components",
}
_PATH_KEYS = {
    "input_structure", "itp", "gro", "prm", "top", "sdf", "mol2", "pdb",
    "ndx", "mdp", "cpt", "tpr", "xtc", "trr", "edr", "log", "mcpb_bundle",
    "imported_topology", "imported_coordinates", "cp2k_input", "template_directory",
    "parameter_folder", "parameter_directory", "forcefield_directory",
    "custom_forcefield", "index_file", "structure_file", "coordinates_file",
    "topology_file", "parameter_file", "parameter_files", "input_file",
}
_NONPORTABLE_EXECUTION_PATH_KEYS = {"qm_executable", "executable", "python", "root"}
_OUTPUT_KEYS = {"output_directory", "parameterization_output_directory"}
_SCIENTIFIC_TOP_LEVEL = {
    "components", "environment", "forcefield", "ligand", "ligands", "heme",
    "p450", "ligand_identification", "qm", "box", "simulation", "equilibration",
    "analysis", "free_energy", "workflow",
}
_MAX_SNAPSHOT_BYTES = 1024 * 1024
_MAX_JSON_DEPTH = 16
_MAX_JSON_ITEMS = 512
_MAX_JSON_STRING = 32768
_SECRET_NAME_RE = re.compile(
    r"(?:password|passwd|token|secret|cookie|apikey|accesskey|privatekey|authorization|credential|connectionstring)",
    re.IGNORECASE,
)
_SECRET_VALUE_RE = re.compile(
    r"(?:\b(?:Bearer|Basic)\s+[A-Za-z0-9+/_.=-]+|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@|"
    r"(?:password|passwd|pwd|token|secret|api[-_]?key|client[-_]?secret|authorization|"
    r"private[-_]?key|credentials?|cookies?|session(?:id|cookie)?|connection[-_]?string)\s*[:=]|"
    r"(?:jdbc:|odbc:|driver=|server=)[^\r\n]*(?:pwd|password|user\s*id|uid|credentials?)\s*=|"
    r"--(?:password|passwd|token|secret|api[-_]?key)(?:=|\s+))",
    re.IGNORECASE,
)
_LEGACY_BOOTSTRAP_FIELDS = {
    "modules": "module",
    "bootstrap_commands": "command",
    "environment_scripts": "environment_script",
}
_BOOTSTRAP_STEP_TYPES = {
    "module_init", "module", "command", "environment_script", "activation",
}
_BOOTSTRAP_PACKAGE_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:"
    r"(?:python(?:\d+(?:\.\d+)*)?|py)\s+(?:-[A-Za-z]*\s+)*-m\s+pip|"
    r"pip\d*|conda|mamba|micromamba|apt(?:-get)?|dnf|yum|zypper|brew|"
    r"uv\s+pip|poetry|npm|pnpm|yarn|gem|cargo"
    r")(?:\s+--?[A-Za-z0-9_-]+)*\s+"
    r"(?:install|uninstall|remove|create|update|upgrade|add)\b",
    re.IGNORECASE,
)
_BOOTSTRAP_INDIRECTION_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:eval|exec|source|bash|sh|zsh|fish|command|env)(?=\s|$)",
    re.IGNORECASE,
)
_BOOTSTRAP_LD_LIBRARY_PATH_RE = re.compile(r"(?:^|[^A-Za-z0-9_])LD_LIBRARY_PATH(?:\s*=|\b)")
_BOOTSTRAP_SHELL_CONTROL_RE = re.compile(r"(?:&&|\|\||[;|`<>]|\$\()")
_BOOTSTRAP_EXPORT_RE = re.compile(
    r"(?:export\s+)?(?:PATH|CPATH|LIBRARY_PATH|PKG_CONFIG_PATH|"
    r"OMP_NUM_THREADS|MKL_NUM_THREADS|OPENBLAS_NUM_THREADS)="
    r"[A-Za-z0-9_./:$+{}@%,-]+"
)
_BOOTSTRAP_UMASK_RE = re.compile(r"umask\s+[0-7]{3,4}")
_BOOTSTRAP_ACTIVATION_RE = re.compile(
    r"(?:conda|mamba|micromamba)\s+activate\s+[A-Za-z0-9_.+/@:-]+"
)
_REQUIRED_BUNDLE_TEMPLATES = (
    "bundle_runner.py", "bundle_verify.py", "server_bootstrap.sh",
    "run.sh", "status.sh", "resume.sh", "cancel.sh", "README.txt",
)


class BundleError(RuntimeError):
    """A fail-closed export or bundle validation error."""


class BundleBlocked(BundleError):
    """An export was refused because a required safety/science gate failed."""


@dataclass(frozen=True)
class Diagnostic:
    code: str
    severity: str
    message: str
    detail: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class CollectedInput:
    field: str
    source: Path
    bundle_path: str
    kind: str
    size: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "source_name": self.source.name,
            "bundle_path": self.bundle_path,
            "kind": self.kind,
            "size": self.size,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class CollectedInputs:
    files: tuple[CollectedInput, ...]
    path_rewrites: Mapping[str, str]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExportResult:
    archive_path: Path
    bundle_id: str
    files_collected: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]
    scientific_projection_digest: str
    portability_status: str
    server_validation_pending: bool
    required_capabilities: tuple[str, ...]
    manifest: Mapping[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "archive_path": str(self.archive_path),
            "bundle_id": self.bundle_id,
            "files_collected": list(self.files_collected),
            "warnings": list(self.warnings),
            "scientific_projection_digest": self.scientific_projection_digest,
            "portability_status": self.portability_status,
            "server_validation_pending": self.server_validation_pending,
            "required_capabilities": list(self.required_capabilities),
            "manifest": dict(self.manifest),
        }


def default_server_profile() -> dict[str, Any]:
    """Return a safe execution-only profile with no site-specific defaults."""

    return {
        "schema_version": 2,
        "scheduler": "auto",
        # Pre-Python bootstrap is one ordered source.  The legacy top-level
        # keys are accepted when loading old profiles and migrated by
        # ``_profile_for_export``; newly generated profiles do not duplicate
        # those commands in two locations.
        "bootstrap": {
            "steps": [],
        },
        "python": {"executable": "auto"},
        "autogmx": {"root": "auto"},
        "gromacs": {"executable": "auto"},
        "resources": {
            "partition": "",
            "queue": "",
            "account": "",
            "qos": "",
            "constraint": "",
            "reservation": "",
            "nodes": 1,
            "mpi_ranks": 1,
            "openmp_threads": 1,
            "gpu_count": 0,
            "gpu_resource_style": "gres",
            "memory": "",
            "walltime": "",
        },
    }


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value


def _digest_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        _jsonable(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return _digest_bytes(encoded)


def _key_name(key: object) -> str:
    return str(key).strip().lower().replace("-", "_")


def _secret_find(value: Any, path: tuple[str, ...] = ()) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            normalized = _key_name(key)
            if normalized in _SECRET_KEYS and item not in (None, "", [], {}):
                found.append(".".join((*path, str(key))))
            found.extend(_secret_find(item, (*path, str(key))))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(_secret_find(item, (*path, str(index))))
    return found


def _bootstrap_validation(profile: Mapping[str, Any]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    schema = profile.get("schema_version", 1)
    present_legacy = [key for key in _LEGACY_BOOTSTRAP_FIELDS if key in profile]
    bootstrap = profile.get("bootstrap")

    if schema == 2 and present_legacy:
        diagnostics.append(Diagnostic(
            "BOOTSTRAP_LEGACY_V2", "BLOCK",
            "schema v2 profiles must not contain top-level bootstrap fields: "
            + ", ".join(present_legacy),
        ))
    if bootstrap is not None and present_legacy:
        diagnostics.append(Diagnostic(
            "BOOTSTRAP_CONFLICT", "BLOCK",
            "canonical bootstrap and legacy top-level bootstrap fields cannot coexist",
        ))

    if bootstrap is None:
        if schema == 1:
            for key in present_legacy:
                values = profile.get(key)
                if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
                    diagnostics.append(Diagnostic(
                        "BOOTSTRAP_FORMAT", "BLOCK", f"legacy {key} must be an ordered string list",
                    ))
                elif any(not item.strip() or _has_shell_control(item) for item in values):
                    diagnostics.append(Diagnostic(
                        "BOOTSTRAP_CONTROL_CHARACTER", "BLOCK", f"legacy {key} contains an empty/control value",
                    ))
                if isinstance(values, list):
                    for index, value in enumerate(values):
                        if not isinstance(value, str):
                            continue
                        diagnostics.extend(_unsafe_bootstrap_value_diagnostics(
                            kind=_LEGACY_BOOTSTRAP_FIELDS[key],
                            value=value,
                            location=f"legacy {key}[{index}]",
                        ))
            legacy_seen: set[tuple[str, str]] = set()
            for key, values in profile.items():
                kind = _LEGACY_BOOTSTRAP_FIELDS.get(str(key))
                if kind is None or not isinstance(values, list):
                    continue
                for value in values:
                    if not isinstance(value, str):
                        continue
                    identity = (kind, value)
                    if identity in legacy_seen:
                        diagnostics.append(Diagnostic(
                            "BOOTSTRAP_DUPLICATE", "BLOCK",
                            f"legacy {key} duplicates an earlier {kind} step",
                        ))
                    legacy_seen.add(identity)
        return diagnostics

    if not isinstance(bootstrap, Mapping):
        diagnostics.append(Diagnostic("BOOTSTRAP_FORMAT", "BLOCK", "bootstrap must be a mapping"))
        return diagnostics
    unexpected = set(bootstrap) - {"steps"}
    if unexpected:
        diagnostics.append(Diagnostic(
            "BOOTSTRAP_FORMAT", "BLOCK",
            "bootstrap has unsupported fields (use one ordered steps list): " + ", ".join(sorted(map(str, unexpected))),
        ))
    steps = bootstrap.get("steps", [])
    if not isinstance(steps, list):
        diagnostics.append(Diagnostic("BOOTSTRAP_FORMAT", "BLOCK", "bootstrap.steps must be an ordered list"))
        return diagnostics
    seen: set[tuple[str, str]] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping) or set(step) != {"type", "value"}:
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_FORMAT", "BLOCK",
                f"bootstrap.steps[{index}] must contain exactly type and value",
            ))
            continue
        kind, value = step.get("type"), step.get("value")
        if kind not in _BOOTSTRAP_STEP_TYPES or not isinstance(value, str) or not value.strip():
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_FORMAT", "BLOCK",
                f"bootstrap.steps[{index}] has an invalid type or empty non-string value",
            ))
            continue
        if _has_shell_control(value):
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_CONTROL_CHARACTER", "BLOCK",
                f"bootstrap.steps[{index}] contains a control character",
            ))
        diagnostics.extend(_unsafe_bootstrap_value_diagnostics(
            kind=str(kind), value=value, location=f"bootstrap.steps[{index}]",
        ))
        identity = (str(kind), value)
        if identity in seen:
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_DUPLICATE", "BLOCK",
                f"bootstrap.steps[{index}] duplicates an earlier {kind} step",
            ))
        seen.add(identity)
    return diagnostics


def _has_shell_control(value: str) -> bool:
    """Reject line/control injection while retaining ordinary Unicode text."""

    return any(ord(character) < 32 or ord(character) == 127 for character in value)


def _unsafe_bootstrap_value_diagnostics(
    *, kind: str, value: str, location: str,
) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    stripped = value.lstrip()
    if kind in {"module", "module_init", "environment_script"} and stripped.startswith("-"):
        diagnostics.append(Diagnostic(
            "BOOTSTRAP_UNSAFE_VALUE", "BLOCK",
            f"{location} {kind} value must not begin with an option marker",
        ))
    if kind in {"command", "activation"}:
        if _BOOTSTRAP_PACKAGE_RE.search(stripped):
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_INSTALL_FORBIDDEN", "BLOCK",
                f"{location} must not install, remove, or update packages",
            ))
        if _BOOTSTRAP_INDIRECTION_RE.search(stripped):
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_INDIRECTION_FORBIDDEN", "BLOCK",
                f"{location} must not use shell/source/exec indirection",
            ))
        if _BOOTSTRAP_LD_LIBRARY_PATH_RE.search(stripped):
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_LD_LIBRARY_PATH_FORBIDDEN", "BLOCK",
                f"{location} must not modify LD_LIBRARY_PATH",
            ))
        if _BOOTSTRAP_SHELL_CONTROL_RE.search(stripped):
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_SHELL_CONTROL_FORBIDDEN", "BLOCK",
                f"{location} must not use shell separators, redirection, or substitution",
            ))
        supported = (
            bool(_BOOTSTRAP_EXPORT_RE.fullmatch(stripped) or _BOOTSTRAP_UMASK_RE.fullmatch(stripped))
            if kind == "command"
            else bool(_BOOTSTRAP_ACTIVATION_RE.fullmatch(stripped))
        )
        if not supported:
            diagnostics.append(Diagnostic(
                "BOOTSTRAP_COMMAND_UNSUPPORTED", "BLOCK",
                f"{location} is outside the conservative supported {kind} grammar",
            ))
    return diagnostics


def validate_server_profile(profile: Mapping[str, Any]) -> list[Diagnostic]:
    """Validate execution-only profile semantics without probing the host."""

    diagnostics: list[Diagnostic] = []
    if not isinstance(profile, Mapping):
        return [Diagnostic("SERVER_PROFILE_MAPPING", "BLOCK", "server_profile must be a mapping")]
    schema = profile.get("schema_version", 1)
    if schema not in {1, 2}:
        diagnostics.append(Diagnostic("SERVER_PROFILE_SCHEMA", "BLOCK", "unsupported server_profile schema_version"))
    for path in _secret_find(profile):
        diagnostics.append(Diagnostic("SERVER_PROFILE_SECRET", "BLOCK", f"secret-like field is not allowed: {path}"))

    def walk(value: Any, path: tuple[str, ...] = ()) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                normalized = _key_name(key)
                if normalized in {_key_name(k) for k in _SCIENTIFIC_PROFILE_KEYS}:
                    diagnostics.append(Diagnostic(
                        "SERVER_PROFILE_SCIENCE_OVERRIDE", "BLOCK",
                        f"server_profile cannot contain scientific field: {'.'.join((*path, str(key)))}",
                    ))
                walk(item, (*path, str(key)))
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                walk(item, (*path, str(index)))

    walk(profile)
    scheduler = str(profile.get("scheduler", "auto")).strip().lower()
    if scheduler not in {"auto", "slurm", "local"}:
        diagnostics.append(Diagnostic("SCHEDULER_UNSUPPORTED", "BLOCK", f"unsupported scheduler: {scheduler}"))
    diagnostics.extend(_bootstrap_validation(profile))
    resources = profile.get("resources", {})
    if not isinstance(resources, Mapping):
        diagnostics.append(Diagnostic("RESOURCES_FORMAT", "BLOCK", "resources must be a mapping"))
    else:
        for key in ("nodes", "mpi_ranks", "openmp_threads", "gpu_count"):
            if key in resources:
                try:
                    if int(resources[key]) < 0 or (key != "gpu_count" and int(resources[key]) < 1):
                        raise ValueError
                except (TypeError, ValueError):
                    diagnostics.append(Diagnostic("RESOURCE_VALUE", "BLOCK", f"resources.{key} must be a positive integer"))
        style = str(resources.get("gpu_resource_style", "gres") or "gres").lower()
        if style not in {"gres", "gpus", "gpus-per-node", "custom"}:
            diagnostics.append(Diagnostic("GPU_RESOURCE_STYLE", "BLOCK", f"unsupported GPU resource style: {style}"))
        for key in ("partition", "queue", "account", "qos", "constraint", "reservation", "memory", "walltime"):
            value = resources.get(key)
            if isinstance(value, str) and any(char in value for char in ("\n", "\r", "\x00")):
                diagnostics.append(Diagnostic("RESOURCE_CONTROL_CHARACTER", "BLOCK", f"resources.{key} contains a control character"))
    for path, value in (
        ("python.executable", (profile.get("python") or {}).get("executable") if isinstance(profile.get("python"), Mapping) else None),
        ("autogmx.root", (profile.get("autogmx") or {}).get("root") if isinstance(profile.get("autogmx"), Mapping) else None),
        ("gromacs.executable", (profile.get("gromacs") or {}).get("executable") if isinstance(profile.get("gromacs"), Mapping) else None),
    ):
        if isinstance(value, str):
            if _has_shell_control(value):
                diagnostics.append(Diagnostic(
                    "SERVER_PROFILE_CONTROL_CHARACTER", "BLOCK",
                    f"{path} contains a control character",
                ))
            if _WINDOWS_ABSOLUTE.match(value.strip()) or _UNC.match(value.strip()):
                diagnostics.append(Diagnostic("SERVER_PROFILE_WINDOWS_PATH", "BLOCK", f"{path} must be a Linux target path, not a Windows/UNC path"))
    return diagnostics


def _raise_diagnostics(diagnostics: Sequence[Diagnostic]) -> None:
    blockers = [item for item in diagnostics if item.severity == "BLOCK"]
    if blockers:
        detail = "; ".join(f"{item.code}: {item.message}" for item in blockers)
        raise BundleBlocked(detail)


def _looks_absolute(value: str) -> bool:
    return bool(_WINDOWS_ABSOLUTE.match(value) or _UNC.match(value) or value.startswith("/"))


def _safe_name(value: str) -> str:
    value = value.replace("\\", "/").rstrip("/")
    value = value.rsplit("/", 1)[-1] or "input"
    value = re.sub(r"[^0-9A-Za-z._()\-\u0080-\uffff]+", "_", value)
    return value[:160] or "input"


def _resolve_reference(raw: Any, base: Path) -> Path:
    text = str(raw).strip()
    if not text:
        raise BundleBlocked("empty referenced input path")
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        return candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise BundleBlocked(f"referenced input does not exist: {raw}") from exc


class _Collector:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.files: dict[str, tuple[Path, str, str]] = {}
        self.source_targets: dict[Path, str] = {}
        self.target_identities: dict[str, tuple[str, str]] = {}
        self.references: dict[str, list[tuple[str, str, Path, str]]] = {}
        self.path_rewrites: dict[str, str] = {}
        self.warnings: list[str] = []

    @staticmethod
    def _source_identity(source: Path) -> tuple[str, str]:
        if source.is_file():
            return "file", _digest_file(source)
        members = []
        for child in sorted(source.rglob("*"), key=lambda item: item.relative_to(source).as_posix()):
            if child.is_dir():
                continue
            resolved = child.resolve(strict=True)
            members.append({
                "path": child.relative_to(source).as_posix(),
                "sha256": _digest_file(resolved),
            })
        return "directory", _canonical_digest({"kind": "directory", "members": members})

    def _target_for(self, source: Path) -> str:
        if source in self.source_targets:
            return self.source_targets[source]
        identity = self._source_identity(source)
        candidate = f"inputs/{_safe_name(source.name)}"
        claimed = self.target_identities.get(candidate)
        if claimed is not None and claimed != identity:
            digest = identity[1]
            stem, suffix = source.stem, source.suffix
            width = 10
            while True:
                candidate = f"inputs/{_safe_name(stem)}-{digest[:width]}{suffix}"
                claimed = self.target_identities.get(candidate)
                if claimed is None or claimed == identity:
                    break
                if width < len(digest):
                    width = min(len(digest), width + 10)
                    continue
                raise BundleBlocked("content digest collision while collecting portable inputs")
        self.target_identities.setdefault(candidate, identity)
        self.source_targets[source] = candidate
        return candidate

    def _register_file(
        self, *, target: str, source: Path, field: str, kind: str, logical_path: str,
    ) -> None:
        existing = self.files.get(target)
        if existing is None:
            self.files[target] = (source, field, kind)
        elif _digest_file(existing[0]) != _digest_file(source):
            raise BundleBlocked(f"portable input target collision: {target}")
        self.references.setdefault(field, []).append((logical_path, target, source, kind))

    def add(self, raw: Any, field: str) -> str:
        source = _resolve_reference(raw, self.base)
        if source.is_symlink():
            source = source.resolve(strict=True)
        target = self._target_for(source)
        if source.is_dir():
            for child in sorted(source.rglob("*")):
                if child.is_dir():
                    continue
                resolved = child.resolve(strict=True)
                relative = child.relative_to(source).as_posix()
                child_target = f"{target}/{relative}"
                self._register_file(
                    target=child_target, source=resolved, field=field,
                    kind="directory-member", logical_path=relative,
                )
            rewritten = f"../{target}"
        else:
            self._register_file(
                target=target, source=source, field=field,
                kind="file", logical_path="",
            )
            rewritten = f"../{target}"
        self.path_rewrites[field] = rewritten
        return rewritten

    def input_hashes(self) -> dict[str, str]:
        """Return role-keyed, host-path-free hashes for every reference."""

        hashes: dict[str, str] = {}
        for field, references in sorted(self.references.items()):
            members = [
                {"path": logical_path, "sha256": _digest_file(source)}
                for logical_path, _target, source, _kind in sorted(
                    references, key=lambda item: (item[0], item[1]),
                )
            ]
            if len(references) == 1 and references[0][3] == "file":
                hashes[field] = members[0]["sha256"]
            else:
                hashes[field] = _canonical_digest({
                    "kind": "directory" if all(item[3] == "directory-member" for item in references) else "collection",
                    "members": members,
                })
        return hashes


def _is_path_key(key: object) -> bool:
    return _key_name(key) in {_key_name(item) for item in _PATH_KEYS}


def _walk_and_collect(value: Any, collector: _Collector, path: tuple[str, ...] = ()) -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            key_norm = _key_name(key)
            current = (*path, key_text)
            if key_norm in _OUTPUT_KEYS:
                result[key] = ".."
                continue
            if key_norm in _NONPORTABLE_EXECUTION_PATH_KEYS:
                if isinstance(item, str) and item.strip() and _looks_absolute(item.strip()):
                    raise BundleBlocked(
                        f"execution path {'.'.join(current)} is host-specific; configure it in server_profile.yaml"
                    )
                result[key] = item
                continue
            if _is_path_key(key) and item not in (None, "", [], {}):
                if isinstance(item, (list, tuple)):
                    rewritten = []
                    for index, child in enumerate(item):
                        rewritten.append(collector.add(child, ".".join((*current, str(index)))))
                    result[key] = rewritten
                elif isinstance(item, str):
                    result[key] = collector.add(item, ".".join(current))
                else:
                    result[key] = item
                continue
            result[key] = _walk_and_collect(item, collector, current)
        return result
    if isinstance(value, list):
        return [_walk_and_collect(item, collector, (*path, str(index))) for index, item in enumerate(value)]
    if isinstance(value, tuple):
        return [_walk_and_collect(item, collector, (*path, str(index))) for index, item in enumerate(value)]
    return value


def _find_absolute_strings(value: Any, path: tuple[str, ...] = ()) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            found.extend(_find_absolute_strings(item, (*path, str(key))))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(_find_absolute_strings(item, (*path, str(index))))
    elif isinstance(value, str) and _looks_absolute(value.strip()):
        found.append(".".join(path))
    return found


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    if yaml is None:
        raise BundleError("PyYAML is required for Linux/HPC export")
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise BundleBlocked(f"cannot parse YAML: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise BundleBlocked(f"YAML top-level value must be a mapping: {path}")
    return payload


def inspect_project_inputs(config_path: Path) -> CollectedInputs:
    """Collect schema-known input references without writing an archive."""

    config_path = Path(config_path).expanduser().resolve()
    raw = _load_yaml_mapping(config_path)
    collector = _Collector(config_path.parent)
    _walk_and_collect(raw, collector)
    if not collector.files:
        raise BundleBlocked("no referenced scientific input files were collected")
    rows = []
    for target, (source, field, kind) in sorted(collector.files.items()):
        size = source.stat().st_size
        rows.append(CollectedInput(field, source, target, kind, size, _digest_file(source)))
    return CollectedInputs(tuple(rows), dict(collector.path_rewrites), tuple(collector.warnings))


def _replace_path_placeholders(value: Any, rewrites: Mapping[str, str], hashes: Mapping[str, str], path: tuple[str, ...] = ()) -> Any:
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            current = ".".join((*path, str(key)))
            if current in rewrites and current in hashes:
                result[str(key)] = {"sha256": hashes[current]}
            else:
                result[str(key)] = _replace_path_placeholders(item, rewrites, hashes, (*path, str(key)))
        return result
    if isinstance(value, list):
        return [_replace_path_placeholders(item, rewrites, hashes, (*path, str(index))) for index, item in enumerate(value)]
    return value


def build_bundle_scientific_projection(
    config: Mapping[str, Any], input_hashes: Mapping[str, str],
) -> dict[str, Any]:
    """Build a path-free scientific projection for export round-trip checks."""

    def digest_for(path: tuple[str, ...]) -> str | None:
        role = ".".join(path)
        direct = input_hashes.get(role)
        if direct:
            return str(direct)
        # Directory members and repeated list values are keyed with a stable
        # ``field::bundle-path`` suffix.  A direct role is always preferred;
        # the fallback keeps the projection path-free without losing the role.
        prefix = role + "::"
        candidates = [str(value) for key, value in input_hashes.items() if str(key).startswith(prefix)]
        return candidates[0] if len(candidates) == 1 else None

    def project_value(value: Any, path: tuple[str, ...] = ()) -> Any:
        if isinstance(value, Mapping):
            result: dict[str, Any] = {}
            for key, item in value.items():
                key_text = str(key)
                current = (*path, key_text)
                key_norm = _key_name(key_text)
                if key_norm in {"output_directory", "parameterization_output_directory", "_config_path"}:
                    continue
                if _is_path_key(key_text):
                    if isinstance(item, str) and item.strip():
                        digest = digest_for(current)
                        result[key_text] = {"sha256": digest} if digest else {"unresolved_path_role": ".".join(current)}
                        continue
                    if isinstance(item, (list, tuple)):
                        projected_items = []
                        for index, child in enumerate(item):
                            child_path = (*current, str(index))
                            if isinstance(child, str) and child.strip():
                                digest = digest_for(child_path)
                                projected_items.append(
                                    {"sha256": digest} if digest
                                    else {"unresolved_path_role": ".".join(child_path)}
                                )
                            else:
                                projected_items.append(project_value(child, child_path))
                        result[key_text] = projected_items
                        continue
                result[key_text] = project_value(item, current)
            return result
        if isinstance(value, (list, tuple)):
            return [project_value(item, (*path, str(index))) for index, item in enumerate(value)]
        return copy.deepcopy(value)

    source = copy.deepcopy(dict(config))
    projection = {
        key: project_value(source[key], (key,))
        for key in sorted(_SCIENTIFIC_TOP_LEVEL)
        if key in source
    }
    project = source.get("project", {})
    if isinstance(project, Mapping):
        projection["project"] = project_value(project, ("project",))
    # Every copied reference is represented by a field-role hash, never a path.
    projection["referenced_inputs"] = [
        {"field": str(field), "sha256": str(digest)}
        for field, digest in sorted(input_hashes.items())
    ]
    return _jsonable(projection)


def _required_capabilities(config: Mapping[str, Any]) -> tuple[str, ...]:
    capabilities = [
        "portable_bundle_v2", "checkpoint_resume", "gromacs", "python>=3.10",
        "readonly_preflight", "job_spec_v1", "execution_snapshot_v1", "worker_v0617",
    ]
    heme = config.get("heme", {})
    centers = heme.get("centers", {}) if isinstance(heme, Mapping) else {}
    if isinstance(heme, Mapping) and (heme.get("enabled") or centers):
        capabilities.append("heme_coordination_v0617")
        if any(isinstance(item, Mapping) and str(item.get("route")) == "mcpb" for item in (centers.values() if isinstance(centers, Mapping) else [])):
            capabilities.extend(["mcpb_route", "ambertools"])
        if any(isinstance(item, Mapping) and str(item.get("route")) == "qmmm" for item in (centers.values() if isinstance(centers, Mapping) else [])):
            capabilities.append("qmmm_route")
    return tuple(dict.fromkeys(capabilities))


def _dependency_plan(config: Mapping[str, Any]) -> list[dict[str, str]]:
    """Return conditional dependency requirements for the target launcher."""

    plan = [{"name": "GROMACS", "status": "REQUIRED"}]
    ligand = config.get("ligand", {})
    ligands = config.get("ligands", {})
    parameterized = []
    if isinstance(ligand, Mapping):
        parameterized.append(ligand)
    if isinstance(ligands, Mapping):
        parameterized.extend(item for item in ligands.values() if isinstance(item, Mapping))
    environment = config.get("environment", {})
    if isinstance(environment, Mapping):
        solution = environment.get("solution", {})
        if isinstance(solution, Mapping):
            parameterized.append(solution)
        buffer_cfg = environment.get("buffer", {})
        if isinstance(buffer_cfg, Mapping):
            forms = buffer_cfg.get("forms", {})
            if isinstance(forms, Mapping):
                parameterized.extend(item for item in forms.values() if isinstance(item, Mapping))
    ligand_needed = any(str(item.get("parameterization") or "").lower() in {"acpype", "gaff", "gaff2"} for item in parameterized)
    if ligand_needed:
        plan.extend([
            {"name": "ACPYPE", "status": "REQUIRED"},
            {"name": "Open Babel", "status": "REQUIRED"},
            {"name": "AmberTools", "status": "REQUIRED"},
        ])
    heme = config.get("heme", {})
    centers = heme.get("centers", {}) if isinstance(heme, Mapping) else {}
    routes = {
        str(item.get("route")) for item in centers.values()
        if isinstance(item, Mapping)
    } if isinstance(centers, Mapping) else set()
    if "mcpb" in routes:
        plan.extend({"name": name, "status": "REQUIRED"} for name in ("MCPB.py", "ParmEd", "tleap", "antechamber", "parmchk2", "sqm"))
    if "qmmm" in routes:
        plan.append({"name": "CP2K", "status": "REQUIRED"})
    if not routes or routes <= {"exclude"}:
        plan.append({"name": "MCPB.py", "status": "NOT_APPLICABLE"})
    return plan


def build_execution_plan(
    config: Mapping[str, Any],
    profile: Mapping[str, Any] | None = None,
    *,
    execution_instance_id: str | None = None,
    project_id: str | None = None,
) -> ExecutionPlan:
    """Resolve scientific definition + deployment profile into a plan.

    The returned object deliberately contains no scheduler directives.  The
    scientific configuration determines the stage/dependency/capability plan;
    the profile contributes only the requested scheduler mode.
    """

    profile = dict(profile or default_server_profile())
    project = config.get("project", {}) if isinstance(config.get("project"), Mapping) else {}
    scientific_projection = build_bundle_scientific_projection(config, {})
    resolved_project_id = str(project_id or _canonical_digest(scientific_projection))
    instance = str(execution_instance_id or uuid.uuid4())
    requested_scheduler = str(profile.get("scheduler", "auto") or "auto").lower()
    stages = ("validate", "parameterize", "prepare", "equilibration", "production", "analysis")
    workflow = config.get("workflow", {})
    if isinstance(workflow, Mapping):
        configured = workflow.get("stages")
        if isinstance(configured, (list, tuple)) and configured:
            stages = tuple(str(item) for item in configured if str(item).strip()) or stages
    return ExecutionPlan(
        project_id=resolved_project_id,
        execution_instance_id=instance,
        stages=stages,
        scheduler_mode=requested_scheduler,
        resume_policy="checkpoint",
        dependency_plan=tuple(_dependency_plan(config)),
        required_capabilities=_required_capabilities(config),
        metadata={"project_name": project.get("name") if isinstance(project, Mapping) else None},
    )


def build_job_spec(
    config: Mapping[str, Any],
    profile: Mapping[str, Any],
    execution_plan: ExecutionPlan,
    *,
    bundle_root: Path,
    stage: str = "worker",
    worker_command: Sequence[str] | None = None,
    resume: bool = False,
) -> JobSpec:
    """Build the compute-node AutoGMX worker task from typed profile values."""

    resources_cfg = profile.get("resources", {}) if isinstance(profile.get("resources"), Mapping) else {}
    resources = ResourceRequest.from_mapping(resources_cfg)
    scheduler = SchedulerRequest(
        scheduler=str(profile.get("scheduler", "auto") or "auto"),
        partition=resources_cfg.get("partition"),
        queue=resources_cfg.get("queue"),
        account=resources_cfg.get("account"),
        qos=resources_cfg.get("qos"),
        constraint=resources_cfg.get("constraint"),
        reservation=resources_cfg.get("reservation"),
        gpu_resource_style=resources_cfg.get("gpu_resource_style", "gres"),
        extra_options=profile.get("slurm", {}).get("extra_options", ()) if isinstance(profile.get("slurm"), Mapping) else (),
    )
    project_path = Path(bundle_root) / "config" / "project.yaml"
    command = tuple(worker_command or ("autogmx-server",)) + (
        "worker", "--config", str(project_path), "--execution-id",
        execution_plan.execution_instance_id, "--stage", str(stage),
    )
    if resume:
        command = (*command, "--resume")
    project = config.get("project", {}) if isinstance(config.get("project"), Mapping) else {}
    name = str(project.get("name") or "autogmx")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", name).strip("-") or "autogmx"
    return JobSpec(
        name=f"{safe_name}-{stage}",
        working_directory=Path(bundle_root),
        command=command,
        resources=resources,
        scheduler=scheduler,
        stdout=str(Path(bundle_root) / "logs" / f"autogmx-{stage}.out"),
        stderr=str(Path(bundle_root) / "logs" / f"autogmx-{stage}.err"),
        execution_instance_id=execution_plan.execution_instance_id,
        project_config=str(project_path),
        stage=stage,
        metadata={
            "execution_plan_digest": execution_plan.digest,
            "project_id": execution_plan.project_id,
        },
    )


def _atomic_json_write(path: Path, payload: Mapping[str, Any]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        # A directory fsync is not available on every supported platform.
        try:
            descriptor = os.open(str(path.parent), os.O_RDONLY)
        except OSError:
            descriptor = None
        if descriptor is not None:
            try:
                os.fsync(descriptor)
            except OSError:
                pass
            finally:
                os.close(descriptor)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
    return path


def _bounded_json(value: Any, *, label: str, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise BundleError(f"{label} exceeds maximum nesting depth")
    if value is None or isinstance(value, (bool, int, float)):
        return
    if isinstance(value, str):
        if len(value) > _MAX_JSON_STRING:
            raise BundleError(f"{label} contains an oversized string")
        return
    if isinstance(value, Mapping):
        if len(value) > _MAX_JSON_ITEMS:
            raise BundleError(f"{label} contains too many mapping entries")
        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 256:
                raise BundleError(f"{label} contains an invalid key")
            _bounded_json(item, label=label, depth=depth + 1)
        return
    if isinstance(value, list):
        if len(value) > _MAX_JSON_ITEMS:
            raise BundleError(f"{label} contains too many list entries")
        for item in value:
            _bounded_json(item, label=label, depth=depth + 1)
        return
    raise BundleError(f"{label} contains a non-JSON value")


def _secret_name(value: Any) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(value).lower())
    return bool(_SECRET_NAME_RE.search(normalized))


def _sanitize_bounded_value(
    value: Any, *, depth: int = 0, budget: list[int] | None = None,
) -> Any:
    """Sanitize provenance values while consuming a shared item/byte budget."""

    if budget is None:
        budget = [1024, 256 * 1024]
    if depth > 12 or budget[0] <= 0 or budget[1] <= 0:
        raise BundleError("provenance value exceeds collection budget")
    budget[0] -= 1
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        text = value[:4096]
        budget[1] -= len(text.encode("utf-8"))
        if budget[1] < 0:
            raise BundleError("provenance value exceeds byte budget")
        return "[REDACTED]" if _SECRET_VALUE_RE.search(text) else text
    if isinstance(value, Mapping):
        clean: dict[str, Any] = {}
        iterator = iter(value.items())
        for key, item in islice(iterator, 257):
            if len(clean) >= 256:
                raise BundleError("provenance mapping exceeds item budget")
            name = str(key)[:256]
            clean[name] = "[REDACTED]" if _secret_name(name) else _sanitize_bounded_value(item, depth=depth + 1, budget=budget)
        return clean
    if isinstance(value, (list, tuple)) or (
        hasattr(value, "__iter__") and not isinstance(value, (bytes, bytearray, Path))
    ):
        clean_list: list[Any] = []
        for item in islice(iter(value), 257):
            if len(clean_list) >= 256:
                raise BundleError("provenance sequence exceeds item budget")
            clean_list.append(_sanitize_bounded_value(item, depth=depth + 1, budget=budget))
        return clean_list
    raise BundleError("provenance contains an unsupported object")


def _snapshot_payload_bytes(payload: Mapping[str, Any]) -> bytes:
    normalized = _jsonable(payload)
    _bounded_json(normalized, label="effective execution snapshot")
    encoded = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_SNAPSHOT_BYTES:
        raise BundleError("effective execution snapshot exceeds size limit")
    return encoded


def _read_json_bounded(path: Path, *, maximum: int, label: str) -> Any:
    try:
        size = path.stat().st_size
        if size > maximum:
            raise BundleError(f"{label} exceeds size limit")
        with path.open("rb") as handle:
            raw = handle.read(maximum + 1)
    except OSError as exc:
        raise BundleError(f"{label} is unreadable") from exc
    if len(raw) > maximum:
        raise BundleError(f"{label} exceeds size limit")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise BundleError(f"{label} is malformed") from exc


def _validate_snapshot(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise BundleError("effective execution snapshot must be an object")
    _snapshot_payload_bytes(payload)
    required = {
        "schema_version", "execution_instance_id", "project_id", "scheduler",
        "resolved_resources", "job_spec", "execution_plan", "execution_plan_digest",
        "job_spec_digest", "profile_digest", "bootstrap_digest", "resolved_environment",
        "submission", "created_at", "immutable", "backend", "job_id",
    }
    if payload.get("schema_version") != 1 or payload.get("immutable") is not True or not required.issubset(payload):
        raise BundleError("effective execution snapshot has an unsupported schema")
    plan = payload.get("execution_plan")
    spec = payload.get("job_spec")
    submission = payload.get("submission")
    if not all(isinstance(item, Mapping) for item in (plan, spec, submission)):
        raise BundleError("effective execution snapshot linkage is malformed")
    instance = str(payload.get("execution_instance_id") or "")
    project = str(payload.get("project_id") or "")
    if not instance or not project:
        raise BundleError("effective execution snapshot identity is missing")
    if str(plan.get("execution_instance_id") or "") != instance or str(spec.get("execution_instance_id") or "") != instance:
        raise BundleError("effective execution snapshot execution linkage mismatch")
    if str(plan.get("project_id") or "") != project:
        raise BundleError("effective execution snapshot project linkage mismatch")
    try:
        parsed_plan = ExecutionPlan.from_mapping(plan)
        parsed_spec = JobSpec.from_mapping(spec)
    except Exception as exc:  # noqa: BLE001 - normalize typed validation errors
        raise BundleError(f"effective execution snapshot contains an invalid plan/job: {exc}") from exc
    if parsed_plan.digest != payload.get("execution_plan_digest") or parsed_spec.digest != payload.get("job_spec_digest"):
        raise BundleError("effective execution snapshot digest mismatch")
    if parsed_spec.metadata.get("execution_plan_digest") != payload.get("execution_plan_digest"):
        raise BundleError("effective execution snapshot JobSpec/plan digest linkage mismatch")
    if parsed_spec.metadata.get("project_id") != project:
        raise BundleError("effective execution snapshot JobSpec/project linkage mismatch")
    if payload.get("resolved_resources") != parsed_spec.resources.to_dict():
        raise BundleError("effective execution snapshot resolved resource mismatch")
    scheduler = str(payload.get("scheduler") or "").lower()
    backend = str(payload.get("backend") or "").lower()
    if scheduler not in {"local", "slurm"} or backend != scheduler:
        raise BundleError("effective execution snapshot scheduler/backend mismatch")
    if parsed_spec.scheduler.scheduler != scheduler or parsed_plan.scheduler_mode != scheduler:
        raise BundleError("effective execution snapshot scheduler linkage mismatch")
    job_id = str(submission.get("job_id") or "")
    if submission.get("status") != "SUBMITTED" or submission.get("ambiguous") is not False or not job_id:
        raise BundleError("effective execution snapshot does not identify a successful submission")
    if str(submission.get("backend") or "") != backend:
        raise BundleError("effective execution snapshot backend mismatch")
    if str(payload.get("job_id") or "") != job_id:
        raise BundleError("effective execution snapshot canonical job ID mismatch")
    if parsed_spec.job_id not in {None, job_id}:
        raise BundleError("effective execution snapshot JobSpec job ID mismatch")
    if submission.get("execution_instance_id") != instance or submission.get("project_id") != project:
        raise BundleError("effective execution snapshot submission identity mismatch")
    if submission.get("scheduler") != scheduler:
        raise BundleError("effective execution snapshot submission scheduler mismatch")
    if scheduler == "slurm" and not re.fullmatch(r"[0-9]+", job_id):
        raise BundleError("effective execution snapshot has a non-canonical Slurm job ID")
    if scheduler == "local":
        raw = submission.get("raw")
        match = re.fullmatch(r"local-([1-9][0-9]*)-[0-9a-f]{12}", job_id)
        if not match or not isinstance(raw, Mapping) or raw.get("pid") != int(match.group(1)):
            raise BundleError("local effective execution snapshot lacks a process identity")
    for key in ("profile_digest", "bootstrap_digest"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(payload.get(key) or "")):
            raise BundleError(f"effective execution snapshot {key} is invalid")
    submitted_at = str(submission.get("submitted_at") or "")
    created_at = str(payload.get("created_at") or "")
    for label, value in (("submission timestamp", submitted_at), ("creation timestamp", created_at)):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise BundleError(f"effective execution snapshot {label} is invalid") from exc
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise BundleError(f"effective execution snapshot {label} must be UTC")
    if submitted_at != created_at:
        raise BundleError("effective execution snapshot submission-time mismatch")
    return dict(payload)


def validate_effective_execution_snapshot(payload: Any) -> dict[str, Any]:
    """Public authoritative compatibility validator for persisted snapshots."""

    return _validate_snapshot(payload)


def _attempt_snapshot_path(root: Path, execution_instance_id: str) -> Path:
    instance = str(execution_instance_id)
    if not instance or len(instance) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in instance):
        raise BundleError("execution instance identity is invalid")
    hint = re.sub(r"[^A-Za-z0-9_.-]+", "-", instance).strip(".-")[:48] or "execution"
    digest = hashlib.sha256(instance.encode("utf-8")).hexdigest()
    return Path(root) / "reports" / "execution_attempts" / f"{hint}-{digest}.json"


def _write_immutable_json(path: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    normalized = dict(_jsonable(payload))
    _snapshot_payload_bytes(normalized)
    lock = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise BundleError(f"immutable snapshot is currently being published: {path.name}") from exc
    os.close(descriptor)
    try:
        if path.exists():
            try:
                existing = _read_json_bounded(path, maximum=_MAX_SNAPSHOT_BYTES, label="existing immutable snapshot")
            except BundleError as exc:
                raise BundleError(f"existing immutable snapshot is unreadable: {path.name}") from exc
            existing = _validate_snapshot(existing)
            if _snapshot_payload_bytes(existing) == _snapshot_payload_bytes(normalized):
                return existing
            raise BundleError(f"conflicting rewrite of immutable snapshot: {path.name}")
        _atomic_json_write(path, normalized)
        return normalized
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def effective_execution_snapshot_path(root: Path) -> Path:
    return Path(root) / "reports" / "effective_execution.json"


def execution_snapshot_path_for_instance(root: Path, execution_instance_id: str) -> Path:
    """Return the deterministic canonical/sidecar candidate for an instance."""

    canonical = effective_execution_snapshot_path(root)
    if canonical.is_file():
        try:
            payload = _read_json_bounded(canonical, maximum=_MAX_SNAPSHOT_BYTES, label="effective execution snapshot")
        except BundleError:
            # The caller's subsequent load must surface canonical corruption;
            # do not scan arbitrary sidecars to evade it.
            return canonical
        if isinstance(payload, Mapping) and payload.get("execution_instance_id") == str(execution_instance_id):
            return canonical
    return _attempt_snapshot_path(Path(root), str(execution_instance_id))


def write_effective_execution_snapshot(
    root: Path,
    execution_plan: ExecutionPlan,
    job_spec: JobSpec,
    *,
    resolved_environment: Mapping[str, Any] | None = None,
    profile_digest: str | None = None,
    bootstrap_digest: str | None = None,
    submission: Mapping[str, Any] | Any | None = None,
) -> dict[str, Any]:
    """Write one immutable effective execution record.

    A second write for the same bundle is rejected by default.  Callers that
    need a changed deployment must create a new execution instance; this is
    what prevents a later profile edit from rewriting history.
    """

    prepared = prepare_effective_execution_snapshot(
        execution_plan, job_spec, resolved_environment=resolved_environment,
        profile_digest=profile_digest, bootstrap_digest=bootstrap_digest,
    )
    submission_payload = submission.to_dict() if hasattr(submission, "to_dict") else dict(submission or {})
    submitted_at = str(submission_payload.get("submitted_at") or "")
    if not submitted_at:
        raise BundleError("successful submission timestamp is required")
    submission_payload.update({
        "execution_instance_id": execution_plan.execution_instance_id,
        "project_id": execution_plan.project_id,
        "scheduler": job_spec.scheduler.scheduler,
    })
    payload = {
        **prepared,
        "backend": submission_payload.get("backend"),
        "job_id": submission_payload.get("job_id"),
        "submission": submission_payload,
        "created_at": submitted_at,
    }
    _validate_snapshot(payload)
    canonical = effective_execution_snapshot_path(Path(root))
    if canonical.exists():
        existing = load_effective_execution_snapshot(root)
        if existing and existing.get("execution_instance_id") != execution_plan.execution_instance_id:
            return _write_immutable_json(_attempt_snapshot_path(Path(root), execution_plan.execution_instance_id), payload)
    return _write_immutable_json(canonical, payload)


def prepare_effective_execution_snapshot(
    execution_plan: ExecutionPlan,
    job_spec: JobSpec,
    *,
    resolved_environment: Mapping[str, Any] | None = None,
    profile_digest: str | None = None,
    bootstrap_digest: str | None = None,
) -> dict[str, Any]:
    """Prevalidate every deterministic snapshot input before external submit."""

    if execution_plan.execution_instance_id != job_spec.execution_instance_id:
        raise BundleError("execution plan and JobSpec instance identities differ")
    if job_spec.metadata.get("execution_plan_digest") != execution_plan.digest:
        raise BundleError("JobSpec does not link to the execution plan digest")
    if job_spec.metadata.get("project_id") != execution_plan.project_id:
        raise BundleError("JobSpec does not link to the execution project")
    for label, digest in (("profile_digest", profile_digest), ("bootstrap_digest", bootstrap_digest)):
        if not re.fullmatch(r"[0-9a-f]{64}", str(digest or "")):
            raise BundleError(f"effective execution snapshot {label} is invalid")
    payload = {
        "schema_version": 1,
        "execution_instance_id": execution_plan.execution_instance_id,
        "project_id": execution_plan.project_id,
        "scheduler": job_spec.scheduler.scheduler,
        "backend": None,
        "job_id": None,
        "resolved_resources": job_spec.resources.to_dict(),
        "job_spec": job_spec.to_dict(),
        "execution_plan": execution_plan.to_dict(),
        "execution_plan_digest": execution_plan.digest,
        "job_spec_digest": job_spec.digest,
        "profile_digest": profile_digest,
        "bootstrap_digest": bootstrap_digest,
        "resolved_environment": dict(resolved_environment or {}),
        "submission": {},
        "created_at": None,
        "immutable": True,
    }
    _snapshot_payload_bytes(payload)
    return payload


def load_effective_execution_snapshot(root: Path, execution_instance_id: str | None = None) -> dict[str, Any] | None:
    path = effective_execution_snapshot_path(root)
    if execution_instance_id:
        path = execution_snapshot_path_for_instance(Path(root), str(execution_instance_id))
    if not path.is_file():
        return None
    payload = _read_json_bounded(path, maximum=_MAX_SNAPSHOT_BYTES, label="effective execution snapshot")
    validated = _validate_snapshot(payload)
    if execution_instance_id is not None and validated.get("execution_instance_id") != str(execution_instance_id):
        raise BundleError("effective execution snapshot requested identity mismatch")
    return validated


def record_execution_override(
    root: Path,
    *,
    execution_instance_id: str,
    previous_profile_digest: str,
    current_profile_digest: str,
    changed_fields: Sequence[str],
    previous_values: Mapping[str, Any] | None = None,
    current_values: Mapping[str, Any] | None = None,
    recorded_at: str | None = None,
) -> Path:
    """Record a deployment-only profile override without changing a snapshot."""

    destination = Path(root) / "reports" / "execution_overrides" / (_attempt_snapshot_path(Path(root), execution_instance_id).stem + ".json")
    event = prepare_execution_override(
        execution_instance_id=execution_instance_id,
        previous_profile_digest=previous_profile_digest,
        current_profile_digest=current_profile_digest,
        changed_fields=changed_fields,
        previous_values=previous_values,
        current_values=current_values,
        recorded_at=recorded_at,
    )
    # Write-once compare/idempotency is serialized independently from snapshot
    # publication so two override writers can never replace one another.
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(destination.name + ".lock")
    try:
        descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise BundleError("execution override is currently being published") from exc
    os.close(descriptor)
    try:
        if destination.exists():
            existing = _read_json_bounded(destination, maximum=256 * 1024, label="existing execution override")
            if _canonical_digest(existing) == _canonical_digest(event):
                return destination
            raise BundleError("conflicting execution override record")
        _atomic_json_write(destination, event)
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass
    return destination


def prepare_execution_override(
    *,
    execution_instance_id: str,
    previous_profile_digest: str,
    current_profile_digest: str,
    changed_fields: Sequence[str],
    previous_values: Mapping[str, Any] | None = None,
    current_values: Mapping[str, Any] | None = None,
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Bound and secret-sanitize deterministic override data before submit."""

    changed: set[str] = set()
    scientific_names = {_key_name(item) for item in _SCIENTIFIC_PROFILE_KEYS}
    for index, item in enumerate(islice(iter(changed_fields), 257)):
        if index >= 256:
            raise BundleError("execution override changed_fields exceeds item budget")
        label = str(item)[:512]
        segments = [segment for segment in re.split(r"[.\[\]]+", label) if segment]
        if any(_key_name(segment) in scientific_names for segment in segments):
            raise BundleError(f"execution override cannot change scientific field: {label}")
        changed.add(label)
    event = {
        "schema_version": 1,
        "execution_instance_id": str(execution_instance_id),
        "previous_profile_digest": str(previous_profile_digest),
        "current_profile_digest": str(current_profile_digest),
        "changed_fields": sorted(changed),
        "previous_values": _sanitize_bounded_value(previous_values or {}),
        "current_values": _sanitize_bounded_value(current_values or {}),
        "recorded_at": str(recorded_at or datetime.now(timezone.utc).isoformat()),
    }
    _bounded_json(event, label="execution override")
    if len(json.dumps(event, ensure_ascii=False).encode("utf-8")) > 256 * 1024:
        raise BundleError("execution override exceeds size limit")
    return event


def _resolve_bundle_templates(
    *, resource_roots: Sequence[Path | str] = (),
) -> dict[str, Path]:
    """Resolve the complete template set before an export writes anything."""

    resolved: dict[str, Path] = {}
    for name in _REQUIRED_BUNDLE_TEMPLATES:
        try:
            resolved[name] = locate_resource(
                Path("bundle_templates") / name,
                extra=resource_roots,
                expected="file",
            )
        except (FileNotFoundError, ValueError) as exc:
            raise BundleError(f"bundle template missing or unsafe: {name}") from exc
    return resolved


def _read_template(name: str, templates: Mapping[str, Path] | None = None) -> str:
    if name not in _REQUIRED_BUNDLE_TEMPLATES:
        raise BundleError(f"unknown bundle template: {name}")
    paths = dict(templates) if templates is not None else _resolve_bundle_templates()
    return paths[name].read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.write_text(normalized, encoding="utf-8", newline="\n")
    os.chmod(path, mode)


def _confined_path(
    root: Path,
    relative: str | Path,
    *,
    expected: str | None = None,
) -> Path:
    """Return a lexically and physically confined bundle path."""

    root = Path(root).resolve(strict=True)
    raw = str(relative)
    normalized = raw.replace("\\", "/")
    lexical_parts = normalized.split("/")
    portable = PurePosixPath(normalized)
    windows = PureWindowsPath(raw)
    if (
        not raw
        or portable.is_absolute()
        or windows.is_absolute()
        or bool(windows.drive)
        or any(part in {"", ".", ".."} for part in lexical_parts)
    ):
        raise BundleError(f"bundle path is not a safe relative path: {relative}")
    requested = Path(*portable.parts)
    try:
        candidate = (root / requested).resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise BundleError(f"bundle path cannot be resolved safely: {relative}") from exc
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise BundleError(f"bundle path escapes bundle root: {relative}") from exc
    if expected == "file" and not candidate.is_file():
        raise BundleError(f"bundle path is not a file: {relative}")
    if expected == "directory" and not candidate.is_dir():
        raise BundleError(f"bundle path is not a directory: {relative}")
    return candidate


def _write_tar_from_directory(stage: Path, output: Path, root_name: str) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w:gz") as archive:
        entries = sorted(stage.rglob("*"), key=lambda item: item.relative_to(stage).as_posix())
        directories = sorted({item.parent for item in entries if item.parent != stage}, key=lambda item: item.relative_to(stage).as_posix())
        for directory in directories:
            relative = directory.relative_to(stage).as_posix()
            info = tarfile.TarInfo(f"{root_name}/{relative}")
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.mtime = 0
            archive.addfile(info)
        for source in entries:
            if source.is_dir():
                continue
            relative = source.relative_to(stage).as_posix()
            if ".." in PurePosixPath(relative).parts or relative.startswith("/"):
                raise BundleError(f"unsafe archive member: {relative}")
            info = tarfile.TarInfo(f"{root_name}/{relative}")
            info.size = source.stat().st_size
            info.mode = 0o755 if source.suffix == ".sh" else 0o644
            info.mtime = 0
            with source.open("rb") as handle:
                archive.addfile(info, handle)


def _file_records(stage: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path in sorted(stage.rglob("*"), key=lambda item: item.relative_to(stage).as_posix()):
        if not path.is_file():
            continue
        relative = path.relative_to(stage).as_posix()
        records.append({"path": relative, "size": path.stat().st_size, "sha256": _digest_file(path)})
    return records


def _write_checksums(stage: Path, records: Sequence[Mapping[str, Any]]) -> None:
    # Scientific payload, launchers, and the deployment profile are immutable
    # archive inputs.  Profile changes require an explicit re-export; only
    # runtime reports are excluded from the archive integrity gate.
    mutable = {"reports/runtime_environment.json", "reports/effective_execution.json"}
    lines = [
        f"{item['sha256']}  {item['path']}"
        for item in records
        if item.get("path") not in {"SHA256SUMS", *mutable}
    ]
    _write_text(stage / "SHA256SUMS", "\n".join(lines) + "\n")


def canonical_server_profile(server_profile: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate, migrate, and fill one profile through the canonical authority."""

    source = server_profile or {}
    _raise_diagnostics(validate_server_profile(source))
    profile = default_server_profile()
    for key, value in source.items():
        if key in {*_LEGACY_BOOTSTRAP_FIELDS, "bootstrap", "schema_version"}:
            continue
        if isinstance(value, Mapping) and isinstance(profile.get(key), Mapping):
            merged = dict(profile[key])
            merged.update(copy.deepcopy(dict(value)))
            profile[key] = merged
        else:
            profile[key] = copy.deepcopy(value)

    if isinstance(source.get("bootstrap"), Mapping):
        profile["bootstrap"] = copy.deepcopy(dict(source["bootstrap"]))
    elif source.get("schema_version", 1) == 1:
        # Mapping iteration order is the only global ordering information old
        # v1 profiles carry.  Preserve it exactly at this one migration gate.
        steps: list[dict[str, str]] = []
        for key, values in source.items():
            kind = _LEGACY_BOOTSTRAP_FIELDS.get(str(key))
            if kind is None:
                continue
            for value in values:
                steps.append({"type": kind, "value": value})
        profile["bootstrap"] = {"steps": steps}
    profile["schema_version"] = 2
    for legacy_key in _LEGACY_BOOTSTRAP_FIELDS:
        profile.pop(legacy_key, None)
    _raise_diagnostics(validate_server_profile(profile))
    return profile


def _profile_for_export(server_profile: Mapping[str, Any] | None) -> dict[str, Any]:
    """Compatibility alias for the canonical profile normalization boundary."""

    return canonical_server_profile(server_profile)


def _render_bootstrap(
    profile: Mapping[str, Any], template: str, *,
    profile_file_digest: str = "0" * 64,
    bootstrap_digest: str | None = None,
) -> str:
    _raise_diagnostics(_bootstrap_validation(profile))
    bootstrap = profile.get("bootstrap", {})
    steps = bootstrap.get("steps", []) if isinstance(bootstrap, Mapping) else []
    rendered: list[str] = []
    for index, step in enumerate(steps, start=1):
        kind = str(step["type"])
        value = str(step["value"])
        labels = {
            "module_init": "module-function initialization",
            "module": "module load",
            "command": "operator command",
            "environment_script": "environment script",
            "activation": "activation command",
        }
        context = shlex.quote(f"step {index} ({labels[kind]})")
        rendered.append(f"AUTOGMX_BOOTSTRAP_CONTEXT={context}")
        if kind == "module_init":
            rendered.append(f"source {shlex.quote(value)}")
            rendered.extend((
                'if [[ "$(type -t module 2>/dev/null || true)" != "function" ]]; then',
                f"  echo \"BOOTSTRAP/FAILED step {index} (module-function initialization): module function unavailable\" >&2",
                "  exit 2",
                "fi",
            ))
        elif kind == "module":
            rendered.append(
                "autogmx_require_module_function "
                + shlex.quote(f"step {index} (module-function initialization)")
            )
            rendered.append(f"AUTOGMX_BOOTSTRAP_CONTEXT={context}")
            rendered.append(f"module load {shlex.quote(value)}")
        elif kind == "environment_script":
            rendered.append(f"source {shlex.quote(value)}")
        else:
            # command/activation are explicit operator-confirmed shell lines.
            # They are emitted literally, without eval or reconstructed argv.
            rendered.append(value)
    configured_python = profile.get("python", {}).get("executable", "auto") if isinstance(profile.get("python"), Mapping) else "auto"
    configured = "''" if str(configured_python) == "auto" else shlex.quote(str(configured_python))
    canonical_bootstrap = bootstrap if isinstance(bootstrap, Mapping) else {}
    expected_bootstrap_digest = bootstrap_digest or _canonical_digest(dict(canonical_bootstrap))
    return (
        template.replace("__AUTOGMX_BOOTSTRAP_STEPS__", "\n".join(rendered))
        .replace("__AUTOGMX_CONFIGURED_PYTHON__", configured)
        .replace("__AUTOGMX_PROFILE_SHA256__", profile_file_digest)
        .replace("__AUTOGMX_BOOTSTRAP_DIGEST__", expected_bootstrap_digest)
    )


def _validate_existing_project(config_path: Path) -> list[Diagnostic]:
    """Run the existing side-effect-free config validator when available.

    Export must not silently invent a second scientific validator.  Loading a
    project normalizes relative paths against its own YAML directory and then
    invokes ``validate_config``; it does not parameterize, build a box, run
    grompp, submit a job, or start MD.
    """

    try:
        from workflow.config import load_config

        load_config(config_path, validation_scope="full")
    except Exception as exc:  # noqa: BLE001 - diagnostics are user-facing
        return [Diagnostic("PROJECT_VALIDATION", "BLOCK", f"existing AutoGMX validation failed: {exc}")]
    return []


def _validate_scientific_export(config: Mapping[str, Any]) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    project = config.get("project", {})
    if not isinstance(project, Mapping) or not str(project.get("name") or "").strip():
        diagnostics.append(Diagnostic("PROJECT_NAME", "BLOCK", "project.name is required"))
    heme = config.get("heme", {})
    if isinstance(heme, Mapping) and heme.get("enabled") and not isinstance(heme.get("centers"), Mapping):
        diagnostics.append(Diagnostic("HEME_CENTERS_MISSING", "BLOCK", "heme.enabled is true but no heme.centers mapping is present"))
    centers = heme.get("centers", {}) if isinstance(heme, Mapping) else {}
    if isinstance(centers, Mapping):
        for center_id, center in centers.items():
            if not isinstance(center, Mapping):
                diagnostics.append(Diagnostic("HEME_CENTER_FORMAT", "BLOCK", f"heme.centers.{center_id} must be a mapping"))
                continue
            route = str(center.get("route") or "unconfigured").lower()
            if route == "exclude":
                if not center.get("state_confirmed") or not str(center.get("exclusion_reason") or "").strip():
                    diagnostics.append(Diagnostic("HEME_EXCLUSION_UNCONFIRMED", "BLOCK", f"heme center {center_id} exclusion is not confirmed"))
                continue
            if route not in {"forcefield-template", "mcpb", "qmmm"}:
                diagnostics.append(Diagnostic("HEME_ROUTE_UNCONFIGURED", "BLOCK", f"heme center {center_id} has no reviewed route"))
            for key in ("heme_type", "oxidation_state", "spin_state", "coordination_number"):
                if center.get(key) in (None, "", 0, "unconfirmed"):
                    diagnostics.append(Diagnostic("HEME_STATE_UNCONFIRMED", "BLOCK", f"heme center {center_id}.{key} is not confirmed"))
            if not center.get("state_confirmed"):
                diagnostics.append(Diagnostic("HEME_STATE_UNCONFIRMED", "BLOCK", f"heme center {center_id} chemical state is not confirmed"))
            if not center.get("axial_ligands_confirmed"):
                diagnostics.append(Diagnostic("HEME_AXIAL_UNCONFIRMED", "BLOCK", f"heme center {center_id} axial ligands are not confirmed"))
            if route == "mcpb":
                declared = str(config.get("forcefield", {}).get("protein") or "") if isinstance(config.get("forcefield"), Mapping) else ""
                # The existing MCPB writer currently emits ``force_field
                # ff14SB``.  Treat that implementation fact as the actual
                # route identity when older project YAML has no explicit
                # field, but never rewrite it into project.yaml.
                actual = str(center.get("mcpb", {}).get("force_field") or center.get("mcpb_forcefield") or "") if isinstance(center.get("mcpb"), Mapping) else str(center.get("mcpb_forcefield") or "")
                actual = actual or "ff14SB"
                if not declared or not actual:
                    diagnostics.append(Diagnostic("FORCE_FIELD_IDENTITY_UNCONFIRMED", "BLOCK", f"heme center {center_id} MCPB/protein force-field identity is not fully declared"))
                def identity(value: str) -> str:
                    normalized = re.sub(r"[^a-z0-9]+", "", value.lower())
                    return {
                        "ff14sb": "amber14sb",
                        "amber14sb": "amber14sb",
                        "ff99sbildn": "amber99sbildn",
                        "amber99sbildn": "amber99sbildn",
                    }.get(normalized, normalized)
                if actual and declared and identity(actual) != identity(declared):
                    diagnostics.append(Diagnostic("FORCE_FIELD_IDENTITY_MISMATCH", "BLOCK", f"heme center {center_id} MCPB force field {actual!r} differs from protein force field {declared!r}"))
    components = config.get("components", {})
    ligand_ids = components.get("ligands", []) if isinstance(components, Mapping) else []
    ligand_id_set = {str(item) for item in ligand_ids} if isinstance(ligand_ids, (list, tuple, set)) else set()
    if isinstance(ligand_ids, (list, tuple)):
        heme_names = {"HEM", "HEME", "HEC"}
        for item in ligand_ids:
            if str(item).strip().upper() in heme_names:
                diagnostics.append(Diagnostic("HEME_AS_LIGAND", "BLOCK", f"heme component {item!r} cannot enter ordinary ACPYPE/GAFF2 ligand route"))
    if isinstance(centers, Mapping):
        for center_id, center in centers.items():
            if isinstance(center, Mapping) and str(center.get("component_id") or center_id) in ligand_id_set:
                diagnostics.append(Diagnostic(
                    "HEME_AS_LIGAND", "BLOCK",
                    f"heme center {center_id} is listed in components.ligands and cannot enter ordinary ACPYPE/GAFF2 route",
                ))
    return diagnostics


def export_execution_bundle(
    config_path: Path,
    output_path: Path,
    server_profile: Mapping[str, Any] | None = None,
    *,
    mode: str = "new-run",
) -> ExportResult:
    """Export a new-run thin Linux/HPC bundle without scientific side effects."""

    if mode != "new-run":
        raise BundleBlocked("only mode='new-run' is implemented; existing-run transfer is not supported")
    config_path = Path(config_path).expanduser().resolve()
    output_path = Path(output_path).expanduser().resolve()
    if not config_path.is_file():
        raise BundleBlocked(f"project config does not exist: {config_path}")
    if output_path.exists():
        raise BundleBlocked(f"refusing to overwrite existing bundle archive: {output_path}")
    raw_config = _load_yaml_mapping(config_path)
    profile = _profile_for_export(server_profile)
    _raise_diagnostics(validate_server_profile(profile))
    diagnostics = [*_validate_existing_project(config_path), *_validate_scientific_export(raw_config)]
    _raise_diagnostics(diagnostics)
    collector = _Collector(config_path.parent)
    rewritten = _walk_and_collect(raw_config, collector)
    if not collector.files:
        raise BundleBlocked("no referenced scientific input files were collected")
    absolute_fields = _find_absolute_strings(rewritten)
    if absolute_fields:
        raise BundleBlocked("portable project.yaml retains absolute path(s): " + ", ".join(absolute_fields[:12]))
    input_rows = []
    for target, (source, field, kind) in sorted(collector.files.items()):
        digest = _digest_file(source)
        input_rows.append(CollectedInput(field, source, target, kind, source.stat().st_size, digest))
    field_hashes = collector.input_hashes()
    projection = build_bundle_scientific_projection(raw_config, field_hashes)
    projection_digest = _canonical_digest(projection)
    bundle_id = uuid.uuid4().hex
    project_name = str(raw_config.get("project", {}).get("name") or config_path.parent.name) if isinstance(raw_config.get("project"), Mapping) else config_path.parent.name
    safe_project_name = _safe_name(project_name).strip(".") or "autogmx-project"
    root_name = f"{safe_project_name}-linux-job"
    stage_parent = output_path.parent
    stage_parent.mkdir(parents=True, exist_ok=True)
    templates = _resolve_bundle_templates()
    with tempfile.TemporaryDirectory(prefix=f".{root_name}-", dir=stage_parent) as temporary:
        stage = Path(temporary)
        (stage / "config").mkdir()
        (stage / "inputs").mkdir()
        (stage / "launcher").mkdir()
        (stage / "reports").mkdir()
        if yaml is None:
            raise BundleError("PyYAML is required for export")
        _write_text(_confined_path(stage, "config/project.yaml"), yaml.safe_dump(rewritten, sort_keys=False, allow_unicode=True))
        profile_text = yaml.safe_dump(profile, sort_keys=False, allow_unicode=True)
        profile_text = profile_text.replace("\r\n", "\n").replace("\r", "\n")
        profile_file_digest = _digest_bytes(profile_text.encode("utf-8"))
        canonical_bootstrap = profile.get("bootstrap", {})
        bootstrap_digest = _canonical_digest(
            dict(canonical_bootstrap) if isinstance(canonical_bootstrap, Mapping) else {}
        )
        _write_text(_confined_path(stage, "config/server_profile.yaml"), profile_text)
        for target, (source, _field, _kind) in sorted(collector.files.items()):
            destination = _confined_path(stage, target)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                continue
            shutil.copy2(source, destination)
        verifier_path = _confined_path(stage, "launcher/bundle_verify.py")
        _write_text(verifier_path, _read_template("bundle_verify.py", templates))
        verifier_file_digest = _digest_file(verifier_path)
        bootstrap = _render_bootstrap(
            profile, _read_template("server_bootstrap.sh", templates),
            profile_file_digest=profile_file_digest,
            bootstrap_digest=bootstrap_digest,
        )
        bootstrap_path = _confined_path(stage, "server_bootstrap.sh")
        _write_text(bootstrap_path, bootstrap, 0o755)
        bootstrap_script_digest = _digest_file(bootstrap_path)
        required_values = list(_required_capabilities(raw_config))
        if str(profile.get("scheduler", "auto")).lower() == "slurm":
            required_values.append("slurm_backend")
        required = tuple(dict.fromkeys(required_values))
        dependency_plan = _dependency_plan(raw_config)
        manifest = {
            "schema_version": BUNDLE_SCHEMA_VERSION,
            "bundle_id": bundle_id,
            "created_by_autogmx": BUNDLE_VERSION,
            "bundle_version": BUNDLE_VERSION,
            "created_on_platform": "windows" if os.name == "nt" else "linux",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "project_name": project_name,
            "project_config": "config/project.yaml",
            "server_profile": "config/server_profile.yaml",
            "required_capabilities": list(required),
            "dependency_plan": dependency_plan,
            "scientific_projection_digest": projection_digest,
            "scientific_projection": projection,
            "integrity_domains": {
                "scientific_payload": "immutable",
                "launcher": "immutable",
                "deployment_profile": "immutable_reexport_required",
                "execution_override": "recorded_in_reports",
            },
            "deployment_profile_digest": _canonical_digest(profile),
            "deployment_profile_file_sha256": profile_file_digest,
            "bootstrap_digest": bootstrap_digest,
            "bootstrap_script_sha256": bootstrap_script_digest,
            "bundle_verifier_sha256": verifier_file_digest,
            "deployment_profile": _jsonable(profile),
            "inputs": [item.to_dict() for item in input_rows],
            "mode": mode,
            "target_validation": "PENDING",
        }
        manifest_path = _confined_path(stage, "manifest.json")
        _write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        manifest_file_digest = _digest_file(manifest_path)
        substitutions = {
            "__AUTOGMX_PROFILE_SHA256__": profile_file_digest,
            "__AUTOGMX_BOOTSTRAP_SHA256__": bootstrap_script_digest,
            "__AUTOGMX_BOOTSTRAP_DIGEST__": bootstrap_digest,
            "__AUTOGMX_VERIFIER_SHA256__": verifier_file_digest,
            "__AUTOGMX_MANIFEST_SHA256__": manifest_file_digest,
        }
        runner = _read_template("bundle_runner.py", templates)
        for marker, value in substitutions.items():
            runner = runner.replace(marker, value)
        _write_text(_confined_path(stage, "launcher/bundle_runner.py"), runner)
        for name in ("run.sh", "status.sh", "resume.sh", "cancel.sh"):
            launcher = _read_template(name, templates)
            for marker, value in substitutions.items():
                launcher = launcher.replace(marker, value)
            _write_text(_confined_path(stage, name), launcher, 0o755)
        _write_text(_confined_path(stage, "BUNDLE_VERSION"), BUNDLE_VERSION + "\n")
        _write_text(_confined_path(stage, "README.txt"), _read_template("README.txt", templates).replace("__PROJECT_ARCHIVE__", output_path.name))
        records = _file_records(stage)
        _write_checksums(stage, records)
        _write_tar_from_directory(stage, output_path, root_name)
    return ExportResult(
        archive_path=output_path,
        bundle_id=bundle_id,
        files_collected=tuple(item.to_dict() for item in input_rows),
        warnings=tuple(collector.warnings),
        scientific_projection_digest=projection_digest,
        portability_status="PASS",
        server_validation_pending=True,
        required_capabilities=required,
        manifest=manifest,
    )


def verify_bundle_directory(root: Path) -> dict[str, Any]:
    """Verify an extracted bundle's manifest, checksums, and path safety."""

    root = Path(root).expanduser().resolve()
    manifest_path = _confined_path(root, "manifest.json", expected="file")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise BundleError("unsupported bundle schema")
    def safe_child(relative: str) -> Path:
        return _confined_path(root, relative)

    project_path = safe_child(str(manifest.get("project_config", "config/project.yaml")))
    if not project_path.is_file():
        raise BundleError("project.yaml is missing")
    project = _load_yaml_mapping(project_path)
    absolute = _find_absolute_strings(project)
    if absolute:
        raise BundleError("portable project.yaml contains absolute paths: " + ", ".join(absolute[:12]))
    profile_path = safe_child(str(manifest.get("server_profile", "config/server_profile.yaml")))
    if not profile_path.is_file():
        raise BundleError("server_profile.yaml is missing")
    checksum_path = _confined_path(root, "SHA256SUMS", expected="file")
    failures: list[str] = []
    listed: set[str] = set()
    for raw in checksum_path.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        digest, _, relative = raw.partition("  ")
        if not relative or relative in listed:
            failures.append(relative or raw)
            continue
        listed.add(relative)
        try:
            candidate = safe_child(relative)
        except BundleError:
            failures.append(relative)
            continue
        if not candidate.is_file():
            failures.append(relative)
            continue
        if _digest_file(candidate).lower() != digest.lower():
            failures.append(relative)
    if failures:
        raise BundleError("SHA256 mismatch: " + ", ".join(failures))
    return {"status": "PASS", "bundle_id": manifest.get("bundle_id"), "scientific_projection_digest": manifest.get("scientific_projection_digest")}


__all__ = [
    "BUNDLE_SCHEMA_VERSION", "BUNDLE_VERSION", "BundleBlocked", "BundleError",
    "CollectedInput", "CollectedInputs", "Diagnostic", "ExportResult",
    "build_bundle_scientific_projection", "build_execution_plan", "build_job_spec",
    "canonical_server_profile", "default_server_profile", "effective_execution_snapshot_path",
    "execution_snapshot_path_for_instance", "validate_effective_execution_snapshot",
    "export_execution_bundle", "inspect_project_inputs", "validate_server_profile",
    "verify_bundle_directory", "write_effective_execution_snapshot",
    "prepare_effective_execution_snapshot", "prepare_execution_override",
    "load_effective_execution_snapshot", "record_execution_override",
]
