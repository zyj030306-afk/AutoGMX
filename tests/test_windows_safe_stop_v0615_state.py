import json, os, pytest
from contextlib import nullcontext
from unittest.mock import Mock
import workflow.control as control
from workflow.runtime_state import *
from workflow.control import request_stop, read_matching_stop_request

def test_safe_request_contains_generation_identity(tmp_path):
 p=request_stop(tmp_path,run_id='run-a',project_id='project-a'); d=json.loads(p.read_text(encoding='utf-8')); assert d['schema_version']==2 and d['requested_mode']=='SAFE' and d['run_id']=='run-a' and d['project_id']=='project-a' and d['request_id']
def test_stale_request_is_not_active_for_new_run(tmp_path):
 request_stop(tmp_path,run_id='old',project_id='project-a'); assert read_matching_stop_request(tmp_path,run_id='new',project_id='project-a') is None
def test_aggregate_cannot_be_safe_with_one_unresolved_replica():
 assert aggregate_stop_state([{'state':'STOPPED_SAFE','replica':1},{'state':'SAFE_STOP_TIMEOUT','replica':2}])=='SAFE_STOP_TIMEOUT'
def test_status_publication_failure_is_not_silent(tmp_path,monkeypatch):
 s=RuntimeStateStore(tmp_path,'run-a','project-a'); monkeypatch.setattr(os,'replace',Mock(side_effect=OSError('disk full')))
 with pytest.raises(RuntimeStateWriteError,match='disk full'): s.transition('STOP_REQUESTED')

def test_stop_status_publication_uses_runtime_lock_and_wraps_write_failure(tmp_path,monkeypatch):
 path=request_stop(tmp_path)
 lock=Mock(return_value=nullcontext())
 monkeypatch.setattr(control,'_file_lock',lock)
 monkeypatch.setattr(control.os,'replace',Mock(side_effect=OSError('disk full')))
 with pytest.raises(RuntimeStateWriteError,match='disk full'):
  control.update_stop_request_status(path,'ACKNOWLEDGED')
 lock.assert_called_once_with(tmp_path/'.autogmx-control'/'runtime.lock')


def test_finished_commands_do_not_mask_safe_stop_state():
    finished = {"state": "PROCESS_EXITED"}
    for state in ("RUNNING", "SIGNAL_SENT", "STOPPED_SAFE"):
        assert aggregate_stop_state([finished, {"state": state}]) == state


def test_process_registration_publishes_checkpoint_paths_as_json(tmp_path):
    checkpoint = tmp_path / "md.cpt"
    record = ProcessRecord(pid=1, checkpoint_paths=[checkpoint])
    state = RuntimeStateStore(tmp_path, "run", "project").transition(
        "RUNNING", processes=[record.to_dict()],
    )
    assert state["processes"][0]["checkpoint_paths"] == [str(checkpoint)]
