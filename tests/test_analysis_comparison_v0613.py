"""Comparison domain model and dataset discovery regressions for v0.6.13."""

from __future__ import annotations

import json
import math
import os
import csv
import random
import statistics
from pathlib import Path

import pytest

import analysis.comparison as comparison_module
from analysis.artifact_manifest import ArtifactManifestWriter, PUBLICATION_CONTROL_PATHS
from analysis.legacy_result_adapter import canonical_analysis_id
from analysis.provenance import build_run_provenance, digest_json
from analysis.result_model import AnalysisFailure, AnalysisResult, AnalysisStatus, AnalysisWarning
from analysis.result_registry import AnalysisResultRegistry
from analysis.batch_analysis import BatchItemStatus
from analysis.comparison import (
    AlignedSeries,
    ComparisonCancelled,
    ComparisonDatasetResult,
    ComparisonEngine,
    ComparisonRequest,
    MetricSeriesKey,
    NumericSeries,
    SeriesStatistics,
    align_time_series,
    compare_rmsf,
    compare_series,
    discover_dataset_results,
    discover_metric_sources,
)


def _write_xvg(path: Path, ylabel: str = "RMSD (nm)") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(
            [
                '@    title "trace"',
                '@    xaxis  label "Time (ps)"',
                f'@    yaxis  label "{ylabel}"',
                "0 1.0",
                "1 2.0",
            ],
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _write_series_xvg(
    path: Path,
    y: list[float],
    *,
    x: list[float] | None = None,
    xlabel: str = "Time (ps)",
    ylabel: str = "RMSD (nm)",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    x_values = list(range(len(y))) if x is None else x
    path.write_text(
        "\n".join(
            [
                '@    title "trace"',
                f'@    xaxis  label "{xlabel}"',
                f'@    yaxis  label "{ylabel}"',
                *[f"{raw_x} {raw_y}" for raw_x, raw_y in zip(x_values, y)],
            ],
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _summary(output_dir: Path, outcomes: list[dict[str, object]], *, trusted=True) -> None:
    provenance: dict[str, dict[str, object]] = {}
    for outcome in outcomes:
        for raw in outcome.get("outputs", []):
            if isinstance(raw, str):
                provenance[raw] = dict(outcome.get("path_provenance", {}))
    (output_dir / "analysis_summary.json").write_text(
        json.dumps(
            {
                "analysis_outcomes": [
                    {key: value for key, value in outcome.items() if key != "path_provenance"}
                    for outcome in outcomes
                ],
                "provenance": provenance,
            },
        ),
        encoding="utf-8",
    )
    if trusted:
        _publish_trusted_summary(output_dir)


def _publish_trusted_summary(output_dir: Path, *, status=AnalysisStatus.SUCCESS):
    """Publish synthetic evidence; never run MD or reinterpret numerical fixtures."""
    summary = json.loads((output_dir / "analysis_summary.json").read_text(encoding="utf-8"))
    for name in ("fixture.tpr", "fixture.xtc"):
        (output_dir / name).write_bytes((output_dir.name + name).encode())
    run = build_run_provenance(
        root=output_dir, project_id="comparison-fixture", workflow_version="0.6.14",
        analysis_version="0.6.14", tpr=Path("fixture.tpr"),
        source_trajectory=Path("fixture.xtc"), analysis_trajectory=Path("fixture.xtc"),
        system_atom_count=10, object_registry={}, execution_id="fixture-" + output_dir.name,
    )
    writer = ArtifactManifestWriter(output_dir, run)
    grouped = {}
    for outcome in summary["analysis_outcomes"]:
        for raw in outcome.get("outputs") or [None]:
            aid = canonical_analysis_id(outcome["analysis"], outcome["target"], raw)
            grouped.setdefault((aid, outcome["target"]), []).append((outcome, raw))
    results = []
    for (aid, target), entries in grouped.items():
        evidence, artifacts = {}, []
        first = entries[0][0]
        result_status = status if first["status"] == "produced" else {
            "not-applicable": AnalysisStatus.NOT_APPLICABLE,
            "upstream-missing": AnalysisStatus.BLOCKED,
        }.get(first["status"], AnalysisStatus.FAILED)
        failure = AnalysisFailure("FIXTURE_REASON", first["reason"]) if first.get("reason") else None
        for outcome, raw in entries:
            trace = summary.get("provenance", {}).get(raw, {})
            if result_status not in {AnalysisStatus.SUCCESS, AnalysisStatus.WARNING, AnalysisStatus.SUSPECT}:
                continue
            try:
                if not trace:
                    raise ValueError("missing per-output provenance")
                record = writer.register_file(
                    raw, analysis_id=aid, object_id=target, status=result_status,
                    method=str(trace.get("metric") or aid), method_version="fixture-v0613",
                    analysis_definition_digest=digest_json(trace),
                )
            except (ValueError, OSError) as exc:
                failure = AnalysisFailure("INVALID_FIXTURE", str(exc))
                result_status = AnalysisStatus.INVALID
                break
            artifacts.append(record.artifact_id)
            evidence[record.relative_path] = {"provenance": trace}
        if result_status in {AnalysisStatus.FAILED, AnalysisStatus.BLOCKED, AnalysisStatus.INVALID}:
            failure = failure or AnalysisFailure("FIXTURE_FAILURE", "recorded failed fixture")
        warnings = ((AnalysisWarning("FIXTURE_WARNING", "recorded source warning"),)
                    if result_status in {AnalysisStatus.WARNING, AnalysisStatus.SUSPECT} else ())
        results.append(AnalysisResult(
            analysis_id=aid, object_id=target, run_id=run.run_id, execution_id=run.execution_id,
            status=result_status, artifacts=tuple(artifacts), failure=failure, warnings=warnings,
            method=str(entries[0][0].get("provenance", {}).get("metric") or aid),
            analysis_definition_digest=digest_json({"analysis": aid}),
            details={"figure_analyses_by_source": evidence},
        ))
    manifest = _publish_fixture_bundle(output_dir, run, writer, results, summary)
    return run, results, manifest


def _publish_fixture_bundle(output_dir, run, writer, results, summary):
    registry = AnalysisResultRegistry(run.run_id, run.execution_id)
    for result in results:
        registry.register(result)
    snapshot = registry.freeze()
    identity = dict(run_id=run.run_id, execution_id=run.execution_id,
                    result_set_digest=snapshot.result_set_digest)
    summary.update(trust_snapshot=identity, result_set_digest=snapshot.result_set_digest)
    for object_id, relative in PUBLICATION_CONTROL_PATHS.items():
        path = output_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary if relative == "analysis_summary.json" else identity),
                        encoding="utf-8")
        writer.register_file(
            path, analysis_id="publication_control", object_id=object_id,
            status=AnalysisStatus.NOT_APPLICABLE, method="fixture publication", method_version="0.6.14",
            analysis_definition_digest=digest_json(identity),
        )
    return writer.finalize(results=results)


def _dataset(tmp_path: Path, dataset_id: str, status: object = BatchItemStatus.SUCCEEDED) -> ComparisonDatasetResult:
    output_dir = tmp_path / dataset_id
    output_dir.mkdir(parents=True)
    return ComparisonDatasetResult(
        dataset_id=dataset_id,
        label=dataset_id.upper(),
        output_dir=output_dir,
        status=str(getattr(status, "value", status)),
        summary_path=output_dir / "analysis_summary.json",
    )


def _series(
    x: list[float],
    y: list[float],
    x_unit: str = "Time (ns)",
    y_unit: str = "RMSD (nm)",
) -> NumericSeries:
    return NumericSeries(tuple(x), tuple(y), x_unit, y_unit)


def _request(tmp_path: Path, comparators: tuple[str, ...] = ("two",)) -> ComparisonRequest:
    return ComparisonRequest(
        reference_dataset_id="one",
        comparator_dataset_ids=comparators,
        metrics=("rmsd", "rmsf", "hbond", "contacts"),
        output_root=tmp_path / "batch" / "comparison",
        bootstrap_replicates=25,
        block_length=2,
    )


def _metric_dataset(
    tmp_path: Path,
    dataset_id: str,
    specs: list[dict[str, object]],
    status: object = BatchItemStatus.SUCCEEDED,
    *, trusted=True,
) -> ComparisonDatasetResult:
    dataset = _dataset(tmp_path / "batch", dataset_id, status)
    for directory in ("analysis", "data", "figures"):
        sentinel = dataset.output_dir / directory / "sentinel.txt"
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text(f"{dataset_id}:{directory}\n", encoding="utf-8")
    outcomes: list[dict[str, object]] = []
    for spec in specs:
        metric = str(spec.get("metric", "rmsd"))
        target = str(spec.get("target", "receptor_backbone"))
        output_kind = spec.get("output_kind")
        unit = str(spec.get("unit", "nm"))
        name = f"{metric}_{target}"
        if output_kind:
            name = f"{name}_{output_kind}"
        relative = Path(metric) / f"{name}.xvg"
        xlabel = str(spec.get("xlabel", "Residue" if metric == "rmsf" else "Time (ps)"))
        ylabel = str(spec.get("ylabel", f"{metric.upper()} ({unit})"))
        _write_series_xvg(
            dataset.output_dir / relative,
            list(spec.get("y", [1.0, 2.0, 3.0])),  # type: ignore[arg-type]
            x=list(spec.get("x", [0.0, 1.0, 2.0])),  # type: ignore[arg-type]
            xlabel=xlabel,
            ylabel=ylabel,
        )
        provenance = {
            "analysis": metric,
            "target": target,
            "metric": str(spec.get("provenance_metric", output_kind or metric)),
            "unit": unit,
            "selection": spec.get("selection", {"measure": target}),
            "fit": spec.get("fit", {"group": "Backbone", "reference": "first_frame"}),
            "parameters": spec.get("parameters", {}),
            "object_a": spec.get("object_a", {"name": target}),
            "object_b": spec.get("object_b", {}),
            "reference": spec.get("reference", "first_frame"),
        }
        outcomes.append(
            {
                "analysis": metric,
                "target": target,
                "status": "produced",
                "outputs": [str(relative)],
                "provenance": provenance,
                "path_provenance": provenance,
            },
        )
    _summary(dataset.output_dir, outcomes, trusted=trusted)
    return dataset


def _rmsd_spec(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "metric": "rmsd",
        "target": "receptor_backbone",
        "unit": "nm",
        "y": [1.0, 2.0, 3.0],
        "x": [0.0, 1.0, 2.0],
    }
    spec.update(overrides)
    return spec


def _rmsf_spec(**overrides: object) -> dict[str, object]:
    spec: dict[str, object] = {
        "metric": "rmsf",
        "target": "receptor_residue",
        "unit": "nm",
        "y": [0.1, 0.2, 0.3],
        "x": [1.0, 2.0, 3.0],
    }
    spec.update(overrides)
    return spec


def test_request_validation_rejects_invalid_inputs(tmp_path: Path) -> None:
    valid = ComparisonRequest(
        reference_dataset_id="ref",
        comparator_dataset_ids=("cmp",),
        metrics=("rmsd",),
        output_root=tmp_path / "comparison",
    )
    valid.validate()

    invalid_roots = tmp_path / "file-root"
    invalid_roots.write_text("not a directory", encoding="utf-8")
    cases = [
        valid.__class__("", ("cmp",), ("rmsd",), tmp_path / "out"),
        valid.__class__("   ", ("cmp",), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("",), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("   ",), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("cmp", "cmp"), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("cmp", " cmp "), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("ref",), ("rmsd",), tmp_path / "out"),
        valid.__class__(" ref ", ("ref",), ("rmsd",), tmp_path / "out"),
        valid.__class__("ref", ("cmp",), (), tmp_path / "out"),
        valid.__class__("ref", ("cmp",), ("   ",), tmp_path / "out"),
        valid.__class__("ref", ("cmp",), ("rmsd",), tmp_path / "out", bootstrap_seed=-1),
        valid.__class__("ref", ("cmp",), ("rmsd",), tmp_path / "out", bootstrap_replicates=0),
        valid.__class__("ref", ("cmp",), ("rmsd",), tmp_path / "out", block_length=0),
        valid.__class__("ref", ("cmp",), ("rmsd",), invalid_roots),
    ]
    for request in cases:
        with pytest.raises(ValueError):
            request.validate()


def test_metric_key_identity_preserves_semantic_collisions() -> None:
    assert MetricSeriesKey("rmsd", "receptor_backbone").identity == "rmsd:receptor_backbone"
    assert MetricSeriesKey("rmsf", "receptor_residue").identity == "rmsf:receptor_residue"
    assert MetricSeriesKey("hbond", "receptor-LIG", "count").identity == "hbond:receptor-LIG:count"
    assert (
        MetricSeriesKey("contacts", "receptor-LIG", "minimum_distance").identity
        == "contacts:receptor-LIG:minimum_distance"
    )
    assert (
        MetricSeriesKey("contacts", "receptor-LIG", "contact_count").identity
        == "contacts:receptor-LIG:contact_count"
    )


def test_discover_dataset_results_keeps_reference_and_requested_comparator_order(tmp_path: Path) -> None:
    datasets = {
        item.dataset_id: item
        for item in [
            _dataset(tmp_path, "ref"),
            _dataset(tmp_path, "cmp-1"),
            _dataset(tmp_path, "cmp-2"),
            _dataset(tmp_path, "extra"),
        ]
    }
    request = ComparisonRequest("ref", ("cmp-2", "cmp-1"), ("rmsd",), tmp_path / "comparison")

    found = discover_dataset_results(request, datasets)

    assert [item.dataset_id for item in found] == ["ref", "cmp-2", "cmp-1"]


def test_discover_dataset_results_requires_succeeded_items(tmp_path: Path) -> None:
    datasets = {
        "ref": _dataset(tmp_path, "ref"),
        "failed": _dataset(tmp_path, "failed", BatchItemStatus.FAILED),
    }
    request = ComparisonRequest("ref", ("failed",), ("rmsd",), tmp_path / "comparison")

    with pytest.raises(ValueError, match="succeeded"):
        discover_dataset_results(request, datasets)


def test_discover_sources_from_provenance_for_basic_metrics(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path, "ref")
    specs = [
        ("rmsd", "receptor_backbone", "rmsd/receptor_backbone.xvg", "nm"),
        ("rmsf", "receptor_residue", "rmsf/receptor_residue.xvg", "nm"),
        ("gyration", "receptor", "gyration/receptor.xvg", "nm"),
        ("sasa", "receptor", "sasa/receptor.xvg", "nm^2"),
    ]
    outcomes = []
    for analysis, target, relative, unit in specs:
        output = _write_xvg(dataset.output_dir / relative, ylabel=f"{analysis} ({unit})")
        provenance = {
            "analysis": analysis,
            "target": target,
            "metric": analysis,
            "unit": unit,
            "selection": {"measure": target, "fit": "Backbone"},
            "fit": {"group": "Backbone"},
            "parameters": {},
        }
        outcomes.append(
            {
                "analysis": analysis,
                "target": target,
                "status": "produced",
                "outputs": [str(output.relative_to(dataset.output_dir))],
                "provenance": provenance,
                "path_provenance": provenance,
            },
        )
    _summary(dataset.output_dir, outcomes)

    sources = discover_metric_sources(dataset, ["rmsd", "rmsf", "gyration", "sasa"])

    assert sorted(key.identity for key in sources) == [
        "gyration:receptor",
        "rmsd:receptor_backbone",
        "rmsf:receptor_residue",
        "sasa:receptor",
    ]
    rmsd_source = next(source for key, source in sources.items() if key.identity == "rmsd:receptor_backbone")
    sasa_source = next(source for key, source in sources.items() if key.identity == "sasa:receptor")
    assert rmsd_source.series.y == (1.0, 2.0)
    assert sasa_source.series.y_unit == "sasa (nm^2)"


def test_discovered_xvg_preserves_nan_inf_for_statistics_dropped_counts(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path, "ref")
    output = dataset.output_dir / "rmsd/receptor_backbone.xvg"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        "\n".join(
            [
                '@    title "trace"',
                '@    xaxis  label "Time (ps)"',
                '@    yaxis  label "RMSD (nm)"',
                "0 1.0",
                "1 nan",
                "2 inf",
                "3 4.0",
            ],
        )
        + "\n",
        encoding="utf-8",
    )
    provenance = {
        "analysis": "rmsd",
        "target": "receptor_backbone",
        "metric": "rmsd",
        "unit": "nm",
    }
    _summary(
        dataset.output_dir,
        [
            {
                "analysis": "rmsd",
                "target": "receptor_backbone",
                "status": "produced",
                "outputs": [str(output.relative_to(dataset.output_dir))],
                "path_provenance": provenance,
            },
        ],
    )

    source = next(iter(discover_metric_sources(dataset, ["rmsd"]).values()))
    stats, _, _ = compare_series(
        source.series,
        _series([0, 0.001, 0.002, 0.003], [2, 3, 4, 5]),
        seed=20260909,
        replicates=50,
        block_length=2,
    )

    assert source.provenance["status"] == "ok"
    assert math.isnan(source.series.y[1])
    assert math.isinf(source.series.y[2])
    assert stats.valid_count == 2
    assert stats.dropped_count == 2
    assert stats.mean == 2.5


def test_hbond_and_contacts_outputs_get_distinct_output_kind_keys(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path, "ref")
    hbond = _write_xvg(dataset.output_dir / "hbond/receptor_LIG_count.xvg", ylabel="Hydrogen bonds (count)")
    minimum = _write_xvg(dataset.output_dir / "contacts/receptor_LIG_minimum_distance.xvg", ylabel="Minimum distance (nm)")
    count = _write_xvg(dataset.output_dir / "contacts/receptor_LIG_contact_count.xvg", ylabel="Contacts (count)")
    _summary(
        dataset.output_dir,
        [
            {
                "analysis": "hbond",
                "target": "receptor-LIG",
                "status": "produced",
                "outputs": [str(hbond.relative_to(dataset.output_dir))],
                "path_provenance": {
                    "analysis": "hbond",
                    "target": "receptor-LIG",
                    "metric": "hydrogen-bond count per frame",
                    "unit": "count",
                },
            },
            {
                "analysis": "contacts",
                "target": "receptor-LIG",
                "status": "produced",
                "outputs": [
                    str(minimum.relative_to(dataset.output_dir)),
                    str(count.relative_to(dataset.output_dir)),
                ],
                "path_provenance": {
                    "analysis": "contacts",
                    "target": "receptor-LIG",
                    "metric": "minimum atom-pair distance",
                    "unit": "nm",
                },
            },
        ],
        trusted=False,
    )
    summary = json.loads((dataset.output_dir / "analysis_summary.json").read_text(encoding="utf-8"))
    summary["provenance"][str(count.relative_to(dataset.output_dir))] = {
        "analysis": "contacts",
        "target": "receptor-LIG",
        "metric": "atom-pair contact count within 0.45 nm",
        "unit": "count",
    }
    (dataset.output_dir / "analysis_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    _publish_trusted_summary(dataset.output_dir)

    sources = discover_metric_sources(dataset, ["hbond", "contacts"])

    assert sorted(key.identity for key in sources) == [
        "contacts:receptor-LIG:contact_count",
        "contacts:receptor-LIG:minimum_distance",
        "hbond:receptor-LIG:count",
    ]


def test_missing_per_output_provenance_blocks_hbond_and_contacts_parsing(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path, "ref")
    hbond = _write_xvg(dataset.output_dir / "hbond/receptor_LIG_count.xvg", ylabel="Hydrogen bonds (count)")
    minimum = _write_xvg(
        dataset.output_dir / "contacts/receptor_LIG_minimum_distance.xvg",
        ylabel="Minimum distance (nm)",
    )
    count = _write_xvg(
        dataset.output_dir / "contacts/receptor_LIG_contact_count.xvg",
        ylabel="Contacts (count)",
    )
    (dataset.output_dir / "analysis_summary.json").write_text(
        json.dumps(
            {
                "analysis_outcomes": [
                    {
                        "analysis": "hbond",
                        "target": "receptor-LIG",
                        "status": "produced",
                        "outputs": [str(hbond.relative_to(dataset.output_dir))],
                        "provenance": {"analysis": "hbond", "target": "receptor-LIG"},
                    },
                    {
                        "analysis": "contacts",
                        "target": "receptor-LIG",
                        "status": "produced",
                        "outputs": [
                            str(minimum.relative_to(dataset.output_dir)),
                            str(count.relative_to(dataset.output_dir)),
                        ],
                        "provenance": {"analysis": "contacts", "target": "receptor-LIG"},
                    },
                ],
            },
        ),
        encoding="utf-8",
    )

    sources = discover_metric_sources(dataset, ["hbond", "contacts"])

    assert sources
    assert all(source.provenance["status"] != "ok" for source in sources.values())
    assert all(not source.series.y for source in sources.values())
    assert all("Re-run this dataset" in str(source.provenance["warning"]) for source in sources.values())


def test_diagnostics_for_bad_inputs_and_stale_xvg_is_ignored(tmp_path: Path) -> None:
    missing_summary = _dataset(tmp_path, "missing-summary")
    stale = _write_xvg(missing_summary.output_dir / "rmsd/receptor_backbone.xvg")

    missing_sources = discover_metric_sources(missing_summary, ["rmsd"])

    assert stale.is_file()
    assert [key.identity for key in missing_sources] == ["rmsd:legacy_unverified"]
    assert missing_sources[MetricSeriesKey("rmsd", "legacy_unverified")].provenance["status"] == "legacy_unverified"

    corrupt = _dataset(tmp_path, "corrupt")
    (corrupt.output_dir / "analysis_summary.json").write_text("{bad json", encoding="utf-8")

    corrupt_sources = discover_metric_sources(corrupt, ["rmsd"])

    assert corrupt_sources[MetricSeriesKey("rmsd", "legacy_unverified")].provenance["status"] == "legacy_unverified"


def test_missing_failed_escape_and_symlink_outputs_are_diagnosed(tmp_path: Path) -> None:
    dataset = _dataset(tmp_path, "ref")
    escape = _write_xvg(tmp_path / "escape.xvg")
    safe = _write_xvg(dataset.output_dir / "rmsd/receptor_backbone.xvg")
    link = dataset.output_dir / "linked.xvg"
    try:
        os.symlink(safe, link)
    except (OSError, NotImplementedError):
        link = None
    outputs = ["missing.xvg", str(escape)]
    if link is not None:
        outputs.append("linked.xvg")
    _summary(
        dataset.output_dir,
        [
            {
                "analysis": "rmsd",
                "target": "receptor_backbone",
                "status": "failed",
                "outputs": [str(safe.relative_to(dataset.output_dir))],
            },
            *[
                {
                    "analysis": "rmsd",
                    "target": f"unsafe-{index}",
                    "status": "produced",
                    "outputs": [raw],
                    "path_provenance": {"metric": "rmsd", "unit": "nm"},
                }
                for index, raw in enumerate(outputs)
            ],
        ],
    )

    sources = discover_metric_sources(dataset, ["rmsd"])

    assert all(source.provenance["status"] != "ok" for source in sources.values())
    assert any("missing" in str(source.provenance.get("warning", "")) for source in sources.values())
    assert any("outside" in str(source.provenance.get("warning", "")).lower() for source in sources.values())
    if link is not None:
        assert any("link" in str(source.provenance.get("warning", "")).lower() for source in sources.values())


def test_alignment_interpolates_comparator_by_time_not_index() -> None:
    reference = _series([0, 1, 2, 3, 4], [0, 10, 20, 30, 40])
    comparator = _series([0, 2, 4], [0, 4, 8])

    aligned = align_time_series(reference, comparator)

    assert isinstance(aligned, AlignedSeries)
    assert aligned.time_ns == (0, 1, 2, 3, 4)
    assert aligned.reference_values == (0, 10, 20, 30, 40)
    assert aligned.comparator_values == (0, 2, 4, 6, 8)
    assert aligned.difference_values == (0, -8, -16, -24, -32)
    assert aligned.metadata["status"] == "ok"
    assert aligned.metadata["common_window_ns"] == (0, 4)
    assert aligned.metadata["grid_source"] == "reference"
    assert aligned.metadata["interpolation"] == "linear_by_time"


def test_alignment_handles_partial_overlap_and_filtered_irregular_grid() -> None:
    reference = _series([-1, 0, 1, 3, 4, 8, 12, 13], [1, 2, 3, 4, 5, 6, 7, 8])
    comparator = _series([0, 2, 3, 4, 5, 12], [0, 6, float("nan"), 8, 19, 33])

    aligned = align_time_series(reference, comparator)

    assert aligned.time_ns == (0, 1, 3, 4, 8, 12)
    assert aligned.reference_values == (2, 3, 4, 5, 6, 7)
    assert aligned.comparator_values == (0, 3, 7, 8, 25, 33)
    assert aligned.difference_values == (-2, 0, 3, 3, 19, 26)
    assert aligned.metadata["dropped_count_comparator"] == 1
    assert aligned.metadata["common_window_ns"] == (0, 12)


@pytest.mark.parametrize("values", [
    (0.3, 0.4, 0.25, 0.18, 0.32, 0.33, 0.15),
    (1e16, 1.0, -1e16, -0.15, 1e-18, 0.7, -0.4),
    (2.0, -1.0, 0.0, math.ulp(0.0), -math.ulp(0.0), 1.0, -2.0),
    (1e307, 2e307, -1e307, 2e307, 1.0, -1e307, 2e307),
])
@pytest.mark.parametrize("length", [1, 2, 3, 7])
def test_bootstrap_matches_seeded_frame_sampling(values, length) -> None:
    rng = random.Random(61202)
    n = len(values)
    replicates = 100
    means = []
    for _ in range(replicates):
        sample = []
        while len(sample) < n:
            start = rng.randrange(n)
            sample.extend(values[(start + offset) % n] for offset in range(length))
        means.append(statistics.fmean(sample[:n]))
    means.sort()
    expected = tuple(comparison_module._percentile(means, p) for p in (2.5, 97.5))

    assert comparison_module._circular_block_bootstrap_ci(
        values, seed=61202, replicates=replicates, block_length=length,
    ) == expected


def test_time_series_converts_picoseconds_to_nanoseconds_only_when_explicit() -> None:
    reference = _series([0, 1000, 2000], [1, 2, 3], "Time (ps)")
    comparator = _series([0, 1, 2], [2, 4, 6], "Time (ns)")

    aligned = align_time_series(reference, comparator)

    assert aligned.time_ns == (0, 1, 2)
    assert aligned.metadata["reference_time_unit"] == "ps"
    assert aligned.metadata["comparator_time_unit"] == "ns"


@pytest.mark.parametrize(
    ("reference", "comparator", "warning"),
    [
        (_series([0, 2, 1], [1, 2, 3]), _series([0, 1, 2], [1, 2, 3]), "strict-increasing"),
        (_series([0, 1, 1], [1, 2, 3]), _series([0, 1, 2], [1, 2, 3]), "strict-increasing"),
        (_series([0, 1], [1, 2]), _series([2, 3], [1, 2]), "common time window"),
        (_series([], []), _series([0, 1], [1, 2]), "empty"),
        (_series([0, 1], [1, 2], "Frame"), _series([0, 1], [1, 2]), "unknown time unit"),
    ],
)
def test_time_alignment_rejects_invalid_sources(
    reference: NumericSeries,
    comparator: NumericSeries,
    warning: str,
) -> None:
    aligned = align_time_series(reference, comparator)

    assert aligned.metadata["status"] == "invalid"
    assert warning in str(aligned.metadata["warning"])
    assert aligned.time_ns == ()


def test_statistics_drop_nan_inf_and_reject_one_finite_point() -> None:
    reference = _series([0, 1, 2, 3], [1, float("nan"), float("inf"), 4])
    comparator = _series([0, 1, 2, 3], [2, 3, 4, 5])

    ref_stats, cmp_stats, aligned = compare_series(
        reference,
        comparator,
        seed=20260909,
        replicates=50,
        block_length=2,
    )

    assert isinstance(ref_stats, SeriesStatistics)
    assert ref_stats.status == "ok"
    assert ref_stats.valid_count == 2
    assert ref_stats.dropped_count == 2
    assert ref_stats.mean == 2.5
    assert cmp_stats.status == "ok"
    assert aligned.metadata["dropped_count_reference"] == 2

    one_point_stats, _, one_point_aligned = compare_series(
        _series([0, 1], [float("nan"), 5]),
        comparator,
        seed=20260909,
        replicates=50,
        block_length=2,
    )
    assert one_point_stats.status == "invalid"
    assert one_point_stats.standard_deviation is None
    assert one_point_stats.ci95 is None
    assert one_point_aligned.metadata["status"] == "invalid"


def test_rmsf_equal_residue_grid_passes_and_mismatch_is_incompatible() -> None:
    reference = _series([1, 2, 3, 4], [0.1, 0.2, 0.3, 0.4], "Residue")
    comparator = _series([1, 2, 3, 4], [0.2, 0.3, 0.5, 0.7], "Residue")

    ref_stats, cmp_stats, aligned = compare_rmsf(
        reference,
        comparator,
        seed=20260909,
        replicates=50,
        block_length=2,
    )

    assert ref_stats.status == "ok"
    assert cmp_stats.status == "ok"
    assert aligned.metadata["status"] == "ok"
    assert aligned.time_ns == (1, 2, 3, 4)
    assert aligned.difference_values == pytest.approx((0.1, 0.1, 0.2, 0.3))

    _, mismatch_stats, mismatch = compare_rmsf(
        reference,
        _series([1, 2, 4, 5], [0.2, 0.3, 0.5, 0.7], "Residue"),
        seed=20260909,
        replicates=50,
        block_length=2,
    )
    assert mismatch_stats.status == "incompatible"
    assert mismatch.metadata["status"] == "incompatible"
    assert mismatch.reference_values == ()
    assert "exactly equal" in str(mismatch.metadata["warning"])


def test_rmsf_raw_grid_mismatch_is_incompatible_before_y_filtering() -> None:
    reference = _series([1, 2, 3], [0.1, float("nan"), 0.3], "Residue")
    comparator = _series([1, 3], [0.2, 0.4], "Residue")

    _, comparator_stats, aligned = compare_rmsf(
        reference,
        comparator,
        seed=20260909,
        replicates=50,
        block_length=2,
    )

    assert comparator_stats.status == "incompatible"
    assert aligned.metadata["status"] == "incompatible"
    assert aligned.time_ns == ()
    assert aligned.reference_values == ()
    assert "exactly equal" in str(aligned.metadata["warning"])


@pytest.mark.parametrize(
    "bad_reference",
    [
        _series([1, 2, 3], [0.1, 0.2], "Residue"),
        _series([1, float("nan"), 3], [0.1, 0.2, 0.3], "Residue"),
    ],
)
def test_rmsf_rejects_raw_length_mismatch_and_nonfinite_x_before_filtering(
    bad_reference: NumericSeries,
) -> None:
    _, comparator_stats, aligned = compare_rmsf(
        bad_reference,
        _series([1, 2, 3], [0.2, 0.3, 0.4], "Residue"),
        seed=20260909,
        replicates=50,
        block_length=2,
    )

    assert comparator_stats.status == "incompatible"
    assert aligned.metadata["status"] == "incompatible"
    assert aligned.reference_values == ()


def test_bootstrap_seed_is_reproducible_and_near_zero_reference_has_no_percentage() -> None:
    reference = _series([0, 1, 2, 3, 4], [1, 2, 3, 4, 5])
    comparator = _series([0, 1, 2, 3, 4], [2, 4, 6, 8, 10])

    first_ref, first_cmp, _ = compare_series(
        reference,
        comparator,
        seed=1234,
        replicates=100,
        block_length=2,
    )
    second_ref, second_cmp, _ = compare_series(
        reference,
        comparator,
        seed=1234,
        replicates=100,
        block_length=2,
    )
    assert first_ref.ci95 == second_ref.ci95
    assert first_cmp.ci95 == second_cmp.ci95
    assert first_cmp.metadata["percentage_change"] == pytest.approx(100.0)

    _, near_zero_cmp, _ = compare_series(
        _series([0, 1, 2], [0.0, 1e-15, -1e-15]),
        _series([0, 1, 2], [1, 2, 3]),
        seed=1234,
        replicates=50,
        block_length=2,
    )
    assert near_zero_cmp.metadata["percentage_change"] is None
    assert "near zero" in str(near_zero_cmp.warning)


def test_engine_compares_reference_to_each_comparator_without_comparator_pairs(tmp_path: Path) -> None:
    datasets = {
        dataset.dataset_id: dataset
        for dataset in [
            _metric_dataset(tmp_path, "one", [_rmsd_spec(y=[1.0, 2.0, 3.0])]),
            _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])]),
            _metric_dataset(tmp_path, "three", [_rmsd_spec(y=[3.0, 4.0, 5.0])]),
            _metric_dataset(tmp_path, "four", [_rmsd_spec(y=[4.0, 5.0, 6.0])]),
        ]
    }
    request = _request(tmp_path, ("two", "three", "four"))

    results = ComparisonEngine(request, datasets).compare_all()

    pairs = {(result.reference_dataset_id, result.comparator_dataset_id) for result in results}
    assert pairs == {("one", "two"), ("one", "three"), ("one", "four")}
    forbidden = {("two", "three"), ("two", "four"), ("three", "four"), ("three", "two"), ("four", "two"), ("four", "three")}
    assert pairs.isdisjoint(forbidden)
    assert [result.comparator_dataset_id for result in results] == ["two", "three", "four"]
    assert all(result.difference is not None and result.difference > 0 for result in results)


