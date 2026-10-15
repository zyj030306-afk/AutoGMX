# Bounded-drain Test Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 加固一个测试模块的时序前提，分别证明真实有限进程生命周期、容量先到、期限先到且迟到输出不可改变返回结果。

**Architecture:** 保持真实 `_CommandOutput` reader、队列、discard、result 和 runner drain 原样。真实子进程用例接受实际先到的有效边界，受控容量用例先观测真实容量事件，受控迟到用例只控制测试时钟与数据释放；相邻回归和独立审查绑定精确提交。

**Tech Stack:** Python / pytest / threading / queue；Windows PowerShell stock `D:/autogmx/scripts/Run-AutoGMXTests.ps1`；Git。

**Spec:** [已确认设计](2026-10-15-bounded-drain-test-hardening-design.md)，原设计提交 `a1af1206380c3edea0366ec24d0312e70586a1f4`，用户书面确认“确定”。

## Global Constraints

- 唯一可修改的测试源是 `tests/test_runner_bounded_drain_v0635.py`。不修改 `workflow/runner.py` 或其他生产文件。
- 生产默认 drain 期限仍为 0.5 秒，退出后每流默认保留量仍为 1 MiB；局部容量测试继续使用每流 4096 字节。
- 保留正常退出真实 code 0、超时 code 124、停止所有权、回调错误优先级、`COMMAND_OUTPUT_INCOMPLETE`、输出不完整禁止发布命令成功 checkpoint 等现有契约。
- 不改变科学算法、角色/hash/status 门禁或正常运行期间的完整输出，不改变版本、不打包、不推送。
- 测试源码、Git 和受控文档仍在 C: 当前仓库；所有生成物、诊断、缓存、字节码、TEMP/TMP、JUnit 和报告都放在 `D:/autogmx`，使用 stock wrapper 和唯一 RunName。
- 不修改保护/权限，不关闭或配置其他应用，不删除旧失败记录、`None/` 或无关草稿，不遍历重解析点。
- 历史 PermissionError 原因未确认，之前整合 gate 和独立的 exit124 调度敏感失败仍保留。此次测试加固通过不能替代整个 Task 5 验收，也不授权新抓取或反复重跑整套测试。
- 不调整本次范围外的 `.7s` inherited-parent timeout 测试；不全局屏蔽 warnings、扩大生产期限、skip/retry 失败用例或修改既有 RED 文件。
- 完成措辞仅为“bounded-drain 测试时序加固已验证”；真实 UU/GROMACS/MD/Linux/HPC、整个仓库 suite 和安全验证均未包含。

## File structure and execution

Maintained checkout: `C:/Users/name is zyj/Desktop/school/postgraduate/Royal Jelly acid/codex/.autogmx-v0611-source-133104`，branch `autogmx-v0623-analysis-v12`。继续使用这个既有非 main 分支，不创建额外源码副本。

| File | Responsibility |
| --- | --- |
| `tests/test_runner_bounded_drain_v0635.py` | Task 1 的全部测试变更；三个边界同一模块，一次独立审查 |
| `docs/updates/v0.6.34.md` | Task 2 追加日期化、证据分类的验证说明，不改写旧批次 |
| 本设计/计划 | 维护授权和任务状态，不作为已验证结果 |
| `D:/autogmx/tmp/sdd/2026-10-15-bounded-drain-test-hardening` | 本计划自己的 ledger、brief、report、review package；不与旧计划的过程目录混用 |
| `D:/autogmx/reports` | 日期化最终验证报告，包含失败/skip/局限和原节点映射 |

Tasks 1–4 of the 2026-10-12 parent repair plan remain accepted. Do not redo them. This supplement has two sequential reviewable tasks. Task 1 的完整模块验证不是整个仓库 suite；Task 2 只跑六个明确模块一次。没有新的生产 TDD 循环：已有原 RED 与独立诊断是基线，不制造失败或重跑不稳定用例追求 RED。

