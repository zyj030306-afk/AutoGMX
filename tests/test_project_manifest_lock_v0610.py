"""Inventory must not read native synchronization locks as scientific data."""

import csv
import hashlib
from pathlib import Path

import pytest

from workflow.project_lock import ProjectBusyError, project_run_lock
from workflow.project_manifest import write_file_manifest
from workflow.state_machine.store import _file_lock


INTERNAL_LOCKS = (
    '.workflow_state.lock',
    '.autogmx-control/project.run.lock',
    '.autogmx-control/admission.lock',
    '.autogmx-control/restart.lock',
)


def _rows(path):
    with path.open(encoding='utf-8', newline='') as handle:
        return {row['relative_path']: row for row in csv.DictReader(handle)}


def test_manifest_while_workflow_owns_project(tmp_path):
    data = tmp_path / 'md.xtc'
    data.write_bytes(b'synthetic trajectory fixture')
    with project_run_lock(tmp_path, check_processes=False):
        rows = _rows(write_file_manifest(tmp_path))
        assert not set(INTERNAL_LOCKS).intersection(rows)
        assert '.autogmx-control/active.json' in rows
        assert rows['md.xtc']['sha256'] == hashlib.sha256(data.read_bytes()).hexdigest()
        with pytest.raises(ProjectBusyError):
            with project_run_lock(tmp_path, check_processes=False):
                pytest.fail('manifest released the workflow lock')
    with project_run_lock(tmp_path, check_processes=False):
        pass


@pytest.mark.parametrize('relative', INTERNAL_LOCKS)
def test_manifest_excludes_only_exact_internal_lock_paths(tmp_path, relative):
    # Identical names outside the reserved root locations remain ordinary data.
    other = tmp_path / 'results' / relative
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b'ordinary data named like a lock')
    audit = tmp_path / '.autogmx-control' / 'audit.json'
    audit.parent.mkdir(exist_ok=True)
    audit.write_text('{}', encoding='utf-8')
    with _file_lock(tmp_path / relative):
        rows = _rows(write_file_manifest(tmp_path))
    assert relative not in rows
    assert rows[f'results/{relative}']['sha256'] == hashlib.sha256(other.read_bytes()).hexdigest()
    assert '.autogmx-control/audit.json' in rows
    assert 'file_manifest.csv' not in rows


def test_real_data_read_error_remains_fatal_and_preserves_manifest(tmp_path, monkeypatch):
    data = tmp_path / 'md.xtc'
    data.write_bytes(b'synthetic trajectory fixture')
    manifest = write_file_manifest(tmp_path)
    before = manifest.read_bytes()
    original_open = Path.open

    class UnreadableData:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, size):
            raise PermissionError(13, 'data read denied', str(data))

    def guarded_open(path, *args, **kwargs):
        if path == data and args == ('rb',):
            return UnreadableData()
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', guarded_open)
    with pytest.raises(PermissionError, match='data read denied'):
        write_file_manifest(tmp_path)
    assert manifest.read_bytes() == before


def test_resume_reaches_analysis_after_manifest_under_real_lock(tmp_path, monkeypatch):
    import md_workflow
    from workflow import project_lock

    config = {'project': {'output_directory': str(tmp_path)}}
    events = []
    monkeypatch.setattr(md_workflow, 'load_config', lambda *a, **k: config)
    monkeypatch.setattr(md_workflow, 'setup_logging', lambda *a, **k: None)
    monkeypatch.setattr(md_workflow, 'settle_active_stages', lambda *a, **k: None)
    monkeypatch.setattr(project_lock, 'active_project_processes', lambda *a, **k: [])
    monkeypatch.setattr(md_workflow, 'prepare_project', lambda *a, **k: events.append('prepare'))

    def finish_simulation(*args, **kwargs):
        # Stub numerical simulation only; main's actual native run lock stays held.
        rows = _rows(write_file_manifest(tmp_path))
        assert '.autogmx-control/active.json' in rows
        events.append('manifest')

    def report(*args, **kwargs):
        events.append('report')
        return []

    monkeypatch.setattr(md_workflow, 'run_project', finish_simulation)
    monkeypatch.setattr(md_workflow, 'analyze', lambda *a, **k: events.append('analyze'))
    monkeypatch.setattr(md_workflow, 'report', report)
    assert md_workflow.main(['resume', '--config', str(tmp_path / 'project.yaml')]) == 0
    assert events == ['prepare', 'manifest', 'analyze', 'report']
