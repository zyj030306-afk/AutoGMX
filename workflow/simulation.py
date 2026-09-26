"""EM/NVT/NPT/production orchestration with checkpoint continuation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import inspect
from pathlib import Path
import json
import logging
import os
import re
import shutil
from typing import Any, Mapping, Sequence

from .benchmark import apply_benchmark_hardware, benchmark_mdrun, record_benchmark_skip
from .checkpoint import CheckpointStore
from .config import checkpoint_interval_minutes, time_to_ps
from .errors import CommandExecutionError, ValidationError, WorkflowCancelled
from .mdrun_recovery import (
    is_cufft_execution_failure,
    plan_cufft_fallbacks,
    plan_cufft_startup_fallbacks,
)
from .md_resume import (
    BLOCK_RECOVERY,
    CPT_MISSING,
    CheckpointValidation,
    build_checkpoint_continuation_command,
    decide_stage_resume,
    validate_checkpoint_for_resume,
)
from .quality_control import (
    append_equilibration_quality, inspect_stage, write_equilibration_diagnostics,
    write_quality_report,
)
from .resource_control import (
    cuda_graphs_decision, gpu_task_flags, mdrun_environment,
)
from .resume import RecoveryReport
from .runner import CommandRunner
from .project_manifest import write_file_manifest
from .stage_status import update_stage_status
from .mdp import render_mdp, restraint_schedule
from .state_machine.compiler import compile_workflow_definition
from .state_machine.schema import WorkflowDefinition


STAGES = ("em", "heating", "nvt", "npt", "md")
LOG = logging.getLogger("autogmx.simulation")
DIRECTORIES = {
    "em": "06_em", "heating": "07_heating", "nvt": "07_nvt",
    "npt": "08_npt", "md": "09_md",
}


def _md_stage_scientific_identity(
    checkpoints: CheckpointStore,
    marker_name: str,
    stage: str,
    replica: int,
    mdp_config: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    """Bind TPR and mdrun markers to the exact rendered stage MDP."""

    rendered = render_mdp(stage, mdp_config)
    return checkpoints.scientific_identity(
        marker_name,
        mdp_settings={
            "stage": stage,
            "replica": int(replica),
            "rendered_mdp_sha256": hashlib.sha256(rendered.encode("utf-8")).hexdigest(),
        },
    )


def _validate_runtime_graph(
    definition: WorkflowDefinition, config: Mapping[str, Any], replicas: int,
) -> None:
    """Reject graph edits that the incremental GROMACS adapter cannot honor."""
    if definition.template_id == "legacy_import":
        return
    unsupported = [
        node.id for node in definition.nodes
        if node.kind in {
            "external_command", "manual_review", "quality_gate",
            "analysis_custom", "trajectory_postprocess",
        }
    ]
    if unsupported:
        raise ValidationError(
            "The expert graph contains node types without a registered executor: "
            + ", ".join(unsupported)
            + ". Remove them or export the graph for a reviewed plugin executor; they will not be ignored."
        )
    heating_enabled = _heating_enabled(config)
    for replica in range(1, replicas + 1):
        suffix = f"r{replica:03d}"
        required = {
            f"nvt:{suffix}": ((f"heating:{suffix}",) if heating_enabled else ("em",)),
            f"npt:{suffix}": (f"nvt:{suffix}",),
            f"equilibration_gate:{suffix}": (f"npt:{suffix}",),
            f"md:{suffix}": (f"equilibration_gate:{suffix}",),
        }
        if heating_enabled:
            required[f"heating:{suffix}"] = ("em",)
        for node_id, expected_dependencies in required.items():
            try:
                node = definition.node(node_id)
            except KeyError as exc:
                raise ValidationError(
                    f"Expert workflow is missing required executable node {node_id}"
                ) from exc
            if tuple(node.depends_on) != tuple(expected_dependencies):
                raise ValidationError(
                    f"Expert node {node_id} has dependencies {node.depends_on}; the current GROMACS "
                    f"adapter requires {expected_dependencies}. This edit is preserved but cannot run silently."
                )


def _stage_runtime_config(
    config: Mapping[str, Any], definition: WorkflowDefinition,
    stage: str, replica: int,
) -> dict[str, Any]:
    """Materialize graph-node parameters into one replica-specific MDP config."""
    result = dict(config)
    result["simulation"] = dict(config.get("simulation", {}))
    result["workflow"] = dict(config.get("workflow", {}))
    protocol = dict(result["workflow"].get("protocol", {}))
    result["workflow"]["protocol"] = protocol
    node_id = "em" if stage == "em" else f"{stage}:r{replica:03d}"
    try:
        params = dict(definition.node(node_id).params)
    except KeyError:
        params = {}
    sim = result["simulation"]
    if stage == "em":
        if "steps" in params:
            sim["minimization_steps"] = int(params["steps"])
        if "emtol" in params:
            sim["em_force_tolerance_kj_mol_nm"] = float(params["emtol"])
    elif stage == "heating":
        heating = dict(protocol.get("heating", {}))
        heating.update({
            "enabled": True,
            "start_K": float(params.get("start_K", heating.get("start_K", 50))),
            "duration_ps": float(params.get("duration_ps", heating.get("duration_ps", 100))),
        })
        protocol["heating"] = heating
        sim["temperature_K"] = float(params.get("target_K", sim.get("temperature_K", 300)))
        sim["random_seed"] = int(params.get("seed", sim.get("random_seed", -1)))
    elif stage == "nvt":
        sim["nvt_time_ps"] = float(params.get("duration_ps", sim.get("nvt_time_ps", 1000)))
        sim["temperature_K"] = float(params.get("temperature_K", sim.get("temperature_K", 300)))
        sim["random_seed"] = int(params.get("seed", sim.get("random_seed", -1)))
    elif stage == "npt":
        sim["npt_time_ps"] = float(params.get("duration_ps", sim.get("npt_time_ps", 2000)))
        sim["temperature_K"] = float(params.get("temperature_K", sim.get("temperature_K", 300)))
        sim["pressure_bar"] = float(params.get("pressure_bar", sim.get("pressure_bar", 1)))
        if "auto_extend_ps" in params:
            protocol["npt_auto_extend_ps"] = float(params["auto_extend_ps"])
        if "max_total_ps" in params:
            protocol["npt_max_total_ps"] = float(params["max_total_ps"])
    elif stage == "md":
        sim["production_time_ns"] = time_to_ps(
            params.get("duration_ns", sim.get("production_time_ns", 100)),
            default_unit="ns",
        ) / 1000.0
        sim["timestep_fs"] = float(params.get("timestep_fs", sim.get("timestep_fs", 2)))
        sim["trajectory_interval_ps"] = float(
            params.get("trajectory_interval_ps", sim.get("trajectory_interval_ps", 10))
        )
        sim["energy_interval_ps"] = float(
            params.get("energy_interval_ps", sim.get("energy_interval_ps", 2))
        )
    return result


def _range(from_stage: str | None, to_stage: str | None) -> tuple[str, ...]:
    start = STAGES.index(from_stage) if from_stage else 0
    end = STAGES.index(to_stage) if to_stage else len(STAGES) - 1
    if start > end:
        raise ValidationError("--from stage must precede --to stage")
    return STAGES[start:end + 1]


def _paths(project_root: Path, stage: str, replica: int, replicas: int) -> tuple[Path, str]:
    base = project_root / DIRECTORIES[stage]
    if stage != "em" and replicas > 1:
        base = base / f"replica_{replica:03d}"
    return base, stage


def _heating_enabled(config: Mapping[str, Any]) -> bool:
    workflow = config.get("workflow", {})
    protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
    heating = protocol.get("heating", {}) if isinstance(protocol, Mapping) else {}
    return bool(
        isinstance(heating, Mapping)
        and heating.get("enabled", False)
        and float(heating.get("duration_ps", 0) or 0) > 0
    )


def _previous(
    project_root: Path, stage: str, replica: int, replicas: int,
    config: Mapping[str, Any],
) -> tuple[Path, Path | None]:
    if stage == "em":
        return project_root / "05_ions" / "ionized.gro", None
    if stage == "heating":
        previous_stage = "em"
    elif stage == "nvt" and not _heating_enabled(config):
        previous_stage = "em"
    else:
        previous_stage = STAGES[STAGES.index(stage) - 1]
    previous_dir, stem = _paths(project_root, previous_stage, replica, replicas)
    cpt = previous_dir / f"{stem}.cpt" if previous_stage != "em" else None
    return previous_dir / f"{stem}.gro", cpt


def _mdrun_command(
    gmx: str, stem: str, config: Mapping[str, Any], checkpoint: Path | None,
    *, tpr: Path | None = None,
) -> list[str]:
    hardware = config.get("hardware", {})
    checkpoint_minutes = checkpoint_interval_minutes(config)
    LOG.info(
        "自动检查点：每 %d 分钟；文件：%s.cpt",
        checkpoint_minutes, stem,
    )
    ranks = int(hardware.get("mpi_ranks", 1))
    is_external_mpi = Path(gmx).name.startswith("gmx_mpi")
    if is_external_mpi and ranks > 1:
        mpirun = shutil.which("mpirun") or shutil.which("mpiexec")
        if not mpirun:
            raise ValidationError("gmx_mpi with mpi_ranks >1 requires mpirun/mpiexec on PATH")
        command = [mpirun, "-np", str(ranks), gmx, "mdrun"]
    else:
        command = [gmx, "mdrun"]
    command.extend(["-deffnm", stem])
    if tpr is not None:
        command.extend(["-s", tpr.name])
    if not is_external_mpi:
        command.extend(["-ntmpi", str(ranks)])
    command.extend([
        "-ntomp", str(int(hardware.get("openmp_threads", 1))),
        "-pin", "on", "-cpt", str(checkpoint_minutes),
    ])
    gpu_target = float(hardware.get("gpu_target_percent", 100))
    gpu_flags = gpu_task_flags(
        gpu_target if hardware.get("use_gpu", False) else 0,
        dynamics=not stem.startswith("em"),
        assignment=(
            hardware.get("gpu_task_assignment")
            if hardware.get("use_gpu", False) and not stem.startswith("em")
            else None
        ),
    )
    runtime = config.get("runtime", {})
    capabilities = runtime.get("gromacs_capabilities", {}) if isinstance(runtime, Mapping) else {}
    supported_flags = (
        capabilities.get("mdrun_flags", {}) if isinstance(capabilities, Mapping) else {}
    )
    gpu_backend = capabilities.get("gpu_backend") if isinstance(capabilities, Mapping) else None
    if hardware.get("use_gpu", False) and capabilities and not gpu_backend:
        raise ValidationError(
            "CUDA/GPU execution was requested, but the selected GROMACS build reports no GPU backend"
        )
    if isinstance(supported_flags, Mapping) and supported_flags:
        filtered: list[str] = []
        for index in range(0, len(gpu_flags), 2):
            flag = gpu_flags[index]
            value = gpu_flags[index + 1]
            if bool(supported_flags.get(flag.lstrip("-"), False)):
                filtered.extend([flag, value])
        gpu_flags = filtered
    if gpu_flags:
        command.extend(gpu_flags)
        gpu_id = hardware.get("gpu_id")
        gpu_id_supported = not supported_flags or bool(supported_flags.get("gpu_id", False))
        if (
            hardware.get("use_gpu", False) and gpu_id_supported
            and gpu_id is not None and str(gpu_id).strip()
        ):
            command.extend(["-gpu_id", str(gpu_id).strip()])
    if hardware.get("max_hours") is not None:
        command.extend(["-maxh", str(float(hardware["max_hours"]))])
    checkpoint_supported = not supported_flags or (
        bool(supported_flags.get("cpi", False)) and bool(supported_flags.get("append", False))
    )
    if checkpoint and checkpoint.is_file() and checkpoint_supported:
        command = list(build_checkpoint_continuation_command(command, checkpoint))
    elif checkpoint and checkpoint.is_file():
        raise ValidationError(
            "The selected GROMACS mdrun help does not expose both -cpi and -append; "
            "refusing an unsafe checkpoint continuation"
        )
    return command


def _mdrun_environment(config: Mapping[str, Any], stem: str) -> dict[str, str]:
    """Resolve opt-in mdrun environment settings from the active hardware plan."""
    hardware = config.get("hardware", {})
    values = hardware if isinstance(hardware, Mapping) else {}
    if stem != "md":
        return {}
    enabled, reason = cuda_graphs_decision(values, dynamics=True)
    runtime = config.get("runtime", {})
    capabilities = (
        runtime.get("gromacs_capabilities", {})
        if isinstance(runtime, Mapping) else {}
    )
    supported = (
        capabilities.get("mdrun_flags", {})
        if isinstance(capabilities, Mapping) else {}
    )
    if enabled and isinstance(capabilities, Mapping) and capabilities:
        backend = str(capabilities.get("gpu_backend") or "").strip().lower()
        release_year = capabilities.get("release_year")
        if "cuda" not in backend:
            enabled = False
            reason = "当前 GROMACS 不是 CUDA 构建；安全回退为普通调度。"
        elif release_year is not None and int(release_year) < 2023:
            enabled = False
            reason = "CUDA Graphs 正式路径要求 GROMACS 2023+；安全回退为普通调度。"
    if enabled and isinstance(supported, Mapping) and supported:
        required = ("nb", "pme", "bonded", "update", "gpu_id")
        missing = [flag for flag in required if not bool(supported.get(flag, False))]
        if missing:
            enabled = False
            reason = (
                "当前 GROMACS 未声明 CUDA Graphs 全 GPU 所需参数："
                + ", ".join(missing)
                + "；安全回退为普通调度。"
            )
    if values.get("cuda_graphs", False):
        LOG.info("%s", reason)
    if enabled:
        return mdrun_environment(values, dynamics=True)
    # A parent shell may export GMX_CUDA_GRAPH=1 globally.  An omitted
    # override would silently re-enable the experimental path even when the
    # project setting or the runtime capability gate disabled it.
    if str(os.environ.get("GMX_CUDA_GRAPH", "")).strip() == "1":
        LOG.info("正式/续跑 CUDA Graphs 未启用，覆盖继承的 GMX_CUDA_GRAPH=1 为 0")
        return {"GMX_CUDA_GRAPH": "0"}
    return {}


@dataclass(frozen=True)
class MdrunInvocation:
    """One isolated production mdrun that may share a GPU with another replica."""

    command: tuple[str, ...]
    cwd: Path
    required_inputs: tuple[Path, ...]
    expected_outputs: tuple[Path, ...]
    environment: tuple[tuple[str, str], ...] = ()
    # True only when no mdrun output existed before this invocation was built.
    # It gates the from-start cuFFT retry so an old partial run is never
    # silently restarted or overwritten.
    startup_clean: bool = False
    # Safe-stop metadata.  Defaults preserve callers that construct the
    # invocation directly (including older extension/test code).
    stage: str = ""
    replica: int = 1
    run_id: str | None = None
    execution_id: str | None = None
    checkpoint_paths: tuple[Path, ...] = ()


def _production_parallel_jobs(config: Mapping[str, Any], replicas: int) -> int:
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    if replicas < 2 or not bool(hardware.get("use_gpu", False)):
        return 1
    return min(2, replicas, max(1, int(hardware.get("production_parallel_jobs", 1))))


def _execute_mdrun(runner: CommandRunner, item: MdrunInvocation) -> None:
    kwargs = {
        "cwd": item.cwd,
        "required_inputs": list(item.required_inputs),
        "expected_outputs": list(item.expected_outputs),
        "env": dict(item.environment),
    }
    _add_mdrun_metadata(runner, kwargs, item)
    runner.run(list(item.command), **kwargs)


def _add_mdrun_metadata(
    runner: CommandRunner,
    kwargs: dict[str, Any],
    item: MdrunInvocation,
) -> None:
    """Pass v0.6.18 metadata while retaining old duck-typed runner adapters."""
    try:
        parameters = inspect.signature(runner.run).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    accepts_kwargs = any(
        parameter.kind == inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    names = {parameter.name for parameter in parameters}
    if accepts_kwargs or {"stage", "replica", "checkpoint_paths"} <= names:
        kwargs.update({
            "stage": item.stage,
            "replica": item.replica,
            "checkpoint_paths": list(item.checkpoint_paths),
        })


def _deffnm_stem(command: Sequence[str]) -> str | None:
    values = [str(part) for part in command]
    try:
        index = values.index("-deffnm")
    except ValueError:
        return None
    if index + 1 >= len(values):
        return None
    stem = values[index + 1].strip()
    if not stem or Path(stem).name != stem or Path(stem).is_absolute():
        return None
    return stem


def _archive_cufft_startup_outputs(
    runner: CommandRunner, item: MdrunInvocation,
) -> Path | None:
    """Move partial first-run outputs aside before a from-start retry."""
    if bool(getattr(runner, "dry_run", False)):
        return None
    stem = _deffnm_stem(item.command)
    if stem is None:
        raise ValidationError(
            "cuFFT 从头重试需要一个当前工作目录内的简单 -deffnm 文件名"
        )
    candidates: set[Path] = {
        Path(path) for path in item.expected_outputs if Path(path).is_file()
    }
    for suffix in ("gro", "edr", "log", "xtc", "trr", "cpt", "mdp"):
        path = item.cwd / f"{stem}.{suffix}"
        if path.is_file():
            candidates.add(path)
    previous = item.cwd / f"{stem}_prev.cpt"
    if previous.is_file():
        candidates.add(previous)
    for path in item.cwd.glob(f"{stem}.part*"):
        if path.is_file():
            candidates.add(path)
    if not candidates:
        return None

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    archive_dir = item.cwd / f".{stem}.cufft_startup_failed_{stamp}"
    archive_dir.mkdir(parents=False, exist_ok=False)
    moved: list[str] = []
    try:
        for source in sorted(candidates, key=lambda path: str(path)):
            if source.parent != item.cwd or not source.is_file():
                continue
            destination = archive_dir / source.name
            shutil.move(str(source), str(destination))
            moved.append(source.name)
        (archive_dir / "manifest.json").write_text(
            json.dumps({
                "reason": "cuFFT startup failure; preserved before safe from-start retry",
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "files": moved,
            }, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise ValidationError(
            f"无法归档 cuFFT 失败后的部分输出，已停止重试：{archive_dir}"
        ) from exc
    LOG.warning("已将 cuFFT 从头重试前的部分输出归档到 %s", archive_dir)
    return archive_dir


def _execute_mdrun_with_cufft_fallback(
    runner: CommandRunner,
    item: MdrunInvocation,
    initial_error: Exception | None = None,
) -> None:
    error = initial_error
    if error is None:
        try:
            _execute_mdrun(runner, item)
            return
        except Exception as caught:
            error = caught

    if isinstance(error, WorkflowCancelled):
        raise error
    if not is_cufft_execution_failure(item.command, str(error)):
        raise error

    plans = plan_cufft_fallbacks(
        item.command,
        item.cwd,
        dict(item.environment),
        inherited_environment=os.environ,
    )
    if not plans and item.startup_clean:
        plans = plan_cufft_startup_fallbacks(
            item.command,
            item.cwd,
            dict(item.environment),
            inherited_environment=os.environ,
        )
    if not plans:
        raise CommandExecutionError(
            f"{error}\nAutoGMX 未自动重试：{item.cwd} 中没有非空的安全续跑检查点。"
        ) from error

    attempted: list[str] = []
    for plan in plans:
        attempted.append(f"{plan.level} ({plan.label})")
        LOG.warning(
            "cuFFT 执行失败，尝试安全降级级别 %s（%s）：cwd=%s, checkpoint=%s",
            plan.level,
            plan.label,
            item.cwd,
            plan.checkpoint,
        )
        try:
            if plan.archive_before_run:
                _archive_cufft_startup_outputs(runner, item)
            required_inputs = list(item.required_inputs)
            if plan.checkpoint is not None:
                required_inputs.append(plan.checkpoint)
            fallback_kwargs = {
                "cwd": item.cwd,
                "required_inputs": required_inputs,
                "expected_outputs": list(item.expected_outputs),
                "env": dict(plan.environment),
            }
            _add_mdrun_metadata(runner, fallback_kwargs, item)
            runner.run(list(plan.command), **fallback_kwargs)
            return
        except Exception as caught:
            if isinstance(caught, WorkflowCancelled):
                raise
            if not is_cufft_execution_failure(plan.command, str(caught)):
                raise
            error = caught

    attempted_text = ", ".join(attempted)
    raise CommandExecutionError(
        f"{error}\nAutoGMX cuFFT 安全降级失败；已尝试级别：{attempted_text}。"
    ) from error


def _run_mdrun_batch(
    runner: CommandRunner,
    invocations: Sequence[MdrunInvocation],
    *,
    parallel_jobs: int,
) -> None:
    """Run independent production replicas concurrently without shared outputs."""
    items = list(invocations)
    if not items:
        return

    workers = min(max(1, int(parallel_jobs)), len(items), 2)
    if workers == 1:
        for item in items:
            _execute_mdrun_with_cufft_fallback(runner, item)
        return
    failures: list[tuple[MdrunInvocation, Exception]] = []
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="autogmx-production",
    ) as pool:
        futures = [pool.submit(_execute_mdrun, runner, item) for item in items]
        # Resolve in submission order after every child has been scheduled.
        # Collect failures so every initial attempt settles before recovery.
        for item, future in zip(items, futures):
            try:
                future.result()
            except Exception as caught:
                failures.append((item, caught))

    for _item, initial_error in failures:
        if isinstance(initial_error, WorkflowCancelled):
            raise initial_error

    first_final_error: Exception | None = None
    for item, initial_error in failures:
        try:
            _execute_mdrun_with_cufft_fallback(
                runner, item, initial_error=initial_error,
            )
        except WorkflowCancelled:
            raise
        except Exception as caught:
            if first_final_error is None:
                first_final_error = caught
    if first_final_error is not None:
        raise first_final_error


@dataclass(frozen=True)
class PreparedProduction:
    invocation: MdrunInvocation
    mdp_config: Mapping[str, Any]
    stage_config: Mapping[str, Any]
    replica: int
    stage_dir: Path
    stem: str
    tpr: Path
    local_cpt: Path
    energy_summary: Path
    mdrun_expected: tuple[Path, ...]
    checkpoint_expected: tuple[Path, ...]
    marker_name: str
    grompp_marker: str
    grompp_inputs: tuple[Path, ...]
    expected_suffixes: tuple[str, ...]


def _finalize_simulation_stage(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    stage: str,
    replica: int,
    stage_dir: Path,
    stem: str,
    tpr: Path,
    local_cpt: Path,
    energy_summary: Path,
    mdrun_expected: Sequence[Path],
    checkpoint_expected: Sequence[Path],
    marker_name: str,
    grompp_marker: str,
    grompp_inputs: Sequence[Path],
    expected_suffixes: Sequence[str],
    mdp_config: Mapping[str, Any],
) -> dict[str, Any]:
    """Run post-mdrun energy/QC/checkpoint work for one isolated stage."""
    energy_terms = {
        "em": "Potential\n0\n",
        "heating": "Temperature\nPotential\n0\n",
        "nvt": "Temperature\nPotential\n0\n",
        "npt": "Temperature\nPressure\nDensity\nVolume\n0\n",
        "md": "Temperature\nPressure\nDensity\nPotential\n0\n",
    }
    runner.run(
        [gmx, "energy", "-f", str(stage_dir / f"{stem}.edr"), "-o", str(energy_summary)],
        cwd=stage_dir, stdin=energy_terms[stage],
        required_inputs=[stage_dir / f"{stem}.edr"], expected_outputs=[energy_summary],
    )
    if stage == "npt" and _npt_extension_policy(mdp_config)[0] > 0:
        _extend_npt_until_stable(
            project_root, mdp_config, runner, gmx, replica, stage_dir, stem,
            tpr, local_cpt, energy_summary, list(mdrun_expected), checkpoints,
            grompp_marker, list(grompp_inputs),
        )
    result = inspect_stage(stage_dir, stem, expected_suffixes, config)
    if result["status"] == "FAIL":
        update_stage_status(
            project_root, stage, replica, "failed",
            detail="Stage output or scientific quality gate failed",
            files=[str(path) for path in checkpoint_expected],
        )
        raise ValidationError(
            f"Quality control failed for {stage}; inspect {stage_dir / (stem + '.log')}"
        )
    scientific_identity = _md_stage_scientific_identity(
        checkpoints, marker_name, stage, replica, mdp_config,
    )
    checkpoints.complete(
        marker_name, list(checkpoint_expected),
        {"replica": replica, "qc": result["status"]}, inputs=[tpr],
        scientific_identity=scientific_identity,
    )
    update_stage_status(
        project_root, stage, replica, "passed",
        detail=f"GROMACS stage completed; QC status {result['status']}",
        files=[str(path) for path in checkpoint_expected],
    )
    return result


def _write_runtime_mdp_safely(path: Path, rendered: str) -> None:
    """Preserve a prior stage MDP unless it exactly matches current settings."""
    if path.is_file():
        if path.read_text(encoding="utf-8", errors="replace") != rendered:
            raise ValidationError(
                f"Existing runtime MDP differs from the current project configuration: {path}"
            )
        return
    path.write_text(rendered, encoding="utf-8")


def _adopt_completed_stage_if_valid(
    project_root: Path,
    config: Mapping[str, Any],
    checkpoints: CheckpointStore,
    recovery: RecoveryReport,
    *,
    marker_name: str,
    stage: str,
    replica: int,
    stage_dir: Path,
    stem: str,
    tpr: Path,
    expected_suffixes: list[str],
    checkpoint_expected: list[Path],
    checkpoint_inputs: list[Path] | None = None,
    scientific_identity: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Adopt a fully finished unmarked stage after completion evidence and QC."""
    if not all(path.is_file() and path.stat().st_size > 0 for path in checkpoint_expected):
        return None
    log_path = stage_dir / f"{stem}.log"
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"(?:Finished\s+mdrun|^\s*Performance\s*:)", log_text, re.I | re.M):
        return None
    if stage != "em" and not (stage_dir / f"{stem}.cpt").is_file():
        return None
    result = inspect_stage(stage_dir, stem, expected_suffixes, config)
    if result["status"] == "FAIL":
        return None
    checkpoints.adopt_existing(
        marker_name, checkpoint_expected, inputs=checkpoint_inputs or [tpr],
        validated_by="complete mdrun log signature plus current stage QC",
        evidence={"stage": stage, "replica": replica, "qc": result["status"]},
        scientific_identity=scientific_identity,
    )
    recovery.record(
        marker_name, "recovered", "complete mdrun outputs passed current QC",
        files=checkpoint_expected,
    )
    return result


