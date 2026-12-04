"""Machine-readable compatibility and capability reporting before installation."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from config.version_policy import MIN_GROMACS_YEAR, extract_gromacs_version, gromacs_release_year
from .common import run_command
from .gromacs_acceleration import acceleration_from_version_output
from .models import CommandResult, SystemProfile
from .python_compatibility import (
    current_python_dependency_versions,
    discover_python_interpreters,
    select_python_interpreter,
)
from .versioning import parse_version


ROOT = Path(__file__).resolve().parents[1]
MATRIX_ROOT = ROOT / "compatibility"
Runner = Callable[..., CommandResult]

GROMACS_COMMANDS = (
    "help", "pdb2gmx", "editconf", "insert-molecules", "solvate", "grompp", "genion",
    "mdrun", "trjconv", "rms", "rmsf", "gyrate", "hbond", "distance",
    "hbond-legacy", "mindist", "sasa", "energy", "dssp", "do_dssp", "covar",
    "anaeig", "cluster", "mdmat", "sham", "xpm2ps", "convert-tpr",
    "awh", "check", "dump", "msd", "nmeig", "nmtraj", "rdf", "traj", "wham",
)
GROMACS_CORE_COMMANDS = {
    "pdb2gmx", "editconf", "solvate", "grompp", "genion", "mdrun", "trjconv",
}
SOFTWARE_PROBES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("nvidia-smi", ("--query-gpu=name,driver_version", "--format=csv,noheader")),
    ("nvcc", ("--version",)), ("rocminfo", ("--version",)),
    ("cmake", ("--version",)), ("ninja", ("--version",)), ("make", ("--version",)),
    ("gcc", ("--version",)), ("g++", ("--version",)), ("clang", ("--version",)),
    ("clang++", ("--version",)), ("cl", ()), ("pkg-config", ("--version",)),
    ("rustc", ("--version",)), ("cargo", ("--version",)),
    ("git", ("--version",)), ("git-lfs", ("--version",)),
    ("curl", ("--version",)), ("wget", ("--version",)), ("tar", ("--version",)),
    ("zip", ("--version",)), ("7z", ()),
    ("mpirun", ("--version",)), ("mpiexec", ("--version",)),
    ("obabel", ("-V",)), ("acpype", ("-h",)),
    ("antechamber", ("-h",)), ("parmchk2", ("-h",)), ("tleap", ("-h",)),
    ("xtb", ("--version",)), ("propka", ("--version",)), ("mkdssp", ("--version",)),
    ("gmx_MMPBSA", ("--version",)), ("docker", ("--version",)),
    ("wsl", ("--version",)), ("powershell", ("-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()")),
    ("pwsh", ("-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()")),
)


def _matrix(name: str) -> dict[str, Any]:
    path = MATRIX_ROOT / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return {"schema_version": 1, "load_error": str(exc), "entries": []}


def _first_version(text: str) -> str | None:
    parsed = parse_version(text)
    return parsed.raw if parsed else None


def _software_version(name: str, output: str) -> str | None:
    if name == "nvidia-smi":
        first_line = output.splitlines()[0] if output.splitlines() else ""
        fields = [field.strip() for field in first_line.split(",")]
        return fields[-1] if len(fields) >= 2 else None
    return _first_version(output)


def probe_external_software(*, runner: Runner = run_command) -> list[dict[str, Any]]:
    """Probe only installed optional tools using bounded, non-shell commands."""
    def probe(item: tuple[str, tuple[str, ...]]) -> dict[str, Any]:
        name, arguments = item
        executable = shutil.which(name)
        if not executable:
            return {
                "name": name, "detected_version": None, "executable": None,
                "status": "optional-not-installed", "capability_test": False,
            }
        result = runner([executable, *arguments], timeout=20)
        output = (result.stdout + "\n" + result.stderr).strip()
        return {
            "name": name,
            "detected_version": _software_version(name, output),
            "executable": str(Path(executable).resolve(strict=False)),
            "status": "compatible-or-detected" if result.ok else "detected-capability-test-failed",
            "capability_test": result.ok,
            "returncode": result.returncode,
            "duration_seconds": result.duration_seconds,
            "timed_out": result.timed_out,
            "detail": output[-1000:],
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(probe, SOFTWARE_PROBES))


def probe_gromacs_capabilities(
    executable: str | Path | None, *, runner: Runner = run_command,
) -> dict[str, Any]:
    """Verify the selected wrapper and each subcommand actually used by AutoGMX."""
    if not executable:
        return {"detected": False, "supported": False, "commands": {}}
    value = str(executable).strip()
    candidate = Path(value).expanduser()
    # Bare command names must retain PATH lookup.  Resolving ``gmx`` as a path
    # would incorrectly turn it into ``<current-directory>/gmx``.
    resolved = (
        str(candidate.resolve(strict=False))
        if candidate.is_absolute() or candidate.parent != Path(".")
        else (shutil.which(value) or value)
    )
    version_result = runner([resolved, "--version"], timeout=30)
    raw_version = version_result.stdout + "\n" + version_result.stderr
    version = extract_gromacs_version(raw_version)
    year = gromacs_release_year(version)
    command_list = runner([resolved, "help", "commands"], timeout=30)
    def probe_command(command: str) -> tuple[str, CommandResult]:
        result = runner([resolved, "help", command], timeout=30)
        return command, result

    with ThreadPoolExecutor(max_workers=8) as pool:
        command_results = list(pool.map(probe_command, GROMACS_COMMANDS))
    capabilities: dict[str, bool] = {}
    failures: dict[str, str] = {}
    help_text: dict[str, str] = {}
    for command, result in command_results:
        capabilities[command] = result.ok
        help_text[command] = f"{result.stdout}\n{result.stderr}"
        if not result.ok:
            failures[command] = (result.stderr or result.stdout).strip()[-500:]
    distance_help = help_text.get("distance", "")
    mindist_help = help_text.get("mindist", "")
    legacy_help = help_text.get("hbond-legacy", "")
    analysis_features = {
        "distance_selection_file": capabilities.get("distance", False) and "-sf" in distance_help,
        "distance_all_output": capabilities.get("distance", False) and "-oall" in distance_help,
        "mindist_multiple_groups": capabilities.get("mindist", False) and "-ng" in mindist_help,
        "mindist_distance_output": capabilities.get("mindist", False) and "-od" in mindist_help,
        "mindist_contact_output": capabilities.get("mindist", False) and "-on" in mindist_help,
        "hbond_legacy_nomerge": capabilities.get("hbond-legacy", False) and "-nomerge" in legacy_help,
        "hbond_legacy_nthreads": capabilities.get("hbond-legacy", False) and "-nthreads" in legacy_help,
    }
    supported = bool(
        version_result.ok and year is not None and year >= MIN_GROMACS_YEAR
        and command_list.ok and all(capabilities.get(name, False) for name in GROMACS_CORE_COMMANDS)
    )
    return {
        "detected": version_result.ok,
        "executable": resolved,
        "version": version,
        "acceleration": acceleration_from_version_output(raw_version),
        "release_year": year,
        "minimum_supported_year": MIN_GROMACS_YEAR,
        "supported": supported,
        "compatibility_status": (
            "compatible" if supported else "version-too-old" if year and year < MIN_GROMACS_YEAR
            else "capability-test-failed"
        ),
        "help_commands": command_list.ok,
        "commands": capabilities,
        "analysis_features": analysis_features,
        "failures": failures,
        "raw_version_output": raw_version[-4000:],
    }


def build_compatibility_report(
    prefix: Path,
    *,
    profile: SystemProfile | None = None,
    user_python: str | Path | None = None,
    gromacs: str | Path | None = None,
    runner: Runner = run_command,
) -> dict[str, Any]:
    """Collect a read-only report; the caller decides whether to install."""
    python_candidates = discover_python_interpreters(user_path=user_python, runner=runner)
    selected = select_python_interpreter(python_candidates)
    gmx = gromacs or (profile.gromacs_command if profile else None)
    risks: list[str] = []
    recommendations = [
        "正式 AutoGMX 科学环境使用私有 Python 3.12，不向系统 Python 安装依赖。",
        f"仅复用通过 --version、help commands 和所需子命令能力测试的 GROMACS {MIN_GROMACS_YEAR}+。",
    ]
    if selected is None:
        risks.append("没有可运行的 Python 3.10+；Windows 默认入口应使用内置 Micromamba 创建私有 Python 3.12。")
    elif selected.compatibility_status == "future-version-isolation-required":
        risks.extend(selected.warnings)
    gromacs_report = probe_gromacs_capabilities(gmx, runner=runner)
    if gmx and not gromacs_report.get("supported"):
        risks.append("所选 GROMACS 未通过版本或子命令能力测试，不能复用。")
    elif not gmx:
        risks.append(
            f"未检测到 GROMACS；安装计划必须创建新环境或由用户选择现有 GROMACS {MIN_GROMACS_YEAR}+。"
        )
    report = {
        "schema_version": 1,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "read_only_scan": True,
        "runtime_policy": {
            "minimum_bootstrap_python": "3.10",
            "recommended_bootstrap_python": ["3.12", "3.11"],
            "private_scientific_python": "3.12",
            "future_python_policy": "probe installer, then use isolated Python 3.12 unless dependency ABI tests pass",
            "minimum_gromacs_year": MIN_GROMACS_YEAR,
        },
        "system": profile.to_dict() if profile else {
            "os_name": platform.system(), "os_version": platform.version(),
            "architecture": platform.machine(), "is_wsl": bool(os.environ.get("WSL_DISTRO_NAME")),
        },
        "python_interpreters": [item.to_dict() for item in python_candidates],
        "selected_bootstrap_python": selected.to_dict() if selected else None,
        "current_python_dependencies": current_python_dependency_versions(),
        "gromacs": gromacs_report,
        "software": probe_external_software(runner=runner),
        "matrices": {
            "python": _matrix("python_matrix.json"),
            "gromacs": _matrix("gromacs_matrix.json"),
            "dependencies": _matrix("dependency_matrix.json"),
            "software": _matrix("software_matrix.json"),
            "cuda": _matrix("cuda_matrix.json"),
            "operating_systems": _matrix("os_matrix.json"),
        },
        "risks": risks,
        "recommendations": recommendations,
        "fallbacks": [
            "复用已通过的私有 AutoGMX 环境",
            "用内置 Micromamba 创建新的 Python 3.12 环境",
            "复用合格原生 GROMACS，并在 WSL2 中隔离配体工具",
            "仅生成修复计划，不删除用户 Python、Conda、GROMACS、CUDA 或 WSL",
        ],
        "report_directory": str((Path(prefix) / "logs").resolve()),
    }
    return report


def _markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# AutoGMX 兼容性报告", "",
        f"- 生成时间：{report.get('generated_utc')}",
        "- 扫描性质：只读；未安装、删除或覆盖用户软件", "",
        "## Python 解释器", "",
        "| Python | 路径 | pip | venv | 状态 | 建议 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in report.get("python_interpreters", []):
        warnings = "；".join(item.get("warnings", [])) or ("推荐" if item.get("recommended") else "")
        lines.append(
            f"| {item.get('version') or '未知'} | `{item.get('executable')}` | "
            f"{'是' if item.get('pip_available') else '否'} | "
            f"{'是' if item.get('venv_available') else '否'} | "
            f"{item.get('compatibility_status')} | {warnings} |"
        )
    gmx = report.get("gromacs", {})
    lines.extend([
        "", "## GROMACS", "",
        "| 软件 | 检测版本 | 发布时间 | 状态 | 风险 | 推荐操作 |",
        "| --- | ---: | ---: | --- | --- | --- |",
        f"| GROMACS | {gmx.get('version') or '未检测到'} | {gmx.get('release_year') or '-'} | "
        f"{gmx.get('compatibility_status', '未检测到')} | "
        f"{'所需子命令未全部通过' if gmx.get('detected') and not gmx.get('supported') else ''} | "
        f"使用通过能力测试的 {MIN_GROMACS_YEAR}+ |",
        "", "## 风险", "",
        *[f"- {item}" for item in report.get("risks", [])],
        "", "## 推荐与回退", "",
        *[f"- {item}" for item in report.get("recommendations", [])],
        *[f"- 回退：{item}" for item in report.get("fallbacks", [])],
        "", "## 外部软件能力", "",
        "| 软件 | 版本 | 状态 | 路径 |", "| --- | --- | --- | --- |",
    ])
    for item in report.get("software", []):
        lines.append(
            f"| {item.get('name')} | {item.get('detected_version') or '-'} | "
            f"{item.get('status')} | `{item.get('executable') or '-'}` |"
        )
    return "\n".join(lines) + "\n"


def write_compatibility_report(report: Mapping[str, Any], directory: Path) -> list[Path]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "compatibility_report.json"
    md_path = directory / "compatibility_report.md"
    txt_path = directory / "compatibility_report.txt"
    json_path.write_text(json.dumps(dict(report), indent=2, ensure_ascii=False), encoding="utf-8")
    rendered = _markdown(report)
    md_path.write_text(rendered, encoding="utf-8")
    txt_path.write_text(re.sub(r"[`#|]", "", rendered), encoding="utf-8")
    return [json_path, md_path, txt_path]


def generate_compatibility_report(
    prefix: Path, *, profile: SystemProfile | None = None,
    user_python: str | Path | None = None, gromacs: str | Path | None = None,
    runner: Runner = run_command,
) -> tuple[dict[str, Any], list[Path]]:
    report = build_compatibility_report(
        prefix, profile=profile, user_python=user_python, gromacs=gromacs, runner=runner,
    )
    return report, write_compatibility_report(report, Path(prefix) / "logs")
