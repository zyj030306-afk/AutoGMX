"""Project-scoped commands shared by the Qt console and non-interactive CLI."""
from __future__ import annotations

import argparse
import json
import platform
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from version import __version__
from workflow.config import load_yaml
from workflow.errors import WorkflowError

WRITE_COMMANDS = frozenset({'validate', 'prepare', 'run', 'resume', 'analyze', 'report'})
STAGES = ('em', 'heating', 'nvt', 'npt', 'md')


@dataclass(frozen=True)
class ConsoleCommand:
    name: str
    arguments: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConsoleProject:
    config_path: Path
    root: Path


def console_help() -> str:
    return (
        'AutoGMX 项目控制台（不是 PowerShell）\n'
        'help / status / logs [--tail 1–5000] / stop\n'
        'validate / prepare / report\n'
        'run [--from em|heating|nvt|npt|md] [--to 阶段]\n'
        'resume [--from 阶段] [--to 阶段] [--skip-free-energy]\n'
        'analyze [--skip-free-energy]\n'
        '界面命令：use "完整 project.yaml 路径" / clear（只清屏）\n'
        'CLI：autogmx console --config "project.yaml 路径" status\n'
        'run 仅模拟；resume 可能继续分析和报告。analyze 使用项目已保存配置，'
        '不使用分析面板未保存的氨基酸选择。stop 仅发送安全停止请求。'
    )


def parse_console_line(text: str) -> ConsoleCommand:
    if any(ord(c) < 32 for c in text):
        raise ValueError('一次只接受一行命令，不支持多行粘贴。')
    # Non-POSIX tokenization preserves Windows backslashes. Quotes enclose a
    # whole argument; there is deliberately no shell expansion or escaping.
    tokens = shlex.split(text, comments=False, posix=False)
    unquoted = []
    for token in tokens:
        if token.startswith(('"', "'")):
            if len(token) < 2 or token[-1] != token[0]:
                raise ValueError('路径引号不完整。')
            token = token[1:-1]
        elif any(c in token for c in ';|&<>`$'):
            raise ValueError('不支持管道、重定向或命令串联。')
        unquoted.append(token)
    return parse_command(unquoted, gui=True)


def parse_command(tokens: Sequence[str], *, gui: bool = False) -> ConsoleCommand:
    if not tokens or any(any(ord(c) < 32 for c in t) for t in tokens):
        raise ValueError('请输入单行命令；help 可查看帮助。')
    name, *args = tokens
    allowed = WRITE_COMMANDS | {'help', 'status', 'logs', 'stop'}
    if gui:
        allowed |= {'use', 'clear'}
    if name not in allowed:
        raise ValueError(f'不支持的命令：{name}；输入 help 查看可用命令。')
    if name == 'use':
        if len(args) != 1 or not args[0].strip():
            raise ValueError('用法：use "完整配置路径"')
    elif name == 'logs':
        if args and (len(args) != 2 or args[0] != '--tail' or
                     not args[1].isascii() or not args[1].isdigit() or not 1 <= int(args[1]) <= 5000):
            raise ValueError('用法：logs [--tail 1–5000]')
    elif name in {'run', 'resume', 'analyze'}:
        values = {}
        index = 0
        while index < len(args):
            flag = args[index]
            if flag in values:
                raise ValueError(f'重复选项：{flag}')
            if flag == '--skip-free-energy' and name in {'resume', 'analyze'}:
                values[flag] = True
                index += 1
            elif flag in {'--from', '--to'} and name in {'run', 'resume'} and index + 1 < len(args):
                value = args[index + 1]
                if value not in STAGES:
                    raise ValueError(f'未知阶段：{value}')
                values[flag] = value
                index += 2
            else:
                raise ValueError(f'不支持的选项：{flag}')
        if STAGES.index(values.get('--from', 'em')) > STAGES.index(values.get('--to', 'md')):
            raise ValueError('--from 阶段不能晚于 --to。')
    elif args:
        raise ValueError(f'{name} 不接受额外参数。')
    return ConsoleCommand(name, tuple(args))