def test_engine_failed_reference_raises_clear_error_and_writes_no_rows(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(tmp_path, "one", [_rmsd_spec()], BatchItemStatus.FAILED),
        "two": _metric_dataset(tmp_path, "two", [_rmsd_spec()]),
    }
    engine = ComparisonEngine(_request(tmp_path), datasets)

    with pytest.raises(ValueError, match="reference dataset must be succeeded"):
        engine.compare_all()

    assert not (_request(tmp_path).output_root / "comparison_summary.json").exists()
    assert not (_request(tmp_path).output_root / "comparison_summary.csv").exists()


def test_engine_failed_comparator_creates_unavailable_rows_then_continues(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(tmp_path, "one", [_rmsd_spec(y=[1.0, 2.0, 3.0])]),
        "failed": _metric_dataset(tmp_path, "failed", [_rmsd_spec()], BatchItemStatus.FAILED),
        "two": _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])]),
    }

    results = ComparisonEngine(_request(tmp_path, ("failed", "two")), datasets).compare_all()

    failed_rows = [result for result in results if result.comparator_dataset_id == "failed"]
    later_rows = [result for result in results if result.comparator_dataset_id == "two"]
    assert failed_rows
    assert all(result.status == "unavailable" for result in failed_rows)
    assert "failed" in str(failed_rows[0].warning)
    assert later_rows and all(result.status == "ok" for result in later_rows)


