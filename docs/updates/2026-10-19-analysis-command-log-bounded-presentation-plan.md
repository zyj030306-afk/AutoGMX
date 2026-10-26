# Analysis Command Log Bounded Presentation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在不改变科学结果、原始命令日志和可信完成校验的前提下，限制 Analysis 日志每次 GUI 回调的读取、解析和展示量，并安全交接结束积压。

**Architecture:** 新增一个 Qt-free、只读的 JSONL tail 辅助模块，持有有界分帧与展示状态。现有 AnalysisPage 用每会话绑定的单次 QTimer 驱动它，并在固定结束边界排空后才调用一次原有清理。保留科学状态机、批处理终态门控和公共可信加载器；没有新线程或持久化校验缓存。

**Tech Stack:** Python >=3.10、标准库、现有 PySide6 >=6.7、pytest、既有 D: 测试包装器。不增加依赖。

## Global Constraints

- 批准规格：[2026-10-19-analysis-command-log-bounded-presentation-design.md](2026-10-19-analysis-command-log-bounded-presentation-design.md)。用户于 2026-10-19 确认；本文编写时未实施，基线 HEAD `c017b28d90f2d68a094c3341a18f5ac31f5db125`。
- 版本保持 0.6.34；不安装依赖、不升级版本、不打包、不推送、不做 UU/真实 MD/Linux/HPC 操作。
- 不改变 `workflow/runner.py::_append_command_record`、命令执行、检查点、取消结果、采样、统计、科学身份、产物、报告正文、可信清单及完整校验规则。
- 256 KiB 新读取/回调；32 条完整记录/回调，空白、损坏和被省略的记录同样占预算；256 KiB 原始单条记录上限（不含换行符）。
- 单条拟展示摘要/诊断文本 8 Ki 字符；超过使用明确提示，不静默裁剪。每回调最多 16 条展示消息且最多 64 Ki 字符，路径、时间戳和提示也计数。
- 空闲约 1000 ms 轮询，积压约 25 ms 后续处理；每当前会话至多一个待执行续回调，不递归排空。
- 结束时固定文件身份和字节边界；其他 I/O 错误最多进行 3 次相隔至少 100 ms 的尝试；异常无进展 EOF 同样计数。文件消失/替换/截断明确告警后交接，不读取新文件冒充旧边界。
- 字节分帧后解码完整 UTF-8；不得给空退出码补 0。完整字段规则沿规格第 5 节。
- `commands.log` 保持完整；`analysis_live.log` 是展示派生物，明确标出未完整展示内容及完整原始路径。报告正文不经过限额处理。
- 沿用 2000 个可见文本块限制。界面旧块正常退出与原始/派生日志丢记录必须分开验证。
- 源代码、测试源、Git 和受控文档留在当前 C: 仓库；所有生成测试目录、临时文件、日志、缓存、JUnit、诊断和报告只能位于 `D:\autogmx`。只用包装器的唯一 RunName，不改机器级 TEMP/TMP，不在便携配置中嵌入 D:。
- 保留已有 `None/` 和三个历史 untracked plan，不使用 `git add .`，不删除旧失败证据、不调整权限、安全软件或 warning suppression。
- 首次失败、修正后批次、skip/warning 和未运行项分别报告；不累加重叠批次，不宣称真实科学/远端复现或整个 GUI 卡顿已解决。

---

## 文件结构与执行前读点

| 文件 | 职责 |
| --- | --- |
| 新建 `app/gui/analysis_command_log.py` | Qt-free 只读 tail、字节分帧、字段规范化、有限省略、每轮预算和固定边界结束 |
| 修改 `app/gui/main_window.py` | 当前日志会话所有权、QObject 计时器、批量呈现、一次结束交接；不重构整个页面 |
| 新建 `tests/test_analysis_command_log_v0634.py` | 分帧/字段/限额/文件变化和结束错误的实际文件回归 |
| 新建 `tests/test_analysis_command_log_gui_v0634.py` | Qt 事件循环、会话隔离、租约/批处理交接和销毁回归 |
| 按实际需要修改 `tests/test_analysis_persistent_resume_v0627.py`、`tests/test_analysis_resume_confirmation_v0627.py` | 仅让实际产生结束积压的断言等待完成；保留原状态/身份/顺序断言，不把所有结束改成宽松断言 |
| 修改 `docs/updates/v0.6.34.md`、`docs/updates/README.md` 及本文进度 | 只追加本轮实际证据和明确限制，不重写历史快照 |

`main_window.py` 基线读点：初始化 :7943–7996，日志方法 :11086–11183，batch 启动/线程完成 :11603–11880，页面销毁 :12450，resume 确认 :12483–12607，单任务启动/冻结/停止 :12608–13110，完成可信门控 :13499–13526，结束清理 :13661–13703，`has_active_work` :14013。行号仅用于定位，改动后按方法名查找。

执行者先读现有测试：`tests/conftest.py` 的 session QApplication、`test_analysis_batch_thread_affinity_v0604.py`、`test_analysis_persistent_resume_v0627.py::test_terminal_gui_handlers_persist_before_owner_release`、`test_analysis_resume_confirmation_v0627.py::test_resume_setup_failure_keeps_stop_and_resumable_state`。新的日志计时器不能使用无 QObject 上下文的工作线程 lambda；不得重演已经修复过的 Qt lifetime/测试超时清理问题。

所有下面的 Python 源码块是实施时才写入的内容，不表示本轮已创建模块、导入应用或执行测试。

## Task 1: Qt-free 有界 tail 与字段呈现

**Files:** Create `app/gui/analysis_command_log.py`、`tests/test_analysis_command_log_v0634.py`。

