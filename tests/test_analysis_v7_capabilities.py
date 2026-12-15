"""GROMACS help-signature compatibility tests."""

from analysis.capabilities import (
    gyrate_backend_from_capabilities,
    hbond_backend_from_capabilities,
    hbond_geometry_from_help,
    parse_boolean_option_capabilities,
)


def test_boolean_parser_accepts_realistic_no_bracket_help() -> None:
    help_text = """
    -[no]fit (yes)       Fit to reference structure
    -[no]mwa (no)        Mass-weighted analysis
    -[no]pbc (yes)       Use periodic boundary conditions
    -[no]rmpbc (yes)     Remove periodicity
    """
    parsed = parse_boolean_option_capabilities(help_text)
    assert parsed["fit"]["positive_flag"] == "-fit"
    assert parsed["fit"]["negative_flag"] == "-nofit"
    assert parsed["fit"]["default"] is True
    assert parsed["mwa"]["default"] is False
    assert all(item["toggle_supported"] for item in parsed.values())


def test_boolean_parser_does_not_infer_unsupported_toggle() -> None:
    parsed = parse_boolean_option_capabilities("-fit yes\n")
    assert parsed["fit"]["toggle_supported"] is False


def test_gyrate_modern_requires_selection_signature() -> None:
    modern = gyrate_backend_from_capabilities(
        gromacs_version="2024.3",
        gyrate_help_ok=True,
        gyrate_help="-s topol.tpr -f traj.xtc -sel selection -o gyrate.xvg",
    )
    legacy = gyrate_backend_from_capabilities(
        gromacs_version="2024.3",
        gyrate_help_ok=True,
        gyrate_help="-s topol.tpr -f traj.xtc -n index.ndx -o gyrate.xvg",
    )
    assert modern == "modern"
    assert legacy == "legacy-gyrate"


def test_modern_hbond_geometry_is_parsed_from_backend_help() -> None:
    help_text = """
    -cutoff <real> (0.35) Neighbor-search cutoff
    -hbr <real> (0.35) Donor-acceptor distance cutoff
    -hba <real> (30) A-D-H cutoff angle
    -de <string> (N O) Donor elements
    -ae <string> (N O) Acceptor elements
    -[no]m (no) Merge donor/acceptor pairs
    """
    geometry = hbond_geometry_from_help(
        backend="modern-selection", modern_help=help_text,
    )
    assert geometry["resolved"] is True
    assert geometry["distance_cutoff_nm"] == 0.35
    assert geometry["neighbor_search_cutoff_nm"] == 0.35
    assert geometry["angle_cutoff_degrees"] == 30
    assert geometry["angle_convention"] == "A-D-H"
    assert geometry["donor_elements"] == ["N", "O"]
    assert geometry["acceptor_elements"] == ["N", "O"]
    assert geometry["merge_duplicate_donor_acceptor_pairs"] is False


def test_hbond_backend_requires_selection_typed_help_not_short_flag_names() -> None:
    legacy_help = """
    -r <real> (0.35) Cutoff radius
    -t <time> (0) First frame time
    """
    modern_help = """
    -r <selection> Reference selection
    -t <selection> Target selection
    """
    assert hbond_backend_from_capabilities(
        gromacs_version="2026.2", hbond_help=legacy_help, hbond_help_ok=True,
    ) == "legacy-gmx-hbond"
    assert hbond_backend_from_capabilities(
        gromacs_version="2026.2", hbond_help=modern_help, hbond_help_ok=True,
    ) == "modern-selection"


def test_legacy_hbond_geometry_and_topology_rules_are_separate() -> None:
    help_text = """
    -r <real> (0.35) Cutoff radius (X - Acceptor)
    -a <real> (30) Cutoff angle (degrees, Acceptor - Donor - Hydrogen)
    -[no]da (yes) Use distance Donor-Acceptor
    -[no]nitacc (yes) Regard nitrogen atoms as acceptors
    -[no]merge (yes) Merge bonds sharing donor and acceptor
    """
    geometry = hbond_geometry_from_help(
        backend="legacy-gmx-hbond", modern_help=help_text,
    )
    assert geometry["resolved"] is True
    assert geometry["distance_cutoff_nm"] == 0.35
    assert geometry["angle_cutoff_degrees"] == 30
    assert geometry["angle_convention"] == "A-D-H"
    assert geometry["distance_definition"] == "donor-acceptor"
    assert geometry["nitrogen_acceptors"] is True
    assert geometry["merge_duplicate_donor_acceptor_pairs"] is True
    assert geometry["donor_rule"] == "topology-bonded-hydrogen donor recognition"


def test_missing_hbond_help_semantics_are_unresolved() -> None:
    geometry = hbond_geometry_from_help(
        backend="modern-selection",
        modern_help="-r <selection> -t <selection>",
    )
    assert geometry["resolved"] is False


def test_hbond_help_prefers_typed_defaults_and_reads_wrapped_angle():
    help_text = """
-hbr Sets the cutoff that is used when calculating hydrogen bond distances.
-hba Sets the cutoff that is used when calculating hydrogen bond angles.
-de Specifies the atomic elements (see below).
 -[no]m                     (no)
 -cutoff <real>             (0.38)
 -hbr    <real>             (0.34)
 -hba    <real>             (28)
           A-D-H hydrogen bond cutoff angle (degrees). Must be > 0.
 -de     <string>           (N O)
 -ae     <string>           (O)
"""
    geometry = hbond_geometry_from_help(backend="modern-selection", modern_help=help_text)
    assert geometry["resolved"] is True
    assert geometry["distance_cutoff_nm"] == 0.34
    assert geometry["angle_cutoff_degrees"] == 28
    assert geometry["angle_convention"] == "A-D-H"
    assert geometry["donor_elements"] == ["N", "O"]
    assert geometry["acceptor_elements"] == ["O"]
    incomplete = help_text.replace("A-D-H", "")
    assert not hbond_geometry_from_help(backend="modern-selection", modern_help=incomplete)["resolved"]
