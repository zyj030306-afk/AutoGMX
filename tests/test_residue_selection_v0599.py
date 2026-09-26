from __future__ import annotations

import sys
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.residue_selection import (
    CHI_ATOMS,
    MAX_SELECTED_RESIDUES,
    RESNAME_ALIASES,
    ResidueCatalog,
    ResidueCatalogEntry,
    build_residue_catalog,
    parse_residue_expression,
)


def _entry(index: int, chain: str, resid: int, resname: str = "TYR"):
    return ResidueCatalogEntry(
        key=f"residue:{index}",
        chain_label=chain,
        segid=chain,
        chain_id=chain,
        resid=resid,
        insertion_code="",
        resname=resname,
        residue_index=index,
        atom_indices=(index * 2, index * 2 + 1),
        heavy_atom_indices=(index * 2,),
        atom_names=("CA", "H"),
        atom_masses=(12.011, 1.008),
        dihedrals=(),
    )


def _catalog(*entries: ResidueCatalogEntry) -> ResidueCatalog:
    return ResidueCatalog(
        entries=tuple(entries),
        topology_atom_count=sum(len(item.atom_indices) for item in entries),
        chain_source="segid",
        warning=None,
    )


def test_empty_expression_selects_nothing_without_error():
    result = parse_residue_expression("  ", _catalog(_entry(0, "A", 45)))
    assert result.entries == ()
    assert result.errors == ()


def test_unqualified_duplicate_resid_is_rejected():
    catalog = _catalog(_entry(0, "A", 45), _entry(1, "B", 45))
    result = parse_residue_expression("45", catalog)
    assert result.entries == ()
    assert "A:45" in result.errors[0]
    assert "B:45" in result.errors[0]


def test_qualified_ranges_resolve_only_requested_chain():
    catalog = _catalog(
        _entry(0, "A", 45),
        _entry(1, "A", 46),
        _entry(2, "B", 45),
        _entry(3, "B", 101),
    )
    result = parse_residue_expression("A:45-46; B:101", catalog)
    assert [item.key for item in result.entries] == [
        "residue:0",
        "residue:1",
        "residue:3",
    ]
    assert result.errors == ()


def test_expression_whitespace_commas_duplicates_and_casefold_are_deterministic():
    catalog = _catalog(
        _entry(9, "A", 47),
        _entry(3, "A", 45),
        _entry(5, "A", 46),
    )
    result = parse_residue_expression(" a : 47, 45 - 46,45 ", catalog)
    assert [item.key for item in result.entries] == [
        "residue:3",
        "residue:5",
        "residue:9",
    ]
    assert result.errors == ()


@pytest.mark.parametrize(
    ("expression", "message"),
    [
        ("A:47-45", "起点大于终点"),
        ("Z:45", "未找到链"),
        ("A:999", "未找到残基"),
        ("A:45,", "<空>"),
        ("A:45;;B:45", "空的链选择段"),
        ("A：45", "无法识别"),
        ("A:４５", "无法识别"),
        ("A:45；B:45", "无法识别"),
        ("A:1:2", "无法识别"),
    ],
)
def test_invalid_expression_is_reported_without_execution(
    expression: str, message: str
):
    catalog = _catalog(_entry(0, "A", 45), _entry(1, "B", 45))
    result = parse_residue_expression(expression, catalog)
    assert message in "\n".join(result.errors)


def test_valid_entries_are_retained_for_gui_preview_when_another_token_fails():
    catalog = _catalog(_entry(0, "A", 45), _entry(1, "A", 46))
    result = parse_residue_expression("A:45,not-a-residue", catalog)
    assert [item.key for item in result.entries] == ["residue:0"]
    assert result.errors


def test_more_than_fifty_selected_residues_is_rejected():
    entries = tuple(_entry(index, "A", index + 1) for index in range(51))
    result = parse_residue_expression("A:1-51", _catalog(*entries))
    assert len(result.entries) == MAX_SELECTED_RESIDUES + 1
    assert "最多选择 50 个残基" in result.errors[-1]


def test_five_thousand_digit_ascii_number_is_rejected_without_exception():
    result = parse_residue_expression("9" * 5000, _catalog(_entry(0, "A", 1)))
    assert result.entries == ()
    assert "4096" in "\n".join(result.errors)


