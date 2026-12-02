"""Real-system GROMACS performance-selection regressions for 0.5.23."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from md_workflow import parser
from workflow import benchmark as benchmark_module
from workflow.benchmark import (
    apply_benchmark_hardware,
    benchmark_candidates,
    benchmark_mdrun,
    candidate_command,
    candidate_environment,
    parse_performance,
    record_benchmark_skip,
)
from workflow.errors import ValidationError
from workflow.runner import CommandResult


ROOT = Path(__file__).resolve().parents[1]


def _config(*, gpu: bool = True, throughput: bool = False) -> dict:
    return {"hardware": {
        "use_gpu": gpu,
        "gpu_target_percent": 90 if gpu else 0,
        "gpu_id": 0 if gpu else None,
        "mpi_ranks": 1,
        "openmp_threads": 12,
        "auto_benchmark": True,
        "benchmark_steps": 2000,
        "benchmark_timeout_seconds": 60,
        "benchmark_goal": "throughput" if throughput else "single",
        "max_parallel_replicas": 2,
    }, "simulation": {"replicas": 3 if throughput else 1}}


def test_performance_parser_uses_final_ns_per_day_line() -> None:
    text = "Performance: 100.125 0.239\nnoise\nPerformance: 245.500 0.09776\n"
    assert parse_performance(text) == (245.5, 0.09776)
    assert parse_performance("no timing summary") is None
    assert parse_performance("Performance: 0.0 0.0") is None


def test_candidates_are_bounded_unique_and_list_runtime_parameters() -> None:
    candidates = benchmark_candidates(_config())
    assert 5 <= len(candidates) <= 8
    keys = {
        (item.mpi_ranks, item.openmp_threads, item.use_gpu, item.gpu_target_percent, item.task_assignment)
        for item in candidates
    }
    assert len(keys) == len(candidates)
    assert any(item.policy == "gpu-priority" for item in candidates)
    assert any(item.policy == "mixed-balanced" for item in candidates)
    assert any(not item.use_gpu for item in candidates)
    assert all(item.openmp_threads <= 12 for item in candidates)
    placements = [dict(item.task_assignment) for item in candidates if item.use_gpu]
    assert any(item.get("update") == "gpu" for item in placements)
    assert any(item.get("update") == "cpu" for item in placements)
    assert any(item.get("pme") == "cpu" for item in placements)
    assert {"nb": "gpu", "pme": "gpu", "bonded": "gpu", "update": "cpu"} in placements
    gpu_thread_counts = {
        item.openmp_threads for item in candidates if item.use_gpu
    }
    assert len(gpu_thread_counts) >= 3


def test_candidate_command_keeps_physics_in_tpr_and_changes_only_runtime_knobs(tmp_path: Path) -> None:
    candidate = next(item for item in benchmark_candidates(_config()) if item.policy == "gpu-priority")
    tpr = tmp_path / "md.tpr"
    tpr.write_bytes(b"tpr")
    command = candidate_command("gmx", tpr, candidate, steps=2000)
    assert command[:2] == ["gmx", "mdrun"]
    assert command[command.index("-s") + 1] == str(tpr)
    assert command[command.index("-nsteps") + 1] == "2000"
    assert "-resetstep" not in command
    assert command[command.index("-ntomp") + 1] == str(candidate.openmp_threads)
    assert command[command.index("-ntmpi") + 1] == str(candidate.mpi_ranks)
    assert command[command.index("-nb") + 1] == "gpu"
    assert command[command.index("-pme") + 1] == "gpu"
    assert command[command.index("-update") + 1] == "gpu"


def test_cuda_graphs_is_a_real_benchmark_candidate_with_safe_environment() -> None:
    config = _config()
    config["hardware"]["benchmark_cuda_graphs"] = True
    candidates = benchmark_candidates(config)
    candidate = next(item for item in candidates if item.cuda_graphs)
    assert candidate.use_gpu is True
    assert dict(candidate.task_assignment)["update"] == "gpu"
    assert candidate_environment(candidate) == {"GMX_CUDA_GRAPH": "1"}
    assert any(not item.use_gpu for item in candidates)
    assert any(dict(item.task_assignment) == {
        "nb": "gpu", "pme": "gpu", "bonded": "gpu", "update": "cpu",
    } for item in candidates)


def test_benchmark_fingerprint_records_protocol_that_removed_early_reset(tmp_path: Path) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    result = benchmark_mdrun(tmp_path, tpr, _config(), _FakeRunner(), "gmx")
    assert result["benchmark_protocol_version"] == 3
    assert all("-resetstep" not in item["command"] for item in result["candidates"])


class _FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, **_kwargs) -> CommandResult:
        argv = [str(value) for value in command]
        self.calls.append(argv)
        cwd.mkdir(parents=True, exist_ok=True)
        # Make full GPU offload the reproducible winner in this fake hardware.
        speed = 420.0 if "-update" in argv and argv[argv.index("-update") + 1] == "gpu" else 120.0
        hours = 24.0 / speed
        (cwd / "benchmark.log").write_text(
            f"Real cycle and time accounting\nPerformance: {speed:.3f} {hours:.6f}\n",
            encoding="utf-8",
        )
        return CommandResult(tuple(argv), 0, "", "", cwd)


def test_benchmark_winner_keeps_gpu_bonded_and_cpu_update_in_production(tmp_path: Path) -> None:
    from workflow.simulation import _mdrun_command

    expected = {"nb": "gpu", "pme": "gpu", "bonded": "gpu", "update": "cpu"}

    class MixedGpuRunner(_FakeRunner):
        def run(self, command, *, cwd, **kwargs):
            result = super().run(command, cwd=cwd, **kwargs)
            placement = {task: command[command.index("-" + task) + 1] for task in expected}
            if placement == expected:
                (cwd / "benchmark.log").write_text("Performance: 600.000 0.040\n", encoding="utf-8")
            return result

    tpr = tmp_path / "md.tpr"
    tpr.write_bytes(b"fixture TPR")
    config = _config()
    result = benchmark_mdrun(tmp_path, tpr, config, MixedGpuRunner(), "gmx")
    assert result["best"]["hardware"]["gpu_task_assignment"] == expected
    production = _mdrun_command("gmx", "md", apply_benchmark_hardware(config, result), None, tpr=tpr)
    assert {task: production[production.index("-" + task) + 1] for task in expected} == expected


class _TimeoutRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def run(self, command, *, cwd, **_kwargs) -> CommandResult:
        argv = [str(value) for value in command]
        self.calls.append(argv)
        cwd.mkdir(parents=True, exist_ok=True)
        return CommandResult(
            tuple(argv), 124,
            "starting mdrun 'Protein in water'\nstep 400: resetting all time and cycle counters\n",
            "", cwd,
        )


class _FatalRunner:
    def run(self, command, *, cwd, **_kwargs) -> CommandResult:
        argv = tuple(str(value) for value in command)
        cwd.mkdir(parents=True, exist_ok=True)
        return CommandResult(argv, 1, "", "Fatal error: incompatible runtime settings", cwd)


class _GpuUpdateIncompatibleRunner:
    def run(self, command, *, cwd, **_kwargs) -> CommandResult:
        argv = [str(value) for value in command]
        cwd.mkdir(parents=True, exist_ok=True)
        if "-update" in argv and argv[argv.index("-update") + 1] == "gpu":
            return CommandResult(
                tuple(argv), 1, "",
                "Fatal error: GPU update requires usable update groups", cwd,
            )
        return CommandResult(
            tuple(argv), 124,
            "starting mdrun 'Protein in water'\nstep 200: resetting all time and cycle counters\n",
            "", cwd,
        )


class _ConcurrentThroughputRunner(_FakeRunner):
    def __init__(self, *, concurrent_speed: float = 230.0) -> None:
        super().__init__()
        self.concurrent_speed = concurrent_speed
        self._lock = threading.Lock()
        self._active = 0
        self.max_active = 0

    def run(self, command, *, cwd, **_kwargs) -> CommandResult:
        argv = [str(value) for value in command]
        with self._lock:
            self.calls.append(argv)
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            cwd.mkdir(parents=True, exist_ok=True)
            is_throughput = "throughput_02" in cwd.parts
            if is_throughput:
                time.sleep(0.03)
                speed = self.concurrent_speed
            else:
                speed = 420.0 if argv[argv.index("-update") + 1] == "gpu" else 120.0
            hours = 24.0 / speed
            (cwd / "benchmark.log").write_text(
                f"Performance: {speed:.3f} {hours:.6f}\n", encoding="utf-8",
            )
            return CommandResult(tuple(argv), 0, "", "", cwd)
        finally:
            with self._lock:
                self._active -= 1


def test_benchmark_ranks_parameters_writes_reports_and_applies_winner(tmp_path: Path) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    runner = _FakeRunner()
    result = benchmark_mdrun(tmp_path, tpr, _config(), runner, "gmx")
    assert result["best"]["ns_per_day"] == 420.0
    assert result["best"]["gpu_policy"] == "gpu-priority"
    assert len(runner.calls) <= 8
    assert (tmp_path / "reports" / "gromacs_benchmark.json").is_file()
    markdown = (tmp_path / "reports" / "gromacs_benchmark.md").read_text(encoding="utf-8")
    assert "ns/day" in markdown and "MPI ranks" in markdown and "完整参数" in markdown
    assert (tmp_path / "reports" / "gromacs_benchmark.csv").is_file()
    progress = json.loads(
        (tmp_path / "reports" / "gromacs_benchmark_progress.json").read_text(encoding="utf-8")
    )
    assert progress["status"] == "PASS" and progress["total"] <= 8
    applied = apply_benchmark_hardware(_config(), result)
    assert applied["hardware"]["gpu_offload_policy"] == "gpu-priority"
    assert applied["hardware"]["benchmark_ns_per_day"] == 420.0

    # An identical TPR/config reuses the auditable result instead of spending
    # another round of compute time.
    cached_runner = _FakeRunner()
    cached = benchmark_mdrun(tmp_path, tpr, _config(), cached_runner, "gmx")
    assert cached["fingerprint"] == result["fingerprint"]
    assert cached_runner.calls == []


def test_explicit_production_cuda_graphs_switch_wins_over_benchmark_result() -> None:
    config = _config()
    config["hardware"]["cuda_graphs"] = True
    result = {
        "fingerprint": "abc",
        "best": {"ns_per_day": 123.0, "hardware": {
            "use_gpu": True, "gpu_target_percent": 60, "cuda_graphs": False,
        }},
        "recommended_hardware": {
            "use_gpu": True, "gpu_target_percent": 60, "cuda_graphs": False,
        },
    }
    applied = apply_benchmark_hardware(config, result)
    assert applied["hardware"]["cuda_graphs"] is True


def test_throughput_goal_runs_two_isolated_jobs_and_applies_aggregate_winner(
    tmp_path: Path,
) -> None:
    tpr = tmp_path / "09_md" / "replica_001" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    runner = _ConcurrentThroughputRunner(concurrent_speed=230.0)

    result = benchmark_mdrun(tmp_path, tpr, _config(throughput=True), runner, "gmx")

    probe = result["throughput_probe"]
    assert runner.max_active == 2
    assert probe["status"] == "PASS"
    assert probe["aggregate_ns_per_day"] == 460.0
    assert probe["selected"] is True
    assert result["recommended_hardware"]["production_parallel_jobs"] == 2
    assert result["recommended_hardware"]["openmp_threads"] == 6
    applied = apply_benchmark_hardware(_config(throughput=True), result)
    assert applied["hardware"]["production_parallel_jobs"] == 2
    assert applied["hardware"]["benchmark_aggregate_ns_per_day"] == 460.0


def test_throughput_probe_keeps_single_job_when_aggregate_gain_is_too_small(
    tmp_path: Path,
) -> None:
    tpr = tmp_path / "09_md" / "replica_001" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    result = benchmark_mdrun(
        tmp_path, tpr, _config(throughput=True),
        _ConcurrentThroughputRunner(concurrent_speed=210.0), "gmx",
    )
    assert result["throughput_probe"]["aggregate_ns_per_day"] == 420.0
    assert result["throughput_probe"]["selected"] is False
    assert result["recommended_hardware"]["production_parallel_jobs"] == 1


def test_automatic_benchmark_timeout_falls_back_without_blocking_md(tmp_path: Path) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    runner = _TimeoutRunner()

    result = benchmark_mdrun(
        tmp_path, tpr, _config(), runner, "gmx", allow_fallback=True,
    )

    assert result["status"] == "FALLBACK"
    assert result["best"] is None
    assert result["fallback_hardware"]["openmp_threads"] == 12
    assert result["fallback_candidate"] == "candidate_01"
    assert all(item["status"] == "TIMEOUT" for item in result["candidates"])
    progress = json.loads(
        (tmp_path / "reports" / "gromacs_benchmark_progress.json").read_text(encoding="utf-8")
    )
    assert progress["status"] == "FALLBACK"
    assert "继续正式 MD" in progress["detail"]
    assert "已成功启动 mdrun" in (
        tmp_path / "reports" / "gromacs_benchmark.md"
    ).read_text(encoding="utf-8")


def test_progress_write_retries_a_transient_windows_lock(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    real_replace = benchmark_module.os.replace
    attempts = 0
    delays: list[float] = []

    def transient_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError(
                13, "simulated transient Windows lock", str(destination)
            )
        return real_replace(source, destination)

    monkeypatch.setattr(benchmark_module.os, "replace", transient_replace)
    monkeypatch.setattr(benchmark_module.time, "sleep", delays.append)

    path = benchmark_module._write_progress(tmp_path, {"status": "RUNNING"})

    assert attempts == 3
    assert delays == list(benchmark_module._PROGRESS_REPLACE_RETRY_DELAYS[:2])
    assert json.loads(path.read_text(encoding="utf-8")) == {"status": "RUNNING"}
    assert not path.with_suffix(".json.tmp").exists()


def test_progress_write_raises_after_windows_lock_retry_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    path = tmp_path / "reports" / "gromacs_benchmark_progress.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"status": "OLD"}', encoding="utf-8")
    attempts = 0
    delays: list[float] = []

    def locked_replace(_source, destination):
        nonlocal attempts
        attempts += 1
        raise PermissionError(
            13, "simulated persistent Windows lock", str(destination)
        )

    monkeypatch.setattr(benchmark_module.os, "replace", locked_replace)
    monkeypatch.setattr(benchmark_module.time, "sleep", delays.append)

    with pytest.raises(PermissionError, match="persistent Windows lock"):
        benchmark_module._write_progress(tmp_path, {"status": "NEW"})

    assert attempts == len(benchmark_module._PROGRESS_REPLACE_RETRY_DELAYS) + 1
    assert delays == list(benchmark_module._PROGRESS_REPLACE_RETRY_DELAYS)
    assert json.loads(path.read_text(encoding="utf-8")) == {"status": "OLD"}
    assert json.loads(path.with_suffix(".json.tmp").read_text(encoding="utf-8")) == {
        "status": "NEW"
    }


def test_progress_write_does_not_retry_non_permission_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    attempts = 0
    delays: list[float] = []

    def invalid_replace(_source, _destination):
        nonlocal attempts
        attempts += 1
        raise OSError("simulated non-lock filesystem failure")

    monkeypatch.setattr(benchmark_module.os, "replace", invalid_replace)
    monkeypatch.setattr(benchmark_module.time, "sleep", delays.append)

    with pytest.raises(OSError, match="non-lock filesystem failure"):
        benchmark_module._write_progress(tmp_path, {"status": "NEW"})

    assert attempts == 1
    assert delays == []


def test_manual_benchmark_keeps_strict_all_failed_error(tmp_path: Path) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    with pytest.raises(ValidationError, match="全部 GROMACS"):
        benchmark_mdrun(tmp_path, tpr, _config(), _TimeoutRunner(), "gmx")


def test_automatic_benchmark_does_not_hide_all_fatal_failures(tmp_path: Path) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")
    with pytest.raises(ValidationError, match="全部 GROMACS"):
        benchmark_mdrun(
            tmp_path, tpr, _config(), _FatalRunner(), "gmx", allow_fallback=True,
        )


def test_fallback_uses_first_started_candidate_after_gpu_update_fatal(
    tmp_path: Path,
) -> None:
    tpr = tmp_path / "09_md" / "md.tpr"
    tpr.parent.mkdir(parents=True)
    tpr.write_bytes(b"real-system-tpr")

    result = benchmark_mdrun(
        tmp_path, tpr, _config(), _GpuUpdateIncompatibleRunner(), "gmx",
        allow_fallback=True,
    )

    assert result["status"] == "FALLBACK"
    fallback = next(
        item for item in result["candidates"]
        if item["identifier"] == result["fallback_candidate"]
    )
    assert fallback["label"] == "GPU PP/PME + CPU update"
    assert result["fallback_hardware"]["gpu_target_percent"] == 60
    assert result["fallback_hardware"]["gpu_offload_policy"] == "mixed-balanced"


def test_resume_benchmark_skip_is_visible_and_preserves_old_report(tmp_path: Path) -> None:
    old_report = tmp_path / "reports" / "gromacs_benchmark.md"
    old_report.parent.mkdir(parents=True)
    old_report.write_text("old diagnostic\n", encoding="utf-8")

    record = record_benchmark_skip(tmp_path, "已有 .cpt，跳过自动测速")

    assert old_report.read_text(encoding="utf-8") == "old diagnostic\n"
    assert json.loads(record.read_text(encoding="utf-8"))["status"] == "SKIPPED_RESUME"
    progress = json.loads(
        (tmp_path / "reports" / "gromacs_benchmark_progress.json").read_text(encoding="utf-8")
    )
    assert progress["status"] == "SKIPPED_RESUME"


def test_cli_and_gui_expose_benchmark_controls_and_parameter_table() -> None:
    args = parser().parse_args([
        "benchmark", "--config", "project.yaml", "--steps", "9000", "--force",
    ])
    assert args.command == "benchmark" and args.steps == 9000 and args.force
    window = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    simulation = (ROOT / "workflow" / "simulation.py").read_text(encoding="utf-8")
    for token in (
        "self.auto_benchmark", "self.benchmark_steps", "self.benchmark_status_label",
        "打开测速参数表", "最快参数",
    ):
        assert token in window
    assert "benchmark_mdrun" in simulation
    assert "apply_benchmark_hardware" in simulation
    assert "if resume_cpt is not None:" in simulation
    assert "allow_fallback=True" in simulation


def test_default_configuration_preserves_old_projects_but_gui_enables_quick_benchmark() -> None:
    text = (ROOT / "configs" / "default.yaml").read_text(encoding="utf-8")
    assert "auto_benchmark: false" in text
    assert "benchmark_steps: 1000" in text
    assert "benchmark_timeout_seconds: 60" in text
    window = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    assert "self.auto_benchmark.setChecked(True)" in window
    payload = json.loads((ROOT / "config" / "download_manifest.yaml").read_text(encoding="utf-8"))
    assert payload["artifacts"]["gromacs_source"]["version"] >= "2024"
