"""Run the stages of an imported, already parameterized GROMACS system."""
from __future__ import annotations

import argparse
import errno
import json
import math
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

STAGES = (
    ('em', '能量最小化', 'ionized.gro', None, True),
    ('nvt', 'NVT 平衡', 'em.gro', None, True),
    ('npt_rest', '带约束 NPT 平衡', 'nvt.gro', 'nvt.cpt', True),
    ('npt_release', '无约束 NPT 平衡', 'npt_rest.gro', 'npt_rest.cpt', False),
    ('md_100ns', '生产模拟', 'npt_release.gro', 'npt_release.cpt', False),
)
SCHEMA = 'autogmx.prepared-md.v1'
STOP = 'prepared-md.stop'
TOOL = '/mnt/d/autogmx/tools/gmx-cuda-2026.3/linux'
BINARY = f'{TOOL}/bin.AVX2_256/gmx'
LIBRARIES = ':'.join(f'{TOOL}/{item}' for item in ('lib.AVX2_256', 'lib', 'targets/x86_64-linux/lib'))
STEP = re.compile(r'^\s*Step\s+Time[ \t]*\n[ \t]*(\d+)\s+([\d.eE+\-]+)', re.M)
ACTIVE = {'running', 'preprocessing', 'stopping'}
TERM_MESSAGE = 'Received the TERM signal, stopping'
MD_ERROR = re.compile(r'LINCS WARNING|(?:water molecule|settle).{0,40}not be settled|Fatal error:', re.I)


def read_tail(path: Path, count: int = 32768) -> str:
    try:
        with path.open('rb') as handle:
            handle.seek(max(0, path.stat().st_size - count))
            return handle.read(count).decode('utf-8', errors='replace').replace('\r\n', '\n')
    except FileNotFoundError:
        return ''


def read_settings(run: Path, stage: str) -> dict[str, str]:
    return dict(re.findall(r'(?m)^[ \t]*(dt|nsteps)[ \t]*=[ \t]*([^;\s]+)',
                           (run / f'{stage}.mdp').read_text()))


def load_project(path: Path) -> Path:
    manifest = path.resolve()
    if manifest.name != 'prepared-md.json':
        raise ValueError('请选择已有项目的 prepared-md.json。')
    config = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if config != {'schema': SCHEMA, 'backend': 'local-wsl-cuda-2026.3'}:
        raise ValueError('项目格式或 CUDA 运行环境不受支持。')
    root = manifest.parent
    run = root / 'run'
    for filename in ['ionized.gro', 'system-restrained.top', *(f'{item[0]}.mdp' for item in STAGES)]:
        if not (run / filename).is_file():
            raise ValueError(f'项目缺少 {filename}。')
    production = read_settings(run, 'md_100ns')
    dt = float(production['dt'])
    if int(production['nsteps']) <= 0 or not (math.isfinite(dt) and dt > 0):
        raise ValueError('生产长度必须大于零。')
    return root


def read_status(root: Path) -> dict:
    path = root / 'status.json'
    if not path.is_file():
        return {'status': 'ready', 'stage': 'em'}
    state = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(state, dict):
        raise ValueError('项目状态必须是 JSON 对象。')
    error = str(state.get('error') or '')
    stage = state.get('stage')
    if (state.get('status') == 'failed' and stage in {row[0] for row in STAGES}
            and error.startswith('mdrun 退出码 ') and TERM_MESSAGE in error and not MD_ERROR.search(error)):
        # Older runners classified WSL's nonzero return after a clean pause as a failure.
        run = root / 'run'
        marker = root / STOP
        checkpoint = run / f'{stage}.cpt'
        try:
            checkpoint_info = checkpoint.stat()
            requested = marker.stat().st_mtime_ns
        except FileNotFoundError:
            return state
        tail = read_tail(run / f'{stage}.log')
        if (checkpoint_info.st_size > 0 and requested <= checkpoint_info.st_mtime_ns <= path.stat().st_mtime_ns
                and TERM_MESSAGE in tail and 'Finished mdrun' in tail and checkpoint_step(run, stage)):
            return {**state, 'status': 'paused', 'error': ''}
    return state


def status_update(root: Path, stage: str, status: str, **fields) -> None:
    path = root / 'status.json'
    staged = path.with_name(f'status.{os.getpid()}.tmp')
    staged.write_text(json.dumps({'stage': stage, 'status': status, 'pid': os.getpid(),
                                  'updated': datetime.now().astimezone().isoformat(), **fields}, indent=2))
    for attempt in range(5):
        try:
            staged.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1)