def test_engine_different_targets_do_not_cross_match(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(tmp_path, "one", [_rmsd_spec(target="receptor_backbone")]),
        "two": _metric_dataset(tmp_path, "two", [_rmsd_spec(target="complex")]),
    }

    results = ComparisonEngine(_request(tmp_path), datasets).compare_all()

    assert [(result.key.identity, result.status) for result in results] == [
        ("rmsd:complex", "missing_reference"),
        ("rmsd:receptor_backbone", "missing_comparator"),
    ]


@pytest.mark.parametrize(
    ("reference_spec", "comparator_spec", "reason"),
    [
        (_rmsd_spec(unit="nm"), _rmsd_spec(unit="angstrom"), "unit"),
        (_rmsd_spec(fit={"group": "Backbone", "reference": "first_frame"}), _rmsd_spec(fit={"group": "Protein", "reference": "first_frame"}), "fit"),
        (_rmsd_spec(selection={"measure": "Backbone"}), _rmsd_spec(selection={"measure": "Protein"}), "selection"),
        (_rmsd_spec(metric="contacts", output_kind="contact_count", unit="count", parameters={"contact_cutoff_nm": 0.45}), _rmsd_spec(metric="contacts", output_kind="contact_count", unit="count", parameters={"contact_cutoff_nm": 0.5}), "cutoff"),
        (_rmsf_spec(x=[1.0, 2.0, 3.0]), _rmsf_spec(x=[1.0, 2.0, 4.0]), "grid"),
        (_rmsd_spec(provenance_metric="plain RMSD"), _rmsd_spec(provenance_metric="mass-weighted RMSD"), "metric"),
        (_rmsd_spec(xlabel="Time (ps)"), _rmsd_spec(xlabel="Frame"), "x semantic"),
        (
            _rmsd_spec(fit={"group": "Backbone", "reference": "first_frame"}),
            _rmsd_spec(fit={"group": "Backbone", "reference": "average_structure"}),
            "fit",
        ),
        (
            _rmsd_spec(object_a={"name": "receptor", "role": "receptor", "group": "Protein", "group_index": 1}),
            _rmsd_spec(object_a={"name": "complex", "role": "system", "group": "System", "group_index": 1}),
            "physical",
        ),
    ],
)
def test_engine_marks_incompatible_sources_with_reason(
    tmp_path: Path,
    reference_spec: dict[str, object],
    comparator_spec: dict[str, object],
    reason: str,
) -> None:
    datasets = {
        "one": _metric_dataset(tmp_path, "one", [reference_spec]),
        "two": _metric_dataset(tmp_path, "two", [comparator_spec]),
    }

    result = ComparisonEngine(_request(tmp_path), datasets).compare_all()[0]

    assert result.status == "incompatible"
    assert reason in str(result.warning).casefold()


