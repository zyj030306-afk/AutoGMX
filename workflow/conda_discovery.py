"""Discover an existing Conda/Mamba install and any environment with the tools.

The ligand tool chain (ACPYPE, AmberTools, Open Babel) may already be installed
under *any* Conda root (miniforge3 / miniconda3 / anaconda3 / /opt/conda / a
custom prefix) and in *any* environment — not only ``~/miniforge3`` /
``autogmx-ligand``. This module finds them so AutoGMX can reuse an existing
environment instead of creating a new one.

It is backend-agnostic: callers pass a ``run_bash(payload) -> (returncode,
stdout)`` callable that executes a bash snippet inside the target Linux (WSL,
SSH VM, or native), so the same discovery works everywhere.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Sequence

RunBash = Callable[[str], "tuple[int, str]"]

# Common Conda roots to probe when ``conda`` is not already on PATH.
CONDA_ROOT_CANDIDATES = (
    "~/miniforge3", "~/miniconda3", "~/mambaforge", "~/anaconda3",
    "/opt/conda", "/usr/local/miniconda", "/usr/local/anaconda3",
)
REQUIRED_LIGAND_TOOLS = ("acpype", "antechamber", "obabel")
OPTIONAL_LIGAND_TOOLS = ("parmchk2", "tleap")


@dataclass
class CondaEnvironment:
    name: str
    prefix: str
    tools: dict[str, str | None] = field(default_factory=dict)

    def has(self, required: Sequence[str] = REQUIRED_LIGAND_TOOLS) -> bool:
        return all(self.tools.get(tool) for tool in required)

    def present(self) -> list[str]:
        return [tool for tool, path in self.tools.items() if path]


@dataclass
class CondaScan:
    conda_base: str | None
    environments: list[CondaEnvironment] = field(default_factory=list)
    error: str | None = None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def discover_conda_base(run_bash: RunBash) -> str | None:
    """Return the Conda base prefix (conda on PATH, else a known root), or None."""
    _rc, out = run_bash("command -v conda >/dev/null 2>&1 && conda info --base 2>/dev/null || true")
    base = _last_line(out)
    if base.startswith("/"):
        return base
    probe = (
        'for r in ' + " ".join(CONDA_ROOT_CANDIDATES) + '; do '
        'if [ -f "$r/etc/profile.d/conda.sh" ]; then echo "$r"; break; fi; done'
    )
    _rc, out = run_bash(probe)
    base = _last_line(out)
    return base if base.startswith("/") else None


def list_environments(run_bash: RunBash, conda_base: str) -> list[CondaEnvironment]:
    """List all Conda environments under ``conda_base`` (base + envs/*)."""
    payload = f'source "{conda_base}/etc/profile.d/conda.sh" 2>/dev/null && conda env list --json'
    _rc, out = run_bash(payload)
    start = out.find("{")
    if start < 0:
        return []
    try:
        data = json.loads(out[start:])
    except (ValueError, json.JSONDecodeError):
        return []
    environments: list[CondaEnvironment] = []
    for prefix in data.get("envs", []):
        prefix = str(prefix).rstrip("/")
        name = "base" if prefix == str(conda_base).rstrip("/") else prefix.rsplit("/", 1)[-1]
        environments.append(CondaEnvironment(name=name, prefix=prefix))
    return environments


def environment_tools(run_bash: RunBash, conda_base: str, env_prefix: str,
                      tools: Sequence[str]) -> dict[str, str | None]:
    """Return {tool: absolute-path-or-None} inside the given environment."""
    checks = " ; ".join(f'echo "{tool}=$(command -v {tool} 2>/dev/null || true)"' for tool in tools)
    payload = (
        f'source "{conda_base}/etc/profile.d/conda.sh" && '
        f'conda activate "{env_prefix}" 2>/dev/null && {checks}'
    )
    _rc, out = run_bash(payload)
    found: dict[str, str | None] = {tool: None for tool in tools}
    for line in (out or "").splitlines():
        if "=" in line:
            key, _, value = line.strip().partition("=")
            if key in found:
                found[key] = value.strip() or None
    return found


def discover_tool_environments(
    run_bash: RunBash,
    *,
    required: Sequence[str] = REQUIRED_LIGAND_TOOLS,
    optional: Sequence[str] = OPTIONAL_LIGAND_TOOLS,
    conda_base: str | None = None,
) -> CondaScan:
    """Find every Conda environment and probe it for the ligand tool chain.

    Environments are ranked so those with the full required set come first, then
    by how many tools they carry — so ``best_ligand_environment`` picks the most
    complete existing environment regardless of its name.
    """
    base = conda_base or discover_conda_base(run_bash)
    if not base:
        return CondaScan(
            None, [],
            error="未找到 Conda（已搜索 miniforge3/miniconda3/anaconda3/opt 等常见位置与 PATH）",
        )
    all_tools = tuple(required) + tuple(optional)
    environments = list_environments(run_bash, base)
    for env in environments:
        env.tools = environment_tools(run_bash, base, env.prefix, all_tools)
    environments.sort(key=lambda e: (not e.has(required), -len(e.present())))
    return CondaScan(base, environments)


def best_ligand_environment(scan: CondaScan,
                            required: Sequence[str] = REQUIRED_LIGAND_TOOLS) -> CondaEnvironment | None:
    """The most complete existing environment that has all required tools, or None."""
    for env in scan.environments:
        if env.has(required):
            return env
    return None
