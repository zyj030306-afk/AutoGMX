"""Endpoint MM/PBSA/GBSA integration and explicit interpretation limits."""

from __future__ import annotations

import math
import os
import re
import shutil
from pathlib import Path
from typing import Any, Mapping

from config.version_policy import extract_gromacs_version, gromacs_release_year
from workflow.errors import DependencyError, ValidationError
from workflow.config import target_ionic_strength_molar
from workflow.runner import CommandRunner


_ENDPOINT_SECTIONS = {"GENERALIZED BORN:": "MMGBSA", "POISSON BOLTZMANN:": "MMPBSA"}
_DELTA_TOTAL = re.compile(
    r'^\s*"?(?:DELTA\s+TOTAL|Δ\s*TOTAL)"?(?:\s+|\s*,\s*)'
    r'([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)(?=\s|,|$)', re.IGNORECASE,
)


def read_endpoint_summary(path: Path, method: str = "") -> dict[str, float | int]:
    """Read the mean binding estimate, including legacy reports without a method header."""
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    model = ""
    totals = {}
    frames = None
    for line in lines:
        heading = _ENDPOINT_SECTIONS.get(line.strip().upper())
        if heading:
            model = heading
        if match := re.match(r"\|\s*Calculations performed using (\d+) complex frames?\b", line):
            frames = int(match[1])
        if match := _DELTA_TOTAL.match(line):
            value = float(match[1])
            if math.isfinite(value):
                totals.setdefault(model, value)
    mean = totals.get(method.upper(), totals.get("")) if method else next(iter(totals.values()), None)
    if mean is None:
        return {}
    return {"delta_total_kcal_mol": mean, **({"frames": frames} if frames is not None else {})}


def resolve_mmpbsa_binary(config: Mapping[str, Any]) -> str:
    """Resolve an explicit/registered gmx_MMPBSA executable before PATH fallback."""
    free_energy = config.get("free_energy", {})
    configured = (
        str(free_energy.get("executable") or "").strip()
        if isinstance(free_energy, Mapping) else ""
    )
    configured = configured or os.environ.get("AUTOGMX_GMX_MMPBSA", "").strip()
    if not configured:
        try:
            from environment.manager import EnvironmentManager

            selected = EnvironmentManager().get_selected("analysis")
            if selected is not None:
                configured = str(
                    selected.executable_paths.get("gmx_MMPBSA") or ""
                ).strip()
        except (OSError, ValueError, KeyError):
            configured = ""
    if configured:
        expanded = Path(configured).expanduser()
        if expanded.is_file():
            return str(expanded.resolve())
        discovered = shutil.which(configured)
        if discovered:
            return discovered
        raise DependencyError(
            "Configured gmx_MMPBSA executable is not runnable: " + configured
        )
    discovered = shutil.which("gmx_MMPBSA")
    if discovered:
        return discovered
    raise DependencyError(
        "Free-energy analysis was requested but gmx_MMPBSA was not found. "
        "Select its executable in the AutoGMX advanced options, register an "
        "analysis environment, set AUTOGMX_GMX_MMPBSA, or add it to PATH."
    )


def mmpbsa_process_environment(binary: str) -> dict[str, str]:
    """Let gmx_MMPBSA find companion programs from its selected environment."""
    binary_dir = str(Path(binary).expanduser().resolve().parent)
    inherited_path = os.environ.get("PATH", "")
    return {
        "PATH": binary_dir + (os.pathsep + inherited_path if inherited_path else ""),
    }


def _reject_unsupported_mmpbsa_gromacs(
    gmx: str, output_dir: Path, runner: CommandRunner,
) -> None:
    """Stop known-incompatible third-party combinations before doing work."""
    version_result = runner.run(
        [gmx, "--version"], cwd=output_dir, allow_failure=True, timeout=30,
    )
    if not getattr(version_result, "output_complete", True):
        raise DependencyError("COMMAND_OUTPUT_INCOMPLETE: GROMACS version probe")
    version_text = version_result.stdout + "\n" + version_result.stderr
    version = extract_gromacs_version(version_text)
    year = gromacs_release_year(version)
    if year is not None and year >= 2026:
        raise DependencyError(
            "当前第三方 gmx_MMPBSA 上游安装说明要求 GROMACS <2026，"
            f"但检测到 GROMACS {version}。AutoGMX 已停止端点自由能步骤，"
            "基础 RMSD/RMSF/PCA/FEL 分析不受影响。请使用经验证的独立 "
            "GROMACS 2025 + gmx_MMPBSA 环境，或等待该工具明确支持 2026。"
        )


