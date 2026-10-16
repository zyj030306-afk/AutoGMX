"""Cached big-thesis workflow and main-worker integration regressions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis.big_thesis_plotting import (
    BIG_THESIS_FORMATS,
    BigThesisPlotRequest,
    run_big_thesis_plots,
)
from workflow.errors import WorkflowCancelled


def _write_xvg(path: Path, metric: str = "RMSD") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '\n'.join(
            (
                '@ xaxis label "Time (ps)"',
                f'@ yaxis label "{metric} (nm)"',
                "0 0.10",
                "1000 0.12",
                "2000 0.09",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    return path.resolve()


def _request(tmp_path: Path, **changes) -> BigThesisPlotRequest:
    values = {
        "output_dir": tmp_path,
        "standard_root": tmp_path / "analysis",
        "selected_residue_root": None,
        "plot_standard_rmsd": True,
    }
    values.update(changes)
    return BigThesisPlotRequest(**values)


def _install_fake_renderers(monkeypatch, calls: list[str] | None = None):
    def render_standard(
        request,
        *,
        standard_sources=None,
        warnings,
        failed_outputs,
        cancelled=None,
    ):
        if calls is not None:
            calls.append(request.unit_mode)
        units = ("angstrom", "nm") if request.unit_mode == "both" else (
            request.unit_mode,
        )
        paths = []
        for unit in units:
            for suffix in BIG_THESIS_FORMATS:
                path = (
                    request.output_dir
                    / "big_thesis_plots"
                    / "standard"
                    / "rmsd"
                    / unit
                    / f"backbone{suffix}"
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(f"{unit}:{suffix}".encode())
                paths.append(path)
        return paths, [
            {
                "source": str((request.standard_root / "rmsd" / "backbone.xvg")),
                "metric": "rmsd",
                "unit": units[0],
                "source_point_count": 3,
                "rendered_point_count": 3,
                "sampling_method": "all_points",
            }
        ]

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_standard_big_thesis",
        render_standard,
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_selected_residue_big_thesis",
        lambda *_a, **_k: ([], []),
    )


def test_manifest_cache_unit_source_and_output_fingerprints(
    monkeypatch, tmp_path
):
    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    calls: list[str] = []
    _install_fake_renderers(monkeypatch, calls)
    request = _request(tmp_path)

    first = run_big_thesis_plots(request)
    assert first["status"] == "complete"
    assert first["cache_hit"] is False
    assert len(first["plot_paths"]) == 4
    assert all(not Path(value).is_absolute() for value in first["plot_paths"])
    manifest = json.loads(Path(first["manifest"]).read_text(encoding="utf-8"))
    assert manifest["input_fingerprints"]
    assert manifest["output_fingerprints"]
    assert all(
        not Path(record["path"]).is_absolute()
        for record in manifest["output_fingerprints"]
    )
    assert run_big_thesis_plots(request)["cache_hit"] is True
    assert calls == ["angstrom"]

    nm = run_big_thesis_plots(
        BigThesisPlotRequest(
            output_dir=tmp_path,
            standard_root=tmp_path / "analysis",
            selected_residue_root=None,
            plot_standard_rmsd=True,
            unit_mode="nm",
        )
    )
    assert nm["cache_hit"] is False
    assert not (
        tmp_path / "big_thesis_plots" / "standard" / "rmsd" / "angstrom"
    ).exists()

    before = source.stat().st_mtime_ns
    os.utime(source, ns=(source.stat().st_atime_ns, before + 10_000_000))
    assert run_big_thesis_plots(request)["cache_hit"] is False


def test_real_four_format_manifest_cache_and_staging_cleanup(tmp_path):
    _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    request = _request(tmp_path)
    first = run_big_thesis_plots(request)
    assert first["status"] == "complete"
    assert len(first["plot_paths"]) == len(BIG_THESIS_FORMATS)
    assert {Path(value).suffix for value in first["plot_paths"]} == set(
        BIG_THESIS_FORMATS
    )
    assert all(
        not Path(value).is_absolute() and (tmp_path / value).is_file()
        for value in first["plot_paths"]
    )
    assert run_big_thesis_plots(request)["cache_hit"] is True

    changed = tmp_path / first["plot_paths"][0]
    changed.write_bytes(changed.read_bytes() + b"tampered")
    rebuilt = run_big_thesis_plots(request)
    assert rebuilt["cache_hit"] is False
    root = tmp_path / "big_thesis_plots"
    assert not list(root.glob(".staging-*"))
    assert not list(root.glob(".*.tmp"))
    manifest = json.loads(
        (root / "big_thesis_plot_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["plot_paths"] == rebuilt["plot_paths"]
    assert all(
        not Path(record["path"]).is_absolute()
        for record in manifest["output_fingerprints"]
    )

    output = tmp_path / run_big_thesis_plots(request)["plot_paths"][0]
    output.write_bytes(b"tampered")
    assert run_big_thesis_plots(request)["cache_hit"] is False


def test_cache_miss_clears_only_fixed_owned_children(monkeypatch, tmp_path):
    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    _install_fake_renderers(monkeypatch)
    request = _request(tmp_path)
    run_big_thesis_plots(request)
    root = tmp_path / "big_thesis_plots"
    stale = root / "selected_residues" / "rmsf" / "angstrom" / "old.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"old")
    unrelated = root / "figures" / "keep.txt"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep", encoding="utf-8")
    numeric = tmp_path / "analysis" / "keep.dat"
    numeric.write_text("numeric", encoding="utf-8")
    os.utime(
        source,
        ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 10_000_000),
    )

    run_big_thesis_plots(request)
    assert not (root / "selected_residues").exists()
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert numeric.read_text(encoding="utf-8") == "numeric"


def test_cancellation_preserves_previous_complete_cache(monkeypatch, tmp_path):
    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    _install_fake_renderers(monkeypatch)
    request = _request(tmp_path)
    first = run_big_thesis_plots(request)
    manifest_path = Path(first["manifest"])
    previous_manifest = manifest_path.read_bytes()
    previous_outputs = {
        value: (tmp_path / value).read_bytes() for value in first["plot_paths"]
    }
    os.utime(
        source,
        ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns + 10_000_000),
    )

    def cancelled_render(*_args, **_kwargs):
        raise WorkflowCancelled("forced cancellation")

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_standard_big_thesis",
        cancelled_render,
    )
    with pytest.raises(WorkflowCancelled, match="forced"):
        run_big_thesis_plots(request)
    assert manifest_path.read_bytes() == previous_manifest
    assert {
        value: (tmp_path / value).read_bytes() for value in first["plot_paths"]
    } == previous_outputs


def _install_two_tree_renderer(monkeypatch, content: bytes) -> None:
    def standard(request, **_kwargs):
        path = (
            request.output_dir
            / "big_thesis_plots"
            / "standard"
            / "rmsd"
            / "angstrom"
            / "plot.png"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content + b":standard")
        return [path], []

    def selected(request, **_kwargs):
        path = (
            request.output_dir
            / "big_thesis_plots"
            / "selected_residues"
            / "rmsd"
            / "angstrom"
            / "combined"
            / "plot.png"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content + b":selected")
        return [path], []

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_standard_big_thesis", standard
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_selected_residue_big_thesis",
        selected,
    )


def _owned_snapshot(root: Path) -> dict[str, bytes]:
    snapshot: dict[str, bytes] = {}
    for name in (
        "standard",
        "selected_residues",
        "big_thesis_plot_manifest.json",
    ):
        path = root / name
        if path.is_file():
            snapshot[name] = path.read_bytes()
        elif path.is_dir():
            for child in sorted(item for item in path.rglob("*") if item.is_file()):
                snapshot[child.relative_to(root).as_posix()] = child.read_bytes()
    return snapshot


def _force_cache_miss(source: Path) -> None:
    stat = source.stat()
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))


def test_second_formal_directory_move_failure_restores_old_tree(
    monkeypatch, tmp_path
):
    import analysis.big_thesis_plotting as module

    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    _install_two_tree_renderer(monkeypatch, b"old")
    run_big_thesis_plots(_request(tmp_path))
    root = tmp_path / "big_thesis_plots"
    before = _owned_snapshot(root)
    _force_cache_miss(source)
    _install_two_tree_renderer(monkeypatch, b"new")
    real_replace = module.os.replace
    failed_once = False

    def fail_second_old_move(source_path, destination_path):
        nonlocal failed_once
        source_value = Path(source_path).resolve(strict=False)
        destination_value = Path(destination_path).resolve(strict=False)
        if (
            not failed_once
            and source_value == (root / "selected_residues").resolve()
            and destination_value.parent.name.startswith(".backup-")
        ):
            failed_once = True
            raise OSError("forced second owned-directory move failure")
        return real_replace(source_path, destination_path)

    monkeypatch.setattr(module.os, "replace", fail_second_old_move)
    with pytest.raises(OSError, match="second owned-directory"):
        run_big_thesis_plots(_request(tmp_path))
    assert _owned_snapshot(root) == before
    assert not list(root.glob(".staging-*"))
    assert not list(root.glob(".backup-*"))


def test_manifest_publish_failure_restores_old_tree(monkeypatch, tmp_path):
    import analysis.big_thesis_plotting as module

    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    _install_two_tree_renderer(monkeypatch, b"old")
    run_big_thesis_plots(_request(tmp_path))
    root = tmp_path / "big_thesis_plots"
    before = _owned_snapshot(root)
    _force_cache_miss(source)
    _install_two_tree_renderer(monkeypatch, b"new")

    def fail_manifest(*_args, **_kwargs):
        raise OSError("forced final manifest failure")

    monkeypatch.setattr(module, "_atomic_json", fail_manifest)
    with pytest.raises(OSError, match="final manifest"):
        run_big_thesis_plots(_request(tmp_path))
    assert _owned_snapshot(root) == before
    assert not list(root.glob(".staging-*"))
    assert not list(root.glob(".backup-*"))


def test_unhandled_renderer_error_always_cleans_staging(monkeypatch, tmp_path):
    source = _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")
    _install_two_tree_renderer(monkeypatch, b"old")
    run_big_thesis_plots(_request(tmp_path))
    root = tmp_path / "big_thesis_plots"
    before = _owned_snapshot(root)
    _force_cache_miss(source)

    def crash(*_args, **_kwargs):
        raise RuntimeError("renderer programming error")

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_standard_big_thesis", crash
    )
    with pytest.raises(RuntimeError, match="programming error"):
        run_big_thesis_plots(_request(tmp_path))
    assert _owned_snapshot(root) == before
    assert not list(root.glob(".staging-*"))
    assert not list(root.glob(".backup-*"))


@pytest.mark.parametrize(
    ("with_output", "expected"), ((True, "partial"), (False, "failed"))
)
def test_partial_and_all_failed_statuses(
    monkeypatch, tmp_path, with_output, expected
):
    _write_xvg(tmp_path / "analysis" / "rmsd" / "backbone.xvg")

    def controlled(request, *, warnings, failed_outputs, **_kwargs):
        failed_outputs.append(
            {
                "path": str(
                    request.output_dir
                    / "big_thesis_plots"
                    / "standard"
                    / "rmsd"
                    / "angstrom"
                    / "backbone.tiff"
                ),
                "error": "forced",
            }
        )
        if not with_output:
            return [], []
        path = (
            request.output_dir
            / "big_thesis_plots"
            / "standard"
            / "rmsd"
            / "angstrom"
            / "backbone.png"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"png")
        return [path], []

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_standard_big_thesis", controlled
    )
    monkeypatch.setattr(
        "analysis.big_thesis_plotting.render_selected_residue_big_thesis",
        lambda *_a, **_k: ([], []),
    )
    result = run_big_thesis_plots(_request(tmp_path))
    assert result["status"] == expected
    assert len(result["plot_paths"]) == int(with_output)
    assert result["failed_outputs"] == [
        {
            "path": (
                "big_thesis_plots/standard/rmsd/angstrom/backbone.tiff"
            ),
            "error": "forced",
        }
    ]


def _patch_worker_dependencies(monkeypatch, standard_summary, big_summary):
    # These synthetic summaries test orchestration, not publication trust.
    from analysis import combined_publication as cp
    from app.gui.main_window import _finalize_combined_analysis_report, _write_analysis_summary_atomic

    monkeypatch.setattr(cp, "capture_combined_publication", lambda root: SimpleNamespace(
        manifest=SimpleNamespace(artifacts=(), run_manifest_relative_path="manifest/run_manifest.json",
                                 results_relative_path="results/analysis_results.json"),
        provenance=SimpleNamespace(**dict.fromkeys(("input_structure", "tpr", "source_trajectory",
                                                   "analysis_trajectory", "energy", "user_index"))),
    ))

    def publish(root, summary, *, rebuild_report, language, **kwargs):
        if rebuild_report:
            summary = _finalize_combined_analysis_report(root, summary, language)
        _write_analysis_summary_atomic(root, summary)
        return summary

    monkeypatch.setattr(cp, "publish_combined_analysis", publish)
    calls: list[str] = []
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_command_count",
        lambda *_a, **_k: 1,
    )
    monkeypatch.setattr(
        "analysis.standalone.estimate_analysis_operation_plan",
        lambda *_a, **_k: [],
    )
    monkeypatch.setattr(
        "analysis.standalone.run_standalone_analysis",
        lambda *_a, **_k: calls.append("standard") or standard_summary,
    )
    monkeypatch.setattr(
        "analysis.residue_workflow.run_selected_residue_workflow",
        lambda *_a, **_k: calls.append("residue")
        or {
            "status": "complete",
            "plot_paths": ["residue-new.png"],
            "csv_files": ["residue-new.csv"],
            "warnings": ["residue-new warning"],
        },
    )

    def run_big(_request, *, standard_sources, **_kwargs):
        calls.append("big")
        captured["standard_sources"] = standard_sources
        return big_summary

    monkeypatch.setattr(
        "analysis.big_thesis_plotting.run_big_thesis_plots", run_big
    )
    return calls, captured


def test_final_report_rebuild_is_after_big_thesis_and_keeps_plot_context(
    monkeypatch, tmp_path
):
    from app.gui.main_window import _finalize_combined_analysis_report

    root = tmp_path / "analysis"
    plot_root = root / "big_thesis_plots" / "standard" / "rmsd" / "angstrom"
    plot_root.mkdir(parents=True)
    plot = plot_root / "trace.png"
    plot.write_bytes(b"png")
    manifest = root / "big_thesis_plots" / "big_thesis_plot_manifest.json"
    manifest.write_text(
        json.dumps({
            "status": "complete",
            "plot_paths": ["standard/rmsd/angstrom/trace.png"],
            "point_records": [],
        }),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_report(output, inputs, selected, standard, records, **kwargs):
        captured.update({
            "output": output,
            "selected": selected,
            "records": records,
            "big_thesis": kwargs.get("big_thesis"),
        })
        return {"html": str(Path(output) / "report" / "final.html")}

    monkeypatch.setattr(
        "analysis.combined_publication.generate_scientific_report",
        fake_report,
    )
    summary = {
        "inputs": {"topology": "md.tpr"},
        "selected_analyses": ["rmsd"],
        "figure_records": [{"source": "analysis/rmsd/trace.xvg", "kind": "rmsd"}],
        "big_thesis_plots": {
            "status": "complete",
            "manifest": str(manifest),
            "plot_paths": ["big_thesis_plots/standard/rmsd/angstrom/trace.png"],
        },
        "warnings": [],
    }
    final = _finalize_combined_analysis_report(root, summary, "zh")

    assert captured["output"] == root
    assert captured["selected"] == ("rmsd",)
    assert captured["records"] == summary["figure_records"]
    assert captured["big_thesis"] == summary["big_thesis_plots"]
    assert final["report"]["html"].endswith("final.html")


def test_worker_sequence_current_produced_boundary_merge_and_atomic_summary(
    monkeypatch, tmp_path
):
    from app.gui.main_window import StandaloneAnalysisWorker

    current = _write_xvg(tmp_path / "analysis" / "rmsd" / "current.xvg")
    stale = _write_xvg(tmp_path / "analysis" / "rmsd" / "stale.xvg")
    outside = _write_xvg(tmp_path / "other" / "outside.xvg")
    standard_summary = {
        "produced": [str(current), str(outside), "analysis/rmsd/current.xvg"],
        "plots": ["standard.png", "residue-old.png", "big-old.png"],
        "csv_files": ["standard.csv", "residue-old.csv"],
        "warnings": [
            "standard warning",
            "residue-old warning",
            "big-old warning",
        ],
        "selected_residues": {
            "plot_paths": ["residue-old.png"],
            "csv_files": ["residue-old.csv"],
            "warnings": ["residue-old warning"],
        },
        "big_thesis_plots": {
            "plot_paths": ["big-old.png"],
            "warnings": ["big-old warning"],
        },
    }
    big_summary = {
        "status": "complete",
        "plot_paths": ["big_thesis_plots/standard/rmsd/angstrom/new.png"],
        "warnings": ["big warning"],
    }
    calls, captured = _patch_worker_dependencies(
        monkeypatch, standard_summary, big_summary
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        ["rmsd"],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        residue_request=SimpleNamespace(output_dir=tmp_path, multimer_mode=False),
        big_thesis_request=_request(tmp_path),
    )
    finished: list[dict[str, object]] = []
    failed: list[str] = []
    progress: list[float] = []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    worker.progress.connect(lambda _message, percent: progress.append(percent))
    worker.run()

    assert failed == []
    assert calls == ["standard", "residue", "big"]
    assert len(finished) == 1
    summary = finished[0]
    assert summary["plots"] == [
        "standard.png",
        "residue-new.png",
        "big_thesis_plots/standard/rmsd/angstrom/new.png",
    ]
    assert summary["warnings"] == [
        "standard warning",
        "residue-new warning",
        "big warning",
    ]
    assert captured["standard_sources"] == {
        "rmsd": (current,),
        "rmsf": (),
    }
    assert stale not in captured["standard_sources"]["rmsd"]
    written = json.loads(
        (tmp_path / "analysis_summary.json").read_text(encoding="utf-8")
    )
    assert written == summary
    assert all(value < 0 or 0 <= value <= 100 for value in progress)


@pytest.mark.parametrize(
    ("big_only", "expect_failure"), ((True, True), (False, False))
)
def test_worker_all_failed_exclusive_vs_mixed(
    monkeypatch, tmp_path, big_only, expect_failure
):
    from app.gui.main_window import StandaloneAnalysisWorker

    current = _write_xvg(tmp_path / "analysis" / "rmsd" / "current.xvg")
    calls, _captured = _patch_worker_dependencies(
        monkeypatch,
        {"produced": [str(current)], "plots": ["standard.png"], "warnings": []},
        {
            "status": "failed",
            "plot_paths": [],
            "failed_outputs": [{"path": "x.png", "error": "forced"}],
            "warnings": ["大论文图全部失败"],
        },
    )
    worker = StandaloneAnalysisWorker(
        SimpleNamespace(),
        tmp_path,
        ["rmsd"],
        0.0,
        None,
        "gmx",
        "zh",
        180,
        20,
        5000,
        1,
        False,
        big_thesis_request=_request(tmp_path),
        big_thesis_only=big_only,
    )
    finished: list[dict[str, object]] = []
    failed: list[str] = []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    worker.run()
    assert calls == ["standard", "big"]
    assert bool(failed) is expect_failure
    assert bool(finished) is not expect_failure
    if finished:
        assert finished[0]["big_thesis_plots"]["status"] == "failed"
