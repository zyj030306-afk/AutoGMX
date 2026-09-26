"""Pure cuFFT recovery planning regressions for AutoGMX 0.6.08."""

from pathlib import Path
from typing import Sequence

import pytest

from workflow.errors import CommandExecutionError, WorkflowCancelled
from workflow.mdrun_recovery import (
    MdrunFallback,
    is_cufft_execution_failure,
    plan_cufft_fallbacks,
    plan_cufft_startup_fallbacks,
)
from workflow.runner import CommandResult
from workflow.simulation import MdrunInvocation, _run_mdrun_batch


CUFFT_TEXT = "Fatal error:\ncuFFT R2C execution failure (error code 6)"


def invocation_with_checkpoint(
    tmp_path: Path, *, graphs: bool,
) -> MdrunInvocation:
    tpr = tmp_path / "md.tpr"
    cpt = tmp_path / "md.cpt"
    tpr.write_bytes(b"tpr")
    cpt.write_bytes(b"checkpoint")
    return MdrunInvocation(
        command=(
            "gmx", "mdrun", "-deffnm", "md", "-nb", "gpu",
            "-pme", "gpu", "-bonded", "gpu", "-update", "gpu",
        ),
        cwd=tmp_path,
        required_inputs=(tpr,),
        expected_outputs=(tmp_path / "md.gro", tmp_path / "md.edr"),
        environment=(("GMX_CUDA_GRAPH", "1"),) if graphs else (),
    )


class ScriptedRunner:
    def __init__(self, outcomes: list[Exception | None]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, object]] = []

    def run(
        self,
        command,
        *,
        cwd,
        env=None,
        required_inputs=(),
        expected_outputs=(),
    ):
        self.calls.append({
            "command": tuple(command),
            "cwd": Path(cwd),
            "env": dict(env or {}),
            "required_inputs": tuple(required_inputs),
            "expected_outputs": tuple(expected_outputs),
        })
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome
        return CommandResult(
            tuple(command), 0, "Finished mdrun", "", Path(cwd),
        )


@pytest.mark.parametrize(
    "message",
    [
        "Fatal error:\ncuFFT R2C execution failure (error code 6)",
        "CUFFT_EXEC_FAILED while executing R2C transform",
        "CUFFT_EXEC_FAILED",
        "cuFFT returned error code 6",
    ],
)
def test_exact_cufft_execution_failures_are_classified(message: str) -> None:
    assert is_cufft_execution_failure(
        ["gmx", "mdrun", "-deffnm", "md"], message,
    )


@pytest.mark.parametrize(
    "command",
    [
        [r"C:\GROMACS\bin\gmx.exe", "mdrun"],
        ["/opt/gromacs/bin/gmx_mpi", "mdrun"],
        ["mpirun", "-np", "2", "/opt/gromacs/bin/gmx_mpi", "mdrun"],
        [
            r"C:\MPI\mpiexec.exe", "-n", "4",
            r"C:\GROMACS\bin\gmx_mpi.exe", "mdrun",
        ],
    ],
)
def test_only_gmx_mdrun_command_forms_are_classified(
    command: Sequence[str],
) -> None:
    assert is_cufft_execution_failure(
        command, "cuFFT R2C execution failure (error code 6)",
    )


@pytest.mark.parametrize(
    "message",
    [
        "cuFFT transform details\nR2C\nexecution failure (error code 6)",
        "R2C transform failed:\nCUFFT_EXEC_FAILED",
    ],
)
def test_cufft_r2c_failure_markers_allow_newlines_and_reverse_order(
    message: str,
) -> None:
    assert is_cufft_execution_failure(["gmx", "mdrun"], message)


