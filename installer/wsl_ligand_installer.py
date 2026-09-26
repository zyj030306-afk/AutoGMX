"""Verified, resumable installation of the WSL ligand tool environment."""

from __future__ import annotations

import json
import hashlib
import logging
import os
import platform
import posixpath
import re
import shlex
import shutil
import urllib.parse
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .common import InstallerError, redact, run_command
from .downloader import Downloader, verify_sha256
from .manifest import load_manifest
from .wsl_support import manual_windows_to_wsl_path, select_usable_wsl_distribution


ENVIRONMENT_NAME = "autogmx-ligand"
CONDA_ROOT = "~/miniforge3"
REQUIRED_TOOLS = (
    "acpype", "antechamber", "parmchk2", "tleap", "obabel", "MCPB.py", "parmed",
)
PASS_CACHE_TTL = timedelta(hours=24)
MINIMUM_FREE_KIB = 4 * 1024 * 1024
LOG = logging.getLogger("autogmx.installer")
ANSI_ESCAPE_RE = re.compile(
    r"\x1B(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))"
)
MARKER_RE = re.compile(r"(AUTOGMX_[A-Z0-9_]+)=([^\r\n]*)")
SECURITY_MARKERS = {
    "AUTOGMX_RESOLVED_HOME",
    "AUTOGMX_HOME_WRITABLE",
    "AUTOGMX_FREE_KIB",
    "AUTOGMX_ROOT_STATE",
}


class MissingProbeMarkers(InstallerError):
    """The probe ran, but did not return the required location markers."""


@dataclass(frozen=True)
class WslInstallLocation:
    distribution: str
    uid: str
    linux_user: str
    home: str
    home_source: str
    conda_root: str
    free_kib: int
    root_state: str


@dataclass(frozen=True)
class WslProbeDiagnostic:
    attempt: str
    returncode: int
    stdout_chars: int
    stderr_chars: int
    output_tail: str


class WslProbeError(InstallerError):
    def __init__(self, message: str, diagnostic: WslProbeDiagnostic) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic


@dataclass(frozen=True)
class WslLigandEnvironmentResult:
    status: str
    detail: str
    checked_utc: str
    distribution: str | None = None
    conda_root: str = CONDA_ROOT
    conda_environment: str = ENVIRONMENT_NAME
    tools: dict[str, str] = field(default_factory=dict)
    reused: bool = False
    record_path: str | None = None
    failure_stage: str | None = None
    linux_user: str | None = None
    resolved_home: str | None = None
    installer_path: str | None = None
    repair_path: str | None = None
    probe_attempt: str | None = None
    probe_returncode: int | None = None
    probe_stdout_chars: int | None = None
    probe_stderr_chars: int | None = None
    probe_output_tail: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "PASS"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_paths(prefix: Path) -> tuple[Path, Path]:
    directory = prefix / "install"
    return directory / "wsl-ligand-environment.json", directory / "wsl-ligand-environment-history.jsonl"


def _write_record(prefix: Path, result: WslLigandEnvironmentResult) -> WslLigandEnvironmentResult:
    latest, history = _record_paths(prefix)
    latest.parent.mkdir(parents=True, exist_ok=True)
    result = replace(result, record_path=str(latest))
    payload = result.to_dict()
    temporary = latest.with_suffix(latest.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, latest)
    with history.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return result


