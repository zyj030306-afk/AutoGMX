import json
from pathlib import Path

from workflow.components import identify_pdb_components
from workflow.topology import build_topology


def _gro(path: Path, residue: str) -> None:
    path.write_text(
        f"{residue}\n2\n"
        f"{1:5d}{residue:<5}{'C1':>5}{1:5d}{0.0:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        f"{1:5d}{residue:<5}{'C2':>5}{2:5d}{0.1:8.3f}{0.0:8.3f}{0.0:8.3f}\n"
        "   0.00000   0.00000   0.00000\n", encoding="utf-8",
    )


def _itp(path: Path, molecule: str, residue: str, charge: int) -> None:
    path.write_text(
        f"[ moleculetype ]\n{molecule} 3\n\n[ atoms ]\n"
        f"1 c3 1 {residue} C1 1 {charge:.1f} 12.0\n"
        f"2 c3 1 {residue} C2 1 0.0 12.0\n", encoding="utf-8",
    )


def test_two_nonpolymers_assemble_from_independent_topologies(tmp_path: Path) -> None:
    source = tmp_path / "pair.pdb"
    source.write_text(
        "HETATM    1  C1  L01 A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    2  C2  L01 A   1       1.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    3  C1  L02 B   2       3.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    4  C2  L02 B   2       4.000   0.000   0.000  1.00  0.00           C  \nEND\n",
        encoding="utf-8",
    )
    _atoms, selected = identify_pdb_components(source)
    ligand_configs: dict[str, dict[str, object]] = {}
    for number, component in enumerate(selected, 1):
        itp, gro = tmp_path / f"source_{number}.itp", tmp_path / f"source_{number}.gro"
        charge = -1 if number == 1 else 1
        # Imported parameter packages often reuse the same generic ACPYPE
        # moleculetype even when they belong to different selected components.
        _itp(itp, "L01", f"L0{number}", charge)
        _gro(gro, f"L0{number}")
        ligand_configs[component.id] = {
            "parameterization": "import", "itp": str(itp), "gro": str(gro),
            "prm": None, "net_charge": charge,
        }
    config = {
        "environment": {"ph": 7.4, "protonation": {"manual_overrides": {}, "allow_default_protonation": True}},
        "forcefield": {"protein": "amber99sb-ildn", "water": "tip3p", "ligand": "user-amber"},
        "ligand": ligand_configs[selected[0].id], "ligands": ligand_configs,
    }
    result = build_topology(source, selected, config, tmp_path / "topology", tmp_path / "reports", object(), "unused")
    assert [item["net_charge_e"] for item in result["component_charges"]] == [-1.0, 1.0]
    assert [(item["atom_start"], item["atom_end"]) for item in result["component_charges"]] == [(1, 2), (3, 4)]
    assert [item["molecule_name"] for item in result["ligands"]] == ["L01", "L02"]
    topol = (tmp_path / "topology" / "topol.top").read_text(encoding="utf-8")
    assert "L01                  1" in topol
    assert "L02                  1" in topol
    assert "L02 3" in (tmp_path / "topology" / "ligand_002.itp").read_text(encoding="utf-8")
    assert "L01 3" in (tmp_path / "source_2.itp").read_text(encoding="utf-8")
    audit = json.loads((tmp_path / "reports" / "ligand_parameterization.json").read_text(encoding="utf-8"))
    assert [item["source_molecule_name"] for item in audit["ligands"]] == ["L01", "L01"]
    assert [item["molecule_name"] for item in audit["ligands"]] == ["L01", "L02"]