Baseline source SHA256: `workflow/runner.py` = `593285C94CFB3B36BFA6469C3504D4AFEE6D027D7CDA1668BC7464DE25A2209D`；原测试 = `57DD6A351D20B886811B2FBC0219DCAC1A62E632340CBF3249621AA928095BD7`。

---

### Task 1: Harden the three boundary tests

**Files:**
- Modify/Test: `tests/test_runner_bounded_drain_v0635.py`，现有容量用例、真实 flood 用例；新增私有清理 helper 和迟到数据用例。
- Read: `workflow/runner.py:155` (`_CommandOutput`)、`workflow/runner.py:1256` (`_bounded_output_drain`)；不要修改。
- Read evidence: `D:/autogmx/tmp/sdd/2026-10-12-self-review-boundary-repairs/procmon-diagnostic-independent-review-20261015-01.md`。

**Interfaces:**
- Consumes: `_CommandOutput(process, stdin, on_output, limit)`；`.post_exit` / `.discard_event` / `.readers` / `.messages` / `.collected` / `.callback`；`CommandRunner._bounded_output_drain(output, workers, deadline)` 返回 `(stdout, stderr, complete, reason)`。
- Produces: 新真实节点 `test_finite_descendant_flood_after_exit_is_bounded[False/True]`；保留容量节点 `test_post_exit_capacity_discards_backpressure_with_bounded_queue[ascii/invalid-utf8]`；新增 `test_late_post_exit_data_cannot_change_deadline_result`；原时钟、安全停止、正常输出和 checkpoint 用例不变。

- [x] **Step 1: Record the saved RED and inspect the exact baseline**

读取上述独立诊断和原 `D:/autogmx/tests/repair-boundary-procmon-targeted-20261015-01/{results.xml,console.log,run.json}`，报告原失败为容量唯一预期不成立，不归因为生产回归或文件锁。记录旧 `test_finite_descendant_flood_after_exit_hits_retention_limit[False/True]` 到新节点的映射。确认 Git base 和生产 hash。不要重跑原 RED。

- [x] **Step 2: Add bounded cleanup and synchronize strict capacity**

以下结构使用真实读线程、真实队列、既有 reason/event；不得手动设置 reason 或 closed。基础 helper 供两个受控测试共用：

```python
def _release_and_join_output_readers(output, release, monotonic):
    output.discard()
    release.set()
    deadline = monotonic() + 3
    for reader in output.readers:
        reader.join(timeout=max(0.0, deadline - monotonic()))
    assert all(not reader.is_alive() for reader in output.readers)
```

容量 Pipe 仍先提供 prior，再提供 512 个 chunk；在等待数据释放前设置 `waiting` event。所有 wait 最多 3 秒；事件超时失败，不 skip。准备与核心顺序：

```python
# Add self.waiting = threading.Event() in each existing Pipe.__init__.
# Immediately before release.wait(3), call self.waiting.set().
output = _CommandOutput(process, None, None, 4096)
try:
    for pipe in (process.stdout, process.stderr):
        assert pipe.waiting.wait(3)
    output.take(0)
    assert output.collected["stdout"] == ["early\n"]
    output.post_exit.set()
    release.set()
    assert output.discard_event.wait(3)
    assert output.incomplete_reason == "output_retention_limit"
    stdout, stderr, complete, reason = runner._bounded_output_drain(
        output, output.readers, time.monotonic() + .5)
    assert stdout.startswith("early\n")
    assert len(stdout.removeprefix("early\n").encode("utf-8")) <= 4096
    assert len(stderr.encode("utf-8")) <= 4096
    assert not complete and reason == "output_retention_limit"
    assert output.messages.maxsize == 128 and output.messages.empty()
    assert output.collected == {"stdout": [], "stderr": []}
    assert output.callback is None
finally:
    _release_and_join_output_readers(output, release, time.monotonic)
assert all(pipe.closed.is_set() and pipe.remaining == 0
           for pipe in (process.stdout, process.stderr))
```

