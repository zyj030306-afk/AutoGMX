"""Task 12: presentation colors never alter trusted numerical results."""

from dataclasses import replace
from pathlib import Path
import hashlib
import json

import pytest

import analysis.comparison as comparison
import analysis.comparison_plotting as plotting
from analysis.comparison import ComparisonEngine, ComparisonRequest, NumericSeries
from test_analysis_comparison_plotting_v0613 import _result
from test_analysis_comparison_v0613 import _metric_dataset, _request, _rmsd_spec


def request(tmp_path, colors=(("WT", "#123456"), ("M1", "#abcdef"))):
    return ComparisonRequest("WT", ("M1",), ("rmsd",), tmp_path, system_colors=colors)


def result():
    return replace(
        _result(), reference_dataset_id="WT", comparator_dataset_id="M1",
        reference_series=NumericSeries((0., 20., 40., 60., 80., 100.), (0., 1., 2., 3., 4., 5.), "ns", "nm"),
        comparator_series=NumericSeries((20., 35., 65., 80.), (5., 6., 7., 8.), "ns", "nm"),
        metadata={"plot_style": {"system_colors": {"WT": "#123456", "M1": "#ABCDEF"}},
                  "provenance": {"reference": {"result_key": "ref-key", "run_id": "ref-run"},
                                 "comparator": {"result_key": "cmp-key", "run_id": "cmp-run"}}},
    )


def test_request_color_lookup_and_uppercase_serialization_only(tmp_path):
    req = request(tmp_path)
    req.validate()
    assert req.color_for("WT") == "#123456"
    assert req.color_for("M1") == "#abcdef"
    assert req.color_for("missing") is None
    assert ComparisonEngine(req, {})._request_payload()["system_colors"] == [["WT", "#123456"], ["M1", "#ABCDEF"]]
    assert req.system_colors[1][1] == "#abcdef"


@pytest.mark.parametrize("colors", [
    (("WT", "red"),), (("WT", "#12345"),), (("WT", "#GG0000"),),
    (("WT", ""),), (("WT", " #123456"),), (("WT", "#123456\n"),),
    (("WT", "#123456"), ("WT", "#654321")), (("outside", "#123456"),),
    (("WT", None),), (("WT",),),
])
def test_invalid_explicit_colors_rejected(tmp_path, colors):
    with pytest.raises(ValueError, match="color"):
        request(tmp_path, colors).validate()


def test_native_common_range_colors_and_line_styles(tmp_path, monkeypatch):
    captured = []
    def inspect(fig, base, **kwargs):
        if base.name == "overlay" or base.name.endswith("_overlay"):
            assert len(fig.axes) == 1
            ax = fig.axes[0]
            assert len(ax.lines) == 2
            ref, cmp = ax.lines
            assert tuple(ref.get_xdata()) == (20., 40., 60., 80.)
            assert tuple(ref.get_ydata()) == (1., 2., 3., 4.)
            assert tuple(cmp.get_xdata()) == (20., 35., 65., 80.)
            assert (ref.get_color(), cmp.get_color()) == ("#123456", "#ABCDEF")
            assert (ref.get_linestyle(), cmp.get_linestyle()) == ("-", "--")
            assert "WT" in ref.get_label() and "M1" in cmp.get_label()
            captured.append(base)
        return []
    monkeypatch.setattr(plotting, "save_figure_formats", inspect)
    plotting.render_metric_comparison(result(), tmp_path)
    assert captured


@pytest.mark.parametrize("start", [100., 120.])
@pytest.mark.parametrize("status", ["ok", "incompatible"])
def test_no_common_range_is_explicit_and_never_draws_overlay(tmp_path, start, status):
    row = replace(result(), status=status, comparator_series=NumericSeries((start, start + 20), (1., 2.), "ns", "nm"))
    manifest = plotting.rerender_pairwise_plots([row], tmp_path, {})
    entry, = manifest["plots"].values()
    assert entry["plot_style"]["reason"] == "NO_COMMON_PLOT_RANGE"
    assert entry["overlay"] == []
    assert not list(tmp_path.rglob("*overlay.png"))


