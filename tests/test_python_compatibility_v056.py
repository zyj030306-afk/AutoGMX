from __future__ import annotations

import json
import ast
import os
import sys
from pathlib import Path

import pytest

from installer.compatibility import (
    GROMACS_COMMANDS, _software_version, probe_gromacs_capabilities,
    write_compatibility_report,
)
from installer.common import decode_process_output, redact_command, run_command
from installer.models import CommandResult
from installer.python_compatibility import (
    PythonInterpreter,
    inspect_python_interpreter,
    run_python_isolation_test,
    select_python_interpreter,
)
from installer.versioning import parse_version, version_at_least


def _python_runner(version: tuple[int, int, int]):
    def run(command, **_kwargs):
        argv = [str(item) for item in command]
        if argv[-2:] == ["pip", "--version"]:
            return CommandResult(argv, 0, "pip 25.1 from isolated/pip", "")
        if "-c" in argv:
            payload = {
                "executable": argv[0], "version": ".".join(map(str, version)),
                "version_info": list(version), "implementation": "CPython",
                "architecture": "64-bit", "prefix": str(Path(argv[0]).parent),
                "base_prefix": str(Path(argv[0]).parent), "is_virtual_environment": False,
                "pip_available": True, "venv_available": True,
                "ensurepip_available": True, "ssl_available": True, "tkinter_available": True,
            }
            return CommandResult(argv, 0, json.dumps(payload), "")
        return CommandResult(argv, 1, "", "unexpected")
    return run


def test_version_parser_handles_calendar_custom_and_python_prereleases() -> None:
    assert version_at_least("GROMACS version: 2025.1-custom", "2024")
    assert parse_version("3.14.0rc1") < parse_version("3.14.0")
    assert parse_version("3.13.2") < parse_version("3.14.0a1")
    assert parse_version("3.16.6") > parse_version("3.16.0a0")


def test_python_310_to_313_are_probed_and_future_versions_are_isolated(tmp_path) -> None:
    executable = tmp_path / "中文 Python" / "python.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"fixture")
    for version in ((3, 10, 9), (3, 11, 9), (3, 12, 8), (3, 13, 2)):
        item = inspect_python_interpreter(executable, runner=_python_runner(version))
        assert item.valid and item.supported_bootstrap
    future = inspect_python_interpreter(executable, runner=_python_runner((3, 14, 0)))
    assert future.compatibility_status == "future-version-isolation-required"
    future_316 = inspect_python_interpreter(executable, runner=_python_runner((3, 16, 6)))
    assert future_316.valid and future_316.supported_bootstrap
    assert future_316.compatibility_status == "future-version-isolation-required"
    assert future_316.recommended is False
    old = inspect_python_interpreter(executable, runner=_python_runner((3, 9, 20)))
    assert not old.supported_bootstrap


def test_python_selection_prefers_stable_312_over_newer_unverified() -> None:
    candidates = [
        PythonInterpreter("future", "PATH", True, version_info=(3, 14, 0), supported_bootstrap=True,
                          compatibility_status="future-version-isolation-required"),
        PythonInterpreter("stable", "PATH", True, version_info=(3, 12, 9), supported_bootstrap=True,
                          compatibility_status="compatible", recommended=True),
    ]
    assert select_python_interpreter(candidates).executable == "stable"


def test_python_selection_honours_a_verified_user_path() -> None:
    candidates = [
        PythonInterpreter(
            "stable", "PATH", True, version_info=(3, 12, 9), supported_bootstrap=True,
            compatibility_status="compatible", recommended=True,
        ),
        PythonInterpreter(
            "selected", "user-selected", True, version_info=(3, 11, 9),
            supported_bootstrap=True, compatibility_status="compatible", recommended=True,
        ),
    ]
    assert select_python_interpreter(candidates).executable == "selected"


def test_current_interpreter_probe_uses_absolute_path_and_python_m_pip() -> None:
    item = inspect_python_interpreter(sys.executable)
    assert item.valid and Path(item.executable).is_absolute()
    assert item.version_info and item.version_info >= (3, 10, 0)
    assert item.pip_available and item.venv_available and item.ssl_available


