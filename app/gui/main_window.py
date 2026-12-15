"""Main project window for installation and end-to-end workflow execution."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from collections.abc import Mapping

from PySide6.QtCore import QByteArray, QObject, QProcess, QSettings, QSignalBlocker, QThread, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QDesktopServices, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QInputDialog, QLabel, QLayout, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter,
    QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .install_wizard import InstallWizard
from .safe_inputs import StructurePathEdit, WheelSafeComboBox, WheelSafeDoubleSpinBox, WheelSafeSpinBox
from .docking_page import DockingPage
from .research_page import ResearchPage
from .workspace import (
    ActionGrid, PageHeader, StepState, WorkflowNavigation, WorkspaceFinder, WorkspaceNavigation, WorkspaceTabs, scrollable,
)
from .restart_support import (
    RESTART_FIELDS, OwnedWorkflowProcess, RestartWorker,
    force_registered_project_process_tree,
    hydrate_restart_controls, restart_proposal,
    ensure_no_untracked_project_process,
)
from .heme_panel import HemeWorkflowPanel
from .linux_export_dialog import LinuxExportDialog
from .phosphate_buffer_panel import PhosphateBufferPanel
from .explicit_buffer_panel import ExplicitBufferPanel
from .analysis_dataset_panel import AnalysisDatasetPanel
from .analysis_input_reader import (
    LatestAnalysisInputRead, TopologyCatalogIdentity,
    dataset_input_fingerprints, read_completed_md_discovery, read_dataset_discovery, read_topology_discovery,
    topology_version,
)
from .analysis_comparison_panel import AnalysisComparisonPanel
from .comparison_worker import (
    ComparisonColorRerenderWorker, ComparisonWorker, read_completed_comparison_batch,
)
from .analysis_resume_worker import (
    AnalysisResumeIOWorker, PreparedSingleAnalysis, SingleFrameDecision,
    decode_verified_execution_request,
)
from .analysis_completion_validation import (
    AnalysisCompletionValidationJob, CompletionValidationContext,
    CompletionValidationOutcome, CompletionValidationProgress,
)
from .analysis_command_log import CommandLogTail, LogFragment
from .analysis_resume_dialog import AnalysisResumeDialog
from .analysis_preparation import (
    AnalysisPreparationJob, AnalysisLaunchRecovery, PreparationContext,
    PreparationReady, PreparationOutcome, PreparationProgress,
)
from workflow.file_identity import StrongFileIdentityRegistry, strong_file_identity_scope
from .residue_focus import (
    ResidueFocusDraft,
    ResidueFocusPanel,
    ResidueFocusSelection,
)
from .vmd_box_preview import (
    BoxPreviewSnapshot,
    BoxPreviewUiStatus,
    VmdBoxPreviewController,
)
from .workflow_graph import WorkflowGraphEditor
from .console_page import ConsolePage
from analysis.input_datasets import (
    AnalysisDataset,
    AnalysisDatasetDiscovery,
    DatasetStatus,
)
from analysis.batch_analysis import (
    AnalysisBatchState,
    BatchItemStatus,
    BatchRunItem,
    write_batch_report_atomic,
    write_batch_summary_atomic,
)
from analysis.comparison import ComparisonDatasetResult, ComparisonRequest
from analysis.scientific_identity import ANALYSIS_IMPLEMENTATION_GENERATION
from analysis.resume import (
    acquire_output_lease, read_frozen_request, read_resume_state,
    revalidate_confirmed_resume, persist_confirmed_resume, confirmed_resume_relocations,
    adopt_legacy_resume_under_lease,
    inspect_resume, confirm_resume_state, copy_resume_request_as_new,
    transition_resume_state,
    selected_residue_request_json, big_thesis_request_json,
)
from analysis.residue_selection import ResidueCatalog
from workflow.charge import ChargeResult, charge_from_itp, estimate_component_charge_automatically
from workflow.charmm_gui import CSML_CATALOG_URL, CsmlLookupResult, lookup_component_in_csml
from workflow.components import (
    Component,
    automatic_receptor_components,
    default_selected_ligand_ids,
    identify_components,
    ligand_candidate_components,
    selectable_components,
)
from workflow.diagnostics import diagnose
from workflow.ligand_identity import (
    LigandIdentity, identify_ligand_component, parse_ligand_code_input,
)
from workflow.config import (
    AUTOMATIC_SALTS, MOLECULAR_ION_PRESETS, ORGANIC_SOLVENT_PRESETS,
    PROTEIN_FORCEFIELD_FAMILIES,
    default_config_path, load_config,
    load_yaml,
    nsteps,
    save_yaml,
    time_to_ps,
)
from workflow.control import (
    clear_stop_request, request_stop as legacy_request_stop, stop_request_path, stop_requested,
)
from workflow.runtime_state import read_runtime_state, request_stop
from workflow.md_restart import (
    RestartPlan,
    RestartTransactionError,
    begin_restart_record,
    cancel_restart_record,
    record_restart_stopped,
    assert_restart_ready,
    recover_restart_transaction,
)
from workflow.errors import ConfigurationError, WorkflowCancelled
from workflow.heme import HEME_RESIDUES, embedded_heme_components, inspect_heme_centers
from workflow.heme_plan import MCPB_REQUIRED_COMMANDS, heme_route_capabilities
from workflow.progress import (
    LiveEtaTracker, SimulationProgress, collect_heme_route_progress,
    collect_historical_throughput, collect_preparation_activity,
    collect_simulation_progress,
    estimate_remaining_from_throughput,
    format_live_progress_diagnostic, format_physical_time, format_wall_time,
    read_log_tail, reconcile_simulation_progress,
)
from installer.common import AnalysisEnvironmentCancelled
from installer.install_progress import parse_progress_line
from workflow.resource_control import (
    collect_resource_snapshot, cpu_percent_from_threads, cpu_threads_from_request,
    cuda_graphs_decision,
    gpu_offload_policy, gpu_policy_label, logical_cpu_count,
    memory_limit_gib_from_request, total_memory_gib,
)
from workflow.project_requirements import project_environment_requirements
from workflow.wsl_backend import ligand_backend_mode, should_use_wsl_for_ligand
from workflow.task_readiness import TaskReadiness, executable_stamp, file_stamp, usable_output_parent
from workflow.file_access import open_text_log
from workflow.project_catalog import scan_projects
from workflow.solvent_selection import (
    BUFFER_NAMES, SYSTEM_TYPES, WATER_MODEL_INFO, buffer_preset, compatible_water_models,
)
from version import __version__
from workflow.workflow_templates import (
    apply_workflow_template, available_workflow_templates, load_workflow_template,
)
from workflow.state_machine.compiler import compile_workflow_definition
from workflow.state_machine.store import WorkflowStore
from app.paths import script_process_command
from installer.wsl_ligand_installer import recent_wsl_ligand_environment


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_PREFIX = Path(os.environ.get("AUTOGMX_RUNTIME_PREFIX", ROOT / "runtime")).expanduser().resolve()
POLYMER_TYPES = {"protein", "nucleic acid"}
LOG = logging.getLogger("autogmx.gui")
_RESOURCE_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="autogmx-telemetry")


def _analysis_request_json(value):
    """Convert frozen GUI/domain values to deterministic JSON primitives."""
    if isinstance(value, Path):
        return str(value.expanduser().resolve(strict=False))
    if isinstance(value, Mapping):
        return {str(key): _analysis_request_json(item) for key, item in value.items()}
    if is_dataclass(value):
        return _analysis_request_json(asdict(value))
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_analysis_request_json(item) for item in value]
    if hasattr(value, "value") and not isinstance(value, (str, bytes, bool, int, float)):
        return _analysis_request_json(value.value)
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if hasattr(value, "as_dict") and callable(value.as_dict):
        return _analysis_request_json(value.as_dict())
    return str(value)


def build_single_analysis_request(page) -> dict[str, object]:
    """Snapshot one AnalysisPage before any asynchronous work starts.

    ``input_paths`` intentionally remains a mapping of strings so the whole
    snapshot is JSON serializable.  The I/O worker converts these paths back
    to ``Path`` objects only while hashing them.
    """
    inputs = getattr(page, "_inputs", None)
    if inputs is None:
        raise ValueError("分析输入尚未准备好。")
    output_dir = Path(page._resolved_analysis_output_dir()).expanduser().resolve()
    selected_flags = tuple(str(item) for item in page._selected_flags())
    start_ns = float(page.start_ns.value())
    end_ns = float(page.end_ns.value()) if page.use_end.isChecked() else None
    rmsd_reference_mode = str(page._selected_rmsd_reference_mode())
    multimer_mode = bool(page.multimer_mode.isChecked())
    residue_request = getattr(page, "_frozen_residue_request", None)
    big_request = getattr(page, "_frozen_big_thesis_request", None)
    input_paths: dict[str, list[str]] = {}
    for field_name in ("topology", "trajectory", "coordinates", "energy", "index"):
        value = getattr(inputs, field_name, None)
        if value is not None:
            input_paths[field_name] = [str(Path(value).expanduser().resolve())]
    for role, values in getattr(inputs, "support_files", {}).items():
        input_paths.setdefault(f"support:{role}", []).extend(
            str(Path(value).expanduser().resolve()) for value in values
        )
    request: dict[str, object] = {
        "selected_flags": list(selected_flags),
        "inputs_snapshot": _analysis_request_json(inputs),
        "selection": list(getattr(page, "_frozen_selection", ())),
        "start_ns": start_ns,
        "end_ns": end_ns,
        "end_enabled": end_ns is not None,
        "max_analysis_frames": int(page.max_analysis_frames.value()),
        "sampling_mode": str(page.analysis_execution_profile.currentData()),
        "rmsd_reference_mode": rmsd_reference_mode,
        "multimer_mode": multimer_mode,
        "aggregate_fingerprint": _analysis_request_json(
            getattr(page, "_aggregate_fingerprint", None)
        ),
        "analysis_cpu_threads": int(page.analysis_cpu_threads.value()),
        "generate_complex_only": bool(page.generate_complex_only.isChecked()),
        "animation_enabled": "trajectory_animation" in selected_flags,
        "animation_max_frames": int(page.animation_max_frames.value()),
        "animation_fps": int(page.animation_fps.value()),
        "report_language": str(page.report_language.currentData() or "zh"),
        "gmx": str(page._default_gmx()),
        "residue_request": (
            selected_residue_request_json(residue_request)
            if residue_request is not None else None
        ),
        "big_thesis_request": (
            big_thesis_request_json(big_request) if big_request is not None else None
        ),
        "big_thesis_only": bool(getattr(page, "_frozen_big_thesis_only", False)),
    }
    return {
        "schema_version": 1,
        "mode": "single",
        "created_at": datetime.now().astimezone().isoformat(),
        "software": {"name": "AutoGMX", "version": __version__},
        "analysis_generation": ANALYSIS_IMPLEMENTATION_GENERATION,
        "output_dir": str(output_dir),
        "input_paths": input_paths,
        "request": request,
    }


def _freeze_batch_report_value(value):
    """Detach completed Batch report inputs and make containers immutable."""

    if isinstance(value, Mapping):
        return MappingProxyType({
            key: _freeze_batch_report_value(item) for key, item in value.items()
        })
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_batch_report_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_batch_report_value(item) for item in value)
    return value


def _topology_content_fingerprint(path: Path) -> tuple[str, int, str]:
    """Hash topology content so replacing a TPR at one path invalidates GUI data."""
    topology = Path(path).expanduser().resolve()
    before = topology.stat()
    digest = hashlib.sha256()
    with topology.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    after = topology.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise OSError("TPR 在读取残基目录期间发生变化，请重新刷新。")
    return str(topology), int(after.st_size), digest.hexdigest()


def _process_is_alive(pid: object) -> bool:
    """Check only the process explicitly launched for the current VMD session."""
    try:
        process_id = int(pid)
    except (TypeError, ValueError):
        return False
    if process_id <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.argtypes = (
                ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong,
            )
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.GetExitCodeProcess.argtypes = (
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong),
            )
            kernel32.GetExitCodeProcess.restype = ctypes.c_int
            kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
            kernel32.CloseHandle.restype = ctypes.c_int
            handle = kernel32.OpenProcess(0x1000, False, process_id)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except (AttributeError, OSError, ValueError):
            return False
    try:
        os.kill(process_id, 0)
    except (OSError, PermissionError, ProcessLookupError):
        return False
    return True


def analysis_phase_percent(message: str) -> float | None:
    """Map exact analysis phase prefixes to progress without substring traps."""
    phase_marks = (
        ("准备坐标", 2.0),
        ("长轨迹自动加速", 3.0),
        ("分析采样", 3.0),
        ("无法预读轨迹帧数", 3.0),
        ("检测当前 GROMACS", 4.0),
        ("距离/接触执行计划", 5.0),
        ("轨迹预处理", 6.0),
        ("距离/接触实际模式", 80.0),
        ("生成覆盖完整时间范围的整体轨迹动画", 82.0),
        ("绘图与导出 CSV", 86.0),
        ("分析自由能盆地", 91.0),
        ("绘制 DCCM 矩阵", 93.0),
        ("绘制残基接触矩阵", 95.0),
        ("生成逐图科学解读", 97.0),
        ("完成。", 100.0),
        ("分析完成", 100.0),
    )
    text = str(message).strip()
    return next(
        (value for prefix, value in phase_marks if text.startswith(prefix)),
        None,
    )


def host_dialog_start(current: str | None = None) -> str:
    """Return a host-local folder for native file dialogs.

    Legacy WSL projects may contain ``/mnt/c/...`` paths.  When the GUI is now
    running natively on Windows, translate that starting location back to a
    drive path so users browse their computer rather than a Linux filesystem.
    """
    value = str(current or "").strip()
    if os.name == "nt":
        match = re.match(r"^/mnt/([a-zA-Z])(?:/(.*))?$", value)
        if match:
            remainder = (match.group(2) or "").replace("/", "\\")
            value = f"{match.group(1).upper()}:\\{remainder}"
    if value:
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.parent)
        if candidate.is_dir():
            return str(candidate)
    return str(Path.home())


def project_output_has_blocking_content(
    output: Path,
    active_project_root: Path | None = None,
) -> bool:
    """Protect user data while accepting AutoGMX 0.5.53 preview-only debris."""
    path = Path(output).expanduser().resolve()
    if not path.exists():
        return False
    if not path.is_dir():
        return True
    if active_project_root is not None and path == Path(active_project_root).resolve():
        return False
    if not any(path.iterdir()):
        return False
    from analysis.vmd_integration import is_legacy_box_preview_only_project

    return not is_legacy_box_preview_only_project(path)


def _installation_record(filename: str) -> dict:
    try:
        data = json.loads((RUNTIME_PREFIX / "install" / filename).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _installed_gromacs_summary() -> str:
    """Compact, persistent runtime identity for the home page."""
    config = _installation_record("installation.json")
    if not config:
        return "GROMACS 环境：尚无可读取的安装记录。"
    version = str(config.get("gromacs_version") or "").strip()
    acceleration = str(config.get("gromacs_acceleration") or "unknown").upper()
    if not version:
        checks = _installation_record("installation-report.json").get("checks")
        if isinstance(checks, list):
            version = next(
                (str(item.get("detail") or "") for item in checks if isinstance(item, dict)
                 and item.get("name") == "GROMACS version" and item.get("ok")), "",
            )
    command = str(config.get("gromacs_command") or "未记录")
    proxy = config.get("windows_gmx_proxy") or {}
    proxy_text = ""
    if isinstance(proxy, dict) and proxy:
        user_path = proxy.get("user_path")
        path_applied = isinstance(user_path, dict) and bool(user_path.get("applied"))
        proxy_text = (
            "；Windows PowerShell 命令：gmx（已配置，重新打开 PowerShell 生效）"
            if path_applied else f"；Windows 转接命令：{proxy.get('command') or '已生成但 PATH 未更新'}"
        )
    return (
        f"当前 GROMACS：{version or '版本未记录'}｜构建：{acceleration}｜命令：{command}"
        f"{proxy_text}"
    )


def _installed_gromacs_has_cuda() -> bool:
    """Use the verified installation record to choose the GUI GPU default."""
    config = _installation_record("installation.json")
    acceleration = str(config.get("gromacs_acceleration") or "").strip().lower()
    if acceleration == "cuda":
        return True
    raw = str(config.get("gromacs_version_output") or "")
    if re.search(r"(?im)^\s*GPU support\s*:\s*CUDA\b", raw):
        return True
    selection = config.get("hardware_selection") or {}
    return isinstance(selection, dict) and str(selection.get("selected") or "").strip().lower() == "cuda"


def _tune_console(widget) -> None:
    """Keep console text widgets snappy over long runs: bound the document so
    repaints stay cheap (a huge QPlainTextEdit makes the whole window feel laggy
    to move/drag), and drop undo history since consoles are read-only."""
    widget.setMaximumBlockCount(2000)
    widget.setUndoRedoEnabled(False)


class MultiComponentSelector(QTreeWidget):
    """Compact checkable component list used for multi-role assignment."""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setAlternatingRowColors(True)
        self.setMinimumHeight(100)
        self.itemChanged.connect(lambda _item, _column: self.changed.emit())

    def set_components(
        self, components: list[Component], checked_ids: set[str] | None = None,
    ) -> None:
        checked = checked_ids or set()
        self.blockSignals(True)
        self.clear()
        for component in components:
            item = QTreeWidgetItem([
                f"{component.label} | {component.kind} | {component.atom_count} atoms"
            ])
            item.setData(0, Qt.UserRole, component.id)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            item.setCheckState(0, Qt.Checked if component.id in checked else Qt.Unchecked)
            self.addTopLevelItem(item)
        self.blockSignals(False)

    def checked_ids(self) -> list[str]:
        return [
            str(item.data(0, Qt.UserRole))
            for index in range(self.topLevelItemCount())
            for item in [self.topLevelItem(index)]
            if item.checkState(0) == Qt.Checked
        ]

    def set_checked_ids(self, identifiers: set[str]) -> None:
        self.blockSignals(True)
        for index in range(self.topLevelItemCount()):
            item = self.topLevelItem(index)
            item.setCheckState(
                0, Qt.Checked if str(item.data(0, Qt.UserRole)) in identifiers else Qt.Unchecked,
            )
        self.blockSignals(False)

    def count(self) -> int:
        return self.topLevelItemCount()


class CsmlLookupWorker(QObject):
    """Run the read-only CHARMM-GUI catalogue request off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, component, atoms, cache_dir: Path, charge_hint: float | None) -> None:
        super().__init__()
        self.component = component
        self.atoms = atoms
        self.cache_dir = cache_dir
        self.charge_hint = charge_hint

    @Slot()
    def run(self) -> None:
        try:
            result = lookup_component_in_csml(
                self.component,
                self.atoms,
                self.cache_dir,
                charge_hint=self.charge_hint,
                timeout=8.0,
            )
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class RcsbLigandWorker(QObject):
    """Fetch a ligand structure from RCSB and parameterize it, off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self, code: str, output_dir: Path, config: dict,
        expected_identity: LigandIdentity | None = None,
        net_charge: int | None = None,
    ) -> None:
        super().__init__()
        self.code = code
        self.output_dir = output_dir
        self.config = config
        self.expected_identity = expected_identity
        self.net_charge = net_charge

    @Slot()
    def run(self) -> None:
        try:
            from workflow.runner import CommandRunner
            from workflow.ligand import parameterize_ligand_from_rcsb
            runner = CommandRunner(Path(self.output_dir) / "logs")
            result = parameterize_ligand_from_rcsb(
                self.code, self.output_dir, runner, self.config,
                expected_identity=self.expected_identity,
                net_charge=self.net_charge,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class SelectedLigandWorker(QObject):
    """Parameterize the selected local pose without requiring a CCD identity."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self, source: Path, component_id: str, output_dir: Path,
        config: dict, net_charge: int | None,
    ) -> None:
        super().__init__()
        self.source = source
        self.component_id = component_id
        self.output_dir = output_dir
        self.config = config
        self.net_charge = net_charge

    @Slot()
    def run(self) -> None:
        try:
            from workflow.runner import CommandRunner
            from workflow.ligand import parameterize_selected_ligand
            runner = CommandRunner(Path(self.output_dir) / "logs")
            result = parameterize_selected_ligand(
                self.source,
                self.component_id,
                self.output_dir,
                runner,
                self.config,
                net_charge=self.net_charge,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class SmilesLigandWorker(QObject):
    """Build a ligand's GAFF2 topology from a SMILES string, off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, smiles: str, name: str, net_charge: int, output_dir: Path, config: dict) -> None:
        super().__init__()
        self.smiles = smiles
        self.name = name
        self.net_charge = net_charge
        self.output_dir = output_dir
        self.config = config

    @Slot()
    def run(self) -> None:
        try:
            from workflow.runner import CommandRunner
            from workflow.ligand import parameterize_ligand_from_smiles
            runner = CommandRunner(Path(self.output_dir) / "logs")
            result = parameterize_ligand_from_smiles(
                self.smiles, self.output_dir, runner, self.config,
                molecule_basename=self.name, net_charge=self.net_charge,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class ProjectPage(QWidget):
    analysis_requested = Signal(object)

    """Create a project, launch the full pipeline and monitor its progress."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.components: list[Component] = []
        self.all_components: list[Component] = []
        self._structure_atoms = []
        self.receptor_components: list[Component] = []
        self._last_successful_scan_input: Path | None = None
        self.ligand_identities: dict[str, LigandIdentity] = {}
        self.project_root: Path | None = None
        self.config_path: Path | None = None
        self.active_config: dict | None = None
        self.process: QProcess | None = None
        self._runtime_process: QProcess | None = None
        from workflow.runtime_capabilities import RuntimeCapabilityRegistry
        self.runtime_capabilities = RuntimeCapabilityRegistry()
        self.external_resume_active = False
        self._external_resume_stop_callback = None
        self._external_resume_force_stop_callback = None
        # The default backend deliberately receives the project/config/owned
        # process triple.  Integrations may replace it, but cannot receive an
        # unscoped, image-wide process-kill capability.
        self._force_stop_backend = self._default_force_stop_backend
        self._force_stop_backend_is_default = True
        self._last_safe_stop_state: str | None = None
        self._csml_thread: QThread | None = None
        self._csml_worker: CsmlLookupWorker | None = None
        self._rcsb_thread: QThread | None = None
        self._rcsb_worker: RcsbLigandWorker | None = None
        self._auto_ligand_thread: QThread | None = None
        self._auto_ligand_worker: SelectedLigandWorker | None = None
        self._auto_ligand_started_at = 0.0
        self._smiles_thread: QThread | None = None
        self._smiles_worker: SmilesLigandWorker | None = None
        self._vmd_box_probe_thread: QThread | None = None
        self._vmd_box_probe_worker: QObject | None = None
        self._vmd_box_installation = None
        self._vmd_box_open_after_probe = False
        self._closing = False
        self.run_mode = ""
        self.started_at = 0.0
        self._progress_samples: list[tuple[float, float]] = []
        self._last_eta_seconds: float | None = None
        self._last_eta_scope = ""
        self._live_eta_tracker = LiveEtaTracker()
        self._last_progress_snapshot: SimulationProgress | None = None
        self._diagnosed_causes: set[str] = set()
        self._resource_future = None
        self._resource_request = None
        self._last_resource_snapshot = None
        self._last_resource_sample_at = 0.0
        self._workflow_stop_requested = False
        self._pending_preflight_config: tuple[Path, dict] | None = None
        self._environment_install_continuations = 0
        self._process_start_failed = False
        self._current_process_program = ""
        self._current_process_arguments: list[str] = []
        self._process_stoppable = True
        self._workflow_stop_fallback = QTimer(self)
        self._workflow_stop_fallback.setSingleShot(True)
        self._workflow_stop_fallback.timeout.connect(self._force_stop_workflow_parent)
        self._restart_id: str | None = None
        self._restart_pending_after_stop = False
        self._restart_retention: str | None = None
        self._restart_old_config: dict | None = None
        self._restart_plan: RestartPlan | None = None
        self._restart_editing = False
        self._restart_actual_mode = "already-stopped"
        self._restart_thread = None
        self._restart_worker = None
        self._restart_worker_result = None
        self._restart_worker_error = None
        self._restart_job = None
        self._restart_widget_states = []
        self._restart_displayed = {}
        self._owned_workflow = None
        self._owned_process_error = None
        self._pending_workflow_finish = None
        self._external_resume_process = None
        self._owned_process_timer = QTimer(self)
        self._owned_process_timer.setInterval(500)
        self._owned_process_timer.timeout.connect(self._observe_owned_workflow)
        self._restart_stop_poll = QTimer(self)
        self._restart_stop_poll.setInterval(500)
        self._restart_stop_poll.timeout.connect(self._poll_restart_stopped)

        self.input = StructurePathEdit()
        self.input.setPlaceholderText("拖入结构文件，或点击「选择文件」")
        self.input.setToolTip("一次拖入一个 PDB、GRO、MOL2 或 SDF 文件，放下后自动识别组分。")
        self.input.file_dropped.connect(self._select_input, Qt.QueuedConnection)
        self.output = QLineEdit(str(ROOT / "md_project"))
        self.output.setToolTip(
            "只需选择一次。参数化、MD、分析和报告都保存在这个项目目录的独立子目录中。"
        )
        browse_input = QPushButton("选择文件…")
        browse_input.clicked.connect(self._choose_input)
        browse_output = QPushButton("选择目录…")
        browse_output.clicked.connect(self._choose_output)
        input_row = QHBoxLayout()
        input_row.addWidget(self.input)
        input_row.addWidget(browse_input)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output)
        output_row.addWidget(browse_output)

        self.scan_button = QPushButton("识别组分")
        self.scan_button.clicked.connect(self._scan)
        self.receptor_details = QLabel(
            "请先识别文件。所有识别到的蛋白和核酸链会作为受体自动保留，无需手工分栏。"
        )
        self.receptor_details.setWordWrap(True)

        self.ligand_component = MultiComponentSelector()
        self.ligand_component.changed.connect(self._component_selection_changed)
        self.ligand_details = QLabel(
            "只勾选要进入本次体系的 Ligand。多选表示这些分子共同进入同一次 MD；"
            "不同对接候选应分别建立项目。"
        )
        self.ligand_details.setWordWrap(True)
        self.component_charge_results: dict[str, ChargeResult] = {}
        self.component_summary = QLabel("尚未识别组分。")
        self.component_summary.setWordWrap(True)
        self.primary_ligand = WheelSafeComboBox()
        self.primary_ligand.setEnabled(False)
        self.primary_ligand.setToolTip(
            "该配体单独作为 Ligand/Complex、氢键、距离和 MM/GBSA 的分析对象。"
        )
        self.system_type = WheelSafeComboBox()
        system_type_labels = {
            "protein": "蛋白质", "protein-ligand": "蛋白–配体",
            "protein-protein": "蛋白–蛋白", "DNA": "DNA", "RNA": "RNA",
            "enzyme-substrate": "酶–底物", "metalloenzyme": "金属酶",
            "membrane-protein": "膜蛋白（自动水盒将阻止）", "other": "其他",
        }
        for value in SYSTEM_TYPES:
            self.system_type.addItem(system_type_labels.get(value, value), value)
        self.system_type.setCurrentIndex(self.system_type.findData("protein-ligand"))

        self.ph = WheelSafeDoubleSpinBox()
        self.ph.setRange(2, 12)
        self.ph.setValue(7.4)
        self.ph.setSingleStep(0.1)
        self.parameterization_conditions_note = QLabel(
            "目标 pH 用于确定参数化时的固定质子化状态，并不等同于恒 pH MD。"
            "蛋白力场必须与配体参数家族兼容；每个配体的质子化与净电荷仍需逐个复核。"
        )
        self.parameterization_conditions_note.setWordWrap(True)
        self.parameterization_conditions_note.setObjectName("Hint")
        self.parameterization_conditions_confirmed = QCheckBox(
            "确认 pH 与力场，并复核配体净电荷"
        )
        self.parameterization_conditions_confirmed.setToolTip(self.parameterization_conditions_note.text())
        self.parameterization_conditions_confirmed.setChecked(False)
        self.parameterization_conditions_confirmed.toggled.connect(
            self._update_parameterization_action_state
        )
        self.ph.valueChanged.connect(self._parameterization_condition_changed)

        self.buffer_name = WheelSafeComboBox()
        for value in BUFFER_NAMES:
            self.buffer_name.addItem(str(buffer_preset(value)["label"]), value)
        self.buffer_amount = WheelSafeDoubleSpinBox()
        self.buffer_amount.setRange(0, 1000)
        self.buffer_amount.setValue(0)
        self.buffer_amount.setSuffix(" mM")
        self.buffer_explicit = QCheckBox("显式加入缓冲分子（磷酸盐支持审定参数自动装箱）")
        self.buffer_explicit.setToolTip(
            "不勾选时仅在报告中记录实验缓冲液；显式 phosphate 可导入 H2PO4-/HPO4^2- "
            "审定参数并按 K2HPO4/KH2PO4 比例装箱；其他缓冲液可导入 1–4 种固定"
            "质子化形态的审定参数，按比例真实装箱。"
        )
        self.buffer_explicit.setEnabled(False)
        self.buffer_info = QLabel()
        self.buffer_info.setWordWrap(True)
        self.buffer_info.setObjectName("Hint")
        self.phosphate_buffer_panel = PhosphateBufferPanel(self)
        self.phosphate_buffer_panel.set_target_ph(self.ph.value())
        self.explicit_buffer_panel = ExplicitBufferPanel(self)
        self.buffer_name.currentIndexChanged.connect(self._update_phosphate_buffer_state)
        self.buffer_explicit.toggled.connect(self._update_phosphate_buffer_state)
        self.ph.valueChanged.connect(self._update_phosphate_buffer_state)
        self._update_phosphate_buffer_state()

        self.salt_component = WheelSafeComboBox()
        self.salt_component.addItem("NaCl（氯化钠）", "NaCl")
        self.salt_component.addItem("KCl（氯化钾）", "KCl")
        self.salt_component.addItem("无额外体相盐", None)
        self.salt_component.setToolTip(
            "这里只选择可由 GROMACS 直接加入的单原子体相盐 NaCl/KCl。"
            "NH₄Cl 等多原子分子离子统一在下方“附加组分”选择，避免同一盐被设置两次。"
            "无额外体相盐时，是否加入最少中和离子仍由“电荷处理”决定。"
        )
        self.salt_component.currentIndexChanged.connect(self._salt_component_changed)
        self.no_external_salt = QCheckBox("无任何外加盐（快捷设置）")
        self.no_external_salt.setToolTip(
            "关闭体相 NaCl/KCl 和附加 NH₄Cl/其他分子盐；自动中和仍按“电荷处理”设置执行。"
        )
        self.no_external_salt.toggled.connect(self._no_external_salt_toggled)
        self.salt_amount = WheelSafeDoubleSpinBox()
        self.salt_amount.setRange(0, 5000)
        self.salt_amount.setValue(150)
        self.salt_amount.setSuffix(" mM")
        self.salt_neutralize = QCheckBox("自动中和体系净电荷")
        self.salt_neutralize.setChecked(True)

        self.solution_kind = WheelSafeComboBox()
        self.solution_kind.addItem("无附加组分（不改变上方体相盐）", "none")
        self.solution_kind.addItem("多原子分子离子盐（如 NH₄Cl，需审定参数）", "molecular-ion")
        self.solution_kind.addItem("有机共溶剂（审定参数后自动装箱）", "organic-solvent")
        self.solution_component = WheelSafeComboBox()
        self.solution_amount = WheelSafeDoubleSpinBox()
        self.solution_amount.setDecimals(3)
        self.solution_unit = WheelSafeComboBox()
        for label in ("% v/v", "% w/w", "mol%"):
            self.solution_unit.addItem(label, label)
        self.solution_molar_mass = WheelSafeDoubleSpinBox()
        self.solution_molar_mass.setRange(0, 2000)
        self.solution_molar_mass.setDecimals(4)
        self.solution_molar_mass.setSuffix(" g/mol")
        self.solution_density = WheelSafeDoubleSpinBox()
        self.solution_density.setRange(0, 5.0)
        self.solution_density.setDecimals(4)
        self.solution_density.setSuffix(" g/mL")
        self.solution_molecular_charge = WheelSafeSpinBox()
        self.solution_molecular_charge.setRange(-8, 8)
        self.solution_molecular_charge.setValue(1)
        self.solution_counterion = WheelSafeComboBox()
        self.solution_counterion.setEditable(True)
        self.solution_counterion.addItems(["CL", "BR", "I", "NA", "K", "MG", "CA"])
        self.solution_counterion_charge = WheelSafeSpinBox()
        self.solution_counterion_charge.setRange(-8, 8)
        self.solution_counterion_charge.setValue(-1)
        self.solvent_forcefield_family = WheelSafeComboBox()
        self.solvent_forcefield_family.addItem("请选择并确认参数来源…", None)
        self.solvent_forcefield_family.addItem("AMBER / GAFF 系", "amber")
        self.solvent_forcefield_family.addItem("CHARMM / CGenFF 系", "charmm")
        self.solvent_forcefield_family.addItem("OPLS / LigParGen 系", "opls")
        self.solvent_forcefield_family.addItem("GROMOS 系（仅导入审定参数）", "gromos")
        self.solvent_itp, solvent_itp_row, solvent_itp_button = self._path_selector(
            "选择溶剂/分子离子 ITP…", "Topology (*.itp)"
        )
        self.solvent_gro, solvent_gro_row, solvent_gro_button = self._path_selector(
            "选择单分子 GRO…", "Coordinates (*.gro)"
        )
        self.solvent_prm, solvent_prm_row, solvent_prm_button = self._path_selector(
            "选择溶剂/分子离子 PRM…", "Parameters (*.prm *.itp)"
        )
        self._solvent_import_controls = (
            (self.solvent_itp, solvent_itp_button),
            (self.solvent_gro, solvent_gro_button),
            (self.solvent_prm, solvent_prm_button),
        )
        self.solution_parameterization = WheelSafeComboBox()
        self.solution_parameterization.addItem("导入已审定的 ITP/GRO 参数", "import")
        self.solution_parameterization.addItem("自动 ACPYPE/GAFF2 参数化（AMBER，实验性）", "acpype")
        self.solution_parameterization.currentIndexChanged.connect(
            self._solution_parameterization_changed
        )
        self.solution_parameterization.activated.connect(self._solution_parameterization_selected)
        self._solution_parameterization_explicit = False
        self.solution_smiles = QLineEdit()
        self.solution_smiles.setPlaceholderText(
            "自动参数化用；预设会自动填充，自定义分子请填规范 SMILES（如 DMSO=CS(C)=O）"
        )
        self.solution_note = QLabel()
        self.solution_note.setWordWrap(True)
        self.solution_kind.currentIndexChanged.connect(self._solution_kind_changed)
        self.solution_component.currentTextChanged.connect(self._solution_component_changed)
        self.solution_unit.currentIndexChanged.connect(self._solution_unit_changed)
        self.system_type.currentIndexChanged.connect(self._update_solvent_summary)
        self.buffer_name.currentIndexChanged.connect(self._update_solvent_summary)
        self.buffer_amount.valueChanged.connect(self._update_solvent_summary)
        self.salt_component.currentIndexChanged.connect(self._update_solvent_summary)
        self.salt_amount.valueChanged.connect(self._update_solvent_summary)
        self.forcefield = WheelSafeComboBox()
        self.forcefield.addItems([
            "amber99sb-ildn", "amber14sb", "charmm36-jul2022", "oplsaa", "gromos54a7",
        ])
        self.water = WheelSafeComboBox()
        self.forcefield.currentTextChanged.connect(self._forcefield_changed)
        self.forcefield.currentTextChanged.connect(self._parameterization_condition_changed)
        self.water.currentTextChanged.connect(self._update_solvent_summary)
        self.solvent_summary = QLabel()
        self.solvent_summary.setWordWrap(True)

        self.structural_water = WheelSafeComboBox()
        self.structural_water.addItem("删除输入中的结晶水（默认，报告警告）", "remove")
        self.structural_water.addItem("要求保留结构水（自动预检将阻止并要求人工体系）", "keep")
        self.structural_water.addItem(
            "仅保留活性中心 0.5 nm 内结构水（自动预检将阻止并要求人工确认）",
            "keep-active-site",
        )
        self.retain_cofactors = QCheckBox("保留已选入 Ligand 栏且参数兼容的辅因子")
        self.retain_cofactors.setChecked(True)
        self.heme_panel = HemeWorkflowPanel(self)
        self.heme_panel.setEnabled(False)
        self.heme_panel.set_project_ph(self.ph.value())
        self.ph.valueChanged.connect(self.heme_panel.set_project_ph)
        self.heme_panel.environmentCheckRequested.connect(
            self._check_heme_route_capabilities,
        )
        self.temperature = WheelSafeDoubleSpinBox()
        self.temperature.setRange(250, 400)
        self.temperature.setValue(300)
        self.temperature.setSuffix(" K")
        self.pressure = WheelSafeDoubleSpinBox()
        self.pressure.setRange(0.1, 100)
        self.pressure.setValue(1.0)
        self.pressure.setSuffix(" bar")

        self.box_type = WheelSafeComboBox()
        self.box_type.addItem("自动比较并采用推荐盒型", "auto")
        self.box_type.addItem("菱形十二面体 dodecahedron", "dodecahedron")
        self.box_type.addItem("立方体 cubic", "cubic")
        self.box_type.addItem("三斜/长方体 triclinic", "triclinic")
        self.box_type.addItem("截角八面体 octahedron", "octahedron")
        self.box_distance = WheelSafeDoubleSpinBox()
        self.box_distance.setRange(0.5, 5.0)
        self.box_distance.setDecimals(2)
        self.box_distance.setSingleStep(0.1)
        self.box_distance.setValue(1.2)
        self.box_distance.setSuffix(" nm")
        self.box_distance.setToolTip(
            "必须至少覆盖当前力场 MDP 的最大非键截断；普通蛋白–配体通常从 1.0–1.2 nm 评估。"
        )
        self.box_summary = QLabel("识别结构后显示盒型体积、水数、总原子数和推荐理由。")
        self.box_summary.setWordWrap(True)
        self.box_summary.setObjectName("Hint")
        self.vmd_box_open_button = QPushButton("打开实时预览")
        self.vmd_box_reconnect_button = QPushButton("重新连接")
        self.vmd_box_close_button = QPushButton("关闭 VMD 预览")
        self.vmd_box_choose_button = QPushButton("选择 VMD…")
        self.vmd_box_open_button.setToolTip("启动一个 VMD 窗口；后续盒型和边距变化会在同一窗口自动更新。")
        self.vmd_box_reconnect_button.setToolTip("VMD 被关闭或异常退出后，重新连接最后一个有效预览会话。")
        self.vmd_box_close_button.setToolTip("只关闭由当前 AutoGMX 会话启动的 VMD 盒子预览。")
        self.vmd_box_choose_button.setToolTip("从当前电脑手动选择并验证 vmd.exe 或 vmd 可执行文件。")
        self.vmd_box_open_button.setAccessibleName("打开 VMD 实时盒子预览")
        self.vmd_box_reconnect_button.setAccessibleName("重新连接 VMD 盒子预览")
        self.vmd_box_close_button.setAccessibleName("关闭 VMD 盒子预览")
        self.vmd_box_choose_button.setAccessibleName("选择 VMD 可执行文件")
        self.vmd_box_reconnect_button.setEnabled(False)
        self.vmd_box_close_button.setEnabled(False)
        self.vmd_box_status = QLabel("尚未导入结构；识别后可查看当前盒子。")
        self.vmd_box_status.setWordWrap(True)
        self.vmd_box_status.setObjectName("BoxPreviewNeutral")
        self.vmd_box_geometry = QLabel("盒型、体积和最小边距将在这里显示。")
        self.vmd_box_geometry.setWordWrap(True)
        self.vmd_box_geometry.setObjectName("Hint")
        vmd_box_buttons = QWidget()
        vmd_box_buttons.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        vmd_box_layout = QHBoxLayout(vmd_box_buttons)
        vmd_box_layout.setContentsMargins(0, 0, 0, 0)
        vmd_box_layout.setSpacing(6)
        vmd_box_layout.addWidget(self.vmd_box_open_button)
        vmd_box_layout.addWidget(self.vmd_box_reconnect_button)
        vmd_box_layout.addWidget(self.vmd_box_close_button)
        vmd_box_layout.addWidget(self.vmd_box_choose_button)
        vmd_box_layout.addStretch(1)
        self._box_preview_controller = VmdBoxPreviewController(
            self._box_preview_snapshot,
            parent=self,
        )
        self._box_preview_controller.status_changed.connect(self._render_box_preview_status)
        self._box_preview_controller.launch_failed.connect(
            lambda message: self.log.appendPlainText(f"VMD 盒子预览启动失败：{message}")
        )
        self.vmd_box_open_button.clicked.connect(self._open_vmd_box_preview)
        self.vmd_box_reconnect_button.clicked.connect(self._box_preview_controller.reconnect)
        self.vmd_box_close_button.clicked.connect(self._box_preview_controller.close_preview)
        self.vmd_box_choose_button.clicked.connect(self._choose_vmd_box_executable)
        self.box_type.currentIndexChanged.connect(self._update_box_recommendation)
        self.box_distance.valueChanged.connect(self._update_box_recommendation)
        self.output.textChanged.connect(self._schedule_box_preview_update)

        self.timestep = WheelSafeComboBox()
        self.timestep.addItem("2 fs（标准）", 2.0)
        self.timestep.addItem("4 fs（仅 HMR，经审查）", 4.0)
        self.hmr = QCheckBox("启用氢质量重分配，mass-repartition-factor=3")
        self.hmr.setEnabled(False)
        self.hmr.setToolTip(
            "GROMACS 2024+ 可通过 mass-repartition-factor 支持 HMR。4 fs 不能只靠普通键约束开启。"
        )
        self.timestep.currentIndexChanged.connect(self._timestep_changed)

        self.em_steps = WheelSafeSpinBox()
        self.em_steps.setRange(100, 10_000_000)
        self.em_steps.setValue(50_000)
        self.em_steps.setSingleStep(10_000)
        self.em_force_tolerance = WheelSafeDoubleSpinBox()
        self.em_force_tolerance.setRange(1, 10_000)
        self.em_force_tolerance.setValue(1000)
        self.em_force_tolerance.setSuffix(" kJ mol⁻¹ nm⁻¹")
        self.nvt_time = WheelSafeDoubleSpinBox()
        self.nvt_time.setRange(1, 100_000)
        self.nvt_time.setValue(1000)
        self.nvt_time.setSuffix(" ps")
        self.npt_time = WheelSafeDoubleSpinBox()
        self.npt_time.setRange(1, 1_000_000)
        self.npt_time.setValue(2000)
        self.npt_time.setSuffix(" ps")
        self.trajectory_interval = WheelSafeDoubleSpinBox()
        self.trajectory_interval.setDecimals(3)
        self.trajectory_interval.setRange(0.001, 100_000)
        self.trajectory_interval.setValue(10)
        self.trajectory_interval.setSuffix(" ps")
        self.energy_interval = WheelSafeDoubleSpinBox()
        self.energy_interval.setDecimals(3)
        self.energy_interval.setRange(0.001, 100_000)
        self.energy_interval.setValue(2)
        self.energy_interval.setSuffix(" ps")
        self._md_multimer_user_override = False
        self._updating_md_multimer_mode = False
        self.md_multimer_mode = QCheckBox("多聚体体系（全部蛋白链＋配体聚合）")
        self.md_multimer_mode.setToolTip(
            "不增加链间约束；只控制 MD 后处理、自动分析和 VMD 的 PBC 聚合。"
        )
        self.md_multimer_status = QLabel("尚未识别蛋白链。")
        self.md_multimer_status.setWordWrap(True)
        self.md_multimer_mode.toggled.connect(self._md_multimer_mode_toggled)
        self.equilibration_restraints = QCheckBox("NVT/NPT 使用位置限制")
        self.equilibration_restraints.setChecked(True)
        self.production_restraints = QCheckBox("生产期继续位置限制（专家，高风险）")
        self.production_restraint_reason = QLineEdit()
        self.production_restraint_reason.setPlaceholderText("启用时必须说明研究目的，不能用来阻止配体移动")
        self.production_restraint_reason.setEnabled(False)
        self.production_restraints.toggled.connect(self.production_restraint_reason.setEnabled)
        self.require_stable_npt = QCheckBox("NPT 窗口不稳定时阻止进入生产 MD")
        self.require_stable_npt.setChecked(True)
        self.require_stable_npt.setToolTip(
            "默认始终生成候选区间和有效样本数供人工审查；勾选后，若可评估数据不稳定则在生产期前停止。"
        )
        self.random_seed = WheelSafeSpinBox()
        self.random_seed.setRange(-1, 2_147_483_000)
        self.random_seed.setValue(-1)
        self.random_seed.setSpecialValueText("-1（GROMACS 自动；每个重复独立）")

        self.ligand_parameter_configs: dict[str, dict[str, object]] = {}
        self._loading_ligand_parameters = False
        self._loaded_ligand_parameter_id: str | None = None
        self.ligand_parameter_target = WheelSafeComboBox()
        self.ligand_parameter_target.currentIndexChanged.connect(
            self._ligand_parameter_target_changed
        )
        self.ligand_method = WheelSafeComboBox()
        if os.name == "nt":
            self.ligand_method.addItem("导入已审定的 ITP/GRO 参数（Windows 默认）", "import")
            self.ligand_method.addItem("自动 ACPYPE/GAFF2（需 WSL2/Linux）", "acpype")
        else:
            self.ligand_method.addItem("自动 ACPYPE/GAFF2（AMBER 路线）", "acpype")
            self.ligand_method.addItem("导入已审定的 ITP/GRO 参数", "import")
        self.ligand_method.currentIndexChanged.connect(self._ligand_method_changed)
        self.ligand_charge_override = QCheckBox("手动指定该配体净电荷")
        self.ligand_charge = WheelSafeSpinBox()
        self.ligand_charge.setRange(-12, 12)
        self.ligand_charge.setEnabled(False)
        self.ligand_charge_override.toggled.connect(self._ligand_method_changed)
        self.ligand_charge.valueChanged.connect(self._store_current_ligand_parameters)
        self.ligand_forcefield_family = WheelSafeComboBox()
        self.ligand_forcefield_family.addItem("请选择并确认参数来源…", None)
        self.ligand_forcefield_family.addItem("AMBER / GAFF 系", "amber")
        self.ligand_forcefield_family.addItem("CHARMM / CGenFF 系", "charmm")
        self.ligand_forcefield_family.addItem("OPLS / LigParGen 系", "opls")
        self.ligand_forcefield_family.addItem("GROMOS 系（仅导入审定参数）", "gromos")
        self.ligand_itp, itp_row, itp_button = self._path_selector("选择 ITP…", "Topology (*.itp)")
        self.ligand_gro, gro_row, gro_button = self._path_selector("选择 GRO…", "Coordinates (*.gro)")
        self.ligand_prm, prm_row, prm_button = self._path_selector("选择 PRM…", "Parameters (*.prm *.itp)")
        self.ligand_parameter_folder = QLineEdit()
        self.ligand_parameter_folder.setReadOnly(True)
        self.ligand_parameter_folder.setPlaceholderText("选择包含当前 Ligand ITP/GRO/PRM 的文件夹…")
        self.ligand_parameter_folder_button = QPushButton("选择参数文件夹并自动匹配")
        self.ligand_parameter_folder_button.setObjectName("Secondary")
        self.ligand_parameter_folder_button.setToolTip(
            "扫描所选文件夹及最多四级子目录，只列出原子数、原子名和顺序一致的 ITP/GRO 组合；"
            "有多套时会要求选择，不会擅自取第一个。"
        )
        self.ligand_parameter_folder_button.clicked.connect(
            self._select_ligand_parameter_folder
        )
        parameter_folder_row = QHBoxLayout()
        parameter_folder_row.addWidget(self.ligand_parameter_folder, 1)
        parameter_folder_row.addWidget(self.ligand_parameter_folder_button)
        self._ligand_import_controls = (
            (self.ligand_itp, itp_button),
            (self.ligand_gro, gro_button),
            (self.ligand_prm, prm_button),
        )
        self.ligand_autofind_button = QPushButton("自动查找配体参数（搜索输入目录中匹配的 ITP/GRO）")
        self.ligand_autofind_button.setObjectName("Secondary")
        self.ligand_autofind_button.setToolTip(
            "按当前配体残基名，在输入文件所在目录及 params/toppar/ligand 等子目录搜索匹配的 ITP，"
            "并自动填入 ITP/GRO/PRM；仍需人工确认参数来源家族与蛋白力场一致。"
        )
        self.ligand_autofind_button.clicked.connect(self._auto_find_ligand_params)
        self.ligand_auto_parameterize_button = QPushButton(
            "反向识别并生成当前配体的 GROMACS 参数"
        )
        self.ligand_auto_parameterize_button.setObjectName("Primary")
        self.ligand_auto_parameterize_button.setToolTip(
            "分离当前选中的对接配体；UNL 等未知残基直接使用当前坐标，"
            "从元素与推断键图生成 SMILES/InChIKey，反向检索 RCSB 后，"
            "经 Open Babel + ACPYPE 生成匹配的 GAFF2 ITP/GRO。仅 AMBER 力场。"
        )
        self.ligand_auto_parameterize_button.clicked.connect(
            self._auto_parameterize_selected_ligand
        )
        self.rcsb_button = QPushButton("从 RCSB 联网获取配体并生成拓扑（GAFF2，需 AMBER）")
        self.rcsb_button.setObjectName("Secondary")
        self.rcsb_button.setToolTip(
            "按配体三字母代码从 RCSB 化学组分库直接下载权威结构（SDF），"
            "再用 Open Babel + ACPYPE 自动生成 GROMACS 拓扑（原生 Windows 经 WSL2）。仅 AMBER 力场。"
        )
        self.rcsb_button.clicked.connect(self._fetch_rcsb_ligand)

        # Inline SMILES search: one row (SMILES + residue name + charge + button).
        self.smiles_input = QLineEdit()
        self.smiles_input.setPlaceholderText("规范 SMILES，如布洛芬 CC(C)Cc1ccc(cc1)C(C)C(=O)O")
        self.smiles_input.returnPressed.connect(self._generate_from_smiles)
        self.smiles_name = QLineEdit("LIG")
        self.smiles_name.setMaximumWidth(64)
        self.smiles_name.setToolTip("配体残基名（字母/数字/下划线，≤20）")
        self.smiles_charge = WheelSafeSpinBox()
        self.smiles_charge.setRange(-8, 8)
        self.smiles_charge.setValue(0)
        self.smiles_charge.setToolTip("分子净电荷（来自 SMILES 的形式电荷）")
        self.smiles_button = QPushButton("生成配体")
        self.smiles_button.setObjectName("Secondary")
        self.smiles_button.setToolTip(
            "由 Open Babel 生成 3D 结构、ACPYPE 赋 GAFF2/AM1-BCC 电荷；仅可搭配 AMBER 蛋白力场。"
        )
        self.smiles_button.clicked.connect(self._generate_from_smiles)
        for field in (self.ligand_itp, self.ligand_gro, self.ligand_prm):
            field.textChanged.connect(self._store_current_ligand_parameters)
        self.ligand_parameter_folder.textChanged.connect(self._store_current_ligand_parameters)
        self.ligand_forcefield_family.currentIndexChanged.connect(
            self._store_current_ligand_parameters
        )
        self.ph.editingFinished.connect(self._refresh_component_charges)
        self.ligand_itp.editingFinished.connect(self._refresh_component_charges)

        self.csml_lookup_button = QPushButton("联网查询 CHARMM-GUI CSML（只读）")
        self.csml_lookup_button.clicked.connect(self._lookup_csml)
        self.csml_open_button = QPushButton("打开 CHARMM-GUI Ligand Reader")
        self.csml_open_button.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl("https://www.charmm-gui.org/?doc=input/ligandrm")
            )
        )
        csml_row = QHBoxLayout()
        csml_row.addWidget(self.csml_lookup_button)
        csml_row.addWidget(self.csml_open_button)
        self.csml_status = QLabel(
            "只查询公开目录，不上传结构；候选的氧化态、质子化和力场必须人工确认。"
        )
        self.csml_status.setWordWrap(True)

        self.qm_enabled = QCheckBox("对一个已选底物启用量化计算")
        self.qm_enabled.toggled.connect(self._qm_enabled_changed)
        self.qm_target = WheelSafeComboBox()
        self.qm_method = WheelSafeComboBox()
        self.qm_method.addItem("GFN2-xTB（推荐）", "gfn2")
        self.qm_method.addItem("GFN1-xTB（较快）", "gfn1")
        self.qm_unpaired = WheelSafeSpinBox()
        self.qm_unpaired.setRange(0, 20)
        self.qm_unpaired.setValue(0)
        self.qm_solvent = WheelSafeComboBox()
        self.qm_solvent.addItem("水溶剂 ALPB", "water")
        self.qm_solvent.addItem("真空/无隐式溶剂", "none")
        from .gaussian_fields import GaussianFields
        self.qm_engine = WheelSafeComboBox()
        self.qm_engine.addItem("xTB 单点能", "xtb")
        self.qm_engine.addItem("Gaussian 几何优化", "gaussian")
        self.qm_engine.currentIndexChanged.connect(lambda: self._qm_enabled_changed(self.qm_enabled.isChecked()))
        self.qm_gaussian_mode = WheelSafeComboBox()
        self.qm_gaussian_mode.addItem("导出 .gjf 输入", "export")
        self.qm_gaussian_mode.addItem("调用本地 Gaussian", "run")
        self.qm_gaussian_mode.currentIndexChanged.connect(lambda: self._qm_enabled_changed(self.qm_enabled.isChecked()))
        self.qm_gaussian_executable = QLineEdit()
        self.qm_gaussian_executable.setPlaceholderText("g16.exe 的绝对路径，或留空检测 PATH")
        self.qm_gaussian_multiplicity = WheelSafeSpinBox()
        self.qm_gaussian_multiplicity.setRange(1, 99)
        self.qm_gaussian = GaussianFields()

        self._applying_duration_preset = False
        self.duration_value = WheelSafeDoubleSpinBox()
        self.duration_value.setDecimals(3)
        self.duration_value.setRange(0.002, 1_000_000)
        self.duration_value.setValue(100)
        self.duration_value.setSingleStep(10)
        self.duration_unit = WheelSafeComboBox()
        self.duration_unit.addItem("ps", "ps")
        self.duration_unit.addItem("ns", "ns")
        self.duration_unit.addItem("μs", "us")
        self.duration_unit.setCurrentIndex(1)
        self.duration_preset = WheelSafeComboBox()
        self.duration_preset.addItem("自定义", None)
        for label, value, unit in (
            ("1 ns", 1.0, "ns"), ("10 ns", 10.0, "ns"),
            ("50 ns", 50.0, "ns"), ("100 ns（常用）", 100.0, "ns"),
            ("200 ns", 200.0, "ns"), ("500 ns", 500.0, "ns"),
            ("1 μs", 1.0, "us"),
        ):
            self.duration_preset.addItem(label, (value, unit))
        self.duration_preset.setCurrentIndex(4)
        duration_row = QHBoxLayout()
        duration_row.addWidget(self.duration_value, 2)
        duration_row.addWidget(self.duration_unit, 1)
        duration_row.addWidget(self.duration_preset, 2)
        self.duration_summary = QLabel()
        self.duration_summary.setWordWrap(True)
        self.duration_summary.setToolTip("此处预览表单设置。专家状态机可在生产 MD 节点单独设置时长和采样参数。")
        self.estimate_trajectory_interval = QPushButton("使用建议间隔")
        self.estimate_trajectory_interval.clicked.connect(self._apply_suggested_trajectory_interval)
        self.trajectory_interval.valueChanged.connect(self._update_duration_summary)
        self.energy_interval.valueChanged.connect(self._update_duration_summary)
        self.nvt_time.valueChanged.connect(self._update_duration_summary)
        self.npt_time.valueChanged.connect(self._update_duration_summary)
        self.duration_preset.currentIndexChanged.connect(self._apply_duration_preset)
        self.duration_value.valueChanged.connect(self._duration_edited)
        self.duration_unit.currentIndexChanged.connect(self._duration_edited)

        self.replicas = WheelSafeSpinBox()
        self.replicas.setRange(1, 100)
        self.replicas.setValue(3)
        self.combine_replicates = QCheckBox("等权联合分析多个重复")
        self.combine_replicates.setChecked(True)
        self.combine_replicates.setToolTip(
            "每个重复先独立分析，再在相同时间窗内抽取相同帧数做等权联合统计；"
            "不会把三条轨迹解释为连续 300 ns。"
        )
        self.generate_combined_replica_trajectory = QCheckBox(
            "生成带重复边界的 VMD 合并轨迹"
        )
        self.generate_combined_replica_trajectory.setChecked(True)
        self.generate_combined_replica_trajectory.setToolTip(
            "输出等权抽帧轨迹和 frame_replica_map.csv。重复边界只用于查看，"
            "不是物理时间连续点。"
        )
        self.combine_replicates.toggled.connect(
            self.generate_combined_replica_trajectory.setEnabled
        )
        self.rmsd_reference_mode = WheelSafeComboBox()
        self.rmsd_reference_mode.addItem("分析区间第一帧（默认推荐）", "first_analyzed_frame")
        self.rmsd_reference_mode.addItem("TPR 参考结构（兼容旧版）", "tpr")
        self.rmsd_reference_mode.setToolTip(
            "RMSD 参考构象。选择“分析区间第一帧”时，参考取自最终有效分析轨迹"
            "（已完成时间窗、抽帧、PBC 处理和拟合）的第 0 帧，因此第一条 RMSD "
            "自然接近 0，真实模拟时间轴保持不变。\n"
            "“TPR 参考结构”保留旧版行为：参考坐标来自输入 TPR。\n"
            "两种参考策略不可直接做定量聚合比较。"
        )
        self.rmsd_reference_mode.setCurrentIndex(0)
        self.replicas.valueChanged.connect(self._replica_analysis_controls_changed)
        self.replicas.valueChanged.connect(self._update_duration_summary)
        self._replica_analysis_controls_changed(self.replicas.value())
        cuda_default = _installed_gromacs_has_cuda()
        self.gpu = QCheckBox("启用 GPU 加速")
        self.gpu.setChecked(cuda_default)
        self.gpu.setToolTip(
            "检测到安装记录中的 CUDA 构建时默认勾选。生产 MD 将请求 "
            "-nb gpu -pme gpu -bonded gpu -update gpu；配体 ACPYPE/Antechamber、"
            "建盒和 grompp 仍是 CPU 任务。" if cuda_default else
            "当前安装记录未确认 CUDA 构建，因此未自动勾选。只有 gmx --version "
            "明确显示 GPU support: CUDA 时才应启用。"
        )

        # Resource controls are expressed in user-friendly percentages/sizes,
        # then converted to the knobs GROMACS actually supports.  In
        # particular, RAM and GPU percentages are monitored/best-effort rather
        # than falsely presented as hard driver-level caps.
        self._logical_cpus = logical_cpu_count()
        self._total_memory_gib = total_memory_gib()
        self.cpu_limit_mode = WheelSafeComboBox()
        self.cpu_limit_mode.addItem("按占用率", "percent")
        self.cpu_limit_mode.addItem("按线程数", "threads")
        self.cpu_limit_value = WheelSafeSpinBox()
        self.cpu_limit_value.setRange(5, 100)
        self.cpu_limit_value.setSuffix(" %")
        initial_cpu_percent = max(
            5, min(100, round(min(8, self._logical_cpus) * 100 / self._logical_cpus)),
        )
        self.cpu_limit_value.setValue(initial_cpu_percent)
        self._last_cpu_limit_mode = "percent"

        self.memory_limit_mode = WheelSafeComboBox()
        self.memory_limit_mode.addItem("按占用率", "percent")
        self.memory_limit_mode.addItem("按容量", "gib")
        self.memory_limit_value = WheelSafeDoubleSpinBox()
        self.memory_limit_value.setRange(10, 95)
        self.memory_limit_value.setDecimals(0)
        self.memory_limit_value.setSuffix(" %")
        self.memory_limit_value.setValue(80)
        self._last_memory_limit_mode = "percent"
        self.memory_limit_value.setToolTip(
            "这是运行监测的软上限，超过时界面会警告。GROMACS 没有可靠的硬内存百分比参数；"
            "强制杀进程可能破坏轨迹，因此 AutoGMX 不会在超过该值时直接终止。"
        )

        self.gpu_target_percent = WheelSafeSpinBox()
        self.gpu_target_percent.setRange(10, 100)
        self.gpu_target_percent.setValue(100)
        self.gpu_target_percent.setSuffix(" %")
        self.gpu_target_percent.setEnabled(cuda_default)
        self.gpu_target_percent.setToolTip(
            "这是任务卸载强度而非显卡驱动的硬占用率：10–39% 为轻度混合，"
            "40–79% 为 CPU/GPU 均衡，80–100% 为 GPU 优先。实际利用率取决于体系规模。"
        )
        self.gpu_device = WheelSafeSpinBox()
        self.gpu_device.setRange(0, 15)
        self.gpu_device.setValue(0)
        self.gpu_device.setPrefix("GPU ")
        self.gpu_device.setEnabled(cuda_default)

        self.auto_benchmark = QCheckBox("生产 MD 前测试最快 GROMACS 参数并自动采用")
        self.auto_benchmark.setChecked(True)
        self.auto_benchmark.setToolTip(
            "NPT 完成后，对当前真实体系的生产 TPR 短跑多组 MPI/OpenMP 与 CPU/GPU "
            "任务放置参数，按日志中的 ns/day 选最快组合。已有生产期 .cpt 时跳过；"
            "组合仅因短时超时而没有排名时采用已成功启动的参数继续。不会改变力场、步长或体系。"
        )
        self.benchmark_steps = WheelSafeSpinBox()
        self.benchmark_steps.setRange(500, 1_000_000)
        self.benchmark_steps.setSingleStep(500)
        self.benchmark_steps.setValue(1000)
        self.benchmark_steps.setSuffix(" 步/组")
        self.benchmark_steps.setToolTip(
            "快速模式默认每组 1000 步、最多 8 组；通常耗时几十秒到几分钟。"
            "更大步数结果更稳定，但测速时间更长。"
        )
        self.benchmark_goal = WheelSafeComboBox()
        self.benchmark_goal.addItem("单条轨迹最快（按单任务 ns/day）", "single")
        self.benchmark_goal.addItem("多重复总采样最快（测试两个并发）", "throughput")
        self.benchmark_goal.setCurrentIndex(1)
        self.benchmark_goal.setToolTip(
            "多重复模式会额外同时短跑两个隔离任务；只有合计 ns/day 比最快单任务"
            "至少高 5% 才并发正式生产。显存占用率不参与评分。"
        )
        self.max_parallel_replicas = WheelSafeSpinBox()
        self.max_parallel_replicas.setRange(1, 2)
        self.max_parallel_replicas.setValue(2)
        self.max_parallel_replicas.setPrefix("最多 ")
        self.max_parallel_replicas.setSuffix(" 个并发")
        self.benchmark_cuda_graphs = QCheckBox("测速时加入 CUDA Graphs（实验性）")
        self.benchmark_cuda_graphs.setChecked(cuda_default)
        self.benchmark_cuda_graphs.setToolTip(
            "检测到 CUDA 构建时默认加入候选，仅给兼容的 GPU-resident 组合设置 "
            "GMX_CUDA_GRAPH=1。候选失败或 ns/day 不占优时会被淘汰，不会强制用于正式 MD。"
        )
        self.production_cuda_graphs = QCheckBox(
            "正式/续跑启用 CUDA Graphs（实验性）"
        )
        self.production_cuda_graphs.setChecked(cuda_default)
        self.production_cuda_graphs.setEnabled(cuda_default)
        self.production_cuda_graphs.setToolTip(
            "这是独立于测速的持久化生产开关。CUDA Graphs 仅降低每步 kernel 启动/"
            "同步开销，对小体系或延迟受限运行通常更明显，数值结果等价。仅 GROMACS "
            "2023+ 的 GPU-priority、PP/PME/bonded/update 全 GPU、单 rank、单 GPU "
            "生产/续跑会设置 GMX_CUDA_GRAPH=1；不支持特性由 GROMACS/AutoGMX 安全回退。"
        )
        self.auto_benchmark.toggled.connect(self._update_benchmark_controls)
        self.benchmark_goal.currentIndexChanged.connect(self._update_benchmark_controls)
        self.production_cuda_graphs.toggled.connect(
            self._update_resource_allocation_summary
        )

        self.resource_allocation_summary = QLabel()
        self.resource_allocation_summary.setWordWrap(True)
        self.resource_allocation_summary.setObjectName("Hint")
        self.resource_allocation_summary.setToolTip(
            "CPU 百分比按逻辑处理器换算为 -ntomp；内存为软上限；GPU 百分比换算为任务卸载策略。"
        )
        self.cpu_limit_mode.currentIndexChanged.connect(self._cpu_limit_mode_changed)
        self.cpu_limit_value.valueChanged.connect(self._update_resource_allocation_summary)
        self.memory_limit_mode.currentIndexChanged.connect(self._memory_limit_mode_changed)
        self.memory_limit_value.valueChanged.connect(self._update_resource_allocation_summary)
        self.gpu.toggled.connect(self._gpu_resource_toggled)
        self.gpu_target_percent.valueChanged.connect(self._update_resource_allocation_summary)
        self.gpu_device.valueChanged.connect(self._update_resource_allocation_summary)
        self._update_benchmark_controls()
        self._update_resource_allocation_summary()
        self.mmgbsa = QCheckBox("运行 MM/GBSA（第三方 gmx_MMPBSA，需独立兼容环境）")
        self.mmgbsa.setToolTip(
            "gmx_MMPBSA 不属于 GROMACS 官方组件。其当前上游安装说明要求 "
            "GROMACS <2026；AutoGMX 不会在 GROMACS 2026 环境中静默运行。"
        )
        self.mmpbsa_executable, mmpbsa_row, _mmpbsa_button = self._path_selector(
            "选择 gmx_MMPBSA…", "Executable (*.exe *.bat *.cmd *.sh)",
        )
        self.mmpbsa_executable.setPlaceholderText(
            "可留空自动从已选分析环境或 PATH 查找",
        )

        self.workflow_mode = WheelSafeComboBox()
        self.workflow_mode.addItem("普通模板模式", "template")
        self.workflow_mode.addItem("专家图形化状态机模式", "expert")
        self.workflow_template = WheelSafeComboBox()
        for template in available_workflow_templates():
            self.workflow_template.addItem(template["title"], template["id"])
        standard_index = self.workflow_template.findData("standard_md")
        if standard_index >= 0:
            self.workflow_template.setCurrentIndex(standard_index)
        self.workflow_template_note = QLabel()
        self.workflow_template_note.setWordWrap(True)
        self.workflow_template_note.setObjectName("Hint")
        self._workflow_controls_loading = False
        self._expert_workflow_definition = None
        self.workflow_mode.currentIndexChanged.connect(self._workflow_mode_changed)
        self.workflow_template.currentIndexChanged.connect(self._workflow_template_changed)

        for hint_label in (
            self.component_summary, self.receptor_details, self.ligand_details,
            self.csml_status, self.solution_note, self.solvent_summary, self.duration_summary,
        ):
            hint_label.setObjectName("Hint")

        def _configure(target: QFormLayout) -> QFormLayout:
            target.setLabelAlignment(Qt.AlignLeft)
            target.setFormAlignment(Qt.AlignTop)
            target.setHorizontalSpacing(16)
            target.setVerticalSpacing(8)
            target.setRowWrapPolicy(QFormLayout.WrapLongRows)
            target.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            return target

        essential_form = _configure(QFormLayout())
        self._essential_form = essential_form
        structure_heading = self._section("结构与组分")
        essential_form.addRow(structure_heading)
        essential_form.addRow("输入结构", input_row)
        essential_form.addRow("项目输出目录", output_row)
        essential_form.addRow("", self.scan_button)
        essential_form.addRow("识别结果", self.component_summary)
        essential_form.addRow("自动保留的受体", self.receptor_details)
        essential_form.addRow("配体（可多选）", self.ligand_component)
        essential_form.addRow(self.ligand_details)
        essential_form.addRow("主配体", self.primary_ligand)

        system_heading = self._section("体系条件")
        essential_form.addRow(system_heading)
        essential_form.addRow("模拟模板", self.workflow_template)
        essential_form.addRow("目标 pH（固定质子化状态）", self.ph)
        for label, left, right in (
            ("力场 / 水模型", self.forcefield, self.water),
            ("体相盐 / 浓度", self.salt_component, self.salt_amount),
            ("温度 / 压力", self.temperature, self.pressure),
        ):
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(left, 1)
            row.addWidget(right, 1)
            essential_form.addRow(label, row)
        essential_form.addRow(self.parameterization_conditions_confirmed)

        self._ligand_form = ligand_form = _configure(QFormLayout())
        ligand_form.setContentsMargins(0, 0, 0, 0)
        ligand_heading = self._section("配体参数")
        essential_form.addRow(ligand_heading)
        self.ligand_empty_hint = QLabel("识别结构并选择配体后可设置参数来源和净电荷。")
        self.ligand_empty_hint.setObjectName("Hint")
        self.ligand_empty_hint.setWordWrap(True)
        essential_form.addRow(self.ligand_empty_hint)
        ligand_form.addRow("当前配体", self.ligand_parameter_target)
        ligand_form.addRow("参数来源", self.ligand_method)
        ligand_charge_row = QHBoxLayout()
        ligand_charge_row.addWidget(self.ligand_charge_override)
        ligand_charge_row.addWidget(self.ligand_charge)
        ligand_charge_row.addStretch(1)
        ligand_form.addRow("配体净电荷", ligand_charge_row)
        ligand_form.addRow("参数家族（人工确认）", self.ligand_forcefield_family)
        ligand_form.addRow("导入参数文件夹", parameter_folder_row)
        ligand_form.addRow("ITP", itp_row)
        ligand_form.addRow("GRO（可选）", gro_row)
        ligand_form.addRow("PRM（可选）", prm_row)
        ligand_form.addRow(self.ligand_auto_parameterize_button)
        self._ligand_import_rows = (self.ligand_forcefield_family, parameter_folder_row, itp_row, gro_row, prm_row)
        self._ligand_charge_row = ligand_charge_row
        self.ligand_settings = QWidget()
        self.ligand_settings.setLayout(ligand_form)
        essential_form.addRow(self.ligand_settings)
        smiles_row = QWidget()
        smiles_layout = QHBoxLayout(smiles_row)
        smiles_layout.setContentsMargins(0, 0, 0, 0)
        smiles_layout.setSpacing(6)
        smiles_layout.addWidget(self.smiles_input, 1)
        smiles_layout.addWidget(QLabel("残基名"))
        smiles_layout.addWidget(self.smiles_name)
        smiles_layout.addWidget(QLabel("电荷"))
        smiles_layout.addWidget(self.smiles_charge)
        smiles_layout.addWidget(self.smiles_button)

        production_heading = self._section("生产模拟")
        essential_form.addRow(production_heading)
        essential_form.addRow("生产期时长", duration_row)
        sampling_row = QHBoxLayout()
        sampling_row.addWidget(self.trajectory_interval, 1)
        sampling_row.addWidget(self.estimate_trajectory_interval)
        essential_form.addRow("轨迹输出间隔", sampling_row)
        essential_form.addRow(self.duration_summary)
        essential_form.addRow("独立重复数", self.replicas)
        essential_form.addRow(self.gpu)
        cpu_resource_row = QWidget()
        cpu_resource_layout = QHBoxLayout(cpu_resource_row)
        cpu_resource_layout.setContentsMargins(0, 0, 0, 0)
        cpu_resource_layout.addWidget(self.cpu_limit_mode)
        cpu_resource_layout.addWidget(self.cpu_limit_value, 1)
        memory_resource_row = QWidget()
        memory_resource_layout = QHBoxLayout(memory_resource_row)
        memory_resource_layout.setContentsMargins(0, 0, 0, 0)
        memory_resource_layout.addWidget(self.memory_limit_mode)
        memory_resource_layout.addWidget(self.memory_limit_value, 1)
        gpu_resource_row = QWidget()
        gpu_resource_layout = QHBoxLayout(gpu_resource_row)
        gpu_resource_layout.setContentsMargins(0, 0, 0, 0)
        gpu_resource_layout.addWidget(self.gpu_target_percent, 1)
        gpu_resource_layout.addWidget(self.gpu_device)
        benchmark_row = QWidget()
        benchmark_layout = QHBoxLayout(benchmark_row)
        benchmark_layout.setContentsMargins(0, 0, 0, 0)
        benchmark_layout.addWidget(self.auto_benchmark, 2)
        benchmark_layout.addWidget(self.benchmark_steps, 1)
        throughput_row = QWidget()
        throughput_layout = QHBoxLayout(throughput_row)
        throughput_layout.setContentsMargins(0, 0, 0, 0)
        throughput_layout.addWidget(self.benchmark_goal, 2)
        throughput_layout.addWidget(self.max_parallel_replicas, 1)
        advanced_form = _configure(QFormLayout())
        self._advanced_sections: list[tuple[int, str, QToolButton]] = []
        self._advanced_settings = QSettings("AutoGMX", "AutoGMX")
        advanced_heading = self._advanced_section(advanced_form, "workflow", "工作流与模板")
        advanced_form.addRow("编辑方式", self.workflow_mode)
        advanced_form.addRow(self.workflow_template_note)
        advanced_form.addRow(self.parameterization_conditions_note)
        self._advanced_section(advanced_form, "box", "模拟盒与 VMD 预览")
        advanced_form.addRow("模拟盒", self.box_type)
        advanced_form.addRow("溶质到盒边界", self.box_distance)
        advanced_form.addRow("盒型比较", self.box_summary)
        advanced_form.addRow("VMD 盒子预览", vmd_box_buttons)
        advanced_form.addRow(self.vmd_box_status)
        advanced_form.addRow(self.vmd_box_geometry)
        resources_heading = self._advanced_section(advanced_form, "resources", "计算资源与性能")
        advanced_form.addRow("CPU 使用上限", cpu_resource_row)
        advanced_form.addRow("内存软上限", memory_resource_row)
        advanced_form.addRow("GPU 卸载强度", gpu_resource_row)
        advanced_form.addRow(self.resource_allocation_summary)
        advanced_form.addRow("性能测速", benchmark_row)
        advanced_form.addRow("测速目标", throughput_row)
        advanced_form.addRow("实验性候选", self.benchmark_cuda_graphs)
        advanced_form.addRow("正式与续跑调度", self.production_cuda_graphs)
        self._advanced_section(advanced_form, "buffer", "缓冲液与自动推断的体系类型")
        advanced_form.addRow("实验缓冲液（可仅记录）", self.buffer_name)
        advanced_form.addRow("缓冲液浓度", self.buffer_amount)
        advanced_form.addRow("预设说明", self.buffer_info)
        advanced_form.addRow("缓冲液建模", self.buffer_explicit)
        advanced_form.addRow("K2HPO4/KH2PO4 显式参数", self.phosphate_buffer_panel)
        advanced_form.addRow("其他缓冲液显式参数", self.explicit_buffer_panel)

        self._advanced_section(advanced_form, "solution", "附加溶液组分")
        advanced_form.addRow(self.no_external_salt)
        advanced_form.addRow("附加组分类型", self.solution_kind)
        advanced_form.addRow("附加组分", self.solution_component)
        advanced_form.addRow("附加组分含量", self.solution_amount)
        advanced_form.addRow("电荷处理", self.salt_neutralize)
        advanced_form.addRow(self.solvent_summary)
        advanced_form.addRow(self.solution_note)
        advanced_form.addRow("有机含量单位", self.solution_unit)
        advanced_form.addRow("有机溶剂摩尔质量", self.solution_molar_mass)
        advanced_form.addRow("有机溶剂密度", self.solution_density)
        advanced_form.addRow("分子离子形式电荷", self.solution_molecular_charge)
        advanced_form.addRow("配对单原子反离子", self.solution_counterion)
        advanced_form.addRow("反离子形式电荷", self.solution_counterion_charge)
        advanced_form.addRow("溶液组分参数化", self.solution_parameterization)
        advanced_form.addRow("溶液分子 SMILES（自动参数用）", self.solution_smiles)
        advanced_form.addRow("溶液组分参数家族（人工确认）", self.solvent_forcefield_family)
        advanced_form.addRow("溶液组分 ITP", solvent_itp_row)
        advanced_form.addRow("溶液组分单分子 GRO", solvent_gro_row)
        advanced_form.addRow("溶液组分 PRM（可选）", solvent_prm_row)

        self._advanced_section(advanced_form, "structure", "结构水与辅因子")
        advanced_form.addRow("结构水策略", self.structural_water)
        advanced_form.addRow("辅因子策略", self.retain_cofactors)
        self._advanced_section(advanced_form, "heme", "血红素 / 铁卟啉专用流程")
        advanced_form.addRow(self.heme_panel)

        self._advanced_section(advanced_form, "ligand", "配体数据库、反向识别与 SMILES")
        advanced_form.addRow("", self.ligand_autofind_button)
        advanced_form.addRow("", self.rcsb_button)
        advanced_form.addRow("SMILES 生成配体", smiles_row)

        self._advanced_section(advanced_form, "qm", "CHARMM-GUI 联网与底物 QM")
        advanced_form.addRow("CHARMM-GUI 联网", csml_row)
        advanced_form.addRow("联网说明", self.csml_status)
        advanced_form.addRow("QM 计算", self.qm_enabled)
        advanced_form.addRow("QM 底物", self.qm_target)
        advanced_form.addRow("QM 引擎", self.qm_engine)
        advanced_form.addRow("QM 方法", self.qm_method)
        advanced_form.addRow("QM 未配对电子数", self.qm_unpaired)
        advanced_form.addRow("QM 隐式溶剂", self.qm_solvent)
        advanced_form.addRow("Gaussian 运行方式", self.qm_gaussian_mode)
        advanced_form.addRow("Gaussian 命令行程序", self.qm_gaussian_executable)
        advanced_form.addRow("Gaussian 自旋多重度", self.qm_gaussian_multiplicity)
        advanced_form.addRow(self.qm_gaussian)

        self._advanced_section(advanced_form, "stages", "MD 阶段详细参数与质量门禁")
        advanced_form.addRow("体系类型", self.system_type)
        advanced_form.addRow("积分步长", self.timestep)
        advanced_form.addRow("4 fs 安全条件", self.hmr)
        advanced_form.addRow("EM 最大步数", self.em_steps)
        advanced_form.addRow("EM 最大力阈值", self.em_force_tolerance)
        advanced_form.addRow("NVT 时长", self.nvt_time)
        advanced_form.addRow("NPT 时长", self.npt_time)
        advanced_form.addRow("能量/日志间隔", self.energy_interval)
        advanced_form.addRow("平衡期位置限制", self.equilibration_restraints)
        advanced_form.addRow("生产期位置限制", self.production_restraints)
        advanced_form.addRow("生产期限制理由", self.production_restraint_reason)
        advanced_form.addRow("平衡质量门禁", self.require_stable_npt)
        advanced_form.addRow("重复基础随机种子", self.random_seed)

        self._advanced_section(advanced_form, "analysis", "轨迹分析")
        advanced_form.addRow("重复联合分析", self.combine_replicates)
        advanced_form.addRow("RMSD 参考构象", self.rmsd_reference_mode)
        advanced_form.addRow("联合轨迹", self.generate_combined_replica_trajectory)
        advanced_form.addRow("多聚体流程", self.md_multimer_mode)
        advanced_form.addRow(self.md_multimer_status)
        advanced_form.addRow("自由能", self.mmgbsa)
        advanced_form.addRow("gmx_MMPBSA 可执行文件", mmpbsa_row)

        self.advanced_container = QWidget()
        advanced_container_layout = QVBoxLayout(self.advanced_container)
        advanced_container_layout.setContentsMargins(0, 0, 0, 0)
        advanced_container_layout.addLayout(advanced_form)
        self.advanced_container.setVisible(False)
        self.advanced_toggle = QPushButton()
        self.advanced_toggle.setObjectName("Secondary")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        self._toggle_advanced(False)

        self.preflight_button = QPushButton("保存配置并预检")
        self.preflight_button.setObjectName("Primary")
        self.preflight_button.clicked.connect(self._preflight_clicked)
        self.restart_preview_button = QPushButton("生成重启预览")
        self.restart_preview_button.setObjectName("Primary")
        self.restart_preview_button.clicked.connect(self._preview_md_restart)
        self.restart_preview_button.setVisible(False)
        self.restart_cancel_button = QPushButton("取消重新设置")
        self.restart_cancel_button.setVisible(False)
        self.restart_cancel_button.clicked.connect(self._cancel_md_restart)
        self.parameterize_button = QPushButton("导出所选组分并生成拓扑")
        self.parameterize_button.setObjectName("Secondary")
        self.parameterize_button.setToolTip(
            "逐一导出所有已选 Protein/Ligand（选择两个时即生成两个独立 PDB），"
            "再生成非溶剂化拓扑及每个组分的拓扑净电荷、来源和不确定性记录；"
            "不会建盒、加水、加离子或运行 MD。"
        )
        self.parameterize_button.clicked.connect(self._parameterize_selected)
        self.linux_export_button = QPushButton("导出 Linux/HPC 任务")
        self.linux_export_button.setObjectName("Secondary")
        self.linux_export_button.setToolTip(
            "生成只包含科学配置、实际引用输入、Server Profile 和校验器的 thin Linux/HPC tar.gz；"
            "不会运行参数化、QM、grompp、MD 或提交作业。"
        )
        self.linux_export_button.setEnabled(False)
        self.linux_export_button.clicked.connect(self._export_linux_hpc)
        export_heading = self._advanced_section(advanced_form, "export", "预检与 HPC 导出")
        advanced_form.addRow(self.linux_export_button)
        self._restore_advanced_sections(advanced_form)
        self.start_button = QPushButton("开始完整模拟")
        self.start_button.setObjectName("Primary")
        self.start_button.setEnabled(False)
        self._md_preflight_ticket = None
        self._md_preflight_dispatch = None
        self._pending_preflight_draft = None
        self.start_button.clicked.connect(self._full_run_clicked)
        parameter_navigation = ActionGrid(
            self.advanced_toggle, self.preflight_button, self.parameterize_button,
            self.restart_preview_button, self.restart_cancel_button,
        )

        self.back_button = QPushButton("← 上一步：修改输入与参数")
        self.back_button.clicked.connect(self._back_to_parameters)
        self.resume_current_button = QPushButton("从断点继续")
        self.resume_current_button.setEnabled(False)
        self.resume_current_button.setToolTip(
            "继续当前项目；已完成命令会按输入/输出指纹跳过，MD 优先读取最新 .cpt。"
        )
        self.resume_current_button.clicked.connect(self._resume_current_project)
        self.stop_button = QPushButton("安全停止并保留断点")
        self.stop_button.setObjectName("Danger")
        self.stop_button.setEnabled(False)
        self.stop_button.setToolTip(
            "请求当前命令安全停止。mdrun 会先写入检查点；再次继续时从断点恢复。"
        )
        self.stop_button.clicked.connect(self._stop_workflow)
        self.safe_stop_status = QLabel()
        self.safe_stop_status.setObjectName("Telemetry")
        self.safe_stop_status.setWordWrap(True)
        self.safe_stop_status.setVisible(False)
        self.safe_stop_wait_button = QPushButton("继续等待")
        self.safe_stop_wait_button.clicked.connect(self._continue_waiting_for_safe_stop)
        self.safe_stop_retry_button = QPushButton("重试安全停止")
        self.safe_stop_retry_button.clicked.connect(self._retry_safe_stop)
        self.safe_stop_force_button = QPushButton("强制结束当前项目进程树")
        self.safe_stop_force_button.setObjectName("DangerCritical")
        self.safe_stop_force_button.clicked.connect(self._force_stop_workflow_parent)
        for button in (
            self.safe_stop_wait_button, self.safe_stop_retry_button,
            self.safe_stop_force_button,
        ):
            button.setVisible(False)
        self.restart_button = QPushButton("结束本次 MD／重新设置参数")
        self.restart_button.setObjectName("Danger")
        self.restart_button.setEnabled(False)
        self.restart_button.setToolTip("结束当前生产尝试，选择保留方式并重新设置参数。")
        self.restart_button.clicked.connect(self._begin_md_restart)
        run_navigation = ActionGrid(
            self.start_button, self.stop_button, self.resume_current_button,
            self.back_button, self.restart_button, columns=2,
        )
        stop_recovery = ActionGrid(
            self.safe_stop_wait_button, self.safe_stop_retry_button, self.safe_stop_force_button,
        )

        self.stage_label = QLabel("等待开始")
        self.stage_label.setObjectName("Telemetry")
        self.stage_label.setWordWrap(True)
        self.attempt_label = QLabel("第 1 次 MD 尝试")
        self.attempt_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("%p% · 预计剩余：计算中")
        self.progress.setToolTip("进度条同时显示预计剩余时间；详细完成时间显示在下一行。")
        self.physical_time_label = QLabel("MD 已模拟物理时间：0 ps（0 秒）；尚未进入 mdrun")
        self.physical_time_label.setObjectName("Telemetry")
        self.physical_time_label.setWordWrap(True)
        self.wall_time_label = QLabel("任务总用时：00:00:00；预计剩余：计算中；预计完成：计算中")
        self.wall_time_label.setObjectName("Telemetry")
        self.wall_time_label.setWordWrap(True)
        self.wall_time_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.wall_time_label.setMinimumHeight(34)
        self.wall_time_label.setToolTip(
            "优先按实时 MD 步速估算；刚启动或日志暂未更新时，使用性能短测结果或上一有效估算。"
        )
        self.resource_usage_label = QLabel("实时资源：等待任务开始")
        self.resource_usage_label.setObjectName("Telemetry")
        self.resource_usage_label.setWordWrap(True)
        self.resource_usage_label.setToolTip(
            "显示整机实时 CPU/内存和所选 NVIDIA GPU 的利用率；它们包含其他程序的占用。"
        )
        self.benchmark_status_label = QLabel("性能测速：等待生成生产期 TPR")
        self.benchmark_status_label.setObjectName("Telemetry")
        self.benchmark_status_label.setWordWrap(True)
        self.open_output_button = QPushButton("打开结果目录")
        self.open_output_button.setEnabled(False)
        self.open_output_button.clicked.connect(self._open_output)
        self.open_report_button = QPushButton("打开最终报告")
        self.open_report_button.setObjectName("Primary")
        self.open_report_button.setEnabled(False)
        self.open_report_button.clicked.connect(self._open_project_report)
        self.open_benchmark_button = QPushButton("打开测速参数表")
        self.open_benchmark_button.setEnabled(False)
        self.open_benchmark_button.clicked.connect(self._open_benchmark_report)
        self.open_md_plan_button = QPushButton("打开 MD 执行计划")
        self.open_md_plan_button.setEnabled(False)
        self.open_md_plan_button.clicked.connect(self._open_md_plan)
        self.open_equilibration_button = QPushButton("打开平衡诊断")
        self.open_equilibration_button.setEnabled(False)
        self.open_equilibration_button.clicked.connect(self._open_equilibration_report)
        self.analyze_md_button = QPushButton("分析生成的轨迹…")
        self.analyze_md_button.setEnabled(False)
        self.analyze_md_button.clicked.connect(self._request_md_analysis)
        result_row = ActionGrid(
            self.open_output_button, self.open_report_button, self.open_md_plan_button,
            self.open_equilibration_button, self.open_benchmark_button, columns=3,
        )

        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName("Console")
        self.log.setPlaceholderText("组分识别、预检、GROMACS 命令和错误信息会显示在这里。")
        _tune_console(self.log)
        self.log.setMinimumHeight(180)

        parameter_content = QWidget()
        self._parameter_content = parameter_content
        parameter_content_layout = QVBoxLayout(parameter_content)
        parameter_content_layout.setContentsMargins(4, 4, 12, 4)
        parameter_content_layout.addLayout(essential_form)
        parameter_content_layout.addWidget(self.advanced_container)
        parameter_content_layout.addStretch(1)
        parameter_scroll = QScrollArea()
        self._parameter_scroll = parameter_scroll
        parameter_scroll.setWidgetResizable(True)
        parameter_scroll.setWidget(parameter_content)
        self.advanced_toggle.toggled.connect(
            lambda expanded: QTimer.singleShot(
                0, parameter_scroll, lambda: parameter_scroll.verticalScrollBar().setValue(
                    advanced_heading.mapTo(parameter_content, advanced_heading.rect().topLeft()).y(),
                ),
            ) if expanded else None
        )
        parameter_page = QWidget()
        parameter_layout = QVBoxLayout(parameter_page)
        parameter_layout.setContentsMargins(16, 16, 16, 16)
        parameter_layout.setSpacing(8)
        structure_step = QHBoxLayout()
        self.md_section_buttons = {}
        for name, section in (
            ("结构", structure_heading), ("体系", system_heading),
            ("配体", ligand_heading), ("生产", production_heading),
        ):
            shortcut = QPushButton(name)
            shortcut.setObjectName("Tertiary")
            shortcut.setToolTip(section.text())
            shortcut.clicked.connect(lambda _checked, target=section: self._show_md_section(target))
            self.md_section_buttons[name] = shortcut
            structure_step.addWidget(shortcut, 1)
        section_tools = QToolButton()
        section_tools.setText("配置工具")
        section_tools.setPopupMode(QToolButton.InstantPopup)
        section_menu = QMenu(section_tools)
        section_menu.addAction("定位高级配置", lambda: self._show_md_section(advanced_heading, advanced=True))
        section_menu.addAction("计算资源", lambda: self._show_md_section(resources_heading, advanced=True, expand=True))
        section_menu.addAction("预检与 HPC 导出", lambda: self._show_md_section(export_heading, advanced=True, expand=True))
        section_tools.setMenu(section_menu)
        structure_step.addWidget(section_tools)
        parameter_layout.addLayout(structure_step)
        parameter_layout.addWidget(parameter_scroll, 1)
        # Navigation stays visible while the longer component/QM form scrolls.
        self.md_readiness = QLabel()
        self.md_readiness.setObjectName("Hint")
        self.md_readiness.setTextFormat(Qt.PlainText)
        self.md_readiness.setWordWrap(True)
        parameter_layout.addWidget(self.md_readiness)
        parameter_layout.addLayout(parameter_navigation)

        run_page = QWidget()
        run_layout = QVBoxLayout(run_page)
        run_layout.setContentsMargins(16, 16, 16, 16)
        run_layout.setSpacing(0)
        telemetry_panel = QWidget()
        telemetry_panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        telemetry_layout = QVBoxLayout(telemetry_panel)
        telemetry_layout.setSizeConstraint(QLayout.SetMinAndMaxSize)
        telemetry_layout.setContentsMargins(0, 0, 0, 4)
        telemetry_layout.setSpacing(10)
        telemetry_layout.addWidget(self._section("状态与进度"))
        self.md_config_summary = QLabel("项目配置尚未保存")
        self.md_config_summary.setObjectName("Hint")
        self.md_config_summary.setTextFormat(Qt.PlainText)
        self.md_config_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.md_config_summary.setWordWrap(True)
        telemetry_layout.addWidget(self.md_config_summary)
        telemetry_layout.addWidget(self.stage_label)
        telemetry_layout.addWidget(self.attempt_label)
        telemetry_layout.addWidget(self.progress)
        telemetry_layout.addWidget(self.physical_time_label)
        telemetry_layout.addWidget(self.wall_time_label)
        telemetry_layout.addWidget(self.resource_usage_label)
        telemetry_layout.addWidget(self.benchmark_status_label)
        telemetry_layout.addStretch(1)

        # Status cards contain long, path-heavy diagnostics. Keep their
        # natural wrapped height and scroll this pane when a saved splitter
        # state or a small window cannot show every card at once.
        self.telemetry_scroll = QScrollArea()
        self.telemetry_scroll.setObjectName("TelemetryScrollArea")
        self.telemetry_scroll.setWidgetResizable(True)
        self.telemetry_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.telemetry_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.telemetry_scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.telemetry_scroll.setMinimumHeight(85)
        self.telemetry_scroll.setWidget(telemetry_panel)

        telemetry_controls = QWidget()
        telemetry_controls_layout = QVBoxLayout(telemetry_controls)
        telemetry_controls_layout.setContentsMargins(0, 0, 0, 4)
        telemetry_controls_layout.setSpacing(10)
        telemetry_controls_layout.addWidget(self.telemetry_scroll, 1)
        # Stop/restart remain reachable even while long diagnostics scroll.
        telemetry_controls_layout.addLayout(result_row)
        telemetry_controls_layout.addWidget(self.analyze_md_button)
        telemetry_controls_layout.addWidget(self.safe_stop_status)
        self.md_run_readiness = QLabel()
        self.md_run_readiness.setObjectName("Hint")
        self.md_run_readiness.setTextFormat(Qt.PlainText)
        self.md_run_readiness.setWordWrap(True)
        run_layout.addWidget(self.md_run_readiness)
        run_layout.addLayout(run_navigation)
        run_layout.addLayout(stop_recovery)

        self.run_splitter = QSplitter(Qt.Vertical)
        self.run_splitter.setObjectName("AdjustablePanelSplitter")
        self.run_splitter.setChildrenCollapsible(False)
        self.run_splitter.setHandleWidth(10)
        self.run_splitter.setToolTip(
            "把鼠标放到进度区与日志区之间的分隔边界，按住后上下拖动即可调整大小。"
        )
        self.run_splitter.addWidget(telemetry_controls)
        self.run_splitter.addWidget(self.log)
        self.run_splitter.setStretchFactor(0, 0)
        self.run_splitter.setStretchFactor(1, 1)
        self.run_splitter.setSizes([390, 380])
        self._ui_settings = QSettings("AutoGMX", "AutoGMX")
        saved_splitter = self._ui_settings.value("ui/run_splitter_state")
        if isinstance(saved_splitter, QByteArray):
            self.run_splitter.restoreState(saved_splitter)
        self.run_splitter.splitterMoved.connect(
            lambda _position, _index: self._ui_settings.setValue(
                "ui/run_splitter_state", self.run_splitter.saveState(),
            )
        )
        self.run_splitter.handle(1).setToolTip(
            "上下拖动：调整进度信息区与实时日志区的高度"
        )
        run_layout.addWidget(scrollable(self.run_splitter), 1)

        self.workflow_tabs = QTabWidget()
        self.workflow_tabs.addTab(parameter_page, "1. 输入与参数")
        self.workflow_tabs.addTab(run_page, "2. 运行进度与日志")
        self.workflow_graph = WorkflowGraphEditor()
        self.workflow_graph.definitionChanged.connect(self._expert_definition_changed)
        graph_tab = self.workflow_tabs.addTab(self.workflow_graph, "专家状态机")
        self.workflow_tabs.setTabVisible(graph_tab, False)
        self.workflow_tabs.currentChanged.connect(self._workflow_tab_changed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.workflow_tabs)

        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(1000)
        self.progress_timer.timeout.connect(self._update_progress)
        self._auto_ligand_status_timer = QTimer(self)
        self._auto_ligand_status_timer.setInterval(1000)
        self._auto_ligand_status_timer.timeout.connect(self._update_auto_ligand_status)
        self._forcefield_changed(self.forcefield.currentText())
        self._solution_kind_changed()
        self._component_selection_changed()
        self._qm_enabled_changed(False)
        self._apply_selected_workflow_template(reset_expert=True)
        self._update_duration_summary()
        self._update_box_recommendation()
        for widget, signal in self._md_configuration_controls():
            signal.connect(self._queue_md_start_refresh)
        self.workflow_graph.definitionChanged.connect(self._queue_md_start_refresh)
        self.workflow_tabs.currentChanged.connect(self._queue_md_start_refresh)
        self._refresh_md_start()

    def _selected_workflow_template_id(self) -> str:
        return str(self.workflow_template.currentData() or "standard_md")

    def _workflow_preview_config(self, *, mode: str | None = None) -> dict:
        """Build the graph preview from the same controls later saved to YAML."""
        selected_mode = str(mode or self.workflow_mode.currentData() or "template")
        config = apply_workflow_template(
            load_yaml(default_config_path()),
            self._selected_workflow_template_id(),
            mode=selected_mode,
        )
        config["simulation"].update(self._simulation_form_settings())
        config["box"].update({
            "type": str(self.box_type.currentData() or "auto"),
            "distance_nm": self.box_distance.value(),
        })
        config["environment"]["ph"] = self.ph.value()
        solution_state = self._solution_ui_state()
        config["environment"]["salt"].update({
            "enabled": bool(solution_state["bulk_enabled"]),
            "component": solution_state["bulk_component"],
            "amount_mM": solution_state["bulk_amount_mM"],
            "neutralize": solution_state["neutralize"],
        })
        config["environment"]["solution"].update({
            "category": solution_state["category"],
            "component": solution_state["component"],
            "amount": solution_state["amount"],
            "unit": solution_state["unit"],
            "incorporation": solution_state["incorporation"],
            "parameterization": self.solution_parameterization.currentData(),
            "smiles": self.solution_smiles.text().strip(),
            "itp": self.solvent_itp.text().strip() or None,
            "gro": self.solvent_gro.text().strip() or None,
            "prm": self.solvent_prm.text().strip() or None,
            "forcefield_family": (
                "amber" if self.solution_parameterization.currentData() == "acpype"
                else self.solvent_forcefield_family.currentData()),
        })
        config["forcefield"]["protein"] = self.forcefield.currentText()
        config["analysis"]["start_time_ns"] = None
        config["analysis"].update(self._md_multimer_analysis_settings())
        config["analysis"]["rmsd_reference_mode"] = (
            self.rmsd_reference_mode.currentData() or "first_analyzed_frame"
        )
        config["free_energy"]["start_time_ns"] = None
        return config

    def _apply_selected_workflow_template(self, *, reset_expert: bool) -> None:
        if self._workflow_controls_loading:
            return
        self._workflow_controls_loading = True
        try:
            profile = load_workflow_template(self._selected_workflow_template_id())
            defaults = profile.get("defaults", {})
            simulation = defaults.get("simulation", {})
            box = defaults.get("box", {})
            environment = defaults.get("environment", {})
            salt = environment.get("salt", {})
            solution = environment.get("solution", {})
            forcefield = defaults.get("forcefield", {})
            special = environment.get("special_components", {})

            setters = (
                (self.temperature, simulation.get("temperature_K")),
                (self.pressure, simulation.get("pressure_bar")),
                (self.nvt_time, simulation.get("nvt_time_ps")),
                (self.npt_time, simulation.get("npt_time_ps")),
                (self.trajectory_interval, simulation.get("trajectory_interval_ps")),
                (self.energy_interval, simulation.get("energy_interval_ps")),
                (self.replicas, simulation.get("replicas")),
                (self.box_distance, box.get("distance_nm")),
                (self.ph, environment.get("ph")),
                (self.salt_amount, salt.get("amount_mM")),
            )
            for widget, value in setters:
                if value is not None:
                    widget.setValue(value)
            if simulation.get("production_time_ns") is not None:
                self.duration_value.setValue(
                    time_to_ps(
                        simulation["production_time_ns"], default_unit="ns",
                    ) / 1000.0
                )
                ns_index = self.duration_unit.findData("ns")
                if ns_index >= 0:
                    self.duration_unit.setCurrentIndex(ns_index)
            requested_box = (
                "auto" if str(box.get("selection_mode") or "manual") == "auto"
                else str(box.get("type") or "auto")
            )
            box_index = self.box_type.findData(requested_box)
            if box_index >= 0:
                self.box_type.setCurrentIndex(box_index)
            protein_forcefield = str(forcefield.get("protein") or "")
            forcefield_index = self.forcefield.findText(protein_forcefield)
            if forcefield_index >= 0:
                self.forcefield.setCurrentIndex(forcefield_index)
            salt_enabled = bool(
                salt.get("enabled", float(salt.get("amount_mM", 0) or 0) > 0)
            )
            requested_salt = str(salt.get("component") or "NaCl") if salt_enabled else "__none__"
            salt_index = self.salt_component.findData(requested_salt)
            if salt_index >= 0:
                self.salt_component.setCurrentIndex(salt_index)
            else:
                no_salt_index = self.salt_component.findData(None)
                if no_salt_index >= 0:
                    self.salt_component.setCurrentIndex(no_salt_index)
            solution_category = str(solution.get("category") or "ion")
            solution_component = str(solution.get("component") or "")
            solution_amount = float(solution.get("amount", 0) or 0)
            # Older templates could place NH4Cl in the bulk-salt selector.
            # Migrate that one UI state into the sole molecular-ion entry.
            if requested_salt == "NH4Cl" and solution_amount <= 0:
                solution_category = "ion"
                solution_component = "NH4Cl"
                solution_amount = float(salt.get("amount_mM", 0) or 0)
            if solution_amount > 0 and solution_category == "organic-solvent":
                kind_index = self.solution_kind.findData("organic-solvent")
            elif (
                solution_amount > 0
                and solution_category == "ion"
                and solution_component not in AUTOMATIC_SALTS
            ):
                kind_index = self.solution_kind.findData("molecular-ion")
            else:
                kind_index = self.solution_kind.findData("none")
            if kind_index >= 0:
                self.solution_kind.setCurrentIndex(kind_index)
            if str(self.solution_kind.currentData()) != "none":
                self.solution_component.setCurrentText(solution_component)
                self.solution_amount.setValue(solution_amount)
                unit_value = str(solution.get("unit") or ("% v/v" if solution_category == "organic-solvent" else "mM"))
                unit_index = self.solution_unit.findData(unit_value)
                if unit_index >= 0:
                    self.solution_unit.setCurrentIndex(unit_index)
                self.solution_smiles.setText(str(solution.get("smiles") or ""))
                self.solvent_itp.setText(str(solution.get("itp") or ""))
                self.solvent_gro.setText(str(solution.get("gro") or ""))
                self.solvent_prm.setText(str(solution.get("prm") or ""))
                family_index = self.solvent_forcefield_family.findData(solution.get("forcefield_family"))
                if family_index >= 0:
                    self.solvent_forcefield_family.setCurrentIndex(family_index)
                if solution_category == "organic-solvent":
                    self.solution_molar_mass.setValue(float(solution.get("molar_mass_g_mol") or 0))
                    self.solution_density.setValue(float(solution.get("density_g_ml") or 0))
                if solution_category == "ion":
                    self.solution_molecular_charge.setValue(int(solution.get("molecular_ion_charge") or 0))
                    self.solution_counterion.setCurrentText(str(solution.get("counterion") or "CL"))
                    self.solution_counterion_charge.setValue(int(solution.get("counterion_charge") or 0))
                requested_method = str(solution.get("parameterization") or "")
                method_index = self.solution_parameterization.findData(requested_method)
                if method_index >= 0:
                    self.solution_parameterization.setCurrentIndex(method_index)
                    self._solution_parameterization_explicit = True
            if "neutralize" in salt:
                self.salt_neutralize.setChecked(bool(salt["neutralize"]))
            self.no_external_salt.blockSignals(True)
            self.no_external_salt.setChecked(
                not salt_enabled and str(self.solution_kind.currentData() or "none") == "none"
            )
            self.no_external_salt.blockSignals(False)
            water_policy = str(special.get("structural_water") or "")
            if water_policy:
                water_value = "keep" if water_policy in {"keep", "review-retain"} else water_policy
                water_index = self.structural_water.findData(water_value)
                if water_index >= 0:
                    self.structural_water.setCurrentIndex(water_index)
            free_energy = defaults.get("free_energy", {})
            if "enabled" in free_energy:
                self.mmgbsa.setChecked(bool(free_energy["enabled"]))
            protocol = profile.get("protocol", {})
            self.require_stable_npt.setChecked(
                bool(float(protocol.get("npt_auto_extend_ps", 0) or 0) > 0)
            )
            evidence = profile.get("evidence", {})
            evidence_text = evidence.get("citation") or evidence.get("note") or "AutoGMX 审核模板"
            self.workflow_template_note.setText(
                f"{profile.get('description', '')}\n依据：{evidence_text}。"
                "模板会填入常用值，但盒、质子化、晶体水和离子仍须按实际体系复核。"
            )
            if reset_expert:
                self._expert_workflow_definition = None
            preview = self._workflow_preview_config(mode="template")
            self.workflow_graph.load_project(preview, None)
        finally:
            self._workflow_controls_loading = False
        self._update_duration_summary()
        self._update_box_recommendation()

    def _workflow_template_changed(self, _index=None) -> None:
        if self._workflow_controls_loading:
            return
        self._apply_selected_workflow_template(reset_expert=True)

    def _workflow_mode_changed(self, _index=None) -> None:
        if self._workflow_controls_loading:
            return
        expert = str(self.workflow_mode.currentData() or "template") == "expert"
        self.workflow_template.setEnabled(not expert)
        self.workflow_tabs.setTabVisible(self.workflow_tabs.indexOf(self.workflow_graph), expert)
        if not expert:
            return
        if self._expert_workflow_definition is None:
            preview = self._workflow_preview_config(mode="expert")
            self.workflow_graph.load_project(preview, None)
            self.workflow_graph.enable_expert_editing()
            if self.workflow_graph.current_definition is not None:
                self._expert_workflow_definition = (
                    self.workflow_graph.current_definition.to_dict()
                )
        self.workflow_tabs.setCurrentWidget(self.workflow_graph)

    def _expert_definition_changed(self, definition) -> None:
        self._expert_workflow_definition = definition.to_dict()
        if self.workflow_mode.currentData() != "expert":
            expert_index = self.workflow_mode.findData("expert")
            if expert_index >= 0:
                self.workflow_mode.setCurrentIndex(expert_index)

    def _cpu_limit_mode_changed(self, _index=None) -> None:
        new_mode = str(self.cpu_limit_mode.currentData() or "percent")
        old_mode = getattr(self, "_last_cpu_limit_mode", new_mode)
        current = self.cpu_limit_value.value()
        if old_mode == "percent" and new_mode == "threads":
            converted = cpu_threads_from_request(
                "percent", current, logical_cpus=self._logical_cpus,
            )
        elif old_mode == "threads" and new_mode == "percent":
            converted = round(cpu_percent_from_threads(
                current, logical_cpus=self._logical_cpus,
            ))
        else:
            converted = current
        self.cpu_limit_value.blockSignals(True)
        if new_mode == "threads":
            self.cpu_limit_value.setRange(1, self._logical_cpus)
            self.cpu_limit_value.setSuffix(" 线程")
        else:
            self.cpu_limit_value.setRange(5, 100)
            self.cpu_limit_value.setSuffix(" %")
        self.cpu_limit_value.setValue(int(converted))
        self.cpu_limit_value.blockSignals(False)
        self._last_cpu_limit_mode = new_mode
        self._update_resource_allocation_summary()

    def _memory_limit_mode_changed(self, _index=None) -> None:
        new_mode = str(self.memory_limit_mode.currentData() or "percent")
        old_mode = getattr(self, "_last_memory_limit_mode", new_mode)
        current = self.memory_limit_value.value()
        total = self._total_memory_gib
        if old_mode == "percent" and new_mode == "gib":
            converted = memory_limit_gib_from_request(
                "percent", current, total_gib=total,
            ) or current
        elif old_mode == "gib" and new_mode == "percent" and total:
            converted = current * 100.0 / total
        else:
            converted = current
        self.memory_limit_value.blockSignals(True)
        if new_mode == "gib":
            upper = max(1.0, float(total or 1024.0))
            self.memory_limit_value.setRange(0.5, upper)
            self.memory_limit_value.setDecimals(1)
            self.memory_limit_value.setSingleStep(0.5)
            self.memory_limit_value.setSuffix(" GiB")
        else:
            self.memory_limit_value.setRange(10, 95)
            self.memory_limit_value.setDecimals(0)
            self.memory_limit_value.setSingleStep(5)
            self.memory_limit_value.setSuffix(" %")
        self.memory_limit_value.setValue(float(converted))
        self.memory_limit_value.blockSignals(False)
        self._last_memory_limit_mode = new_mode
        self._update_resource_allocation_summary()

    def _gpu_resource_toggled(self, enabled: bool) -> None:
        self.gpu_target_percent.setEnabled(enabled)
        self.gpu_device.setEnabled(enabled)
        if not enabled and hasattr(self, "production_cuda_graphs"):
            self.production_cuda_graphs.setChecked(False)
        self._update_benchmark_controls()
        self._update_resource_allocation_summary()

    def _update_benchmark_controls(self, _value=None) -> None:
        if not hasattr(self, "benchmark_goal"):
            return
        enabled = self.auto_benchmark.isChecked()
        throughput = str(self.benchmark_goal.currentData() or "single") == "throughput"
        self.benchmark_steps.setEnabled(enabled)
        self.benchmark_goal.setEnabled(enabled)
        self.max_parallel_replicas.setEnabled(enabled and throughput)
        self.benchmark_cuda_graphs.setEnabled(enabled and self.gpu.isChecked())
        self.production_cuda_graphs.setEnabled(self.gpu.isChecked())

    def _update_resource_allocation_summary(self, _value=None) -> None:
        if not hasattr(self, "resource_allocation_summary"):
            return
        cpu_mode = str(self.cpu_limit_mode.currentData() or "percent")
        threads = cpu_threads_from_request(
            cpu_mode, self.cpu_limit_value.value(), logical_cpus=self._logical_cpus,
        )
        cpu_percent = cpu_percent_from_threads(
            threads, logical_cpus=self._logical_cpus,
        )
        memory_gib = memory_limit_gib_from_request(
            str(self.memory_limit_mode.currentData() or "percent"),
            self.memory_limit_value.value(), total_gib=self._total_memory_gib,
        )
        memory_text = (
            f"{memory_gib:.1f} GiB" if memory_gib is not None else "容量待运行时检测"
        )
        gpu_text = (
            f"{gpu_policy_label(self.gpu_target_percent.value())}，GPU {self.gpu_device.value()}"
            if self.gpu.isChecked() else "CPU 模式（不请求 CUDA）"
        )
        graphs_enabled, graphs_reason = cuda_graphs_decision({
            "use_gpu": self.gpu.isChecked(),
            "cuda_graphs": self.production_cuda_graphs.isChecked(),
            "gpu_target_percent": (
                self.gpu_target_percent.value() if self.gpu.isChecked() else 0
            ),
            "mpi_ranks": 1,
            "gpu_id": self.gpu_device.value() if self.gpu.isChecked() else None,
        }, dynamics=True)
        graphs_text = (
            "正式/续跑 CUDA Graphs：安全门槛已满足"
            if graphs_enabled else f"正式/续跑 CUDA Graphs：{graphs_reason}"
        )
        self.resource_allocation_summary.setText(
            f"CPU：{threads}/{self._logical_cpus} 线程（理论上限约 {cpu_percent:.0f}%）；"
            f"内存：{memory_text} 软上限；GPU：{gpu_text}；{graphs_text}。"
        )

    def _path_selector(
        self, caption: str, file_filter: str,
    ) -> tuple[QLineEdit, QHBoxLayout, QPushButton]:
        field = QLineEdit()
        button = QPushButton(caption)

        def choose() -> None:
            path, _ = QFileDialog.getOpenFileName(
                self, caption, host_dialog_start(field.text()), file_filter + ";;All files (*)",
            )
            if path:
                field.setText(path)

        button.clicked.connect(choose)
        row = QHBoxLayout()
        row.addWidget(field)
        row.addWidget(button)
        return field, row, button

    @staticmethod
    def _section(text: str) -> QLabel:
        """A form divider that names a real group of settings."""
        label = QLabel(text)
        label.setObjectName("SectionHeader")
        return label

    def _show_md_section(self, section: QWidget, *, advanced: bool = False, expand: bool = False) -> None:
        if advanced:
            self.advanced_toggle.setChecked(True)
        if expand:
            section.setChecked(True)
        scroll = self._parameter_scroll
        QTimer.singleShot(0, scroll, lambda: scroll.verticalScrollBar().setValue(
            section.mapTo(self._parameter_content, section.rect().topLeft()).y(),
        ))

    def _advanced_section(self, form: QFormLayout, key: str, title: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("SectionDisclosure")
        button.setText(title)
        button.setCheckable(True)
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._advanced_sections.append((form.rowCount(), key, button))
        form.addRow(button)
        return button

    def _restore_advanced_sections(self, form: QFormLayout) -> None:
        ends = [row for row, _key, _btn in self._advanced_sections[1:]] + [form.rowCount()]
        for (row, key, button), end in zip(self._advanced_sections, ends):
            settings_key = f"ui/v18_md_advanced/{key}"

            def toggle(expanded, *, persist=True, start=row + 1, stop=end, section=button, setting=settings_key):
                section.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
                for index in range(start, stop):
                    form.setRowVisible(index, expanded)
                if persist:
                    self._advanced_settings.setValue(setting, expanded)

            expanded = self._advanced_settings.value(settings_key, key == "workflow", type=bool)
            button.setChecked(expanded)
            button.toggled.connect(toggle)
            toggle(expanded, persist=False)

    def _toggle_advanced(self, checked: bool) -> None:
        """Show or hide the collapsed advanced-options panel."""
        self.advanced_container.setVisible(checked)
        self.advanced_toggle.setText("收起高级设置" if checked else "展开高级设置")

    def _salt_component_changed(self, _index: int = 0) -> None:
        """Disable concentration when no independently added bulk salt is selected."""
        has_bulk_salt = self.salt_component.currentData() in AUTOMATIC_SALTS
        self.salt_amount.setEnabled(has_bulk_salt)
        if not has_bulk_salt:
            self.salt_amount.setValue(0)
        if not getattr(self, "_applying_no_external_salt", False) and hasattr(self, "no_external_salt"):
            self.no_external_salt.blockSignals(True)
            self.no_external_salt.setChecked(False)
            self.no_external_salt.blockSignals(False)
        self._update_solvent_summary()

    def _no_external_salt_toggled(self, checked: bool) -> None:
        if checked:
            self._apply_no_external_salt()

    def _apply_no_external_salt(self) -> None:
        """Disable both bulk and additional salt while preserving neutralization."""
        self._applying_no_external_salt = True
        try:
            salt_index = self.salt_component.findData(None)
            if salt_index >= 0:
                self.salt_component.setCurrentIndex(salt_index)
            self.salt_amount.setValue(0)
            none_index = self.solution_kind.findData("none")
            if none_index >= 0:
                self.solution_kind.setCurrentIndex(none_index)
            self.no_external_salt.blockSignals(True)
            self.no_external_salt.setChecked(True)
            self.no_external_salt.blockSignals(False)
        finally:
            self._applying_no_external_salt = False
        self._update_solvent_summary()

    def _auto_find_ligand_params(self) -> None:
        """Search the input structure's folder for a matching reviewed ITP/GRO/PRM."""
        from workflow.param_discovery import discover_ligand_parameters
        component = self._selected_ligand()
        if component is None:
            QMessageBox.information(self, "自动查找配体参数", "请先在“当前配置的 Ligand”选择一个小分子组分。")
            return
        source = Path(self.input.text()).expanduser()
        if not source.is_file():
            QMessageBox.information(self, "自动查找配体参数", "请先选择存在的输入结构文件。")
            return
        aliases = list(getattr(component, "residue_names", []) or [])
        residue = aliases[0] if aliases else component.label
        found = discover_ligand_parameters(residue, source, aliases=aliases)
        if not found:
            QMessageBox.information(
                self, "自动查找配体参数",
                f"未在输入目录及常见参数子目录找到与残基 {residue} 匹配的 ITP。\n"
                "可手动选择 ITP/GRO，或在 AMBER 力场下改用“自动 ACPYPE/GAFF2”。",
            )
            return
        import_index = self.ligand_method.findData("import")
        if import_index >= 0:
            self.ligand_method.setCurrentIndex(import_index)
        self.ligand_itp.setText(found["itp"])
        if found.get("gro"):
            self.ligand_gro.setText(found["gro"])
        if found.get("prm"):
            self.ligand_prm.setText(found["prm"])
        self._store_current_ligand_parameters()
        QMessageBox.information(
            self, "自动查找配体参数",
            "已找到并填入配体参数：\n"
            f"ITP：{found['itp']}\n"
            f"GRO：{found.get('gro') or '（未找到，可省略，将从坐标生成）'}\n"
            f"PRM：{found.get('prm') or '（无）'}\n\n"
            "请仍人工确认参数来源家族与蛋白力场一致。",
        )

    def _select_ligand_parameter_folder(self) -> None:
        """Select a folder and fill one atom-compatible parameter set."""
        from workflow.param_discovery import discover_ligand_parameter_sets

        component = self._selected_ligand()
        if component is None:
            QMessageBox.information(
                self, "选择配体参数文件夹",
                "请先识别结构，并在“当前配置的 Ligand”选择要配置的小分子。",
            )
            return
        current = self.ligand_parameter_folder.text().strip()
        if not current:
            source = Path(self.input.text()).expanduser()
            current = str(source.parent if source.is_file() else Path.home())
        selected = QFileDialog.getExistingDirectory(
            self, "选择包含当前 Ligand 参数的文件夹", current,
        )
        if not selected:
            return
        folder = Path(selected).resolve()
        aliases = list(getattr(component, "residue_names", []) or [])
        residue = aliases[0] if aliases else component.label
        candidates = discover_ligand_parameter_sets(
            folder, str(residue), aliases=aliases,
        )
        if not candidates:
            QMessageBox.warning(
                self, "没有匹配的参数组合",
                "所选文件夹中没有找到原子数、原子名和顺序一致的 ITP/GRO 组合。\n\n"
                "请确认 ITP 含且只含一个 [ moleculetype ]，GRO 是对应的单分子坐标，"
                "并检查文件是否位于所选目录的四级子目录以内。",
            )
            return
        choice = candidates[0]
        if len(candidates) > 1:
            labels: list[str] = []
            for index, candidate in enumerate(candidates, 1):
                matches = ",".join(candidate["name_matches"]) or "名称未匹配"
                try:
                    itp_relative = Path(candidate["itp"]).relative_to(folder)
                    gro_relative = Path(candidate["gro"]).relative_to(folder)
                except ValueError:
                    itp_relative = Path(candidate["itp"])
                    gro_relative = Path(candidate["gro"])
                labels.append(
                    f"{index}. {candidate['molecule_name']}/{candidate['residue_name']} | "
                    f"{candidate['atom_count']} 原子 | 电荷 {candidate['net_charge']:+g} | "
                    f"{matches} | {itp_relative} + {gro_relative}"
                )
            selected_label, ok = QInputDialog.getItem(
                self, "选择一套配体参数",
                "检测到多套 ITP/GRO 组合；请按当前 Ligand 的化学身份和参数来源选择：",
                labels, 0, False,
            )
            if not ok:
                return
            choice = candidates[labels.index(str(selected_label))]
        import_index = self.ligand_method.findData("import")
        if import_index >= 0:
            self.ligand_method.setCurrentIndex(import_index)
        self.ligand_parameter_folder.setText(str(folder))
        self.ligand_itp.setText(str(choice["itp"]))
        self.ligand_gro.setText(str(choice["gro"]))
        self.ligand_prm.setText(str(choice.get("prm") or ""))
        self._store_current_ligand_parameters()
        self._refresh_component_charges()
        QMessageBox.information(
            self, "已导入当前 Ligand 参数",
            f"Ligand：{component.label}\n"
            f"moleculetype / residue：{choice['molecule_name']} / {choice['residue_name']}\n"
            f"原子数：{choice['atom_count']}\n"
            f"ITP 总电荷：{choice['net_charge']:+g} e\n"
            f"ITP：{choice['itp']}\nGRO：{choice['gro']}\n"
            f"PRM：{choice.get('prm') or '（无独立 PRM；仍会解析 ITP 的本地 include）'}\n\n"
            "文件将在正式拓扑构建时再次校验；请继续人工确认参数家族和形式净电荷。",
        )

    def _current_ligand_identity(self) -> tuple[Path, LigandIdentity] | None:
        """Return a fresh structural identity for the currently configured ligand."""
        source = Path(self.input.text()).expanduser()
        target = self._selected_ligand()
        if not source.is_file() or target is None:
            QMessageBox.information(
                self, "缺少当前配体", "请先选择、识别结构，并在“当前配置的 Ligand”中选择一个小分子。",
            )
            return None
        try:
            atoms, components = identify_components(source.resolve())
            component = next(item for item in components if item.id == target.id)
            identity = identify_ligand_component(atoms, component)
            self.ligand_identities[component.id] = identity
        except Exception as exc:
            QMessageBox.critical(self, "配体身份摘要失败", str(exc))
            return None
        return source.resolve(), identity

    @staticmethod
    def _unused_parameterization_dir(parent: Path, stem: str) -> Path:
        """Choose a new attempt directory so previous evidence is never overwritten."""
        candidate = parent / stem
        number = 2
        while candidate.exists():
            candidate = parent / f"{stem}_{number:03d}"
            number += 1
        return candidate

    def _auto_parameterize_selected_ligand(self) -> None:
        """Generate a matched ITP/GRO pair directly from the selected docking pose."""
        if self._auto_ligand_thread is not None:
            QMessageBox.information(self, "配体参数化", "上一个当前配体参数化任务仍在运行，请稍候。")
            return
        if not self._require_parameterization_conditions():
            return
        selected_ligand = self._selected_ligand()
        if selected_ligand and set(selected_ligand.residue_names) & HEME_RESIDUES:
            QMessageBox.warning(
                self, "血红素不能使用 ACPYPE",
                "请取消 HEM/HEME/HEC 的普通 Ligand 勾选，并使用高级参数中的血红素专用流程。",
            )
            return
        if self.forcefield.currentText() not in {"amber99sb-ildn", "amber14sb"}:
            QMessageBox.warning(
                self, "需要 AMBER 力场",
                "自动 ACPYPE/GAFF2 参数化只能搭配 AMBER 蛋白力场。",
            )
            return
        current = self._current_ligand_identity()
        if current is None:
            return
        source, identity = current
        net_charge = self._confirm_ligand_formal_charge(
            identity.component_id,
            f"{identity.component_id}（{','.join(identity.residue_names) or '未知残基'}）",
            self.component_charge_results.get(identity.component_id),
        )
        if net_charge is None:
            return
        self._store_current_ligand_parameters()
        output_dir = self._unused_parameterization_dir(
            self._parameterization_base_dir(),
            f"autogmx_ligand_{identity.component_id}",
        )
        config = {
            "forcefield": {"protein": self.forcefield.currentText()},
            "environment": {"ph": self.ph.value()},
            "execution": {"ligand_backend": "auto"},
            "wsl": {"enabled": True},
        }
        identity_text = (
            f"残基={','.join(identity.residue_names) or '未知'}；"
            f"元素式={identity.formula or '未知'}；重原子={identity.heavy_atom_count}；"
            f"CCD 候选={','.join(identity.ccd_candidates) or '无'}"
        )
        self.workflow_tabs.setCurrentIndex(1)
        self.log.appendPlainText(
            "正在分离当前配体、反向检索结构身份并参数化：" + identity_text
            + f"；形式净电荷=用户确认 {net_charge:+d} e。"
            " Open Babel、Antechamber 与 ACPYPE 通常需要数分钟；请勿关闭 WSL/命令行窗口，"
            "超过 30 分钟会自动停止并保留诊断日志。"
        )
        thread = QThread(self)
        worker = SelectedLigandWorker(
            source, identity.component_id, output_dir, config, net_charge,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_auto_ligand_done)
        worker.failed.connect(self._on_auto_ligand_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._auto_ligand_finished)
        self._auto_ligand_thread = thread
        self._auto_ligand_worker = worker
        self._auto_ligand_started_at = time.monotonic()
        self.ligand_auto_parameterize_button.setEnabled(False)
        self.ligand_auto_parameterize_button.setText("正在参数化，请勿关闭命令行…")
        self.stage_label.setText("正在生成配体拓扑：准备 Open Babel/Antechamber/ACPYPE…")
        self.progress.setRange(0, 0)
        self.physical_time_label.setText("物理模拟时间：MD 尚未开始（当前为配体参数化）")
        self._auto_ligand_status_timer.start()
        thread.start()

    def _confirm_ligand_formal_charge(
        self,
        component_id: str,
        label: str,
        estimate: ChargeResult | None,
    ) -> int | None:
        """Return a per-ligand, explicitly confirmed formal charge.

        Open Babel reports atom partial charges.  Their rounded sum is useful as
        a candidate, but silently feeding that value to Antechamber can produce
        chemically impossible values (for example ``-4``) and very long SQM
        runs.  A click on Yes is therefore recorded as the component-specific
        user override before ACPYPE starts.
        """
        stored = self.ligand_parameter_configs.setdefault(
            component_id, self._default_ligand_parameter_config(),
        )
        override = stored.get("net_charge_override")
        if override is not None:
            return int(override)

        candidate: int | None = None
        if estimate is not None and estimate.net_charge is not None:
            value = float(estimate.net_charge)
            rounded = round(value)
            if abs(value - rounded) <= 0.15:
                candidate = int(rounded)

        target_index = self.ligand_parameter_target.findData(component_id)
        if target_index >= 0:
            self.ligand_parameter_target.setCurrentIndex(target_index)
        if candidate is None:
            QMessageBox.warning(
                self,
                "需要确认配体形式净电荷",
                f"{label} 没有可可靠读取的形式净电荷。\n\n"
                "请在‘逐配体参数’中勾选‘手动指定该配体净电荷’，填写整数后再继续。"
                "坐标文件和部分电荷不能替代这一步。",
            )
            self.workflow_tabs.setCurrentIndex(0)
            self.ligand_charge_override.setFocus()
            return None

        source = estimate.source if estimate is not None else "unknown"
        details = estimate.details if estimate is not None else ""
        answer = QMessageBox.question(
            self,
            "确认配体形式净电荷",
            f"配体：{label}\n"
            f"候选形式净电荷：{candidate:+d} e\n"
            f"候选来源：{source}\n\n"
            f"{details}\n\n"
            "注意：Open Babel/Gasteiger 的部分电荷求和只是候选值，不是权威形式电荷。"
            "点击‘是’表示你已根据配体质子化状态确认该整数；该值只保存到当前配体，"
            "不会串到其他 Ligand。是否确认并继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            self.ligand_charge.setValue(candidate)
            self.ligand_charge_override.setChecked(False)
            self.workflow_tabs.setCurrentIndex(0)
            self.ligand_charge_override.setFocus()
            return None

        self.ligand_charge.setValue(candidate)
        self.ligand_charge_override.setChecked(True)
        self._store_current_ligand_parameters()
        return candidate

    def _finalize_ligand_state_request(
        self,
        component_id: str,
        label: str,
        *,
        parameterization: str,
        mode: str,
        override: int | None,
    ) -> tuple[str, int | None] | None:
        """Return the (mode, override) to persist for one ligand.

        Automatic mode is left alone: the resolver computes the formal charge at
        build time, so no manual dialog or override is created (V4 spec section
        45).  A manual/legacy request must carry an explicit integer, which the
        caller confirms once and records as the user's decision.
        """
        if parameterization != "acpype":
            return mode, override
        if mode == "auto":
            return "auto", None
        if override is not None:
            return "manual", int(override)
        confirmed_charge = self._confirm_ligand_formal_charge(
            component_id,
            f"{component_id}（{label}）",
            self.component_charge_results.get(component_id),
        )
        if confirmed_charge is None:
            return None
        return "manual", confirmed_charge

    def _update_auto_ligand_status(self) -> None:
        if self._auto_ligand_thread is None:
            self._auto_ligand_status_timer.stop()
            return
        elapsed = max(0.0, time.monotonic() - self._auto_ligand_started_at)
        self.stage_label.setText(
            "正在生成配体拓扑：Antechamber/ACPYPE 计算中；"
            f"已运行 {format_wall_time(elapsed)}，最长等待 00:30:00。"
            "窗口可继续响应，请勿关闭 WSL 或命令行窗口。"
        )
        self.wall_time_label.setText(
            f"配体参数化实际运行时间：{format_wall_time(elapsed)}；完成后才会开始 MD。"
        )

    @Slot(object)
    def _on_auto_ligand_done(self, result) -> None:
        if self._closing:
            return
        self.stage_label.setText("当前配体参数化完成；可以继续保存配置并预检。")
        identity = result.identity
        search = result.database_search
        stored = self.ligand_parameter_configs.setdefault(
            identity.component_id, self._default_ligand_parameter_config(),
        )
        stored["identification_report"] = str(result.identification_report)
        stored["database_search_status"] = search.status if search is not None else "unavailable"
        if search is not None and search.confirmed_candidate is not None:
            candidate = search.confirmed_candidate
            name = candidate.metadata.name if candidate.metadata else None
            stored["database_identity"] = {
                "code": candidate.code,
                "name": name,
                "formula": candidate.metadata.formula if candidate.metadata else None,
                "inchikey": candidate.metadata.inchikey if candidate.metadata else search.inchikey,
                "match_method": candidate.match_method,
                "descriptor_confirmed": True,
            }
            database_text = f"RCSB 精确命中：{candidate.code}"
            if name:
                database_text += f"（{name}）"
            database_text += "；数据库身份来自推断键图，请复核键级与质子化状态。"
        elif search is not None and search.candidate_codes:
            stored["database_identity"] = None
            database_text = (
                "RCSB 仅返回待核对候选：" + ", ".join(search.candidate_codes)
                + "；未自动认定具体化合物。"
            )
        elif search is not None and search.status == "no_match":
            stored["database_identity"] = None
            database_text = "RCSB 未找到精确结构匹配；已继续使用当前配体坐标参数化。"
        elif search is not None and search.status == "element_mismatch":
            stored["database_identity"] = None
            database_text = "RCSB 返回结果与当前配体重元素组成不一致，已全部排除。"
        else:
            stored["database_identity"] = None
            database_text = "数据库反向识别不可用或未执行；已保留原因记录。"
        self._apply_generated_ligand(
            result.itp,
            result.gro,
            (
                f"当前配体参数化完成：{identity.component_id}；元素式 {identity.formula}；"
                f"{result.files.atom_count} 原子；净电荷 {result.files.net_charge:+g} e → {result.itp}"
            ),
            "当前配体参数化完成",
            (
                "已直接从选中的对接构象生成匹配的 GROMACS 文件："
                f"\nITP：{result.itp}\nGRO：{result.gro}"
                f"\n{database_text}"
                f"\n身份与路线记录：{result.identification_report}"
            ),
            generated_coordinates_match_pose=True,
        )

    @Slot(str)
    def _on_auto_ligand_failed(self, message: str) -> None:
        self.stage_label.setText("当前配体参数化失败；请查看日志中的具体原因。")
        self._on_ligand_generation_failed("当前配体自动参数化", message)

    def _auto_ligand_finished(self) -> None:
        self._auto_ligand_status_timer.stop()
        self._auto_ligand_thread = None
        self._auto_ligand_worker = None
        if not self._closing:
            self.progress.setRange(0, 1000)
            self.progress.setValue(0)
            self.ligand_auto_parameterize_button.setText("反向识别并生成当前配体的 GROMACS 参数")
            self._update_parameterization_action_state()

    def _fetch_rcsb_ligand(self) -> None:
        """Fetch a ligand structure from RCSB and parameterize it via ACPYPE (background)."""
        if self._rcsb_thread is not None:
            QMessageBox.information(self, "RCSB", "上一个 RCSB 任务仍在进行，请稍候。")
            return
        if not self._require_parameterization_conditions():
            return
        forcefield = self.forcefield.currentText()
        if forcefield not in {"amber99sb-ildn", "amber14sb"}:
            QMessageBox.warning(
                self, "需要 AMBER 力场",
                "RCSB→ACPYPE 生成 GAFF2 参数，仅可搭配 AMBER 蛋白力场；请先在“蛋白力场”选择 AMBER。",
            )
            return
        current = self._current_ligand_identity()
        if current is None:
            return
        source, identity = current
        default_code = identity.ccd_candidates[0] if len(identity.ccd_candidates) == 1 else ""
        code, ok = QInputDialog.getText(
            self, "RCSB 配体代码",
            "输入一个或多个候选 CCD 代码；UNL 会被忽略，多个真实候选将要求选择：",
            text=default_code,
        )
        if not ok:
            return
        raw_code = (code or default_code).strip()
        parsed = parse_ligand_code_input(raw_code)
        if parsed.invalid:
            QMessageBox.warning(
                self, "RCSB 配体代码不可用",
                "下列内容不是 1-5 位字母数字 CCD 代码：" + ", ".join(parsed.invalid),
            )
            return
        candidates = list(parsed.candidates)
        if not candidates:
            reason = (
                "输入中的 UNL/LIG 等只是未知配体占位符。"
                if parsed.placeholders else
                "HETATM/ATOM 是 PDB 记录类型，不是配体代码。"
                if parsed.record_words else
                "没有检测到可用的 CCD 代码。"
            )
            QMessageBox.information(
                self, "改用当前配体坐标",
                reason + "\n将改为分离当前选中的对接配体并直接生成 GAFF2 ITP/GRO。",
            )
            self._auto_parameterize_selected_ligand()
            return
        if len(candidates) > 1:
            chosen, selected_ok = QInputDialog.getItem(
                self,
                "选择一个 RCSB 候选",
                "检测到多个真实 CCD 候选，请选择一个；使用前会与当前配体的重元素组成核对：",
                candidates,
                0,
                False,
            )
            if not selected_ok:
                return
            code = str(chosen)
        else:
            code = candidates[0]
        try:
            from workflow.rcsb_fetch import validate_ligand_code
            code = validate_ligand_code(code)
        except Exception as exc:
            QMessageBox.warning(self, "RCSB 配体代码不可用", str(exc))
            return
        net_charge = self._confirm_ligand_formal_charge(
            identity.component_id,
            f"{identity.component_id}（{','.join(identity.residue_names) or '未知残基'}）",
            self.component_charge_results.get(identity.component_id),
        )
        if net_charge is None:
            return
        self._store_current_ligand_parameters()
        output_dir = self._unused_parameterization_dir(
            self._parameterization_base_dir(), f"autogmx_rcsb_{code}",
        )
        config = {
            "forcefield": {"protein": forcefield},
            "environment": {"ph": self.ph.value()},
            "execution": {"ligand_backend": "auto"},
            "wsl": {"enabled": True},
        }
        self.workflow_tabs.setCurrentIndex(1)
        self.log.appendPlainText(
            f"正在从 RCSB 获取配体 {code}，先与当前配体重元素组成核对，再生成 GAFF2 拓扑…"
            + (f"（已忽略占位符：{', '.join(parsed.placeholders)}）" if parsed.placeholders else "")
        )
        thread = QThread(self)
        worker = RcsbLigandWorker(code, output_dir, config, identity, net_charge)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_rcsb_done)
        worker.failed.connect(self._on_rcsb_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._rcsb_finished)
        self._rcsb_thread = thread
        self._rcsb_worker = worker
        self.rcsb_button.setEnabled(False)
        thread.start()

    def _apply_generated_ligand(
        self,
        itp,
        gro,
        log_line: str,
        title: str,
        body: str,
        *,
        generated_coordinates_match_pose: bool = False,
    ) -> None:
        """Shared tail for RCSB/SMILES ligand generation: switch to the import
        route + AMBER family while preserving the selected docking pose."""
        import_index = self.ligand_method.findData("import")
        if import_index >= 0:
            self.ligand_method.setCurrentIndex(import_index)
        family_index = self.ligand_forcefield_family.findData("amber")
        if family_index >= 0:
            self.ligand_forcefield_family.setCurrentIndex(family_index)
        self.ligand_itp.setText(str(itp))
        selected_pose = self._selected_ligand() is not None and Path(self.input.text()).is_file()
        # The generated GRO is an ideal/generated reference conformer. Leaving
        # this field empty makes prepare_ligand rebuild coordinates from the
        # selected docking component and then verify atom names/order against
        # the generated ITP. A mismatch stops safely instead of moving the
        # ligand out of its docked pose.
        self.ligand_gro.setText(
            str(gro) if generated_coordinates_match_pose or not selected_pose else ""
        )
        self._store_current_ligand_parameters()
        pose_note = (
            "\n该 GRO 由当前选中的对接构象直接生成，已与 ITP 核对并将用于后续 MD。"
            if selected_pose and generated_coordinates_match_pose else
            "\n已保留当前最终主配体的对接坐标；生成的参考 GRO 不会自动用于 MD。"
            "准备阶段会核对它与 ITP 的原子数、名称和顺序，不能安全对应时将停止。"
            if selected_pose else ""
        )
        self.log.appendPlainText(log_line + pose_note)
        QMessageBox.information(self, title, body + pose_note)

    def _on_ligand_generation_failed(self, source: str, message: str) -> None:
        """Shared failure handler for RCSB/SMILES ligand generation."""
        if self._closing:
            return
        self.log.appendPlainText(f"{source} 生成/参数化失败：{message}")
        for item in diagnose(message, include_fallback=False):
            self.log.appendPlainText(f"  ⚠ 实时诊断：{item['cause']} → {item['suggestion']}")
        QMessageBox.critical(self, f"{source} 失败", message)

    @Slot(object)
    def _on_rcsb_done(self, result) -> None:
        if self._closing:
            return
        s = result.structure
        self._apply_generated_ligand(
            result.itp, result.gro,
            f"RCSB 完成：{s.code}（{s.source}，{s.atom_count} 原子）→ {result.itp}",
            "RCSB 完成",
            f"已从 RCSB 获取 {s.code}（{s.source} 坐标，{s.atom_count} 原子）并生成 GAFF2 拓扑："
            f"\nITP：{result.itp}\nGRO：{result.gro}\n\n请复核质子化/互变异构体、净电荷与力场家族一致后再使用。",
        )

    @Slot(str)
    def _on_rcsb_failed(self, message: str) -> None:
        self._on_ligand_generation_failed("RCSB", message)

    def _rcsb_finished(self) -> None:
        self._rcsb_thread = None
        self._rcsb_worker = None
        if not self._closing:
            self._update_parameterization_action_state()

    def _generate_from_smiles(self) -> None:
        """Build a ligand's GAFF2 topology from the inline SMILES fields (one click)."""
        if self._smiles_thread is not None:
            QMessageBox.information(self, "SMILES", "上一个 SMILES 任务仍在进行，请稍候。")
            return
        if not self._require_parameterization_conditions():
            return
        forcefield = self.forcefield.currentText()
        if forcefield not in {"amber99sb-ildn", "amber14sb"}:
            QMessageBox.warning(
                self, "需要 AMBER 力场",
                "SMILES→ACPYPE 生成 GAFF2 参数，仅可搭配 AMBER 蛋白力场；请先在“蛋白力场”选择 AMBER。",
            )
            return
        try:
            from workflow.ligand import validate_smiles
            smiles = validate_smiles(self.smiles_input.text())
        except Exception as exc:  # noqa: BLE001 - show the reason, don't start a job
            QMessageBox.warning(self, "SMILES 无效", str(exc))
            self.smiles_input.setFocus()
            return
        name = (self.smiles_name.text() or "LIG").strip() or "LIG"
        charge = int(self.smiles_charge.value())
        output_dir = self._unused_parameterization_dir(
            self._parameterization_base_dir(), f"autogmx_smiles_{name}",
        )
        config = {
            "forcefield": {"protein": forcefield},
            "environment": {"ph": self.ph.value()},
            "execution": {"ligand_backend": "auto"},
            "wsl": {"enabled": True},
        }
        self.workflow_tabs.setCurrentIndex(1)
        self.log.appendPlainText(
            f"正在从 SMILES 生成配体 {name} 并赋 GAFF2 拓扑…（Open Babel 3D + ACPYPE，可能需要数十秒）"
        )
        thread = QThread(self)
        worker = SmilesLigandWorker(smiles, name, int(charge), output_dir, config)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_smiles_done)
        worker.failed.connect(self._on_smiles_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._smiles_finished)
        self._smiles_thread = thread
        self._smiles_worker = worker
        self.smiles_button.setEnabled(False)
        thread.start()

    @Slot(object)
    def _on_smiles_done(self, result) -> None:
        if self._closing:
            return
        self._apply_generated_ligand(
            result.itp, result.gro,
            f"SMILES 完成：{result.name}（净电荷 {result.net_charge}）→ {result.itp}",
            "SMILES 完成",
            f"已从 SMILES 生成 {result.name} 的 GAFF2 拓扑：\nSMILES：{result.smiles}"
            f"\nITP：{result.itp}\nGRO：{result.gro}\n\n请复核 3D 构象、质子化/互变异构体与净电荷后再使用。",
        )

    @Slot(str)
    def _on_smiles_failed(self, message: str) -> None:
        self._on_ligand_generation_failed("SMILES", message)

    def _smiles_finished(self) -> None:
        self._smiles_thread = None
        self._smiles_worker = None
        if not self._closing:
            self._update_parameterization_action_state()

    def _solution_ui_state(self) -> dict[str, object]:
        """Return one canonical interpretation of all solution-composition controls."""
        bulk = self.salt_component.currentData()
        bulk_amount = self.salt_amount.value() if bulk in AUTOMATIC_SALTS else 0.0
        bulk_enabled = bulk in AUTOMATIC_SALTS and bulk_amount > 0
        bulk_component = str(bulk) if bulk in AUTOMATIC_SALTS and bulk_enabled else None
        ui_category = str(self.solution_kind.currentData() or "none")
        molecular = ui_category == "molecular-ion"
        organic = ui_category == "organic-solvent"
        if molecular or organic:
            component = self.solution_component.currentText().strip()
            amount = self.solution_amount.value()
            category = "organic-solvent" if organic else "ion"
            unit = str(self.solution_unit.currentData() or "% v/v") if organic else "mM"
            incorporation = "automatic-reviewed" if amount > 0 else "none"
        else:
            # The legacy executor requires an ion-shaped no-additive record.
            # It carries zero amount, so the independently configured bulk salt
            # remains the only salt target and is never counted twice.
            # The legacy executor expects an ion-shaped no-additive record;
            # the canonical bulk-salt setting above carries the real decision.
            component = bulk_component or "NaCl"
            amount = 0.0
            category = "ion"
            unit = "mM"
            incorporation = "automatic"
        return {
            "ui_category": ui_category,
            "category": category,
            "component": component,
            "amount": amount,
            "unit": unit,
            "incorporation": incorporation,
            "molecular": molecular,
            "organic": organic,
            "bulk_component": bulk_component,
            "bulk_amount_mM": bulk_amount,
            "bulk_enabled": bulk_enabled,
            "neutralize": self.salt_neutralize.isChecked(),
        }

    def _solution_kind_changed(self, _index: int = 0) -> None:
        category = self.solution_kind.currentData()
        if not getattr(self, "_applying_no_external_salt", False) and hasattr(self, "no_external_salt"):
            self.no_external_salt.blockSignals(True)
            self.no_external_salt.setChecked(False)
            self.no_external_salt.blockSignals(False)
        self.solution_component.clear()
        organic = category == "organic-solvent"
        for widget in (self.solution_unit, self.solution_molar_mass, self.solution_density):
            widget.setEnabled(organic)
        if category == "none":
            self.solution_component.setEditable(False)
            self.solution_component.addItem("无")
            self.solution_component.setEnabled(False)
            self.solution_amount.setRange(0, 0)
            self.solution_amount.setValue(0)
            self.solution_amount.setSuffix("")
            self.solution_amount.setEnabled(False)
            self.solution_note.setText(
                "不加入额外分子组分；上方体相 NaCl/KCl 浓度和自动中和设置仍会生效。"
            )
        elif category == "molecular-ion":
            self.solution_component.setEnabled(True)
            self.solution_component.setEditable(True)
            self.solution_component.addItems(["NH4Cl"])
            self.solution_amount.setRange(0, 5000)
            self.solution_amount.setValue(150)
            self.solution_amount.setSuffix(" mM")
            self.solution_amount.setEnabled(True)
            preferred_method = (
                "acpype"
                if self.forcefield.currentText() in {"amber99sb-ildn", "amber14sb"}
                else "import"
            )
            method_index = self.solution_parameterization.findData(preferred_method)
            if method_index >= 0 and not self._solution_parameterization_explicit:
                self.solution_parameterization.setCurrentIndex(method_index)
            self.solution_note.setText(
                "NH₄Cl 或自定义多原子离子可导入兼容参数，或在 AMBER 下自动生成 GAFF2；软件先插入分子离子，"
                "再按电荷加入反离子，并可叠加上方独立设置的 NaCl/KCl 体相盐。"
            )
        else:
            self.solution_component.setEnabled(True)
            self.solution_component.addItems([
                "DMSO", "ethanol", "methanol", "acetonitrile", "glycerol",
                "isopropanol", "acetone", "ethylene glycol", "PEG oligomer (custom)",
            ])
            self.solution_component.setEditable(True)
            self.solution_amount.setRange(0, 99.999)
            self.solution_amount.setValue(5)
            self.solution_amount.setEnabled(True)
            self._solution_unit_changed()
            self._solution_component_changed(self.solution_component.currentText())
            if not self._solution_parameterization_explicit:
                method = (
                    "import" if self.solvent_itp.text().strip() or self.solvent_gro.text().strip()
                    else "acpype" if self.forcefield.currentText() in {"amber99sb-ildn", "amber14sb"}
                    else "import"
                )
                self.solution_parameterization.setCurrentIndex(self.solution_parameterization.findData(method))
            self.solution_note.setText(
                "AMBER 可自动生成 GAFF2 或导入兼容参数；其他家族须导入经审定 ITP/GRO。程序先插入共溶剂再补水，"
                "随后从最终坐标重新计算并报告实际含量。"
            )
        self._solution_component_changed(self.solution_component.currentText())
        self._solution_parameterization_changed()
        self._update_solvent_summary()

    def _solution_parameterization_selected(self, _index: int = 0) -> None:
        self._solution_parameterization_explicit = True
        self._solution_parameterization_changed()

    def _solution_parameter_preflight(self) -> dict:
        from workflow.solution_preflight import SolutionComponentPreflight

        state = self._solution_ui_state()
        solution = {
            **state, "parameterization": self.solution_parameterization.currentData(),
            "smiles": self.solution_smiles.text().strip(),
            "forcefield_family": self.solvent_forcefield_family.currentData(),
            "molecular_ion_charge": self.solution_molecular_charge.value(),
            **{key: str(self._resolved_user_path(field.text()) or "")
               for key, field in (("itp", self.solvent_itp), ("gro", self.solvent_gro),
                                  ("prm", self.solvent_prm))},
        }
        return SolutionComponentPreflight.evaluate(solution, self.forcefield.currentText())

    def _solution_parameterization_changed(self, _index: int = 0) -> None:
        """Toggle import ITP/GRO fields vs the SMILES field for the auto route."""
        category = self.solution_kind.currentData()
        active = category in {"organic-solvent", "molecular-ion"}
        acpype = active and self.solution_parameterization.currentData() == "acpype"
        self.solution_parameterization.setEnabled(active)
        self.solution_smiles.setEnabled(acpype)
        # Imported ITP/GRO/PRM and the manual family are only used by the import route.
        for field, button in self._solvent_import_controls:
            field.setEnabled(active and not acpype)
            button.setEnabled(active and not acpype)
        self.solvent_forcefield_family.setEnabled(active and not acpype)
        if acpype:
            self._autofill_solution_smiles()
        if active:
            # Preview is non-blocking: do not probe WSL or run chemistry in the UI thread.
            family = PROTEIN_FORCEFIELD_FAMILIES.get(self.forcefield.currentText().lower())
            label = "有机共溶剂" if category == "organic-solvent" else "分子离子"
            if acpype and family == "amber":
                self.solution_note.setText(
                    f"{label}：已选择自动 ACPYPE/GAFF2（AM1-BCC，AMBER）。等待自动参数化；"
                    "执行时检查 Open Babel、ACPYPE、antechamber，生成后仍需完整拓扑验证。")
            elif family != "amber":
                self.solution_note.setText(
                    f"{label}：当前力场 {self.forcefield.currentText()}；自动 GAFF2 仅支持 AMBER。"
                    "请选择导入与当前力场兼容的 ITP/GRO/PRM，禁止跨家族混参。")
            else:
                self.solution_note.setText(
                    f"{label}：当前选择导入审定 ITP/GRO；如果尚无参数，AutoGMX 建议切换自动 ACPYPE/GAFF2。")

    def _autofill_solution_smiles(self) -> None:
        """Prefill a preset molecule's canonical SMILES for the auto route."""
        component = self.solution_component.currentText().strip()
        category = self.solution_kind.currentData()
        presets = ORGANIC_SOLVENT_PRESETS if category == "organic-solvent" else MOLECULAR_ION_PRESETS
        key = component.casefold().replace("-", " ").replace("_", " ")
        preset = next((value for name, value in presets.items()
                       if name.casefold().replace("-", " ").replace("_", " ") == key), None)
        if preset and preset.get("smiles") and not self.solution_smiles.text().strip():
            self.solution_smiles.setText(str(preset["smiles"]))

    def _solution_unit_changed(self, _index: int = 0) -> None:
        if self.solution_kind.currentData() == "organic-solvent":
            self.solution_amount.setSuffix(" " + str(self.solution_unit.currentData() or "% v/v"))

    def _solution_component_changed(self, name: str) -> None:
        category = self.solution_kind.currentData()
        identity = (category, name.strip().casefold().replace("-", " ").replace("_", " "))
        previous = getattr(self, "_solution_component_identity", None)
        changed = identity != previous
        self._solution_component_identity = identity
        if changed:
            for field in (self.solution_smiles, self.solvent_itp, self.solvent_gro, self.solvent_prm):
                field.clear()
            self.solvent_forcefield_family.setCurrentIndex(0)
            self.solution_molar_mass.setValue(0)
            self.solution_density.setValue(0)
            self.solution_molecular_charge.setValue(0)
            self.solution_counterion.setCurrentText("")
            self.solution_counterion_charge.setValue(0)
            # Invalidate associations, never delete parameter files or MD outputs.
            self._solution_parameter_manifest = None
            self._solution_preflight_result = None
        molecular_ion = category == "molecular-ion"
        needs_reviewed_parameters = category == "organic-solvent" or molecular_ion
        self.solvent_forcefield_family.setEnabled(needs_reviewed_parameters)
        for field, button in self._solvent_import_controls:
            field.setEnabled(needs_reviewed_parameters)
            button.setEnabled(needs_reviewed_parameters)
        for widget in (
            self.solution_molecular_charge,
            self.solution_counterion,
            self.solution_counterion_charge,
        ):
            widget.setEnabled(molecular_ion)
        if molecular_ion and changed:
            preset = MOLECULAR_ION_PRESETS.get(name)
            if preset:
                self.solution_molecular_charge.setValue(int(preset["molecular_ion_charge"]))
                self.solution_counterion.setCurrentText(str(preset["counterion"]))
                self.solution_counterion_charge.setValue(int(preset["counterion_charge"]))
        preset = ORGANIC_SOLVENT_PRESETS.get(name)
        if preset is None:
            preset = next(
                (value for key, value in ORGANIC_SOLVENT_PRESETS.items()
                 if key.casefold().replace("-", " ").replace("_", " ") == identity[1]),
                None,
            )
        if preset and changed and category == "organic-solvent":
            self.solution_molar_mass.setValue(float(preset["molar_mass_g_mol"]))
            self.solution_density.setValue(float(preset["density_g_ml"]))
        elif category == "organic-solvent" and name and changed:
            self.solution_molar_mass.setValue(0)
            self.solution_density.setValue(0)
            self.solution_note.setText(
                "自定义/PEG 共溶剂必须明确填写该单一化学物种的摩尔质量、密度和审定 ITP/GRO；"
                "分布型 PEG 混合物不能用一个虚构平均分子替代。"
            )
        if changed and category in {"organic-solvent", "molecular-ion"}:
            self._autofill_solution_smiles()
        # Re-apply the import/auto field state so switching component keeps the
        # SMILES-only layout intact in the automatic parameterization mode.
        self._solution_parameterization_changed()
        self._update_solvent_summary()

    def _parameterization_conditions_ready(self) -> bool:
        return bool(self.parameterization_conditions_confirmed.isChecked())

    def _parameterization_condition_changed(self, _value=None) -> None:
        """Invalidate the acknowledgement whenever pH or force field changes."""
        if self.parameterization_conditions_confirmed.isChecked():
            self.parameterization_conditions_confirmed.setChecked(False)
        else:
            self._update_parameterization_action_state()

    def _require_parameterization_conditions(self) -> bool:
        if self._parameterization_conditions_ready():
            return True
        QMessageBox.warning(
            self,
            "请先确认参数化条件",
            f"请先在配体参数区上方设置并确认目标 pH（当前 {self.ph.value():g}）和"
            f"蛋白力场（当前 {self.forcefield.currentText()}）。\n\n"
            "这里的 pH 表示参数化采用的固定质子化状态，不是恒 pH MD；"
            "配体的质子化形式与净电荷仍需逐个复核。",
        )
        self.parameterization_conditions_confirmed.setFocus()
        return False

    def _update_parameterization_action_state(self, _value=None) -> None:
        """Apply one source of truth to every parameterization entry point."""
        if self._restart_id or self._restart_thread:
            return
        ready = self._parameterization_conditions_ready()
        process_busy = bool(
            self.process is not None and self.process.state() != QProcess.NotRunning
        )
        selected_any = bool(self._selected_ids())
        selected_ligand = self._selected_ligand()
        heme_selected = bool(
            selected_ligand and set(selected_ligand.residue_names) & HEME_RESIDUES
        )
        amber = self.forcefield.currentText() in {"amber99sb-ildn", "amber14sb"}

        if hasattr(self, "parameterize_button"):
            self.parameterize_button.setEnabled(ready and selected_any and not process_busy)
        if hasattr(self, "ligand_auto_parameterize_button"):
            self.ligand_auto_parameterize_button.setEnabled(
                ready and amber and selected_ligand is not None and not heme_selected
                and self._auto_ligand_thread is None and not process_busy
            )
        if hasattr(self, "rcsb_button"):
            self.rcsb_button.setEnabled(
                ready and amber and selected_ligand is not None and not heme_selected
                and self._rcsb_thread is None and not process_busy
            )
        if hasattr(self, "smiles_button"):
            self.smiles_button.setEnabled(
                ready and amber and self._smiles_thread is None and not process_busy
            )

    def _forcefield_changed(self, forcefield: str) -> None:
        """Expose only water models accepted by the reviewed compatibility table."""
        previous = self.water.currentText()
        options = compatible_water_models(forcefield)
        self.water.blockSignals(True)
        self.water.clear()
        self.water.addItems(list(options))
        if previous in options:
            self.water.setCurrentText(previous)
        elif options:
            self.water.setCurrentIndex(0)
        self.water.blockSignals(False)
        if (
            hasattr(self, "solution_parameterization")
        ):
            self._solution_parameterization_changed()
        self._update_solvent_summary()

    def _update_solvent_summary(self, _value=None) -> None:
        if not hasattr(self, "solvent_summary"):
            return
        options = compatible_water_models(self.forcefield.currentText())
        selected = self.water.currentText() or "未选择"
        solution_state = self._solution_ui_state()
        bulk_text = (
            f"{solution_state['bulk_component']} {float(solution_state['bulk_amount_mM']):g} mM"
            if solution_state["bulk_enabled"] else "无体相盐（0 mM）"
        )
        extra_text = (
            f"{solution_state['component']} {float(solution_state['amount']):g} {solution_state['unit']}"
            if float(solution_state["amount"]) > 0 else "无附加组分"
        )
        buffer_text = (
            f"{buffer_preset(str(self.buffer_name.currentData()))['label']} "
            f"{self.buffer_amount.value():g} mM"
            + ("（显式）" if self.buffer_explicit.isChecked() else "（仅记录）")
            if self.buffer_name.currentData() != "none" and self.buffer_amount.value() > 0
            else "无"
        )
        status = "兼容" if selected in options else "不兼容/未审定"
        model_info = WATER_MODEL_INFO.get(selected, {})
        self.solvent_summary.setText(
            f"{self.forcefield.currentText()} → 水模型 {selected}（{status}；允许："
            f"{', '.join(options) or '无内置策略'}；{model_info.get('sites', '?')} 位点；"
            f"相对成本 {model_info.get('relative_cost', '未知')}）。"
            f"体相盐：{bulk_text}；缓冲液：{buffer_text}；附加组分：{extra_text}；"
            f"自动中和={'是' if solution_state['neutralize'] else '否'}。"
            "pH 采用固定质子化状态；His、活性中心、金属和显式缓冲液仍需人工复核。"
        )

    def _update_phosphate_buffer_state(self, _value=None) -> None:
        if not hasattr(self, "phosphate_buffer_panel"):
            return
        self.phosphate_buffer_panel.set_target_ph(self.ph.value())
        preset = buffer_preset(str(self.buffer_name.currentData() or "none"))
        selected = str(preset["id"]) != "none"
        phosphate = str(preset["id"]) == "phosphate"
        self.explicit_buffer_panel.set_buffer(str(preset["id"]), self.ph.value())
        if not selected and self.buffer_explicit.isChecked():
            self.buffer_explicit.blockSignals(True)
            self.buffer_explicit.setChecked(False)
            self.buffer_explicit.blockSignals(False)
        self.buffer_explicit.setEnabled(selected)
        self.buffer_explicit.setText(
            "显式加入 K2HPO4/KH2PO4（需审定参数）"
            if phosphate else "显式加入所选缓冲液（需审定的各形态参数）"
            if selected else "未选择缓冲液"
        )
        ranges = " / ".join(
            f"pH {float(low):g}–{float(high):g}"
            for low, high in preset["recommended_pH_ranges"]
        ) or "无推荐范围"
        typical = preset["typical_mM_range"]
        concentration = (
            f"常见浓度 {float(typical[0]):g}–{float(typical[1]):g} mM；"
            if len(typical) == 2 and float(typical[1]) > 0 else ""
        )
        self.buffer_info.setText(
            f"{preset['label']}：{ranges}；{preset['pka']}；{concentration}{preset['note']}"
        )
        active = selected and self.buffer_explicit.isChecked()
        self.phosphate_buffer_panel.set_active(active and phosphate)
        self.explicit_buffer_panel.set_active(active and not phosphate)
        self._update_solvent_summary()

    def _default_ligand_parameter_config(self) -> dict[str, object]:
        # The Windows build can transparently use the configured WSL2 ligand
        # environment, so an AMBER project should be automatic by default too.
        method = (
            "acpype"
            if self.forcefield.currentText() in {"amber99sb-ildn", "amber14sb"}
            else "import"
        )
        return {
            "parameterization": method,
            "forcefield_family": None if method == "import" else "amber",
            "itp": "", "gro": "", "prm": "", "parameter_folder": "",
            "net_charge_override": None,
            # AUTO keeps its provenance: the requested mode is stored next to
            # the resolved state instead of being flattened into a manual
            # override (V4 spec sections 45-48).
            "ligand_state_mode": "auto",
            "ligand_state_request": None,
            "database_identity": None,
            "database_search_status": None,
            "identification_report": "",
        }

    def _store_current_ligand_parameters(self, _value=None) -> None:
        if self._loading_ligand_parameters or not self._loaded_ligand_parameter_id:
            return
        stored = dict(self.ligand_parameter_configs.get(
            self._loaded_ligand_parameter_id, {},
        ))
        stored.update({
            "parameterization": str(self.ligand_method.currentData()),
            "forcefield_family": self.ligand_forcefield_family.currentData(),
            "itp": self.ligand_itp.text().strip(),
            "gro": self.ligand_gro.text().strip(),
            "prm": self.ligand_prm.text().strip(),
            "parameter_folder": self.ligand_parameter_folder.text().strip(),
            "net_charge_override": (
                int(self.ligand_charge.value())
                if self.ligand_charge_override.isChecked() else None
            ),
            # The checkbox is the only manual authority.  With it cleared the
            # ligand stays in automatic mode so a resolved state is never
            # rewritten as "the user manually said so".
            "ligand_state_mode": (
                "manual" if self.ligand_charge_override.isChecked() else "auto"
            ),
        })
        self.ligand_parameter_configs[self._loaded_ligand_parameter_id] = stored

    def _ligand_parameter_target_changed(self, _index: int = 0) -> None:
        self._store_current_ligand_parameters()
        identifier = self.ligand_parameter_target.currentData()
        self._loaded_ligand_parameter_id = str(identifier) if identifier else None
        config = self.ligand_parameter_configs.setdefault(
            str(identifier), self._default_ligand_parameter_config(),
        ) if identifier else self._default_ligand_parameter_config()
        self._loading_ligand_parameters = True
        try:
            method_index = self.ligand_method.findData(config.get("parameterization"))
            self.ligand_method.setCurrentIndex(method_index if method_index >= 0 else 0)
            family_index = self.ligand_forcefield_family.findData(config.get("forcefield_family"))
            self.ligand_forcefield_family.setCurrentIndex(family_index if family_index >= 0 else 0)
            self.ligand_itp.setText(str(config.get("itp") or ""))
            self.ligand_gro.setText(str(config.get("gro") or ""))
            self.ligand_prm.setText(str(config.get("prm") or ""))
            self.ligand_parameter_folder.setText(str(config.get("parameter_folder") or ""))
            override = config.get("net_charge_override")
            self.ligand_charge_override.setChecked(override is not None)
            if override is not None:
                self.ligand_charge.setValue(int(override))
        finally:
            self._loading_ligand_parameters = False
        self._ligand_method_changed()

    def _refresh_ligand_parameter_targets(self) -> None:
        self._store_current_ligand_parameters()
        previous = self.ligand_parameter_target.currentData()
        selected_ids = set(self._ligand_ids())
        targets = [
            component for component in self.components
            if component.id in selected_ids and component.kind not in POLYMER_TYPES
        ]
        self.ligand_parameter_target.blockSignals(True)
        self.ligand_parameter_target.clear()
        for component in targets:
            self.ligand_parameter_target.addItem(
                f"{component.label} | {component.id}", component.id,
            )
        index = self.ligand_parameter_target.findData(previous) if previous else -1
        self.ligand_parameter_target.setCurrentIndex(index if index >= 0 else (0 if targets else -1))
        self.ligand_parameter_target.blockSignals(False)
        self._ligand_parameter_target_changed()

    def _ligand_method_changed(self, _index: int = 0) -> None:
        self._store_current_ligand_parameters()
        selected_ligand = self._selected_ligand()
        heme_selected = bool(
            selected_ligand and set(selected_ligand.residue_names) & HEME_RESIDUES
        )
        needs_parameters = bool(selected_ligand and selected_ligand.kind not in POLYMER_TYPES)
        importing = needs_parameters and not heme_selected and self.ligand_method.currentData() == "import"
        automatic = needs_parameters and not heme_selected and self.ligand_method.currentData() == "acpype"
        self.ligand_method.setEnabled(needs_parameters and not heme_selected)
        self.ligand_forcefield_family.setEnabled(importing)
        self.ligand_charge_override.setEnabled(automatic)
        self.ligand_charge.setEnabled(automatic and self.ligand_charge_override.isChecked())
        for field, button in self._ligand_import_controls:
            field.setEnabled(importing)
            button.setEnabled(importing)
        self.ligand_parameter_folder.setEnabled(importing)
        self.ligand_parameter_folder_button.setEnabled(importing)
        for row in self._ligand_import_rows:
            self._ligand_form.setRowVisible(row, importing)
        self._ligand_form.setRowVisible(self._ligand_charge_row, automatic)
        if automatic and self.forcefield.currentText() not in {"amber99sb-ildn", "amber14sb"}:
            self.forcefield.setCurrentText("amber99sb-ildn")
        self._refresh_component_charges()
        self._update_parameterization_action_state()

    def _qm_enabled_changed(self, enabled: bool) -> None:
        available = enabled and self.qm_target.count() > 0
        gaussian = self.qm_engine.currentData() == "gaussian"
        self.qm_target.setEnabled(available)
        self.qm_engine.setEnabled(available)
        for widget in (self.qm_method, self.qm_unpaired, self.qm_solvent):
            widget.setEnabled(available and not gaussian)
        for widget in (self.qm_gaussian, self.qm_gaussian_mode, self.qm_gaussian_multiplicity):
            widget.setEnabled(available and gaussian)
        self.qm_gaussian_executable.setEnabled(available and gaussian and self.qm_gaussian_mode.currentData() == "run")

    def _selected_ids(self) -> list[str]:
        return [*self._protein_ids(), *self._ligand_ids()]

    def _protein_ids(self) -> list[str]:
        return [component.id for component in self.receptor_components]

    def _ligand_ids(self) -> list[str]:
        return self.ligand_component.checked_ids()

    def _selected_ligand(self) -> Component | None:
        identifier = self.ligand_parameter_target.currentData()
        return next((item for item in self.components if item.id == identifier), None)

    @staticmethod
    def _charge_text(result: ChargeResult) -> str:
        if result.net_charge is None:
            return "自动（拓扑阶段）"
        value = int(round(result.net_charge)) if abs(result.net_charge - round(result.net_charge)) < 1e-6 else result.net_charge
        prefix = "≈" if result.status == "estimated" else ""
        return f"{prefix}{value:+} e"

    @staticmethod
    def _resolved_user_path(text: str) -> Path | None:
        value = text.strip()
        if not value:
            return None
        return Path(value).expanduser().resolve()

    def _show_charge_results(self, results: dict[str, ChargeResult]) -> None:
        self.component_charge_results.update(results)
        self._update_role_details()

    def _update_role_details(self) -> None:
        lookup = {component.id: component for component in self.components}
        proteins = [lookup[item] for item in self._protein_ids() if item in lookup]
        ligands = [lookup[item] for item in self._ligand_ids() if item in lookup]
        if proteins:
            self.receptor_details.setText("\n".join(
                f"• {component.label}；{component.kind}；{component.atom_count} atoms；电荷 "
                f"{self._charge_text(self.component_charge_results[component.id]) if component.id in self.component_charge_results else '待拓扑确定'}"
                for component in proteins
            ))
        else:
            self.receptor_details.setText(
                "未识别到蛋白或核酸受体：只能对勾选的 Ligand 生成拓扑，不能启动完整 MD。"
            )
        if ligands:
            def identity_suffix(component: Component) -> str:
                identity = self.ligand_identities.get(component.id)
                if identity is None:
                    return ""
                ccd = ",".join(identity.ccd_candidates) or "未知，使用当前坐标"
                return f"；元素式 {identity.formula or '未知'}；CCD {ccd}"

            ligand_text = "\n".join(
                f"• {component.label}；{component.kind}；{component.atom_count} atoms；电荷 "
                f"{self._charge_text(self.component_charge_results[component.id]) if component.id in self.component_charge_results else '待拓扑确定'}"
                f"{identity_suffix(component)}"
                for component in ligands
            )
            if len(ligands) > 1:
                ligand_text += (
                    "\n⚠ 已多选：这些组分会共同进入同一个体系；若它们是不同对接候选，"
                    "请分别建立项目。"
                )
            self.ligand_details.setText(ligand_text)
        else:
            self.ligand_details.setText(
                "未勾选 Ligand：有受体时将进行受体单独模拟；无受体时请至少选择一个 Ligand。"
            )

    def _inferred_system_type(self, ligand_ids: list[str] | None = None) -> str:
        """Infer the broad solvent-policy system type from recognized roles."""
        ligand_ids = self._ligand_ids() if ligand_ids is None else ligand_ids
        if not self.receptor_components:
            return "other"
        nucleic = [item for item in self.receptor_components if item.kind == "nucleic acid"]
        proteins = [item for item in self.receptor_components if item.kind == "protein"]
        if nucleic and not proteins:
            residue_names = {
                name.upper() for component in nucleic for name in component.residue_names
            }
            return "DNA" if residue_names & {"DA", "DC", "DG", "DT"} else "RNA"
        return "protein-ligand" if ligand_ids else "protein"

    def _refresh_component_charges(self) -> None:
        source = Path(self.input.text()).expanduser()
        if not source.is_file() or not self.components:
            return
        try:
            atoms, refreshed = identify_components(source.resolve())
            by_id = {component.id: component for component in refreshed}
            results = {
                component.id: estimate_component_charge_automatically(
                    source.resolve(), atoms, by_id[component.id], self.ph.value()
                )
                for component in self.components
                if component.id in by_id
            }
            selected_non_polymers = [
                component for component in self._selected() if component.kind not in POLYMER_TYPES
            ]
            self._store_current_ligand_parameters()
            for component in selected_non_polymers:
                ligand_config = self.ligand_parameter_configs.get(component.id, {})
                imported = self._resolved_user_path(str(ligand_config.get("itp") or ""))
                if (
                    ligand_config.get("parameterization") == "import"
                    and imported is not None and imported.is_file()
                ):
                    results[component.id] = charge_from_itp(imported)
            self._show_charge_results(results)
        except Exception as exc:
            # Saving/preflight reports actionable errors; live refresh must not
            # interrupt ordinary editing with repeated modal dialogs.
            LOG.warning("实时电荷刷新失败；保存/预检时会再次验证：%s", exc)
            return

    def _lookup_csml(self) -> None:
        """Query the public CSML catalogue without uploading user structures."""
        if self._csml_thread is not None:
            return
        source = Path(self.input.text()).expanduser()
        if not source.is_file():
            QMessageBox.warning(self, "缺少结构", "请先选择并识别输入结构。")
            return
        target = self._selected_ligand()
        if target is None or target.kind in POLYMER_TYPES:
            QMessageBox.information(
                self,
                "请选择一个非聚合物",
                "请先在“当前配置的 Ligand”中选择要查询的小分子/辅因子。",
            )
            return
        try:
            atoms, refreshed = identify_components(source.resolve())
            component = next(item for item in refreshed if item.id == target.id)
        except Exception as exc:
            QMessageBox.critical(self, "无法生成查询指纹", str(exc))
            return
        charge = self.component_charge_results.get(component.id)
        charge_hint = charge.net_charge if charge else None
        cache_dir = ROOT / "cache" / "charmm_gui"
        thread = QThread(self)
        worker = CsmlLookupWorker(component, atoms, cache_dir, charge_hint)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_csml_result)
        worker.failed.connect(self._on_csml_failure)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._csml_finished)
        self._csml_thread = thread
        self._csml_worker = worker
        self.csml_lookup_button.setEnabled(False)
        self.csml_status.setText("正在读取 CHARMM-GUI 公共 CSML 目录；结构不会离开本机……")
        thread.start()

    @Slot(object)
    def _on_csml_result(self, result: CsmlLookupResult) -> None:
        if self._closing:
            return
        entries = [candidate.entry for candidate in result.candidates]
        source_label = "7 天本地缓存" if result.from_cache else "CHARMM-GUI 公共目录"
        if result.stale_cache:
            source_label += "（网络失败，使用过期缓存）"
        if not entries and result.offline_hints:
            entries = list(result.offline_hints)
            source_label = "离线 NADP(H) 提示（不可下载）"
        rows = [
            f"{entry.csm_id}: {entry.name} | charge {entry.charge:+g} e | "
            f"{entry.topology or 'topology 未列出'}"
            for entry in entries
        ]
        if rows:
            message = (
                f"来源：{source_label}\n\n" + "\n".join(rows)
                + "\n\n这些只是候选。PDB 缺少可靠键级/氢信息，必须确认氧化态、质子化、"
                  "原子命名及所选力场；确认后在 Ligand Reader 下载完整 GROMACS 参数包。"
            )
        else:
            message = (
                "公开 CSML 目录没有给出可解释的候选。请在 CHARMM-GUI Ligand Reader 中人工检查，"
                "或导入与当前力场匹配的 ITP/GRO。"
            )
        if result.network_error:
            message += f"\n\n联网信息：{result.network_error}"
        self.csml_status.setText(
            f"查询完成：{len(rows)} 个候选；未自动选择或修改电荷。目录：{CSML_CATALOG_URL}"
        )
        self.log.appendPlainText("CHARMM-GUI CSML 查询：\n" + message)
        QMessageBox.information(self, "CHARMM-GUI CSML 候选（需人工确认）", message)

    @Slot(str)
    def _on_csml_failure(self, message: str) -> None:
        if self._closing:
            return
        self.csml_status.setText("联网查询失败；离线导入和预检仍可使用。")
        QMessageBox.warning(self, "CHARMM-GUI 查询失败", message)

    @Slot()
    def _csml_finished(self) -> None:
        self._csml_thread = None
        self._csml_worker = None
        if not self._closing:
            self.csml_lookup_button.setEnabled(True)

    def shutdown_network_lookup(self) -> bool:
        """Boundedly wait for read-only/network tasks before destroying their QThreads."""
        self._closing = True
        if hasattr(self, "_box_preview_controller"):
            self._box_preview_controller.shutdown()
        ok = True
        for thread in (
            self._csml_thread,
            self._rcsb_thread,
            self._auto_ligand_thread,
            self._smiles_thread,
            self._vmd_box_probe_thread,
        ):
            if thread is None or not thread.isRunning():
                continue
            thread.requestInterruption()
            thread.quit()
            # urllib cannot be interrupted mid-socket, but requests are timeout-bounded;
            # if a thread has not exited, MainWindow postpones destruction, never kills it.
            ok = ok and bool(thread.wait(9000))
        return ok

    def _component_selection_changed(self, _index: int = 0) -> None:
        self._queue_md_start_refresh()
        self._refresh_primary_ligand_targets()
        self._refresh_qm_targets()
        self._refresh_ligand_parameter_targets()
        self._update_role_details()
        self._essential_form.setRowVisible(self.receptor_details, bool(self.all_components))
        self._essential_form.setRowVisible(self.ligand_details, bool(self.all_components))
        self._essential_form.setRowVisible(self.ligand_component, bool(ligand_candidate_components(self.components)))
        self._essential_form.setRowVisible(self.primary_ligand, self.primary_ligand.count() > 1)
        has_ligand = self.ligand_parameter_target.count() > 0
        self._essential_form.setRowVisible(self.ligand_settings, has_ligand)
        self._essential_form.setRowVisible(self.ligand_empty_hint, not has_ligand)
        has_ligand = bool(self._ligand_ids())
        self.mmgbsa.setEnabled(has_ligand)
        if not has_ligand:
            self.mmgbsa.setChecked(False)
        if self.components:
            inferred = self._inferred_system_type(self._ligand_ids())
            system_index = self.system_type.findData(inferred)
            if system_index >= 0:
                self.system_type.setCurrentIndex(system_index)
            receptor_text = ", ".join(self._protein_ids()) or "无"
            ligand_text = ", ".join(self._ligand_ids()) if has_ligand else "未选择"
            self.component_summary.setText(
                f"已识别 {len(self.all_components)} 个组分；自动保留受体："
                f"{receptor_text}；本次 Ligand：{ligand_text}；体系类型自动推断为 {inferred}。"
            )
        self._update_box_recommendation()

    def _timestep_changed(self, _index: int = 0) -> None:
        timestep = float(self.timestep.currentData() or 2.0)
        hmr_required = timestep > 2.5
        self.hmr.setEnabled(hmr_required)
        self.hmr.setChecked(hmr_required)
        self._update_duration_summary()

    def _update_box_recommendation(self, _value=None) -> None:
        if not self._structure_atoms or not self.all_components:
            self.box_summary.setText("识别结构后显示盒型体积、水数、总原子数和推荐理由。")
            self._update_box_preview_availability()
            return
        try:
            from workflow.box_selection import compare_box_candidates

            plan = compare_box_candidates(
                self._structure_atoms,
                self.all_components,
                self._selected_ids(),
                distance_nm=self.box_distance.value(),
                system_type=str(self.system_type.currentData() or "protein-ligand"),
            )
            selected_type = str(self.box_type.currentData() or "auto")
            actual_type = plan["recommended_type"] if selected_type == "auto" else selected_type
            candidate = next(
                item for item in plan["candidates"] if item["type"] == actual_type
            )
            prefix = "自动推荐" if selected_type == "auto" else "手动选择"
            self.box_summary.setText(
                f"{prefix} {actual_type}：估算体积 {candidate['estimated_volume_nm3']:.1f} nm³，"
                f"约 {candidate['estimated_water_molecules']:,} 个水、"
                f"{candidate['estimated_total_atoms']:,} 个总原子；{plan['recommendation_reason']}"
            )
        except Exception as exc:
            self.box_summary.setText(f"暂时无法比较盒型：{exc}")
        self._schedule_box_preview_update()

    def _box_preview_snapshot(self) -> BoxPreviewSnapshot:
        """Build a read-only planning snapshot from the current parameter page."""
        from workflow.box_preview import planned_box_preview, render_preview_pdb
        from workflow.box_selection import compare_box_candidates

        if not self._structure_atoms or not self.all_components:
            raise ValueError("尚未导入并识别结构")
        selected_ids = self._selected_ids()
        if not selected_ids:
            raise ValueError("尚未选择要进入模拟盒的 Protein/Ligand")
        output_text = self.output.text().strip()
        if not output_text:
            raise ValueError("尚未选择项目输出目录")
        project_root = Path(output_text).expanduser().resolve()
        requested = str(self.box_type.currentData() or "auto")
        if requested == "auto":
            comparison = compare_box_candidates(
                self._structure_atoms,
                self.all_components,
                selected_ids,
                distance_nm=self.box_distance.value(),
                system_type=str(self.system_type.currentData() or "protein-ligand"),
            )
            actual_type = str(comparison["recommended_type"])
        else:
            actual_type = requested
        state = planned_box_preview(
            self._structure_atoms,
            self.all_components,
            selected_ids,
            box_type=actual_type,
            distance_nm=self.box_distance.value(),
        )
        pdb_text = render_preview_pdb(
            self._structure_atoms,
            self.all_components,
            selected_ids,
        )
        selected = set(selected_ids)
        ligand_resnames = tuple(dict.fromkeys(
            str(name).upper()
            for component in self.all_components
            if component.id in selected and component.kind not in POLYMER_TYPES
            for name in component.residue_names
            if re.fullmatch(r"[A-Za-z0-9]{1,5}", str(name))
        ))
        return BoxPreviewSnapshot(
            project_root=project_root,
            pdb_text=pdb_text,
            ligand_resnames=ligand_resnames,
            state=state,
            structure_fingerprint=hashlib.sha256(pdb_text.encode("utf-8")).hexdigest(),
        )

    def _preview_ready(self) -> bool:
        return bool(
            self._structure_atoms
            and self.all_components
            and self._selected_ids()
            and self.output.text().strip()
        )

    def _update_box_preview_availability(self) -> None:
        if not hasattr(self, "vmd_box_open_button"):
            return
        ready = self._preview_ready()
        probing = self._vmd_box_probe_thread is not None
        reconnect = self.vmd_box_reconnect_button.isEnabled()
        self.vmd_box_open_button.setEnabled(
            ready and not probing and not reconnect and not self._box_preview_controller.connected
        )
        self.vmd_box_close_button.setEnabled(self._box_preview_controller.connected)
        self.vmd_box_choose_button.setEnabled(not probing)
        if not ready:
            self.vmd_box_reconnect_button.setEnabled(False)
            self.vmd_box_status.setText("尚未导入结构；识别后可查看当前盒子。")
            self.vmd_box_geometry.setText("盒型、体积和最小边距将在这里显示。")

    def _schedule_box_preview_update(self, _value=None) -> None:
        if not hasattr(self, "_box_preview_controller"):
            return
        self._box_preview_controller.invalidate_measured()
        self._update_box_preview_availability()
        if self._preview_ready():
            self._box_preview_controller.schedule_update()

    @Slot(object)
    def _render_box_preview_status(self, status: BoxPreviewUiStatus) -> None:
        object_names = {
            "success": "BoxPreviewSuccess",
            "warning": "BoxPreviewWarning",
            "error": "BoxPreviewError",
            "neutral": "BoxPreviewNeutral",
        }
        self.vmd_box_status.setObjectName(object_names.get(status.level, "BoxPreviewNeutral"))
        self.vmd_box_status.setText(status.text)
        self.vmd_box_geometry.setText(status.details)
        style = self.vmd_box_status.style()
        style.unpolish(self.vmd_box_status)
        style.polish(self.vmd_box_status)
        ready = self._preview_ready()
        probing = self._vmd_box_probe_thread is not None
        self.vmd_box_open_button.setEnabled(
            ready and status.can_open and not status.can_reconnect and not probing
        )
        self.vmd_box_reconnect_button.setEnabled(
            ready and status.can_reconnect and not probing
        )
        self.vmd_box_close_button.setEnabled(status.connected)
        self.vmd_box_choose_button.setEnabled(not probing)

    @staticmethod
    def _vmd_box_record_path() -> Path:
        return RUNTIME_PREFIX / "install" / "vmd.json"

    def _open_vmd_box_preview(self) -> None:
        if not self._preview_ready():
            QMessageBox.information(
                self,
                "盒子预览尚未就绪",
                "请先导入结构并选择要进入体系的 Protein/Ligand。",
            )
            return
        if self._vmd_box_installation is not None:
            self._box_preview_controller.open_preview(self._vmd_box_installation)
            return
        from analysis.vmd_integration import load_vmd_record

        self._vmd_box_open_after_probe = True
        self._start_vmd_box_probe(load_vmd_record(self._vmd_box_record_path()), strict=False)

    def _choose_vmd_box_executable(self) -> None:
        if self._vmd_box_probe_thread is not None:
            return
        current = ""
        if self._vmd_box_installation is not None:
            current = str(self._vmd_box_installation.executable.parent)
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 VMD 可执行文件",
            host_dialog_start(current),
            "VMD (vmd.exe vmd *.command);;所有文件 (*)",
        )
        if path:
            self._vmd_box_open_after_probe = False
            self._start_vmd_box_probe(path, strict=True)

    def _start_vmd_box_probe(self, preferred: str | None, *, strict: bool) -> None:
        if self._vmd_box_probe_thread is not None:
            return
        self.vmd_box_status.setObjectName("BoxPreviewWarning")
        self.vmd_box_status.setText("正在后台验证 VMD；参数页仍可继续使用。")
        self.vmd_box_open_button.setEnabled(False)
        self.vmd_box_choose_button.setEnabled(False)
        thread = QThread(self)
        worker = VmdProbeWorker(preferred, strict=strict)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_vmd_box_probe_result)
        worker.failed.connect(self._on_vmd_box_probe_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._vmd_box_probe_finished)
        self._vmd_box_probe_thread = thread
        self._vmd_box_probe_worker = worker
        thread.start()

    @Slot(object)
    def _on_vmd_box_probe_result(self, result) -> None:
        self._vmd_box_installation = result
        if result is None:
            self._vmd_box_open_after_probe = False
            self.vmd_box_status.setObjectName("BoxPreviewWarning")
            self.vmd_box_status.setText("未检测到 VMD；请安装后点击“选择 VMD…”。")
            self.vmd_box_geometry.setText("VMD 缺失不会阻止保存配置、预检或 MD。")
            return
        from analysis.vmd_integration import save_vmd_record

        try:
            save_vmd_record(self._vmd_box_record_path(), result)
        except OSError as exc:
            self.log.appendPlainText(f"VMD 已验证，但路径记录保存失败：{exc}")
        self.vmd_box_status.setObjectName("BoxPreviewWarning")
        self.vmd_box_status.setText(
            f"VMD 已就绪：{result.version or '版本未报告'} · {result.executable}"
        )
        self._box_preview_controller.refresh_now()
        if self._vmd_box_open_after_probe:
            self._vmd_box_open_after_probe = False
            self._box_preview_controller.open_preview(result)

    @Slot(str)
    def _on_vmd_box_probe_failed(self, message: str) -> None:
        self._vmd_box_installation = None
        self._vmd_box_open_after_probe = False
        self.vmd_box_status.setObjectName("BoxPreviewError")
        self.vmd_box_status.setText("VMD 验证失败")
        self.vmd_box_geometry.setText(str(message))
        self.log.appendPlainText(f"VMD 盒子预览验证失败：{message}")

    def _vmd_box_probe_finished(self) -> None:
        self._vmd_box_probe_thread = None
        self._vmd_box_probe_worker = None
        self._update_box_preview_availability()

    def _apply_measured_box_preview(self) -> None:
        """Adopt the exact unsolvated editconf box produced by preflight."""
        if self.project_root is None or self.active_config is None:
            self._box_preview_controller.note_actual_unavailable(
                "项目或已保存配置尚不可用"
            )
            return
        try:
            from workflow.box_preview import measured_box_preview

            box_type = str(self.active_config.get("box", {}).get("type") or "")
            state, pdb_text = measured_box_preview(
                self.project_root / "reports" / "box_comparison.json",
                box_type,
            )
            self._box_preview_controller.set_measured_state(
                state,
                pdb_text=pdb_text,
            )
        except Exception as exc:  # noqa: BLE001 - preview is optional and user-facing
            self._box_preview_controller.note_actual_unavailable(
                f"{type(exc).__name__}: {exc}"
            )

    def _refresh_primary_ligand_targets(self) -> None:
        previous = self.primary_ligand.currentData()
        selected = set(self._ligand_ids())
        self.primary_ligand.blockSignals(True)
        self.primary_ligand.clear()
        for component in self.components:
            if component.id in selected and component.kind not in POLYMER_TYPES:
                self.primary_ligand.addItem(
                    f"{component.label} | {component.kind}", component.id,
                )
        index = self.primary_ligand.findData(previous) if previous else -1
        self.primary_ligand.setCurrentIndex(
            index if index >= 0 else (0 if self.primary_ligand.count() else -1)
        )
        self.primary_ligand.setEnabled(self.primary_ligand.count() > 0)
        self.primary_ligand.blockSignals(False)

    def _refresh_qm_targets(self) -> None:
        previous = self.qm_target.currentData()
        selected = set(self._selected_ids())
        self.qm_target.blockSignals(True)
        self.qm_target.clear()
        for component in self.components:
            if component.id in selected and component.kind not in POLYMER_TYPES:
                self.qm_target.addItem(f"{component.label} | {component.kind}", component.id)
        if previous:
            index = self.qm_target.findData(previous)
            if index >= 0:
                self.qm_target.setCurrentIndex(index)
        self.qm_target.blockSignals(False)
        if self.qm_target.count() == 0 and self.qm_enabled.isChecked():
            self.qm_enabled.setChecked(False)
        self._qm_enabled_changed(self.qm_enabled.isChecked())

    def _md_protein_chain_count(self) -> int:
        """Return the number of recognized protein chains used for detection."""
        return sum(
            component.kind == "protein"
            for component in self.receptor_components
        )

    def hydrate_analysis_controls(self, config: Mapping[str, Any] | None) -> None:
        """Restore the RMSD reference policy from a loaded project config.

        Loading a project must not leave the visible RMSD control at its
        constructor default, because the next save would then overwrite the
        stored policy with that default. An explicit stored value wins; an
        absent/blank value (legacy project) falls back to the current
        execution default, and an unrecognised value is surfaced as-is so the
        user can see that the config needs attention rather than being
        silently rewritten.
        """
        analysis = config.get("analysis", {}) if isinstance(config, Mapping) else {}
        analysis = analysis if isinstance(analysis, Mapping) else {}
        raw = str(analysis.get("rmsd_reference_mode") or "").strip().lower()
        if not raw:
            raw = "first_analyzed_frame"
        index = self.rmsd_reference_mode.findData(raw)
        if index < 0:
            # Preserve the unknown value visibly instead of silently swapping in
            # a different policy; the user must decide what it should become.
            self.rmsd_reference_mode.addItem(f"未识别：{raw}（请重新选择）", raw)
            index = self.rmsd_reference_mode.count() - 1
        blocked = self.rmsd_reference_mode.blockSignals(True)
        try:
            self.rmsd_reference_mode.setCurrentIndex(index)
        finally:
            self.rmsd_reference_mode.blockSignals(blocked)

    def _md_multimer_analysis_settings(self) -> dict[str, object]:
        """Freeze the MD-page selector and its detection provenance."""
        return {
            "multimer_mode": self.md_multimer_mode.isChecked(),
            "multimer_detection_source": (
                "user" if self._md_multimer_user_override else "structure-auto"
            ),
            "detected_protein_chain_count": self._md_protein_chain_count(),
        }

    def _update_md_multimer_status(self) -> None:
        count = self._md_protein_chain_count()
        enabled = self.md_multimer_mode.isChecked()
        if self._md_multimer_user_override:
            if count == 0:
                detail = "未识别到蛋白链"
            else:
                detail = f"已识别 {count} 条蛋白链"
            if enabled:
                self.md_multimer_status.setText(
                    f"{detail}；已按用户选择启用多聚体流程。"
                )
            else:
                self.md_multimer_status.setText(
                    f"{detail}；用户已关闭多聚体流程。"
                )
            return
        if count >= 2:
            self.md_multimer_status.setText(
                f"已识别 {count} 条蛋白链；已自动启用多聚体流程。"
            )
        elif count == 1:
            self.md_multimer_status.setText("已识别 1 条蛋白链；按单体流程处理。")
        else:
            self.md_multimer_status.setText(
                "未识别到蛋白链；不会自动启用多聚体流程。"
            )

    def _md_multimer_mode_toggled(self, _checked: bool) -> None:
        if self._updating_md_multimer_mode:
            return
        self._md_multimer_user_override = True
        self._update_md_multimer_status()

    def _refresh_md_multimer_detection(self, *, reset_override: bool) -> None:
        """Apply structure detection unless a user choice is still authoritative."""
        if reset_override:
            self._md_multimer_user_override = False
        if not self._md_multimer_user_override:
            self._updating_md_multimer_mode = True
            signals_were_blocked = self.md_multimer_mode.blockSignals(True)
            try:
                self.md_multimer_mode.setChecked(
                    self._md_protein_chain_count() >= 2
                )
            finally:
                self.md_multimer_mode.blockSignals(signals_were_blocked)
                self._updating_md_multimer_mode = False
        self._update_md_multimer_status()

    def _duration_text(self) -> str:
        value = f"{self.duration_value.value():.{self.duration_value.decimals()}f}"
        return f"{value.rstrip('0').rstrip('.')} {self.duration_unit.currentData()}"

    def _simulation_form_settings(self) -> dict[str, Any]:
        timestep = float(self.timestep.currentData() or 2.0)
        production_restraints = self.production_restraints.isChecked()
        return {
            "temperature_K": self.temperature.value(),
            "pressure_bar": self.pressure.value(),
            "timestep_fs": timestep,
            "mass_repartition_factor": 3.0 if timestep > 2.5 and self.hmr.isChecked() else 1.0,
            "minimization_steps": self.em_steps.value(),
            "em_force_tolerance_kj_mol_nm": self.em_force_tolerance.value(),
            "nvt_time_ps": self.nvt_time.value(),
            "npt_time_ps": self.npt_time.value(),
            "production_time_ns": self._duration_text(),
            "trajectory_interval_ps": self.trajectory_interval.value(),
            "energy_interval_ps": self.energy_interval.value(),
            "position_restraints": self.equilibration_restraints.isChecked(),
            "production_position_restraints": production_restraints,
            "allow_production_restraints": production_restraints,
            "production_restraint_reason": self.production_restraint_reason.text().strip(),
            "replicas": self.replicas.value(),
            "random_seed": self.random_seed.value(),
        }

    @staticmethod
    def _form_step_counts(simulation: Mapping[str, Any]) -> dict[str, int]:
        timestep = simulation["timestep_fs"]
        counts = {}
        for key, label, unit in (
            ("production_time_ns", "生产期时长", "ns"),
            ("trajectory_interval_ps", "轨迹输出间隔", "ps"),
            ("energy_interval_ps", "能量/日志间隔", "ps"),
            ("nvt_time_ps", "NVT 时长", "ps"),
            ("npt_time_ps", "NPT 时长", "ps"),
        ):
            try:
                counts[key] = nsteps(simulation[key], timestep, default_unit=unit)
            except ConfigurationError as exc:
                raise ConfigurationError(f"{label}必须是 {timestep:g} fs 的整数倍。") from exc
        return counts

    def _suggested_trajectory_interval_ps(self) -> float:
        timestep = float(self.timestep.currentData() or 2.0)
        production_steps = nsteps(self._duration_text(), timestep, default_unit="ns")
        interval_steps = max(1, min(5000, production_steps // 200))
        return interval_steps * timestep / 1000.0

    def _apply_suggested_trajectory_interval(self) -> None:
        self.trajectory_interval.setValue(self._suggested_trajectory_interval_ps())

    def _update_duration_summary(self, _value=None) -> None:
        simulation = self._simulation_form_settings()
        timestep = simulation["timestep_fs"]
        try:
            suggested_interval = self._suggested_trajectory_interval_ps()
        except ConfigurationError:
            suggested_interval = None
        self.estimate_trajectory_interval.setEnabled(suggested_interval is not None)
        self.estimate_trajectory_interval.setToolTip(
            f"设置为 {suggested_interval:g} ps。该间隔用于模板工作流的动力学各阶段。"
            if suggested_interval is not None else "请先调整生产期时长。"
        )
        try:
            counts = self._form_step_counts(simulation)
        except ConfigurationError as exc:
            self.duration_summary.setText(str(exc))
            return
        steps = counts["production_time_ns"]
        interval_steps = counts["trajectory_interval_ps"]
        frames = steps // interval_steps + 1
        duration_ps = time_to_ps(simulation["production_time_ns"], default_unit="ns")
        replicas = simulation["replicas"]
        total = (
            f"\n{replicas} 个独立重复合计采样 {format_physical_time(duration_ps * replicas)}，约 {frames * replicas:,} 帧。"
            if replicas > 1 else ""
        )
        if interval_steps > steps:
            total += "\n轨迹间隔超过生产时长，可能只有初始帧。可使用建议间隔。"
        self.duration_summary.setText(
            f"每个重复生产 {format_physical_time(duration_ps)} · {timestep:g} fs · {steps:,} 步\n"
            f"XTC 每 {interval_steps:,} 步输出，每个重复约 {frames:,} 帧；"
            f"能量和日志每 {counts['energy_interval_ps']:,} 步输出。\n"
            f"NVT {counts['nvt_time_ps']:,} 步 · NPT {counts['npt_time_ps']:,} 步（初始计划）{total}"
        )

    def _duration_edited(self, _value=None) -> None:
        if not self._applying_duration_preset and self.duration_preset.currentIndex() != 0:
            self.duration_preset.blockSignals(True)
            self.duration_preset.setCurrentIndex(0)
            self.duration_preset.blockSignals(False)
        self._update_duration_summary()

    def _replica_analysis_controls_changed(self, value: int) -> None:
        multiple = int(value) >= 2
        self.combine_replicates.setEnabled(multiple)
        self.generate_combined_replica_trajectory.setEnabled(
            multiple and self.combine_replicates.isChecked()
        )

    def _apply_duration_preset(self, _index: int) -> None:
        preset = self.duration_preset.currentData()
        if preset is None:
            return
        value, unit = preset
        self._applying_duration_preset = True
        try:
            self.duration_value.setValue(float(value))
            unit_index = self.duration_unit.findData(unit)
            if unit_index >= 0:
                self.duration_unit.setCurrentIndex(unit_index)
        finally:
            self._applying_duration_preset = False
        self._update_duration_summary()

    def _choose_input(self) -> None:
        patterns = " ".join(f"*{suffix}" for suffix in StructurePathEdit.suffixes)
        path, _ = QFileDialog.getOpenFileName(
            self, "从这台电脑选择对接复合物", host_dialog_start(self.input.text()),
            f"Structures ({patterns});;All files (*)",
        )
        if path:
            self._select_input(path)

    @Slot(str)
    def _select_input(self, path: str) -> None:
        self.input.setText(path)
        self._scan()

    def _choose_output(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "选择这台电脑上的项目目录", host_dialog_start(self.output.text()),
        )
        if path:
            self.output.setText(str(Path(path).resolve()))

    def _parameterization_base_dir(self) -> Path:
        return Path(self.output.text()).expanduser().resolve() / "parameterization"

    def _scan(self) -> None:
        source = Path(self.input.text()).expanduser()
        if not source.is_file():
            QMessageBox.warning(self, "输入无效", "请选择存在的结构文件。")
            return
        try:
            atoms, self.all_components = identify_components(source.resolve())
            self._structure_atoms = atoms
            self.components = selectable_components(self.all_components)
            heme_centers = inspect_heme_centers(
                source.resolve(), atoms, self.all_components,
            )
            self.heme_panel.set_centers(heme_centers)
            self.heme_panel.set_project_ph(self.ph.value())
        except Exception as exc:
            QMessageBox.critical(self, "组分识别失败", str(exc))
            return
        self.component_charge_results.clear()
        self.ligand_identities.clear()
        for component in self.components:
            charge = estimate_component_charge_automatically(
                source.resolve(), atoms, component, self.ph.value()
            )
            self.component_charge_results[component.id] = charge
            if component.kind not in POLYMER_TYPES:
                try:
                    self.ligand_identities[component.id] = identify_ligand_component(
                        atoms, component,
                    )
                except Exception as exc:
                    LOG.debug("无法为组分 %s 生成可选配体身份指纹：%s", component.id, exc)
        self.receptor_components = automatic_receptor_components(self.components)
        self._refresh_md_multimer_detection(reset_override=True)
        ligand_candidates = ligand_candidate_components(self.components)
        self.ligand_parameter_configs.clear()
        self._loaded_ligand_parameter_id = None
        # Select every recognized small molecule for the initial project state.
        # Cofactors stay visible for an explicit user choice, while water, ions,
        # and buffers remain excluded by ``ligand_candidate_components``.
        initial_ligand_ids = set(default_selected_ligand_ids(self.components))
        self.ligand_component.set_components(
            ligand_candidates, initial_ligand_ids,
        )
        ligand_count = sum(c.kind == "small-molecule ligand" for c in self.all_components)
        self._component_selection_changed()
        self._update_box_recommendation()
        self.log.appendPlainText(
            f"识别完成：{len(self.receptor_components)} 个受体组分已自动保留；"
            f"{len(ligand_candidates)} 个非聚合物可供勾选，其中小分子配体 {ligand_count} 个。"
        )
        if heme_centers:
            self.log.appendPlainText(
                f"检测到 {len(heme_centers)} 个血红素/铁卟啉中心；"
                "请在高级参数的专用流程中确认氧化态、自旋态、轴向配体和参数路线。"
            )
        self._last_successful_scan_input = source.resolve()

    def _selected(self) -> list[Component]:
        lookup = {component.id: component for component in self.components}
        return [lookup[identifier] for identifier in self._selected_ids() if identifier in lookup]

    def _check_heme_route_capabilities(self) -> None:
        """Show native and previously verified WSL tools without launching a probe."""
        family = PROTEIN_FORCEFIELD_FAMILIES.get(self.forcefield.currentText().lower())
        heme_config = self.heme_panel.configuration(family, self.ph.value())
        config = {"heme": heme_config}
        environment: dict = {
            "optional_tools": {
                name: shutil.which(name)
                for name in ("MCPB.py", "tleap", "parmed", "g16", "g09")
            },
            "gromacs_capabilities": {"qmmm_cp2k": None},
        }
        environment_path = Path(self.output.text()).expanduser() / "config" / "environment.yaml"
        if environment_path.is_file():
            try:
                saved = load_yaml(environment_path)
                if isinstance(saved, dict):
                    environment = saved
            except (OSError, ValueError):
                pass
        if "wsl" not in environment and os.name == "nt":
            cached = self._verified_wsl_environment(load_yaml(default_config_path()))
            if cached is not None:
                optional = environment.setdefault("optional_tools", {})
                if isinstance(optional, dict):
                    for name in ("MCPB.py", "tleap", "parmed"):
                        if cached.tools.get(name) and not optional.get(name):
                            optional[name] = f"wsl:{cached.tools[name]}"
        rows = heme_route_capabilities(config, environment)
        for center_id in heme_config.get("centers", {}):
            self.heme_panel.set_route_capabilities(str(center_id), rows)
        self.log.appendPlainText(
            "血红素路线环境已刷新；CP2K 状态未知时将在隔离目录执行短冒烟测试。"
        )

    def _back_to_parameters(self) -> None:
        if self.has_active_workflow():
            self._show_workflow_wait('仍有项目进程，确认全部退出后才能修改参数。')
            return
        if self.process and self.process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "当前任务运行时不能返回修改参数。")
            return
        self.workflow_tabs.setCurrentIndex(0)
        self._queue_md_start_refresh()

    def _workflow_tab_changed(self, index: int) -> None:
        if self._restart_id or self._restart_thread:
            return
        if index != 0 or self.active_config is None:
            return
        if self.has_active_workflow():
            self._show_workflow_wait('仍有项目进程，暂不能保存修改后的参数。')
            return
        if self.process and self.process.state() != QProcess.NotRunning:
            return
        self._queue_md_start_refresh()

    def _write_project(self, *, topology_only: bool = False) -> tuple[Path, dict] | None:
        if not self.can_edit_project():
            self._show_workflow_wait('仍有项目进程，未写入或覆盖配置。')
            return None
        if self._restart_id or self._restart_thread:
            QMessageBox.information(self, "正在重新设置", "请使用生成重启预览，或取消重新设置。")
            return None
        source = Path(self.input.text()).expanduser()
        if not source.is_file():
            QMessageBox.warning(self, "输入无效", "请选择存在的结构文件。")
            return None
        source = source.resolve()
        if self._last_successful_scan_input != source or not self.components:
            self._scan()
        if self._last_successful_scan_input != source or not self.components:
            return None
        selected_ids = self._selected_ids()
        protein_ids = self._protein_ids()
        ligand_ids = self._ligand_ids()
        primary_ligand = self.primary_ligand.currentData() if ligand_ids else None
        if len(set(selected_ids)) != len(selected_ids):
            QMessageBox.warning(
                self, "组分无效",
                "自动识别的受体和已选 Ligand 中存在重复组分，请重新识别输入文件。",
            )
            return None
        if not protein_ids and not topology_only:
            QMessageBox.warning(
                self, "完整 MD 需要受体",
                "输入中没有识别到蛋白或核酸受体。可勾选 Ligand 后点击“导出所选组分并生成拓扑”；"
                "完整溶剂化 MD 必须使用含受体的复合物文件。",
            )
            return None
        if not protein_ids and not ligand_ids:
            QMessageBox.warning(
                self, "尚未选择 Ligand",
                "无受体输入至少要勾选一个 Ligand，才能生成配体拓扑。",
            )
            return None
        if ligand_ids and primary_ligand not in ligand_ids:
            QMessageBox.warning(self, "主配体无效", "请从已勾选的 Ligand 中选择最终主配体。")
            return None
        selected_lookup = {component.id: component for component in self.components}
        candidate_ligands = [
            selected_lookup[identifier]
            for identifier in ligand_ids
            if identifier in selected_lookup
            and selected_lookup[identifier].kind == "small-molecule ligand"
        ]
        allow_multiple_ligands = len(candidate_ligands) > 1
        output = Path(self.output.text()).expanduser().resolve()
        parameterization_output = self._parameterization_base_dir()
        if output.exists() and not output.is_dir():
            QMessageBox.warning(self, "输出无效", "项目输出路径已经是一个文件。")
            return None
        if parameterization_output.exists() and not parameterization_output.is_dir():
            QMessageBox.warning(self, "参数化目录无效", "参数化输出路径已经是一个文件。")
            return None
        if project_output_has_blocking_content(output, self.project_root):
            QMessageBox.warning(
                self, "目录非空",
                "为保护已有结果，请选择空目录。若要继续已有任务，请在本次创建后直接再次点击“开始完整模拟”。",
            )
            return None
        try:
            workflow_mode = str(self.workflow_mode.currentData() or "template")
            config = apply_workflow_template(
                load_yaml(default_config_path()),
                self._selected_workflow_template_id(),
                mode=workflow_mode,
            )
            simulation_settings = self._simulation_form_settings()
            duration = simulation_settings["production_time_ns"]
            simulation_steps = self._form_step_counts(simulation_settings)["production_time_ns"]
            selected = self._selected()
            non_polymers = [component for component in selected if component.kind not in POLYMER_TYPES]
            has_ligand_role = bool(ligand_ids)
            forcefield = self.forcefield.currentText()
            solution_state = self._solution_ui_state()
            solution_category = str(solution_state["category"])
            solvent_itp = self._resolved_user_path(self.solvent_itp.text())
            solvent_gro = self._resolved_user_path(self.solvent_gro.text())
            solvent_prm = self._resolved_user_path(self.solvent_prm.text())
            solution_parameterization = str(self.solution_parameterization.currentData() or "import")
            solution_smiles = self.solution_smiles.text().strip()
            solution_component = str(solution_state["component"])
            solution_amount = float(solution_state["amount"])
            molecular_solution = bool(solution_state["molecular"])
            system_family = PROTEIN_FORCEFIELD_FAMILIES.get(forcefield.lower())
            selected_hemes = [
                component for component in non_polymers
                if set(component.residue_names) & HEME_RESIDUES
            ]
            if selected_hemes:
                raise ValueError(
                    "HEM/HEME/HEC 不能放入普通 Ligand/ACPYPE 路线。请取消其 Ligand 勾选，"
                    "并在高级参数的‘血红素 / 铁卟啉专用流程’中配置。"
                )
            config["heme"] = self.heme_panel.configuration(
                system_family, self.ph.value(),
            )
            embedded_hemes = embedded_heme_components(self.all_components, config)
            self._store_current_ligand_parameters()
            resolved_ligand_configs: dict[str, dict[str, object]] = {}
            for component in non_polymers:
                item = dict(self.ligand_parameter_configs.get(
                    component.id, self._default_ligand_parameter_config(),
                ))
                method = str(item.get("parameterization") or "import")
                family = item.get("forcefield_family")
                itp = self._resolved_user_path(str(item.get("itp") or ""))
                gro = self._resolved_user_path(str(item.get("gro") or ""))
                prm = self._resolved_user_path(str(item.get("prm") or ""))
                if method == "acpype" and forcefield not in {"amber99sb-ildn", "amber14sb"}:
                    raise ValueError(f"{component.label}：ACPYPE/GAFF2 只能搭配 AMBER 蛋白力场。")
                if method == "import":
                    if itp is None or not itp.is_file():
                        raise ValueError(f"{component.label}：导入参数时必须选择其专用 ITP 文件。")
                    if not family or family != system_family:
                        raise ValueError(
                            f"{component.label}：参数家族 {family or '未选择'} 与系统家族 "
                            f"{system_family} 不一致。"
                        )
                resolved_ligand_configs[component.id] = {
                    "parameterization": method,
                    "forcefield_family": str(family) if family else "amber",
                    "itp": str(itp) if itp else None,
                    "gro": str(gro) if gro else None,
                    "prm": str(prm) if prm else None,
                    "parameter_folder": str(item.get("parameter_folder") or "") or None,
                    "net_charge_override": item.get("net_charge_override"),
                    "ligand_state_mode": str(
                        item.get("ligand_state_mode")
                        or ("manual" if item.get("net_charge_override") is not None else "auto")
                    ),
                    "database_identity": item.get("database_identity"),
                    "database_search_status": item.get("database_search_status"),
                    "identification_report": item.get("identification_report"),
                }
            # ACPYPE needs a formal integer charge, not a silently rounded sum
            # of Open Babel/Gasteiger partial charges.  Confirm and persist it
            # separately for every selected ligand before writing the project.
            for component in non_polymers:
                ligand_config = resolved_ligand_configs[component.id]
                finalized = self._finalize_ligand_state_request(
                    component.id,
                    component.label,
                    parameterization=str(ligand_config.get("parameterization")),
                    mode=str(ligand_config.get("ligand_state_mode") or "auto"),
                    override=ligand_config.get("net_charge_override"),
                )
                if finalized is None:
                    return None
                ligand_config["ligand_state_mode"] = finalized[0]
                ligand_config["net_charge_override"] = finalized[1]
                if ligand_config["parameterization"] != "acpype":
                    continue
            if not topology_only and (
                solution_category == "organic-solvent" or molecular_solution
            ) and solution_amount > 0:
                parameter_preflight = self._solution_parameter_preflight()
                if not parameter_preflight["can_proceed"]:
                    raise ValueError(
                        f"{parameter_preflight['status']} / {parameter_preflight['error_code']}: "
                        + parameter_preflight["message"])
                if solution_parameterization == "acpype":
                    if system_family != "amber":
                        raise ValueError("自动 ACPYPE/GAFF2 溶液参数化只能搭配 AMBER 蛋白力场。")
                    if not solution_smiles:
                        raise ValueError("自动参数化需要溶液分子的 SMILES；预设会自动填充，自定义请手动填写。")
                    if solution_category == "organic-solvent" and (
                        self.solution_molar_mass.value() < 1
                        or self.solution_density.value() < 0.1
                    ):
                        raise ValueError("自动参数化有机共溶剂仍需真实摩尔质量和密度，用于分子数估算。")
                else:
                    if solvent_itp is None or not solvent_itp.is_file():
                        raise ValueError(parameter_preflight["message"])
                    if solvent_gro is None or not solvent_gro.is_file():
                        raise ValueError(parameter_preflight["message"])
                    if not self.solvent_forcefield_family.currentData():
                        raise ValueError("请根据参数文件来源人工确认溶液组分属于 AMBER、CHARMM、OPLS 或 GROMOS 家族。")
                    if self.solvent_forcefield_family.currentData() != system_family:
                        raise ValueError(
                            "溶液组分参数家族与系统力场家族不一致；请更换同家族参数或系统力场。"
                        )
                    if solution_category == "organic-solvent" and (
                        self.solution_molar_mass.value() < 1
                        or self.solution_density.value() < 0.1
                    ):
                        raise ValueError("自定义有机共溶剂必须填写真实摩尔质量和密度，不能沿用其他溶剂的数值。")
            if not topology_only and molecular_solution:
                molecular_charge = self.solution_molecular_charge.value()
                counterion_charge = self.solution_counterion_charge.value()
                counterion = self.solution_counterion.currentText().strip().upper()
                supported_counterions = {
                    "NA": 1, "K": 1, "LI": 1, "CS": 1,
                    "CL": -1, "BR": -1, "I": -1,
                    "MG": 2, "CA": 2, "ZN": 2,
                }
                if molecular_charge == 0:
                    raise ValueError("分子离子形式电荷不能为 0。")
                if counterion_charge == 0 or molecular_charge * counterion_charge >= 0:
                    raise ValueError("反离子必须具有方向相反的非零整数电荷。")
                if abs(molecular_charge) % abs(counterion_charge):
                    raise ValueError("分子离子与反离子电荷不能形成整数化学计量。")
                if supported_counterions.get(counterion) != counterion_charge:
                    raise ValueError(
                        f"反离子 {counterion or '未填写'} 与形式电荷 {counterion_charge:+d} 不匹配，"
                        "或尚未列入安全支持表。"
                    )

            atoms, refreshed_components = identify_components(source.resolve())
            refreshed_by_id = {component.id: component for component in refreshed_components}
            charge_results: dict[str, ChargeResult] = {}
            for component in selected:
                refreshed = refreshed_by_id.get(component.id)
                if refreshed is None:
                    raise ValueError(f"重新识别输入时找不到组分 {component.id}，请重新点击识别。")
                if refreshed.kind not in POLYMER_TYPES:
                    self.ligand_identities[component.id] = identify_ligand_component(
                        atoms, refreshed,
                    )
                charge_results[component.id] = estimate_component_charge_automatically(
                    source.resolve(), atoms, refreshed, self.ph.value()
                )
            for component in non_polymers:
                ligand_config = resolved_ligand_configs[component.id]
                if ligand_config["parameterization"] == "import":
                    charge_results[component.id] = charge_from_itp(
                        Path(str(ligand_config["itp"]))
                    )
                elif ligand_config.get("net_charge_override") is not None:
                    charge = int(ligand_config["net_charge_override"])
                    charge_results[component.id] = ChargeResult(
                        float(charge), "confirmed", "user-net-charge-override",
                        "User-confirmed formal net charge for ACPYPE/Antechamber.",
                    )
            self._show_charge_results(charge_results)

            def configured_charge(component: Component) -> int | None:
                value = charge_results[component.id].net_charge
                return int(round(value)) if value is not None else None

            (output / "input").mkdir(parents=True, exist_ok=True)
            (output / "config").mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, output / "input" / source.name)
            config["project"].update({
                "name": output.name,
                "input_structure": f"../input/{source.name}",
                "output_directory": "..",
            })
            config["components"] = {
                "selected": selected_ids,
                "proteins": protein_ids,
                "ligands": ligand_ids,
                "protein": protein_ids[0] if protein_ids else None,
                "ligand": ligand_ids[0] if ligand_ids else None,
                "primary_ligand": primary_ligand,
                "allow_multiple_ligands": allow_multiple_ligands,
                "mode": "ligand-topology" if not protein_ids else (
                    "multi-component" if len(selected_ids) > 2 else (
                        "protein-ligand" if ligand_ids else "protein-only"
                    )
                ),
                "component_1": selected_ids[0],
                "component_2": selected_ids[1] if len(selected_ids) > 1 else None,
                "charge_estimates": {
                    identifier: result.as_dict() for identifier, result in charge_results.items()
                },
                "ligand_identities": {
                    identifier: self.ligand_identities[identifier].as_dict()
                    for identifier in ligand_ids if identifier in self.ligand_identities
                },
            }
            config["environment"]["system_type"] = str(
                self.system_type.currentData() or self._inferred_system_type(ligand_ids)
            )
            config["environment"]["ph"] = self.ph.value()
            config["environment"]["buffer"] = {
                "name": self.buffer_name.currentData(),
                "concentration_mM": self.buffer_amount.value(),
                "explicit": self.buffer_explicit.isChecked(),
                "rationale": (
                    "Explicit fixed-protonation K2HPO4/KH2PO4 buffer requested"
                    if self.buffer_explicit.isChecked()
                    and self.buffer_name.currentData() == "phosphate"
                    else "Explicit fixed-protonation multi-form buffer requested"
                    if self.buffer_explicit.isChecked()
                    else "Recorded experimental buffer; represented by fixed protonation, water and bulk salt"
                ),
            }
            if (
                self.buffer_explicit.isChecked()
                and self.buffer_name.currentData() == "phosphate"
            ):
                config["environment"]["buffer"].update(
                    self.phosphate_buffer_panel.configuration(system_family)
                )
            elif self.buffer_explicit.isChecked() and self.buffer_name.currentData() != "none":
                config["environment"]["buffer"]["explicit_model"] = (
                    self.explicit_buffer_panel.configuration(system_family)
                )
            config["environment"]["salt"] = {
                "enabled": bool(solution_state["bulk_enabled"]),
                "component": solution_state["bulk_component"],
                "amount_mM": solution_state["bulk_amount_mM"],
                "neutralize": solution_state["neutralize"],
            }
            config["environment"]["special_components"] = {
                "structural_water": self.structural_water.currentData(),
                "structural_water_cutoff_nm": 0.5,
                "retain_metals": False,
                "retain_cofactors": self.retain_cofactors.isChecked() or bool(embedded_hemes),
                "metal_model": (
                    "heme-state-reviewed"
                    if config.get("heme", {}).get("enabled")
                    else "manual-review-required"
                ),
            }
            config["environment"]["solution"] = {
                "category": solution_category,
                "component": solution_component,
                "amount": solution_amount,
                "unit": solution_state["unit"],
                "incorporation": solution_state["incorporation"],
                "parameterization": (
                    solution_parameterization
                    if solution_category == "organic-solvent" or molecular_solution else "import"
                ),
                "smiles": (
                    solution_smiles
                    if (solution_category == "organic-solvent" or molecular_solution)
                    and solution_parameterization == "acpype" else None
                ),
                "itp": str(solvent_itp) if solvent_itp and solution_parameterization != "acpype" else None,
                "gro": str(solvent_gro) if solvent_gro and solution_parameterization != "acpype" else None,
                "prm": str(solvent_prm) if solvent_prm and solution_parameterization != "acpype" else None,
                "molar_mass_g_mol": (
                    self.solution_molar_mass.value() if solution_category == "organic-solvent" else None
                ),
                "density_g_ml": (
                    self.solution_density.value() if solution_category == "organic-solvent" else None
                ),
                "forcefield_family": (
                    system_family
                    if (solution_category == "organic-solvent" or molecular_solution)
                    and solution_parameterization == "acpype"
                    else self.solvent_forcefield_family.currentData()
                    if solution_category == "organic-solvent" or molecular_solution else None
                ),
                "molecular_ion_charge": (
                    self.solution_molecular_charge.value() if molecular_solution else None
                ),
                "counterion": (
                    self.solution_counterion.currentText().strip().upper()
                    if molecular_solution else None
                ),
                "counterion_charge": (
                    self.solution_counterion_charge.value() if molecular_solution else None
                ),
            }
            # environment.ions without schema_version is a pre-0.5.1 legacy
            # mirror. New GUI projects keep one neutralization control and do
            # not serialize that third duplicate block. load_config() still
            # understands old files that contain it.
            legacy_ions = config["environment"].get("ions")
            if isinstance(legacy_ions, dict) and "schema_version" not in legacy_ions:
                config["environment"].pop("ions", None)
            config["forcefield"].update({
                "protein": forcefield, "water": self.water.currentText(),
                "ligand": (
                    f"user-{system_family}"
                    if any(
                        item["parameterization"] == "import"
                        for item in resolved_ligand_configs.values()
                    )
                    else "gaff2" if non_polymers else f"user-{system_family}"
                ),
            })
            from workflow.box_selection import compare_box_candidates

            box_plan = compare_box_candidates(
                self._structure_atoms,
                self.all_components,
                [*selected_ids, *(component.id for component in embedded_hemes)],
                distance_nm=self.box_distance.value(),
                system_type=config["environment"]["system_type"],
            )
            requested_box = str(self.box_type.currentData() or "auto")
            config["box"].update({
                "selection_mode": "auto" if requested_box == "auto" else "manual",
                "type": box_plan["recommended_type"] if requested_box == "auto" else requested_box,
                "distance_nm": self.box_distance.value(),
                "allow_cutoff_override": False,
                "cutoff_override_reason": "",
                "recommendation_reason": box_plan["recommendation_reason"],
            })
            config["ligands"] = {}
            for component in non_polymers:
                ligand_config = {
                    **resolved_ligand_configs[component.id],
                    "net_charge": configured_charge(component),
                    "charge_source": charge_results[component.id].source,
                }
                config["ligands"][component.id] = ligand_config
            if non_polymers:
                config["ligand"].update(config["ligands"][non_polymers[0].id])
            else:
                config["ligand"].update({
                    "parameterization": "import", "forcefield_family": None,
                    "net_charge": None, "itp": None, "gro": None, "prm": None,
                })
            qm_target = self.qm_target.currentData() if self.qm_enabled.isChecked() else None
            if self.qm_enabled.isChecked() and not qm_target:
                raise ValueError("启用 QM 后必须从已勾选的小分子中指定一个底物。")
            config["qm"].update({
                "enabled": self.qm_enabled.isChecked(),
                "engine": "xtb",
                "task": "single-point",
                "target_component": qm_target,
                "method": self.qm_method.currentData(),
                "charge": None,
                "unpaired_electrons": self.qm_unpaired.value(),
                "solvent": self.qm_solvent.currentData(),
            })
            if self.qm_enabled.isChecked() and self.qm_engine.currentData() == "gaussian":
                config["qm"].update(
                    engine="gaussian", task="optimize", mode=self.qm_gaussian_mode.currentData(),
                    executable=self.qm_gaussian_executable.text().strip(),
                    multiplicity=self.qm_gaussian_multiplicity.value(),
                    gaussian=self.qm_gaussian.values(),
                )
            config["simulation"].update(simulation_settings)
            config["equilibration"] = {
                "require_stable_before_production": self.require_stable_npt.isChecked(),
            }
            # Analyse the production trajectory from 0 ns unless the post-NPT
            # stability diagnostic proposes (and the user later confirms) a
            # different production-only window.  A fixed 20 ns discard silently
            # removes valid sampling from short and ensemble protocols.
            config["analysis"]["start_time_ns"] = None
            config["analysis"].update({
                **self._md_multimer_analysis_settings(),
                "rmsd_reference_mode": (
                    self.rmsd_reference_mode.currentData() or "first_analyzed_frame"
                ),
                "combine_replicates": (
                    self.combine_replicates.isChecked()
                    and self.replicas.value() >= 2
                ),
                "generate_combined_replica_trajectory": (
                    self.generate_combined_replica_trajectory.isChecked()
                    and self.combine_replicates.isChecked()
                    and self.replicas.value() >= 2
                ),
                "replica_weighting": "equal",
            })
            config["free_energy"].update({
                "enabled": self.mmgbsa.isChecked() and has_ligand_role,
                "executable": self.mmpbsa_executable.text().strip() or None,
                "start_time_ns": None,
            })
            cpu_mode = str(self.cpu_limit_mode.currentData() or "percent")
            cpu_value = self.cpu_limit_value.value()
            cpu_threads = cpu_threads_from_request(
                cpu_mode, cpu_value, logical_cpus=self._logical_cpus,
            )
            cpu_percent = cpu_percent_from_threads(
                cpu_threads, logical_cpus=self._logical_cpus,
            )
            memory_mode = str(self.memory_limit_mode.currentData() or "percent")
            memory_value = self.memory_limit_value.value()
            memory_gib = memory_limit_gib_from_request(
                memory_mode, memory_value, total_gib=self._total_memory_gib,
            )
            memory_percent = (
                float(memory_value) if memory_mode == "percent" else
                float(memory_gib * 100.0 / self._total_memory_gib)
                if memory_gib is not None and self._total_memory_gib else None
            )
            gpu_target = self.gpu_target_percent.value() if self.gpu.isChecked() else 0
            gpu_policy = gpu_offload_policy(gpu_target)
            config["hardware"].update({
                "use_gpu": self.gpu.isChecked(),
                "gpu_priority": gpu_policy == "gpu-priority",
                "gpu_id": self.gpu_device.value() if self.gpu.isChecked() else None,
                "gpu_target_percent": gpu_target,
                "gpu_offload_policy": gpu_policy,
                "cpu_limit_mode": cpu_mode,
                "cpu_limit_value": cpu_value,
                "cpu_target_percent": cpu_percent,
                "openmp_threads": cpu_threads,
                "memory_limit_mode": memory_mode,
                "memory_limit_value": memory_value,
                "memory_limit_percent": memory_percent,
                "memory_limit_gib": memory_gib,
                "auto_benchmark": self.auto_benchmark.isChecked(),
                "benchmark_steps": self.benchmark_steps.value(),
                "benchmark_timeout_seconds": 60,
                "benchmark_goal": str(self.benchmark_goal.currentData() or "single"),
                "max_parallel_replicas": self.max_parallel_replicas.value(),
                "production_parallel_jobs": 1,
                "benchmark_cuda_graphs": (
                    self.benchmark_cuda_graphs.isChecked() and self.gpu.isChecked()
                ),
                "cuda_graphs": (
                    self.production_cuda_graphs.isChecked() and self.gpu.isChecked()
                ),
                "gpu_task_assignment": None,
            })
            # Reuse the user's existing CPU limit for the automatic analysis
            # after production MD.  This changes only post-processing; mdrun
            # continues to use the hardware settings above.
            config["analysis"]["cpu_threads"] = cpu_threads
            config["workflow"]["mode"] = workflow_mode
            if workflow_mode == "expert":
                definition = self._expert_workflow_definition
                if definition is None and self.workflow_graph.current_definition is not None:
                    definition = self.workflow_graph.current_definition.to_dict()
                if definition is None:
                    raise ValueError("专家模式尚未生成有效状态机；请打开专家状态机页并检查节点。")
                # Re-parse before persisting so cyclic or unknown dependencies
                # cannot be hidden in a project file.
                config["workflow"]["expert_definition"] = (
                    compile_workflow_definition({
                        **config,
                        "workflow": {
                            **config["workflow"],
                            "mode": "expert",
                            "expert_definition": definition,
                        },
                    }).to_dict()
                )
            config_path = output / "config" / "project.yaml"
            save_yaml(config, config_path)
        except Exception as exc:
            QMessageBox.critical(self, "项目配置失败", str(exc))
            return None

        self.project_root = output
        self.config_path = config_path
        self.active_config = config
        self.linux_export_button.setEnabled(True)
        self.workflow_graph.load_project(config, output)
        self.open_output_button.setEnabled(True)
        self.log.appendPlainText(
            f"配置已生成：{config_path}\n"
            f"Protein/Receptor ← {', '.join(protein_ids)}；"
            f"Ligand/其他组分 ← {', '.join(ligand_ids) if ligand_ids else '未选择'}；"
            f"自动电荷预估：{', '.join(f'{key}={self._charge_text(value)}' for key, value in charge_results.items())}；"
            f"QM 底物：{qm_target or '未启用'}；"
            f"资源：CPU {cpu_threads}/{self._logical_cpus} 线程（约 {cpu_percent:.0f}%），"
            f"内存软上限 {f'{memory_gib:.1f} GiB' if memory_gib is not None else '待检测'}；"
            f"GPU {gpu_policy_label(gpu_target) if self.gpu.isChecked() else '未启用'}；"
            f"性能测速：{'启用' if self.auto_benchmark.isChecked() else '关闭'}"
            f"（{self.benchmark_steps.value():,} 步/组；"
            f"{'总吞吐优先' if self.benchmark_goal.currentData() == 'throughput' else '单轨迹优先'}；"
            f"最多 {self.max_parallel_replicas.value()} 个并发）；"
            f"正式/续跑 CUDA Graphs："
            f"{'已请求（运行时安全门槛复核）' if self.production_cuda_graphs.isChecked() and self.gpu.isChecked() else '关闭'}；"
            f"生产期：{duration}（{simulation_steps:,} 步）；"
            "分析默认使用完整生产轨迹（0 ns 起），并由稳定性诊断给出可选起点。"
        )
        return config_path, config

    def _md_configuration_controls(self):
        for widget in self._parameter_content.findChildren(QWidget):
            if isinstance(widget, QComboBox):
                yield widget, widget.currentTextChanged
            elif isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                yield widget, widget.valueChanged
            elif isinstance(widget, QCheckBox):
                yield widget, widget.toggled
            elif isinstance(widget, QLineEdit) and not isinstance(
                widget.parent(), (QComboBox, QDoubleSpinBox, QSpinBox)
            ):
                yield widget, widget.textChanged

    def _md_draft_identity(self):
        values = []
        for widget, _ in self._md_configuration_controls():
            if isinstance(widget, QComboBox):
                values.append((widget.currentText(), widget.currentData()))
            elif isinstance(widget, (QDoubleSpinBox, QSpinBox)):
                values.append(widget.value())
            elif isinstance(widget, QCheckBox):
                values.append(widget.isChecked())
            else:
                values.append(widget.text())
        graph = self._expert_workflow_definition if self.workflow_mode.currentData() == "expert" else None
        return (
            tuple(values), file_stamp(self.input.text()), tuple(self._selected_ids()),
            json.dumps(self.ligand_parameter_configs, sort_keys=True, default=str),
            json.dumps(graph, sort_keys=True, default=str),
        )

    def _md_preflight_identity(self, config, path):
        from workflow.environment import find_gromacs
        from workflow.pipeline import _validation_input_paths

        preferred = config.get("hardware", {}).get("gmx_executable")
        gmx = find_gromacs(str(preferred)) if preferred else find_gromacs()
        required = project_environment_requirements(config)
        install = RUNTIME_PREFIX / "install"
        project_tools = None
        if required.needs_ligand_toolchain:
            use_wsl, _, tools = self._project_ligand_environment(config, required)
            project_tools = (
                file_stamp(install / "wsl-ligand-environment.json") if use_wsl else None,
                tuple((name, executable_stamp(path or "")) for name, path in tools.items()),
            )
        return (
            self._md_draft_identity(), file_stamp(path), executable_stamp(gmx or ""),
            file_stamp(install / "installation.json"), project_tools,
            tuple(file_stamp(Path(path).parent / value) for value in _validation_input_paths(config)),
            tuple((key, os.environ.get(key)) for key in ("GMXLIB", "GMXDATA", "CONDA_PREFIX", "WSL_DISTRO_NAME")),
        )

    def _md_start_readiness(self):
        evidence = self._md_preflight_ticket
        current = None
        if evidence is not None and self.active_config is not None and self.config_path:
            try:
                current = self._md_preflight_identity(self.active_config, self.config_path)
            except (OSError, ValueError, KeyError, TypeError, WorkflowError):
                pass
        return TaskReadiness.evaluate(
            (not self.has_active_workflow() and not self.has_active_runtime_task() and not self._restart_id,
             "请等待当前项目任务或安装结束。"),
            (self._protein_ids() and file_stamp(self.input.text()), "请选择包含受体的结构并确认组分。"),
            (usable_output_parent(self.output.text()), "请选择可写的项目输出目录。"),
            (evidence is not None and evidence == current and current[1] and current[2],
             "请对当前结构、参数和运行环境执行“保存配置并预检”。"),
        )

    def _queue_md_start_refresh(self, *_):
        if not hasattr(self, "md_run_readiness") or getattr(self, "_md_refresh_queued", False):
            return
        self._md_refresh_queued = True
        QTimer.singleShot(0, self._apply_queued_md_refresh)

    def _apply_queued_md_refresh(self):
        self._md_refresh_queued = False
        self._refresh_md_start()

    def _refresh_md_start(self):
        readiness = self._md_start_readiness()
        self.start_button.setEnabled(readiness.allowed)
        note = readiness.describe("当前配置及运行环境已通过预检。")
        self.start_button.setToolTip(note)
        self.md_readiness.setText(note)
        self.md_run_readiness.setText(note)

    @Slot()
    def _preflight_clicked(self) -> None:
        self._guarded_create_and_launch(False)

    @Slot()
    def _export_linux_hpc(self) -> None:
        """Open the additive Linux/HPC handoff exporter for the saved project."""
        if self.config_path is None or not Path(self.config_path).is_file():
            QMessageBox.warning(
                self,
                "尚未保存项目",
                "请先保存并预检项目配置，再导出 Linux/HPC 任务。导出不会修改 project.yaml。",
            )
            return
        try:
            dialog = LinuxExportDialog(Path(self.config_path), self)
            if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result_payload:
                result = dialog.result_payload
                self.log.appendPlainText(
                    "Linux/HPC 任务已生成："
                    f"{result.get('archive_path')}；输入 {len(result.get('files_collected', []))} 个；"
                    f"科学投影摘要 {result.get('scientific_projection_digest')}；"
                    "目标环境尚未在本机验证。"
                )
        except Exception as exc:  # noqa: BLE001 - GUI safety boundary
            LOG.exception("Linux/HPC bundle export failed")
            QMessageBox.critical(self, "导出 Linux/HPC 任务失败", str(exc))

    @Slot()
    def _full_run_clicked(self) -> None:
        self._guarded_create_and_launch(True)

    def _guarded_create_and_launch(self, full_run: bool) -> None:
        """Keep exceptions raised by Qt signal callbacks visible to the user."""
        try:
            self._create_and_launch(full_run)
        except Exception as exc:  # noqa: BLE001 - top-level GUI safety boundary
            LOG.exception("项目保存或子进程启动失败")
            detail = f"{type(exc).__name__}: {exc}"
            self.stage_label.setText("项目保存或预检启动失败；请查看下方日志。")
            self.log.appendPlainText(f"\n项目保存/启动异常：{detail}")
            self._append_preflight_gui_log("callback_exception", detail)
            self._restore_project_actions()
            QMessageBox.critical(
                self, "无法启动预检",
                "配置或预检启动发生异常，按钮已恢复。\n\n" + detail,
            )

    def _restore_project_actions(self) -> None:
        """Leave the project page usable after cancellation or startup failure."""
        if self.has_active_workflow():
            self._show_workflow_wait('仍有项目进程，等待退出后恢复操作。')
            return
        self.preflight_button.setEnabled(True)
        self.back_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.restart_button.setEnabled(bool(self.project_root and self.config_path and not self._restart_id))
        self._update_parameterization_action_state()
        self._queue_md_start_refresh()

    def _append_preflight_gui_log(self, event: str, detail: str) -> None:
        """Persist GUI-side transitions that happen before workflow logging starts."""
        if self.project_root is None:
            return
        path = self.project_root / "logs" / "preflight_gui.log"
        payload = {
            "time": datetime.now().astimezone().isoformat(),
            "event": str(event),
            "detail": str(detail),
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError as exc:
            LOG.warning("无法写入项目预检 GUI 日志 %s：%s", path, exc)

    def _launch_saved_preflight(self, config_path: Path) -> None:
        if self._pending_preflight_draft is not None and self._pending_preflight_draft != (
            self._md_draft_identity(), file_stamp(config_path),
        ):
            self.stage_label.setText("保存后参数或输入已变化，请重新保存配置并预检。")
            self._restore_project_actions()
            return
        self.stage_label.setText("正在启动结构、GROMACS 与项目工具预检…")
        self.log.appendPlainText("\n开始项目预检，检查结构、GROMACS 与项目所需工具…")
        self._append_preflight_gui_log("validate_start", str(config_path))
        self._start_workflow_process(
            [str(ROOT / "md_workflow.py"), "validate", "--config", str(config_path), "--force-recheck"],
            "validate",
            "正在执行环境和结构预检…",
            "正在启动预检子进程…",
        )

    @staticmethod
    def _project_has_active_heme_route(config: dict) -> bool:
        centers = config.get("heme", {}).get("centers", {})
        return bool(
            isinstance(centers, dict)
            and any(
                isinstance(center, dict)
                and center.get("route") in {"forcefield-template", "mcpb", "qmmm"}
                for center in centers.values()
            )
        )

    def _launch_heme_preparation(self, config_path: Path) -> None:
        self.stage_label.setText("正在准备血红素/铁卟啉路线；可安全暂停并继续…")
        self.log.appendPlainText(
            "\n开始血红素路线预处理：模板匹配、MCPB.py 或 QM/MM 基础拓扑检查。"
        )
        self._append_preflight_gui_log("heme_prepare_start", str(config_path))
        self._start_workflow_process(
            [str(ROOT / "md_workflow.py"), "heme", "--config", str(config_path)],
            "heme-prepare",
            "正在执行血红素参数化路线…",
            "正在启动血红素路线子进程…",
        )

    def _launch_heme_or_preflight(self, config_path: Path, config: dict) -> None:
        if self._pending_preflight_draft is not None and self._pending_preflight_draft != (
            self._md_draft_identity(), file_stamp(config_path),
        ):
            self.stage_label.setText("环境处理结束。当前配置已修改，请重新保存配置并预检。")
            self._restore_project_actions()
            return
        if self._project_has_active_heme_route(config):
            self._launch_heme_preparation(config_path)
        else:
            self._launch_saved_preflight(config_path)

    @staticmethod
    def _project_ligand_environment(config, requirements):
        from workflow.environment import find_optional_tools
        from workflow.ligand import ACPYPE_REQUIRED_COMMANDS

        groups = {}
        if requirements.needs_acpype_toolchain:
            groups["ACPYPE_GAFF2"] = ACPYPE_REQUIRED_COMMANDS
        if requirements.needs_mcpb_toolchain:
            groups["MCPB"] = MCPB_REQUIRED_COMMANDS
        tools = find_optional_tools(dict.fromkeys(name for group in groups.values() for name in group))
        use_wsl = should_use_wsl_for_ligand(config) and (
            ligand_backend_mode(config) == "wsl" or not all(tools.values())
        )
        return use_wsl, groups, tools

    def _begin_saved_preflight(self, config_path: Path, config: dict) -> None:
        """Install only capabilities required by this saved project, then validate."""
        self._pending_preflight_config = (Path(config_path), config)
        self._pending_preflight_draft = self._md_draft_identity(), file_stamp(config_path)
        requirements = project_environment_requirements(config)
        reasons = "、".join(requirements.reasons) or "无额外项目环境"
        self.stage_label.setText("配置已保存，正在检查本项目所需环境…")
        self.log.appendPlainText(f"项目环境需求：{reasons}")
        self._append_preflight_gui_log("requirements", reasons)
        if not requirements.needs_ligand_toolchain:
            self._launch_heme_or_preflight(Path(config_path), config)
            return

        if self.has_active_runtime_task():
            self.stage_label.setText("配置已保存；正在等待现有 Runtime 安装完成。")
            self._restore_project_actions()
            return

        use_wsl, groups, tools = self._project_ligand_environment(config, requirements)
        if not use_wsl:
            missing = [name for name, path in tools.items() if not path]
            detail = "原生配体环境已检测。" if not missing else "原生环境缺少命令：" + "、".join(missing)
            self.log.appendPlainText(detail)
            self._append_preflight_gui_log("ligand_environment_native", detail)
            if any(not tools[name] for name in groups.get("MCPB", ())):
                self.stage_label.setText(detail)
                self._restore_project_actions()
                return
            self._launch_heme_or_preflight(Path(config_path), config)
            return

        cached = self._verified_wsl_environment(config)
        if cached is not None:
            self._publish_wsl_tool_evidence(cached)
            self.log.appendPlainText(
                f"复用已验证的 WSL 配体环境：{cached.distribution or '自动选择发行版'}。"
            )
            self._append_preflight_gui_log("ligand_environment_reused", cached.detail)
            self._launch_heme_or_preflight(Path(config_path), config)
            return

        self.stage_label.setText("本项目缺少 ACPYPE/AmberTools 配体环境，等待安装确认。")
        answer = QMessageBox.question(
            self,
            "安装项目必需的配体环境",
            "当前项目需要自动配体/分子离子参数化：\n"
            + "\n".join(f"• {item}" for item in requirements.reasons)
            + "\n\n将使用 AutoGMX 已校验的 WSL2 Miniforge、AmberTools、ACPYPE 和 "
              "Open Babel 安装器。若现有 WSL2 可用，不需要管理员权限；程序不会静默安装 "
              "WSL 或请求提权。\n\n安装完成后自动继续当前预检。现在安装吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self.stage_label.setText("项目配置已保存；必需配体环境未安装，预检尚未启动。")
            self.log.appendPlainText("用户暂不安装项目必需的配体环境；可以稍后再次点击预检。")
            self._append_preflight_gui_log("ligand_environment_declined", reasons)
            self._restore_project_actions()
            return
        self._start_project_environment_install()

    def _start_project_environment_install(self) -> None:
        if self.has_active_runtime_task():
            return
        if self._environment_install_continuations >= 1:
            raise RuntimeError("配体环境自动安装已尝试一次；为避免循环安装，请查看安装记录。")
        record = RUNTIME_PREFIX / "install" / "wsl-ligand-environment.json"
        self.stage_label.setText("正在安装/修复 ACPYPE 配体环境；首次下载可能需要数分钟…")
        self.log.appendPlainText(
            "\n开始安装项目必需的 WSL2 配体环境。进度和失败信息会显示在这里。\n"
            f"状态记录：{record}"
        )
        self._append_preflight_gui_log("ligand_environment_install_start", str(record))
        from workflow.runtime_capabilities import CapabilityStatus
        for name in ("WSL2", "AMBERTOOLS", "ACPYPE_GAFF2", "MCPB"):
            self.runtime_capabilities.capabilities[name] = CapabilityStatus.INSTALLING
        process = QProcess(self)
        self._runtime_process = process
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(self._read_runtime_output)
        process.finished.connect(self._runtime_install_finished)
        process.errorOccurred.connect(self._runtime_install_error)
        program, args = script_process_command([
            str(ROOT / "install.py"), "install-ligand-environment",
            "--prefix", str(RUNTIME_PREFIX)])
        # GLOBAL_RUNTIME: deliberately no project owner capture or project
        # process finished callback; probes cannot leave a ghost project lock.
        process.start(program, args)
        self._restore_project_actions()

    def has_active_runtime_task(self) -> bool:
        return bool(self._runtime_process is not None
                    and self._runtime_process.state() != QProcess.NotRunning)

    def can_edit_project(self) -> bool:
        return not (self.has_active_workflow() or self._restart_id or self._restart_thread)

    @staticmethod
    def _verified_wsl_environment(config: Mapping):
        from posixpath import normpath

        if not should_use_wsl_for_ligand(config):
            return None
        cached = recent_wsl_ligand_environment(RUNTIME_PREFIX)
        if cached is None or not cached.ok:
            return None
        wsl = config.get("wsl", {})
        wsl = wsl if isinstance(wsl, Mapping) else {}
        if not wsl.get("conda_enabled", True) or wsl.get("executable_paths"):
            return None
        for key in ("distribution", "linux_user", "conda_environment"):
            if wsl.get(key) and wsl[key] != getattr(cached, key, None):
                return None
        conda_root = wsl.get("conda_root")
        if conda_root:
            home = getattr(cached, "resolved_home", None)
            if conda_root.startswith("~/") and home:
                conda_root = f"{home}/{conda_root[2:]}"
            if normpath(conda_root) != normpath(cached.conda_root):
                return None
        return cached

    def _publish_wsl_tool_evidence(self, verified) -> None:
        from workflow.runtime_capabilities import CapabilityStatus

        tools = getattr(verified, "tools", {}) if verified is not None and verified.ok else {}
        requirements = {
            "WSL2": ("acpype",),
            "AMBERTOOLS": ("antechamber", "parmchk2", "tleap"),
            "ACPYPE_GAFF2": ("acpype", "antechamber", "parmchk2", "tleap", "obabel"),
            "MCPB": MCPB_REQUIRED_COMMANDS,
        }
        for name, required in requirements.items():
            self.runtime_capabilities.capabilities[name] = (
                CapabilityStatus.READY if all(tools.get(tool) for tool in required)
                else CapabilityStatus.FAILED
            )

    def can_start_project_task(self, run_mode: str, config: dict) -> bool:
        """Gate chemistry execution separately from editing and diagnostic preflight."""
        from workflow.runtime_capabilities import CapabilityStatus, can_start_task
        environment_key = json.dumps(
            {"wsl": config.get("wsl", {}), "execution": config.get("execution", {})},
            sort_keys=True, default=str)
        previous_key = getattr(self, "_runtime_admission_key", None)
        if previous_key is not None and previous_key != environment_key:
            for name in ("WSL2", "AMBERTOOLS", "ACPYPE_GAFF2", "MCPB"):
                self.runtime_capabilities.capabilities[name] = CapabilityStatus.STALE
        self._runtime_admission_key = environment_key
        requirements = project_environment_requirements(config)
        required = []
        if requirements.needs_acpype_toolchain:
            required.append("ACPYPE_GAFF2")
        if requirements.needs_mcpb_toolchain:
            required.append("MCPB")
        if self.has_active_runtime_task() and required:
            return False
        if run_mode == "validate":
            # Preflight is the diagnostic operation that discovers missing tools.
            return True
        if run_mode not in {"full", "parameterize", "heme-prepare"}:
            return False
        if required:
            use_wsl, groups, tools = self._project_ligand_environment(config, requirements)
            if not use_wsl:
                for name, commands in groups.items():
                    self.runtime_capabilities.capabilities[name] = (
                        CapabilityStatus.READY if all(tools[command] for command in commands)
                        else CapabilityStatus.FAILED
                    )
            elif (verified := self._verified_wsl_environment(config)) is not None:
                self._publish_wsl_tool_evidence(verified)
            elif previous_key is not None:
                for name in required:
                    self.runtime_capabilities.invalidate(name)
        return can_start_task(self.runtime_capabilities, run_mode, {run_mode: tuple(required)})

    def _read_runtime_output(self) -> None:
        if self._runtime_process is not None:
            text = bytes(self._runtime_process.readAllStandardOutput()).decode("utf-8", "replace")
            if text:
                self.log.appendPlainText(text.rstrip())

    def _runtime_install_error(self, error) -> None:
        if error == QProcess.FailedToStart:
            self._runtime_install_finished(-1)

    def _runtime_install_finished(self, code: int, _status=None) -> None:
        if self._runtime_process is None:
            return
        from workflow.runtime_capabilities import CapabilityStatus
        self._read_runtime_output()
        process, self._runtime_process = self._runtime_process, None
        process.deleteLater()
        cached = recent_wsl_ligand_environment(RUNTIME_PREFIX) if code == 0 else None
        status = CapabilityStatus.READY if cached is not None and cached.ok else CapabilityStatus.FAILED
        pending = self._pending_preflight_config
        if pending is None or self._pending_preflight_draft is None:
            self._publish_wsl_tool_evidence(cached)
        elif self._pending_preflight_draft == (self._md_draft_identity(), file_stamp(pending[0])):
            self._publish_wsl_tool_evidence(self._verified_wsl_environment(pending[1]) if cached else None)
        else:
            for name in ("WSL2", "AMBERTOOLS", "ACPYPE_GAFF2", "MCPB"):
                self.runtime_capabilities.invalidate(name)
        if self.has_active_workflow():
            self.log.appendPlainText("Runtime 已结束；现有项目任务不受影响，请随后重新预检。")
            return
        self._restore_project_actions()
        if status == CapabilityStatus.READY:
            self.stage_label.setText("Runtime 已就绪，继续已保存项目的预检。")
            QTimer.singleShot(0, self._continue_preflight_after_environment)
        else:
            self.stage_label.setText("Runtime 安装/检查失败；项目仍可编辑保存，依赖任务不能启动。")
            self.log.appendPlainText(f"Runtime 未就绪（退出码 {code}）；请查看安装记录。")

    def _continue_preflight_after_environment(self) -> None:
        pending = self._pending_preflight_config
        if pending is None:
            self.stage_label.setText("配体环境已就绪，但没有可继续的项目配置。")
            self._restore_project_actions()
            return
        if self._environment_install_continuations >= 1:
            self.stage_label.setText("配体环境复测仍未通过；已停止自动重试。")
            self._restore_project_actions()
            return
        self._environment_install_continuations += 1
        config_path, _saved_config = pending
        if self.config_path is not None and Path(self.config_path).resolve() != config_path.resolve():
            self._pending_preflight_config = None
            self.log.appendPlainText("当前项目已切换，不自动启动此前项目的预检。")
            return
        try:
            saved_config = load_config(config_path)
        except Exception as exc:
            self.stage_label.setText(f"无法读取最新项目配置：{exc}")
            self._restore_project_actions()
            return
        self._append_preflight_gui_log("ligand_environment_continue", str(config_path))
        self._launch_heme_or_preflight(config_path, saved_config)

    def _create_and_launch(self, full_run: bool) -> None:
        if self.has_active_workflow():
            self._show_workflow_wait('预检/启动已阻止：仍有项目进程，未修改配置。')
            return
        if self.process and self.process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "请等待当前任务完成。")
            return
        if full_run and not self._md_start_readiness().allowed:
            self._refresh_md_start()
            return
        if not full_run:
            self._md_preflight_ticket = None
            self._queue_md_start_refresh()
            self._environment_install_continuations = 0
            self.preflight_button.setEnabled(False)
            self.parameterize_button.setEnabled(False)
            self.stage_label.setText("正在保存配置并检查项目环境…")
            self.log.appendPlainText("\n已收到预检请求，正在保存配置…")
            QApplication.processEvents()
        if full_run:
            # Guard against misclicks: a full run is a long, resource-heavy job.
            confirm = QMessageBox.question(
                self, "开始完整模拟",
                "即将开始完整 MD 工作流（建盒、溶剂化、EM/NVT/NPT、生产 MD），"
                + (
                    f"并在生产 MD 前用当前体系测试多组 GROMACS 参数"
                    f"（每组 {self.benchmark_steps.value():,} 步）后自动采用最快组合；"
                    + (
                        "还会同时短测两个隔离重复，只有总 ns/day 至少提高 5% 才并发正式生产。"
                        if self.benchmark_goal.currentData() == "throughput" else ""
                    )
                    if self.auto_benchmark.isChecked() else ""
                )
                + ("任务会占用 CPU 和内存，已请求使用 GPU。" if self.gpu.isChecked()
                   else "任务会占用 CPU 和内存。")
                + "确认开始吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if confirm != QMessageBox.Yes or not self._md_start_readiness().allowed:
                self._refresh_md_start()
                return
            args = [str(ROOT / "md_workflow.py"), "resume", "--config", str(self.config_path)]
            if not self.active_config.get("free_energy", {}).get("enabled", False):
                args.append("--skip-free-energy")
            self._start_workflow_process(
                args, "full", "正在准备体系、拓扑、溶剂和离子…", "\n开始完整模拟工作流…",
            )
            return
        written = self._write_project()
        if written is None:
            self._restore_project_actions()
            return
        self._begin_saved_preflight(*written)

    def _parameterize_selected(self) -> None:
        if self.process and self.process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "请等待当前任务完成。")
            return
        if not self._require_parameterization_conditions():
            return
        written = self._write_project(topology_only=True)
        if written is None:
            return
        config_path, _config = written
        self._start_workflow_process(
            [str(ROOT / "md_workflow.py"), "parameterize", "--config", str(config_path)],
            "parameterize",
            "正在逐一导出并参数化所选 Protein/Ligand，随后生成非溶剂化拓扑与电荷证据…",
            "\n开始独立参数化；本步骤不会建盒、加水、加离子或运行 MD…",
        )

    def _start_workflow_process(
        self, args: list[str], run_mode: str, stage_text: str, log_text: str,
        *, stoppable: bool = True, resume_existing: bool = False,
    ) -> None:
        if run_mode == "full" and not resume_existing and not self._md_start_readiness().allowed:
            self._refresh_md_start()
            return
        if run_mode in {"full", "parameterize", "heme-prepare", "validate"}:
            try:
                pending_config = load_config(self.config_path) if self.config_path else {}
            except Exception as exc:
                self._restore_project_actions()
                self.stage_label.setText(f"无法确认任务依赖：{exc}")
                return
            if not self.can_start_project_task(run_mode, pending_config):
                self._restore_project_actions()
                self.stage_label.setText("PROJECT_EXECUTION_WAITING_FOR_RUNTIME：配置可保存，请先完成环境预检。")
                return
            try:
                requested_path = Path(args[args.index("--config") + 1]).resolve()
                saved_path = Path(self.config_path).resolve() if self.config_path else None
            except (ValueError, IndexError, OSError):
                self._restore_project_actions()
                self.stage_label.setText("无法启动任务，请检查项目配置文件路径。")
                return
            if requested_path != saved_path:
                self._restore_project_actions()
                self.stage_label.setText("启动请求与当前已保存项目不一致。")
                return
        if self.project_root is not None and not self._ensure_restart_recovered(self.project_root):
            self._restore_project_actions()
            self.stage_label.setText('预检/启动未执行：请先完成停止或处理重启事务。')
            return
        if self.has_active_workflow():
            self._show_workflow_wait('预检/启动已阻止：工作流子进程尚未完全退出。')
            return
        # The child clears stale workflow stops only after acquiring its run lock.
        self._workflow_stop_requested = False
        self._workflow_stop_fallback.stop()
        self._process_start_failed = False
        self._process_stoppable = bool(stoppable)
        self.run_mode = run_mode
        self.analyze_md_button.setEnabled(False)
        if run_mode == "validate":
            self._md_preflight_ticket = None
            self._md_preflight_dispatch = self._md_preflight_identity(pending_config, self.config_path)
        self._diagnosed_causes = set()
        self.workflow_tabs.setCurrentIndex(1)
        self.process = QProcess(self)
        self._owned_workflow = None
        self._owned_process_error = None
        self.process.started.connect(self._capture_owned_workflow)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read_process_output)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._project_process_error)
        self.preflight_button.setEnabled(False)
        self.parameterize_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.back_button.setEnabled(False)
        self.resume_current_button.setEnabled(False)
        self.stop_button.setEnabled(bool(stoppable))
        self.restart_button.setEnabled(bool(self.project_root and self.config_path and run_mode == "full"))
        self.open_report_button.setEnabled(False)
        self.started_at = time.monotonic()
        self.stage_label.setText(stage_text)
        if run_mode == "full":
            self._progress_samples = []
            self._last_eta_seconds = None
            self._last_eta_scope = ""
            self._live_eta_tracker.reset()
            self._last_progress_snapshot = None
            self._last_resource_snapshot = None
            self._last_resource_sample_at = 0.0
            self.resource_usage_label.setText("实时资源：正在读取 CPU、内存和 GPU…")
            self.progress.setRange(0, 0)
            self.wall_time_label.setText(
                "任务总用时：00:00:00；预计剩余：正在读取进度；预计完成：计算中"
            )
            self.progress_timer.start()
        self.log.appendPlainText(log_text)
        program, process_args = script_process_command(args)
        self._current_process_program = str(program)
        self._current_process_arguments = [str(item) for item in process_args]
        self._append_preflight_gui_log(
            "process_start",
            json.dumps({
                "mode": run_mode,
                "program": self._current_process_program,
                "arguments": self._current_process_arguments,
            }, ensure_ascii=False),
        )
        self.process.start(program, process_args)

    def monitor_external_resume(
        self,
        project_root: Path,
        config_path: Path,
        config: dict,
        *,
        started_at: float,
        stop_callback,
        force_stop_callback=None,
    ) -> None:
        """Show a home-page resume task in the normal MD telemetry module."""
        self.project_root = Path(project_root)
        self.config_path = Path(config_path)
        self.active_config = dict(config)
        self.linux_export_button.setEnabled(self.config_path.is_file())
        self._owned_workflow = None
        self._owned_process_error = None
        self.external_resume_active = True
        self._external_resume_stop_callback = stop_callback
        self._external_resume_force_stop_callback = force_stop_callback
        self.run_mode = "external-resume"
        self.started_at = float(started_at)
        self._progress_samples = []
        self._last_eta_seconds = None
        self._last_eta_scope = ""
        self._live_eta_tracker.reset()
        self._last_progress_snapshot = None
        self._last_resource_snapshot = None
        self._last_resource_sample_at = 0.0
        self.input.setText(str(config.get("project", {}).get("input_structure") or ""))
        self.output.setText(str(project_root))
        self.workflow_tabs.setCurrentIndex(1)
        self.stage_label.setText("正在恢复项目并定位第一个未完成的 MD 阶段…")
        self.resource_usage_label.setText("实时资源：正在读取 CPU、内存、GPU 和显存…")
        self.progress.setRange(0, 0)
        self.wall_time_label.setText(
            "任务总用时：00:00:00；预计剩余：正在读取检查点；预计完成：计算中"
        )
        self._progress_mode = "prep"
        self.log.clear()
        self.log.appendPlainText(
            f"从断点继续项目：{project_root}\n配置：{config_path}\n"
            "界面将持续显示阶段、物理时间、ETA 与整机 CPU/内存/GPU 遥测。\n"
        )
        self.preflight_button.setEnabled(False)
        self.parameterize_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.back_button.setEnabled(False)
        self.resume_current_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.restart_button.setEnabled(bool(self.project_root and self.config_path))
        self.open_output_button.setEnabled(True)
        self.progress_timer.start()

    def finish_external_resume(self, code: int, *, cancelled: bool) -> None:
        """Stop external telemetry without discarding the final visible state."""
        if not self.external_resume_active:
            return
        self._update_progress()
        self.external_resume_active = False
        self._external_resume_stop_callback = None
        self._external_resume_force_stop_callback = None
        self.progress_timer.stop()
        if self._restart_pending_after_stop:
            self._restart_stop_poll.start()
            return
        self.stop_button.setEnabled(False)
        self.restart_button.setEnabled(bool(self.project_root and self.config_path))
        self.back_button.setEnabled(True)
        self.resume_current_button.setEnabled(code != 0)
        self.open_report_button.setEnabled(
            bool(
                self.project_root
                and (self.project_root / "reports" / "final_report.html").is_file()
            )
        )
        if self._render_safe_stop_runtime():
            self.stage_label.setText("已安全停止 · 可继续")
        elif code == 0:
            self.progress.setRange(0, 1000)
            self.progress.setValue(1000)
            self.stage_label.setText("断点续跑、分析与报告已完成")
        else:
            if cancelled:
                self.stage_label.setText("续跑已停止：检查点与已有结果已保留，可从断点继续")
            else:
                self.stage_label.setText(f"续跑暂未完成（退出码 {code}）；已有结果保持不变")

    @Slot(object)
    def _project_process_error(self, error) -> None:
        process = self.process
        error_text = process.errorString() if process is not None else str(error)
        if error != QProcess.ProcessError.FailedToStart:
            self.log.appendPlainText(f"进程错误：{error_text}")
            self._append_preflight_gui_log("process_error", error_text)
            return
        self._process_start_failed = True
        detail = (
            f"无法启动程序：{self._current_process_program or '未知'}\n"
            f"原因：{error_text}\n"
            "请检查 AutoGMX 私有 Python/控制台入口是否存在，然后重新点击预检。"
        )
        self.stage_label.setText("预检或环境安装进程无法启动；按钮已恢复。")
        self.log.appendPlainText("\n" + detail)
        self._append_preflight_gui_log("process_failed_to_start", detail)
        self._workflow_stop_fallback.stop()
        self.progress_timer.stop()
        self._restore_project_actions()
        QMessageBox.critical(self, "进程无法启动", detail)

    def _stop_workflow(self) -> None:
        if self.external_resume_active and self._external_resume_stop_callback is not None:
            self._external_resume_stop_callback()
            return
        if not self.has_active_workflow() or self.project_root is None:
            return
        if QMessageBox.question(
            self,
            "安全停止当前任务",
            "AutoGMX 会请求当前命令安全结束。若正在运行 mdrun，GROMACS 会先写入 "
            ".cpt 检查点；已有轨迹和分析结果不会删除。确认停止吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        request_stop(
            self.project_root,
            requested_mode="SAFE",
            reason="用户在 AutoGMX 图形界面点击安全停止",
        )
        self._workflow_stop_requested = True
        self.stop_button.setEnabled(False)
        self.stage_label.setText("正在安全停止：等待当前命令保存检查点…")
        self.log.appendPlainText(
            "\n已发出安全停止请求。请勿强制关闭程序；mdrun 正在写入检查点。"
        )
        # Never kill only the supervisor: its GROMACS children may outlive it.
        self._workflow_stop_fallback.start(45_000)

    def _safe_stop_runtime_state(self) -> str | None:
        """Read the runner's authoritative aggregate stop state for this project."""
        if self.project_root is None:
            return None
        try:
            payload = read_runtime_state(self.project_root)
        except OSError as exc:
            self.log.appendPlainText(f"安全停止状态暂不可读：{exc}")
            return None
        if not isinstance(payload, Mapping):
            return None
        state = payload.get("workflow_state", payload.get("state"))
        if state in {"RUNNING", "PROCESS_EXITED", "COMPLETED", "SUCCEEDED"}:
            return None
        return str(state) if state else None

    def _render_safe_stop_runtime(self) -> bool:
        """Render only the durable stop outcome; stop files and exit codes are hints."""
        state = self._safe_stop_runtime_state()
        self._last_safe_stop_state = state
        failed = state in {"SIGNAL_FAILED", "SAFE_STOP_TIMEOUT"}
        for button in (
            self.safe_stop_wait_button, self.safe_stop_retry_button,
            self.safe_stop_force_button,
        ):
            button.setVisible(failed)
        self.safe_stop_status.setVisible(bool(state))
        if state == "STOPPED_SAFE":
            self.safe_stop_status.setText("已安全停止 · 可继续")
            self.stage_label.setText("已安全停止 · 可继续")
            self.progress.setRange(0, 1000)
            self.progress.setFormat("已停止 · 可继续")
            self.stop_button.setEnabled(False)
            if self.config_path and self.config_path.is_file():
                self.resume_current_button.setEnabled(True)
            return True
        if state == "SIGNAL_SENT":
            self.safe_stop_status.setText("已发送安全停止信号，正在等待检查点和进程退出。")
        elif state in {"SIGNAL_FAILED", "SAFE_STOP_TIMEOUT"}:
            self.safe_stop_status.setText(
                f"安全停止未完成（{state}）：可继续等待、重试安全停止，或确认强制结束当前项目进程树。"
            )
            self.stage_label.setText(f"安全停止未完成（{state}）；尚未确认安全停止。")
            self.stop_button.setEnabled(True)
        elif state:
            self.safe_stop_status.setText(f"安全停止状态：{state}；尚未确认安全停止。")
        return state == "STOPPED_SAFE"

    def _continue_waiting_for_safe_stop(self) -> None:
        self.stage_label.setText("继续等待安全停止：正在等待检查点和项目进程退出。")
        self.stop_button.setEnabled(False)
        self._workflow_stop_fallback.start(45_000)

    def _retry_safe_stop(self) -> None:
        if self.project_root is None:
            return
        request_stop(
            self.project_root,
            requested_mode="SAFE",
            reason="用户在 AutoGMX 图形界面点击安全停止",
        )
        self._workflow_stop_requested = True
        self.stop_button.setEnabled(False)
        self.stage_label.setText("已重试安全停止：等待检查点和项目进程退出。")
        self._workflow_stop_fallback.start(45_000)

    def register_force_stop_backend(self, backend) -> None:
        """Install a project-scoped destructive backend for the active page only."""
        if not callable(backend):
            raise TypeError("强制结束后端必须可调用")
        self._force_stop_backend = backend
        self._force_stop_backend_is_default = False

    @staticmethod
    def _default_force_stop_backend(*, project_root: Path, config_path: Path, owner) -> None:
        # The supervisor QProcess is only a lifecycle/observability handle.  A
        # destructive action must use the runner's persisted ProcessRecord
        # identities and workflow.process_control validation.  In particular,
        # an ``OwnedWorkflowProcess`` built from the supervisor alone is not a
        # registered-tree proof and must never be force-killed here.
        del owner
        force_registered_project_process_tree(
            project_root=project_root, config_path=config_path,
        )

    def _force_current_project_tree(self) -> None:
        if self.project_root is None or self.config_path is None:
            raise RuntimeError("缺少项目或配置身份，禁止强制结束。")
        owner = self._owned_workflow
        # ``owner`` is an observation handle only.  A registered, project-
        # scoped backend remains the destructive authority even after that
        # supervisor has exited; it receives ``None`` in that case.  The
        # built-in backend independently validates persisted ProcessRecords.
        self._force_stop_backend(
            project_root=Path(self.project_root).resolve(),
            config_path=Path(self.config_path).resolve(),
            owner=owner,
        )

    def _choose_restart_stop_mode(self) -> str | None:
        box = QMessageBox(self)
        box.setWindowTitle("结束本次 MD")
        box.setText("安全停止会请求保存检查点；立即强制结束可能丢失末尾进度。")
        safe = box.addButton("安全停止", QMessageBox.AcceptRole)
        force = box.addButton("立即强制结束", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is safe:
            return "safe"
        return "force" if box.clickedButton() is force else None

    def _choose_restart_retention(self) -> str | None:
        box = QMessageBox(self)
        box.setWindowTitle("处理旧结果")
        box.setText("请选择旧结果处理方式。修改参数后将显示完整文件清单，再确认执行。")
        archive = box.addButton("归档旧结果", QMessageBox.AcceptRole)
        delete = box.addButton("永久删除", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is archive:
            return "archive"
        return "delete" if box.clickedButton() is delete else None

    def _capture_owned_workflow(self) -> None:
        process = self._external_resume_process if self.external_resume_active else self.process
        if process is None or process.state() != QProcess.Running:
            return
        try:
            self._owned_workflow = OwnedWorkflowProcess(process.processId(), self.config_path)
            self._owned_process_error = None
            self._owned_process_timer.start()
        except Exception as exc:
            self._owned_process_error = str(exc)
            self.log.appendPlainText(f"无法核对工作流进程身份：{exc}")

    def _observe_owned_workflow(self) -> None:
        try:
            if self._owned_workflow and not self._owned_workflow.alive():
                self._owned_process_timer.stop()
                self._owned_workflow = None
                self._owned_process_error = None
                callback = self._pending_workflow_finish
                self._pending_workflow_finish = None
                if callback is not None:
                    callback()
        except Exception as exc:
            self._owned_process_error = str(exc)
            self._owned_process_timer.stop()
            self._show_workflow_wait(f'进程状态核验失败，不能确认已停止：{exc}')

    def _show_workflow_wait(self, detail: str) -> None:
        """Keep stop reachable while preventing writes and duplicate launches."""
        for button in (self.preflight_button, self.parameterize_button,
                       self.start_button, self.back_button, self.resume_current_button):
            button.setEnabled(False)
        self.restart_button.setEnabled(bool(self.project_root and not self._restart_id))
        self.stop_button.setEnabled(True)
        self.stage_label.setText(detail)
        self.progress.setFormat('等待项目进程全部退出')
        self.log.appendPlainText(detail)

    def _defer_workflow_finish(self, callback) -> bool:
        """A QProcess finished signal does not prove its descendants exited."""
        try:
            alive = bool(self._owned_workflow and self._owned_workflow.alive())
        except Exception as exc:
            self._owned_process_error = str(exc)
            alive = True
        if alive or self._owned_process_error:
            self._pending_workflow_finish = callback
            self._show_workflow_wait('父进程已退出，但子进程尚未确认退出；未标记为已停止。')
            self._owned_process_timer.start()
            if not self._workflow_stop_fallback.isActive():
                self._workflow_stop_fallback.start(45_000)
            return True
        return False

    def _restart_processes_alive(self) -> bool:
        if self._owned_process_error:
            raise RuntimeError(self._owned_process_error)
        if self.external_resume_active:
            return True
        if self.process is not None and self.process.state() != QProcess.NotRunning:
            return True
        return bool(self._owned_workflow and self._owned_workflow.alive())

    def _ensure_restart_recovered(self, root: Path) -> bool:
        if self._restart_id or self._restart_thread:
            QMessageBox.information(self, "正在重新设置", "请先完成或取消当前重启操作。")
            return False
        try:
            assert_restart_ready(root)
        except RestartTransactionError:
            try:
                if self.has_active_workflow():
                    raise RuntimeError("仍有运行中的工作流，不能恢复文件事务。")
                ensure_no_untracked_project_process(root, self.config_path)
                recovered = recover_restart_transaction(root)
                if recovered and recovered.pending_cleanup:
                    raise RuntimeError("上次重启已提交，但旧结果清理尚未完成，请关闭占用文件的程序后重试。")
                assert_restart_ready(root)
            except Exception as exc:
                QMessageBox.critical(self, "需要恢复重启事务", str(exc))
                return False
        return True

    def _begin_md_restart(self) -> None:
        if not self.project_root or not self.config_path or not self.config_path.is_file():
            return
        if self._restart_id or self._restart_thread:
            return
        if self.has_active_workflow() and self.run_mode not in {"full", "external-resume"}:
            QMessageBox.information(self, "当前阶段不可重启", "请等待当前预检或参数化完成。")
            return
        if not self._ensure_restart_recovered(self.project_root):
            return
        try:
            running = self._restart_processes_alive()
            tracked = tuple(getattr(self._owned_workflow, "members", ())) if self._owned_workflow else ()
            ensure_no_untracked_project_process(self.project_root, self.config_path, tracked)
            mode = self._choose_restart_stop_mode() if running else "already-stopped"
            if mode is None:
                return
            self._restart_old_config = load_config(self.config_path)
            self._restart_id = begin_restart_record(self.project_root, self.config_path, mode)
            self._restart_actual_mode = mode
            self._restart_pending_after_stop = True
            for button in (self.restart_button, self.start_button, self.preflight_button,
                           self.parameterize_button, self.resume_current_button, self.back_button):
                button.setEnabled(False)
            if mode == "safe":
                request_stop(
                    self.project_root,
                    requested_mode="SAFE",
                    reason="用户在 AutoGMX 图形界面点击安全停止",
                )
                self._workflow_stop_requested = True
                self.stage_label.setText("正在安全停止：等待 GROMACS 保存检查点…")
                self._workflow_stop_fallback.start(45_000)
                self._restart_stop_poll.start()
            elif mode == "force":
                self._force_stop_for_restart()
            else:
                self._poll_restart_stopped()
        except Exception as exc:
            QMessageBox.critical(self, "无法开始重启", str(exc))
            if self._restart_id:
                self._cancel_md_restart()

    def _force_stop_for_restart(self) -> None:
        try:
            # The built-in destructive path is scoped by the runner's
            # persisted ProcessRecords.  The supervisor QProcess/owner is
            # only an observation handle and may already have exited.
            self._force_current_project_tree()
            self._restart_actual_mode = "force-after-timeout" if self._restart_actual_mode == "safe" else "force"
            self._workflow_stop_requested = True
            self._workflow_stop_fallback.stop()
            self.stage_label.setText("正在结束当前工作流及其子进程，等待退出确认…")
            self._restart_stop_poll.start()
        except Exception as exc:
            QMessageBox.critical(self, "无法强制结束", str(exc))
            self._cancel_md_restart()

    def _restart_stop_timeout(self) -> None:
        if not self._restart_pending_after_stop:
            return
        box = QMessageBox(self)
        box.setWindowTitle("仍在等待安全停止")
        box.setText("当前工作流尚未全部退出，请选择后续操作。")
        wait = box.addButton("继续等待", QMessageBox.AcceptRole)
        force = box.addButton("强制结束", QMessageBox.DestructiveRole)
        box.addButton("取消重新设置", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is wait:
            self._workflow_stop_fallback.start(45_000)
        elif box.clickedButton() is force:
            self._force_stop_for_restart()
        else:
            self._cancel_md_restart()

    def _poll_restart_stopped(self) -> None:
        if not self._restart_pending_after_stop:
            self._restart_stop_poll.stop()
            return
        try:
            if self._restart_processes_alive():
                return
            runtime_state = self._safe_stop_runtime_state()
            # A dead supervisor and a checkpoint file are not proof of a
            # resumable safe stop.  The runner's durable aggregate state is
            # authoritative for the safe branch of restart.
            if self._restart_actual_mode == "safe" and runtime_state != "STOPPED_SAFE":
                return
            self._restart_stop_poll.stop()
            self._workflow_stop_fallback.stop()
            self.progress_timer.stop()
            self.stop_button.setEnabled(False)
            if self._restart_actual_mode.startswith("force") and runtime_state != "STOPPED_SAFE":
                self.stage_label.setText("当前项目进程树已强制结束；运行时未确认安全停止，继续重启前请注意末尾进度可能丢失。")
            checkpoint = any(path.is_file() and path.stat().st_size > 0
                             for path in self.project_root.glob("09_md/**/md.cpt"))
            record_restart_stopped(self.project_root, self._restart_id,
                                   actual_stop_mode=self._restart_actual_mode,
                                   checkpoint_written=checkpoint)
            self._restart_pending_after_stop = False
            retention = self._choose_restart_retention()
            if retention is None:
                self._cancel_md_restart()
                return
            self._restart_retention = retention
            self._enter_restart_parameter_mode()
        except Exception as exc:
            self._restart_stop_poll.stop()
            QMessageBox.critical(self, "停止确认失败", str(exc))
            self._cancel_md_restart()

    def _enter_restart_parameter_mode(self) -> None:
        if self._restart_old_config is None:
            raise ValueError("尚未读取原始项目配置")
        self._restart_editing = True
        self._restart_displayed = hydrate_restart_controls(self, self._restart_old_config)
        controls = self._parameter_content.findChildren(QWidget)
        input_types = (QPushButton, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox, QLineEdit, QTreeWidget)
        self._restart_widget_states = [(control, control.isEnabled()) for control in controls if isinstance(control, input_types)]
        editable = {getattr(self, name) for name in RESTART_FIELDS}
        editable.update((
            self.duration_value, self.duration_unit, self.duration_preset, self.advanced_toggle,
            self.estimate_trajectory_interval,
        ))
        for control, _enabled in self._restart_widget_states:
            # Composite inputs own child editors (e.g. qt_spinbox_lineedit).
            # Disabling those children leaves an enabled field unable to accept text.
            if control not in editable and not any(
                control.isAncestorOf(field) or field.isAncestorOf(control)
                for field in editable
            ):
                control.setEnabled(False)
            elif control in editable:
                control.setEnabled(True)
        self._update_duration_summary()
        self.workflow_tabs.setCurrentIndex(0)
        self.preflight_button.setEnabled(False)
        self.parameterize_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.back_button.setEnabled(False)
        self.resume_current_button.setEnabled(False)
        self.restart_button.setEnabled(False)
        self.restart_preview_button.setEnabled(True)
        self.restart_cancel_button.setEnabled(True)
        self.restart_preview_button.show()
        self.restart_cancel_button.show()
        self.stage_label.setText("旧尝试已停止；修改参数后生成重启预览，或取消重新设置。")

    def _collect_restart_config(self) -> dict:
        if self._restart_old_config is None:
            raise ValueError("尚未读取原始项目配置")
        config = restart_proposal(self, self._restart_old_config, self._restart_displayed)
        self._form_step_counts(config["simulation"])
        return config

    def _preview_md_restart(self) -> None:
        if not self._restart_id or self._restart_thread:
            return
        try:
            if self._restart_processes_alive():
                raise RuntimeError("当前工作流仍在运行")
            proposed = self._collect_restart_config()
            worker = RestartWorker(planning={
                "project_root": self.project_root, "config_path": self.config_path,
                "old_config": self._restart_old_config, "new_config": proposed,
                "retention": self._restart_retention, "restart_id": self._restart_id,
            })
            self._start_restart_worker(worker, "preview")
        except Exception as exc:
            QMessageBox.critical(self, "重启预览失败", str(exc))

    def _start_restart_worker(self, worker, job: str) -> None:
        self._restart_job = job
        self._restart_worker_result = None
        self._restart_worker_error = None
        self._restart_thread = QThread(self)
        self._restart_worker = worker
        worker.moveToThread(self._restart_thread)
        self._restart_thread.started.connect(worker.run)
        worker.finished.connect(self._restart_result_ready, Qt.QueuedConnection)
        worker.failed.connect(self._restart_error_ready, Qt.QueuedConnection)
        worker.done.connect(self._restart_thread.quit, Qt.QueuedConnection)
        self._restart_thread.finished.connect(worker.deleteLater)
        self._restart_thread.finished.connect(self._restart_job_finished)
        self._parameter_content.setEnabled(False)
        self.restart_preview_button.setEnabled(False)
        self.restart_cancel_button.setEnabled(False)
        self.stage_label.setText("正在核对文件和生成重启预览…" if job == "preview" else "正在提交重启，请等待文件处理完成…")
        self._restart_thread.start()

    @Slot(object)
    def _restart_result_ready(self, result) -> None:
        self._restart_worker_result = result

    @Slot(str)
    def _restart_error_ready(self, detail: str) -> None:
        self._restart_worker_error = detail

    @Slot()
    def _restart_job_finished(self) -> None:
        thread, job = self._restart_thread, self._restart_job
        self._restart_thread = None
        self._restart_worker = None
        self._restart_job = None
        thread.deleteLater()
        self._parameter_content.setEnabled(True)
        self.restart_preview_button.setEnabled(True)
        self.restart_cancel_button.setEnabled(True)
        if self._restart_worker_error:
            QMessageBox.critical(self, "重启操作失败", self._restart_worker_error)
            if job == "commit":
                self._clear_restart_state()
            return
        if job == "preview":
            plan, detail = self._restart_worker_result
            self._restart_plan = plan
            if self._confirm_restart_plan(plan, detail):
                try:
                    if self._restart_processes_alive():
                        raise RuntimeError("工作流尚未完全退出")
                    self._start_restart_worker(RestartWorker(plan=plan), "commit")
                except Exception as exc:
                    QMessageBox.critical(self, "无法提交重启", str(exc))
            return
        result = self._restart_worker_result
        self._clear_restart_state()
        self.log.appendPlainText(f"第 {result.attempt} 次 MD 尝试；从 {result.earliest_stage} 重建。归档：{result.archive_path or '未保留'}")
        self.attempt_label.setText(f"第 {result.attempt} 次 MD 尝试 · 从 {result.earliest_stage} 开始")
        if result.pending_cleanup:
            QMessageBox.warning(self, "旧结果清理待完成", "重启配置已提交；请关闭占用文件的程序后点击从断点继续，以恢复清理。")
            return
        self._launch_restart(result.earliest_stage)

    def _confirm_restart_plan(self, plan, detail: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("确认重启计划")
        box.setText(f"从 {plan.earliest_stage} 重新运行。请查看文件清单和复用原因。")
        box.setDetailedText(detail)
        confirm = box.addButton("确认重启", QMessageBox.AcceptRole)
        box.addButton("返回修改", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not confirm:
            return False
        if plan.retention != "delete":
            return True
        deletion = QMessageBox(self)
        deletion.setWindowTitle("确认永久删除旧结果")
        deletion.setText(f"项目：{plan.project_root}\n{detail.splitlines()[-1]}\n提交后永久删除下列旧结果。")
        deletion.setDetailedText(detail)
        delete = deletion.addButton("永久删除并重启", QMessageBox.DestructiveRole)
        deletion.addButton("返回修改", QMessageBox.RejectRole)
        deletion.exec()
        return deletion.clickedButton() is delete

    def _launch_restart(self, earliest_stage: str) -> None:
        if not self.config_path:
            return
        self.active_config = load_config(self.config_path)
        args = [str(ROOT / "md_workflow.py"), "resume", "--config", str(self.config_path)]
        if earliest_stage != "prepare":
            args += ["--from", earliest_stage]
        if not self.active_config.get("free_energy", {}).get("enabled", False):
            args.append("--skip-free-energy")
        self._start_workflow_process(
            args, "full", f"正在从 {earliest_stage} 重新开始…", "\n开始新的 MD 尝试…",
            resume_existing=True,
        )

    def _cancel_md_restart(self) -> None:
        if self._restart_thread:
            return
        if self._restart_id and self.project_root:
            try:
                cancel_restart_record(self.project_root, self._restart_id, reason="用户取消重新设置")
            except Exception as exc:
                QMessageBox.critical(self, "需要恢复重启事务", str(exc))
                return
        self._clear_restart_state()

    def _clear_restart_state(self) -> None:
        self._restart_id = None
        self._restart_pending_after_stop = False
        self._restart_retention = None
        self._restart_old_config = None
        self._restart_plan = None
        self._restart_editing = False
        self._restart_stop_poll.stop()
        self._workflow_stop_fallback.stop()
        for control, enabled in self._restart_widget_states:
            control.setEnabled(enabled)
        self._restart_widget_states = []
        self.restart_preview_button.hide()
        self.restart_cancel_button.hide()
        running = self.has_active_workflow()
        self.resume_current_button.setEnabled(not running)
        self.restart_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.back_button.setEnabled(not running)
        self.stage_label.setText("当前尝试已停止，可从断点继续或重新设置参数。" if not running else "已取消重新设置；等待工作流停止。")

    def _force_stop_workflow_parent(self) -> None:
        if self._restart_pending_after_stop:
            self._restart_stop_timeout()
            return
        if not self.has_active_workflow():
            return
        box = QMessageBox(self)
        box.setWindowTitle('仍在等待安全停止')
        box.setText('项目进程尚未全部退出。继续等待可保留最新检查点；强制结束可能丢失末尾进度。')
        wait = box.addButton('继续等待', QMessageBox.AcceptRole)
        force = box.addButton('强制结束当前项目进程树', QMessageBox.DestructiveRole)
        box.addButton('暂不强制', QMessageBox.RejectRole)
        box.setDefaultButton(wait)
        box.exec()
        if box.clickedButton() is force:
            try:
                self._workflow_stop_requested = True
                self._force_current_project_tree()
                self._owned_process_timer.start()
                self._show_workflow_wait('已按确认请求结束当前项目进程树，正在核对退出。')
            except Exception as exc:
                self._show_workflow_wait(f'未能结束项目进程：{exc}')
        elif box.clickedButton() is wait:
            self._workflow_stop_fallback.start(45_000)
        else:
            self.stop_button.setEnabled(True)

    def _resume_current_project(self) -> None:
        if not self.config_path or not self.config_path.is_file():
            QMessageBox.warning(
                self, "没有可继续的项目", "请先创建项目，或从首页选择已有 project.yaml。",
            )
            return
        if self.process and self.process.state() != QProcess.NotRunning:
            return
        if self.external_resume_active or self._restart_id or self._restart_thread:
            return
        if self.project_root and not self._ensure_restart_recovered(self.project_root):
            return
        try:
            self.active_config = load_config(self.config_path)
        except Exception as exc:
            QMessageBox.critical(self, "无法读取项目配置", str(exc))
            return
        args = [
            str(ROOT / "md_workflow.py"),
            "resume",
            "--config",
            str(self.config_path),
        ]
        if not bool((self.active_config or {}).get("free_energy", {}).get("enabled", False)):
            args.append("--skip-free-energy")
        self._start_workflow_process(
            args,
            "full",
            "正在从已验证输出和 GROMACS 检查点继续…",
            "\n从断点继续：不会重新初始化项目，已完成命令将自动复用…",
            resume_existing=True,
        )

    def _read_process_output(self) -> None:
        if not self.process:
            return
        text = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        if text:
            self.log.appendPlainText(text.rstrip())
            # Real-time diagnosis: as soon as a recognizable error/warning streams
            # in, surface its likely cause and a concrete fix (once per cause).
            if self.run_mode != "project-environment":
                for item in diagnose(
                    text, include_fallback=False, require_failure_evidence=True,
                ):
                    if item["cause"] not in self._diagnosed_causes:
                        self._diagnosed_causes.add(item["cause"])
                        self.log.appendPlainText(
                            f"  ⚠ 实时诊断：{item['cause']} → {item['suggestion']}"
                        )
            scrollbar = self.log.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

    def _update_resource_usage(self) -> None:
        """Refresh bounded whole-machine resource telemetry every few seconds."""
        if not self.active_config:
            return
        now = time.monotonic()
        hardware = self.active_config.get("hardware", {})
        gpu_id = hardware.get("gpu_id", 0)
        request = (self.project_root, self.started_at, gpu_id)
        # Only the GUI thread renders samples. Never queue additional device
        # queries while the previous one is waiting on a driver.
        if self._resource_future is not None and self._resource_future.done():
            try:
                sample = self._resource_future.result()
                if request == self._resource_request:
                    self._last_resource_snapshot = sample
            except Exception:
                LOG.warning("Resource telemetry failed", exc_info=True)
                self._last_resource_snapshot = None
            self._resource_future = None
        if self._resource_request != request:
            self._last_resource_snapshot = None
        if self._resource_future is None and (
            self._resource_request != request or now - self._last_resource_sample_at >= 3.0
        ):
            self._resource_request = request
            self._last_resource_sample_at = now
            self._resource_future = _RESOURCE_POOL.submit(collect_resource_snapshot, gpu_id)
        snapshot = self._last_resource_snapshot
        if snapshot is None:
            self.resource_usage_label.setText(
                "实时资源：正在读取 CPU、内存和 GPU…" if self._resource_future else "实时资源：暂时无法读取"
            )
            return
        cpu_target = hardware.get("cpu_target_percent")
        cpu_actual = (
            f"{snapshot.cpu_percent:.0f}%" if snapshot.cpu_percent is not None else "不可用"
        )
        cpu_target_text = f"{float(cpu_target):.0f}%" if cpu_target is not None else "未设置"

        if snapshot.memory_used_gib is not None and snapshot.memory_total_gib is not None:
            memory_actual = (
                f"{snapshot.memory_used_gib:.1f}/{snapshot.memory_total_gib:.1f} GiB"
                f"（{snapshot.memory_percent:.0f}%）"
            )
        else:
            memory_actual = "不可用"
        memory_limit_gib = hardware.get("memory_limit_gib")
        memory_limit_percent = hardware.get("memory_limit_percent")
        memory_over = False
        if snapshot.memory_percent is not None and memory_limit_percent is not None:
            memory_over = snapshot.memory_percent > float(memory_limit_percent)
        elif snapshot.memory_used_gib is not None and memory_limit_gib is not None:
            memory_over = snapshot.memory_used_gib > float(memory_limit_gib)
        memory_limit_text = (
            f"{float(memory_limit_gib):.1f} GiB"
            if memory_limit_gib is not None else
            f"{float(memory_limit_percent):.0f}%"
            if memory_limit_percent is not None else "未设置"
        )

        if snapshot.gpu_percent is not None:
            gpu_actual = f"GPU {snapshot.gpu_id}：{snapshot.gpu_percent:.0f}%"
            if snapshot.gpu_memory_used_mib is not None and snapshot.gpu_memory_total_mib is not None:
                gpu_actual += (
                    f"，显存 {snapshot.gpu_memory_used_mib / 1024:.1f}/"
                    f"{snapshot.gpu_memory_total_mib / 1024:.1f} GiB"
                )
        else:
            gpu_actual = "GPU：未启用或遥测不可用"
        gpu_target = hardware.get("gpu_target_percent", 0)
        prefix = "⚠ 内存已超过软上限；" if memory_over else ""
        self.resource_usage_label.setText(
            f"{prefix}整机实时 CPU {cpu_actual}（目标约 {cpu_target_text}）；"
            f"内存 {memory_actual}（软上限 {memory_limit_text}）；"
            f"{gpu_actual}（卸载强度 {float(gpu_target):.0f}%）。"
        )

    def _refresh_benchmark_status(self) -> None:
        if not self.project_root:
            return
        report = self.project_root / "reports" / "gromacs_benchmark.json"
        markdown = self.project_root / "reports" / "gromacs_benchmark.md"
        self.open_benchmark_button.setEnabled(markdown.is_file())
        self.open_md_plan_button.setEnabled(
            (self.project_root / "reports" / "md_execution_plan.md").is_file()
        )
        self.open_equilibration_button.setEnabled(
            (self.project_root / "reports" / "equilibration_report.html").is_file()
        )
        progress_path = self.project_root / "reports" / "gromacs_benchmark_progress.json"
        if progress_path.is_file():
            try:
                progress = json.loads(progress_path.read_text(encoding="utf-8"))
                if progress.get("status") == "RUNNING":
                    self.benchmark_status_label.setText(
                        f"性能测速：第 {progress.get('current')}/{progress.get('total')} 组；"
                        f"{progress.get('label')}；每组 {progress.get('steps')} 步。"
                    )
                    self.stage_label.setText(
                        f"正在快速测试 GROMACS 参数 {progress.get('current')}/"
                        f"{progress.get('total')}：{progress.get('label')}"
                    )
                    return
                if progress.get("status") == "THROUGHPUT":
                    self.benchmark_status_label.setText(
                        "性能测速：正在同时测试两个独立重复的总 ns/day；"
                        "显存占用率不参与评分。"
                    )
                    self.stage_label.setText("正在测试多重复并发总吞吐…")
                    return
                if progress.get("status") in {"FALLBACK", "SKIPPED_RESUME"}:
                    self.benchmark_status_label.setText(
                        "性能测速：" + str(progress.get("detail") or "已保留用户硬件设置。")
                    )
                    # A checkpoint continuation deliberately skips a new
                    # benchmark.  Keep the old report visible as a diagnostic,
                    # but never present its ns/day as the current live rate.
                    if progress.get("status") == "FALLBACK" or not report.is_file():
                        return
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
        if not report.is_file():
            hardware = self.active_config.get("hardware", {}) if self.active_config else {}
            if hardware.get("auto_benchmark", False):
                self.benchmark_status_label.setText(
                    "性能测速：将在 NPT 完成、生产期 TPR 生成后测试并自动采用最快参数。"
                )
            else:
                self.benchmark_status_label.setText("性能测速：本次已关闭。")
            return
        try:
            payload = json.loads(report.read_text(encoding="utf-8"))
            best = payload.get("best") or {}
            if not isinstance(best, dict) or not best.get("ns_per_day"):
                detail = str(
                    payload.get("detail")
                    or payload.get("selection_reason")
                    or "旧测速没有产生可复用的 ns/day"
                )
                self.benchmark_status_label.setText(
                    f"性能测速：{detail}；可参考已有 MD/NPT 历史速度诊断，"
                    "正式运行 ETA 将仅按实时进度校准。"
                )
                return
            recommended = dict(
                payload.get("recommended_hardware") or best.get("hardware") or {}
            )
            recommended.setdefault("benchmark_ns_per_day", best.get("ns_per_day"))
            recommended.setdefault(
                "benchmark_aggregate_ns_per_day",
                recommended.get("benchmark_ns_per_day"),
            )
            explicit_graphs = bool(
                self.active_config
                and self.active_config.get("hardware", {}).get("cuda_graphs", False)
            )
            recommended["cuda_graphs"] = explicit_graphs
            if self.active_config and isinstance(recommended, dict):
                self.active_config.setdefault("hardware", {}).update(recommended)
            command = " ".join(str(value) for value in best.get("command", []))
            estimate = best.get("estimated_production_hours")
            estimate_text = (
                f"；按该短测速度，所选生产期约 {format_wall_time(float(estimate) * 3600)}"
                if estimate is not None else ""
            )
            throughput_text = (
                f"；生产并发 {int(recommended.get('production_parallel_jobs', 1))}；"
                f"总吞吐 {float(recommended.get('benchmark_aggregate_ns_per_day', best['ns_per_day'])):.3f} ns/day"
                if isinstance(recommended, dict) else ""
            )
            assignment = recommended.get("gpu_task_assignment") if isinstance(recommended, dict) else None
            assignment_text = f"；任务映射 {assignment}" if assignment else ""
            graphs_enabled, graphs_reason = cuda_graphs_decision(
                recommended, dynamics=True,
            )
            graphs_text = (
                "；正式/续跑 CUDA Graphs 已启用"
                if graphs_enabled else
                f"；正式/续跑 CUDA Graphs 安全回退：{graphs_reason}"
                if explicit_graphs else ""
            )
            self.benchmark_status_label.setText(
                f"性能测速：最快 {float(best['ns_per_day']):.3f} ns/day；"
                f"MPI {recommended.get('mpi_ranks', best.get('mpi_ranks'))} × "
                f"OpenMP {recommended.get('openmp_threads', best.get('openmp_threads'))}；"
                f"{best.get('gpu_policy_label')}{throughput_text}{assignment_text}{graphs_text}"
                f"{estimate_text}。参数：{command}"
            )
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            self.benchmark_status_label.setText("性能测速：结果文件正在写入或无法读取。")

    @staticmethod
    def _throughput_eta(snapshot: SimulationProgress, config: dict) -> float | None:
        """Convert persisted benchmark throughput into a labelled diagnostic ETA."""
        hardware = config.get("hardware", {}) if isinstance(config, dict) else {}
        throughput = (
            hardware.get("benchmark_aggregate_ns_per_day")
            or hardware.get("benchmark_ns_per_day")
        )
        return estimate_remaining_from_throughput(
            snapshot.aggregate_completed_ps,
            snapshot.aggregate_total_ps,
            throughput,
        )

    def _historical_eta(self, snapshot: SimulationProgress) -> float | None:
        """Convert completed mdrun timing into a non-live diagnostic ETA."""
        if not self.project_root:
            return None
        throughput = collect_historical_throughput(self.project_root)
        if throughput is None:
            return None
        hardware = self.active_config.get("hardware", {}) if self.active_config else {}
        if snapshot.stage == "md":
            throughput *= max(1, int(hardware.get("production_parallel_jobs", 1)))
        return estimate_remaining_from_throughput(
            snapshot.aggregate_completed_ps,
            snapshot.aggregate_total_ps,
            throughput,
        )

    def _resolve_eta(self, scope: str, *candidates: float | None) -> float | None:
        """Keep the last usable ETA for non-live analysis status updates."""
        if self._last_eta_scope != scope:
            self._last_eta_scope = scope
            self._last_eta_seconds = None
        for candidate in candidates:
            if candidate is not None and candidate >= 0.0:
                self._last_eta_seconds = float(candidate)
                break
        return self._last_eta_seconds

    def _update_progress(self) -> None:
        if not self.project_root or not self.active_config:
            return
        # This is intentionally checked before interpreting simulation output:
        # a stop-request file and a parent exit code do not prove a safe stop.
        if self._render_safe_stop_runtime():
            return
        now = time.monotonic()
        elapsed = max(0.0, now - self.started_at)
        self._update_resource_usage()
        self._refresh_benchmark_status()
        if self.run_mode == "heme-prepare":
            self._update_heme_route_progress(elapsed)
            return
        try:
            current = collect_simulation_progress(self.project_root, self.active_config)
            snapshot, _ = reconcile_simulation_progress(
                self._last_progress_snapshot, current,
            )
            self._last_progress_snapshot = snapshot
        except OSError as exc:
            # Expected writer/share conflicts are returned as a structured
            # read status.  An OSError reaching the GUI is unexpected and
            # remains visible instead of being relabelled as a file lock.
            self.progress.setFormat("进度读取失败，等待重试")
            self.wall_time_label.setText(
                f"实际运行时间：{format_wall_time(elapsed)}；"
                f"进度读取失败，ETA 暂停校准：{exc}"
            )
            return
        except Exception as exc:
            self.wall_time_label.setText(
                f"实际运行时间：{format_wall_time(elapsed)}；"
                f"进度读取失败，ETA 暂停校准：{exc}"
            )
            return
        try:
            self.workflow_graph.refresh_runtime_state()
            if snapshot.stage:
                if snapshot.stage.startswith("em_restrained_"):
                    node_id = "em:restrained_" + snapshot.stage.rsplit("_", 1)[-1]
                elif snapshot.stage == "em":
                    node_id = "em"
                else:
                    node_id = f"{snapshot.stage}:r{snapshot.replica:03d}"
                store = WorkflowStore(self.project_root)
                state = store.read_state()
                if node_id in state.get("nodes", {}):
                    store.update_progress(
                        node_id, snapshot.stage_step,
                        max(1, snapshot.stage_total_steps), "steps",
                        detail=(
                            f"{snapshot.stage_label}: {snapshot.stage_step}/"
                            f"{snapshot.stage_total_steps} steps"
                        ),
                    )
        except Exception:
            # The legacy progress display remains available while a state file
            # is first being materialized or another process owns its lock.
            pass
        if not snapshot.has_simulation_log and not snapshot.simulation_complete:
            if getattr(self, "_progress_mode", None) != "prep":
                self.progress.setRange(0, 0)  # busy indicator, set once (not every tick)
                self._progress_mode = "prep"
            activity = collect_preparation_activity(self.project_root)
            if activity is None:
                self.stage_label.setText("正在准备结构、拓扑、溶剂盒和离子；CUDA mdrun 尚未开始。")
                stage_elapsed = None
                estimate_text = "当前准备步骤预计：等待命令信息"
                resource = "CPU/磁盘"
            else:
                resource = activity.resource
                stage_elapsed = (
                    max(0.0, time.time() - activity.started_at_epoch)
                    if activity.started_at_epoch is not None else None
                )
                self.stage_label.setText(
                    f"当前准备步骤：{activity.label}；主要使用 {resource}；MD 尚未开始。"
                )
                if (
                    stage_elapsed is not None
                    and activity.typical_min_seconds is not None
                    and activity.typical_max_seconds is not None
                ):
                    remaining_low = max(0.0, activity.typical_min_seconds - stage_elapsed)
                    remaining_high = max(0.0, activity.typical_max_seconds - stage_elapsed)
                    estimate_text = (
                        f"本步骤已用：{format_wall_time(stage_elapsed)}；参考剩余："
                        f"{format_wall_time(remaining_low)}–{format_wall_time(remaining_high)}"
                        "（典型范围，不能保证）"
                    )
                else:
                    estimate_text = "当前准备步骤预计：暂无法估算"
            self.physical_time_label.setText(
                "MD 已模拟物理时间：0 ps（0 秒）；当前仍在准备阶段。"
                + ("ACPYPE/Antechamber 不使用 GROMACS CUDA。" if resource == "CPU" else "")
            )
            self.wall_time_label.setText(
                f"任务总用时：{format_wall_time(elapsed)}；{estimate_text}"
            )
            return
        else:
            if getattr(self, "_progress_mode", None) != "run":
                self.progress.setRange(0, 1000)
                self._progress_mode = "run"
            overall_percent = snapshot.percent * 0.90
            analysis_eta = None
            analysis_stage_text = "正在逐重复分析和生成报告"
            if snapshot.simulation_complete:
                replicas = max(1, int(self.active_config.get("simulation", {}).get("replicas", 1)))
                if replicas > 1:
                    completed_analyses = sum(
                        1 for replica_index in range(1, replicas + 1)
                        if (
                            self.project_root / "analysis"
                            / f"replica_{replica_index:03d}" / "analysis_summary.json"
                        ).is_file()
                    )
                else:
                    completed_analyses = int(
                        (self.project_root / "analysis" / "analysis_summary.json").is_file()
                    )
                overall_percent = 90.0 + 9.0 * completed_analyses / replicas
                analysis_progress_path = (
                    self.project_root / "analysis" / "ensemble_progress.json"
                )
                if analysis_progress_path.is_file():
                    try:
                        analysis_progress = json.loads(
                            analysis_progress_path.read_text(encoding="utf-8")
                        )
                        current_replica = analysis_progress.get("current_replica")
                        if analysis_progress.get("phase") == "ensemble":
                            joint_percent = max(
                                0.0, min(100.0, float(analysis_progress.get("percent", 0) or 0))
                            )
                            overall_percent = 99.0 + joint_percent * 0.01
                            current_step = str(
                                analysis_progress.get("current_step") or "准备联合输入"
                            )
                            processed = int(
                                analysis_progress.get("replicas_processed", replicas) or 0
                            )
                            analysis_stage_text = (
                                f"联合分析 · {current_step} · 重复 {processed}/{replicas}"
                            )
                        elif current_replica is not None:
                            analysis_stage_text = (
                                f"正在分析重复 {int(current_replica)}/{replicas}"
                            )
                        elif analysis_progress.get("status") == "complete":
                            analysis_stage_text = "逐重复分析完成，正在生成总报告"
                        raw_eta = analysis_progress.get("estimated_remaining_seconds")
                        if raw_eta is not None:
                            analysis_eta = max(0.0, float(raw_eta))
                    except (OSError, ValueError, TypeError, json.JSONDecodeError):
                        pass
                try:
                    workflow_state = WorkflowStore(self.project_root).read_state()
                    report_state = workflow_state.get("nodes", {}).get("report", {}).get("status")
                    if report_state == "passed":
                        overall_percent = 100.0
                except Exception:
                    pass
            self.progress.setValue(max(0, min(1000, round(overall_percent * 10))))
            replica = f"，重复 {snapshot.replica}/{snapshot.replicas}" if snapshot.replicas > 1 else ""
            if snapshot.gpu_requested:
                gpu_text = (
                    "GPU 加速已由 mdrun 日志确认" if snapshot.gpu_confirmed is True else
                    "mdrun 日志显示 GPU 未启用" if snapshot.gpu_confirmed is False else
                    "已请求 GPU，等待 mdrun 日志确认"
                )
                if snapshot.gpu_summary:
                    gpu_text += f"（{snapshot.gpu_summary}）"
            else:
                gpu_text = "CPU 模式"
            if snapshot.gpu_summary:
                base_usage = self.resource_usage_label.text().rstrip("。；; ")
                task_summary = str(snapshot.gpu_summary).strip().strip("。；; ")
                self.resource_usage_label.setText(
                    f"{base_usage}；mdrun 实际任务映射：{task_summary}。"
                )
            if snapshot.simulation_complete:
                self.stage_label.setText(
                    f"动力学已完成；{analysis_stage_text}；总体 {overall_percent:.2f}%。"
                )
            else:
                self.stage_label.setText(
                    f"当前阶段：{snapshot.stage_label}{replica}；"
                    f"Step {snapshot.stage_step:,}/{snapshot.stage_total_steps:,}；"
                    f"动力学 {snapshot.percent:.2f}%；任务总体 {overall_percent:.2f}%；{gpu_text}"
                )
            if snapshot.simulation_complete:
                eta = self._resolve_eta(
                    "analysis",
                    analysis_eta,
                    0.0 if overall_percent >= 100.0 else None,
                )
                eta_scope_label = "分析预计剩余"
                eta_text = format_wall_time(eta)
                progress_diagnostic = ""
            else:
                eta_state = self._live_eta_tracker.update(snapshot, now=now)
                eta = eta_state.remaining_seconds
                if eta_state.phase == "calibrating":
                    eta_text = "正在校准"
                elif eta_state.phase == "stale":
                    eta_text = "进度暂不可读，正在重新校准"
                else:
                    eta_text = format_wall_time(eta)
                progress_diagnostic = format_live_progress_diagnostic(
                    snapshot, eta_state,
                )
                eta_scope_label = "MD 预计剩余"
            self.progress.setFormat(
                f"{overall_percent:.1f}% · {eta_scope_label} {eta_text}"
            )
        if snapshot.stage and not snapshot.stage.startswith("em"):
            current = (
                f"当前阶段 {format_physical_time(snapshot.stage_completed_ps)} / "
                f"{format_physical_time(snapshot.stage_total_ps)}"
            )
        elif snapshot.stage and snapshot.stage.startswith("em"):
            current = f"能量最小化 Step {snapshot.stage_step:,}/{snapshot.stage_total_steps:,}"
        else:
            current = "生产模拟已完成，正在分析轨迹并生成报告"
        aggregate = (
            f"；累计动力学采样 {format_physical_time(snapshot.aggregate_completed_ps)} / "
            f"{format_physical_time(snapshot.aggregate_total_ps)}"
        )
        self.physical_time_label.setText("MD 已模拟物理时间：" + current + aggregate)
        finish = (
            (datetime.now() + timedelta(seconds=eta)).strftime("%Y-%m-%d %H:%M")
            if eta is not None else "计算中"
        )
        self.wall_time_label.setText(
            f"任务总用时：{format_wall_time(elapsed)}；{eta_scope_label}：{eta_text}；"
            f"预计完成：{finish}"
            + (f"；{progress_diagnostic}" if progress_diagnostic else "")
        )

    def _update_heme_route_progress(self, elapsed: float) -> None:
        rows = collect_heme_route_progress(self.active_config or {})
        if not rows:
            self.progress.setRange(0, 0)
            self.progress.setFormat("血红素路线：正在建立状态文件")
            self.wall_time_label.setText(
                f"任务总用时：{format_wall_time(elapsed)}；预计剩余：正在读取路线状态"
            )
            return
        percent = sum(row.percent for row in rows) / len(rows)
        low_values = [row.eta_low_seconds for row in rows if row.eta_low_seconds is not None]
        high_values = [row.eta_high_seconds for row in rows if row.eta_high_seconds is not None]
        low = sum(low_values) if len(low_values) == len(rows) else None
        high = sum(high_values) if len(high_values) == len(rows) else None
        if low is not None and high is not None:
            self._last_eta_seconds = (low + high) / 2.0
            eta_text = f"{format_wall_time(low)}–{format_wall_time(high)}"
        elif self._last_eta_seconds is not None:
            eta_text = format_wall_time(self._last_eta_seconds) + "（沿用上次估算）"
        else:
            eta_text = "等待用户处理或环境恢复"
        self.progress.setRange(0, 1000)
        self.progress.setValue(max(0, min(1000, round(percent * 10))))
        self.progress.setFormat(f"{percent:.1f}% · 血红素路线预计剩余 {eta_text}")
        active = next((row for row in rows if row.percent < 100.0), rows[-1])
        self.stage_label.setText(
            f"血红素中心 {active.center_id}：{active.stage}；{active.detail}"
        )
        self.physical_time_label.setText(
            "参数化/准备进度：" + "；".join(
                f"{row.center_id} {row.route} {row.percent:.1f}%" for row in rows
            )
        )
        self.wall_time_label.setText(
            f"任务总用时：{format_wall_time(elapsed)}；血红素路线预计剩余：{eta_text}"
        )

    def _process_finished(self, code: int, _status=None) -> None:
        self._read_process_output()
        if not self._restart_pending_after_stop and self._defer_workflow_finish(
            lambda: self._process_finished(code, _status)
        ):
            return
        finished_mode = self.run_mode
        status_name = getattr(_status, "name", str(_status) if _status is not None else "unknown")
        self._append_preflight_gui_log(
            "process_finished",
            json.dumps({
                "mode": finished_mode,
                "exit_code": int(code),
                "exit_status": status_name,
                "stop_requested": bool(self._workflow_stop_requested),
            }, ensure_ascii=False),
        )
        if self._process_start_failed:
            self._workflow_stop_fallback.stop()
            self.progress_timer.stop()
            self.process = None
            self.stop_button.setEnabled(False)
            return
        safe_stop_confirmed = self._render_safe_stop_runtime()
        if self._restart_pending_after_stop:
            self.process = None
            self.stop_button.setEnabled(False)
            self.progress_timer.stop()
            self._restart_stop_poll.start()
            return
        self._workflow_stop_fallback.stop()
        self.progress_timer.stop()
        self.process = None
        self.stop_button.setEnabled(False)
        self.preflight_button.setEnabled(True)
        self.back_button.setEnabled(True)
        self.restart_button.setEnabled(bool(self.project_root and self.config_path and not self._restart_id))
        self._update_parameterization_action_state()
        if finished_mode == "project-environment":
            record_path = RUNTIME_PREFIX / "install" / "wsl-ligand-environment.json"
            cached = recent_wsl_ligand_environment(RUNTIME_PREFIX) if code == 0 else None
            if cached is not None and cached.ok:
                self.preflight_button.setEnabled(False)
                self.parameterize_button.setEnabled(False)
                self.back_button.setEnabled(False)
                self.stage_label.setText("配体环境安装并复测通过，正在继续原项目预检…")
                self.log.appendPlainText(
                    f"\n配体环境就绪：{cached.detail}\n正在自动继续预检。"
                )
                self._append_preflight_gui_log(
                    "ligand_environment_install_passed", cached.detail,
                )
                QTimer.singleShot(0, self._continue_preflight_after_environment)
                return
            detail = (
                f"配体环境安装/复测未通过（退出码 {code}）。\n"
                f"状态记录：{record_path}\n"
                "配置已保留；请查看上方安装日志，修复后重新点击预检。"
            )
            self.start_button.setEnabled(False)
            self.stage_label.setText("项目必需的配体环境尚未就绪；预检未启动。")
            self.log.appendPlainText("\n" + detail)
            self._append_preflight_gui_log("ligand_environment_install_failed", detail)
            QMessageBox.critical(self, "配体环境未就绪", detail)
            return
        if finished_mode == "heme-prepare" and code == 0:
            pending = self._pending_preflight_config
            if pending is None:
                self.stage_label.setText("血红素路线已完成，但没有可继续的项目配置。")
                self._restore_project_actions()
                return
            config_path, _saved_config = pending
            self.preflight_button.setEnabled(False)
            self.parameterize_button.setEnabled(False)
            self.back_button.setEnabled(False)
            self.stage_label.setText("血红素路线预处理通过，正在继续结构与 GROMACS 预检…")
            self._append_preflight_gui_log("heme_prepare_passed", str(config_path))
            QTimer.singleShot(0, lambda: self._launch_saved_preflight(config_path))
            return
        if safe_stop_confirmed:
            self._md_preflight_ticket = None
            self._queue_md_start_refresh()
            self.resume_current_button.setEnabled(
                bool(self.config_path and self.config_path.is_file())
            )
            self.stage_label.setText("已安全停止 · 可继续")
            self.log.appendPlainText(
                "\n任务已暂停。点击“从断点继续”即可复用已完成步骤并继续 MD/分析。"
            )
            self.progress.setFormat("已停止 · 可继续")
            return
        self.resume_current_button.setEnabled(False)
        if self.run_mode == "full":
            self._update_progress()
        self._refresh_benchmark_status()
        self._queue_md_start_refresh()
        if code == 0 and _status in (None, QProcess.NormalExit):
            if self.run_mode == "full":
                self.progress.setRange(0, 1000)
                self.progress.setValue(1000)
                self.stage_label.setText("模拟、分析和报告已全部完成。")
                self.open_report_button.setEnabled(
                    bool(self.project_root and (self.project_root / "reports" / "final_report.html").is_file())
                )
                self.analyze_md_button.setEnabled(bool(self._completed_md_project()))
                QMessageBox.information(self, "任务完成", "分子动力学模拟和分析已完成。")
            elif self.run_mode == "parameterize":
                self.start_button.setEnabled(False)
                self.stage_label.setText(
                    "导出与参数化完成；分离结构、电荷证据和拓扑位于 parameterization/run_XXX。"
                )
                QMessageBox.information(
                    self, "参数化完成",
                    "已逐一导出所选组分并生成非溶剂化拓扑。请在 "
                    "parameterization/run_XXX/structure 中检查分离结构与电荷证据，"
                    "在 topology 中检查拓扑。",
                )
            elif finished_mode == "validate":
                self._apply_measured_box_preview()
                if self._accept_md_preflight():
                    self.stage_label.setText("预检通过，请点击“开始完整模拟”。")
                else:
                    self.stage_label.setText("预检结果与当前输入或环境不匹配，请重新预检。")
        else:
            self.start_button.setEnabled(False)
            self.stage_label.setText(f"任务失败（退出码 {code}），请查看下方日志与错误报告。")
            report = (self.project_root / "reports" / "error_report.md") if self.project_root else None
            if report and report.is_file():
                self.log.appendPlainText(f"\n错误报告（含原因与修改建议）：{report}")
                if QMessageBox.question(
                    self, "任务失败",
                    "工作流未完成。已生成错误报告，包含可能原因与具体修改建议。现在打开吗？",
                ) == QMessageBox.Yes:
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
            else:
                QMessageBox.critical(self, "任务失败", "工作流未完成。请查看下方日志中的明确错误信息。")

    def _completed_md_project(self):
        from workflow.state_machine.store import WorkflowStore

        if self.project_root is None or self.has_active_workflow():
            return None
        try:
            store = WorkflowStore(self.project_root)
            graph = store.read_definition()
            state = store.read_state()
            production = [node.id for node in graph.nodes if node.kind == "production_md"]
            if production and all(state["nodes"][node]["status"] == "passed" for node in production):
                return self.project_root
        except (OSError, ValueError, KeyError, RuntimeError):
            pass
        return None

    def _request_md_analysis(self):
        if root := self._completed_md_project():
            self.analysis_requested.emit(root)

    def _accept_md_preflight(self) -> bool:
        dispatch, self._md_preflight_dispatch = self._md_preflight_dispatch, None
        if dispatch is None or self.project_root is None or self.active_config is None or self.config_path is None:
            return False
        try:
            current = self._md_preflight_identity(self.active_config, self.config_path)
            if dispatch != current or current[2] is None:
                fields = ("draft", "saved_config", "gromacs", "installation", "ligand_environment",
                          "validated_inputs", "runtime_variables")
                changed = [name for name, old, new in zip(fields, dispatch, current) if old != new]
                self._append_preflight_gui_log("validation_stale", ", ".join(changed) or "gromacs identity unavailable")
                return False
            config_dir = self.project_root / "config"
            result = json.loads((config_dir / "validation.json").read_text(encoding="utf-8"))
            environment = load_yaml(config_dir / "environment.yaml")
            checks = result.get("checks") or []
            names = {item["name"] for item in checks if item.get("status") == "PASS"}
            if not {"environment", "component_roles", "structure"}.issubset(names):
                return False
            if current[2] != executable_stamp(str(environment.get("gromacs_executable") or "")):
                self._append_preflight_gui_log("validation_stale", "gromacs report identity mismatch")
                return False
        except (OSError, ValueError, TypeError, KeyError, WorkflowError) as exc:
            self._append_preflight_gui_log("validation_stale", str(exc))
            return False
        self._md_preflight_ticket = current
        return True

    def _open_output(self) -> None:
        if self.project_root and self.project_root.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.project_root)))

    def has_active_workflow(self) -> bool:
        return bool(
            self._restart_thread is not None
            or self._pending_workflow_finish is not None
            or self._owned_process_error is not None
            or self._restart_pending_after_stop
            or (self._owned_workflow and self._owned_workflow.alive())
            or self.external_resume_active
            or (
                self.process is not None
                and self.process.state() != QProcess.NotRunning
            )
        )

    def _open_project_report(self) -> None:
        if not self.project_root:
            return
        report = self.project_root / "reports" / "final_report.html"
        if report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.information(self, "报告未生成", "最终报告会在模拟与分析完成后生成。")

    def _open_benchmark_report(self) -> None:
        if not self.project_root:
            return
        report = self.project_root / "reports" / "gromacs_benchmark.md"
        if report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.information(
                self, "测速尚未完成",
                "测速会在 NPT 完成并生成生产期 TPR 后运行。",
            )

    def _open_md_plan(self) -> None:
        if not self.project_root:
            return
        report = self.project_root / "reports" / "md_execution_plan.md"
        if report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.information(self, "计划尚未生成", "保存配置并完成预检后会生成 MD 执行计划。")

    def _open_equilibration_report(self) -> None:
        if not self.project_root:
            return
        report = self.project_root / "reports" / "equilibration_report.html"
        if report.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.information(self, "平衡诊断尚未生成", "完成 NPT 后会生成窗口比较和有效样本数报告。")


ANALYSIS_LABELS: dict[str, str] = {
    "rmsd": "RMSD（主链/Cα/配体）",
    "rmsf": "RMSF 涨落分析",
    "selected_residue_rmsd": "所选氨基酸 RMSD",
    "selected_residue_rmsf": "所选氨基酸 RMSF",
    "selected_residue_com": "所选氨基酸质心位移",
    "selected_residue_dihedrals": "所选氨基酸 φ、ψ、χ1–χ4 二面角",
    "gyration": "回转半径 Rg",
    "sasa": "溶剂可及表面积 SASA",
    "hbond": "受体–配体氢键",
    "distance": "受体–配体质心距离（COM）",
    "contacts": "最小距离 / 接触数",
    "secondary_structure": "二级结构（DSSP）",
    "pca": "PCA 主成分",
    "clustering": "构象聚类",
    "dccm": "动态互相关矩阵 DCCM",
    "residue_contact_matrix": "残基距离 / 接触矩阵",
    "free_energy_landscape": "自由能面（PC1/PC2）",
    "free_energy_basins": "自由能盆地（亚稳态）",
    "trajectory_animation": "整体轨迹动画 MP4（覆盖完整时间范围）",
    "big_thesis_plots": "大论文图",
}

SELECTED_RESIDUE_ANALYSIS_FLAGS: dict[str, str] = {
    "selected_residue_rmsd": "rmsd",
    "selected_residue_rmsf": "rmsf",
    "selected_residue_com": "com_displacement",
    "selected_residue_dihedrals": "dihedrals",
}
NO_INPUT_RESIDUE_STATUS = "请先添加输入文件或项目文件夹。"
NO_DATASET_RESIDUE_STATUS = "请先在组合列表中选择一套完整组合。"
NO_READY_DATASET_RESIDUE_STATUS = (
    "未发现完整可分析组合，请检查或重新添加输入文件/项目文件夹。"
)

SELECTED_RESIDUE_PLOT_SUFFIXES = frozenset(
    {".png", ".svg", ".pdf", ".tiff"}
)

BIG_THESIS_FLAG = "big_thesis_plots"
BIG_THESIS_SUBPROJECTS: dict[str, str] = {
    "standard_rmsd": "普通 RMSD",
    "standard_rmsf": "普通 RMSF",
    "selected_rmsd": "所选氨基酸 RMSD",
    "selected_rmsf": "所选氨基酸 RMSF",
}
BIG_THESIS_PLOT_SUFFIXES = frozenset(
    {".png", ".tiff", ".pdf", ".svg"}
)

ANALYSIS_PRESET_BUTTONS: list[tuple[str, str]] = [
    ("基础快速分析", "quick"), ("标准论文分析", "standard_paper"),
    ("酶催化分析", "enzyme"), ("蛋白–配体分析", "protein_ligand"),
    ("蛋白稳定性", "protein_stability"), ("完整结果（加速执行）", "all"),
]

ANALYSIS_CATEGORIES = (
    ("结构稳定性与构象", ("rmsd", "rmsf", "gyration", "secondary_structure", "sasa")),
    ("分子相互作用", ("hbond", "distance", "contacts", "residue_contact_matrix")),
    ("高级动力学与构象空间", ("pca", "dccm", "clustering", "free_energy_landscape", "free_energy_basins")),
    ("所选残基专题", tuple(SELECTED_RESIDUE_ANALYSIS_FLAGS)),
    ("可视化与论文输出", ("trajectory_animation", BIG_THESIS_FLAG)),
)


class ResponsiveAnalysisCheckGroup(QGroupBox):
    """Reflow analysis checkboxes without clipping at wide or short sizes."""

    def __init__(self, categories: list[tuple[str, list[QCheckBox]]]) -> None:
        super().__init__("勾选要运行的分析")
        self._columns = 0
        self._categories = []
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 14, 12, 12)
        for title, checks in categories:
            self._body.addWidget(ProjectPage._section(title))
            grid = QGridLayout()
            grid.setHorizontalSpacing(12)
            grid.setVerticalSpacing(5)
            self._body.addLayout(grid)
            self._categories.append((grid, checks))
            for check in checks:
                check.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                check.setToolTip(check.text())
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.reflow_for_width(1120)

    @staticmethod
    def columns_for_width(width: int) -> int:
        if width >= 1500:
            return 4
        if width >= 1040:
            return 3
        if width >= 680:
            return 2
        return 1

    def reflow_for_width(self, width: int) -> None:
        columns = self.columns_for_width(max(1, int(width)))
        if columns == self._columns:
            return
        self._columns = columns
        for grid, checks in self._categories:
            while grid.count():
                grid.takeAt(0)
            for index, check in enumerate(checks):
                grid.addWidget(check, index // columns, index % columns)
            for column in range(4):
                grid.setColumnStretch(column, 1 if column < columns else 0)
        self._body.activate()
        self.setMinimumHeight(self.sizeHint().height())
        self.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self.reflow_for_width(event.size().width())
        super().resizeEvent(event)


def _json_safe_analysis_value(value):
    """Return a deterministic JSON-safe copy of a worker summary value."""

    from dataclasses import asdict, is_dataclass
    from collections.abc import Mapping

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value):
        return _json_safe_analysis_value(asdict(value))
    if isinstance(value, Mapping):
        return {
            str(key): _json_safe_analysis_value(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_json_safe_analysis_value(child) for child in value]
    return str(value)


def _write_analysis_summary_atomic(
    output_dir: Path, summary: dict[str, object]
) -> Path:
    """Atomically replace the combined standalone-analysis summary."""

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "analysis_summary.json"
    from analysis.artifact_manifest import atomic_write_json

    atomic_write_json(summary_path, summary)
    return summary_path


def _finalize_combined_analysis_report(
    output_dir: Path,
    summary: dict[str, object],
    language: str,
) -> dict[str, object]:
    """Regenerate the combination report after optional plot stages finish."""

    from analysis.combined_publication import rebuild_combined_report

    safe = _json_safe_analysis_value(summary)
    if not isinstance(safe, dict):
        raise ValueError("最终分析摘要必须是对象。")
    return rebuild_combined_report(Path(output_dir), safe, language)


def _analysis_summary_items(
    summary: dict[str, object], key: str
) -> list[object]:
    """Read one list-like summary field without iterating strings by accident."""

    value = summary.get(key, [])
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"分析摘要字段 {key} 必须是列表或 null，实际为"
            f" {type(value).__name__}。"
        )
    return list(value)


def _without_previous_residue_stage(
    summary: dict[str, object]
) -> tuple[dict[str, object], bool]:
    """Remove a prior combined residue suffix from a cached standard summary."""

    clean = dict(summary)
    nested = clean.pop("selected_residues", None)
    if not isinstance(nested, dict):
        return clean, nested is not None
    prior_big = clean.get("big_thesis_plots")
    for parent_key, residue_key in (
        ("plots", "plot_paths"),
        ("csv_files", "csv_files"),
        ("warnings", "warnings"),
    ):
        aggregate = _analysis_summary_items(clean, parent_key)
        suffix = _analysis_summary_items(nested, residue_key)
        big_key = {
            "plots": "plot_paths",
            "warnings": "warnings",
        }.get(parent_key)
        trailing_big = (
            _analysis_summary_items(prior_big, big_key)
            if big_key is not None and isinstance(prior_big, dict)
            else []
        )
        core = aggregate
        if trailing_big and core[-len(trailing_big):] == trailing_big:
            core = core[:-len(trailing_big)]
        if suffix and core[-len(suffix):] == suffix:
            core = core[:-len(suffix)]
        aggregate = [*core, *trailing_big]
        clean[parent_key] = aggregate
    return clean, True


def _without_previous_big_thesis_stage(
    summary: dict[str, object]
) -> tuple[dict[str, object], bool]:
    """Remove the exact prior big-thesis plot suffix from an aggregate."""

    clean = dict(summary)
    nested = clean.pop("big_thesis_plots", None)
    if not isinstance(nested, dict):
        return clean, False
    for parent_key, nested_key in (
        ("plots", "plot_paths"),
        ("warnings", "warnings"),
    ):
        suffix = _analysis_summary_items(nested, nested_key)
        aggregate = _analysis_summary_items(clean, parent_key)
        if suffix and aggregate[-len(suffix):] == suffix:
            clean[parent_key] = aggregate[:-len(suffix)]
    return clean, True


class StandaloneAnalysisWorker(QObject):
    """Run standalone trajectory analysis off the GUI thread."""

    started = Signal()
    progress = Signal(str, float)
    timing = Signal(object)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, inputs, output_dir: Path, selection: list[str],
                 start_ns: float, end_ns: float | None, gmx: str,
                 language: str, animation_max_frames: int,
                 animation_fps: int, max_analysis_frames: int,
                 analysis_cpu_threads: int,
                 generate_complex_only: bool, *, residue_request=None,
                 big_thesis_request=None, big_thesis_only=False,
                 multimer_mode: bool = False,
                 aggregate_fingerprint: str | None = None,
                 rmsd_reference_mode: str = "first_analyzed_frame") -> None:
        super().__init__()
        self.inputs = deepcopy(inputs)
        self.output_dir = output_dir
        self.selection = selection
        self.start_ns = start_ns
        self.end_ns = end_ns
        self.gmx = gmx
        self.language = language
        self.animation_max_frames = int(animation_max_frames)
        self.animation_fps = int(animation_fps)
        self.max_analysis_frames = int(max_analysis_frames)
        self.analysis_cpu_threads = int(analysis_cpu_threads)
        self.generate_complex_only = bool(generate_complex_only)
        if rmsd_reference_mode not in ("first_analyzed_frame", "tpr"):
            raise ValueError("RMSD 参考构象必须是分析区间第一帧或 TPR。")
        self.rmsd_reference_mode = rmsd_reference_mode
        if type(multimer_mode) is not bool:
            raise ValueError("多聚体分析选项必须是布尔值。")
        self.multimer_mode = multimer_mode
        self.aggregate_fingerprint = (
            str(aggregate_fingerprint)
            if multimer_mode and aggregate_fingerprint is not None
            else None
        )
        self.residue_request = residue_request
        self.big_thesis_request = big_thesis_request
        self.big_thesis_only = bool(big_thesis_only)

    @Slot()
    def run(self) -> None:
        # The GUI uses this handshake to distinguish a slow GROMACS command
        # from a worker that never reached its thread event loop.
        self.started.emit()
        with strong_file_identity_scope(getattr(self, "identity_registry", None)):
            self._run_with_identity()

    def _run_with_identity(self) -> None:
        # Optional request validation must finish before diagnostics can write
        # into a root that may already contain protected publication evidence.
        optional_diagnostics_blocked = (
            self.residue_request is not None or self.big_thesis_request is not None
        )
        try:
            records = getattr(self, "frozen_input_records", ())
            if records:
                from analysis.resume import InputIdentity, inspect_input_records
                checks = inspect_input_records(tuple(InputIdentity(**record) for record in records))
                for check in checks:
                    if check.status != "exact":
                        code = "SELECTED_SOURCE_INPUT_MISSING" if check.status == "missing" else "INPUT_CHANGED_DURING_RUN"
                        raise RuntimeError(f"{code}: frozen {check.role}")
            from analysis.standalone import (
                AnalysisProgressRunner,
                estimate_analysis_command_count,
                estimate_analysis_operation_plan,
                run_standalone_analysis,
            )
            from analysis.big_thesis_plotting import run_big_thesis_plots
            from analysis.residue_workflow import run_selected_residue_workflow
            from analysis.trajectory import MULTIMER_PBC_PIPELINE
            from workflow.runner import CommandRunner
            from analysis.artifact_manifest import _no_links
            from analysis.combined_publication import (
                preflight_optional_publication, publish_combined_analysis,
            )
            from analysis.vmd_integration import VMD_SESSION_DIRNAME

            has_standard = bool(self.selection)
            has_residue = self.residue_request is not None
            has_big_thesis = self.big_thesis_request is not None
            if has_residue and (
                type(getattr(self.residue_request, "multimer_mode", None))
                is not bool
                or self.residue_request.multimer_mode != self.multimer_mode
            ):
                raise ValueError(
                    "普通分析与所选氨基酸分析的多聚体设置不一致；"
                    "已停止所有分析阶段，大论文图不会继续。"
                )
            if not has_standard and not has_residue and not has_big_thesis:
                # Preserve the established validation text for callers that
                # do not use the new optional stage.
                raise ValueError("至少选择一个普通分析或所选氨基酸分析项目。")
            optional_output_roots = []
            try:
                for request in (self.residue_request, self.big_thesis_request):
                    if request is None:
                        continue
                    request_root = Path(request.output_dir).absolute()
                    _no_links(request_root)
                    if ".." in request_root.parts or request_root.resolve() != self.output_dir.resolve():
                        raise ValueError("可选阶段必须使用与标准分析相同的输出目录。")
            except Exception:
                # Root safety rejection also forbids writes to protected logs.
                optional_diagnostics_blocked = True
                raise
            optional_diagnostics_blocked = False
            if has_residue:
                optional_output_roots.extend((
                    "selected_residues", VMD_SESSION_DIRNAME,
                    ".analysis_cache/vmd_commands", "logs",
                    ".autogmx-control/runtime.lock",
                ))
            if has_big_thesis:
                optional_output_roots.append("big_thesis_plots")
            weights = {
                "standard": 70.0 if has_standard else 0.0,
                "residue": 20.0 if has_residue else 0.0,
                "big": 10.0 if has_big_thesis else 0.0,
            }
            total_weight = sum(weights.values())
            starts: dict[str, float] = {}
            spans: dict[str, float] = {}
            cursor = 0.0
            for stage in ("standard", "residue", "big"):
                starts[stage] = cursor
                spans[stage] = 100.0 * weights[stage] / total_weight
                cursor += spans[stage]
            standard_start = starts["standard"]
            standard_span = spans["standard"]
            residue_start = starts["residue"]
            residue_span = spans["residue"]
            big_start = starts["big"]
            big_span = spans["big"]

            def mapped(percent: float, start: float, span: float) -> float:
                if percent < 0.0:
                    return -1.0
                return start + span * min(100.0, max(0.0, percent)) / 100.0

            if has_standard:
                estimated_commands = estimate_analysis_command_count(
                    self.inputs,
                    self.selection,
                    generate_complex_only=self.generate_complex_only,
                    multimer_mode=self.multimer_mode,
                )
                operation_plan = estimate_analysis_operation_plan(
                    self.inputs,
                    self.selection,
                    generate_complex_only=self.generate_complex_only,
                    multimer_mode=self.multimer_mode,
                )
                base_runner = CommandRunner(
                    self.output_dir / "logs",
                    stop_file=stop_request_path(self.output_dir, "analysis"),
                    resume=True,
                    checkpoint_dir=(
                        self.output_dir / ".analysis_cache" / "commands"
                    ),
                )
                runner = AnalysisProgressRunner(
                    base_runner,
                    estimated_commands,
                    lambda message, completed, total: self.progress.emit(
                        message,
                        mapped(
                            min(
                                80.0,
                                6.0
                                + 74.0
                                * min(completed, total)
                                / max(1, total),
                            ),
                            standard_start,
                            standard_span,
                        ),
                    ),
                    operation_plan=operation_plan,
                    timing=lambda payload: self.timing.emit(payload),
                )

                def phase_progress(message: str) -> None:
                    if message.startswith(
                        "生成覆盖完整时间范围的整体轨迹动画"
                    ):
                        runner.begin_postprocessing("animation")
                    elif message.startswith("绘图与导出 CSV"):
                        runner.begin_postprocessing("postprocess")
                    percent = analysis_phase_percent(message)
                    self.progress.emit(
                        message,
                        (
                            -1.0
                            if percent is None
                            else mapped(percent, standard_start, standard_span)
                        ),
                    )

                def animation_progress(
                    message: str, completed: int, total: int,
                ) -> None:
                    percent = min(
                        94.0,
                        82.0
                        + 12.0 * min(completed, total) / max(1, total),
                    )
                    self.progress.emit(
                        message, mapped(percent, standard_start, standard_span)
                    )

                summary = run_standalone_analysis(
                    self.inputs,
                    self.output_dir,
                    self.selection,
                    start_ns=self.start_ns,
                    end_ns=self.end_ns,
                    gmx=self.gmx,
                    language=self.language,
                    runner=runner,
                    progress=phase_progress,
                    animation_max_frames=self.animation_max_frames,
                    animation_fps=self.animation_fps,
                    animation_progress=animation_progress,
                    max_analysis_frames=self.max_analysis_frames,
                    analysis_cpu_threads=self.analysis_cpu_threads,
                    generate_complex_only=self.generate_complex_only,
                    multimer_mode=self.multimer_mode,
                    rmsd_reference_mode=self.rmsd_reference_mode,
                )
                safe_standard = _json_safe_analysis_value(summary)
                if not isinstance(safe_standard, dict):
                    raise ValueError("普通分析工作流返回的摘要必须是对象。")
                summary, removed_previous_residue = (
                    _without_previous_residue_stage(safe_standard)
                )
                summary, removed_previous_big_thesis = (
                    _without_previous_big_thesis_stage(summary)
                )
            else:
                self.output_dir.mkdir(parents=True, exist_ok=True)
                summary = {
                    "inputs": {},
                    "selected_analyses": [],
                    "time_range_ns": {
                        "start": self.start_ns,
                        "end": self.end_ns,
                    },
                    "plots": [],
                    "csv_files": [],
                    "warnings": [],
                    "multimer_mode": self.multimer_mode,
                    "aggregate_group": (
                        "Multimer_Aggregate" if self.multimer_mode else None
                    ),
                    "aggregate_fingerprint": self.aggregate_fingerprint,
                    "pbc_pipeline": (
                        MULTIMER_PBC_PIPELINE
                        if self.multimer_mode
                        else "whole -> effective-first-frame nojump -> mol-center -> Backbone rot+trans fit"
                    ),
                }
                removed_previous_residue = False
                removed_previous_big_thesis = False

            changed_optional_summary = (
                has_residue or has_big_thesis
                or removed_previous_residue or removed_previous_big_thesis
            )
            baseline = None
            if changed_optional_summary:
                if stop_requested(stop_request_path(self.output_dir, "analysis")):
                    raise WorkflowCancelled("Combined analysis publication cancelled")
                try:
                    baseline = preflight_optional_publication(
                        self.output_dir, has_standard=has_standard,
                        optional_output_roots=optional_output_roots,
                    )
                except Exception:
                    # Rejection may protect this same root's diagnostic log.
                    optional_diagnostics_blocked = True
                    raise

            if has_residue:
                analysis_stop_file = stop_request_path(
                    self.output_dir, "analysis"
                )
                residue_summary = run_selected_residue_workflow(
                    self.residue_request,
                    progress=lambda message, percent: self.progress.emit(
                        message, mapped(percent, residue_start, residue_span)
                    ),
                    cancelled=lambda: stop_requested(analysis_stop_file),
                    _stop_file=analysis_stop_file,
                )
                safe_residue = _json_safe_analysis_value(residue_summary)
                if not isinstance(safe_residue, dict):
                    raise ValueError("所选氨基酸工作流返回的摘要必须是对象。")
                safe_summary = _json_safe_analysis_value(summary)
                if not isinstance(safe_summary, dict):
                    raise ValueError("普通分析工作流返回的摘要必须是对象。")
                summary = dict(safe_summary)
                summary["selected_residues"] = safe_residue
                summary["plots"] = [
                    *[
                        value
                        for value in _analysis_summary_items(summary, "plots")
                        if value
                    ],
                    *[
                        value
                        for value in _analysis_summary_items(
                            safe_residue, "plot_paths"
                        )
                        if value
                    ],
                ]
                summary["csv_files"] = [
                    *[
                        value
                        for value in _analysis_summary_items(
                            summary, "csv_files"
                        )
                        if value
                    ],
                    *[
                        value
                        for value in _analysis_summary_items(
                            safe_residue, "csv_files"
                        )
                        if value
                    ],
                ]
                summary["warnings"] = [
                    *[
                        value
                        for value in _analysis_summary_items(
                            summary, "warnings"
                        )
                        if value is not None
                    ],
                    *[
                        value
                        for value in _analysis_summary_items(
                            safe_residue, "warnings"
                        )
                        if value is not None
                    ],
                ]
            if has_big_thesis:
                analysis_stop_file = stop_request_path(
                    self.output_dir, "analysis"
                )
                standard_sources: dict[str, list[Path]] = {
                    "rmsd": [],
                    "rmsf": [],
                }
                for raw in _analysis_summary_items(summary, "produced"):
                    raw_path = Path(str(raw)).expanduser()
                    path = (
                        raw_path
                        if raw_path.is_absolute()
                        else self.output_dir / raw_path
                    ).resolve(strict=False)
                    for metric in ("rmsd", "rmsf"):
                        metric_root = (
                            self.output_dir / "analysis" / metric
                        ).resolve(strict=False)
                        if (
                            path.suffix.lower() == ".xvg"
                            and path.is_relative_to(metric_root)
                        ):
                            standard_sources[metric].append(path)
                safe_big = run_big_thesis_plots(
                    self.big_thesis_request,
                    standard_sources={
                        key: tuple(dict.fromkeys(value))
                        for key, value in standard_sources.items()
                    },
                    progress=lambda message, percent: self.progress.emit(
                        message, mapped(percent, big_start, big_span)
                    ),
                    cancelled=lambda: stop_requested(analysis_stop_file),
                )
                safe_big = _json_safe_analysis_value(safe_big)
                if not isinstance(safe_big, dict):
                    raise ValueError("大论文图工作流返回的摘要必须是对象。")
                if safe_big.get("status") == "failed" and self.big_thesis_only:
                    raise ValueError("本次仅请求的大论文图全部生成失败。")
                summary = dict(_json_safe_analysis_value(summary))
                summary["big_thesis_plots"] = safe_big
                summary["plots"] = [
                    *[
                        value for value in _analysis_summary_items(summary, "plots")
                        if value
                    ],
                    *[
                        value
                        for value in _analysis_summary_items(safe_big, "plot_paths")
                        if value
                    ],
                ]
                summary["warnings"] = [
                    *[
                        value
                        for value in _analysis_summary_items(summary, "warnings")
                        if value is not None
                    ],
                    *[
                        value
                        for value in _analysis_summary_items(safe_big, "warnings")
                        if value is not None
                    ],
                ]

            if changed_optional_summary:
                summary_path = self.output_dir / "analysis_summary.json"
                summary["summary_json"] = str(summary_path.resolve())
                summary = dict(_json_safe_analysis_value(summary))
                if baseline is not None:
                    summary = publish_combined_analysis(
                        self.output_dir, summary, baseline=baseline,
                        language=self.language,
                        rebuild_report=has_big_thesis or removed_previous_big_thesis,
                        cancelled=lambda: stop_requested(stop_request_path(self.output_dir, "analysis")),
                    )
                else:
                    if has_big_thesis or removed_previous_big_thesis:
                        summary = _finalize_combined_analysis_report(
                            self.output_dir, summary, self.language,
                        )
                    (self.output_dir / ".analysis_cache/analysis_manifest.json").unlink(missing_ok=True)
                    _write_analysis_summary_atomic(self.output_dir, summary)
        except WorkflowCancelled as exc:
            self.cancelled.emit(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - surfaced to the user with diagnosis
            from analysis.failure_diagnostics import write_analysis_traceback

            if not optional_diagnostics_blocked:
                write_analysis_traceback(self.output_dir, exc)
            self.failed.emit(str(exc))
            return
        self.finished.emit(summary)


class BatchTerminalRelay(QObject):
    """Deliver one batch worker's terminal signals with frozen job identity.

    The relay lives with ``AnalysisPage`` in the GUI thread, so Qt queues the
    worker signal across threads while the generation/dataset values remain
    bound to the worker that produced them.  This avoids both unsafe lambdas
    and late signals being attributed to the next serial batch item.
    """

    def __init__(self, page, generation: int, dataset_id: str) -> None:
        super().__init__(page)
        self.page = page
        self.generation = int(generation)
        self.dataset_id = str(dataset_id)

    @Slot(object)
    def on_finished(self, summary: object) -> None:
        self.page._on_batch_item_done(
            summary, self.generation, self.dataset_id,
        )

    @Slot(str)
    def on_failed(self, message: str) -> None:
        self.page._on_batch_item_failed(
            message, self.generation, self.dataset_id,
        )

    @Slot(str)
    def on_cancelled(self, message: str) -> None:
        self.page._on_batch_item_cancelled(
            message, self.generation, self.dataset_id,
        )


@dataclass
class ComparisonStartup:
    """Ownership and failed-start latch for one comparison producer only."""

    generation: int
    kind: str
    cancel_event: threading.Event
    thread: object = None
    worker: object = None
    relay: object = None
    failure: str | None = None
    prior_publication: tuple | None = None
    execution_gate: threading.Event = field(default_factory=threading.Event)


class ComparisonTerminalRelay(QObject):
    """Freeze comparison generation while delivering worker signals on GUI thread."""

    def __init__(self, page, generation: int, startup=None) -> None:
        super().__init__(page)
        self.page = page
        self.generation = int(generation)
        self.startup = startup

    def _accepts(self) -> bool:
        task = self.startup
        return task is None or (
            self.page._comparison_startup is task
            and self.page._comparison_thread is task.thread
            and task.worker is (
                self.page._comparison_color_worker if task.kind == "color"
                else self.page._comparison_worker
            )
        )

    @Slot()
    def on_thread_finished(self) -> None:
        task = self.startup
        if task is not None:
            self.page._on_comparison_thread_finished(task.thread, task)

    @Slot(object)
    def on_finished(self, payload: object) -> None:
        if self._accepts():
            self.page._on_comparison_finished(payload, self.generation)

    @Slot()
    def on_started(self) -> None:
        if self._accepts():
            self.page._on_comparison_started(self.generation)

    @Slot(str, float)
    def on_progress(self, message: str, percent: float) -> None:
        if self._accepts():
            self.page._on_comparison_progress(message, percent, self.generation)

    @Slot(str)
    def on_failed(self, message: str) -> None:
        if self._accepts():
            self.page._on_comparison_failed(message, self.generation)

    @Slot(str)
    def on_cancelled(self, message: str) -> None:
        if self._accepts():
            self.page._on_comparison_cancelled(message, self.generation)


class VmdProbeWorker(QObject):
    """Discover and validate VMD without blocking the Qt event loop."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, preferred: str | None = None, *, strict: bool = False) -> None:
        super().__init__()
        self.preferred = preferred
        self.strict = bool(strict)

    @Slot()
    def run(self) -> None:
        try:
            from analysis.vmd_integration import (
                discover_vmd,
                validate_vmd_executable,
            )

            if self.strict and self.preferred:
                result = validate_vmd_executable(
                    self.preferred, source="用户手动选择",
                )
                if not result.validated:
                    raise ValueError(result.detail or "所选文件不是可用的 VMD。")
            else:
                result = discover_vmd(self.preferred)
        except Exception as exc:  # noqa: BLE001 - shown in the VMD status card
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class ResidueCatalogWorker(QObject):
    """Build one topology-backed residue catalog without touching GUI objects."""

    finished = Signal(str, int, object, object)
    failed = Signal(str, int, str)

    def __init__(
        self, topology: Path, generation: int, dataset_id: str = "",
    ) -> None:
        super().__init__()
        self.topology = Path(topology).expanduser().resolve()
        self.generation = int(generation)
        self.dataset_id = str(dataset_id)

    @Slot()
    def run(self) -> None:
        try:
            from analysis.residue_selection import build_residue_catalog

            version = topology_version(self.topology)
            before = _topology_content_fingerprint(self.topology)
            catalog = build_residue_catalog(self.topology)
            after = _topology_content_fingerprint(self.topology)
            if before != after or version != topology_version(self.topology):
                raise OSError("TPR 在读取残基目录期间发生变化，请重新刷新。")
        except Exception as exc:  # noqa: BLE001 - nonfatal catalog status
            self.failed.emit(self.dataset_id, self.generation, str(exc))
            return
        self.finished.emit(self.dataset_id, self.generation, TopologyCatalogIdentity(after, version), catalog)


class ResidueDynamicsWorker(QObject):
    """Translate Qt signals for one frozen selected-residue workflow.

    The pure workflow retains the user-facing progress stage
    ``正在分析所选氨基酸之间的距离、接触和氢键`` when interactions are enabled.
    """

    progress = Signal(str, float)
    referenceResolved = Signal(object)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(
        self,
        *,
        topology: Path,
        trajectory: Path,
        coordinates: Path | None,
        ligand_resnames: tuple[str, ...],
        catalog,
        selected_keys: tuple[str, ...],
        reference,
        topology_fingerprint: object,
        active_vmd_pid: int | None,
        active_vmd_mode: str | None,
        active_vmd_signature: str | None,
        active_vmd_manifest: Path | None,
        active_vmd_topology_fingerprint: object | None,
        analysis_output_dir: Path,
        gmx: str,
        multimer_mode: bool,
        detected_protein_chain_count: int | None,
        multimer_detection_source: str,
        analyze_interactions: bool,
        metrics: tuple[str, ...] | None = None,
        start_ns: float = 0.0,
        end_ns: float | None = None,
        max_analysis_frames: int = 0,
    ) -> None:
        super().__init__()
        self.topology = Path(topology).expanduser().resolve()
        self.trajectory = Path(trajectory).expanduser().resolve()
        self.coordinates = (
            Path(coordinates).expanduser().resolve() if coordinates is not None else None
        )
        self.ligand_resnames = tuple(str(item) for item in ligand_resnames)
        self.catalog = catalog
        self.selected_keys = tuple(str(item) for item in selected_keys)
        self.reference = reference
        self.topology_fingerprint = topology_fingerprint
        self.active_vmd_pid = active_vmd_pid
        self.active_vmd_mode = active_vmd_mode
        self.active_vmd_signature = active_vmd_signature
        self.active_vmd_manifest = (
            Path(active_vmd_manifest).expanduser().resolve()
            if active_vmd_manifest is not None else None
        )
        self.active_vmd_topology_fingerprint = active_vmd_topology_fingerprint
        self.analysis_output_dir = Path(analysis_output_dir).expanduser().resolve()
        self.gmx = str(gmx)
        if type(multimer_mode) is not bool:
            raise ValueError("多聚体分析选项必须是布尔值。")
        self.multimer_mode = multimer_mode
        self.detected_protein_chain_count = detected_protein_chain_count
        self.multimer_detection_source = str(multimer_detection_source)
        self.analyze_interactions = bool(analyze_interactions)
        self.metrics = (
            tuple(str(item) for item in metrics)
            if metrics is not None
            else None
        )
        self.start_ns = float(start_ns)
        self.end_ns = None if end_ns is None else float(end_ns)
        self.max_analysis_frames = int(max_analysis_frames)
        self._stop_file = stop_request_path(
            self.analysis_output_dir, "residue_dynamics"
        )

    def _cancelled(self) -> bool:
        return stop_requested(self._stop_file)

    def _scan_reference(self, viewing_trajectory: Path):
        """Compatibility hook for callers that override reference scanning."""

        from analysis.residue_dynamics import (
            RESIDUE_DYNAMICS_METRICS,
            ResidueDynamicsRequest,
        )
        from analysis.residue_workflow import _scan_reference

        request = ResidueDynamicsRequest(
            topology=self.topology,
            trajectory=viewing_trajectory,
            catalog=self.catalog,
            selected_keys=self.selected_keys,
            reference=self.reference,
            output_dir=self.analysis_output_dir / "selected_residues",
            metrics=(
                self.metrics
                if self.metrics is not None
                else RESIDUE_DYNAMICS_METRICS
            ),
            start_ns=self.start_ns,
            end_ns=self.end_ns,
            max_analysis_frames=self.max_analysis_frames,
            analyze_interactions=self.analyze_interactions,
        )
        return _scan_reference(
            self.topology,
            viewing_trajectory,
            request,
            cancelled=self._cancelled,
        )

    @Slot()
    def run(self) -> None:
        try:
            from analysis.residue_dynamics import RESIDUE_DYNAMICS_METRICS
            from analysis.residue_workflow import (
                SelectedResidueWorkflowRequest,
                run_selected_residue_workflow,
            )

            request = SelectedResidueWorkflowRequest(
                topology=self.topology,
                trajectory=self.trajectory,
                coordinates=self.coordinates,
                ligand_resnames=self.ligand_resnames,
                catalog=self.catalog,
                selected_keys=self.selected_keys,
                reference=self.reference,
                topology_fingerprint=self.topology_fingerprint,
                active_vmd_pid=self.active_vmd_pid,
                active_vmd_mode=self.active_vmd_mode,
                active_vmd_signature=self.active_vmd_signature,
                active_vmd_manifest=self.active_vmd_manifest,
                active_vmd_topology_fingerprint=(
                    self.active_vmd_topology_fingerprint
                ),
                output_dir=self.analysis_output_dir,
                gmx=self.gmx,
                multimer_mode=self.multimer_mode,
                detected_protein_chain_count=self.detected_protein_chain_count,
                multimer_detection_source=self.multimer_detection_source,
                metrics=(
                    self.metrics
                    if self.metrics is not None
                    else RESIDUE_DYNAMICS_METRICS
                ),
                start_ns=self.start_ns,
                end_ns=self.end_ns,
                max_analysis_frames=self.max_analysis_frames,
                analyze_interactions=self.analyze_interactions,
            )
            result = run_selected_residue_workflow(
                request,
                progress=lambda message, percent: self.progress.emit(
                    message, percent
                ),
                cancelled=self._cancelled,
                _process_alive=_process_is_alive,
                _reference_scanner=(
                    lambda _topology, viewing_trajectory, _request, **_kwargs:
                    self._scan_reference(viewing_trajectory)
                ),
                _reference_resolved=lambda resolved: self.referenceResolved.emit(
                    resolved
                ),
                _stop_file=self._stop_file,
            )
        except WorkflowCancelled as exc:
            self.cancelled.emit(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - user-facing worker boundary
            self.failed.emit(str(exc))
            return
        self.finished.emit(result)


class VmdSessionWorker(QObject):
    """Prepare a checkpointed full/raw trajectory session and launch VMD."""

    progress = Signal(str, float)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)

    def __init__(self, inputs, output_dir: Path, gmx: str, installation,
                 mode: str, viewer_frame_step: int,
                 viewer_frame_step_source: str,
                 viewer_show_solvent_and_ions: bool,
                 viewer_multimer_mode: bool,
                 detected_protein_chain_count: int | None,
                 multimer_detection_source: str,
                 viewer_residue_focus=None,
                 viewer_topology_fingerprint: object | None = None) -> None:
        super().__init__()
        self.inputs = inputs
        self.output_dir = Path(output_dir)
        self.gmx = gmx
        self.installation = installation
        self.mode = mode
        self.viewer_frame_step = int(viewer_frame_step)
        self.viewer_frame_step_source = str(viewer_frame_step_source)
        self.viewer_show_solvent_and_ions = bool(viewer_show_solvent_and_ions)
        self.viewer_multimer_mode = bool(viewer_multimer_mode)
        self.detected_protein_chain_count = detected_protein_chain_count
        self.multimer_detection_source = str(multimer_detection_source)
        self.viewer_residue_focus = viewer_residue_focus
        self.viewer_topology_fingerprint = viewer_topology_fingerprint

    @Slot()
    def run(self) -> None:
        try:
            from analysis.vmd_integration import (
                launch_vmd_session,
                prepare_vmd_session,
            )
            from workflow.runner import CommandRunner

            topology_before = _topology_content_fingerprint(
                Path(self.inputs.topology)
            )
            if (
                self.viewer_topology_fingerprint is not None
                and topology_before != self.viewer_topology_fingerprint
            ):
                raise ValueError(
                    "TPR 内容在 VMD 任务排队后发生变化；请刷新残基目录并重试。"
                )

            base_runner = CommandRunner(
                self.output_dir / "logs",
                stop_file=stop_request_path(self.output_dir, "vmd"),
                resume=True,
                checkpoint_dir=self.output_dir / ".analysis_cache" / "vmd_commands",
            )

            coordinate_export = int(
                self.inputs.coordinates is None
                or Path(self.inputs.coordinates).suffix.lower() != ".gro"
            )
            processed_commands = 5 if self.viewer_multimer_mode else 4
            estimated_commands = coordinate_export + (
                processed_commands if self.mode == "processed" else 1
            )
            worker = self

            class ProgressRunner:
                def __init__(self) -> None:
                    self.completed = 0

                def run(self, command, **kwargs):
                    argv = [str(item) for item in command]
                    operation = argv[1] if len(argv) > 1 else Path(argv[0]).name
                    worker.progress.emit(f"正在执行 GROMACS {operation}", -1.0)
                    result = base_runner.run(command, **kwargs)
                    self.completed += 1
                    worker.progress.emit(
                        f"GROMACS {operation} 已结束（{self.completed}/{estimated_commands}）",
                        min(92.0, 4.0 + 88.0 * self.completed / max(1, estimated_commands)),
                    )
                    return result

                def raise_if_cancelled(self) -> None:
                    base_runner.raise_if_cancelled()

            runner = ProgressRunner()

            def report(message: str, completed: int, total: int) -> None:
                self.progress.emit(message, -1.0)

            session = prepare_vmd_session(
                self.inputs,
                self.output_dir,
                gmx=self.gmx,
                runner=runner,
                installation=self.installation,
                progress=report,
                mode=self.mode,
                viewer_frame_step=self.viewer_frame_step,
                viewer_frame_step_source=self.viewer_frame_step_source,
                viewer_show_solvent_and_ions=self.viewer_show_solvent_and_ions,
                viewer_multimer_mode=self.viewer_multimer_mode,
                viewer_residue_focus=self.viewer_residue_focus,
                viewer_start_new_focus_controller=(
                    self.viewer_residue_focus is not None
                ),
                detected_protein_chain_count=self.detected_protein_chain_count,
                multimer_detection_source=self.multimer_detection_source,
            )
            topology_after = _topology_content_fingerprint(
                Path(self.inputs.topology)
            )
            if topology_after != topology_before:
                raise ValueError("TPR 内容在 VMD 会话准备期间发生变化。")
            self.progress.emit("正在启动 VMD 图形窗口", 97.0)
            launch = launch_vmd_session(self.installation, session)
            result = dict(session)
            result["launch"] = launch
            result["viewer_topology_fingerprint"] = topology_after
        except WorkflowCancelled as exc:
            self.cancelled.emit(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - surfaced with log paths
            self.failed.emit(str(exc))
            return
        self.progress.emit("VMD 已启动", 100.0)
        self.finished.emit(result)


@dataclass
class AnalysisDatasetDraft:
    """Uncommitted residue controls owned by one discovered dataset."""

    residue: ResidueFocusDraft = field(default_factory=ResidueFocusDraft)
    selected_residue_flags: tuple[str, ...] = ()
    catalog: ResidueCatalog | None = None
    topology_fingerprint: tuple[str, int, str] | None = None
    multimer_mode: bool = False
    detected_protein_chain_count: int | None = None
    multimer_detection_source: str = "unavailable"
    multimer_user_override: bool = False
    aggregate_fingerprint: str | None = None
    primary_ligand_resname: str | None = None


@dataclass(frozen=True)
class AnalysisBatchJob:
    """One fully validated, widget-independent dataset request."""

    dataset: AnalysisDataset
    inputs: object
    output_dir: Path
    standard_selection: tuple[str, ...]
    residue_request: object | None
    big_thesis_request: object | None
    big_thesis_only: bool
    details: dict[str, object]
    start_ns: float
    end_ns: float | None
    gmx: str
    language: str
    animation_max_frames: int
    animation_fps: int
    max_analysis_frames: int
    rmsd_reference_mode: str
    analysis_cpu_threads: int
    generate_complex_only: bool
    multimer_mode: bool = False
    detected_protein_chain_count: int | None = None
    multimer_detection_source: str = "unavailable"
    aggregate_fingerprint: str | None = None


@dataclass
class AnalysisLogRun:
    token: int
    root: Path
    tail: CommandLogTail | None = None
    live_path: Path | None = None
    finish_requested: bool = False
    cleanup_started: bool = False
    owned_lease: object | None = None
    worker_finished: bool = True
    presentation_finished: bool = False
    producer_threads: set[QThread] = field(default_factory=set)
    stopping_environment: QProcess | None = None
    message_id: int | None = None
    message_cursor: QTextCursor | None = None
    message_block: object | None = None
    message_block_state: int = -1
    message_offset: int = 0
    message_anchor: str = ""
    evicted_hint_notice_shown: bool = False
    deferred_file_messages: list[str] = field(default_factory=list)
    deferred_file_chars: int = 0
    destroyed_callback: object | None = None
    terminal_pending: bool = False
    terminal_state: str | None = None
    completion_job: object | None = None
    cleanup_error: str | None = None
    launch_recovery: object | None = None
    prepared_pair: object | None = None


def _release_destroyed_analysis_log_run(run: AnalysisLogRun | None) -> None:
    """Release only a finished worker's lease without touching destroyed widgets."""
    if run is None:
        return
    if run.launch_recovery is not None:
        run.launch_recovery.detach()
        return
    if run.prepared_pair is not None:
        worker, thread = run.prepared_pair
        if not (thread.isRunning() or thread.isFinished()):
            from shiboken6 import delete
            delete(worker)
        run.prepared_pair = None
    if run.completion_job is not None:
        run.completion_job.detach()
    if run.tail is not None:
        run.tail.close()
        run.tail = None
    run.message_cursor = None
    run.message_block = None
    run.deferred_file_messages.clear()
    run.deferred_file_chars = 0
    if run.stopping_environment is None and run.worker_finished and run.owned_lease is not None:
        try:
            run.owned_lease.close()
        except Exception as exc:
            run.cleanup_error = str(exc)
        else:
            run.owned_lease = None


class SingleFreezeTask(QObject):
    """GUI relay for exactly one first-freeze producer, not a success/exit alias."""

    def __init__(self, page, run):
        super().__init__(page)
        self.page = page
        self.run = run
        self.token = run.token
        self.thread = None
        self.worker = None
        self.cancel_event = threading.Event()
        self.execution_gate = threading.Event()
        self.native_exit = threading.Event()
        self.failure = None
        self.result = None
        self.terminal_received = False
        self.admitted = False
        self.disposed = False
        self.continuation_taken = False
        self.single_frame_decision = SingleFrameDecision()
        self.prepared = None

    def current(self):
        page = self.page
        return (not self.disposed and page._single_freeze_task is self
                and page._analysis_log_run is self.run and self.run.token == self.token
                and page._analysis_resume_io_thread is self.thread
                and page._analysis_resume_io_worker is self.worker)

    def from_worker(self):
        if not self.current():
            return False
        sender = self.sender()
        return (sender is self.worker
                and sender.property("autogmxAnalysisLogToken") == self.token
                and self.thread.property("autogmxAnalysisLogToken") == self.token)

    @Slot(str, float)
    def progress(self, message, percent):
        if self.from_worker() and self.admitted and self.failure is None:
            self.page._on_progress(message, percent)

    @Slot(object)
    def confirm_capability(self, profile):
        if (not self.from_worker() or not self.admitted or self.failure is not None
                or self.terminal_received or self.cancel_event.is_set()
                or self.single_frame_decision.ready.is_set()):
            return
        static_names = [name for name, decision in profile.decisions.items() if decision.runnable]
        blocked_names = [name for name, decision in profile.decisions.items() if not decision.runnable]
        message = (
            "当前分析区间仅包含 1 帧。动态统计分析不可用。\n\n"
            + "可运行的静态项目：" + ("、".join(static_names) or "无") + "\n"
            + "不适用的项目：" + ("、".join(blocked_names) or "无")
            + "\n\n是否仅运行可用的静态分析？"
        )
        accepted = QMessageBox.question(
            self.page, "轨迹能力检查：单帧静态结构", message,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes
        # A modal dialog can dispatch stop/close events before returning.
        if not self.current() or self.cancel_event.is_set():
            self.single_frame_decision.answer(False)
            return
        if not accepted:
            self.page._analysis_cancel_requested = True
        self.single_frame_decision.answer(accepted)

    @Slot(object)
    def succeeded(self, prepared):
        if not self.from_worker() or not self.admitted or self.failure is not None or self.terminal_received:
            return
        self.terminal_received = True
        if not isinstance(prepared, PreparedSingleAnalysis):
            self.page._fail_single_freeze(self, "冻结准备结果格式无效。")
            return
        request = prepared.request
        from analysis.resume import canonical_request_digest
        try:
            valid = (isinstance(request, dict) and request.get("output_dir") == str(self.run.root)
                     and isinstance(request.get("request_digest"), str)
                     and request["request_digest"] == canonical_request_digest(request)
                     and prepared.execution.execution_request == request
                     and prepared.execution.frozen_input_records == tuple(request.get("inputs", ())))
        except (AttributeError, TypeError, ValueError):
            valid = False
        if not valid:
            self.page._fail_single_freeze(self, "冻结请求格式或归属无效。")
            return
        self.result = request
        self.prepared = prepared

    @Slot(str)
    def failed(self, message):
        if not self.from_worker() or self.failure is not None or self.terminal_received:
            return
        self.terminal_received = True
        self.page._fail_single_freeze(self, message)

    @Slot()
    def exited(self):
        if self.current() and self.native_exit.is_set():
            self.page._single_freeze_finished(self)


class AnalysisPage(QWidget):
    """Standalone analysis: import external TPR/XTC/TRR/EDR and analyze without simulating."""

    def __init__(self, *, start_background_checks: bool = True) -> None:
        super().__init__()
        self._paths: list[Path] = []
        self._inputs = None
        self._updating_analysis_primary_ligand = False
        self._thread: QThread | None = None
        self._analysis_worker: StandaloneAnalysisWorker | None = None
        self._completion_validation_job = None
        self._analysis_resume_io_thread: QThread | None = None
        self._preparation_job = None
        self._preparation_ready = None
        self._preparation_outcome = None
        self._preparation_exited = False
        self._preparation_pair = None
        self._preparation_dialog = None
        self._preparation_error = None
        self._preparation_controls = None
        self._copy_preparation_jobs = set()
        self._analysis_resume_io_worker: AnalysisResumeIOWorker | None = None
        self._analysis_resume_cancel_event = None
        self._analysis_output_lease = None
        self._single_freeze_task = None
        self._single_admission_pending = False
        self._resume_preview_displaying = False
        self._single_control_states = None
        self._frozen_single_request: dict[str, object] | None = None
        self._prepared_single_execution = None
        self._single_freeze_snapshot: dict[str, object] | None = None
        self._analysis_env_continuation_generation = 0
        self._batch_terminal_relay: BatchTerminalRelay | None = None
        self._analysis_worker_has_started = False
        self._resume_scientific_controls_locked = False
        self._batch_jobs: tuple[AnalysisBatchJob, ...] = ()
        self._batch_jobs_by_id: dict[str, AnalysisBatchJob] = {}
        self._batch_state: AnalysisBatchState | None = None
        self._active_batch_job: AnalysisBatchJob | None = None
        self._batch_item_summary: dict[str, object] | None = None
        self._batch_item_details: dict[str, dict[str, object]] = {}
        self._batch_report: Path | None = None
        self._dataset_reports: dict[str, Path] = {}
        self._dataset_big_thesis_results: dict[
            str, dict[str, object]
        ] = {}
        self._batch_active = False
        self._batch_generation = 0
        self._active_batch_terminal = False
        self._completed_batch_records: tuple[object, ...] = ()
        self._completed_batch_state: AnalysisBatchState | None = None
        self._completed_batch_item_details = MappingProxyType({})
        self._completed_batch_jobs_by_id = MappingProxyType({})
        self._completed_dataset_reports = MappingProxyType({})
        self._completed_dataset_big_thesis_results = MappingProxyType({})
        self._completed_batch_report: Path | None = None
        self._completed_batch_root: Path | None = None
        self._pending_comparison_request: ComparisonRequest | None = None
        self._comparison_configuration_error: str | None = None
        self._comparison_non_start_reason_code: str | None = None
        self._comparison_thread: QThread | None = None
        self._comparison_worker: ComparisonWorker | None = None
        self._comparison_color_worker: ComparisonColorRerenderWorker | None = None
        self._comparison_rerender_colors: tuple[tuple[str, str], ...] = ()
        self._comparison_color_rerender_pending = False
        self._comparison_cancel_event = None
        self._comparison_generation = 0
        self._completed_comparison_report: Path | None = None
        self._completed_comparison_root: Path | None = None
        self._completed_comparison_results: tuple[object, ...] = ()
        self._comparison_status = "idle"
        self._comparison_terminal_seen = False
        self._comparison_startup: ComparisonStartup | None = None
        self._comparison_schedule_token = 0
        self._scheduled_comparison = None
        self._comparison_retry_queued = False
        self._closing = False
        self._analysis_refresh_timer = QTimer(self)
        self._analysis_refresh_timer.setSingleShot(True)
        self._analysis_refresh_timer.timeout.connect(self._apply_queued_analysis_refresh)
        self._comparison_datasets: dict[str, ComparisonDatasetResult] = {}
        self.destroyed.connect(self._on_analysis_page_destroyed)
        self._dataset_input_fingerprints: dict[str, dict[str, tuple[int, int]]] = {}
        self._discovery_reader = LatestAnalysisInputRead(self)
        self._analysis_input_error = ""
        self._comparison_batch_reader = LatestAnalysisInputRead(self)
        self._comparison_batch_reader.completed.connect(self._on_comparison_batch_read)
        self._imported_comparison_batch = None
        self._discovery_reader.completed.connect(self._on_dataset_discovery_read)
        self._topology_reader = LatestAnalysisInputRead(self)
        self._topology_reader.completed.connect(self._on_topology_discovery_read)
        self._restore_catalog_after_topology = False
        self._discovery_render_timer = QTimer(self)
        self._discovery_render_timer.setInterval(1)
        self._discovery_render_timer.timeout.connect(self._append_dataset_rows)
        self._checks: dict[str, QCheckBox] = {}
        self._analysis_env_process: QProcess | None = None
        self._analysis_env_control: tempfile.TemporaryDirectory | None = None
        self._analysis_env_ready: bool | None = None
        self._analysis_env_request_identity = None
        self._analysis_env_verified_identity = None
        self._analysis_environment_payload: dict = {}
        self._analysis_environment_record_stamp = None
        self._run_after_env_repair = False
        self._repair_after_env_check = False
        self._analysis_env_current_repair = False
        self._analysis_env_force_requested = False
        self._analysis_env_output_buffer = ""
        self._analysis_env_transcript: list[str] = []
        self._analysis_env_record_before: tuple[int, int] | None = None
        self._analysis_env_started_monotonic: float | None = None
        self._analysis_env_stage_text = ""
        self._analysis_started_monotonic: float | None = None
        self._analysis_progress_percent = 0.0
        self._analysis_progress_samples: list[tuple[float, float]] = []
        self._analysis_eta_snapshot: dict | None = None
        self._analysis_session_log: Path | None = None
        self._analysis_log_run: AnalysisLogRun | None = None
        self._analysis_log_token = 0
        self._analysis_cancel_requested = False
        self._vmd_installation = None
        self._vmd_probe_thread: QThread | None = None
        self._vmd_probe_worker: VmdProbeWorker | None = None
        self._vmd_thread: QThread | None = None
        self._vmd_worker: VmdSessionWorker | None = None
        self._vmd_started_monotonic: float | None = None
        self._vmd_progress_percent = 0.0
        self._vmd_pending_focus_controller = False
        self._vmd_session_dir: Path | None = None
        self._vmd_launch_log: Path | None = None
        self._vmd_protein_chain_detection = None
        self._updating_analysis_multimer_mode = False
        self._dataset_discovery: AnalysisDatasetDiscovery | None = None
        self._datasets_by_id: dict[str, AnalysisDataset] = {}
        self._dataset_drafts: dict[str, AnalysisDatasetDraft] = {}
        self._current_dataset_id: str | None = None
        self._catalog_request_dataset_id: str | None = None
        self._residue_catalog_generation = 0
        self._residue_catalog_thread: QThread | None = None
        self._residue_catalog_worker: ResidueCatalogWorker | None = None
        self._pending_residue_catalog: tuple[str, int, Path] | None = None
        self._residue_catalog = None
        self._residue_catalog_fingerprint: tuple[str, int, str] | None = None
        self._residue_catalog_topology: Path | None = None
        self._residue_dynamics_thread: QThread | None = None
        self._residue_dynamics_worker: ResidueDynamicsWorker | None = None
        self._residue_dynamics_output_dir: Path | None = None
        self._residue_dynamics_cancel_requested = False
        self._current_vmd_pid: int | None = None
        self._current_vmd_mode: str | None = None
        self._current_vmd_focus_controller = False
        self._current_vmd_focus_token: str | None = None
        self._current_vmd_topology_fingerprint: tuple[str, int, str] | None = None
        self._current_vmd_atom_count: int | None = None
        self._current_vmd_signature: str | None = None
        self._current_vmd_manifest: Path | None = None
        self._focus_ack_token: str | None = None
        self._focus_ack_revision: int | None = None
        self._focus_ack_expected_representations: int | None = None
        self._focus_ack_deadline = 0.0

        self._analysis_env_timer = QTimer(self)
        self._analysis_env_timer.setInterval(1000)
        self._analysis_env_timer.timeout.connect(self._update_analysis_environment_elapsed)
        self._analysis_eta_timer = QTimer(self)
        self._analysis_eta_timer.setInterval(1000)
        self._analysis_eta_timer.timeout.connect(self._update_analysis_timing)
        self._analysis_log_timer = QTimer(self)
        self._analysis_log_timer.setSingleShot(True)
        self._analysis_log_timer.setProperty("autogmxAnalysisLogToken", -1)
        self._analysis_log_timer.timeout.connect(self._refresh_analysis_command_log)
        self._vmd_eta_timer = QTimer(self)
        self._vmd_eta_timer.setInterval(1000)
        self._vmd_eta_timer.timeout.connect(self._update_vmd_timing)
        self._focus_ack_timer = QTimer(self)
        self._focus_ack_timer.setInterval(100)
        self._focus_ack_timer.timeout.connect(self._poll_focus_ack)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 10)
        outer.setSpacing(8)
        heading_row = QHBoxLayout()
        heading_row.addWidget(PageHeader("轨迹分析"), 1)
        tools = QToolButton()
        tools.setText("分析工具")
        tools.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(tools)
        for key, title in (
            ("residues", "残基专题"), ("comparison", "批量与比较"),
            ("vmd", "VMD 可视化"), ("environment", "分析环境"),
        ):
            menu.addAction(title, lambda target=key: self.open_workspace(target))
        tools.setMenu(menu)
        heading_row.addWidget(tools, alignment=Qt.AlignRight)
        outer.addLayout(heading_row)
        self.analysis_workspaces = WorkspaceTabs()
        inputs_layout = self.analysis_workspaces.add_workspace("inputs", "数据导入")
        metrics_layout = self.analysis_workspaces.add_workspace("metrics", "分析项目")
        residues_layout = self.analysis_workspaces.add_workspace("residues", "残基专题")
        execution_layout = self.analysis_workspaces.add_workspace("execution", "执行设置")
        comparison_layout = self.analysis_workspaces.add_workspace("comparison", "批量与比较")
        visualization_layout = self.analysis_workspaces.add_workspace("vmd", "可视化")
        run_layout = self.analysis_workspaces.add_workspace("run", "运行")
        results_layout = self.analysis_workspaces.add_workspace("results", "结果")
        environment_layout = self.analysis_workspaces.add_workspace("environment", "分析环境")
        self.analysis_steps = WorkflowNavigation(self.analysis_workspaces, (
            ("inputs", "数据导入"), ("metrics", "分析项目"), ("execution", "执行设置"),
            ("run", "运行"), ("results", "结果"),
        ))
        outer.addWidget(self.analysis_steps)
        self.analysis_context = QLabel()
        self.analysis_context.setObjectName("SectionHeader")
        self.analysis_context.setVisible(False)
        outer.addWidget(self.analysis_context)
        self.analysis_workspaces.currentChanged.connect(self._update_analysis_context_title)
        outer.addWidget(self.analysis_workspaces, 1)
        manual_only = QLabel(
            "隐私与性能说明：只有点击下方按钮并明确选择文件或项目文件夹后才会识别；"
            "不会自动扫描桌面、其他磁盘、历史项目或 WSL 文件系统。项目目录默认最多扫描 4 层。"
        )
        manual_only.setObjectName("Hint")
        manual_only.setWordWrap(True)
        inputs_layout.addWidget(manual_only)

        # The core analysis stack is installed with AutoGMX.  This compact
        # control also repairs upgraded/partially damaged private environments.
        analysis_env_group = QGroupBox("分析软件与环境")
        analysis_env_layout = QVBoxLayout(analysis_env_group)
        analysis_env_top = QHBoxLayout()
        self.analysis_env_status = QLabel("分析环境待检测")
        self.analysis_env_status.setWordWrap(True)
        self.check_analysis_env = check_analysis_env = QPushButton("重新检测")
        check_analysis_env.clicked.connect(self._check_analysis_environment)
        self.repair_analysis_env = QPushButton("下载 / 修复…")
        self.repair_analysis_env.clicked.connect(self._repair_analysis_environment)
        self.force_stop_analysis_env = QPushButton("强制停止")
        self.force_stop_analysis_env.setObjectName("Danger")
        self.force_stop_analysis_env.setEnabled(False)
        self.force_stop_analysis_env.setVisible(os.name == "nt")
        self.force_stop_analysis_env.setToolTip("立即停止当前分析环境检测或下载修复")
        self.force_stop_analysis_env.clicked.connect(self._force_stop_analysis_environment)
        analysis_env_top.addWidget(check_analysis_env)
        analysis_env_top.addWidget(self.repair_analysis_env)
        analysis_env_top.addWidget(self.force_stop_analysis_env)
        self.analysis_env_progress = QProgressBar()
        self.analysis_env_progress.setRange(0, 100)
        self.analysis_env_progress.setValue(0)
        self.analysis_env_progress.setFormat("等待环境操作")
        self.analysis_env_progress.setVisible(False)
        analysis_env_layout.addWidget(self.analysis_env_status)
        analysis_env_layout.addLayout(analysis_env_top)
        analysis_env_layout.addWidget(self.analysis_env_progress)
        self.analysis_env_failure_log = QPlainTextEdit(readOnly=True)
        self.analysis_env_failure_log.setObjectName("ErrorConsole")
        self.analysis_env_failure_log.setMaximumHeight(190)
        self.analysis_env_failure_log.setPlaceholderText(
            "环境检测或修复失败时，这里会显示退出码、缺失组件和最近的子进程输出。"
        )
        _tune_console(self.analysis_env_failure_log)
        self.analysis_env_failure_log.setVisible(False)
        analysis_env_log_actions = QHBoxLayout()
        self.toggle_analysis_env_log = QPushButton("收起失败日志")
        self.toggle_analysis_env_log.clicked.connect(
            self._toggle_analysis_environment_failure_log,
        )
        self.copy_analysis_env_log = QPushButton("复制失败日志")
        self.copy_analysis_env_log.clicked.connect(
            self._copy_analysis_environment_failure_log,
        )
        self.open_analysis_env_log = QPushButton("打开完整日志")
        self.open_analysis_env_log.clicked.connect(
            self._open_analysis_environment_log,
        )
        for button in (
            self.toggle_analysis_env_log,
            self.copy_analysis_env_log,
            self.open_analysis_env_log,
        ):
            button.setVisible(False)
            analysis_env_log_actions.addWidget(button)
        analysis_env_log_actions.addStretch(1)
        analysis_env_layout.addWidget(self.analysis_env_failure_log)
        analysis_env_layout.addLayout(analysis_env_log_actions)
        environment_layout.addWidget(analysis_env_group)

        # File selection.
        inputs_layout.addWidget(ProjectPage._section("选择 GROMACS 数据"))
        file_row = QHBoxLayout()
        pick_files = QPushButton("选择 / 修改单独文件…")
        pick_files.clicked.connect(self._select_files)
        pick_dir = QPushButton("选择 MD 项目文件夹…")
        pick_dir.setObjectName("Primary")
        pick_dir.clicked.connect(self._select_project_dir)
        self.clear_files_button = QPushButton("清空")
        self.clear_files_button.clicked.connect(self._clear_files)
        file_row.addWidget(pick_files)
        file_row.addWidget(pick_dir)
        file_row.addWidget(self.clear_files_button)
        file_row.addStretch(1)
        inputs_layout.addLayout(file_row)
        self.dataset_panel = AnalysisDatasetPanel()
        self.dataset_panel.currentDatasetChanged.connect(
            self._set_current_dataset
        )
        self.dataset_panel.checkedDatasetIdsChanged.connect(
            self._on_checked_dataset_ids_changed
        )
        inputs_layout.addWidget(self.dataset_panel)
        inputs_layout.addWidget(ProjectPage._section("当前数据详情"))
        self.comparison_panel = AnalysisComparisonPanel()
        self.comparison_panel.colorsChanged.connect(self._on_comparison_colors_changed)
        self.comparison_panel.runComparisonRequested.connect(self._run_manual_comparison)
        for signal in (
            self.comparison_panel.comparisonEnabledChanged,
            self.comparison_panel.referenceDatasetChanged,
            self.comparison_panel.checkedComparatorIdsChanged,
            self.comparison_panel.metricsChanged,
        ):
            signal.connect(self._update_manual_comparison_button)
        self.comparison_availability = QLabel()
        self.comparison_availability.setObjectName("Hint")
        self.comparison_availability.setWordWrap(True)
        comparison_layout.addWidget(ProjectPage._section("批量分析数据"))
        comparison_layout.addWidget(self.comparison_availability)
        choose_batch_data = QPushButton("前往数据导入，勾选批量数据集")
        choose_batch_data.clicked.connect(lambda: self.open_workspace("inputs"))
        self.import_comparison_batch = QPushButton("验证并载入已有批量结果…")
        self.import_comparison_batch.clicked.connect(self._choose_comparison_batch)
        comparison_layout.addLayout(ActionGrid(choose_batch_data, self.import_comparison_batch, columns=2))
        comparison_layout.addWidget(self.comparison_panel.run_comparison_button)
        comparison_layout.addWidget(self.comparison_panel)
        self.comparison_panel.hide()
        self.detected = QPlainTextEdit(readOnly=True)
        self.detected.setObjectName("Console")
        self.detected.setPlaceholderText("选择文件后，这里会显示识别到的拓扑、轨迹、能量、索引和配体残基名。")
        _tune_console(self.detected)
        self.detected.setMinimumHeight(110)
        self.detected.setMaximumHeight(150)
        inputs_layout.addWidget(self.detected)
        copy_details = QPushButton("复制识别详情")
        copy_details.setObjectName("Tertiary")
        copy_details.setEnabled(False)
        copy_details.clicked.connect(lambda: QApplication.clipboard().setText(self.detected.toPlainText()))
        self.detected.textChanged.connect(lambda: copy_details.setEnabled(bool(self.detected.toPlainText())))
        next_metrics = QPushButton("选择分析项目 →")
        next_metrics.clicked.connect(lambda: self.open_workspace("metrics"))
        inputs_layout.addLayout(ActionGrid(copy_details, next_metrics))
        primary_ligand_row = QFormLayout()
        self.analysis_primary_ligand = WheelSafeComboBox()
        self.analysis_primary_ligand.setEnabled(False)
        self.analysis_primary_ligand.setToolTip(
            "只决定传统 Ligand/Complex 分析中的主配体；"
            "多聚体聚合仍包含全部已识别配体。"
        )
        self.analysis_primary_ligand.currentIndexChanged.connect(
            self._analysis_primary_ligand_changed
        )
        primary_ligand_row.addRow(
            "主配体（用于 Complex）", self.analysis_primary_ligand,
        )
        inputs_layout.addLayout(primary_ligand_row)

        vmd_group = QGroupBox("完整轨迹与 VMD")
        self.vmd_group = vmd_group
        vmd_layout = QVBoxLayout(vmd_group)
        self.vmd_status = QLabel("VMD 待检测")
        self.vmd_status.setWordWrap(True)
        self.vmd_status.setObjectName("Subtitle")
        vmd_layout.addWidget(self.vmd_status)
        self.vmd_frame_step = WheelSafeSpinBox()
        self.vmd_frame_step.setRange(0, 10000)
        self.vmd_frame_step.setValue(0)
        self.vmd_frame_step.setSpecialValueText("自动（推荐）")
        self.vmd_frame_step.setToolTip(
            "只控制 VMD 显示多少帧；自动模式不会改变分析或原始轨迹。"
        )
        self.vmd_show_solvent_ions = QCheckBox("打开 VMD 时显示溶剂和离子")
        self.vmd_show_solvent_ions.setChecked(False)
        self.vmd_show_solvent_ions.setToolTip(
            "只改变初始显示，不减少轨迹文件或内存；可在 VMD 表示列表中再次切换。"
        )
        self.multimer_mode = QCheckBox(
            "多聚体分析与显示（全部蛋白链＋配体聚合）"
        )
        self.multimer_mode.setChecked(False)
        self.multimer_mode.setToolTip(
            "同一设置用于普通分析、所选氨基酸分析和 processed VMD："
            "按 whole → cluster(Multimer_Aggregate) → mol-center → rot+trans fit "
            "处理周期性边界；不增加链间约束，也不能单独证明多聚体保持结合。"
        )
        self.multimer_mode.toggled.connect(
            self._analysis_multimer_mode_toggled
        )
        # Read-only object alias for extensions written before 0.6.02.
        self.vmd_multimer_mode = self.multimer_mode
        self.vmd_multimer_status = QLabel("尚未检测蛋白链数量。")
        self.vmd_multimer_status.setObjectName("Hint")
        self.vmd_multimer_status.setWordWrap(True)
        vmd_layout.addWidget(ProjectPage._section("显示设置"))
        vmd_options = QFormLayout()
        vmd_options.addRow("VMD 加载步长", self.vmd_frame_step)
        vmd_options.addRow("初始显示", self.vmd_show_solvent_ions)
        vmd_options.addRow("体系类型", self.multimer_mode)
        vmd_options.addRow("", self.vmd_multimer_status)
        self.vmd_residue_mode = WheelSafeComboBox()
        self.vmd_residue_mode.addItem(
            "高亮选中残基，保留半透明蛋白背景", "context"
        )
        self.vmd_residue_mode.addItem(
            "蛋白仅显示选中残基（配体保留）", "selected_only"
        )
        vmd_options.addRow("残基显示", self.vmd_residue_mode)
        vmd_layout.addLayout(vmd_options)
        residue_vmd_actions = QHBoxLayout()
        self.apply_residue_to_vmd_button = QPushButton(
            "应用所选残基到当前 VMD"
        )
        self.apply_residue_to_vmd_button.clicked.connect(
            lambda: self._apply_residue_focus_to_current_vmd(
                self._selected_residue_snapshot_for_vmd()
            )
        )
        self.open_residue_vmd_button = QPushButton("按所选残基打开 VMD")
        self.open_residue_vmd_button.setObjectName("Secondary")
        self.open_residue_vmd_button.clicked.connect(
            lambda: self._open_vmd_with_residue_focus(
                self._selected_residue_snapshot_for_vmd()
            )
        )
        residue_vmd_actions.addWidget(self.apply_residue_to_vmd_button)
        residue_vmd_actions.addWidget(self.open_residue_vmd_button)
        residue_vmd_actions.addStretch(1)
        vmd_layout.addLayout(residue_vmd_actions)
        self.vmd_residue_status = QLabel(
            "尚未连接支持实时重点残基更新的 VMD 会话。"
        )
        self.vmd_residue_status.setObjectName("Hint")
        self.vmd_residue_status.setWordWrap(True)
        vmd_layout.addWidget(self.vmd_residue_status)
        self.prepare_vmd_button = QPushButton("准备完整轨迹并用 VMD 打开")
        self.prepare_vmd_button.setObjectName("Primary")
        self.prepare_vmd_button.clicked.connect(
            lambda: self._start_vmd_session("processed"),
        )
        self.open_raw_vmd_button = QPushButton("直接用 VMD 打开原始轨迹")
        self.open_raw_vmd_button.clicked.connect(
            lambda: self._start_vmd_session("raw"),
        )
        self.stop_vmd_button = QPushButton("停止准备")
        self.stop_vmd_button.setObjectName("Danger")
        self.stop_vmd_button.clicked.connect(self._stop_vmd_session)
        self.rescan_vmd_button = QPushButton("重新扫描 VMD")
        self.rescan_vmd_button.clicked.connect(self._scan_vmd)
        self.choose_vmd_button = QPushButton("手动选择 VMD…")
        self.choose_vmd_button.clicked.connect(self._choose_vmd_executable)
        self.download_vmd_button = QPushButton("打开 VMD 官方下载页")
        self.download_vmd_button.clicked.connect(self._open_vmd_download)
        self.open_vmd_session_button = QPushButton("打开会话目录")
        self.open_vmd_session_button.clicked.connect(self._open_vmd_session_dir)
        self.open_vmd_log_button = QPushButton("查看 VMD/转换日志")
        self.open_vmd_log_button.clicked.connect(self._open_vmd_launch_log)
        vmd_layout.insertWidget(1, ProjectPage._section("轨迹来源与会话"))
        vmd_layout.insertLayout(2, ActionGrid(
            self.prepare_vmd_button, self.open_raw_vmd_button,
            self.stop_vmd_button, self.open_vmd_session_button,
        ))
        vmd_layout.addWidget(ProjectPage._section("环境与诊断"))
        for tool in (self.download_vmd_button, self.open_vmd_log_button):
            tool.setObjectName("Tertiary")
        vmd_layout.addLayout(ActionGrid(
            self.rescan_vmd_button, self.choose_vmd_button,
            self.download_vmd_button, self.open_vmd_log_button,
        ))
        self.vmd_progress = QProgressBar()
        self.vmd_progress.setRange(0, 1000)
        self.vmd_progress.setValue(0)
        self.vmd_progress.setFormat("等待准备")
        self.vmd_progress.setVisible(False)
        self.vmd_timing = QLabel("VMD 轨迹尚未准备")
        self.vmd_timing.setObjectName("Hint")
        self.vmd_timing.setVisible(False)
        vmd_hint = QLabel(
            "自动模式会限制 VMD 内存占用；完整校正轨迹和科研分析仍保留全部帧。"
            "多帧轨迹会自动循环播放；显示选项只改变水和离子的初始可见性，"
            "不会从轨迹中移除原子，且可在 VMD 表示列表中随时切换。"
        )
        vmd_hint.setObjectName("Hint")
        vmd_hint.setWordWrap(True)
        vmd_layout.addWidget(self.vmd_progress)
        vmd_layout.addWidget(self.vmd_timing)
        vmd_layout.addWidget(vmd_hint)
        visualization_layout.addWidget(vmd_group)
        self.vmd_readiness = QLabel()
        self.vmd_readiness.setObjectName("Hint")
        self.vmd_readiness.setWordWrap(True)
        visualization_layout.addWidget(self.vmd_readiness)
        self.stop_vmd_button.setEnabled(False)
        self.open_vmd_session_button.setEnabled(False)
        self.open_vmd_log_button.setEnabled(False)
        self._update_vmd_buttons()

        # Each dataset owns this selector.  It remains deliberately separate
        # from VMD and follows input selection so a topology can drive it.
        residues_layout.addWidget(ProjectPage._section("残基与参考帧"))
        self.residue_focus_panel = ResidueFocusPanel()
        residues_layout.addWidget(self.residue_focus_panel)
        self.residue_focus_panel.catalog_status.setText(
            NO_INPUT_RESIDUE_STATUS
        )
        self.residue_analysis_status = QLabel(
            "尚未启动所选氨基酸数值分析。"
        )
        self.residue_analysis_status.setObjectName("Hint")
        self.residue_analysis_status.setWordWrap(True)
        residues_layout.addWidget(self.residue_analysis_status)
        residue_metrics = QPushButton("选择残基分析项目…")
        residue_metrics.clicked.connect(lambda: self.open_workspace("metrics"))
        residue_results = QPushButton("查看已生成的残基图…")
        residue_results.clicked.connect(lambda: self.open_workspace("results"))
        residues_layout.addLayout(ActionGrid(residue_metrics, residue_results))

        # Analysis selection.
        metrics_layout.addWidget(ProjectPage._section("分析预设"))
        self.preset_picker = WheelSafeComboBox()
        self.preset_picker.addItem("自定义", None)
        for label, preset in ANALYSIS_PRESET_BUTTONS:
            self.preset_picker.addItem(label, preset)
        self.preset_picker.currentIndexChanged.connect(self._apply_selected_analysis_preset)
        clear_selection = QPushButton("清空选择")
        clear_selection.clicked.connect(lambda: self._apply_preset(None))
        self.selected_analysis_count = QLabel()
        self.selected_analysis_count.setObjectName("Hint")
        preset_row = QHBoxLayout()
        preset_row.addWidget(self.preset_picker, 1)
        preset_row.addWidget(self.selected_analysis_count)
        preset_row.addWidget(clear_selection)
        metrics_layout.addLayout(preset_row)

        for flag, label in ANALYSIS_LABELS.items():
            check = QCheckBox(label)
            check.toggled.connect(self._update_analysis_selection_summary)
            self._checks[flag] = check
        self.analysis_checks_group = ResponsiveAnalysisCheckGroup([
            (title, [self._checks[flag] for flag in flags])
            for title, flags in ANALYSIS_CATEGORIES
        ])
        self._checks["rmsf"].setToolTip(
            "输出受体逐残基 RMSF；存在配体时，还会输出受体对齐后的配体"
            "逐原子位置 RMSF。"
        )
        metrics_layout.addWidget(self.analysis_checks_group)
        select_residues = QPushButton("配置残基与参考帧…")
        select_residues.setObjectName("Tertiary")
        select_residues.clicked.connect(lambda: self.open_workspace("residues"))
        next_settings = QPushButton("查看执行设置 →")
        next_settings.clicked.connect(lambda: self.open_workspace("execution"))
        metrics_layout.addLayout(ActionGrid(select_residues, next_settings))
        self._apply_preset("all")

        self.big_thesis_settings_group = QGroupBox("大论文图设置")
        big_thesis_layout = QGridLayout(self.big_thesis_settings_group)
        self.big_thesis_checks: dict[str, QCheckBox] = {}
        for index, (key, label) in enumerate(BIG_THESIS_SUBPROJECTS.items()):
            check = QCheckBox(label)
            check.setChecked(False)
            self.big_thesis_checks[key] = check
            big_thesis_layout.addWidget(check, index // 2, index % 2)
        big_thesis_layout.addWidget(QLabel("输出单位"), 2, 0)
        self.big_thesis_unit = WheelSafeComboBox()
        self.big_thesis_unit.addItem("Å", "angstrom")
        self.big_thesis_unit.addItem("nm", "nm")
        self.big_thesis_unit.addItem("Å 和 nm 各一套", "both")
        big_thesis_layout.addWidget(self.big_thesis_unit, 2, 1)
        big_thesis_layout.setColumnStretch(1, 1)
        self.big_thesis_settings_group.setEnabled(False)
        self._checks[BIG_THESIS_FLAG].toggled.connect(
            self.big_thesis_settings_group.setEnabled
        )
        metrics_layout.addWidget(self.big_thesis_settings_group)
        self.big_thesis_settings_group.setVisible(self._checks[BIG_THESIS_FLAG].isChecked())
        self._checks[BIG_THESIS_FLAG].toggled.connect(self.big_thesis_settings_group.setVisible)

        animation_settings = QWidget()
        animation_options = QGridLayout(animation_settings)
        animation_options.setContentsMargins(0, 0, 0, 0)
        animation_options.addWidget(QLabel("动画最大帧数"), 0, 0)
        self.animation_max_frames = WheelSafeSpinBox()
        self.animation_max_frames.setRange(24, 1200)
        self.animation_max_frames.setValue(180)
        self.animation_max_frames.setToolTip(
            "从完整轨迹等间隔取样；停止后已渲染帧会缓存，续算时直接复用。"
        )
        animation_options.addWidget(self.animation_max_frames, 0, 1)
        animation_options.addWidget(QLabel("帧率 (fps)"), 0, 2)
        self.animation_fps = WheelSafeSpinBox()
        self.animation_fps.setRange(5, 60)
        self.animation_fps.setValue(20)
        animation_options.addWidget(self.animation_fps, 0, 3)
        animation_hint = QLabel("使用随 AutoGMX 安装的私有 FFmpeg，不依赖系统 PATH。")
        animation_hint.setWordWrap(True)
        animation_options.addWidget(animation_hint, 1, 0, 1, 4)
        animation_options.setColumnStretch(3, 1)
        animation_section = QGroupBox("轨迹动画 MP4")
        animation_layout = QVBoxLayout(animation_section)
        animation_action = QPushButton("前往分析项目，勾选轨迹动画")
        animation_action.clicked.connect(lambda: self.open_workspace("metrics"))
        animation_layout.addWidget(animation_action, alignment=Qt.AlignLeft)
        animation_layout.addWidget(animation_settings)
        visualization_layout.addWidget(animation_section)
        animation_check = self._checks["trajectory_animation"]
        animation_check.toggled.connect(animation_settings.setVisible)
        animation_settings.setVisible(animation_check.isChecked())
        animation_check.toggled.connect(self.animation_max_frames.setEnabled)
        animation_check.toggled.connect(self.animation_fps.setEnabled)
        self.animation_max_frames.setEnabled(animation_check.isChecked())
        self.animation_fps.setEnabled(animation_check.isChecked())

        # Time range + output + run.
        execution_layout.addWidget(ProjectPage._section("时间范围与输出"))
        controls = QGridLayout()
        controls.addWidget(QLabel("起始 (ns)"), 0, 0)
        self.start_ns = WheelSafeDoubleSpinBox()
        self.start_ns.setRange(0.0, 1_000_000.0)
        self.start_ns.setValue(0.0)
        controls.addWidget(self.start_ns, 0, 1)
        self.use_end = QCheckBox("指定结束 (ns)")
        controls.addWidget(self.use_end, 0, 2)
        self.end_ns = WheelSafeDoubleSpinBox()
        self.end_ns.setRange(0.0, 1_000_000.0)
        self.end_ns.setEnabled(False)
        self.use_end.toggled.connect(self.end_ns.setEnabled)
        controls.addWidget(self.end_ns, 0, 3)
        self.report_language = WheelSafeComboBox(self)
        self.report_language.addItem("中文分析 + 中英双语图注", "zh")
        self.report_language.hide()
        controls.addWidget(QLabel("RMSD 参考构象"), 1, 0)
        self.rmsd_reference_mode = WheelSafeComboBox()
        self.rmsd_reference_mode.addItem("分析区间第一帧（推荐）", "first_analyzed_frame")
        self.rmsd_reference_mode.addItem("TPR 参考结构", "tpr")
        self.rmsd_reference_mode.setToolTip(
            "分析区间第一帧是时间窗经完整 PBC 重建和拟合后的第一帧，"
            "不是原始轨迹的第 0 帧；重型分析抽帧不改变此 RMSD 参考帧。"
            "TPR 模式使用 TPR 中的参考坐标。"
        )
        controls.addWidget(self.rmsd_reference_mode, 1, 1, 1, 3)
        controls.setColumnStretch(3, 1)
        execution_layout.addLayout(controls)

        performance_controls = QGridLayout()
        performance_controls.addWidget(QLabel("执行策略"), 0, 0)
        self.analysis_execution_profile = WheelSafeComboBox()
        self.analysis_execution_profile.addItem(
            "保留全部项目 · 重型分析平衡采样（推荐）", 5000,
        )
        self.analysis_execution_profile.addItem(
            "保留全部项目 · 重型分析超长轨迹采样", 2500,
        )
        self.analysis_execution_profile.addItem(
            "保留全部项目 · 重型分析全帧", 0,
        )
        self.analysis_execution_profile.addItem("自定义", None)
        self.analysis_execution_profile.setToolTip(
            "三种策略都保留勾选的全部项目和完整时间范围；仅 PCA、聚类、DCCM "
            "及由 PCA 派生的 FEL 使用重型采样轨迹。RMSD、RMSF、SASA、氢键、"
            "距离、接触与 mdmat 保持各自科学轨迹。PBC 重建先逐帧完成。"
        )
        performance_controls.addWidget(self.analysis_execution_profile, 0, 1, 1, 3)
        performance_controls.addWidget(QLabel("重型分析最多帧数"), 1, 0)
        self.max_analysis_frames = WheelSafeSpinBox()
        self.max_analysis_frames.setRange(0, 1_000_000)
        self.max_analysis_frames.setValue(5000)
        self.max_analysis_frames.setSpecialValueText("全部帧（最慢）")
        self.max_analysis_frames.setToolTip(
            "只限制 PCA、聚类、DCCM 的输入帧数及其 FEL 派生结果；不改变其他指标。"
            "先完整重建 PBC，再从拟合轨迹均匀抽帧；末端与最后采样帧最多相差一个步长。"
            "设为 0 时重型分析使用全部帧。"
        )
        performance_controls.addWidget(self.max_analysis_frames, 1, 1)
        performance_controls.addWidget(QLabel("分析 CPU 线程"), 1, 2)
        self.analysis_cpu_threads = WheelSafeSpinBox()
        self.analysis_cpu_threads.setRange(1, max(1, logical_cpu_count()))
        logical_cpus = max(1, logical_cpu_count())
        self.analysis_cpu_threads.setValue(
            max(1, min(logical_cpus, round(logical_cpus * 0.75)))
        )
        self.analysis_cpu_threads.setToolTip(
            "传给支持 OpenMP/线程选项的分析工具；部分 GROMACS 分析命令仍为单线程。"
        )
        performance_controls.addWidget(self.analysis_cpu_threads, 1, 3)
        self.generate_complex_only = QCheckBox("额外导出仅复合物轨迹")
        self.generate_complex_only.setChecked(False)
        self.generate_complex_only.setToolTip(
            "默认关闭以省去一次完整轨迹读写；仅在后续软件明确需要不含溶剂的 XTC 时开启。"
        )
        performance_controls.addWidget(self.generate_complex_only, 2, 0, 1, 2)
        performance_hint = QLabel(
            "分析工具主要使用 CPU；RMSD/RMSF/mindist 通常不会使用 CUDA GPU。"
        )
        performance_hint.setObjectName("Hint")
        performance_hint.setWordWrap(True)
        performance_controls.addWidget(performance_hint, 2, 2, 1, 2)
        performance_controls.setColumnStretch(1, 1)
        execution_layout.addLayout(performance_controls)
        self.analysis_execution_profile.currentIndexChanged.connect(
            self._analysis_execution_profile_changed
        )
        self.max_analysis_frames.valueChanged.connect(
            self._analysis_execution_frame_cap_changed
        )

        output_row = QHBoxLayout()
        self.output_label = QLabel()
        output_row.addWidget(self.output_label)
        self.output = QLineEdit()
        output_browse = QPushButton("浏览…")
        output_browse.clicked.connect(self._choose_output)
        output_row.addWidget(self.output, 1)
        output_row.addWidget(output_browse)
        execution_layout.addLayout(output_row)
        self.output.textChanged.connect(self._update_dataset_output_preview)
        self._refresh_output_mode_contract()
        execution_layout.addWidget(ProjectPage._section("本次分析摘要"))
        self.analysis_setup_summary = QLabel()
        self.analysis_setup_summary.setObjectName("LiveSummary")
        self.analysis_setup_summary.setTextFormat(Qt.PlainText)
        self.analysis_setup_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.analysis_setup_summary.setWordWrap(True)
        execution_layout.addWidget(self.analysis_setup_summary)
        execution_layout.addWidget(QLabel("多聚体流程由 VMD 页面中的共享设置控制。"))
        shared_multimer = QPushButton("查看共享多聚体设置…")
        shared_multimer.setObjectName("Tertiary")
        shared_multimer.clicked.connect(lambda: self.open_workspace("vmd"))
        execution_layout.addWidget(shared_multimer, alignment=Qt.AlignLeft)
        for signal in (
            self.dataset_panel.currentDatasetChanged, self.dataset_panel.checkedDatasetIdsChanged,
            self.start_ns.valueChanged, self.end_ns.valueChanged, self.use_end.toggled, self.max_analysis_frames.valueChanged,
            self.output.textChanged, self.multimer_mode.toggled,
            *(check.toggled for check in self._checks.values()),
        ):
            signal.connect(self._refresh_analysis_setup_summary)
        self._refresh_analysis_setup_summary()

        self.run_button = QPushButton("开始分析")
        self.run_button.setObjectName("Primary")
        self.run_button.clicked.connect(self._run)
        self.resume_analysis_button = QPushButton("续分析…")
        self.resume_analysis_button.clicked.connect(self._preview_existing_analysis)
        self.stop_analysis_button = QPushButton("安全停止并保留断点")
        self.stop_analysis_button.setObjectName("Danger")
        self.stop_analysis_button.setEnabled(False)
        self.stop_analysis_button.setToolTip(
            "停止当前 GROMACS 命令或动画渲染；已完成命令和动画帧会保留。"
        )
        self.stop_analysis_button.clicked.connect(self._stop_analysis)
        self.open_output_button = QPushButton("打开输出目录")
        self.open_output_button.setEnabled(False)
        self.open_output_button.clicked.connect(self._open_output)
        self.open_selected_residue_plots_button = QPushButton(
            "打开所选氨基酸图"
        )
        self.open_selected_residue_plots_button.setEnabled(False)
        self.open_selected_residue_plots_button.clicked.connect(
            self._open_selected_residue_plots
        )
        self.open_big_thesis_plots_button = QPushButton("打开大论文图")
        self.open_big_thesis_plots_button.setEnabled(False)
        self.open_big_thesis_plots_button.clicked.connect(
            self._open_big_thesis_plots
        )
        self.open_analysis_report_button = QPushButton("打开图文报告")
        self.open_analysis_report_button.setEnabled(False)
        self.open_analysis_report_button.clicked.connect(self._open_analysis_report)
        self.open_current_dataset_report_button = QPushButton("打开当前组合报告")
        self.open_current_dataset_report_button.setEnabled(False)
        self.open_current_dataset_report_button.clicked.connect(
            self._open_current_dataset_report
        )
        self.open_batch_report_button = QPushButton("打开批量汇总报告")
        self.open_batch_report_button.setEnabled(False)
        self.open_batch_report_button.clicked.connect(self._open_batch_report)
        self.open_comparison_report_button = QPushButton("打开比较报告")
        self.open_comparison_report_button.setEnabled(False)
        self.open_comparison_report_button.clicked.connect(self._open_comparison_report)
        self.open_analysis_failure_button = QPushButton("打开分析失败日志")
        self.open_analysis_failure_button.setVisible(False)
        self.open_analysis_failure_button.clicked.connect(
            self._open_analysis_failure_log,
        )
        self.open_analysis_runtime_log_button = QPushButton("打开运行日志")
        self.open_analysis_runtime_log_button.setVisible(False)
        self.open_analysis_runtime_log_button.clicked.connect(
            self._open_analysis_runtime_log,
        )
        self.copy_analysis_runtime_log_button = QPushButton("复制当前日志")
        self.copy_analysis_runtime_log_button.setVisible(False)
        self.copy_analysis_runtime_log_button.clicked.connect(
            self._copy_analysis_runtime_log,
        )
        self.analysis_readiness = QLabel()
        self.analysis_readiness.setObjectName("Hint")
        self.analysis_readiness.setTextFormat(Qt.PlainText)
        self.analysis_readiness.setWordWrap(True)
        outer.addWidget(self.analysis_readiness)
        analysis_environment_action = QPushButton("分析环境…")
        analysis_environment_action.clicked.connect(lambda: self.open_workspace("environment"))
        outer.addLayout(ActionGrid(
            self.run_button, self.resume_analysis_button, self.stop_analysis_button, analysis_environment_action,
            columns=4,
        ))
        self.run_button.clicked.connect(self._show_analysis_run_if_busy)
        results_layout.addWidget(ProjectPage._section("主要报告"))
        result_hint = QLabel("报告和图表生成后，对应入口才会启用。")
        result_hint.setObjectName("Hint")
        results_layout.addWidget(result_hint)
        self.open_analysis_report_button.setObjectName("Primary")
        results_layout.addLayout(ActionGrid(
            self.open_analysis_report_button, self.open_current_dataset_report_button,
        ))
        results_layout.addWidget(ProjectPage._section("批量与比较"))
        results_layout.addLayout(ActionGrid(self.open_batch_report_button, self.open_comparison_report_button))
        results_layout.addWidget(ProjectPage._section("专题图表"))
        results_layout.addLayout(ActionGrid(self.open_selected_residue_plots_button, self.open_big_thesis_plots_button))
        results_layout.addWidget(ProjectPage._section("文件与诊断"))
        logs = QPushButton("查看运行与失败日志")
        logs.setObjectName("Tertiary")
        logs.clicked.connect(lambda: self.open_workspace("run"))
        results_layout.addLayout(ActionGrid(self.open_output_button, logs))
        results_link = QPushButton("打开分析结果入口")
        results_link.clicked.connect(lambda: self.open_workspace("results"))
        comparison_layout.addWidget(results_link, alignment=Qt.AlignLeft)
        run_layout.addLayout(ActionGrid(
            self.open_analysis_failure_button, self.open_analysis_runtime_log_button,
            self.copy_analysis_runtime_log_button,
        ))
        self.big_thesis_result_status = QLabel("尚未生成大论文图。")
        self.big_thesis_result_status.setObjectName("Hint")
        results_layout.addWidget(self.big_thesis_result_status)

        self.stage_label = QLabel("就绪")
        self.stage_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("等待开始")
        self.progress.setVisible(False)
        self.analysis_timing = QLabel("分析尚未开始")
        self.analysis_timing.setObjectName("Subtitle")
        self.analysis_timing.setWordWrap(True)
        self.analysis_timing.setVisible(False)
        self.analysis_log_path_label = QLabel()
        self.analysis_log_path_label.setObjectName("Hint")
        self.analysis_log_path_label.setWordWrap(True)
        self.analysis_log_path_label.setVisible(False)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName("Console")
        self.log.setPlaceholderText("分析进度、结果与警告会显示在这里。")
        _tune_console(self.log)
        self.log.setMinimumHeight(160)
        analysis_status_panel = QWidget()
        analysis_status_layout = QVBoxLayout(analysis_status_panel)
        analysis_status_layout.setContentsMargins(0, 0, 0, 2)
        analysis_status_layout.addWidget(ProjectPage._section("当前分析任务"))
        analysis_status_layout.addWidget(self.stage_label)
        analysis_status_layout.addWidget(self.progress)
        analysis_status_layout.addWidget(self.analysis_timing)
        analysis_status_layout.addWidget(self.analysis_log_path_label)
        self.analysis_splitter = QSplitter(Qt.Vertical)
        self.analysis_splitter.setObjectName("AdjustablePanelSplitter")
        self.analysis_splitter.setChildrenCollapsible(False)
        self.analysis_splitter.setHandleWidth(10)
        self.analysis_splitter.addWidget(analysis_status_panel)
        self.analysis_splitter.addWidget(self.log)
        self.analysis_splitter.setSizes([120, 260])
        self.analysis_splitter.handle(1).setToolTip(
            "上下拖动：调整分析状态区与分析日志区的高度"
        )
        self._ui_settings = QSettings("AutoGMX", "AutoGMX")
        saved_analysis_splitter = self._ui_settings.value("ui/analysis_splitter_state")
        if isinstance(saved_analysis_splitter, QByteArray):
            self.analysis_splitter.restoreState(saved_analysis_splitter)
        self.analysis_splitter.splitterMoved.connect(
            lambda _position, _index: self._ui_settings.setValue(
                "ui/analysis_splitter_state", self.analysis_splitter.saveState(),
            )
        )
        run_layout.addWidget(self.analysis_splitter, 1)
        for layout in (inputs_layout, metrics_layout, residues_layout, execution_layout,
                       comparison_layout, visualization_layout, results_layout, environment_layout):
            layout.addStretch(1)
        self._update_manual_comparison_button()
        saved_workspace = self._ui_settings.value("ui/v18_analysis_workspace", "inputs")
        if isinstance(saved_workspace, str):
            self.open_workspace(saved_workspace)
        self._update_analysis_context_title()
        self.analysis_workspaces.currentChanged.connect(
            lambda _index: self._ui_settings.setValue(
                "ui/v18_analysis_workspace", self.analysis_workspaces.current_key(),
            )
        )
        for signal in (
            self.dataset_panel.checkedDatasetIdsChanged, self.dataset_panel.currentDatasetChanged,
            self.output.textChanged, self.start_ns.valueChanged, self.end_ns.valueChanged,
            self.use_end.toggled, self.residue_focus_panel.interaction_checkbox.toggled,
            self.analysis_workspaces.currentChanged,
            *(check.toggled for check in self._checks.values()),
        ):
            signal.connect(self._queue_analysis_start_refresh)
        self._refresh_analysis_start()
        if start_background_checks:
            for delay, check in ((400, self._check_analysis_environment), (700, self._scan_vmd)):
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(lambda action=check: self._run_startup_probe(action))
                timer.start(delay)

    def _update_analysis_context_title(self, _index: int = -1) -> None:
        key = self.analysis_workspaces.current_key()
        title = self.analysis_workspaces.tabText(self.analysis_workspaces.currentIndex())
        is_tool = key not in self.analysis_steps.steps
        self.analysis_context.setText(title if is_tool else "")
        self.analysis_context.setVisible(is_tool)
        if hasattr(self, "analysis_readiness"):
            show_analysis_start = key not in {"comparison", "vmd", "environment"}
            self.run_button.setVisible(show_analysis_start)
            self.analysis_readiness.setVisible(show_analysis_start)
        if hasattr(self, "analysis_setup_summary") and key == "execution":
            self._refresh_analysis_setup_summary()

    def _refresh_analysis_setup_summary(self, *_args) -> None:
        count = sum(check.isChecked() for check in self._checks.values())
        end = f"{self.end_ns.value():g} ns" if self.use_end.isChecked() else "轨迹结束"
        cap = self.max_analysis_frames.value()
        sampling = f"最多 {cap} 帧" if cap else "全部帧"
        details = []
        if self._dataset_discovery is not None:
            selected = [self._datasets_by_id[key] for key in self.dataset_panel.checked_dataset_ids()
                        if key in self._datasets_by_id]
            names = [dataset.label for dataset in selected]
            sources = [(dataset.label, dataset.inputs) for dataset in selected]
            output = self.output.text().strip() or "待选择"
        else:
            sources = [("手动输入", self._inputs)] if self._inputs is not None else []
            names = [Path(self._inputs.topology).name] if getattr(self._inputs, "topology", None) else []
            try:
                output = self.output.text().strip() or str(self._resolved_analysis_output_dir())
            except (OSError, ValueError):
                output = "待选择"
        for label, inputs in sources:
            rows = ((field.title(), getattr(inputs, field, None))
                    for field in ("topology", "trajectory", "coordinates", "energy"))
            details.append(label + "\n" + "\n".join(f"{key} {value or '—'}" for key, value in rows))
        selected_text = "、".join(names[:3]) if names else "尚未选择执行对象"
        if len(names) > 3:
            selected_text += f" 等 {len(names)} 套"
        self.analysis_setup_summary.setText(
            f"{selected_text} · 已选 {count} 项\n"
            f"时间范围 {self.start_ns.value():g} ns → {end} · 重型项目 {sampling}\n"
            f"输出目录 {output}"
        )
        self.analysis_setup_summary.setToolTip("\n\n".join(details))

    def _run_startup_probe(self, action) -> None:
        if self.window().isVisible() and not self._closing:
            action()

    # --- file handling ----------------------------------------------------
    def _set_analysis_multimer_checked(self, checked: bool) -> None:
        self._updating_analysis_multimer_mode = True
        previous = self.multimer_mode.blockSignals(True)
        try:
            self.multimer_mode.setChecked(bool(checked))
        finally:
            self.multimer_mode.blockSignals(previous)
            self._updating_analysis_multimer_mode = False

    def _populate_analysis_primary_ligand(
        self,
        inputs: object | None,
        preferred: str | None = None,
    ) -> None:
        ligands = tuple(dict.fromkeys(
            str(item).strip().upper()
            for item in getattr(inputs, "ligand_resnames", ())
            if str(item).strip()
        ))
        requested = str(
            preferred or getattr(inputs, "primary_ligand_resname", None) or ""
        ).strip().upper()
        if requested not in ligands:
            requested = ligands[0] if ligands else ""
        self._updating_analysis_primary_ligand = True
        previous = self.analysis_primary_ligand.blockSignals(True)
        try:
            self.analysis_primary_ligand.clear()
            if ligands:
                from .ligand_labels import ligand_display_labels

                labels = ligand_display_labels(inputs)
                for name in ligands:
                    label = labels.get(name, "原名未知")
                    self.analysis_primary_ligand.addItem(f"{label}（{name}）", name)
                    self.analysis_primary_ligand.setItemData(
                        self.analysis_primary_ligand.count() - 1,
                        f"原始组件：{label}；分析残基标识：{name}", Qt.ToolTipRole,
                    )
                self.analysis_primary_ligand.setCurrentIndex(
                    max(0, self.analysis_primary_ligand.findData(requested))
                )
                self.analysis_primary_ligand.setEnabled(True)
            else:
                self.analysis_primary_ligand.addItem("未检测到配体", None)
                self.analysis_primary_ligand.setEnabled(False)
        finally:
            self.analysis_primary_ligand.blockSignals(previous)
            self._updating_analysis_primary_ligand = False
        selected = (
            str(self.analysis_primary_ligand.currentData())
            if self.analysis_primary_ligand.currentData() is not None else None
        )
        if inputs is not None:
            setattr(inputs, "primary_ligand_resname", selected)

    @Slot(int)
    def _analysis_primary_ligand_changed(self, _index: int) -> None:
        if self._updating_analysis_primary_ligand:
            return
        dataset_id = self._current_dataset_id
        if not dataset_id or dataset_id not in self._datasets_by_id:
            return
        selected = self.analysis_primary_ligand.currentData()
        primary = str(selected) if selected is not None else None
        draft = self._dataset_drafts.setdefault(
            dataset_id, AnalysisDatasetDraft(),
        )
        draft.primary_ligand_resname = primary
        dataset = self._datasets_by_id[dataset_id]
        dataset.inputs.primary_ligand_resname = primary
        if self._inputs is not None:
            self._inputs.primary_ligand_resname = primary

    @Slot(bool)
    def _analysis_multimer_mode_toggled(self, checked: bool) -> None:
        if self._updating_analysis_multimer_mode:
            return
        dataset_id = self._current_dataset_id
        if not dataset_id or dataset_id not in self._datasets_by_id:
            return
        draft = self._dataset_drafts.setdefault(
            dataset_id, AnalysisDatasetDraft(),
        )
        draft.multimer_mode = bool(checked)
        draft.multimer_user_override = True
        draft.multimer_detection_source = "user"
        count = draft.detected_protein_chain_count
        count_text = "未知" if count is None else str(count)
        self.vmd_multimer_status.setText(
            f"检测蛋白链数={count_text}；用户已"
            f"{'开启' if checked else '关闭'}多聚体分析与显示。"
        )

    def _save_current_dataset_draft(self) -> None:
        dataset_id = self._current_dataset_id
        if not dataset_id or dataset_id not in self._datasets_by_id:
            return
        draft = self._dataset_drafts.setdefault(
            dataset_id, AnalysisDatasetDraft(),
        )
        draft.residue = self.residue_focus_panel.export_draft()
        draft.selected_residue_flags = tuple(
            flag
            for flag in SELECTED_RESIDUE_ANALYSIS_FLAGS
            if self._checks[flag].isChecked()
        )
        draft.catalog = self._residue_catalog
        draft.topology_fingerprint = self._residue_catalog_fingerprint
        draft.multimer_mode = self.multimer_mode.isChecked()
        selected = self.analysis_primary_ligand.currentData()
        draft.primary_ligand_resname = (
            str(selected) if selected is not None else None
        )
        if self._inputs is not None:
            self._inputs.primary_ligand_resname = draft.primary_ligand_resname

    def _set_selected_residue_flags(self, flags: tuple[str, ...]) -> None:
        selected = set(flags)
        for flag in SELECTED_RESIDUE_ANALYSIS_FLAGS:
            self._checks[flag].setChecked(flag in selected)

    def _clear_active_residue_catalog(self, status: str) -> None:
        self._residue_catalog = None
        self._residue_catalog_fingerprint = None
        self._residue_catalog_topology = None
        self.residue_focus_panel.clear_catalog()
        self.residue_focus_panel.catalog_status.setText(status)

    def _restore_current_dataset_draft(self, *, checked_fingerprint=None, verified=False) -> bool:
        dataset_id = self._current_dataset_id
        dataset = self._datasets_by_id.get(dataset_id or "")
        if dataset is None or not dataset.selectable:
            return False
        draft = self._dataset_drafts.setdefault(
            dataset.dataset_id, AnalysisDatasetDraft(),
        )
        topology = dataset.inputs.topology
        if (
            topology is None
            or draft.catalog is None
            or draft.topology_fingerprint is None
        ):
            return False
        current = checked_fingerprint
        if not verified:
            try:
                current = _topology_content_fingerprint(Path(topology))
            except OSError:
                return False
        if current != draft.topology_fingerprint:
            draft.residue = ResidueFocusDraft()
            draft.catalog = None
            draft.topology_fingerprint = None
            return False
        self._residue_catalog = draft.catalog
        self._residue_catalog_fingerprint = current
        self._residue_catalog_topology = Path(topology).expanduser().resolve()
        self.residue_focus_panel.set_catalog(draft.catalog)
        missing = self.residue_focus_panel.restore_draft(draft.residue)
        if missing:
            self._append_analysis_log(
                "当前组合中已忽略不存在的残基：" + ", ".join(missing)
            )
        return True

    @Slot(str)
    def _set_current_dataset(self, dataset_id: str | None) -> None:
        normalized = str(dataset_id or "")
        if normalized == self._current_dataset_id:
            return
        has_ready_dataset = bool(
            self._dataset_discovery is not None
            and self._dataset_discovery.ready_count
        )
        fallback_status = (
            NO_DATASET_RESIDUE_STATUS
            if has_ready_dataset
            else NO_READY_DATASET_RESIDUE_STATUS
        )
        self._save_current_dataset_draft()
        self._topology_reader.invalidate()
        self._restore_catalog_after_topology = False
        self._residue_catalog_generation += 1
        self._catalog_request_dataset_id = None
        self._current_dataset_id = normalized or None
        self._update_batch_report_buttons()
        self._inputs = None
        self._set_selected_residue_flags(())
        self._clear_active_residue_catalog(fallback_status)

        dataset = self._datasets_by_id.get(normalized)
        if dataset is None:
            self._vmd_protein_chain_detection = None
            self._set_analysis_multimer_checked(False)
            self.vmd_multimer_status.setText("尚未检测蛋白链数量。")
            self._populate_analysis_primary_ligand(None)
            self._update_vmd_buttons()
            self._update_batch_report_buttons()
            return
        if not dataset.selectable:
            detail = "；".join(dataset.reasons) or "输入不完整或有歧义"
            action = (
                "请选择一套完整组合。"
                if has_ready_dataset
                else "请检查或重新添加输入文件/项目文件夹。"
            )
            self.residue_focus_panel.catalog_status.setText(
                f"当前组合不可分析：{detail}。{action}"
            )
            self._refresh_multimer_detection()
            self._populate_analysis_primary_ligand(None)
            self._update_vmd_buttons()
            self._update_batch_report_buttons()
            return

        self._inputs = dataset.inputs
        draft = self._dataset_drafts.setdefault(
            dataset.dataset_id, AnalysisDatasetDraft(),
        )
        self._populate_analysis_primary_ligand(
            dataset.inputs, draft.primary_ligand_resname,
        )
        selected = self.analysis_primary_ligand.currentData()
        draft.primary_ligand_resname = str(selected) if selected is not None else None
        self._set_analysis_multimer_checked(draft.multimer_mode)
        self._set_selected_residue_flags(draft.selected_residue_flags)
        had_catalog = draft.catalog is not None and draft.topology_fingerprint is not None
        self._restore_catalog_after_topology = had_catalog
        self._refresh_multimer_detection()
        if self._restore_catalog_after_topology:
            if self._topology_reader.busy:
                self.residue_focus_panel.catalog_status.setText("正在后台校验 TPR 残基目录…")
            else:
                self._restore_catalog_after_topology = False
                if not self._restore_current_dataset_draft():
                    self._refresh_residue_catalog()
        elif not had_catalog:
            self._refresh_residue_catalog()
        self._update_vmd_buttons()
        self._update_batch_report_buttons()

    def _install_dataset_discovery(
        self, discovery: AnalysisDatasetDiscovery, *, fingerprints=None, incremental=False,
    ) -> None:
        self._cancel_comparison("输入重新扫描", invalidate=True)
        self._save_current_dataset_draft()
        self._topology_reader.invalidate()
        self._restore_catalog_after_topology = False
        self._discovery_render_timer.stop()
        previous_drafts = self._dataset_drafts
        self._dataset_discovery = discovery
        self._datasets_by_id = {
            item.dataset_id: item for item in discovery.datasets
        }
        self._dataset_input_fingerprints = fingerprints if fingerprints is not None else {
            item.dataset_id: dataset_input_fingerprints(item) for item in discovery.datasets
        }
        self._dataset_drafts = {
            dataset_id: previous_drafts.get(
                dataset_id, AnalysisDatasetDraft(),
            )
            for dataset_id in self._datasets_by_id
        }
        self._current_dataset_id = None
        self._inputs = None
        self._big_thesis_summary = None
        self._populate_analysis_primary_ligand(None)
        self._residue_catalog_generation += 1
        self._catalog_request_dataset_id = None
        self._pending_residue_catalog = None
        self._set_selected_residue_flags(())
        self._clear_active_residue_catalog(
            NO_DATASET_RESIDUE_STATUS
            if discovery.ready_count
            else NO_READY_DATASET_RESIDUE_STATUS
        )
        if incremental:
            self.dataset_panel.begin_discovery(discovery)
            self._discovery_render_timer.start()
        else:
            self.dataset_panel.set_discovery(discovery)
        self.comparison_panel.set_datasets(discovery.datasets)
        self.comparison_panel.setVisible(len(discovery.datasets) > 1)
        self._dataset_reports.clear()
        self._dataset_big_thesis_results.clear()
        self._batch_report = None
        self._completed_batch_records = ()
        self._completed_batch_state = None
        self._completed_batch_item_details = MappingProxyType({})
        self._completed_batch_jobs_by_id = MappingProxyType({})
        self._completed_dataset_reports = MappingProxyType({})
        self._completed_dataset_big_thesis_results = MappingProxyType({})
        self._completed_batch_report = None
        self._completed_batch_root = None
        self._completed_comparison_results = ()
        self._update_batch_report_buttons()
        self._refresh_output_mode_contract()

    def _clear_dataset_state(self) -> None:
        self._discovery_reader.invalidate()
        self._topology_reader.invalidate()
        self._restore_catalog_after_topology = False
        self._discovery_render_timer.stop()
        self.dataset_panel.tree.setEnabled(True)
        self._cancel_comparison("输入已清空", invalidate=True)
        self._dataset_discovery = None
        self._datasets_by_id.clear()
        self._dataset_drafts.clear()
        self._dataset_input_fingerprints.clear()
        self._dataset_reports.clear()
        self._dataset_big_thesis_results.clear()
        self._batch_report = None
        self._batch_active = False
        self._batch_generation += 1
        self._batch_jobs = ()
        self._batch_jobs_by_id.clear()
        self._batch_state = None
        self._active_batch_job = None
        self._active_batch_terminal = False
        self._completed_batch_records = ()
        self._completed_batch_state = None
        self._completed_batch_item_details = MappingProxyType({})
        self._completed_batch_jobs_by_id = MappingProxyType({})
        self._completed_dataset_reports = MappingProxyType({})
        self._completed_dataset_big_thesis_results = MappingProxyType({})
        self._completed_batch_report = None
        self._completed_batch_root = None
        self._completed_comparison_results = ()
        self._current_dataset_id = None
        self._inputs = None
        self._big_thesis_summary = None
        self._populate_analysis_primary_ligand(None)
        self._residue_catalog_generation += 1
        self._catalog_request_dataset_id = None
        self._pending_residue_catalog = None
        self._set_selected_residue_flags(())
        self.dataset_panel.clear()
        self.comparison_panel.set_datasets(())
        self.comparison_panel.hide()
        self.comparison_panel.set_checked_dataset_ids(())
        self._update_batch_report_buttons()
        self._refresh_output_mode_contract()
        self._clear_active_residue_catalog(
            NO_INPUT_RESIDUE_STATUS
        )

    @Slot(object)
    def _on_checked_dataset_ids_changed(self, ids: object) -> None:
        if self._imported_comparison_batch is not None:
            self._imported_comparison_batch = None
            self.comparison_panel.set_datasets(tuple(self._datasets_by_id.values()))
        self._comparison_batch_reader.invalidate()
        if hasattr(self, "import_comparison_batch"):
            self.import_comparison_batch.setEnabled(True)
        self.comparison_panel.set_checked_dataset_ids(tuple(str(v) for v in (ids or ())))
        self._update_manual_comparison_button()

    def _select_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "从这台电脑选择 GROMACS 文件", host_dialog_start(),
            "GROMACS 文件 (*.tpr *.xtc *.trr *.tng *.edr *.ndx *.gro *.pdb *.top *.itp *.mdp *.cpt *.log);;所有文件 (*)",
        )
        if files:
            self._paths.extend(Path(item) for item in files)
            self._refresh_detection()

    def _select_project_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "选择这台电脑上的项目目录", host_dialog_start(),
        )
        if directory:
            self._paths.append(Path(directory))
            self._refresh_detection()

    def _clear_files(self) -> None:
        if self._comparison_thread is not None:
            self._cancel_comparison("输入已清空")
        if (
            self._thread is not None
            or self._vmd_thread is not None
            or self._residue_dynamics_thread is not None
        ):
            QMessageBox.information(
                self,
                "任务正在运行",
                "请先等待当前分析/VMD 轨迹任务完成，或安全停止后再清空输入。",
            )
            return
        self._paths.clear()
        self._analysis_input_error = ""
        self._vmd_session_dir = None
        self._vmd_launch_log = None
        self._vmd_protein_chain_detection = None
        self._clear_dataset_state()
        self._clear_focus_ack_wait()
        self._reset_current_vmd_tracking()
        self.detected.clear()
        self._set_analysis_multimer_checked(False)
        self.vmd_multimer_status.setText("尚未检测蛋白链数量。")
        self.vmd_multimer_status.setToolTip("")
        self._update_vmd_buttons()

    def _refresh_detection(self, *, completed_md_project: Path | None = None) -> None:
        self._vmd_session_dir = None
        self._vmd_launch_log = None
        self.dataset_panel.tree.setEnabled(False)
        self.detected.setPlainText("正在后台扫描输入文件…")
        if completed_md_project is None:
            self._discovery_reader.submit(read_dataset_discovery, tuple(self._paths))
        else:
            self._discovery_reader.submit(read_completed_md_discovery, completed_md_project)
        self._queue_analysis_start_refresh()

    @Slot(object, str)
    def _on_dataset_discovery_read(self, result, error: str) -> None:
        if result is None:
            self._analysis_input_error = error or "无法验证所选输入。"
            self.detected.setPlainText("无法扫描输入文件：" + self._analysis_input_error)
            self._queue_analysis_start_refresh()
            if not self._discovery_render_timer.isActive():
                self.dataset_panel.tree.setEnabled(True)
            return
        self._analysis_input_error = ""
        self._install_dataset_discovery(
            result.discovery, fingerprints=result.fingerprints, incremental=True,
        )
        self.detected.setPlainText(result.text)
        self._refresh_multimer_detection()
        self._update_vmd_buttons()

    @Slot()
    def _append_dataset_rows(self) -> None:
        if self.dataset_panel.append_discovery_rows(12):
            self._discovery_render_timer.stop()
            if not self._discovery_reader.busy:
                self.dataset_panel.tree.setEnabled(True)

    def _input_read_pending(self) -> bool:
        return (self._discovery_reader.busy or self._discovery_render_timer.isActive()
                or self._topology_reader.busy)

    def _refresh_residue_catalog(self) -> None:
        """Queue at most one topology-only catalog read for the latest TPR."""
        self._residue_catalog_generation += 1
        generation = self._residue_catalog_generation
        dataset_id = self._current_dataset_id or ""
        self._clear_active_residue_catalog(
            "正在后台读取 TPR 蛋白残基目录…"
        )
        topology = getattr(self._inputs, "topology", None)
        if topology is None:
            self._pending_residue_catalog = None
            self._catalog_request_dataset_id = None
            self.residue_focus_panel.catalog_status.setText(
                NO_DATASET_RESIDUE_STATUS
            )
            return
        requested = Path(topology).expanduser().resolve()
        if self._residue_catalog_thread is not None:
            self._pending_residue_catalog = (
                dataset_id, generation, requested,
            )
            return
        self._start_residue_catalog_worker(
            dataset_id, generation, requested,
        )

    def _start_residue_catalog_worker(
        self, dataset_id: str, generation: int, topology: Path,
    ) -> None:
        thread = QThread(self)
        worker = ResidueCatalogWorker(topology, generation, dataset_id)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_residue_catalog_ready)
        worker.failed.connect(self._on_residue_catalog_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._residue_catalog_finished)
        self._residue_catalog_thread = thread
        self._residue_catalog_worker = worker
        self._catalog_request_dataset_id = dataset_id
        self._set_analysis_busy()
        thread.start()

    @Slot(str, int, object, object)
    @Slot(int, object, object)
    def _on_residue_catalog_ready(
        self,
        dataset_id_or_generation: str | int,
        generation_or_fingerprint: int | object,
        fingerprint_or_catalog: object,
        catalog: object = None,
    ) -> None:
        legacy_result = not isinstance(dataset_id_or_generation, str)
        if legacy_result and (
            self._dataset_discovery is not None
            or bool(self._datasets_by_id)
            or self._current_dataset_id is not None
        ):
            return
        if legacy_result:
            dataset_id = self._current_dataset_id or ""
            generation = int(dataset_id_or_generation)
            fingerprint = generation_or_fingerprint
            catalog = fingerprint_or_catalog
        else:
            dataset_id = dataset_id_or_generation
            generation = int(generation_or_fingerprint)
            fingerprint = fingerprint_or_catalog
        if int(generation) != self._residue_catalog_generation:
            return
        if not legacy_result and (
            dataset_id != (self._current_dataset_id or "")
            or dataset_id != self._catalog_request_dataset_id
        ):
            return
        topology = getattr(self._inputs, "topology", None)
        if topology is None:
            return
        try:
            if isinstance(fingerprint, TopologyCatalogIdentity):
                if fingerprint.version != topology_version(Path(topology)):
                    self.residue_focus_panel.catalog_status.setText(
                        "TPR 内容已变化，已忽略过期残基目录；请重新选择或刷新输入。"
                    )
                    return
                current = fingerprint.fingerprint
                fingerprint = current
            else:
                current = _topology_content_fingerprint(Path(topology))
        except OSError as exc:
            self.residue_focus_panel.catalog_status.setText(
                f"TPR 残基目录校验失败：{exc}"
            )
            return
        if fingerprint != current:
            self.residue_focus_panel.catalog_status.setText(
                "TPR 内容已变化，已忽略过期残基目录；请重新选择或刷新输入。"
            )
            return
        if not isinstance(catalog, ResidueCatalog):
            self.residue_focus_panel.catalog_status.setText("残基目录结果类型无效。")
            return
        self._residue_catalog = catalog
        self._residue_catalog_fingerprint = current
        self._residue_catalog_topology = Path(topology).expanduser().resolve()
        self.residue_focus_panel.set_catalog(catalog)
        draft = self._dataset_drafts.get(dataset_id)
        if draft is not None:
            draft.catalog = catalog
            draft.topology_fingerprint = current
            self.residue_focus_panel.restore_draft(draft.residue)
        if catalog.warning:
            self._append_analysis_log(f"重点残基目录提示：{catalog.warning}")

    @Slot(str, int, str)
    @Slot(int, str)
    def _on_residue_catalog_failed(
        self,
        dataset_id_or_generation: str | int,
        generation_or_message: int | str,
        message: str | None = None,
    ) -> None:
        legacy_result = not isinstance(dataset_id_or_generation, str)
        if legacy_result and (
            self._dataset_discovery is not None
            or bool(self._datasets_by_id)
            or self._current_dataset_id is not None
        ):
            return
        if legacy_result:
            dataset_id = self._current_dataset_id or ""
            generation = int(dataset_id_or_generation)
            message = str(generation_or_message)
        else:
            dataset_id = dataset_id_or_generation
            generation = int(generation_or_message)
            message = str(message or "未知错误")
        if int(generation) != self._residue_catalog_generation:
            return
        if not legacy_result and (
            dataset_id != (self._current_dataset_id or "")
            or dataset_id != self._catalog_request_dataset_id
        ):
            return
        self._residue_catalog = None
        self._residue_catalog_fingerprint = None
        self.residue_focus_panel.catalog_status.setText(
            f"未能读取重点残基目录：{message}。普通分析不受影响。"
        )
        self._append_analysis_log(f"重点残基目录不可用（非阻断）：{message}")

    def _residue_catalog_finished(self) -> None:
        self._residue_catalog_thread = None
        self._residue_catalog_worker = None
        pending = self._pending_residue_catalog
        self._pending_residue_catalog = None
        if (
            pending is not None
            and pending[0] == (self._current_dataset_id or "")
            and pending[1] == self._residue_catalog_generation
        ):
            self._start_residue_catalog_worker(*pending)
        else:
            self._catalog_request_dataset_id = None
            self._set_analysis_busy()

    def _refresh_multimer_detection(self) -> None:
        from analysis.vmd_integration import ProteinChainDetection

        topology = getattr(self._inputs, "topology", None)
        if topology is None:
            self._topology_reader.invalidate()
            self._apply_multimer_detection(
                ProteinChainDetection(None, "unavailable", "尚未提供 TPR 拓扑。"), None,
            )
            return
        self._vmd_protein_chain_detection = None
        self.vmd_multimer_status.setText("正在后台检测 TPR 蛋白链与多聚体…")
        self.vmd_multimer_status.setToolTip("")
        self._topology_reader.submit(
            read_topology_discovery, Path(topology),
            tuple(getattr(self._inputs, "ligand_resnames", ())),
            _topology_content_fingerprint if self._restore_catalog_after_topology else None,
        )

    @Slot(object, str)
    def _on_topology_discovery_read(self, result, error: str) -> None:
        from analysis.vmd_integration import ProteinChainDetection

        topology = getattr(self._inputs, "topology", None)
        if topology is None:
            return
        if result is not None:
            try:
                selected_path = Path(topology).expanduser().resolve()
                if selected_path != result.topology or topology_version(selected_path) != result.version:
                    raise OSError("TPR 已发生变化，请重新选择或刷新输入。")
            except OSError as exc:
                result, error = None, str(exc)
        if result is None:
            self._apply_multimer_detection(ProteinChainDetection(None, "unavailable", error), None)
        else:
            self._apply_multimer_detection(result.chains, result.aggregate_fingerprint)
        if self._restore_catalog_after_topology:
            self._restore_catalog_after_topology = False
            if result is None or not self._restore_current_dataset_draft(
                checked_fingerprint=result.catalog_fingerprint, verified=True,
            ):
                self._refresh_residue_catalog()
        self._update_vmd_buttons()

    def _apply_multimer_detection(self, detection, aggregate_fingerprint) -> None:
        self._vmd_protein_chain_detection = detection
        count = detection.count
        draft = (
            self._dataset_drafts.setdefault(
                self._current_dataset_id, AnalysisDatasetDraft(),
            )
            if self._current_dataset_id in self._datasets_by_id
            else None
        )
        if draft is not None:
            draft.detected_protein_chain_count = count
            draft.aggregate_fingerprint = aggregate_fingerprint
            if not draft.multimer_user_override:
                draft.multimer_mode = count is not None and count >= 2
                draft.multimer_detection_source = str(detection.source)
            self._set_analysis_multimer_checked(draft.multimer_mode)
        else:
            self._set_analysis_multimer_checked(count is not None and count >= 2)
        if count is None:
            status = "未能确认蛋白链数量；可手动开启多聚体分析与显示。"
        elif count >= 2:
            status = f"检测到 {count} 条蛋白链，已自动开启多聚体分析与显示。"
        elif count == 1:
            status = "检测到 1 条蛋白链，按单体分析与显示。"
        else:
            status = "未检测到蛋白链，按单体分析与显示。"
        if draft is not None and draft.multimer_user_override:
            status = (
                f"检测蛋白链数={'未知' if count is None else count}；用户已"
                f"{'开启' if draft.multimer_mode else '关闭'}多聚体分析与显示。"
            )
        self.vmd_multimer_status.setText(status)
        self.vmd_multimer_status.setToolTip(detection.warning or "")

    # --- selection --------------------------------------------------------
    def open_workspace(self, key: str) -> None:
        self.analysis_workspaces.open_workspace(key)

    def _show_analysis_run_if_busy(self) -> None:
        if self.has_active_work():
            self.open_workspace("run")

    def _apply_selected_analysis_preset(self) -> None:
        if (preset := self.preset_picker.currentData()) is not None:
            self._apply_preset(preset)

    def _update_analysis_selection_summary(self) -> None:
        selected = set(self._selected_flags())
        self.selected_analysis_count.setText(f"已选 {len(selected)} 项")
        preset = getattr(self, "_selected_analysis_preset", None)
        if selected != getattr(self, "_preset_selection", None):
            preset = None
        with QSignalBlocker(self.preset_picker):
            self.preset_picker.setCurrentIndex(0 if preset is None else self.preset_picker.findData(preset))

    def _apply_preset(self, preset: str | None) -> None:
        from analysis.standalone import PRESETS
        chosen = set(PRESETS.get(preset, [])) if preset else set()
        self._selected_analysis_preset = preset
        self._preset_selection = (chosen & self._checks.keys()) - SELECTED_RESIDUE_ANALYSIS_FLAGS.keys() - {BIG_THESIS_FLAG}
        for flag, check in self._checks.items():
            check.setChecked(
                False
                if flag in SELECTED_RESIDUE_ANALYSIS_FLAGS
                or flag == BIG_THESIS_FLAG
                else flag in chosen
            )
        self._update_analysis_selection_summary()

    def _selected_flags(self) -> list[str]:
        return [flag for flag, check in self._checks.items() if check.isChecked()]

    def _selected_residue_metrics(
        self, checked_flags: list[str] | tuple[str, ...] | None = None,
    ) -> tuple[str, ...]:
        """Map GUI-only selections to the canonical numerical metric order."""

        selected = set(
            self._selected_flags() if checked_flags is None else checked_flags
        )
        return tuple(
            metric
            for flag, metric in SELECTED_RESIDUE_ANALYSIS_FLAGS.items()
            if flag in selected
        )

    def _selected_residue_workflow_request(
        self,
        checked_flags: list[str] | tuple[str, ...],
        output_dir: Path,
        *,
        extra_metrics: tuple[str, ...] = (),
        validate_topology: bool = True,
    ):
        """Freeze and validate the one selector snapshot used by the worker."""

        from analysis.residue_workflow import SelectedResidueWorkflowRequest

        from analysis.residue_dynamics import RESIDUE_DYNAMICS_METRICS

        requested_metrics = {
            *self._selected_residue_metrics(checked_flags),
            *extra_metrics,
        }
        metrics = tuple(
            metric
            for metric in RESIDUE_DYNAMICS_METRICS
            if metric in requested_metrics
        )
        interaction_requested = bool(
            self.residue_focus_panel.interaction_checkbox.isChecked()
        )
        if not metrics and not interaction_requested:
            return None

        snapshot = self.residue_focus_panel.snapshot()
        selected_count = len(snapshot.entries)
        if not 1 <= selected_count <= 50:
            raise ValueError(
                "请选择 1–50 个蛋白残基后再运行所选氨基酸分析。"
            )
        if interaction_requested and selected_count < 2:
            raise ValueError(
                "所选氨基酸之间的距离、接触和氢键分析至少选择 2 个蛋白残基。"
            )
        if snapshot.errors:
            raise ValueError("残基选择无效：\n" + "\n".join(snapshot.errors))

        inputs = self._inputs
        topology_value = getattr(inputs, "topology", None)
        trajectory_value = getattr(inputs, "trajectory", None)
        if topology_value is None or trajectory_value is None:
            raise ValueError(
                "所选氨基酸分析需要有效的 TPR 和 XTC/TRR/TNG 轨迹。"
            )
        topology = Path(topology_value).expanduser().resolve()
        trajectory = Path(trajectory_value).expanduser().resolve()
        if (
            self._residue_catalog is None
            or self._residue_catalog_fingerprint is None
            or self._residue_catalog_topology != topology
            or self.residue_focus_panel.catalog is not self._residue_catalog
        ):
            raise ValueError(
                "当前 TPR 与残基目录不一致；请等待目录读取完成或刷新输入。"
            )
        current_fingerprint = self._residue_catalog_fingerprint
        if validate_topology:
            try:
                current_fingerprint = _topology_content_fingerprint(topology)
            except OSError as exc:
                raise ValueError(f"无法校验当前 TPR 残基目录：{exc}") from exc
        if current_fingerprint != self._residue_catalog_fingerprint:
            raise ValueError(
                "当前 TPR 内容与残基目录不一致；请刷新输入并重新选择残基。"
            )

        catalog_by_key = {
            entry.key: entry for entry in self._residue_catalog.entries
        }
        for selected in snapshot.entries:
            current = catalog_by_key.get(selected.key)
            if (
                current is None
                or current.atom_indices != selected.atom_indices
                or current.residue_index != selected.residue_index
            ):
                raise ValueError(
                    "所选残基的原子索引与当前 TPR 残基目录不一致；"
                    "请重新选择残基。"
                )

        if self._current_vmd_pid is not None and not _process_is_alive(
            self._current_vmd_pid
        ):
            self._reset_current_vmd_tracking()
        detection = self._vmd_protein_chain_detection
        coordinates_value = getattr(inputs, "coordinates", None)
        return SelectedResidueWorkflowRequest(
            topology=topology,
            trajectory=trajectory,
            coordinates=(
                Path(coordinates_value).expanduser().resolve()
                if coordinates_value is not None
                else None
            ),
            ligand_resnames=tuple(getattr(inputs, "ligand_resnames", ())),
            catalog=self._residue_catalog,
            selected_keys=tuple(entry.key for entry in snapshot.entries),
            reference=snapshot.reference,
            topology_fingerprint=current_fingerprint,
            active_vmd_pid=self._current_vmd_pid,
            active_vmd_mode=self._current_vmd_mode,
            active_vmd_signature=self._current_vmd_signature,
            active_vmd_manifest=self._current_vmd_manifest,
            active_vmd_topology_fingerprint=(
                self._current_vmd_topology_fingerprint
            ),
            output_dir=Path(output_dir).expanduser().resolve(),
            gmx=self._default_gmx(),
            multimer_mode=self.multimer_mode.isChecked(),
            detected_protein_chain_count=getattr(detection, "count", None),
            multimer_detection_source=getattr(
                detection, "source", "unavailable"
            ),
            metrics=metrics,
            start_ns=float(self.start_ns.value()),
            end_ns=(
                float(self.end_ns.value())
                if self.use_end.isChecked()
                else None
            ),
            max_analysis_frames=int(self.max_analysis_frames.value()),
            analyze_interactions=interaction_requested,
        )

    def _big_thesis_standard_dependencies(self) -> tuple[str, ...]:
        """Return required ordinary numerical analyses in canonical order."""

        return tuple(
            metric
            for metric in ("rmsd", "rmsf")
            if self.big_thesis_checks[f"standard_{metric}"].isChecked()
        )

    def _big_thesis_residue_metrics(self) -> tuple[str, ...]:
        """Return required selected-residue metrics in canonical order."""

        return tuple(
            metric
            for metric in ("rmsd", "rmsf")
            if self.big_thesis_checks[f"selected_{metric}"].isChecked()
        )

    def _big_thesis_request(
        self,
        checked_flags: list[str] | tuple[str, ...] | set[str],
        output_dir: Path,
    ):
        """Freeze the independent GUI choices before starting the worker."""

        if BIG_THESIS_FLAG not in set(checked_flags):
            return None
        enabled = {
            key: check.isChecked()
            for key, check in self.big_thesis_checks.items()
        }
        if not any(enabled.values()):
            # Keep this as a GUI ValueError rather than leaking the renderer's
            # domain exception through the button handler.
            raise ValueError("请至少选择一种大论文 RMSD/RMSF 图。")

        from analysis.big_thesis_plotting import BigThesisPlotRequest

        root = Path(output_dir).expanduser().resolve()
        return BigThesisPlotRequest(
            output_dir=root,
            standard_root=root / "analysis",
            selected_residue_root=root / "selected_residues",
            plot_standard_rmsd=enabled["standard_rmsd"],
            plot_standard_rmsf=enabled["standard_rmsf"],
            plot_selected_rmsd=enabled["selected_rmsd"],
            plot_selected_rmsf=enabled["selected_rmsf"],
            unit_mode=str(self.big_thesis_unit.currentData()),
        )

    def _analysis_execution_profile_changed(self, _index: int = 0) -> None:
        value = self.analysis_execution_profile.currentData()
        if value is not None:
            self.max_analysis_frames.setValue(int(value))

    def _analysis_execution_frame_cap_changed(self, value: int) -> None:
        index = self.analysis_execution_profile.findData(int(value))
        if index < 0:
            index = self.analysis_execution_profile.findData(None)
        blocked = self.analysis_execution_profile.blockSignals(True)
        try:
            self.analysis_execution_profile.setCurrentIndex(index)
        finally:
            self.analysis_execution_profile.blockSignals(blocked)

    def _choose_output(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "选择这台电脑上的输出目录", host_dialog_start(self.output.text()),
        )
        if directory:
            self.output.setText(directory)

    def _update_dataset_output_preview(self, text: str) -> None:
        value = str(text).strip()
        self.dataset_panel.set_output_root(
            Path(value).expanduser() if value else None
        )

    def _refresh_output_mode_contract(self) -> None:
        """Keep output-directory copy aligned with the active execution path."""
        batch = self._dataset_discovery is not None
        self.output_label.setText(
            "批量分析总输出目录（必选）" if batch else "输出目录（可选）"
        )
        self.output.setPlaceholderText(
            "请选择批量分析的总输出目录"
            if batch
            else "留空则在第一个输入文件同级创建 analysis_standalone/"
        )

    def _default_gmx(self) -> str:
        record = RUNTIME_PREFIX / "install" / "installation.json"
        try:
            payload = json.loads(record.read_text(encoding="utf-8"))
            configured = str(payload.get("gromacs_command") or "").strip()
            if configured:
                return configured
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        return shutil.which("gmx") or "gmx"

    def _resolved_analysis_output_dir(self) -> Path:
        if self.output.text().strip():
            return Path(self.output.text().strip()).expanduser().resolve()
        selected_directory = next(
            (Path(path).resolve() for path in self._paths if Path(path).is_dir()),
            None,
        )
        if selected_directory is not None:
            return selected_directory / "analysis_standalone"
        topology = getattr(self._inputs, "topology", None)
        if topology is not None:
            return Path(topology).resolve().parent / "analysis_standalone"
        if self._paths:
            return Path(self._paths[0]).resolve().parent / "analysis_standalone"
        raise ValueError("请先选择包含 TPR 和轨迹的输入文件或项目目录。")

    @staticmethod
    def _vmd_record_path() -> Path:
        return RUNTIME_PREFIX / "install" / "vmd.json"

    def _analysis_environment_identity(self):
        try:
            record = RUNTIME_PREFIX / "install" / "installation.json"
            payload = json.loads(record.read_text(encoding="utf-8"))
            gmx = str(payload["gromacs_command"])
            prefix = Path(str(payload["environment_prefix"])).resolve()
            python = prefix / ("python.exe" if os.name == "nt" else "bin/python")
            return (file_stamp(record), str(prefix), executable_stamp(gmx), file_stamp(python))
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def _current_analysis_environment(self):
        identity = self._analysis_env_verified_identity
        record = RUNTIME_PREFIX / "install" / "analysis-environment.json"
        return (identity is not None and identity == self._analysis_environment_identity() and
                self._analysis_environment_record_stamp == file_stamp(record))

    def _analysis_start_readiness(self, *, admitted=False):
        ready_env = self._analysis_env_ready is True and self._current_analysis_environment()
        checks = [
            (not self._analysis_env_process, "分析环境正在检测或修复。"),
            (not self._analysis_input_error, self._analysis_input_error),
            (ready_env, "请在分析环境页验证 GROMACS 分析命令和 Python 环境。"),
            (not self.has_active_work(ignore_admission=admitted) and not self._batch_active
             and self._analysis_output_lease is None and not self._resume_preview_displaying,
             "请等待输入检查或当前分析任务结束。"),
            (not self.use_end.isChecked() or self.end_ns.value() > self.start_ns.value(),
             "结束时间必须大于开始时间。"),
        ]
        flags = self._selected_flags()
        interact = self.residue_focus_panel.interaction_checkbox.isChecked()
        if self._dataset_discovery is not None:
            checked = self.dataset_panel.checked_dataset_ids()
            checks.append((bool(checked), "请勾选本次要运行的数据集。"))
            for dataset_id in checked:
                dataset = self._datasets_by_id.get(dataset_id)
                if dataset is None or not dataset.selectable:
                    checks.append((False, "有勾选的数据集不完整或存在歧义。"))
                    continue
                expected = self._dataset_input_fingerprints.get(dataset_id, {})
                current = dataset_input_fingerprints(dataset)
                checks.append((bool(expected) and all(current.get(path) == stamp for path, stamp in expected.items()),
                               f"{dataset.label} 的输入已变化，请重新扫描。"))
            local_flags = any(
                draft.selected_residue_flags or draft.residue.analyze_interactions
                for dataset_id in checked if (draft := self._dataset_drafts.get(dataset_id)) is not None
            )
            current_selected = self._current_dataset_id in checked
            flags = [flag for flag in flags if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS or current_selected]
            output = self.output.text().strip()
            checks.append((bool(flags or local_flags or (current_selected and interact)), "请选择至少一个分析项目。"))
        else:
            inputs = self._inputs
            if inputs is None:
                checks.append((False, "请选择明确的分析输入。"))
            else:
                _, problems = inputs.runnable()
                checks.extend((False, problem) for problem in problems)
                for field in ("topology", "trajectory", "coordinates", "energy", "index"):
                    source = getattr(inputs, field, None)
                    if source is not None and file_stamp(source) is None:
                        checks.append((False, f"文件不可用：{source}"))
            checks.append((bool(flags or interact), "请选择至少一个分析项目。"))
            try:
                output = str(self._resolved_analysis_output_dir())
            except (OSError, ValueError):
                output = ""
        if self._dataset_discovery is not None and not output:
            checks.append((False, "请选择批量分析的总输出目录。"))
        else:
            checks.append((usable_output_parent(output), "请选择可写的分析输出目录。"))
        return TaskReadiness.evaluate(*checks)

    def _queue_analysis_start_refresh(self, *_):
        if not self._closing and not self._analysis_refresh_timer.isActive():
            self._analysis_refresh_timer.start(0)

    def _apply_queued_analysis_refresh(self):
        if not self._closing:
            self._refresh_analysis_start()

    def _refresh_analysis_start(self):
        if not hasattr(self, "analysis_readiness") or not hasattr(self, "_analysis_env_timer"):
            return
        readiness = self._analysis_start_readiness()
        resume_root = self._existing_analysis_preview_root()
        self.run_button.setEnabled(readiness.allowed or resume_root is not None)
        note = ("可查看此输出目录的续分析请求。" if resume_root is not None else
                readiness.describe("当前分析输入及环境已通过启动检查。"))
        self.analysis_readiness.setText(note)
        self.run_button.setToolTip(note)
        source = self._inputs
        selected = self.dataset_panel.checked_dataset_ids()
        topology = getattr(source, "topology", None)
        trajectory = getattr(source, "trajectory", None) or getattr(source, "coordinates", None)
        have_inputs = bool(selected if self._dataset_discovery is not None else (
            source is not None and source.runnable()[0]
            and topology and file_stamp(topology) and trajectory and file_stamp(trajectory)
        ))
        self.analysis_steps.set_step_state("inputs", StepState.IN_PROGRESS if self._input_read_pending()
                                           else StepState.COMPLETED if have_inputs else StepState.BLOCKED, "数据导入")
        selected_metric = bool(self._selected_flags() or self.residue_focus_panel.interaction_checkbox.isChecked())
        self.analysis_steps.set_step_state("metrics", StepState.READY if selected_metric else StepState.BLOCKED,
                                           "分析项目")
        self.analysis_steps.set_step_state("run", StepState.IN_PROGRESS if self._batch_active or self._thread
                                           else StepState.READY if readiness.allowed else StepState.BLOCKED, "运行")
        self.check_analysis_env.setEnabled(self._analysis_env_process is None)

    def _set_analysis_busy(self) -> None:
        """Refresh all controls affected by standalone, VMD, or focus workers."""
        self._update_vmd_buttons()

    def _vmd_execution_readiness(self, mode):
        inputs = self._inputs
        installation = self._vmd_installation
        ready_vmd = bool(installation and installation.validated and file_stamp(installation.executable))
        evidence = self._analysis_environment_payload.get("gromacs") or {}
        commands = evidence.get("commands") or {}
        trajectory = getattr(inputs, "trajectory", None)
        return TaskReadiness.evaluate(
            (ready_vmd, "请扫描或选择可用的 VMD。"),
            (bool(inputs and file_stamp(inputs.topology) and file_stamp(trajectory)) and not self._input_read_pending(),
             "请选择已检查的 TPR 与轨迹。"),
            (mode != "raw" or bool(trajectory and Path(trajectory).suffix.lower() in {".xtc", ".trr"}),
             "原始查看支持 XTC 或 TRR。"),
            (self._current_analysis_environment() and commands.get("trjconv"),
             "请在分析环境中验证 GROMACS trjconv，用于生成与轨迹匹配的结构。"),
            (not any((self._vmd_thread, self._thread, self._residue_dynamics_thread, self._batch_active)),
             "请等待当前轨迹任务结束。"),
        )

    def _update_vmd_buttons(self) -> None:
        if not hasattr(self, "prepare_vmd_button"):
            return
        busy = self._vmd_thread is not None
        analysis_busy = (
            self._thread is not None or self._residue_dynamics_thread is not None
        )
        scientific_busy = busy or analysis_busy
        catalog_busy = self._residue_catalog_thread is not None
        probing = self._vmd_probe_thread is not None
        processed = self._vmd_execution_readiness("processed")
        raw = self._vmd_execution_readiness("raw")
        self.prepare_vmd_button.setEnabled(processed.allowed)
        self.prepare_vmd_button.setToolTip(processed.describe("可以准备完整校正轨迹。"))
        self.open_raw_vmd_button.setEnabled(raw.allowed)
        self.open_raw_vmd_button.setToolTip(raw.describe("可以打开原始轨迹。"))
        if hasattr(self, "vmd_readiness"):
            self.vmd_readiness.setText(processed.describe("已满足 VMD 轨迹查看条件。"))
        self.stop_vmd_button.setEnabled(busy)
        self.rescan_vmd_button.setEnabled(not busy and not probing)
        self.choose_vmd_button.setEnabled(not busy and not probing)
        self.download_vmd_button.setEnabled(not busy)
        self.vmd_frame_step.setEnabled(not busy)
        self.vmd_show_solvent_ions.setEnabled(not scientific_busy)
        self.multimer_mode.setEnabled(not scientific_busy)
        self.vmd_residue_mode.setEnabled(not scientific_busy)
        self.apply_residue_to_vmd_button.setEnabled(
            not scientific_busy
            and self._current_vmd_pid is not None
            and self._current_vmd_focus_controller
        )
        self.open_residue_vmd_button.setEnabled(
            processed.allowed
        )
        if hasattr(self, "residue_focus_panel"):
            self.residue_focus_panel.set_busy(scientific_busy or catalog_busy)
        self.clear_files_button.setEnabled(not scientific_busy)
        self._queue_analysis_start_refresh()
        self.open_vmd_session_button.setEnabled(
            self._vmd_session_dir is not None and self._vmd_session_dir.is_dir()
        )
        self.open_vmd_log_button.setEnabled(
            self._vmd_launch_log is not None and self._vmd_launch_log.is_file()
        )

    def _scan_vmd(self) -> None:
        if self._vmd_probe_thread is not None or self._vmd_thread is not None:
            return
        from analysis.vmd_integration import load_vmd_record

        preferred = load_vmd_record(self._vmd_record_path())
        self._start_vmd_probe(preferred, strict=False)

    def _choose_vmd_executable(self) -> None:
        if self._vmd_probe_thread is not None or self._vmd_thread is not None:
            return
        current = ""
        if self._vmd_installation is not None:
            current = str(self._vmd_installation.executable.parent)
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 VMD 可执行文件",
            host_dialog_start(current),
            "VMD (vmd.exe vmd *.command);;所有文件 (*)",
        )
        if path:
            self._start_vmd_probe(path, strict=True)

    def _start_vmd_probe(self, preferred: str | None, *, strict: bool) -> None:
        if self._vmd_probe_thread is not None:
            return
        self.vmd_status.setText("正在验证 VMD；扫描在后台运行，界面可以继续使用…")
        thread = QThread(self)
        worker = VmdProbeWorker(preferred, strict=strict)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_vmd_probe_result)
        worker.failed.connect(self._on_vmd_probe_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._vmd_probe_finished)
        self._vmd_probe_thread = thread
        self._vmd_probe_worker = worker
        self._update_vmd_buttons()
        thread.start()

    @Slot(object)
    def _on_vmd_probe_result(self, result) -> None:
        self._vmd_installation = result
        if result is None:
            self.vmd_status.setText(
                "未检测到 VMD。请从官方页面下载安装并接受许可证，随后点击“重新扫描 VMD”；"
                "也可手动选择已有 VMD。"
            )
            return
        from analysis.vmd_integration import save_vmd_record

        try:
            save_vmd_record(self._vmd_record_path(), result)
        except (OSError, ValueError) as exc:
            self._append_analysis_log(f"VMD 已验证，但无法保存其路径记录：{exc}")
        version = result.version or "版本未报告"
        self.vmd_status.setText(
            f"VMD 已就绪：{version} · {result.executable} · 来源：{result.source}"
        )

    @Slot(str)
    def _on_vmd_probe_failed(self, message: str) -> None:
        self._vmd_installation = None
        self.vmd_status.setText(f"VMD 验证失败：{message}")
        QMessageBox.warning(self, "VMD 不可用", message)

    def _vmd_probe_finished(self) -> None:
        self._vmd_probe_thread = None
        self._vmd_probe_worker = None
        self._update_vmd_buttons()

    def _open_vmd_download(self) -> None:
        from analysis.vmd_integration import VMD_DOWNLOAD_URL

        QDesktopServices.openUrl(QUrl(VMD_DOWNLOAD_URL))

    def _open_vmd_with_residue_focus(self, snapshot: object) -> None:
        if isinstance(snapshot, ResidueFocusSelection):
            self._start_vmd_session("processed", focus_snapshot=snapshot)

    def _selected_residue_snapshot_for_vmd(self) -> ResidueFocusSelection:
        """Freeze the shared selector using the current VMD-only display mode."""
        mode = str(self.vmd_residue_mode.currentData() or "context")
        return self.residue_focus_panel.snapshot(mode)

    def _focus_snapshot_for_action(
        self, snapshot: object | None,
    ) -> ResidueFocusSelection | None:
        candidate = (
            snapshot
            if isinstance(snapshot, ResidueFocusSelection)
            else self._selected_residue_snapshot_for_vmd()
        )
        if not isinstance(candidate, ResidueFocusSelection):
            QMessageBox.warning(self, "重点残基选择无效", "重点残基请求类型无效。")
            return None
        explicitly_requested = isinstance(snapshot, ResidueFocusSelection)
        panel_has_text = bool(self.residue_focus_panel.manual_input.text().strip())
        if not explicitly_requested and not candidate.entries and not panel_has_text:
            return None
        if candidate.errors or candidate.focus is None:
            detail = "\n".join(candidate.errors) or "请至少选择一个蛋白残基。"
            QMessageBox.warning(self, "重点残基选择无效", detail)
            return None
        if self._residue_catalog is None or self._residue_catalog_fingerprint is None:
            QMessageBox.warning(
                self, "残基目录尚未就绪", "请等待 TPR 蛋白残基目录读取完成。",
            )
            return None
        topology = getattr(self._inputs, "topology", None)
        try:
            current = (
                _topology_content_fingerprint(Path(topology))
                if topology is not None else None
            )
        except OSError as exc:
            QMessageBox.warning(self, "TPR 校验失败", str(exc))
            return None
        if current != self._residue_catalog_fingerprint:
            QMessageBox.warning(
                self,
                "TPR 已变化",
                "当前 TPR 内容与残基目录不一致，请重新选择或刷新输入后再试。",
            )
            return None
        catalog_by_key = {
            entry.key: entry for entry in self._residue_catalog.entries
        }
        for entry in candidate.entries:
            current_entry = catalog_by_key.get(entry.key)
            if (
                current_entry is None
                or current_entry.atom_indices != entry.atom_indices
                or current_entry.residue_index != entry.residue_index
            ):
                QMessageBox.warning(
                    self,
                    "残基选择已过期",
                    "选择中的原子索引与当前 TPR 不一致，请重新选择残基。",
                )
                return None
        return candidate

    @staticmethod
    def _show_raw_focus_refusal(parent: QWidget) -> None:
        QMessageBox.warning(
            parent,
            "原始轨迹不支持链安全重点残基显示",
            "重点氨基酸的链特异显示仅支持处理后的 VMD 会话。\n\n"
            "原始结构可能不保留与 TPR 一致的链和原子顺序，"
            "因此 AutoGMX 不会静默套用可能错位的原子索引。"
            "请使用“按当前选择打开 VMD”或处理后的完整轨迹。",
        )

    def _start_vmd_session(
        self,
        mode: str,
        *,
        focus_snapshot: ResidueFocusSelection | None = None,
    ) -> None:
        readiness = self._vmd_execution_readiness(mode)
        if not readiness.allowed:
            self._update_vmd_buttons()
            self.stage_label.setText(readiness.describe())
            return
        requested_mode = mode
        raw_focus_refusal = (
            "重点氨基酸的链特异显示仅支持处理后的 VMD 会话。\n\n"
            "原始结构可能不保留与 TPR 一致的链和原子顺序，"
            "因此 AutoGMX 不会静默套用可能错位的原子索引。"
            "请使用“按当前选择打开 VMD”或处理后的完整轨迹。"
        )
        if self._vmd_thread is not None:
            QMessageBox.information(self, "VMD 轨迹正在准备", "请等待当前 VMD 任务完成。")
            return
        if self._thread is not None or self._residue_dynamics_thread is not None:
            QMessageBox.information(
                self, "分析正在运行",
                "为避免同时读取大型轨迹，请先等待分析完成或安全停止分析。",
            )
            return
        if self._vmd_installation is None or not self._vmd_installation.validated:
            QMessageBox.warning(
                self, "VMD 未就绪", "请先安装、扫描或手动选择通过验证的 VMD。",
            )
            return
        if self._input_read_pending():
            self.stage_label.setText("正在读取输入，请等扫描和拓扑检测完成。")
            return
        if self._inputs is None and self._dataset_discovery is None and self._paths:
            self._refresh_detection()
            return
        if (
            self._inputs is None
            or self._inputs.topology is None
            or self._inputs.trajectory is None
        ):
            QMessageBox.warning(
                self, "输入不完整", "VMD 轨迹观看需要同时提供 TPR 和 XTC/TRR/TNG。",
            )
            return
        panel_snapshot = self._selected_residue_snapshot_for_vmd()
        panel_focus_requested = bool(
            panel_snapshot.entries
            or self.residue_focus_panel.manual_input.text().strip()
        )
        ignore_invalid_optional_focus = False
        if (
            focus_snapshot is None
            and mode == "processed"
            and panel_focus_requested
            and (panel_snapshot.errors or panel_snapshot.focus is None)
        ):
            detail = "\n".join(panel_snapshot.errors) or "重点残基选择不完整。"
            ignore_invalid_optional_focus = QMessageBox.question(
                self,
                "重点残基选择无效",
                detail
                + "\n\n是否明确忽略本次重点残基选择，并按普通处理后 VMD 会话打开？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) == QMessageBox.Yes
            if not ignore_invalid_optional_focus:
                return
        requested_focus_snapshot = (
            None
            if ignore_invalid_optional_focus
            else self._focus_snapshot_for_action(focus_snapshot)
        )
        focus_was_requested = bool(
            not ignore_invalid_optional_focus
            and (
                isinstance(focus_snapshot, ResidueFocusSelection)
                or panel_focus_requested
            )
        )
        if focus_was_requested and requested_focus_snapshot is None:
            return
        viewer_residue_focus = (
            requested_focus_snapshot.focus
            if requested_focus_snapshot is not None else None
        )
        if mode == "raw" and viewer_residue_focus is not None:
            QMessageBox.warning(
                self, "原始轨迹不支持链安全重点残基显示", raw_focus_refusal,
            )
            return
        vmd_inputs = self._inputs
        detection = self._vmd_protein_chain_detection
        multimer_mode = self.multimer_mode.isChecked()
        ensemble_boundaries = None
        for selected in self._paths:
            candidate_root = Path(selected).expanduser().resolve()
            if not candidate_root.is_dir():
                continue
            ensemble_dir = candidate_root / "analysis" / "ensemble"
            manifest_path = ensemble_dir / "ensemble_manifest.json"
            combined = ensemble_dir / "combined_equal_weight.xtc"
            boundaries = ensemble_dir / "replica_boundaries.json"
            if not all(path.is_file() for path in (manifest_path, combined, boundaries)):
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                boundary_payload = json.loads(boundaries.read_text(encoding="utf-8"))
                topology = Path(
                    str(manifest["replica_inputs"][0]["topology"])
                ).resolve()
                if (
                    not topology.is_file()
                    or boundary_payload.get("continuous_dynamics") is not False
                ):
                    continue
                from analysis.standalone import AnalysisInputs

                vmd_inputs = AnalysisInputs(
                    topology=topology,
                    trajectory=combined.resolve(),
                    coordinates=self._inputs.coordinates,
                    energy=None,
                    index=self._inputs.index,
                    ligand_resnames=list(self._inputs.ligand_resnames),
                    warnings=[
                        *self._inputs.warnings,
                        "当前 VMD 会话使用等权重复合并轨迹；重复边界不是连续动力学。",
                    ],
                )
                ensemble_boundaries = boundaries
                # The ensemble XTC has already been independently PBC-corrected
                # and aligned to one reference.  A second trjconv pass could
                # incorrectly bridge replica boundaries, so load it as raw.
                mode = "raw"
                break
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                continue
        if mode == "raw" and viewer_residue_focus is not None:
            QMessageBox.warning(
                self, "原始轨迹不支持链安全重点残基显示", raw_focus_refusal,
            )
            return
        if mode == "raw" and multimer_mode:
            if ensemble_boundaries is not None:
                multimer_mode = False
            else:
                if QMessageBox.question(
                    self,
                    "原始轨迹不会聚合多聚体",
                    "原始模式不会执行多聚体聚合或 PBC 修复；请使用“准备完整轨迹并用 VMD 打开”"
                    "获得稳定的多聚体显示。仍要打开原始轨迹吗？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                ) != QMessageBox.Yes:
                    return
                multimer_mode = False
        try:
            output_dir = self._resolved_analysis_output_dir()
            from analysis.vmd_integration import (
                estimate_vmd_session_resources,
                plan_vmd_frame_loading,
            )

            resources = estimate_vmd_session_resources(
                Path(vmd_inputs.trajectory),
                output_dir / "vmd_session",
                structure=vmd_inputs.coordinates,
            )
            current_topology_fingerprint = _topology_content_fingerprint(
                Path(vmd_inputs.topology)
            )
            if (
                viewer_residue_focus is not None
                and current_topology_fingerprint
                != self._residue_catalog_fingerprint
            ):
                raise ValueError(
                    "TPR 内容在残基选择校验后发生变化；请刷新残基目录并重试。"
                )
            viewer_topology_fingerprint = (
                self._residue_catalog_fingerprint
                if viewer_residue_focus is not None
                else current_topology_fingerprint
            )
        except Exception as exc:  # noqa: BLE001 - preflight result is user-facing
            QMessageBox.critical(self, "无法准备 VMD 会话", str(exc))
            return
        total_memory_bytes = max(0.0, total_memory_gib()) * 1024**3
        viewer_plan = plan_vmd_frame_loading(
            resources,
            requested_step=self.vmd_frame_step.value(),
            total_memory_bytes=total_memory_bytes,
        )
        viewer_step = int(viewer_plan["viewer_frame_step"])
        viewer_source = str(viewer_plan["viewer_frame_step_source"])
        show_solvent_ions = self.vmd_show_solvent_ions.isChecked()
        if viewer_plan["high_risk"]:
            loaded_frames = viewer_plan.get("estimated_vmd_loaded_frames")
            loaded_memory = viewer_plan.get("estimated_vmd_loaded_memory_bytes")
            recommended = int(viewer_plan["recommended_viewer_frame_step"])
            frame_text = (
                f"约 {int(loaded_frames):,} 帧"
                if loaded_frames is not None else "帧数未知"
            )
            memory_text = (
                f"约 {float(loaded_memory) / 1024**3:.2f} GiB 坐标内存"
                if loaded_memory is not None else "内存需求未知"
            )
            message = (
                f"手动步长 {viewer_step} 预计加载{frame_text}、{memory_text}，"
                "可能导致 VMD 无响应或内存溢出。\n\n"
                f"建议改回自动模式（本次会使用步长 {recommended}）。仍要继续吗？"
            )
            if QMessageBox.question(
                self, "VMD 内存风险", message,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
        if not resources.get("disk_sufficient", True):
            QMessageBox.critical(
                self,
                "磁盘空间不足",
                "完整轨迹工作空间预计需要约 "
                f"{int(resources['estimated_working_disk_bytes']) / 1024**3:.2f} GiB，"
                "请更换输出目录或释放磁盘空间。",
            )
            return

        clear_stop_request(output_dir, "vmd")
        self._clear_focus_ack_wait()
        self._vmd_started_monotonic = time.monotonic()
        self._vmd_progress_percent = 0.0
        self.vmd_progress.setVisible(True)
        self.vmd_progress.setValue(0)
        self.vmd_progress.setFormat("0.0%")
        self.vmd_timing.setVisible(True)
        self.vmd_timing.setText("已耗时 00:00:00；预计剩余：等待首个阶段完成")
        self._vmd_eta_timer.start()
        self.vmd_status.setText(
            "正在准备完整校正轨迹…" if mode == "processed" else "正在准备原始轨迹 VMD 会话…"
        )
        thread = QThread(self)
        worker = VmdSessionWorker(
            vmd_inputs,
            output_dir,
            self._default_gmx(),
            self._vmd_installation,
            mode,
            viewer_step,
            viewer_source,
            show_solvent_ions,
            multimer_mode,
            getattr(detection, "count", None),
            getattr(detection, "source", "unavailable"),
            viewer_residue_focus,
            viewer_topology_fingerprint,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_vmd_progress)
        worker.finished.connect(self._on_vmd_done)
        worker.failed.connect(self._on_vmd_failed)
        worker.cancelled.connect(self._on_vmd_cancelled)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        worker.cancelled.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._vmd_session_finished)
        self._vmd_thread = thread
        self._vmd_worker = worker
        self._vmd_output_dir = output_dir
        self._vmd_pending_focus_controller = viewer_residue_focus is not None
        if ensemble_boundaries is not None:
            self._append_analysis_log(
                "VMD 将加载等权多重复轨迹；边界映射：" + str(ensemble_boundaries)
            )
        loaded_frames = viewer_plan.get("estimated_vmd_loaded_frames")
        loaded_memory = viewer_plan.get("estimated_vmd_loaded_memory_bytes")
        source_text = "自动" if viewer_source == "auto" else "手动"
        estimate_text = (
            f"，预计 {int(loaded_frames):,} 帧"
            if loaded_frames is not None else "，预计帧数未知"
        )
        if loaded_memory is not None:
            estimate_text += f"、{float(loaded_memory) / 1024**3:.2f} GiB"
        self._append_analysis_log(
            f"VMD · {source_text}加载步长 {viewer_step}{estimate_text}；科研分析仍使用全部帧"
        )
        self._append_analysis_log(
            "VMD · 溶剂和离子初始显示："
            f"{'开启' if show_solvent_ions else '隐藏'}；多帧轨迹将自动播放"
        )
        chain_count_text = (
            str(getattr(detection, "count", "未知"))
            if getattr(detection, "count", None) is not None else "未知"
        )
        self._append_analysis_log(
            "VMD · 多聚体显示："
            f"{'开启' if multimer_mode else '关闭'}；检测蛋白链数={chain_count_text}"
        )
        if viewer_residue_focus is not None:
            self._append_analysis_log(
                "VMD · 重点残基控制器：开启；选择 "
                f"{len(viewer_residue_focus.groups)} 个残基；"
                f"模式={viewer_residue_focus.mode}"
            )
        if ensemble_boundaries is not None and requested_mode != mode:
            self._append_analysis_log(
                "VMD · 等权多重复合并轨迹已预处理，未重复应用多聚体聚合。"
            )
        warning = viewer_plan.get("viewer_warning")
        if warning:
            self._append_analysis_log(f"VMD · {warning}")
        self._update_vmd_buttons()
        self._on_vmd_progress("正在启动 VMD 工作线程", 1.0)
        thread.start()

    @Slot(str, float)
    def _on_vmd_progress(self, message: str, percent: float) -> None:
        if float(percent) >= 0:
            self._vmd_progress_percent = max(
                self._vmd_progress_percent, min(100.0, float(percent)),
            )
            self.vmd_progress.setValue(round(self._vmd_progress_percent * 10))
            self.vmd_progress.setFormat(f"{self._vmd_progress_percent:.1f}%")
        self.vmd_status.setText(message)
        self._append_analysis_log(f"VMD · [{self._vmd_progress_percent:5.1f}%] {message}")
        self._update_vmd_timing()

    def _update_vmd_timing(self) -> None:
        if self._vmd_started_monotonic is None:
            return
        elapsed = max(0.0, time.monotonic() - self._vmd_started_monotonic)
        percent = self._vmd_progress_percent
        if percent >= 100:
            eta = "00:00:00（已启动）"
        elif percent <= 1:
            eta = "等待首个阶段完成"
        else:
            remaining = elapsed * max(0.0, 100.0 - percent) / percent
            eta = f"{format_wall_time(remaining)}（按已完成阶段动态估算）"
        self.vmd_timing.setText(
            f"已耗时 {format_wall_time(elapsed)}；预计剩余：{eta}"
        )

    def _stop_vmd_session(self) -> None:
        if self._vmd_thread is None:
            return
        output_dir = getattr(self, "_vmd_output_dir", None)
        if output_dir is None:
            return
        if QMessageBox.question(
            self,
            "停止完整轨迹准备",
            "将停止当前 GROMACS 转换；已完成阶段保留并可在下次复用，"
            "当前未完成的单个 XTC 阶段会重新开始。确认吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        legacy_request_stop(
            Path(output_dir), scope="vmd", reason="用户停止 VMD 完整轨迹准备",
        )
        self.stop_vmd_button.setEnabled(False)
        self.vmd_status.setText("正在安全停止 VMD 轨迹准备…")

    @Slot(object)
    def _on_vmd_done(self, result) -> None:
        launch = result.get("launch", {}) if isinstance(result, dict) else {}
        session_dir = str(launch.get("session_dir") or "").strip()
        launch_log = str(launch.get("log") or "").strip()
        self._vmd_session_dir = Path(session_dir) if session_dir else None
        self._vmd_launch_log = Path(launch_log) if launch_log else None
        self._current_vmd_pid = int(launch.get("pid") or 0) or None
        self._current_vmd_mode = str(result.get("mode") or "") or None
        self._current_vmd_focus_controller = bool(
            result.get("viewer_residue_focus_enabled")
        )
        token = str(result.get("viewer_residue_focus_token") or "").strip()
        self._current_vmd_focus_token = token or None
        topology_fingerprint = result.get("viewer_topology_fingerprint")
        self._current_vmd_topology_fingerprint = (
            topology_fingerprint
            if isinstance(topology_fingerprint, tuple) else None
        )
        components = result.get("components") if isinstance(result, dict) else None
        atom_count = components.get("atom_count") if isinstance(components, dict) else None
        self._current_vmd_atom_count = (
            int(atom_count) if type(atom_count) is int and atom_count > 0 else None
        )
        signature = str(result.get("signature") or "").strip()
        manifest = str(result.get("manifest") or "").strip()
        self._current_vmd_signature = signature or None
        self._current_vmd_manifest = Path(manifest).resolve() if manifest else None
        self._vmd_pending_focus_controller = False
        reused = bool(result.get("reused")) if isinstance(result, dict) else False
        loaded_frames = None
        loaded_memory = None
        viewer_step = None
        viewer_source = None
        show_solvent_ions = False
        multimer_mode = False
        detected_chain_count = None
        viewer_autoplay = False
        if isinstance(result, dict):
            loaded_frames = result.get("estimated_vmd_loaded_frames")
            loaded_memory = result.get("estimated_vmd_loaded_memory_bytes")
            viewer_step = result.get("viewer_frame_step")
            viewer_source = result.get("viewer_frame_step_source")
            show_solvent_ions = bool(result.get("viewer_show_solvent_and_ions"))
            multimer_mode = bool(result.get("viewer_multimer_mode"))
            detected_chain_count = result.get("detected_protein_chain_count")
            viewer_autoplay = bool(result.get("viewer_autoplay"))
        source_text = "自动" if viewer_source == "auto" else "手动"
        frame_text = f"，显示约 {int(loaded_frames):,} 帧" if loaded_frames else ""
        memory_text = (
            f"，预计 {float(loaded_memory) / 1024**3:.2f} GiB"
            if loaded_memory else ""
        )
        step_text = (
            f"（{source_text}步长 {int(viewer_step)}{frame_text}{memory_text}）"
            if viewer_step else ""
        )
        visibility_text = "开启" if show_solvent_ions else "隐藏"
        multimer_text = "开启" if multimer_mode else "关闭"
        chain_text = str(detected_chain_count) if detected_chain_count is not None else "未知"
        autoplay_text = "开启" if viewer_autoplay else "关闭"
        self.vmd_status.setText(
            f"VMD 已启动{step_text}；溶剂/离子初始显示：{visibility_text}；"
            f"多聚体显示：{multimer_text}；"
            f"多帧自动播放：{autoplay_text}"
            + ("；会话直接复用" if reused else "；会话已保存")
        )
        self._append_analysis_log(
            f"VMD 已启动，步长={viewer_step or '未知'}，PID={launch.get('pid', '未知')}；"
            f"溶剂/离子初始显示={visibility_text}，自动播放={autoplay_text}；"
            f"多聚体显示={multimer_text}，检测蛋白链数={chain_text}；"
            f"会话：{self._vmd_session_dir}"
        )
        if self._current_vmd_focus_controller:
            self.vmd_residue_status.setText(
                "当前处理后 VMD 已启用重点残基实时控制；"
                f"会话 revision {result.get('viewer_residue_focus_revision', '未知')}。"
            )
        else:
            self.vmd_residue_status.setText(
                "当前 VMD 未启用重点残基实时控制；"
                "请用“按当前选择打开 VMD”重新打开。"
            )
        self._update_vmd_buttons()

    @Slot(str)
    def _on_vmd_failed(self, message: str) -> None:
        if self._vmd_pending_focus_controller:
            self._reset_current_vmd_tracking()
        self._vmd_pending_focus_controller = False
        self.vmd_status.setText("VMD 轨迹准备或启动失败")
        self._append_analysis_log(f"VMD 失败：{message}")
        failure_log = self._write_vmd_failure_log(message)
        if failure_log is not None:
            self._vmd_launch_log = failure_log
            self._append_analysis_log(f"VMD 失败日志：{failure_log}")
            self._update_vmd_buttons()
        QMessageBox.critical(self, "VMD 任务失败", message)

    @Slot(str)
    def _on_vmd_cancelled(self, message: str) -> None:
        if self._vmd_pending_focus_controller:
            self._reset_current_vmd_tracking()
        self._vmd_pending_focus_controller = False
        self.vmd_status.setText("VMD 轨迹准备已停止；已完成阶段可复用")
        self._append_analysis_log(message)

    def _vmd_session_finished(self) -> None:
        self._vmd_thread = None
        self._vmd_worker = None
        self._vmd_eta_timer.stop()
        self._update_vmd_timing()
        self._vmd_started_monotonic = None
        self._update_vmd_buttons()

    def _reset_current_vmd_tracking(self) -> None:
        """Forget control metadata without terminating an external VMD process."""
        self._current_vmd_pid = None
        self._current_vmd_mode = None
        self._current_vmd_focus_controller = False
        self._current_vmd_focus_token = None
        self._current_vmd_topology_fingerprint = None
        self._current_vmd_atom_count = None
        self._current_vmd_signature = None
        self._current_vmd_manifest = None
        self.vmd_residue_status.setText(
            "尚未连接支持实时重点残基更新的 VMD 会话。"
        )

    def _clear_focus_ack_wait(self) -> None:
        self._focus_ack_timer.stop()
        self._focus_ack_token = None
        self._focus_ack_revision = None
        self._focus_ack_expected_representations = None
        self._focus_ack_deadline = 0.0

    def _focus_live_failure(self, title: str, message: str) -> None:
        self._clear_focus_ack_wait()
        self.vmd_residue_status.setText(message)
        self._append_analysis_log(f"VMD · 重点残基实时更新失败：{message}")
        QMessageBox.warning(self, title, message)

    def _apply_residue_focus_to_current_vmd(self, snapshot: object) -> None:
        selected = self._focus_snapshot_for_action(snapshot)
        if selected is None or selected.focus is None:
            return
        if self._focus_ack_timer.isActive():
            QMessageBox.information(
                self, "正在等待 VMD", "上一条重点残基更新仍在等待 VMD 确认。",
            )
            return
        if self._current_vmd_pid is None or not _process_is_alive(self._current_vmd_pid):
            self._reset_current_vmd_tracking()
            self._focus_live_failure(
                "当前 VMD 已关闭",
                "没有仍在运行的本会话 VMD；请按当前选择重新打开 VMD。",
            )
            return
        if self._current_vmd_mode != "processed":
            self._show_raw_focus_refusal(self)
            return
        if not self._current_vmd_focus_controller:
            self._focus_live_failure(
                "当前 VMD 不支持实时更新",
                "当前打开的是旧版或未启用重点残基控制器的会话；"
                "请使用“按当前选择打开 VMD”。",
            )
            return
        if self._vmd_session_dir is None or not self._vmd_session_dir.is_dir():
            self._focus_live_failure("会话目录缺失", "当前 VMD 会话目录不可用，请重新打开。")
            return
        try:
            topology = Path(getattr(self._inputs, "topology"))
            current_fingerprint = _topology_content_fingerprint(topology)
        except (OSError, TypeError, ValueError) as exc:
            self._focus_live_failure("TPR 校验失败", f"无法验证当前 TPR：{exc}")
            return
        if (
            self._residue_catalog_fingerprint != current_fingerprint
            or self._current_vmd_topology_fingerprint != current_fingerprint
        ):
            self._focus_live_failure(
                "TPR 与 VMD 会话不一致",
                "当前 TPR 内容、残基目录或 VMD 会话指纹不一致；请重新准备会话。",
            )
            return
        catalog_atom_count = getattr(
            self._residue_catalog, "topology_atom_count", None
        )
        if (
            type(catalog_atom_count) is not int
            or catalog_atom_count <= 0
            or catalog_atom_count != self._current_vmd_atom_count
        ):
            self._focus_live_failure(
                "System 原子数不一致",
                "TPR 残基目录原子数与当前 VMD 结构不同；请重新准备会话。",
            )
            return
        try:
            from analysis.vmd_residue_focus import (
                parse_focus_state,
                update_focus_state,
            )

            before = parse_focus_state(
                self._vmd_session_dir / "selected_residues.state"
            )
            if before.token != self._current_vmd_focus_token:
                raise ValueError("会话令牌已经变化")
            revision = update_focus_state(self._vmd_session_dir, selected.focus)
            after = parse_focus_state(
                self._vmd_session_dir / "selected_residues.state"
            )
            if (
                after.token != self._current_vmd_focus_token
                or after.revision != revision
            ):
                raise ValueError("写入后的令牌或 revision 校验失败")
        except Exception as exc:  # noqa: BLE001 - protocol boundary
            self._focus_live_failure(
                "无法发布重点残基状态", f"实时状态写入失败：{exc}"
            )
            return
        self._focus_ack_token = after.token
        self._focus_ack_revision = revision
        self._focus_ack_expected_representations = len(selected.focus.groups)
        self._focus_ack_deadline = time.monotonic() + 5.0
        self.vmd_residue_status.setText(
            f"已发布 revision {revision}；正在等待当前 VMD 确认…"
        )
        self._focus_ack_timer.start()

    def _poll_focus_ack(self) -> None:
        token = self._focus_ack_token
        revision = self._focus_ack_revision
        expected_representations = self._focus_ack_expected_representations
        if (
            token is None
            or revision is None
            or expected_representations is None
            or self._vmd_session_dir is None
        ):
            self._clear_focus_ack_wait()
            return
        if self._current_vmd_pid is None or not _process_is_alive(self._current_vmd_pid):
            self._reset_current_vmd_tracking()
            self._focus_live_failure(
                "VMD 已关闭", "等待确认时当前 VMD 进程已退出。"
            )
            return
        from analysis.vmd_residue_focus import read_focus_ack

        ack = read_focus_ack(self._vmd_session_dir)
        if (
            ack is not None
            and ack.token == token
            and ack.revision == revision
            and ack.representation_count == expected_representations
        ):
            self._clear_focus_ack_wait()
            message = (
                f"VMD 已应用 revision {revision}；保持在第 {ack.frame} 帧；"
                f"AutoGMX 重点残基表示 {ack.representation_count} 个。"
            )
            self.vmd_residue_status.setText(message)
            self._append_analysis_log(f"VMD · {message}")
            return
        if time.monotonic() >= self._focus_ack_deadline:
            self._focus_live_failure(
                "VMD 实时更新超时",
                f"5 秒内未收到令牌与 revision {revision} 完全匹配的确认；"
                "轨迹仍可继续播放，请重新打开重点残基 VMD 会话后再试。",
            )

    def _open_vmd_session_dir(self) -> None:
        if self._vmd_session_dir is not None and self._vmd_session_dir.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._vmd_session_dir)))

    def _open_vmd_launch_log(self) -> None:
        if self._vmd_launch_log is not None and self._vmd_launch_log.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._vmd_launch_log)))
        else:
            QMessageBox.information(self, "VMD 日志尚未生成", "请先启动一次 VMD 会话。")

    def _write_vmd_failure_log(self, message: str) -> Path | None:
        output_dir = getattr(self, "_vmd_output_dir", None)
        if output_dir is None:
            return None
        output = Path(output_dir)
        path = output / "vmd_session" / "vmd_failure.log"
        command_log = output / "logs" / "commands.log"
        lines = [
            "AutoGMX VMD 完整轨迹失败日志",
            "=" * 72,
            f"时间：{datetime.now().astimezone().isoformat()}",
            f"输出目录：{output}",
            f"已完成进度：{self._vmd_progress_percent:.1f}%",
            "",
            "错误：",
            message,
        ]
        if command_log.is_file():
            try:
                tail = read_log_tail(command_log, 128_000)
                lines.extend(["", "最近的 GROMACS 命令记录：", tail])
            except OSError as exc:
                lines.extend(["", f"无法读取命令日志：{exc}"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            return None
        return path

    # --- selected-residue dynamics -------------------------------------
    def _start_residue_dynamics(self, snapshot: object) -> None:
        if self._input_read_pending():
            self.stage_label.setText("正在读取输入，请等扫描和拓扑检测完成。")
            return
        if self._residue_dynamics_thread is not None:
            QMessageBox.information(
                self, "重点残基分析进行中", "请等待当前重点残基分析完成或安全停止。",
            )
            return
        if self._thread is not None or self._vmd_thread is not None:
            QMessageBox.information(
                self,
                "大型轨迹任务正在运行",
                "为避免同时读取大型轨迹，请先等待当前分析/VMD 准备完成或安全停止。",
            )
            return
        selected = self._focus_snapshot_for_action(snapshot)
        if selected is None or selected.focus is None:
            return
        if (
            self._inputs is None
            or self._inputs.topology is None
            or self._inputs.trajectory is None
        ):
            QMessageBox.warning(
                self, "输入不完整", "重点残基分析需要 TPR 和 XTC/TRR/TNG 轨迹。",
            )
            return
        if self._analysis_env_ready is not True:
            QMessageBox.warning(
                self,
                "分析环境尚未就绪",
                "请先等待“分析软件与环境”检查通过；如需安装缺失组件，请点击“下载 / 修复…”。",
            )
            return
        try:
            output_dir = self._resolved_analysis_output_dir()
        except ValueError as exc:
            QMessageBox.warning(self, "输出目录不可用", str(exc))
            return
        if self._current_vmd_pid is not None and not _process_is_alive(
            self._current_vmd_pid
        ):
            self._reset_current_vmd_tracking()
        clear_stop_request(output_dir, "residue_dynamics")
        detection = self._vmd_protein_chain_detection
        thread = QThread(self)
        worker = ResidueDynamicsWorker(
            topology=Path(self._inputs.topology),
            trajectory=Path(self._inputs.trajectory),
            coordinates=(
                Path(self._inputs.coordinates)
                if self._inputs.coordinates is not None else None
            ),
            ligand_resnames=tuple(self._inputs.ligand_resnames),
            catalog=self._residue_catalog,
            selected_keys=tuple(entry.key for entry in selected.entries),
            reference=selected.reference,
            topology_fingerprint=self._residue_catalog_fingerprint,
            active_vmd_pid=self._current_vmd_pid,
            active_vmd_mode=self._current_vmd_mode,
            active_vmd_signature=self._current_vmd_signature,
            active_vmd_manifest=self._current_vmd_manifest,
            active_vmd_topology_fingerprint=(
                self._current_vmd_topology_fingerprint
            ),
            analysis_output_dir=output_dir,
            gmx=self._default_gmx(),
            multimer_mode=self.multimer_mode.isChecked(),
            detected_protein_chain_count=getattr(detection, "count", None),
            multimer_detection_source=getattr(detection, "source", "unavailable"),
            analyze_interactions=selected.analyze_interactions,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_residue_dynamics_progress)
        worker.referenceResolved.connect(self._on_residue_reference_resolved)
        worker.finished.connect(self._on_residue_dynamics_done)
        worker.failed.connect(self._on_residue_dynamics_failed)
        worker.cancelled.connect(self._on_residue_dynamics_cancelled)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.cancelled.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        worker.cancelled.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._residue_dynamics_finished)
        self._residue_dynamics_thread = thread
        self._update_manual_comparison_button()
        self._residue_dynamics_worker = worker
        self._residue_dynamics_output_dir = output_dir
        self._output_dir = output_dir
        self._residue_dynamics_cancel_requested = False
        self.residue_focus_panel.set_resolved_reference(None)
        if selected.analyze_interactions:
            self.residue_analysis_status.setText(
                f"正在分析 {len(selected.entries)} 个重点残基；"
                "将额外计算所选氨基酸之间的距离、接触和氢键。"
            )
        else:
            self.residue_analysis_status.setText(
                f"正在分析 {len(selected.entries)} 个重点残基；数值计算使用全部保存帧。"
            )
        self.stage_label.setText("正在分析重点残基变化")
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("重点残基 · 0.0%")
        self.progress.setVisible(True)
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(True)
        self.stop_analysis_button.setText("安全停止重点残基分析")
        self._append_analysis_log(
            "重点残基分析启动："
            + ", ".join(
                f"{entry.chain_label}:{entry.resname}{entry.resid}"
                for entry in selected.entries
            )
            + (
                "；已勾选所选残基间距离、接触和氢键分析。"
                if selected.analyze_interactions
                else "；未勾选残基间相互作用分析。"
            )
        )
        self._set_analysis_busy()
        thread.start()

    @Slot(str, float)
    def _on_residue_dynamics_progress(self, message: str, percent: float) -> None:
        value = min(100.0, max(0.0, float(percent)))
        self.progress.setValue(round(value * 10))
        self.progress.setFormat(f"重点残基 · {value:.1f}%")
        self.stage_label.setText(message)
        self.residue_analysis_status.setText(message)
        self._append_analysis_log(f"重点残基 · [{value:5.1f}%] {message}")

    @Slot(object)
    def _on_residue_reference_resolved(self, resolved: object) -> None:
        self.residue_focus_panel.set_resolved_reference(resolved)
        frame = getattr(resolved, "frame_number", "未知")
        time_ps = getattr(resolved, "time_ps", None)
        time_text = (
            f"{float(time_ps) / 1000.0:.6g} ns"
            if time_ps is not None else "时间未知"
        )
        self._append_analysis_log(
            f"重点残基 · 实际参考为第 {frame} 帧（{time_text}）。"
        )

    @Slot(object)
    def _on_residue_dynamics_done(self, summary: object) -> None:
        result = summary if isinstance(summary, dict) else {}
        interactions = result.get("interactions")
        interaction_record = interactions if isinstance(interactions, dict) else {}
        interaction_requested = interaction_record.get("requested") is True
        self.progress.setValue(1000)
        self.progress.setFormat("重点残基 · 100.0% · 完成")
        if interaction_requested:
            self.stage_label.setText("重点残基及相互作用分析完成")
            self.residue_analysis_status.setText(
                "所选残基的 RMSD、RMSF、质心位移、二面角及已勾选的残基间相互作用分析已生成。"
            )
        else:
            self.stage_label.setText("重点残基分析完成")
            self.residue_analysis_status.setText(
                "重点残基数值、nm/Å/双单位图和角度图已生成。"
            )
        resolved = result.get("resolved_reference")
        if resolved is not None:
            self.residue_focus_panel.set_resolved_reference(resolved)
        for key in (
            "timeseries_csv", "rmsf_csv", "manifest", "report",
            "selection_manifest", "report_path",
        ):
            path = result.get(key)
            if path:
                self._append_analysis_log(f"重点残基 · {key}: {path}")
        plot_paths = result.get("plot_paths") or result.get("plots") or ()
        self._append_analysis_log(
            f"重点残基分析完成；图表 {len(plot_paths)} 个；"
            f"缓存复用={'是' if result.get('cache_reused') else '否'}。"
        )
        if interaction_requested:
            for key in ("manifest", "report"):
                path = interaction_record.get(key)
                if path:
                    self._append_analysis_log(
                        f"重点残基相互作用 · {key}: {path}"
                    )
            raw_outputs = interaction_record.get("outputs", ())
            interaction_outputs = (
                tuple(raw_outputs)
                if isinstance(raw_outputs, (list, tuple))
                else ()
            )
            plot_suffixes = {".png", ".pdf", ".svg", ".tif", ".tiff"}
            interaction_plot_count = sum(
                Path(str(path)).suffix.lower() in plot_suffixes
                for path in interaction_outputs
            )
            interaction_cache_reused = bool(
                interaction_record.get(
                    "cache_reused", result.get("cache_reused", False)
                )
            )
            self._append_analysis_log(
                "重点残基相互作用分析完成；"
                f"状态={interaction_record.get('status', '未知')}；"
                f"配对 {int(interaction_record.get('pair_count', 0))} 对；"
                f"图表 {interaction_plot_count} 个；"
                f"缓存复用={'是' if interaction_cache_reused else '否'}。"
            )
            raw_warnings = interaction_record.get("warnings") or result.get(
                "warnings", ()
            )
            interaction_warnings = (
                (raw_warnings,)
                if isinstance(raw_warnings, str)
                else tuple(raw_warnings)
                if isinstance(raw_warnings, (list, tuple))
                else ()
            )
            for warning in interaction_warnings:
                self._append_analysis_log(
                    f"重点残基相互作用 · 警告：{warning}"
                )
        self.open_output_button.setEnabled(True)

    @Slot(str)
    def _on_residue_dynamics_failed(self, message: str) -> None:
        self.stage_label.setText("重点残基分析失败")
        self.progress.setFormat("重点残基分析失败")
        self.residue_analysis_status.setText(f"重点残基分析失败：{message}")
        self._append_analysis_log(f"重点残基分析失败：{message}")
        QMessageBox.critical(self, "重点残基分析失败", message)

    @Slot(str)
    def _on_residue_dynamics_cancelled(self, message: str) -> None:
        self._residue_dynamics_cancel_requested = True
        self.stage_label.setText("重点残基分析已安全停止")
        self.progress.setFormat("重点残基分析已停止")
        self.residue_analysis_status.setText(
            "重点残基分析已安全停止；未完成的临时结果没有提升为最终结果。"
        )
        self._append_analysis_log(message)

    def _residue_dynamics_finished(self) -> None:
        self._residue_dynamics_thread = None
        self._update_manual_comparison_button()
        self._residue_dynamics_worker = None
        self._residue_dynamics_output_dir = None
        self.stop_analysis_button.setEnabled(False)
        self.stop_analysis_button.setText("安全停止并保留断点")
        self._queue_analysis_start_refresh()
        self._set_analysis_busy()

    # --- private analysis environment ------------------------------------
    def _check_analysis_environment(self) -> None:
        self._start_analysis_environment_process(repair=False)

    def _repair_analysis_environment(self) -> None:
        if self._closing or self._repair_after_env_check or (
            self._analysis_env_process is not None and self._analysis_env_current_repair
        ):
            return
        answer = QMessageBox.question(
            self, "确认联网修复分析环境",
            "AutoGMX 会先检测本地分析环境。如有缺失或无法导入的分析组件，"
            "将联网下载并尝试修复。\n\n"
            f"目标环境：{RUNTIME_PREFIX}\n\n允许联网修复吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._start_analysis_environment_process(repair=True)

    @Slot()
    def _force_stop_analysis_environment(self) -> None:
        process = self._analysis_env_process
        if (os.name != "nt" or process is None or process.state() != QProcess.Running
                or self._analysis_env_force_requested):
            return
        operation = "下载 / 修复" if self._analysis_env_current_repair else "检测"
        detail = (
            "安装可能只完成了一部分。停止后，请先点击「重新检测」。"
            if self._analysis_env_current_repair else "停止后可以重新检测。"
        )
        if QMessageBox.question(
            self, "强制停止分析环境任务",
            f"立即结束当前分析环境{operation}及其子进程？\n\n{detail}",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        if process is not self._analysis_env_process or process.state() != QProcess.Running:
            return
        self._analysis_env_force_requested = True
        self._analysis_env_continuation_generation += 1
        run = self._analysis_log_run
        if self._run_after_env_repair:
            self.stage_label.setText("已取消等待环境检测的分析启动")
            if run is not None and self._frozen_single_request is not None:
                run.stopping_environment = process
                self._analysis_cancel_requested = True
                self.stop_analysis_button.setEnabled(False)
                self.resume_analysis_button.setEnabled(False)
        self._run_after_env_repair = False
        self._repair_after_env_check = False
        self._analysis_env_timer.stop()
        self.force_stop_analysis_env.setEnabled(False)
        self.repair_analysis_env.setEnabled(False)
        self.analysis_env_status.setText("正在强制停止分析环境任务…")
        self.analysis_env_progress.setFormat("正在强制停止…")
        # The Windows installer process's private job ends its children on exit.
        process.kill()

    def _start_analysis_environment_process(
        self, *, repair: bool, resume_analysis: bool = False,
    ) -> None:
        run = self._analysis_log_run
        if run is not None and run.stopping_environment is not None:
            return
        if self._analysis_env_process is not None:
            if self._analysis_env_force_requested:
                return
            if repair and not self._analysis_env_current_repair:
                self._repair_after_env_check = True
                self._analysis_env_stage_text = "检测完成后按确认修复"
                self.repair_analysis_env.setEnabled(False)
                self.analysis_env_status.setText(
                    "已确认联网修复；检测完成后处理缺失组件。"
                )
                self.log.appendPlainText("· 已确认联网修复，等待当前环境检测结束。")
            if resume_analysis:
                self._run_after_env_repair = True
            return
        self._run_after_env_repair = resume_analysis
        if repair:
            self._repair_after_env_check = False
        self._analysis_env_current_repair = repair
        self._analysis_env_request_identity = self._analysis_environment_identity()
        self._analysis_env_verified_identity = None
        self._analysis_env_ready = None
        self._analysis_environment_payload = {}
        self._queue_analysis_start_refresh()
        self._analysis_env_output_buffer = ""
        self._analysis_env_transcript = []
        self._hide_analysis_environment_failure_log()
        record = RUNTIME_PREFIX / "install" / "analysis-environment.json"
        try:
            stat = record.stat()
            self._analysis_env_record_before = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            self._analysis_env_record_before = None
        self._analysis_env_stage_text = (
            "修复分析组件" if repair else "检测分析环境"
        )
        # Keep the repair action clickable during the automatic read-only
        # check; clicking it queues repair instead of silently discarding it.
        self.repair_analysis_env.setEnabled(not repair)
        self.analysis_env_status.setText(
            "正在复检分析环境，经确认后可下载缺失组件…"
            if repair else "正在检查 Python 绘图/统计库和 GROMACS 分析命令…"
        )
        arguments = [
            str(ROOT / "install.py"), "analysis-environment",
            "--prefix", str(RUNTIME_PREFIX),
        ]
        if repair:
            arguments.append("--repair")
        if os.name == "nt":
            arguments.append("--own-windows-process-tree")
        try:
            self._analysis_env_control = tempfile.TemporaryDirectory(prefix="autogmx-analysis-env-")
            arguments.extend(["--cancel-file", str(Path(self._analysis_env_control.name) / "stop")])
            program, process_args = script_process_command(arguments)
        except (OSError, ValueError) as exc:
            self._analysis_environment_start_failed(str(exc))
            return

        self.analysis_env_progress.setRange(0, 100)
        self.analysis_env_progress.setValue(0)
        self.analysis_env_progress.setFormat(
            "准备下载 / 修复…" if repair else "准备检测…"
        )
        self.analysis_env_progress.setVisible(True)
        self._analysis_env_started_monotonic = time.monotonic()
        self._analysis_env_timer.start()
        self.log.appendPlainText(
            "· 已启动分析环境修复进程，请勿关闭 AutoGMX。"
            if repair else "· 已启动分析环境检测进程。"
        )
        process = QProcess(self)
        self._analysis_env_process = process
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(
            lambda: self._read_analysis_environment_output()
            if self._analysis_env_process is process else None
        )
        self._connect_analysis_environment_exit(process)
        process.started.connect(self._analysis_environment_process_started)
        process.start(program, process_args)

    @Slot()
    def _analysis_environment_process_started(self) -> None:
        if self.sender() is self._analysis_env_process:
            self.force_stop_analysis_env.setEnabled(os.name == "nt")
            self.log.appendPlainText(
                "· 修复进程已运行；如需下载可能需要数分钟。"
                if self._analysis_env_current_repair else "· 正在执行本地分析环境检测。"
            )

    def _connect_analysis_environment_exit(self, process: QProcess) -> None:
        process.finished.connect(self._analysis_environment_process_finished, Qt.UniqueConnection)
        process.errorOccurred.connect(self._analysis_environment_process_error, Qt.UniqueConnection)

    @Slot(int, QProcess.ExitStatus)
    def _analysis_environment_process_finished(self, code, status) -> None:
        if self.sender() is self._analysis_env_process:
            self._analysis_environment_finished(code, self._analysis_env_current_repair,
                                                crashed=status == QProcess.CrashExit)

    def _clear_analysis_environment_control(self) -> None:
        control = self._analysis_env_control
        self._analysis_env_control = None
        if control is not None:
            try:
                control.cleanup()
            except OSError as exc:
                self.log.appendPlainText(f"环境停止信号目录无法清理：{exc}")

    def _read_analysis_environment_output(self) -> None:
        if not self._analysis_env_process:
            return
        text = bytes(
            self._analysis_env_process.readAllStandardOutput()
        ).decode("utf-8", "replace")
        if not text:
            return
        self._analysis_env_output_buffer += text.replace("\r\n", "\n")
        lines = self._analysis_env_output_buffer.split("\n")
        self._analysis_env_output_buffer = lines.pop()
        for line in lines:
            self._consume_analysis_environment_line(line)

    def _consume_analysis_environment_line(self, line: str) -> None:
        payload = parse_progress_line(line)
        if payload is not None:
            percent = max(0, min(100, int(payload.get("percent", 0) or 0)))
            stage = str(payload.get("stage") or "处理分析环境")
            detail = str(payload.get("detail") or "").strip()
            transcript_line = f"[{percent:3d}%] {stage}"
            if detail:
                transcript_line += "：" + detail
            self._analysis_env_transcript.append(transcript_line)
            if self._analysis_env_force_requested:
                return
            self._analysis_env_stage_text = stage
            self.analysis_env_progress.setRange(0, 100)
            self.analysis_env_progress.setValue(percent)
            self.analysis_env_progress.setFormat(f"{percent}% · {stage}")
            elapsed = float(payload.get("elapsed_seconds", 0) or 0)
            suffix = f"；{detail}" if detail else ""
            self.analysis_env_status.setText(
                f"{stage}；已耗时 {format_wall_time(elapsed)}{suffix}"
            )
            return
        if line.strip():
            # Keep auditable installer output in the GUI without a terminal.
            rendered = line.rstrip()
            self._analysis_env_transcript.append(rendered)
            self._analysis_env_transcript = self._analysis_env_transcript[-1200:]
            self.log.appendPlainText(rendered)

    def _analysis_environment_log_path(self) -> Path:
        return RUNTIME_PREFIX / "install" / "install.log"

    def _hide_analysis_environment_failure_log(self) -> None:
        self.analysis_env_failure_log.setVisible(False)
        for button in (
            self.toggle_analysis_env_log,
            self.copy_analysis_env_log,
            self.open_analysis_env_log,
        ):
            button.setVisible(False)

    def _show_analysis_environment_failure_log(
        self,
        *,
        code: int | None,
        summary: str,
        payload: dict[str, object] | None = None,
    ) -> None:
        data = payload or {}
        log_path = self._analysis_environment_log_path()
        record_path = RUNTIME_PREFIX / "install" / "analysis-environment.json"
        missing_python = ", ".join(
            str(item) for item in data.get("missing_python_modules", [])  # type: ignore[union-attr]
        )
        missing_gmx = ", ".join(
            str(item) for item in data.get("missing_gromacs_commands", [])  # type: ignore[union-attr]
        )
        lines = [
            "分析环境操作未完成",
            "=" * 72,
            f"退出码：{code if code is not None else '未启动'}",
            f"摘要：{summary}",
        ]
        if missing_python:
            lines.append("缺少 Python 组件：" + missing_python)
        if data.get("python_probe_error"):
            lines.append("Python 探针错误：" + str(data["python_probe_error"]))
        if missing_gmx:
            lines.append("缺少 GROMACS 命令：" + missing_gmx)
        lines.extend([
            f"环境状态记录：{record_path}",
            f"完整环境日志：{log_path}",
            "",
            "最近的环境子进程输出：",
            "-" * 72,
        ])
        transcript = self._analysis_env_transcript[-180:]
        if transcript:
            lines.extend(transcript)
        elif log_path.is_file():
            try:
                with log_path.open("rb") as handle:
                    size = log_path.stat().st_size
                    if size > 128 * 1024:
                        handle.seek(size - 128 * 1024)
                    lines.extend(
                        handle.read().decode("utf-8", "replace").splitlines()[-180:]
                    )
            except OSError as exc:
                lines.append(f"无法读取完整日志：{exc}")
        else:
            lines.append("子进程没有产生可读取的输出。")
        self.analysis_env_failure_log.setPlainText("\n".join(lines))
        self.analysis_env_failure_log.setVisible(True)
        self.toggle_analysis_env_log.setText("收起失败日志")
        for button in (
            self.toggle_analysis_env_log,
            self.copy_analysis_env_log,
            self.open_analysis_env_log,
        ):
            button.setVisible(True)
        self.open_analysis_env_log.setEnabled(log_path.is_file())
        self.analysis_env_failure_log.verticalScrollBar().setValue(0)

    def _toggle_analysis_environment_failure_log(self) -> None:
        visible = not self.analysis_env_failure_log.isVisible()
        self.analysis_env_failure_log.setVisible(visible)
        self.toggle_analysis_env_log.setText(
            "收起失败日志" if visible else "展开失败日志"
        )

    def _copy_analysis_environment_failure_log(self) -> None:
        text = self.analysis_env_failure_log.toPlainText()
        if text:
            QApplication.clipboard().setText(text)
            self.copy_analysis_env_log.setText("已复制")
            QTimer.singleShot(
                1500,
                lambda: self.copy_analysis_env_log.setText("复制失败日志"),
            )

    def _open_analysis_environment_log(self) -> None:
        path = self._analysis_environment_log_path()
        if path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(
                self, "日志尚未生成", f"没有找到完整日志：\n{path}",
            )

    def _update_analysis_environment_elapsed(self) -> None:
        if self._analysis_env_started_monotonic is None:
            return
        elapsed = time.monotonic() - self._analysis_env_started_monotonic
        stage = self._analysis_env_stage_text or "处理分析环境"
        percent = self.analysis_env_progress.value()
        hint = "；首次下载通常需要 2–15 分钟" if self._analysis_env_current_repair else ""
        self.analysis_env_status.setText(
            f"{stage}（{percent}%）；已耗时 {format_wall_time(elapsed)}{hint}"
        )

    @Slot(QProcess.ProcessError)
    def _analysis_environment_process_error(self, error) -> None:
        if self.sender() is not self._analysis_env_process:
            return
        if error != QProcess.FailedToStart:
            if not (error == QProcess.Crashed and self._analysis_env_force_requested):
                self.log.appendPlainText(f"· 分析环境进程错误：{error}")
            return
        self._analysis_environment_start_failed(
            "子进程无法启动。请检查 AutoGMX 控制台组件和安装记录是否完整。"
        )

    def _analysis_environment_start_failed(self, detail: str) -> None:
        process = self._analysis_env_process
        run = self._analysis_log_run
        stopping = process is not None and run is not None and run.stopping_environment is process
        if stopping and process.state() != QProcess.NotRunning:
            return
        self._analysis_env_process = None
        self._queue_analysis_start_refresh()
        self._analysis_env_force_requested = False
        self.force_stop_analysis_env.setEnabled(False)
        self._repair_after_env_check = False
        self._run_after_env_repair = False
        self._clear_analysis_environment_control()
        if process is not None:
            process.deleteLater()
        self._analysis_env_timer.stop()
        self._analysis_env_started_monotonic = None
        self._analysis_env_ready = False
        self.repair_analysis_env.setEnabled(True)
        self.analysis_env_progress.setRange(0, 100)
        self.analysis_env_progress.setVisible(True)
        self.analysis_env_progress.setFormat("启动失败")
        self.analysis_env_status.setText("分析环境操作没有启动：" + detail)
        self.log.appendPlainText("· 分析环境操作没有启动：" + detail)
        self._analysis_env_transcript.append("启动失败：" + detail)
        self._show_analysis_environment_failure_log(
            code=None,
            summary=detail,
        )
        if stopping:
            self._finish_environment_stop(run)
        elif self._frozen_single_request is not None:
            self._on_single_freeze_failed("分析环境准备失败：" + detail)

    def _analysis_environment_finished(self, code: int, was_repair: bool, *, crashed: bool = False) -> None:
        process = self._analysis_env_process
        if process is None:
            return
        run = self._analysis_log_run
        stopping = run is not None and run.stopping_environment is process
        if stopping and process.state() != QProcess.NotRunning:
            return
        self._read_analysis_environment_output()
        if self._analysis_env_output_buffer.strip():
            self._consume_analysis_environment_line(
                self._analysis_env_output_buffer.rstrip(),
            )
        self._analysis_env_output_buffer = ""
        self._analysis_env_process = None
        self._queue_analysis_start_refresh()
        self._clear_analysis_environment_control()
        process.deleteLater()
        self._analysis_env_timer.stop()
        self._analysis_env_started_monotonic = None
        self.force_stop_analysis_env.setEnabled(False)
        if self._analysis_env_force_requested:
            self._analysis_env_force_requested = False
            self._analysis_env_record_before = None
            self._analysis_env_ready = False
            self.repair_analysis_env.setEnabled(True)
            message = "分析环境任务已强制停止。"
            if was_repair:
                message += "安装可能未完成。"
            self.analysis_env_progress.setFormat("已强制停止")
            self.analysis_env_status.setText(message + "可点击「重新检测」。")
            self.log.appendPlainText("· " + message)
            if stopping:
                self._finish_environment_stop(run, forced=True)
            return
        if stopping:
            self._analysis_env_record_before = None
            self._analysis_env_ready = False
            self.repair_analysis_env.setEnabled(True)
            try:
                if crashed or code not in (0, AnalysisEnvironmentCancelled.exit_code):
                    detail = f"环境准备在停止期间退出，退出码 {code}。"
                    self.analysis_env_progress.setFormat(f"未就绪 · 退出码 {code}")
                    self.analysis_env_status.setText(detail)
                    self._show_analysis_environment_failure_log(code=code, summary=detail)
                else:
                    self.analysis_env_progress.setFormat("已停止")
                    self.analysis_env_status.setText("分析环境准备已停止，可重新检测。")
            finally:
                self._finish_environment_stop(run)
            return
        record = RUNTIME_PREFIX / "install" / "analysis-environment.json"
        payload: dict[str, object] = {}
        try:
            stat = record.stat()
            current_record = (stat.st_mtime_ns, stat.st_size)
            if current_record != self._analysis_env_record_before:
                payload = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        self._analysis_env_record_before = None
        dispatch_identity = self._analysis_env_request_identity
        current_identity = self._analysis_environment_identity()
        # A confirmed repair may install Python into the same captured prefix.
        same_environment = bool(dispatch_identity and current_identity and (
            dispatch_identity == current_identity or
            (was_repair and dispatch_identity[:3] == current_identity[:3])
        ))
        ready = bool(same_environment and not crashed and code == 0 and payload.get("core_ready")
                     and current_identity[2] is not None and current_identity[3] is not None
                     and current_identity[2] == executable_stamp(str(payload.get("gromacs_command") or ""))
                     and current_identity[1] == str(Path(str(payload.get("environment_prefix") or "")).resolve()))
        if same_environment:
            self._analysis_env_verified_identity = current_identity
            self._analysis_environment_payload = payload
            self._analysis_environment_record_stamp = file_stamp(record)
        self._queue_analysis_start_refresh()
        self._analysis_env_ready = ready
        self._update_vmd_buttons()
        self.repair_analysis_env.setEnabled(not ready)
        resume_requested = self._run_after_env_repair
        queued_repair = self._repair_after_env_check
        continuation_generation = self._analysis_env_continuation_generation

        def continue_if_current(callback) -> None:
            if (
                continuation_generation == self._analysis_env_continuation_generation
                and not self._analysis_cancel_requested
            ):
                callback()
        if ready:
            self._repair_after_env_check = False
            self._hide_analysis_environment_failure_log()
            self.analysis_env_progress.setRange(0, 100)
            self.analysis_env_progress.setValue(100)
            self.analysis_env_progress.setFormat("100% · 分析环境已就绪")
            repaired = bool(was_repair and payload.get("repair_performed"))
            self.analysis_env_status.setText(
                "分析环境已就绪：GROMACS 分析命令及 NumPy、SciPy、Pandas、"
                "Matplotlib、Seaborn、Plotly、Pillow、Jinja2、Markdown、"
                "MDAnalysis、ImageIO 与私有 FFmpeg 已真实导入验证。"
                + (" 本次已执行修复并通过复检。" if repaired else "")
            )
            self._queue_analysis_start_refresh()
            if self._run_after_env_repair:
                self._run_after_env_repair = False
                if self._frozen_single_request is not None:
                    QTimer.singleShot(
                        0,
                        lambda: continue_if_current(self._start_frozen_single_analysis),
                    )
                else:
                    QTimer.singleShot(0, lambda: continue_if_current(self._run))
            return
        if (queued_repair and not was_repair and not crashed
                and payload.get("missing_python_modules") and not payload.get("python_probe_error")):
            self._repair_after_env_check = False
            self.analysis_env_status.setText(
                "检测到需要修复的组件，正在执行已确认的修复…"
            )
            QTimer.singleShot(
                0,
                lambda: continue_if_current(
                    lambda: self._start_analysis_environment_process(
                        repair=True, resume_analysis=resume_requested,
                    )
                ),
            )
            return
        self._run_after_env_repair = False
        self._repair_after_env_check = False
        self.analysis_env_progress.setRange(0, 100)
        self.analysis_env_progress.setFormat(f"未就绪 · 退出码 {code}")
        missing_python = ", ".join(
            str(item) for item in payload.get("missing_python_modules", [])  # type: ignore[union-attr]
        )
        missing_gmx = ", ".join(
            str(item) for item in payload.get("missing_gromacs_commands", [])  # type: ignore[union-attr]
        )
        probe_error = str(payload.get("python_probe_error") or "").strip()
        detail = "；".join(
            item for item in (
                "Python 探针执行失败，请查看日志" if probe_error else "",
                f"Python 包缺失或无法导入：{missing_python}" if missing_python else "",
                f"缺少 GROMACS 命令：{missing_gmx}" if missing_gmx else "",
                f"退出码 {code}",
            ) if item
        )
        operation = "分析环境修复" if was_repair else "本地分析环境检测"
        repair_hint = "。如需安装缺失组件，请点击“下载 / 修复…”并确认。" if missing_python else "。"
        self.analysis_env_status.setText(f"{operation}未通过：" + detail + repair_hint)
        self._show_analysis_environment_failure_log(
            code=code,
            summary=detail,
            payload=payload,
        )
        if resume_requested and self._frozen_single_request is not None:
            self._on_single_freeze_failed(f"{operation}未通过：" + detail + repair_hint)
        elif resume_requested:
            self.stage_label.setText("分析尚未开始。请先处理环境问题，再点击运行。")

    def _begin_analysis_log_run(self, output_dir: Path, *, owned_lease=None) -> int:
        old = self._analysis_log_run
        if old is not None:
            if old.owned_lease is not None or old.terminal_pending or old.completion_job is not None or (not old.cleanup_started and (old.finish_requested or self._thread is not None)):
                raise RuntimeError("previous analysis log run still owns work")
        # Bind first-new-run ownership before timer/log setup can fail. Other
        # callers retain their existing explicit lease-binding workflow.
        self._analysis_log_token += 1
        token = self._analysis_log_token
        run = AnalysisLogRun(token, Path(output_dir), owned_lease=owned_lease)
        self._analysis_log_run = run
        run.destroyed_callback = lambda _object=None, owned_run=run: _release_destroyed_analysis_log_run(owned_run)
        self.destroyed.connect(run.destroyed_callback)
        if old is not None:
            if old.destroyed_callback is not None:
                self.destroyed.disconnect(old.destroyed_callback)
                old.destroyed_callback = None
            _release_destroyed_analysis_log_run(old)
        previous = self._analysis_log_timer
        previous.stop()
        try:
            previous.timeout.disconnect(self._refresh_analysis_command_log)
        except (RuntimeError, TypeError):
            pass
        previous.deleteLater()
        self._analysis_session_log = None
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setProperty("autogmxAnalysisLogToken", token)
        timer.timeout.connect(self._refresh_analysis_command_log)
        self._analysis_log_timer = timer
        return token

    def _prepare_analysis_session_log(
        self,
        output_dir: Path,
        selection: list[str],
        *,
        append: bool = False,
    ) -> None:
        run = self._analysis_log_run
        if run is None or run.root != Path(output_dir):
            self._begin_analysis_log_run(output_dir)
            run = self._analysis_log_run
        log_dir = run.root / "logs"
        session_log = log_dir / "analysis_live.log"
        command_log = log_dir / "commands.log"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            existing_command_size = (
                command_log.stat().st_size if command_log.is_file() else 0
            )
            run.tail = CommandLogTail(command_log, start_offset=existing_command_size)
            header = [
                "AutoGMX 独立分析实时日志",
                "=" * 72,
                f"开始时间：{datetime.now().astimezone().isoformat()}",
                f"输出目录：{output_dir}",
                "所选分析：" + ", ".join(selection),
                "",
            ]
            if append:
                with session_log.open("a", encoding="utf-8") as handle:
                    if session_log.stat().st_size:
                        handle.write("\n")
                    handle.write("\n".join(header))
            else:
                session_log.write_text("\n".join(header), encoding="utf-8")
        except OSError as exc:
            run.live_path = None
            self._analysis_session_log = None
            self.log.appendPlainText(f"无法创建实时日志：{exc}")
            return
        run.live_path = session_log
        self._analysis_session_log = session_log
        self.analysis_log_path_label.setText(f"实时日志：{session_log}")
        self.analysis_log_path_label.setVisible(True)
        self.open_analysis_runtime_log_button.setVisible(True)
        self.copy_analysis_runtime_log_button.setVisible(True)

    def _append_analysis_log(self, message: str) -> None:
        stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        rendered = f"{stamp}  {message}"
        run = self._analysis_log_run
        if run is not None and run.message_id is not None:
            self.log.appendPlainText(rendered)
            path = run.live_path
            if path is not None:
                pending = rendered + "\n"
                if run.deferred_file_chars + len(pending) > 64 * 1024:
                    run.live_path = None
                    self._analysis_session_log = None
                    run.deferred_file_messages.clear()
                    run.deferred_file_chars = 0
                    notice = f"实时日志展示缓冲区已满，派生日志写入已停止：{path}"
                    self.analysis_log_path_label.setText(notice)
                    self.log.appendPlainText(notice)
                else:
                    run.deferred_file_messages.append(pending)
                    run.deferred_file_chars += len(pending)
            return
        self._write_rendered_analysis_log(rendered)

    def _write_rendered_analysis_log(self, rendered: str) -> None:
        self.log.appendPlainText(rendered)
        path = self._analysis_session_log
        if path is None:
            return
        try:
            with open_text_log(path, retry_delays=(0.015, 0.03, 0.06)) as handle:
                handle.write(rendered + "\n")
        except OSError as exc:
            # Keep the visible GUI log alive even if the selected output disk
            # becomes read-only or temporarily unavailable.
            self._analysis_session_log = None
            if self._analysis_log_run is not None and self._analysis_log_run.live_path == path:
                self._analysis_log_run.live_path = None
            self.analysis_log_path_label.setText(
                f"实时日志写入失败：{path}\n{exc}"
            )

    def _arm_analysis_log_timer(self, token: int, delay_ms: int) -> None:
        run = self._analysis_log_run
        if run is None or run.token != token or run.cleanup_started or self._closing:
            return
        self._analysis_log_timer.start(delay_ms)

    def _track_analysis_log_producer(self, thread: QThread, token: int) -> None:
        run = self._analysis_log_run
        if run is None or run.token != token:
            raise RuntimeError("analysis producer has no current log run")
        thread.setProperty("autogmxAnalysisLogToken", token)
        run.producer_threads.add(thread)
        run.worker_finished = False
        thread.finished.connect(self._on_analysis_log_producer_finished)

    def _untrack_unstarted_analysis_log_producer(self, thread: QThread) -> None:
        run = self._analysis_log_run
        if run is None or thread not in run.producer_threads:
            return
        run.producer_threads.remove(thread)
        run.worker_finished = not run.producer_threads
        if run.finish_requested and run.presentation_finished:
            self._finalize_analysis_log_run(run.token)

    @Slot()
    def _on_analysis_log_producer_finished(self) -> None:
        thread = self.sender()
        run = self._analysis_log_run
        if run is None or thread not in run.producer_threads:
            return
        if thread.property("autogmxAnalysisLogToken") != run.token:
            return
        run.producer_threads.remove(thread)
        run.worker_finished = not run.producer_threads
        if run.finish_requested and run.presentation_finished:
            self._finalize_analysis_log_run(run.token)

    @Slot()
    def _refresh_analysis_command_log(self, token: int | None = None) -> None:
        sender = self.sender()
        if sender is not None and hasattr(sender, "property"):
            token = sender.property("autogmxAnalysisLogToken")
        run = self._analysis_log_run
        if run is None or run.cleanup_started or self._closing:
            return
        if token is not None and token != run.token:
            return
        if run.tail is None:
            if run.finish_requested:
                run.presentation_finished = True
                self._finalize_analysis_log_run(run.token)
            return
        turn = run.tail.read_turn(
            stamp=datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
            now=time.monotonic(),
        )
        self._append_analysis_log_batch(turn.fragments, token=run.token)
        if turn.finished:
            run.presentation_finished = True
            self._finalize_analysis_log_run(run.token)
        else:
            delay = turn.retry_after_ms if turn.retry_after_ms is not None else (25 if turn.backlog or run.finish_requested else 1000)
            self._arm_analysis_log_timer(run.token, delay)

    def _append_analysis_log_batch(
        self, fragments: tuple[LogFragment, ...], *, token: int,
    ) -> None:
        run = self._analysis_log_run
        if run is None or run.token != token or not fragments:
            return
        text = "".join(fragment.text for fragment in fragments)
        assert len(text) <= 64 * 1024 - 1
        file_parts = []
        for fragment in fragments:
            file_parts.append(fragment.text)
            if fragment.ends_message and fragment.message_id == run.message_id and run.deferred_file_messages:
                file_parts.extend(run.deferred_file_messages)
                run.deferred_file_messages.clear()
                run.deferred_file_chars = 0
        path = run.live_path
        if path is not None:
            try:
                with open_text_log(path, retry_delays=(0.015, 0.03, 0.06)) as handle:
                    handle.write("".join(file_parts))
            except (OSError, UnicodeError) as exc:
                run.live_path = None
                self._analysis_session_log = None
                self.analysis_log_path_label.setText(f"实时日志写入失败：{path}\n{exc}")
        for fragment in fragments:
            if fragment.begins_message or run.message_cursor is None or run.message_id != fragment.message_id:
                cursor = self.log.textCursor()
                cursor.movePosition(QTextCursor.End)
                if cursor.position() and not cursor.atBlockStart():
                    cursor.insertText("\n")
            else:
                block = run.message_block
                cursor = run.message_cursor
                # Cursor positions are UTF-16 units, not Python character indexes.
                anchor_start = run.message_offset - len(run.message_anchor.encode("utf-16-le")) // 2
                anchor_cursor = QTextCursor(self.log.document())
                anchored = (
                    block is not None and block.isValid()
                    and block.userState() == run.message_block_state
                    and anchor_start >= 0
                    and run.message_offset <= block.length() - 1
                )
                if anchored:
                    anchor_cursor.setPosition(block.position() + anchor_start)
                    anchor_cursor.setPosition(block.position() + run.message_offset, QTextCursor.KeepAnchor)
                    anchored = anchor_cursor.selectedText() == run.message_anchor
                if not anchored:
                    cursor = self.log.textCursor()
                    cursor.movePosition(QTextCursor.End)
                    if cursor.position() and not cursor.atBlockStart():
                        cursor.insertText("\n")
                    if not run.evicted_hint_notice_shown:
                        self.analysis_log_path_label.setText(
                            self.analysis_log_path_label.text()
                            + "；旧命令提示已退出界面，完整原始日志："
                            + str(run.root / "logs" / "commands.log")
                        )
                        run.evicted_hint_notice_shown = True
                else:
                    cursor.setPosition(block.position() + run.message_offset)
            cursor.insertText(fragment.text)
            if fragment.ends_message:
                run.message_id = None
                run.message_cursor = None
                run.message_block = None
                run.message_block_state = -1
                run.message_offset = 0
                run.message_anchor = ""
            else:
                run.message_id = fragment.message_id
                run.message_cursor = cursor
                run.message_block = cursor.block()
                run.message_block_state = fragment.message_id & 0x7FFFFFFF
                run.message_block.setUserState(run.message_block_state)
                run.message_offset = cursor.positionInBlock()
                anchor_cursor = QTextCursor(cursor)
                anchor_cursor.movePosition(QTextCursor.StartOfBlock, QTextCursor.KeepAnchor)
                run.message_anchor = anchor_cursor.selectedText()[-32:]
            self.log.setTextCursor(cursor)
            self.log.ensureCursorVisible()

    def _open_analysis_runtime_log(self) -> None:
        path = self._analysis_session_log
        if path and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(
                self, "运行日志尚未生成", "当前没有可打开的分析运行日志。",
            )

    def _copy_analysis_runtime_log(self) -> None:
        text = self.log.toPlainText()
        if not text:
            return
        QApplication.clipboard().setText(text)
        self.copy_analysis_runtime_log_button.setText("已复制")
        QTimer.singleShot(
            1500,
            lambda: self.copy_analysis_runtime_log_button.setText("复制当前日志"),
        )

    # --- run --------------------------------------------------------------
    @staticmethod
    def _path_has_reparse_component(path: Path, *, stop: Path | None = None) -> bool:
        candidate = Path(path).expanduser().absolute()
        boundary = None if stop is None else Path(stop).expanduser().absolute()
        while True:
            if candidate.is_symlink():
                return True
            is_junction = getattr(candidate, "is_junction", None)
            if callable(is_junction) and is_junction():
                return True
            try:
                attributes = candidate.lstat().st_file_attributes
            except (AttributeError, OSError):
                attributes = 0
            if attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                return True
            if candidate == boundary or candidate.parent == candidate:
                return False
            candidate = candidate.parent

    @classmethod
    def _safe_contained_regular_file(cls, path: Path | None, root: Path | None) -> Path | None:
        if path is None or root is None:
            return None
        raw = Path(path).expanduser().absolute()
        root_raw = Path(root).expanduser().absolute()
        if cls._path_has_reparse_component(raw, stop=root_raw):
            return None
        try:
            resolved_root = root_raw.resolve(strict=True)
            resolved = raw.resolve(strict=True)
        except OSError:
            return None
        if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
            return None
        return resolved

    def _selected_rmsd_reference_mode(self) -> str:
        mode = self.rmsd_reference_mode.currentData()
        if mode not in ("first_analyzed_frame", "tpr"):
            raise ValueError("请选择有效的 RMSD 参考构象。")
        return str(mode)

    def _build_batch_plan(self) -> tuple[AnalysisBatchJob, ...]:
        """Validate every checked dataset and freeze all requests up front."""
        self._save_current_dataset_draft()
        checked_ids = self.dataset_panel.checked_dataset_ids()
        if not checked_ids:
            raise ValueError("请至少勾选一套完整可分析组合。")
        rmsd_reference_mode = self._selected_rmsd_reference_mode()
        output_text = self.output.text().strip()
        if not output_text:
            raise ValueError("请选择批量分析的总输出目录。")
        lexical_root = Path(output_text).expanduser().absolute()
        if self._path_has_reparse_component(lexical_root):
            raise ValueError("总输出目录不能是符号链接、junction 或 reparse point。")
        try:
            lexical_root.mkdir(parents=True, exist_ok=True)
            if self._path_has_reparse_component(lexical_root):
                raise OSError("创建后检测到链接、junction 或 reparse point")
            resolved_root = lexical_root.resolve(strict=True)
            probe = lexical_root / f".autogmx-write-test-{os.getpid()}"
            with probe.open("x", encoding="utf-8") as handle:
                handle.write("ok")
            probe.unlink()
        except OSError as exc:
            raise ValueError(f"总输出目录无法创建或写入：{exc}") from exc
        self.dataset_panel.set_output_root(lexical_root)

        checked_flags = tuple(self._selected_flags())
        batch_flags = tuple(
            flag for flag in checked_flags
            if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS
        )
        any_dataset_task = any(
            self._dataset_drafts[item].selected_residue_flags
            or self._dataset_drafts[item].residue.analyze_interactions
            for item in checked_ids if item in self._dataset_drafts
        )
        if not batch_flags and not any_dataset_task:
            raise ValueError("请至少勾选一个分析项目。")
        errors: list[str] = []
        jobs: list[AnalysisBatchJob] = []
        original_id = self._current_dataset_id
        try:
            for dataset_id in checked_ids:
                dataset = self._datasets_by_id.get(dataset_id)
                if dataset is None or not dataset.selectable:
                    errors.append(f"{dataset_id}：组合不完整或有歧义。")
                    continue
                preview = self.dataset_panel.output_subdirectory(dataset_id)
                if preview is None:
                    errors.append(f"{dataset.label}：输出子目录不安全。")
                    continue
                output_dir = lexical_root / Path(preview).name
                if self._path_has_reparse_component(output_dir, stop=lexical_root):
                    errors.append(f"{dataset.label}：输出子目录包含链接或 reparse point。")
                    continue
                try:
                    output_dir.mkdir(parents=False, exist_ok=True)
                    if self._path_has_reparse_component(output_dir, stop=lexical_root):
                        raise OSError("创建后检测到链接、junction 或 reparse point")
                    resolved_output = output_dir.resolve(strict=True)
                except OSError as exc:
                    errors.append(f"{dataset.label}：无法安全创建输出子目录：{exc}")
                    continue
                if not resolved_output.is_relative_to(resolved_root) or resolved_output == resolved_root:
                    errors.append(f"{dataset.label}：输出子目录超出总输出目录。")
                    continue
                expected = self._dataset_input_fingerprints.get(dataset_id, {})
                current = dataset_input_fingerprints(dataset)
                selected_paths = tuple(Path(value) for value in expected)
                required = tuple(Path(value).expanduser().resolve() for value in (
                    dataset.inputs.topology, dataset.inputs.trajectory,
                ) if value is not None)
                missing = [
                    str(path) for path in selected_paths
                    if not path.is_file()
                    or self._path_has_reparse_component(path)
                ]
                for path in required:
                    if str(path) not in expected and str(path) not in missing:
                        missing.append(str(path))
                changed = [
                    str(path) for path in selected_paths
                    if current.get(str(path)) != expected.get(str(path))
                    and str(path) not in missing
                ]
                if missing or changed:
                    detail = "；".join(
                        (["文件不存在：" + ", ".join(missing)] if missing else [])
                        + (["扫描后已改变：" + ", ".join(changed)] if changed else [])
                    )
                    errors.append(f"{dataset.label}：{detail}")
                    continue
                self._set_current_dataset(dataset_id)
                draft = self._dataset_drafts[dataset_id]
                self._set_selected_residue_flags(draft.selected_residue_flags)
                local_flags = tuple(dict.fromkeys(batch_flags)) + draft.selected_residue_flags
                try:
                    big_request = self._big_thesis_request(local_flags, output_dir)
                    standard_extra = self._big_thesis_standard_dependencies() if big_request is not None else ()
                    residue_extra = self._big_thesis_residue_metrics() if big_request is not None else ()
                    residue_request = self._selected_residue_workflow_request(
                        local_flags, output_dir, extra_metrics=residue_extra,
                    )
                except ValueError as exc:
                    errors.append(f"{dataset.label}：{exc}")
                    continue
                ordinary = tuple(
                    flag for flag in checked_flags
                    if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS and flag != BIG_THESIS_FLAG
                )
                selection = tuple(dict.fromkeys((*ordinary, *standard_extra)))
                selected_keys = tuple(
                    getattr(residue_request, "selected_keys", ())
                    if residue_request is not None else ()
                )
                frozen_inputs = replace(
                    deepcopy(dataset.inputs),
                    ligand_resnames=list(dataset.inputs.ligand_resnames),
                    primary_ligand_resname=draft.primary_ligand_resname,
                )
                details: dict[str, object] = {
                    "inputs": frozen_inputs.as_dict(),
                    "selected_keys": selected_keys,
                    "selected_residue_flags": tuple(draft.selected_residue_flags),
                    "multimer_mode": draft.multimer_mode,
                    "detected_protein_chain_count": (
                        draft.detected_protein_chain_count
                    ),
                    "multimer_detection_source": (
                        draft.multimer_detection_source
                    ),
                    "aggregate_fingerprint": draft.aggregate_fingerprint,
                    "aggregate_group": (
                        "Multimer_Aggregate" if draft.multimer_mode else None
                    ),
                    "multimer_aggregate_fingerprint": (
                        draft.aggregate_fingerprint if draft.multimer_mode else None
                    ),
                    "pbc_pipeline": (
                        "whole -> cluster(Multimer_Aggregate) -> mol-center -> "
                        "rot+trans fit"
                        if draft.multimer_mode
                        else "whole -> effective-first-frame nojump -> mol-center -> Backbone rot+trans fit"
                    ),
                }
                if not selection and residue_request is None and big_request is None:
                    errors.append(f"{dataset.label}：未选择任何可执行分析项目。")
                    continue
                jobs.append(AnalysisBatchJob(
                    dataset=dataset,
                    inputs=frozen_inputs,
                    output_dir=output_dir,
                    standard_selection=selection,
                    residue_request=residue_request,
                    big_thesis_request=big_request,
                    big_thesis_only=(
                        big_request is not None
                        and set(local_flags) == {BIG_THESIS_FLAG}
                        and not draft.residue.analyze_interactions
                    ),
                    details=details,
                    start_ns=float(self.start_ns.value()),
                    end_ns=float(self.end_ns.value()) if self.use_end.isChecked() else None,
                    gmx=self._default_gmx(),
                    language=str(self.report_language.currentData() or "zh"),
                    animation_max_frames=int(self.animation_max_frames.value()),
                    animation_fps=int(self.animation_fps.value()),
                    max_analysis_frames=int(self.max_analysis_frames.value()),
                    rmsd_reference_mode=rmsd_reference_mode,
                    analysis_cpu_threads=int(self.analysis_cpu_threads.value()),
                    generate_complex_only=bool(self.generate_complex_only.isChecked()),
                    multimer_mode=draft.multimer_mode,
                    detected_protein_chain_count=(
                        draft.detected_protein_chain_count
                    ),
                    multimer_detection_source=(
                        draft.multimer_detection_source
                    ),
                    aggregate_fingerprint=draft.aggregate_fingerprint,
                ))
        finally:
            self._set_current_dataset(original_id)
        if errors:
            raise ValueError("批量预检失败：\n" + "\n".join(errors))
        return tuple(jobs)

    def _build_comparison_request(self, plan) -> ComparisonRequest | None:
        """Freeze comparison controls against this validated batch plan."""
        if not plan or not self.comparison_panel.comparison_enabled():
            return None
        plan_ids = {job.dataset.dataset_id for job in plan}
        reference = self.comparison_panel.reference_dataset_id()
        comparators = tuple(self.comparison_panel.checked_comparator_ids())
        metrics = tuple(self.comparison_panel.selected_metrics())
        if not reference or not comparators or not metrics:
            return None
        if reference not in plan_ids:
            return None
        comparators = tuple(item for item in comparators if item in plan_ids and item != reference)
        if not comparators:
            return None
        root = Path(plan[0].output_dir).parent / "comparison"
        return self._create_comparison_request(reference, comparators, metrics, root)

    def _create_comparison_request(
        self, reference: str, comparators: tuple[str, ...],
        metrics: tuple[str, ...], root: Path,
    ) -> ComparisonRequest:
        """Freeze selected IDs, metrics and colors for both launch paths."""
        colors = self.comparison_panel.system_colors()
        request = ComparisonRequest(
            reference,
            comparators,
            metrics,
            root,
            system_colors=tuple(
                (dataset_id, colors[dataset_id])
                for dataset_id in (reference, *comparators)
                if dataset_id in colors
            ),
        )
        request.validate()
        return request

    def _choose_comparison_batch(self):
        if self.has_active_work() or self._batch_active:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, "选择已有批量分析摘要", "", "AutoGMX 批量摘要 (batch_analysis_summary.json)",
        )
        if not name or self.has_active_work() or self._batch_active:
            return
        self.comparison_availability.setText("正在验证已有批量结果的发布记录…")
        self._comparison_batch_reader.submit(read_completed_comparison_batch, Path(name),
                                             type(self)._safe_contained_regular_file)
        self.import_comparison_batch.setEnabled(False)
        self._update_manual_comparison_button()

    @Slot(object, str)
    def _on_comparison_batch_read(self, result, error):
        from analysis.standalone import AnalysisInputs

        self.import_comparison_batch.setEnabled(True)
        if result is None:
            self._update_manual_comparison_button()
            self.comparison_availability.setText(error)
            return
        if self.has_active_work() or self._batch_active or self._closing:
            return
        root, results = result
        self._imported_comparison_batch = (root, results)
        datasets = [
            AnalysisDataset(
                dataset_id=item.dataset_id, label=item.label, source_root=root, directory=item.output_dir,
                relative_directory=item.output_dir.relative_to(root).as_posix(), prefix=item.output_dir.name,
                inputs=AnalysisInputs(), status=DatasetStatus.READY, reasons=(), output_slug=item.output_dir.name,
            )
            for item in results.values()
        ]
        self.comparison_panel.set_datasets(datasets)
        self.comparison_panel.set_checked_dataset_ids(tuple(results))
        self.comparison_panel.show()
        self._update_manual_comparison_button()

    def _manual_comparison_datasets(self) -> dict[str, ComparisonDatasetResult] | None:
        imported = self._imported_comparison_batch
        if (
            (imported is None and (self._completed_batch_state is None or self._completed_batch_root is None))
            or self._comparison_batch_reader.busy
            or self._batch_active
            or self._batch_state is not None
            or self._thread is not None
            or self._residue_dynamics_thread is not None
            or self._comparison_thread is not None
            or self._comparison_status in {"running", "stopping"}
            or self._closing
            or not self.comparison_panel.comparison_enabled()
        ):
            return None
        reference = self.comparison_panel.reference_dataset_id()
        comparators = self.comparison_panel.checked_comparator_ids()
        datasets = imported[1] if imported is not None else self._comparison_datasets
        if not reference or not comparators or not self.comparison_panel.selected_metrics():
            return None
        selected = (reference, *comparators)
        if any(dataset_id not in datasets for dataset_id in selected):
            return None
        if (
            datasets[reference].status != BatchItemStatus.SUCCEEDED.value
            or not any(
                datasets[dataset_id].status == BatchItemStatus.SUCCEEDED.value
                for dataset_id in comparators
            )
        ):
            return None
        return {dataset_id: datasets[dataset_id] for dataset_id in selected}

    def _update_manual_comparison_button(self, *_args) -> None:
        available = self._manual_comparison_datasets() is not None
        self.comparison_panel.set_manual_run_available(available)
        count = len(self.dataset_panel.checked_dataset_ids())
        if self._comparison_batch_reader.busy:
            detail = "正在验证已有批量结果的发布记录…"
        elif available:
            detail = "已选参考组和比较对象具备可用的分析结果。"
        elif count < 2:
            detail = f"已勾选 {count} 套。请在数据导入中勾选分析对象，或选择本批次已有结果。"
        else:
            reference = self.comparison_panel.reference_dataset_id()
            comparators = self.comparison_panel.checked_comparator_ids()
            selected = [item for item in (reference, *comparators) if item]
            pending = []
            for dataset_id in selected:
                result = self._comparison_datasets.get(dataset_id)
                if result is None or result.status != BatchItemStatus.SUCCEEDED.value:
                    dataset = self._datasets_by_id.get(dataset_id)
                    label = dataset.label if dataset is not None else dataset_id
                    status = "分析失败" if result and result.status == BatchItemStatus.FAILED.value else "缺少已完成结果"
                    pending.append(f"{label}（{status}）")
            detail = " · ".join(pending) if pending else "请指定参考组、比较对象及指标，等待当前任务结束。"
        self.comparison_availability.setText(detail)

    def _run_manual_comparison(self) -> None:
        datasets = self._manual_comparison_datasets()
        if datasets is None:
            self._update_manual_comparison_button()
            return
        reference = self.comparison_panel.reference_dataset_id()
        comparators = tuple(self.comparison_panel.checked_comparator_ids())
        metrics = tuple(self.comparison_panel.selected_metrics())
        imported = self._imported_comparison_batch
        output_root = self._completed_batch_root / "comparison" if imported is None else imported[0] / "comparison"
        if imported is not None:
            target = QFileDialog.getExistingDirectory(self, "选择本次比较输出目录", str(imported[0]))
            current = (self.comparison_panel.reference_dataset_id(),
                       tuple(self.comparison_panel.checked_comparator_ids()),
                       tuple(self.comparison_panel.selected_metrics()))
            if not target or current != (reference, comparators, metrics) or datasets != self._manual_comparison_datasets():
                return
            output_root = Path(target) / "comparison"
            if not usable_output_parent(str(output_root)):
                self.comparison_availability.setText("请选择可写的比较输出目录。")
                return
        try:
            request = self._create_comparison_request(reference, comparators, metrics, output_root)
        except ValueError as exc:
            QMessageBox.warning(self, "比较配置无效", str(exc))
            return
        self._comparison_schedule_token += 1
        self._scheduled_comparison = None
        self._comparison_retry_queued = False
        self._start_comparison(request, datasets)
        self._update_manual_comparison_button()

    def _start_batch(
        self,
        plan: tuple[AnalysisBatchJob, ...],
        comparison_request=None,
        comparison_configuration_error: str | None = None,
    ) -> None:
        if self._preparation_active():
            return
        if not plan:
            raise ValueError("批量计划不能为空。")
        self._batch_jobs = tuple(plan)
        self._cancel_comparison("新批次开始", invalidate=True)
        self._completed_comparison_report = None
        self._completed_comparison_root = None
        self._completed_comparison_results = ()
        self._comparison_status = "idle"
        self._pending_comparison_request = (
            None if comparison_configuration_error is not None
            else comparison_request if comparison_request is not None
            else self._build_comparison_request(plan)
        )
        self._comparison_configuration_error = comparison_configuration_error
        self._comparison_non_start_reason_code = None
        self._batch_generation += 1
        self._batch_active = True
        self._active_batch_terminal = False
        self._batch_jobs_by_id = {job.dataset.dataset_id: job for job in plan}
        self._batch_state = AnalysisBatchState.create(tuple(
            BatchRunItem(job.dataset.dataset_id, job.dataset.label, job.output_dir)
            for job in plan
        ))
        self._batch_item_details = {
            job.dataset.dataset_id: dict(job.details) for job in plan
        }
        self._dataset_reports.clear()
        self._dataset_big_thesis_results.clear()
        self._batch_report = None
        self._completed_comparison_report = None
        self._completed_comparison_root = None
        self._completed_comparison_results = ()
        self._comparison_datasets = {}
        self._update_manual_comparison_button()
        self.log.clear()
        self._analysis_cancel_requested = False
        self._queue_analysis_start_refresh()
        self.run_button.setText("分析进行中…")
        self.stop_analysis_button.setEnabled(True)
        self.open_output_button.setEnabled(False)
        self.open_current_dataset_report_button.setEnabled(False)
        self.open_batch_report_button.setEnabled(False)
        self.progress.setVisible(True)
        self.analysis_timing.setVisible(True)
        self._analysis_started_monotonic = time.monotonic()
        self._analysis_eta_timer.start()
        self._write_batch_summaries()
        self._start_next_batch_job()

    def _start_next_batch_job(self) -> None:
        state = self._batch_state
        if state is None or self._thread is not None or self._completion_validation_job is not None:
            return
        run = self._analysis_log_run
        if run is not None and run.finish_requested and not run.cleanup_started:
            return
        item = state.begin_next()
        if item is None:
            self._finalize_batch()
            return
        job = self._batch_jobs_by_id[item.dataset_id]
        self._active_batch_job = job
        self._active_batch_terminal = False
        self._batch_item_summary = None
        self._inputs = job.inputs
        self._output_dir = job.output_dir
        self._analysis_started_monotonic = time.monotonic()
        self._analysis_progress_percent = 0.0
        self._analysis_progress_samples = [(self._analysis_started_monotonic, 0.0)]
        self._analysis_eta_snapshot = None
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("0.0%")
        self._analysis_eta_timer.start()
        clear_stop_request(job.output_dir, "analysis")
        index = state.current_index + 1
        total = len(state.items)
        self.stage_label.setText(f"组合 {index}/{total}：{job.dataset.label}")
        token = self._begin_analysis_log_run(job.output_dir)
        self._prepare_analysis_session_log(job.output_dir, list(job.standard_selection))
        self._append_analysis_log(f"组合 {index}/{total}：{job.dataset.label}")
        self._append_analysis_log(f"输出目录：{job.output_dir}")
        self._analysis_worker_has_started = False
        thread = QThread(self)
        worker = StandaloneAnalysisWorker(
            job.inputs, job.output_dir, list(job.standard_selection),
            job.start_ns, job.end_ns, job.gmx, job.language,
            job.animation_max_frames, job.animation_fps,
            job.max_analysis_frames, job.analysis_cpu_threads,
            job.generate_complex_only,
            rmsd_reference_mode=job.rmsd_reference_mode,
            residue_request=job.residue_request,
            big_thesis_request=job.big_thesis_request,
            big_thesis_only=job.big_thesis_only,
            multimer_mode=job.multimer_mode,
            aggregate_fingerprint=job.aggregate_fingerprint,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.started.connect(self._on_analysis_worker_started)
        worker.progress.connect(self._on_progress)
        worker.timing.connect(self._on_analysis_timing)
        generation = self._batch_generation
        dataset_id = job.dataset.dataset_id
        # Route terminal signals through a GUI-thread QObject that freezes this
        # worker's identity.  A bare lambda has no QObject receiver context,
        # while a direct page slot cannot distinguish a late signal from the
        # next serial item.
        relay = BatchTerminalRelay(self, generation, dataset_id)
        self._batch_terminal_relay = relay
        worker.finished.connect(relay.on_finished)
        worker.failed.connect(relay.on_failed)
        worker.cancelled.connect(relay.on_cancelled)
        for signal in (worker.finished, worker.failed, worker.cancelled):
            signal.connect(thread.quit)
            signal.connect(worker.deleteLater)
        thread.setProperty("autogmxBatchGeneration", generation)
        thread.setProperty("autogmxBatchDatasetId", dataset_id)
        self._track_analysis_log_producer(thread, token)
        thread.finished.connect(self._on_batch_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._analysis_worker = worker
        self._update_vmd_buttons()
        self._arm_analysis_log_timer(token, 1000)
        thread.start()
        QTimer.singleShot(5000, self, lambda: self._verify_analysis_worker_started(thread))

    def _accept_batch_terminal(self, generation: int, dataset_id: str) -> bool:
        return bool(
            self._batch_active
            and generation == self._batch_generation
            and self._active_batch_job is not None
            and self._active_batch_job.dataset.dataset_id == dataset_id
            and not self._active_batch_terminal
        )

    @Slot(object)
    def _on_batch_item_done(
        self, summary: object, generation: int | None = None,
        dataset_id: str | None = None,
    ) -> None:
        generation = self._batch_generation if generation is None else generation
        dataset_id = (
            self._active_batch_job.dataset.dataset_id
            if dataset_id is None and self._active_batch_job is not None
            else str(dataset_id or "")
        )
        if not self._accept_batch_terminal(generation, dataset_id):
            return
        self._active_batch_terminal = True
        payload = dict(summary) if isinstance(summary, dict) else {}
        self._batch_item_summary = payload
        job = self._active_batch_job
        if job is None or self._batch_state is None:
            return
        nested_big = payload.get("big_thesis_plots")
        collected_big: dict[str, object] | None = None
        if isinstance(nested_big, dict):
            from analysis.big_thesis_reporting import collect_big_thesis_report

            collected_big = collect_big_thesis_report(
                job.output_dir,
                nested_big,
            )
            validated_paths: list[str] = []
            for plot in collected_big.get("plots", []):
                if not isinstance(plot, dict):
                    continue
                formats = plot.get("formats", {})
                if not isinstance(formats, dict):
                    continue
                validated_paths.extend(
                    str(value) for value in formats.values() if value
                )
            safe_nested = _json_safe_analysis_value(nested_big)
            frozen_big = (
                dict(safe_nested) if isinstance(safe_nested, dict) else {}
            )
            frozen_big.update({
                "status": collected_big.get("status", "failed"),
                "plot_paths": list(dict.fromkeys(validated_paths)),
                "manifest": collected_big.get("manifest"),
            })
            self._dataset_big_thesis_results[job.dataset.dataset_id] = (
                frozen_big
            )
        self._on_done(payload)
        report = payload.get("report")
        report_html = report.get("html") if isinstance(report, dict) else None
        safe = self._safe_contained_regular_file(
            Path(report_html) if report_html else None, job.output_dir,
        )
        if safe is not None:
            self._dataset_reports[job.dataset.dataset_id] = safe
            self._batch_item_details[job.dataset.dataset_id]["report_html"] = str(safe)
        details = self._batch_item_details[job.dataset.dataset_id]
        if collected_big is not None:
            details.update({
                "big_thesis_status": collected_big.get("status", "failed"),
                "big_thesis_plot_count": int(
                    collected_big.get("plot_count", 0) or 0
                ),
                "big_thesis_manifest": collected_big.get("manifest"),
                "big_thesis_directory": collected_big.get("directory"),
            })
        else:
            details.update({
                "big_thesis_status": "not_requested",
                "big_thesis_plot_count": 0,
            })
        for key in (
            "multimer_mode",
            "aggregate_group",
            "aggregate_fingerprint",
            "pbc_pipeline",
        ):
            if key in payload:
                details[key] = payload[key]
        if "aggregate_fingerprint" in payload:
            details["multimer_aggregate_fingerprint"] = payload[
                "aggregate_fingerprint"
            ]
        self._batch_state.finish_current(BatchItemStatus.SUCCEEDED)
        self._write_batch_summaries()
        self._update_batch_report_buttons()

    @Slot(str)
    def _on_batch_item_failed(
        self, message: str, generation: int | None = None,
        dataset_id: str | None = None,
    ) -> None:
        generation = self._batch_generation if generation is None else generation
        dataset_id = (
            self._active_batch_job.dataset.dataset_id
            if dataset_id is None and self._active_batch_job is not None
            else str(dataset_id or "")
        )
        if not self._accept_batch_terminal(generation, dataset_id):
            return
        self._active_batch_terminal = True
        job = self._active_batch_job
        if job is None or self._batch_state is None:
            return
        detail = str(message)
        self._append_analysis_log(f"\n{job.dataset.label} 失败：{detail}")
        if job.big_thesis_request is not None:
            self._dataset_big_thesis_results[job.dataset.dataset_id] = {
                "status": "failed",
                "plot_paths": [],
                "failed_outputs": [detail],
            }
            self._batch_item_details[job.dataset.dataset_id].update({
                "big_thesis_status": "failed",
                "big_thesis_plot_count": 0,
            })
        self._write_analysis_failure_log(detail)
        self._batch_state.finish_current(BatchItemStatus.FAILED, detail)
        self._write_batch_summaries()

    @Slot(str)
    def _on_batch_item_cancelled(
        self, message: str, generation: int | None = None,
        dataset_id: str | None = None,
    ) -> None:
        generation = self._batch_generation if generation is None else generation
        dataset_id = (
            self._active_batch_job.dataset.dataset_id
            if dataset_id is None and self._active_batch_job is not None
            else str(dataset_id or "")
        )
        if not self._accept_batch_terminal(generation, dataset_id):
            return
        self._active_batch_terminal = True
        self._on_analysis_cancelled(message)
        job = self._active_batch_job
        if job is not None and job.big_thesis_request is not None:
            self._dataset_big_thesis_results[job.dataset.dataset_id] = {
                "status": "failed",
                "plot_paths": [],
                "failed_outputs": [str(message)],
            }
            self._batch_item_details[job.dataset.dataset_id].update({
                "big_thesis_status": "failed",
                "big_thesis_plot_count": 0,
            })
        if self._batch_state is not None:
            self._batch_state.finish_current(BatchItemStatus.CANCELLED, str(message))
            self._write_batch_summaries()

    def _batch_thread_finished(
        self, generation: int, dataset_id: str, thread: QThread,
    ) -> None:
        if (
            not self._batch_active
            or generation != self._batch_generation
            or thread is not self._thread
            or self._active_batch_job is None
            or self._active_batch_job.dataset.dataset_id != dataset_id
        ):
            return
        if not self._active_batch_terminal:
            self._on_batch_item_failed(
                "分析线程结束但未返回终态。", generation, dataset_id,
            )
        self._analysis_finished(thread.property("autogmxAnalysisLogToken"))

    @Slot()
    def _on_batch_thread_finished(self) -> None:
        """Finish a batch worker on the GUI thread with its frozen identity."""

        thread = self.sender()
        # ``sender()`` is available for a real Qt signal delivery.  Keep a
        # fallback for deterministic test doubles (and direct shutdown calls)
        # that cannot provide Qt's sender context; the identity checks below
        # still reject stale threads.
        if thread is None:
            thread = self._thread
        if thread is None or not hasattr(thread, "property"):
            return
        generation = thread.property("autogmxBatchGeneration")
        dataset_id = thread.property("autogmxBatchDatasetId")
        if generation is None or dataset_id is None:
            return
        try:
            frozen_generation = int(generation)
        except (TypeError, ValueError):
            return
        self._batch_thread_finished(
            frozen_generation, str(dataset_id), thread,
        )

    def _write_batch_summaries(self) -> None:
        if self._batch_state is None or not self._batch_jobs:
            return
        root = self._batch_jobs[0].output_dir.parent
        try:
            write_batch_summary_atomic(root, self._batch_state, self._batch_item_details)
            self._batch_report = write_batch_report_atomic(
                root, self._batch_state, self._batch_item_details,
            )
        except OSError as exc:
            self._append_analysis_log(f"批量汇总写入失败：{exc}")
        self._update_batch_report_buttons()

    def _comparison_non_start_reason(
        self,
        request: ComparisonRequest,
        datasets: Mapping[str, ComparisonDatasetResult],
        batch_stop_requested: bool,
    ) -> tuple[str, str] | None:
        """Return the user-facing reason an otherwise frozen comparison cannot start."""
        if not self.comparison_panel.auto_compare_checkbox.isChecked():
            return (
                "auto_disabled",
                "比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。",
            )
        if batch_stop_requested:
            return "batch_stopped", "批量分析已停止；本次分析完成后未自动运行比较。"
        reference = datasets.get(request.reference_dataset_id)
        if reference is None:
            return "reference_missing", "Reference 缺失；本次分析完成后未自动运行比较。"
        if reference.status != BatchItemStatus.SUCCEEDED.value:
            return (
                "reference_failed",
                f"Reference 未成功（状态：{reference.status}）；本次分析完成后未自动运行比较。",
            )
        comparator_records = tuple(
            record for dataset_id in request.comparator_dataset_ids
            if (record := datasets.get(dataset_id)) is not None
        )
        has_successful_comparator = any(
            record.status == BatchItemStatus.SUCCEEDED.value
            for record in comparator_records
        )
        if not has_successful_comparator and any(
            record.status == BatchItemStatus.FAILED.value
            for record in comparator_records
        ):
            return (
                "ANALYSIS_FAILED",
                "Comparator 分析失败；本次分析完成后未自动运行比较。",
            )
        if not has_successful_comparator:
            return (
                "comparator_unready",
                "没有成功完成的 Comparator；本次分析完成后未自动运行比较。",
            )
        if self._comparison_thread is not None and self._comparison_status == "running":
            return "comparison_running", "数据集比较正在运行；本次分析完成后未自动运行比较。"
        return None

    def _finalize_batch(self) -> None:
        state = self._batch_state
        if state is None:
            return
        pending_comparison = self._pending_comparison_request
        comparison_datasets = {
            record.dataset_id: ComparisonDatasetResult(
                dataset_id=record.dataset_id,
                label=record.label,
                output_dir=Path(record.output_dir),
                status=record.status.value,
                summary_path=Path(record.output_dir) / "analysis_summary.json",
            )
            for record in state.records
        }
        self._write_batch_summaries()
        counts = {status: 0 for status in BatchItemStatus}
        for record in state.records:
            counts[record.status] += 1
        self.stage_label.setText(
            "批量分析结束："
            f"成功 {counts[BatchItemStatus.SUCCEEDED]}，"
            f"失败 {counts[BatchItemStatus.FAILED]}，"
            f"取消 {counts[BatchItemStatus.CANCELLED]}，"
            f"跳过 {counts[BatchItemStatus.SKIPPED]}"
        )
        completed_jobs = dict(self._batch_jobs_by_id)
        completed_root = self._batch_jobs[0].output_dir.parent
        self._completed_batch_state = AnalysisBatchState(
            items=tuple(state.items),
            records=tuple(state.records),  # type: ignore[arg-type]
            current_index=state.current_index,
            stop_requested=state.stop_requested,
        )
        self._completed_batch_records = tuple(self._completed_batch_state.records)
        self._completed_batch_item_details = _freeze_batch_report_value(
            self._batch_item_details
        )
        self._completed_batch_jobs_by_id = MappingProxyType(completed_jobs)
        self._completed_dataset_reports = MappingProxyType(
            dict(self._dataset_reports)
        )
        self._completed_dataset_big_thesis_results = MappingProxyType({
            dataset_id: dict(result)
            for dataset_id, result in self._dataset_big_thesis_results.items()
        })
        self._completed_batch_report = self._batch_report
        self._completed_batch_root = completed_root
        self._comparison_datasets = comparison_datasets
        self._completed_comparison_root = (
            Path(pending_comparison.output_root) if pending_comparison is not None else None
        )
        self._output_dir = completed_root
        self.open_output_button.setEnabled(True)
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(False)
        self.run_button.setText(
            "从断点继续分析" if state.stop_requested else "重新运行分析"
        )
        self._batch_active = False
        self._active_batch_job = None
        self._active_batch_terminal = False
        self._batch_jobs = ()
        self._batch_jobs_by_id.clear()
        self._batch_state = None
        self._batch_item_details.clear()
        self._batch_item_summary = None
        self._dataset_reports.clear()
        self._dataset_big_thesis_results.clear()
        self._batch_report = None
        self._update_batch_report_buttons()
        # Comparison runs only after the immutable batch snapshot is complete.
        non_start_reason = (
            self._comparison_non_start_reason(
                pending_comparison, comparison_datasets, state.stop_requested,
            )
            if pending_comparison is not None else None
        )
        should_start = pending_comparison is not None and non_start_reason is None
        if should_start:
            self._comparison_schedule_token += 1
            schedule_token = self._comparison_schedule_token
            batch_generation = self._batch_generation
            self._scheduled_comparison = (
                pending_comparison, comparison_datasets,
                batch_generation, schedule_token,
            )
            QTimer.singleShot(
                0,
                lambda request=pending_comparison, datasets=comparison_datasets,
                batch_generation=batch_generation, schedule_token=schedule_token:
                self._launch_scheduled_comparison(
                    request, datasets, batch_generation, schedule_token,
                ),
            )
        elif pending_comparison is not None:
            self._pending_comparison_request = None
            self._comparison_status = "unavailable"
            assert non_start_reason is not None
            reason_code, reason_text = non_start_reason
            self._comparison_non_start_reason_code = reason_code
            self.stage_label.setText(f"比较未启动：{reason_text}")
            self._update_batch_report_buttons()
        else:
            self._comparison_status = "unavailable"
            if self._comparison_configuration_error:
                self._comparison_non_start_reason_code = "COMPARISON_CONFIGURATION_FAILED"
                self.stage_label.setText(
                    f"比较未启动：{self._comparison_configuration_error}。"
                )
            else:
                self._comparison_non_start_reason_code = "COMPARISON_NOT_CONFIGURED"
                self.stage_label.setText("比较未启动：未配置比较请求。")
            self._update_batch_report_buttons()

    def _launch_scheduled_comparison(self, request, datasets, batch_generation, schedule_token) -> None:
        if (
            self._closing
            or not (self.isVisible() or self.window().isVisible())
            or schedule_token != self._comparison_schedule_token
            or batch_generation != self._batch_generation
            or self._batch_state is not None
            or self._comparison_thread is not None
            or self._pending_comparison_request is not request
        ):
            return
        if not self.comparison_panel.auto_compare_checkbox.isChecked():
            self._scheduled_comparison = None
            self._comparison_retry_queued = False
            self._pending_comparison_request = None
            self._comparison_status = "unavailable"
            self._comparison_non_start_reason_code = "auto_disabled"
            self.stage_label.setText(
                "比较未启动：比较已配置，但未启用‘自动比较’；本次分析完成后未自动运行比较。"
            )
            self._update_batch_report_buttons()
            return
        self._scheduled_comparison = None
        self._comparison_retry_queued = False
        self._start_comparison(request, datasets)

    def _start_comparison(self, request: ComparisonRequest, datasets=None) -> None:
        if request is None or self._closing:
            return
        available_datasets = dict(datasets or self._comparison_datasets)
        if self._comparison_thread is not None:
            task = self._comparison_startup
            # Only an invalidated old producer may queue a replacement. A
            # failed-start cleanup is not an automatic retry request.
            if (task is not None and task.failure is None
                    and task.generation != self._comparison_generation):
                self._scheduled_comparison = (
                    request, available_datasets,
                    self._batch_generation, self._comparison_schedule_token,
                )
            return
        if self._comparison_cancel_event is not None:
            self._cancel_comparison("替换旧比较任务")
        self._comparison_cancel_event = threading.Event()
        self._comparison_generation += 1
        self._pending_comparison_request = request
        self._comparison_status = "running"
        self._comparison_non_start_reason_code = None
        self._update_manual_comparison_button()
        self._comparison_terminal_seen = False
        self._completed_comparison_report = None
        self._completed_comparison_root = Path(request.output_root)
        self.open_comparison_report_button.setEnabled(False)
        self.stop_analysis_button.setEnabled(True)
        self.stage_label.setText("正在验证比较数据集与已有报告…")
        self._launch_comparison_producer(
            "comparison", lambda: ComparisonWorker(
                request, available_datasets, self._comparison_cancel_event,
            ),
        )
        self._queue_analysis_start_refresh()

    def _start_comparison_color_rerender(self, colors: Mapping[str, str]) -> None:
        """Update completed comparison plots without starting analysis or MD."""
        if (
            self._closing
            or not self._completed_comparison_results
            or self._completed_comparison_root is None
            or self._comparison_thread is not None
            or self._pending_comparison_request is None
        ):
            return
        request = self._pending_comparison_request
        ordered_ids = (request.reference_dataset_id, *request.comparator_dataset_ids)
        frozen_colors = tuple(
            (dataset_id, str(colors[dataset_id]).upper())
            for dataset_id in ordered_ids
            if dataset_id in colors
        )
        self._comparison_rerender_colors = frozen_colors
        self._comparison_cancel_event = threading.Event()
        self._comparison_generation += 1
        self._comparison_status = "running"
        self._comparison_terminal_seen = False
        self.stage_label.setText("正在仅更新比较图形颜色…")
        self.stop_analysis_button.setEnabled(True)
        self._update_manual_comparison_button()
        self._update_batch_report_buttons()
        self._launch_comparison_producer(
            "color", lambda: ComparisonColorRerenderWorker(
                self._completed_comparison_results,
                self._completed_comparison_root,
                dict(frozen_colors), self._comparison_cancel_event,
            ),
        )
        self._queue_analysis_start_refresh()

    def _launch_comparison_producer(self, kind, make_worker) -> None:
        """Contain construction through start, retaining any possible producer."""
        task = ComparisonStartup(self._comparison_generation, kind, self._comparison_cancel_event)
        if kind == "color":
            task.prior_publication = (
                self._pending_comparison_request, self._completed_comparison_results,
                self._completed_comparison_root, self._completed_comparison_report,
            )
        self._comparison_startup = task
        try:
            task.worker = make_worker()
            # Native start can succeed and its Python wrapper can still raise.
            # Do not admit scientific/publication work until start is confirmed.
            task.worker.startup_gate = task.execution_gate
            if kind == "color":
                self._comparison_color_worker = task.worker
            else:
                self._comparison_worker = task.worker
            task.thread = QThread(self)
            self._comparison_thread = task.thread
            task.relay = ComparisonTerminalRelay(self, task.generation, task)
            # Bind exit and worker disposal before moving or wiring execution.
            task.thread.setProperty("autogmxComparisonGeneration", task.generation)
            task.thread.finished.connect(task.relay.on_thread_finished)
            task.thread.finished.connect(task.worker.deleteLater)
            if task.worker.moveToThread(task.thread) is False:
                raise RuntimeError("comparison worker moveToThread returned false")
            task.thread.started.connect(task.worker.run)
            task.worker.started.connect(task.relay.on_started)
            task.worker.progress.connect(task.relay.on_progress)
            task.worker.finished.connect(task.relay.on_finished)
            task.worker.failed.connect(task.relay.on_failed)
            task.worker.cancelled.connect(task.relay.on_cancelled)
            for signal in (task.worker.finished, task.worker.failed, task.worker.cancelled):
                signal.connect(task.thread.quit)
            task.thread.start()
            if not task.thread.isRunning() and not task.thread.isFinished():
                raise RuntimeError("comparison thread start returned without starting")
            task.execution_gate.set()
        except Exception as exc:
            task.failure = str(exc) or type(exc).__name__
            task.cancel_event.set()
            task.execution_gate.set()  # Wake only to observe cancellation.
            self._comparison_terminal_seen = True
            self._comparison_color_rerender_pending = False
            self._comparison_status = "stopping"
            self._show_comparison_startup_failure(task, cleaning=True)
            # Both observations are required: a fast finished producer is NOT
            # an unstarted thread. Unknown state stays retained and visible.
            try:
                never_started = task.thread is None or (
                    not task.thread.isRunning() and not task.thread.isFinished()
                )
            except Exception:
                never_started = False
            if never_started:
                from shiboken6 import delete
                if task.worker is not None:
                    delete(task.worker)
                if task.thread is not None:
                    delete(task.thread)
                self._release_comparison_producer(task)
                self._finish_comparison_startup_failure(task)
            else:
                # quit is cooperative and never waits for the worker's run().
                # The pre-bound native finished observer owns final recovery.
                try:
                    task.thread.quit()
                except Exception as cleanup_error:
                    self._append_analysis_log(f"比较启动失败后停止请求失败：{cleanup_error}")

    def _show_comparison_startup_failure(self, task, *, cleaning=False) -> None:
        prefix = "比较图形颜色更新启动失败，原报告保持不变" if task.kind == "color" else "数据集比较启动失败"
        suffix = "；正在等待比较线程安全退出。" if cleaning else ""
        self.stage_label.setText(f"{prefix}：{task.failure}{suffix}")

    def _finish_comparison_startup_failure(self, task) -> None:
        if task.prior_publication is not None:
            (self._pending_comparison_request, self._completed_comparison_results,
             self._completed_comparison_root, self._completed_comparison_report) = task.prior_publication
        self._comparison_status = "succeeded" if task.kind == "color" else "failed"
        self._show_comparison_startup_failure(task)
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(False)
        self._update_manual_comparison_button()
        self._update_batch_report_buttons()

    def _release_comparison_producer(self, task) -> None:
        """Release only the concrete owned task, after proven disposal/exit."""
        if self._comparison_startup is not task:
            return
        self._comparison_thread = None
        self._comparison_worker = None
        self._comparison_color_worker = None
        self._comparison_rerender_colors = ()
        self._comparison_cancel_event = None
        self._comparison_startup = None
        if task.relay is not None:
            task.relay.deleteLater()

    @Slot(object)
    def _on_comparison_colors_changed(self, colors: object) -> None:
        if self._comparison_status != "succeeded":
            return
        if not isinstance(colors, Mapping):
            return
        self._start_comparison_color_rerender(colors)

    def _queue_latest_comparison_colors(self) -> None:
        """Converge to the last selected colors after a rerender terminal state."""
        request = self._pending_comparison_request
        if self._closing or request is None or not self._completed_comparison_results:
            return
        current_colors = self.comparison_panel.system_colors()
        request_colors = dict(request.system_colors)
        if any(
            current_colors.get(dataset_id) != request_colors.get(dataset_id)
            for dataset_id in (request.reference_dataset_id, *request.comparator_dataset_ids)
        ):
            if self._comparison_thread is not None:
                self._comparison_color_rerender_pending = True
                return
            QTimer.singleShot(
                0, lambda selected=current_colors: self._start_comparison_color_rerender(selected)
            )

    @Slot()
    def _on_comparison_started(self, generation: int | None = None) -> None:
        if not self._comparison_accepts(generation):
            return
        if self._comparison_status == "running" and self._comparison_color_worker is None:
            self.stage_label.setText("正在验证比较数据集与已有报告…")

    @Slot(str, float)
    def _on_comparison_progress(self, message: str, percent: float, generation: int | None = None) -> None:
        if not self._comparison_accepts(generation) or self._comparison_status != "running":
            return
        self.stage_label.setText(str(message))
        self.progress.setVisible(True)
        self.progress.setValue(max(0, min(1000, round(float(percent) * 1000))))
        self.progress.setFormat(f"比较 {max(0.0, min(1.0, float(percent))) * 100:.1f}%")

    def _comparison_accepts(self, generation: int | None) -> bool:
        task = self._comparison_startup
        if task is not None and task.failure is not None:
            return False
        return generation is None or (
            type(generation) is int and generation == self._comparison_generation
        )

    def _comparison_terminal_controls(self) -> None:
        # A terminal payload is not evidence of native producer exit.
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(self._comparison_thread is not None)
        self._update_manual_comparison_button()

    @Slot(object)
    def _on_comparison_finished(self, payload, generation: int | None = None) -> None:
        if not self._comparison_accepts(generation) or self._comparison_status not in {"running", "stopping"} or self._comparison_terminal_seen:
            return
        raw_status = (
            payload.get("status") if isinstance(payload, dict)
            else getattr(payload, "status", None)
        )
        payload_status = str(getattr(raw_status, "value", raw_status)).casefold()
        if payload_status in {"pending", "reused"} and self._comparison_status == "stopping":
            self._on_comparison_cancelled("已停止比较数据验证。", generation)
            return
        self._comparison_terminal_seen = True
        if payload_status == "pending":
            self._comparison_status = "pending"
            self._comparison_non_start_reason_code = "COMPARISON_PENDING_TRUST"
            self.stage_label.setText(f"比较待处理：{payload.get('message', '')}")
            self._comparison_terminal_controls()
            self._update_batch_report_buttons()
            return
        payload_results = (
            payload.get("results") if isinstance(payload, dict)
            else getattr(payload, "results", None)
        )
        report = (
            payload.get("report_path") if isinstance(payload, dict)
            else getattr(payload, "report_path", None)
        )
        root = self._pending_comparison_request.output_root if self._pending_comparison_request else None
        try:
            safe_report = self._safe_contained_regular_file(
                Path(report) if report else None,
                Path(root) if root else None,
            )
        except (OSError, TypeError, ValueError):
            safe_report = None
        if payload_status not in {"succeeded", "reused"} or safe_report is None:
            self._completed_comparison_report = None
            self._comparison_status = "failed"
            self.stage_label.setText("数据集比较报告不可用；未添加批量报告入口。")
            self._comparison_terminal_controls()
            self._update_batch_report_buttons()
            return
        if self._comparison_color_worker is not None and self._comparison_rerender_colors:
            request = self._pending_comparison_request
            if request is not None:
                self._pending_comparison_request = replace(
                    request, system_colors=self._comparison_rerender_colors,
                )
        previous_report = self._completed_comparison_report
        self._completed_comparison_report = safe_report
        if not self._rewrite_completed_batch_report_with_comparison():
            if self._comparison_color_worker is not None and previous_report is not None:
                self._completed_comparison_report = previous_report
                self._comparison_status = "succeeded"
                self.stage_label.setText("比较图形已更新，但批量报告入口刷新失败；原报告保持可用。")
                self._comparison_terminal_controls()
                self._update_batch_report_buttons()
                self._queue_latest_comparison_colors()
                return
            self._completed_comparison_report = None
            self._comparison_status = "failed"
            self.stage_label.setText("数据集比较报告入口写入失败；未标记为成功。")
            self._comparison_terminal_controls()
            self._update_batch_report_buttons()
            return
        self._comparison_status = "succeeded"
        if self._comparison_color_worker is None:
            self._completed_comparison_results = tuple(payload_results or ())
        self.stage_label.setText("已复用验证通过的比较报告。" if payload_status == "reused" else "数据集比较完成。")
        self._comparison_terminal_controls()
        self._update_batch_report_buttons()
        self._queue_latest_comparison_colors()

    def _rewrite_completed_batch_report_with_comparison(self) -> bool:
        """Add a safe success entry using only the frozen completed Batch snapshot."""

        state = self._completed_batch_state
        root = self._completed_batch_root
        request = self._pending_comparison_request
        if state is None or root is None or request is None or self._imported_comparison_batch is not None:
            return True
        comparison = {
            "status": "succeeded",
            "reference": request.reference_dataset_id,
            "comparators": tuple(request.comparator_dataset_ids),
            "report_html": self._completed_comparison_report,
        }
        try:
            self._completed_batch_report = write_batch_report_atomic(
                root,
                state,
                self._completed_batch_item_details,
                comparison,
            )
        except OSError as exc:
            self._append_analysis_log(f"比较入口写入批量报告失败：{exc}")
            return False
        return True

    @Slot(str)
    def _on_comparison_failed(self, message: str, generation: int | None = None) -> None:
        if not self._comparison_accepts(generation) or self._comparison_status not in {"running", "stopping"} or self._comparison_terminal_seen:
            return
        self._comparison_terminal_seen = True
        if self._comparison_color_worker is not None:
            self._comparison_status = "succeeded"
            self.stage_label.setText(f"比较图形颜色更新失败，原报告保持可用：{message}")
            self._comparison_terminal_controls()
            self._update_batch_report_buttons()
            self._comparison_color_rerender_pending = False
            return
        self._comparison_status = "failed"
        self.stage_label.setText(f"数据集比较失败：{message}")
        self._comparison_terminal_controls()
        self._update_batch_report_buttons()

    @Slot(str)
    def _on_comparison_cancelled(self, message: str, generation: int | None = None) -> None:
        if not self._comparison_accepts(generation) or self._comparison_status not in {"running", "stopping"} or self._comparison_terminal_seen:
            return
        self._comparison_terminal_seen = True
        if self._comparison_color_worker is not None:
            self._comparison_status = "succeeded"
            self.stage_label.setText(f"比较图形颜色更新已取消，原报告保持可用：{message}")
            self._comparison_terminal_controls()
            self._update_batch_report_buttons()
            self._comparison_color_rerender_pending = False
            return
        self._comparison_status = "cancelled"
        self.stage_label.setText(f"数据集比较已取消：{message}")
        self._comparison_terminal_controls()
        self._update_batch_report_buttons()

    @Slot()
    def _on_comparison_thread_finished(self, thread=None, task=None) -> None:
        thread = thread if thread is not None else self.sender()
        if thread is None or thread is not self._comparison_thread:
            return
        owned = self._comparison_startup
        if owned is None or (task is not None and task is not owned) or owned.thread is not thread:
            return
        try:
            if not thread.isFinished() or thread.isRunning():
                return
            frozen_generation = int(thread.property("autogmxComparisonGeneration"))
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return
        if frozen_generation != owned.generation:
            return
        thread.deleteLater()
        stale = frozen_generation != self._comparison_generation
        if stale:
            self._release_comparison_producer(owned)
            scheduled = self._scheduled_comparison
            if (
                scheduled is not None
                and not self._comparison_retry_queued
                and not self._closing
            ):
                self._comparison_retry_queued = True
                QTimer.singleShot(
                    0, lambda frozen=scheduled:
                    self._launch_scheduled_comparison(*frozen),
                )
            return
        if owned.failure is not None:
            self._release_comparison_producer(owned)
            self._finish_comparison_startup_failure(owned)
            return
        if self._comparison_status in {"running", "stopping"} and not self._comparison_terminal_seen:
            if self._comparison_status == "stopping" or (
                self._comparison_cancel_event is not None
                and getattr(self._comparison_cancel_event, "is_set", lambda: False)()
            ):
                self._comparison_status = "cancelled"
            else:
                self._comparison_status = "failed"
            if owned.kind == "color":
                self._comparison_status = "succeeded"
            self._comparison_terminal_seen = True
            self.stage_label.setText(
                "比较图形颜色更新失败：线程异常结束，原报告保持可用。" if owned.kind == "color"
                else "数据集比较已取消。" if self._comparison_status == "cancelled"
                else "数据集比较线程异常结束。"
            )
        self._release_comparison_producer(owned)
        rerender_pending = self._comparison_color_rerender_pending
        self._comparison_color_rerender_pending = False
        if rerender_pending and self._comparison_status == "succeeded":
            self._queue_latest_comparison_colors()
        self._comparison_cancel_event = None
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(False)
        self._update_manual_comparison_button()
        self._update_batch_report_buttons()

    def _cancel_comparison(self, reason: str = "用户停止", *, invalidate: bool = False) -> None:
        task = self._comparison_startup
        if not invalidate and task is not None and task.failure is not None:
            # Failed-start recovery already owns cancellation and its original
            # request/publication. Stop must not erase that retry descriptor.
            task.cancel_event.set()
            return
        if invalidate:
            self._comparison_generation += 1
            self._comparison_schedule_token += 1
            self._scheduled_comparison = None
            self._comparison_retry_queued = False
        event = self._comparison_cancel_event
        if event is not None:
            setter = getattr(event, "set", None)
            if callable(setter):
                setter()
            self._comparison_status = "stopping"
            self.stage_label.setText(f"正在停止数据集比较：{reason}")
        self._pending_comparison_request = None

    @Slot()
    def _on_analysis_page_destroyed(self, *_args) -> None:
        self._closing = True
        if self._analysis_resume_cancel_event is not None:
            self._analysis_resume_cancel_event.set()
        self._comparison_generation += 1
        self._comparison_schedule_token += 1
        self._scheduled_comparison = None
        self._comparison_retry_queued = False
        event = self._comparison_cancel_event
        if event is not None:
            setter = getattr(event, "set", None)
            if callable(setter):
                setter()

    def _preview_existing_analysis(self) -> None:
        self._show_analysis_resume_preview()

    def _show_analysis_resume_preview(self, directory=None) -> None:
        # This guard covers the picker and modal preview, but is not science
        # ownership: confirmation must still admit background preparation.
        if self._resume_preview_displaying:
            return
        if (self.has_active_work() or self._batch_active
                or self._analysis_output_lease is not None
                or (self._analysis_log_run is not None and self._analysis_log_run.owned_lease is not None)):
            QMessageBox.information(self, "分析进行中", "请等待当前分析完成或安全停止后再检查。")
            return
        self._resume_preview_displaying = True
        try:
            if directory is None:
                directory = QFileDialog.getExistingDirectory(self, "选择分析输出目录或批量分析根目录")
            if (not directory or self.has_active_work() or self._batch_active
                    or self._analysis_output_lease is not None
                    or (self._analysis_log_run is not None and self._analysis_log_run.owned_lease is not None)):
                return
            dialog = AnalysisResumeDialog(Path(directory), self)
            self._analysis_identity_registry = dialog.identity_registry
            self._resume_preview_output_dir = Path(directory)
            dialog.actionRequested.connect(self._on_resume_preview_action)
            dialog.start_inspection()
            dialog.exec()
        finally:
            self._resume_preview_displaying = False

    @Slot(str, object, object)
    def _on_resume_preview_action(self, action, inspection, relocations) -> None:
        with strong_file_identity_scope(getattr(self, "_analysis_identity_registry", None)):
            self._confirm_resume_preview_action(action, inspection, relocations)

    def _confirm_resume_preview_action(self, action, inspection, relocations) -> None:
        if action == "rerun" and inspection is not None:
            self._rerun_frozen_preview(inspection, relocations)
            return
        if action != "resume" or inspection is None:
            return
        if self.has_active_work() or self._batch_active:
            return
        is_legacy = getattr(inspection, "status", None).value == "legacy_recovery_possible"
        request = inspection.request or {}
        if is_legacy:
            output_dir = Path(getattr(self, "_resume_preview_output_dir", ""))
            if not output_dir:
                QMessageBox.warning(self, "无法继续分析", "旧版本输出目录绑定不可用。")
                return
            digest = None
        else:
            output_dir = Path(request.get("output_dir", ""))
            digest = request.get("request_digest")
        if not output_dir.is_absolute() or (not is_legacy and not isinstance(digest, str)):
            QMessageBox.warning(self, "无法继续分析", "恢复请求缺少可信的输出绑定或摘要。")
            return
        dialog = self.sender()
        return self._begin_resume_preparation('resume', inspection, relocations, output_dir,
            dialog if isinstance(dialog, AnalysisResumeDialog) else None)

    def _begin_resume_preparation(self, action, inspection, relocations, target, dialog=None):
        if self.has_active_work() or self._batch_active:
            return False
        request = inspection.request or {}
        source = Path(request.get('output_dir', getattr(self, '_resume_preview_output_dir', target)))
        token = self._begin_analysis_log_run(target)
        run = self._analysis_log_run
        run.terminal_pending = True
        self._analysis_cancel_requested = False
        self._preparation_controls = self._capture_preparation_controls()
        self._preparation_ready = self._preparation_outcome = self._preparation_pair = None
        self._preparation_error = None
        self._preparation_exited = False
        self._preparation_dialog = dialog
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(True)
        self.resume_analysis_button.setEnabled(False)
        self._set_resume_scientific_controls_locked(True)
        self.stage_label.setText('正在准备重新运行…' if action == 'rerun' else '正在验证恢复请求…')
        context = PreparationContext(token, action, source, Path(target), request.get('request_digest'))
        try:
            job = AnalysisPreparationJob(context, inspection, relocations,
                identity_registry=getattr(self, '_analysis_identity_registry', None), prepare_session_log=True)
            self._preparation_job = job
            self.destroyed.connect(job.detach)
            if dialog is not None:
                dialog.bind_preparation(job)
            job.ready.connect(self._on_preparation_ready)
            job.progress.connect(self._on_preparation_progress)
            job.outcomeReady.connect(self._on_preparation_outcome)
            job.exited.connect(self._on_preparation_exited)
            job.start()
        except Exception as exc:
            self._preparation_error = str(exc)
            if self._preparation_job is None:
                run.terminal_pending = False
                self._analysis_finished(token)
                self._finish_preparation_dialog(False)
                QMessageBox.warning(self, '无法准备分析', str(exc))
            else:
                self._preparation_job.cancel()
                self._advance_preparation()
        return True  # admitted, never a claim of launch success

    def _matches_preparation_context(self, context):
        job, run = self._preparation_job, self._analysis_log_run
        return bool(job is not None and run is not None and context == job.context
                    and context.token == run.token and context.target_dir == run.root
                    and not run.cleanup_started and run.terminal_state is None)

    def _matches_preparation_ready(self, payload):
        return bool(isinstance(payload, PreparationReady)
            and self._matches_preparation_context(payload.context)
            and not self._analysis_cancel_requested and not self._preparation_job.cancel_event.is_set()
            and self._preparation_ready is None
            and payload.request_digest == payload.request.get('request_digest')
            and Path(payload.request.get('output_dir', '')) == payload.context.target_dir
            and (payload.context.action != 'resume' or payload.context.preview_digest is None
                 or payload.request_digest == payload.context.preview_digest))

    @Slot(object)
    def _on_preparation_ready(self, payload):
        if not self._matches_preparation_ready(payload):
            return
        self._preparation_ready = payload
        try:
            self._preparation_pair = self._construct_prepared_single_analysis(payload.request, payload.execution)
            self._analysis_log_run.prepared_pair = self._preparation_pair
            # The supplied validated residue is mandatory on this path; never
            # enter the old decoder fallback while restoring presentation.
            residue = payload.execution.decoded['residue_request']
            if payload.request.get('request', {}).get('residue_request') is not None and residue is None:
                raise ValueError('Prepared residue data is missing')
            self._restore_frozen_request_controls(payload.request, verified_residue=residue)
            self._stage_prepared_single_analysis(self._preparation_pair)
            if not self._preparation_job.commit(payload.context, payload.request_digest):
                raise ValueError('Preparation commit was cancelled or rejected')
        except Exception as exc:
            self._preparation_error = str(exc)
            self._preparation_job.cancel()

    @Slot(object)
    def _on_preparation_progress(self, payload):
        if isinstance(payload, PreparationProgress) and self._matches_preparation_context(payload.context) and not self._analysis_cancel_requested:
            self.stage_label.setText(payload.message)

    @Slot(object)
    def _on_preparation_outcome(self, outcome):
        if not isinstance(outcome, PreparationOutcome) or not self._matches_preparation_context(outcome.context):
            return
        ready = self._preparation_ready
        if outcome.status == 'committed' and (ready is None or outcome.request_digest != ready.request_digest):
            self._preparation_job.cancel()
            return
        self._preparation_outcome = outcome
        self._advance_preparation()

    @Slot(object)
    def _on_preparation_exited(self, context):
        if self._matches_preparation_context(context):
            self._preparation_exited = True
            self._advance_preparation()

    def _advance_preparation(self):
        job, outcome = self._preparation_job, self._preparation_outcome
        if job is None or job.active or not self._preparation_exited or outcome is None:
            return
        run = self._analysis_log_run
        if outcome.status == 'committed':
            if self._analysis_cancel_requested or job.cancel_event.is_set():
                job.cancel()
                return
            ready = self._preparation_ready
            lease = job.take_lease(ready.context, ready.request_digest)
            if lease is None:
                return
            run.owned_lease = self._analysis_output_lease = lease
            self._frozen_single_request = ready.request
            self._output_dir = ready.context.target_dir
            prepared = self._preparation_pair
            try:
                if (self._analysis_cancel_requested or job.cancel_event.is_set()
                        or not self._matches_preparation_context(ready.context)):
                    raise RuntimeError('Analysis cancelled before scientific start')
                # Presentation I/O starts only under the run's own lease.
                # Before handoff the job can abort and release its lease
                # independently, so attaching a live path/tail at ready is unsafe.
                if ready.session_log is not None:
                    live, commands, offset, identity = ready.session_log
                    run.live_path = self._analysis_session_log = live
                    run.tail = CommandLogTail(commands, start_offset=offset, initial_identity=identity)
                    self.analysis_log_path_label.setText(f'实时日志：{live}')
                    self.analysis_log_path_label.setVisible(True)
                    self.open_analysis_runtime_log_button.setVisible(True)
                    self.copy_analysis_runtime_log_button.setVisible(True)
                self._launch_prepared_single_analysis(prepared)
            except Exception as exc:
                self._start_launch_recovery(ready, prepared, str(exc))
                return
            self._preparation_job = self._preparation_pair = None
            run.prepared_pair = None
            self.run_button.setText('继续分析')
            self._arm_analysis_log_timer(run.token, 1000)
            thread = prepared[1]
            QTimer.singleShot(5000, self, lambda: self._verify_analysis_worker_started(thread))
            self._preparation_controls = None
            self._finish_preparation_dialog(True)
            return
        if job.has_pending_ownership:
            self.stage_label.setText('准备清理失败；保留输出占用：' + outcome.message)
            self.stop_analysis_button.setEnabled(False)
            return
        if self._preparation_pair is not None:
            self._discard_prepared_single_analysis(self._preparation_pair)
        run.prepared_pair = None
        self._preparation_job = self._preparation_pair = None
        run.terminal_pending = False
        self._analysis_finished(run.token)
        self._rollback_preparation_controls()
        self._finish_preparation_dialog(False)
        self.stage_label.setText('准备已停止' if outcome.status == 'cancelled' else '准备失败')
        if self._preparation_error or outcome.status == 'failed':
            QMessageBox.warning(self, '无法准备分析', self._preparation_error or outcome.message)

    def _finish_preparation_dialog(self, launched):
        dialog, self._preparation_dialog = self._preparation_dialog, None
        if dialog is not None:
            from shiboken6 import isValid
            if isValid(dialog):
                dialog.finish_preparation(launched)

    def _capture_preparation_controls(self):
        names = ('start_ns', 'end_ns', 'use_end', 'max_analysis_frames',
                 'analysis_cpu_threads', 'generate_complex_only', 'animation_max_frames',
                 'animation_fps', 'multimer_mode', 'report_language', 'rmsd_reference_mode')
        widgets = []
        for name in names:
            widget = getattr(self, name)
            getter, setter = (('currentIndex', 'setCurrentIndex') if hasattr(widget, 'currentIndex')
                              else ('isChecked', 'setChecked') if hasattr(widget, 'isChecked')
                              else ('value', 'setValue'))
            widgets.append((widget, setter, getattr(widget, getter)()))
        return (widgets, self.residue_focus_panel.export_draft(), self.residue_focus_panel.catalog,
                self._residue_catalog, self._residue_catalog_fingerprint,
                self._residue_catalog_topology, self.run_button.text())

    def _rollback_preparation_controls(self):
        saved, self._preparation_controls = self._preparation_controls, None
        if saved is None:
            return
        widgets, draft, catalog, page_catalog, fingerprint, topology, label = saved
        from PySide6.QtCore import QSignalBlocker
        for widget, setter, value in widgets:
            with QSignalBlocker(widget):
                getattr(widget, setter)(value)
        if catalog is not None:
            self.residue_focus_panel.set_catalog(catalog)
            self.residue_focus_panel.restore_draft(draft)
        else:
            self.residue_focus_panel.clear_catalog()
        self._residue_catalog, self._residue_catalog_fingerprint = page_catalog, fingerprint
        self._residue_catalog_topology = topology
        self.run_button.setText(label)

    def _start_launch_recovery(self, ready, prepared, message):
        run = self._analysis_log_run
        run.prepared_pair = None
        self._analysis_cancel_requested = True
        # Reserve terminal disposition before queued science callbacks arrive.
        run.terminal_state = 'cancelled'
        science_finished = prepared[1]._autogmx_exit_event
        if not self._prepared_single_thread_started(prepared):
            self._discard_prepared_single_analysis(prepared)
            science_finished.set()
        else:
            prepared[1].setParent(None)
        run.terminal_pending = True
        recovery = AnalysisLaunchRecovery(ready.context, ready.request_digest, run, science_finished, message)
        if self._prepared_single_thread_started(prepared):
            recovery.producer_pair = prepared
        run.launch_recovery = recovery
        self.destroyed.connect(recovery.detach)
        recovery.stateRestored.connect(self._on_launch_state_restored)
        recovery.exited.connect(self._on_launch_recovery_exited)
        self._preparation_job = self._preparation_pair = None
        self._preparation_error = message
        self.stage_label.setText('正在安全停止启动…')
        recovery.start()

    @Slot()
    def _on_launch_state_restored(self):
        run = self._analysis_log_run
        if run is None or self.sender() is not run.launch_recovery:
            return
        recovery = run.launch_recovery
        pair = getattr(recovery, 'producer_pair', None)
        if pair is not None and recovery.science_finished.is_set():
            # The direct finished event is authoritative even if the queued
            # GUI finished slot arrives after QThread's deleteLater and loses
            # its sender. Reconcile only this recovery's captured producer;
            # never inspect a potentially deleted QObject or clear other work.
            run.producer_threads.discard(pair[1])
            run.worker_finished = not run.producer_threads
        run.terminal_pending = False
        self._analysis_finished(run.token)
        self._finalize_analysis_log_run(run.token)

    @Slot(object)
    def _on_launch_recovery_exited(self, context):
        run = self._analysis_log_run
        if run is None or run.launch_recovery is None or context != run.launch_recovery.context:
            return
        recovery = run.launch_recovery
        if recovery.error or not recovery.released:
            self.stage_label.setText('启动恢复失败；保留输出占用：' + str(recovery.error))
            self.stop_analysis_button.setEnabled(False)
            return
        self._analysis_output_lease = None
        self._frozen_single_request = None
        run.launch_recovery = None
        self._finalize_analysis_log_run(run.token)
        self._rollback_preparation_controls()
        self._finish_preparation_dialog(False)
        QMessageBox.warning(self, '无法继续分析', self._preparation_error)

    def _rerun_frozen_preview(self, inspection, relocations) -> None:
        """Copy a freshly verified request, then use the confirmed launch boundary."""
        dialog = self.sender()
        if not isinstance(dialog, AnalysisResumeDialog):
            dialog = None
        if getattr(self, "_frozen_rerun_starting", False):
            return
        launched = False
        try:
            if self.has_active_work() or self._batch_active:
                QMessageBox.information(self, "分析进行中", "请等待当前工作完成或安全停止后再重新运行。")
                return
            self._frozen_rerun_starting = True
            target = QFileDialog.getExistingDirectory(self, "选择不同的空输出目录")
            if not target:
                return
            # The modal picker runs a nested event loop: work may have started.
            if self.has_active_work() or self._batch_active:
                raise ValueError("当前已有分析工作，无法重新运行。")
            launched = self._begin_resume_preparation('rerun', inspection, relocations, Path(target), dialog)
        except Exception as exc:
            QMessageBox.warning(self, "无法重新运行", str(exc))
        finally:
            self._frozen_rerun_starting = False
            if dialog is not None:
                dialog.rerun_button.setEnabled(not launched)

    def _existing_analysis_preview_root(self):
        run = self._analysis_log_run
        if (self._dataset_discovery is not None or self._batch_active or self._resume_preview_displaying
                or self.has_active_work() or self._analysis_output_lease is not None
                or run is None or run.owned_lease is not None or not run.finish_requested
                or not run.cleanup_started or not run.worker_finished or not run.presentation_finished
                or run.producer_threads or run.terminal_pending or run.launch_recovery is not None
                or run.completion_job is not None or getattr(self, "_output_dir", None) != run.root):
            return None
        try:
            if self._resolved_analysis_output_dir() == run.root and any(
                (run.root / name).exists() for name in ("request.json", "state.json")
            ):
                return run.root
        except (OSError, ValueError):
            pass
        return None

    def _run(self) -> None:
        if self._input_read_pending():
            self.stage_label.setText("正在读取输入，请等扫描和拓扑检测完成。")
            return
        if (self._resume_preview_displaying or self.has_active_work() or self._analysis_output_lease is not None
                or (self._analysis_log_run is not None and self._analysis_log_run.owned_lease is not None)):
            return
        if resume_root := self._existing_analysis_preview_root():
            self._show_analysis_resume_preview(resume_root)
            return
        self._single_admission_pending = True
        try:
            self._run_admitted()
        finally:
            self._single_admission_pending = False
            self._refresh_analysis_start()

    def _run_admitted(self) -> None:
        readiness = self._analysis_start_readiness(admitted=True)
        if not readiness.allowed:
            self.stage_label.setText(readiness.describe())
            self._queue_analysis_start_refresh()
            return
        if self._dataset_discovery is not None:
            try:
                plan = self._build_batch_plan()
            except ValueError as exc:
                QMessageBox.warning(self, "分析无法启动", str(exc))
                return
            comparison_configuration_error = None
            try:
                comparison_request = self._build_comparison_request(plan)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "比较无法启动", str(exc))
                comparison_request = None
                comparison_configuration_error = str(exc)
            if comparison_configuration_error is None:
                self._start_batch(plan, comparison_request)
            else:
                self._start_batch(
                    plan, comparison_request, comparison_configuration_error,
                )
            return
        if self._inputs is None and self._paths:
            self._refresh_detection()
            return
        if self._inputs is None:
            QMessageBox.warning(self, "缺少输入", "请先选择输入文件或项目目录。")
            return
        ready, problems = self._inputs.runnable()
        if not ready:
            QMessageBox.warning(self, "输入不完整", "无法开始分析：\n" + "\n".join(problems))
            return
        checked_flags = self._selected_flags()
        interaction_requested = bool(
            self.residue_focus_panel.interaction_checkbox.isChecked()
        )
        if not checked_flags and not interaction_requested:
            QMessageBox.warning(self, "未选择分析", "请至少勾选一个分析项目。")
            return
        try:
            rmsd_reference_mode = self._selected_rmsd_reference_mode()
            output_dir = self._resolved_analysis_output_dir()
            big_thesis_request = self._big_thesis_request(
                checked_flags, output_dir
            )
            standard_extra = (
                self._big_thesis_standard_dependencies()
                if big_thesis_request is not None
                else ()
            )
            residue_extra = (
                self._big_thesis_residue_metrics()
                if big_thesis_request is not None
                else ()
            )
            residue_request = self._selected_residue_workflow_request(
                checked_flags,
                output_dir,
                extra_metrics=residue_extra,
                validate_topology=False,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "分析无法启动", str(exc))
            return
        ordinary_selection = [
            flag
            for flag in checked_flags
            if flag not in SELECTED_RESIDUE_ANALYSIS_FLAGS
            and flag != BIG_THESIS_FLAG
        ]
        selection = list(dict.fromkeys([*ordinary_selection, *standard_extra]))
        big_thesis_only = (
            big_thesis_request is not None
            and set(checked_flags) == {BIG_THESIS_FLAG}
            and not interaction_requested
        )
        if (
            not selection
            and residue_request is None
            and big_thesis_request is None
        ):
            QMessageBox.warning(self, "未选择分析", "请至少勾选一个分析项目。")
            return

        self._frozen_selection = tuple(selection)
        self._frozen_residue_request = residue_request
        self._frozen_big_thesis_request = big_thesis_request
        self._frozen_big_thesis_only = big_thesis_only
        try:
            snapshot = build_single_analysis_request(self)
            output_dir.mkdir(parents=True, exist_ok=True)
            lease = acquire_output_lease(output_dir, None)
        except Exception as exc:
            # No log run is ours yet. Do not call any target-writing handler.
            self.stage_label.setText("分析无法启动；输出目录未取得占用，可重试")
            QMessageBox.warning(self, "分析无法启动", str(exc))
            return
        self._analysis_output_lease = lease
        self._output_dir = output_dir
        try:
            token = self._begin_analysis_log_run(output_dir, owned_lease=lease)
            self._initialize_single_freeze(snapshot, output_dir, checked_flags, token)
        except Exception as exc:
            task = self._single_freeze_task
            if task is not None:
                self._fail_single_freeze(task, str(exc))
            else:
                # A log/UI setup error still owns its acquired lease.
                self._on_single_freeze_failed(str(exc))

    def _initialize_single_freeze(self, snapshot, output_dir, checked_flags, token):
        self._analysis_cancel_requested = False
        self.log.clear()
        self._prepare_analysis_session_log(output_dir, checked_flags)
        self._append_analysis_log(f"输出目录：{output_dir}")
        frame_cap = self.max_analysis_frames.value()
        self._append_analysis_log(
            "性能设置："
            + (
                f"PCA/聚类/DCCM 重型轨迹最多均匀使用 {frame_cap:,} 帧"
                if frame_cap > 0 else "PCA/聚类/DCCM 重型轨迹使用全部帧"
            )
            + f"；分析 CPU 线程上限 {self.analysis_cpu_threads.value()}；"
            + (
                "额外导出仅复合物轨迹；"
                if self.generate_complex_only.isChecked()
                else "不生成冗余的仅复合物轨迹；"
            )
            + "轨迹分析命令不强制使用 GPU。"
        )
        self._append_analysis_log("正在冻结分析请求与输入身份。")
        self._analysis_started_monotonic = time.monotonic()
        self._analysis_progress_percent = 0.0
        self._analysis_progress_samples = [
            (self._analysis_started_monotonic, 0.0),
        ]
        self._analysis_eta_snapshot = None
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("0.0%")
        self.progress.setVisible(True)
        self.analysis_timing.setText(
            "已耗时 00:00:00；预计剩余：正在校准（完成首个有效耗时样本后显示）"
        )
        self.analysis_timing.setVisible(True)
        self._analysis_eta_timer.start()
        self._queue_analysis_start_refresh()
        self.run_button.setText("分析进行中…")
        self.stop_analysis_button.setEnabled(True)
        self.open_output_button.setEnabled(False)
        self.open_selected_residue_plots_button.setEnabled(False)
        self.open_big_thesis_plots_button.setEnabled(False)
        self._big_thesis_summary = None
        self.open_analysis_report_button.setEnabled(False)
        self.open_analysis_failure_button.setVisible(False)
        self._analysis_failure_log = None
        self._output_dir = output_dir
        self._analysis_worker_has_started = False
        self._arm_analysis_log_timer(token, 1000)

        self._single_freeze_snapshot = snapshot
        self._prepared_single_execution = None
        self._set_resume_scientific_controls_locked(True)
        self._analysis_env_continuation_generation += 1
        task = SingleFreezeTask(self, self._analysis_log_run)
        self._single_freeze_task = task
        self._analysis_resume_cancel_event = task.cancel_event
        thread = task.thread = QThread(self)
        self._analysis_resume_io_thread = thread
        thread.setProperty("autogmxAnalysisLogToken", token)
        # Immutable producer-to-Event binding: QObject.sender() is not a
        # cross-thread DirectConnection identity contract. Only this concrete
        # thread can publish this native barrier; queued GUI exits cannot.
        thread.finished.connect(task.native_exit.set, Qt.DirectConnection)
        thread.finished.connect(task.exited)
        worker = task.worker = AnalysisResumeIOWorker(
            "freeze", snapshot, output_dir, lease=self._analysis_output_lease,
            cancel_event=task.cancel_event, execution_gate=task.execution_gate,
            prepare_single=True, single_frame_decision=task.single_frame_decision,
        )
        self._analysis_resume_io_worker = worker
        worker.setProperty("autogmxAnalysisLogToken", token)
        self._analysis_identity_registry = worker.identity_registry
        if worker.moveToThread(thread) is False:
            raise RuntimeError("freeze worker could not move to its thread")
        thread.started.connect(worker.run)
        worker.progress.connect(task.progress)
        worker.capability_question.connect(task.confirm_capability)
        worker.succeeded.connect(task.succeeded)
        worker.failed.connect(task.failed)
        # quit is thread safe; do not depend on GUI event dispatch for exit.
        worker.finished.connect(thread.quit, Qt.DirectConnection)
        # Keep the sender alive until its queued outcome and native-exit
        # messages have been consumed by this exact task.
        self._analysis_log_run.producer_threads.add(thread)
        self._analysis_log_run.worker_finished = False
        thread.start()
        if not thread.isRunning() or thread.isFinished() or task.native_exit.is_set():
            raise RuntimeError("freeze thread did not enter a live native start")
        task.admitted = True
        task.execution_gate.set()

    def _fail_single_freeze(self, task, message):
        if not task.current() or task.failure is not None:
            return
        task.failure = str(message)
        task.cancel_event.set()
        task.execution_gate.set()
        # Unobservable is not unstarted; a native exit relay must settle it.
        try:
            never_started = task.thread is None or (
                not task.thread.isRunning() and not task.thread.isFinished()
                and not task.native_exit.is_set())
        except Exception:
            never_started = False
        if not never_started and task.thread is not None:
            task.run.producer_threads.add(task.thread)
            task.run.worker_finished = False
        self._on_single_freeze_failed(task.failure)
        if never_started:
            self._single_freeze_finished(task, never_started=True)

    def _single_freeze_finished(self, task, *, never_started=False) -> None:
        if not task.current() or not (never_started or task.native_exit.is_set()):
            return
        from shiboken6 import delete, isValid
        if task.worker is not None and isValid(task.worker):
            delete(task.worker)
        task.run.producer_threads.discard(task.thread)
        task.run.worker_finished = not task.run.producer_threads
        if task.thread is not None:
            if never_started:
                delete(task.thread)
            else:
                task.thread.deleteLater()
        self._analysis_resume_io_thread = None
        self._analysis_resume_io_worker = None
        self._analysis_resume_cancel_event = None
        self._single_freeze_task = None
        task.disposed = True
        try:
            if task.failure is None:
                if task.result is None:
                    self._on_single_freeze_failed("输入冻结线程退出但未返回有效请求。")
                else:
                    self._on_single_request_frozen(task.result, task)
        except Exception as exc:
            self._on_single_freeze_failed(str(exc))
        self._finalize_analysis_log_run(task.token)
        task.deleteLater()

    @Slot(object)
    def _on_single_request_frozen(self, request: object, task=None) -> None:
        if (task is None or not task.disposed or task.failure is not None
                or task.run is not self._analysis_log_run or task.token != task.run.token
                or task.result is not request or task.run.finish_requested
                or task.continuation_taken):
            return
        task.continuation_taken = True
        if not isinstance(request, dict):
            self._on_single_freeze_failed("冻结请求格式无效。")
            return
        self._frozen_single_request = request
        self._prepared_single_execution = task.prepared
        output_dir = Path(request["output_dir"])
        if self._analysis_cancel_requested:
            try:
                self._on_analysis_cancelled("分析在输入冻结期间已安全停止。")
            finally:
                self._analysis_finished()
            return
        try:
            transition_resume_state(
                output_dir, "preparing_environment",
                request_digest=request["request_digest"],
                lease=self._analysis_output_lease,
            )
            clear_stop_request(output_dir, "analysis")
        except Exception as exc:
            self._on_single_freeze_failed(str(exc))
            return
        if self._analysis_env_ready is not True or not self._current_analysis_environment():
            self.stage_label.setText("正在执行本地分析环境检测")
            self._start_analysis_environment_process(repair=False, resume_analysis=True)
        else:
            self._start_frozen_single_analysis()

    @Slot(str)
    def _on_single_freeze_failed(self, message: str) -> None:
        self._analysis_env_continuation_generation += 1
        self._run_after_env_repair = False
        self._repair_after_env_check = False
        try:
            # These terminal handlers already guard and report persistence
            # failures. Repeating the save here can strand an exited producer.
            if self._analysis_cancel_requested:
                self._on_analysis_cancelled("分析请求冻结已安全停止：" + message)
            else:
                self._on_failed(message)
        finally:
            # Saving failure evidence is distinct from finishing our logs and
            # releasing ownership; the existing native/lease barriers remain.
            self._analysis_finished()

    def _start_frozen_single_analysis(self) -> None:
        request = self._frozen_single_request
        if request is None or self._analysis_output_lease is None:
            return
        if self._analysis_cancel_requested:
            try:
                self._on_analysis_cancelled("分析在科学工作启动前已安全停止。")
            finally:
                self._analysis_finished(self._analysis_log_run.token)
            return
        output_dir = Path(request["output_dir"])
        prepared = None
        try:
            bundle = self._prepared_single_execution
            if (not isinstance(bundle, PreparedSingleAnalysis) or bundle.request is not request
                    or bundle.execution.execution_request != request
                    or read_frozen_request(output_dir) != request):
                raise ValueError("冻结请求已改变或缺少后台准备结果，请重新检查后继续。")
            state = read_resume_state(output_dir)
            if state.get("approved_relocations"):
                raise ValueError("首次分析准备不接受更改后的输入重定位。")
            prepared = self._construct_prepared_single_analysis(request, bundle.execution)
            self._stage_prepared_single_analysis(prepared)
            if state["state"] != "running":
                transition_resume_state(
                    output_dir, "running", request_digest=request["request_digest"],
                    lease=self._analysis_output_lease,
                )
            self._launch_prepared_single_analysis(prepared)
        except Exception as exc:
            if prepared is not None and not self._prepared_single_thread_started(prepared):
                self._discard_prepared_single_analysis(prepared)
            self._on_single_freeze_failed(str(exc))

    def _prepare_frozen_single_analysis(self, request, approved):
        with strong_file_identity_scope(getattr(self, "_analysis_identity_registry", None)):
            return self._prepare_frozen_single_analysis_with_identity(request, approved)

    def _prepare_frozen_single_analysis_with_identity(self, request, approved):
        execution = decode_verified_execution_request(request, approved)
        return self._construct_prepared_single_analysis(request, execution)

    def _construct_prepared_single_analysis(self, request, execution):
        """Construct and wire verified domain data without input I/O or start."""
        output_dir = Path(request["output_dir"])
        worker = thread = None
        try:
            decoded = execution.decoded
            self._prepared_resume_residue_request = decoded.get("residue_request")
            worker = StandaloneAnalysisWorker(
                decoded["inputs"], output_dir, decoded["selection"],
                decoded["start_ns"], decoded["end_ns"], decoded["gmx"],
                decoded["language"], decoded["animation_max_frames"],
                decoded["animation_fps"], decoded["max_analysis_frames"],
                decoded["analysis_cpu_threads"], decoded["generate_complex_only"],
                rmsd_reference_mode=decoded["rmsd_reference_mode"],
                residue_request=decoded["residue_request"],
                big_thesis_request=decoded["big_thesis_request"],
                big_thesis_only=decoded["big_thesis_only"],
                multimer_mode=decoded["multimer_mode"],
                aggregate_fingerprint=decoded["aggregate_fingerprint"],
            )
            worker.identity_registry = getattr(self, "_analysis_identity_registry", None)
            worker.frozen_input_records = deepcopy(list(execution.frozen_input_records))
            thread = QThread(self)
            thread._autogmx_exit_event = threading.Event()
            thread.finished.connect(thread._autogmx_exit_event.set, Qt.DirectConnection)
            if self._analysis_log_run is not None:
                thread.setProperty("autogmxAnalysisLogToken", self._analysis_log_run.token)
                worker.setProperty("autogmxAnalysisLogToken", self._analysis_log_run.token)
            thread.started.connect(worker.run)
            worker.started.connect(self._on_analysis_worker_started)
            worker.progress.connect(self._on_progress)
            worker.timing.connect(self._on_analysis_timing)
            worker.finished.connect(self._on_done)
            worker.failed.connect(self._on_failed)
            worker.cancelled.connect(self._on_analysis_cancelled)
            worker.finished.connect(thread.quit)
            worker.failed.connect(thread.quit)
            worker.cancelled.connect(thread.quit)
            worker.finished.connect(worker.deleteLater)
            worker.failed.connect(worker.deleteLater)
            worker.cancelled.connect(worker.deleteLater)
            thread.finished.connect(worker.deleteLater)
            thread.finished.connect(self._analysis_finished)
            if worker.moveToThread(thread) is False:
                raise RuntimeError("analysis worker could not move to its prepared thread")
            self._track_analysis_log_producer(thread, self._analysis_log_run.token)
            thread.finished.connect(thread.deleteLater)
            return worker, thread
        except Exception:
            self._discard_prepared_single_analysis((worker, thread))
            raise

    @staticmethod
    def _prepared_single_thread_started(prepared) -> bool:
        thread = prepared[1]
        return thread is not None and (thread.isRunning() or thread.isFinished())

    def _discard_prepared_single_analysis(self, prepared) -> None:
        """Dispose only objects whose thread never started (no concurrent events)."""
        from shiboken6 import delete
        worker, thread = prepared
        if self._prepared_single_thread_started(prepared):
            raise RuntimeError("cannot discard a started analysis thread")
        run = self._analysis_log_run
        if (thread is not None and self._thread is thread and run is not None
                and thread.property("autogmxAnalysisLogToken") == run.token):
            # A staged producer which never started cannot emit its terminal
            # payload. Existing launch-error recovery owns its disposition.
            run.terminal_pending = False
        if thread is not None:
            self._untrack_unstarted_analysis_log_producer(thread)
        # deleteLater cannot run on a thread which never entered its event loop.
        if worker is not None:
            delete(worker)
        if thread is not None:
            thread.deleteLater()
        if self._thread is thread:
            self._thread = None
            self._analysis_worker = None

    def _stage_prepared_single_analysis(self, prepared) -> None:
        worker, thread = prepared
        # Establish this before scientific start; thread.finished is not a
        # guarantee that its queued terminal payload has been handled.
        self._analysis_log_run.terminal_pending = True
        self._thread = thread
        self._update_manual_comparison_button()
        # Keep a Python-side strong reference.  Without it PySide may collect
        # the worker before QThread emits started(), leaving the UI at 0%.
        self._analysis_worker = worker
        self._analysis_worker_has_started = False
        self._update_vmd_buttons()
        QTimer.singleShot(5000, self, lambda: self._verify_analysis_worker_started(thread))

    @staticmethod
    def _launch_prepared_single_analysis(prepared) -> None:
        thread = prepared[1]
        thread.start()
        if not (thread.isRunning() or thread.isFinished()):
            raise RuntimeError("analysis thread did not start; the saved analysis remains resumable")

    def _stop_analysis(self) -> None:
        job = self._preparation_job
        if job is not None:
            self._analysis_cancel_requested = True
            job.cancel()
            self.stop_analysis_button.setEnabled(False)
            self.stage_label.setText('正在安全停止准备…')
            return
        if self._analysis_log_run is not None and self._analysis_log_run.launch_recovery is not None:
            return
        copies = [job for job in self._copy_preparation_jobs if job.active or job.has_pending_ownership]
        if copies:
            for job in copies:
                job.cancel()
            self.stage_label.setText('正在安全停止复制…')
            return
        run = self._analysis_log_run
        if run is not None and run.cleanup_error is not None:
            self._finalize_analysis_log_run(run.token)
            return
        job = self._completion_validation_job
        if job is not None:
            self._analysis_cancel_requested = True
            job.cancel_event.set()
            self.stop_analysis_button.setEnabled(False)
            self.stage_label.setText("正在安全停止校验…")
            return
        if self._analysis_resume_io_thread is not None and self._thread is None:
            self._analysis_env_continuation_generation += 1
            event = self._analysis_resume_cancel_event
            if event is not None:
                event.set()
            self._analysis_cancel_requested = True
            self._run_after_env_repair = False
            self._repair_after_env_check = False
            self.stop_analysis_button.setEnabled(False)
            self.stage_label.setText("正在安全停止输入冻结…")
            return
        if self._frozen_single_request is not None and self._thread is None:
            if run is None or run.terminal_state is not None:
                return
            if run.stopping_environment is not None:
                if self.stop_analysis_button.isEnabled():
                    self._signal_analysis_environment_stop()
                return
            self._analysis_env_continuation_generation += 1
            self._analysis_cancel_requested = True
            self._run_after_env_repair = False
            self._repair_after_env_check = False
            process = self._analysis_env_process
            if process is None:
                self._finish_environment_stop(run)
                return
            run.stopping_environment = process
            self.stop_analysis_button.setEnabled(False)
            self.resume_analysis_button.setEnabled(False)
            self.repair_analysis_env.setEnabled(False)
            self._connect_analysis_environment_exit(process)
            if process.state() == QProcess.NotRunning:
                self._analysis_environment_finished(process.exitCode(), self._analysis_env_current_repair,
                                                    crashed=process.exitStatus() == QProcess.CrashExit)
            else:
                self._signal_analysis_environment_stop()
            return
        if self._residue_dynamics_thread is not None:
            if QMessageBox.question(
                self,
                "安全停止重点残基分析",
                "将停止参考帧扫描或逐帧重点残基计算；未完成的临时目录不会提升为最终结果。"
                "确认吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            output_dir = self._residue_dynamics_output_dir
            if output_dir is not None:
                legacy_request_stop(
                    output_dir,
                    scope="residue_dynamics",
                    reason="用户在独立分析界面安全停止重点残基分析",
                )
            self._residue_dynamics_cancel_requested = True
            self.stop_analysis_button.setEnabled(False)
            self.stage_label.setText("正在安全停止重点残基分析…")
            self.residue_analysis_status.setText(
                "已发出安全停止请求；正在结束当前帧批次。"
            )
            return
        if self._thread is None and self._comparison_thread is not None:
            if QMessageBox.question(
                self, "安全停止比较", "将停止当前数据集比较。确认吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            self._cancel_comparison("用户点击安全停止")
            self.stop_analysis_button.setEnabled(False)
            return
        if self._thread is None:
            return
        if QMessageBox.question(
            self,
            "安全停止分析",
            "将停止当前分析命令或动画渲染。已完成命令、CSV、图像和动画帧会保留，"
            "再次点击“从断点继续分析”可直接复用。确认吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        output_dir = getattr(self, "_output_dir", None)
        if output_dir is None:
            return
        if self._batch_state is not None and self._active_batch_job is not None:
            self._batch_state.request_stop()
            self._write_batch_summaries()
        legacy_request_stop(
            Path(output_dir),
            scope="analysis",
            reason="用户在独立分析界面点击安全停止",
        )
        self._analysis_cancel_requested = True
        self.stop_analysis_button.setEnabled(False)
        self.stage_label.setText("正在安全停止分析…")
        self._append_analysis_log(
            "已发出安全停止请求；正在结束当前命令并保存可续算断点。"
        )

    def _signal_analysis_environment_stop(self) -> None:
        self.stage_label.setText("正在安全停止环境准备，等待当前操作完成并退出…")
        if self._analysis_env_control is not None:
            try:
                (Path(self._analysis_env_control.name) / "stop").touch()
            except OSError as exc:
                self.stage_label.setText("停止信号写入失败，可点击安全停止重试")
                self._append_analysis_log(f"无法通知环境进程停止，继续等待其退出：{exc}")
                self.stop_analysis_button.setEnabled(True)
                return
        self.stop_analysis_button.setEnabled(False)

    def _finish_environment_stop(self, run: AnalysisLogRun, *, forced: bool = False) -> None:
        try:
            message = (
                "环境准备已强制停止，分析未启动。" if forced
                else "分析在环境准备期间已安全停止。"
            )
            self._on_analysis_cancelled(message)
            if forced:
                self.stage_label.setText("环境准备已强制停止，可从断点继续分析")
        finally:
            run.stopping_environment = None
            if run.finish_requested:
                self._finalize_analysis_log_run(run.token)
            else:
                self._analysis_finished(run.token)

    @Slot(str)
    def _on_analysis_cancelled(self, message: str) -> None:
        run = self._analysis_log_run
        if run is not None and run.terminal_state is not None:
            return
        if run is not None:
            run.terminal_state = "cancelled"
        self._analysis_cancel_requested = True
        if self._completion_validation_job is not None:
            self._completion_validation_job.cancel_event.set()
        self.stage_label.setText("分析已安全停止，可从断点继续")
        self.progress.setFormat(
            f"已停止 · {self._analysis_progress_percent:.1f}% · 可继续"
        )
        self._append_analysis_log("\n" + message)
        self._append_analysis_log(
            "再次点击“从断点继续分析”：已完成 GROMACS 输出按指纹复用，"
            "整体动画从首个缺失帧继续。"
        )
        self.open_output_button.setEnabled(True)
        try:
            self._single_state_terminal("cancelled")
        except Exception as exc:
            self._append_analysis_log(f"停止状态无法保存，保留现场供恢复：{exc}")
        self._settle_analysis_terminal("cancelled")

    @Slot()
    def _on_analysis_worker_started(self) -> None:
        if self._thread is None or (self._analysis_log_run is not None and self._analysis_log_run.launch_recovery is not None):
            return
        self._analysis_worker_has_started = True
        self._on_progress("分析工作线程已启动，正在准备输入文件", 0.5)

    def _verify_analysis_worker_started(self, thread: QThread | None = None) -> None:
        from shiboken6 import isValid

        if thread is None:
            thread = self._thread
        run = self._analysis_log_run
        if (thread is None or self._preparation_active() or self._thread is not thread or not isValid(thread)
                or self._analysis_worker_has_started or (run is not None and run.terminal_state is not None)):
            return
        message = (
            "分析工作线程在 5 秒内没有启动。AutoGMX 已停止空转，"
            "请查看运行日志；这通常表示 Qt 工作对象被提前释放或线程初始化失败。"
        )
        self._append_analysis_log(message)
        self._on_failed(message)
        if isValid(thread):
            thread.requestInterruption()
            thread.quit()

    @Slot(str, float)
    def _on_progress(self, message: str, percent: float) -> None:
        # Compatibility fallbacks can add commands, so never move the visible
        # progress backwards if a later phase estimate is conservative.
        if float(percent) >= 0.0:
            self._analysis_progress_percent = max(
                self._analysis_progress_percent,
                min(100.0, float(percent)),
            )
        self.progress.setRange(0, 1000)
        self.progress.setValue(round(self._analysis_progress_percent * 10))
        self.progress.setFormat(f"{self._analysis_progress_percent:.1f}%")
        now = time.monotonic()
        if (
            not self._analysis_progress_samples
            or self._analysis_progress_percent
            > self._analysis_progress_samples[-1][1]
        ):
            self._analysis_progress_samples.append(
                (now, self._analysis_progress_percent),
            )
            self._analysis_progress_samples = self._analysis_progress_samples[-300:]
        self.stage_label.setText(message)
        self._append_analysis_log(
            f"· [{self._analysis_progress_percent:5.1f}%] {message}"
        )
        self._update_analysis_timing()

    @Slot(object)
    def _on_analysis_timing(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        self._analysis_eta_snapshot = dict(payload)
        event = str(payload.get("event") or "")
        duration = payload.get("duration_seconds")
        weight = float(payload.get("weight") or 0.0)
        if event == "finished" and duration is not None and weight >= 0.5:
            remaining = payload.get("remaining_seconds")
            remaining_text = (
                "校准中" if remaining is None else format_wall_time(float(remaining))
            )
            confidence_labels = {"low": "低", "medium": "中", "high": "高"}
            confidence = confidence_labels.get(
                str(payload.get("confidence") or "low"), "低",
            )
            self._append_analysis_log(
                "ETA 校准："
                f"{payload.get('operation', 'GROMACS')} 实测 {format_wall_time(float(duration))}；"
                f"预计剩余 {remaining_text}；置信度 {confidence}。"
            )
        elif event == "phase":
            self._append_analysis_log(
                f"ETA 已切换到 {payload.get('operation', '后处理')} 阶段重新估算。"
            )
        self._update_analysis_timing()

    def _update_analysis_timing(self) -> None:
        if self._analysis_started_monotonic is None:
            return
        now = time.monotonic()
        elapsed = max(0.0, now - self._analysis_started_monotonic)
        snapshot = self._analysis_eta_snapshot or {}
        estimated = snapshot.get("remaining_seconds")
        if self._analysis_progress_percent >= 100.0:
            eta_text = "00:00:00（已完成）"
        elif estimated is None:
            eta_text = "正在校准（完成首个有效耗时样本后显示）"
        else:
            recorded = float(snapshot.get("recorded_monotonic") or now)
            eta = max(0.0, float(estimated) - max(0.0, now - recorded))
            if eta <= 0.0:
                eta_text = "正在重新估算（当前步骤超过历史耗时）"
            else:
                confidence_labels = {"low": "低", "medium": "中", "high": "高"}
                confidence = confidence_labels.get(
                    str(snapshot.get("confidence") or "low"), "低",
                )
                eta_text = f"{format_wall_time(eta)}（置信度 {confidence}）"
        self.analysis_timing.setText(
            f"已耗时 {format_wall_time(elapsed)}；预计剩余 {eta_text}"
        )

    def _selected_residue_plots_dir(self) -> Path | None:
        output_dir = getattr(self, "_output_dir", None)
        if output_dir is None:
            return None
        return (
            Path(output_dir).expanduser().resolve()
            / "selected_residues"
            / "plots"
        )

    def _existing_selected_residue_plots(
        self, residue_summary: dict[str, object]
    ) -> tuple[Path, ...]:
        """Return only listed, existing figure files below the fixed plot root."""

        root = self._selected_residue_plots_dir()
        output_dir = getattr(self, "_output_dir", None)
        if root is None or output_dir is None:
            return ()
        try:
            listed = _analysis_summary_items(residue_summary, "plot_paths")
        except ValueError as exc:
            self._append_analysis_log(f"所选氨基酸图清单无效：{exc}")
            return ()
        existing: list[Path] = []
        seen: set[Path] = set()
        for value in listed:
            if not value:
                continue
            candidate = Path(str(value)).expanduser()
            if not candidate.is_absolute():
                candidate = Path(output_dir) / candidate
            candidate = candidate.resolve()
            if (
                candidate in seen
                or candidate.suffix.lower()
                not in SELECTED_RESIDUE_PLOT_SUFFIXES
                or not candidate.is_relative_to(root)
                or not candidate.is_file()
            ):
                continue
            seen.add(candidate)
            existing.append(candidate)
        return tuple(existing)

    def _open_selected_residue_plots(self) -> None:
        """Open only the validated selected-residue plot directory."""

        target = self._selected_residue_plots_dir()
        if target is None or not target.is_dir():
            QMessageBox.information(
                self,
                "所选氨基酸图尚未生成",
                "当前输出中没有所选氨基酸图目录。",
            )
            return
        try:
            has_figure = any(
                path.is_file()
                and path.suffix.lower() in SELECTED_RESIDUE_PLOT_SUFFIXES
                for path in target.rglob("*")
            )
        except OSError:
            has_figure = False
        if not has_figure:
            QMessageBox.information(
                self,
                "所选氨基酸图尚未生成",
                "图目录中没有 PNG、SVG、PDF 或 TIFF 文件。",
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _big_thesis_plots_dir(
        self, output_dir: Path | None = None,
    ) -> Path | None:
        if output_dir is None:
            output_dir = getattr(self, "_output_dir", None)
        if output_dir is None:
            return None
        return Path(output_dir).expanduser().resolve() / "big_thesis_plots"

    def _current_big_thesis_context(
        self,
    ) -> tuple[Path, dict[str, object]] | None:
        """Return only the selected dataset's frozen big-thesis result."""

        dataset_id = self.dataset_panel.current_dataset_id()
        jobs = (
            self._batch_jobs_by_id
            if self._batch_active
            else self._completed_batch_jobs_by_id
        )
        results = (
            self._dataset_big_thesis_results
            if self._batch_active
            else self._completed_dataset_big_thesis_results
        )
        job = jobs.get(dataset_id or "")
        nested = results.get(dataset_id or "")
        if job is not None and isinstance(nested, dict):
            return Path(job.output_dir), dict(nested)
        # A direct, non-batch run retains the original single-output behavior.
        # Never use this fallback while completed batch jobs exist: its
        # ``_output_dir`` deliberately points at the shared batch root.
        if (
            not self._batch_active
            and not self._completed_batch_jobs_by_id
            and self._dataset_discovery is None
        ):
            output = getattr(self, "_output_dir", None)
            summary = getattr(self, "_big_thesis_summary", None)
            if output is not None and isinstance(summary, dict):
                return Path(output), summary
        return None

    def _existing_big_thesis_plots(
        self,
        big_summary: dict[str, object],
        output_dir: Path | None = None,
    ) -> tuple[Path, ...]:
        """Validate only manifest-listed figures below the fixed output root."""

        root = self._big_thesis_plots_dir(output_dir)
        if output_dir is None:
            output_dir = getattr(self, "_output_dir", None)
        if root is None or output_dir is None:
            return ()
        try:
            listed = _analysis_summary_items(big_summary, "plot_paths")
        except ValueError as exc:
            self._append_analysis_log(f"大论文图清单无效：{exc}")
            return ()
        existing: list[Path] = []
        seen: set[Path] = set()
        for value in listed:
            if not value:
                continue
            candidate = Path(str(value)).expanduser()
            if not candidate.is_absolute():
                candidate = Path(output_dir) / candidate
            raw_candidate = Path(os.path.abspath(candidate))
            raw_root = Path(os.path.abspath(root))
            if self._path_has_reparse_component(
                raw_candidate,
                stop=raw_root,
            ):
                continue
            try:
                candidate = raw_candidate.resolve(strict=True)
            except OSError:
                continue
            if (
                candidate in seen
                or candidate.suffix.lower() not in BIG_THESIS_PLOT_SUFFIXES
                or not candidate.is_relative_to(root)
                or not candidate.is_file()
            ):
                continue
            seen.add(candidate)
            existing.append(candidate)
        return tuple(existing)

    def _batch_big_thesis_manifest_is_valid(
        self,
        output_dir: Path,
        big_summary: dict[str, object],
    ) -> bool:
        """Require a real, item-owned manifest for frozen batch results."""

        raw = big_summary.get("manifest")
        if not isinstance(raw, (str, os.PathLike)):
            return False
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = Path(output_dir) / candidate
        root = self._big_thesis_plots_dir(output_dir)
        safe = self._safe_contained_regular_file(candidate, root)
        return bool(
            safe is not None
            and safe.name == "big_thesis_plot_manifest.json"
            and root is not None
            and safe.parent == root.resolve(strict=True)
        )

    def _current_context_big_thesis_plots(
        self,
        output_dir: Path,
        big_summary: dict[str, object],
    ) -> tuple[Path, ...]:
        has_batch_owner = bool(
            self._batch_jobs_by_id
            if self._batch_active
            else self._completed_batch_jobs_by_id
        )
        if has_batch_owner and not self._batch_big_thesis_manifest_is_valid(
            output_dir,
            big_summary,
        ):
            return ()
        return self._existing_big_thesis_plots(big_summary, output_dir)

    def _open_big_thesis_plots(self) -> None:
        """Open only the selected combination's validated fixed plot root."""

        context = self._current_big_thesis_context()
        output_dir, summary = context if context is not None else (None, None)
        root = self._big_thesis_plots_dir(output_dir)
        if (
            context is None
            or root is None
            or not root.is_dir()
            or not isinstance(summary, dict)
            or not self._current_context_big_thesis_plots(
                output_dir,
                summary,
            )
        ):
            self.open_big_thesis_plots_button.setEnabled(False)
            QMessageBox.information(
                self,
                "大论文图尚未生成",
                "当前结果清单中没有可打开的大论文图。",
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(root)))

    @Slot(object)
    def _on_done(self, summary) -> None:
        if not isinstance(summary, dict):
            self._on_failed("分析工作线程返回了无效摘要。")
            return
        run = self._analysis_log_run
        if run is not None and (run.terminal_state is not None or run.cleanup_started):
            return
        if self._analysis_cancel_requested:
            self._on_analysis_cancelled("分析已安全停止。")
            return
        if self._completion_needs_validation():
            self._schedule_completion_validation(summary)
            return
        self._apply_completed_analysis_summary(summary)

    def _completion_needs_validation(self) -> bool:
        if self._frozen_single_request is None:
            return False
        effective = self._frozen_single_request.get("request", {})
        return bool(isinstance(effective, Mapping) and (
            effective.get("selection") or effective.get("residue_request")
            or not effective.get("big_thesis_only", False)))

    def _schedule_completion_validation(self, summary: dict):
        if self._completion_validation_job is not None:
            return
        request = self._frozen_single_request
        root = Path(request["output_dir"])
        if self._analysis_log_run is None:
            self._begin_analysis_log_run(root)
            self._analysis_log_run.owned_lease = self._analysis_output_lease
        run = self._analysis_log_run
        run.terminal_pending = True
        context = CompletionValidationContext(run.token, root, request.get("request_digest"))
        self._queue_analysis_start_refresh()
        self.stop_analysis_button.setEnabled(True)
        self._set_resume_scientific_controls_locked(True)
        self.stage_label.setText("正在校验分析结果…")
        try:
            job = AnalysisCompletionValidationJob(
                context, summary, run,
                identity_registry=getattr(self, "_analysis_identity_registry", None),
            )
            self._completion_validation_job = run.completion_job = job
            job.outcomeReady.connect(self._on_completion_validation_outcome)
            job.progress.connect(self._on_completion_validation_progress)
            job.exited.connect(self._on_completion_validation_exited)
            job.start()
        except Exception as exc:
            self._on_failed(f"分析结果校验无法启动：{exc}")

    def _matches_completion_validation(self, outcome) -> bool:
        job = self._completion_validation_job
        run = self._analysis_log_run
        request = self._frozen_single_request
        return bool(isinstance(outcome, CompletionValidationOutcome)
            and job is not None and run is not None and request is not None
            and outcome.context == job.context
            and outcome.context == CompletionValidationContext(
                run.token, Path(request["output_dir"]), request.get("request_digest"))
            and not run.cleanup_started and run.terminal_state is None)

    @Slot(object)
    def _on_completion_validation_outcome(self, outcome):
        if self._matches_completion_validation(outcome):
            self._accept_completion_validation_outcome(outcome)

    def _accept_completion_validation_outcome(self, outcome):
        job = self._completion_validation_job
        if self._analysis_cancel_requested or job.cancel_event.is_set() or outcome.status == "cancelled":
            self._on_analysis_cancelled("分析结果信任校验已取消。")
        elif outcome.status == "success" and isinstance(outcome.summary, dict):
            try:
                self._apply_completed_analysis_summary(outcome.summary)
            except Exception as exc:
                self._on_failed(f"分析结果完成状态无法保存：{exc}")
        else:
            message = outcome.message if isinstance(outcome.message, str) else ""
            self._on_failed(message or "分析结果信任清单校验失败。")

    @Slot(object)
    def _on_completion_validation_progress(self, progress):
        if isinstance(progress, CompletionValidationProgress) and self._matches_completion_validation(
            CompletionValidationOutcome(progress.context, "progress", "", None)
        ) and not self._analysis_cancel_requested:
            self.stage_label.setText("正在校验分析结果… " + progress.message)

    @Slot(object)
    def _on_completion_validation_exited(self, context):
        job = self._completion_validation_job
        if job is None or job.context != context:
            return
        # Keep the job identity until outcome acceptance even if finished was
        # delivered first. Clearing here would reject the pending outcome.
        if self._analysis_log_run.terminal_pending:
            return
        self._completion_validation_job = None
        self._analysis_log_run.completion_job = None
        self._finalize_analysis_log_run(context.token)

    def _settle_analysis_terminal(self, state):
        run = self._analysis_log_run
        if run is None:
            return
        if run.terminal_state is None:
            run.terminal_state = state
        run.terminal_pending = False
        job = self._completion_validation_job
        if job is not None and job._exited:
            self._on_completion_validation_exited(job.context)
        self._finalize_analysis_log_run(run.token)

    def _apply_completed_analysis_summary(self, summary: dict):
        if self._frozen_single_request is not None:
            state = read_resume_state(self._frozen_single_request["output_dir"])
            if isinstance(state, Mapping) and state.get("state") in {"failed", "cancelled"}:
                if state["state"] == "cancelled":
                    self._on_analysis_cancelled("分析已安全停止。")
                else:
                    self._on_failed("分析已失败，忽略迟到的完成摘要。")
                return
            self._single_state_terminal("completed")
        self._analysis_cancel_requested = False
        self._on_progress("分析完成", 100.0)
        plots = summary.get("plots", [])
        csv_files = summary.get("csv_files", [])
        warnings = summary.get("warnings", [])
        self.stage_label.setText("分析完成")
        self.open_selected_residue_plots_button.setEnabled(False)
        self.open_big_thesis_plots_button.setEnabled(False)
        self._big_thesis_summary = None
        self._append_analysis_log(
            f"\n完成：图表 {len(plots)} 个、CSV {len(csv_files)} 个、警告 {len(warnings)} 条。"
        )
        residue_summary = summary.get("selected_residues")
        if isinstance(residue_summary, dict):
            residue_plots = self._existing_selected_residue_plots(
                residue_summary
            )
            residue_plot_dir = self._selected_residue_plots_dir()
            residue_status = str(residue_summary.get("status") or "")
            if residue_status == "numeric_complete_plots_partial":
                status_text = "数值完成、图表部分失败"
                self.stage_label.setText(
                    "分析完成（所选氨基酸图表部分失败）"
                )
            elif residue_status == "complete":
                status_text = "所选氨基酸分析完成"
            else:
                status_text = (
                    f"所选氨基酸分析状态：{residue_status}"
                    if residue_status
                    else "所选氨基酸分析已返回结果"
                )
            self.residue_analysis_status.setText(
                f"{status_text}；已验证图文件 {len(residue_plots)} 个。"
            )
            self._append_analysis_log(
                "所选氨基酸："
                f"{status_text}；图文件 {len(residue_plots)} 个；"
                f"图目录：{residue_plot_dir}"
            )
            self.open_selected_residue_plots_button.setEnabled(
                bool(residue_plots)
            )
        big_summary = summary.get("big_thesis_plots")
        if isinstance(big_summary, dict):
            self._big_thesis_summary = dict(big_summary)
            big_output = (
                self._active_batch_job.output_dir
                if self._batch_active and self._active_batch_job is not None
                else getattr(self, "_output_dir", None)
            )
            big_plots = self._existing_big_thesis_plots(
                big_summary,
                Path(big_output) if big_output is not None else None,
            )
            big_root = self._big_thesis_plots_dir(
                Path(big_output) if big_output is not None else None,
            )
            big_status = str(big_summary.get("status") or "")
            failed_outputs = big_summary.get("failed_outputs", [])
            failed_count = (
                len(failed_outputs)
                if isinstance(failed_outputs, (list, tuple))
                else 0
            )
            if big_status == "partial":
                self.stage_label.setText("分析完成（大论文图部分失败）")
                self._append_analysis_log("大论文图部分失败。")
            elif big_status == "failed":
                self.stage_label.setText("分析完成（大论文图生成失败）")
            self._append_analysis_log(
                "大论文图："
                f"状态 {big_status or 'unknown'}；成功文件 {len(big_plots)} 个；"
                f"失败输出 {failed_count} 个；目录：{big_root}"
            )
            self.open_big_thesis_plots_button.setEnabled(bool(big_plots))
        report = summary.get("report", {})
        report_html = report.get("html") if isinstance(report, dict) else None
        self._analysis_report = Path(report_html) if report_html else None
        if self._analysis_report and self._analysis_report.is_file():
            self._append_analysis_log(f"  图文报告 {self._analysis_report}")
            self.open_analysis_report_button.setEnabled(True)
        for item in csv_files:
            self._append_analysis_log(f"  CSV  {item}")
        for item in plots:
            self._append_analysis_log(f"  图   {item}")
        for item in warnings:
            self._append_analysis_log(f"  警告 {item}")
        self.open_output_button.setEnabled(True)
        self.run_button.setText("重新运行分析")
        self._update_batch_report_buttons()
        self._settle_analysis_terminal("completed")

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        run = self._analysis_log_run
        if run is not None and run.terminal_state is not None:
            return
        if run is not None:
            # Reserve disposition before a modal dialog can deliver queued
            # cancellation/outcome events in its nested Qt event loop.
            run.terminal_state = "failed"
        if self._completion_validation_job is not None:
            self._completion_validation_job.cancel_event.set()
        try:
            self._single_state_terminal("failed")
        except Exception as exc:
            message += f"\n失败状态无法保存，保留现场供恢复：{exc}"
        self.stage_label.setText("分析失败")
        self.progress.setFormat(
            f"失败 · {self._analysis_progress_percent:.1f}%"
        )
        suggestion = diagnose(message)
        detail = message if not suggestion else f"{message}\n\n可能原因/建议：\n{suggestion}"
        self._append_analysis_log(f"\n失败：{detail}")
        failure_log = self._write_analysis_failure_log(detail)
        if failure_log is not None:
            self._analysis_failure_log = failure_log
            self.open_analysis_failure_button.setVisible(True)
            self._append_analysis_log(f"\n分析失败日志：{failure_log}")
        self._settle_analysis_terminal("failed")
        QMessageBox.critical(self, "分析失败", detail)

    def _single_state_terminal(self, target: str) -> None:
        request = self._frozen_single_request
        lease = self._analysis_output_lease
        if request is None or lease is None:
            return
        from analysis.resume import read_resume_state
        state = read_resume_state(request["output_dir"])
        if not isinstance(state, Mapping):
            return
        current = str(state.get("state", ""))
        if current in {"completed", "failed", "cancelled"}:
            return
        if current == "created":
            transition_resume_state(
                request["output_dir"], "preparing_environment",
                request_digest=request["request_digest"], lease=lease,
            )
            current = "preparing_environment"
        if target == "completed" and current != "running":
            raise ValueError("analysis cannot complete before the scientific worker runs")
        transition_resume_state(
            request["output_dir"], target,
            request_digest=request["request_digest"], lease=lease,
        )

    @Slot()
    def _analysis_finished(self, token: int | None = None) -> None:
        sender = self.sender()
        if sender is not None and hasattr(sender, "property"):
            sender_token = sender.property("autogmxAnalysisLogToken")
            if sender_token is not None:
                token = sender_token
        run = self._analysis_log_run
        if run is None:
            # Existing direct terminal callers can have an already owned lease
            # without a prepared presentation tail.
            root = getattr(self, "_output_dir", None)
            if root is None:
                return
            self._begin_analysis_log_run(Path(root))
            run = self._analysis_log_run
            run.owned_lease = self._analysis_output_lease
        if token is None:
            token = run.token
        if token != run.token or run.cleanup_started or run.finish_requested:
            return
        run.finish_requested = True
        self._analysis_log_timer.stop()
        if run.tail is not None:
            run.tail.begin_finish(now=time.monotonic())
            self._refresh_analysis_command_log(token)
        else:
            run.presentation_finished = True
            self._finalize_analysis_log_run(token)

    def _finalize_analysis_log_run(self, token: int) -> None:
        run = self._analysis_log_run
        if run is None or run.token != token or run.cleanup_started:
            return
        if self._single_freeze_task is not None or run.stopping_environment is not None:
            return
        if run.launch_recovery is not None:
            if run.finish_requested and run.presentation_finished and run.worker_finished and not run.terminal_pending:
                recovery = run.launch_recovery
                if not recovery.logs_finished.is_set():
                    if run.tail is not None:
                        run.tail.close()
                        run.tail = None
                    self._append_analysis_log('分析启动恢复的日志收尾已完成。')
                    # No later GUI finalization may append under a lease the
                    # background recovery is now allowed to release.
                    run.live_path = None
                    recovery.logs_finished.set()
            return
        if self._preparation_job is not None:
            return
        if not (run.finish_requested and run.presentation_finished and run.worker_finished) or run.terminal_pending:
            return
        run.cleanup_started = True
        batch_active = self._batch_state is not None and bool(self._batch_jobs)
        self._analysis_log_timer.stop()
        if run.tail is not None:
            run.tail.close()
            run.tail = None
        self._append_analysis_log("分析工作线程已结束。")
        relay = self._batch_terminal_relay
        self._batch_terminal_relay = None
        if relay is not None:
            relay.deleteLater()
        self._thread = None
        self._update_manual_comparison_button()
        self._analysis_worker = None
        self._analysis_worker_has_started = False
        self._update_vmd_buttons()
        self._analysis_eta_timer.stop()
        self._update_analysis_timing()
        self._analysis_started_monotonic = None
        if not batch_active and run.owned_lease is not None:
            try:
                run.owned_lease.close()
            except Exception as exc:
                run.cleanup_started = False
                run.cleanup_error = str(exc)
                self.stage_label.setText("分析资源释放失败；点击安全停止重试")
                self._append_analysis_log(f"输出租约释放失败，保留占用：{exc}")
                self._queue_analysis_start_refresh()
                self.stop_analysis_button.setEnabled(True)
                return
            run.cleanup_error = None
            if self._analysis_output_lease is run.owned_lease:
                self._analysis_output_lease = None
            run.owned_lease = None
            self._frozen_single_request = None
            self._prepared_single_execution = None
            self._single_freeze_snapshot = None
        if run.destroyed_callback is not None:
            self.destroyed.disconnect(run.destroyed_callback)
            run.destroyed_callback = None
        self._set_resume_scientific_controls_locked(False)
        if batch_active:
            self._active_batch_job = None
            self._update_batch_report_buttons()
            QTimer.singleShot(0, self._start_next_batch_job)
            return
        self._refresh_analysis_start()
        self.resume_analysis_button.setEnabled(True)
        self.stop_analysis_button.setEnabled(False)
        if self._analysis_cancel_requested:
            self.run_button.setText("从断点继续分析")
        elif self.run_button.text() == "分析进行中…":
            self.run_button.setText("再次分析")

    def _set_resume_scientific_controls_locked(self, locked: bool) -> None:
        """Freeze presentation controls while a confirmed frozen request runs."""
        self._resume_scientific_controls_locked = bool(locked)
        names = (
            "start_ns", "end_ns", "use_end", "max_analysis_frames",
            "analysis_cpu_threads", "generate_complex_only", "animation_max_frames",
            "animation_fps", "multimer_mode", "report_language",
            "rmsd_reference_mode", "residue_focus_panel",
            "analysis_checks_group", "output", "dataset_panel", "clear_files_button",
        )
        if locked and self._single_freeze_snapshot is not None and self._single_control_states is None:
            self._single_control_states = {
                name: getattr(self, name).isEnabled()
                for name in names if getattr(self, name, None) is not None
            }
        for name in names:
            control = getattr(self, name, None)
            setter = getattr(control, "setEnabled", None)
            if callable(setter):
                setter(not locked)
        if not locked and self._single_control_states is not None:
            for name, enabled in self._single_control_states.items():
                getattr(self, name).setEnabled(enabled)
            self._single_control_states = None

    def _restore_frozen_request_controls(
        self, request: Mapping[str, object], *, verified_residue=None,
    ) -> None:
        """Load effective frozen presentation values before locking widgets."""
        values = request.get("request", {})
        if not isinstance(values, Mapping):
            raise ValueError("frozen request controls are invalid")
        scalar_widgets = {
            "start_ns": "start_ns", "end_ns": "end_ns",
            "max_analysis_frames": "max_analysis_frames",
            "analysis_cpu_threads": "analysis_cpu_threads",
            "animation_max_frames": "animation_max_frames",
            "animation_fps": "animation_fps",
        }
        for key, name in scalar_widgets.items():
            control = getattr(self, name, None)
            setter = getattr(control, "setValue", None)
            if callable(setter) and values.get(key) is not None:
                setter(values[key])
                if control.value() != values[key]:
                    raise ValueError(f"frozen {key} cannot be represented by this control")
        for key, name in {
            "generate_complex_only": "generate_complex_only",
            "multimer_mode": "multimer_mode",
        }.items():
            control = getattr(self, name, None)
            setter = getattr(control, "setChecked", None)
            if callable(setter) and key in values:
                setter(bool(values[key]))
        if "end_enabled" in values:
            control = getattr(self, "use_end", None)
            setter = getattr(control, "setChecked", None)
            if callable(setter):
                setter(bool(values["end_enabled"]))
        for key, name in {
            "report_language": "report_language",
            "rmsd_reference_mode": "rmsd_reference_mode",
        }.items():
            control = getattr(self, name, None)
            value = values.get(key)
            if value is None:
                continue
            finder = getattr(control, "findData", None)
            index_setter = getattr(control, "setCurrentIndex", None)
            if callable(finder) and callable(index_setter):
                index = finder(value)
                if index < 0:
                    raise ValueError(f"frozen {key} value {value!r} is unsupported by this version")
                index_setter(index)
                if control.currentData() != value:
                    raise ValueError(f"frozen {key} value could not be restored")
            else:
                raise ValueError(f"frozen {key} control cannot restore its value")
        residue_panel = getattr(self, "residue_focus_panel", None)
        if values.get("residue_request") is not None:
            from .residue_focus import ResidueFocusDraft
            from .analysis_resume_worker import _decode_residue_request
            import math
            raw = values["residue_request"]
            if not isinstance(raw, Mapping):
                raise ValueError("frozen residue presentation state is invalid")
            restore = getattr(residue_panel, "restore_draft", None)
            if not callable(restore):
                raise ValueError("residue controls are unavailable for frozen request restoration")
            reference = raw.get("reference")
            if not isinstance(reference, Mapping) or set(reference) != {"mode", "value"}:
                raise ValueError("frozen residue reference must contain exactly mode and value; reload the original request")
            mode, value = reference["mode"], reference["value"]
            if mode not in ("first", "frame", "time_ns"):
                raise ValueError(f"frozen residue reference mode {mode!r} is unsupported")
            if mode == "first":
                if value is not None:
                    raise ValueError("frozen residue reference first requires a null value; refusing to discard the saved value")
            elif (isinstance(value, bool) or not isinstance(value, (int, float))
                  or not math.isfinite(value) or value < 0):
                raise ValueError(f"frozen residue reference {mode} requires a finite non-negative number")
            elif mode == "frame" and (value < 1 or int(value) != value):
                raise ValueError("frozen residue reference frame requires a positive integer")
            try:
                residue = verified_residue
                if residue is None:
                    snapshot = values.get("inputs_snapshot")
                    if not isinstance(snapshot, Mapping):
                        raise ValueError("frozen residue input snapshot is missing")
                    topology, trajectory = snapshot.get("topology"), snapshot.get("trajectory")
                    if not isinstance(topology, str) or not isinstance(trajectory, str):
                        raise ValueError("frozen residue request lacks topology or trajectory")
                    residue = _decode_residue_request(raw, SimpleNamespace(
                        topology=Path(topology), trajectory=Path(trajectory),
                        coordinates=Path(snapshot["coordinates"]) if snapshot.get("coordinates") else None,
                    ))
            except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    "frozen residue request cannot be rebuilt from the verified topology"
                ) from exc
            keys = raw.get("selected_keys")
            if (not isinstance(keys, (list, tuple)) or not all(isinstance(key, str) for key in keys)
                    or len(set(keys)) != len(keys)):
                raise ValueError("frozen residue selection must contain unique catalog keys")
            # Keys are local ordinals, not residue identity. Always replace the
            # page's catalog with the complete immutable catalog before selection.
            residue_panel.set_catalog(residue.catalog)
            self._residue_catalog = residue.catalog
            self._residue_catalog_fingerprint = residue.topology_fingerprint
            self._residue_catalog_topology = residue.topology
            draft = ResidueFocusDraft(
                table_checked_keys=tuple(sorted(keys)),
                manual_expression="",
                reference_mode=mode,
                reference_frame=int(value) if mode == "frame" and value is not None else 1,
                reference_time_ns=float(value) if mode == "time_ns" and value is not None else 0.0,
                analyze_interactions=bool(raw.get("analyze_interactions", False)),
            )
            missing = restore(draft)
            if missing:
                raise ValueError(f"frozen residue keys are absent from the frozen catalog: {', '.join(missing)}")
            restored = residue_panel.export_draft()
            if restored != draft:
                raise ValueError("frozen residue reference or selection cannot be represented by this panel")
            expected_entries = tuple(sorted(
                (entry for entry in residue.catalog.entries if entry.key in keys),
                key=lambda entry: entry.residue_index,
            ))
            snapshot = residue_panel.snapshot()
            if (residue_panel.catalog != residue.catalog or snapshot.entries != expected_entries
                    or snapshot.reference != residue.reference):
                raise ValueError("frozen residue catalog identity or reference was not restored exactly")

    def _write_analysis_failure_log(self, detail: str) -> Path | None:
        output_dir = getattr(self, "_output_dir", None)
        if output_dir is None:
            return None
        path = Path(output_dir) / "logs" / "analysis_failure.log"
        command_log = Path(output_dir) / "logs" / "commands.log"
        inputs = (
            self._inputs.as_dict()
            if self._inputs is not None and hasattr(self._inputs, "as_dict")
            else {}
        )
        lines = [
            "AutoGMX 独立分析失败日志",
            "=" * 72,
            f"时间：{datetime.now().astimezone().isoformat()}",
            f"输出目录：{output_dir}",
            f"已完成进度：{self._analysis_progress_percent:.1f}%",
            "所选分析：" + ", ".join(self._selected_flags()),
            f"实时界面日志：{self._analysis_session_log or '未生成'}",
            "",
            "错误与诊断：",
            detail,
            "",
            "输入文件：",
            json.dumps(inputs, ensure_ascii=False, indent=2, default=str),
        ]
        if command_log.is_file():
            lines.extend(["", "最近的命令记录：", "-" * 72])
            try:
                with command_log.open("rb") as handle:
                    size = command_log.stat().st_size
                    if size > 256 * 1024:
                        handle.seek(size - 256 * 1024)
                    lines.extend(
                        handle.read().decode("utf-8", "replace").splitlines()[-240:]
                    )
            except OSError as exc:
                lines.append(f"无法读取命令日志：{exc}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError as exc:
            self._append_analysis_log(f"无法写入分析失败日志：{exc}")
            return None
        return path

    def _open_output(self) -> None:
        target = getattr(self, "_output_dir", None)
        if target and Path(target).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_analysis_failure_log(self) -> None:
        target = getattr(self, "_analysis_failure_log", None)
        if target and Path(target).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            QMessageBox.information(
                self, "失败日志尚未生成", "当前没有可打开的分析失败日志。",
            )

    def _open_analysis_report(self) -> None:
        target = getattr(self, "_analysis_report", None)
        if target and Path(target).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        else:
            QMessageBox.information(self, "报告尚未生成", "请先完成一次分析。")

    def _update_batch_report_buttons(self) -> None:
        self._update_manual_comparison_button()
        if not hasattr(self, "open_current_dataset_report_button"):
            return
        dataset_id = self.dataset_panel.current_dataset_id()
        jobs = (
            self._batch_jobs_by_id
            if self._batch_active else self._completed_batch_jobs_by_id
        )
        reports = (
            self._dataset_reports
            if self._batch_active else self._completed_dataset_reports
        )
        job = jobs.get(dataset_id or "")
        current = self._safe_contained_regular_file(
            reports.get(dataset_id or ""),
            job.output_dir if job is not None else None,
        )
        self.open_current_dataset_report_button.setEnabled(current is not None)
        root = (
            self._batch_jobs[0].output_dir.parent
            if self._batch_active and self._batch_jobs
            else self._completed_batch_root
        )
        report = self._batch_report if self._batch_active else self._completed_batch_report
        batch = self._safe_contained_regular_file(report, root)
        self.open_batch_report_button.setEnabled(batch is not None)
        comparison_root = None
        if self._pending_comparison_request is not None:
            comparison_root = self._pending_comparison_request.output_root
        elif self._completed_comparison_root is not None:
            comparison_root = self._completed_comparison_root
        comparison = self._safe_contained_regular_file(
            self._completed_comparison_report,
            comparison_root,
        )
        self.open_comparison_report_button.setEnabled(
            self._comparison_status == "succeeded" and comparison is not None
        )

        context = self._current_big_thesis_context()
        if context is not None:
            output_dir, big_summary = context
            existing = self._current_context_big_thesis_plots(
                output_dir,
                big_summary,
            )
            status = str(big_summary.get("status") or "failed")
            if status == "complete":
                status_text = f"大论文图完成；已验证 {len(existing)} 个文件。"
            elif status == "partial":
                status_text = (
                    f"大论文图部分失败；已验证 {len(existing)} 个文件。"
                )
            else:
                status_text = "大论文图生成失败。"
            self.open_big_thesis_plots_button.setEnabled(bool(existing))
        elif job is not None and job.big_thesis_request is None:
            status_text = "未请求大论文图。"
            self.open_big_thesis_plots_button.setEnabled(False)
        else:
            status_text = "尚未生成大论文图。"
            self.open_big_thesis_plots_button.setEnabled(False)
        if hasattr(self, "big_thesis_result_status"):
            self.big_thesis_result_status.setText(status_text)

    def _open_current_dataset_report(self) -> None:
        self._update_batch_report_buttons()
        dataset_id = self.dataset_panel.current_dataset_id()
        jobs = self._batch_jobs_by_id if self._batch_active else self._completed_batch_jobs_by_id
        reports = self._dataset_reports if self._batch_active else self._completed_dataset_reports
        job = jobs.get(dataset_id or "")
        target = self._safe_contained_regular_file(
            reports.get(dataset_id or ""),
            job.output_dir if job is not None else None,
        )
        if target is None:
            self.open_current_dataset_report_button.setEnabled(False)
            QMessageBox.information(
                self, "报告不可用", "当前组合报告不存在或不可安全打开。",
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_batch_report(self) -> None:
        self._update_batch_report_buttons()
        root = self._batch_jobs[0].output_dir.parent if self._batch_active and self._batch_jobs else self._completed_batch_root
        report = self._batch_report if self._batch_active else self._completed_batch_report
        target = self._safe_contained_regular_file(report, root)
        if target is None:
            self.open_batch_report_button.setEnabled(False)
            QMessageBox.information(
                self, "报告不可用", "批量汇总报告不存在或不可安全打开。",
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _open_comparison_report(self) -> None:
        target = self._completed_comparison_report
        root = self._pending_comparison_request.output_root if self._pending_comparison_request else self._completed_comparison_root
        target = self._safe_contained_regular_file(target, root)
        if self._comparison_status != "succeeded" or target is None:
            self.open_comparison_report_button.setEnabled(False)
            QMessageBox.information(self, "报告不可用", "比较报告不存在或不可安全打开。")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def has_active_work(self, *, ignore_admission: bool = False) -> bool:
        """Protect QObject workers; an already launched external VMD is not owned."""
        environment_busy = bool(
            self._analysis_env_process is not None
            and self._analysis_env_process.state() != QProcess.NotRunning
        )
        return bool(
            environment_busy
            or self._comparison_batch_reader.busy
            or self._input_read_pending()
            or (self._analysis_log_run is not None and self._analysis_log_run.stopping_environment is not None)
            or (self._single_admission_pending and not ignore_admission)
            or self._single_freeze_task is not None
            or self._preparation_active()
            or self._completion_validation_job is not None
            or (self._analysis_log_run is not None and self._analysis_log_run.finish_requested
                and not self._analysis_log_run.cleanup_started)
            or self._thread is not None
            or self._analysis_resume_io_thread is not None
            or self._vmd_probe_thread is not None
            or self._vmd_thread is not None
            or self._residue_catalog_thread is not None
            or self._residue_dynamics_thread is not None
            or self._comparison_thread is not None
        )

    def _preparation_active(self):
        job = self._preparation_job
        return bool((job is not None and (job.active or job.has_pending_ownership))
            or any(item.active or item.has_pending_ownership for item in self._copy_preparation_jobs)
            or (self._analysis_log_run is not None and self._analysis_log_run.launch_recovery is not None))

    def _register_copy_preparation(self, job):
        self._copy_preparation_jobs.add(job)
        self.destroyed.connect(job.detach)
        job.exited.connect(self._on_copy_preparation_exited)

    @Slot(object)
    def _on_copy_preparation_exited(self, context):
        self._copy_preparation_jobs = {job for job in self._copy_preparation_jobs
            if job.context != context or job.active or job.has_pending_ownership}


def _load_wsl_settings():
    """Read WSL settings from the default config, tolerating a missing file."""
    from workflow.wsl_backend import WslSettings, wsl_settings_from_config
    try:
        config = load_yaml(default_config_path()) or {}
    except Exception:  # noqa: BLE001 - config is optional here
        config = {}
    try:
        return wsl_settings_from_config(config)
    except Exception:  # noqa: BLE001
        return WslSettings()


class WslProbeWorker(QObject):
    """Probe the WSL ligand environment off the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, settings) -> None:
        super().__init__()
        self.settings = settings

    @Slot()
    def run(self) -> None:
        try:
            from workflow.wsl_backend import probe_environment
            rows = probe_environment(self.settings)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.finished.emit(rows)


class WslInstallWorker(QObject):
    """Create/repair the WSL ligand environment with the audited installer."""

    line = Signal(str)
    finished = Signal(int)

    def __init__(self, settings) -> None:
        super().__init__()
        self.settings = settings

    @Slot()
    def run(self) -> None:
        try:
            from installer.wsl_ligand_installer import ensure_wsl_ligand_environment
            self.line.emit("使用固定 Miniforge 版本、SHA256 和可恢复状态记录安装…")
            result = ensure_wsl_ligand_environment(
                RUNTIME_PREFIX, ROOT, force=True, allow_wsl_install=False,
                preferred=self.settings.distribution,
            )
            self.line.emit(f"{result.status}：{result.detail}")
            self.line.emit(f"状态记录：{result.record_path}")
            self.finished.emit(0 if result.ok else 2)
        except Exception as exc:  # noqa: BLE001 - surfaced in the GUI log
            self.line.emit(f"配体环境安装失败：{exc}")
            self.finished.emit(2)


class EnvironmentPage(QWidget):
    """WSL environment management: component status table + one-click repair."""

    _STATUS_TEXT = {"ok": "正常", "missing": "缺失", "unknown": "未知"}

    def __init__(self) -> None:
        super().__init__()
        self._settings = _load_wsl_settings()
        self._probe_thread: QThread | None = None
        self._probe_worker: WslProbeWorker | None = None
        self._install_thread: QThread | None = None
        self._install_worker: WslInstallWorker | None = None
        self._cleanup_process: QProcess | None = None
        self._cleanup_mode = ""
        self._cleanup_output = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(10)
        outer.addWidget(PageHeader("环境管理", "检测 GROMACS、WSL2 与配体工具链，查看可用版本及修复入口。"))

        self.table = QTreeWidget()
        self.table.setColumnCount(4)
        self.table.setHeaderLabels(["组件", "状态", "后端", "版本 / 详情"])
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 80)
        self.table.setColumnWidth(2, 90)

        self.detect_button = QPushButton("检测环境")
        self.detect_button.setObjectName("Primary")
        self.detect_button.clicked.connect(self._detect)
        self.install_button = QPushButton("安装 / 修复配体环境")
        self.install_button.clicked.connect(self._install)
        self.remove_environment_button = QPushButton("选择并卸载环境…")
        self.remove_environment_button.clicked.connect(
            self._choose_environment_to_remove
        )
        terminal = QPushButton("打开 WSL 终端")
        terminal.clicked.connect(self._open_terminal)
        copy_cmd = QPushButton("复制统一修复命令")
        copy_cmd.clicked.connect(self._copy_commands)
        self.export_diagnostics_button = QPushButton("导出诊断报告")
        self.export_diagnostics_button.setEnabled(False)
        self.export_diagnostics_button.setToolTip("完成环境检测后可导出检测结果")
        self.export_diagnostics_button.clicked.connect(self._export_diagnostics)
        button_row = ActionGrid(
            self.detect_button, self.install_button, self.remove_environment_button,
            terminal, copy_cmd, self.export_diagnostics_button, columns=3,
        )
        self.remove_environment_button.setObjectName("Danger")

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setObjectName("Console")
        self.log.setPlaceholderText("点击“检测环境”查看 WSL2、发行版、Miniforge 与配体工具的状态。")
        _tune_console(self.log)
        self.log.setMinimumHeight(140)
        operations_panel = QWidget()
        operations_layout = QVBoxLayout(operations_panel)
        operations_layout.setContentsMargins(0, 0, 0, 0)
        operations_layout.addLayout(button_row)
        operations_layout.addWidget(self.progress)
        log_toggle = QToolButton()
        log_toggle.setText("展开诊断日志")
        log_toggle.setCheckable(True)
        self.log.hide()
        log_toggle.toggled.connect(self.log.setVisible)
        log_toggle.toggled.connect(lambda expanded: log_toggle.setText(
            "收起诊断日志" if expanded else "展开诊断日志"
        ))
        self.log.textChanged.connect(lambda: log_toggle.setChecked(True) if not self.log.document().isEmpty() else None)
        operations_layout.addWidget(log_toggle, alignment=Qt.AlignLeft)
        operations_layout.addWidget(self.log, 1)
        self.environment_splitter = QSplitter(Qt.Vertical)
        self.environment_splitter.setObjectName("AdjustablePanelSplitter")
        self.environment_splitter.setChildrenCollapsible(False)
        self.environment_splitter.setHandleWidth(10)
        self.environment_splitter.addWidget(self.table)
        self.environment_splitter.addWidget(operations_panel)
        self.environment_splitter.setSizes([280, 360])
        self.environment_splitter.handle(1).setToolTip(
            "上下拖动：调整环境列表区与环境操作日志区的高度"
        )
        self._ui_settings = QSettings("AutoGMX", "AutoGMX")
        saved_environment_splitter = self._ui_settings.value(
            "ui/environment_splitter_state"
        )
        if isinstance(saved_environment_splitter, QByteArray):
            self.environment_splitter.restoreState(saved_environment_splitter)
        self.environment_splitter.splitterMoved.connect(
            lambda _position, _index: self._ui_settings.setValue(
                "ui/environment_splitter_state", self.environment_splitter.saveState(),
            )
        )
        outer.addWidget(self.environment_splitter, 1)
        self._rows: list = []

    # --- detection --------------------------------------------------------
    def _detect(self) -> None:
        if (
            self._probe_thread is not None
            or self._install_thread is not None
            or self._cleanup_process is not None
        ):
            return
        self._settings = _load_wsl_settings()
        self.detect_button.setEnabled(False)
        self.install_button.setEnabled(False)
        self.remove_environment_button.setEnabled(False)
        self.export_diagnostics_button.setEnabled(False)
        self.progress.setVisible(True)
        self.log.appendPlainText("正在检测 WSL 环境…")
        thread = QThread(self)
        worker = WslProbeWorker(self._settings)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_probe_done)
        worker.failed.connect(self._on_probe_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._probe_finished)
        self._probe_thread = thread
        self._probe_worker = worker
        thread.start()

    @Slot(object)
    def _on_probe_done(self, rows) -> None:
        self._rows = rows
        self.table.clear()
        for row in rows:
            status = str(row.get("status", "unknown"))
            item = QTreeWidgetItem([
                str(row.get("component", "")),
                self._STATUS_TEXT.get(status, status),
                str(row.get("backend", "")),
                (f"{row.get('version') or ''}  {row.get('detail', '')}").strip(),
            ])
            colour = {"ok": Qt.darkGreen, "missing": Qt.red}.get(status)
            if colour is not None:
                from PySide6.QtGui import QBrush, QColor
                item.setForeground(1, QBrush(QColor(colour)))
            self.table.addTopLevelItem(item)
        from workflow.wsl_backend import environment_ready, install_guidance
        if environment_ready(rows):
            self.log.appendPlainText("配体环境就绪：可进行 GAFF2 自动参数化。")
        else:
            self.log.appendPlainText(
                "配体环境未就绪。可点击“安装 / 修复配体环境”走固定版本和 SHA256 路线，"
                "或复制下面的统一 AutoGMX 修复入口：\n"
                + install_guidance(self._settings)
            )

    @Slot(str)
    def _on_probe_failed(self, message: str) -> None:
        self._rows = []
        self.table.clear()
        self.log.appendPlainText(f"检测失败：{message}")

    def _probe_finished(self) -> None:
        self._probe_thread = None
        self._probe_worker = None
        self.progress.setVisible(False)
        self.detect_button.setEnabled(True)
        self.install_button.setEnabled(True)
        self.remove_environment_button.setEnabled(True)
        self.export_diagnostics_button.setEnabled(bool(self._rows))

    # --- install / repair -------------------------------------------------
    def _install(self) -> None:
        if (
            self._install_thread is not None
            or self._probe_thread is not None
            or self._cleanup_process is not None
        ):
            return
        confirm = QMessageBox.question(
            self, "安装 / 修复配体环境",
            "将调用 AutoGMX 统一的 WSL 配体环境安装器：固定 Miniforge 版本并校验 SHA256，"
            "再创建/验证 AmberTools、ACPYPE 与 Open Babel。操作只写入 AutoGMX 和 WSL 用户空间，"
            "需要联网且可能耗时数分钟。继续吗？",
        )
        if confirm != QMessageBox.Yes:
            return
        self.install_button.setEnabled(False)
        self.detect_button.setEnabled(False)
        self.remove_environment_button.setEnabled(False)
        self.progress.setVisible(True)
        self.log.appendPlainText("\n正在创建/修复配体环境（首次需要联网下载）…")
        thread = QThread(self)
        worker = WslInstallWorker(self._settings)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.line.connect(self.log.appendPlainText)
        worker.finished.connect(self._on_install_done)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._install_finished)
        self._install_thread = thread
        self._install_worker = worker
        thread.start()

    @Slot(int)
    def _on_install_done(self, code: int) -> None:
        if code == 0:
            self.log.appendPlainText("环境创建/修复完成，正在重新检测…")
            QTimer.singleShot(200, self._detect)
        else:
            self.log.appendPlainText(f"安装失败（退出码 {code}）。可点击“复制安装命令”手动在 WSL 中执行。")

    def _install_finished(self) -> None:
        self._install_thread = None
        self._install_worker = None
        self.progress.setVisible(False)
        self.install_button.setEnabled(True)
        self.detect_button.setEnabled(True)
        self.remove_environment_button.setEnabled(True)

    # --- selectable Conda environment removal ----------------------------
    def _choose_environment_to_remove(self) -> None:
        if self._cleanup_process is not None:
            return
        if self._probe_thread is not None or self._install_thread is not None:
            QMessageBox.information(
                self,
                "环境操作正在进行",
                "请等待当前环境检测或安装/修复完成后，再扫描并卸载环境。",
            )
            return
        self.log.appendPlainText(
            "\n正在扫描 Windows 与 WSL Conda/Miniforge 环境；扫描本身不会删除文件…"
        )
        self._start_cleanup_process("list")

    def _start_cleanup_process(
        self,
        mode: str,
        environment_id: str | None = None,
        *,
        allow_external: bool = False,
        allow_base: bool = False,
    ) -> None:
        if self._cleanup_process is not None:
            return
        arguments = [
            str(ROOT / "install.py"),
            "list-conda-environments" if mode == "list" else "remove-conda-environment",
            "--prefix", str(RUNTIME_PREFIX),
        ]
        if mode == "remove":
            arguments.extend(["--environment-id", str(environment_id), "--yes"])
            if allow_external:
                arguments.append("--allow-external")
            if allow_base:
                arguments.append("--allow-base")
        program, process_args = script_process_command(arguments)
        process = QProcess(self)
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(self._read_cleanup_output)
        process.finished.connect(self._cleanup_finished)
        process.errorOccurred.connect(self._cleanup_process_error)
        self._cleanup_process = process
        self._cleanup_mode = mode
        self._cleanup_output = ""
        self.detect_button.setEnabled(False)
        self.install_button.setEnabled(False)
        self.remove_environment_button.setEnabled(False)
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        process.start(program, process_args)

    def _read_cleanup_output(self) -> None:
        if self._cleanup_process is None:
            return
        text = bytes(self._cleanup_process.readAllStandardOutput()).decode(
            "utf-8", "replace",
        )
        if text:
            self._cleanup_output += text
            self.log.appendPlainText(text.rstrip())

    @Slot(object)
    def _cleanup_process_error(self, error) -> None:
        if error != QProcess.FailedToStart:
            return
        message = (
            self._cleanup_process.errorString()
            if self._cleanup_process is not None else str(error)
        )
        self.log.appendPlainText("环境扫描/卸载进程无法启动：" + message)

    @Slot(int)
    def _cleanup_finished(self, code: int) -> None:
        if self._cleanup_process is None:
            return
        self._read_cleanup_output()
        mode = self._cleanup_mode
        process = self._cleanup_process
        self._cleanup_process = None
        self._cleanup_mode = ""
        process.deleteLater()
        self.detect_button.setEnabled(True)
        self.install_button.setEnabled(True)
        self.remove_environment_button.setEnabled(True)
        self.progress.setVisible(False)
        if code != 0:
            QMessageBox.critical(
                self,
                "环境扫描失败" if mode == "list" else "环境卸载失败",
                f"操作未完成（退出码 {code}）。\n\n"
                f"日志：{RUNTIME_PREFIX / 'install' / 'install.log'}",
            )
            return
        if mode == "remove":
            report_path = RUNTIME_PREFIX / "logs" / "selected-environment-removal.json"
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                report = {}
            deferred = report.get("deferred_cleanup") if isinstance(report, dict) else []
            deferred = deferred if isinstance(deferred, list) else []
            if str(report.get("status") or "") == "PASS_WITH_DEFERRED_CLEANUP" or deferred:
                paths = "\n".join(
                    f"- {item.get('path')}（清理进程 PID：{item.get('cleanup_pid') or '未启动'}）"
                    for item in deferred if isinstance(item, dict)
                )
                QMessageBox.warning(
                    self,
                    "环境已隔离，残留等待清理",
                    "原环境路径已移走，不能再作为 AutoGMX 环境使用；但下列目录仍被占用，"
                    "后台正在重试磁盘清理：\n\n"
                    f"{paths or '- 详见卸载报告'}\n\n"
                    "请关闭仍在使用 Python、Conda、Micromamba 或 AutoGMX 的窗口，稍后重新扫描。\n\n"
                    f"报告：{report_path}",
                )
                self.log.appendPlainText(
                    "原环境已隔离；被占用的残留正在后台重试清理。"
                )
                QTimer.singleShot(200, self._detect)
                return
            QMessageBox.information(
                self,
                "所选环境已卸载",
                "只删除了明确选择的一个环境；其他 Conda 环境、WSL 发行版、"
                "GROMACS、模拟项目和轨迹均保留。",
            )
            self.log.appendPlainText("所选环境卸载完成；正在重新检测配体工具状态。")
            QTimer.singleShot(200, self._detect)
            return
        self._show_environment_removal_choice()

    def _show_environment_removal_choice(self) -> None:
        report = RUNTIME_PREFIX / "logs" / "conda-environment-candidates.json"
        try:
            payload = json.loads(report.read_text(encoding="utf-8"))
            candidates = [
                item for item in payload.get("environments", [])
                if isinstance(item, dict)
            ]
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self, "无法读取环境列表", str(exc))
            return
        if not candidates:
            QMessageBox.information(self, "没有环境", "没有扫描到 Conda/Miniforge 环境。")
            return
        labels = [
            (
                ("[可卸载] " if item.get("removable") else "[受保护] ")
                + f"{item.get('display_name')} · {item.get('backend')} · {item.get('path')}"
            )
            for item in candidates
        ]
        default_index = next(
            (index for index, item in enumerate(candidates) if item.get("removable")), 0,
        )
        selected_label, accepted = QInputDialog.getItem(
            self,
            "选择要卸载的环境",
            "每次只卸载一项；受保护环境只显示位置，不会删除：",
            labels,
            default_index,
            False,
        )
        if not accepted:
            return
        item = candidates[labels.index(selected_label)]
        if not bool(item.get("removable")):
            QMessageBox.information(
                self, "环境受保护",
                str(item.get("reason") or "该环境不属于 AutoGMX，不能删除。"),
            )
            return
        if QMessageBox.question(
            self,
            "确认卸载所选环境",
            "只会卸载下面这一项：\n\n"
            f"名称：{item.get('display_name')}\n"
            f"后端：{item.get('backend')}\n"
            f"位置：{item.get('path')}\n\n"
            "其他 Conda 环境、WSL 发行版、GROMACS、源码、项目和轨迹均保留。"
            "请先关闭正在使用该环境的 Python/Conda/ACPYPE 进程。\n\n确认继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        allow_external = False
        allow_base = False
        if str(item.get("ownership")) == "external":
            if QMessageBox.question(
                self,
                "再次确认外部环境",
                "该环境不是 AutoGMX 创建的。删除后其他软件、脚本或研究项目可能无法运行。\n\n"
                f"确认仍要删除：{item.get('path')}？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            allow_external = True
        if bool(item.get("base_environment")):
            if QMessageBox.question(
                self,
                "确认删除整个 Conda 基座",
                "这是 Miniconda/Miniforge/Conda 的 base 根目录。继续会删除该基座及其中"
                "所有子环境，而不只是一个环境。\n\n确认删除整个基座吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            ) != QMessageBox.Yes:
                return
            allow_base = True
        self.log.appendPlainText(
            f"正在卸载选中环境：{item.get('display_name')} → {item.get('path')}"
        )
        self._start_cleanup_process(
            "remove",
            str(item.get("environment_id")),
            allow_external=allow_external,
            allow_base=allow_base,
        )

    # --- helpers ----------------------------------------------------------
    def _open_terminal(self) -> None:
        import subprocess
        distribution = self._settings.distribution
        command = ["wsl.exe"] + (["-d", distribution] if distribution else [])
        try:
            subprocess.Popen(command)
        except OSError as exc:
            QMessageBox.warning(self, "无法打开 WSL", f"未能启动 WSL 终端：{exc}")

    def _copy_commands(self) -> None:
        from workflow.wsl_backend import install_guidance
        commands = install_guidance(self._settings)
        clipboard = QApplication.clipboard()
        prefix = "已复制到剪贴板；也可在此手动选中复制：\n" if clipboard is not None else "安装命令（请手动选中复制）：\n"
        if clipboard is not None:
            clipboard.setText(commands)
        self.log.appendPlainText(prefix + commands)

    def _export_diagnostics(self) -> None:
        from workflow.wsl_backend import environment_diagnostic_text
        if not self._rows:
            return
        text = environment_diagnostic_text(self._settings, self._rows)
        path, _ = QFileDialog.getSaveFileName(
            self, "导出诊断报告", str(Path.home() / "autogmx-wsl-diagnostics.txt"),
            "文本文件 (*.txt)",
        )
        if path:
            try:
                Path(path).write_text(text, encoding="utf-8")
            except OSError as exc:
                self.log.appendPlainText(f"导出诊断报告失败：{exc}")
            else:
                self.log.appendPlainText(f"已导出诊断报告：{path}")
            self.log.appendPlainText(f"诊断报告已保存：{path}")

    def can_close(self) -> bool:
        """Do not tear down the GUI while an environment operation is active."""
        if (
            self._cleanup_process is not None
            and self._cleanup_process.state() != QProcess.NotRunning
        ):
            QMessageBox.information(
                self,
                "环境操作正在进行",
                "请等待环境扫描、卸载和结果校验完成后再关闭 AutoGMX。",
            )
            return False
        if self._probe_thread is not None or self._install_thread is not None:
            QMessageBox.information(
                self,
                "环境操作正在进行",
                "请等待当前环境检测或安装/修复完成后再关闭 AutoGMX。",
            )
            return False
        return True


class MainWindow(QMainWindow):
    def __init__(self, open_project: bool = False, *, start_background_checks: bool = True) -> None:
        super().__init__()
        self.setWindowTitle(f"AutoGMX GROMACS MD Studio · v{__version__}")
        self.resize(1120, 900)
        self.setMinimumSize(760, 560)
        self._window_settings = QSettings("AutoGMX", "AutoGMX")
        self.scan_process: QProcess | None = None
        self.resume_process: QProcess | None = None
        self.resume_project_root: Path | None = None
        self.resume_config: dict | None = None
        self.resume_started_at = 0.0
        self.resume_progress_samples: list[tuple[float, float]] = []
        self._last_resume_eta_seconds: float | None = None
        self._resume_live_eta_tracker = LiveEtaTracker()
        self._last_resume_progress_snapshot: SimulationProgress | None = None
        self._resume_stop_requested = False
        self._resume_stop_fallback = QTimer(self)
        self._resume_stop_fallback.setSingleShot(True)
        self._resume_stop_fallback.timeout.connect(self._force_stop_resume_parent)
        self.resume_timer = QTimer(self)
        self.resume_timer.setInterval(1000)
        self.resume_timer.timeout.connect(self._update_resume_progress)
        tabs = QTabWidget()
        self.main_tabs = tabs
        home = self._home()
        tabs.addTab(scrollable(home), "工作台")
        self.project_page = ProjectPage()
        tabs.addTab(self.project_page, "MD 模拟")
        self.analysis_page = AnalysisPage(start_background_checks=start_background_checks)
        self._analysis_tab_index = tabs.addTab(self.analysis_page, "轨迹分析")
        self.environment_page = EnvironmentPage()
        tabs.addTab(self.environment_page, "环境与工具")
        self.console_page = ConsolePage(
            current_project=lambda: self.project_page.config_path,
            busy_guard=lambda: self.project_page.has_active_workflow()
                or self.analysis_page.has_active_work()
                or bool(self.resume_process and self.resume_process.state() != QProcess.NotRunning),
        )
        tabs.addTab(self.console_page, "控制台")
        self.prepared_md_page = None
        if os.name == "nt":
            from app.gui.prepared_md_page import PreparedMdPage
            self.prepared_md_page = PreparedMdPage()
            tabs.addTab(self.prepared_md_page, "继续已准备的 MD")
        self.docking_page = DockingPage()
        self._docking_tab_index = tabs.addTab(self.docking_page, "分子对接")
        self.research_page = ResearchPage(vmd_record=RUNTIME_PREFIX / "install" / "vmd.json")
        self._research_tab_index = tabs.addTab(self.research_page, "高级科研工作流")
        self._configure_workspace_shell(home, open_project=open_project)
        self.statusBar().setSizeGripEnabled(True)
        self.statusBar().setToolTip("拖动右下角可以调整整个 AutoGMX 窗口大小")
        saved_geometry = self._window_settings.value("ui/main_window_geometry")
        if isinstance(saved_geometry, QByteArray):
            self.restoreGeometry(saved_geometry)

    def _configure_workspace_shell(self, home: QWidget, *, open_project: bool) -> None:
        tabs = self.main_tabs
        tabs.tabBar().hide()
        sidebar = WorkspaceNavigation(self._activate_workspace)
        self._navigation = sidebar
        self._analysis_shortcuts = {tabs.count(): "comparison", tabs.count() + 1: "vmd"}
        self._analysis_navigation = {key: index for index, key in self._analysis_shortcuts.items()}
        sidebar.add_entry(0, "工作台")
        sidebar.add_group("建模与模拟")
        sidebar.add_entry(tabs.indexOf(self.project_page), "MD 模拟")
        sidebar.add_entry(self._docking_tab_index, "分子对接")
        sidebar.add_entry(self._research_tab_index, "高级科研工作流")
        sidebar.add_group("分析与可视化")
        sidebar.add_entry(self._analysis_tab_index, "轨迹分析")
        sidebar.add_entry(self._analysis_navigation["comparison"], "批量与比较")
        sidebar.add_entry(self._analysis_navigation["vmd"], "VMD 可视化")
        sidebar.add_group("工具与环境")
        sidebar.add_entry(tabs.indexOf(self.environment_page), "环境管理")
        sidebar.add_entry(tabs.indexOf(self.console_page), "控制台")
        if self.prepared_md_page is not None:
            sidebar.add_entry(tabs.indexOf(self.prepared_md_page), "继续已准备的 MD")

        central = QWidget()
        shell = QVBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        header = QFrame()
        header.setObjectName("WorkspaceHeader")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(16, 6, 12, 6)
        product = QLabel("AutoGMX")
        product.setObjectName("WorkspaceProduct")
        header_row.addWidget(product)
        self.workspace_breadcrumb = QLabel()
        self.workspace_breadcrumb.setObjectName("WorkspaceContext")
        header_row.addWidget(self.workspace_breadcrumb)
        header_row.addStretch(1)
        self.workspace_project = QLabel()
        self.workspace_project.setObjectName("WorkspaceContext")
        self.workspace_project.setTextFormat(Qt.PlainText)
        self.workspace_project.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.workspace_project.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        header_row.addWidget(self.workspace_project, 1)
        header_row.addSpacing(8)
        self.workspace_environment = QLabel()
        self.workspace_environment.setObjectName("WorkspaceContext")
        header_row.addWidget(self.workspace_environment)
        self.find_workspace = QToolButton()
        self.find_workspace.setText("查找功能")
        self.find_workspace.setToolTip("查找功能 (Ctrl+K)")
        self.find_shortcut = QShortcut("Ctrl+K", self)
        self.find_shortcut.activated.connect(self._open_workspace_finder)
        self.find_workspace.clicked.connect(self._open_workspace_finder)
        header_row.addWidget(self.find_workspace)
        self.workspace_task_button = QToolButton()
        self.workspace_task_button.setText("返回运行任务")
        self.workspace_task_button.setPopupMode(QToolButton.InstantPopup)
        self.workspace_task_menu = QMenu(self.workspace_task_button)
        self.workspace_task_button.setMenu(self.workspace_task_menu)
        self.workspace_task_button.hide()
        header_row.addWidget(self.workspace_task_button)
        shell.addWidget(header)
        layout = QHBoxLayout()
        layout.setSpacing(0)
        layout.addWidget(sidebar)
        layout.addWidget(tabs, 1)
        shell.addLayout(layout, 1)
        self.setCentralWidget(central)
        sidebar.set_compact(self.width() < 1040)
        tabs.currentChanged.connect(self._sync_workspace_navigation)
        self.analysis_page.analysis_workspaces.currentChanged.connect(self._sync_workspace_navigation)
        saved = self._window_settings.value("ui/v18_main_workspace", "工作台")
        for index in range(tabs.count()):
            if tabs.tabText(index) == saved:
                tabs.setCurrentIndex(index)
                break
        if open_project:
            tabs.setCurrentWidget(self.project_page)
        self._sync_workspace_navigation()

        def action(label, callback):
            button = QPushButton(label)
            button.clicked.connect(callback)
            return button

        home_layout = home.layout()
        self.docking_page.md_preparation_requested.connect(
            lambda: self._open_md_structure_route()
        )
        self.project_page.analysis_requested.connect(self._open_md_analysis_route)

        def docking_route(complete=False):
            self.docking_page.route_note.setText(
                "选择受体与配体 → 设置搜索范围 → 检查环境 → 运行对接 → 导出构象并准备 MD 复合物。"
                if complete else "选择引擎和输入 → 检查环境 → 运行并查看结果。"
            )
            tabs.setCurrentIndex(self._docking_tab_index)
            if not self.docking_page.busy():
                self.docking_page.workspaces.open_workspace("inputs")

        tiles = (
            action("蛋白–配体完整研究\n对接、结构准备和 MD", lambda: docking_route(True)),
            action("已有结构直接 MD\n从复合物或纯蛋白开始", self._open_md_structure_route),
            action("轨迹分析\n导入现有拓扑与轨迹", lambda: self._show_analysis_workspace("inputs")),
            action("独立分子对接\n选择引擎与搜索范围", docking_route),
            action("批量与比较\n核对可信结果和比较对象", lambda: self._show_analysis_workspace("comparison")),
            action("继续已有项目\n检查点与续跑", lambda: tabs.widget(0).ensureWidgetVisible(self.resume_button)),
        )
        for tile in tiles:
            tile.setObjectName("TaskTile")
        home_layout.insertLayout(2, ActionGrid(*tiles))
        self.home_task_status = QLabel()
        self.home_task_status.setObjectName("LiveSummary")
        self.home_task_status.setWordWrap(True)
        home_layout.insertWidget(3, self.home_task_status)
        tools = [action("检查环境", lambda: tabs.setCurrentWidget(self.environment_page))]
        if self.prepared_md_page is not None:
            tools.append(action("接管已准备 MD", lambda: tabs.setCurrentWidget(self.prepared_md_page)))
        home_layout.insertLayout(4, ActionGrid(*tools))

        environment_overview = QLabel()
        environment_overview.setObjectName("Hint")
        environment_overview.setWordWrap(True)
        environment_layout = self.environment_page.layout()
        environment_layout.insertWidget(1, environment_overview)
        environment_overview.setTextFormat(Qt.PlainText)
        environment_layout.insertLayout(2, ActionGrid(
            action("分析环境与诊断", lambda: self._show_analysis_workspace("environment")),
            action("VMD 检测与设置", lambda: self._show_analysis_workspace("vmd")),
            action("项目控制台", lambda: tabs.setCurrentWidget(self.console_page)),
            action("安装报告", self._open_report),
        ))
        self.workspace_status = QLabel()
        self.statusBar().addPermanentWidget(self.workspace_status)
        task_routes = {
            "MD 模拟": self._show_md_monitor,
            "轨迹分析": lambda: self._show_analysis_workspace("run"),
            "分析输入检查": lambda: self._show_analysis_workspace("inputs"),
            "比较": lambda: self._show_analysis_workspace("comparison"),
            "VMD 准备": lambda: self._show_analysis_workspace("vmd"),
            "分析环境": lambda: self._show_analysis_workspace("environment"),
            "分子对接": self._show_docking_monitor,
            "高级科研工作流": lambda: tabs.setCurrentWidget(self.research_page),
            "已准备的 MD": lambda: tabs.setCurrentWidget(self.prepared_md_page),
            "续跑项目": lambda: tabs.setCurrentIndex(0),
            "控制台": lambda: tabs.setCurrentWidget(self.console_page),
            "配体工具环境": lambda: tabs.setCurrentWidget(self.environment_page),
        }
        task_actions = {
            title: self.workspace_task_menu.addAction(title, callback)
            for title, callback in task_routes.items()
        }
        self._workspace_timer = QTimer(self)
        self._workspace_timer.setInterval(1000)

        def update_status():
            analysis = self.analysis_page
            ready = analysis._analysis_env_ready
            if ready and not analysis._current_analysis_environment():
                analysis._analysis_env_ready = ready = False
                analysis.analysis_env_status.setText("分析环境的安装记录或可执行文件已变化，请重新检测。")
                analysis._update_vmd_buttons()
            if self.project_page._md_preflight_ticket is not None:
                self.project_page._refresh_md_start()
            env = {True: "分析环境已就绪", False: "分析环境需检查", None: "分析环境待检测"}[ready]
            env_process = analysis._analysis_env_process
            resume = self.resume_process
            is_comparing = analysis._comparison_thread is not None
            is_vmd = analysis._vmd_thread is not None
            run = analysis._analysis_log_run
            is_environment = bool(env_process and env_process.state() != QProcess.NotRunning)
            if is_environment:
                env = "分析环境修复中" if analysis._analysis_env_current_repair else "分析环境检测中"
            is_analyzing = bool(
                analysis._thread is not None or analysis._single_admission_pending
                or analysis._single_freeze_task is not None or analysis._preparation_active()
                or analysis._completion_validation_job is not None
                or (run is not None and run.finish_requested and not run.cleanup_started)
                or analysis._analysis_resume_io_thread is not None
            )
            state = {
                "MD 模拟": self.project_page.has_active_workflow(),
                "轨迹分析": is_analyzing,
                "分析输入检查": analysis._input_read_pending() or analysis._residue_catalog_thread is not None,
                "比较": is_comparing,
                "VMD 准备": is_vmd,
                "分析环境": is_environment,
                "分子对接": self.docking_page.busy(),
                "高级科研工作流": self.research_page.busy(),
                "已准备的 MD": self.prepared_md_page is not None and self.prepared_md_page.busy(),
                "续跑项目": bool(resume and resume.state() != QProcess.NotRunning),
                "控制台": self.console_page.has_active_work(),
                "配体工具环境": any((
                    self.environment_page._probe_thread, self.environment_page._install_thread,
                    self.environment_page._cleanup_process,
                )),
            }
            for title, enabled in state.items():
                task_actions[title].setVisible(enabled)
            active = [title for title, enabled in state.items() if enabled]
            self.workspace_task_button.setVisible(bool(active))
            self.resume_progress.setVisible(state["续跑项目"] or self.resume_progress.value() > 0)
            project = self.project_page.project_root
            context = str(project) if project else "尚未打开 MD 项目"
            self.workspace_project.setToolTip(context)
            self.workspace_project.setText(Path(project).name if project else context)
            config = self.project_page.config_path
            self.project_page.md_config_summary.setText(
                f"项目配置 {config}" if config else "项目配置尚未保存"
            )
            running = "运行中 · " + "、".join(active) if active else "当前无运行任务"
            self.home_task_status.setText(running)
            self.workspace_environment.setText(env)
            status = {True: "ready", False: "warning", None: "unknown"}[ready]
            if self.workspace_environment.property("environmentState") != status:
                label = self.workspace_environment
                label.setProperty("environmentState", status)
                label.style().unpolish(label)
                label.style().polish(label)
            self.workspace_status.setText("任务运行中" if active else "当前空闲")
            self.workspace_status.setToolTip(running)
            rows = self.environment_page._rows
            tooling = (
                f"配体工具链：{sum(row.get('status') == 'ok' for row in rows)}/{len(rows)} 项正常"
                if rows else "配体工具链待检测"
            )
            environment_overview.setText(f"{self.runtime_status.text()}\n{env} · {tooling}\n{analysis.vmd_status.text()}")

        self._workspace_timer.timeout.connect(update_status)
        self._workspace_timer.start()
        update_status()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        super().resizeEvent(event)
        if hasattr(self, "_navigation"):
            self._navigation.set_compact(event.size().width() < 1040)

    def _open_workspace_finder(self) -> None:
        finder = WorkspaceFinder(self, self._workspace_destinations())
        finder.open()
        finder.query.setFocus()

    def _workspace_destinations(self):
        for index in range(self.main_tabs.count()):
            if self.main_tabs.isTabEnabled(index) and self.main_tabs.isTabVisible(index):
                yield self.main_tabs.tabText(index), "", lambda i=index: self._activate_workspace(i)
        page = self.project_page
        yield "MD 模拟 · 运行进度与日志", "监控 停止 ETA", self._show_md_monitor
        if page.can_edit_project():
            basic = {
                "结构": "PDB GRO 输入", "体系": "pH 盐浓度 力场 水模型 温度 压力",
                "配体": "参数化 电荷 ITP", "生产": "时长 重复数 XTC 轨迹输出间隔 采样",
            }
            for name, button in page.md_section_buttons.items():
                yield f"MD 模拟 · {name}", basic.get(name, ""), lambda b=button: self._locate_md_setting(b)
            aliases = {
                "stages": "NVT NPT 平衡 步长 能量间隔 能量最小化",
                "resources": "CPU GPU CUDA 线程 内存 测速",
                "heme": "P450 MCPB", "qm": "Gaussian 高斯", "buffer": "缓冲液",
            }
            for _, key, section in page._advanced_sections:
                yield (f"MD 模拟 · {section.text()}", aliases.get(key, ""),
                       lambda s=section: self._locate_md_setting(s, advanced=True))
        for owner, views, keywords in (
            (self.docking_page, self.docking_page.workspaces,
             {"box": "Vina box 中心 边长", "search": "Vina 精度 构象数 评分函数"}),
            (self.analysis_page, self.analysis_page.analysis_workspaces,
             {"metrics": "RMSD RMSF SASA PCA 氢键", "vmd": "VMD 动画"}),
            (self.research_page, self.research_page.workspaces,
             {"configure": "增强采样 自由能 MetaD TMD REST2 MM/PBSA MM/GBSA"}),
        ):
            group = self.main_tabs.tabText(self.main_tabs.indexOf(owner))
            for key, name in views.available_views():
                yield (f"{group} · {name}", keywords.get(key, ""),
                       lambda p=owner, tabs=views, k=key: self._locate_view(p, tabs, k))

    def _locate_view(self, owner, views, key) -> None:
        self.main_tabs.setCurrentWidget(owner)
        views.open_workspace(key)

    def _locate_md_setting(self, button, *, advanced=False) -> None:
        page = self.project_page
        if not page.can_edit_project():
            self._show_md_monitor()
            return
        self._open_md_structure_route()
        if advanced:
            page._show_md_section(button, advanced=True, expand=True)
        else:
            button.click()

    def _open_md_structure_route(self):
        self.main_tabs.setCurrentWidget(self.project_page)
        if not self.project_page.has_active_workflow():
            self.project_page.workflow_tabs.setCurrentIndex(0)
            self.project_page.input.setFocus()

    def _open_md_analysis_route(self, root):
        page = self.analysis_page
        if page.has_active_work() or page._batch_active or page._resume_preview_displaying:
            self.statusBar().showMessage("当前分析正在运行，结束后可导入 MD 项目。", 10000)
            return
        report = Path(root) / "reports" / "final_report.html"
        prompt = QMessageBox(self)
        prompt.setWindowTitle("使用完成的 MD 项目")
        prompt.setText("请确认是否扫描该项目并明确选择轨迹数据集。")
        results = prompt.addButton("打开已有报告", QMessageBox.ActionRole) if report.is_file() else None
        scan = prompt.addButton("选择生成的轨迹", QMessageBox.AcceptRole)
        prompt.addButton(QMessageBox.Cancel)
        prompt.exec()
        if results is not None and prompt.clickedButton() is results:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        elif prompt.clickedButton() is scan and not page.has_active_work() and not page._batch_active:
            self._show_analysis_workspace("inputs")
            page._paths = [Path(root)]
            page._refresh_detection(completed_md_project=Path(root))

    def _show_md_monitor(self) -> None:
        self.main_tabs.setCurrentWidget(self.project_page)
        self.project_page.workflow_tabs.setCurrentIndex(1)

    def _show_docking_monitor(self) -> None:
        self.main_tabs.setCurrentIndex(self._docking_tab_index)
        self.docking_page._show_run()

    def _show_analysis_workspace(self, key: str) -> None:
        self.analysis_page.open_workspace(key)
        self.main_tabs.setCurrentIndex(self._analysis_tab_index)

    def _activate_workspace(self, index: int) -> None:
        if index in self._analysis_shortcuts:
            self._show_analysis_workspace(self._analysis_shortcuts[index])
        elif index == self._analysis_tab_index:
            if self.analysis_page.analysis_workspaces.current_key() in self._analysis_navigation:
                self.analysis_page.open_workspace("inputs")
            self.main_tabs.setCurrentIndex(index)
        else:
            self.main_tabs.setCurrentIndex(index)
        self._sync_workspace_navigation()

    def _sync_workspace_navigation(self, _index: int = -1) -> None:
        index = self.main_tabs.currentIndex()
        selected = index
        if index == self._analysis_tab_index:
            selected = self._analysis_navigation.get(self.analysis_page.analysis_workspaces.current_key(), index)
        self._navigation.select(selected)
        if index >= 0:
            title = self.main_tabs.tabText(index)
            key = self._analysis_shortcuts.get(selected)
            if key == "comparison":
                display_title = "批量与比较"
            elif key == "vmd":
                display_title = "VMD 可视化"
            else:
                display_title = "环境管理" if self.main_tabs.currentWidget() is self.environment_page else title
            self.workspace_breadcrumb.setText(f"/  {display_title}")
            self._window_settings.setValue("ui/v18_main_workspace", title)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        research = getattr(self, "research_page", None)
        if research is not None and research.busy():
            event.ignore()
            self.main_tabs.setCurrentWidget(research)
            self.statusBar().showMessage("高级任务仍在运行，请安全停止或等待完成。")
            return
        docking = getattr(self, "docking_page", None)
        if docking is not None and docking.checking_environment():
            event.ignore()
            self.statusBar().showMessage("正在验证对接环境，请等待检测结束。")
            return
        if docking is not None and docking.busy():
            event.ignore()
            self.main_tabs.setCurrentIndex(self._docking_tab_index)
            self.statusBar().showMessage("分子对接仍在运行。请先停止任务或等待完成。")
            docking.request_stop()
            return
        if self.prepared_md_page is not None and self.prepared_md_page.checking_environment():
            event.ignore()
            self.statusBar().showMessage("正在验证已准备项目的 WSL 环境，请等待检测结束。")
            return
        if self.prepared_md_page is not None and self.prepared_md_page.busy():
            event.ignore()
            self.main_tabs.setCurrentWidget(self.prepared_md_page)
            self.statusBar().showMessage("MD 正在运行。请先点击安全暂停并等待检查点写入。")
            return
        if self.project_page.has_active_runtime_task():
            event.ignore()
            QMessageBox.information(self, "Runtime 安装仍在进行",
                                    "项目可以编辑保存；为避免破坏安装环境，请等待安装结束后关闭软件。")
            return
        comparison_startup = self.analysis_page._comparison_startup
        if (comparison_startup is not None and comparison_startup.failure is not None
                and self.analysis_page._comparison_thread is comparison_startup.thread):
            # This close is refused, not a committed page shutdown. Preserve the
            # failed-start owner and publication so actual exit can restore retry.
            self.analysis_page._cancel_comparison("窗口关闭")
            event.ignore()
            self.statusBar().showMessage("比较启动失败正在安全收尾，请等待线程退出后再关闭。")
            QMessageBox.warning(self, "比较任务仍在收尾",
                                "请等待比较线程安全退出；原报告和重试请求将保持可用。")
            return
        if (
            self.analysis_page._comparison_thread is not None
            or self.analysis_page._pending_comparison_request is not None
        ):
            self.analysis_page._closing = True
            self.analysis_page._cancel_comparison("窗口关闭", invalidate=True)
        if self.console_page.has_active_work():
            event.ignore()
            QMessageBox.warning(self, '控制台任务仍在运行',
                                '请等待查询结束；MD/分析请先在控制台安全停止，确认退出后再关闭。')
            return
        if self.project_page._restart_id and not self.project_page.has_active_workflow():
            self.project_page._cancel_md_restart()
            if self.project_page._restart_id:
                event.ignore()
                return
        resume_active = bool(
            self.resume_process is not None
            and self.resume_process.state() != QProcess.NotRunning
        )
        if self.project_page.has_active_workflow() or resume_active:
            event.ignore()
            self.statusBar().showMessage(
                "MD/分析仍在运行。请先点击“安全停止并保留断点”，等待停止完成后再关闭。"
            )
            QMessageBox.warning(
                self,
                "不能直接关闭运行中的任务",
                "当前 MD/分析进程仍在运行。为避免中断 GROMACS 并丢失最近进度，"
                "请返回项目页点击“安全停止并保留断点”，待按钮恢复后再关闭软件。",
            )
            return
        if self.analysis_page.has_active_work():
            process = self.analysis_page._analysis_env_process
            if os.name == "nt" and process is not None and process.state() == QProcess.Running:
                event.ignore()
                self._show_analysis_workspace("environment")
                self.statusBar().showMessage("分析环境任务仍在运行。任务结束后即可关闭窗口。")
                self.analysis_page._force_stop_analysis_environment()
                return
            if self.analysis_page._single_freeze_task is not None:
                self.analysis_page._stop_analysis()
            if self.analysis_page._comparison_thread is not None:
                self.analysis_page._cancel_comparison("窗口关闭", invalidate=True)
            event.ignore()
            self.statusBar().showMessage(
                "分析模块的后台目录读取、轨迹准备或数值任务仍在运行，请等待或安全停止。"
            )
            QMessageBox.warning(
                self,
                "分析模块仍在运行",
                "请等待分析模块的后台任务完成；若正在处理轨迹，请先点击安全停止。"
                "已经独立打开的 VMD 窗口不受 AutoGMX 关闭操作控制。",
            )
            return
        if not self.environment_page.can_close():
            event.ignore()
            self.statusBar().showMessage("正在卸载所选 Conda 环境，请等待完成…")
            return
        if not self.project_page.shutdown_network_lookup():
            event.ignore()
            self.statusBar().showMessage("正在安全结束 CHARMM-GUI 只读查询，请稍候…")
            QTimer.singleShot(500, self.close)
            return
        self._window_settings.setValue("ui/main_window_geometry", self.saveGeometry())
        super().closeEvent(event)

    def _home(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(8)

        title = QLabel("科研工作台")
        title.setObjectName("PageTitle")
        subtitle = QLabel("从分子结构、已有轨迹或检查点开始。")
        subtitle.setObjectName("Subtitle")
        subtitle.setWordWrap(True)
        runtime_status = self.runtime_status = QLabel(_installed_gromacs_summary())
        runtime_status.setTextFormat(Qt.PlainText)
        runtime_status.setWordWrap(True)
        runtime_status.setObjectName("Subtitle")

        install = QPushButton("打开安装向导")
        def open_installer():
            InstallWizard(self, runtime_prefix=RUNTIME_PREFIX).exec()
            runtime_status.setText(_installed_gromacs_summary())

        install.clicked.connect(open_installer)

        self.resume_button = QPushButton("继续已有项目…")
        self.resume_button.setToolTip(
            "选择已有项目的 config/project.yaml，从已完成阶段或检查点继续运行。"
        )
        self.resume_button.clicked.connect(self._resume_existing_project)
        self.restart_existing_button = QPushButton("重新设置已有项目…")
        self.restart_existing_button.clicked.connect(self._restart_existing_project)
        self.restart_existing_button.setToolTip("载入旧项目并重新设置参数；选择文件时不会启动 MD。")
        self.resume_scan_button = QPushButton("扫描项目目录…")
        self.resume_scan_button.setToolTip(
            "选择一个上级目录，列出其中所有可继续的旧版/新版 AutoGMX 项目。"
        )
        self.resume_scan_button.clicked.connect(self._scan_resumable_projects)
        self.resume_stop_button = QPushButton("安全停止")
        self.resume_stop_button.setObjectName("Danger")
        self.resume_stop_button.setEnabled(False)
        self.resume_stop_button.clicked.connect(self._stop_resumed_project)
        self.resume_report_button = QPushButton("打开该项目报告")
        self.resume_report_button.setEnabled(False)
        self.resume_report_button.clicked.connect(self._open_resumed_project_report)
        resume_row = QGridLayout()
        for index, button in enumerate((
            self.resume_button, self.restart_existing_button, self.resume_scan_button,
            self.resume_stop_button, self.resume_report_button,
        )):
            resume_row.addWidget(button, index // 2, index % 2)
        self.resume_progress = QProgressBar()
        self.resume_progress.setRange(0, 1000)
        self.resume_progress.setValue(0)
        self.resume_progress.setFormat("尚未选择已有项目 · 预计剩余：计算中")
        self.resume_status = QLabel(
            "旧项目不会被重新初始化；已完成阶段会跳过，生产期会优先读取 .cpt 检查点。"
        )
        self.resume_status.setObjectName("Subtitle")
        self.resume_status.setWordWrap(True)

        quick_scan = QPushButton("快速扫描已有 GROMACS/Conda 环境")
        quick_scan.clicked.connect(lambda: self._scan_disk(False))
        full_scan = QPushButton("全盘深度扫描…")
        full_scan.clicked.connect(lambda: self._scan_disk(True))
        scan_row = QHBoxLayout()
        scan_row.addWidget(quick_scan)
        scan_row.addWidget(full_scan)

        report = QPushButton("打开安装报告")
        report.clicked.connect(self._open_report)
        guide = QPushButton("打开详细操作手册")
        guide.clicked.connect(self._open_user_guide)
        error_log = QPushButton("打开错误日志")
        error_log.clicked.connect(self._open_error_log)
        docs_row = QHBoxLayout()
        for button in (report, guide, error_log):
            docs_row.addWidget(button)

        self.home_log = QPlainTextEdit(readOnly=True)
        self.home_log.setObjectName("Console")
        self.home_log.setPlaceholderText("扫描和安装状态会显示在这里。")
        _tune_console(self.home_log)

        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(ProjectPage._section("继续已有项目"))
        layout.addLayout(resume_row)
        layout.addWidget(self.resume_progress)
        layout.addWidget(self.resume_status)
        layout.addWidget(ProjectPage._section("环境与诊断"))
        layout.addWidget(runtime_status)
        layout.addWidget(install)
        layout.addLayout(scan_row)
        layout.addLayout(docs_row)
        log_toggle = QToolButton()
        log_toggle.setText("展开扫描与安装日志")
        log_toggle.setCheckable(True)
        self.home_log.hide()
        log_toggle.toggled.connect(self.home_log.setVisible)
        log_toggle.toggled.connect(lambda expanded: log_toggle.setText(
            "收起扫描与安装日志" if expanded else "展开扫描与安装日志"
        ))
        self.home_log.textChanged.connect(lambda: log_toggle.setChecked(True) if not self.home_log.document().isEmpty() else None)
        layout.addWidget(log_toggle, alignment=Qt.AlignLeft)
        layout.addWidget(self.home_log, 1)
        layout.addStretch(1)
        return page

    def _resume_existing_project(self) -> None:
        if self.resume_process and self.resume_process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "请等待当前续跑任务完成。")
            return
        config_name, _ = QFileDialog.getOpenFileName(
            self,
            "选择已有 AutoGMX 项目配置",
            host_dialog_start(),
            "AutoGMX 项目配置 (project.yaml project.yml);;YAML 文件 (*.yaml *.yml)",
        )
        if not config_name:
            return
        self._start_resumed_project(Path(config_name))

    def _scan_resumable_projects(self) -> None:
        if self.resume_process and self.resume_process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "请等待当前续跑任务完成。")
            return
        directory = QFileDialog.getExistingDirectory(
            self, "选择 AutoGMX 项目所在的上级目录", host_dialog_start(),
        )
        if not directory:
            return
        entries = scan_projects(Path(directory))
        if not entries:
            QMessageBox.information(
                self, "未找到项目",
                "所选目录下没有可读取的 config/project.yaml 或 project.yml。",
            )
            return
        labels = [entry.label for entry in entries]
        selected, accepted = QInputDialog.getItem(
            self, "选择要断点重续的项目",
            f"找到 {len(entries)} 个项目（按最近修改时间排序）：",
            labels, 0, False,
        )
        if accepted and selected:
            self._start_resumed_project(entries[labels.index(selected)].config_path)

    def _restart_existing_project(self) -> None:
        page = self.project_page
        if page.has_active_workflow() or page._restart_id:
            QMessageBox.information(self, "项目处理中", "请先完成当前工作流或取消重新设置。")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "选择要重新设置的项目配置", host_dialog_start(), "YAML (*.yaml *.yml)",
        )
        if not filename:
            return
        try:
            config_path = Path(filename).resolve()
            config = load_config(config_path)
            root = Path(config["project"]["output_directory"]).resolve()
            if not config_path.is_relative_to(root):
                raise ValueError("配置文件必须位于所选项目目录内")
            page.project_root, page.config_path, page.active_config = root, config_path, config
            page.linux_export_button.setEnabled(config_path.is_file())
            page.hydrate_analysis_controls(config)
            page._owned_workflow = None
            page._owned_process_error = None
            page.input.setText(str(config["project"]["input_structure"]))
            page.output.setText(str(root))
            page.restart_button.setEnabled(True)
            page.resume_current_button.setEnabled(True)
            self.main_tabs.setCurrentWidget(page)
            page._begin_md_restart()
        except Exception as exc:
            QMessageBox.critical(self, "无法重新设置项目", str(exc))

    def _start_resumed_project(self, raw_config_path: Path) -> None:
        if self.project_page.has_active_workflow() or self.project_page._restart_id:
            QMessageBox.information(self, "项目处理中", "请先结束当前任务或取消重新设置。")
            return
        if self.resume_process and self.resume_process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "任务运行中", "请等待当前续跑任务完成。")
            return
        config_path = Path(raw_config_path).expanduser().resolve()
        try:
            config = load_config(config_path)
            project_root = Path(config["project"]["output_directory"]).expanduser().resolve()
            if not project_root.is_dir():
                raise ValueError(f"项目输出目录不存在：{project_root}")
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.critical(self, "项目无法继续", f"无法读取或校验项目配置：\n{exc}")
            return

        if not self.project_page._ensure_restart_recovered(project_root):
            return
        self.resume_project_root = project_root
        self.resume_config = config
        # Keep the visible project page consistent with the project being
        # resumed so a later save cannot silently reset the RMSD policy.
        self.project_page.project_root = project_root
        self.project_page.config_path = config_path
        self.project_page.active_config = config
        self.project_page.linux_export_button.setEnabled(config_path.is_file())
        self.project_page.hydrate_analysis_controls(config)
        # Workflow stop requests are cleared atomically by the admitted child.
        self._resume_stop_requested = False
        self._resume_stop_fallback.stop()
        self.resume_started_at = time.monotonic()
        self.resume_progress_samples = []
        self._last_resume_eta_seconds = None
        self._resume_live_eta_tracker.reset()
        self._last_resume_progress_snapshot = None
        self.resume_report_button.setEnabled(False)
        self.resume_button.setEnabled(False)
        self.resume_scan_button.setEnabled(False)
        self.resume_stop_button.setEnabled(True)
        self.resume_progress.setRange(0, 0)
        self.resume_status.setText("正在检查已有文件、阶段完成记录和 GROMACS 检查点…")
        self.home_log.clear()
        self.home_log.appendPlainText(
            f"继续已有项目：{project_root}\n"
            f"配置：{config_path}\n"
            "已完成的步骤会跳过；若存在生产期 .cpt，将从检查点继续。\n"
        )

        self.project_page.monitor_external_resume(
            project_root,
            config_path,
            config,
            started_at=self.resume_started_at,
            stop_callback=self._stop_resumed_project,
            force_stop_callback=self._force_stop_resumed_project_for_restart,
        )
        self.main_tabs.setCurrentWidget(self.project_page)

        self.resume_process = QProcess(self)
        self.project_page._external_resume_process = self.resume_process
        self.resume_process.started.connect(self.project_page._capture_owned_workflow)
        self.resume_process.setWorkingDirectory(str(ROOT))
        self.resume_process.setProcessChannelMode(QProcess.MergedChannels)
        self.resume_process.readyReadStandardOutput.connect(self._read_resume_output)
        self.resume_process.finished.connect(self._resume_finished)
        self.resume_process.errorOccurred.connect(self._resume_process_error)
        self.resume_timer.start()
        program, arguments = script_process_command([
            str(ROOT / "md_workflow.py"), "resume", "--config", str(config_path),
        ])
        self.resume_process.start(program, arguments)

    def _stop_resumed_project(self) -> None:
        if (
            self.resume_project_root is None
            or not self.project_page.has_active_workflow()
        ):
            return
        if QMessageBox.question(
            self,
            "安全停止续跑任务",
            "将请求 GROMACS 保存检查点并停止；已有结果不会删除。确认吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        request_stop(
            self.resume_project_root,
            requested_mode="SAFE",
            reason="用户在 AutoGMX 图形界面点击安全停止",
        )
        self._resume_stop_requested = True
        self.resume_stop_button.setEnabled(False)
        self.resume_status.setText("正在安全停止并保存检查点…")
        self.home_log.appendPlainText("\n已发出安全停止请求；等待当前命令保存断点。")
        self._resume_stop_fallback.start(45_000)

    def _force_stop_resume_parent(self) -> None:
        self.project_page._force_stop_workflow_parent()

    def _force_stop_resumed_project_for_restart(self) -> None:
        self.project_page._force_stop_for_restart()

    def _read_resume_output(self) -> None:
        if not self.resume_process:
            return
        text = bytes(self.resume_process.readAllStandardOutput()).decode("utf-8", "replace")
        if text:
            self.home_log.appendPlainText(text.rstrip())
            if self.project_page.external_resume_active:
                self.project_page.log.appendPlainText(text.rstrip())

    def _resume_process_error(self, error) -> None:
        process = self.resume_process
        detail = process.errorString() if process is not None else str(error)
        message = f"续跑进程错误：{detail}"
        self.home_log.appendPlainText(message)
        if self.project_page.external_resume_active:
            self.project_page.log.appendPlainText(message)
        if error != QProcess.ProcessError.FailedToStart:
            return
        self.resume_timer.stop()
        self._resume_stop_fallback.stop()
        self.resume_process = None
        self.resume_button.setEnabled(True)
        self.resume_scan_button.setEnabled(True)
        self.resume_stop_button.setEnabled(False)
        self.project_page.finish_external_resume(2, cancelled=False)
        self.resume_progress.setRange(0, 1000)
        self.resume_progress.setFormat("启动失败")
        self.resume_status.setText("无法启动续跑进程；项目文件和检查点没有被修改。")
        QMessageBox.critical(
            self,
            "续跑进程无法启动",
            f"无法启动 AutoGMX 续跑进程：\n{detail}\n\n项目文件和检查点保持不变。",
        )

    def _update_resume_progress(self) -> None:
        if not self.resume_project_root or not self.resume_config:
            return
        if self._render_resume_runtime_state():
            return
        try:
            current = collect_simulation_progress(
                self.resume_project_root, self.resume_config,
            )
            snapshot, _ = reconcile_simulation_progress(
                self._last_resume_progress_snapshot, current,
            )
            self._last_resume_progress_snapshot = snapshot
        except OSError as exc:
            self.resume_progress.setFormat("进度读取失败，等待重试")
            self.resume_status.setText(
                f"续跑进度读取失败，ETA 暂停校准；将在下次刷新时重试：{exc}"
            )
            return
        except (ValueError, KeyError) as exc:
            self.resume_status.setText(f"正在继续任务；暂时无法读取进度：{exc}")
            return
        now = time.monotonic()
        if snapshot.phase == "preparing":
            self.resume_progress.setRange(0, 0)
            activity = collect_preparation_activity(self.resume_project_root)
            label = activity.label if activity else "体系准备与拓扑检查"
            self.resume_status.setText(
                f"{label}；已用时 {format_wall_time(now - self.resume_started_at)}。"
            )
            return

        self.resume_progress.setRange(0, 1000)
        self.resume_progress.setValue(max(0, min(1000, round(snapshot.percent * 10))))
        if snapshot.phase == "analysis":
            self._last_resume_eta_seconds = None
            self.resume_progress.setFormat("100.0% · MD 已完成，正在分析")
            self.resume_status.setText(
                "动力学阶段已完成，正在执行轨迹分析并生成图文报告。"
            )
            return
        eta_state = self._resume_live_eta_tracker.update(snapshot, now=now)
        eta = eta_state.remaining_seconds
        if eta_state.phase == "calibrating":
            eta_text = "正在校准"
        elif eta_state.phase == "stale":
            eta_text = "进度暂不可读，正在重新校准"
        else:
            eta_text = format_wall_time(eta)
        progress_diagnostic = format_live_progress_diagnostic(snapshot, eta_state)
        self.resume_progress.setFormat(
            f"{snapshot.percent:.1f}% · 预计剩余 {eta_text}"
        )
        gpu = (
            "GPU 加速已由 mdrun 日志确认"
            if snapshot.gpu_confirmed is True else
            "mdrun 日志显示 GPU 未启用" if snapshot.gpu_confirmed is False else
            "已完成，末次生产日志未确认 GPU 加速" if snapshot.gpu_requested and snapshot.simulation_complete else
            "已请求 GPU，等待 mdrun 日志确认"
            if snapshot.gpu_requested else "CPU 运行"
        )
        if snapshot.gpu_summary:
            gpu += f"（{snapshot.gpu_summary}）"
        self.resume_status.setText(
            f"{snapshot.stage_label}：{snapshot.stage_step:,}/{snapshot.stage_total_steps:,} 步；"
            f"累计模拟 {format_physical_time(snapshot.aggregate_completed_ps)} / "
            f"{format_physical_time(snapshot.aggregate_total_ps)}；"
            f"预计剩余 {eta_text}；{gpu}。"
            + (f" {progress_diagnostic}" if progress_diagnostic else "")
        )

    def _render_resume_runtime_state(self) -> bool:
        """Render the runner's durable aggregate before legacy progress data.

        A stop request file, a parent exit code, or a stale progress snapshot
        is not evidence of a safe stop.  Only the runner-published aggregate
        ``STOPPED_SAFE`` enables the resumable outcome.
        """
        if not self.resume_project_root:
            return False
        try:
            payload = read_runtime_state(self.resume_project_root)
        except OSError as exc:
            self.resume_status.setText(f"安全停止状态暂不可读，正在重试：{exc}")
            return True
        if not isinstance(payload, Mapping):
            return False
        state = payload.get("workflow_state", payload.get("state"))
        if not state:
            return False
        state = str(state)
        if state == "STOPPED_SAFE":
            self.resume_progress.setRange(0, 1000)
            self.resume_progress.setFormat("已停止 · 可继续")
            self.resume_status.setText(
                "任务已安全停止，检查点与已有输出已保留。再次点击“继续已有项目”即可续算。"
            )
            return True
        if state in {"SIGNAL_FAILED", "SAFE_STOP_TIMEOUT"}:
            self.resume_progress.setRange(0, 1000)
            self.resume_progress.setFormat(f"安全停止未完成（{state}）")
            self.resume_status.setText(
                f"安全停止未完成（{state}）。可继续等待、重试安全停止，或在项目页确认强制结束当前项目进程树。"
            )
            return True
        if state == "SIGNAL_SENT":
            self.resume_status.setText("已发送安全停止信号，正在等待检查点和项目进程退出。")
            return True
        return False

    def _resume_finished(self, code: int, _status=None) -> None:
        restart_pending = self.project_page._restart_pending_after_stop
        if not restart_pending and self.project_page._defer_workflow_finish(
            lambda: self._resume_finished(code, _status)
        ):
            self.resume_status.setText('父进程已退出，仍在等待项目子进程；尚未标记为已停止。')
            self.resume_button.setEnabled(False)
            self.resume_scan_button.setEnabled(False)
            self.resume_stop_button.setEnabled(True)
            return
        self._read_resume_output()
        self.resume_timer.stop()
        safe_stop_confirmed = self.project_page._safe_stop_runtime_state() == "STOPPED_SAFE"
        self._resume_stop_fallback.stop()
        self.resume_process = None
        self.project_page.finish_external_resume(code, cancelled=safe_stop_confirmed)
        self.resume_button.setEnabled(True)
        self.resume_scan_button.setEnabled(True)
        self.resume_stop_button.setEnabled(False)
        project_root = self.resume_project_root
        if restart_pending:
            self.resume_status.setText("当前工作流已退出，正在确认子进程并准备重新设置。")
            return
        if safe_stop_confirmed:
            self.resume_progress.setRange(0, 1000)
            self.resume_progress.setFormat("已停止 · 可继续")
            self.resume_status.setText(
                "任务已安全停止，检查点与已有输出已保留。再次点击“继续已有项目”即可续算。"
            )
            self.home_log.appendPlainText("\n任务已暂停；本次不会生成错误报告。")
            return
        if code == 0:
            self.resume_progress.setRange(0, 1000)
            self.resume_progress.setValue(1000)
            self.resume_progress.setFormat("100%")
            self.resume_status.setText("已有项目已继续完成，分析结果和图文报告已生成。")
            self.resume_report_button.setEnabled(True)
            report = project_root / "reports" / "final_report.html" if project_root else None
            if report and report.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
            return

        self.resume_progress.setRange(0, 1000)
        self.resume_progress.setFormat(f"失败（退出码 {code}）")
        self.resume_status.setText(
            "续跑未完成。AutoGMX 已保留原始轨迹和检查点，并将自动打开错误报告。"
        )
        report = project_root / "reports" / "error_report.md" if project_root else None
        if report and report.is_file():
            self.home_log.appendPlainText(f"\n错误报告：{report}")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.critical(
                self, "续跑失败",
                f"工作流退出码 {code}。未找到错误报告，请查看首页日志。",
            )

    def _open_resumed_project_report(self) -> None:
        if not self.resume_project_root:
            return
        candidates = (
            self.resume_project_root / "reports" / "final_report.html",
            self.resume_project_root / "analysis" / "report" / "MD_analysis_report.html",
            self.resume_project_root / "reports" / "error_report.md",
        )
        report = next((path for path in candidates if path.is_file()), None)
        if report:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))
        else:
            QMessageBox.information(self, "报告尚未生成", "当前项目中还没有可打开的报告。")

    def _scan_disk(self, full: bool) -> None:
        if self.scan_process and self.scan_process.state() != QProcess.NotRunning:
            QMessageBox.information(self, "扫描进行中", "请等待当前扫描完成。")
            return
        if full and QMessageBox.question(
            self, "确认全盘扫描",
            "全盘扫描可能需要约两分钟。程序不会修改文件，并会按时间和目录数量自动停止。继续吗？",
        ) != QMessageBox.Yes:
            return
        self.home_log.clear()
        self.home_log.appendPlainText("正在扫描…")
        arguments = [str(ROOT / "install.py"), "scan"] + (
            ["--full"] if full else ["--timeout", "15", "--max-directories", "6000", "--max-depth", "5"]
        )
        self.scan_process = QProcess(self)
        self.scan_process.setWorkingDirectory(str(ROOT))
        self.scan_process.setProcessChannelMode(QProcess.MergedChannels)
        self.scan_process.readyReadStandardOutput.connect(
            lambda: self.home_log.appendPlainText(
                bytes(self.scan_process.readAllStandardOutput()).decode("utf-8", "replace")
            )
        )
        self.scan_process.finished.connect(
            lambda code: self.home_log.appendPlainText(
                "\n扫描完成。" if code == 0 else f"\n扫描失败，退出码 {code}。"
            )
        )
        program, process_args = script_process_command(arguments)
        self.scan_process.start(program, process_args)

    def _open_report(self) -> None:
        path = RUNTIME_PREFIX / "install" / "installation-report.html"
        if path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.information(self, "尚无报告", "请先完成安装或运行 install.py verify。")

    def _open_user_guide(self) -> None:
        path = ROOT / "USER_GUIDE.md"
        if path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        else:
            QMessageBox.warning(self, "手册缺失", f"未找到详细操作手册：{path}")

    def _open_error_log(self) -> None:
        base = Path(os.environ.get("AUTOGMX_RUNTIME_PREFIX", str(RUNTIME_PREFIX))).expanduser()
        log = base / "logs" / "autogmx.log"
        if log.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(log)))
        else:
            QMessageBox.information(self, "错误日志", f"暂无错误日志（尚未记录错误）：\n{log}")