def test_pairwise_manifest_hashes_and_rerender_never_compute(tmp_path, monkeypatch):
    row = result()
    def forbidden(*args, **kwargs):
        pytest.fail("color rerender must not run comparison or source discovery")
    for name in ("compare_series", "compare_rmsf", "discover_metric_sources"):
        monkeypatch.setattr(comparison, name, forbidden)
    monkeypatch.setattr(ComparisonEngine, "compare_all", forbidden)
    manifest = plotting.rerender_pairwise_plots([row], tmp_path, {"WT": "#654321", "M1": "#abcdef"})
    entry, = manifest["plots"].values()
    style = entry["plot_style"]
    assert style["system_colors"] == {"WT": "#654321", "M1": "#ABCDEF"}
    assert style["line_styles"] == {"reference": "-", "comparator": "--"}
    assert style["common_range"] == [20., 80.]
    assert style["source_result_keys"] == {"reference": "ref-key", "comparator": "cmp-key"}
    assert style["source_run_ids"] == {"reference": "ref-run", "comparator": "cmp-run"}
    expected = tmp_path / "plots" / (plotting._component("WT", "reference") + "_vs_" + plotting._component("M1", "comparator"))
    pairwise = [p for p in entry["overlay"] if p.parent == expected]
    assert {p.suffix for p in pairwise} >= {".png", ".svg"}
    assert all(p.stem == plotting._component("rmsd", "metric") + "__" + plotting._component(row.key.target, "target") + "__" + plotting._component("default", "output") + "_overlay" for p in pairwise)
    for path in entry["overlay"]:
        assert style["output_hashes"][path.relative_to(tmp_path).as_posix()] == hashlib.sha256(path.read_bytes()).hexdigest()
    stored = json.loads((tmp_path / "plot_manifest.json").read_text(encoding="utf-8"))
    assert next(iter(stored["plots"].values()))["plot_style"] == style
    assert row.metadata["plot_style"]["system_colors"]["WT"] == "#123456"
    assert not list(tmp_path.rglob("difference.*"))


def test_rerender_rollback_restores_images_and_manifest_on_cancel(tmp_path, monkeypatch):
    row = result()
    plotting.rerender_pairwise_plots([row], tmp_path, {})
    manifest_path = tmp_path / "plot_manifest.json"
    before_manifest, before_images = manifest_path.read_bytes(), {
        p: p.read_bytes() for p in tmp_path.rglob("*_overlay.png")
    }
    real_save = plotting._save
    def cancel_after_save(*args, **kwargs):
        outputs = real_save(*args, **kwargs)
        raise comparison.ComparisonCancelled("injected after staging")
    monkeypatch.setattr(plotting, "_save", cancel_after_save)
    with pytest.raises(comparison.ComparisonCancelled):
        plotting.rerender_pairwise_plots([row], tmp_path, {"WT": "#654321", "M1": "#abcdef"})
    assert manifest_path.read_bytes() == before_manifest
    assert {p: p.read_bytes() for p in before_images} == before_images


