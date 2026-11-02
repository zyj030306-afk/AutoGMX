# First Single Analysis Startup Ownership Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent first-analysis startup from modifying another output owner’s logs, and recover freeze-launch failures without leaking producer ownership or output leases.

**Architecture:** Acquire the existing output lease before attaching writable logs. Use a single freeze-specific owner with concrete token/worker/thread identity, a failed-start latch and actual-exit disposition integrated with AnalysisLogRun. Gate the existing freeze worker until native startup is confirmed; preserve inspect/direct-worker compatibility and existing scientific handoff.

**Tech Stack:** Python, PySide6 QObject/QThread/Signal, threading.Event, existing analysis.resume lease/state APIs, pytest and real Qt event loops.

**Spec:** [Approved design](2026-11-02-single-analysis-startup-ownership-design.md), approved 2026-11-02. Design commit `f20f459`; prior application baseline `f7433df`. User’s sequential subagent execution and independent review preference persists; do not ask again.

## Global Constraints

- 取得本任务活租约之前，不创建／改写实时日志、失败日志、请求、状态、stop、科学产物或其他运行文件。锁机制自身必要元数据沿既有实现，不重新定义其格式。
- 仅证明没有原生启动的对象可以定向释放。start-after、已结束待处理、或生命周期不可观察时，设置失败锁存和取消，打开执行门使后台安全退出，保留对象／活租约／活动保护至实际退出。
- 成功信号不等于生产者退出；迟到、重复、旧 token、错误 sender 或失败锁存后的成功不能启动后续环境／科学工作，不能清除新任务引用或释放别人的锁。
- 日志收尾和所有本任务生产者确实退出后才能释放租约、恢复 Run、接纳新任务。释放失败保留占用和可见重试错误。不能在 GUI 阻塞 wait、调用 terminate 或以 processEvents 包装同步I/O。
- 首次轨迹能力预检、残基目录构建和严格解码的主线程阻塞另列后续，本阶段不将其后台化；批量流程、通用日志性能、历史 PermissionError／原生退出根因、真实大数据／UU／Linux/HPC与发行验收不在本阶段。
- 维护源码、测试和跟踪设计留在现有 C 盘检出；所有生成脚本、日志、JUnit、缓存及报告位于 D:/autogmx，运行唯一名称的 `D:/autogmx/scripts/Run-AutoGMXTests.ps1`。保留原四项未跟踪内容，不删现场、不改权限或机器级 TEMP，不升级、打包或推送。
- Keep science algorithms, complete SHA256, request/state schema and legal transitions unchanged. No test-only fake-thread fallback in production; retain failed evidence and unsuppressed diagnostics.
- Omit sandbox_permissions under the current approval-never profile. Tests run sequentially, no source edits during any test process. No nested subagents or duplicate reviews.

## File structure

| File | Responsibility |
| --- | --- |
| `app/gui/main_window.py` | First single-analysis admission, lease-before-log ordering, freeze task identity/start/failure/exit integration, stop/close and controls |
| `app/gui/analysis_resume_worker.py` | Optional startup gate before freeze I/O, cooperative cancellation, default compatibility for existing callers |
| `tests/test_analysis_single_startup_ownership.py` | New ownership and real Qt launch recovery/gate regression cases |
| Existing affected GUI tests | Honest real lifecycle fixtures where legacy fake-thread fallback was relied on; assertions must still prove frozen parameters and identities |
| This plan and `docs/updates/README.md` | Exact stage evidence and review status |

A small freeze-specific QObject/owner may live beside existing lifecycle owners or in one focused `app/gui/analysis_freeze_startup.py` if needed for nonwindow retention; it may not turn into a generic job framework or import ComparisonStartup business semantics. No unrelated reorganization of the large window module.

---

### Task 1: Close first single-analysis output ownership and freeze startup lifetime

**Files:** Modify the two application files above; create `tests/test_analysis_single_startup_ownership.py`; adapt only concretely affected existing test fixtures; update plan/README. Optional dedicated freeze owner file only as specified above.