def _from_payload(payload: dict[str, Any], record_path: Path) -> WslLigandEnvironmentResult:
    return WslLigandEnvironmentResult(
        status=str(payload.get("status") or "UNKNOWN"),
        detail=str(payload.get("detail") or ""),
        checked_utc=str(payload.get("checked_utc") or ""),
        distribution=str(payload["distribution"]) if payload.get("distribution") else None,
        conda_root=str(payload.get("conda_root") or CONDA_ROOT),
        conda_environment=str(payload.get("conda_environment") or ENVIRONMENT_NAME),
        tools={str(key): str(value) for key, value in dict(payload.get("tools") or {}).items()},
        reused=bool(payload.get("reused")),
        record_path=str(record_path),
        failure_stage=str(payload["failure_stage"]) if payload.get("failure_stage") else None,
        linux_user=str(payload["linux_user"]) if payload.get("linux_user") else None,
        resolved_home=str(payload["resolved_home"]) if payload.get("resolved_home") else None,
        installer_path=str(payload["installer_path"]) if payload.get("installer_path") else None,
        repair_path=str(payload["repair_path"]) if payload.get("repair_path") else None,
        probe_attempt=str(payload["probe_attempt"]) if payload.get("probe_attempt") else None,
        probe_returncode=(
            int(payload["probe_returncode"])
            if payload.get("probe_returncode") is not None else None
        ),
        probe_stdout_chars=(
            int(payload["probe_stdout_chars"])
            if payload.get("probe_stdout_chars") is not None else None
        ),
        probe_stderr_chars=(
            int(payload["probe_stderr_chars"])
            if payload.get("probe_stderr_chars") is not None else None
        ),
        probe_output_tail=(
            str(payload["probe_output_tail"])
            if payload.get("probe_output_tail") is not None else None
        ),
    )


def _cached_pass(prefix: Path, *, force: bool) -> WslLigandEnvironmentResult | None:
    if force:
        return None
    latest, _history = _record_paths(prefix)
    if not latest.is_file():
        return None
    try:
        payload = json.loads(latest.read_text(encoding="utf-8"))
        checked = datetime.fromisoformat(str(payload["checked_utc"]).replace("Z", "+00:00"))
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        result = _from_payload(payload, latest)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    if (
        result.status != "PASS"
        or datetime.now(timezone.utc) - checked > PASS_CACHE_TTL
        or not all(result.tools.get(name) for name in REQUIRED_TOOLS)
    ):
        return None
    return replace(result, reused=True, detail="复用 24 小时内已通过的 WSL 配体环境检查记录。")


def recent_wsl_ligand_environment(
    prefix: Path,
) -> WslLigandEnvironmentResult | None:
    """Return a current verified PASS record without probing or modifying WSL."""
    return _cached_pass(Path(prefix).expanduser().resolve(), force=False)


def _invoke(runner: Callable[..., Any], command: list[str], *, timeout: int, check: bool = False):
    return runner(command, timeout=timeout, check=check)


def _home_probe_python_source() -> str:
    return """import os
import pwd
import shutil

def clean(value):
    return str(value).replace("\\r", " ").replace("\\n", " ")

def emit(key, value):
    print(f"{key}={clean(value)}")

uid = os.getuid()
try:
    passwd_entry = pwd.getpwuid(uid)
except KeyError:
    linux_user = ""
    passwd_home = ""
else:
    linux_user = passwd_entry.pw_name
    passwd_home = passwd_entry.pw_dir
env_home = os.environ.get("HOME", "")
if os.path.isabs(passwd_home):
    home_source = "passwd"
    resolved_home = passwd_home
elif os.path.isabs(env_home):
    home_source = "environment"
    resolved_home = env_home
else:
    home_source = "none"
    resolved_home = ""
home_writable = 0
free_kib = 0
root_state = "missing"
if resolved_home and os.path.isdir(resolved_home):
    home_writable = int(os.access(resolved_home, os.W_OK))
    try:
        free_kib = shutil.disk_usage(resolved_home).free // 1024
    except OSError:
        free_kib = 0
    root = os.path.join(resolved_home, "miniforge3")
    profile = os.path.join(root, "etc", "profile.d", "conda.sh")
    conda = os.path.join(root, "bin", "conda")
    if os.path.isfile(profile) and os.path.isfile(conda) and os.access(conda, os.X_OK):
        root_state = "complete"
    elif os.path.exists(root):
        root_state = "incomplete"
emit("AUTOGMX_UID", uid)
emit("AUTOGMX_USER", linux_user)
emit("AUTOGMX_PASSWD_HOME", passwd_home)
emit("AUTOGMX_ENV_HOME", env_home)
emit("AUTOGMX_HOME_SOURCE", home_source)
emit("AUTOGMX_RESOLVED_HOME", resolved_home)
emit("AUTOGMX_HOME_WRITABLE", home_writable)
emit("AUTOGMX_FREE_KIB", free_kib)
emit("AUTOGMX_ROOT_STATE", root_state)
"""


