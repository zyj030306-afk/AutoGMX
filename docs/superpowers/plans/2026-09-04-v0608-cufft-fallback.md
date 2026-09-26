# AutoGMX v0.6.08 cuFFT Safe Fallback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make production GROMACS runs recover safely from the reported `cuFFT R2C execution failure (error code 6)` by resuming from a verified checkpoint with at most two conservative scheduling fallbacks.

**Architecture:** Put failure classification and immutable command rewriting in a new focused `workflow/mdrun_recovery.py` module. Keep process orchestration in `workflow/simulation.py`: initial parallel work may overlap, but failed cuFFT invocations are retried serially through the existing `CommandRunner` so command auditing and output validation remain intact. Add a specific diagnostics rule, then publish the behavior as v0.6.08.

**Tech Stack:** Python 3.14, `dataclasses`, `pathlib`, `re`, existing AutoGMX `CommandRunner`, pytest, Pyflakes 3.4.0, Git, GROMACS 2025.1 remote smoke validation.

## Global Constraints

- Version is exactly `0.6.08` in every release identity location.
- Automatic retry is limited to a failed `gmx mdrun` whose text identifies a cuFFT execution failure.
- Every retry requires a non-empty checkpoint for the invocation's `-deffnm` stem and uses `-cpi <stem>.cpt -append`.
- Retry level 1 sets `GMX_CUDA_GRAPH=0` while preserving task placement.
- Retry level 2 sets `GMX_CUDA_GRAPH=0` and uses `-nb gpu -pme cpu -bonded cpu -update cpu`.
- If CUDA Graphs were already disabled, skip the redundant level-1 retry and go directly to level 2.
- Never delete, truncate, rename, or overwrite existing trajectory, energy, log, coordinate, or checkpoint files.
- Never retry LINCS, NaN, topology, general CUDA, non-`mdrun`, or unclassified failures.
- Failed replicas retry serially; successful replicas are never rerun.
- Existing project configurations gain no new required field or dependency.

---

### Task 1: Pure cuFFT classification and fallback command planning

**Files:**
- Create: `workflow/mdrun_recovery.py`
- Create: `tests/test_mdrun_cufft_recovery_v0608.py`

**Interfaces:**
- Consumes: an original `Sequence[str]` command, `Path` working directory, explicit environment `Mapping[str, str]`, optional inherited environment `inherited_environment: Mapping[str, str] | None = None`, and exception text. The production caller passes `os.environ` as `inherited_environment`.
- Produces: `is_cufft_execution_failure(command: Sequence[str], message: str) -> bool` and `plan_cufft_fallbacks(command: Sequence[str], cwd: Path, environment: Mapping[str, str], inherited_environment: Mapping[str, str] | None = None) -> tuple[MdrunFallback, ...]`.
- Produces: immutable `MdrunFallback(level: int, label: str, command: tuple[str, ...], environment: tuple[tuple[str, str], ...], checkpoint: Path)`.

- [ ] **Step 1: Write classifier tests that fail before the module exists**

```python
@pytest.mark.parametrize("message", [
    "Fatal error:\\ncuFFT R2C execution failure (error code 6)",
    "CUFFT_EXEC_FAILED while executing R2C transform",
])
def test_exact_cufft_execution_failures_are_classified(message: str) -> None:
    assert is_cufft_execution_failure(["gmx", "mdrun", "-deffnm", "md"], message)

@pytest.mark.parametrize("command,message", [
    (["gmx", "grompp"], "cuFFT R2C execution failure (error code 6)"),
    (["gmx", "mdrun"], "LINCS warning"),
    (["gmx", "mdrun"], "Particle coordinate is nan"),
    (["gmx", "mdrun"], "CUDA error: invalid argument"),
])
def test_unrelated_failures_are_not_classified(command, message) -> None:
    assert not is_cufft_execution_failure(command, message)
```

- [ ] **Step 2: Run the focused tests and verify collection fails**

Run: `python -m pytest tests/test_mdrun_cufft_recovery_v0608.py -q`

Expected: FAIL because `workflow.mdrun_recovery` does not exist.

- [ ] **Step 3: Implement the strict classifier**

```python
_CUFFT_EXECUTION_FAILURE = re.compile(
    r"(?:cuFFT[^\\n]*(?:R2C\\s+execution\\s+failure|error\\s+code\\s*6)|"
    r"CUFFT_EXEC_FAILED[^\\n]*(?:R2C|execut))",
    re.IGNORECASE,
)

def is_cufft_execution_failure(command: Sequence[str], message: str) -> bool:
    return any(str(part).strip().lower() == "mdrun" for part in command) and bool(
        _CUFFT_EXECUTION_FAILURE.search(str(message or ""))
    )
```