**Interfaces:**

- `LogLimits` 为下面的不可变常量组，可在测试中用 `dataclasses.replace` 缩小预算；生产使用默认值，不暴露配置入口。
- `LogFragment(message_id: int, text: str, begins_message: bool, ends_message: bool)`：包含已格式化时间戳和最终换行的有序文本切片。一般消息整体输出，仅单条提示自身超过整轮字符限额时分段；不得因本轮剩余空间不够而把普通消息拆散。
- `LogTurn(fragments: tuple[LogFragment, ...], bytes_read: int, records_scanned: int, messages_touched: int, chars_emitted: int, backlog: bool, finished: bool, retry_after_ms: int | None)`：本轮工作计数；messages_touched 按本轮触及的消息 ID 去重，继续上一条也算一条。chars_emitted 是含时间戳/换行的返回文本长度；额外为 Qt 行衔接预留 1 字符，GUI 的实际插入量仍须单独断言 <=render_chars。
- `CommandLogTail(path: Path, *, start_offset: int = 0, limits: LogLimits = LogLimits())`；`read_turn(*, stamp: str, now: float) -> LogTurn`；`begin_finish(*, now: float) -> None`；`close() -> None`。
- 可读属性 `phase: Literal['ACTIVE','DRAINING','CLOSED']`、`offset: int`、`finish_offset: int | None`、`buffered_bytes: int`、`pending_text_chars: int` 用于调用和预算断言；不是持久化状态或额外统计框架。`stamp` 不含分隔符，例如 `2026-10-19 12:00:00`；空字符串用于不需要时间戳的纯测试。
- 一次只持有一个读取块、一个 <=record_bytes 的未完成记录、一个已解析记录的待展示内容（最多原有摘要和诊断两条消息）。追加读取必须等待旧输入消耗；格式化前后都受单记录和展示限额约束。

- [ ] **Step 1: 写最小 RED 测试及纯测试辅助函数。** 不在测试中实现第二个 framer；只写 JSONL 构造和有界调用循环。循环到次数上限仍未结束时直接失败，不无限等待。

```python
import hashlib
import json
from dataclasses import replace
from app.gui.analysis_command_log import CommandLogTail, LogLimits

def record_bytes(**changes):
    record = {"command": ["gmx", "rmsd"], "returncode": 0,
              "timed_out": False, "stdout": "", "stderr": ""}
    record.update(changes)
    return (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")

def drain(tail, *, max_turns=20000):
    turns = []
    for index in range(max_turns):
        turn = tail.read_turn(stamp="", now=index / 10)
        turns.append(turn)
        if turn.finished:
            return turns
    raise AssertionError("tail did not finish within bounded test turns")

def test_finish_drains_many_records_without_rewriting_source(tmp_path):
    path = tmp_path / "commands.log"
    payload = b"".join(record_bytes(command=["gmx", str(i)]) for i in range(80))
    path.write_bytes(payload)
    before = hashlib.sha256(payload).hexdigest()
    tail = CommandLogTail(path)
    tail.begin_finish(now=0.0)
    turns = drain(tail)
    text = "".join(f.text for turn in turns for f in turn.fragments)
    assert len(turns) > 1
    assert sum(t.records_scanned for t in turns) == 80
    assert text.count("命令完成（退出码 0）") == 80
    assert all(t.bytes_read <= 256 * 1024 for t in turns)
    assert all(t.records_scanned <= 32 for t in turns)
    assert all(t.messages_touched <= 16 for t in turns)
    assert all(t.chars_emitted <= 64 * 1024 for t in turns)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
```

- [ ] **Step 2: 运行一次 RED，确认缺少模块/接口，而非环境或用例错误。** 本计划编写阶段不执行。包装器会退出调用 shell，每条命令在单独 exec 中运行；保留输出的精确运行目录。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t1-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','-q')
```

- [ ] **Step 3: 定义上述数据接口及默认限额。** 所有参数必须为正，render_chars 至少为 2 以预留行分隔；不添加自定义配置加载器。

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class LogLimits:
    read_bytes: int = 256 * 1024
    records: int = 32
    record_bytes: int = 256 * 1024
    message_chars: int = 8 * 1024
    messages: int = 16
    render_chars: int = 64 * 1024

    def __post_init__(self):
        if any(value <= 0 for value in vars(self).values()):
            raise ValueError("log limits must be positive")
        if self.render_chars < 2:
            raise ValueError("render_chars must reserve a line separator")
```

- [ ] **Step 4: 实现字节读取/分帧循环。** 构造时若文件存在即保存首次文件身份，避免首次轮询之前已替换的文件仍沿用旧偏移；身份捕获失败要显式提示，不能默默把不确定历史重放为当前命令。用只读 `path.open('rb')`，每轮 `seek(offset)` 与 `read(min(remaining_budget, finish_offset-offset))`；ACTIVE 未设置 finish_offset 时只用剩余预算。以 `os.fstat(handle.fileno())` 取得本次实际打开对象的 `(st_dev, st_ino)` 和大小，比较原身份/偏移；不用 mtime 作为身份，不哈希整个文件。每轮关闭文件，不持有阻止 Windows 替换的长寿命句柄。

```python
# 仅对当前有界读取块定位换行，不 split 整个新增文件。
newline = block.find(b"\n", cursor)
end = newline if newline >= 0 else len(block)
piece = block[cursor:end]
if not skipping and len(partial) + len(piece) <= limits.record_bytes:
    partial.extend(piece)
elif not skipping:
    partial.clear()
    skipping = True
# 到换行时消耗一条记录预算，处理 partial 或超限提示，再复位。
# 若本轮预算不足，保存 block 和 cursor，下轮先处理它，不再追加读取。
```

