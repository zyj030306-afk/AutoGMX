"""P450/heme coordination versus covalent-linkage regressions."""

from __future__ import annotations

import json
from pathlib import Path

from workflow.components import AtomRecord, default_selected_ligand_ids, identify_components
from workflow.heme import evaluate_heme_workflow, inspect_heme_centers
from workflow.heme_relations import is_heme_c_covalent_pair, is_metal_coordination_pair
from workflow.structure import blocking_structure_issues, validate_structure


def _atom(
    record: str,
    serial: int,
    name: str,
    resname: str,
    chain: str,
    resid: int,
    x: float,
    y: float,
    z: float,
    element: str,
) -> str:
    return (
        f"{record:<6}{serial:5d} {name:^4} {resname:>3} {chain}{resid:4d}    "
        f"{x:8.3f}{y:8.3f}{z:8.3f}  1.00 20.00          {element:>2}"
    )


def _conect(*serials: int) -> str:
    return "CONECT" + "".join(f"{serial:5d}" for serial in serials)


def _write_heme_with_partner(
    path: Path,
    *,
    heme_resname: str = "HEM",
    partner_resname: str | None = "CYS",
    partner_atom: str = "SG",
    partner_element: str = "S",
    partner_distance: float = 2.251,
    heme_atom_name: str = "FE",
    conect: bool = True,
) -> Path:
    lines = [
        _atom("HETATM", 8465, heme_atom_name, heme_resname, "B", 1, 0.0, 0.0, 0.0, "FE" if heme_atom_name == "FE" else "C"),
        _atom("HETATM", 8466, "NA", heme_resname, "B", 1, 2.003, 0.0, 0.0, "N"),
        _atom("HETATM", 8467, "NB", heme_resname, "B", 1, -2.019, 0.0, 0.0, "N"),
        _atom("HETATM", 8468, "ND", heme_resname, "B", 1, 0.0, 1.989, 0.0, "N"),
        _atom("HETATM", 8469, "NC", heme_resname, "B", 1, 0.0, -2.050, 0.0, "N"),
    ]
    next_serial = 8470
    if heme_atom_name != "FE":
        lines[0] = _atom("HETATM", 8465, "FE", heme_resname, "B", 1, 0.0, 0.0, 0.0, "FE")
        lines.append(_atom("HETATM", next_serial, heme_atom_name, heme_resname, "B", 1, 1.820, 0.0, 0.0, "C"))
        heme_partner_serial = next_serial
        next_serial += 1
    else:
        heme_partner_serial = 8465
    if partner_resname is not None:
        if heme_atom_name != "FE":
            x, y, z = 3.640, 0.0, 0.0
        else:
            x, y, z = 0.0, 0.0, partner_distance
        lines.append(_atom("ATOM", next_serial, partner_atom, partner_resname, "A", 418, x, y, z, partner_element))
        partner_serial = next_serial
        if conect:
            lines.append(_conect(heme_partner_serial, partner_serial))
    elif conect:
        partner_serial = None
    path.write_text("\n".join(lines + ["END"]) + "\n", encoding="ascii")
    return path


def _center(path: Path) -> dict:
    atoms, components = identify_components(path)
    return inspect_heme_centers(path, atoms, components)[0]


