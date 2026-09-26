from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from server.execution import (
    ExecutionPlan,
    ExecutionSpecError,
    JobSpec,
    ResourceRequest,
    SchedulerBackend,
    SchedulerRequest,
    SubmissionResult,
    SchedulerStatus,
    CancelResult,
    SlurmBackend,
    normalize_memory_mb,
    normalize_walltime_seconds,
)


def test_resource_request_normalizes_profile_units() -> None:
    resources = ResourceRequest(memory="16G", walltime="24:00:00", mpi_ranks=2, omp_threads=8)
    assert resources.memory_mb == 16384
    assert resources.walltime_seconds == 86400
    assert resources.cpu_cores == 16
    assert resources.to_dict()["gpu_count"] == 0


def test_resource_request_rejects_invalid_values() -> None:
    invalid_values = (
        lambda: ResourceRequest(nodes=0),
        lambda: ResourceRequest(mpi_ranks=False),
        lambda: ResourceRequest(omp_threads=1.5),
        lambda: ResourceRequest(gpu_count=-1),
        lambda: ResourceRequest(gpu_count=0.5),
        lambda: normalize_memory_mb("not-memory"),
        lambda: normalize_memory_mb(16.5),
        lambda: normalize_walltime_seconds("1:99:00"),
        lambda: normalize_walltime_seconds(1.5),
        lambda: normalize_walltime_seconds("1:+02"),
    )
    for invalid in invalid_values:
        with pytest.raises(ExecutionSpecError):
            invalid()


def test_job_spec_is_scheduler_independent_and_stable() -> None:
    first = JobSpec(
        name="cyp153a33-production",
        working_directory=Path("/work/project"),
        command=("autogmx-server", "worker", "--execution-id", "run-1"),
        resources=ResourceRequest(memory="16G", walltime="24:00:00"),
        scheduler=SchedulerRequest(scheduler="slurm", partition="P4"),
        execution_instance_id="run-1",
    )
    second = JobSpec(
        name="cyp153a33-production",
        working_directory=Path("/work/project"),
        command=("autogmx-server", "worker", "--execution-id", "run-1"),
        resources=ResourceRequest(memory_mb=16384, walltime_seconds=86400),
        scheduler=SchedulerRequest(scheduler="slurm", partition="P4"),
        execution_instance_id="run-1",
    )
    assert first.to_dict()["resources"] == second.to_dict()["resources"]
    assert first.digest == second.digest
    assert "#SBATCH" not in " ".join(first.command)
    assert "gmx mdrun" not in " ".join(first.command)


def test_scheduler_mapping_options_are_canonical_across_insertion_order() -> None:
    first_scheduler = SchedulerRequest(
        scheduler="slurm",
        extra_options={"--hint": "nomultithread", "--exclusive": None},
    )
    second_scheduler = SchedulerRequest(
        scheduler="slurm",
        extra_options={"--exclusive": None, "--hint": "nomultithread"},
    )
    assert first_scheduler.to_dict() == second_scheduler.to_dict()
    first = JobSpec(
        "worker",
        ".",
        ("autogmx-server", "worker"),
        scheduler=first_scheduler,
        execution_instance_id="run-1",
    )
    second = JobSpec(
        "worker",
        ".",
        ("autogmx-server", "worker"),
        scheduler=second_scheduler,
        execution_instance_id="run-1",
    )
    assert first.to_dict() == second.to_dict()
    assert first.digest == second.digest


def test_execution_models_round_trip_to_deterministic_json_safe_payloads() -> None:
    job = JobSpec(
        name="worker",
        working_directory=Path("/work/project"),
        command=("autogmx-server", "worker", "--execution-id", "run-1"),
        resources=ResourceRequest(memory="16G", walltime="24:00:00"),
        scheduler=SchedulerRequest(scheduler="slurm", partition="P4"),
        environment={"Z": "last", "A": "first"},
        metadata={"execution_plan_digest": "abc", "paths": [Path("logs/output")]},
        execution_instance_id="run-1",
    )
    payload = job.to_dict()
    assert JobSpec.from_mapping(payload).to_dict() == payload
    assert json.dumps(payload, sort_keys=True, separators=(",", ":"))
    assert list(payload["environment"]) == ["A", "Z"]
    assert job.digest == JobSpec.from_mapping(payload).digest
    assert job.resources.digest == ResourceRequest.from_mapping(payload["resources"]).digest


def test_execution_models_are_deeply_immutable_and_reject_non_json_payloads() -> None:
    metadata = {"execution": {"attempt": 1}}
    plan = ExecutionPlan(
        project_id="project-1",
        execution_instance_id="run-1",
        stages=("validate",),
        dependency_plan=({"name": "GROMACS", "status": "REQUIRED"},),
        metadata=metadata,
    )
    metadata["execution"]["attempt"] = 2
    assert plan.to_dict()["metadata"] == {"execution": {"attempt": 1}}
    with pytest.raises(TypeError):
        plan.metadata["other"] = "value"  # type: ignore[index]
    with pytest.raises(ExecutionSpecError):
        JobSpec("worker", ".", ("autogmx-server", "worker"), metadata={"bad": {1}})