def _combined_probe_output(result: Any) -> str:
    return "\n".join(part for part in (result.stdout, result.stderr) if part)


def _probe_diagnostic(result: Any, attempt: str) -> WslProbeDiagnostic:
    combined = _combined_probe_output(result)
    return WslProbeDiagnostic(
        attempt=attempt,
        returncode=int(result.returncode),
        stdout_chars=len(result.stdout or ""),
        stderr_chars=len(result.stderr or ""),
        output_tail=redact(combined[-1200:])[-1200:],
    )


def _probe_record_fields(diagnostic: WslProbeDiagnostic | None) -> dict[str, Any]:
    if diagnostic is None:
        return {}
    return {
        "probe_attempt": diagnostic.attempt,
        "probe_returncode": diagnostic.returncode,
        "probe_stdout_chars": diagnostic.stdout_chars,
        "probe_stderr_chars": diagnostic.stderr_chars,
        "probe_output_tail": diagnostic.output_tail,
    }


def _probe_markers(text: str) -> dict[str, str]:
    normalized = ANSI_ESCAPE_RE.sub(
        "", text.replace("\ufeff", "").replace("\x00", ""),
    )
    values: dict[str, str] = {}
    for match in MARKER_RE.finditer(normalized):
        key, value = match.group(1), match.group(2).strip()
        previous = values.get(key)
        if key in SECURITY_MARKERS and previous and value and previous != value:
            raise InstallerError(f"WSL 探针返回冲突的安全标记：{key}")
        if value or key not in values:
            values[key] = value
    return values


def _parse_home_probe(text: str, distribution: str) -> WslInstallLocation:
    values = _probe_markers(text)
    home = values.get("AUTOGMX_RESOLVED_HOME", "")
    if not home:
        raise MissingProbeMarkers("WSL 主目录探针没有返回必要的绝对路径标记。")
    if not home.startswith("/"):
        raise InstallerError("无法确定 WSL 用户主目录的绝对路径，已停止安装。")
    if home == "/":
        raise InstallerError("拒绝把 Miniforge 安装到 WSL 根目录。")
    if values.get("AUTOGMX_HOME_WRITABLE") != "1":
        raise InstallerError(f"WSL 用户主目录不可写：{home}")
    try:
        free_kib = int(values.get("AUTOGMX_FREE_KIB", "0"))
    except ValueError as exc:
        raise InstallerError("无法读取 WSL 用户主目录的剩余空间。") from exc
    if free_kib < MINIMUM_FREE_KIB:
        available_gib = free_kib / 1024 / 1024
        raise InstallerError(
            f"WSL 用户主目录剩余空间不足 4 GiB（当前约 {available_gib:.1f} GiB）。"
        )
    root_state = values.get("AUTOGMX_ROOT_STATE", "")
    if root_state not in {"missing", "complete", "incomplete"}:
        raise InstallerError("无法判断 WSL Miniforge 安装目录状态。")
    return WslInstallLocation(
        distribution=distribution,
        uid=values.get("AUTOGMX_UID", ""),
        linux_user=values.get("AUTOGMX_USER", ""),
        home=home.rstrip("/"),
        home_source=values.get("AUTOGMX_HOME_SOURCE", "unknown"),
        conda_root=posixpath.join(home, "miniforge3"),
        free_kib=free_kib,
        root_state=root_state,
    )


def _probe_install_location(
    runner: Callable[..., Any], wsl: str, distribution: str,
) -> tuple[WslInstallLocation, WslProbeDiagnostic]:
    command = [
        wsl, "-d", distribution, "--exec", "python3", "-c",
        _home_probe_python_source(),
    ]
    result = _invoke(runner, command, timeout=60)
    diagnostic = _probe_diagnostic(result, "python-direct")
    if not result.ok:
        detail = diagnostic.output_tail or "no output"
        raise WslProbeError(f"WSL 直接 Python 主目录探针失败：{detail}", diagnostic)
    try:
        location = _parse_home_probe(_combined_probe_output(result), distribution)
    except MissingProbeMarkers as exc:
        raise WslProbeError(
            "WSL 直接 Python 探针没有返回完整值；阶段=home_probe，"
            "输出通道统计已写入状态记录。",
            diagnostic,
        ) from exc
    except InstallerError as exc:
        raise WslProbeError(str(exc), diagnostic) from exc
    return location, diagnostic


