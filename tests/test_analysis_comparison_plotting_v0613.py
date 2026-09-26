from __future__ import annotations

import csv
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
import pytest

from analysis.comparison import (
    ComparisonCancelled,
    ComparisonResult,
    MetricSeriesKey,
    NumericSeries,
)
from analysis.comparison_plotting import render_metric_comparison, render_summary_heatmap
from analysis.plotting import publication_style, save_figure_formats


def _result(
    *,
    metric: str = "rmsd",
    target: str = "receptor_backbone",
    comparator: str = "cmp-a",
    status: str = "ok",
    warning: str | None = None,
    reference_y: tuple[float, ...] = (1.0, 2.0, 3.0),
    comparator_y: tuple[float, ...] = (1.5, 2.5, 3.5),
    percentage_change: float | None = 25.0,
) -> ComparisonResult:
    x = (1.0, 2.0, 3.0) if metric == "rmsf" else (0.0, 1.0, 2.0)
    x_unit = "residue" if metric == "rmsf" else "ns"
    valid = status == "ok"
    return ComparisonResult(
        key=MetricSeriesKey(metric, target, unit="nm"),
        reference_dataset_id="ref",
        comparator_dataset_id=comparator,
        reference_mean=2.0 if valid else None,
        reference_sd=1.0 if valid else None,
        reference_median=2.0 if valid else None,
        comparator_mean=2.5 if valid else None,
        comparator_sd=1.0 if valid else None,
        comparator_median=2.5 if valid else None,
        difference=0.5 if valid else None,
        percentage_change=percentage_change if valid else None,
        ci95_reference=(1.0, 3.0) if valid else None,
        ci95_comparator=(1.5, 3.5) if valid else None,
        status=status,
        warning=warning,
        metadata={"sampling": {"status": "ok"}},
        reference_series=NumericSeries(x, reference_y, x_unit, "nm") if valid else None,
        comparator_series=NumericSeries(x, comparator_y, x_unit, "nm") if valid else None,
        aligned_time_ns=x if valid else None,
        difference_series=(0.5, 0.5, 0.5) if valid else None,
    )


def test_public_style_is_scoped_and_save_wrapper_writes_all_formats(tmp_path: Path) -> None:
    before = mpl.rcParams["axes.linewidth"]
    with publication_style():
        assert mpl.rcParams["axes.linewidth"] == 0.8
    assert mpl.rcParams["axes.linewidth"] == before

    fig, ax = plt.subplots()
    ax.plot([0, 1], [0, 1])
    outputs = save_figure_formats(fig, tmp_path / "figure")
    plt.close(fig)

    assert {path.suffix for path in outputs} == {".svg", ".pdf", ".png", ".tiff"}
    assert all(path.is_file() and path.stat().st_size > 0 for path in outputs)


def test_save_wrapper_records_tiff_lzw_failure_and_keeps_other_formats(tmp_path: Path) -> None:
    warning_messages: list[str] = []

    class FigureStub:
        def savefig(self, path: Path, **options) -> None:
            if path.suffix == ".tiff":
                raise OSError("LZW encoder unavailable")
            path.write_bytes(b"figure")

    with pytest.warns(RuntimeWarning, match="TIFF LZW"):
        outputs = save_figure_formats(
            FigureStub(), tmp_path / "figure", warning_messages=warning_messages
        )

    assert {path.suffix for path in outputs} == {".png", ".svg", ".pdf"}
    assert warning_messages and "LZW encoder unavailable" in warning_messages[0]
    assert not (tmp_path / "figure.tiff").exists()


def test_save_wrapper_uses_temporary_files_and_atomically_replaces_existing_outputs(
    tmp_path: Path,
) -> None:
    saved_to: list[Path] = []

    class FigureStub:
        def savefig(self, path: Path, **options) -> None:
            saved_to.append(Path(path))
            Path(path).write_bytes(b"fresh")

    for suffix in (".png", ".svg", ".pdf", ".tiff"):
        (tmp_path / f"figure{suffix}").write_bytes(b"stale")

    outputs = save_figure_formats(FigureStub(), tmp_path / "figure")

    assert all(path.name.startswith(".figure.") and ".tmp." in path.name for path in saved_to)
    assert all(path.read_bytes() == b"fresh" for path in outputs)


