"""Verify portable scene generation, Tcl commands, and the Qt launch path."""

from pathlib import Path
from time import sleep

import numpy as np
import pytest

from analysis.research_vmd import checked_scene_script, density_scene, geometry_scene, structure_scene
from analysis.vmd_integration import VmdInstallation
from workflow.errors import ValidationError
from workflow.research_methods import DataType
from workflow.research_tasks import write_bundle


@pytest.fixture(scope="module")
def tcl_engine():
    tkinter = pytest.importorskip("tkinter")
    # The Windows runtime can transiently report "No error" while opening
    # its own init.tcl. Reuse the interpreter and retry only this I/O failure.
    for attempt in range(3):
        try:
            return tkinter.Tcl()
        except tkinter.TclError as exc:
            if attempt == 2 or 'init.tcl": No error' not in str(exc):
                raise
            sleep(.05)


@pytest.mark.parametrize("kind", ["pocket", "route", "blocked", "pdb", "gro", "density"])
def test_generated_scene_runs_in_tcl_with_vmd_command_contract(tmp_path, kind, tcl_engine):

    folder = tmp_path / "结果 space [fixture]"
    folder.mkdir()
    overlay = np.array([[.1, .2], [.2, .3], [.3, .4], [.5, .95]]) if kind != "blocked" else np.empty((4, 0))
    if kind == "density":
        source, grid = tmp_path / "input.pdb", folder / "density.dx"
        source.write_text("test molecule\n", encoding="ascii")
        grid.write_text("test DX\n", encoding="ascii")
        files = density_scene(folder, source, grid, 250.)
    elif kind in {"pdb", "gro"}:
        source = tmp_path / f"input.{kind}"
        source.write_text("test molecule\n", encoding="ascii")
        files = structure_scene(folder, source, kind == "gro")
        assert files["vmd_coordinates"].read_bytes() == source.read_bytes()
    else:
        files = geometry_scene(folder, np.asarray([[1., 1., 1.]]), overlay, [0., 0., 0.], kind == "pocket")
    script = files["vmd_script"]
    engine = tcl_engine
    calls = []
    messages = []
    engine.createcommand("puts", lambda *args: messages.append(args[-1]) or "")
    engine.createcommand("exit", lambda *_: "")
    engine.createcommand("flush", lambda *_: "")
    engine.createcommand("mol", lambda *args: calls.append(("mol", *args)) or (0 if args[0] == "new" else ""))
    engine.createcommand("molinfo", lambda *_: 4 if kind != "blocked" else 2)
    engine.createcommand("graphics", lambda *args: calls.append(("graphics", *args)) or "")
    engine.createcommand("display", lambda *args: calls.append(("display", *args)) or "")
    engine.createcommand("atomselect", lambda *_: "autogmx_selection")
    engine.createcommand("autogmx_selection", lambda *args: ((1, 2, 3), (2, 3, 4)) if args[0] == "get" else "")
    engine.call("info", "script", script.as_posix())
    engine.eval(script.read_text(encoding="ascii"))
    assert messages and messages[-1].startswith("AUTOGMX_VMD_PREVIEW_READY"), (messages, engine.getvar("errorInfo"))
    assert Path(calls[0][2]) == files["vmd_coordinates"]
    assert calls[-1] == ("display", "resetview")
    cylinders = [command for command in calls if command[:3] == ("graphics", "0", "cylinder")]
    assert len(cylinders) == (1 if kind == "route" else 0)
    if kind in {"pocket", "route", "blocked"}:
        assert calls[0][5:7] == ("autobonds", "off")
    if kind in {"pdb", "gro"}:
        assert ("mol", "modselect", "0", "0", "all" if kind == "gro" else "not hydrogen") in calls
    if kind == "density":
        addfile = next(call for call in calls if call[:2] == ("mol", "addfile"))
        assert Path(addfile[2]) == files["density_dx"] and addfile[3:5] == ("type", "dx")
        assert ("mol", "representation", "Isosurface", "250", "0", "0", "0", "1", "1") in calls


def test_launch_verifies_script_even_if_modified_script_is_rehashed(tmp_path):
    source = tmp_path / "source.pdb"
    source.write_text("ATOM\n", encoding="ascii")
    files = structure_scene(tmp_path, source, False)
    files["vmd_script"].write_text("error altered\n", encoding="ascii")
    bundle = write_bundle(tmp_path / "result.json", DataType.SPATIAL_VIEW, files, {})
    with pytest.raises(ValidationError, match="脚本"):
        checked_scene_script(bundle)


@pytest.mark.parametrize("available", [True, False])
def test_research_vmd_button_reuses_saved_configuration(keep_qapplication_alive, tmp_path, monkeypatch, available):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from app.gui import research_page

    app = QApplication.instance() or QApplication([])

    source = tmp_path / "source.pdb"
    source.write_text("ATOM\n", encoding="ascii")
    files = structure_scene(tmp_path, source, False)
    manifest = write_bundle(tmp_path / "result.json", DataType.SPATIAL_VIEW, files, {})
    record = tmp_path / "install" / "vmd.json"
    executable = tmp_path / "VMD Folder" / "vmd.exe"
    installation = VmdInstallation(executable, "2.0", "configured", True)
    research_page.save_vmd_record(record, installation)
    called = []
    monkeypatch.setattr(research_page, "discover_vmd", lambda preferred: called.append(preferred) or (
        installation if available else None
    ))
    monkeypatch.setattr(research_page, "launch_vmd_script", lambda vmd, script, **kwargs:
                        called.append((vmd, script)) or {"log": str(tmp_path / "vmd_launch.log")})
    page = research_page.ResearchPage(vmd_record=record)
    page._set_spatial_views({"preview": manifest})
    loop = QEventLoop()
    page.spatial_vmd.click()
    assert page.vmd_worker is not None and page.busy()
    page.vmd_worker.finished.connect(loop.quit)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    assert not page.busy()
    assert called[0] == str(executable)
    if available:
        assert called[1:] == [(installation, files["vmd_script"])]
        assert "已启动 VMD" in page.status.text()
    else:
        assert len(called) == 1
        assert "未检测到可用的 VMD" in page.status.text()
