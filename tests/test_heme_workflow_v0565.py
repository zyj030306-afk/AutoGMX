"""Heme/iron-porphyrin workflow regressions for 0.5.65."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from app.gui.heme_panel import HemeWorkflowPanel
from workflow.components import identify_components
from workflow.heme import (
    embedded_heme_components,
    evaluate_heme_workflow,
    install_heme_forcefield,
    inspect_heme_centers,
)
from workflow.topology import build_topology


def _atom(record, serial, name, resname, chain, resid, x, y, z, element):
    return (
        f"{record:<6}{serial:5d} {name:^4} {resname:>3} {chain}{resid:4d}    "
        f"{x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00          {element:>2}"
    )


def _heme_pdb(path: Path) -> Path:
    lines = [
        _atom("ATOM", 1, "NE2", "HIS", "A", 1, 0.0, 0.0, 2.1, "N"),
        _atom("ATOM", 2, "CA", "HIS", "A", 1, 4.0, 0.0, 3.0, "C"),
        _atom("HETATM", 10, "FE", "HEM", "A", 500, 0.0, 0.0, 0.0, "FE"),
        _atom("HETATM", 11, "NA", "HEM", "A", 500, 2.0, 0.0, 0.0, "N"),
        _atom("HETATM", 12, "NB", "HEM", "A", 500, -2.0, 0.0, 0.0, "N"),
        _atom("HETATM", 13, "NC", "HEM", "A", 500, 0.0, 2.0, 0.0, "N"),
        _atom("HETATM", 14, "ND", "HEM", "A", 500, 0.0, -2.0, 0.0, "N"),
        _atom("HETATM", 15, "C1", "HEM", "A", 500, 3.0, 0.0, 0.0, "C"),
        "CONECT   10    1   11   12   13   14",
        "END",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def _template(directory: Path) -> Path:
    directory.mkdir()
    (directory / "forcefield.itp").write_text("; reviewed force field\n", encoding="utf-8")
    (directory / "aminoacids.rtp").write_text("[ HEM ]\n [ atoms ]\n", encoding="utf-8")
    (directory / "specbond.dat").write_text("HEM FE 1 HIS NE2 1 0.21 HEM HIS1\n", encoding="utf-8")
    return directory


def _configured(center, template: Path | None = None, route: str = "forcefield-template"):
    item = {
        "route": route,
        "heme_type": "b",
        "oxidation_state": 3,
        "spin_state": "low",
        "coordination_number": 5,
        "axial_ligands": ["A:HIS1:NE2"],
        "axial_ligands_confirmed": True,
        "parameter_source": "reviewed heme parameter set DOI:test",
        "state_confirmed": True,
        "forcefield_family": "amber",
    }
    if template is not None:
        item["template_directory"] = str(template)
    return {
        "components": {"ligands": []},
        "forcefield": {"protein": "amber14sb"},
        "heme": {"enabled": True, "centers": {center["id"]: item}},
    }


def test_heme_detection_finds_iron_porphyrin_axial_ligand_and_flags(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    heme = next(item for item in components if item.kind == "cofactor")
    assert {"heme-center", "metal-center"} <= set(heme.flags)
    centers = inspect_heme_centers(pdb, atoms, components)
    assert len(centers) == 1
    assert centers[0]["heme_type_suggestion"] == "b"
    assert len(centers[0]["porphyrin_nitrogens"]) == 4
    assert centers[0]["suggested_axial_ligands"][0] == "A:HIS1:NE2"


def test_unconfigured_heme_and_ordinary_ligand_route_are_blocked(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    report = evaluate_heme_workflow(
        {"components": {"ligands": [center["component_id"]]}, "forcefield": {"protein": "amber14sb"}},
        pdb, atoms, components, tmp_path / "reports",
    )
    assert report["blocking"]
    assert any("ACPYPE" in item for item in report["blocking"])
    assert (tmp_path / "reports" / "heme_workflow.md").is_file()


def test_reviewed_complete_forcefield_template_passes_and_is_embedded(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    template = _template(tmp_path / "reviewed.ff")
    config = _configured(center, template)
    report = evaluate_heme_workflow(config, pdb, atoms, components, tmp_path / "reports")
    assert report["blocking"] == []
    assert report["classical_md_allowed"] is True
    embedded = embedded_heme_components(components, config, report)
    assert [item.id for item in embedded] == [center["component_id"]]
    installed = install_heme_forcefield(config, tmp_path / "topology")
    assert installed == "autogmx_heme"
    assert (tmp_path / "topology" / "autogmx_heme.ff" / "specbond.dat").is_file()


def test_mcpb_route_exports_center_model_then_blocks_classical_md(tmp_path: Path) -> None:
    pdb = _heme_pdb(tmp_path / "heme.pdb")
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    config = _configured(center, route="mcpb")
    report = evaluate_heme_workflow(config, pdb, atoms, components, tmp_path / "reports")
    assert report["blocking"]
    export = Path(report["centers"][0]["mcpb_export"])
    assert (export / "center_model.pdb").is_file()
    assert (export / "heme_center.json").is_file()
    assert "not a completed metal parameter set" in (export / "heme_center.json").read_text(
        encoding="utf-8"
    )


def test_heme_panel_persists_each_center_without_guessing_state() -> None:
    app = QApplication.instance() or QApplication([])
    panel = HemeWorkflowPanel()
    panel.set_centers([{
        "id": "component_2", "component_id": "component_2",
        "iron": {"label": "A:HEM500:FE"}, "heme_type_suggestion": "b",
        "porphyrin_nitrogens": [{}, {}, {}, {}],
        "axial_candidates": [{"label": "A:HIS1:NE2", "distance_A": 2.1}],
        "suggested_axial_ligands": ["A:HIS1:NE2"],
    }])
    config = panel.configuration("amber")
    center = config["centers"]["component_2"]
    assert center["route"] == "unconfigured"
    assert center["heme_type"] == "b"
    assert center["oxidation_state"] is None
    assert center["state_confirmed"] is False
    panel.close()
    app.processEvents()


def test_template_heme_is_embedded_but_not_mapped_as_an_ordinary_ligand(
    tmp_path: Path,
) -> None:
    pdb = _heme_pdb(tmp_path / "heme_and_ligand.pdb")
    lines = pdb.read_text(encoding="ascii").splitlines()
    insert_at = lines.index("CONECT   10    1   11   12   13   14")
    lines[insert_at:insert_at] = [
        _atom("HETATM", 20, "C1", "LIG", "B", 1, 6.0, 0.0, 0.0, "C"),
        _atom("HETATM", 21, "C2", "LIG", "B", 1, 7.0, 0.0, 0.0, "C"),
    ]
    pdb.write_text("\n".join(lines) + "\n", encoding="ascii")
    _atoms, components = identify_components(pdb)
    protein = next(item for item in components if item.kind == "protein")
    ligand = next(item for item in components if item.kind == "small-molecule ligand")
    heme = next(item for item in components if "heme-center" in item.flags)
    center = inspect_heme_centers(pdb, _atoms, components)[0]
    template = _template(tmp_path / "reviewed.ff")
    ligand_itp = tmp_path / "ligand.itp"
    ligand_itp.write_text(
        "[ moleculetype ]\nL01 3\n\n[ atoms ]\n"
        "1 c3 1 LIG C1 1 0.0 12.0\n2 c3 1 LIG C2 1 0.0 12.0\n",
        encoding="utf-8",
    )
    ligand_gro = tmp_path / "ligand.gro"
    ligand_gro.write_text(
        "LIG\n2\n"
        f"{1:5d}{'LIG':<5}{'C1':>5}{1:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        f"{1:5d}{'LIG':<5}{'C2':>5}{2:5d}{0.1:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        "   0.00000   0.00000   0.00000\n",
        encoding="utf-8",
    )
    config = _configured(center, template)
    config.update({
        "environment": {
            "ph": 7.4,
            "protonation": {
                "manual_overrides": {}, "allow_default_protonation": True,
            },
        },
        "forcefield": {
            "protein": "amber14sb", "water": "tip3p", "ligand": "user-amber",
        },
        "ligand": {
            "parameterization": "import", "itp": str(ligand_itp),
            "gro": str(ligand_gro), "prm": None, "net_charge": 0,
        },
    })

    class Runner:
        def run(self, command, *, cwd, **_kwargs):
            assert command[1] == "pdb2gmx"
            assert command[command.index("-ff") + 1] == "autogmx_heme"
            source = Path(command[command.index("-f") + 1])
            text = source.read_text(encoding="utf-8")
            assert " HEM " in text and " LIG " not in text
            gro = Path(cwd) / command[command.index("-o") + 1]
            atoms = [
                f"{1:5d}{'SYS':<5}{('A' + str(index)):>5}{index:5d}"
                f"{index / 100:8.3f}{0.0:8.3f}{0.0:8.3f}"
                for index in range(1, protein.atom_count + heme.atom_count + 1)
            ]
            gro.write_text(
                "protein + heme\n" + str(len(atoms)) + "\n"
                + "\n".join(atoms) + "\n   1.00000   1.00000   1.00000\n",
                encoding="utf-8",
            )
            top = Path(cwd) / command[command.index("-p") + 1]
            atom_rows = "\n".join(
                f"{index} c3 1 SYS A{index} {index} 0.0 12.0"
                for index in range(1, len(atoms) + 1)
            )
            top.write_text(
                '#include "autogmx_heme.ff/forcefield.itp"\n\n'
                "[ moleculetype ]\nProtein_chain_A 3\n\n[ atoms ]\n"
                + atom_rows
                + "\n\n[ system ]\nAutoGMX test\n\n[ molecules ]\n"
                "Protein_chain_A 1\n",
                encoding="utf-8",
            )
            return None

    result = build_topology(
        pdb, [protein, ligand], config, tmp_path / "topology",
        tmp_path / "reports", Runner(), "gmx",
    )
    assert [item["id"] for item in result["embedded_hemes"]] == [heme.id]
    assert [item["component_id"] for item in result["component_charges"]] == [
        protein.id, ligand.id,
    ]