@pytest.mark.parametrize("failure", ["before_manifest_cancel", "before_manifest_error", "commit_error", "partial_stage"])
def test_rerender_transaction_restores_all_formats(tmp_path, monkeypatch, failure):
    generation = b"old colors"
    def small_save(fig, base, **kwargs):
        paths = [base.with_suffix(ext) for ext in (".png", ".svg", ".pdf", ".tiff")]
        for path in paths:
            path.write_bytes(generation)
        return paths
    monkeypatch.setattr(plotting, "save_figure_formats", small_save)
    plotting.rerender_pairwise_plots([result()], tmp_path, {})
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert len(before) == 7  # all four legacy formats, pairwise PNG/SVG, manifest
    generation = b"new colors"
    for name in ("compare_series", "compare_rmsf", "discover_metric_sources"):
        monkeypatch.setattr(comparison, name, lambda *a, **k: pytest.fail("must not compute"))
    if failure.startswith("before_manifest"):
        def fail_manifest(*a, **k):
            if failure.endswith("cancel"):
                raise comparison.ComparisonCancelled("injected before manifest")
            raise OSError("injected before manifest")
        monkeypatch.setattr(plotting, "write_plot_manifest", fail_manifest)
    else:
        real_replace = plotting.os.replace
        count = 0
        def fail_once(source, target):
            nonlocal count
            is_stage = any(part.startswith(".rerender-") for part in Path(target).parts)
            if (failure == "commit_error" and not is_stage) or (failure == "partial_stage" and Path(target).parent.parent.name == "plots"):
                count += 1
                if count == 2:
                    raise OSError("injected publication failure")
            return real_replace(source, target)
        monkeypatch.setattr(plotting.os, "replace", fail_once)
    with pytest.raises((OSError, comparison.ComparisonCancelled)):
        plotting.rerender_pairwise_plots([result()], tmp_path, {"WT": "#654321"})
    assert {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    assert not list(tmp_path.glob(".rerender-*"))


def test_contacts_output_kinds_have_distinct_pairwise_names_and_valid_hashes(tmp_path, monkeypatch):
    def small_save(fig, base, **kwargs):
        paths = [base.with_suffix(ext) for ext in (".png", ".svg", ".pdf", ".tiff")]
        generation = (
            b"minimum-distance"
            if base.parent.name.startswith(".pairwise-")
            else b"contact-count"
        )
        for path in paths:
            path.write_bytes(generation)
        return paths
    monkeypatch.setattr(plotting, "save_figure_formats", small_save)
    rows = [replace(result(), key=replace(result().key, metric="contacts", output_kind=kind))
            for kind in ("minimum_distance", "contact_count")]
    manifest = plotting.rerender_pairwise_plots(rows, tmp_path, {})
    pairwise = []
    entries = dict(manifest["plots"])
    assert set(entries) == {
        f"{row.key.identity}::M1" for row in rows
    }
    for row in rows:
        entry = entries[f"{row.key.identity}::M1"]
        paths = [p for p in entry["overlay"] if p.parent.parent.name == "plots"]
        pairwise.extend(paths)
        assert all(plotting._component(row.key.output_kind, "output") in p.name for p in paths)
        assert all(entry["plot_style"]["output_hashes"][p.relative_to(tmp_path).as_posix()] == hashlib.sha256(p.read_bytes()).hexdigest() for p in paths)
    assert len(set(pairwise)) == 4

    # The legacy alias is owned by one deterministic result only.  The
    # non-owner must not claim (or overwrite) those paths in its entry.
    owner = min(rows, key=lambda row: (row.key.identity, row.reference_dataset_id, row.comparator_dataset_id))
    non_owner = next(row for row in rows if row is not owner)
    owner_entry = entries[f"{owner.key.identity}::M1"]
    non_owner_entry = entries[f"{non_owner.key.identity}::M1"]
    legacy = [p for p in owner_entry["overlay"] if p.parent.name != "plots"]
    assert {p.suffix for p in legacy} == {".png", ".svg", ".pdf", ".tiff"}
    assert all(p.read_bytes() == b"contact-count" for p in legacy)
    assert all(p.parent.parent.name == "plots" for p in non_owner_entry["overlay"])
    for row, entry in entries.items():
        style = entry["plot_style"]
        for path_text, digest in style["output_hashes"].items():
            path = tmp_path / path_text
            assert path.is_file()
            assert hashlib.sha256(path.read_bytes()).hexdigest() == digest


def test_colors_do_not_change_comparison_numbers_keys_or_trusted_digests(tmp_path):
    datasets = {name: _metric_dataset(tmp_path, name, [_rmsd_spec()]) for name in ("one", "two")}
    plain_request = replace(_request(tmp_path), metrics=("rmsd",))
    plain, = ComparisonEngine(plain_request, datasets).compare_all()
    colored_request = replace(plain_request, system_colors=(("one", "#123456"), ("two", "#abcdef")))
    colored, = ComparisonEngine(colored_request, datasets).compare_all()
    assert colored.metadata["plot_style"]["system_colors"] == {"one": "#123456", "two": "#ABCDEF"}
    assert replace(colored, metadata=plain.metadata) == plain
    assert {k: v for k, v in colored.metadata.items() if k != "plot_style"} == {k: v for k, v in plain.metadata.items() if k != "plot_style"}
    run = ComparisonEngine(colored_request, datasets).run()
    assert run.results == (colored,)
    assert run.plot_manifest_path.is_file()
    payload = json.loads((plain_request.output_root / "comparison_request.json").read_text(encoding="utf-8"))
    assert payload["system_colors"] == [["one", "#123456"], ["two", "#ABCDEF"]]


def test_rerender_validates_colors_and_honors_cancellation(tmp_path):
    with pytest.raises(ValueError, match="color"):
        plotting.rerender_pairwise_plots([result()], tmp_path, {"WT": "red"})
    with pytest.raises(comparison.ComparisonCancelled):
        plotting.rerender_pairwise_plots([result()], tmp_path, {}, cancelled=lambda: True)


def test_common_range_compares_ps_and_ns_after_unit_conversion(tmp_path, monkeypatch):
    row = result()
    row = replace(row, reference_series=replace(row.reference_series, x=tuple(x * 1000 for x in row.reference_series.x), x_unit="Time (ps)"))
    captured = {}
    def inspect(fig, base, **kwargs):
        if base.name == "overlay":
            captured["x"] = tuple(fig.axes[0].lines[0].get_xdata())
        return []
    monkeypatch.setattr(plotting, "save_figure_formats", inspect)
    collector = {}
    plotting.render_metric_comparison(row, tmp_path, plot_style_manifest=collector)
    assert captured["x"] == (20., 40., 60., 80.)
    assert collector["common_range"] == [20., 80.]


def test_manifest_atomic_replace_and_cancellation_preserve_previous(tmp_path, monkeypatch):
    path = plotting.write_plot_manifest({"plots": {"old": {}}}, tmp_path)
    original = path.read_bytes()
    seen = []
    real_replace = comparison.os.replace
    def inspect(source, target):
        if target == path:
            assert source != target and path.read_bytes() == original
            assert json.loads(Path(source).read_text(encoding="utf-8"))["plots"] == {"new": {}}
            seen.append(source)
        real_replace(source, target)
    monkeypatch.setattr(comparison.os, "replace", inspect)
    calls = 0
    def cancelled():
        nonlocal calls
        calls += 1
        return calls == 2
    with pytest.raises(comparison.ComparisonCancelled):
        plotting.write_plot_manifest({"plots": {"new": {}}}, tmp_path, cancelled=cancelled)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))
    plotting.write_plot_manifest({"plots": {"new": {}}}, tmp_path)
    assert seen


