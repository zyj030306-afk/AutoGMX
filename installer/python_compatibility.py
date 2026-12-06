"""Discover, inspect and rank Python interpreters without modifying them."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .common import run_command
from .models import CommandResult
from .versioning import ParsedVersion


MINIMUM_PYTHON = ParsedVersion((3, 10))
STABLE_PYTHONS = {(3, 11), (3, 12)}
FUTURE_TEST_REQUIRED = (3, 14)


@dataclass
class PythonInterpreter:
    executable: str
    source: str
    valid: bool
    version: str | None = None
    version_info: tuple[int, int, int] | None = None
    implementation: str | None = None
    architecture: str | None = None
    prefix: str | None = None
    base_prefix: str | None = None
    is_virtual_environment: bool = False
    pip_available: bool = False
    pip_version: str | None = None
    venv_available: bool = False
    ensurepip_available: bool = False
    ssl_available: bool = False
    tkinter_available: bool = False
    supported_bootstrap: bool = False
    compatibility_status: str = "unavailable"
    recommended: bool = False
    warnings: list[str] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["version_info"] = list(self.version_info) if self.version_info else None
        return data


Runner = Callable[..., CommandResult]


_PROBE_CODE = r'''import importlib.util,json,platform,struct,sys
def has(name):
    try: return importlib.util.find_spec(name) is not None
    except (ImportError,AttributeError,ValueError): return False
print(json.dumps({
 "executable":sys.executable,"version":platform.python_version(),
 "version_info":list(sys.version_info[:3]),"implementation":platform.python_implementation(),
 "architecture":str(struct.calcsize("P")*8)+"-bit","prefix":sys.prefix,
 "base_prefix":getattr(sys,"base_prefix",sys.prefix),
 "is_virtual_environment":sys.prefix!=getattr(sys,"base_prefix",sys.prefix),
 "pip_available":has("pip"),"venv_available":has("venv"),
 "ensurepip_available":has("ensurepip"),"ssl_available":has("ssl"),
 "tkinter_available":has("tkinter")
},ensure_ascii=False))'''


def _path_key(path: Path) -> str:
    try:
        value = str(path.expanduser().resolve(strict=False))
    except OSError:
        value = str(path.expanduser().absolute())
    return os.path.normcase(value)


def _compatibility(version_info: tuple[int, int, int] | None) -> tuple[bool, str, list[str]]:
    warnings: list[str] = []
    if version_info is None:
        return False, "unavailable", ["无法读取 Python 版本。"]
    parsed = ParsedVersion(tuple(version_info))
    if parsed < MINIMUM_PYTHON:
        return False, "version-too-old", ["AutoGMX 源码最低需要 Python 3.10。"]
    major_minor = version_info[:2]
    if major_minor in STABLE_PYTHONS:
        return True, "compatible", warnings
    if major_minor == (3, 10) or major_minor == (3, 13):
        warnings.append("可用于零依赖安装器；正式科学环境仍推荐隔离的 Python 3.12。")
        return True, "compatible-with-isolated-runtime", warnings
    if major_minor >= FUTURE_TEST_REQUIRED:
        warnings.append("新版本解释器需要依赖导入/ABI 隔离测试；默认回退到私有 Python 3.12。")
        return True, "future-version-isolation-required", warnings
    return False, "unsupported-major-version", ["仅支持 Python 3.x。"]


def inspect_python_interpreter(
    executable: Path | str, source: str = "candidate", *, runner: Runner = run_command,
) -> PythonInterpreter:
    """Execute a candidate and record real capabilities, never folder-name guesses."""
    candidate = Path(executable).expanduser()
    result = runner([str(candidate), "-c", _PROBE_CODE], timeout=20)
    if not result.ok:
        detail = (result.stderr or result.stdout or "interpreter probe failed").strip()[-1000:]
        return PythonInterpreter(executable=str(candidate), source=source, valid=False, detail=detail)
    try:
        payload = json.loads(result.stdout.strip().splitlines()[-1])
        resolved = str(Path(str(payload["executable"])).expanduser().resolve(strict=False))
        version_info = tuple(int(item) for item in payload["version_info"][:3])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError, OSError) as exc:
        return PythonInterpreter(
            executable=str(candidate), source=source, valid=False,
            detail=f"invalid probe output: {exc}",
        )
    supported, status, warnings = _compatibility(version_info)
    pip_available = bool(payload.get("pip_available"))
    pip_version = None
    if pip_available:
        pip_result = runner([resolved, "-m", "pip", "--version"], timeout=20)
        pip_available = pip_result.ok
        if pip_result.ok:
            match = re.search(r"\bpip\s+([^\s]+)", pip_result.stdout or pip_result.stderr, re.I)
            pip_version = match.group(1) if match else None
        else:
            warnings.append("检测到 pip 模块，但 python -m pip --version 失败。")
    recommended = version_info[:2] in STABLE_PYTHONS and supported
    return PythonInterpreter(
        executable=resolved,
        source=source,
        valid=True,
        version=str(payload.get("version")),
        version_info=version_info,
        implementation=str(payload.get("implementation")),
        architecture=str(payload.get("architecture")),
        prefix=str(payload.get("prefix")),
        base_prefix=str(payload.get("base_prefix")),
        is_virtual_environment=bool(payload.get("is_virtual_environment")),
        pip_available=pip_available,
        pip_version=pip_version,
        venv_available=bool(payload.get("venv_available")),
        ensurepip_available=bool(payload.get("ensurepip_available")),
        ssl_available=bool(payload.get("ssl_available")),
        tkinter_available=bool(payload.get("tkinter_available")),
        supported_bootstrap=supported,
        compatibility_status=status,
        recommended=recommended,
        warnings=warnings,
        detail="interpreter and standard-library probe passed",
    )


def _windows_launcher_paths(runner: Runner) -> list[tuple[Path, str]]:
    launcher = shutil.which("py")
    if not launcher:
        return []
    found: list[tuple[Path, str]] = []
    for selector in (
        "-3.12", "-3.11", "-3.13", "-3.10", "-3.14", "-3.15", "-3.16", "-3",
    ):
        result = runner(
            [launcher, selector, "-c", "import sys;print(sys.executable)"], timeout=10,
        )
        if result.ok and result.stdout.strip():
            found.append((Path(result.stdout.strip().splitlines()[-1]), f"Windows launcher {selector}"))
    return found


def _common_python_paths() -> list[tuple[Path, str]]:
    home = Path.home()
    found: list[tuple[Path, str]] = []
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        program_files = [
            Path(value) for value in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))
            if value
        ]
        direct = [
            home / "miniconda3" / "python.exe", home / "anaconda3" / "python.exe",
            home / "miniforge3" / "python.exe",
        ]
        found.extend((path, "Conda/Miniforge") for path in direct if path.is_file())
        glob_roots = [
            (local / "Programs" / "Python", "Python*/python.exe"),
            (local / "Python", "Python*/python.exe"),
            (home / "AppData" / "Local" / "Python", "Python*/python.exe"),
            (Path("C:/"), "Python*/python.exe"),
            *((root, "Python*/python.exe") for root in program_files),
        ]
        for root, pattern in glob_roots:
            try:
                matches = root.glob(pattern) if root.exists() else []
                found.extend((item, "common Windows location") for item in matches if item.is_file())
            except OSError:
                continue
    else:
        for path in (Path("/usr/bin/python3"), Path("/usr/local/bin/python3"), home / ".local" / "bin" / "python3"):
            if path.is_file():
                found.append((path, "common POSIX location"))
    return found


def discover_python_interpreters(
    *, user_path: Path | str | None = None, extra_paths: Iterable[Path | str] = (),
    runner: Runner = run_command,
) -> list[PythonInterpreter]:
    """Discover all bounded candidates and return one inspected record per executable."""
    candidates: list[tuple[Path, str]] = []
    if user_path:
        candidates.append((Path(user_path), "user-selected"))
    candidates.append((Path(sys.executable), "current interpreter"))
    for variable in ("AUTOGMX_BOOTSTRAP_PYTHON", "AUTOGMX_PYTHON"):
        if os.environ.get(variable):
            candidates.append((Path(str(os.environ[variable])), variable))
    for name in ("python", "python3", "python.exe", "pythonw.exe"):
        located = shutil.which(name)
        if located:
            candidates.append((Path(located), f"PATH:{name}"))
    candidates.extend(_windows_launcher_paths(runner) if os.name == "nt" else [])
    candidates.extend(_common_python_paths())
    candidates.extend((Path(item), "extra search path") for item in extra_paths)
    unique: dict[str, tuple[Path, str]] = {}
    for path, source in candidates:
        try:
            if path.is_file():
                unique.setdefault(_path_key(path), (path, source))
        except OSError:
            continue
    def inspect(item: tuple[Path, str]) -> PythonInterpreter:
        return inspect_python_interpreter(*item, runner=runner)

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(unique)))) as pool:
        inspected = list(pool.map(inspect, unique.values()))
    return sorted(inspected, key=_selection_key)


def _selection_key(item: PythonInterpreter) -> tuple[int, int, int, str]:
    if not item.valid or not item.supported_bootstrap or not item.version_info:
        return 99, 99, 99, item.executable.lower()
    major_minor = item.version_info[:2]
    priority = {(3, 12): 0, (3, 11): 1, (3, 13): 2, (3, 10): 3}.get(major_minor, 8)
    source_priority = 0 if item.source == "user-selected" else 1
    return source_priority, priority, -item.version_info[2], item.executable.lower()


def select_python_interpreter(candidates: Iterable[PythonInterpreter]) -> PythonInterpreter | None:
    """Choose a verified bootstrap interpreter; future versions rank after stable ones."""
    usable = [item for item in candidates if item.valid and item.supported_bootstrap]
    return min(usable, key=_selection_key) if usable else None


def current_python_dependency_versions() -> dict[str, str | None]:
    """Inspect key packages in the current process without importing C extensions."""
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:  # pragma: no cover - Python 3.10+ always provides this
        return {}
    packages = (
        "pip", "setuptools", "wheel", "virtualenv", "packaging", "PyYAML", "requests",
        "numpy", "scipy", "pandas", "matplotlib", "seaborn", "plotly", "networkx",
        "pillow", "biopython", "MDAnalysis", "imageio", "imageio-ffmpeg",
        "mdtraj", "ParmEd", "OpenMM", "rdkit",
        "pdbfixer", "PySide6", "PyQt6", "pydantic", "Jinja2", "click", "typer",
        "rich", "psutil", "tqdm",
    )
    result: dict[str, str | None] = {}
    for package in packages:
        try:
            result[package] = version(package)
        except PackageNotFoundError:
            result[package] = None
    return result


def run_python_isolation_test(
    executable: Path | str,
    workspace: Path,
    *,
    runner: Runner = run_command,
) -> dict[str, object]:
    """Create, probe and remove a temporary venv owned by AutoGMX.

    This deliberately tests only the interpreter, ``venv``, ``pip`` and core
    standard-library imports. Binary scientific dependencies remain pinned to
    the private Python 3.12 Micromamba environment and are not installed into a
    user interpreter.
    """
    inspected = inspect_python_interpreter(executable, "isolation-test", runner=runner)
    payload: dict[str, object] = {
        "interpreter": inspected.to_dict(),
        "test_scope": "temporary venv, pip command and standard-library imports",
        "scientific_binary_dependencies_tested": False,
        "passed": False,
        "steps": [],
    }
    if not inspected.valid or not inspected.supported_bootstrap or not inspected.venv_available:
        payload["failure"] = "解释器无效、不受支持或缺少 venv；应回退到私有 Python 3.12。"
        return payload

    workspace = Path(workspace).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    # Windows file-system filters can retain a handle to the venv metadata
    # when the requested workspace is inside an active source/pytest tree.
    # Keep the probe's Unicode/space path contract, but stage the disposable
    # environment in the system temp area in that one case; user-selected
    # installation/cache paths remain untouched and continue to use their
    # requested parent directly.
    cleanup_parent: Path | None = None
    isolation_parent = workspace
    if os.name == "nt":
        try:
            workspace.relative_to(Path.cwd().resolve())
        except ValueError:
            pass
        else:
            cleanup_parent = Path(tempfile.mkdtemp(prefix="autogmx-python-")) / workspace.name
            cleanup_parent.mkdir(parents=True, exist_ok=True)
            isolation_parent = cleanup_parent
    temporary = Path(tempfile.mkdtemp(prefix="python-isolation-", dir=isolation_parent))
    steps: list[dict[str, object]] = []
    payload["temporary_environment"] = str(temporary)
    # pip --version writes its installation path to redirected stdout.
    # A Windows legacy code page cannot encode every valid workspace path.
    # Scope UTF-8 to the disposable probe and its descendants (ensurepip).
    probe_env = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    try:
        create = runner(
            [inspected.executable, "-m", "venv", str(temporary)], env=probe_env, timeout=180,
        )
        steps.append(create.to_dict())
        if not create.ok:
            payload["failure"] = "python -m venv 创建失败；未修改系统 Python。"
            return payload
        venv_python = temporary / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not venv_python.is_file():
            payload["failure"] = f"虚拟环境没有生成解释器：{venv_python}"
            return payload
        pip_probe = runner(
            [str(venv_python), "-m", "pip", "--version"], env=probe_env, timeout=60,
        )
        steps.append(pip_probe.to_dict())
        imports = runner(
            [
                str(venv_python), "-c",
                "import asyncio,importlib.resources,json,pathlib,ssl,subprocess,sys;"
                "print(sys.version);print('AUTOGMX_PYTHON_ISOLATION_OK')",
            ],
            env=probe_env,
            timeout=60,
        )
        steps.append(imports.to_dict())
        payload["venv_python"] = str(venv_python)
        payload["passed"] = bool(
            pip_probe.ok and imports.ok and "AUTOGMX_PYTHON_ISOLATION_OK" in imports.stdout
        )
        if not payload["passed"]:
            payload["failure"] = "隔离环境的 pip 或标准库能力测试失败。"
        return payload
    finally:
        payload["steps"] = steps
        try:
            # Windows can keep a venv's `.gitignore`/launcher files open for a
            # short interval after the final child interpreter exits. Reuse
            # the installer-wide bounded remover so a transient handle is not
            # reported as a failed compatibility check and no tree is ever
            # claimed removed while it still exists.
            from .environment_manager import robust_rmtree

            # A normal removal is preferable for pytest/Windows temporary
            # directories: some file-system filters reject the ``\\?\``
            # extended-length spelling even though the ordinary path is
            # immediately deletable. Fall back to the bounded long-path
            # remover only when the direct operation really fails.
            try:
                shutil.rmtree(temporary)
            except OSError:
                robust_rmtree(temporary, attempts=40, delay=0.25)
            if temporary.exists():
                robust_rmtree(temporary, attempts=40, delay=0.25)
            if cleanup_parent is not None and cleanup_parent.exists():
                robust_rmtree(cleanup_parent.parent, attempts=8, delay=0.25)
            payload["temporary_environment_removed"] = True
        except OSError as exc:
            payload["temporary_environment_removed"] = False
            payload["cleanup_warning"] = str(exc)
            payload["passed"] = False