`partial` 是 bytearray、`block` 为至多 read_bytes 的 bytes、`cursor` 是块内偏移、`skipping` 为布尔；四者为 tail 的内部状态。另保存当前记录绝对起始偏移。超限一经识别只生成一次提示，后续扫描不保留原始记录；每个跨块片段只处理一次。恰好 record_bytes 的完整记录允许解析；CRLF 的 `\r` 可在完整分帧后去掉，但不能让边界计数失真。到记录/展示预算时停下来，不以文件总大小分配缓冲。

- [ ] **Step 5: 实现字段验证和原有摘要/诊断格式。** 只在完整且未超限的记录上 `decode('utf-8')` 和 `json.loads`，捕获 UnicodeError、ValueError/TypeError、RecursionError；对象类型验证后才访问字段。退出码使用下面的函数，不用 `int(value or 0)`。

```python
import re

def normalized_returncode(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("boolean returncode")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        return int(value.strip())
    raise ValueError("invalid returncode")
```

`command` 必须是字符串 list；`timed_out` 缺失可按 False，但显式值必须是 bool；stdout/stderr 是 str/None/缺失。保留原先前 5 个命令参数与多余参数的省略标记，以及非零/超时的末 12 行诊断；未知退出码也允许显示已有诊断，状态为“退出码未知”。选择诊断仍是 stderr 优先、否则 stdout。正常文本超过 message_chars 时以明确的未完整展示提示替代，安全的真实状态可保留。格式提示、超大提示均带 `str(path)` 与字节起点，额外字段不转成科学结论。

- [ ] **Step 6: 实现展示预算和结束协议。** 把时间戳、分隔符和最终换行纳入待展示文本后再算字符；返回文本最多 render_chars-1，剩余 1 字符供 GUI 与现有非命令日志衔接。普通消息本轮放不下就整条推迟，一条提示本身 >render_chars-1 才按 message_id 分片。维护至多一个解析记录的待展示内容，输出本轮有界 tuple，不先收集 32 条记录的所有文字。

```python
# 剩余字符预算控制每个返回片段，继续片段仍算本轮触及一条消息。
room = limits.render_chars - 1 - chars_emitted
part = pending_text[:room]
pending_text = pending_text[len(part):]
chars_emitted += len(part)
```

`begin_finish` 只捕获一次身份和字节边界；重复调用不移动边界。DRAINING 不读取边界后内容，尾部残片/超大未结束记录告警后结束。ACTIVE 暂无可读新字节、仅有半条记录时 backlog=False，避免 25ms 忙轮询。DRAINING 的预期 I/O 故障转换成有限错误提示；以 now 控制最多 3 次、至少 100ms 的尝试，不 sleep。只有源边界和待展示内容都处理完才返回 finished=True；`close()` 幂等清空只读状态，不碰科学文件。

- [ ] **Step 7: 添加边界用例并执行 GREEN。** 用 `replace(LogLimits(), read_bytes=17, records=1, messages=1)` 验证 UTF-8 跨块和摘要/诊断跨轮；参数化精确 256KiB/超一字节、无换行超长记录、CRLF、空白/坏 JSON/非对象/深嵌套/所有字段类型、空退出码、8Ki 字符展示边界、长提示分片（文本连接完全一致且路径不截断）。检查 buffered_bytes <=read_bytes+record_bytes；超限记录不能进入 json.loads，可在本测试局部包裹实际 json.loads 观察参数大小，不替换解析器结果。增加 ACTIVE 无新数据、start_offset 跳过历史、begin_finish 后追加内容不读入的实际文件断言。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t1-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','-q')
```

另用 `subprocess.run([sys.executable,'-c', 'import sys; import app.gui.analysis_command_log; assert not any(n.startswith("PySide6") for n in sys.modules)'], cwd=ROOT, capture_output=True, text=True, timeout=10)` 证明独立子进程中导入 Qt-free；ROOT 为测试文件父目录的父目录。继承包装器的 D: 环境，不在 pytest 主进程断言 PySide6 未加载，因为 session fixture 已可创建 QApplication。

- [ ] **Step 8: 审查并提交 Task 1。** 核对有限缓冲、循环每次必有进展/让出、异常不补成功、原始哈希不变。`git diff --check` 后只 stage 新模块和新 pure 测试，commit `fix(gui): bound analysis command log tail processing`。若 RED 是测试设计错误，先记录再修正，不把错误预期当成生产缺陷。

## Task 2: GUI 单会话调度与一次结束交接

**Files:** Modify `app/gui/main_window.py`；Create `tests/test_analysis_command_log_gui_v0634.py`。Task 1 接口不改名。

**Interfaces:**

- 页面方法 `_begin_analysis_log_run(output_dir: Path) -> int` 只建立本次 token/固定 root/清理闩锁，清除上一会话可变日志别名，不写科学状态。
- `_prepare_analysis_session_log(output_dir: Path, selection: list[str], *, append: bool=False) -> None` 为当前 root 建立 tail/派生日志，普通新运行沿用原 header；恢复使用 append=True 保留旧诊断。同一 run 不生成第二个 token。
- `_arm_analysis_log_timer(token: int, delay_ms: int) -> None`、`_refresh_analysis_command_log(token: int | None=None) -> None`、`_append_analysis_log_batch(fragments: tuple[LogFragment,...], *, token: int) -> None`。
- `_analysis_finished(token: int | None=None) -> None` 变成结束请求入口；`_finalize_analysis_log_run(token: int) -> None` 是恰好一次的旧清理执行点。`_analysis_log_run` 保存 token、root、tail、live_path、finish_requested、cleanup_started、owned_lease 和 worker_finished；该小型记录放 main_window.py，不让纯 tail 依赖 Qt 或 analysis.resume。
- 旧 `_analysis_session_log` 可保留为打开/复制按钮的当前别名；命令日志回调仅使用 run 中固定的 live_path/root，不用回调时的 `_output_dir`。owned_lease 引用同一现有租约，不申请新锁。

- [ ] **Step 1: 建立真实 Qt fixture 和有限等待函数。** 使用 `keep_qapplication_alive`；GUI 模块用 `pytest.importorskip('PySide6')` 明确标记缺依赖，不把 skip 算完成验证。不要全局 monkeypatch QTimer.singleShot，否则会掩盖续调度和哨兵。fixture 的 finally 停本测试日志计时器、等待测试拥有的线程退出后 deleteLater/processEvents，不销毁活跃线程。

```python
from PySide6.QtCore import QEventLoop, QTimer