def test_numeric_token_that_is_unreasonably_long_is_rejected_before_int_conversion():
    result = parse_residue_expression("9" * 1000, _catalog(_entry(0, "A", 1)))
    assert result.entries == ()
    assert "残基编号" in "\n".join(result.errors)
    assert "过长" in "\n".join(result.errors)


def test_more_than_256_tokens_is_rejected_before_catalog_scanning():
    expression = ",".join("1" for _ in range(257))
    result = parse_residue_expression(expression, _catalog(_entry(0, "A", 1)))
    assert result.entries == ()
    assert "256" in "\n".join(result.errors)


def test_same_chain_same_resid_insertion_codes_require_table_selection():
    first = replace(_entry(0, "A", 45), insertion_code="A")
    second = replace(_entry(1, "A", 45), insertion_code="B")
    result = parse_residue_expression("A:45", _catalog(first, second))
    message = "\n".join(result.errors)
    assert result.entries == ()
    assert "A:45A" in message
    assert "A:45B" in message
    assert "插入码" in message
    assert "残基目录表" in message
    assert "必须指定链" not in message


class _MissingData:
    pass


MISSING = _MissingData()


class FakeAtomGroup:
    def __init__(
        self,
        indices=(),
        names=(),
        *,
        masses=MISSING,
        elements=MISSING,
        chain_ids=(),
        residues=(),
        fragments=MISSING,
        bonds=MISSING,
    ):
        self.indices = tuple(indices)
        self.names = tuple(names)
        self._masses = masses
        self._elements = elements
        self.chainIDs = tuple(chain_ids)
        self.residues = tuple(residues)
        self._fragments = fragments
        self._bonds = bonds

    def __len__(self):
        return len(self.indices)

    @property
    def masses(self):
        if self._masses is MISSING:
            raise AttributeError("masses are unavailable")
        return self._masses

    @property
    def elements(self):
        if self._elements is MISSING:
            raise AttributeError("elements are unavailable")
        return self._elements

    @property
    def fragments(self):
        if self._fragments is MISSING:
            raise RuntimeError("bonds are unavailable")
        return self._fragments

    @property
    def bonds(self):
        if self._bonds is MISSING:
            raise RuntimeError("bonds are unavailable")
        return self._bonds


@dataclass(frozen=True)
class FakeBond:
    indices: tuple[int, int]


@dataclass
class FakeSegment:
    ix: int
    segid: str


class FakeResidue:
    def __init__(
        self,
        ix: int,
        resid: int,
        resname: str,
        names: tuple[str, ...],
        *,
        start_index: int,
        segid: str = "",
        segment_ix: int = 0,
        chain_id: str = "",
        insertion_code: str = "",
        masses=MISSING,
        elements=MISSING,
    ):
        self.ix = ix
        self.resid = resid
        self.resname = resname
        self.segid = segid
        self.icode = insertion_code
        self.segment = FakeSegment(segment_ix, segid)
        indices = tuple(range(start_index, start_index + len(names)))
        if masses is MISSING:
            masses = tuple(12.0 for _ in names)
        if elements is MISSING:
            elements = tuple("H" if name.upper().startswith("H") else "C" for name in names)
        self.atoms = FakeAtomGroup(
            indices,
            names,
            masses=masses,
            elements=elements,
            chain_ids=tuple(chain_id for _ in names),
        )


class FakeUniverse:
    def __init__(
        self,
        residues: tuple[FakeResidue, ...],
        *,
        atom_count: int | None = None,
        fragments=MISSING,
        bonds=MISSING,
        no_protein: bool = False,
        selection_error: Exception | None = None,
    ):
        self._selection_error = selection_error
        self._no_protein = no_protein
        protein_indices = tuple(index for residue in residues for index in residue.atoms.indices)
        count = atom_count if atom_count is not None else (max(protein_indices, default=-1) + 1)
        if fragments is not MISSING:
            fragment_groups = tuple(
                FakeAtomGroup(indices=tuple(fragment_indices))
                for fragment_indices in fragments
            )
        else:
            fragment_groups = MISSING
        if bonds is not MISSING:
            protein_bonds = tuple(FakeBond(tuple(pair)) for pair in bonds)
        else:
            protein_bonds = MISSING
        self._protein = FakeAtomGroup(
            indices=protein_indices,
            names=tuple(name for residue in residues for name in residue.atoms.names),
            residues=residues,
            fragments=fragment_groups,
            bonds=protein_bonds,
        )
        self.atoms = FakeAtomGroup(indices=tuple(range(count)))

    def select_atoms(self, selection: str):
        assert selection == "protein"
        if self._selection_error is not None:
            raise self._selection_error
        if self._no_protein:
            return FakeAtomGroup(indices=(), residues=(), fragments=())
        return self._protein