def _run_restrained_em_schedule(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    topology: Path,
    index: Path,
) -> tuple[Path, list[dict[str, Any]]]:
    """Run the positive-force EM schedule and return its last coordinates."""
    coordinates = project_root / "05_ions" / "ionized.gro"
    results: list[dict[str, Any]] = []
    recovery = RecoveryReport(project_root)
    positive = [value for value in restraint_schedule(config) if value > 0]
    for number, force_constant in enumerate(positive, 1):
        runner.raise_if_cancelled()
        node_id = f"em:restrained_{number:02d}"
        stem = f"em_restrained_{number:02d}"
        stage_dir = project_root / "06_em" / f"restrained_{number:02d}"
        stage_dir.mkdir(parents=True, exist_ok=True)
        mdp_source = project_root / "config" / "mdp" / f"{stem}.mdp"
        tpr = stage_dir / f"{stem}.tpr"
        outputs = [stage_dir / f"{stem}.{suffix}" for suffix in ("gro", "edr", "log")]
        energy_summary = stage_dir / f"{stem}_summary.xvg"
        expected = [tpr, *outputs, energy_summary]
        inputs = [mdp_source, coordinates, topology, index]
        if checkpoints.is_complete(stem, expected, inputs=inputs):
            result = inspect_stage(stage_dir, stem, ("gro", "edr", "log"), config)
            update_stage_status(
                project_root, node_id, 1,
                "failed" if result["status"] == "FAIL" else "passed",
                detail=f"Reused restrained EM at {force_constant:g} kJ mol^-1 nm^-2",
                files=[str(path) for path in expected],
            )
            if result["status"] == "FAIL":
                raise ValidationError(f"Reused restrained EM {number} failed quality checks")
            coordinates = stage_dir / f"{stem}.gro"
            results.append(result)
            continue
        if not mdp_source.is_file():
            raise ValidationError(f"Restrained EM MDP is missing: {mdp_source}")
        if not coordinates.is_file():
            raise ValidationError(f"Restrained EM input coordinates are missing: {coordinates}")

        # Older AutoGMX releases could finish this stage but lose only the
        # workflow marker.  Re-adopt complete outputs under the same policy as
        # ordinary EM instead of forcing a destructive rerun.  A present but
        # invalid marker remains an integrity failure and is never replaced.
        if checkpoints.marker(stem).is_file():
            raise ValidationError(
                f"Completed-stage integrity check failed for restrained EM {number}. "
                f"One of its inputs/outputs changed after completion; preserve {stage_dir} "
                "for diagnosis."
            )
        core_expected = [tpr, *outputs]
        if (
            all(path.is_file() and path.stat().st_size > 0 for path in core_expected)
            and not energy_summary.exists()
        ):
            log_text = (stage_dir / f"{stem}.log").read_text(
                encoding="utf-8", errors="replace",
            )
            core_qc = inspect_stage(stage_dir, stem, ("gro", "edr", "log"), config)
            if (
                re.search(r"(?:Finished\s+mdrun|^\s*Performance\s*:)", log_text, re.I | re.M)
                and core_qc["status"] != "FAIL"
            ):
                runner.run(
                    [
                        gmx, "energy", "-f", str(stage_dir / f"{stem}.edr"),
                        "-o", str(energy_summary),
                    ],
                    cwd=stage_dir, stdin="Potential\n0\n",
                    required_inputs=[stage_dir / f"{stem}.edr"],
                    expected_outputs=[energy_summary],
                )
                recovery.record(
                    stem, "recovered",
                    "regenerated only the missing restrained-EM energy summary from the existing EDR",
                    files=[energy_summary],
                )
        recovered = _adopt_completed_stage_if_valid(
            project_root, config, checkpoints, recovery,
            marker_name=stem, stage="em", replica=1,
            stage_dir=stage_dir, stem=stem, tpr=tpr,
            expected_suffixes=["gro", "edr", "log"],
            checkpoint_expected=expected, checkpoint_inputs=inputs,
        )
        if recovered is not None:
            update_stage_status(
                project_root, node_id, 1, "passed",
                detail=(
                    f"Recovered complete restrained EM at {force_constant:g} "
                    "kJ mol^-1 nm^-2; current QC passed"
                ),
                files=[str(path) for path in expected],
            )
            coordinates = stage_dir / f"{stem}.gro"
            results.append(recovered)
            continue
        conflicting = [path for path in expected if path.exists()]
        if conflicting:
            raise ValidationError(
                f"Untracked restrained EM outputs already exist in {stage_dir}; "
                "preserve them for diagnosis or restore the checkpoint marker."
            )
        update_stage_status(
            project_root, node_id, 1, "running",
            detail=f"Position restraints {force_constant:g} kJ mol^-1 nm^-2",
        )
        runner.run(
            [
                gmx, "grompp", "-f", str(mdp_source), "-c", str(coordinates),
                "-r", str(coordinates), "-p", str(topology), "-n", str(index),
                "-o", str(tpr), "-maxwarn", "0",
            ],
            cwd=stage_dir, required_inputs=inputs, expected_outputs=[tpr],
        )
        runner.run(
            _mdrun_command(gmx, stem, config, None), cwd=stage_dir,
            required_inputs=[tpr], expected_outputs=outputs,
            env=_mdrun_environment(config, stem),
        )
        runner.run(
            [gmx, "energy", "-f", str(stage_dir / f"{stem}.edr"), "-o", str(energy_summary)],
            cwd=stage_dir, stdin="Potential\n0\n",
            required_inputs=[stage_dir / f"{stem}.edr"], expected_outputs=[energy_summary],
        )
        result = inspect_stage(stage_dir, stem, ("gro", "edr", "log"), config)
        if result["status"] == "FAIL":
            update_stage_status(
                project_root, node_id, 1, "failed",
                detail="Restrained EM output or quality check failed",
                files=[str(path) for path in expected],
            )
            raise ValidationError(f"Quality control failed for restrained EM stage {number}")
        checkpoints.complete(
            stem, expected,
            {"position_restraint_k": force_constant, "qc": result["status"]},
            inputs=inputs,
        )
        update_stage_status(
            project_root, node_id, 1, "passed",
            detail=f"Restrained EM completed at {force_constant:g} kJ mol^-1 nm^-2",
            files=[str(path) for path in expected],
        )
        coordinates = stage_dir / f"{stem}.gro"
        results.append(result)
    return coordinates, results