def wait_until(app, predicate, milliseconds=5000):
    loop, tick, deadline = QEventLoop(), QTimer(), QTimer()
    tick.setInterval(5)
    deadline.setSingleShot(True)
    tick.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline.timeout.connect(loop.quit)
    try:
        tick.start()
        deadline.start(milliseconds)
        if not predicate():
            loop.exec()
        assert predicate(), "bounded Qt deadline exceeded"
    finally:
        tick.stop()
        deadline.stop()
        app.processEvents()
```

- [ ] **Step 2: 增加结束积压 RED。** fixture 构造真实 AnalysisPage、root/logs；在 prepare 之后追加 160 条命令日志，模拟本次运行产生的内容。用真实 `acquire_output_lease(root,None)` 取得租约，同时绑定页面和 run；在 begin_finish 第一轮后应仍持有租约并禁用启动，排空后才释放。不要 mock 公共可信加载器为 SUCCESS。

```python
root = tmp_path / "out"
page._begin_analysis_log_run(root)
page._prepare_analysis_session_log(root, ["rmsd"])
commands = root / "logs/commands.log"
commands.write_bytes(b"".join(record_bytes(command=["gmx", str(i)]) for i in range(160)))
lease = acquire_output_lease(root, None)
page._analysis_output_lease = lease
page._analysis_log_run.owned_lease = lease
token = page._analysis_log_run.token
page.run_button.setEnabled(False)
page._analysis_finished(token)
assert page._analysis_output_lease is lease
assert not page.run_button.isEnabled()
QTimer.singleShot(0, lambda: sentinel.append("gui-ran"))
wait_until(app, lambda: page._analysis_output_lease is None)
assert sentinel == ["gui-ran"]
assert (root / "logs/analysis_live.log").read_text(encoding="utf-8").count("命令完成（退出码 0）") == 160
```

此代码置于使用 fixture 的测试函数，`app=keep_qapplication_alive`、`sentinel=[]`；record_bytes 从 Task 1 测试模块显式 import。另记录 lease.close 次数与清理前后 owner 状态，不只断言按钮。执行一次 RED：

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t2-red-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_gui_v0634.py','-q')
```

- [ ] **Step 3: 实现会话初始化和绑定 QTimer。** 在构造函数建立空 run/token 闩锁。每个新 run 重建一个 parent=self 的 single-shot QTimer，绑定 `autogmxAnalysisLogToken` 属性，timeout 连接页面 QObject slot；先停止/断开/销毁旧 timer，旧排队信号按 sender 的 token 拒绝。正常 start 点统一调用 arm(token,1000)，不能同时保留周期轮询再叠加 singleShot 续处理。

```python
timer = QTimer(self)
timer.setSingleShot(True)
timer.setProperty("autogmxAnalysisLogToken", token)
timer.timeout.connect(self._refresh_analysis_command_log)
self._analysis_log_timer = timer
```