**Interfaces:** Consume `acquire_output_lease`, existing `AnalysisLogRun` producer tracking/terminal/log-finalization barriers, `build_single_analysis_request`, `AnalysisResumeIOWorker('freeze', ...)`, the frozen success→environment→science path and current UI lock helper. Preserve public worker constructor calls by adding only a default optional gate argument if needed. Produce one current freeze-task identity and one startup/failure/actual-exit disposition, without changing request or scientific worker formats.

- [ ] **Step 1: Add maintained failing ownership and constructor/start tests.** Use existing `make_analysis_page` and `_page` input builder from `test_analysis_persistent_resume_v0627`, actual QApplication kept by repository conftest, fixed preview metadata for admission probes only, and real output lease files. Maintain the original diagnostic as evidence, not imported test cleanup code.

```python
def test_competing_owner_preserves_live_log(tmp_path, monkeypatch):
    page = make_analysis_page(monkeypatch)
    page._inputs = _page(tmp_path)._inputs
    root = tmp_path / 'analysis'
    page.output.setText(str(root))
    page._analysis_env_ready = True
    monkeypatch.setattr(page, '_selected_flags', lambda: ['rmsd'])
    monkeypatch.setattr(page, '_selected_residue_workflow_request', lambda *a, **k: None)
    monkeypatch.setattr(standalone, 'choose_analysis_sampling',
                        lambda *a, **k: {'selected_interval_frames': 100})
    monkeypatch.setattr(gui.QMessageBox, 'critical', lambda *a: None)
    monkeypatch.setattr(gui.QMessageBox, 'warning', lambda *a: None)
    live = root / 'logs' / 'analysis_live.log'
    live.parent.mkdir(parents=True)
    live.write_bytes(b'old-owner-log\n')
    before = live.read_bytes()
    try:
        with resume.acquire_output_lease(root, None):
            page._run()
            assert live.read_bytes() == before
            assert page.run_button.isEnabled()
            assert not page.has_active_work()
            assert page._analysis_output_lease is None
    finally:
        page._analysis_eta_timer.stop()
        page.deleteLater()
```

Extend this with a real frozen request/state/stop/result snapshot, no new failure report, original holder remains exclusive and deliberate retry after owner releases. Write parametrized QThread/worker constructor, wiring, move false/raise, start-before and silent-noop cases asserting no escaped exception, correct failure UI, actual producer disposal, eventual lease reacquisition and one explicit retry. Red-stage teardown may clean independently proven never-started fixture objects only after evidence; do not set private fields or repair production state to pass recovery assertions. Avoid test-lifetime Qt collection failures; retain the session QApplication and delete unstarted objects in their ownership order.

- [ ] **Step 2: Run maintained RED before production edits.** Unique stock wrapper `single-startup-red-20261102-01` with only the new file, `-q`. Record all failures, shell and native exit from run.json, JUnit and logs. Historical audit already had5 assertions and native `-1073741819`; do not infer its cause or call it clean exit. If a new fixture failure blocks useful evidence, isolate/fix only that fixture and preserve both runs. Do not repeat an unchanged failed test merely for green.

- [ ] **Step 3: Implement lease-before-write and unified admission/disposition.** Preserve fast GUI-only parameter capture and current metadata preview. Guard actual admission against all current producers/pending ownership, including freeze and nested duplicate calls. Acquire before log creation; on contention show a UI-only warning without calling `_on_failed` or any target writer. Once leased, bind the run before writable session logs. Contain all following failures.

```python
# Required lifecycle ordering, using concrete existing APIs:
# snapshot -> acquire existing lease -> bind run -> attach writable logs
# establish freeze owner/token -> construct -> observe exit -> move -> wire -> start
# confirmed successful native start: open worker entry gate
# startup failure: latch -> cancel -> open gate for safe exit
# proven never-started: dispose only owned objects -> normal run/log/lease finalization
# otherwise retain activity/lease until actual concrete producer exit
```

