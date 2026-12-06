"""GROMACS 2020+ runtime capability profile and probes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from config.version_policy import extract_gromacs_version, gromacs_release_year
from ..runner import CommandRunner
from ..errors import DependencyError


def _field(text: str, name: str) -> str | None:
    match = re.search(rf"(?im)^\s*{re.escape(name)}\s*:\s*(.+?)\s*$", text)
    return match.group(1).strip() if match else None


def _flag_present(help_text: str, flag: str) -> bool:
    name = str(flag).lstrip("-")
    # GROMACS renders boolean switches as ``-[no]append`` in both the
    # synopsis and detailed option list.  The executable still accepts
    # ``-append``/``-noappend``; capability detection must recognize the
    # documented bracket notation as well as ordinary ``-cpi``-style flags.
    return bool(re.search(
        rf"(?<!\w)-(?:\[no\])?{re.escape(name)}(?:\s|,|\]|$)",
        help_text,
    ))


def _enabled_field(value: str | None) -> bool | None:
    if value is None:
        return None
    # Native builds can report e.g. "enabled (version CP2K version 2026.2)".
    normalized = value.split("(", 1)[0].strip().lower()
    if normalized in {"enabled", "yes", "on", "true"}:
        return True
    if normalized in {"disabled", "no", "off", "false", "none"}:
        return False
    return None


@dataclass(frozen=True)
class GromacsCapabilities:
    version: str
    release_year: int
    executable: str = "gmx"
    precision: str | None = None
    mpi_library: str | None = None
    gpu_backend: str | None = None
    commands: Mapping[str, bool] = field(default_factory=dict)
    mdrun_flags: Mapping[str, bool] = field(default_factory=dict)
    mdp: Mapping[str, bool] = field(default_factory=dict)
    qmmm_cp2k: bool | None = None
    raw_version_output: str = ""

    @classmethod
    def parse(
        cls,
        version_output: str,
        *,
        executable: str = "gmx",
        commands_help: str = "",
        mdrun_help: str = "",
    ) -> "GromacsCapabilities":
        version = extract_gromacs_version(version_output)
        year = gromacs_release_year(version)
        if version is None or year is None or year < 2020:
            raise ValueError("A labelled GROMACS 2020+ version is required for capability detection")
        gpu = _field(version_output, "GPU support")
        gpu_backend = None if not gpu or gpu.lower() in {"disabled", "none", "no"} else gpu
        known_commands = (
            "dssp", "do_dssp", "hbond", "hbond-legacy", "convert-trj",
            "trjconv", "convert-tpr", "check", "genion", "insert-molecules",
        )
        command_map = {
            name: bool(re.search(rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9_-])", commands_help))
            for name in known_commands
        }
        # Help probing is authoritative.  When it is unavailable, preserve
        # only the stable commands needed to bootstrap a dry-run probe.
        if not commands_help:
            for name in ("trjconv", "convert-tpr", "check", "genion", "insert-molecules"):
                command_map[name] = True
            command_map["do_dssp"] = year < 2024
            command_map["dssp"] = year >= 2024
            command_map["hbond-legacy"] = year >= 2024
            command_map["hbond"] = True
            command_map["convert-trj"] = year >= 2024
        flags = {
            name: _flag_present(mdrun_help, f"-{name}") if mdrun_help else True
            for name in ("nb", "pme", "bonded", "update", "gpu_id", "cpi", "append", "cpt")
        }
        if gpu_backend is None:
            for name in ("nb", "pme", "bonded", "update", "gpu_id"):
                flags[name] = False
        cp2k = _field(version_output, "CP2K QM/MM support") or _field(
            version_output, "CP2K support",
        )
        return cls(
            version=version,
            release_year=year,
            executable=str(executable),
            precision=_field(version_output, "Precision"),
            mpi_library=_field(version_output, "MPI library"),
            gpu_backend=gpu_backend,
            commands=command_map,
            mdrun_flags=flags,
            mdp={
                "c_rescale": year >= 2021,
                "mass_repartition_factor": year >= 2024,
            },
            qmmm_cp2k=_enabled_field(cp2k),
            raw_version_output=version_output,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "release_year": self.release_year,
            "executable": self.executable,
            "precision": self.precision,
            "mpi_library": self.mpi_library,
            "gpu_backend": self.gpu_backend,
            "commands": dict(self.commands),
            "mdrun_flags": dict(self.mdrun_flags),
            "mdp": dict(self.mdp),
            "qmmm_cp2k": self.qmmm_cp2k,
        }


def probe_gromacs_capabilities(
    runner: CommandRunner,
    executable: str,
) -> GromacsCapabilities:
    """Probe version/help without assuming that every new command is present."""
    version = runner.run([executable, "--version"], cwd=runner.log_dir)
    if not getattr(version, "output_complete", True):
        raise DependencyError("COMMAND_OUTPUT_INCOMPLETE: GROMACS version probe")
    commands = runner.run(
        [executable, "help", "commands"], cwd=runner.log_dir, allow_failure=True,
    )
    mdrun = runner.run(
        [executable, "mdrun", "-h"], cwd=runner.log_dir, allow_failure=True,
    )
    if not all(getattr(probe, "output_complete", True) for probe in (commands, mdrun)):
        raise DependencyError("COMMAND_OUTPUT_INCOMPLETE: GROMACS help probe")
    return GromacsCapabilities.parse(
        version.stdout + version.stderr,
        executable=executable,
        commands_help=(commands.stdout + commands.stderr) if commands.returncode == 0 else "",
        mdrun_help=(mdrun.stdout + mdrun.stderr) if mdrun.returncode == 0 else "",
    )


def capabilities_from_environment(environment: Mapping[str, Any]) -> dict[str, Any] | None:
    version = environment.get("gromacs_version")
    year = gromacs_release_year(str(version or ""))
    if year is None or year < 2020:
        return None
    gpu = str(environment.get("gromacs_gpu_support") or "").strip()
    return {
        "version": str(version),
        "release_year": year,
        "executable": str(environment.get("gromacs_executable") or "gmx"),
        "gpu_backend": None if gpu.lower() in {"", "disabled", "none", "no"} else gpu,
        "commands": {},
        "mdrun_flags": {},
        "mdp": {
            "c_rescale": year >= 2021,
            "mass_repartition_factor": year >= 2024,
        },
        "qmmm_cp2k": None,
    }


def write_capability_report(capabilities: Mapping[str, Any], path: Path) -> Path:
    import json

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(dict(capabilities), indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    return path