@pytest.mark.parametrize(
    "command,message",
    [
        (["gmx", "grompp"], "cuFFT R2C execution failure (error code 6)"),
        (
            ["gmx", "grompp", "-o", "mdrun"],
            "cuFFT R2C execution failure (error code 6)",
        ),
        (["echo", "mdrun"], "cuFFT R2C execution failure (error code 6)"),
        (
            ["mpirun", "-np", "2", "echo", "gmx", "mdrun"],
            "CUFFT_EXEC_FAILED",
        ),
        (["gmx", "mdrun"], "LINCS warning"),
        (["gmx", "mdrun"], "Particle coordinate is nan"),
        (["gmx", "mdrun"], "CUDA error: invalid argument"),
        (["gmx", "mdrun"], "R2C execution failure"),
        (["gmx", "mdrun"], "cuFFT execution failure"),
        (["gmx", "mdrun"], "cuFFT R2C transform initialized"),
        (
            ["gmx", "mdrun"],
            "cuFFT R2C transform initialized\nCPU task execution failed",
        ),
        (
            ["gmx", "mdrun"],
            "cuFFT plan ready; R2C transform enabled\n"
            "Domain decomposition execution failure",
        ),
    ],
)
def test_unrelated_failures_are_not_classified(
    command: Sequence[str], message: str,
) -> None:
    assert not is_cufft_execution_failure(command, message)


def _option(command: Sequence[str], flag: str) -> str | None:
    values = list(command)
    try:
        return values[values.index(flag) + 1]
    except (ValueError, IndexError):
        return None


def test_plans_require_nonempty_stem_checkpoint(tmp_path: Path) -> None:
    command = ["gmx", "mdrun", "-deffnm", "md", "-pme", "gpu"]
    environment = {"GMX_CUDA_GRAPH": "1", "GMX_GPU_ID": "0"}

    assert plan_cufft_fallbacks(command, tmp_path, environment) == ()
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")

    plans = plan_cufft_fallbacks(command, tmp_path, environment)

    assert all(isinstance(plan, MdrunFallback) for plan in plans)
    assert [plan.level for plan in plans] == [1, 2]
    assert dict(plans[0].environment) == {
        "GMX_CUDA_GRAPH": "0",
        "GMX_GPU_ID": "0",
    }
    assert plans[0].command[-3:] == ("-cpi", "md.cpt", "-append")
    assert plans[0].checkpoint == tmp_path / "md.cpt"
    assert _option(plans[1].command, "-nb") == "gpu"
    assert _option(plans[1].command, "-pme") == "cpu"
    assert _option(plans[1].command, "-bonded") == "cpu"
    assert _option(plans[1].command, "-update") == "cpu"


def test_empty_checkpoint_is_not_safe_for_fallback(tmp_path: Path) -> None:
    (tmp_path / "md.cpt").touch()

    assert plan_cufft_fallbacks(
        ["gmx", "mdrun", "-deffnm", "md"],
        tmp_path,
        {"GMX_CUDA_GRAPH": "1"},
    ) == ()


def test_startup_fallback_plans_do_not_require_checkpoint(tmp_path: Path) -> None:
    plans = plan_cufft_startup_fallbacks(
        ["gmx", "mdrun", "-deffnm", "md", "-nb", "gpu", "-pme", "gpu"],
        tmp_path,
        {"GMX_CUDA_GRAPH": "1"},
    )

    assert [plan.level for plan in plans] == [1, 2]
    assert all(plan.checkpoint is None for plan in plans)
    assert all(plan.archive_before_run for plan in plans)
    assert all("-cpi" not in plan.command and "-append" not in plan.command for plan in plans)
    assert _option(plans[-1].command, "-pme") == "cpu"
    assert _option(plans[-1].command, "-bonded") == "cpu"
    assert _option(plans[-1].command, "-update") == "cpu"