def test_engine_records_sampling_and_execution_mode_differences_as_warnings(tmp_path: Path) -> None:
    common_selection = {"measure": "Backbone", "group_index": 1}
    datasets = {
        "one": _metric_dataset(
            tmp_path,
            "one",
            [_rmsd_spec(selection=common_selection, parameters={"dt_ps": 1.0, "execution_mode": "serial"})],
        ),
        "two": _metric_dataset(
            tmp_path,
            "two",
            [_rmsd_spec(selection={**common_selection, "group_index": 99}, parameters={"dt_ps": 2.0, "execution_mode": "parallel"})],
        ),
    }

    result = ComparisonEngine(_request(tmp_path), datasets).compare_all()[0]

    assert result.status == "ok"
    assert "sampling" in str(result.warning).casefold()
    assert "execution mode" in str(result.warning).casefold()
    assert result.metadata["reference_provenance"]["parameters"]["execution_mode"] == "serial"
    assert result.metadata["comparator_provenance"]["parameters"]["execution_mode"] == "parallel"
    assert result.metadata["sampling"]["reference"]["x_grid"]["finite_count"] == 3
    assert result.metadata["sampling"]["comparator"]["x_grid"]["end"] == 2.0


def test_engine_sampling_warning_covers_count_range_intervals_and_time_window(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(
            tmp_path,
            "one",
            [_rmsd_spec(x=[0.0, 1.0, 2.0], parameters={"time_window_ns": "legacy"}, y=[1.0, 2.0, 3.0])],
            trusted=False,
        ),
        "two": _metric_dataset(
            tmp_path,
            "two",
            [_rmsd_spec(x=[0.0, 1.0, 3.0, 6.0], parameters={"time_window_ns": "legacy"}, y=[2.0, 3.0, 4.0, 5.0])],
            trusted=False,
        ),
    }
    reference_summary = json.loads(datasets["one"].summary_path.read_text(encoding="utf-8"))
    comparator_summary = json.loads(datasets["two"].summary_path.read_text(encoding="utf-8"))
    for payload, end in ((reference_summary, 0.002), (comparator_summary, 0.006)):
        for provenance in payload["provenance"].values():
            provenance["time_window_ns"] = {"start": 0.0, "end": end}
    datasets["one"].summary_path.write_text(json.dumps(reference_summary), encoding="utf-8")
    datasets["two"].summary_path.write_text(json.dumps(comparator_summary), encoding="utf-8")
    for dataset in datasets.values():
        _publish_trusted_summary(dataset.output_dir)

    result = ComparisonEngine(_request(tmp_path), datasets).compare_all()[0]

    assert result.status == "ok"
    assert "sampling" in str(result.warning).casefold()
    assert result.metadata["sampling"]["reference"]["x_grid"]["intervals"] == [1.0, 1.0]
    assert result.metadata["sampling"]["comparator"]["x_grid"]["finite_count"] == 4
    assert result.metadata["sampling"]["comparator"]["time_window_ns"]["end"] == 0.006


