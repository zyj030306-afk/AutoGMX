"""Regressions for the 2026-07-25 package-cache and overlapping-install log."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import pytest

from installer.common import InstallerError
from installer.environment_manager import (
    EnvironmentManager,
    _operation_heartbeat,
    windows_package_cache_path,
    windows_path_budget,
)


def _manager(tmp_path: Path) -> EnvironmentManager:
    source = tmp_path / "extracted-source"
    source.mkdir()
    return EnvironmentManager(tmp_path / "selected-runtime", source)


def test_conda_cache_follows_selected_runtime_not_extracted_source(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    runtime = manager.prefix.resolve()
    cache = manager.package_cache.resolve()

    legacy = windows_package_cache_path(runtime)
    if os.name != "nt":
        assert cache == runtime / "mamba-root" / "pkgs"
    elif runtime.drive.casefold() == legacy.drive.casefold() and str(legacy).isascii():
        assert cache == legacy
    else:
        assert cache == runtime / "p"
    assert manager.project_root not in cache.parents
    assert cache != manager.project_root / "pkgs"
    assert manager._command_env()["CONDA_PKGS_DIRS"] == str(cache)


def test_short_cache_keeps_real_qt_header_below_windows_limit() -> None:
    prefix = Path(r"C:\Users\LPY\AppData\Local\AutoGMX\runtime")
    cache = windows_package_cache_path(prefix, home=Path(r"C:\Users\LPY"))
    ok, projected, message = windows_path_budget(prefix, cache, windows=True)
    assert ok and message is None
    assert projected < 260


def test_cache_repair_refuses_legacy_source_pkgs_directory(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    legacy = manager.project_root / "pkgs"
    legacy.mkdir()
    sentinel = legacy / "must-not-delete.py"
    sentinel.write_text("source", encoding="utf-8")
    manager.package_cache = legacy

    with pytest.raises(InstallerError, match="源码|安装位置"):
        manager._repair_package_cache_only()

    assert sentinel.read_text(encoding="utf-8") == "source"


def test_second_installer_cannot_mutate_same_environment(tmp_path: Path) -> None:
    first = _manager(tmp_path)
    second = EnvironmentManager(first.prefix, first.project_root)

    with first._environment_mutation_lock("first test operation"):
        with pytest.raises(InstallerError, match="另一个 AutoGMX 安装|重复启动"):
            with second._environment_mutation_lock("second test operation"):
                pytest.fail("second environment mutation unexpectedly acquired the lock")

    with second._environment_mutation_lock("lock is reusable after release"):
        assert second.environment_operation_lock_path.is_file()

    # The lock file is overwritten in place, not append-concatenated on every
    # maintenance attempt, and released state carries no stale owner JSON.
    assert second.environment_operation_lock_path.read_bytes() == b"\0"


def test_legacy_concatenated_lock_is_repaired_when_no_process_holds_it(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    lock_path = manager.environment_operation_lock_path
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(
        b'\0{"pid":29472,"operation":"old"}'
        b'{"pid":30632,"operation":"old"}'
    )

    with manager._environment_mutation_lock("repair legacy lock"):
        pass

    assert lock_path.read_bytes() == b"\0"


def test_real_remove_all_cache_signature_is_recoverable() -> None:
    error = InstallerError(
        'error libmamba Error when extracting package: remove_all: The directory is not empty.: '
        r'"C:\AutoGMX\runtime\pkgs\https\conda.anaconda.org\conda-forge\win-64\scipy"'
    )
    assert EnvironmentManager._is_package_cache_error(error)


def test_long_operation_emits_visible_heartbeat(caplog) -> None:
    caplog.set_level(logging.INFO, logger="autogmx.installer")
    with _operation_heartbeat("Micromamba test", interval=0.01):
        time.sleep(0.035)
    assert "仍在运行" in caplog.text
    assert "请勿关闭或重复启动安装器" in caplog.text