def _probe_payload(conda_root: str = CONDA_ROOT) -> str:
    tool_names = " ".join(shlex.quote(name) for name in REQUIRED_TOOLS)
    root_assignment = (
        'root="$HOME/miniforge3"'
        if conda_root == CONDA_ROOT else f"root={shlex.quote(conda_root)}"
    )
    return f"""set -eu
{root_assignment}
profile=\"$root/etc/profile.d/conda.sh\"
test -f \"$profile\"
. \"$profile\"
conda activate {shlex.quote(ENVIRONMENT_NAME)}
for tool in {tool_names}; do
    path=$(command -v \"$tool\")
    test -n \"$path\"
    printf 'AUTOGMX_TOOL:%s=%s\\n' \"$tool\" \"$path\"
done
printf 'AUTOGMX_LIGAND_READY\\n'
"""


def _parse_tools(text: str) -> dict[str, str]:
    tools: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("AUTOGMX_TOOL:") or "=" not in line:
            continue
        name, value = line[len("AUTOGMX_TOOL:"):].split("=", 1)
        if name in REQUIRED_TOOLS and value.strip():
            tools[name] = value.strip()
    return tools


def _probe_environment(
    runner: Callable[..., Any], wsl: str, distribution: str, conda_root: str = CONDA_ROOT,
):
    command = [wsl, "-d", distribution, "--exec", "bash", "-lc", _probe_payload(conda_root)]
    result = _invoke(runner, command, timeout=180)
    tools = _parse_tools(result.stdout)
    ok = result.ok and "AUTOGMX_LIGAND_READY" in result.stdout and all(
        name in tools for name in REQUIRED_TOOLS
    )
    return ok, tools, result


def _download_miniforge(
    prefix: Path,
    architecture: str,
    *,
    proxy: str | None,
    downloader: Downloader | None,
) -> Path:
    tags = {
        "x86_64": "linux-64", "amd64": "linux-64",
        "aarch64": "linux-aarch64", "arm64": "linux-aarch64",
    }
    tag = tags.get(architecture.strip().lower())
    if not tag:
        raise InstallerError(f"不支持的 WSL CPU 架构：{architecture.strip() or 'unknown'}")
    spec = load_manifest()["artifacts"]["miniforge"]
    asset = spec["assets"].get(tag)
    expected = spec.get("sha256", {}).get(asset)
    if not asset or not expected:
        raise InstallerError(f"下载清单缺少 Miniforge {tag} 资产或 SHA256。")
    fetcher = downloader or Downloader(prefix / "downloads", proxy=proxy)
    cache_root = Path(getattr(fetcher, "cache_dir", prefix / "downloads"))
    cached_installer = cache_root / asset
    if cached_installer.is_file():
        try:
            verify_sha256(cached_installer, expected)
        except InstallerError:
            pass
        else:
            LOG.info(
                "复用已通过 SHA256 校验的 WSL Miniforge 缓存：%s",
                cached_installer,
            )
            return cached_installer
    raw_bases = [
        str(spec["base_url"]),
        *map(str, spec.get("fallback_base_urls") or []),
    ]
    base_urls = list(dict.fromkeys(
        url.rstrip("/") for url in raw_bases if url.strip()
    ))
    errors: list[str] = []
    for index, base_url in enumerate(base_urls):
        source_name = _miniforge_source_name(base_url, index)
        url = f"{base_url}/{asset}"
        LOG.info("下载 WSL Miniforge：来源=%s；资产=%s", source_name, asset)
        try:
            result = fetcher.download(url, asset, expected)
        except InstallerError as exc:
            errors.append(f"{source_name}: {exc}")
            LOG.warning("WSL Miniforge 来源失败：%s：%s", source_name, exc)
            continue
        LOG.info(
            "WSL Miniforge 已通过 SHA256 校验：来源=%s；文件=%s",
            source_name, result,
        )
        return result
    cache_dir = prefix / "downloads"
    raise InstallerError(
        "所有 WSL Miniforge 下载来源均失败；"
        + "；".join(errors)
        + f"。可将官方文件 {asset} 放入 {cache_dir} 后重试，程序会先校验固定 SHA256。"
    )


