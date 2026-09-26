"""Qt restart workers, parameter binding and owned-process checks."""

from __future__ import annotations

import copy
from dataclasses import fields
from pathlib import Path
from collections.abc import Mapping

import psutil
from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QSpinBox

from workflow.config import time_to_ps, validate_config
from workflow.md_restart import build_restart_plan, commit_restart
from workflow.resource_control import (
    cpu_threads_from_request, cpu_percent_from_threads,
    memory_limit_gib_from_request, gpu_offload_policy,
)


def registered_process_records(project_root, runtime_state=None):
    """Return only persisted process records for the current project/run.

    The GUI's supervisor ``QProcess`` is not an ownership record.  Destructive
    actions must use the runner's durable records, which include PID creation
    time, project/run identity, process-group identity, and descendants.
    """
    from workflow.runtime_state import ProcessRecord, project_id_for_root, read_runtime_state

    root = Path(project_root).expanduser().resolve()
    payload = runtime_state if runtime_state is not None else read_runtime_state(root)
    if not isinstance(payload, Mapping):
        raise RuntimeError("当前项目没有可核验的运行时进程记录，禁止强制结束。")
    expected_project_id = project_id_for_root(root)
    project_id = payload.get("project_id")
    run_id = payload.get("run_id")
    if project_id != expected_project_id or not isinstance(run_id, str) or not run_id.strip():
        raise RuntimeError("运行时进程记录的项目或运行身份不匹配，禁止强制结束。")
    allowed = {item.name for item in fields(ProcessRecord)}
    records = []
    for raw in payload.get("processes", ()):
        if not isinstance(raw, Mapping):
            continue
        if raw.get("run_id") != run_id or raw.get("project_id") != expected_project_id:
            continue
        data = {key: value for key, value in raw.items() if key in allowed}
        try:
            record = ProcessRecord(**data)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("运行时进程记录格式无效，禁止强制结束。") from exc
        if not record.pid:
            continue
        if record.cwd:
            try:
                if not Path(record.cwd).expanduser().resolve().is_relative_to(root):
                    raise RuntimeError("运行时进程记录不属于当前项目，禁止强制结束。")
            except (OSError, RuntimeError) as exc:
                if isinstance(exc, RuntimeError):
                    raise
                raise RuntimeError("无法核验运行时进程记录路径，禁止强制结束。") from exc
        records.append(record)
    if not records:
        raise RuntimeError("当前运行没有可核验的已注册进程记录，禁止强制结束。")
    return tuple(records)


def force_registered_project_process_tree(*, project_root, config_path=None, runtime_state=None):
    """Force only runner-registered process trees for the current run.

    ``workflow.process_control`` performs live PID/create-time/cwd/group and
    descendant identity validation.  The GUI supplies the persisted records;
    it never derives ownership from executable names or the supervisor alone.
    """
    from workflow import process_control

    records = registered_process_records(project_root, runtime_state=runtime_state)
    results = []
    for record in records:
        if record.state in {"STOPPED_SAFE", "PROCESS_EXITED", "CHECKPOINT_VALID"} and record.alive is not True:
            continue
        results.append(process_control.force_stop(record))
    if not results:
        raise RuntimeError("当前运行的已注册进程均已退出，未执行强制结束。")
    return tuple(results)


RESTART_FIELDS = {
    "temperature": ("simulation", "temperature_K"),
    "pressure": ("simulation", "pressure_bar"),
    "timestep": ("simulation", "timestep_fs"),
    "hmr": ("simulation", "mass_repartition_factor"),
    "em_steps": ("simulation", "minimization_steps"),
    "em_force_tolerance": ("simulation", "em_force_tolerance_kj_mol_nm"),
    "nvt_time": ("simulation", "nvt_time_ps"),
    "npt_time": ("simulation", "npt_time_ps"),
    "trajectory_interval": ("simulation", "trajectory_interval_ps"),
    "energy_interval": ("simulation", "energy_interval_ps"),
    "equilibration_restraints": ("simulation", "position_restraints"),
    "production_restraints": ("simulation", "production_position_restraints"),
    "production_restraint_reason": ("simulation", "production_restraint_reason"),
    "replicas": ("simulation", "replicas"),
    "random_seed": ("simulation", "random_seed"),
    "rmsd_reference_mode": ("analysis", "rmsd_reference_mode"),
    "require_stable_npt": ("equilibration", "require_stable_before_production"),
    "cpu_limit_mode": ("hardware", "cpu_limit_mode"),
    "cpu_limit_value": ("hardware", "cpu_limit_value"),
    "memory_limit_mode": ("hardware", "memory_limit_mode"),
    "memory_limit_value": ("hardware", "memory_limit_value"),
    "gpu": ("hardware", "use_gpu"),
    "gpu_device": ("hardware", "gpu_id"),
    "gpu_target_percent": ("hardware", "gpu_target_percent"),
    "auto_benchmark": ("hardware", "auto_benchmark"),
    "benchmark_steps": ("hardware", "benchmark_steps"),
    "benchmark_goal": ("hardware", "benchmark_goal"),
    "max_parallel_replicas": ("hardware", "max_parallel_replicas"),
    "benchmark_cuda_graphs": ("hardware", "benchmark_cuda_graphs"),
    "production_cuda_graphs": ("hardware", "cuda_graphs"),
}


