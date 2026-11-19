"""Install, probe and record the private trajectory-analysis environment."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .common import AnalysisEnvironmentCancelled, InstallerError, run_command
from .compatibility import probe_gromacs_capabilities
from .environment_manager import EnvironmentManager
from .models import CheckResult, CommandResult


ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "config" / "analysis_environment.json"
PROBE_MARKER = "AUTOGMX_ANALYSIS_PROBE="
Runner = Callable[..., CommandResult]


def load_analysis_policy(path: Path | None = None) -> dict[str, Any]:
    source = path or POLICY_PATH
    try:
        policy = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise InstallerError(f"无法读取分析环境定义 {source}：{exc}") from exc
    if policy.get("schema_version") != 1:
        raise InstallerError(f"不支持的分析环境定义版本：{source}")
    if not isinstance(policy.get("python_modules"), dict):
        raise InstallerError(f"分析环境定义缺少 python_modules：{source}")
    return policy


def _python_probe_code(policy: dict[str, Any]) -> str:
    modules = {
        str(name): str(item.get("package") or name)
        for name, item in policy["python_modules"].items()
    }
    payload = json.dumps(modules, ensure_ascii=True, sort_keys=True)
    # The multi-statement body (loops + try/except) is embedded in a single
    # exec() string using ESCAPED newlines, so the whole ``python -c`` argument
    # stays on ONE physical line. `micromamba run` re-launches the target through
    # a Windows shell layer that splits on real newlines; a real newline here
    # made cmd's `for` builtin fail with "module was unexpected at this time.",
    # marking every package as missing. A single-line payload cannot be split.
    body = (
        "for module,package in specs.items():\n"
        " try:\n"
        "  loaded=importlib.import_module(module)\n"
        "  try: version=importlib.metadata.version(package)\n"
        "  except Exception: version=str(getattr(loaded,'__version__','installed'))\n"
        "  detail={'ok':True,'version':version}\n"
        "  if module=='imageio_ffmpeg':\n"
        "   executable=loaded.get_ffmpeg_exe()\n"
        "   if not os.path.isfile(executable): raise RuntimeError('private FFmpeg executable missing')\n"
        "   detail['executable']=executable\n"
        "  out['modules'][module]=detail\n"
        " except Exception as exc: out['modules'][module]={'ok':False,'error':str(exc)}\n"
        "for tool in ('gmx_MMPBSA',): out['tools'][tool]=shutil.which(tool)\n"
    )
    return (
        "import importlib,importlib.metadata,json,os,shutil;"
        f"specs=json.loads({payload!r});"
        "out={'modules':{},'tools':{}};"
        f"exec({body!r});"
        f"print({PROBE_MARKER!r}+json.dumps(out,ensure_ascii=True,sort_keys=True))"
    )


def _probe_python_stack(
    manager: EnvironmentManager,
    policy: dict[str, Any],
    *,
    micromamba: str | Path | None = None,
    cancel_file: Path | None = None,
) -> dict[str, Any]:
    result = manager.run_in_environment(
        ["python", "-c", _python_probe_code(policy)],
        timeout=180,
        bootstrap=micromamba is None,
        micromamba=micromamba,
        cancel_file=cancel_file,
    )
    for line in reversed(result.stdout.splitlines()):
        if line.startswith(PROBE_MARKER):
            try:
                return json.loads(line[len(PROBE_MARKER):])
            except (ValueError, json.JSONDecodeError):
                break
    detail = (result.stderr or result.stdout or "分析 Python 探针没有输出")[-1600:]
    return {
        "modules": {
            name: {"ok": False, "error": detail}
            for name in policy["python_modules"]
        },
        "tools": {"gmx_MMPBSA": None},
        "probe_error": detail,
    }


def _gromacs_analysis_ready(
    policy: dict[str, Any], capabilities: dict[str, Any],
) -> tuple[bool, list[str]]:
    commands = capabilities.get("commands", {})
    missing = [
        str(name)
        for name in policy.get("gromacs_required_commands", [])
        if not commands.get(str(name), False)
    ]
    for alternatives in policy.get("gromacs_alternative_commands", []):
        names = [str(name) for name in alternatives]
        if names and not any(commands.get(name, False) for name in names):
            missing.append(" / ".join(names))
    ready = bool(capabilities.get("supported")) and not missing
    return ready, missing


def probe_analysis_environment(
    manager: EnvironmentManager,
    gromacs_command: str | Path | None,
    *,
    micromamba: str | Path | None = None,
    runner: Runner = run_command,
    cancel_file: Path | None = None,
) -> dict[str, Any]:
    """Return import and real ``gmx help`` capability evidence without mutation."""
    policy = load_analysis_policy(manager.project_root / "config" / "analysis_environment.json")
    AnalysisEnvironmentCancelled.check(cancel_file)
    python = _probe_python_stack(manager, policy, micromamba=micromamba, cancel_file=cancel_file)
    modules: dict[str, Any] = {}
    missing_python: list[str] = []
    for name, definition in policy["python_modules"].items():
        observed = dict(python.get("modules", {}).get(name) or {})
        required = bool(definition.get("required", True))
        item = {
            **observed,
            "package": str(definition.get("package") or name),
            "purpose": str(definition.get("purpose") or ""),
            "required": required,
        }
        modules[name] = item
        if required and not item.get("ok"):
            missing_python.append(str(name))

    def run_probe(*args, **kwargs):
        AnalysisEnvironmentCancelled.check(cancel_file)
        return runner(*args, **kwargs)

    AnalysisEnvironmentCancelled.check(cancel_file)
    capabilities = probe_gromacs_capabilities(gromacs_command, runner=run_probe)
    gromacs_ready, missing_gromacs = _gromacs_analysis_ready(policy, capabilities)
    optional_commands = {
        str(name): bool(capabilities.get("commands", {}).get(str(name), False))
        for name in policy.get("gromacs_optional_commands", [])
    }
    core_ready = not missing_python and gromacs_ready
    checks = [
        CheckResult(
            "分析 Python/绘图环境",
            not missing_python,
            (
                "NumPy、SciPy、Pandas、Matplotlib、Seaborn、Plotly、Pillow、"
                "Jinja2、Markdown、MDAnalysis、ImageIO 与私有 FFmpeg 均已真实验证"
                if not missing_python else "缺失或无法导入：" + ", ".join(missing_python)
            ),
        ),
        CheckResult(
            "GROMACS 轨迹分析命令",
            gromacs_ready,
            (
                "RMSD/RMSF/Rg/SASA/氢键/距离/能量/PCA/聚类/矩阵命令可用"
                if gromacs_ready else "缺失：" + ", ".join(missing_gromacs)
            ),
        ),
        CheckResult(
            "第三方 gmx_MMPBSA",
            bool(python.get("tools", {}).get("gmx_MMPBSA")),
            (
                str(python["tools"]["gmx_MMPBSA"])
                if python.get("tools", {}).get("gmx_MMPBSA")
                else "未安装；基础分析和 PCA/FEL 不受影响。该工具不属于 GROMACS 官方组件。"
            ),
            required=False,
        ),
    ]
    return {
        "schema_version": 1,
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "core_ready": core_ready,
        "python_ready": not missing_python,
        "gromacs_ready": gromacs_ready,
        "environment_prefix": str(manager.env_prefix),
        "gromacs_command": str(gromacs_command or ""),
        "python_modules": modules,
        "missing_python_modules": missing_python,
        "gromacs": capabilities,
        "missing_gromacs_commands": missing_gromacs,
        "optional_gromacs_commands": optional_commands,
        "third_party_tools": python.get("tools", {}),
        "checks": [item.to_dict() for item in checks],
        "official_cautions": [
            {
                "topic": "trajectory",
                "text": "保留原始轨迹；PBC 处理和旋转拟合使用独立 trjconv 步骤。",
                "url": "https://manual.gromacs.org/current/onlinehelp/gmx-trjconv.html",
            },
            {
                "topic": "hydrogen-bonds",
                "text": "GROMACS 2024 起 hbond 为新实现，旧接口使用 hbond-legacy。",
                "url": "https://manual.gromacs.org/current/onlinehelp/gmx-hbond.html",
            },
            {
                "topic": "covariance",
                "text": "协方差矩阵的内存和时间至少按分析原子数平方增长；优先使用 C-alpha/Backbone。",
                "url": "https://manual.gromacs.org/current/onlinehelp/gmx-covar.html",
            },
        ],
    }


def write_analysis_environment_record(
    prefix: Path, payload: dict[str, Any], *, cancel_file: Path | None = None,
) -> Path:
    path = Path(prefix) / "install" / "analysis-environment.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                         suffix=".tmp", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        AnalysisEnvironmentCancelled.check(cancel_file)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def ensure_analysis_environment(
    manager: EnvironmentManager,
    gromacs_command: str | Path | None,
    *,
    repair: bool = True,
    micromamba: str | Path | None = None,
    runner: Runner = run_command,
    progress: Callable[[int, str, str], None] | None = None,
    cancel_file: Path | None = None,
) -> tuple[dict[str, Any], list[CheckResult]]:
    """Automatically install missing core analysis packages, then re-probe."""
    def report(percent: int, stage: str, detail: str = "") -> None:
        AnalysisEnvironmentCancelled.check(cancel_file)
        if progress is not None:
            progress(percent, stage, detail)
            AnalysisEnvironmentCancelled.check(cancel_file)

    policy = load_analysis_policy(manager.project_root / "config" / "analysis_environment.json")
    report(10, "检测分析环境", "正在验证 Python 科学计算包和 GROMACS 分析命令")
    payload = probe_analysis_environment(
        manager, gromacs_command, micromamba=micromamba, runner=runner, cancel_file=cancel_file,
    )
    AnalysisEnvironmentCancelled.check(cancel_file)
    repair_performed = False
    if repair and payload["missing_python_modules"]:
        missing = ", ".join(str(item) for item in payload["missing_python_modules"])
        missing_packages = {
            str(
                policy["python_modules"][module].get("package") or module
            ).casefold()
            for module in payload["missing_python_modules"]
            if module in policy["python_modules"]
        }
        packages_to_install = [
            str(spec)
            for spec in policy.get("conda_packages", [])
            if re.split(r"[<>=!~\s]", str(spec), maxsplit=1)[0].casefold()
            in missing_packages
        ]
        if not packages_to_install:
            raise InstallerError(
                "分析环境定义没有给缺失模块配置可安装包：" + missing
            )
        report(
            25,
            "下载并修复分析组件",
            "正在通过 Micromamba 安装缺失组件："
            + ", ".join(packages_to_install),
        )
        manager.install_conda_packages(
            packages_to_install,
            micromamba=micromamba,
            cancel_file=cancel_file,
        )
        repair_performed = True
        report(82, "复检分析环境", "组件安装完成，正在重新执行导入和命令检查")
        payload = probe_analysis_environment(
            manager, gromacs_command, micromamba=micromamba, runner=runner, cancel_file=cancel_file,
        )
    elif repair:
        report(82, "复检分析环境", "所需 Python 组件已存在，正在确认完整性")
    else:
        report(82, "整理检测结果", "只读检测完成")
    payload["repair_performed"] = repair_performed
    record_path = Path(manager.prefix) / "install" / "analysis-environment.json"
    payload["record_path"] = str(record_path)
    report(95, "保存分析环境状态", str(record_path))
    write_analysis_environment_record(manager.prefix, payload, cancel_file=cancel_file)
    checks = [CheckResult(**item) for item in payload["checks"]]
    return payload, checks
