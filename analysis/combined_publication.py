"""Publish combined-analysis summaries and reports against one frozen baseline."""

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from version import __version__
from workflow.errors import WorkflowCancelled

from .artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, PUBLICATION_CONTROL_PATHS,
    FINAL_REPORT_CONTROL_PATHS, _root, _safe_path,
    atomic_write_json, publish_manifest_revision,
)
from .legacy_result_adapter import _has_trust_files, _json, _verified_publication_content
from .metadata_references import compact_repeated_metadata
from .provenance import RunProvenance, digest_json
from .publication_transaction import (
    DEFAULT_CONTROL_PATHS, MARKER_PATH, OWNER_PATH,
    PublicationTransaction, _assert_active, publication_gate_after,
    publication_gate_before, verify_publication_candidate,
)
from .result_model import AnalysisStatus
from .result_registry import FrozenAnalysisResultRegistry
from .runtime_metadata import normalize_runtime_metadata
from .scientific_report import generate_scientific_report


@dataclass(frozen=True)
class CombinedPublicationBaseline:
    """Verified publication identity captured before combined postprocessing."""

    root: Path
    manifest: ArtifactManifest
    snapshot: FrozenAnalysisResultRegistry
    provenance: RunProvenance
    generation: str | None


def capture_combined_publication(root) -> CombinedPublicationBaseline:
    """Capture signed content under an unchanged committed reader generation."""
    root = _root(root)
    gate = publication_gate_before(root)
    manifest, snapshot = _verified_publication_content(root)
    provenance = RunProvenance.from_dict(
        _json(_safe_path(root, manifest.run_manifest_relative_path))
    )
    publication_gate_after(root, gate, manifest)
    return CombinedPublicationBaseline(
        root, manifest, snapshot, provenance,
        None if gate is None else gate["generation"],
    )


def preflight_optional_publication(root, *, has_standard, optional_output_roots):
    """Reject optional writers that could overwrite a trusted publication."""
    root = _root(root)
    if has_standard:
        baseline = capture_combined_publication(root)
    else:
        gate = publication_gate_before(root)
        if _has_trust_files(root) or gate is not None:
            raise ValueError("可选阶段不能覆盖可信或残缺的分析目录；请使用独立输出目录或运行标准分析。")
        publication_gate_after(root, gate)
        baseline = None

    protected = set(DEFAULT_CONTROL_PATHS)
    protected.update(PUBLICATION_CONTROL_PATHS.values())
    protected.update(FINAL_REPORT_CONTROL_PATHS.values())
    protected.update((MARKER_PATH, OWNER_PATH))
    if baseline is not None:
        protected.update(record.relative_path for record in baseline.manifest.artifacts)
        protected.update((baseline.manifest.run_manifest_relative_path,
                          baseline.manifest.results_relative_path))
        for name in ("input_structure", "tpr", "source_trajectory",
                     "analysis_trajectory", "energy", "user_index"):
            source = getattr(baseline.provenance, name)
            if source is not None and source.path_scope == "root" and source.relative_path:
                protected.add(source.relative_path)
    paths = tuple(_safe_path(root, raw) for raw in protected)
    for raw in optional_output_roots:
        target = _safe_path(root, raw)
        for recorded in paths:
            if recorded == target or target in recorded.parents or recorded in target.parents:
                raise ValueError("可选阶段输出与已登记产物重叠，已停止覆盖。")
    return baseline


def _numerical_records_of(manifest):
    return tuple(record for record in manifest.artifacts
                 if record.analysis_id != "publication_control")


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("Combined analysis publication cancelled")


def _summary_items(summary, key):
    """Read one list-like field without accidentally iterating strings."""
    value = summary.get(key, [])
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"分析摘要字段 {key} 必须是列表或 null，实际为 {type(value).__name__}。"
        )
    return list(value)