def resolve_console_project(config_path: Path) -> ConsoleProject:
    cfg = Path(config_path).expanduser().resolve(strict=True)
    data = load_yaml(cfg)
    section = data.get('project')
    output = section.get('output_directory') if isinstance(section, dict) else None
    if not isinstance(output, str) or not output.strip():
        raise ValueError('配置必须明确指定 project.output_directory。')
    root = Path(output)
    if not root.is_absolute():
        root = cfg.parent / root
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('项目输出位置不是目录。')
    return ConsoleProject(cfg, root)


def _json_snapshot(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError) as exc:
        return {'read_error': str(exc)}


def read_console_status(project: ConsoleProject) -> dict:
    from workflow.project_lock import active_project_processes, confined
    root = project.root
    checkpoints = []
    for stage in ('06_em', '07_heating', '07_nvt', '08_npt', '09_md'):
        directory = confined(root, root / stage)
        if not directory.is_dir():
            continue
        for path in sorted([*directory.glob('*.cpt'), *directory.glob('replica_*/*.cpt')]):
            confined(root, path)
            checkpoints.append({'path': str(path), 'bytes': path.stat().st_size,
                                'validated': False})
    return {
        'host': platform.node(), 'version': __version__,
        'config': str(project.config_path), 'project_root': str(root),
        'active_processes': active_project_processes(root, project.config_path, include_self=True),
        'stop_request': _json_snapshot(confined(root, root / '.autogmx-control/workflow.stop.json')),
        'stages': _json_snapshot(confined(root, root / 'stage_status.json')),
        'workflow_state': _json_snapshot(confined(root, root / 'workflow_state.json')),
        'checkpoints': checkpoints,
        'report_exists': confined(root, root / 'reports/final_report.html').is_file(),
        'note': '检查点存在/非空不等于有效，续跑一致性仍需 GROMACS 验证。',
    }


def read_console_logs(project: ConsoleProject, tail: int = 200) -> str:
    from workflow.project_lock import confined
    if not 1 <= tail <= 5000:
        raise ValueError('日志行数范围：1–5000')
    path = confined(project.root, project.root / 'logs/workflow.log')
    if not path.is_file():
        return '项目尚无 logs/workflow.log。'
    # Bounded tail: even one enormous log line cannot exhaust GUI memory.
    with path.open('rb') as handle:
        handle.seek(0, 2)
        start = max(0, handle.tell() - 1024 * 1024)
        handle.seek(start)
        data = handle.read()
    text = data.decode('utf-8', errors='replace')
    return f'日志：{path}\n' + ('[只读取末尾 1 MiB]\n' if start else '') + ''.join(text.splitlines(keepends=True)[-tail:])


def build_workflow_argv(command: ConsoleCommand, project: ConsoleProject) -> list[str]:
    parse_command([command.name, *command.arguments])
    if command.name not in WRITE_COMMANDS:
        raise ValueError('不是工作流执行命令。')
    return [command.name, '--config', str(project.config_path), *command.arguments]


def request_console_stop(project: ConsoleProject) -> Path:
    from workflow.project_lock import stop_active_project
    return stop_active_project(project.root, project.config_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='autogmx console', description=console_help())
    parser.add_argument('--config', '-c')
    parser.add_argument('operation', nargs='?', default='help')
    parser.add_argument('arguments', nargs=argparse.REMAINDER)
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
        command = parse_command([args.operation, *args.arguments])
        if command.name == 'help':
            print(console_help())
            return 0
        if not args.config:
            raise ValueError('请使用 --config 指定项目配置。')
        project = resolve_console_project(Path(args.config))
        if command.name == 'status':
            print(json.dumps(read_console_status(project), ensure_ascii=False, indent=2))
        elif command.name == 'logs':
            print(read_console_logs(project, int(command.arguments[1]) if command.arguments else 200))
        elif command.name == 'stop':
            path = request_console_stop(project)
            print(f'安全停止请求已发送：{path}\n请用 status 查询退出情况；尚不表示已保存检查点。')
        else:
            from md_workflow import main as workflow_main
            return workflow_main(build_workflow_argv(command, project), console=True)
        return 0
    except (WorkflowError, OSError, ValueError, RuntimeError) as exc:
        print(f'[AutoGMX 控制台] {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