@pytest.mark.parametrize("legacy_encoding", [False, True], ids=["default-encoding", "cp1252"])
def test_current_interpreter_passes_disposable_isolation_test(
    tmp_path, monkeypatch, legacy_encoding: bool,
) -> None:
    if legacy_encoding:
        monkeypatch.setenv("PYTHONUTF8", "0")
        monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    workspace = tmp_path / "带 空格的中文缓存"
    result = run_python_isolation_test(sys.executable, workspace)
    assert result["passed"] is True, json.dumps(
        {key: result.get(key) for key in ("failure", "cleanup_warning", "steps")},
        ensure_ascii=False, indent=2,
    )
    assert result["scientific_binary_dependencies_tested"] is False
    assert result["temporary_environment_removed"] is True
    assert not Path(str(result["temporary_environment"])).exists()


def test_command_result_records_auditable_execution_metadata(tmp_path) -> None:
    result = run_command([sys.executable, "-c", "print('ok')"], cwd=tmp_path)
    assert result.ok and result.stdout.strip() == "ok"
    assert result.executable == sys.executable
    assert Path(result.cwd) == tmp_path.resolve()
    assert result.duration_seconds >= 0 and result.timed_out is False
    assert result.exception is None


def test_windows_utf16_process_output_and_nvidia_driver_are_parsed() -> None:
    raw = "WSL 版本: 2.7.3.0\r\n".encode("utf-16-le")
    assert decode_process_output(raw).startswith("WSL 版本: 2.7.3.0")
    assert _software_version("nvidia-smi", "NVIDIA GeForce GTX 1650, 566.14") == "566.14"


def test_command_log_redacts_proxy_credentials() -> None:
    rendered = redact_command([
        "tool", "--proxy", "https://alice:secret@example.org", "token=private",
    ])
    assert "alice" not in rendered and "secret" not in rendered and "private" not in rendered
    assert rendered.count("<redacted>") >= 2


def _gmx_runner(command, **_kwargs):
    argv = [str(item) for item in command]
    if argv[-1] == "--version":
        return CommandResult(argv, 0, "GROMACS version: 2025.1-custom\nGPU support: CUDA", "")
    if argv[-2:] == ["help", "hbond"]:
        return CommandResult(argv, 1, "", "optional analysis command unavailable")
    return CommandResult(argv, 0, "help ok", "")


def test_gromacs_capabilities_require_core_but_report_optional_analysis(tmp_path) -> None:
    gmx = tmp_path / "gmx.exe"
    gmx.write_bytes(b"fixture")
    report = probe_gromacs_capabilities(gmx, runner=_gmx_runner)
    assert report["version"] == "2025.1-custom"
    assert report["supported"] is True
    assert report["commands"]["hbond"] is False
    assert "hbond" in report["failures"]
    for command in ("insert-molecules", "distance", "mindist", "dssp", "do_dssp", "cluster", "mdmat"):
        assert command in report["commands"]


def test_gromacs_capability_probe_preserves_path_lookup(monkeypatch, tmp_path) -> None:
    executable = tmp_path / "gmx.exe"
    executable.write_bytes(b"gmx")
    observed = []

    def runner(argv, **_kwargs):
        observed.append(argv)
        return _gmx_runner(argv)

    monkeypatch.setattr("installer.compatibility.shutil.which", lambda name: str(executable))
    probe_gromacs_capabilities("gmx", runner=runner)
    assert observed
    assert observed[0][0] == str(executable)


def test_gromacs_capability_list_covers_commands_used_by_workflow() -> None:
    root = Path(__file__).resolve().parents[1]
    used: set[str] = set()
    for folder in ("analysis", "workflow"):
        for path in (root / folder).rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.List, ast.Tuple)):
                    continue
                for index, item in enumerate(node.elts[:-1]):
                    if not (isinstance(item, ast.Name) and item.id in {"gmx", "gmx_executable"}):
                        continue
                    following = node.elts[index + 1]
                    if isinstance(following, ast.Constant) and isinstance(following.value, str):
                        if not following.value.startswith("-"):
                            used.add(following.value)
    assert used <= set(GROMACS_COMMANDS), sorted(used - set(GROMACS_COMMANDS))


