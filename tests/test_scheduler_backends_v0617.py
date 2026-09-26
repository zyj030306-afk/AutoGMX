from __future__ import annotations

import shlex
import subprocess
from types import SimpleNamespace

import pytest

from server.execution import (
    ExecutionSpecError,
    JobSpec,
    ResourceRequest,
    SchedulerRequest,
    SlurmBackend,
    backend_for_scheduler,
)


def _job() -> JobSpec:
    return JobSpec(
        name="autogmx-test",
        working_directory="/work/project",
        command=("autogmx-server", "worker", "--config", "config/project.yaml"),
        resources=ResourceRequest(nodes=1, mpi_ranks=2, omp_threads=8, gpu_count=1, memory="16G", walltime="24:00:00"),
        scheduler=SchedulerRequest(scheduler="slurm", partition="P4", account="acct", qos="normal"),
        stdout="logs/job.out",
        stderr="logs/job.err",
        execution_instance_id="run-1",
    )


def test_slurm_render_maps_job_spec_resources_without_gromacs() -> None:
    script = SlurmBackend().render(_job())
    assert "#SBATCH --nodes=1" in script
    assert "#SBATCH --ntasks=2" in script
    assert "#SBATCH --cpus-per-task=8" in script
    assert "#SBATCH --gres=gpu:1" in script
    assert "#SBATCH --mem=16384M" in script
    assert "#SBATCH --time=24:00:00" in script
    assert "#SBATCH --partition=P4" in script
    assert "#SBATCH --account=acct" in script
    assert "gmx mdrun" not in script


def test_slurm_directive_block_precedes_all_executable_statements() -> None:
    lines = SlurmBackend().render(_job()).splitlines()
    directive_indices = [index for index, line in enumerate(lines) if line.startswith("#SBATCH ")]
    assert directive_indices
    last_directive = max(directive_indices)
    assert lines[0] == "#!/usr/bin/env bash"
    assert all(
        not line.strip() or line.startswith("#") or line.startswith("#SBATCH ")
        for line in lines[:last_directive + 1]
    )
    assert lines[last_directive + 1] == "set -Eeuo pipefail"


def test_slurm_directive_fields_quote_spaces_and_cannot_add_options() -> None:
    job = JobSpec(
        name="job --dependency=afterok:8",
        working_directory="/work/safe directory",
        command=("autogmx-server", "worker"),
        scheduler=SchedulerRequest(
            scheduler="slurm", partition="part --exclusive", queue="part --exclusive",
            account="acct --dependency=afterok:8", qos="normal qos",
            constraint="gpu type", reservation="research pool",
        ),
        stdout="logs/worker --dependency=afterok:8.log",
        stderr="/shared/logs/worker --dependency=afterok:8.err",
    )
    script = SlurmBackend().render(job)
    values = {}
    for line in script.splitlines():
        if line.startswith("#SBATCH --") and "=" in line:
            option, encoded = line.removeprefix("#SBATCH ").split("=", 1)
            values[option] = shlex.split(encoded)
    assert values["--job-name"] == ["job --dependency=afterok:8"]
    assert values["--partition"] == ["part --exclusive"]
    assert values["--account"] == ["acct --dependency=afterok:8"]
    assert values["--qos"] == ["normal qos"]
    assert values["--constraint"] == ["gpu type"]
    assert values["--reservation"] == ["research pool"]
    assert values["--chdir"] == ["/work/safe directory"]
    assert values["--output"] == ["/work/safe directory/logs/worker --dependency=afterok:8.log"]
    assert values["--error"] == ["/shared/logs/worker --dependency=afterok:8.err"]
    assert not any(line.startswith("#SBATCH --dependency") for line in script.splitlines())


@pytest.mark.parametrize("field", ["name", "partition", "queue", "account", "qos", "constraint", "reservation", "stdout", "stderr"])
@pytest.mark.parametrize("unsafe", ["bad'quote", 'bad"quote', r"bad\\path"])
def test_slurm_directive_fields_reject_quotes_and_backslashes(field: str, unsafe: str) -> None:
    job_values = {"name": "safe", "working_directory": "/work/project", "command": ("autogmx-server", "worker")}
    scheduler_values = {"scheduler": "slurm"}
    if field in {"stdout", "stderr"}:
        job_values[field] = unsafe
    elif field == "name":
        job_values[field] = unsafe
    else:
        scheduler_values[field] = unsafe
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(**job_values, scheduler=SchedulerRequest(**scheduler_values)))