def test_rerender_preserves_non_overlay_manifest_and_artifacts(tmp_path, monkeypatch):
    difference = tmp_path / "difference.png"
    difference.write_bytes(b"existing numerical plot")
    key = f"{result().key.identity}::M1"
    plotting.write_plot_manifest({"plots": {key: {"difference": [difference]}, "summary": {"summary_heatmap": [difference]}}}, tmp_path)
    monkeypatch.setattr(plotting, "save_figure_formats", lambda *args, **kwargs: [])
    manifest = plotting.rerender_pairwise_plots([result()], tmp_path, {})
    assert manifest["plots"][key]["difference"] == ["difference.png"]
    assert "summary" in manifest["plots"]
    assert difference.read_bytes() == b"existing numerical plot"


def test_pairwise_partial_publish_failure_retains_legacy_hashes_and_reason(tmp_path, monkeypatch):
    real_replace = plotting.os.replace
    def fail_pairwise(source, target):
        if "plots" in target.parts:
            raise OSError("fixture pairwise failure")
        real_replace(source, target)
    monkeypatch.setattr(plotting.os, "replace", fail_pairwise)
    collector = {}
    warnings = []
    output = plotting.render_metric_comparison(result(), tmp_path, plot_style_manifest=collector, warning_messages=warnings)
    assert {p.suffix for p in output["overlay"]} == {".png", ".svg", ".pdf", ".tiff"}
    assert len(collector["output_hashes"]) == 4
    assert collector["reason"].startswith("PLOT_OUTPUT_FAILED")
    assert any("fixture pairwise failure" in warning for warning in warnings)
    assert not list(tmp_path.rglob(".overlay.*.tmp"))


def test_pairwise_path_components_resist_collisions_and_traversal(tmp_path, monkeypatch):
    def small_save(fig, base, **kwargs):
        paths = [base.with_suffix(ext) for ext in (".png", ".svg", ".pdf", ".tiff")]
        for path in paths:
            path.write_bytes(b"fixture")
        return paths
    monkeypatch.setattr(plotting, "save_figure_formats", small_save)
    rows = [replace(result(), reference_dataset_id="../../WT", comparator_dataset_id=cmp,
                    key=replace(result().key, metric="rms.d", target="../a.b")) for cmp in ("m/1", "m_1")]
    manifest = plotting.rerender_pairwise_plots(rows, tmp_path, {})
    pairwise = [p for entry in manifest["plots"].values() for p in entry["overlay"] if p.parent.parent.name == "plots"]
    assert len(pairwise) == len(set(pairwise)) == 4
    assert all(p.is_relative_to(tmp_path) and p.is_file() for p in pairwise)
    assert all("rms.d--" in p.name and "a.b--" in p.name for p in pairwise)
