import json
import sys
import time
from pathlib import Path

import pytest
from workflow.runner import CommandRunner
from workflow.errors import CommandExecutionError, WorkflowCancelled
from workflow.control import request_stop, stop_request_path


def test_output_arrives_before_exit_and_preserves_result(tmp_path):
    events = []
    started = time.monotonic()
    runner = CommandRunner(tmp_path / 'logs')
    child = "import os,time; os.write(1,bytes([228,184])); time.sleep(.1); os.write(1,bytes([173])); os.write(2,b'error'); time.sleep(1); print('done')"
    result = runner.run([sys.executable, '-u', '-c', child], cwd=tmp_path,
                        on_output=lambda stream, text: events.append((time.monotonic()-started, stream, text)))
    assert events[0][0] < .9
    assert ''.join(t for _, s, t in events if s == 'stdout').replace('\r\n', '\n') == result.stdout
    assert result.stdout == '中done\n'
    assert result.stderr == 'error'
    assert any(s == 'stderr' for _, s, _ in events)
    assert json.loads(runner.command_log.read_text(encoding='utf-8'))['stdout'] == result.stdout


def test_stream_failure_is_still_an_error(tmp_path):
    with pytest.raises(CommandExecutionError, match='exit 7'):
        CommandRunner(tmp_path / 'logs').run(
            [sys.executable, '-c', 'import sys; print("bad"); sys.exit(7)'], cwd=tmp_path,
            on_output=lambda *_: None)


def test_stream_stop_waits_without_force(tmp_path, monkeypatch):
    from workflow.process_control import SignalResult

    runner = CommandRunner(tmp_path / 'logs', stop_file=stop_request_path(tmp_path))
    safe_calls = []
    force_calls = []

    class FakeBackend:
        def request_safe_stop(self, record, *, process=None):
            safe_calls.append(record)
            return SignalResult("SIGNAL_SENT", record.pid)

        def force_stop(self, record, *, process=None):
            force_calls.append(record)
            return SignalResult("STOPPED_FORCE", record.pid)

    runner.process_backend = FakeBackend()

    def output(stream, text):
        if 'ready' in text:
            request_stop(tmp_path, confirm_force=True)
    with pytest.raises(WorkflowCancelled):
        runner.run([sys.executable, '-u', '-c', 'import time; print("ready"); time.sleep(.5)'],
                   cwd=tmp_path, on_output=output)
    assert safe_calls and not force_calls


def test_both_streams_large_output_and_stdin(tmp_path):
    result = CommandRunner(tmp_path/'logs').run([sys.executable, '-u', '-c',
        'import sys; text=sys.stdin.read(); print(text); sys.stdout.write("x"*200000); '
        'sys.stderr.write("y"*200000)'], cwd=tmp_path, stdin='输入', on_output=lambda *_: None)
    assert result.stdout.startswith('输入\n')
    assert len(result.stderr) == 200000


def test_stream_timeout_returns_bounded_failure(tmp_path):
    runner = CommandRunner(tmp_path/'logs')
    result = runner.run([sys.executable, '-u', '-c', 'import time; print("ready"); time.sleep(30)'],
                        cwd=tmp_path, timeout=.2, allow_failure=True, on_output=lambda *_: None)
    assert result.returncode == 124
