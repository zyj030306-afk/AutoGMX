"""Regression tests for weighted analysis progress and ETA (v0.5.36)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from analysis import standalone as sa
from app.gui.main_window import analysis_phase_percent


class _Runner:
    def run(self, command, **kwargs):
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def _inputs(tmp_path: Path) -> sa.AnalysisInputs:
    gro = tmp_path / "system.gro"
    gro.write_text("test\n0\n1 1 1\n", encoding="utf-8")
    return sa.AnalysisInputs(
        topology=tmp_path / "md.tpr",
        trajectory=tmp_path / "md.xtc",
        coordinates=gro,
        energy=tmp_path / "md.edr",
        ligand_resnames=["L01", "L02", "L03"],
    )


def test_phase_matching_does_not_jump_on_dccm_status_note() -> None:
    note = "重型分析共享加速轨迹：PCA、聚类、DCCM 与残基距离矩阵共同使用 1000 帧"
    assert analysis_phase_percent(note) is None
    assert analysis_phase_percent("绘制 DCCM 矩阵…") == 93.0
    assert analysis_phase_percent("完成。") == 100.0


def test_runtime_weights_distinguish_probes_and_expensive_analyses() -> None:
    assert sa.analysis_operation_weight("help") < 0.1
    assert sa.analysis_operation_weight("sasa:large") > sa.analysis_operation_weight("rms")
    assert sa.analysis_operation_weight("mdmat") > sa.analysis_operation_weight("covar")
    assert sa.analysis_operation_weight(
        ["gmx", "sasa", "-surface", 'group "Ligand_L01"'],
    ) == sa.analysis_operation_weight("sasa:ligand")


def test_operation_plan_keeps_help_from_dominating_progress(tmp_path: Path) -> None:
    plan = sa.estimate_analysis_operation_plan(_inputs(tmp_path), ["all"])
    help_weight = sum(
        sa.analysis_operation_weight(item) for item in plan if item == "help"
    )
    scientific_weight = sum(
        sa.analysis_operation_weight(item) for item in plan if item != "help"
    )
    assert plan.count("help") == 15
    assert help_weight < scientific_weight * 0.01


def test_eta_calibrates_from_measured_weighted_duration(monkeypatch) -> None:
    ticks = iter([0.0, 0.0, 10.0, 10.0])
    monkeypatch.setattr(sa.time, "monotonic", lambda: next(ticks))
    timing = []
    runner = sa.AnalysisProgressRunner(
        _Runner(),
        2,
        lambda *_args: None,
        operation_plan=["rms", "sasa:large"],
        timing=timing.append,
    )
    runner.run(["gmx", "rms"])

    assert timing[0]["remaining_seconds"] is None
    finished = timing[-1]
    assert finished["sample_count"] == 1
    assert finished["unit_seconds"] == pytest.approx(10.0)
    # 10 SASA work units + 8 post-processing work units remain.
    assert finished["remaining_seconds"] == pytest.approx(180.0)
    assert finished["confidence"] == "low"


def test_postprocessing_replaces_commands_skipped_by_circuit_breaker(monkeypatch) -> None:
    ticks = iter([0.0, 0.0, 5.0, 5.0, 5.0])
    monkeypatch.setattr(sa.time, "monotonic", lambda: next(ticks))
    timing = []
    runner = sa.AnalysisProgressRunner(
        _Runner(),
        4,
        lambda *_args: None,
        operation_plan=["rms", "sasa:large", "cluster", "mdmat"],
        timing=timing.append,
    )
    runner.run(["gmx", "rms"])
    runner.begin_postprocessing()
    phase = timing[-1]
    assert phase["event"] == "phase"
    assert phase["remaining_work"] == sa.analysis_operation_weight("postprocess")
    assert phase["remaining_seconds"] == pytest.approx(40.0)