- [ ] **Step 4: Add failing tests for checkpoint and both immutable plans**

```python
def _option(command: Sequence[str], flag: str) -> str | None:
    values = list(command)
    try:
        return values[values.index(flag) + 1]
    except (ValueError, IndexError):
        return None

def test_plans_require_nonempty_stem_checkpoint(tmp_path: Path) -> None:
    command = ["gmx", "mdrun", "-deffnm", "md", "-pme", "gpu"]
    assert plan_cufft_fallbacks(command, tmp_path, {"GMX_CUDA_GRAPH": "1"}) == ()
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")
    plans = plan_cufft_fallbacks(command, tmp_path, {"GMX_CUDA_GRAPH": "1"})
    assert [plan.level for plan in plans] == [1, 2]
    assert dict(plans[0].environment)["GMX_CUDA_GRAPH"] == "0"
    assert plans[0].command[-3:] == ("-cpi", "md.cpt", "-append")
    assert _option(plans[1].command, "-nb") == "gpu"
    assert _option(plans[1].command, "-pme") == "cpu"
    assert _option(plans[1].command, "-bonded") == "cpu"
    assert _option(plans[1].command, "-update") == "cpu"

def test_graphs_already_disabled_skips_level_one(tmp_path: Path) -> None:
    (tmp_path / "md.cpt").write_bytes(b"checkpoint")
    plans = plan_cufft_fallbacks(
        ["gmx", "mdrun", "-deffnm", "md"], tmp_path, {},
    )
    assert [plan.level for plan in plans] == [2]
```

- [ ] **Step 5: Implement non-mutating option replacement and fallback planning**

Implement helpers that find exactly one `-deffnm` value, resolve `<cwd>/<stem>.cpt`, reject a missing/empty checkpoint, remove existing `-cpi`/`-append`, append the verified continuation flags, and replace or append each level-2 placement option. Copy the environment and set `GMX_CUDA_GRAPH` to string `"0"`; do not modify the caller's command or mapping.

- [ ] **Step 6: Run the new pure-unit test file**

Run: `python -m pytest tests/test_mdrun_cufft_recovery_v0608.py -q`

Expected: classifier and command-planning tests PASS.

- [ ] **Step 7: Commit the pure recovery unit**

```bash
git add workflow/mdrun_recovery.py tests/test_mdrun_cufft_recovery_v0608.py
git commit -m "feat: plan safe cuFFT mdrun fallbacks"
```

---

### Task 2: Integrate bounded retry into production orchestration

**Files:**
- Modify: `workflow/simulation.py:310-355`
- Modify: `tests/test_mdrun_cufft_recovery_v0608.py`
- Modify: `tests/test_parallel_production_v0585.py`

**Interfaces:**
- Consumes: Task 1's `is_cufft_execution_failure()` and `plan_cufft_fallbacks()`.
- Produces: `_execute_mdrun_with_cufft_fallback(runner: CommandRunner, invocation: MdrunInvocation, initial_error: Exception | None = None) -> None`.
- Preserves: `_run_mdrun_batch(runner, invocations, parallel_jobs=...) -> None` public test contract.

- [ ] **Step 1: Add a scripted runner and failing bounded-retry tests**

```python
CUFFT_TEXT = "Fatal error:\ncuFFT R2C execution failure (error code 6)"

def invocation_with_checkpoint(tmp_path: Path, *, graphs: bool) -> MdrunInvocation:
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

    def run(self, command, *, cwd, env=None, required_inputs=(), expected_outputs=()):
        self.calls.append({"command": tuple(command), "cwd": Path(cwd), "env": dict(env or {})})
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome
        return CommandResult(tuple(command), 0, "Finished mdrun", "", Path(cwd))

def test_cufft_failure_disables_graphs_then_succeeds(tmp_path: Path) -> None:
    item = invocation_with_checkpoint(tmp_path, graphs=True)
    runner = ScriptedRunner([CommandExecutionError(CUFFT_TEXT), None])
    _run_mdrun_batch(runner, [item], parallel_jobs=1)
    assert len(runner.calls) == 2
    assert runner.calls[1]["env"]["GMX_CUDA_GRAPH"] == "0"

def test_two_cufft_failures_reach_cpu_pme_and_stop_after_success(tmp_path: Path) -> None:
    runner = ScriptedRunner([
        CommandExecutionError(CUFFT_TEXT),
        CommandExecutionError(CUFFT_TEXT),
        None,
    ])
    _run_mdrun_batch(runner, [invocation_with_checkpoint(tmp_path, graphs=True)], parallel_jobs=1)
    assert len(runner.calls) == 3
    assert _option(runner.calls[2]["command"], "-pme") == "cpu"
```

