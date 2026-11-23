"""Main-window startup and installed/missing GROMACS regressions (0.5.14)."""

from __future__ import annotations

import ast
import faulthandler
import importlib
import json
import sys
import types
from contextlib import nullcontext
from pathlib import Path

from installer.models import SystemProfile
from installer.planner import plan_install


ROOT = Path(__file__).resolve().parents[1]


def test_gui_fault_log_survives_the_next_clean_launch(tmp_path, monkeypatch):
    from app import main as gui

    monkeypatch.setenv("AUTOGMX_RUNTIME_PREFIX", str(tmp_path))
    enable = faulthandler.enable
    opened_logs = []

    def track_enable(*, file):
        enable(file=file)
        if file is not sys.stderr:
            opened_logs.append(file)

    monkeypatch.setattr(faulthandler, "enable", track_enable)
    with gui._capture_gui_faults():
        log = opened_logs[-1]
        assert faulthandler.is_enabled()
        faulthandler.dump_traceback(file=log)
    previous = Path(log.name)
    assert log.closed
    evidence = previous.read_bytes()
    assert b"test_gui_fault_log_survives_the_next_clean_launch" in evidence

    with gui._capture_gui_faults():
        clean_log = Path(opened_logs[-1].name)
        assert clean_log != previous
    assert not clean_log.exists()
    assert previous.read_bytes() == evidence


def test_windowless_gui_startup_error_keeps_traceback(tmp_path, monkeypatch):
    from app import main as gui

    monkeypatch.setenv("AUTOGMX_RUNTIME_PREFIX", str(tmp_path))
    monkeypatch.setattr(gui, "_capture_gui_faults", nullcontext)
    monkeypatch.setitem(sys.modules, "PySide6.QtWidgets", None)
    monkeypatch.setattr(sys, "stderr", None)

    assert gui.main() == 2
    text = gui.error_log_path().read_text(encoding="utf-8")
    assert "ModuleNotFoundError" in text
    assert "PySide6.QtWidgets" in text


class _QtDummy:
    """Small headless Qt stand-in used only to execute the home-page builder."""

    def __init__(self, *_args, **_kwargs) -> None:
        pass

    def __getattr__(self, _name: str):
        return _QtDummy()

    def __call__(self, *_args, **_kwargs):
        return _QtDummy()


class _QtProcess(_QtDummy):
    ExitStatus = int
    ProcessError = int


class _QtModule(types.ModuleType):
    def __getattr__(self, name: str):
        if name == "Qt":
            return _QtDummy()
        if name == "QProcess":
            return _QtProcess
        if name == "Signal":
            return lambda *_args, **_kwargs: _QtDummy()
        if name == "Slot":
            return lambda *_args, **_kwargs: (lambda function: function)
        return _QtDummy


def _profile(*, command: str | None = None, version: str | None = None) -> SystemProfile:
    return SystemProfile(
        os_name="Windows",
        os_version="11",
        architecture="amd64",
        distribution=None,
        is_wsl=False,
        cpu_model="test",
        cpu_cores=8,
        memory_gib=16,
        disk_free_gib=100,
        is_admin=False,
        tools={"wsl": "wsl.exe", "wsl_distribution": "Ubuntu-24.04"},
        gromacs_version=version,
        gromacs_command=command,
    )


