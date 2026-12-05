"""Run the research scheduler in an explicitly configured local WSL environment."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import subprocess
import sys
from uuid import uuid4

from .errors import DependencyError, ValidationError, WorkflowCancelled, WorkflowError
from .state_machine.store import _file_lock
from .wsl_backend import WslSettings, build_wsl_command, manual_windows_to_wsl_path


WSL_PREFIX = "wsl:"


def linux_binding(path: str, distribution: str) -> str:
    if path.startswith(WSL_PREFIX):
        linux = path[len(WSL_PREFIX):]
        if not linux.startswith("/") or linux.startswith("//"):
            raise ValidationError("WSL 文件路径需要 wsl:/ 开头及绝对 Linux 路径。")
        return linux
    windows = PureWindowsPath(path)
    unc = windows.drive.lstrip("\\").split("\\")
    if len(unc) == 2 and unc[0].casefold() in {"wsl$", "wsl.localhost"}:
        if not distribution or unc[1].casefold() != distribution.casefold():
            raise ValidationError("WSL 文件所在的发行版与执行设置不一致。")
        return str(PurePosixPath("/", *windows.parts[1:]))
    if not re.fullmatch(r"[A-Za-z]:", windows.drive):
        raise ValidationError("本地 WSL 执行需要 Windows 本地磁盘路径或 wsl:/ 路径。")
    return manual_windows_to_wsl_path(path)


def transport_definition(definition, distribution):
    tasks = []
    for node in definition.nodes:
        sources = {key: linux_binding(value, distribution) if isinstance(value, str) else value
                   for key, value in node.params["inputs"].items()}
        effective = dict(node.params["parameters"])
        if node.kind == "umbrella" and not node.metadata.get("research_incomplete"):
            effective["windows"] = [{**item, "structure": linux_binding(item["structure"], distribution)}
                                    if "structure" in item else item for item in effective["windows"]]
        tasks.append({"id": node.id, "method": node.kind, "inputs": sources, "parameters": effective})
    return {"schema_version": 1, "tasks": tasks}


def run_in_wsl(definition, selected, root, *, distribution, python, gmx, stop_scope, emit):
    if definition.metadata.get("research_draft"):
        raise ValidationError("请先完成草稿的输入与参数校验。")
    if os.name != "nt":
        raise DependencyError("WSL 执行只适用于 Windows。")
    if not re.fullmatch(r"[\w .-]+", distribution) or distribution.startswith("-"):
        raise ValidationError("请选择有效的 WSL 发行版名称。")
    if not python or python.startswith("-") or any(char in python for char in "\r\n\0"):
        raise ValidationError("需要 WSL 内的 Python 可执行文件。")
    repo = Path(__file__).resolve().parents[1]
    if not (repo / "workflow" / "research_wsl.py").is_file():
        raise DependencyError("此入口需要 AutoGMX 源码目录，供 WSL 中的 Python 读取。")
    destination = linux_binding(str(root), distribution)
    token = f"AUTOGMX_WSL_RESULT_{uuid4().hex}:"
    validated = [node.id for node in definition.nodes if not node.metadata.get("research_incomplete")]
    payload = {"plan": transport_definition(definition, distribution), "selected": sorted(selected),
               "required_tasks": validated,
               "root": destination, "gmx": gmx.removeprefix(WSL_PREFIX), "stop_scope": stop_scope, "token": token}
    args = build_wsl_command([python.removeprefix(WSL_PREFIX), "-u", "-m", "workflow.research_wsl"],
                             WslSettings(distribution=distribution, conda_enabled=False),
                             cwd_wsl=linux_binding(str(repo), distribution))
    root.mkdir(parents=True, exist_ok=True)
    response = {}
    last_message = ""
    with _file_lock(root / ".research-bridge.lock", timeout=0):
        with subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
        ) as proc:
            try:
                proc.stdin.write(json.dumps(payload, ensure_ascii=True) + "\n")
                proc.stdin.close()
            except BrokenPipeError:
                pass
            for raw in proc.stdout:
                line = raw.rstrip()
                if line.startswith(token):
                    response = json.loads(line[len(token):])
                elif line:
                    last_message = line
                    emit(line)
            code = proc.wait()
    if response.get("status") == "cancelled":
        raise WorkflowCancelled("WSL 计算已按请求停止。")
    if code or response.get("status") != "passed":
        raise WorkflowError(response.get("error") or last_message or f"WSL 后端异常退出（{code}）。")
    results = {}
    for key, value in response["results"].items():
        relative = PurePosixPath(value)
        if relative.is_absolute() or ".." in relative.parts:
            raise WorkflowError("WSL 返回的结果文件不在任务目录内。")
        results[key] = root.joinpath(*relative.parts)
    return results


def main():
    from .research_tasks import compile_plan, run_plan

    raw = json.loads(sys.stdin.readline())
    root = Path(raw["root"])
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", "")
    code = 0
    try:
        required = raw.get("required_tasks")
        plan = compile_plan(raw["plan"], root, required_tasks=set(required) if required is not None else None)
        result = run_plan(plan, raw["selected"], root, gmx=raw["gmx"], stop_scope=raw["stop_scope"])
        response = {"status": "passed", "results": {key: file.relative_to(root).as_posix()
                                                    for key, file in result.items()}}
    except WorkflowCancelled:
        response = {"status": "cancelled"}
        code = 2
    except Exception as exc:
        response = {"status": "failed", "error": str(exc)}
        code = 1
    print(raw["token"] + json.dumps(response, ensure_ascii=True), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