def runner_active(root: Path) -> bool:
    """Check the same Windows byte-range lock acquired by the runner."""
    if os.name != 'nt':
        return False
    import msvcrt
    try:
        lock = (root / 'runner.lock').open('r+b')
    except FileNotFoundError:
        return False
    with lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno == errno.EACCES:
                return True
            raise
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    return False


def wsl_path(path: Path) -> str:
    drive = path.drive.rstrip(':').lower()
    if len(drive) != 1 or not drive.isalpha():
        raise ValueError('CUDA 项目需要 Windows 本地磁盘路径。')
    return '/mnt/' + drive + '/' + '/'.join(path.parts[1:])


def checkpoint_step_from_log(log: str) -> int:
    records = re.findall(r'Writing checkpoint, step (\d+)', log)
    return int(records[-1]) if records else 0


def checkpoint_step(run: Path, stage: str) -> int:
    return checkpoint_step_from_log(read_tail(run / f'{stage}.log'))


def gmx(root: Path, stage: str, args: list[str], *, input_text: str | None = None) -> bool:
    run = root / 'run'
    logs = root / 'logs'
    log = logs / f'{stage}-{args[0]}.log'
    windows_wsl = Path(os.environ['SystemRoot']) / 'System32' / 'wsl.exe'
    base = [str(windows_wsl), '-d', 'Ubuntu', '--cd', wsl_path(run), '--exec']
    env = ['env', f'LD_LIBRARY_PATH={LIBRARIES}:/usr/lib/wsl/lib', f'GMXLIB={TOOL}/share/gromacs/top']
    dynamics = args[0] == 'mdrun'
    pid_file = run / '.prepared-md-gmx-pid'
    if dynamics:
        pid_file.unlink(missing_ok=True)
        start = ['bash', '-c', 'printf "%s\n" "$$" > "$1"; shift; exec "$@"', 'gmx-owner', pid_file.name, *env]
    else:
        start = env
    with log.open('ab', buffering=0) as out:
        out.write(('\n' + subprocess.list2cmdline([BINARY, *args]) + '\n').encode())
        output_start = out.tell()
        proc = subprocess.Popen([*base, *start, BINARY, *args], stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if input_text is not None:
            proc.communicate(input_text.encode())
        signalled = False
        while proc.poll() is None:
            if dynamics and not signalled and (root / STOP).is_file() and pid_file.is_file():
                pid = pid_file.read_text().strip()
                if pid.isdigit():
                    # Match the binary, stage and project before signalling the child.
                    check = ('p=$1; shift; [ "$(readlink /proc/$p/exe)" = "$1" ] '
                             '&& [ "$(readlink /proc/$p/cwd)" = "$PWD" ] '
                             r'&& tr "\000" "\n" < /proc/$p/cmdline | grep -Fxq -- "$2" '
                             '&& kill -TERM "$p"')
                    result = subprocess.run([*base, 'bash', '-c', check, 'gmx-stop', pid, BINARY, stage],
                                            stdout=out, stderr=subprocess.STDOUT, timeout=15,
                                            creationflags=subprocess.CREATE_NO_WINDOW, check=False)
                    signalled = result.returncode == 0
                    if signalled:
                        status_update(root, stage, 'stopping')
            time.sleep(1)
    if proc.returncode:
        new_output = read_tail(log, min(32768, log.stat().st_size - output_start))
        if not (signalled and TERM_MESSAGE in new_output and not MD_ERROR.search(new_output)):
            raise RuntimeError(f'{args[0]} 退出码 {proc.returncode}。{log}\n{new_output[-2800:]}')
    return signalled


def last_step(log: str) -> int:
    samples = STEP.findall(log)
    return int(samples[-1][0]) if samples else 0


def validate_equilibration(root: Path) -> None:
    run = root / 'run'
    gmx(root, 'npt_release', ['energy', '-f', 'npt_release.edr', '-o',
                              'npt_release_temperature_density.xvg', '-b', '150'],
        input_text='Temperature\nDensity\n0\n')
    points = [list(map(float, row.split())) for row in (run / 'npt_release_temperature_density.xvg').read_text().splitlines()
              if row.strip() and not row.startswith(('@', '#'))]
    if len(points) <= 10 or any(len(row) != 3 or not all(map(math.isfinite, row)) for row in points):
        raise ValueError('NPT 温度和密度记录不足。')
    temperature = sum(row[1] for row in points) / len(points)
    density = sum(row[2] for row in points) / len(points)
    if not (290 < temperature < 316 and 900 < density < 1150):
        raise ValueError(f'NPT 温度或密度未通过检查：{temperature:.2f} K，{density:.2f} kg/m³。')
    positions = {}
    targets = {(418, 'SG'), *((1065, atom) for atom in ('FE', 'NA', 'NB', 'NC', 'ND'))}
    for line in (run / 'npt_release.gro').read_text().splitlines()[2:-1]:
        key = (int(line[:5]), line[10:15].strip())
        if key in targets and key not in positions:
            positions[key] = tuple(map(float, line[20:].split()[:3]))
        if positions.keys() == targets:
            break
    if positions.keys() != targets:
        raise ValueError('无法在 NPT 输出中核对血红素配位原子。')
    iron = positions[1065, 'FE']
    if not (0.19 < math.dist(iron, positions[418, 'SG']) < 0.31 and
            all(0.17 < math.dist(iron, positions[1065, atom]) < 0.24 for atom in ('NA', 'NB', 'NC', 'ND'))):
        raise ValueError('NPT 结束时血红素配位距离未通过检查。')


def execute(root: Path) -> int:
    if os.name != 'nt':
        raise ValueError('此项目使用 Windows 上的 WSL CUDA。')
    import msvcrt
    run = root / 'run'
    (root / 'logs').mkdir(exist_ok=True)
    with (root / 'runner.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno == errno.EACCES:
                raise RuntimeError('此项目已有运行器，未再次启动。') from exc
            raise
        (root / STOP).unlink(missing_ok=True)
        try:
            for stage, _, coords, prior_checkpoint, restrained in STAGES:
                done = run / f'{stage}.complete'
                checkpoint = run / f'{stage}.cpt'
                if done.is_file():
                    if not (run / f'{stage}.gro').is_file() or (stage != 'em' and (
                            not checkpoint.is_file() or last_step(read_tail(run / f'{stage}.log')) !=
                            int(read_settings(run, stage)['nsteps']))):
                        raise ValueError(f'{stage} 的完成标记与现有输出不一致。')
                    continue
                status_update(root, stage, 'preprocessing')
                if stage == 'md_100ns':
                    validate_equilibration(root)
                if not checkpoint.is_file():
                    args = ['grompp', '-f', f'{stage}.mdp', '-c', coords, '-p',
                            'system-restrained.top', '-o', f'{stage}.tpr', '-po', f'{stage}-processed.mdp']
                    if prior_checkpoint:
                        args += ['-t', prior_checkpoint]
                    if restrained:
                        args += ['-r', 'ionized.gro']
                    gmx(root, stage, args)
                if (root / STOP).is_file():
                    status_update(root, stage, 'paused')
                    return 0
                status_update(root, stage, 'running')
                args = ['mdrun', '-deffnm', stage, '-ntmpi', '1', '-ntomp', '4', '-cpt', '5', '-pin', 'off']
                args += ['-nb', 'cpu'] if stage == 'em' else ['-nb', 'gpu', '-pme', 'cpu', '-bonded', 'cpu', '-update', 'cpu']
                if checkpoint.is_file():
                    args += ['-cpi', checkpoint.name, '-append']
                previous_checkpoint_step = checkpoint_step(run, stage) if checkpoint.is_file() else 0
                paused = gmx(root, stage, args)
                logfile = (run / f'{stage}.log').read_text(encoding='utf-8', errors='replace')
                if MD_ERROR.search(logfile):
                    raise ValueError(f'{stage} 有约束或运行错误，请查看 GROMACS 日志。')
                if stage == 'em':
                    match = re.search(r'Maximum force\s*=\s*([+\-0-9.Ee]+)', logfile)
                    complete = bool(match and math.isfinite(float(match[1])) and float(match[1]) < 1000)
                else:
                    complete = last_step(logfile) == int(read_settings(run, stage)['nsteps'])
                if not complete and paused:
                    if stage != 'em' and (
                            not checkpoint.is_file() or checkpoint.stat().st_size == 0
                            or checkpoint_step(run, stage) <= previous_checkpoint_step):
                        raise ValueError(f'{stage} 暂停后无法确认检查点。')
                    status_update(root, stage, 'paused')
                    return 0
                if not complete or not (run / f'{stage}.gro').is_file():
                    raise ValueError(f'{stage} 未达到结束条件。')
                done.write_text(datetime.now().astimezone().isoformat() + '\n')
                status_update(root, stage, 'completed')
                if (root / STOP).is_file() and stage != 'md_100ns':
                    status_update(root, stage, 'paused')
                    return 0
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            status_update(root, stage, 'failed', error=str(exc))
            print(exc)
            return 2
        status_update(root, 'md_100ns', 'completed')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    args = parser.parse_args(argv)
    try:
        return execute(load_project(args.project))
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(exc)
        return 2
