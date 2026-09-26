from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from workflow.components import parse_pdb_atoms
from workflow.errors import ValidationError
from workflow.structure_repair import repair_pdb_structure


def atom(serial: int, name: str, *, altloc: str = "", occupancy: float = 1.0,
         element: str = "C", x: float = 0.0) -> str:
    return (
        f"HETATM{serial:5d} {name:>4}{altloc}{'LIG':>3} {'A'}{1:4d}    "
        f"{x:8.3f}{0.0:8.3f}{0.0:8.3f}{occupancy:6.2f}{0.0:6.2f}          "
        f"{element:>2}\n"
    )


def test_coordinate_distinct_duplicate_is_renamed_without_source_overwrite(tmp_path: Path) -> None:
    source = tmp_path / "input.pdb"
    source.write_text(
        atom(1, "HO3", element="H", x=1.0)
        + atom(2, "HO3", element="H", x=2.0) + "END\n",
        encoding="utf-8",
    )
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    result = repair_pdb_structure(source, tmp_path / "fixed.pdb", tmp_path / "reports")
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert [record.name for record in parse_pdb_atoms(result.path)] == ["HO3A", "HO3B"]
    assert json.loads(result.report_json.read_text(encoding="utf-8"))["summary"][
        "renamed_duplicate_atoms"
    ] == 2


def test_exact_duplicate_is_removed_and_altloc_uses_highest_occupancy(tmp_path: Path) -> None:
    exact = tmp_path / "exact.pdb"
    exact.write_text(atom(1, "C1") + atom(2, "C1") + "END\n", encoding="utf-8")
    exact_result = repair_pdb_structure(exact, tmp_path / "exact-fixed.pdb", tmp_path / "exact-report")
    assert len(parse_pdb_atoms(exact_result.path)) == 1

    alternate = tmp_path / "alt.pdb"
    alternate.write_text(
        atom(1, "C1", altloc="A", occupancy=0.4)
        + atom(2, "C1", altloc="B", occupancy=0.6) + "END\n",
        encoding="utf-8",
    )
    alternate_result = repair_pdb_structure(
        alternate, tmp_path / "alt-fixed.pdb", tmp_path / "alt-report",
    )
    kept = parse_pdb_atoms(alternate_result.path)
    assert len(kept) == 1 and kept[0].serial == 2 and kept[0].altloc == ""


def test_invalid_name_is_normalized_only_with_known_element(tmp_path: Path) -> None:
    source = tmp_path / "invalid.pdb"
    source.write_text(atom(1, "@@@", element="H") + "END\n", encoding="utf-8")
    result = repair_pdb_structure(source, tmp_path / "fixed.pdb", tmp_path / "report")
    assert parse_pdb_atoms(result.path)[0].name == "H1"

    unknown = tmp_path / "unknown.pdb"
    unknown.write_text(atom(1, "@@@", element="") + "END\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="Unknown element"):
        repair_pdb_structure(unknown, tmp_path / "unknown-fixed.pdb", tmp_path / "unknown-report")


def test_noop_repair_is_byte_identical(tmp_path: Path) -> None:
    source = tmp_path / "clean.pdb"
    source.write_bytes((atom(1, "C1") + "END\r\n").encode("utf-8"))
    result = repair_pdb_structure(source, tmp_path / "fixed.pdb", tmp_path / "report")
    assert result.changed is False
    assert result.path.read_bytes() == source.read_bytes()