def test_startup_fallback_archives_partial_outputs_before_retry(tmp_path: Path) -> None:
    class StartupRunner(ScriptedRunner):
        def run(self, command, *, cwd, env=None, required_inputs=(), expected_outputs=()):
            if not self.calls:
                (Path(cwd) / "md.log").write_text("starting mdrun\n", encoding="utf-8")
                self.calls.append({
                    "command": tuple(command), "cwd": Path(cwd), "env": dict(env or {}),
                    "required_inputs": tuple(required_inputs), "expected_outputs": tuple(expected_outputs),
                })
                raise CommandExecutionError(CUFFT_TEXT)
            result = super().run(
                command, cwd=cwd, env=env,
                required_inputs=required_inputs, expected_outputs=expected_outputs,
            )
            for path in expected_outputs:
                Path(path).write_text("complete", encoding="utf-8")
            return result

    tpr = tmp_path / "md.tpr"
    tpr.write_bytes(b"tpr")
    item = MdrunInvocation(
        command=("gmx", "mdrun", "-deffnm", "md", "-nb", "gpu", "-pme", "gpu"),
        cwd=tmp_path,
        required_inputs=(tpr,),
        expected_outputs=(tmp_path / "md.gro", tmp_path / "md.edr"),
        environment=(("GMX_CUDA_GRAPH", "1"),),
        startup_clean=True,
    )
    runner = StartupRunner([None])

    _run_mdrun_batch(runner, [item], parallel_jobs=1)

    assert len(runner.calls) == 2
    assert runner.calls[1]["env"]["GMX_CUDA_GRAPH"] == "0"
    assert "-cpi" not in runner.calls[1]["command"]
    assert (tmp_path / "md.gro").is_file()
    archives = list(tmp_path.glob(".md.cufft_startup_failed_*/manifest.json"))
    assert len(archives) == 1
    assert (archives[0].parent / "md.log").is_file()


@pytest.mark.parametrize("environment", [{}, {"GMX_CUDA_GRAPH": "0"}])
def test_graphs_already_disabled_skips_level_one(
    tmp_path: Path, environment: dict[str, str],
) -> None:
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")

    plans = plan_cufft_fallbacks(
        ["gmx", "mdrun", "-deffnm", "md"], tmp_path, environment,
    )

    assert [plan.level for plan in plans] == [2]
    assert dict(plans[0].environment)["GMX_CUDA_GRAPH"] == "0"


def test_planning_is_immutable_and_rewrites_existing_options(tmp_path: Path) -> None:
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")
    command = [
        "gmx", "mdrun", "-deffnm", "md", "-nb", "cpu", "-pme", "gpu",
        "-bonded", "gpu", "-update", "gpu", "-cpi", "old.cpt", "-append",
    ]
    environment = {"GMX_CUDA_GRAPH": "1"}
    original_command = list(command)
    original_environment = dict(environment)

    plans = plan_cufft_fallbacks(command, tmp_path, environment)

    assert command == original_command
    assert environment == original_environment
    assert plans[0].command.count("-cpi") == 1
    assert "old.cpt" not in plans[0].command
    assert plans[0].command.count("-append") == 1
    assert tuple(plans[0].command[:12]) == tuple(command[:12])
    assert plans[1].command.count("-nb") == 1
    assert plans[1].command.count("-pme") == 1
    assert plans[1].command.count("-bonded") == 1
    assert plans[1].command.count("-update") == 1
    assert _option(plans[1].command, "-nb") == "gpu"
    assert _option(plans[1].command, "-pme") == "cpu"
    assert _option(plans[1].command, "-bonded") == "cpu"
    assert _option(plans[1].command, "-update") == "cpu"


@pytest.mark.parametrize(
    "command",
    [
        ["gmx", "mdrun"],
        ["gmx", "mdrun", "-deffnm"],
        ["gmx", "mdrun", "-deffnm", "md", "-deffnm", "other"],
    ],
)
def test_planning_requires_exactly_one_deffnm_value(
    tmp_path: Path, command: Sequence[str],
) -> None:
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")

    assert plan_cufft_fallbacks(
        command, tmp_path, {"GMX_CUDA_GRAPH": "1"},
    ) == ()


def test_planning_rejects_deffnm_outside_the_working_directory(
    tmp_path: Path,
) -> None:
    run_directory = tmp_path / "run"
    outside_directory = tmp_path / "outside"
    run_directory.mkdir()
    outside_directory.mkdir()
    (outside_directory / "md.cpt").write_bytes(b"checkpoint")

    for stem in (
        str(outside_directory / "md"),
        "../outside/md",
        r"..\outside\md",
    ):
        assert plan_cufft_fallbacks(
            ["gmx", "mdrun", "-deffnm", stem],
            run_directory,
            {"GMX_CUDA_GRAPH": "1"},
        ) == ()


