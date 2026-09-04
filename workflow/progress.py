"""Read incremental GROMACS logs and calculate GUI simulation progress."""

from __future__ import annotations

import re
from statistics import median
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .config import nsteps, time_to_ps
from .mdp import restraint_schedule


_STEP_TIME_RE = re.compile(
    r"(?im)^\s*Step\s+Time\s*$\s*^\s*(\d+)\s+"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)\s*$"
)
_PERFORMANCE_RE = re.compile(
    r"(?im)^\s*Performance:\s*"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?)\b"
)


@dataclass(frozen=True)
class MdrunPoint:
    step: int
    time_ps: float


@dataclass(frozen=True)
class SimulationProgress:
    phase: str
    stage: str | None
    stage_label: str
    replica: int
    replicas: int
    stage_step: int
    stage_total_steps: int
    stage_completed_ps: float
    stage_total_ps: float
    aggregate_completed_ps: float
    aggregate_total_ps: float
    percent: float
    has_simulation_log: bool
    simulation_complete: bool
    gpu_requested: bool
    gpu_confirmed: bool | None
    gpu_summary: str | None


@dataclass(frozen=True)
class PreparationActivity:
    label: str
    resource: str
    started_at_epoch: float | None
    typical_min_seconds: float | None
    typical_max_seconds: float | None


@dataclass(frozen=True)
class HemeRouteProgress:
    center_id: str
    route: str
    stage: str
    completed: float
    total: float
    percent: float
    eta_low_seconds: float | None
    eta_high_seconds: float | None
    detail: str


HEME_ROUTE_STAGE_WEIGHTS: dict[str, dict[str, float]] = {
    "forcefield-template": {
        "chemistry_review": 0.10, "template_resolve": 0.35, "template_validate": 0.55,
    },
    "mcpb": {
        "chemistry_review": 0.03, "mcpb_model": 0.04, "mcpb_step1": 0.06,
        "mcpb_step2": 0.07, "mcpb_qm": 0.65, "mcpb_step3": 0.05,
        "mcpb_step4": 0.04, "mcpb_convert": 0.03, "mcpb_validate": 0.03,
    },
    "qmmm": {
        "chemistry_review": 0.05, "qmmm_base": 0.10, "qmmm_input": 0.10,
        "qmmm_single_point": 0.35, "qmmm_smoke": 0.40,
    },
}


def _parse_utc_epoch(value: object) -> float | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def collect_heme_route_progress(
    config: Mapping[str, Any],
) -> tuple[HemeRouteProgress, ...]:
    """Read per-center state without touching expensive route processes."""
    from .heme_runner import heme_route_workspace
    from .state_machine.store import WorkflowStore

    centers = config.get("heme", {}).get("centers", {})
    centers = centers if isinstance(centers, Mapping) else {}
    rows: list[HemeRouteProgress] = []
    now = datetime.now(timezone.utc).timestamp()
    initial_ranges = {
        "forcefield-template": (300.0, 1200.0),
        "mcpb": (7200.0, 43200.0),
        "qmmm": (1800.0, 7200.0),
    }
    for center_id, center in centers.items():
        if not isinstance(center, Mapping):
            continue
        route = str(center.get("route") or "unconfigured")
        if route not in HEME_ROUTE_STAGE_WEIGHTS:
            continue
        store = WorkflowStore(heme_route_workspace(config, str(center_id)))
        try:
            state = store.read_state()
        except (OSError, RuntimeError):
            low, high = initial_ranges[route]
            rows.append(HemeRouteProgress(
                str(center_id), route, "waiting", 0.0, 1.0, 0.0,
                low, high, "等待路线状态文件",
            ))
            continue
        weights = HEME_ROUTE_STAGE_WEIGHTS[route]
        completed = 0.0
        stage = "waiting"
        detail = "等待运行"
        for node_id, weight in weights.items():
            record = state.get("nodes", {}).get(node_id, {})
            status = str(record.get("status") or "pending")
            progress = record.get("progress", {})
            if status in {"passed", "skipped"}:
                completed += weight
            elif status == "running":
                total = float(progress.get("total") or 1.0)
                fraction = min(1.0, max(0.0, float(progress.get("completed") or 0.0) / total))
                completed += weight * fraction
                stage, detail = node_id, str(record.get("detail") or "运行中")
            elif status in {"blocked", "failed", "paused", "interrupted"}:
                stage, detail = node_id, str(record.get("detail") or status)
            elif stage == "waiting":
                stage, detail = node_id, str(record.get("detail") or "等待前置步骤")
        percent = min(100.0, completed * 100.0)
        low, high = initial_ranges[route]
        started = _parse_utc_epoch(state.get("created_at_utc"))
        if percent >= 100.0:
            eta_low = eta_high = 0.0
        elif started is not None and percent >= 1.0:
            measured = max(0.0, now - started) * (100.0 - percent) / percent
            eta_low = max(0.0, min(low, measured * 0.75))
            eta_high = max(eta_low, min(high * 3.0, measured * 1.5))
        else:
            eta_low, eta_high = low, high
        if any(
            str(record.get("status")) in {"blocked", "failed", "paused", "interrupted"}
            for record in state.get("nodes", {}).values() if isinstance(record, Mapping)
        ):
            eta_low = eta_high = None
        rows.append(HemeRouteProgress(
            str(center_id), route, stage, completed, 1.0, percent,
            eta_low, eta_high, detail,
        ))
    return tuple(rows)