def _npt_extension_policy(config: Mapping[str, Any]) -> tuple[float, float]:
    workflow = config.get("workflow", {})
    protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
    initial = float(config.get("simulation", {}).get("npt_time_ps", 0) or 0)
    if not isinstance(protocol, Mapping):
        return 0.0, initial
    increment = max(0.0, float(protocol.get("npt_auto_extend_ps", 0) or 0))
    maximum = max(initial, float(protocol.get("npt_max_total_ps", initial) or initial))
    return increment, maximum


def _replica_diagnostic(
    project_root: Path, config: Mapping[str, Any], replica: int,
) -> dict[str, Any]:
    diagnostics = write_equilibration_diagnostics(project_root, config)
    return next(
        (
            item for item in diagnostics.get("replicas", [])
            if int(item.get("replica", 0)) == replica
        ),
        {},
    )


def _extend_npt_until_stable(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    replica: int,
    stage_dir: Path,
    stem: str,
    tpr: Path,
    local_cpt: Path,
    energy_summary: Path,
    expected_outputs: list[Path],
    checkpoints: CheckpointStore,
    grompp_marker: str,
    grompp_inputs: list[Path],
) -> dict[str, Any]:
    """Extend an assessable but unstable NPT trace in reviewed increments."""
    increment_ps, maximum_ps = _npt_extension_policy(config)
    initial_ps = float(config.get("simulation", {}).get("npt_time_ps", 0) or 0)
    record_path = stage_dir / "npt_extension.json"
    record: dict[str, Any] = {
        "schema_version": 1,
        "replica": replica,
        "initial_ps": initial_ps,
        "current_total_ps": initial_ps,
        "maximum_ps": maximum_ps,
        "increment_ps": increment_ps,
        "extensions": [],
    }
    if record_path.is_file():
        try:
            loaded = json.loads(record_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                record.update(loaded)
        except (OSError, json.JSONDecodeError):
            pass
    diagnostic = _replica_diagnostic(project_root, config, replica)
    while (
        increment_ps > 0
        and diagnostic.get("assessable")
        and not diagnostic.get("stable_candidate")
        and float(record.get("current_total_ps", initial_ps)) < maximum_ps
    ):
        current = float(record.get("current_total_ps", initial_ps))
        extension = min(increment_ps, maximum_ps - current)
        target = current + extension
        extension_number = len(record.get("extensions", [])) + 1
        converted = stage_dir / f"npt_target_{target:g}ps.tpr"
        update_stage_status(
            project_root, "npt", replica, "running",
            detail=(
                f"Equilibration gate requested NPT extension {extension_number}: "
                f"{current:g} -> {target:g} ps"
            ),
        )
        runner.run(
            [
                gmx, "convert-tpr", "-s", str(tpr), "-extend", f"{extension:g}",
                "-o", str(converted),
            ],
            cwd=stage_dir, required_inputs=[tpr], expected_outputs=[converted],
        )
        os.replace(converted, tpr)
        record.setdefault("extensions", []).append({
            "number": extension_number,
            "from_ps": current,
            "extend_ps": extension,
            "target_ps": target,
            "reason": diagnostic.get("reason"),
        })
        record["current_total_ps"] = target
        record_path.write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8",
        )
        # The TPR is now deliberately extended.  Refresh the grompp-stage
        # marker so a power loss can resume this exact target from the CPT.
        checkpoints.complete(
            grompp_marker, [tpr], inputs=grompp_inputs,
            scientific_identity=_md_stage_scientific_identity(
                checkpoints, grompp_marker, "npt", replica, config,
            ),
        )
        runner.run(
            _mdrun_command(gmx, stem, config, local_cpt, tpr=tpr), cwd=stage_dir,
            required_inputs=[tpr, local_cpt], expected_outputs=expected_outputs,
            env=_mdrun_environment(config, stem),
        )
        temporary_summary = stage_dir / f"npt_summary_extension_{extension_number:02d}.xvg"
        runner.run(
            [gmx, "energy", "-f", str(stage_dir / f"{stem}.edr"), "-o", str(temporary_summary)],
            cwd=stage_dir, stdin="Temperature\nPressure\nDensity\nVolume\n0\n",
            required_inputs=[stage_dir / f"{stem}.edr"], expected_outputs=[temporary_summary],
        )
        os.replace(temporary_summary, energy_summary)
        diagnostic = _replica_diagnostic(project_root, config, replica)
    record["final_diagnostic"] = diagnostic
    record["stable_candidate"] = bool(diagnostic.get("stable_candidate", False))
    record["reached_maximum"] = (
        float(record.get("current_total_ps", initial_ps)) >= maximum_ps
    )
    record_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8",
    )
    return record


