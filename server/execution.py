"""Authoritative, scheduler-independent execution contracts for AutoGMX.

The scientific workflow remains in :mod:`workflow`.  This module only
describes and dispatches an AutoGMX worker job.  In particular, it never
constructs a GROMACS command and never owns checkpoints or scientific stage
state.  ``LocalBackend`` and ``SlurmBackend`` implement the same small
``SchedulerBackend`` contract so callers do not need scheduler-specific
branches in scientific code or the GUI.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Mapping as MappingABC
from contextlib import contextmanager
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, Callable, Iterable, Mapping, Sequence


SCHEDULER_STATES = {
    "PENDING",
    "RUNNING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "TIMEOUT",
    "PREEMPTED",
    "UNKNOWN",
}

# Execution contracts may reference the project through an opaque ``project_id``
# or config path, but must never become a second scientific-definition store.
_SCIENTIFIC_IDENTITY_FIELDS = frozenset({
    "chemical_plan", "force_field", "forcefield", "heme", "ligand",
    "ligands", "mcpb", "molecule", "molecules", "protein",
    "protein_sequence", "scientific_definition", "solution_recipe",
    "topology", "trajectory",
})


class ExecutionSpecError(ValueError):
    """A typed execution model contains an invalid value."""


_SLURM_VALUE_RE = re.compile(r"^[^\x00-\x1f\x7f]+$")
_SLURM_EXTRA_RE = re.compile(
    r"^--[A-Za-z][A-Za-z0-9_-]*(?:=[A-Za-z0-9_.,:/@%+~=-]+)?$"
)
_SLURM_FORBIDDEN_EXTRA = {
    "--wrap", "--begin", "--dependency", "--chdir", "--workdir",
    "--export", "--get-user-env", "--signal",
}
_SLURM_ALLOWED_EXTRA_OPTIONS = frozenset({
    "--comment", "--distribution", "--exclusive", "--hint", "--licenses",
    "--mail-type", "--mail-user", "--nice", "--no-requeue", "--requeue",
    "--kill-on-invalid-dep", "--gres", "--gpus", "--gpus-per-node",
    "--gpus-per-task",
})
_CUSTOM_GPU_OPTION_RE = re.compile(
    r"^--(?:gres=gpu:(?P<gres_count>[0-9]+)|gpus=(?P<gpus_count>[0-9]+)"
    r"|gpus-per-node=(?P<per_node_count>[0-9]+)|gpus-per-task=(?P<per_task_count>[0-9]+))$"
)
_SLURM_DIRECTIVE_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f'\"\\\\]")


def _validate_slurm_value(value: Any, name: str) -> str:
    """Validate a value that will be copied into a ``#SBATCH`` directive.

    Slurm parses directive lines before the shell starts.  Shell quoting is
    therefore insufficient: a newline in a partition, path, or job name could
    inject a second directive.  Keep the structured fields deliberately
    conservative and reject control characters at the model boundary.
    """

    text = str(value)
    if not text or not _SLURM_VALUE_RE.fullmatch(text):
        raise ExecutionSpecError(f"{name} contains a control character or is empty")
    return text


def _slurm_directive_value(value: Any, name: str) -> str:
    """Encode one structured ``#SBATCH --name=value`` value safely.

    Slurm directives are parsed before the shell begins.  Shell-style quoting
    protects ordinary spaces, while quotes and backslashes are refused because
    their site-specific directive-parser treatment is not reliable enough for
    a value that must remain one scheduler argument.
    """

    text = _validate_slurm_value(value, name)
    if _SLURM_DIRECTIVE_UNSAFE_RE.search(text):
        raise ExecutionSpecError(f"{name} contains an unsafe Slurm directive character")
    return shlex.quote(text)


def _slurm_working_directory(value: Any) -> str:
    """Return the explicit absolute POSIX directory used by Slurm directives."""

    text = _validate_slurm_value(value, "working directory")
    # ``JobSpec`` accepts PathLike values.  On a Windows controller,
    # ``Path('/cluster/work')`` serializes as ``\\cluster\\work``; retain the
    # caller's absolute POSIX intent for the Linux Slurm target.
    if text.startswith("\\") and not re.match(r"^[A-Za-z]:", text):
        text = text.replace("\\", "/")
    path = PurePosixPath(text)
    if not path.is_absolute() or ".." in path.parts:
        raise ExecutionSpecError("Slurm working directory must be an absolute path without '..'")
    return str(path)


def _slurm_log_path(value: Any, name: str, working_directory: str) -> str:
    """Resolve a safe log path against the explicit Slurm working directory."""

    text = _validate_slurm_value(value, name)
    path = PurePosixPath(text)
    if path.is_absolute():
        if ".." in path.parts:
            raise ExecutionSpecError(f"{name} path must not contain '..'")
        return str(path)
    if ".." in path.parts:
        raise ExecutionSpecError(f"relative {name} path must not escape the working directory")
    return str(PurePosixPath(working_directory) / path)


def _validate_slurm_extra_option(value: Any) -> str:
    raw = str(value)
    text = raw.strip()
    option_name = text.split("=", 1)[0].lower()
    if raw != text or option_name in _SLURM_FORBIDDEN_EXTRA:
        raise ExecutionSpecError(f"Slurm extra option is not allowed: {text!r}")
    if not _SLURM_EXTRA_RE.fullmatch(text):
        raise ExecutionSpecError(
            "unsafe Slurm extra option; use a single --name[=value] token"
        )
    if option_name not in _SLURM_ALLOWED_EXTRA_OPTIONS:
        raise ExecutionSpecError(f"Slurm extra option is not allow-listed: {text!r}")
    if option_name in {"--gres", "--gpus", "--gpus-per-node", "--gpus-per-task"}:
        count = _custom_gpu_option_count(text)
        if count is None or count <= 0:
            raise ExecutionSpecError(f"invalid GPU resource option: {text!r}")
    return text


def _custom_gpu_option_count(value: str) -> int | None:
    """Return the requested count for one conservative custom GPU directive."""

    match = _CUSTOM_GPU_OPTION_RE.fullmatch(value)
    if not match:
        return None
    return int(next(item for item in match.groupdict().values() if item is not None))


def _require_worker_job_spec(job_spec: "JobSpec") -> None:
    """Defend backend admission against mutated or look-alike JobSpecs."""

    if not isinstance(job_spec, JobSpec) or not _is_autogmx_worker_command(job_spec.command):
        raise ExecutionSpecError("JobSpec command must be a supported AutoGMX worker invocation")


def _positive_int(value: Any, name: str, *, allow_zero: bool = False) -> int:
    if isinstance(value, bool):
        raise ExecutionSpecError(f"{name} must be an integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        number = int(value.strip())
    else:
        # ``int(1.9)`` and ``int('1.0')`` both hide configuration mistakes.
        # Resource counts are exact cardinalities, not quantities to round.
        raise ExecutionSpecError(f"{name} must be an integer")
    if number < 0 or (number == 0 and not allow_zero):
        comparator = ">= 0" if allow_zero else ">= 1"
        raise ExecutionSpecError(f"{name} must be {comparator}")
    return number


_MEMORY_RE = re.compile(
    r"^\s*(?P<value>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>b|k|kb|kib|m|mb|mib|g|gb|gib|t|tb|tib)?\s*$",
    re.IGNORECASE,
)


def normalize_memory_mb(value: Any) -> int | None:
    """Normalize common memory spellings to integer MiB.

    Bare numbers are interpreted as MiB, matching Slurm's ``--mem`` default
    and the GUI's memory field.  Decimal and binary suffixes are accepted so
    profiles can use either ``16G`` or ``16GiB`` without ambiguity.
    """

    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ExecutionSpecError("memory must be a positive size")
    if isinstance(value, int):
        amount = Decimal(value)
        if amount <= 0:
            raise ExecutionSpecError("memory must be > 0")
        return int(amount)
    if isinstance(value, float):
        raise ExecutionSpecError("memory must be an integer or an explicit unit string")
    match = _MEMORY_RE.match(str(value))
    if not match:
        raise ExecutionSpecError(f"unsupported memory value: {value!r}")
    try:
        amount = Decimal(match.group("value"))
    except InvalidOperation as exc:
        raise ExecutionSpecError(f"unsupported memory value: {value!r}") from exc
    unit = (match.group("unit") or "mb").lower()
    factors = {
        "b": Decimal(1) / (1024 * 1024),
        "k": Decimal(1) / 1024,
        "kb": Decimal(1) / 1024,
        "kib": Decimal(1) / 1024,
        "m": Decimal(1),
        "mb": Decimal(1),
        "mib": Decimal(1),
        "g": Decimal(1024),
        "gb": Decimal(1000) / Decimal("1.048576"),
        "gib": Decimal(1024),
        "t": Decimal(1024 * 1024),
        "tb": Decimal(1000 * 1000) / Decimal("1.048576"),
        "tib": Decimal(1024 * 1024),
    }
    result = int((amount * factors[unit]).to_integral_value(rounding=ROUND_HALF_UP))
    if result <= 0:
        raise ExecutionSpecError("memory must be > 0")
    return result


def normalize_walltime_seconds(value: Any) -> int | None:
    """Normalize Slurm-style walltime to seconds."""

    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise ExecutionSpecError("walltime must be a positive duration")
    if isinstance(value, int):
        result = value
        if result <= 0:
            raise ExecutionSpecError("walltime must be > 0")
        return result
    if isinstance(value, float):
        raise ExecutionSpecError("walltime must be an integer number of seconds or a duration string")
    text = str(value).strip()
    if text.isdigit():
        result = int(text)
        if result <= 0:
            raise ExecutionSpecError("walltime must be > 0")
        return result
    days = 0
    if "-" in text:
        day_text, text = text.split("-", 1)
        if not day_text.isdigit():
            raise ExecutionSpecError(f"unsupported walltime value: {value!r}")
        days = int(day_text)
    parts = text.split(":")
    if len(parts) == 2:
        hours, minutes, seconds = "0", parts[0], parts[1]
    elif len(parts) == 3:
        hours, minutes, seconds = parts
    else:
        raise ExecutionSpecError(f"unsupported walltime value: {value!r}")
    if not all(re.fullmatch(r"[0-9]+", part) for part in (hours, minutes, seconds)):
        raise ExecutionSpecError(f"unsupported walltime value: {value!r}")
    hours, minutes, seconds = int(hours), int(minutes), int(seconds)
    if hours < 0 or not 0 <= minutes < 60 or not 0 <= seconds < 60:
        raise ExecutionSpecError(f"unsupported walltime value: {value!r}")
    result = days * 86400 + hours * 3600 + minutes * 60 + seconds
    if result <= 0:
        raise ExecutionSpecError("walltime must be > 0")
    return result


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _jsonable(value: Any) -> Any:
    """Return a detached, JSON-safe representation without silent coercion."""

    if isinstance(value, Path):
        return str(value)
    if isinstance(value, MappingABC):
        if any(not isinstance(key, str) for key in value):
            raise ExecutionSpecError("execution mappings must use string keys")
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            raise ExecutionSpecError("execution payload contains a non-finite number")
        return value
    raise ExecutionSpecError(f"execution payload is not JSON-safe: {type(value).__name__}")


def _freeze_json(value: Any) -> Any:
    """Make JSON-safe execution data deeply immutable inside frozen models."""

    normalized = _jsonable(value)
    if isinstance(normalized, dict):
        return MappingProxyType({key: _freeze_json(item) for key, item in normalized.items()})
    if isinstance(normalized, list):
        return tuple(_freeze_json(item) for item in normalized)
    return normalized


def _frozen_mapping(value: Mapping[str, Any] | None, name: str) -> Mapping[str, Any]:
    if value is None:
        return MappingProxyType({})
    if not isinstance(value, MappingABC):
        raise ExecutionSpecError(f"{name} must be a mapping")
    frozen = _freeze_json(value)
    if not isinstance(frozen, MappingABC):  # Defensive guard for future changes.
        raise ExecutionSpecError(f"{name} must be a mapping")
    return frozen


def _execution_metadata(value: Mapping[str, Any] | None, name: str) -> Mapping[str, Any]:
    """Freeze technical metadata while keeping scientific identity out of models."""

    frozen = _frozen_mapping(value, name)

    def find_scientific_key(item: Any) -> str | None:
        if isinstance(item, MappingABC):
            for key, nested in item.items():
                if key.lower() in _SCIENTIFIC_IDENTITY_FIELDS:
                    return key
                found = find_scientific_key(nested)
                if found:
                    return found
        elif isinstance(item, tuple):
            for nested in item:
                found = find_scientific_key(nested)
                if found:
                    return found
        return None

    forbidden = find_scientific_key(frozen)
    if forbidden:
        raise ExecutionSpecError(
            f"{name} must not contain scientific identity field: {forbidden}"
        )
    return frozen


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(_jsonable(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _is_autogmx_worker_command(command: Sequence[str]) -> bool:
    """Accept only tokenized, supported AutoGMX compute-worker entry points."""

    if len(command) >= 2:
        executable = Path(command[0]).name.lower()
        if executable in {
            "autogmx-server", "autogmx-server.exe",
            "autogmx-workflow", "autogmx-workflow.exe",
        }:
            return command[1].lower() == "worker"
    if len(command) >= 3:
        python = Path(command[0]).name.lower()
        script = Path(command[1]).name.lower()
        is_python = bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", python))
        return is_python and script == "md_workflow.py" and command[2].lower() == "worker"
    return False


def _required_string(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ExecutionSpecError(f"{name} must be a string")
    return value


def _optional_string(value: Any, name: str) -> str | None:
    if value is None:
        return None
    return _required_string(value, name)


def _optional_return_code(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ExecutionSpecError("return_code must be an integer or null")
    return value


def _required_boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ExecutionSpecError(f"{name} must be a boolean")
    return value


@dataclass(frozen=True, init=False)
class ResourceRequest:
    """Scheduler-neutral compute resources.

    ``memory`` and ``walltime`` are accepted as friendly aliases for profile
    and GUI callers; the stored fields are canonical integer units.
    """

    nodes: int
    mpi_ranks: int
    omp_threads: int
    gpu_count: int
    cpu_cores: int
    memory_mb: int | None
    walltime_seconds: int | None

    def __init__(
        self,
        nodes: Any = 1,
        mpi_ranks: Any = 1,
        omp_threads: Any = 1,
        gpu_count: Any = 0,
        cpu_cores: Any = None,
        memory_mb: Any = None,
        walltime_seconds: Any = None,
        *,
        memory: Any = None,
        walltime: Any = None,
    ) -> None:
        if memory_mb is not None and memory is not None:
            raise ExecutionSpecError("use either memory_mb or memory, not both")
        if walltime_seconds is not None and walltime is not None:
            raise ExecutionSpecError("use either walltime_seconds or walltime, not both")
        node_count = _positive_int(nodes, "nodes")
        mpi = _positive_int(mpi_ranks, "mpi_ranks")
        omp = _positive_int(omp_threads, "omp_threads")
        gpu = _positive_int(gpu_count, "gpu_count", allow_zero=True)
        cores = _positive_int(cpu_cores if cpu_cores is not None else mpi * omp, "cpu_cores")
        memory_value = normalize_memory_mb(memory_mb if memory_mb is not None else memory)
        walltime_value = normalize_walltime_seconds(
            walltime_seconds if walltime_seconds is not None else walltime,
        )
        object.__setattr__(self, "nodes", node_count)
        object.__setattr__(self, "mpi_ranks", mpi)
        object.__setattr__(self, "omp_threads", omp)
        object.__setattr__(self, "gpu_count", gpu)
        object.__setattr__(self, "cpu_cores", cores)
        object.__setattr__(self, "memory_mb", memory_value)
        object.__setattr__(self, "walltime_seconds", walltime_value)

    @property
    def memory(self) -> int | None:
        return self.memory_mb

    @property
    def walltime(self) -> int | None:
        return self.walltime_seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": self.nodes,
            "mpi_ranks": self.mpi_ranks,
            "omp_threads": self.omp_threads,
            "gpu_count": self.gpu_count,
            "cpu_cores": self.cpu_cores,
            "memory_mb": self.memory_mb,
            "walltime_seconds": self.walltime_seconds,
        }

    @property
    def digest(self) -> str:
        return _digest(self.to_dict())

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None) -> "ResourceRequest":
        if value is not None and not isinstance(value, MappingABC):
            raise ExecutionSpecError("resources must be a mapping")
        mapping = dict(value or {})
        return cls(
            nodes=mapping.get("nodes", 1),
            mpi_ranks=mapping.get("mpi_ranks", mapping.get("mpi", 1)),
            omp_threads=mapping.get("omp_threads", mapping.get("openmp_threads", mapping.get("omp", 1))),
            gpu_count=mapping.get("gpu_count", mapping.get("gpus", 0)),
            cpu_cores=mapping.get("cpu_cores"),
            memory_mb=mapping.get("memory_mb"),
            walltime_seconds=mapping.get("walltime_seconds"),
            memory=mapping.get("memory") if "memory_mb" not in mapping else None,
            walltime=mapping.get("walltime") if "walltime_seconds" not in mapping else None,
        )


@dataclass(frozen=True, init=False)
class SchedulerRequest:
    """Scheduler selection and structured site options."""

    scheduler: str
    partition: str | None
    account: str | None
    qos: str | None
    constraint: str | None
    queue: str | None
    reservation: str | None
    gpu_resource_style: str
    extra_options: tuple[str, ...]

    def __init__(
        self,
        scheduler: str = "auto",
        partition: str | None = None,
        account: str | None = None,
        qos: str | None = None,
        constraint: str | None = None,
        queue: str | None = None,
        reservation: str | None = None,
        gpu_resource_style: str = "gres",
        extra_options: Iterable[str] | Mapping[str, Any] | None = None,
        *,
        extra_slurm_options: Iterable[str] | Mapping[str, Any] | None = None,
    ) -> None:
        if extra_options is not None and extra_slurm_options is not None:
            raise ExecutionSpecError("use either extra_options or extra_slurm_options")
        kind = str(scheduler or "auto").strip().lower()
        if kind not in {"auto", "local", "slurm"}:
            raise ExecutionSpecError(f"unsupported scheduler: {kind}")
        style = str(gpu_resource_style or "gres").strip().lower()
        if style not in {"gres", "gpus", "gpus-per-node", "custom"}:
            raise ExecutionSpecError(f"unsupported GPU resource style: {style}")
        selected = extra_options if extra_options is not None else extra_slurm_options
        if selected is None:
            options: tuple[str, ...] = ()
        elif isinstance(selected, Mapping):
            options = tuple(sorted(
                f"{key}={value}" if value not in (None, "") else str(key)
                for key, value in selected.items()
            ))
        else:
            options = tuple(str(item) for item in selected)
        options = tuple(_validate_slurm_extra_option(item) for item in options)
        object.__setattr__(self, "scheduler", kind)
        for name, value in {
            "partition": partition,
            "account": account,
            "qos": qos,
            "constraint": constraint,
            "queue": queue,
            "reservation": reservation,
        }.items():
            object.__setattr__(self, name, str(value) if value not in (None, "") else None)
        object.__setattr__(self, "gpu_resource_style", style)
        object.__setattr__(self, "extra_options", options)

    @property
    def type(self) -> str:
        """Alias used by YAML/profile callers."""

        return self.scheduler

    def to_dict(self) -> dict[str, Any]:
        return {
            "scheduler": self.scheduler,
            "partition": self.partition,
            "account": self.account,
            "qos": self.qos,
            "constraint": self.constraint,
            "queue": self.queue,
            "reservation": self.reservation,
            "gpu_resource_style": self.gpu_resource_style,
            "extra_options": list(self.extra_options),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None) -> "SchedulerRequest":
        if value is not None and not isinstance(value, MappingABC):
            raise ExecutionSpecError("scheduler request must be a mapping")
        mapping = dict(value or {})
        return cls(
            scheduler=mapping.get("scheduler", mapping.get("type", "auto")),
            partition=mapping.get("partition"),
            account=mapping.get("account"),
            qos=mapping.get("qos"),
            constraint=mapping.get("constraint"),
            queue=mapping.get("queue"),
            reservation=mapping.get("reservation"),
            gpu_resource_style=mapping.get("gpu_resource_style", "gres"),
            extra_options=mapping.get("extra_options", mapping.get("extra_slurm_options")),
        )


@dataclass(frozen=True, init=False)
class JobSpec:
    """A complete scheduler-neutral AutoGMX worker task."""

    name: str
    working_directory: str
    command: tuple[str, ...]
    resources: ResourceRequest
    scheduler: SchedulerRequest
    environment: Mapping[str, str]
    stdout: str | None
    stderr: str | None
    execution_instance_id: str
    project_config: str | None
    stage: str | None
    job_id: str | None
    metadata: Mapping[str, Any]

    def __init__(
        self,
        name: str,
        working_directory: str | os.PathLike[str],
        command: Sequence[str],
        resources: ResourceRequest | Mapping[str, Any] | None = None,
        scheduler: SchedulerRequest | Mapping[str, Any] | None = None,
        environment: Mapping[str, Any] | None = None,
        stdout: str | None = None,
        stderr: str | None = None,
        execution_instance_id: str | None = None,
        project_config: str | None = None,
        stage: str | None = None,
        job_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        if not str(name).strip():
            raise ExecutionSpecError("job name must not be empty")
        if isinstance(command, (str, bytes)) or not isinstance(command, Sequence):
            raise ExecutionSpecError("job command must be an argument sequence")
        words = tuple(str(item) for item in command)
        if not words or any(not item for item in words):
            raise ExecutionSpecError("job command must contain non-empty arguments")
        normalized_resources = resources if isinstance(resources, ResourceRequest) else ResourceRequest.from_mapping(resources)
        normalized_scheduler = scheduler if isinstance(scheduler, SchedulerRequest) else SchedulerRequest.from_mapping(scheduler)
        if environment is not None and not isinstance(environment, MappingABC):
            raise ExecutionSpecError("job environment must be a mapping")
        env = {str(key): str(value) for key, value in dict(environment or {}).items()}
        if any("\x00" in key or "\x00" in value for key, value in env.items()):
            raise ExecutionSpecError("job environment contains NUL")
        if not _is_autogmx_worker_command(words):
            raise ExecutionSpecError("JobSpec command must be a supported AutoGMX worker invocation")
        instance = str(execution_instance_id or uuid.uuid4())
        if not instance.strip():
            raise ExecutionSpecError("execution_instance_id must not be empty")
        object.__setattr__(self, "name", str(name))
        object.__setattr__(self, "working_directory", str(Path(working_directory)))
        object.__setattr__(self, "command", words)
        object.__setattr__(self, "resources", normalized_resources)
        object.__setattr__(self, "scheduler", normalized_scheduler)
        object.__setattr__(
            self,
            "environment",
            _execution_metadata(dict(sorted(env.items())), "job environment"),
        )
        object.__setattr__(self, "stdout", str(stdout) if stdout else None)
        object.__setattr__(self, "stderr", str(stderr) if stderr else None)
        object.__setattr__(self, "execution_instance_id", instance)
        object.__setattr__(self, "project_config", str(project_config) if project_config else None)
        object.__setattr__(self, "stage", str(stage) if stage else None)
        object.__setattr__(self, "job_id", str(job_id) if job_id else None)
        object.__setattr__(self, "metadata", _execution_metadata(metadata, "job metadata"))

    def to_dict(self, *, include_job_id: bool = True) -> dict[str, Any]:
        payload = {
            "name": self.name,
            "working_directory": self.working_directory,
            "command": list(self.command),
            "resources": self.resources.to_dict(),
            "scheduler": self.scheduler.to_dict(),
            "environment": dict(sorted(self.environment.items())),
            "stdout": self.stdout,
            "stderr": self.stderr,
            "execution_instance_id": self.execution_instance_id,
            "project_config": self.project_config,
            "stage": self.stage,
            "metadata": _jsonable(self.metadata),
        }
        if include_job_id:
            payload["job_id"] = self.job_id
        return payload

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "JobSpec":
        if not isinstance(value, MappingABC):
            raise ExecutionSpecError("job specification must be a mapping")
        return cls(
            name=value.get("name", ""),
            working_directory=value.get("working_directory", "."),
            command=value.get("command", ()),
            resources=value.get("resources"),
            scheduler=value.get("scheduler"),
            environment=value.get("environment"),
            stdout=value.get("stdout"),
            stderr=value.get("stderr"),
            execution_instance_id=value.get("execution_instance_id"),
            project_config=value.get("project_config"),
            stage=value.get("stage"),
            job_id=value.get("job_id"),
            metadata=value.get("metadata"),
        )

    @property
    def digest(self) -> str:
        return _digest(self.to_dict(include_job_id=False))


@dataclass(frozen=True, init=False)
class ExecutionPlan:
    """Scheduler-independent plan derived from scientific config + profile."""

    project_id: str
    execution_instance_id: str
    stages: tuple[str, ...]
    scheduler_mode: str
    resume_policy: str
    dependency_plan: tuple[Mapping[str, Any], ...]
    required_capabilities: tuple[str, ...]
    metadata: Mapping[str, Any]

    def __init__(
        self,
        project_id: str,
        execution_instance_id: str,
        stages: Sequence[str],
        scheduler_mode: str = "auto",
        resume_policy: str = "checkpoint",
        dependency_plan: Sequence[Mapping[str, Any]] | None = None,
        required_capabilities: Sequence[str] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        if not str(project_id).strip() or not str(execution_instance_id).strip():
            raise ExecutionSpecError("project_id and execution_instance_id are required")
        normalized_stages = tuple(str(item) for item in stages if str(item).strip())
        if not normalized_stages:
            raise ExecutionSpecError("execution plan must contain at least one stage")
        mode = str(scheduler_mode or "auto").lower()
        if mode not in {"auto", "local", "slurm"}:
            raise ExecutionSpecError(f"unsupported scheduler mode: {mode}")
        policy = str(resume_policy or "checkpoint").lower()
        if policy not in {"checkpoint", "never", "restart", "auto"}:
            raise ExecutionSpecError(f"unsupported resume policy: {policy}")
        object.__setattr__(self, "project_id", str(project_id))
        object.__setattr__(self, "execution_instance_id", str(execution_instance_id))
        object.__setattr__(self, "stages", normalized_stages)
        object.__setattr__(self, "scheduler_mode", mode)
        object.__setattr__(self, "resume_policy", policy)
        if dependency_plan is not None and any(not isinstance(item, MappingABC) for item in dependency_plan):
            raise ExecutionSpecError("dependency_plan entries must be mappings")
        object.__setattr__(self, "dependency_plan", tuple(_execution_metadata(item, "dependency_plan entry") for item in (dependency_plan or ())))
        object.__setattr__(self, "required_capabilities", tuple(str(item) for item in (required_capabilities or ())))
        object.__setattr__(self, "metadata", _execution_metadata(metadata, "execution plan metadata"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "execution_instance_id": self.execution_instance_id,
            "stages": list(self.stages),
            "scheduler_mode": self.scheduler_mode,
            "resume_policy": self.resume_policy,
            "dependency_plan": _jsonable(list(self.dependency_plan)),
            "required_capabilities": list(self.required_capabilities),
            "metadata": _jsonable(self.metadata),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ExecutionPlan":
        if not isinstance(value, MappingABC):
            raise ExecutionSpecError("execution plan must be a mapping")
        return cls(
            project_id=value.get("project_id", ""),
            execution_instance_id=value.get("execution_instance_id", ""),
            stages=value.get("stages", ()),
            scheduler_mode=value.get("scheduler_mode", "auto"),
            resume_policy=value.get("resume_policy", "checkpoint"),
            dependency_plan=value.get("dependency_plan"),
            required_capabilities=value.get("required_capabilities"),
            metadata=value.get("metadata"),
        )

    @property
    def digest(self) -> str:
        return _digest(self.to_dict())


@dataclass(frozen=True)
class SubmissionResult:
    """Result of one scheduler submission attempt.

    ``ambiguous=True`` is fail-closed: the caller must reconcile externally and
    must not automatically retry because the scheduler may have accepted the
    job even though its response could not be parsed.
    """

    backend: str
    job_id: str | None = None
    status: str = "FAILED"
    return_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    submitted_at: str = field(default_factory=_utc_now)
    ambiguous: bool = False
    diagnostic: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "backend", _required_string(self.backend, "backend"))
        object.__setattr__(self, "job_id", _optional_string(self.job_id, "job_id"))
        object.__setattr__(self, "status", _required_string(self.status, "status"))
        object.__setattr__(self, "return_code", _optional_return_code(self.return_code))
        object.__setattr__(self, "stdout", _required_string(self.stdout, "stdout"))
        object.__setattr__(self, "stderr", _required_string(self.stderr, "stderr"))
        object.__setattr__(self, "submitted_at", _required_string(self.submitted_at, "submitted_at"))
        object.__setattr__(self, "ambiguous", _required_boolean(self.ambiguous, "ambiguous"))
        object.__setattr__(self, "diagnostic", _optional_string(self.diagnostic, "diagnostic"))
        object.__setattr__(self, "raw", _execution_metadata(self.raw, "submission raw payload"))

    @property
    def success(self) -> bool:
        return bool(self.job_id) and self.status == "SUBMITTED" and not self.ambiguous

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "job_id": self.job_id,
            "status": self.status,
            "return_code": self.return_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "submitted_at": self.submitted_at,
            "ambiguous": self.ambiguous,
            "diagnostic": self.diagnostic,
            "raw": _jsonable(self.raw),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SubmissionResult":
        if not isinstance(value, MappingABC):
            raise ExecutionSpecError("submission result must be a mapping")
        return cls(
            backend=value.get("backend", ""),
            job_id=value.get("job_id"),
            status=value.get("status", "FAILED"),
            return_code=value.get("return_code"),
            stdout=value.get("stdout", ""),
            stderr=value.get("stderr", ""),
            submitted_at=value.get("submitted_at", _utc_now()),
            ambiguous=value.get("ambiguous", False),
            diagnostic=value.get("diagnostic"),
            raw=value.get("raw", {}),
        )


@dataclass(frozen=True)
class SchedulerStatus:
    job_id: str
    state: str
    backend: str
    native_state: str | None = None
    reason: str | None = None
    exit_code: str | None = None
    stdout: str = ""
    stderr: str = ""
    observed_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        object.__setattr__(self, "job_id", _required_string(self.job_id, "job_id"))
        state = _required_string(self.state, "state")
        object.__setattr__(self, "backend", _required_string(self.backend, "backend"))
        object.__setattr__(self, "native_state", _optional_string(self.native_state, "native_state"))
        object.__setattr__(self, "reason", _optional_string(self.reason, "reason"))
        object.__setattr__(self, "exit_code", _optional_string(self.exit_code, "exit_code"))
        object.__setattr__(self, "stdout", _required_string(self.stdout, "stdout"))
        object.__setattr__(self, "stderr", _required_string(self.stderr, "stderr"))
        object.__setattr__(self, "observed_at", _required_string(self.observed_at, "observed_at"))
        normalized = (state or "UNKNOWN").upper()
        if normalized not in SCHEDULER_STATES:
            normalized = "UNKNOWN"
        object.__setattr__(self, "state", normalized)

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "state": self.state,
            "backend": self.backend,
            "native_state": self.native_state,
            "reason": self.reason,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "observed_at": self.observed_at,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "SchedulerStatus":
        if not isinstance(value, MappingABC):
            raise ExecutionSpecError("scheduler status must be a mapping")
        return cls(
            job_id=value.get("job_id", ""),
            state=value.get("state", "UNKNOWN"),
            backend=value.get("backend", ""),
            native_state=value.get("native_state"),
            reason=value.get("reason"),
            exit_code=value.get("exit_code"),
            stdout=value.get("stdout", ""),
            stderr=value.get("stderr", ""),
            observed_at=value.get("observed_at", _utc_now()),
        )


@dataclass(frozen=True)
class CancelResult:
    backend: str
    job_id: str
    cancelled: bool
    ambiguous: bool = False
    return_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    diagnostic: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "backend", _required_string(self.backend, "backend"))
        object.__setattr__(self, "job_id", _required_string(self.job_id, "job_id"))
        object.__setattr__(self, "cancelled", _required_boolean(self.cancelled, "cancelled"))
        object.__setattr__(self, "ambiguous", _required_boolean(self.ambiguous, "ambiguous"))
        object.__setattr__(self, "return_code", _optional_return_code(self.return_code))
        object.__setattr__(self, "stdout", _required_string(self.stdout, "stdout"))
        object.__setattr__(self, "stderr", _required_string(self.stderr, "stderr"))
        object.__setattr__(self, "diagnostic", _optional_string(self.diagnostic, "diagnostic"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "job_id": self.job_id,
            "cancelled": self.cancelled,
            "ambiguous": self.ambiguous,
            "return_code": self.return_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "diagnostic": self.diagnostic,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CancelResult":
        if not isinstance(value, MappingABC):
            raise ExecutionSpecError("cancel result must be a mapping")
        return cls(
            backend=value.get("backend", ""),
            job_id=value.get("job_id", ""),
            cancelled=value.get("cancelled", False),
            ambiguous=value.get("ambiguous", False),
            return_code=value.get("return_code"),
            stdout=value.get("stdout", ""),
            stderr=value.get("stderr", ""),
            diagnostic=value.get("diagnostic"),
        )


class DuplicateSubmissionError(RuntimeError):
    """An active AutoGMX execution already owns a scheduler submission."""


_IS_WINDOWS = os.name == "nt"
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259
_ERROR_ACCESS_DENIED = 5
_ERROR_INVALID_PARAMETER = 87


def _win32_process_exit_code(pid: int) -> tuple[int | None, int | None, bool]:
    """Return an exit code, Win32 error, and whether the process was opened."""

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    open_process.restype = wintypes.HANDLE
    get_exit_code_process = kernel32.GetExitCodeProcess
    get_exit_code_process.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    get_exit_code_process.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    handle = open_process(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None, int(ctypes.get_last_error()), False
    try:
        exit_code = wintypes.DWORD()
        ctypes.set_last_error(0)
        if not get_exit_code_process(handle, ctypes.byref(exit_code)):
            return None, int(ctypes.get_last_error()), True
        return int(exit_code.value), None, True
    finally:
        # A failed close must not turn a successful liveness probe into a
        # stale-lock decision, but every successfully opened handle is closed.
        try:
            close_handle(handle)
        except (OSError, ValueError):
            pass


def _windows_process_alive(pid: int) -> bool:
    """Probe a Windows PID without delivering a console/control signal."""

    if pid > 0xFFFFFFFF:
        return False
    try:
        exit_code, error_code, process_opened = _win32_process_exit_code(pid)
    except Exception:
        # Liveness uncertainty must never authorize removing another owner's
        # submission lock.
        return True
    if not process_opened and error_code == _ERROR_INVALID_PARAMETER:
        return False
    if error_code is not None:
        # Access denied explicitly proves neither death nor abandonment.  The
        # same fail-closed rule is safest for unexpected Win32 probe failures.
        return True
    return exit_code == _STILL_ACTIVE


def _owner_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if _IS_WINDOWS:
        return _windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # The process exists but belongs to another user.  Do not remove a
        # lock we cannot prove to be abandoned.
        return True
    except OSError:
        return False
    return True


def _process_creation_time(pid: int) -> float:
    """Return a cross-process PID-reuse discriminator or fail closed."""

    try:
        import psutil
        return float(psutil.Process(int(pid)).create_time())
    except Exception as exc:  # noqa: BLE001 - uncertainty cannot prove ownership
        raise RuntimeError(f"cannot verify local process creation identity: {exc}") from exc


def _terminate_owned_local_process(pid: int) -> None:
    """Terminate a process already verified by PID and creation time."""

    try:
        import psutil
        psutil.Process(int(pid)).terminate()
    except Exception as exc:  # noqa: BLE001 - surfaced as cancel failure
        raise RuntimeError(f"cannot terminate verified local worker: {exc}") from exc


def execution_metadata_path(root: Path | str) -> Path:
    return Path(root) / ".autogmx-control" / "execution.json"


def read_authoritative_execution(
    root: Path | str, *, check_local_liveness: bool = True,
) -> dict[str, Any] | None:
    path = execution_metadata_path(root)
    if not path.is_file():
        return None
    try:
        if path.stat().st_size > 2 * 1024 * 1024:
            raise RuntimeError("authoritative execution metadata exceeds size limit")
        with path.open("rb") as handle:
            raw = handle.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise RuntimeError("authoritative execution metadata exceeds size limit")
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("authoritative execution metadata is malformed") from exc
    return _validate_authoritative_execution(payload, check_local_liveness=check_local_liveness)


_AUTHORITY_STATES = frozenset({
    "SUBMITTING", "UNKNOWN_OUTCOME", "SUBMITTED", "PENDING", "RUNNING",
    "COMPLETED", "SUCCEEDED", "FAILED", "CANCELLED", "TIMEOUT",
    "PREEMPTED", "RECONCILIATION_REQUIRED",
})
_HEX_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_SLURM_JOB_ID = re.compile(r"^[0-9]+$")
_LOCAL_JOB_ID = re.compile(r"^local-([1-9][0-9]*)-[0-9a-f]{12}$")


def _valid_execution_identity(value: Any) -> str:
    text = str(value or "")
    if not text or len(text) > 256 or any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise RuntimeError("authoritative execution identity is invalid")
    return text


def _valid_utc_timestamp(value: Any, label: str) -> str:
    text = str(value or "")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(f"authoritative execution {label} is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise RuntimeError(f"authoritative execution {label} must be UTC")
    return text


def _parse_utc_timestamp(value: Any, label: str) -> datetime:
    text = _valid_utc_timestamp(value, label)
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _validate_authoritative_execution(
    payload: Any, *, check_local_liveness: bool = False,
) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("schema_version") != 2:
        raise RuntimeError("authoritative execution metadata has an unsupported schema")
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RuntimeError("authoritative execution metadata is not JSON-safe") from exc
    if len(encoded) > 2 * 1024 * 1024:
        raise RuntimeError("authoritative execution metadata exceeds size limit")
    instance = _valid_execution_identity(payload.get("execution_instance_id"))
    scheduler = str(payload.get("scheduler") or "").lower()
    backend = str(payload.get("backend") or "").lower()
    if scheduler not in {"local", "slurm"} or backend != scheduler:
        raise RuntimeError("authoritative execution scheduler/backend mismatch")
    state = str(payload.get("state") or "").upper()
    if state not in _AUTHORITY_STATES:
        raise RuntimeError("authoritative execution state is unsupported")
    project_id = _valid_execution_identity(payload.get("project_id"))
    plan_digest = str(payload.get("execution_plan_digest") or "")
    spec_digest = str(payload.get("job_spec_digest") or "")
    if not _HEX_DIGEST.fullmatch(plan_digest) or not _HEX_DIGEST.fullmatch(spec_digest):
        raise RuntimeError("authoritative execution plan/spec digest is invalid")
    started = _parse_utc_timestamp(payload.get("submission_started_at"), "submission_started_at")
    updated = _parse_utc_timestamp(payload.get("updated_at"), "updated_at")
    if updated < started:
        raise RuntimeError("authoritative execution timestamps are inconsistent")
    job_id = payload.get("job_id")
    submission = payload.get("submission")
    if not isinstance(submission, dict):
        raise RuntimeError("authoritative execution submission evidence is malformed")
    requires_job = state in {"SUBMITTED", "PENDING", "RUNNING", "COMPLETED", "SUCCEEDED", "CANCELLED", "TIMEOUT", "PREEMPTED", "RECONCILIATION_REQUIRED"}
    if requires_job and job_id is None:
        raise RuntimeError("active authoritative execution lacks a canonical job identity")
    if job_id is not None:
        if scheduler == "slurm" and not _SLURM_JOB_ID.fullmatch(str(job_id or "")):
            raise RuntimeError("authoritative Slurm execution lacks a canonical job ID")
        match = _LOCAL_JOB_ID.fullmatch(str(job_id or "")) if scheduler == "local" else None
        if scheduler == "local":
            raw = submission.get("raw")
            if not match or not isinstance(raw, MappingABC) or raw.get("pid") != int(match.group(1)):
                raise RuntimeError("authoritative local execution lacks a matching process identity")
            if check_local_liveness and state in {"SUBMITTED", "PENDING", "RUNNING"} and not _owner_alive(int(match.group(1))):
                raise RuntimeError("authoritative local execution process is not live; reconciliation is required")
        if submission.get("job_id") != job_id or submission.get("backend") != backend:
            raise RuntimeError("authoritative execution submission/job linkage mismatch")
        if submission.get("execution_instance_id") != instance or submission.get("project_id") != project_id:
            raise RuntimeError("authoritative execution submission identity mismatch")
        if submission.get("scheduler") != scheduler:
            raise RuntimeError("authoritative execution submission scheduler mismatch")
        accepted = submission.get("accepted_evidence")
        if not isinstance(accepted, MappingABC):
            raise RuntimeError("authoritative accepted-job repair evidence is missing")
        for key, expected in (
            ("execution_instance_id", instance), ("project_id", project_id),
            ("scheduler", scheduler), ("execution_plan_digest", plan_digest),
            ("job_spec_digest", spec_digest),
        ):
            if accepted.get(key) != expected:
                raise RuntimeError(f"authoritative accepted-job evidence {key} mismatch")
        if not isinstance(accepted.get("execution_plan"), MappingABC) or not isinstance(accepted.get("job_spec"), MappingABC):
            raise RuntimeError("authoritative accepted-job plan/spec evidence is missing")
    if state == "FAILED" and job_id is None:
        if submission.get("status") != "FAILED" or submission.get("ambiguous") is not False:
            raise RuntimeError("failed authority lacks proof that no job was accepted")
    return dict(payload)


def validate_authoritative_execution(
    payload: Any, *, check_local_liveness: bool = False,
) -> dict[str, Any]:
    """Public authoritative validator shared by provenance publication."""

    return _validate_authoritative_execution(payload, check_local_liveness=check_local_liveness)


def admit_worker_execution(
    root: Path | str,
    execution_instance_id: str,
    *,
    scheduler_job_id: str | None = None,
    local_owner_token: str | None = None,
    config_path: Path | str | None = None,
    stage: str | None = None,
    resume: bool | None = None,
) -> dict[str, Any]:
    """Bind a compute worker to the immutable submitted execution owner."""

    root = Path(root)
    requested = _valid_execution_identity(execution_instance_id)
    authority = read_authoritative_execution(root, check_local_liveness=False)
    if authority is None:
        raise RuntimeError("worker execution has no authoritative submission")
    if authority["execution_instance_id"] != requested:
        raise RuntimeError("worker execution identity does not match authoritative submission")
    # A local child (and, on a fast cluster, a Slurm allocation) can begin
    # after backend acceptance but before the submit node publishes the
    # canonical job ID.  Wait only for this exact fenced attempt; any owner or
    # state change still fails closed.
    deadline = time.monotonic() + 10.0
    while authority["state"] == "SUBMITTING" and time.monotonic() < deadline:
        time.sleep(0.05)
        observed = read_authoritative_execution(root, check_local_liveness=False)
        if observed is None or observed["execution_instance_id"] != requested:
            raise RuntimeError("worker execution owner changed during submission")
        authority = observed
    if authority["state"] not in {"SUBMITTED", "PENDING", "RUNNING"}:
        raise RuntimeError(f"worker execution owner is not active: {authority['state']}")
    accepted = authority.get("submission", {}).get("accepted_evidence", {})
    job_spec = accepted.get("job_spec") if isinstance(accepted, MappingABC) else None
    if not isinstance(job_spec, MappingABC):
        raise RuntimeError("worker execution lacks an admitted JobSpec")
    expected_config = str(job_spec.get("project_config") or "")
    if config_path is None or not expected_config:
        raise RuntimeError("worker project config binding is missing")
    if Path(expected_config).expanduser().resolve() != Path(config_path).expanduser().resolve():
        raise RuntimeError("worker project config does not match admitted JobSpec")
    expected_stage = str(job_spec.get("stage") or "")
    if not stage or str(stage) != expected_stage:
        raise RuntimeError("worker stage does not match admitted JobSpec")
    command = [str(item) for item in job_spec.get("command", ())]
    expected_resume = "--resume" in command
    if resume is None or bool(resume) != expected_resume:
        raise RuntimeError("worker resume mode does not match admitted JobSpec")
    if authority["scheduler"] == "slurm":
        observed_job = str(scheduler_job_id or "").strip()
        if not observed_job or observed_job != authority["job_id"]:
            raise RuntimeError("worker scheduler job identity does not match authoritative submission")
        local_pid = None
        local_created = None
    else:
        match = _LOCAL_JOB_ID.fullmatch(str(authority.get("job_id") or ""))
        raw = authority.get("submission", {}).get("raw", {})
        expected_token = str(raw.get("owner_token") or "") if isinstance(raw, MappingABC) else ""
        if not match or int(match.group(1)) != os.getpid():
            raise RuntimeError("local worker PID does not match authoritative submission")
        if not expected_token or str(local_owner_token or "") != expected_token:
            raise RuntimeError("local worker owner token does not match authoritative submission")
        local_pid = os.getpid()
        local_created = _process_creation_time(local_pid)

    control = root / ".autogmx-control"
    control.mkdir(parents=True, exist_ok=True)
    workers = control / "workers"
    workers.mkdir(parents=True, exist_ok=True)
    path = workers / (hashlib.sha256(requested.encode("utf-8")).hexdigest() + ".json")
    payload = {
        "schema_version": 1,
        "execution_instance_id": requested,
        "project_id": authority["project_id"],
        "scheduler": authority["scheduler"],
        "job_id": authority["job_id"],
        "config_path": str(Path(config_path).expanduser().resolve()),
        "stage": str(stage),
        "resume": bool(resume),
        "local_pid": local_pid,
        "local_created": local_created,
        "local_owner_token": str(local_owner_token or "") if local_pid else None,
        "admitted_at": _utc_now(),
    }
    encoded = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    try:
        descriptor = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise RuntimeError("worker handoff metadata is malformed") from exc
        frozen = (
            "execution_instance_id", "project_id", "scheduler", "job_id",
            "config_path", "stage", "resume", "local_pid", "local_created",
            "local_owner_token",
        )
        if any(existing.get(key) != payload[key] for key in frozen):
            raise RuntimeError("worker handoff is owned by another execution")
        return authority
    try:
        os.write(descriptor, encoded)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return authority


def transition_worker_execution(
    root: Path | str,
    execution_instance_id: str,
    state: str,
) -> dict[str, Any]:
    """Publish a worker lifecycle transition without changing its owner."""

    root = Path(root)
    requested = _valid_execution_identity(execution_instance_id)
    target = str(state).upper()
    if target not in {"RUNNING", "COMPLETED", "FAILED"}:
        raise RuntimeError(f"unsupported worker execution transition: {target}")
    with execution_submission_lock(root):
        authority = read_authoritative_execution(root, check_local_liveness=False)
        if authority is None or authority["execution_instance_id"] != requested:
            raise RuntimeError("worker execution owner changed during workflow")
        return record_authoritative_execution(
            root,
            execution_instance_id=requested,
            project_id=authority["project_id"],
            scheduler=authority["scheduler"],
            backend=authority["backend"],
            job_id=authority["job_id"],
            state=target,
            submission={"worker": {"state": target, "updated_at": _utc_now()}},
            execution_plan_digest=authority["execution_plan_digest"],
            job_spec_digest=authority["job_spec_digest"],
            lock_held=True,
        )


@contextmanager
def execution_submission_lock(
    root: Path | str,
    *,
    stale_after_seconds: float = 3600.0,
):
    """Acquire a cross-process exclusive lock for submit/reconciliation.

    The lock is intentionally tiny and only protects metadata admission.  The
    existing project lock remains responsible for workflow process ownership.

    A process crash can leave the marker file behind because ``O_EXCL`` is not
    a lease.  The marker includes the owner PID and timestamp; a marker whose
    owner is demonstrably dead (or whose malformed contents are older than the
    lease) is removed and admission is retried.  A live owner is never
    removed, even when the age threshold has elapsed.
    """

    root = Path(root)
    control = root / ".autogmx-control"
    control.mkdir(parents=True, exist_ok=True)
    lock_path = control / "execution-submit.lock"
    reclaim_path = control / "execution-submit.reclaim"
    lease_seconds = max(0.0, float(stale_after_seconds))
    local_host = socket.gethostname()

    def _marker(path: Path) -> dict[str, Any]:
        try:
            if path.stat().st_size > 4096:
                raise DuplicateSubmissionError("submission lock ownership exceeds size limit")
            with path.open("rb") as handle:
                raw = handle.read(4097)
            if len(raw) > 4096:
                raise DuplicateSubmissionError("submission lock ownership exceeds size limit")
            payload = json.loads(raw.decode("utf-8"))
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DuplicateSubmissionError("submission lock ownership is malformed") from exc
        if not isinstance(payload, dict) or payload.get("schema_version") != 2:
            raise DuplicateSubmissionError("submission lock ownership is malformed")
        if not str(payload.get("lock_id") or "") or not str(payload.get("hostname") or ""):
            raise DuplicateSubmissionError("submission lock ownership is incomplete")
        try:
            pid = int(payload.get("pid", 0))
            created = float(payload.get("created_at", 0.0))
        except (TypeError, ValueError) as exc:
            raise DuplicateSubmissionError("submission lock ownership is malformed") from exc
        if pid <= 0 or created <= 0:
            raise DuplicateSubmissionError("submission lock ownership is malformed")
        return payload

    def _stale(path: Path) -> tuple[bool, dict[str, Any]]:
        payload = _marker(path)
        pid = int(payload["pid"])
        created = float(payload["created_at"])
        if payload["hostname"] != local_host:
            return False, payload
        try:
            age = max(0.0, time.time() - (created or path.stat().st_mtime))
        except OSError:
            return False, payload
        if pid and _owner_alive(pid):
            return False, payload
        # A well-formed, same-host marker whose PID is proven dead is safe to
        # reclaim immediately. ``lease_seconds`` remains accepted for API
        # compatibility but never overrides foreign/unknown-owner fail-close.
        return True, payload

    lock_id = uuid.uuid4().hex
    marker = {
        "pid": os.getpid(), "hostname": local_host, "lock_id": lock_id,
        "created_at": time.time(), "schema_version": 2,
    }

    def _create_marker() -> int:
        if reclaim_path.exists():
            raise DuplicateSubmissionError("submission lock reclamation is in progress")
        descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(descriptor, (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8"))
        os.fsync(descriptor)
        if reclaim_path.exists():
            os.close(descriptor)
            current = _marker(lock_path)
            if current.get("lock_id") == lock_id:
                lock_path.unlink()
            raise DuplicateSubmissionError("submission lock reclamation won admission")
        return descriptor

    descriptor: int | None = None
    try:
        descriptor = _create_marker()
    except FileExistsError as exc:
        stale, observed = _stale(lock_path)
        if not stale:
            raise DuplicateSubmissionError("another AutoGMX submission is being admitted") from exc
        reclaim_descriptor: int | None = None
        reclaim_id = uuid.uuid4().hex
        owns_reclaim = False
        quarantine = control / f"execution-submit.stale.{uuid.uuid4().hex}"
        try:
            reclaim_descriptor = os.open(str(reclaim_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            reclaim_marker = {**marker, "reclaim_id": reclaim_id}
            os.write(reclaim_descriptor, (json.dumps(reclaim_marker, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(reclaim_descriptor)
            owns_reclaim = True
            os.replace(lock_path, quarantine)
            moved = _marker(quarantine)
            if moved.get("lock_id") != observed.get("lock_id"):
                if not lock_path.exists():
                    os.replace(quarantine, lock_path)
                raise DuplicateSubmissionError("submission lock changed during reclamation")
            try:
                descriptor = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError as create_exc:
                raise DuplicateSubmissionError("another submitter won stale-lock reclamation") from create_exc
            os.write(descriptor, (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8"))
            os.fsync(descriptor)
            quarantine.unlink()
        except FileExistsError as reclaim_exc:
            raise DuplicateSubmissionError("another submitter is reclaiming the submission lock") from reclaim_exc
        finally:
            if reclaim_descriptor is not None:
                os.close(reclaim_descriptor)
            if owns_reclaim:
                try:
                    current_reclaim = _marker(reclaim_path)
                    if current_reclaim.get("reclaim_id") == reclaim_id:
                        reclaim_path.unlink()
                except FileNotFoundError:
                    pass
    if descriptor is None:
        raise DuplicateSubmissionError("another AutoGMX submission is being admitted")
    try:
        yield
    finally:
        os.close(descriptor)
        try:
            current = _marker(lock_path)
            if current.get("lock_id") == lock_id:
                lock_path.unlink()
        except FileNotFoundError:
            pass


def record_authoritative_execution(
    root: Path | str,
    *,
    execution_instance_id: str,
    scheduler: str,
    job_id: str | None,
    state: str,
    submission: Mapping[str, Any] | None = None,
    execution_plan_digest: str | None = None,
    job_spec_digest: str | None = None,
    project_id: str | None = None,
    backend: str | None = None,
    submission_started_at: str | None = None,
    workflow_state: str | None = None,
    lock_held: bool = False,
) -> dict[str, Any]:
    """Publish authority under the same admission lock as runtime provenance.

    Callers already holding ``execution_submission_lock(root)`` must explicitly
    pass ``lock_held=True`` and retain ownership through this call. Standalone
    writers acquire it before reading current authority, not just at replace.
    """

    if not lock_held:
        with execution_submission_lock(root):
            return record_authoritative_execution(
                root, execution_instance_id=execution_instance_id,
                scheduler=scheduler, job_id=job_id, state=state,
                submission=submission, execution_plan_digest=execution_plan_digest,
                job_spec_digest=job_spec_digest, project_id=project_id, backend=backend,
                submission_started_at=submission_started_at,
                workflow_state=workflow_state, lock_held=True,
            )

    root = Path(root)
    current = read_authoritative_execution(root)
    new_state = str(state).upper()
    scheduler_value = str(scheduler).lower()
    if current is None and new_state != "SUBMITTING":
        raise DuplicateSubmissionError("authoritative execution must begin with a SUBMITTING fence")
    if current:
        same = current["execution_instance_id"] == str(execution_instance_id)
        if not same and new_state != "SUBMITTING":
            raise DuplicateSubmissionError("authoritative execution instance transition mismatch")
        if not same and current["state"] not in {"FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED"}:
            raise DuplicateSubmissionError(f"prior execution requires reconciliation: {current['state']}")
        if same:
            transitions = {
                "SUBMITTING": {"SUBMITTING", "SUBMITTED", "UNKNOWN_OUTCOME", "FAILED"},
                "UNKNOWN_OUTCOME": {"UNKNOWN_OUTCOME"},
                "SUBMITTED": {"SUBMITTED", "PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED", "RECONCILIATION_REQUIRED", "SUCCEEDED"},
                "PENDING": {"PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED", "RECONCILIATION_REQUIRED", "SUCCEEDED"},
                "RUNNING": {"RUNNING", "COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED", "RECONCILIATION_REQUIRED", "SUCCEEDED"},
                "COMPLETED": {"COMPLETED", "RECONCILIATION_REQUIRED", "SUCCEEDED", "FAILED"},
                "RECONCILIATION_REQUIRED": {"RECONCILIATION_REQUIRED", "SUCCEEDED", "FAILED"},
                "FAILED": {"FAILED"}, "CANCELLED": {"CANCELLED"},
                "TIMEOUT": {"TIMEOUT"}, "PREEMPTED": {"PREEMPTED"},
                "SUCCEEDED": {"SUCCEEDED"},
            }
            if new_state not in transitions.get(current["state"], set()):
                raise DuplicateSubmissionError(
                    f"invalid authoritative transition {current['state']} -> {new_state}"
                )
            for key, supplied in (
                ("scheduler", scheduler_value), ("backend", str(backend or scheduler_value).lower()),
                ("execution_plan_digest", execution_plan_digest), ("job_spec_digest", job_spec_digest),
                ("project_id", project_id),
            ):
                if supplied is not None and current.get(key) != supplied:
                    raise DuplicateSubmissionError(f"authoritative execution {key} transition mismatch")
            if current.get("job_id") is not None:
                if str(job_id or "") != current["job_id"]:
                    raise DuplicateSubmissionError("authoritative canonical job identity is frozen")
                current_submission = current.get("submission") or {}
                supplied_submission = dict(submission or {})
                for key in ("job_id", "backend", "execution_instance_id", "project_id", "scheduler", "raw"):
                    if key in supplied_submission and supplied_submission[key] != current_submission.get(key):
                        raise DuplicateSubmissionError(f"authoritative submission owner {key} is frozen")
    submission_payload = dict((current or {}).get("submission") or {})
    submission_payload.update(dict(submission or {}))
    if job_id:
        submission_payload.update({
            "execution_instance_id": str(execution_instance_id),
            "project_id": str(project_id or (current or {}).get("project_id") or ""),
            "scheduler": scheduler_value,
        })
    payload = {
        "schema_version": 2,
        "execution_instance_id": str(execution_instance_id),
        "project_id": str(project_id or (current or {}).get("project_id") or ""),
        "scheduler": scheduler_value,
        "backend": str(backend or (current or {}).get("backend") or scheduler_value).lower(),
        "job_id": str(job_id) if job_id else None,
        "state": new_state,
        "execution_plan_digest": execution_plan_digest or (current or {}).get("execution_plan_digest"),
        "job_spec_digest": job_spec_digest or (current or {}).get("job_spec_digest"),
        "submission_started_at": submission_started_at or (current or {}).get("submission_started_at") or _utc_now(),
        "workflow_state": str(workflow_state).upper() if workflow_state else None,
        "submission": submission_payload,
        "updated_at": _utc_now(),
    }
    payload = _validate_authoritative_execution(payload)
    path = execution_metadata_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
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
    return payload


class SchedulerBackend(ABC):
    """Unified backend contract used by local and cluster execution."""

    name = "backend"

    @abstractmethod
    def validate_environment(self) -> dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    def render(self, job_spec: JobSpec) -> str:
        raise NotImplementedError

    @abstractmethod
    def submit(self, job_spec: JobSpec) -> SubmissionResult:
        raise NotImplementedError

    @abstractmethod
    def status(self, job_id: str) -> SchedulerStatus:
        raise NotImplementedError

    @abstractmethod
    def cancel(self, job_id: str) -> CancelResult:
        raise NotImplementedError


class LocalBackend(SchedulerBackend):
    """Run the AutoGMX worker directly while retaining the JobSpec contract."""

    name = "local"

    def __init__(
        self, *, popen: Callable[..., subprocess.Popen[Any]] | None = None,
        owner_root: Path | str | None = None,
    ) -> None:
        self._popen = popen or subprocess.Popen
        self._processes: dict[str, subprocess.Popen[Any]] = {}
        self._owner_root = Path(owner_root).resolve() if owner_root is not None else None

    def validate_environment(self) -> dict[str, Any]:
        return {"status": "PASS", "backend": self.name}

    def render(self, job_spec: JobSpec) -> str:
        _require_worker_job_spec(job_spec)
        command = " ".join(shlex.quote(word) for word in job_spec.command)
        return f"cd {shlex.quote(job_spec.working_directory)} && {command}\n"

    def submit(self, job_spec: JobSpec) -> SubmissionResult:
        _require_worker_job_spec(job_spec)
        stdout_handle = None
        stderr_handle = None
        working_directory = Path(job_spec.working_directory).expanduser().resolve()

        def _output_path(value: str) -> Path:
            path = Path(value).expanduser()
            return path if path.is_absolute() else working_directory / path

        try:
            if job_spec.stdout:
                stdout_path = _output_path(job_spec.stdout)
                stdout_path.parent.mkdir(parents=True, exist_ok=True)
                stdout_handle = open(stdout_path, "ab")
            else:
                # ``submit`` returns immediately and status uses ``poll``;
                # nobody drains a pipe later.  DEVNULL is deterministic and
                # prevents a chatty worker from blocking on a full pipe.
                stdout_handle = subprocess.DEVNULL
            if job_spec.stderr:
                stderr_path = _output_path(job_spec.stderr)
                stderr_path.parent.mkdir(parents=True, exist_ok=True)
                stderr_handle = open(stderr_path, "ab")
            else:
                stderr_handle = subprocess.DEVNULL
            owner_token = str(
                job_spec.environment.get("AUTOGMX_LOCAL_OWNER_TOKEN")
                or uuid.uuid4().hex
            )
            process = self._popen(
                list(job_spec.command),
                cwd=str(working_directory),
                env={
                    **os.environ, **dict(job_spec.environment),
                    "AUTOGMX_LOCAL_OWNER_TOKEN": owner_token,
                },
                stdout=stdout_handle,
                stderr=stderr_handle,
                start_new_session=True,
            )
        except OSError as exc:
            for handle in (stdout_handle, stderr_handle):
                if hasattr(handle, "close"):
                    handle.close()
            return SubmissionResult(
                backend=self.name, status="FAILED", return_code=127,
                diagnostic=str(exc), stderr=str(exc),
            )
        finally:
            for handle in (stdout_handle, stderr_handle):
                if handle not in (subprocess.PIPE, subprocess.STDOUT, None) and hasattr(handle, "close"):
                    try:
                        handle.close()
                    except OSError:
                        pass
        job_id = f"local-{process.pid}-{uuid.uuid4().hex[:12]}"
        self._processes[job_id] = process
        return SubmissionResult(
            backend=self.name, job_id=job_id, status="SUBMITTED", return_code=0,
            raw={"pid": process.pid, "owner_token": owner_token},
        )

    def status(self, job_id: str) -> SchedulerStatus:
        process = self._processes.get(str(job_id))
        if process is None:
            return SchedulerStatus(str(job_id), "UNKNOWN", self.name, reason="job id is not owned by this backend")
        code = process.poll()
        if code is None:
            return SchedulerStatus(str(job_id), "RUNNING", self.name)
        return SchedulerStatus(
            str(job_id), "COMPLETED" if code == 0 else "FAILED", self.name,
            exit_code=str(code),
        )

    def cancel(self, job_id: str) -> CancelResult:
        process = self._processes.get(str(job_id))
        if process is None:
            if self._owner_root is None:
                return CancelResult(self.name, str(job_id), False, diagnostic="unknown local job id")
            try:
                authority = read_authoritative_execution(
                    self._owner_root, check_local_liveness=False,
                )
                if authority is None or authority.get("job_id") != str(job_id):
                    raise RuntimeError("local job is not the authoritative execution owner")
                match = _LOCAL_JOB_ID.fullmatch(str(job_id))
                raw = authority.get("submission", {}).get("raw", {})
                token = str(raw.get("owner_token") or "") if isinstance(raw, MappingABC) else ""
                if not match or not token:
                    raise RuntimeError("local execution owner identity is incomplete")
                pid = int(match.group(1))
                handoff_path = self._owner_root / ".autogmx-control" / "workers" / (
                    hashlib.sha256(authority["execution_instance_id"].encode("utf-8")).hexdigest() + ".json"
                )
                handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
                if (
                    handoff.get("execution_instance_id") != authority["execution_instance_id"]
                    or handoff.get("job_id") != str(job_id)
                    or handoff.get("local_pid") != pid
                    or handoff.get("local_owner_token") != token
                ):
                    raise RuntimeError("local worker handoff ownership mismatch")
                if _process_creation_time(pid) != float(handoff.get("local_created")):
                    raise RuntimeError("local worker PID was recycled")
                _terminate_owned_local_process(pid)
            except Exception as exc:  # noqa: BLE001 - cancellation fails closed
                return CancelResult(self.name, str(job_id), False, diagnostic=str(exc))
            return CancelResult(self.name, str(job_id), True, return_code=0)
        if process.poll() is not None:
            return CancelResult(self.name, str(job_id), False, diagnostic="job already exited")
        try:
            if os.name != "nt" and getattr(process, "pid", None):
                try:
                    os.killpg(os.getpgid(process.pid), 15)
                except (ProcessLookupError, PermissionError, OSError):
                    process.terminate()
            else:
                process.terminate()
        except OSError as exc:
            return CancelResult(self.name, str(job_id), False, diagnostic=str(exc))
        return CancelResult(self.name, str(job_id), True, return_code=0)


@dataclass(frozen=True)
class _CommandResult:
    return_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


class SlurmBackend(SchedulerBackend):
    """Authoritative Slurm adapter for one AutoGMX worker JobSpec."""

    name = "slurm"

    def __init__(
        self,
        *,
        sbatch: str = "sbatch",
        squeue: str = "squeue",
        sacct: str = "sacct",
        scancel: str = "scancel",
        timeout_seconds: float = 30.0,
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self.sbatch = sbatch
        self.squeue = squeue
        self.sacct = sacct
        self.scancel = scancel
        try:
            timeout = float(timeout_seconds)
        except (TypeError, ValueError) as exc:
            raise ExecutionSpecError("Slurm command timeout must be a finite positive number") from exc
        if not 0 < timeout <= 300 or timeout == float("inf"):
            raise ExecutionSpecError("Slurm command timeout must be between 0 and 300 seconds")
        self.timeout_seconds = timeout
        self._runner = runner or subprocess.run

    def validate_environment(self) -> dict[str, Any]:
        tools = {name: getattr(self, name) for name in ("sbatch", "squeue", "sacct", "scancel")}
        missing = [name for name, command in tools.items() if shutil.which(command) is None and not Path(command).is_file()]
        return {
            "status": "PASS" if not missing else "REQUIRED/MISSING",
            "backend": self.name,
            "tools": tools,
            "missing": missing,
        }

    def _command(self, command: Sequence[str], *, input_text: str | None = None) -> _CommandResult:
        try:
            completed = self._runner(
                list(command), input=input_text, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=self.timeout_seconds, check=False, shell=False,
            )
            return _CommandResult(
                int(getattr(completed, "returncode", 1)),
                str(getattr(completed, "stdout", "") or ""),
                str(getattr(completed, "stderr", "") or ""),
            )
        except subprocess.TimeoutExpired as exc:
            return _CommandResult(124, str(getattr(exc, "stdout", "") or ""), str(getattr(exc, "stderr", "") or ""), True)
        except OSError as exc:
            return _CommandResult(127, "", str(exc))

    @staticmethod
    def _time_text(seconds: int | None) -> str | None:
        if seconds is None:
            return None
        total_seconds = int(seconds)
        hours, remainder = divmod(total_seconds, 3600)
        minutes, secs = divmod(remainder, 60)
        if hours < 100:
            return f"{hours:02d}:{minutes:02d}:{secs:02d}"
        days, hours = divmod(hours, 24)
        return f"{days}-{hours:02d}:{minutes:02d}:{secs:02d}"

    def render(self, job_spec: JobSpec) -> str:
        _require_worker_job_spec(job_spec)
        resources = job_spec.resources
        scheduler = job_spec.scheduler
        job_name = _slurm_directive_value(job_spec.name, "job name")
        working_directory = _slurm_working_directory(job_spec.working_directory)
        # Validate every extra before selecting GPU semantics so a mutated
        # profile cannot hide a malformed or unsupported GPU directive.
        validated_extra_options = tuple(
            _validate_slurm_extra_option(option) for option in scheduler.extra_options
        )
        configured_gpu_options = [
            option for option in validated_extra_options
            if _custom_gpu_option_count(option) is not None
        ]
        if scheduler.gpu_resource_style != "custom" and configured_gpu_options:
            raise ExecutionSpecError("GPU resource options require gpu_resource_style=custom")
        # Slurm recognizes directives only before the first executable shell
        # statement.  Keep this header contiguous and delay all shell code.
        lines = ["#!/usr/bin/env bash", f"# AutoGMX JobSpec {job_spec.digest}"]
        lines.append(f"#SBATCH --job-name={job_name}")
        lines.append(f"#SBATCH --chdir={_slurm_directive_value(working_directory, 'working directory')}")
        lines.append(f"#SBATCH --nodes={resources.nodes}")
        lines.append(f"#SBATCH --ntasks={resources.mpi_ranks}")
        lines.append(f"#SBATCH --cpus-per-task={resources.omp_threads}")
        if resources.gpu_count:
            if scheduler.gpu_resource_style == "gpus":
                lines.append(f"#SBATCH --gpus={resources.gpu_count}")
            elif scheduler.gpu_resource_style == "gpus-per-node":
                lines.append(f"#SBATCH --gpus-per-node={resources.gpu_count}")
            elif scheduler.gpu_resource_style == "gres":
                lines.append(f"#SBATCH --gres=gpu:{resources.gpu_count}")
            else:
                if len(configured_gpu_options) != 1:
                    raise ExecutionSpecError(
                        "custom GPU style requires exactly one allow-listed GPU resource option"
                    )
                if _custom_gpu_option_count(configured_gpu_options[0]) != resources.gpu_count:
                    raise ExecutionSpecError("custom GPU resource option contradicts gpu_count")
        elif scheduler.gpu_resource_style == "custom" and any(
            _custom_gpu_option_count(option) is not None for option in configured_gpu_options
        ):
            raise ExecutionSpecError("custom GPU resource option requires a positive gpu_count")
        if resources.memory_mb:
            lines.append(f"#SBATCH --mem={resources.memory_mb}M")
        walltime = self._time_text(resources.walltime_seconds)
        if walltime:
            lines.append(f"#SBATCH --time={walltime}")
        if scheduler.partition and scheduler.queue and scheduler.partition != scheduler.queue:
            raise ExecutionSpecError("partition and queue must agree when both are requested")
        for option, value in (
            ("partition", scheduler.partition or scheduler.queue),
            ("account", scheduler.account),
            ("qos", scheduler.qos),
            ("constraint", scheduler.constraint),
            ("reservation", scheduler.reservation),
        ):
            if value:
                lines.append(f"#SBATCH --{option}={_slurm_directive_value(value, option)}")
        if job_spec.stdout:
            stdout_path = _slurm_log_path(job_spec.stdout, "stdout", working_directory)
            lines.append(f"#SBATCH --output={_slurm_directive_value(stdout_path, 'stdout')}")
        if job_spec.stderr:
            stderr_path = _slurm_log_path(job_spec.stderr, "stderr", working_directory)
            lines.append(f"#SBATCH --error={_slurm_directive_value(stderr_path, 'stderr')}")
        for extra in validated_extra_options:
            # Extra options are advanced profile values.  They are restricted
            # to one validated directive token; execution-affecting wrappers
            # such as --wrap and --export remain forbidden.
            lines.append(f"#SBATCH {extra}")
        # All directives above must remain before these executable statements.
        lines.append("set -Eeuo pipefail")
        for key, value in sorted(job_spec.environment.items()):
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ExecutionSpecError(f"invalid environment variable name: {key!r}")
            _validate_slurm_value(value, f"environment variable {key}")
            lines.append(f"export {key}={shlex.quote(value)}")
        lines.append(f"cd {shlex.quote(working_directory)}")
        for word in job_spec.command:
            _validate_slurm_value(word, "worker command argument")
        lines.append("exec " + " ".join(shlex.quote(word) for word in job_spec.command))
        return "\n".join(lines) + "\n"

    @staticmethod
    def parse_job_id(output: str) -> str | None:
        """Parse parsable and human-readable sbatch output."""

        lines = [line.strip() for line in str(output or "").splitlines() if line.strip()]
        if len(lines) != 1:
            return None
        candidate = lines[0]
        match = re.fullmatch(r"([0-9]+)(?:;[^\s;]+)?", candidate)
        if match:
            return match.group(1)
        match = re.fullmatch(r"Submitted batch job\s+([0-9]+)", candidate, re.IGNORECASE)
        return match.group(1) if match else None

    def submit(self, job_spec: JobSpec) -> SubmissionResult:
        _require_worker_job_spec(job_spec)
        if job_spec.scheduler.scheduler not in {"auto", "slurm"}:
            return SubmissionResult(self.name, status="FAILED", return_code=2, diagnostic="JobSpec scheduler is not Slurm")
        rendered = self.render(job_spec)
        result = self._command([self.sbatch, "--parsable"], input_text=rendered)
        job_id = self.parse_job_id(result.stdout)
        if result.timed_out:
            return SubmissionResult(
                self.name, status="AMBIGUOUS", return_code=result.return_code,
                stdout=result.stdout, stderr=result.stderr, ambiguous=True,
                diagnostic="sbatch timed out; submission outcome is unknown",
                raw={"rendered": rendered},
            )
        if result.return_code != 0:
            return SubmissionResult(
                self.name, status="FAILED", return_code=result.return_code,
                stdout=result.stdout, stderr=result.stderr,
                diagnostic="sbatch failed", raw={"rendered": rendered},
            )
        if not job_id:
            return SubmissionResult(
                self.name, status="AMBIGUOUS", return_code=result.return_code,
                stdout=result.stdout, stderr=result.stderr, ambiguous=True,
                diagnostic="sbatch returned success but no canonical job id was parsed",
                raw={"rendered": rendered},
            )
        return SubmissionResult(
            self.name, job_id=job_id, status="SUBMITTED", return_code=0,
            stdout=result.stdout, stderr=result.stderr, raw={"rendered": rendered},
        )

    @staticmethod
    def normalize_state(native: str | None) -> str:
        text = str(native or "").strip().upper()
        if not text:
            return "UNKNOWN"
        # Slurm may append a reason/flag, e.g. RUNNING+ or CANCELLED by 0.
        base = text.split()[0].split("+")[0].split("|")[0].rstrip("*")
        mapping = {
            # Pending/configuring states.
            "PD": "PENDING", "PENDING": "PENDING", "CF": "PENDING",
            "CONFIGURING": "PENDING", "RQ": "PENDING", "REQUEUED": "PENDING",
            "RF": "PENDING", "RESIZING": "PENDING", "RV": "PENDING",
            # Active states.  Completing is still workflow-active until the
            # worker publishes and the status reconciler verifies outputs.
            "R": "RUNNING", "RUNNING": "RUNNING", "CG": "RUNNING",
            "COMPLETING": "RUNNING", "RS": "RUNNING", "RESIZING": "RUNNING",
            "S": "RUNNING", "SUSPENDED": "RUNNING", "ST": "RUNNING",
            # Terminal success.
            "CD": "COMPLETED", "COMPLETED": "COMPLETED",
            # Terminal failure/administrative outcomes.
            "F": "FAILED", "FAILED": "FAILED", "BF": "FAILED",
            "BOOT_FAIL": "FAILED", "NF": "FAILED", "NODE_FAIL": "FAILED",
            "OOM": "FAILED", "OUT_OF_MEMORY": "FAILED", "SE": "FAILED",
            "SPECIAL_EXIT": "FAILED", "UG": "FAILED", "REVOKED": "FAILED",
            "CA": "CANCELLED", "CANCELLED": "CANCELLED", "DL": "CANCELLED",
            "DEADLINE": "CANCELLED", "SI": "CANCELLED", "SIGNALING": "CANCELLED",
            "TO": "TIMEOUT", "TIMEOUT": "TIMEOUT",
            "PR": "PREEMPTED", "PREEMPTED": "PREEMPTED",
        }
        return mapping.get(base, "UNKNOWN")

    @staticmethod
    def _parse_squeue_output(output: str) -> tuple[str | None, str | None, None]:
        lines = [item.strip() for item in str(output or "").splitlines() if item.strip()]
        if len(lines) != 1:
            return None, None, None
        fields = lines[0].split("|")
        if len(fields) != 2:
            return None, None, None
        state, reason = fields
        return state.strip() or None, reason.strip() or None, None

    @staticmethod
    def _parse_sacct_output(
        output: str,
        job_id: str,
    ) -> tuple[str | None, None, str | None]:
        """Parse ``JobIDRaw|State|ExitCode`` and legacy compact rows.

        ``--allocations`` normally suppresses ``.batch``/``.extern`` rows,
        but exact JobIDRaw selection keeps the parser safe when a site wrapper
        ignores that option.  Ambiguous job-array aggregates are deliberately
        left UNKNOWN instead of reporting one task as the whole array.
        """

        rows: list[tuple[str | None, str, str]] = []
        malformed = False
        for raw_line in str(output or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if "|" in line:
                fields = [field.strip() for field in line.split("|")]
                if len(fields) == 2:
                    row_job_id, state, exit_code = None, fields[0], fields[1]
                elif len(fields) == 3:
                    # A three-column ``--parsable2`` row is identified evidence.
                    # An empty JobIDRaw is malformed, never a compact legacy row.
                    if not fields[0]:
                        malformed = True
                        continue
                    row_job_id, state, exit_code = fields[0], fields[1], fields[2]
                else:
                    malformed = True
                    continue
            else:
                # Whitespace compatibility is only for rows that contained no
                # pipe at all.  A malformed pipe-delimited row must never be
                # reinterpreted as trustworthy compact evidence.
                fields = line.split()
                if len(fields) == 2:
                    row_job_id, state, exit_code = None, fields[0], fields[1]
                elif len(fields) == 3:
                    row_job_id, state, exit_code = fields[0], fields[1], fields[2]
                else:
                    malformed = True
                    continue
            if not state or not re.fullmatch(r"\d+:\d+", exit_code):
                malformed = True
                continue
            rows.append((row_job_id, state, exit_code))

        if malformed:
            return None, None, None
        canonical = str(job_id).strip()
        exact = [row for row in rows if row[0] == canonical]
        if len(exact) == 1:
            _, state, exit_code = exact[0]
            return state, None, exit_code
        if len(rows) == 1 and rows[0][0] is None:
            _, state, exit_code = rows[0]
            return state, None, exit_code
        return None, None, None

    def status(self, job_id: str) -> SchedulerStatus:
        canonical = str(job_id).strip()
        if not canonical:
            return SchedulerStatus("", "UNKNOWN", self.name, reason="empty job id")
        result = self._command([self.squeue, "--noheader", "--jobs", canonical, "--format=%T|%R"])
        native, reason, exit_code = self._parse_squeue_output(result.stdout)
        if result.return_code == 0 and native:
            return SchedulerStatus(canonical, self.normalize_state(native), self.name, native, reason, exit_code, result.stdout, result.stderr)
        # Completed jobs leave squeue.  sacct is best-effort and unknown is
        # retained as UNKNOWN instead of being treated as a failure.
        accounting = self._command([
            self.sacct, "--noheader", "--parsable2", "--jobs", canonical,
            "--format=JobIDRaw,State,ExitCode", "--allocations",
        ])
        native, reason, exit_code = self._parse_sacct_output(accounting.stdout, canonical)
        if accounting.return_code == 0 and native:
            return SchedulerStatus(canonical, self.normalize_state(native), self.name, native, reason, exit_code, accounting.stdout, accounting.stderr)
        return SchedulerStatus(
            canonical, "UNKNOWN", self.name, native_state=None,
            reason="scheduler state unavailable", stdout=result.stdout + accounting.stdout,
            stderr=result.stderr + accounting.stderr,
        )

    def cancel(self, job_id: str) -> CancelResult:
        canonical = str(job_id).strip()
        if not canonical or not re.fullmatch(r"[0-9]+(?:_[0-9]+)?", canonical):
            return CancelResult(self.name, canonical, False, return_code=2, diagnostic="invalid Slurm job id")
        result = self._command([self.scancel, canonical])
        if result.timed_out:
            return CancelResult(
                self.name, canonical, False, ambiguous=True,
                return_code=result.return_code, stdout=result.stdout, stderr=result.stderr,
                diagnostic="scancel timed out; cancellation outcome is unknown",
            )
        return CancelResult(
            self.name, canonical, result.return_code == 0,
            return_code=result.return_code, stdout=result.stdout,
            stderr=result.stderr, diagnostic=None if result.return_code == 0 else "scancel failed",
        )


def backend_for_scheduler(
    scheduler: str,
    *,
    local: LocalBackend | None = None,
    slurm: SlurmBackend | None = None,
) -> SchedulerBackend:
    """Resolve an explicit scheduler, allowing local fallback only for auto."""

    kind = str(scheduler or "auto").lower()
    local_backend = local or LocalBackend()
    slurm_backend = slurm or SlurmBackend()
    if kind == "local":
        return local_backend
    if kind == "slurm":
        validation = slurm_backend.validate_environment()
        if validation.get("status") != "PASS":
            raise ExecutionSpecError("Slurm is explicitly requested but unavailable")
        return slurm_backend
    if kind != "auto":
        raise ExecutionSpecError(f"unsupported scheduler: {kind}")
    if slurm_backend.validate_environment().get("status") == "PASS":
        return slurm_backend
    return local_backend


__all__ = [
    "CancelResult",
    "DuplicateSubmissionError",
    "ExecutionPlan",
    "ExecutionSpecError",
    "JobSpec",
    "LocalBackend",
    "ResourceRequest",
    "SCHEDULER_STATES",
    "SchedulerBackend",
    "SchedulerRequest",
    "SchedulerStatus",
    "SlurmBackend",
    "SubmissionResult",
    "admit_worker_execution",
    "backend_for_scheduler",
    "execution_metadata_path",
    "execution_submission_lock",
    "read_authoritative_execution",
    "record_authoritative_execution",
    "transition_worker_execution",
    "validate_authoritative_execution",
    "normalize_memory_mb",
    "normalize_walltime_seconds",
]