_PREPARATION_COMMANDS = (
    (re.compile(r"\bacpype\b", re.I), "配体参数化：ACPYPE/Antechamber", "CPU", 120.0, 1800.0),
    (re.compile(r"\bantechamber\b", re.I), "配体电荷计算：Antechamber", "CPU", 120.0, 1800.0),
    (re.compile(r"\bobabel\b", re.I), "配体结构转换与化学身份检查", "CPU", 10.0, 300.0),
    (re.compile(r"\bpdb2gmx\b", re.I), "生成蛋白/核酸拓扑", "CPU", 30.0, 600.0),
    (re.compile(r"\b(?:solvate|insert-molecules|genion)\b", re.I), "构建溶剂盒与离子", "CPU", 30.0, 900.0),
    (re.compile(r"\bgrompp\b", re.I), "生成 GROMACS 运行输入", "CPU", 10.0, 300.0),
)
_WORKFLOW_TIMESTAMP = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3})")


def _read_bounded_text(path: Path, limit: int, *, tail: bool = False) -> str | None:
    """Read a bounded UTF-8 fragment, tolerating a transient Windows file lock."""
    path = Path(path)
    try:
        if not path.is_file():
            return None
        with path.open("rb") as handle:
            if tail:
                size = path.stat().st_size
                if size > limit:
                    handle.seek(size - limit)
            return handle.read(limit).decode("utf-8", errors="replace")
    except OSError:
        # GROMACS, antivirus software, or a network filesystem may briefly
        # deny access while the growing log is flushed.  The GUI retries on
        # its next timer tick; a monitoring read must never stop the MD run.
        return None


def collect_preparation_activity(project_root: Path) -> PreparationActivity | None:
    """Describe the last preparation command before an mdrun log exists."""
    path = Path(project_root) / "logs" / "workflow.log"
    text = _read_bounded_text(path, 512 * 1024, tail=True)
    if text is None:
        return None
    lines = text.splitlines()
    for line in reversed(lines):
        if " RUN " not in line:
            continue
        for pattern, label, resource, low, high in _PREPARATION_COMMANDS:
            if not pattern.search(line):
                continue
            timestamp = _WORKFLOW_TIMESTAMP.match(line)
            started = None
            if timestamp:
                try:
                    started = datetime.strptime(
                        timestamp.group(1), "%Y-%m-%d %H:%M:%S,%f",
                    ).timestamp()
                except ValueError:
                    pass
            return PreparationActivity(label, resource, started, low, high)
    return None


def estimate_remaining_seconds(
    samples: list[tuple[float, float]], current_percent: float,
    *, minimum_window_seconds: float = 10.0,
) -> float | None:
    """Estimate remaining wall time from recent monotonic percent samples."""
    if current_percent >= 100.0:
        return 0.0
    if len(samples) < 2:
        return None
    latest_time, latest_percent = samples[-1]
    candidates = [
        item for item in samples[:-1]
        if latest_time - item[0] >= minimum_window_seconds
        and latest_percent > item[1]
    ]
    if not candidates:
        return None
    first_time, first_percent = candidates[0]
    rate = (latest_percent - first_percent) / (latest_time - first_time)
    if rate <= 0:
        return None
    return max(0.0, (100.0 - current_percent) / rate)