def test_engine_local_metric_failure_does_not_suppress_later_success(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(), _rmsf_spec()], trusted=False)
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec(), _rmsf_spec(y=[0.2, 0.3, 0.4])], trusted=False)
    _publish_trusted_summary(reference.output_dir)
    summary = json.loads(comparator.summary_path.read_text(encoding="utf-8"))
    bad_output = summary["analysis_outcomes"][0]["outputs"][0]
    (comparator.output_dir / bad_output).write_text("{not xvg}\n", encoding="utf-8")
    _publish_trusted_summary(comparator.output_dir)

    results = ComparisonEngine(_request(tmp_path), {"one": reference, "two": comparator}).compare_all()

    by_metric = {result.key.metric: result for result in results}
    assert by_metric["rmsd"].status == "invalid"
    assert "invalid xvg" in str(by_metric["rmsd"].warning).casefold()
    assert by_metric["rmsf"].status == "ok"


def test_engine_hbond_count_compares_and_distribution_is_not_implemented(tmp_path: Path) -> None:
    hbond_parameters = {
        "trajectory_role": "geometry",
        "backend_semantic_family": "modern-selection",
        "distance_definition": "donor-acceptor",
        "distance_cutoff_nm": 0.35,
        "angle_definition": "hydrogen-donor-acceptor",
        "angle_cutoff_degrees": 30,
        "angle_convention": "D-H-A angle >= 150 degrees",
        "donor_elements": ["N", "O"],
        "acceptor_elements": ["N", "O"],
        "merge_policy": "merge duplicate donor-acceptor pairs",
        "selection_semantics": "modern-selection-pairs",
        "metric_pbc_policy": {
            "trajectory_role": "geometry",
            "measurement_pbc_policy": "enabled",
            "minimum_image_policy": "enabled",
            "tool_rmpbc_policy": "disabled_after_upstream_reconstruction",
            "trajectory_reconstruction_owner": "AutoGMX",
            "molecule_reconstruction_policy": "upstream",
        },
    }
    receptor = {
        "group": "Receptor", "role": "receptor",
        "selection_identity": {
            "status": "VALID", "semantic_type": "protein", "atom_count": 2,
            "membership_sha256": "a" * 64, "component_ids": ["Receptor"],
            "component_roles": [{"role": "receptor"}],
        },
    }
    ligand = {
        "group": "Ligand_A", "role": "ligand",
        "selection_identity": {
            "status": "VALID", "semantic_type": "ligand", "atom_count": 2,
            "membership_sha256": "b" * 64, "component_ids": ["Ligand_A"],
            "component_roles": [{"role": "selected_component"}],
        },
    }
    hbond_identity = {
        "parameters": hbond_parameters,
        "selection": {"measure": ["Receptor", "Ligand_A"]},
        "object_a": receptor,
        "object_b": ligand,
    }
    specs = [
        _rmsd_spec(
            metric="hbond", target="receptor-LIG", output_kind="count", unit="count",
            y=[1.0, 2.0, 3.0], **hbond_identity,
        ),
        _rmsd_spec(
            metric="hbond",
            target="receptor-LIG",
            output_kind="angle_distribution",
            unit="degrees",
            y=[120.0, 130.0, 140.0],
        ),
    ]
    datasets = {
        "one": _metric_dataset(tmp_path, "one", specs),
        "two": _metric_dataset(
            tmp_path,
            "two",
            [
                {**specs[0], "y": [2.0, 3.0, 4.0]},
                {**specs[1], "y": [125.0, 135.0, 145.0]},
            ],
        ),
    }
    request = ComparisonRequest("one", ("two",), ("hbond",), tmp_path / "batch" / "comparison")

    results = ComparisonEngine(request, datasets).compare_all()
    by_kind = {result.key.output_kind: result for result in results}

    assert by_kind["count"].status == "ok"
    assert by_kind["count"].difference == pytest.approx(1.0)
    assert by_kind["angle_distribution"].status == "not_implemented"
    assert "distribution" in str(by_kind["angle_distribution"].warning).casefold()