def test_fe_cys_is_axial_coordination_not_heme_c(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(tmp_path / "p450.pdb")
    center = _center(pdb)

    assert center["heme_type_suggestion"] == "b"
    assert center["suggested_axial_ligands"] == ["A:CYS418:SG"]
    assert center["covalent_crosslinks"] == []
    assert center["coordination_links"][0]["heme_atom_name"] == "FE"
    assert center["coordination_links"][0]["partner_atom_name"] == "SG"
    assert center["coordination_links"][0]["partner_resname"] == "CYS"
    assert center["coordination_links"][0]["distance_A"] == 2.251
    assert center["coordination_links"][0]["is_metal_coordination"] is True
    assert center["coordination_links"][0]["is_covalent_crosslink"] is False


def test_fe_his_is_axial_coordination_not_polymer_ligand_covalent(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(
        tmp_path / "his.pdb",
        partner_resname="HIS",
        partner_atom="NE2",
        partner_element="N",
        partner_distance=2.1,
    )
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    report = validate_structure(pdb, components)

    assert center["heme_type_suggestion"] == "b"
    assert center["covalent_crosslinks"] == []
    assert center["coordination_links"][0]["partner_atom_name"] == "NE2"
    assert report["covalent_crosslinks"] == []
    assert report["coordination_links"]
    assert not any("Possible covalent polymer" in item["message"] for item in report["issues"])
    assert blocking_structure_issues(report) == []


def test_explicit_hec_remains_heme_c(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(
        tmp_path / "hec.pdb",
        heme_resname="HEC",
        partner_resname=None,
        conect=False,
    )
    assert _center(pdb)["heme_type_suggestion"] == "c"


def test_true_cys_heme_carbon_is_covalent_and_heme_c(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(
        tmp_path / "hemec.pdb",
        partner_resname="CYS",
        partner_atom="SG",
        partner_element="S",
        partner_distance=1.82,
        heme_atom_name="C1",
        conect=True,
    )
    atoms, components = identify_components(pdb)
    center = inspect_heme_centers(pdb, atoms, components)[0]
    report = validate_structure(pdb, components)

    assert center["heme_type_suggestion"] == "c"
    assert center["coordination_links"] == []
    assert center["covalent_crosslinks"][0]["heme_atom_name"] == "C1"
    assert center["covalent_crosslinks"][0]["is_covalent_crosslink"] is True
    assert center["covalent_crosslinks"][0]["is_metal_coordination"] is False
    assert report["coordination_links"] == []
    assert report["covalent_crosslinks"]
    assert report["covalent_crosslink_records"][0]["heme_atom_name"] == "C1"
    assert any("Possible covalent polymer" in item["message"] for item in report["issues"])
    assert blocking_structure_issues(report)


def test_heme_cofactor_is_not_default_acpype_ligand(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(tmp_path / "route.pdb", partner_resname=None, conect=False)
    _atoms, components = identify_components(pdb)
    assert default_selected_ligand_ids(components) == []


def test_p450_geometry_keeps_four_fe_n_distances(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(tmp_path / "geometry.pdb")
    center = _center(pdb)
    assert [item["distance_A"] for item in center["porphyrin_nitrogens"]] == [2.003, 2.019, 1.989, 2.05]
    assert center["iron"] == {"label": "B:HEM1:FE", "serial": 8465}


def test_shared_predicates_cover_met_and_oxygen_axial_donors() -> None:
    iron = AtomRecord(1, "HETATM", 1, "FE", "", "HEM", "B", "1", 0.0, 0.0, 0.0, "FE")
    met_s = AtomRecord(2, "ATOM", 2, "SD", "", "MET", "A", "10", 0.0, 0.0, 2.35, "S")
    water_o = AtomRecord(3, "HETATM", 3, "O", "", "HOH", "A", "11", 0.0, 0.0, 2.10, "O")
    assert is_metal_coordination_pair(iron, met_s)
    assert is_metal_coordination_pair(iron, water_o)
    assert not is_heme_c_covalent_pair(iron, met_s)


def test_coordination_report_is_additive_and_identity_stable(tmp_path: Path) -> None:
    pdb = _write_heme_with_partner(tmp_path / "report.pdb")
    atoms, components = identify_components(pdb)
    report = evaluate_heme_workflow(
        {"components": {"ligands": []}, "forcefield": {"protein": "amber14sb"}},
        pdb,
        atoms,
        components,
        tmp_path / "reports",
    )
    persisted = json.loads((tmp_path / "reports" / "heme_workflow.json").read_text(encoding="utf-8"))
    assert persisted["centers"][0]["coordination_links"] == report["centers"][0]["coordination_links"]
    assert persisted["centers"][0]["covalent_crosslinks"] == []
    assert persisted["p450_identity"] == report["p450_identity"]
    assert persisted["p450_identity_digest"] == report["p450_identity_digest"]
