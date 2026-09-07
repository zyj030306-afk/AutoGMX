"""Windows-to-WSL2 backend for Linux-only ligand tools (AmberTools/ACPYPE/Open Babel).

Native Windows has no reliable AmberTools, so on Windows AutoGMX keeps GROMACS and
GPU native while running the ligand parameterization tools inside a WSL2
distribution.  This module:

* detects WSL distributions from ``wsl --list --verbose`` (Unicode / ``*`` default /
  localization tolerant);
* converts Windows paths to ``/mnt`` paths (prefers ``wslpath``, safe fallback);
* builds ``wsl.exe -d <distro> bash -lc "<payload>"`` commands where every argument
  is ``shlex.quote``-escaped and force field / charge method / molecule name are
  whitelist- or format-validated - so user paths and names can never break out of
  the intended command (no ``shell=True`` on the Windows side, no string splicing);
* probes ``acpype``/``antechamber``/``parmchk2``/``tleap``/``obabel`` inside WSL,
  optionally loading a Conda environment first.

All subprocess entry points accept a ``run`` callable so they can be unit-tested
without a real WSL installation.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from autogmx_wsl import (
    WslDistribution,
    decode_wsl_output,
    manual_windows_to_wsl_path as _manual_windows_to_wsl_path,
    parse_wsl_list_verbose,
)

LIGAND_TOOLS = (
    "acpype", "antechamber", "parmchk2", "tleap", "obabel", "MCPB.py", "parmed",
)
_SAFE_BASENAME = re.compile(r"^[A-Za-z0-9_]{1,20}$")
_ALLOWED_FORCEFIELDS = {"gaff", "gaff2"}
_ALLOWED_CHARGE_METHODS = {"bcc", "gas", "user"}
_MNT_RE = re.compile(r"^/mnt/([a-zA-Z])/(.*)$")


# --------------------------------------------------------------------------- #
# Data models
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class WslStatus:
    available: bool
    distributions: tuple[WslDistribution, ...] = ()
    default: str | None = None
    error: str | None = None

    def has_v2(self) -> bool:
        return any(item.version == 2 for item in self.distributions)

    def best_distribution(self, preferred: str | None = None) -> WslDistribution | None:
        by_name = {item.name.lower(): item for item in self.distributions}
        if preferred and preferred.lower() in by_name:
            return by_name[preferred.lower()]
        v2 = [item for item in self.distributions if item.version == 2]
        default = next((item for item in self.distributions if item.default), None)
        if default and default.version == 2:
            return default
        if v2:
            return v2[0]
        return default or (self.distributions[0] if self.distributions else None)


@dataclass(frozen=True)
class WslSettings:
    distribution: str | None = None
    conda_enabled: bool = True
    conda_root: str = "~/miniforge3"
    conda_environment: str = "autogmx-ligand"
    executable_paths: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Config parsing (backward compatible: everything has a default)
# --------------------------------------------------------------------------- #
def wsl_settings_from_config(config: Mapping[str, Any]) -> WslSettings:
    wsl = config.get("wsl") if isinstance(config, Mapping) else None
    wsl = wsl if isinstance(wsl, Mapping) else {}
    paths = wsl.get("executable_paths")
    return WslSettings(
        distribution=(str(wsl["distribution"]) if wsl.get("distribution") else None),
        conda_enabled=bool(wsl.get("conda_enabled", True)),
        conda_root=str(wsl.get("conda_root") or "~/miniforge3"),
        conda_environment=str(wsl.get("conda_environment") or "autogmx-ligand"),
        executable_paths={str(k): str(v) for k, v in (paths or {}).items() if v},
    )


def ligand_backend_mode(config: Mapping[str, Any]) -> str:
    execution = config.get("execution") if isinstance(config, Mapping) else None
    execution = execution if isinstance(execution, Mapping) else {}
    return str(execution.get("ligand_backend") or "auto").lower()


def should_use_wsl_for_ligand(config: Mapping[str, Any], *, windows: bool | None = None) -> bool:
    """Whether the ligand tools should run in WSL on this host.

    ``auto`` uses WSL only on Windows when the wsl block is enabled; actual tool
    availability is confirmed separately by probing.
    """
    windows = (os.name == "nt") if windows is None else windows
    mode = ligand_backend_mode(config)
    if mode in {"disabled", "windows"}:
        return False
    if not windows:
        return False
    if mode == "wsl":
        return True
    wsl = config.get("wsl") if isinstance(config, Mapping) else None
    wsl = wsl if isinstance(wsl, Mapping) else {}
    return bool(wsl.get("enabled", True))


# --------------------------------------------------------------------------- #
# wsl --list --verbose parsing
# --------------------------------------------------------------------------- #
def _wsl_executable() -> str | None:
    return shutil.which("wsl") or shutil.which("wsl.exe")


def _run_wsl(
    command: Sequence[str], *, run: Callable[..., Any] | None = None, **kwargs: Any,
) -> Any:
    """Run a captured WSL command without creating a Windows console window.

    Injected test runners receive the historical keyword set unchanged; only
    the real subprocess path adds the Windows-specific creation flag.
    """
    if run is not None:
        return run(command, **kwargs)
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
    return subprocess.run(command, **kwargs)


def detect_wsl(*, run: Callable[..., Any] | None = None, windows: bool | None = None) -> WslStatus:
    """Detect installed WSL distributions and versions."""
    windows = (os.name == "nt") if windows is None else windows
    wsl = _wsl_executable()
    if not windows or not wsl:
        return WslStatus(False, error="未检测到 wsl.exe；WSL 后端仅在已安装 WSL 的 Windows 上可用。")
    try:
        proc = _run_wsl(
            [wsl, "--list", "--verbose"], run=run, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return WslStatus(False, error=f"调用 wsl --list --verbose 失败：{exc}")
    text = decode_wsl_output(getattr(proc, "stdout", "") or "")
    distributions = parse_wsl_list_verbose(text)
    if not distributions:
        return WslStatus(False, error="未找到任何 WSL 发行版；请运行 wsl --install -d Ubuntu。")
    default = next((item.name for item in distributions if item.default), distributions[0].name)
    return WslStatus(True, distributions=tuple(distributions), default=default)


# --------------------------------------------------------------------------- #
# Path conversion
# --------------------------------------------------------------------------- #
def manual_windows_to_wsl_path(path: str | os.PathLike) -> str:
    return _manual_windows_to_wsl_path(path)


def windows_to_wsl_path(path: str | os.PathLike, *, distribution: str | None = None,
                        run: Callable[..., Any] | None = None, windows: bool | None = None) -> str:
    """Convert to a WSL path, preferring ``wslpath -a`` with a safe manual fallback."""
    windows = (os.name == "nt") if windows is None else windows
    text = str(path)
    wsl = _wsl_executable()
    if windows and wsl:
        cmd = [wsl] + (["-d", distribution] if distribution else []) + ["--exec", "wslpath", "-a", text]
        try:
            proc = _run_wsl(cmd, run=run, capture_output=True, timeout=20)
            out = decode_wsl_output(getattr(proc, "stdout", "") or "").strip()
            if getattr(proc, "returncode", 1) == 0 and out.startswith("/"):
                return out
        except (OSError, subprocess.SubprocessError):
            pass
    return manual_windows_to_wsl_path(text)


def wsl_to_windows_path(path: str, *, distribution: str | None = None,
                        run: Callable[..., Any] | None = None, windows: bool | None = None) -> Path:
    """Convert a WSL ``/mnt`` path back to a Windows path."""
    text = str(path)
    match = _MNT_RE.match(text)
    if match:
        return Path(f"{match.group(1).upper()}:\\" + match.group(2).replace("/", "\\"))
    windows = (os.name == "nt") if windows is None else windows
    wsl = _wsl_executable()
    if windows and wsl:
        cmd = [wsl] + (["-d", distribution] if distribution else []) + ["--exec", "wslpath", "-w", text]
        try:
            proc = _run_wsl(cmd, run=run, capture_output=True, timeout=20)
            out = decode_wsl_output(getattr(proc, "stdout", "") or "").strip()
            if getattr(proc, "returncode", 1) == 0 and out:
                return Path(out)
        except (OSError, subprocess.SubprocessError):
            pass
    return Path(text)


# --------------------------------------------------------------------------- #
# Command building (safe)
# --------------------------------------------------------------------------- #
def quote_conda_root(path: str) -> str:
    """shlex.quote a path but keep a leading ``~/`` so bash expands it.

    ``shlex.quote('~/miniforge3')`` yields ``'~/miniforge3'`` (quoted tilde), which
    bash treats literally and ``source`` then fails. Preserving ``~/`` fixes it.
    """
    path = str(path).rstrip("/")
    if path == "~":
        return "~"
    if path.startswith("~/"):
        remainder = path[2:]
        return "~/" + shlex.quote(remainder) if remainder else "~"
    return shlex.quote(path)


def conda_prelude(settings: WslSettings) -> str:
    """Return a safely-quoted ``source conda && conda activate`` prelude, or ''."""
    if not settings.conda_enabled:
        return ""
    prelude = f"source {quote_conda_root(settings.conda_root or '~/miniforge3')}/etc/profile.d/conda.sh"
    if settings.conda_environment:
        prelude += f" && conda activate {shlex.quote(settings.conda_environment)}"
    return prelude


def compose_linux_payload(argv: Sequence[str], settings: WslSettings, *, cwd_wsl: str | None = None) -> str:
    """Compose one bash -lc payload: prelude && cd && safely-quoted argv."""
    parts: list[str] = []
    prelude = conda_prelude(settings)
    if prelude:
        parts.append(prelude)
    if cwd_wsl:
        parts.append(f"cd {shlex.quote(cwd_wsl)}")
    parts.append(" ".join(shlex.quote(str(item)) for item in argv))
    return " && ".join(parts)


def build_wsl_command(argv: Sequence[str], settings: WslSettings, *, cwd_wsl: str | None = None) -> list[str]:
    """Return the full ``wsl.exe -d <distro> bash -lc "<payload>"`` argv list."""
    wsl = _wsl_executable() or "wsl.exe"
    command = [wsl]
    if settings.distribution:
        command += ["-d", settings.distribution]
    command += ["--exec", "bash", "-lc", compose_linux_payload(argv, settings, cwd_wsl=cwd_wsl)]
    return command


def _bash(payload: str, settings: WslSettings) -> list[str]:
    wsl = _wsl_executable() or "wsl.exe"
    command = [wsl]
    if settings.distribution:
        command += ["-d", settings.distribution]
    prelude = conda_prelude(settings)
    command += ["--exec", "bash", "-lc", f"{prelude} && {payload}" if prelude else payload]
    return command


# --------------------------------------------------------------------------- #
# Tool detection inside WSL
# --------------------------------------------------------------------------- #
def wsl_which(tool: str, settings: WslSettings, *, run: Callable[..., Any] | None = None) -> str | None:
    """Return the WSL path of ``tool`` (in the configured env), or None."""
    if not _SAFE_BASENAME.match(tool):
        return None
    target = settings.executable_paths.get(tool) or tool
    command = _bash(f"command -v {shlex.quote(target)}", settings)
    try:
        proc = _run_wsl(command, run=run, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    out = decode_wsl_output(getattr(proc, "stdout", "") or "").strip()
    path = out.splitlines()[-1].strip() if out else ""
    if getattr(proc, "returncode", 1) == 0 and path.startswith("/"):
        return path
    return None


def detect_ligand_tools(settings: WslSettings, *, run: Callable[..., Any] | None = None) -> dict[str, str | None]:
    """Probe all ligand tools inside WSL; returns {tool: path-or-None}."""
    return {tool: wsl_which(tool, settings, run=run) for tool in LIGAND_TOOLS}


def missing_ligand_tools(settings: WslSettings, required: Sequence[str] = ("acpype", "antechamber", "obabel"),
                         *, run: Callable[..., Any] | None = None) -> list[str]:
    detected = detect_ligand_tools(settings, run=run)
    return [tool for tool in required if not detected.get(tool)]


# --------------------------------------------------------------------------- #
# Validation + guidance
# --------------------------------------------------------------------------- #
def validate_forcefield(name: str) -> str:
    value = str(name).lower()
    if value not in _ALLOWED_FORCEFIELDS:
        raise ValueError(f"不支持的配体力场：{name}；允许：{sorted(_ALLOWED_FORCEFIELDS)}")
    return value


def validate_charge_method(name: str) -> str:
    value = str(name).lower()
    if value not in _ALLOWED_CHARGE_METHODS:
        raise ValueError(f"不支持的电荷方法：{name}；允许：{sorted(_ALLOWED_CHARGE_METHODS)}")
    return value


def validate_basename(name: str) -> str:
    if not _SAFE_BASENAME.match(str(name)):
        raise ValueError(f"配体名称包含非法字符：{name!r}；只允许字母、数字、下划线（最多 20 个字符）。")
    return str(name)


def install_guidance(settings: WslSettings) -> str:
    """Return the single audited repair entry instead of an unpinned shell recipe."""
    arguments = ["python", "install.py", "install-ligand-environment", "--force"]
    if settings.distribution:
        arguments.extend(["--distribution", settings.distribution])
    command = subprocess.list2cmdline(arguments)
    return (
        "请在 Windows 的 AutoGMX 目录运行以下命令。它会读取固定版本和 SHA256 清单，"
        "不会使用 latest 下载：\n"
        f"{command}\n"
        "无系统 Python 时可直接双击 Setup-Ligand-Env.bat。"
    )


# --------------------------------------------------------------------------- #
# Environment-management support (status table, safe create, verification)
# --------------------------------------------------------------------------- #
# Ligand tools shown in the environment-management table, in a sensible order.
ENV_LIGAND_TOOLS: tuple[str, ...] = (
    "obabel", "acpype", "antechamber", "parmchk2", "tleap", "MCPB.py", "parmed",
)


def wsl_conda_present(settings: WslSettings, *, run: Callable[..., Any] | None = None) -> bool:
    """True if the configured Conda (miniforge) profile script exists inside WSL."""
    root = (settings.conda_root or "~/miniforge3").rstrip("/")
    # No conda_prelude: the env may not exist yet; only check the base install.
    payload = f"test -f {quote_conda_root(root)}/etc/profile.d/conda.sh"
    wsl = _wsl_executable() or "wsl.exe"
    command = [wsl]
    if settings.distribution:
        command += ["-d", settings.distribution]
    command += ["--exec", "bash", "-lc", payload]
    try:
        proc = _run_wsl(command, run=run, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(proc, "returncode", 1) == 0


def validate_conda_env_name(name: str) -> str:
    """Conda env names: letters, digits, dot, dash, underscore (1-40 chars)."""
    if not re.match(r"^[A-Za-z0-9._-]{1,40}$", str(name)):
        raise ValueError(f"非法的 Conda 环境名称：{name!r}")
    return str(name)


def probe_environment(
    settings: WslSettings,
    *,
    run: Callable[..., Any] | None = None,
    windows: bool | None = None,
) -> list[dict[str, Any]]:
    """Return the environment-management status rows (WSL2, distro, conda, tools).

    Each row is ``{component, status, backend, version, detail}``. ``status`` is
    one of ``ok`` / ``missing`` / ``unknown`` so the GUI can colour it. Nothing is
    installed here; this only reads state.
    """
    status = detect_wsl(run=run, windows=windows)
    rows: list[dict[str, Any]] = []

    rows.append({
        "component": "WSL2",
        "status": "ok" if (status.available and status.has_v2()) else ("missing" if not status.available else "unknown"),
        "backend": "Windows",
        "version": "2" if status.has_v2() else "",
        "detail": status.error or (f"默认发行版：{status.default}" if status.default else "未检测到发行版"),
    })

    chosen = status.best_distribution(settings.distribution)
    rows.append({
        "component": "Linux 发行版",
        "status": "ok" if chosen is not None else "missing",
        "backend": "WSL",
        "version": (str(chosen.version) if chosen and chosen.version else ""),
        "detail": (f"{chosen.name}（{chosen.state or '状态未知'}）" if chosen else "未找到；可运行 wsl --install -d Ubuntu"),
    })

    if chosen is None or not status.available:
        # Without a distribution the tool probes cannot run; report them as unknown.
        rows.append({"component": "Miniforge/Conda", "status": "unknown", "backend": "WSL", "version": "", "detail": "需要可用的 WSL 发行版"})
        for tool in ENV_LIGAND_TOOLS:
            rows.append({"component": tool, "status": "unknown", "backend": "WSL", "version": "", "detail": "需要可用的 WSL 发行版"})
        return rows

    probe_settings = settings if settings.distribution else WslSettings(
        distribution=chosen.name, conda_enabled=settings.conda_enabled,
        conda_root=settings.conda_root, conda_environment=settings.conda_environment,
        executable_paths=settings.executable_paths,
    )
    conda_ok = wsl_conda_present(probe_settings, run=run)
    rows.append({
        "component": "Miniforge/Conda",
        "status": "ok" if conda_ok else "missing",
        "backend": "WSL",
        "version": "",
        "detail": (f"{settings.conda_root}（环境 {settings.conda_environment}）" if conda_ok else "未找到 conda.sh；点击安装/修复配体环境"),
    })
    for tool in ENV_LIGAND_TOOLS:
        path = wsl_which(tool, probe_settings, run=run)
        rows.append({
            "component": tool,
            "status": "ok" if path else "missing",
            "backend": "WSL",
            "version": "",
            "detail": path or "缺失",
        })
    return rows


def environment_ready(rows: Sequence[Mapping[str, Any]],
                      required: Sequence[str] = ("acpype", "antechamber", "obabel")) -> bool:
    """Whether every required ligand tool is present in a status-row list."""
    by_name = {str(row.get("component")).lower(): row.get("status") for row in rows}
    return all(by_name.get(tool) == "ok" for tool in required)


def wsl_run_bash(payload: str, settings: WslSettings, *, run: Callable[..., Any] | None = None) -> tuple[int, str]:
    """Run a bash payload inside WSL (no conda prelude) -> (returncode, decoded stdout).

    Used by Conda discovery, which must find conda itself before any environment
    can be activated.
    """
    wsl = _wsl_executable() or "wsl.exe"
    command = [wsl] + (["-d", settings.distribution] if settings.distribution else []) + ["bash", "-lc", payload]
    try:
        proc = _run_wsl(command, run=run, capture_output=True, timeout=90)
    except (OSError, subprocess.SubprocessError):
        return (127, "")
    return (int(getattr(proc, "returncode", 1)), decode_wsl_output(getattr(proc, "stdout", "") or ""))


def discover_wsl_conda(settings: WslSettings, *, run: Callable[..., Any] | None = None):
    """Find an existing WSL Conda env that already has the ligand tools.

    Returns ``(upgraded_settings_or_None, scan)``. When an existing complete
    environment is found (any Conda root, any env name), the returned settings
    point at it so the workflow reuses it instead of expecting ``autogmx-ligand``.
    """
    from .conda_discovery import best_ligand_environment, discover_tool_environments
    scan = discover_tool_environments(lambda payload: wsl_run_bash(payload, settings, run=run))
    env = best_ligand_environment(scan)
    if env is None or scan.conda_base is None:
        return None, scan
    upgraded = WslSettings(
        distribution=settings.distribution,
        conda_enabled=True,
        conda_root=scan.conda_base,
        conda_environment=env.name,
        executable_paths={tool: path for tool, path in env.tools.items() if path},
    )
    return upgraded, scan


def environment_diagnostic_text(settings: WslSettings, rows: Sequence[Mapping[str, Any]]) -> str:
    """Human-readable diagnostic report for the 'export diagnostics' button."""
    lines = ["AutoGMX WSL 环境诊断", "=" * 28]
    lines.append(f"发行版设置：{settings.distribution or '（自动选择）'}")
    lines.append(f"Conda：{settings.conda_root}  环境：{settings.conda_environment}")
    lines.append("")
    lines.append(f"{'组件':<16}{'状态':<8}{'后端':<8}版本/详情")
    for row in rows:
        lines.append(
            f"{str(row.get('component','')):<16}{str(row.get('status','')):<8}"
            f"{str(row.get('backend','')):<8}{row.get('version') or ''} {row.get('detail','')}"
        )
    lines.append("")
    lines.append("安装/修复命令：")
    lines.append(install_guidance(settings))
    return "\n".join(lines)
