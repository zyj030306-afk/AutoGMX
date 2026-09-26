"""Safe optional removal of an old AutoGMX private environment (v0.5.39)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import install
from installer.common import InstallerError
from installer.environment_cleanup import remove_old_private_environment
from installer.environment_manager import EnvironmentManager


def _prepare(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "install.py").write_text("source", encoding="utf-8")
    runtime = tmp_path / "runtime"
    short_cache = runtime / "short-cache"
    monkeypatch.setattr(
        EnvironmentManager,
        "_short_windows_cache",
        lambda self: short_cache,
    )
    manager = EnvironmentManager(runtime, source)
    for directory in (
        manager.env_prefix,
        manager.mamba_root,
        runtime / "pkgs",
        runtime / "bin",
        runtime / "cache",
        runtime / "self-test",
        short_cache,
    ):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "old.bin").write_bytes(b"old")
    quarantine = manager.env_prefix.with_name(manager.env_prefix.name + ".autogmx-quarantine-test")
    quarantine.mkdir(parents=True)
    (quarantine / "old.bin").write_bytes(b"old")
    return source, runtime, short_cache, manager, quarantine


def test_remove_old_environment_preserves_scientific_and_unknown_data(tmp_path, monkeypatch) -> None:
    source, runtime, short_cache, manager, quarantine = _prepare(tmp_path, monkeypatch)
    external_gmx = tmp_path / "gromacs" / "bin" / "gmx.exe"
    external_gmx.parent.mkdir(parents=True)
    external_gmx.write_bytes(b"gmx")
    project = tmp_path / "my-md-project" / "09_md" / "md.xtc"
    project.parent.mkdir(parents=True)
    project.write_bytes(b"trajectory")
    unknown = runtime / "user-kept-file.txt"
    unknown.write_text("keep", encoding="utf-8")
    logs = runtime / "logs" / "install.log"
    logs.parent.mkdir(parents=True)
    logs.write_text("diagnostic", encoding="utf-8")
    install_dir = runtime / "install"
    install_dir.mkdir(parents=True, exist_ok=True)
    (install_dir / "installation.json").write_text(
        json.dumps({"gromacs_command": str(external_gmx)}), encoding="utf-8",
    )
    (install_dir / "python-environment.json").write_text("{}", encoding="utf-8")

    report = remove_old_private_environment(runtime, source)

    for removed in (
        manager.env_prefix,
        quarantine,
        manager.mamba_root,
        runtime / "pkgs",
        runtime / "bin",
        runtime / "cache",
        runtime / "self-test",
        short_cache,
    ):
        assert not removed.exists()
    assert external_gmx.is_file()
    assert project.is_file()
    assert (source / "install.py").is_file()
    assert unknown.read_text(encoding="utf-8") == "keep"
    assert logs.is_file()
    assert not (install_dir / "installation.json").exists()
    assert not (install_dir / "python-environment.json").exists()
    assert report["preserved"]["gromacs_command"] == str(external_gmx)
    assert Path(str(report["report_path"])).is_file()


def test_removal_refuses_to_delete_its_running_python(tmp_path, monkeypatch) -> None:
    source, runtime, _cache, manager, _quarantine = _prepare(tmp_path, monkeypatch)
    running = manager.env_prefix / "python.exe"
    running.write_bytes(b"running")
    monkeypatch.setattr("installer.environment_cleanup.sys.executable", str(running))

    with pytest.raises(InstallerError, match="无法安全卸载自身|可视安装器"):
        remove_old_private_environment(runtime, source)

    assert running.is_file()


def test_removal_reports_gromacs_embedded_in_private_environment(tmp_path, monkeypatch) -> None:
    source, runtime, _cache, manager, _quarantine = _prepare(tmp_path, monkeypatch)
    private_gmx = manager.env_prefix / "Library" / "bin" / "gmx.exe"
    private_gmx.parent.mkdir(parents=True, exist_ok=True)
    private_gmx.write_bytes(b"private-gmx")
    install_dir = runtime / "install"
    install_dir.mkdir(parents=True, exist_ok=True)
    (install_dir / "installation.json").write_text(
        json.dumps({"gromacs_command": str(private_gmx)}), encoding="utf-8",
    )

    report = remove_old_private_environment(runtime, source)

    assert not private_gmx.exists()
    assert report["recorded_gromacs"]["inside_removed_private_environment"] is True
    assert report["recorded_gromacs"]["status"] == "removed_with_private_environment"


def test_locked_residual_is_detached_and_reported_for_background_retry(
    tmp_path, monkeypatch,
) -> None:
    source, runtime, _cache, manager, _quarantine = _prepare(tmp_path, monkeypatch)
    original_remove = EnvironmentManager._remove_private_tree

    def fail_only_detached_mamba(path: Path, allowed_parent: Path) -> None:
        if path.name.startswith("mamba-root.autogmx-delete-pending-"):
            raise InstallerError("simulated Windows file lock")
        original_remove(path, allowed_parent)

    monkeypatch.setattr(
        EnvironmentManager, "_remove_private_tree",
        staticmethod(fail_only_detached_mamba),
    )
    monkeypatch.setattr(
        "installer.environment_cleanup._launch_deferred_cleanup", lambda _path: 4242,
    )

    report = remove_old_private_environment(runtime, source)

    assert report["status"] == "PASS_WITH_DEFERRED_CLEANUP"
    assert report["cleanup_complete"] is False
    assert not manager.mamba_root.exists()
    assert len(report["deferred_cleanup"]) == 1
    pending = report["deferred_cleanup"][0]
    assert pending["cleanup_pid"] == 4242
    assert Path(str(pending["path"])).is_dir()
    assert ".autogmx-delete-pending-" in Path(str(pending["path"])).name


def test_remove_old_environment_cli_requires_confirmation() -> None:
    parser = install.build_parser()
    args = parser.parse_args(["remove-old-environment", "--prefix", "C:/AutoGMX/runtime"])
    with pytest.raises(InstallerError, match="--yes"):
        install.command_remove_old_environment(args)


def test_install_cli_and_both_visual_installers_expose_optional_removal() -> None:
    parser = install.build_parser()
    args = parser.parse_args([
        "install", "--prefix", "C:/AutoGMX/runtime", "--yes", "--remove-old-environment",
    ])
    assert args.remove_old_environment is True

    root = Path(__file__).resolve().parents[1]
    tkinter_source = (root / "visual_installer.py").read_text(encoding="utf-8")
    qt_source = (root / "app" / "gui" / "install_wizard.py").read_text(encoding="utf-8")
    assert "选择并卸载环境…" in tkinter_source
    assert '"remove-conda-environment"' in tkinter_source
    assert "安装前卸载旧 AutoGMX 私有环境" in qt_source
    assert 'args.append("--remove-old-environment")' in qt_source
