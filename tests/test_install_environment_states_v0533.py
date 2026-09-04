"""Private-environment state machine and interrupted-install regressions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import pytest

from installer.common import InstallerError
from installer.environment_manager import EnvironmentManager, robust_rmtree
from installer.models import CommandResult


def _manager(tmp_path: Path, monkeypatch, *, env_prefix: Path | None = None) -> EnvironmentManager:
    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    definition = "dependencies:\n  - python=3.12\n  - imageio\n"
    for name in ("environment.yml", "environment-python.yml", "environment-python-win.yml"):
        (root / name).write_text(definition, encoding="utf-8")
    (root / "pyproject.toml").write_text(
        '[project]\nname="fixture"\nversion="1"\n', encoding="utf-8",
    )
    monkeypatch.setattr(
        EnvironmentManager, "_short_windows_cache", lambda self: self.prefix / "pkgs",
    )
    return EnvironmentManager(tmp_path / "runtime", root, env_prefix=env_prefix)


def _python(manager: EnvironmentManager) -> Path:
    return manager.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")


def _make_conda_prefix(manager: EnvironmentManager, *, payload: bytes = b"python") -> None:
    python = _python(manager)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(payload)
    history = manager.env_prefix / "conda-meta" / "history"
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text("created", encoding="utf-8")


def _env_file(manager: EnvironmentManager) -> Path:
    return manager.project_root / (
        "environment-python-win.yml" if os.name == "nt" else "environment-python.yml"
    )


def _record_pass(manager: EnvironmentManager) -> str:
    env_file = _env_file(manager)
    fingerprint = manager._environment_fingerprint(env_file, include_gromacs=False)
    manager._set_environment_state(
        "reusable", action="test-record", detail="fixture", owned=True,
        record_matches=True, python_present=True, conda_history_present=True,
        probe_ok=True,
    )
    manager._write_environment_record(
        "PASS", fingerprint=fingerprint, env_file=env_file,
        include_gromacs=False, detail="fixture pass",
    )
    return fingerprint


def _ok(command, stdout: str = "") -> CommandResult:
    argv = [str(item) for item in command]
    return CommandResult(argv, 0, stdout, "")


def test_robust_rmtree_refuses_to_report_success_when_tree_remains(tmp_path, monkeypatch):
    target = tmp_path / "locked"
    target.mkdir()
    (target / "busy.dll").write_bytes(b"x")
    monkeypatch.setattr("installer.environment_manager.shutil.rmtree", lambda *_a, **_k: None)
    with pytest.raises(OSError, match="仍然存在"):
        robust_rmtree(target, attempts=1, delay=0)
    assert target.is_dir()


def test_rmtree_onerror_retry_is_not_swallowed(tmp_path, monkeypatch):
    target = tmp_path / "locked-callback"
    target.mkdir()
    busy = target / "busy.dll"
    busy.write_bytes(b"x")

    def fake_rmtree(_path, *, onerror):
        original = PermissionError(13, "Access is denied", str(busy))

        def fail_again(_item):
            raise PermissionError(13, "Access is denied", str(busy))

        onerror(fail_again, str(busy), (PermissionError, original, None))

    monkeypatch.setattr("installer.environment_manager.shutil.rmtree", fake_rmtree)
    with pytest.raises(OSError):
        robust_rmtree(target, attempts=1, delay=0)
    assert busy.is_file()


def test_valid_conda_missing_module_is_repaired_in_place(tmp_path, monkeypatch):
    manager = _manager(tmp_path, monkeypatch)
    _make_conda_prefix(manager)
    _record_pass(manager)
    micromamba = tmp_path / "micromamba.exe"
    micromamba.write_bytes(b"fixture")
    repaired = False
    commands: list[list[str]] = []

    def fake_run(command, **_kwargs):
        nonlocal repaired
        argv = [str(item) for item in command]
        commands.append(argv)
        if argv[0] == str(_python(manager)) and "-c" in argv:
            if not repaired:
                return CommandResult(
                    argv, 1, "", "ModuleNotFoundError: No module named 'imageio'",
                )
        if len(argv) > 1 and argv[1] == "install" and "-f" in argv:
            repaired = True
        if "list" in argv:
            return _ok(argv, "@EXPLICIT\nfixture\n")
        return _ok(argv)

    monkeypatch.setattr(manager, "bootstrap_micromamba", lambda: micromamba)
    monkeypatch.setattr("installer.environment_manager.run_command", fake_run)
    monkeypatch.setattr(
        "installer.environment_manager.windows_path_budget",
        lambda *_args, **_kwargs: (True, 0, None),
    )
    assert manager.create_environment(include_gromacs=False) == manager.env_prefix
    assert any(argv[1:2] == ["install"] and "-f" in argv for argv in commands)
    assert not any(argv[1:2] == ["create"] for argv in commands)
    assert manager.last_action == "repair-in-place"
    record = json.loads(manager.environment_record_path.read_text(encoding="utf-8"))
    assert record["status"] == "PASS"
    assert record["schema_version"] == 2
    assert record["environment_state"]["initial_classification"] == "repairable-conda"
    assert record["environment_state"]["classification"] == "reusable"


def test_owned_orphan_is_quarantined_before_fresh_create(tmp_path, monkeypatch):
    manager = _manager(tmp_path, monkeypatch)
    manager.env_prefix.mkdir(parents=True)
    stale = manager.env_prefix / "stale-package.txt"
    stale.write_text("keep for diagnosis", encoding="utf-8")
    micromamba = tmp_path / "micromamba.exe"
    micromamba.write_bytes(b"fixture")

    def fake_run(command, **_kwargs):
        argv = [str(item) for item in command]
        if len(argv) > 1 and argv[1] == "create":
            _make_conda_prefix(manager, payload=b"fresh")
        return _ok(argv, "@EXPLICIT\nfixture\n" if "list" in argv else "")

    monkeypatch.setattr(manager, "bootstrap_micromamba", lambda: micromamba)
    monkeypatch.setattr("installer.environment_manager.run_command", fake_run)
    monkeypatch.setattr(
        "installer.environment_manager.windows_path_budget",
        lambda *_args, **_kwargs: (True, 0, None),
    )
    manager.create_environment(include_gromacs=False)
    quarantines = list(
        manager.env_prefix.parent.glob(manager.env_prefix.name + ".autogmx-quarantine-*")
    )
    assert len(quarantines) == 1
    assert (quarantines[0] / stale.name).is_file()
    assert _python(manager).read_bytes() == b"fresh"


def test_external_foreign_conda_is_never_modified_or_bootstrapped(tmp_path, monkeypatch):
    external = tmp_path / "user-conda"
    manager = _manager(tmp_path, monkeypatch, env_prefix=external)
    _make_conda_prefix(manager)
    user_file = external / "user-data.txt"
    user_file.write_text("do not touch", encoding="utf-8")
    bootstrap = mock.Mock(side_effect=AssertionError("must not bootstrap"))
    monkeypatch.setattr(manager, "bootstrap_micromamba", bootstrap)
    monkeypatch.setattr(
        "installer.environment_manager.windows_path_budget",
        lambda *_args, **_kwargs: (True, 0, None),
    )
    with pytest.raises(InstallerError, match="用户 Python/Conda 环境未被修改"):
        manager.create_environment(include_gromacs=False)
    assert user_file.read_text(encoding="utf-8") == "do not touch"
    assert bootstrap.call_count == 0
    assert manager.last_action == "refuse-foreign"


def test_quarantine_failure_stops_as_corrupt_locked(tmp_path, monkeypatch):
    manager = _manager(tmp_path, monkeypatch)
    manager.env_prefix.mkdir(parents=True)
    (manager.env_prefix / "busy.dll").write_bytes(b"x")
    micromamba = tmp_path / "micromamba.exe"
    micromamba.write_bytes(b"fixture")
    monkeypatch.setattr(manager, "bootstrap_micromamba", lambda: micromamba)
    monkeypatch.setattr(
        "installer.environment_manager.windows_path_budget",
        lambda *_args, **_kwargs: (True, 0, None),
    )
    monkeypatch.setattr(
        "installer.environment_manager.os.replace",
        mock.Mock(side_effect=PermissionError(13, "Access is denied")),
    )
    with pytest.raises(InstallerError, match="已停止安装"):
        manager.create_environment(include_gromacs=False)
    assert manager.environment_state["classification"] == "corrupt-locked"
    assert manager.last_action == "stop-corrupt-locked"


def test_non_conda_prefix_is_reclassified_and_retried_only_once(tmp_path, monkeypatch):
    manager = _manager(tmp_path, monkeypatch)
    micromamba = tmp_path / "micromamba.exe"
    micromamba.write_bytes(b"fixture")
    creates = 0

    def fake_run(command, **_kwargs):
        nonlocal creates
        argv = [str(item) for item in command]
        if len(argv) > 1 and argv[1] == "create":
            creates += 1
            manager.env_prefix.mkdir(parents=True, exist_ok=True)
            (manager.env_prefix / f"partial-{creates}.dll").write_bytes(b"x")
            raise InstallerError("critical libmamba Non-conda folder exists at prefix - aborting.")
        return _ok(argv)

    monkeypatch.setattr(manager, "bootstrap_micromamba", lambda: micromamba)
    monkeypatch.setattr("installer.environment_manager.run_command", fake_run)
    monkeypatch.setattr(
        "installer.environment_manager.windows_path_budget",
        lambda *_args, **_kwargs: (True, 0, None),
    )
    with pytest.raises(InstallerError, match="Non-conda folder exists"):
        manager.create_environment(include_gromacs=False)
    assert creates == 2
    assert manager.last_action == "recover-non-conda-once"
