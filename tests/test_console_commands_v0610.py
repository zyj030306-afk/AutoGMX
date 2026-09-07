from pathlib import Path
import json
import pytest

from app.console import (
    parse_console_line, parse_command, resolve_console_project,
    read_console_status, read_console_logs, build_workflow_argv, main,
)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / '输出 data'
    root.mkdir()
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project:\n  output_directory: 输出 data\n', encoding='utf-8')
    return resolve_console_project(cfg)


def test_windows_path_is_literal():
    text = r'use "D:\模拟 data\a & b\config\project.yaml"'
    assert parse_console_line(text).arguments == (text[5:-1],)


@pytest.mark.parametrize('line', ['run; status', 'run | help', 'run > result',
    '$(whoami)', 'powershell', 'eval x', 'run\nstatus', 'run --unknown',
    'logs --tail 0', 'logs --tail 5001', 'run --from md --to npt',
    'run --from md --from em', 'use "unclosed'])
def test_rejects_invalid_commands(line):
    with pytest.raises(ValueError):
        parse_console_line(line)


def test_mapping_and_cli_contract(project, capsys):
    cmd = parse_console_line('resume --from md --to md --skip-free-energy')
    assert build_workflow_argv(cmd, project) == [
        'resume', '--config', str(project.config_path), '--from', 'md',
        '--to', 'md', '--skip-free-energy',
    ]
    with pytest.raises(ValueError):
        parse_command(['clear'], gui=False)
    assert main(['--config', str(project.config_path), 'status']) == 0
    assert json.loads(capsys.readouterr().out)['project_root'] == str(project.root)


def test_queries_do_not_mutate_project(project):
    logs = project.root / 'logs'
    logs.mkdir()
    (logs / 'workflow.log').write_text('一\n二\n三\n', encoding='utf-8')
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in project.root.rglob('*') if p.is_file()}
    paths = set(project.root.rglob('*'))
    assert read_console_logs(project, 2).splitlines()[-2:] == ['二', '三']
    assert read_console_status(project)['project_root'] == str(project.root)
    assert paths == set(project.root.rglob('*'))
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in before}


def test_missing_explicit_output_is_rejected(tmp_path):
    cfg = tmp_path / 'project.yaml'
    cfg.write_text('project: {}')
    with pytest.raises(ValueError, match='output_directory'):
        resolve_console_project(cfg)


def test_help_without_project(capsys):
    assert main(['help']) == 0
    assert 'stop' in capsys.readouterr().out


def test_cli_workflow_logs_and_streams(project, monkeypatch, capsys):
    import logging
    import sys
    import md_workflow
    from workflow.runner import CommandRunner
    from workflow import runner
    from workflow.control import stop_request_path
    monkeypatch.setattr(md_workflow, 'load_config', lambda *a, **k: {
        'project': {'output_directory': str(project.root)}})
    def validate(config, **kw):
        logging.getLogger('autogmx').warning('session warning')
        result = CommandRunner(project.root / 'logs', stop_file=stop_request_path(project.root)).run(
            [sys.executable, '-u', '-c', 'print("streamed before completion")'], cwd=project.root)
        return {'observed': result.stdout.strip()}
    monkeypatch.setattr(md_workflow, 'validate_project', validate)
    assert main(['--config', str(project.config_path), 'validate']) == 0
    assert 'streamed before completion' in capsys.readouterr().out
    session_file = next((project.root / 'logs/console_sessions').glob('*.json'))
    record = json.loads(session_file.read_text(encoding='utf-8'))
    assert record['exit_code'] == 0 and record['operation'] == 'validate'
    text = Path(record['log_path']).read_text(encoding='utf-8')
    assert 'session warning' in text and 'streamed before completion' in text
    assert runner.CONSOLE_OUTPUT is None


def test_busy_workflow_does_not_change_active_report_or_stop(project, monkeypatch):
    import md_workflow
    from workflow.project_lock import project_run_lock
    from workflow.control import request_stop
    monkeypatch.setattr(md_workflow, 'load_config', lambda *a, **k: {
        'project': {'output_directory': str(project.root)}})
    monkeypatch.setattr(md_workflow, 'validate_project', lambda *a, **k: pytest.fail('started second writer'))
    with project_run_lock(project.root, check_processes=False):
        stop = request_stop(project.root)
        before = stop.read_bytes()
        assert main(['--config', str(project.config_path), 'validate']) == 2
        assert stop.read_bytes() == before
        assert not (project.root / 'reports/error_report.md').exists()


def test_no_qt_import_for_console_help():
    import subprocess
    import sys
    result = subprocess.run([sys.executable, '-c',
        'import sys; from app.cli import main; main(["console","help"]); '
        'assert not any(k.startswith("PySide6") for k in sys.modules)'], capture_output=True)
    assert result.returncode == 0, result.stderr


def test_invalid_config_never_writes_an_active_projects_report(project, monkeypatch):
    import md_workflow
    from workflow.errors import ConfigurationError
    def invalid(*a, **k):
        raise ConfigurationError('invalid selected config')
    monkeypatch.setattr(md_workflow, 'load_config', invalid)
    monkeypatch.setattr(md_workflow, '_report_failure', lambda *_: pytest.fail('unadmitted task wrote report'))
    assert md_workflow.main(['validate', '--config', str(project.config_path)]) == 2


def test_status_does_not_require_scientific_config_validation(project, monkeypatch):
    import md_workflow
    monkeypatch.setattr(md_workflow, 'load_config', lambda *a, **k: pytest.fail('status validated scientific inputs'))
    assert md_workflow.main(['status', '--config', str(project.config_path)]) == 0