def test_compatibility_reports_are_utf8_json_markdown_and_text(tmp_path) -> None:
    report = {
        "generated_utc": "2026-01-01T00:00:00Z", "python_interpreters": [],
        "gromacs": {}, "software": [], "risks": ["中文路径风险"],
        "recommendations": ["使用私有 Python 3.12"], "fallbacks": ["只生成计划"],
    }
    paths = write_compatibility_report(report, tmp_path)
    assert [path.suffix for path in paths] == [".json", ".md", ".txt"]
    assert "中文路径风险" in paths[0].read_text(encoding="utf-8")
    assert "| Python |" in paths[1].read_text(encoding="utf-8")


def test_cli_and_environment_policy_select_platform_private_python() -> None:
    root = Path(__file__).resolve().parents[1]
    assert "python=3.14" in (root / "environment-python-win.yml").read_text(encoding="utf-8")
    assert '"python=3.14", "tk"' in (root / "Start-AutoGMX.ps1").read_text(encoding="ascii")
    for name in ("environment-python.yml", "environment.yml"):
        assert "python=3.12" in (root / name).read_text(encoding="utf-8")
    visual_wrapper = (root / "visual-install.ps1").read_text(encoding="ascii")
    assert "Start-AutoGMX.ps1" in visual_wrapper
    assert "Find-AutoGMXPython" not in visual_wrapper
    assert '"-3.16"' in (root / "install.ps1").read_text(encoding="ascii")
    assert '"-3.16"' in (root / "run-autogmx.ps1").read_text(encoding="ascii")
    discovery_source = (root / "installer" / "python_compatibility.py").read_text(encoding="utf-8")
    assert '"-3.16"' in discovery_source and '"-3.15"' in discovery_source
    import install
    parser = install.build_parser()
    for command in (
        "python-scan", "python-check", "python-plan", "python-test", "python-repair",
        "python-report",
    ):
        assert parser.parse_args([command]).command == command


def _release_python_sources(root: Path):
    """Walk source, pruning ignored test/build workspaces before descent."""
    excluded = {
        "build", "dist", ".build-venv-exe", ".test-venv", ".audit-venv", "vendor",
        "tests", ".git", "__pycache__", ".pytest_cache",
        ".autogmx_preview_sessions", ".superpowers",
    }
    scratch_prefixes = (
        ".pytest", "pytest-tmp-", ".test-", ".task", ".tmp", ".review",
        ".t9", "task", "tmp", "fresh-extract-", "linux-v", "release-v",
        "v0622-anchor-review-",
    )
    for directory, children, filenames in os.walk(root):
        relative = Path(directory).relative_to(root)
        children[:] = [
            name for name in children
            if name not in excluded
            and not (not relative.parts and (name == "x" or name.startswith(scratch_prefixes)))
            and not (relative.parts == ("runtime",) and name == "install")
        ]
        for name in filenames:
            if name.endswith((".py", ".pyw")):
                yield Path(directory) / name


def test_source_scan_skips_ignored_workspaces_but_keeps_active_source(tmp_path: Path) -> None:
    active = tmp_path / "analysis" / "active.py"
    ignored = tmp_path / ".pytest-old" / "stale.py"
    tool_scratch = tmp_path / ".superpowers" / "sdd" / "run" / "stale.py"
    active.parent.mkdir()
    ignored.parent.mkdir()
    tool_scratch.parent.mkdir(parents=True)
    active.write_text("pass\n", encoding="utf-8")
    ignored.write_text("import imp\n", encoding="utf-8")
    tool_scratch.write_text("import imp\n", encoding="utf-8")
    assert list(_release_python_sources(tmp_path)) == [active]


def test_source_avoids_removed_stdlib_and_shell_install_patterns() -> None:
    root = Path(__file__).resolve().parents[1]
    banned = (
        "from distutils", "import distutils", "import imp\n",
        "from collections import Mapping", "from collections import MutableMapping",
        'subprocess.run("pip ', "subprocess.run('pip ",
    )
    offenders: list[str] = []
    for path in _release_python_sources(root):
        relative = path.relative_to(root)
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in banned:
            if token in text:
                offenders.append(f"{relative}: {token}")
        tree = ast.parse(text, filename=str(relative))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os" and node.func.attr == "system"
                ):
                    offenders.append(f"{relative}: os.system call")
                if any(
                    keyword.arg == "shell" and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is True for keyword in node.keywords
                ):
                    offenders.append(f"{relative}: shell=True call")
    assert offenders == []