@pytest.mark.parametrize("field", ["name", "partition", "queue", "account", "qos", "constraint", "reservation", "stdout", "stderr"])
def test_slurm_directive_injection_text_remains_one_encoded_value(field: str) -> None:
    dangerous = "safe --dependency=afterok:8"
    job_values = {"name": "safe", "working_directory": "/work/project", "command": ("autogmx-server", "worker")}
    scheduler_values = {"scheduler": "slurm"}
    if field in {"stdout", "stderr"}:
        job_values[field] = dangerous
    elif field == "name":
        job_values[field] = dangerous
    else:
        scheduler_values[field] = dangerous
    script = SlurmBackend().render(JobSpec(**job_values, scheduler=SchedulerRequest(**scheduler_values)))
    assert not any(line.startswith("#SBATCH --dependency") for line in script.splitlines())


def test_slurm_relative_log_paths_cannot_escape_explicit_working_directory() -> None:
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(
            name="safe", working_directory="/work/project", command=("autogmx-server", "worker"),
            scheduler=SchedulerRequest(scheduler="slurm"), stdout="../outside.log",
        ))


def test_slurm_submit_parses_parsable_output_and_uses_no_shell() -> None:
    calls: list[dict] = []

    def runner(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return SimpleNamespace(returncode=0, stdout="12345;cluster-a\n", stderr="")

    result = SlurmBackend(runner=runner).submit(_job())
    assert result.success
    assert result.job_id == "12345"
    assert calls[0]["command"] == ["sbatch", "--parsable"]
    assert calls[0]["input"].startswith("#!/usr/bin/env bash")
    assert calls[0]["shell"] is not True


def test_slurm_submit_malformed_success_is_ambiguous_and_not_retried() -> None:
    calls: list[list[str]] = []

    def runner(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="accepted by site wrapper\n", stderr="")

    result = SlurmBackend(runner=runner).submit(_job())
    assert result.ambiguous
    assert result.status == "AMBIGUOUS"
    assert result.job_id is None
    assert calls == [["sbatch", "--parsable"]]


def test_slurm_submit_multiple_success_ids_is_ambiguous_and_not_retried() -> None:
    calls: list[list[str]] = []

    def runner(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="12345\n67890\n", stderr="")

    result = SlurmBackend(runner=runner).submit(_job())
    assert result.status == "AMBIGUOUS"
    assert result.ambiguous is True
    assert result.job_id is None
    assert calls == [["sbatch", "--parsable"]]


def test_slurm_submit_timeout_is_ambiguous_and_preserves_streams() -> None:
    def runner(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], output="partial", stderr="diagnostic")

    result = SlurmBackend(runner=runner, timeout_seconds=2).submit(_job())
    assert result.status == "AMBIGUOUS"
    assert result.ambiguous is True
    assert result.return_code == 124
    assert result.stdout == "partial"
    assert result.stderr == "diagnostic"