def _install_fake_mdanalysis(monkeypatch, universe_or_error):
    def universe_factory(*args, **kwargs):
        assert kwargs == {"topology_format": "TPR"}
        if isinstance(universe_or_error, BaseException):
            raise universe_or_error
        return universe_or_error

    monkeypatch.setitem(sys.modules, "MDAnalysis", SimpleNamespace(Universe=universe_factory))


def test_catalog_uses_atom_indices_and_chain_specific_keys(monkeypatch, tmp_path):
    residues = (
        FakeResidue(0, 45, "TYR", ("N", "CA", "C", "O"), start_index=0, segid="A", segment_ix=0),
        FakeResidue(1, 45, "TYR", ("N", "CA", "C", "O"), start_index=8, segid="B", segment_ix=1),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues, atom_count=16))
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.topology_atom_count == 16
    assert catalog.chain_source == "segid"
    assert [(r.chain_label, r.resid, r.key) for r in catalog.entries] == [
        ("A", 45, "residue:0"),
        ("B", 45, "residue:1"),
    ]
    assert catalog.entries[0].atom_indices != catalog.entries[1].atom_indices
    assert catalog.warning is None


def test_catalog_falls_back_from_blank_segments_to_chain_ids(monkeypatch, tmp_path):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, chain_id="A"),
        FakeResidue(1, 10, "GLY", ("N", "CA", "C"), start_index=3, chain_id="B"),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues))
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.chain_source == "chain_id"
    assert [item.chain_label for item in catalog.entries] == ["A", "B"]
    assert [item.chain_id for item in catalog.entries] == ["A", "B"]


def test_catalog_falls_back_to_stable_protein_fragment_labels(monkeypatch, tmp_path):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0),
        FakeResidue(1, 11, "GLY", ("N", "CA", "C"), start_index=3),
        FakeResidue(2, 10, "ALA", ("N", "CA", "C"), start_index=6),
        FakeResidue(3, 11, "GLY", ("N", "CA", "C"), start_index=9),
    )
    # Deliberately reverse fragment order: labels must still follow the lowest atom index.
    fragments = ((6, 7, 8, 9, 10, 11), (0, 1, 2, 3, 4, 5))
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues, fragments=fragments))
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.chain_source == "fragment"
    assert [item.chain_label for item in catalog.entries] == [
        "Protein-1",
        "Protein-1",
        "Protein-2",
        "Protein-2",
    ]


def test_duplicate_segment_names_receive_stable_display_suffixes(monkeypatch, tmp_path):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="PROT", segment_ix=7),
        FakeResidue(1, 10, "ALA", ("N", "CA", "C"), start_index=3, segid="PROT", segment_ix=9),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues))
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.chain_source == "segid"
    assert [item.chain_label for item in catalog.entries] == ["PROT-1", "PROT-2"]
    assert [item.segid for item in catalog.entries] == ["PROT", "PROT"]


def test_segment_display_labels_are_unique_under_case_insensitive_manual_matching(
    monkeypatch, tmp_path
):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="Prot", segment_ix=1),
        FakeResidue(1, 10, "ALA", ("N", "CA", "C"), start_index=3, segid="PROT", segment_ix=2),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues))
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert [item.chain_label for item in catalog.entries] == ["Prot-1", "PROT-2"]
    result = parse_residue_expression("prot-1:10; prot-2:10", catalog)
    assert [item.key for item in result.entries] == ["residue:0", "residue:1"]
    assert result.errors == ()


def test_missing_masses_and_elements_use_name_based_heavy_atom_fallback(
    monkeypatch, tmp_path
):
    residue = FakeResidue(
        4,
        8,
        "SER",
        ("N", "CA", "H", "HA", "OG"),
        start_index=20,
        segid="A",
        masses=(),
        elements=(),
        insertion_code="B",
    )
    # Empty arrays model unavailable per-atom data just as a parser with no field.
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,), atom_count=25))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    assert item.atom_masses == (None, None, None, None, None)
    assert item.heavy_atom_indices == (20, 21, 24)
    assert item.insertion_code == "B"


