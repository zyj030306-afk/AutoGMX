# GPU Throughput Autotuning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Improve NVIDIA GPU use by benchmarking explicit task placement and bounded CPU thread counts, then optionally run independent production replicas concurrently only when measured aggregate ns/day is faster.

**Architecture:** Keep the production TPR and scientific MDP unchanged. Extend the existing real-system benchmark with explicit PP/PME/bonded/update assignments, optional CUDA Graphs, and a two-process throughput probe; persist a reviewed runtime recommendation. Change only the independent production-MD scheduler to execute up to two replicas concurrently, while all preparation, equilibration, checkpoint validation, QC, and analysis remain scientifically identical and resumable.

**Tech Stack:** Python 3.10+, GROMACS 2020+ (`gmx mdrun`), PySide6, YAML/JSON reports, pytest.

## Global Constraints

- Do not modify force fields, topology, coordinates, timestep, thermostat/barostat, trajectory interval, energy interval, or production duration.
- Do not overwrite existing `.cpt`, trajectory, log, checkpoint-marker, or report files.
- Existing production `.cpt` continues to skip autotuning and preserves its recorded runtime parameters.
- Never score candidates by GPU percentage or VRAM usage; rank single runs by ns/day and concurrent runs by summed ns/day.
- Concurrent production is allowed only for independent replicas, only after every required NPT output exists, and at most two jobs by default.
- CUDA Graphs remains an opt-in experimental benchmark candidate and is applied only when that candidate completes successfully.
- The repository has no Git metadata; replace commit steps with named pytest/static-analysis gates and a release manifest.

---

### Task 1: Explicit GPU task-placement candidates

**Files:**
- Modify: `workflow/resource_control.py`
- Modify: `workflow/benchmark.py`
- Modify: `workflow/simulation.py`
- Test: `tests/test_gromacs_benchmark_v0523.py`
- Test: `tests/test_resource_control_v0517.py`

**Interfaces:**
- Produces: `gpu_task_flags(target_percent, *, dynamics, assignment=None) -> list[str]`.
- Produces: `mdrun_environment(hardware, *, dynamics) -> dict[str, str]`.
- Extends: `BenchmarkCandidate.task_assignment` and `BenchmarkCandidate.cuda_graphs`.

- [ ] **Step 1: Write failing tests for an explicit assignment**

```python
assignment = {"nb": "gpu", "pme": "gpu", "bonded": "cpu", "update": "gpu"}
assert gpu_task_flags(100, dynamics=True, assignment=assignment) == [
    "-nb", "gpu", "-pme", "gpu", "-bonded", "cpu", "-update", "gpu",
]
```

- [ ] **Step 2: Run the focused tests and confirm the new keyword is rejected**

Run: `python -m pytest tests/test_resource_control_v0517.py tests/test_gromacs_benchmark_v0523.py -q`

- [ ] **Step 3: Implement validated overrides and runtime environment**

```python
def mdrun_environment(hardware: Mapping[str, Any], *, dynamics: bool) -> dict[str, str]:
    return {"GMX_CUDA_GRAPH": "1"} if dynamics and hardware.get("cuda_graphs") else {}
```

Reject unknown tasks/values in configuration validation; energy minimization continues to request only supported nonbonded GPU work.

- [ ] **Step 4: Generate a bounded candidate matrix**

Use thread counts derived from the user cap (full, three-quarters, half, minimum four), deduplicate them, and cap quick mode. Include GPU-resident, bonded-on-CPU, update-on-CPU, CPU-PME, and one CPU reference; do not exceed the selected CPU thread cap.

- [ ] **Step 5: Verify commands preserve TPR physics**

Run: `python -m pytest tests/test_resource_control_v0517.py tests/test_gromacs_benchmark_v0523.py -q`

### Task 2: Aggregate-throughput probe

**Files:**
- Modify: `workflow/benchmark.py`
- Modify: `workflow/runner.py`
- Test: `tests/test_gromacs_benchmark_v0523.py`

**Interfaces:**
- Produces: `benchmark_replica_throughput(...) -> dict[str, Any]`.
- Produces in benchmark JSON: `throughput_probe`, `recommended_hardware`, and `selection_reason`.

- [ ] **Step 1: Write a fake-runner test where two concurrent jobs win**

```python
assert result["throughput_probe"]["parallel_jobs"] == 2
assert result["recommended_hardware"]["production_parallel_jobs"] == 2
assert result["throughput_probe"]["aggregate_ns_per_day"] > result["best"]["ns_per_day"]
```

- [ ] **Step 2: Add a thread-safe command-record writer**

Protect each JSONL command-log append with a runner lock so two completed child processes cannot interleave records. Keep one command checkpoint per exact command/cwd/output identity.

- [ ] **Step 3: Run two isolated copies of the winning TPR**

