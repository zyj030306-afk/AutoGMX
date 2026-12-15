"""Regression coverage for Vina jobs admitted through the desktop page."""

from dataclasses import replace
import json
from pathlib import Path
import sys
import time

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent

from app.gui import docking_page
from workflow import docking


ATOM = "ATOM      1  C1  LIG A   1       1.500  -2.500   3.500  1.00  0.00     0.000 C"
LIGAND = f"ROOT\n{ATOM}\nENDROOT\nTORSDOF 0\n"
POSES = f"MODEL 1\nREMARK VINA RESULT: -7.3 0 0\n{LIGAND}ENDMDL\n" \
        f"MODEL 2\nREMARK VINA RESULT: -6.8 1.4 2.1\n{LIGAND}ENDMDL\n"


def prepared_pair(directory):
    receptor = directory / "std receptor.pdbqt"
    ligand = directory / "test ligand.pdbqt"
    receptor.write_text(ATOM + "\n", encoding="ascii")
    ligand.write_text(LIGAND, encoding="ascii")
    return receptor, ligand


def test_config_import_only_applies_geometry(tmp_path):
    config = tmp_path / "Vina config.txt"
    box = docking.DockingBox((0, -2.5, 3), (12, 13, 14))
    config.write_text(box.vina_config() + "receptor = arbitrary.pdbqt\nseed = 12345\n", encoding="ascii")
    assert docking.load_vina_box(config) == box
    config.write_text(box.vina_config() + "size_x = 16\n", encoding="ascii")
    with pytest.raises(ValueError, match="size_x"):
        docking.load_vina_box(config)


def test_reference_box_preserves_the_receptor_coordinate_frame(tmp_path):
    _, ligand = prepared_pair(tmp_path)
    box = docking.fit_docking_box(ligand, 4.5)
    assert box.center == (1.5, -2.5, 3.5)
    assert box.size == (9, 9, 9)


@pytest.mark.parametrize("ligand_suffix", [".SDF", ".PDB"])
def test_automatic_prep_and_exact_vina_arguments(tmp_path, ligand_suffix):
    receptor = tmp_path / "protein.PDB"
    ligand = tmp_path / f"ligand{ligand_suffix}"
    receptor.write_text(ATOM + "\n", encoding="ascii")
    ligand.write_text(ATOM + "\n" if ligand_suffix == ".PDB" else "content\n$$$$\n", encoding="ascii")
    options = docking.VinaOptions(exhaustiveness=64, num_modes=7, energy_range=4,
                                  min_rmsd=1.5, spacing=0.5, cpu=2, seed=-42, scoring="vinardo")
    job = docking.create_docking_job(
        receptor, ligand, tmp_path / "new output", docking.DockingBox((1, 2, 3), (4, 5, 6)), options,
        vina=sys.executable, preparation="openbabel", preparation_program=sys.executable,
    )
    assert [(step.title, step.output) for step in job.steps] == [
        ("准备受体", "receptor.pdbqt"), ("准备配体", "ligand.pdbqt"), ("Vina 对接", "poses.pdbqt"),
    ]
    assert job.steps[0].command[1:] == ("input-receptor.pdb", "-O", "receptor.pdbqt", "-h", "-xr", "-xc")
    assert job.steps[1].command[1:] == (f"input-ligand{ligand_suffix.lower()}", "-O", "ligand.pdbqt", "-h")
    command = job.steps[2].command[1:]
    assert dict(zip(command[::2], command[1::2])) == {
        "--receptor": "receptor.pdbqt", "--ligand": "ligand.pdbqt",
        "--config": "box.txt", "--out": "poses.pdbqt", "--exhaustiveness": "64",
        "--num_modes": "7", "--energy_range": "4", "--min_rmsd": "1.5",
        "--cpu": "2", "--seed": "-42", "--scoring": "vinardo", "--spacing": "0.5",
    }
    assert (job.directory / "input-receptor.pdb").read_bytes() == receptor.read_bytes()
    assert (job.directory / f"input-ligand{ligand_suffix.lower()}").read_bytes() == ligand.read_bytes()
    assert json.loads((job.directory / "docking.json").read_text(encoding="utf-8"))["options"]["seed"] == -42


