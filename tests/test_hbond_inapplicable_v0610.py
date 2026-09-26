from analysis.standard import _hbond_not_applicable


def test_hbond_classifier_handles_gromacs_no_donor_acceptor_diagnostic():
    error = "Selection Ligand_L01 has no donors AND has no acceptors! Nothing to be done."
    assert _hbond_not_applicable(error)


def test_hbond_classifier_does_not_hide_single_missing_chemistry_side():
    assert not _hbond_not_applicable("Selection has no donors but has acceptors")
