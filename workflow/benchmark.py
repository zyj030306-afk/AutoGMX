"""Short, auditable GROMACS ``mdrun`` performance trials on the real system."""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from installer.downloader import sha256_file

from .config import time_to_ps
from .errors import ConfigurationError, ValidationError
from .resource_control import (
    gpu_offload_policy, gpu_policy_label, gpu_task_flags, mdrun_environment,
)
from .runner import CommandRunner


LOG = logging.getLogger("autogmx.benchmark")
BENCHMARK_PROTOCOL_VERSION = 3
PERFORMANCE_RE = re.compile(
    r"(?im)^\s*Performance:\s*([0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?\d+)?)"
    r"(?:\s+([0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?\d+)?))?"
)
_PROGRESS_REPLACE_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2, 0.4, 0.8)


@dataclass(frozen=True)
class BenchmarkCandidate:
    """One explicit thread/task-placement configuration."""

    identifier: str
    label: str
    mpi_ranks: int
    openmp_threads: int
    use_gpu: bool
    gpu_target_percent: int
    gpu_id: int | None
    task_assignment: tuple[tuple[str, str], ...] = ()
    cuda_graphs: bool = False

    @property
    def policy(self) -> str:
        return gpu_offload_policy(self.gpu_target_percent if self.use_gpu else 0)

    def hardware(self) -> dict[str, Any]:
        return {
            "mpi_ranks": self.mpi_ranks,
            "openmp_threads": self.openmp_threads,
            "use_gpu": self.use_gpu,
            "gpu_priority": self.policy == "gpu-priority",
            "gpu_target_percent": self.gpu_target_percent if self.use_gpu else 0,
            "gpu_offload_policy": self.policy,
            "gpu_id": self.gpu_id if self.use_gpu else None,
            "gpu_task_assignment": dict(self.task_assignment) if self.use_gpu else {},
            "cuda_graphs": bool(self.cuda_graphs and self.use_gpu),
        }


def parse_performance(text: str) -> tuple[float, float | None] | None:
    """Parse the final GROMACS ``Performance: ns/day hour/ns`` line."""
    matches = list(PERFORMANCE_RE.finditer(str(text or "")))
    if not matches:
        return None
    match = matches[-1]
    ns_per_day = float(match.group(1))
    if ns_per_day <= 0:
        return None
    hour_per_ns = float(match.group(2)) if match.group(2) is not None else 24.0 / ns_per_day
    return ns_per_day, hour_per_ns


