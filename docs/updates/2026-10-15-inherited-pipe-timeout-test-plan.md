# Inherited-pipe Timeout Test Separation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 分离真实继承管道生命周期与严格 timeout 语义，消除“正常父进程必在 0.7 秒内退出”的测试假设，不改变生产行为。

**Architecture:** 一个测试模块包含真实 Popen 观察/释放夹具和受控时钟/进程夹具，二者均执行真实 runner 与输出收集逻辑。真实测试从观察到父进程退出计时；受控测试分别证明期限前退出、宽限内退出、宽限后 kill。第二个任务消费已审查的测试提交，验证相邻合同并整理诚实的证据记录。

**Tech Stack:** Python 3.14 / pytest / threading / queue / subprocess；Windows PowerShell stock `D:/autogmx/scripts/Run-AutoGMXTests.ps1`；Git。

**Spec:** [已确认书面设计](2026-10-15-inherited-pipe-timeout-test-design.md)，原提交 `ae3ce5790038d2a563386add2f4005f730b6300a`，用户回复“确认”。

## Global Constraints

- 唯一允许修改的测试源为 `tests/test_runner_bounded_drain_v0635.py`。不修改 `workflow/runner.py`、其他生产文件或其他测试模块。
- 保留生产 timeout 判定、0.25 秒启动宽限、0.5 秒共享 drain 预算、输出容量、停止所有权和错误优先级。
- 保留正常父进程退出码 0、期限已触发时返回码 124、实际进程退出事实与命令 timeout 分类的区别。
- 保留早期输出、`COMMAND_OUTPUT_INCOMPLETE`、输出不完整不得写命令成功 checkpoint，以及日志与返回结果的一致性。
- 不调整科学算法、身份/hash/status 门禁、版本、发布包或远端仓库。版本保持 0.6.34。
- 所有新运行产物、缓存、字节码、TEMP/TMP、JUnit、诊断与报告均在 `D:/autogmx`；维护源码、Git 和受控文档留在当前仓库。
- 不改权限/安全设置，不停止或配置无关应用，不删除历史证据或无关未跟踪文件，不遍历重解析点。
- 偶发文件访问失败仍是另一项未闭合问题。本设计不授权新 ProcMon 抓取、生产写入重试、原 25 模块整合 gate 或整个仓库 suite。
- 不以 skip、重试、0/124 允许集合或更大生产期限取得绿色；不全局屏蔽日志/警告。

## File structure and execution

Maintained checkout: `C:/Users/name is zyj/Desktop/school/postgraduate/Royal Jelly acid/codex/.autogmx-v0611-source-133104`；既有分支 `autogmx-v0623-analysis-v12`，继续此 checkout，不建额外源码副本。

| Path | Responsibility |
| --- | --- |
| `tests/test_runner_bounded_drain_v0635.py` | Task 1 的唯一测试变更；既有其他测试保持原样 |
| `docs/updates/v0.6.34.md` | Task 2 的日期化证据说明 |
| 本设计与本计划 | 授权与任务状态，不冒充测试结果 |
| `D:/autogmx/tmp/sdd/2026-10-15-inherited-pipe-timeout-test` | 本计划独有 ledger、brief、report 和 review package，保留不删除 |
| `D:/autogmx/reports/AutoGMX-v0.6.34-inherited-pipe-timeout-test-20261015-01.md` | 本次生成验证报告 |

源码基线 runner SHA256 `593285C94CFB3B36BFA6469C3504D4AFEE6D027D7CDA1668BC7464DE25A2209D`；原测试 SHA256 `993F78E4CB706F9FA0FD6ECD7247E1231C31C81F5AD4950C81B1A2BFA2C3FCE3`。原设计源码 base `1eddddbc674ac0d6ae6caad4ae90cda637f2c14c`。

沿用已选逐任务子代理执行，不再重复询问执行方式。一次一个实现者，每任务独立规格＋质量审查，最后进行本计划完整范围审查；这不替代父计划的 whole-branch 验收。已有 RED 和独立诊断作为已保存基线，不重跑旧不稳定节点追求新 RED。

### Task 1: Separate real inherited-pipe lifecycle and controlled timeout cases

**Files:** Modify/Test `tests/test_runner_bounded_drain_v0635.py:31` 附近旧 inherited-pipe 函数；添加仅供新用例使用的局部/私有夹具，不改变其他测试。

**Read first:** 已确认设计第 2–4 节；只读 `workflow/runner.py` 中 `_CommandOutput`、`_bounded_output_drain`、`_run_streaming`、`run` 与 `_complete_stop` 的直接合同；旧独立诊断 `D:/autogmx/tmp/sdd/2026-10-12-self-review-boundary-repairs/task-3-integration-exit124-diagnostic-20261015-01.md`。

**Interfaces:** Consumes `_CommandOutput(process, stdin, on_output, limit)` 及真实 `.take/.result/.discard`，`CommandRunner.run(command, cwd=..., timeout=..., allow_failure=True, expected_outputs=[...], on_output=...)`。Produces `test_normal_parent_exit_returns_before_released_descendant[False/True]` 与 `test_controlled_parent_deadline_preserves_timeout_classification[before-deadline/grace-exit/killed][False/True]`，共两个真实、六个受控用例；pytest 参数显示顺序按实际装饰器记录。