def test_execution_only_models_exclude_scientific_identity_payload_fields() -> None:
    plan = ExecutionPlan("project-1", "run-1", ("validate",))
    job = JobSpec("worker", ".", ("autogmx-server", "worker"), execution_instance_id="run-1")
    forbidden = {"protein", "ligand", "molecule", "topology", "trajectory", "force_field", "heme", "mcpb"}
    assert not (forbidden & set(plan.to_dict()))
    assert not (forbidden & set(job.to_dict()))
    assert "project_config" not in plan.to_dict()


@pytest.mark.parametrize(
    "factory",
    (
        lambda: JobSpec(
            "worker",
            ".",
            ("autogmx-server", "worker"),
            metadata={"nested": {"protein": "scientific identity"}},
        ),
        lambda: JobSpec(
            "worker",
            ".",
            ("autogmx-server", "worker"),
            environment={"PROTEIN": "scientific identity"},
        ),
        lambda: ExecutionPlan(
            "project-1",
            "run-1",
            ("validate",),
            dependency_plan=({"nested": {"ligand": "scientific identity"}},),
        ),
        lambda: ExecutionPlan(
            "project-1",
            "run-1",
            ("validate",),
            metadata={"nested": {"force_field": "scientific identity"}},
        ),
        lambda: SubmissionResult(
            "slurm",
            raw={"nested": {"topology": "scientific identity"}},
        ),
    ),
)
def test_execution_only_models_reject_nested_scientific_identity_payloads(factory) -> None:
    with pytest.raises(ExecutionSpecError, match="scientific identity"):
        factory()


@pytest.mark.parametrize(
    "command",
    (
        ("autogmx-server", "worker", "--config", "config/project.yaml"),
        ("/bundle/bin/autogmx-workflow", "worker", "--config", "config/project.yaml"),
        (sys.executable, "/bundle/md_workflow.py", "worker", "--config", "config/project.yaml"),
    ),
)
def test_job_spec_accepts_supported_autogmx_worker_commands(command) -> None:
    assert JobSpec("worker", ".", command, execution_instance_id="run-1").command == command


@pytest.mark.parametrize(
    "command",
    (
        ("gmx", "mdrun"),
        ("mpirun", "-np", "4", "gmx_mpi", "mdrun"),
        ("bash", "-c", "gmx mdrun -deffnm production"),
        ("cmd", "/c", "gmx mdrun -deffnm production"),
        (sys.executable, "-c", "print('arbitrary')"),
        ("worker",),
    ),
)
def test_job_spec_rejects_non_worker_commands(command) -> None:
    with pytest.raises(ExecutionSpecError, match="supported AutoGMX worker"):
        JobSpec("worker", ".", command, execution_instance_id="run-1")


def test_execution_plan_digest_excludes_scheduler_syntax() -> None:
    plan = ExecutionPlan(
        project_id="project-1",
        execution_instance_id="run-1",
        stages=("validate", "prepare", "production", "analysis"),
        scheduler_mode="slurm",
        dependency_plan=({"name": "GROMACS", "status": "REQUIRED"},),
        required_capabilities=("worker_v0617",),
    )
    payload = plan.to_dict()
    assert payload["stages"][-1] == "analysis"
    assert "#SBATCH" not in str(payload)
    assert len(plan.digest) == 64
    assert ExecutionPlan.from_mapping(payload).to_dict() == payload


def test_result_models_round_trip_and_backend_contract_is_abstract() -> None:
    results = (
        SubmissionResult("slurm", "123", "SUBMITTED", raw={"cluster": "a"}),
        SchedulerStatus("123", "RUNNING", "slurm"),
        CancelResult("slurm", "123", True),
    )
    for result in results:
        payload = result.to_dict()
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        assert type(result).from_mapping(json.loads(encoded)).to_dict() == payload
    with pytest.raises(TypeError):
        SchedulerBackend()


@pytest.mark.parametrize(
    "factory",
    (
        lambda: SubmissionResult(Path("slurm")),
        lambda: SubmissionResult("slurm", return_code=Decimal("0")),
        lambda: SubmissionResult("slurm", ambiguous=1),
        lambda: SchedulerStatus("123", "RUNNING", Path("slurm")),
        lambda: SchedulerStatus("123", "RUNNING", "slurm", stdout=Path("output")),
        lambda: CancelResult("slurm", Path("123"), True),
        lambda: CancelResult("slurm", "123", 1),
        lambda: CancelResult("slurm", "123", True, return_code=True),
    ),
)
def test_result_models_reject_non_json_safe_or_ambiguous_direct_fields(factory) -> None:
    with pytest.raises(ExecutionSpecError):
        factory()


def test_slurm_job_id_parser_accepts_both_output_forms() -> None:
    assert SlurmBackend.parse_job_id("12345\n") == "12345"
    assert SlurmBackend.parse_job_id("12345;cluster-a\n") == "12345"
    assert SlurmBackend.parse_job_id("Submitted batch job 67890\n") == "67890"
    assert SlurmBackend.parse_job_id("accepted but opaque") is None