def test_pdb_drag_and_mixed_preparation_use_the_same_tools(tmp_path):
    receptor = tmp_path / "protein.pdb"
    ligand = tmp_path / "small molecule.pdb"
    for path in (receptor, ligand):
        path.write_text(ATOM + "\n", encoding="ascii")

    page = docking_page.DockingPage()
    page.preparation.setCurrentIndex(page.preparation.findData("meeko"))
    for field, path in ((page.receptor, receptor), (page.ligand, ligand)):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        event = QDropEvent(QPointF(), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        field.dropEvent(event)
        assert event.isAccepted() and Path(field.text()) == path
    assert page._readiness()[1] == ""
    tools = page._required_tools()
    assert set(tools) == {"Vina", "Meeko", "Open Babel"}
    assert tools["Meeko"][-1][-1] == "import meeko.cli.mk_prepare_receptor"
    assert page.advanced.layout().isRowVisible(page._obabel_row)
    job = docking.create_docking_job(
        receptor, ligand, tmp_path / "output", docking.DockingBox((0, 0, 0), (10, 10, 10)),
        docking.VinaOptions(), vina=sys.executable, preparation="meeko",
        preparation_program=sys.executable, openbabel_program=sys.executable,
    )
    assert job.steps[0].command[1:3] == ("-m", "meeko.cli.mk_prepare_receptor")
    assert job.steps[1].command[1:] == ("input-ligand.pdb", "-O", "ligand.pdbqt", "-h")
    record = json.loads((job.directory / "docking.json").read_text(encoding="utf-8"))
    assert record["preparation_by_role"] == {"receptor": "meeko", "ligand": "openbabel"}


def test_multiple_ligands_are_rejected_before_start(tmp_path):
    receptor, _ = prepared_pair(tmp_path)
    ligand = tmp_path / "ligands.sdf"
    ligand.write_text("one\n$$$$\ntwo\n$$$$\n", encoding="ascii")
    with pytest.raises(ValueError, match="只能对接一个"):
        docking.create_docking_job(
            receptor, ligand, tmp_path / "output", docking.DockingBox((0, 0, 0), (10, 10, 10)),
            docking.VinaOptions(), vina=sys.executable, preparation="openbabel", preparation_program="",
        )
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("content, count", [(POSES, 2), (POSES.split("ENDMDL", 1)[0], 0)])
def test_gui_publishes_only_real_pose_blocks(
    tmp_path, monkeypatch, keep_qapplication_alive, content, count,
):
    app = keep_qapplication_alive
    page = docking_page.DockingPage()
    receptor, ligand = prepared_pair(tmp_path)
    page.receptor.setText(str(receptor))
    page.ligand.setText(str(ligand))
    page.vina.setText(sys.executable)
    output = tmp_path / "results"
    page.output.setText(str(output))
    page._show_box(docking.DockingBox((0, 0, 0), (15, 15, 15)))
    page.preset.setCurrentIndex(2)
    assert page.exhaustiveness.value() == 32
    page.exhaustiveness.setValue(20)
    assert page.preset.currentData() is None
    create = docking.create_docking_job

    def fixture_job(*args, **kwargs):
        job = create(*args, **kwargs)
        assert len(job.steps) == 1  # prepared inputs never enter a converter
        simulation = "from pathlib import Path; import sys; Path('poses.pdbqt').write_text(sys.argv[1])"
        step = replace(job.steps[0], command=(sys.executable, "-c", simulation, content))
        return replace(job, steps=(step,))

    monkeypatch.setattr(docking_page, "create_docking_job", fixture_job)
    # This test exercises only result publication. The process is a fixture,
    # so inject its explicit probe observation at the test boundary.
    from workflow.runtime_capabilities import CapabilityStatus
    command = docking.find_executable(sys.executable, "vina", "Vina")
    identity = page._tool_identity("Vina", command, ("--version",))
    generation = page.capabilities.begin_check("Vina", identity)
    page.capabilities.publish_check("Vina", identity, generation, CapabilityStatus.READY)
    page._refresh_readiness()
    page.start.click()
    deadline = time.monotonic() + 10
    while page.busy() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert not page.busy() and page.start.isEnabled()
    assert page.results.rowCount() == count
    directory, = output.iterdir()
    assert (directory / "vina.log").is_file()
    assert (directory / "scores.csv").exists() == bool(count)
    assert (directory / "best_pose.pdbqt").exists() == bool(count)


def test_box_import_checks_the_final_geometry_once(keep_qapplication_alive, monkeypatch):
    page = docking_page.DockingPage()
    checks = []
    original = page._readiness
    monkeypatch.setattr(page, "_readiness", lambda: checks.append(page._vina_geometry()) or original())
    box = docking.DockingBox((1.0, 2.0, 3.0), (12.0, 14.0, 16.0))
    page._show_box(box)
    assert checks == [box]
    page.deleteLater()