def test_existing_final_plot_symlink_is_replaced_without_touching_external_sentinel(
    tmp_path: Path,
) -> None:
    import analysis.comparison_plotting as plotting

    root = tmp_path / "comparison"
    result = _result()
    directory = (
        root
        / plotting._component(result.key.metric, "metric")
        / plotting._component(result.key.target, "target")
        / plotting._component(result.comparator_dataset_id, "item")
    )
    directory.mkdir(parents=True)
    sentinel = tmp_path / "outside-sentinel.txt"
    sentinel.write_text("do not overwrite", encoding="utf-8")
    final_png = directory / "overlay.png"
    try:
        final_png.symlink_to(sentinel)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available; normal atomic replace is covered separately")

    manifest = render_metric_comparison(result, root)

    assert sentinel.read_text(encoding="utf-8") == "do not overwrite"
    assert final_png in manifest["overlay"]
    assert final_png.is_file() and not final_png.is_symlink()


def test_time_series_renders_three_plot_families_with_reference_primary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import analysis.comparison_plotting as plotting

    captured: dict[str, object] = {}

    def inspect_and_save(fig, output_base, **kwargs):
        if output_base.name == "overlay":
            axes = fig.axes[0]
            captured["labels"] = [line.get_label() for line in axes.lines]
            captured["widths"] = [line.get_linewidth() for line in axes.lines]
            captured["styles"] = [line.get_linestyle() for line in axes.lines]
            captured["axes_count"] = len(fig.axes)
        return save_figure_formats(fig, output_base, **kwargs)

    monkeypatch.setattr(plotting, "save_figure_formats", inspect_and_save)
    manifest = render_metric_comparison(_result(), tmp_path / "comparison")

    assert set(manifest) == {"overlay", "difference", "distribution"}
    assert captured["labels"][0].startswith("Reference")
    assert captured["widths"][0] > captured["widths"][1]
    assert captured["styles"] == ["-", "--"]
    assert captured["axes_count"] == 1
    assert len(manifest["overlay"]) == 6  # four legacy outputs plus pairwise PNG/SVG
    for outputs in manifest.values():
        assert {path.suffix for path in outputs} == {".svg", ".pdf", ".png", ".tiff"}


def test_rmsf_renders_overlay_difference_heatmap_and_sorted_top_changed_csv(
    tmp_path: Path,
) -> None:
    result = _result(
        metric="rmsf",
        reference_y=(1.0, 2.0, 3.0),
        comparator_y=(1.1, 4.0, 2.5),
    )
    result = ComparisonResult(
        **{
            **result.__dict__,
            "difference_series": (0.1, 2.0, -0.5),
        }
    )

    manifest = render_metric_comparison(result, tmp_path / "comparison")

    assert set(manifest) == {"overlay", "difference", "heatmap", "top_changed_csv"}
    csv_path = manifest["top_changed_csv"][0]
    rows = list(csv.DictReader(csv_path.read_text(encoding="utf-8").splitlines()))
    assert [float(row["difference"]) for row in rows] == [2.0, -0.5, 0.1]
    assert [float(row["residue_or_atom"]) for row in rows] == [2.0, 3.0, 1.0]


def test_rmsf_comparators_get_distinct_top_changed_csv_files(tmp_path: Path) -> None:
    root = tmp_path / "comparison"
    first = render_metric_comparison(_result(metric="rmsf", comparator="cmp-a"), root)
    second = render_metric_comparison(_result(metric="rmsf", comparator="cmp-b"), root)

    first_csv = first["top_changed_csv"][0]
    second_csv = second["top_changed_csv"][0]
    assert first_csv.name == second_csv.name == "top_changed.csv"
    assert first_csv != second_csv
    assert first_csv.is_relative_to(root)
    assert second_csv.is_relative_to(root)


def test_component_hashes_prevent_metric_target_and_comparator_sanitization_collisions(
    tmp_path: Path,
) -> None:
    import analysis.comparison_plotting as plotting

    assert plotting._component("rms/d", "metric") != plotting._component("rms_d", "metric")
    assert plotting._component("A B", "target") != plotting._component("A_B", "target")
    assert plotting._component("cmp/a", "item") != plotting._component("cmp_a", "item")

    root = tmp_path / "comparison"
    results = [
        _result(metric="rms/d", target="A B", comparator="cmp/a"),
        _result(metric="rms_d", target="A_B", comparator="cmp_a"),
        _result(metric="rmsd", target="target", comparator="cmp/a"),
        _result(metric="rmsd", target="target", comparator="cmp_a"),
    ]
    manifests = [render_metric_comparison(result, root) for result in results]
    overlays = [manifest["overlay"][0] for manifest in manifests]

    assert len(set(overlays)) == len(overlays)
    assert all(path.is_file() for path in overlays)
    assert all("--" in component for path in overlays for component in path.relative_to(root).parts[:-1])