`_refresh_analysis_command_log` 在处理前匹配显式 token 或 sender 的固定 token，拒绝旧 run、closing、已完成 run；直接测试调用只使用当前 run。删去日志刷新中的 `_analysis_env_continuation_generation += 1`，其他环境控制增量原样保留。调用 tail.read_turn(stamp=datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S'),now=time.monotonic())；有重试延迟时按 retry_after_ms 调度，否则积压 25ms、空闲 1000ms；finished 时进入一次 finalizer，不重启 timer。

- [ ] **Step 4: 实现有界批量呈现。** 将 `LogFragment.text` 原样写入固定 live_path，一轮至多一次文件打开；失败只禁用本 run 的派生日志并显示原有失败标签，GUI 继续，不通过 `_append_analysis_log` 递归记录写入错误。用 `QTextCursor` 插入本轮内容并保持已有滚动策略和 2000 block 上限；Qt 的消息末尾换行按原 appendPlainText 的消息间分隔处理，不引入双空行或第二个时间戳。最多使用预留的 1 字符衔接非命令消息，本轮实际控件插入量同样 <=64Ki 字符。跨轮长提示用 message_id 和持有的文本 cursor 续写到同一提示，不能把期间其他日志插进路径文本。保持 `_append_analysis_log` 对其他业务日志的现有诊断职责，不把所有业务日志改成无界异步队列。

```python
text = "".join(fragment.text for fragment in fragments)
assert len(text) <= 64 * 1024 - 1
path = run.live_path
if path is not None:
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        run.live_path = None
        self._analysis_session_log = None
        self.analysis_log_path_label.setText(f"实时日志写入失败：{path}")
```

上述是固定目标的文件写入分支；Qt 分支依照 begins_message/ends_message、保留的 cursor 与现有 log 控件实现。只有单条提示自身超过可用的 render_chars-1 才跨轮，普通剩余预算不足时留下一轮；极端路径分片必须通过连接文本和 Qt 显示测试，不允许删完整路径来回避该要求。

- [ ] **Step 5: 拆分结束请求和旧清理。** 将原 `_analysis_finished` 的停止 ETA、清 worker/thread、控件恢复、租约释放和 next-batch 调度移到 `_finalize_analysis_log_run`，不重新实现科学终态。入口先锁存 finish_requested/worker_finished、固定边界，保留 run 的 owned_lease，停止普通调度；立即只执行一轮有界 read_turn，未完再 arm。无 tail 或空积压可同步完成，维持已有轻量调用兼容。

```python
if token != run.token or run.cleanup_started or run.finish_requested:
    return
run.finish_requested = True
run.worker_finished = True
if run.tail is not None:
    run.tail.begin_finish(now=time.monotonic())
if run.tail is None:
    self._finalize_analysis_log_run(token)
else:
    self._refresh_analysis_command_log(token)
```

重复入口在 finish_requested 已设时直接返回，已有单次调度继续工作，不再额外做一轮刷新。finalizer 以 cleanup_started 在副作用前锁存，先停止 timer/关闭只读 tail，恢复原旧清理和批处理分支；只释放自己持有的同一个租约。若现有 lease.close 自身失败，保留错误/所有权信息，不吞错、删锁或另换权限；本轮只保证日志错误不会无限拖住正常租约，不认证旧所有权异常已修复。

- [ ] **Step 6: 逐入口接入，保留现有信任与停止顺序。** 不用新线程 lambda 转发终态。单项 QThread 在准备时绑定同名 token 属性；原 page slot 从 sender 获取固定值，仍在 GUI 线程。batch 原 `_batch_thread_finished` 的 generation/dataset/thread 检查保持，调用结束请求时显式传该线程 token。

| 入口 | 必需调整与不变条件 |
| --- | --- |
| `_run` / `_start_next_batch_job` | 确定输出根后、prepare 前开始 run，绑定工作线程；原输入预检/请求冻结顺序不变 |
| `_confirm_resume_preview_action` | 用户已确认后先建立无写入 run 身份并清除旧日志别名；取得原租约后 append=True 建立当前日志，才持久化本次 resume 日志；inspection 阶段不新建文件、不写入未取得租约的旧目录 |
| resume 可失败的 worker/thread 准备 | 在 wiring 前已有 token。lease 取得后由当前 run 记录所有权，即使页面尚未 stage 也不得丢失；原 fallible prepare、persist、clear_stop、confirm、launch 的科学顺序不变 |
| resume except | 已启动继续沿原安全停止回调所有权。未启动且租约已交给 run 时只请求结束，不再在返回后无条件 close/清空 page 租约；尚未转移给 run 的局部 lease 才局部 close |
| `_on_single_freeze_failed` / early cancelled `_start_frozen_single_analysis` | 科学终态按原规则先完成；将原立即 close/清空 lease 的部分归入同一结束清理，避免排空前释放；不增加第二次 cancelled/failed 科学通知 |
| `_on_single_request_frozen`、`_stop_analysis`、构建 snapshot/lease 的失败 | 所有结束请求都显式绑定当前 run；没有日志/租约时能立即且仅一次清理，不让旧回调结束新运行 |
| `_run`、`_start_next_batch_job`、resume/preview 入口与 `has_active_work` | DRAINING 视为当前展示工作占用，禁止另起分析/下一批；不要只依赖按钮禁用或 `_thread is not None` |
| 页面销毁 | timer 的 QObject 生命周期和 token 双重保护；只清理纯 Python run 数据，不能访问已销毁 widget。worker_finished 且尚未完成清理的 run 可释放其正常 owned_lease；活跃线程仍按既有停止/等待规则保留所有权，不强制 terminate |

对销毁后的清理使用不捕获 QWidget 的 run 数据清理函数/静态函数，destroyed 回调不得再次调用 GUI finalizer。Task 3 覆盖强制销毁与正常 close 的不同语义。`_on_done` 公共可信加载、state.json 写入、失败和取消接收逻辑保持原门控，不能顺便后台化。

- [ ] **Step 7: 完成 GREEN 和小范围邻近覆盖。** 新增正常/无文件/空积压同步结束、160 条积压、重复结束、下一批仅在最后一条后一次调度、mutable `_output_dir` 不影响固定 root、旧 timer/旧 thread token 拒绝的测试。日志信号线程亲和必须是真正 QObject/事件循环验证，而非只查源码字串。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t2-green-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','tests/test_analysis_command_log_gui_v0634.py','tests/test_analysis_worker_lifetime_v0529.py','tests/test_analysis_batch_thread_affinity_v0604.py','-q')
```

- [ ] **Step 8: 审查并提交 Task 2。** 核对两条完成边界（原科学门控先执行、日志尾部后交接），没有改科学成功条件；没有尚未结束的 QThread 被 clear/delete。只 stage main_window、新 GUI 测试和 Task 1 必要小修，`git diff --check`；commit `fix(gui): drain analysis logs before session cleanup`。

## Task 3: 故障、迟到回调与既有恢复语义回归

**Files:** Modify 两份新测试；必要时最小修正 `app/gui/analysis_command_log.py`、`app/gui/main_window.py` 及上述两个旧 resume 测试。不改公共 resume/runner/可信加载实现。

**Interfaces:** 消费 Task 1 的 read_turn/begin_finish/LogTurn 计数，Task 2 的 run token、timer 和一次 finalizer。预期文件错误仅在测试拥有的精确路径上注入；不用 chmod、权限更改、杀用户进程或生产 test_mode。

- [ ] **Step 1: 添加实际截断/替换与固定边界用例。** 在 ACTIVE 先读半条，然后用测试自己拥有的文件 truncate/replace，断言一次变化提示、旧 partial 清空、只读新文件从 0 开始。DRAINING 先捕获边界再替换/截断/删除，断言告警并终止，不把新文件内容当旧结果。另捕获后追加合法记录，断言只显示捕获前记录；所有主动写入都由测试动作执行，reader 不写。

```python
def test_final_boundary_does_not_follow_later_appends(tmp_path):
    path = tmp_path / "commands.log"
    first = record_bytes(command=["gmx", "before"])
    later = record_bytes(command=["gmx", "after"])
    path.write_bytes(first)
    tail = CommandLogTail(path)
    tail.begin_finish(now=0.0)
    with path.open("ab") as handle:
        handle.write(later)
    text = "".join(f.text for t in drain(tail) for f in t.fragments)
    assert "gmx before" in text and "gmx after" not in text
    assert path.read_bytes() == first + later
```

- [ ] **Step 2: 添加有限错误/时钟测试。** 仅对 path.open 的 reader 路径注入 PermissionError；使用真实文件对象的受控 wrapper 模拟 read 返回 b'' 而 fstat 边界未到的异常 EOF。记下尝试时间，断言三次且相距 >=0.1s，now 尚未到期不再 open；最后有路径提示、finished=True、pending state 清空。真实 missing 文件与 begin_finish 前从未创建区分提示，不伪装工作线程失败。

```python
assert attempts == [0.0, 0.1, 0.2]
assert final_turn.finished
assert "commands.log" in rendered
assert tail.phase == "CLOSED"
```

其中 attempts 由测试 open wrapper 记录传入的测试 now；按 0.0、0.05、0.1、0.15、0.2 调用 read_turn，若提示仍需下一轮显示则再有限 drain，不能 sleep 或循环到成功而不验尝试次数。并测错误后读取恢复的 ACTIVE 路径不刷屏。

- [ ] **Step 3: 添加 Qt 错误与退出所有权测试。** 参数化 reader 不可读、live_log 写入失败、最终半条、超大尾条、page 强制 deleteLater，以及正常关闭 guard；每个场景检查原 lease.close 恰一次、提示不改科学 completed/failed/cancelled、没有旧 timer 写入新目录。对强制销毁使用 `QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)` 和 weakref/Qt valid 检查，不在已销毁对象上读字段；租约观察保存在测试的 Python spy 中。活跃线程的关闭规则不得用该 spy 绕过。

```python
token = page._analysis_log_run.token
page._analysis_finished(token)
page._analysis_finished(token)
wait_until(app, lambda: len(close_calls) == 1)
page._analysis_finished(token)
app.processEvents()
assert len(close_calls) == 1
```

close_calls 来自包裹真实 lease.close 的 spy，不能 mock 成不释放。batch next-job spy 验证调用时派生日志已含最后一条；`_start_next_batch_job` 真正启动另一个受控短 worker 的案例另测根/线程身份。

- [ ] **Step 4: 加入真正 QThread 迟到事件及恢复失败回归。** 使用现有 Signal/Slot 小 QObject worker，只发受控结束消息，不运行 GROMACS；QObject 终态接收和 thread.finished 都记录 QThread.currentThread()==page.thread()。旧线程的 token/generation/dataset 对新 run 无效。线程需要 finite wait(3000)；若超时必须保留 page/worker/thread/relay 强引用至真正 finished，报告失败，不销毁运行中的 QThread 或 terminate。沿用现有 Qt 测试保留策略，不再新增全局 timer patch。

扩展现有 `test_terminal_gui_handlers_persist_before_owner_release`：仅新增一个 backlog 变体，prepare 后写入日志，先观察原可信门控/状态写入，再等待真实 lease 释放。扩展 `test_resume_setup_failure_keeps_stop_and_resumable_state` 的 thread_start/thread_start_noop：日志有积压时断言排空前租约还在、stop marker 和 running→cancelled 历史原样保留，之后安全释放；无积压原断言仍可同步通过。不能为了异步新增宽松的“状态可以是任意值”。

- [ ] **Step 5: 记录新故障矩阵首轮，再做最小修正后验证。** 原功能已正确的案例可直接通过，不强造 RED。首次失败若是不可达测试安排或 spy 错误先单列，不归为生产 bug；若暴露公共所有权/科学状态缺陷超出日志接入，停止扩展并请求新范围，不能在 tail 层补造成功或删锁。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t3-first-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','tests/test_analysis_command_log_gui_v0634.py','tests/test_analysis_persistent_resume_v0627.py','tests/test_analysis_resume_confirmation_v0627.py','-q')
```

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t3-verified-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','tests/test_analysis_command_log_gui_v0634.py','tests/test_analysis_persistent_resume_v0627.py','tests/test_analysis_resume_confirmation_v0627.py','-q')
```

第二条只用于已做有依据的代码/测试修正；首轮全部通过且无修正就不重复运行来制造第二份 GREEN。禁止原样反复重试权限拒绝。

- [ ] **Step 6: 审查并提交 Task 3。** 核对例外仍保留原始路径、reader 不写原始文件、DRAINING 有进展或有限失败、真实租约释放一次、业务终态不变。精准 stage 实际变动文件，`git diff --check`；commit `test: cover analysis log drain failures and stale sessions`。

## Task 4: 邻近整体验收与证据交付

执行实绩（2026-10-19）：设计确认、计划编写与 Tasks 1–3 源码/测试实现已完成；Task 4 定向响应证据 74 passed，真实 Qt 轮次/插入/心跳与 2000 blocks 已记录，测试提交 `30eb5ee`。指定十一文件批次已执行但无最终 JUnit/汇总；六节点诊断 5 failed / 1 passed，进程异常退出。完整相邻稳定性、最终整合审查与接受均 **未验证/未完成**。本机报告 `D:/autogmx/reports/AutoGMX-v0.6.34-bounded-analysis-log-20261019-181227-6cb61a343c814640a79d89a20958c5c0.md`，SHA256 `B25A345C6CBFD129D846598AD8D1374C8655B834B92FA0CD68EB6E1997CDA70A`（复审补入逐批证据表）。真实科学/远端/全仓运行未做。以下步骤原始清单保留；已执行的 Step 1–4 由此实绩说明，Step 5 的最终独立审查尚未完成。

**Files:** Modify `docs/updates/v0.6.34.md`、`docs/updates/README.md`、本文进度；必要时仅补两份新日志测试中的响应记录。生成报告仅 `D:\autogmx\reports`。本任务不因旧警告/权限债务扩大修复。

**Interfaces:** 消费 Tasks 1–3 的实际 commit/JUnit/run.json。源代码不应为了本任务“统计更好看”而改验收标准。

- [x] **Step 1: 在受控 GUI 测试中准备响应证据记录。** 用 160 条摘要、小记录 burst 和单条 >256KiB 日志，记录每轮 counters、Qt 哨兵插入位置和总排空时间；允许输出到该 pytest run 的 tmp_path。增加 >2000 可见块案例时断言派生日志完整、GUI 保持 block cap，不能要求控件无限保留历史。报告本机观测值而非硬编码“提速多少”；不为此在主进程执行旧版无界 reader，也不把回调字节预算说成慢盘/同步可信校验的硬实时保证。

```python
assert all(t.bytes_read <= limits.read_bytes for t in turns)
assert all(t.records_scanned <= limits.records for t in turns)
assert all(t.chars_emitted <= limits.render_chars for t in turns)
assert heartbeat_before_cleanup
assert live_log_messages == produced_messages
assert page.log.document().maximumBlockCount() == 2000
```

这些计数分别由 Task 1 返回值与 Task 2 真 Qt 集成记录，不能仅 mock counters 自证。优先在 Tasks 1–3 的用例中已有记录；若缺少案例或实际 Qt 插入字符统计，先补入两份新测试并定向运行，再形成下一步最终覆盖批次。不添加生产计时框架；补测有变更时执行下面的定向命令，通过并审查后精准提交这两份测试，commit `test: record bounded log responsiveness evidence`；若无需修改则不重复运行/提交。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t4-metrics-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','tests/test_analysis_command_log_gui_v0634.py','-q')
```

