"""Post-install PATH configuration: activation scripts and profile updates (0.5.5)."""

from __future__ import annotations

import shlex
from pathlib import Path

from installer.path_configurator import (
    append_to_profile, configure_path, configure_posix_profiles, write_activation_scripts,
)


def _bin(tmp_path: Path) -> Path:
    gmx_bin = tmp_path / "runtime" / "envs" / "autogmx" / "bin"
    gmx_bin.mkdir(parents=True, exist_ok=True)
    return gmx_bin


def test_write_activation_scripts_contains_bin(tmp_path):
    gmx_bin = _bin(tmp_path)
    scripts = write_activation_scripts(tmp_path / "install", [str(gmx_bin), "/does/not/exist"])
    assert Path(scripts["sh"]).is_file() and Path(scripts["ps1"]).is_file()
    assert scripts["bin_dirs"] == [str(gmx_bin)]  # non-existent dir filtered out
    sh_text = Path(scripts["sh"]).read_text(encoding="utf-8")
    ps1_text = Path(scripts["ps1"]).read_text(encoding="utf-8")
    assert f'export PATH={shlex.quote(str(gmx_bin))}:"$PATH"' in sh_text
    assert f"$env:Path = '{gmx_bin};'" in ps1_text


def test_append_to_profile_is_idempotent(tmp_path):
    profile = tmp_path / ".bashrc"
    profile.write_text("export FOO=1\n", encoding="utf-8")
    activate = str(tmp_path / "install" / "activate-autogmx.sh")
    assert append_to_profile(activate, profile) is True
    first = profile.read_text(encoding="utf-8")
    # Second call with the same target does not change anything.
    assert append_to_profile(activate, profile) is False
    assert profile.read_text(encoding="utf-8") == first
    assert first.count("# >>> AutoGMX PATH >>>") == 1
    assert "export FOO=1" in first  # original content preserved


def test_append_to_profile_refreshes_changed_target(tmp_path):
    profile = tmp_path / ".profile"
    old = str(tmp_path / "old" / "activate-autogmx.sh")
    new = str(tmp_path / "new" / "activate-autogmx.sh")
    append_to_profile(old, profile)
    assert append_to_profile(new, profile) is True
    text = profile.read_text(encoding="utf-8")
    assert text.count("# >>> AutoGMX PATH >>>") == 1  # block replaced, not duplicated
    assert new in text and old not in text


def test_configure_path_writes_scripts_without_applying(tmp_path, monkeypatch):
    gmx_bin = _bin(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    outcome = configure_path(tmp_path / "install", [str(gmx_bin)], apply_profile=False, windows=False)
    assert outcome["applied"] is False
    assert outcome["profile_updated"] == []
    assert Path(outcome["activation_scripts"]["sh"]).is_file()


def test_configure_path_apply_updates_posix_profiles(tmp_path, monkeypatch):
    gmx_bin = _bin(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    outcome = configure_path(tmp_path / "install", [str(gmx_bin)], apply_profile=True, windows=False)
    assert outcome["applied"] is True
    assert outcome["profile_updated"]  # at least one profile written
    bashrc = home / ".bashrc"
    assert bashrc.is_file()
    assert "activate-autogmx.sh" in bashrc.read_text(encoding="utf-8")


def test_configure_posix_profiles_targets_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    activate = str(tmp_path / "install" / "activate-autogmx.sh")
    changed = configure_posix_profiles(activate, home=home)
    assert str(home / ".bashrc") in changed
    assert str(home / ".profile") in changed