@pytest.mark.parametrize("stem", ["nested/md", r"nested\md"])
def test_planning_rejects_deffnm_directory_components(
    tmp_path: Path, stem: str,
) -> None:
    nested = tmp_path / "nested"
    nested.mkdir()
    (nested / "md.cpt").write_bytes(b"checkpoint")

    assert plan_cufft_fallbacks(
        ["gmx", "mdrun", "-deffnm", stem],
        tmp_path,
        {"GMX_CUDA_GRAPH": "1"},
    ) == ()


def test_inherited_cuda_graph_setting_is_used_unless_explicitly_overridden(
    tmp_path: Path,
) -> None:
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")
    command = ["gmx", "mdrun", "-deffnm", "md"]
    inherited = {"GMX_CUDA_GRAPH": "1"}

    inherited_plans = plan_cufft_fallbacks(
        command, tmp_path, {}, inherited_environment=inherited,
    )
    explicit_plans = plan_cufft_fallbacks(
        command,
        tmp_path,
        {"GMX_CUDA_GRAPH": "0"},
        inherited_environment=inherited,
    )

    assert [plan.level for plan in inherited_plans] == [1, 2]
    assert [plan.level for plan in explicit_plans] == [2]
    assert all(
        dict(plan.environment)["GMX_CUDA_GRAPH"] == "0"
        for plan in (*inherited_plans, *explicit_plans)
    )


def test_cufft_failure_disables_graphs_then_succeeds(tmp_path: Path) -> None:
    item = invocation_with_checkpoint(tmp_path, graphs=True)
    runner = ScriptedRunner([CommandExecutionError(CUFFT_TEXT), None])

    _run_mdrun_batch(runner, [item], parallel_jobs=1)

    assert len(runner.calls) == 2
    assert runner.calls[1]["env"]["GMX_CUDA_GRAPH"] == "0"
    assert _option(runner.calls[1]["command"], "-pme") == "gpu"


def test_two_cufft_failures_reach_cpu_pme_and_stop_after_success(
    tmp_path: Path,
) -> None:
    runner = ScriptedRunner([
        CommandExecutionError(CUFFT_TEXT),
        CommandExecutionError(CUFFT_TEXT),
        None,
    ])

    _run_mdrun_batch(
        runner,
        [invocation_with_checkpoint(tmp_path, graphs=True)],
        parallel_jobs=1,
    )

    assert len(runner.calls) == 3
    assert _option(runner.calls[2]["command"], "-pme") == "cpu"
    assert _option(runner.calls[2]["command"], "-update") == "cpu"


def test_batch_planning_uses_process_environment_when_invocation_omits_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMX_CUDA_GRAPH", "1")
    runner = ScriptedRunner([CommandExecutionError(CUFFT_TEXT), None])

    _run_mdrun_batch(
        runner,
        [invocation_with_checkpoint(tmp_path, graphs=False)],
        parallel_jobs=1,
    )

    assert len(runner.calls) == 2
    assert _option(runner.calls[1]["command"], "-pme") == "gpu"
    assert runner.calls[1]["env"]["GMX_CUDA_GRAPH"] == "0"


def test_explicit_invocation_environment_overrides_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GMX_CUDA_GRAPH", "1")
    item = invocation_with_checkpoint(tmp_path, graphs=False)
    item = MdrunInvocation(
        command=item.command,
        cwd=item.cwd,
        required_inputs=item.required_inputs,
        expected_outputs=item.expected_outputs,
        environment=(("GMX_CUDA_GRAPH", "0"),),
    )
    runner = ScriptedRunner([CommandExecutionError(CUFFT_TEXT), None])

    _run_mdrun_batch(runner, [item], parallel_jobs=1)

    assert len(runner.calls) == 2
    assert _option(runner.calls[1]["command"], "-pme") == "cpu"


