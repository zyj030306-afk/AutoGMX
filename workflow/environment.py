"""Runtime dependency discovery and reproducibility metadata."""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Mapping

from config.version_policy import MIN_GROMACS_YEAR, extract_gromacs_version, is_supported_gromacs_version

from . import wsl_backend

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

from .errors import DependencyError
from .runner import CommandRunner
from .state_machine.capabilities import GromacsCapabilities


OPTIONAL_TOOLS = (
    "antechamber", "acpype", "obabel", "MCPB.py", "tleap", "parmed",
    "g16", "g09", "xtb", "propka", "mkdssp", "gmx_MMPBSA",
)


def find_optional_tools(names: Iterable[str] = OPTIONAL_TOOLS) -> dict[str, str | None]:
    return {name: shutil.which(name) for name in names}

# Python-level dependencies worth recording, because "the source interpreter
# can import it" is not evidence that a packaged build can.  ``rdkit`` is
# required by the automatic ligand chemical-state resolution.
TRACKED_PYTHON_PACKAGES = ("rdkit", "MDAnalysis", "PySide6", "yaml")


def python_package_versions(names: Iterable[str] = TRACKED_PYTHON_PACKAGES) -> dict[str, str | None]:
    """Report installed versions without importing optional heavy modules."""
    import importlib.metadata
    import importlib.util

    versions: dict[str, str | None] = {}
    for name in names:
        if importlib.util.find_spec(name) is None:
            versions[name] = None
            continue
        try:
            versions[name] = importlib.metadata.version(name)
        except Exception:  # noqa: BLE001 - presence still matters if metadata is odd
            versions[name] = "unknown"
    return versions


def gromacs_topology_search_dirs(environment: dict[str, Any]) -> list[Path]:
    """Return auditable GMXLIB/data-prefix topology search directories."""
    candidates: list[Path] = []
    if os.environ.get("GMXLIB"):
        candidates.append(Path(os.environ["GMXLIB"]).expanduser())
    prefix = str(environment.get("gromacs_data_prefix") or "")
    if prefix:
        candidates.append(Path(prefix) / "share" / "gromacs" / "top")
    return list(dict.fromkeys(path.resolve() for path in candidates))


def find_gromacs_topology_entry(environment: dict[str, Any], name: str) -> Path | None:
    """Locate a force-field directory or solvent coordinate in known GROMACS data paths."""
    for directory in gromacs_topology_search_dirs(environment):
        candidate = directory / name
        if candidate.exists():
            return candidate
    return None


def find_gromacs(preferred: str | None = None) -> str | None:
    """Find serial or MPI GROMACS wrapper."""
    candidates = [preferred] if preferred else []
    candidates.extend(["gmx", "gmx_mpi", "gmx_d"])
    for candidate in candidates:
        if candidate and shutil.which(candidate):
            return candidate
    return None


def _merge_wsl_ligand_tools(data: dict[str, Any], config: Mapping[str, Any]) -> None:
    """On Windows, probe WSL for Linux-only ligand tools and merge availability.

    The Windows workflow keeps native GROMACS/GPU; AmberTools/ACPYPE/Open Babel are
    probed inside WSL2 and, if found, recorded so the preflight no longer reports
    them missing.  Any probing failure is captured, never propagated.
    """
    if not wsl_backend.should_use_wsl_for_ligand(config):
        return
    try:
        settings = wsl_backend.wsl_settings_from_config(config)
        status = wsl_backend.detect_wsl()
        distribution = None
        tools: dict[str, str | None] = {}
        if status.available:
            chosen = status.best_distribution(settings.distribution)
            distribution = chosen.name if chosen else None
            settings = replace(settings, distribution=distribution)
            tools = wsl_backend.detect_ligand_tools(settings)
            for tool, path in tools.items():
                if path and not data["optional_tools"].get(tool):
                    data["optional_tools"][tool] = f"wsl:{path}"
        data["wsl"] = {
            "available": status.available,
            "distribution": distribution,
            "version": next(
                (item.version for item in status.distributions if item.name == distribution), None,
            ),
            "conda_environment": settings.conda_environment if settings.conda_enabled else None,
            "ligand_tools": tools,
            "error": status.error,
        }
    except Exception as exc:  # noqa: BLE001 - WSL probing must never break inspection
        data["wsl"] = {"available": False, "error": str(exc)}