保留 ASCII/invalid-UTF8 参数。设施等待独立于 runner 的 0.5 秒 deadline。finally 不能在第一个 thread 的断言失败后跳过其余 join。

- [x] **Step 3: Add controlled late-data/deadline coverage**

一个函数局部 Pipe 有 `prior`、`late`、`waiting`、`closed` 和 `late_reads`。`read1` 返回 prior 后，先设置 waiting 并等待 release（最多 3 秒）；release 后返回一次 8192 字节 late 并累计 `late_reads`，之后返回 EOF；close 设置 closed。两条 Pipe 为 stdout prior `b"early\n"` / late `b"x" * 8192`、stderr prior 空 / late `b"y" * 8192`。在 monkeypatch 时钟前确认两个 waiting event，再用真实 `output.take(0)` 消费早期输出。

```python
runner = CommandRunner(tmp_path / "logs")
release = threading.Event()
callbacks = []

class Pipe:
    def __init__(self, prior, late):
        self.prior, self.late = prior, late
        self.waiting = threading.Event()
        self.closed = threading.Event()
        self.late_reads = 0

    def read1(self, size):
        if self.prior:
            prior, self.prior = self.prior, b""
            return prior
        self.waiting.set()
        assert release.wait(3)
        if self.late:
            late, self.late = self.late, b""
            self.late_reads += 1
            return late
        return b""

    def close(self):
        self.closed.set()

process = SimpleNamespace(stdout=Pipe(b"early\n", b"x" * 8192),
                          stderr=Pipe(b"", b"y" * 8192))
output = _CommandOutput(process, None,
                        lambda name, text: callbacks.append((name, text)), 4096)
```

下面只替换队列的等待设施；其原 get 和真实 `_CommandOutput.take`、drain、result 仍运行。Join wrapper 同样记录 runner 的请求并执行实际 thread.join，不伪造终态：

```python
real_monotonic = time.monotonic
clock = [10.0]
deadline = 10.5
waits = []
original_get = output.messages.get

def timed_get(block=True, timeout=None):
    assert timeout is not None and timeout >= 0
    try:
        return original_get(block=block, timeout=0)
    finally:
        clock[0] += timeout

class BudgetedWorker:
    def __init__(self, reader):
        self.reader = reader

    def join(self, timeout):
        waits.append(timeout)
        assert timeout >= 0 and clock[0] + timeout <= deadline
        self.reader.join(timeout=timeout)
        clock[0] += timeout

    def is_alive(self):
        return self.reader.is_alive()

try:
    for pipe in (process.stdout, process.stderr):
        assert pipe.waiting.wait(3)
    output.take(0)
    assert output.collected["stdout"] == ["early\n"]
    output.post_exit.set()
    with monkeypatch.context() as patch:
        patch.setattr("workflow.runner.time.monotonic", lambda: clock[0])
        patch.setattr(output.messages, "get", timed_get)
        result = runner._bounded_output_drain(output,
            [BudgetedWorker(reader) for reader in output.readers], deadline)
        assert clock[0] == pytest.approx(deadline)
        assert clock[0] <= deadline
        assert waits == [0.0, 0.0]
    assert result == ("early\n", "", False, "pipe_eof_timeout")
    assert all(pipe.late_reads == 0 and not pipe.closed.is_set()
               for pipe in (process.stdout, process.stderr))
    assert output.discard_event.is_set() and output.messages.empty()
    assert output.collected == {"stdout": [], "stderr": []}
    assert output.callback is None
    returned = result
    returned_callbacks = tuple(callbacks)
    assert returned_callbacks == (("stdout", "early\n"),)
    release.set()  # Only now can late bytes and EOF arrive.
    _release_and_join_output_readers(output, release, real_monotonic)
    assert result == returned == ("early\n", "", False, "pipe_eof_timeout")
    assert output.incomplete_reason == "pipe_eof_timeout"
    assert output.messages.empty()
    assert output.collected == {"stdout": [], "stderr": []}
    assert output.callback is None
    assert tuple(callbacks) == returned_callbacks
    assert all(pipe.late_reads == 1 and pipe.closed.is_set()
               for pipe in (process.stdout, process.stderr))
finally:
    _release_and_join_output_readers(output, release, real_monotonic)
```

