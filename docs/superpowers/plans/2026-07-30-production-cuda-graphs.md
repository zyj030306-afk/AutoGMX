# Production CUDA Graphs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persist an explicit production/resume CUDA Graphs switch and apply it independently of benchmark selection when the runtime is a safe single-rank, single-GPU, fully GPU-offloaded dynamics run.

**Architecture:** The GUI owns two separate booleans: `benchmark_cuda_graphs` for the existing trial candidate and `cuda_graphs` for production/resume intent. `workflow.resource_control.cuda_graphs_decision()` is the single runtime safety gate; `mdrun_environment()` and simulation logging consume its decision. Benchmark recommendations may change task placement and threads but must preserve the user's persisted production switch.

**Tech Stack:** Python 3.10+, PySide6, GROMACS 2023+ CUDA runtime environment, pytest.

## Global Constraints

- Keep the existing benchmark CUDA Graphs candidate and ranking behavior.
- The explicit persisted production switch wins over benchmark `cuda_graphs` values.
- Set `GMX_CUDA_GRAPH=1` only for dynamics, `use_gpu=True`, gpu-priority/all four GPU tasks, one MPI rank, and one selected GPU.
- Energy minimization never receives CUDA Graphs.
- An unsafe request is omitted with a visible reason; it does not fail or alter the MD physics.
- CUDA Graphs changes runtime kernel launch/synchronization scheduling only and must not change force-field, integration, trajectory, checkpoint, or numerical-result semantics.
- The repository has no Git metadata, so each task ends with pytest/static verification rather than a commit.

---

### Task 1: Runtime decision and benchmark precedence

**Files:**
- Modify: `workflow/resource_control.py`
- Modify: `workflow/simulation.py`
- Modify: `workflow/benchmark.py`
- Test: `tests/test_resource_control_v0517.py`
- Test: `tests/test_gromacs_benchmark_v0523.py`

**Interfaces:**
- Produces: `cuda_graphs_decision(hardware, *, dynamics) -> tuple[bool, str]`.
- Preserves: `mdrun_environment(hardware, *, dynamics) -> dict[str, str]`.

- [ ] **Step 1: Add failing safety-gate tests**

```python
full = {"use_gpu": True, "cuda_graphs": True, "gpu_target_percent": 100,
        "mpi_ranks": 1, "gpu_id": 0}
assert mdrun_environment(full, dynamics=True) == {"GMX_CUDA_GRAPH": "1"}
assert mdrun_environment({**full, "mpi_ranks": 2}, dynamics=True) == {}
assert mdrun_environment({**full, "gpu_target_percent": 60}, dynamics=True) == {}
```

- [ ] **Step 2: Implement one auditable decision function**

Check dynamics, explicit switch, GPU mode, `gpu_offload_policy(...) == "gpu-priority"`, explicit/derived all-GPU assignment, `mpi_ranks == 1`, and a scalar `gpu_id`. Return a Chinese explanation for enabled and every fallback.

- [ ] **Step 3: Log runtime application/fallback**

`workflow.simulation._mdrun_environment()` logs one line whenever production/resume explicitly requests CUDA Graphs, including why the environment was applied or omitted.

- [ ] **Step 4: Preserve explicit switch across benchmark application**

```python
explicit = bool(config.get("hardware", {}).get("cuda_graphs", False))
hardware.update(recommended)
hardware["cuda_graphs"] = explicit
```

- [ ] **Step 5: Run focused tests**

Run: `python -m pytest tests/test_resource_control_v0517.py tests/test_gromacs_benchmark_v0523.py -q`

### Task 2: Independent GUI production switch and persistence

**Files:**
- Modify: `app/gui/main_window.py`
- Test: `tests/test_gui_safe_defaults_v0546.py`
- Test: `tests/test_gpu_autotuning_v0585.py`

**Interfaces:**
- Produces persisted `hardware.cuda_graphs: bool`.
- Keeps persisted `hardware.benchmark_cuda_graphs: bool` independent.

- [ ] **Step 1: Add failing GUI source/default tests**

Verify CUDA detection defaults both benchmark and production checkboxes on; non-CUDA defaults both off and disabled. Verify the saved production field reads `self.production_cuda_graphs.isChecked()` rather than a literal `False`.

- [ ] **Step 2: Add the production/resume checkbox**

Label it `正式/续跑启用 CUDA Graphs（实验性）`; explain that it reduces kernel launch/synchronization overhead, often helps small latency-bound systems, is numerically equivalent, requires GROMACS 2023+, and falls back for unsupported features.

- [ ] **Step 3: Persist independent values**

Save benchmark intent from `self.benchmark_cuda_graphs` and production intent from `self.production_cuda_graphs`. GPU-off disables and clears production intent; CUDA detection defaults it on.

- [ ] **Step 4: Show the runtime safety rule**

Add a GUI/project-log line stating whether production CUDA Graphs was requested and that only gpu-priority, one-rank, one-GPU dynamics receives the environment variable.

- [ ] **Step 5: Run GUI tests**

Run: `python -m pytest tests/test_gui_safe_defaults_v0546.py tests/test_gpu_autotuning_v0585.py -q`

### Task 3: Resume regression, documentation, and verification

**Files:**
- Modify: `tests/test_resource_control_v0517.py`
- Modify: `MODIFICATION_NOTES.md`
- Modify: release version/checklist files

**Interfaces:**
- Verifies saved `hardware.cuda_graphs=True` reaches `_mdrun_environment(config, "md")` with a `.cpt` command that uses `-cpi/-append`.

- [ ] **Step 1: Add persisted-resume regression**

Build a config containing the explicit switch, all-GPU policy, one rank/GPU and supported checkpoint flags; assert `_mdrun_environment(...) == {"GMX_CUDA_GRAPH": "1"}` and `_mdrun_command(...)` contains `-cpi` plus `-append`.

- [ ] **Step 2: Record numerical equivalence and fallback**

Update `MODIFICATION_NOTES.md` with the scheduler-only scope and the exact gate conditions.

- [ ] **Step 3: Run verification**

Run related pytest, whole-tree `py_compile`/compileall, pyflakes, and the established Qt-isolated full test shards.

- [ ] **Step 4: Build and verify release**

Build the source ZIP, reopen it, validate manifest hashes/CRC/duplicate entries/path traversal, and publish one ZIP plus one SHA256 file.

## Self-Review

- All six user requirements map to a task: GUI/persistence in Task 2; resume, safety gate, logging and precedence in Tasks 1 and 3; benchmark coexistence in Task 1; comments and numerical scope in Task 3.
- No placeholder or deferred implementation text remains.
- The names `cuda_graphs_decision`, `mdrun_environment`, `production_cuda_graphs`, and `hardware.cuda_graphs` are consistent across tasks.