**Task constraints:** 全部 Global Constraints 及书面设计第 2–4 节绑定本任务。只修改上述测试源；生成物放 D:；不改生产、不运行旧整合 gate、不改其他应用、不删除证据。

- [ ] **Step 1: Confirm baseline and saved RED without executing it**

记录 base/head、runner 与测试 hash，读取旧诊断与旧 `[True-True]` 的 JUnit、commands.log、timing.json。旧结果是已保存 RED，不宣称新运行。将四个旧参数的 normal-exit/timeout 责任映射到两个真实及六个受控用例；保留所有旧证据路径。

- [ ] **Step 2: Replace real lifecycle case with bounded readiness/release**

父进程等待后代 ready 上限 5 秒；后代等待 release 上限 15 秒，区别 `released` 与 `safety-expired` 结果。父进程写有效 result.dat 和 `descendant launched\n` 后退出。测试将 runner 调用放入拥有的线程，看门限 10 秒；公共 run 使用 `timeout=None`、resume=True、有有效 expected_outputs。用原 Popen 的透明包装记录首次观察退出，保存返回快照后再断言：

```python
def poll(self):
    code = self.process.poll()
    if code is not None and self.first_exit_observed is None:
        self.first_exit_observed = real_monotonic()
    return code

# The wrapper delegates every other attribute to the retained real Popen.
assert returned_at - observed_at < 2.0
assert result.returncode == 0
assert result.stdout == "descendant launched\n"
assert not return_snapshot["release_exists"]
assert not return_snapshot["descendant_finished"]
assert not result.output_complete
assert result.output_incomplete_reason == "pipe_eof_timeout"
assert (tmp_path / "result.dat").read_text() == "ok"
assert not list(runner.command_checkpoints.glob("*.json"))
```

保存 traceback/主要异常，finally 无条件 release；给调用线程 5 秒完成；仅失败路径可通过原句柄终止仍活着的父进程，再共享 3 秒预算回收。后代必须自然 released，保险到期不是成功；有界核验 PID 消失和捕获的 reader 回收。聚合主要/清理错误，不能在第一条 join/assert 后遗漏其余清理。不得用杀后代或提前 release 帮助成功断言。timing.json 在主要断言前记录观察/返回，finally 追加 release/自然完成及清理错误；所有内容非敏感。

- [ ] **Step 3: Add controlled clock/process cases using real output logic**

私有 clock proxy 提供 monotonic、sleep，其余属性委托真实 time；只 patch `workflow.runner.time` 引用，不 patch 共享 time 模块。进程替身 `poll` 根据 clock 返回 None/0，killed 场景 kill 一次后真实替身码为 -9。`before-deadline` 在 0.2 秒退出；`grace-exit` 在 0.8 秒退出；`killed` 在 kill 前一直存活。设置命令 timeout=0.7。

```python
class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []
    def monotonic(self):
        return self.now
    def sleep(self, duration):
        self.sleeps.append(duration)
        self.now += duration
    def __getattr__(self, name):
        return getattr(time, name)

expected_code = 0 if scenario == "before-deadline" else 124
assert result.returncode == expected_code
assert record["timed_out"] is (scenario != "before-deadline")
assert process.kill.call_count == int(scenario == "killed")
assert clock.sleeps == ([] if scenario == "before-deadline" else [.25])
assert record["returncode"] == expected_code
assert not result.output_complete
assert result.output_incomplete_reason == "pipe_eof_timeout"
assert "COMMAND_OUTPUT_INCOMPLETE" in record["diagnostics"]
assert not list(runner.command_checkpoints.glob("*.json"))
```

用真实 `_CommandOutput` 工厂包装捕获实例；对该实例队列 `get(timeout=...)` 的等待设施替换为真实非阻塞 get 并推进受控 clock。在早期文本确已消费且两 reader 已进入等待后才推进期限；不修改 take/result/closed/reason。记录等待和 join 的受控起止：drain 总计只能用同一 0.5 秒，禁止每流新预算；normal 不花宽限，其他场景只花一次 .25。readers 在返回前扣住 late 字节/EOF，返回后才 release；核对未迟到 callback/日志/结果改变、队列和引用清理。finally 使用真实 clock 和共享 3 秒预算 join 全部 reader；不得留下线程警告或吞异常。

读取真实 safe_stop/runtime 证据，断言 grace-exit 的实际 exit_code=0 而命令仍 timed_out/code124；killed 实际 exit_code=-9；normal 为0。不 stub `_complete_stop` 或最终命令结果。每场景保存非敏感 clock/预算/实际码/分类证据以支持审查。

- [ ] **Step 4: Run modified module once and inspect raw results**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' `
  -RunName 'inherited-timeout-module-20261015-01' `
  -TestArguments @('tests/test_runner_bounded_drain_v0635.py', '-q')
```

