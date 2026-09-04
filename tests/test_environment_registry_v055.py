"""Environment registry: stable ids, persisted selection, ownership (0.5.5)."""

from __future__ import annotations

from pathlib import Path

import environment.persistence as persistence
from environment.manager import EnvironmentManager
from environment.models import (
    OWNERSHIP_AUTOGMX, OWNERSHIP_EXTERNAL, RuntimeEnvironment, make_environment_id,
)
from environment.persistence import environments_path


def _win_gromacs():
    return RuntimeEnvironment(environment_id="", display_name="GROMACS 2025.1", kind="windows",
                              available=True, validated=True,
                              executable_paths={"gmx": r"F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe"})


def _wsl_ambertools():
    return RuntimeEnvironment(environment_id="", display_name="Ubuntu 24.04 / ambertools", kind="wsl",
                              available=True, validated=True, distribution="Ubuntu-24.04",
                              conda_root="/home/u/miniconda3", conda_environment="ambertools",
                              executable_paths={"acpype": "/home/u/miniconda3/envs/ambertools/bin/acpype"})


def test_environments_path_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_ENVIRONMENTS_FILE", str(tmp_path / "environments.yaml"))
    assert environments_path() == tmp_path / "environments.yaml"


def test_make_environment_id_is_stable_and_identity_based():
    a = make_environment_id(_win_gromacs())
    b = make_environment_id(_win_gromacs())
    assert a == b and a.startswith("windows-gromacs-")
    wsl_id = make_environment_id(_wsl_ambertools())
    assert wsl_id.startswith("wsl-ubuntu-24-04-ambertools-")


def test_register_select_survives_reload(tmp_path):
    path = tmp_path / "environments.yaml"
    mgr = EnvironmentManager(path)
    gid = mgr.register(_win_gromacs())
    lid = mgr.register(_wsl_ambertools())
    mgr.select("gromacs", gid)
    mgr.select("ligand", lid)

    reopened = EnvironmentManager(path)          # simulate a restart
    assert reopened.selected_id("gromacs") == gid
    ligand = reopened.get_selected("ligand")
    assert ligand is not None and ligand.conda_environment == "ambertools"
    assert reopened.get_selected("analysis") is None  # 'auto' default


def test_environment_store_retries_transient_windows_permission_error(
    monkeypatch, tmp_path,
):
    target = tmp_path / "environments.yaml"
    real_replace = persistence.os.replace
    attempts = 0
    delays = []

    def transient_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(
                13, "simulated transient Windows lock", str(destination)
            )
        return real_replace(source, destination)

    monkeypatch.setattr(persistence.os, "replace", transient_replace)
    monkeypatch.setattr(persistence.time, "sleep", delays.append)

    persistence.save_store(persistence._empty_store(), target)

    assert attempts == 3
    assert delays == list(persistence._ATOMIC_REPLACE_RETRY_DELAYS[:2])
    assert target.is_file()
    assert not Path(str(target) + ".tmp").exists()


def test_unregister_external_only_removes_record(tmp_path):
    path = tmp_path / "environments.yaml"
    mgr = EnvironmentManager(path)
    lid = mgr.register(_wsl_ambertools(), ownership=OWNERSHIP_EXTERNAL)
    mgr.select("ligand", lid)
    assert mgr.is_removable_on_uninstall(lid) is False   # external -> never auto-deleted
    ownership = mgr.unregister(lid)
    assert ownership == OWNERSHIP_EXTERNAL
    assert mgr.get(lid) is None
    assert mgr.selected_id("ligand") is None             # selection cleared


def test_autogmx_owned_is_removable(tmp_path):
    mgr = EnvironmentManager(tmp_path / "e.yaml")
    lid = mgr.register(_wsl_ambertools(), ownership=OWNERSHIP_AUTOGMX)
    assert mgr.is_removable_on_uninstall(lid) is True


def test_select_rejects_unknown_id_and_role(tmp_path):
    import pytest
    mgr = EnvironmentManager(tmp_path / "e.yaml")
    with pytest.raises(KeyError):
        mgr.select("gromacs", "does-not-exist")
    with pytest.raises(ValueError):
        mgr.select("bogus-role", None)