def test_cufft_failure_without_checkpoint_is_not_retried(
    tmp_path: Path,
) -> None:
    item = invocation_with_checkpoint(tmp_path, graphs=True)
    (tmp_path / "md.cpt").unlink()
    runner = ScriptedRunner([CommandExecutionError(CUFFT_TEXT)])

    with pytest.raises(
        CommandExecutionError,
        match="没有非空的安全续跑检查点",
    ):
        _run_mdrun_batch(runner, [item], parallel_jobs=1)

    assert len(runner.calls) == 1


def test_unrelated_failure_is_propagated_as_the_same_object(
    tmp_path: Path,
) -> None:
    unrelated = RuntimeError("synthetic unrelated failure")
    runner = ScriptedRunner([unrelated])

    with pytest.raises(RuntimeError) as raised:
        _run_mdrun_batch(
            runner,
            [invocation_with_checkpoint(tmp_path, graphs=True)],
            parallel_jobs=1,
        )

    assert raised.value is unrelated
    assert len(runner.calls) == 1


def test_unrelated_fallback_failure_is_propagated_as_the_same_object(
    tmp_path: Path,
) -> None:
    unrelated = RuntimeError("synthetic unrelated fallback failure")
    runner = ScriptedRunner([
        CommandExecutionError(CUFFT_TEXT),
        unrelated,
    ])

    with pytest.raises(RuntimeError) as raised:
        _run_mdrun_batch(
            runner,
            [invocation_with_checkpoint(tmp_path, graphs=True)],
            parallel_jobs=1,
        )

    assert raised.value is unrelated
    assert len(runner.calls) == 2


def test_cancellation_with_cufft_text_is_never_retried(tmp_path: Path) -> None:
    cancelled = WorkflowCancelled(CUFFT_TEXT)
    runner = ScriptedRunner([cancelled])

    with pytest.raises(WorkflowCancelled) as raised:
        _run_mdrun_batch(
            runner,
            [invocation_with_checkpoint(tmp_path, graphs=True)],
            parallel_jobs=1,
        )

    assert raised.value is cancelled
    assert len(runner.calls) == 1


def test_cancellation_during_fallback_is_propagated_immediately(
    tmp_path: Path,
) -> None:
    cancelled = WorkflowCancelled(f"cancelled after {CUFFT_TEXT}")
    runner = ScriptedRunner([
        CommandExecutionError(CUFFT_TEXT),
        cancelled,
    ])

    with pytest.raises(WorkflowCancelled) as raised:
        _run_mdrun_batch(
            runner,
            [invocation_with_checkpoint(tmp_path, graphs=True)],
            parallel_jobs=1,
        )

    assert raised.value is cancelled
    assert len(runner.calls) == 2


def test_fallbacks_stop_after_three_calls_and_preserve_existing_outputs(
    tmp_path: Path,
) -> None:
    sentinels = {
        tmp_path / "md.xtc": b"trajectory-sentinel",
        tmp_path / "md.edr": b"energy-sentinel",
        tmp_path / "md.log": b"log-sentinel",
    }
    for path, content in sentinels.items():
        path.write_bytes(content)
    runner = ScriptedRunner([
        CommandExecutionError(CUFFT_TEXT),
        CommandExecutionError(CUFFT_TEXT),
        CommandExecutionError(CUFFT_TEXT),
    ])

    with pytest.raises(CommandExecutionError) as raised:
        _run_mdrun_batch(
            runner,
            [invocation_with_checkpoint(tmp_path, graphs=True)],
            parallel_jobs=1,
        )

    assert len(runner.calls) == 3
    assert "1 (disable CUDA Graphs)" in str(raised.value)
    assert "2 (GPU nonbonded with CPU PME/bonded/update)" in str(raised.value)
    assert all(path.read_bytes() == content for path, content in sentinels.items())
    assert (tmp_path / "md.cpt") in runner.calls[1]["required_inputs"]
    assert (tmp_path / "md.cpt") in runner.calls[2]["required_inputs"]
