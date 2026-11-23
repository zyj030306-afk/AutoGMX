"""Coalesced read-only discovery and topology metadata jobs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot

from analysis.input_datasets import AnalysisDatasetDiscovery, discover_analysis_datasets
from analysis.multimer import multimer_from_universe
from analysis.vmd_integration import ProteinChainDetection, protein_chains_from_universe


class _ReadSignals(QObject):
    finished = Signal(int, object, str)


class _ReadJob(QRunnable):
    def __init__(self, generation, read, args, signals):
        super().__init__()
        self.generation = generation
        self.read = read
        self.args = args
        self.signals = signals

    def run(self):
        try:
            result = self.read(*self.args)
        except Exception as exc:
            self.signals.finished.emit(self.generation, None, str(exc) or type(exc).__name__)
        else:
            self.signals.finished.emit(self.generation, result, "")


class LatestAnalysisInputRead(QObject):
    """Run one read at a time. Keep only the newest unstarted request."""

    completed = Signal(object, str)

    def __init__(self, parent):
        super().__init__(parent)
        self._generation = 0
        self._running = None
        self._pending = None

    @property
    def busy(self):
        return self._pending is not None or (
            self._running is not None and self._running[0] == self._generation
        )

    def submit(self, read, *args):
        self._generation += 1
        self._pending = (self._generation, read, args)
        self._start_pending()

    def invalidate(self):
        self._generation += 1
        self._pending = None

    def _start_pending(self):
        if self._running is not None or self._pending is None:
            return
        generation, read, args = self._pending
        self._pending = None
        signals = _ReadSignals()
        signals.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)
        self._running = (generation, signals)
        try:
            QThreadPool.globalInstance().start(_ReadJob(generation, read, args, signals))
        except Exception as exc:
            self._on_finished(generation, None, str(exc) or type(exc).__name__)

    @Slot(int, object, str)
    def _on_finished(self, generation, result, error):
        if self._running is None or self._running[0] != generation:
            return
        self._running = None
        if generation == self._generation:
            self.completed.emit(result, error)
        self._start_pending()


def dataset_input_fingerprints(dataset):
    result = {}
    for name in ("topology", "trajectory", "coordinates", "energy", "index"):
        value = getattr(dataset.inputs, name, None)
        if value is None:
            continue
        path = Path(value).expanduser().resolve()
        try:
            info = path.stat()
        except OSError:
            continue
        result[str(path)] = (int(info.st_size), int(info.st_mtime_ns))
    return result


@dataclass(frozen=True)
class DatasetDiscoveryRead:
    discovery: AnalysisDatasetDiscovery
    fingerprints: dict[str, dict[str, tuple[int, int]]]
    text: str


def read_dataset_discovery(paths):
    discovery = discover_analysis_datasets(paths, max_depth=4)
    fingerprints = {item.dataset_id: dataset_input_fingerprints(item) for item in discovery.datasets}
    summary = discovery.scan_summary
    lines = [
        "用户选择范围：" + (", ".join(discovery.selected_roots) or "尚未选择"),
        f"目录扫描：{summary.get('scanned_directories', 0)} 个目录；"
        f"最大深度 {summary.get('max_depth', 0)}；跳过链接 {summary.get('skipped_symlinks', 0)} 个",
        f"发现 {discovery.ready_count} 套完整可分析组合，{discovery.blocked_count} 套不完整或有歧义组合",
    ]
    if discovery.datasets:
        lines.append("组合列表（点击表格行只切换当前编辑组合）：")
    warnings = {}
    for dataset in discovery.datasets:
        status = "可分析" if dataset.selectable else "不可选择"
        lines.append(f"  · [{status}] {dataset.label}")
        for label, path in (
            ("TPR", dataset.inputs.topology), ("轨迹", dataset.inputs.trajectory),
            ("坐标", dataset.inputs.coordinates), ("EDR", dataset.inputs.energy),
            ("NDX", dataset.inputs.index),
        ):
            if path is not None:
                display = path.relative_to(dataset.source_root) if path.is_relative_to(dataset.source_root) else path
                lines.append(f"      {label}: {display.as_posix()}")
        lines.extend(f"      原因: {reason}" for reason in dataset.reasons)
        warnings.update(dict.fromkeys(dataset.inputs.warnings))
    if warnings:
        lines.append("提示：")
        lines.extend(f"  · {item}" for item in warnings)
    return DatasetDiscoveryRead(discovery, fingerprints, "\n".join(lines))


def topology_version(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclass(frozen=True)
class TopologyCatalogIdentity:
    fingerprint: tuple[str, int, str]
    version: tuple[int, int, int, int, int]


@dataclass(frozen=True)
class TopologyDiscoveryRead:
    topology: Path
    version: tuple[int, int, int, int, int]
    chains: ProteinChainDetection
    aggregate_fingerprint: str | None
    catalog_fingerprint: tuple[str, int, str] | None


def read_topology_discovery(topology, ligand_resnames, catalog_fingerprint_reader=None):
    topology = topology.expanduser().resolve()
    version = topology_version(topology)
    aggregate = None
    try:
        import MDAnalysis as mda

        universe = mda.Universe(str(topology), topology_format="TPR")
    except Exception as exc:
        chains = ProteinChainDetection(None, "unavailable", str(exc))
    else:
        chains = protein_chains_from_universe(universe)
        contract = multimer_from_universe(universe, ligand_resnames)
        if contract.source != "unavailable":
            aggregate = contract.aggregate_fingerprint
    fingerprint = catalog_fingerprint_reader(topology) if catalog_fingerprint_reader else None
    if version != topology_version(topology):
        raise OSError("TPR 在读取期间发生变化，请重新选择或刷新输入。")
    return TopologyDiscoveryRead(topology, version, chains, aggregate, fingerprint)
