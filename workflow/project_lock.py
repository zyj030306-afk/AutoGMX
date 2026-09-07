"""Cross-entry-point project ownership. No process termination lives here."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import stat

from .errors import WorkflowError
from .state_machine.store import _file_lock, WorkflowStateError


class ProjectBusyError(WorkflowError):
    """Admission failed: do not write a failure report into the active project."""


def confined(root: Path, path: Path) -> Path:
    root = Path(root).absolute()
    path = Path(path).absolute()
    if not path.is_relative_to(root):
        raise ProjectBusyError(f'路径越出项目：{path}')
    for part in (path, *path.parents):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ProjectBusyError(f'项目控制路径含链接/重解析点：{part}')
    if not path.resolve().is_relative_to(root.resolve()):
        raise ProjectBusyError(f'路径越出项目：{path}')
    return path


def _psutil():
    try:
        import psutil
        return psutil
    except ImportError as exc:
        raise ProjectBusyError('无法核实项目进程：需要已安装的 psutil。') from exc


def _metadata(root: Path) -> dict | None:
    path = confined(root, root / '.autogmx-control/active.json')
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value, dict):
            raise ValueError('not a mapping')
        return value
    except (ValueError, OSError) as exc:
        raise ProjectBusyError(f'项目进程记录不可读取：{path}') from exc


def _live_owner(root: Path) -> dict | None:
    psutil = _psutil()
    meta = _metadata(root)
    if not meta:
        return None
    try:
        process = psutil.Process(int(meta['pid']))
        if (process.is_running() and process.status() != psutil.STATUS_ZOMBIE
                and process.create_time() == float(meta['created'])
                and Path(meta['root']).resolve() == root.resolve()):
            return meta
    except (psutil.NoSuchProcess, KeyError, TypeError, ValueError):
        return None
    except psutil.AccessDenied as exc:
        raise ProjectBusyError('无权限核实活动进程，请在原窗口检查。') from exc
    return None


def active_project_processes(root: Path, config_path: Path | None = None, *, include_self=False) -> list[dict]:
    psutil = _psutil()
    root = Path(root).resolve()
    result = {}
    owner = _live_owner(root)
    if owner and (include_self or owner['pid'] != os.getpid()):
        result[owner['pid']] = owner
    ignored = {os.getpid(), *(p.pid for p in psutil.Process().parents())}
    for process in psutil.process_iter(['pid', 'name']):
        if process.pid in ignored or process.pid in result:
            continue
        name = (process.info['name'] or '').lower()
        gmx = name in {'gmx', 'gmx.exe', 'gmx_mpi', 'gmx_mpi.exe', 'mdrun', 'mdrun.exe'}
        if not gmx and not name.startswith(('python', 'autogmx')):
            continue
        try:
            args = process.cmdline()
            known = any(Path(a).name.lower() in {'md_workflow.py', 'autogmx-cli.exe', 'autogmx-cli', 'autogmx'}
                        or a == 'app.cli' for a in args)
            if not gmx and not known:
                continue
            cwd = Path(process.cwd()).resolve()
            if gmx and cwd.is_relative_to(root):
                result[process.pid] = {'pid': process.pid, 'created': process.create_time(),
                                       'kind': 'external-gromacs', 'root': str(root)}
                continue
            if not known or any(a in {'status', 'logs', 'stop', 'help'} for a in args):
                continue
            value = None
            for i, arg in enumerate(args):
                if arg in {'--config', '-c'} and i + 1 < len(args):
                    value = args[i + 1]
                elif arg.startswith('--config='):
                    value = arg.partition('=')[2]
            if value is None:
                continue
            cfg = Path(value)
            cfg = (cwd / cfg).resolve() if not cfg.is_absolute() else cfg.resolve()
            same = config_path is not None and cfg == Path(config_path).resolve()
            if not same:
                from .config import load_yaml
                data = load_yaml(cfg).get('project', {})
                raw = data.get('output_directory') if isinstance(data, dict) else None
                if raw:
                    output = Path(raw)
                    same = (cfg.parent / output).resolve() == root
            if same:
                result[process.pid] = {'pid': process.pid, 'created': process.create_time(),
                                       'kind': 'legacy-workflow', 'config': str(cfg), 'root': str(root)}
        except psutil.NoSuchProcess:
            continue
        except (psutil.AccessDenied, OSError, ValueError, WorkflowError) as exc:
            # A potentially matching workflow must not be ignored because its
            # cwd/config cannot be inspected. No permission elevation is attempted.
            raise ProjectBusyError(f'无法核实进程 {process.pid} 的项目归属：{exc}') from exc
    return list(result.values())


@contextmanager
def project_run_lock(root: Path, config_path: Path | None = None, *, check_processes=True,
                     clear_stop=False, operation='workflow', check_restart=False):
    root = Path(root).resolve()
    control = confined(root, root / '.autogmx-control')
    run_path = confined(root, control / 'project.run.lock')
    gate_path = confined(root, control / 'admission.lock')
    active_path = confined(root, control / 'active.json')
    with ExitStack() as held:
        try:
            with _file_lock(gate_path, timeout=0):
                held.enter_context(_file_lock(run_path, timeout=0))
                if check_processes:
                    active = active_project_processes(root, config_path)
                    if active:
                        raise ProjectBusyError(f'项目正在运行：PID {[p["pid"] for p in active]}')
                process = _psutil().Process()
                if check_restart:
                    from .md_restart import assert_restart_ready
                    assert_restart_ready(root)
                meta = {'pid': process.pid, 'created': process.create_time(), 'root': str(root),
                        'config': str(Path(config_path).resolve()) if config_path else None,
                        'kind': operation}
                if clear_stop:
                    from .control import clear_stop_request
                    confined(root, control / 'workflow.stop.json')
                    clear_stop_request(root, 'workflow')
                temporary = confined(root, control / 'active.json.tmp')
                temporary.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
                os.replace(temporary, active_path)
        except (WorkflowStateError, OSError, WorkflowError) as exc:
            raise ProjectBusyError(f'项目正在运行或控制事务未就绪：{root}；{exc}') from exc
        try:
            yield
        finally:
            # Run lock remains held until metadata is removed. Stop and a new
            # generation cannot race through the admission gate.
            with _file_lock(gate_path):
                if _metadata(root) == meta:
                    active_path.unlink(missing_ok=True)


def stop_active_project(root: Path, config_path: Path | None = None) -> Path:
    from .control import request_stop
    root = Path(root).resolve()
    control = confined(root, root / '.autogmx-control')
    # Do not create a control directory for a project with no running owner.
    if not control.is_dir():
        raise ProjectBusyError('没有可核实的活动工作流；请在原运行窗口停止。')
    try:
        with _file_lock(confined(root, control / 'admission.lock'), timeout=0):
            owner = _live_owner(root)
            if not owner or owner.get('kind') != 'workflow':
                raise ProjectBusyError('没有可核实的活动工作流；旧版任务请在原窗口停止。')
            confined(root, control / 'workflow.stop.json')
            confined(root, control / 'workflow.stop.json.tmp')
            return request_stop(root, reason='用户从项目控制台请求安全停止', confirm_force=True)
    except WorkflowStateError as exc:
        raise ProjectBusyError('项目正在切换运行状态，请稍后重试停止。') from exc
