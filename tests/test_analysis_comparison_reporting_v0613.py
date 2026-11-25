from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

import pytest

import analysis.batch_analysis as batch_analysis
from analysis.batch_analysis import (
    AnalysisBatchState,
    BatchItemStatus,
    BatchRunItem,
    write_batch_report_atomic,
)
from analysis.comparison import ComparisonCancelled
from analysis.comparison_reporting import write_comparison_report


def _summary() -> dict[str, object]:
    return {
        "request": {
            "reference_dataset_id": "ref<script>alert(1)</script>",
            "comparator_dataset_ids": ["cmp-a", "cmp-b"],
        },
        "reference": {"dataset_id": "ref", "label": "Reference <A>"},
        "comparators": [
            {"dataset_id": "cmp-a", "label": "Comparator & A"},
            {"dataset_id": "cmp-b", "status": "failed"},
        ],
        "metrics": {
            "rmsd:backbone": [
                {
                    "metric": "rmsd",
                    "target": "backbone",
                    "reference_dataset": "ref",
                    "comparator_dataset": "cmp-a",
                    "reference_mean": 2.0,
                    "comparator_mean": 2.5,
                    "percentage_change": 25.0,
                    "status": "ok",
                    "warning": None,
                    "metadata": {
                        "sampling": {
                            "status": "ok",
                            "reference": {"x_grid": {"finite_count": 3}},
                            "comparator": {"x_grid": {"finite_count": 3}},
                        }
                    },
                },
                {
                    "metric": "rmsd",
                    "target": "backbone",
                    "reference_dataset": "ref",
                    "comparator_dataset": "cmp-b",
                    "status": "unavailable",
                    "warning": "missing <metric> from https://example.invalid",
                    "metadata": {"sampling": {"status": "not_executed"}},
                },
            ]
        },
        "warnings": ["one warning"],
        "limitations": ["Descriptive comparison only; no causal conclusion."],
    }


def _completed_batch(root: Path) -> tuple[AnalysisBatchState, dict[str, dict[str, object]]]:
    output = root / "01_ref"
    output.mkdir(parents=True)
    state = AnalysisBatchState.create((BatchRunItem("ref", "Reference", output),))
    assert state.begin_next() is not None
    state.finish_current(BatchItemStatus.SUCCEEDED)
    return state, {"ref": {"inputs": {}, "selected_keys": ()}}


def test_batch_report_legacy_three_argument_call_remains_compatible(tmp_path: Path) -> None:
    state, details = _completed_batch(tmp_path)

    report = write_batch_report_atomic(tmp_path, state, details)
    text = report.read_text(encoding="utf-8")

    assert report == tmp_path / "batch_analysis_report.html"
    assert "Reference" in text
    assert "Comparative Analysis" not in text


def test_batch_report_renders_safe_comparison_metadata_and_relative_link(
    tmp_path: Path,
) -> None:
    state, details = _completed_batch(tmp_path)
    comparison_report = tmp_path / "comparison" / "report" / "comparison_report.html"
    comparison_report.parent.mkdir(parents=True)
    comparison_report.write_text("comparison", encoding="utf-8")

    report = write_batch_report_atomic(
        tmp_path,
        state,
        details,
        {
            "status": "succeeded <final>",
            "reference": "ref <A>",
            "comparators": ("cmp-a", "cmp&b"),
            "report_html": comparison_report,
        },
    )
    text = report.read_text(encoding="utf-8")

    assert "Comparative Analysis" in text
    assert "Reference" in text and "ref &lt;A&gt;" in text
    assert "Comparators" in text and "cmp-a" in text and "cmp&amp;b" in text
    assert "succeeded &lt;final&gt;" in text
    assert 'href="comparison/report/comparison_report.html"' in text


@pytest.mark.parametrize("invalid_kind", ["outside", "missing", "symlink"])
def test_batch_report_omits_unsafe_comparison_links_and_redacts_external_metadata(
    tmp_path: Path,
    invalid_kind: str,
) -> None:
    state, details = _completed_batch(tmp_path / "batch")
    outside = tmp_path / "outside" / "comparison_report.html"
    outside.parent.mkdir(parents=True)
    outside.write_text("outside", encoding="utf-8")
    if invalid_kind == "outside":
        candidate = outside
    elif invalid_kind == "missing":
        candidate = tmp_path / "batch" / "comparison" / "missing.html"
    else:
        candidate = tmp_path / "batch" / "comparison" / "linked.html"
        candidate.parent.mkdir(parents=True)
        try:
            candidate.symlink_to(outside)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks are unavailable")

    report = write_batch_report_atomic(
        tmp_path / "batch",
        state,
        details,
        {
            "status": "<script>alert(1)</script>",
            "reference": f"ref https://example.invalid {outside}",
            "comparators": (r"C:\external\private\cmp.xvg", "cmp & safe"),
            "report_html": candidate,
        },
    )
    text = report.read_text(encoding="utf-8")

    assert "Comparative Analysis" in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "<script>" not in text.casefold()
    assert "https://example.invalid" not in text
    assert str(outside) not in text
    assert r"C:\external\private\cmp.xvg" not in text
    assert "cmp &amp; safe" in text
    assert "打开比较报告" not in text