用非空 callback 并记录调用内容，证明只有早期 stdout 触发、返回后无新 callback 调用；在释放前保存不可变调用快照，清理后比较。Fake clock 不影响 finally 的真实设施 deadline。现有 shared-join 用例负责非零预算被第一 join 消耗后的剩余为零；本用例证明 output wait 耗尽该预算。

- [x] **Step 4: Rename and strengthen the real finite flood lifecycle test**

保留两个 streaming 参数和有限自然完成/PID 清理 finally；不要更换真实进程为 Mock。改名后设 `CommandRunner(..., resume=True)`，父进程在打印早期输出前写有效 `result.dat`，run 传 `expected_outputs=[tmp_path / "result.dat"]`，让 checkpoint 不产生的断言有实际候选输出。真实 child 的两个 `os.write` 是请求量，不宣称已发出/读入总字节。

```python
elapsed = time.monotonic() - started
(tmp_path / "timing.json").write_text(json.dumps({
    "streaming": streaming, "elapsed": elapsed,
    "returncode": result.returncode, "output_complete": result.output_complete,
    "reason": result.output_incomplete_reason,
}), encoding="utf-8")  # Before every acceptance assertion.
assert result.returncode == 0 and result.stdout.startswith("early\n")
assert result.output_incomplete_reason in {
    "output_retention_limit", "pipe_eof_timeout"}
assert not result.output_complete
assert len(result.stdout.removeprefix("early\n").encode("utf-8")) <= 4096
assert len(result.stderr.encode("utf-8")) <= 4096
assert elapsed < 2
record = json.loads(runner.command_log.read_text(encoding="utf-8").splitlines()[-1])
assert record["returncode"] == 0 and not record["timed_out"]
assert record["output_complete"] is False
assert record["output_incomplete_reason"] == result.output_incomplete_reason
assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
assert (tmp_path / "result.dat").read_text() == "ok"
assert not list(runner.command_checkpoints.glob("*.json"))
```

- [x] **Step 5: Run the modified module once and self-review**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' `
  -RunName 'bounded-drain-hardening-module-20261015-01' `
  -TestArguments @('tests/test_runner_bounded_drain_v0635.py', '-q')
```

Expected: module cases pass, existing platform skips disclosed if any, no new warning suppression. Verify JUnit/console/run.json rather than assuming completion. If failure is code/test logic, fix minimally and run only affected nodes in a new unique batch; retain every failed batch. A recurrence of the unchanged timeout/access failure is recorded and classified, not waived/retried blindly. Hash runner, check `git diff --check`, inspect all finally cleanup and unrelated preserved untracked items.

- [x] **Step 6: Commit and report for independent task review**

```powershell
git add -- tests/test_runner_bounded_drain_v0635.py
git commit -m 'test: separate bounded-drain lifecycle and deterministic boundaries'
```

Report `D:/autogmx/tmp/sdd/2026-10-15-bounded-drain-test-hardening/task-1-report.md`: base/head, node mapping, saved RED attribution (not a new failing run), all new runs and raw paths/counts/time/warnings/skips, unchanged runner hash, cleanup, diff scope and concerns. Controller independently reviews spec compliance + quality before Task 2.

### Task 2: Validate adjacent contracts and record truthful closure

**Files:**
- Modify: `docs/updates/v0.6.34.md`，追加本次日期化说明。
- Update task checkboxes: 本计划；不改任务要求。
- Create generated: `D:/autogmx/reports/AutoGMX-v0.6.34-bounded-drain-test-hardening-20261015-01.md`。
- Test/read only: 六个下列模块及 Task 1 已接受提交和报告。