Expected: 全模块 35 cases（原31减4加8），无新增 skip，明确保留日志噪声。若实际收集不同先核对节点，不改数字掩盖漏测。任何失败保存并诊断，不自动重试；真实实现缺陷可修复后仅以新唯一 `inherited-timeout-task1-fix<N>-20261015-01` 批次执行覆盖修改的具体节点。若未知文件访问失败再次出现，原批保持失败，报告证据，不加 retry 或静默跳过。

- [ ] **Step 5: Self-review, commit, report**

核对 diff 仅测试、runner hash不变、旧其他测试逻辑不变、父/后代/reader/caller全部清理、日志与结果一致。`fix` 技能 Yarn命令不适用本Python仓库，执行 scoped `git diff --check` 和上述测试，不格式化无关文件。

```powershell
git add -- tests/test_runner_bounded_drain_v0635.py
git diff --cached --check
git commit -m 'test: separate inherited-pipe lifecycle from timeout classification'
```

完整报告写 `D:/autogmx/tmp/sdd/2026-10-15-inherited-pipe-timeout-test/task-1-report.md`：实现、base/head、所有 RunName/命令/原始文件/counts/time/exit/skip/logger噪声、旧/新映射、hash、清理、自审及顾虑。只回传状态/commit/一句测试结果/顾虑/报告路径。等待控制器独立规格＋质量审查，不自行派审查者。

### Task 2: Verify adjacent contracts and publish evidence-classified documentation

**Files:** Modify `docs/updates/v0.6.34.md` 追加日期化小节；更新本计划 checkboxes；Create generated report `D:/autogmx/reports/AutoGMX-v0.6.34-inherited-pipe-timeout-test-20261015-01.md`。不修改任何测试或生产源码。

**Interfaces:** Consumes Task 1 accepted exact commit、node mapping、module raw evidence；Produces one adjacent batch and truthful documentation commit。全部 Global Constraints 绑定本任务；不重新做旧补充、不改外部应用或未知文件访问行为。

- [ ] **Step 1: Check accepted source identity and run exactly six modules once**

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' `
  -RunName 'inherited-timeout-adjacent-20261015-01' `
  -TestArguments @('tests/test_runner_bounded_drain_v0635.py',
    'tests/test_runner_checkpoint.py',
    'tests/test_console_runner_stop_failures_v0633.py',
    'tests/test_console_runner_stop_race_v0631.py',
    'tests/test_windows_safe_stop_v0615_runner.py',
    'tests/test_windows_safe_stop_v0615_checkpoint.py', '-q')
```

Expected: 306 cases（旧相邻302加4），既有12 skips须按实际类别核验，不能由预期替代原证据。失败先保存和分类，不重跑相同批、不扩大为25模块或全仓库；未绿色时写 interim 而非 closure。

- [ ] **Step 2: Verify raw counts, unchanged production and cleanup**

用 PowerShell `[xml](Get-Content results.xml -Raw)` 核对 tests/failures/errors/skipped/time；比较console、run.json的Arguments和ExitCode；记录pytest.log字节数/实际内容，不把logger级别当pytest失败数。检查本次精确PID及清理证据，不影响其他进程。`git diff 1eddddb..HEAD --name-only`和hash确认仅授权测试/文档、runner不变，无额外源码文件。

- [ ] **Step 3: Write report and append maintained update**

报告包含版本/base/accepted head/test hash、原RED及四→八节点映射、单模块与相邻批次分列、完整pass/fail/error/skip/time/exit与噪声、真实返回前持管道/受控三个场景证据、清理/hash/diff、Task1独立审查路径、全部残余限制。说明本次不改生产，未知文件访问失败未修复，父Task5整合与whole-branch接受仍pending；真实UU/GROMACS/MD/Linux/HPC/广泛科学与安全验证NOT RUN。`v0.6.34.md`追加同样分类事实，不改写旧失败或旧补充结论。

- [ ] **Step 4: Commit scoped docs and report for independent review**

```powershell
git add -- docs/updates/v0.6.34.md docs/updates/2026-10-15-inherited-pipe-timeout-test-plan.md
git diff --cached --check
git commit -m 'docs: record inherited-pipe timeout test validation'
```

报告路径 `D:/autogmx/tmp/sdd/2026-10-15-inherited-pipe-timeout-test/task-2-report.md`。独立审查仅检查此任务证据/文档，不能复跑测试代替阅读。测试结果不能笼统报告“全部历史问题已修复”。

## Controller completion gate and plan self-review

- Task1后取得spec PASS与quality Approved；Task2同样审查。最多五轮fix，前三轮原implementer，之后新更强模型；不得控制器代修源码。
- 缺失的最终review模板以已安装code-review-expert及其四份references替代；最终高能力review针对本计划base-to-head全范围，不冒充父whole-branch通过。
- D: dossier取代技能默认C: scratch，保留证据不自动删除；不merge/push/package/version。先记录preflight冲突表和rulings，再派发；不读写其他计划ledger。
- 自审：设计A对应Task1Step2，B对应Step3；Step1/4/5和Task2覆盖历史诚实、执行、hash、清理、审查与文档。真实时钟和受控时钟不共享修改；状态/接口匹配当前runner；没有新依赖、占位或科学/生产变更。