def estimate_remaining_from_throughput(
    completed_ps: float,
    total_ps: float,
    ns_per_day: float | None,
) -> float | None:
    """Estimate remaining wall time from a benchmark or measured throughput.

    ``completed_ps`` and ``total_ps`` may aggregate several replicas.  In that
    case ``ns_per_day`` must be the matching aggregate throughput.  This is a
    fallback for GUI startup and temporarily unchanged log files; live progress
    samples remain the preferred estimate.
    """
    if ns_per_day is None:
        return None
    try:
        completed = max(0.0, float(completed_ps))
        total = max(0.0, float(total_ps))
        throughput = float(ns_per_day)
    except (TypeError, ValueError):
        return None
    if throughput <= 0.0 or total <= 0.0:
        return None
    remaining_ns = max(0.0, total - min(completed, total)) / 1000.0
    return remaining_ns / throughput * 86400.0


def parse_performance_ns_per_day_text(text: str) -> float | None:
    """Return the last valid GROMACS ``Performance: ns/day`` value."""
    values = []
    for match in _PERFORMANCE_RE.finditer(str(text or "")):
        try:
            value = float(match.group(1))
        except (TypeError, ValueError):
            continue
        if value > 0.0:
            values.append(value)
    return values[-1] if values else None


def parse_performance_ns_per_day(path: Path) -> float | None:
    """Read a completed or previously interrupted mdrun performance record."""
    text = _read_bounded_text(Path(path), 2 * 1024 * 1024, tail=True)
    return None if text is None else parse_performance_ns_per_day_text(text)


def collect_historical_throughput(project_root: Path) -> float | None:
    """Find the closest available mdrun speed for an immediate numeric ETA.

    Production logs are preferred.  When a production continuation has not yet
    written a new Step, the previous stopped segment often already contains a
    final ``Performance`` line.  A completed NPT/NVT stage is the next-best
    estimate because it uses the same solvated system on the same computer.
    """
    root = Path(project_root)
    groups = (
        ("09_md", "md.log"),
        ("08_npt", "npt.log"),
        ("07_nvt", "nvt.log"),
        ("07_heating", "heating.log"),
    )
    for directory, filename in groups:
        base = root / directory
        if not base.is_dir():
            continue
        values = [
            value
            for path in sorted(base.rglob(filename))
            if (value := parse_performance_ns_per_day(path)) is not None
        ]
        if values:
            return float(median(values))
    return None


def parse_gpu_offload_text(text: str) -> bool | None:
    """Return whether an mdrun log confirms GPU task assignment."""
    value = str(text or "")
    if re.search(
        r"(?:\d+\s+GPU(?:s)? selected for this run|Mapping of GPU IDs|"
        r"GPU tasks on host|nonbonded interactions[^\n]*on the GPU)",
        value, re.I,
    ):
        return True
    if re.search(
        r"(?:no compatible GPU|GPU acceleration is not available|"
        r"Cannot run[^\n]*on a GPU|failed to initialize[^\n]*GPU)",
        value, re.I,
    ):
        return False
    return None


def parse_gpu_offload(path: Path, *, head_bytes: int = 512 * 1024) -> bool | None:
    text = _read_bounded_text(Path(path), head_bytes)
    if text is None:
        return None
    return parse_gpu_offload_text(text)


def parse_gpu_task_summary_text(text: str) -> str | None:
    """Summarize the actual PP/PME/bonded/update placement from mdrun output."""
    value = str(text or "")
    gpu_tasks: list[str] = []
    cpu_tasks: list[str] = []
    if re.search(r"short-ranged[^\n]*interactions[^\n]*on the GPU", value, re.I):
        gpu_tasks.append("短程非键合")
    if re.search(r"most bonded interactions[^\n]*on the GPU", value, re.I):
        gpu_tasks.append("键合")
    if re.search(r"PME tasks will do all aspects on the GPU", value, re.I):
        gpu_tasks.append("PME")
    if re.search(r"update and constrain coordinates on the GPU", value, re.I):
        gpu_tasks.append("坐标更新/约束")
    elif re.search(r"update and constrain coordinates on the CPU", value, re.I):
        cpu_tasks.append("坐标更新/约束")
    if not gpu_tasks and not cpu_tasks:
        return None
    parts = []
    if gpu_tasks:
        parts.append("GPU=" + "/".join(gpu_tasks))
    if cpu_tasks:
        parts.append("CPU=" + "/".join(cpu_tasks))
    return "；".join(parts)


def parse_gpu_task_summary(path: Path, *, head_bytes: int = 512 * 1024) -> str | None:
    text = _read_bounded_text(Path(path), head_bytes)
    if text is None:
        return None
    return parse_gpu_task_summary_text(text)


def parse_mdrun_progress_text(text: str) -> MdrunPoint | None:
    """Return the last ``Step / Time`` record from a GROMACS mdrun log."""
    last = None
    for last in _STEP_TIME_RE.finditer(text):
        pass  # Keep only the final record without materializing every match.
    if last is None:
        return None
    return MdrunPoint(step=int(last.group(1)), time_ps=float(last.group(2)))