- [x] **Step 2: 执行一次明确范围的邻近覆盖。** 该批不是全仓门禁，缺 pypdf 等 skip 必须如实保留；如果遇到权限拒绝不换安全配置、排除失败节点或重复原样运行。

```powershell
& 'D:\autogmx\scripts\Run-AutoGMXTests.ps1' -RunName ('log-t4-covering-'+[guid]::NewGuid().ToString('N')) -TestArguments @('tests/test_analysis_command_log_v0634.py','tests/test_analysis_command_log_gui_v0634.py','tests/test_analysis_worker_lifetime_v0529.py','tests/test_analysis_batch_thread_affinity_v0604.py','tests/test_analysis_persistent_resume_v0627.py','tests/test_analysis_resume_confirmation_v0627.py','tests/test_analysis_resume_gui_v0627.py','tests/test_selected_residue_analysis_gui_v0601.py','tests/test_analysis_environment_v0525.py','tests/test_analysis_combined_publication_gui_v0634.py','tests/test_analysis_trust_standalone_v0614.py','-q')
```

- [x] **Step 3: 创建唯一的新验收报告，不覆盖旧调查。** 以下命令仅返回路径，随后使用 apply_patch 创建实际文件。

```powershell
$report = Join-Path 'D:\autogmx\reports' ('AutoGMX-v0.6.34-bounded-analysis-log-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N')+'.md')
if (Test-Path -LiteralPath $report) { throw 'Refuse overwrite' }
$report
```