- [ ] **Step 2: Run the two integration tests and verify they fail**

Run: `python -m pytest tests/test_mdrun_cufft_recovery_v0608.py -k "disables_graphs or cpu_pme" -q`

Expected: FAIL because `_run_mdrun_batch` still propagates the first error.

- [ ] **Step 3: Implement one raw executor and one recovery executor**

Import `os` in `workflow/simulation.py` so the production recovery path can
pass the real parent-process environment into the pure fallback planner:

```python
import os

def _execute_mdrun(runner: CommandRunner, item: MdrunInvocation) -> None:
    runner.run(
        list(item.command), cwd=item.cwd,
        required_inputs=list(item.required_inputs),
        expected_outputs=list(item.expected_outputs),
        env=dict(item.environment),
    )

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
    if not is_cufft_execution_failure(item.command, str(error)):
        raise error
    plans = plan_cufft_fallbacks(
        item.command,
        item.cwd,
        dict(item.environment),
        inherited_environment=os.environ,
    )
    if not plans:
        raise CommandExecutionError(
            f"{error}\\nAutoGMX 未自动重试：{item.cwd} 中没有非空的安全续跑检查点。"
        ) from error
    for plan in plans:
        try:
            runner.run(
                list(plan.command), cwd=item.cwd,
                required_inputs=[*item.required_inputs, plan.checkpoint],
                expected_outputs=list(item.expected_outputs),
                env=dict(plan.environment),
            )
            return
        except Exception as caught:
            if not is_cufft_execution_failure(plan.command, str(caught)):
                raise
            error = caught
    raise CommandExecutionError(f"{error}\\nAutoGMX cuFFT 两级安全降级均失败。") from error
```

Use `LOG.warning` immediately before each fallback attempt with the level, label, working directory and checkpoint. Catch `Exception`, not `BaseException`, so interrupts are not swallowed.

- [ ] **Step 4: Add no-checkpoint, unrelated-error, max-three-call and byte-preservation tests**

The tests must create sentinel `.xtc/.edr/.log` bytes, run the failure path, assert identical bytes afterward, assert unrelated errors are the same object, and assert two fallback failures produce exactly three `runner.run` calls.

- [ ] **Step 5: Make parallel initial attempts settle, then retry only failed cuFFT replicas serially**

Replace future propagation-in-place with a result collection that records `(invocation, exception)` after all futures settle. Pass each failed item to `_execute_mdrun_with_cufft_fallback(..., initial_error=exception)` in submission order after the executor closes. Record the first final exception and raise it after eligible recoveries; never rerun successful items.

- [ ] **Step 6: Add a concurrency regression**

Extend `TrackingRunner` with a thread-safe per-directory call counter and fail only the first `replica_002` call:

```python
with self.lock:
    call_number = self.calls_by_dir.get(cwd.name, 0) + 1
    self.calls_by_dir[cwd.name] = call_number
if cwd.name == "replica_002" and call_number == 1:
    raise CommandExecutionError(CUFFT_TEXT)
```

In the test, record the active-count value for each call and assert both initial calls overlap, every call after the first two starts with only one active worker, `replica_001` has one call, and `replica_002` has two calls. This proves failed retries start only after the initial executor closes.

- [ ] **Step 7: Run orchestration and existing parallel tests**

Run: `python -m pytest tests/test_mdrun_cufft_recovery_v0608.py tests/test_parallel_production_v0585.py tests/test_checkpoint_interval_v0592.py tests/test_resource_control_v0517.py -q`

Expected: all selected tests PASS.

- [ ] **Step 8: Commit orchestration**

```bash
git add workflow/simulation.py tests/test_mdrun_cufft_recovery_v0608.py tests/test_parallel_production_v0585.py
git commit -m "fix: recover production mdrun from cuFFT failures"
```

---

### Task 3: Add precise user-facing diagnosis

**Files:**
- Modify: `workflow/diagnostics.py:15-160`
- Modify: `tests/test_diagnostics_and_discovery_v055.py`

**Interfaces:**
- Consumes: raw error report text through existing `diagnose()`.
- Produces: the existing `list[dict[str, str]]` format with a dedicated cuFFT cause and suggestion.