def parse_mdrun_progress(path: Path, *, tail_bytes: int = 2 * 1024 * 1024) -> MdrunPoint | None:
    """Read a bounded tail of a growing mdrun log."""
    text = _read_bounded_text(Path(path), tail_bytes, tail=True)
    if text is None:
        return None
    return parse_mdrun_progress_text(text)


def reconcile_simulation_progress(
    previous: SimulationProgress | None,
    current: SimulationProgress,
) -> tuple[SimulationProgress, bool]:
    """Keep GUI progress monotonic across a transient unreadable log tick.

    Returns ``(snapshot, stale)``.  ``stale`` is true only when the complete
    previous snapshot had to be retained because the same running stage
    appeared to move backwards.  Missing GPU evidence is also inherited from
    the previous tick without marking the numeric progress stale.
    """
    if previous is None:
        return current, False
    same_running_stage = (
        previous.phase == "simulation"
        and current.phase in {"simulation", "preparing"}
        and previous.stage == current.stage
        and previous.replica == current.replica
        and not current.simulation_complete
    )
    if not same_running_stage:
        return current, False
    if current.stage_step < previous.stage_step:
        return previous, True
    gpu_confirmed = (
        current.gpu_confirmed
        if current.gpu_confirmed is not None else previous.gpu_confirmed
    )
    gpu_summary = current.gpu_summary or previous.gpu_summary
    if (
        gpu_confirmed != current.gpu_confirmed
        or gpu_summary != current.gpu_summary
    ):
        current = replace(
            current,
            gpu_confirmed=gpu_confirmed,
            gpu_summary=gpu_summary,
        )
    return current, False


def format_physical_time(picoseconds: float) -> str:
    """Format MD physical time and its SI-second equivalent."""
    ps = max(0.0, float(picoseconds))
    if ps >= 1_000_000:
        display = f"{ps / 1_000_000:.4g} μs"
    elif ps >= 1_000:
        display = f"{ps / 1_000:.4g} ns"
    else:
        display = f"{ps:.4g} ps"
    return f"{display}（{ps * 1e-12:.4g} 秒）"