def control_value(control):
    if isinstance(control, QCheckBox):
        return control.isChecked()
    if isinstance(control, QComboBox):
        return control.currentData()
    if isinstance(control, QLineEdit):
        return control.text().strip()
    return control.value()


def set_control_value(control, value):
    if isinstance(control, QCheckBox):
        control.setChecked(bool(value))
    elif isinstance(control, QComboBox):
        index = control.findData(value)
        if index < 0:
            control.addItem(str(value), value)
            index = control.count() - 1
        control.setCurrentIndex(index)
    elif isinstance(control, QLineEdit):
        control.setText(str(value or ""))
    elif value is not None:
        value = int(value) if isinstance(control, QSpinBox) else float(value)
        control.setRange(min(control.minimum(), value), max(control.maximum(), value))
        control.setValue(value)


def hydrate_restart_controls(page, config):
    names = [*RESTART_FIELDS, "duration_value", "duration_unit", "duration_preset"]
    controls = [getattr(page, name) for name in names]
    blocked = [(control, control.blockSignals(True)) for control in controls]
    try:
        for name, (section, key) in RESTART_FIELDS.items():
            value = config.get(section, {}).get(key)
            if value is None:
                continue
            if name == "hmr":
                value = float(value) > 1
            elif key.endswith("_ps"):
                value = time_to_ps(value, default_unit="ps")
            set_control_value(getattr(page, name), value)
        set_control_value(page.duration_unit, "ns")
        set_control_value(page.duration_value, time_to_ps(
            config.get("simulation", {}).get("production_time_ns", 100), default_unit="ns",
        ) / 1000)
        page.duration_preset.setCurrentIndex(0)
        page.cpu_limit_value.setSuffix(" %" if page.cpu_limit_mode.currentData() == "percent" else " 线程")
        page.memory_limit_value.setSuffix(" %" if page.memory_limit_mode.currentData() == "percent" else " GiB")
        page._last_cpu_limit_mode = page.cpu_limit_mode.currentData()
        page._last_memory_limit_mode = page.memory_limit_mode.currentData()
    finally:
        for control, previous in blocked:
            control.blockSignals(previous)
    return {name: control_value(getattr(page, name)) for name in names if name != "duration_preset"}


def restart_proposal(page, baseline, displayed):
    proposed = copy.deepcopy(baseline)
    changed = {name for name, value in displayed.items() if control_value(getattr(page, name)) != value}
    for name in changed & RESTART_FIELDS.keys():
        section, key = RESTART_FIELDS[name]
        value = control_value(getattr(page, name))
        if name == "hmr":
            value = 3.0 if value else 1.0
        proposed.setdefault(section, {})[key] = value
    if changed & {"duration_value", "duration_unit"}:
        proposed.setdefault("simulation", {})["production_time_ns"] = page._duration_text()
    if "production_restraints" in changed:
        proposed["simulation"]["allow_production_restraints"] = page.production_restraints.isChecked()
    hardware = proposed.setdefault("hardware", {})
    if changed & {"cpu_limit_mode", "cpu_limit_value"}:
        threads = cpu_threads_from_request(page.cpu_limit_mode.currentData(), page.cpu_limit_value.value(), logical_cpus=page._logical_cpus)
        hardware.update(openmp_threads=threads, cpu_target_percent=cpu_percent_from_threads(threads, logical_cpus=page._logical_cpus))
    if changed & {"memory_limit_mode", "memory_limit_value"}:
        mode, value = page.memory_limit_mode.currentData(), page.memory_limit_value.value()
        hardware["memory_limit_gib"] = memory_limit_gib_from_request(mode, value, total_gib=page._total_memory_gib)
        hardware["memory_limit_percent"] = value if mode == "percent" else None
    if changed & {"gpu", "gpu_device", "gpu_target_percent"}:
        enabled = page.gpu.isChecked()
        target = page.gpu_target_percent.value() if enabled else 0
        policy = gpu_offload_policy(target)
        hardware.update(use_gpu=enabled, gpu_id=page.gpu_device.value() if enabled else None,
                        gpu_target_percent=target, gpu_offload_policy=policy, gpu_priority=policy == "gpu-priority")
    validate_config(proposed)
    return proposed