@pytest.mark.parametrize(
    ("xlabel", "source_x", "expected_x"),
    [
        ("Time (ps)", (0.0, 1000.0, 2000.0), (0.0, 1.0, 2.0)),
        ("Time (ns)", (0.0, 1.0, 2.0), (0.0, 1.0, 2.0)),
    ],
)
def test_complete_xvg_time_labels_render_ns_overlay_coordinates_and_xlabel(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    xlabel: str,
    source_x: tuple[float, ...],
    expected_x: tuple[float, ...],
) -> None:
    import analysis.comparison_plotting as plotting

    captured: dict[str, object] = {}

    def inspect_and_save(fig, output_base, **kwargs):
        if output_base.name == "overlay":
            axis = fig.axes[0]
            captured["xlabel"] = axis.get_xlabel()
            captured["reference_x"] = tuple(axis.lines[0].get_xdata())
            captured["comparator_x"] = tuple(axis.lines[1].get_xdata())
        return save_figure_formats(fig, output_base, **kwargs)

    monkeypatch.setattr(plotting, "save_figure_formats", inspect_and_save)
    original = _result()
    result = ComparisonResult(
        **{
            **original.__dict__,
            "reference_series": NumericSeries(source_x, original.reference_series.y, xlabel, "nm"),
            "comparator_series": NumericSeries(source_x, original.comparator_series.y, xlabel, "nm"),
        }
    )

    render_metric_comparison(result, tmp_path / "comparison")

    assert captured["xlabel"] == "Time (ns)"
    assert captured["reference_x"] == expected_x
    assert captured["comparator_x"] == expected_x


@pytest.mark.parametrize(
    "status",
    ["incompatible", "invalid", "missing_reference", "missing_comparator", "unavailable"],
)
def test_non_comparable_rmsf_never_renders_pseudo_curves(tmp_path: Path, status: str) -> None:
    root = tmp_path / "comparison"
    assert render_metric_comparison(_result(metric="rmsf", status=status), root) == {}
    assert not root.exists()


def test_summary_heatmap_uses_percentage_change_and_masks_non_comparable_cells(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import analysis.comparison_plotting as plotting

    captured: dict[str, object] = {}

    def inspect_and_save(fig, output_base, **kwargs):
        image = fig.axes[0].images[0]
        captured["array"] = image.get_array()
        captured["annotations"] = [text.get_text() for text in fig.axes[0].texts]
        return save_figure_formats(fig, output_base, **kwargs)

    monkeypatch.setattr(plotting, "save_figure_formats", inspect_and_save)
    missing = _result(comparator="cmp-b", status="unavailable", warning="metric missing")
    manifest = render_summary_heatmap(
        [_result(percentage_change=25.0), missing], tmp_path / "comparison"
    )

    assert set(manifest) == {"summary_heatmap"}
    values = np.ma.asarray(captured["array"])
    assert values.compressed().tolist() == [25.0]
    assert values.mask.tolist() == [[False], [True]]
    assert any("unavailable" in value for value in captured["annotations"])


def test_unsafe_target_is_sanitized_and_every_output_stays_in_metric_target_tree(
    tmp_path: Path,
) -> None:
    root = (tmp_path / "comparison").resolve()
    manifest = render_metric_comparison(_result(target="../../outside/<bad>"), root)

    paths = [path.resolve() for outputs in manifest.values() for path in outputs]
    assert paths
    assert all(path.is_relative_to(root) for path in paths)
    assert all(".." not in path.relative_to(root).parts for path in paths)
    assert not (tmp_path / "outside").exists()


def test_cancellation_is_checked_before_metric_and_each_format_save(tmp_path: Path) -> None:
    calls = 0

    def cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls == 3

    with pytest.raises(ComparisonCancelled):
        render_metric_comparison(_result(), tmp_path / "comparison", cancelled=cancelled)
    assert calls == 3