def test_engine_summary_level_diagnostics_pair_with_stable_metric_rows(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec()])
    missing_summary = _dataset(tmp_path / "batch", "missing-summary")
    corrupt_reference = _metric_dataset(tmp_path, "bad-reference", [_rmsd_spec()])
    corrupt_reference.summary_path.write_text("{bad json", encoding="utf-8")
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec()])

    unavailable_request = ComparisonRequest(
        "one",
        ("missing-summary",),
        ("rmsd",),
        tmp_path / "batch" / "comparison-unavailable",
    )
    unavailable = ComparisonEngine(
        unavailable_request,
        {"one": reference, "missing-summary": missing_summary},
    ).compare_all()

    invalid_request = ComparisonRequest(
        "bad-reference",
        ("two",),
        ("rmsd",),
        tmp_path / "batch" / "comparison-invalid",
    )
    invalid = ComparisonEngine(
        invalid_request,
        {"bad-reference": corrupt_reference, "two": comparator},
    ).compare_all()

    assert [(result.key.identity, result.status) for result in unavailable] == [
        ("rmsd:receptor_backbone", "legacy_unverified"),
    ]
    assert [(result.key.identity, result.status) for result in invalid] == [
        ("rmsd:receptor_backbone", "invalid"),
    ]
    assert "Re-run this dataset" in str(unavailable[0].warning)
    assert invalid[0].warning


