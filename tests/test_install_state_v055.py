"""Installer resume state + safe rollback (0.5.5)."""

from __future__ import annotations

from pathlib import Path

from installer.install_state import (
    InstallState, clear_state, load_state, rollback, save_state, state_path,
)


def test_state_path_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOGMX_INSTALLER_STATE", str(tmp_path / "s.json"))
    assert state_path() == tmp_path / "s.json"


def test_save_load_roundtrip(tmp_path):
    path = tmp_path / "installer-state.json"
    state = InstallState(stage="installing_conda_environment",
                         completed_components=["autogmx", "gromacs", "wsl"],
                         pending_components=["ambertools", "acpype"],
                         reboot_required=False)
    save_state(state, path)
    loaded = load_state(path)
    assert loaded is not None
    assert loaded.stage == "installing_conda_environment"
    assert loaded.completed_components == ["autogmx", "gromacs", "wsl"]
    assert loaded.resume_point() == "ambertools"


def test_mark_completed_moves_component():
    state = InstallState(pending_components=["ambertools", "acpype"])
    state.mark_completed("ambertools")
    assert "ambertools" in state.completed_components
    assert state.pending_components == ["acpype"]


def test_resume_point_prefers_explicit_next_action():
    state = InstallState(pending_components=["acpype"], next_action="continue_wsl_configuration")
    assert state.resume_point() == "continue_wsl_configuration"


def test_rollback_removes_only_recorded_artifacts(tmp_path):
    made_file = tmp_path / "new" / "runtime.txt"
    made_file.parent.mkdir(parents=True)
    made_file.write_text("x", encoding="utf-8")
    made_dir = tmp_path / "new_env"
    made_dir.mkdir()
    (made_dir / "a").write_text("x", encoding="utf-8")
    # A user's pre-existing thing that must survive:
    user_existing = tmp_path / "user_project"
    user_existing.mkdir()
    (user_existing / "traj.xtc").write_text("keep", encoding="utf-8")

    state = InstallState()
    state.record_artifact(made_file)
    state.record_artifact(made_dir)
    removed = rollback(state)

    assert not made_file.exists() and not made_dir.exists()
    assert str(made_file) in removed and str(made_dir) in removed
    assert user_existing.is_dir() and (user_existing / "traj.xtc").read_text() == "keep"
    assert state.created_artifacts == [] and state.stage == "cancelled"


def test_rollback_refuses_dangerous_paths(tmp_path, monkeypatch):
    state = InstallState()
    state.created_artifacts = ["/", str(Path.home())]
    removed = rollback(state)
    assert removed == []          # nothing deleted
    assert Path.home().is_dir()   # home untouched


def test_clear_state(tmp_path):
    path = tmp_path / "s.json"
    save_state(InstallState(), path)
    assert path.is_file()
    clear_state(path)
    assert not path.exists()
