"""Config/execution/report wiring for analysis.rmsd_reference_mode."""
from __future__ import annotations

from pathlib import Path

import pytest

from analysis.pipeline import _figure_reporting_context, configured_rmsd_reference_mode
from analysis.standalone import StandaloneAnalysisError, normalize_rmsd_reference_mode


def test_unset_configuration_uses_the_new_execution_default():
    # Spec §19: an old project re-run TODAY uses first_analyzed_frame; that is
    # an execution default only and never rewrites historical result evidence.
    assert configured_rmsd_reference_mode({}) == "first_analyzed_frame"
    assert configured_rmsd_reference_mode({"analysis": {}}) == "first_analyzed_frame"
    assert configured_rmsd_reference_mode(
        {"analysis": {"rmsd_reference_mode": None}}
    ) == "first_analyzed_frame"


def test_opt_in_first_frame_mode_is_accepted_and_normalized():
    assert configured_rmsd_reference_mode(
        {"analysis": {"rmsd_reference_mode": "first_analyzed_frame"}}
    ) == "first_analyzed_frame"
    assert configured_rmsd_reference_mode(
        {"analysis": {"rmsd_reference_mode": "  FIRST_ANALYZED_FRAME  "}}
    ) == "first_analyzed_frame"
    # An explicit legacy TPR request is still honoured.
    assert configured_rmsd_reference_mode(
        {"analysis": {"rmsd_reference_mode": "TPR"}}
    ) == "tpr"


@pytest.mark.parametrize("value", ["", "tpr_legacy", "first_frame", 3, "auto"])
def test_unknown_modes_are_rejected_not_guessed(value):
    if value == "":
        assert configured_rmsd_reference_mode(
            {"analysis": {"rmsd_reference_mode": value}}
        ) == "first_analyzed_frame"
        return
    with pytest.raises(ValueError, match="rmsd_reference_mode"):
        configured_rmsd_reference_mode({"analysis": {"rmsd_reference_mode": value}})


def test_standalone_mode_normalizer_matches_pipeline_contract():
    assert normalize_rmsd_reference_mode(None) == "first_analyzed_frame"
    assert normalize_rmsd_reference_mode("first_analyzed_frame") == "first_analyzed_frame"
    assert normalize_rmsd_reference_mode("tpr") == "tpr"
    with pytest.raises(StandaloneAnalysisError, match="RMSD 参考模式"):
        normalize_rmsd_reference_mode("guess")


def test_report_context_carries_the_configured_mode():
    context = _figure_reporting_context(
        {"analysis": {"rmsd_reference_mode": "first_analyzed_frame"}},
        {"Protein": 1, "Backbone": 2},
        [],
        topology=Path("topol.tpr"),
        start_ns=50.0,
        end_ns=100.0,
    )
    assert context["rmsd_reference_mode"] == "first_analyzed_frame"
    assert context["time_range"] == {"start_ns": 50.0, "end_ns": 100.0}


def test_report_context_defaults_to_first_frame_without_configuration():
    context = _figure_reporting_context(
        {}, {"Protein": 1, "Backbone": 2}, [],
        topology=Path("topol.tpr"), start_ns=0.0, end_ns=None,
    )
    assert context["rmsd_reference_mode"] == "first_analyzed_frame"


def test_default_config_declares_the_mode_explicitly():
    from workflow.config import default_config_path, load_yaml

    analysis = load_yaml(default_config_path())["analysis"]
    assert analysis["rmsd_reference_mode"] == "first_analyzed_frame"


def test_legacy_results_never_inherit_the_execution_default():
    """Spec §20: historical XVG evidence is judged, never defaulted."""
    from analysis.comparison import rmsd_reference_policy
    from analysis.scientific_report import _resolved_reference_mode

    assert rmsd_reference_policy({}) is None
    assert rmsd_reference_policy({"reference": "未记录"}) is None
    assert _resolved_reference_mode({}, {}) == "legacy_unknown"
    assert _resolved_reference_mode({}, {"reference": "未记录"}) == "legacy_unknown"
