from pathlib import Path

import pytest

from workflow.components import AtomRecord, Component
from workflow.errors import ValidationError
from workflow import ligand as ligand_module
from workflow.ligand import LigandFiles
from workflow.ligand_identity import (
    identify_ligand_component,
    parse_ligand_code_input,
    verify_rcsb_candidate,
)


def _component(name: str = "UNL") -> tuple[list[AtomRecord], Component]:
    atoms = [
        AtomRecord(0, "HETATM", 1, "C1", "", name, "A", "1", 0, 0, 0, "C"),
        AtomRecord(1, "HETATM", 2, "N1", "", name, "A", "1", 1, 0, 0, "N"),
        AtomRecord(2, "HETATM", 3, "O1", "", name, "A", "1", 2, 0, 0, "O"),
    ]
    component = Component(
        "component_2", f"{name} chain A", "small-molecule ligand", "A",
        [name], ["1"], [0, 1, 2], 3, 1,
    )
    return atoms, component


def _sdf(path: Path, elements: list[str]) -> None:
    atom_rows = [
        f"{float(index):10.4f}{0.0:10.4f}{0.0:10.4f} {element:<3} 0  0  0  0  0  0  0  0  0  0  0  0"
        for index, element in enumerate(elements)
    ]
    bonds = ["  1  2  1  0  0  0  0"] if len(elements) > 1 else []
    path.write_text(
        "candidate\nAutoGMX\n\n"
        f"{len(elements):3d}{len(bonds):3d}  0  0  0  0            999 V2000\n"
        + "\n".join(atom_rows + bonds)
        + "\nM  END\n$$$$\n",
        encoding="utf-8",
    )


def test_code_input_splits_placeholders_and_real_candidates() -> None:
    for value in ("UNL / HET", "UNL \u3001HET", "UNL,HET"):
        parsed = parse_ligand_code_input(value)
        assert parsed.placeholders == ("UNL",)
        assert parsed.candidates == ("HET",)
    assert parse_ligand_code_input("HETATM").record_words == ("HETATM",)


def test_unknown_component_gets_formula_without_claiming_exact_name() -> None:
    atoms, component = _component()
    identity = identify_ligand_component(atoms, component)
    assert identity.formula == "CNO"
    assert identity.heavy_element_counts == {"C": 1, "N": 1, "O": 1}
    assert identity.placeholder_codes == ("UNL",)
    assert identity.exact_name_known is False
    assert identity.recommended_route == "selected-coordinates"


def test_rcsb_candidate_requires_exact_heavy_element_match(tmp_path: Path) -> None:
    atoms, component = _component()
    identity = identify_ligand_component(atoms, component)
    matching = tmp_path / "matching.sdf"
    _sdf(matching, ["C", "N", "O", "H", "H"])
    signature = verify_rcsb_candidate(identity, matching, "ABC")
    assert signature.heavy_element_counts == identity.heavy_element_counts

    mismatch = tmp_path / "mismatch.sdf"
    _sdf(mismatch, ["C", "C", "O"])
    with pytest.raises(ValidationError, match="does not match selected"):
        verify_rcsb_candidate(identity, mismatch, "HET")


def test_selected_coordinate_route_writes_identity_and_parameter_files(
    tmp_path: Path, monkeypatch,
) -> None:
    source = tmp_path / "complex.pdb"
    source.write_text(
        "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    2  C1  UNL B   2       2.000   0.000   0.000  1.00  0.00           C  \n"
        "HETATM    3  O1  UNL B   2       3.200   0.000   0.000  1.00  0.00           O  \nEND\n",
        encoding="utf-8",
    )

    def fake_prepare(_pdb, _config, output_dir, _runner, **_kwargs):
        itp, gro = Path(output_dir) / "ligand.itp", Path(output_dir) / "ligand.gro"
        itp.write_text(
            "[ moleculetype ]\nL01 3\n\n[ atoms ]\n"
            "1 c3 1 L01 C1 1 0.0 12.0\n2 oh 1 L01 O1 1 0.0 16.0\n",
            encoding="utf-8",
        )
        gro.write_text(
            "selected pose\n2\n"
            "    1L01     C1    1   0.200   0.000   0.000\n"
            "    1L01     O1    2   0.320   0.000   0.000\n"
            "   0.00000   0.00000   0.00000\n",
            encoding="utf-8",
        )
        return LigandFiles(itp, gro, None, "L01", "L01", 2, 0.0)

    monkeypatch.setattr(ligand_module, "prepare_ligand", fake_prepare)
    result = ligand_module.parameterize_selected_ligand(
        source,
        "component_2",
        tmp_path / "generated",
        object(),
        {"forcefield": {"protein": "amber99sb-ildn"}},
        net_charge=0,
    )
    assert result.itp.is_file() and result.gro.is_file()
    assert result.selected_pdb.is_file() and result.identification_report.is_file()
    assert result.identity.placeholder_codes == ("UNL",)
    assert (tmp_path / "generated" / "parameterization_record.json").is_file()
