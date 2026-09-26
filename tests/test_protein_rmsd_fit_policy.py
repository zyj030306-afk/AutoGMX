"""Protein RMSD fit/measure policy stays explicit (spec §30–§34)."""
from __future__ import annotations

import inspect
import re

import analysis.standard as standard


def test_backbone_rmsd_fits_and_measures_backbone():
    source = inspect.getsource(standard.run_standard_analyses)
    assert '("receptor_backbone", "Backbone", "Backbone")' in source
    assert '("complex", "Backbone", "Complex")' in source


def test_calpha_metrics_are_named_so_they_cannot_be_confused():
    """Spec §33: the two C-alpha definitions must not share one name."""
    source = inspect.getsource(standard.run_standard_analyses)
    assert '("protein_calpha_self_aligned", "C-alpha", "C-alpha")' in source
    assert '("protein_calpha_backbone_aligned", "Backbone", "C-alpha")' in source
    # The ambiguous bare name is gone.
    assert '("protein_calpha", "C-alpha", "C-alpha")' not in source


def test_legacy_calpha_definition_is_preserved_not_silently_changed():
    """Spec §32: self-fit C-alpha remains available under an explicit name."""
    source = inspect.getsource(standard.run_standard_analyses)
    assert "Historical behaviour" in source


def test_caption_distinguishes_the_two_calpha_definitions():
    import analysis.scientific_report as report

    source = inspect.getsource(report._contextual_title)
    assert "backbone-aligned" in source
    assert "self-aligned" in source
    # And the fit/measure details differ between the two definitions.
    details = inspect.getsource(report)
    assert '"fit": "Backbone", "measured": "C-alpha"' in details
    assert '"fit": "C-alpha", "measured": "C-alpha"' in details


def test_fit_and_measure_atom_counts_are_recorded():
    source = inspect.getsource(standard.run_standard_analyses)
    assert "fit_selection_atom_count" in source
    assert "measurement_selection_atom_count" in source
    assert "_index_group_sizes" in source


def test_index_group_sizes_helper_handles_missing_groups(tmp_path):
    index = tmp_path / "index.ndx"
    index.write_text("[ Backbone ]\n1 2 3\n[ C-alpha ]\n2\n", encoding="utf-8")
    assert standard._index_group_sizes(index, "Backbone", "C-alpha") == (3, 1)
    # Unknown group and unreadable file degrade to None instead of raising.
    assert standard._index_group_sizes(index, "Backbone", "Nope") == (3, None)
    assert standard._index_group_sizes(tmp_path / "missing.ndx", "Backbone") == (None,)


def test_other_metrics_still_use_the_tpr_reference():
    """Non-RMSD tools retain TPR topology while using capability dispatch."""
    source = inspect.getsource(standard.run_standard_analyses)
    for tool in ("sasa", "hbond", "covar", "mindist"):
        assert f'gmx, "{tool}"' in source, tool
    assert 'gyrate_command = str(features.get("gyrate_command") or "gyrate")' in source
    assert '"-s", str(tpr)' in source
    # V9 mdmat consumes the geometry trajectory and its matching PBC-neutral
    # first-frame structure, not the aligned reference.
    assert 'gmx, "mdmat", "-s", str(geometry_reference)' in source
