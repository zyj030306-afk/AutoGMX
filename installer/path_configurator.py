"""Post-install PATH configuration for the installed GROMACS/AutoGMX runtime.

Two levels, both standard-library only and safe to run without admin rights:

* Always: write ``activate-autogmx.sh`` / ``activate-autogmx.ps1`` that prepend the
  GROMACS (and private-environment) ``bin`` directories to ``PATH`` for the current
  shell.  Sourcing one of these makes ``gmx`` available without touching anything
  global.
* Opt-in (``--configure-path``): idempotently add a source line to the user's shell
  profile on Linux/WSL, or prepend the directories to the Windows *user* ``PATH``
  via PowerShell (never the machine ``PATH``, never elevation).
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

_MARKER = "# >>> AutoGMX PATH >>>"
_MARKER_END = "# <<< AutoGMX PATH <<<"


def _existing_unique(directories) -> list[str]:
    """Return existing directories as strings, de-duplicated, order preserved."""
    seen: set[str] = set()
    result: list[str] = []
    for directory in directories:
        text = str(directory)
        key = text.lower()
        if text and key not in seen and Path(text).is_dir():
            seen.add(key)
            result.append(text)
    return result


def posix_activation_script(bin_dirs) -> str:
    """Return a bash snippet that prepends the given directories to PATH."""
    exports = "\n".join(f'export PATH={shlex.quote(str(directory))}:"$PATH"' for directory in bin_dirs)
    return (
        "#!/usr/bin/env bash\n"
        "# AutoGMX environment activation - adds GROMACS to PATH for this shell.\n"
        f"{exports}\n"
    )


def _powershell_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def powershell_activation_script(bin_dirs) -> str:
    """Return a PowerShell snippet that prepends the given directories to PATH."""
    lines = "\n".join(f"$env:Path = {_powershell_quote(str(directory) + ';')} + $env:Path" for directory in bin_dirs)
    return (
        "# AutoGMX environment activation - adds GROMACS to PATH for this shell.\n"
        f"{lines}\n"
    )


def write_activation_scripts(install_dir: Path, bin_dirs) -> dict:
    """Write both activation scripts and return their paths and resolved dirs."""
    install_dir = Path(install_dir)
    install_dir.mkdir(parents=True, exist_ok=True)
    resolved = _existing_unique(bin_dirs)
    sh_path = install_dir / "activate-autogmx.sh"
    ps1_path = install_dir / "activate-autogmx.ps1"
    sh_path.write_text(posix_activation_script(resolved), encoding="utf-8")
    ps1_path.write_text(powershell_activation_script(resolved), encoding="utf-8")
    try:
        os.chmod(sh_path, 0o755)
    except OSError:
        pass
    return {"sh": str(sh_path), "ps1": str(ps1_path), "bin_dirs": resolved}


def _profile_block(activate_sh: str) -> str:
    quoted = shlex.quote(activate_sh)
    return (
        f"{_MARKER}\n"
        f"if [ -f {quoted} ]; then . {quoted}; fi\n"
        f"{_MARKER_END}\n"
    )


def append_to_profile(activate_sh: str, profile_path: Path) -> bool:
    """Idempotently add/refresh the AutoGMX source block; return True if changed."""
    profile_path = Path(profile_path)
    block = _profile_block(activate_sh)
    existing = (
        profile_path.read_text(encoding="utf-8", errors="replace")
        if profile_path.is_file() else ""
    )
    if _MARKER in existing:
        updated = re.sub(
            rf"{re.escape(_MARKER)}.*?{re.escape(_MARKER_END)}\n?",
            lambda _match: block, existing, flags=re.S,
        )
        if updated == existing:
            return False
        profile_path.write_text(updated, encoding="utf-8")
        return True
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    with profile_path.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write("\n" + block)
    return True


def configure_posix_profiles(activate_sh: str, home: Path | None = None) -> list[str]:
    """Add the source block to the user's shell profiles; return changed files."""
    home = Path(home) if home else Path(os.environ.get("HOME") or Path.home())
    changed: list[str] = []
    for name in (".bashrc", ".profile"):
        try:
            if append_to_profile(activate_sh, home / name):
                changed.append(str(home / name))
        except OSError:
            continue
    return changed


def configure_windows_user_path(bin_dirs) -> dict:
    """Prepend directories to the Windows *user* PATH via PowerShell (non-admin)."""
    resolved = _existing_unique(bin_dirs)
    if not resolved:
        return {"applied": False, "detail": "没有可用的 bin 目录"}
    joined = ";".join(resolved).replace("'", "''")
    script = (
        f"$add = '{joined}';"
        "$cur = [Environment]::GetEnvironmentVariable('Path','User');"
        "$parts = @($add -split ';') + @(($cur -split ';'));"
        "$seen=@{}; $out=@();"
        "foreach ($p in $parts) { if ($p -and -not $seen.ContainsKey($p.ToLower())) { $seen[$p.ToLower()]=$true; $out+=$p } }"
        "[Environment]::SetEnvironmentVariable('Path', ($out -join ';'), 'User');"
        "$sig='[DllImport(\"user32.dll\",SetLastError=true,CharSet=CharSet.Auto)]public static extern IntPtr SendMessageTimeout(IntPtr h,uint m,UIntPtr w,string l,uint f,uint t,out UIntPtr r);';"
        "try { $t=Add-Type -MemberDefinition $sig -Name AutoGMXPathBroadcast -Namespace Win32 -PassThru; $r=[UIntPtr]::Zero; [void]$t::SendMessageTimeout([IntPtr]0xffff,0x1A,[UIntPtr]::Zero,'Environment',2,5000,[ref]$r) } catch {} ;"
        "Write-Output 'AutoGMX user PATH updated'"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0),
        )
        return {
            "applied": result.returncode == 0,
            "detail": (result.stdout or result.stderr).strip()[-500:],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"applied": False, "detail": str(exc)}


def configure_path(
    install_dir: Path,
    bin_dirs,
    *,
    apply_profile: bool = False,
    windows: bool | None = None,
) -> dict:
    """Write activation scripts and, if requested, update the user profile/PATH."""
    windows = (os.name == "nt") if windows is None else windows
    scripts = write_activation_scripts(install_dir, bin_dirs)
    outcome: dict = {
        "activation_scripts": scripts,
        "profile_updated": [],
        "user_path_updated": None,
        "applied": False,
    }
    if apply_profile:
        if windows:
            outcome["user_path_updated"] = configure_windows_user_path(scripts["bin_dirs"])
            outcome["applied"] = bool(outcome["user_path_updated"].get("applied"))
        else:
            outcome["profile_updated"] = configure_posix_profiles(scripts["sh"])
            outcome["applied"] = bool(outcome["profile_updated"])
    return outcome


def summarize(outcome: dict) -> str:
    """Human-readable one-liner for install logs and the self-check report."""
    scripts = outcome.get("activation_scripts", {})
    bin_dirs = ", ".join(scripts.get("bin_dirs", [])) or "无"
    parts = [f"已写激活脚本（{scripts.get('sh', '')}, {scripts.get('ps1', '')}）；GROMACS bin：{bin_dirs}"]
    if outcome.get("applied"):
        if outcome.get("profile_updated"):
            parts.append("已写入 shell 配置：" + ", ".join(outcome["profile_updated"]))
        elif outcome.get("user_path_updated"):
            parts.append("已更新 Windows 用户 PATH：" + str(outcome["user_path_updated"].get("detail", "")))
    else:
        parts.append("未修改全局 PATH；需要时可 source 上面的激活脚本，或加 --configure-path 自动写入")
    return "；".join(parts)