def test_elements_take_precedence_over_hydrogen_like_atom_names(monkeypatch, tmp_path):
    residue = FakeResidue(
        0,
        1,
        "GLY",
        ("HG", "Q1", "CA"),
        start_index=0,
        segid="A",
        elements=("C", "H", "C"),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,)))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    assert item.heavy_atom_indices == (0, 2)


def test_blank_element_falls_back_per_atom_without_discarding_known_elements(
    monkeypatch, tmp_path
):
    residue = FakeResidue(
        0,
        1,
        "GLY",
        ("HG", "HA", "CA"),
        start_index=0,
        segid="A",
        elements=("C", "", "C"),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,)))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    assert item.heavy_atom_indices == (0, 2)


def test_no_protein_is_nonfatal_and_retains_topology_atom_count(monkeypatch, tmp_path):
    _install_fake_mdanalysis(
        monkeypatch, FakeUniverse((), atom_count=12, no_protein=True)
    )
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.entries == ()
    assert catalog.topology_atom_count == 12
    assert catalog.chain_source == "none"
    assert "未检测到蛋白" in (catalog.warning or "")


@pytest.mark.parametrize(
    "failure",
    [RuntimeError("bad TPR"), ValueError("unsupported parser")],
)
def test_mdanalysis_or_tpr_failure_is_a_nonfatal_catalog_warning(
    monkeypatch, tmp_path, failure
):
    _install_fake_mdanalysis(monkeypatch, failure)
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.entries == ()
    assert catalog.topology_atom_count == 0
    assert catalog.chain_source == "unavailable"
    assert str(failure) in (catalog.warning or "")


def test_protein_selection_parser_failure_is_also_nonfatal(monkeypatch, tmp_path):
    universe = FakeUniverse((), atom_count=7, selection_error=RuntimeError("selection failed"))
    _install_fake_mdanalysis(monkeypatch, universe)
    catalog = build_residue_catalog(tmp_path / "md.tpr")
    assert catalog.entries == ()
    assert catalog.topology_atom_count == 7
    assert catalog.chain_source == "unavailable"
    assert "selection failed" in (catalog.warning or "")


def _residue_with_names(
    resname: str, names: tuple[str, ...], *, ix: int = 0, start_index: int = 0
) -> FakeResidue:
    return FakeResidue(
        ix,
        ix + 1,
        resname,
        names,
        start_index=start_index,
        segid="A",
    )


@pytest.mark.parametrize(
    "resname",
    tuple(CHI_ATOMS) + tuple(RESNAME_ALIASES),
)
def test_all_standard_and_alias_sidechain_dihedrals_use_exact_atom_names(
    monkeypatch, tmp_path, resname
):
    canonical = RESNAME_ALIASES.get(resname, resname)
    definitions = CHI_ATOMS[canonical]
    names = tuple(dict.fromkeys(name for definition in definitions for name in definition))
    residue = _residue_with_names(resname, names)
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,)))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    name_to_index = dict(zip(names, item.atom_indices))
    chis = tuple(angle for angle in item.dihedrals if angle.name.startswith("chi"))
    assert [angle.name for angle in chis] == [
        f"chi{number}" for number in range(1, len(definitions) + 1)
    ]
    assert [angle.atom_indices for angle in chis] == [
        tuple(name_to_index[name] for name in definition)
        for definition in definitions
    ]


@pytest.mark.parametrize("resname", ["ALA", "GLY", "UNK"])
def test_residues_without_supported_sidechain_angles_do_not_guess_chi(
    monkeypatch, tmp_path, resname
):
    residue = _residue_with_names(resname, ("N", "CA", "CB", "CG"))
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,)))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    assert not any(angle.name.startswith("chi") for angle in item.dihedrals)


def test_duplicate_or_missing_named_atoms_skip_only_the_affected_chi(
    monkeypatch, tmp_path
):
    residue = _residue_with_names(
        "LYS", ("N", "CA", "CB", "CG", "CD", "CE", "NZ", "NZ")
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse((residue,)))
    item = build_residue_catalog(tmp_path / "md.tpr").entries[0]
    # Only chi4 needs the duplicated NZ; valid earlier angles remain available.
    assert [angle.name for angle in item.dihedrals] == ["chi1", "chi2", "chi3"]


