"""Reference-policy awareness for multi-system RMSD comparison."""
from __future__ import annotations

from pathlib import Path

import pytest

from analysis.comparison import rmsd_reference_policy


def test_policy_reads_explicit_parameters_first():
    assert rmsd_reference_policy(
        {"parameters": {"reference_mode": "first_analyzed_frame"}}
    ) == "first_analyzed_frame"
    assert rmsd_reference_policy({"parameters": {"reference_mode": "TPR"}}) == "tpr"


def test_policy_falls_back_to_recorded_reference_text():
    assert rmsd_reference_policy(
        {"reference": "effective trajectory frame[0]; dataset-local"}
    ) == "first_analyzed_frame"
    assert rmsd_reference_policy(
        {"reference": "reference coordinates embedded in the input TPR"}
    ) == "tpr"


@pytest.mark.parametrize("provenance", [
    {},
    {"reference": "未记录"},
    {"reference": {"definition": "旧版元数据未记录"}},
    {"parameters": {"reference_mode": "legacy_unknown"}},
])
def test_unrecorded_policy_is_not_guessed(provenance):
    assert rmsd_reference_policy(provenance) is None


def _source(*, reference: object):
    from analysis.comparison import MetricSeriesKey, NumericSeries, SeriesSource

    series = NumericSeries(
        x=(0.0, 1.0), y=(0.0, 0.1), x_unit="Time (ps)", y_unit="RMSD (nm)",
    )
    key = MetricSeriesKey(
        metric="rmsd", target="receptor_backbone", output_kind=None, unit="nm",
    )
    provenance = {
        "metric": "least-squares-fitted root-mean-square displacement",
        "unit": "nm",
        "selection": {"object_a": "Backbone", "object_b": "Backbone",
                      "measure": "Backbone", "fit": "Backbone"},
        "fit": {"group": "Backbone"},
        "reference": reference,
        "object_a": {"group": "Backbone"},
        "object_b": {"group": "Backbone"},
    }
    return SeriesSource(key=key, path=Path("rmsd.xvg"), provenance=provenance,
                        series=series)


def _compatibility(left, right):
    from analysis.comparison import _compatibility
    return _compatibility(left, right)


def test_mixed_reference_policies_are_blocked():
    left = _source(reference="effective trajectory frame[0]; dataset-local")
    right = _source(reference="reference coordinates embedded in the input TPR")
    warning, error = _compatibility(left, right)
    assert error is not None and "RMSD_REFERENCE_POLICY_MISMATCH" in error


def test_matching_first_frame_policies_warn_dataset_local():
    reference = "effective trajectory frame[0]; dataset-local"
    warning, error = _compatibility(_source(reference=reference), _source(reference=reference))
    assert error is None
    assert warning and "dataset-local" in warning


def test_unrecorded_policy_is_descriptive_only():
    warning, error = _compatibility(_source(reference="未记录"), _source(reference="未记录"))
    assert error is None
    assert warning and "no quantitative aggregate" in warning


def test_matching_tpr_policies_compare_without_reference_warning():
    reference = "reference coordinates embedded in the input TPR"
    warning, error = _compatibility(_source(reference=reference), _source(reference=reference))
    assert error is None
    assert "dataset-local" not in (warning or "")


def _tpr_source(*, tpr_sha256, fit="Backbone", measure="Backbone"):
    source = _source(reference="reference coordinates embedded in the input TPR")
    provenance = dict(source.provenance)
    provenance["parameters"] = {
        "reference_mode": "tpr",
        "reference_scope": "shared_topology",
        "weighting": "gromacs-default",
        "tpr_sha256": tpr_sha256,
        "fit_selection_name": fit,
        "measurement_selection_name": measure,
    }
    from analysis.comparison import MetricSeriesKey, SeriesSource
    return SeriesSource(
        key=MetricSeriesKey(metric="rmsd", target="receptor_backbone",
                            output_kind=None, unit="nm"),
        path=Path("rmsd.xvg"), provenance=provenance, series=source.series,
    )


def test_same_tpr_identity_allows_common_reference():
    digest = "a" * 64
    warning, error = _compatibility(_tpr_source(tpr_sha256=digest),
                                    _tpr_source(tpr_sha256=digest))
    assert error is None
    assert "MISMATCH" not in (warning or "")
    assert "unknown" not in (warning or "")


def test_different_tpr_identity_blocks_common_reference_claim():
    warning, error = _compatibility(_tpr_source(tpr_sha256="a" * 64),
                                    _tpr_source(tpr_sha256="b" * 64))
    assert error is None
    assert "TPR_REFERENCE_IDENTITY_MISMATCH" in warning


def test_unknown_tpr_identity_is_descriptive_only():
    """Spec §27: tpr without a hash is never treated as a shared reference."""
    source = _source(reference="reference coordinates embedded in the input TPR")
    provenance = dict(source.provenance)
    provenance["parameters"] = {"reference_mode": "tpr"}
    from analysis.comparison import MetricSeriesKey, SeriesSource
    unknown = SeriesSource(
        key=MetricSeriesKey(metric="rmsd", target="receptor_backbone",
                            output_kind=None, unit="nm"),
        path=Path("rmsd.xvg"), provenance=provenance, series=source.series,
    )
    warning, error = _compatibility(unknown, _tpr_source(tpr_sha256="a" * 64))
    assert error is None
    assert "tpr_reference_identity_unknown" in warning