def test_batch_report_omits_comparison_link_with_a_reparse_component(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state, details = _completed_batch(tmp_path)
    comparison_report = tmp_path / "comparison" / "report" / "comparison_report.html"
    comparison_report.parent.mkdir(parents=True)
    comparison_report.write_text("comparison", encoding="utf-8")
    real_check = batch_analysis._is_link_or_reparse
    monkeypatch.setattr(
        batch_analysis,
        "_is_link_or_reparse",
        lambda path: path.name == "comparison" or real_check(path),
    )

    report = write_batch_report_atomic(
        tmp_path,
        state,
        details,
        {
            "status": "succeeded",
            "reference": "ref",
            "comparators": ("cmp",),
            "report_html": comparison_report,
        },
    )

    assert "打开比较报告" not in report.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("metadata", "secrets"),
    [
        ("路径/home/user/private/result.xvg", ("/home/user/private/result.xvg",)),
        (r"路径D:\private\result.xvg", (r"D:\private\result.xvg",)),
        (
            r"共享\\server\private\report.csv",
            (r"\\server\private\report.csv",),
        ),
        (
            "链接ftp://host/private/file",
            ("ftp://host/private/file",),
        ),
        (
            "链接custom+scheme://host/private/value",
            ("custom+scheme://host/private/value",),
        ),
        ("文件file:///srv/private/report.csv", ("file:///srv/private/report.csv",)),
        (
            r"路径C:\Program Files\AutoGMX\secret.txt 正常后缀",
            (r"C:\Program", r"Files\AutoGMX\secret.txt"),
        ),
        (
            "路径/home/user/Private Results/secret.xvg 正常后缀",
            ("/home/user/Private", "Results/secret.xvg"),
        ),
        (
            r"共享\\server\private folder\secret.csv 正常后缀",
            (r"\\server\private", r"folder\secret.csv"),
        ),
        ("id/tmp", ("/tmp",)),
        ("id/home/user/private", ("/home/user/private",)),
        ("labelftp://host/private/file", ("ftp://host/private/file",)),
        (
            "labelcustom+scheme://host/private/value",
            ("custom+scheme://host/private/value",),
        ),
    ],
)
def test_batch_report_structurally_redacts_cross_platform_paths_and_real_uris(
    tmp_path: Path,
    metadata: str,
    secrets: tuple[str, ...],
) -> None:
    state, details = _completed_batch(tmp_path)
    report_path = tmp_path / "comparison" / "report.html"
    report_path.parent.mkdir()
    report_path.write_text("ok", encoding="utf-8")

    report = write_batch_report_atomic(
        tmp_path,
        state,
        details,
        {
            "status": "完成 <安全>",
            "reference": metadata,
            "comparators": ("比较组 & A",),
            "report_html": report_path,
        },
    )
    text = report.read_text(encoding="utf-8")

    assert all(secret not in text for secret in secrets)
    assert "比较组 &amp; A" in text
    assert "完成 &lt;安全&gt;" in text
    assert "[redacted]" in text


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ("sample:control", "sample:control"),
        ("ratio 1:2", "ratio 1:2"),
        ("time 12:30", "time 12:30"),
        ("groups A/B", "groups A/B"),
        ("groups A/B/C", "groups A/B/C"),
        ("mailto:private@example.invalid", "mailto:private@example.invalid"),
        ("</script>", "&lt;/script&gt;"),
        ("正常中文标签", "正常中文标签"),
    ],
)
def test_batch_report_preserves_normal_colon_ratio_html_and_chinese_text(
    tmp_path: Path,
    metadata: str,
    expected: str,
) -> None:
    state, details = _completed_batch(tmp_path)
    report_path = tmp_path / "comparison" / "report.html"
    report_path.parent.mkdir()
    report_path.write_text("ok", encoding="utf-8")

    report = write_batch_report_atomic(
        tmp_path,
        state,
        details,
        {
            "status": metadata,
            "reference": metadata,
            "comparators": (metadata,),
            "report_html": report_path,
        },
    )
    text = report.read_text(encoding="utf-8")

    assert expected in text
    assert "[redacted]" not in text