**Interfaces:**
- Consumes: Task 1 accepted exact head, node mapping and module JUnit evidence; same stock wrapper.
- Produces: one adjacent run, scoped source preservation checks, dated non-global-closure documentation, Task 2 report and documentation commit for independent review.

- [x] **Step 1: Verify accepted inputs and run six modules once**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' `
  -RunName 'bounded-drain-hardening-adjacent-20261015-01' `
  -TestArguments @('tests/test_runner_bounded_drain_v0635.py',
    'tests/test_runner_checkpoint.py',
    'tests/test_console_runner_stop_failures_v0633.py',
    'tests/test_console_runner_stop_race_v0631.py',
    'tests/test_windows_safe_stop_v0615_runner.py',
    'tests/test_windows_safe_stop_v0615_checkpoint.py', '-q')
```

Do not run the whole repository or the parent plan's 25-module gate. Do not rerun a failed adjacent batch unchanged. If a failure occurs, save exact output/classification and produce interim documentation instead of claiming validated closure; source fixes need disposition within the authorized module or a separately approved scope.

- [x] **Step 2: Verify raw evidence, source preservation and cleanup**

Parse JUnit tests/failures/errors/skipped/time; compare console and run.json ExitCode/Arguments and current test hash. Read test-owned PID markers from this batch only, check those exact PIDs normally without killing/reconfiguring applications; keep conditional psutil/platform limitations explicit. Verify from the original design base that changed maintained files are only this test module and authorized docs; runner SHA256 remains baseline. No deletion, privileged tool, security action or new capture.

- [x] **Step 3: Write generated report and append maintained update**

Report sections: identity (version/base/head/test hash), original RED/new node mapping, module and adjacent batches separately, all failures/errors/skips/warnings/log noise, controlled capacity/deadline coverage, cleanup/source hash/diff scope, independent Task 1 verdict, and residual gates. Maintained dated subsection links the design/plan and reports actual counts. State historical PermissionErrors unexplained, separate inherited-parent timeout limitation unchanged, parent Task 5 combined gate and final whole-branch acceptance pending, and real scientific/remote runs NOT RUN. Never rewrite old failed records or call scope-only green “全部修复”。

- [x] **Step 4: Commit docs and submit independent evidence review**

```powershell
git add -- docs/updates/v0.6.34.md docs/updates/2026-10-15-bounded-drain-test-hardening-plan.md
git diff --cached --check
git commit -m 'docs: record bounded-drain test hardening validation'
```

Report to `D:/autogmx/tmp/sdd/2026-10-15-bounded-drain-test-hardening/task-2-report.md`; controller creates a diff package for the complete Task 2 range and obtains both verdicts. Any non-green gate remains evidence pending, not validation success.

## Controller completion gate

After both task reviews, request one most-capable independent final review of this supplement's full base-to-head diff and evidence, including deferred findings. This plan-scoped final gate does not replace the parent plan's still-pending whole-branch review. Preserve the D: dossier and old evidence; no workspace deletion or automatic merge/push/package/version step. Report only the scoped outcome and unresolved historical gates.

## Plan self-review

- Spec A/B/C map to Task 1 Steps 2–4; immutable late output and actual capacity reasons use real production logic, not fabricated result values.
- Shared deadlines, bounded facilities and error cleanup remain distinct; baseline real-child time and natural completion assertions preserved.
- Saved RED honesty, precise node mapping and meaningful checkpoint candidates are in Task 1; adjacent scope/hash/evidence/residual disclosure in Task 2.
- APIs and fields match inspected runner; Task 2 consumes Task 1 accepted evidence rather than repeating original repairs.
- No placeholders, broad refactor, new dependency, scientific mutation, permission workaround or release side effect.