def test_engine_not_applicable_outcome_propagates_reason(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec()])
    comparator = _dataset(tmp_path / "batch", "two")
    _summary(
        comparator.output_dir,
        [
            {
                "analysis": "rmsd",
                "target": "receptor_backbone",
                "status": "not-applicable",
                "reason": "missing receptor group",
                "outputs": [],
                "provenance": {
                    "analysis": "rmsd",
                    "target": "receptor_backbone",
                    "metric": "rmsd",
                    "unit": "nm",
                },
            },
        ],
    )
    request = ComparisonRequest("one", ("two",), ("rmsd",), tmp_path / "batch" / "comparison")

    result = ComparisonEngine(request, {"one": reference, "two": comparator}).compare_all()[0]

    assert result.key.identity == "rmsd:receptor_backbone"
    assert result.status == "not_applicable"
    assert "missing receptor group" in str(result.warning)
    assert result.metadata["alignment"]["status"] == "not_executed"
    assert result.metadata["bootstrap"]["status"] == "not_executed"


def test_engine_csv_has_complete_comparator_metric_status_rows_and_metadata(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(), _rmsf_spec()])
    partial = _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])])
    failed = _metric_dataset(tmp_path, "failed", [_rmsd_spec()], BatchItemStatus.FAILED)
    request = ComparisonRequest(
        "one",
        ("two", "failed"),
        ("rmsd", "rmsf"),
        tmp_path / "batch" / "comparison",
        bootstrap_replicates=25,
        block_length=2,
    )

    run_result = ComparisonEngine(
        request,
        {"one": reference, "two": partial, "failed": failed},
    ).run()

    payload = json.loads(run_result.summary_path.read_text(encoding="utf-8"))
    rows = list(csv.DictReader(run_result.csv_path.read_text(encoding="utf-8").splitlines()))
    statuses = {
        (row["comparator_dataset"], row["metric"], row["target"]): row["status"]
        for row in rows
    }
    assert statuses == {
        ("two", "rmsd", "receptor_backbone"): "ok",
        ("two", "rmsf", "receptor_residue"): "missing_comparator",
        ("failed", "rmsd", "receptor_backbone"): "unavailable",
        ("failed", "rmsf", "receptor_residue"): "unavailable",
    }
    for metric_rows in payload["metrics"].values():
        for row in metric_rows:
            assert {"provenance", "sampling", "alignment", "bootstrap"} <= set(row["metadata"])
            assert "status" in row["metadata"]["alignment"]
            assert "status" in row["metadata"]["bootstrap"]


def test_engine_run_csv_reloads_incompatible_invalid_missing_unavailable_rows(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(), _rmsf_spec()])
    incompatible = _metric_dataset(
        tmp_path,
        "incompatible",
        [_rmsd_spec(unit="angstrom"), _rmsf_spec(y=[0.2, 0.3, 0.4])],
        trusted=False,
    )
    _publish_trusted_summary(incompatible.output_dir)
    invalid = _metric_dataset(tmp_path, "invalid", [_rmsd_spec(), _rmsf_spec(y=[0.2, 0.3, 0.4])], trusted=False)
    invalid_summary = json.loads(invalid.summary_path.read_text(encoding="utf-8"))
    bad_output = invalid_summary["analysis_outcomes"][0]["outputs"][0]
    (invalid.output_dir / bad_output).write_text("{not xvg}\n", encoding="utf-8")
    _publish_trusted_summary(invalid.output_dir)
    missing = _metric_dataset(tmp_path, "missing", [_rmsd_spec()])
    failed = _metric_dataset(tmp_path, "failed", [_rmsd_spec()], BatchItemStatus.FAILED)
    request = ComparisonRequest(
        "one",
        ("incompatible", "invalid", "missing", "failed"),
        ("rmsd", "rmsf"),
        tmp_path / "batch" / "comparison",
        bootstrap_replicates=25,
        block_length=2,
    )

    run_result = ComparisonEngine(
        request,
        {
            "one": reference,
            "incompatible": incompatible,
            "invalid": invalid,
            "missing": missing,
            "failed": failed,
        },
    ).run()

    reader = csv.DictReader(run_result.csv_path.read_text(encoding="utf-8").splitlines())
    assert reader.fieldnames == [
        "metric",
        "target",
        "output_kind",
        "unit",
        "reference_dataset",
        "comparator_dataset",
        "reference_mean",
        "comparator_mean",
        "difference",
        "percentage_change",
        "reference_sd",
        "comparator_sd",
        "reference_median",
        "comparator_median",
        "ci95_reference",
        "ci95_comparator",
        "status",
        "warning",
    ]
    rows = list(reader)
    by_pair_metric = {
        (row["comparator_dataset"], row["metric"], row["target"]): row
        for row in rows
    }
    assert {
        key: row["status"]
        for key, row in by_pair_metric.items()
    } == {
        ("incompatible", "rmsd", "receptor_backbone"): "incompatible",
        ("incompatible", "rmsf", "receptor_residue"): "ok",
        ("invalid", "rmsd", "receptor_backbone"): "invalid",
        ("invalid", "rmsf", "receptor_residue"): "ok",
        ("missing", "rmsd", "receptor_backbone"): "ok",
        ("missing", "rmsf", "receptor_residue"): "missing_comparator",
        ("failed", "rmsd", "receptor_backbone"): "unavailable",
        ("failed", "rmsf", "receptor_residue"): "unavailable",
    }
    numeric_columns = [
        "reference_mean",
        "comparator_mean",
        "difference",
        "percentage_change",
        "reference_sd",
        "comparator_sd",
        "reference_median",
        "comparator_median",
        "ci95_reference",
        "ci95_comparator",
    ]
    for row in rows:
        if row["status"] == "ok":
            assert row["reference_mean"]
            assert row["comparator_mean"]
            assert row["ci95_reference"]
            assert row["ci95_comparator"]
        else:
            assert all(row[column] == "" for column in numeric_columns)
            assert row["warning"]