def _miniforge_source_name(url: str, index: int) -> str:
    host = urllib.parse.urlparse(url).netloc.casefold()
    if host == "github.com":
        return "GitHub 官方源"
    if host == "mirrors.ustc.edu.cn":
        return "USTC 镜像"
    return f"HTTPS 备用源 {index + 1}"


def _windows_wsl_path(runner: Callable[..., Any], wsl: str, distribution: str, source: Path) -> str:
    translated = _invoke(
        runner, [wsl, "-d", distribution, "--exec", "wslpath", "-a", str(source)], timeout=60,
    )
    value = translated.stdout.strip().replace("\x00", "") if translated.ok else ""
    return value if value.startswith("/") else manual_windows_to_wsl_path(source)


def _installer_path_probe_payload(installer_path: str) -> str:
    return f"""set -eu
installer={shlex.quote(installer_path)}
case "$installer" in /*) ;; *) exit 42 ;; esac
test -f "$installer"
test -r "$installer"
test -s "$installer"
printf 'AUTOGMX_INSTALLER_PATH_OK=%s\n' "$installer"
"""


def _validated_wsl_installer_path(
    runner: Callable[..., Any], wsl: str, distribution: str, installer_path: str,
) -> str:
    result = _invoke(
        runner,
        [wsl, "-d", distribution, "--exec", "bash", "-lc", _installer_path_probe_payload(installer_path)],
        timeout=60,
    )
    marker = _probe_markers(result.stdout).get("AUTOGMX_INSTALLER_PATH_OK", "")
    if not result.ok or marker != installer_path:
        detail = (result.stderr or result.stdout or "no output")[-1200:]
        raise InstallerError(f"WSL 无法读取已校验的 Miniforge 安装文件：{installer_path}；{detail}")
    return marker


def _install_payload(installer_path: str, conda_root: str = CONDA_ROOT) -> str:
    packages = "python=3.11 ambertools acpype openbabel"
    root_assignment = (
        'root="$HOME/miniforge3"'
        if conda_root == CONDA_ROOT else f"root={shlex.quote(conda_root)}"
    )
    return f"""set -eu
unset PREFIX CONDA_PREFIX CONDA_DEFAULT_ENV
{root_assignment}
test -n "$root"
case "$root" in /*) ;; *) echo 'Invalid absolute Miniforge prefix.' >&2; exit 42 ;; esac
profile=\"$root/etc/profile.d/conda.sh\"
if [ ! -f \"$profile\" ]; then
    if [ -e \"$root\" ]; then
        echo 'Existing ~/miniforge3 is incomplete; refusing to overwrite it.' >&2
        exit 41
    fi
    bash {shlex.quote(installer_path)} -b -p \"$root\"
fi
. \"$profile\"
export CONDA_AUTO_UPDATE_CONDA=false
if [ -d \"$root/envs/{ENVIRONMENT_NAME}/conda-meta\" ]; then
    conda install -n {ENVIRONMENT_NAME} -c conda-forge -y {packages}
else
    conda create -n {ENVIRONMENT_NAME} -c conda-forge -y {packages}
fi
"""