def _thread_pairs(max_threads: int) -> list[tuple[int, int]]:
    """Small, bounded rank/thread grid that never exceeds the user's CPU cap."""
    maximum = max(1, int(max_threads))
    pairs = [(1, maximum)]
    for ranks in (2, 4):
        if maximum >= ranks:
            pairs.append((ranks, max(1, maximum // ranks)))
    for threads in (max(1, maximum // 2), min(8, maximum), min(4, maximum), 1):
        pairs.append((1, threads))
    return list(dict.fromkeys(pairs))


def benchmark_candidates(config: Mapping[str, Any], *, limit: int = 8) -> list[BenchmarkCandidate]:
    """Generate explicit, deduplicated candidates within selected resources."""
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    maximum = max(1, int(hardware.get("openmp_threads", 1)))
    current_ranks = max(1, int(hardware.get("mpi_ranks", 1)))
    current_threads = max(1, int(hardware.get("openmp_threads", maximum)))
    use_gpu = bool(hardware.get("use_gpu", False))
    current_target = int(float(hardware.get("gpu_target_percent", 100))) if use_gpu else 0
    gpu_value = hardware.get("gpu_id")
    try:
        gpu_id = max(0, int(gpu_value)) if gpu_value is not None else 0
    except (TypeError, ValueError):
        gpu_id = 0

    candidates: list[BenchmarkCandidate] = []
    seen: set[tuple[Any, ...]] = set()

    def add(
        label: str,
        ranks: int,
        threads: int,
        gpu: bool,
        target: int,
        assignment: Mapping[str, str] | None = None,
        *,
        cuda_graphs: bool = False,
    ) -> None:
        placement = tuple((key, str(value)) for key, value in (assignment or {}).items())
        key = (
            ranks, threads, gpu, target if gpu else 0, gpu_id if gpu else None,
            placement if gpu else (), bool(cuda_graphs and gpu),
        )
        if key in seen or len(candidates) >= max(1, limit):
            return
        seen.add(key)
        candidates.append(BenchmarkCandidate(
            f"candidate_{len(candidates) + 1:02d}", label,
            ranks, threads, gpu, target if gpu else 0, gpu_id if gpu else None,
            placement if gpu else (), bool(cuda_graphs and gpu),
        ))

    current_flags = gpu_task_flags(current_target if use_gpu else 0, dynamics=True)
    current_assignment = dict(zip(current_flags[::2], current_flags[1::2]))
    current_assignment = {key.lstrip("-"): value for key, value in current_assignment.items()}
    add(
        "当前设置", current_ranks, current_threads, use_gpu, current_target,
        current_assignment if use_gpu else None,
        cuda_graphs=bool(hardware.get("cuda_graphs", False)),
    )
    if use_gpu:
        all_gpu = {"nb": "gpu", "pme": "gpu", "bonded": "gpu", "update": "gpu"}
        bonded_cpu = {**all_gpu, "bonded": "cpu"}
        update_cpu = {**bonded_cpu, "update": "cpu"}
        gpu_bonded_update_cpu = {**all_gpu, "update": "cpu"}
        cpu_pme = {**update_cpu, "pme": "cpu"}
        thread_trials = list(dict.fromkeys((
            max(1, round(maximum * 0.75)),
            max(1, maximum // 2),
            min(4, maximum),
        )))
        threads = thread_trials[0]
        add(f"GPU 优先 / resident（{threads} CPU 线程）", 1, threads, True, 100, all_gpu)
        add("GPU resident + CPU bonded", 1, maximum, True, 100, bonded_cpu)
        add("GPU PP/PME + CPU update", 1, maximum, True, 60, update_cpu)
        add("GPU PP/PME/bonded + CPU update", 1, maximum, True, 60, gpu_bonded_update_cpu)
        add("GPU PP + CPU PME", 1, maximum, True, 25, cpu_pme)
        if bool(hardware.get("benchmark_cuda_graphs", False)):
            add(
                "GPU resident + CUDA Graphs（实验）", 1, thread_trials[0],
                True, 100, all_gpu, cuda_graphs=True,
            )
        add("CPU 对照", 1, maximum, False, 0)
        # Cover distinct task placements before spending remaining trials on
        # thread counts for the same GPU-resident placement.
        for threads in thread_trials[1:]:
            add(f"GPU 优先 / resident（{threads} CPU 线程）", 1, threads, True, 100, all_gpu)
    else:
        for ranks, threads in _thread_pairs(maximum):
            add("CPU 并行组合", ranks, threads, False, 0)
    return candidates


def candidate_command(
    gmx: str, tpr: Path, candidate: BenchmarkCandidate, *, steps: int,
) -> list[str]:
    """Build one isolated benchmark command without changing the TPR physics."""
    external_mpi = Path(gmx).stem.lower().startswith("gmx_mpi")
    if external_mpi and candidate.mpi_ranks > 1:
        mpirun = shutil.which("mpirun") or shutil.which("mpiexec")
        if not mpirun:
            raise ValidationError("gmx_mpi 性能测速需要 PATH 中存在 mpirun 或 mpiexec")
        command = [mpirun, "-np", str(candidate.mpi_ranks), gmx, "mdrun"]
    else:
        command = [gmx, "mdrun"]
    command.extend([
        "-s", str(tpr), "-deffnm", "benchmark",
        # Do not force an early -resetstep.  GROMACS 2025 can still be tuning
        # PME at that point and aborts rather than printing Performance.
        "-nsteps", str(steps),
        "-ntomp", str(candidate.openmp_threads), "-pin", "on", "-noconfout",
    ])
    if not external_mpi:
        command.extend(["-ntmpi", str(candidate.mpi_ranks)])
    command.extend(gpu_task_flags(
        candidate.gpu_target_percent if candidate.use_gpu else 0,
        dynamics=True, assignment=dict(candidate.task_assignment) or None,
    ))
    if candidate.use_gpu and candidate.gpu_id is not None:
        command.extend(["-gpu_id", str(candidate.gpu_id)])
    return command


def candidate_environment(candidate: BenchmarkCandidate) -> dict[str, str]:
    """Environment used by a benchmark candidate and later production mdrun."""
    return mdrun_environment(candidate.hardware(), dynamics=True)


def _fingerprint(
    tpr: Path,
    gmx: str,
    steps: int,
    candidates: list[BenchmarkCandidate],
    config: Mapping[str, Any],
) -> str:
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    simulation = config.get("simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    payload = {
        "benchmark_protocol_version": BENCHMARK_PROTOCOL_VERSION,
        "tpr_sha256": sha256_file(tpr),
        "gromacs": str(gmx),
        "steps": steps,
        "candidates": [asdict(item) for item in candidates],
        "benchmark_goal": str(hardware.get("benchmark_goal", "single")),
        "max_parallel_replicas": int(hardware.get("max_parallel_replicas", 2)),
        "replicas": int(simulation.get("replicas", 1)),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _write_reports(project_root: Path, payload: Mapping[str, Any]) -> tuple[Path, Path, Path]:
    reports = project_root / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    json_path = reports / "gromacs_benchmark.json"
    markdown_path = reports / "gromacs_benchmark.md"
    csv_path = reports / "gromacs_benchmark.csv"
    temporary = json_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(json_path)

    ranked = list(payload.get("ranked_candidates", []))
    lines = [
        "# GROMACS 性能测速与参数排名", "",
        "> 使用当前体系的同一份生产 TPR；只改变并行和 CPU/GPU 任务放置参数。",
        "> ns/day 越大越快。短时结果会受其他程序、温度和启动调优影响，正式运行日志仍是最终依据。",
        "",
        f"- 测速步数：{payload.get('steps')}",
        f"- TPR SHA256：`{payload.get('tpr_sha256')}`",
        f"- GROMACS：`{payload.get('gromacs')}`", "",
        "| 排名 | 状态 | ns/day | hour/ns | MPI ranks | OpenMP threads | GPU 策略 | GPU | 完整参数 |",
        "|---:|---|---:|---:|---:|---:|---|---:|---|",
    ]
    if payload.get("status") == "FALLBACK":
        lines[8:8] = [
            "> " + str(payload.get("detail") or "自动测速没有得到可排名结果。"),
            "",
        ]
    for rank, item in enumerate(ranked, 1):
        command = " ".join(str(value) for value in item.get("command", [])).replace("|", "\\|")
        ns_day = item.get("ns_per_day")
        hours = item.get("hour_per_ns")
        lines.append(
            f"| {rank} | {item.get('status')} | "
            f"{float(ns_day):.3f} | {float(hours):.5f} | "
            f"{item.get('mpi_ranks')} | {item.get('openmp_threads')} | "
            f"{item.get('gpu_policy_label')} | {item.get('gpu_id', '')} | `{command}` |"
            if ns_day is not None and hours is not None else
            f"| {rank} | {item.get('status')} | — | — | {item.get('mpi_ranks')} | "
            f"{item.get('openmp_threads')} | {item.get('gpu_policy_label')} | "
            f"{item.get('gpu_id', '')} | `{command}` |"
        )
    probe = payload.get("throughput_probe")
    if isinstance(probe, Mapping):
        lines.extend([
            "", "## 多重复总吞吐短测", "",
            f"- 状态：{probe.get('status')}",
            f"- 单任务：{float(probe.get('single_ns_per_day') or 0):.3f} ns/day",
            f"- 双任务合计：{float(probe.get('aggregate_ns_per_day') or 0):.3f} ns/day",
            f"- 每任务 OpenMP：{probe.get('openmp_threads_per_job', '—')}",
            f"- 是否采用并发：{'是' if probe.get('selected') else '否'}",
            f"- 判定：{probe.get('reason') or '—'}",
            "- GPU/显存占用率不参与排名；仅比较 GROMACS Performance 的 ns/day。",
        ])
    failures = [item for item in payload.get("candidates", []) if item.get("status") != "PASS"]
    if failures:
        lines.extend(["", "## 未通过的组合", ""])
        for item in failures:
            lines.append(f"- {item.get('identifier')}：{item.get('detail') or '未得到性能数据'}")
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    columns = [
        "rank", "identifier", "label", "status", "ns_per_day", "hour_per_ns",
        "mpi_ranks", "openmp_threads", "gpu_policy", "gpu_id", "task_assignment",
        "cuda_graphs", "environment", "command", "detail",
    ]
    rank_by_id = {item.get("identifier"): rank for rank, item in enumerate(ranked, 1)}
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for item in payload.get("candidates", []):
            writer.writerow({
                "rank": rank_by_id.get(item.get("identifier"), ""),
                **{key: item.get(key, "") for key in columns if key not in {"rank", "command"}},
                "command": " ".join(str(value) for value in item.get("command", [])),
            })
    return json_path, markdown_path, csv_path


def _write_progress(project_root: Path, payload: Mapping[str, Any]) -> Path:
    path = project_root / "reports" / "gromacs_benchmark_progress.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for attempt in range(len(_PROGRESS_REPLACE_RETRY_DELAYS) + 1):
        try:
            os.replace(temporary, path)
            break
        except PermissionError:
            if attempt >= len(_PROGRESS_REPLACE_RETRY_DELAYS):
                raise
            time.sleep(_PROGRESS_REPLACE_RETRY_DELAYS[attempt])
    return path


def record_benchmark_skip(project_root: Path, reason: str) -> Path:
    """Record why automatic tuning was skipped without erasing old diagnostics."""
    detail = str(reason).strip() or "Automatic benchmark was skipped"
    payload = {
        "schema_version": 1,
        "status": "SKIPPED_RESUME",
        "current": 0,
        "total": 0,
        "completed": 0,
        "detail": detail,
    }
    _write_progress(Path(project_root), payload)
    path = Path(project_root) / "reports" / "gromacs_benchmark_resume.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return path


def benchmark_replica_throughput(
    project_root: Path,
    tpr: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    best: Mapping[str, Any],
    *,
    steps: int,
    timeout: float,
    run_root: Path,
) -> dict[str, Any]:
    """Compare one fastest run with two isolated runs sharing the selected GPU."""
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    simulation = config.get("simulation", {})
    simulation = simulation if isinstance(simulation, Mapping) else {}
    goal = str(hardware.get("benchmark_goal", "single")).strip().lower()
    replicas = max(1, int(simulation.get("replicas", 1)))
    jobs = min(2, replicas, max(1, int(hardware.get("max_parallel_replicas", 2))))
    baseline = float(best.get("ns_per_day") or 0.0)
    if goal != "throughput" or jobs < 2 or not bool(best.get("use_gpu", False)):
        return {
            "status": "SKIPPED", "selected": False, "parallel_jobs": 1,
            "single_ns_per_day": baseline,
            "aggregate_ns_per_day": baseline,
            "reason": "单轨迹目标、重复数不足或最快组合未使用 GPU。",
        }

    maximum_threads = max(1, int(hardware.get("openmp_threads", 1)))
    if maximum_threads < jobs:
        return {
            "status": "SKIPPED", "selected": False, "parallel_jobs": 1,
            "single_ns_per_day": baseline,
            "aggregate_ns_per_day": baseline,
            "reason": "CPU 线程上限不足以给每个并发任务分配至少一个线程。",
        }
    per_job_threads = max(1, maximum_threads // jobs)
    raw_assignment = best.get("task_assignment") or ()
    assignment = tuple(
        (str(item[0]), str(item[1]))
        for item in raw_assignment
        if isinstance(item, (list, tuple)) and len(item) == 2
    )
    candidate = BenchmarkCandidate(
        "throughput_02",
        "两个独立重复并发",
        1,
        per_job_threads,
        bool(best.get("use_gpu", False)),
        int(best.get("gpu_target_percent", 100)),
        int(best.get("gpu_id", 0)) if best.get("gpu_id") is not None else 0,
        assignment,
        bool(best.get("cuda_graphs", False)),
    )
    environment = candidate_environment(candidate)
    throughput_root = run_root / "throughput_02"
    commands: list[list[str]] = []

    def execute(job: int) -> dict[str, Any]:
        directory = throughput_root / f"job_{job:02d}"
        directory.mkdir(parents=True, exist_ok=True)
        command = candidate_command(gmx, tpr, candidate, steps=steps)
        commands.append(command)
        result = runner.run(
            command, cwd=directory, required_inputs=[tpr], timeout=timeout,
            allow_failure=True, env=environment,
        )
        log_path = directory / "benchmark.log"
        log_text = (
            log_path.read_text(encoding="utf-8", errors="replace")
            if log_path.is_file() else ""
        )
        performance = parse_performance("\n".join((result.stdout, result.stderr, log_text)))
        return {
            "job": job,
            "status": "PASS" if result.returncode == 0 and performance else "FAIL",
            "returncode": result.returncode,
            "ns_per_day": performance[0] if performance else None,
            "hour_per_ns": performance[1] if performance else None,
            "command": command,
            "detail": "" if performance else (result.stderr or result.stdout or log_text)[-1200:],
        }

    _write_progress(project_root, {
        "status": "THROUGHPUT", "current": 0, "total": jobs,
        "completed": 0, "steps": steps,
        "label": "测试两个独立重复的总 ns/day",
    })
    with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix="autogmx-throughput") as pool:
        results = list(pool.map(execute, range(1, jobs + 1)))
    passed = [item for item in results if item["status"] == "PASS"]
    aggregate = sum(float(item["ns_per_day"]) for item in passed)
    selected = len(passed) == jobs and aggregate >= baseline * 1.05
    reason = (
        f"双任务合计 {aggregate:.3f} ns/day，比单任务 {baseline:.3f} ns/day 至少快 5%。"
        if selected else
        f"双任务合计 {aggregate:.3f} ns/day 未稳定超过单任务 {baseline:.3f} ns/day 的 5%，保留单任务。"
        if len(passed) == jobs else
        "至少一个并发短测未完成，保留单任务以避免阻断正式 MD。"
    )
    return {
        "status": "PASS" if len(passed) == jobs else "FAIL",
        "selected": selected,
        "parallel_jobs": jobs,
        "single_ns_per_day": baseline,
        "aggregate_ns_per_day": aggregate,
        "openmp_threads_per_job": per_job_threads,
        "gpu_id": candidate.gpu_id,
        "task_assignment": dict(candidate.task_assignment),
        "cuda_graphs": candidate.cuda_graphs,
        "environment": environment,
        "commands": commands,
        "jobs": results,
        "reason": reason,
        "recommended_hardware": candidate.hardware() if selected else dict(best["hardware"]),
    }


def benchmark_mdrun(
    project_root: Path,
    tpr: Path,
    config: Mapping[str, Any],
    runner: CommandRunner,
    gmx: str,
    *,
    steps: int | None = None,
    force: bool = False,
    allow_fallback: bool = False,
) -> dict[str, Any]:
    """Benchmark candidates and return/apply the fastest successful settings."""
    project_root = Path(project_root).resolve()
    tpr = Path(tpr).resolve()
    if not tpr.is_file():
        raise ValidationError(f"性能测速缺少生产期 TPR：{tpr}")
    hardware = config.get("hardware", {})
    hardware = hardware if isinstance(hardware, Mapping) else {}
    benchmark_steps = int(steps if steps is not None else hardware.get("benchmark_steps", 1000))
    if not 500 <= benchmark_steps <= 1_000_000:
        raise ValidationError("GROMACS 性能测速步数必须在 500–1000000 之间")
    timeout = float(hardware.get("benchmark_timeout_seconds", 60))
    if not 10 <= timeout <= 3600:
        raise ValidationError("单组性能测速超时必须在 10–3600 秒之间")
    candidates = benchmark_candidates(config)
    fingerprint = _fingerprint(tpr, gmx, benchmark_steps, candidates, config)
    record_path = project_root / "reports" / "gromacs_benchmark.json"
    if record_path.is_file() and not force:
        try:
            cached = json.loads(record_path.read_text(encoding="utf-8"))
            if cached.get("fingerprint") == fingerprint and cached.get("best"):
                LOG.info("复用相同 TPR、GROMACS 和候选参数的性能测速：%s", record_path)
                return cached
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    run_root = project_root / "09_md" / "benchmark" / fingerprint[:12]
    run_root.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    LOG.info("开始 GROMACS 性能测速：%d 组参数，每组 %d 步", len(candidates), benchmark_steps)
    for index, candidate in enumerate(candidates, 1):
        _write_progress(project_root, {
            "status": "RUNNING", "current": index, "total": len(candidates),
            "label": candidate.label, "completed": index - 1, "steps": benchmark_steps,
        })
        candidate_dir = run_root / candidate.identifier
        candidate_dir.mkdir(parents=True, exist_ok=True)
        command = candidate_command(gmx, tpr, candidate, steps=benchmark_steps)
        LOG.info(
            "测速 %d/%d：%s；MPI=%d，OpenMP=%d，%s",
            index, len(candidates), candidate.label, candidate.mpi_ranks,
            candidate.openmp_threads, gpu_policy_label(
                candidate.gpu_target_percent if candidate.use_gpu else 0,
            ),
        )
        environment = candidate_environment(candidate)
        result = runner.run(
            command, cwd=candidate_dir, required_inputs=[tpr],
            timeout=timeout, allow_failure=True, env=environment,
        )
        log_path = candidate_dir / "benchmark.log"
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
        performance = parse_performance("\n".join((result.stdout, result.stderr, log_text)))
        status = (
            "PASS" if result.returncode == 0 and performance is not None
            else "TIMEOUT" if result.returncode == 124
            else "FAIL"
        )
        detail = ""
        if status != "PASS":
            detail = (result.stderr or result.stdout or log_text or "未生成 Performance 数据")[-1200:].strip()
        item = {
            **asdict(candidate),
            "gpu_policy": candidate.policy,
            "gpu_policy_label": gpu_policy_label(
                candidate.gpu_target_percent if candidate.use_gpu else 0,
            ),
            "status": status,
            "returncode": result.returncode,
            "ns_per_day": performance[0] if performance else None,
            "hour_per_ns": performance[1] if performance else None,
            "command": command,
            "hardware": candidate.hardware(),
            "environment": environment,
            "detail": detail,
        }
        results.append(item)
        _write_progress(project_root, {
            "status": "RUNNING", "current": index, "total": len(candidates),
            "label": candidate.label, "completed": index, "steps": benchmark_steps,
            "last_status": status, "last_ns_per_day": performance[0] if performance else None,
        })
        if performance:
            LOG.info("测速结果：%s = %.3f ns/day", candidate.label, performance[0])
        else:
            LOG.warning("测速组合未通过：%s；%s", candidate.label, detail[-400:])

    passed = sorted(
        (item for item in results if item["status"] == "PASS"),
        key=lambda item: float(item["ns_per_day"]), reverse=True,
    )
    if not passed:
        started = next(
            (
                item for item in results
                if item.get("status") == "TIMEOUT"
                and re.search(r"(?im)starting\s+mdrun|^\s*step\s+\d+", str(item.get("detail") or ""))
            ),
            None,
        )
        safe_fallback = bool(allow_fallback and started is not None)
        fallback_detail = (
            "短测速组合已成功启动 mdrun，但未在限时内输出 Performance；"
            f"自动流程采用已启动的“{started.get('label')}”参数继续正式 MD。"
            if safe_fallback else
            "全部候选均未得到可排名的 Performance 数据，且没有组合通过启动证据检查。"
        )
        payload = {
            "schema_version": 1, "benchmark_protocol_version": BENCHMARK_PROTOCOL_VERSION,
            "fingerprint": fingerprint, "steps": benchmark_steps,
            "tpr": str(tpr), "tpr_sha256": sha256_file(tpr), "gromacs": str(gmx),
            "status": "FALLBACK" if safe_fallback else "FAIL",
            "best": None, "ranked_candidates": [], "candidates": results,
            "fallback_hardware": dict(started["hardware"]) if safe_fallback else None,
            "fallback_candidate": started.get("identifier") if safe_fallback else None,
            "detail": fallback_detail,
        }
        _write_reports(project_root, payload)
        _write_progress(project_root, {
            "status": "FALLBACK" if safe_fallback else "FAIL",
            "current": len(candidates), "total": len(candidates),
            "completed": len(candidates), "steps": benchmark_steps,
            "detail": payload["detail"],
        })
        if safe_fallback:
            LOG.warning("%s", payload["detail"])
            return payload
        raise ValidationError(
            f"全部 GROMACS 性能测速组合均失败；请检查 {project_root / 'reports' / 'gromacs_benchmark.md'}"
        )
    ranked = passed + [item for item in results if item["status"] != "PASS"]
    try:
        production_ns = time_to_ps(
            config.get("simulation", {}).get("production_time_ns", 0), default_unit="ns",
        ) / 1000.0
    except (ConfigurationError, TypeError, ValueError):
        production_ns = 0.0
    if production_ns > 0:
        for item in passed:
            item["estimated_production_hours"] = production_ns * float(item["hour_per_ns"])
    throughput_probe = benchmark_replica_throughput(
        project_root, tpr, config, runner, gmx, passed[0],
        steps=benchmark_steps, timeout=timeout, run_root=run_root,
    )
    recommended_hardware = dict(
        throughput_probe.get("recommended_hardware") or passed[0]["hardware"]
    )
    recommended_hardware["production_parallel_jobs"] = (
        int(throughput_probe.get("parallel_jobs", 1))
        if throughput_probe.get("selected") else 1
    )
    recommended_hardware["benchmark_aggregate_ns_per_day"] = float(
        throughput_probe.get("aggregate_ns_per_day") or passed[0]["ns_per_day"]
    )
    payload = {
        "schema_version": 1,
        "benchmark_protocol_version": BENCHMARK_PROTOCOL_VERSION,
        "status": "PASS",
        "fingerprint": fingerprint,
        "steps": benchmark_steps,
        "tpr": str(tpr),
        "tpr_sha256": sha256_file(tpr),
        "gromacs": str(gmx),
        "best": passed[0],
        "throughput_probe": throughput_probe,
        "recommended_hardware": recommended_hardware,
        "selection_reason": throughput_probe.get("reason"),
        "ranked_candidates": ranked,
        "candidates": results,
    }
    json_path, markdown_path, csv_path = _write_reports(project_root, payload)
    payload["reports"] = {
        "json": str(json_path), "markdown": str(markdown_path), "csv": str(csv_path),
    }
    best = passed[0]
    LOG.info(
        "最快参数：%.3f ns/day；MPI=%s，OpenMP=%s，%s；完整排名：%s",
        best["ns_per_day"], best["mpi_ranks"], best["openmp_threads"],
        best["gpu_policy_label"], markdown_path,
    )
    _write_progress(project_root, {
        "status": "PASS", "current": len(candidates), "total": len(candidates),
        "completed": len(candidates), "steps": benchmark_steps,
        "best_ns_per_day": best["ns_per_day"], "best_label": best["label"],
        "aggregate_ns_per_day": recommended_hardware["benchmark_aggregate_ns_per_day"],
        "production_parallel_jobs": recommended_hardware["production_parallel_jobs"],
    })
    return payload


def apply_benchmark_hardware(
    config: Mapping[str, Any], result: Mapping[str, Any],
) -> dict[str, Any]:
    """Return a shallow config copy with the winning runtime knobs applied."""
    best = result.get("best")
    recommended = result.get("recommended_hardware")
    if not isinstance(best, Mapping) or not isinstance(best.get("hardware"), Mapping):
        raise ValidationError("性能测速结果没有可应用的最快参数")
    selected = recommended if isinstance(recommended, Mapping) else best["hardware"]
    updated = dict(config)
    hardware = dict(config.get("hardware", {}))
    # Production/resume CUDA Graphs is an explicit persisted user switch.
    # Benchmark candidates remain advisory and must never toggle that intent.
    explicit_cuda_graphs = bool(hardware.get("cuda_graphs", False))
    hardware.update(dict(selected))
    hardware["cuda_graphs"] = explicit_cuda_graphs
    hardware["benchmark_fingerprint"] = result.get("fingerprint")
    hardware["benchmark_ns_per_day"] = best.get("ns_per_day")
    hardware["benchmark_aggregate_ns_per_day"] = (
        result.get("throughput_probe", {}).get("aggregate_ns_per_day")
        if isinstance(result.get("throughput_probe"), Mapping)
        else best.get("ns_per_day")
    )
    updated["hardware"] = hardware
    return updated
