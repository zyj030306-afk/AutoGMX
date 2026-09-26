"""GROMACS 2024/2025-compatible PBC and fit preprocessing (0.5.24)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from analysis.trajectory import (
    prepare_heavy_analysis_trajectory,
    preprocess_trajectory,
    sampling_evidence_from_timestamps,
)
from workflow.diagnostics import diagnose


class _Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, stdin=None, required_inputs=(), expected_outputs=(),
            env=None, timeout=None, allow_failure=False):
        self.calls.append([str(item) for item in command])
        for item in expected_outputs:
            path = Path(item)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def test_pbc_nojump_and_rotational_fit_are_separate_commands(tmp_path: Path) -> None:
    tpr, xtc, index = (tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx"))
    for path in (tpr, xtc, index):
        path.write_bytes(b"x")
    runner = _Runner()
    outputs = preprocess_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "processed",
        {"Complex": 9, "System": 0, "Backbone": 4, "Solute": 1},
        runner,
    )
    assert len(runner.calls) == 7
    whole = next(call for call in runner.calls if "-pbc" in call and "whole" in call)
    nojump = next(call for call in runner.calls if "nojump" in call)
    centered = next(call for call in runner.calls if "-center" in call)
    fitted = next(call for call in runner.calls if "rot+trans" in call)
    geometry_reference = next(call for call in runner.calls if "geometry_reference.gro" in " ".join(call))
    assert runner.calls.index(whole) < runner.calls.index(nojump) < runner.calls.index(centered) < runner.calls.index(geometry_reference) < runner.calls.index(fitted)
    assert geometry_reference[geometry_reference.index("-f") + 1] == str(outputs["geometry"])
    assert "-skip" not in whole
    assert nojump[nojump.index("-s") + 1].endswith("effective_pbc_reference.gro")
    assert "-fit" not in nojump
    assert "-pbc" not in fitted
    assert fitted[fitted.index("-f") + 1].endswith("md_center.xtc")
    assert outputs["nojump"].name == "md_nojump.xtc"
    assert outputs["pbc_reference"].name == "effective_pbc_reference.gro"
    assert outputs["reference"].name == "analysis_reference.gro"
    assert outputs["geometry_reference"].name == "geometry_reference.gro"
    assert outputs["fitted"].name == "md_fit.xtc"
    assert "complex" not in outputs


def test_sampling_stride_is_applied_once_before_all_analysis(tmp_path: Path) -> None:
    tpr, xtc, index = (tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx"))
    for path in (tpr, xtc, index):
        path.write_bytes(b"x")
    runner = _Runner()
    preprocess_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "processed",
        {"Complex": 9, "System": 0, "Backbone": 4, "Solute": 1},
        runner,
        frame_stride=12,
    )
    assert all("-skip" not in call for call in runner.calls)


def test_monomer_can_still_disable_nojump(tmp_path: Path) -> None:
    tpr, xtc, index = (
        tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx")
    )
    for path in (tpr, xtc, index):
        path.write_bytes(b"x")
    runner = _Runner()

    outputs = preprocess_trajectory(
        "gmx",
        tpr,
        xtc,
        index,
        tmp_path / "processed",
        {"Complex": 9, "System": 0, "Backbone": 4, "Solute": 1},
        runner,
        nojump_enabled=False,
    )

    assert len(runner.calls) == 6
    assert all("nojump" not in call for call in runner.calls)
    fitted = next(call for call in runner.calls if "rot+trans" in call)
    assert fitted[fitted.index("-f") + 1].endswith("md_center.xtc")
    assert "nojump" not in outputs


def test_complex_only_trajectory_is_generated_only_when_requested(tmp_path: Path) -> None:
    tpr, xtc, index = (tmp_path / name for name in ("md.tpr", "md.xtc", "index.ndx"))
    for path in (tpr, xtc, index):
        path.write_bytes(b"x")
    runner = _Runner()
    outputs = preprocess_trajectory(
        "gmx", tpr, xtc, index, tmp_path / "processed",
        {"Complex": 9, "System": 0, "Backbone": 4, "Solute": 1},
        runner,
        generate_complex_only=True,
    )
    assert len(runner.calls) == 8
    assert outputs["complex"].name == "complex_fit.xtc"


def test_sampling_evidence_rejects_resets_duplicates_and_unexpected_gaps() -> None:
    good = sampling_evidence_from_timestamps([0.0, 10.0, 20.0], expected_dt_ps=10.0)
    assert good.status == "OK"
    assert good.frame_count == 3
    assert good.effective_stride == 1.0

    duplicate = sampling_evidence_from_timestamps([0.0, 10.0, 10.0])
    assert duplicate.status == "DUPLICATE_TIMESTAMP"
    reset = sampling_evidence_from_timestamps([0.0, 10.0, 5.0])
    assert reset.status == "TIME_RESET"
    gap = sampling_evidence_from_timestamps([0.0, 10.0, 30.0], expected_dt_ps=10.0)
    assert gap.status == "UNEXPECTED_TIME_GAP"


def test_diagnostic_explains_gromacs_2025_pbc_fit_error() -> None:
    result = diagnose(
        "Fatal error: PBC condition treatment does not work together with rotational fit."
    )
    assert result[0]["cause"].startswith("轨迹 PBC")
    assert "0.5.24" in result[0]["suggestion"]


def test_heavy_analyses_share_one_uniform_full_window_trajectory(tmp_path: Path) -> None:
    tpr, fitted, index = (
        tmp_path / name for name in ("md.tpr", "md_fit.xtc", "index.ndx")
    )
    for path in (tpr, fitted, index):
        path.write_bytes(b"x")
    runner = _Runner()
    result = prepare_heavy_analysis_trajectory(
        "gmx", tpr, fitted, index, tmp_path / "heavy",
        {"System": 0}, runner, estimated_frames=3334, max_frames=1000,
    )
    assert result["shared"] is True
    assert result["frame_stride"] == 4
    assert result["estimated_output_frames"] == 834
    assert len(runner.calls) == 1
    assert runner.calls[0][runner.calls[0].index("-skip") + 1] == "4"

    full_runner = _Runner()
    full = prepare_heavy_analysis_trajectory(
        "gmx", tpr, fitted, index, tmp_path / "full",
        {"System": 0}, full_runner, estimated_frames=3334, max_frames=0,
    )
    assert full["trajectory"] == fitted
    assert full["shared"] is False
    assert full_runner.calls == []
