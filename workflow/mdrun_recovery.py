"""Pure classification and command planning for safe mdrun recovery."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Mapping, Sequence


_GMX_EXECUTABLE = re.compile(r"gmx(?:_mpi)?(?:\.exe)?", re.IGNORECASE)
_MPI_LAUNCHER = re.compile(r"mpi(?:run|exec)(?:\.exe)?", re.IGNORECASE)
_CUFFT_MARKER = re.compile(r"\bcufft(?:\b|_)", re.IGNORECASE)
_CUFFT_EXEC_FAILED = re.compile(r"\bcufft_exec_failed\b", re.IGNORECASE)
_CUFFT_ERROR_CODE_6 = re.compile(
    r"\bcufft\b(?:(?!\n\s*\n)[\s\S]){0,200}?"
    r"\berror\s+code\s*(?::|=)?\s*6\b",
    re.IGNORECASE,
)
_R2C_EXECUTION_FAILURE = re.compile(
    r"\br2c\s+(?:execution\s+fail(?:ed|ure)|transform\s+failed)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MdrunFallback:
    """One immutable, checkpoint-backed mdrun fallback attempt."""

    level: int
    label: str
    command: tuple[str, ...]
    environment: tuple[tuple[str, str], ...]
    checkpoint: Path | None
    archive_before_run: bool = False


def _executable_name(argument: str) -> str:
    return re.split(r"[\\/]", str(argument).strip())[-1]


def _is_gmx_mdrun_command(command: Sequence[str]) -> bool:
    arguments = [str(part).strip() for part in command]
    if len(arguments) < 2:
        return False
    first_name = _executable_name(arguments[0])
    if _GMX_EXECUTABLE.fullmatch(first_name):
        return arguments[1].lower() == "mdrun"
    if len(arguments) < 5 or not _MPI_LAUNCHER.fullmatch(first_name):
        return False
    return bool(
        arguments[1].lower() in {"-np", "-n"}
        and re.fullmatch(r"[1-9]\d*", arguments[2])
        and _GMX_EXECUTABLE.fullmatch(_executable_name(arguments[3]))
        and arguments[4].lower() == "mdrun"
    )


def is_cufft_execution_failure(command: Sequence[str], message: str) -> bool:
    """Return whether a real ``gmx mdrun`` hit a precise cuFFT execution fault."""
    failure_text = str(message or "")
    if not _is_gmx_mdrun_command(command):
        return False
    if _CUFFT_EXEC_FAILED.search(failure_text):
        return True
    if _CUFFT_ERROR_CODE_6.search(failure_text):
        return True
    return bool(
        _CUFFT_MARKER.search(failure_text)
        and _R2C_EXECUTION_FAILURE.search(failure_text)
    )


def _single_option_value(command: Sequence[str], option: str) -> str | None:
    indexes = [index for index, part in enumerate(command) if part == option]
    if len(indexes) != 1 or indexes[0] + 1 >= len(command):
        return None
    value = str(command[indexes[0] + 1])
    return value if value and not value.startswith("-") else None


def _is_local_file_stem(stem: str) -> bool:
    if stem in {"", ".", ".."} or "/" in stem or "\\" in stem:
        return False
    path = Path(stem)
    return not path.is_absolute() and not path.drive and path.name == stem


def _without_continuation_options(command: Sequence[str]) -> list[str]:
    rewritten: list[str] = []
    index = 0
    while index < len(command):
        part = str(command[index])
        if part == "-cpi":
            index += 2
            continue
        if part == "-append":
            index += 1
            continue
        rewritten.append(part)
        index += 1
    return rewritten


def _replace_or_append_option(
    command: Sequence[str], option: str, value: str,
) -> list[str]:
    rewritten: list[str] = []
    replaced = False
    index = 0
    while index < len(command):
        part = str(command[index])
        if part == option:
            if not replaced:
                rewritten.extend((option, value))
                replaced = True
            index += 2
            continue
        rewritten.append(part)
        index += 1
    if not replaced:
        rewritten.extend((option, value))
    return rewritten


def _with_verified_continuation(
    command: Sequence[str], checkpoint_argument: str,
) -> tuple[str, ...]:
    return tuple([
        *_without_continuation_options(command),
        "-cpi", checkpoint_argument, "-append",
    ])


def plan_cufft_fallbacks(
    command: Sequence[str],
    cwd: Path,
    environment: Mapping[str, str],
    inherited_environment: Mapping[str, str] | None = None,
) -> tuple[MdrunFallback, ...]:
    """Plan checkpoint-backed fallbacks without reading process-global state.

    ``environment`` contains explicit per-command overrides.  When it omits
    ``GMX_CUDA_GRAPH``, ``inherited_environment`` supplies the parent-process
    value solely to decide whether disabling graphs is a distinct first step.
    Explicit command values always take precedence.
    """
    stem = _single_option_value(command, "-deffnm")
    if stem is None or not _is_local_file_stem(stem):
        return ()

    checkpoint_argument = f"{stem}.cpt"
    checkpoint = Path(cwd) / checkpoint_argument
    try:
        if not checkpoint.is_file() or checkpoint.stat().st_size <= 0:
            return ()
    except OSError:
        return ()

    fallback_environment = dict(environment)
    if "GMX_CUDA_GRAPH" in fallback_environment:
        graphs_value = fallback_environment["GMX_CUDA_GRAPH"]
    else:
        graphs_value = (inherited_environment or {}).get("GMX_CUDA_GRAPH")
    graphs_enabled = str(graphs_value or "").strip() == "1"
    fallback_environment["GMX_CUDA_GRAPH"] = "0"
    frozen_environment = tuple(fallback_environment.items())

    base_command = _without_continuation_options(command)
    continuation_command = _with_verified_continuation(
        base_command, checkpoint_argument,
    )
    plans: list[MdrunFallback] = []
    if graphs_enabled:
        plans.append(MdrunFallback(
            level=1,
            label="disable CUDA Graphs",
            command=continuation_command,
            environment=frozen_environment,
            checkpoint=checkpoint,
        ))

    cpu_pme_command = base_command
    for option, value in (
        ("-nb", "gpu"),
        ("-pme", "cpu"),
        ("-bonded", "cpu"),
        ("-update", "cpu"),
    ):
        cpu_pme_command = _replace_or_append_option(
            cpu_pme_command, option, value,
        )
    plans.append(MdrunFallback(
        level=2,
        label="GPU nonbonded with CPU PME/bonded/update",
        command=_with_verified_continuation(
            cpu_pme_command, checkpoint_argument,
        ),
        environment=frozen_environment,
        checkpoint=checkpoint,
    ))
    return tuple(plans)


def plan_cufft_startup_fallbacks(
    command: Sequence[str],
    cwd: Path,
    environment: Mapping[str, str],
    inherited_environment: Mapping[str, str] | None = None,
) -> tuple[MdrunFallback, ...]:
    """Plan safe from-start fallbacks for a cuFFT failure before any checkpoint.

    A first-run ``mdrun`` can fail before GROMACS has written ``.cpt``.  In
    that case a checkpoint continuation is impossible, but a retry is still
    safe when the caller has proven this invocation was clean before launch
    and archives every partial output before each retry.  The returned plans
    deliberately contain no ``-cpi``/``-append`` options.
    """
    stem = _single_option_value(command, "-deffnm")
    if stem is None or not _is_local_file_stem(stem):
        return ()
    # Never turn an explicitly requested continuation into a from-start run.
    if "-cpi" in command or "-append" in command:
        return ()
    checkpoint = Path(cwd) / f"{stem}.cpt"
    try:
        if checkpoint.is_file() and checkpoint.stat().st_size > 0:
            return ()
    except OSError:
        return ()

    fallback_environment = dict(environment)
    if "GMX_CUDA_GRAPH" in fallback_environment:
        graphs_value = fallback_environment["GMX_CUDA_GRAPH"]
    else:
        graphs_value = (inherited_environment or {}).get("GMX_CUDA_GRAPH")
    graphs_enabled = str(graphs_value or "").strip() == "1"
    fallback_environment["GMX_CUDA_GRAPH"] = "0"
    frozen_environment = tuple(fallback_environment.items())
    base_command = tuple(_without_continuation_options(command))

    plans: list[MdrunFallback] = []
    if graphs_enabled:
        plans.append(MdrunFallback(
            level=1,
            label="从头关闭 CUDA Graphs",
            command=base_command,
            environment=frozen_environment,
            checkpoint=None,
            archive_before_run=True,
        ))

    cpu_pme_command = list(base_command)
    for option, value in (
        ("-nb", "gpu"),
        ("-pme", "cpu"),
        ("-bonded", "cpu"),
        ("-update", "cpu"),
    ):
        cpu_pme_command = _replace_or_append_option(
            cpu_pme_command, option, value,
        )
    plans.append(MdrunFallback(
        level=2,
        label="从头使用 GPU 非键计算与 CPU PME/bonded/update",
        command=tuple(cpu_pme_command),
        environment=frozen_environment,
        checkpoint=None,
        archive_before_run=True,
    ))
    return tuple(plans)
