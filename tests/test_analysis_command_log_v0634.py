import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from app.gui.analysis_command_log import CommandLogTail, LogLimits


def record_bytes(**changes):
    record = {
        "command": ["gmx", "rmsd"], "returncode": 0,
        "timed_out": False, "stdout": "", "stderr": "",
    }
    record.update(changes)
    return (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")


def drain(tail, *, max_turns=20000):
    turns = []
    for index in range(max_turns):
        turn = tail.read_turn(stamp="", now=index / 10)
        turns.append(turn)
        assert 0 <= tail.buffered_bytes <= tail.limits.read_bytes + tail.limits.record_bytes
        if turn.finished:
            return turns
    raise AssertionError("tail did not finish within bounded test turns")


def rendered(turns):
    return "".join(fragment.text for turn in turns for fragment in turn.fragments)


def assert_bounded(turns, limits):
    assert all(turn.bytes_read <= limits.read_bytes for turn in turns)
    assert all(turn.records_scanned <= limits.records for turn in turns)
    assert all(turn.messages_touched <= limits.messages for turn in turns)
    assert all(turn.chars_emitted <= limits.render_chars - 1 for turn in turns)
    assert all(sum(len(f.text) for f in turn.fragments) == turn.chars_emitted for turn in turns)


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


def test_burst_and_oversize_turn_metrics_are_bounded(tmp_path):
    path = tmp_path / "commands.log"
    payload = b"".join(record_bytes(command=["gmx", str(i)]) for i in range(160))
    payload += b"x" * (256 * 1024 + 1) + b"\n"
    path.write_bytes(payload)
    source_hash = hashlib.sha256(payload).hexdigest()
    tail = CommandLogTail(path)
    tail.begin_finish(now=0.0)
    started = time.perf_counter()
    turns = drain(tail)
    elapsed = time.perf_counter() - started
    assert_bounded(turns, tail.limits)
    assert sum(turn.records_scanned for turn in turns) == 161
    assert rendered(turns).count("命令完成（退出码 0）") == 160
    assert rendered(turns).count("超大命令记录未完整展示") == 1
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source_hash
    (tmp_path / "tail-metrics.json").write_text(json.dumps({
        "turns": len(turns), "elapsed_seconds": elapsed,
        "bytes_read": [turn.bytes_read for turn in turns],
        "records_scanned": [turn.records_scanned for turn in turns],
        "chars_emitted": [turn.chars_emitted for turn in turns],
        "source_sha256": source_hash,
    }, indent=2), encoding="utf-8")


def test_small_blocks_utf8_crlf_and_two_messages_across_turns(tmp_path):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(command=["中文", "rmsd"], returncode=2, stderr="一\n二\n三").replace(b"\n", b"\r\n"))
    limits = replace(LogLimits(), read_bytes=17, records=1, messages=1, render_chars=80)
    tail = CommandLogTail(path, limits=limits)
    tail.begin_finish(now=0)
    turns = drain(tail)
    text = rendered(turns)
    assert "命令完成（退出码 2）：中文 rmsd\n" in text
    assert "命令诊断：\n一\n二\n三\n" in text
    assert sum(t.records_scanned for t in turns) == 1
    assert_bounded(turns, limits)


@pytest.mark.parametrize("extra,oversize", [(0, False), (1, True)])
@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_exact_raw_record_limit_and_crlf(tmp_path, monkeypatch, extra, oversize, newline):
    path = tmp_path / "commands.log"
    base = record_bytes()[:-1]
    limit = 256 * 1024
    # JSON whitespace is legal and lets the raw record reach the exact boundary.
    raw = base + b" " * (limit + extra - len(base) - (newline == b"\r\n")) + newline
    path.write_bytes(raw)
    import app.gui.analysis_command_log as module
    seen = []
    original = module.json.loads

    def checked_loads(value):
        seen.append(len(value))
        assert len(value.encode("utf-8")) <= limit
        return original(value)

    monkeypatch.setattr(module.json, "loads", checked_loads)
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    turns = drain(tail)
    assert ("超大命令记录未完整展示" in rendered(turns)) is oversize
    assert seen == ([] if oversize else [limit - (newline == b"\r\n")])
    assert_bounded(turns, LogLimits())