def inspect_environment(runner: CommandRunner, gmx_preferred: str | None = None, *,
                        require_gmx: bool = True, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Inspect GROMACS, optional tools and host information."""
    gmx = find_gromacs(gmx_preferred)
    gmx_version = None
    gromacs_data_prefix = None
    gromacs_gpu_support = None
    gromacs_capabilities = None
    if gmx:
        result = runner.run([gmx, "--version"], cwd=runner.log_dir)
        if not getattr(result, "output_complete", True):
            raise DependencyError("COMMAND_OUTPUT_INCOMPLETE: GROMACS version probe")
        text = result.stdout + result.stderr
        gmx_version = extract_gromacs_version(text) or (
            text.splitlines()[0] if text.splitlines() else "unknown"
        )
        prefix_match = re.search(r"^\s*Data prefix:\s*(.+?)\s*$", text, re.I | re.M)
        gromacs_data_prefix = prefix_match.group(1).strip() if prefix_match else None
        gpu_support_match = re.search(r"^\s*GPU support:\s*(.+?)\s*$", text, re.I | re.M)
        gromacs_gpu_support = gpu_support_match.group(1).strip() if gpu_support_match else None
        if not is_supported_gromacs_version(str(gmx_version)):
            raise DependencyError(
                f"GROMACS {gmx_version} is unsupported; AutoGMX requires GROMACS {MIN_GROMACS_YEAR} or newer"
            )
        commands_help_result = runner.run(
            [gmx, "help", "commands"], cwd=runner.log_dir, allow_failure=True,
        )
        mdrun_help_result = runner.run(
            [gmx, "mdrun", "-h"], cwd=runner.log_dir, allow_failure=True,
        )
        if not all(getattr(probe, "output_complete", True) for probe in
                   (commands_help_result, mdrun_help_result)):
            raise DependencyError("COMMAND_OUTPUT_INCOMPLETE: GROMACS help probe")
        gromacs_capabilities = GromacsCapabilities.parse(
            text,
            executable=gmx,
            commands_help=(
                commands_help_result.stdout + commands_help_result.stderr
                if commands_help_result.returncode == 0 else ""
            ),
            mdrun_help=(
                mdrun_help_result.stdout + mdrun_help_result.stderr
                if mdrun_help_result.returncode == 0 else ""
            ),
        ).to_dict()
    elif require_gmx:
        raise DependencyError(
            f"GROMACS was not detected. Install GROMACS {MIN_GROMACS_YEAR} or newer and ensure "
            "`gmx --version` (or `gmx_mpi --version`) works in this shell."
        )
    data: dict[str, Any] = {
        "gromacs_executable": gmx,
        "gromacs_version": gmx_version,
        "gromacs_data_prefix": gromacs_data_prefix,
        "gromacs_gpu_support": gromacs_gpu_support,
        "gromacs_capabilities": gromacs_capabilities,
        "python": sys.version.replace("\n", " "),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "optional_tools": find_optional_tools(),
        "python_packages": python_package_versions(),
    }
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        gpu = runner.run(
            [nvidia_smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            cwd=runner.log_dir, allow_failure=True,
        )
        data["gpu"] = (
            gpu.stdout.strip()
            if gpu.returncode == 0 and getattr(gpu, "output_complete", True)
            else "nvidia-smi query failed"
        )
    else:
        data["gpu"] = None
    if config is not None:
        _merge_wsl_ligand_tools(data, config)
    return data


def write_environment_report(data: dict[str, Any], path: Path) -> None:
    """Write dependency metadata as YAML."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if yaml is None:
        import json
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
