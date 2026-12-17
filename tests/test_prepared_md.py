from types import SimpleNamespace

import pytest

from workflow import prepared_md


def test_legacy_pause_is_recovered_from_project_outputs(tmp_path):
    run = tmp_path / 'run'
    run.mkdir()
    marker = tmp_path / prepared_md.STOP
    marker.touch()
    checkpoint = run / 'md_100ns.cpt'
    checkpoint.write_bytes(b'checkpoint')
    (run / 'md_100ns.log').write_text(
        'Received the TERM signal, stopping within 200 steps\n'
        'Writing checkpoint, step 62200 at 19:09:46\n'
        'Finished mdrun on rank 0\n', encoding='utf-8',
    )
    prepared_md.status_update(tmp_path, 'md_100ns', 'failed',
                              error=f'mdrun 退出码 1。\n{prepared_md.TERM_MESSAGE}')

    assert prepared_md.read_status(tmp_path)['status'] == 'paused'
    assert prepared_md.checkpoint_step(run, 'md_100ns') == 62200
    checkpoint.unlink()
    assert prepared_md.read_status(tmp_path)['status'] == 'failed'


def test_checkpoint_step_can_reuse_the_already_read_log_tail(tmp_path, monkeypatch):
    log = 'Writing checkpoint, step 100 at 00:00:01\nWriting checkpoint, step 250 at 00:00:02\n'
    monkeypatch.setattr(prepared_md, 'read_tail', lambda *_args: pytest.fail('log tail was read twice'))

    assert prepared_md.checkpoint_step_from_log(log) == 250


@pytest.mark.parametrize('output, expect_pause', [
    (prepared_md.TERM_MESSAGE, True),
    ('Fatal error: Invalid input', False),
])
def test_nonzero_wsl_exit_requires_current_gromacs_stop_evidence(tmp_path, monkeypatch,
                                                                output, expect_pause):
    (tmp_path / 'run').mkdir()
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'md_100ns-mdrun.log').write_text(prepared_md.TERM_MESSAGE + '\n')
    (tmp_path / prepared_md.STOP).touch()
    monkeypatch.setenv('SystemRoot', 'C:/Windows')
    monkeypatch.setattr(prepared_md, 'wsl_path', lambda _path: '/tmp/project')
    monkeypatch.setattr(prepared_md.subprocess, 'CREATE_NO_WINDOW', 0, raising=False)
    monkeypatch.setattr(prepared_md.time, 'sleep', lambda _delay: None)
    monkeypatch.setattr(prepared_md.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=0))

    def start(*args, stdout, **kwargs):
        (tmp_path / 'run' / '.prepared-md-gmx-pid').write_text('123')
        stdout.write(output.encode())
        exits = iter([None, 1])
        return SimpleNamespace(poll=lambda: next(exits), returncode=1)

    monkeypatch.setattr(prepared_md.subprocess, 'Popen', start)
    if expect_pause:
        assert prepared_md.gmx(tmp_path, 'md_100ns', ['mdrun']) is True
    else:
        with pytest.raises(RuntimeError, match='Fatal error'):
            prepared_md.gmx(tmp_path, 'md_100ns', ['mdrun'])


def test_another_runner_disables_start_without_claiming_a_checkpoint(tmp_path, monkeypatch):
    pytest.importorskip('PySide6')
    from app.gui import prepared_md_page

    run = tmp_path / 'run'
    run.mkdir()
    (run / 'md_100ns.mdp').write_text(' dt = 0.002\n nsteps = 50000000 ; comment\n')
    (tmp_path / 'prepared-md.json').write_text(
        '{"schema":"autogmx.prepared-md.v1","backend":"local-wsl-cuda-2026.3"}'
    )
    for stage, *_ in prepared_md.STAGES:
        if stage != 'md_100ns':
            (run / f'{stage}.mdp').write_text('nsteps = 1')
    for filename in ('ionized.gro', 'system-restrained.top'):
        (run / filename).write_text('fixture')
    prepared_md.status_update(tmp_path, 'md_100ns', 'running')
    page = prepared_md_page.PreparedMdPage()
    page.root = tmp_path
    monkeypatch.setattr(page, '_runtime_ready', lambda: True)
    monkeypatch.setattr(prepared_md_page, 'runner_active', lambda _root: True)
    page._refresh()
    assert '运行中' in page.stage.text()
    assert not page.start.isEnabled()
    assert not page.stop.isEnabled()

    monkeypatch.setattr(prepared_md_page, 'runner_active', lambda _root: False)
    page._refresh()
    assert '运行器已退出' in page.stage.text()
    assert '已有检查点' not in page.stage.text()
    assert page.start.isEnabled()
    page.close()