Use native running/finished observations and a direct native-exit Event/relay where queued sender deletion could lose exit identity. Unknown observation is not proof of no start. Success/terminal callbacks must bind token plus exact task/thread/worker, not only mutable page pointers. Ensure malformed and stale messages cannot finalize a different run. Do not leave the existing TypeError branch that substitutes a scientific worker for a failed freeze move; fix affected test fixtures rather than silently bypass persistence in production.

- [ ] **Step 4: Add the real freeze entry gate and cancellation/exit cases.** Waiting is in the background worker and cancellable; no QWidget reads. Default None retains direct freeze and inspect behavior. Failure cancellation is set before opening the gate; no hash, request/state write, environment or scientific callback on a failed native launch. Normal cancellation after admitted work retains any legally committed history without deletion.

Use a module-level QObject Slot (not a local QThread override relying on ambiguous dispatch), real QThread and bounded threading.Event barriers. In start-after tests call native start then throw, hold actual worker entry/exit long enough to assert the lease/activity/Run/close guards, release and await native exit, then verify exactly one explicit retry. Cover no terminal, exit-before-terminal, double/late/wrong-token/wrong-owner success/cleanup, move false, unknown state and duplicate admission. Directly test production `AnalysisResumeIOWorker` with `_freeze`/write sentinels for zero failed-gate calls and one successful call. Gates must release in finally and native threads must actually exit before deletion. No arbitrary long sleeps or testing-side state repairs.

- [ ] **Step 5: Preserve normal stop, close and log ownership composition.** Freeze-start failure retained until actual exit must request cancel on normal window close and refuse close without invalidating current identity or clearing its request. Do not redesign ordinary comparison closing. Stop before gate admission, after committed freeze, and lease-release failure must be visible; new run remains blocked through producer exit and log finalization. Snapshot scientific controls at admission and restore after actual cleanup. Test normal freeze→environment→science in ready/not-ready modes and unchanged frozen fields; do not broaden into synchronous scientific preparation redesign.

- [ ] **Step 6: Run focused GREEN and one bounded covering batch.** Focus new file until concrete issues are resolved. Record code timing of any subsequent delta; no source edits while test sessions are active. Once focused green, run this specified covering exactly once with an unused RunName:

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName 'single-startup-covering-20261102-01' -TestArguments @(
 'tests/test_analysis_single_startup_ownership.py',
 'tests/test_analysis_persistent_resume_v0627.py',
 'tests/test_analysis_resume_gui_v0627.py::test_inspection_worker_off_gui_thread_and_cancellable',
 'tests/test_analysis_preparation_gui.py::test_page_cancellation_at_every_handshake',
 'tests/test_analysis_preparation_gui.py::test_pending_ownership_blocks_admission_and_unstarted_science_timeout',
 'tests/test_analysis_completion_validation_gui.py::test_scientific_finish_before_payload_is_blocked_from_launch',
 'tests/test_analysis_completion_validation_gui.py::test_real_scientific_and_validation_producers_both_hold_cleanup_barrier',
 'tests/test_analysis_command_log_gui_v0634.py::test_finish_drains_backlog_before_releasing_lease',
 'tests/test_analysis_command_log_gui_v0634.py::test_closing_live_producer_keeps_lease_until_join_and_page_deletion',
 'tests/test_gui_backend_contract_v0624.py::test_standalone_reference_mode_reaches_single_worker', '-q')