报告逐批列出实际代码 commit、wrapper 运行路径、原 RED/故障首轮及修正后结果、JUnit counts/time、run.json exit、warnings/skips/reason、源日志哈希不变与终态/租约断言、未完成事项。按实际输出设置 `$runRoot` 为本次 wrapper 明示的精确 D: tests 子目录，再读取结果，不能猜目录或从最后一行推断通过数。

```powershell
if (-not $runRoot.StartsWith('D:\autogmx\tests\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Unexpected run root' }
[xml]$junit = Get-Content -LiteralPath (Join-Path $runRoot 'results.xml') -Raw
$junit.testsuites.testsuite | Select-Object tests,failures,errors,skipped,time
Get-Content -LiteralPath (Join-Path $runRoot 'run.json') -Raw
Get-FileHash -LiteralPath $report -Algorithm SHA256
```

报告明确保留：同步可信校验仍在 GUI、慢盘可能阻塞同步小读取、历史满 CPU 根因未复现、旧权限/PDF/科学平台限制没有借本轮关闭。不相加 523/14 等既往重叠批次，不宣称新全仓通过。

- [x] **Step 4: 更新版本说明与计划实绩。** 在 v0.6.34.md 和 updates 索引追加本轮时间/范围、实际验证、报告路径/hash及已知限制；版本号不变，不改写旧 dated 快照。本文勾选必须对应已执行证据；把“设计确认/计划完成/源码实现/定向验证/真实运行未做”分别描述。