def test_oversize_unterminated_record_finishes_with_warning(tmp_path, monkeypatch):
    path = tmp_path / "commands.log"
    path.write_bytes(b"x" * (256 * 1024 + 1))
    import app.gui.analysis_command_log as module
    monkeypatch.setattr(module.json, "loads", lambda _: pytest.fail("oversize reached parser"))
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    turns = drain(tail)
    assert "尾部记录未完整写入" in rendered(turns)
    assert str(path) in rendered(turns)
    assert_bounded(turns, LogLimits())


@pytest.mark.parametrize("raw", [
    b" ", b"{bad}", b"[]", b"\xff", b"[" * 300 + b"0" + b"]" * 300,
    record_bytes(command="gmx")[:-1], record_bytes(command=[1])[:-1],
    record_bytes(returncode=True)[:-1], record_bytes(returncode=1.5)[:-1],
    record_bytes(returncode="1.5")[:-1], record_bytes(timed_out=1)[:-1],
    record_bytes(stdout=[])[:-1], record_bytes(stderr={})[:-1],
])
def test_invalid_records_are_bounded_and_do_not_stop_next_record(tmp_path, raw):
    path = tmp_path / "commands.log"
    path.write_bytes(raw + b"\n" + record_bytes())
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    turns = drain(tail)
    text = rendered(turns)
    assert text.count("命令完成（退出码 0）") == 1
    if raw == b" ":
        assert "命令记录格式无效" not in text
    else:
        assert "命令记录格式无效" in text
    assert sum(t.records_scanned for t in turns) == 2


@pytest.mark.parametrize("value,status", [
    (None, "退出码未知"), ("+2", "退出码 2"), (" -3 ", "退出码 -3"),
    (0, "退出码 0"),
])
def test_returncode_states_and_diagnostics(tmp_path, value, status):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(returncode=value, stderr="\n".join(str(i) for i in range(20))))
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    text = rendered(drain(tail))
    assert f"命令完成（{status}）" in text
    assert ("命令诊断" in text) is (value != 0)
    if value != 0:
        assert "命令诊断：\n8\n" in text
        assert "\n19\n" in text


@pytest.mark.parametrize("field", ["command", "stdout", "stderr"])
@pytest.mark.parametrize("surrogate", ["\ud800", "\udfff"])
def test_escaped_surrogates_are_explicit_notices_and_preserve_next_unicode(tmp_path, field, surrogate):
    path = tmp_path / "commands.log"
    invalid = {"command": ["gmx", surrogate]} if field == "command" else {field: surrogate}
    raw = json.dumps({"command": ["gmx"], "returncode": 2, **invalid}).encode("ascii") + b"\n"
    payload = raw + record_bytes(command=["gmx", "valid-😀"], returncode=2, stderr="detail-😀")
    path.write_bytes(payload)
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    turns = drain(tail)
    text = rendered(turns)
    text.encode("utf-8", errors="strict")
    assert text.count("Unicode") == 1
    assert str(path) in text and "字节偏移 0" in text
    assert "gmx valid-😀" in text and "detail-😀" in text
    assert tail.phase == "CLOSED" and turns[-1].finished
    assert path.read_bytes() == payload
    assert_bounded(turns, tail.limits)


def test_long_summary_and_diagnostic_have_explicit_source_hints(tmp_path):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(command=["x" * 8200], returncode=2, stderr="y" * 8200))
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    text = rendered(drain(tail))
    assert "命令摘要未完整展示（退出码 2）" in text
    assert "命令诊断未完整展示" in text
    assert text.count(str(path)) == 2
    assert "y" * 100 not in text


def test_long_hint_fragments_keep_text_and_path(tmp_path):
    directory = tmp_path / ("p" * 100)
    directory.mkdir()
    path = directory / "commands.log"
    path.write_bytes(b"{bad}\n")
    limits = replace(LogLimits(), render_chars=32)
    tail = CommandLogTail(path, limits=limits)
    tail.begin_finish(now=0)
    turns = drain(tail)
    fragments = [f for t in turns for f in t.fragments]
    assert len(fragments) > 1
    assert len({f.message_id for f in fragments}) == 1
    assert fragments[0].begins_message and fragments[-1].ends_message
    assert not any(f.ends_message for f in fragments[:-1])
    assert str(path) in rendered(turns)
    assert_bounded(turns, limits)