def ensure_wsl_ligand_environment(
    prefix: Path,
    project_root: Path,
    *,
    proxy: str | None = None,
    force: bool = False,
    allow_wsl_install: bool = False,
    preferred: str | None = None,
    windows: bool | None = None,
    runner: Callable[..., Any] = run_command,
    selector: Callable[..., Any] = select_usable_wsl_distribution,
    downloader: Downloader | None = None,
    wsl_executable: str | None = None,
) -> WslLigandEnvironmentResult:
    """Serialize requests for one runtime; concurrent callers share the outcome."""
    from workflow.state_machine.store import _file_lock, _write_text_atomic

    prefix = Path(prefix).expanduser().resolve()
    requested_at = datetime.now(timezone.utc)
    # Stable desired environment, never observed paths/versions after installation.
    desired = {"distribution": preferred, "conda_root": CONDA_ROOT,
               "environment": ENVIRONMENT_NAME, "policy_generation": 1}
    key = hashlib.sha256(json.dumps(desired, sort_keys=True).encode()).hexdigest()
    receipt = prefix / "install" / ("runtime-request-" + key + ".json")
    # Serialize all environment modifications sharing this prefix because the
    # legacy install/history files themselves are shared across distributions.
    with _file_lock(prefix / "install" / ".runtime-install.lock", timeout=3600):
        try:
            previous = json.loads(receipt.read_text(encoding="utf-8"))
            completed = datetime.fromisoformat(previous["completed_utc"])
            if completed >= requested_at:
                if previous.get("error"):
                    raise InstallerError(previous["error"])
                return replace(_from_payload(previous["result"], receipt), reused=True)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        cached = _cached_pass(prefix, force=False)
        different_distribution = bool(preferred and cached and cached.distribution != preferred)
        try:
            result = _ensure_wsl_ligand_environment(
                prefix, project_root, proxy=proxy, force=force or different_distribution,
                allow_wsl_install=allow_wsl_install, preferred=preferred, windows=windows,
                runner=runner, selector=selector, downloader=downloader,
                wsl_executable=wsl_executable)
        except Exception as exc:
            _write_text_atomic(receipt, json.dumps({
                "completed_utc": _now(), "error": str(exc), "desired": desired}))
            raise
        _write_text_atomic(receipt, json.dumps({
            "completed_utc": _now(), "result": result.to_dict(), "desired": desired}))
        return result


