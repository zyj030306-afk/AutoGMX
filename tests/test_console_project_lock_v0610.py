import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from workflow.project_lock import project_run_lock, ProjectBusyError, stop_active_project, active_project_processes


def test_same_root_lock_and_release(tmp_path):
    with project_run_lock(tmp_path, check_processes=False):
        with pytest.raises(ProjectBusyError):
            with project_run_lock(tmp_path, check_processes=False):
                pytest.fail('second writer entered')
    with project_run_lock(tmp_path, check_processes=False):
        pass


def test_cross_process_busy_preserves_stop(tmp_path):
    script = (
        'import sys; from pathlib import Path; '
        'from workflow.project_lock import project_run_lock; '
        'ctx=project_run_lock(Path(sys.argv[1]),check_processes=False); '
        'ctx.__enter__(); print("READY",flush=True); sys.stdin.readline(); ctx.__exit__(None,None,None)'
    )
    child = subprocess.Popen([sys.executable, '-u', '-c', script, str(tmp_path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == 'READY'
        path = stop_active_project(tmp_path)
        before = path.read_bytes()
        payload = json.loads(before)
        owner = json.loads((tmp_path / '.autogmx-control/active.json').read_text(encoding='utf-8'))
        assert payload['requested_mode'] == 'SAFE'
        assert payload['run_id'] == owner['run_id']
        assert payload['project_id'] == owner['project_id']
        with pytest.raises(ProjectBusyError):
            with project_run_lock(tmp_path, check_processes=False):
                pass
        assert path.read_bytes() == before
        assert active_project_processes(tmp_path)[0]['pid'] == child.pid
    finally:
        child.communicate('\n', timeout=10)
    with project_run_lock(tmp_path, check_processes=False):
        pass


def test_no_active_process_means_no_stop_file(tmp_path):
    with pytest.raises(ProjectBusyError):
        stop_active_project(tmp_path)
    assert not (tmp_path / '.autogmx-control/workflow.stop.json').exists()


def test_readonly_stale_pid_is_not_active(tmp_path):
    directory = tmp_path / '.autogmx-control'
    directory.mkdir()
    path = directory / 'active.json'
    path.write_text(json.dumps({'pid': os.getpid(), 'created': 1, 'root': str(tmp_path)}))
    before = path.read_bytes()
    assert active_project_processes(tmp_path) == []
    assert path.read_bytes() == before


def test_restart_commit_cannot_run_while_workflow_owns_project(tmp_path):
    from test_md_restart_transaction_v0609 import _fixture
    from workflow.md_restart import commit_restart
    plan = _fixture(tmp_path)
    before = plan.config_path.read_bytes()
    with project_run_lock(tmp_path, check_processes=False):
        with pytest.raises(ProjectBusyError):
            commit_restart(plan)
    assert plan.config_path.read_bytes() == before