def test_fitting_warning_waits_for_next_turn_after_summary(tmp_path):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(returncode=2, stderr="x" * 100))
    stamp = "2026-10-19 12:00:00"
    summary = f"{stamp}  命令完成（退出码 2）：gmx rmsd\n"
    warning = f"{stamp}  命令诊断未完整展示；完整原始日志：{path}；字节偏移 0\n"
    cap = len(summary) + len(warning) - 1
    assert len(warning) <= cap < len(summary) + len(warning)
    limits = replace(LogLimits(), message_chars=64, render_chars=cap + 1)
    tail = CommandLogTail(path, limits=limits)
    tail.begin_finish(now=0)

    first = tail.read_turn(stamp=stamp, now=0)
    second = tail.read_turn(stamp=stamp, now=0.1)

    assert first.fragments == (first.fragments[0],)
    assert first.fragments[0].text == summary
    assert first.fragments[0].begins_message and first.fragments[0].ends_message
    assert second.fragments == (second.fragments[0],)
    assert second.fragments[0].text == warning
    assert second.fragments[0].begins_message and second.fragments[0].ends_message
    assert second.fragments[0].message_id != first.fragments[0].message_id
    assert second.finished
    assert_bounded([first, second], limits)


def test_active_idle_partial_and_finish_boundary(tmp_path):
    path = tmp_path / "commands.log"
    first = record_bytes()
    path.write_bytes(b"history\n" + first[:-1])
    tail = CommandLogTail(path, start_offset=len(b"history\n"))
    idle = tail.read_turn(stamp="", now=0)
    assert not idle.backlog and idle.records_scanned == 0
    assert tail.buffered_bytes == len(first) - 1
    with path.open("ab") as handle:
        handle.write(b"\n")
    tail.begin_finish(now=1)
    tail.begin_finish(now=2)
    boundary = tail.finish_offset
    with path.open("ab") as handle:
        handle.write(record_bytes(command=["after-boundary"]))
    text = rendered(drain(tail))
    assert text.count("命令完成（退出码 0）") == 1
    assert "after-boundary" not in text and "history" not in text
    assert boundary == len(b"history\n") + len(first)


def test_active_append_finishes_utf8_only_after_newline(tmp_path):
    path = tmp_path / "commands.log"
    payload = record_bytes(command=["测试"])
    split = payload.index("测".encode("utf-8")) + 1
    path.write_bytes(payload[:split])
    tail = CommandLogTail(path)
    first = tail.read_turn(stamp="", now=0)
    assert first.fragments == () and not first.backlog
    with path.open("ab") as handle:
        handle.write(payload[split:])
    second = tail.read_turn(stamp="", now=1)
    assert "命令完成（退出码 0）：测试" in rendered([second])
    assert tail.phase == "ACTIVE"


def test_active_truncation_warns_and_reads_new_file(tmp_path):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(command=["old"]))
    tail = CommandLogTail(path)
    assert "old" in rendered([tail.read_turn(stamp="", now=0)])
    # Same-size in-place changes are deliberately not detected; force visible truncation.
    path.write_bytes(record_bytes(command=["new"])[:20])
    warning = tail.read_turn(stamp="", now=1)
    assert "已替换或截断" in rendered([warning])
    assert "new" not in rendered([warning])
    path.write_bytes(record_bytes(command=["new"]))
    text = rendered([tail.read_turn(stamp="", now=2)])
    assert "new" in text