- [ ] **Step 1: Add a failing diagnosis regression using the exact remote message**

```python
def test_cufft_execution_failure_has_specific_recovery_diagnosis() -> None:
    message = """Command failed (exit 1): gmx mdrun
Fatal error:
cuFFT R2C execution failure (error code 6)
"""
    result = diagnose(message, include_fallback=False)
    assert result == [{
        "cause": "GPU PME 的 cuFFT 执行失败",
        "suggestion": (
            "从现有 .cpt 继续。AutoGMX 0.6.08 会先显式关闭 CUDA Graphs；"
            "同类错误持续时改用 GPU 非键计算与 CPU PME/更新。没有有效检查点时不会自动覆盖已有输出。"
        ),
    }]
```

- [ ] **Step 2: Run the focused diagnosis test and verify it fails**

Run: `python -m pytest tests/test_diagnostics_and_discovery_v055.py -k cufft -q`

Expected: FAIL because the report currently falls through to the generic diagnosis.

- [ ] **Step 3: Add the ordered rule before general CUDA/numerical rules**

Use the same strict expressions as the runtime classifier and the exact cause/suggestion asserted above. Do not classify an arbitrary `CUDA error` as cuFFT.

- [ ] **Step 4: Run the full diagnostics test file**

Run: `python -m pytest tests/test_diagnostics_and_discovery_v055.py -q`

Expected: all tests PASS.

- [ ] **Step 5: Commit diagnostics**

```bash
git add workflow/diagnostics.py tests/test_diagnostics_and_discovery_v055.py
git commit -m "fix: diagnose GPU PME cuFFT execution failures"
```

---

### Task 4: Synchronize v0.6.08 identity and release evidence

**Files:**
- Create: `tests/test_release_v0608.py`
- Create: `MODIFIED_FILES_V0608.md`
- Create: `PYTHON_TEST_REPORT_V0608.md`
- Modify: `version.py`
- Modify: `pyproject.toml`
- Modify: `app/__init__.py`
- Modify: `workflow/__init__.py`
- Modify: `packaging/installer.iss`
- Modify: `packaging/installer.nsi`
- Modify: `packaging/build_release_archives.py:98-100`

**Interfaces:**
- Consumes: the new test, spec, plan and release evidence paths.
- Produces: synchronized `0.6.08` identity and packaging inclusion.

- [ ] **Step 1: Copy the v0.6.07 release contract into a v0.6.08 test and update exact expectations**

Set all identity assertions to `0.6.08`. Require these paths:

```python
REQUIRED_V0608_PATHS = {
    "workflow/mdrun_recovery.py",
    "tests/test_mdrun_cufft_recovery_v0608.py",
    "tests/test_release_v0608.py",
    "docs/superpowers/specs/2026-09-03-v0608-cufft-fallback-design.md",
    "docs/superpowers/plans/2026-09-04-v0608-cufft-fallback.md",
    "MODIFIED_FILES_V0608.md",
    "PYTHON_TEST_REPORT_V0608.md",
}
```

- [ ] **Step 2: Run the release identity test and verify it fails on 0.6.07**

Run: `python -m pytest tests/test_release_v0608.py -q`

Expected: FAIL with actual version `0.6.07` and absent v0.6.08 evidence.

- [ ] **Step 3: Synchronize every version field and installer comment**

Replace `0.6.07` with `0.6.08` only in the six identity files and the two installer compile-example comments listed above. Do not rewrite historical v0.6.07 reports or tests.

- [ ] **Step 4: Add release records to source packaging**

Append the following immediately after the v0.6.07 records:

```python
# 0.6.08 bounded cuFFT production fallback and verified release evidence.
"MODIFIED_FILES_V0608.md", "PYTHON_TEST_REPORT_V0608.md",
```

- [ ] **Step 5: Write the modified-files record and initial test-report structure**

`MODIFIED_FILES_V0608.md` must enumerate the recovery module, orchestration, diagnostics, tests, release identities, approved spec and implementation plan. `PYTHON_TEST_REPORT_V0608.md` must identify Windows, Python 3.14, Pyflakes 3.4.0, the exact remote cuFFT signature, and reserve no fake pass counts; populate measured counts only after Task 5 completes.

- [ ] **Step 6: Run the release contract**

Run: `python -m pytest tests/test_release_v0608.py -q`

Expected: all v0.6.08 identity and packaging assertions PASS.

- [ ] **Step 7: Commit the release identity**

