"""Trusted-source adapter and exact v0.6.13 comparison equivalence."""

import csv
import json
from dataclasses import replace
from pathlib import Path

import pytest

import analysis.comparison as comparison
from analysis.comparison import ComparisonEngine, ComparisonRequest, discover_metric_sources
from analysis.result_model import AnalysisStatus
from test_analysis_comparison_v0613 import (
    _metric_dataset, _publish_trusted_summary, _publish_fixture_bundle, _request, _rmsd_spec, _rmsf_spec,
)


RERUN = "Re-run this dataset with AutoGMX v0.6.14 or later before trusted comparison."


def trusted(tmp_path, name="one", status=AnalysisStatus.SUCCESS):
    dataset = _metric_dataset(tmp_path, name, [_rmsd_spec()], trusted=False)
    run, results, manifest = _publish_trusted_summary(dataset.output_dir, status=status)
    return dataset, run, results[0], manifest.artifacts[0] if manifest.artifacts else None


@pytest.mark.parametrize("status", [AnalysisStatus.SUCCESS, AnalysisStatus.WARNING])
def test_trusted_sources_include_registered_lineage_not_raw_summary(tmp_path, status):
    dataset, run, result, artifact = trusted(tmp_path, status=status)
    # This unregistered file and optional old summary path cannot redirect a result.
    decoy = dataset.output_dir / "decoy.xvg"
    decoy.write_text('0 999\n1 999\n', encoding="utf-8")
    old_summary = dataset.output_dir / "old_summary.json"
    old_summary.write_text("{}", encoding="utf-8")
    dataset = replace(dataset, summary_path=old_summary)
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.series.y == (1., 2., 3.)
    assert source.provenance["status"] == "ok"
    assert source.provenance["run_id"] == run.run_id
    assert source.provenance["execution_id"] == run.execution_id
    assert source.provenance["result_key"] == result.key
    assert source.provenance["artifact_id"] == artifact.artifact_id
    assert source.provenance["artifact_sha256"] == artifact.sha256
    assert source.provenance["metric_definition"] == "rmsd"
    assert source.provenance["unit"] == "nm"
    assert source.provenance["warnings"] == [w.to_dict() for w in result.warnings]


@pytest.mark.parametrize("status", [AnalysisStatus.FAILED, AnalysisStatus.BLOCKED,
                                    AnalysisStatus.SUSPECT, AnalysisStatus.INVALID])
def test_non_interpretable_result_never_loads_series_or_comparison_numbers(tmp_path, monkeypatch, status):
    reference, *_ = trusted(tmp_path, "one")
    dataset, _, result, _ = trusted(tmp_path, "two", status)
    def forbidden(*_, **__):
        pytest.fail("non-interpretable XVG must not be parsed")
    monkeypatch.setattr(comparison, "read_xvg_text", forbidden)
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.provenance["trust_status"] == status.value
    assert source.provenance["result_key"] == result.key
    assert not source.series.y
    monkeypatch.undo()
    row, = ComparisonEngine(_request(tmp_path), {"one": reference, "two": dataset}).compare_all()
    assert row.status != "ok"
    assert all(getattr(row, field) is None for field in (
        "reference_mean", "comparator_mean", "difference", "percentage_change",
        "ci95_reference", "ci95_comparator", "reference_sd", "comparator_sd"))


def test_legacy_is_diagnostic_and_cannot_enter_strict_comparison(tmp_path):
    reference, *_ = trusted(tmp_path, "one")
    legacy = _metric_dataset(tmp_path, "two", [_rmsd_spec()], trusted=False)
    source, = discover_metric_sources(legacy, ["rmsd"]).values()
    assert source.provenance["status"] == "legacy_unverified"
    assert source.provenance["warning"] == RERUN
    assert not source.series.y
    request = replace(_request(tmp_path), metrics=("rmsd",))
    row, = ComparisonEngine(request, {"one": reference, "two": legacy}).compare_all()
    assert row.status == "legacy_unverified"
    assert row.difference is None and RERUN in row.warning


@pytest.mark.parametrize("damage", ["manifest", "artifact", "mirror"])
def test_invalid_new_publication_never_falls_back_to_summary(tmp_path, monkeypatch, damage):
    dataset, *_ = trusted(tmp_path)
    path = {"manifest": "manifest/artifact_manifest.json",
            "artifact": "rmsd/rmsd_receptor_backbone.xvg",
            "mirror": "results/analysis_results.json"}[damage]
    (dataset.output_dir / path).write_text("corrupt", encoding="utf-8")
    monkeypatch.setattr(comparison, "read_xvg_text", lambda *_, **__: pytest.fail("must fail closed"))
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.provenance["status"] == "invalid"
    assert not source.series.y


def test_explicit_snapshot_path_cannot_bypass_current_manifest(tmp_path):
    dataset, *_ = trusted(tmp_path)
    dataset = replace(dataset, result_snapshot_path=dataset.output_dir / "results/analysis_results.json")
    assert next(iter(discover_metric_sources(dataset, ["rmsd"]).values())).series.y
    other = dataset.output_dir / "stale.json"
    other.write_text("{}", encoding="utf-8")
    source, = discover_metric_sources(replace(dataset, result_snapshot_path=other), ["rmsd"]).values()
    assert source.provenance["status"] == "invalid" and not source.series.y