def test_analysis_page_rewrites_completed_batch_report_only_after_comparison_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from analysis.comparison import ComparisonRequest
    from app.gui import main_window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_: None)
    page = main_window.AnalysisPage()
    root = tmp_path / "batch"
    state, details = _completed_batch(root)
    page._completed_batch_state = state
    page._completed_batch_item_details = MappingProxyType(
        {key: MappingProxyType(dict(value)) for key, value in details.items()}
    )
    page._completed_batch_records = tuple(state.records)
    page._completed_batch_root = root
    page._pending_comparison_request = ComparisonRequest(
        "ref", ("cmp-a",), ("rmsd",), root / "comparison"
    )
    page._comparison_status = "running"
    page._comparison_terminal_seen = False
    comparison_report = root / "comparison" / "report" / "comparison_report.html"
    comparison_report.parent.mkdir(parents=True)
    comparison_report.write_text("comparison", encoding="utf-8")
    calls: list[tuple[object, object, object, object]] = []

    def capture(*args):
        calls.append(args)
        return root / "batch_analysis_report.html"

    monkeypatch.setattr(main_window, "write_batch_report_atomic", capture)
    before = tuple(record.status for record in page._completed_batch_records)
    page._on_comparison_finished(
        {"status": "succeeded", "report_path": comparison_report},
        page._comparison_generation,
    )

    assert len(calls) == 1
    assert calls[0][:3] == (root, state, page._completed_batch_item_details)
    assert calls[0][3] == {
        "status": "succeeded",
        "reference": "ref",
        "comparators": ("cmp-a",),
        "report_html": comparison_report.resolve(),
    }
    assert tuple(record.status for record in page._completed_batch_records) == before
    page._analysis_eta_timer.stop()
    page.deleteLater()
    del app


@pytest.mark.parametrize(
    "invalid_kind",
    [
        "missing", "outside", "directory", "symlink",
        "unsafe-component", "payload-failed",
    ],
)
def test_analysis_page_finished_requires_explicit_success_and_safe_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    invalid_kind: str,
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from analysis.comparison import ComparisonRequest
    from app.gui import main_window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_: None)
    page = main_window.AnalysisPage()
    root = tmp_path / "batch"
    state, details = _completed_batch(root)
    page._completed_batch_state = state
    page._completed_batch_item_details = MappingProxyType(details)
    page._completed_batch_records = tuple(state.records)
    page._completed_batch_root = root
    page._pending_comparison_request = ComparisonRequest(
        "ref", ("cmp",), ("rmsd",), root / "comparison"
    )
    page._comparison_status = "running"
    page._comparison_terminal_seen = False
    safe = root / "comparison" / "report" / "comparison_report.html"
    safe.parent.mkdir(parents=True)
    safe.write_text("ok", encoding="utf-8")
    if invalid_kind == "missing":
        candidate = safe.with_name("missing.html")
    elif invalid_kind == "outside":
        candidate = tmp_path / "outside.html"
        candidate.write_text("outside", encoding="utf-8")
    elif invalid_kind == "directory":
        candidate = safe.parent
    elif invalid_kind == "symlink":
        candidate = safe.with_name("linked.html")
        try:
            candidate.symlink_to(safe)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks are unavailable")
    else:
        candidate = safe
    if invalid_kind == "unsafe-component":
        monkeypatch.setattr(page, "_safe_contained_regular_file", lambda *_: None)
    monkeypatch.setattr(
        main_window,
        "write_batch_report_atomic",
        lambda *args: pytest.fail("unsafe finished payload must not rewrite Batch HTML"),
    )
    before = tuple(record.status for record in page._completed_batch_records)
    batch_report = write_batch_report_atomic(root, state, details)
    page._completed_batch_report = batch_report

    page._on_comparison_finished(
        {
            "status": "failed" if invalid_kind == "payload-failed" else "succeeded",
            "report_path": candidate,
        },
        page._comparison_generation,
    )

    assert page._comparison_status == "failed"
    assert page._completed_comparison_report is None
    assert not page.open_comparison_report_button.isEnabled()
    assert "不可用" in page.stage_label.text()
    batch_text = batch_report.read_text(encoding="utf-8")
    assert "Comparative Analysis" not in batch_text
    assert "打开比较报告" not in batch_text
    assert tuple(record.status for record in page._completed_batch_records) == before
    page._analysis_eta_timer.stop()
    page.deleteLater()
    del app


