"""Publish combined-analysis summaries against one frozen numerical baseline."""

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from version import __version__
from workflow.errors import WorkflowCancelled

from .artifact_manifest import (
    ArtifactManifest, ArtifactManifestWriter, _root, _safe_path,
    atomic_write_json, publish_manifest_revision,
)
from .legacy_result_adapter import _json, _verified_publication_content
from .metadata_references import compact_repeated_metadata
from .provenance import RunProvenance, digest_json
from .publication_transaction import (
    PublicationTransaction, _assert_active, publication_gate_after,
    publication_gate_before, verify_publication_candidate,
)
from .result_model import AnalysisStatus
from .result_registry import FrozenAnalysisResultRegistry
from .runtime_metadata import normalize_runtime_metadata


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


def _numerical_records_of(manifest):
    return tuple(record for record in manifest.artifacts
                 if record.analysis_id != "publication_control")


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise WorkflowCancelled("Combined analysis publication cancelled")


def publish_combined_analysis(
    root, summary: Mapping[str, Any], *, baseline: CombinedPublicationBaseline,
    cancelled: Callable[[], object] | None = None,
) -> dict[str, Any]:
    """Revise only the summary control while retaining every numerical result."""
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
    safe = compact_repeated_metadata(normalize_runtime_metadata(safe, copy=False))

    with PublicationTransaction(root, baseline.provenance) as transaction:
        _assert_active(root, transaction)
        current, frozen = _verified_publication_content(root)
        previous = transaction._previous_marker
        generation = None if previous is None else previous["generation"]
        if (current != baseline.manifest or frozen != snapshot
                or generation != baseline.generation):
            raise ValueError("Combined publication baseline is stale")
        atomic_write_json(root / "analysis_summary.json", safe)
        writer = ArtifactManifestWriter(root, baseline.provenance)
        replacement = writer.register_file(
            root / "analysis_summary.json",
            analysis_id="publication_control", object_id="summary:analysis_summary.json",
            status=AnalysisStatus.NOT_APPLICABLE, method="combined analysis publication",
            method_version=__version__,
            analysis_definition_digest=digest_json({"publication_control": "combined-summary-v1"}),
            source_hashes={"result_set_digest": snapshot.result_set_digest},
        )
        records = tuple(replacement if record.object_id == "summary:analysis_summary.json"
                        and record.analysis_id == "publication_control" else record
                        for record in baseline.manifest.artifacts)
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