def format_restart_plan(plan):
    stages = ["em", "heating", "nvt", "npt", "md"]
    heating = plan.new_config.get("workflow", {}).get("protocol", {}).get("heating", {})
    if not heating.get("enabled") or float(heating.get("duration_ps", 0) or 0) <= 0:
        stages.remove("heating")
    lines = [f"项目：{plan.project_root}", "参数变化："]
    lines.extend(f"  {item.path}: {item.before} → {item.after}" for item in plan.changes)
    if not plan.changes:
        lines.append("  无有效参数变化；创建新的生产尝试。")
    lines.append("每个重复的复用/重建：")
    for row in plan.replicas:
        later = stages[stages.index(row.restart_from):] if row.restart_from in stages else ["prepare", *stages]
        lines.append(f"  重复 {row.replica}：复用至 {row.reuse_through or '无'}；重建 {' → '.join(later)}")
        lines.extend(f"    {reason}" for reason in row.reasons)
    mode = "归档旧结果" if plan.retention == "archive" else "永久删除"
    lines.extend([f"旧结果处理：{mode}", f"最早执行阶段：{plan.earliest_stage}", "文件清单："])
    lines.extend(f"  {item.relative_path}（{item.size_bytes:,} 字节）" for item in plan.artifacts)
    lines.extend(f"  {marker.relative_to(plan.project_root)}（检查点）" for marker in plan.invalidated_markers)
    total = sum(item.size_bytes for item in plan.artifacts) + sum(marker.stat().st_size for marker in plan.invalidated_markers)
    count = sum(sum(1 for child in (plan.project_root / item.relative_path).rglob('*') if child.is_file())
                if (plan.project_root / item.relative_path).is_dir() else 1 for item in plan.artifacts)
    lines.append(f"共 {count + len(plan.invalidated_markers)} 个文件，{total:,} 字节")
    return "\n".join(lines)


class RestartWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)
    done = Signal()

    def __init__(self, *, plan=None, planning=None):
        super().__init__()
        self.plan = plan
        self.planning = planning

    @Slot()
    def run(self):
        try:
            if self.plan is None:
                plan = build_restart_plan(**self.planning)
                result = (plan, format_restart_plan(plan))
            else:
                result = commit_restart(self.plan)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.done.emit()


class OwnedWorkflowProcess:
    def __init__(self, process_id, config_path):
        self.root = psutil.Process(int(process_id))
        self.config_path = Path(config_path).resolve()
        self.check_identity()
        self.members = {self.root.pid: self.root}
        self.refresh()

    def check_identity(self):
        args = self.root.cmdline()
        try:
            config_arg = args[args.index("--config") + 1]
        except (ValueError, IndexError) as exc:
            raise RuntimeError("当前进程缺少项目配置标识") from exc
        if Path(config_arg).resolve() != self.config_path:
            raise RuntimeError("当前进程不属于所选项目")

    def refresh(self):
        if self.root.is_running():
            try:
                for child in self.root.children(recursive=True):
                    self.members[child.pid] = child
            except psutil.NoSuchProcess:
                pass

    def alive(self):
        self.refresh()
        running = []
        for process in self.members.values():
            try:
                if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                    running.append(process)
            except psutil.NoSuchProcess:
                pass
        return running

    def force(self):
        if self.root.is_running():
            self.check_identity()
        running = self.alive()
        if any(process.name().lower() == "wsl.exe" for process in running):
            raise RuntimeError("检测到 WSL 命令，请使用安全停止以等待 Linux 端退出。")
        suspended = []
        terminated = set()
        try:
            while True:
                pending = [process for process in self.alive() if process not in suspended]
                if not pending:
                    break
                for process in pending:
                    try:
                        process.suspend()
                        suspended.append(process)
                    except psutil.NoSuchProcess:
                        pass
            for process in reversed(suspended):
                try:
                    process.kill()
                    terminated.add(process)
                except psutil.NoSuchProcess:
                    pass
        finally:
            for process in suspended:
                if process in terminated:
                    continue
                try:
                    if process.is_running():
                        process.resume()
                except psutil.NoSuchProcess:
                    pass


def force_owned_project_process_tree(*, owner: OwnedWorkflowProcess, project_root, config_path) -> None:
    """Force only a verified project's owned process tree.

    The GUI intentionally delegates destructive work here with both project and
    config identities.  This is not a system-wide executable-name kill path.
    """
    root = Path(project_root).resolve()
    config = Path(config_path).resolve()
    if not config.is_relative_to(root):
        raise RuntimeError("项目配置不属于当前项目，禁止强制结束。")
    if owner.config_path != config:
        raise RuntimeError("进程所有者不属于当前项目配置，禁止强制结束。")
    owner.check_identity()
    owner.force()


def ensure_no_untracked_project_process(project_root, config_path, tracked=()):
    project_root = Path(project_root).resolve()
    config_path = Path(config_path).resolve()
    for process in psutil.process_iter(["pid", "name", "cmdline", "cwd"]):
        if process.pid in tracked:
            continue
        args = process.info.get("cmdline") or []
        try:
            if "--config" in args and Path(args[args.index("--config") + 1]).resolve() == config_path:
                raise RuntimeError(f"项目仍由进程 {process.pid} 运行，请在原窗口停止后重试。")
        except (IndexError, OSError, TypeError, ValueError):
            continue
        name = (process.info.get("name") or "").lower()
        cwd = process.info.get("cwd")
        if name in {"gmx", "gmx.exe", "gmx_mpi", "gmx_mpi.exe", "mdrun", "mdrun.exe"} and cwd:
            try:
                in_project = Path(cwd).resolve().is_relative_to(project_root)
            except (OSError, RuntimeError, TypeError, ValueError):
                in_project = False
            if in_project:
                raise RuntimeError(f"项目中仍有 GROMACS 进程 {process.pid}，请先停止。")
