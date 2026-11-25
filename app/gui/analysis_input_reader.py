"""Coalesced read-only discovery and topology metadata jobs."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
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


def read_completed_md_discovery(root: Path):
    """Discover only pairs tied to passed production stages and checkpoints."""
    from workflow.checkpoint import file_fingerprints, output_fingerprints
    from workflow.state_machine.store import WorkflowStore

    root = root.resolve(strict=True)
    store = WorkflowStore(root)
    state = store.read_state()
    pairs = set()
    for node in store.read_definition().nodes:
        if node.kind != "production_md" or state["nodes"][node.id]["status"] != "passed":
            continue
        replica = int(node.params.get("replica", 0))
        marker = root / ".checkpoints" / f"md_r{replica:03d}.json"
        if not marker.is_file():
            continue
        data = json.loads(marker.read_text(encoding="utf-8"))
        if data.get("step") != marker.stem or data.get("metadata", {}).get("replica") != replica:
            continue
        tprs = [item for item in data.get("inputs", ()) if Path(item["path"]).suffix.lower() == ".tpr"]
        trajectories = [item for item in data.get("output_fingerprints", ())
                        if Path(item["path"]).suffix.lower() in {".xtc", ".trr", ".tng"}]
        if len(tprs) != 1 or len(trajectories) != 1:
            continue
        topology = Path(tprs[0]["path"]).resolve()
        trajectory = Path(trajectories[0]["path"]).resolve()
        if not (topology.parent == trajectory.parent and topology.is_relative_to(root)
                and trajectory.is_relative_to(root) and file_fingerprints([topology]) == tprs
                and output_fingerprints([trajectory]) == trajectories):
            continue
        pairs.add((topology, trajectory))
    if not pairs:
        raise ValueError("没有与有效生产阶段和完成记录匹配的 TPR / 轨迹。")
    folders = tuple(sorted({trajectory.parent for _, trajectory in pairs}))
    return read_dataset_discovery(folders, pairs)


def read_dataset_discovery(paths, expected_pairs=None):
    discovery = discover_analysis_datasets(paths, max_depth=4)
    if expected_pairs is not None:
        datasets = tuple(item for item in discovery.datasets if item.selectable
                         and (item.inputs.topology, item.inputs.trajectory) in expected_pairs)
        if not datasets:
            raise ValueError("已验证的生产文件未形成可明确选择的 TPR / 轨迹组合。")
        discovery = replace(discovery, datasets=datasets)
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