```

Use incremented suffix only if directory already exists. This is the task’s covering scope, not the repository-wide suite; no re-run of earlier267/79-case phases. If covering exposes concrete problems, preserve its failure and run only affected amended cases after fixes. Document synthetic parser warnings, native exits and skips precisely; do not suppress or conflate them with scientific acceptance.

- [ ] **Step 7: Self-review, document and commit.** Read own full diff for lease-before-write, all failure escape paths, actual started/never-started disposition, stale owner/queued callback identity, active/close guards, normal frozen parameters, gate ordering, lease release and direct worker compatibility. Update this plan/README with exact results and pending review gates, `git diff --check`, explicitly stage intended application/tests/docs and commit locally. Write full task report in the plan’s D: workspace (including exact BASE/HEAD, commands/output/native statuses, original RED caveats, files, self-review and remaining risks). Do not run more tests or change source after reporting DONE unless controller assigns a concrete fix. No nested reviewer/subagent.

## Review and closure

### Task 1 implementation checkpoint — 2026-11-02, pending independent review

Implementation and self-review complete against BASE `c3ad16d5aad1ef18fcc0c020aaf9a572f57b41d8`; local implementation commit is identified in the D: task report. Steps 1–5 and 7 implemented. Step 6 executed with the deviation below; independent spec/quality and whole-phase review remain required, not implicitly passed by this checkpoint.

All run names below are under `D:/autogmx/tests/` and use the stock wrapper, sequentially with no source edits during active tests. Each has preserved `console.log`, `pytest.log`, `results.xml`, and `run.json`; shell/native codes are listed separately in the full report (equal for these maintained runs).

| Run | Result | pytest seconds | shell/native |
| --- | --- | --- | --- |
| single-startup-red-20261102-01 | 8 failed | 25.58 | 1/1 |
| single-startup-red-20261102-02 | 1 failed | 10.92 | 1/1 |
| single-startup-green-20261102-01 | 8 failed | 16.27 | 1/1 |
| single-startup-green-20261102-02 | 10 passed, 4 failed | 43.70 | 1/1 |
| single-startup-green-20261102-03 | 4 passed | 11.41 | 0/0 |
| single-startup-green-20261102-04 | 21 passed | 19.98 | 0/0 |
| single-startup-green-20261102-05 | 23 passed | 19.70 | 0/0 |
| single-startup-green-20261102-06 | 2 failed | 21.34 | 1/1 |
| single-startup-covering-20261102-01 | 25 failed, 34 passed, 2 warnings | 218.96 | 1/1 |
| single-startup-amended-20261102-01 | 27 passed, 2 warnings | 24.81 | 0/0 |

RED-01 contention fixture failed reading Windows' locked `writer.lock`; only the fixture was amended, and RED-02 then demonstrated overwritten live-log bytes plus an unauthorized failure log before production changes. GREEN-01 corrected fresh-directory initialization and retry semantics. GREEN-02's four native-entry fixture timeouts are not native-start-after evidence; independent module-level QObject Slot composition with exact `QThread.currentThread()` assertions replaced the inherited Qt Slot fixture, verified in GREEN-03 and later.

Execution mistake: the implementer batched waiting for GREEN-06 with starting the sole covering run before reading GREEN-06's failure. The added direct-slot `self.sender()` check failed to observe native exit. GREEN-05 predates that faulty delta and is not final-code evidence. The sole covering ran to completion unchanged, was preserved, and was not repeated. The approved minimal correction binds the concrete thread's `finished` directly to its task's Event.set; GUI cleanup still requires the exact current task/run/token/thread/worker and the native Event. Foreign GUI completion messages cannot set that Event or release a live producer. Final amended scope is the new 23 cases plus two normal freeze/environment/science cases and two single-reference cases. It is not a repository-wide or all-final-covering GREEN claim.

The contention test now uses the existing frozen digest and asserts `ACTIVE_OUTPUT_LOCK` while the holder lives, then reacquires with that digest after release. Earlier `None` rejection alone was not proof of exclusion. An explicit new analysis retry uses a fresh directory because existing frozen-request directories correctly reject unbound leases; pre-publication startup failures retry their original directory without deleting evidence.

All maintained runs have zero JUnit errors/skips. Covering diagnostics include 18 synthetic-TPR CRITICAL log records, one netCDF4 WARNING record, and two pytest XTCReader `_xdr` destructor warnings; amended has one netCDF4 WARNING and two identical-category XTCReader warnings, unsuppressed. Historical audit's native `-1073741819` remains unexplained and was not rerun. No scientific algorithm/schema/hash changes, real GROMACS/UU/large-data/Linux/HPC acceptance, push, package, or version bump. Original four untracked entries preserved. Full report: `D:/autogmx/tmp/sdd/2026-11-02-single-analysis-startup-ownership/task-1-report.md`.

Controller records Task1 BASE before dispatch and generates exact BASE..HEAD diff to D:. Independent task review must return spec PASS and quality APPROVED, followed by one strongest-model whole-phase review after any scoped task fixes. Preserve initial failures, findings and fixes. Final summary `D:/autogmx/reports/AutoGMX-single-startup-ownership-20261102.md`; tracked docs record source-only approval and real/native/scientific limitations. Keep the D: workspace and historical evidence per user policy. No push/package/version change.

### Fix round 1/5 — I1, pending scoped re-review

Independent review of `c3ad16d..0465953` returned spec FAIL / quality NEEDS FIXES: persistent GUI state-transition failure after freeze could escape a duplicate terminal save and strand finalization. FIX_BASE `0465953bdd2e2005c75a033dd785d4d958db2659`. Removed only the duplicate unguarded save in `_on_single_freeze_failed`; existing guarded failure/cancel handlers preserve visible save-error detail, and a finally block requests ordinary `_analysis_finished` through unchanged native/log/lease barriers.

New real-page/real-freeze regression first publishes request/state, holds native exit, then persistently rejects GUI transitions. RED `single-startup-fix1-red-20261102-01`:1 failed/22.91s, JUnit22.637s, shell1/native1, escaped Qt callback traceback retained. GREEN `single-startup-fix1-green-20261102-01`:22 passed/2 warnings/41.19s, JUnit41.188s, shell0/native0; no JUnit errors/skips. It verifies no environment/science launch, visible save-error detail, unchanged committed bytes, actual producer/log cleanup, restored controls, same-digest lease reacquisition, repeated-handler idempotence and one explicit fresh-root retry, alongside affected cancel/native/startup/log/lease and two normal handoff parameters. No covering rerun. Two XTCReader warnings and one netCDF4 WARNING remain unsuppressed; M1 is deferred/nonblocking. Full exact commands and fix HEAD are appended to the D: task report. Independent scoped re-review and whole-phase review are still required.

### Final closure (2026-11-02)

Task1 and all required review gates are complete. Initial I1 FAIL and the pending-review checkpoints above remain historical; scoped fix review of `0465953..5887d21` is **ADDRESSED / Spec PASS / Quality APPROVED**. Final whole-phase review of `f20f459..5887d219024c974346b098b366dff78fb14db13e` is **APPROVE / Spec PASS / Quality APPROVED**, with no open P0/P1/P2, retained M1/P3 diagnostics only. No final-review fix wave or further test run was required.

Final review: `D:/autogmx/tmp/sdd/2026-11-02-single-analysis-startup-ownership/phase-review.md`, SHA256 `A0849997563A048F5424C7BB1F836A1FEBAD7F152AA79EFBF6C024F9437168E1`. Summary: `D:/autogmx/reports/AutoGMX-single-startup-ownership-20261102.md`, SHA256 `B20EFDFF8DA593907154C2762FCD05629C8D01095B12B1E73F66A3D616C477DC`. Controller read the full review and summary, verified hashes, and retained all three rulings/costs in the report and final response.

The sole covering's 25 failures/34 passes precede the native-Event correction; amended27 passes cover every failed node; I1 was then repaired and verified in the final22-node scope. These are separate code/time boundaries, not a final all-covering pass or unique counts to sum. Historical native `-1073741819`, synthetic-reader warnings and netCDF4 limitation remain unexplained/deferred where stated. Review checked the batch/environment admission and log-initialization seams without broadening into a repository audit or real scientific acceptance. No application changes after `5887d21`; only docs closure follows. Original four untracked entries and D: evidence remain; no version bump, package or push.

## Plan self-review

One cohesive task carries shared output ownership, gate and callbacks; splitting them would temporarily leave an unsafe launch combination. Every approved design §3–5 requirement maps to steps3–6; worker default compatibility and existing frozen parameter/lease boundaries are in the named covering tests. The competing-lock test proves a real file invariant and exclusive lock, not only mocked calls. Unknown/start-after observation requires actual held producers, and current native diagnostic remains unresolved rather than retroactively attributed. No requested science/performance redesign, empty assertions, placeholder or generic framework.
