"""Command, output admission and UI coverage for vendor docking adapters."""

from dataclasses import replace
import json
from pathlib import Path
import sys

from PySide6.QtCore import QEventLoop, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
import pytest

from app.gui import docking_page
from workflow.docking_engines import create_native_docking_job, validate_native_output


SDF = "ligand\n\n\n  1  0  0  0  0  0            999 V2000\n    1.0    2.0    3.0 C\nM  END\n$$$$\n"
MOL2 = "@<TRIPOS>MOLECULE\npose\n@<TRIPOS>ATOM\n1 CA 1.0 2.0 3.0 C.3\n"
ATOM = "ATOM      1  C1  LIG A   1       1.500  -2.500   3.500  1.00  0.00           C\n"


def project(tmp_path, **fields):
    root = tmp_path / "vendor project"
    root.mkdir()
    result = {}
    for key, value in fields.items():
        if key in {"result", "poses", "preset"}:
            result[key] = value
        else:
            path = root / value
            path.write_text("test-owned input\n", encoding="utf-8")
            result[key] = str(path)
    return root, result


@pytest.mark.parametrize("engine, entries, first_flag, result", [
    ("autodock4", {"config": "ligand.dpf"}, "-p", "poses.dlg"),
    ("dock6", {"config": "sample.in", "result": "scored.mol2"}, "-i", "scored.mol2"),
    ("ftdock", {"static": "fixed.parsed", "mobile": "mobile.parsed"}, "-static", "ftdock_global.dat"),
    ("rpscore", {"candidates": "from-ftdock.dat", "matrix": "best.matrix"}, "-in", "ftdock_rpscored.dat"),
    ("multidock", {"complex": "prepared.pdb", "control": "control", "rotamers": "energy"}, "prepared.pdb", "refined.pdb"),
    ("fred", {"receptor": "site.oedu", "ligand": "ligands.sdf"}, "-receptor", "poses.sdf"),
    ("surflex", {"ligand": "prep.sfdb", "site": "proto.mol2", "core": "core.mol2", "receptor": "protein.mol2",
                 "preset": "-pquant"}, "-pquant", "surflex-results.mol2"),
    ("flexx", {"receptor": "protein.pdb", "ligand": "ligand.sdf", "reference": "reference.sdf", "poses": "5"}, "-i", "poses.sdf"),
    ("glide", {"config": "ligands.in", "result": "ligands_pv.maegz"}, "ligands.in", "ligands_pv.maegz"),
    ("gold", {"config": "gold.conf", "result": "gold_soln_ligand_1.mol2"}, "gold.conf", "gold_soln_ligand_1.mol2"),
    ("mvd", {"config": "job file.mvdscript", "result": "results.mol2"}, "job file.mvdscript", "results.mol2"),
])
def test_vendor_command_and_expected_native_output(tmp_path, engine, entries, first_flag, result):
    root, fields = project(tmp_path, **entries)
    job = create_native_docking_job(engine, sys.executable, fields, tmp_path / "results")
    assert job.result.name == result
    assert Path(job.steps[-1].command[1]).name == first_flag
    assert job.working_directory == (root if engine in {"autodock4", "dock6", "rpscore", "glide", "gold", "mvd"} else job.directory)
    assert job.result.parent == (root if "result" in entries else job.directory)
    assert json.loads((job.directory / "docking.json").read_text(encoding="utf-8"))["engine"] == engine
    if engine == "glide":
        assert job.steps[0].command[-3:] == ("-HOST", "localhost", "-WAIT")
    if engine == "fred":
        assert job.steps[0].command[-6:-4] == ("-dock_resolution", "Standard")
    if engine == "flexx":
        assert job.steps[0].command[-4:] == ("--max-nof-conf", "5", "-o", "poses.sdf")
    if engine == "surflex":
        assert job.steps[0].command[2] == "dock_list"


def test_autogrid_precedes_autodock_and_uses_same_directory(tmp_path):
    root, fields = project(tmp_path, config="ligand.dpf", grid="maps.gpf")
    fields["autogrid"] = sys.executable
    job = create_native_docking_job("autodock4", sys.executable, fields, tmp_path / "runs")
    assert job.working_directory == root
    assert [Path(step.output).suffix for step in job.steps] == [".glg", ".dlg"]
    assert job.steps[0].command[1:4] == ("-p", fields["grid"], "-l")