@pytest.mark.parametrize("change", ["truncate", "replace"])
def test_active_change_discards_partial_before_new_file(tmp_path, change):
    path = tmp_path / "commands.log"
    old = record_bytes(command=["old", "partial"])
    path.write_bytes(old[:-1])
    tail = CommandLogTail(path)
    assert tail.read_turn(stamp="", now=0).fragments == ()
    assert tail.buffered_bytes == len(old) - 1
    fresh = record_bytes(command=["new", change])
    if change == "replace":
        replacement = tmp_path / "replacement.log"
        replacement.write_bytes(fresh)
        os.replace(replacement, path)
    else:
        # Make the truncation visible even on file systems with reused inode values.
        path.write_bytes(fresh[:1])
    warning = tail.read_turn(stamp="", now=1)
    assert rendered([warning]).count("已替换或截断") == 1
    assert tail.buffered_bytes == 0
    if change == "truncate":
        path.write_bytes(fresh)
    new_turn = tail.read_turn(stamp="", now=2)
    text = rendered([new_turn])
    assert f"new {change}" in text
    assert "old partial" not in text
    assert rendered([tail.read_turn(stamp="", now=3)]) == ""


def test_final_boundary_does_not_follow_later_appends(tmp_path):
    path = tmp_path / "commands.log"
    first = record_bytes(command=["gmx", "before"])
    later = record_bytes(command=["gmx", "after"])
    path.write_bytes(first)
    tail = CommandLogTail(path)
    tail.begin_finish(now=0.0)
    with path.open("ab") as handle:
        handle.write(later)
    text = rendered(drain(tail))
    assert "gmx before" in text and "gmx after" not in text
    assert path.read_bytes() == first + later


@pytest.mark.parametrize("change", ["truncate", "replace", "delete"])
def test_draining_change_ends_without_reading_new_content(tmp_path, change):
    path = tmp_path / "commands.log"
    first = record_bytes(command=["gmx", "original" * 40])
    path.write_bytes(first)
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    if change == "replace":
        replacement = tmp_path / "replacement.log"
        replacement.write_bytes(record_bytes(command=["gmx", "replacement"]))
        os.replace(replacement, path)
    elif change == "truncate":
        path.write_bytes(record_bytes(command=["gmx", "new"]))
    else:
        path.unlink()
    turns = drain(tail)
    text = rendered(turns)
    assert text.count("无法完整展示") == 1
    assert str(path) in text
    assert "命令完成" not in text
    assert turns[-1].finished and tail.phase == "CLOSED"


def test_finish_replacement_warns_and_does_not_read_replacement(tmp_path):
    path = tmp_path / "commands.log"
    replacement = tmp_path / "replacement.log"
    path.write_bytes(record_bytes(command=["old"]))
    replacement.write_bytes(record_bytes(command=["new"]))
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    os.replace(replacement, path)
    text = rendered(drain(tail))
    assert "无法完整展示" in text and str(path) in text
    assert "new" not in text


def test_replacement_before_first_poll_is_detected(tmp_path):
    path = tmp_path / "commands.log"
    replacement = tmp_path / "replacement.log"
    path.write_bytes(record_bytes(command=["old"]))
    tail = CommandLogTail(path, start_offset=path.stat().st_size)
    replacement.write_bytes(record_bytes(command=["new"]))
    os.replace(replacement, path)
    first = tail.read_turn(stamp="", now=0)
    assert "已替换或截断" in rendered([first])
    assert "new" not in rendered([first])
    second = tail.read_turn(stamp="", now=1)
    assert "new" in rendered([second])


def test_missing_file_finishes_without_spinning(tmp_path):
    tail = CommandLogTail(tmp_path / "missing.log")
    idle = tail.read_turn(stamp="", now=0)
    assert not idle.backlog and not idle.finished
    tail.begin_finish(now=1)
    done = tail.read_turn(stamp="", now=1)
    assert done.finished and tail.phase == "CLOSED"
    tail.close()


def test_finish_io_failure_has_three_spaced_attempts(tmp_path, monkeypatch):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes())
    tail = CommandLogTail(path)
    original_open = Path.open
    attempts = []

    def unavailable(self, *args, **kwargs):
        if self == path:
            attempts.append(True)
            raise OSError("synthetic read failure")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unavailable)
    tail.begin_finish(now=0)
    first = tail.read_turn(stamp="", now=0.05)
    assert len(attempts) == 1 and not first.finished
    assert first.retry_after_ms is not None
    second = tail.read_turn(stamp="", now=0.1)
    assert len(attempts) == 2 and not second.finished
    third = tail.read_turn(stamp="", now=0.2)
    assert len(attempts) == 3 and third.finished
    assert "无法完整展示" in rendered([third])