```bash
git add version.py pyproject.toml app/__init__.py workflow/__init__.py packaging/installer.iss packaging/installer.nsi packaging/build_release_archives.py tests/test_release_v0608.py MODIFIED_FILES_V0608.md PYTHON_TEST_REPORT_V0608.md docs/superpowers/plans/2026-09-04-v0608-cufft-fallback.md
git commit -m "chore: prepare AutoGMX 0.6.08 release"
```

---

### Task 5: Static analysis, full regression, clean archive and local verification

**Files:**
- Modify: `PYTHON_TEST_REPORT_V0608.md`
- Generated outside repository: `D:\gromacs\pyflakes-v0608-production.log`
- Generated outside repository: `D:\gromacs\pyflakes-v0608-tests.log`
- Generated outside repository: `D:\gromacs\pytest-v0608.log`
- Generated outside repository: `D:\gromacs\AutoGMX-Source-v0.6.08.zip`
- Generated outside repository: `D:\gromacs\AutoGMX-Source-v0.6.08.zip.sha256`

**Interfaces:**
- Consumes: the completed v0.6.08 source tree.
- Produces: auditable test logs, release evidence, source ZIP and SHA-256.

- [ ] **Step 1: Run focused regression gates**

Run:

```powershell
python -m pytest tests/test_mdrun_cufft_recovery_v0608.py tests/test_parallel_production_v0585.py tests/test_diagnostics_and_discovery_v055.py tests/test_release_v0608.py -q
```

Expected: all focused tests PASS.

- [ ] **Step 2: Run Pyflakes over production and test files**

Write complete output to the two `D:\gromacs\pyflakes-v0608-*.log` files. Independently filter for F821/`undefined name`; acceptance is exactly zero undefined-name diagnostics in both groups. Record the scanned file counts from the actual command.

- [ ] **Step 3: Run the complete pytest suite**

Run:

```powershell
$runId = [guid]::NewGuid().ToString('N')
python -m pytest -q --basetemp "D:\gromacs\pytest-v0608-full-$runId" 2>&1 |
    Tee-Object -FilePath 'D:\gromacs\pytest-v0608.log'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
```

Acceptance is exit code 0; report actual passed/skipped/warning/subtest counts without copying v0.6.07 numbers.

- [ ] **Step 4: Update and commit the measured report**

Replace the initial report structure with the exact focused-test, Pyflakes and full-suite results, including explained skips/warnings. Then run `git diff --check` and commit:

```bash
git add PYTHON_TEST_REPORT_V0608.md
git commit -m "docs: record AutoGMX 0.6.08 validation"
```

- [ ] **Step 5: Build the reviewed source archive**

Run:

```powershell
python packaging/build_release_archives.py --source-only
Copy-Item -LiteralPath 'dist\AutoGMX-Source-v0.6.08.zip' -Destination 'D:\gromacs\AutoGMX-Source-v0.6.08.zip'
Copy-Item -LiteralPath 'dist\AutoGMX-Source-v0.6.08.zip.sha256' -Destination 'D:\gromacs\AutoGMX-Source-v0.6.08.zip.sha256'
$expected = (Get-Content -LiteralPath 'D:\gromacs\AutoGMX-Source-v0.6.08.zip.sha256').Split()[0].ToLowerInvariant()
$actual = (Get-FileHash -Algorithm SHA256 -LiteralPath 'D:\gromacs\AutoGMX-Source-v0.6.08.zip').Hash.ToLowerInvariant()
if ($actual -ne $expected) { throw "v0.6.08 source ZIP checksum mismatch" }
```

- [ ] **Step 6: Verify a clean extraction**

Extract to a uniquely named directory under `D:\gromacs`, confirm top-level folder name `AutoGMX-Source-v0.6.08`, verify all release-contract paths, import `version.__version__`, and run the focused regression gates from the extracted copy.

- [ ] **Step 7: Audit release contents for private/runtime data**

Confirm the ZIP contains no PDB/XTC/TRR/EDR input or trajectory, pytest/Pyflakes logs, credentials/tokens, `.git`, or `runtime/install` logs. Keep the ZIP, checksum and three validation logs; remove only uniquely named Task 5 temporary test/extraction directories after verifying their resolved paths remain under `D:\gromacs`.

---

### Task 6: UU remote checkpoint recovery validation

