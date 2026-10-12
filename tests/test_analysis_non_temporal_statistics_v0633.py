"""Non-temporal XVG coordinates must not acquire time-series statistics."""

from pathlib import Path

from analysis.scientific_report import analyze_figure, series_statistics


def _projection(path: Path) -> Path:
    path.write_text(
        '@ title "PCA projection"\n'
        '@ xaxis label "PC1 (nm)"\n'
        '@ yaxis label "PC2 (nm)"\n'
        '1.0 2.0\n2.0 4.0\n3.0 3.0\n',
        encoding="utf-8",
    )
    return path


def test_non_temporal_series_statistics_are_descriptive_only():
    stats = series_statistics([1.0, 2.0, 3.0], temporal_semantics="NON_TEMPORAL")

    assert stats["temporal_semantics"] == "NON_TEMPORAL"
    assert stats["n_points"] == 3
    assert "n_frames" not in stats
    for key in ("autocorrelation_frames", "effective_samples", "ci95_low", "ci95_high"):
        assert key not in stats


def test_pca_report_does_not_publish_time_statistics(tmp_path):
    report = analyze_figure({"source": str(_projection(tmp_path / "pc1_pc2.xvg"))})

    assert report["statistical_basis"] == "sampled_conformations"
    stats = report["stats"]
    assert stats["temporal_semantics"] == "NON_TEMPORAL"
    assert stats["n_points"] == 3
    assert "n_frames" not in stats
    for key in ("autocorrelation_frames", "effective_samples", "ci95_low", "ci95_high"):
        assert key not in stats


def test_non_temporal_generic_series_uses_non_temporal_basis(tmp_path):
    path = tmp_path / "feature.xvg"
    path.write_text(
        '@ xaxis label "Residue index"\n'
        '@ yaxis label "Feature"\n'
        '1 0.1\n2 0.3\n3 0.2\n',
        encoding="utf-8",
    )
    report = analyze_figure({"source": str(path), "title": "Feature"})

    assert report["statistical_basis"] == "non_temporal"
    stats = report["stats"]
    assert stats["temporal_semantics"] == "NON_TEMPORAL"
    assert stats["n_points"] == 3
    assert "autocorrelation_frames" not in stats
    assert "有效样本数估计" not in report["analysis"]