def _ensure_wsl_ligand_environment(
    prefix: Path,
    project_root: Path,
    *,
    proxy: str | None = None,
    force: bool = False,
    allow_wsl_install: bool = False,
    preferred: str | None = None,
    windows: bool | None = None,
    runner: Callable[..., Any] = run_command,
    selector: Callable[..., Any] = select_usable_wsl_distribution,
    downloader: Downloader | None = None,
    wsl_executable: str | None = None,
) -> WslLigandEnvironmentResult:
    """Install and verify the WSL ACPYPE toolchain, retaining every outcome."""
    prefix = prefix.expanduser().resolve()
    project_root = project_root.expanduser().resolve()
    cached = _cached_pass(prefix, force=force)
    if cached:
        return cached

    is_windows = platform.system() == "Windows" if windows is None else windows
    if not is_windows:
        return _write_record(prefix, WslLigandEnvironmentResult(
            "SKIPPED", "当前系统不是原生 Windows；主 Linux 环境已经包含配体工具。", _now(),
        ))

    wsl = wsl_executable or shutil.which("wsl") or shutil.which("wsl.exe")
    if not wsl:
        system_root = os.environ.get("SystemRoot")
        candidate = Path(system_root, "System32", "wsl.exe") if system_root else None
        if candidate and candidate.is_file():
            wsl = str(candidate)
    if not wsl:
        return _write_record(prefix, WslLigandEnvironmentResult(
            "MISSING", "找不到 wsl.exe，无法安装自动配体参数化环境。", _now(),
        ))

    failure_stage = "distribution_selection"
    location: WslInstallLocation | None = None
    probe_diagnostic: WslProbeDiagnostic | None = None
    linux_installer: str | None = None
    try:
        selection, diagnostics, installed = selector(wsl, project_root, preferred=preferred)
        if selection is None:
            if installed:
                detail = "；".join(diagnostics[-5:]) if diagnostics else "WSL 发行版尚未完成首次初始化。"
                return _write_record(prefix, WslLigandEnvironmentResult(
                    "NEEDS_INITIALIZATION", detail, _now(),
                ))
            if not allow_wsl_install:
                return _write_record(prefix, WslLigandEnvironmentResult(
                    "MISSING", "尚未安装可用的 WSL2 Linux 发行版。", _now(),
                ))
            distribution = os.environ.get("AUTOGMX_WSL_INSTALL_DISTRIBUTION", "Ubuntu").strip() or "Ubuntu"
            _invoke(
                runner, [wsl, "--install", "-d", distribution, "--no-launch"],
                timeout=1800, check=True,
            )
            return _write_record(prefix, WslLigandEnvironmentResult(
                "PENDING_REBOOT",
                f"已请求安装 WSL2/{distribution}；按 Windows 提示重启后再次点击 AutoGMX.bat 将继续安装。",
                _now(), distribution=distribution,
            ))

        distribution = selection.distribution
        failure_stage = "home_probe"
        location, probe_diagnostic = _probe_install_location(runner, wsl, distribution)
        if location.root_state == "incomplete":
            return _write_record(prefix, WslLigandEnvironmentResult(
                "NEEDS_REPAIR",
                "检测到残缺的 WSL Miniforge 目录。AutoGMX 未删除或覆盖旧文件；"
                f"请备份后手动移走该目录，再重新点击预检：{location.conda_root}",
                _now(),
                distribution=distribution,
                conda_root=location.conda_root,
                failure_stage=failure_stage,
                linux_user=location.linux_user,
                resolved_home=location.home,
                repair_path=location.conda_root,
                **_probe_record_fields(probe_diagnostic),
            ))

        failure_stage = "environment_probe"
        ready, tools, probe = _probe_environment(
            runner, wsl, distribution, location.conda_root,
        )
        if ready:
            return _write_record(prefix, WslLigandEnvironmentResult(
                "PASS", "现有 WSL 配体环境已验证，未重复安装。", _now(),
                distribution=distribution, conda_root=location.conda_root,
                tools=tools, reused=True, linux_user=location.linux_user,
                resolved_home=location.home,
                **_probe_record_fields(probe_diagnostic),
            ))

        failure_stage = "architecture_probe"
        architecture = _invoke(
            runner, [wsl, "-d", distribution, "--exec", "uname", "-m"], timeout=60, check=True,
        ).stdout.strip()
        failure_stage = "download"
        installer = _download_miniforge(
            prefix, architecture, proxy=proxy, downloader=downloader,
        )
        failure_stage = "installer_path_translation"
        linux_installer = _windows_wsl_path(runner, wsl, distribution, installer)
        failure_stage = "installer_path_validation"
        linux_installer = _validated_wsl_installer_path(
            runner, wsl, distribution, linux_installer,
        )
        failure_stage = "conda_environment_install"
        _invoke(
            runner,
            [wsl, "-d", distribution, "--exec", "bash", "-lc", _install_payload(
                linux_installer, location.conda_root,
            )],
            timeout=7200,
            check=True,
        )
        failure_stage = "final_environment_probe"
        ready, tools, final_probe = _probe_environment(
            runner, wsl, distribution, location.conda_root,
        )
        if not ready:
            detail = (final_probe.stderr or final_probe.stdout or probe.stderr or probe.stdout)[-2000:]
            raise InstallerError(f"WSL 配体工具安装后验证失败：{detail}")
        return _write_record(prefix, WslLigandEnvironmentResult(
            "PASS", "Miniforge、AmberTools、ACPYPE 与 Open Babel 已安装并验证。", _now(),
            distribution=distribution, conda_root=location.conda_root,
            tools=tools, linux_user=location.linux_user,
            resolved_home=location.home, installer_path=linux_installer,
            **_probe_record_fields(probe_diagnostic),
        ))
    except (InstallerError, OSError, ValueError) as exc:
        if isinstance(exc, WslProbeError):
            probe_diagnostic = exc.diagnostic
        failed = _write_record(prefix, WslLigandEnvironmentResult(
            "FAIL", str(exc), _now(), distribution=getattr(locals().get("selection"), "distribution", None),
            conda_root=location.conda_root if location else CONDA_ROOT,
            failure_stage=failure_stage,
            linux_user=location.linux_user if location else None,
            resolved_home=location.home if location else None,
            installer_path=linux_installer,
            repair_path=(
                location.conda_root
                if location and location.root_state == "incomplete" else None
            ),
            **_probe_record_fields(probe_diagnostic),
        ))
        raise InstallerError(f"WSL 配体环境安装失败：{exc}；记录：{failed.record_path}") from exc
