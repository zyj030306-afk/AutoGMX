"""Persistent, path-safe VMD live box-preview protocol."""

from __future__ import annotations

from pathlib import Path

import pytest

from analysis.vmd_integration import (
    VmdInstallation,
    VmdIntegrationError,
    box_preview_session_dir,
    is_legacy_box_preview_only_project,
    launch_vmd_box_preview,
    prepare_vmd_box_preview_session,
    render_vmd_box_preview_tcl,
    write_vmd_box_preview_state,
)
from workflow.box_preview import BoxPreviewState


def _state(revision: int = 1, *, inside: bool = True) -> BoxPreviewState:
    return BoxPreviewState(
        schema_version=1,
        revision=revision,
        structure_revision=1,
        source="planned",
        box_type="cubic",
        origin_nm=(0.0, 0.0, 0.0),
        vectors_nm=((4.0, 0.0, 0.0), (0.0, 4.0, 0.0), (0.0, 0.0, 4.0)),
        atom_count=2,
        outside_atom_count=0 if inside else 1,
        minimum_face_distance_nm=1.0 if inside else -0.1,
        volume_nm3=64.0,
    )


def test_state_is_numeric_and_atomically_replaced(tmp_path: Path) -> None:
    session = box_preview_session_dir(tmp_path)
    path = write_vmd_box_preview_state(session, _state())
    text = path.read_text(encoding="utf-8")
    assert text.startswith("AUTOGMX_BOX_PREVIEW 1\n")
    assert "revision 1" in text
    assert "inside 1" in text
    assert "origin_nm 0 0 0" in text
    assert "eval" not in text and "exec" not in text
    assert not path.with_suffix(".dat.tmp").exists()


def test_state_rejects_invalid_revision_and_nonfinite_values(tmp_path: Path) -> None:
    session = box_preview_session_dir(tmp_path)
    with pytest.raises(VmdIntegrationError, match="revision"):
        write_vmd_box_preview_state(session, _state(0))
    invalid = BoxPreviewState(
        **{**_state().__dict__, "revision": 2, "volume_nm3": float("nan")}
    )
    with pytest.raises(VmdIntegrationError, match="finite"):
        write_vmd_box_preview_state(session, invalid)


def test_tcl_polls_without_network_shell_or_dynamic_evaluation() -> None:
    script = render_vmd_box_preview_tcl(("LIG",), poll_ms=250)
    assert "after 250 autogmx_poll" in script
    assert "draw line" in script
    assert "display resetview" in script
    assert "socket" not in script
    assert "exec " not in script
    assert "eval " not in script
    assert "resname LIG" in script


def test_tcl_rejects_unsafe_residue_names() -> None:
    with pytest.raises(VmdIntegrationError, match="residue"):
        render_vmd_box_preview_tcl(("LIG;quit",))


def test_tcl_omits_empty_ligand_representation() -> None:
    script = render_vmd_box_preview_tcl(())
    assert 'mol selection "resname ' not in script


def test_prepare_and_live_launch_use_one_fixed_session_directory(tmp_path: Path) -> None:
    pdb = "ATOM      1  CA  ALA A   1       0.000   0.000   0.000\nEND\n"
    project = tmp_path / "md_project"
    session = prepare_vmd_box_preview_session(
        project, pdb, _state(), ligand_resnames=(),
    )
    session_dir = Path(str(session["session_dir"]))
    assert session_dir.name == "vmd_box"
    assert session_dir.parents[1].name == ".autogmx_preview_sessions"
    assert session_dir.parents[2] == tmp_path.resolve()
    assert not project.exists()
    assert Path(str(session["session_dir"])) == session_dir
    assert (session_dir / "solute_preview.pdb").read_text(encoding="utf-8") == pdb
    assert (session_dir / "box_state.dat").is_file()
    assert (session_dir / "autogmx_box_preview.tcl").is_file()

    seen: dict[str, object] = {}

    class FakeProcess:
        pid = 731

        @staticmethod
        def poll():
            return None

    def fake_popen(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return FakeProcess()

    installation = VmdInstallation(tmp_path / "vmd.exe", "1.9.4", "test", True, "ok")
    launch = launch_vmd_box_preview(
        installation, session, popen=fake_popen, startup_delay=0.0,
    )
    assert launch.pid == 731
    assert launch.process.poll() is None
    assert seen["kwargs"]["shell"] is False
    assert seen["command"][-2:] == ["-args", str(session_dir)]
    assert launch.log_path == session_dir / "vmd_box_preview.log"


def test_launch_rejects_unvalidated_vmd(tmp_path: Path) -> None:
    session = prepare_vmd_box_preview_session(
        tmp_path,
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000\nEND\n",
        _state(),
        ligand_resnames=(),
    )
    installation = VmdInstallation(tmp_path / "vmd.exe", None, "test", False, "bad")
    with pytest.raises(VmdIntegrationError, match="validated|验证"):
        launch_vmd_box_preview(installation, session, startup_delay=0.0)


def test_session_is_sibling_cache_and_does_not_create_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    session = box_preview_session_dir(project)
    assert project.resolve() not in session.parents
    assert session.parents[1] == tmp_path / ".autogmx_preview_sessions"
    assert not project.exists()


def test_session_rejects_symbolic_link_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    project = tmp_path / "project"
    preview_parent = tmp_path / ".autogmx_preview_sessions"
    preview_parent.mkdir()
    original = Path.is_symlink
    monkeypatch.setattr(
        Path,
        "is_symlink",
        lambda self: True if self == preview_parent else original(self),
    )
    with pytest.raises(VmdIntegrationError, match="symbolic link|escaped"):
        box_preview_session_dir(project)


def test_legacy_preview_only_project_is_recognized_without_ignoring_user_files(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    session = project / ".autogmx_preview" / "vmd_box"
    session.mkdir(parents=True)
    for name in ("solute_preview.pdb", "box_state.dat", "autogmx_box_preview.tcl"):
        (session / name).write_text("preview\n", encoding="utf-8")
    assert is_legacy_box_preview_only_project(project)
    (project / "user-result.xtc").write_text("important\n", encoding="utf-8")
    assert not is_legacy_box_preview_only_project(project)
