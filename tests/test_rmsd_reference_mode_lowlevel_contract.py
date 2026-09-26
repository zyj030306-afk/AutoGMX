"""Low-level vs user-facing RMSD reference defaults."""
from __future__ import annotations

import inspect


def test_pipeline_injects_the_validated_mode_into_analysis_options():
    import analysis.pipeline as pipeline

    source = inspect.getsource(pipeline)
    assert 'analysis_options["rmsd_reference_mode"] = configured_rmsd_reference_mode(config)' in source


def test_standalone_injects_the_normalised_mode():
    import analysis.standalone as standalone

    source = inspect.getsource(standalone)
    assert 'options["rmsd_reference_mode"] = normalize_rmsd_reference_mode' in source


def test_low_level_runner_keeps_a_documented_tpr_fallback():
    import analysis.standard as standard

    source = inspect.getsource(standard.run_standard_analyses)
    assert 'options.get("rmsd_reference_mode", "tpr")' in source
    assert "Low-level fallback only" in source


def test_user_facing_entry_points_use_first_frame_by_default():
    from analysis.pipeline import configured_rmsd_reference_mode
    from analysis.standalone import normalize_rmsd_reference_mode

    # An old project config without the key re-run today uses the new default.
    assert configured_rmsd_reference_mode({"analysis": {}}) == "first_analyzed_frame"
    assert normalize_rmsd_reference_mode(None) == "first_analyzed_frame"
    # Explicit legacy opt-in is still honoured.
    assert configured_rmsd_reference_mode(
        {"analysis": {"rmsd_reference_mode": "tpr"}}
    ) == "tpr"
    assert normalize_rmsd_reference_mode("tpr") == "tpr"
