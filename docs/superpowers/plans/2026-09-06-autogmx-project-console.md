# AutoGMX 项目控制台 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 AutoGMX 增加受项目路径约束的可输入命令控制台，并提供等价的 `autogmx console` PowerShell/CLI 入口。

**Architecture:** 新增无 Qt 的 `app/console.py` 负责命令解析、项目定位、只读状态/日志和动作映射；GUI 控制台复用 `QProcess` 启动已有 `md_workflow.py` 命令，CLI 直接调用同一映射。所有写入型工作流通过项目输出目录的跨进程锁互斥，停止继续使用已有 `.autogmx-control/workflow.stop.json` 协议。

**Tech Stack:** Python 3.10+ 标准库、PySide6/QProcess、psutil、PyYAML、现有 AutoGMX workflow API；Windows PowerShell 只作为外部调用环境，不嵌入任意 PowerShell。

## Global Constraints

- 控制台只接受白名单命令，不执行 shell、管道、重定向、命令替换、`eval`、`exec` 或任意可执行文件。
- 项目路径必须规范化并来自显式 `project.yaml`；不同配置指向同一输出目录时仍视为同一项目。
- `status`/`logs` 只读；`stop` 只写已有停止请求；不自动删除/归档生产结果。
- GUI 写入型命令使用异步 QProcess；不得阻塞 GUI 线程。
- 保留原 `CommandRunner`、MD 参数、分析选择、多聚体、cuFFT 回退及重启事务语义。
- 版本由 0.6.09 升至 0.6.10，用户原项目和 0.6.09 发布包保持不变。

---

### Task 1: 共享控制台命令解析与项目只读查询

**Files:** Create `app/console.py`; modify `app/cli.py`; test `tests/test_console_commands_v0610.py`.

**Interfaces:** `parse_console_line(text: str) -> ConsoleCommand`; `console_help() -> str`; `resolve_console_project(config_path: Path) -> ConsoleProject`; `read_console_status(project) -> dict`; `read_console_logs(project, tail=200) -> str`; `build_workflow_argv(command, project) -> list[str]`.

- [x] Write tests for quoted Windows paths, the documented command table, tail range validation, and rejection of shell metacharacters/unknown flags.
- [x] Run the focused parser tests and observe the expected missing-module failures.
- [x] Implement a `shlex.split(posix=False)` parser with a strict command/option table and no shell evaluation.
- [x] Implement read-only project resolution/status/log reads and workflow argv mapping.
- [x] Add `console` dispatch to `app/cli.py`; keep status/log calls free of PySide6 imports.
- [ ] Run focused tests and commit `feat: add project console command contract`.

### Task 2: Cross-process project lock and safe stop

**Files:** Create `workflow/project_lock.py`; modify `workflow/pipeline.py`, `workflow/control.py`, `md_workflow.py`, `app/console.py`; test `tests/test_console_project_lock_v0610.py`.

**Interfaces:** `project_run_lock(project_root: Path, timeout: float = 0) -> ContextManager`; `active_project_processes(project_root, config_path=None) -> list`; `request_console_stop(project) -> Path`.

- [x] Test same-output contention, distinct projects, exception release, and preservation of stop files on contention.
- [x] Reuse `_file_lock` on a confined `.autogmx-control/project.run.lock` and acquire it before side effects.
- [x] Wrap write workflows in `md_workflow.main`; map contention to exit code 2 without overwriting active state.
- [x] Implement identity-checked safe stop and test request-vs-exit semantics.
- [ ] Commit `feat: serialize project console workflows`.

### Task 3: Optional streaming output in CommandRunner

**Files:** Modify `workflow/runner.py`; test `tests/test_console_runner_stream_v0610.py`.

**Interface:** Extend `CommandRunner.run(..., on_output: Callable[[str, str], None] | None = None)` while preserving current callers.

