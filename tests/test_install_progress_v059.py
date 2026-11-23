"""Installation progress protocol and damaged-environment repair regressions."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

import install
from installer.common import InstallerError
from installer.environment_manager import EnvironmentManager
from installer.install_progress import InstallProgress, parse_progress_line, read_install_progress
from installer.models import CommandResult


def test_progress_is_visible_and_durable(tmp_path, capsys):
    progress = InstallProgress(tmp_path, action="install")
    progress.update(30, "安装 GROMACS", "正在解析软件包")
    progress.check("GROMACS version", True, "2025.1")
    progress.finish(True, "全部必需检查通过")

    emitted = [parse_progress_line(line) for line in capsys.readouterr().out.splitlines()]
    payloads = [item for item in emitted if item is not None]
    assert [item["event"] for item in payloads] == ["progress", "check", "done"]
    assert payloads[0]["percent"] == 30
    assert payloads[1]["checks"][-1]["name"] == "GROMACS version"
    assert payloads[-1]["status"] == "PASS"
    assert payloads[-1]["percent"] == 100
    assert read_install_progress(tmp_path) == payloads[-1]


def test_same_prefix_cli_cannot_consume_pending_cancel_snapshot(tmp_path, capsys, monkeypatch):
    stop = tmp_path / "stop"
    stop.touch()
    cli = ["analysis-environment", "--prefix", str(tmp_path)]
    published = []
    real_replace = os.replace

    def publish_competitor_first(source, target):
        # The cancelling CLI has closed its staged snapshot. Let a second real
        # CLI publish to the same prefix before the first rename takes place.
        child = subprocess.run([sys.executable, install.__file__, *cli], cwd=tmp_path,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                               capture_output=True, timeout=30)
        assert child.returncode == 2  # The isolated prefix has no installation record.
        events = [parse_progress_line(line) for line in child.stdout.decode().splitlines()]
        assert [event["status"] for event in events] == ["RUNNING", "FAIL"]
        assert read_install_progress(tmp_path) == events[-1]
        published.append(events[-1])
        real_replace(source, target)

    monkeypatch.setattr(install, "configure_logging", lambda *_: None)
    monkeypatch.setattr(os, "replace", publish_competitor_first)
    assert install.main([*cli, "--cancel-file", str(stop)]) == 130
    assert len(published) == 1
    own = [parse_progress_line(line) for line in capsys.readouterr().out.splitlines()]
    assert len(own) == 1 and own[0]["status"] == "CANCELLED"
    assert read_install_progress(tmp_path) == own[0]
    assert not list((tmp_path / "install").glob("*.tmp"))


@pytest.mark.parametrize("persistent", [False, True])
def test_cancel_progress_windows_denial_is_bounded_and_visible(tmp_path, capsys, caplog, monkeypatch, persistent):
    progress = InstallProgress(tmp_path)
    progress.update(8, "prior snapshot")
    prior = progress.path.read_bytes()
    capsys.readouterr()
    stop = tmp_path / "stop"
    stop.touch()
    attempts = []
    real_replace = os.replace

    def locked(source, target):
        attempts.append(source)
        if persistent or len(attempts) == 1:
            error = PermissionError("progress target denied")
            error.winerror = 5 if persistent else 32
            raise error
        real_replace(source, target)

    monkeypatch.setattr(install, "configure_logging", lambda *_: None)
    monkeypatch.setattr(os, "replace", locked)
    result = install.main(["analysis-environment", "--prefix", str(tmp_path), "--cancel-file", str(stop)])
    output = capsys.readouterr().out
    assert len(set(attempts)) == 1
    assert not list(progress.path.parent.glob("*.tmp"))
    if persistent:
        assert result == 2 and "progress target denied" in caplog.text
        assert 1 < len(attempts) <= 5 and not output
        assert progress.path.read_bytes() == prior
    else:
        assert result == 130 and len(attempts) == 2
        assert parse_progress_line(output)["status"] == "CANCELLED"
        assert read_install_progress(tmp_path) == parse_progress_line(output)


@pytest.mark.parametrize("persistent", [False, True])
def test_quarantine_handles_windows_access_denial_without_overwriting_prefix(tmp_path, monkeypatch, persistent):
    with mock.patch.object(EnvironmentManager, "_short_windows_cache", lambda self: self.prefix / "pkgs"):
        manager = EnvironmentManager(tmp_path / "runtime", tmp_path / "source")
    manager.env_prefix.mkdir(parents=True)
    original = manager.env_prefix / "original.txt"
    original.write_text("keep the old environment", encoding="utf-8")
    original_replace = os.replace
    attempts = []

    def replace_locked(source, target):
        attempts.append(Path(target))
        if persistent or len(attempts) == 1:
            error = PermissionError("isolated environment is in use")
            error.winerror = 5
            raise error
        return original_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_locked)
    if persistent:
        with pytest.raises(InstallerError, match="isolated environment is in use"):
            manager._quarantine_environment(reason="test repair")
        assert 1 < len(attempts) <= 5
        assert manager.environment_state["classification"] == "corrupt-locked"
        assert original.read_text(encoding="utf-8") == "keep the old environment"
        assert not attempts[0].exists()
    else:
        quarantine = manager._quarantine_environment(reason="test repair")
        assert len(attempts) == 2
        assert not manager.env_prefix.exists()
        assert (quarantine / original.name).read_text(encoding="utf-8") == "keep the old environment"
    assert len(set(attempts)) == 1


def test_damaged_recorded_environment_is_cleanly_rebuilt(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    for name in ("environment.yml", "environment-python.yml", "environment-python-win.yml"):
        (root / name).write_text("dependencies:\n  - python=3.12\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname="fixture"\nversion="1"\n', encoding="utf-8")
    with mock.patch.object(
        EnvironmentManager, "_short_windows_cache", lambda self: self.prefix / "pkgs",
    ):
        manager = EnvironmentManager(tmp_path / "runtime", root)
    python = manager.env_prefix / ("python.exe" if os.name == "nt" else "bin/python")
    history = manager.env_prefix / "conda-meta" / "history"
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"damaged")
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text("recorded", encoding="utf-8")
    stale = manager.env_prefix / "stale-package.txt"
    stale.write_text("must be removed", encoding="utf-8")
    env_file = root / ("environment-python-win.yml" if os.name == "nt" else "environment-python.yml")
    fingerprint = manager._environment_fingerprint(env_file, include_gromacs=False)
    manager._write_environment_record(
        "PASS", fingerprint=fingerprint, env_file=env_file,
        include_gromacs=False, detail="previous pass",
    )
    micromamba = tmp_path / "micromamba.exe"
    micromamba.write_bytes(b"fixture")
    create_saw_clean_tree = False

    def fake_run(command, **_kwargs):
        nonlocal create_saw_clean_tree
        argv = [str(item) for item in command]
        if "-c" in argv and str(python) == argv[0]:
            if python.is_file() and python.read_bytes() == b"repaired":
                return CommandResult(argv, 0, "", "")
            return CommandResult(argv, 1, "", "python runtime is damaged")
        if "create" in argv:
            create_saw_clean_tree = not stale.exists()
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_bytes(b"repaired")
            history.parent.mkdir(parents=True, exist_ok=True)
            history.write_text("recreated", encoding="utf-8")
        return CommandResult(argv, 0, "", "")

    with mock.patch.object(manager, "bootstrap_micromamba", return_value=micromamba), mock.patch(
        "installer.environment_manager.run_command", side_effect=fake_run,
    ), mock.patch(
        "installer.environment_manager.windows_path_budget", return_value=(True, 0, None),
    ), mock.patch.object(manager, "export_lock", return_value=tmp_path / "lock.txt"):
        assert manager.create_environment(include_gromacs=False) == manager.env_prefix

    assert create_saw_clean_tree
    assert not stale.exists()
    assert python.read_bytes() == b"repaired"