def test_home_defines_runtime_status_in_its_own_scope_before_use() -> None:
    """Catch the exact 0.5.13 crash without requiring Qt on the test host."""
    tree = ast.parse((ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8"))
    main_window = next(
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "MainWindow"
    )
    home = next(
        node for node in main_window.body
        if isinstance(node, ast.FunctionDef) and node.name == "_home"
    )
    stores = [
        node for node in ast.walk(home)
        if isinstance(node, ast.Name) and node.id == "runtime_status" and isinstance(node.ctx, ast.Store)
    ]
    loads = [
        node for node in ast.walk(home)
        if isinstance(node, ast.Name) and node.id == "runtime_status" and isinstance(node.ctx, ast.Load)
    ]
    assert stores, "MainWindow._home() must define runtime_status locally"
    assert loads, "MainWindow._home() must add runtime_status to the page"
    assert min(node.lineno for node in stores) < min(node.lineno for node in loads)


def test_live_gui_diagnostics_require_real_failure_evidence() -> None:
    tree = ast.parse((ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8"))
    readers = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_read_process_output"
    ]
    assert len(readers) == 1
    calls = [
        node for node in ast.walk(readers[0])
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "diagnose"
    ]
    assert len(calls) == 1
    keyword = next(
        (item for item in calls[0].keywords if item.arg == "require_failure_evidence"),
        None,
    )
    assert keyword is not None
    assert isinstance(keyword.value, ast.Constant) and keyword.value.value is True
    source = ast.unparse(readers[0])
    assert "self.run_mode != 'project-environment'" in source


def test_gui_auto_selects_verified_cuda_and_shows_physical_time_eta() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    assert "self.gpu.setChecked(cuda_default)" in source
    assert "MD 已模拟物理时间" in source
    assert "预计完成" in source
    assert "collect_preparation_activity" in source


def test_gui_exposes_resource_limits_and_actual_usage() -> None:
    source = (ROOT / "app" / "gui" / "main_window.py").read_text(encoding="utf-8")
    for token in (
        "self.cpu_limit_mode", "self.cpu_limit_value",
        "self.memory_limit_mode", "self.memory_limit_value",
        "self.gpu_target_percent", "self.gpu_device",
        "self.resource_usage_label", "collect_resource_snapshot",
    ):
        assert token in source
    assert "CPU 使用上限" in source
    assert "内存软上限" in source
    assert "GPU 卸载强度" in source


def test_home_page_builds_with_and_without_install_record(monkeypatch, tmp_path: Path) -> None:
    """Execute `_home()` for both machines without needing a display server."""
    package = importlib.import_module("app.gui")
    prefix = f"{package.__name__}."
    original_modules = {name: module for name, module in sys.modules.items() if name.startswith(prefix)}
    original_attributes = {
        name: module for name, module in vars(package).items()
        if isinstance(module, types.ModuleType) and module.__name__.startswith(prefix)
    }
    pyside = _QtModule("PySide6")
    pyside.__path__ = []
    monkeypatch.setitem(sys.modules, "PySide6", pyside)
    for name in ("QtCore", "QtGui", "QtWidgets"):
        monkeypatch.setitem(sys.modules, f"PySide6.{name}", _QtModule(f"PySide6.{name}"))

    sys.modules.pop("app.gui.main_window", None)
    sys.modules.pop("app.gui.install_wizard", None)
    try:
        module = importlib.import_module("app.gui.main_window")
        # Computer A: no GROMACS/environment has been installed yet.
        module.RUNTIME_PREFIX = tmp_path / "missing-runtime"
        assert "尚无可读取的安装记录" in module._installed_gromacs_summary()
        module.MainWindow._home(_QtDummy())

        # Computer B: a supported preinstalled gmx.exe was detected and recorded.
        runtime = tmp_path / "existing-runtime"
        install_dir = runtime / "install"
        install_dir.mkdir(parents=True)
        (install_dir / "installation.json").write_text(json.dumps({
            "gromacs_version": "2025.1",
            "gromacs_acceleration": "cuda",
            "gromacs_command": r"F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe",
        }), encoding="utf-8")
        module.RUNTIME_PREFIX = runtime
        summary = module._installed_gromacs_summary()
        assert "2025.1" in summary and "CUDA" in summary
        module.MainWindow._home(_QtDummy())
    finally:
        for name in tuple(sys.modules):
            if name.startswith(prefix) and name not in original_modules:
                sys.modules.pop(name)
        sys.modules.update(original_modules)
        for name, module in tuple(vars(package).items()):
            if isinstance(module, types.ModuleType) and module.__name__.startswith(prefix):
                delattr(package, name)
        vars(package).update(original_attributes)


def test_auto_mode_reuses_supported_gromacs_on_preinstalled_computer() -> None:
    existing = r"F:\gromacsWin\gmx2025.1_GPU\bin\gmx.exe"
    plan = plan_install(
        _profile(command=existing, version="2025.1"),
        Path(r"F:\AutoGMX\runtime"),
        "auto",
    )
    assert plan.mode == "existing"
    assert plan.gromacs_command == existing
    assert "复用" in plan.reason


def test_auto_mode_installs_when_computer_has_no_gromacs() -> None:
    plan = plan_install(
        _profile(),
        Path(r"F:\AutoGMX\runtime"),
        "auto",
        acceleration="auto",
        gromacs_version="2025.4",
    )
    assert plan.mode == "source"
    assert plan.gromacs_command is None
    assert plan.gromacs_prefix.endswith("gromacs-windows")
    assert plan.gromacs_version_request == "2025.4"
    assert plan.gromacs_acceleration in {"cpu", "cuda"}