def rebuild_combined_report(
    root, summary: Mapping[str, Any], language: str, *,
    result_snapshot: FrozenAnalysisResultRegistry | None = None,
) -> dict[str, Any]:
    """Rebuild report metadata while preserving the existing summary contract."""
    if not isinstance(summary, Mapping):
        raise ValueError("最终分析摘要必须是对象。")
    safe = deepcopy(dict(summary))
    inputs = safe.get("inputs", {})
    if not isinstance(inputs, Mapping):
        raise ValueError("最终分析摘要的 inputs 必须是对象。")
    selected = _summary_items(safe, "selected_analyses")
    raw_records = _summary_items(safe, "figure_records")
    records: list[dict[str, Any]] = []
    for record in raw_records:
        if not isinstance(record, Mapping):
            raise ValueError("最终分析摘要的图表记录必须是对象。")
        records.append(dict(record))
    basins = safe.get("free_energy_basins")
    if basins is not None and not isinstance(basins, Mapping):
        raise ValueError("最终分析摘要的自由能盆地必须是对象或 null。")
    nested_big = safe.get("big_thesis_plots")
    if nested_big is not None and not isinstance(nested_big, Mapping):
        raise ValueError("大论文图摘要必须是对象或 null。")
    report = generate_scientific_report(
        root, dict(inputs), tuple(str(value) for value in selected), safe, records,
        basins=dict(basins) if isinstance(basins, Mapping) else None,
        language=str(language),
        big_thesis=dict(nested_big) if isinstance(nested_big, Mapping) else None,
        result_snapshot=result_snapshot,
    )
    safe["figure_records"] = records
    safe["report"] = normalize_runtime_metadata(report)
    report_big = report.get("big_thesis_plots") if isinstance(report, Mapping) else None
    if isinstance(report_big, Mapping):
        try:
            safe["big_thesis_report_plot_count"] = max(0, int(report_big.get("plot_count") or 0))
        except (TypeError, ValueError, OverflowError):
            safe["big_thesis_report_plot_count"] = 0
    return safe


def publish_combined_analysis(
    root, summary: Mapping[str, Any], *, baseline: CombinedPublicationBaseline,
    language: str = "zh", rebuild_report: bool = False,
    cancelled: Callable[[], object] | None = None,
) -> dict[str, Any]:
    """Revise requested publication controls while retaining numerical results."""
    _check_cancelled(cancelled)
    root = _root(root)
    if root != baseline.root:
        raise ValueError("Combined publication root differs from baseline")
    safe = deepcopy(dict(summary))
    snapshot = baseline.snapshot
    safe["trust_snapshot"] = {key: getattr(snapshot, key) for key in
                              ("run_id", "execution_id", "result_set_digest")}
    safe["result_set_digest"] = snapshot.result_set_digest
    safe["output_root"] = str(root)
    safe["summary_json"] = str(root / "analysis_summary.json")
    safe["trust_manifest"] = str(root / "manifest/artifact_manifest.json")
    safe["trust_snapshot_path"] = str(root / "results/analysis_results.json")
    safe = normalize_runtime_metadata(safe, copy=False)

    with PublicationTransaction(root, baseline.provenance) as transaction:
        _assert_active(root, transaction)
        current, frozen = _verified_publication_content(root)
        previous = transaction._previous_marker
        generation = None if previous is None else previous["generation"]
        if (current != baseline.manifest or frozen != snapshot
                or generation != baseline.generation):
            raise ValueError("Combined publication baseline is stale")
        if rebuild_report:
            safe = rebuild_combined_report(root, safe, language, result_snapshot=snapshot)
        safe = compact_repeated_metadata(normalize_runtime_metadata(safe, copy=False))
        atomic_write_json(root / "analysis_summary.json", safe)
        writer = ArtifactManifestWriter(root, baseline.provenance)
        changed_ids = {"summary:analysis_summary.json"}
        if rebuild_report:
            changed_ids.update(oid for oid in PUBLICATION_CONTROL_PATHS if oid.startswith("report:"))
        records = [record for record in baseline.manifest.artifacts
                   if not (record.analysis_id == "publication_control" and record.object_id in changed_ids)]
        for oid in sorted(changed_ids):
            writer.register_file(
                root / PUBLICATION_CONTROL_PATHS[oid],
                analysis_id="publication_control", object_id=oid,
                status=AnalysisStatus.NOT_APPLICABLE, method="combined analysis publication",
                method_version=__version__,
                analysis_definition_digest=digest_json({"publication_control": "combined-summary-v1"}),
                source_hashes={"result_set_digest": snapshot.result_set_digest},
            )
        records.extend(writer._records.values())
        publish_manifest_revision(
            root, baseline.provenance, records, results=snapshot.results,
            publication_state=baseline.manifest.publication_state, transaction=transaction,
        )
        _safe_path(root, ".analysis_cache/analysis_manifest.json").unlink(missing_ok=True)
        candidate, frozen = verify_publication_candidate(root, transaction)
        if (frozen != snapshot
                or _numerical_records_of(candidate) != _numerical_records_of(baseline.manifest)):
            raise ValueError("Combined publication changed frozen numerical results")
        _check_cancelled(cancelled)
        transaction.commit()
    return safe