@pytest.mark.parametrize("failure", ["permission", "empty_read"])
def test_drain_io_retries_on_clock_and_clears_pending_state(tmp_path, monkeypatch, failure):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes())
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    original_open = Path.open
    attempts = []
    clock = [0.0]

    class EmptyReader:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            self.handle.__enter__()
            return self

        def __exit__(self, *args):
            return self.handle.__exit__(*args)

        def fileno(self):
            return self.handle.fileno()

        def seek(self, offset):
            return self.handle.seek(offset)

        def read(self, size):
            return b""

    def broken_open(self, *args, **kwargs):
        if self == path and args and args[0] == "rb":
            attempts.append(clock[0])
            if failure == "permission":
                raise PermissionError("test-owned path denied")
            return EmptyReader(original_open(self, *args, **kwargs))
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", broken_open)
    turns = []
    for now in (0.0, 0.05, 0.1, 0.15, 0.2):
        clock[0] = now
        turns.append(tail.read_turn(stamp="", now=now))
    assert attempts == [0.0, 0.1, 0.2]
    assert turns[-1].finished and tail.phase == "CLOSED"
    assert str(path) in rendered(turns)
    assert rendered(turns).count("无法完整展示") == 1
    assert tail.buffered_bytes == 0 and tail.pending_text_chars == 0


def test_missing_after_capture_warns_but_never_created_finishes_quietly(tmp_path):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes())
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    path.unlink()
    gone = rendered(drain(tail))
    assert "已消失" in gone and str(path) in gone
    never = CommandLogTail(tmp_path / "never-created.log")
    never.begin_finish(now=0)
    quiet = never.read_turn(stamp="", now=0)
    assert quiet.finished and quiet.fragments == ()


def test_active_io_failure_warns_once_per_turn(tmp_path, monkeypatch):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes())
    tail = CommandLogTail(path)
    original_open = Path.open
    attempts = []

    def unavailable(self, *args, **kwargs):
        if self == path:
            attempts.append(True)
            raise OSError("synthetic read failure")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unavailable)
    turn = tail.read_turn(stamp="", now=0)
    assert len(attempts) == 1
    assert "读取失败" in rendered([turn])
    assert not turn.finished
    next_turn = tail.read_turn(stamp="", now=1)
    assert len(attempts) == 2 and next_turn.fragments == ()


def test_active_reader_recovers_without_repeating_old_warning(tmp_path, monkeypatch):
    path = tmp_path / "commands.log"
    path.write_bytes(record_bytes(command=["gmx", "recovered"]))
    tail = CommandLogTail(path)
    original_open = Path.open
    fail = [True]

    def once_unavailable(self, *args, **kwargs):
        if self == path and args and args[0] == "rb" and fail[0]:
            raise PermissionError("test-owned reader fault")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", once_unavailable)
    first = tail.read_turn(stamp="", now=0)
    assert rendered([first]).count("读取失败") == 1
    fail[0] = False
    recovered = tail.read_turn(stamp="", now=1)
    idle = tail.read_turn(stamp="", now=2)
    assert "gmx recovered" in rendered([recovered])
    assert "读取失败" not in rendered([recovered, idle])
    assert idle.fragments == () and tail.phase == "ACTIVE"


def test_message_char_boundary_includes_exact_summary(tmp_path):
    path = tmp_path / "commands.log"
    prefix = "命令完成（退出码 0）："
    path.write_bytes(record_bytes(command=["x" * (8192 - len(prefix))]))
    tail = CommandLogTail(path)
    tail.begin_finish(now=0)
    text = rendered(drain(tail))
    assert text.startswith(prefix) and "未完整展示" not in text
    assert len(text) == 8193


def test_qt_free_import_in_fresh_process():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import app.gui.analysis_command_log; "
         "assert not any(n.startswith('PySide6') for n in sys.modules)"],
        cwd=root, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("changes", [{"read_bytes": 0}, {"records": -1}, {"render_chars": 1}])
def test_invalid_limits(changes):
    with pytest.raises(ValueError):
        replace(LogLimits(), **changes)