def test_phi_psi_are_built_only_for_adjacent_residues_in_same_chain(
    monkeypatch, tmp_path
):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="A", segment_ix=0),
        FakeResidue(1, 11, "ALA", ("N", "CA", "C"), start_index=3, segid="A", segment_ix=0),
        FakeResidue(2, 12, "ALA", ("N", "CA", "C"), start_index=6, segid="A", segment_ix=0),
        FakeResidue(3, 10, "ALA", ("N", "CA", "C"), start_index=9, segid="B", segment_ix=1),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues))
    entries = build_residue_catalog(tmp_path / "md.tpr").entries
    assert [angle.name for angle in entries[0].dihedrals] == ["psi"]
    assert [angle.name for angle in entries[1].dihedrals] == ["phi", "psi"]
    assert [angle.name for angle in entries[2].dihedrals] == ["phi"]
    assert entries[3].dihedrals == ()
    assert entries[1].dihedrals[0].atom_indices == (2, 3, 4, 5)
    assert entries[1].dihedrals[1].atom_indices == (3, 4, 5, 6)


def test_explicit_peptide_bond_allows_phi_psi_even_with_nonconsecutive_residue_indices(
    monkeypatch, tmp_path
):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="A"),
        FakeResidue(2, 11, "ALA", ("N", "CA", "C"), start_index=3, segid="A"),
    )
    _install_fake_mdanalysis(
        monkeypatch,
        FakeUniverse(residues, bonds=((2, 3),)),
    )
    entries = build_residue_catalog(tmp_path / "md.tpr").entries
    assert [angle.name for angle in entries[0].dihedrals] == ["psi"]
    assert [angle.name for angle in entries[1].dihedrals] == ["phi"]


def test_available_bond_data_blocks_phi_psi_without_direct_peptide_bond(
    monkeypatch, tmp_path
):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="A"),
        FakeResidue(1, 11, "ALA", ("N", "CA", "C"), start_index=3, segid="A"),
    )
    # Internal backbone bonds prove bond data are available, but C(0)-N(1) is absent.
    bonds = ((0, 1), (1, 2), (3, 4), (4, 5))
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues, bonds=bonds))
    entries = build_residue_catalog(tmp_path / "md.tpr").entries
    assert entries[0].dihedrals == ()
    assert entries[1].dihedrals == ()


def test_phi_psi_never_cross_a_fragment_break_within_one_segment(
    monkeypatch, tmp_path
):
    residues = (
        FakeResidue(0, 10, "ALA", ("N", "CA", "C"), start_index=0, segid="A", chain_id="A"),
        FakeResidue(1, 11, "ALA", ("N", "CA", "C"), start_index=3, segid="A", chain_id="A"),
        FakeResidue(2, 12, "ALA", ("N", "CA", "C"), start_index=6, segid="A", chain_id="A"),
        FakeResidue(3, 13, "ALA", ("N", "CA", "C"), start_index=9, segid="A", chain_id="A"),
    )
    fragments = ((0, 1, 2, 3, 4, 5), (6, 7, 8, 9, 10, 11))
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues, fragments=fragments))
    entries = build_residue_catalog(tmp_path / "md.tpr").entries
    assert [item.chain_label for item in entries] == ["A-1", "A-1", "A-2", "A-2"]
    assert [angle.name for angle in entries[0].dihedrals] == ["psi"]
    assert [angle.name for angle in entries[1].dihedrals] == ["phi"]
    assert [angle.name for angle in entries[2].dihedrals] == ["psi"]
    assert [angle.name for angle in entries[3].dihedrals] == ["phi"]


def test_catalog_entries_are_sorted_by_topology_residue_index(monkeypatch, tmp_path):
    residues = (
        FakeResidue(9, 90, "ALA", ("N", "CA", "C"), start_index=3, segid="A"),
        FakeResidue(2, 20, "ALA", ("N", "CA", "C"), start_index=0, segid="A"),
    )
    _install_fake_mdanalysis(monkeypatch, FakeUniverse(residues))
    entries = build_residue_catalog(tmp_path / "md.tpr").entries
    assert [item.residue_index for item in entries] == [2, 9]
    assert [item.key for item in entries] == ["residue:2", "residue:9"]
    assert build_residue_catalog(Path(tmp_path / "md.tpr")) == build_residue_catalog(
        Path(tmp_path / "md.tpr")
    )