def test_warning_and_source_identity_reach_summary_csv_and_report(tmp_path):
    one, run_one, *_ = trusted(tmp_path, "one")
    two, run_two, *_ = trusted(tmp_path, "two", AnalysisStatus.WARNING)
    engine = ComparisonEngine(_request(tmp_path), {"one": one, "two": two})
    rows = engine.compare_all()
    assert rows[0].status == "ok" and rows[0].difference == 0
    payload = json.loads(engine.write_summary(rows).read_text(encoding="utf-8"))
    with engine.write_csv(rows).open(encoding="utf-8", newline="") as stream:
        csv_row, = csv.DictReader(stream)
    assert "recorded source warning" in csv_row["warning"]
    assert run_one.run_id in csv_row["warning"] and run_two.run_id in csv_row["warning"]
    assert payload["metrics"]["rmsd:receptor_backbone"][0]["metadata"]["provenance"]["reference"]["run_id"] == run_one.run_id
    from analysis.comparison_reporting import write_comparison_report
    text = write_comparison_report(engine.request.output_root, payload, {}).read_text(encoding="utf-8")
    assert run_one.run_id in text and run_two.execution_id in text
    assert "recorded source warning" in text


def test_v0613_csv_and_alignment_exact_fixture(tmp_path):
    datasets = {}
    for name, values in (("one", [1., 2., 3.]), ("two", [2., 3., 4.])):
        dataset = _metric_dataset(tmp_path, name, [_rmsd_spec(y=values), _rmsf_spec(y=[x/10 for x in values])])
        _publish_trusted_summary(dataset.output_dir)
        datasets[name] = dataset
    engine = ComparisonEngine(_request(tmp_path), datasets)
    rows = engine.compare_all()
    # Captured from the unmodified v0.6.13 implementation before Task 11.
    expected = (
        b'metric,target,output_kind,unit,reference_dataset,comparator_dataset,reference_mean,comparator_mean,difference,percentage_change,reference_sd,comparator_sd,reference_median,comparator_median,ci95_reference,ci95_comparator,status,warning\n'
        b'rmsd,receptor_backbone,,nm,one,two,2.0,3.0,1.0,50.0,1.0,1.0,2.0,3.0,"[1.3333333333333333,2.6666666666666665]","[2.3333333333333335,3.6666666666666665]",ok,\n'
        b'rmsf,receptor_residue,,nm,one,two,0.19999999999999998,0.3,0.1,50.000000000000014,0.09999999999999999,0.1,0.2,0.3,"[0.13333333333333333,0.26666666666666666]","[0.2333333333333333,0.3666666666666667]",ok,\n'
    )
    # Lineage is deliberately added only to the existing warning column.
    from io import StringIO
    actual_rows = list(csv.reader(engine.write_csv(rows).read_text(encoding="utf-8").splitlines()))
    for row in actual_rows[1:]:
        row[-1] = ""
    output = StringIO(newline="")
    csv.writer(output, lineterminator="\n").writerows(actual_rows)
    assert output.getvalue().encode() == expected
    assert rows[0].aligned_time_ns == (0., .001, .002)
    assert rows[0].difference_series == (1., 1., 1.)
    assert rows[1].aligned_time_ns == (1., 2., 3.)
    assert rows[1].difference_series == (.1, .09999999999999998, .10000000000000003)


def test_real_adapter_uses_only_verified_registered_summary_metadata(tmp_path):
    from analysis.legacy_result_adapter import adapt_current_analysis
    dataset = _metric_dataset(tmp_path, "one", [_rmsd_spec()], trusted=False)
    summary = json.loads(dataset.summary_path.read_text(encoding="utf-8"))
    for outcome in summary["analysis_outcomes"]:
        for raw in outcome["outputs"]:
            trace = summary["provenance"][raw]
            trace.update(output=raw, status="produced",
                         outcome_id=f"{outcome['analysis']}:{outcome['target']}")
    for name in ("fixture.tpr", "fixture.xtc"):
        (dataset.output_dir / name).write_bytes((dataset.output_dir.name + name).encode())
    from analysis.provenance import build_run_provenance
    run = build_run_provenance(
        root=dataset.output_dir, project_id="comparison-fixture", workflow_version="0.6.14",
        analysis_version="0.6.14", tpr=Path("fixture.tpr"),
        source_trajectory=Path("fixture.xtc"), analysis_trajectory=Path("fixture.xtc"),
        system_atom_count=10, object_registry={}, execution_id="fixture-" + dataset.output_dir.name,
    )
    draft = adapt_current_analysis(dataset.output_dir, standard=summary, provenance=run)
    snapshot = draft.freeze()
    assert snapshot.results[0].status is AnalysisStatus.SUCCESS
    assert "provenance" not in snapshot.results[0].details["figure_analysis"]
    # Add the decoy only to the pre-publication summary.  The frozen numerical
    # registry remains the original trusted result and cannot be redirected by
    # this extra raw output.
    decoy = dataset.output_dir / "rmsd/decoy.xvg"
    decoy.write_text('0 999\n1 999\n', encoding="utf-8")
    summary["analysis_outcomes"].append(dict(analysis="rmsd", target="decoy",
                                            status="produced", outputs=["rmsd/decoy.xvg"]))
    _publish_fixture_bundle(dataset.output_dir, run, draft.artifacts, snapshot.results, summary)
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.series.y == (1., 2., 3.)
    original = next(iter(summary["provenance"].values()))
    for field in ("selection", "fit", "parameters", "reference", "metric", "unit"):
        assert source.provenance[field] == original[field]
    assert source.provenance["run_id"] == run.run_id
    assert source.provenance["result_key"] == snapshot.results[0].key
    # Once a registered control is damaged, metadata and numbers both fail closed.
    dataset.summary_path.write_text("{}", encoding="utf-8")
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.provenance["status"] == "invalid" and not source.series.y


