import logging
from pathlib import Path

import pytest

from workflow.errors import CommandExecutionError, ValidationError
from workflow.ligand import _run_acpype_with_encoding_retry, normalize_mol2_for_acpype
from workflow.topology import _ligand_parameter_cache_key


def test_mol2_guard_rejects_empty_atom_section(tmp_path: Path) -> None:
    path = tmp_path / "empty.mol2"
    path.write_text(
        "@<TRIPOS>MOLECULE\nUNL\n0 0 0 0 0\nSMALL\nNO_CHARGES\n"
        "@<TRIPOS>ATOM\n@<TRIPOS>BOND\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="empty MOL2"):
        normalize_mol2_for_acpype(path, "UNL")


def test_mol2_guard_adds_residue_and_infers_integer_charge(tmp_path: Path) -> None:
    path = tmp_path / "ligand.mol2"
    path.write_text(
        "@<TRIPOS>MOLECULE\nLigand\n2 1 0 0 0\nSMALL\nUSER_CHARGES\n\n"
        "@<TRIPOS>ATOM\n"
        "1 N1 0.0 0.0 0.0 N.4 9 OLD 0.5\n"
        "2 C1 1.4 0.0 0.0 C.3 9 OLD 0.5\n"
        "@<TRIPOS>BOND\n1 1 2 1\n",
        encoding="utf-8",
    )
    result = normalize_mol2_for_acpype(path, "L01")
    text = path.read_text(encoding="utf-8")
    assert result.atom_count == 2 and result.bond_count == 1
    assert result.residue_name == "L01" and result.inferred_charge == 1
    assert "1 L01 1 TEMP" in text
    assert "N.4 1 L01 0.5" in text


def test_mol2_guard_removes_non_ascii_metadata_before_ambertools(tmp_path: Path) -> None:
    path = tmp_path / "unicode-title.mol2"
    path.write_text(
        "@<TRIPOS>MOLECULE\n配体标题\n2 1 0 0 0\nSMALL\nUSER_CHARGES\n中文注释\n"
        "@<TRIPOS>ATOM\n"
        "1 C1 0.0 0.0 0.0 C.3 1 OLD 0.0\n"
        "2 O1 1.4 0.0 0.0 O.2 1 OLD 0.0\n"
        "@<TRIPOS>BOND\n1 1 2 1\n",
        encoding="utf-8",
    )
    normalize_mol2_for_acpype(path, "L01")
    payload = path.read_bytes()
    assert payload.isascii()
    assert payload.splitlines()[1] == b"L01"


def test_acpype_utf8_prmtop_failure_repairs_once_and_resumes(tmp_path: Path) -> None:
    generated = tmp_path / "L01.acpype"
    generated.mkdir()
    prmtop = generated / "L01_AC.prmtop"
    original = b"%FLAG TITLE\n%FORMAT(20a4)\nLIG\xff\xfe\n%FLAG POINTERS\n"
    prmtop.write_bytes(original)
    mol2 = tmp_path / "ligand.mol2"
    mol2.write_text("fixture", encoding="ascii")

    class FakeRunner:
        logger = logging.getLogger("test.acpype-retry")

        def __init__(self) -> None:
            self.calls = 0

        def run(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                raise CommandExecutionError(
                    "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff"
                )
            return None

    runner = FakeRunner()
    _run_acpype_with_encoding_retry(
        ["acpype", "-i", mol2.name], output_dir=tmp_path,
        molecule_basename="L01", mol2=mol2, runner=runner,  # type: ignore[arg-type]
    )
    assert runner.calls == 2
    assert prmtop.read_bytes() == original.replace(b"\xff", b"?").replace(b"\xfe", b"?")
    assert (generated / "L01_AC.prmtop.autogmx-nonutf8.bak").read_bytes() == original


def test_acpype_retry_does_not_mask_unrelated_failures(tmp_path: Path) -> None:
    class FakeRunner:
        logger = logging.getLogger("test.acpype-no-retry")

        def run(self, *_args, **_kwargs):
            raise CommandExecutionError("Antechamber failed: invalid valence")

    mol2 = tmp_path / "ligand.mol2"
    mol2.write_text("fixture", encoding="ascii")
    with pytest.raises(CommandExecutionError, match="invalid valence"):
        _run_acpype_with_encoding_retry(
            ["acpype", "-i", mol2.name], output_dir=tmp_path,
            molecule_basename="L01", mol2=mol2, runner=FakeRunner(),  # type: ignore[arg-type]
        )


def test_mol2_guard_repairs_duplicate_openbabel_hydrogen_names(tmp_path: Path) -> None:
    path = tmp_path / "ligand_from_wsl.mol2"
    atom_rows = [
        f"{index} C{index} {index:.1f} 0.0 0.0 C.3 1 UNL 0.0"
        for index in range(1, 12)
    ]
    atom_rows.extend([
        "12 O1 12.0 0.0 0.0 O.2 1 UNL 0.0",
        "13 H 1.0 1.0 0.0 H 1 UNL 0.0",
        "14 H 2.0 1.0 0.0 H 1 UNL 0.0",
        "15 H1 3.0 1.0 0.0 H 1 UNL 0.0",
    ])
    bonds = [f"{index} {index} {index + 1} 1" for index in range(1, 12)]
    bonds.extend(["12 1 13 1", "13 2 14 1", "14 3 15 1"])
    path.write_text(
        "@<TRIPOS>MOLECULE\nUNL\n15 14 0 0 0\nSMALL\nUSER_CHARGES\n\n"
        "@<TRIPOS>ATOM\n" + "\n".join(atom_rows) + "\n"
        "@<TRIPOS>BOND\n" + "\n".join(bonds) + "\n",
        encoding="utf-8",
    )

    result = normalize_mol2_for_acpype(path, "UNL")
    atom_section = path.read_text(encoding="utf-8").split("@<TRIPOS>ATOM\n", 1)[1].split(
        "@<TRIPOS>BOND", 1,
    )[0]
    names = [line.split()[1] for line in atom_section.splitlines() if line.strip()]
    assert len(names) == len({name.upper() for name in names}) == 15
    assert all(1 <= len(name) <= 4 and name[0].isalpha() for name in names)
    assert result.atom_count == 15 and result.bond_count == 14
    assert result.renamed_atom_count == 1
    assert result.inferred_charge == 0


def test_ligand_cache_key_uses_content_not_transient_path(tmp_path: Path) -> None:
    left, right = tmp_path / "run_1" / "ligand.pdb", tmp_path / "run_2" / "ligand.pdb"
    left.parent.mkdir()
    right.parent.mkdir()
    left.write_text("HETATM test\n", encoding="utf-8")
    right.write_text("HETATM test\n", encoding="utf-8")
    ligand_config = {"parameterization": "acpype", "net_charge": 0}
    config = {"forcefield": {"protein": "amber99sb-ildn"}, "environment": {"ph": 7.4}}
    assert _ligand_parameter_cache_key(left, ligand_config, config, "L01") == (
        _ligand_parameter_cache_key(right, ligand_config, config, "L01")
    )