**Files:**
- Transfer: `D:\gromacs\AutoGMX-Source-v0.6.08.zip`
- Transfer: `D:\gromacs\AutoGMX-Source-v0.6.08.zip.sha256`
- Remote destination: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.08`
- Remote project: `F:\gromacsWin\autogmx\1\AutoGMX-Source-v0.6.07\md_project`

**Interfaces:**
- Consumes: verified local archive and the user's existing failed project with its `09_md\md.cpt` if present.
- Produces: visible remote proof of version, checksum, specialized diagnosis and bounded checkpoint continuation.

- [ ] **Step 1: Transfer ZIP and checksum through the approved UU connection**

Copy both files to `F:\gromacsWin\autogmx\1`, without overwriting or deleting v0.6.07.

- [ ] **Step 2: Verify checksum and extract to the independent v0.6.08 directory**

Compare the remote SHA-256 with the local checksum text. Stop if they differ.

- [ ] **Step 3: Ask for action-time confirmation before launching newly transferred v0.6.08**

The next UI action runs newly acquired software, so obtain explicit confirmation immediately before launch.

- [ ] **Step 4: Confirm UI and environment identity**

Verify the title contains `AutoGMX GROMACS MD Studio · v0.6.08` and the selected executable is `F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe`, GROMACS 2025.1 CUDA.

- [ ] **Step 5: Open the existing project non-destructively and inspect recovery prerequisites**

Confirm whether `09_md\md.cpt` exists and is non-empty. If absent, verify v0.6.08 reports that automatic retry is refused and preserves the existing outputs; do not restart from zero.

- [ ] **Step 6: Validate bounded recovery when a checkpoint exists**

Continue the project. Verify `logs/commands.log` shows the original cuFFT failure followed by `GMX_CUDA_GRAPH=0` and `-cpi md.cpt -append`; if the same cuFFT failure recurs, verify the next and final attempt uses `-nb gpu -pme cpu -bonded cpu -update cpu`. Stop after enough startup output confirms the selected path; do not wait for the full 100 ns run.

- [ ] **Step 7: Verify no regression of the v0.6.07 structure fix**

Confirm the application does not raise `_runner` `NameError` and retains the existing repaired-structure audit behavior for duplicate `HO3` identifiers.

---

### Task 7: Publish a clean private GitHub repository

**Files:**
- Source: the checksum-verified clean v0.6.08 extraction from Task 5.
- Remote: user-owned private GitHub repository `AutoGMX`.

**Interfaces:**
- Consumes: clean verified source with no runtime/user data.
- Produces: private `main` branch and annotated `v0.6.08` tag.

- [ ] **Step 1: Initialize a fresh Git history from the clean extraction**

Add a `.gitignore` covering Python caches, build/dist outputs, runtime/install logs, MD trajectories/results, local environment files, credentials and archives. Run content and filename scans before the first commit.

- [ ] **Step 2: Create one clean release commit and annotated tag**

```bash
git init -b main
git add .
git commit -m "release: AutoGMX 0.6.08"
git tag -a v0.6.08 -m "AutoGMX 0.6.08"
```

- [ ] **Step 3: Prepare GitHub repository creation**

Open GitHub and populate the private repository name `AutoGMX` without adding README, license or `.gitignore`. If authentication, CAPTCHA or credential-manager input appears, hand control to the user.

- [ ] **Step 4: Obtain action-time confirmation before creating the private repository**

Creating the cloud repository changes external state. Confirm immediately before the final create action.

- [ ] **Step 5: Push main and v0.6.08**

Add the exact repository URL as `origin`, push `main`, then push the `v0.6.08` tag. Never print or store an access token in logs or project files.

- [ ] **Step 6: Verify the remote contents**

Read back `version.py`, `workflow/mdrun_recovery.py`, `workflow/simulation.py`, `tests/test_mdrun_cufft_recovery_v0608.py` and `PYTHON_TEST_REPORT_V0608.md`; verify repository visibility is private and both `main` and `v0.6.08` exist.

---

## Plan self-review

- Spec coverage: strict recognition, checkpoint gate, two fallback levels, explicit graph disable, CPU PME/update, bounded retries, parallel serialization, preservation, diagnostics, testing, versioning, archive, remote validation and GitHub publication are each assigned to a task.
- Placeholder scan: no TBD/TODO or unspecified implementation branch remains. Test-report counts are explicitly required to come from Task 5 rather than being fabricated.
- Type consistency: Task 2 consumes the exact `MdrunFallback`, `is_cufft_execution_failure()` and `plan_cufft_fallbacks()` interfaces produced in Task 1; all commands remain tuples in immutable plans and are converted to lists only at `CommandRunner.run`.