@pytest.mark.parametrize("changed", ["xvg", "summary"])
def test_consumed_bytes_replaced_after_publication_verification_fail_closed(tmp_path, monkeypatch, changed):
    dataset, *_ = trusted(tmp_path, "one")
    comparator, *_ = trusted(tmp_path, "two")
    safe_source, = discover_metric_sources(comparator, ["rmsd"]).values()
    original_verify = comparison._verified_publication
    replaced = []

    def verify_then_replace(root):
        publication = original_verify(root)
        if changed == "xvg":
            path = dataset.output_dir / "rmsd/rmsd_receptor_backbone.xvg"
            original = path.read_bytes()
            replacement = original.replace(b"1.0", b"9.0")
        else:
            path = dataset.summary_path
            original = path.read_bytes()
            replacement = original.replace(b'"measure": "receptor_backbone"',
                                           b'"measure": "UNTRUSTED_MEASURE"')
            json.loads(replacement)  # Replacement remains valid JSON.
        assert replacement != original and len(replacement) == len(original)
        path.write_bytes(replacement)
        replaced.append(changed)
        return publication

    monkeypatch.setattr(comparison, "_verified_publication", verify_then_replace)
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert replaced == [changed]
    assert source.provenance["status"] != "ok"
    assert not source.series.x and not source.series.y
    assert "UNTRUSTED_MEASURE" not in str(source.provenance)
    result = ComparisonEngine(_request(tmp_path), {"one": dataset, "two": comparator}).compare_metric(
        source, safe_source, "one", "two")
    assert result.status != "ok"
    assert result.reference_mean is None and result.comparator_mean is None
    assert result.difference is None and result.percentage_change is None


def test_xvg_path_and_verified_text_parser_reports_scientific_diagnostics(tmp_path):
    from analysis.plotting import read_xvg, read_xvg_text
    path = tmp_path / "reader.xvg"
    content = (b'@ title "fixture"\r\n@ xaxis  label "Time (ps)"\r\n'
               b'@ yaxis  label "RMSD (nm)"\r\n@ s0 legend "first"\r\n'
               b'# ignored\r\n&\r\n0 1 7\r\n1 2\r\ninvalid\r\n2 nan inf\r\n')
    path.write_bytes(content)
    # File and text entry points share the strict parser and diagnostics.
    assert repr(read_xvg(path)) == repr(read_xvg_text(content.decode("utf-8", errors="replace"), source=path))
    parsed = read_xvg(path)
    assert parsed["columns"][0] == [0., 2.]
    assert parsed["columns"][1][0] == 1.0
    assert parsed["columns"][1][1] != parsed["columns"][1][1]
    assert parsed["diagnostics"]["rejected_row_count"] == 2
    assert len(parsed["diagnostics"]["nonfinite_values"]) == 2
    assert {item["reason"] for item in parsed["diagnostics"]["rejected_rows"]} == {
        "MALFORMED_XVG_ROW", "RAGGED_XVG_COLUMNS",
    }
    assert parsed["xlabel"] == "Time (ps)" and parsed["ylabel"] == "RMSD (nm)"
    assert parsed["title"] == "fixture" and parsed["legends"] == {0: "first"}


def test_publication_identity_change_during_consumption_discards_all_sources(tmp_path, monkeypatch):
    dataset, *_ = trusted(tmp_path)
    original_parse = comparison.read_xvg_text

    def parse_then_replace_manifest(text, *, source):
        parsed = original_parse(text, source=source)
        path = dataset.output_dir / "manifest/artifact_manifest.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["publication_state"] = "invalid"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return parsed

    monkeypatch.setattr(comparison, "read_xvg_text", parse_then_replace_manifest)
    source, = discover_metric_sources(dataset, ["rmsd"]).values()
    assert source.provenance["status"] == "invalid"
    assert not source.series.y
    assert "publication changed" in source.provenance["warning"]