def test_engine_csv_atomic_replace_failure_keeps_existing_target_and_cleans_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec()])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec()])
    request = _request(tmp_path)
    engine = ComparisonEngine(request, {"one": reference, "two": comparator})
    results = engine.compare_all()
    target = request.output_root / "comparison_summary.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("old,target\n", encoding="utf-8")

    def fail_replace(_src: object, _dst: object) -> None:
        raise OSError("csv replace failed")

    monkeypatch.setattr(comparison_module.os, "replace", fail_replace)

    with pytest.raises(OSError, match="csv replace failed"):
        engine.write_csv(results)

    assert target.read_text(encoding="utf-8") == "old,target\n"
    assert not list(request.output_root.glob(".comparison_summary.*.tmp"))


def test_engine_top_level_reference_is_not_misinterpreted_as_fit_reference(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(
            tmp_path,
            "one",
            [_rmsd_spec(fit={"group": "Backbone"}, reference="first_frame")],
        ),
        "two": _metric_dataset(
            tmp_path,
            "two",
            [_rmsd_spec(fit={"group": "Backbone"}, reference="average_structure")],
        ),
    }

    result = ComparisonEngine(_request(tmp_path), datasets).compare_all()[0]

    assert result.status == "ok"


def test_atomic_summary_write_failure_removes_temp_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec()])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec()])
    request = _request(tmp_path)
    engine = ComparisonEngine(request, {"one": reference, "two": comparator})
    results = engine.compare_all()

    def fail_replace(_src: object, _dst: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(comparison_module.os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        engine.write_summary(results)

    assert not (request.output_root / "comparison_summary.json").exists()
    assert not list(request.output_root.glob(".comparison_summary.json.*.tmp"))


def test_run_cancellation_after_request_publish_stops_later_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec()])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec()])
    original_replace = comparison_module.os.replace
    replace_count = 0
    cancelled = False

    def replace_then_cancel(src: object, dst: object) -> None:
        nonlocal replace_count, cancelled
        original_replace(src, dst)
        replace_count += 1
        if str(dst).endswith("comparison_request.json"):
            cancelled = True

    def is_cancelled() -> bool:
        return cancelled

    monkeypatch.setattr(comparison_module.os, "replace", replace_then_cancel)
    request = _request(tmp_path)
    engine = ComparisonEngine(request, {"one": reference, "two": comparator}, cancelled=is_cancelled)

    with pytest.raises(ComparisonCancelled):
        engine.run()

    assert replace_count == 1
    assert (request.output_root / "comparison_request.json").exists()
    assert not (request.output_root / "comparison_summary.json").exists()
    assert not (request.output_root / "comparison_summary.csv").exists()


def test_engine_progress_is_monotonic_and_cancellation_stops_before_outputs(tmp_path: Path) -> None:
    datasets = {
        "one": _metric_dataset(tmp_path, "one", [_rmsd_spec()]),
        "two": _metric_dataset(tmp_path, "two", [_rmsd_spec()]),
    }
    fractions: list[float] = []

    def progress(_message: str, fraction: float) -> None:
        fractions.append(fraction)

    def cancelled() -> bool:
        return len(fractions) >= 2

    engine = ComparisonEngine(_request(tmp_path), datasets, progress=progress, cancelled=cancelled)

    with pytest.raises(ComparisonCancelled):
        engine.run()

    assert fractions == sorted(fractions)
    assert all(0.0 <= fraction <= 1.0 for fraction in fractions)
    assert not (_request(tmp_path).output_root / "comparison_summary.json").exists()
    assert not (_request(tmp_path).output_root / "comparison_summary.csv").exists()


def test_engine_writes_json_csv_without_absolute_paths_or_dataset_mutation(tmp_path: Path) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(y=[1.0, 2.0, 3.0])])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])])
    sentinels = {
        path: path.read_text(encoding="utf-8")
        for dataset in (reference, comparator)
        for path in (dataset.output_dir / "analysis").glob("sentinel.txt")
    }
    sentinels.update(
        {
            path: path.read_text(encoding="utf-8")
            for dataset in (reference, comparator)
            for directory in ("data", "figures")
            for path in (dataset.output_dir / directory).glob("sentinel.txt")
        },
    )
    request = _request(tmp_path)
    engine = ComparisonEngine(request, {"one": reference, "two": comparator})

    run_result = engine.run()

    assert run_result.status == "succeeded"
    assert run_result.summary_path == request.output_root / "comparison_summary.json"
    assert run_result.csv_path == request.output_root / "comparison_summary.csv"
    assert run_result.report_path == request.output_root / "report" / "comparison_report.html"
    assert run_result.report_path.is_file()
    assert "rmsd:receptor_backbone::two" in run_result.plot_manifest
    assert "summary" in run_result.plot_manifest
    request_json = json.loads((request.output_root / "comparison_request.json").read_text(encoding="utf-8"))
    payload = json.loads(run_result.summary_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["request"]["reference_dataset_id"] == "one"
    assert payload["reference"]["dataset_id"] == "one"
    assert [item["dataset_id"] for item in payload["comparators"]] == ["two"]
    assert payload["metrics"]["rmsd:receptor_backbone"][0]["status"] == "ok"
    assert payload["limitations"]
    assert request_json["output_root"] == "."

    csv_lines = run_result.csv_path.read_text(encoding="utf-8", newline="")
    rows = list(csv.reader(csv_lines.splitlines()))
    assert rows[0] == [
        "metric",
        "target",
        "output_kind",
        "unit",
        "reference_dataset",
        "comparator_dataset",
        "reference_mean",
        "comparator_mean",
        "difference",
        "percentage_change",
        "reference_sd",
        "comparator_sd",
        "reference_median",
        "comparator_median",
        "ci95_reference",
        "ci95_comparator",
        "status",
        "warning",
    ]
    assert rows[1][0:6] == ["rmsd", "receptor_backbone", "", "nm", "one", "two"]
    assert json.loads(rows[1][14])
    assert json.loads(rows[1][15])
    combined = json.dumps(payload, ensure_ascii=False) + csv_lines
    assert str(request.output_root.resolve(strict=False)) not in combined
    assert str(reference.output_dir.resolve(strict=False)) not in combined
    assert str(comparator.output_dir.resolve(strict=False)) not in combined
    for path, before in sentinels.items():
        assert path.read_text(encoding="utf-8") == before


def test_engine_plot_failure_is_a_warning_and_report_still_uses_numeric_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(y=[1.0, 2.0, 3.0])])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])])
    request = _request(tmp_path)

    def fail_plot(*args, **kwargs):
        raise OSError("injected renderer failure")

    monkeypatch.setattr(
        "analysis.comparison_plotting.render_metric_comparison", fail_plot
    )
    run_result = ComparisonEngine(
        request, {"one": reference, "two": comparator}
    ).run()

    assert run_result.summary_path.is_file()
    assert run_result.csv_path.is_file()
    assert run_result.report_path.is_file()
    assert any("injected renderer failure" in warning for warning in run_result.warnings)


def test_engine_report_failure_is_a_warning_without_corrupting_json_csv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = _metric_dataset(tmp_path, "one", [_rmsd_spec(y=[1.0, 2.0, 3.0])])
    comparator = _metric_dataset(tmp_path, "two", [_rmsd_spec(y=[2.0, 3.0, 4.0])])
    request = _request(tmp_path)

    def fail_report(*args, **kwargs):
        raise OSError("injected report failure")

    monkeypatch.setattr(
        "analysis.comparison_reporting.write_comparison_report", fail_report
    )
    run_result = ComparisonEngine(
        request, {"one": reference, "two": comparator}
    ).run()

    assert json.loads(run_result.summary_path.read_text(encoding="utf-8"))["metrics"]
    assert run_result.csv_path.read_text(encoding="utf-8").startswith("metric,target")
    assert run_result.report_path is None
    assert any("injected report failure" in warning for warning in run_result.warnings)
