"""State-aware P450/heme donor/acceptor regressions."""

from analysis.residue_interactions import (
    ResiduePair,
    _chemistry_metadata,
    _pair_hydrogen_bond_status,
    _type_selected_chemistry,
)
from analysis.residue_selection import ResidueCatalogEntry


def _entry(key: str, resname: str, names: tuple[str, ...]) -> ResidueCatalogEntry:
    indices = tuple(range(len(names)))
    return ResidueCatalogEntry(
        key=key,
        chain_label="A",
        segid="A",
        chain_id="A",
        resid=1,
        insertion_code="",
        resname=resname,
        residue_index=0,
        atom_indices=indices,
        heavy_atom_indices=tuple(
            index for index, name in zip(indices, names) if not name.startswith("H")
        ),
        atom_names=names,
        atom_masses=tuple(12.0 if not name.startswith("H") else 1.0 for name in names),
        dihedrals=(),
    )


def test_standard_histidine_without_topology_state_is_ambiguous() -> None:
    entry = _entry("residue:0", "HIS", ("ND1", "NE2"))
    chemistry = _type_selected_chemistry(
        (entry,),
        ((), ()),
        (False, False),
        ("N", "N"),
        ("ND1", "NE2"),
    )[entry.key]
    assert chemistry.ambiguous is True
    assert chemistry.acceptors == ()
    assert chemistry.donors == ()


def test_hie_uses_epsilon_state_and_does_not_make_ne2_an_acceptor() -> None:
    entry = _entry("residue:0", "HIE", ("ND1", "NE2", "HE2"))
    chemistry = _type_selected_chemistry(
        (entry,),
        ((), (2,), (1,)),
        (False, False, True),
        ("N", "N", "H"),
        ("ND1", "NE2", "HE2"),
    )[entry.key]
    assert chemistry.ambiguous is False
    assert chemistry.state == "epsilon_protonated"
    assert chemistry.donors == ((1, (2,)),)
    assert chemistry.acceptors == (0,)


def test_ash_only_accepts_on_the_unprotonated_carboxylate_oxygen() -> None:
    entry = _entry("residue:0", "ASH", ("OD1", "OD2", "HD2"))
    chemistry = _type_selected_chemistry(
        (entry,),
        ((), (2,), (1,)),
        (False, False, True),
        ("O", "O", "H"),
        ("OD1", "OD2", "HD2"),
    )[entry.key]
    assert chemistry.state == "protonated_aspartate"
    assert chemistry.donors == ((1, (2,)),)
    assert chemistry.acceptors == (0,)


def test_fe_bound_cysteine_is_coordination_evidence_not_hbond_site() -> None:
    entry = _entry("residue:0", "CYS", ("SG",))
    chemistry = _type_selected_chemistry(
        (entry,),
        ((1,), (0,)),
        (False, False),
        ("S", "FE"),
        ("SG", "FE"),
    )[entry.key]
    assert chemistry.state == "metal_coordinated_thiolate"
    assert chemistry.acceptors == ()
    assert chemistry.metal_coordination_atoms == (1,)
    assert chemistry.metal_ligand_atoms == (0,)
    records, evidence = _chemistry_metadata((entry,), {entry.key: chemistry}, ("SG", "FE"))
    assert records[0]["metal_coordination_atoms"]
    assert evidence[0]["relation"] == "metal_coordination"
    assert evidence[0]["counts_as_hydrogen_bond"] is False


def test_ambiguous_chemistry_wins_over_missing_hydrogen_status() -> None:
    first = _entry("residue:0", "HIS", ("ND1", "NE2"))
    second = _entry("residue:1", "ALA", ("CA",))
    # Give the second residue a distinct stable key/index for the pair helper.
    second = ResidueCatalogEntry(
        **{**second.__dict__, "residue_index": 1, "key": "residue:1"}
    )
    pair = ResiduePair("residue:0__residue:1", first, second)
    chemistry = _type_selected_chemistry(
        (first, second),
        ((), (), ()),
        (False, False, False),
        ("N", "N", "C"),
        ("ND1", "NE2", "CA"),
    )
    assert _pair_hydrogen_bond_status(
        pair, chemistry, ((), (), ()), (False, False, False), True
    ) == "ambiguous"
