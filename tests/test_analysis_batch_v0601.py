"""Pure-logic contracts for serial analysis batches and their reports."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from analysis.batch_analysis import (
    AnalysisBatchState,
    BatchItemStatus,
    BatchRunItem,
    write_batch_report_atomic,
    write_batch_summary_atomic,
)


def _items(tmp_path: Path) -> tuple[BatchRunItem, ...]:
    return (
        BatchRunItem("one", "one", tmp_path / "01_one"),
        BatchRunItem("two", "two", tmp_path / "02_two"),
    )


def _completed_state(
    tmp_path: Path,
    *,
    label: str = "one",
) -> AnalysisBatchState:
    state = AnalysisBatchState.create(
        (BatchRunItem("one", label, tmp_path / "01_one"),),
    )
    assert state.begin_next() is not None
    state.finish_current(BatchItemStatus.SUCCEEDED)
    return state


def _assert_aware_iso(value: str | None) -> None:
    assert value is not None
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() is not None


def test_failure_records_and_advances_to_next_item(tmp_path: Path) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))

    first = state.begin_next()
    assert first is not None
    assert first.dataset_id == "one"
    state.finish_current(BatchItemStatus.FAILED, "boom")
    second = state.begin_next()
    assert second is not None
    assert second.dataset_id == "two"
    state.finish_current(BatchItemStatus.SUCCEEDED)

    assert [row.status for row in state.records] == [
        BatchItemStatus.FAILED,
        BatchItemStatus.SUCCEEDED,
    ]
    assert [row.dataset_id for row in state.records] == ["one", "two"]
    assert state.records[0].message == "boom"
    for record in state.records:
        _assert_aware_iso(record.started_at)
        _assert_aware_iso(record.finished_at)


def test_create_rejects_duplicate_dataset_ids(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="dataset ID"):
        AnalysisBatchState.create(
            (
                BatchRunItem("same", "one", tmp_path / "01_one"),
                BatchRunItem("same", "two", tmp_path / "02_two"),
            ),
        )


def test_create_rejects_duplicate_resolved_output_directories(
    tmp_path: Path,
) -> None:
    first = tmp_path / "output"
    equivalent = tmp_path / "child" / ".." / "output"

    with pytest.raises(ValueError, match="output director"):
        AnalysisBatchState.create(
            (
                BatchRunItem("one", "one", first),
                BatchRunItem("two", "two", equivalent),
            ),
        )


def test_begin_next_refuses_to_overlap_running_items(tmp_path: Path) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))
    state.begin_next()

    with pytest.raises(RuntimeError, match="running"):
        state.begin_next()


@pytest.mark.parametrize(
    "status",
    [BatchItemStatus.PENDING, BatchItemStatus.RUNNING, BatchItemStatus.SKIPPED],
)
def test_finish_current_rejects_nonterminal_status(
    tmp_path: Path,
    status: BatchItemStatus,
) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))
    state.begin_next()

    with pytest.raises(ValueError, match="terminal"):
        state.finish_current(status)


def test_finish_current_requires_a_running_item(tmp_path: Path) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))

    with pytest.raises(RuntimeError, match="running"):
        state.finish_current(BatchItemStatus.SUCCEEDED)


def test_user_stop_prevents_next_item(tmp_path: Path) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))
    state.begin_next()
    state.request_stop()

    assert state.records[0].status is BatchItemStatus.RUNNING
    assert state.records[1].status is BatchItemStatus.SKIPPED
    assert state.records[1].started_at is None
    _assert_aware_iso(state.records[1].finished_at)
    state.finish_current(BatchItemStatus.CANCELLED, "user stop")

    assert state.begin_next() is None
    assert state.skipped_dataset_ids == ("two",)


def test_stop_before_start_skips_every_item_in_original_order(
    tmp_path: Path,
) -> None:
    state = AnalysisBatchState.create(_items(tmp_path))

    state.request_stop()

    assert state.begin_next() is None
    assert state.skipped_dataset_ids == ("one", "two")
    assert [row.status for row in state.records] == [
        BatchItemStatus.SKIPPED,
        BatchItemStatus.SKIPPED,
    ]


def test_atomic_summary_contains_inputs_selections_and_status(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    path = write_batch_summary_atomic(
        tmp_path,
        state,
        item_details={
            "one": {
                "inputs": {"topology": Path("md.tpr")},
                "selected_keys": ("residue:1",),
            },
        },
    )

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["counts"] == {
        "succeeded": 1,
        "failed": 0,
        "cancelled": 0,
        "skipped": 0,
    }
    assert payload["items"][0]["inputs"] == {"topology": "md.tpr"}
    assert payload["items"][0]["selected_keys"] == ["residue:1"]
    assert payload["items"][0]["status"] == "succeeded"
    _assert_aware_iso(payload["generated_at"])
    assert not (tmp_path / "batch_analysis_summary.json.tmp").exists()


def test_atomic_summary_keeps_previous_file_when_replace_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis import batch_analysis

    destination = tmp_path / "batch_analysis_summary.json"
    destination.write_text("old", encoding="utf-8")
    state = _completed_state(tmp_path)

    def fail_replace(source: object, target: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(batch_analysis.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        write_batch_summary_atomic(tmp_path, state, {})

    assert destination.read_text(encoding="utf-8") == "old"
    assert not (tmp_path / "batch_analysis_summary.json.tmp").exists()


def test_html_report_matches_json_and_uses_relative_report_links(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    item_report = tmp_path / "01_one" / "analysis" / "report.html"
    item_report.parent.mkdir(parents=True)
    item_report.write_text("<html>one</html>", encoding="utf-8")
    manifest = tmp_path / "01_one" / "big_thesis_plots" / (
        "big_thesis_plot_manifest.json"
    )
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    details = {
        "one": {
            "inputs": {"topology": "md.tpr", "trajectory": "md.xtc"},
            "selected_keys": ["residue:1"],
            "report_html": str(item_report),
            "multimer_mode": True,
            "detected_protein_chain_count": 2,
            "multimer_detection_source": "tpr-auto",
            "aggregate_group": "Multimer_Aggregate",
            "multimer_aggregate_fingerprint": "a" * 64,
            "pbc_pipeline": (
                "whole -> cluster(Multimer_Aggregate) -> mol-center -> "
                "rot+trans fit"
            ),
            "big_thesis_status": "complete",
            "big_thesis_plot_count": 8,
            "big_thesis_manifest": str(manifest),
            "big_thesis_directory": str(manifest.parent),
        },
    }

    json_path = write_batch_summary_atomic(tmp_path, state, details)
    path = write_batch_report_atomic(tmp_path, state, details)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    html = path.read_text(encoding="utf-8")

    assert f"成功 {payload['counts']['succeeded']}" in html
    assert f"失败 {payload['counts']['failed']}" in html
    assert f"取消 {payload['counts']['cancelled']}" in html
    assert f"跳过 {payload['counts']['skipped']}" in html
    assert "residue:1" in html
    item = payload["items"][0]
    assert item["multimer_mode"] is True
    assert item["detected_protein_chain_count"] == 2
    assert item["aggregate_group"] == "Multimer_Aggregate"
    assert item["multimer_aggregate_fingerprint"] == "a" * 64
    assert item["big_thesis_status"] == "complete"
    assert item["big_thesis_plot_count"] == 8
    assert "Multimer_Aggregate" in html
    assert "tpr-auto" in html
    assert "cluster(Multimer_Aggregate)" in html
    assert 'href="01_one/analysis/report.html"' in html.replace("\\", "/")
    assert "状态：complete" in html
    assert "已验证图文件：8" in html
    assert 'href="01_one/big_thesis_plots"' in html.replace("\\", "/")
    assert (
        'href="01_one/big_thesis_plots/big_thesis_plot_manifest.json"'
        in html.replace("\\", "/")
    )
    assert "<img" not in html.lower()
    assert str(tmp_path) not in html
    assert "<script" not in html.lower()
    assert "http://" not in html.lower()
    assert "https://" not in html.lower()
    assert not (tmp_path / "batch_analysis_report.html.tmp").exists()


def test_html_report_escapes_all_untrusted_fields_and_omits_missing_link(
    tmp_path: Path,
) -> None:
    attack = '<script src="https://evil.invalid/x.js">alert(1)</script>'
    state = AnalysisBatchState.create(
        (BatchRunItem("one", attack, tmp_path / "01_one"),),
    )
    state.begin_next()
    state.finish_current(BatchItemStatus.FAILED, attack)
    missing = tmp_path / "01_one" / "missing.html"

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {
            "one": {
                "inputs": {attack: attack},
                "selected_keys": [attack],
                "report_html": str(missing),
            },
        },
    )
    html = path.read_text(encoding="utf-8")

    assert "<script" not in html.lower()
    assert "&lt;script" in html
    assert "missing.html</a>" not in html
    assert 'href="https://' not in html.lower()


def test_html_does_not_leak_absolute_output_root_from_untrusted_text(
    tmp_path: Path,
) -> None:
    root_text = str(tmp_path.resolve())
    state = AnalysisBatchState.create(
        (BatchRunItem("one", f"result at {root_text}", tmp_path / "01_one"),),
    )
    state.begin_next()
    state.finish_current(BatchItemStatus.FAILED, f"failed at {root_text}")

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {"one": {"inputs": {"topology": tmp_path / "md.tpr"}}},
    )

    assert root_text not in path.read_text(encoding="utf-8")


def test_report_link_is_omitted_for_symlink_even_when_target_is_internal(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    output = tmp_path / "01_one"
    output.mkdir()
    real_report = output / "real.html"
    real_report.write_text("ok", encoding="utf-8")
    linked_report = output / "linked.html"
    try:
        linked_report.symlink_to(real_report)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {"one": {"report_html": str(linked_report)}},
    )

    assert "linked.html</a>" not in path.read_text(encoding="utf-8")


def test_report_link_is_omitted_when_resolved_path_escapes_output_dir(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    outside = tmp_path / "outside.html"
    outside.write_text("outside", encoding="utf-8")

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {"one": {"report_html": str(outside)}},
    )

    html = path.read_text(encoding="utf-8")
    assert "outside.html</a>" not in html
    assert str(tmp_path) not in html


def test_big_thesis_links_are_omitted_when_paths_escape_item_output(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    manifest = outside / "big_thesis_plot_manifest.json"
    manifest.write_text("{}", encoding="utf-8")

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {
            "one": {
                "big_thesis_status": "complete",
                "big_thesis_plot_count": 4,
                "big_thesis_directory": str(outside),
                "big_thesis_manifest": str(manifest),
            },
        },
    )
    report = path.read_text(encoding="utf-8")

    assert "状态：complete" in report
    assert "已验证图文件：4" in report
    assert "打开图目录" not in report
    assert "打开图清单" not in report


def test_big_thesis_links_are_omitted_for_linked_directory(
    tmp_path: Path,
) -> None:
    state = _completed_state(tmp_path)
    output = tmp_path / "01_one"
    output.mkdir()
    real = output / "real"
    real.mkdir()
    (real / "big_thesis_plot_manifest.json").write_text(
        "{}", encoding="utf-8"
    )
    linked = output / "big_thesis_plots"
    try:
        linked.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation is unavailable: {exc}")

    path = write_batch_report_atomic(
        tmp_path,
        state,
        {
            "one": {
                "big_thesis_status": "complete",
                "big_thesis_plot_count": 4,
                "big_thesis_directory": str(linked),
                "big_thesis_manifest": str(
                    linked / "big_thesis_plot_manifest.json"
                ),
            },
        },
    )
    report = path.read_text(encoding="utf-8")

    assert "打开图目录" not in report
    assert "打开图清单" not in report


@pytest.mark.skipif(os.name != "nt", reason="Windows junction behavior")
def test_report_link_is_omitted_for_junction_component(tmp_path: Path) -> None:
    if not hasattr(Path, "is_junction"):
        pytest.skip("Path.is_junction is unavailable")
    state = _completed_state(tmp_path)
    output = tmp_path / "01_one"
    target = output / "real"
    target.mkdir(parents=True)
    report = target / "report.html"
    report.write_text("ok", encoding="utf-8")
    junction = output / "junction"
    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        pytest.skip("junction creation is unavailable: " + completed.stderr.strip())
    try:
        path = write_batch_report_atomic(
            tmp_path,
            state,
            {"one": {"report_html": str(junction / "report.html")}},
        )
        assert "junction/report.html</a>" not in path.read_text(encoding="utf-8")
    finally:
        os.rmdir(junction)


def test_atomic_html_keeps_previous_file_when_replace_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from analysis import batch_analysis

    destination = tmp_path / "batch_analysis_report.html"
    destination.write_text("old", encoding="utf-8")
    state = _completed_state(tmp_path)

    def fail_replace(source: object, target: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(batch_analysis.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        write_batch_report_atomic(tmp_path, state, {})

    assert destination.read_text(encoding="utf-8") == "old"
    assert not (tmp_path / "batch_analysis_report.html.tmp").exists()
