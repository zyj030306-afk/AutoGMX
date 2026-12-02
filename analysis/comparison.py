"""Qt-free comparison models and safe metric source discovery."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import random
import re
import stat
import statistics
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from typing import Any, Callable

from analysis.batch_analysis import BatchItemStatus
from analysis.plotting import read_xvg_text, split_nonmonotonic_x
from analysis.artifact_manifest import ArtifactManifest, _safe_path
from analysis.legacy_result_adapter import load_snapshot_or_legacy, _verified_publication
from analysis.metadata_references import (
    MetadataReferenceError, resolve_metadata_references, resolve_result_details,
)
from analysis.provenance import digest_json
from analysis.publication_transaction import publication_gate_after, publication_gate_before
from analysis.result_model import AnalysisStatus
from analysis.result_registry import FrozenAnalysisResultRegistry, load_frozen_registry
from analysis.scientific_identity import (
    SASA_COMPONENT_IMAGE_REFERENCE,
    SASA_IMAGE_POLICY_ID,
    canonical_hbond_backend_family,
)
from workflow.state_machine.store import _file_lock


_LEGACY_COMPARISON_WARNING = (
    "Re-run this dataset with AutoGMX v0.6.14 or later before trusted comparison."
)
_CANONICAL_COMPARISON_METRICS = {
    "hbond_count": ("hbond", "count"),
    "hbond_distance": ("hbond", "distance_distribution"),
    "hbond_angle": ("hbond", "angle_distribution"),
    "contacts_minimum_distance": ("contacts", "minimum_distance"),
    "contacts_contact_count": ("contacts", "contact_count"),
    "distance_com": ("distance", None),
    "ligand_rmsd": ("rmsd", None),
}
_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
COMPARISON_REPORT_PATH = "report/comparison_report.html"
COMPARISON_COMPLETION_PATH = "comparison_completion.json"
_COMPARISON_OUTPUTS = (
    "comparison_request.json", "comparison_summary.json", "comparison_summary.csv",
    "plot_manifest.json", COMPARISON_REPORT_PATH,
)
_VerifiedPublication = tuple[ArtifactManifest, FrozenAnalysisResultRegistry]


def _validated_system_colors(rows: object, dataset_ids: Sequence[str]) -> dict[str, str]:
    """Validate presentation-only colors without mutating their frozen request."""
    if not isinstance(rows, (tuple, list)):
        raise ValueError("system color rows must be a sequence of dataset/color pairs")
    colors: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) != 2:
            raise ValueError("system color rows must contain dataset/color pairs")
        dataset_id, color = row
        if not isinstance(dataset_id, str) or dataset_id not in dataset_ids:
            raise ValueError("system color dataset must belong to the comparison request")
        if dataset_id in colors:
            raise ValueError("duplicate dataset color row")
        if not isinstance(color, str) or _HEX_COLOR.fullmatch(color) is None:
            raise ValueError("system color must be exactly #RRGGBB")
        colors[dataset_id] = color.upper()
    return colors


@dataclass(frozen=True)
class ComparisonRequest:
    reference_dataset_id: str
    comparator_dataset_ids: tuple[str, ...]
    metrics: tuple[str, ...]
    output_root: Path
    bootstrap_seed: int = 20260909
    bootstrap_replicates: int = 2000
    block_length: int | None = None
    system_colors: tuple[tuple[str, str], ...] = ()

    def color_for(self, dataset_id: str) -> str | None:
        return dict(self.system_colors).get(dataset_id)

    def validate(self) -> None:
        _validated_system_colors(
            self.system_colors, (self.reference_dataset_id, *self.comparator_dataset_ids),
        )
        if not isinstance(self.reference_dataset_id, str) or not self.reference_dataset_id.strip():
            raise ValueError("reference dataset ID is required")
        if not isinstance(self.bootstrap_seed, int) or isinstance(self.bootstrap_seed, bool):
            raise ValueError("bootstrap seed must be an integer")
        if not isinstance(self.bootstrap_replicates, int) or isinstance(self.bootstrap_replicates, bool):
            raise ValueError("bootstrap replicates must be an integer")
        if self.block_length is not None and (
            not isinstance(self.block_length, int) or isinstance(self.block_length, bool)
        ):
            raise ValueError("block length must be an integer when provided")
        if not self.comparator_dataset_ids:
            raise ValueError("at least one comparator dataset ID is required")
        if any(
            not isinstance(dataset_id, str) or not dataset_id.strip()
            for dataset_id in self.comparator_dataset_ids
        ):
            raise ValueError("comparator dataset IDs must not be empty")
        normalized_comparators = {
            dataset_id.strip().casefold()
            for dataset_id in self.comparator_dataset_ids
        }
        if len(normalized_comparators) != len(self.comparator_dataset_ids):
            raise ValueError("comparator dataset IDs must be unique")
        if self.reference_dataset_id.strip().casefold() in normalized_comparators:
            raise ValueError("reference dataset must not also be a comparator")
        if not self.metrics or any(
            not isinstance(metric, str) or not metric.strip()
            for metric in self.metrics
        ):
            raise ValueError("at least one metric is required")
        if self.bootstrap_seed < 0:
            raise ValueError("bootstrap seed must be non-negative")
        if self.bootstrap_replicates <= 0:
            raise ValueError("bootstrap replicates must be positive")
        if self.block_length is not None and self.block_length <= 0:
            raise ValueError("block length must be positive when provided")
        if _is_link_or_reparse(Path(self.output_root)):
            raise ValueError("comparison output root must not be a link")
        if Path(self.output_root).is_file():
            raise ValueError("comparison output root must not be a file")


@dataclass(frozen=True)
class MetricSeriesKey:
    metric: str
    target: str
    output_kind: str | None = None
    unit: str | None = None

    @property
    def identity(self) -> str:
        parts = [self.metric, self.target]
        if self.output_kind:
            parts.append(self.output_kind)
        return ":".join(parts)


@dataclass(frozen=True)
class ComparisonDatasetResult:
    dataset_id: str
    label: str
    output_dir: Path
    status: str
    summary_path: Path | None
    result_snapshot_path: Path | None = None


@dataclass(frozen=True)
class NumericSeries:
    x: tuple[float, ...]
    y: tuple[float, ...]
    x_unit: str
    y_unit: str


@dataclass(frozen=True)
class AlignedSeries:
    time_ns: tuple[float, ...]
    reference_values: tuple[float, ...]
    comparator_values: tuple[float, ...]
    difference_values: tuple[float, ...]
    metadata: Mapping[str, object]


@dataclass(frozen=True)
class SeriesStatistics:
    mean: float | None
    standard_deviation: float | None
    median: float | None
    ci95: tuple[float, float] | None
    valid_count: int
    dropped_count: int
    warning: str | None
    status: str
    metadata: Mapping[str, object]


@dataclass(frozen=True)
class SeriesSource:
    key: MetricSeriesKey
    path: Path
    provenance: Mapping[str, object]
    series: NumericSeries


@dataclass(frozen=True)
class ComparisonResult:
    key: MetricSeriesKey
    reference_dataset_id: str
    comparator_dataset_id: str
    reference_mean: float | None
    reference_sd: float | None
    reference_median: float | None
    comparator_mean: float | None
    comparator_sd: float | None
    comparator_median: float | None
    difference: float | None
    percentage_change: float | None
    ci95_reference: tuple[float, float] | None
    ci95_comparator: tuple[float, float] | None
    status: str
    warning: str | None
    metadata: Mapping[str, object]
    reference_series: NumericSeries | None = None
    comparator_series: NumericSeries | None = None
    aligned_time_ns: tuple[float, ...] | None = None
    difference_series: tuple[float, ...] | None = None


@dataclass(frozen=True)
class ComparisonRunResult:
    status: str
    summary_path: Path | None
    csv_path: Path | None
    report_path: Path | None
    plot_manifest: Mapping[str, object]
    warnings: tuple[str, ...]
    results: tuple[ComparisonResult, ...] = ()
    plot_manifest_path: Path | None = None


class ComparisonCancelled(RuntimeError):
    """Raised when a comparison run is cancelled before output publication."""


class ComparisonEngine:
    """Reference-to-many comparison orchestration and portable output writer."""

    _LIMITATIONS = (
        "No frame-level significance test is performed.",
        "Confidence intervals describe single-trajectory uncertainty only.",
        "Difference directions are descriptive and are not labelled better/worse.",
        "PCA/FEL comparisons are not implemented.",
    )
    _CSV_COLUMNS = (
        "metric",
        "target",
        "output_kind",
        "unit",
        "reference_dataset",
        "comparator_dataset",
        "reference_mean",
        "comparator_mean",
        "difference",
        "percentage_change",
        "reference_sd",
        "comparator_sd",
        "reference_median",
        "comparator_median",
        "ci95_reference",
        "ci95_comparator",
        "status",
        "warning",
    )

    def __init__(
        self,
        request: ComparisonRequest,
        datasets: Mapping[str, ComparisonDatasetResult],
        *,
        progress: Callable[[str, float], None] | None = None,
        cancelled: Callable[[], bool] | None = None,
        verified_publications: Mapping[str, _VerifiedPublication] | None = None,
    ) -> None:
        self.request = request
        self.datasets = datasets
        self.progress = progress
        self.cancelled = cancelled
        self.verified_publications = verified_publications
        self._last_progress = 0.0

    def validate_request(self) -> None:
        self.request.validate()
        reference = self.datasets.get(self.request.reference_dataset_id)
        if reference is None:
            raise ValueError(
                f"reference dataset must be succeeded before comparison: "
                f"{self.request.reference_dataset_id} is missing"
            )
        if _dataset_status(reference) != BatchItemStatus.SUCCEEDED.value:
            raise ValueError(
                f"reference dataset must be succeeded before comparison: "
                f"{self.request.reference_dataset_id} has status {reference.status}"
            )

    def discover_dataset_results(self) -> tuple[ComparisonDatasetResult, ...]:
        self.validate_request()
        ordered: list[ComparisonDatasetResult] = []
        for dataset_id in (self.request.reference_dataset_id, *self.request.comparator_dataset_ids):
            dataset = self.datasets.get(dataset_id)
            if dataset is not None:
                ordered.append(dataset)
        return tuple(ordered)

    def discover_metric_sources(
        self,
        dataset: ComparisonDatasetResult,
    ) -> dict[MetricSeriesKey, SeriesSource]:
        status = _dataset_status(dataset)
        if status != BatchItemStatus.SUCCEEDED.value:
            sources: dict[MetricSeriesKey, SeriesSource] = {}
            for metric in self.request.metrics:
                key = MetricSeriesKey(_normalize_metric(metric), "unavailable")
                sources[key] = _diagnostic_source(
                    key,
                    Path(dataset.summary_path or dataset.output_dir / "analysis_summary.json"),
                    "unavailable",
                    f"dataset {dataset.dataset_id} is unavailable with status {status}",
                )
            return sources
        publication = None if self.verified_publications is None else self.verified_publications[dataset.dataset_id]
        return discover_metric_sources(dataset, self.request.metrics, publication=publication)

    def compare_metric(
        self,
        reference: SeriesSource,
        comparator: SeriesSource,
        reference_id: str,
        comparator_id: str,
    ) -> ComparisonResult:
        self._check_cancelled()
        if reference.key.identity != comparator.key.identity:
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                "incompatible",
                "metric identities do not match",
                reference=reference,
                comparator=comparator,
            )
        reference_status = _source_status(reference)
        comparator_status = _source_status(comparator)
        if reference_status == "not_applicable" and comparator_status == "not_applicable":
            return self._diagnostic_result(
                reference.key, reference_id, comparator_id,
                "not_applicable_both", "Both metrics are not applicable to their trajectories",
                reference=reference, comparator=comparator,
            )
        if reference_status == "not_applicable":
            return self._diagnostic_result(
                reference.key, reference_id, comparator_id,
                "reference_not_applicable" if _is_capability_not_applicable(reference) else "not_applicable",
                str(reference.provenance.get("warning") or "Reference metric is not applicable"),
                reference=reference, comparator=comparator,
            )
        if comparator_status == "not_applicable":
            return self._diagnostic_result(
                reference.key, reference_id, comparator_id,
                "comparator_not_applicable" if _is_capability_not_applicable(comparator) else "not_applicable",
                str(comparator.provenance.get("warning") or "Comparator metric is not applicable"),
                reference=reference, comparator=comparator,
            )
        if reference_status != "ok":
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                reference_status,
                str(reference.provenance.get("warning") or f"reference source is {reference_status}"),
                reference=reference,
                comparator=comparator,
            )
        if comparator_status != "ok":
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                comparator_status,
                str(comparator.provenance.get("warning") or f"comparator source is {comparator_status}"),
                reference=reference,
                comparator=comparator,
            )

        if reference.key.metric == "hbond" and reference.key.output_kind != "count":
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                "not_implemented",
                "H-bond distribution outputs are not implemented for comparison",
                reference=reference,
                comparator=comparator,
            )

        compatibility_warning, compatibility_error = _compatibility(reference, comparator)
        if compatibility_error is not None:
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                "incompatible",
                compatibility_error,
                reference=reference,
                comparator=comparator,
            )
        if _temporal_semantics(reference) == "SNAPSHOT":
            return self._diagnostic_result(
                reference.key, reference_id, comparator_id,
                "snapshot_only", "Two snapshot values are not a temporal comparison",
                reference=reference, comparator=comparator,
            )

        try:
            if reference.key.metric == "rmsf":
                reference_stats, comparator_stats, aligned = compare_rmsf(
                    reference.series,
                    comparator.series,
                    seed=self.request.bootstrap_seed,
                    replicates=self.request.bootstrap_replicates,
                    block_length=self.request.block_length,
                )
            else:
                reference_stats, comparator_stats, aligned = compare_series(
                    reference.series,
                    comparator.series,
                    seed=self.request.bootstrap_seed,
                    replicates=self.request.bootstrap_replicates,
                    block_length=self.request.block_length,
                )
        except (OSError, TypeError, ValueError, IndexError, ZeroDivisionError) as exc:
            return self._diagnostic_result(
                reference.key,
                reference_id,
                comparator_id,
                "invalid",
                f"comparison failed: {exc}",
                reference=reference,
                comparator=comparator,
            )

        status = str(aligned.metadata.get("status", "invalid"))
        if status == "ok" and (
            reference_stats.status != "ok" or comparator_stats.status != "ok"
        ):
            status = "invalid"
        warnings = [
            warning
            for warning in (
                *_source_warning_messages(reference, comparator),
                compatibility_warning,
                reference_stats.warning,
                comparator_stats.warning,
                aligned.metadata.get("warning"),
            )
            if warning
        ]
        warning = _join_warnings(warnings)
        output_root = Path(self.request.output_root).parent
        difference = None
        percentage_change = None
        if status == "ok" and reference_stats.mean is not None and comparator_stats.mean is not None:
            difference = comparator_stats.mean - reference_stats.mean
            percentage_change = comparator_stats.metadata.get("percentage_change")
            if not isinstance(percentage_change, (float, int)):
                percentage_change = None
            else:
                percentage_change = float(percentage_change)
        sampling = {
            "status": "ok",
            "reference": _portable_value(_sampling_identity(reference.provenance, reference.series), output_root),
            "comparator": _portable_value(_sampling_identity(comparator.provenance, comparator.series), output_root),
            "warning": compatibility_warning,
        }
        bootstrap = _bootstrap_metadata(
            self.request,
            "ok" if reference_stats.ci95 is not None and comparator_stats.ci95 is not None else "not_available",
            None if reference_stats.ci95 is not None and comparator_stats.ci95 is not None else warning,
            reference_stats,
            comparator_stats,
        )
        metadata = {
            "plot_style": {"system_colors": dict(self._request_payload()["system_colors"])},
            "provenance": {
                "reference": _portable_value(reference.provenance, output_root),
                "comparator": _portable_value(comparator.provenance, output_root),
            },
            "reference_provenance": _portable_value(reference.provenance, output_root),
            "comparator_provenance": _portable_value(comparator.provenance, output_root),
            "sampling": sampling,
            "bootstrap": bootstrap,
            "reference_statistics": _portable_value(reference_stats.metadata, output_root),
            "comparator_statistics": _portable_value(comparator_stats.metadata, output_root),
            "alignment": _portable_value(
                {**aligned.metadata, "reason": aligned.metadata.get("warning")},
                output_root,
            ),
            "warnings": warnings,
        }
        return ComparisonResult(
            key=reference.key,
            reference_dataset_id=reference_id,
            comparator_dataset_id=comparator_id,
            reference_mean=reference_stats.mean if status == "ok" else None,
            reference_sd=reference_stats.standard_deviation if status == "ok" else None,
            reference_median=reference_stats.median if status == "ok" else None,
            comparator_mean=comparator_stats.mean if status == "ok" else None,
            comparator_sd=comparator_stats.standard_deviation if status == "ok" else None,
            comparator_median=comparator_stats.median if status == "ok" else None,
            difference=difference,
            percentage_change=percentage_change,
            ci95_reference=reference_stats.ci95 if status == "ok" else None,
            ci95_comparator=comparator_stats.ci95 if status == "ok" else None,
            status=status,
            warning=warning,
            metadata=metadata,
            reference_series=reference.series,
            comparator_series=comparator.series,
            aligned_time_ns=aligned.time_ns,
            difference_series=aligned.difference_values,
        )

    def compare_all(self) -> tuple[ComparisonResult, ...]:
        self.validate_request()
        self._last_progress = 0.0
        self._emit_progress("开始比较", 0.0)
        reference = self.datasets[self.request.reference_dataset_id]
        self._check_cancelled()
        reference_sources = self.discover_metric_sources(reference)
        results: list[ComparisonResult] = []
        comparator_count = len(self.request.comparator_dataset_ids)
        for comparator_index, comparator_id in enumerate(self.request.comparator_dataset_ids):
            self._check_cancelled()
            self._emit_progress(
                f"准备比较：{reference.label} vs {comparator_id}",
                comparator_index / max(1, comparator_count),
            )
            comparator = self.datasets.get(comparator_id)
            comparator_sources: dict[MetricSeriesKey, SeriesSource] = {}
            unavailable_warning: str | None = None
            if comparator is None:
                unavailable_warning = f"comparator dataset {comparator_id} is missing"
            elif _dataset_status(comparator) != BatchItemStatus.SUCCEEDED.value:
                unavailable_warning = (
                    f"comparator dataset {comparator_id} is unavailable "
                    f"with status {_dataset_status(comparator)}"
                )
            else:
                comparator_sources = self.discover_metric_sources(comparator)

            pairs = _source_pairs(reference_sources, comparator_sources, self.request.metrics)
            if unavailable_warning is not None:
                pairs = [
                    (identity, reference_source, None)
                    for identity, reference_source, _ in pairs
                ]
            for metric_index, (identity, reference_source, comparator_source) in enumerate(pairs):
                self._check_cancelled()
                self._emit_progress(
                    f"正在比较 {identity}：{reference.label} vs {comparator_id}",
                    (comparator_index + (metric_index + 1) / max(1, len(pairs)))
                    / max(1, comparator_count),
                )
                if unavailable_warning is not None:
                    result = self._unavailable_result(
                        identity,
                        reference.dataset_id,
                        comparator_id,
                        unavailable_warning,
                        reference_source,
                    )
                elif reference_source is None:
                    result = self._missing_result(
                        identity,
                        reference.dataset_id,
                        comparator_id,
                        "missing reference metric source",
                        comparator_source,
                        status="missing_reference",
                    )
                elif comparator_source is None:
                    result = self._missing_result(
                        identity,
                        reference.dataset_id,
                        comparator_id,
                        "missing comparator metric source",
                        reference_source,
                        status="missing_comparator",
                    )
                else:
                    result = self.compare_metric(
                        reference_source,
                        comparator_source,
                        reference.dataset_id,
                        comparator_id,
                    )
                results.append(result)
        self._check_cancelled()
        self._emit_progress("比较完成", 1.0)
        return tuple(results)

    def write_summary(self, results: Sequence[ComparisonResult]) -> Path:
        self.validate_request()
        self._check_cancelled()
        output_root = self._prepare_output_root()
        self._check_cancelled()
        payload = {
            "schema_version": 1,
            "request": self._request_payload(),
            "reference": self._dataset_payload(self.datasets.get(self.request.reference_dataset_id)),
            "comparators": [
                self._dataset_payload(self.datasets.get(dataset_id), dataset_id)
                for dataset_id in self.request.comparator_dataset_ids
            ],
            "datasets": [
                self._dataset_payload(self.datasets.get(dataset_id), dataset_id)
                for dataset_id in (
                    self.request.reference_dataset_id,
                    *self.request.comparator_dataset_ids,
                )
            ],
            "metrics": _results_by_metric(results),
            "warnings": list(dict.fromkeys(result.warning for result in results if result.warning)),
            "limitations": list(self._LIMITATIONS),
        }
        path = output_root / "comparison_summary.json"
        _atomic_write_text(
            path,
            json.dumps(
                _portable_value(payload, output_root.parent),
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            before_replace=self._check_cancelled,
        )
        return path

    def write_csv(self, results: Sequence[ComparisonResult]) -> Path:
        self.validate_request()
        self._check_cancelled()
        output_root = self._prepare_output_root()
        self._check_cancelled()
        path = output_root / "comparison_summary.csv"
        temporary: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=output_root,
                prefix=".comparison_summary.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = handle.name
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(self._CSV_COLUMNS)
                for result in results:
                    writer.writerow(
                        [
                            result.key.metric,
                            result.key.target,
                            result.key.output_kind or "",
                            result.key.unit or "",
                            result.reference_dataset_id,
                            result.comparator_dataset_id,
                            _csv_number(result.reference_mean),
                            _csv_number(result.comparator_mean),
                            _csv_number(result.difference),
                            _csv_number(result.percentage_change),
                            _csv_number(result.reference_sd),
                            _csv_number(result.comparator_sd),
                            _csv_number(result.reference_median),
                            _csv_number(result.comparator_median),
                            _csv_ci(result.ci95_reference),
                            _csv_ci(result.ci95_comparator),
                            result.status,
                            _portable_string(_join_warnings((
                                result.warning, *_lineage_messages(result.metadata),
                            )) or "", output_root.parent),
                        ],
                    )
                handle.flush()
                os.fsync(handle.fileno())
            self._check_cancelled()
            os.replace(temporary, path)
            temporary = None
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass
        return path

    def run(self) -> ComparisonRunResult:
        self.validate_request()
        results = self.compare_all()
        self._check_cancelled()
        root = self._prepare_output_root()
        with comparison_output_lock(root):
            self._check_cancelled()
            (root / COMPARISON_COMPLETION_PATH).unlink(missing_ok=True)
            return self._publish_outputs(root, results)

    def _publish_outputs(self, root: Path, results: tuple[ComparisonResult, ...]) -> ComparisonRunResult:
        request_path = root / "comparison_request.json"
        self._check_cancelled()
        _atomic_write_text(
            request_path,
            json.dumps(self._request_payload(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            before_replace=self._check_cancelled,
        )
        self._check_cancelled()
        summary_path = self.write_summary(results)
        self._check_cancelled()
        csv_path = self.write_csv(results)
        collected_warnings = [result.warning for result in results if result.warning]
        plot_manifest: dict[str, object] = {}
        plot_manifest_path: Path | None = None
        report_path: Path | None = None

        # Lazy imports keep the numerical core Qt-free and avoid a circular
        # import while leaving plotting/reporting as independently testable
        # extension modules.
        try:
            from analysis.comparison_plotting import (
                render_metric_comparison,
                render_summary_heatmap,
                write_plot_manifest,
                _legacy_plot_owners,
                _owns_legacy,
            )

            legacy_owners = _legacy_plot_owners(results)
            for result in results:
                self._check_cancelled()
                plot_style: dict[str, object] = {}
                try:
                    rendered = render_metric_comparison(
                        result,
                        self.request.output_root,
                        cancelled=self._check_cancelled,
                        warning_messages=collected_warnings,
                        plot_style_manifest=plot_style,
                        legacy_owner=_owns_legacy(result, legacy_owners),
                    )
                except ComparisonCancelled:
                    raise
                except Exception as exc:
                    collected_warnings.append(
                        f"plotting failed for {result.key.identity} / "
                        f"{result.comparator_dataset_id}: {exc}"
                    )
                    continue
                if rendered or plot_style:
                    plot_manifest[
                        f"{result.key.identity}::{result.comparator_dataset_id}"
                    ] = {**rendered, "plot_style": plot_style}
            self._check_cancelled()
            try:
                summary_plots = render_summary_heatmap(
                    results,
                    self.request.output_root,
                    cancelled=self._check_cancelled,
                    warning_messages=collected_warnings,
                )
            except ComparisonCancelled:
                raise
            except Exception as exc:
                collected_warnings.append(f"summary heatmap failed: {exc}")
            else:
                if summary_plots:
                    plot_manifest["summary"] = summary_plots
            plot_manifest_path = write_plot_manifest(
                {"schema_version": 1, "plots": plot_manifest, "warnings": collected_warnings},
                self.request.output_root, cancelled=self._check_cancelled,
            )
        except ComparisonCancelled:
            raise
        except Exception as exc:
            collected_warnings.append(f"comparison plotting stage failed: {exc}")

        try:
            from analysis.comparison_reporting import write_comparison_report

            self._check_cancelled()
            report_summary: object = summary_path
            if collected_warnings:
                try:
                    loaded_summary = json.loads(summary_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    pass
                else:
                    if isinstance(loaded_summary, dict):
                        loaded_summary["warnings"] = list(
                            dict.fromkeys(
                                [
                                    *loaded_summary.get("warnings", []),
                                    *collected_warnings,
                                ]
                            )
                        )
                        report_summary = loaded_summary
            report_path = write_comparison_report(
                self.request.output_root,
                report_summary,
                plot_manifest,
                cancelled=self._check_cancelled,
            )
        except ComparisonCancelled:
            raise
        except Exception as exc:
            collected_warnings.append(f"comparison report failed: {exc}")

        self._check_cancelled()
        if self.verified_publications is not None and report_path is not None and plot_manifest_path is not None:
            _atomic_write_text(
                root / COMPARISON_COMPLETION_PATH,
                json.dumps(self._completion_record(), ensure_ascii=False, indent=2) + "\n",
                before_replace=self._check_cancelled,
            )
        warnings = tuple(dict.fromkeys(collected_warnings))
        return ComparisonRunResult(
            status="succeeded",
            summary_path=summary_path,
            csv_path=csv_path,
            report_path=report_path,
            plot_manifest=plot_manifest,
            warnings=warnings,
            results=tuple(results),
            plot_manifest_path=plot_manifest_path,
        )

    def _check_cancelled(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise ComparisonCancelled("comparison cancelled")

    def _emit_progress(self, message: str, fraction: float) -> None:
        value = min(1.0, max(self._last_progress, float(fraction)))
        self._last_progress = value
        if self.progress is not None:
            self.progress(message, value)

    def _prepare_output_root(self) -> Path:
        output_root = Path(self.request.output_root)
        output_root.mkdir(parents=True, exist_ok=True)
        return output_root

    def _request_payload(self) -> dict[str, object]:
        return {
            "reference_dataset_id": self.request.reference_dataset_id,
            "comparator_dataset_ids": list(self.request.comparator_dataset_ids),
            "metrics": list(self.request.metrics),
            "bootstrap_seed": self.request.bootstrap_seed,
            "bootstrap_replicates": self.request.bootstrap_replicates,
            "block_length": self.request.block_length,
            "output_root": ".",
            "system_colors": [[dataset_id, color.upper()] for dataset_id, color in self.request.system_colors],
        }

    def _completion_record(self) -> dict[str, object]:
        root = self.request.output_root
        sources = []
        for dataset_id in (self.request.reference_dataset_id, *self.request.comparator_dataset_ids):
            manifest, snapshot = self.verified_publications[dataset_id]
            sources.append({
                "dataset_id": dataset_id,
                "label": self.datasets[dataset_id].label,
                "run_id": snapshot.run_id,
                "execution_id": snapshot.execution_id,
                "result_set_digest": snapshot.result_set_digest,
                "manifest_digest": digest_json(manifest.to_dict()),
            })
        outputs = {}
        for relative in _COMPARISON_OUTPUTS:
            self._check_cancelled()
            content = _read_stable_bytes(root, relative)
            if not content:
                raise ValueError(f"Empty comparison output: {relative}")
            outputs[relative] = hashlib.sha256(content).hexdigest()
        return {"schema_version": 1, "request": self._request_payload(), "sources": sources, "outputs": outputs}

    def reusable_result(self) -> bool:
        root = self.request.output_root
        with comparison_output_lock(root):
            try:
                saved = json.loads(_read_stable_bytes(root, COMPARISON_COMPLETION_PATH))
                return saved == self._completion_record()
            except (OSError, ValueError):
                return False

    def _dataset_payload(
        self,
        dataset: ComparisonDatasetResult | None,
        dataset_id: str | None = None,
    ) -> dict[str, object]:
        if dataset is None:
            return {
                "dataset_id": dataset_id,
                "status": "unavailable",
                "warning": f"dataset {dataset_id} is missing",
            }
        batch_root = Path(self.request.output_root).parent
        return {
            "dataset_id": dataset.dataset_id,
            "label": dataset.label,
            "status": _dataset_status(dataset),
            "output_dir": _portable_path(dataset.output_dir, batch_root),
            "summary_path": (
                _portable_path(dataset.summary_path, batch_root)
                if dataset.summary_path is not None
                else None
            ),
        }

    def _diagnostic_result(
        self,
        key: MetricSeriesKey,
        reference_id: str,
        comparator_id: str,
        status: str,
        warning: str,
        *,
        reference: SeriesSource | None = None,
        comparator: SeriesSource | None = None,
    ) -> ComparisonResult:
        warning = _join_warnings((
            warning, *_source_warning_messages(*(source for source in (reference, comparator) if source)),
        )) or warning
        return ComparisonResult(
            key=key,
            reference_dataset_id=reference_id,
            comparator_dataset_id=comparator_id,
            reference_mean=None,
            reference_sd=None,
            reference_median=None,
            comparator_mean=None,
            comparator_sd=None,
            comparator_median=None,
            difference=None,
            percentage_change=None,
            ci95_reference=None,
            ci95_comparator=None,
            status=status,
            warning=warning,
            metadata=_result_metadata(
                self.request,
                reference,
                comparator,
                alignment_status="not_executed",
                alignment_reason=warning,
                bootstrap_status="not_executed",
                bootstrap_reason=warning,
                sampling_status="not_evaluated",
                root=Path(self.request.output_root).parent,
            ),
            reference_series=reference.series if reference else None,
            comparator_series=comparator.series if comparator else None,
        )

    def _unavailable_result(
        self,
        identity: str,
        reference_id: str,
        comparator_id: str,
        warning: str,
        reference: SeriesSource | None,
    ) -> ComparisonResult:
        key = reference.key if reference is not None else _key_from_identity(identity)
        return self._diagnostic_result(
            key,
            reference_id,
            comparator_id,
            "unavailable",
            warning,
            reference=reference,
        )

    def _missing_result(
        self,
        identity: str,
        reference_id: str,
        comparator_id: str,
        warning: str,
        source: SeriesSource | None,
        *,
        status: str,
    ) -> ComparisonResult:
        key = source.key if source is not None else _key_from_identity(identity)
        return self._diagnostic_result(
            key,
            reference_id,
            comparator_id,
            status,
            warning,
            reference=source if status == "missing_comparator" else None,
            comparator=source if status == "missing_reference" else None,
        )


def _dataset_status(dataset: ComparisonDatasetResult) -> str:
    return str(getattr(dataset.status, "value", dataset.status)).casefold()


def _normalize_source_status(value: object) -> str:
    status = str(getattr(value, "value", value) or "").strip().casefold().replace("-", "_")
    if status in {"produced", "ok"}:
        return "produced"
    if status in {"invalid", "unavailable", "not_applicable"}:
        return status
    if status in {"failed", "cancelled", "canceled", "skipped", "upstream_missing", "missing"}:
        return "unavailable"
    return status or "unavailable"


def _source_status(source: SeriesSource) -> str:
    return _normalize_source_status(source.provenance.get("status", "ok")).replace("produced", "ok")


def _source_warning_messages(*sources: SeriesSource) -> list[str]:
    return [
        f"{warning.get('code', 'SOURCE_WARNING')}: {warning.get('message', '')}"
        for source in sources
        for warning in source.provenance.get("warnings", ())
        if isinstance(warning, Mapping)
    ]


def _lineage_messages(metadata: Mapping[str, object]) -> list[str]:
    provenance = metadata.get("provenance", {})
    if not isinstance(provenance, Mapping):
        return []
    return [
        f"{role} run_id={source['run_id']} execution_id={source.get('execution_id')}"
        for role, source in provenance.items()
        if isinstance(source, Mapping) and source.get("run_id")
    ]

def _outcome_provenance(
    outcome: Mapping[str, object],
    analysis: str,
    target: str,
) -> Mapping[str, object]:
    provenance = outcome.get("provenance")
    if isinstance(provenance, Mapping):
        return _preferred_provenance(provenance, outcome)
    return {"analysis": analysis, "target": target}


def _sources_by_identity(
    sources: Mapping[MetricSeriesKey, SeriesSource],
) -> dict[str, SeriesSource]:
    return {source.key.identity: source for source in sources.values()}


def _source_pairs(
    reference_sources: Mapping[MetricSeriesKey, SeriesSource],
    comparator_sources: Mapping[MetricSeriesKey, SeriesSource],
    requested_metrics: Sequence[str],
) -> list[tuple[str, SeriesSource | None, SeriesSource | None]]:
    reference_by_identity = _sources_by_identity(reference_sources)
    comparator_by_identity = _sources_by_identity(comparator_sources)
    reference_diag = _metric_level_diagnostics(reference_sources)
    comparator_diag = _metric_level_diagnostics(comparator_sources)
    identities = {
        identity
        for identity in set(reference_by_identity) | set(comparator_by_identity)
        if identity not in reference_diag and identity not in comparator_diag
    }
    for identity, source in reference_diag.items():
        counterpart_identities = [
            other_identity
            for other_identity, other_source in comparator_by_identity.items()
            if other_source.key.metric == source.key.metric
            and other_identity not in comparator_diag
        ]
        if counterpart_identities:
            identities.update(counterpart_identities)
        else:
            identities.add(identity)
    for identity, source in comparator_diag.items():
        counterpart_identities = [
            other_identity
            for other_identity, other_source in reference_by_identity.items()
            if other_source.key.metric == source.key.metric
            and other_identity not in reference_diag
        ]
        if counterpart_identities:
            identities.update(counterpart_identities)
        else:
            identities.add(identity)
    if not identities:
        identities = {
            f"{_normalize_metric(metric)}:unavailable"
            for metric in requested_metrics
        }

    pairs: list[tuple[str, SeriesSource | None, SeriesSource | None]] = []
    for identity in sorted(identities):
        ref = reference_by_identity.get(identity)
        cmp = comparator_by_identity.get(identity)
        if ref is None:
            cmp_metric = cmp.key.metric if cmp is not None else _key_from_identity(identity).metric
            ref = next(
                (
                    source
                    for source in reference_diag.values()
                    if source.key.metric == cmp_metric
                ),
                None,
            )
            if ref is not None and ref.key.identity != identity:
                ref = _source_with_key(ref, cmp.key if cmp is not None else _key_from_identity(identity))
        if cmp is None:
            ref_metric = ref.key.metric if ref is not None else _key_from_identity(identity).metric
            cmp = next(
                (
                    source
                    for source in comparator_diag.values()
                    if source.key.metric == ref_metric
                ),
                None,
            )
            if cmp is not None and cmp.key.identity != identity:
                cmp = _source_with_key(cmp, ref.key if ref is not None else _key_from_identity(identity))
        pairs.append((identity, ref, cmp))
    return pairs


def _source_with_key(source: SeriesSource, key: MetricSeriesKey) -> SeriesSource:
    return SeriesSource(
        key=key,
        path=source.path,
        provenance=source.provenance,
        series=source.series,
    )


def _metric_level_diagnostics(
    sources: Mapping[MetricSeriesKey, SeriesSource],
) -> dict[str, SeriesSource]:
    diagnostics: dict[str, SeriesSource] = {}
    for source in sources.values():
        status = _source_status(source)
        if (
            status in {"invalid", "unavailable", "not_applicable", "legacy_unverified"}
            and (
                source.key.target in {"invalid", "unavailable", "not_applicable", "legacy_unverified"}
                or status == "not_applicable" and _is_capability_not_applicable(source)
            )
            and source.key.output_kind is None
        ):
            diagnostics[source.key.identity] = source
    return diagnostics


def _key_from_identity(identity: str) -> MetricSeriesKey:
    metric, target, *rest = str(identity).split(":")
    return MetricSeriesKey(metric, target, rest[0] if rest else None)


def _compatibility(reference: SeriesSource, comparator: SeriesSource) -> tuple[str | None, str | None]:
    warnings: list[str] = []
    if reference.key.metric != comparator.key.metric:
        return None, "metric differs"
    if reference.key.target != comparator.key.target:
        return None, "target differs"
    if reference.key.output_kind != comparator.key.output_kind:
        return None, "output kind differs"
    if (reference.key.unit or "") != (comparator.key.unit or ""):
        return None, "unit differs"

    reference_metric = _metric_definition(reference)
    comparator_metric = _metric_definition(comparator)
    if reference_metric != comparator_metric:
        return None, "provenance metric differs"

    # RMSD reference policies are resolved before the generic fit identity so a
    # mixed TPR / first-analyzed-frame pair reports the scientific cause rather
    # than a bare "fit differs".
    if "rmsd" in str(reference.key.metric).casefold():
        reference_policy = rmsd_reference_policy(reference.provenance)
        comparator_policy = rmsd_reference_policy(comparator.provenance)
        if reference_policy and comparator_policy and reference_policy != comparator_policy:
            return None, (
                "RMSD_REFERENCE_POLICY_MISMATCH: "
                f"{reference_policy} vs {comparator_policy}"
            )
        if reference_policy != comparator_policy or reference_policy is None:
            warnings.append(
                "RMSD reference policy is unrecorded for at least one dataset; "
                "no quantitative aggregate is claimed"
            )
        elif reference_policy == "first_analyzed_frame":
            warnings.append(
                "each dataset uses a dataset-local first-analyzed-frame RMSD "
                "reference; curves are relative structural drift"
            )
        elif reference_policy == "tpr":
            # Two TPRs can embed different reference coordinates. Matching the
            # policy name is not evidence of a shared reference.
            left_identity = tpr_reference_key(reference.provenance)
            right_identity = tpr_reference_key(comparator.provenance)
            if left_identity is None or right_identity is None:
                warnings.append(
                    "tpr_reference_identity_unknown: at least one dataset does "
                    "not record a TPR content hash; no common reference is "
                    "claimed and only a descriptive overlay is allowed"
                )
            elif left_identity != right_identity:
                warnings.append(
                    "TPR_REFERENCE_IDENTITY_MISMATCH: the two datasets use "
                    "different TPR reference coordinates; no common-reference "
                    "aggregate is claimed"
                )

    reference_x = _x_semantic(reference.series.x_unit)
    comparator_x = _x_semantic(comparator.series.x_unit)
    if reference_x != comparator_x:
        return None, f"x semantic differs: {reference_x} vs {comparator_x}"
    left_temporal = _temporal_semantics(reference)
    right_temporal = _temporal_semantics(comparator)
    if left_temporal != right_temporal:
        return None, (
            "SNAPSHOT_VS_DYNAMIC_INCOMPATIBLE: temporal semantics differ: "
            f"{left_temporal} vs {right_temporal}"
        )

    ref_provenance = reference.provenance
    cmp_provenance = comparator.provenance
    metric = reference.key.metric
    if metric == "contacts":
        cutoff_left = _contact_cutoff(ref_provenance)
        cutoff_right = _contact_cutoff(cmp_provenance)
        if cutoff_left != cutoff_right:
            return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: CONTACT_COMPARISON_INCOMPATIBLE: contact cutoff differs"
        left = _contact_scientific_identity(ref_provenance)
        right = _contact_scientific_identity(cmp_provenance)
        if left is None or right is None or left != right:
            return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: CONTACT_COMPARISON_INCOMPATIBLE: atom basis, geometry trajectory or metric PBC definition differs or is unrecorded"
    if metric == "distance":
        left = _distance_scientific_identity(ref_provenance)
        right = _distance_scientific_identity(cmp_provenance)
        if left is None or right is None or left != right:
            return None, (
                "SCIENTIFIC_COMPARISON_INCOMPATIBLE: "
                "DISTANCE_COMPARISON_INCOMPATIBLE: measurement definition, "
                "selection semantics, trajectory role or metric PBC definition "
                "differs or is unrecorded"
            )
    if metric == "hbond":
        left = _hbond_scientific_identity(ref_provenance)
        right = _hbond_scientific_identity(cmp_provenance)
        if left is None or right is None or left != right:
            return None, (
                "SCIENTIFIC_COMPARISON_INCOMPATIBLE: "
                "HBOND_COMPARISON_INCOMPATIBLE: effective backend geometry, "
                "selection semantics, trajectory role or metric PBC definition "
                "differs or is unrecorded"
            )
    if metric == "sasa":
        left = _sasa_scientific_identity(ref_provenance)
        right = _sasa_scientific_identity(cmp_provenance)
        if left is None or right is None or left != right:
            return None, (
                "SCIENTIFIC_COMPARISON_INCOMPATIBLE: SASA_COMPARISON_INCOMPATIBLE: "
                "image policy, component image reference, assembly/compactness, "
                "context, surface, probe, ndots, trajectory role or metric PBC "
                "differs or is unrecorded"
            )
    if metric in {"rmsd", "ligand_rmsd", "rmsf"}:
        reference_parameters = ref_provenance.get("parameters")
        comparator_parameters = cmp_provenance.get("parameters")
        reference_parameters = reference_parameters if isinstance(reference_parameters, Mapping) else {}
        comparator_parameters = comparator_parameters if isinstance(comparator_parameters, Mapping) else {}
        left_image = reference_parameters.get("ligand_image_definition")
        right_image = comparator_parameters.get("ligand_image_definition")
        internal_self_aligned = (
            metric == "rmsf"
            and reference_parameters.get("observable_type") == "ligand_internal_rmsf"
            and comparator_parameters.get("observable_type") == "ligand_internal_rmsf"
            and reference_parameters.get("trajectory_role") != "ReceptorRelativeLigandTrajectory"
            and comparator_parameters.get("trajectory_role") != "ReceptorRelativeLigandTrajectory"
        )
        ligand_target = (
            metric == "ligand_rmsd"
            or "ligand" in str(reference.key.target).casefold() and not internal_self_aligned
        )
        if ligand_target or left_image is not None or right_image is not None:
            if not isinstance(left_image, Mapping) or not isinstance(right_image, Mapping):
                return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand periodic-image definition is absent"
            from analysis.periodic_assembly import ligand_temporal_assessment_error
            for image in (left_image, right_image):
                assessment_error = ligand_temporal_assessment_error(image)
                if assessment_error is not None:
                    return None, (
                        "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand temporal assessment "
                        f"is incomplete or unrecognized: {assessment_error}"
                    )
            fields = (
                "status", "trajectory_role", "image_anchor", "mapping_policy",
                "pocket_tether", "observable", "minimum_image_mapping_heuristic",
                "policy", "assumption", "component_image_reference",
                "anchor_validation_code", "anchor_validation_policy",
            )
            if any(left_image.get(field) != right_image.get(field) for field in fields):
                return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand imaging or positional/internal observable differs"
            left_assessment = left_image.get("temporal_unwrap_assessment")
            right_assessment = right_image.get("temporal_unwrap_assessment")
            risk_fields = (
                "schema_type", "policy_version", "status", "code", "confidence", "heuristic",
                "nearest_image_continuity_assumption", "minimum_image_step", "sampling_interval",
                "risk_frames", "lattice_tie_frames", "velocity_evidence_available",
                "velocity_evidence_used", "predictive_evidence_available",
                "risk_threshold_nearest_to_alternative_ratio", "sparse_interval_ps",
            )
            if any(left_assessment[field] != right_assessment[field] for field in risk_fields):
                return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand temporal risk evidence differs"
            if left_assessment["status"] in {"AMBIGUOUS", "INVALID"}:
                return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand temporal branch is not interpretable"
            if left_assessment["status"] == "SUSPECT":
                warnings.append("ligand temporal branch uncertainty; descriptive comparison only")
            if (
                left_image.get("status") != "VALID"
                or left_image.get("trajectory_role") != "ReceptorRelativeLigandTrajectory"
            ):
                return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: ligand periodic image validation is not usable"
    if metric in {"rmsd", "rmsf", "gyration", "sasa"}:
        left_selection = _selection_semantic_identity(ref_provenance)
        right_selection = _selection_semantic_identity(cmp_provenance)
        if (left_selection is None) != (right_selection is None) or (
            left_selection is not None and right_selection is not None
            and left_selection != right_selection
        ):
            return None, "SCIENTIFIC_COMPARISON_INCOMPATIBLE: selection semantic type or component role membership differs or is unrecorded"
    checks = (
        ("measure selection", _selection_identity(ref_provenance), _selection_identity(cmp_provenance)),
        ("fit", _fit_identity(ref_provenance), _fit_identity(cmp_provenance)),
        ("physical provenance", _physical_identity(ref_provenance), _physical_identity(cmp_provenance)),
    )
    for label, left, right in checks:
        if left != right:
            return None, f"{label} differs"

    reference_sampling = _sampling_identity(ref_provenance, reference.series)
    comparator_sampling = _sampling_identity(cmp_provenance, comparator.series)
    if reference_sampling != comparator_sampling:
        warnings.append("sampling differs; descriptive comparison only")

    reference_mode = _execution_mode(ref_provenance)
    comparator_mode = _execution_mode(cmp_provenance)
    if reference_mode != comparator_mode:
        warnings.append(
            f"execution mode differs: {reference_mode or 'unspecified'} vs "
            f"{comparator_mode or 'unspecified'}"
        )
    return _join_warnings(warnings), None


def _temporal_semantics(source: SeriesSource) -> str:
    """Use recorded frame provenance, never assume a legacy RMSF row is time."""
    direct = str(source.provenance.get("temporal_semantics") or "").upper()
    if direct in {"SNAPSHOT", "TIME_SERIES"}:
        return direct
    parameters = source.provenance.get("parameters")
    if isinstance(parameters, Mapping):
        recorded = str(parameters.get("temporal_semantics") or "").upper()
        if recorded in {"SNAPSHOT", "TIME_SERIES"}:
            return recorded
        count = parameters.get("frame_count")
        if isinstance(count, int) and count > 0:
            return "SNAPSHOT" if count == 1 else "TIME_SERIES"
    if _x_semantic(source.series.x_unit) == "time":
        count = len(source.series.y)
        if count > 0:
            return "SNAPSHOT" if count == 1 else "TIME_SERIES"
    return "LEGACY_TEMPORAL_SEMANTICS_UNKNOWN"


def _is_capability_not_applicable(source: SeriesSource) -> bool:
    parameters = source.provenance.get("parameters")
    return bool(
        source.provenance.get("capability_status") in {"NOT_APPLICABLE", "NOT_APPLICABLE_DEPENDENCY"}
        or isinstance(parameters, Mapping)
        and parameters.get("capability_status") in {"NOT_APPLICABLE", "NOT_APPLICABLE_DEPENDENCY"}
    )


def tpr_reference_key(provenance: Mapping[str, object]) -> str | None:
    """Return the shared-reference key for a TPR-mode dataset.

    Only a recorded TPR content hash identifies the embedded reference
    coordinates. A dataset that merely says ``reference_mode = tpr`` without a
    hash stays unknown, so two such datasets are never treated as sharing a
    reference.
    """
    parameters = provenance.get("parameters")
    parameters = parameters if isinstance(parameters, Mapping) else {}
    for source in (provenance, parameters):
        digest = source.get("tpr_sha256")
        if isinstance(digest, str) and len(digest) == 64:
            return str(digest)
    return None


def _selection_identity(provenance: Mapping[str, object]) -> object:
    selection = provenance.get("selection")
    if not isinstance(selection, Mapping):
        return None
    return _without_ignored_local_fields(selection)


def _selection_semantic_identity(provenance: Mapping[str, object]) -> object | None:
    identities = []
    for key in ("object_a", "object_b"):
        obj = provenance.get(key)
        if not isinstance(obj, Mapping):
            continue
        identity = obj.get("selection_identity")
        if not isinstance(identity, Mapping):
            continue
        identities.append((key, _selection_comparison_semantics(identity)))
    return tuple(identities) if identities else None


def _metric_definition(source: SeriesSource) -> str:
    metric = source.provenance.get("metric")
    if metric is None:
        metric = source.key.output_kind or source.key.metric
    return " ".join(str(metric).strip().casefold().replace("_", " ").replace("-", " ").split())


def _fit_identity(provenance: Mapping[str, object]) -> object:
    fit = provenance.get("fit")
    if not isinstance(fit, Mapping):
        fit = {}
    # ``reference`` at the provenance root describes a trajectory in older
    # records, but it is not evidence of a fit reference.  Only the explicit
    # fit object participates in fit compatibility.
    return _without_ignored_local_fields(dict(fit))


def rmsd_reference_policy(provenance: Mapping[str, object]) -> str | None:
    """Return the recorded RMSD reference policy, or None when unproven.

    Never infers a policy from the metric name: a legacy result whose
    reference cannot be established stays unresolved so it can only be
    compared descriptively.
    """
    parameters = provenance.get("parameters")
    if isinstance(parameters, Mapping):
        mode = str(parameters.get("reference_mode") or "").strip().lower()
        if mode in {"tpr", "first_analyzed_frame"}:
            return mode
    reference = provenance.get("reference")
    if isinstance(reference, Mapping):
        parts = [str(value) for value in reference.values() if value]
    elif isinstance(reference, str):
        parts = [reference]
    else:
        parts = []
    text = " ".join(parts).casefold()
    if "first_analyzed_frame" in text or "effective trajectory frame" in text:
        return "first_analyzed_frame"
    if "tpr" in text:
        return "tpr"
    return None


def _physical_identity(provenance: Mapping[str, object]) -> object:
    return {
        "object_a": _without_ignored_local_fields(provenance.get("object_a")),
        "object_b": _without_ignored_local_fields(provenance.get("object_b")),
    }


def _without_ignored_local_fields(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            str(key): _selection_comparison_semantics(item)
            if key == "selection_identity" else _without_ignored_local_fields(item)
            for key, item in sorted(value.items(), key=lambda item: str(item[0]))
            if key not in {"group_index"}
            and key not in {"index_path", "index_sha256", "membership_sha256"}
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [_without_ignored_local_fields(item) for item in value]
    return value


def _selection_comparison_semantics(value: object) -> object:
    if not isinstance(value, Mapping):
        return None
    roles = value.get("component_roles")
    role_signature = sorted(
        str(item.get("role") or "")
        for item in roles if isinstance(item, Mapping)
    ) if isinstance(roles, Sequence) and not isinstance(roles, (str, bytes)) else []
    return {
        "semantic_type": str(value.get("semantic_type") or ""),
        "component_roles": role_signature,
    }


def _contact_cutoff(provenance: Mapping[str, object]) -> float | None:
    parameters = provenance.get("parameters")
    if not isinstance(parameters, Mapping):
        return None
    for key in ("cutoff_nm", "contact_cutoff_nm", "contact_cutoff"):
        if key in parameters:
            try:
                return float(parameters[key])
            except (TypeError, ValueError):
                return None
    return None


def _contact_scientific_identity(provenance: Mapping[str, object]) -> object | None:
    parameters = provenance.get("parameters")
    if not isinstance(parameters, Mapping):
        return None
    definition = parameters.get("contact_definition")
    policy = parameters.get("metric_pbc_policy")
    if not isinstance(definition, Mapping) or not isinstance(policy, Mapping):
        return None
    if definition.get("trajectory_role") != "geometry" or definition.get("minimum_image_pbc") is not True:
        return None
    if policy.get("trajectory_role") != "geometry" or policy.get("minimum_image_policy") != "enabled":
        return None
    if not definition.get("atom_basis") or not definition.get("distance_metric") or any(
        policy.get(key) is None for key in (
            "trajectory_reconstruction_owner", "molecule_reconstruction_policy",
            "measurement_pbc_policy", "tool_rmpbc_policy",
        )
    ):
        return None
    trajectory_policy = provenance.get("trajectory_policy")
    if not isinstance(trajectory_policy, Mapping) or not trajectory_policy.get("pbc_pipeline"):
        return None
    return {
        "atom_basis": definition.get("atom_basis"),
        "distance_metric": definition.get("distance_metric"),
        "trajectory_role": definition.get("trajectory_role"),
        "minimum_image_pbc": definition.get("minimum_image_pbc"),
        "reconstruction_owner": policy.get("trajectory_reconstruction_owner"),
        "molecule_reconstruction_policy": policy.get("molecule_reconstruction_policy"),
        "measurement_pbc_policy": policy.get("measurement_pbc_policy"),
        "tool_rmpbc_policy": policy.get("tool_rmpbc_policy"),
        "geometry_reconstruction_pipeline": trajectory_policy.get("pbc_pipeline"),
    }


def _provenance_parameters(provenance: Mapping[str, object]) -> Mapping[str, object]:
    parameters = provenance.get("parameters")
    return parameters if isinstance(parameters, Mapping) else {}


def _metric_trajectory_role(provenance: Mapping[str, object], parameters: Mapping[str, object]) -> str | None:
    policy = parameters.get("metric_pbc_policy")
    trajectory_policy = provenance.get("trajectory_policy")
    roles = [str(value).strip() for value in (
        parameters.get("trajectory_role"),
        policy.get("trajectory_role") if isinstance(policy, Mapping) else None,
        trajectory_policy.get("metric_trajectory_role")
        if isinstance(trajectory_policy, Mapping) else None,
    ) if value is not None and str(value).strip()]
    return roles[0] if roles and all(value == roles[0] for value in roles) else None


def _selection_semantics_for_pair(
    provenance: Mapping[str, object], parameters: Mapping[str, object],
) -> object | None:
    """Return stable, membership-bound identities for both measured groups."""

    def selection_identity(value: object) -> object | None:
        if not isinstance(value, Mapping) or value.get("status") != "VALID":
            return None
        semantic_type = str(value.get("semantic_type") or "").strip()
        membership = str(value.get("membership_sha256") or "").strip().lower()
        try:
            atom_count = int(value.get("atom_count"))
        except (TypeError, ValueError):
            return None
        if (
            not semantic_type or atom_count < 1 or len(membership) != 64
            or any(character not in "0123456789abcdef" for character in membership)
        ):
            return None
        roles = value.get("component_roles")
        component_ids = value.get("component_ids")
        return {
            "semantic_type": semantic_type,
            "atom_count": atom_count,
            "membership_sha256": membership,
            "component_ids": _without_ignored_local_fields(component_ids),
            "component_roles": _without_ignored_local_fields(roles),
        }

    objects = []
    for key in ("object_a", "object_b"):
        value = provenance.get(key)
        if not isinstance(value, Mapping) or not value.get("group") or not value.get("role"):
            return None
        identity = selection_identity(value.get("selection_identity"))
        if identity is None:
            return None
        objects.append({
            "group": _without_ignored_local_fields(value.get("group")),
            "role": value.get("role"),
            "selection_identity": identity,
        })
    selection = provenance.get("selection")
    selection_semantics = parameters.get("selection_semantics")
    measure = selection.get("measure") if isinstance(selection, Mapping) else None
    if measure is None or not str(selection_semantics or "").strip():
        return None
    return {
        "object_a": objects[0],
        "object_b": objects[1],
        "measure": _without_ignored_local_fields(measure),
        "declared": selection_semantics,
    }


def _distance_scientific_identity(provenance: Mapping[str, object]) -> object | None:
    """Return the complete identity of a distance observable.

    Distance values are only quantitatively comparable when the center/atom
    definition, selections, trajectory role, effective PBC policy and backend
    semantics are all evidenced.  Raw GROMACS version strings are deliberately
    excluded from this identity.
    """

    parameters = _provenance_parameters(provenance)
    policy = parameters.get("metric_pbc_policy")
    policy = policy if isinstance(policy, Mapping) else {}
    command = parameters.get("actual_command")
    command = command if isinstance(command, Mapping) else {}
    metric_text = " ".join(
        str(provenance.get("metric") or "").casefold()
        .replace("_", " ").replace("-", " ").split()
    )
    measurement_type = parameters.get("measurement_type") or parameters.get("distance_definition")
    if measurement_type is None:
        if "center of mass" in metric_text or "com" in metric_text:
            measurement_type = "center_of_mass_separation"
        elif "center of geometry" in metric_text or "cog" in metric_text:
            measurement_type = "center_of_geometry_separation"
        elif "minimum" in metric_text or "atom pair" in metric_text:
            measurement_type = "minimum_atom_pair_distance"
    if measurement_type is None:
        return None
    center_definition = parameters.get("center_definition")
    if center_definition is None:
        if str(measurement_type) == "center_of_mass_separation":
            center_definition = "center_of_mass"
        elif str(measurement_type) == "center_of_geometry_separation":
            center_definition = "center_of_geometry"
        elif str(measurement_type) == "minimum_atom_pair_distance":
            center_definition = "atom_pair"
    role = _metric_trajectory_role(provenance, parameters)
    measurement_pbc = (
        policy.get("measurement_pbc_policy")
        or parameters.get("measurement_pbc_policy")
        or parameters.get("measurement_pbc")
    )
    minimum_image = (
        policy.get("minimum_image_policy")
        or parameters.get("minimum_image_policy")
        or parameters.get("minimum_image_pbc")
    )
    rmpbc = (
        policy.get("tool_rmpbc_policy")
        or parameters.get("tool_rmpbc_policy")
        or parameters.get("rmpbc_ownership")
    )
    backend = (
        parameters.get("backend_semantic_family")
        or parameters.get("backend")
        or command.get("backend")
    )
    selection = _selection_semantics_for_pair(provenance, parameters)
    mass_weighting = (
        parameters.get("mass_weighting_semantics")
        or parameters.get("mass_weighting")
        or command.get("mass_weighting")
    )
    if mass_weighting is None:
        mass_weighting = "not_applicable" if center_definition != "center_of_mass" else None
    if any(value is None or value == "" for value in (
        role, center_definition, mass_weighting, measurement_pbc,
        minimum_image, rmpbc, backend, selection,
    )):
        return None
    if str(measurement_type) not in {
        "center_of_mass_separation", "center_of_geometry_separation",
        "atom_pair_distance", "minimum_atom_pair_distance",
    }:
        return None
    if str(center_definition) not in {
        "center_of_mass", "center_of_geometry", "atom", "atom_pair",
    }:
        return None
    return {
        "measurement_type": str(measurement_type),
        "trajectory_role": str(role),
        "selection": selection,
        "selection_semantics": parameters.get("selection_semantics"),
        "center_definition": center_definition,
        "mass_weighting_semantics": mass_weighting,
        "measurement_pbc_policy": measurement_pbc,
        "minimum_image_policy": minimum_image,
        "rmpbc_ownership": rmpbc,
        "backend_semantic_family": backend,
    }


def _hbond_scientific_identity(provenance: Mapping[str, object]) -> object | None:
    """Return the effective H-bond definition, independent of raw version."""

    parameters = _provenance_parameters(provenance)
    effective = parameters.get("effective_geometry")
    effective = effective if isinstance(effective, Mapping) else {}
    policy = parameters.get("metric_pbc_policy")
    policy = policy if isinstance(policy, Mapping) else {}
    command = parameters.get("actual_command")
    command = command if isinstance(command, Mapping) else {}
    backend_families = []
    for backend in (
        parameters.get("backend_semantic_family"), parameters.get("backend"),
        effective.get("backend"), command.get("backend"),
    ):
        if backend is None or not str(backend).strip():
            continue
        family = canonical_hbond_backend_family(backend)
        if family is None:
            return None
        backend_families.append(family)
    if not backend_families or any(
        family != backend_families[0] for family in backend_families[1:]
    ):
        return None
    backend_family = backend_families[0]

    def first(*keys: str) -> object:
        for key in keys:
            if key in parameters and parameters.get(key) is not None:
                return parameters.get(key)
            if key in effective and effective.get(key) is not None:
                return effective.get(key)
        return None

    distance_definition = first("distance_definition")
    distance_cutoff = first("distance_cutoff_nm")
    angle_definition = first("angle_definition")
    angle_cutoff = first("angle_cutoff_degrees")
    angle_convention = first("angle_convention")
    donor_elements = first("donor_elements")
    acceptor_elements = first("acceptor_elements")
    donor_rule = first("donor_rule")
    nitrogen_acceptors = first("nitrogen_acceptors")
    merge_policy = first("merge_policy")
    merge_pairs = first("merge_duplicate_donor_acceptor_pairs")
    if angle_definition is None and angle_convention is not None:
        angle_definition = str(angle_convention)
    if donor_elements is None and donor_rule is not None:
        donor_elements = ("topology-default", donor_rule)
    if acceptor_elements is None and nitrogen_acceptors is not None:
        acceptor_elements = ("nitrogen_acceptors", bool(nitrogen_acceptors))
    if merge_policy is None and merge_pairs is not None:
        merge_policy = "merge duplicate donor-acceptor pairs" if bool(merge_pairs) else "keep duplicate donor-acceptor pairs separate"
    role = _metric_trajectory_role(provenance, parameters)
    measurement_pbc = policy.get("measurement_pbc_policy") or parameters.get("measurement_pbc_policy")
    minimum_image = policy.get("minimum_image_policy") or parameters.get("minimum_image_policy")
    rmpbc = policy.get("tool_rmpbc_policy") or parameters.get("tool_rmpbc_policy")
    reconstruction_owner = policy.get("trajectory_reconstruction_owner") or parameters.get(
        "trajectory_reconstruction_owner"
    )
    molecule_reconstruction = policy.get("molecule_reconstruction_policy") or parameters.get(
        "molecule_reconstruction_policy"
    )
    selection = _selection_semantics_for_pair(provenance, parameters)
    if any(value is None or value == "" for value in (
        distance_definition, distance_cutoff, angle_definition, angle_cutoff,
        angle_convention, donor_elements, acceptor_elements, merge_policy,
        role, measurement_pbc, minimum_image, rmpbc, reconstruction_owner,
        molecule_reconstruction, selection,
    )):
        return None
    return {
        "backend_semantic_family": backend_family,
        "distance_definition": distance_definition,
        "distance_cutoff_nm": distance_cutoff,
        "angle_definition": angle_definition,
        "angle_cutoff_degrees": angle_cutoff,
        "angle_convention": angle_convention,
        "donor_elements": _without_ignored_local_fields(donor_elements),
        "acceptor_elements": _without_ignored_local_fields(acceptor_elements),
        "donor_rule": donor_rule,
        "nitrogen_acceptors": nitrogen_acceptors,
        "merge_policy": merge_policy,
        "selection": selection,
        "selection_semantics": parameters.get("selection_semantics"),
        "measurement_pbc_policy": measurement_pbc,
        "minimum_image_policy": minimum_image,
        "tool_rmpbc_policy": rmpbc,
        "trajectory_reconstruction_owner": reconstruction_owner,
        "molecule_reconstruction_policy": molecule_reconstruction,
        "trajectory_role": role,
    }


def _sasa_scientific_identity(provenance: Mapping[str, object]) -> object | None:
    parameters = provenance.get("parameters")
    if not isinstance(parameters, Mapping):
        return None
    surface = parameters.get("surface_definition")
    policy = parameters.get("metric_pbc_policy")
    if not isinstance(surface, Mapping) or not isinstance(policy, Mapping):
        return None
    if surface.get("status") != "VALID":
        return None
    observable_type = str(parameters.get("observable_type") or "")
    context = parameters.get("context")
    if context not in {"complex", "isolated_ligand"}:
        return None
    expected_role = "geometry" if context == "isolated_ligand" else "SASAAnalysisTrajectory"
    if policy.get("trajectory_role") != expected_role:
        return None
    component_map = surface.get("surface_components")
    if not isinstance(component_map, Mapping):
        return None
    surface_class = (
        "SASA_Surface" if context == "complex" and surface.get("surface_group") == "SASA_Surface"
        else "isolated_ligand" if (
            context == "isolated_ligand"
            and observable_type in {"", "isolated_ligand_sasa"}
            and surface.get("surface_group") == parameters.get("surface_selection")
            and parameters.get("surface_selection") == parameters.get("output_selection")
        ) else None
    )
    if surface_class is None:
        return None
    if (
        parameters.get("effective_probe_radius_nm") is None
        or parameters.get("effective_ndots") is None
        or policy.get("measurement_pbc_policy") != "enabled"
        or policy.get("minimum_image_policy") != "enabled"
    ):
        return None
    spatial = parameters.get("sasa_spatial_definition")
    spatial = spatial if isinstance(spatial, Mapping) else None
    if context == "complex" and (spatial is None or spatial.get("status") != "VALID"):
        return None
    if context == "complex" and (
        policy.get("trajectory_role") != "SASAAnalysisTrajectory"
        or spatial.get("trajectory_role") != "SASAAnalysisTrajectory"
    ):
        return None
    whole_details: Mapping[str, object] = {}
    if context == "isolated_ligand":
        whole = parameters.get("component_whole_definition")
        if not isinstance(whole, Mapping) or whole.get("status") != "SUCCESS":
            return None
        if isinstance(whole.get("details"), Mapping):
            whole_details = whole["details"]
    raw_assembly = spatial.get("assembly_policy") if spatial else {}
    assembly = raw_assembly if isinstance(raw_assembly, Mapping) else {}
    if context == "complex":
        machine_policy_values = [
            parameters.get("image_policy_id"),
            spatial.get("image_policy_id") if spatial else None,
            parameters.get("sasa_image_policy"),
            spatial.get("policy") if spatial else None,
            assembly.get("image_policy_id"),
        ]
        machine_policy_values = [
            str(value).strip() for value in machine_policy_values
            if value is not None and value != ""
        ]
        if not machine_policy_values or len(set(machine_policy_values)) != 1:
            return None
        image_policy_id = machine_policy_values[0]
        if image_policy_id != SASA_IMAGE_POLICY_ID:
            return None
        raw_component_references = [
            value for value in (
                parameters.get("component_image_reference"),
                spatial.get("component_image_reference"),
                assembly.get("component_image_reference"),
            )
            if value is not None
        ]
        if (
            not raw_component_references
            or any(not isinstance(value, Mapping) for value in raw_component_references)
        ):
            return None
        normalized_references = [
            _without_ignored_local_fields(value) for value in raw_component_references
        ]
        if any(value != normalized_references[0] for value in normalized_references[1:]):
            return None
        component_image_reference = normalized_references[0]
        if (
            component_image_reference.get("mode") != "center_of_geometry"
            or component_image_reference.get("version") is None
        ):
            return None
        assembly_records = [
            value for value in (parameters.get("assembly_policy"), spatial.get("assembly_policy"))
            if value is not None
        ]
        assembly_values: list[str] = []
        for value in assembly_records:
            if isinstance(value, Mapping):
                if value.get("status") not in {None, "SUPPORTED"}:
                    return None
                value = value.get("policy")
            if not isinstance(value, str) or not value.strip():
                return None
            assembly_values.append(value.strip())
        if not assembly_values or any(value != assembly_values[0] for value in assembly_values[1:]):
            return None
        assembly_policy = assembly_values[0]
        compactness_values = [
            value for value in (
                parameters.get("compactness_validation_policy"),
                spatial.get("compactness_validation_policy"),
            ) if value is not None
        ]
        if any(not isinstance(value, str) or not value.strip() for value in compactness_values):
            return None
        if any(value != compactness_values[0] for value in compactness_values[1:]):
            return None
        compactness_policy = compactness_values[0] if compactness_values else None
        if not isinstance(compactness_policy, str) or not compactness_policy.strip():
            return None
    else:
        # Isolated-ligand SASA runs on a whole Geometry component and does not
        # use the complex-context per-frame image assembly policy.
        image_policy_id = "NOT_APPLICABLE"
        component_image_reference = "NOT_APPLICABLE"
        assembly_policy = "NOT_APPLICABLE"
        compactness_policy = whole_details.get("definition_version")
    return {
        "context": context,
        "image_policy_id": image_policy_id,
        "component_image_reference": component_image_reference,
        "surface_group_class": surface_class,
        "surface_group": surface.get("surface_group"),
        "output_selection": parameters.get("output_selection"),
        "surface_component_classes": sorted(str(name) for name in component_map),
        "probe_radius_nm": parameters.get("effective_probe_radius_nm"),
        "ndots": parameters.get("effective_ndots"),
        "trajectory_role": policy.get("trajectory_role"),
        "measurement_pbc_policy": policy.get("measurement_pbc_policy"),
        "minimum_image_policy": policy.get("minimum_image_policy"),
        "tool_rmpbc_policy": policy.get("tool_rmpbc_policy"),
        "spatial_role": spatial.get("trajectory_role") if spatial else None,
        "assembly_policy": assembly_policy,
        "compactness_validation_policy": compactness_policy,
        "whole_definition_version": whole_details.get("definition_version"),
    }


def _sampling_identity(provenance: Mapping[str, object], series: NumericSeries) -> object:
    parameters = provenance.get("parameters")
    sampling: dict[str, object] = {}
    if isinstance(parameters, Mapping):
        for key, value in parameters.items():
            normalized = str(key).casefold()
            if any(token in normalized for token in ("dt", "time", "sampling", "stride", "frame")):
                sampling[str(key)] = value
    if isinstance(provenance.get("time_window_ns"), Mapping):
        sampling["time_window_ns"] = _without_ignored_local_fields(provenance["time_window_ns"])
    elif provenance.get("time_window_ns") is not None:
        sampling["time_window_ns"] = provenance.get("time_window_ns")
    finite_x = tuple(float(value) for value in series.x if math.isfinite(float(value)))
    sampling["x_grid"] = _x_grid_summary(finite_x, series.x_unit)
    return _without_ignored_local_fields(sampling)


def _x_grid_summary(finite_x: Sequence[float], unit: str) -> dict[str, object]:
    summary: dict[str, object] = {
        "semantic": _x_semantic(unit),
        "unit": unit,
        "finite_count": len(finite_x),
    }
    if finite_x:
        summary["start"] = round(float(finite_x[0]), 12)
        summary["end"] = round(float(finite_x[-1]), 12)
    if len(finite_x) >= 2:
        intervals = tuple(
            round(float(finite_x[index] - finite_x[index - 1]), 12)
            for index in range(1, len(finite_x))
        )
        summary["intervals"] = list(intervals) if len(intervals) <= 20 else {
            "count": len(intervals),
            "first": intervals[0],
            "last": intervals[-1],
            "min": min(intervals),
            "max": max(intervals),
            "unique": sorted(set(intervals)),
        }
    return summary


def _execution_mode(provenance: Mapping[str, object]) -> str | None:
    parameters = provenance.get("parameters")
    if not isinstance(parameters, Mapping):
        return None
    value = parameters.get("execution_mode")
    return str(value) if value is not None else None


def _x_semantic(label: str) -> str:
    text = str(label or "").casefold()
    if "time" in text or "picosecond" in text or "nanosecond" in text or _has_unit_token(text, "ps") or _has_unit_token(text, "ns"):
        return "time"
    if "residue" in text:
        return "residue"
    if "atom" in text:
        return "atom"
    if "frame" in text:
        return "frame"
    return "unknown"


def _results_by_metric(results: Sequence[ComparisonResult]) -> dict[str, list[dict[str, object]]]:
    grouped: dict[str, list[dict[str, object]]] = {}
    for result in results:
        grouped.setdefault(result.key.identity, []).append(_result_payload(result))
    return dict(sorted(grouped.items()))


def _result_payload(result: ComparisonResult) -> dict[str, object]:
    return {
        "metric": result.key.metric,
        "target": result.key.target,
        "output_kind": result.key.output_kind,
        "unit": result.key.unit,
        "reference_dataset": result.reference_dataset_id,
        "comparator_dataset": result.comparator_dataset_id,
        "reference_mean": result.reference_mean,
        "comparator_mean": result.comparator_mean,
        "difference": result.difference,
        "percentage_change": result.percentage_change,
        "reference_sd": result.reference_sd,
        "comparator_sd": result.comparator_sd,
        "reference_median": result.reference_median,
        "comparator_median": result.comparator_median,
        "ci95_reference": result.ci95_reference,
        "ci95_comparator": result.ci95_comparator,
        "status": result.status,
        "warning": result.warning,
        "metadata": result.metadata,
    }


def _result_metadata(
    request: ComparisonRequest,
    reference: SeriesSource | None,
    comparator: SeriesSource | None,
    *,
    alignment_status: str,
    alignment_reason: str | None,
    bootstrap_status: str,
    bootstrap_reason: str | None,
    sampling_status: str,
    root: Path,
) -> dict[str, object]:
    reference_provenance = _portable_value(reference.provenance, root) if reference else {}
    comparator_provenance = _portable_value(comparator.provenance, root) if comparator else {}
    reference_sampling = (
        _portable_value(_sampling_identity(reference.provenance, reference.series), root)
        if reference
        else {}
    )
    comparator_sampling = (
        _portable_value(_sampling_identity(comparator.provenance, comparator.series), root)
        if comparator
        else {}
    )
    return {
        "plot_style": {"system_colors": {dataset_id: color.upper() for dataset_id, color in request.system_colors}},
        "provenance": {
            "reference": reference_provenance,
            "comparator": comparator_provenance,
        },
        "reference_provenance": reference_provenance,
        "comparator_provenance": comparator_provenance,
        "sampling": {
            "status": sampling_status,
            "reference": reference_sampling,
            "comparator": comparator_sampling,
            "reason": alignment_reason,
        },
        "alignment": {
            "status": alignment_status,
            "reason": alignment_reason,
        },
        "bootstrap": _bootstrap_metadata(
            request,
            bootstrap_status,
            bootstrap_reason,
            None,
            None,
        ),
        "reference_statistics": {"status": "not_executed", "reason": bootstrap_reason},
        "comparator_statistics": {"status": "not_executed", "reason": bootstrap_reason},
        "warnings": [alignment_reason] if alignment_reason else [],
    }


def _bootstrap_metadata(
    request: ComparisonRequest,
    status: str,
    reason: str | None,
    reference_stats: SeriesStatistics | None,
    comparator_stats: SeriesStatistics | None,
) -> dict[str, object]:
    metadata: dict[str, object] = {
        "status": status,
        "reason": reason,
        "seed": request.bootstrap_seed,
        "replicates": request.bootstrap_replicates,
        "requested_block_length": request.block_length,
    }
    if reference_stats is not None:
        metadata["reference"] = {
            "status": reference_stats.status,
            "ci95": reference_stats.ci95,
            "effective_block_length": reference_stats.metadata.get("block_length"),
            "ci_method": reference_stats.metadata.get("ci_method"),
            "block_length_selection_method": reference_stats.metadata.get(
                "block_length_selection_method"
            ),
            "estimated_correlation_time": reference_stats.metadata.get(
                "estimated_correlation_time"
            ),
        }
    if comparator_stats is not None:
        metadata["comparator"] = {
            "status": comparator_stats.status,
            "ci95": comparator_stats.ci95,
            "effective_block_length": comparator_stats.metadata.get("block_length"),
            "ci_method": comparator_stats.metadata.get("ci_method"),
            "block_length_selection_method": comparator_stats.metadata.get(
                "block_length_selection_method"
            ),
            "estimated_correlation_time": comparator_stats.metadata.get(
                "estimated_correlation_time"
            ),
        }
    return metadata


def _csv_number(value: float | None) -> str:
    if value is None:
        return ""
    if not math.isfinite(float(value)):
        return ""
    return repr(float(value))


def _csv_ci(value: tuple[float, float] | None) -> str:
    if value is None:
        return ""
    return json.dumps([float(value[0]), float(value[1])], separators=(",", ":"))


def _atomic_write_text(path: Path, text: str, *, before_replace: Callable[[], None] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _portable_path(path: Path | None, root: Path) -> str:
    if path is None:
        return ""
    candidate = Path(path)
    try:
        relative = candidate.resolve(strict=False).relative_to(root.resolve(strict=False))
    except ValueError:
        return candidate.name
    text = relative.as_posix()
    return text if text else "."


def _portable_value(value: object, root: Path | None = None) -> object:
    if isinstance(value, Mapping):
        return {str(key): _portable_value(item, root) for key, item in value.items()}
    if isinstance(value, Path):
        return _portable_path(value, root or Path.cwd())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [_portable_value(item, root) for item in value]
    if isinstance(value, str):
        return _portable_string(value, root)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value


def _portable_string(text: str, root: Path | None = None) -> str:
    if not text:
        return text
    if root is not None:
        root_text = str(root.resolve(strict=False))
        for needle in (root_text, root_text.replace("\\", "/")):
            text = text.replace(needle, ".")
    path = Path(text)
    if path.is_absolute():
        return _portable_path(path, root or path.parent)

    def replace_absolute(match: re.Match[str]) -> str:
        return Path(match.group(0)).name

    return re.sub(r"[A-Za-z]:[\\/][^\s,;\"']+", replace_absolute, text)


def _join_warnings(warnings: Sequence[object]) -> str | None:
    parts = [str(warning) for warning in warnings if warning]
    if not parts:
        return None
    return "; ".join(dict.fromkeys(parts))


def discover_dataset_results(
    request: ComparisonRequest,
    datasets: Mapping[str, ComparisonDatasetResult],
) -> tuple[ComparisonDatasetResult, ...]:
    """Return the succeeded reference followed by requested comparators."""
    request.validate()
    ordered_ids = (request.reference_dataset_id, *request.comparator_dataset_ids)
    results: list[ComparisonDatasetResult] = []
    for dataset_id in ordered_ids:
        try:
            result = datasets[dataset_id]
        except KeyError as exc:
            raise ValueError(f"dataset not found: {dataset_id}") from exc
        status = getattr(result.status, "value", result.status)
        if str(status).casefold() != BatchItemStatus.SUCCEEDED.value:
            raise ValueError(f"dataset must be succeeded before comparison: {dataset_id}")
        results.append(result)
    return tuple(results)


def comparison_output_lock(root: Path):
    return _file_lock(_safe_path(root.absolute(), ".comparison.lock"), timeout=0)


def verify_comparison_dataset(dataset: ComparisonDatasetResult) -> _VerifiedPublication:
    """Verify the publication and any explicitly selected numerical snapshot."""
    if _dataset_status(dataset) != BatchItemStatus.SUCCEEDED.value:
        raise ValueError(f"dataset must be succeeded before comparison: {dataset.dataset_id}")
    manifest, snapshot = _verified_publication(dataset.output_dir)
    _check_requested_comparison_snapshot(dataset, snapshot)
    return manifest, snapshot


def _check_requested_comparison_snapshot(dataset: ComparisonDatasetResult, snapshot) -> None:
    if dataset.result_snapshot_path is not None:
        path, warning = _safe_output_path(Path(dataset.output_dir), str(dataset.result_snapshot_path))
        if warning or path is None:
            raise ValueError(warning or "Invalid result snapshot path")
        if load_frozen_registry(path, snapshot.run_id, snapshot.execution_id) != snapshot:
            raise ValueError("Requested snapshot differs from current publication")


def discover_metric_sources(
    dataset: ComparisonDatasetResult,
    metrics: Sequence[str],
    *,
    publication: _VerifiedPublication | None = None,
) -> dict[MetricSeriesKey, SeriesSource]:
    """Load only registered series from the current verified numerical snapshot."""
    output_root = Path(dataset.output_dir)
    if publication is None:
        loaded = load_snapshot_or_legacy(output_root)
        if loaded.status is AnalysisStatus.INVALID or loaded.snapshot is None:
            reason = loaded.failure.message if loaded.failure else "trusted snapshot is unavailable"
            return _summary_diagnostics(output_root, metrics, "invalid", reason)
        if loaded.status is AnalysisStatus.LEGACY_UNVERIFIED:
            return _summary_diagnostics(output_root, metrics, "legacy_unverified", _LEGACY_COMPARISON_WARNING)
    try:
        if publication is None:
            manifest, snapshot = _verified_publication(output_root)
            if snapshot != loaded.snapshot:
                raise ValueError("Current comparison snapshot changed during discovery")
            _check_requested_comparison_snapshot(dataset, snapshot)
        else:
            gate = publication_gate_before(output_root)
            manifest, snapshot = publication
        # Production snapshots retain normalized figure metadata. Only the
        # verified, registered current summary may supplement the original
        # selection/fit/parameters; it never discovers numerical sources.
        summary_provenance = {}
        summary_record = next((record for record in manifest.artifacts
                               if record.analysis_id == "publication_control"
                               and record.relative_path == "analysis_summary.json"), None)
        if summary_record is not None:
            summary = json.loads(_read_registered_bytes(output_root, summary_record).decode("utf-8"))
            identity = {key: getattr(snapshot, key) for key in
                        ("run_id", "execution_id", "result_set_digest")}
            if (not isinstance(summary, Mapping) or summary.get("trust_snapshot") != identity
                    or summary.get("result_set_digest") != snapshot.result_set_digest):
                raise ValueError("Consumed summary identity differs from current publication")
            if isinstance(summary, Mapping) and isinstance(summary.get("provenance"), Mapping):
                summary_provenance = resolve_metadata_references(summary["provenance"], summary)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if publication is not None:
            raise
        return _summary_diagnostics(output_root, metrics, "invalid", str(exc))

    requested = {_normalize_metric(metric) for metric in metrics if metric}
    records = {record.artifact_id: record for record in manifest.artifacts}
    sources: dict[MetricSeriesKey, SeriesSource] = {}
    for result in snapshot.results:
        metric, output_kind = _CANONICAL_COMPARISON_METRICS.get(
            result.analysis_id, (_normalize_metric(result.analysis_id), None)
        )
        if metric not in requested:
            continue
        try:
            resolved_details = resolve_result_details(result.details)
        except MetadataReferenceError as exc:
            if publication is not None:
                raise
            return _summary_diagnostics(output_root, metrics, "invalid", str(exc))
        evidence = resolved_details.get("figure_analyses_by_source", {})
        series_records = [records[artifact_id] for artifact_id in result.artifacts
                          if Path(records[artifact_id].relative_path).suffix.lower() == ".xvg"]
        for record in series_records or [None]:
            analysis = {}
            if record is not None and isinstance(evidence, Mapping):
                # Older snapshots serialized this relative key with native separators.
                analysis = next((value for path, value in evidence.items()
                                 if Path(path).as_posix() == record.relative_path), {})
            if not isinstance(analysis, Mapping):
                analysis = {}
            trace = analysis.get("provenance", {})
            if not isinstance(trace, Mapping):
                trace = {}
            if record is not None and not trace:
                trace, found = _provenance_for_output(
                    record.relative_path,
                    {"analysis": metric, "target": result.object_id},
                    summary_provenance, output_root,
                )
                if not found:
                    trace = {}
            if not trace.get("unit"):
                metadata = analysis.get("figure_metadata", {})
                if isinstance(metadata, Mapping):
                    units = metadata.get("units", {})
                    trace = {
                        "metric": result.method or result.analysis_id,
                        "unit": units.get("y") if isinstance(units, Mapping) else None,
                        "selection": metadata.get("selections"),
                        "fit": metadata.get("reference"),
                        "object_a": metadata.get("object_a"),
                        "object_b": metadata.get("object_b"),
                        "time_window_ns": metadata.get("time_range"),
                        **trace,
                    }
            warnings = [warning.to_dict() for warning in result.warnings]
            provenance = {
                **trace,
                "analysis": metric,
                "target": result.object_id,
                "run_id": result.run_id,
                "execution_id": result.execution_id,
                "result_key": result.key,
                "artifact_id": record.artifact_id if record else None,
                "artifact_sha256": record.sha256 if record else None,
                "metric": trace.get("metric") or result.method or result.analysis_id,
                "metric_definition": trace.get("metric") or result.method or result.analysis_id,
                "analysis_definition_digest": result.analysis_definition_digest,
                "unit": trace.get("unit"),
                "warnings": warnings,
                "trust_status": result.status.value,
                "capability_status": result.details.get("capability_status"),
                "capability_reason": result.details.get("capability_reason"),
                "frame_count": result.details.get("frame_count"),
                "temporal_semantics": result.details.get("temporal_semantics"),
            }
            key = MetricSeriesKey(metric, _target_from_provenance(provenance, result.object_id, metric),
                                  output_kind, str(trace["unit"]) if trace.get("unit") is not None else None)
            key = _unique_key(sources, key)
            path = output_root / (record.relative_path if record else "results/analysis_results.json")
            if not result.allows_scientific_interpretation:
                reason = result.failure.message if result.failure else _join_warnings(
                    warning.message for warning in result.warnings
                ) or f"Recorded result status is {result.status.value}"
                sources[key] = _diagnostic_source(key, path, result.status.value.lower(), reason, provenance)
                continue
            if record is None:
                sources[key] = _diagnostic_source(
                    key, path, "unavailable", "Result has no registered numeric-series artifact", provenance)
                continue
            try:
                content = _read_registered_bytes(output_root, record)
            except (OSError, ValueError) as exc:
                if publication is not None:
                    raise
                return _summary_diagnostics(output_root, metrics, "invalid", str(exc))
            try:
                series = _numeric_series(read_xvg_text(content.decode("utf-8", errors="replace"), source=path))
            except (OSError, ValueError, TypeError, IndexError) as exc:
                sources[key] = _diagnostic_source(key, path, "invalid", f"invalid XVG: {exc}", provenance)
                continue
            sources[key] = SeriesSource(key, path, {**provenance, "status": "ok"}, series)
    try:
        current = ArtifactManifest.from_dict(json.loads(
            _read_stable_bytes(output_root, "manifest/artifact_manifest.json").decode("utf-8")))
        if current != manifest:
            raise ValueError("Current comparison publication changed while consuming sources")
        if publication is not None:
            publication_gate_after(output_root, gate, manifest)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if publication is not None:
            raise
        return _summary_diagnostics(output_root, metrics, "invalid", str(exc))
    return dict(sorted(sources.items(), key=lambda item: item[0].identity))


def _read_stable_bytes(root: Path, relative: str) -> bytes:
    """Read once, rejecting links and observed path/file identity changes."""
    root = Path(root).absolute()
    path = _safe_path(root, relative)
    before = path.stat()
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        content = stream.read()
        after = os.fstat(stream.fileno())
    final = _safe_path(root, relative).stat()
    identity = lambda info: (
        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
    )
    if (not all(stat.S_ISREG(info.st_mode) for info in (before, opened, after, final))
            or any(identity(info) != identity(before) for info in (opened, after, final))):
        raise ValueError(f"Comparison source changed during read: {relative}")
    return content


def _read_registered_bytes(root: Path, record) -> bytes:
    """Bind the exact parser input buffer to the registered size and SHA-256."""
    content = _read_stable_bytes(root, record.relative_path)
    if (len(content), hashlib.sha256(content).hexdigest()) != (record.size, record.sha256):
        raise ValueError(f"Consumed artifact size/hash mismatch: {record.relative_path}")
    return content


def align_time_series(reference: NumericSeries, comparator: NumericSeries) -> AlignedSeries:
    """Align two time series on finite reference points in the common time window."""

    reference_prepared = _prepare_time_series(reference, "reference")
    comparator_prepared = _prepare_time_series(comparator, "comparator")
    metadata: dict[str, object] = {
        "alignment": "time",
        "grid_source": "reference",
        "interpolation": "linear_by_time",
        "reference_time_unit": reference_prepared.get("unit"),
        "comparator_time_unit": comparator_prepared.get("unit"),
        "dropped_count_reference": reference_prepared.get("dropped_count", 0),
        "dropped_count_comparator": comparator_prepared.get("dropped_count", 0),
    }
    for prepared in (reference_prepared, comparator_prepared):
        if prepared["status"] != "ok":
            return _invalid_alignment(str(prepared["warning"]), metadata)

    reference_pairs = reference_prepared["pairs"]
    comparator_pairs = comparator_prepared["pairs"]
    if not isinstance(reference_pairs, tuple) or not isinstance(comparator_pairs, tuple):
        return _invalid_alignment("invalid prepared series", metadata)
    common_start = max(reference_pairs[0][0], comparator_pairs[0][0])
    common_end = min(reference_pairs[-1][0], comparator_pairs[-1][0])
    metadata["common_window_ns"] = (common_start, common_end)
    if common_start > common_end:
        return _invalid_alignment("no common time window", metadata)

    grid_pairs = tuple(
        (time, value)
        for time, value in reference_pairs
        if common_start <= time <= common_end
    )
    if not grid_pairs:
        return _invalid_alignment("no finite reference time points in common time window", metadata)

    time_ns = tuple(time for time, _ in grid_pairs)
    reference_values = tuple(value for _, value in grid_pairs)
    interpolated: list[float] = []
    right = 0
    # Both grids are strictly increasing, and each query is inside the shared
    # window. Keep the right bracket from the previous query.
    for time in time_ns:
        while comparator_pairs[right][0] < time:
            right += 1
        right_time, right_value = comparator_pairs[right]
        if time == right_time:
            interpolated.append(right_value)
        else:
            left_time, left_value = comparator_pairs[right - 1]
            fraction = (time - left_time) / (right_time - left_time)
            interpolated.append(left_value + fraction * (right_value - left_value))
    comparator_aligned = tuple(interpolated)
    difference = tuple(
        comparator_value - reference_value
        for reference_value, comparator_value in zip(reference_values, comparator_aligned)
    )
    return AlignedSeries(
        time_ns=time_ns,
        reference_values=reference_values,
        comparator_values=comparator_aligned,
        difference_values=difference,
        metadata={**metadata, "status": "ok", "warning": None, "aligned_count": len(time_ns)},
    )


def compare_series(
    reference: NumericSeries,
    comparator: NumericSeries,
    *,
    seed: int,
    replicates: int,
    block_length: int | None,
) -> tuple[SeriesStatistics, SeriesStatistics, AlignedSeries]:
    """Return native descriptive statistics and a time-aligned difference curve."""

    aligned = align_time_series(reference, comparator)
    reference_stats = _series_statistics(reference.y, seed=seed, replicates=replicates, block_length=block_length)
    comparator_stats = _series_statistics(comparator.y, seed=seed + 1, replicates=replicates, block_length=block_length)
    percentage, percentage_warning = _percentage_change(reference_stats.mean, comparator_stats.mean, reference.y)
    if percentage_warning:
        comparator_stats = _with_stats_warning(comparator_stats, percentage_warning)
    comparator_stats = _with_stats_metadata(
        comparator_stats,
        {"percentage_change": percentage, "percentage_change_warning": percentage_warning},
    )
    return reference_stats, comparator_stats, aligned


def compare_rmsf(
    reference: NumericSeries,
    comparator: NumericSeries,
    *,
    seed: int,
    replicates: int,
    block_length: int | None,
) -> tuple[SeriesStatistics, SeriesStatistics, AlignedSeries]:
    """Compare RMSF values only when residue/atom grids match exactly."""

    reference_stats = _series_statistics(reference.y, seed=seed, replicates=replicates, block_length=block_length)
    comparator_stats = _series_statistics(comparator.y, seed=seed + 1, replicates=replicates, block_length=block_length)
    percentage, percentage_warning = _percentage_change(reference_stats.mean, comparator_stats.mean, reference.y)
    if percentage_warning:
        comparator_stats = _with_stats_warning(comparator_stats, percentage_warning)
    comparator_stats = _with_stats_metadata(
        comparator_stats,
        {"percentage_change": percentage, "percentage_change_warning": percentage_warning},
    )

    reference_grid_status = _validate_rmsf_raw_grid(reference, "reference")
    comparator_grid_status = _validate_rmsf_raw_grid(comparator, "comparator")
    reference_pairs, reference_dropped = _finite_xy_pairs(reference)
    comparator_pairs, comparator_dropped = _finite_xy_pairs(comparator)
    metadata = {
        "alignment": "rmsf_exact_grid",
        "grid_source": "residue_or_atom",
        "dropped_count_reference": reference_dropped,
        "dropped_count_comparator": comparator_dropped,
    }
    for grid_status in (reference_grid_status, comparator_grid_status):
        if grid_status["status"] != "ok":
            warning = str(grid_status["warning"])
            incompatible_stats = _with_stats_status(comparator_stats, "incompatible", warning)
            aligned = AlignedSeries(
                time_ns=(),
                reference_values=(),
                comparator_values=(),
                difference_values=(),
                metadata={**metadata, "status": "incompatible", "warning": warning},
            )
            return reference_stats, incompatible_stats, aligned
    raw_reference_grid = tuple(float(value) for value in reference.x)
    raw_comparator_grid = tuple(float(value) for value in comparator.x)
    if raw_reference_grid != raw_comparator_grid:
        warning = "RMSF x grids must be exactly equal in length and values"
        incompatible_stats = _with_stats_status(comparator_stats, "incompatible", warning)
        aligned = AlignedSeries(
            time_ns=(),
            reference_values=(),
            comparator_values=(),
            difference_values=(),
            metadata={**metadata, "status": "incompatible", "warning": warning},
        )
        return reference_stats, incompatible_stats, aligned
    if len(reference_pairs) < 2 or len(comparator_pairs) < 2:
        aligned = _invalid_alignment("fewer than two finite RMSF points", metadata)
        return reference_stats, comparator_stats, aligned
    reference_grid = tuple(x for x, _ in reference_pairs)
    comparator_grid = tuple(x for x, _ in comparator_pairs)
    if len(reference_grid) != len(comparator_grid) or reference_grid != comparator_grid:
        warning = "RMSF x grids must be exactly equal in length and values"
        incompatible_stats = _with_stats_status(comparator_stats, "incompatible", warning)
        aligned = AlignedSeries(
            time_ns=(),
            reference_values=(),
            comparator_values=(),
            difference_values=(),
            metadata={**metadata, "status": "incompatible", "warning": warning},
        )
        return reference_stats, incompatible_stats, aligned
    reference_values = tuple(value for _, value in reference_pairs)
    comparator_values = tuple(value for _, value in comparator_pairs)
    difference = tuple(
        comparator_value - reference_value
        for reference_value, comparator_value in zip(reference_values, comparator_values)
    )
    aligned = AlignedSeries(
        time_ns=reference_grid,
        reference_values=reference_values,
        comparator_values=comparator_values,
        difference_values=difference,
        metadata={**metadata, "status": "ok", "warning": None, "aligned_count": len(reference_grid)},
    )
    return reference_stats, comparator_stats, aligned


def _normalize_metric(value: object) -> str:
    metric = str(value or "").strip().casefold()
    return {"rg": "gyration", "radius_of_gyration": "gyration"}.get(metric, metric)


def _summary_diagnostics(
    output_root: Path,
    metrics: Sequence[str],
    status: str,
    warning: str,
) -> dict[MetricSeriesKey, SeriesSource]:
    sources: dict[MetricSeriesKey, SeriesSource] = {}
    for raw_metric in metrics:
        metric = _normalize_metric(raw_metric)
        key = MetricSeriesKey(metric, status)
        sources[key] = _diagnostic_source(key, output_root / "analysis_summary.json", status, warning)
    return dict(sorted(sources.items(), key=lambda item: item[0].identity))


def _diagnostic_source(
    key: MetricSeriesKey,
    path: Path,
    status: str,
    warning: str,
    provenance: Mapping[str, object] | None = None,
) -> SeriesSource:
    payload = dict(provenance or {})
    for name in ("run_id", "execution_id", "result_key", "artifact_id",
                 "artifact_sha256", "metric_definition", "unit"):
        payload.setdefault(name, None)
    payload.setdefault("warnings", [])
    payload.update({"status": status, "warning": warning})
    return SeriesSource(
        key=key,
        path=Path(path),
        provenance=payload,
        series=NumericSeries((), (), "", ""),
    )


def _provenance_for_output(
    raw_output: str,
    outcome: Mapping[str, object],
    provenance_by_path: Mapping[object, object],
    output_root: Path,
) -> tuple[dict[str, object], bool]:
    candidates = [raw_output]
    raw_path = Path(raw_output)
    candidates.append(str(raw_path))
    if not raw_path.is_absolute():
        candidates.append(str(output_root / raw_path))
        candidates.append(str((output_root / raw_path).resolve(strict=False)))
    else:
        candidates.append(str(raw_path.resolve(strict=False)))
    for candidate in candidates:
        value = provenance_by_path.get(candidate)
        if isinstance(value, Mapping) and value:
            return _preferred_provenance(value, outcome), True
    value = outcome.get("provenance")
    if isinstance(value, Mapping):
        return _preferred_provenance(value, outcome), False
    return _fallback_provenance(outcome, raw_output), False


def _preferred_provenance(
    provenance: Mapping[str, object],
    outcome: Mapping[str, object],
) -> dict[str, object]:
    preferred = {
        key: provenance[key]
        for key in (
            "analysis",
            "target",
            "unit",
            "metric",
            "selection",
            "fit",
            "parameters",
            "object_a",
            "object_b",
            "reference",
            "time_window_ns",
        )
        if key in provenance
    }
    preferred.setdefault("analysis", outcome.get("analysis"))
    preferred.setdefault("target", outcome.get("target"))
    return preferred


def _fallback_provenance(outcome: Mapping[str, object], raw_output: str) -> dict[str, object]:
    analysis = _normalize_metric(outcome.get("analysis"))
    target = str(outcome.get("target") or Path(raw_output).stem)
    if analysis in {"rmsd", "rmsf", "gyration", "sasa"}:
        return {
            "analysis": analysis,
            "target": target,
            "metric": analysis,
            "unit": None,
            "selection": {},
            "fit": {},
            "parameters": {"provenance_fallback": "known_basic_target"},
        }
    return {
        "analysis": analysis,
        "target": target,
        "parameters": {"provenance_fallback": "missing"},
    }


def _prepare_time_series(series: NumericSeries, role: str) -> dict[str, object]:
    unit = _time_unit(series.x_unit)
    if unit is None:
        return {
            "status": "invalid",
            "warning": f"{role} has unknown time unit: {series.x_unit or 'empty'}",
            "unit": None,
            "dropped_count": 0,
            "pairs": (),
        }
    if len(series.x) != len(series.y):
        return {
            "status": "invalid",
            "warning": f"{role} x and y lengths differ",
            "unit": unit,
            "dropped_count": 0,
            "pairs": (),
        }
    if not series.x:
        return {
            "status": "invalid",
            "warning": f"{role} data is empty",
            "unit": unit,
            "dropped_count": 0,
            "pairs": (),
        }
    try:
        segments = split_nonmonotonic_x(series.x, series.y)
    except ValueError as exc:
        return {
            "status": "invalid",
            "warning": f"{role} invalid series: {exc}",
            "unit": unit,
            "dropped_count": 0,
            "pairs": (),
        }
    if len(segments) != 1:
        return {
            "status": "invalid",
            "warning": f"{role} x values must form exactly one strict-increasing segment",
            "unit": unit,
            "dropped_count": 0,
            "pairs": (),
        }

    scale = 0.001 if unit == "ps" else 1.0
    pairs: list[tuple[float, float]] = []
    dropped = 0
    for raw_x, raw_y in zip(series.x, series.y):
        x_value = float(raw_x)
        y_value = float(raw_y)
        if not math.isfinite(x_value) or not math.isfinite(y_value):
            dropped += 1
            continue
        pairs.append((x_value * scale, y_value))
    if not pairs:
        return {
            "status": "invalid",
            "warning": f"{role} has no finite data",
            "unit": unit,
            "dropped_count": dropped,
            "pairs": (),
        }
    if len(pairs) < 2:
        return {
            "status": "invalid",
            "warning": f"{role} has fewer than two finite points",
            "unit": unit,
            "dropped_count": dropped,
            "pairs": tuple(pairs),
        }
    if any(pairs[index][0] <= pairs[index - 1][0] for index in range(1, len(pairs))):
        return {
            "status": "invalid",
            "warning": f"{role} finite x values must remain strict-increasing",
            "unit": unit,
            "dropped_count": dropped,
            "pairs": tuple(pairs),
        }
    return {
        "status": "ok",
        "warning": None,
        "unit": unit,
        "dropped_count": dropped,
        "pairs": tuple(pairs),
    }


def _time_unit(label: str) -> str | None:
    text = str(label or "").casefold()
    if "picosecond" in text or _has_unit_token(text, "ps"):
        return "ps"
    if "nanosecond" in text or _has_unit_token(text, "ns"):
        return "ns"
    return None


def _has_unit_token(text: str, token: str) -> bool:
    separators = " \t\r\n()[]{}_/,-"
    padded = f" {text} "
    return any(
        padded[index - 1] in separators and padded[index + len(token)] in separators
        for index in _find_all(padded, token)
    )


def _find_all(text: str, needle: str) -> tuple[int, ...]:
    positions: list[int] = []
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return tuple(positions)
        positions.append(index)
        start = index + len(needle)


def _series_statistics(
    raw_values: Sequence[float],
    *,
    seed: int,
    replicates: int,
    block_length: int | None,
) -> SeriesStatistics:
    values, dropped = _finite_values(raw_values)
    metadata: dict[str, object] = {
        "seed": seed,
        "replicates": replicates,
        "block_length": None,
        # Blocks are sampled with circular wrap-around below. Keep the method
        # name scientifically literal; it is not a non-circular moving-block
        # bootstrap.
        "ci_method": "circular_block_bootstrap_mean",
        "block_length_selection_method": (
            "user-specified" if block_length is not None
            else "integrated_autocorrelation_time_with_bounded_preset"
        ),
        "estimated_correlation_time": None,
        "interpretation_scope": "descriptive statistics only; no biological significance claim",
    }
    if len(values) < 2:
        return SeriesStatistics(
            mean=statistics.fmean(values) if values else None,
            standard_deviation=None,
            median=statistics.median(values) if values else None,
            ci95=None,
            valid_count=len(values),
            dropped_count=dropped,
            warning="fewer than two finite points remain",
            status="invalid",
            metadata=metadata,
        )
    effective_block, correlation_time = _effective_block_length(
        len(values), block_length, values
    )
    metadata["block_length"] = effective_block
    metadata["estimated_correlation_time"] = correlation_time
    ci95 = _circular_block_bootstrap_ci(values, seed=seed, replicates=replicates, block_length=effective_block)
    return SeriesStatistics(
        mean=statistics.fmean(values),
        standard_deviation=statistics.stdev(values),
        median=statistics.median(values),
        ci95=ci95,
        valid_count=len(values),
        dropped_count=dropped,
        warning=None if replicates > 0 else "bootstrap replicates must be positive",
        status="ok" if replicates > 0 else "invalid",
        metadata=metadata,
    )


def _finite_values(raw_values: Sequence[float]) -> tuple[tuple[float, ...], int]:
    values: list[float] = []
    dropped = 0
    for raw in raw_values:
        value = float(raw)
        if math.isfinite(value):
            values.append(value)
        else:
            dropped += 1
    return tuple(values), dropped


def _finite_xy_pairs(series: NumericSeries) -> tuple[tuple[tuple[float, float], ...], int]:
    pairs: list[tuple[float, float]] = []
    dropped = 0
    for raw_x, raw_y in zip(series.x, series.y):
        x_value = float(raw_x)
        y_value = float(raw_y)
        if math.isfinite(x_value) and math.isfinite(y_value):
            pairs.append((x_value, y_value))
        else:
            dropped += 1
    dropped += abs(len(series.x) - len(series.y))
    return tuple(pairs), dropped


def _validate_rmsf_raw_grid(series: NumericSeries, role: str) -> dict[str, str]:
    if len(series.x) != len(series.y):
        return {
            "status": "incompatible",
            "warning": f"{role} RMSF x and y lengths differ before filtering",
        }
    if not series.x:
        return {"status": "incompatible", "warning": f"{role} RMSF grid is empty"}
    for raw_x in series.x:
        if not math.isfinite(float(raw_x)):
            return {
                "status": "incompatible",
                "warning": f"{role} RMSF x grid contains non-finite values before filtering",
            }
    return {"status": "ok", "warning": ""}


def _effective_block_length(
    n: int,
    block_length: int | None,
    values: Sequence[float] | None = None,
) -> tuple[int, float | None]:
    if block_length is not None:
        return max(1, min(n, int(block_length))), None
    correlation_time = _integrated_autocorrelation_time(values or ())
    # Use the estimated statistical inefficiency as the default block scale,
    # retaining a bounded performance floor/ceiling for short/noisy series.
    proposed = max(1, round(2.0 * correlation_time))
    return max(1, min(n, max(5, min(100, proposed)))), correlation_time


def _integrated_autocorrelation_time(values: Sequence[float]) -> float:
    """Estimate positive-lag integrated autocorrelation time in frames.

    The estimate is intentionally conservative and descriptive: it supplies a
    block-length scale, not an independent-replica effective sample count.
    """
    n = len(values)
    if n < 3:
        return 0.5
    mean = statistics.fmean(values)
    centered = [float(value) - mean for value in values]
    variance = statistics.fmean(value * value for value in centered)
    if not math.isfinite(variance) or variance <= 0:
        return 0.5
    max_lag = min(n - 1, 1000)
    total = 0.5
    for lag in range(1, max_lag + 1):
        covariance = statistics.fmean(
            centered[index] * centered[index + lag]
            for index in range(n - lag)
        )
        correlation = covariance / variance
        if not math.isfinite(correlation) or correlation <= 0:
            break
        total += correlation
    return max(0.5, float(total))


def _circular_block_bootstrap_ci(
    values: tuple[float, ...],
    *,
    seed: int,
    replicates: int,
    block_length: int,
) -> tuple[float, float] | None:
    if replicates <= 0:
        return None
    rng = random.Random(seed)
    n = len(values)
    block_length = min(n, block_length)
    if block_length == 1:
        means = [statistics.fmean(values[rng.randrange(n)] for _ in range(n)) for _ in range(replicates)]
    elif math.isfinite(2.0 * n * max(map(abs, values))):
        # Binary floats share a power-of-two denominator. Sum each sampled
        # block exactly and round the whole sample once, as fmean does.
        ratios = [value.as_integer_ratio() for value in values]
        denominator = max(divisor for _, divisor in ratios)
        prefix = tuple(accumulate(
            (numerator * (denominator // divisor) for numerator, divisor in ratios), initial=0,
        ))

        def block_sums(length: int) -> tuple[int, ...]:
            return tuple(
                prefix[end] - prefix[start] if end <= n
                else prefix[n] - prefix[start] + prefix[end - n]
                for start, end in enumerate(range(length, n + length))
            )

        blocks, tail = divmod(n, block_length)
        totals = block_sums(block_length)
        tail_totals = block_sums(tail) if tail else ()
        means = []
        for _ in range(replicates):
            total = sum(totals[rng.randrange(n)] for _ in range(blocks))
            if tail_totals:
                total += tail_totals[rng.randrange(n)]
            means.append((total / denominator) / n)
    else:
        # Keep fmean's intermediate-overflow behavior for extreme inputs.
        means = []
        for _ in range(replicates):
            sample = []
            while len(sample) < n:
                start = rng.randrange(n)
                length = min(block_length, n - len(sample))
                sample.extend(values[(start + offset) % n] for offset in range(length))
            means.append(statistics.fmean(sample))
    means.sort()
    return (_percentile(means, 2.5), _percentile(means, 97.5))


def _percentile(sorted_values: Sequence[float], percentile: float) -> float:
    if not sorted_values:
        raise ValueError("percentile requires at least one value")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    position = (len(sorted_values) - 1) * percentile / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(sorted_values[lower])
    fraction = position - lower
    return float(sorted_values[lower] + fraction * (sorted_values[upper] - sorted_values[lower]))


def _percentage_change(
    reference_mean: float | None,
    comparator_mean: float | None,
    reference_values: Sequence[float],
) -> tuple[float | None, str | None]:
    if reference_mean is None or comparator_mean is None:
        return None, "percentage change requires valid reference and comparator means"
    finite_reference, _ = _finite_values(reference_values)
    max_reference = max((abs(value) for value in finite_reference), default=0.0)
    threshold = max(1e-12, 1e-9 * max_reference)
    if abs(reference_mean) <= threshold:
        return None, "reference mean is near zero; percentage change is undefined"
    return (comparator_mean - reference_mean) / reference_mean * 100.0, None


def _with_stats_metadata(stats: SeriesStatistics, metadata: Mapping[str, object]) -> SeriesStatistics:
    return SeriesStatistics(
        mean=stats.mean,
        standard_deviation=stats.standard_deviation,
        median=stats.median,
        ci95=stats.ci95,
        valid_count=stats.valid_count,
        dropped_count=stats.dropped_count,
        warning=stats.warning,
        status=stats.status,
        metadata={**stats.metadata, **metadata},
    )


def _with_stats_warning(stats: SeriesStatistics, warning: str) -> SeriesStatistics:
    return SeriesStatistics(
        mean=stats.mean,
        standard_deviation=stats.standard_deviation,
        median=stats.median,
        ci95=stats.ci95,
        valid_count=stats.valid_count,
        dropped_count=stats.dropped_count,
        warning=warning if stats.warning is None else f"{stats.warning}; {warning}",
        status=stats.status,
        metadata=stats.metadata,
    )


def _with_stats_status(stats: SeriesStatistics, status: str, warning: str) -> SeriesStatistics:
    warned = _with_stats_warning(stats, warning)
    return SeriesStatistics(
        mean=warned.mean,
        standard_deviation=warned.standard_deviation,
        median=warned.median,
        ci95=warned.ci95,
        valid_count=warned.valid_count,
        dropped_count=warned.dropped_count,
        warning=warned.warning,
        status=status,
        metadata=warned.metadata,
    )


def _invalid_alignment(warning: str, metadata: Mapping[str, object]) -> AlignedSeries:
    return AlignedSeries(
        time_ns=(),
        reference_values=(),
        comparator_values=(),
        difference_values=(),
        metadata={**metadata, "status": "invalid", "warning": warning},
    )


def _metric_key_for_output(
    analysis: str,
    outcome_target: str,
    raw_output: str,
    provenance: Mapping[str, object],
) -> MetricSeriesKey:
    metric = _normalize_metric(provenance.get("analysis") or analysis)
    target = _target_from_provenance(provenance, outcome_target, metric)
    output_kind = _output_kind(metric, raw_output, provenance)
    unit = provenance.get("unit")
    return MetricSeriesKey(
        metric,
        target,
        output_kind,
        str(unit) if unit is not None else None,
    )


def _target_from_provenance(
    provenance: Mapping[str, object],
    fallback: str,
    metric: str,
) -> str:
    explicit = provenance.get("target")
    object_a = provenance.get("object_a")
    object_b = provenance.get("object_b")
    if metric in {"hbond", "contacts"} and isinstance(object_a, Mapping) and isinstance(object_b, Mapping):
        left = object_a.get("group")
        right = object_b.get("group")
        if isinstance(left, str) and isinstance(right, str) and left and right:
            return f"{left}-{right}"
    if explicit:
        return str(explicit)
    if isinstance(object_a, Mapping) and isinstance(object_b, Mapping):
        left = object_a.get("name") or object_a.get("group") or "object_a"
        right = object_b.get("name") or object_b.get("group") or "object_b"
        return f"{left}-{right}"
    return str(fallback or "unknown")


def _output_kind(metric: str, raw_output: str, provenance: Mapping[str, object]) -> str | None:
    text = " ".join(
        str(value)
        for value in (
            provenance.get("metric"),
            provenance.get("unit"),
            Path(raw_output).stem,
        )
        if value is not None
    ).casefold()
    if metric == "hbond":
        if "count" in text or "num" in text:
            return "count"
        if "distance" in text:
            return "distance_distribution"
        if "angle" in text:
            return "angle_distribution"
    if metric == "contacts":
        if "minimum" in text or "distance" in text:
            return "minimum_distance"
        if "contact_count" in text or "contact count" in text or "count" in text:
            return "contact_count"
    return None


def _numeric_series(parsed: Mapping[str, object]) -> NumericSeries:
    columns = parsed.get("columns")
    if not isinstance(columns, Sequence) or len(columns) < 2:
        raise ValueError("XVG must contain at least two numeric columns")
    x = tuple(_finite_float(value) for value in columns[0])
    y = tuple(_finite_float(value) for value in columns[1])
    return NumericSeries(
        x=x,
        y=y,
        x_unit=str(parsed.get("xlabel") or ""),
        y_unit=str(parsed.get("ylabel") or ""),
    )


def _finite_float(value: object) -> float:
    return float(value)


def _unique_key(
    sources: Mapping[MetricSeriesKey, SeriesSource],
    key: MetricSeriesKey,
) -> MetricSeriesKey:
    if key not in sources:
        return key
    index = 2
    while True:
        candidate = MetricSeriesKey(
            key.metric,
            key.target,
            f"{key.output_kind or 'source'}_{index}",
            key.unit,
        )
        if candidate not in sources:
            return candidate
        index += 1


def _safe_output_path(root: Path, raw_output: str) -> tuple[Path | None, str | None]:
    root_path = Path(root)
    root_resolved = root_path.resolve(strict=False)
    candidate = Path(raw_output)
    if not candidate.is_absolute():
        candidate = root_path / candidate
    candidate_resolved = candidate.resolve(strict=False)
    if not _is_relative_to(candidate_resolved, root_resolved):
        return candidate_resolved, f"output path is outside dataset output root: {raw_output}"
    link = _first_link_or_reparse(candidate)
    if link is not None:
        return candidate_resolved, f"output path contains a link or reparse point: {link}"
    return candidate_resolved, None


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _first_link_or_reparse(path: Path) -> Path | None:
    current = Path(path.anchor) if path.is_absolute() else Path.cwd().anchor
    if not path.is_absolute():
        current = Path.cwd()
    for part in path.parts[1 if path.is_absolute() else 0 :]:
        current = current / part
        if _is_link_or_reparse(current):
            return current
        if not current.exists():
            return None
    return None


def _is_link_or_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        info = path.stat()
    except OSError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
