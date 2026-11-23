"""Manual-only project discovery, strong cache, and responsive analysis UI."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from analysis.standalone import (
    _analysis_cache_signature,
    _load_complete_analysis_cache,
    _write_analysis_cache,
    AnalysisInputs,
    discover_inputs,
    scan_candidate_files,
)
from workflow.runner import CommandRunner


def test_selected_project_scan_never_reads_parent_or_sibling(tmp_path: Path) -> None:
    selected = tmp_path / "用户选择 项目"
    sibling = tmp_path / "另一个项目"
    selected.mkdir()
    sibling.mkdir()
    (selected / "production.tpr").write_bytes(b"selected-tpr")
    (selected / "production.xtc").write_bytes(b"selected-xtc")
    (sibling / "md.tpr").write_bytes(b"sibling-tpr")
    (sibling / "md.xtc").write_bytes(b"sibling-xtc")

    inputs = discover_inputs([selected])

    assert inputs.topology == (selected / "production.tpr").resolve()
    assert inputs.trajectory == (selected / "production.xtc").resolve()
    serialized = json.dumps(inputs.as_dict(), ensure_ascii=False)
    assert str(sibling) not in serialized
    assert inputs.scan_summary["parent_scan"] is False
    assert inputs.scan_summary["background_scan"] is False
    assert inputs.selected_roots == [str(selected.resolve())]


def test_project_scan_depth_is_bounded_and_tng_is_supported(tmp_path: Path) -> None:
    root = tmp_path / "project"
    level = root
    for name in ("a", "b", "c", "d"):
        level = level / name
        level.mkdir(parents=True, exist_ok=True)
    (root / "run.tpr").write_bytes(b"tpr")
    (level / "run.tng").write_bytes(b"tng")  # depth 4: included
    too_deep = level / "e"
    too_deep.mkdir()
    (too_deep / "hidden.xtc").write_bytes(b"xtc")  # depth 5: excluded

    inputs = discover_inputs([root], max_depth=4)

    assert inputs.trajectory == (level / "run.tng").resolve()
    assert all(path.name != "hidden.xtc" for path in inputs.candidates["轨迹"])
    assert inputs.scan_summary["max_depth"] == 4


def test_explicit_file_override_wins_over_directory_recommendation(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "md.tpr").write_bytes(b"tpr")
    (root / "md.xtc").write_bytes(b"xtc")
    explicit = tmp_path / "reviewed.trr"
    explicit.write_bytes(b"trr")

    inputs = discover_inputs([root, explicit])

    assert inputs.trajectory == explicit.resolve()
    assert inputs.candidates["轨迹"][0] == explicit.resolve()


def test_public_candidate_scan_preserves_legacy_selection_and_warnings(
    tmp_path: Path,
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    for name in ("md.tpr", "other.tpr", "md.xtc", "benchmark.xtc"):
        (root / name).write_bytes(b"x")

    files, summary = scan_candidate_files([root])
    inputs = discover_inputs([root])

    assert files == sorted(files, key=lambda path: path.name.casefold())
    assert summary["selected_roots"] == [str(root.resolve())]
    assert summary["parent_scan"] is False
    assert inputs.topology == (root / "md.tpr").resolve()
    assert inputs.trajectory == (root / "md.xtc").resolve()
    assert any("发现多个 .tpr" in warning for warning in inputs.warnings)
    assert any("发现多个轨迹" in warning for warning in inputs.warnings)


def test_complete_analysis_cache_requires_exact_output_fingerprints(tmp_path: Path) -> None:
    tpr = tmp_path / "md.tpr"
    xtc = tmp_path / "md.xtc"
    tpr.write_bytes(b"tpr")
    xtc.write_bytes(b"trajectory")
    inputs = AnalysisInputs(topology=tpr, trajectory=xtc)
    signature, payload = _analysis_cache_signature(
        inputs, ["all"], start_ns=0.0, end_ns=None, gmx="missing-gmx",
        max_analysis_frames=5000, analysis_cpu_threads=4,
        generate_complex_only=False, animation_max_frames=180,
        animation_fps=20, language="zh", multimer_mode=False,
        aggregate_fingerprint=None,
        scientific_backend_fingerprint={
            "resolved": True, "fingerprint_digest": "synthetic-backend-v1",
        },
    )
    output = tmp_path / "analysis"
    result_file = output / "result.xvg"
    result_file.parent.mkdir(parents=True)
    result_file.write_text("0 1\n", encoding="utf-8")
    summary = {
        "produced": [str(result_file)],
        "report": {},
        "cache_signature": signature,
        "multimer_mode": payload["multimer_mode"],
        "aggregate_group": payload["aggregate_group"],
        "aggregate_fingerprint": payload["aggregate_fingerprint"],
        "pbc_pipeline": payload["pbc_pipeline"],
        "contact_atom_basis": payload["contact_atom_basis"],
        "scientific_backend_fingerprint": payload["scientific_backend_fingerprint"],
    }
    summary_path = output / "analysis_summary.json"
    summary_path.write_text(json.dumps(summary), encoding="utf-8")
    _write_analysis_cache(output, signature, payload, summary)

    assert _load_complete_analysis_cache(output, signature, payload)["cache_hit"] is True
    tampered = dict(summary)
    tampered["multimer_mode"] = True
    summary_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert _load_complete_analysis_cache(output, signature, payload) is None
    summary_path.write_text(json.dumps(summary), encoding="utf-8")
    result_file.write_text("0 2\n", encoding="utf-8")  # same size, new content
    assert _load_complete_analysis_cache(output, signature, payload) is None


def test_command_resume_hashes_same_size_same_timestamp_input(tmp_path: Path) -> None:
    source = tmp_path / "input.dat"
    output = tmp_path / "output.dat"
    counter = tmp_path / "counter.txt"
    source.write_bytes(b"AAAA")
    original_stat = source.stat()
    code = (
        "from pathlib import Path; "
        f"c=Path({str(counter)!r}); o=Path({str(output)!r}); "
        "n=int(c.read_text() or '0') if c.exists() else 0; "
        "c.write_text(str(n+1)); o.write_text('result')"
    )
    command = [sys.executable, "-c", code]
    runner = CommandRunner(
        tmp_path / "logs", resume=True,
        checkpoint_dir=tmp_path / ".analysis_cache" / "commands",
    )

    runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    assert counter.read_text() == "1"

    source.write_bytes(b"BBBB")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    runner.run(command, cwd=tmp_path, required_inputs=[source], expected_outputs=[output])
    assert counter.read_text() == "2"


def test_analysis_page_has_responsive_grid_scroll_and_manual_only_copy(keep_qapplication_alive) -> None:
    source = (Path(__file__).parents[1] / "app" / "gui" / "main_window.py").read_text(
        encoding="utf-8"
    )
    assert "class ResponsiveAnalysisCheckGroup" in source
    assert "if width >= 1500" in source and "return 4" in source
    from app.gui.main_window import AnalysisPage

    page = AnalysisPage(start_background_checks=False)
    scroll = page.analysis_workspaces.scroll_for("metrics")
    assert scroll.widgetResizable()
    assert scroll.widget().isAncestorOf(page.analysis_checks_group)
    assert scroll.horizontalScrollBar().maximum() == 0
    assert "不会自动扫描桌面、其他磁盘、历史项目或 WSL 文件系统" in source
    assert 'self._apply_preset("all")' in source
    assert "完整结果（加速执行）" in source
    assert "selected_directory / \"analysis_standalone\"" in source