- [ ] **Step 5: 最终自审、任务审查与文档提交。** 对照下表逐项检验，不以旧组合发布接受结论替代本轮日志实现审查；若选择子代理执行，按 subagent-driven-development 的逐任务规格/质量审查后再接受。只 stage 这三份实绩文档，`git diff --check`；commit `docs: record bounded analysis log validation and limits`，读回 HEAD/status。不推送、不打包。

## 规格覆盖与计划自审

| 批准规格 | 计划覆盖 |
| --- | --- |
| 增量读取事实、原有 2000 blocks、不虚报历史根因 | Global Constraints；Tasks 1、4 |
| 最小 Qt-free helper、不新线程/缓存信任结论 | Task 1 接口、Task 2 timer 与原完成门控 |
| 读取/扫描/解析/展示/队列同时有限 | Task 1 Steps 3–7、Task 2 Step 4 |
| 中文跨块、CRLF、异常 JSON/字段、空退出码 | Task 1 Steps 4、5、7 |
| 超大记录跳过、长路径完整、原始日志/报告不变 | Task 1 Steps 4–7、Task 2 Step 4、Task 4 |
| 文件身份/截断/替换/固定结束边界/半条尾部 | Task 1 Step 6、Task 3 Steps 1–2 |
| 有限 I/O 尝试、派生日志失败不影响科学状态 | Task 3 Steps 2–3 |
| 结束先排空、租约与 next-job 恰一次、启动/恢复失败 | Task 2 Steps 5–7、Task 3 Steps 3–4 |
| 独立 log token、拒绝陈旧根/线程/回调、销毁 | Task 2 Steps 3、6；Task 3 Steps 3–4 |
| 环境令牌不被刷新修改、可信门控保留 | Task 2 Step 3/6、Task 3、Task 4 邻近覆盖 |
| D: 路由、证据分批、不扩大部署/科学验证声明 | 全局约束、每条测试命令、Task 4 |

计划自审已检查规格覆盖、占位和类型/名称一致性：CommandLogTail/read_turn/begin_finish、LogTurn 字段、token 方法在后续任务同名；Qt-free 导入在独立子进程验证，避免 session QApplication 造成错误预期；重复结束的代码闩锁与文字一致；恢复 except 不再假设结束同步完成；空退出码与真实 runner 停止失败兼容。自审补明了首次轮询之前的文件身份变化、Qt 行衔接字符的预算预留，以及先准备响应统计用例再执行最终覆盖的顺序。所有“Expected/断言”均为实施时的预期，不是已观察结果。

## 执行交接

1. 逐任务子代理实施与规格/质量审查（推荐）：用户选择后才加载本机 `subagent-driven-development`，每任务独立实施并审查，不并行修改同一 main_window.py。
2. 当前会话逐项实施并设检查点：使用 executing-plans；本会话目录未提供该技能时须如实说明，按本文 TDD/提交/验证顺序直接执行，不伪称加载了缺失技能。

当前只完成计划编写与自审；执行选择前不启动子代理、不修改生产或测试源码、不运行用例。源仓库和历史 untracked 文件保持原位。

## 2026-10-26 最终修正执行追加（保留以上历史快照）

最终整合审查指出的 FI-I1–FI-I5 已在唯一合并修正波实现，提交 `9e871fac4b0ab487b0741e356df828cf532208ca`。生产仅两份允许模块：无效转义 Unicode 在 pending 前明确告警省略并继续、Qt cursor anchor 使用一致 UTF-16 坐标。测试保留原科学/状态/停止/可信/租约断言，修正历史 EOF 后 append、QObject controlled producer sender/property、bounded finally cleanup与构造前自动 probe 隔离。没有 global timer patch、生产 gate 放宽或手工设置 worker_finished。

- [x] 当前源码实现与 isolated RED：13 tests，9 failed/4 passed，正常 exit 1；仅真正错误用例要求 RED。
- [x] changed-code focused：102 tests，99 passed/3 failed，正常 exit 1；三项为新增 raw-audit 在注入 reader fault 仍生效时读取的夹具错误，证据保留。修正后 changed-fixture 14 passed，正常 exit 0。
- [x] 唯一最终十一文件未过滤覆盖：340 tests / 339 passed / 1 failed / 0 errors / 0 skipped，2 warnings；JUnit 591.237s，正常 exit 1。所有五项 scoped 相关用例通过；独立 gate 非绿色。
- [x] 自审、diff check、explicit source/test commit 与新的唯一 D: evidence addendum；三份获准状态文档追加当前证据。
- [ ] 控制器 scoped 独立复审、最终接受；此勾选不由实施者自批。

[新 final-fix addendum](D:/autogmx/reports/AutoGMX-v0.6.34-bounded-analysis-log-final-fix-20261026-164612-bc67d5b7d1d04db2a0c6f6c7d5c68791.md)，SHA256 `DCC247B1F456A1309EE94DBFEA4392B030821C3DB25D281D1F5AEDB82481F173`；链接原历史验收报告/hash、完整逐批 ledger与 final review，未改写旧快照或相加重叠批次。

最终唯一失败 `test_missing_required_report_rejects_and_restores_bundle[MD_analysis_report.pdf]` 在初始 setup 写 `analysis_sampling.json` 遇实际 Errno13，早于 incomplete-report/PDF 删除注入；不属于新增日志 traceback或已证明 PDF 依赖错误。未改变权限/安全、未绕过/skip/重跑，根因未知。两条 MDAnalysis XTCReader destructor warnings保留。旧 native exits、权限/PDF/科学平台限制、慢盘与 GUI 同步可信校验未因此关闭；版本 0.6.34、不打包/推送/真实科学或远端运行。四个原始 untracked 路径原位保留。