def run_simulations(
    project_root: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    checkpoints: CheckpointStore,
    *,
    from_stage: str | None = None,
    to_stage: str | None = None,
) -> list[dict[str, Any]]:
    """Run selected stages, sharing EM and independently equilibrating replicas."""
    chosen = _range(from_stage, to_stage)
    replicas = int(config.get("simulation", {}).get("replicas", 1))
    definition = compile_workflow_definition(config)
    _validate_runtime_graph(definition, config, replicas)
    topology = project_root / "02_topology" / "topol.top"
    index = project_root / "config" / "index.ndx"
    results: list[dict[str, Any]] = []
    benchmark_config: Mapping[str, Any] | None = None
    recovery = RecoveryReport(project_root)
    for stage in chosen:
        pending_production: list[PreparedProduction] = []
        for replica in range(1, replicas + 1):
            runner.raise_if_cancelled()
            if stage == "em" and replica > 1:
                continue
            if stage == "heating" and not _heating_enabled(config):
                continue
            stage_dir, stem = _paths(project_root, stage, replica, replicas)
            stage_dir.mkdir(parents=True, exist_ok=True)
            mdp_config = _stage_runtime_config(
                config, definition, stage, replica,
            )
            marker_name = f"{stage}_r{replica:03d}" if stage != "em" else "em"
            scientific_identity = _md_stage_scientific_identity(
                checkpoints, marker_name, stage, replica, mdp_config,
            )
            expected_suffixes = ["gro", "edr", "log"] + ([] if stage == "em" else ["cpt", "xtc"])
            mdrun_expected = [stage_dir / f"{stem}.{suffix}" for suffix in expected_suffixes]
            energy_summary = stage_dir / f"{stem}_summary.xvg"
            checkpoint_expected = mdrun_expected + [energy_summary]
            if stage == "npt" and _npt_extension_policy(mdp_config)[0] > 0:
                checkpoint_expected.append(stage_dir / "npt_extension.json")
            coordinates, previous_cpt = _previous(
                project_root, stage, replica, replicas, config,
            )
            if stage == "em":
                coordinates, restrained_results = _run_restrained_em_schedule(
                    project_root, config, runner, gmx, checkpoints, topology, index,
                )
                results.extend(restrained_results)
            tpr = stage_dir / f"{stem}.tpr"
            if checkpoints.is_complete(
                marker_name, checkpoint_expected, inputs=[tpr],
                scientific_identity=scientific_identity,
            ):
                result = inspect_stage(stage_dir, stem, expected_suffixes, config)
                update_stage_status(
                    project_root, stage, replica,
                    "failed" if result["status"] == "FAIL" else "passed",
                    detail=f"Validated checkpoint reused; QC status {result['status']}",
                    files=[str(path) for path in checkpoint_expected],
                )
                if result["status"] == "FAIL":
                    raise ValidationError(
                        f"Reused checkpoint failed current quality policy for {stage} replica {replica}"
                    )
                results.append(result)
                continue
            if checkpoints.marker(marker_name).is_file():
                raise ValidationError(
                    f"Completed-stage integrity check failed for {stage} replica {replica}. "
                    f"One of its inputs/outputs changed after completion; preserve {stage_dir} "
                    "for diagnosis and start this stage in a new project directory."
                )
            if not coordinates.is_file():
                raise ValidationError(f"Prerequisite coordinates missing for {stage}: {coordinates}")
            if previous_cpt is not None and not previous_cpt.is_file():
                raise ValidationError(f"Prerequisite checkpoint missing for {stage}: {previous_cpt}")
            stage_start_detail = "Preparing GROMACS input and executing stage"
            if stage == "md":
                equilibration = write_equilibration_diagnostics(project_root, config)
                policy = config.get("equilibration", {})
                current_equilibration = next(
                    (
                        item for item in equilibration.get("replicas", [])
                        if int(item.get("replica", 0)) == replica
                    ),
                    {},
                )
                if (
                    bool(policy.get("require_stable_before_production", False))
                    and (
                        not current_equilibration.get("assessable")
                        or not current_equilibration.get("stable_candidate")
                    )
                ):
                    update_stage_status(
                        project_root, "equilibration_gate", replica, "blocked",
                        detail=str(current_equilibration.get("reason") or "NPT diagnostics unavailable"),
                    )
                    update_stage_status(
                        project_root, stage, replica, "waiting-user",
                        detail="NPT window diagnostics require review before production MD",
                    )
                    raise ValidationError(
                        "NPT diagnostics are missing/insufficient or did not identify a stable candidate window. "
                        "Review reports/equilibration_report.html, extend or correct this replica, and do not "
                        "declare equilibrium from a fixed elapsed time alone."
                    )
                update_stage_status(
                    project_root, "equilibration_gate", replica, "passed",
                    detail=(
                        str(current_equilibration.get("reason"))
                        if current_equilibration.get("assessable")
                        else "Strict stability gate disabled; diagnostic was not assessable"
                    ),
                )
                if (
                    current_equilibration.get("assessable")
                    and not current_equilibration.get("stable_candidate")
                ):
                    stage_start_detail = (
                        "NPT window diagnostics require review; production proceeds because the optional "
                        "strict stability gate is disabled"
                    )
            update_stage_status(
                project_root, stage, replica, "running",
                detail=stage_start_detail,
            )
            grompp_marker = marker_name + "_grompp"
            mdp_source = stage_dir / f"{stage}_runtime.mdp"
            try:
                _write_runtime_mdp_safely(
                    mdp_source, render_mdp(stage, mdp_config),
                )
            except ValidationError as exc:
                recovery.record(
                    grompp_marker, "blocked", str(exc), files=[mdp_source],
                )
                raise
            # A complete old stage can be validated without reconstructing its
            # missing grompp marker first.  This ordering is essential for EM,
            # which normally has no CPT and would otherwise be rejected merely
            # because its TPR already exists.
            recovered_stage = _adopt_completed_stage_if_valid(
                project_root, config, checkpoints, recovery,
                marker_name=marker_name, stage=stage, replica=replica,
                stage_dir=stage_dir, stem=stem, tpr=tpr,
                expected_suffixes=expected_suffixes,
                checkpoint_expected=checkpoint_expected,
                scientific_identity=scientific_identity,
            )
            if recovered_stage is not None:
                update_stage_status(
                    project_root, stage, replica, "passed",
                    detail="Recovered complete unmarked stage; current QC passed",
                    files=[str(path) for path in checkpoint_expected],
                )
                results.append(recovered_stage)
                continue
            grompp_inputs = [mdp_source, coordinates, topology, index]
            if previous_cpt:
                grompp_inputs.append(previous_cpt)
            command = [
                gmx, "grompp", "-f", str(mdp_source),
                "-c", str(coordinates), "-r", str(coordinates), "-p", str(topology),
                "-n", str(index), "-o", str(tpr), "-maxwarn", "0",
            ]
            if previous_cpt:
                command.extend(["-t", str(previous_cpt)])
            local_cpt = stage_dir / f"{stem}.cpt"
            checkpoint_validation: CheckpointValidation | None = None
            if not checkpoints.is_complete(
                grompp_marker, [tpr], inputs=grompp_inputs,
                scientific_identity=scientific_identity,
            ):
                conflicting = [path for path in checkpoint_expected if path.exists()]
                if tpr.is_file() and local_cpt.is_file():
                    checkpoint_validation = validate_checkpoint_for_resume(
                        local_cpt, gmx_executable=gmx,
                    )
                    if not checkpoint_validation.valid:
                        recovery.record(
                            grompp_marker, "blocked", checkpoint_validation.detail,
                            files=[tpr, local_cpt],
                        )
                        raise ValidationError(
                            f"Existing same-stage checkpoint is not validated for continuation: "
                            f"{checkpoint_validation.state}. {checkpoint_validation.detail}"
                        )
                    checkpoints.adopt_existing(
                        grompp_marker, [tpr], inputs=grompp_inputs,
                        validated_by="same-stage CPT parsed by selected GROMACS",
                        evidence={
                            "cpt": str(local_cpt),
                            "checkpoint_validation": checkpoint_validation.state,
                            "gmx_executable": checkpoint_validation.gmx_executable,
                            "command": list(checkpoint_validation.command),
                            "returncode": checkpoint_validation.returncode,
                        },
                        scientific_identity=scientific_identity,
                    )
                    recovery.record(
                        grompp_marker, "recovered",
                        "existing TPR paired with a GROMACS-validated same-stage CPT",
                        files=[tpr, local_cpt],
                    )
                elif tpr.is_file() and runner.can_resume(
                    command, cwd=stage_dir,
                    required_inputs=grompp_inputs,
                    expected_outputs=[tpr],
                ):
                    checkpoints.adopt_existing(
                        grompp_marker, [tpr], inputs=grompp_inputs,
                        validated_by="version-portable command checkpoint",
                        evidence={"command": command},
                        scientific_identity=scientific_identity,
                    )
                    recovery.record(
                        grompp_marker, "recovered", "verified grompp command checkpoint",
                        files=[tpr],
                    )
                elif tpr.exists() or conflicting:
                    recovery.record(
                        grompp_marker, "blocked",
                        "existing TPR/stage outputs lack matching command or CPT evidence",
                        files=[tpr, *conflicting],
                    )
                    raise ValidationError(
                        f"Untracked outputs already exist in {stage_dir}. Refusing to overwrite; "
                        "a matching command checkpoint or same-stage .cpt is required."
                    )
                else:
                    runner.run(
                        command, cwd=stage_dir,
                        required_inputs=grompp_inputs,
                        expected_outputs=[tpr],
                    )
                    checkpoints.complete(
                        grompp_marker, [tpr], inputs=grompp_inputs,
                        scientific_identity=scientific_identity,
                    )
            partial_outputs = [path for path in mdrun_expected if path.exists()]
            if checkpoint_validation is None:
                checkpoint_validation = (
                    validate_checkpoint_for_resume(local_cpt, gmx_executable=gmx)
                    if local_cpt.exists()
                    else CheckpointValidation(
                        CPT_MISSING, local_cpt,
                        f"Checkpoint is missing: {local_cpt}",
                    )
                )
            resume_decision = decide_stage_resume(
                completed_stage=False,
                scientific_identity_matches=True,
                partial_outputs_exist=bool(partial_outputs),
                checkpoint_validation=checkpoint_validation,
            )
            if resume_decision.action == BLOCK_RECOVERY:
                recovery.record(
                    marker_name, "blocked", resume_decision.detail,
                    files=[*partial_outputs, *([local_cpt] if local_cpt.exists() else [])],
                )
                raise ValidationError(
                    f"Cannot safely recover partial {stage} stage: "
                    f"{checkpoint_validation.state}. {resume_decision.detail}"
                )
            resume_cpt = resume_decision.checkpoint
            stage_config: Mapping[str, Any] = mdp_config
            hardware = config.get("hardware", {})
            if (
                stage == "md" and isinstance(hardware, Mapping)
                and bool(hardware.get("auto_benchmark", False))
                and not runner.dry_run
            ):
                if benchmark_config is None:
                    if resume_cpt is not None:
                        reason = (
                            "生产阶段已有 .cpt；为保持续跑参数一致并避免重复计算，"
                            "本次跳过自动性能测速。"
                        )
                        record_benchmark_skip(project_root, reason)
                        recovery.record(
                            "gromacs_benchmark", "skipped", reason,
                            files=[resume_cpt],
                        )
                        benchmark_config = config
                    else:
                        benchmark_result = benchmark_mdrun(
                            project_root, tpr, config, runner, gmx,
                            steps=int(hardware.get("benchmark_steps", 1000)),
                            allow_fallback=True,
                        )
                        if benchmark_result.get("best"):
                            benchmark_config = apply_benchmark_hardware(config, benchmark_result)
                        else:
                            benchmark_config = dict(config)
                            fallback_hardware = benchmark_result.get("fallback_hardware")
                            if isinstance(fallback_hardware, Mapping):
                                selected_hardware = dict(config.get("hardware", {}))
                                selected_hardware.update(dict(fallback_hardware))
                                benchmark_config["hardware"] = selected_hardware
                            recovery.record(
                                "gromacs_benchmark", "fallback",
                                str(benchmark_result.get("detail") or "测速失败，保留用户硬件设置"),
                                files=[project_root / "reports" / "gromacs_benchmark.md"],
                            )
                stage_config = benchmark_config
            invocation = MdrunInvocation(
                command=tuple(_mdrun_command(gmx, stem, stage_config, resume_cpt)),
                cwd=stage_dir,
                required_inputs=tuple([tpr] + ([resume_cpt] if resume_cpt else [])),
                expected_outputs=tuple(mdrun_expected),
                environment=tuple(_mdrun_environment(stage_config, stem).items()),
                startup_clean=(resume_cpt is None and not partial_outputs),
                stage=stage,
                replica=replica,
                run_id=getattr(runner, "run_id", None),
                execution_id=getattr(runner, "execution_id", None),
                checkpoint_paths=(() if stage == "em" else (local_cpt,)),
            )
            parallel_jobs = (
                _production_parallel_jobs(stage_config, replicas)
                if stage == "md" else 1
            )
            if stage == "md" and parallel_jobs > 1:
                pending_production.append(PreparedProduction(
                    invocation=invocation,
                    mdp_config=mdp_config,
                    stage_config=stage_config,
                    replica=replica,
                    stage_dir=stage_dir,
                    stem=stem,
                    tpr=tpr,
                    local_cpt=local_cpt,
                    energy_summary=energy_summary,
                    mdrun_expected=tuple(mdrun_expected),
                    checkpoint_expected=tuple(checkpoint_expected),
                    marker_name=marker_name,
                    grompp_marker=grompp_marker,
                    grompp_inputs=tuple(grompp_inputs),
                    expected_suffixes=tuple(expected_suffixes),
                ))
                continue
            _run_mdrun_batch(runner, [invocation], parallel_jobs=1)
            results.append(_finalize_simulation_stage(
                project_root, config, runner, gmx, checkpoints,
                stage=stage, replica=replica, stage_dir=stage_dir, stem=stem,
                tpr=tpr, local_cpt=local_cpt, energy_summary=energy_summary,
                mdrun_expected=mdrun_expected,
                checkpoint_expected=checkpoint_expected,
                marker_name=marker_name, grompp_marker=grompp_marker,
                grompp_inputs=grompp_inputs, expected_suffixes=expected_suffixes,
                mdp_config=mdp_config,
            ))
        if pending_production:
            parallel_jobs = _production_parallel_jobs(
                pending_production[0].stage_config, replicas,
            )
            _run_mdrun_batch(
                runner,
                [item.invocation for item in pending_production],
                parallel_jobs=parallel_jobs,
            )
            for item in pending_production:
                results.append(_finalize_simulation_stage(
                    project_root, config, runner, gmx, checkpoints,
                    stage="md", replica=item.replica,
                    stage_dir=item.stage_dir, stem=item.stem,
                    tpr=item.tpr, local_cpt=item.local_cpt,
                    energy_summary=item.energy_summary,
                    mdrun_expected=item.mdrun_expected,
                    checkpoint_expected=item.checkpoint_expected,
                    marker_name=item.marker_name, grompp_marker=item.grompp_marker,
                    grompp_inputs=item.grompp_inputs,
                    expected_suffixes=item.expected_suffixes,
                    mdp_config=item.mdp_config,
                ))
    all_stage_results: list[dict[str, Any]] = []
    for replica in range(1, replicas + 1):
        for stage in STAGES:
            if stage == "em" and replica > 1:
                continue
            stage_dir, stem = _paths(project_root, stage, replica, replicas)
            suffixes = ["gro", "edr", "log"] + ([] if stage == "em" else ["cpt", "xtc"])
            if any((stage_dir / f"{stem}.{suffix}").exists() for suffix in suffixes):
                all_stage_results.append(inspect_stage(stage_dir, stem, suffixes, config))
    write_quality_report(project_root, all_stage_results)
    append_equilibration_quality(project_root, config)
    write_equilibration_diagnostics(project_root, config)
    write_file_manifest(project_root)
    return results


def production_files(project_root: Path, config: Mapping[str, Any], replica: int = 1) -> tuple[Path, Path, Path]:
    """Return production TPR, XTC and EDR for an analysis replica."""
    replicas = int(config.get("simulation", {}).get("replicas", 1))
    directory, stem = _paths(project_root, "md", replica, replicas)
    return directory / f"{stem}.tpr", directory / f"{stem}.xtc", directory / f"{stem}.edr"