def test_slurm_status_normalizes_squeue_states() -> None:
    outputs = iter([
        SimpleNamespace(returncode=0, stdout="PD|Priority\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="R|None\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="CD|None\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="F|NonZeroExit\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="CA|User\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="TO|TimeLimit\n", stderr=""),
        SimpleNamespace(returncode=0, stdout="PR|Preempted\n", stderr=""),
    ])

    def runner(command, **kwargs):
        return next(outputs)

    backend = SlurmBackend(runner=runner)
    assert [backend.status("123").state for _ in range(7)] == [
        "PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "PREEMPTED",
    ]


def test_slurm_cancel_uses_canonical_job_id() -> None:
    seen: list[list[str]] = []

    def runner(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    result = SlurmBackend(runner=runner).cancel("12345")
    assert result.cancelled
    assert seen == [["scancel", "12345"]]


def test_slurm_cancel_preserves_canonical_array_task_id() -> None:
    seen: list[list[str]] = []

    def runner(command, **kwargs):
        seen.append(command)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    result = SlurmBackend(runner=runner).cancel("12345_6")
    assert result.cancelled
    assert seen == [["scancel", "12345_6"]]


def test_slurm_cancel_timeout_is_explicitly_ambiguous() -> None:
    def runner(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], output="partial", stderr="diagnostic")

    result = SlurmBackend(runner=runner, timeout_seconds=2).cancel("12345")
    assert result.cancelled is False
    assert result.ambiguous is True
    assert result.return_code == 124
    assert result.stdout == "partial"
    assert result.stderr == "diagnostic"


def test_slurm_custom_gpu_form_is_allow_listed_and_matches_request() -> None:
    job = JobSpec(
        name="autogmx-test",
        working_directory="/work/project",
        command=("autogmx-server", "worker"),
        resources=ResourceRequest(gpu_count=2),
        scheduler=SchedulerRequest(
            scheduler="slurm", gpu_resource_style="custom",
            extra_options=("--gpus-per-node=2", "--exclusive"),
        ),
    )
    script = SlurmBackend().render(job)
    assert "#SBATCH --gpus-per-node=2" in script
    assert "#SBATCH --gres=" not in script
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(
            name="autogmx-test", working_directory="/work/project",
            command=("autogmx-server", "worker"), resources=ResourceRequest(gpu_count=2),
            scheduler=SchedulerRequest(
                scheduler="slurm", gpu_resource_style="custom", extra_options=("--gpus=1",),
            ),
        ))


def test_slurm_extra_options_are_allow_listed_and_cannot_override_gpu_style() -> None:
    with pytest.raises(ExecutionSpecError):
        SchedulerRequest(scheduler="slurm", extra_options=("--nodes=2",))
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(
            name="autogmx-test", working_directory="/work/project",
            command=("autogmx-server", "worker"), resources=ResourceRequest(gpu_count=1),
            scheduler=SchedulerRequest(scheduler="slurm", extra_options=("--gpus=1",)),
        ))


@pytest.mark.parametrize(
    "extra",
    ["--gres=gpu:a100:9", "--gpus=-1", "--gpus", "--gpus-per-node", "--gpu-bind=closest"],
)
def test_all_gpu_named_extra_options_are_strictly_validated(extra: str) -> None:
    with pytest.raises(ExecutionSpecError):
        SchedulerRequest(scheduler="slurm", gpu_resource_style="custom", extra_options=(extra,))


def test_custom_gpu_style_rejects_duplicate_or_noncustom_extra_gpu_directives() -> None:
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(
            name="safe", working_directory="/work/project", command=("autogmx-server", "worker"),
            resources=ResourceRequest(gpu_count=1), scheduler=SchedulerRequest(
                scheduler="slurm", gpu_resource_style="custom",
                extra_options=("--gpus=1", "--gres=gpu:1"),
            ),
        ))
    with pytest.raises(ExecutionSpecError):
        SlurmBackend().render(JobSpec(
            name="safe", working_directory="/work/project", command=("autogmx-server", "worker"),
            resources=ResourceRequest(gpu_count=1), scheduler=SchedulerRequest(
                scheduler="slurm", gpu_resource_style="gres", extra_options=("--gpus=1",),
            ),
        ))


def test_explicit_slurm_fails_closed_when_any_required_tool_is_missing(monkeypatch) -> None:
    monkeypatch.setattr("server.execution.shutil.which", lambda command: None)
    backend = SlurmBackend(sbatch="missing-sbatch", squeue="missing-squeue", sacct="missing-sacct", scancel="missing-scancel")
    validation = backend.validate_environment()
    assert validation["status"] == "REQUIRED/MISSING"
    assert validation["missing"] == ["sbatch", "squeue", "sacct", "scancel"]
    with pytest.raises(ExecutionSpecError):
        backend_for_scheduler("slurm", slurm=backend)


def test_slurm_timeout_is_bounded_and_positive() -> None:
    with pytest.raises(ExecutionSpecError):
        SlurmBackend(timeout_seconds=0)
    with pytest.raises(ExecutionSpecError):
        SlurmBackend(timeout_seconds=301)
