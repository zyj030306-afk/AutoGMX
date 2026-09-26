"""WSL distribution discovery for the bootstrap installer.

The installer must not hard-code a particular Ubuntu release.  This module
supports Ubuntu's unversioned Store name (``Ubuntu``), versioned names such as
``Ubuntu-22.04`` / ``Ubuntu-24.04`` and future releases, as well as Debian and
other WSL2 distributions that provide ``bash`` and ``python3``.

Only the Python standard library is used so it remains safe to import from the
zero-dependency bootstrap installer on Python 3.9+.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from autogmx_wsl import (
    WslDistribution,
    decode_wsl_output,
    manual_windows_to_wsl_path,
    parse_wsl_list_quiet as _parse_wsl_list_quiet,
    parse_wsl_list_verbose as _parse_wsl_list_verbose,
)

from .common import run_command

LOG = logging.getLogger("autogmx.installer")
_IGNORED_DISTROS = {"docker-desktop", "docker-desktop-data"}
_UBUNTU_VERSION_RE = re.compile(r"^ubuntu(?:[-_ ]?(\d{2})\.(\d{2}))?$", re.IGNORECASE)


@dataclass(frozen=True)
class WslSelection:
    distribution: str
    linux_root: str
    version: Optional[int] = None


def parse_wsl_list_verbose(text: str) -> List[WslDistribution]:
    """Parse localized ``wsl --list --verbose`` output.

    The header and state labels may be localized.  The numeric WSL version is
    therefore parsed from the final column rather than matching English words.
    """
    return _parse_wsl_list_verbose(text, ignored_names=_IGNORED_DISTROS)


def parse_wsl_list_quiet(text: str) -> List[WslDistribution]:
    return _parse_wsl_list_quiet(text, ignored_names=_IGNORED_DISTROS)


def _run_bytes(command: Sequence[str], timeout: int = 30) -> Tuple[int, bytes, bytes]:
    try:
        process_options = {}
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            process_options["creationflags"] = subprocess.CREATE_NO_WINDOW
        completed = subprocess.run(
            list(command), capture_output=True, text=False, timeout=timeout, shell=False,
            **process_options,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, b"", str(exc).encode("utf-8", errors="replace")
    return completed.returncode, completed.stdout or b"", completed.stderr or b""


def discover_wsl_distributions(
    wsl: str,
    *,
    runner: Optional[Callable[[Sequence[str], int], Tuple[int, bytes, bytes]]] = None,
) -> List[WslDistribution]:
    """Return all installed non-Docker WSL distributions.

    ``--verbose`` is preferred because it reveals WSL1/WSL2 and the default
    marker.  ``--quiet`` is used as a compatibility fallback for older WSL.
    """
    execute = runner or _run_bytes
    code, stdout, stderr = execute([wsl, "--list", "--verbose"], 30)
    verbose_text = decode_wsl_output(stdout)
    distributions = parse_wsl_list_verbose(verbose_text) if code == 0 else []
    if distributions:
        return distributions

    code, stdout, fallback_stderr = execute([wsl, "--list", "--quiet"], 30)
    quiet_text = decode_wsl_output(stdout)
    distributions = parse_wsl_list_quiet(quiet_text) if code == 0 else []
    if not distributions:
        detail = decode_wsl_output(fallback_stderr or stderr).strip()
        if detail:
            LOG.debug("WSL 发行版列表为空：%s", detail[-1000:])
    return distributions


def _ubuntu_version_key(name: str) -> Tuple[int, int, int]:
    match = _UBUNTU_VERSION_RE.match(name.strip())
    if not match:
        return (0, 0, 0)
    if not match.group(1):
        # The generic Store alias usually tracks the current supported Ubuntu.
        return (1, 999, 999)
    return (1, int(match.group(1)), int(match.group(2)))


def ordered_wsl_candidates(
    distributions: Iterable[WslDistribution], preferred: Optional[str] = None,
) -> List[WslDistribution]:
    """Order candidates without imposing an Ubuntu release ceiling.

    Exact preference comes first, followed by the default WSL2 distribution,
    then Ubuntu WSL2 releases from newest to oldest, then other WSL2 systems.
    Unknown-version entries from the quiet fallback remain usable and are tried
    before WSL1 entries.
    """
    items = list(distributions)
    ordered: List[WslDistribution] = []

    def add(item: WslDistribution) -> None:
        if all(existing.name.lower() != item.name.lower() for existing in ordered):
            ordered.append(item)

    preferred_name = (preferred or "").strip().lower()
    if preferred_name:
        for item in items:
            if item.name.lower() == preferred_name:
                add(item)

    for item in items:
        if item.default and item.version == 2:
            add(item)

    ubuntu_v2 = [item for item in items if item.version == 2 and _ubuntu_version_key(item.name)[0]]
    for item in sorted(ubuntu_v2, key=lambda value: _ubuntu_version_key(value.name), reverse=True):
        add(item)

    for item in items:
        if item.version == 2:
            add(item)
    for item in items:
        if item.version is None:
            add(item)
    for item in items:
        if item.default:
            add(item)
    for item in items:
        add(item)
    return ordered


def _translated_root(wsl: str, distribution: str, root: Path) -> Optional[str]:
    translated = run_command(
        [wsl, "-d", distribution, "--exec", "wslpath", "-a", str(root)], timeout=45,
    )
    candidate = translated.stdout.strip().replace("\x00", "") if translated.ok else ""
    if not candidate.startswith("/"):
        candidate = manual_windows_to_wsl_path(root)

    verify_payload = "test -d {} && printf AUTOGMX_ROOT_OK".format(shlex.quote(candidate))
    verified = run_command(
        [wsl, "-d", distribution, "--exec", "bash", "-lc", verify_payload], timeout=60,
    )
    if verified.ok and "AUTOGMX_ROOT_OK" in verified.stdout:
        return candidate
    return None


def select_usable_wsl_distribution(
    wsl: str,
    root: Path,
    *,
    preferred: Optional[str] = None,
) -> Tuple[Optional[WslSelection], List[str], List[WslDistribution]]:
    """Select the first installed WSL2 distro that can run AutoGMX.

    A stale/broken preferred distro does not abort selection; the function falls
    back to Ubuntu 24.04, future Ubuntu releases, or any other usable WSL2 distro.
    """
    distributions = discover_wsl_distributions(wsl)
    diagnostics: List[str] = []
    for item in ordered_wsl_candidates(distributions, preferred):
        if item.version == 1:
            diagnostics.append("{} 是 WSL1".format(item.name))
            continue
        probe = run_command(
            [
                wsl, "-d", item.name, "--exec", "sh", "-lc",
                "command -v bash >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1 && printf AUTOGMX_WSL_READY",
            ],
            timeout=90,
        )
        if not probe.ok or "AUTOGMX_WSL_READY" not in probe.stdout:
            detail = (probe.stderr or probe.stdout or "无法启动或缺少 bash/python3").strip().replace("\n", " ")
            diagnostics.append("{}：{}".format(item.name, detail[-300:]))
            continue
        linux_root = _translated_root(wsl, item.name, root)
        if not linux_root:
            diagnostics.append("{}：无法访问 AutoGMX 所在的 Windows 目录".format(item.name))
            continue
        return WslSelection(item.name, linux_root, item.version), diagnostics, distributions
    return None, diagnostics, distributions


def format_distribution_names(distributions: Iterable[WslDistribution]) -> str:
    values = []
    for item in distributions:
        suffix = " (WSL{})".format(item.version) if item.version else ""
        values.append(item.name + suffix)
    return "、".join(values) if values else "无"