@pytest.mark.parametrize("imported", [False, True])
def test_analysis_page_batch_report_writer_error_prevents_success_terminal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    imported: bool,
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from analysis.comparison import ComparisonRequest
    from app.gui import main_window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_: None)
    page = main_window.AnalysisPage()
    root = tmp_path / "batch"
    state, details = _completed_batch(root)
    page._completed_batch_state = state
    page._completed_batch_item_details = MappingProxyType(details)
    page._completed_batch_records = tuple(state.records)
    page._completed_batch_root = root
    if imported:
        page._imported_comparison_batch = (root, {})
    page._pending_comparison_request = ComparisonRequest(
        "ref", ("cmp",), ("rmsd",), root / "comparison"
    )
    page._comparison_status = "running"
    page._comparison_terminal_seen = False
    report = root / "comparison" / "report.html"
    report.parent.mkdir(parents=True)
    report.write_text("ok", encoding="utf-8")
    before = tuple(record.status for record in page._completed_batch_records)
    monkeypatch.setattr(
        main_window,
        "write_batch_report_atomic",
        lambda *args: (_ for _ in ()).throw(OSError("write failed")),
    )

    page._on_comparison_finished(
        {"status": "succeeded", "report_path": report},
        page._comparison_generation,
    )

    if imported:
        assert page._comparison_status == "succeeded"
        assert page._completed_comparison_report == report.resolve()
        assert page.open_comparison_report_button.isEnabled()
    else:
        assert page._comparison_status == "failed"
        assert page._completed_comparison_report is None
        assert not page.open_comparison_report_button.isEnabled()
    assert tuple(record.status for record in page._completed_batch_records) == before
    page._analysis_eta_timer.stop()
    page.deleteLater()
    del app


@pytest.mark.parametrize("terminal", ["failed", "cancelled"])
def test_analysis_page_does_not_add_comparison_link_for_unsuccessful_terminal_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    terminal: str,
) -> None:
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from app.gui import main_window

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(main_window.QTimer, "singleShot", lambda *_: None)
    page = main_window.AnalysisPage()
    monkeypatch.setattr(
        main_window,
        "write_batch_report_atomic",
        lambda *args: pytest.fail("unsuccessful Comparison must not rewrite Batch HTML"),
    )
    page._comparison_status = "running"
    page._comparison_terminal_seen = False
    callback = (
        page._on_comparison_failed if terminal == "failed"
        else page._on_comparison_cancelled
    )
    callback("terminal", page._comparison_generation)
    assert page._comparison_status == terminal
    page._analysis_eta_timer.stop()
    page.deleteLater()
    del app


def test_report_is_self_contained_escaped_and_uses_only_safe_relative_links(
    tmp_path: Path,
) -> None:
    output_root = tmp_path / "batch-secret" / "comparison"
    good = output_root / "rmsd" / "backbone" / "overlay_cmp-a.png"
    good.parent.mkdir(parents=True)
    good.write_bytes(b"png")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    manifest = {
        "rmsd:backbone:cmp-a": {
            "overlay": [good, outside, Path("../../outside.png")]
        }
    }

    report = write_comparison_report(output_root, _summary(), manifest)
    html = report.read_text(encoding="utf-8")

    assert report == output_root / "report" / "comparison_report.html"
    assert "Reference" in html and "Comparators" in html
    assert "Sampling" in html and "Warnings" in html and "Limitations" in html
    assert "unavailable" in html and "missing &lt;metric&gt;" in html
    assert 'href="../rmsd/backbone/overlay_cmp-a.png"' in html
    assert str(outside) not in html
    assert str(output_root.parent.resolve()) not in html
    assert "<script" not in html.casefold()
    assert "http://" not in html.casefold() and "https://" not in html.casefold()
    assert "高于 Reference" in html
    assert "better" not in html.casefold() and "worse" not in html.casefold()


def test_report_omits_symlinked_plot_targets(tmp_path: Path) -> None:
    output_root = tmp_path / "comparison"
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    link = output_root / "rmsd" / "backbone" / "linked.png"
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")

    report = write_comparison_report(output_root, _summary(), {"plot": [link]})
    html = report.read_text(encoding="utf-8")
    assert "linked.png" not in html


def test_report_cancellation_is_checked_at_report_stages(tmp_path: Path) -> None:
    calls = 0

    def cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls == 2

    with pytest.raises(ComparisonCancelled):
        write_comparison_report(
            tmp_path / "comparison", _summary(), {}, cancelled=cancelled
        )
    assert calls == 2
    assert not (tmp_path / "comparison" / "report" / "comparison_report.html").exists()


def test_report_preserves_direction_and_escapes_trusted_source_lineage(tmp_path):
    summary = _summary()
    row = summary["metrics"]["rmsd:backbone"][0]
    row["metadata"]["provenance"] = {
        "reference": {"run_id": "run-<ref>", "execution_id": "exec-ref"},
        "comparator": {"run_id": "run-cmp", "execution_id": "exec-<cmp>",
                       "warnings": [{"code": "SOURCE", "message": "source <warning>"}]},
    }
    text = write_comparison_report(tmp_path / "comparison", summary, {}).read_text(encoding="utf-8")
    assert "高于 Reference" in text
    assert "run-&lt;ref&gt;" in text and "exec-&lt;cmp&gt;" in text
    assert "source &lt;warning&gt;" in text