Use two benchmark directories, one GPU ID, half of the total CPU-thread cap per process, and `ThreadPoolExecutor(max_workers=2)`. Require both runs to finish and emit Performance; otherwise recommend one job.

- [ ] **Step 4: Apply a conservative selection threshold**

Select two jobs only when summed ns/day is at least 5% greater than the best single-job ns/day. Record individual speeds, aggregate speed, thread allocation, exact commands, environment, and failure details.

- [ ] **Step 5: Verify cache fingerprint and reports**

Increment `BENCHMARK_PROTOCOL_VERSION`; include goal, concurrency cap, task assignments, and CUDA Graphs in the fingerprint and Markdown/CSV/JSON reports.

### Task 3: Safe concurrent production replicas

**Files:**
- Modify: `workflow/simulation.py`
- Modify: `workflow/runner.py`
- Test: `tests/test_parallel_production_v0585.py`

**Interfaces:**
- Consumes: `hardware.production_parallel_jobs` and per-job `openmp_threads`.
- Produces: independent per-replica mdrun outputs and unchanged checkpoint markers.

- [ ] **Step 1: Write tests for stage-major prerequisites**

Assert all selected replicas have passed NPT before any concurrent production command starts, and that a one-replica project remains sequential.

- [ ] **Step 2: Prepare all production TPRs before launching a batch**

Refactor the existing stage body into preparation, mdrun, and finalization helpers. Preparation retains existing recovery checks, equilibrium gate, runtime MDP protection, grompp checkpoint adoption, and `.cpt` continuation logic.

- [ ] **Step 3: Execute bounded batches**

Run at most `min(production_parallel_jobs, replicas, 2)` mdrun commands concurrently. Each uses a different replica directory and deffnm; all use the selected GPU and per-job CPU threads. A stop request is observed by every runner and each mdrun receives an interrupt so it can write `.cpt`.

- [ ] **Step 4: Finalize sequentially and preserve scientific checks**

After each batch finishes, run energy extraction, stage inspection, checkpoint completion, workflow status update, and report generation per replica. If one command fails, retain successful/partial outputs and raise without deleting either replica.

- [ ] **Step 5: Verify resume behavior**

Test mixed batches containing one complete replica, one `.cpt` continuation, and one new replica. Completed work must be skipped; continuation must use `-cpi/-append`; no untracked file is overwritten.

### Task 4: GUI, validation, reports, and release

**Files:**
- Modify: `app/gui/main_window.py`
- Modify: `workflow/config.py`
- Modify: `configs/default.yaml`
- Modify: `workflow/md_planning.py`
- Modify: `README.md`, `USER_GUIDE.md`, `MD_WORKFLOW_GUIDE.md`
- Test: `tests/test_gpu_autotuning_v0585.py`

**Interfaces:**
- Adds: `hardware.benchmark_goal` (`single` or `throughput`).
- Adds: `hardware.max_parallel_replicas` (1 or 2).
- Adds: `hardware.benchmark_cuda_graphs` (boolean).

- [ ] **Step 1: Add GUI controls with safe defaults**

New projects with multiple replicas default to total-throughput autotuning with maximum concurrency two. One-replica projects behave as single-trajectory mode. CUDA Graphs is off by default and labeled experimental.

- [ ] **Step 2: Persist and validate configuration**

Reject unknown goals, concurrency outside 1–2, CUDA Graphs without GPU, and concurrent mode with fewer than two replicas by normalizing to one job rather than changing the scientific replica count.

- [ ] **Step 3: Display the selected objective and result**

Show single-job ns/day, aggregate ns/day, per-job CPU threads, selected concurrent jobs, exact GPU task mapping, and CUDA Graphs state. Explain that VRAM occupancy is not a score.

- [ ] **Step 4: Run all verification gates**

Run focused tests, full pytest, pyflakes, compileall, PowerShell AST parsing, UTF-8/config checks, then build and reopen the source ZIP to verify manifest hashes, CRC, duplicate names, and path traversal.

- [ ] **Step 5: Publish one archive and one checksum**

Update version metadata and release notes, then create exactly `AutoGMX-Source-v0.5.85.zip` and `AutoGMX-Source-v0.5.85.zip.sha256` in the release directory.

## Self-Review

- Spec coverage: explicit GPU placement, CPU thread alternatives, PME CPU/GPU, bonded CPU/GPU, compatible update GPU, optional CUDA Graphs, and single-vs-two-replica throughput are each assigned to a task.
- Safety coverage: TPR physics is immutable; existing checkpoint skip and GROMACS append validation remain mandatory; concurrency is bounded and independent-replica-only.
- Placeholder scan: no TBD/TODO/deferred implementation text remains.
- Type consistency: benchmark produces `recommended_hardware`; simulation and GUI consume the same mapping and `production_parallel_jobs` key.