def format_wall_time(seconds: float | None) -> str:
    """Format elapsed/remaining wall-clock seconds compactly."""
    if seconds is None or seconds < 0:
        return "计算中"
    total = int(round(seconds))
    days, rem = divmod(total, 86_400)
    hours, rem = divmod(rem, 3_600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}天 {hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def collect_simulation_progress(project_root: Path, config: Mapping[str, Any]) -> SimulationProgress:
    """Inspect stage logs/outputs and return aggregate sequential-work progress."""
    root = Path(project_root)
    sim = config.get("simulation", {})
    dt_fs = float(sim.get("timestep_fs", 2.0))
    dt_ps = dt_fs / 1000.0
    replicas = int(sim.get("replicas", 1))
    workflow = config.get("workflow", {})
    protocol = workflow.get("protocol", {}) if isinstance(workflow, Mapping) else {}
    heating = protocol.get("heating", {}) if isinstance(protocol, Mapping) else {}
    heating_enabled = bool(
        isinstance(heating, Mapping)
        and heating.get("enabled", False)
        and float(heating.get("duration_ps", 0) or 0) > 0
    )
    specs = [
        ("em", "能量最小化", "06_em", sim.get("minimization_steps", 50_000), 0.0),
    ]
    if heating_enabled:
        heating_ps = float(heating.get("duration_ps", 100))
        specs.append((
            "heating", "受控升温", "07_heating",
            nsteps(heating_ps, dt_fs, default_unit="ps"), heating_ps,
        ))
    specs.extend((
        ("nvt", "NVT 平衡", "07_nvt", nsteps(sim.get("nvt_time_ps", 500), dt_fs, default_unit="ps"),
         time_to_ps(sim.get("nvt_time_ps", 500), default_unit="ps")),
        ("npt", "NPT 平衡", "08_npt", nsteps(sim.get("npt_time_ps", 1_000), dt_fs, default_unit="ps"),
         time_to_ps(sim.get("npt_time_ps", 1_000), default_unit="ps")),
        ("md", "生产期 MD", "09_md", nsteps(sim.get("production_time_ns", 100), dt_fs, default_unit="ns"),
         time_to_ps(sim.get("production_time_ns", 100), default_unit="ns")),
    ))

    segments: list[dict[str, Any]] = []
    positive_schedule = [value for value in restraint_schedule(config) if value > 0]
    restrained_steps = int(sim.get("restrained_minimization_steps", min(
        10_000, int(sim.get("minimization_steps", 50_000)),
    )))
    for number, force_constant in enumerate(positive_schedule, 1):
        stem = f"em_restrained_{number:02d}"
        stage_dir = root / "06_em" / f"restrained_{number:02d}"
        log = stage_dir / f"{stem}.log"
        complete = (stage_dir / f"{stem}.gro").is_file() and (stage_dir / f"{stem}.edr").is_file()
        point = None if complete else parse_mdrun_progress(log)
        segments.append({
            "stage": stem,
            "label": f"受限 EM（{force_constant:g} kJ mol⁻¹ nm⁻²）",
            "replica": 1,
            "total_steps": restrained_steps,
            "total_ps": 0.0,
            "step": restrained_steps if complete else min(point.step if point else 0, restrained_steps),
            "log": log,
            "log_exists": log.is_file(),
            "complete": complete,
        })
    for replica in range(1, replicas + 1):
        for stage, label, directory, total_steps, total_ps in specs:
            if stage == "em" and replica > 1:
                continue
            stage_dir = root / directory
            if stage != "em" and replicas > 1:
                stage_dir = stage_dir / f"replica_{replica:03d}"
            segment_total_ps = float(total_ps)
            segment_total_steps = int(total_steps)
            if stage == "npt":
                extension_record = stage_dir / "npt_extension.json"
                if extension_record.is_file():
                    try:
                        import json

                        extension = json.loads(extension_record.read_text(encoding="utf-8"))
                        segment_total_ps = max(
                            segment_total_ps,
                            float(extension.get("current_total_ps", segment_total_ps)),
                        )
                        segment_total_steps = nsteps(
                            segment_total_ps, dt_fs, default_unit="ps",
                        )
                    except (OSError, ValueError, TypeError):
                        pass
            log = stage_dir / f"{stage}.log"
            complete = (stage_dir / f"{stage}.gro").is_file() and (stage_dir / f"{stage}.edr").is_file()
            # A finished stage is pinned to its full step count, so only a
            # running stage needs its (potentially large) log parsed each tick.
            if complete:
                step = segment_total_steps
            else:
                point = parse_mdrun_progress(log)
                step = min(point.step if point else 0, segment_total_steps)
            segments.append({
                "stage": stage, "label": label, "replica": replica,
                "total_steps": segment_total_steps, "total_ps": segment_total_ps,
                "step": step, "log": log, "log_exists": log.is_file(), "complete": complete,
            })

    total_work = sum(max(1, segment["total_steps"]) for segment in segments)
    completed_work = sum(
        max(1, segment["total_steps"]) if segment["complete"]
        else min(segment["step"], segment["total_steps"])
        for segment in segments
    )
    dynamic = [segment for segment in segments if not segment["stage"].startswith("em")]
    aggregate_total_ps = sum(segment["total_ps"] for segment in dynamic)
    aggregate_completed_ps = sum(
        segment["total_ps"] if segment["complete"]
        else min(segment["step"] * dt_ps, segment["total_ps"])
        for segment in dynamic
    )
    incomplete = [segment for segment in segments if not segment["complete"]]
    active = next((segment for segment in incomplete if segment["log_exists"]), incomplete[0] if incomplete else None)
    has_log = any(segment["log_exists"] for segment in segments)
    gpu_requested = bool(config.get("hardware", {}).get("use_gpu", False))
    if active is None:
        return SimulationProgress(
            "analysis", None, "轨迹分析与报告", replicas, replicas, 0, 0, 0.0, 0.0,
            aggregate_total_ps, aggregate_total_ps, 100.0, has_log, True,
            gpu_requested, True if gpu_requested and has_log else None, None,
        )
    stage_ps = (
        0.0 if active["stage"].startswith("em")
        else min(active["step"] * dt_ps, active["total_ps"])
    )
    phase = "simulation" if has_log else "preparing"
    gpu_confirmed = parse_gpu_offload(active["log"]) if gpu_requested else None
    gpu_summary = parse_gpu_task_summary(active["log"]) if gpu_requested else None
    return SimulationProgress(
        phase, active["stage"], active["label"], active["replica"], replicas,
        active["step"], active["total_steps"], stage_ps, active["total_ps"],
        aggregate_completed_ps, aggregate_total_ps,
        100.0 * completed_work / total_work if total_work else 0.0,
        has_log, False, gpu_requested, gpu_confirmed, gpu_summary,
    )