def write_mmpbsa_input(config: Mapping[str, Any], path: Path, *, gmx_dir: Path | None = None) -> None:
    """Write a conservative gmx_MMPBSA input file."""
    fe = config.get("free_energy", {})
    method = str(fe.get("method", "MMGBSA")).upper()
    lines = ["&general", "  sys_name=\"AutoGMX complex\",", "  verbose=1,", "/"]
    if gmx_dir is not None:
        directory = gmx_dir.as_posix()
        if any(char in directory for char in ("'", '"', "\r", "\n", ",")):
            raise ValidationError("gmx_MMPBSA 的 GROMACS 路径不能包含引号、逗号或换行。")
        lines.insert(-1, f'  gmx_path="{directory}",')
    salt = float(fe["salt_molar"]) if "salt_molar" in fe else target_ionic_strength_molar(config)
    dielectric = {key: float(fe[key]) for key in ("internal_dielectric", "external_dielectric") if key in fe}
    if not math.isfinite(salt) or salt < 0 or any(not math.isfinite(val) or val < 1 for val in dielectric.values()):
        raise ValidationError("Ionic strength and dielectric constants must be finite and physically valid")
    if method == "MMGBSA":
        model = fe.get("gb_model", 5)
        if model not in (1, 2, 5, 7, 8):
            raise ValidationError("Unsupported generalized Born model")
        lines.extend(["&gb", f"  igb={model},", f"  saltcon={salt:g},"])
        if "gb_model" in fe:
            # Model-specific Amber radii. Leave existing callers' defaults intact.
            radii = {1: 2, 2: 3, 5: 3, 7: 1, 8: 4}
            lines.insert(2, f"  PBRadii={radii[model]},")
        fields = ("intdiel", "extdiel")
    elif method == "MMPBSA":
        lines.extend(["&pb", f"  istrng={salt:g},"])
        fields = ("indi", "exdi")
    else:
        raise ValidationError("free_energy.method must be MMGBSA or MMPBSA")
    lines.extend(f"  {field}={dielectric[key]:g}," for field, key in
                 zip(fields, ("internal_dielectric", "external_dielectric")) if key in dielectric)
    lines.append("/")
    if fe.get("residue_decomposition", True):
        lines.extend(["&decomp", "  idecomp=2,", "  dec_verbose=1,", "/"])
    if fe.get("entropy", False):
        lines.extend(["&nmode", "  nmstartframe=1,", "  nminterval=10,", "/"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_mmpbsa(
    gmx: str,
    tpr: Path,
    trajectory: Path,
    topology: Path,
    index: Path,
    groups: Mapping[str, int],
    config: Mapping[str, Any],
    output_dir: Path,
    runner: CommandRunner,
) -> dict[str, Any]:
    """Run gmx_MMPBSA on a time-filtered trajectory."""
    binary = resolve_mmpbsa_binary(config)
    _reject_unsupported_mmpbsa_gromacs(gmx, output_dir, runner)
    selected_gmx = shutil.which(gmx)
    gmx_dir = Path(selected_gmx).absolute().parent if selected_gmx else None
    if gmx_dir is not None:
        candidates = (shutil.which(name, path=str(gmx_dir)) for name in ("gmx", "gmx_mpi", "gmx_d", "gmx_mpi_d"))
        native_gmx = next((path for path in candidates if path), None)
        if native_gmx is None or not Path(native_gmx).samefile(selected_gmx):
            raise DependencyError("gmx_MMPBSA 无法在所选目录优先找到同一个 GROMACS。请为端点计算选择该目录中的首选 GROMACS。")
    if groups.get("Ligand") is None:
        raise ValidationError("MM/PBSA or MM/GBSA requires distinct receptor and ligand index groups")
    output_dir.mkdir(parents=True, exist_ok=True)
    fe = config.get("free_energy", {})
    filtered = output_dir / "mmpbsa_frames.xtc"
    time_args = ["-b", f"{float(fe.get('start_time_ns', 0) or 0) * 1000:g}",
                 "-dt", str(float(fe.get("interval_ps", 100)))]
    if fe.get("end_time_ns") is not None:
        time_args.extend(["-e", f"{float(fe['end_time_ns']) * 1000:g}"])
    runner.run(
        [gmx, "trjconv", "-s", str(tpr), "-f", str(trajectory), "-n", str(index),
         "-o", str(filtered)] + time_args,
        cwd=output_dir, stdin=f"{groups['System']}\n",
        required_inputs=[tpr, trajectory, index], expected_outputs=[filtered],
    )
    input_file = output_dir / "mmpbsa.in"
    write_mmpbsa_input(config, input_file, gmx_dir=gmx_dir)
    result_dat = output_dir / "FINAL_RESULTS_MMPBSA.dat"
    result_csv = output_dir / "FINAL_RESULTS_MMPBSA.csv"
    decomp_dat = output_dir / "FINAL_DECOMP_MMPBSA.dat"
    command = [
        binary, "-O", "-i", str(input_file), "-cs", str(tpr), "-ci", str(index),
        "-cg", str(groups["Receptor"]), str(groups["Ligand"]), "-ct", str(filtered),
        "-cp", str(topology), "-o", str(result_dat), "-eo", str(result_csv), "-nogui",
    ]
    if fe.get("residue_decomposition", True):
        command.extend(["-do", str(decomp_dat)])
    expected = [result_dat, result_csv] + ([decomp_dat] if fe.get("residue_decomposition", True) else [])
    runner.run(
        command,
        cwd=output_dir,
        env=mmpbsa_process_environment(binary),
        required_inputs=[input_file, tpr, index, filtered, topology],
        expected_outputs=expected,
    )
    limitations = output_dir / "INTERPRETATION.md"
    limitations.write_text(
        "# MM/PBSA or MM/GBSA interpretation\n\n"
        "This is an endpoint approximation intended primarily for relative comparison. It is not a rigorous "
        "absolute experimental binding free energy. A single trajectory can under-represent conformational "
        "reorganization, and entropy estimates are costly and uncertain.\n",
        encoding="utf-8",
    )
    return {"method": fe.get("method"), "outputs": [str(path) for path in expected], "limitations": str(limitations)}
