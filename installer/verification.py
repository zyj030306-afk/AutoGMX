"""Post-install validation and human-readable reports."""

from __future__ import annotations

import html
import importlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from config.version_policy import extract_gromacs_version, is_supported_gromacs_version
from .common import run_command
from .gromacs_acceleration import (
    acceleration_from_version_output, gromacs_version_matches, normalize_gromacs_version_request,
)
from .models import CheckResult, InstallPlan, SystemProfile

REQUIRED_MODULES = (
    "yaml", "numpy", "scipy", "pandas", "matplotlib", "seaborn", "plotly",
    "PIL", "jinja2", "markdown", "MDAnalysis", "imageio", "imageio_ffmpeg", "PySide6",
)
OPTIONAL_MODULES: tuple[str, ...] = ()


def probe_gromacs_runtime(command: str | Path) -> dict:
    """Return the installed GROMACS version/build evidence used by UI reports."""
    executable = str(command)
    version = run_command([executable, "--version"], timeout=30)
    version_text = version.stdout + "\n" + version.stderr
    detected_version = extract_gromacs_version(version_text)
    return {
        "ok": version.ok,
        "version": detected_version,
        "acceleration": acceleration_from_version_output(version_text),
        "raw_version_output": version_text[-4000:],
        "command": executable,
    }


def check_gromacs(
    command: str | Path, expected_acceleration: str | None = None,
    expected_version: str | None = None,
) -> list[CheckResult]:
    executable = str(command)
    runtime = probe_gromacs_runtime(executable)
    detected_version = runtime["version"]
    version_text = runtime["raw_version_output"]
    supported = bool(runtime["ok"] and is_supported_gromacs_version(detected_version))
    help_result = run_command([executable, "help", "mdrun"], timeout=30)
    actual_acceleration = str(runtime["acceleration"])
    expected = str(expected_acceleration or "").lower()
    acceleration_required = expected in {"cpu", "cuda"}
    supported_backends = {"cpu", "cuda", "sycl", "hip", "opencl"}
    acceleration_ok = (
        actual_acceleration == expected if acceleration_required
        else actual_acceleration in supported_backends
    )
    acceleration_detail = (
        f"已安装 {actual_acceleration.upper()} 构建"
        if actual_acceleration in supported_backends
        else "gmx --version 未报告可识别的 GPU support 字段"
    )
    if acceleration_required:
        acceleration_detail += f"；计划要求 {expected.upper()}"
    requested_version = normalize_gromacs_version_request(expected_version)
    version_required = requested_version != "auto"
    selected_version_ok = gromacs_version_matches(detected_version, requested_version)
    return [
        CheckResult("GROMACS version", supported, detected_version or version_text.strip()[-500:]),
        CheckResult(
            "GROMACS 请求版本",
            selected_version_ok,
            (
                f"实际 {detected_version or '未知'}；请求 {requested_version}"
                if version_required else f"自动选择；实际 {detected_version or '未知'}"
            ),
            required=version_required,
        ),
        CheckResult(
            "GROMACS CPU/CUDA 构建", acceleration_ok, acceleration_detail,
            required=acceleration_required,
        ),
        CheckResult("gmx mdrun", help_result.ok and "mdrun" in (help_result.stdout + help_result.stderr).lower(),
                    "mdrun 帮助命令可用" if help_result.ok else (help_result.stderr or help_result.stdout)[-500:]),
    ]


def check_python_environment() -> list[CheckResult]:
    results = [CheckResult("Python", sys.version_info >= (3, 10), sys.version.split()[0])]
    for name in REQUIRED_MODULES:
        try:
            module = importlib.import_module(name)
            results.append(CheckResult(name, True, getattr(module, "__version__", "installed")))
        except ImportError as exc:
            results.append(CheckResult(name, False, str(exc)))
    for name in OPTIONAL_MODULES:
        try:
            module = importlib.import_module(name)
            results.append(CheckResult(name, True, getattr(module, "__version__", "installed"), required=False))
        except ImportError as exc:
            results.append(CheckResult(name, False, str(exc), required=False))
    tool_purposes = {
        "acpype": "automatic ligand parameterization",
        "obabel": "ligand conversion and optional QM preparation",
        "antechamber": "AMBER ligand parameterization",
        "xtb": "optional selected-substrate QM calculation",
    }
    for executable, purpose in tool_purposes.items():
        path = shutil.which(executable)
        results.append(CheckResult(
            f"Scientific tool: {executable}", bool(path), path or f"not installed; {purpose} unavailable",
            required=False,
        ))
    return results


def write_install_record(
    output_dir: Path,
    profile: SystemProfile,
    plan: InstallPlan,
    checks: list[CheckResult],
    commands: list[list[str]] | None = None,
) -> tuple[Path, Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    created = datetime.now(timezone.utc).isoformat()
    success = all(item.ok for item in checks if item.required)
    payload = {
        "created_utc": created, "success": success, "system": profile.to_dict(),
        "plan": plan.to_dict(), "checks": [item.to_dict() for item in checks], "commands": commands or [],
    }
    json_path = output_dir / "installation-report.json"
    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    rows = "\n".join(f"| {item.name} | {'通过' if item.ok else '失败'} | {item.detail.replace('|', '/')} |" for item in checks)
    markdown = f"""# AutoGMX 安装自检报告

- 时间（UTC）：{created}
- 总体结果：{'通过' if success else '失败'}
- 安装模式：{plan.mode}
- 安装目录：`{plan.prefix}`

| 检查项 | 结果 | 详情 |
|---|---|---|
{rows}

## 说明

本报告验证软件和 `gmx mdrun` 入口。科研生产模拟仍需先检查输入结构、质子化、力场与配体拓扑。
"""
    md_path = output_dir / "installation-report.md"
    md_path.write_text(markdown, encoding="utf-8")
    html_rows = "".join(
        f"<tr><td>{html.escape(item.name)}</td><td class={'ok' if item.ok else 'bad'}>{'通过' if item.ok else '失败'}</td><td>{html.escape(item.detail)}</td></tr>"
        for item in checks
    )
    document = f"""<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\"><title>AutoGMX 安装报告</title>
<style>body{{font:15px system-ui;margin:3rem;max-width:1000px}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ccd;padding:.6rem;text-align:left}}.ok{{color:#087830}}.bad{{color:#b42318}}code{{background:#eef;padding:.15rem}}</style>
<h1>AutoGMX 安装自检报告</h1><p>总体结果：<strong>{'通过' if success else '失败'}</strong>；模式：<code>{html.escape(plan.mode)}</code></p>
<table><thead><tr><th>检查项</th><th>结果</th><th>详情</th></tr></thead><tbody>{html_rows}</tbody></table>
<p>生产模拟前仍须人工确认结构、质子化、力场与配体参数。</p></html>"""
    html_path = output_dir / "installation-report.html"
    html_path.write_text(document, encoding="utf-8")
    return json_path, md_path, html_path