- [x] Test delayed stdout/stderr chunks, UTF-8 boundaries, no trailing newline, cancellation and non-zero exit.
- [x] Add two reader threads with bounded callback handoff; preserve `CommandResult`, audit logs, timeout and cancellation behavior.
- [x] Verify `on_output=None` remains behavior-compatible and reader threads terminate.
- [ ] Commit `feat: stream workflow output to console`.

### Task 4: GUI ConsolePage

**Files:** Create `app/gui/console_page.py`; modify `app/gui/main_window.py`; test `tests/test_console_page_v0610.py`.

**Interfaces:** `ConsolePage(QFrame)` exposes `command_input`, `output`, `project_path`, `execute_button`, `stop_button`, `choose_project_button`; signals `execute_requested`, `stop_requested`, `project_changed`.

- [x] Test no-project defaults, project selection, Enter execution, confirmation for write commands, clear output and stop states.
- [x] Implement visible project/version/output metadata, bounded read-only output, chooser, execute/stop controls and keyboard focus order.
- [x] Add a top-level “控制台” tab and route local commands (`use`, `status`, `logs`, `clear`) versus QProcess workflow commands.
- [x] Connect lifecycle/output signals; preserve GUI close protection and existing restart/MD behavior.
- [ ] Commit `feat: add GUI project console`.

### Task 5: Version, documentation, release and verification

**Files:** Modify version metadata, docs and `packaging/build_release_archives.py`; create `MODIFIED_FILES_V0610.md`, `PYTHON_TEST_REPORT_V0610.md`; test `tests/test_release_v0610.py`.

- [x] Add release-contract tests for version 0.6.10, source manifest entries and no runtime trajectory files.
- [x] Synchronize version metadata and document the PowerShell examples for `autogmx console --config "..." status`, `logs`, `run`, `resume`, and `stop`.
- [x] Run focused console/restart/cuFFT tests, compileall, git diff check, then full pytest regression.
- [x] Build and verify `dist/AutoGMX-Source-v0.6.10.zip`, recording hash and cleaning only explicitly created test data.
- [x] Run a local fake-command smoke test; only report UU remote smoke success if a callable remote channel is actually available.
- [ ] Commit `release: AutoGMX 0.6.10 project console` and provide package path/hash.

## Self-review

All spec requirements map to Tasks 1–5. The plan does not authorize arbitrary PowerShell, remote execution, destructive cleanup, or changes to MD/analysis algorithms. Lock acquisition precedes side effects, read-only queries remain read-only, and existing GUI/backend paths are reused.

## Implementation decisions / execution record (2026-09-06)

- Inline implementation chosen by the user. The executing-plans skill is unavailable, so tests and checkpoints are performed directly in this task.
- GUI queries and write commands both run through the same asynchronous `autogmx console` child-process interface; this keeps process scans and log reads off the Qt thread. The command page owns its QProcess lifecycle instead of reusing the project page's mode-specific completion callbacks.
- `console_process_command` in app/paths.py covers source/pythonw and the frozen CLI companion. `project_changed` is the only needed UI integration signal; unused execute/stop relay signals were not added.
- The shared run lock covers md_workflow.py and restart commit/recovery. The existing short-duration state lock is reused only as an OS-lock primitive, never held for an entire MD run.
- Query-only commands do not require scientific input validation, create checkpoint directories, or attach file loggers. Admission failures never write reports into an active project.
- `CommandRunner.run(on_output=...)` is opt-in; a process-local sink enables it for commands started by the console. Existing ordinary workflow execution remains on its original path.
- Local CLI/Qt child-process, cross-process lock, delayed log, stop, failed-start and source/frozen dispatch tests were run. A full test cycle and package verification are recorded in PYTHON_TEST_REPORT_V0610.md.
- Existing uncommitted v0.6.09 edits were preserved. Do not use blanket git add/commit or recursive workspace cleanup. Remote transfer/start and actual GROMACS validation remain separate from local verification.
- 本次继续验证未创建单独 Git 提交；源码改动与原有未提交改动均保留在工作树中，发布包作为独立交付物已完成核验。
