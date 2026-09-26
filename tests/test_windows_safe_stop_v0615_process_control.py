from types import SimpleNamespace
from unittest.mock import Mock
import subprocess
import pytest
from workflow.process_control import WindowsProcessController, ProcessOwnershipError
from workflow.runtime_state import ProcessRecord, project_id_for_root

def record_for(process, create_time=1.0):
    cwd='.'
    return ProcessRecord(pid=process.pid, creation_time=create_time, cwd=cwd, project_id=project_id_for_root(cwd), process_group_id=process.pid)

def test_windows_creation_flags_never_combine_new_console():
    flags=WindowsProcessController.creation_flags(stoppable=True)
    assert flags & getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0x200)
    assert not (flags & getattr(subprocess,'CREATE_NEW_CONSOLE',0x10))

def test_signal_exception_is_structured():
    process=SimpleNamespace(pid=4400,poll=lambda:None); process.send_signal=Mock(side_effect=OSError(87,'invalid parameter'))
    result=WindowsProcessController().request_safe_stop(record_for(process),process=process)
    assert result.state=='SIGNAL_FAILED'; assert result.error_type=='OSError'; assert 'invalid parameter' in result.error_message

def test_force_rejects_pid_reuse(monkeypatch):
    process=SimpleNamespace(pid=4400)
    monkeypatch.setattr('workflow.process_control.current_process_identity',lambda pid:{'create_time':9.0})
    with pytest.raises(ProcessOwnershipError): WindowsProcessController().force_stop(record_for(process,create_time=8.0),process=process)

def test_safe_signal_never_calls_terminate_or_kill():
    process=Mock(pid=4400); process.poll.return_value=None; process.send_signal.side_effect=OSError('console unavailable')
    result=WindowsProcessController().request_safe_stop(record_for(process),process=process)
    assert result.state=='SIGNAL_FAILED'; process.terminate.assert_not_called(); process.kill.assert_not_called()
