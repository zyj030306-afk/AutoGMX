"""WSL home/prefix safety regression tests for the ligand environment installer."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from installer.common import InstallerError
from installer.models import CommandResult
from installer.wsl_ligand_installer import (
    REQUIRED_TOOLS,
    _combined_probe_output,
    _home_probe_python_source,
    _install_payload,
    _parse_home_probe,
    _probe_install_location,
    _probe_markers,
    _validated_wsl_installer_path,
    ensure_wsl_ligand_environment,
    recent_wsl_ligand_environment,
)
from installer.wsl_support import WslSelection


def _result(command, code=0, stdout="", stderr="") -> CommandResult:
    return CommandResult([str(item) for item in command], code, stdout, stderr)


def _home_output(
    *,
    passwd_home: str = "/home/test user",
    env_home: str = "/home/fallback",
    source: str = "passwd",
    resolved: str = "/home/test user",
    writable: str = "1",
    free_kib: str = "8388608",
    root_state: str = "missing",
) -> str:
    return "\n".join([
        "AUTOGMX_UID=1000",
        "AUTOGMX_USER=tester",
        f"AUTOGMX_PASSWD_HOME={passwd_home}",
        f"AUTOGMX_ENV_HOME={env_home}",
        f"AUTOGMX_HOME_SOURCE={source}",
        f"AUTOGMX_RESOLVED_HOME={resolved}",
        f"AUTOGMX_HOME_WRITABLE={writable}",
        f"AUTOGMX_FREE_KIB={free_kib}",
        f"AUTOGMX_ROOT_STATE={root_state}",
        "",
    ])


def _empty_home_output() -> str:
    return "\n".join(f"{key}=" for key in (
        "AUTOGMX_UID", "AUTOGMX_USER", "AUTOGMX_PASSWD_HOME",
        "AUTOGMX_ENV_HOME", "AUTOGMX_HOME_SOURCE",
        "AUTOGMX_RESOLVED_HOME", "AUTOGMX_HOME_WRITABLE",
        "AUTOGMX_FREE_KIB", "AUTOGMX_ROOT_STATE",
    )) + "\n"


def test_direct_home_probe_source_compiles_and_has_no_shell_expansion() -> None:
    source = _home_probe_python_source()

    compile(source, "<autogmx-wsl-home-probe>", "exec")
    assert "$" not in source
    for forbidden in ("getent", "awk", "df -", "bash", "sh -c"):
        assert forbidden not in source
    for marker in (
        "AUTOGMX_UID", "AUTOGMX_USER", "AUTOGMX_PASSWD_HOME",
        "AUTOGMX_ENV_HOME", "AUTOGMX_HOME_SOURCE",
        "AUTOGMX_RESOLVED_HOME", "AUTOGMX_HOME_WRITABLE",
        "AUTOGMX_FREE_KIB", "AUTOGMX_ROOT_STATE",
    ):
        assert marker in source


def test_parse_home_probe_prefers_passwd_and_preserves_spaces() -> None:
    location = _parse_home_probe(_home_output(), "Ubuntu")

    assert location.home == "/home/test user"
    assert location.home_source == "passwd"
    assert location.conda_root == "/home/test user/miniforge3"
    assert location.free_kib == 8388608
    assert location.root_state == "missing"


def test_parse_home_probe_accepts_absolute_home_fallback() -> None:
    location = _parse_home_probe(
        _home_output(
            passwd_home="",
            source="environment",
            resolved="/home/fallback",
        ),
        "Ubuntu-24.04",
    )

    assert location.home == "/home/fallback"
    assert location.home_source == "environment"


def test_probe_markers_accept_stderr_bom_nul_ansi_and_prefix() -> None:
    result = _result(
        ["wsl.exe"],
        stdout="launcher noise\r\n",
        stderr=(
            "\ufeff\x1b[32mtrace: AUTOGMX_RESOLVED_HOME=/home/tester\x1b[0m\r\n"
            "AUTOGMX_HOME_WRITABLE=1\x00\r\n"
            "AUTOGMX_FREE_KIB=8388608\r\n"
            "AUTOGMX_ROOT_STATE=missing\r\n"
        ),
    )

    markers = _probe_markers(_combined_probe_output(result))

    assert markers["AUTOGMX_RESOLVED_HOME"] == "/home/tester"
    assert markers["AUTOGMX_HOME_WRITABLE"] == "1"
    assert markers["AUTOGMX_FREE_KIB"] == "8388608"
    assert markers["AUTOGMX_ROOT_STATE"] == "missing"


def test_probe_markers_reject_conflicting_security_values() -> None:
    text = (
        "AUTOGMX_RESOLVED_HOME=/home/a\n"
        "prefix: AUTOGMX_RESOLVED_HOME=/home/b\n"
    )

    with pytest.raises(InstallerError, match="冲突"):
        _probe_markers(text)


def test_home_probe_uses_one_direct_python_exec_and_accepts_stderr_markers() -> None:
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        commands.append(list(map(str, command)))
        return _result(command, stderr=_home_output())

    location, diagnostic = _probe_install_location(runner, "wsl.exe", "Ubuntu")

    assert location.home == "/home/test user"
    assert diagnostic.attempt == "python-direct"
    assert diagnostic.stdout_chars == 0
    assert diagnostic.stderr_chars > 0
    assert len(commands) == 1
    assert commands[0][:6] == [
        "wsl.exe", "-d", "Ubuntu", "--exec", "python3", "-c",
    ]
    assert "$" not in commands[0][6]


def test_real_empty_value_output_fails_once_without_shell_retry() -> None:
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        command = list(map(str, command))
        commands.append(command)
        return _result(command, stdout=_empty_home_output())

    with pytest.raises(InstallerError, match="直接 Python 探针没有返回完整值"):
        _probe_install_location(runner, "wsl.exe", "Ubuntu")

    assert len(commands) == 1
    assert commands[0][3:6] == ["--exec", "python3", "-c"]


def test_home_probe_nonzero_exit_does_not_retry() -> None:
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        commands.append(list(map(str, command)))
        return _result(command, code=17, stderr="bash failed")

    with pytest.raises(InstallerError, match="直接 Python 主目录探针失败"):
        _probe_install_location(runner, "wsl.exe", "Ubuntu")

    assert len(commands) == 1
    assert commands[0][3:6] == ["--exec", "python3", "-c"]


@pytest.mark.parametrize(
    ("output", "message"),
    [
        (_home_output(resolved=""), "绝对路径"),
        (_home_output(resolved="relative/home"), "绝对路径"),
        (_home_output(resolved="/"), "根目录"),
        (_home_output(writable="0"), "不可写"),
        (_home_output(free_kib="4194303"), "4 GiB"),
    ],
)
def test_parse_home_probe_rejects_unsafe_install_locations(output: str, message: str) -> None:
    with pytest.raises(InstallerError, match=message):
        _parse_home_probe(output, "Ubuntu")


def test_install_payload_uses_explicit_prefix_and_clears_inherited_conda() -> None:
    payload = _install_payload(
        "/mnt/c/Users/Test User/Downloads/Miniforge.sh",
        "/home/test user/miniforge3",
    )

    assert "unset PREFIX CONDA_PREFIX CONDA_DEFAULT_ENV" in payload
    assert "root='/home/test user/miniforge3'" in payload
    assert "bash '/mnt/c/Users/Test User/Downloads/Miniforge.sh' -b -p \"$root\"" in payload
    assert 'test -n "$root"' in payload


def test_validated_installer_path_rejects_missing_wsl_file() -> None:
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        commands.append([str(item) for item in command])
        return _result(command, code=43, stderr="missing")

    with pytest.raises(InstallerError, match="WSL.*安装文件"):
        _validated_wsl_installer_path(
            runner, "wsl.exe", "Ubuntu", "/mnt/c/path with spaces/Miniforge.sh",
        )

    assert commands[0][3:6] == ["--exec", "bash", "-lc"]
    assert "'/mnt/c/path with spaces/Miniforge.sh'" in commands[0][-1]


def test_incomplete_miniforge_records_needs_repair_without_download(tmp_path: Path) -> None:
    selection = WslSelection("Ubuntu", "/mnt/c/project", 2)
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        command = [str(item) for item in command]
        commands.append(command)
        if "AUTOGMX_ROOT_STATE" in command[-1]:
            return _result(command, stdout=_home_output(root_state="incomplete"))
        raise AssertionError(f"must stop before download/install: {command}")

    class ForbiddenDownloader:
        def download(self, *_args, **_kwargs):
            raise AssertionError("incomplete prefix must not download Miniforge")

    result = ensure_wsl_ligand_environment(
        tmp_path / "runtime",
        tmp_path,
        windows=True,
        wsl_executable="wsl.exe",
        selector=lambda *_a, **_k: (selection, [], []),
        runner=runner,
        downloader=ForbiddenDownloader(),
    )

    assert result.status == "NEEDS_REPAIR"
    assert result.failure_stage == "home_probe"
    assert result.resolved_home == "/home/test user"
    assert result.repair_path == "/home/test user/miniforge3"
    assert all("rm " not in item[-1] and "mv " not in item[-1] for item in commands)
    payload = json.loads(Path(result.record_path).read_text(encoding="utf-8"))
    assert payload["status"] == "NEEDS_REPAIR"
    assert payload["repair_path"] == "/home/test user/miniforge3"


def test_empty_value_probe_record_uses_one_direct_python_diagnostic(tmp_path: Path) -> None:
    selection = WslSelection("Ubuntu", "/mnt/c/project", 2)
    commands: list[list[str]] = []

    def runner(command, **_kwargs):
        command = list(map(str, command))
        commands.append(command)
        if "AUTOGMX_ROOT_STATE" in command[-1]:
            return _result(command, stdout=_empty_home_output(), stderr="")
        raise AssertionError(f"unexpected command: {command}")

    with pytest.raises(InstallerError, match="直接 Python 探针没有返回完整值"):
        ensure_wsl_ligand_environment(
            tmp_path / "runtime",
            tmp_path,
            windows=True,
            wsl_executable="wsl.exe",
            selector=lambda *_args, **_kwargs: (selection, [], []),
            runner=runner,
        )

    payload = json.loads(
        (tmp_path / "runtime/install/wsl-ligand-environment.json").read_text(
            encoding="utf-8",
        )
    )
    assert len(commands) == 1
    assert commands[0][3:6] == ["--exec", "python3", "-c"]
    assert payload["failure_stage"] == "home_probe"
    assert payload["probe_attempt"] == "python-direct"
    assert payload["probe_returncode"] == 0
    assert payload["probe_stdout_chars"] == len(_empty_home_output())
    assert payload["probe_stderr_chars"] == 0
    assert "AUTOGMX_RESOLVED_HOME=" in payload["probe_output_tail"]
    assert len(payload["probe_output_tail"]) <= 1200


def test_nonzero_direct_probe_record_redacts_sensitive_output(tmp_path: Path) -> None:
    selection = WslSelection("Ubuntu", "/mnt/c/project", 2)
    secret = "proxy=http://user:secret-value@example.test"

    def runner(command, **_kwargs):
        if "AUTOGMX_ROOT_STATE" in str(command[-1]):
            return _result(command, code=17, stderr=secret)
        raise AssertionError(f"unexpected command: {command}")

    with pytest.raises(InstallerError, match="直接 Python 主目录探针失败"):
        ensure_wsl_ligand_environment(
            tmp_path / "runtime",
            tmp_path,
            windows=True,
            wsl_executable="wsl.exe",
            selector=lambda *_args, **_kwargs: (selection, [], []),
            runner=runner,
        )

    payload = json.loads(
        (tmp_path / "runtime/install/wsl-ligand-environment.json").read_text(
            encoding="utf-8",
        )
    )
    assert payload["probe_attempt"] == "python-direct"
    assert payload["probe_returncode"] == 17
    assert "secret-value" not in payload["probe_output_tail"]
    assert "<redacted>" in payload["probe_output_tail"]


def test_v0546_record_without_probe_fields_still_loads(tmp_path: Path) -> None:
    record = tmp_path / "runtime/install/wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "detail": "legacy ready",
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "distribution": "Ubuntu",
        "tools": {name: f"/usr/bin/{name}" for name in REQUIRED_TOOLS},
    }), encoding="utf-8")

    result = recent_wsl_ligand_environment(tmp_path / "runtime")

    assert result is not None and result.ok
    assert result.probe_attempt is None
    assert result.probe_returncode is None
    assert result.probe_output_tail is None


def test_v0547_shell_probe_record_remains_loadable(tmp_path: Path) -> None:
    record = tmp_path / "runtime/install/wsl-ligand-environment.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({
        "status": "PASS",
        "detail": "v0.5.47 ready",
        "checked_utc": datetime.now(timezone.utc).isoformat(),
        "distribution": "Ubuntu",
        "tools": {name: f"/usr/bin/{name}" for name in REQUIRED_TOOLS},
        "probe_attempt": "sh-fallback",
        "probe_returncode": 0,
        "probe_stdout_chars": 171,
        "probe_stderr_chars": 0,
        "probe_output_tail": "historical probe",
    }), encoding="utf-8")

    result = recent_wsl_ligand_environment(tmp_path / "runtime")

    assert result is not None and result.ok and result.reused
    assert result.probe_attempt == "sh-fallback"
    assert result.probe_stdout_chars == 171