def test_external_project_blocks_stale_and_escaping_results(tmp_path):
    root, fields = project(tmp_path, config="job.in")
    result = tmp_path / "runs"
    for unsafe in ("../outside.mol2", "C:/absolute.mol2", str(root / "absolute.mol2")):
        with pytest.raises(ValueError, match="相对路径"):
            create_native_docking_job("dock6", sys.executable, {**fields, "result": unsafe}, result)
    (root / "output_scored.mol2").write_text(MOL2, encoding="utf-8")
    with pytest.raises(ValueError, match="已存在"):
        create_native_docking_job("dock6", sys.executable, fields, result)
    assert not result.exists()


@pytest.mark.parametrize("name, valid", [
    ("poses.sdf", SDF),
    ("output.mol2", MOL2),
    ("poses.dlg", "DOCKED: " + ATOM),
    ("refined.pdb", ATOM),
    ("candidates.dat", "G_DATA 1 42\n"),
    ("glide.mae", " m_atom[10] {\n"),
])
def test_native_outputs_require_engine_records(tmp_path, name, valid):
    path = tmp_path / name
    path.write_text("only header\n$$$$\n@<TRIPOS>ATOM\n", encoding="utf-8")
    with pytest.raises(ValueError, match="可识别"):
        validate_native_output(path, directory=tmp_path)
    path.write_text(valid, encoding="utf-8")
    validate_native_output(path, directory=tmp_path)


def wait_for_finish(page):
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(20)
    poll.timeout.connect(lambda: loop.quit() if not page.busy() else None)
    poll.start()
    QTimer.singleShot(5000, loop, loop.quit)
    if page.busy():
        loop.exec()
    poll.stop()
    assert not page.busy()


@pytest.mark.parametrize("writes_result", [True, False])
def test_flexx_gui_process_admits_only_real_native_artifacts(tmp_path, monkeypatch, writes_result, keep_qapplication_alive):
    _root, inputs = project(tmp_path, receptor="receptor.pdb", ligand="ligand.sdf", reference="reference.sdf")

    def launch_test_process(*args):
        job = create_native_docking_job(*args)
        payload = SDF if writes_result else ""
        script = f"from pathlib import Path; Path({str(job.result)!r}).write_text({payload!r}); print('test process')"
        return replace(job, steps=(replace(job.steps[0], command=(sys.executable, "-c", script)),))

    monkeypatch.setattr(docking_page, "create_native_docking_job", launch_test_process)
    page = docking_page.DockingPage()
    page.engine.setCurrentIndex(page.engine.findData("flexx"))
    _, program, fields = page._native_forms["flexx"]
    program.setText(sys.executable)
    for key, value in inputs.items():
        fields[key].setText(value)
    page.output.setText(str(tmp_path / "runs"))
    page.start.click()
    wait_for_finish(page)
    assert page.results.rowCount() == int(writes_result)
    assert page.workspaces.current_key() == "results"
    assert page.results.horizontalHeaderItem(1).text() == "原生结果文件"
    assert (page._directory / "docking.log").is_file()
    assert page.engine.isEnabled()
    assert ("已生成原生结果" in page.status.text()) is writes_result
    page.close()


def test_switching_engines_preserves_vina_parameters_and_pinned_actions(keep_qapplication_alive):
    page = docking_page.DockingPage()
    page.resize(605, 495)
    page.show()
    page.center[0].setText("27.5")
    for key in ("dock6", "gold", "fred", "ftdock", "flexx", "mvd"):
        page.engine.setCurrentIndex(page.engine.findData(key))
        QApplication.processEvents()
        assert page.native_inputs.isVisible() and not page.steps.steps["box"].isVisible()
        assert page.rect().contains(page.start.mapTo(page, QPoint(page.start.width() - 1, page.start.height() - 1)))
    page.engine.setCurrentIndex(page.engine.findData("vina"))
    assert page.center[0].text() == "27.5" and page.steps.steps["box"].isVisible()
    page.close()



def test_fred_receptor_drag_accepts_compound_extension(tmp_path, keep_qapplication_alive):
    receptor = tmp_path / "binding site.oeb.gz"
    receptor.write_bytes(b"fixture")
    page = docking_page.DockingPage()
    page.engine.setCurrentIndex(page.engine.findData("fred"))
    field = page._native_forms["fred"][2]["receptor"]
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(receptor))])
    args = (Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier)
    field.dragEnterEvent(QDragEnterEvent(QPoint(1, 1), *args))
    field.dropEvent(QDropEvent(QPointF(1, 1), *args))
    assert Path(field.text()) == receptor
    page.close()
