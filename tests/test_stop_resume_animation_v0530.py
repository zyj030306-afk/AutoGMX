"""Regression coverage for cooperative stop, resume and trajectory animation."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from analysis.animation import sample_frame_indices
from installer.analysis_environment import load_analysis_policy
from workflow.control import (
    clear_stop_request, request_stop, stop_request_path, stop_requested,
)
from workflow.errors import WorkflowCancelled
from workflow.runner import CommandRunner


ROOT = Path(__file__).resolve().parents[1]


def test_stop_request_is_scoped_atomic_and_clearable(tmp_path: Path) -> None:
    path = request_stop(tmp_path, scope="analysis", reason="test")
    assert path == stop_request_path(tmp_path, "analysis")
    assert stop_requested(path)
    assert json.loads(path.read_text(encoding="utf-8"))["reason"] == "test"
    clear_stop_request(tmp_path, "analysis")
    assert not stop_requested(path)


def test_runner_stops_before_launch_when_requested(tmp_path: Path) -> None:
    request_stop(tmp_path, scope="workflow", reason="unit test")
    runner = CommandRunner(
        tmp_path / "logs",
        stop_file=stop_request_path(tmp_path, "workflow"),
        resume=True,
    )
    with pytest.raises(WorkflowCancelled, match="unit test"):
        runner.run(
            [sys.executable, "-c", "raise SystemExit('must not run')"],
            cwd=tmp_path,
        )


def test_runner_observes_stop_during_command(tmp_path: Path) -> None:
    stop_file = stop_request_path(tmp_path, "analysis")
    runner = CommandRunner(
        tmp_path / "logs",
        stop_file=stop_file,
        resume=True,
    )
    timer = threading.Timer(
        0.35,
        lambda: request_stop(tmp_path, scope="analysis", reason="during command"),
    )
    started = time.monotonic()
    timer.start()
    try:
        with pytest.raises(WorkflowCancelled, match="during command"):
            runner.run(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                cwd=tmp_path,
            )
    finally:
        timer.cancel()
    assert time.monotonic() - started < 12
    record = json.loads(
        (tmp_path / "logs" / "commands.log").read_text(
            encoding="utf-8",
        ).splitlines()[-1]
    )
    assert record["cancelled"] is True
    assert record["returncode"] == 130


def test_command_output_checkpoint_is_reused(tmp_path: Path) -> None:
    output = tmp_path / "result.txt"
    command = [
        sys.executable,
        "-c",
        "from pathlib import Path; Path('result.txt').write_text('ok', encoding='utf-8')",
    ]
    runner = CommandRunner(tmp_path / "logs", resume=True)
    environment = {
        "GMX_CUDA_GRAPH": "0",
        "FAKE_SECRET": "must-not-appear",
    }
    runner.run(
        command, cwd=tmp_path, expected_outputs=[output], env=environment,
    )
    runner.run(
        command, cwd=tmp_path, expected_outputs=[output], env=environment,
    )
    serialized = (tmp_path / "logs" / "commands.log").read_text(
        encoding="utf-8",
    )
    records = [
        json.loads(line)
        for line in serialized.splitlines()
    ]
    assert records[-1]["resumed"] is True
    assert records[-1]["environment_overrides"] == {"GMX_CUDA_GRAPH": "0"}
    assert "FAKE_SECRET" not in serialized
    assert "must-not-appear" not in serialized
    assert output.read_text(encoding="utf-8") == "ok"


@pytest.mark.parametrize(
    ("total", "limit", "expected"),
    [
        (0, 10, []),
        (1, 10, [0]),
        (4, 10, [0, 1, 2, 3]),
        (100, 5, [0, 25, 50, 74, 99]),
    ],
)
def test_animation_sampling_covers_full_trajectory(
    total: int, limit: int, expected: list[int],
) -> None:
    assert sample_frame_indices(total, limit) == expected


def test_animation_dependencies_are_managed_by_private_environment() -> None:
    policy = load_analysis_policy()
    assert "imageio>=2.31" in policy["conda_packages"]
    assert "imageio-ffmpeg>=0.5" in policy["conda_packages"]
    assert policy["python_modules"]["imageio"]["required"]
    assert policy["python_modules"]["imageio_ffmpeg"]["required"]


def test_gui_exposes_stop_resume_animation_and_logs() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(
        encoding="utf-8",
    )
    for token in (
        "安全停止并保留断点",
        "从断点继续",
        "从断点继续分析",
        "整体轨迹动画 MP4",
        "analysis_live.log",
        "cancelled = Signal(str)",
        "stop_request_path(self.output_dir, \"analysis\")",
    ):
        assert token in source


def test_nature_figure_export_contract_is_applied() -> None:
    plotting = (ROOT / "analysis" / "plotting.py").read_text(encoding="utf-8")
    animation = (ROOT / "analysis" / "animation.py").read_text(encoding="utf-8")
    assert '"svg.fonttype": "none"' in plotting
    assert '"pdf.fonttype": 42' in plotting
    assert 'with_suffix(".tiff")' in plotting
    assert '"axes.spines.top": False' in plotting
    assert "#0F4D92" in plotting and "#9A4D8E" in plotting
    assert "figure_contract" in animation
    assert "preview_files" in animation
